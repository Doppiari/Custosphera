#!/usr/bin/env python3
"""Resolve focused host surfaces to reviewed HyperLab trust provenance.

Security boundary:

* compositor metadata identifies a HOST PROCESS only;
* a HyperLab launcher registration binds that process to a managed VM;
* the VM specification supplies network_profile;
* network_profile maps to the visual trust identity.

Window title, guest application name, guest-supplied app metadata and wallpaper
content are never trust authority.

A process running on the host does not establish the provenance of the
content in its window either: a terminal may hold an SSH session, a viewer
may show any machine. A window without a verified registration therefore
has no identity and no permission to drive trust presentation, unless the
host proves from passive evidence which product Machine it reaches:

* the transport is recognised by its real executable (/proc/PID/exe),
  never by its name, title or app id;
* a terminal transport belongs to the window only through the window
  process's one controlling-terminal session; a viewer only when it is the
  focused process itself;
* the destination is proven without running anything: the established TCP
  peer of an SSH session against the Machine's runtime inventory address,
  its network's subnet and the bridge neighbour entry carrying the
  Machine's MAC; the domain of a strictly parsed viewer or console command
  on the system libvirt; the SPICE socket of the domain that holds the
  Looking Glass device.

Anything not proven (an unmatched or ambiguous destination, a proxy, a
multiplexer, a process the host cannot inspect, two sessions in one window
process) keeps the unverified answer. Only the genuinely empty snapshot (no
PID, app id or window id: nothing has focus) is the host desktop.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

import yaml


SCHEMA_VERSION = 1
GENERATED_SPECS = ".generated"
MANAGED_MACHINE_TAG = "managed-machine"

TRUST_IDENTITIES = (
    "clean",
    "dev",
    "services",
    "dirty",
    "lab",
)

MANAGED_SURFACE_KINDS = (
    "looking-glass",
    "spice-console",
    "ssh",
)

EXPECTED_EXECUTABLES = {
    "looking-glass": "/usr/local/bin/looking-glass-client",
    "spice-console": "/usr/bin/virt-viewer",
    "ssh": "/usr/bin/foot",
}

# These identifiers are only a fail-closed hint that an unregistered surface
# looks like a managed transport. They NEVER assign trust.
MANAGED_APP_HINTS = {
    "hyperlab-managed-ssh",
    "looking-glass",
    "looking-glass-client",
    "virt-viewer",
    "remote-viewer",
}

REGISTRY_KEYS = {
    "version",
    "entries",
}

ENTRY_KEYS = {
    "pid",
    "process_start_ticks",
    "executable",
    "surface_kind",
    "domain",
    "spec_sha256",
    "registered_by",
}

SURFACE_KEYS = {
    "pid",
    "app_id",
    "window_id",
    "title",
}


# Stream mode answers one correlated request per line. A request larger than
# this is not a focus snapshot and is refused without being parsed.
STREAM_REQUEST_KEYS = {
    "request",
    "surface",
}

STREAM_LINE_LIMIT = 16384

STREAM_REASON_LIMIT = 240


# Transports recognised in a window nobody registered, by the real path of
# the process executable. A process named like one of them, with another
# executable, is not one of them.
DETECTED_EXECUTABLES = {
    "/usr/bin/ssh": "ssh",
    "/usr/bin/virsh": "virsh",
    "/usr/bin/virt-viewer": "virt-viewer",
    "/usr/bin/remote-viewer": "remote-viewer",
    "/usr/local/bin/looking-glass-client": "looking-glass-client",
    "/usr/bin/tmux": "multiplexer",
    "/usr/bin/screen": "multiplexer",
}

# Arch installs screen as a versioned binary behind /usr/bin/screen.
VERSIONED_MULTIPLEXER = re.compile(r"/usr/bin/screen-[0-9][0-9.]*")

# Transports that draw in the terminal of the session that runs them.
TERMINAL_TRANSPORTS = ("ssh", "virsh")

# Viewers map a surface of their own: they count only for that surface.
VIEWER_TRANSPORTS = ("virt-viewer", "remote-viewer", "looking-glass-client")

DETECTED_SURFACE_KINDS = {
    "ssh": "ssh",
    "virsh": "serial-console",
    "virt-viewer": "spice-console",
    "remote-viewer": "spice-console",
    "looking-glass-client": "looking-glass",
}

SYSTEM_LIBVIRT = "qemu:///system"

MACHINE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")

NETWORKS_FILE = "group_vars/all/networks.yml"
LOOKING_GLASS_FILE = "group_vars/all/looking-glass.yml"

# /proc/net/tcp state of an established connection.
TCP_ESTABLISHED = "01"

# /proc/net/arp flag of a complete neighbour entry.
ARP_COMPLETE = 0x2

# /proc/net/unix flag of a listening socket (__SO_ACCEPTCON).
UNIX_LISTENING = 0x10000


class ProvenanceError(ValueError):
    pass


class TransportRefused(ProvenanceError):
    """A transport was found but its destination could not be proven."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ProvenanceError(message)


def sha256(path: Path) -> str:
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        value = yaml.safe_load(
            path.read_text(encoding="utf-8")
        )
    except (
        OSError,
        UnicodeDecodeError,
        yaml.YAMLError,
    ) as exc:
        raise ProvenanceError(
            f"cannot read YAML: {path}: {exc}"
        ) from exc

    require(
        isinstance(value, dict),
        f"YAML document is not a mapping: {path}",
    )

    return value


def proc_start_ticks(
    proc_root: Path,
    pid: int,
) -> str:
    stat_path = proc_root / str(pid) / "stat"

    try:
        text = stat_path.read_text(
            encoding="utf-8"
        ).strip()
    except OSError as exc:
        raise ProvenanceError(
            f"process stat unavailable for pid {pid}"
        ) from exc

    # /proc/PID/stat field 2 is wrapped in parentheses and may contain spaces.
    close = text.rfind(")")

    require(
        close >= 0,
        f"invalid process stat for pid {pid}",
    )

    remainder = text[close + 2:].split()

    # remainder[0] is original field 3 (state).
    # Original field 22 (starttime) is therefore remainder[19].
    require(
        len(remainder) > 19,
        f"process stat too short for pid {pid}",
    )

    value = remainder[19]

    require(
        value.isdigit(),
        f"invalid process start time for pid {pid}",
    )

    return value


def proc_executable(
    proc_root: Path,
    pid: int,
) -> str:
    path = proc_root / str(pid) / "exe"

    try:
        return str(path.resolve(strict=True))
    except OSError as exc:
        raise ProvenanceError(
            f"process executable unavailable for pid {pid}"
        ) from exc


def validate_surface(
    value: dict[str, Any],
) -> dict[str, Any]:
    require(
        isinstance(value, dict),
        "surface payload must be a mapping",
    )

    unknown = set(value) - SURFACE_KEYS

    require(
        not unknown,
        f"surface payload has unexpected keys: {sorted(unknown)}",
    )

    pid = value.get("pid")

    if pid is not None:
        require(
            isinstance(pid, int)
            and not isinstance(pid, bool)
            and pid > 0,
            "surface pid must be a positive integer or null",
        )

    for key in (
        "app_id",
        "window_id",
        "title",
    ):
        raw = value.get(key)

        require(
            raw is None or isinstance(raw, str),
            f"surface {key} must be string or null",
        )

    return {
        "pid": pid,
        "app_id": value.get("app_id") or "",
        "window_id": value.get("window_id") or "",
        # Intentionally retained only for diagnostics.
        "title": value.get("title") or "",
    }


def secure_registry_file(
    path: Path,
) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ProvenanceError(
            f"surface registry missing: {path}"
        ) from exc
    except OSError as exc:
        raise ProvenanceError(
            f"cannot inspect surface registry: {path}"
        ) from exc

    require(
        not stat.S_ISLNK(info.st_mode),
        "surface registry must not be a symlink",
    )

    require(
        stat.S_ISREG(info.st_mode),
        "surface registry must be a regular file",
    )

    require(
        info.st_uid == os.getuid(),
        "surface registry must be owned by current user",
    )

    require(
        stat.S_IMODE(info.st_mode) == 0o600,
        "surface registry mode must be exactly 0600",
    )


def load_registry(
    path: Path,
) -> dict[str, Any]:
    secure_registry_file(path)

    try:
        value = json.loads(
            path.read_text(encoding="utf-8")
        )
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        raise ProvenanceError(
            f"invalid surface registry: {path}"
        ) from exc

    require(
        isinstance(value, dict),
        "surface registry must be a mapping",
    )

    require(
        set(value) == REGISTRY_KEYS,
        "surface registry key set changed",
    )

    require(
        value["version"] == 1,
        "unsupported surface registry version",
    )

    entries = value["entries"]

    require(
        isinstance(entries, list),
        "surface registry entries must be a list",
    )

    seen_pids: set[int] = set()

    for entry in entries:
        require(
            isinstance(entry, dict),
            "surface registry entry must be mapping",
        )

        require(
            set(entry) == ENTRY_KEYS,
            "surface registry entry key set changed",
        )

        pid = entry["pid"]

        require(
            isinstance(pid, int)
            and not isinstance(pid, bool)
            and pid > 0,
            "registry pid must be positive integer",
        )

        require(
            pid not in seen_pids,
            f"duplicate registry pid: {pid}",
        )

        seen_pids.add(pid)

        require(
            isinstance(
                entry["process_start_ticks"],
                str,
            )
            and entry["process_start_ticks"].isdigit(),
            "invalid registered process start time",
        )

        require(
            entry["surface_kind"]
            in MANAGED_SURFACE_KINDS,
            "unsupported managed surface kind",
        )

        require(
            entry["executable"]
            == EXPECTED_EXECUTABLES[
                entry["surface_kind"]
            ],
            "registered executable does not match surface kind",
        )

        require(
            isinstance(entry["domain"], str)
            and entry["domain"],
            "registered domain missing",
        )

        require(
            isinstance(entry["spec_sha256"], str)
            and len(entry["spec_sha256"]) == 64
            and all(
                char in "0123456789abcdef"
                for char in entry["spec_sha256"]
            ),
            "invalid registered spec sha256",
        )

        require(
            entry["registered_by"]
            == "hyperlabctl",
            "unreviewed provenance registrar",
        )

    return value


def optional_registry(
    path: Path | None,
) -> dict[str, Any]:
    if path is None or not path.exists():
        return {
            "version": 1,
            "entries": [],
        }

    return load_registry(path)


def registry_entry_for_pid(
    registry: dict[str, Any],
    pid: int,
) -> dict[str, Any] | None:
    matches = [
        entry
        for entry in registry["entries"]
        if entry["pid"] == pid
    ]

    require(
        len(matches) <= 1,
        "multiple provenance entries for focused pid",
    )

    return matches[0] if matches else None


def spec_for_domain(
    repo: Path,
    domain: str,
) -> tuple[Path, dict[str, Any]]:
    vm_specs = repo / "vm-specs"

    require(
        vm_specs.is_dir(),
        f"vm-specs directory missing: {vm_specs}",
    )

    matches: list[tuple[Path, dict[str, Any]]] = []

    # Checked-in fixtures live in vm-specs/; product Machines are projected
    # into vm-specs/.generated/ from their records. A generated spec counts
    # only as a projected Machine, and a name may resolve to one spec only.
    candidates = [(path, False) for path in sorted(vm_specs.glob("*.yml"))]
    generated = vm_specs / GENERATED_SPECS
    if generated.is_dir() and not generated.is_symlink():
        candidates += [(path, True) for path in sorted(generated.glob("*.yml"))]

    for path, projected in candidates:
        if path.is_symlink() or not path.is_file():
            continue

        spec = load_yaml(path)

        if spec.get("name") != domain:
            continue

        tags = spec.get("tags")
        if projected and not (
            isinstance(tags, list) and MANAGED_MACHINE_TAG in tags
        ):
            continue

        matches.append((path, spec))

    require(
        len(matches) == 1,
        (
            "domain must resolve to exactly one "
            f"reviewed VM specification: {domain}"
        ),
    )

    return matches[0]


def managed_hint(
    app_id: str,
) -> bool:
    normalized = app_id.strip().lower()

    return normalized in MANAGED_APP_HINTS


def unresolved(
    *,
    surface: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "resolved": False,
        "presentation_identity": "host",
        "trust": None,
        "trust_source": None,
        "surface_class": "managed-unresolved",
        "reason": reason,
        "pid": surface["pid"],
        "domain": None,
        "network_profile": None,
        "guest_metadata_authoritative": False,
        "wallpaper_allowed": False,
        "rgb_allowed": False,
    }


def unverified(
    *,
    surface: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    # The same neutral, fail-closed shape as an unresolved managed surface;
    # its class says that nothing claimed it, rather than that a claim failed.
    return {
        **unresolved(
            surface=surface,
            reason=reason,
        ),
        "surface_class": "unverified-window",
    }


def empty_snapshot(
    surface: dict[str, Any],
) -> bool:
    return (
        surface["pid"] is None
        and surface["app_id"] == ""
        and surface["window_id"] == ""
    )


def host_native(
    *,
    surface: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    require(
        empty_snapshot(surface),
        "host-native provenance is only for the empty desktop",
    )

    return {
        "schema": SCHEMA_VERSION,
        "resolved": True,
        "presentation_identity": "host",
        "trust": "host",
        "trust_source": "host-native",
        "surface_class": "host-native",
        "reason": reason,
        "pid": surface["pid"],
        "domain": None,
        "network_profile": None,
        "guest_metadata_authoritative": False,
        "wallpaper_allowed": True,
        "rgb_allowed": True,
    }


# ------------------------------------------------------ detected transports


def derive_mac(name: str) -> str:
    """The MAC the guest lifecycle gives a Machine (tools/guest_plan.py)."""
    digest = hashlib.sha256(f"hyperlab:{name}".encode()).digest()
    return "52:54:00:" + ":".join(f"{byte:02x}" for byte in digest[:3])


def default_runtime_dir() -> Path:
    value = os.environ.get("XDG_RUNTIME_DIR")
    return Path(value) if value else Path(f"/run/user/{os.getuid()}")


def read_process(
    proc_root: Path,
    pid: int,
) -> tuple[int, int, int] | None:
    """(ppid, session, tty_nr) of one process; None once it has exited."""
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("process-table-unreadable") from exc

    close = text.rfind(")")
    fields = text[close + 2:].split() if close >= 0 else []

    # fields[0] is field 3 (state): ppid, pgrp, session, tty_nr follow.
    if len(fields) < 5 or not all(
        re.fullmatch(r"-?[0-9]+", value) for value in fields[1:5]
    ):
        raise TransportRefused("process-table-unreadable")

    return int(fields[1]), int(fields[3]), int(fields[4])


def process_table(
    proc_root: Path,
) -> dict[int, tuple[int, int, int]]:
    try:
        names = [entry.name for entry in proc_root.iterdir()]
    except OSError as exc:
        raise TransportRefused("process-table-unreadable") from exc

    table: dict[int, tuple[int, int, int]] = {}

    for name in names:
        if not name.isdigit():
            continue
        row = read_process(proc_root, int(name))
        if row is not None:
            table[int(name)] = row

    return table


def transport_kind(executable: str) -> str | None:
    if VERSIONED_MULTIPLEXER.fullmatch(executable):
        return "multiplexer"
    return DETECTED_EXECUTABLES.get(executable)


def inspect_process(
    proc_root: Path,
    pid: int,
) -> str | None:
    """The transport kind of one process the operator owns.

    A process of another user, or one whose executable cannot be read
    (another uid, a setuid helper such as sudo, a deleted binary), could be
    any transport: it refuses the window rather than being skipped.
    """
    try:
        status = (proc_root / str(pid) / "status").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("descendant-not-inspectable") from exc

    uids = [
        line.split()[1:]
        for line in status.splitlines()
        if line.startswith("Uid:")
    ]

    if len(uids) != 1 or uids[0] != [str(os.getuid())] * 4:
        raise TransportRefused("descendant-not-inspectable")

    try:
        executable = proc_executable(proc_root, pid)
    except ProvenanceError as exc:
        raise TransportRefused("descendant-not-inspectable") from exc

    return transport_kind(executable)


def process_argv(
    proc_root: Path,
    pid: int,
) -> list[str]:
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError as exc:
        raise TransportRefused("arguments-unreadable") from exc

    try:
        argv = raw.decode("utf-8").split("\0")
    except UnicodeDecodeError as exc:
        raise TransportRefused("arguments-unreadable") from exc

    if argv and argv[-1] == "":
        argv.pop()

    return argv


def socket_inodes(
    proc_root: Path,
    pid: int,
) -> list[str]:
    """Targets of every open descriptor of one process."""
    directory = proc_root / str(pid) / "fd"

    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        raise TransportRefused("descriptors-unreadable") from exc

    targets: list[str] = []

    for entry in entries:
        try:
            targets.append(os.readlink(entry))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise TransportRefused("descriptors-unreadable") from exc

    return targets


def proc_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """An address column of /proc/net/tcp{,6}, in host byte order words."""
    raw = bytes.fromhex(value)

    if len(raw) not in (4, 16):
        raise ValueError("address length")

    words = b"".join(
        int.from_bytes(raw[index:index + 4], sys.byteorder).to_bytes(4, "big")
        for index in range(0, len(raw), 4)
    )

    if len(words) == 4:
        return ipaddress.IPv4Address(words)

    address = ipaddress.IPv6Address(words)
    return address.ipv4_mapped or address


def established_peers(
    proc_root: Path,
    pid: int,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Remote addresses of the established TCP sockets one process holds."""
    inodes = {
        target[len("socket:["):-1]
        for target in socket_inodes(proc_root, pid)
        if target.startswith("socket:[") and target.endswith("]")
    }

    peers: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []

    for table in ("tcp", "tcp6"):
        path = proc_root / str(pid) / "net" / table
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[1:]
        except FileNotFoundError:
            if table == "tcp6":
                continue
            raise TransportRefused("sockets-unreadable") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise TransportRefused("sockets-unreadable") from exc

        for line in lines:
            fields = line.split()
            if len(fields) < 10 or fields[9] not in inodes:
                continue
            if fields[3] != TCP_ESTABLISHED:
                continue
            try:
                peers.append(proc_address(fields[2].split(":")[0]))
            except ValueError as exc:
                raise TransportRefused("sockets-unreadable") from exc

    return peers


def listening_unix_paths(
    proc_root: Path,
    pid: int,
) -> set[str]:
    path = proc_root / str(pid) / "net" / "unix"

    try:
        lines = path.read_text(encoding="utf-8").splitlines()[1:]
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("sockets-unreadable") from exc

    paths: set[str] = set()

    for line in lines:
        fields = line.split()
        if len(fields) < 8:
            continue
        try:
            flags = int(fields[3], 16)
        except ValueError:
            continue
        if flags & UNIX_LISTENING:
            paths.add(fields[7])

    return paths


class DetectionContext:
    """Host-owned facts one request reads at most once."""

    def __init__(
        self,
        *,
        repo: Path,
        proc_root: Path,
        runtime_dir: Path,
    ) -> None:
        self.repo = repo
        self.proc_root = proc_root
        self.runtime_dir = runtime_dir
        self._machines: dict[str, list[tuple[Path, dict[str, Any]]]] | None = None
        self._networks: dict[str, tuple[Any, str]] | None = None
        self._looking_glass: tuple[str, Path] | None = None

    def machines(self) -> dict[str, list[tuple[Path, dict[str, Any]]]]:
        """Every reviewed specification by name, as spec_for_domain reads them."""
        if self._machines is not None:
            return self._machines

        vm_specs = self.repo / "vm-specs"
        if not vm_specs.is_dir():
            raise TransportRefused("machine-table-unavailable")

        candidates = [(path, False) for path in sorted(vm_specs.glob("*.yml"))]
        generated = vm_specs / GENERATED_SPECS
        if generated.is_dir() and not generated.is_symlink():
            candidates += [(path, True) for path in sorted(generated.glob("*.yml"))]

        machines: dict[str, list[tuple[Path, dict[str, Any]]]] = {}

        for path, projected in candidates:
            if path.is_symlink() or not path.is_file():
                continue
            try:
                spec = load_yaml(path)
            except ProvenanceError as exc:
                raise TransportRefused("machine-table-unavailable") from exc
            name = spec.get("name")
            tags = spec.get("tags")
            if projected and not (isinstance(tags, list) and MANAGED_MACHINE_TAG in tags):
                continue
            if isinstance(name, str) and name:
                machines.setdefault(name, []).append((path, spec))

        self._machines = machines
        return machines

    def machine(self, name: str) -> tuple[Path, dict[str, Any]]:
        matches = self.machines().get(name, [])
        if not matches:
            raise TransportRefused("destination-unmatched")
        if len(matches) != 1:
            raise TransportRefused("destination-ambiguous")
        return matches[0]

    def networks(self) -> dict[str, tuple[Any, str]]:
        """network name -> (subnet, bridge) from the reviewed network file."""
        if self._networks is not None:
            return self._networks

        try:
            document = load_yaml(self.repo / NETWORKS_FILE)
        except ProvenanceError as exc:
            raise TransportRefused("network-table-unavailable") from exc

        rows = document.get("network_domains")
        if not isinstance(rows, list):
            raise TransportRefused("network-table-unavailable")

        networks: dict[str, tuple[Any, str]] = {}

        for row in rows:
            if not isinstance(row, dict):
                raise TransportRefused("network-table-unavailable")
            name, bridge = row.get("name"), row.get("bridge")
            try:
                subnet = ipaddress.ip_network(str(row.get("subnet")))
            except ValueError as exc:
                raise TransportRefused("network-table-unavailable") from exc
            if not isinstance(name, str) or not isinstance(bridge, str) or name in networks:
                raise TransportRefused("network-table-unavailable")
            networks[name] = (subnet, bridge)

        self._networks = networks
        return networks

    def looking_glass(self) -> tuple[str, Path]:
        """(shared-memory device, SPICE socket root) of the host transport."""
        if self._looking_glass is not None:
            return self._looking_glass

        try:
            document = load_yaml(self.repo / LOOKING_GLASS_FILE)
        except ProvenanceError as exc:
            raise TransportRefused("looking-glass-contract-unavailable") from exc

        device = document.get("hyperlab_looking_glass_device")
        root = document.get("hyperlab_looking_glass_spice_socket_dir")

        if not (
            isinstance(device, str) and device.startswith("/")
            and isinstance(root, str) and root.startswith("/")
        ):
            raise TransportRefused("looking-glass-contract-unavailable")

        self._looking_glass = (device, Path(root))
        return self._looking_glass

    def inventory_address(self, name: str) -> ipaddress.IPv4Address | None:
        """The address a Machine's runtime SSH inventory publishes, if any.

        `playbooks/vm-guest-inventory.yml` writes it for the current boot as
        `[workstations]` and one `<name> ansible_host=<address> ...` line.
        """
        if MACHINE_NAME.fullmatch(name) is None:
            return None

        try:
            root = self.runtime_dir.lstat()
        except OSError as exc:
            raise TransportRefused("runtime-directory-unsafe") from exc

        if (
            not stat.S_ISDIR(root.st_mode)
            or root.st_uid != os.getuid()
        ):
            raise TransportRefused("runtime-directory-unsafe")

        path = self.runtime_dir / f"{name}.ini"

        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise TransportRefused("inventory-unsafe") from exc

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise TransportRefused("inventory-unsafe")

        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            raise TransportRefused("inventory-unsafe") from exc

        if len(lines) != 2 or lines[0] != "[workstations]":
            raise TransportRefused("inventory-unsafe")

        tokens = lines[1].split()
        hosts = [token for token in tokens if token.startswith("ansible_host=")]

        if not tokens or tokens[0] != name or len(hosts) != 1:
            raise TransportRefused("inventory-unsafe")

        try:
            return ipaddress.IPv4Address(hosts[0][len("ansible_host="):])
        except ValueError as exc:
            raise TransportRefused("inventory-unsafe") from exc


def destination(
    context: DetectionContext,
    name: str,
    kind: str,
) -> tuple[str, str, Path, str]:
    """(network, domain, spec path, transport) of one proven Machine."""
    path, spec = context.machine(name)
    network = spec.get("network_profile")

    if network not in TRUST_IDENTITIES:
        raise TransportRefused("unsupported-network-profile")

    if kind == "looking-glass-client" and (
        spec.get("device_profile") != "vfio"
        or spec.get("looking_glass") is not True
    ):
        raise TransportRefused("looking-glass-spec-policy-mismatch")

    return network, name, path, kind


def ssh_destination(
    context: DetectionContext,
    pid: int,
) -> tuple[str, str, Path, str]:
    """The Machine at the far end of one SSH client's own TCP connection.

    Nothing the client was told is used: neither its arguments nor any SSH
    configuration. A client without exactly one established connection
    (still connecting, a ProxyCommand or ProxyJump pipe, a multiplexed
    ControlMaster client, an active forward) proves nothing.
    """
    peers = established_peers(context.proc_root, pid)

    if len(peers) != 1:
        raise TransportRefused("ssh-peer-unproven")

    peer = peers[0]

    if not isinstance(peer, ipaddress.IPv4Address):
        raise TransportRefused("destination-unmatched")

    matches = sorted(
        name
        for name in context.machines()
        if context.inventory_address(name) == peer
    )

    if not matches:
        raise TransportRefused("destination-unmatched")

    if len(matches) != 1:
        raise TransportRefused("destination-ambiguous")

    network, name, path, kind = destination(context, matches[0], "ssh")
    subnet, bridge = context.networks().get(network, (None, ""))

    if subnet is None or peer not in subnet:
        raise TransportRefused("peer-outside-network")

    # The neighbour the connection reaches right now, on that network's
    # bridge, must carry this Machine's MAC: an inventory address left over
    # from an earlier boot names nobody.
    try:
        lines = (context.proc_root / str(pid) / "net" / "arp").read_text(
            encoding="utf-8"
        ).splitlines()[1:]
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("neighbour-table-unreadable") from exc

    entries = [line.split() for line in lines if line.split()[:1] == [str(peer)]]

    if (
        len(entries) != 1
        or len(entries[0]) != 6
        or not re.fullmatch(r"0x[0-9a-fA-F]+", entries[0][2])
        or not int(entries[0][2], 16) & ARP_COMPLETE
        or entries[0][3].lower() != derive_mac(name)
        or entries[0][5] != bridge
    ):
        raise TransportRefused("peer-not-current")

    return network, name, path, kind


def libvirt_domain(
    argv: list[str],
    *,
    flags: tuple[str, ...],
    subcommand: str | None,
) -> str:
    """The one domain of a strictly parsed viewer or console command line.

    Only the system libvirt, named explicitly, holds product Machines; an
    option outside the reviewed set, a second domain or another URI is
    refused rather than interpreted.
    """
    uri: str | None = None
    domains: list[str] = []
    seen_subcommand = subcommand is None
    index = 1

    while index < len(argv):
        value = argv[index]
        index += 1

        if not seen_subcommand:
            if value in ("-c", "--connect") and index < len(argv):
                uri = argv[index]
                index += 1
            elif value.startswith("--connect="):
                uri = value[len("--connect="):]
            elif value == subcommand:
                seen_subcommand = True
            else:
                raise TransportRefused("arguments-unproven")
            continue

        if subcommand is None and value in ("-c", "--connect") and index < len(argv):
            uri = argv[index]
            index += 1
        elif subcommand is None and value.startswith("--connect="):
            uri = value[len("--connect="):]
        elif subcommand is not None and value == "--domain" and index < len(argv):
            domains.append(argv[index])
            index += 1
        elif subcommand is not None and value.startswith("--domain="):
            domains.append(value[len("--domain="):])
        elif value in flags:
            continue
        elif value.startswith("-"):
            raise TransportRefused("arguments-unproven")
        else:
            domains.append(value)

    if not seen_subcommand or uri != SYSTEM_LIBVIRT or len(domains) != 1:
        raise TransportRefused("arguments-unproven")

    return domains[0]


def spice_socket_domain(
    context: DetectionContext,
    socket_path: str,
    listening: set[str],
) -> str | None:
    """The domain whose SPICE socket this is, by the host's socket layout.

    `<root>/<domain>/<domain>.sock` (per-Machine QEMU identity) or
    `<root>/<domain>.sock` (shared identity), and only while a socket is
    listening there.
    """
    _, root = context.looking_glass()
    path = Path(socket_path)

    if socket_path not in listening or not path.name.endswith(".sock"):
        return None

    name = path.name[:-len(".sock")]

    if MACHINE_NAME.fullmatch(name) is None:
        return None

    if path in (root / name / f"{name}.sock", root / f"{name}.sock"):
        return name

    return None


def viewer_destination(
    context: DetectionContext,
    pid: int,
    kind: str,
) -> tuple[str, str, Path, str]:
    if kind == "virt-viewer":
        name = libvirt_domain(
            process_argv(context.proc_root, pid),
            flags=("-w", "--wait", "-r", "--reconnect", "-f", "--full-screen",
                   "-a", "--attach"),
            subcommand=None,
        )
        return destination(context, name, kind)

    listening = listening_unix_paths(context.proc_root, pid)

    if kind == "remote-viewer":
        argv = process_argv(context.proc_root, pid)
        uris = [value for value in argv[1:] if value not in ("-f", "--full-screen")]
        prefix = "spice+unix://"
        if len(uris) != 1 or not uris[0].startswith(prefix):
            # A TCP display port names no domain: every QEMU listens as the
            # same identity, so no host record maps a port to a Machine.
            raise TransportRefused("display-uri-unproven")
        name = spice_socket_domain(context, uris[0][len(prefix):], listening)
        if name is None:
            raise TransportRefused("display-uri-unproven")
        return destination(context, name, kind)

    # Looking Glass: the client must hold the shared-memory device, and the
    # domain that holds it is the one Looking Glass Machine whose SPICE
    # socket is live. Two live ones share no device the host can tell apart.
    device, root = context.looking_glass()

    if device not in socket_inodes(context.proc_root, pid):
        raise TransportRefused("looking-glass-device-not-held")

    holders = sorted(
        name
        for name, specs in context.machines().items()
        if MACHINE_NAME.fullmatch(name)
        and any(
            spec.get("device_profile") == "vfio" and spec.get("looking_glass") is True
            for _, spec in specs
        )
        and any(
            spice_socket_domain(context, str(candidate), listening) == name
            for candidate in (root / name / f"{name}.sock", root / f"{name}.sock")
        )
    )

    if len(holders) != 1:
        raise TransportRefused("looking-glass-holder-unproven")

    return destination(context, holders[0], kind)


def least_trusted(
    destinations: list[tuple[str, str, Path, str]],
) -> tuple[str, str, Path, str]:
    """The least trusted Machine, in the canonical network order."""
    return sorted(
        destinations,
        key=lambda item: (-TRUST_IDENTITIES.index(item[0]), item[1]),
    )[0]


def detect_transport(
    *,
    repo: Path,
    proc_root: Path,
    pid: int,
    runtime_dir: Path,
) -> list[tuple[str, str, Path, str]]:
    """Every Machine the window of `pid` provably reaches; [] for none.

    Raises TransportRefused when the window holds, or may hold, a transport
    whose destination is not proven.
    """
    context = DetectionContext(
        repo=repo,
        proc_root=proc_root,
        runtime_dir=runtime_dir,
    )
    table = process_table(proc_root)

    if pid not in table:
        return []

    try:
        own = transport_kind(proc_executable(proc_root, pid))
    except ProvenanceError:
        own = None

    # A viewer speaks for its own surface only.
    if own in VIEWER_TRANSPORTS:
        return [viewer_destination(context, pid, own)]

    children: dict[int, list[int]] = {}
    for child, (parent, _, _) in table.items():
        children.setdefault(parent, []).append(child)

    # The window's terminal sessions: a direct child of the window process
    # that leads its own session on a controlling terminal. The shell's
    # background queries run without one, and a viewer or a terminal the
    # window process started maps a surface of its own.
    sessions = sorted(
        child
        for child in children.get(pid, [])
        if child != pid
        and table[child][1] == child
        and table[child][2] != 0
    )

    members: list[int] = []
    pending = list(sessions)
    while pending:
        current = pending.pop()
        if current in members:
            continue
        members.append(current)
        pending.extend(children.get(current, []))

    transports: list[tuple[int, str]] = []
    multiplexed = False

    for member in sorted(members):
        kind = inspect_process(proc_root, member)
        if kind == "multiplexer":
            multiplexed = True
        elif kind in TERMINAL_TRANSPORTS:
            transports.append((member, kind))

    # Sessions inside a multiplexer belong to its server, not to the window.
    if multiplexed:
        raise TransportRefused("multiplexer-client")

    if not transports:
        return []

    # Two terminal sessions under one window process: the process draws more
    # than one surface (a terminal server), so none of them can be bound.
    if len(sessions) != 1:
        raise TransportRefused("shared-process")

    found: list[tuple[str, str, Path, str]] = []

    for member, kind in transports:
        if table[member][1] != sessions[0]:
            raise TransportRefused("unattributable-session")
        if kind == "ssh":
            found.append(ssh_destination(context, member))
        else:
            name = libvirt_domain(
                process_argv(proc_root, member),
                flags=("--force", "--safe"),
                subcommand="console",
            )
            found.append(destination(context, name, kind))

    return found


def detected(
    *,
    surface: dict[str, Any],
    destinations: list[tuple[str, str, Path, str]],
) -> dict[str, Any]:
    network, domain, spec_path, kind = least_trusted(destinations)

    return {
        "schema": SCHEMA_VERSION,
        "resolved": True,
        "presentation_identity": network,
        "trust": network,
        "trust_source": "host-owned-vm-spec",
        "surface_class": "detected-guest",
        "surface_kind": DETECTED_SURFACE_KINDS[kind],
        "reason": "detected-transport-resolved",
        "pid": surface["pid"],
        "domain": domain,
        "machines": sorted({item[1] for item in destinations}),
        "network_profile": network,
        "spec": str(spec_path.resolve()),
        "spec_sha256": sha256(spec_path),
        "guest_metadata_authoritative": False,
        "wallpaper_allowed": True,
        "rgb_allowed": True,
    }


def resolve(
    *,
    repo: Path,
    surface: dict[str, Any],
    registry: dict[str, Any],
    proc_root: Path,
    runtime_dir: Path | None = None,
) -> dict[str, Any]:
    surface = validate_surface(surface)

    pid = surface["pid"]

    if pid is None:
        # Nothing has focus: the desktop the host draws itself.
        if empty_snapshot(surface):
            return host_native(
                surface=surface,
                reason="no-focused-client",
            )

        # Without a PID no registration can be verified, so a surface that
        # looks like a managed transport stays unresolved, and any other
        # window stays unverified; neither is HOST.
        if managed_hint(surface["app_id"]):
            return unresolved(
                surface=surface,
                reason="managed-surface-without-pid",
            )

        return unverified(
            surface=surface,
            reason="window-without-pid",
        )

    entry = registry_entry_for_pid(
        registry,
        pid,
    )

    if entry is None:
        # Nobody registered this process. It may still provably reach one
        # product Machine; that proof, never its app id, can name one.
        refusal: str | None = None

        try:
            destinations = detect_transport(
                repo=repo,
                proc_root=proc_root,
                pid=pid,
                runtime_dir=(
                    runtime_dir
                    if runtime_dir is not None
                    else default_runtime_dir()
                ),
            )
        except TransportRefused as exc:
            destinations, refusal = [], exc.code
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            destinations, refusal = [], "detection-failed"

        if destinations:
            return detected(
                surface=surface,
                destinations=destinations,
            )

        if managed_hint(surface["app_id"]):
            answer = unresolved(
                surface=surface,
                reason="managed-surface-not-registered",
            )
        else:
            # The hints only sharpen the reason. An app id no list
            # anticipates is unverified exactly the same way.
            answer = unverified(
                surface=surface,
                reason="unregistered-window",
            )

        # A transport whose destination is not proven changes nothing but
        # the diagnostic: the window stays exactly as unverified.
        if refusal is not None:
            answer["transport_refusal"] = refusal

        return answer

    try:
        observed_start = proc_start_ticks(
            proc_root,
            pid,
        )
        observed_executable = proc_executable(
            proc_root,
            pid,
        )
    except ProvenanceError:
        return unresolved(
            surface=surface,
            reason="registered-process-not-verifiable",
        )

    if (
        observed_start
        != entry["process_start_ticks"]
    ):
        return unresolved(
            surface=surface,
            reason="registered-pid-start-time-mismatch",
        )

    if (
        observed_executable
        != entry["executable"]
    ):
        return unresolved(
            surface=surface,
            reason="registered-executable-mismatch",
        )

    try:
        spec_path, spec = spec_for_domain(
            repo,
            entry["domain"],
        )
    except ProvenanceError:
        return unresolved(
            surface=surface,
            reason="registered-domain-spec-unavailable",
        )

    if sha256(spec_path) != entry["spec_sha256"]:
        return unresolved(
            surface=surface,
            reason="registered-domain-spec-drift",
        )

    if spec.get("name") != entry["domain"]:
        return unresolved(
            surface=surface,
            reason="registered-domain-name-mismatch",
        )

    network = spec.get("network_profile")

    if network not in TRUST_IDENTITIES:
        return unresolved(
            surface=surface,
            reason="unsupported-network-profile",
        )

    if entry["surface_kind"] == "looking-glass":
        if (
            spec.get("device_profile") != "vfio"
            or spec.get("looking_glass") is not True
        ):
            return unresolved(
                surface=surface,
                reason="looking-glass-spec-policy-mismatch",
            )

    return {
        "schema": SCHEMA_VERSION,
        "resolved": True,
        "presentation_identity": network,
        "trust": network,
        "trust_source": "host-owned-vm-spec",
        "surface_class": "managed-guest",
        "surface_kind": entry["surface_kind"],
        "reason": "managed-surface-resolved",
        "pid": pid,
        "domain": entry["domain"],
        "network_profile": network,
        "spec": str(spec_path.resolve()),
        "spec_sha256": entry["spec_sha256"],
        "guest_metadata_authoritative": False,
        "wallpaper_allowed": True,
        "rgb_allowed": True,
    }


def emit(payload: dict[str, Any]) -> None:
    print(
        json.dumps(
            payload,
            separators=(",", ":"),
            sort_keys=True,
        ),
        flush=True,
    )


def stream_answer(
    *,
    repo: Path,
    raw: str,
    registry_path: Path | None,
    proc_root: Path,
) -> dict[str, Any]:
    """Answer one correlated request; never raise for request content.

    Request:  {"request": N, "surface": {pid, app_id, window_id[, title]}}
    Answer:   {"schema": 1, "request": N, "status": "ok", "provenance": {...}}
          or  {"schema": 1, "request": N|null, "status": "unavailable",
               "reason": "..."}

    The registry is re-read for every request, so a registration published
    after this process started, a pruned entry or a tampered registry is
    observed on the next focus event instead of being cached.
    """
    request: int | None = None

    try:
        require(
            len(raw) <= STREAM_LINE_LIMIT,
            "request exceeds the reviewed size",
        )

        try:
            message = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProvenanceError(
                "request is not JSON"
            ) from exc

        require(
            isinstance(message, dict)
            and set(message) == STREAM_REQUEST_KEYS,
            "request key set changed",
        )

        candidate = message["request"]

        require(
            isinstance(candidate, int)
            and not isinstance(candidate, bool)
            and candidate > 0,
            "request id must be a positive integer",
        )

        request = candidate

        payload = resolve(
            repo=repo,
            surface=message["surface"],
            registry=optional_registry(registry_path),
            proc_root=proc_root,
        )
    except (
        OSError,
        ProvenanceError,
        TypeError,
    ) as exc:
        return {
            "schema": SCHEMA_VERSION,
            "request": request,
            "status": "unavailable",
            "reason": str(exc)[:STREAM_REASON_LIMIT],
        }

    return {
        "schema": SCHEMA_VERSION,
        "request": request,
        "status": "ok",
        "provenance": payload,
    }


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )

    parser.add_argument(
        "--proc-root",
        type=Path,
        default=Path("/proc"),
    )

    sub = parser.add_subparsers(
        dest="command",
        required=True,
    )

    sub.add_parser("validate")

    resolve_parser = sub.add_parser("resolve")

    resolve_parser.add_argument(
        "--surface-json",
        required=True,
    )

    resolve_parser.add_argument(
        "--registry",
        type=Path,
        default=None,
    )

    stream_parser = sub.add_parser("stream")

    stream_parser.add_argument(
        "--registry",
        type=Path,
        required=True,
    )

    args = parser.parse_args()

    try:
        if args.command == "validate":
            require(
                (args.repo / "vm-specs").is_dir(),
                "vm-specs directory missing",
            )

            checked = 0

            for path in sorted(
                (args.repo / "vm-specs").glob("*.yml")
            ):
                spec = load_yaml(path)
                network = spec.get("network_profile")

                if network is None:
                    continue

                require(
                    network in TRUST_IDENTITIES,
                    (
                        "VM spec uses unsupported "
                        f"network_profile: {path}: {network}"
                    ),
                )

                checked += 1

            require(
                checked > 0,
                "no reviewed VM specifications found",
            )

            print("SURFACE_PROVENANCE_SCHEMA=1")
            print(
                "SURFACE_PROVENANCE_TRUSTS="
                + ",".join(TRUST_IDENTITIES)
            )
            print(
                "GUEST_METADATA_AUTHORITY=NO"
            )
            print(
                "UNREGISTERED_MANAGED_SURFACE="
                "UNRESOLVED"
            )
            print(
                "UNREGISTERED_WINDOW="
                "UNVERIFIED"
            )
            print(
                "SURFACE_PROVENANCE_RESOLVER=PASS"
            )
            return 0

        if args.command == "stream":
            # One answer per request line, until the shell closes stdin.
            while True:
                line = sys.stdin.readline(STREAM_LINE_LIMIT + 2)
                if not line:
                    break
                # Bound allocation as well as parsing. Drain an oversized
                # line in bounded chunks before accepting another request.
                oversized = len(line.rstrip("\n")) > STREAM_LINE_LIMIT
                if oversized:
                    while line and not line.endswith("\n"):
                        line = sys.stdin.readline(STREAM_LINE_LIMIT + 2)
                    raw = " " * (STREAM_LINE_LIMIT + 1)
                else:
                    raw = line.rstrip("\n")

                if not oversized and not raw.strip():
                    continue

                emit(
                    stream_answer(
                        repo=args.repo,
                        raw=raw,
                        registry_path=args.registry,
                        proc_root=args.proc_root,
                    )
                )

            return 0

        surface = json.loads(
            args.surface_json
        )

        registry = optional_registry(
            args.registry
        )

        payload = resolve(
            repo=args.repo,
            surface=surface,
            registry=registry,
            proc_root=args.proc_root,
        )

        emit(payload)
        return 0

    except (
        json.JSONDecodeError,
        OSError,
        ProvenanceError,
        TypeError,
    ) as exc:
        print(
            f"HyperLab surface provenance: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
