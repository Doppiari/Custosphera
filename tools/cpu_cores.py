#!/usr/bin/env python3
"""Say which CPU threads share a core, as the kernel says it.

How the threads of a core are numbered is the kernel's and the firmware's
matter: six cores may be 0,6 1,7 ... or 0,1 2,3 ... The kernel gives the
lists to any account in
/sys/devices/system/cpu/cpu*/topology/thread_siblings_list, and
hyperlabctl already reads them (ADR 0050). This tool reads them with that
reader and prints one JSON document: {"cpu_cores": [[0, 4], [1, 5], ...]},
one sorted list for each core, or {"cpu_cores": null} with the reason in
one line on stderr.

The lists are an answer only when every thread the kernel lists has its
own file, every list can be read and names a thread, no thread is in two
lists, the threads named are the ones the kernel lists, and they are as
many as --threads, the count the caller made by itself. Anything else is
null, never a guess. Both are answers and exit 0.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# The caller may be root in a checkout that belongs to somebody else: read
# the reader, leave no compiled copy of it there.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "hyperlabctl"))

from hyperlabctl.hardware import cpu_cores  # noqa: E402

CPU_DIRECTORY = "sys/devices/system/cpu"
THREAD_PATTERN = re.compile(r"cpu([0-9]+)")


class Unreadable(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Unreadable(message)


def listed_threads(root: Path) -> list[int]:
    """The threads the kernel lists: one cpuN directory each."""
    base = root / CPU_DIRECTORY
    try:
        names = [entry.name for entry in base.iterdir()]
    except OSError as exc:
        raise Unreadable(f"{base} cannot be listed ({exc.strerror})") from exc
    found = [THREAD_PATTERN.fullmatch(name) for name in names]
    return sorted(int(match.group(1)) for match in found if match is not None)


def require_own_lists(root: Path, threads: list[int]) -> None:
    """Every thread says its own siblings: a sibling's word is not enough."""
    for thread in threads:
        path = root / CPU_DIRECTORY / f"cpu{thread}" / "topology/thread_siblings_list"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        require(text.strip() != "", f"thread {thread} has no thread_siblings_list that can be read")


def cores(root: Path, counted: int) -> list[list[int]]:
    threads = listed_threads(root)
    require(bool(threads), f"no CPU thread is listed under {root / CPU_DIRECTORY}")
    require_own_lists(root, threads)
    try:
        found = [list(core) for core in cpu_cores(root)]
    except ValueError as exc:
        raise Unreadable("a thread_siblings_list cannot be read as numbers") from exc
    seen: set[int] = set()
    for core in found:
        require(bool(core), "a thread_siblings_list names no thread")
        for thread in core:
            require(thread not in seen, f"thread {thread} is in two lists")
            seen.add(thread)
    strangers = sorted(seen.symmetric_difference(threads))
    require(not strangers,
            "the lists name threads that the kernel does not list, or the other way round: "
            + ", ".join(str(thread) for thread in strangers))
    require(len(seen) == counted, f"the lists name {len(seen)} threads, not the {counted} that were counted")
    return found


def positive(text: str) -> int:
    if re.fullmatch(r"[1-9][0-9]*", text) is None:
        raise argparse.ArgumentTypeError(f"not a count of threads: {text!r}")
    return int(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("/"),
                        help="the directory that holds sys/ (default: /)")
    parser.add_argument("--threads", type=positive, required=True,
                        help="the number of CPU threads the caller counted")
    args = parser.parse_args(argv)
    try:
        answer: list[list[int]] | None = cores(args.root, args.threads)
    except Unreadable as exc:
        print(f"cpu_cores: {exc}", file=sys.stderr)
        answer = None
    print(json.dumps({"cpu_cores": answer}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
