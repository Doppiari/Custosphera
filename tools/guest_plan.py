#!/usr/bin/env python3
"""Build a deterministic, side-effect-free plan for one HyperLab VM."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

import yaml

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
LG_BUILD_RE = re.compile(r"^B[0-9]+-[0-9]+-g[0-9a-f]{10}$")
UUID_NAMESPACE = uuid.UUID("c18dd2cb-f9d3-4d27-8f90-f2f54dbef5b6")
# Not on the store: every boot empties /run, so a lock never outlives the boot
# that took it (roles/guest/files/guest-lock.py makes the directory and locks).
# A Machine's own lock starts with "vm-": one may be called gpu or capacity.
LIFECYCLE_LOCK_ROOT = Path("/run/hyperlab-guest-locks")


class PlanError(ValueError):
    """A checked-in contract cannot be turned into a safe guest plan."""


GPU_HANDOFF_LADDER = {"clean": 3, "dev": 2, "dirty": 1, "lab": 0}


class UniqueLoader(yaml.SafeLoader):
    """A plan input says each thing once: no repeated key, no alias.

    The plain loader keeps the last of two equal keys without a word. A spec
    that asked for a fixed size and for auto would then plan whichever came
    last, and the resolver could never know that the request was ambiguous.
    The receipt and the host memory policy are read with this loader too.
    """

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise PlanError("YAML aliases are not accepted")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        if not isinstance(node, yaml.MappingNode):
            raise PlanError("expected a YAML mapping")
        result: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise PlanError(f"mapping key must be text: {key!r}")
            if key in result:
                raise PlanError(f"duplicate mapping key: {key}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def load_mapping(path: Path, label: str) -> dict[str, Any]:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueLoader)
    except FileNotFoundError as exc:
        raise PlanError(f"{label} does not exist: {path}") from exc
    except PlanError as exc:
        raise PlanError(f"{label} is ambiguous: {exc}") from exc
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise PlanError(f"{label} cannot be read as YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise PlanError(f"{label} root must be a mapping")
    return data


def require(condition: bool, message: str) -> None:
    if not condition:
        raise PlanError(message)


def derive_mac(name: str) -> str:
    digest = hashlib.sha256(f"hyperlab:{name}".encode()).digest()
    return "52:54:00:" + ":".join(f"{byte:02x}" for byte in digest[:3])


def within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def strict_bool(mapping: dict[str, Any], key: str, label: str) -> bool:
    value = mapping.get(key)
    require(isinstance(value, bool), f"{label}.{key} must be boolean")
    return value


def build_plan(
    root: Path,
    spec_arg: str,
    store: Path,
    resource_profile_override: str | None = None,
    resource_profiles_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    specs_root = (root / "vm-specs").resolve()
    images_root = (root / "images").resolve()
    store = store.resolve()

    declared_spec_path = Path(spec_arg)
    declared_spec_path = (
        root / declared_spec_path
        if not declared_spec_path.is_absolute()
        else declared_spec_path
    )
    require(not declared_spec_path.is_symlink(), "guest_spec must not be a symlink")
    spec_path = declared_spec_path.resolve()
    require(within(spec_path, specs_root), "guest_spec must resolve below vm-specs/")

    spec = load_mapping(spec_path, "VM spec")
    require(spec.get("schema_version") == 1, "VM spec schema_version must be 1")
    name = spec.get("name")
    require(isinstance(name, str) and bool(NAME_RE.fullmatch(name)), "VM name is invalid")
    require(spec_path.name == f"{name}.yml", "VM spec filename must equal spec.name")

    image_id = spec.get("image")
    require(isinstance(image_id, str) and bool(IMAGE_RE.fullmatch(image_id)),
            "spec.image must be a valid image id")
    manifest_path = (images_root / f"{image_id}.yml").resolve()
    require(within(manifest_path, images_root), "image manifest escaped images/")
    manifest = load_mapping(manifest_path, "image manifest")
    require(manifest.get("schema_version") == 1, "image manifest schema_version must be 1")
    require(manifest.get("id") == image_id, "manifest id must equal spec.image")
    require(manifest.get("status") == "sealed", f"image {image_id} is not sealed")
    sha256 = manifest.get("sha256")
    require(isinstance(sha256, str) and re.fullmatch(r"[a-f0-9]{64}", sha256) is not None,
            f"sealed image {image_id} needs a lowercase sha256")
    require(manifest.get("format") == "qcow2", "guest lifecycle supports qcow2 bases only")

    pinned_image_sha256 = spec.get("image_sha256")

    if pinned_image_sha256 is not None:
        require(
            isinstance(pinned_image_sha256, str)
            and re.fullmatch(
                r"[a-f0-9]{64}",
                pinned_image_sha256,
            )
            is not None,
            "spec.image_sha256 must be a lowercase sha256",
        )

        require(
            pinned_image_sha256 == sha256,
            "VM spec Golden Image digest does not match "
            f"sealed image {image_id}",
        )

    filename = manifest.get("filename")
    require(isinstance(filename, str) and filename == Path(filename).name and filename.endswith(".qcow2"),
            "sealed qcow2 filename must be one basename ending in .qcow2")

    lifecycle = spec.get("lifecycle")
    require(lifecycle in {"disposable", "permanent"}, "unsupported lifecycle")
    device_profile = spec.get("device_profile")
    require(device_profile in {"standard", "vfio"}, "unsupported device_profile")

    supports = manifest.get("supports", {})
    require(isinstance(supports, dict), "manifest.supports must be a mapping")
    require(supports.get(device_profile) is True,
            f"image {image_id} does not support {device_profile} guests")
    qemu_guest_agent = strict_bool(spec, "qemu_guest_agent", "spec")
    require(not qemu_guest_agent or supports.get("qemu_guest_agent") is True,
            f"image {image_id} does not support the requested QEMU Guest Agent")

    network = spec.get("network_profile")
    allowlist = manifest.get("network_allowlist", [])
    # ADR 0048: the key vault has no network at all. "none" is not a network
    # an image may allow; it is reserved for the vault, checked below.
    require(isinstance(network, str) and (network in allowlist or network == "none"),
            f"network {network!r} is outside image {image_id} allowlist")
    key_vault = spec.get("key_vault")
    require(key_vault in (None, "client", "vault"), "spec.key_vault must be client, vault or absent")
    require((network == "none") == (key_vault == "vault"),
            "only the key vault, and always the key vault, has network none")

    gpu_handoff_profile = spec.get("gpu_handoff_profile")

    if device_profile == "vfio":
        if gpu_handoff_profile is None:
            require(
                network in {"clean", "dev", "dirty", "lab"},
                "services VFIO requires explicit gpu_handoff_profile",
            )
            gpu_handoff_profile = network
        else:
            require(
                gpu_handoff_profile in GPU_HANDOFF_LADDER,
                "unsupported gpu_handoff_profile",
            )
            # The handoff class may lower, never raise, the contamination class a
            # ranked network identity already implies. A dirty guest claiming a
            # clean handoff would let a later clean guest take a contaminated GPU.
            require(
                network not in GPU_HANDOFF_LADDER
                or GPU_HANDOFF_LADDER[gpu_handoff_profile] <= GPU_HANDOFF_LADDER[network],
                f"gpu_handoff_profile {gpu_handoff_profile} ranks above network {network}",
            )
    else:
        require(
            gpu_handoff_profile is None,
            "standard guests cannot carry gpu_handoff_profile",
        )

    clipboard = strict_bool(spec, "clipboard", "spec")
    shared_folders = strict_bool(spec, "shared_folders", "spec")
    looking_glass = strict_bool(spec, "looking_glass", "spec")
    looking_glass_mode = spec.get("looking_glass_mode")
    require(
        looking_glass_mode in (None, "windows", "linux-experimental"),
        "looking_glass_mode must be windows or linux-experimental",
    )
    require(
        looking_glass or looking_glass_mode is None,
        "looking_glass_mode requires looking_glass=true",
    )
    require(not shared_folders, "guest lifecycle does not implement shared folders")
    usb_allowlist = spec.get("usb_allowlist")
    require(isinstance(usb_allowlist, list) and not usb_allowlist,
            "M4 requires an empty usb_allowlist; reviewed USB passthrough is a later stage")
    require(spec.get("mac") in (None, ""), "guest lifecycle derives MAC addresses; spec.mac must be null or absent")
    require(spec.get("ip") in (None, ""), "guest lifecycle does not assign static IPs; spec.ip must be null or absent")
    if network not in {"clean", "dev"}:
        require(not clipboard, f"clipboard must be false on {network}")

    resources = spec.get("resources")
    require(isinstance(resources, dict), "spec.resources must be a mapping")

    declared_resource_profile = spec.get("resource_profile")
    require(
        declared_resource_profile is None
        or declared_resource_profile in {"balanced", "heavy"},
        "spec.resource_profile must be balanced or heavy",
    )
    selected_resource_profile = (
        resource_profile_override or declared_resource_profile
    )
    if selected_resource_profile is not None:
        require(
            selected_resource_profile in {"balanced", "heavy"},
            "resource profile override must be balanced or heavy",
        )
        profile_path = resource_profiles_path or (
            root / "group_vars/all/vm-resource-profiles.yml"
        )
        profile_root = load_mapping(profile_path, "VM resource profiles")
        profile_map = profile_root.get("vm_resource_profiles")
        require(
            isinstance(profile_map, dict),
            "VM resource profiles need a vm_resource_profiles mapping",
        )
        instance_profiles = profile_map.get(name)
        require(
            isinstance(instance_profiles, dict),
            f"VM {name} has no reviewed resource profiles",
        )
        selected_resources = instance_profiles.get(selected_resource_profile)
        require(
            isinstance(selected_resources, dict),
            f"VM {name} has no {selected_resource_profile} resource profile",
        )
        profile_memory = selected_resources.get("memory_mb")
        profile_vcpus = selected_resources.get("vcpus")
        require(
            isinstance(profile_memory, int)
            and not isinstance(profile_memory, bool)
            and profile_memory >= 512,
            "resource profile memory_mb must be an integer >= 512",
        )
        require(
            isinstance(profile_vcpus, int)
            and not isinstance(profile_vcpus, bool)
            and 1 <= profile_vcpus <= 256,
            "resource profile vcpus must be between 1 and 256",
        )
        resources = dict(resources)
        resources["memory_mb"] = profile_memory
        resources["vcpus"] = profile_vcpus

    vcpus = resources.get("vcpus")
    require(isinstance(vcpus, int) and not isinstance(vcpus, bool) and 1 <= vcpus <= 256,
            "resources.vcpus must be between 1 and 256")
    memory_request = resources.get("memory_mb")
    require(memory_request == "auto" or
            (isinstance(memory_request, int) and not isinstance(memory_request, bool) and memory_request >= 512),
            "resources.memory_mb must be auto or an integer >= 512")
    disk_gib = resources.get("disk_gib")
    virtual_size_gib = manifest.get("virtual_size_gib")
    require(isinstance(virtual_size_gib, int) and not isinstance(virtual_size_gib, bool)
            and virtual_size_gib > 0, "manifest.virtual_size_gib must be positive")
    if disk_gib is None:
        disk_gib = virtual_size_gib
    require(isinstance(disk_gib, int) and not isinstance(disk_gib, bool)
            and disk_gib >= virtual_size_gib,
            "requested disk is smaller than the sealed image virtual size")

    os_family = manifest.get("os_family")
    require(os_family in {"linux", "windows"}, "unsupported os_family")
    cloud_init = supports.get("cloud_init") is True
    if os_family == "windows":
        require(not cloud_init, "Windows manifests must not request cloud-init")
    elif not cloud_init:
        require(manifest.get("generalized") is True,
                "Linux images without cloud-init must be explicitly generalized")

    # ADR 0019: a Machine that may run with the GPU or without it. The key
    # being there is the request, so an explicit null is refused, not ignored.
    gpu_lease = spec.get("gpu_lease")
    if "gpu_lease" in spec:
        require(gpu_lease == "optional", "spec.gpu_lease must be optional or absent")
        require(device_profile == "vfio", "gpu_lease requires device_profile vfio")
        require(os_family == "linux", "gpu_lease requires a Linux image")
        require(supports.get("standard") is True,
                f"image {image_id} does not support standard guests, which gpu_lease requires")

    instance_policy = manifest.get("instance_policy")
    require(instance_policy in {"multiple", "singleton"}, "unsupported instance_policy")
    if instance_policy == "singleton":
        require(lifecycle == "permanent", "singleton images require permanent lifecycle")

    requirements = manifest.get("requires")
    require(isinstance(requirements, dict), "manifest.requires must be a mapping")
    requires_uefi = requirements.get("uefi") is True
    requires_secure_boot = requirements.get("secure_boot") is True
    requires_tpm2 = requirements.get("tpm2") is True
    require(not requires_secure_boot or requires_uefi, "Secure Boot requires UEFI")

    memory_overcommit = strict_bool(spec, "memory_overcommit", "spec")
    autostart = strict_bool(spec, "autostart", "spec")
    lg_required = manifest.get("looking_glass_host_build_required")
    if device_profile == "vfio":
        require(not memory_overcommit, "VFIO guests cannot request memory overcommit")
        require(not autostart, "VFIO guests cannot autostart; GPU trust state starts at an operator action")

        if looking_glass:
            if os_family == "windows":
                require(
                    looking_glass_mode == "windows",
                    "Windows Looking Glass requires explicit windows mode",
                )
                require(
                    isinstance(lg_required, str)
                    and LG_BUILD_RE.fullmatch(lg_required) is not None,
                    "Windows Looking Glass image needs a pinned host build",
                )
            else:
                require(
                    os_family == "linux",
                    "unsupported Looking Glass guest family",
                )
                require(
                    looking_glass_mode == "linux-experimental",
                    "Linux Looking Glass requires explicit linux-experimental mode",
                )
                lg_required = None
        else:
            require(
                looking_glass_mode is None,
                "disabled Looking Glass cannot carry a mode",
            )
            lg_required = None
    else:
        require(not looking_glass, "standard guests cannot request Looking Glass")
        require(looking_glass_mode is None,
                "standard guests cannot carry a Looking Glass mode")
        lg_required = None

    if key_vault is not None:
        require(os_family == "linux", "the key vault and its clients are Linux Machines")
    if key_vault == "vault":
        # No channel into the vault but its own vsock port: no GPU, no guest
        # agent, no clipboard; and its keys outlive a stop.
        require(device_profile == "standard", "the key vault is a standard Machine")
        require(lifecycle == "permanent", "the key vault is permanent")
        require(not qemu_guest_agent, "the key vault runs no QEMU Guest Agent")
        require(not clipboard, "the key vault has no clipboard")
        require(cloud_init, "the key vault is configured by cloud-init: nothing reaches it later")

    owner = spec.get("owner")
    purpose = spec.get("purpose")
    tags = spec.get("tags")
    require(isinstance(owner, str) and owner, "spec.owner must be non-empty")
    require(isinstance(purpose, str) and purpose, "spec.purpose must be non-empty")
    require(isinstance(tags, list) and tags and all(isinstance(tag, str) and tag for tag in tags),
            "spec.tags must be a non-empty string list")

    base_dir = store / "bases" / ("windows" if os_family == "windows" else "linux")
    base_path = base_dir / filename
    disk_dir = store / lifecycle
    disk_path = disk_dir / f"{name}.qcow2"
    seed_dir = store / "cloud-init" / name
    state_root = store / "state" / "vms"
    xml_root = store / "state" / "domains"

    return {
        "schema_version": 1,
        "name": name,
        "uuid": str(uuid.uuid5(UUID_NAMESPACE, name)),
        "mac": derive_mac(name),
        "image": image_id,
        "image_sha256": sha256,
        "image_filename": filename,
        "os_family": os_family,
        "os_variant": manifest.get("os_variant"),
        "lifecycle": lifecycle,
        "device_profile": device_profile,
        "network_profile": network,
        "key_vault": key_vault,
        "gpu_handoff_profile": gpu_handoff_profile,
        "gpu_lease": gpu_lease,
        "resource_profile": selected_resource_profile,
        "memory_request": memory_request,
        "image_min_memory_mb": manifest.get("min_memory_mb"),
        "vcpus": vcpus,
        "disk_gib": disk_gib,
        "image_virtual_size_gib": virtual_size_gib,
        "memory_overcommit": memory_overcommit,
        "autostart": autostart,
        "qemu_guest_agent": qemu_guest_agent,
        "looking_glass": looking_glass,
        "looking_glass_mode": looking_glass_mode,
        "looking_glass_host_build_required": lg_required,
        "clipboard": clipboard,
        "shared_folders": shared_folders,
        "requires_uefi": requires_uefi,
        "requires_secure_boot": requires_secure_boot,
        "requires_tpm2": requires_tpm2,
        "cloud_init": cloud_init,
        "instance_policy": instance_policy,
        "owner": owner,
        "purpose": purpose,
        "tags": tags,
        "snapshot_policy": spec.get("snapshot_policy", "none"),
        "backup_policy": spec.get("backup_policy", "none"),
        "benchmark": spec.get("benchmark"),
        "spec_path": str(spec_path),
        "manifest_path": str(manifest_path),
        "base_path": str(base_path),
        "disk_path": str(disk_path),
        "seed_dir": str(seed_dir),
        "seed_user_data": str(seed_dir / "user-data"),
        "seed_meta_data": str(seed_dir / "meta-data"),
        "seed_image": str(seed_dir / "seed.iso"),
        "nvram_path": str(store / "nvram" / f"{name}_VARS.fd"),
        "tpm_path": str(store / "tpm" / name),
        "state_path": str(state_root / f"{name}.yml"),
        "xml_path": str(xml_root / f"{name}.xml"),
        "lock_path": str(LIFECYCLE_LOCK_ROOT / f"vm-{name}.lock"),
        "registry_lock_path": str(LIFECYCLE_LOCK_ROOT / "registry.lock"),
        "capacity_lock_path": str(LIFECYCLE_LOCK_ROOT / "capacity.lock"),
        "gpu_lock_path": str(LIFECYCLE_LOCK_ROOT / "gpu.lock"),
        "qemu_identity": qemu_identity_name(name),
    }


QEMU_IDENTITY_PREFIX = "hlq-"
QEMU_IDENTITY_LIMIT = 32  # useradd's name limit


def qemu_identity_name(name: str) -> str:
    """The Machine's own QEMU user and group (ADR 0037, part 2).

    Readable for the usual Machine names; a long name keeps a prefix and an
    eight-character digest, so two long names never share an identity.
    """
    readable = QEMU_IDENTITY_PREFIX + name
    if len(readable) <= QEMU_IDENTITY_LIMIT:
        return readable
    digest = hashlib.sha256(name.encode()).hexdigest()[:8]
    keep = QEMU_IDENTITY_LIMIT - len(QEMU_IDENTITY_PREFIX) - 1 - len(digest)
    return f"{QEMU_IDENTITY_PREFIX}{name[:keep].rstrip('-')}-{digest}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--spec", required=True)
    parser.add_argument("--store", required=True)
    parser.add_argument("--resource-profiles")
    parser.add_argument("--resource-profile")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        plan = build_plan(
            Path(args.root),
            args.spec,
            Path(args.store),
            resource_profile_override=args.resource_profile,
            resource_profiles_path=(
                Path(args.resource_profiles)
                if args.resource_profiles
                else None
            ),
        )
    except PlanError as exc:
        print(f"guest plan refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(plan, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
