#!/usr/bin/env python3
"""Exercise the live guest budget and start tasks against a busy fixture host."""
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
CLOSE = "close programs on the host"
STOP = "stop a virtual machine"
SMALLER = "or choose a smaller size"


def resolve(available: int, request: str = "auto", *, profile: dict[str, Any] | str = NITRO,
            active: str = ACTIVE, extra: tuple[str, ...] = (), device: str = "vfio",
            overcommit: bool = False) -> subprocess.CompletedProcess[str]:
    return guest.run(
        sys.executable, str(guest.MEMORY), "--profile-json", profile if isinstance(profile, str) else json.dumps(profile),
        "--memtotal-mb", "31918", "--memavailable-mb", str(available),
        "--floor-mb", "4096", "--request", request, "--device-profile", device,
        "--overcommit", str(overcommit).lower(), *extra, stdin=active,
    )


class Budget(unittest.TestCase):
    def test_incident(self) -> None:
        result = resolve(15000)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["resolved_memory_mb"], 10 * 1024)
        self.assertEqual(evidence["memavailable_mb"], 15000)
        self.assertEqual(evidence["host_headroom_mb"], 3072)
        self.assertEqual(evidence["limiting_factor"], "available")

    def test_limits(self) -> None:
        for active, limit, size in [(ACTIVE, "ceiling", 16384),
                                    ("Domain: 'other'\n  balloon.maximum=16777216\n", "budget", 11264)]:
            with self.subTest(limit=limit):
                result = resolve(28000, active=active)
                self.assertEqual(result.returncode, 0, result.stderr)
                evidence = json.loads(result.stdout)
                self.assertEqual(evidence["limiting_factor"], limit)
                self.assertEqual(evidence["resolved_memory_mb"], size)

    def refused(self, result: subprocess.CompletedProcess[str], numbers: tuple[int, ...],
                advice: str, absent: tuple[str, ...]) -> None:
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertNotIn("/", result.stderr)
        for value in numbers:
            self.assertIn(f"{value} MiB", result.stderr)
        self.assertTrue(result.stderr.rstrip().endswith(f"— {advice}."), result.stderr)
        for words in absent:
            self.assertNotIn(words, result.stderr)

    def refusal(self, available: int, request: str, asked: int, *, fits: bool = True) -> None:
        """The host's programs are the limit: what was asked, what is free, what the host keeps."""
        self.refused(resolve(available, request), (asked, available, 3072),
                     f"{CLOSE} {SMALLER}" if fits else CLOSE, (STOP,))

    def test_explicit(self) -> None:
        self.refusal(15000, "16384", 16384)
        # 15000 - 3072 - 512 - 256. The running domain is already in MemAvailable.
        self.refusal(15000, "11161", 11161)
        for size in (11160, 17000):
            result = resolve(15000 if size == 11160 else 28000, str(size))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["resolved_memory_mb"], size)

    def test_promised(self) -> None:
        # 31918 - 2048 - 2 * 512 - 256 - 4096: free now, but already promised.
        self.refused(resolve(31000, "26000"), (26000, 24494, 4096), f"{STOP} {SMALLER}", (CLOSE, "31000"))
        self.assertEqual(resolve(31000, "24494").returncode, 0)
        # 28590 - 25600 leaves less than the image needs: no smaller size exists.
        self.refused(resolve(28000, active=BIG.format(25600 * 1024)), (4096, 2990, 25600), STOP, (CLOSE, SMALLER))
        for request, asked in (("auto", 4096), ("8192", 8192)):
            with self.subTest(request=request):
                result = resolve(28000, request, active=BIG.format(30720 * 1024))
                self.refused(result, (asked, 30720), STOP, (CLOSE, SMALLER, "only"))
                self.assertIn("nothing is left", result.stderr)
                self.assertNotRegex(result.stderr, r"-[0-9]")

    def test_below_image_minimum(self) -> None:
        for available in (28000, 5000):
            with self.subTest(available=available):
                self.refused(resolve(available, "2048"), (2048, 4096), "choose a larger size", (CLOSE, STOP, SMALLER))
        result = resolve(28000, extra=("--recorded-mb", "2048"))
        self.refused(result, (4096, 2048), "reconfigure it or give it a fixed size", (CLOSE, STOP, SMALLER))

    def test_floor(self) -> None:
        self.refusal(7000, "auto", 4096, fits=False)
        self.refusal(7935, "auto", 4096, fits=False)
        self.refusal(7000, "8192", 8192, fits=False)
        self.assertEqual(json.loads(resolve(7936).stdout)["resolved_memory_mb"], 4096)

    def test_standard(self) -> None:
        # No VFIO cost for a standard candidate: 15000 - 3072 - 512.
        self.assertEqual(resolve(15000, "11416", device="standard").returncode, 0)
        beyond = (11417, 15000, 3072), f"{CLOSE} {SMALLER}", (STOP,)
        self.refused(resolve(15000, "11417", device="standard"), *beyond)
        # Promises beyond physical RAM never lift the limit of what is free now.
        generous = {**NITRO, "standard_overcommit_ratio": 1.5}
        result = resolve(15000, profile=generous, device="standard", overcommit=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["selected_remaining_mb"], 39173)
        self.assertEqual((evidence["limiting_factor"], evidence["resolved_memory_mb"]), ("available", 11264))
        self.refused(resolve(15000, "11417", profile=generous, device="standard", overcommit=True), *beyond)

    def test_recorded(self) -> None:
        recorded = ("--recorded-mb", "8192")
        for request in ("auto", "8192"):
            result = resolve(15000, request, extra=recorded)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["resolved_memory_mb"], 8192)
        self.assertEqual(resolve(15000, "6144", extra=recorded).returncode, 2)

    def test_invalid_inputs(self) -> None:
        for available in (-1, 31919):
            self.assertEqual(resolve(available).returncode, 2)
        for invalid in (-1, True, "3072", None):
            self.assertEqual(resolve(15000, profile={**NITRO, "host_headroom_mb": invalid}).returncode, 2)
        missing = dict(NITRO)
        missing.pop("host_headroom_mb")
        self.assertEqual(resolve(15000, profile=missing).returncode, 2)
        self.assertEqual(resolve(15000, extra=("--memavailable-mb", "28000")).returncode, 2)

    def test_duplicate_policy(self) -> None:
        repeated = '{"host_headroom_mb": 0, ' + json.dumps(NITRO)[1:]
        result = resolve(15000, profile=repeated)
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate", result.stderr)


# The live input remains unreadable until both start locks exist; only the
# confirmed manual transaction, which takes neither, may read it without them.
# Record the resolver's actual argv, the XML handed to libvirt and every start
# attempt.
STUB = r'''#!{python} -I
import json
import os
import sys
from pathlib import Path

here = Path(__file__).parent
command = Path(__file__).name
args = sys.argv[1:]
with (here / "calls").open("a") as out:
    print(json.dumps([command, *args]), file=out)
if command == "python":
    if "/proc/meminfo" in args:
        assert (here / "manual").exists() or (here / "gpu.lock").is_dir() and (here / "capacity.lock").is_dir()
        args[args.index("/proc/meminfo")] = str(here / "meminfo")
    os.execv({python!r}, [{python!r}, *args])
elif command == "journal":
    print((here / "journal-data").read_text())
elif args[0] == "domstats":
    print((here / "domstats").read_text() if (here / "domstats").exists() else {active!r})
elif args[0] == "define":
    assert args[1] == "--validate"
    (here / "defined.xml").write_bytes(Path(args[2]).read_bytes())
    if (here / "pressure").exists():
        (here / "pressure").replace(here / "meminfo")
elif args[0] == "domstate":
    if (here / "unreadable-state").exists():
        sys.exit("error: failed to get domain 'dev-01'")
    print("shut off (crashed)" if "--reason" in args else
          "shut off" if (here / "journal-data").exists() else "running")
elif args[0] == "autostart":
    sys.exit(int((here / "rollback").exists()))
elif args[0] == "start":
    assert (here / "gpu.lock").is_dir() and (here / "capacity.lock").is_dir()
    if (here / "refused-start").exists():
        sys.exit("error: Failed to start domain 'dev-01'")
else:
    sys.exit(2)
'''

OOM = (r"oom-kill:constraint=CONSTRAINT_NONE,global_oom,task_memcg=/machine.slice/"
       r"machine-qemu\x2d4\x2ddev\x2d01.scope,task=qemu-system-x86,pid=123")
MESSAGE = "The host ran out of memory while starting dev-01"


class Start(unittest.TestCase):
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
        for filename in ("start.yml", "memory.yml", "reconfigure.yml"):
            tasks = yaml.safe_load((ROLE / "tasks" / filename).read_text())
            for task in guest.walk_tasks(tasks):
                argv = task.get("ansible.builtin.command", {}).get("argv", [])
                if argv and argv[0] == "/usr/bin/journalctl":
                    argv[0] = str(root / "journal")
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

    def start(self, *, size: int = 16384, check: bool = False, journal: str | None = None,
              recorded: dict[str, Any] | None = None) -> str:
        root = self.root
        state = {"name": "dev-01", "resource_profile": None, "memory_mb": size,
                 "vcpus": self.plan["vcpus"], "disk_gib": self.plan["disk_gib"], **(recorded or {})}
        self.variables["guest_existing_state"] = state
        guest.write_yaml(root / "state.yml", state)
        (root / "managed.xml").write_text("<original/>")
        if journal is not None:
            (root / "journal-data").write_text(journal)
        play = {
            "hosts": "localhost", "connection": "local", "gather_facts": False, "vars": self.variables,
            "tasks": [{"block": [{"ansible.builtin.include_tasks": "start.yml"}],
                       "rescue": [{"ansible.builtin.copy": {
                           "dest": str(root / "failure"), "content": "{{ ansible_failed_result.msg }}"},
                           "check_mode": False}]}],
        }
        result = guest.run_playbook(root, [play], {}, *(["--check"] if check else []))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.output = result.stdout
        log = root / "calls"
        self.calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        self.domain = [call[1:] for call in self.calls if call[0] == "domain"]
        for lock in ("gpu.lock", "capacity.lock"):
            self.assertFalse((root / lock).exists(), lock)
        self.committed = yaml.safe_load((root / "state.yml").read_text())
        return (root / "failure").read_text() if (root / "failure").exists() else ""

    def test_check_mode(self) -> None:
        self.assertEqual(self.start(check=True), "", self.output)
        resolver, = [call for call in self.calls if call[1] == str(guest.MEMORY)]
        self.assertEqual(resolver[resolver.index("--memavailable-mb") + 1], "15000")
        self.assertEqual(resolver[resolver.index("--request") + 1], "auto")
        self.assertRegex(self.output, r"would start dev-01 with 10240 MiB after the live capacity check, "
                                      r"reduced from 16384 MiB and kept at later starts\.")
        self.assertEqual([argv[0] for argv in self.domain], ["domstats"])
        self.assertEqual(self.committed["memory_mb"], 16384)

    def test_invalid_read(self) -> None:
        with (self.root / "meminfo").open("a") as out:
            out.write("MemAvailable: 28000000 kB\n")
        self.assertTrue(self.start())
        self.assertNotIn(["start", "dev-01"], self.domain)

    def test_linked_read(self) -> None:
        path = self.root / "meminfo"
        path.symlink_to(path.rename(self.root / "redirected"))
        self.assertTrue(self.start())
        self.assertNotIn(["start", "dev-01"], self.domain)

    def reconfigure(self, **variables: Any) -> None:
        """Enter the offline transaction directly, as the named operation would."""
        self.variables.update(guest_capacity_lock_acquire={"rc": 0}, guest_resolved_memory_mb=8192, **variables)
        (self.root / "start.yml").write_bytes((self.root / "reconfigure.yml").read_bytes())

    def test_manual_confirmation(self) -> None:
        self.reconfigure(guest_operation="reconfigure", guest_confirm_reconfigure="another")
        self.assertIn("guest_confirm_reconfigure=dev-01", self.start())
        self.assertEqual(self.calls, [])

    def test_unconfirmed_reduction_only(self) -> None:
        """Without confirmation a start may only make an automatic Machine smaller."""
        self.reconfigure()
        plan, variables = dict(self.plan), dict(self.variables)
        for name, (requested, changed, recorded) in {
            "fixed size": ({"memory_request": 16384}, {}, {}),
            "not smaller": ({}, {"guest_resolved_memory_mb": 16384}, {}),
            "no capacity lock": ({}, {"guest_capacity_lock_acquire": {"rc": 1}}, {}),
            "other vcpus": ({}, {}, {"vcpus": plan["vcpus"] + 1}),
            "other profile": ({}, {}, {"resource_profile": "heavy"}),
            "other operation": ({}, {"guest_operation": "shutdown"}, {}),
        }.items():
            with self.subTest(name):
                self.plan.clear()
                self.plan.update(plan, **requested)
                self.variables.clear()
                self.variables.update(variables, **changed)
                (self.root / "failure").unlink(missing_ok=True)
                (self.root / "calls").unlink(missing_ok=True)
                self.assertIn("guest_confirm_reconfigure=dev-01", self.start(recorded=recorded))
                self.assertEqual(self.calls, [])

    def test_confirmed_reconfiguration_resolves_again(self) -> None:
        """The way back from a reduction: no recorded ceiling, today's reading."""
        self.reconfigure(guest_operation="reconfigure", guest_confirm_reconfigure="dev-01")
        (self.root / "manual").touch()
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        self.assertEqual(self.start(size=10240), "", self.output)
        resolver, = [call for call in self.calls if call[1] == str(guest.MEMORY)]
        self.assertEqual(resolver[resolver.index("--request") + 1], "auto")
        self.assertFalse([argument for argument in resolver if argument.startswith("--recorded-mb")])
        self.assertEqual(self.committed["memory_mb"], 16384)

    def test_shrink(self) -> None:
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)
        xml = (self.root / "managed.xml").read_bytes()
        self.assertEqual(xml, (self.root / "defined.xml").read_bytes())
        for tag in ("memory", "currentMemory"):
            node = ET.fromstring(xml).find(tag)
            self.assertIsNotNone(node)
            self.assertEqual((node.attrib["unit"], node.text), ("MiB", "10240"))
        commands = [argv[0] for argv in self.domain]
        self.assertLess(commands.index("define"), commands.index("start"))
        self.assertRegex(self.output, r"dev-01 was reduced from 16384 MiB to 10240 MiB because the host has less "
                                      r"memory available\. It keeps 10240 MiB at later starts until "
                                      r"playbooks/vm-reconfigure\.yml")
        # A later start on an idle host keeps the reduced size: no second definition.
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        self.assertEqual(self.start(size=10240), "", self.output)
        self.assertNotIn("dev-01 was reduced", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)
        resolver = [call for call in self.calls if call[1] == str(guest.MEMORY)][-1]
        self.assertIn("--recorded-mb=10240", resolver)
        self.assertEqual([argv[0] for argv in self.domain].count("define"), 1)
        self.assertEqual([argv[0] for argv in self.domain].count("start"), 2)

    def test_reduction_names_its_cause(self) -> None:
        """Plenty is free: what other virtual machines hold, or a lower profile maximum, decides."""
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        (self.root / "domstats").write_text(BIG.format(16384 * 1024))
        self.assertEqual(self.start(), "", self.output)
        self.assertIn("dev-01 was reduced from 16384 MiB to 11264 MiB because other virtual machines hold or "
                      "reserve more memory.", self.output)
        (self.root / "domstats").unlink()
        profile = yaml.safe_load(Path(self.variables["guest_host_profile_report_path"]).read_text())["host_profile"]
        self.variables["host_profiles"][profile]["memory"]["max_auto_memory_mb"] = 8192
        self.assertEqual(self.start(size=11264), "", self.output)
        self.assertIn("dev-01 was reduced from 11264 MiB to 8192 MiB because the host profile allows an automatic "
                      "Machine less memory.", self.output)

    def test_rollback(self) -> None:
        (self.root / "rollback").touch()
        self.assertIn("reconfiguration failed", self.start())
        self.assertEqual((self.root / "defined.xml").read_text(), "<original/>")
        self.assertEqual((self.root / "managed.xml").read_text(), "<original/>")
        self.assertEqual(self.committed["memory_mb"], 16384)
        self.assertNotIn(["start", "dev-01"], self.domain)

    def test_pressure_during_commit(self) -> None:
        (self.root / "pressure").write_text("MemAvailable: 5120000 kB\n")
        self.assertTrue(self.start())
        self.assertEqual(self.committed["memory_mb"], 10240)
        self.assertIn("dev-01 was reduced from 16384 MiB to 10240 MiB", self.output)
        self.assertNotIn(["start", "dev-01"], self.domain)

    def test_explicit(self) -> None:
        self.plan["memory_request"] = 16384
        self.assertIn("close programs on the host or choose a smaller size", self.start())
        self.assertEqual(self.committed["memory_mb"], 16384)
        self.assertEqual([argv[0] for argv in self.domain], ["domstats"])

    def test_fitting(self) -> None:
        self.assertEqual(self.start(size=8192), "", self.output)
        self.assertEqual([argv[0] for argv in self.domain], ["domstats", "start", "domstate"])
        self.assertEqual(self.committed["memory_mb"], 8192)

    def test_oom(self) -> None:
        self.assertEqual(self.start(size=8192, journal=OOM), MESSAGE, self.output)
        self.assertIn(["domstate", "--reason", "dev-01"], self.domain)
        journal, = [argv for argv in self.calls if argv[0] == "journal"]
        self.assertIn("-k", journal)
        self.assertIn("--since=-1min", journal)

    def test_killed_inside_the_start_command(self) -> None:
        """Libvirt can still be starting QEMU when the kernel kills it: the wait never runs."""
        (self.root / "refused-start").touch()
        self.assertEqual(self.start(size=8192, journal=OOM), MESSAGE, self.output)
        self.assertEqual(self.domain[-2:], [["start", "dev-01"], ["domstate", "--reason", "dev-01"]])

    def test_start_command_refused(self) -> None:
        """Another failure of the start command keeps libvirt's own words."""
        (self.root / "refused-start").touch()
        failure = self.start(size=8192, journal=OOM.replace("01.scope", "011.scope"))
        self.assertIn("shut off (crashed); error: Failed to start domain 'dev-01'", failure, self.output)
        self.assertNotIn(MESSAGE, failure)
        self.assertEqual(self.domain[-2:], [["start", "dev-01"], ["domstate", "--reason", "dev-01"]])

    def test_state_unreadable(self) -> None:
        """Without a state that says shut off, a kill line alone proves nothing."""
        for name in ("refused-start", "unreadable-state"):
            (self.root / name).touch()
        failure = self.start(size=8192, journal=OOM)
        self.assertIn("Libvirt reported error: failed to get domain 'dev-01'; "
                      "error: Failed to start domain 'dev-01'.", failure, self.output)
        self.assertFalse([call for call in self.calls if call[0] == "journal"])

    def test_unrelated_kill(self) -> None:
        other = OOM.replace("01.scope", "011.scope") + "\n" + OOM.replace("oom-kill:", "notice:")
        failure = self.start(size=8192, journal=other)
        self.assertIn("shut off (crashed)", failure, self.output)
        self.assertNotIn(MESSAGE, failure)


if __name__ == "__main__":
    unittest.main()
