#!/usr/bin/env python3
"""Resolve focused host surfaces to reviewed HyperLab trust provenance.

Security boundary:

* compositor metadata identifies a HOST PROCESS only;
* a HyperLab launcher registration binds that process to a managed VM;
* a registered application filter (ADR 0041) also needs its exact command
  line: Python runs many programs, so the executable alone names none;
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
it read a stable process tree and accounted for its transports, display
devices and socket peers. Unproven local relays and datagram destinations
leave the window unverified. That proof is a snapshot: it holds only while
it is fresh. Every piece of it is read again just before the answer is
published, and the whole proof must complete within HOST_EVIDENCE_MAX_AGE
of the request, or the window stays unverified (host-evidence-stale).

The platform's own panel manages the Machines, so that proof cannot hold for
it. A window whose process runs the panel program is Host only on the
panel's identity (prove_shell_panel): what the user manager says of its unit
and main process, and root's ownership of everything it loads, read again
for every answer. It never falls back to the proof above.

Anything not proven either way (an unmatched or ambiguous destination, a
proxy, a multiplexer, a process the host cannot inspect, two sessions in
one window process, an X11 surface, a window without a PID) keeps the
unverified answer. The empty snapshot (no PID, app id or window id: nothing
has focus) is the host desktop.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import ipaddress
import json
import os
import pwd
import re
import socket
import struct
import stat
import sys
import time
from pathlib import Path
from typing import Any, NamedTuple

import yaml


SCHEMA_VERSION = 1

# Operator decision of 2026-12-07: a window may read Host on evidence no
# older than one second. The resolver refuses a proof that took longer, and
# the shell and the accent stop presenting Host one second after the
# request that produced it, unless a fresh answer has replaced it.
HOST_EVIDENCE_MAX_AGE = 1.0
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
    "guest-app",
)

EXPECTED_EXECUTABLES = {
    "looking-glass": "/usr/local/bin/looking-glass-client",
    "spice-console": "/usr/bin/virt-viewer",
    "ssh": "/usr/bin/foot",
    "guest-app": "/usr/bin/python3",
}

# The link to the installed Python, whose file changes its name with every
# version. It is followed for each answer: the resolver runs as long as the
# shell, and Python can be updated meanwhile.
PYTHON = Path(EXPECTED_EXECUTABLES["guest-app"])


def expected_executable(kind: str) -> str:
    """The file that /proc/PID/exe must name for a registered window."""
    if kind == "guest-app":
        return str(PYTHON.resolve())
    return EXPECTED_EXECUTABLES[kind]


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

def evidence_clock() -> float:
    """The monotonic clock that ages host-window evidence."""
    return time.monotonic()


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


@functools.lru_cache(maxsize=256)
def parsed_policy(raw: bytes) -> tuple[dict, str]:
    """What these bytes say, and their digest. Callers only read the mapping.

    Kept from one answer to the next because it depends on nothing but the
    bytes, which every answer reads, and checks, again.
    """
    document = yaml.load(raw, Loader=PolicyLoader)
    require(isinstance(document, dict), "policy is not a mapping")
    return document, hashlib.sha256(raw).hexdigest()


def policy_document(path: Path) -> tuple[dict, str]:
    return parsed_policy(policy_bytes(path))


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
            isinstance(entry["executable"], str)
            # resolve() compares a filter's: the entry of one that an older
            # Python runs must not cost every other window its answer.
            and (
                entry["surface_kind"] == "guest-app"
                or entry["executable"]
                == EXPECTED_EXECUTABLES[
                    entry["surface_kind"]
                ]
            ),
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
    """A Wayland window that reached no Machine, on fresh evidence.

    The answer is Host for HOST_EVIDENCE_MAX_AGE after the request only:
    the consumer re-asks well inside that and presents Unknown once it
    passes without a fresh answer. It grants no lasting presentation, so
    `wallpaper_allowed` and `rgb_allowed` stay false; the focus accent may
    show Host on the keyboard only while it keeps asking within that bound.
    """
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
        "wallpaper_allowed": False,
        "rgb_allowed": False,
    }


def host_panel(
    *,
    surface: dict[str, Any],
) -> dict[str, Any]:
    """A window of the platform's own panel, proven by prove_shell_panel().

    The panel manages the Machines: it keeps libvirt connections and is the
    parent of the consoles it opens, so it is no window that reaches no
    Machine. It is Host because the host draws it, and only under the same
    one-second bound as any host window.
    """
    return {
        **host_window(surface=surface),
        "reason": "host-shell-panel",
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
    start_ticks: str
    # A thread of the kernel itself (kworker and the like), never a program.
    kernel: bool = False


def read_kernel_file(path: str) -> str:
    """A small text file the kernel writes, whole.

    The whole-host looks read one or two of these for every process: no path
    object and no buffered reader, which took longer than the read itself.
    """
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        data = chunk = os.read(fd, 16384)
        while chunk:
            chunk = os.read(fd, 16384)
            data += chunk
        return data.decode("utf-8")
    finally:
        os.close(fd)


# From field 3 of /proc/PID/stat, after the name and its parenthesis: the
# state, then ppid, pgrp, session, tty_nr, tpgid and the flags; field 22 is the
# start.
PROCESS_STATE = re.compile(
    r"\S+ (-?[0-9]+) (-?[0-9]+) (-?[0-9]+) (-?[0-9]+) (-?[0-9]+) ([0-9]+)"
    r"(?: \S+){12} ([0-9]+)(?:\s|$)")
# The flag the kernel sets on its own threads (PF_KTHREAD), and on nothing a
# program can start or become.
KERNEL_THREAD = 0x00200000


def read_process(
    proc_root: Path,
    pid: int,
) -> ProcessState | None:
    """Parent, session, tty, process group and foreground group from proc stat."""
    try:
        text = read_kernel_file(f"{proc_root}/{pid}/stat")
    except (FileNotFoundError, ProcessLookupError):
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("process-table-unreadable") from exc

    # The name may hold spaces and parentheses; the last one closes it.
    close = text.rfind(")")
    found = PROCESS_STATE.match(text, close + 2) if close >= 0 else None
    if found is None:
        raise TransportRefused("process-table-unreadable")

    parent, group, session, tty, foreground, flags, started = found.groups()
    return ProcessState(int(parent), int(group), int(session), int(tty), int(foreground), started,
                        bool(int(flags) & KERNEL_THREAD))


def process_ended(proc_root: Path, pid: int) -> bool:
    """The process is gone, or a zombie whose exit its parent has not reaped."""
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8")
    except OSError:
        return True
    fields = text[text.rfind(")") + 2:].split()
    return not fields or fields[0] in ("Z", "X")


def process_table(
    proc_root: Path,
) -> dict[int, ProcessState]:
    try:
        names = os.listdir(proc_root)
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


PROCESS_UIDS = re.compile(r"^Uid:(.*)$", re.MULTILINE)


def process_uids(proc_root: Path, pid: int) -> list[str]:
    try:
        status = read_kernel_file(f"{proc_root}/{pid}/status")
    except (OSError, UnicodeDecodeError) as exc:
        raise TransportRefused("descendant-not-inspectable") from exc

    uids = [line.split() for line in PROCESS_UIDS.findall(status)]

    if len(uids) != 1 or len(uids[0]) != 4 or not all(uid.isdecimal() for uid in uids[0]):
        raise TransportRefused("descendant-not-inspectable")
    return uids[0]


def inspect_process(
    proc_root: Path,
    pid: int,
) -> str | None:
    """The transport kind of one process the operator owns.

    A process of another user, or one whose executable cannot be read
    (another uid, a setuid helper such as sudo, a deleted binary), could be
    any transport: it refuses the window rather than being skipped.
    """
    if process_uids(proc_root, pid) != [str(os.getuid())] * 4:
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


def guest_app_argv(
    repo: Path,
    runtime_dir: Path,
    domain: str,
) -> list[str]:
    """The one command line of the filter that draws this Machine's windows."""
    return [
        EXPECTED_EXECUTABLES["guest-app"],
        "-I",
        "-B",
        str(repo.resolve() / "tools/guest_app_filter.py"),
        "--socket",
        str(runtime_dir / "custosphera-apps" / domain / "wayland-0"),
    ]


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


@functools.lru_cache(maxsize=4096)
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
UDIAG_SHOW_UID = 0x40
UNIX_DIAG_NAME = 0
UNIX_DIAG_PEER = 2
UNIX_DIAG_UID = 7
UNIX_DIAG_LIMIT = 1 << 20
# A message's length and kind; a socket's type, state and inode; an
# attribute's length and kind.
UNIX_DIAG_HEADER = struct.Struct("=IH")
UNIX_DIAG_ROW = struct.Struct("=BBxI")
UNIX_DIAG_ATTRIBUTE = struct.Struct("=HH")

LOOPBACK = ipaddress.IPv4Address("127.0.0.1")


class UnixSocket(NamedTuple):
    name: str | None
    peer: int | None
    kind: int = socket.SOCK_STREAM
    state: int = 1
    uid: int | None = None


def unix_socket_table() -> dict[int, UnixSocket]:
    """inode -> (bound name, peer inode) of every Unix socket of this netns.

    An accepted server socket reports the path its listener is bound to, so
    the peer of a connected client names the server's endpoint.
    """
    request = struct.pack(
        "=BBHIIIII", socket.AF_UNIX, 0, 0, 0xFFFFFFFF, 0,
        UDIAG_SHOW_NAME | UDIAG_SHOW_PEER | UDIAG_SHOW_UID, 0xFFFFFFFF, 0xFFFFFFFF,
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
                length, kind = UNIX_DIAG_HEADER.unpack_from(data, offset)
                if not 16 <= length <= len(data) - offset:
                    raise ProvenanceError("malformed socket table")
                if kind == NLMSG_DONE:
                    return table
                require(kind == SOCK_DIAG_BY_FAMILY, "socket table refused")
                require(length >= 32, "malformed socket table")
                sock_type, state, inode = UNIX_DIAG_ROW.unpack_from(data, offset + 17)
                uid: int | None = None
                name: str | None = None
                peer: int | None = None
                cursor = offset + 32
                while cursor + 4 <= offset + length:
                    size, attribute = UNIX_DIAG_ATTRIBUTE.unpack_from(data, cursor)
                    if not 4 <= size <= offset + length - cursor:
                        raise ProvenanceError("malformed socket attribute")
                    payload = data[cursor + 4:cursor + size]
                    if attribute == UNIX_DIAG_NAME:
                        name = payload.split(b"\0", 1)[0].decode("utf-8", "surrogateescape")
                    elif attribute == UNIX_DIAG_PEER and len(payload) == 4:
                        peer = struct.unpack("=I", payload)[0]
                    elif attribute == UNIX_DIAG_UID and len(payload) == 4:
                        uid = struct.unpack("=I", payload)[0]
                    cursor += (size + 3) & ~3
                table[inode] = UnixSocket(name, peer, sock_type, state, uid)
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
        # The configured checkout may be an administrator-owned symlink.
        # Keep its spelling for argv and validate policy files below the
        # canonical checkout using the normal no-symlink file reader.
        self.checkout = repo.absolute()
        self.repo = self.checkout.resolve(strict=True)
        self.proc_root = proc_root
        self.runtime_dir = runtime_dir
        self.spec_hashes: dict[Path, str] = {}
        self._machines: dict[str, list[tuple[Path, dict[str, Any]]]] | None = None
        self._networks: dict[str, tuple[Any, str]] | None = None
        self._looking_glass: tuple[str, Path] | None = None
        self._unix: dict[int, UnixSocket] | None = None
        self._running: dict[str, RunningDomain | None] = {}

    def unix_sockets(self, *, refresh: bool = False) -> dict[int, UnixSocket]:
        if self._unix is None or refresh:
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
            if (not isinstance(name, str) or not isinstance(bridge, str)
                    or not bridge or name in networks or subnet.version != 4
                    or any(subnet.overlaps(other) or bridge == device
                           for other, device in networks.values())):
                raise TransportRefused("network-table-unavailable")
            networks[name] = (subnet, bridge)

        if set(networks) != set(TRUST_IDENTITIES):
            raise TransportRefused("network-table-unavailable")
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


PTY_MASTERS = ("/dev/ptmx", "/dev/pts/ptmx")


def terminal_masters(
    proc_root: Path, pid: int, entries: list[tuple[str, str]] | None = None,
) -> list[int]:
    """The pseudo-terminal indexes of every master a terminal holds.

    The kernel names the slave of each /dev/ptmx descriptor in its fdinfo
    (`tty-index`). A terminal drawing one window holds exactly one master.
    `entries` are its descriptors, when the caller has just listed them.
    """
    indexes: list[int] = []
    for target, number in descriptors(proc_root, pid) if entries is None else entries:
        if target not in PTY_MASTERS:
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


def descriptors(
    proc_root: Path, pid: int, *, stable: bool = False,
) -> list[tuple[str, str]]:
    """(target, number) of every open descriptor of one process.

    The whole-host looks call this for every process, several times a second:
    plain strings, because building a path object per descriptor took longer
    than reading it.
    """
    directory = f"{proc_root}/{pid}/fd"
    try:
        numbers = sorted(os.listdir(directory))
    except PermissionError as exc:
        # Most processes of a host are another account's: no second look at
        # whether this one is still there, which its state says anyway.
        raise TransportRefused("descriptors-unreadable") from exc
    except OSError as exc:
        if stable and not (proc_root / str(pid)).exists():
            raise TransportRefused("process-tree-changed") from exc
        raise TransportRefused("descriptors-unreadable") from exc
    found: list[tuple[str, str]] = []
    for number in numbers:
        try:
            found.append((os.readlink(f"{directory}/{number}"), number))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise TransportRefused("descriptors-unreadable") from exc
    return found


class HostLook:
    """One look at the processes of the host.

    A Host proof looks twice, and refuses when the second look differs or
    finds what the first one missed. Within a look each process's descriptors
    are listed once, when the first check needs them, and every check reads
    that listing. A look belongs to one proof: the second starts with nothing
    of the first, and neither outlives the answer.
    """

    def __init__(self, proc_root: Path, table: dict[int, ProcessState], window: int) -> None:
        self.proc_root = proc_root
        self.table = table
        self.window = window
        self.listings: dict[int, list[tuple[str, str]]] = {}
        self.refused: dict[int, TransportRefused] = {}
        self.accounted: set[int] = set()

    def descriptors(self, pid: int) -> list[tuple[str, str]]:
        """This process's descriptors; every check gets the same refusal, too."""
        if pid not in self.table:
            # One of the window's own, gone since this look began again.
            raise TransportRefused("process-tree-changed")
        if self.table[pid].kernel:
            # More than half the processes of a host. It has no descriptor
            # table, and asking four times for what nobody may read of it,
            # only to find that it started before the window or outside the
            # operator's slice, took as long as reading all the programs.
            return []
        if pid in self.refused:
            raise self.refused[pid]
        if pid not in self.listings:
            try:
                self.listings[pid] = descriptors(self.proc_root, pid, stable=True)
            except TransportRefused as exc:
                self.refused[pid] = exc
                raise
        return self.listings[pid]

    def ended(self, pid: int) -> bool:
        """What to make of a process whose descriptors were refused.

        True when it ended meanwhile: it holds nothing any more. False when it
        is accounted for without them. Anything else refuses the proof.
        """
        if pid in self.accounted:
            return False
        current = read_process(self.proc_root, pid)
        if current is None:
            return True
        if current != self.table[pid]:
            raise TransportRefused("other-process-unreadable")
        require_unread_accounted(self.proc_root, self.table, pid, self.window)
        self.accounted.add(pid)
        return False

    def again(self, relevant: set[int]) -> None:
        """Start this look again: a process ended before it was read.

        It may have passed on what it held, to one it started or to one that
        was read already, and nothing the kernel says of a process shows the
        second. So everything is read again, a bounded number of times.
        """
        table = process_table(self.proc_root)
        # The pipe and terminal scans still use the original set of window
        # processes. If one changed or gained a child, start the whole proof
        # again so the new tree and its transports are inspected together.
        if (any(table.get(pid) != self.table[pid] for pid in relevant)
                or any(row.parent in relevant and self.table.get(pid) != row
                       for pid, row in table.items())):
            raise TransportRefused("process-tree-changed")
        self.table = table
        self.listings, self.refused, self.accounted = {}, {}, set()


# Socket tables of one network namespace, by the column that holds the
# inode. Internet tables also name both ends, a state and an owner.
INET_TABLES = ("tcp", "tcp6", "udp", "udp6", "udplite", "udplite6",
               "raw", "raw6", "icmp", "icmp6")
OTHER_TABLES = {"netlink": 9}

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


LIBVIRT_SOCKETS = frozenset({
    "/run/libvirt/libvirt-sock", "/run/libvirt/libvirt-sock-ro",
    "/run/libvirt/virtqemud-sock", "/run/libvirt/virtqemud-sock-ro",
})
# System services a desktop client may talk to, with the account the server
# runs as besides root (Arch runs the system bus broker as `dbus`).
SYSTEM_SOCKETS = {"/run/dbus/system_bus_socket": "dbus", "/run/systemd/journal/stdout": "root"}
OPERATION = "/usr/local/bin/privatestack-operation"
MACHINE_ACTIONS = "/usr/local/bin/privatestack-machine-actions"
# These reviewed actions invoke the playbook directly with a become prompt.
OPERATION_BECOME_ACTIONS = {
    "vm.managed-start", "vm.managed-start-gpu", "vm.managed-start-no-gpu",
    "vm.managed-shutdown", "vm.managed-reboot", "vm.force-stop",
    "vm.power-cycle", "vm.reset", "workbench.seal", "usb.allow",
}
COMPOSITORS = {"hyprland": "/usr/bin/Hyprland", "sway": "/usr/bin/sway"}
IPC_LIMIT = 1 << 20
IPC_TIMEOUT = 0.25


def virsh_query(argv: list[str]) -> bool:
    """Reviewed system-libvirt observations used by the Machines shell."""
    if argv[1:3] not in (["-c", SYSTEM_LIBVIRT], ["--connect", SYSTEM_LIBVIRT]):
        return False

    command = argv[3:]
    if command[:1] == ["-q"]:
        command = command[1:]
    if command in (["list", "--all", "--name"], ["net-list", "--all", "--name"],
                   ["net-list", "--name"], ["domstats", "--raw", "--cpu-total",
                                             "--interface", "--list-active"]):
        return True
    if len(command) == 4 and command[:3] == ["event", "--all", "--timeout"]:
        seconds = command[3]
        return bool(re.fullmatch(r"[1-9][0-9]?", seconds)) and int(seconds) <= 60
    if len(command) < 2 or not MACHINE_NAME.fullmatch(command[1]):
        return False
    if len(command) == 2:
        return command[0] in ("domstate", "dumpxml", "dominfo", "net-dumpxml")
    return (command[0] == "qemu-agent-command"
            and command[2:] == ['{"execute":"guest-ping"}', "--timeout", "5"])


def mapped_surfaces(context: DetectionContext) -> dict[int, list[tuple[str, bool]]]:
    """Get compositor-owned PIDs and window IDs through its read-only IPC."""
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    sway = os.environ.get("SWAYSOCK")
    if signature and not sway and re.fullmatch(r"[a-zA-Z0-9_-]+", signature):
        backend = "hyprland"
        path = context.runtime_dir / "hypr" / signature / ".socket.sock"
        request = b"j/clients"
    elif sway and not signature and Path(sway).is_absolute():
        backend = "sway"
        path = Path(sway)
        request = b"i3-ipc" + struct.pack("=II", 0, 4)
    else:
        raise TransportRefused("surface-binding-unproven")

    deadline = time.monotonic() + IPC_TIMEOUT
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(IPC_TIMEOUT)
            channel.connect(str(path))
            peer, uid, _ = struct.unpack("=iII", channel.getsockopt(socket.SOL_SOCKET,
                                                                    socket.SO_PEERCRED, 12))
            if uid != os.getuid() or proc_executable(context.proc_root, peer) != COMPOSITORS[backend]:
                raise TransportRefused("surface-binding-unproven")
            channel.sendall(request)
            reply = bytearray()
            size = None
            while size is None or len(reply) < size:
                channel.settimeout(max(0.001, deadline - time.monotonic()))
                data = channel.recv(65536)
                if not data:
                    break
                reply.extend(data)
                if len(reply) > IPC_LIMIT or time.monotonic() >= deadline:
                    raise TransportRefused("surface-binding-unproven")
                if backend == "sway" and size is None and len(reply) >= 14:
                    length, command = struct.unpack_from("=II", reply, 6)
                    if reply[:6] != b"i3-ipc" or command != 4 or length + 14 > IPC_LIMIT:
                        raise TransportRefused("surface-binding-unproven")
                    size = length + 14
            if backend == "sway" and (size is None or len(reply) != size):
                raise TransportRefused("surface-binding-unproven")
        document = json.loads(reply if backend == "hyprland" else reply[14:])
        return surface_bindings(backend, document)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise TransportRefused("surface-binding-unproven") from exc


def surface_bindings(backend: str, document: Any) -> dict[int, list[tuple[str, bool]]]:
    """Keep ambiguous bindings so that a caller can refuse them."""
    rows: dict[int, list[tuple[str, bool]]] = {}
    if backend == "hyprland":
        for node in document:
            pid, address = node.get("pid"), node.get("address")
            if node.get("mapped") is True and type(pid) is int and isinstance(address, str):
                rows.setdefault(pid, []).append((address, node.get("xwayland") is False))
    else:
        pending = [document]
        while pending:
            node = pending.pop()
            pid, window_id = node.get("pid"), node.get("id")
            if type(pid) is int and type(window_id) is int:
                rows.setdefault(pid, []).append((str(window_id), node.get("shell") == "xdg_shell"))
            pending.extend(node["nodes"])
            pending.extend(node["floating_nodes"])
    return rows


def process_tree(table: dict[int, ProcessState], pid: int) -> dict[int, ProcessState]:
    children: dict[int, list[int]] = {}
    for child, row in table.items():
        children.setdefault(row.parent, []).append(child)

    tree: dict[int, ProcessState] = {}
    pending = [pid]
    while pending:
        current = pending.pop()
        if current in tree:
            raise TransportRefused("process-table-unreadable")
        tree[current] = table[current]
        pending.extend(children.get(current, []))
    return tree


def bind_separate_windows(
    context: DetectionContext,
    tree: dict[int, ProcessState],
    pid: int,
    candidates: set[int],
    bindings: dict[int, list[tuple[str, bool]]],
    sessions: list[int],
    window_id: str,
    fds: dict[int, list[tuple[str, str]]],
) -> set[int]:
    """A distinct Wayland window may account for its own process tree."""
    excluded: set[int] = set()
    terminals = {f"/dev/pts/{pts_index(tree[leader].tty)}" for leader in sessions}
    for current, row in tree.items():
        own_session = row.session in sessions or any(target in terminals for target, _ in fds[current])
        if current in candidates:
            surfaces = bindings.get(current, [])
            if (not window_id or len(surfaces) != 1 or not surfaces[0][1] or not surfaces[0][0]
                    or surfaces[0][0] == window_id
                    or sum(surfaces[0][0] == other_id for group in bindings.values()
                           for other_id, _ in group) != 1):
                raise TransportRefused("surface-binding-unproven")
            if not own_session and not row.tty:
                excluded.add(current)
        elif row.parent in excluded and current != pid and not own_session:
            excluded.add(current)
    return excluded


def held_sockets(fds: list[tuple[str, str]]) -> set[int]:
    sockets: set[int] = set()
    for target, _ in fds:
        if target.startswith("socket:"):
            match = re.fullmatch(r"socket:\[([0-9]+)\]", target)
            if match is None:
                raise TransportRefused("socket-unaccounted")
            sockets.add(int(match[1]))
    return sockets


PIPE_SCAN_ATTEMPTS = 3
USER_MANAGER = ["/usr/lib/systemd/systemd", "--user"]


def user_manager(proc_root: Path, table: dict[int, ProcessState], pid: int) -> bool:
    """The operator's systemd user manager, or its (sd-pam) helper.

    Both are not dumpable, so the operator cannot read their descriptors.
    They hold no pipe a window creates: a service receives its standard
    streams from the manager when it starts, and a pipe it opens later
    stays its own unless it sends it over a socket. Both are bound to
    the init scope of the operator's user@ unit, the manager to init as its
    parent and the helper to that manager. The scan does not defend against
    code running as the operator (ADR 0039).
    """
    uid = os.getuid()
    row = table.get(pid)
    try:
        cgroup = (proc_root / str(pid) / "cgroup").read_text(encoding="utf-8")
        argv = process_argv(proc_root, pid)
        uids = process_uids(proc_root, pid)
    except (OSError, UnicodeDecodeError, ProvenanceError):
        return False
    if (row is None or set(uids) != {str(uid)}
            or cgroup != f"0::/user.slice/user-{uid}.slice/user@{uid}.service/init.scope\n"):
        return False
    if argv == USER_MANAGER:
        return row.parent == 1
    return argv == ["(sd-pam)"] and row.parent != pid and argv != USER_MANAGER and (
        row.parent in table and table[row.parent].parent == 1
        and user_manager(proc_root, table, row.parent))


PORTAL_DAEMON = "/usr/lib/xdg-document-portal"


def portal_mount_helper(proc_root: Path, table: dict[int, ProcessState], pid: int) -> bool:
    """The set-user-ID fusermount3 of the operator's document portal.

    It runs as root for the whole session, so the operator cannot read its
    descriptors. It was started by the portal daemon, whose descriptors the
    caller reads like any other process's, to keep the portal's one FUSE
    mount; it has no terminal and no window. It is bound to its exact argv,
    the daemon's reviewed executable as its parent, the user manager as the
    daemon's, and the portal's unit for both. Any other mount helper still
    refuses.
    """
    uid = str(os.getuid())
    row = table.get(pid)
    daemon = table.get(row.parent) if row is not None else None
    if row is None or daemon is None or row.tty != 0:
        return False
    unit = (f"0::/user.slice/user-{uid}.slice/user@{uid}.service/"
            "session.slice/xdg-document-portal.service\n")
    try:
        return (
            process_uids(proc_root, pid) == [uid, "0", "0", "0"]
            and process_argv(proc_root, pid) == [
                "fusermount3", "-o",
                "rw,nosuid,nodev,fsname=portal,auto_unmount,subtype=portal",
                "--", f"/run/user/{uid}/doc"]
            and all((proc_root / str(member) / "cgroup").read_text(encoding="utf-8") == unit
                    for member in (pid, row.parent))
            and process_uids(proc_root, row.parent) == [uid] * 4
            and proc_executable(proc_root, row.parent) == PORTAL_DAEMON
            and user_manager(proc_root, table, daemon.parent)
        )
    except (OSError, UnicodeDecodeError, ProvenanceError):
        return False


def accounted_unread(proc_root: Path, table: dict[int, ProcessState], pid: int) -> bool:
    """An operator process that may stay unread: it holds nothing of a window."""
    return (user_manager(proc_root, table, pid)
            or portal_mount_helper(proc_root, table, pid))


def may_come_from_window(
    proc_root: Path, table: dict[int, ProcessState], pid: int, window: int,
) -> bool:
    """An unreadable process of another account that the window may have started.

    `su -c 'setsid -f ssh'` leaves one outside the window's tree, with the
    window's terminal on its streams. The operator cannot read those, but the
    kernel shows everyone its slice, its start and its parent. It cannot come
    from the window when it runs outside the operator's slice or started
    before the window's process. Nor when something else started it: an orphan
    is adopted only by init or another ancestor of the process that left it,
    so under any other parent it came from that parent, which the scan judges
    in its own turn. A root program below another terminal, or a later login,
    therefore costs this window nothing. Anything unclear may come from the window.
    Not covered: a program of the operator's that gives the window's terminal
    to another account and then closes its own copy.
    """
    started = table.get(window)
    if started is None:
        return True
    if int(table[pid].start_ticks) < int(started.start_ticks):
        return False
    owner = os.getuid()
    try:
        cgroup = read_kernel_file(f"{proc_root}/{pid}/cgroup").splitlines()
    except (OSError, UnicodeDecodeError):
        return True
    if (len(cgroup) == 1 and cgroup[0].startswith("0::/")
            and not cgroup[0].startswith(f"0::/user.slice/user-{owner}.slice/")):
        return False

    # Init, and every process that could adopt an orphan of the window.
    adopters = {1}
    current = started.parent
    while current in table and current not in adopters:
        adopters.add(current)
        current = table[current].parent
    parent = table[pid].parent
    return parent not in table or parent in adopters or user_manager(proc_root, table, parent)


def require_unread_accounted(
    proc_root: Path, table: dict[int, ProcessState], pid: int, window: int,
) -> None:
    """Refuse a process whose descriptors cannot be read and may matter."""
    if str(os.getuid()) in process_uids(proc_root, pid):
        accounted = accounted_unread(proc_root, table, pid)
    else:
        accounted = not may_come_from_window(proc_root, table, pid, window)
    if not accounted:
        raise TransportRefused("other-process-unreadable")


HYPERVISOR = re.compile(r"qemu-system-.+")
KVM_OBJECT = re.compile(r"/dev/kvm|anon_inode:\[?kvm-.*")


def hypervisor(executable: str, fds: list[tuple[str, str]]) -> bool:
    """A process that runs a guest itself: what it draws is the guest's.

    Managed Machines run below libvirt, under another account. One the
    operator starts by hand may draw in a window of its own, with nothing
    open but a compositor socket.
    """
    return (HYPERVISOR.fullmatch(Path(executable).name) is not None
            or any(KVM_OBJECT.fullmatch(target) for target, _ in fds))


def descriptor_access(proc_root: Path, pid: int, number: str) -> int | None:
    """O_RDONLY, O_WRONLY or O_RDWR; None for one that can do neither (O_PATH)."""
    info = (proc_root / str(pid) / "fdinfo" / number).read_text(encoding="utf-8")
    flags, = re.findall(r"^flags:\s*([0-7]+)$", info, re.MULTILINE)
    return None if int(flags, 8) & os.O_PATH else int(flags, 8) & os.O_ACCMODE


INHIBITOR_LOCK = re.compile(r"/run/systemd/inhibit/[0-9]+\.ref")


def inhibitor_lock(
    proc_root: Path, pid: int, number: str, target: str, info: os.stat_result,
) -> bool:
    """The end of one of logind's inhibitor locks that logind hands a program.

    A browser holds one to save its state before a shutdown. It is a FIFO
    logind made: root owns it and nobody else may open it. The program only
    has the end that writes, so nothing reaches the window through it, and
    what reads the other end runs as root, like the system services the
    proof already accepts.
    """
    return (INHIBITOR_LOCK.fullmatch(target) is not None
            and info.st_uid == SYSTEM_OWNER
            and stat.S_IMODE(info.st_mode) & 0o077 == 0
            and descriptor_access(proc_root, pid, number) == os.O_WRONLY)


def verify_pipes(
    look: HostLook,
    fds: dict[int, list[tuple[str, str]]],
    relevant: set[int],
    paired: set[int],
) -> None:
    """Prove both ends of each anonymous pipe stay inside the inspected scope.

    `paired` are the sockets of the Unix connections with both ends inside.
    Their peers are known from the kernel, but a process outside that holds
    one of them as well can write into the window, as with a pipe.
    """
    proc_root, table = look.proc_root, look.table

    def unsettled() -> str:
        # Descriptors are read one process at a time: a pipe created, a child
        # forked after the table was read or a process ending between two
        # reads looks one-sided. If any holder's descriptors differ now, or
        # a holder has a child the table did not have, the scan is spoiled,
        # not proof of an outside end; resolve() may scan again. Otherwise
        # the pipe refuses.
        try:
            if any(descriptors(proc_root, current) != fds[current] for current in relevant):
                return "process-tree-changed"
            if any(state.parent in relevant and table.get(child) != state
                   for child, state in process_table(proc_root).items()):
                return "process-tree-changed"
        except TransportRefused:
            return "process-tree-changed"
        return "pipe-peer-unproven"

    modes: dict[str, set[int]] = {}
    for pid in relevant:
        for target, number in fds[pid]:
            if target.startswith("pipe:"):
                if not re.fullmatch(r"pipe:\[[0-9]+\]", target):
                    raise TransportRefused("pipe-peer-unproven")
                try:
                    mode = descriptor_access(proc_root, pid, number)
                    if mode is None:
                        raise ValueError("descriptor cannot read or write")
                except (OSError, ValueError) as exc:
                    raise TransportRefused(unsettled()) from exc
                modes.setdefault(target, set()).add(mode)
            elif target.startswith("/") and not re.fullmatch(r"/dev/pts/[0-9]+", target):
                # Named FIFOs can acquire new writers independently of this tree;
                # an inhibitor lock is the one the window cannot read from.
                try:
                    info = os.stat(f"{proc_root}/{pid}/fd/{number}")
                    refused = (stat.S_ISFIFO(info.st_mode)
                               and not inhibitor_lock(proc_root, pid, number, target, info))
                except (OSError, ValueError) as exc:
                    raise TransportRefused("descriptors-unreadable") from exc
                if refused:
                    raise TransportRefused("pipe-peer-unproven")
    if not modes and not paired:
        return
    if any(ends != {os.O_RDONLY, os.O_WRONLY} for ends in modes.values()):
        raise TransportRefused(unsettled())

    # Every other process is read for the same pipes and sockets. One that
    # ends during the scan holds nothing any more, but it may have started a
    # process the table predates: scan a fresh table again, a bounded number
    # of times.
    inside = dict.fromkeys(modes, "pipe-peer-unproven")
    inside.update((f"socket:[{inode}]", "unix-peer-unproven") for inode in paired)
    for attempt in range(PIPE_SCAN_ATTEMPTS):
        if attempt:
            look.again(relevant)
        vanished = False
        for other in look.table.keys() - relevant:
            try:
                entries = look.descriptors(other)
            except TransportRefused:
                vanished = look.ended(other) or vanished
                continue
            for target, _ in entries:
                if target in inside:
                    raise TransportRefused(inside[target])
        if not vanished:
            return
    raise TransportRefused("host-processes-unsettled")


def serves_guest_terminal(
    proc_root: Path, pid: int, fds: list[tuple[str, str]], opened: set[int],
) -> bool:
    """A hypervisor holding the master of one of the `opened` terminals."""
    if not any(target in PTY_MASTERS for target, _ in fds):
        return False
    try:
        # As the kernel names it: a program replaced since it was started
        # (an upgrade) keeps its name there and no longer resolves.
        executable = os.readlink(proc_root / str(pid) / "exe")
    except OSError as exc:
        raise TransportRefused("descriptors-unreadable") from exc
    return (hypervisor(executable, fds)
            and not opened.isdisjoint(terminal_masters(proc_root, pid, fds)))


def verify_terminal_holders(look: HostLook, relevant: set[int]) -> None:
    """No process outside the window holds a terminal the window draws.

    The session id finds every process whose controlling terminal it is,
    but not one that only holds it: `setsid ssh` typed in a terminal leaves
    the shell's session and tree, and its standard streams stay on the
    terminal, which then shows the remote session. So every other process
    is read for the slave of each master the window's processes hold. That
    includes the processes of a separate window started from this one: it
    accounts for its own channels, but what it writes to a terminal this
    window draws is shown here, so even one that only inherited an inner
    terminal (script) on its streams refuses. A controlling terminal is
    readable for every account, so one the window draws refuses first. As
    for pipes, a process whose descriptors cannot be read refuses when it is
    the operator's or may have been started from the window, and one that
    ends during the scan makes it read a fresh table. Neither says that a
    holder was found, so each has its own code.

    The other way round, a process of the window may have a terminal open
    whose master is outside. Every program started in another terminal does,
    so that alone says nothing. But a hypervisor serves a guest's serial line
    on such a master, and a program reading it shows that guest: it refuses.
    """
    proc_root = look.proc_root
    indexes = {index for pid in relevant
               for index in terminal_masters(proc_root, pid, look.descriptors(pid))}
    opened = {pts_index(look.table[pid].tty) for pid in relevant if pid in look.table}
    opened |= {int(target.removeprefix("/dev/pts/")) for pid in relevant
               for target, _ in look.descriptors(pid)
               if re.fullmatch(r"/dev/pts/[0-9]+", target)}
    opened -= indexes | {None}
    if not indexes and not opened:
        return
    terminals = {f"/dev/pts/{index}" for index in indexes}
    for attempt in range(PIPE_SCAN_ATTEMPTS):
        if attempt:
            look.again(relevant)
        vanished = False
        for other in look.table.keys() - relevant:
            if pts_index(look.table[other].tty) in indexes:
                raise TransportRefused("session-outside-window")
            try:
                entries = look.descriptors(other)
                guest = bool(opened) and serves_guest_terminal(proc_root, other, entries, opened)
            except TransportRefused:
                vanished = look.ended(other) or vanished
                continue
            if any(target in terminals for target, _ in entries):
                raise TransportRefused("session-outside-window")
            if guest:
                raise TransportRefused("hypervisor-running")
        if not vanished:
            return
    raise TransportRefused("host-processes-unsettled")


def peer_processes(
    look: HostLook,
    inode: int,
    executables: set[str],
) -> list[int]:
    """Find readable holders of a kernel peer endpoint among reviewed programs."""
    endpoint = f"socket:[{inode}]"
    found = []
    for pid in look.table:
        try:
            if (any(target == endpoint for target, _ in look.descriptors(pid))
                    and proc_executable(look.proc_root, pid) in executables
                    and read_process(look.proc_root, pid) == look.table[pid]):
                found.append(pid)
        except ProvenanceError:
            continue
    return found


def reviewed_script(proc_root: Path, pid: int, argv: list[str]) -> list[str]:
    """Only the system Python invocation can identify an installed entry point."""
    if proc_executable(proc_root, pid) != str(PYTHON.resolve()):
        return []
    if not argv or argv[0] not in ("python", "python3", "/usr/bin/python", "/usr/bin/python3"):
        return []
    if argv[1:3] == ["-I", OPERATION]:
        return argv[2:]
    if OPERATION in argv[1:]:
        return []
    return argv[1:]


HEALTH_SSH_OPTIONS = ["-F", "/dev/null", "-T", "-a", "-x", "-n", "-o", "ClearAllForwardings=yes"]
SSH_READY_OPTIONS = ["-T", "-o", "ConnectTimeout=1", "-o", "ConnectionAttempts=1"]
# The exact remote command emitted by hyperlabctl looking-glass health.
HEALTH_COMMAND_SHA256 = "f908ce9279725f5a3cdd917e45b5534624af95a0ed2eaceac26b30f190548a7e"


def status_probe(
    context: DetectionContext, tree: dict[int, ProcessState], root: int, pid: int, argv: list[str],
) -> tuple[ipaddress.IPv4Address, int] | None:
    """Identify the noninteractive health or readiness subprocess by its full invocation."""
    proc_root = context.proc_root
    parent = tree[pid].parent
    option_start = len(HEALTH_SSH_OPTIONS) + 1
    if (len(argv) < option_start + 2 or parent == root or tree[parent].parent == root
            or argv[1:option_start] != HEALTH_SSH_OPTIONS):
        return None
    bridge = tree[parent].parent
    cli = reviewed_script(proc_root, parent, process_argv(proc_root, parent))
    if (len(cli) != 5 or cli[:4] != [str(context.checkout / "tools/hyperlabctl/bin/hyperlabctl"),
                                      "--json", "looking-glass", "health"]
            or not MACHINE_NAME.fullmatch(cli[4])):
        return None
    machine = cli[4]
    if reviewed_script(proc_root, bridge, process_argv(proc_root, bridge)) != [
        MACHINE_ACTIONS, "stream-health", machine,
    ]:
        return None

    options = argv[option_start:-2]
    remote = argv[-1]
    if remote == "true" and options[-5:] == SSH_READY_OPTIONS:
        options = options[:-5]
    elif hashlib.sha256(remote.encode()).hexdigest() != HEALTH_COMMAND_SHA256:
        return None
    if len(options) % 2:
        return None
    required = {"BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes"}
    seen: set[str] = set()
    port = 22
    known_hosts = False
    for option, value in zip(options[::2], options[1::2]):
        if option == "-o" and value in required and value not in seen:
            seen.add(value)
            continue
        if option == "-o" and value.startswith("UserKnownHostsFile=") and not known_hosts:
            known_hosts = Path(value.partition("=")[2]).is_absolute()
            if known_hosts:
                continue
        if option == "-i" and option not in seen and Path(value).is_absolute():
            seen.add(option)
            continue
        if option == "-p" and option not in seen and re.fullmatch(r"[1-9][0-9]{0,4}", value):
            port = int(value)
            if port <= 65535:
                seen.add(option)
                continue
        return None

    address = context.inventory_address(machine)
    if (not required.issubset(seen) or not known_hosts or "-i" not in seen or address is None
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+@" + re.escape(str(address)), argv[-2])):
        return None
    target = destination(context, machine, "ssh")
    if address not in context.networks()[target.network][0]:
        return None
    return address, port


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    require(len(value) == len(pairs), "ambiguous JSON key")
    return value


def operation_peer(
    context: DetectionContext,
    look: HostLook,
    tree: dict[int, ProcessState],
    pid: int,
    endpoint: str,
    peer: int,
) -> bool:
    """Bind the observer socket to the matching reviewed operation unit."""
    proc_root = context.proc_root
    invocation = reviewed_script(proc_root, pid, process_argv(proc_root, pid))
    if (len(invocation) != 3 or invocation[:2] != [OPERATION, "attach"]
            or not re.fullmatch(r"[0-9a-f]{32}", invocation[2])):
        return False
    oid = invocation[2]
    runtime = context.runtime_dir
    directory = runtime / "hyperlab" / "operations"
    if endpoint != str(directory / f"{oid}.sock"):
        return False

    def cgroup(current: int) -> str:
        value = (proc_root / str(current) / "cgroup").read_text(encoding="utf-8").splitlines()
        return value[0][3:] if len(value) == 1 and value[0].startswith("0::/") else ""

    try:
        for path in (runtime, directory.parent, directory):
            info = path.lstat()
            if not (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o700):
                return False
        info = Path(endpoint).lstat()
        if not (stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == 0o600):
            return False
        record = json.loads(
            policy_bytes(directory / f"{oid}.json", owner=os.getuid(), private=True),
            object_pairs_hook=unique_json_object,
        )
        unit = f"hyperlab-operation-{oid}.service"
        if (type(record.get("schema")) is not int or record["schema"] != 1
                or record.get("operation_id") != oid
                or record.get("unit") != unit.removesuffix(".service")
                or record.get("phase") != "running" or record.get("reason") != "awaiting-become-password"
                or record.get("action_id") not in OPERATION_BECOME_ACTIONS
                or record.get("checkout") != str(context.repo)):
            return False

        parent = Path(cgroup(pid))
        owner = os.getuid()
        manager = Path(f"/user.slice/user-{owner}.slice/user@{owner}.service")
        if not parent.is_relative_to(manager) or not re.fullmatch(rf"hyperlab-view-{oid}-[0-9a-f]{{8}}\.service", parent.name):
            return False
        holders = peer_processes(look, peer, {str(PYTHON.resolve())})
        return len(holders) == 1 and holders[0] not in tree and (
            cgroup(holders[0]) == str(parent.with_name(unit))
            and inspect_process(proc_root, holders[0]) is None
            and reviewed_script(proc_root, holders[0], process_argv(proc_root, holders[0]))
            == [OPERATION, "run", oid]
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return False


# Session services below the runtime directory, by the real executable that
# must hold the server end. Arch installs pipewire-pulse as a link to the
# pipewire binary, so the pulse socket is served by /usr/bin/pipewire.
DESKTOP_SERVICES = {
    "bus": ("/usr/bin/dbus-broker", "/usr/bin/dbus-daemon"),
    "pipewire-0": ("/usr/bin/pipewire",),
    "pulse/native": ("/usr/bin/pipewire-pulse", "/usr/bin/pipewire"),
}


def desktop_peer(context: DetectionContext, look: HostLook,
                 endpoint: str, peer: int) -> bool:
    path = Path(endpoint)
    if path.parent == context.runtime_dir and re.fullmatch(r"wayland-[0-9]+", path.name):
        executables = set(COMPOSITORS.values())
    elif path == Path(os.environ.get("SWAYSOCK") or ".") and path.is_relative_to(context.runtime_dir):
        executables = {COMPOSITORS["sway"]}
    elif (path.parent.parent == context.runtime_dir / "hypr"
          and path.parent.name == os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
          and path.name in (".socket.sock", ".socket2.sock")):
        executables = {COMPOSITORS["hyprland"]}
    elif path.is_relative_to(context.runtime_dir) and str(
            path.relative_to(context.runtime_dir)) in DESKTOP_SERVICES:
        executables = set(DESKTOP_SERVICES[str(path.relative_to(context.runtime_dir))])
    else:
        return False
    return len(peer_processes(look, peer, executables)) == 1


def system_accounts(account: str) -> set[int]:
    """Root, and the named service account when this host has one."""
    try:
        return {SYSTEM_OWNER, pwd.getpwnam(account).pw_uid}
    except KeyError:
        return {SYSTEM_OWNER}


def local_resolver_uid(address: Any) -> int | None:
    if str(address) not in ("127.0.0.53", "127.0.0.54"):
        return None
    try:
        return pwd.getpwnam("systemd-resolve").pw_uid
    except KeyError:
        return None


def local_dns(row: InetSocket, others: list[InetSocket]) -> bool:
    uid = local_resolver_uid(row.remote[0])
    if row.table != "udp" or row.remote[1] != 53 or uid is None:
        return False
    listeners = [other for other in others if other.table == row.table
                 and other.local[1] == row.remote[1]
                 and (other.local[0] == row.remote[0] or other.local[0].is_unspecified)]
    return (len(listeners) == 1 and listeners[0].local == row.remote
            and listeners[0].remote[0].is_unspecified and listeners[0].owner == uid)


def process_namespace(proc_root: Path, pid: int) -> str:
    try:
        return os.readlink(proc_root / str(pid) / "ns" / "net")
    except FileNotFoundError:
        if proc_root == Path("/proc"):
            raise TransportRefused("sockets-unreadable") from None
        return f"pid:{pid}"


@functools.lru_cache(maxsize=4096)
def socket_below(name: str, directory: Path) -> bool:
    """Whether a socket's name is a path below `directory`; names recur."""
    return Path(name).is_relative_to(directory)


def inet_evidence(
    inet: dict[int, list[InetSocket]], kernel: set[int], sockets: set[int],
) -> dict[int, tuple[list[InetSocket], bool, dict[int, list[InetSocket]]]]:
    # Keep the held rows and the other rows used to distinguish local peers
    # or verify the DNS stub. Ignore unrelated connections in the namespace.
    evidence = {}
    for inode in sockets:
        rows = inet.get(inode, [])
        peers = {
            other: matches for other, matches in inet.items()
            if any(row.table == peer.table and (
                (row.remote == peer.local and row.local == peer.remote)
                or (row.table == "udp" and row.remote[1] == 53
                    and peer.local[1] == 53
                    and (peer.local[0] == row.remote[0] or peer.local[0].is_unspecified))
            ) for row in rows for peer in matches)
        }
        evidence[inode] = (rows, inode in kernel, peers)
    return evidence


def unix_evidence(unix: dict[int, UnixSocket], sockets: set[int]) -> dict[int, UnixSocket | None]:
    peers = {row.peer for inode, row in unix.items()
             if inode in sockets and row.peer is not None}
    return {inode: unix.get(inode) for inode in sockets | peers}


def prove_no_reach(
    context: DetectionContext,
    table: dict[int, ProcessState],
    tree: dict[int, ProcessState],
    pid: int,
    kinds: dict[int, str | None],
    sessions: list[int],
    window_id: str,
    not_after: float,
) -> None:
    """Refuse unless every relevant process and channel is accounted for.

    The proof must be complete, final validation included, by `not_after`
    on evidence_clock(); a slower one is stale and refuses.
    """
    proc_root = context.proc_root
    networks = [subnet for subnet, _ in context.networks().values()]
    device, root = context.looking_glass()
    # Read even the separately mapped subtree before excluding any channels.
    # A missing descriptor list leaves that boundary unproven.
    look = HostLook(proc_root, table, pid)
    fds = {current: look.descriptors(current) for current in tree}
    executables = {current: proc_executable(proc_root, current) for current in tree}
    if any(transport_kind(executable) != kinds[current] for current, executable in executables.items()):
        raise TransportRefused("process-tree-changed")
    candidates = {
        current for current, executable in executables.items() if current != pid and (
            kinds[current] in VIEWER_TRANSPORTS or executable in TERMINAL_EXECUTABLES
        )
    }
    bindings = mapped_surfaces(context) if candidates else {}
    excluded = bind_separate_windows(context, tree, pid, candidates, bindings, sessions, window_id, fds)

    held = {current: held_sockets(entries) for current, entries in fds.items() if current not in excluded}
    companion_trees = window_companions(context, table, tree, pid, held, fds, executables, look)
    companions = set().union(*companion_trees.values())
    if any(hypervisor(executables[current], fds[current]) for current in held):
        raise TransportRefused("hypervisor-running")
    connected = set().union(*held.values())
    unix = context.unix_sockets() if connected else {}
    # Connections whose two ends the inspected processes hold.
    paired = {
        inode for inode in connected
        if inode in unix and unix[inode].peer in connected and unix[inode].peer in unix
        and unix[unix[inode].peer].peer == inode
    }
    verify_pipes(look, fds, set(held), paired)
    kinds = {**kinds, **dict.fromkeys(companions)}
    operators = {current: process_argv(proc_root, current) for current in held if kinds[current]}
    virsh = {current for current, argv in operators.items() if kinds[current] == "virsh"
             and tree[current].session not in sessions and virsh_query(argv)}
    status_ssh = {
        current: status_probe(context, tree, pid, current, argv)
        for current, argv in operators.items()
        if kinds[current] == "ssh" and not tree[current].tty
    }
    if set(operators) - virsh - {current for current, peer in status_ssh.items() if peer is not None}:
        raise TransportRefused("unaccounted-transport")

    if any(target == device for current in held for target, _ in fds[current]):
        raise TransportRefused("looking-glass-device-held")

    namespaces: dict[str, tuple[dict[int, list[InetSocket]], set[int]]] = {}
    namespace_pids: dict[int, str] = {}
    desktop: dict[tuple[str, int], bool] = {}
    operations: set[tuple[int, str, int]] = set()
    if connected:
        displays = {
            inode for server, entry in unix.items()
            if entry.name and entry.name.startswith("/") and socket_below(entry.name, root)
            for inode in (server, entry.peer) if inode is not None
        }
        for current, sockets in held.items():
            if not sockets:
                continue
            namespace = process_namespace(proc_root, current)
            namespace_pids[current] = namespace
            if namespace not in namespaces:
                namespaces[namespace] = namespace_sockets(proc_root, current)
            inet, kernel = namespaces[namespace]
            others = [row for rows in inet.values() for row in rows]
            for inode in sorted(sockets):
                if inode in displays:
                    raise TransportRefused("machine-display-connected")
                if inode in unix:
                    entry = unix[inode]
                    peer = unix.get(entry.peer)
                    if (entry.peer in connected and peer is not None and peer.peer == inode
                            and current not in virsh and current not in status_ssh):
                        continue
                    if entry.peer is None and entry.kind == socket.SOCK_STREAM and entry.state in (7, 10):
                        continue  # Unconnected stream or listener.
                    if entry.peer is None or peer is None or peer.peer != inode or not peer.name:
                        raise TransportRefused("unix-peer-unproven")
                    if (peer.name in SYSTEM_SOCKETS and current not in virsh
                            and peer.uid in system_accounts(SYSTEM_SOCKETS[peer.name])):
                        continue
                    if peer.uid == SYSTEM_OWNER and current in virsh and peer.name in LIBVIRT_SOCKETS:
                        continue
                    key = (peer.name, entry.peer)
                    if key not in desktop:
                        desktop[key] = desktop_peer(context, look, *key)
                    if current in virsh:
                        raise TransportRefused("unix-peer-unproven")
                    if not desktop[key]:
                        if not operation_peer(context, look, tree, current, *key):
                            raise TransportRefused("unix-peer-unproven")
                        operations.add((current, *key))
                elif inode in inet:
                    if len(inet[inode]) != 1 or current in virsh:
                        raise TransportRefused("network-peer-unproven")
                    row = inet[inode][0]
                    if current in status_ssh:
                        if (row.remote != status_ssh[current] or row.table != "tcp"
                                or sum(other in inet for other in sockets) != 1):
                            raise TransportRefused("network-peer-unproven")
                        if row.state == TCP_ESTABLISHED:
                            ssh_destination(context, current)
                    else:
                        check_network_peer(row, networks, others)
                elif inode not in kernel:
                    raise TransportRefused("socket-unaccounted")

    verify_terminal_holders(look, set(held))
    if evidence_clock() > not_after:
        raise TransportRefused("host-evidence-stale")
    if candidates:
        current_bindings = mapped_surfaces(context)
        if any(current_bindings.get(candidate) != bindings.get(candidate) for candidate in candidates):
            raise TransportRefused("surface-binding-unproven")
        bind_separate_windows(context, tree, pid, candidates, current_bindings, sessions, window_id, fds)
    # The second look. It shares nothing with the first: whatever changed in
    # between, or was read too early there, is seen here.
    look = verify_process_tree(proc_root, pid, tree, sessions, fds, companion_trees)
    verify_pipes(look, fds, set(held), paired)
    verify_terminal_holders(look, set(held))
    if connected:
        refreshed_unix = context.unix_sockets(refresh=True)
        if unix_evidence(refreshed_unix, connected) != unix_evidence(unix, connected):
            raise TransportRefused("socket-state-changed")
        updated: dict[str, tuple[dict[int, list[InetSocket]], set[int]]] = {}
        for current, namespace in namespace_pids.items():
            if process_namespace(proc_root, current) != namespace:
                raise TransportRefused("socket-state-changed")
            if namespace not in updated:
                updated[namespace] = namespace_sockets(proc_root, current)
            sockets = held[current]
            if inet_evidence(*updated[namespace], sockets) != inet_evidence(*namespaces[namespace], sockets):
                raise TransportRefused("socket-state-changed")
        if (any(accepted and not desktop_peer(context, look, *key)
                for key, accepted in desktop.items())
                or any(not operation_peer(context, look, tree, current, path, peer)
                       for current, path, peer in operations)):
            raise TransportRefused("unix-peer-unproven")
    if (any(proc_executable(proc_root, current) != executable for current, executable in executables.items())
            or any(process_argv(proc_root, current) != argv for current, argv in operators.items())
            or read_process(proc_root, pid) != tree[pid]):
        raise TransportRefused("process-tree-changed")
    # Everything above was read again; only now may it count as fresh.
    if evidence_clock() > not_after:
        raise TransportRefused("host-evidence-stale")


# How far the proof follows what the window is joined to outside its own tree:
# processes in all, and steps from one helper to the next.
COMPANION_LIMIT = 64
COMPANION_ROUNDS = 4


def left_by_window(
    proc_root: Path, table: dict[int, ProcessState], pid: int, window: int,
) -> bool:
    """A process the window, or a program in it, may have left behind.

    Its parent has gone, so init or the operator's user manager adopted it,
    and it started no earlier than the window's process. Below any other
    parent it belongs to that program, and an older one was never the
    window's. This says only where it can come from: what it reaches is
    still to be proven.
    """
    if window not in table or int(table[pid].start_ticks) < int(table[window].start_ticks):
        return False
    parent = table[pid].parent
    return parent == 1 or user_manager(proc_root, table, parent)


def window_companions(
    context: DetectionContext,
    table: dict[int, ProcessState],
    tree: dict[int, ProcessState],
    window: int,
    held: dict[int, set[int]],
    fds: dict[int, list[tuple[str, str]]],
    executables: dict[int, str],
    look: HostLook,
) -> dict[int, dict[int, ProcessState]]:
    """Process subtrees outside the window joined to it by channels with no name.

    A program may keep a helper outside its own process tree, such as the
    crash handlers a browser starts and leaves to the init process. It talks
    to them over a socket pair that has no name, and they keep the standard
    streams they were started with, pipes of the window's included. Such a
    helper is read and checked along with its descendants, whatever its
    program is called. Each process must belong to the operator, pass the
    transport check, and account for its own pipes and sockets, which may
    lead to a further helper. A named server needs its own reviewed binding.

    Anything can be handed a pipe, so a process that only holds one must
    also be an orphan the window may have left; any other holder refuses.
    """
    pending = set().union(*held.values())
    pipes = {target for current in held for target, _ in fds[current] if target.startswith("pipe:")}
    followed: set[str] = set()
    companion_trees: dict[int, dict[int, ProcessState]] = {}
    companions: set[int] = set()
    # A process that cannot be listed joins nothing here: the pipe scan
    # decides about it, and the second look lists every one again.
    for step in range(COMPANION_ROUNDS + 1):
        unix = context.unix_sockets() if pending else {}
        connected = set().union(*held.values())
        wanted = {
            f"socket:[{unix[inode].peer}]" for inode in pending
            if inode in unix and not unix[inode].name and unix[inode].peer is not None
            and unix[inode].peer not in connected
            and unix[inode].peer in unix and not unix[unix[inode].peer].name
        }
        if not wanted and not pipes:
            break
        paired, holders = [], []
        for other in sorted(table.keys() - tree.keys() - companions):
            try:
                entries = look.descriptors(other)
            except TransportRefused:
                continue
            if any(target in wanted for target, _ in entries):
                paired.append(other)
            elif any(target in pipes for target, _ in entries):
                holders.append(other)
        if step == COMPANION_ROUNDS and (paired or holders):
            raise TransportRefused("unix-peer-unproven" if paired else "pipe-peer-unproven")

        followed |= pipes
        pending, pipes = set(), set()
        # Orphans first: one may be the parent of another holder.
        holders.sort(key=lambda other: not left_by_window(context.proc_root, table, other, window))
        for other in paired + holders:
            if other in companions:
                continue
            refusal = "unix-peer-unproven" if other in paired else "pipe-peer-unproven"
            if other not in paired and not left_by_window(context.proc_root, table, other, window):
                raise TransportRefused(refusal)
            subtree = process_tree(table, other)
            if set(subtree) & tree.keys() or len(companions | subtree.keys()) > COMPANION_LIMIT:
                raise TransportRefused(refusal)
            companion_trees[other] = subtree
            for member in subtree.keys() - companions:
                if inspect_process(context.proc_root, member) is not None:
                    raise TransportRefused("unaccounted-transport")
                fds[member] = look.descriptors(member)
                executables[member] = proc_executable(context.proc_root, member)
                held[member] = held_sockets(fds[member])
                pending |= held[member]
                pipes |= {target for target, _ in fds[member] if target.startswith("pipe:")}
            companions.update(subtree)
        pipes -= followed
    return companion_trees


def check_network_peer(row: InetSocket, networks: list[Any], others: list[InetSocket]) -> None:
    address = row.remote[0]
    if address.is_unspecified:
        if row.table in ("tcp", "tcp6") and row.state in ("07", "0A"):
            return
        # An unconnected datagram socket can send to any address, a
        # Machine's included, and nothing the host reads passively says
        # where it sent (the browser case observed on 2026-12-06).
        if row.table in ("udp", "udp6", "udplite", "udplite6"):
            raise TransportRefused("datagram-destination-unproven")
        raise TransportRefused("network-peer-unproven")
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if any(address in subnet for subnet in networks) or (address.version == 6 and address.is_link_local):
        raise TransportRefused("machine-network-peer")
    if (address.is_loopback or row.local[0] == row.remote[0]
            or any(other.table == row.table and other.local == row.remote and other.remote == row.local
                   for other in others)):
        if not local_dns(row, others):
            raise TransportRefused("loopback-peer-unproven")
    elif row.table not in ("tcp", "tcp6"):
        raise TransportRefused("network-peer-unproven")


def verify_process_tree(
    proc_root: Path,
    pid: int,
    original: dict[int, ProcessState],
    sessions: list[int],
    fds: dict[int, list[tuple[str, str]]],
    companion_trees: dict[int, dict[int, ProcessState]],
) -> HostLook:
    """A second look at the host, refused unless the window's processes are the same."""
    look = HostLook(proc_root, process_table(proc_root), pid)
    current = look.table
    if pid not in current:
        raise TransportRefused("window-process-gone")
    if (process_tree(current, pid) != original
            or any(root not in current or process_tree(current, root) != subtree
                   for root, subtree in companion_trees.items())
            or any(row.session in sessions and member not in original for member, row in current.items())
            or any(look.descriptors(member) != entries for member, entries in fds.items())):
        raise TransportRefused("process-tree-changed")
    return look


def detect_transport(
    *,
    repo: Path,
    proc_root: Path,
    pid: int,
    runtime_dir: Path,
    window_id: str = "",
    evidence_deadline: float | None = None,
) -> list[Destination]:
    """Every Machine the window of `pid` provably reaches.

    Three outcomes. Proven Machines: a list naming them. Cannot tell: a
    TransportRefused, whenever the window holds, or may hold, a transport
    whose destination is not proven, shows a session this function cannot
    follow, or holds anything prove_no_reach() refuses. Reaches no Machine:
    [], only for a window whose terminal sessions are wholly inside its
    process tree and contain no transport, multiplexer or relay the reviewed
    table names, and whose every process prove_no_reach() read and cleared.
    That last answer holds only if the proof finished within
    HOST_EVIDENCE_MAX_AGE of its first read, and before `evidence_deadline`
    when the caller gives one.
    """
    not_after = evidence_clock() + HOST_EVIDENCE_MAX_AGE
    if evidence_deadline is not None:
        not_after = min(not_after, evidence_deadline)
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
    tree = process_tree(table, pid)
    kinds = {current: inspect_process(proc_root, current) for current in tree}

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
        try:
            prove_no_reach(context, table, tree, pid, kinds, sessions, window_id, not_after)
        except (ProvenanceError, OSError):
            if not (proc_root / str(pid)).exists():
                raise TransportRefused("window-process-gone") from None
            # A descendant that ended while it was read, gone or not yet
            # reaped, spoils this scan only; resolve() may scan again.
            if any(process_ended(proc_root, current) for current in tree):
                raise TransportRefused("process-tree-changed") from None
            raise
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


# ------------------------------------------------- the platform's own panel

# The panel as the shell role and the Hyprland role install it. A contract
# keeps these equal to the unit file, its destination and the config root.
PANEL_UNIT = "hyperlab-quickshell.service"
PANEL_UNIT_FILE = "/etc/systemd/user/hyperlab-quickshell.service"
PANEL_PROGRAM = "/usr/bin/qs"
PANEL_EXECUTABLE = "/usr/bin/quickshell"
PANEL_ARGV = [PANEL_PROGRAM, "-c", "hyperlab"]
PANEL_CONFIG = "/etc/xdg/quickshell/hyperlab"
# The class Quickshell gives the panel's windows. Like the managed hints it
# never assigns trust: another program that shows it is no host window.
PANEL_APP_ID = "org.quickshell"
# What the unit sets, and the only variable of its kind the panel may carry.
PANEL_ENVIRONMENT = {"QS_DISABLE_FILE_WATCHER": "1"}
# Variables that choose what the panel loads: libraries, Qt and QML modules,
# Quickshell's configuration, manifest and application id, and the place a
# user configuration is looked for.
PANEL_LOADER_PREFIXES = ("LD_", "QT_", "QML", "QS_", "XDG_CONFIG_")
# Quickshell looks for `-c hyperlab` in the user's configuration first, and
# reads a manifest that can map the name elsewhere.
PANEL_USER_CONFIG = ("hyperlab", "manifest.conf")
# The directory the ownership walk stops at, included; root owns it all.
SYSTEM_ROOT = "/"
ROOT_UID = 0
MANAGER_SOCKET = ("systemd", "io.systemd.Manager")
# An executable memory file the process made itself (the QML engine's JIT).
MEMORY_FILE = re.compile(r"/memfd:[^/]* \(deleted\)")


def file_status(path: str) -> os.stat_result:
    """The file itself, links not followed."""
    return os.lstat(path)


def operator_home() -> str:
    return pwd.getpwuid(os.getuid()).pw_dir


def pidfd_inode(pid: int) -> int:
    """The identity of the process `pid` names now, which no later process shares."""
    handle = os.pidfd_open(pid)
    try:
        return os.fstat(handle).st_ino
    finally:
        os.close(handle)


def peer_credentials(channel: socket.socket) -> tuple[int, int]:
    """The process and user at the other end of a connected Unix socket."""
    peer, uid, _ = struct.unpack("=iII", channel.getsockopt(socket.SOL_SOCKET,
                                                            socket.SO_PEERCRED, 12))
    return peer, uid


def manager_unit(runtime_dir: Path, unit: str) -> tuple[int, dict[str, Any]]:
    """What the operator's user manager says of `unit`, and who said it.

    One Varlink call, `io.systemd.Unit.List`, which only reads. The caller
    binds the answering process to the manager itself.
    """
    deadline = time.monotonic() + IPC_TIMEOUT
    request = json.dumps({"method": "io.systemd.Unit.List",
                          "parameters": {"name": unit}}).encode() + b"\0"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.settimeout(IPC_TIMEOUT)
        channel.connect(str(runtime_dir.joinpath(*MANAGER_SOCKET)))
        peer, uid = peer_credentials(channel)
        require(uid == os.getuid(), "the manager socket is another account's")
        channel.sendall(request)
        reply = bytearray()
        while b"\0" not in reply:
            channel.settimeout(max(0.001, deadline - time.monotonic()))
            data = channel.recv(65536)
            require(bool(data), "the manager closed without an answer")
            reply.extend(data)
            require(len(reply) <= IPC_LIMIT and time.monotonic() < deadline,
                    "the manager's answer is too long or too late")
    end = reply.index(b"\0")
    require(end == len(reply) - 1, "the manager sent more than one answer")
    message = json.loads(reply[:end], object_pairs_hook=unique_json_object)
    require(isinstance(message, dict) and set(message) == {"parameters"}
            and isinstance(message["parameters"], dict),
            "the manager refused or answered in another shape")
    return peer, message["parameters"]


def system_owned(path: str, checked: dict[str, os.stat_result]) -> os.stat_result:
    """`path` and every directory above it: root's, and nobody else may write.

    `checked` holds what this answer has already read.
    """
    require(os.path.isabs(path) and os.path.normpath(path) == path,
            "a panel path is not absolute and plain")
    current, found = path, None
    while True:
        status = checked.get(current)
        if status is None:
            status = file_status(current)
            require(status.st_uid == ROOT_UID and not status.st_mode & 0o022
                    and (current == path or stat.S_ISDIR(status.st_mode)),
                    f"{current} is not root's alone")
            checked[current] = status
        found = found or status
        if current in (SYSTEM_ROOT, "/"):
            return found
        current = os.path.dirname(current)


def system_tree(root: str, checked: dict[str, os.stat_result]) -> None:
    """Every file and directory of an installed tree, links refused."""
    pending = [root]
    while pending:
        current = pending.pop()
        status = system_owned(current, checked)
        if stat.S_ISDIR(status.st_mode):
            pending.extend(os.path.join(current, name) for name in os.listdir(current))
        else:
            require(stat.S_ISREG(status.st_mode), f"{current} is neither a file nor a directory")


def panel_environment(proc_root: Path, pid: int) -> None:
    """Nothing of the session chooses what the panel loads."""
    raw = (proc_root / str(pid) / "environ").read_bytes()
    require(raw.endswith(b"\0"), "the panel environment is cut short")
    values: dict[str, str] = {}
    for entry in raw[:-1].decode("utf-8").split("\0"):
        name, equals, value = entry.partition("=")
        require(bool(name) and equals == "=" and name not in values,
                "the panel environment is ambiguous")
        values[name] = value
    for name, value in values.items():
        if name in PANEL_ENVIRONMENT:
            require(value == PANEL_ENVIRONMENT[name], f"the panel has another {name}")
        else:
            require(not name.startswith(PANEL_LOADER_PREFIXES), f"the panel has {name}")
    require(all(name in values for name in PANEL_ENVIRONMENT), "the panel lacks its unit's environment")
    home = operator_home()
    require(values.get("HOME") == home, "the panel has another home")
    for name in PANEL_USER_CONFIG:
        try:
            file_status(os.path.join(home, ".config", "quickshell", name))
        except (FileNotFoundError, NotADirectoryError):
            continue
        raise ProvenanceError(f"a user configuration names the panel: {name}")


def panel_mappings(proc_root: Path, pid: int, checked: dict[str, os.stat_result]) -> None:
    """Every file the panel runs code from: root's, and the one now at its path."""
    text = (proc_root / str(pid) / "maps").read_text(encoding="utf-8")
    for line in text.splitlines():
        fields = line.split(maxsplit=5)
        require(len(fields) >= 5 and len(fields[1]) == 4 and fields[4].isdigit(),
                "the panel's memory map is unreadable")
        path = fields[5] if len(fields) == 6 else ""
        # Anonymous code ([vdso], a JIT's pages) comes from no file.
        if "x" not in fields[1] or not path.startswith("/") or MEMORY_FILE.fullmatch(path):
            continue
        # A file replaced since it was mapped can no longer be read.
        status = system_owned(path, checked)
        require(stat.S_ISREG(status.st_mode) and status.st_ino == int(fields[4]),
                f"the panel runs code that is not {path}")


def prove_shell_panel(
    *,
    proc_root: Path,
    pid: int,
    runtime_dir: Path,
    evidence_deadline: float | None = None,
) -> None:
    """The window's process is the panel the host installed, as it was installed.

    Facts a guest, or a program of the operator's with the panel's name or
    title, cannot supply: the operator's user manager names this very process
    (its PID and the pidfd identity no later process shares) the main process
    of the panel's unit, loaded from the reviewed file with no drop-in and
    nothing waiting for a reload; the process runs the reviewed program and
    arguments in that unit's cgroup and namespaces, untraced; the unit file,
    the program, the installed QML and every file the process runs code from
    are root's and writable by nobody else; no variable of the session or
    user configuration chooses what it loads. All of it is read for every
    answer, and the process is the same one at the end. The proof does not
    defend against code running as the operator (ADR 0039).

    Refuses `panel-identity-unproven`, or `host-evidence-stale` past the
    one-second bound.
    """
    not_after = evidence_clock() + HOST_EVIDENCE_MAX_AGE
    if evidence_deadline is not None:
        not_after = min(not_after, evidence_deadline)
    uid = os.getuid()
    try:
        first = read_process(proc_root, pid)
        require(first is not None, "the panel process is gone")
        identity = pidfd_inode(pid)
        require(proc_executable(proc_root, pid) == PANEL_EXECUTABLE
                and process_argv(proc_root, pid) == PANEL_ARGV,
                "the process is not the reviewed panel program")
        status = read_kernel_file(f"{proc_root}/{pid}/status")
        require(process_uids(proc_root, pid) == [str(uid)] * 4
                and re.search(r"^TracerPid:\s*0$", status, re.M) is not None,
                "the panel is another account's or traced")
        cgroup = read_kernel_file(f"{proc_root}/{pid}/cgroup")
        require(cgroup.startswith("0::/") and cgroup.endswith("\n") and cgroup.count("\n") == 1,
                "the panel's cgroup is unreadable")
        group = cgroup[3:-1]

        peer, unit = manager_unit(runtime_dir, PANEL_UNIT)
        manager = read_process(proc_root, peer)
        require(manager is not None and first.parent == peer
                and user_manager(proc_root, {peer: manager}, peer),
                "the panel's parent did not answer as the user manager")
        context, runtime = unit["context"], unit["runtime"]
        main = runtime["Service"]["MainPID"]
        require(context["ID"] == PANEL_UNIT and context["Transient"] is False
                and context.get("FragmentPath") == PANEL_UNIT_FILE
                and not context.get("DropInPaths") and context.get("SourcePath") is None
                and [(command["path"], command["arguments"])
                     for command in context["Service"]["ExecStart"]]
                == [(PANEL_PROGRAM, PANEL_ARGV)]
                and runtime["LoadState"] == "loaded" and runtime["ActiveState"] == "active"
                and runtime["NeedDaemonReload"] is False,
                "the user manager runs another panel unit")
        require((main["pid"], main["pidfdId"]) == (pid, identity),
                "the user manager names another main process")
        require(runtime["CGroup"]["Path"] == group
                and group.startswith(f"/user.slice/user-{uid}.slice/user@{uid}.service/")
                and group.endswith(f"/{PANEL_UNIT}"),
                "the panel runs outside its unit's cgroup")

        process = proc_root / str(pid)
        own = proc_root / "self"
        require(all(os.readlink(process / "ns" / name) == os.readlink(own / "ns" / name)
                    for name in ("mnt", "user"))
                and os.readlink(process / "root") == "/",
                "the panel sees another file system")
        panel_environment(proc_root, pid)

        checked: dict[str, os.stat_result] = {}
        require(stat.S_ISREG(system_owned(PANEL_UNIT_FILE, checked).st_mode)
                and stat.S_ISREG(system_owned(PANEL_EXECUTABLE, checked).st_mode),
                "the panel unit or program is not a file")
        system_owned(os.path.dirname(PANEL_PROGRAM), checked)
        require(os.path.realpath(PANEL_PROGRAM) == PANEL_EXECUTABLE,
                "the panel command names another program")
        system_tree(PANEL_CONFIG, checked)
        panel_mappings(proc_root, pid, checked)

        require(read_process(proc_root, pid) == first and pidfd_inode(pid) == identity,
                "the panel process changed during the proof")
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        # ProvenanceError and TransportRefused are ValueErrors.
        raise TransportRefused("panel-identity-unproven") from exc
    if evidence_clock() > not_after:
        raise TransportRefused("host-evidence-stale")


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


# Refusals a process starting or ending during the scan can cause. A
# descriptor listing fails when its process ends or a descriptor closes
# while it is read (seen live on 2026-12-08); a lasting failure refuses
# again on every attempt.
RESCANNED_REFUSALS = frozenset({
    "process-tree-changed", "socket-state-changed", "descendant-not-inspectable",
    "sockets-unreadable", "descriptors-unreadable",
})
DETECTION_ATTEMPTS = 3


def resolve(
    *,
    repo: Path,
    surface: dict[str, Any],
    registry: dict[str, Any],
    proc_root: Path,
    runtime_dir: Path | None = None,
    evidence_deadline: float | None = None,
) -> dict[str, Any]:
    """The provenance answer for one compositor snapshot.

    `evidence_deadline` (evidence_clock() seconds) bounds a Host answer for
    a window: its proof must be complete by then. The caller passes the
    instant its presentation of the previous answer expires, or one
    HOST_EVIDENCE_MAX_AGE after the request; the resolver never lets a
    proof run past HOST_EVIDENCE_MAX_AGE from its own first read.
    """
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
        # A busy desktop starts and ends processes all the time; one doing
        # so during the scan spoils only that scan. While the window process
        # itself is unchanged, a fresh complete scan is as good as the next
        # poll, so a few are tried within the same evidence deadline.
        refusal: str | None = None
        destinations: list[Destination] = []
        try:
            window = read_process(proc_root, pid)
        except ProvenanceError:
            window = None
        try:
            program = proc_executable(proc_root, pid)
        except ProvenanceError:
            program = None
        scan = runtime_dir if runtime_dir is not None else default_runtime_dir()

        # The panel program speaks only for the panel the host installed:
        # its own proof, never the one below, which its libvirt connections
        # and short-lived bridges keep spoiling. Another configuration, a
        # second copy or a changed installation of it is no host window,
        # whatever it draws.
        if program == PANEL_EXECUTABLE:
            try:
                prove_shell_panel(
                    proc_root=proc_root,
                    pid=pid,
                    runtime_dir=scan,
                    evidence_deadline=evidence_deadline,
                )
            except TransportRefused as exc:
                refusal = exc.code
            if refusal is None and not managed_hint(surface["app_id"]):
                return host_panel(surface=surface)

        for _attempt in range(0 if program == PANEL_EXECUTABLE else DETECTION_ATTEMPTS):
            refusal = None
            try:
                destinations = detect_transport(
                    repo=repo,
                    proc_root=proc_root,
                    pid=pid,
                    window_id=surface["window_id"],
                    evidence_deadline=evidence_deadline,
                    runtime_dir=scan,
                )
            except TransportRefused as exc:
                destinations, refusal = [], exc.code
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                destinations, refusal = [], "detection-failed"
            try:
                unchanged = window is not None and read_process(proc_root, pid) == window
            except ProvenanceError:
                unchanged = False
            if refusal not in RESCANNED_REFUSALS or not unchanged:
                break

        if destinations:
            return detected(
                surface=surface,
                destinations=destinations,
            )

        # A window that calls itself the panel and is not the panel proven
        # above is not the host's own either: the class only takes Host
        # away, and a proven Machine above still wins over it.
        if refusal is None and surface["app_id"] == PANEL_APP_ID:
            refusal = "panel-identity-unproven"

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

    if entry["surface_kind"] == "guest-app":
        if (
            observed_executable
            != expected_executable("guest-app")
        ):
            return unresolved(
                surface=surface,
                reason="registered-executable-mismatch",
            )

        try:
            argv = process_argv(proc_root, pid)
        except TransportRefused:
            argv = []

        if argv != guest_app_argv(
            repo,
            runtime_dir if runtime_dir is not None else default_runtime_dir(),
            entry["domain"],
        ):
            return unresolved(
                surface=surface,
                reason="registered-arguments-mismatch",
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
    # A Host answer must rest on evidence read after this request arrived.
    deadline = evidence_clock() + HOST_EVIDENCE_MAX_AGE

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
            evidence_deadline=deadline,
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
