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
from collections.abc import Iterable, Mapping
from pathlib import Path
import re
from typing import Any

PCI_ID = re.compile(r"[0-9a-f]{4}:[0-9a-f]{4}")


def read_profiles(path: Path) -> dict[str, dict[str, Any]]:
    """`host_profiles` from hardware.yml or its JSON export. Raises
    ValueError or OSError: a file that cannot be trusted names no computer."""
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix == ".json":
        data = json.loads(text)
    else:
        try:
            import yaml
        except ImportError as error:
            raise ValueError("PyYAML is needed to read the host profiles") from error
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise ValueError("The host profiles are not valid YAML") from error
    profiles = data.get("host_profiles") if isinstance(data, dict) else None
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("No host profiles")
    for name, profile in profiles.items():
        if not isinstance(profile, dict) or not isinstance(profile.get("label"), str):
            raise ValueError(f"Host profile {name} has no label")
        devices = profile.get("vfio_ids")
        if not isinstance(devices, list) or not all(
                isinstance(item, str) and PCI_ID.fullmatch(item) for item in devices):
            raise ValueError(f"Host profile {name} has no valid PCI IDs")
    return profiles


def missing_devices(profiles: Mapping[str, Any], detected: Iterable[str]) -> dict[str, list[str]]:
    """For each profile that passes a GPU through, the devices this computer
    lacks. ADR 0052: a profile without GPU passthrough is chosen by name
    only, so it never takes part; without IDs it would match any computer."""
    present = set(detected)
    missing = {}
    for name, profile in profiles.items():
        if "gpu_passthrough" in profile:
            continue
        if not profile["vfio_ids"]:
            raise ValueError(f"Host profile {name} names no VFIO IDs")
        missing[name] = [item for item in profile["vfio_ids"] if item not in present]
    return missing


def matching_host_profiles(profiles: Mapping[str, Any], detected: Iterable[str]) -> list[str]:
    """The profiles whose complete PCI ID set is present. One is a match;
    none, or more than one, is a computer nobody reviewed."""
    return [name for name, absent in missing_devices(profiles, detected).items() if not absent]


class FilterModule:
    """What Ansible looks for in a role's filter_plugins."""

    def filters(self) -> dict[str, Any]:
        return {"matching_host_profiles": matching_host_profiles}
