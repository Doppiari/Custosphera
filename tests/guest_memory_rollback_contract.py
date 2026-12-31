#!/usr/bin/env python3
"""Exercise the guest start tasks against a busy fixture host: reductions and their rollback."""
from __future__ import annotations

import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

import guest_contract as guest
from guest_memory_bench import (
    ADDRESS, BIG, Bench, HARDWARE, HEADROOM, NITRO, REPEATED_HEADROOM, SECOND_DISK, SERVICE, SMALL,
    TARGET, TWO_RESERVATIONS, UNBOUND, cable, disks,
)


class Start(Bench):
    """The start tasks themselves, entered where main.yml dispatches them."""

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

    def test_rollback_keeps_the_cable_unplugged(self) -> None:
        """A refused commit gives libvirt back the document it held, with the operator's unplugged cable."""
        captured = cable(self.source_xml(16384), "<link state='down'/>")
        (self.root / "rollback").touch()
        self.assertIn("were restored and checked.", self.start(inactive=captured))
        self.assertEqual(self.commands().count("define"), 2)
        for name in ("defined.xml", "inactive.xml"):
            self.assertEqual((self.root / name).read_text(), captured, name)
        self.assertEqual((self.root / "managed.xml").read_text(), self.source)
        self.assertNotIn(["start", "dev-01"], self.domain)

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


if __name__ == "__main__":
    unittest.main()
