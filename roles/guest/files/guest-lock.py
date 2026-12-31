#!/usr/bin/env python3
"""Take one guest lifecycle lock, or say who is in the way.

A lock is an empty directory below a directory of /run that only root can
write (tools/guest_plan.py names the paths). One mkdir takes it, so two
operations never both hold it, and the role's rmdir gives it back. /run is
emptied by every boot: a lock lives no longer than the boot that took it, and
nothing here ever removes or replaces one.
"""
from __future__ import annotations

import argparse
import os
import stat
import sys
import time
from pathlib import Path


class LockRefused(ValueError):
    """The lock is held, or what stands in its place is not one."""


def open_root(root: Path, create: bool) -> int | None:
    """A descriptor of the locks' directory, None when it is missing and not wanted."""
    if create:
        try:
            os.mkdir(root, 0o700)
        except FileExistsError:
            pass
    try:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        if create:
            raise
        return None
    info = os.fstat(descriptor)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        os.close(descriptor)
        raise LockRefused(f"{root} belongs to another account or others can write it; "
                          "no lock in it can be trusted. Inspect it")
    return descriptor


def age(seconds: float) -> str:
    """Whole hours, minutes and seconds; a clock set back reads 0 s."""
    minutes, rest = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return " ".join([f"{hours} h"] * bool(hours) + [f"{minutes} min"] * bool(hours or minutes) + [f"{rest} s"])


def refusal(path: Path, root: int) -> LockRefused:
    info = os.stat(path.name, dir_fd=root, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        return LockRefused(f"{path} is not a lock: something that is not a directory was put in its place. "
                           "Find out what made it before removing it")
    inside = os.open(path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root)
    try:
        filled = bool(os.listdir(inside))
    finally:
        os.close(inside)
    if filled:
        return LockRefused(f"{path} is not a lock: a lock is an empty directory and this one holds something. "
                           "Find out what made it before removing it")
    return LockRefused(
        f"{path} was taken {age(time.time() - info.st_mtime)} ago, in this boot. Another managed operation may "
        "still be running: wait for it and retry. If none is running, the one that took it was killed: "
        f"release it with: sudo rmdir {path} (a reboot clears it too)")


def check(path: Path) -> None:
    """Refuse a held lock without writing anything."""
    root = open_root(path.parent, create=False)
    if root is None:
        return
    try:
        raise refusal(path, root)
    except FileNotFoundError:
        return
    finally:
        os.close(root)


def acquire(path: Path) -> None:
    root = open_root(path.parent, create=True)
    assert root is not None
    try:
        os.mkdir(path.name, 0o700, dir_fd=root)
    except FileExistsError:
        try:
            raise refusal(path, root) from None
        except FileNotFoundError:
            raise LockRefused(f"{path} was released just now. Retry") from None
    finally:
        os.close(root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("verb", choices=("acquire", "check"))
    parser.add_argument("--lock", required=True)
    args = parser.parse_args()
    path = Path(args.lock)
    try:
        if not path.is_absolute() or not path.name or os.path.normpath(args.lock) != args.lock:
            raise LockRefused(f"a lock path must be absolute and normalized: {args.lock}")
        (acquire if args.verb == "acquire" else check)(path)
    except (LockRefused, OSError) as exc:
        print(f"guest lock refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
