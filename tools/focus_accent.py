#!/usr/bin/env python3
"""Window borders by provenance and trust-following keyboard RGB.

Pipeline:

host surfaces (compositor adapter, PID-bearing)
    -> reviewed surface provenance resolver
    -> trust identity
    -> rendered trust-model RGB map (the one identity -> colour table)
    -> every window's border, and keyboard RGB for the focused one

Authority stays where it already is. The resolver decides the focused
surface's identity; `hyperlabctl` publishes the host trust claim; the
rendered trust-model map, verified against the canonical colours by
theme_render, is the only identity -> colour table. This tool mirrors those
answers onto presentation and never originates one.

Borders: the focused window wears its answer's colour: its network, Host
grey, or the theme's text tone when the host cannot place it. Every other
window has the theme's neutral border, the same for all. The focused window's
colour is written for its focused state only, so the compositor puts the
neutral border on it the moment it loses the focus; a window without focus
is given back to the theme and forgets its answer, so it can never show an
old one when it gets the focus again. A colour is bound to the window it was
resolved for, so an identity can never follow focus onto another window.

"Show networks" (SIGUSR1, from the Super+N key through
privatestack-focus-accent) shows every visible window's own answer for four
seconds; a second press keeps them until the next one. A press forgets every
answer about a window without focus: each reads Unknown until it is asked
again. Only shown windows are asked about, so while nothing shows them no
window without focus is proven and the resolver process sleeps.
Compositors that cannot bind a colour to one window (Sway) get none rather
than a global one, and so does every theme but trust-model.

A window that reaches a Machine, or that nobody registered, is re-resolved
(2 s and 3 s), so an ended SSH session takes its colour with it. A Host window
(its processes read and reaching no Machine) is re-resolved every 0.5 s, and
so is, for ten seconds after it last read Host, one whose session is still
starting or connecting. Host grey stands for a proof at most one second old,
on a border as on the keyboard: without a newer one it goes. Windows that
cannot be on screen are not asked about; while the session is locked or every
panel is off that is all of them, and only a focused window that reaches a
Machine is still asked about, for the keyboard. One that takes the focus
meanwhile is asked about once, to know whether it does.

While the session is locked the keyboard shows no window's network in
focus-trust: the operator's saved colours return until it is unlocked. The
host's lock screen asks for a password and a fullscreen guest can draw one
like it: a network's colour under a lock screen is a reason not to type one. A
broker that does not take the colours is asked again for as long as the lock
lasts, at least every five seconds.

A new title of the focused window is not another window: its answers stand,
and the next question comes after half a second at the soonest.

Keyboard RGB modes, read from ~/.config/hyperlab/rgb-mode:

  off            the default: RGB is left exactly as the operator set it
  system-trust   follow the host trust claim (unclaimed GPU is HOST)
  focus-trust    follow the resolved identity of the focused surface

RGB is only driven while the trust-model theme is active, is written with
runtime scope only and keeps the operator's brightness. In focus-trust a
Host window sets the Host colour, as the empty desktop does, on evidence
less than one second old. A Host colour that went because a proof came too late
comes back, on the keyboard and that window's border together, once its proofs
have come in time for five seconds, then for twice as long after each further
loss. Anything that is not a validated identity holds
the current colours, except in focus-trust a window nobody registered
(unverified, or managed-looking without a registration): it names no domain,
so the operator's saved colours return. The Host colour shown for a Host
window is never held: without a fresh proof the operator's colours return,
within a second of the last one, also while new reports from the focused
window keep voiding the answers about it. The empty desktop's grey goes the
same way, within a second of the first report of a window, unless an answer
about that window is presented before.

The shell is told whether the keyboard follows the focused window
($XDG_RUNTIME_DIR/hyperlab/keyboard-light.json, renewed every ten seconds and
removed on exit). A positive record names the surface, Machine and network.
A new fullscreen guest gets a second check within the three-second cue.
A colour that is wanted and not known to be there, because the
broker refused it or no answer came, does not follow.

The service is started once per session and follows the checkout it runs
from: a pulled resolver is used from the next answer, and when this file
changes the process replaces itself with it. A changed file is taken once it
has stayed the same for two seconds and `validate` passes on it; one that
does not load is named in the journal and the running version goes on. The
replacement is a stop and a start in one process: every border goes back to
the theme, a Host grey that stands for the focused window leaves the
keyboard, the children are waited for, and the receipts on disk tell the new
code what is owned.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import queue
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import threading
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
# Its answer to a call it does not read, before it writes anything.
ADAPTER_USAGE_EXIT = 2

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
# What a proof that took too long reads as. It says that the host was busy, not
# what the window is, so one that was Host moments ago is asked again at the
# Host pace for the same time; on a host that stays this slow, at the slow pace.
SLOW_PROOF = "host-evidence-stale"
# The resolver's HOST_EVIDENCE_MAX_AGE, counted here from the request: an
# answer for a Host window speaks for that window no longer than this.
HOST_EVIDENCE_MAX_AGE = 1.0
# The grey goes this much early, as the shell's clocks do: waking up and the
# broker's write take time of their own.
HOST_GREY_MARGIN_SECONDS = 0.05
# A Host colour that went for a late proof comes back once that window's proofs
# have come in time for this long: at the first good one it would flicker for
# as long as the host is busy. Each further loss doubles the wait, up to the
# limit; after this long without a late proof it is the first one again.
HOST_RETURN_SECONDS = 5.0
HOST_RETURN_LIMIT_SECONDS = 40.0
HOST_CALM_SECONDS = 60.0
# Windows whose wait is remembered at any one time.
MAX_HOST_WAITS = 64
RGB_RETRY_SECONDS = 0.3
RGB_UNAVAILABLE_BACKOFF_SECONDS = 60.0
# While the host is locked, the operator's own colours are owed to the keyboard
# at once: a broker that did not take them is asked again after this long, then
# after twice as long each time, up to the limit.
LOCK_RETRY_SECONDS = 0.5
LOCK_RETRY_LIMIT_SECONDS = 5.0
COMMAND_TIMEOUT_SECONDS = 5.0
# Windows whose border this service may have changed at any one time.
MAX_BORDER_RECEIPTS = 32
# A border write the compositor refused is tried again after this long, then
# after twice as long each time: never more than a tick for a border that may
# still show Host, which nothing proves by then.
BORDER_RETRY_SECONDS = 0.5
BORDER_RETRY_LIMIT_SECONDS = 60.0
# What one border write is expected to take before one was measured, and the
# most a measured one counts for when a grey has to go in time.
BORDER_WRITE_SECONDS = 0.02
BORDER_WRITE_LIMIT_SECONDS = 0.1
# An answer no period asks about again (a registered viewer, a window without
# a PID) is checked this often while the window can be on screen.
BORDER_RECHECK_SECONDS = 30.0
# The focus loop asks about the focused window. The painter waits this much
# longer before it asks as well: a window can void every answer there.
BORDER_FOCUS_GRACE_SECONDS = 0.4
# A scan spoiled by a process that started or ended is asked again this soon.
SPOILED_SECONDS = 0.1
# What one answer is expected to take before any was measured.
BORDER_ANSWER_SECONDS = 0.05
# One resolver process renews the proofs of the Host windows without focus in
# turn, so each ages by one round of all of them, its own next one and one
# question about another window. Windows past what fits in a proof's second
# read Unknown. One that is not grey yet needs this much to spare, so the
# choice does not alternate.
BORDER_HOST_SPARE_SECONDS = 0.1
ANSWER_TIMEOUT_SECONDS = 5.0
# How long one press of "Show networks" shows every visible window's answer.
SHOW_NETWORKS_SECONDS = 4.0
# What the shell reads to know whether the keyboard follows the focused window,
# in the private runtime directory, and how often it is said again.
KEYBOARD_STATUS = "keyboard-light.json"
KEYBOARD_STATUS_SECONDS = 10.0
# What covers every window, so that nothing on screen depends on a proof: the
# session's locker (the programs privatestack-lock runs), or panels that are
# all off. Looked for this often, and for their end that often.
LOCKERS = ("/usr/bin/hyprlock", "/usr/bin/swaylock")
COVERED_CHECK_SECONDS = 1.0
UNCOVERED_CHECK_SECONDS = 0.5
CONNECTORS = Path("/sys/class/drm")
SOURCE_RETRY_SECONDS = 2.0
# This file, when the checkout changes it, is taken once it has stayed the
# same for this long: a checkout can write a file more than once.
CODE_SETTLE_SECONDS = 2.0
# How often the loop looks at the check of a new file while it runs.
CODE_CHECK_POLL_SECONDS = 0.1
# A file that did not load is checked again this often: what it reads (the
# trust map) can be repaired without the file changing.
CODE_RETRY_SECONDS = 60.0
# The checkout the host names, as the launcher reads it at a start. A new
# file is run only while its first line still names the one this came from.
CHECKOUT_POINTER = Path("/etc/hyperlabctl/checkout")
# What the watchers get to end after SIGTERM, and again after SIGKILL.
CHILD_EXIT_SECONDS = 2.0
SHA256 = re.compile(r"[0-9a-f]{64}")
RGBA_TOKEN = r'= "rgba\(([0-9a-f]{8})\)"'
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

    # A Host window's answer is a process snapshot: Host only while it is
    # fresh, which window_identity() and plan() decide with its age.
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


# The resolver's Host answers for an actual window, both bound to one second:
# a window whose processes reach no Machine, and the platform's own panel.
HOST_WINDOW_REASONS = ("host-process-no-vm-access", "host-shell-panel")


def host_window_answer(provenance: Any) -> bool:
    return (
        isinstance(provenance, dict)
        and provenance.get("surface_class") == "host-native"
        and provenance.get("resolved") is True
        and provenance.get("reason") in HOST_WINDOW_REASONS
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


def late_proof(provenance: Any, evidence_age: float) -> bool:
    """An answer that says the host was busy, not what the window is."""
    return isinstance(provenance, dict) and (
        provenance.get("transport_refusal") in (SLOW_PROOF, *SPOILED_SCANS)
        or (host_window_answer(provenance) and evidence_age >= HOST_EVIDENCE_MAX_AGE))


def window_identity(
    surface: Any, provenance: Any, evidence_age: float, waits: bool = False,
) -> tuple[str | None, str]:
    """The identity a window's border shows, and the state behind it.

    Host needs a proof of this window that is less than a second old, and no
    wait for its return (HostReturn), which holds back nothing but Host.
    """
    if proven_host_window(surface, provenance, evidence_age):
        return (None, "waiting") if waits else ("host", "resolved")
    return focus_identity(provenance)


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
                refusal in (*CONNECTING_REFUSALS, SLOW_PROOF)
                and since_host is not None and since_host < CONNECTING_SECONDS):
            return REFRESH_HOST_SECONDS
        return REFRESH_UNVERIFIED_SECONDS

    return None


def question(surface: dict[str, Any]) -> dict[str, Any]:
    """What the resolver's answer about a surface depends on, and nothing else.

    No title: it decides nothing. X11 unless the compositor said it is not.
    """
    return {"pid": surface.get("pid"), "app_id": surface.get("app_id"),
            "window_id": surface.get("window_id"),
            "xwayland": surface.get("xwayland") is not False}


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
    host_waits: bool = False,
) -> dict[str, Any]:
    window_id = ""

    if isinstance(surface, dict) and isinstance(surface.get("window_id"), str):
        window_id = surface["window_id"]

    focused, focus_state = focus_identity(provenance)

    border, border_state = window_identity(surface, provenance, host_evidence_age, host_waits)

    # No colour here means no identity: the border then shows Unknown.
    accent: dict[str, Any] = {
        "window_id": window_id,
        "identity": border,
        "state": border_state,
        "color": None if border is None or theme != RGB_THEME else "#" + colours[border],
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

        if host_window and border == "host":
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
            # inconsistent to stand for one, or whose return has to wait,
            # names no domain and is never painted Host: the keyboard gets the
            # operator's own colours back, not the last trust colour.
            if border_state == "waiting":
                reason = "focus-host-window-waiting"
            elif host_window:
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
            # An X11 client declares its own PID: unless the compositor said
            # the surface is a Wayland one, the PID proves nothing.
            surface=question(surface),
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


def keyboard_zones(status: Any) -> list[str] | None:
    """The keyboard's four zones and brightness from the broker's status; None
    when there is no keyboard whose colour can be set zone by zone."""
    if not isinstance(status, dict) or status.get("ok") is not True:
        return None
    details = status.get("status")
    runtime = details.get("runtime") if isinstance(details, dict) else None
    capabilities = details.get("capabilities") if isinstance(details, dict) else None
    current = runtime.get("per_zone") if isinstance(runtime, dict) else None
    # Keep the operator's brightness: the last field of the live value.
    parts = current.split(",") if isinstance(current, str) else []
    if (not isinstance(capabilities, dict) or capabilities.get("per_zone") is not True
            or len(parts) != 5 or not all(HEX6.fullmatch(z) for z in parts[:4])
            or not parts[4].isdigit() or not 0 <= int(parts[4]) <= 100):
        return None
    return parts


def emit(event: str, payload: dict[str, Any]) -> None:
    # One write: the painter's thread reports here too.
    sys.stdout.write(
        json.dumps({"event": event, **payload}, separators=(",", ":"), sort_keys=True) + "\n")
    sys.stdout.flush()


def panels_off(connectors: Path) -> bool:
    """Every connected display is switched off; False when that is not certain."""
    connected = False
    try:
        for status in connectors.glob("card*-*/status"):
            if status.read_text(encoding="ascii").strip() != "connected":
                continue
            connected = True
            if (status.parent / "dpms").read_text(encoding="ascii").strip() != "Off":
                return False
    except (OSError, UnicodeDecodeError):
        return False
    return connected


def is_locker(proc_root: Path, name: str) -> bool:
    try:
        # Another account's cannot be read, and locks nothing here.
        return os.readlink(f"{proc_root}/{name}/exe") in LOCKERS
    except OSError:
        return False


class Covered:
    """Whether the screen shows none of the windows: locked, or switched off.

    Nothing on screen then depends on an answer, so no Host proof is renewed
    and a Host grey goes with the last one. Being wrong costs a colour, never
    a wrong one: no proof, no Host. One per loop: each has its own thread.
    The keyboard needs to know which of the two it is: a locked session has
    the host's own password prompt on screen, also while its panels are off.
    """

    def __init__(self, proc_root: Path = Path("/proc"), connectors: Path = CONNECTORS) -> None:
        self.proc_root, self.connectors = proc_root, connectors
        self.look_at = 0.0
        self.locker = ""  # The process found last; looked at again first.
        self.value = False
        self.locker_runs = False

    def locked(self) -> bool:
        if self.locker and is_locker(self.proc_root, self.locker):
            return True
        try:
            names = os.listdir(self.proc_root)
        except OSError:
            names = []
        self.locker = next((name for name in names if name.isdigit()
                            and is_locker(self.proc_root, name)), "")
        return bool(self.locker)

    def now(self) -> bool:
        clock = time.monotonic()
        if clock >= self.look_at:
            self.locker_runs = self.locked()
            self.value = self.locker_runs or panels_off(self.connectors)
            self.look_at = clock + (UNCOVERED_CHECK_SECONDS if self.value
                                    else COVERED_CHECK_SECONDS)
        return self.value

    def again(self) -> bool:
        """Whether it is now, not when it was looked at last."""
        self.look_at = 0.0
        return self.now()

    def session_locked(self) -> bool:
        self.now()
        return self.locker_runs


class HostWait:
    """What is remembered of a window whose Host colour went for a late proof."""

    def __init__(self) -> None:
        self.held = False  # The Host colour is held back now.
        self.seconds = 0.0  # For how long its proofs have to hold.
        self.late_at = float("-inf")  # When one was last late.
        self.since: float | None = None  # They have held since then.
        self.asked_at = float("-inf")  # When the newest good one was asked for.


class HostReturn:
    """When a window whose Host colour went for a late proof may show it again.

    One decision for the keyboard and the border. Both loops tell it what they
    see, each from its own thread, and both ask it before they show Host. It
    only ever holds Host back: whether there is a proof, and for how long it
    stands, is decided where it was.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.windows: dict[tuple[str, int], HostWait] = {}

    @staticmethod
    def key(surface: Any) -> tuple[str, int] | None:
        """The window, whatever name it gives itself; None for one never Host."""
        if not isinstance(surface, dict) or type(surface.get("pid")) is not int:
            return None
        window = surface.get("window_id")
        return (window if isinstance(window, str) else ""), surface["pid"]

    def waits(self, surface: Any) -> bool:
        with self.lock:
            wait = self.windows.get(self.key(surface))
            return wait is not None and wait.held

    def late(self, surface: Any) -> None:
        """A proof of this window is late: the count of a wait starts again."""
        now = time.monotonic()
        with self.lock:
            wait = self.windows.get(self.key(surface))
            if wait is not None and wait.held:
                wait.since, wait.late_at = None, now

    def gone(self, surface: Any) -> bool:
        """The Host colour of this window went for a late proof. True when that
        begins a wait: the other loop may have said so before."""
        key, now = self.key(surface), time.monotonic()
        if key is None:
            return False
        with self.lock:
            wait = self.windows.get(key)
            if wait is not None and wait.held:
                return False
            if wait is None:
                self.make_room()
                wait = self.windows[key] = HostWait()
            calm = now - wait.late_at >= HOST_CALM_SECONDS
            wait.held, wait.seconds = True, HOST_RETURN_SECONDS if calm else min(
                2 * wait.seconds, HOST_RETURN_LIMIT_SECONDS)
            wait.since, wait.late_at = None, now
            seconds = wait.seconds
        emit("host-return-waits", {"seconds": seconds, "reason": "proof-late"})
        return True

    def proof(self, surface: Any, asked_at: float, fits: bool) -> bool:
        """A good proof of this window. True when that ends its wait.

        `fits`: its border could show it (Borders.admit_hosts). Both loops can
        report the same proof; it counts once.
        """
        now = time.monotonic()
        with self.lock:
            wait = self.windows.get(self.key(surface))
            if wait is None or not wait.held or asked_at <= wait.asked_at:
                return False
            # Nobody asked for a while (the focus was elsewhere, the session
            # locked): nothing was late, but the proofs did not hold either.
            if wait.since is None or now >= (
                    wait.asked_at + HOST_EVIDENCE_MAX_AGE - HOST_GREY_MARGIN_SECONDS):
                wait.since = now
            wait.asked_at = asked_at
            calm = now - wait.late_at >= HOST_CALM_SECONDS
            wait.held = not fits or now - wait.since < (
                HOST_RETURN_SECONDS if calm else wait.seconds)
            return not wait.held

    def closed(self, window: str) -> None:
        """Its address can name a new window from now on."""
        with self.lock:
            for key in [key for key in self.windows if key[0] == window]:
                del self.windows[key]

    def make_room(self) -> None:
        # Without a list of windows (Sway) nobody says that one closed.
        while len(self.windows) >= MAX_HOST_WAITS:
            del self.windows[min(self.windows, key=lambda key: self.windows[key].late_at)]


class ResolverSource:
    """Follow the checkout: a pulled resolver is used from the next answer on.

    The service runs for a whole session while the resolver lives in the
    checkout, so without this a fix to provenance would wait for a new
    login. A resolver that fails to load keeps the previous one.
    """

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.module = load_resolver(repo)
        self.identity = self.file_identity()

    def file_identity(self) -> tuple[int, int] | None:
        try:
            info = (self.repo / "tools/surface_provenance.py").stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size)

    def follow(self) -> None:
        identity = self.file_identity()
        if identity is None or identity == self.identity:
            return
        try:
            self.module = load_resolver(self.repo)
        except Exception:  # noqa: BLE001 - keep the last good resolver
            return
        self.identity = identity


class OwnCode:
    """Follow the checkout for this file too: what `poll()` names is to be run.

    The process cannot load its own file again as it does the resolver, so
    it replaces itself. `poll()` says when: the file differs from the one
    running, has stayed the same for CODE_SETTLE_SECONDS, and `validate`
    passes on it in a process of its own, which no answer waits for, and the
    host still names this checkout. A file that does not load, or one in a
    checkout the host no longer names, keeps the running version and is
    named once.
    """

    def __init__(self, path: Path, repo: Path, handed_over: str | None = None) -> None:
        self.path = path
        self.repo = repo
        self.identity = self.file_identity()
        self.since = time.monotonic()
        # Whether the file was read since it last changed, and as what.
        self.examined = False
        self.digest: str | None = None
        # What this process runs. The interpreter read the file a moment
        # before this does; after a handover the file was checked as
        # `handed_over`, and when it no longer reads as that, nobody knows
        # which of the two was loaded: the settled file is then taken anew.
        loaded = self.read_digest()
        self.loaded = loaded if handed_over in (None, loaded) else None
        # The check under way: its process, the file it reads, since when.
        self.check: tuple[subprocess.Popen[bytes], str, float] | None = None
        self.refused: tuple[str, str] | None = None  # Digest and reason.
        self.retry_at = 0.0

    def file_identity(self) -> tuple[int, int, int, int] | None:
        try:
            info = self.path.stat()
        except OSError:
            return None
        return (info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)

    def read_digest(self) -> str | None:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()
        except OSError:
            return None

    def poll(self) -> str | None:
        """The digest of a new file that loads, when it is time to run it."""
        now = time.monotonic()
        identity = self.file_identity()
        if identity != self.identity:
            # Changed, perhaps again: a check under way read an older file.
            self.identity, self.since, self.examined = identity, now, False
            self.stop_check()
            return None
        if self.check is not None:
            return self.finish_check(now)
        if identity is None or now - self.since < CODE_SETTLE_SECONDS:
            return None
        if not self.examined:
            # Written again with the same bytes, it is the file that runs.
            self.examined, self.digest = True, self.read_digest()
        if self.digest is None or self.digest == self.loaded:
            return None
        if (self.refused is not None and self.digest == self.refused[0]
                and now < self.retry_at):
            return None
        try:
            process = subprocess.Popen(
                [sys.executable, "-I", "-B", str(self.path), "--repo", str(self.repo),
                 "validate"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            self.refuse(self.digest, now, "new-source-does-not-load")
            return None
        self.check = (process, self.digest, now)
        return None

    def finish_check(self, now: float) -> str | None:
        assert self.check is not None
        process, digest, started = self.check
        if process.poll() is None and now - started < COMMAND_TIMEOUT_SECONDS:
            return None
        loads = False
        if process.poll() == 0:
            assert process.stdout is not None
            # Half a file can load and do nothing: main() has to have run.
            loads = b"FOCUS_ACCENT=PASS" in process.stdout.read(65536).split()
        self.stop_check()
        if self.read_digest() != digest:
            # Not the file that was checked, whatever its date and size say.
            self.since, self.examined = now, False
            return None
        if not loads:
            self.refuse(digest, now, "new-source-does-not-load")
        elif not self.names_this_checkout():
            # The apply moved the host elsewhere: this file is no longer the
            # host's, and the launcher takes the new one at the next start.
            self.refuse(digest, now, "checkout-not-named")
        else:
            return digest
        return None

    def names_this_checkout(self) -> bool:
        """The host's pointer names the checkout this service was started from."""
        try:
            with CHECKOUT_POINTER.open(encoding="utf-8") as pointer:
                named = pointer.readline().removesuffix("\n")
        except (OSError, UnicodeDecodeError):
            return False
        return Path(named) == self.repo

    def refuse(self, digest: str, now: float, reason: str) -> None:
        if (digest, reason) != self.refused:
            emit("code-update-refused", {"reason": reason, "source": digest[:12]})
        self.refused, self.retry_at = (digest, reason), now + CODE_RETRY_SECONDS

    def stop_check(self) -> None:
        check, self.check = self.check, None
        if check is None:
            return
        process = check[0]
        if process.poll() is None:
            process.kill()
        process.wait()
        if process.stdout is not None:
            process.stdout.close()

    def wait_seconds(self) -> float:
        """How long the loop may sleep before this file is looked at again."""
        if self.check is not None:
            return CODE_CHECK_POLL_SECONDS
        if not self.examined and self.identity is not None:
            return max(0.0, self.since + CODE_SETTLE_SECONDS - time.monotonic())
        return TICK_SECONDS

    def argv(self, digest: str) -> list[str]:
        """The service again, as its launcher starts it, told what was checked."""
        return [sys.executable, "-I", "-B", str(self.path), "--repo", str(self.repo),
                "run", "--handed-over", digest]


def reap_children(processes: list[Any]) -> None:
    """Wait for every child before the process image is replaced.

    The next image knows none of them: one that ended without being waited
    for would stay a zombie of this PID for the rest of the session.
    """
    for patience in (CHILD_EXIT_SECONDS, CHILD_EXIT_SECONDS):
        end = time.monotonic() + patience
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return  # None is left.
            if pid == 0:
                if time.monotonic() >= end:
                    break
                time.sleep(0.01)
        for process in processes:
            if process is not None:
                try:
                    process.kill()  # SIGTERM was not enough.
                except OSError:
                    pass


def serve_answers(repo: Path, registry: Path) -> int:
    """Answer the resolver's stream requests until standard input closes."""
    source = ResolverSource(repo)
    for line in sys.stdin:
        source.follow()
        answer = source.module.stream_answer(
            repo=repo, raw=line.rstrip("\n"), registry_path=registry, proc_root=Path("/proc"))
        sys.stdout.write(json.dumps(answer, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


class AnswerWorker:
    """One resolver process for the windows the focus loop does not ask about.

    A proof can take a third of a second of one core. In its own process it
    delays neither the focused window's answer nor a border that must change.
    """

    def __init__(self, repo: Path, registry: Path) -> None:
        self.argv = [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                     "--repo", str(repo), "answers", "--registry", str(registry)]
        self.process: subprocess.Popen[bytes] | None = None
        self.buffer = b""
        self.request = 0

    def fileno(self) -> int | None:
        if self.process is None or self.process.stdout is None:
            return None
        return self.process.stdout.fileno()

    def ask(self, surface: dict[str, Any]) -> bool:
        try:
            if self.process is None:
                self.process = subprocess.Popen(
                    self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0)
                assert self.process.stdout is not None
                os.set_blocking(self.process.stdout.fileno(), False)
                self.buffer = b""
            self.request += 1
            assert self.process.stdin is not None
            self.process.stdin.write(json.dumps(
                {"request": self.request, "surface": surface}).encode() + b"\n")
        except OSError:
            self.stop()
            return False
        return True

    def take(self) -> tuple[bool, Any]:
        """Whether the last question is settled, and its answer (None: failed)."""
        fd = self.fileno()
        if fd is None:
            return True, None
        while b"\n" not in self.buffer:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                return False, None
            except OSError:
                chunk = b""
            self.buffer += chunk
            if not chunk or len(self.buffer) > 1024 * 1024:
                self.stop()
                return True, None
        line, self.buffer = self.buffer.split(b"\n", 1)
        try:
            reply = json.loads(line)
            require(isinstance(reply, dict) and reply.get("schema") == SCHEMA_VERSION
                    and reply.get("request") == self.request, "answer out of step")
        except (ValueError, UnicodeDecodeError):
            # Whatever this process says next could be about another window.
            self.stop()
            return True, None
        return True, reply.get("provenance") if reply.get("status") == "ok" else None

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        process.kill()
        process.wait()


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
        # Windows wearing a trust colour or Unknown, and every window ever
        # touched: the compositor has no way back to its own border, so a
        # restored window must follow the theme from here on.
        self.painted: set[str] = set()
        self.receipts: dict[str, str] = {}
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
                painted, receipts = self.parse(data)
                if (data["backend"], data["instance"]) == session:
                    self.painted, self.receipts = painted, receipts
                else:
                    self.record.save(None)  # No IPC against another compositor's addresses.
        except (OSError, ValueError):
            self.record.reject()
            self.enabled = self.record.usable
            emit("accent-state-dropped", {"reason": "unsafe-cleanup-record"})

    @staticmethod
    def parse(data: Any) -> tuple[set[str], dict[str, str]]:
        require(isinstance(data, dict) and type(data.get("schema")) is int
                and data["schema"] in (3, 4), "invalid border state")
        if data["schema"] == 3:
            # One painted window at most: what a service from before left.
            require(set(data) == {"schema", "backend", "instance", "window", "neutralized"},
                    "invalid border state")
            painted = [] if data["window"] is None else [data["window"]]
            receipts = data["neutralized"]
        else:
            require(set(data) == {"schema", "backend", "instance", "painted", "receipts"},
                    "invalid border state")
            painted, receipts = data["painted"], data["receipts"]
        require(data["backend"] in ("hyprland", "sway")
                and isinstance(data["instance"], str) and bool(data["instance"])
                and isinstance(receipts, dict) and len(receipts) <= MAX_BORDER_RECEIPTS
                and all(isinstance(w, str) and WINDOW_ID.fullmatch(w)
                        and isinstance(stable, str) and STABLE_ID.fullmatch(stable)
                        for w, stable in receipts.items())
                and isinstance(painted, list)
                and all(isinstance(w, str) and w in receipts for w in painted),
                "invalid border state")
        return set(painted), dict(receipts)

    @property
    def baseline(self) -> list[str] | None:
        return self.rgb.baseline

    @baseline.setter
    def baseline(self, zones: list[str] | None) -> None:
        self.rgb.baseline = zones

    def save_borders(self) -> None:
        if self.enabled:
            self.record.save(None if not self.receipts else {
                "schema": 4, "backend": self.backend, "instance": self.instance,
                "painted": sorted(self.painted), "receipts": self.receipts})

    def close(self) -> None:
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None


def adapter_identity() -> tuple[int, int, int, int] | None:
    """Which adapter is installed now: an apply replaces the file."""
    try:
        info = os.stat(ADAPTER)
    except OSError:
        return None
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)


class BorderRow:
    """One mapped window: what it is, what is known about it, what it wears."""

    def __init__(self, stable: str, surface: dict[str, Any], visible: bool,
                 shown: tuple[str, str] | None) -> None:
        self.stable = stable
        self.surface = surface
        self.visible = visible
        # False while only its border is known, from an earlier run's journal.
        self.known = True
        # Since when an answer is wanted as soon as possible: the window is
        # new, changed, or just came on screen. None when the last one will do.
        self.wanted_at: float | None = time.monotonic()
        # Grows whenever everything known about it is dropped: an answer to a
        # question from before that is not about what is shown now.
        self.revision = 0
        self.answered = False
        self.answer: Any = None
        self.asked_at = 0.0
        self.answered_at = 0.0
        self.host_at: float | None = None
        self.spoiled_at: float | None = None
        self.seconds = 0.0  # What its answers take, the slow ones for longer.
        # Whether the border may show Host now. Nobody knows what an earlier
        # run left, and a write reported failed may have landed.
        self.grey = shown is not None
        self.admitted = False
        # Its Host proof ran out of time once: only a new one brings grey back.
        self.spent = False
        # A proof of it is late, and the write that takes its grey away for
        # that was made: whether it has to wait for its return is open.
        self.late = False
        self.gone = False
        # Active and inactive colour last written; None while it never was.
        self.shown = shown
        self.retry_at = 0.0
        self.retry_after = BORDER_RETRY_SECONDS


# The border of a window an earlier run touched, or of a write that failed:
# whatever it is, it has to be written again.
UNKNOWN_BORDER = ("", "")


class Borders:
    """Every window in its own colour, and back to the theme's afterwards.

    All methods but focus(), report(), wake() and heard() belong to one thread:
    the painter's while the service runs, the caller's otherwise.
    """

    def __init__(self, state: PresentationState, colours: dict[str, str],
                 theme_path: Path, worker: Any = None) -> None:
        self.state = state
        self.colours = colours
        self.theme_path = theme_path
        self.worker = worker
        self.covered = Covered()
        self.palette_root = Path(os.environ.get("HYPERLAB_PALETTE_ROOT",
                                                "/usr/share/hyperlab/palettes"))
        self.palette_stamp: Any = ()
        # Active border, inactive border and the text tone Unknown wears.
        self.palette: tuple[str, str, str] | None = None
        self.supported = state.enabled and state.backend == "hyprland"
        self.theme = ""
        self.rows: dict[str, BorderRow] = {}
        self.focused = ""
        # "off": the focused window alone; "brief": every visible window until
        # show_until; "held": every visible window until the next press.
        self.showing = "off"
        self.show_until = 0.0
        self.inbox: queue.SimpleQueue[tuple[Any, ...]] = queue.SimpleQueue()
        # The window asked about, its row and that row's revision, the question
        # and when it was asked.
        self.asking: tuple[str, BorderRow, int, dict[str, Any], float] | None = None
        self.write_seconds = BORDER_WRITE_SECONDS
        # How old the focused window's Host proof may get before the focus loop
        # asks again. Written by the painter, read by that loop.
        self.focus_period = REFRESH_HOST_SECONDS
        # Whether a Host proof of the focused window fits on its border. The same.
        self.focus_fits = True
        self.returns = HostReturn()
        self.capacity_told = False
        self.share_told = False
        self.thread: threading.Thread | None = None
        # The installed adapter that refused a colour for the focus alone.
        self.refused_adapter: tuple[int, int, int, int] | None = None
        # The list of windows' watcher as the painter left it.
        self.ended: subprocess.Popen[bytes] | None = None
        self.failed = False
        self.stopping = False
        self.wake_read, self.wake_write = os.pipe()
        # The other way: a wait that began or ended here is the keyboard's too.
        self.told_read, self.told_write = os.pipe()
        self.pipes = (self.wake_read, self.wake_write, self.told_read, self.told_write)
        for fd in self.pipes:
            os.set_blocking(fd, False)
        # Recover a crashed writer before any fresh presentation.
        self.restore()

    # ------------------------------------------------------------ messages

    def wake(self) -> None:
        try:
            os.write(self.wake_write, b"x")
        except BlockingIOError:
            pass  # Already woken.

    def tell(self) -> None:
        """Wake the focus loop: what the keyboard may show changed here."""
        try:
            os.write(self.told_write, b"x")
        except BlockingIOError:
            pass  # Already told.

    def heard(self) -> None:
        """The focus loop is awake."""
        try:
            while os.read(self.told_read, 4096):
                pass
        except BlockingIOError:
            pass

    def focus(self, window_id: str) -> None:
        """The focus loop asks about this window from now on."""
        self.inbox.put(("focus", window_id))
        self.wake()

    def press(self) -> None:
        """The "Show networks" key. Safe in a signal handler: a put and a write."""
        self.inbox.put(("press",))
        self.wake()

    def report(self, surface: dict[str, Any], answer: Any, asked_at: float,
               seconds: float) -> None:
        """An answer of the focus loop; it speaks for this surface only."""
        self.inbox.put(("answer", dict(surface), answer, asked_at, seconds))
        self.wake()

    def drain(self) -> None:
        try:
            while os.read(self.wake_read, 4096):
                pass
        except BlockingIOError:
            pass
        taken = False
        while True:
            try:
                message = self.inbox.get_nowait()
            except queue.Empty:
                break
            taken = True
            if message[0] == "focus":
                self.move_focus(message[1])
                continue
            if message[0] == "press":
                self.on_press()
                continue
            _, surface, answer, asked_at, seconds = message
            # The focus loop answers for the window it has as focused.
            if isinstance(surface.get("window_id"), str) and surface["window_id"] != self.focused:
                self.move_focus(surface["window_id"])
            row = self.row_for(surface)
            if row is not None and asked_at >= row.asked_at:
                row.surface, row.known = question(surface), True
                self.settle(row, answer, asked_at, seconds)
        if taken:
            # paint() drains before each write: a Host answer or a focus that
            # came in during the last one is admitted before it is shown,
            # never painted as a proof that does not fit.
            self.admit_hosts()

    def row_for(self, surface: dict[str, Any]) -> BorderRow | None:
        window = surface.get("window_id")
        if not self.supported or not isinstance(window, str) or not WINDOW_ID.fullmatch(window):
            return None
        if window not in self.rows:
            # Focus can be reported before the list of windows: ask for it.
            live = self.live_windows()
            if live is None:
                return None
            self.forget_closed(live)
            if window not in live:
                return None
            self.add(window, live[window], question(surface), True)
        return self.rows[window]

    # ------------------------------------------------------- what is shown

    def shown(self, window: str, row: BorderRow) -> bool:
        """Whether this window's answer is to be on its border now."""
        return window == self.focused or (self.showing != "off" and row.visible)

    @staticmethod
    def forget(row: BorderRow) -> None:
        """Nothing about this window is kept where nobody sees it.

        An answer still under way counts as known already: it says what the
        host was like before.
        """
        row.revision += 1
        row.answered, row.answer, row.admitted, row.spent = False, None, False, False
        row.late = row.gone = False
        row.wanted_at = row.spoiled_at = row.host_at = None

    def move_focus(self, window: str) -> None:
        left, self.focused = self.focused, window
        previous = self.rows.get(left)
        if left != window and previous is not None and not self.shown(left, previous):
            self.forget(previous)
        row = self.rows.get(window)
        if row is not None and not row.answered and row.wanted_at is None:
            row.wanted_at = time.monotonic()  # Asked here too if the focus loop is late.

    def on_press(self) -> None:
        now = time.monotonic()
        if self.showing == "off":
            # What was learnt before about the others is not shown: each reads
            # Unknown until it is asked again.
            self.showing, self.show_until = "brief", now + SHOW_NETWORKS_SECONDS
            for window, row in self.rows.items():
                if window != self.focused:
                    self.forget(row)
                    row.wanted_at = now
        elif self.showing == "brief":
            self.showing = "held"
        else:
            self.end_show()

    def end_show(self) -> None:
        self.showing = "off"
        for window, row in self.rows.items():
            if window != self.focused:
                self.forget(row)

    # ------------------------------------------------------------- windows

    def add(self, window: str, stable: str, surface: dict[str, Any], visible: bool) -> None:
        touched = self.state.receipts.get(window) == stable
        self.rows[window] = BorderRow(stable, surface, visible,
                                      UNKNOWN_BORDER if touched else None)

    def on_windows(self, raw: str, newest: bool = True) -> None:
        """The compositor's list of mapped windows, whole each time.

        One that a later list already follows says which windows opened and
        closed no better than that one, and asks the compositor nothing. That
        a window left the screen in it still counts: the later list may have
        it back, and an answer asked for before is then an old one.
        """
        try:
            document = json.loads(raw)
            require(isinstance(document, dict) and isinstance(document.get("windows"), list),
                    "invalid windows")
            seen: dict[str, tuple[str, dict[str, Any], bool]] = {}
            for item in document["windows"]:
                require(isinstance(item, dict) and isinstance(item.get("window_id"), str)
                        and WINDOW_ID.fullmatch(item["window_id"])
                        and isinstance(item.get("stable_id"), str)
                        and STABLE_ID.fullmatch(item["stable_id"])
                        and item["window_id"] not in seen
                        and (item.get("pid") is None or type(item["pid"]) is int)
                        and isinstance(item.get("app_id"), str)
                        and isinstance(item.get("visible"), bool), "invalid window")
                seen[item["window_id"]] = (item["stable_id"], question(item), item["visible"])
        except (ValueError, TypeError):
            emit("windows-ignored", {"reason": "invalid-window-list"})
            return
        if newest and (any(window not in seen or seen[window][0] != row.stable
                           for window, row in self.rows.items()) or any(
                window not in seen for window in self.state.receipts)):
            # This list may be older than a window the focus loop named since.
            # A receipt goes only when the compositor says so now.
            live = self.live_windows()
            if live is None:
                return  # The next list, or the heartbeat, asks again.
            self.forget_closed(live)
        for window, (stable, surface, visible) in seen.items():
            row = self.rows.get(window)
            if row is None or row.stable != stable:
                if newest:
                    self.add(window, stable, surface, visible)
                continue
            if row.visible and not visible:
                # Forget on departure. Focus, even a fresh answer about it,
                # can arrive before the list that puts the window back.
                self.forget(row)
            if not row.known or surface != row.surface or (visible and not row.visible
                                                           and not row.answered):
                row.wanted_at = time.monotonic()
            row.surface, row.visible, row.known = surface, visible, True

    def live_windows(self) -> dict[str, str] | None:
        result = run_command([ADAPTER, "window-identities-json"])
        if result is not None and result.returncode == ACCENT_UNSUPPORTED_EXIT:
            self.unsupported()
            return {}
        try:
            require(result is not None and result.returncode == 0, "live windows unavailable")
            data = json.loads(result.stdout)
            require(isinstance(data, dict) and isinstance(data.get("windows"), list),
                    "invalid live windows")
            live: dict[str, str] = {}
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

    def forget_closed(self, live: dict[str, str]) -> None:
        """Drop the windows that are gone, and the receipts of reused addresses."""
        for window, row in list(self.rows.items()):
            if live.get(window) != row.stable:
                del self.rows[window]
                self.returns.closed(window)
        retained = {window: stable for window, stable in self.state.receipts.items()
                    if live.get(window) == stable}
        if retained != self.state.receipts:
            self.state.receipts = retained
            self.state.painted &= set(retained)
            self.state.save_borders()
            for window, row in self.rows.items():
                if window not in retained:
                    row.retry_at = 0.0  # A receipt is free for it now.

    def unsupported(self) -> None:
        """This compositor cannot colour one window: terminal, never retried."""
        if self.supported:
            emit("accent-unsupported", {})
        self.supported = False
        self.rows = {}
        self.state.painted, self.state.receipts = set(), {}
        self.state.save_borders()

    # ------------------------------------------------------------- answers

    def proof_late(self, row: BorderRow) -> None:
        """A proof of this window is late, which counts for the focused one.

        Its grey has to go in time, so nothing is looked up here: judge_gone()
        does, once the border is written.
        """
        if row.surface.get("window_id") == self.focused:
            row.late = True
            self.returns.late(row.surface)

    def judge_gone(self) -> bool:
        """Begin the wait of a focused window whose grey went for a late proof.

        Not while nothing is on screen: nobody asked for the next proof then.
        True when there was one to judge, so its border is to be looked at again.
        """
        gone = [row for row in self.rows.values() if row.gone]
        for row in gone:
            row.gone = False
            if (row.surface.get("window_id") == self.focused
                    and not self.returns.waits(row.surface) and not self.covered.again()
                    and self.returns.gone(row.surface)):
                self.tell()
        return bool(gone)

    def settle(self, row: BorderRow, answer: Any, asked_at: float, seconds: float) -> None:
        now = time.monotonic()
        if (row.answered and isinstance(answer, dict)
                and answer.get("transport_refusal") in SPOILED_SCANS
                and proven_host_window(row.surface, row.answer, now - row.asked_at)):
            # Nothing was learnt about the window: the proof it has still
            # stands for what is left of its second.
            row.wanted_at, row.spoiled_at = None, now
            return
        row.wanted_at, row.spoiled_at = None, None
        row.answered, row.answer, row.spent, row.late = True, answer, False, False
        row.asked_at, row.answered_at = asked_at, now
        if host_window_answer(answer):
            row.host_at = asked_at
        if late_proof(answer, now - asked_at):
            self.proof_late(row)
        elif proven_host_window(row.surface, answer, now - asked_at):
            fits = row.surface.get("window_id") != self.focused or self.focus_fits
            if self.returns.proof(row.surface, asked_at, fits):
                self.tell()
        if isinstance(answer, dict):  # A failure says nothing about the cost.
            row.seconds = max(seconds, (3 * row.seconds + seconds) / 4)

    def due(self, window: str, row: BorderRow, now: float) -> float:
        """When the resolver process is to be asked about this window."""
        if self.covered.now() or not self.shown(window, row):
            return float("inf")  # Everything is due again once it is seen.
        grace = BORDER_FOCUS_GRACE_SECONDS if window == self.focused else 0.0
        if row.wanted_at is not None and row.known:
            return row.wanted_at + grace
        if not row.known or not row.answered:
            return float("inf")
        if row.spoiled_at is not None:
            return row.spoiled_at + SPOILED_SECONDS + grace
        if host_window_answer(row.answer):
            if not row.admitted:
                return row.asked_at + grace + REFRESH_UNVERIFIED_SECONDS
            # A proof ages from its request, so its refresh is due from there.
            return row.asked_at + grace + self.renewal(row)
        if row.answer is None:
            period: float | None = REFRESH_UNVERIFIED_SECONDS
        else:
            period = refresh_period(row.surface, row.answer,
                                    None if row.host_at is None else now - row.host_at)
        return row.answered_at + grace + (BORDER_RECHECK_SECONDS if period is None else period)

    def cost(self, row: BorderRow) -> float:
        """What one more answer about this window is expected to take."""
        return row.seconds or max((other.seconds for other in self.rows.values()),
                                  default=0.0) or BORDER_ANSWER_SECONDS

    def proof_seconds(self, greys: int) -> float:
        """The age at which a proof is spent, with this many greys to take away.

        Every grey may have to go at once, one write after the other, and one
        more write may be under way.
        """
        writes = (greys + 1) * min(self.write_seconds, BORDER_WRITE_LIMIT_SECONDS)
        return HOST_EVIDENCE_MAX_AGE - HOST_GREY_MARGIN_SECONDS - writes

    def renewal(self, row: BorderRow) -> float:
        """The age at which this window's Host proof is asked for again.

        Sooner than usual when the next one takes long to come.
        """
        greys = sum(other.admitted for other in self.rows.values())
        latest = self.proof_seconds(greys) - self.cost(row) - BORDER_HOST_SPARE_SECONDS
        return min(REFRESH_HOST_SECONDS, latest)

    def admit_hosts(self) -> None:
        """Choose the Host windows whose proof can be renewed within its second."""
        focused, hosts, others = None, [], []
        for window, row in self.rows.items():
            shown = self.shown(window, row)
            host = shown and row.answered and host_window_answer(row.answer)
            if host and window == self.focused:
                focused = row
            elif host:
                hosts.append(row)
            else:
                row.admitted = False
                if shown:
                    others.append(self.cost(row))
        # The focus loop proves the focused one, and asks again no sooner than
        # it has the last answer: a proof ages by two of them at least.
        focus_turn = 0.0
        if focused is not None:
            focus_turn = 2 * self.cost(focused)
            fitted = focused.admitted
            spare = 0.0 if focused.admitted else BORDER_HOST_SPARE_SECONDS
            focused.admitted = focus_turn + spare <= self.proof_seconds(1)
            if not focused.admitted:
                focus_turn = 0.0
                if fitted:
                    self.proof_late(focused)  # The next one would be.
        self.focus_fits = focused is None or focused.admitted
        hosts.sort(key=lambda row: (not row.admitted, self.cost(row)))
        count = len(hosts)
        while count:
            chosen = [self.cost(row) for row in hosts[:count]]
            turn = sum(chosen) + max(chosen) + max(
                others + [self.cost(row) for row in hosts[count:]], default=0.0)
            spare = 0.0 if hosts[count - 1].admitted else BORDER_HOST_SPARE_SECONDS
            if max(turn, focus_turn) + spare <= self.proof_seconds(count + 1):
                break
            count -= 1
        for index, row in enumerate(hosts):
            row.admitted = index < count
        withheld = count < len(hosts) or (focused is not None and not focused.admitted)
        if withheld and not self.share_told:
            emit("host-border-capacity", {"reason": "proofs-take-longer-than-a-second"})
        self.share_told = withheld
        self.focus_period = (REFRESH_HOST_SECONDS if focused is None or not focused.admitted
                             else self.renewal(focused))

    def next_question(self, now: float) -> str | None:
        """The window to ask about now, if any.

        Proofs shown are renewed in turn. Anything else is asked as soon as
        none of them would run out meanwhile, which a full turn makes sure of.
        """
        proven = sorted((row.asked_at, window) for window, row in self.rows.items()
                        if row.admitted and window != self.focused)
        waiting = sorted((due, window) for window, row in self.rows.items()
                         if (due := self.due(window, row, now)) <= now)
        others = [item for item in waiting if item[1] not in {window for _, window in proven}]
        if others:
            since, window = others[0]
            end = now + self.cost(self.rows[window])
            fits = True
            for asked_at, shown in proven:
                end += self.cost(self.rows[shown])
                fits = fits and end <= asked_at + self.proof_seconds(len(proven) + 1)
            # Never later than this, whatever the proofs take.
            if fits or now - since >= ANSWER_TIMEOUT_SECONDS:
                return window
            return proven[0][1]
        return waiting[0][1] if waiting else None

    def ask(self) -> None:
        if self.worker is None or not self.supported or self.theme != RGB_THEME:
            return
        now = time.monotonic()
        if self.asking is not None:
            window, row, revision, surface, asked_at = self.asking
            settled, answer = self.worker.take()
            if not settled:
                if now - asked_at < ANSWER_TIMEOUT_SECONDS:
                    return
                self.worker.stop()
            self.asking = None
            # The window may be gone, be another surface or have been forgotten
            # by now. It is then asked about again.
            if (self.rows.get(window) is row and row.revision == revision
                    and row.surface == surface
                    and asked_at >= row.asked_at):
                self.settle(row, answer, asked_at, now - asked_at)
                self.admit_hosts()
        window = self.next_question(now)
        if window is None:
            return
        row = self.rows[window]
        surface = dict(row.surface)
        if self.worker.ask(surface):
            self.asking = (window, row, row.revision, surface, now)
        else:
            self.settle(row, None, now, 0.0)

    # -------------------------------------------------------------- colours

    def read_palette(self) -> None:
        # Presentation policy belongs here, never in the compositor translator.
        # One theme is installed: a removed theme's name reads as it.
        path = self.palette_root / RGB_THEME / "hyperlab-palette-hyprland.lua"
        try:
            info = path.stat()
            stamp = (str(path), info.st_ino, info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = (str(path),)
        if stamp == self.palette_stamp:
            return
        self.palette_stamp = stamp
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            text = ""
        found = [re.search(pattern, text) for pattern in (
            r"\bactive_border " + RGBA_TOKEN, r"\binactive_border " + RGBA_TOKEN,
            r'\btext = "#([0-9a-f]{6})"')]
        if None in found:
            # Without a palette nothing new is written; what is on screen can
            # still be taken back with the last one read.
            emit("accent-palette-unavailable", {"reason": "no-reviewed-neutral-border"})
            return
        active, inactive, unknown = ("#" + match.group(1) for match in found if match)
        self.palette = (active, inactive, unknown)

    def grey_until(self, row: BorderRow) -> float:
        """When the write that takes this window's grey away has to begin."""
        return row.asked_at + self.proof_seconds(sum(
            other.grey for other in self.rows.values()))

    def one_tone_adapter(self) -> bool:
        """Whether the installed adapter is the one that refused two tones.

        This file is taken at a pull, the adapter only at the next apply, which
        replaces it: until then each write keeps the form the old one reads.
        """
        return (self.refused_adapter is not None
                and self.refused_adapter == adapter_identity())

    def wanted_border(self, window: str, row: BorderRow) -> tuple[str, str] | None:
        """What this window is to wear now; None to leave it alone."""
        if self.palette is None:
            return row.shown
        active, inactive, unknown = self.palette
        theme = None if row.shown is None else (active, inactive)
        if self.theme != RGB_THEME or not self.shown(window, row):
            return theme
        if not row.answered:
            # Shown and not answered yet: Unknown, never what it wore before.
            return (unknown, unknown) if self.showing != "off" else theme
        identity, _ = window_identity(row.surface, row.answer, time.monotonic() - row.asked_at,
                                      row.gone or self.returns.waits(row.surface))
        if host_window_answer(row.answer) and (row.spent or not row.admitted):
            identity = None
        colour = unknown if identity is None else "#" + self.colours[identity]
        # While only the focused window is shown, its colour is for its focused
        # state alone: the compositor takes it off the moment the focus moves.
        # An adapter from before knows one tone: there the border goes back to
        # the theme with a write of its own, once the focus is reported elsewhere.
        one_tone = self.showing != "off" or self.one_tone_adapter()
        return (colour, colour) if one_tone else (colour, inactive)

    def next_border(self) -> tuple[str, BorderRow, tuple[str, str]] | None:
        now = time.monotonic()
        for row in self.rows.values():
            # Final for this proof: each grey that goes gives the others more
            # time, and would otherwise come back for it.
            if (not row.spent and host_window_answer(row.answer)
                    and now >= self.grey_until(row)):
                row.spent = True
                if row.answered:  # Under another theme nobody was asked.
                    self.proof_late(row)
        changes = []
        for window, row in self.rows.items():
            wanted = self.wanted_border(window, row)
            if wanted is None or wanted == row.shown or now < row.retry_at:
                continue
            # A grey nothing proves goes first, then the window in use.
            changes.append((not row.grey, window != self.focused, window, row, wanted))
        if not changes:
            return None
        _, _, window, row, wanted = min(changes, key=lambda change: change[:3])
        return window, row, wanted

    def paint(self) -> None:
        while self.supported:
            self.drain()  # What came in during a write counts before the next.
            change = self.next_border()
            if change is None:
                # Last: every grey that had to go is gone by now.
                if self.judge_gone():
                    continue
                return
            window, row, wanted = change
            # Anything but the theme's own border needs a receipt first.
            trusted = (self.theme == RGB_THEME and self.palette is not None
                       and wanted != self.palette[:2])
            if self.state.receipts.get(window) != row.stable or (
                    trusted and window not in self.state.painted):
                if (window not in self.state.receipts
                        and len(self.state.receipts) >= MAX_BORDER_RECEIPTS):
                    # Never evict live ownership or leave an untracked colour.
                    if not self.capacity_told:
                        emit("accent-capacity", {"reason": "live-cleanup-receipts-full"})
                    self.capacity_told = True
                    row.retry_at = time.monotonic() + BORDER_RETRY_LIMIT_SECONDS
                    continue
                self.capacity_told = False
                # Written before the colour: it also covers a crash in between.
                self.state.receipts[window] = row.stable
                if trusted:
                    self.state.painted.add(window)
                self.state.save_borders()
                continue  # Saving takes time a proof may not have.
            if self.write(window, row, wanted, trusted) and not trusted:
                self.state.painted.discard(window)
                self.state.save_borders()

    def write(self, window: str, row: BorderRow, wanted: tuple[str, str], trusted: bool) -> bool:
        # One tone for both states keeps the form an adapter from before reads.
        argv = [ADAPTER, "focus-accent-set", window, wanted[0], row.stable,
                *(() if wanted[0] == wanted[1] else (wanted[1],))] if trusted else [
            ADAPTER, "focus-accent-clear", window, wanted[0], row.stable, wanted[1]]
        host = wanted[0] == "#" + self.colours["host"]
        # Refused or not: a write reported failed may have landed.
        row.gone = row.gone or (row.late and not host and row.shown is not None
                                and row.shown[0] == "#" + self.colours["host"])
        row.grey = row.grey or host
        adapter = adapter_identity()  # The one this call reaches.
        before = time.monotonic()
        result = run_command(argv)
        now = time.monotonic()
        self.write_seconds = max(now - before, BORDER_WRITE_SECONDS)
        if result is not None and result.returncode == 0:
            row.shown, row.retry_at, row.retry_after = wanted, 0.0, BORDER_RETRY_SECONDS
            row.grey = host
            if trusted:
                # What the border shows, and why it is not Host when it is not.
                identity, state = focus_identity(row.answer)
                if not row.answered:
                    state = "pending"
                if host:
                    identity, state = "host", "resolved"
                elif host_window_answer(row.answer) and not row.admitted:
                    state = "capacity"
                elif host_window_answer(row.answer) and (
                        row.spent or now - row.asked_at >= HOST_EVIDENCE_MAX_AGE):
                    state = "expired"
                elif host_window_answer(row.answer):
                    state = "waiting"
                emit("accent", {"identity": identity, "state": state})
            return True
        if result is not None and result.returncode == ACCENT_UNSUPPORTED_EXIT:
            self.unsupported()
            return False
        if (result is not None and result.returncode == ADAPTER_USAGE_EXIT and len(argv) > 5
                and trusted and adapter is not None and adapter != self.refused_adapter):
            self.refused_adapter = adapter
            emit("accent-one-tone", {"reason": "adapter-from-before"})
            row.shown = UNKNOWN_BORDER
            return False  # Wanted again at once, in the form it reads.
        emit("accent-failed" if trusted else "accent-cleanup-pending", {})
        row.shown = UNKNOWN_BORDER
        delay = min(row.retry_after, TICK_SECONDS if row.grey else BORDER_RETRY_LIMIT_SECONDS)
        row.retry_at, row.retry_after = now + delay, 2 * delay
        live = self.live_windows()
        if live is not None:
            self.forget_closed(live)  # Perhaps it just closed.
        return False

    def restore(self) -> bool:
        """Give every painted window the theme's border back."""
        self.read_palette()
        if not self.state.painted or self.palette is None or not self.supported:
            return not self.state.painted
        live = self.live_windows()
        if live is None:
            return False
        self.forget_closed(live)
        active, inactive, _ = self.palette
        for window in sorted(self.state.painted):
            if window not in self.state.receipts:
                continue  # Found closed while an earlier one was written.
            row = self.rows.get(window)
            if row is None:
                self.add(window, self.state.receipts[window],
                         question({"window_id": window}), False)
                row = self.rows[window]
                row.known = False  # The next list of windows says what it is.
            row.answered = False
            if not self.write(window, row, (active, inactive), False):
                if not self.supported:
                    return True
                if window in self.state.painted:
                    return False  # One that hangs must not hold up the rest for long.
                continue
            self.state.painted.discard(window)
        self.state.save_borders()
        return not self.state.painted

    # ---------------------------------------------------------------- loop

    def step(self) -> None:
        """One pass: what came in, what has to go, what to ask next."""
        theme = read_theme(self.theme_path)
        if theme != self.theme:
            # Nobody was asked under the other theme: its answers are old.
            self.theme = theme
            for row in self.rows.values():
                row.revision += 1
                row.answered, row.wanted_at = False, time.monotonic()
        self.drain()
        if self.showing == "brief" and time.monotonic() >= self.show_until:
            self.end_show()
        self.read_palette()
        self.admit_hosts()
        self.paint()
        self.ask()
        self.paint()

    def wait_seconds(self) -> float:
        """How long the painter may sleep when nothing comes in."""
        now = time.monotonic()
        timeout = UNCOVERED_CHECK_SECONDS if self.covered.now() else TICK_SECONDS
        if self.showing == "brief":
            timeout = min(timeout, self.show_until - now)
        if self.asking is not None:
            # A process that does not answer is replaced on time.
            timeout = min(timeout, self.asking[4] + ANSWER_TIMEOUT_SECONDS - now)
        for window, row in self.rows.items():
            if self.asking is None and self.worker is not None and self.theme == RGB_THEME:
                timeout = min(timeout, self.due(window, row, now) - now)
            if row.retry_at > now:
                timeout = min(timeout, row.retry_at - now)
            elif row.grey:
                timeout = min(timeout, self.grey_until(row) - now)
        # A grey that cannot be written away must not make the loop spin.
        return max(timeout, 0.01)

    def run(self) -> None:
        """The painter's thread: the window list, answers and expiries."""
        source: subprocess.Popen[bytes] | None = None
        retry_at = 0.0
        buffer = b""
        try:
            while not self.stopping:
                now = time.monotonic()
                if source is None and self.supported and now >= retry_at:
                    source, buffer = spawn([ADAPTER, "windows-watch"]), b""
                    assert source.stdout is not None
                    os.set_blocking(source.stdout.fileno(), False)
                self.step()
                with selectors.DefaultSelector() as selector:
                    selector.register(self.wake_read, selectors.EVENT_READ)
                    if source is not None and source.stdout is not None:
                        selector.register(source.stdout, selectors.EVENT_READ)
                    answers = self.worker.fileno() if self.worker is not None else None
                    if self.asking is not None and answers is not None:
                        selector.register(answers, selectors.EVENT_READ)
                    selector.select(self.wait_seconds())
                if source is None or source.stdout is None:
                    continue
                try:
                    chunk = os.read(source.stdout.fileno(), 65536)
                except BlockingIOError:
                    continue
                if not chunk or len(buffer) > 1024 * 1024:
                    # The keyboard does not depend on this source; borders of
                    # the focused window go on without it.
                    emit("windows-source-ended", {})
                    source.terminate()
                    source, retry_at = None, time.monotonic() + SOURCE_RETRY_SECONDS
                    continue
                buffer += chunk
                if b"\n" in buffer:
                    # Each line is the whole list. All of them in order,
                    # before anything is painted; what follows the last line
                    # end is the start of the next one.
                    *lines, buffer = buffer.split(b"\n")
                    for count, line in enumerate(lines, 1):
                        self.on_windows(line.decode("utf-8", errors="replace"),
                                        newest=count == len(lines))
        except Exception:  # noqa: BLE001 - a dead painter must not leave borders behind
            emit("border-painter-failed", {})
            self.failed = True
            if not self.stopping:
                os.kill(os.getpid(), signal.SIGTERM)  # Ends the service, which restarts.
        finally:
            if source is not None and source.poll() is None:
                source.terminate()
            # A handover waits for it, and ends it when SIGTERM does not.
            self.ended = source
            if self.worker is not None:
                self.worker.stop()

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name="borders", daemon=True)
        self.thread.start()

    def shutdown(self) -> None:
        self.stopping = True
        self.wake()
        if self.thread is not None:
            self.thread.join()
            self.thread = None
        if self.worker is not None:
            self.worker.stop()
        try:
            self.restore()
        finally:
            for fd in self.pipes:
                os.close(fd)


class Actuator:
    def __init__(self, repo: Path, config_dir: Path, registry: Path,
                 state_dir: Path | None = None) -> None:
        self.repo = repo
        self.source = ResolverSource(repo)
        self.colours = load_trust_map(
            repo / "themes/trust-model/rendered/hyperlab-rgb-map.json"
        )
        self.mode_path = config_dir / "rgb-mode"
        self.theme_path = config_dir / "theme"
        self.registry = registry

        self.covered = Covered()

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
        # When the focused window was last asked about, its answer used or not,
        # and whether it was reported again since: something may have changed.
        self.questioned_at = 0.0
        self.reported_again = False
        # When a refresh learnt nothing and the Host proof before it was kept.
        self.spoiled_at: float | None = None
        # When this surface was last asked about and read Host.
        self.host_at: float | None = None
        self.system_trust: Any = None
        self.rgb_mode = DEFAULT_RGB_MODE
        self.theme = ""

        rgb_directory = state_dir or Path(os.environ.get("XDG_STATE_HOME") or
                                          Path.home() / ".local/state") / "hyperlab"
        self.state = PresentationState(registry.parent, rgb_directory, compositor_session())
        self.borders = Borders(self.state, self.colours, self.theme_path)
        self.reported: tuple[Any, ...] | None = None

        self.rgb_applied: list[str] | None = None
        self.rgb_retry_at = 0.0
        self.rgb_unavailable_until = 0.0
        # The focused window's colour is not known to be on the keyboard: it was
        # refused, overtaken by the next report, or nobody knows which it is.
        self.rgb_owed = False
        # How long the next refused write waits while the host is locked; None
        # while it is not.
        self.lock_retry_after: float | None = None
        # The keyboard may show Host grey on the strength of a Host window:
        # when the newest answer behind it was asked for. None when it does not.
        self.host_grey: float | None = None
        # The keyboard may show Host grey, whatever it stands for. After a
        # restart the journalled ownership does not say which colour was left.
        self.grey_shown = self.state.baseline is not None
        # When a window was first reported over a grey that stood for something
        # else (the empty desktop). None once an answer decided about it.
        self.grey_covered: float | None = None
        # Whether the keyboard's colour was read and written as asked: None
        # until the broker said so under these settings. What the shell is told.
        self.keyboard_ok: bool | None = None
        self.keyboard_trouble = "keyboard-unavailable"
        # Why a keyboard that answers shows nothing of the focused window all
        # the same: it is dark, or something else wrote its colours.
        self.keyboard_doubt = ""
        self.keyboard_record = PrivateRecord(registry.parent, KEYBOARD_STATUS, runtime=True)
        self.keyboard_said: dict[str, Any] | None = None
        self.keyboard_next = 0.0

    def read_settings(self) -> bool:
        mode = read_choice(self.mode_path, RGB_MODES, DEFAULT_RGB_MODE)
        theme = read_theme(self.theme_path)
        changed = (mode, theme) != (self.rgb_mode, self.theme)
        self.rgb_mode, self.theme = mode, theme

        if changed:
            # A new mode or theme is a new decision, not a repeat.
            self.rgb_applied = None
            self.grey_covered = None
            self.reported = None
            self.keyboard_ok = None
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

    @property
    def resolver(self) -> Any:
        return self.source.module

    @resolver.setter
    def resolver(self, module: Any) -> None:
        self.source.module = module

    def ensure_current_resolver(self) -> None:
        self.source.follow()

    def on_focus(self, raw: str) -> None:
        try:
            surface = json.loads(raw)
        except json.JSONDecodeError:
            surface = None
        surface = surface if isinstance(surface, dict) else None
        if (surface is not None and self.surface is not None
                and question(surface) == question(self.surface)):
            # A new title reports the same window again. The answer about it,
            # and one under way, are still about it: voiding them would let a
            # window that renames itself keep its own proof from arriving. A
            # shell does rename it as it starts a command, so it is asked
            # about again, no sooner than a Host window is anyway.
            if surface.get("fullscreen") is True and not self.surface.get("fullscreen"):
                self.keyboard_next = min(self.keyboard_next, time.monotonic() + TICK_SECONDS)
            self.surface = surface
            self.reported_again = True
            return
        self.focus_generation += 1
        self.invalidate_intent()
        self.provenance = None
        self.host_at = self.spoiled_at = None
        self.reported_again = False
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
        self.borders.focus(window if isinstance(window, str) else "")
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

        Every other decision is dropped when the focused surface changes while
        it is carried out, and the focused window can cause that: a program in
        it can change the application name. So this one is bound to no report.
        The operator's own colours claim nothing, whatever has focus.
        """
        left = self.host_grey_left()
        if left is not None and left <= 0.0:
            shown, surface = self.host_shown(), self.surface
            self.apply_rgb({"mode": self.rgb_mode, "action": "restore", "identity": None,
                            "zones": None, "reason": "focus-host-window-expired"}, None)
            if shown:
                self.host_gone(surface)

    def host_shown(self) -> bool:
        """The keyboard shows Host for the focused window itself."""
        return (self.host_grey is not None and not self.focus_pending
                and host_window_answer(self.provenance))

    def host_gone(self, surface: Any) -> None:
        """This window's grey went for a late proof: its return waits.

        Told once the keyboard is written. Not when the focus moved meanwhile,
        nor while nothing is on screen: nobody asked for the next proof then.
        """
        returns = self.borders.returns
        if (returns.key(surface) == returns.key(self.surface)
                and not returns.waits(surface) and not self.covered.again()
                and returns.gone(surface)):
            self.borders.wake()

    def judge_proof(self, answer: Any, asked_at: float) -> bool:
        """Take in whether a new answer about the focused window is a proof in
        time. True when the grey on the keyboard goes because it is not."""
        age = self.resolved_at - asked_at
        if late_proof(answer, age):
            self.borders.returns.late(self.surface)
            return self.host_shown()
        if (proven_host_window(self.surface, answer, age)
                and self.borders.returns.proof(self.surface, asked_at, self.borders.focus_fits)):
            self.borders.wake()
        return False

    def locked_keyboard(self) -> bool:
        """The host's lock screen is on, and the keyboard speaks for no window.

        Like expire_host_grey(), bound to no report: whatever has the focus
        behind the locker, its colour under a lock screen would look like one
        that a guest drew.
        """
        if (self.rgb_mode != "focus-trust" or self.theme != RGB_THEME
                or not self.covered.session_locked()):
            self.lock_retry_after = None
            return False
        if self.lock_retry_after is None:
            # A wait that began before the lock was for a colour that can wait.
            self.lock_retry_after = LOCK_RETRY_SECONDS
            self.rgb_unavailable_until = 0.0
        self.apply_rgb({"mode": self.rgb_mode, "action": "restore", "identity": None,
                        "zones": None, "reason": "session-locked"}, None)
        return True

    def release_focus_colour(self) -> None:
        """Before a handover: take away a colour that stands for the focus.

        In focus-trust the keyboard speaks for the focused window or the empty
        desktop, and nobody follows the focus while one process ends and the
        next starts, or for as long as the next one fails. The operator's own
        colours claim nothing. The broker refuses a write that follows another
        too soon, so this tries for as long as a Host proof lasts; after that
        the journalled ownership tells the successor what may be left.
        """
        end = time.monotonic() + HOST_EVIDENCE_MAX_AGE
        while (self.rgb_mode == "focus-trust" and self.state.baseline is not None
               and not self.state.rgb.degraded):
            self.apply_rgb({"mode": self.rgb_mode, "action": "restore", "identity": None,
                            "zones": None, "reason": "code-update"}, None)
            # No sooner than the broker may be asked again.
            again = max(self.rgb_retry_at, self.rgb_unavailable_until,
                        time.monotonic() + 0.01)
            if self.state.baseline is None or again >= end:
                return
            time.sleep(again - time.monotonic())

    def apply(self) -> None:
        self.borders.heard()
        self.refresh_inputs()
        self.expire_host_grey()
        if self.locked_keyboard():
            # Said before anything is asked about the focused window, which can
            # keep every answer about itself away.
            self.tell_keyboard()
        token = self.correlation()
        gone: dict[str, Any] | None = None
        if self.focus_pending or self.refresh_wait() == 0.0:
            refresh = not self.focus_pending
            surface = dict(self.surface or {})
            self.ensure_current_resolver()
            asked_at = self.questioned_at = time.monotonic()
            self.reported_again = False
            # A Host proof must finish before the one it replaces expires. One
            # that has expired already replaces nothing and bounds nothing.
            deadline = self.asked_at + HOST_EVIDENCE_MAX_AGE
            bound = ({"evidence_deadline": deadline} if refresh and asked_at < deadline
                     and host_window_answer(self.provenance) else {})
            answer = resolve_focus(self.resolver, self.repo, surface, self.registry, **bound)
            self.resolved_at = time.monotonic()
            self.resolve_seconds = self.resolved_at - asked_at
            if not self.current(token):
                if self.keyboard_due():
                    self.tell_keyboard()  # Never left to a pass that is not cut short.
                return
            if (refresh and isinstance(answer, dict)
                    and answer.get("transport_refusal") in SPOILED_SCANS
                    and proven_host_window(self.surface, self.provenance, (
                        self.resolved_at + SPOILED_SECONDS + self.resolve_seconds
                        + HOST_GREY_MARGIN_SECONDS - self.asked_at))):
                # Nothing was learnt about the window, and one more look fits
                # in the second of the proof it has, which still stands.
                self.spoiled_at = self.resolved_at
            else:
                self.spoiled_at = None
                if self.judge_proof(answer, asked_at):
                    gone = self.surface
                self.asked_at = asked_at
                if host_window_answer(answer):
                    self.host_at = asked_at
                # Same window, same focus: only a changed answer is a new decision.
                if refresh and answer != self.provenance:
                    self.invalidate_intent()
                    token = self.correlation()
                self.provenance = answer
                self.focus_pending = False
        self.present(token)
        if gone is not None:
            self.host_gone(gone)
        self.check_keyboard()
        self.tell_keyboard()

    # ------------------------------------------------------------ keyboard

    def keyboard_follows(self) -> tuple[bool, str]:
        """Whether the keyboard shows the focused window's answer, or why not."""
        if self.rgb_mode != "focus-trust":
            return False, "rgb-mode-" + self.rgb_mode
        if self.theme != RGB_THEME:
            return False, "theme-not-trust-model"
        if self.state.rgb.degraded:
            return False, "keyboard-state-unsafe"
        if self.covered.session_locked():
            return False, "session-locked"
        if self.keyboard_ok is not True:
            return False, self.keyboard_trouble
        if self.keyboard_doubt:
            return False, self.keyboard_doubt
        # A colour being wanted is not one being shown: the keyboard may still
        # wear the window before, or the operator's own colours.
        network = focus_identity(self.provenance)[0]
        if (self.rgb_owed or self.focus_pending or (
                network not in (None, "host")
                and self.rgb_applied != [self.colours[network]] * 4)):
            return False, "keyboard-behind"
        return True, "focus-trust"

    def check_keyboard(self) -> None:
        """Ask the broker whether there is a keyboard to colour at all.

        Once, and again after each wait while it could not be reached: with no
        colour left to write, nothing else would find out that it is back.
        """
        if (self.keyboard_ok is True or self.rgb_mode != "focus-trust"
                or self.theme != RGB_THEME or self.state.rgb.degraded
                or time.monotonic() < self.rgb_unavailable_until
                # A slow broker must not hold up the end of a Host grey.
                or (self.keyboard_ok is False and self.host_grey_left() is not None)):
            return
        self.see_keyboard(keyboard_zones(nitro(["status"])))

    def see_keyboard(self, live: list[str] | None) -> None:
        """Take in what the broker says the keyboard is set to now.

        That is its setting: whether the light is lit at this moment (it can go
        out by itself when nobody types) is not known here.
        """
        if live is None:
            # What it shows is not known any more: written again once it answers.
            self.rgb_applied = None
            self.keyboard_broken("keyboard-unavailable")
            return
        self.keyboard_ok = True
        self.keyboard_doubt = (
            "keyboard-dark" if int(live[4]) == 0 else
            "keyboard-changed" if self.rgb_applied is not None
            and live[:4] != self.rgb_applied else "")

    def look_again(self) -> None:
        """Read the keyboard again while the shell relies on it.

        Only for a network: the ring goes for nothing else, and a slow broker
        must not hold up the end of a Host grey.
        """
        if (self.keyboard_ok is True and self.rgb_mode == "focus-trust"
                and self.theme == RGB_THEME and not self.state.rgb.degraded
                and focus_identity(self.provenance)[0] not in (None, "host")
                and self.host_grey_left() is None):
            self.see_keyboard(keyboard_zones(nitro(["status"])))

    def keyboard_broken(self, reason: str) -> None:
        self.keyboard_ok, self.keyboard_trouble = False, reason
        self.rgb_unavailable_until = time.monotonic() + self.rgb_backoff()

    def keyboard_due(self) -> bool:
        return time.monotonic() >= self.keyboard_next

    def keyboard_status(self) -> dict[str, Any]:
        """Bind a confirmation to the shell's surface key and the answer it shows."""
        follows, reason = self.keyboard_follows()
        surface = None
        network = machine = ""
        if follows and self.surface:
            focus = question(self.surface)
            surface = [focus[key] for key in ("pid", "app_id", "window_id", "xwayland")]
            network = focus_identity(self.provenance)[0] or ""
            if network and network != "host":
                machine = self.provenance.get("domain", "")
        return {"schema": 2, "follows": follows, "reason": reason, "surface": surface,
                "network": network, "machine": machine}

    def tell_keyboard(self) -> None:
        """Publish changes immediately and renew the record while nothing changes."""
        now, due = time.monotonic(), self.keyboard_due()
        said = self.keyboard_status()
        if said == self.keyboard_said and not due:
            return
        fullscreen = self.surface is not None and self.surface.get("fullscreen") is True
        if self.keyboard_said is not None and (due or (
                fullscreen and said["network"] and said["network"] == self.keyboard_said["network"])):
            # A fullscreen guest can take over the same colour without a
            # write. Check it before letting the new window's ring go.
            self.look_again()
            said = self.keyboard_status()
        # Either watcher can be first. Confirm again inside a new three-second
        # cue in case the shell got its answer just after the first write.
        cue = fullscreen and said != self.keyboard_said and said["network"] not in ("", "host")
        self.keyboard_next = now + (TICK_SECONDS if cue else KEYBOARD_STATUS_SECONDS)
        self.keyboard_said = said
        try:
            self.keyboard_record.save({**said, "written_at": round(time.time(), 3)})
        except (OSError, AccentError):
            # Nothing the shell can read: it keeps the fullscreen ring.
            emit("keyboard-status-unwritten", {})

    def present(self, token: tuple[int, str, int]) -> None:
        if not self.current(token):
            return
        # The border is the painter's: it gets the answer, not the colour, and
        # ages it on its own clock. One answer is handed over once.
        if self.surface is not None:
            answer = (question(self.surface), self.provenance, self.asked_at)
            if answer != self.reported:
                self.reported = answer
                self.borders.report(*answer, self.resolve_seconds)
        if self.borders.thread is None:
            self.borders.step()
        # After the border's turn: a wait that begins there counts here too.
        decided = plan(
            surface=self.surface,
            provenance=self.provenance,
            system_trust=self.system_trust,
            rgb_mode=self.rgb_mode,
            theme=self.theme,
            colours=self.colours,
            host_evidence_age=time.monotonic() - self.asked_at,
            host_waits=self.borders.returns.waits(self.surface),
        )
        if not self.locked_keyboard():
            self.apply_rgb(decided["rgb"], token)

    def shutdown(self) -> None:
        try:
            self.borders.shutdown()
        finally:
            try:
                # Nobody follows the focus any more.
                self.keyboard_record.save(None)
            except (OSError, AccentError):
                pass
            # RGB ownership survives service restarts; only off/theme exit restores it.
            self.state.close()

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
            if restoring or rgb["action"] != "hold":
                self.rgb_owed = False  # It shows what it has to.
            elif self.surface is not None and self.surface.get("window_id"):
                # Nothing is known about this window, so the keyboard still
                # wears what it wore for the one before.
                self.rgb_owed = True
            if rgb["reason"] != "focus-host-window":
                # The same grey now stands for the empty desktop or the host's
                # own claim, or nothing of this service is on the keyboard.
                self.host_grey = None
                if rgb["action"] != "hold":
                    self.grey_covered = None
            return

        self.rgb_owed = True
        now = time.monotonic()

        if now < self.rgb_unavailable_until or now < self.rgb_retry_at:
            return

        parts = keyboard_zones(nitro(["status"]))
        if parts is None:
            # Forgets the colour written last too: going back to its window
            # must reach the broker again, not pass for a colour in place.
            self.see_keyboard(None)
            emit("rgb-unavailable", {})
            return

        if not self.current(token):
            return
        if not restoring and self.state.baseline is None:
            # Save before the first write so a crash cannot recapture trust colours.
            self.state.baseline = parts[:4]
            self.state.rgb.save()
        if not self.current(token):
            return
        if rgb["reason"] == "focus-host-window" and (
                time.monotonic() - self.asked_at >= HOST_EVIDENCE_MAX_AGE
                or self.borders.returns.waits(self.surface)):
            return  # The proof expired meanwhile; the next pass asks again.
        if zones == [self.colours["host"]] * 4:
            # Before the write: one reported failed may have landed, and the
            # check after it already takes in the next report.
            self.grey_shown = True
        # The broker writes before it verifies. Even a missing reply can
        # mean the old colour is gone. Only success fills the cache again.
        self.rgb_applied = None
        answer = nitro(["rgb", parts[4], *zones, "--scope", "runtime"])
        if not self.current(token):
            # Ownership stays journalled, but obsolete results cannot schedule retries.
            return

        if answer is not None and answer.get("ok") is True:
            self.rgb_retry_at = 0.0
            self.rgb_owed = False
            self.rgb_applied = None if restoring else list(zones)
            # As written, at the brightness the operator left it at.
            self.see_keyboard([*zones, parts[4]])
            self.grey_covered = None
            self.grey_shown = not restoring and rgb["identity"] == "host"
            if rgb["reason"] != "focus-host-window":
                self.host_grey = None
            if restoring:
                self.state.baseline = None
                self.state.rgb.save()
            emit("rgb", {"identity": rgb["identity"], "mode": rgb["mode"]})
            return

        if answer is not None and "rate limit" in str(answer.get("error", "")):
            self.rgb_retry_at = now + RGB_RETRY_SECONDS
            return

        self.keyboard_broken("keyboard-unwritable")
        emit("rgb-failed", {"identity": rgb["identity"]})

    def rgb_backoff(self) -> float:
        """Host grey must not wait a minute on a window that is not proven Host.

        Nor may a network's colour on the host's own lock screen.
        """
        if self.lock_retry_after is not None:
            delay = self.lock_retry_after
            self.lock_retry_after = min(2 * delay, LOCK_RETRY_LIMIT_SECONDS)
            return delay
        left = self.host_grey_left()
        if left is None:
            return RGB_UNAVAILABLE_BACKOFF_SECONDS
        # Leave time for the first correction before a possible grey expires.
        return RGB_RETRY_SECONDS if left > 0 else TICK_SECONDS

    def refresh_wait(self) -> float | None:
        """Seconds until the focused surface is due again; None for never."""
        if self.focus_pending:
            return None
        if self.covered.now() and focus_identity(self.provenance)[0] is None:
            # A network's colour is on the keyboard, in sight, or goes back on
            # it as soon as the session is unlocked.
            return None
        now = time.monotonic()
        period = refresh_period(self.surface, self.provenance,
                                None if self.host_at is None else now - self.host_at)
        due = float("inf") if period is None else self.resolved_at + period
        if host_window_answer(self.provenance):
            # A Host proof ages from its request, so its refresh is due from
            # there, and sooner when its border needs a slow one in time.
            due = self.asked_at + min(REFRESH_HOST_SECONDS, self.borders.focus_period)
            if self.spoiled_at is not None:
                due = self.spoiled_at + SPOILED_SECONDS
        if self.reported_again:
            due = min(due, self.questioned_at + REFRESH_HOST_SECONDS)
        return None if due == float("inf") else max(0.0, due - now)

    def pending(self) -> bool:
        return self.focus_pending or self.rgb_retry_at > 0.0

    def wait_seconds(self) -> float:
        """How long the loop may sleep when nothing is reported."""
        timeout = (RGB_RETRY_SECONDS if self.pending() else
                   UNCOVERED_CHECK_SECONDS if self.covered.now() else TICK_SECONDS)
        refresh = self.refresh_wait()
        if refresh is not None:
            timeout = min(timeout, refresh)
        left = self.host_grey_left()
        if left is not None:
            # No sooner than the broker may be asked again.
            blocked = max(self.rgb_unavailable_until, self.rgb_retry_at) - time.monotonic()
            timeout = min(timeout, max(left, blocked, 0.0))
        said = self.keyboard_next - time.monotonic()
        return max(min(timeout, said), 0.0)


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


def run(repo: Path, handed_over: str | None = None) -> int:
    # First: the closest this gets to the moment the interpreter read the file.
    code = OwnCode(Path(__file__).absolute(), repo, handed_over)
    successor: str | None = None
    stopped = False
    # "Show networks" before there is anything to show is no reason to end.
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hyperlab"
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

    actuator = Actuator(repo, config_dir, runtime_dir / "hyperlab/surface-provenance.json")
    signal.signal(signal.SIGUSR1, lambda _signum, _frame: actuator.borders.press())
    processes: list[subprocess.Popen[bytes]] = []
    selector = selectors.DefaultSelector()

    def stop(_signum: int, _frame: Any) -> None:
        nonlocal stopped
        stopped = True
        # A handover is already stopping this process: cutting its cleanup
        # short would leave borders behind. It ends there instead.
        if successor is None:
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
        selector.register(actuator.borders.told_read, selectors.EVENT_READ)
        if actuator.borders.supported:
            actuator.borders.worker = AnswerWorker(repo, actuator.registry)
            actuator.borders.start()
        while successor is None:
            selector.select(min(actuator.wait_seconds(), code.wait_seconds()))
            # apply drains all queued focus lines before resolving or retrying.
            actuator.apply()
            # Between two passes no decision is half carried out.
            successor = code.poll()
        emit("code-update", {"source": successor[:12]})
        actuator.release_focus_colour()
    except SourceEnded:
        emit("source-ended", {})
        return 1
    except KeyboardInterrupt:
        return 1 if actuator.borders.failed else 0
    finally:
        # A press from now on would write to the painter's wake pipe after
        # shutdown closed it.
        signal.signal(signal.SIGUSR1, signal.SIG_IGN)
        code.stop_check()
        try:
            actuator.shutdown()
        finally:
            selector.close()
            for process in processes:
                if process.poll() is None:
                    process.terminate()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
            if successor is None:
                signal.signal(signal.SIGUSR1, signal.SIG_DFL)
            # Else it stays ignored, across the exec too, until the new code
            # listens: the key pressed meanwhile would end the process.
    if stopped:
        return 1 if actuator.borders.failed else 0
    # The same stop as any other, then the new file in this very process:
    # systemd goes on supervising it, and the receipts on disk are its start.
    reap_children([*processes, actuator.borders.ended])
    try:
        os.execv(sys.executable, code.argv(successor))
    except OSError:
        return 1  # The unit's restart policy starts the launcher again.


def checked_digest(value: str) -> str:
    if SHA256.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("not a SHA-256 digest")
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate")
    runner = sub.add_parser("run")
    # Only the service says this, to the file it replaces itself with.
    runner.add_argument("--handed-over", type=checked_digest, help=argparse.SUPPRESS)

    answers = sub.add_parser("answers")
    answers.add_argument("--registry", type=Path, required=True)

    one = sub.add_parser("plan")
    one.add_argument("--surface-json", required=True)
    one.add_argument("--provenance-json", required=True)
    one.add_argument("--trust-json", required=True)
    one.add_argument("--rgb-mode", required=True)
    one.add_argument("--theme", required=True)

    args = parser.parse_args()

    try:
        if args.command == "answers":
            return serve_answers(args.repo, args.registry)  # It paints nothing.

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

        return run(args.repo, args.handed_over)
    except (AccentError, json.JSONDecodeError, OSError) as exc:
        print(f"HyperLab focus accent: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
