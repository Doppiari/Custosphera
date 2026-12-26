#!/usr/bin/env python3
"""A managed start runs a GPU lease Machine with or without the GPU (ADR 0019).

  1. The order inside the start is in guest_order_contract.py. Here libvirt
     refuses a definition made without both start locks.
  2. Asked for no GPU while another Machine holds it: the ownership check is
     not made, and the Machine is defined without the GPU and started.
  3. Asked for the GPU while another Machine holds it: the shape is defined,
     then the ownership check refuses and names the holder.
  4. A running Machine keeps its shape: the other one is refused before any
     lock, and its own one changes nothing.
  5. No choice runs the defined shape, as before. A choice nobody reviewed, a
     choice for a Machine without the lease and a choice given to anything but
     Start are refused before any lock.
  6. A shape change alone leaves the receipt's values as they were, whatever
     the spec says today, and is taken back whole when it fails.
  7. A smaller automatic allocation in the same start keeps the chosen shape.

The tasks are the role's own, run on the guest memory bench, the comparison of
validate.yml, vfio-registry.yml and its tool included. Libvirt is a recording
stub that knows a second Machine, other-01.
"""
from __future__ import annotations

import json
import sys
import unittest
from typing import Any

import yaml

import guest_contract as guest
from gpu_lease_validation_contract import LeaseBench
from guest_memory_bench import PENDING, ROLE

REGISTRY_TOOL = guest.ROOT / "tools/vfio_registry.py"
LOCK_TOOL = guest.ROOT / "roles/guest/files/guest-lock.py"
HOLDER = "other-01"
IN_USE = f"are in use by running domain {HOLDER}"
ENTRY = "Offline reconfiguration requires a complete shut-off managed guest"
OTHER = {"with": "without", "without": "with"}

# In front of the bench's libvirt: the second Machine, and no definition
# outside the two locks of a start.
VIRSH = r"""#!{python} -I
import json
import os
import sys
from pathlib import Path

here = Path(__file__).parent
args = sys.argv[1:]


def answer(text):
    with (here / "calls").open("a") as out:
        print(json.dumps(["domain", *args]), file=out)
    sys.stdout.write(text)
    sys.exit(0)


if args[0] == "list":
    running = ["{holder}"] if (here / "holder-runs").exists() else []
    answer("\n".join(["dev-01", "{holder}"] if "--all" in args else running) + "\n")
if args == ["dumpxml", "--inactive", "{holder}"]:
    answer((here / "holder.xml").read_text())
if args[0] == "define" and not ((here / "gpu.lock").is_dir() and (here / "capacity.lock").is_dir()):
    sys.exit("error: defined outside the locks of a start")
os.execv(here / "domain", [str(here / "domain"), *args])
"""


class Choice(LeaseBench):
    """One start of dev-01, whose receipt says 8192 MiB, which fits, unless a test says otherwise."""

    def setUp(self) -> None:
        super().setUp()
        virsh = self.root / "virsh"
        virsh.write_text(VIRSH.replace("{python}", sys.executable).replace("{holder}", HOLDER))
        virsh.chmod(0o700)
        self.variables.update(guest_virsh_bin=str(virsh), guest_operation="start")
        (self.root / "vfio-registry.yml").write_bytes((ROLE / "tasks/vfio-registry.yml").read_bytes())
        (self.root / "holder.xml").write_text(self.shape("with").replace("dev-01", HOLDER))

    def ask(self, choice: Any, defined: str | None, *, size: int = 8192, **options: Any) -> str:
        """A start asked for `choice` of a Machine defined in the `defined` shape; its failure, or nothing."""
        self.again()
        self.variables["guest_start_gpu"] = choice
        xml = self.shape(defined, size)
        return self.start(size=size, managed=xml, inactive=xml, **options)

    def tools(self, tool: Any) -> list[list[str]]:
        return [call for call in self.calls if call[0] == "python" and call[1] == str(tool)]

    def each(self, cases: list[dict[str, Any]], defined: str | None, *, include: dict[str, Any] | None = None,
             **options: Any) -> list[tuple[str, list[list[str]]]]:
        """Several attempts in one playbook, each with its own variables: its failure, and what it called."""
        entry: list[dict[str, Any]] = []
        for number, variables in enumerate(cases):
            entry += [
                {"ansible.builtin.lineinfile": {"path": str(self.root / "calls"), "create": True,
                                                "line": json.dumps(["case", str(number)])}, "check_mode": False},
                {"vars": variables,
                 "block": [include or {"ansible.builtin.include_tasks": "start.yml"}],
                 "rescue": [{"ansible.builtin.copy": {"dest": str(self.root / f"failure-{number}"),
                                                      "content": "{{ ansible_failed_result.msg }}"},
                             "check_mode": False}]}]
        for old in self.root.glob("failure-*"):
            old.unlink()
        self.assertEqual(self.ask("", defined, entry=entry, **options), "", self.output)
        outcome: list[tuple[str, list[list[str]]]] = []
        for call in self.calls:
            if call[0] == "case":
                failure = self.root / f"failure-{call[1]}"
                outcome.append((failure.read_text() if failure.exists() else "", []))
            else:
                outcome[-1][1].append(call)
        self.assertEqual(len(outcome), len(cases))
        return outcome

    def now(self, shape: str | None, size: int = 8192) -> None:
        """Libvirt and the managed file both hold the reviewed render of this shape."""
        for name in ("inactive.xml", "managed.xml"):
            self.assertEqual((self.root / name).read_text(), self.shape(shape, size), name)

    def kept(self, shape: str | None, size: int = 8192) -> None:
        """Nothing persistent changed and nothing was launched."""
        self.untouched()
        self.now(shape, size)

    def test_without_while_another_machine_has_the_gpu(self) -> None:
        (self.root / "holder-runs").touch()
        for check in (True, False):
            with self.subTest(check=check):
                self.assertEqual(self.ask("without", "with", check=check), "", self.output)
                self.assertEqual(self.tools(REGISTRY_TOOL), [])
                self.assertNotIn("list", self.commands())
                if check:
                    self.kept("with")
                    self.assertIn("would redefine dev-01 without the GPU,", self.output)
                    self.assertIn("would start dev-01 without the GPU, with 8192 MiB", self.output)
                    self.assertNotIn("started dev-01", self.output)
                else:
                    self.now("without")
                    self.assertEqual((self.commands().count("define"), self.commands().count("start")), (1, 1))
                    self.assertLess(self.commands().index("define"), self.commands().index("start"))
                    self.assertIn("started dev-01 without the GPU", self.output)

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
                    self.assertLess(self.commands().index("define"), self.commands().index("list"))
        # The holder stops, and the same request goes through.
        (self.root / "holder-runs").unlink()
        self.assertEqual(self.ask("with", "without"), "", self.output)
        self.now("with")
        self.assertEqual(len(self.tools(REGISTRY_TOOL)), 1)
        self.assertEqual(self.commands().count("start"), 1)
        self.assertIn("started dev-01 with the GPU", self.output)

    def test_a_running_machine_keeps_its_shape(self) -> None:
        self.variables["guest_domain_state"] = "running"
        for shape, check in (("with", False), ("without", False), ("with", True)):
            with self.subTest(shape, check=check):
                other = OTHER[shape]
                outcome = self.each([{"guest_start_gpu": choice} for choice in (other, shape, "")], shape, check=check)
                self.assertEqual([failure for failure, _ in outcome], [
                    f"dev-01 is running {shape} the GPU; shut it down before starting it {other} the GPU.", "", ""])
                for _, calls in outcome:
                    # Validation read the definition. No lock was taken, and nothing else was asked of libvirt.
                    self.assertFalse([call for call in calls if call[1] == str(LOCK_TOOL)], calls)
                    self.assertEqual([call[1] for call in calls if call[0] == "domain"], ["dumpxml"])
                self.assertNotIn("started dev-01", self.output)
                self.kept(shape)

    def test_no_choice_runs_the_defined_shape(self) -> None:
        checked = ["dumpxml", "domstate", "list", "list", "dumpxml", "dumpxml", "domstats", "start", "domstate"]
        unchecked = ["dumpxml", "domstate", "domstats", "start", "domstate"]
        # The last one is asked for the shape it already has: the same path.
        for choice, lease, shape, commands in (("", "optional", "with", checked), ("", "optional", "without", unchecked),
                                               ("", None, None, checked), ("without", "optional", "without", unchecked)):
            with self.subTest(choice=choice, lease=lease, shape=shape):
                self.plan["gpu_lease"] = lease
                self.assertEqual(self.ask(choice, shape), "", self.output)
                self.assertEqual(self.commands(), commands)
                self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
                self.now(shape)
                if shape is None:
                    self.assertNotIn("started dev-01", self.output)
                else:
                    self.assertIn(f"started dev-01 {shape} the GPU", self.output)

    def test_a_choice_that_cannot_be_honoured(self) -> None:
        unknown, elsewhere = "guest_start_gpu must be with, without or empty", "only a Start takes it"
        cases = [(choice, lease, operation, state, words) for choice, lease, operation, words in (
            ("yes", "optional", "start", unknown), ("With", "optional", "start", unknown),
            (True, "optional", "start", unknown), (None, "optional", "start", unknown),
            (["with"], "optional", "start", unknown), ("maybe", None, "start", unknown),
            ("with", None, "start", "dev-01 has no GPU lease"), ("without", None, "start", "dev-01 has no GPU lease"),
            ("without", "optional", "power-cycle", elsewhere), ("with", "optional", "create", elsewhere),
        ) for state in ("shut off", "running")]
        outcome = self.each([{"guest_start_gpu": choice, "guest_plan": {**self.plan, "gpu_lease": lease},
                              "guest_operation": operation, "guest_domain_state": state}
                             for choice, lease, operation, state, _ in cases], "with")
        for case, (failure, calls) in zip(cases, outcome, strict=True):
            with self.subTest(case):
                self.assertIn(case[-1], failure)
                self.assertEqual(calls, [])
        self.kept("with")

    def test_a_shape_change_keeps_the_receipt(self) -> None:
        """The spec says auto today; the receipt keeps what it says of the size, or that it says nothing."""
        self.assertEqual(self.plan["memory_request"], "auto")
        for chosen, request in (("without", 8192), ("without", None), ("with", "auto")):
            with self.subTest(chosen, request=request):
                shape = OTHER[chosen]
                self.assertEqual(self.ask(chosen, shape, recorded={"memory_request": request}), "", self.output)
                self.assertEqual(self.committed, yaml.safe_load(self.receipt))
                self.now(chosen)
                self.assertEqual(self.commands().count("define"), 1)
                # The first validation found the old shape, the transaction's own the new one.
                found = [self.output.index(f"dev-01 is defined {name} the GPU") for name in (shape, chosen)]
                self.assertEqual(found, sorted(found))

    def test_a_pending_expansion_refuses_the_change(self) -> None:
        """In a prediction too, which would otherwise promise a start."""
        failure = self.ask("without", "with", check=True, recorded={"resize_pending": {"from_gib": 100, "to_gib": 200}})
        self.assertIn(PENDING, failure)
        self.assertNotIn("would start", self.output)
        self.kept("with")

    def test_a_failed_change_is_taken_back(self) -> None:
        (self.root / "rollback").touch()
        failure = self.ask("without", "with")
        self.assertIn("were restored and checked", " ".join(failure.split()))
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.now("with")
        self.assertNotIn("start", self.commands())

    def test_a_smaller_allocation_keeps_the_chosen_shape(self) -> None:
        self.assertEqual(self.ask("without", "with", size=16384), "", self.output)
        self.now("without", 10240)
        self.assertEqual(self.committed, {**yaml.safe_load(self.receipt), "memory_mb": 10240})
        self.assertEqual(self.commands().count("define"), 2)
        self.assertIn("dev-01 was reduced from 16384 MiB to 10240 MiB", self.output)
        self.assertEqual(self.ask("without", "with", size=16384, check=True), "", self.output)
        self.kept("with", 16384)
        self.assertEqual(self.output.count("would redefine dev-01 without the GPU,"), 2)
        self.assertRegex(self.output, r"would start dev-01 without the GPU, with 10240 MiB after the live "
                                      r"capacity check, reduced from 16384 MiB")
        # The reduction alone fails: the Machine keeps the chosen shape and its size.
        (self.root / "refused-define").write_text("2")
        self.assertIn("were restored and checked", " ".join(self.ask("without", "with", size=16384).split()))
        self.now("without", 16384)
        self.assertEqual(self.committed, yaml.safe_load(self.receipt))
        self.assertNotIn("start", self.commands())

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
