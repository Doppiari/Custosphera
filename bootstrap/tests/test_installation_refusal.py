# SPDX-License-Identifier: GPL-3.0-or-later
"""An unsupported computer sees one page, and nothing on it can reach a disk.

The whole guided installer runs against a GTK made of plain objects. Its real
wipe and its real runner sit behind a subprocess that records every command,
so a path that partitions, formats or encrypts shows up whatever starts it.
The supported computer walks the same harness to the end: it proves that the
recorder sees those calls when they do happen."""

import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_gtk  # noqa: E402
from installer_fixtures import (  # noqa: E402
    DISK, FLAG, GB, NITRO, OTHER_DISK, PREDATOR, STICK, VIRTUAL_MACHINE, disk, observe, planning, write_computer,
)

import installation_run as run  # noqa: E402

wizard = fake_gtk.load("wizard_without_a_display",
                       Path(__file__).resolve().parents[1] / "tools/installation_wizard.py")
WRITES = {"wipefs", "sgdisk", "parted", "cryptsetup", "mkfs.fat", "mkfs.btrfs", "dd", "blockdev", "bash", "sh"}
# The harness replaces both; the bootstrap's own guard still runs.
REAL_RUN, REAL_POPEN = subprocess.run, subprocess.Popen
ITALIAN = "Modalità di prova: hardware non supportato"
ENGLISH = "Test mode: unsupported hardware"


class Now:
    """A thread that has already finished when start() returns."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class Held:
    """Threads that run only when the test says so, in the order it says."""

    def __init__(self):
        self.waiting = []

    def __call__(self, target, args=(), daemon=None):
        held = self

        class Thread:
            def start(self):
                held.waiting.append((target.__qualname__, lambda: target(*args)))
        return Thread()

    def names(self, part):
        return [name for name, _call in self.waiting if part in name]

    def run(self, part, index=0):
        """Let the index-th waiting thread of that kind do its work now."""
        position = [place for place, (name, _call) in enumerate(self.waiting) if part in name][index]
        self.waiting.pop(position)[1]()


class Stop(Exception):
    """Ends a walk through the pages where the test wants to look."""


class Installation:
    """Stands in for the bootstrap: one that succeeds, or fails, at once."""

    def __init__(self, code, started):
        self.code, self.started = code, started

    def __call__(self, plan, path, *_answers):
        on_exit = _answers[-1]
        self.started.append(path)
        this = self

        class Run:
            log_path = None

            def start(self):
                on_exit(this.code)
        return Run()


class Installer(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.commands, self.installed, self.observations = [], [], []
        self.released = []
        self.refusal_only = False
        self.last_sequence = 7
        language = patch.dict(os.environ, LANG="it_IT.UTF-8")
        language.start()
        self.addCleanup(language.stop)
        for target, name, value in ((wizard, "Thread", Now), (subprocess, "run", self.command),
                                    (subprocess, "Popen", self.command)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def command(self, argv, **_options):
        argv = [str(item) for item in argv]
        if self.refusal_only and argv not in (["systemctl", "reboot"], ["systemctl", "poweroff"]):
            self.fail(f"unexpected command on the refusal page: {argv}")
        self.commands.append(argv)
        listing = ""
        if argv[:-1] == list(run.LISTING):
            target = next(item for item in self.observations[-1]["storage"] if item["path"] == argv[-1])
            row = {"disk-seq": self.last_sequence, "mountpoints": []}
            listing = json.dumps({"blockdevices": [
                {**row, "name": argv[-1], "type": "disk", "size": target["size_bytes"], "start": None, "pkname": None},
                *({**row, "name": part["path"], "type": "part", "size": part["size_bytes"],
                   "start": part["start_sector"], "pkname": argv[-1]} for part in target["partitions"])]})
        return subprocess.CompletedProcess(argv, 0, stdout=listing, stderr="")

    def writes(self):
        return [argv for argv in self.commands if WRITES & {Path(item).name for item in argv}] + self.installed

    def computer(self, name, disks=None, **facts):
        root = self.temp / name
        root.mkdir()
        # The fixture's own discovery needs no command.
        return observe(write_computer(root, **facts), disks or [disk(layout=True)])

    def release(self):
        self.released.append(True)
        return True

    def open(self, observed, later=None, code=0, boot_disk=None, after_wipe=None, idle=lambda: None):
        start = len(self.commands)

        def rediscover():
            now = later or observed
            if any(argv[0] == "sgdisk" for argv in self.commands[start:]):
                now = after_wipe or now
                now = {**now, "storage": [{**item, "contains_layout": False, "partitions": [], "partition_count": 0,
                                           "partition_table": None} for item in now["storage"]]}
            self.observations.append(now)
            return now

        return wizard.Wizard(
            None, observed, wifi_factory=self.no_wifi, online=lambda _timeout: True,
            wipe=lambda *args, **kwargs: run.wipe_disk(*args, **kwargs, runner=self.command),
            installer=Installation(code, self.installed), rediscover=rediscover,
            idle=idle, finalize=lambda _user, **_options: [], release=self.release, boot_disk=lambda: boot_disk,
            describe=lambda _path: ("Disk", "nvme"), boot_next=lambda _disk: True, boot_entry=lambda _disk: 1)

    @staticmethod
    def no_wifi():
        raise OSError

    @staticmethod
    def texts(window):
        return [widget.properties["label"] for widget in window.walk() if widget.properties.get("label")]

    @staticmethod
    def buttons(window):
        return [widget for widget in window.walk() if isinstance(widget, fake_gtk.Button)]

    def button(self, window, text):
        return next(button for button in self.buttons(window)
                    if text in [widget.properties.get("label") for widget in button.walk()])

    def install(self, window, seen=lambda _name: None):
        """Walk every page to the end, as a person does."""
        text = window.t
        page = window.stack.get_visible_child_name
        for name, label in (("welcome", text["start"]), ("network", text["next"]), ("disk", text["next"]),
                            ("account", text["next"]), ("summary", text["install"])):
            self.assertEqual(page(), name)
            seen(name)
            if name == "disk":
                row, = [row for row in window.disk_list.children if row.get_activatable() and row.disk_path == DISK]
                window.disk_list.select_row(row)
            if name == "account":
                for key in ("password", "password2", "passphrase", "passphrase2"):
                    window.entries[key].set_text("long enough")
            if name == "summary":
                next(item for item in window.walk() if isinstance(item, fake_gtk.CheckButton)).click()
            self.button(window, label).click()
        seen(page())

    def warnings(self, window):
        labels = [widget for widget in window.walk() if widget.get_text() in (ITALIAN, ENGLISH)]
        for widget in labels:
            self.assertIn("wz-test-line", widget.css_classes)
        return [widget.get_text() for widget in labels]

    def assert_refused(self, window):
        self.assertEqual(window.stack.get_visible_child_name(), "unsupported")
        titles = {window.t["unsupported_title"], window.t["unchecked_title"]}
        self.assertEqual(len(titles & set(self.texts(window))), 1)
        self.assertEqual(self.writes(), [])


class Refused(Installer):
    def test_the_page_says_what_is_missing_and_what_to_do(self):
        window = self.open(self.computer("m", pci=NITRO[:3]))
        self.assert_refused(window)
        text = "\n".join(self.texts(window))
        for part in ("Questo computer non è supportato", "Acer Nitro 5 / RTX 3060 Mobile", "10de:228e",
                     "non è stato scritto", "Acer Predator Helios 300"):
            self.assertIn(part, text)
        self.assertNotIn("10de:2520", text)
        self.button(window, "English").click()
        text = "\n".join(self.texts(window))
        self.assertIn("This computer is not supported", text)
        self.assertIn("10de:228e", text)
        self.assertNotIn("Questo computer", text)

    def reasons_the_planner_can_give(self):
        """Every problem id written in the planner's three deciding functions."""
        tree = ast.parse(Path(planning.__file__).read_text())
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        found = set()
        for node in ast.walk(functions["firmware_problem"]):
            if isinstance(node, ast.Return):
                answers = [node.value.body, node.value.orelse] if isinstance(node.value, ast.IfExp) else [node.value]
                self.assertTrue(all(isinstance(answer, ast.Constant) for answer in answers))
                found.update(answer.value for answer in answers if answer.value is not None)
        for name in ("profile_problems", "hardware_support"):
            for node in ast.walk(functions[name]):
                if isinstance(node, ast.Dict):
                    found.update(value.value for key, value in zip(node.keys, node.values, strict=True)
                                 if isinstance(key, ast.Constant) and key.value == "id"
                                 and isinstance(value, ast.Constant))
        return found

    def one_computer_for_each_reason(self):
        nitro = self.computer("nitro")
        return {
            "no_uefi": {"uefi": False}, "uefi_width": {"width": "32"},
            "secure_boot_on": {"secure_boot": True}, "secure_boot_unknown": {"secure_boot": None},
            "architecture": {**nitro, "architecture": "riscv64"},
            "virtualization": {**nitro, "cpu": {**nitro["cpu"], "virtualization_flag": False}},
            "memory_unknown": {**nitro, "memory": {"total_bytes": None, "available_bytes": None}},
            "memory_small": {"memory_mib": 4096},
            "layout_unknown": {**nitro, "efi_partition_bytes": None},
            "disk_unknown": {**nitro, "storage": []},
            "disk_no_room": {"disks": [disk(size=planning.GIB)]},
            "disk_small": {"disks": [disk(size=64 * GB)]},
            "profiles_unreadable": {**nitro, "host_profile": None},
            "pci_incomplete": {**nitro, "host_profile": {"matches": [], "candidates": [], "incomplete": True}},
            "ambiguous_computer": {"pci": (*NITRO, *PREDATOR)},
            "repeated_device": {"pci": (*NITRO, "10de:2520")},
            "unknown_computer": {"pci": VIRTUAL_MACHINE}, "missing_device": {"pci": NITRO[:3]},
        }

    def test_every_reason_has_words_in_both_languages(self):
        cases = self.one_computer_for_each_reason()
        # A reason added to the planner needs a case here, and its words.
        self.assertEqual(set(cases), self.reasons_the_planner_can_give())
        for language in ("it", "en"):
            self.assertEqual(set(wizard.TEXT[language]["unsupported"]), set(cases))
        for reason, facts in cases.items():
            observed = facts if "version" in facts else self.computer(reason, **facts)
            problems = planning.hardware_support(observed)["problems"]
            self.assertEqual([problem["id"] for problem in problems], [reason])
            for language in ("it", "en"):
                with self.subTest(reason=reason, language=language):
                    window = self.open(observed)
                    self.assert_refused(window)
                    window.lang = language
                    window.relanguage()
                    words, advice = window.problem_text(problems[0])
                    self.assertTrue(words.strip() and advice.strip())
                    self.assertNotIn("{", words + advice)
                    self.assertIn(words, self.texts(window))
                    self.assertIn(advice, self.texts(window))
        self.assertIn("4 GiB", window_text := "\n".join(
            self.texts(self.open(self.computer("small", memory_mib=4096)))))
        self.assertIn("8 GiB", window_text)
        self.assertIn("Acer Nitro 5 / RTX 3060 Mobile, Acer Predator Helios 300", "\n".join(
            self.texts(self.open(self.computer("two", pci=(*NITRO, *PREDATOR))))))

    def test_the_title_blames_the_computer_only_for_what_it_lacks(self):
        # These say what the installer could not read. Alone they are no
        # verdict on the computer: a supported laptop can show them.
        unread = {"uefi_width", "secure_boot_unknown", "memory_unknown", "layout_unknown", "disk_unknown",
                  "profiles_unreadable", "pci_incomplete"}
        cases = self.one_computer_for_each_reason()
        self.assertLess(unread, set(cases))
        nitro = self.computer("supported")
        cases["two readings"] = {**nitro, "efi_partition_bytes": None, "storage": None}
        cases["a reading and a lack"] = {**self.computer("half", pci=NITRO[:3]), "storage": None}
        for name, facts in cases.items():
            observed = facts if "version" in facts else self.computer(f"title {name}", **facts)
            blamed = name not in unread | {"two readings"}
            for language, unsupported, unchecked in (("it", "Questo computer non è supportato",
                                                      "Non riesco a controllare questo computer"),
                                                     ("en", "This computer is not supported",
                                                      "This computer could not be checked")):
                with self.subTest(name=name, language=language):
                    window = self.open(observed)
                    window.lang = language
                    window.relanguage()
                    self.assert_refused(window)
                    texts = self.texts(window)
                    self.assertEqual(unsupported in texts, blamed)
                    self.assertEqual(unchecked in texts, not blamed)
        # The laptop itself was recognised in every case that is not blamed.
        for name in unread - {"profiles_unreadable", "pci_incomplete"}:
            facts = cases[name]
            observed = facts if "version" in facts else self.computer(f"profile {name}", **facts)
            self.assertEqual(planning.hardware_support(observed)["profile"], "nitro-3060")

    def test_the_flag_does_not_open_a_computer_started_without_uefi(self):
        self.refusal_only = True
        observed = self.computer("bios", uefi=False, pci=VIRTUAL_MACHINE, cmdline=FLAG)
        self.assertTrue(observed["unsupported_test"])
        self.assertEqual([problem["id"] for problem in planning.hardware_support(observed)["problems"]],
                         ["no_uefi", "unknown_computer"])
        self.exercise_refusal(observed)
        window = self.open(observed)
        self.assertIn(window.t["unsupported"]["no_uefi"][0], self.texts(window))

    def test_a_refusal_with_the_flag_still_shows_the_warning(self):
        observed = self.computer("bios", uefi=False, pci=VIRTUAL_MACHINE, cmdline=FLAG)
        window = self.open(observed, later=deepcopy(observed))
        self.assert_refused(window)
        self.assertEqual(self.warnings(window), [ITALIAN])
        self.button(window, window.t["check_again"]).click()
        self.assert_refused(window)
        self.assertEqual(self.warnings(window), [ITALIAN])
        self.button(window, "English").click()
        self.assert_refused(window)
        self.assertEqual(self.warnings(window), [ENGLISH])
        self.button(window, window.t["check_again"]).click()
        self.assert_refused(window)
        self.assertEqual(self.warnings(window), [ENGLISH])

    def test_a_repeated_device_beside_a_missing_one_is_refused_with_the_flag(self):
        self.refusal_only = True
        for index, repeated in enumerate(("10de:2520", "10de:228e")):
            with self.subTest(repeated=repeated):
                self.commands.clear()
                self.observations.clear()
                observed = self.computer(f"twice{index}", pci=(*NITRO[:2], repeated, repeated), cmdline=FLAG)
                self.exercise_refusal(observed)
                self.assertIn(repeated, " ".join(self.texts(self.open(observed))))

    def test_a_disk_without_room_for_the_system_is_never_erased(self):
        # Test mode, an occupied disk one sector larger than the EFI
        # partition, and a large second disk that keeps the computer eligible.
        observed = self.computer("tiny", [disk(size=planning.GIB + 512, layout=True), disk(OTHER_DISK)],
                                 pci=VIRTUAL_MACHINE, cmdline=FLAG)
        window = self.open(observed)
        self.assertFalse(window.refused)
        window.go(wizard.STEPS.index("disk"))
        row = next(item for item in window.disk_list.children if item.disk_path == DISK)
        self.assertFalse(row.get_activatable())
        self.assertFalse(window.disk_eligible(DISK))
        # A request that got past the page with a complete form is stopped
        # by the worker's own review, before the first signature is erased.
        window.disk_path = DISK
        window.confirmed_plan = planning.plan(observed, wizard.PROFILE, "iso", DISK)
        window.values.update(password="long enough", password2="long enough", passphrase="long enough",
                             passphrase2="long enough")
        window.online = True
        self.assertIsNone(window.problem("summary"))
        window.begin_install()
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertEqual(self.writes(), [])

    def test_no_button_and_no_step_reaches_a_disk(self):
        self.refusal_only = True
        for index, pci in enumerate((VIRTUAL_MACHINE, NITRO[:3], (*NITRO[:2], NITRO[3]))):
            with self.subTest(pci=pci):
                self.commands.clear()
                self.observations.clear()
                self.exercise_refusal(self.computer(str(index), pci=pci))

    def exercise_refusal(self, observed):
        window = self.open(observed)
        self.assert_refused(window)
        self.assertNotIn("disk", window.stack.names)
        pressed = 0
        for _round in range(3):
            for index in range(len(self.buttons(window))):
                buttons = self.buttons(window)
                if index < len(buttons):
                    buttons[index].click()
                    pressed += 1
                    self.assert_refused(window)
        self.assertGreaterEqual(pressed, 9)
        self.assertGreaterEqual(len(self.observations), 1)
        self.assertEqual([argv for argv in self.commands if argv[0] == "systemctl"][:2],
                         [["systemctl", "poweroff"], ["systemctl", "reboot"]])
        # Not by the hidden bar, a key press or a late call either.
        window.disk_path = DISK
        window.confirmed_plan = planning.plan(observed, wizard.PROFILE, "iso", DISK)
        window.values.update(password="p", password2="p", passphrase="long enough",
                             passphrase2="long enough")
        window.next.sensitive = True
        window.next.click()
        window.advance()
        window.back.click()
        for index in range(len(wizard.STEPS)):
            window.go(index)
            self.assert_refused(window)
        # Navigation cleared the selection and the secrets. Simulate a delayed
        # submit with complete answers so the form itself cannot mask a missing guard.
        window.disk_path = DISK
        window.confirmed_plan = planning.plan(observed, wizard.PROFILE, "iso", DISK)
        window.values.update(password="p", password2="p", passphrase="long enough",
                             passphrase2="long enough")
        window.online = True
        self.assertIsNone(window.problem("summary"))
        window.begin_install()
        self.assert_refused(window)
        window.poll()
        self.assert_refused(window)

    def test_incomplete_pci_scan_cannot_hide_a_second_device(self):
        for index, (field, value) in enumerate((("vendor", None), ("device", None), ("vendor", "xx10de"),
                                                 ("device", "xx2520"), ("device", "0x123"))):
            with self.subTest(field=field, value=value):
                root = write_computer(self.temp / str(index), pci=(*NITRO, "10de:9999"), cmdline=FLAG)
                attribute = root / "bus/pci/devices/0000:04:00.0" / field
                if value is None:
                    attribute.unlink()
                else:
                    attribute.write_text(value)
                observed = observe(root, [disk(layout=True)])
                window = self.open(observed)
                self.assert_refused(window)
                self.assertIn("PCI", " ".join(self.texts(window)))
                self.assertIsNone(planning.hardware_support(observed)["profile"])
                with self.assertRaises(ValueError):
                    planning.review_bootstrap(planning.plan(observed, wizard.PROFILE, "iso", DISK), observed)

    def test_the_firmware_width_is_checked_on_entry_and_before_wiping(self):
        initial = self.computer("original", cmdline=FLAG)
        for index, width in enumerate(("32", None, "malformed")):
            with self.subTest(width=width):
                later = self.computer(str(index), width=width, cmdline=FLAG)
                window = self.open(later)
                self.assert_refused(window)
                for language in ("it", "en"):
                    window.lang = language
                    window.relanguage()
                    self.assertIn("64", " ".join(self.texts(window)))
                self.no_install(initial, later)

    def no_install(self, original, changed):
        window = self.open(original, later=changed)
        self.install(window)
        self.assertEqual(self.writes(), [])
        self.assertFalse(window.wrote)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.button(window, window.t["retry"]).click()
        self.assertFalse(window.confirm_matches())
        self.assertIsNone(window.disk_path)
        self.assertIn(window.stack.get_visible_child_name(), ("disk", "unsupported"))
        self.assertEqual(self.writes(), [])

    def test_revalidate_the_confirmed_disk_even_with_another_large_disk(self):
        for flag in ("", FLAG):
            original = self.computer("nitro" + flag, [disk(layout=True), disk(OTHER_DISK, 250 * GB)], cmdline=flag)
            for key, value in (("size_bytes", 40 * GB), ("size_bytes", 300 * GB), ("attachment_sequence", 8),
                               ("attachment_sequence", None), ("attachment_sequence", True), ("partition_table", "dos"),
                               ("in_use", True), ("read_only", None), ("removable", None), ("transport", "usb"),
                               ("live_medium", True), ("partitions", [])):
                with self.subTest(flag=flag, key=key, value=value):
                    changed = deepcopy(original)
                    changed["storage"][0][key] = value
                    self.no_install(original, changed)
            for key, value in (("efi_partition_bytes", None), ("efi_partition_bytes", 2 * planning.GIB),
                               ("storage", None), ("storage", original["storage"][1:]), ("host_profile", None)):
                with self.subTest(flag=flag, key=key):
                    self.no_install(original, {**original, key: value})
            shifted = deepcopy(original)
            shifted["storage"][0]["partitions"][0]["start_sector"] += 1
            self.no_install(original, shifted)

    def test_a_missing_attachment_or_layout_cannot_be_confirmed(self):
        original = self.computer("nitro", cmdline=FLAG)
        for change in ({"efi_partition_bytes": None}, {"storage": [{**original["storage"][0],
                                                                    "attachment_sequence": None}]}):
            with self.subTest(change=change):
                window = self.open({**original, **change})
                window.go(wizard.STEPS.index("disk"))
                self.assertFalse(window.disk_eligible(DISK))
                self.assertEqual(self.writes(), [])

    def test_boot_media_and_external_disks_cannot_be_selected(self):
        for index, extra in enumerate((disk(STICK), disk(OTHER_DISK, transport="usb"),
                                       {**disk(OTHER_DISK), "rm": None}, {**disk(OTHER_DISK), "ro": None})):
            with self.subTest(extra=extra):
                window = self.open(self.computer(f"small{index}", [disk(size=64 * GB), extra]), boot_disk=STICK)
                self.assert_refused(window)
                window = self.open(self.computer(f"big{index}", [disk(), extra], cmdline=FLAG), boot_disk=STICK)
                window.go(wizard.STEPS.index("disk"))
                self.assertEqual([row.disk_path for row in window.disk_list.children if row.get_activatable()], [DISK])
                self.assertFalse(window.disk_eligible(extra["path"]))

    def test_the_last_listing_cannot_substitute_another_disk(self):
        window = self.open(self.computer("nitro"))
        self.last_sequence = 8
        self.install(window)
        self.assertEqual(self.writes(), [])
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertIn("conferma", " ".join(self.texts(window)))

    def test_the_checkbox_keeps_the_snapshot_shown_on_the_summary(self):
        initial = self.computer("nitro")
        window = self.open(initial)

        def replace_before_click(page):
            if page == "summary":
                initial["storage"][0]["attachment_sequence"] += 1
                self.last_sequence = initial["storage"][0]["attachment_sequence"]

        self.install(window, replace_before_click)
        self.assertFalse(window.wrote)
        self.assertEqual(self.writes(), [])
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertIn("conferma", " ".join(self.texts(window)))

    def test_a_replacement_after_the_wipe_cannot_start_the_bootstrap(self):
        original = self.computer("nitro")
        changed = deepcopy(original)
        changed["storage"][0]["attachment_sequence"] += 1
        window = self.open(original, after_wipe=changed)
        self.install(window)
        self.assertIn(["sgdisk", "--zap-all", DISK], self.writes())
        self.assertEqual(self.installed, [])
        self.assertEqual(window.stack.get_visible_child_name(), "failed")

    def test_limits_are_explained_without_rounding_up(self):
        window = self.open(self.computer("low", memory_mib=8191))
        self.assert_refused(window)
        self.assertIn("8191 MiB", " ".join(self.texts(window)))
        for index, size in enumerate((120 * GB - 1, planning.GIB)):
            window = self.open(self.computer(str(index), [disk(size=size), disk(OTHER_DISK)]))
            window.go(wizard.STEPS.index("disk"))
            row = next(item for item in window.disk_list.children if item.disk_path == DISK)
            self.assertFalse(row.get_activatable())
            self.assertIn(window.t["disk_small"], self.texts(row))
            if size == 120 * GB - 1:
                self.assertIn("< 120 GB", " ".join(self.texts(row)))

    def test_the_worker_reads_the_computer_again_before_the_wipe(self):
        window = self.open(self.computer("nitro"), later=self.computer("changed", pci=NITRO[:3]))
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertEqual(self.writes(), [])
        self.button(window, window.t["retry"]).click()
        self.assert_refused(window)

    def test_the_page_does_not_deny_an_earlier_attempt_that_wrote(self):
        window = self.open(self.computer("nitro"), code=1)
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        window.deps["rediscover"] = lambda: self.computer("changed", pci=NITRO[:3])
        self.button(window, window.t["retry"]).click()
        self.assertEqual(window.stack.get_visible_child_name(), "unsupported")
        texts = self.texts(window)
        self.assertIn(window.t["unsupported_written"], texts)
        for untrue in ("unsupported_body", "unsupported_leave"):
            self.assertNotIn(window.t[untrue], texts)

    def test_checking_again_opens_the_first_page_of_a_supported_computer(self):
        window = self.open(self.computer("bios", secure_boot=True), later=self.computer("nitro"))
        self.assert_refused(window)
        self.button(window, window.t["check_again"]).click()
        self.assertEqual(len(self.observations), 1)
        self.assertEqual(window.stack.get_visible_child_name(), "welcome")
        self.install(window)
        self.assertEqual(self.installed, [DISK])

    def test_a_rescan_that_finds_an_unsupported_computer_leaves_the_disk_page(self):
        window = self.open(self.computer("nitro"), later=self.computer("changed", pci=NITRO[:3]))
        self.button(window, window.t["start"]).click()
        self.button(window, window.t["next"]).click()
        self.button(window, window.t["disk_rescan"]).click()
        self.assert_refused(window)


class Busy(Installer):
    """The bootstrap refuses to start over a mount below /mnt or an open
    mapper. The guided wipe comes before it, so it asks the same guard first,
    and what it finds in use is nobody's to release from here."""

    def guard(self, name, *, mounts=(), mappers=(), broken=False):
        """The installer's real guard, with only the two places it looks at
        moved into a directory: the mount listing and /dev/mapper."""
        share = self.temp / f"share {name}"
        (share / "mapper").mkdir(parents=True)
        (share / "bin").mkdir()
        source = (Path(__file__).resolve().parents[1] / "installer").read_text()
        self.assertEqual(source.count('="/dev/mapper/'), 2)
        (share / "installer").write_text(source.replace('="/dev/mapper/', f'="{share}/mapper/'))
        for mapper in mappers:
            (share / "mapper" / mapper).touch()
        findmnt = share / "bin/findmnt"
        findmnt.write_text("#!/bin/sh\n" + ("exit 1\n" if broken else
                                           "printf '%s\\n' / /run/archiso/bootmnt " + " ".join(mounts) + "\n"))
        findmnt.chmod(0o755)

        def runner(argv, **options):
            environment = {**os.environ, "PATH": f"{share / 'bin'}:{os.environ['PATH']}"}
            with patch.object(subprocess, "Popen", REAL_POPEN):
                return REAL_RUN(argv, env=environment, **options)
        return lambda: run.check_target_idle(share=share, runner=runner)

    def test_a_target_the_bootstrap_would_refuse_is_never_erased(self):
        cases = {
            "mount": ({"mounts": ["/mnt/photos"]}, "umount -R /mnt/photos"),
            "root mount": ({"mounts": ["/mnt", "/mnt/boot"]}, "umount -R /mnt"),
            "cryptroot": ({"mappers": ["cryptroot"]}, "cryptsetup close cryptroot"),
            "cryptvm": ({"mappers": ["cryptvm"]}, "cryptsetup close cryptvm"),
            "unreadable": ({"broken": True}, None),
        }
        for layout in (True, False):
            nitro = self.computer(f"nitro {layout}", [disk(layout=layout), disk(OTHER_DISK, 250 * GB)])
            for name, (facts, command) in cases.items():
                with self.subTest(name=name, layout=layout):
                    window = self.open(nitro, idle=self.guard(f"{name} {layout}", **facts))
                    self.install(window)
                    self.assertEqual(window.stack.get_visible_child_name(), "failed")
                    self.assertEqual((self.writes(), self.released), ([], []))
                    self.assertFalse(window.wrote)
                    text = " ".join(self.texts(window))
                    self.assertIn("non ha scritto niente", text)
                    if command:
                        self.assertIn(command, text)
                    # Trying again changes nothing while it stays in use.
                    self.button(window, window.t["retry"]).click()
                    self.assertEqual(window.stack.get_visible_child_name(), "disk")
                    self.assertEqual((self.writes(), self.released), ([], []))

    def test_the_installer_on_the_stick_asks_that_guard(self):
        # Every other test here injects its own. Nothing is injected on the stick.
        window = wizard.Wizard(None, self.computer("nitro"), wifi_factory=self.no_wifi,
                               online=lambda _timeout: True, boot_disk=lambda: None)
        self.assertIs(window.deps["idle"], run.check_target_idle)
        self.assertIs(window.deps["wipe"], run.wipe_disk)

    def test_an_idle_target_goes_on(self):
        window = self.open(self.computer("nitro"), idle=self.guard("idle", mounts=["/mntelsewhere", "/home/mnt"]))
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "done")
        self.assertIn(["sgdisk", "--zap-all", DISK], self.writes())
        self.assertEqual(self.installed, [DISK])
        # A finished installation is this run's to release, once.
        self.assertEqual(self.released, [True])

    def test_a_guard_that_cannot_run_is_a_refusal(self):
        def cannot(*_arguments, **_options):
            raise subprocess.TimeoutExpired("bash", 30)

        for runner in (cannot, lambda *_a, **_o: subprocess.CompletedProcess([], 127, "", "bash: no such file")):
            with self.assertRaises(run.TargetBusy) as refusal:
                run.check_target_idle(runner=runner)
            self.assertEqual(refusal.exception.commands, ())

    def test_a_failed_bootstrap_releases_its_own_work(self):
        # Its exit cleanup undoes what it recorded as its own. The guided
        # installer cannot tell that from what somebody else mounted.
        window = self.open(self.computer("nitro"), code=1)
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertEqual(self.installed, [DISK])
        self.assertEqual(self.released, [])


class Restarted(Installer):
    def test_a_refusal_after_a_restart_promises_nothing_about_earlier_writes(self):
        # The live session opens the installer again when it exits. The new
        # one cannot know that the last one had begun to erase a disk.
        nitro = self.computer("nitro")
        window = self.open(nitro)
        current = window.deps["rediscover"]

        def interrupted():
            if any(argv[0] == "wipefs" for argv in self.commands):
                raise Stop
            return current()

        window.deps["rediscover"] = interrupted
        with self.assertRaises(Stop):
            self.install(window)
        self.assertIn(["sgdisk", "--zap-all", DISK], self.writes())
        busy = deepcopy(nitro)
        busy["storage"][0]["in_use"] = True
        fresh = self.open(busy)
        promises = {"it": ("com’erano", "i tuoi dati", "sistema di prima", "sistema che c’è già"),
                    "en": ("as they were", "your files", "previous system", "already there")}
        for language, words in promises.items():
            with self.subTest(language=language):
                fresh.lang = language
                fresh.relanguage()
                self.assertEqual(fresh.stack.get_visible_child_name(), "unsupported")
                self.assertFalse(fresh.wrote)
                text = " ".join(self.texts(fresh))
                self.assertIn(fresh.t["unsupported_body"], text)
                for promise in words:
                    self.assertNotIn(promise, text)


class Timing(Installer):
    """A disk scan and the installation run on threads of their own. What a
    slow one answers must never show a page that the other makes false."""

    def never_both(self, window):
        refusal = window.stack.get_visible_child_name() == "unsupported"
        self.assertFalse(refusal and self.writes(), "the refusal page is shown while the disk is being written")

    def test_install_waits_for_the_scan_it_asked_for(self):
        missing = self.computer("missing", pci=NITRO[:3])
        window = self.open(self.computer("nitro"))
        held = Held()

        def rescan_before_the_summary(name):
            if name == "account":
                with patch.object(wizard, "Thread", held):
                    self.button(window.stack.names["disk"], window.t["disk_rescan"]).click()

        # The box is ticked and Install pressed while the scan is still out.
        self.install(window, rescan_before_the_summary)
        self.never_both(window)
        self.assertEqual(window.stack.get_visible_child_name(), "summary")
        self.assertFalse(window.next.sensitive)
        self.assertEqual(window.hint.get_text(), window.t["summary_scanning"])
        window.begin_install()
        self.assertEqual(self.writes(), [])
        # The scan answers: the audio function is gone.
        window.deps["rediscover"] = lambda: missing
        held.run("refresh_disks")
        self.never_both(window)
        self.assert_refused(window)
        self.assertEqual(held.waiting, [])

    def test_an_older_scan_cannot_interrupt_a_running_installation(self):
        missing = self.computer("missing", pci=NITRO[:3])
        window = self.open(self.computer("nitro"))
        held = Held()
        current = window.deps["rediscover"]

        def two_scans(name):
            if name == "disk":
                rescan = self.button(window.stack.names["disk"], window.t["disk_rescan"])
                rescan.click()
                rescan.click()
                # The second answers first. The first is still out.
                held.run("refresh_disks", 1)

        with patch.object(wizard, "Thread", held):
            self.install(window, two_scans)
            self.assertEqual(window.stack.get_visible_child_name(), "install")
            self.assertEqual(len(held.names("install_worker")), 1)
            window.deps["rediscover"] = lambda: missing
            held.run("refresh_disks")
            self.never_both(window)
            self.assertEqual(window.stack.get_visible_child_name(), "install")
            # No new scan starts while the disk is being written, or after.
            window.refresh_disks(rediscover=True)
            self.assertEqual(held.names("refresh_disks"), [])
            window.deps["rediscover"] = current
            held.run("install_worker")
            self.never_both(window)
            self.assertEqual(window.stack.get_visible_child_name(), "done")
            self.assertEqual(self.installed, [DISK])
            window.refresh_disks(rediscover=True)
            self.assertEqual(held.names("refresh_disks"), [])

    def test_a_scan_answering_during_the_installation_is_dropped_even_if_not_waited_for(self):
        # The summary waits for the newest scan. Should that wait ever lapse,
        # the answer still must not replace the progress page.
        missing = self.computer("missing", pci=NITRO[:3])
        window = self.open(self.computer("nitro"))
        held = Held()
        current = window.deps["rediscover"]

        def lapse(name):
            if name == "disk":
                self.button(window.stack.names["disk"], window.t["disk_rescan"]).click()
            if name == "summary":
                window.scan_answered = window.scan_wanted

        with patch.object(wizard, "Thread", held):
            self.install(window, lapse)
            self.assertEqual(window.stack.get_visible_child_name(), "install")
            window.deps["rediscover"] = lambda: missing
            held.run("refresh_disks")
            self.assertEqual(window.stack.get_visible_child_name(), "install")
            self.assertFalse(window.refused)
            window.deps["rediscover"] = current
            held.run("install_worker")
        self.never_both(window)
        self.assertEqual(window.stack.get_visible_child_name(), "done")
        self.assertEqual(self.installed, [DISK])

    def test_a_scan_that_started_before_the_install_cannot_replace_the_last_page(self):
        missing = self.computer("missing", pci=NITRO[:3])
        for code, last in ((0, "done"), (1, "failed")):
            with self.subTest(last=last):
                self.commands.clear()
                window = self.open(self.computer(f"nitro {last}"), code=code)
                held = Held()

                def two_scans(name, window=window, held=held):
                    if name == "disk":
                        with patch.object(wizard, "Thread", held):
                            rescan = self.button(window.stack.names["disk"], window.t["disk_rescan"])
                            rescan.click()
                            rescan.click()
                            held.run("refresh_disks", 1)

                self.install(window, two_scans)
                self.assertEqual(window.stack.get_visible_child_name(), last)
                window.deps["rediscover"] = lambda: missing
                held.run("refresh_disks")
                self.never_both(window)
                self.assertEqual(window.stack.get_visible_child_name(), last)

    def test_retry_opens_no_disk_page_before_the_computer_is_read_again(self):
        nitro = self.computer("nitro", [disk(layout=True), disk(OTHER_DISK, 250 * GB)])
        missing = self.computer("missing", [disk(layout=True), disk(OTHER_DISK, 250 * GB)], pci=NITRO[:3])
        replaced = deepcopy(nitro)
        replaced["storage"][0]["attachment_sequence"] += 1
        for name, later, then in (("unsupported", missing, "unsupported"), ("another disk", replaced, "disk")):
            with self.subTest(name=name):
                window = self.open(nitro, later=later)
                self.install(window)
                self.assertEqual(window.stack.get_visible_child_name(), "failed")
                self.assertEqual(self.writes(), [])
                held = Held()
                with patch.object(wizard, "Thread", held):
                    retry = self.button(window, window.t["retry"])
                    retry.click()
                    # The answer is still out: nothing can be chosen meanwhile.
                    self.assertEqual(window.stack.get_visible_child_name(), "failed")
                    self.assertFalse(retry.sensitive)
                    if then == "unsupported":
                        # What the worker read is what the wizard knows now.
                        self.assertTrue(window.refused)
                        for path in (DISK, OTHER_DISK):
                            self.assertFalse(window.disk_eligible(path))
                    held.run("refresh_disks")
                self.assertEqual(window.stack.get_visible_child_name(), then)
                self.assertEqual(self.writes(), [])

    def test_retry_stays_where_it_is_when_the_computer_cannot_be_read(self):
        window = self.open(self.computer("nitro"), later=self.computer("missing", pci=NITRO[:3]))
        self.install(window)

        def unreadable():
            raise OSError("no reading")

        window.deps["rediscover"] = unreadable
        retry = self.button(window, window.t["retry"])
        retry.click()
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertTrue(retry.sensitive)
        self.assertEqual(self.writes(), [])


class Choice(Installer):
    """The disk erased is the one the operator chose from a reading that
    still holds, and no secret typed before a refusal or an attempt is kept."""

    SECRETS = ("password", "password2", "passphrase", "passphrase2")

    def box(self, window):
        return next(item for item in window.walk() if isinstance(item, fake_gtk.CheckButton))

    def rows(self, window):
        return [row for row in window.disk_list.children if row.get_activatable()]

    def on_summary(self, window, then):
        """Ask for a scan on the account page, tick the summary, then let
        `then` answer it. The walk stops there."""
        held = Held()

        def walk(name):
            if name == "account":
                with patch.object(wizard, "Thread", held):
                    self.button(window.stack.names["disk"], window.t["disk_rescan"]).click()
            if name == "summary":
                self.box(window).click()
                self.assertTrue(window.confirm_matches())
                then()
                held.run("refresh_disks")
                raise Stop

        with self.assertRaises(Stop):
            self.install(window, walk)

    def assert_choice_dropped(self, window, notice):
        self.assertEqual(window.stack.get_visible_child_name(), "disk")
        self.assertIsNone(window.disk_path)
        self.assertIsNone(window.confirmed_plan)
        self.assertFalse(window.next.sensitive)
        self.assertEqual(window.hint.get_text(), window.t[notice])
        window.advance()
        self.assertEqual(window.stack.get_visible_child_name(), "disk")
        window.begin_install()
        self.assertEqual(self.writes(), [])

    def test_a_disk_replaced_at_the_same_path_is_chosen_again(self):
        replacement = self.computer("replaced", [disk(layout=True)])
        replacement["storage"][0]["attachment_sequence"] = 8
        # Every reading after the first, the worker's too, finds the replacement.
        window = self.open(self.computer("blank", [disk()]), later=replacement)
        self.assertEqual(replacement["storage"][0]["size_bytes"], window.observed["storage"][0]["size_bytes"])
        self.on_summary(window, lambda: None)
        self.assert_choice_dropped(window, "disk_changed")
        # The replacement is offered, and erased only once chosen and ticked.
        self.last_sequence = 8
        row, = self.rows(window)
        window.disk_list.select_row(row)
        self.assertEqual(window.hint.get_text(), "")
        self.button(window, window.t["next"]).click()
        self.button(window, window.t["next"]).click()
        self.assertEqual(window.stack.get_visible_child_name(), "summary")
        self.assertFalse(window.next.sensitive)
        self.box(window).click()
        self.button(window, window.t["install"]).click()
        self.assertIn(["sgdisk", "--zap-all", DISK], self.writes())
        self.assertEqual(self.installed, [DISK])

    def test_a_disk_scan_that_fails_drops_the_choice_until_one_succeeds(self):
        nitro = self.computer("nitro")
        window = self.open(nitro)

        def unreadable():
            raise OSError("no reading")

        self.on_summary(window, lambda: window.deps.update(rediscover=unreadable))
        self.assert_choice_dropped(window, "disk_scan_failed")
        self.assertEqual(self.rows(window), [])
        self.assertIn(window.t["disk_scan_failed"], self.texts(window))
        # Again unreadable: still nothing to choose.
        self.button(window, window.t["disk_rescan"]).click()
        self.assert_choice_dropped(window, "disk_scan_failed")
        window.deps["rediscover"] = lambda: nitro
        self.button(window, window.t["disk_rescan"]).click()
        self.assertEqual(window.stack.get_visible_child_name(), "disk")
        self.assertIsNone(window.disk_path)
        self.assertFalse(window.next.sensitive)
        self.assertNotIn(window.t["disk_scan_failed"], self.texts(window))
        row, = self.rows(window)
        window.disk_list.select_row(row)
        self.assertTrue(window.next.sensitive)

    def assert_secrets_forgotten(self, window):
        self.assertEqual(window.stack.get_visible_child_name(), "account")
        for key in self.SECRETS:
            self.assertEqual(window.values[key], "", key)
            self.assertEqual(window.entries[key].get_text(), "", key)
        self.assertFalse(window.next.sensitive)

    def test_a_refusal_forgets_the_passwords_typed_before_it(self):
        nitro = self.computer("nitro")
        missing = self.computer("missing", pci=NITRO[:3])
        window = self.open(nitro, later=missing)
        typed = {}

        def refuse_on_the_summary(name):
            if name == "summary":
                typed.update({key: window.entries[key] for key in self.SECRETS})
                self.button(window.stack.names["disk"], window.t["disk_rescan"]).click()
                self.assert_refused(window)
                raise Stop

        with self.assertRaises(Stop):
            self.install(window, refuse_on_the_summary)
        for key, entry in typed.items():
            self.assertEqual(window.values[key], "", key)
            self.assertEqual(entry.get_text(), "", key)
        window.deps["rediscover"] = lambda: nitro
        self.button(window, window.t["check_again"]).click()
        self.assertEqual(window.stack.get_visible_child_name(), "welcome")
        for label in ("start", "next"):
            self.button(window, window.t[label]).click()
        window.disk_list.select_row(self.rows(window)[0])
        self.button(window, window.t["next"]).click()
        self.assert_secrets_forgotten(window)

    def test_retry_asks_for_the_passwords_again(self):
        window = self.open(self.computer("nitro"), code=1)
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.button(window, window.t["retry"]).click()
        self.assertEqual(window.stack.get_visible_child_name(), "disk")
        window.disk_list.select_row(self.rows(window)[0])
        self.button(window, window.t["next"]).click()
        self.assert_secrets_forgotten(window)


class Allowed(Installer):
    def test_a_blank_disk_needs_no_wipe_but_still_needs_a_fresh_review(self):
        original = self.computer("blank", [disk()])
        changed = deepcopy(original)
        changed["storage"][0]["attachment_sequence"] += 1
        self.install(self.open(original, later=changed))
        self.assertEqual(self.writes(), [])
        self.install(self.open(original))
        self.assertEqual(self.writes(), [DISK])

    def test_a_supported_laptop_installs_as_before(self):
        window = self.open(self.computer("nitro"))
        shown = []
        self.install(window, lambda name: shown.append((name, self.warnings(window))))
        self.assertEqual(shown, [(name, []) for name in (*wizard.STEPS[:5], "done")])
        # The recorder sees the wipe and the bootstrap when they do run.
        self.assertIn(["sgdisk", "--zap-all", DISK], self.writes())
        self.assertEqual(self.installed, [DISK])

    def test_the_flag_goes_on_with_the_warning_on_every_page(self):
        observed = self.computer("vm", [disk(size=40 * GB, layout=True)], pci=VIRTUAL_MACHINE, cmdline=FLAG,
                                 memory_mib=4096, secure_boot=None)
        for code, last in ((0, "done"), (1, "failed")):
            with self.subTest(last=last):
                window = self.open(observed, code=code)
                shown = []
                original = window.install_worker

                def worker(*args, window=window, shown=shown, original=original):
                    shown.append((window.stack.get_visible_child_name(), self.warnings(window)))
                    return original(*args)

                window.install_worker = worker
                self.install(window, lambda name, shown=shown, window=window: shown.append(
                    (name, self.warnings(window))))
                self.assertEqual(shown, [(name, [ITALIAN]) for name in (*wizard.STEPS, last)])
        self.assertEqual(self.installed, [DISK] * 2)
        window = self.open(observed)
        self.button(window, "English").click()
        self.assertEqual(self.warnings(window), [ENGLISH])

    def test_a_rescan_that_ends_on_the_summary_asks_for_the_tick_again(self):
        window = self.open(self.computer("nitro"))
        late = []

        class Later:
            """A rescan whose answer has not come yet."""

            def __init__(self, target, args=(), daemon=None):
                late.append(target)

            def start(self):
                pass

        def box():
            return next(item for item in window.walk() if isinstance(item, fake_gtk.CheckButton))

        def reach_summary(name):
            if name == "account":
                with patch.object(wizard, "Thread", Later):
                    self.button(window.stack.names["disk"], window.t["disk_rescan"]).click()
            if name == "summary":
                box().click()
                self.assertTrue(window.confirm_matches())
                answer, = late
                answer()
                # The tick shown must be the one that counts.
                self.assertEqual(window.stack.get_visible_child_name(), "summary")
                self.assertFalse(box().get_active())
                self.assertFalse(window.confirm_matches())
                self.assertFalse(window.next.sensitive)
                self.assertEqual(self.writes(), [])

        self.install(window, reach_summary)
        self.assertEqual(self.installed, [DISK])
        # After the installation the hidden button starts no scan at all.
        self.assertEqual(window.stack.get_visible_child_name(), "done")
        late.clear()
        with patch.object(wizard, "Thread", Later):
            self.button(window.stack.names["disk"], window.t["disk_rescan"]).click()
        self.assertEqual(late, [])
        self.assertEqual(window.stack.get_visible_child_name(), "done")

    def test_a_rescan_that_finds_the_disk_busy_drops_the_tick_too(self):
        # No row is selected again for a disk that became busy, so nothing
        # but the rescan's own answer can drop the confirmation. The disk
        # read differently from when it was chosen: the choice goes too.
        original = self.computer("nitro", [disk(layout=True), disk(OTHER_DISK, 250 * GB)])
        busy = deepcopy(original)
        busy["storage"][0]["in_use"] = True
        window = self.open(original, later=busy)
        late = []

        def box():
            return next(item for item in window.walk() if isinstance(item, fake_gtk.CheckButton))

        class Reached(Exception):
            pass

        def reach_summary(name):
            if name == "summary":
                box().click()
                self.assertTrue(window.confirm_matches())
                with patch.object(wizard, "Thread", lambda target, **_options: late.append(target) or Now(int)):
                    window.refresh_disks(rediscover=True)
                late.pop()()
                raise Reached

        with self.assertRaises(Reached):
            self.install(window, reach_summary)
        self.assertEqual(window.stack.get_visible_child_name(), "disk")
        self.assertIsNone(window.disk_path)
        self.assertFalse(window.confirm_matches())
        self.assertFalse(window.next.sensitive)
        self.assertEqual(window.hint.get_text(), window.t["disk_changed"])
        self.assertEqual(self.writes(), [])

    def test_the_warning_is_red(self):
        window = self.open(self.computer("vm", pci=VIRTUAL_MACHINE, cmdline=FLAG))
        self.assertEqual(window.test_line.get_text(), ITALIAN)
        self.assertIn("wz-test-line", window.test_line.css_classes)
        style = Path(wizard.__file__).with_suffix(".css").read_text()
        self.assertRegex(style, r"\.wz-test-line \{[^}]*background-color: #b3261e;")


class Notes(unittest.TestCase):
    def test_the_notes_list_the_steps_in_the_order_the_sidebar_shows(self):
        # The order says when the erase is confirmed: after the passwords.
        lines = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8").splitlines()
        start = lines.index("supported one a sidebar shows six steps:")
        steps = []
        for line in lines[start + 1:]:
            number, dot, rest = line.partition(". **")
            if dot and number.isdigit():
                self.assertEqual(int(number), len(steps) + 1)
                steps.append(rest.split("**", 1)[0].rstrip(":"))
            elif steps and line and not line.startswith(" "):
                break
        # The six are followed by the first start on the new disk.
        self.assertEqual(tuple(steps[:len(wizard.STEPS)]), wizard.TEXT["en"]["steps"])
        self.assertEqual(steps[len(wizard.STEPS):], ["First start"])

    BOOTSTRAP = Path(__file__).resolve().parents[1]

    def section(self, path, heading):
        """The lines under one heading, up to the next heading of any level."""
        lines = (self.BOOTSTRAP / path).read_text(encoding="utf-8").splitlines()
        start = lines.index(heading) + 1
        end = next((index for index in range(start, len(lines)) if lines[index].startswith("#")), len(lines))
        return lines[start:end]

    def table(self, path, heading):
        """The first table under a heading, its rows keyed by their first cell."""
        rows = [line for line in self.section(path, heading) if line.startswith("|")]
        self.assertGreater(len(rows), 2, heading)
        cells = [[cell.strip() for cell in row.strip().strip("|").split(" | ")] for row in rows[2:]]
        self.assertTrue(all(len(row) == len(cells[0]) for row in cells), heading)
        return {row[0]: row for row in cells}

    def bullets(self, path, heading):
        """The top-level bullets under a heading, each joined into one line."""
        items = []
        for line in self.section(path, heading):
            if line.startswith("- "):
                items.append(line[2:])
            elif line.startswith("  ") and items:
                items[-1] += " " + line.strip()
        return items

    def test_the_notes_tell_each_route_how_the_erase_is_confirmed(self):
        # What the notes describe: the guided installer takes a tick on its
        # summary and types the path back itself; the terminal asks for it.
        self.assertIn("summary_confirm", wizard.TEXT["en"])
        self.assertEqual(run.answer_bytes("/dev/fixture0", "p", "r", "a").split(b"\n")[0], b"/dev/fixture0")
        retyped = [item for item in self.bullets("README.md", "## Safety principles") if "retyped" in item]
        self.assertEqual(len(retyped), 1)
        trusted = self.table("docs/threat-model.md", "## What is trusted")
        guards = self.table("docs/threat-model.md", "### Accident guards")
        confirmed = [row[0] for name, row in guards.items() if "`confirm_wipe`" in row[1].split(", ")
                     and name.startswith("Every selected disk is confirmed")]
        self.assertEqual(len(confirmed), 1)
        for text in (retyped[0], trusted["The selected disks"][2], confirmed[0]):
            with self.subTest(text=text[:40]):
                self.assertIn("terminal", text)
                self.assertIn("tick", text)
                self.assertIn("guided installer", text)

    def test_the_notes_say_where_secure_boot_is_required(self):
        firmware = {"uefi": True, "fw_platform_size": 64, "secure_boot": False}
        self.assertIsNone(planning.firmware_problem(firmware))
        self.assertEqual(planning.firmware_problem({**firmware, "secure_boot": True}), "secure_boot_on")
        checked = self.table("docs/threat-model.md", "## What is trusted")["The firmware"][2]
        for words in ("`check_uefi`", "64-bit", "Secure Boot", "guided installer", "`--reviewed-plan`",
                      "custosphera.unsupported=test"):
            self.assertIn(words, checked)


if __name__ == "__main__":
    unittest.main()
