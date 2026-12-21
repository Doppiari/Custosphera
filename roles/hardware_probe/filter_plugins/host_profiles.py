# SPDX-License-Identifier: GPL-3.0-or-later
"""Which host profile this computer is: one rule, used twice.

hardware_probe uses `matching_host_profiles` as an Ansible filter when the
platform is applied. The installer loads this same file before it touches a
disk: from a checkout, or from the copy the live medium carries. The live
system has no Ansible and no YAML parser, so only the standard library is
imported at load time, and the medium carries the profiles as JSON, which
its build exports from group_vars/all/hardware.yml.
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
import re
import stat
from typing import Any

PCI_ID = re.compile(r"[0-9a-f]{4}:[0-9a-f]{4}")


def unique_mapping(pairs: Iterable[tuple[Any, Any]]) -> dict[Any, Any]:
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ValueError("Invalid or duplicate hardware policy key")
        result[key] = value
    return result


def parse_profiles(raw: bytes, *, exported: bool) -> dict[str, dict[str, Any]]:
    """Reject duplicate keys before a decoder can silently discard either value."""
    text = raw.decode("utf-8")
    if exported:
        data = json.loads(text, object_pairs_hook=unique_mapping)
    else:
        try:
            import yaml
        except ImportError as error:
            raise ValueError("PyYAML is needed to read the host profiles") from error

        class ProfileLoader(yaml.SafeLoader):
            def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
                return unique_mapping(self.construct_pairs(node, deep=deep))

        try:
            data = yaml.load(text, Loader=ProfileLoader)
        except yaml.YAMLError as error:
            raise ValueError("The host profiles are not valid YAML") from error
    profiles = data.get("host_profiles") if isinstance(data, dict) else None
    validate_profiles(profiles)
    return profiles


def validate_profiles(profiles: Mapping[str, Any]) -> None:
    if not isinstance(profiles, Mapping) or not profiles:
        raise ValueError("No host profiles")
    for name, profile in profiles.items():
        if not isinstance(name, str) or not name or not isinstance(profile, Mapping):
            raise ValueError("Invalid host profile")
        if not isinstance(profile.get("label"), str) or not profile["label"].strip():
            raise ValueError(f"Host profile {name} has no label")
        devices = profile.get("vfio_ids")
        if "gpu_passthrough" in profile:
            if profile["gpu_passthrough"] is not False or devices != []:
                raise ValueError(f"Host profile {name} must disable passthrough and name no IDs")
        elif (not isinstance(devices, list) or len(devices) != 2 or devices[0] == devices[1]
              or not all(isinstance(item, str) and PCI_ID.fullmatch(item) for item in devices)):
            raise ValueError(f"Host profile {name} needs distinct GPU and audio PCI IDs")


def policy_bytes(path: Path) -> bytes:
    """Pin each directory while opening its child. Never follow a policy link."""
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError("Invalid policy path")
    directory = os.open(path.anchor, os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Expected one regular policy file")
        return stream.read()


def reviewed_host_profiles(profiles: Mapping[str, Any], role_path: str) -> bool:
    """Check the original policy too. Ansible may already have merged duplicate keys.

    The bytes parsed are those of the file that was opened and checked: a
    name checked first and opened afterwards could be another file by then."""
    try:
        raw = policy_bytes(Path(role_path).parents[1] / "group_vars/all/hardware.yml")
    except OSError as error:
        raise ValueError("Redirected or unreadable hardware policy") from error
    return profiles == parse_profiles(raw, exported=False)


def missing_devices(profiles: Mapping[str, Any], detected: Iterable[str]) -> dict[str, list[str]]:
    """For each profile that passes a GPU through, the devices this computer
    lacks. ADR 0052: a profile without GPU passthrough is chosen by name
    only, so it never takes part; without IDs it would match any computer."""
    validate_profiles(profiles)
    present = set(detected)
    missing = {}
    for name, profile in profiles.items():
        if "gpu_passthrough" in profile:
            continue
        missing[name] = [item for item in profile["vfio_ids"] if item not in present]
    return missing


def matching_host_profiles(profiles: Mapping[str, Any], detected: Iterable[str]) -> list[str]:
    """The profiles whose complete PCI ID set is present. One is a match;
    none, or more than one, is a computer nobody reviewed."""
    return [name for name, absent in missing_devices(profiles, detected).items() if not absent]


class FilterModule:
    """What Ansible looks for in a role's filter_plugins."""

    def filters(self) -> dict[str, Any]:
        return {"matching_host_profiles": matching_host_profiles, "reviewed_host_profiles": reviewed_host_profiles}
