#!/usr/bin/env python3
"""Mutation tests proving the schema validator rejects dangerous contracts."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Callable

import yaml

from schema_validate import validate_repository

ROOT = Path(__file__).resolve().parents[1]


class SchemaMutationTests(unittest.TestCase):
    def with_repo(self, mutation: Callable[[Path], None]) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="privatestack-schema-") as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(ROOT, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", ".ansible", "__pycache__"))
            mutation(copy)
            return validate_repository(copy).errors

    def assert_mutation_fails(self, mutation: Callable[[Path], None], expected: str) -> None:
        errors = self.with_repo(mutation)
        self.assertTrue(errors, "mutation unexpectedly passed")
        self.assertTrue(
            any(expected in error for error in errors),
            f"expected {expected!r}; got:\n" + "\n".join(errors),
        )

    @staticmethod
    def mutate_yaml(root: Path, relative: str, change: Callable[[dict], None]) -> None:
        path = root / relative
        data = yaml.safe_load(path.read_text())
        change(data)
        path.write_text(yaml.safe_dump(data, sort_keys=False))

    def test_baseline_is_green(self) -> None:
        result = validate_repository(ROOT)
        self.assertEqual([], result.errors)

    def test_invalid_visual_color_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "group_vars/all/networks.yml",
                                          lambda data: data["network_domains"][0].update(visual_color="#d480ae\n")),
            "visual_color must be a six-digit RGB color",
        )

    def test_negative_vcpus_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "vm-specs/debian-dev.yml", lambda d: d["resources"].update(vcpus=-4)),
            "resources.vcpus=-4 is below minimum 1",
        )

    def test_network_none_is_the_key_vault_alone(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "vm-specs/debian-dev.yml", lambda d: d.update(network_profile="none")),
            "only the key vault, and always the key vault, has network none",
        )
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "vm-specs/vault.yml", lambda d: d.update(network_profile="dev")),
            "only the key vault, and always the key vault, has network none",
        )
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "vm-specs/vault.yml", lambda d: d.update(key_vault="agent")),
            "key_vault='agent' is not one of",
        )

    def test_zero_image_size_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/debian.yml", lambda d: d.update(virtual_size_gib=0)),
            "virtual_size_gib=0 is below minimum 1",
        )

    def test_disk_smaller_than_base_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "vm-specs/debian-dev.yml", lambda d: d["resources"].update(disk_gib=1)),
            "disk_gib=1 is smaller than image virtual_size_gib=3",
        )

    def test_looking_glass_without_host_pin_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/win11clean.yml", lambda d: d.update(looking_glass_host_build_required=None)),
            "Looking Glass requires a non-null host build pin",
        )

    def test_linux_looking_glass_needs_explicit_experimental_mode(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(
                root,
                "vm-specs/arch-dev-vfio.yml",
                lambda data: data.pop("looking_glass_mode"),
            ),
            "Linux Looking Glass requires linux-experimental mode",
        )

    def test_secure_boot_without_uefi_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/win11dirty.yml", lambda d: d["requires"].update(uefi=False)),
            "requires.secure_boot implies requires.uefi",
        )

    def test_guest_agent_request_without_image_support_is_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/debian-server.yml", lambda d: d["supports"].update(qemu_guest_agent=False)),
            "QEMU Guest Agent requested but the image does not support it",
        )

    def test_derived_package_names_are_validated(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/debian-server.yml",
                                          lambda d: d["derive"].update(install=["qemu-guest-agent; rm -rf /"])),
            "does not match",
        )

    def test_an_image_cannot_derive_from_itself(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/debian-server.yml",
                                          lambda d: d["derive"].update(base="debian-server")),
            "cannot be derived from itself",
        )

    def test_a_derived_image_is_local(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "images/debian-server.yml",
                                          lambda d: d.update(source_type="official-cloud")),
            "a derived image is a local artefact",
        )

    def test_duplicate_tags_are_rejected(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "vm-specs/debian-dev.yml", lambda d: d.update(tags=["linux", "linux"])),
            "tags contains duplicate item",
        )

    def test_non_mapping_document_is_rejected_cleanly(self) -> None:
        def mutation(root: Path) -> None:
            (root / "images/debian.yml").write_text("- not\n- a\n- mapping\n")

        self.assert_mutation_fails(mutation, "document root must be a mapping")

    def test_template_class_is_required(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/server-arch.yml", lambda d: d.pop("class")),
            "class is required",
        )

    def test_a_draft_template_says_what_it_waits_for(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/server-debian.yml", lambda d: d.pop("draft_reason")),
            "a draft Template needs a draft_reason",
        )

    def test_a_ready_template_waits_for_nothing(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/server-arch.yml",
                                          lambda d: d.update(draft_reason="Waits for the arch image.")),
            "a ready Template cannot carry a draft_reason",
        )

    def test_a_server_template_cannot_offer_vfio(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/server-arch.yml",
                                          lambda d: d["device_capabilities"].update(vfio=True)),
            "a server Template cannot offer the vfio device",
        )

    def test_a_template_cannot_widen_past_its_image(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/workstation-dev.yml",
                                          lambda d: d["network_allowlist"].append("clean")),
            "network 'clean' is not permitted by image arch-dev-20261003",
        )

    def test_a_template_cannot_offer_a_gpu_profile_above_its_networks(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/workstation-dev.yml",
                                          lambda d: d["gpu_handoff_profiles"].update(clean=True)),
            "GPU profile clean is above the class of every network this Template offers",
        )

    def test_a_template_cannot_change_class_to_escape_the_gate(self) -> None:
        self.assert_mutation_fails(
            lambda root: self.mutate_yaml(root, "templates/workstation-dev.yml", lambda d: d.update({"class": "gaming"})),
            "a gaming Template cannot use the dev network",
        )

    def test_singleton_cannot_have_two_specs(self) -> None:
        def mutation(root: Path) -> None:
            original = yaml.safe_load((root / "vm-specs/win11clean-valley.yml").read_text())
            original["name"] = "win11clean-second"
            (root / "vm-specs/win11clean-second.yml").write_text(yaml.safe_dump(original, sort_keys=False))

        self.assert_mutation_fails(mutation, "instance_policy singleton is referenced by multiple specs")


if __name__ == "__main__":
    unittest.main(verbosity=2)
