#!/usr/bin/env python3
"""Exercise the guest start tasks against a busy fixture host: what a start reports, and the lock."""
from __future__ import annotations

import json
import unittest
from typing import Any

import yaml

from guest_memory_bench import (
    ACTIVE, Bench, CHANGED, JOURNAL_READ, LOAD, LOCK, LOCKED_FIRST, LOCKED_LAST, MESSAGE, OOM,
    RECHECK, ROLE, TWO_ANSWERS,
)


class Start(Bench):
    """The start tasks themselves, entered where main.yml dispatches them."""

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
