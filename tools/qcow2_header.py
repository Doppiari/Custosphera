#!/usr/bin/env python3
"""Check qcow2 file references without opening any of them."""
from __future__ import annotations

import argparse
import json
import os
import stat
import struct
from pathlib import Path

# QEMU qcow2 specification, Header and Header extensions. All offsets are
# within the first cluster. QEMU supports clusters from 512 B to 2 MiB.
CORRUPT = 1 << 1
EXTERNAL_DATA = 1 << 2
KNOWN_INCOMPATIBLE = 0x1f  # dirty, corrupt, external data, compression, extended L2
RAW_EXTERNAL_DATA = 1 << 1  # autoclear features
BACKING_FORMAT = 0xe2792aca
DATA_FILE = 0x44415441


class HeaderError(ValueError):
    """The disk cannot be opened under the planned qcow2 policy."""


def first_cluster(path: Path) -> bytes:
    if path.parent.resolve(strict=True) != path.absolute().parent:
        raise HeaderError("redirected disk path")
    # O_NONBLOCK prevents a FIFO from blocking before fstat can refuse it.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise HeaderError("expected a regular file")
        prefix = os.read(fd, 104)
        if len(prefix) != 104:
            raise HeaderError("truncated qcow2 header")
        bits = struct.unpack_from(">I", prefix, 20)[0]
        if not 9 <= bits <= 21:
            raise HeaderError("invalid qcow2 cluster size")
        size = 1 << bits
        cluster = prefix + os.read(fd, size - len(prefix))
        if len(cluster) != size:
            raise HeaderError("truncated first qcow2 cluster")
        return cluster
    finally:
        os.close(fd)


def check_extensions(cluster: bytes, start: int, end: int, backed: bool) -> None:
    seen: set[int] = set()
    while start + 8 <= end:
        kind, length = struct.unpack_from(">II", cluster, start)
        start += 8
        if kind == 0:
            if length:
                raise HeaderError("invalid extension terminator")
            if backed and BACKING_FORMAT not in seen:
                raise HeaderError("missing qcow2 backing format")
            return
        if kind in seen:
            raise HeaderError("duplicate qcow2 extension")
        seen.add(kind)
        if kind == DATA_FILE:
            raise HeaderError("external data file name")
        if kind == BACKING_FORMAT and (not backed or cluster[start:start + length] != b"qcow2"):
            raise HeaderError("unexpected backing format")
        start += (length + 7) & ~7
    raise HeaderError("unterminated or overlapping qcow2 extensions")


def gate(path: Path | str, expected_backing: Path | str | None = None) -> None:
    """Compare the literal stored name with the plan. Never resolve a backing."""
    try:
        cluster = first_cluster(Path(path))
    except OSError as exc:
        raise HeaderError(f"cannot read disk header: {exc}") from exc
    magic, version, offset, length = struct.unpack_from(">4sIQI", cluster)
    if magic != b"QFI\xfb" or version not in (2, 3):
        raise HeaderError("expected qcow2 version 2 or 3")
    header_size = 72
    if version == 3:
        incompatible, _, autoclear, _, header_size = struct.unpack_from(">QQQII", cluster, 72)
        if incompatible & ~KNOWN_INCOMPATIBLE:
            raise HeaderError("unknown incompatible qcow2 feature")
        if incompatible & CORRUPT:
            raise HeaderError("corrupt qcow2 image")
        if incompatible & EXTERNAL_DATA or autoclear & RAW_EXTERNAL_DATA:
            raise HeaderError("external data file")
        if header_size < 104 or header_size % 8:
            raise HeaderError("invalid qcow2 header length")

    if expected_backing is None:
        if offset or length:
            raise HeaderError("unexpected backing file")
    else:
        expected = os.fsencode(expected_backing)
        if not expected.startswith(b"/") or b"\0" in expected:
            raise HeaderError("expected an absolute backing path")
        if not (header_size <= offset and 1 <= length <= 1023 and offset + length <= len(cluster)):
            raise HeaderError("missing or invalid backing file name")
        if cluster[offset:offset + length] != expected:
            raise HeaderError("backing file differs from plan")
    check_extensions(cluster, header_size, offset or len(cluster), bool(offset))


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise HeaderError(message)


def main() -> int:
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--path", required=True, action="append")
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--expected-backing", action="append", default=[])
    policy.add_argument("--standalone", action="count", default=0)
    try:
        args = parser.parse_args()
        if len(args.path) != 1 or len(args.expected_backing) > 1 or args.standalone > 1:
            raise HeaderError("duplicate disk or backing policy")
        gate(args.path[0], args.expected_backing[0] if args.expected_backing else None)
    except HeaderError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    print(json.dumps({"ok": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
