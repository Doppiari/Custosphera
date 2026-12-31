#!/usr/bin/env python3
"""Exercise the live guest budget and the readers of the spec, the receipt and the reservations.

The start tasks are exercised by the three other guest_memory contracts; the
last test here requires that the four files hold every test once.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

import guest_contract as guest
from guest_memory_bench import (
    ACTIVE, AUTO, BIG, CLOSE, FIXED, HARDWARE, HEADROOM, NITRO, RECEIPT, RECEIPT_TOOL,
    REPEATED_HEADROOM, RESERVATIONS, REVIEW, ROLE, SERVICE, SMALL, SMALLER, STOP, TWO_ANSWERS,
    TWO_RESERVATIONS, resolve,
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


# Every test of a Machine's memory, under the file that runs it. They were one
# file, which took longer than every other check; verify.sh runs each file
# matching tests/*_contract.py, so each part is a check of its own. A test, or
# a file named guest_memory*_contract.py, that is added, moved or renamed is
# written here too.
PARTS: dict[str, dict[str, tuple[str, ...]]] = {
    "guest_memory_contract.py": {
        "Budget": (
            "test_incident", "test_limits", "test_explicit", "test_promised",
            "test_promised_to_services_only", "test_below_image_minimum", "test_floor",
            "test_standard", "test_recorded", "test_invalid_inputs", "test_repeated_inputs",
            "test_duplicate_policy", "test_duplicate_reservations", "test_candidate_active",
            "test_profile_file",
        ),
        "Spec": ("test_repeated_keys",),
        "Receipt": (
            "test_creation_records_the_request", "test_reset_keeps_what_the_old_receipt_says",
        ),
        "ReadBack": ("test_expansion_reads_back_its_receipt",),
        "Loader": (
            "test_one_answer", "test_two_answers", "test_not_a_receipt", "test_the_file_itself",
            "test_only_this_loader_publishes_the_receipt",
        ),
        "Reservations": ("test_one_answer",),
        "Parts": ("test_every_test_is_in_one_part",),
    },
    "guest_memory_start_contract.py": {
        "Start": (
            "test_check_mode", "test_pending_expansion", "test_invalid_read", "test_linked_read",
            "test_manual_confirmation", "test_unconfirmed_reduction_only",
            "test_receipt_must_record_auto", "test_fixed_receipt_above_the_automatic_ceiling",
            "test_confirmed_reconfiguration_resolves_again",
            "test_confirmed_reconfiguration_records_the_request",
            "test_unplugged_cable_survives_a_reduction",
            "test_unplugged_cable_survives_a_confirmed_reconfiguration",
            "test_plugged_cable_is_not_written", "test_only_one_render_is_told_of_the_cable",
            "test_only_the_interface_says_where_the_cable_is", "test_unknown_cable_is_refused",
        ),
    },
    "guest_memory_rollback_contract.py": {
        "Start": (
            "test_shrink", "test_reduction_names_its_cause", "test_rollback",
            "test_rollback_restores_the_captured_definition",
            "test_rollback_keeps_the_cable_unplugged", "test_rollback_readback_failed",
            "test_rollback_file_restoration_failed", "test_incomplete_rollback",
            "test_stale_rollback_source", "test_duplicate_host_policy",
            "test_receipt_lost_after_commit", "test_absence_clears_the_last_read",
            "test_ambiguous_host_profile_report", "test_duplicate_service_receipt",
        ),
    },
    "guest_memory_outcome_contract.py": {
        "Start": (
            "test_pressure_during_commit", "test_explicit", "test_fitting", "test_oom",
            "test_earlier_kill", "test_old_kill_inside_the_attempt", "test_no_journal_mark",
            "test_killed_inside_the_start_command", "test_start_command_refused",
            "test_state_unreadable", "test_state_query_failed", "test_unrelated_kill",
        ),
        "Locked": (
            "test_order", "test_start_through_the_lock", "test_receipt_replaced_before_the_lock",
            "test_started_meanwhile", "test_duplicate_receipt",
        ),
    },
}


def held(path: Path) -> list[str]:
    """The tests unittest finds in one file, as Class.test. The file is loaded; none of its tests runs."""
    spec = importlib.util.spec_from_file_location(f"part_of_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    found: list[str] = []
    waiting: list[Any] = [unittest.TestLoader().loadTestsFromModule(module)]
    while waiting:
        test = waiting.pop()
        if isinstance(test, unittest.TestSuite):
            waiting.extend(test)
        else:
            found.append(".".join(test.id().rsplit(".", 2)[1:]))
    return sorted(found)


class Parts(unittest.TestCase):
    """Between them the files of PARTS run every test once, and no other file takes one away."""

    maxDiff = None

    def test_every_test_is_in_one_part(self) -> None:
        tests = Path(__file__).resolve().parent
        self.assertEqual(sorted(path.name for path in tests.glob("guest_memory*_contract.py")), sorted(PARTS),
                         "the files on disk are not the listed parts")
        listed = [f"{case}.{name}" for classes in PARTS.values() for case, names in classes.items() for name in names]
        self.assertEqual(sorted({test for test in listed if listed.count(test) > 1}), [],
                         "a test is listed in two parts")
        for filename, classes in PARTS.items():
            with self.subTest(filename):
                self.assertEqual(held(tests / filename),
                                 sorted(f"{case}.{name}" for case, names in classes.items() for name in names))


if __name__ == "__main__":
    unittest.main()
