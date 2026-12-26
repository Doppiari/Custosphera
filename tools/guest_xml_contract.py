#!/usr/bin/env python3
"""Compare the managed contract fields of two libvirt domain XML files.

Whatever the comparison says, two domains are refused: one whose display
server listens anywhere but a UNIX socket or loopback (graphics_exposure), and
one with an interface that turns off its network's port isolation
(port_isolation_override).

A Machine that leases the GPU has two reviewed definitions (ADR 0019). With
--alternative the actual domain may match the expected file or the
alternative, in every field compared, and the answer says which one it was.
Definitions that carry gpu-lease are also compared on every kind of host
device and on whether they have CPU pinning.
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

HL = "https://github.com/importriri/hyperlab-ansible/hyperlab/1"
HL_LEGACY = "https://github.com/importriri/privatestack-ansible/hyperlab/1"
HL_NAMESPACES = (HL, HL_LEGACY)
QEMU = "http://libvirt.org/schemas/domain/qemu/1.0"
Q35_VERSIONED = re.compile(r"pc-q35-\d+(?:\.\d+)+")


def text(root: ET.Element, path: str) -> str | None:
    node = root.find(path)
    return None if node is None else node.text


def attr(root: ET.Element, path: str, name: str) -> str | None:
    node = root.find(path)
    return None if node is None else node.get(name)


def memory_mib(root: ET.Element, path: str) -> int | None:
    node = root.find(path)
    if node is None or node.text is None:
        return None
    value = int(node.text)
    unit = (node.get("unit") or "KiB").lower()
    factors = {"b": 1 / (1024 * 1024), "kib": 1 / 1024, "mib": 1, "gib": 1024}
    if unit not in factors:
        raise ValueError(f"unsupported memory unit {unit}")
    return int(value * factors[unit])


def graphics_listen(root: ET.Element) -> str | None:
    graphics = root.find("./devices/graphics")
    if graphics is None:
        return None
    if graphics.get("listen"):
        return graphics.get("listen")
    child = graphics.find("./listen[@type='address']")
    return None if child is None else child.get("address")


def loopback(address: str | None) -> bool:
    try:
        return address is not None and ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def graphics_exposure(root: ET.Element) -> list[str]:
    """Every display server must listen on a UNIX socket or loopback only.

    Checked on every graphics device, not only the managed one, and on the
    listen attribute as well as each listen element: a VNC device added next
    to SPICE, or SPICE on a libvirt network's address, is refused.
    """
    problems = []
    for graphics in root.findall("./devices/graphics"):
        kind = graphics.get("type")
        if kind not in {"spice", "vnc"}:
            problems.append(f"graphics type {kind!r} is not allowed")
            continue
        addresses = [graphics.get("listen")] if graphics.get("listen") is not None else []
        listens = graphics.findall("./listen")
        if not listens and not addresses:
            problems.append(f"{kind} graphics names no listen address")
        for listen in listens:
            mode = listen.get("type")
            if mode == "address":
                addresses.append(listen.get("address"))
            elif mode not in {"socket", "none"}:
                problems.append(f"{kind} graphics listens through a {mode!r} listen")
        for address in addresses:
            if not loopback(address):
                problems.append(f"{kind} graphics listens on {address!r}, not loopback")
    return problems


def port_isolation_override(root: ET.Element) -> list[str]:
    """No interface may set a port isolation of its own other than "yes".

    libvirt keeps isolated interfaces apart only from each other, and a value
    on the interface wins over the network's: one Machine that says "no" is
    reachable by every neighbour. "yes" repeats what the network decides.
    """
    problems = []
    for position, interface in enumerate(root.findall("./devices/interface"), start=1):
        for port in interface.findall("./port"):
            isolated = port.get("isolated")
            if isolated != "yes":
                problems.append(f"interface {position} sets its port isolation to {isolated!r}")
    return problems


def hostdev_bdfs(root: ET.Element) -> list[str]:
    result: list[str] = []
    for hostdev in root.findall("./devices/hostdev[@type='pci']"):
        address = hostdev.find("./source/address")
        if address is None:
            result.append("<missing>")
            continue
        try:
            domain = int(address.get("domain", "0"), 0)
            bus = int(address.get("bus", "0"), 0)
            slot = int(address.get("slot", "0"), 0)
            function = int(address.get("function", "0"), 0)
        except ValueError:
            result.append("<invalid>")
            continue
        result.append(f"{domain:04x}:{bus:02x}:{slot:02x}.{function:x}")
    return sorted(result)


def other_hostdevs(root: ET.Element) -> list[tuple[str, str]]:
    """Every host device that hostdev_bdfs does not read, because it is not PCI."""
    return sorted((node.get("mode") or "", node.get("type") or "")
                  for node in root.findall("./devices/hostdev") if node.get("type") != "pci")


def cpu_pinning(root: ET.Element) -> list[str]:
    """Which parts of the reviewed CPU pinning a definition has.

    Whether they are there, not which cores they name: libvirt writes CPU
    lists and the topology back in its own form.
    """
    vcpu = root.find("./vcpu")
    parts = {
        "cputune": root.find("./cputune") is not None,
        "disk iothread": any(node.get("iothread") is not None
                             for node in root.findall("./devices/disk/driver")),
        "iothreads": root.find("./iothreads") is not None,
        "topology": root.find("./cpu/topology") is not None,
        "vcpu cpuset": vcpu is not None and vcpu.get("cpuset") is not None,
    }
    return [name for name, there in parts.items() if there]


def disk_inventory(root: ET.Element) -> list[tuple[str, ...]]:
    """Every disk device of the domain: what it is, where it comes from, where it sits.

    The fields below describe the first disk and the first CD-ROM. Without
    this list a second disk in either definition would compare as equal.
    """
    found = []
    for disk in root.findall("./devices/disk"):
        source = disk.find("./source")
        target = disk.find("./target")
        origin = "" if source is None else next(
            (f"{key}={source.get(key)}" for key in ("file", "dev", "dir", "name", "volume", "pool")
             if source.get(key) is not None), "<other>")
        found.append((
            disk.get("device") or "disk",
            disk.get("type") or "",
            origin,
            "" if target is None else target.get("dev") or "",
            "" if target is None else target.get("bus") or "",
        ))
    return sorted(found)


def input_devices(root: ET.Element) -> list[tuple[str | None, str | None]]:
    return sorted((node.get("type"), node.get("bus")) for node in root.findall("./devices/input"))


def qemu_args(root: ET.Element) -> list[str | None]:
    return [node.get("value") for node in root.findall(f"./{{{QEMU}}}commandline/{{{QEMU}}}arg")]


def hyperlab_metadata(root: ET.Element) -> dict[str, str] | None:
    """Read exactly one current or pre-rename managed metadata element."""
    matches = [
        node
        for namespace in HL_NAMESPACES
        for node in root.findall(f"./metadata/{{{namespace}}}instance")
    ]
    if len(matches) > 1:
        raise ValueError("multiple supported HyperLab metadata instances")
    return None if not matches else dict(matches[0].attrib)


def machine_matches(expected: str | None, actual: str | None) -> bool:
    """Allow libvirt to resolve only an explicitly generic q35 request."""
    if expected == "q35":
        return actual == "q35" or (
            actual is not None and Q35_VERSIONED.fullmatch(actual) is not None
        )
    return expected == actual


def contract_value_matches(
    key: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
    allow_legacy_missing_dac_relabel: bool,
    allow_legacy_missing_spice_sound: bool = False,
    allow_legacy_duplex_codec: bool = False,
    allow_legacy_shared_identity: bool = False,
) -> bool:
    if key == "machine":
        return machine_matches(expected[key], actual[key])
    if key in {"secure_boot", "enrolled_keys"}:
        expected_features = (expected["secure_boot"], expected["enrolled_keys"])
        actual_features = (actual["secure_boot"], actual["enrolled_keys"])
        if expected_features == (None, None) and actual_features in {
            (None, None),
            (None, "no"),
            ("no", None),
            ("no", "no"),
            ("yes", "no"),
        }:
            # Firmware auto-selection may publish the selected firmware's
            # capabilities.  Without enrolled keys it still boots unsigned
            # binaries, so it is equivalent to the unconstrained request.
            return True
    if key == "disk_dac_relabel" and allow_legacy_missing_dac_relabel:
        return expected[key] == "no" and actual[key] in {None, "no"}
    if key == "disk_security_labels" and allow_legacy_missing_dac_relabel:
        return expected[key] == [("dac", "no", None)] and (
            actual[key] == [] or actual[key] == expected[key]
        )
    if allow_legacy_missing_spice_sound and key in {
        "sound_model",
        "sound_codec",
        "sound_audio_id",
    }:
        legacy_expected = {
            "sound_model": "ich9",
            "sound_codec": "output",
            "sound_audio_id": "1",
        }
        return expected[key] == legacy_expected[key] and actual[key] is None
    if allow_legacy_shared_identity and key == "domain_seclabels":
        # A Machine defined before its own QEMU identity (ADR 0037 part 2b)
        # has no domain label; any other label is never a legacy one.
        return (len(expected[key]) == 1 and expected[key][0][:2] == ("static", "dac")
                and actual[key] in ([], expected[key]))
    if allow_legacy_duplex_codec and key == "sound_codec":
        # A domain defined before playback-only audio still carries a capture
        # side; it is recognised, never mistaken for the current contract.
        return expected[key] == "output" and actual[key] in {"output", "duplex"}
    return expected[key] == actual[key]


def signature(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()
    metadata_attrs = hyperlab_metadata(root) or {}
    disk = root.find("./devices/disk[@device='disk']")
    disk_source = None if disk is None else disk.find("./source")
    disk_dac_seclabel = (
        None
        if disk_source is None
        else disk_source.find("./seclabel[@model='dac']")
    )
    disk_security_labels = sorted(
        (
            node.get("model"),
            node.get("relabel"),
            text(node, "./label"),
        )
        for node in ([] if disk_source is None else disk_source.findall("./seclabel"))
    )
    disk_driver = None if disk is None else disk.find("./driver")
    disk_target = None if disk is None else disk.find("./target")
    seed = root.find("./devices/disk[@device='cdrom']")
    seed_source = None if seed is None else seed.find("./source")
    seed_target = None if seed is None else seed.find("./target")
    interface = root.find("./devices/interface")
    vsock = root.find("./devices/vsock")
    tpm = root.find("./devices/tpm")
    tpm_backend = None if tpm is None else tpm.find("./backend")
    tpm_source = None if tpm_backend is None else tpm_backend.find("./source")
    qga = root.find("./devices/channel/target[@name='org.qemu.guest_agent.0']")
    graphics = root.find("./devices/graphics[@type='spice']")
    clipboard = None if graphics is None else graphics.find("./clipboard")
    filetransfer = None if graphics is None else graphics.find("./filetransfer")
    sound = root.find("./devices/sound")
    sound_codec = None if sound is None else sound.find("./codec")
    sound_audio = None if sound is None else sound.find("./audio")
    audio = root.find("./devices/audio")
    video = root.find("./devices/video/model")
    balloon = root.find("./devices/memballoon")
    os_type = root.find("./os/type")
    cpu = root.find("./cpu")
    boot = root.find("./os/boot")
    bdfs = hostdev_bdfs(root)
    qemu_commandline = qemu_args(root)
    # Only the two shapes of a lease promise no host device and no pinning.
    is_lease = "gpu-lease" in metadata_attrs
    is_vfio = metadata_attrs.get("device-profile") == "vfio" or bool(bdfs) or bool(qemu_commandline)
    return {
        "name": text(root, "./name"),
        "uuid": text(root, "./uuid"),
        "memory_mb": memory_mib(root, "./memory"),
        "current_memory_mb": memory_mib(root, "./currentMemory"),
        "vcpu": text(root, "./vcpu"),
        "firmware": attr(root, "./os", "firmware"),
        "os_arch": None if os_type is None else os_type.get("arch"),
        "machine": None if os_type is None else os_type.get("machine"),
        "boot": None if boot is None else boot.get("dev"),
        "secure_boot": attr(root, "./os/firmware/feature[@name='secure-boot']", "enabled"),
        "enrolled_keys": attr(root, "./os/firmware/feature[@name='enrolled-keys']", "enabled"),
        "nvram": text(root, "./os/nvram"),
        "cpu_mode": None if cpu is None else cpu.get("mode"),
        "cpu_migratable": None if cpu is None else cpu.get("migratable"),
        "hyperv": root.find("./features/hyperv") is not None,
        "kvm_hidden": attr(root, "./features/kvm/hidden", "state"),
        "ps2": attr(root, "./features/ps2", "state"),
        "disk": None if disk_source is None else disk_source.get("file"),
        "disk_dac_relabel": (
            None if disk_dac_seclabel is None else disk_dac_seclabel.get("relabel")
        ),
        "disk_security_labels": disk_security_labels,
        "disk_format": None if disk_driver is None else disk_driver.get("type"),
        "disk_cache": None if disk_driver is None else disk_driver.get("cache"),
        "disk_discard": None if disk_driver is None else disk_driver.get("discard"),
        "disk_target": None if disk_target is None else disk_target.get("dev"),
        "disk_bus": None if disk_target is None else disk_target.get("bus"),
        "disk_transient": disk is not None and disk.find("./transient") is not None,
        "disks": disk_inventory(root),
        "seed": None if seed_source is None else seed_source.get("file"),
        "seed_target": None if seed_target is None else seed_target.get("dev"),
        "seed_bus": None if seed_target is None else seed_target.get("bus"),
        "seed_readonly": seed is not None and seed.find("./readonly") is not None,
        "network": None if interface is None else attr(interface, "./source", "network"),
        "mac": None if interface is None else attr(interface, "./mac", "address"),
        "network_model": None if interface is None else attr(interface, "./model", "type"),
        # The key vault has none; any other Machine exactly one (ADR 0048).
        "interface_count": len(root.findall("./devices/interface")),
        # A vsock device is a channel to host listeners: only where planned.
        # The context id libvirt assigns at start is not compared.
        "vsock": None if vsock is None else (vsock.get("model"), attr(vsock, "./cid", "auto")),
        "vsock_count": len(root.findall("./devices/vsock")),
        "qga": qga is not None,
        "tpm_model": None if tpm is None else tpm.get("model"),
        "tpm_backend": None if tpm_backend is None else tpm_backend.get("type"),
        "tpm_version": None if tpm_backend is None else tpm_backend.get("version"),
        "tpm_persistent": None if tpm_backend is None else tpm_backend.get("persistent_state"),
        "tpm_path": None if tpm_source is None else tpm_source.get("path"),
        "graphics": None if graphics is None else graphics.get("type"),
        "graphics_count": len(root.findall("./devices/graphics")),
        # The identity QEMU runs as (ADR 0037 part 2): none in shared mode, a
        # static DAC label in per-machine mode. Drift either way is refused.
        "domain_seclabels": sorted(
            (
                node.get("type"),
                node.get("model"),
                node.get("relabel"),
                (node.findtext("./label") or "").strip() or None,
            )
            for node in root.findall("./seclabel")
        ),
        "graphics_listen": graphics_listen(root),
        "graphics_port": None if graphics is None or not is_vfio else graphics.get("port"),
        "graphics_autoport": None if graphics is None else graphics.get("autoport"),
        "clipboard": None if clipboard is None else clipboard.get("copypaste"),
        "filetransfer": None if filetransfer is None else filetransfer.get("enable"),
        "sound_model": None if sound is None else sound.get("model"),
        "sound_codec": None if sound_codec is None else sound_codec.get("type"),
        "sound_audio_id": None if sound_audio is None else sound_audio.get("id"),
        "audio_id": None if audio is None else audio.get("id"),
        "audio_type": None if audio is None else audio.get("type"),
        "video_model": None if video is None else video.get("type"),
        "video_vram": None if video is None else video.get("vram"),
        "inputs": input_devices(root) if is_vfio else None,
        "balloon": None if balloon is None else balloon.get("model"),
        "on_poweroff": text(root, "./on_poweroff"),
        "on_reboot": text(root, "./on_reboot"),
        "on_crash": text(root, "./on_crash"),
        "hostdev_bdfs": bdfs,
        "other_hostdevs": other_hostdevs(root) if is_lease else None,
        "cpu_pinning": cpu_pinning(root) if is_lease else None,
        "qemu_args": qemu_commandline,
        "filesystem_count": len(root.findall("./devices/filesystem")),
        "metadata": metadata_attrs or None,
    }


def drift(expected: dict[str, Any], actual: dict[str, Any], legacy: tuple[bool, ...] = (False,)) -> list[str]:
    """Every managed field on which the actual domain differs; no older contract is taken by default."""
    return [
        f"{key}: expected {expected[key]!r}, got {actual[key]!r}"
        for key in expected
        if not contract_value_matches(key, expected, actual, *legacy)
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected", required=True)
    parser.add_argument("--actual", required=True)
    parser.add_argument("--alternative", help="a second reviewed definition the actual one may match instead")
    parser.add_argument("--allow-legacy-missing-dac-relabel", action="store_true")
    parser.add_argument("--allow-legacy-missing-spice-sound", action="store_true")
    parser.add_argument("--allow-legacy-duplex-codec", action="store_true")
    parser.add_argument("--allow-legacy-shared-identity", action="store_true")
    args = parser.parse_args()
    legacy = (
        args.allow_legacy_missing_dac_relabel,
        args.allow_legacy_missing_spice_sound,
        args.allow_legacy_duplex_codec,
        args.allow_legacy_shared_identity,
    )
    # An older contract is recognised against one definition only: with two,
    # the answer would no longer say what the domain is.
    if args.alternative is not None and any(legacy):
        parser.error("--alternative cannot be used with an --allow-legacy option")
    paths = [("expected", args.expected), ("actual", args.actual)]
    if args.alternative is not None:
        paths.append(("alternative", args.alternative))
    try:
        signatures = {label: signature(Path(path)) for label, path in paths}
        roots = [(label, ET.parse(path).getroot()) for label, path in paths]
    except (OSError, ET.ParseError, ValueError) as exc:
        print(f"domain XML contract cannot be read: {exc}", file=sys.stderr)
        return 2
    refused = False
    for headline, check in (
        ("domain XML exposes a display server beyond loopback:", graphics_exposure),
        ("domain XML lets a Machine turn off its network's port isolation:", port_isolation_override),
    ):
        problems = [f"{label}: {problem}" for label, root in roots for problem in check(root)]
        if problems:
            refused = True
            print(headline, file=sys.stderr)
            for problem in problems:
                print(f"- {problem}", file=sys.stderr)
    if refused:
        return 1
    reports = [("domain XML contract drift:", drift(signatures["expected"], signatures["actual"], legacy))]
    matched = None if reports[0][1] else "expected"
    if matched is None and args.alternative is not None:
        reports.append(("domain XML contract drift from the alternative:",
                        drift(signatures["alternative"], signatures["actual"])))
        matched = None if reports[1][1] else "alternative"
    if matched is None:
        for headline, errors in reports:
            print(headline, file=sys.stderr)
            for error in errors:
                print(f"- {error}", file=sys.stderr)
        return 1
    print("domain XML contract: OK" + ("" if args.alternative is None else f" ({matched})"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
