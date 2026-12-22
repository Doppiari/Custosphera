#!/usr/bin/env python3
"""Exercise the live guest budget and start tasks against a busy fixture host."""
from __future__ import annotations

import hashlib
import json
import re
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

    def test_promised_to_services_only(self) -> None:
        """Nothing runs: stopping a virtual machine is no remedy for a reservation."""
        # 31918 - 2048 - 512 - 256 - 4096 reserved for a registered service that is shut off.
        result = resolve(31000, "26000", active="", services=4096)
        self.refused(result, (26000, 25006, 4096), f"{REVIEW} {SMALLER}", (CLOSE, STOP))
        self.assertIn("running virtual machines hold 0 MiB", result.stderr)
        self.assertEqual(resolve(31000, "25006", active="", services=4096).returncode, 0)
        # The reservation leaves less than the image needs.
        self.refused(resolve(31000, active="", services=26000), (4096, 3102, 26000), REVIEW, (CLOSE, STOP, SMALLER))
        # A running domain beside a reservation can still be stopped.
        self.refused(resolve(31000, "26000", services=4096), (26000, 20398), f"{STOP} {SMALLER}", (CLOSE, REVIEW))
        # No domain, no reservation: the request is larger than this host can ever promise.
        bare = {**NITRO, "host_headroom_mb": 0}
        self.refused(resolve(31000, "30000", profile=bare, active=""), (30000, 29102), "choose a smaller size",
                     (CLOSE, STOP, REVIEW))
        self.refused(resolve(31000, profile={**bare, "max_auto_memory_mb": 31918}, active="", floor=30000), (30000, 29102),
                     "this host cannot give this image its minimum", (CLOSE, STOP, REVIEW, SMALLER))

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

    def test_repeated_inputs(self) -> None:
        """A second value for any input is a contradiction, never a replacement."""
        for first, second in (("8192", "16384"), ("16384", "8192")):
            with self.subTest(recorded=first):
                result = resolve(28000, extra=("--recorded-mb", first, "--recorded-mb", second))
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        for option, value in (("--request", "8192"), ("--floor-mb", "512"), ("--memtotal-mb", "64000"),
                              ("--overcommit", "false"), ("--device-profile", "standard"),
                              ("--profile-json", json.dumps(NITRO)), ("--candidate-name", "other"),
                              ("--service-reservations-json", '{"reserved_mb":0,"reservations":{}}')):
            with self.subTest(option=option):
                result = resolve(28000, extra=(option, value, *((option, value) * (option == "--candidate-name"))))
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn(option, result.stderr)

    def test_duplicate_policy(self) -> None:
        repeated = '{"host_headroom_mb": 0, ' + json.dumps(NITRO)[1:]
        result = resolve(15000, profile=repeated)
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate", result.stderr)

    def test_duplicate_reservations(self) -> None:
        """A reservation stated twice is refused at any depth, whichever value comes last."""
        for name, text in (
            ("the total twice", '{"reserved_mb": 0, "reserved_mb": 4096, "reservations": {"svc-a": 4096}}'),
            ("a service twice, smaller last", '{"reserved_mb": 4096, "reservations": {"svc-a": 16384, "svc-a": 4096}}'),
            ("a service twice, larger last", '{"reserved_mb": 16384, "reservations": {"svc-a": 4096, "svc-a": 16384}}'),
            ("a service twice, the same value", '{"reserved_mb": 4096, "reservations": {"svc-a": 4096, "svc-a": 4096}}'),
        ):
            with self.subTest(name):
                parsed = json.loads(text)
                self.assertEqual(parsed["reserved_mb"], sum(parsed["reservations"].values()))
                result = resolve(28000, reservations=text)
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn("guest memory refused: duplicate JSON key", result.stderr)
        # Each said once: the same reservation is accepted.
        result = resolve(28000, reservations='{"reserved_mb": 4096, "reservations": {"svc-a": 4096}}')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["dynamic_services_reserved_mb"], 4096)

    def test_candidate_active(self) -> None:
        """A Machine libvirt already counts as running is never sized as one about to start."""
        both = ACTIVE + "Domain: 'dev-01'\n  balloon.maximum=16777216\n"
        result = resolve(28000, active=both, extra=("--candidate-name", "dev-01"))
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        self.assertIn("dev-01 is already active", result.stderr)
        # Another name, even a longer one with the same start, is another domain.
        for name in ("dev-011", "dev-0", "lab-01"):
            with self.subTest(name):
                result = resolve(28000, active=both, extra=("--candidate-name", name))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["active_domain_count"], 2)


    def test_profile_file(self) -> None:
        """The resolver reads the reviewed profile file itself: each key once, and the same as what it was handed."""
        raw = HARDWARE.read_text()
        self.assertLess(raw.index("  nitro-3060:\n"), raw.index(HEADROOM))
        self.assertLess(raw.index(HEADROOM), raw.index("  no-gpu-passthrough:\n"))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "hardware.yml"
            reviewed = ("--profile-file", str(path), "--profile-name", "nitro-3060")
            path.write_text(raw)
            for handed in (None, NITRO):
                result = resolve(15000, profile=handed, extra=reviewed)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["resolved_memory_mb"], 10240)
            # Neither source alone is missing by accident, and a name needs its file.
            for arguments in ((), reviewed[:2], reviewed[2:]):
                self.assertEqual(resolve(15000, profile=None, extra=arguments).returncode, 2, arguments)
            # A caller that names the profile and forgot the file is not served from what it holds.
            result = resolve(15000, extra=reviewed[2:])
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertIn("go together", result.stderr)
            # What the caller holds is not what the reviewed file says.
            result = resolve(15000, profile={**NITRO, "host_headroom_mb": 0}, extra=reviewed)
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertIn("differs from the reviewed host profile file", result.stderr)
            for name, lines in REPEATED_HEADROOM.items():
                for handed in (None, NITRO):
                    with self.subTest(name, handed=handed is not None):
                        path.write_text(raw.replace(HEADROOM, lines, 1))
                        self.assertEqual(yaml.safe_load(path.read_text())["host_profiles"]["nitro-3060"]["memory"]
                                         ["host_headroom_mb"], int(lines.split()[-1]))
                        result = resolve(15000, profile=handed, extra=reviewed)
                        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                        self.assertIn("duplicate mapping key: host_headroom_mb", result.stderr)
            path.write_text(raw)
            for name, arguments in (("unknown profile", (*reviewed[:3], "nitro-3061")),
                                    ("missing file", ("--profile-file", str(path) + ".absent", *reviewed[2:]))):
                with self.subTest(name):
                    result = resolve(15000, profile=None, extra=arguments)
                    self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            link = Path(temporary) / "link.yml"
            link.symlink_to(path)
            for name, other in (("link", link), ("directory", Path(temporary))):
                with self.subTest(name):
                    result = resolve(15000, profile=None, extra=("--profile-file", str(other), *reviewed[2:]))
                    self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                    self.assertIn("guest memory refused: the reviewed host profile file", result.stderr)
            path.write_text(raw.replace("    memory:\n", "    memory: &policy\n", 1) + "copy: *policy\n")
            result = resolve(15000, profile=None, extra=reviewed)
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertIn("alias", result.stderr)


class Spec(unittest.TestCase):
    """The selected spec says once what it asks for, or the planner builds nothing."""

    def plan(self, root: Path, spec: Path, store: Path) -> subprocess.CompletedProcess[str]:
        return guest.run(sys.executable, str(guest.PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))

    def test_repeated_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            spec, store = guest.standard_fixture(root)
            original = spec.read_text()
            self.assertEqual(json.loads(self.plan(root, spec, store).stdout)["memory_request"], "auto")
            self.assertEqual(original.count("  memory_mb: auto\n"), 1)
            manifest = root / "images/debian.yml"
            sealed = manifest.read_text()
            self.assertEqual(sealed.count("min_memory_mb: 2048\n"), 1)
            for name, path, text in (
                ("fixed then auto", spec, original.replace("  memory_mb: auto\n", "  memory_mb: 16384\n  memory_mb: auto\n")),
                ("auto then fixed", spec, original.replace("  memory_mb: auto\n", "  memory_mb: auto\n  memory_mb: 16384\n")),
                ("same value twice", spec, original.replace("  memory_mb: auto\n", "  memory_mb: auto\n  memory_mb: auto\n")),
                ("top level", spec, original + "lifecycle: permanent\n"),
                ("image minimum", manifest, sealed.replace("min_memory_mb: 2048\n", "min_memory_mb: 2048\nmin_memory_mb: 512\n")),
            ):
                with self.subTest(name):
                    path.write_text(text)
                    result = self.plan(root, spec, store)
                    self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                    self.assertIn("duplicate", result.stderr)
                    path.write_text(original if path == spec else sealed)
            self.assertEqual(self.plan(root, spec, store).returncode, 0)


class Receipt(unittest.TestCase):
    """What the receipt says about the request, at creation and across a reset."""

    def render(self, request: str | int, existing: dict[str, Any] | None = None,
               meanwhile: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """The receipt creation (or a reset) commits and reads back; with `meanwhile`, the failure instead."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            spec, store = guest.standard_fixture(root)
            plan = dict(guest.build_plan(root, spec, store), memory_request=request, state_path=str(root / "state.yml"))
            (root / "state.yml.j2").write_bytes((ROLE / "templates/state.yml.j2").read_bytes())
            (root / "receipt.yml").write_bytes((ROLE / "tasks/receipt.yml").read_bytes())
            variables = {"guest_plan": plan, "guest_resolved_memory_mb": 8192, "guest_vfio": None,
                         "guest_cloud_init_user": "sid", "guest_cloud_init_ssh_public_keys": [],
                         "guest_python_bin": sys.executable, "guest_receipt_tool": str(RECEIPT_TOOL),
                         "guest_operation": "create" if existing is None else "reset"}
            tasks: list[dict[str, Any]] = []
            if existing is not None:
                # The two real reset tasks that carry the old receipt into the replacement.
                facts = [task for task in guest.walk_tasks(yaml.safe_load((ROLE / "tasks/reset.yml").read_text()))
                         if "ansible.builtin.set_fact" in task]
                preserve, = [task for task in facts if "guest_reset_memory_mb" in task["ansible.builtin.set_fact"]]
                reuse, = [task for task in facts
                          if task["ansible.builtin.set_fact"].get("guest_reuse_resolved_memory") is True]
                tasks += [preserve, reuse]
                variables["guest_existing_state"] = existing
            tasks.append({"ansible.builtin.template": {"src": "state.yml.j2", "dest": str(root / "state.yml")}})
            # create.yml's own read-back: the receipt must exist and record what was committed.
            created = {task.get("name"): task for task in guest.walk_tasks(
                yaml.safe_load((ROLE / "tasks/create.yml").read_text()))}
            tasks += [*(meanwhile or []), created["Read the new managed state"],
                      created["Require the receipt this transaction committed"]]
            if meanwhile is not None:
                tasks = [{"block": tasks, "rescue": [{"ansible.builtin.copy": {
                    "dest": str(root / "failure"), "content": "{{ ansible_failed_result.msg }}"}}]}]
            play = {"hosts": "localhost", "connection": "local", "gather_facts": False, "vars": variables,
                    "tasks": tasks}
            result = guest.run_playbook(root, [play], {})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            if meanwhile is not None:
                return {"failure": (root / "failure").read_text() if (root / "failure").exists() else ""}
            return yaml.safe_load((root / "state.yml").read_text())

    def test_creation_records_the_request(self) -> None:
        self.assertEqual(self.render("auto")["memory_request"], "auto")
        fixed = self.render(16384)
        self.assertEqual((fixed["memory_request"], fixed["memory_mb"]), (16384, 8192))
        # Between the commit and its read-back the receipt disappears, or says another size.
        for name, meanwhile, words in (
            ("removed", {"ansible.builtin.file": {"path": "{{ guest_plan.state_path }}", "state": "absent"}},
             "is missing after this create committed it"),
            ("another size", {"ansible.builtin.copy": {"dest": "{{ guest_plan.state_path }}",
                                                       "content": "memory_mb: 4096\nmemory_request: auto\n"}},
             "does not record what this create committed (memory_mb 8192, memory_request auto)"),
        ):
            with self.subTest(name):
                answer = self.render("auto", meanwhile=[{"name": "Another hand changes the receipt", **meanwhile}])
                self.assertIn(words, answer["failure"])

    def test_reset_keeps_what_the_old_receipt_says(self) -> None:
        """A reset is not a reconfiguration: today's spec cannot turn a fixed size into an automatic one."""
        for name, request, existing, expected in (
            ("fixed receipt, spec now auto", "auto", {"memory_mb": 4096, "memory_request": 4096}, 4096),
            ("auto receipt, spec now fixed", 4096, {"memory_mb": 4096, "memory_request": "auto"}, "auto"),
            ("receipt from before the field", "auto", {"memory_mb": 4096}, None),
        ):
            with self.subTest(name):
                state = self.render(request, existing)
                self.assertEqual(state["memory_mb"], 4096)
                self.assertEqual(state.get("memory_request"), expected)
                self.assertEqual("memory_request" in state, expected is not None)


class ReadBack(unittest.TestCase):
    """A disk expansion reads back the receipt it committed, with resize.yml's own tasks."""

    def expand(self, meanwhile: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "receipt.yml").write_bytes((ROLE / "tasks/receipt.yml").read_bytes())
            state = root / "state.yml"
            receipt = {"schema_version": 1, "name": "dev-01", "memory_mb": 16384, "memory_request": "auto",
                       "disk_gib": 100, "resource_profile": None, "looking_glass_mode": None,
                       "vfio": {"gpu_pci": "01:00.0", "cpu_pinning": {"enabled": False, "threads": [2, 3]}},
                       "resize_pending": {"from_gib": 100, "to_gib": 200}}
            guest.write_yaml(state, receipt)
            tasks = {task.get("name"): task for task in guest.walk_tasks(
                yaml.safe_load((ROLE / "tasks/resize.yml").read_text()))}
            commit = tasks["Atomically commit the new managed disk size"]
            for field in ("owner", "group"):
                commit["ansible.builtin.copy"].pop(field)
            failure = root / "failure"
            play = {"hosts": "localhost", "connection": "local", "gather_facts": False, "vars": {
                "guest_plan": {"name": "dev-01", "state_path": str(state)}, "guest_operation": "resize",
                "guest_python_bin": sys.executable, "guest_receipt_tool": str(RECEIPT_TOOL),
                "guest_resize_target_gib": 200}, "tasks": [
                    {"ansible.builtin.include_tasks": "receipt.yml"},
                    {"block": [
                        tasks["Remove pending metadata from the committed state mapping"],
                        tasks["Build the final committed resize state"], commit, *meanwhile,
                        tasks["Read and publish the committed resized state"],
                        tasks["Require the receipt this expansion committed"]],
                     "rescue": [{"ansible.builtin.copy": {"dest": str(failure),
                                                          "content": "{{ ansible_failed_result.msg }}"}}]}]}
            result = guest.run_playbook(root, [play], {})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return (failure.read_text() if failure.exists() else "",
                    yaml.safe_load(state.read_text()) if state.exists() else {})

    def test_expansion_reads_back_its_receipt(self) -> None:
        failure, state = self.expand([])
        self.assertEqual(failure, "")
        self.assertEqual((state["disk_gib"], state["memory_mb"], "resize_pending" in state), (200, 16384, False))
        for name, meanwhile, words in (
            ("removed", {"ansible.builtin.file": {"path": "{{ guest_plan.state_path }}", "state": "absent"}},
             "is missing after this resize committed it"),
            ("the size before", {"ansible.builtin.copy": {"dest": "{{ guest_plan.state_path }}", "content":
                                 "{{ guest_resize_committed_state | combine({'disk_gib': 100}) | to_nice_yaml }}"}},
             "dev-01's receipt does not record what this resize committed (disk_gib 200"),
        ):
            with self.subTest(name):
                failure, _ = self.expand([{"name": "Another hand changes the receipt", **meanwhile}])
                self.assertIn(words, failure)


RECEIPT_TOOL = ROOT / "tools/guest_receipt.py"
RECEIPT = ("schema_version: 1\nname: dev-01\nmemory_mb: 16384\n{request}vcpus: 4\n"
           'vfio: {{"gpu_pci": "01:00.0", "cpu_pinning": {{"enabled": false}}}}\n')
FIXED, AUTO = "memory_request: 16384\n", 'memory_request: "auto"\n'
# Valid YAML a plain loader reads as its last line: the two answers a receipt must never give.
TWO_ANSWERS = {"fixed, then auto": FIXED + AUTO, "auto, then fixed": AUTO + FIXED}


class Loader(unittest.TestCase):
    """The receipt loader every lifecycle operation uses: one file, one answer."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "dev-01.yml"

    def read(self, text: str | None = None) -> subprocess.CompletedProcess[str]:
        if text is not None:
            self.path.write_text(text)
        return guest.run(sys.executable, str(RECEIPT_TOOL), "--receipt", str(self.path))

    def refused(self, text: str | None, words: str) -> None:
        result = self.read(text)
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        self.assertIn(words, result.stderr)

    def test_one_answer(self) -> None:
        for request, expected in ((AUTO, "auto"), (FIXED, 16384), ("", None)):
            with self.subTest(request=request):
                text = RECEIPT.format(request=request)
                result = self.read(text)
                self.assertEqual(result.returncode, 0, result.stderr)
                answer = json.loads(result.stdout)
                self.assertEqual((answer["exists"], answer["sha256"]), (True, hashlib.sha256(text.encode()).hexdigest()))
                self.assertEqual(answer["receipt"], yaml.safe_load(text))
                self.assertEqual(answer["receipt"].get("memory_request"), expected)
                # The keys keep the order of the file, so a rewrite moves no other line.
                self.assertEqual(list(answer["receipt"]), list(yaml.safe_load(text)))

    def test_two_answers(self) -> None:
        for name, request in {**TWO_ANSWERS, "the same answer twice": AUTO * 2}.items():
            with self.subTest(name):
                text = RECEIPT.format(request=request)
                self.assertIn(yaml.safe_load(text)["memory_request"], ("auto", 16384))
                self.refused(text, "duplicate mapping key: memory_request")
        self.refused(RECEIPT.format(request=AUTO) + "memory_mb: 8192\n", "duplicate mapping key: memory_mb")
        nested = RECEIPT.format(request=AUTO).replace('"gpu_pci": "01:00.0"', '"gpu_pci": "01:00.0", "gpu_pci": "02:00.0"')
        self.refused(nested, "duplicate mapping key: gpu_pci")
        self.refused("base: &size\n  memory_mb: 16384\ncopy: *size\n", "aliases")

    def test_not_a_receipt(self) -> None:
        for name, request in (("another word", 'memory_request: "Auto"\n'), ("text digits", 'memory_request: "16384"\n'),
                              ("nothing", "memory_request: 0\n"), ("negative", "memory_request: -1\n"),
                              ("a flag", "memory_request: true\n"), ("a list", "memory_request: [auto]\n"),
                              ("a fraction", "memory_request: 16384.5\n"), ("empty", "memory_request:\n")):
            with self.subTest(name):
                self.refused(RECEIPT.format(request=request), "neither auto nor a positive number")
        self.refused("- name: dev-01\n", "must be a mapping")
        self.refused("", "must be a mapping")
        self.refused("name: [unclosed\n", "cannot be read as YAML")
        self.refused(RECEIPT.format(request=AUTO) + "written: 2026-12-21\n", "a value a receipt cannot carry")
        self.refused(RECEIPT.format(request=AUTO) + "ratio: .nan\n", "a value a receipt cannot carry")

    def test_the_file_itself(self) -> None:
        answer = self.read()
        self.assertEqual(answer.returncode, 0, answer.stderr)
        self.assertEqual(json.loads(answer.stdout), {"exists": False, "sha256": "", "receipt": None})
        real = self.path.with_name("elsewhere.yml")
        real.write_text(RECEIPT.format(request=AUTO))
        self.path.symlink_to(real)
        self.refused(None, "not a link")
        self.path.unlink()
        self.path.mkdir()
        self.refused(None, "not a regular file")
        self.path.rmdir()
        self.path.write_bytes(b"name: dev-01\n" + b"#" * (1024 * 1024))
        self.refused(None, "larger than any receipt")
        self.path.write_bytes(b"name: \xff\n")
        self.refused(None, "cannot be read as YAML")

    def test_only_this_loader_publishes_the_receipt(self) -> None:
        """No task of the role turns the receipt's bytes into facts by another road."""
        published = []
        for path in sorted((ROLE / "tasks").glob("*.yml")):
            for task in guest.walk_tasks(yaml.safe_load(path.read_text())):
                text = json.dumps(task)
                self.assertFalse("ansible.builtin.slurp" in task and "state_path" in text, (path.name, task.get("name")))
                value = task.get("ansible.builtin.set_fact", {}).get("guest_existing_state")
                if value is None:
                    continue
                published.append(path.name)
                if path.name == "receipt.yml":
                    # The reader's answer, or nothing at all when no receipt exists.
                    self.assertEqual(" ".join(value.split()),
                                     "{{ (guest_receipt_read.stdout | from_json).receipt"
                                     " if (guest_receipt_read.stdout | from_json).exists else {} }}")
                    continue
                # Elsewhere the fact is only bound to, or restored from, a copy already held.
                self.assertRegex(value.strip(), r"(?s)^\{\{\s*guest_(reconfigure|resize)_original_state\b.*\}\}$",
                                 (path.name, task.get("name")))
                for parser in ("from_yaml", "from_json", "lookup", "slurp", "stdout", "content"):
                    self.assertNotIn(parser, value, (path.name, task.get("name")))
        self.assertEqual(published.count("receipt.yml"), 1)
        # Every place that used to parse the file itself now includes the loader.
        for filename in ("main.yml", "create.yml", "resize.yml", "reconfigure.yml"):
            includes = [task for task in guest.walk_tasks(yaml.safe_load((ROLE / "tasks" / filename).read_text()))
                        if task.get("ansible.builtin.include_tasks") == "receipt.yml"]
            self.assertEqual(len(includes), 2 if filename == "main.yml" else 1, filename)


RESERVATIONS = ROOT / "tools/service_reservations.py"
SERVICE = "schema_version: 1\nid: svc-fixture\nvm: svc-fixture\n{memory}registered: true\n"
SMALL, LARGE = "memory_reservation_mb: 4096\n", "memory_reservation_mb: 16384\n"
# A registered service's commitment said twice: valid YAML a plain loader reads as its last line.
TWO_RESERVATIONS = {"smaller, then larger": SMALL + LARGE, "larger, then smaller": LARGE + SMALL,
                    "the same value twice": SMALL * 2}


class Reservations(unittest.TestCase):
    """The service commitments a start keeps free are read one key at a time."""

    def test_one_answer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            receipts = Path(temporary)
            path = receipts / "svc-fixture.yml"

            def read() -> subprocess.CompletedProcess[str]:
                return guest.run(sys.executable, str(RESERVATIONS), "--receipt-root", str(receipts),
                                 "--candidate-name", "dev-01", stdin=ACTIVE)

            path.write_text(SERVICE.format(memory=SMALL))
            result = read()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["reservations"], {"svc-fixture": 4096})
            for name, lines in TWO_RESERVATIONS.items():
                with self.subTest(name):
                    path.write_text(SERVICE.format(memory=lines))
                    self.assertIn(yaml.safe_load(path.read_text())["memory_reservation_mb"], (4096, 16384))
                    result = read()
                    self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                    self.assertIn("is ambiguous: duplicate mapping key: memory_reservation_mb", result.stderr)
            path.write_text("base: &size 4096\n" + SERVICE.format(memory="memory_reservation_mb: *size\n"))
            result = read()
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertIn("aliases", result.stderr)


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
PENDING = "no pending disk expansion"
JOURNAL_READ = ["-k", "--after-cursor=s=fixture;i=0", "--no-pager", "-o", "json", "--output-fields=MESSAGE",
                "--grep=oom-kill:|Out of memory: Killed process"]


def disks(xml: str) -> list[tuple[str | None, ...]]:
    """Every disk of a domain document, in order: source and target."""
    return [(disk.get("device"), disk.find("source").get("file"), disk.find("target").get("dev"))
            for disk in ET.fromstring(xml).findall("./devices/disk")]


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


class Start(Bench):
    """The start tasks themselves, entered where main.yml dispatches them."""

    def test_check_mode(self) -> None:
        self.assertEqual(self.start(check=True), "", self.output)
        resolver, = [call for call in self.calls if call[1] == str(guest.MEMORY)]
        self.assertEqual(resolver[resolver.index("--memavailable-mb") + 1], "15000")
        self.assertEqual(resolver[resolver.index("--request") + 1], "auto")
        self.assertRegex(self.output, r"would start dev-01 with 10240 MiB after the live capacity check, "
                                      r"reduced from 16384 MiB and kept at later starts\.")
        # The reduction's own prerequisites were checked first: it read the
        # inactive domain, and predicted the definition it would commit.
        self.assertEqual(self.commands(), ["domstate", "domstats", "dumpxml"])
        self.assertLess(self.output.index("would redefine dev-01"), self.output.index("would start dev-01"))
        self.assertNotIn("dev-01 was reduced", self.output)
        self.assertEqual(self.journal, [])
        self.assertEqual(self.committed["memory_mb"], 16384)
        self.untouched()
        self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        # A size that fits predicts a plain start and reads nothing else.
        self.again()
        self.assertEqual(self.start(size=8192, check=True), "", self.output)
        self.assertRegex(self.output, r"would start dev-01 with 8192 MiB after the live capacity check\.")
        self.assertNotIn("would redefine", self.output)
        self.assertEqual(self.commands(), ["domstate", "domstats"])

    def test_pending_expansion(self) -> None:
        """A reduction the real start would refuse is refused as a prediction too, in the same words."""
        failures = []
        for check in (False, True):
            with self.subTest(check=check):
                self.again()
                failure = self.start(check=check, recorded={"resize_pending": {"from_gib": 100, "to_gib": 200}})
                self.assertIn(PENDING, failure)
                self.assertNotIn("would start", self.output)
                self.assertEqual(self.commands(), ["domstate", "domstats"])
                self.untouched()
                failures.append(failure)
        self.assertEqual(*failures)
        # Without the marker the same reduction goes through.
        self.again()
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)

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
        """Without confirmation a start may only make smaller a Machine whose receipt and spec both say auto."""
        self.reconfigure()
        plan, variables = dict(self.plan), dict(self.variables)
        for name, (requested, changed, recorded) in {
            "fixed size": ({"memory_request": 16384}, {}, {}),
            "receipt records a fixed size": ({}, {}, {"memory_request": 16384}),
            "receipt records no request": ({}, {}, {"memory_request": None}),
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

    def asked(self) -> tuple[str, list[str]]:
        """What the last resolution asked for, and the recorded size it was given."""
        resolver = [call for call in self.calls if call[1] == str(guest.MEMORY)][-1]
        return (resolver[resolver.index("--request") + 1],
                [argument for argument in resolver if argument.startswith("--recorded-mb")])

    def test_receipt_must_record_auto(self) -> None:
        """The spec says auto today; only the receipt says what this Machine was given."""
        for name, request, words in (("fixed", 16384, "records a fixed size"),
                                     ("silent", None, "does not record whether its size was automatic")):
            for check in (False, True):
                with self.subTest(name, check=check):
                    self.again()
                    failure = self.start(check=check, recorded={"memory_request": request})
                    # Refused as the fixed size it is: what was asked, what is free, what the host keeps.
                    for expected in ("you requested 16384 MiB", "15000 MiB available now", "host keeps 3072 MiB", CLOSE,
                                     f"dev-01's receipt {words}", "asks for its 16384 MiB unchanged",
                                     "guest_confirm_reconfigure=dev-01"):
                        self.assertIn(expected, failure)
                    self.assertEqual(self.asked(), ("16384", ["--recorded-mb=16384"]))
                    self.assertNotIn("would start", self.output)
                    self.assertEqual(self.commands(), ["domstate", "domstats"])
                    self.untouched()
                    self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        # While the recorded size fits, the same receipts start unchanged.
        for request in (8192, None):
            with self.subTest("fits", request=request):
                self.again()
                self.assertEqual(self.start(size=8192, recorded={"memory_request": request}), "", self.output)
                self.assertEqual(self.commands(), ["domstate", "domstats", "start", "domstate"])
                self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        # An automatic receipt is still asked for as auto, under its recorded ceiling.
        self.again()
        self.assertEqual(self.start(size=8192), "", self.output)
        self.assertEqual(self.asked(), ("auto", ["--recorded-mb=8192"]))

    def test_fixed_receipt_above_the_automatic_ceiling(self) -> None:
        """20 GiB given as a fixed size: the 16 GiB automatic maximum is not this Machine's limit."""
        self.assertEqual(NITRO["max_auto_memory_mb"], 16384)
        for name, request, words in (("fixed", 20480, "records a fixed size"),
                                     ("silent", None, "does not record whether its size was automatic")):
            with self.subTest(name):
                self.again()
                (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
                self.assertEqual(self.start(size=20480, recorded={"memory_request": request}), "", self.output)
                self.assertEqual(self.asked(), ("20480", ["--recorded-mb=20480"]))
                self.assertEqual(self.commands(), ["domstate", "domstats", "start", "domstate"])
                self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
                self.assertEqual((self.root / "managed.xml").read_text(), self.source)
                self.assertEqual(self.evidence["sizing"]["resolved_memory_mb"], 20480)
                # Less is free now: a refusal about capacity, in both modes, and the same definition.
                (self.root / "meminfo").write_text(f"MemAvailable: {15000 * 1024} kB\n")
                for check in (False, True):
                    self.again()
                    failure = self.start(size=20480, check=check, recorded={"memory_request": request})
                    for expected in ("you requested 20480 MiB", "only 11160 MiB fits", "15000 MiB available now", CLOSE,
                                     f"dev-01's receipt {words}", "asks for its 20480 MiB unchanged"):
                        self.assertIn(expected, failure)
                    self.assertNotIn("automatic sizing stops", failure)
                    self.assertEqual(self.commands(), ["domstate", "domstats"])
                    self.untouched()
                    self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        # The same 20 GiB recorded as automatic is under the maximum again, and reduced to it.
        self.again()
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        self.assertEqual(self.start(size=20480), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 16384)
        self.assertIn("because the host profile allows an automatic Machine less memory", self.output)

    def test_confirmed_reconfiguration_resolves_again(self) -> None:
        """The way back from a reduction: no recorded ceiling, today's reading."""
        self.reconfigure(guest_operation="reconfigure", guest_confirm_reconfigure="dev-01")
        (self.root / "manual").touch()
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        self.assertEqual(self.start(size=10240), "", self.output)
        resolver, = [call for call in self.calls if call[1] == str(guest.MEMORY)]
        self.assertEqual(resolver[resolver.index("--request") + 1], "auto")
        self.assertFalse([argument for argument in resolver if argument.startswith("--recorded-mb")])
        self.assertEqual((self.committed["memory_mb"], self.committed["memory_request"]), (16384, "auto"))

    def test_confirmed_reconfiguration_records_the_request(self) -> None:
        """Confirmation is what turns an ambiguous or changed request into a recorded one."""
        self.reconfigure(guest_operation="reconfigure", guest_confirm_reconfigure="dev-01")
        (self.root / "manual").touch()
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        self.assertEqual(self.start(recorded={"memory_request": None}), "", self.output)
        self.assertEqual((self.committed["memory_mb"], self.committed["memory_request"]), (16384, "auto"))
        self.plan["memory_request"] = 8192
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual((self.committed["memory_mb"], self.committed["memory_request"]), (8192, 8192))

    def test_shrink(self) -> None:
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual((self.committed["memory_mb"], self.committed["memory_request"]), (10240, "auto"))
        xml = (self.root / "managed.xml").read_bytes()
        self.assertEqual(xml, (self.root / "defined.xml").read_bytes())
        for tag in ("memory", "currentMemory"):
            node = ET.fromstring(xml).find(tag)
            self.assertIsNotNone(node)
            self.assertEqual((node.attrib["unit"], node.text), ("MiB", "10240"))
        commands = self.commands()
        self.assertLess(commands.index("dumpxml"), commands.index("define"))
        self.assertLess(commands.index("define"), commands.index("start"))
        self.assertRegex(self.output, r"dev-01 was reduced from 16384 MiB to 10240 MiB because the host has less "
                                      r"memory available\. It keeps 10240 MiB at later starts until "
                                      r"playbooks/vm-reconfigure\.yml")
        # A later start on an idle host keeps the reduced size: no second definition.
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        self.assertEqual(self.start(size=10240), "", self.output)
        self.assertEqual(self.source.encode(), xml)
        self.assertNotIn("dev-01 was reduced", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)
        resolver = [call for call in self.calls if call[1] == str(guest.MEMORY)][-1]
        self.assertIn("--recorded-mb=10240", resolver)
        self.assertEqual(self.commands().count("define"), 1)
        self.assertEqual(self.commands().count("start"), 2)

    def test_reduction_names_its_cause(self) -> None:
        """Plenty is free: what other virtual machines hold, or a lower profile maximum, decides."""
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        (self.root / "domstats").write_text(BIG.format(16384 * 1024))
        self.assertEqual(self.start(), "", self.output)
        self.assertIn("dev-01 was reduced from 16384 MiB to 11264 MiB because other virtual machines hold or "
                      "reserve more memory.", self.output)
        self.published("budget", 11264)
        (self.root / "domstats").unlink()
        profile = yaml.safe_load(Path(self.variables["guest_host_profile_report_path"]).read_text())["host_profile"]
        self.assertEqual(profile, "nitro-3060")
        self.reviewed_profiles(lambda memory: memory.update(max_auto_memory_mb=8192))
        self.assertEqual(self.start(size=11264), "", self.output)
        self.assertIn("dev-01 was reduced from 11264 MiB to 8192 MiB because the host profile allows an automatic "
                      "Machine less memory.", self.output)
        self.published("ceiling", 8192)

    def published(self, limit: str, size: int) -> None:
        """After the whole start the evidence still names the limit that sized the Machine."""
        sizing, fit = self.evidence["sizing"], self.evidence["fit"]
        self.assertEqual((sizing["limiting_factor"], sizing["resolved_memory_mb"]), (limit, size))
        self.assertEqual(fit["resolved_memory_mb"], size)
        self.assertIn(fit["limiting_factor"], ("budget", "available"))

    def test_rollback(self) -> None:
        (self.root / "rollback").touch()
        failure = self.start()
        self.assertIn("reconfiguration failed. The previous managed XML, libvirt definition and state receipt "
                      "were restored and checked.", failure)
        for name in ("defined.xml", "inactive.xml", "managed.xml"):
            self.assertEqual((self.root / name).read_text(), self.source, name)
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.assertEqual(self.commands().count("define"), 2)
        self.assertNotIn(["start", "dev-01"], self.domain)

    def test_rollback_restores_the_captured_definition(self) -> None:
        """Libvirt gets back the document it held, device for device; the managed file gets back its own."""
        captured = self.source_xml(16384).replace(TARGET, TARGET + ADDRESS, 1)
        self.assertEqual(captured.count(ADDRESS), 1)
        (self.root / "rollback").touch()
        failure = self.start(inactive=captured)
        self.assertIn("were restored and checked.", failure)
        # First the smaller target, then what was there before: not the managed file, which has no address.
        self.assertEqual(self.commands().count("define"), 2)
        for name in ("defined.xml", "inactive.xml"):
            self.assertEqual((self.root / name).read_text(), captured, name)
        self.assertEqual(disks((self.root / "inactive.xml").read_text()), disks(captured))
        self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        self.assertNotEqual(self.source, captured)
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.assertNotIn(["start", "dev-01"], self.domain)
        self.assertEqual(list(self.root.glob("privatestack-reconfigure.*")), [])

    def test_rollback_readback_failed(self) -> None:
        """The look at the restored definition printed the right XML and failed: nothing was seen."""
        (self.root / "rollback").touch()
        (self.root / "failed-dump").write_text("2")
        failure = self.start()
        self.assertIn("recovery is incomplete: the libvirt definition could not be read back.", failure)
        self.assertIn("Do not start dev-01", failure)
        self.assertNotIn("restored and checked", failure)
        self.assertNotIn("receipt is not", failure)
        self.assertEqual(self.commands().count("dumpxml"), 2)
        # Everything was in fact put back; the run still does not say so without having seen it.
        for name in ("inactive.xml", "managed.xml"):
            self.assertEqual((self.root / name).read_text(), self.source, name)
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.assertNotIn(["start", "dev-01"], self.domain)

    def test_rollback_file_restoration_failed(self) -> None:
        """The saved receipt is gone when it is needed: the definition is back, the receipt is not."""
        (self.root / "rollback").touch()
        (self.root / "lose-saved-receipt").touch()
        failure = self.start()
        self.assertIn("recovery is incomplete: the managed XML or the state receipt is not the previous one.", failure)
        self.assertIn("Do not start dev-01", failure)
        self.assertNotIn("restored and checked", failure)
        self.assertNotIn("libvirt definition", failure)
        self.assertEqual((self.root / "inactive.xml").read_text(), self.source)
        self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        self.assertEqual(self.committed["memory_mb"], 10240)
        self.assertNotEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.assertNotIn(["start", "dev-01"], self.domain)

    def test_incomplete_rollback(self) -> None:
        """The second definition, the one that would restore the source, is refused by libvirt."""
        (self.root / "rollback").touch()
        (self.root / "refused-define").write_text("2")
        failure = self.start()
        self.assertIn("recovery is incomplete: the libvirt definition is not the previous one.", failure)
        self.assertIn("Do not start dev-01", failure)
        self.assertNotIn("restored and checked", failure)
        self.assertNotIn("receipt is not", failure)
        self.assertEqual(self.commands().count("define"), 2)
        self.assertNotIn(["start", "dev-01"], self.domain)
        # What could be put back was: the files are the previous ones, the definition is not.
        self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.assertNotEqual((self.root / "inactive.xml").read_text(), self.source)

    def test_stale_rollback_source(self) -> None:
        """A saved XML that is valid but not this domain's is never what a failure returns to."""
        source = self.source_xml(16384)
        uuid = re.search(r"<uuid>([0-9a-f-]{36})</uuid>", source)
        self.assertIsNotNone(uuid)
        self.assertEqual(source.count("<name>dev-01</name>"), 1)
        extra = source.replace("    </disk>\n", "    </disk>\n" + SECOND_DISK, 1)
        self.assertEqual(len(disks(extra)), len(disks(source)) + 1)
        for name, stale, domain in (
            ("memory", source.replace(">16384<", ">8192<"), None),
            ("uuid", source.replace(uuid[1], "0" * 8 + uuid[1][8:]), None),
            ("name", source.replace("<name>dev-01</name>", "<name>dev-02</name>"), None),
            ("a second disk in the saved XML", extra, None),
            ("a second disk only libvirt has", source, extra),
        ):
            # The prediction is refused like the real start; three of the five cases show it.
            for check in (False, True) if name == "memory" or "disk" in name else (False,):
                with self.subTest(name, check=check):
                    self.assertNotEqual(stale, source if domain is None else domain)
                    self.again()
                    failure = self.start(managed=stale, inactive=domain, check=check)
                    self.assertIn(UNBOUND, failure)
                    self.assertIn("Nothing was changed.", failure)
                    self.assertNotIn("would start", self.output)
                    self.assertEqual(self.commands(), ["domstate", "domstats", "dumpxml"])
                    self.untouched()
                    self.assertEqual((self.root / "managed.xml").read_text(), stale)
                    if "disk" in name:
                        self.assertIn("- disks: expected", failure)
        # What libvirt adds to a disk it defined is not another disk: the reduction goes through.
        self.again()
        self.assertEqual(self.start(inactive=source.replace(TARGET, TARGET + ADDRESS, 1)), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)

    def test_duplicate_host_policy(self) -> None:
        """Two margins in the reviewed profile file refuse the start, whichever is last."""
        raw = HARDWARE.read_text()
        path = self.root / "hardware.yml"
        self.variables["guest_host_profiles_file"] = str(path)
        for name, lines in REPEATED_HEADROOM.items():
            with self.subTest(name):
                self.again()
                path.write_text(raw.replace(HEADROOM, lines, 1))
                failure = self.start()
                self.assertIn("the reviewed host profile file is ambiguous: duplicate mapping key: host_headroom_mb",
                              failure)
                self.assertEqual(self.commands(), ["domstate", "domstats"])
                self.untouched()
        # One margin, but not the one this play holds: 0 would let the Machine keep 13 GiB.
        self.again()
        path.write_text(raw.replace(HEADROOM, "      host_headroom_mb: 0\n", 1))
        self.assertIn("differs from the reviewed host profile file", self.start())
        self.assertEqual(self.commands(), ["domstate", "domstats"])
        self.untouched()
        # The file as reviewed: the reduction to 10 GiB, from the file the role was pointed at.
        self.again()
        path.write_text(raw)
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)
        resolver = [call for call in self.calls if call[1] == str(guest.MEMORY)][0]
        self.assertEqual(resolver[resolver.index("--profile-file") + 1], str(path))
        self.assertEqual(resolver[resolver.index("--profile-name") + 1], "nitro-3060")
        self.assertEqual(json.loads(resolver[resolver.index("--profile-json") + 1]), NITRO)

    def test_receipt_lost_after_commit(self) -> None:
        """A committed reconfiguration reads back the receipt it wrote, or it is rolled back."""
        self.reconfigure(guest_operation="reconfigure", guest_confirm_reconfigure="dev-01")
        (self.root / "manual").touch()
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        # Same size, fixed to auto: only the request tells the new receipt from the old one.
        state = str(self.root / "state.yml")
        saved = "{{ guest_reconfigure_workspace.path }}/source-state.yml"
        for name, meanwhile, words in (
            ("removed", {"ansible.builtin.file": {"path": state, "state": "absent"}},
             "dev-01's receipt " + state + " is missing after this reconfigure committed it"),
            ("the previous request", {"ansible.builtin.copy": {"src": saved, "dest": state, "remote_src": True}},
             "dev-01's receipt does not record what this reconfigure committed"),
        ):
            with self.subTest(name):
                self.again()
                # After the post-commit inspection, before the receipt is read back.
                guest.write_yaml(self.root / "inspect.yml", [{"name": "Another hand changes the receipt", **meanwhile}])
                failure = self.start(recorded={"memory_request": 16384})
                self.assertIn(words, self.output)
                self.assertIn("were restored and checked.", failure)
                self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
                self.assertEqual(self.committed["memory_request"], 16384)
                for xml in ("inactive.xml", "managed.xml"):
                    self.assertEqual((self.root / xml).read_text(), self.source, xml)
                self.assertEqual(self.commands().count("define"), 2)
                self.assertNotIn("start", self.commands())
                self.assertEqual(list(self.root.glob("privatestack-reconfigure.*")), [])
        # Nobody interferes: the receipt read back is the one committed, auto at the same size.
        self.again()
        (self.root / "inspect.yml").write_text("[]\n")
        self.assertEqual(self.start(recorded={"memory_request": 16384}), "", self.output)
        self.assertEqual((self.committed["memory_mb"], self.committed["memory_request"]), (16384, "auto"))
        self.assertEqual(self.commands().count("define"), 1)

    def test_absence_clears_the_last_read(self) -> None:
        """No receipt is an answer only where none is required, and it leaves nothing of an earlier read."""
        state, facts, failure = self.root / "state.yml", self.root / "facts.json", self.root / "failure"
        for required in (False, True):
            with self.subTest(required=required):
                failure.unlink(missing_ok=True)
                facts.unlink(missing_ok=True)
                guest.write_yaml(state, {"name": "dev-01", "memory_mb": 16384, "memory_request": "auto"})
                self.play([{"block": [
                    {"ansible.builtin.include_tasks": "receipt.yml"},
                    {"ansible.builtin.file": {"path": str(state), "state": "absent"}},
                    {"ansible.builtin.include_tasks": "receipt.yml", "vars": {"guest_receipt_required": required}},
                    {"ansible.builtin.copy": {"dest": str(facts), "content":
                        "{{ {'state': guest_existing_state, 'sha256': guest_existing_state_sha256} | to_json }}"}},
                ], "rescue": [{"ansible.builtin.copy": {"dest": str(failure),
                                                        "content": "{{ ansible_failed_result.msg }}"}}]}])
                if required:
                    self.assertIn(f"dev-01's receipt {state} is missing after this start committed it",
                                  failure.read_text())
                    self.assertFalse(facts.exists())
                else:
                    self.assertFalse(failure.exists(), failure.read_text() if failure.exists() else "")
                    self.assertEqual(json.loads(facts.read_text()), {"state": {}, "sha256": ""})

    def test_ambiguous_host_profile_report(self) -> None:
        """The report that selects the host's margin names one profile, in a file that is not a link."""
        report = Path(self.variables["guest_host_profile_report_path"])
        raw = report.read_text()
        nitro, laptop = "host_profile: nitro-3060\n", "host_profile: no-gpu-passthrough\n"
        self.assertEqual(raw.count(nitro), 1)
        self.assertIn("no-gpu-passthrough", self.variables["host_profiles"])
        for name, text in (("this host, then another", raw.replace(nitro, nitro + laptop)),
                           ("another, then this host", raw.replace(nitro, laptop + nitro))):
            with self.subTest(name):
                self.again()
                report.write_text(text)
                self.assertIn(yaml.safe_load(text)["host_profile"], ("nitro-3060", "no-gpu-passthrough"))
                failure = self.start()
                self.assertIn("the host profile report is ambiguous: duplicate mapping key: host_profile", failure)
                self.assertEqual(self.commands(), ["domstate"])
                self.untouched()
        with self.subTest("redirected"):
            self.again()
            elsewhere = report.with_name("elsewhere.yml")
            elsewhere.write_text(raw)
            report.unlink()
            report.symlink_to(elsewhere)
            failure = self.start()
            self.assertIn("the host profile report cannot be opened", failure)
            self.assertEqual(self.commands(), ["domstate"])
            self.untouched()
            report.unlink()
        # One profile, in the file itself: the start goes through.
        self.again()
        report.write_text(raw)
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)

    def test_duplicate_service_receipt(self) -> None:
        """A registered service's reservation stated twice refuses the start, whichever comes last."""
        receipts = self.root / "receipts"
        receipts.mkdir()
        path = receipts / "svc-fixture.yml"
        for name, lines in TWO_RESERVATIONS.items():
            with self.subTest(name):
                self.again()
                path.write_text(SERVICE.format(memory=lines))
                failure = self.start()
                self.assertIn("service reservations refused", failure)
                self.assertIn("is ambiguous: duplicate mapping key: memory_reservation_mb", failure)
                self.assertEqual(self.commands(), ["domstate", "domstats"])
                self.untouched()
        # Said once, the reservation is kept free and the start goes on.
        self.again()
        path.write_text(SERVICE.format(memory=SMALL))
        self.assertEqual(self.start(), "", self.output)
        self.assertEqual(self.evidence["sizing"]["dynamic_services_reserved_mb"], 4096)

    def test_pressure_during_commit(self) -> None:
        (self.root / "pressure").write_text("MemAvailable: 5120000 kB\n")
        self.assertTrue(self.start())
        self.assertEqual(self.committed["memory_mb"], 10240)
        self.assertIn("dev-01 was reduced from 16384 MiB to 10240 MiB", self.output)
        self.assertNotIn(["start", "dev-01"], self.domain)
        # The refused fit check did not replace what sized the Machine.
        self.assertEqual(self.evidence["sizing"]["resolved_memory_mb"], 10240)

    def test_explicit(self) -> None:
        self.plan["memory_request"] = 16384
        self.assertIn("close programs on the host or choose a smaller size", self.start())
        self.assertEqual(self.committed["memory_mb"], 16384)
        self.assertEqual(self.commands(), ["domstate", "domstats"])

    def test_fitting(self) -> None:
        self.assertEqual(self.start(size=8192), "", self.output)
        self.assertEqual(self.commands(), ["domstate", "domstats", "start", "domstate"])
        self.assertEqual(self.committed["memory_mb"], 8192)
        self.assertIsNone(self.evidence["fit"])

    def journal_reads(self) -> list[list[str]]:
        return [argv for argv in self.journal if "--show-cursor" not in argv]

    def test_oom(self) -> None:
        self.assertEqual(self.start(size=8192, kill=OOM), MESSAGE, self.output)
        self.assertIn(["domstate", "--reason", "dev-01"], self.domain)
        mark, read = self.journal
        self.assertEqual(mark, ["-k", "-n", "0", "--show-cursor", "--no-pager", "-o", "cat"])
        self.assertEqual(read, JOURNAL_READ)
        # The mark is taken before the launch, the read after the failure.
        order = [call[:2] for call in self.calls if call[0] == "journal" or call[1:2] == ["start"]]
        self.assertEqual([entry[0] for entry in order], ["journal", "domain", "journal"])

    def test_earlier_kill(self) -> None:
        """A kill of the same name from the attempt before explains nothing about this one."""
        (self.root / "refused-start").touch()
        failure = self.start(size=8192, earlier=OOM + "\n")
        self.assertIn("shut off (crashed); error: Failed to start domain 'dev-01'", failure, self.output)
        self.assertNotIn(MESSAGE, failure)
        self.assertIn("--after-cursor=s=fixture;i=1", self.journal_reads()[0])
        (self.root / "refused-start").unlink()
        # The same Machine dies quietly this time, with another scope number in the old line.
        failure = self.start(size=8192, earlier=OOM.replace("x2d4", "x2d23") + "\n", kill="")
        self.assertIn("did not reach running. Libvirt reported shut off (crashed)", failure, self.output)
        self.assertNotIn(MESSAGE, failure)
        # And a kill after the mark is still found behind the earlier one.
        self.assertEqual(self.start(size=8192, earlier=OOM + "\n", kill=OOM.replace("x2d4", "x2d5")), MESSAGE)

    def test_old_kill_inside_the_attempt(self) -> None:
        """After the mark is not enough: a kill is blamed only if the journal stamped it within the last minute."""
        late = OOM.replace("x2d4", "x2d5")
        for name, kill, blamed in (
            ("ninety seconds old", f"@90 {OOM}", False),
            ("just over a minute", f"@62 {OOM}", False),
            ("stamped in the future", f"@-30 {OOM}", False),
            ("under a minute", f"@55 {OOM}", True),
            ("an old one and a recent one", f"@90 {OOM}\n@5 {late}", True),
            ("an old one and a recent one of another Machine", f"@90 {OOM}\n@5 {OOM.replace('01.scope', '011.scope')}", False),
        ):
            with self.subTest(name):
                self.again()
                (self.root / "stopped").unlink(missing_ok=True)
                failure = self.start(size=8192, kill=kill)
                self.assertEqual(self.journal_reads(), [JOURNAL_READ])
                if blamed:
                    self.assertEqual(failure, MESSAGE, self.output)
                else:
                    self.assertIn("did not reach running. Libvirt reported shut off (crashed)", failure, self.output)
                    self.assertNotIn(MESSAGE, failure)

    def test_no_journal_mark(self) -> None:
        """Without a cursor there is no way to tell this attempt's entries from older ones."""
        (self.root / "no-cursor").touch()
        failure = self.start(size=8192, kill=OOM)
        self.assertIn("did not reach running. Libvirt reported shut off (crashed)", failure, self.output)
        self.assertNotIn(MESSAGE, failure)
        self.assertEqual(self.journal_reads(), [])

    def test_killed_inside_the_start_command(self) -> None:
        """Libvirt can still be starting QEMU when the kernel kills it: the wait never runs."""
        (self.root / "refused-start").touch()
        self.assertEqual(self.start(size=8192, kill=OOM), MESSAGE, self.output)
        self.assertEqual(self.domain[-2:], [["start", "dev-01"], ["domstate", "--reason", "dev-01"]])

    def test_start_command_refused(self) -> None:
        """Another failure of the start command keeps libvirt's own words."""
        (self.root / "refused-start").touch()
        failure = self.start(size=8192, kill=OOM.replace("01.scope", "011.scope"))
        self.assertIn("shut off (crashed); error: Failed to start domain 'dev-01'", failure, self.output)
        self.assertNotIn(MESSAGE, failure)
        self.assertEqual(self.domain[-2:], [["start", "dev-01"], ["domstate", "--reason", "dev-01"]])

    def test_state_unreadable(self) -> None:
        """Without a state that says shut off, a kill line alone proves nothing."""
        for name in ("refused-start", "unreadable-state"):
            (self.root / name).touch()
        failure = self.start(size=8192, kill=OOM)
        self.assertIn("Libvirt reported error: failed to get domain 'dev-01'; "
                      "error: Failed to start domain 'dev-01'.", failure, self.output)
        self.assertEqual(self.journal_reads(), [])

    def test_state_query_failed(self) -> None:
        """A state query that printed shut off and then failed is not a state that was read."""
        for name in ("refused-start", "state-then-error"):
            (self.root / name).touch()
        failure = self.start(size=8192, kill=OOM)
        self.assertNotIn(MESSAGE, failure, self.output)
        self.assertIn("error: failed to get domain 'dev-01'", failure)
        self.assertEqual(self.journal_reads(), [])

    def test_unrelated_kill(self) -> None:
        other = OOM.replace("01.scope", "011.scope") + "\n" + OOM.replace("oom-kill:", "notice:")
        failure = self.start(size=8192, kill=other)
        self.assertIn("shut off (crashed)", failure, self.output)
        self.assertNotIn(MESSAGE, failure)
        # The pattern was applied by the journal itself: only the kill line came back.
        self.assertEqual(len(self.journal_reads()), 1)


LOAD = "Load existing managed state when present"
LOCK = "Acquire the per-VM operation lock"
LOCKED_FIRST = "Check whether the operation lock already exists"
LOCKED_LAST = "Execute the selected operation under the lifecycle locks"
RECHECK = "Require the receipt this operation first read, now under the lock"
CHANGED = "changed after this start first read it and before it held the Machine's lock"


class Locked(Bench):
    """The real receipt load, lock and dispatch of main.yml around the real start tasks."""

    def setUp(self) -> None:
        super().setUp()
        self.plan["lock_path"] = str(self.root / "machine.lock")
        self.main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        self.names = [task.get("name") for task in self.main]

    def lifecycle(self, operation: str = "start", *, receipt: str | None = None, replaced: str | None = None,
                  meanwhile: list[dict[str, Any]] | None = None, **options: Any) -> str:
        """Run main.yml's own receipt load, then its lock tasks and locked block, in that order.

        `replaced` is what another operation leaves in the receipt, and
        `meanwhile` what else it does, after this one read it and before this
        one holds the lock.
        """
        load, first, last = (self.names.index(name) for name in (LOAD, LOCKED_FIRST, LOCKED_LAST))
        meanwhile = list(meanwhile or []) + ([] if replaced is None else [{
            "name": "Another operation completes and leaves its receipt",
            "ansible.builtin.copy": {"dest": str(self.root / "state.yml"), "content": replaced}, "check_mode": False}])
        self.variables["guest_operation"] = operation
        failure = self.start(receipt=receipt, entry=[self.main[load], *meanwhile, *self.main[first:last + 1]], **options)
        self.assertFalse((self.root / "machine.lock").exists())
        return failure

    def written(self, **changes: Any) -> str:
        """The receipt `start()` writes for a 16 GiB automatic Machine, with other values."""
        state = {"name": "dev-01", "resource_profile": None, "memory_mb": 16384, "memory_request": "auto",
                 "vcpus": self.plan["vcpus"], "disk_gib": self.plan["disk_gib"], **changes}
        return yaml.safe_dump(state, sort_keys=False)

    def test_order(self) -> None:
        """The receipt is loaded before anything reads it, and read again first thing under the lock."""
        load, lock, last = (self.names.index(name) for name in (LOAD, LOCK, LOCKED_LAST))
        self.assertEqual(self.main[load], {"name": LOAD, "ansible.builtin.include_tasks": "receipt.yml"})
        for task in self.main[:load]:
            self.assertNotIn("guest_existing_state", json.dumps(task), task.get("name"))
        self.assertLess(load, lock)
        self.assertLess(lock, last)
        self.assertEqual(self.main[last]["block"][0], {
            "name": RECHECK, "ansible.builtin.include_tasks": "receipt.yml", "vars": {"guest_receipt_recheck": True}})
        self.assertEqual(len(self.main), last + 1)

    def receipt_reads(self) -> list[bool]:
        """For each read of the receipt, in order: whether the Machine's lock was held."""
        return [entry["locked"] for entry in self.held if entry["call"][0] == "python" and "--receipt" in entry["call"]]

    def test_start_through_the_lock(self) -> None:
        """The control: an unchanged automatic receipt is reduced, as its own bytes allow."""
        self.assertEqual(self.lifecycle(), "", self.output)
        self.assertEqual((self.committed["memory_mb"], self.committed["memory_request"]), (10240, "auto"))
        self.assertEqual(self.commands(), ["domstate", "domstats", "dumpxml", "define", "autostart", "domstats", "start", "domstate"])
        # The first read decides the gates before the lock; every later read, and
        # everything libvirt is asked from then on, happens while this start holds it.
        reads = self.receipt_reads()
        self.assertEqual(len(reads), 3, self.held)
        self.assertFalse(reads[0], "the first receipt read is expected before the Machine lock exists")
        self.assertTrue(reads[1], "the second receipt read occurred without the Machine lock")
        self.assertTrue(reads[2], "the read-back of the committed receipt occurred without the Machine lock")
        domain = [entry for entry in self.held if entry["call"][0] == "domain"]
        self.assertEqual([entry["call"][1] for entry in domain], self.commands())
        for entry in domain:
            self.assertTrue(entry["locked"], f"{entry['call'][1]} occurred without the Machine lock")
        # A prediction takes no Machine lock and defines nothing.
        self.again()
        self.assertEqual(self.lifecycle(check=True), "", self.output)
        self.assertEqual(self.receipt_reads(), [False, False])
        self.assertFalse([entry for entry in self.held if entry["locked"]], self.held)
        self.assertNotIn("define", self.commands())
        # The same bytes written again by someone else are not a change.
        self.again()
        self.assertEqual(self.lifecycle(replaced=self.written()), "", self.output)
        self.assertEqual(self.committed["memory_mb"], 10240)

    def test_receipt_replaced_before_the_lock(self) -> None:
        """A confirmed reconfiguration fixed the size while this start waited: same MiB, same XML."""
        for name, replaced, check in (
            ("now a fixed size", self.written(memory_request=16384), False),
            ("now a fixed size, predicted", self.written(memory_request=16384), True),
            ("now unrecorded", self.written().replace("memory_request: auto\n", ""), False),
            ("another size", self.written(memory_mb=8192), False),
        ):
            with self.subTest(name):
                self.again()
                self.assertNotEqual(replaced, self.written())
                failure = self.lifecycle(replaced=replaced, check=check)
                self.assertIn(CHANGED, failure)
                self.assertIn("Nothing was changed; run start again.", failure)
                # Under memory pressure the stale automatic receipt would have been reduced.
                self.assertEqual(self.domain, [])
                self.assertNotIn("would start", self.output)
                self.assertEqual((self.root / "state.yml").read_text(), replaced)
                self.assertEqual((self.root / "inactive.xml").read_text(), self.source)
                self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        # A receipt that appears or disappears in between is a change too.
        self.again()
        gone = [{"name": "Another operation destroys the Machine", "ansible.builtin.file": {
            "path": str(self.root / "state.yml"), "state": "absent"}}]
        load, first, last = (self.names.index(name) for name in (LOAD, LOCKED_FIRST, LOCKED_LAST))
        self.assertIn(CHANGED, self.start(entry=[self.main[load], *gone, *self.main[first:last + 1]]))
        self.assertEqual(self.domain, [])
        self.assertIsNone(self.committed)
        self.assertFalse((self.root / "machine.lock").exists())

    def test_started_meanwhile(self) -> None:
        """Another start launched dev-01 between this one's inspection and its lock, and left the receipt as it was."""
        launch = {"name": "Another start launches dev-01", "check_mode": False,
                  "ansible.builtin.file": {"path": str(self.root / "launched"), "state": "touch"}}
        counted = {"name": "Libvirt counts dev-01 among the active domains", "check_mode": False,
                   "ansible.builtin.copy": {"dest": str(self.root / "domstats"),
                                            "content": ACTIVE + "Domain: 'dev-01'\n  balloon.maximum=16777216\n"}}
        running = "dev-01 is running now, not shut off as this start first found it"
        for name, meanwhile, words, asked in (
            ("running and counted", [launch, counted], running, ["domstate"]),
            ("running", [launch], running, ["domstate"]),
            # The two observations disagree: the one that sizes the Machine still refuses.
            ("counted", [counted], "dev-01 is already active", ["domstate", "domstats"]),
        ):
            for check in (False, True):
                with self.subTest(name, check=check):
                    self.again()
                    (self.root / "domstats").unlink(missing_ok=True)
                    failure = self.lifecycle(meanwhile=meanwhile, check=check)
                    self.assertIn(words, failure)
                    self.assertEqual(self.commands(), asked)
                    self.assertNotIn("would start", self.output)
                    self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
                    for xml in ("inactive.xml", "managed.xml"):
                        self.assertEqual((self.root / xml).read_text(), self.source, xml)
                    self.assertEqual(list(self.root.glob("privatestack-reconfigure.*")), [])
        (self.root / "domstats").unlink()

    def test_duplicate_receipt(self) -> None:
        """A receipt with two answers stops every operation before libvirt hears of it."""
        for name, request in TWO_ANSWERS.items():
            text = self.written().replace("memory_request: auto\n", request)
            self.assertEqual(text.count("memory_request"), 2)
            for operation in ("start", "reset", "reconfigure", "power-cycle", "resize", "destroy"):
                with self.subTest(name, operation=operation):
                    self.again()
                    failure = self.lifecycle(operation, receipt=text)
                    self.assertIn("is ambiguous: duplicate mapping key: memory_request", failure)
                    self.assertIn("dev-01's receipt must say each thing once", failure)
                    self.assertEqual(self.domain, [])
                    self.assertEqual((self.root / "state.yml").read_text(), text)
                    for xml in ("inactive.xml", "managed.xml"):
                        self.assertEqual((self.root / xml).read_text(), self.source)
            # It can also arrive while the operation waits: the read under the lock uses the same loader.
            with self.subTest(name, arrives="late"):
                self.again()
                failure = self.lifecycle(replaced=text)
                self.assertIn("is ambiguous: duplicate mapping key: memory_request", failure)
                self.assertEqual(self.domain, [])
                self.assertEqual((self.root / "state.yml").read_text(), text)


if __name__ == "__main__":
    unittest.main()
