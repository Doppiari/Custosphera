#!/usr/bin/env python3
"""A managed start runs a GPU lease Machine with or without the GPU (ADR 0019).

  1. Asked for no GPU while another Machine holds it: the ownership check is
     not made, and the Machine is defined without the GPU and started.
  2. No choice runs the defined shape, as before.
  3. A shape change alone leaves the receipt's values as they were, whatever
     the spec says today, and is taken back whole when it fails, or when
     libvirt then holds the other shape.
  4. A smaller automatic allocation in the same start keeps the chosen shape.
  5. The start says "started" only after everything it proves.

What such a start refuses is in gpu_lease_start_refusals_contract.py, and the
order inside it in guest_order_contract.py.

The tasks are the role's own, run on the bench of gpu_lease_start_bench.py from
the point where main.yml refuses a choice to its dispatch: the locks, the
comparison of validate.yml, vfio-registry.yml and its tool included. Libvirt is
a recording stub that knows a second Machine, other-01; the GPU policy step is
recorded.
"""
from __future__ import annotations

import unittest

import yaml

from gpu_lease_start_bench import LOCK_TOOL, OTHER, REGISTRY_TOOL, ChoiceBench
from gpu_lease_validation_contract import POLICY


class Choice(ChoiceBench):
    """One start of dev-01, whose receipt says 8192 MiB, which fits, unless a test says otherwise."""

    def test_without_while_another_machine_has_the_gpu(self) -> None:
        (self.root / "holder-runs").touch()
        for check in (True, False):
            with self.subTest(check=check):
                self.assertEqual(self.ask("without", "with", check=check), "", self.output)
                self.assertEqual(self.tools(REGISTRY_TOOL), [])
                self.assertNotIn("list", self.commands())
                # The Machine's own GPU policy is in place before a run without the GPU too.
                locked = next(i for i, call in enumerate(self.calls) if self.locks([call], "acquire"))
                self.assertEqual(self.calls.count(POLICY), 1)
                self.assertGreater(self.calls.index(POLICY), locked if not check else -1)
                self.assertLess(self.calls.index(POLICY), self.calls.index(
                    ["python", str(LOCK_TOOL), "acquire", "--lock", self.plan["gpu_lock_path"]]))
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

    def test_a_failed_change_is_taken_back(self) -> None:
        (self.root / "rollback").touch()
        failure = self.ask("without", "with")
        self.assertIn("were restored and checked", " ".join(failure.split()))
        self.assertEqual((self.root / "state.yml").read_bytes(), self.receipt)
        self.now("with")
        self.assertNotIn("start", self.commands())

    def test_a_definition_that_kept_the_other_shape(self) -> None:
        """Libvirt says yes and holds the other reviewed shape: valid, and not what this start defined."""
        for size, attempt, kept, defined in ((8192, "1", self.shape("with", 8192), "with"),
                                             # The smaller allocation comes back with the GPU nobody asked about.
                                             (16384, "2", self.shape("with", 10240), "without")):
            with self.subTest(size):
                (self.root / "misdefines").write_text(attempt)
                (self.root / "kept.xml").write_text(kept)
                failure = self.ask("without", "with", size=size)
                self.assertIn("were restored and checked", " ".join(failure.split()))
                self.assertIn("dev-01 is defined with the GPU after this start defined it without", self.output)
                self.now(defined, size)
                self.assertEqual((self.root / "misdefines").read_text(), "-1")
                self.assertEqual(self.committed, yaml.safe_load(self.receipt))
                self.assertNotIn("start", self.commands())

    def test_an_unproved_disposable_boot_never_started(self) -> None:
        """Its agent never answers: the boot is stopped, and nothing says that it started."""
        self.disposable()
        self.variables.update(guest_qga_timeout_seconds=1, guest_disposable_agent_poll_seconds=1)
        failure = self.ask("without", "with")
        self.assertEqual(self.locks(self.calls, "acquire"),
                         ["machine.lock", "dev-01.inventory.lock", "gpu.lock", "capacity.lock"])
        self.assertFalse((self.root / "dev-01.inventory.lock").exists())
        self.assertIn("did not prove its QEMU Guest Agent closed", " ".join(failure.split()))
        self.assertIn("It has been stopped.", failure)
        self.assertEqual((self.commands().count("start"), self.commands().count("destroy")), (1, 1))
        self.assertNotIn("started dev-01", self.output)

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


if __name__ == "__main__":
    unittest.main()
