#!/usr/bin/env python3
"""Exercise the guest start tasks against a busy fixture host: reads, refusals and reconfigurations."""
from __future__ import annotations

import json
import unittest
import xml.etree.ElementTree as ET

import yaml

import guest_contract as guest
from guest_memory_bench import Bench, CLOSE, NITRO, PENDING, ROLE, cable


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

    def interface_defined(self, size: int, link: str) -> None:
        """libvirt and the managed file hold the template's document of this size, plus this link."""
        xml = (self.root / "defined.xml").read_text()
        self.assertEqual(xml, (self.root / "managed.xml").read_text())
        self.assertEqual(xml, cable(self.source_xml(size), link))
        interface, = ET.fromstring(xml).findall("./devices/interface")
        self.assertEqual([node.attrib for node in interface.findall("link")], [{"state": "down"}] if link else [])
        self.assertEqual(self.committed["memory_mb"], size)

    def test_unplugged_cable_survives_a_reduction(self) -> None:
        """The operator unplugged the cable in the saved definition: a smaller one keeps it unplugged."""
        for link in ("<link state='down'/>", '<link state="down"/>'):
            with self.subTest(link):
                self.again()
                self.assertEqual(self.start(inactive=cable(self.source_xml(16384), link)), "", self.output)
                self.interface_defined(10240, '<link state="down"/>')
                self.assertEqual(self.commands().count("define"), 1)
                self.assertIn(["start", "dev-01"], self.domain)

    def test_unplugged_cable_survives_a_confirmed_reconfiguration(self) -> None:
        self.reconfigure(guest_operation="reconfigure", guest_confirm_reconfigure="dev-01")
        (self.root / "manual").touch()
        (self.root / "meminfo").write_text(f"MemAvailable: {28000 * 1024} kB\n")
        for link in ("<link state='down'/>", '<link state="down"/>'):
            with self.subTest(link):
                self.again()
                self.assertEqual(self.start(size=10240, inactive=cable(self.source_xml(10240), link)), "", self.output)
                self.interface_defined(16384, '<link state="down"/>')

    def test_plugged_cable_is_not_written(self) -> None:
        """No link, or one that is up, is a plugged cable: the document says nothing about it."""
        for link in ("", "<link state='up'/>"):
            with self.subTest(link):
                self.again()
                self.assertEqual(self.start(inactive=cable(self.source_xml(16384), link)), "", self.output)
                self.interface_defined(10240, "")

    def test_only_the_interface_says_where_the_cable_is(self) -> None:
        """A link somewhere else in the document is not the cable, and the spelling of the XML is not the answer."""
        for link, elsewhere, defined in (
            ("<link state='up'/>", "<link state='down'/><link state=\"down\"/>", ""),
            ("", "<link state='down'/><link state=\"down\"/>", ""),
            ("<link  state = 'down' ></link>", "<link state='up'/>", '<link state="down"/>'),
        ):
            with self.subTest(link):
                self.again()
                captured = cable(self.source_xml(16384), link)
                self.assertEqual(captured.count("  <metadata>\n"), 1)
                captured = captured.replace(
                    "  <metadata>\n", f'  <metadata>\n    <note xmlns="urn:example:note">{elsewhere}</note>\n')
                self.assertEqual(self.start(inactive=captured), "", self.output)
                self.interface_defined(10240, defined)

    def test_unknown_cable_is_refused(self) -> None:
        """Neither up nor down is no answer: the start stops before it defines anything."""
        for link in ("<link state='sideways'/>", "<link/>", "<link state='up'/><link state='down'/>"):
            with self.subTest(link):
                self.again()
                self.assertTrue(self.start(inactive=cable(self.source_xml(16384), link)))
                self.assertIn("neither plugged in nor unplugged", self.output)
                self.untouched()

    def test_only_one_render_is_told_of_the_cable(self) -> None:
        """The answer belongs to the render of the target: a fact would follow every later render of the run."""
        told = []
        for path in sorted((ROLE / "tasks").glob("*.yml")):
            for task in guest.walk_tasks(yaml.safe_load(path.read_text())):
                own = {key: value for key, value in task.items() if key not in ("block", "rescue", "always")}
                if "guest_interface_unplugged" in json.dumps(own):
                    told.append((path.name, own["name"], "guest_interface_unplugged" in own.get("vars", {}),
                                 own.get("ansible.builtin.template", {}).get("src")))
        self.assertEqual(told, [("reconfigure.yml", "Render the target managed domain XML transiently", True,
                                 "domain.xml.j2")])


if __name__ == "__main__":
    unittest.main()
