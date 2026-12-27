#!/usr/bin/env python3
"""What a managed start of a GPU lease Machine refuses, and what it leaves (ADR 0019).

  1. A choice nobody reviewed, a choice for a Machine without the lease and a
     choice given to anything but Start are refused before any lock, and
     before a power cycle stops QEMU.
  2. A running Machine keeps its shape: the other one is refused before any
     lock, and its own one takes none and changes nothing.
  3. Asked for the GPU while another Machine holds it, or only its Looking
     Glass device: the shape is defined, then the ownership check refuses and
     names the holder. A prediction refuses the same.
  4. A GPU function in a domain HyperLab does not manage, an ambiguous hardware
     report or device policy and a pending disk expansion: nothing is defined.
  5. The offline transaction admits a shape change only from a start that
     chose it, under both locks, with the recorded size, profile and vCPUs.

The tasks are the role's own, run on the bench of gpu_lease_start_bench.py from
the point where main.yml refuses a choice to its dispatch: the locks, the
comparison of validate.yml, vfio-registry.yml and its tool included. Libvirt is
a recording stub that knows a second Machine, other-01; the GPU policy step is
recorded.
"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

import guest_contract as guest
from gpu_lease_start_bench import ENTRY, HOLDER, IN_USE, OTHER, PLANNING, REGISTRY_TOOL, ChoiceBench
from gpu_lease_validation_contract import HOSTDEV
from guest_memory_bench import HARDWARE, PENDING, ROLE


class Choice(ChoiceBench):
    """One start of dev-01, whose receipt says 8192 MiB, which fits, unless a test says otherwise."""

    def test_a_choice_that_cannot_be_honoured(self) -> None:
        unknown, elsewhere = "guest_start_gpu must be with, without or empty", "only a Start takes it"
        cases = [(choice, lease, operation, state, words) for choice, lease, operation, words in (
            ("yes", "optional", "start", unknown), ("With", "optional", "start", unknown),
            (True, "optional", "start", unknown), (None, "optional", "start", unknown),
            (["with"], "optional", "start", unknown), ("maybe", None, "start", unknown),
            ("with", None, "start", "dev-01 has no GPU lease"), ("without", None, "start", "dev-01 has no GPU lease"),
            ("without", "optional", "power-cycle", elsewhere), ("with", "optional", "create", elsewhere),
        ) for state in ("shut off", "running")]
        # Another operation holds the Machine: the refusal is still about the choice.
        self.lock.mkdir()
        for check in (False, True):
            outcome = self.each([{"guest_start_gpu": choice, "guest_plan": {**self.plan, "gpu_lease": lease},
                                  "guest_operation": operation, "guest_domain_state": state,
                                  "guest_confirm_power_cycle": "dev-01"}
                                 for choice, lease, operation, state, _ in cases], "with", check=check)
            for case, (failure, calls) in zip(cases, outcome, strict=True):
                with self.subTest(case, check=check):
                    self.assertIn(case[-1], failure)
                    self.assertEqual(calls, [])
            self.assertNotIn("would force-stop", self.output)
            self.kept("with")

    def test_a_running_machine_keeps_its_shape(self) -> None:
        self.variables["guest_domain_state"] = "running"
        for shape, check in (("with", False), ("without", False), ("with", True)):
            with self.subTest(shape, check=check):
                other = OTHER[shape]
                outcome = self.each([{"guest_start_gpu": choice} for choice in (other, shape, "")], shape, check=check)
                self.assertEqual([failure for failure, _ in outcome], [
                    f"dev-01 is running {shape} the GPU; shut it down before starting it {other} the GPU.", "", ""])
                refused, same, unasked = (calls for _, calls in outcome)
                # An explicit choice is validated without a lock; the refusal comes before one is looked at.
                self.assertEqual((self.locks(refused, "check"), self.locks(refused, "acquire")), ([], []))
                self.assertEqual((self.locks(same, "check"), self.locks(same, "acquire")), (["machine.lock"], []))
                # Without a choice nothing changed: this start holds the Machine's lock, a prediction does not.
                self.assertEqual(self.locks(unasked, "acquire"), [] if check else ["machine.lock"])
                for calls, reads in ((refused, 1), (same, 2), (unasked, 1)):
                    self.assertEqual([call[1] for call in calls if call[0] == "domain"], ["dumpxml"] * reads)
                self.assertNotIn("started dev-01", self.output)
                self.kept(shape)

    def test_a_running_disposable_machine_needs_no_publication_lock(self) -> None:
        self.disposable()
        self.variables["guest_domain_state"] = "running"
        self.assertEqual(self.ask("without", "without"), "", self.output)
        self.assertEqual(self.locks(self.calls, "acquire"), [])
        self.assertEqual(self.commands(), ["dumpxml", "dumpxml"])
        self.kept("without")

    def test_a_running_choice_must_still_match(self) -> None:
        """Only the second validation sees the new shape. The receipt bytes never change."""
        self.disposable()
        self.variables["guest_domain_state"] = "running"
        for choice, check in (("without", False), ("with", True)):
            with self.subTest(choice=choice, check=check):
                other = OTHER[choice]
                (self.root / "second.xml").write_text(self.shape(other, 8192))
                failure = self.ask(choice, choice, check=check)
                self.assertEqual(self.commands(), ["dumpxml", "dumpxml"])
                self.assertEqual(self.locks(self.calls, "acquire"), [])
                self.kept(choice)
                self.assertEqual(failure, f"dev-01 is running {other} the GPU; "
                                          f"shut it down before starting it {choice} the GPU.")

    def test_with_while_another_machine_has_the_gpu(self) -> None:
        (self.root / "holder-runs").touch()
        for check in (True, False):
            with self.subTest(check=check):
                self.assertNotEqual(self.ask("with", "without", check=check), "")
                self.assertIn(IN_USE, self.output)
                self.assertNotIn("start", self.commands())
                self.assertNotIn("would start", self.output)
                if check:
                    self.kept("without")
                else:
                    self.now("with")
                    # Refused by the check that follows the definition, not by the one before it.
                    self.assertGreater(len(self.commands()) - self.commands()[::-1].index("list"),
                                       self.commands().index("define"))
        # The holder stops, and the same request goes through.
        (self.root / "holder-runs").unlink()
        self.assertEqual(self.ask("with", "without"), "", self.output)
        self.now("with")
        self.assertEqual(len(self.tools(REGISTRY_TOOL)), 2)
        self.assertEqual(self.commands().count("start"), 1)
        self.assertIn("started dev-01 with the GPU", self.output)

    def test_a_function_of_an_unmanaged_domain(self) -> None:
        """Not running, and still not to be shared: nothing is defined over it."""
        (self.root / "holder.xml").write_text(
            f"<domain type=\"kvm\">\n  <name>{HOLDER}</name>\n  <devices>\n{HOSTDEV}  </devices>\n</domain>\n")
        for check in (True, False):
            with self.subTest(check=check):
                self.assertNotEqual(self.ask("with", "without", check=check), "")
                self.assertIn(f"are already assigned to libvirt domain {HOLDER}, which HyperLab does not manage",
                              self.output)
                self.kept("without")

    def test_only_the_looking_glass_device_is_taken(self) -> None:
        text, count = re.subn(r" *<hostdev .*?</hostdev>\n", "", (self.root / "holder.xml").read_text(), flags=re.S)
        self.assertEqual(count, 2)
        (self.root / "holder.xml").write_text(text)
        (self.root / "holder-runs").touch()
        for check in (True, False):
            with self.subTest(check=check):
                self.assertNotEqual(self.ask("with", "without", check=check), "")
                self.assertIn(f"Looking Glass device /dev/kvmfr0 is in use by running domain {HOLDER}", self.output)
                self.assertNotIn("would start", self.output)
                self.assertNotIn("start", self.commands())
                if check:
                    self.kept("without")
                else:
                    self.now("with")

    def planned_start(self) -> list[dict[str, Any]]:
        """Rebuild the live device plan before the lifecycle locks, as the role does."""
        tasks = yaml.safe_load((ROLE / "tasks/vfio.yml").read_text())
        planning = [task for task in tasks if task["name"] in PLANNING]
        self.assertEqual(len(planning), 2)
        with tempfile.TemporaryDirectory() as td:
            _, _, _, _, trust = guest.vfio_fixture(Path(td))
        self.variables.update(gpu_trust_levels=trust, hyperlab_looking_glass_build=guest.LG_BUILD,
                              hyperlab_looking_glass_device="/dev/kvmfr0", hyperlab_looking_glass_shm_mb=64,
                              hyperlab_looking_glass_spice_host="127.0.0.1", hyperlab_looking_glass_spice_port=5900)
        return [*planning, {"ansible.builtin.include_tasks": "lifecycle.yml"}]

    def test_a_hardware_report_with_two_answers(self) -> None:
        """Whichever comes last is not an answer, even when it is the right one."""
        entry = self.planned_start()
        report = Path(self.variables["guest_host_profile_report_path"])
        raw, nitro = report.read_text(), "host_profile: nitro-3060\n"
        self.assertEqual(raw.count(nitro), 1)
        report.write_text(raw.replace(nitro, "host_profile: no-gpu-passthrough\n" + nitro))
        self.assertNotEqual(self.ask("without", "with", entry=entry), "")
        self.assertIn("duplicate mapping key: host_profile", self.output)
        self.assertEqual(self.commands(), [])
        self.kept("with")
        report.write_text(raw)
        self.assertEqual(self.ask("without", "with", entry=entry, check=True), "", self.output)

    def test_a_device_policy_with_two_answers(self) -> None:
        """The last answer agrees with the receipt, even when another Machine holds the GPU."""
        entry = self.planned_start()
        profiles = self.root / "hardware.yml"
        self.variables["guest_host_profiles_file"] = str(profiles)
        raw, key = HARDWARE.read_text(), "    vfio_ids:\n"
        profiles.write_text(raw.replace(key, "    vfio_ids: []\n" + key, 1))
        self.assertEqual(yaml.safe_load(profiles.read_text())["host_profiles"], self.variables["host_profiles"])
        for held, check in ((False, False), (True, False), (True, True)):
            with self.subTest(held=held, check=check):
                if held:
                    (self.root / "holder-runs").touch()
                failure = self.ask("with", "without", entry=entry, check=check,
                                   recorded={"vfio": self.variables["guest_vfio"]})
                self.kept("without")
                self.assertNotEqual(failure, "")
                self.assertIn("duplicate mapping key: vfio_ids", self.output)
                self.assertEqual(self.commands(), [])
                self.assertEqual(self.locks(self.calls, "acquire"), [])

    def test_the_device_policy_must_agree(self) -> None:
        entry = self.planned_start()
        profiles = self.root / "hardware.yml"
        self.variables["guest_host_profiles_file"] = str(profiles)
        for field in ("vfio_ids", "cpu_pinning"):
            with self.subTest(field):
                reviewed = yaml.safe_load(HARDWARE.read_text())
                profile = reviewed["host_profiles"]["nitro-3060"]
                if field == "vfio_ids":
                    profile[field].reverse()
                else:
                    profile[field]["plans"]["4"]["vcpu_pins"].reverse()
                guest.write_yaml(profiles, reviewed)
                self.assertNotEqual(self.ask("with", "without", entry=entry, check=True), "")
                self.assertIn(f"{field} for nitro-3060 differs from the reviewed host profile file", self.output)
                self.assertEqual(self.commands(), [])
                self.kept("without")
        profiles.unlink()
        profiles.symlink_to(HARDWARE)
        self.assertNotEqual(self.ask("with", "without", entry=entry), "")
        self.assertIn("the reviewed host profile file cannot be opened", self.output)
        self.assertEqual(self.commands(), [])
        self.kept("without")

    def test_device_policy_inputs_are_required_once(self) -> None:
        """A missing file or a second answer on the command line cannot bypass the comparison."""
        with tempfile.TemporaryDirectory() as td:
            _, _, report, profiles, trust = guest.vfio_fixture(Path(td))
            result = guest.build_vfio_plan(self.plan, report, profiles, trust)
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = list(result.args)
            self.assertIn("--profiles-file", argv)
            for flag in ("--report", "--profiles-file", "--profiles-json"):
                index = argv.index(flag)
                for copies in (0, 2):
                    with self.subTest(flag=flag, copies=copies):
                        changed = argv[:index] + argv[index:index + 2] * copies + argv[index + 2:]
                        result = guest.run(*changed, stdin=json.dumps(self.plan))
                        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                        self.assertIn(flag, result.stderr)
            index = argv.index("--profiles-json") + 1
            argv[index] = '{"nitro-3060": {}, ' + argv[index][1:]
            result = guest.run(*argv, stdin=json.dumps(self.plan))
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertIn("duplicate JSON key: nitro-3060", result.stderr)
            # False compares equal to CPU 0 under ordinary Python mapping equality.
            profiles["nitro-3060"]["cpu_pinning"]["plans"]["4"]["emulator_cpus"][0] = False
            argv[index] = json.dumps(profiles)
            result = guest.run(*argv, stdin=json.dumps(self.plan))
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertIn("cpu_pinning for nitro-3060 differs", result.stderr)

    def test_a_pending_expansion_refuses_the_change(self) -> None:
        """In a prediction too, which would otherwise promise a start."""
        failure = self.ask("without", "with", check=True, recorded={"resize_pending": {"from_gib": 100, "to_gib": 200}})
        self.assertIn(PENDING, failure)
        self.assertNotIn("would start", self.output)
        self.kept("with")

    def test_the_transaction_admits_only_a_start_that_chose(self) -> None:
        """Entered directly, with one condition missing at a time; what stays would be admitted."""
        held = {"rc": 0}
        admitted = {"guest_reconfigure_gpu_shape_only": True, "guest_start_gpu": "without",
                    "guest_domain_gpu_run": "without", "guest_gpu_lock_acquire": held,
                    "guest_capacity_lock_acquire": held, "guest_resolved_memory_mb": 8192}
        cases: dict[str, dict[str, Any]] = {
            "not a shape change": {"guest_reconfigure_gpu_shape_only": False},
            "no GPU lock": {"guest_gpu_lock_acquire": {"rc": 1}},
            "no capacity lock": {"guest_capacity_lock_acquire": {"rc": 1}},
            "power cycle": {"guest_operation": "power-cycle"},
            "create": {"guest_operation": "create"},
            "no lease": {"guest_plan": {**self.plan, "gpu_lease": None}},
            "no choice": {"guest_start_gpu": ""},
            "another shape than the one chosen": {"guest_start_gpu": "with"},
            "another size": {"guest_resolved_memory_mb": 16384},
            "other vcpus": {"guest_plan": {**self.plan, "vcpus": self.plan["vcpus"] + 1}},
            "other profile": {"guest_plan": {**self.plan, "resource_profile": "heavy"}},
            "running": {"guest_domain_state": "running"},
        }
        outcome = self.each([{**admitted, **changed} for changed in cases.values()], "with",
                            include={"ansible.builtin.include_tasks": "reconfigure.yml"})
        for name, (failure, calls) in zip(cases, outcome, strict=True):
            with self.subTest(name):
                self.assertIn(ENTRY, failure)
                self.assertEqual(calls, [])
        self.kept("with")
        # The control, as a prediction: nothing missing, so the transaction goes on to libvirt.
        (failure, calls), = self.each([admitted], "with", check=True,
                                      include={"ansible.builtin.include_tasks": "reconfigure.yml"})
        self.assertEqual(failure, "", self.output)
        self.assertIn(["domain", "dumpxml", "--inactive", "dev-01"], calls)
        self.kept("with")


if __name__ == "__main__":
    unittest.main()
