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
may show any machine. A window without a verified registration is named
only from passive evidence the host reads itself, never from a name, a
title or an app id. It takes the network of a product Machine it provably
reaches:

* the transport is recognised by its real executable (/proc/PID/exe),
  never by its name, title or app id;
* a terminal transport belongs to the window only through the window
  process's one controlling-terminal session; a viewer only when it is the
  focused process itself;
* the destination is proven without running anything: the established TCP
  peer of an SSH session against the Machine's runtime inventory address,
  its network's subnet and the bridge neighbour entry carrying the
  Machine's MAC; a connected display peer bound to the system domain PID;
  a shared-memory device mapped by a single system domain.

It is the host's own window (Host) only when the host proves the opposite:
it read every process of the window, and none of them holds a transport the
detector does not attribute, a connection into a Machine network, to a
Machine display or to another user's loopback service, the Looking Glass
device, or a socket of a family the resolver does not read.

Anything not proven either way (an unmatched or ambiguous destination, a
proxy, a multiplexer, a process the host cannot inspect, two sessions in
one window process, an X11 surface, a window without a PID) keeps the
unverified answer. The empty snapshot (no PID, app id or window id: nothing
has focus) is the host desktop.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import socket
import struct
import stat
import sys
from pathlib import Path
from typing import Any, NamedTuple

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
    "xwayland",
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
    "/usr/bin/zellij": "multiplexer",
    "/usr/bin/abduco": "multiplexer",
    # Relays: the session they show runs, or reaches its peer, outside the
    # window's process tree, where nothing here can follow it.
    "/usr/bin/mosh-client": "relay",
    "/usr/bin/systemd-run": "relay",
    "/usr/bin/podman": "relay",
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


class PolicyLoader(yaml.SafeLoader):
    def construct_mapping(self, node: Any, deep: bool = False) -> dict:
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            require(isinstance(key, str) and key not in result, "ambiguous YAML policy key")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def policy_bytes(path: Path, *, owner: int | None = None, private: bool = False,
                 protected_directories: bool = False) -> bytes:
    """The bytes of one policy file, checked on the descriptor they come from.

    No path component may be a link, the file must be a regular file with
    one link (owned by `owner`, writable by nobody else, when given), and
    it must still be the same file once read. Domain records additionally
    require protected directory ownership and modes throughout the path.
    """
    path = path.absolute()
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", directory_flags)
    try:
        for component in (*path.parent.parts[1:], None):
            if protected_directories:
                # Only a trusted owner may rename entries here. A directory
                # others may write is safe only when sticky: then they cannot
                # rename an entry they do not own, and the next entry's owner
                # is checked in its turn.
                info = os.fstat(directory)
                require(info.st_uid in (0, SYSTEM_OWNER)
                        and (not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX),
                        "unsafe policy directory")
            if component is None:
                break
            child = os.open(component, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe policy file")
            if owner is not None:
                require(info.st_uid == owner and not info.st_mode & 0o022, "unsafe file owner or mode")
            if private:
                require(stat.S_IMODE(info.st_mode) == 0o600, "inventory is not private")
            data = stream.read(2**20 + 1)
            try:
                current = path.stat(follow_symlinks=False)
            except FileNotFoundError as exc:
                raise ProvenanceError("policy disappeared during read") from exc
            require(len(data) <= 2**20 and info.st_ctime_ns == os.fstat(fd).st_ctime_ns
                    and os.path.samestat(info, current), "policy changed")
            return data
    finally:
        os.close(directory)


def policy_document(path: Path) -> tuple[dict, str]:
    raw = policy_bytes(path)
    document = yaml.load(raw, Loader=PolicyLoader)
    require(isinstance(document, dict), "policy is not a mapping")
    return document, hashlib.sha256(raw).hexdigest()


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

    xwayland = value.get("xwayland")

    require(
        xwayland is None or isinstance(xwayland, bool),
        "surface xwayland must be a boolean or null",
    )

    return {
        "pid": pid,
        "app_id": value.get("app_id") or "",
        "window_id": value.get("window_id") or "",
        # Intentionally retained only for diagnostics.
        "title": value.get("title") or "",
        # Only the compositor's word that the surface is a Wayland one
        # clears this: a caller that does not say is treated as X11.
        "xwayland": xwayland is not False,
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


def host_window(
    *,
    surface: dict[str, Any],
) -> dict[str, Any]:
    """A Wayland window whose processes the host read and found reaching no Machine."""
    require(
        isinstance(surface["pid"], int)
        and surface["xwayland"] is False,
        "a host window needs the PID of a Wayland surface",
    )

    return {
        "schema": SCHEMA_VERSION,
        "resolved": True,
        "presentation_identity": "host",
        "trust": "host",
        "trust_source": "host-native",
        "surface_class": "host-native",
        "reason": "host-process-no-vm-access",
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


class ProcessState(NamedTuple):
    parent: int
    group: int
    session: int
    tty: int
    foreground: int


def read_process(
    proc_root: Path,
    pid: int,
) -> ProcessState | None:
    """Parent, session, tty, process group and foreground group from proc stat."""
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("process-table-unreadable") from exc

    close = text.rfind(")")
    fields = text[close + 2:].split() if close >= 0 else []

    # fields[0] is field 3 (state): ppid, pgrp, session, tty_nr follow.
    if len(fields) < 6 or not all(
        re.fullmatch(r"-?[0-9]+", value) for value in fields[1:6]
    ):
        raise TransportRefused("process-table-unreadable")

    return ProcessState(*(int(value) for value in fields[1:6]))


def process_table(
    proc_root: Path,
) -> dict[int, ProcessState]:
    try:
        names = [entry.name for entry in proc_root.iterdir()]
    except OSError as exc:
        raise TransportRefused("process-table-unreadable") from exc

    table: dict[int, ProcessState] = {}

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


# libvirt writes one root-owned PID file per running system domain.
DOMAIN_PIDS = Path("/run/libvirt/qemu")
SYSTEM_OWNER = 0

# Terminals whose one window is bound to the one pseudo-terminal master
# they hold. Any other process is not a terminal surface.
TERMINAL_EXECUTABLES = ("/usr/bin/foot",)

# Unix98 pseudo-terminal slaves: majors 136-143, 256 minors each.
PTS_MAJORS = range(136, 144)

# sock_diag over netlink: the kernel's own table of Unix sockets, with the
# peer of every connected socket. Readable without privilege, like `ss -x`.
NETLINK_SOCK_DIAG = 4
SOCK_DIAG_BY_FAMILY = 20
NLMSG_ERROR = 2
NLMSG_DONE = 3
UDIAG_SHOW_NAME = 0x1
UDIAG_SHOW_PEER = 0x4
UNIX_DIAG_NAME = 0
UNIX_DIAG_PEER = 2
UNIX_DIAG_LIMIT = 1 << 20

LOOPBACK = ipaddress.IPv4Address("127.0.0.1")


class UnixSocket(NamedTuple):
    name: str | None
    peer: int | None


def unix_socket_table() -> dict[int, UnixSocket]:
    """inode -> (bound name, peer inode) of every Unix socket of this netns.

    An accepted server socket reports the path its listener is bound to, so
    the peer of a connected client names the server's endpoint.
    """
    request = struct.pack(
        "=BBHIIIII", socket.AF_UNIX, 0, 0, 0xFFFFFFFF, 0,
        UDIAG_SHOW_NAME | UDIAG_SHOW_PEER, 0xFFFFFFFF, 0xFFFFFFFF,
    )
    header = struct.pack("=IHHII", 16 + len(request), SOCK_DIAG_BY_FAMILY, 0x301, 1, 0)
    table: dict[int, UnixSocket] = {}

    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_SOCK_DIAG) as channel:
        channel.settimeout(1.0)
        channel.sendto(header + request, (0, 0))
        while True:
            data = channel.recv(1 << 16)
            require(len(data) > 0, "socket table ended early")
            offset = 0
            while offset + 16 <= len(data):
                length, kind = struct.unpack_from("=IH", data, offset)
                require(16 <= length <= len(data) - offset, "malformed socket table")
                if kind == NLMSG_DONE:
                    return table
                require(kind == SOCK_DIAG_BY_FAMILY, "socket table refused")
                require(length >= 32, "malformed socket table")
                inode = struct.unpack_from("=I", data, offset + 20)[0]
                name: str | None = None
                peer: int | None = None
                cursor = offset + 32
                while cursor + 4 <= offset + length:
                    size, attribute = struct.unpack_from("=HH", data, cursor)
                    require(size >= 4, "malformed socket attribute")
                    payload = data[cursor + 4:cursor + size]
                    if attribute == UNIX_DIAG_NAME:
                        name = payload.split(b"\0", 1)[0].decode("utf-8", "surrogateescape")
                    elif attribute == UNIX_DIAG_PEER and len(payload) == 4:
                        peer = struct.unpack("=I", payload)[0]
                    cursor += (size + 3) & ~3
                table[inode] = UnixSocket(name, peer)
                require(len(table) <= UNIX_DIAG_LIMIT, "socket table too large")
                offset += (length + 3) & ~3


class RunningDomain(NamedTuple):
    pid: int
    uid: int
    displays: frozenset[tuple[str, str]]
    devices: frozenset[str]


SPICE_UNIX = re.compile(r"unix=on,addr=(/[^,]+)(?:,.*)?")
SPICE_TCP = re.compile(r"port=([0-9]{1,5}),addr=127\.0\.0\.1(?:,.*)?")
MEM_PATH = re.compile(r"""["']mem-path["']\s*:\s*["']([^"']+)["']""")


def domain_pid_record(name: str) -> int | None:
    """The PID libvirt recorded for a running system domain; None if stopped.

    The file and every directory above it must be protected from QEMU.
    Root ownership of the file alone does not prevent a directory owner
    from renaming another domain's record into its place.
    """
    path = DOMAIN_PIDS / f"{name}.pid"
    try:
        raw = policy_bytes(path, owner=SYSTEM_OWNER, protected_directories=True)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise TransportRefused("domain-record-unsafe") from exc
    value = raw.strip()
    if re.fullmatch(rb"[1-9][0-9]{0,9}", value) is None:
        raise TransportRefused("domain-record-unsafe")
    return int(value)


def running_domain(proc_root: Path, name: str) -> RunningDomain | None:
    """What the running QEMU of one domain was started to serve.

    The PID comes from libvirt's root-owned record; the process must still
    be the QEMU started for that domain (`-name guest=<name>`), and its
    SPICE endpoints and shared-memory paths are those libvirt passed it.
    A record whose process is gone or serves another domain proves nothing.
    """
    pid = domain_pid_record(name)
    if pid is None:
        return None
    try:
        argv = process_argv(proc_root, pid)
        status = (proc_root / str(pid) / "status").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, TransportRefused):
        return None

    names = [argv[index + 1] for index in range(len(argv) - 1) if argv[index] == "-name"]
    if len(names) != 1 or names[0].split(",")[0] != f"guest={name}":
        return None

    uids = [line.split()[1:] for line in status.splitlines() if line.startswith("Uid:")]
    if len(uids) != 1 or len(set(uids[0])) != 1 or not uids[0][0].isdigit():
        return None
    uid = int(uids[0][0])
    if uid in (os.getuid(), 0):
        return None

    displays: set[tuple[str, str]] = set()
    devices: set[str] = set()
    for index in range(len(argv) - 1):
        option, value = argv[index], argv[index + 1]
        if option == "-spice":
            unix = SPICE_UNIX.fullmatch(value)
            tcp = SPICE_TCP.fullmatch(value)
            if unix:
                displays.add(("unix", unix.group(1)))
            elif tcp:
                displays.add(("tcp", tcp.group(1)))
        elif option == "-object":
            devices.update(MEM_PATH.findall(value))

    if domain_pid_record(name) != pid:
        return None

    return RunningDomain(pid, uid, frozenset(displays), frozenset(devices))


def foreign_display_endpoints(
    context: DetectionContext,
    pid: int,
) -> set[tuple[str, str]]:
    """The display servers one client is connected to right now.

    Unix: the bound path of the peer of each connected socket the client
    holds, from the kernel's socket table. TCP: the loopback port at the
    far end of each established connection, when the kernel also holds the
    accepted end owned by another user. Both carry the accepted socket's
    inode so display_domain can check which process holds it. A viewer
    still waiting or whose connection has closed has no endpoints.
    """
    inodes = {
        int(target[len("socket:["):-1])
        for target in socket_inodes(context.proc_root, pid)
        if target.startswith("socket:[") and target.endswith("]")
        and target[len("socket:["):-1].isdigit()
    }
    endpoints: set[tuple[str, str]] = set()

    unix = context.unix_sockets()
    for inode in inodes:
        entry = unix.get(inode)
        if entry is None or entry.peer is None:
            continue
        server = unix.get(entry.peer)
        if server is not None and server.name and server.name.startswith("/"):
            endpoints.add(("unix", f"{entry.peer}:{server.name}"))

    connections = tcp_connections(context.proc_root, pid)
    for local, remote, _, inode in connections:
        if inode in inodes and remote[0] == LOOPBACK and local[0] == LOOPBACK:
            accepted = [
                row for row in connections
                if row[0] == remote and row[1] == local and row[2] != os.getuid()
            ]
            if len(accepted) == 1:
                endpoints.add(("tcp-owner", f"{remote[1]}:{accepted[0][2]}:{accepted[0][3]}"))
            else:
                endpoints.add(("tcp-unowned", str(remote[1])))

    return endpoints


def tcp_connections(
    proc_root: Path,
    pid: int,
) -> list[tuple[tuple[Any, int], tuple[Any, int], int, int]]:
    """(local, remote, owner uid, inode) of every established IPv4 TCP socket."""
    path = proc_root / str(pid) / "net" / "tcp"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[1:]
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("sockets-unreadable") from exc

    rows = []
    for line in lines:
        fields = line.split()
        if len(fields) < 10 or fields[3] != TCP_ESTABLISHED:
            continue
        try:
            ends = []
            for column in (fields[1], fields[2]):
                address, port = column.split(":")
                ends.append((proc_address(address), int(port, 16)))
            rows.append((ends[0], ends[1], int(fields[7]), int(fields[9])))
        except ValueError as exc:
            raise TransportRefused("sockets-unreadable") from exc
    return rows


class Destination(NamedTuple):
    network: str
    domain: str
    path: Path
    transport: str
    digest: str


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
        self.spec_hashes: dict[Path, str] = {}
        self._machines: dict[str, list[tuple[Path, dict[str, Any]]]] | None = None
        self._networks: dict[str, tuple[Any, str]] | None = None
        self._looking_glass: tuple[str, Path] | None = None
        self._unix: dict[int, UnixSocket] | None = None
        self._running: dict[str, RunningDomain | None] = {}

    def unix_sockets(self) -> dict[int, UnixSocket]:
        if self._unix is None:
            try:
                self._unix = unix_socket_table()
            except (OSError, ValueError, struct.error) as exc:
                raise TransportRefused("sockets-unreadable") from exc
        return self._unix

    def running(self, name: str) -> RunningDomain | None:
        if name not in self._running:
            self._running[name] = (
                running_domain(self.proc_root, name)
                if MACHINE_NAME.fullmatch(name) else None
            )
        return self._running[name]

    def machines(self) -> dict[str, list[tuple[Path, dict[str, Any]]]]:
        """Every reviewed specification by name, as spec_for_domain reads them."""
        if self._machines is not None:
            return self._machines

        vm_specs = self.repo / "vm-specs"
        if not vm_specs.is_dir():
            raise TransportRefused("machine-table-unavailable")

        candidates = [(path, False) for path in sorted(vm_specs.iterdir()) if path.suffix == ".yml"]
        generated = vm_specs / GENERATED_SPECS
        try:
            if generated.is_symlink():
                raise TransportRefused("machine-table-unavailable")
            candidates.extend((path, True) for path in sorted(generated.iterdir()) if path.suffix == ".yml")
        except FileNotFoundError:
            pass

        machines: dict[str, list[tuple[Path, dict[str, Any]]]] = {}

        for path, projected in candidates:
            try:
                spec, self.spec_hashes[path] = policy_document(path)
            except (OSError, ValueError, yaml.YAMLError) as exc:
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
            document, _ = policy_document(self.repo / NETWORKS_FILE)
        except (OSError, ValueError, yaml.YAMLError) as exc:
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
            document, _ = policy_document(self.repo / LOOKING_GLASS_FILE)
        except (OSError, ValueError, yaml.YAMLError) as exc:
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
            raw = policy_bytes(path, owner=os.getuid(), private=True)
            lines = raw.decode().splitlines()
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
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
) -> Destination:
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

    return Destination(network, name, path, kind, context.spec_hashes[path])


def ssh_destination(
    context: DetectionContext,
    pid: int,
) -> Destination:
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

    machine = destination(context, matches[0], "ssh")
    subnet, bridge = context.networks().get(machine.network, (None, ""))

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
        or entries[0][3].lower() != derive_mac(machine.domain)
        or entries[0][5] != bridge
    ):
        raise TransportRefused("peer-not-current")

    return machine


def libvirt_domain(
    argv: list[str],
    *,
    flags: tuple[str, ...],
    subcommand: str | None,
) -> str:
    """The one domain of a strictly parsed viewer or console command line.

    An implicit URI still needs an independently verified endpoint. An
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

    if not seen_subcommand or uri not in (None, SYSTEM_LIBVIRT) or len(domains) != 1:
        raise TransportRefused("arguments-unproven")

    return domains[0]


def display_domain(
    context: DetectionContext,
    pid: int,
    candidates: list[str],
) -> str | None:
    """The one running Machine whose display this client is connected to.

    None when it is connected to no display at all. A display endpoint
    that belongs to no running Machine, or endpoints of two Machines,
    prove nothing about the window.
    """
    endpoints = foreign_display_endpoints(context, pid)
    _, root = context.looking_glass()
    owners: set[str] = set()

    for kind, value in sorted(endpoints):
        if kind == "unix":
            server_inode, endpoint = value.split(":", 1)
            if not Path(endpoint).is_relative_to(root):
                continue
        if kind == "tcp-unowned":
            raise TransportRefused("display-connection-unproven")
        matches = []
        for name in candidates:
            running = context.running(name)
            if running is None:
                continue
            if kind == "unix":
                endpoint_matches = ("unix", endpoint) in running.displays
            elif kind == "tcp-owner":
                port, owner, server_inode = value.split(":")
                endpoint_matches = ("tcp", port) in running.displays and int(owner) == running.uid
            else:
                continue
            if endpoint_matches:
                # The peer's path or UID can be shared or replaced. Only the
                # domain process holding this accepted socket binds it.
                held = socket_inodes(context.proc_root, running.pid)
                if f"socket:[{server_inode}]" in held:
                    matches.append(name)
        if len(matches) != 1:
            raise TransportRefused("display-connection-unproven")
        owners.add(matches[0])

    if len(owners) > 1:
        raise TransportRefused("display-connection-unproven")

    return next(iter(owners), None)


def viewer_destination(
    context: DetectionContext,
    pid: int,
    kind: str,
) -> Destination:
    """The Machine a viewer is attached to, never the one it was asked for.

    The command line names at most a candidate: a viewer is bound to a
    Machine only by its live connection to that Machine's display, and a
    Looking Glass client only by the device the running domain was started
    with, so a viewer still waiting or already detached reads Unknown.
    """
    machines = sorted(context.machines())

    if kind == "virt-viewer":
        asked = libvirt_domain(
            process_argv(context.proc_root, pid),
            flags=("-w", "--wait", "-r", "--reconnect", "-f", "--full-screen",
                   "-a", "--attach"),
            subcommand=None,
        )
        name = display_domain(context, pid, machines)
        if name is None:
            raise TransportRefused("display-connection-unproven")
        if name != asked:
            raise TransportRefused("display-connection-unproven")
        return destination(context, name, kind)

    if kind == "remote-viewer":
        name = display_domain(context, pid, machines)
        if name is None:
            raise TransportRefused("display-connection-unproven")
        return destination(context, name, kind)

    # Looking Glass: the client holds the shared-memory device, and exactly
    # one running Machine was started with that device as its memory
    # backend. Its SPICE connection, if any, must reach the same Machine.
    device, _ = context.looking_glass()
    held = False
    for target in socket_inodes(context.proc_root, pid):
        if target == device:
            held = True
    if not held:
        raise TransportRefused("looking-glass-device-not-held")

    holders = [
        name for name in machines
        if (running := context.running(name)) is not None and device in running.devices
    ]
    if len(holders) != 1:
        raise TransportRefused("looking-glass-holder-unproven")

    spice = display_domain(context, pid, machines)
    if spice is not None and spice != holders[0]:
        raise TransportRefused("looking-glass-holder-unproven")

    return destination(context, holders[0], kind)


def least_trusted(
    destinations: list[Destination],
) -> Destination:
    """The least trusted Machine, in the canonical network order."""
    return sorted(
        destinations,
        key=lambda item: (-TRUST_IDENTITIES.index(item.network), item.domain),
    )[0]


def pts_index(tty: int) -> int | None:
    """The /dev/pts number of a controlling terminal; None for another tty."""
    major = os.major(tty)
    if major not in PTS_MAJORS:
        return None
    return (major - PTS_MAJORS.start) * 256 + os.minor(tty)


def terminal_masters(proc_root: Path, pid: int) -> list[int]:
    """The pseudo-terminal indexes of every master a terminal holds.

    The kernel names the slave of each /dev/ptmx descriptor in its fdinfo
    (`tty-index`). A terminal drawing one window holds exactly one master.
    """
    indexes: list[int] = []
    for target, number in descriptors(proc_root, pid):
        if target not in ("/dev/ptmx", "/dev/pts/ptmx"):
            continue
        try:
            text = (proc_root / str(pid) / "fdinfo" / number).read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as exc:
            raise TransportRefused("descriptors-unreadable") from exc
        found = re.findall(r"^tty-index:\s*([0-9]+)$", text, re.MULTILINE)
        if len(found) != 1:
            raise TransportRefused("unattributable-session")
        indexes.append(int(found[0]))
    return indexes


def descriptors(proc_root: Path, pid: int) -> list[tuple[str, str]]:
    """(target, number) of every open descriptor of one process."""
    directory = proc_root / str(pid) / "fd"
    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        raise TransportRefused("descriptors-unreadable") from exc
    found: list[tuple[str, str]] = []
    for entry in entries:
        try:
            found.append((os.readlink(entry), entry.name))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise TransportRefused("descriptors-unreadable") from exc
    return found


# Socket tables of one network namespace, by the column that holds the
# inode. Internet tables also name both ends, a state and an owner.
INET_TABLES = ("tcp", "tcp6", "udp", "udp6", "udplite", "udplite6",
               "raw", "raw6", "icmp", "icmp6")
OTHER_TABLES = {"unix": 6, "netlink": 9, "packet": 8}

LOOPBACK_NETWORKS = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))

# Global options of a virsh query outside a terminal session. Anything else
# before the command, no command at all (virsh then reads commands from its
# input) or a console is not a query.
VIRSH_VALUE_OPTIONS = ("-c", "--connect")
VIRSH_FLAGS = ("-r", "--readonly", "-q", "--quiet")
VIRSH_COMMAND = re.compile(r"[a-z][a-z0-9-]*")


class InetSocket(NamedTuple):
    table: str
    local: tuple[Any, int]
    remote: tuple[Any, int]
    state: str
    owner: int


def inet_end(column: str) -> tuple[Any, int]:
    address, port = column.rsplit(":", 1)
    return proc_address(address), int(port, 16)


def namespace_sockets(
    proc_root: Path,
    pid: int,
) -> tuple[dict[int, list[InetSocket]], set[int]]:
    """Internet sockets by inode, and every other inode, of one process's netns."""
    inet: dict[int, list[InetSocket]] = {}
    others: set[int] = set()

    for name in (*INET_TABLES, *OTHER_TABLES):
        try:
            lines = (proc_root / str(pid) / "net" / name).read_text(
                encoding="utf-8").splitlines()[1:]
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as exc:
            raise TransportRefused("sockets-unreadable") from exc

        for line in lines:
            fields = line.split()
            if not fields:
                continue
            try:
                if name in OTHER_TABLES:
                    others.add(int(fields[OTHER_TABLES[name]]))
                    continue
                row = InetSocket(name, inet_end(fields[1]), inet_end(fields[2]), fields[3],
                                 int(fields[7]))
                inet.setdefault(int(fields[9]), []).append(row)
            except (IndexError, ValueError) as exc:
                raise TransportRefused("sockets-unreadable") from exc

    return inet, others


def virsh_query(argv: list[str]) -> bool:
    """A virsh command line naming one command that is not a console."""
    index = 1
    while index < len(argv):
        value = argv[index]
        if value in VIRSH_VALUE_OPTIONS and index + 1 < len(argv):
            index += 2
        elif value.startswith("--connect=") or value in VIRSH_FLAGS:
            index += 1
        else:
            break

    return (
        index < len(argv)
        and VIRSH_COMMAND.fullmatch(argv[index]) is not None
        and argv[index] != "console"
    )


def prove_no_reach(
    context: DetectionContext,
    table: dict[int, ProcessState],
    children: dict[int, list[int]],
    pid: int,
    kinds: dict[int, str | None],
    sessions: list[int],
) -> None:
    """Refuse unless no process of the window reaches a Machine.

    Called once detection found no transport in the window's terminal
    sessions. A viewer or a reviewed terminal below the window process maps
    a window of its own, which is resolved for itself: it and what runs
    below it are not this window's, except a process that is a member of
    one of this window's terminal sessions and so may draw on its terminal.
    Every other process must be inspectable and must hold:

    * no transport, multiplexer or relay, except a virsh query outside the
      window's sessions (through the libvirt daemon, never a console);
    * no socket the resolver cannot place in a table it reads;
    * no socket whose peer lies in a reviewed network, or is an IPv6
      link-local address no bridge can be told from;
    * no connection to a display bound under the Looking Glass SPICE root,
      and no established loopback TCP connection accepted by another user
      than the operator or root (a QEMU display, or a service nobody
      vouches for);
    * not the Looking Glass device.
    """
    proc_root = context.proc_root
    networks = [subnet for subnet, _ in context.networks().values()]
    device, root = context.looking_glass()
    own = os.getuid()

    scanned: list[int] = []
    pending: list[tuple[int, bool]] = [(pid, False)]
    while pending:
        current, hidden = pending.pop()
        independent = False
        if current != pid and kinds[current] in VIEWER_TRANSPORTS:
            independent = True
        elif current != pid:
            try:
                independent = proc_executable(proc_root, current) in TERMINAL_EXECUTABLES
            except ProvenanceError:
                # A descendant that ended since it was inspected holds
                # nothing; what it started is still looked at.
                if (proc_root / str(current)).exists():
                    raise TransportRefused("descendant-not-inspectable") from None
                pending.extend((child, hidden) for child in children.get(current, []))
                continue
        if not independent and (not hidden or table[current].session in sessions):
            scanned.append(current)
        pending.extend((child, hidden or independent) for child in children.get(current, []))

    namespaces: dict[str, tuple[dict[int, list[InetSocket]], set[int]]] = {}
    inet: dict[int, list[InetSocket]] = {}
    accounted: set[int] = set()
    held: dict[int, list[int]] = {}

    for current in sorted(scanned):
        kind = kinds[current]
        if kind is not None and not (
            kind == "virsh"
            and table[current].session not in sessions
            and virsh_query(process_argv(proc_root, current))
        ):
            raise TransportRefused("unaccounted-transport")

        try:
            entries = sorted((proc_root / str(current) / "fd").iterdir())
        except FileNotFoundError:
            # A descendant that ended since the table was read holds
            # nothing; a window process that ended is no window.
            if not (proc_root / str(current)).exists():
                if current == pid:
                    raise TransportRefused("window-process-gone") from None
                continue
            raise TransportRefused("descriptors-unreadable") from None
        except OSError as exc:
            raise TransportRefused("descriptors-unreadable") from exc

        for entry in entries:
            try:
                target = os.readlink(entry)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise TransportRefused("descriptors-unreadable") from exc
            if target == device:
                raise TransportRefused("looking-glass-device-held")
            if target.startswith("socket:[") and target.endswith("]"):
                inode = target[len("socket:["):-1]
                if not inode.isdigit():
                    raise TransportRefused("socket-unaccounted")
                held.setdefault(int(inode), []).append(current)

        try:
            namespace = os.readlink(proc_root / str(current) / "ns" / "net")
        except OSError:
            namespace = f"pid:{current}"
        if namespace not in namespaces:
            namespaces[namespace] = namespace_sockets(proc_root, current)
            for inode, rows in namespaces[namespace][0].items():
                inet.setdefault(inode, []).extend(rows)
            accounted |= namespaces[namespace][1]

    if not held:
        return

    unix = context.unix_sockets()
    displays = {
        inode
        for server, entry in unix.items()
        if entry.name and entry.name.startswith("/") and Path(entry.name).is_relative_to(root)
        for inode in (server, entry.peer)
        if inode is not None
    }
    every = [row for rows in inet.values() for row in rows]

    for inode in sorted(held):
        if inode in displays:
            raise TransportRefused("machine-display-connected")
        if inode not in inet and inode not in accounted and inode not in unix:
            raise TransportRefused("socket-unaccounted")
        for row in inet.get(inode, []):
            address = row.remote[0]
            if address.is_unspecified:
                continue
            if any(address in subnet for subnet in networks if subnet.version == address.version) or (
                address.version == 6 and address.is_link_local
            ):
                raise TransportRefused("machine-network-peer")
            # A display is a stream: only an established loopback TCP
            # connection is held to its other end. A connected datagram
            # socket to a local resolver is no display.
            if (
                row.table in ("tcp", "tcp6")
                and row.state == TCP_ESTABLISHED
                and any(address in network for network in LOOPBACK_NETWORKS
                        if network.version == address.version)
            ):
                accepted = [
                    other for other in every
                    if other.local == row.remote and other.remote == row.local
                ]
                if len(accepted) != 1 or accepted[0].owner not in (own, 0):
                    raise TransportRefused("loopback-peer-unproven")


def detect_transport(
    *,
    repo: Path,
    proc_root: Path,
    pid: int,
    runtime_dir: Path,
) -> list[Destination]:
    """Every Machine the window of `pid` provably reaches.

    Three outcomes. Proven Machines: a list naming them. Cannot tell: a
    TransportRefused, whenever the window holds, or may hold, a transport
    whose destination is not proven, shows a session this function cannot
    follow, or holds anything prove_no_reach() refuses. Reaches no Machine:
    [], only for a window whose terminal sessions are wholly inside its
    process tree and contain no transport, multiplexer or relay the reviewed
    table names, and whose every process prove_no_reach() read and cleared.
    """
    context = DetectionContext(
        repo=repo,
        proc_root=proc_root,
        runtime_dir=runtime_dir,
    )
    table = process_table(proc_root)

    # A window process that is gone, or hidden, by the time it is read
    # leaves nothing to account for: that is not an empty window.
    if pid not in table:
        raise TransportRefused("window-process-gone")

    children: dict[int, list[int]] = {}
    for child, row in table.items():
        children.setdefault(row.parent, []).append(child)

    # Every process of the window's tree must be inspectable, the window
    # process first: one the host cannot read could be any transport.
    kinds: dict[int, str | None] = {}
    pending = [pid]
    while pending:
        current = pending.pop()
        if current in kinds:
            raise TransportRefused("process-table-unreadable")
        kinds[current] = inspect_process(proc_root, current)
        pending.extend(children.get(current, []))

    # A viewer speaks for its own surfaces only, and they all show the one
    # display it is attached to.
    own = kinds[pid]
    if own in VIEWER_TRANSPORTS:
        return [viewer_destination(context, pid, own)]

    # The window's terminal sessions: a direct child of the window process
    # that leads its own session on a controlling terminal. The shell's
    # background queries run without one, and a viewer or a terminal the
    # window process started maps a surface of its own.
    sessions = sorted(
        child
        for child in children.get(pid, [])
        if child != pid
        and table[child].session == child
        and table[child].tty != 0
    )

    # A member of one of those sessions outside the window's tree (a job
    # the shell disowned, reparented to the user manager) may still draw on
    # the window's terminal. A pseudo-terminal is the controlling terminal
    # of one session only, so the session id finds every such process.
    if any(
        row.session in sessions and process not in kinds
        for process, row in table.items()
    ):
        raise TransportRefused("session-outside-window")

    members: list[int] = []
    pending = list(sessions)
    while pending:
        current = pending.pop()
        if current in members or kinds[current] in VIEWER_TRANSPORTS:
            continue
        members.append(current)
        pending.extend(children.get(current, []))

    transports: list[tuple[int, str]] = []
    multiplexed = relayed = False

    for member in sorted(members):
        kind = kinds[member]
        if kind == "multiplexer":
            multiplexed = True
        elif kind == "relay":
            relayed = True
        elif kind in TERMINAL_TRANSPORTS:
            transports.append((member, kind))

    # Sessions inside a multiplexer belong to its server, not to the window.
    if multiplexed:
        raise TransportRefused("multiplexer-client")

    # A relay shows a session that runs, or reaches its peer, where this
    # tree does not go.
    if relayed:
        raise TransportRefused("relayed-session")

    if not transports:
        # Nothing here names a Machine. That is not yet evidence that the
        # window is the host's own: the rest of its processes must prove it.
        prove_no_reach(context, table, children, pid, kinds, sessions)
        return []

    # Only a reviewed terminal binds a session to its window, and only
    # while it holds one pseudo-terminal master, the one of that session:
    # a terminal server, or any process drawing a second surface beside the
    # terminal, cannot say which surface a session is shown in.
    try:
        executable = proc_executable(proc_root, pid)
    except ProvenanceError as exc:
        raise TransportRefused("descendant-not-inspectable") from exc
    if executable not in TERMINAL_EXECUTABLES:
        raise TransportRefused("unattributable-session")

    leader = table[sessions[0]] if len(sessions) == 1 else None
    if leader is None or terminal_masters(proc_root, pid) != [pts_index(leader.tty)]:
        raise TransportRefused("shared-process")

    terminal = f"/dev/pts/{pts_index(leader.tty)}"
    found: list[Destination] = []

    for member, kind in transports:
        row = table[member]
        streams = {number: target for target, number in descriptors(proc_root, member)}
        # The transport is what the terminal shows only while it runs in the
        # terminal's foreground group with its standard streams on it; a
        # background job or a query with redirected I/O shows nothing there.
        if (
            row.session == sessions[0]
            and row.tty == leader.tty
            and row.group > 0
            and row.foreground == leader.foreground
            and row.foreground > 0
            and row.group != row.foreground
            and all(number in streams and streams[number] != terminal for number in ("0", "1", "2"))
        ):
            continue
        if (
            row.session != sessions[0]
            or row.tty != leader.tty
            or row.group <= 0
            or row.group != row.foreground
            or any(streams.get(number) != terminal for number in ("0", "1", "2"))
        ):
            raise TransportRefused("unattributable-session")
        if kind == "ssh":
            found.append(ssh_destination(context, member))
        else:
            # virsh console streams the domain's serial line through the
            # libvirt daemon's own socket: nothing the host can read
            # passively says which domain, or whether it is attached.
            raise TransportRefused("console-attachment-unproven")

    if not found:
        raise TransportRefused("unattributable-session")
    return found


def detected(
    *,
    surface: dict[str, Any],
    destinations: list[Destination],
) -> dict[str, Any]:
    network, domain, spec_path, kind, digest = least_trusted(destinations)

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
        "machines": sorted({item.domain for item in destinations}),
        "network_profile": network,
        "spec": str(spec_path.absolute()),
        "spec_sha256": digest,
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

    if surface["xwayland"]:
        # An X11 client names its own PID (_NET_WM_PID): the compositor
        # reports what the client declared, not what the kernel says about
        # its connection. A window forwarded from a guest can name the PID
        # of a host process that runs a proven transport, so neither a
        # registration nor a detected transport may speak for it.
        if entry is not None:
            answer = unresolved(
                surface=surface,
                reason="registered-process-not-verifiable",
            )
        elif managed_hint(surface["app_id"]):
            answer = unresolved(
                surface=surface,
                reason="managed-surface-not-registered",
            )
        else:
            answer = unverified(
                surface=surface,
                reason="unregistered-window",
            )
        answer["transport_refusal"] = "x11-pid-unverifiable"
        return answer

    if entry is None:
        # Nobody registered this process. It may still provably reach one
        # product Machine; that proof, never its app id, can name one. The
        # proof that it reaches none makes it a host window.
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

        # Operator rule of 2026-11-25: a window the host read through and
        # found reaching no Machine is the host's own. A managed-looking app
        # id still needs its registration.
        if refusal is None and not managed_hint(surface["app_id"]):
            return host_window(surface=surface)

        if managed_hint(surface["app_id"]):
            answer = unresolved(
                surface=surface,
                reason="managed-surface-not-registered",
            )
        else:
            # A window detection could not see through. The hints only
            # sharpen the reason: an app id no list anticipates is
            # unverified exactly the same way.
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
                "HOST_ONLY_WITHOUT_MACHINE_REACH"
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
