# SPDX-License-Identifier: GPL-3.0-or-later
"""The graphical installer's execution path, against a fake bootstrap."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import installation_plan as planning  # noqa: E402
import installation_run as run  # noqa: E402

FAKE_BOOTSTRAP = r'''#!/usr/bin/env bash
# Reads the answers like the real bootstrap and reports through fd 3.
set -u
printf '%s\n' "$@" > "$OUT/argv"
env > "$OUT/env"
ls -l /proc/$$/fd > "$OUT/fds"
read -r disk; read -r p1; read -r p2; read -r r1; read -r r2; read -r u1; read -r u2
printf '%s|%s|%s|%s|%s|%s|%s\n' "$disk" "$p1" "$p2" "$r1" "$r2" "$u1" "$u2" > "$OUT/stdin"
for stage in check-privileges partition-target install-packages; do
	printf '{"version":1,"stage":"%s","state":"started","exit_code":0}\n' "$stage" >&3
	echo "working on $stage"
	printf '{"version":1,"stage":"%s","state":"completed","exit_code":0}\n' "$stage" >&3
done
echo 'not json' >&3
# Something the run started may outlive it with the event descriptor open.
if [[ -n ${FAKE_HOLD:-} ]]; then sleep "$FAKE_HOLD" > /dev/null 2>&1 & fi
exit "${FAKE_EXIT:-0}"
'''


class Answers(unittest.TestCase):
    def test_problems_are_reported_in_order(self):
        good = ["/dev/vda", "/dev/vda", "long enough", "long enough", "sid", "pw", "pw", "pw", "pw"]
        self.assertIsNone(run.answer_problem(*good))
        cases = {
            0: ("", "confirm_mismatch"), 1: ("/dev/vdb", "confirm_mismatch"),
            2: ("short", "passphrase_short"), 3: ("long enougX", "passphrase_mismatch"),
            4: ("Sid", "user_invalid"), 5: ("", "password_empty"), 6: ("pX", "password_mismatch"),
            8: ("pX", "password_mismatch"),
        }
        for index, (value, expected) in cases.items():
            answers = list(good)
            answers[index] = value
            self.assertEqual(run.answer_problem(*answers), expected, index)
        accented = list(good)
        accented[2] = accented[3] = "perché sì sempre"
        self.assertEqual(run.answer_problem(*accented), "passphrase_ascii")
        root = list(good)
        root[4] = "root"
        self.assertEqual(run.answer_problem(*root), "user_invalid")

    def test_answer_stream_order(self):
        self.assertEqual(run.answer_bytes("/dev/vda", "luks", "root", "user").decode().splitlines(),
                         ["/dev/vda", "luks", "luks", "root", "root", "user", "user"])

    def test_events_and_progress(self):
        self.assertIsNone(run.parse_event(b"nope"))
        self.assertIsNone(run.parse_event(b'{"version":2,"stage":"x","state":"started"}'))
        event = run.parse_event(b'{"version":1,"stage":"partition-target","state":"failed","exit_code":3}')
        self.assertEqual(event["exit_code"], 3)
        self.assertEqual(run.progress(set()), 0)
        self.assertEqual(run.progress(set(run.STAGES)), 1)


class Execution(unittest.TestCase):
    def execute(self, exit_code=0, event_delay=0.0, hold=None, drain=None):
        """Returns the events and lines the interface had when it was told
        of the exit: what arrives later is too late for the page it draws."""
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(temp)])
        script = temp / "bootstrap"
        script.write_text(FAKE_BOOTSTRAP)
        script.chmod(0o700)
        events, lines, finished = [], [], threading.Event()
        result = {}

        def on_event(event):
            time.sleep(event_delay)
            events.append(event)

        def on_exit(code):
            result.update(code=code, events=list(events), lines=list(lines))
            finished.set()

        extra = {"OUT": str(temp), "FAKE_EXIT": str(exit_code)}
        if hold is not None:
            extra["FAKE_HOLD"] = str(hold)
        installer = run.InstallRun(
            {"schema": "fixture"}, "/dev/vda", "sid", "luks secret", "root secret", "user secret",
            on_event, lines.append, on_exit, share=temp, run_dir=temp / "run",
            command=["bash", str(script)], extra_env=extra)
        if drain is not None:
            installer.EVENT_DRAIN_SECONDS = drain
        installer.start()
        self.addCleanup(self.end_session, installer.process.pid)
        self.assertTrue(finished.wait(20))
        return temp, result["events"], result["lines"], result["code"], installer

    @staticmethod
    def end_session(leader):
        # The run is its own session and process group.
        try:
            os.killpg(leader, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def test_secrets_only_travel_on_stdin(self):
        temp, events, lines, code, installer = self.execute()
        self.assertEqual(code, 0)
        self.assertEqual((temp / "stdin").read_text().strip(),
                         "/dev/vda|luks secret|luks secret|root secret|root secret|user secret|user secret")
        argv = (temp / "argv").read_text()
        environment = (temp / "env").read_text()
        for secret in ("luks secret", "root secret", "user secret"):
            self.assertNotIn(secret, argv)
            self.assertNotIn(secret, environment)
            self.assertNotIn(secret, installer.log_path.read_text())
        self.assertEqual(argv.splitlines()[-3:], ["--reviewed-plan", str(temp / "run/plan.json"), "--single-disk"])
        self.assertIn("DRY_RUN=0", environment)
        self.assertIn("TARGET_ADMIN_USER=sid", environment)
        self.assertIn("TARGET_KEYMAP=it", environment)
        plan = temp / "run/plan.json"
        self.assertEqual(stat.S_IMODE(plan.stat().st_mode), 0o600)
        self.assertEqual(json.loads(plan.read_text()), {"schema": "fixture"})
        self.assertEqual([(e["stage"], e["state"]) for e in events][:2],
                         [("check-privileges", "started"), ("check-privileges", "completed")])
        self.assertEqual(len(events), 6)
        self.assertIn("working on install-packages", lines)
        self.assertEqual(stat.S_IMODE(installer.log_path.stat().st_mode), 0o600)

    def test_failure_code_reaches_the_interface(self):
        _, events, _, code, _ = self.execute(exit_code=7)
        self.assertEqual(code, 7)
        self.assertEqual(len(events), 6)

    def test_the_exit_is_reported_after_everything_the_bootstrap_said(self):
        # Events and output come through two pipes read by two threads. The
        # failure page is drawn at the exit: a stage that failed must be
        # known by then, however slowly its event is taken.
        for exit_code in (0, 7):
            with self.subTest(exit_code=exit_code):
                _, events, lines, code, _ = self.execute(exit_code=exit_code, event_delay=0.05)
                self.assertEqual(code, exit_code)
                self.assertEqual([(event["stage"], event["state"]) for event in events],
                                 [(stage, state)
                                  for stage in ("check-privileges", "partition-target", "install-packages")
                                  for state in ("started", "completed")])
                self.assertEqual(lines[-1], "working on install-packages")

    def test_a_descriptor_left_open_does_not_hold_the_exit_back(self):
        # A process the bootstrap leaves behind keeps the event pipe open
        # long after the run ended: the interface is told of the exit anyway.
        started = time.monotonic()
        _, events, _, code, _ = self.execute(exit_code=7, hold=60, drain=0.5)
        self.assertEqual(code, 7)
        self.assertEqual(len(events), 6)
        self.assertLess(time.monotonic() - started, 15)


class Wipe(unittest.TestCase):
    def runner(self, listing):
        calls = []

        def fake(command, **_):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout=listing, stderr="")
        return calls, fake

    expected = {"path": "/dev/vda", "size_bytes": 200000000000, "attachment_sequence": 7,
                "partitions": [{"path": "/dev/vda1", "size_bytes": 1048576, "start_sector": 2048},
                               {"path": "/dev/vda2", "size_bytes": 2097152, "start_sector": 4096}]}
    rows = [{"name": "/dev/vda", "type": "disk", "size": 200000000000, "disk-seq": 7, "start": None,
             "pkname": None, "mountpoints": []},
            {"name": "/dev/vda1", "type": "part", "size": 1048576, "disk-seq": 7, "start": 2048,
             "pkname": "/dev/vda", "mountpoints": []},
            {"name": "/dev/vda2", "type": "part", "size": 2097152, "disk-seq": 7, "start": 4096,
             "pkname": "/dev/vda", "mountpoints": []}]

    def listing(self, *changes, extra=()):
        """The typed list lsblk prints, with (row, key, value) changes."""
        rows = deepcopy(self.rows)
        for row, key, value in changes:
            rows[row][key] = value
        return json.dumps({"blockdevices": [*rows, *extra]})

    def test_wipe_requires_the_typed_path_and_an_idle_disk(self):
        calls, fake = self.runner(self.listing())
        with self.assertRaisesRegex(ValueError, "confirm_mismatch"):
            run.wipe_disk("/dev/vda", "/dev/vdb", expected=self.expected, runner=fake)
        self.assertEqual(calls, [])
        run.wipe_disk("/dev/vda", "/dev/vda", expected=self.expected, runner=fake)
        self.assertEqual(calls[0], ["lsblk", "-J", "-b", "-p", "-l", "-o",
                                    "NAME,TYPE,SIZE,DISK-SEQ,START,PKNAME,MOUNTPOINTS", "/dev/vda"])
        wiped = [call[-1] for call in calls if call[0] == "wipefs"]
        self.assertEqual(wiped, ["/dev/vda2", "/dev/vda1", "/dev/vda"])
        self.assertIn(["sgdisk", "--zap-all", "/dev/vda"], calls)

        holder = {"name": "/dev/mapper/old", "type": "crypt", "size": 1048576, "disk-seq": 8, "start": None,
                  "pkname": "/dev/vda2", "mountpoints": []}
        for listing in (self.listing((1, "mountpoints", ["/boot"])), self.listing((0, "mountpoints", [None, "/mnt"])),
                        self.listing(extra=[holder])):
            calls, fake = self.runner(listing)
            with self.assertRaisesRegex(ValueError, "in_use"):
                run.wipe_disk("/dev/vda", "/dev/vda", expected=self.expected, runner=fake)
            self.assertFalse(any(call[0] in {"wipefs", "sgdisk"} for call in calls))

    def test_the_attachment_number_comes_from_the_whole_disk(self):
        # The kernel has `diskseq` on the whole disk only. Whether lsblk
        # repeats it on a partition row is its own choice, in either tree
        # or list form of the mount column.
        for listing in (self.listing((1, "disk-seq", None), (2, "disk-seq", None)),
                        self.listing((1, "disk-seq", None), (0, "mountpoints", [None]))):
            calls, fake = self.runner(listing)
            run.wipe_disk("/dev/vda", "/dev/vda", expected=self.expected, runner=fake)
            self.assertEqual([call[-1] for call in calls if call[0] == "wipefs"],
                             ["/dev/vda2", "/dev/vda1", "/dev/vda"])

    def test_last_listing_must_still_match_every_confirmed_device(self):
        stranger = {**self.rows[1], "name": "/dev/vda3", "start": 8192}
        changed = {
            "empty": "", "not JSON": "/dev/vda disk 200000000000 7  \n", "no devices": json.dumps({}),
            "no rows": json.dumps({"blockdevices": []}),
            "another attachment": self.listing(*((row, "disk-seq", 8) for row in range(3))),
            "disk without a number": self.listing((0, "disk-seq", None)),
            "disk number as text": self.listing((0, "disk-seq", "7")),
            "disk number as a boolean": json.dumps({"blockdevices": [
                {**self.rows[0], "disk-seq": True}]}),
            "partition of another attachment": self.listing((2, "disk-seq", 8)),
            "partition number as text": self.listing((1, "disk-seq", "7")),
            "unnumbered partition of another disk": self.listing((1, "disk-seq", None), (1, "pkname", "/dev/vdb")),
            "numbered partition of another disk": self.listing((1, "pkname", "/dev/vdb")),
            "partition without a parent": self.listing((1, "pkname", None)),
            "moved partition": self.listing((1, "start", 3072)),
            "unknown offset": self.listing((1, "start", None)),
            "smaller disk": self.listing((0, "size", 40000000000)),
            "size as text": self.listing((0, "size", "200000000000")),
            "renamed partition": self.listing((1, "name", "/dev/vdb1")),
            "missing partition": json.dumps({"blockdevices": self.rows[:2]}),
            "added partition": self.listing(extra=[stranger]),
            "repeated partition": self.listing(extra=[self.rows[1]]),
            "disk with a parent": self.listing((0, "pkname", "/dev/vdz")),
            "unreadable mounts": self.listing((1, "mountpoints", None)),
            "missing column": json.dumps({"blockdevices": [
                {key: value for key, value in row.items() if key != "pkname"} for row in self.rows]}),
        }
        # JSON keeps the last of two equal keys: neither order is a reading.
        plain = self.listing()
        for key, true, other in (("disk-seq", "7", "8"), ("mountpoints", "[]", '["/mnt"]')):
            for first, second in ((true, other), (other, true)):
                twice = plain.replace(f'"{key}": {true}', f'"{key}": {first}, "{key}": {second}', 1)
                self.assertNotEqual(twice, plain)
                changed[f"{key} given as {first} then {second}"] = twice
        for name, listing in changed.items():
            with self.subTest(name):
                calls, fake = self.runner(listing)
                with self.assertRaisesRegex(run.TargetChanged, "changed"):
                    run.wipe_disk("/dev/vda", "/dev/vda", expected=self.expected, runner=fake)
                self.assertEqual([command[0] for command in calls], ["lsblk"])
        # A partition repeated in the summary's reading and here alike.
        calls, fake = self.runner(self.listing(extra=[self.rows[1]]))
        with self.assertRaisesRegex(run.TargetChanged, "changed"):
            run.wipe_disk("/dev/vda", "/dev/vda", runner=fake, expected={
                **self.expected, "partitions": [*self.expected["partitions"], self.expected["partitions"][0]]})
        self.assertEqual([command[0] for command in calls], ["lsblk"])
        # The first disk of a boot has number 1, which a boolean equals.
        calls, fake = self.runner(self.listing(*((row, "disk-seq", True) for row in range(3))))
        with self.assertRaisesRegex(run.TargetChanged, "changed"):
            run.wipe_disk("/dev/vda", "/dev/vda", expected={**self.expected, "attachment_sequence": 1}, runner=fake)
        self.assertEqual([command[0] for command in calls], ["lsblk"])
        for sequence in (None, 0, True, "7"):
            with self.subTest(sequence=sequence):
                calls, fake = self.runner(self.listing())
                with self.assertRaisesRegex(run.TargetChanged, "changed"):
                    run.wipe_disk("/dev/vda", "/dev/vda", expected={**self.expected, "attachment_sequence": sequence},
                                  runner=fake)
                self.assertEqual(calls, [])


CONFINED_LSBLK = r'''#!/bin/sh
# Stands for a program that a rule holds to the real /sys by the path it is
# installed at: run from there, through a link too, it may not open another
# tree, lists nothing and exits 0. The same file anywhere else is lsblk.
if [ "$(readlink -f "$0")" = "$CONFINED_AT" ]; then
	printf '%s\n' '{"blockdevices": []}'
	exit 0
fi
exec "$REAL_LSBLK" "$@"
'''


def copied_lsblk(folder):
    """This system's lsblk as a file of its own in `folder`, to be run from
    there. A distribution may confine the program by the path it is installed
    at: the AppArmor profile of Ubuntu 26.04 lets `/usr/bin/lsblk` read the
    real `/sys` and no other tree. Refused the directory it is asked to list,
    lsblk prints an empty listing and exits 0. Such a rule names the path, so
    a copy is not held by it."""
    installed = shutil.which("lsblk")
    if installed is None:
        raise FileNotFoundError("lsblk is not installed: the real listing cannot be read")
    return shutil.copy(installed, folder / "lsblk")


class RealListing(unittest.TestCase):
    """The lsblk of this system over a disposable sysfs, where only the whole
    disk has `diskseq`, as the kernel writes it. The planner's reading of that
    tree is what the wipe is asked to find again."""

    DEVICES = "sys/devices/pci0000:00/0000:00:04.0/virtio1/block"

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = copied_lsblk(Path(folder.name))

    def system(self, root, disks):
        for folder in ("sys/block", "sys/class/block", "sys/dev/block", "proc/self", "dev"):
            (root / folder).mkdir(parents=True)
        for name in ("proc/self/mountinfo", "proc/swaps"):
            (root / name).write_text("")
        for minor, (name, sequence, sectors, partitions) in enumerate(disks):
            device = root / self.DEVICES / name
            self.node(root, device, f"254:{minor * 16}", size=sectors, diskseq=sequence, ro=0, removable=0)
            (root / "sys/block" / name).symlink_to(Path("..") / self.DEVICES.removeprefix("sys/") / name)
            for number, (start, size) in enumerate(partitions, 1):
                self.node(root, device / f"{name}{number}", f"254:{minor * 16 + number}",
                          size=size, start=start, partition=number)

    @staticmethod
    def node(root, folder, number, **attributes):
        folder.mkdir(parents=True)
        for key, value in {"dev": number, **attributes}.items():
            (folder / key).write_text(f"{value}\n")
        for index in (root / "sys/dev/block" / number, root / "sys/class/block" / folder.name):
            index.symlink_to(Path("../..") / folder.relative_to(root / "sys"))

    def lsblk(self, root, *options):
        return subprocess.run([self.program, "--sysroot", str(root), *options],
                              capture_output=True, text=True, check=True).stdout

    def confirmed(self, root, path):
        """What the summary would hold for this disk: the planner's own facts."""
        tree = json.loads(self.lsblk(
            root, "-J", "-b", "--tree", "-o", "PATH,TYPE,SIZE,FSTYPE,PTTYPE,PARTTYPE,START,MOUNTPOINTS,RO,RM,TRAN"))
        facts = planning.disk_facts(
            tree, sequence_for=lambda name: planning.disk_sequence(name, root / "sys/class/block"))
        found = [disk for disk in facts if disk["path"] == path]
        self.assertEqual(len(found), 1, f"{self.program} listed {tree} from the disposable system, not one {path}")
        return found[0]

    def runner(self, root, calls):
        def run_listing(command, **_options):
            calls.append(command)
            stdout = ""
            if command[0] == "lsblk":
                # Under --sysroot a device argument is still looked up in the
                # real /dev, so the tree holds this disk alone.
                self.assertEqual(command[-1], "/dev/vda")
                stdout = self.lsblk(root, *command[1:-1])
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")
        return run_listing

    def test_a_program_confined_where_it_is_installed_still_reads_the_tree(self):
        # What every test of this class runs is the copy, never the file it
        # was copied from.
        self.assertFalse(os.path.samefile(self.program, shutil.which("lsblk")),
                         f"{self.program} is the installed lsblk")
        with tempfile.TemporaryDirectory() as temp:
            root, installed, elsewhere = (Path(temp) / name for name in ("root", "installed", "elsewhere"))
            for folder in (installed, elsewhere):
                folder.mkdir()
            (installed / "lsblk").write_text(CONFINED_LSBLK)
            (installed / "lsblk").chmod(0o755)
            self.system(root, [("vda", 7, 390625000, [(2048, 2048)])])
            listing = ["lsblk", "--sysroot", str(root), "-J", "-o", "PATH"]
            with mock.patch.dict(os.environ, {"PATH": f"{installed}{os.pathsep}{os.environ['PATH']}",
                                              "CONFINED_AT": str((installed / "lsblk").resolve()),
                                              "REAL_LSBLK": str(self.program)}):
                # The rule is in force for whatever runs the program by name.
                self.assertEqual(json.loads(subprocess.run(listing, capture_output=True, text=True, check=True).stdout),
                                 {"blockdevices": []})
                with mock.patch.object(self, "program", copied_lsblk(elsewhere)):
                    self.assertEqual([part["path"] for part in self.confirmed(root, "/dev/vda")["partitions"]],
                                     ["/dev/vda1"])

    def test_the_real_listing_of_a_partitioned_disk_reaches_the_wipe(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.system(root, [("vda", 7, 390625000, [(2048, 2048), (4096, 4096)])])
            for partition in ("vda1", "vda2"):
                self.assertFalse((root / self.DEVICES / "vda" / partition / "diskseq").exists())
            expected = self.confirmed(root, "/dev/vda")
            self.assertEqual(
                (expected["size_bytes"], expected["attachment_sequence"],
                 [(part["path"], part["size_bytes"], part["start_sector"]) for part in expected["partitions"]]),
                (200000000000, 7, [("/dev/vda1", 1048576, 2048), ("/dev/vda2", 2097152, 4096)]))
            calls = []
            run.wipe_disk("/dev/vda", "/dev/vda", expected=expected, runner=self.runner(root, calls))
            self.assertEqual([call[-1] for call in calls if call[0] == "wipefs"],
                             ["/dev/vda2", "/dev/vda1", "/dev/vda"])
            self.assertIn(["sgdisk", "--zap-all", "/dev/vda"], calls)

    def test_a_mapping_over_two_disks_is_read_and_leaves_both_in_use(self):
        # lsblk shows such a device under each of its parents. That repeat is
        # its own; the disks are readable, and neither is free.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.system(root, [(name, number, 390625000, [(2048, 2048)]) for number, name in enumerate(("vda", "vdb"), 7)])
            mirror = root / "sys/devices/virtual/block/md0"
            self.node(root, mirror, "9:0", size=2048, ro=0, removable=0)
            (mirror / "slaves").mkdir()
            (mirror / "md").mkdir()
            (mirror / "md/level").write_text("raid1\n")
            (root / "sys/block/md0").symlink_to("../devices/virtual/block/md0")
            for name in ("vda", "vdb"):
                partition = root / self.DEVICES / name / f"{name}1"
                (partition / "holders").mkdir()
                (partition / "holders/md0").symlink_to(mirror)
                (mirror / "slaves" / partition.name).symlink_to(partition)
            # A volume on the mirror repeats with it, below the same parent.
            volume = root / "sys/devices/virtual/block/dm-0"
            self.node(root, volume, "253:0", size=1024, ro=0, removable=0)
            (volume / "slaves").mkdir()
            (volume / "slaves/md0").symlink_to(mirror)
            (volume / "dm").mkdir()
            (volume / "dm/name").write_text("fixture-root\n")
            (volume / "dm/uuid").write_text("LVM-fixture\n")
            (root / "sys/block/dm-0").symlink_to("../devices/virtual/block/dm-0")
            (mirror / "holders").mkdir()
            (mirror / "holders/dm-0").symlink_to(volume)
            tree = self.lsblk(root, "-J", "-b", "--tree", "-o", "PATH,TYPE,MOUNTPOINTS")
            self.assertEqual(tree.count('"/dev/md0"'), 2)
            self.assertEqual(tree.count('"/dev/mapper/fixture-root"'), 2)
            for path in ("/dev/vda", "/dev/vdb"):
                self.assertIs(self.confirmed(root, path)["in_use"], True)

    def test_a_cache_over_two_disks_leaves_a_third_free(self):
        # bcache has no type of its own: lsblk calls it a disk, and still
        # prints it under its backing disk and its cache disk.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.system(root, [(name, number, 390625000, []) for number, name in enumerate(("vda", "vdb", "vdc"), 7)])
            cache = root / "sys/devices/virtual/block/bcache0"
            self.node(root, cache, "252:0", size=2048, ro=0, removable=0)
            (cache / "slaves").mkdir()
            (root / "sys/block/bcache0").symlink_to("../devices/virtual/block/bcache0")
            for name in ("vda", "vdb"):
                device = root / self.DEVICES / name
                (device / "holders").mkdir()
                (device / "holders/bcache0").symlink_to(cache)
                (cache / "slaves" / name).symlink_to(device)
            tree = json.loads(self.lsblk(root, "-J", "-b", "--tree", "-o", "PATH,TYPE"))
            self.assertEqual([(node["path"], [(child["path"], child["type"]) for child in node.get("children", [])])
                              for node in tree["blockdevices"]],
                             [("/dev/vda", [("/dev/bcache0", "disk")]), ("/dev/vdb", [("/dev/bcache0", "disk")]),
                              ("/dev/vdc", [])])
            self.assertEqual([self.confirmed(root, f"/dev/{name}")["in_use"] for name in ("vda", "vdb", "vdc")],
                             [True, True, False])

    def test_the_real_listing_of_a_replaced_disk_stops_before_the_wipe(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.system(root, [("vda", 7, 390625000, [(2048, 2048), (4096, 4096)])])
            expected = self.confirmed(root, "/dev/vda")
            changes = {"vda/diskseq": "8", "vda/size": "390625001", "vda/vda1/start": "2049",
                       "vda/vda2/size": "4097"}
            for name, value in changes.items():
                with self.subTest(name):
                    attribute = root / self.DEVICES / name
                    original = attribute.read_text()
                    attribute.write_text(f"{value}\n")
                    calls = []
                    with self.assertRaisesRegex(run.TargetChanged, "disk_changed"):
                        run.wipe_disk("/dev/vda", "/dev/vda", expected=expected, runner=self.runner(root, calls))
                    self.assertEqual([call[0] for call in calls], ["lsblk"])
                    attribute.write_text(original)


class Network(unittest.TestCase):
    def test_iwd_profile_names(self):
        self.assertEqual(run.iwd_profile_name("Casa Riri", "psk"), "Casa Riri.psk")
        self.assertEqual(run.iwd_profile_name("Wi-Fi è", "psk"), "=" + "Wi-Fi è".encode().hex() + ".psk")

    def test_psk_file_is_private(self):
        with tempfile.TemporaryDirectory() as temp:
            path = run.write_psk("Casa", "abcdefgh", storage=Path(temp) / "iwd")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(path.read_text(), "[Security]\nPassphrase=abcdefgh\n")
            with self.assertRaises(ValueError):
                run.write_psk("Casa", "short", storage=Path(temp))


class Finalize(unittest.TestCase):
    def test_guide_is_written_for_the_user_without_a_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "etc").mkdir()
            (root / "home/sid").mkdir(parents=True)
            (root / "var/log").mkdir(parents=True)
            uid, gid = os.getuid(), os.getgid()
            (root / "etc/passwd").write_text(f"root:x:0:0::/root:/bin/bash\nsid:x:{uid}:{gid}::/home/sid:/bin/bash\n")
            log = root / "install.log"
            log.write_text("fixture log\n")
            iwd = root / "live-iwd"
            iwd.mkdir()
            (iwd / "Casa.psk").write_text("[Security]\nPassphrase=abcdefgh\n")
            (iwd / "ignored.txt").write_text("x")
            warnings = run.finalize_target("sid", mount_root=root, share=root / "empty", log_path=log,
                                           iwd_storage=iwd)
            copied = root / "var/lib/iwd/Casa.psk"
            self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o600)
            self.assertFalse((root / "var/lib/iwd/ignored.txt").exists())
            self.assertEqual(warnings, ["repository_missing"])
            guide = (root / "home/sid/PRIMI-PASSI.md").read_text()
            self.assertIn("playbooks/preflight.yml", guide)
            self.assertEqual((root / "var/log/custosphera-install.log").read_text(), "fixture log\n")
            self.assertEqual(run.finalize_target("nobody", mount_root=root, share=root, iwd_storage=iwd),
                             ["home_missing"])



def load_option(description, partuuid):
    """A UEFI load option as efivarfs shows it: attributes, then the option."""
    import uuid
    hard_drive = (bytes([0x04, 0x01]) + (42).to_bytes(2, "little") + (1).to_bytes(4, "little")
                  + (2048).to_bytes(8, "little") + (1048576).to_bytes(8, "little")
                  + uuid.UUID(partuuid).bytes_le + bytes([2, 2]))
    file_path = bytes([0x04, 0x04]) + (4 + 8).to_bytes(2, "little") + "\\a\0".encode("utf-16-le")
    end = bytes([0x7F, 0xFF, 0x04, 0x00])
    path = hard_drive + file_path + end
    option = (1).to_bytes(4, "little") + len(path).to_bytes(2, "little") \
        + (description + "\0").encode("utf-16-le") + path
    return (7).to_bytes(4, "little") + option


class BootNext(unittest.TestCase):
    ESP = "5f2b1c3a-0d4e-4f5a-8b6c-7d8e9fa0b1c2"

    def lsblk(self, *args, **kwargs):
        children = [{"partuuid": self.ESP.upper(), "parttype": run.ESP_TYPE, "partn": 1, "start": 2048,
                     "size": 1073741824, "log-sec": 512},
                    {"partuuid": "11111111-2222-3333-4444-555555555555", "parttype": "linux", "partn": 2,
                     "start": 2099200, "size": 10 ** 11, "log-sec": 512}]
        return subprocess.CompletedProcess(args, 0, json.dumps({"blockdevices": [
            {"partuuid": None, "parttype": None, "partn": None, "start": None, "size": 2 * 10 ** 11,
             "log-sec": 512, "children": children}]}), "")

    @staticmethod
    def variable(efivars, name):
        return (efivars / f"{name}-{run.EFI_GLOBAL}").read_bytes()

    def test_an_entry_made_by_bootctl_is_started_next(self):
        with tempfile.TemporaryDirectory() as temp:
            efivars = Path(temp)
            g = run.EFI_GLOBAL
            (efivars / f"Boot0000-{g}").write_bytes(load_option("UEFI USB", "99999999-2222-3333-4444-555555555555"))
            (efivars / f"Boot000A-{g}").write_bytes(load_option("Linux Boot Manager", self.ESP))
            (efivars / f"BootOrder-{g}").write_bytes(bytes([7, 0, 0, 0, 0, 0, 0x0A, 0]))
            self.assertEqual(run.load_option_partition(self.variable(efivars, "Boot000A")[4:]), self.ESP)
            self.assertTrue(run.set_boot_next("/dev/vda", efivars=efivars, runner=self.lsblk))
            self.assertEqual(self.variable(efivars, "BootNext"), bytes([7, 0, 0, 0, 0x0A, 0]))
            self.assertEqual(self.variable(efivars, "BootOrder"), bytes([7, 0, 0, 0, 0x0A, 0, 0, 0]))
            self.assertFalse((efivars / f"Boot0001-{g}").exists())

    def test_without_an_entry_one_is_made_first_in_the_order(self):
        with tempfile.TemporaryDirectory() as temp:
            efivars = Path(temp)
            g = run.EFI_GLOBAL
            (efivars / f"Boot0000-{g}").write_bytes(load_option("UEFI USB", "99999999-2222-3333-4444-555555555555"))
            (efivars / f"BootOrder-{g}").write_bytes(bytes([7, 0, 0, 0, 0, 0]))
            self.assertEqual(run.register_boot_entry("/dev/vda", efivars=efivars, runner=self.lsblk), 1)
            option = self.variable(efivars, "Boot0001")[4:]
            self.assertEqual(run.load_option_partition(option), self.ESP)
            self.assertIn("Custosphera\0".encode("utf-16-le"), option)
            self.assertIn(run.BOOT_LOADER.encode("utf-16-le"), option)
            self.assertEqual(self.variable(efivars, "BootOrder"), bytes([7, 0, 0, 0, 1, 0, 0, 0]))
            self.assertEqual(run.register_boot_entry("/dev/vda", efivars=efivars, runner=self.lsblk), 1)
            self.assertEqual(len(list(efivars.glob("Boot0*"))), 2)

    def test_a_partition_listing_with_a_repeated_key_is_not_read(self):
        def repeated(*args, **kwargs):
            listed = self.lsblk(*args, **kwargs)
            text = listed.stdout.replace('"partn"', '"partn": 9, "partn"', 1)
            self.assertNotEqual(text, listed.stdout)
            return subprocess.CompletedProcess(args, 0, stdout=text)

        self.assertIsNotNone(run.esp_partition("/dev/vda", runner=self.lsblk))
        self.assertIsNone(run.esp_partition("/dev/vda", runner=repeated))

    def test_no_system_partition_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            efivars = Path(temp)
            empty = lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps({"blockdevices": []}), "")
            self.assertFalse(run.set_boot_next("/dev/vda", efivars=efivars, runner=empty))
            self.assertEqual(list(efivars.iterdir()), [])
            self.assertIsNone(run.load_option_partition(b"\x01"))


class FirstBoot(unittest.TestCase):
    def test_the_first_start_is_left_enabled_with_its_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            warnings = run.install_first_boot("anna", "en", mount_root=root, share=run.SHARE, chroot="/bin/true")
            self.assertEqual(warnings, [])
            program = root / run.FIRST_BOOT_DIR
            self.assertTrue((program / "first_boot.py").is_file())
            self.assertTrue((program / "installation_wizard.css").is_file())
            self.assertTrue((program / "assets/custosphera.svg").is_file())
            config = json.loads((root / "etc/custosphera/first-boot.json").read_text())
            self.assertEqual(config, {"user": "anna", "checkout": "/home/anna/Custosphera", "lang": "en"})
            unit = (root / "etc/systemd/system/custosphera-first-boot.service").read_text()
            self.assertIn("ExecStart=/usr/bin/python3 -B /usr/local/lib/custosphera-first-boot/first_boot.py", unit)
            self.assertIn("ConditionPathExists=!/var/lib/custosphera/first-boot.done", unit)
            link = root / "etc/systemd/system/multi-user.target.wants/custosphera-first-boot.service"
            self.assertEqual(os.readlink(link), "/etc/systemd/system/custosphera-first-boot.service")
            self.assertEqual(run.install_first_boot("anna", mount_root=root, share=run.SHARE, chroot="/bin/false"),
                             ["first_boot_text_only"])

    def test_the_local_file_names_the_checkout_and_another_user(self):
        with tempfile.TemporaryDirectory() as temp:
            checkout = Path(temp) / "Custosphera"
            (checkout / "group_vars/all").mkdir(parents=True)
            (checkout / ".git/info").mkdir(parents=True)
            (checkout / "group_vars/all/identity.yml").write_text("---\nadmin_user: sid\n")
            owner = (os.getuid(), os.getgid())
            local = checkout / "group_vars/all" / run.LOCAL_IDENTITY
            self.assertEqual(run.local_identity("sid", checkout, owner), run.LOCAL_IDENTITY)
            text = local.read_text()
            self.assertNotIn("admin_user", text)
            self.assertIn("host_desktop_hyprland_hyperlab_checkout: /home/sid/Custosphera\n", text)
            self.assertIn("host_desktop_sway_hyperlab_checkout: /home/sid/Custosphera\n", text)
            self.assertEqual(run.local_identity("anna", checkout, owner), run.LOCAL_IDENTITY)
            text = local.read_text()
            self.assertIn("admin_user: anna\n", text)
            self.assertIn("host_desktop_sway_hyperlab_checkout: /home/anna/Custosphera\n", text)
            self.assertEqual((checkout / ".git/info/exclude").read_text().count(run.LOCAL_IDENTITY), 1)
            self.assertEqual((checkout / "group_vars/all/identity.yml").read_text(), "---\nadmin_user: sid\n")


if __name__ == "__main__":
    unittest.main()
