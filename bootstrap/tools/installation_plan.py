# SPDX-License-Identifier: GPL-3.0-or-later
"""Custosphera read-only discovery and installation planning."""

import argparse
import json
from copy import deepcopy
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys

VERSION = 3
GIB = 1024 ** 3
PROFILES = ("standard-workstation", "gpu-workstation", "headless")
DISK_PATH = re.compile(r"/dev/[a-zA-Z0-9._-]+\Z")
PCI_ADDRESS = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\Z")
GLOBAL_VARIABLE = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
INSTALLER = Path(__file__).resolve().parents[1] / "installer"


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
        return path.read_text().strip()
    except OSError:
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
    for path in sorted((sysroot / "bus/pci/devices").glob("*")):
        if not PCI_ADDRESS.fullmatch(path.name):
            continue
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


def disk_sequence(path):
    sequence = read_value(Path("/sys/class/block") / Path(path).name / "diskseq")
    return int(sequence) if sequence and sequence.isdecimal() else None


def disk_facts(tree, sequence_for=disk_sequence):
    if not isinstance(tree, dict) or not isinstance(tree.get("blockdevices"), list):
        raise ValueError("Invalid lsblk result")
    disks = []
    for node in tree["blockdevices"]:
        if not isinstance(node, dict):
            raise ValueError("Invalid lsblk device")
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
    if len({disk["path"] for disk in disks}) != len(disks):
        raise ValueError("Duplicate whole-disk path")
    return sorted(disks, key=lambda disk: disk["path"])


def observe_storage():
    command = shutil.which("lsblk", path="/usr/bin:/bin")
    if command is None:
        return None
    try:
        result = subprocess.run(
            [command, "-J", "-b", "--tree", "-o", "PATH,TYPE,SIZE,FSTYPE,PTTYPE,PARTTYPE,START,MOUNTPOINTS,RO,RM"],
            capture_output=True, check=True, text=True, timeout=8,
        )
        return disk_facts(json.loads(result.stdout))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def observe_efi_partition_size():
    try:
        result = subprocess.run(["bash", str(INSTALLER), "--describe-storage"],
                                check=True, capture_output=True, timeout=5)
        layout = json.loads(result.stdout)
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
    return {
        "version": VERSION,
        "architecture": platform.machine(),
        "cpu": {"model": model.group(1) if model else None, "virtualization_flag": virtualization,
                "logical_processors": len(re.findall(r"^processor\s*:", cpu, re.M)) or None},
        "memory": memory(procroot),
        "firmware": {"uefi": (sysroot / "firmware/efi").is_dir(),
                     "secure_boot": efi_boolean(sysroot, "SecureBoot"),
                     "setup_mode": efi_boolean(sysroot, "SetupMode")},
        "kvm_device": kvm_node,
        "pci": pci_devices(sysroot),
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


def storage_findings(disk):
    findings = []
    for field in ("in_use", "read_only", "removable", "encrypted_observed", "contains_layout"):
        if disk[field] is True:
            findings.append(field)
    if any(disk[field] is None for field in ("in_use", "read_only", "removable", "size_bytes")):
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
    uefi = firmware["uefi"]
    secure = firmware["secure_boot"]
    setup = firmware["setup_mode"]
    kvm = observed["kvm_device"]
    virt = observed["cpu"]["virtualization_flag"]
    disks = observed["storage"]
    chosen = next((disk for disk in disks or [] if disk["path"] == target), None)
    if target is not None and chosen is None:
        raise ValueError("Selected path was not an observed whole disk")
    findings = storage_findings(chosen) if chosen else []
    efi_size = observed.get("efi_partition_bytes")
    insufficient = (chosen is not None and type(chosen["size_bytes"]) is int
                    and type(efi_size) is int and chosen["size_bytes"] <= efi_size)
    if insufficient:
        findings.append("insufficient_capacity")
    if source == "existing-arch":
        storage_status = "UNKNOWN"
        storage_reason = "Existing-system conversion needs a supported-system and preservation check."
    elif chosen is None:
        storage_status = "UNKNOWN"
        storage_reason = "Choose an observed dedicated disk to review its layout."
    elif insufficient:
        storage_status = "UNSUPPORTED"
        storage_reason = "The disk must have room for the EFI partition and the system partition."
    elif findings:
        storage_status = "CONFIGURATION_REQUIRED"
        storage_reason = "Choose a dedicated unoccupied disk. Preserve the observed data and avoid live media."
    else:
        storage_status = "UNKNOWN"
        storage_reason = ("The bootstrap storage layout could not be read." if efi_size is None else
                          "An empty observed layout still requires destructive-plan validation and approval.")
    if uefi is True and secure is True and setup is False:
        boot_status = "SUPPORTED"
    elif uefi is False or secure is False or setup is True:
        boot_status = "CONFIGURATION_REQUIRED"
    else:
        boot_status = "UNKNOWN"
    capabilities = {
        "architecture": capability("SUPPORTED" if observed["architecture"] == "x86_64" else "UNSUPPORTED",
                                   observed["architecture"], "The initial release targets x86-64."),
        "firmware-preflight": capability(boot_status, firmware,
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


def review_bootstrap(candidate, observed):
    """Check a fresh clean-install target before the bootstrap can offer execution."""
    reviewed = validate_plan(candidate, observed)
    if reviewed["source"] != "iso":
        raise ValueError("The bootstrap supports the clean ISO path. Conversion needs a separate workflow.")
    if reviewed["capabilities"]["architecture"]["status"] != "SUPPORTED":
        raise ValueError("The reviewed bootstrap requires an x86-64 system.")
    if reviewed["capabilities"]["firmware-preflight"]["evidence"]["uefi"] is not True:
        raise ValueError("The reviewed bootstrap requires a UEFI boot.")

    storage = reviewed["capabilities"]["storage"]
    target = storage["evidence"]
    if target is None:
        raise ValueError("Select a dedicated disk and export a fresh plan.")
    if storage["findings"]:
        raise ValueError(f'The selected disk {target["path"]} needs review: {", ".join(storage["findings"])}.')
    if storage["efi_partition_bytes"] is None:
        raise ValueError("The bootstrap partition layout could not be read.")
    if type(target["attachment_sequence"]) is not int:
        raise ValueError("The selected disk attachment could not be identified for this boot.")

    return {"version": 1, "type": "custosphera-bootstrap-review", "status": "preview-accepted",
            "target": target["path"], "size_bytes": target["size_bytes"],
            "attachment_sequence": target["attachment_sequence"],
            "efi_partition_bytes": storage["efi_partition_bytes"], "execution_authorized": False}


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
