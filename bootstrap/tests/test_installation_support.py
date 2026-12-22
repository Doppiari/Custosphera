# SPDX-License-Identifier: GPL-3.0-or-later
"""Which computers the installer accepts, before any disk is touched."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from installer_fixtures import (  # noqa: E402
    DISK, FLAG, GB, NITRO, OTHER_DISK, PREDATOR, STICK, VIRTUAL_MACHINE, disk, observe, planning, write_computer,
)

BOOTSTRAP = Path(__file__).resolve().parents[1]
MEDIUM = BOOTSTRAP / "iso/live-installer"
RULE, PROFILES = planning.RULE, planning.PROFILES_FILE


class Computer(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.count = 0

    def computer(self, disks=None, **facts):
        self.count += 1
        root = self.temp / str(self.count)
        root.mkdir()
        return observe(write_computer(root, **facts), disks)

    def support(self, disks=None, **facts):
        return planning.hardware_support(self.computer(disks, **facts))

    def reasons(self, disks=None, **facts):
        support = self.support(disks, **facts)
        self.assertEqual(support["status"], "UNSUPPORTED")
        self.assertFalse(planning.installable(support))
        return [problem["id"] for problem in support["problems"]]


class Support(Computer):
    def test_a_supported_laptop_is_named_and_its_disk_can_be_reviewed(self):
        for pci, name in ((NITRO, "nitro-3060"), (PREDATOR, "predator-3070")):
            with self.subTest(name=name):
                observed = self.computer(pci=pci)
                result = planning.plan(observed, "standard-workstation", "iso", DISK)
                support = result["capabilities"]["supported-computer"]
                self.assertEqual(support["status"], "SUPPORTED")
                self.assertEqual(support["evidence"]["profile"], name)
                self.assertEqual(support["evidence"]["problems"], [])
                self.assertEqual(planning.review_bootstrap(result, observed)["target"], DISK)

    def test_a_missing_device_is_named_and_the_review_refuses(self):
        for absent in ("10de:2520", "10de:228e"):
            with self.subTest(absent=absent):
                observed = self.computer(pci=[item for item in NITRO if item != absent])
                result = planning.plan(observed, "standard-workstation", "iso", DISK)
                support = result["capabilities"]["supported-computer"]
                self.assertEqual(support["status"], "UNSUPPORTED")
                problem, = support["evidence"]["problems"]
                self.assertEqual((problem["id"], problem["profile"]), ("missing_device", "nitro-3060"))
                self.assertEqual([item["id"] for item in problem["devices"]], [absent])
                with self.assertRaisesRegex(ValueError, f"not supported.*{absent}"):
                    planning.review_bootstrap(result, observed)

    def test_the_interactive_target_is_not_given_for_an_unsupported_computer(self):
        # installer's reviewed_target reads this command before it partitions.
        observed = self.computer(pci=VIRTUAL_MACHINE)
        candidate = planning.plan(observed, "standard-workstation", "iso", DISK)
        with (patch.object(planning, "discover", return_value=observed),
              patch("sys.argv", ["installation_plan.py", "--review-bootstrap-target"]),
              patch("sys.stdin", StringIO(json.dumps(candidate))),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors):
            self.assertEqual(planning.main(), 2)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("not supported", errors.getvalue())

    def test_every_other_reason_to_refuse(self):
        self.assertEqual(self.reasons(pci=VIRTUAL_MACHINE), ["unknown_computer"])
        self.assertEqual(self.reasons(pci=()), ["unknown_computer"])
        self.assertEqual(self.reasons(pci=(*NITRO, *PREDATOR)), ["ambiguous_computer"])
        # The hardware probe wants one address for each device it hands over.
        self.assertEqual(self.reasons(pci=(*NITRO, "10de:2520")), ["repeated_device"])
        self.assertEqual(self.reasons(uefi=False), ["no_uefi"])
        self.assertEqual(self.reasons(secure_boot=True), ["secure_boot_on"])
        self.assertEqual(self.reasons(secure_boot=None), ["secure_boot_unknown"])
        self.assertEqual(self.reasons(memory_mib=8 * 1024 - 1), ["memory_small"])
        self.assertEqual(self.support(memory_mib=8 * 1024)["problems"], [])
        self.assertEqual(self.reasons(pci=VIRTUAL_MACHINE, secure_boot=True, memory_mib=2048),
                         ["secure_boot_on", "memory_small", "unknown_computer"])

    def test_a_reading_that_failed_is_a_refusal(self):
        observed = self.computer()
        for change, reason in (({"memory": {"total_bytes": None, "available_bytes": None}}, "memory_unknown"),
                               ({"storage": None}, "disk_unknown"), ({"host_profile": None}, "profiles_unreadable")):
            with self.subTest(reason=reason):
                support = planning.hardware_support({**observed, **change})
                self.assertEqual([problem["id"] for problem in support["problems"]], [reason])
                self.assertFalse(planning.installable(support))

    def test_uefi_width_is_mandatory_even_in_test_mode(self):
        for width in ("32", "64", None, "64bit", " 64", "64\n32"):
            for flag in ("", FLAG):
                with self.subTest(width=width, flag=flag):
                    observed = self.computer(width=width, cmdline=flag)
                    result = planning.plan(observed, "standard-workstation", "iso", DISK)
                    capabilities = result["capabilities"]
                    if width == "64":
                        self.assertEqual(planning.review_bootstrap(result, observed)["target"], DISK)
                        self.assertEqual(capabilities["firmware-preflight"]["status"], "SUPPORTED")
                    else:
                        self.assertEqual(capabilities["supported-computer"]["status"], "UNSUPPORTED")
                        self.assertNotEqual(capabilities["firmware-preflight"]["status"], "SUPPORTED")
                        with self.assertRaisesRegex(ValueError, "UEFI|uefi"):
                            planning.review_bootstrap(result, observed)

    def test_firmware_readiness_describes_installation(self):
        for secure, expected in ((True, "CONFIGURATION_REQUIRED"), (False, "SUPPORTED"), (None, "UNKNOWN")):
            with self.subTest(secure=secure):
                observed = self.computer(secure_boot=secure)
                caps = planning.plan(observed, "standard-workstation", "iso", DISK)["capabilities"]
                self.assertEqual(caps["firmware-preflight"]["status"], expected)
                self.assertEqual(caps["supported-computer"]["status"] == "SUPPORTED", secure is False)
                self.assertEqual(caps["installed-boot-integrity"]["status"], "UNKNOWN")

    def test_only_confirmed_internal_disks_count(self):
        small = disk(size=64 * GB)
        large = disk(OTHER_DISK, 250 * GB)
        boot = disk(STICK, layout=True)
        boot["children"][0]["mountpoints"] = ["/run/archiso/bootmnt"]
        # A laptop's own disk may sit on any of these buses.
        for transport in ("nvme", "sata", "ata", "virtio"):
            with self.subTest(transport=transport):
                observed = self.computer([small, {**large, "tran": transport}])
                self.assertEqual(planning.hardware_support(observed)["problems"], [])
                result = planning.plan(observed, "standard-workstation", "iso", OTHER_DISK)
                self.assertEqual(planning.review_bootstrap(result, observed)["target"], OTHER_DISK)
        for extra in (boot, {**large, "tran": "usb"}, {**large, "tran": None}, {**large, "tran": "mmc"},
                      {**large, "rm": None}, {**large, "ro": None}):
            with self.subTest(extra=extra):
                self.assertEqual(self.reasons([small, extra]), ["disk_small"])
                for flag in ("", FLAG):
                    observed = self.computer([disk(), extra], cmdline=flag)
                    result = planning.plan(observed, "standard-workstation", "iso", extra["path"])
                    with self.assertRaises(ValueError):
                        planning.review_bootstrap(result, observed)

    def test_a_disk_that_cannot_be_erased_now_does_not_meet_the_minimum(self):
        busy, unread = disk(), disk()
        busy["mountpoints"] = ["/mnt/data"]
        unread["mountpoints"] = None
        for flag in ("", FLAG):
            for lone in (busy, unread):
                with self.subTest(flag=flag, mountpoints=lone["mountpoints"]):
                    self.assertEqual(self.reasons([lone], cmdline=flag), ["disk_unknown"])
            with self.subTest(flag=flag, attachment=None):
                observed = self.computer(cmdline=flag)
                observed["storage"][0]["attachment_sequence"] = None
                support = planning.hardware_support(observed)
                self.assertEqual([problem["id"] for problem in support["problems"]], ["disk_unknown"])
                self.assertFalse(planning.installable(support))
        # A large disk in use lends nothing to a free one that is too small.
        self.assertEqual(self.reasons([busy, disk(OTHER_DISK, 64 * GB)]), ["disk_small"])
        self.assertEqual(self.support([busy, disk(OTHER_DISK)])["problems"], [])

    def test_a_repeated_device_is_not_hidden_by_a_missing_one(self):
        gpu, audio = "10de:2520", "10de:228e"
        for repeated, missing in ((gpu, audio), (audio, gpu)):
            for flag in ("", FLAG):
                with self.subTest(repeated=repeated, flag=flag):
                    observed = self.computer(pci=(*NITRO[:2], repeated, repeated), cmdline=flag)
                    support = planning.hardware_support(observed)
                    found = {problem["id"]: [item["id"] for item in problem["devices"]]
                             for problem in support["problems"]}
                    self.assertEqual(found, {"repeated_device": [repeated], "missing_device": [missing]})
                    self.assertFalse(planning.installable(support))
                    with self.assertRaisesRegex(ValueError, "not supported.*repeated device"):
                        planning.review_bootstrap(planning.plan(observed, "standard-workstation", "iso", DISK), observed)
        # The repeat may sit in the laptop that matches less.
        observed = self.computer(pci=(NITRO[0], gpu, "10de:228b", "10de:228b"), cmdline=FLAG)
        support = planning.hardware_support(observed)
        self.assertIn(("repeated_device", "predator-3070"),
                      [(problem["id"], problem.get("profile")) for problem in support["problems"]])
        self.assertFalse(planning.installable(support))

    def test_a_complete_laptop_is_judged_on_its_own_devices(self):
        # The rule picks the one laptop whose devices are all there, as the
        # first start does. A device of another laptop, even twice, does
        # not make it another computer; its own device twice does.
        for flag in ("", FLAG):
            with self.subTest(flag=flag):
                observed = self.computer(pci=(*NITRO, "10de:249d", "10de:249d"), cmdline=flag)
                support = planning.hardware_support(observed)
                self.assertEqual((support["status"], support["profile"], support["problems"]),
                                 ("SUPPORTED", "nitro-3060", []))
                result = planning.plan(observed, "standard-workstation", "iso", DISK)
                self.assertEqual(planning.review_bootstrap(result, observed)["status"], "preview-accepted")
                observed = self.computer(pci=(*NITRO, "10de:2520"), cmdline=flag)
                self.assertEqual([problem["id"] for problem in planning.hardware_support(observed)["problems"]],
                                 ["repeated_device"])

    def test_room_for_the_system_is_never_waived(self):
        # The EFI partition, then at least the 3 GiB that make the 4 GiB disk
        # on which the bootstrap's storage pipeline test builds this layout.
        self.assertEqual(planning.MIN_SYSTEM_BYTES, 3 * planning.GIB)
        floor = planning.GIB + planning.MIN_SYSTEM_BYTES
        for size, fits in ((planning.GIB + 512, False), (floor - 512, False), (floor, True)):
            for others in ((), (disk(OTHER_DISK),)):
                with self.subTest(size=size, others=len(others)):
                    observed = self.computer([disk(size=size, layout=True), *others], cmdline=FLAG, pci=VIRTUAL_MACHINE)
                    result = planning.plan(observed, "standard-workstation", "iso", DISK)
                    storage = result["capabilities"]["storage"]
                    support = planning.hardware_support(observed)
                    if fits:
                        self.assertNotIn("insufficient_capacity", storage["findings"])
                        self.assertEqual(planning.review_target(result, observed, erase_confirmed=True)["target"], DISK)
                        continue
                    self.assertIn("insufficient_capacity", storage["findings"])
                    self.assertEqual(storage["status"], "UNSUPPORTED")
                    for erase_confirmed in (False, True):
                        with self.assertRaises(ValueError):
                            planning.review_target(result, observed, erase_confirmed=erase_confirmed)
                    reasons = [problem["id"] for problem in support["problems"]]
                    self.assertEqual("disk_no_room" in reasons, not others)
                    self.assertEqual(planning.installable(support), bool(others))

    def test_the_clean_install_rules_are_not_applied_to_a_conversion(self):
        # A running workstation: its own disk is mounted and Secure Boot is on.
        system = disk()
        system["mountpoints"] = ["/"]

        def verdicts(source, **facts):
            observed = self.computer([system], secure_boot=True, **facts)
            result = planning.plan(observed, "standard-workstation", source)
            support = result["capabilities"]["supported-computer"]
            return (support["status"], [problem["id"] for problem in support["evidence"]["problems"]],
                    result["capabilities"]["firmware-preflight"]["status"], result, observed)

        self.assertEqual(verdicts("iso")[:3], ("UNSUPPORTED", ["secure_boot_on", "disk_unknown"], "CONFIGURATION_REQUIRED"))
        status, problems, firmware, result, observed = verdicts("existing-arch")
        self.assertEqual((status, problems, firmware), ("SUPPORTED", [], "SUPPORTED"))
        self.assertEqual(result["capabilities"]["supported-computer"]["evidence"]["profile"], "nitro-3060")
        self.assertEqual(result["capabilities"]["storage"]["status"], "UNKNOWN")
        # A conversion is a preview: nothing executes from it.
        with self.assertRaisesRegex(ValueError, "clean ISO path"):
            planning.review_bootstrap(result, observed)
        # The computer itself is judged on both paths.
        self.assertEqual(verdicts("existing-arch", pci=VIRTUAL_MACHINE)[:2], ("UNSUPPORTED", ["unknown_computer"]))
        self.assertEqual(verdicts("existing-arch", memory_mib=4096)[:2], ("UNSUPPORTED", ["memory_small"]))
        # Its firmware keeps the reading of an installed system.
        for secure, expected in ((True, "SUPPORTED"), (False, "CONFIGURATION_REQUIRED"), (None, "UNKNOWN")):
            observed = self.computer([system], secure_boot=secure)
            capabilities = planning.plan(observed, "standard-workstation", "existing-arch")["capabilities"]
            self.assertEqual(capabilities["firmware-preflight"]["status"], expected)
            self.assertEqual(capabilities["supported-computer"]["status"], "SUPPORTED")

    def test_erase_confirmation_only_allows_the_existing_layout(self):
        target = disk(layout=True)
        target["children"][0]["fstype"] = "crypto_LUKS"
        for change in ({}, {"rm": True}, {"ro": True}, {"size": GB}, {"size": 64 * GB},
                       {"mountpoints": ["/busy"]}, {"mountpoints": None}, {"tran": "usb"}):
            with self.subTest(change=change):
                observed = self.computer([{**target, **change}, disk(OTHER_DISK)])
                preview = planning.plan(observed, "standard-workstation", "iso", DISK)
                with self.assertRaises(ValueError):
                    planning.review_bootstrap(preview, observed)
                if change:
                    with self.assertRaises(ValueError):
                        planning.review_target(preview, observed, erase_confirmed=True)
                else:
                    reviewed = planning.review_target(preview, observed, erase_confirmed=True)
                    self.assertEqual(reviewed["target"], DISK)
                    self.assertFalse(reviewed["execution_authorized"])

    def test_the_disk_minimum(self):
        self.assertEqual(planning.MIN_DISK_BYTES, 120 * GB)
        small, exact = disk(size=120 * GB - 512), disk(OTHER_DISK, 120 * GB)
        stick = disk(STICK, 256 * GB, removable=True)
        self.assertEqual(self.reasons([small, stick]), ["disk_small"])
        observed = self.computer([small, exact])
        self.assertEqual(planning.hardware_support(observed)["problems"], [])
        result = planning.plan(observed, "standard-workstation", "iso", DISK)
        self.assertIn("below_minimum_capacity", result["capabilities"]["storage"]["findings"])
        self.assertEqual(result["capabilities"]["storage"]["status"], "UNSUPPORTED")
        with self.assertRaisesRegex(ValueError, "below_minimum_capacity"):
            planning.review_bootstrap(result, observed)
        result = planning.plan(observed, "standard-workstation", "iso", OTHER_DISK)
        self.assertEqual(planning.review_bootstrap(result, observed)["target"], OTHER_DISK)


class StorageReadings(Computer):
    """A listing that says a thing twice is not evidence about a disk."""

    def test_a_device_listed_twice_is_no_reading(self):
        whole, other = disk(layout=True), disk(OTHER_DISK, layout=True)
        part = whole["children"][0]
        mapping = {"type": "crypt", "path": "/dev/mapper/fixture", "mountpoints": [None]}
        cache = {"type": "disk", "path": "/dev/bcache0", "mountpoints": [None]}
        cases = {
            "partition": [{**whole, "children": [part, part]}],
            "partition, changed": [{**whole, "children": [part, {**part, "size": 1}]}],
            "partition of two disks": [whole, {**other, "children": [part]}],
            "whole disk": [whole, whole],
            "disk and partition": [{**whole, "children": [{**part, "path": DISK}]}],
            "mapping twice on one partition": [{**whole, "children": [{**part, "children": [mapping, mapping]}]}],
            "mapping at the top and below": [mapping, {**whole, "children": [{**part, "children": [mapping]}]}],
            "cache twice on one disk": [{**whole, "children": [part, cache, cache]}],
            "cache at the top and below": [{**whole, "children": [cache]}, cache],
            "mapping read two ways": [{**whole, "children": [{**part, "children": [mapping]}]},
                                      {**other, "children": [{**other["children"][0], "children": [
                                          {**mapping, "mountpoints": ["/"]}]}]}],
        }
        for name, nodes in cases.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Duplicate device path"):
                planning.disk_facts({"blockdevices": nodes}, sequence_for=lambda _path: 7)
        self.assertEqual(len(planning.disk_facts({"blockdevices": [whole, other]}, sequence_for=lambda _path: 7)), 2)

    def test_a_cache_over_two_disks_leaves_a_third_readable(self):
        # lsblk calls bcache a disk, and prints it below both disks it uses.
        cache = {"type": "disk", "path": "/dev/bcache0", "size": 1, "mountpoints": [None]}
        free = "/dev/nvme2n1"
        listed = planning.disk_facts({"blockdevices": [
            {**disk(), "children": [cache]}, {**disk(OTHER_DISK), "children": [cache]}, disk(free)]},
            sequence_for=lambda _path: 7)
        self.assertEqual({item["path"]: item["in_use"] for item in listed},
                         {DISK: True, OTHER_DISK: True, free: False})
        with self.assertRaisesRegex(ValueError, "Duplicate device path"):
            planning.disk_facts({"blockdevices": [{**disk(), "children": [cache]}, {
                **disk(OTHER_DISK), "children": [{**cache, "size": 2}]}]}, sequence_for=lambda _path: 7)

    def test_a_repeated_key_is_no_reading(self):
        plain = json.dumps({"blockdevices": [disk()]})
        with patch.object(planning.shutil, "which", return_value="/usr/bin/lsblk"), \
                patch.object(planning.subprocess, "run") as command:
            command.return_value.stdout = plain
            self.assertEqual([item["path"] for item in planning.observe_storage()], [DISK])
            for key, true, other in (("mountpoints", "[null]", '["/mnt"]'), ("ro", "false", "true"),
                                     ("path", f'"{DISK}"', f'"{OTHER_DISK}"')):
                for first, second in ((true, other), (other, true)):
                    with self.subTest(key=key, first=first):
                        twice = plain.replace(f'"{key}": {true}', f'"{key}": {first}, "{key}": {second}')
                        self.assertNotEqual(twice, plain)
                        command.return_value.stdout = twice
                        self.assertIsNone(planning.observe_storage())
            for layout, size in (('{"version": 1, "efi_partition_bytes": 5}', 5),
                                 ('{"version": 1, "efi_partition_bytes": 9, "efi_partition_bytes": 5}', None)):
                command.return_value.stdout = layout
                self.assertEqual(planning.observe_efi_partition_size(), size)


class TestFlag(Computer):
    def test_the_flag_lets_the_review_go_on_and_stays_visible_in_the_plan(self):
        observed = self.computer([disk(size=40 * GB)], pci=VIRTUAL_MACHINE, cmdline=f"quiet {FLAG}",
                                 secure_boot=None, memory_mib=4096)
        result = planning.plan(observed, "standard-workstation", "iso", DISK)
        support = result["capabilities"]["supported-computer"]
        self.assertEqual(support["status"], "EXPERIMENTAL")
        self.assertTrue(support["evidence"]["test_override"])
        self.assertIn("unknown_computer", [problem["id"] for problem in support["evidence"]["problems"]])
        self.assertEqual(planning.review_bootstrap(result, observed)["target"], DISK)
        # The same plan does not outlive the flag.
        with self.assertRaisesRegex(ValueError, "stale"):
            planning.review_bootstrap(result, {**observed, "unsupported_test": False})

    def reviewed(self, observed, mode):
        """The terminal route's entry point, as bootstrap/installer calls it."""
        candidate = planning.plan(observed, "standard-workstation", "iso", DISK)
        with (patch.object(planning, "discover", return_value=observed),
              patch("sys.argv", ["installation_plan.py", mode]),
              patch("sys.stdin", StringIO(json.dumps(candidate))),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors):
            self.assertEqual(planning.main(), 0)
        return output.getvalue(), errors.getvalue()

    def test_the_terminal_route_says_when_the_flag_waived_the_checks(self):
        flagged = self.computer([disk(size=40 * GB)], pci=VIRTUAL_MACHINE, cmdline=FLAG, secure_boot=None,
                                memory_mib=4096)
        for name, observed, waived in (
                ("flagged", flagged, ["secure boot unknown", "memory small", "disk small", "unknown computer"]),
                ("flagged laptop", self.computer(cmdline=FLAG), []),
                ("ordinary", self.computer(), None)):
            with self.subTest(name=name):
                output, errors = self.reviewed(observed, "--review-bootstrap-target")
                # The line the installer reads stays alone on stdout.
                self.assertEqual(output, f"{DISK}:7\n")
                report = json.loads(self.reviewed(observed, "--review-bootstrap")[0])
                self.assertEqual(report["test_override"], waived is not None)
                if waived is None:
                    self.assertEqual(errors, "")
                    self.assertNotIn("waived", report)
                    continue
                self.assertEqual(report["waived"], waived)
                warning, = errors.splitlines()
                self.assertIn("TEST MODE", warning)
                self.assertIn(FLAG, warning)
                for reason in waived:
                    self.assertIn(reason, warning)

    def test_the_review_names_the_waiver_of_the_disk_it_reviews(self):
        # The computer is judged on its largest disk. The disk to erase may
        # be below the minimum beside it, and only the flag lets it through.
        small, large = disk(size=40 * GB), disk(OTHER_DISK)
        for name, disks in (("alone", [small]), ("beside a larger disk", [small, large])):
            with self.subTest(name=name):
                observed = self.computer(disks, cmdline=FLAG)
                self.assertEqual(json.loads(self.reviewed(observed, "--review-bootstrap")[0])["waived"], ["disk small"])
                output, errors = self.reviewed(observed, "--review-bootstrap-target")
                self.assertEqual(output, f"{DISK}:7\n")
                self.assertIn("Waived: disk small.", errors)
                self.assertNotIn("nothing", errors)
        observed = self.computer([small, large], cmdline=FLAG)
        result = planning.plan(observed, "standard-workstation", "iso", OTHER_DISK)
        self.assertEqual(planning.review_bootstrap(result, observed)["waived"], [])

    def test_only_the_exact_flag_counts(self):
        for cmdline in ("custosphera.unsupported", "custosphera.unsupported=", "custosphera.unsupported=1",
                        "custosphera.unsupported=tests", "xcustosphera.unsupported=test",
                        f"{FLAG} custosphera.unsupported=no", f"{FLAG} {FLAG}", "quiet",
                        f'quiet message="testing {FLAG} inside"', f"'quoted {FLAG} value'",
                        f'"{FLAG}"', f'quiet "unterminated {FLAG}', f'{FLAG} unmatched="',
                        f'custosphera.unsupported="no" {FLAG}', f"-- {FLAG}", f"quiet\\ {FLAG}", f"quiet\u00a0{FLAG}"):
            with self.subTest(cmdline=cmdline):
                self.assertEqual(self.reasons(pci=VIRTUAL_MACHINE, cmdline=cmdline), ["unknown_computer"])

    def test_override_exceptions_are_limited_to_known_compatibility_problems(self):
        for pci in ((*NITRO, *PREDATOR), (*NITRO, "10de:2520")):
            with self.subTest(pci=pci):
                self.assertFalse(planning.installable(self.support(cmdline=FLAG, pci=pci)))
        self.assertFalse(planning.installable(self.support([disk(size=planning.GIB)], cmdline=FLAG)))
        allowed = self.support(cmdline=f'quiet name="some text" {FLAG}', pci=VIRTUAL_MACHINE)
        self.assertEqual(allowed["status"], "EXPERIMENTAL")

    def test_test_mode_never_waives_missing_evidence(self):
        observed = self.computer(cmdline=FLAG)
        for change in ({"host_profile": None}, {"memory": {"total_bytes": None}}, {"storage": None},
                       {"storage": []}, {"efi_partition_bytes": None}, {"architecture": "other"},
                       {"cpu": {"virtualization_flag": False}}):
            with self.subTest(change=change):
                fresh = {**observed, **change}
                self.assertFalse(planning.installable(planning.hardware_support(fresh)))
                target = DISK if fresh["storage"] else None
                with self.assertRaises(ValueError):
                    planning.review_bootstrap(planning.plan(fresh, "standard-workstation", "iso", target), fresh)

    def test_the_flag_never_replaces_a_uefi_boot(self):
        observed = self.computer(uefi=False, cmdline=FLAG)
        result = planning.plan(observed, "standard-workstation", "iso", DISK)
        with self.assertRaisesRegex(ValueError, "UEFI"):
            planning.review_bootstrap(result, observed)


class Checkout(Computer):
    def test_a_checkout_without_a_yaml_parser_supports_no_computer(self):
        # The terminal route reads hardware.yml itself and needs PyYAML for it.
        root = self.temp / "nitro"
        root.mkdir()
        write_computer(root)
        script = ("import json, pathlib, sys\n"
                  "sys.modules['yaml'] = None\n"
                  "sys.path.insert(0, sys.argv[1])\n"
                  "import installation_plan as planning\n"
                  "root = pathlib.Path(sys.argv[2])\n"
                  "facts = planning.disk_facts({'blockdevices': [json.loads(sys.argv[3])]}, sequence_for=lambda path: 7)\n"
                  "observed = planning.discover(root, root, storage_probe=lambda: facts,\n"
                  "                             efi_size_probe=lambda: planning.GIB)\n"
                  "result = planning.plan(observed, 'standard-workstation', 'iso', sys.argv[4])\n"
                  "try:\n"
                  "    planning.review_bootstrap(result, observed)\n"
                  "    refusal = None\n"
                  "except ValueError as error:\n"
                  "    refusal = str(error)\n"
                  "print(json.dumps([observed['host_profile'], result['capabilities']['supported-computer'], refusal]))\n")
        result = subprocess.run([sys.executable, "-B", "-c", script, BOOTSTRAP / "tools", root, json.dumps(disk()), DISK],
                                check=True, capture_output=True, text=True)
        known, support, refusal = json.loads(result.stdout)
        self.assertIsNone(known)
        self.assertEqual(support["status"], "UNSUPPORTED")
        self.assertEqual([problem["id"] for problem in support["evidence"]["problems"]], ["profiles_unreadable"])
        self.assertIn("not supported: profiles unreadable", refusal)


class Medium(Computer):
    """What iso/live-installer puts on the stick."""

    def test_the_medium_carries_the_probe_s_own_rule_and_profiles(self):
        platform = self.temp / "share/platform"
        subprocess.run([sys.executable, "-I", MEDIUM / "platform-files.py", BOOTSTRAP.parent, platform], check=True)
        tools = self.temp / "share/tools"
        tools.mkdir()
        shutil.copy(BOOTSTRAP / "tools/installation_plan.py", tools)
        rule = BOOTSTRAP.parent / "roles/hardware_probe/files/host_profiles.py"
        self.assertEqual((platform / "host_profiles.py").read_bytes(), rule.read_bytes())
        root = self.temp / "nitro"
        root.mkdir()
        write_computer(root)
        # As on the live system: no checkout around it and no YAML parser.
        script = ("import json, pathlib, sys\n"
                  "sys.modules['yaml'] = None\n"
                  "sys.path.insert(0, sys.argv[1])\n"
                  "import installation_plan as planning\n"
                  "root = pathlib.Path(sys.argv[2])\n"
                  "observed = planning.discover(root, root, storage_probe=lambda: [], efi_size_probe=lambda: 1)\n"
                  "print(json.dumps(observed['host_profile']))\n")
        result = subprocess.run([sys.executable, "-B", "-c", script, tools, root], check=True,
                                capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout)["matches"], ["nitro-3060"])
        (platform / "hardware.json").unlink()
        result = subprocess.run([sys.executable, "-B", "-c", script, tools, root], check=True,
                                capture_output=True, text=True)
        self.assertIsNone(json.loads(result.stdout))

    @staticmethod
    def git(source: Path, *arguments) -> None:
        subprocess.run(["git", "-C", source, "-c", "user.name=fixture", "-c", "user.email=fixture@invalid",
                        "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", *arguments],
                       check=True, capture_output=True)

    def policy_source(self, tag: str = "") -> Path:
        """A disposable repository whose one commit holds the reviewed rule and
        profiles, beside the installer files the image embeds. An export made
        with `git archive` has no history, so the test brings its own."""
        source = self.temp / tag / "source"
        for path in (RULE, PROFILES):
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(BOOTSTRAP.parent / path, source / path)
        self.git(source, "init", "-q")
        self.git(source, "add", RULE, PROFILES)
        self.git(source, "commit", "-q", "-m", "policy")
        shutil.copytree(BOOTSTRAP / "tools", source / "bootstrap/tools",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("bootstrap", "installer"):
            shutil.copyfile(BOOTSTRAP / name, source / "bootstrap" / name)
        # A Git export omits the artwork: the copy has its own.
        (source / "bootstrap/tools/assets").mkdir(exist_ok=True)
        (source / "bootstrap/tools/assets/custosphera.svg").touch()
        return source

    def image_inputs(self, repo: Path, tag: str = ""):
        """The build's directories with the bundle of `repo`'s HEAD, as `build`
        leaves them before the image writer runs."""
        new, lab, firmware = (self.temp / tag / name for name in ("new", "lab", "firmware"))
        for folder in (new, lab / "packages", firmware, self.temp / "bin"):
            folder.mkdir(parents=True, exist_ok=True)
        for index in range(132):
            for suffix in ("", ".sig"):
                (lab / f"packages/p{index}.pkg.tar.zst{suffix}").write_text("fixture")
        for name in ("live-install.sh", "live-install.service"):
            (new / name).write_text("fixture")
        self.git(repo, "bundle", "create", new / "custosphera.bundle", "HEAD")
        keyring = self.temp / "bin/pacman-key"
        keyring.write_text("#!/bin/sh\n")
        keyring.chmod(0o755)
        base = self.temp / tag / "base.pseudo"
        base.write_bytes(b"".join(b"%s D 1 755 0 0\n" % name for name in (
            b"/", b"etc", b"etc/systemd", b"etc/systemd/system", b"usr", b"usr/share", b"usr/lib"))
            + b"# START OF DATA - DO NOT MODIFY\n#\n")
        command = [sys.executable, "-I", MEDIUM / "embed-payload.py", base, new, lab, repo, firmware]
        return new, firmware, command, {**os.environ, "PATH": f"{self.temp / 'bin'}:{os.environ['PATH']}"}

    def test_the_image_is_not_built_without_the_platform_files(self):
        # The refusal comes before any package is opened, on every Python.
        new, _firmware, command, environment = self.image_inputs(self.policy_source())
        for present in ((), ("host_profiles.py",), ("hardware.json",)):
            with self.subTest(present=present):
                shutil.rmtree(new / "platform", ignore_errors=True)
                (new / "platform").mkdir()
                for name in present:
                    (new / "platform" / name).write_text("fixture")
                refused = subprocess.run(command, env=environment, capture_output=True, text=True, check=False)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("run platform-files.py first", refused.stderr)
                self.assertFalse((new / "embedded.pseudo").exists())

    @staticmethod
    def firmware_packages(firmware: Path, *, compressed: bool) -> None:
        for name in ("intel", "realtek", "mediatek", "atheros", "broadcom", "amdgpu", "whence"):
            package = firmware / f"linux-firmware-{name}-1-1-any.pkg.tar.zst"
            if compressed:
                tarfile.open(package, "w:zst").close()
            else:
                package.touch()
            package.with_name(package.name + ".sig").write_text("fixture")

    @staticmethod
    def write_image(command, environment) -> None:
        """Run the image writer here. Python before 3.14 cannot unpack zstd:
        it gets empty firmware archives, and the real pseudo-file layout."""
        with (patch.object(sys, "argv", list(map(str, command[2:]))),
              patch.dict(os.environ, PATH=environment["PATH"]),
              patch.object(tarfile, "open") as archive, redirect_stdout(StringIO())):
            archive.return_value.__enter__.return_value.getmembers.return_value = []
            runpy.run_path(sys.argv[0])

    def export(self, source: Path, new: Path) -> None:
        subprocess.run([sys.executable, "-I", MEDIUM / "platform-files.py", source, new / "platform",
                        new / "custosphera.bundle"], check=True)

    def test_the_image_refuses_a_policy_changed_after_the_export(self) -> None:
        # Between the export and the image writer, the staged files are only
        # names in the build's directory. What the image carries is checked
        # again against the bundle it carries, and read without links.
        def other_profiles(new: Path, _source: Path) -> None:
            path = new / "platform/hardware.json"
            data = json.loads(path.read_text())
            data["host_profiles"]["nitro-3060"]["vfio_ids"] = ["10de:2520", "10de:8888"]
            path.write_text(json.dumps(data, indent=2) + "\n")

        def linked_directory(new: Path, _source: Path) -> None:
            (new / "platform").rename(new / "elsewhere")
            (new / "platform").symlink_to(new / "elsewhere")

        def linked_file(new: Path, _source: Path) -> None:
            path = new / "platform/hardware.json"
            path.rename(new / "elsewhere.json")
            path.symlink_to(new / "elsewhere.json")

        def second_name(new: Path, _source: Path) -> None:
            os.link(new / "platform/host_profiles.py", new / "second-name.py")

        def another_bundle(new: Path, source: Path) -> None:
            path = source / PROFILES
            path.write_bytes(path.read_bytes().replace(b"10de:228e", b"10de:8888"))
            self.git(source, "commit", "-q", "-a", "-m", "other policy")
            (new / "custosphera.bundle").unlink()
            self.git(source, "bundle", "create", new / "custosphera.bundle", "HEAD")

        def another_checkout(new: Path, source: Path) -> None:
            # The checkout and the staged files agree with each other, not
            # with the revision the stick will clone.
            path = source / PROFILES
            path.write_bytes(path.read_bytes().replace(b"10de:228e", b"10de:8888"))
            shutil.rmtree(new / "platform")
            subprocess.run([sys.executable, "-I", MEDIUM / "platform-files.py", source, new / "platform"],
                           check=True)

        def unchanged(_new: Path, _source: Path) -> None:
            pass

        for change in (unchanged, other_profiles, linked_directory, linked_file, second_name, another_bundle,
                       another_checkout):
            with self.subTest(change=change.__name__):
                source = self.policy_source(change.__name__)
                new, firmware, command, environment = self.image_inputs(source, change.__name__)
                self.firmware_packages(firmware, compressed=False)
                self.export(source, new)
                change(new, source)
                if change is unchanged:
                    # The same inputs, untouched, make an image.
                    self.write_image(command, environment)
                    self.assertTrue((new / "embedded.pseudo").exists())
                    continue
                with self.assertRaises((OSError, ValueError)):
                    self.write_image(command, environment)
                self.assertFalse((new / "embedded.pseudo").exists())

    def test_a_bundle_that_cannot_be_cloned_is_refused_twice(self) -> None:
        # The new system clones the bundle after the disk is erased. The
        # builder has every object at hand, so its own repository would hide
        # what the medium lacks.
        source = self.policy_source()
        (source / "later").write_text("one more revision, same policy")
        self.git(source, "add", "later")
        self.git(source, "commit", "-q", "-m", "later")
        new, firmware, command, environment = self.image_inputs(source)
        self.firmware_packages(firmware, compressed=False)
        bundle = new / "custosphera.bundle"
        self.git(source, "bundle", "create", bundle, "HEAD", "refs/heads/main")
        self.export(source, new)
        whole = bundle.read_bytes()
        header = whole.index(b"\n\n") + 2
        self.git(source, "bundle", "create", new / "partial", "HEAD", "refs/heads/main", "^HEAD~1")
        partial = (new / "partial").read_bytes()
        declared = [line for line in partial.split(b"\n\n", 1)[0].splitlines(keepends=True) if line.startswith(b"-")]
        self.assertEqual(len(declared), 1)
        # Every object but one file, which is neither of the two it reads.
        def listed(*arguments: str, **options) -> bytes:
            return subprocess.run(["git", "-C", source, *arguments], check=True, capture_output=True, **options).stdout

        absent = listed("rev-parse", "HEAD:later").strip()
        objects = [line.split()[0] for line in listed("rev-list", "--objects", "HEAD").splitlines()]
        self.assertIn(absent, objects)
        incomplete = whole[:header] + listed("pack-objects", "-q", "--stdout",
                                             input=b"".join(item + b"\n" for item in objects if item != absent))
        damaged = bytearray(whole)
        damaged[-30] ^= 1
        broken = {"header only": whole[:header], "cut short": whole[:-100], "damaged": bytes(damaged),
                  "lacks one file": incomplete,
                  "needs an absent revision": partial,
                  "needs one it does not name": partial.replace(declared[0], b"", 1)}
        for name, content in broken.items():
            with self.subTest(name=name):
                bundle.write_bytes(content)
                exported = subprocess.run([sys.executable, "-I", MEDIUM / "platform-files.py", source,
                                           self.temp / "again", bundle], capture_output=True, text=True, check=False)
                self.assertNotEqual(exported.returncode, 0)
                self.assertIn("cannot be cloned", exported.stderr)
                self.assertFalse((self.temp / "again").exists())
                with self.assertRaisesRegex(ValueError, "cannot be cloned"):
                    self.write_image(command, environment)
                self.assertFalse((new / "embedded.pseudo").exists())
        bundle.write_bytes(whole)
        self.write_image(command, environment)
        self.assertTrue((new / "embedded.pseudo").exists())

    def test_the_image_embeds_the_exported_policy(self) -> None:
        source = self.policy_source()
        new, firmware, command, environment = self.image_inputs(source)
        self.firmware_packages(firmware, compressed=False)
        self.export(source, new)
        exported = {name: (new / "platform" / name).read_bytes() for name in ("host_profiles.py", "hardware.json")}
        exported["custosphera.bundle"] = (new / "custosphera.bundle").read_bytes()
        self.write_image(command, environment)

        header, data = (new / "embedded.pseudo").read_bytes().split(b"# START OF DATA - DO NOT MODIFY\n#\n", 1)
        records = [line.split() for line in header.decode().splitlines()]
        for name, contents in exported.items():
            path = f"usr/share/custosphera-live-preview/{'' if name.endswith('.bundle') else 'platform/'}{name}"
            matches = [row for row in records if row[0] == path]
            self.assertEqual(len(matches), 1, path)
            record = matches[0]
            self.assertEqual(record[1], "R")
            size, offset = map(int, record[6:8])
            self.assertEqual(data[offset:offset + size], contents, path)

    @unittest.skipIf(sys.version_info < (3, 14), "reading .pkg.tar.zst needs Python 3.14, as the image build does")
    def test_the_image_carries_the_platform_files(self):
        source = self.policy_source()
        new, firmware, command, environment = self.image_inputs(source)
        self.firmware_packages(firmware, compressed=True)
        self.export(source, new)
        subprocess.run(command, env=environment, check=True, capture_output=True)
        names = [line.split()[0] for line in (new / "embedded.pseudo").read_bytes().split(b"# START OF DATA")[0]
                 .decode().splitlines()]
        for name in ("host_profiles.py", "hardware.json"):
            self.assertIn(f"usr/share/custosphera-live-preview/platform/{name}", names)

    def entry(self, *arguments):
        entry = self.temp / "01-live.conf"
        shutil.copy(BOOTSTRAP / "iso/profile/efiboot/loader/entries/01-live.conf", entry)
        subprocess.run(["bash", MEDIUM / "boot-entry.sh", entry, *arguments], check=True)
        fields = dict(line.split(None, 1) for line in entry.read_text().splitlines())
        return fields["title"], fields["options"].split()

    def test_only_the_test_medium_starts_with_the_flag(self):
        title, options = self.entry()
        self.assertTrue(title.startswith("Custosphera"))
        self.assertFalse([option for option in options if option.startswith("custosphera.")])
        self.assertIn("quiet", options)
        test_title, test_options = self.entry("--unsupported-test")
        self.assertEqual(test_options, [*options, FLAG])
        self.assertIn("PROVA", test_title)
        refused = subprocess.run(["bash", MEDIUM / "boot-entry.sh", self.temp / "01-live.conf", "--other"],
                                 capture_output=True, check=False)
        self.assertNotEqual(refused.returncode, 0)

    def test_an_entry_that_is_flagged_or_ambiguous_is_refused(self):
        # Only the requested mode may decide the flag: an entry that already
        # carries it, or whose title or options would be missed, is no input.
        clean = (BOOTSTRAP / "iso/profile/efiboot/loader/entries/01-live.conf").read_text()
        title = next(line for line in clean.splitlines() if line.startswith("title"))
        options = next(line for line in clean.splitlines() if line.startswith("options"))
        cases = {
            "flagged": clean.replace(options, f"{options} {FLAG}"),
            "flagged elsewhere": f"{clean}# {FLAG}\n",
            "two options": f"{clean}{options}\n",
            "two titles": f"{title}\n{clean}",
            "no options": clean.replace(f"{options}\n", ""),
            "tab title": clean.replace("title    ", "title\t"),
            "indented options": clean.replace(options, f"  {options}"),
        }
        entry = self.temp / "01-live.conf"
        for name, content in cases.items():
            for arguments in ((), ("--unsupported-test",)):
                with self.subTest(name=name, arguments=arguments):
                    entry.write_text(content)
                    refused = subprocess.run(["bash", MEDIUM / "boot-entry.sh", entry, *arguments],
                                             capture_output=True, text=True, check=False)
                    self.assertEqual(refused.returncode, 1, refused.stderr)
                    self.assertEqual(entry.read_text(), content)

    def test_the_build_hands_its_mode_to_the_boot_entry(self):
        # Every tool the build runs is a stand-in here except boot-entry.sh:
        # the entry it writes into the medium is the one read back.
        source = self.temp / "source"
        shutil.copytree(MEDIUM, source)
        for name in ("platform-files.py", "embed-payload.py", "esp-file.py"):
            (source / name).write_text("")
        tools = self.temp / "tools"
        tools.mkdir()
        loader = BOOTSTRAP / "iso/profile/efiboot/loader"
        stand_ins = {
            "git": f'case "$*" in *--show-toplevel) echo {source};; *symbolic-ref*) echo main;;'
                   ' *"bundle create"*) : > "$5";; *) exit 1;; esac',
            "mksquashfs": ": > \"$2\"",
            "xorriso": f'case "$*" in *-report_system_area*) echo "GPT start and size :   2   0   1";;'
                       f' *-extract*) cp -r {loader} "$7";;'
                       ' *-outdev*) : > "$4";; *) exit 1;; esac',
        }
        for name, body in stand_ins.items():
            tool = tools / name
            tool.write_text(f"#!/bin/bash\nset -eu\n{body}\n")
            tool.chmod(0o755)
        (self.temp / "lab/packages").mkdir(parents=True)
        for name in ("base.pseudo", "base.iso"):
            (self.temp / name).write_bytes(bytes(512))
        environment = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"}
        for arguments, flagged in (((), False), (("--unsupported-test",), True)):
            with self.subTest(flagged=flagged):
                out = self.temp / f"out-{flagged}"
                built = subprocess.run(
                    ["bash", source / "build", self.temp / "base.pseudo", self.temp / "base.iso",
                     self.temp / "lab/packages", out, self.temp, *arguments],
                    env=environment, cwd=self.temp, capture_output=True, text=True, check=False)
                self.assertEqual(built.returncode, 0, built.stderr)
                fields = dict(line.split(None, 1) for line in
                              (out / "loader/entries/01-live.conf").read_text().splitlines())
                self.assertEqual(FLAG in fields["options"].split(), flagged)
                self.assertEqual(Path(built.stdout.strip()).name.endswith("-unsupported-test-unsigned.iso"),
                                 flagged)


if __name__ == "__main__":
    unittest.main()
