# SPDX-License-Identifier: GPL-3.0-or-later
"""Test planning on disposable firmware and storage observations."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.installation_plan import (
    GIB, GLOBAL_VARIABLE, discover, disk_facts, main, observe_efi_partition_size, observe_storage, plan,
    preview_bootstrap_partitions, review_bootstrap, validate_plan,
)


class TestInstallationPlan(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        variables = self.root / "firmware/efi/efivars"
        variables.mkdir(parents=True)
        (variables.parent / "fw_platform_size").write_text("64\n")
        for name, value in (("SecureBoot", False), ("SetupMode", False)):
            (variables / f"{name}-{GLOBAL_VARIABLE}").write_bytes(b"\x00" * 4 + bytes([value]))
        # A supported laptop, so that each test below meets only its own refusal.
        for address, device in (("0000:01:00.0", "2520"), ("0000:01:00.1", "228e")):
            (self.root / "bus/pci/devices" / address).mkdir(parents=True)
            (self.root / "bus/pci/devices" / address / "vendor").write_text("0x10de\n")
            (self.root / "bus/pci/devices" / address / "device").write_text(f"0x{device}\n")
        (self.root / "meminfo").write_text(f"MemTotal: {16 * 1024 * 1024} kB\n")
        (self.root / "cpuinfo").write_text("flags : vmx lm\n")
        self.storage = disk_facts({"blockdevices": [
            {"type": "disk", "tran": "virtio", "path": "/dev/vda", "size": 200_000_000_000, "ro": False, "rm": False,
             "mountpoints": [None], "pttype": "gpt", "children": [
                 {"type": "part", "path": "/dev/vda2", "start": 4096,
                  "fstype": "BitLocker", "mountpoints": ["/private"]},
                 {"type": "part", "path": "/dev/vda1", "start": 2048, "size": 1_048_576,
                  "fstype": "vfat", "parttype": "c12a7328-f81f-11d2-ba4b-00a0c93ec93b",
                  "mountpoints": [None]},
             ]},
            {"type": "disk", "tran": "virtio", "path": "/dev/vdb", "size": 300_000_000_000, "ro": False,
             "rm": False, "mountpoints": [None]},
            {"type": "disk", "path": "/dev/zram0", "mountpoints": ["[SWAP]"]},
        ]}, sequence_for=lambda path: {"/dev/vda": 1, "/dev/vdb": 2}[path])
        self.observed = discover(self.root, self.root, kvm_path=self.root / "missing",
                                 storage_probe=lambda: self.storage)

    def test_existing_encrypted_disk_is_protected(self):
        result = plan(self.observed, "standard-workstation", "iso", "/dev/vda")
        storage = result["capabilities"]["storage"]
        self.assertEqual(storage["status"], "CONFIGURATION_REQUIRED")
        evidence = storage["evidence"]
        self.assertTrue(evidence["encrypted_observed"])
        self.assertTrue(evidence["in_use"])
        self.assertEqual(evidence["partition_count"], 2)
        self.assertEqual([part["path"] for part in evidence["partitions"]], ["/dev/vda1", "/dev/vda2"])
        self.assertTrue(evidence["partitions"][0]["efi"])
        self.assertIn("in_use", storage["findings"])
        self.assertNotIn("/private", repr(result))
        self.assertFalse(result["execution_authorized"])

    def test_blank_disk_and_gpu_are_only_proposals(self):
        result = plan(self.observed, "gpu-workstation", "iso", "/dev/vdb")
        self.assertEqual(result["capabilities"]["storage"]["status"], "UNKNOWN")
        self.assertEqual(result["capabilities"]["gpu-passthrough"]["status"], "EXPERIMENTAL")
        self.assertIsNone(result["gpu_assignment"])
        self.assertFalse(result["execution_authorized"])

    def test_disk_must_fit_the_bootstrap_efi_partition_and_leave_space(self):
        self.assertEqual(observe_efi_partition_size(), GIB)
        for capacity in (GIB // 2, GIB):
            with self.subTest(capacity=capacity):
                self.storage[1]["size_bytes"] = capacity
                result = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
                storage = result["capabilities"]["storage"]
                self.assertEqual(storage["status"], "UNSUPPORTED")
                self.assertIn("insufficient_capacity", storage["findings"])
                self.assertEqual(storage["efi_partition_bytes"], GIB)
                self.assertFalse(result["execution_authorized"])

    def test_unavailable_bootstrap_layout_keeps_capacity_unknown(self):
        # Without the EFI size the room beside it is unknown. A disk below
        # the minimum is too small whatever that size is.
        for capacity, status, findings in ((GIB // 2, "UNSUPPORTED", ["below_minimum_capacity"]),
                                           (512 * 10 ** 9, "UNKNOWN", [])):
            with self.subTest(capacity=capacity):
                self.storage[1]["size_bytes"] = capacity
                source = discover(self.root, self.root, storage_probe=lambda: self.storage, efi_size_probe=lambda: None)
                result = plan(source, "standard-workstation", "iso", "/dev/vdb")
                storage = result["capabilities"]["storage"]
                self.assertEqual((storage["status"], storage["findings"]), (status, findings))
                self.assertIsNone(storage["efi_partition_bytes"])
                self.assertFalse(result["execution_authorized"])
                support = result["capabilities"]["supported-computer"]
                self.assertIn("layout_unknown", [problem["id"] for problem in support["evidence"]["problems"]])
                with self.assertRaisesRegex(ValueError, "layout unknown"):
                    review_bootstrap(result, source)

    def test_missing_efi_variable_stays_unknown(self):
        path = self.root / "firmware/efi/efivars" / f"SecureBoot-{GLOBAL_VARIABLE}"
        path.write_bytes(b"invalid")
        result = plan(discover(self.root, self.root, storage_probe=lambda: None),
                      "standard-workstation", "iso")
        self.assertEqual(result["capabilities"]["firmware-preflight"]["status"], "UNKNOWN")

    def test_rejects_partitions_unobserved_disks_and_conversion_targets(self):
        for source, target in (("iso", "/dev/vda1"), ("iso", "../vdb"), ("existing-arch", "/dev/vdb")):
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                plan(self.observed, "headless", source, target)

    def test_saved_plan_refuses_tampering_and_layout_drift(self):
        result = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        self.assertEqual(validate_plan(result, self.observed), result)
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_plan({**result, "execution_authorized": True}, self.observed)
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_plan({**result, "execution_authorized": 0}, self.observed)
        self.storage[1]["contains_layout"] = True
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_plan(result, self.observed)

    def test_visible_mapping_can_be_in_use_without_mounts(self):
        disks = disk_facts({"blockdevices": [{
            "type": "disk", "path": "/dev/vdc", "ro": False, "rm": False, "mountpoints": [None],
            "children": [{"type": "part", "path": "/dev/vdc1", "fstype": "crypto_LUKS",
                          "mountpoints": [None], "children": [
                              {"type": "crypt", "path": "/dev/mapper/private-name", "mountpoints": [None]},
                          ]}],
        }]}, sequence_for=lambda path: None)
        self.assertTrue(disks[0]["in_use"])
        self.assertTrue(disks[0]["encrypted_observed"])
        self.assertNotIn("private-name", repr(disks))

    def test_ram_disks_are_omitted_and_unknown_mounts_are_conservative(self):
        self.assertEqual([disk["path"] for disk in self.storage], ["/dev/vda", "/dev/vdb"])
        self.storage[1]["in_use"] = None
        result = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        storage = result["capabilities"]["storage"]
        self.assertEqual(storage["status"], "CONFIGURATION_REQUIRED")
        self.assertIn("unknown", storage["findings"])

    def test_plan_refuses_equal_size_disk_replacement_and_unavailable_probe(self):
        result = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        self.storage[1]["attachment_sequence"] += 1
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_plan(result, self.observed)
        with self.assertRaisesRegex(ValueError, "was not an observed whole disk"):
            validate_plan(result, {**self.observed, "storage": None})

    def test_old_plan_prompts_for_a_new_scan(self):
        for version in (1, 2, 3, 4):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "different plan format"):
                validate_plan({"version": version}, self.observed)

    def test_revalidation_detects_bootstrap_layout_changes(self):
        result = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_plan(result, {**self.observed, "efi_partition_bytes": 2 * GIB})

    def test_bootstrap_review_preserves_the_unapproved_state(self):
        candidate = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        reviewed = review_bootstrap(candidate, self.observed)
        self.assertEqual(reviewed["target"], "/dev/vdb")
        self.assertEqual(reviewed["attachment_sequence"], 2)
        self.assertFalse(reviewed["execution_authorized"])
        with self.assertRaisesRegex(ValueError, "stale"):
            review_bootstrap({**candidate, "execution_authorized": True}, self.observed)

    def test_bootstrap_review_refuses_conversion_and_occupied_storage(self):
        for path, target, reason in (("existing-arch", None, "clean ISO path"), ("iso", None, "dedicated disk"),
                                     ("iso", "/dev/vda", "needs review")):
            candidate = plan(self.observed, "standard-workstation", path, target)
            with self.subTest(path=path, target=target), self.assertRaisesRegex(ValueError, reason):
                review_bootstrap(candidate, self.observed)

    def test_bootstrap_review_refuses_unknown_attachment(self):
        self.storage[1]["attachment_sequence"] = None
        candidate = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        with self.assertRaisesRegex(ValueError, "attachment"):
            review_bootstrap(candidate, self.observed)

    def test_interactive_bootstrap_target_output_refuses_stale_plan(self):
        candidate = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        for observed, status, expected in (
            (self.observed, 0, "/dev/vdb:2\n"),
            ({**self.observed, "efi_partition_bytes": 2 * GIB}, 2, ""),
        ):
            with (
                self.subTest(status=status),
                patch("tools.installation_plan.discover", return_value=observed),
                patch("sys.argv", ["installation_plan.py", "--review-bootstrap-target"]),
                patch("sys.stdin", StringIO(json.dumps(candidate))),
                redirect_stdout(StringIO()) as output,
                redirect_stderr(StringIO()),
            ):
                self.assertEqual(main(), status)
                self.assertEqual(output.getvalue(), expected)

    def test_partition_preview_uses_the_verified_bootstrap_target(self):
        candidate = plan(self.observed, "standard-workstation", "iso", "/dev/vdb")
        with patch("tools.installation_plan.subprocess.run") as command:
            command.return_value.returncode = 0
            command.return_value.stderr = "Disk identifier (GUID): fresh\nARCH_ESP\nARCH_ROOT\n"
            preview = preview_bootstrap_partitions(candidate, self.observed)
            self.assertEqual(preview["partition_preview"], ["ARCH_ESP", "ARCH_ROOT"])
            self.assertFalse(preview["execution_authorized"])
            self.assertEqual(command.call_args.args[0][-3:], ["--preview-partitions", "/dev/vdb", "2"])
            self.storage[1]["attachment_sequence"] += 1
            with self.assertRaisesRegex(ValueError, "stale"):
                preview_bootstrap_partitions(candidate, self.observed)
            self.assertEqual(command.call_count, 1)

    def test_storage_probe_needs_the_device_tree(self):
        with patch("tools.installation_plan.shutil.which", return_value="/usr/bin/lsblk"), patch(
            "tools.installation_plan.subprocess.run"
        ) as process:
            process.return_value.stdout = '{"blockdevices": []}'
            self.assertEqual(observe_storage(), [])
            self.assertIn("--tree", process.call_args.args[0])
            self.assertIn("MOUNTPOINTS", process.call_args.args[0][-1])
            self.assertIn("TRAN", process.call_args.args[0][-1].split(","))
            self.assertNotIn("SERIAL", process.call_args.args[0][-1])


if __name__ == "__main__":
    unittest.main()
