#!/usr/bin/env python3
"""The nested lab host's two emulated USB sticks (ADR 0046).

Run against a stand-in for virsh that keeps the running and the saved
definition apart, as libvirt does, and a temporary directory for the pool:

  1. `stick plug [N]` sends one live attach of one fixed device, the raw
     16 MiB image of stick N in the lab pool; `stick unplug [N]` sends the
     same device as a live detach; neither ever names the saved definition;
     a second plug, an unplug of an absent stick, a third stick and a lab
     host that does not run are refused before anything changes;
  2. tools/lab/hl_lab_check.py accepts a USB disk only as one of the two
     sticks, by file, target and serial together, only in a running domain
     and only once; a passed-through or redirected device stays refused;
  3. a lab host that stops and starts again has no stick, and the image it
     wrote to is used again, never made again;
  4. the image is refused when the pool, the file or libvirt's description
     of the volume is not what the tool made;
  5. the checker reads the whole definition it accepts: one domain, one
     name, one devices section, and no QEMU command-line addition, which
     could bring a USB disk the device rules never see; the lab host runs
     when a line of the listing is its name, not when a word is; an attach
     libvirt acknowledges and does not perform is not reported as done.
"""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from functools import partial
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/lab"))

import hl_lab  # noqa: E402
import hl_lab_check  # noqa: E402

DOMAIN = "hl-lab-host"
POOL = "hl-lab-pool"
DIRECTORY = "/var/lib/libvirt/images/hl-lab"
SIZE = 16 * 1024 * 1024
TARGETS = {1: "sdc", 2: "sdd"}
QEMU = "http://libvirt.org/schemas/domain/qemu/1.0"


def disk(number: int, directory: str = DIRECTORY) -> ET.Element:
    """Stick N as this contract expects it, written without the tool's help."""
    return ET.fromstring(
        '<disk type="file" device="disk">'
        '<driver name="qemu" type="raw"/>'
        f'<source file="{directory}/hl-lab-stick-{number}.raw"/>'
        f'<target dev="{TARGETS[number]}" bus="usb" removable="on"/>'
        f"<serial>HL-LAB-{number}</serial>"
        "</disk>")


def unseen_devices(directory: str = DIRECTORY) -> list[ET.Element]:
    """What a second devices section could hide from a reader of the first."""
    other = disk(1, directory)
    other.find("source").set("file", f"{directory}/other.raw")
    return [disk(1, directory), other,
            ET.fromstring('<hostdev mode="subsystem" type="usb"><source><vendor id="0x0781"/>'
                          '<product id="0x5567"/></source></hostdev>'),
            ET.fromstring('<redirdev bus="usb" type="spicevmc"/>')]


def usb_storage_arguments(tree: ET.Element, file: str) -> ET.Element:
    """A USB disk given to QEMU directly, outside every device libvirt describes."""
    block = ET.SubElement(tree, f"{{{QEMU}}}commandline")
    for value in ("-drive", f"file={file},if=none,id=stick,format=raw", "-device", "usb-storage,drive=stick"):
        ET.SubElement(block, f"{{{QEMU}}}arg", value=value)
    return block


def same(first: ET.Element, second: ET.Element) -> bool:
    return ET.canonicalize(ET.tostring(first), strip_text=True) == \
        ET.canonicalize(ET.tostring(second), strip_text=True)


class Lab(unittest.TestCase):
    """The tool's commands against a libvirt that holds two definitions."""

    def setUp(self) -> None:
        self.assertEqual(hl_lab.POOL_DIR, DIRECTORY)
        self.assertEqual(hl_lab_check.POOL_DIR, DIRECTORY + "/")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pool = Path(temp.name).resolve() / "hl-lab"
        self.pool.mkdir()
        self.image = self.pool / "hl-lab-stick-1.raw"
        self.saved = ET.fromstring(hl_lab.domain_xml(True))
        self.live = deepcopy(self.saved)
        self.live.set("id", "3")
        self.running = True
        self.paused = False
        self.pending = False
        self.ignored = False
        self.others = ["dev-01"]
        self.changes: list[str] = []
        self.sent: list[tuple[str, ET.Element]] = []
        # What libvirt says of the pool and of a volume; a test changes one field.
        self.described = {"pool_type": "dir", "pool_name": POOL, "pool_target": str(self.pool),
                          "type": "file", "name": None, "path": None, "unit": "bytes",
                          "capacity": SIZE, "format": "raw", "extra": ""}
        for replacement in (patch.object(hl_lab, "virsh", partial(hl_lab.virsh, run=self.run_virsh)),
                            patch.object(hl_lab, "POOL_DIR", str(self.pool)),
                            patch.object(hl_lab_check, "POOL_DIR", str(self.pool) + "/")):
            replacement.start()
            self.addCleanup(replacement.stop)

    def run_virsh(self, argv: list[str], **_: object) -> subprocess.CompletedProcess:
        self.assertEqual(argv[:3], ["virsh", "--connect", "qemu:///system"])
        verb, *args = argv[3:]
        out = ""
        if verb == "list":
            self.assertIn(args, (["--state-running", "--name"], ["--name"]))
            listed = self.running and not (self.paused and "--state-running" in args)
            out = "".join(name + "\n" for name in [*self.others, *([DOMAIN] if listed else [])])
        elif verb == "dumpxml":
            self.assertIn(args, ([DOMAIN], ["--inactive", DOMAIN]))
            tree = self.live if self.running and args == [DOMAIN] else self.saved
            out = ET.tostring(tree, encoding="unicode")
        elif verb == "pool-dumpxml":
            self.assertEqual(args, [POOL])
            said = self.described
            out = (f"<pool type='{said['pool_type']}'><name>{said['pool_name']}</name>"
                   f"<target><path>{said['pool_target']}</path></target></pool>")
        elif verb == "vol-create-as":
            self.changes.append(verb)
            self.assertIn(args[1], ("hl-lab-stick-1.raw", "hl-lab-stick-2.raw"))
            self.assertEqual(args, [POOL, args[1], str(SIZE), "--format", "raw"])
            with (self.pool / args[1]).open("xb") as image:
                image.truncate(SIZE)
        elif verb == "vol-dumpxml":
            self.assertEqual(args[:2], ["--pool", POOL])
            name = args[2]
            self.assertTrue((self.pool / name).is_file())
            said = self.described
            out = (f"<volume type='{said['type']}'><name>{said['name'] or name}</name>"
                   f"<capacity unit='{said['unit']}'>{said['capacity']}</capacity>"
                   f"<target><path>{said['path'] or self.pool / name}</path>"
                   f"<format type='{said['format']}'/></target>{said['extra']}</volume>")
        elif verb in ("attach-device", "detach-device"):
            self.changes.append(verb)
            # The whole argument list: the running domain and nothing saved.
            self.assertEqual(args, [DOMAIN, args[1], "--live"])
            self.assertTrue(self.running)
            device = ET.parse(args[1]).getroot()
            self.sent.append((verb, deepcopy(device)))
            devices = self.live.find("devices")
            held = [d for d in self.usb() if d.find("target").get("dev") == device.find("target").get("dev")]
            if verb == "attach-device" and self.ignored:
                pass
            elif verb == "attach-device":
                self.assertEqual(held, [])
                # What libvirt adds to a device it holds.
                device.find("source").set("index", str(len(self.usb()) + 4))
                ET.SubElement(device, "backingStore")
                ET.SubElement(device, "alias", name=f"usb-disk{len(self.usb()) + 2}")
                ET.SubElement(device, "address", type="usb", bus="0", port=str(len(self.usb()) + 2))
                devices.append(device)
            elif not self.pending:
                self.assertEqual(len(held), 1)
                devices.remove(held[0])
        elif verb == "shutdown":
            self.assertEqual(args, [DOMAIN])
            self.running = False
            self.live = deepcopy(self.saved)
        elif verb == "net-info":
            self.assertEqual(args, ["hl-lab-testbed"])
            out = "Active:         yes\n"
        elif verb == "start":
            self.assertEqual(args, [DOMAIN])
            self.running = True
            self.live = deepcopy(self.saved)
            self.live.set("id", "5")
        else:
            self.fail(f"unexpected virsh invocation {argv}")
        return subprocess.CompletedProcess(argv, 0, out, "")

    def usb(self) -> list[ET.Element]:
        return [d for d in self.live.findall("devices/disk") if d.find("target").get("bus") == "usb"]

    def command(self, *args: str, refuse: bool = False) -> str:
        before = self.changes.copy()
        saved = ET.tostring(self.saved)
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            result = hl_lab.main(list(args))
        self.assertEqual(result, 2 if refuse else 0, f"{args}: {log.getvalue()}")
        if refuse:
            self.assertEqual(self.changes, before, f"{args} was refused after a change")
        self.assertEqual(ET.tostring(self.saved), saved, f"{args} changed the saved definition")
        return log.getvalue()

    def test_identities(self) -> None:
        sticks = hl_lab_check.STICKS
        self.assertEqual(list(sticks), ["1", "2"])
        for field in ("volume", "target", "serial", "path"):
            self.assertEqual(len({getattr(stick, field) for stick in sticks.values()}), 2, field)
        taken = {t.get("dev") for t in self.saved.iter("target")}
        self.assertEqual(taken & {"sda", "sdb", "vda"}, {"sda", "sdb", "vda"})
        for number, stick in sticks.items():
            self.assertNotIn(stick.target, taken)
            self.assertTrue(same(ET.fromstring(hl_lab.stick_xml(stick)), disk(int(number), str(self.pool))))
            self.assertIs(hl_lab_check.stick_of(ET.fromstring(hl_lab.stick_xml(stick))), stick)

    def test_plug_and_unplug(self) -> None:
        self.command("stick", "plug")
        self.command("stick", "plug", "1", refuse=True)
        self.command("stick", "plug", "2")
        self.assertEqual([d.findtext("serial") for d in self.usb()], ["HL-LAB-1", "HL-LAB-2"])
        self.assertEqual([p.stat().st_size for p in sorted(self.pool.iterdir())], [SIZE, SIZE])
        self.command("stick", "unplug")
        self.assertEqual([d.findtext("serial") for d in self.usb()], ["HL-LAB-2"])
        self.command("stick", "unplug", "1", refuse=True)
        self.command("stick", "unplug", "2")
        self.assertEqual(self.usb(), [])
        self.assertEqual(self.changes, ["vol-create-as", "attach-device"] * 2 + ["detach-device"] * 2)
        # One fixed device per stick: what is attached is what is detached.
        self.assertEqual([verb for verb, _ in self.sent], ["attach-device"] * 2 + ["detach-device"] * 2)
        for (_, device), number in zip(self.sent, (1, 2, 1, 2), strict=True):
            self.assertTrue(same(device, disk(number, str(self.pool))), ET.tostring(device))

    def test_stop_and_reuse(self) -> None:
        self.command("stick", "plug")
        with self.image.open("r+b") as image:
            image.write(b"test data")
        self.command("stop")
        self.command("stick", "plug", "2", refuse=True)
        self.command("stick", "unplug", refuse=True)
        self.command("start", "--isolation-checked")
        self.assertEqual(self.usb(), [])
        self.assertEqual(self.live.findall("devices/disk/serial"), [])
        self.command("stick", "plug", "1")
        with self.image.open("rb") as image:
            self.assertEqual(image.read(9), b"test data")
        self.assertEqual(self.changes.count("vol-create-as"), 1)

    def test_pending_unplug(self) -> None:
        self.command("stick", "plug")
        self.pending = True
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(hl_lab.main(["stick", "unplug"]), 2)
        self.assertEqual(self.changes[-1], "detach-device")

    def test_ignored_plug(self) -> None:
        self.ignored = True
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(hl_lab.main(["stick", "plug"]), 2)
        self.assertEqual(self.changes[-1], "attach-device")
        self.assertEqual(self.usb(), [])

    def test_running_by_its_whole_name(self) -> None:
        # Paused, so still with a domain id, beside domains whose names hold its name.
        self.paused = True
        look_alikes = ["copy of hl-lab-host", "hl-lab-host 2", " hl-lab-host", "hl-lab-host-old"]
        for name in look_alikes:
            self.others = [name]
            for action in ("plug", "unplug"):
                self.command("stick", action, refuse=True)
        self.others = ["dev-01", *look_alikes]
        self.paused = False
        self.command("stick", "plug")
        self.command("stick", "unplug")
        self.assertEqual(self.changes, ["vol-create-as", "attach-device", "detach-device"])

    def test_arguments_and_guard(self) -> None:
        with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
            hl_lab.main(["stick", "reset"])
        self.assertEqual(exc.exception.code, 2)
        for action in ("plug", "unplug"):
            for number in ("0", "3", "01", "../disk"):
                with self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()):
                    hl_lab.main(["stick", action, number])
                self.assertEqual(exc.exception.code, 2)
        for verb in ("attach-device", "detach-device"):
            with self.assertRaises(hl_lab.Refused):
                hl_lab.virsh(verb, "dev-01", "disk.xml", "--live")
        self.assertEqual(self.changes, [])

    def test_refused_before_any_change(self) -> None:
        self.paused = True
        self.command("stick", "plug", refuse=True)
        self.paused = False
        # A stick the saved definition holds would come back at every start.
        self.saved.find("devices").append(disk(1, str(self.pool)))
        self.command("stick", "plug", "2", refuse=True)
        self.command("start", "--isolation-checked", refuse=True)
        self.saved = ET.fromstring(hl_lab.domain_xml(True))
        hostdev = ET.SubElement(self.live.find("devices"), "hostdev", mode="subsystem", type="usb")
        for action in ("plug", "unplug"):
            self.assertIn("a host device is passed through", self.command("stick", action, refuse=True))
        self.live.find("devices").remove(hostdev)
        # The running definition is the running domain's, or it is not trusted.
        del self.live.attrib["id"]
        self.command("stick", "plug", refuse=True)
        self.live.set("id", "3")
        # What the device rules do not read must not be there, saved or running.
        for tree in ("live", "saved"):
            original = getattr(self, tree)
            for extra in unseen_devices(str(self.pool)):
                changed = deepcopy(original)
                ET.SubElement(changed, "devices").append(extra)
                setattr(self, tree, changed)
                for action in ("plug", "unplug"):
                    self.command("stick", action, refuse=True)
            for file in (str(self.image), "/dev/sdb"):
                changed = deepcopy(original)
                usb_storage_arguments(changed, file)
                setattr(self, tree, changed)
                for action in ("plug", "unplug"):
                    self.command("stick", action, refuse=True)
                if tree == "saved":
                    self.command("start", "--isolation-checked", refuse=True)
            setattr(self, tree, original)
        self.command("stick", "plug")

    def test_storage(self) -> None:
        real = self.pool.rename(self.pool.with_name("elsewhere"))
        self.pool.symlink_to(real)
        self.command("stick", "plug", refuse=True)
        self.pool.unlink()
        real.rename(self.pool)
        other = self.pool / "other.raw"
        with other.open("xb") as image:
            image.truncate(SIZE)
        self.image.symlink_to(other)
        self.command("stick", "plug", refuse=True)
        self.image.unlink()
        self.image.hardlink_to(other)
        self.command("stick", "plug", refuse=True)
        other.unlink()
        # The image is now one regular file of the right size: only libvirt's word differs.
        honest = dict(self.described)
        for field, value in (("pool_type", "logical"), ("pool_name", "default"),
                             ("pool_target", str(self.pool) + "-elsewhere"),
                             ("type", "block"), ("name", "hl-lab-stick-2.raw"),
                             ("path", str(self.pool / "hl-lab-stick-2.raw")), ("path", "/dev/sdb"),
                             ("unit", "KiB"), ("capacity", SIZE + 1), ("format", "qcow2"),
                             ("extra", "<backingStore><path>/dev/sdb</path></backingStore>"),
                             ("extra", "<target><path>elsewhere</path></target>"),
                             ("extra", "<target/>"), ("extra", "<name>other</name>"),
                             ("extra", "<capacity unit='bytes'>1</capacity>")):
            with self.subTest(field=field, value=value):
                self.described = {**honest, field: value}
                self.command("stick", "plug", refuse=True)
        self.described = honest
        self.command("stick", "plug")
        self.command("stick", "unplug")
        self.image.write_bytes(b"short")
        self.command("stick", "plug", refuse=True)
        self.image.unlink()
        self.image.mkdir()
        self.command("stick", "plug", refuse=True)


class Definitions(unittest.TestCase):
    """The checker alone, on the real path of the pool."""

    def setUp(self) -> None:
        self.tree = ET.fromstring(hl_lab.domain_xml(False))
        self.devices = self.tree.find("devices")
        self.first = disk(1)
        self.devices.append(self.first)

    def refused(self, tree: ET.Element, *, live: bool, why: str = "") -> None:
        self.assertTrue(hl_lab_check.problems(tree, live=live), why)

    def test_saved(self) -> None:
        self.refused(self.tree, live=False, why="a stick in a saved definition")
        # --live is for a running domain's XML, and a saved one has no id.
        self.refused(self.tree, live=True, why="a saved definition read as a running one")
        self.tree.set("id", "8")
        self.assertEqual(hl_lab_check.problems(self.tree, live=True), [])
        self.assertEqual(hl_lab_check.problems(self.tree), ["a USB disk or a stick's image is in the saved definition"])
        self.devices.remove(self.first)
        self.assertEqual(hl_lab_check.problems(self.tree), [])

    def test_checker_cli(self) -> None:
        self.tree.set("id", "8")
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            path = str(Path(temp) / "domain.xml")
            ET.ElementTree(self.tree).write(path)
            self.assertEqual(hl_lab_check.main(["hl_lab_check.py", path]), 1)
            self.assertEqual(hl_lab_check.main(["hl_lab_check.py", "--live", path]), 0)
            for usage in ([], ["--live"], [path, "--live"], [path, path]):
                self.assertEqual(hl_lab_check.main(["hl_lab_check.py", *usage]), 2, usage)

    def test_live(self) -> None:
        self.tree.set("id", "8")
        self.devices.append(disk(2))
        self.assertEqual(hl_lab_check.problems(self.tree, live=True), [])
        for extra in (disk(1), disk(2),
                      ET.fromstring('<hostdev mode="subsystem" type="usb"><source><vendor id="0x0781"/>'
                                    '<product id="0x5567"/></source></hostdev>'),
                      ET.fromstring('<hostdev mode="subsystem" type="pci"/>'),
                      ET.fromstring('<redirdev bus="usb" type="spicevmc"/>')):
            self.devices.append(extra)
            self.refused(self.tree, live=True, why=ET.tostring(extra, encoding="unicode"))
            self.devices.remove(extra)
        self.assertEqual(hl_lab_check.problems(self.tree, live=True), [])

    def test_impostors(self) -> None:
        self.tree.set("id", "8")
        self.assertEqual(hl_lab_check.problems(self.tree, live=True), [])
        for tag, key, value in (("source", "file", DIRECTORY + "/other.raw"),
                                ("source", "file", DIRECTORY + "/hl-lab-host.qcow2"),
                                ("source", "file", DIRECTORY + "/hl-lab-stick-2.raw"),
                                ("source", "file", DIRECTORY + "/../hl-lab/hl-lab-stick-1.raw"),
                                ("source", "file", "/var/lib/libvirt/images/hl-lab-stick-1.raw"),
                                ("source", "file", "/dev/sdb"), ("source", "fdgroup", "other"),
                                ("source", "startupPolicy", "optional"),
                                ("target", "bus", "sata"), ("target", "dev", "sdd"),
                                ("target", "removable", "off"), ("driver", "name", "other"),
                                ("driver", "type", "qcow2"), (".", "device", "cdrom"),
                                (".", "device", "lun"), (".", "type", "block")):
            with self.subTest(tag=tag, key=key, value=value):
                tree = deepcopy(self.tree)
                tree.findall("devices/disk")[-1].find(tag).set(key, value)
                self.refused(tree, live=True, why=f"{tag} {key}={value}")
        for tag in ("source", "target", "serial", "driver"):
            self.first.append(deepcopy(self.first.find(tag)))
            self.refused(self.tree, live=True, why=f"a second {tag}")
            self.first.remove(self.first[-1])
        for tag in ("serial", "driver", "target", "source"):
            tree = deepcopy(self.tree)
            last = tree.findall("devices/disk")[-1]
            last.remove(last.find(tag))
            self.refused(tree, live=True, why=f"no {tag}")
        tree = deepcopy(self.tree)
        last = tree.findall("devices/disk")[-1]
        source = last.find("source")
        last.remove(source)
        ET.SubElement(last, "backingStore").append(source)
        self.refused(tree, live=True, why="the image only as a backing file")
        for serial in ("HL-LAB-2", "HL-LAB-1 ", "", None):
            self.first.find("serial").text = serial
            self.refused(self.tree, live=True, why=repr(serial))
        self.first.find("serial").text = "HL-LAB-1"
        source = self.first.find("source")
        ET.SubElement(ET.SubElement(source, "slices"), "slice", type="storage", offset="0", size="512")
        self.refused(self.tree, live=True, why="a slice")
        source.remove(source[-1])
        mirror = ET.SubElement(self.first, "mirror", file="/dev/sdb")
        self.refused(self.tree, live=True, why="a mirror")
        self.first.remove(mirror)
        ET.SubElement(ET.SubElement(self.first, "backingStore"), "source", file="/dev/sdb")
        self.refused(self.tree, live=True, why="a backing file")

    def test_qemu_additions(self) -> None:
        self.devices.remove(self.first)
        self.assertEqual(hl_lab_check.problems(self.tree), [])
        for file in (DIRECTORY + "/hl-lab-stick-1.raw", DIRECTORY + "/other.raw", "/dev/sdb"):
            tree = deepcopy(self.tree)
            usb_storage_arguments(tree, file)
            self.refused(tree, live=False, why=f"saved, QEMU arguments with {file}")
            tree.set("id", "8")
            self.refused(tree, live=True, why=f"running, QEMU arguments with {file}")
        for tag in ("override", "capabilities", "deprecation"):
            tree = deepcopy(self.tree)
            ET.SubElement(tree, f"{{{QEMU}}}{tag}")
            self.refused(tree, live=False, why=f"qemu:{tag}")
        # As libvirt writes it, with the prefix declared on the root.
        text = hl_lab.domain_xml(False)
        self.assertEqual(text.count('<domain type="kvm">'), 1)
        text = text.replace('<domain type="kvm">', f'<domain type="kvm" id="8" xmlns:qemu="{QEMU}">')
        self.assertEqual(hl_lab_check.problems(ET.fromstring(text), live=True), [])
        text = text.replace("</domain>", '<qemu:commandline><qemu:arg value="-device"/>'
                            '<qemu:arg value="usb-host,hostbus=1,hostport=2"/></qemu:commandline></domain>')
        for live in (False, True):
            self.refused(ET.fromstring(text), live=live, why="a host USB device in QEMU's own arguments")

    def test_one_domain_one_name_one_devices(self) -> None:
        self.devices.remove(self.first)
        self.tree.set("id", "8")
        for live in (False, True):
            self.assertEqual(hl_lab_check.problems(self.tree, live=live), [])
            for extra in [*unseen_devices(), None]:
                for position in (0, len(self.tree)):
                    tree = deepcopy(self.tree)
                    second = ET.Element("devices")
                    tree.insert(position, second)
                    if extra is not None:
                        second.append(deepcopy(extra))
                    why = "empty" if extra is None else ET.tostring(extra, encoding="unicode")
                    self.refused(tree, live=live, why=f"a second devices section at {position}: {why}")
            for name, position in (("hl-lab-host", 0), ("dev-01", 0), ("dev-01", len(self.tree))):
                tree = deepcopy(self.tree)
                second = ET.Element("name")
                second.text = name
                tree.insert(position, second)
                self.refused(tree, live=live, why=f"a second name {name} at {position}")
            for tag in ("domainsnapshot", "domstatus", "devices"):
                tree = deepcopy(self.tree)
                tree.tag = tag
                self.refused(tree, live=live, why=f"a {tag} document")
            wrapped = ET.Element("domstatus", id="8")
            wrapped.append(deepcopy(self.tree))
            self.refused(wrapped, live=live, why="a domain inside another document")

    def test_image_under_another_shape(self) -> None:
        """A stick's image is a stick's alone, and the USB bus carries only sticks."""
        self.tree.set("id", "8")
        self.first.find("target").attrib.update(bus="virtio", dev="vdb")
        for live in (False, True):
            self.refused(self.tree, live=live, why="the image on another bus")
        self.first.set("type", "volume")
        self.first.find("source").attrib = {"pool": POOL, "volume": "hl-lab-stick-1.raw"}
        for live in (False, True):
            self.refused(self.tree, live=live, why="the image as a volume")
        self.devices.remove(self.first)
        host = self.devices.find("disk")
        host.find("target").set("bus", "usb")
        for live in (False, True):
            self.refused(self.tree, live=live, why="the lab host's disk on the USB bus")
        host.find("target").set("bus", "virtio")
        self.assertEqual(hl_lab_check.problems(self.tree, live=True), [])


if __name__ == "__main__":
    outcome = unittest.main(exit=False).result
    if not outcome.wasSuccessful():
        sys.exit(1)
    print("Nested lab host stick contract: OK")
