# SPDX-License-Identifier: GPL-3.0-or-later
"""Custosphera read-only discovery and installation planning."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
from types import ModuleType

VERSION = 5
GIB = 1024 ** 3
PROFILES = ("standard-workstation", "gpu-workstation", "headless")
DISK_PATH = re.compile(r"/dev/[a-zA-Z0-9._-]+\Z")
# The kernel pads a PCI domain to four digits and prints a larger one whole.
PCI_ADDRESS = re.compile(r"[0-9a-f]{4,8}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\Z")
GLOBAL_VARIABLE = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
INSTALLER = Path(__file__).resolve().parents[1] / "installer"
# The live medium carries the hardware probe's rule and profiles here
# (iso/live-installer/platform-files.py); a checkout has the originals.
MEDIUM_PLATFORM = Path(__file__).absolute().parents[1] / "platform"
CHECKOUT = Path(__file__).absolute().parents[2]
RULE = Path("roles/hardware_probe/files/host_profiles.py")
PROFILES_FILE = Path("group_vars/all/hardware.yml")
# The least the platform is of use with. Memory is what the system sees, the
# limit `hyperlabctl doctor --hardware` applies too; the reasons are in
# docs/installation-experience.md.
MIN_MEMORY_BYTES = 8 * GIB
MIN_DISK_BYTES = 120 * 10 ** 9
# What the bootstrap's layout needs after its EFI partition: the partition
# tables and the encrypted system. With the 1 GiB EFI partition this is the
# 4 GiB disk on which tests/vm-pipeline-test builds that layout, the smallest
# it has been built on. The test flag lowers MIN_DISK_BYTES, never this.
MIN_SYSTEM_BYTES = 3 * GIB
TEST_FLAG = "custosphera.unsupported"
TEST_EXCEPTIONS = {"unknown_computer", "missing_device", "secure_boot_on", "secure_boot_unknown",
                   "memory_small", "disk_small"}
WIPEABLE = {"contains_layout", "encrypted_observed"}
PCI_COMPONENT = re.compile(r"0x[0-9a-fA-F]{4}")


def efi_boolean(sysroot, name):
    path = sysroot / "firmware/efi/efivars" / f"{name}-{GLOBAL_VARIABLE}"
    try:
        # Four data attribute bytes, followed by one EFI BOOLEAN.
        with path.open("rb") as stream:
            value = stream.read(6)
    except OSError:
        return None
    if len(value) == 5 and value[4] in (0, 1):
        return bool(value[4])
    return None


def read_value(path):
    try:
        return path.read_text().removesuffix("\n")
    except (OSError, UnicodeError):
        return None


def memory(procroot):
    content = read_value(procroot / "meminfo") or ""
    result = {}
    for key in ("MemTotal", "MemAvailable"):
        match = re.search(rf"^{key}:\s+(\d+) kB$", content, re.M)
        result[key] = int(match.group(1)) * 1024 if match else None
    return {"total_bytes": result["MemTotal"], "available_bytes": result["MemAvailable"]}


def pci_devices(sysroot):
    devices = []
    for path in sorted((sysroot / "bus/pci/devices").iterdir()):
        if not PCI_ADDRESS.fullmatch(path.name):
            raise ValueError("Invalid PCI address")
        category = read_value(path / "class")
        vendor = read_value(path / "vendor")
        product = read_value(path / "device")
        group = (path / "iommu_group").resolve().name
        driver = (path / "driver").resolve().name
        devices.append({
            "address": path.name, "class": category, "vendor": vendor, "device": product,
            "iommu_group": int(group) if group.isdecimal() else None,
            "driver": driver if (path / "driver").exists() else None,
            "boot_vga": read_value(path / "boot_vga") == "1" if (path / "boot_vga").exists() else None,
        })
    return devices


# hardware_probe's filter has this same function for the first start; the
# planner needs its own to read that file before running it. The hardware
# contract keeps the two identical.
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


def platform_sources() -> tuple[Path, Path]:
    """A partial or redirected medium must never fall back to another source."""
    checkout = (CHECKOUT / RULE, CHECKOUT / PROFILES_FILE)
    try:
        MEDIUM_PLATFORM.lstat()
    except FileNotFoundError:
        return checkout
    if any(os.path.lexists(path) for path in checkout):
        raise ValueError("Ambiguous hardware policy")
    return MEDIUM_PLATFORM / "host_profiles.py", MEDIUM_PLATFORM / "hardware.json"


def load_rule(source: bytes) -> ModuleType:
    # Execute only the bytes already checked, without a second open or a bytecode cache.
    rule = ModuleType("host_profiles")
    exec(compile(source, "host_profiles.py", "exec"), vars(rule))
    return rule


def observe_host_profile(devices):
    """Which reviewed laptop this is, by the rule hardware_probe applies at
    the first start. None when the rule or the profiles cannot be read."""
    try:
        rule_path, profiles_path = platform_sources()
        source, raw = policy_bytes(rule_path), policy_bytes(profiles_path)
        rule = load_rule(source)
        profiles = rule.parse_profiles(raw, exported=profiles_path.suffix == ".json")
        if devices is None or any(not PCI_COMPONENT.fullmatch(device[key] or "")
                                  for device in devices for key in ("vendor", "device")):
            return {"matches": [], "candidates": [], "incomplete": True}
        detected = [f"{device['vendor'][2:]}:{device['device'][2:]}".lower() for device in devices]
        return {
            "matches": rule.matching_host_profiles(profiles, detected),
            "candidates": [{
                "name": name, "label": profiles[name]["label"], "devices": profiles[name]["vfio_ids"],
                "missing": missing,
                "repeated": [item for item in profiles[name]["vfio_ids"] if detected.count(item) > 1],
            } for name, missing in rule.missing_devices(profiles, detected).items()],
        }
    except (AttributeError, ImportError, OSError, SyntaxError, TypeError, ValueError):
        return None


def unsupported_test(procroot):
    """True only for exactly one `custosphera.unsupported=test`."""
    line = read_value(procroot / "cmdline") or ""
    if any(char.isspace() and char not in " \t" for char in line):
        return False
    # Mask well-formed quoted values, preserving their option names for
    # duplicate detection. Reject any other quoting or escaping.
    line = re.sub(r'(?<!\S)([^\s="\\]+)="[^"\\]*"(?=\s|$)', r'\1=', line)
    if any(char in line for char in ('"', "'", "\\", "\n", "\r")):
        return False
    args = line.split()
    options = [option for option in args if option.partition("=")[0] == TEST_FLAG]
    return options == [f"{TEST_FLAG}=test"] and ("--" not in args or args.index(options[0]) < args.index("--"))


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key in a storage reading")
    return result


def storage_reading(text):
    """Decode one storage reading. JSON keeps the last of two equal keys
    without a word: an object that repeats one is no reading here."""
    return json.loads(text, object_pairs_hook=unique_keys)


def block_children(node):
    children = node.get("children", [])
    if not isinstance(children, list) or not all(isinstance(item, dict) for item in children):
        raise ValueError("Invalid lsblk children")
    return children


def block_use(node):
    mounts = node.get("mountpoints")
    if isinstance(mounts, list) and any(mount is not None for mount in mounts):
        return True
    # Active holders (including open LUKS and LVM) are in use before mounting.
    children = block_children(node)
    if any(child.get("type") != "part" for child in children):
        return True
    states = [block_use(child) for child in children]
    if True in states:
        return True
    if not isinstance(mounts, list) or None in states:
        return None
    return False


def byte_count(value):
    return value if type(value) is int and value >= 0 else None


def block_kind(value):
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.+-]{1,32}", value):
        return value
    return None


def partition_fact(node):
    path = node.get("path")
    partition_type = node.get("parttype")
    return {
        "path": path if isinstance(path, str) and DISK_PATH.fullmatch(path) else None,
        "size_bytes": byte_count(node.get("size")),
        # lsblk START reports a sector offset. Keep its unit rather than assuming block size.
        "start_sector": byte_count(node.get("start")),
        "filesystem": block_kind(node.get("fstype")),
        "efi": isinstance(partition_type, str) and partition_type.lower() in {
            "c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0xef", "ef",
        },
        "in_use": block_use(node),
    }


def disk_sequence(path, block=Path("/sys/class/block")):
    sequence = read_value(block / Path(path).name / "diskseq")
    return int(sequence) if sequence and sequence.isdecimal() else None


def holds_live_medium(node: dict) -> bool:
    mounts = node.get("mountpoints")
    return (isinstance(mounts, list) and "/run/archiso/bootmnt" in mounts
            or any(holds_live_medium(child) for child in block_children(node)))


def require_unique_paths(nodes, parent=None, seen=None):
    """One entry for each device in the whole tree. The only repeat lsblk
    makes itself is a device over several others (RAID, LVM, or bcache, whose
    type is "disk"), printed alike under each of them, which are all in use."""
    seen = {} if seen is None else seen
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("Invalid lsblk device")
        path = node.get("path")
        if isinstance(path, str):
            earlier = seen.setdefault(path, [])
            if earlier and (parent is None or node.get("type") == "part"
                            or any(above in (None, parent) or other != node for above, other in earlier)):
                raise ValueError("Duplicate device path")
            earlier.append((parent, node))
            if len(earlier) > 1:
                continue  # the same entry again, with all that is below it
        require_unique_paths(block_children(node), path, seen)


def disk_facts(tree, sequence_for=disk_sequence):
    if not isinstance(tree, dict) or not isinstance(tree.get("blockdevices"), list):
        raise ValueError("Invalid lsblk result")
    require_unique_paths(tree["blockdevices"])
    disks = []
    for node in tree["blockdevices"]:
        path = node.get("path")
        if node.get("type") != "disk" or not isinstance(path, str) or not DISK_PATH.fullmatch(path):
            continue
        if re.fullmatch(r"/dev/(?:zram|ram)[0-9]+", path):
            continue
        children = block_children(node)
        partitions = [partition_fact(item) for item in children if item.get("type") == "part"]
        partitions.sort(key=lambda item: (
            item["start_sector"] is None, item["start_sector"] or 0, item["path"] or "",
        ))
        fstype = block_kind(node.get("fstype"))
        disks.append({
            "path": path,
            "size_bytes": byte_count(node.get("size")),
            "transport": block_kind(node.get("tran")),
            "live_medium": holds_live_medium(node),
            "read_only": node.get("ro") if type(node.get("ro")) is bool else None,
            "removable": node.get("rm") if type(node.get("rm")) is bool else None,
            "in_use": block_use(node),
            "partition_count": len(partitions),
            "partitions": partitions,
            "partition_table": block_kind(node.get("pttype")),
            "filesystem": fstype,
            # The kernel sequence is an attachment hint scoped to this boot, not a serial number.
            "attachment_sequence": sequence_for(path),
            "contains_layout": bool(children or node.get("fstype") or node.get("pttype")),
            "encrypted_observed": any(str(kind).lower() in {"crypto_luks", "bitlocker"}
                                      for kind in [fstype, *(part["filesystem"] for part in partitions)]),
        })
    return sorted(disks, key=lambda disk: disk["path"])


def observe_storage():
    command = shutil.which("lsblk", path="/usr/bin:/bin")
    if command is None:
        return None
    try:
        result = subprocess.run(
            [command, "-J", "-b", "--tree", "-o", "PATH,TYPE,SIZE,FSTYPE,PTTYPE,PARTTYPE,START,MOUNTPOINTS,RO,RM,TRAN"],
            capture_output=True, check=True, text=True, timeout=8,
        )
        return disk_facts(storage_reading(result.stdout))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def observe_efi_partition_size():
    try:
        result = subprocess.run(["bash", str(INSTALLER), "--describe-storage"],
                                check=True, capture_output=True, timeout=5)
        layout = storage_reading(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(layout, dict) or type(layout.get("version")) is not int or layout["version"] != 1:
        return None
    size = layout.get("efi_partition_bytes")
    return size if type(size) is int and size > 0 else None


def discover(sysroot=Path("/sys"), procroot=Path("/proc"), *,
             kvm_path=Path("/dev/kvm"), storage_probe=observe_storage,
             efi_size_probe=observe_efi_partition_size):
    cpu = read_value(procroot / "cpuinfo") or ""
    model = re.search(r"^model name\s*:\s*(.+)$", cpu, re.M)
    flags = re.findall(r"^flags\s*:\s*(.+)$", cpu, re.M)
    virtualization = all(set(line.split()) & {"vmx", "svm"} for line in flags) if flags else None
    try:
        kvm_node = stat.S_ISCHR(kvm_path.stat().st_mode)
    except FileNotFoundError:
        kvm_node = False
    except OSError:
        kvm_node = None
    try:
        devices = pci_devices(sysroot)
    except (ValueError, OSError):
        devices = None
    width = read_value(sysroot / "firmware/efi/fw_platform_size")
    return {
        "version": VERSION,
        "architecture": platform.machine(),
        "cpu": {"model": model.group(1) if model else None, "virtualization_flag": virtualization,
                "logical_processors": len(re.findall(r"^processor\s*:", cpu, re.M)) or None},
        "memory": memory(procroot),
        "firmware": {"uefi": (sysroot / "firmware/efi").is_dir(),
                     "fw_platform_size": int(width) if width in ("32", "64") else None,
                     "secure_boot": efi_boolean(sysroot, "SecureBoot"),
                     "setup_mode": efi_boolean(sysroot, "SetupMode")},
        "kvm_device": kvm_node,
        "pci": devices or [],
        "host_profile": observe_host_profile(devices),
        "unsupported_test": unsupported_test(procroot),
        "peripherals": {
            "tpm_observed": any((sysroot / "class/tpm").glob("tpm[0-9]*")),
            "detected_displays": sum(read_value(path) == "connected"
                                     for path in (sysroot / "class/drm").glob("card*-*/status")),
            "battery_observed": any(read_value(path) == "Battery"
                                    for path in (sysroot / "class/power_supply").glob("*/type")),
            "network_interfaces": sum(item.name != "lo" for item in (sysroot / "class/net").glob("*")),
            "wireless_interfaces": sum((item / "wireless").is_dir()
                                       for item in (sysroot / "class/net").glob("*")),
        },
        "storage": storage_probe(),
        "efi_partition_bytes": efi_size_probe(),
    }


def capability(status, evidence, requirement):
    return {"status": status, "evidence": evidence, "requirement": requirement,
            "validation": "discovery-only", "execution_authorized": False}


def profile_problems(observed):
    """Why this computer is not one reviewed laptop. Empty when it is."""
    known = observed["host_profile"]
    if known is None:
        return [{"id": "profiles_unreadable"}]
    if known.get("incomplete"):
        return [{"id": "pci_incomplete"}]
    candidates = {item["name"]: item for item in known["candidates"]}

    def described(item, identities):
        # hardware_probe reads the GPU first and its audio function second.
        return [{"id": identity, "kind": {0: "gpu", 1: "gpu_audio"}.get(item["devices"].index(identity), "device")}
                for identity in identities]

    def repeated(item):
        return {"id": "repeated_device", "profile": item["name"], "label": item["label"],
                "devices": described(item, item["repeated"])}

    if len(known["matches"]) > 1:
        return [{"id": "ambiguous_computer", "labels": [candidates[name]["label"] for name in known["matches"]]}]
    if known["matches"]:
        item = candidates[known["matches"][0]]
        return [repeated(item)] if item["repeated"] else []
    # No laptop is complete. A device that is there twice is reported for
    # every laptop it belongs to, beside what is missing: the test flag
    # waives the missing one and never the repeat.
    problems = [repeated(item) for item in known["candidates"] if item["repeated"]]
    nearest = max(known["candidates"], default=None,
                  key=lambda item: len(item["devices"]) - len(item["missing"]))
    if nearest is None or nearest["missing"] == nearest["devices"]:
        return [*problems, {"id": "unknown_computer"}]
    return [*problems, {"id": "missing_device", "profile": nearest["name"], "label": nearest["label"],
                        "devices": described(nearest, nearest["missing"])}]


def firmware_problem(firmware: dict) -> str | None:
    if firmware["uefi"] is not True:
        return "no_uefi"
    if firmware.get("fw_platform_size") != 64:
        return "uefi_width"
    if firmware["secure_boot"] is not False:
        return "secure_boot_on" if firmware["secure_boot"] is True else "secure_boot_unknown"
    return None


def room_for_layout(size: int, efi_size: int) -> bool:
    """The EFI partition, the partition tables and a system beside them."""
    return size >= efi_size + MIN_SYSTEM_BYTES


def internal_disk(disk: dict) -> bool:
    """Only known internal buses, never removable, read-only or live media."""
    return (disk.get("transport") in {"nvme", "sata", "ata", "virtio"}
            and disk.get("live_medium") is False
            and disk["removable"] is False and disk["read_only"] is False)


def hardware_support(observed, source="iso"):
    """Report all failures. Test mode can waive only named compatibility limits.

    The firmware and disk requirements are those of a clean installation from
    the medium. A conversion of the running system is judged on the computer
    alone: its own disk is in use and its boot chain is already set up."""
    clean = source == "iso"
    problems = []
    if clean and (reason := firmware_problem(observed["firmware"])) is not None:
        problems.append({"id": reason})
    if observed["architecture"] != "x86_64":
        problems.append({"id": "architecture"})
    if observed["cpu"]["virtualization_flag"] is not True:
        problems.append({"id": "virtualization"})
    memory_bytes = observed["memory"]["total_bytes"]
    if memory_bytes is None:
        problems.append({"id": "memory_unknown"})
    elif memory_bytes < MIN_MEMORY_BYTES:
        problems.append({"id": "memory_small", "size_bytes": memory_bytes, "minimum_bytes": MIN_MEMORY_BYTES})
    efi_size = observed.get("efi_partition_bytes")
    sizes = [disk["size_bytes"] for disk in observed["storage"] or []
             if set(storage_findings(disk)) <= WIPEABLE]
    if clean and (type(efi_size) is not int or efi_size <= 0):
        problems.append({"id": "layout_unknown"})
    if not clean:
        pass
    elif not sizes:
        problems.append({"id": "disk_unknown"})
    elif type(efi_size) is int and not room_for_layout(max(sizes), efi_size):
        problems.append({"id": "disk_no_room"})
    elif max(sizes) < MIN_DISK_BYTES:
        problems.append({"id": "disk_small", "size_bytes": max(sizes), "minimum_bytes": MIN_DISK_BYTES})
    problems.extend(profile_problems(observed))
    test = observed["unsupported_test"] is True
    matches = (observed["host_profile"] or {"matches": []})["matches"]
    waived = test and all(problem["id"] in TEST_EXCEPTIONS for problem in problems)
    return {"status": "SUPPORTED" if not problems else "EXPERIMENTAL" if waived else "UNSUPPORTED",
            "profile": matches[0] if len(matches) == 1 else None,
            "problems": problems, "test_override": test}


def installable(support):
    return support["status"] in {"SUPPORTED", "EXPERIMENTAL"}


def problem_summary(problem):
    """One problem for the terminal; the guided installer has its own words."""
    devices = " ".join(device["id"] for device in problem.get("devices", ()))
    return problem["id"].replace("_", " ") + (f" ({problem['label']}: {devices})" if devices else "")


def storage_findings(disk):
    findings = []
    for field in ("in_use", "read_only", "removable", "encrypted_observed", "contains_layout"):
        if disk[field] is True:
            findings.append(field)
    if not internal_disk(disk):
        findings.append("not_internal")
    if type(disk["attachment_sequence"]) is not int or disk["attachment_sequence"] <= 0:
        findings.append("attachment_unknown")
    if (disk["in_use"] is None or type(disk["size_bytes"]) is not int
            or any(part[key] is None for part in disk["partitions"] for key in ("path", "size_bytes", "start_sector"))):
        findings.append("unknown")
    return findings


def plan(observed, profile, source, target=None):
    if type(observed.get("version")) is not int or observed["version"] != VERSION:
        raise ValueError("Unsupported hardware manifest version")
    if profile not in PROFILES or source not in {"iso", "existing-arch"}:
        raise ValueError("Unknown profile or installation path")
    if target is not None and (not DISK_PATH.fullmatch(target) or source != "iso"):
        raise ValueError("Disk selection requires the clean ISO planning path")
    firmware = observed["firmware"].copy()
    kvm = observed["kvm_device"]
    virt = observed["cpu"]["virtualization_flag"]
    disks = observed["storage"]
    chosen = next((disk for disk in disks or [] if disk["path"] == target), None)
    if target is not None and chosen is None:
        raise ValueError("Selected path was not an observed whole disk")
    findings = storage_findings(chosen) if chosen else []
    efi_size = observed.get("efi_partition_bytes")
    insufficient = (chosen is not None and type(chosen["size_bytes"]) is int
                    and type(efi_size) is int and not room_for_layout(chosen["size_bytes"], efi_size))
    if insufficient:
        findings.append("insufficient_capacity")
    support = hardware_support(observed, source)
    below_minimum = (chosen is not None and not insufficient and not support["test_override"]
                     and type(chosen["size_bytes"]) is int and chosen["size_bytes"] < MIN_DISK_BYTES)
    if below_minimum:
        findings.append("below_minimum_capacity")
    if source == "existing-arch":
        storage_status = "UNKNOWN"
        storage_reason = "Existing-system conversion needs a supported-system and preservation check."
    elif chosen is None:
        storage_status = "UNKNOWN"
        storage_reason = "Choose an observed dedicated disk to review its layout."
    elif insufficient:
        storage_status = "UNSUPPORTED"
        storage_reason = "The disk must have room for the EFI partition and the system partition."
    elif below_minimum:
        storage_status = "UNSUPPORTED"
        storage_reason = f"The disk must hold at least {MIN_DISK_BYTES // 10 ** 9} GB."
    elif findings:
        storage_status = "CONFIGURATION_REQUIRED"
        storage_reason = "Choose a dedicated unoccupied disk. Preserve the observed data and avoid live media."
    else:
        storage_status = "UNKNOWN"
        storage_reason = ("The bootstrap storage layout could not be read." if efi_size is None else
                          "An empty observed layout still requires destructive-plan validation and approval.")
    issue = firmware_problem(firmware)
    if source == "existing-arch":
        # An installed system is read as it stands: its Secure Boot may be on.
        secure, setup = firmware["secure_boot"], firmware["setup_mode"]
        if firmware["uefi"] is True and secure is True and setup is False:
            boot_status = "SUPPORTED"
        elif firmware["uefi"] is False or secure is False or setup is True:
            boot_status = "CONFIGURATION_REQUIRED"
        else:
            boot_status = "UNKNOWN"
    elif issue is None:
        boot_status = "SUPPORTED"
    elif issue == "secure_boot_unknown" or (issue == "uefi_width" and firmware.get("fw_platform_size") is None):
        boot_status = "UNKNOWN"
    else:
        boot_status = "CONFIGURATION_REQUIRED"
    clean = source == "iso"
    capabilities = {
        "supported-computer": capability(
            support["status"], {key: value for key, value in support.items() if key != "status"},
            "One reviewed laptop, 64-bit UEFI with Secure Boot off, and the minimum memory and disk." if clean else
            "One reviewed laptop with the minimum memory. A conversion has its own firmware and storage checks."),
        "architecture": capability("SUPPORTED" if observed["architecture"] == "x86_64" else "UNSUPPORTED",
                                   observed["architecture"], "The initial release targets x86-64."),
        "firmware-preflight": capability(
            boot_status, firmware,
            "Install from 64-bit UEFI with Secure Boot off. Preserve existing recovery keys." if clean else
            "Check the boot mode, Secure Boot and existing recovery keys."),
        "installed-boot-integrity": capability("UNKNOWN", None,
                                                 "Verify the installed boot chain separately from live media."),
        "virtualization": capability("SUPPORTED" if virt is True and kvm is True else (
            "CONFIGURATION_REQUIRED" if virt is False or kvm is False else "UNKNOWN"),
            {"virtualization_flag": virt, "kvm_node": kvm},
            "Verify firmware virtualization and test KVM on the installed host."),
        "gpu-passthrough": capability(
            "EXPERIMENTAL" if profile == "gpu-workstation" else "UNKNOWN",
            {"observed_group_devices": sum(device["iommu_group"] is not None for device in observed["pci"])},
            "Stage 2 must validate physical ownership, group membership, reset and display routing."),
        "storage": {**capability(storage_status, deepcopy(chosen), storage_reason),
                    "findings": findings, "efi_partition_bytes": efi_size,
                    "inspection": "unavailable" if disks is None else "observed"},
    }
    return {
        "version": VERSION, "type": "custosphera-installation-plan",
        "source": source, "profile": profile, "recommended_baseline": "standard-workstation",
        "gpu_assignment": None, "execution_authorized": False,
        "stages": [{"id": name, "status": state} for name, state in (
            ("discover", "observed"), ("plan", "prepared"), ("approval", "unavailable"),
            ("bootstrap", "pending"), ("stage-two", "pending"), ("acceptance", "pending"),
        )],
        "capabilities": capabilities,
    }


def validate_plan(candidate, observed):
    """Refuse edited or stale plans against a fresh observation."""
    if not isinstance(candidate, dict) or type(candidate.get("version")) is not int:
        raise ValueError("Invalid installation plan")
    if candidate["version"] != VERSION:
        raise ValueError("This preview uses a different plan format. Re-scan and export a new plan.")
    try:
        storage = candidate["capabilities"]["storage"]["evidence"]
        target = None if storage is None else storage["path"]
        if target is not None and not isinstance(target, str):
            raise ValueError("Invalid target disk")
        expected = plan(observed, candidate["profile"], candidate["source"], target)
    except (KeyError, TypeError) as exc:
        raise ValueError("Incomplete installation plan") from exc
    # Compare canonical encodings to keep JSON booleans distinct from integers.
    if json.dumps(candidate, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("Installation plan is stale or differs from observed hardware")
    return expected


def review_target(candidate: dict, observed: dict, *, erase_confirmed: bool) -> dict:
    """Check the target against a fresh scan, before any write."""
    reviewed = validate_plan(candidate, observed)
    if reviewed["source"] != "iso":
        raise ValueError("The bootstrap supports the clean ISO path. Conversion needs a separate workflow.")
    if reviewed["capabilities"]["architecture"]["status"] != "SUPPORTED":
        raise ValueError("The reviewed bootstrap requires an x86-64 system.")
    if reviewed["capabilities"]["firmware-preflight"]["evidence"]["uefi"] is not True:
        raise ValueError("The reviewed bootstrap requires a UEFI boot.")
    storage = reviewed["capabilities"]["storage"]
    target = storage["evidence"]
    if target is not None and "attachment_unknown" in storage["findings"]:
        raise ValueError("The selected disk attachment could not be identified for this boot.")
    support = reviewed["capabilities"]["supported-computer"]
    if not installable(support):
        reasons = ", ".join(problem_summary(problem) for problem in support["evidence"]["problems"])
        raise ValueError(f"This computer is not supported: {reasons}.")

    if target is None:
        raise ValueError("Select a dedicated disk and export a fresh plan.")
    allowed = WIPEABLE if erase_confirmed and target["contains_layout"] else set()
    if set(storage["findings"]) - allowed:
        raise ValueError(f'The selected disk {target["path"]} needs review: {", ".join(storage["findings"])}.')

    review = {"version": 1, "type": "custosphera-bootstrap-review", "status": "preview-accepted",
              "target": target["path"], "size_bytes": target["size_bytes"],
              "attachment_sequence": target["attachment_sequence"],
              "efi_partition_bytes": storage["efi_partition_bytes"], "execution_authorized": False,
              "test_override": support["evidence"]["test_override"]}
    if review["test_override"]:
        # What the flag let through, for the person who confirms the erase.
        # The computer's own reasons are about its largest disk; the one to
        # erase may be below the minimum beside it.
        problems = support["evidence"]["problems"]
        if target["size_bytes"] < MIN_DISK_BYTES and all(problem["id"] != "disk_small" for problem in problems):
            problems = [*problems, {"id": "disk_small"}]
        review["waived"] = [problem_summary(problem) for problem in problems]
    return review


def test_mode_warning(review: dict) -> str:
    waived = ", ".join(review["waived"]) or "nothing on this computer"
    return (f"custosphera installation planning: TEST MODE ({TEST_FLAG}=test on the kernel command line): "
            f"unsupported hardware is accepted. Waived: {waived}.")


def review_bootstrap(candidate, observed):
    """The bootstrap always needs an empty verified target."""
    return review_target(candidate, observed, erase_confirmed=False)


def preview_bootstrap_partitions(candidate, observed):
    review = review_bootstrap(candidate, observed)
    result = subprocess.run(
        ["bash", str(INSTALLER), "--preview-partitions", review["target"], str(review["attachment_sequence"])],
        check=False, capture_output=True, text=True, timeout=30, env={**os.environ, "LC_ALL": "C"},
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or "The bootstrap could not preview this partition layout.")
    preview = [line for line in result.stderr.splitlines() if not line.startswith("Disk identifier (GUID):")]
    return {**review, "status": "partition-preview", "partition_preview": preview}


def diagnostics(observed, preview):
    return {"version": VERSION, "type": "custosphera-planning-diagnostics",
            "hardware": observed, "plan": preview}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("iso", "existing-arch"), default="iso")
    parser.add_argument("--profile", choices=PROFILES, default="standard-workstation")
    parser.add_argument("--target")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--observe", action="store_true", help="print the sanitized hardware observation")
    mode.add_argument("--diagnostics", action="store_true", help="print observation and plan for local review")
    mode.add_argument("--validate-plan", action="store_true", help="read a plan from stdin and compare with current observations")
    mode.add_argument("--review-bootstrap", action="store_true", help="check a clean-install plan from stdin without writing")
    mode.add_argument("--review-bootstrap-target", action="store_true",
                      help="print the verified disk attachment for the interactive bootstrap")
    mode.add_argument("--preview-bootstrap-partitions", action="store_true", help="show the actual bootstrap partition preview")
    mode.add_argument("--gui", action="store_true", help="open the read-only planner window")
    mode.add_argument("--installer", action="store_true",
                      help="open the guided installer (live medium only)")
    args = parser.parse_args()
    try:
        observed = discover()
        if args.gui:
            from installation_ui import launch
            return launch(observed)
        if args.installer:
            import installation_run
            if not installation_run.live_session():
                raise OSError("The guided installer runs only as root on the Custosphera live medium.")
            from installation_wizard import launch as launch_installer
            return launch_installer(observed)
        if args.observe:
            report = observed
        elif any((args.validate_plan, args.review_bootstrap, args.review_bootstrap_target,
                  args.preview_bootstrap_partitions)):
            raw = sys.stdin.read(1_048_577)
            if len(raw) > 1_048_576:
                raise ValueError("Installation plan exceeds 1 MiB")
            if args.preview_bootstrap_partitions:
                check = preview_bootstrap_partitions
            elif args.review_bootstrap or args.review_bootstrap_target:
                check = review_bootstrap
            else:
                check = validate_plan
            report = check(json.loads(raw), observed)
            if report.get("test_override") is True:
                # stdout stays the machine-readable answer; the person reads stderr.
                print(test_mode_warning(report), file=sys.stderr)
            if args.review_bootstrap_target:
                print(f"{report['target']}:{report['attachment_sequence']}")
                return 0
        else:
            report = plan(observed, args.profile, args.source, args.target)
            if args.diagnostics:
                report = diagnostics(observed, report)
        print(json.dumps(report, indent=2, sort_keys=True))
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"custosphera installation planning: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
