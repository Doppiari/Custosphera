#!/usr/bin/python
"""Say which installed shell files an apply would replace or remove, and write nothing.

ansible.builtin.copy in check mode gives the same answer, but starts several
modules for each file. This one reads both sides in one process. It runs on
the host it describes, beside the checkout it reads (ADR 0074).
"""
from __future__ import annotations

import grp
import os
from pathlib import Path
import pwd
import re
import stat
from typing import Any

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
module: shell_code_plan
short_description: Predict which installed files differ from their sources
description:
  - Compares files and directories as M(ansible.builtin.copy) does and changes nothing.
  - Names the files of an older release that the apply takes away.
  - Reports C(changed) when one entry differs or one such file is there. A read error fails the task.
options:
  entries:
    description: What the apply installs. A O(entries[].src) with a final slash is a directory.
    type: list
    elements: dict
    required: true
    suboptions:
      src: {description: Absolute source., type: path, required: true}
      dest: {description: Absolute destination., type: path, required: true}
      mode: {description: Octal mode of each file., type: str, required: true}
      directory_mode: {description: Octal mode of each directory., type: str}
  removed:
    description:
      - Files of an older release, by absolute path, that the apply takes away.
      - Anything but a regular file under such a name fails the task, and so does a link above it.
    type: list
    elements: path
    default: []
  owner: {description: Owner of every destination., type: str, required: true}
  group: {description: Group of every destination., type: str, required: true}
author: [Custosphera]
"""

RETURN = r"""
differs:
  description: The destinations whose entry differs, in the order of O(entries).
  returned: success
  type: list
  elements: str
removes:
  description: The paths of O(removed) that hold a file, in the same order.
  returned: success
  type: list
  elements: str
"""

MODE = re.compile(r"0[0-7]{3}")


class PlanError(Exception):
    """An entry that cannot be compared: never an answer, always a failure."""


def octal(value: Any, name: str) -> int:
    if not isinstance(value, str) or MODE.fullmatch(value) is None:
        raise PlanError(f"{name} is not a mode such as 0644: {value!r}")
    return int(value, 8)


def read(path: str) -> bytes:
    """The bytes of a regular file, never through a link in its last part."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise PlanError(f"not a regular file: {path}")
        return stream.read()


def installed(path: str) -> os.stat_result | None:
    """What is at a destination. Only a missing path is an answer."""
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def attributes_differ(info: os.stat_result, mode: int, owner: tuple[int, int]) -> bool:
    return stat.S_IMODE(info.st_mode) != mode or (info.st_uid, info.st_gid) != owner


def file_differs(src: str, dest: str, mode: int, owner: tuple[int, int]) -> bool:
    content = read(src)
    info = installed(dest)
    if info is None or not stat.S_ISREG(info.st_mode):
        return True
    return read(dest) != content or attributes_differ(info, mode, owner)


def directory_differs(src: str, dest: str, mode: int, directory_mode: int,
                      owner: tuple[int, int]) -> tuple[bool, bool]:
    """Whether the directory differs, and whether it holds a file at any depth.

    Every file is read even after a difference, so an unreadable one is always
    reported. Files only the destination has do not count.
    """
    differs = holds_file = False
    with os.scandir(src) as listing:
        children = sorted(listing, key=lambda child: child.name)
    for child in children:
        target = os.path.join(dest, child.name)
        if child.is_dir(follow_symlinks=False):
            below, filled = directory_differs(child.path, target, mode, directory_mode, owner)
            holds_file = holds_file or filled
        else:
            below = file_differs(child.path, target, mode, owner)
            holds_file = True
        differs = differs or below
    info = installed(dest)
    if info is None or not stat.S_ISDIR(info.st_mode):
        return True, holds_file
    # The copy sets the mode and owner of an existing directory only when no
    # file is below it. A difference it never repairs would refuse every apply.
    if not holds_file and attributes_differ(info, directory_mode, owner):
        differs = True
    return differs, holds_file


def entry_differs(entry: dict[str, Any], owner: tuple[int, int]) -> bool:
    src, dest = entry["src"], entry["dest"]
    if not (os.path.isabs(src) and os.path.isabs(dest)):
        raise PlanError(f"not an absolute path: {src} -> {dest}")
    if src.endswith("/") != dest.endswith("/"):
        raise PlanError(f"a directory needs a final slash on both sides: {src} -> {dest}")
    mode = octal(entry["mode"], "mode")
    if not src.endswith("/"):
        return file_differs(src, dest, mode, owner)
    src, dest = src.rstrip("/"), dest.rstrip("/")
    if not stat.S_ISDIR(os.lstat(src).st_mode):
        raise PlanError(f"not a directory: {src}")
    differs, holds_file = directory_differs(
        src, dest, mode, octal(entry["directory_mode"], "directory_mode"), owner)
    if not holds_file:
        raise PlanError(f"no file in the source directory: {src}")
    return differs


def differing(entries: list[dict[str, Any]], owner: tuple[int, int]) -> list[str]:
    """The destinations that differ; every entry is compared."""
    destinations = [os.path.normpath(entry["dest"]) for entry in entries]
    if not entries or len(set(destinations)) != len(destinations):
        raise PlanError("the list is empty or repeats a destination")
    return [entry["dest"] for entry in entries if entry_differs(entry, owner)]


def removable(path: str) -> bool:
    """Whether a file to take away is there. Anything else under its name is an error.

    The removal deletes a directory with everything in it, so what is not the
    file of an older release must stop the apply before it changes anything.
    Nor may a link at any level above it lead the removal somewhere else.
    """
    for parent in reversed(Path(path).parents):
        above = installed(str(parent))
        if above is None:
            return False
        if not stat.S_ISDIR(above.st_mode):
            raise PlanError(f"to remove, but not below a real directory: {parent}")
    info = installed(path)
    if info is not None and not stat.S_ISREG(info.st_mode):
        raise PlanError(f"to remove, but not a regular file: {path}")
    return info is not None


def removing(paths: list[str], entries: list[dict[str, Any]]) -> list[str]:
    """The files of an older release that are there; every path is checked."""
    if not all(os.path.isabs(path) and os.path.normpath(path) == path for path in paths):
        raise PlanError("a file to remove has no plain absolute path")
    if len(set(paths)) != len(paths):
        raise PlanError("a file to remove is repeated")
    if set(paths) & {os.path.normpath(entry["dest"]) for entry in entries}:
        raise PlanError("a file to remove is also installed")
    return [path for path in paths if removable(path)]


def main() -> None:
    module = AnsibleModule(
        argument_spec={
            "entries": {"type": "list", "elements": "dict", "required": True, "options": {
                "src": {"type": "path", "required": True},
                "dest": {"type": "path", "required": True},
                "mode": {"type": "str", "required": True},
                "directory_mode": {"type": "str"}}},
            "removed": {"type": "list", "elements": "path", "default": []},
            "owner": {"type": "str", "required": True},
            "group": {"type": "str", "required": True}},
        supports_check_mode=True)
    try:
        owner = (pwd.getpwnam(module.params["owner"]).pw_uid,
                 grp.getgrnam(module.params["group"]).gr_gid)
        differs = differing(module.params["entries"], owner)
        removes = removing(module.params["removed"], module.params["entries"])
    except (PlanError, OSError, KeyError) as error:
        module.fail_json(msg=f"Cannot compare the shell code with the installed files: {error}")
    module.exit_json(changed=bool(differs or removes), differs=differs, removes=removes)


if __name__ == "__main__":
    main()
