# SPDX-License-Identifier: GPL-3.0-or-later
"""hardware_probe's filters over the host profile rule it shares with the installer.

The rule is files/host_profiles.py, not this file: Ansible loads every file
in filter_plugins/ by name, following any link. Each filter here opens the
rule component by component without following a link, requires one regular
file with one name, and runs those bytes, as the installer does before it
erases a disk. A substituted rule behind a link is refused before it runs.
"""
from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path
import stat
from types import ModuleType
from typing import Any

RULE = Path(__file__).absolute().parents[1] / "files" / "host_profiles.py"


# The installer's planner has these same two functions; the hardware
# contract keeps them identical.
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


def load_rule(source: bytes) -> ModuleType:
    # Execute only the bytes already checked, without a second open or a bytecode cache.
    rule = ModuleType("host_profiles")
    exec(compile(source, "host_profiles.py", "exec"), vars(rule))
    return rule


def shared_rule() -> ModuleType:
    """The rule, read afresh for each use: nothing loaded earlier is trusted."""
    try:
        return load_rule(policy_bytes(RULE))
    except OSError as error:
        raise ValueError("Redirected or unreadable host profile rule") from error


def reviewed_host_profiles(profiles: Mapping[str, Any], role_path: str) -> bool:
    """Check the original policy too. Ansible may already have merged duplicate keys.

    The bytes parsed are those of the file that was opened and checked: a
    name checked first and opened afterwards could be another file by then."""
    rule = shared_rule()
    try:
        raw = policy_bytes(Path(role_path).parents[1] / "group_vars/all/hardware.yml")
    except OSError as error:
        raise ValueError("Redirected or unreadable hardware policy") from error
    return profiles == rule.parse_profiles(raw, exported=False)


def matching_host_profiles(profiles: Mapping[str, Any], detected: Iterable[str]) -> list[str]:
    """The profiles whose complete PCI ID set is present, by the shared rule."""
    return shared_rule().matching_host_profiles(profiles, detected)


class FilterModule:
    """What Ansible looks for in a role's filter_plugins."""

    def filters(self) -> dict[str, Any]:
        return {"matching_host_profiles": matching_host_profiles, "reviewed_host_profiles": reviewed_host_profiles}
