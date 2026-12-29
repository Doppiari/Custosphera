#!/usr/bin/env python3
"""Refuse a nested lab host definition that reaches real hardware (ADR 0046).

The lab host is where host-level changes are tried with root, so it must be
a VM and nothing more: no passed-through or redirected device, no shared
folder or memory, no SPICE agent channel, disks only as volumes of its own
pool, an emulated TPM 2.0, Secure Boot capable firmware, its own network
only, a CPU that can run nested Machines, and a display that listens on
loopback or a socket (the rule every Machine follows,
tools/guest_xml_contract.py). It is one domain with one name and one devices
section, and gives QEMU no argument or property of its own (no qemu:
element): those would be devices that no rule here reads.

The one exception is the tool's own two emulated USB sticks: a raw image of
the lab pool on the USB bus, with the target and the serial the tool gives
it. They exist only in the running domain, so --live accepts them and a
saved definition with one is refused.

Usage: hl_lab_check.py [--live] DOMAIN.xml   (exit 0 when it passes, 1 otherwise)
"""

from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guest_xml_contract import graphics_exposure  # noqa: E402

NAME = "hl-lab-host"
NETWORK = "hl-lab-testbed"
POOL = "hl-lab-pool"
POOL_DIR = "/var/lib/libvirt/images/hl-lab/"
# qemu:commandline and qemu:override give QEMU arguments and device properties
# that no rule below reads.
QEMU_NAMESPACE = "http://libvirt.org/schemas/domain/qemu/1.0"


class Stick(NamedTuple):
    """An emulated USB disk that tools/lab/hl_lab.py plugs into the running lab host."""

    volume: str
    target: str
    serial: str

    @property
    def path(self) -> str:
        return POOL_DIR + self.volume


# sda and sdb are the installation discs.
STICKS = {
    "1": Stick("hl-lab-stick-1.raw", "sdc", "HL-LAB-1"),
    "2": Stick("hl-lab-stick-2.raw", "sdd", "HL-LAB-2"),
}


def stick_of(disk: ET.Element) -> Stick | None:
    """The stick this disk is: its file, target and serial together, and no other file."""
    # A backing chain, a mirror or a data store would bring a second source.
    sources = disk.findall(".//source")
    targets = disk.findall("./target")
    if len(sources) != 1 or sources != disk.findall("./source") or len(targets) != 1 \
            or disk.find("./mirror") is not None:
        return None
    source, target = sources[0], targets[0]
    # libvirt adds the index of the file it opened; nothing else may qualify the source.
    if (disk.get("type"), disk.get("device")) != ("file", "disk") \
            or not source.attrib.keys() <= {"file", "index"} \
            or any(child.tag != "seclabel" for child in source) \
            or (target.get("bus"), target.get("removable")) != ("usb", "on") \
            or [(d.get("name"), d.get("type")) for d in disk.findall("./driver")] != [("qemu", "raw")]:
        return None
    serials = [node.text for node in disk.findall("./serial")]
    for stick in STICKS.values():
        if source.get("file") == stick.path and target.get("dev") == stick.target \
                and serials == [stick.serial]:
            return stick
    return None


def concerns_a_stick(disk: ET.Element) -> bool:
    """On the USB bus, or naming a stick's image in any way: only a stick may be either."""
    if any(target.get("bus") == "usb" for target in disk.iter("target")):
        return True
    images = {stick.volume for stick in STICKS.values()}
    return any(os.path.basename(value) in images
               for source in disk.iter("source") for value in source.attrib.values())


def secure_boot_firmware(root: ET.Element) -> bool:
    os_node = root.find("./os")
    if os_node is None:
        return False
    loader = os_node.find("./loader")
    if loader is not None and loader.get("secure") == "yes":
        return True
    feature = os_node.find("./firmware/feature[@name='secure-boot']")
    return os_node.get("firmware") == "efi" and feature is not None and feature.get("enabled") == "yes"


def problems(root: ET.Element, *, live: bool = False) -> list[str]:
    """live: the XML is the running domain's, the only place a stick may be."""
    if root.tag != "domain":
        return ["the document is not a domain definition"]
    found = []
    if live and not root.get("id", "").isdecimal():
        found.append("the definition is not a running domain's: it has no domain id")
    if [node.text for node in root.findall("./name")] != [NAME]:
        found.append(f"the domain is not named {NAME}, once")
    if any(node.tag.startswith(f"{{{QEMU_NAMESPACE}}}") for node in root.iter()):
        found.append("QEMU is given arguments or properties outside the device rules (a qemu: element)")
    # Every rule below reads one devices section; a second one would go unread.
    sections = root.findall("./devices")
    if len(sections) != 1:
        return found + [f"the domain has {len(sections)} devices sections, not one"]
    devices = sections[0]
    for tag, why in (("hostdev", "a host device is passed through"),
                     ("redirdev", "USB is redirected"),
                     ("filesystem", "a host folder is shared"),
                     ("smartcard", "a smartcard is passed"),
                     ("shmem", "host memory is shared")):
        if devices.find(tag) is not None:
            found.append(why)
    for channel in devices.findall("./channel"):
        if channel.get("type") == "spicevmc":
            found.append("a SPICE agent channel is present")
    plugged = []
    for disk in devices.findall("./disk"):
        source = disk.find("./source")
        if concerns_a_stick(disk):
            stick = stick_of(disk)
            if not live:
                found.append("a USB disk or a stick's image is in the saved definition")
            elif stick is None:
                found.append("a disk on the USB bus or on a stick's image is not one of the "
                             "lab's sticks (file, target and serial together)")
            elif stick in plugged:
                found.append(f"the stick {stick.serial} is attached twice")
            else:
                plugged.append(stick)
        elif disk.get("type") == "volume":
            if source is None or source.get("pool") != POOL or not str(source.get("volume", "")).startswith("hl-lab-"):
                found.append(f"a disk is not a volume of {POOL}")
        elif disk.get("type") == "file":
            # libvirt may resolve a volume to its file in the live definition.
            if source is None or not str(source.get("file", "")).startswith(POOL_DIR):
                found.append(f"a disk file lies outside {POOL_DIR}")
        else:
            found.append("a disk is neither a lab volume nor a file in the lab pool (a real block device?)")
    for controller in devices.findall("./controller[@type='usb']"):
        if controller.get("model") not in (None, "qemu-xhci", "none"):
            found.append("an unexpected USB controller model")
    interfaces = devices.findall("./interface")
    if len(interfaces) != 1 or interfaces[0].get("type") != "network" \
            or interfaces[0].find("./source") is None \
            or interfaces[0].find("./source").get("network") != NETWORK:
        found.append(f"the only network must be {NETWORK}")
    tpms = devices.findall("./tpm")
    if len(tpms) != 1 or tpms[0].find("./backend") is None \
            or tpms[0].find("./backend").get("type") != "emulator" \
            or tpms[0].find("./backend").get("version") != "2.0":
        found.append("the TPM must be one emulated TPM 2.0")
    if not secure_boot_firmware(root):
        found.append("the firmware is not Secure Boot capable")
    cpu = root.find("./cpu")
    if cpu is None or cpu.get("mode") != "host-passthrough":
        found.append("the CPU is not host-passthrough, so nested KVM would not work")
    found += graphics_exposure(root)
    return found


def main(argv: list[str]) -> int:
    live = argv[1:2] == ["--live"]
    paths = argv[2:] if live else argv[1:]
    if len(paths) != 1:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    try:
        root = ET.parse(paths[0]).getroot()
    except (OSError, ET.ParseError) as exc:
        print(f"lab host definition cannot be read: {exc}", file=sys.stderr)
        return 2
    found = problems(root, live=live)
    if found:
        print("lab host definition refused:", file=sys.stderr)
        for problem in found:
            print(f"- {problem}", file=sys.stderr)
        return 1
    print("lab host definition: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
