#!/usr/bin/env python3
"""Focus provenance accents and trust-following keyboard RGB.

Pipeline:

focused host surface (compositor adapter, PID-bearing)
    -> reviewed surface provenance resolver
    -> trust identity
    -> rendered trust-model RGB map (the one identity -> colour table)
    -> focused-window accent + keyboard RGB

Authority stays where it already is. The resolver decides the focused
surface's identity; `hyperlabctl` publishes the host trust claim; the
rendered trust-model map, verified against the canonical colours by
theme_render, is the only identity -> colour table. This tool mirrors those
answers onto presentation and never originates one.

Accent: the colour is bound to the window it was resolved for, so an
identity can never follow focus onto another window. A surface without a
resolved identity carries no trust colour. Compositors that cannot bind a
colour to one window (Sway) get no accent rather than a global one. A
focused window that reaches a Machine, or that nobody registered, is
re-resolved while it keeps focus (2 s and 3 s), so an ended SSH session
takes its colour with it. A Host window (its processes read and reaching
no Machine) is re-resolved every 0.5 s, and so is, for ten seconds after it
last read Host, one whose session is still starting or connecting: an SSH
started in it takes its network colour within one second of connecting. It
carries no accent of its own.

Keyboard RGB modes, read from ~/.config/hyperlab/rgb-mode:

  off            the default: RGB is left exactly as the operator set it
  system-trust   follow the host trust claim (unclaimed GPU is HOST)
  focus-trust    follow the resolved identity of the focused surface

RGB is only driven while the trust-model theme is active, is written with
runtime scope only and keeps the operator's brightness. In focus-trust a
Host window sets the Host colour, as the empty desktop does, on evidence
less than one second old. Anything that is not a validated identity holds
the current colours, except in focus-trust a window nobody registered
(unverified, or managed-looking without a registration): it names no domain,
so the operator's saved colours return. The Host colour shown for a Host
window is never held: without a fresh proof the operator's colours return,
within a second of the last one, also while new reports from the focused
window keep voiding the answers about it. The empty desktop's grey goes the
same way, within a second of the first report of a window, unless an answer
about that window is presented before.
"""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType
from typing import Any


SCHEMA_VERSION = 1

IDENTITIES = (
    "host",
    "clean",
    "dev",
    "services",
    "dirty",
    "lab",
)

# The reviewed GPU handoff ladder. SERVICES and HOST are not rungs.
GPU_LADDER = {
    "clean": 3,
    "dev": 2,
    "dirty": 1,
    "lab": 0,
}

RGB_MODES = (
    "off",
    "system-trust",
    "focus-trust",
)

DEFAULT_RGB_MODE = "off"

RGB_THEME = "trust-model"

HEX6 = re.compile(r"[0-9a-f]{6}")

ADAPTER = "/usr/local/bin/privatestack-compositor-adapter"
HYPERLABCTL = "/usr/local/bin/hyperlabctl"
NITRO_CONTROL = "/usr/local/bin/hyperlab-nitro-control"

# The adapter's answer when the compositor cannot bind a colour to a window.
ACCENT_UNSUPPORTED_EXIT = 3

TICK_SECONDS = 2.0
# The focused window is re-resolved while it keeps focus, so an ended SSH
# session drops its colour within one period plus one resolution; the same
# periods as the shell's.
REFRESH_DETECTED_SECONDS = 2.0
REFRESH_UNVERIFIED_SECONDS = 3.0
# A Host window: well inside the resolver's HOST_EVIDENCE_MAX_AGE (1 s), as
# in the shell, so gained VM access is painted at the next resolution.
REFRESH_HOST_SECONDS = 0.5
# The resolver's RESCANNED_REFUSALS that cannot last: a process started or
# ended during the scan, which says nothing about the window. Asked again at
# the Host pace. An unreadable descendant (sudo) lasts and is not among them;
# other host processes that kept ending during the scan say as little.
SPOILED_SCANS = frozenset({
    "process-tree-changed", "socket-state-changed",
    "sockets-unreadable", "descriptors-unreadable", "host-processes-unsettled",
})
# What a session that is starting or connecting reads as. A window that was
# Host keeps the Host pace for CONNECTING_SECONDS after its last Host answer,
# so it takes the network within a second of the connection. That covers a
# connection answered by the third TCP retry (after 1, 3 and 7 s); a session
# that never proves its peer (a proxy) then falls back to the slow pace.
CONNECTING_REFUSALS = frozenset({"ssh-peer-unproven", "unattributable-session"})
CONNECTING_SECONDS = 10.0
# The resolver's HOST_EVIDENCE_MAX_AGE, counted here from the request: an
# answer for a Host window speaks for that window no longer than this.
HOST_EVIDENCE_MAX_AGE = 1.0
# The grey goes this much early, as the shell's clocks do: waking up and the
# broker's write take time of their own.
HOST_GREY_MARGIN_SECONDS = 0.05
RGB_RETRY_SECONDS = 0.3
RGB_UNAVAILABLE_BACKOFF_SECONDS = 60.0
COMMAND_TIMEOUT_SECONDS = 5.0
MAX_REPAINT_RECEIPTS = 32
REPAINT_BATCH = 1
REPAINT_RETRY_SECONDS = 60.0
STABLE_ID = re.compile(r"[0-9a-f]{1,16}")
WINDOW_ID = re.compile(r"0x[0-9a-f]{1,16}")


class AccentError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AccentError(message)


# ------------------------------------------------------------------ inputs


def load_trust_map(path: Path) -> dict[str, str]:
    """Identity -> RRGGBB from the rendered trust-model RGB map."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AccentError(f"cannot read trust map: {path}") from exc

    require(isinstance(document, dict), "trust map is not a mapping")
    require(document.get("version") == 1, "unsupported trust map version")
    require(document.get("theme") == RGB_THEME, "trust map is not trust-model")
    require(
        document.get("provider") == "hyperlab-nitro-control"
        and document.get("capability") == "per_zone"
        and document.get("zones") == 4
        and document.get("zone_policy") == "uniform-trust-color",
        "trust map left the reviewed RGB contract",
    )

    identities = document.get("identities")

    require(
        isinstance(identities, dict) and set(identities) == set(IDENTITIES),
        "trust map identity set changed",
    )

    colours: dict[str, str] = {}

    for identity in IDENTITIES:
        entry = identities[identity]
        zones = entry.get("zones") if isinstance(entry, dict) else None

        require(
            isinstance(zones, list)
            and len(zones) == 4
            and all(isinstance(z, str) and HEX6.fullmatch(z) for z in zones)
            and len(set(zones)) == 1,
            f"trust map zones invalid for {identity}",
        )

        colours[identity] = zones[0]

    return colours


def read_choice(path: Path, allowed: tuple[str, ...], default: str) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return default

    return value if value in allowed else default


def read_theme(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def system_identity(payload: Any) -> str | None:
    """The host trust claim, validated exactly as the shell validates it."""
    if (
        not isinstance(payload, dict)
        or payload.get("known") is not True
        or not isinstance(payload.get("claimed"), bool)
        or payload.get("class") == "error"
    ):
        return None

    if not payload["claimed"]:
        if payload.get("identity") is not None or payload.get("level") is not None:
            return None

        # No domain holds the GPU: the control plane is what is in charge.
        return "host"

    identity = payload.get("identity")

    if identity not in GPU_LADDER or payload.get("level") != GPU_LADDER[identity]:
        return None

    return identity


def focus_identity(provenance: Any) -> tuple[str | None, str]:
    """The focused surface's identity, and the resolution state behind it."""
    if not isinstance(provenance, dict):
        return None, "unavailable"

    # A Host window's answer is a process snapshot: Host for the bar and the
    # keyboard while it is fresh, never an accent bound to the window.
    if provenance.get("resolved") is not True or host_window_answer(provenance):
        return None, "unresolved"

    trust = provenance.get("trust")

    if trust not in IDENTITIES or provenance.get("guest_metadata_authoritative") is not False:
        return None, "unavailable"

    return trust, "resolved"


# Resolver answers for a window nobody registered, by surface class: the
# focused PID (or a missing PID) has no registration, so the answer names no
# domain. A registered process that fails verification is not among them.
UNREGISTERED_REASONS = {
    "unverified-window": ("unregistered-window", "window-without-pid"),
    "managed-unresolved": ("managed-surface-not-registered", "managed-surface-without-pid"),
}


def unregistered_window(provenance: Any) -> str | None:
    """The class of a consistent resolver answer for a window nobody registered."""
    if not (
        isinstance(provenance, dict)
        and provenance.get("resolved") is False
        and provenance.get("trust") is None
        and provenance.get("guest_metadata_authoritative") is False
    ):
        return None

    surface_class = provenance.get("surface_class")

    if provenance.get("reason") not in UNREGISTERED_REASONS.get(surface_class, ()):
        return None

    return surface_class


def host_window_answer(provenance: Any) -> bool:
    return (
        isinstance(provenance, dict)
        and provenance.get("surface_class") == "host-native"
        and provenance.get("resolved") is True
        and provenance.get("reason") == "host-process-no-vm-access"
    )


def proven_host_window(surface: Any, provenance: Any, evidence_age: float) -> bool:
    """A consistent Host answer for an actual window, on fresh evidence."""
    return (
        host_window_answer(provenance)
        and provenance.get("trust") == "host"
        and provenance.get("guest_metadata_authoritative") is False
        and isinstance(surface, dict)
        and surface.get("pid") is not None
        and evidence_age < HOST_EVIDENCE_MAX_AGE
    )


def refresh_period(
    surface: Any, provenance: Any, since_host: float | None = None,
) -> float | None:
    """How often an unchanged focused surface is re-resolved; None for never.

    `since_host`: seconds since this surface last read Host, None for never.

    A window that reaches a Machine, a host window and a window the resolver
    could not see through can change answer while they keep focus: a session
    ends or starts in them. The empty desktop, a registered managed surface
    and a failed resolution are never polled.
    """
    if (
        not isinstance(surface, dict)
        or surface.get("pid") is None
        or not isinstance(provenance, dict)
    ):
        return None

    surface_class = provenance.get("surface_class")

    if surface_class == "detected-guest" and provenance.get("resolved") is True:
        return REFRESH_DETECTED_SECONDS

    if host_window_answer(provenance):
        return REFRESH_HOST_SECONDS

    if (surface_class, provenance.get("reason")) in (
        ("unverified-window", "unregistered-window"),
        ("managed-unresolved", "managed-surface-not-registered"),
    ):
        refusal = provenance.get("transport_refusal")
        if refusal in SPOILED_SCANS or (
                refusal in CONNECTING_REFUSALS
                and since_host is not None and since_host < CONNECTING_SECONDS):
            return REFRESH_HOST_SECONDS
        return REFRESH_UNVERIFIED_SECONDS

    return None


# -------------------------------------------------------------------- plan


def plan(
    *,
    surface: dict[str, Any] | None,
    provenance: Any,
    system_trust: Any,
    rgb_mode: str,
    theme: str,
    colours: dict[str, str],
    host_evidence_age: float = 0.0,
) -> dict[str, Any]:
    window_id = ""

    if isinstance(surface, dict) and isinstance(surface.get("window_id"), str):
        window_id = surface["window_id"]

    focused, focus_state = focus_identity(provenance)

    accent: dict[str, Any] = {
        "window_id": window_id,
        "identity": focused,
        "state": focus_state,
        "color": None if focused is None or theme != RGB_THEME else "#" + colours[focused],
    }

    rgb: dict[str, Any] = {
        "mode": rgb_mode,
        "action": "hold",
        "identity": None,
        "zones": None,
        "reason": "",
    }

    if rgb_mode not in RGB_MODES or rgb_mode == "off":
        rgb["reason"] = "rgb-mode-off"
    elif theme != RGB_THEME:
        rgb["reason"] = "theme-not-trust-model"
    else:
        identity = (
            focused
            if rgb_mode == "focus-trust"
            else system_identity(system_trust)
        )

        unregistered = unregistered_window(provenance) if rgb_mode == "focus-trust" else None

        host_window = rgb_mode == "focus-trust" and host_window_answer(provenance)

        if host_window and proven_host_window(surface, provenance, host_evidence_age):
            # The host read the window through and it reaches no Machine:
            # Host grey, exactly as for the empty desktop.
            rgb.update({
                "action": "set",
                "identity": "host",
                "zones": [colours["host"]] * 4,
                "reason": "focus-host-window",
            })
        elif host_window or unregistered is not None:
            # A window the host cannot place, or a Host answer too old or
            # inconsistent to stand for one, names no domain and is never
            # painted Host: the keyboard gets the operator's own colours
            # back, not the last trust colour.
            if host_window:
                reason = "focus-host-window-unproven"
            elif unregistered == "managed-unresolved":
                reason = "focus-managed-surface-unregistered"
            else:
                reason = "focus-unverified-window"
            rgb.update({"action": "restore", "reason": reason})
        elif identity is None:
            rgb["reason"] = (
                "focus-provenance-" + focus_state
                if rgb_mode == "focus-trust"
                else "system-trust-unavailable"
            )
        else:
            rgb.update({
                "action": "set",
                "identity": identity,
                "zones": [colours[identity]] * 4,
                "reason": rgb_mode,
            })

    return {
        "schema": SCHEMA_VERSION,
        "accent": accent,
        "rgb": rgb,
        "guest_metadata_authoritative": False,
    }


# ----------------------------------------------------------------- runtime


def load_resolver(repo: Path) -> ModuleType:
    path = repo / "tools/surface_provenance.py"
    spec = importlib.util.spec_from_file_location("hyperlab_surface_provenance", path)

    require(spec is not None and spec.loader is not None, f"cannot load {path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def resolve_focus(
    resolver: ModuleType,
    repo: Path,
    surface: dict[str, Any],
    registry: Path,
    evidence_deadline: float | None = None,
) -> Any:
    """The resolver's answer; a Host proof must finish by `evidence_deadline`."""
    bound = {} if evidence_deadline is None else {"evidence_deadline": evidence_deadline}
    try:
        return resolver.resolve(
            repo=repo,
            surface={
                "pid": surface.get("pid"),
                "app_id": surface.get("app_id"),
                "window_id": surface.get("window_id"),
                # An X11 client declares its own PID: unless the compositor
                # said the surface is a Wayland one, the PID proves nothing.
                "xwayland": surface.get("xwayland") is not False,
            },
            registry=resolver.optional_registry(registry),
            proc_root=Path("/proc"),
            **bound,
        )
    except (OSError, TypeError, ValueError):
        return None


def run_command(argv: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def nitro(argv: list[str]) -> dict[str, Any] | None:
    result = run_command([NITRO_CONTROL, *argv])

    if result is None:
        return None

    try:
        answer = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None

    return answer if isinstance(answer, dict) else None


def emit(event: str, payload: dict[str, Any]) -> None:
    print(
        json.dumps({"event": event, **payload}, separators=(",", ":"), sort_keys=True),
        flush=True,
    )


def private_directory(directory: Path, *, runtime: bool = False) -> None:
    if runtime:
        # Never manufacture XDG_RUNTIME_DIR: the session manager owns it.
        info = directory.parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid(),
                "unsafe or missing runtime root")
        directory.mkdir(mode=0o700, exist_ok=True)
    else:
        require(directory.is_absolute() and directory.resolve() == directory,
                "symlinked state directory")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = directory.parent.lstat()
        require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.getuid()
                and parent.st_mode & 0o022 == 0, "unsafe shared state parent")
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700, "unsafe presentation directory")


class PrivateRecord:
    def __init__(self, directory: Path, name: str, *, runtime: bool = False) -> None:
        self.path = directory / name
        self.quarantine = directory / (name + ".invalid")
        self.usable = True
        try:
            private_directory(directory, runtime=runtime)
        except (OSError, AccentError):
            self.usable = False

    def read(self) -> Any:
        require(self.usable, "unsafe state directory")
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd) as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size < 1048576,
                    "unsafe presentation state")
            return json.load(source)

    def reject(self) -> None:
        if not self.usable:
            return
        try:
            # rename replaces a directory entry, never follows a hostile symlink.
            os.replace(self.path, self.quarantine)
        except FileNotFoundError:
            pass
        except OSError:
            self.usable = False

    def save(self, data: Any) -> None:
        require(self.usable, "unsafe state directory")
        if data is None:
            self.path.unlink(missing_ok=True)
            return
        fd, temporary = tempfile.mkstemp(prefix=".focus-accent-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as target:
                json.dump(data, target)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self.path)
            directory_fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            Path(temporary).unlink(missing_ok=True)


def compositor_session() -> tuple[str, str]:
    backend = os.environ.get("HYPERLAB_COMPOSITOR_BACKEND")
    if not backend:
        backend = "hyprland" if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else "sway"
    instance = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE" if backend == "hyprland"
                              else "SWAYSOCK", "")
    return backend, instance


class RGBState:
    def __init__(self, directory: Path) -> None:
        self.record = PrivateRecord(directory / "focus-accent", "focus-accent-rgb.json")
        self.baseline: list[str] | None = None
        self.degraded = False
        self.boot_id = ""
        try:
            self.boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            require(re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",
                                 self.boot_id) is not None, "invalid boot id")
            require(not os.path.lexists(self.record.quarantine), "RGB recovery required")
            data = self.record.read()
            legacy = directory / "focus-accent-rgb.json"
            migrating = data is None and os.path.lexists(legacy)
            require(not os.path.lexists(directory / "focus-accent-rgb.json.invalid"),
                    "legacy RGB recovery required")
            if migrating:
                # The shared parent may be 0755, but must be user-owned and not
                # writable by others. Read the old private file without following links.
                info = directory.lstat()
                require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                        and info.st_mode & 0o022 == 0, "unsafe legacy state parent")
                fd = os.open(legacy, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd) as source:
                    info = os.fstat(source.fileno())
                    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size < 4096,
                            "unsafe legacy RGB state")
                    data = json.load(source)
            if data is not None:
                require(isinstance(data, dict) and set(data) ==
                        {"schema", "boot_id", "zones", "owned"} and data["schema"] == 1
                        and type(data["schema"]) is int and data["owned"] is True
                        and isinstance(data["boot_id"], str)
                        and re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",
                                         data["boot_id"]) is not None
                        and isinstance(data["zones"], list) and len(data["zones"]) == 4
                        and all(isinstance(z, str) and HEX6.fullmatch(z) for z in data["zones"]),
                        "invalid RGB state")
                if data["boot_id"] == self.boot_id:
                    self.baseline = data["zones"]
                else:
                    self.record.save(None)  # Reboot is not a request to restore old hardware state.
                if migrating:
                    self.save()
                    legacy.unlink()  # Only after the private replacement is durable.
        except (OSError, ValueError):
            self.record.reject()
            legacy = directory / "focus-accent-rgb.json"
            if self.record.usable and os.path.lexists(legacy):
                try:
                    os.replace(legacy, self.record.quarantine)
                except OSError:
                    pass  # Legacy entry remains and prevents recapture on restart.
            self.degraded = True
            emit("rgb-degraded", {"reason": "unsafe-state-operator-recovery-required"})

    def save(self) -> None:
        if self.degraded:
            return
        self.record.save(None if self.baseline is None else {
            "schema": 1, "boot_id": self.boot_id, "zones": self.baseline, "owned": True})


class PresentationState:
    """Instance-scoped cleanup receipts only; RGB lives separately across logout."""

    def __init__(self, directory: Path, rgb_directory: Path,
                 session: tuple[str, str]) -> None:
        self.record = PrivateRecord(directory, "focus-accent-state.json", runtime=True)
        self.path = self.record.path
        self.backend, self.instance = session
        self.window: str | None = None
        self.neutralized: dict[str, str] = {}
        self.lock: int | None = None
        self.rgb = RGBState(rgb_directory)
        self.enabled = self.record.usable and self.backend in ("hyprland", "sway") and bool(self.instance)
        if not self.enabled:
            self.rgb.degraded = True
            emit("accent-degraded", {"reason": "unsafe-runtime-or-missing-instance"})
            return
        try:
            self.lock = os.open(directory / "focus-accent.lock",
                                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            info = os.fstat(self.lock)
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o600, "unsafe presentation lock")
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, AccentError):
            self.close()
            self.enabled = False
            self.rgb.degraded = True
            emit("presentation-degraded", {"reason": "unsafe-or-busy-lock"})
            return
        try:
            data = self.record.read()
            if data is not None:
                require(isinstance(data, dict) and set(data) ==
                        {"schema", "backend", "instance", "window", "neutralized"}
                        and type(data["schema"]) is int and data["schema"] == 3
                        and data["backend"] in ("hyprland", "sway")
                        and isinstance(data["instance"], str) and bool(data["instance"])
                        and (data["window"] is None or (isinstance(data["window"], str)
                             and WINDOW_ID.fullmatch(data["window"])))
                        and isinstance(data["neutralized"], dict)
                        and len(data["neutralized"]) <= MAX_REPAINT_RECEIPTS
                        and all(isinstance(w, str) and WINDOW_ID.fullmatch(w)
                                and isinstance(stable, str) and STABLE_ID.fullmatch(stable)
                                for w, stable in data["neutralized"].items())
                        and (data["window"] is None or data["window"] in data["neutralized"]),
                        "invalid border state")
                if (data["backend"], data["instance"]) == session:
                    self.window = data["window"]
                    self.neutralized = dict(data["neutralized"])
                else:
                    self.record.save(None)  # No IPC against another compositor's addresses.
        except (OSError, ValueError):
            self.record.reject()
            self.enabled = self.record.usable
            emit("accent-state-dropped", {"reason": "unsafe-cleanup-record"})

    @property
    def baseline(self) -> list[str] | None:
        return self.rgb.baseline

    @baseline.setter
    def baseline(self, zones: list[str] | None) -> None:
        self.rgb.baseline = zones

    def save(self) -> None:
        if self.enabled:
            self.record.save(None if self.window is None and not self.neutralized else {
                "schema": 3, "backend": self.backend, "instance": self.instance,
                "window": self.window, "neutralized": self.neutralized})
        self.rgb.save()

    def close(self) -> None:
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None


class Actuator:
    def __init__(self, repo: Path, config_dir: Path, registry: Path,
                 state_dir: Path | None = None) -> None:
        self.repo = repo
        self.resolver = load_resolver(repo)
        self.resolver_identity = self.resolver_file_identity()
        self.colours = load_trust_map(
            repo / "themes/trust-model/rendered/hyperlab-rgb-map.json"
        )
        self.mode_path = config_dir / "rgb-mode"
        self.theme_path = config_dir / "theme"
        self.registry = registry

        self.focus_generation = 0
        self.decision_revision = 0
        self.focus_pending = False
        self.refresh_inputs = self.read_settings
        self.surface: dict[str, Any] | None = None
        self.provenance: Any = None
        self.resolved_at = 0.0
        # How long the last resolution took, its answer used or not.
        self.resolve_seconds = 0.0
        # When the presented answer was asked for: the age of its evidence.
        self.asked_at = 0.0
        # When this surface was last asked about and read Host.
        self.host_at: float | None = None
        self.system_trust: Any = None
        self.rgb_mode = DEFAULT_RGB_MODE
        self.theme = ""

        self.accent_supported = True
        rgb_directory = state_dir or Path(os.environ.get("XDG_STATE_HOME") or
                                          Path.home() / ".local/state") / "hyperlab"
        self.state = PresentationState(registry.parent, rgb_directory, compositor_session())
        self.accent_supported = self.state.enabled and self.state.backend == "hyprland"
        self.palette_root = Path(os.environ.get("HYPERLAB_PALETTE_ROOT", "/usr/share/hyperlab/palettes"))
        self.palette_key: Any = None
        self.palette_colour: str | None = None
        self.repaint_key: Any = None
        self.repaint_pending: list[str] = []
        self.repaint_retry_at = 0.0
        self.cleanup_theme: str | None = None
        self.accent_colour: str | None = None
        self.checked_focus_generation = -1
        # Recover a crashed writer before any fresh presentation.
        self.clear_accent()

        self.rgb_applied: list[str] | None = None
        self.rgb_retry_at = 0.0
        self.rgb_unavailable_until = 0.0
        # The keyboard may show Host grey on the strength of a Host window:
        # when the newest answer behind it was asked for. None when it does not.
        self.host_grey: float | None = None
        # The keyboard may show Host grey, whatever it stands for. After a
        # restart the journalled ownership does not say which colour was left.
        self.grey_shown = self.state.baseline is not None
        # When a window was first reported over a grey that stood for something
        # else (the empty desktop). None once an answer decided about it.
        self.grey_covered: float | None = None

    def read_settings(self) -> bool:
        mode = read_choice(self.mode_path, RGB_MODES, DEFAULT_RGB_MODE)
        theme = read_theme(self.theme_path)
        changed = (mode, theme) != (self.rgb_mode, self.theme)
        self.rgb_mode, self.theme = mode, theme

        if changed:
            # A new mode or theme is a new decision, not a repeat.
            self.rgb_applied = None
            self.grey_covered = None
            self.invalidate_intent()

        return changed

    def invalidate_intent(self) -> None:
        self.decision_revision += 1
        self.rgb_retry_at = 0.0

    def correlation(self) -> tuple[int, str, int]:
        window = self.surface.get("window_id", "") if self.surface else ""
        return self.focus_generation, window, self.decision_revision

    def current(self, token: tuple[int, str, int] | None) -> bool:
        # Drain inputs again after blocking resolver/IPC/status work, before writes.
        self.refresh_inputs()
        # None: a decision that holds whatever has focus (expire_host_grey()).
        return token is None or token == self.correlation()

    def resolver_file_identity(self) -> tuple[int, int] | None:
        try:
            info = (self.repo / "tools/surface_provenance.py").stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size)

    def ensure_current_resolver(self) -> None:
        """Follow the checkout: a pulled resolver is used from the next focus on.

        The service runs for a whole session while the resolver lives in the
        checkout, so without this a fix to provenance would wait for a new
        login. A resolver that fails to load keeps the previous one.
        """
        identity = self.resolver_file_identity()
        if identity is None or identity == self.resolver_identity:
            return
        try:
            self.resolver = load_resolver(self.repo)
        except Exception:  # noqa: BLE001 - keep the last good resolver
            return
        self.resolver_identity = identity

    def on_focus(self, raw: str) -> None:
        self.focus_generation += 1
        self.invalidate_intent()
        self.provenance = None
        try:
            surface = json.loads(raw)
        except json.JSONDecodeError:
            surface = None
        surface = surface if isinstance(surface, dict) else None
        # A new title reports the same window again, which a shell does as it
        # starts a command: only another surface forgets it was Host.
        if surface is None or self.surface is None or any(
                surface.get(key) != self.surface.get(key)
                for key in ("pid", "app_id", "window_id")):
            self.host_at = None
        self.surface = surface
        self.focus_pending = self.surface is not None
        # The grey of the empty desktop says nothing about a window that takes
        # its place: it ages from the first report of one, and later reports,
        # which that window can cause, do not make it any younger.
        if (self.grey_shown and self.host_grey is None and self.grey_covered is None
                and self.rgb_mode == "focus-trust" and surface is not None
                and (surface.get("pid") is not None or surface.get("window_id"))):
            self.grey_covered = time.monotonic()
        window = self.surface.get("window_id") if self.surface else None
        if window != self.state.window:
            self.clear_accent()
        # Resolution is deferred until every queued focus line has been drained.

    def on_trust(self, raw: str) -> None:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = None
        if value != self.system_trust:
            self.system_trust = value
            self.invalidate_intent()

    def host_grey_left(self) -> float | None:
        """Seconds a grey that may be on a window may still stay; None for no bound.

        It counts from the request behind a Host window's grey, and from the
        first report of a window over any other grey. A reported window is
        resolved before anything is written, and one more report voids that
        answer: the grey goes before a resolution as long as the last one would
        outlive its second.
        """
        since = self.host_grey if self.host_grey is not None else self.grey_covered
        if since is None:
            return None
        expiry = since + HOST_EVIDENCE_MAX_AGE - HOST_GREY_MARGIN_SECONDS
        left = expiry - time.monotonic()
        return left - self.resolve_seconds if self.focus_pending else left

    def expire_host_grey(self) -> None:
        """Take a grey away from a window that no fresh proof gives it to.

        Every other decision is dropped when a newer report arrives while it is
        carried out, and the focused window causes reports: each new title is
        one, which a guest can set over SSH. So this one is bound to no report.
        The operator's own colours claim nothing, whatever has focus.
        """
        left = self.host_grey_left()
        if left is not None and left <= 0.0:
            self.apply_rgb({"mode": self.rgb_mode, "action": "restore", "identity": None,
                            "zones": None, "reason": "focus-host-window-expired"}, None)

    def apply(self) -> None:
        self.refresh_inputs()
        self.expire_host_grey()
        token = self.correlation()
        refresh_due = self.refresh_wait() == 0.0
        if self.focus_pending:
            surface = dict(self.surface)
            self.ensure_current_resolver()
            asked_at = time.monotonic()
            answer = resolve_focus(self.resolver, self.repo, surface, self.registry)
            self.resolved_at = time.monotonic()
            self.resolve_seconds = self.resolved_at - asked_at
            if not self.current(token):
                return
            self.asked_at = asked_at
            if host_window_answer(answer):
                self.host_at = asked_at
            self.provenance = answer
            self.focus_pending = False
        elif refresh_due:
            # Same window, same focus: only a changed answer is a new decision.
            surface = dict(self.surface or {})
            self.ensure_current_resolver()
            # A new Host proof must finish before the one it replaces expires.
            bound = ({"evidence_deadline": self.asked_at + HOST_EVIDENCE_MAX_AGE}
                     if host_window_answer(self.provenance) else {})
            asked_at = time.monotonic()
            answer = resolve_focus(self.resolver, self.repo, surface, self.registry, **bound)
            self.resolved_at = time.monotonic()
            self.resolve_seconds = self.resolved_at - asked_at
            if not self.current(token):
                return
            self.asked_at = asked_at
            if host_window_answer(answer):
                self.host_at = asked_at
            if answer != self.provenance:
                self.provenance = answer
                self.invalidate_intent()
                token = self.correlation()
        self.present(token)

    def present(self, token: tuple[int, str, int]) -> None:
        decided = plan(
            surface=self.surface,
            provenance=self.provenance,
            system_trust=self.system_trust,
            rgb_mode=self.rgb_mode,
            theme=self.theme,
            colours=self.colours,
            host_evidence_age=time.monotonic() - self.asked_at,
        )
        if not self.current(token):
            return
        self.apply_accent(decided["accent"], token)
        self.sync_neutralized(token)
        self.apply_rgb(decided["rgb"], token)

    def neutral_colour(self) -> str | None:
        # Presentation policy belongs here, never in the compositor translator.
        theme = read_theme(self.theme_path)
        if theme != "trust-model":
            theme = "trust-model"
        path = self.palette_root / theme / "hyperlab-palette-hyprland.lua"
        try:
            info = path.stat()
            stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        key = (theme, stamp)
        if key != self.palette_key:
            self.palette_key, self.palette_colour = key, None
            try:
                match = re.search(r'active_border = "rgba\(([0-9a-f]{8})\)"',
                                  path.read_text(encoding="utf-8"))
                if match:
                    self.palette_colour = "#" + match.group(1)
            except (OSError, UnicodeError):
                pass
            if self.palette_colour is None:
                emit("accent-palette-unavailable", {"reason": "no-reviewed-neutral-border"})
        return self.palette_colour

    def live_windows(self) -> dict[str, str] | None:
        result = run_command([ADAPTER, "window-identities-json"])
        if result is not None and result.returncode == ACCENT_UNSUPPORTED_EXIT:
            self.accent_supported = False
            self.state.window, self.state.neutralized = None, {}
            self.state.save()
            return {}
        try:
            require(result is not None and result.returncode == 0, "live windows unavailable")
            data = json.loads(result.stdout)
            require(isinstance(data, dict) and isinstance(data.get("windows"), list),
                    "invalid live windows")
            live = {}
            for row in data["windows"]:
                require(isinstance(row, dict) and isinstance(row.get("window_id"), str)
                        and WINDOW_ID.fullmatch(row["window_id"])
                        and isinstance(row.get("stable_id"), str)
                        and STABLE_ID.fullmatch(row["stable_id"])
                        and row["window_id"] not in live, "invalid window identity")
                live[row["window_id"]] = row["stable_id"]
            return live
        except (ValueError, TypeError):
            return None

    def prune_receipts(self, live: dict[str, str]) -> None:
        retained = {window: stable for window, stable in self.state.neutralized.items()
                    if live.get(window) == stable}
        if retained != self.state.neutralized:
            self.state.neutralized = retained
            if self.state.window not in retained:
                self.state.window = None
                self.accent_colour = None
            self.state.save()

    def clear_accent(self) -> bool:
        if self.state.window is None:
            return True
        colour = self.neutral_colour()
        if colour is None:
            return False  # No IPC retries until palette data/selection actually changes.
        live = self.live_windows()
        if live is None:
            return False
        self.prune_receipts(live)
        window = self.state.window
        if window is None:
            return True
        result = run_command([ADAPTER, "focus-accent-clear", window, colour,
                              self.state.neutralized[window]])
        if result is not None and result.returncode == ACCENT_UNSUPPORTED_EXIT:
            self.accent_supported = False
            self.state.neutralized = {}
        elif result is None or result.returncode != 0:
            emit("accent-cleanup-pending", {})
            return False
        self.state.window = None
        self.accent_colour = None
        self.state.save()
        return True

    def sync_neutralized(self, token: tuple[int, str, int]) -> None:
        if not self.state.enabled or not self.state.neutralized:
            return
        colour = self.neutral_colour()
        if colour is None:
            return
        if self.repaint_key != self.palette_key:
            self.repaint_key = self.palette_key
            self.repaint_pending = list(self.state.neutralized)
            self.repaint_retry_at = 0.0
        if not self.repaint_pending or time.monotonic() < self.repaint_retry_at:
            return
        if not self.current(token):
            return
        live = self.live_windows()
        if live is None:
            self.repaint_retry_at = time.monotonic() + REPAINT_RETRY_SECONDS
            return
        self.prune_receipts(live)
        if not self.current(token):
            return
        for _ in range(REPAINT_BATCH):
            if not self.repaint_pending or not self.current(token):
                return
            window = self.repaint_pending.pop(0)
            if window == self.state.window or window not in self.state.neutralized:
                continue
            result = run_command([ADAPTER, "focus-accent-clear", window, colour,
                                  self.state.neutralized[window]])
            if not self.current(token):
                self.repaint_pending.insert(0, window)
                return
            if result is not None and result.returncode == ACCENT_UNSUPPORTED_EXIT:
                self.accent_supported = False
                self.state.window, self.state.neutralized = None, {}
                self.repaint_pending = []
                self.state.save()
                return
            if result is None or result.returncode != 0:
                self.repaint_pending.insert(0, window)
                self.repaint_retry_at = time.monotonic() + REPAINT_RETRY_SECONDS
                return
        if not self.repaint_pending:
            self.cleanup_theme = self.theme

    def shutdown(self) -> None:
        try:
            self.clear_accent()
        finally:
            # RGB ownership survives service restarts; only off/theme exit restores it.
            self.state.close()

    def apply_accent(self, accent: dict[str, Any], token: tuple[int, str, int]) -> None:
        if not self.current(token) or accent["window_id"] != token[1]:
            return
        window_id, colour = accent["window_id"], accent["color"]
        valid = (self.theme == RGB_THEME and isinstance(window_id, str) and WINDOW_ID.fullmatch(window_id)
                 and accent["state"] == "resolved" and accent["identity"] in IDENTITIES
                 and colour == "#" + self.colours[accent["identity"]])
        if not valid:
            self.clear_accent()
            return
        if self.state.window != window_id and not self.clear_accent():
            return  # Never own a second window while cleanup is outstanding.
        if not self.accent_supported or self.neutral_colour() is None:
            return
        if (self.state.window == window_id and self.accent_colour == colour
                and self.checked_focus_generation == self.focus_generation):
            return
        live = self.live_windows()
        if live is None:
            return
        self.prune_receipts(live)
        stable = live.get(window_id)
        if stable is None or not self.current(token):
            return
        self.checked_focus_generation = self.focus_generation
        if self.state.window == window_id and self.accent_colour == colour:
            return
        if window_id not in self.state.neutralized and len(self.state.neutralized) >= MAX_REPAINT_RECEIPTS:
            emit("accent-capacity", {"reason": "live-cleanup-receipts-full"})
            return  # Do not evict live ownership or create an untracked override.
        self.state.neutralized[window_id] = stable
        # Write-ahead cleanup intent also covers a crash between IPC and save.
        self.state.window = window_id
        self.state.save()
        if not self.current(token):
            return
        result = run_command([ADAPTER, "focus-accent-set", window_id, colour, stable])
        if result is not None and result.returncode == ACCENT_UNSUPPORTED_EXIT:
            self.accent_supported = False
            self.state.window = None
            self.state.neutralized.pop(window_id, None)
            self.state.save()
            emit("accent-unsupported", {})
        elif result is None or result.returncode != 0:
            self.accent_colour = None
            emit("accent-failed", {"window_id": window_id})
        else:
            self.accent_colour = colour
            self.state.save()
            emit("accent", {k: accent[k] for k in ("identity", "state")})

    def apply_rgb(self, rgb: dict[str, Any], token: tuple[int, str, int] | None) -> None:
        if not self.current(token):
            return
        if self.state.rgb.degraded:
            self.rgb_retry_at = 0.0
            return
        if rgb["reason"] == "focus-host-window":
            # Before any write: the empty desktop may have left the same grey,
            # and a write reported failed may have landed.
            self.host_grey, self.grey_covered = self.asked_at, None
        elif rgb["action"] == "hold" and self.provenance is not None:
            # An answer that decides nothing holds the desktop's grey, like
            # any other colour. No answer at all does not end its clock.
            self.grey_covered = None
        restoring = (rgb["reason"] in ("rgb-mode-off", "theme-not-trust-model")
                     or rgb["action"] == "restore"
                     # A Host window's grey stands for a proof: never held.
                     or (rgb["action"] == "hold" and self.host_grey is not None))
        zones = self.state.baseline if restoring else rgb["zones"]
        if zones is None or (not restoring and
                             (rgb["action"] != "set" or zones == self.rgb_applied)):
            self.rgb_retry_at = 0.0
            if rgb["reason"] != "focus-host-window":
                # The same grey now stands for the empty desktop or the host's
                # own claim, or nothing of this service is on the keyboard.
                self.host_grey = None
                if rgb["action"] != "hold":
                    self.grey_covered = None
            return

        now = time.monotonic()

        if now < self.rgb_unavailable_until or now < self.rgb_retry_at:
            return

        status = nitro(["status"])
        if not isinstance(status, dict) or not isinstance(status.get("status"), dict):
            status = None
        runtime = (
            status.get("status", {}).get("runtime", {})
            if status is not None and status.get("ok") is True
            else {}
        )
        capabilities = (
            status.get("status", {}).get("capabilities", {})
            if status is not None and status.get("ok") is True
            else {}
        )
        current = runtime.get("per_zone") if isinstance(runtime, dict) else None

        # Keep the operator's brightness: the last field of the live value.
        parts = current.split(",") if isinstance(current, str) else []

        if (
            not isinstance(capabilities, dict)
            or capabilities.get("per_zone") is not True
            or len(parts) != 5
            or not all(HEX6.fullmatch(z) for z in parts[:4])
            or not parts[4].isdigit()
            or not 0 <= int(parts[4]) <= 100
        ):
            self.rgb_unavailable_until = now + self.rgb_backoff()
            emit("rgb-unavailable", {})
            return

        if not self.current(token):
            return
        if not restoring and self.state.baseline is None:
            # Save before the first write so a crash cannot recapture trust colours.
            self.state.baseline = parts[:4]
            self.state.save()
        if not self.current(token):
            return
        if (rgb["reason"] == "focus-host-window"
                and time.monotonic() - self.asked_at >= HOST_EVIDENCE_MAX_AGE):
            return  # The proof expired meanwhile; the next pass asks again.
        if zones == [self.colours["host"]] * 4:
            # Before the write: one reported failed may have landed, and the
            # check after it already takes in the next report.
            self.grey_shown = True
        answer = nitro(["rgb", parts[4], *zones, "--scope", "runtime"])
        if not self.current(token):
            # Ownership stays journalled, but obsolete results cannot schedule retries.
            self.rgb_applied = None
            return

        if answer is not None and answer.get("ok") is True:
            self.rgb_retry_at = 0.0
            self.rgb_applied = None if restoring else list(zones)
            self.grey_covered = None
            self.grey_shown = not restoring and rgb["identity"] == "host"
            if rgb["reason"] != "focus-host-window":
                self.host_grey = None
            if restoring:
                self.state.baseline = None
                self.state.save()
            emit("rgb", {"identity": rgb["identity"], "mode": rgb["mode"]})
            return

        if answer is not None and "rate limit" in str(answer.get("error", "")):
            self.rgb_retry_at = now + RGB_RETRY_SECONDS
            return

        self.rgb_unavailable_until = now + self.rgb_backoff()
        emit("rgb-failed", {"identity": rgb["identity"]})

    def rgb_backoff(self) -> float:
        """Host grey must not wait a minute on a window that is not proven Host."""
        bounded = self.host_grey is not None or self.grey_covered is not None
        return TICK_SECONDS if bounded else RGB_UNAVAILABLE_BACKOFF_SECONDS

    def refresh_wait(self) -> float | None:
        """Seconds until the focused surface is due again; None for never."""
        if self.focus_pending:
            return None
        now = time.monotonic()
        period = refresh_period(self.surface, self.provenance,
                                None if self.host_at is None else now - self.host_at)
        if period is None:
            return None
        # A Host proof ages from its request, so its refresh is due from there.
        since = self.asked_at if host_window_answer(self.provenance) else self.resolved_at
        return max(0.0, since + period - now)

    def pending(self) -> bool:
        return (self.focus_pending or self.rgb_retry_at > 0.0
                or bool(self.repaint_pending and self.palette_colour is not None
                        and time.monotonic() >= self.repaint_retry_at))

    def wait_seconds(self) -> float:
        """How long the loop may sleep when nothing is reported."""
        timeout = RGB_RETRY_SECONDS if self.pending() else TICK_SECONDS
        refresh = self.refresh_wait()
        if refresh is not None:
            timeout = min(timeout, refresh)
        left = self.host_grey_left()
        if left is not None:
            # No sooner than the broker may be asked again.
            blocked = max(self.rgb_unavailable_until, self.rgb_retry_at) - time.monotonic()
            timeout = min(timeout, max(left, blocked, 0.0))
        return timeout


class SourceEnded(AccentError):
    pass


class InputPump:
    """Unbuffered nonblocking framing: selector readiness cannot hide read-ahead lines."""

    def __init__(self, streams: list[tuple[Any, Any]], actuator: Actuator) -> None:
        self.streams = streams  # Focus first, then system trust.
        self.buffers = {stream.fileno(): b"" for stream, _ in streams}
        self.actuator = actuator
        for stream, _ in streams:
            os.set_blocking(stream.fileno(), False)

    def drain(self) -> None:
        for stream, callback in self.streams:
            fd = stream.fileno()
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    break
                if not chunk:
                    raise SourceEnded("presentation source ended")
                self.buffers[fd] += chunk
                require(len(self.buffers[fd]) <= 1024 * 1024, "presentation source too large")
                while b"\n" in self.buffers[fd]:
                    line, self.buffers[fd] = self.buffers[fd].split(b"\n", 1)
                    callback(line.decode("utf-8", errors="replace"))
        self.actuator.read_settings()


def spawn(argv: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )


def run(repo: Path) -> int:
    config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hyperlab"
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

    actuator = Actuator(repo, config_dir, runtime_dir / "hyperlab/surface-provenance.json")
    processes: list[subprocess.Popen[bytes]] = []
    selector = selectors.DefaultSelector()

    def stop(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        actuator.read_settings()
        actuator.apply()  # Recover RGB ownership even before the first focus event.
        streams = []
        for argv, callback in (
            ([ADAPTER, "focused-window-watch"], actuator.on_focus),
            ([HYPERLABCTL, "watch", "--field", "trust"], actuator.on_trust),
        ):
            process = spawn(argv)
            processes.append(process)
            assert process.stdout is not None
            selector.register(process.stdout, selectors.EVENT_READ)
            streams.append((process.stdout, callback))
        actuator.refresh_inputs = InputPump(streams, actuator).drain
        while True:
            selector.select(actuator.wait_seconds())
            # apply drains all queued focus lines before resolving or retrying.
            actuator.apply()
    except SourceEnded:
        emit("source-ended", {})
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            actuator.shutdown()
        finally:
            selector.close()
            for process in processes:
                if process.poll() is None:
                    process.terminate()
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate")
    sub.add_parser("run")

    one = sub.add_parser("plan")
    one.add_argument("--surface-json", required=True)
    one.add_argument("--provenance-json", required=True)
    one.add_argument("--trust-json", required=True)
    one.add_argument("--rgb-mode", required=True)
    one.add_argument("--theme", required=True)

    args = parser.parse_args()

    try:
        colours = load_trust_map(
            args.repo / "themes/trust-model/rendered/hyperlab-rgb-map.json"
        )

        if args.command == "validate":
            print("FOCUS_ACCENT_SCHEMA=1")
            print("ACCENT_SOURCE=HOST_OWNED_PROVENANCE")
            print("COLOUR_SOURCE=RENDERED_TRUST_MODEL_MAP")
            print("RGB_MODES=" + ",".join(RGB_MODES))
            print("RGB_DEFAULT=" + DEFAULT_RGB_MODE)
            print("FOCUS_ACCENT=PASS")
            return 0

        if args.command == "plan":
            print(json.dumps(plan(
                surface=json.loads(args.surface_json),
                provenance=json.loads(args.provenance_json),
                system_trust=json.loads(args.trust_json),
                rgb_mode=args.rgb_mode,
                theme=args.theme,
                colours=colours,
            ), separators=(",", ":"), sort_keys=True))
            return 0

        return run(args.repo)
    except (AccentError, json.JSONDecodeError, OSError) as exc:
        print(f"HyperLab focus accent: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
