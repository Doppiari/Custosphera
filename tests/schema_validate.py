#!/usr/bin/env python3
"""Validate image manifests and VM specs against versioned YAML schemas.

This validator is deliberately static: it never talks to libvirt and never
claims a VM will fit on a host. Runtime capacity and PCI identity belong to the
transaction roles, not to checked-in schema validation.
"""
from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/hyperlabctl"))
from hyperlabctl.machine_factory import template_class_problems  # noqa: E402

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
SECRET_HINTS = ("password", "passwd", "token", "secret", "api_key", "private_key")


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    image_count: int = 0
    template_count: int = 0
    spec_count: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


class RepositoryValidator:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.result = ValidationResult()
        self.valid_domains: list[str] = []

    def fail(self, where: str, message: str) -> None:
        self.result.errors.append(f"{where}: {message}")

    def relative(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.root))
        except ValueError:
            return str(path)

    def load_yaml(self, path: Path, *, mapping: bool = True) -> Any:
        where = self.relative(path)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.fail(where, "file does not exist")
            return {} if mapping else None
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            self.fail(where, f"cannot parse YAML: {exc}")
            return {} if mapping else None
        if mapping and not isinstance(data, dict):
            self.fail(where, "document root must be a mapping")
            return {}
        return data

    def domains(self) -> list[str]:
        path = self.root / "group_vars/all/networks.yml"
        where = self.relative(path)
        data = self.load_yaml(path)
        domains = data.get("network_domains", [])
        if not isinstance(domains, list):
            self.fail(where, "network_domains must be a list")
            return []
        names: list[str] = []
        for index, domain in enumerate(domains):
            if not isinstance(domain, dict) or not isinstance(domain.get("name"), str):
                self.fail(where, f"network_domains[{index}] needs a string name")
                continue
            names.append(domain["name"])
            if "visual_color" in domain:
                color = domain["visual_color"]
                if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    self.fail(where, f"network_domains[{index}].visual_color must be a six-digit RGB color")
        return names

    @staticmethod
    def duplicate_items(items: Iterable[Any]) -> list[Any]:
        duplicates: list[Any] = []
        seen: set[str] = set()
        for item in items:
            marker = yaml.safe_dump(item, sort_keys=True)
            if marker in seen and item not in duplicates:
                duplicates.append(item)
            seen.add(marker)
        return duplicates

    def check_value(self, where: str, key: str, value: Any, rule: dict[str, Any]) -> None:
        if value is None:
            if not rule.get("nullable", False):
                self.fail(where, f"{key} is null and the schema does not allow it")
            return
        kind = rule.get("type", "str")
        if kind == "map":
            if not isinstance(value, dict):
                self.fail(where, f"{key} must be a mapping")
                return
            fields = rule.get("fields", {})
            for missing in sorted(set(fields) - set(value)):
                self.fail(where, f"{key}.{missing} is required")
            for subkey, subvalue in value.items():
                if subkey not in fields:
                    self.fail(where, f"{key}.{subkey} is not in the schema")
                    continue
                self.check_value(where, f"{key}.{subkey}", subvalue, fields[subkey])
            return
        if kind == "list":
            if not isinstance(value, list):
                self.fail(where, f"{key} must be a list")
                return
            if "min_items" in rule and len(value) < rule["min_items"]:
                self.fail(where, f"{key} needs at least {rule['min_items']} item(s)")
            if rule.get("unique_items"):
                duplicates = self.duplicate_items(value)
                if duplicates:
                    self.fail(where, f"{key} contains duplicate item(s): {duplicates!r}")
            for index, item in enumerate(value):
                if rule.get("of") == "str" and not isinstance(item, str):
                    self.fail(where, f"{key}[{index}] must be a string")
                    continue
                if rule.get("of") == "str" and not item:
                    self.fail(where, f"{key}[{index}] must not be empty")
                if "item_pattern" in rule and re.fullmatch(rule["item_pattern"], item) is None:
                    self.fail(where, f"{key}[{index}]={item!r} does not match {rule['item_pattern']}")
                if rule.get("domain") and item not in self.valid_domains:
                    self.fail(where, f"{key}[{index}]={item!r} is not a declared network domain")
            return
        if kind == "int_or_auto":
            if value == "auto":
                return
            if not isinstance(value, int) or isinstance(value, bool):
                self.fail(where, f"{key} must be an integer or the string 'auto'")
                return
            self.check_numeric_constraints(where, key, value, rule)
            return
        expected_types = {"int": int, "str": str, "bool": bool, "number": (int, float)}
        if kind not in expected_types:
            self.fail(where, f"schema uses unsupported type {kind!r} for {key}")
            return
        if kind in {"int", "number"} and isinstance(value, bool):
            self.fail(where, f"{key} must be {kind}, not a boolean")
            return
        if not isinstance(value, expected_types[kind]):
            self.fail(where, f"{key} must be {kind}")
            return
        if "enum" in rule and value not in rule["enum"]:
            self.fail(where, f"{key}={value!r} is not one of {rule['enum']}")
        if rule.get("domain") and value not in self.valid_domains and value not in rule.get("reserved", []):
            self.fail(where, f"{key}={value!r} is not a declared network domain")
        if "pattern" in rule and isinstance(value, str) and re.fullmatch(rule["pattern"], value) is None:
            self.fail(where, f"{key}={value!r} does not match {rule['pattern']}")
        if "min_length" in rule and isinstance(value, str) and len(value) < rule["min_length"]:
            self.fail(where, f"{key} must be at least {rule['min_length']} character(s)")
        if kind in {"int", "number"}:
            self.check_numeric_constraints(where, key, value, rule)

    def check_numeric_constraints(self, where: str, key: str, value: int | float, rule: dict[str, Any]) -> None:
        if "min" in rule and value < rule["min"]:
            self.fail(where, f"{key}={value} is below minimum {rule['min']}")
        if "max" in rule and value > rule["max"]:
            self.fail(where, f"{key}={value} exceeds maximum {rule['max']}")

    def scan_sensitive_values(self, where: str, node: Any, path: str = "") -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                key_path = f"{path}.{key}" if path else str(key)
                if any(hint in str(key).lower() for hint in SECRET_HINTS):
                    self.fail(where, f"{key_path} looks like a secret; secrets do not belong in Git")
                self.scan_sensitive_values(where, value, key_path)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                self.scan_sensitive_values(where, value, f"{path}[{index}]")
        elif isinstance(node, str) and node.startswith("/home/"):
            self.fail(where, f"{path} carries an absolute personal path")

    def check_document(self, path: Path, document: dict[str, Any], schema: dict[str, Any]) -> None:
        where = self.relative(path)
        if not document:
            return
        required = schema.get("fields", {})
        optional = schema.get("optional", {})
        for missing in sorted(set(required) - set(document)):
            self.fail(where, f"{missing} is required")
        for key, value in document.items():
            rule = required.get(key) or optional.get(key)
            if rule is None:
                self.fail(where, f"{key} is not in schema {schema.get('kind')} v{schema.get('schema_version')}")
                continue
            self.check_value(where, key, value, rule)
        self.scan_sensitive_values(where, document)

    def validate_manifest_policy(self, image_id: str, image: dict[str, Any], client_build: str) -> None:
        where = f"images/{image_id}.yml"
        status = image.get("status")
        if status == "sealed":
            if not image.get("sha256"):
                self.fail(where, "a sealed image must carry its sha256")
            if image.get("source_type") != "local" and not image.get("source_url"):
                self.fail(where, "a sealed non-local image must name its source_url")
        if status != "sealed" and image.get("looking_glass_host_build_observed") is not None:
            self.fail(where, "an unsealed image cannot claim an observed Looking Glass host build")
        if image.get("contains_personal_data") and not image.get("private"):
            self.fail(where, "personal data implies private: true")
        if image.get("contains_personal_data") and image.get("generalized"):
            self.fail(where, "a personal master cannot also claim to be generalized")
        if image.get("contains_personal_data") and image.get("instance_policy") != "singleton":
            self.fail(where, "a personal master must use instance_policy: singleton")
        if image.get("licensing", {}).get("redistributable") and image.get("private"):
            self.fail(where, "private and redistributable contradict each other")
        virtual_size = image.get("virtual_size_gib")
        minimum_size = image.get("minimum_size_gib")
        if isinstance(virtual_size, int) and isinstance(minimum_size, int) and minimum_size > virtual_size:
            self.fail(where, "minimum_size_gib cannot exceed virtual_size_gib")
        supports = image.get("supports", {})
        if not supports.get("standard") and not supports.get("vfio"):
            self.fail(where, "at least one of supports.standard or supports.vfio must be true")
        requires = image.get("requires", {})
        if requires.get("secure_boot") and not requires.get("uefi"):
            self.fail(where, "requires.secure_boot implies requires.uefi")
        defaults = image.get("defaults", {})
        allowlist = image.get("network_allowlist") or []
        if allowlist and defaults.get("network_profile") not in allowlist:
            self.fail(where, "the default network is not in the image allowlist")
        default_device = defaults.get("device_profile")
        if default_device in {"standard", "vfio"} and not supports.get(default_device):
            self.fail(where, f"defaults to {default_device} but does not declare support for it")
        if image.get("instance_policy") == "singleton" and defaults.get("lifecycle") != "permanent":
            self.fail(where, "a singleton image must default to lifecycle: permanent")
        required_build = image.get("looking_glass_host_build_required")
        observed_build = image.get("looking_glass_host_build_observed")
        if required_build and required_build != client_build:
            self.fail(where, f"required Looking Glass host build {required_build} != client {client_build}")
        if observed_build and not required_build:
            self.fail(where, "an observed Looking Glass build needs a required build pin")
        if observed_build and observed_build != required_build:
            self.fail(where, f"observed Looking Glass build {observed_build} != required {required_build}")
        if status == "sealed" and required_build and not observed_build:
            self.fail(where, "a sealed Looking Glass image must record the observed host build")
        build = image.get("build")
        if isinstance(build, dict):
            self.validate_build(where, image_id, build)
        derive = image.get("derive")
        if isinstance(derive, dict):
            # An offline derivation (ADR 0026) is a local artefact built from
            # one sealed-able Linux base of the same distribution.
            if image.get("source_type") != "local":
                self.fail(where, "a derived image is a local artefact")
            base_id = derive.get("base")
            base_path = self.root / "images" / f"{base_id}.yml"
            if base_id == image_id:
                self.fail(where, "an image cannot be derived from itself")
            elif not base_path.is_file():
                self.fail(where, f"derive.base {base_id!r} has no manifest")
            else:
                base = self.load_yaml(base_path)
                if isinstance(base, dict):
                    if base.get("os_family") != "linux" or image.get("os_family") != "linux":
                        self.fail(where, "only a Linux image can be derived offline")
                    if base.get("derive"):
                        self.fail(where, "derive.base must not itself be derived")
                    if str(base.get("os_variant")) != str(image.get("os_variant")):
                        self.fail(where, "a derived image keeps its base's os_variant")

    def validate_build(self, where: str, image_id: Any, build: dict[str, Any]) -> None:
        """A Workbench image's package list exists and still matches its pin."""
        packages = build.get("packages")
        if not isinstance(packages, dict):
            return
        if packages.get("file") != f"packages/{image_id}.txt":
            self.fail(where, "build.packages.file must be packages/<image id>.txt")
            return
        listing = self.root / "images" / str(packages["file"])
        if not listing.is_file() or listing.is_symlink():
            self.fail(where, f"the package list images/{packages['file']} is missing")
            return
        data = listing.read_bytes()
        if hashlib.sha256(data).hexdigest() != packages.get("sha256"):
            self.fail(where, "the package list no longer matches build.packages.sha256")
        lines = data.decode("utf-8", errors="replace").splitlines()
        if len(lines) != packages.get("count") or lines != sorted(set(lines)):
            self.fail(where, "the package list is not the sorted, counted list the manifest pins")
        base_id = build.get("base_image")
        base_path = self.root / "images" / f"{base_id}.yml"
        if not base_path.is_file():
            self.fail(where, f"build.base_image {base_id!r} has no manifest")
        else:
            base = self.load_yaml(base_path)
            base_sha = base.get("sha256") if isinstance(base, dict) else None
            if build.get("base_sha256") is not None and build.get("base_sha256") != base_sha:
                self.fail(where, "build.base_sha256 is not the base image's digest")

    def validate_template_policy(
        self,
        path: Path,
        template: dict[str, Any],
        images: dict[str, dict[str, Any]],
    ) -> None:
        where = self.relative(path)
        image_id = template.get("image")
        image = images.get(image_id)

        if image is None:
            self.fail(where, f"image {image_id!r} has no manifest")
            return

        if not image.get("generalized"):
            self.fail(where, "a product Template requires a generalized image")

        for problem in template_class_problems(template):
            self.fail(where, problem)

        if image.get("contains_personal_data"):
            self.fail(where, "a product Template cannot use a personal image")

        if template.get("status") == "draft" and "draft_reason" not in template:
            self.fail(where, "a draft Template needs a draft_reason")

        if template.get("status") == "ready":
            if "draft_reason" in template:
                self.fail(where, "a ready Template cannot carry a draft_reason")
            if image.get("status") != "sealed" or not image.get("sha256"):
                self.fail(
                    where,
                    "a ready Template requires a sealed image with a digest",
                )

        lifecycles = template.get("lifecycles", {})
        if not any(
            lifecycles.get(name) is True
            for name in ("permanent", "disposable")
        ):
            self.fail(where, "Template enables no lifecycle")

        if (
            image.get("instance_policy") == "singleton"
            and lifecycles.get("disposable") is True
        ):
            self.fail(
                where,
                "a singleton image cannot back a disposable Template",
            )

        devices = template.get("device_capabilities", {})
        if not any(
            devices.get(name) is True
            for name in ("standard", "vfio")
        ):
            self.fail(where, "Template enables no device capability")

        image_supports = image.get("supports", {})

        for device in ("standard", "vfio"):
            if devices.get(device) and not image_supports.get(device):
                self.fail(
                    where,
                    f"Template enables {device} but image does not support it",
                )

        gpu_handoff_profiles = template.get(
            "gpu_handoff_profiles",
            {},
        )

        enabled_gpu_handoff_profiles = [
            name
            for name in ("clean", "dev", "dirty", "lab")
            if gpu_handoff_profiles.get(name) is True
        ]

        if (
            devices.get("vfio") is True
            and not enabled_gpu_handoff_profiles
        ):
            self.fail(
                where,
                "VFIO Template enables no GPU handoff profile",
            )

        networks = template.get("network_allowlist") or []
        image_networks = image.get("network_allowlist") or []

        for network in networks:
            if network not in image_networks:
                self.fail(
                    where,
                    f"network {network!r} is not permitted by image {image_id}",
                )

        resources = template.get("resource_profiles", {})
        defaults = template.get("defaults", {})

        default_lifecycle = defaults.get("lifecycle")
        if default_lifecycle and lifecycles.get(default_lifecycle) is not True:
            self.fail(where, "default lifecycle is not enabled")

        default_device = defaults.get("device_capability")
        if default_device and devices.get(default_device) is not True:
            self.fail(where, "default device capability is not enabled")

        default_gpu_handoff = defaults.get(
            "gpu_handoff_profile"
        )

        if default_device == "vfio":
            if default_gpu_handoff not in enabled_gpu_handoff_profiles:
                self.fail(
                    where,
                    "default GPU handoff profile is not enabled",
                )
        elif default_gpu_handoff is not None:
            self.fail(
                where,
                "standard default cannot carry gpu_handoff_profile",
            )

        default_network = defaults.get("network_profile")
        if default_network and default_network not in networks:
            self.fail(where, "default network is not in Template allowlist")

        default_resource = defaults.get("resource_profile")
        if default_resource and resources.get(default_resource) is not True:
            self.fail(where, "default resource profile is not enabled")

        presentation = template.get("presentation", {})
        looking_glass_mode = presentation.get("looking_glass_mode")

        if (
            looking_glass_mode != "disabled"
            and devices.get("vfio") is not True
        ):
            self.fail(
                where,
                "Looking Glass presentation requires VFIO capability",
            )

        os_family = image.get("os_family")

        if looking_glass_mode == "windows" and os_family != "windows":
            self.fail(
                where,
                "Windows Looking Glass mode requires a Windows image",
            )

        if (
            looking_glass_mode == "linux-experimental"
            and os_family != "linux"
        ):
            self.fail(
                where,
                "Linux Looking Glass mode requires a Linux image",
            )

    def validate_spec_policy(self, path: Path, spec: dict[str, Any], image: dict[str, Any], client_build: str) -> None:
        where = self.relative(path)
        network = spec.get("network_profile")
        allowlist = image.get("network_allowlist") or []
        # ADR 0048: "none" is no network, the key vault's alone; no image
        # allowlist grants it and the vault never has another.
        if (network == "none") != (spec.get("key_vault") == "vault"):
            self.fail(where, "only the key vault, and always the key vault, has network none")
        elif network != "none" and allowlist and network not in allowlist:
            self.fail(where, f"{network} is not in the allowlist of image {spec.get('image')}")
        device = spec.get("device_profile")
        supports = image.get("supports", {})
        if device in {"standard", "vfio"} and not supports.get(device):
            self.fail(where, f"{device} requested, image does not support it")

        gpu_handoff_profile = spec.get("gpu_handoff_profile")

        if device == "vfio":
            if gpu_handoff_profile is None:
                if network == "services":
                    self.fail(
                        where,
                        "services VFIO requires explicit gpu_handoff_profile",
                    )
            elif gpu_handoff_profile not in {
                "clean",
                "dev",
                "dirty",
                "lab",
            }:
                self.fail(
                    where,
                    "unsupported gpu_handoff_profile",
                )
        elif gpu_handoff_profile is not None:
            self.fail(
                where,
                "standard guests cannot carry gpu_handoff_profile",
            )

        if device == "vfio" and spec.get("memory_overcommit"):
            self.fail(where, "overcommit on vfio is forbidden")
        if device == "vfio" and spec.get("autostart"):
            self.fail(where, "autostart on vfio is forbidden")
        os_family = image.get("os_family")
        looking_glass = spec.get("looking_glass") is True
        looking_glass_mode = spec.get("looking_glass_mode")
        if device == "vfio":
            if looking_glass:
                if (
                    os_family == "windows"
                    and looking_glass_mode != "windows"
                ):
                    self.fail(
                        where,
                        "Windows Looking Glass requires looking_glass_mode: windows",
                    )
                elif (
                    os_family == "linux"
                    and looking_glass_mode != "linux-experimental"
                ):
                    self.fail(
                        where,
                        "Linux Looking Glass requires linux-experimental mode",
                    )
            elif looking_glass_mode is not None:
                self.fail(
                    where,
                    "disabled Looking Glass cannot carry a mode",
                )
        elif looking_glass or looking_glass_mode is not None:
            self.fail(where, "standard guests cannot request Looking Glass")
        if spec.get("qemu_guest_agent") and not supports.get("qemu_guest_agent"):
            self.fail(where, "QEMU Guest Agent requested but the image does not support it")
        if looking_glass:
            if device != "vfio":
                self.fail(where, "Looking Glass requires device_profile: vfio")
            if not supports.get("vfio"):
                self.fail(where, "Looking Glass requires an image with VFIO support")
            required_build = image.get("looking_glass_host_build_required")
            observed_build = image.get("looking_glass_host_build_observed")
            if os_family == "windows":
                if not required_build:
                    self.fail(where, "Looking Glass requires a non-null host build pin in the image manifest")
                elif required_build != client_build:
                    self.fail(where, f"image host build {required_build} != client {client_build}")
                if image.get("status") == "sealed" and observed_build != required_build:
                    self.fail(where, "sealed Looking Glass image lacks matching observed host-build evidence")
            elif required_build is not None or observed_build is not None:
                self.fail(where, "Linux experimental Looking Glass uses the shared source pin, not image host evidence")
        lifecycle = spec.get("lifecycle")
        if lifecycle == "disposable" and image.get("contains_personal_data"):
            self.fail(where, "a personal master cannot back a disposable VM")
        if image.get("instance_policy") == "singleton" and lifecycle != "permanent":
            self.fail(where, "a singleton image may only back a permanent VM")
        if network in {"dirty", "lab"}:
            for switch in ("clipboard", "shared_folders"):
                if spec.get(switch):
                    self.fail(where, f"{switch} must stay off on {network}")
        resources = spec.get("resources", {})
        memory = resources.get("memory_mb")
        floor = image.get("min_memory_mb")
        if isinstance(memory, int) and isinstance(floor, int) and memory < floor:
            self.fail(where, f"memory_mb={memory} is below image floor {floor}")
        disk = resources.get("disk_gib")
        image_virtual = image.get("virtual_size_gib")
        if isinstance(disk, int) and isinstance(image_virtual, int) and disk < image_virtual:
            self.fail(where, f"disk_gib={disk} is smaller than image virtual_size_gib={image_virtual}")

    def validate(self) -> ValidationResult:
        self.valid_domains = self.domains()
        image_schema = self.load_yaml(self.root / "schemas/image-manifest.v1.yml")
        template_schema = self.load_yaml(self.root / "schemas/template.v1.yml")
        spec_schema = self.load_yaml(self.root / "schemas/vm-spec.v1.yml")
        looking_contract = self.load_yaml(self.root / "group_vars/all/looking-glass.yml")
        client_build = looking_contract.get("hyperlab_looking_glass_build", "")
        if not isinstance(client_build, str) or not client_build:
            self.fail("group_vars/all/looking-glass.yml", "hyperlab_looking_glass_build must be a non-empty string")
        images: dict[str, dict[str, Any]] = {}
        for path in sorted((self.root / "images").glob("*.yml")):
            document = self.load_yaml(path)
            self.check_document(path, document, image_schema)
            image_id = document.get("id", path.stem) if isinstance(document, dict) else path.stem
            if image_id in images:
                self.fail(self.relative(path), f"duplicate image id {image_id!r}")
            images[image_id] = document
            if document.get("id") != path.stem:
                self.fail(self.relative(path), "id must equal the file name")
        self.result.image_count = len(images)
        for image_id, image in images.items():
            self.validate_manifest_policy(image_id, image, client_build)

        templates: dict[str, dict[str, Any]] = {}
        template_paths = sorted((self.root / "templates").glob("*.yml"))
        self.result.template_count = len(template_paths)

        for path in template_paths:
            document = self.load_yaml(path)
            self.check_document(path, document, template_schema)
            where = self.relative(path)
            template_id = document.get("id", path.stem)

            if template_id in templates:
                self.fail(where, f"duplicate Template id {template_id!r}")

            templates[template_id] = document

            if document.get("id") != path.stem:
                self.fail(where, "id must equal the file name")

            self.validate_template_policy(path, document, images)

        singleton_references: dict[str, list[str]] = {}
        spec_paths = sorted((self.root / "vm-specs").glob("*.yml"))
        self.result.spec_count = len(spec_paths)
        for path in spec_paths:
            document = self.load_yaml(path)
            self.check_document(path, document, spec_schema)
            where = self.relative(path)
            if document.get("name") != path.stem:
                self.fail(where, "name must equal the file name")
            image_id = document.get("image", "")
            image = images.get(image_id)
            if image is None:
                self.fail(where, f"image {image_id!r} has no manifest")
                continue
            self.validate_spec_policy(path, document, image, client_build)
            if image.get("instance_policy") == "singleton":
                singleton_references.setdefault(image_id, []).append(document.get("name", path.stem))
        for image_id, names in singleton_references.items():
            if len(names) > 1:
                self.fail(f"images/{image_id}.yml", f"instance_policy singleton is referenced by multiple specs: {', '.join(names)}")
        return self.result


def validate_repository(root: Path = DEFAULT_ROOT) -> ValidationResult:
    return RepositoryValidator(root).validate()


def main() -> int:
    result = validate_repository()
    if not result.ok:
        print("SCHEMA VALIDATION FAILED", file=sys.stderr)
        for error in result.errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(
        "schemas: OK "
        f"({result.image_count} images, "
        f"{result.template_count} templates, "
        f"{result.spec_count} specs)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
