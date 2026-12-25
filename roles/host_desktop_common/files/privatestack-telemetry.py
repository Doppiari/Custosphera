#!/usr/bin/env python3
"""Read-only host telemetry bridge for the shared HyperLab Shell."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


WPCTL = Path("/usr/bin/wpctl")

# The kernel's own name for this host, set at boot from /etc/hostname.
HOSTNAME = Path("/proc/sys/kernel/hostname")

# RFC 1123: dot-separated labels of letters, digits and inner hyphens,
# at most 63 characters each and 253 in all.
HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
HOST_NAME_MAXIMUM = 253


def payload(
    text: str,
    tooltip: str = "",
    status_class: str = "",
    detail: str = "",
    **structured: object,
) -> dict[str, object]:
    """Return the narrow presentation object consumed by Quickshell.

    ``detail`` names the scope of the reading (sensor, interface, sink) so the
    shell can label a value without parsing the tooltip prose. ``structured``
    carries the machine-readable form of the same reading -- an audio level as
    a number, a battery as a presence flag -- so no consumer ever has to parse
    a localized percentage back out of display text.
    """
    return {
        "text": text,
        "tooltip": tooltip,
        "class": status_class,
        "detail": detail,
        **structured,
    }


def read_text(path: Path) -> str | None:
    """Read a small kernel/userspace status file without mutating it."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def temperature_value(raw: str | None) -> float | None:
    if raw is None:
        return None

    try:
        value = float(raw)
    except ValueError:
        return None

    if value > 1000:
        value /= 1000.0

    if not 0.0 < value < 150.0:
        return None

    return value


def temperature_payload() -> dict[str, str]:
    candidates: list[tuple[float, str]] = []

    thermal_root = Path("/sys/class/thermal")
    for zone in sorted(thermal_root.glob("thermal_zone*")):
        value = temperature_value(read_text(zone / "temp"))
        if value is None:
            continue

        source = read_text(zone / "type") or zone.name
        candidates.append((value, source))

    hwmon_root = Path("/sys/class/hwmon")
    for input_path in sorted(hwmon_root.glob("hwmon*/temp*_input")):
        value = temperature_value(read_text(input_path))
        if value is None:
            continue

        chip = read_text(input_path.parent / "name") or input_path.parent.name
        label_path = input_path.with_name(
            input_path.name.replace("_input", "_label")
        )
        label = read_text(label_path) or input_path.stem
        candidates.append((value, f"{chip} {label}".strip()))

    if not candidates:
        return payload(
            "—",
            "No readable host temperature sensor",
            "unavailable",
        )

    preferred_words = (
        "cpu",
        "core",
        "package",
        "x86",
        "tctl",
        "tdie",
        "acpitz",
    )

    preferred = [
        item
        for item in candidates
        if any(
            word in item[1].lower()
            for word in preferred_words
        )
    ]

    selected = max(preferred or candidates, key=lambda item: item[0])
    value, source = selected

    if value >= 82:
        status_class = "critical"
    elif value >= 75:
        status_class = "warning"
    else:
        status_class = ""

    return payload(
        f"{value:.0f}°C",
        f"Host temperature: {value:.1f}°C ({source})",
        status_class,
        source,
    )


def default_interface() -> str | None:
    route = read_text(Path("/proc/net/route"))
    if route is None:
        return None

    for line in route.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[1] != "00000000":
            continue

        try:
            flags = int(fields[3], 16)
        except ValueError:
            continue

        if flags & 0x1:
            return fields[0]

    return None


def network_payload() -> dict[str, object]:
    interface = default_interface()

    if not interface:
        return payload(
            "offline",
            "No active default network route",
            "warning",
            kind="offline",
        )

    device = Path("/sys/class/net") / interface
    state = read_text(device / "operstate") or "unknown"
    wireless = (device / "wireless").exists()

    if state != "up":
        return payload(
            "offline",
            f"Default interface {interface}: {state}",
            "warning",
            f"{interface} {state}",
            kind="offline",
        )

    link = "wifi" if wireless else "wired"

    return payload(
        link,
        f"Default interface: {interface}",
        "",
        f"{interface} up",
        kind=link,
    )


AUDIO_MAXIMUM = 125


def audio_payload() -> dict[str, object]:
    unknown = {"percent": None, "muted": None, "maximum": AUDIO_MAXIMUM}

    if not WPCTL.is_file():
        return payload(
            "—",
            "wpctl is unavailable",
            "unavailable",
            **unknown,
        )

    try:
        result = subprocess.run(
            [
                str(WPCTL),
                "get-volume",
                "@DEFAULT_AUDIO_SINK@",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return payload(
            "—",
            "Default audio sink is unavailable",
            "unavailable",
            **unknown,
        )

    if result.returncode != 0:
        return payload(
            "—",
            "Default audio sink is unavailable",
            "unavailable",
            **unknown,
        )

    match = re.search(
        r"Volume:\s*([0-9]+(?:\.[0-9]+)?)",
        result.stdout,
    )

    if match is None:
        return payload(
            "—",
            "Unable to parse default audio volume",
            "unavailable",
            **unknown,
        )

    percent = round(float(match.group(1)) * 100)
    percent = max(0, min(percent, AUDIO_MAXIMUM))
    muted = "[MUTED]" in result.stdout.upper()

    if muted:
        return payload(
            "mute",
            f"Default audio sink: muted ({percent}%)",
            "warning",
            "default sink",
            percent=percent,
            muted=True,
            maximum=AUDIO_MAXIMUM,
        )

    return payload(
        f"{percent}%",
        f"Default audio sink: {percent}%",
        "",
        "default sink",
        percent=percent,
        muted=False,
        maximum=AUDIO_MAXIMUM,
    )


def battery_payload() -> dict[str, object]:
    batteries = sorted(
        Path("/sys/class/power_supply").glob("BAT*")
    )

    # A host with no battery is a different fact from a battery that cannot
    # be read, so presence is reported explicitly instead of inferred from an
    # unavailable reading.
    if not batteries:
        return payload(
            "—",
            "No battery exposed by this host",
            "unavailable",
            "no battery",
            present=False,
        )

    battery = batteries[0]
    capacity_raw = read_text(battery / "capacity")
    status = read_text(battery / "status") or "Unknown"

    try:
        capacity = int(capacity_raw or "")
    except ValueError:
        return payload(
            "—",
            "Battery capacity is unavailable",
            "unavailable",
            present=True,
        )

    capacity = max(0, min(capacity, 100))

    if capacity <= 10:
        status_class = "critical"
    elif capacity <= 25:
        status_class = "warning"
    else:
        status_class = ""

    return payload(
        f"{capacity}%",
        f"Battery: {capacity}% ({status})",
        status_class,
        status,
        present=True,
        capacity=capacity,
    )


def host_name(raw: str) -> str | None:
    """Return ``raw`` as a host name only when it is one.

    The kernel ends the value with one newline. Anything else around it,
    and every value that is not an RFC 1123 name (the kernel's "(none)"
    included), is refused rather than trimmed into a name.
    """
    name = raw.removesuffix("\n")

    if not 0 < len(name) <= HOST_NAME_MAXIMUM:
        return None

    if not all(HOST_LABEL.fullmatch(label) for label in name.split(".")):
        return None

    return name


def host_payload() -> dict[str, object]:
    try:
        raw = HOSTNAME.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raw = ""

    name = host_name(raw)

    if name is None:
        return payload(
            "—",
            "The host name could not be read",
            "unavailable",
            name=None,
        )

    return payload(
        name,
        f"Host name: {name}",
        "",
        "kernel host name",
        name=name,
    )


def integrated_only(proc: Path, devices_root: Path = Path("/sys/devices")) -> bool:
    # Inspect the Quickshell parent after the desktop scene graph has opened
    # its render device. The wallpaper reuses that existing OpenGL context.
    address = ""
    try:
        for descriptor in (proc / "fd").iterdir():
            try:
                target = str(descriptor.readlink())
            except FileNotFoundError:
                continue  # An unrelated descriptor may close during the scan.
            if target.startswith(("/dev/nvidia", "/dev/kfd")):
                return False
            if not target.startswith("/dev/dri/"):
                continue
            info_path = proc / "fdinfo" / descriptor.name
            if info_path.is_symlink():
                return False
            identity_fields: dict[str, str] = {}
            for line in info_path.read_text().splitlines():
                key, separator, value = line.partition(":")
                key = key.strip()
                if key not in ("drm-driver", "drm-pdev"):
                    continue
                if not separator or key in identity_fields:
                    return False
                identity_fields[key] = value.strip()
            if identity_fields.get("drm-driver") not in ("i915", "xe"):
                return False
            device_address = identity_fields.get("drm-pdev")
            if not device_address or (address and address != device_address):
                return False
            address = device_address

        # A reviewed laptop's integrated display is Intel's boot VGA on
        # the root bus. A GPU behind a PCI bridge cannot match this path.
        if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", address):
            return False
        device = devices_root / ("pci" + address.rsplit(":", 1)[0]) / address
        if device.resolve(strict=True) != device:
            return False
        identity = {"vendor": "0x8086", "boot_vga": "1"}
        return all(not (device / field).is_symlink() and read_text(device / field) == value
                   for field, value in identity.items())
    except (OSError, UnicodeError):
        return False


def snapshot() -> dict[str, dict[str, object] | bool]:
    """Build one compositor-independent telemetry snapshot."""
    result: dict[str, dict[str, object] | bool] = {
        "temperature": temperature_payload(),
        "network": network_payload(),
        "audio": audio_payload(),
        "battery": battery_payload(),
        "host": host_payload(),
    }
    if os.environ.get("CUSTOSPHERA_GUARDIAN_MOTION") in ("subtle", "full"):
        result["guardian_gpu"] = integrated_only(Path("/proc") / str(os.getppid()))
    return result


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] != "snapshot":
        print(
            "usage: privatestack-telemetry snapshot",
            file=sys.stderr,
        )
        return 2

    print(
        json.dumps(
            snapshot(),
            separators=(",", ":"),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
