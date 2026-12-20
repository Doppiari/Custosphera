#!/usr/bin/env python3
"""Check qcow2 references before an offline disk tool can follow them."""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/qcow2_header.py"
sys.path.insert(0, str(TOOL.parent))


def create_qcow2(path: Path, *options: str) -> None:
    """Only build new, empty test images inside a temporary workspace."""
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", *options, str(path), "1G"],
                   check=True, timeout=5)


class HeaderContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.base = cls.root / "base.qcow2"
        cls.overlay = cls.root / "overlay.qcow2"
        cls.external = cls.root / "external.qcow2"
        cls.raw = cls.root / "external-raw.qcow2"
        create_qcow2(cls.base)
        create_qcow2(cls.overlay, "-b", str(cls.base), "-F", "qcow2")
        create_qcow2(cls.external, "-o", f"data_file={cls.root}/data")
        create_qcow2(cls.raw, "-o", f"data_file={cls.root}/flat,data_file_raw=on")

    def cli(self, path: Path, *options: str, ok: bool = False) -> None:
        result = subprocess.run([sys.executable, str(TOOL), "--path", str(path), *options],
                                text=True, capture_output=True, timeout=1, check=False)
        self.assertEqual(result.returncode, 0 if ok else 2, (path, result.stdout, result.stderr))
        self.assertIs(json.loads(result.stdout)["ok"], ok)

    def test_allowed(self) -> None:
        self.cli(self.base, ok=True)
        self.cli(self.overlay, "--expected-backing", str(self.base), ok=True)
        legacy = self.root / "legacy"
        create_qcow2(legacy, "-o", "compat=0.10")
        self.cli(legacy, "--standalone", ok=True)
        extended = self.root / "extended"
        create_qcow2(extended, "-o", "extended_l2=on")
        self.cli(extended, ok=True)
        lazy = self.root / "lazy"
        create_qcow2(lazy, "-o", "lazy_refcounts=on")
        with lazy.open("r+b") as handle:
            handle.seek(72)
            handle.write(struct.pack(">Q", 1))
        self.cli(lazy, ok=True)

    def test_one_regular_open(self) -> None:
        import qcow2_header

        with patch.object(os, "open", wraps=os.open) as opened, patch("builtins.open") as other:
            qcow2_header.gate(self.overlay, self.base)
        other.assert_not_called()
        opened.assert_called_once()
        path, flags = opened.call_args.args[:2]
        self.assertEqual(Path(path), self.overlay)
        self.assertEqual(flags & os.O_ACCMODE, os.O_RDONLY)
        self.assertTrue(flags & os.O_NOFOLLOW)
        self.assertTrue(flags & os.O_NONBLOCK)

    def test_refused_inputs(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.base)
        directory = self.root / "redirect"
        directory.symlink_to(self.root)
        fifo = self.root / "pipe"
        os.mkfifo(fifo)
        for path in (self.external, self.raw, self.root / "missing", link,
                     directory / self.base.name, fifo, self.root):
            with self.subTest(path=path):
                self.cli(path)
        self.cli(self.base, "--path", str(self.base))
        self.cli(self.base, "--expected-backing", str(self.base))
        self.cli(self.overlay, "--expected-backing", "wrong", "--expected-backing", str(self.base))
        self.cli(self.overlay, "--standalone", "--expected-backing", str(self.base))

    def test_non_regular_descriptor(self) -> None:
        import qcow2_header

        with patch.object(os, "fstat", return_value=self.root.stat()), self.assertRaises(
            qcow2_header.HeaderError
        ):
            qcow2_header.gate(self.base)

    def test_header_fields(self) -> None:
        data = self.base.read_bytes()
        header_size = struct.unpack_from(">I", data, 100)[0]
        cluster = 1 << struct.unpack_from(">I", data, 20)[0]
        # The DATA extension must fail even without the bit, and vice versa.
        padded = struct.pack(">II", 123, 1) + b"x" + bytes(7)
        end = bytes(8)
        for label, offset, change in (
            ("magic", 0, b"raw!"),
            ("version", 4, struct.pack(">I", 4)),
            ("small cluster", 20, struct.pack(">I", 8)),
            ("large cluster", 20, struct.pack(">I", 32)),
            ("corrupt", 72, struct.pack(">Q", 2)),
            ("external bit only", 72, struct.pack(">Q", 4)),
            ("reserved bit", 72, struct.pack(">Q", 32)),
            ("unknown incompatible", 72, struct.pack(">Q", 1 << 63)),
            ("raw external", 88, struct.pack(">Q", 2)),
            ("short header", 100, struct.pack(">I", 96)),
            ("unaligned header", 100, struct.pack(">I", 105)),
            ("oversized header", 100, struct.pack(">I", cluster + 8)),
            ("DATA only", header_size, padded + b"DATA" + struct.pack(">I", 1) + b"x" + bytes(7) + end),
            ("duplicate", header_size, padded * 2 + end),
            ("overrun", header_size, struct.pack(">II", 123, 0xffffffff)),
            ("bad terminator", header_size, struct.pack(">II", 0, 8)),
        ):
            with self.subTest(label=label):
                path = self.root / label
                path.write_bytes(data[:offset] + change + data[offset + len(change):])
                self.cli(path)
        truncated = self.root / "truncated"
        for length in (0, 72, header_size + 7, cluster - 1):
            with self.subTest(length=length):
                truncated.write_bytes(data[:length])
                self.cli(truncated)

    def test_backing(self) -> None:
        self.cli(self.overlay)
        fifo = self.root / "backing-fifo"
        os.mkfifo(fifo)
        data = bytearray(self.overlay.read_bytes())
        offset, size = struct.unpack_from(">QI", data, 8)
        self.assertEqual(data[offset:offset + size], bytes(self.base))
        disk = self.root / "changed"
        for name in (bytes(fifo), b"json:{}", b"/other", bytes(self.base) + b"\0other",
                     bytes(self.base.parent) + b"/./" + bytes(self.base.name, "utf-8")):
            with self.subTest(name=name):
                changed = data.copy()
                struct.pack_into(">I", changed, 16, len(name))
                changed[offset:offset + len(name)] = name
                disk.write_bytes(changed)
                self.cli(disk, "--expected-backing", str(self.base))
        for position, length in ((8, size), (offset, 0), (1 << 40, size), (offset, 1024)):
            with self.subTest(position=position, length=length):
                changed = data.copy()
                struct.pack_into(">QI", changed, 8, position, length)
                disk.write_bytes(changed)
                self.cli(disk, "--expected-backing", str(self.base))
        backing_format = struct.pack(">II", 0xe2792aca, 5) + b"qcow2"
        self.assertIn(backing_format, data)
        for value in (backing_format[:-5] + b"other", b"skip" + backing_format[4:]):
            disk.write_bytes(data.replace(backing_format, value, 1))
            self.cli(disk, "--expected-backing", str(self.base))
        # A matching name is compared as bytes, never opened or resolved.
        base = self.root / "removed"
        overlay = self.root / "detached"
        create_qcow2(overlay, "-u", "-b", str(base), "-F", "qcow2")
        self.cli(overlay, "--expected-backing", str(base), ok=True)


if __name__ == "__main__":
    unittest.main()
