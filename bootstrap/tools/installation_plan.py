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

VERSION = 4
GIB = 1024 ** 3
PROFILES = ("standard-workstation", "gpu-workstation", "headless")
DISK_PATH = re.compile(r"/dev/[a-zA-Z0-9._-]+\Z")
PCI_ADDRESS = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\Z")
GLOBAL_VARIABLE = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
INSTALLER = Path(__file__).resolve().parents[1] / "installer"
# The live medium carries the hardware probe's rule and profiles here
# (iso/live-installer/platform-files.py); a checkout has the originals.
MEDIUM_PLATFORM = Path(__file__).absolute().parents[1] / "platform"
CHECKOUT = Path(__file__).absolute().parents[2]
RULE = Path("roles/hardware_probe/filter_plugins/host_profiles.py")
PROFILES_FILE = Path("group_vars/all/hardware.yml")
# The least the platform is of use with. Memory is what the system sees, the
# limit `hyperlabctl doctor --hardware` applies too; the reasons are in
# docs/installation-experience.md.
MIN_MEMORY_BYTES = 8 * GIB
MIN_DISK_BYTES = 120 * 10 ** 9
TEST_FLAG = "custosphera.unsupported"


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
        detected = [f"{device['vendor'][2:]}:{device['device'][2:]}".lower() for device in devices
                    if device["vendor"] and device["device"]]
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
    options = [option for option in (read_value(procroot / "cmdline") or "").split()
               if option.partition("=")[0] == TEST_FLAG]
    return options == [f"{TEST_FLAG}=test"]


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
    devices = pci_devices(sysroot)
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
        "pci": devices,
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


def profile_problem(observed):
    """Why this computer is not one reviewed laptop, or None."""
    known = observed["host_profile"]
    if known is None:
        return {"id": "profiles_unreadable"}
    candidates = {item["name"]: item for item in known["candidates"]}

    def described(item, identities):
        # hardware_probe reads the GPU first and its audio function second.
        return [{"id": identity, "kind": {0: "gpu", 1: "gpu_audio"}.get(item["devices"].index(identity), "device")}
                for identity in identities]

    if len(known["matches"]) > 1:
        return {"id": "ambiguous_computer", "labels": [candidates[name]["label"] for name in known["matches"]]}
    if known["matches"]:
        item = candidates[known["matches"][0]]
        if not item["repeated"]:
            return None
        return {"id": "repeated_device", "profile": item["name"], "label": item["label"],
                "devices": described(item, item["repeated"])}
    nearest = max(known["candidates"], default=None,
                  key=lambda item: len(item["devices"]) - len(item["missing"]))
    if nearest is None or nearest["missing"] == nearest["devices"]:
        return {"id": "unknown_computer"}
    return {"id": "missing_device", "profile": nearest["name"], "label": nearest["label"],
            "devices": described(nearest, nearest["missing"])}


def hardware_support(observed):
    """Whether Custosphera may be installed on this computer, and every reason
    why not. A reading that failed is a reason. Only the test flag of a
    virtual machine's medium turns the reasons into a warning."""
    problems = []
    firmware = observed["firmware"]
    if firmware["uefi"] is not True:
        problems.append({"id": "no_uefi"})
    elif firmware["secure_boot"] is not False:
        # The new system signs its boot files with keys of its own, which the
        # firmware learns only after the installation.
        problems.append({"id": "secure_boot_on" if firmware["secure_boot"] is True else "secure_boot_unknown"})
    memory_bytes = observed["memory"]["total_bytes"]
    if memory_bytes is None:
        problems.append({"id": "memory_unknown"})
    elif memory_bytes < MIN_MEMORY_BYTES:
        problems.append({"id": "memory_small", "size_bytes": memory_bytes, "minimum_bytes": MIN_MEMORY_BYTES})
    if observed["storage"] is None:
        problems.append({"id": "disk_unknown"})
    else:
        sizes = [disk["size_bytes"] or 0 for disk in observed["storage"]
                 if disk["removable"] is not True and disk["read_only"] is not True]
        if max(sizes, default=0) < MIN_DISK_BYTES:
            problems.append({"id": "disk_small", "size_bytes": max(sizes, default=0),
                             "minimum_bytes": MIN_DISK_BYTES})
    if (problem := profile_problem(observed)) is not None:
        problems.append(problem)
    test = observed["unsupported_test"] is True
    matches = (observed["host_profile"] or {"matches": []})["matches"]
    return {"status": "SUPPORTED" if not problems else "EXPERIMENTAL" if test and observed["host_profile"] is not None else "UNSUPPORTED",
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
    support = hardware_support(observed)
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
    if uefi is True and secure is True and setup is False:
        boot_status = "SUPPORTED"
    elif uefi is False or secure is False or setup is True:
        boot_status = "CONFIGURATION_REQUIRED"
    else:
        boot_status = "UNKNOWN"
    capabilities = {
        "supported-computer": capability(
            support["status"], {key: value for key, value in support.items() if key != "status"},
            "One reviewed laptop, UEFI with Secure Boot off, and the minimum memory and disk."),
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
    support = reviewed["capabilities"]["supported-computer"]
    if not installable(support):
        reasons = ", ".join(problem_summary(problem) for problem in support["evidence"]["problems"])
        raise ValueError(f"This computer is not supported: {reasons}.")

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
