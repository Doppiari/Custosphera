"""The fixture host the guest memory contracts share: their constants, helpers and bench.

Not a contract and never run by itself: it holds no test. Every test is in
one of the files listed by PARTS in guest_memory_contract.py.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml

import guest_contract as guest

ROOT = guest.ROOT
ROLE = ROOT / "roles/guest"
HARDWARE = ROOT / "group_vars/all/hardware.yml"
NITRO = yaml.safe_load(HARDWARE.read_text())["host_profiles"]["nitro-3060"]["memory"]
ACTIVE = "Domain: 'lab'\n  balloon.maximum=4194304\n"


BIG = "Domain: 'big'\n  balloon.maximum={}\n"
# The first margin in the reviewed file is Nitro's. Each repetition is valid
# YAML that a plain loader reads as its last line.
HEADROOM = "      host_headroom_mb: 3072\n"
REPEATED_HEADROOM = {
    "nothing kept, then the reviewed margin": "      host_headroom_mb: 0\n" + HEADROOM,
    "the reviewed margin, then nothing kept": HEADROOM + "      host_headroom_mb: 0\n",
    "the reviewed margin twice": HEADROOM * 2,
}
CLOSE = "close programs on the host"
STOP = "stop a virtual machine"
REVIEW = "review the service registrations"
SMALLER = "or choose a smaller size"


def resolve(available: int, request: str = "auto", *, profile: dict[str, Any] | str | None = NITRO,
            active: str = ACTIVE, extra: tuple[str, ...] = (), device: str = "vfio",
            overcommit: bool = False, services: int = 0, floor: int = 4096,
            reservations: str | None = None) -> subprocess.CompletedProcess[str]:
    reserved = {"reserved_mb": services, "reservations": {"svc-fixture": services} if services else {}}
    policy = () if profile is None else ("--profile-json", profile if isinstance(profile, str) else json.dumps(profile))
    return guest.run(
        sys.executable, str(guest.MEMORY), *policy,
        "--memtotal-mb", "31918", "--memavailable-mb", str(available),
        "--floor-mb", str(floor), "--request", request, "--device-profile", device,
        "--overcommit", str(overcommit).lower(),
        "--service-reservations-json", json.dumps(reserved) if reservations is None else reservations,
        *extra, stdin=active,
    )


RECEIPT_TOOL = ROOT / "tools/guest_receipt.py"
RECEIPT = ("schema_version: 1\nname: dev-01\nmemory_mb: 16384\n{request}vcpus: 4\n"
           'vfio: {{"gpu_pci": "01:00.0", "cpu_pinning": {{"enabled": false}}}}\n')
FIXED, AUTO = "memory_request: 16384\n", 'memory_request: "auto"\n'
# Valid YAML a plain loader reads as its last line: the two answers a receipt must never give.
TWO_ANSWERS = {"fixed, then auto": FIXED + AUTO, "auto, then fixed": AUTO + FIXED}


RESERVATIONS = ROOT / "tools/service_reservations.py"
SERVICE = "schema_version: 1\nid: svc-fixture\nvm: svc-fixture\n{memory}registered: true\n"
SMALL, LARGE = "memory_reservation_mb: 4096\n", "memory_reservation_mb: 16384\n"
# A registered service's commitment said twice: valid YAML a plain loader reads as its last line.
TWO_RESERVATIONS = {"smaller, then larger": SMALL + LARGE, "larger, then smaller": LARGE + SMALL,
                    "the same value twice": SMALL * 2}


# The live input remains unreadable until both start locks exist; only the
# confirmed manual transaction, which takes neither, may read it without them.
# Record the resolver's actual argv, the XML handed to libvirt and every start
# attempt. The journal keeps its order: a cursor is a line count, and a read
# returns only later lines that match the requested pattern, as the real tool
# does, each with the monotonic stamp of its age ("@90 text" is 90 seconds old).
STUB = r"""#!{python} -I
import json
import os
import re
import sys
import time
from pathlib import Path

here = Path(__file__).parent
command = Path(__file__).name
args = sys.argv[1:]
with (here / "calls").open("a") as out:
    print(json.dumps([command, *args]), file=out)
# Whether the Machine's own lock was held when this call was made.
with (here / "held").open("a") as out:
    print(json.dumps({{"call": [command, *args], "locked": (here / "machine.lock").is_dir()}}), file=out)
if command == "python":
    if "/proc/meminfo" in args:
        assert (here / "manual").exists() or (here / "gpu.lock").is_dir() and (here / "capacity.lock").is_dir()
        args[args.index("/proc/meminfo")] = str(here / "meminfo")
    os.execv({python!r}, [{python!r}, *args])
elif command == "journal":
    assert "-k" in args
    lines = (here / "journal-data").read_text().splitlines()
    if "--show-cursor" in args:
        assert args[args.index("-n") + 1] == "0"
        if not (here / "no-cursor").exists():
            print(f"-- cursor: s=fixture;i={{len(lines)}}")
    else:
        after = [argument for argument in args if argument.startswith("--after-cursor=")]
        if after and [argument for argument in args if argument.startswith("--since")]:
            # What systemd 261 answers, and the read finds nothing.
            sys.exit("Please specify only one of --since=, --cursor=, --cursor-file=, and --after-cursor=.")
        pattern = [argument[len("--grep="):] for argument in args if argument.startswith("--grep=")]
        later = [re.fullmatch(r"(?:@(-?[0-9]+) )?(.*)", line).groups()
                 for line in lines[int(after[0].rsplit("=", 1)[1]) if after else 0:]]
        found = [(int(age or 0), text) for age, text in later if not pattern or re.search(pattern[0], text)]
        if not found:
            sys.exit(1)
        now = time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000
        for age, text in found:
            if args[args.index("-o") + 1] == "json":
                assert "--output-fields=MESSAGE" in args
                print(json.dumps({{"MESSAGE": text, "__MONOTONIC_TIMESTAMP": str(now - age * 1000000),
                                  "__CURSOR": "s=fixture", "_BOOT_ID": "fixture"}}))
            else:
                print(text)
elif args[0] == "domstats":
    print((here / "domstats").read_text() if (here / "domstats").exists() else {active!r})
elif args[0] == "dumpxml":
    assert args[1] == "--inactive"
    sys.stdout.write((here / "inactive.xml").read_text())
    counter = here / "dumps"
    number = int(counter.read_text()) + 1 if counter.exists() else 1
    counter.write_text(str(number))
    if (here / "failed-dump").exists() and number == int((here / "failed-dump").read_text()):
        sys.exit("error: failed to get domain 'dev-01'")
elif args[0] == "define":
    assert args[1] == "--validate"
    counter = here / "defines"
    number = int(counter.read_text()) + 1 if counter.exists() else 1
    counter.write_text(str(number))
    if (here / "refused-define").exists() and number == int((here / "refused-define").read_text()):
        sys.exit("error: Failed to define domain from the given file")
    for name in ("defined.xml", "inactive.xml"):
        (here / name).write_bytes(Path(args[2]).read_bytes())
    if (here / "pressure").exists():
        (here / "pressure").replace(here / "meminfo")
elif args[0] == "domstate":
    # The domain is shut off until something launches it; what goes wrong
    # with the state query goes wrong after a launch.
    launched = (here / "launched").exists()
    if launched and (here / "unreadable-state").exists():
        sys.exit("error: failed to get domain 'dev-01'")
    if launched and (here / "state-then-error").exists() and "--reason" in args:
        print("shut off (crashed)")
        sys.exit("error: failed to get domain 'dev-01'")
    stopped = (here / "stopped").exists()
    state = "running" if launched and not stopped else "shut off"
    reason = "booted" if state == "running" else "crashed" if stopped else "shutdown"
    print(f"{{state}} ({{reason}})" if "--reason" in args else state)
elif args[0] == "autostart":
    if (here / "lose-saved-receipt").exists():
        for saved in here.glob("privatestack-reconfigure.dev-01.*/source-state.yml"):
            saved.unlink()
    sys.exit(int((here / "rollback").exists()))
elif args[0] == "start":
    assert (here / "gpu.lock").is_dir() and (here / "capacity.lock").is_dir()
    (here / "launched").touch()
    if (here / "kill").exists():
        with (here / "journal-data").open("a") as journal:
            journal.write((here / "kill").read_text())
        (here / "stopped").touch()
    if (here / "refused-start").exists():
        (here / "stopped").touch()
        sys.exit("error: Failed to start domain 'dev-01'")
else:
    sys.exit(2)
"""

# A second data disk the libvirt schema accepts, and what libvirt adds to a disk
# it has defined: outside the managed fields, part of the document all the same.
SECOND_DISK = ('    <disk type="file" device="disk">\n      <driver name="qemu" type="qcow2"/>\n'
               '      <source file="/var/lib/libvirt/images/other.qcow2"/>\n'
               '      <target dev="vdb" bus="virtio"/>\n    </disk>\n')
TARGET = '      <target dev="vda" bus="virtio"/>\n'
ADDRESS = '      <address type="pci" domain="0x0000" bus="0x04" slot="0x00" function="0x0"/>\n'
MODEL = '      <model type="virtio"/>\n'
PENDING = "no pending disk expansion"
JOURNAL_READ = ["-k", "--after-cursor=s=fixture;i=0", "--no-pager", "-o", "json", "--output-fields=MESSAGE",
                "--grep=oom-kill:|Out of memory: Killed process"]


def disks(xml: str) -> list[tuple[str | None, ...]]:
    """Every disk of a domain document, in order: source and target."""
    return [(disk.get("device"), disk.find("source").get("file"), disk.find("target").get("dev"))
            for disk in ET.fromstring(xml).findall("./devices/disk")]


def cable(xml: str, link: str) -> str:
    """The same document with this link in its one interface, where libvirt writes it."""
    if xml.count(MODEL) != 1:
        raise AssertionError("the document has not one virtio interface")
    return xml.replace(MODEL, f"{MODEL}      {link}\n") if link else xml


OOM = (r"oom-kill:constraint=CONSTRAINT_NONE,global_oom,task_memcg=/machine.slice/"
       r"machine-qemu\x2d4\x2ddev\x2d01.scope,task=qemu-system-x86,pid=123")
MESSAGE = "The host ran out of memory while starting dev-01"
UNBOUND = "does not describe the inactive domain dev-01"


class Bench(unittest.TestCase):
    """dev-01 on the fixture host: the real task files, a recording libvirt, a journal and a receipt."""

    rendered: tuple[str, str] | None = None

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = root = Path(temporary.name)
        for command in ("python", "domain", "journal"):
            path = root / command
            path.write_text(STUB.format(python=sys.executable, active=ACTIVE))
            path.chmod(0o700)
        spec, store, report, profiles, trust = guest.vfio_fixture(root)
        plan = guest.build_plan(root, spec, store)
        vfio = guest.build_vfio_plan(plan, report, profiles, trust)
        self.assertEqual(vfio.returncode, 0, vfio.stderr)
        self.plan = dict(plan, name="dev-01", image_min_memory_mb=4096,
                         **{key: str(root / path) for key, path in {
                             "gpu_lock_path": "gpu.lock", "capacity_lock_path": "capacity.lock",
                             "state_path": "state.yml", "xml_path": "managed.xml"}.items()})
        self.variables = {
            **yaml.safe_load((ROLE / "defaults/main.yml").read_text()),
            "guest_plan": self.plan, "guest_vfio": json.loads(vfio.stdout),
            "guest_host_profile_report_path": str(report), "guest_repository_root": str(ROOT),
            "guest_tmp_root": str(root), "guest_service_receipt_root": str(root / "receipts"),
            "guest_python_bin": str(root / "python"), "guest_virsh_bin": str(root / "domain"),
            "guest_virt_xml_validate_bin": "/usr/bin/true", "guest_operation": "start",
            "guest_mkdir_bin": "/usr/bin/mkdir", "guest_rmdir_bin": "/usr/bin/rmdir",
            "guest_transaction_complete": True, "guest_domain_state": "shut off",
            "guest_state_stat": {"stat": {"exists": True}}, "guest_wait_for_qga": False,
            "hyperlab_looking_glass_spice_socket_dir": str(root),
            "ansible_facts": {"memtotal_mb": 31918, "memory_mb": {"nocache": {"free": 28000}}},
            "host_profiles": yaml.safe_load(HARDWARE.read_text())["host_profiles"],
        }
        (root / "meminfo").write_text("MemFree: 42 kB\nMemAvailable: 15361023 kB\nSwapFree: 99999999 kB\n")
        # Run the real tasks with temporary files, no root ownership, a short
        # retry window and fixture substitutes for unrelated hardware checks.
        for filename in ("start.yml", "memory.yml", "reconfigure.yml", "receipt.yml"):
            tasks = yaml.safe_load((ROLE / "tasks" / filename).read_text())
            for task in guest.walk_tasks(tasks):
                argv = task.get("ansible.builtin.command", {}).get("argv", [])
                if isinstance(argv, list) and "/usr/bin/journalctl" in argv:
                    argv[argv.index("/usr/bin/journalctl")] = str(root / "journal")
                if task.get("register") == "guest_start_state":
                    task.update(retries=1, delay=0)
                for module in ("ansible.builtin.copy", "ansible.builtin.template"):
                    if module in task:
                        task[module].pop("owner", None)
                        task[module].pop("group", None)
            (root / filename).write_text(yaml.safe_dump(tasks, sort_keys=False))
        (root / "domain.xml.j2").write_bytes((ROLE / "templates/domain.xml.j2").read_bytes())
        validation = yaml.safe_load((ROLE / "tasks/validate.yml").read_text())
        binding = next(t for t in validation if "guest_resolved_memory_mb" in t.get("ansible.builtin.set_fact", {}))
        (root / "validate.yml").write_text(yaml.safe_dump([binding]))
        for filename in ("inspect.yml", "vfio-registry.yml"):
            (root / filename).write_text("[]\n")

    def play(self, tasks: list[dict[str, Any]], *options: str, **variables: Any) -> subprocess.CompletedProcess[str]:
        play = {"hosts": "localhost", "connection": "local", "gather_facts": False,
                "vars": {**self.variables, **variables}, "tasks": tasks}
        result = guest.run_playbook(self.root, [play], {}, *options)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def source_xml(self, size: int) -> str:
        """The managed XML as creation wrote it for this plan: the real template, rendered once."""
        if Bench.rendered is None:
            target = self.root / "rendered.xml"
            self.play([{"ansible.builtin.template": {"src": "domain.xml.j2", "dest": str(target)}}],
                      guest_resolved_memory_mb=16384)
            Bench.rendered = target.read_text(), str(self.root)
        text, origin = Bench.rendered
        text = text.replace(origin, str(self.root))
        self.assertEqual(text.count(">16384<"), 2)
        return text.replace(">16384<", f">{size}<")

    def start(self, *, size: int = 16384, check: bool = False, earlier: str = "", kill: str | None = None,
              recorded: dict[str, Any] | None = None, managed: str | None = None, inactive: str | None = None,
              receipt: str | None = None, entry: list[dict[str, Any]] | None = None) -> str:
        """One managed start of dev-01, whose receipt says auto unless `recorded` says otherwise."""
        root = self.root
        state = {"name": "dev-01", "resource_profile": None, "memory_mb": size, "memory_request": "auto",
                 "vcpus": self.plan["vcpus"], "disk_gib": self.plan["disk_gib"], **(recorded or {})}
        if state["memory_request"] is None:  # a receipt written before the request was recorded
            del state["memory_request"]
        self.variables["guest_existing_state"] = state
        guest.write_yaml(root / "state.yml", state)
        if receipt is not None:  # the bytes on disk, whatever a loader would make of them
            (root / "state.yml").write_text(receipt)
        self.receipt = (root / "state.yml").read_bytes()
        self.source = self.source_xml(size)
        self.defined = self.source if inactive is None else inactive
        (root / "managed.xml").write_text(self.source if managed is None else managed)
        (root / "inactive.xml").write_text(self.defined)
        (root / "journal-data").write_text(earlier)
        (root / "launched").unlink(missing_ok=True)  # inspected shut off, as guest_domain_state says
        if kill is not None:
            (root / "kill").write_text(kill + "\n" if kill else "")
        evidence = ("{{ {'sizing': guest_memory_evidence | default(none),"
                    " 'fit': guest_memory_fit_evidence | default(none)} | to_json }}")
        result = self.play([
            {"block": entry or [{"ansible.builtin.include_tasks": "start.yml"}],
             "rescue": [{"ansible.builtin.copy": {
                 "dest": str(root / "failure"), "content": "{{ ansible_failed_result.msg }}"},
                 "check_mode": False}]},
            {"ansible.builtin.copy": {"dest": str(root / "evidence.json"), "content": evidence},
             "check_mode": False},
        ], *(["--check"] if check else []))
        self.output = result.stdout
        log = root / "calls"
        self.calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        self.domain = [call[1:] for call in self.calls if call[0] == "domain"]
        self.journal = [call[1:] for call in self.calls if call[0] == "journal"]
        held = root / "held"
        self.held = [json.loads(line) for line in held.read_text().splitlines()] if held.exists() else []
        for lock in ("gpu.lock", "capacity.lock"):
            self.assertFalse((root / lock).exists(), lock)
        self.committed = yaml.safe_load((root / "state.yml").read_text()) if (root / "state.yml").exists() else None
        self.evidence = json.loads((root / "evidence.json").read_text())
        return (root / "failure").read_text() if (root / "failure").exists() else ""

    def commands(self) -> list[str]:
        return [argv[0] for argv in self.domain]

    def untouched(self) -> None:
        """Nothing persistent changed, nothing was launched and no workspace was left behind."""
        self.assertFalse({"define", "start", "autostart"} & set(self.commands()), self.domain)
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.assertEqual((self.root / "inactive.xml").read_text(), self.defined)
        self.assertEqual(list(self.root.glob("privatestack-reconfigure.*")), [])

    def again(self) -> None:
        """Forget what the last run recorded."""
        for name in ("calls", "held", "failure", "defines", "dumps"):
            (self.root / name).unlink(missing_ok=True)

    def reviewed_profiles(self, change: Any = None) -> dict[str, Any]:
        """Hand the role a reviewed profile file of the fixture's own, and the same policy as a variable."""
        profiles = yaml.safe_load(HARDWARE.read_text())
        if change is not None:
            change(profiles["host_profiles"]["nitro-3060"]["memory"])
        guest.write_yaml(self.root / "hardware.yml", profiles)
        self.variables.update(guest_host_profiles_file=str(self.root / "hardware.yml"),
                              host_profiles=profiles["host_profiles"])
        return profiles

    def reconfigure(self, **variables: Any) -> None:
        """Enter the offline transaction directly, as the named operation would."""
        self.variables.update(guest_capacity_lock_acquire={"rc": 0}, guest_resolved_memory_mb=8192, **variables)
        (self.root / "start.yml").write_bytes((self.root / "reconfigure.yml").read_bytes())


LOAD = "Load existing managed state when present"
LOCK = "Acquire the per-VM operation lock"
LOCKED_FIRST = "Check whether the operation lock already exists"
LOCKED_LAST = "Execute the selected operation under the lifecycle locks"
RECHECK = "Require the receipt this operation first read, now under the lock"
CHANGED = "changed after this start first read it and before it held the Machine's lock"
