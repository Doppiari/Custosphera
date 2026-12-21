#!/usr/bin/env python3
"""Check qcow2 references before an offline disk tool can follow them."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import yaml
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/qcow2_header.py"
sys.path.insert(0, str(TOOL.parent))


def create_qcow2(path: Path, *options: str, size_gib: int = 1) -> None:
    """Only build new, empty test images inside a temporary workspace."""
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", *options, str(path), f"{size_gib}G"],
                   check=True, timeout=5)


class DiskFixtures(unittest.TestCase):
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


class HeaderContract(DiskFixtures):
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


class CallerContract(DiskFixtures):
    def test_image(self) -> None:
        import image_inspect

        with patch.object(image_inspect, "run") as run:
            with self.assertRaises(image_inspect.InspectError):
                image_inspect.inspect(self.raw, "qemu-img", "qcow2", 1)
            with self.assertRaises(image_inspect.InspectError):
                image_inspect.inspect(self.base, "qemu-img", "raw", 1)
            run.assert_not_called()
            for value in (None, "", False):
                info = {"format": "qcow2", "virtual-size": 1 << 30, "backing-filename": value}
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(info))
                with self.subTest(value=value), self.assertRaises(image_inspect.InspectError):
                    image_inspect.inspect(self.base, "qemu-img", "qcow2", 1)

    def test_service(self) -> None:
        import service_backup_guard as backup

        receipt = self.root / "receipt.yml"
        receipt.write_text("{}")
        with patch.object(backup.subprocess, "run") as run:
            with self.assertRaises(backup.BackupError):
                backup.verify({}, receipt, self.external, "qemu-img")
            run.assert_not_called()
            info = {"format": "qcow2", "virtual-size": 1 << 30, "backing-filename": None}
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(info), "")
            with self.assertRaisesRegex(backup.BackupError, "backing file"):
                backup.verify({}, receipt, self.base, "qemu-img")

    def test_workbench(self) -> None:
        import workbench

        repo = self.root / "repo"
        images = repo / "images"
        images.mkdir(parents=True)
        args = argparse.Namespace(root=self.root / "workbench", repo=repo, store=self.root,
                                  domain="candidate", image_id="capture", base_image="base",
                                  profile="dev", by="operator")
        base = self.root / "bases/linux/base.qcow2"
        base.parent.mkdir(parents=True)
        manifest = images / "base.yml"
        manifest.write_text("{}")
        workbench.cmd_adopt(args)
        args.image_id = "derived"
        (images / "derived.yml").write_text(yaml.safe_dump({
            "status": "not-built", "source_type": "local", "id": "derived",
            "derive": {"base": "base", "install": ["qemu-guest-agent"]},
        }))

        def convert(argv: list[str], **kwargs: object) -> None:
            self.assertEqual(argv[:2], ["qemu-img", "convert"], argv)
            shutil.copyfile(self.raw, argv[-1])

        for command in (workbench.cmd_seal, workbench.cmd_derive):
            for bad_source in (True, False):
                # Even a matching manifest digest cannot authorize an external file.
                shutil.copyfile(self.external if bad_source else self.base, base)
                manifest.write_text(yaml.safe_dump({
                    "filename": base.name, "status": "sealed",
                    "sha256": hashlib.sha256(base.read_bytes()).hexdigest(),
                }))
                with (
                    self.subTest(command=command.__name__, bad_source=bad_source),
                    patch.object(workbench, "checkout_provenance", return_value={}),
                    patch.object(workbench, "domain_disk", return_value=base),
                    patch.object(workbench, "run", side_effect=convert) as run,
                ):
                    with self.assertRaisesRegex(workbench.WorkbenchError, "external data"):
                        command(args)
                    self.assertEqual(run.call_count, 0 if bad_source else 1)
                    self.assertFalse(any((args.root / "staging").glob("*")))

    def test_python_formats(self) -> None:
        for tool, executable, count in (("image_inspect", "qemu_img", 2),
                                        ("service_backup_guard", "binary", 2),
                                        ("workbench", "qemu-img", 6)):
            tree = ast.parse((TOOL.parent / f"{tool}.py").read_text())
            commands = []
            for node in ast.walk(tree):
                if not isinstance(node, ast.List) or not node.elts:
                    continue
                args = [arg.value if isinstance(arg, ast.Constant) else ast.unparse(arg)
                        for arg in node.elts]
                if args[0] == "guestfish":
                    self.assertLess(args.index("--format=qcow2"), args.index("-a"))
                if args[0] != executable:
                    continue
                commands.append(args[1])
                with self.subTest(tool=tool, argv=args):
                    self.assertEqual(args.count("-f"), 1)
                    self.assertEqual(args[args.index("-f") + 1],
                                     "expected_format" if tool == "image_inspect" else "qcow2")
            self.assertEqual(len(commands), count, tool)


def task_groups(tasks: list[dict]) -> Iterator[list[dict]]:
    yield tasks
    for task in tasks:
        for branch in ("block", "rescue", "always"):
            if branch in task:
                yield from task_groups(task[branch])


def argv(task: dict) -> list[str]:
    return task.get("ansible.builtin.command", {}).get("argv", [])


class RoleContract(unittest.TestCase):
    def test_defaults(self) -> None:
        for role in ("guest", "service_registry", "image_factory", "workbench"):
            with self.subTest(role=role):
                defaults = yaml.safe_load((ROOT / "roles" / role / "defaults/main.yml").read_text())
                self.assertEqual(defaults[f"{role}_qcow2_header_tool"],
                                 "{{ " + role + "_repository_root }}/tools/qcow2_header.py")

    def test_disk_commands(self) -> None:
        for role, name, operations in (
            ("guest", "validate", ["info"]),
            ("guest", "resize", ["info", "resize", "info"]),
            ("guest", "verify-base", ["info"]),
            ("guest", "create", ["create", "resize", "convert", "resize", "check"]),
            ("service_registry", "backup", ["convert", "check", "info"]),
            ("service_registry", "restore", ["convert", "check", "check", "info"]),
        ):
            tasks = yaml.safe_load((ROOT / "roles" / role / "tasks" / f"{name}.yml").read_text())
            found = []
            for group in task_groups(tasks):
                for index, task in enumerate(group):
                    command = argv(task)
                    if not command or command[0] != "{{ " + role + "_qemu_img_bin }}":
                        continue
                    found.append(command[1])
                    with self.subTest(name=name, task=task["name"]):
                        self.assertEqual(command.count("-f"), 1, command)
                        self.assertEqual(command[command.index("-f") + 1], "qcow2")
                        if "-b" in command or "-B" in command:
                            self.assertEqual(command.count("-F"), 1)
                            self.assertEqual(command[command.index("-F") + 1], "qcow2")
                    if name in ("validate", "resize"):
                        with self.subTest(name=name, gate=task["name"]):
                            self.check_guest_gate(group, index, name)
                    if role == "service_registry" and command[1] in ("convert", "check"):
                        with self.subTest(name=name, gate=task["name"]):
                            self.assertGreater(index, 0)
                            source = command[-2] if command[1] == "convert" else command[-1]
                            self.check_gate(group[index - 1], role, source, task.get("when"))
            self.assertEqual(found, operations, name)

    def check_gate(self, gate: dict, role: str, source: str, when: str | list | None) -> None:
        expected = ["{{ " + role + "_python_bin }}", "{{ " + role + "_qcow2_header_tool }}",
                    "--path", source]
        self.assertEqual(argv(gate)[:4], expected, gate["name"])
        if role == "service_registry":
            self.assertEqual(argv(gate), expected)
        self.assertEqual(gate.get("when"), when)
        self.assertIs(gate.get("changed_when"), False)
        self.assertIs(gate.get("check_mode"), False)
        self.assertNotIn("failed_when", gate)
        self.assertNotIn("ignore_errors", gate)

    def check_guest_gate(self, group: list[dict], index: int, name: str) -> None:
        self.assertGreaterEqual(index, 2 if name == "validate" else 1)
        task = group[index]
        disk = argv(task)[-2 if argv(task)[1] == "resize" else -1]
        self.assertEqual(disk, "{{ guest_plan.disk_path }}")
        gate = group[index - 1]
        self.check_gate(gate, "guest", disk, task.get("when"))
        self.assertEqual(len(argv(gate)), 5)
        template = Environment(undefined=StrictUndefined).from_string(argv(gate)[4])
        for lifecycle, expected in (("permanent", "--standalone"),
                                    ("disposable", "--expected-backing=/planned/base")):
            plan = {"lifecycle": lifecycle, "base_path": "/planned/base"}
            self.assertEqual(template.render(guest_plan=plan), expected)
        if name == "validate":
            self.assertEqual(gate["when"], "guest_domain_state == 'shut off'")
            base = group[index - 2]
            self.check_gate(base, "guest", "{{ guest_plan.base_path }}",
                            [gate["when"], "guest_plan.lifecycle == 'disposable'"])
            self.assertEqual(len(argv(base)), 4)


if __name__ == "__main__":
    unittest.main()
