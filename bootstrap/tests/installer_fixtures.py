# SPDX-License-Identifier: GPL-3.0-or-later
"""A disposable computer for the installer's tests: a sysfs and procfs tree
the planner reads the way it reads the real ones, and the disks lsblk would
report."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import installation_plan as planning  # noqa: E402

GB = 10 ** 9
FLAG = "custosphera.unsupported=test"
# What each laptop answers on its PCI bus, as vendor:device. These are the
# fixtures' own facts; the installer must find the same IDs in the profiles.
NITRO = ("8086:9bc4", "8086:1901", "10de:2520", "10de:228e")
PREDATOR = ("8086:9bc4", "10de:249d", "10de:228b")
VIRTUAL_MACHINE = ("8086:29c0", "1af4:1050", "1af4:1041")
# No real computer has these: a test that slipped through would find nothing.
DISK, OTHER_DISK, STICK = "/dev/fixture0", "/dev/fixture1", "/dev/fixture2"


def disk(path=DISK, size=512 * GB, *, layout=False, removable=False, transport="nvme"):
    node = {"type": "disk", "path": path, "tran": transport, "size": size, "ro": False, "rm": removable, "mountpoints": [None]}
    if layout:
        node.update(pttype="gpt", children=[{"type": "part", "path": f"{path}p1", "start": 2048,
                                             "size": GB, "fstype": "ntfs", "mountpoints": [None]}])
    return node


def write_computer(root, *, pci=NITRO, memory_mib=15800, cmdline="quiet", uefi=True, secure_boot=False, width="64"):
    root = Path(root)
    (root / "bus/pci/devices").mkdir(parents=True)
    for index, identity in enumerate(pci):
        vendor, device = identity.split(":")
        folder = root / f"bus/pci/devices/0000:{index:02x}:00.0"
        folder.mkdir(parents=True)
        for name, value in (("vendor", f"0x{vendor}"), ("device", f"0x{device}"), ("class", "0x030000")):
            (folder / name).write_text(value + "\n")
    if uefi:
        variables = root / "firmware/efi/efivars"
        variables.mkdir(parents=True)
        if width is not None:
            (variables.parent / "fw_platform_size").write_text(f"{width}\n")
        for name, value in (("SecureBoot", secure_boot), ("SetupMode", False)):
            if value is not None:
                (variables / f"{name}-{planning.GLOBAL_VARIABLE}").write_bytes(bytes([6, 0, 0, 0, value]))
    (root / "cpuinfo").write_text("processor : 0\nflags : vmx lm\n")
    (root / "meminfo").write_text(f"MemTotal: {memory_mib * 1024} kB\nMemAvailable: 1024 kB\n")
    (root / "cmdline").write_text(f"archisobasedir=hyperlab {cmdline}\n")
    return root


def observe(root, disks=None):
    """The real discovery over the fixture tree."""
    facts = planning.disk_facts({"blockdevices": [disk()] if disks is None else disks},
                                sequence_for=lambda path: 7)
    return planning.discover(Path(root), Path(root), kvm_path=Path("/dev/null"),
                             storage_probe=lambda: facts, efi_size_probe=lambda: planning.GIB)
