#!/usr/bin/env python3
"""Contract for focus provenance accents and trust-following keyboard RGB.

Pins that the accent and RGB only mirror existing authority -- the surface
provenance resolver, the host trust claim and the rendered trust-model map --
and never originate an identity:

  * under trust-model every window's border keeps the colour of its own
    answer, whether it has focus or not, and moving focus writes no border;
    a window without an identity shows Unknown, never another colour; Sway
    reports unsupported instead of recolouring whatever is focused;
  * a Host border stands for a proof less than one second old, as the Host
    keyboard does;
  * a closed window leaves no receipt, and a restart or another theme gives
    every border back to the theme;
  * keyboard RGB defaults to off, follows the host claim or the focused
    surface only when chosen, only under the trust-model theme, with runtime
    scope and the operator's brightness;
  * in focus-trust a window proven Host on evidence under one second old
    sets the keyboard to the Host colour, like the empty desktop, and that
    grey is never held for a window without the proof;
  * anything that is not a validated identity holds, except in focus-trust
    a consistent answer for a window nobody registered (unverified, or
    managed-looking without a registration), which restores the operator's
    saved zones;
  * a VFIO guest's console is presented as an emulated recovery display.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import os
import random
import re
import select
import stat
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import yaml

import surface_provenance_contract as provenance_fixture


ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/focus_accent.py"
RENDER = ROOT / "tools/theme_render.py"
MAP = ROOT / "themes/trust-model/rendered/hyperlab-rgb-map.json"
FILES = ROOT / "roles/host_desktop_common/files"
QML = FILES / "quickshell/hyperlab"
ADAPTER = FILES / "privatestack-compositor-adapter.sh"
BRIDGE = FILES / "privatestack-focus-accent.sh"
UNIT = FILES / "hyperlab-focus-accent.service"
TASKS = ROOT / "roles/host_desktop_common/tasks/main.yml"
THEME = ROOT / "roles/host_desktop_sway/files/privatestack-theme.sh"
SHELL_ACTIONS = FILES / "privatestack-shell-actions.py"
MACHINE_ACTIONS = FILES / "privatestack-machine-actions.py"
GROUP_VARS = ROOT / "group_vars/all/host-desktop.yml"
HYPRLAND = ROOT / "roles/host_desktop_hyprland/templates/hyprland.lua.j2"

HOST_TRUST_UNCLAIMED = {"known": True, "claimed": False, "identity": None,
                        "level": None, "class": "ok"}
HOST_TRUST_DEV = {"known": True, "claimed": True, "identity": "dev",
                  "level": 2, "class": "warn"}


# What the installed palette gives a window nobody painted, focused and not,
# and the tone of a window whose provenance is Unknown.
THEME_BORDER = ("#d0d7deff", "#232d3aff")
UNKNOWN_BORDER = "#f0f6fc"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"HyperLab focus provenance accent contract: {message}")


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if hasattr(module, "Covered"):
        # Whether this host is locked while the checks run is none of their
        # business: check_covered_facts() reads fixtures with the real class.
        module.RealCovered, module.Covered = module.Covered, Screen
    return module


class Screen:
    """The windows are in sight, until a check says otherwise."""

    value = False  # Covered by panels that are off, or by the locker.
    locker_runs = False

    def now(self) -> bool:
        return self.value or self.locker_runs

    def again(self) -> bool:
        return self.now()

    def session_locked(self) -> bool:
        return self.locker_runs


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def provenance(trust, resolved=True):
    return {"resolved": resolved, "trust": trust,
            "guest_metadata_authoritative": False}


def set_border(accent, window: str, colour: str, inactive: str | None = None) -> list[str]:
    """The adapter call that gives one window its own colour.

    Its two states take it while the networks are shown; the focused window
    alone wears it otherwise, with the theme's neutral for when it loses focus.
    """
    return [accent.ADAPTER, "focus-accent-set", window, colour, window[2:],
            *(() if inactive is None else (inactive,))]


def theme_border(accent, window: str) -> list[str]:
    """The adapter call that gives one window the theme's border back."""
    return [accent.ADAPTER, "focus-accent-clear", window, THEME_BORDER[0], window[2:],
            THEME_BORDER[1]]


def check_mapping(accent) -> dict[str, str]:
    colours = accent.load_trust_map(MAP)
    canonical = load(RENDER, "theme_render_for_accent").EXPECTED_TRUST_COLORS

    require(
        {k: "#" + v for k, v in colours.items()} == canonical,
        "accent colours are not the canonical trust colours",
    )

    good = json.loads(text(MAP))

    for label, mutate in (
        ("non-uniform zones", lambda d: d["identities"]["dev"]["zones"].__setitem__(0, "ffffff")),
        ("missing identity", lambda d: d["identities"].pop("lab")),
        ("unreviewed provider", lambda d: d.__setitem__("provider", "openrgb")),
        ("wrong theme", lambda d: d.__setitem__("theme", "green")),
        ("bad hex", lambda d: d["identities"]["host"].__setitem__("zones", ["XYZ"] * 4)),
    ):
        document = json.loads(json.dumps(good))
        mutate(document)

        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "map.json"
            path.write_text(json.dumps(document), encoding="utf-8")

            try:
                accent.load_trust_map(path)
            except accent.AccentError:
                continue

        require(False, f"a tampered trust map was accepted: {label}")

    return colours


def check_plan(accent, colours) -> None:
    def plan(prov, trust=HOST_TRUST_UNCLAIMED, mode="off", theme="trust-model",
             app_id="foot"):
        return accent.plan(
            surface={"pid": 7, "app_id": app_id, "window_id": "0xabc"},
            provenance=prov, system_trust=trust, rgb_mode=mode, theme=theme,
            colours=colours,
        )

    host = plan(provenance("host"))
    require(host["accent"] == {"window_id": "0xabc", "identity": "host",
                               "state": "resolved", "color": "#8b949e"},
            "a host-native surface did not get the HOST accent")

    dev = plan(provenance("dev"), app_id="totally-host")
    require(dev["accent"]["color"] == "#5b8cff",
            "a resolved DEV surface did not get the DEV accent")

    for prov, state in ((provenance(None, resolved=False), "unresolved"),
                        (None, "unavailable"),
                        ({"resolved": True, "trust": "dev",
                          "guest_metadata_authoritative": True}, "unavailable"),
                        (provenance("unclassified"), "unavailable")):
        decided = plan(prov, app_id="dev")
        require(decided["accent"]["color"] is None
                and decided["accent"]["state"] == state,
                f"a surface without a resolved identity got a colour ({state})")

    # RGB: off is the default and holds.
    require(plan(provenance("dev"))["rgb"]["action"] == "hold"
            and accent.DEFAULT_RGB_MODE == "off",
            "keyboard RGB is driven by default")

    require(plan(provenance("dev"), mode="focus-trust", theme="green")
            ["rgb"]["reason"] == "theme-not-trust-model",
            "keyboard RGB was driven outside the trust-model theme")

    focus = plan(provenance("dev"), trust=HOST_TRUST_UNCLAIMED, mode="focus-trust")
    require(focus["rgb"] == {"mode": "focus-trust", "action": "set",
                             "identity": "dev", "zones": ["5b8cff"] * 4,
                             "reason": "focus-trust"},
            "focus-trust did not follow the focused surface")

    require(plan(provenance(None, resolved=False), mode="focus-trust")
            ["rgb"]["action"] == "hold",
            "focus-trust coloured an unresolved surface")

    system = plan(provenance("lab"), trust=HOST_TRUST_DEV, mode="system-trust")
    require(system["rgb"]["identity"] == "dev",
            "system-trust did not follow the host claim")

    require(plan(provenance("lab"), trust=HOST_TRUST_UNCLAIMED,
                 mode="system-trust")["rgb"]["identity"] == "host",
            "an unclaimed GPU did not present HOST")

    for trust in (
        {**HOST_TRUST_DEV, "level": 3},
        {**HOST_TRUST_DEV, "identity": "services", "level": None},
        {**HOST_TRUST_DEV, "identity": "host", "level": None},
        {**HOST_TRUST_DEV, "known": False},
        {**HOST_TRUST_DEV, "class": "error"},
        {**HOST_TRUST_UNCLAIMED, "identity": "dev"},
        None,
    ):
        require(plan(provenance("dev"), trust=trust, mode="system-trust")
                ["rgb"]["action"] == "hold",
                f"system-trust accepted an invalid claim: {trust}")


def check_unverified_windows(accent, colours) -> None:
    """Real resolver answers for windows nobody registered.

    The consumer gives such a window the Unknown border and no focus-trust
    colour, restoring the operator's zones instead; the window that had focus
    before keeps its own colour; system-trust keeps its own meaning (the host
    claim). These windows' processes cannot be found, so
    none of them is a host window; only the empty desktop keeps HOST here.
    """
    resolver = accent.load_resolver(ROOT)
    windows = (
        {"pid": 71001, "app_id": "foot", "window_id": "0x2"},
        {"pid": 71002, "app_id": "virt-manager", "window_id": "0x3"},
        {"pid": 71003, "app_id": "spicy", "window_id": "0x4"},
        {"pid": 71004, "app_id": "org.example.unfamiliar-viewer", "window_id": "0x5"},
        {"pid": 71005, "app_id": "hyperlab-managed-ssh-dev", "window_id": "0x6"},
        {"pid": None, "app_id": "foot", "window_id": "0x7"},
    )

    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        repo = root / "repo"
        (repo / "vm-specs").mkdir(parents=True)
        # The registry's directory is the private runtime directory; the
        # registry file itself stays absent: nothing is registered.
        registry = root / "runtime" / "absent-registry.json"

        answers = []
        for surface in windows:
            answer = accent.resolve_focus(resolver, repo, surface, registry)
            require(isinstance(answer, dict)
                    and answer.get("resolved") is False and answer.get("trust") is None
                    and answer.get("surface_class") == "unverified-window",
                    f"the resolver did not call {surface['app_id']} unverified: {answer}")
            answers.append((surface, answer))
        desktop = accent.resolve_focus(resolver, repo, {"pid": None, "app_id": "",
                                                        "window_id": ""}, registry)
        require(isinstance(desktop, dict) and desktop.get("trust") == "host",
                f"the empty desktop is not HOST: {desktop}")

        for surface, answer in answers:
            for mode in accent.RGB_MODES:
                decided = accent.plan(surface=surface, provenance=answer,
                                      system_trust=HOST_TRUST_DEV, rgb_mode=mode,
                                      theme="trust-model", colours=colours)
                require(decided["accent"]["identity"] is None
                        and decided["accent"]["color"] is None
                        and decided["accent"]["state"] == "unresolved",
                        f"{surface['app_id']} got an accent in {mode}: {decided['accent']}")
                if mode == "focus-trust":
                    require(decided["rgb"] == {"mode": "focus-trust", "action": "restore",
                                               "identity": None, "zones": None,
                                               "reason": "focus-unverified-window"},
                            f"focus-trust did not plan the operator's colours for "
                            f"{surface['app_id']}: {decided['rgb']}")
                if mode == "system-trust":
                    require(decided["rgb"]["action"] == "set"
                            and decided["rgb"]["identity"] == "dev",
                            "system-trust stopped following the host claim")

        require(accent.plan(surface={"pid": None, "app_id": "", "window_id": ""},
                            provenance=desktop, system_trust=HOST_TRUST_UNCLAIMED,
                            rgb_mode="focus-trust", theme="trust-model",
                            colours=colours)["rgb"]["identity"] == "host",
                "focus-trust lost HOST on the empty desktop")

        # A managed-looking window nobody registered names no domain either:
        # with or without a PID, the operator's colours come back.
        managed_answers = []
        for surface, reason in (
            ({"pid": 71010, "app_id": "looking-glass-client", "window_id": "0x9"},
             "managed-surface-not-registered"),
            ({"pid": None, "app_id": "remote-viewer", "window_id": "0xa"},
             "managed-surface-without-pid"),
        ):
            answer = accent.resolve_focus(resolver, repo, surface, registry)
            require(isinstance(answer, dict) and answer.get("resolved") is False
                    and answer.get("trust") is None
                    and answer.get("surface_class") == "managed-unresolved"
                    and answer.get("reason") == reason,
                    f"the resolver did not call {surface['app_id']} {reason}: {answer}")
            decided = accent.plan(surface=surface, provenance=answer,
                                  system_trust=HOST_TRUST_DEV, rgb_mode="focus-trust",
                                  theme="trust-model", colours=colours)
            require(decided["accent"]["color"] is None
                    and decided["rgb"] == {"mode": "focus-trust", "action": "restore",
                                           "identity": None, "zones": None,
                                           "reason": "focus-managed-surface-unregistered"},
                    f"focus-trust did not plan the operator's colours for {reason}: "
                    f"{decided['rgb']}")
            managed_answers.append((surface, answer))
        managed = managed_answers[0][1]

        # A registered process that fails verification, and any answer whose
        # fields disagree, hold: only a consistent answer for a window nobody
        # registered restores.
        for prov in ({**managed, "reason": "registered-pid-start-time-mismatch"},
                     {**managed, "reason": "registered-domain-spec-drift"},
                     {**managed, "reason": "unregistered-window"},
                     {**managed, "trust": "dev"},
                     {**managed, "guest_metadata_authoritative": True},
                     {**answers[0][1], "trust": "dev"},
                     {**answers[0][1], "resolved": None},
                     {**answers[0][1], "surface_class": "managed-unresolved"},
                     {**answers[0][1], "reason": "managed-surface-not-registered"},
                     {**answers[0][1], "guest_metadata_authoritative": True}):
            held = accent.plan(surface=answers[0][0], provenance=prov,
                               system_trust=HOST_TRUST_DEV, rgb_mode="focus-trust",
                               theme="trust-model", colours=colours)["rgb"]
            require(held["action"] == "hold" and held["identity"] is None,
                    f"focus-trust did not hold for {prov}: {held}")

        # The actuator: a DEV window has its border and the keyboard; each
        # unverified or unregistered managed-looking window wears Unknown,
        # leaves the DEV border alone and gives the keyboard back the
        # operator's saved colours.
        calls: list[list[str]] = []
        borders: dict[str, str] = {}

        class Result:
            def __init__(self, code):
                self.returncode = code
                self.stdout = ""

        def run_command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            calls.append(argv)
            borders[argv[2]] = argv[3]
            return Result(0)

        def nitro(argv):
            calls.append(["nitro", *argv])
            if argv[0] == "status":
                return {"ok": True, "status": {
                    "capabilities": {"per_zone": True},
                    "runtime": {"per_zone": "fff00f,ff00ff,fff00f,ff00ff,37"}}}
            return {"ok": True}

        config = root / "config"
        config.mkdir()
        (config / "theme").write_text("trust-model\n", encoding="utf-8")
        (config / "rgb-mode").write_text("focus-trust\n", encoding="utf-8")
        with patch.object(accent, "run_command", run_command), \
                patch.object(accent, "nitro", nitro):
            actuator = accent.Actuator(ROOT, config, registry, root / "state")
            actuator.read_settings()
            for surface, answer in answers + managed_answers:
                actuator.surface = {"pid": 70001, "app_id": "looking-glass-client",
                                    "window_id": "0x1"}
                actuator.provenance = provenance("dev")
                actuator.apply()
                # Each DEV focus writes DEV over the operator's colours.
                dev_write = ["nitro", "rgb", "37", *[colours["dev"]] * 4, "--scope", "runtime"]
                require(borders.get("0x1") == "#" + colours["dev"]
                        and "0x1" in actuator.state.painted
                        and actuator.rgb_applied == [colours["dev"]] * 4
                        and calls[-1] == dev_write
                        and actuator.state.baseline == ["fff00f", "ff00ff", "fff00f", "ff00ff"],
                        f"the DEV window did not own its border and the keyboard: {calls[-3:]}")
                before = len(calls)
                actuator.surface = dict(surface)
                actuator.provenance = answer
                actuator.apply()
                made = calls[before:]
                require([c for c in made if c[0] != "nitro"]
                        == [set_border(accent, surface["window_id"], UNKNOWN_BORDER,
                                       THEME_BORDER[1]), theme_border(accent, "0x1")],
                        f"{surface['app_id']}: the consumer did not just give this window the "
                        f"Unknown border and the other one the theme's: {made}")
                require(borders["0x1"] == THEME_BORDER[0],
                        f"{surface['app_id']}: the DEV window kept its colour without the focus")
                writes = [c for c in made if c[:2] == ["nitro", "rgb"]]
                require(writes == [["nitro", "rgb", "37", "fff00f", "ff00ff", "fff00f",
                                    "ff00ff", "--scope", "runtime"]]
                        and actuator.rgb_applied is None and actuator.state.baseline is None,
                        f"{surface['app_id']}: the keyboard kept a trust colour instead of "
                        f"the operator's saved colours: {writes}")


def live_fixture(argv):
    if argv[1] == "window-identities-json":
        return subprocess.CompletedProcess(argv, 0, json.dumps({"windows": [
            {"window_id": hex(i), "stable_id": format(i, "x")} for i in range(1, 256)]}))
    return None


def check_actuator(accent) -> None:
    calls: list[list[str]] = []
    replies: dict[str, object] = {}

    class Result:
        def __init__(self, code):
            self.returncode = code
            self.stdout = ""

    def run_command(argv):
        snapshot = live_fixture(argv)
        if snapshot is not None:
            return snapshot
        calls.append(argv)
        return Result(replies.get("adapter", 0))

    def nitro(argv):
        calls.append(["nitro", *argv])
        if argv[0] == "status":
            return replies.get("status")
        return replies.get("rgb", {"ok": True})

    accent.run_command = run_command
    accent.nitro = nitro

    with tempfile.TemporaryDirectory() as name:
        config = Path(name)
        actuator = accent.Actuator(ROOT, config, config / "runtime/none.json", config / "state")
        (config / "theme").write_text("trust-model")
        actuator.read_settings()

        def focus(window, prov):
            actuator.surface = {"pid": 7, "app_id": "x", "window_id": window}
            actuator.provenance = prov
            actuator.apply()

        focus("0x1", provenance("dev"))
        require(calls == [set_border(accent, "0x1", "#5b8cff", THEME_BORDER[1])],
                "the border colour was not bound to the resolved window")

        before = len(calls)
        focus("0x1", provenance("dev"))
        require(len(calls) == before, "an unchanged accent was re-applied")

        focus("0x1", provenance(None, resolved=False))
        require(calls[before:] == [set_border(accent, "0x1", UNKNOWN_BORDER, THEME_BORDER[1])],
                "a window that lost provenance kept its trust colour")

        before = len(calls)
        focus("0x2", None)
        require(calls[before:] == [set_border(accent, "0x2", UNKNOWN_BORDER, THEME_BORDER[1]),
                                   theme_border(accent, "0x1")],
                "a window without an answer does not wear Unknown, or the one before kept "
                "its colour")

        require(not any(c[0] == "nitro" for c in calls),
                "keyboard RGB was driven with the mode off")

        # Sway: unsupported is remembered, never retried as a global colour.
        replies["adapter"] = accent.ACCENT_UNSUPPORTED_EXIT
        focus("0x3", provenance("clean"))
        replies["adapter"] = 0
        before = len(calls)
        focus("0x4", provenance("lab"))
        require(not actuator.borders.supported and len(calls) == before,
                "an unsupported compositor kept receiving accents")

        # RGB, focus-trust, trust-model theme, brightness preserved.
        (config / "rgb-mode").write_text("focus-trust\n", encoding="utf-8")
        (config / "theme").write_text("trust-model\n", encoding="utf-8")
        require(actuator.read_settings(), "a mode change was not observed")
        replies["status"] = {"ok": True, "status": {
            "capabilities": {"per_zone": True},
            "runtime": {"per_zone": "fff00f,ff00ff,fff00f,ff00ff,37"}}}
        focus("0x5", provenance("dev"))
        require(calls[-1] == ["nitro", "rgb", "37", *["5b8cff"] * 4,
                              "--scope", "runtime"],
                "RGB did not keep brightness or used a persistent scope")

        before = len(calls)
        focus("0x6", provenance("dev"))
        require(len(calls) == before, "an unchanged RGB identity was rewritten")

        focus("0x7", provenance(None, resolved=False))
        require(len(calls) == before, "RGB followed an unresolved surface")

        replies["rgb"] = {"ok": False, "error": "RGB rate limit active"}
        focus("0x8", provenance("clean"))
        require(actuator.pending(), "a rate-limited write was not retried")

        actuator.rgb_retry_at = 0.0
        replies["status"] = {"ok": False, "error": "no socket"}
        before = len(calls)
        focus("0x9", provenance("lab"))
        after = len(calls)
        focus("0xa", provenance("lab"))
        require(after == before + 1 and len(calls) == after,
                "unavailable RGB was not backed off")


def check_sessions(accent) -> None:
    """Exercise writes against a live-state fake, including process replacement."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config"
        config.mkdir()
        (config / "theme").write_text("trust-model")
        registry = root / "runtime" / "surface-provenance.json"
        calls = []
        owned = {}
        manual = ["112233", "445566", "778899", "aabbcc"]
        live = [*manual, "37"]
        limited = False
        unavailable = False
        write_failed = False
        closed = None

        def command(argv):
            nonlocal closed
            if argv[1] == "window-identities-json":
                return subprocess.CompletedProcess(argv, 0, json.dumps({"windows": [
                    {"window_id": w, "stable_id": w[2:]} for w in ("0xa", "0xb", "0xc")
                    if w != closed]}))
            calls.append(argv)
            if write_failed:
                return type("Result", (), {"returncode": 1})()
            require(argv[2] != closed, "a closed window got a border")
            if argv[1] == "focus-accent-clear":
                require((argv[3], argv[5]) == THEME_BORDER, f"not the theme's border: {argv}")
                owned.pop(argv[2], None)
            else:
                owned[argv[2]] = argv[3]
            return type("Result", (), {"returncode": 0})()

        def nitro(argv):
            calls.append(["nitro", *argv])
            if unavailable:
                return None
            if argv[0] == "status":
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                        "runtime": {"per_zone": ",".join(live)}}}
            require(argv[-2:] == ["--scope", "runtime"], "non-runtime RGB write")
            if limited:
                return {"ok": False, "error": "rate limit"}
            live[:] = [*argv[2:6], argv[1]]
            return {"ok": True}

        def settings(mode, theme="trust-model"):
            (config / "rgb-mode").write_text(mode)
            (config / "theme").write_text(theme)
            actuator.read_settings()

        def focus(window, identity):
            actuator.surface = {"window_id": window}
            actuator.provenance = provenance(identity) if identity else None
            actuator.apply()

        with patch.object(accent, "run_command", command), patch.object(accent, "nitro", nitro):
            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            focus("0xa", "dev")
            before = len(calls)
            focus("0xb", "host")
            require(calls[before:] == [set_border(accent, "0xb", "#8b949e", THEME_BORDER[1]),
                                       theme_border(accent, "0xa")],
                    f"DEV -> HOST did not move the colour with the focus: {calls[before:]}")
            before = len(calls)
            focus("0xa", "dev")
            focus("0xb", "host")
            require(len(calls) == before + 4 and owned == {"0xb": "#8b949e"},
                    f"moving the focus back and forth left {owned}")
            focus("0xb", "dev")
            require(owned == {"0xb": "#5b8cff"}, "same-window identity did not update")
            # A refused write is not taken for done, and is not repeated at once.
            write_failed, before = True, len(calls)
            for _ in range(4):
                focus("0xc", "clean")
            write_failed = False
            require("0xc" not in owned and len(calls) == before + 2
                    and "0xc" in actuator.state.painted,
                    "a refused border write was repeated at once, or left no receipt")
            actuator.borders.rows["0xc"].retry_at = 0.0
            actuator.apply()
            require(owned["0xc"] == "#72f2a5", "a refused border write was never tried again")
            for prov in (None, provenance(None, False), {"resolved": True, "trust": "bad"}):
                focus("0xa", "dev")
                actuator.provenance = prov
                actuator.apply()
                require(owned["0xa"] == UNKNOWN_BORDER,
                        "invalid/unavailable provenance retained a trust colour")
            focus("0xa", "dev")
            focus("", "host")
            require("0xa" not in owned,
                    "a window kept its colour when the empty desktop took the focus")
            # A window is closed by the compositor: its receipt goes with the
            # next list of windows, and nothing is written to it again.
            closed = "0xa"
            owned.pop("0xa", None)
            actuator.borders.on_windows(json.dumps({"windows": [
                {"window_id": w, "stable_id": w[2:], "pid": None, "app_id": "", "visible": True}
                for w in ("0xb", "0xc")]}))
            require(set(actuator.state.receipts) == {"0xb", "0xc"}
                    and actuator.state.painted <= {"0xb", "0xc"}
                    and set(json.loads(actuator.state.path.read_text())["receipts"])
                    == {"0xb", "0xc"}, "a closed window kept its receipt")
            closed = None
            actuator.shutdown()
            require(not owned and not actuator.state.painted, "shutdown left a border painted")

            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            focus("0xa", "dev")
            focus("0xb", "services")
            focus("0xc", None)
            require(owned == {"0xc": UNKNOWN_BORDER},
                    f"the windows before the crash wear {owned}")
            actuator.state.close()  # Simulate crash: do not invoke shutdown.
            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            require(not owned and not actuator.state.painted,
                    f"restart did not give every border back to the theme: {owned}")
            settings("focus-trust")
            focus("0xa", "dev")
            require(live[:4] == ["5b8cff"] * 4 and actuator.state.baseline == manual,
                    "operator baseline not captured before trust write")
            state_path = actuator.state.path
            require(stat.S_IMODE(state_path.stat().st_mode) == 0o600
                    and stat.S_IMODE(state_path.parent.stat().st_mode) == 0o700,
                    "runtime modes unsafe")
            saved = json.loads(state_path.read_text())
            require(set(saved) == {"schema", "backend", "instance", "painted", "receipts"},
                    "state contains provenance authority")
            focus("0xb", "host")
            require(actuator.state.baseline == manual, "baseline was recaptured")
            before = live[:]
            focus("0xb", None)
            require(live == before, "unresolved focus did not HOLD")
            actuator.shutdown()
            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            actuator.read_settings()
            focus("0xa", "dev")
            require(actuator.state.baseline == manual, "restart captured managed colours")
            live[4] = "81"
            settings("off")
            actuator.apply()
            require(live == [*manual, "81"] and actuator.state.baseline is None,
                    "off did not restore baseline with live brightness")
            before = len(calls)
            actuator.apply()
            require(len(calls) == before, "off with no baseline wrote RGB")

            settings("system-trust")
            actuator.system_trust = HOST_TRUST_DEV
            actuator.apply()
            settings("system-trust", "green")
            actuator.apply()
            require(live[:4] == manual and actuator.state.baseline is None,
                    "theme exit did not restore operator zones")

            settings("focus-trust")
            focus("0xa", "dev")
            actuator.shutdown()
            (config / "rgb-mode").write_text("off")
            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            actuator.read_settings()
            actuator.apply()
            require(live[:4] == manual and actuator.state.baseline is None,
                    "restart in off did not restore pre-management baseline")

            settings("focus-trust")
            limited = True
            focus("0xa", "dev")
            focus("0xb", "host")
            limited = False
            actuator.rgb_retry_at = 0
            actuator.apply()
            require(live[:4] == ["8b949e"] * 4, "stale retry overwrote newer HOST")
            settings("off")
            unavailable = True
            actuator.apply()
            require(actuator.state.baseline == manual, "failed restore lost ownership")
            unavailable = False
            actuator.rgb_unavailable_until = 0
            actuator.apply()
            require(live[:4] == manual, "restore did not recover from unavailable Nitro")
            actuator.shutdown()



def check_generations(accent) -> None:
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config"
        config.mkdir()
        (config / "rgb-mode").write_text("focus-trust")
        (config / "theme").write_text("trust-model")
        writes = []
        manual = ["123456", "234567", "345678", "456789"]
        live = [*manual, "42"]
        limited = False
        status_hook = None

        def command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            writes.append((actuator.focus_generation, "border", argv))
            return type("Result", (), {"returncode": 0})()

        def nitro(argv):
            nonlocal status_hook
            if argv[0] == "status":
                if status_hook:
                    hook, status_hook = status_hook, None
                    hook()
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                        "runtime": {"per_zone": ",".join(live)}}}
            writes.append((actuator.focus_generation, "rgb", argv))
            if limited:
                return {"ok": False, "error": "rate limit"}
            live[:] = [*argv[2:6], argv[1]]
            return {"ok": True}

        def resolve(_resolver, _repo, surface, _registry):
            return provenance("dev" if surface["pid"] == 1 else "host")

        def event(pid):
            return json.dumps({"pid": pid, "window_id": "0xa" if pid == 1 else "0xb"})

        def zones_since(index):
            return [argv[2:6] for _, kind, argv in writes[index:] if kind == "rgb"]

        with patch.object(accent, "run_command", command), \
             patch.object(accent, "nitro", nitro), \
             patch.object(accent, "resolve_focus", resolve):
            actuator = accent.Actuator(ROOT, config, root / "runtime" / "registry.json", config / "state")
            actuator.read_settings()
            limited = True
            actuator.on_focus(event(1))
            actuator.apply()
            require(actuator.rgb_retry_at > 0, "DEV retry not scheduled")
            actuator.on_focus(event(2))
            require(actuator.focus_generation == 2 and actuator.rgb_retry_at == 0
                    and actuator.provenance is None, "new focus did not invalidate immediately")
            index = len(writes)
            limited = False
            actuator.apply()
            actuator.apply()
            require(zones_since(index) == [["8b949e"] * 4], "stale DEV retry after HOST")

            # Real pipes: both focus lines are readable before apply. No sleeps.
            fr, fw = os.pipe()
            tr, tw = os.pipe()
            with os.fdopen(fr, "rb", buffering=0) as focus_stream, \
                 os.fdopen(tr, "rb", buffering=0) as trust_stream:
                pump = accent.InputPump([(focus_stream, actuator.on_focus),
                                         (trust_stream, actuator.on_trust)], actuator)
                actuator.refresh_inputs = pump.drain
                index = len(writes)
                generation = actuator.focus_generation
                os.write(fw, (event(1) + "\n" + event(2) + "\n").encode())
                actuator.apply()
                require(actuator.focus_generation == generation + 2,
                        "queued focus lines were hidden by buffering")
                require(all(argv[3] != "#5b8cff" for _, kind, argv in writes[index:]
                            if kind == "border" and argv[2] != "0xa") and ["5b8cff"] * 4 not in zones_since(index),
                        "queued stale DEV presentation escaped")
                index = len(writes)
                os.write(fw, (event(1) + "\n" + event(2) + "\n" + event(1) + "\n").encode())
                actuator.apply()
                require(zones_since(index) == [["5b8cff"] * 4]
                        and all(gen == actuator.focus_generation for gen, kind, argv in writes[index:]
                                if kind == "rgb" or argv[1] == "focus-accent-set"),
                        "DEV/HOST/DEV applied an obsolete generation")

                # New focus arrives during a blocking Nitro status call.
                actuator.rgb_applied = None
                status_hook = lambda: os.write(fw, (event(2) + "\n").encode())
                index = len(writes)
                actuator.apply()
                require(not zones_since(index), "old intent wrote after status observed newer focus")
                actuator.apply()
                require(zones_since(index) == [["8b949e"] * 4], "current HOST did not converge")

                # A resolver result for A cannot be installed after B arrives.
                def delayed(*args):
                    os.write(fw, (event(2) + "\n").encode())
                    return provenance("dev")

                actuator.on_focus(event(1))
                index = len(writes)
                with patch.object(accent, "resolve_focus", delayed):
                    actuator.apply()
                require(actuator.provenance is None and not zones_since(index),
                        "A resolver result accepted for B")
                actuator.apply()
                require(actuator.provenance["trust"] == "host", "B resolution lost")
                old_token = actuator.correlation()
                old_plan = accent.plan(surface=actuator.surface, provenance=actuator.provenance,
                                       system_trust=None, rgb_mode="focus-trust",
                                       theme="trust-model", colours=actuator.colours)
                actuator.on_focus(event(1))
                index = len(writes)
                actuator.apply_rgb(old_plan["rgb"], old_token)
                require(len(writes) == index, "old window/token could mutate current focus")
                # The painter is told nothing about a window an obsolete token names.
                with patch.object(actuator.borders, "report") as told, \
                        patch.object(actuator, "current", lambda token: False):
                    actuator.present(old_token)
                require(not told.called and len(writes) == index,
                        "an obsolete presentation reached the painter")
                actuator.refresh_inputs = actuator.read_settings
            os.close(fw)
            os.close(tw)

            # Mode/theme exit must restore, even with an old rate-limited request.
            for path, value in (("rgb-mode", "off"), ("theme", "green")):
                (config / "rgb-mode").write_text("focus-trust")
                (config / "theme").write_text("trust-model")
                actuator.read_settings()
                actuator.on_focus(event(1))
                limited = True
                actuator.apply()
                require(actuator.rgb_retry_at > 0, "expected pending retry")
                (config / path).write_text(value)
                index = len(writes)
                limited = False
                actuator.apply()
                actuator.apply()
                require(zones_since(index) == [manual] and actuator.state.baseline is None,
                        "stale DEV overwrote operator restore")

            (config / "theme").write_text("trust-model")
            (config / "rgb-mode").write_text("system-trust")
            actuator.on_trust(json.dumps(HOST_TRUST_DEV))
            limited = True
            actuator.apply()
            require(actuator.rgb_retry_at > 0, "system retry not scheduled")
            actuator.on_trust(json.dumps(HOST_TRUST_UNCLAIMED))
            index = len(writes)
            limited = False
            actuator.apply()
            require(zones_since(index) == [["8b949e"] * 4], "stale system trust retry")
            actuator.shutdown()


def check_x11_flag(accent) -> None:
    """The resolver hears X11 unless the compositor snapshot said otherwise."""
    asked: list[dict] = []

    class Resolver:
        @staticmethod
        def optional_registry(path):
            return {"version": 1, "entries": []}

        @staticmethod
        def resolve(*, repo, surface, registry, proc_root):
            asked.append(surface)
            return {}

    for focus, expected in (({"pid": 7, "xwayland": False}, False),
                            ({"pid": 7, "xwayland": True}, True),
                            ({"pid": 7}, True),
                            ({"pid": 7, "xwayland": 0}, True)):
        asked.clear()
        accent.resolve_focus(Resolver, ROOT, {"app_id": "foot", "window_id": "0x7", **focus},
                             Path("/nonexistent"))
        require(len(asked) == 1 and asked[0].get("xwayland") is expected
                and set(asked[0]) == {"pid", "app_id", "window_id", "xwayland"},
                f"focus {focus} reached the resolver as {asked}")

    # The same for a window without focus, whose question another process gets.
    flags = {"0x1": {"xwayland": False}, "0x2": {"xwayland": True}, "0x3": {},
             "0x4": {"xwayland": 0}}
    heard: dict[str, object] = {}

    def resolve(surface):
        heard[surface["window_id"]] = surface["xwayland"]

    with (tempfile.TemporaryDirectory(prefix="hyperlab-borders-") as name,
          Desk(accent, Path(name), Compositor(*flags), resolve, held=True) as desk):
        desk.surfaces = {window: {"pid": 7, "app_id": "foot", **flag}
                         for window, flag in flags.items()}
        desk.listed()
        desk.run(1.0)
    require(heard == {"0x1": False, "0x2": True, "0x3": True, "0x4": True},
            f"windows without focus reached the resolver process as {heard}")


HOST_WINDOW = {"resolved": True, "trust": "host", "surface_class": "host-native",
               "reason": "host-process-no-vm-access", "guest_metadata_authoritative": False}


def check_host_window_plan(accent, colours) -> None:
    """Operator rule of 2026-12-15: focus-trust paints a Host window Host grey."""
    window = {"pid": 7, "app_id": "foot", "window_id": "0x7"}

    def rgb(prov, surface=window, mode="focus-trust", **age):
        return accent.plan(surface=surface, provenance=prov, system_trust=HOST_TRUST_DEV,
                           rgb_mode=mode, theme="trust-model", colours=colours, **age)["rgb"]

    desktop = rgb({**HOST_WINDOW, "reason": "no-focused-client"},
                  {"pid": None, "app_id": "", "window_id": ""})
    host = rgb(HOST_WINDOW)
    require(host == {"mode": "focus-trust", "action": "set", "identity": "host",
                     "zones": [colours["host"]] * 4, "reason": "focus-host-window"},
            f"focus-trust did not set the Host colour for a Host window: {host}")
    require({**host, "reason": ""} == {**desktop, "reason": ""},
            f"a Host window and the empty desktop ask for different keyboards: {host} {desktop}")
    require(rgb(HOST_WINDOW, mode="system-trust")["identity"] == "dev"
            and rgb(HOST_WINDOW, mode="off")["action"] == "hold",
            "a Host window drove the keyboard outside focus-trust")

    # One second is the resolver's bound for Host evidence; a plan made from
    # anything older, or from an answer whose fields disagree, is no Host.
    resolver = load(ROOT / "tools/surface_provenance.py", "accent_host_plan_bound")
    require(accent.HOST_EVIDENCE_MAX_AGE == resolver.HOST_EVIDENCE_MAX_AGE == 1.0,
            "the keyboard's Host evidence bound is not the resolver's one second")
    require(rgb(HOST_WINDOW, host_evidence_age=0.999)["action"] == "set",
            "Host evidence inside the bound did not set the keyboard")
    panel = resolver.host_panel(surface={"pid": 7, "app_id": "org.quickshell",
                                         "window_id": "0x7", "xwayland": False})
    require(rgb(panel, host_evidence_age=0.999) == {**host, "zones": [colours["host"]] * 4}
            and rgb(panel, host_evidence_age=1.0)["action"] == "restore",
            "the platform's panel does not turn the keyboard Host grey like a Host window")
    for what, decided in (
        ("evidence one second old", rgb(HOST_WINDOW, host_evidence_age=1.0)),
        ("guest metadata", rgb({**HOST_WINDOW, "guest_metadata_authoritative": True})),
        ("another trust", rgb({**HOST_WINDOW, "trust": "dev"})),
        ("no PID", rgb(HOST_WINDOW, {**window, "pid": None})),
    ):
        require(decided["action"] == "restore" and decided["identity"] is None
                and decided["zones"] is None and decided["reason"] == "focus-host-window-unproven",
                f"a Host answer with {what} was not refused the keyboard: {decided}")


def check_host_window_keyboard(accent, colours) -> None:
    """The actuator around a Host window: grey while proven, never longer."""
    operator = ["fff00f", "ff00ff", "fff00f", "ff00ff"]
    grey, dev = [colours["host"]] * 4, [colours["dev"]] * 4
    detected = {"resolved": True, "trust": "dev", "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "guest_metadata_authoritative": False}
    unverified = {"resolved": False, "trust": None, "surface_class": "unverified-window",
                  "reason": "unregistered-window", "guest_metadata_authoritative": False}
    failed = {"resolved": False, "trust": None, "surface_class": "managed-unresolved",
              "reason": "registered-pid-start-time-mismatch",
              "guest_metadata_authoritative": False}

    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config"
        config.mkdir()
        (config / "rgb-mode").write_text("focus-trust")
        (config / "theme").write_text("trust-model")
        live = [*operator, "37"]
        clock = [1000.0]
        answer: list[object] = [HOST_WINDOW]
        proof_seconds = [0.1]
        status_seconds = [0.0]
        deadlines: list[float | None] = []
        meanwhile: list[object] = [None]
        broken = [False]
        written = [0.0]
        accents: list[list[str]] = []

        def command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            accents.append(argv)
            return type("Result", (), {"returncode": 0})()

        def nitro(argv):
            if broken[0]:
                return None
            if argv[0] == "status":
                clock[0] += status_seconds[0]
                if meanwhile[0] is not None:
                    meanwhile[0]()
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                        "runtime": {"per_zone": ",".join(live)}}}
            live[:] = [*argv[2:6], argv[1]]
            written[0] = clock[0]
            return {"ok": True}

        class Resolver:
            @staticmethod
            def optional_registry(path):
                return {"version": 1, "entries": []}

            @staticmethod
            def resolve(*, repo, surface, registry, proc_root, evidence_deadline=None):
                deadlines.append(evidence_deadline)
                clock[0] += proof_seconds[0]
                if meanwhile[0] is not None:
                    meanwhile[0]()
                return answer[0]

        with patch.object(accent, "run_command", command), \
             patch.object(accent, "nitro", nitro), \
             patch.object(accent.time, "monotonic", lambda: clock[0]):
            actuator = accent.Actuator(ROOT, config, root / "runtime" / "registry.json",
                                       config / "state")
            actuator.resolver = Resolver
            actuator.read_settings()

            def focus(window, value):
                # The focus arrives from another window, however it was before,
                # on a new one: a closed window's wait (check_host_return) is
                # not its own.
                answer[0] = value
                for entered in ("0xf", window):
                    actuator.borders.returns.closed(entered)
                    actuator.on_focus(json.dumps({"pid": 7, "app_id": "foot",
                                                  "window_id": entered, "xwayland": False}))
                actuator.apply()

            def due(value):
                answer[0] = value
                clock[0] += actuator.refresh_wait()
                actuator.apply()

            focus("0x7", HOST_WINDOW)
            asked = clock[0] - proof_seconds[0]
            require(live == [*grey, "37"],
                    f"a Host window did not turn the keyboard Host grey: {live}")
            require(accents == [set_border(accent, "0x7", "#" + colours["host"], THEME_BORDER[1])],
                    f"a Host window did not get the Host border: {accents}")
            # Asked again half a second after the question, not the answer.
            require(abs(actuator.refresh_wait() - (asked + 0.5 - clock[0])) < 1e-6,
                    f"a Host window is due in {actuator.refresh_wait()} s, not 0.5 s after "
                    "its request")

            # The window gains VM access right after the proof began.
            due(detected)
            require(live == [*dev, "37"] and clock[0] - asked <= accent.HOST_EVIDENCE_MAX_AGE,
                    f"a Host window that gained VM access kept {live} for "
                    f"{clock[0] - asked:.3f} s")
            require(deadlines[0] is None and deadlines[1] is not None
                    and abs(deadlines[1] - (asked + 1.0)) < 1e-6,
                    f"the refresh did not have to finish before the shown proof expires: "
                    f"{deadlines}")

            # No grey stays on a window without the proof, whatever the answer:
            # unknown, no answer at all, or a registered process that failed.
            for what, lost in (("an unknown window", unverified), ("no answer", None),
                               ("a failed registration", failed)):
                for how in ("refresh", "focus"):
                    focus("0x7", HOST_WINDOW)
                    require(live[:4] == grey, "the Host window lost its grey")
                    if how == "refresh":
                        due(lost)
                    else:
                        focus("0x8", lost)
                    require(live == [*operator, "37"] and actuator.state.baseline is None,
                            f"{what} kept the Host grey after a {how}: {live}")
            # The empty desktop's grey, taken over by a Host window without a
            # write, is that window's grey from then on.
            answer[0] = {**HOST_WINDOW, "reason": "no-focused-client"}
            actuator.on_focus(json.dumps({"pid": None, "app_id": "", "window_id": ""}))
            actuator.apply()
            require(live[:4] == grey, "the empty desktop is not Host grey")
            focus("0x7", HOST_WINDOW)
            focus("0x8", failed)
            require(live[:4] == operator, f"a failed registration kept a Host window's grey: {live}")
            # Any other colour is still held for them.
            focus("0x9", detected)
            focus("0x8", failed)
            require(live[:4] == dev, "a failed registration stopped holding a network colour")

            # A scan that a process starting or ending spoiled says nothing
            # about the window: the proof it has stands for what is left of
            # its second, without a write, and the question is asked again
            # soon. No longer: spoiled scans alone never keep a grey.
            for refusal in sorted(accent.SPOILED_SCANS):
                spoiled = {**unverified, "transport_refusal": refusal}
                focus("0x7", HOST_WINDOW)
                before, shown = written[0], actuator.asked_at
                due(spoiled)
                require(live[:4] == grey and written[0] == before
                        and actuator.refresh_wait() <= 0.11,
                        f"one scan spoiled by {refusal} left {live}, due again in "
                        f"{actuator.refresh_wait()} s")
                due(HOST_WINDOW)
                require(live[:4] == grey and written[0] == before
                        and actuator.asked_at > shown, "the next proof did not renew the grey")
                shown = actuator.asked_at
                while clock[0] < shown + 5.0 and live[:4] == grey:
                    clock[0] += actuator.wait_seconds()
                    answer[0] = spoiled
                    actuator.apply()
                require(live[:4] == operator and written[0] - shown <= 1.0,
                        f"scans spoiled by {refusal} kept a Host grey for "
                        f"{written[0] - shown:.3f} s")
            # A proof that has expired bounds nothing: the next one has its
            # own second, or it could never arrive.
            focus("0x7", HOST_WINDOW)
            clock[0] += 5.0
            due(HOST_WINDOW)
            require(deadlines[-1] is None and live[:4] == operator,
                    f"a proof had to finish {clock[0] - (deadlines[-1] or 0):.1f} s ago")
            # It counts: the grey is back once the proofs held for their wait.
            back = clock[0] + accent.HOST_RETURN_SECONDS
            while clock[0] < back + 1.0 and live[:4] != grey:
                due(HOST_WINDOW)
            require(live[:4] == grey and back <= clock[0],
                    f"the proofs hold and the keyboard shows {live} at {clock[0]}, not {back}")
            # One that took too long says that the host was busy: asked again
            # at the Host pace for a while, not three seconds later.
            due({**unverified, "transport_refusal": "host-evidence-stale"})
            require(abs(actuator.refresh_wait() - 0.5) < 1e-6,
                    f"a slow proof is asked for again in {actuator.refresh_wait()} s")

            # A session still connecting when the window is asked: the Host
            # pace goes on, also when the terminal changes its title (the
            # compositor then reports the same window again), and the keyboard
            # takes the network within a second of the connection.
            connecting = {**unverified, "transport_refusal": "ssh-peer-unproven"}
            focus("0x7", HOST_WINDOW)
            due(connecting)
            require(live[:4] == operator and abs(actuator.refresh_wait() - 0.5) < 1e-6,
                    f"a connecting window is due in {actuator.refresh_wait()} s")
            actuator.on_focus(json.dumps({"pid": 7, "app_id": "foot", "window_id": "0x7",
                                          "xwayland": False, "title": "ssh"}))
            require(not actuator.focus_pending and actuator.provenance == connecting,
                    "a new title voided the answer about the same window")
            due(connecting)
            require(abs(actuator.refresh_wait() - 0.5) < 1e-6,
                    "the same window reported again lost the Host pace")
            connected = clock[0]
            due(detected)
            require(live[:4] == dev and clock[0] - connected <= 1.0,
                    f"the keyboard took the network {clock[0] - connected:.3f} s after the "
                    "connection")
            # A proxy never proves its peer: 3 s once the time is over.
            focus("0x7", HOST_WINDOW)
            due(connecting)
            left = clock[0]
            while actuator.refresh_wait() <= 0.5 and clock[0] - left < 60:
                due(connecting)
            require(8.0 < clock[0] - left <= accent.CONNECTING_SECONDS
                    and actuator.refresh_wait() > 2.0,
                    f"a session that never connects kept the Host pace {clock[0] - left:.1f} s")
            # Another window that was never Host does not inherit the pace.
            focus("0x7", HOST_WINDOW)
            focus("0x8", connecting)
            require(abs(actuator.refresh_wait() - 3.0) < 1e-6,
                    "a window that was never Host got the Host pace")
            focus("0x9", detected)

            # A proof older than the bound never paints Host, and does not
            # leave the previous window's colour either.
            proof_seconds[0] = 1.0
            focus("0x7", HOST_WINDOW)
            require(live[:4] == operator,
                    f"one-second-old Host evidence did not return the operator's colours: {live}")
            # The same when the proof expires while the broker answers.
            proof_seconds[0], status_seconds[0] = 0.1, 0.9
            focus("0x7", HOST_WINDOW)
            require(live[:4] == operator, f"Host evidence that expired before the write "
                    f"painted Host: {live}")
            status_seconds[0] = 0.0

            # What has focus can hide every answer by reporting itself as
            # another surface: a new application name voids each resolution
            # while it runs. The grey goes by its own age then, on the loop's
            # own pace, whatever the window would have read. A new title, which
            # a guest can set over SSH, is the same surface and voids nothing:
            # a Machine takes its own colour, and a Host window, whose proofs
            # arrive, keeps its grey without a single write.
            def report(title, app_id="foot", window="0x7"):
                actuator.on_focus(json.dumps({"pid": 7, "app_id": app_id, "window_id": window,
                                              "xwayland": False, "title": title}))

            voided = [(seconds, what, interrupt, waits, reads, value)
                      for seconds in (0.1, 0.12, 0.3, 0.45)
                      for what, interrupt in (
                          ("title", lambda: report(str(clock[0]))),
                          ("application name", lambda: report("", app_id=str(clock[0]))))
                      # The loop sleeps between passes, or a report is always ready.
                      for waits in (True, False)
                      for reads, value in (("a Machine", detected), ("Host", HOST_WINDOW))]
            for seconds, what, interrupt, waits, reads, value in voided:
                meanwhile[0], proof_seconds[0], status_seconds[0] = None, 0.1, 0.0
                focus("0x7", HOST_WINDOW)
                shown = actuator.asked_at
                require(live[:4] == grey, "the Host window lost its grey")
                answer[0], proof_seconds[0], status_seconds[0] = value, seconds, 0.04
                meanwhile[0] = interrupt
                before, questions = written[0], len(deadlines)
                while clock[0] < shown + 5.0 and live[:4] == grey:
                    require(clock[0] - actuator.asked_at <= 1.0,
                            f"a window whose {what} keeps changing showed Host on a proof "
                            f"{clock[0] - actuator.asked_at:.3f} s old")
                    clock[0] += actuator.wait_seconds() if waits or not actuator.focus_pending else 0
                    actuator.apply()
                if (what, reads) == ("title", "Host"):
                    require(live[:4] == grey and written[0] == before
                            and len(deadlines) - questions <= 11,
                            f"a Host window that keeps changing its title shows {live} after "
                            f"{len(deadlines) - questions} questions in 5 s")
                    continue
                require(live[:4] == (dev if what == "title" else operator)
                        and written[0] - shown <= 1.0,
                        f"a window whose {what} keeps changing, now {reads}, kept {live} for "
                        f"{(clock[0] if live[:4] == grey else written[0]) - shown:.3f} s")
            # The empty desktop's grey is nobody's proof, so it starts to age at
            # the first report of a window over it. Later reports do not start
            # it again, neither the same window's nor another's.
            def desktop():
                meanwhile[0], proof_seconds[0], status_seconds[0] = None, 0.1, 0.0
                answer[0] = {**HOST_WINDOW, "reason": "no-focused-client"}
                actuator.on_focus(json.dumps({"pid": None, "app_id": "", "window_id": ""}))
                actuator.apply()
                require(live[:4] == grey, "the empty desktop is not Host grey")

            def renamed():
                report("", app_id=str(clock[0]))

            def alternate():
                report("", window="0x8" if actuator.surface["window_id"] == "0x7" else "0x7")

            uncovered = [(seconds, what, interrupt, waits)
                         for seconds in (0.1, 0.12, 0.3, 0.45)
                         for what, interrupt in (
                             ("title", lambda: report(str(clock[0]))),
                             ("application name", lambda: report("", app_id=str(clock[0]))),
                             ("window", alternate))
                         for waits in (True, False)]
            for seconds, what, interrupt, waits in uncovered:
                desktop()
                clock[0] += 30.0  # However old the desktop's own answer is.
                actuator.apply()
                answer[0], proof_seconds[0], status_seconds[0] = detected, seconds, 0.04
                shown = clock[0]
                report("first")
                meanwhile[0] = interrupt
                while clock[0] < shown + 5.0 and live[:4] == grey:
                    clock[0] += actuator.wait_seconds() if waits or not actuator.focus_pending else 0
                    actuator.apply()
                require(live[:4] == (dev if what == "title" else operator)
                        and written[0] - shown <= 1.0,
                        f"over the desktop's grey, a Machine whose {what} keeps changing kept "
                        f"{live} for "
                        f"{(clock[0] if live[:4] == grey else written[0]) - shown:.3f} s")
            # A report that arrives while the desktop's grey is being written
            # finds that grey on the keyboard all the same.
            desktop()
            focus("0x9", detected)
            require(live[:4] == dev, "the dev window did not take the keyboard")
            answer[0], status_seconds[0] = {**HOST_WINDOW, "reason": "no-focused-client"}, 0.04
            plain_rgb = accent.nitro

            def reported_meanwhile(argv):
                result = plain_rgb(argv)
                if argv[0] == "rgb" and meanwhile[0] is None:
                    answer[0], meanwhile[0] = detected, renamed
                    report("first")
                return result

            with patch.object(accent, "nitro", reported_meanwhile):
                actuator.on_focus(json.dumps({"pid": None, "app_id": "", "window_id": ""}))
                actuator.apply()
                require(live[:4] == grey and actuator.focus_pending,
                        "the report during the desktop's write was not exercised")
                shown = clock[0]
                while clock[0] < shown + 5.0 and live[:4] == grey:
                    clock[0] += actuator.wait_seconds()
                    actuator.apply()
            require(live[:4] == operator and written[0] - shown <= 1.0,
                    f"a window reported during the desktop's write kept {live}")
            # A Host window that takes the desktop's place and answers in time
            # keeps the grey without a write.
            meanwhile[0], proof_seconds[0], status_seconds[0] = None, 0.1, 0.0
            desktop()
            before = written[0]
            focus("0x7", HOST_WINDOW)
            require(live[:4] == grey and written[0] == before,
                    f"a Host window over the desktop's grey was written again: {live}")
            # An answer ends the clock: a registered process that failed
            # verification holds the desktop's grey, as it holds any colour.
            # No answer at all does not.
            for what, lost, held in (("a failed registration", failed, grey),
                                     ("no answer", None, operator)):
                desktop()
                focus("0x8", lost)
                for _ in range(8):
                    clock[0] += actuator.wait_seconds()
                    actuator.apply()
                require(live[:4] == held, f"{what} over the desktop's grey left {live}")
            # Outside focus-trust the grey is the host's own claim.
            desktop()
            (config / "rgb-mode").write_text("system-trust")
            actuator.read_settings()
            actuator.on_trust(json.dumps(HOST_TRUST_UNCLAIMED))
            actuator.apply()
            require(live[:4] == grey, "the unclaimed host is not Host grey")
            answer[0], proof_seconds[0], meanwhile[0] = detected, 0.3, renamed
            report("first")
            for _ in range(8):
                clock[0] += actuator.wait_seconds()
                actuator.apply()
                require(live[:4] == grey, f"a focused window took the host claim's grey away: {live}")
            meanwhile[0], proof_seconds[0] = None, 0.1
            (config / "rgb-mode").write_text("focus-trust")
            actuator.read_settings()
            focus("0x9", detected)
            require(live[:4] == dev, "focus-trust did not take the keyboard back")

            # The broker writes before checking the result. Losing the reply
            # leaves the grey on the keyboard, even if dev was last confirmed.
            def lost_reply(argv):
                result = nitro(argv)
                return result if argv[0] == "status" else None

            with patch.object(accent, "nitro", lost_reply):
                focus("0x7", HOST_WINDOW)
            record = root / "runtime" / accent.KEYBOARD_STATUS
            require(live[:4] == grey and not json.loads(record.read_text())["follows"],
                    "the lost acknowledgement of a Host write was not exercised")
            since = actuator.asked_at
            focus("0x9", detected)
            require(actuator.host_grey_left() is not None or live[:4] == dev,
                    "an unconfirmed Host write lost its expiry on return to dev")
            for _ in range(8):
                if live[:4] == dev:
                    break
                clock[0] += actuator.wait_seconds()
                actuator.apply()
            require(live[:4] == dev and written[0] - since <= accent.HOST_EVIDENCE_MAX_AGE
                    and json.loads(record.read_text())["follows"] is True,
                    f"after a lost Host reply, dev got {live} after {clock[0] - since:.2f} s")

            status_seconds[0] = 0.0
            # A broker that fails then does not make the loop spin.
            meanwhile[0], proof_seconds[0] = None, 0.1
            focus("0x7", HOST_WINDOW)
            broken[0], meanwhile[0] = True, renamed
            clock[0] += 1.0
            actuator.apply()
            require(actuator.wait_seconds() >= 0.25,
                    f"the loop waits {actuator.wait_seconds()} s for a broken broker")
            broken[0], meanwhile[0] = False, None
            clock[0] += accent.TICK_SECONDS
            actuator.apply()
            # The empty desktop after a Host window keeps the same grey: its
            # own answer, which does not age.
            focus("0x7", HOST_WINDOW)
            answer[0] = {**HOST_WINDOW, "reason": "no-focused-client"}
            before = written[0]
            actuator.on_focus(json.dumps({"pid": None, "app_id": "", "window_id": ""}))
            for _ in range(4):
                actuator.apply()
                require(live[:4] == grey and written[0] == before,
                        f"the empty desktop lost its Host grey, if only for a moment: {live}")
                clock[0] += 1.0
            # A Host window that keeps its focus, or gets one new title at a
            # time, does not flash the operator's colours.
            focus("0x7", HOST_WINDOW)
            before = written[0]
            for step in range(12):
                clock[0] += actuator.refresh_wait() if step < 6 else 0.2
                if step >= 6:
                    report("prompt")
                actuator.apply()
                require(live[:4] == grey and written[0] == before,
                        f"a Host window lost its grey, if only for a moment: {live}")

            # The broker failing once must not keep grey on a Machine for the
            # usual minute.
            focus("0x7", HOST_WINDOW)
            broken[0] = True
            due(detected)
            require(live[:4] == grey, "the broken broker wrote")
            broken[0] = False
            clock[0] += accent.TICK_SECONDS
            actuator.apply()
            require(live[:4] == dev,
                    "a failed write left the Host grey on a Machine past one tick")
            # The same over the desktop's grey.
            desktop()
            broken[0] = True
            focus("0x9", detected)
            require(live[:4] == grey, "the broken broker wrote")
            broken[0] = False
            clock[0] += accent.TICK_SECONDS
            actuator.apply()
            require(live[:4] == dev,
                    "a failed write left the desktop's grey on a Machine past one tick")
            # A service restarted over the desktop's grey does not know which
            # colour it finds, and bounds it all the same.
            desktop()
            actuator.shutdown()
            actuator = accent.Actuator(ROOT, config, root / "runtime" / "registry.json",
                                       config / "state")
            actuator.resolver = Resolver
            actuator.read_settings()
            actuator.apply()
            require(live[:4] == grey, "a restart wrote the keyboard before any report")
            answer[0], proof_seconds[0] = detected, 0.3
            shown = clock[0]
            report("first")
            meanwhile[0] = renamed
            while clock[0] < shown + 5.0 and live[:4] == grey:
                clock[0] += actuator.wait_seconds()
                actuator.apply()
            require(live[:4] == operator and written[0] - shown <= 1.0,
                    f"after a restart the desktop's grey stayed on a Machine: {live}")
            actuator.shutdown()


def check_refresh(accent) -> None:
    """An unchanged focused window is re-resolved; an ended session drops its colour."""
    detected = {"resolved": True, "trust": "dev", "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "guest_metadata_authoritative": False}
    unverified = {"resolved": False, "trust": None, "surface_class": "unverified-window",
                  "reason": "unregistered-window", "guest_metadata_authoritative": False}
    registered = {"resolved": True, "trust": "dev", "surface_class": "managed-guest",
                  "reason": "managed-surface-resolved", "guest_metadata_authoritative": False}
    # A host window can start a session at any time: it is re-asked every
    # 0.5 s, inside the resolver's 1 s Host evidence bound, so gained VM
    # access is painted within a second. Its answer is a process snapshot:
    # without its age it is no identity. The empty desktop is not a window
    # and is never polled.
    host = HOST_WINDOW
    desktop = {**host, "reason": "no-focused-client"}
    require(accent.focus_identity(host) == (None, "unresolved"),
            "a process-backed Host snapshot is an identity whatever its age")
    window = {"pid": 7, "window_id": "0x7"}
    require(accent.window_identity(window, host, 0.999) == ("host", "resolved")
            and accent.window_identity(window, host, 1.0) == (None, "unresolved")
            and accent.window_identity({**window, "pid": None}, host, 0.0) == (None, "unresolved")
            and accent.window_identity(window, {**host, "trust": "dev"}, 0.0)
            == (None, "unresolved")
            and accent.window_identity(window, detected, 60.0) == ("dev", "resolved"),
            "a border's identity does not follow the age of its Host proof")
    require(accent.focus_identity(desktop) == ("host", "resolved"),
            "the empty desktop lost its Host identity")
    # The platform's own panel is a Host window on the same terms: grey on its
    # border while its proof is younger than a second, and no longer.
    resolver = load(ROOT / "tools/surface_provenance.py", "accent_host_bound")
    panel = resolver.host_panel(surface={"pid": 7, "app_id": "org.quickshell",
                                         "window_id": "0x7", "xwayland": False})
    require(accent.focus_identity(panel) == (None, "unresolved")
            and accent.window_identity(window, panel, 0.999) == ("host", "resolved")
            and accent.window_identity(window, panel, 1.0) == (None, "unresolved")
            and accent.refresh_period({"pid": 7}, panel) == accent.REFRESH_HOST_SECONDS,
            "the panel's border does not follow its Host proof like any Host window's")
    require(accent.refresh_period({"pid": 7}, host) == accent.REFRESH_HOST_SECONDS == 0.5
            and 2 * accent.REFRESH_HOST_SECONDS <= resolver.HOST_EVIDENCE_MAX_AGE
            and accent.refresh_period({"pid": None}, desktop) is None
            and accent.refresh_period({"pid": 7}, desktop) is None
            and accent.refresh_period({"pid": 7}, {**host, "resolved": False}) is None,
            "a host window is not re-asked every 0.5 s, or the desktop is polled")
    # A scan spoiled by a process that started or ended meanwhile says
    # nothing about the window: asked again as soon as a Host window, so one
    # spoiled scan does not cost it 3 s of the operator's colours.
    # An unreadable descendant, sudo for one, can last and keeps the 3 s.
    # Other host processes that never settled say as little.
    require((resolver.RESCANNED_REFUSALS - {"descendant-not-inspectable"})
            | {"host-processes-unsettled"} == accent.SPOILED_SCANS
            and len(accent.SPOILED_SCANS) == 5,
            "the spoiled scans are not the resolver's")
    for refusal in (*sorted(resolver.RESCANNED_REFUSALS), "host-processes-unsettled",
                    "pipe-peer-unproven", "other-process-unreadable",
                    "ssh-peer-unproven", "unattributable-session",
                    "datagram-destination-unproven", "host-evidence-stale"):
        period = accent.refresh_period({"pid": 7}, {**unverified, "transport_refusal": refusal})
        require(period == (0.5 if refusal in accent.SPOILED_SCANS else 3.0),
                f"a window refused for {refusal} is re-asked every {period} s")
    # A window that was Host moments ago and now shows a session that is
    # still starting or connecting keeps the Host pace for a short, named
    # time; a session that never proves its peer falls back to 3 s.
    require({"ssh-peer-unproven", "unattributable-session"} == accent.CONNECTING_REFUSALS
            and accent.CONNECTING_SECONDS == 10.0,
            "the connecting refusals or their time changed")
    for refusal, since, expected in (
        ("ssh-peer-unproven", 0.6, 0.5), ("unattributable-session", 9.9, 0.5),
        ("ssh-peer-unproven", 10.0, 3.0), ("ssh-peer-unproven", None, 3.0),
        ("host-evidence-stale", 0.6, 0.5), ("host-evidence-stale", 10.0, 3.0),
        ("destination-unmatched", 0.6, 3.0), ("multiplexer-client", 0.6, 3.0),
    ):
        period = accent.refresh_period(
            {"pid": 7}, {**unverified, "transport_refusal": refusal}, since)
        require(period == expected, f"{refusal} {since} s after Host is re-asked every {period} s")
    require(accent.refresh_period({"pid": 7}, detected) == 2.0
            and accent.refresh_period({"pid": 7}, unverified) == 3.0
            and accent.refresh_period({"pid": 7}, registered) is None
            and accent.refresh_period({"pid": None}, unverified) is None
            and accent.refresh_period({"pid": 7}, None) is None
            and accent.refresh_period({"pid": 7}, {**detected, "resolved": False}) is None,
            "the refresh periods are not 2 s for a detected window, 3 s for an "
            "unregistered one and never otherwise")

    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config"
        config.mkdir()
        (config / "rgb-mode").write_text("focus-trust")
        (config / "theme").write_text("trust-model")
        writes: list[list[str]] = []
        live = ["123456", "234567", "345678", "456789", "42"]
        answers = [detected]
        calls: list[int] = []
        clock = [1000.0]

        def command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            writes.append(argv)
            return type("Result", (), {"returncode": 0})()

        def nitro(argv):
            if argv[0] == "status":
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                        "runtime": {"per_zone": ",".join(live)}}}
            live[:] = [*argv[2:6], argv[1]]
            return {"ok": True}

        def resolve(_resolver, _repo, surface, _registry):
            calls.append(surface["pid"])
            return answers[0]

        with patch.object(accent, "run_command", command), \
             patch.object(accent, "nitro", nitro), \
             patch.object(accent, "resolve_focus", resolve), \
             patch.object(accent.time, "monotonic", lambda: clock[0]):
            actuator = accent.Actuator(ROOT, config, root / "runtime" / "registry.json",
                                       config / "state")
            actuator.read_settings()
            actuator.on_focus(json.dumps({"pid": 7, "window_id": "0x7"}))
            actuator.apply()
            colour = "#" + actuator.colours["dev"]
            require(calls == [7] and any(argv[1] == "focus-accent-set" and argv[3] == colour
                                         for argv in writes),
                    f"the detected window did not get its network colour: {writes}")
            require(actuator.refresh_wait() == 2.0, "the detected window is not due in 2 s")

            clock[0] += 1.0
            actuator.apply()
            require(calls == [7], "the window was re-resolved before its period")

            # The ssh session ended: the next resolution names nobody.
            answers[0] = unverified
            clock[0] += 1.0
            index = len(writes)
            actuator.apply()
            require(calls == [7, 7] and actuator.provenance == unverified,
                    "the unchanged window was not re-resolved after 2 s")
            require(writes[index:] == [set_border(accent, "0x7", UNKNOWN_BORDER, THEME_BORDER[1])],
                    f"the ended session kept its colour on the window: {writes[index:]}")
            require(live[:4] == ["123456", "234567", "345678", "456789"],
                    f"the keyboard kept the ended session's colour: {live}")
            require(actuator.refresh_wait() == 3.0,
                    "a window nobody registered is not due again in 3 s")

            # The same answer again is not a new decision.
            clock[0] += 3.0
            revision = actuator.decision_revision
            actuator.apply()
            require(calls == [7, 7, 7] and actuator.decision_revision == revision,
                    "an unchanged answer invalidated the decision")

            # A registered managed surface keeps its focus-only path.
            answers[0] = registered
            actuator.on_focus(json.dumps({"pid": 8, "window_id": "0x8"}))
            actuator.apply()
            clock[0] += 60.0
            actuator.apply()
            require(calls == [7, 7, 7, 8] and actuator.refresh_wait() is None,
                    "a registered managed surface was polled")
            actuator.shutdown()


def no_handover(*argv) -> None:
    """run() is the real service on the real file: it must not become one here.

    The service replaces itself when its file changes
    (`tests/focus_accent_self_update_contract.py`). A file edited while these
    checks run would otherwise turn the contract's process into the service.
    """
    raise SystemExit(f"HyperLab focus provenance accent contract: run() replaced itself: {argv}")


def check_service_shutdown(accent) -> None:
    """Exercise run's finally through the actual installed signal callbacks."""
    for sig in (signal.SIGTERM, signal.SIGHUP):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "theme").write_text("trust-model")
            registry = root / "hyperlab" / "surface-provenance.json"
            calls = []

            def command(argv, calls=calls):
                snapshot = live_fixture(argv)
                if snapshot is not None:
                    return snapshot
                calls.append(argv)
                return type("Result", (), {"returncode": 0})()

            watched = []

            class Selector:
                def register(self, source, *_args, watched=watched):
                    watched.append(source)

                def select(self, _timeout, sig=sig):
                    signal.getsignal(sig)(sig, None)

                def close(self):
                    pass

            class Process:
                stdout = object()

                def poll(self):
                    return None

                def terminate(self):
                    pass

            with patch.object(accent, "run_command", command):
                actuator = accent.Actuator(ROOT, root, registry, root / "state")
                actuator.surface = {"window_id": "0xa"}
                actuator.provenance = provenance("dev")
                actuator.apply()
                # Keep this owned window through startup apply to exercise finally.
                actuator.surface = {"window_id": "0xa"}
                actuator.provenance = provenance("dev")
                # The painter's own thread is exercised in check_service().
                # The key's signal is ignored before anything is torn down: a
                # press would write to the painter's wake pipe once closed.
                during: list[object] = []

                def watched_shutdown(during=during, shutdown=actuator.shutdown) -> None:
                    during.append(signal.getsignal(signal.SIGUSR1))
                    shutdown()

                with patch.object(accent, "Actuator", return_value=actuator), \
                     patch.object(actuator, "shutdown", watched_shutdown), \
                     patch.object(accent.os, "execv", no_handover), \
                     patch.object(actuator.borders, "start"), \
                     patch.object(accent, "spawn", return_value=Process()), \
                     patch.object(accent, "InputPump"), \
                     patch.object(accent.selectors, "DefaultSelector", return_value=Selector()):
                    require(accent.run(ROOT) == 0, "normal termination did not finish cleanly")
                require(calls[-1] == theme_border(accent, "0xa")
                        and not actuator.state.painted, "signal shutdown skipped cleanup")
                require(actuator.borders.told_read in watched,
                        "the loop does not wake when the painter takes a Host colour away")
                require(during == [signal.SIG_IGN],
                        f"the Show networks key was still handled during shutdown: {during}")


def check_service(accent, colours) -> None:
    """run() with its real painter thread: windows nobody focused get a border
    once the key's signal shows the networks."""
    class Pipe:
        """One adapter or hyperlabctl watcher, over a real pipe."""

        def __init__(self, argv):
            read, write = os.pipe()
            self.stdout = os.fdopen(read, "rb", buffering=0)
            self.writer = os.fdopen(write, "wb", buffering=0)
            started.append(argv[1])
            pipes[argv[1]] = self
            if argv[1] == "focused-window-watch":
                self.writer.write(b'{"pid":1,"app_id":"x","window_id":"0xa"}\n')
            if argv[1] == "windows-watch":
                # Show networks, through the handler run() installed.
                os.kill(os.getpid(), signal.SIGUSR1)
                # In two pieces: a list is used only once its line is whole.
                line = compositor.listing({
                    "0xa": {"pid": 1, "app_id": "x"}, "0xb": {"pid": 2, "app_id": "x"}}).encode()
                self.writer.write(b'{"windows": []}\n' + line[:40])
                time.sleep(0.05)
                self.writer.write(line[40:] + b"\n")

        def terminate(self):
            if not self.writer.closed:
                self.writer.close()

        def poll(self):
            return None

    class Worker(Answers):
        def __init__(self, _repo, _registry):
            super().__init__([0.0], lambda surface: provenance(
                "services" if surface["window_id"] == "0xb" else "dev"))
            self.seconds = dict.fromkeys(("0xa", "0xb"), 0.0)
            self.ready, write = os.pipe()
            os.write(write, b"x")  # An answer is always there to be read.
            os.close(write)

        def fileno(self):
            return self.ready

    for case, code in (("signal", 0), ("painter", 1), ("source", 0)):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "config/hyperlab").mkdir(parents=True)
            (root / "config/hyperlab/theme").write_text("trust-model")
            (root / "run").mkdir(mode=0o700)
            compositor = Compositor("0xa", "0xb")
            started: list[str] = []
            pipes: dict[str, Pipe] = {}
            painted = {"0xa": "#" + colours["dev"], "0xb": "#" + colours["services"]}
            done: list[str] = []
            states: list = []

            def command(argv, case=case, compositor=compositor, painted=painted, done=done,
                        started=started, pipes=pipes):
                result = compositor.command(argv)
                wears = {w: compositor.colour(w) for w in compositor.stable}
                if wears != painted or done:
                    return result
                if case == "source" and started.count("windows-watch") == 1:
                    # The list of windows ends: it is followed again.
                    pipes["windows-watch"].terminate()
                    compositor.close("0xb")
                    compositor.open("0xb", "c")
                    return result
                done.append(case)
                if case == "painter":
                    raise RuntimeError("a defect in the painter")
                os.kill(os.getpid(), signal.SIGTERM)
                return result

            real = accent.Actuator

            def created(*args, states=states, real=real):
                states.append(real(*args))
                return states[-1]

            saved = signal.signal(signal.SIGALRM,
                                  lambda *_, case=case: require(False, f"{case}: hung"))
            signal.alarm(20)
            try:
                with patch.dict(os.environ, XDG_CONFIG_HOME=str(root / "config"),
                                XDG_STATE_HOME=str(root / "state"),
                                XDG_RUNTIME_DIR=str(root / "run")), \
                     patch.object(accent, "spawn", Pipe), \
                     patch.object(accent.os, "execv", no_handover), \
                     patch.object(accent, "run_command", command), \
                     patch.object(accent, "Actuator", created), \
                     patch.object(accent, "AnswerWorker", Worker), \
                     patch.object(accent, "SOURCE_RETRY_SECONDS", 0.1), \
                     patch.object(accent, "resolve_focus", return_value=provenance("dev")):
                    result = accent.run(ROOT)
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, saved)
            actuator = states[0]
            require(done == [case] and result == code, f"{case}: run() returned {result}")
            require(all(compositor.overrides[w] == THEME_BORDER for w in ("0xa", "0xb"))
                    and not actuator.state.painted and actuator.borders.thread is None
                    and actuator.borders.worker.stopped, f"{case}: {compositor.overrides} left")


def check_resolver_process(accent) -> None:
    """The real process that answers for the windows without focus."""
    with tempfile.TemporaryDirectory() as name:
        repo = Path(name) / "repo"
        (repo / "tools").mkdir(parents=True)
        source = repo / "tools/surface_provenance.py"
        shutil.copy(ROOT / "tools/surface_provenance.py", source)
        worker = accent.AnswerWorker(repo, Path(name) / "absent-registry.json")

        def answer(surface):
            require(worker.ask(surface), "the question did not reach the process")
            end = time.monotonic() + 20
            while time.monotonic() < end:
                settled, reply = worker.take()
                if settled:
                    return reply
                time.sleep(0.01)
            raise SystemExit("the resolver process did not answer")

        unknown = {"pid": None, "app_id": "foot", "window_id": "0x7", "xwayland": False}
        desktop = {"pid": None, "app_id": "", "window_id": "", "xwayland": False}
        try:
            require(answer(unknown)["reason"] == "window-without-pid"
                    and answer(desktop)["trust"] == "host",
                    "the resolver process does not give the resolver's answers")
            # Outside the checkout's own directory nothing is imported by name.
            require(worker.argv[1:3] == ["-I", "-B"], f"the process runs as {worker.argv}")
            process = worker.process
            # A resolver pulled into the checkout is used from the next answer.
            source.write_text(source.read_text() + """
def stream_answer(*, repo, raw, registry_path, proc_root):
    request = json.loads(raw)["request"]
    if request == 5:
        raise SystemExit(3)
    return {"schema": 1, "status": "ok" if request != 4 else "error",
            "request": request if request != 6 else 99, "provenance": {"pulled": request}}
""")
            require(answer(unknown) == {"pulled": 3} and worker.process is process,
                    "the resolver process ignored a pulled resolver")
            # A refused question, a process that ends and an answer to another
            # question all read as no answer; the next one is asked again.
            require(answer(unknown) is None, "a refused question got an answer")
            require(answer(unknown) is None and worker.process is None,
                    "a process that ended got an answer")
            require(answer(unknown) is None and worker.process is None,
                    "an answer to another question was used")
            require(answer(unknown) == {"pulled": 7}, "the resolver process was not replaced")
            process = worker.process
        finally:
            worker.stop()
        require(worker.process is None and process.poll() is not None,
                "a stopped service left its resolver process")


def check_hardening(accent) -> None:
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config"
        config.mkdir()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        registry = runtime / "hyperlab" / "registry.json"
        state_dir = root / "state" / "hyperlab"
        calls = []
        manual = ["123456", "234567", "345678", "456789"]
        live = [*manual, "42"]
        clear_code = 0

        def command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            calls.append(argv)
            return type("Result", (), {"returncode": clear_code
                        if argv[1] == "focus-accent-clear" else 0})()

        def nitro(argv):
            calls.append(["nitro", *argv])
            if argv[0] == "status":
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                        "runtime": {"per_zone": ",".join(live)}}}
            require(argv[-2:] == ["--scope", "runtime"], "non-runtime RGB write")
            live[:] = [*argv[2:6], argv[1]]
            return {"ok": True}

        def create():
            return accent.Actuator(ROOT, config, registry, state_dir)

        def focus(a, identity="dev"):
            a.surface = {"window_id": "0xa"}
            a.provenance = provenance(identity)
            a.apply()

        (config / "theme").write_text("trust-model")
        (config / "rgb-mode").write_text("focus-trust")
        with patch.object(accent, "run_command", command), patch.object(accent, "nitro", nitro):
            a = create()
            focus(a)
            require(a.state.baseline == manual, "initial baseline wrong")
            data = json.loads(a.state.rgb.record.path.read_text())
            require(set(data) == {"schema", "boot_id", "zones", "owned"},
                    "persistent state contains presentation/trust authority")
            require(stat.S_IMODE(a.state.rgb.record.path.stat().st_mode) == 0o600
                    and stat.S_IMODE((state_dir / "focus-accent").stat().st_mode) == 0o700,
                    "persistent permissions unsafe")
            a.shutdown()
            shutil.rmtree(runtime)  # Simulate logout without linger.
            runtime.mkdir(mode=0o700)  # Session manager, not the actuator, recreates it.
            a = create()
            focus(a)
            require(a.state.baseline == manual, "logout recaptured trust colour")
            live[4] = "91"
            (config / "rgb-mode").write_text("off")
            a.apply()
            require(live == [*manual, "91"], "logout/off did not restore original zones")
            # Every theme cycle gives the border back, then takes it again.
            for theme in ("green", "trust-model", "violet", "trust-model"):
                (config / "theme").write_text(theme)
                before = len(calls)
                focus(a, "clean")
                writes = calls[before:]
                if theme != "trust-model":
                    require(not any(c[1] == "focus-accent-set" for c in writes),
                            "accent created outside trust-model")
                    require(writes == [theme_border(accent, "0xa")] and not a.state.painted,
                            f"theme exit retained trust ownership: {writes}")
                else:
                    require(any(c[1] == "focus-accent-set" and c[3] == "#72f2a5"
                                for c in writes), "current trust accent did not replace appearance")
            a.state.close()  # Crash with exact owned window.
            before = len(calls)
            with patch.dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE="new-instance"):
                a = create()
            require(len(calls) == before and not a.state.painted and not a.state.receipts,
                    "old compositor instance received clear IPC")
            a.shutdown()
            # Manufacture valid ownership for the current instance, then change backend.
            a = create()
            focus(a)
            a.state.close()
            before = len(calls)
            with patch.dict(os.environ, HYPERLAB_COMPOSITOR_BACKEND="sway",
                            SWAYSOCK="/run/user/test/sway-session.sock"):
                a = create()
            require(len(calls) == before and not a.state.painted and not a.state.receipts,
                    "Hyprland ownership reached Sway")
            a.shutdown()
            a = create()
            focus(a)
            a.state.close()
            before = len(calls)
            clear_code = accent.ACCENT_UNSUPPORTED_EXIT
            a = create()
            require(len(calls) == before + 1 and not a.state.painted
                    and not a.state.receipts, "unsupported cleanup not terminal")
            a.apply()
            require(len(calls) == before + 1, "unsupported cleanup retried")
            a.shutdown()
            clear_code = 0
            # Valid previous boot baseline is discarded without a hardware restore.
            stale = {**data, "boot_id": "00000000-0000-0000-0000-000000000000"}
            rgb_path = state_dir / "focus-accent/focus-accent-rgb.json"
            rgb_path.write_text(json.dumps(stale))
            rgb_path.chmod(0o600)
            before = len(calls)
            a = create()
            a.apply()
            require(a.state.baseline is None and not rgb_path.exists()
                    and not any(c[0] == "nitro" for c in calls[before:]),
                    "previous boot restored stale colours")
            a.shutdown()
            # Bad runtime records are quarantined, never interpreted as IPC targets.
            window_path = registry.parent / "focus-accent-state.json"
            record = {"schema": 4, "backend": "hyprland", "instance": "contract-instance",
                      "painted": ["0xa"], "receipts": {"0xa": "a"}}
            for bad in ("not JSON", json.dumps({"window": "0xdead"}),
                        *(json.dumps({**record, **wrong}) for wrong in (
                            {"schema": 5}, {"schema": True}, {"painted": ["0xdead"]},
                            {"painted": "0xa"}, {"painted": [["0xa"]]}, {"receipts": {"0xa": 10}},
                            {"receipts": {"a;b": "a"}, "painted": []}, {"window": None},
                            {"backend": "other"}, {"instance": ""}))):
                window_path.write_text(bad)
                window_path.chmod(0o600)
                before = len(calls)
                a = create()
                require(not a.state.painted and not a.state.receipts and len(calls) == before,
                        f"invalid window state caused IPC: {bad}")
                focus(a)
                require(a.state.painted == {"0xa"}, "bad window state prevented border operation")
                a.shutdown()
            # The same record whole is valid; so is the one an earlier version
            # left, which owned one window's border and had touched others.
            for left, painted in ((record, ["0xa"]),
                                  ({"schema": 3, "backend": "hyprland",
                                    "instance": "contract-instance", "window": "0xb",
                                    "neutralized": {"0xa": "a", "0xb": "b"}}, ["0xb"])):
                window_path.write_text(json.dumps(left))
                window_path.chmod(0o600)
                before = len(calls)
                a = create()
                require(calls[before:] == [theme_border(accent, w) for w in painted]
                        and not a.state.painted
                        and set(a.state.receipts) == set(left.get("receipts",
                                                                  left.get("neutralized"))),
                        f"a crashed service's borders were not given back: {calls[before:]}")
                a.shutdown()
            # Unsafe runtime entries are dropped without following targets.
            for kind in ("mode", "symlink", "owner"):
                window_path.unlink(missing_ok=True)
                outside = root / "outside-window-state"
                outside.write_text("untouched")
                if kind == "symlink":
                    window_path.symlink_to(outside)
                else:
                    window_path.write_text(json.dumps(record))
                    window_path.chmod(0o644 if kind == "mode" else 0o600)
                real_fstat = accent.os.fstat

                def fake_owner(fd, real_fstat=real_fstat):
                    info = real_fstat(fd)
                    if Path(f"/proc/self/fd/{fd}").resolve() == window_path:
                        fields = list(info)
                        fields[4] = os.getuid() + 1
                        return os.stat_result(fields)
                    return info

                before = len(calls)
                with patch.object(accent.os, "fstat", fake_owner if kind == "owner" else real_fstat):
                    a = create()
                require(not a.state.painted and len(calls) == before,
                        "unsafe runtime state caused IPC")
                focus(a)
                require(a.state.painted == {"0xa"}, "unsafe runtime state blocked recovery")
                a.shutdown()
                require(outside.read_text() == "untouched", "runtime symlink target changed")
            # Each invalid persistent state disables RGB across successive startups.
            target = root / "untouched"
            target.write_text("operator file")
            for invalid in ("malformed", "mode", "symlink", "owner"):
                rgb_path.unlink(missing_ok=True)
                (state_dir / "focus-accent/focus-accent-rgb.json.invalid").unlink(missing_ok=True)
                if invalid == "symlink":
                    rgb_path.symlink_to(target)
                else:
                    rgb_path.write_text("bad" if invalid == "malformed" else json.dumps(data))
                    rgb_path.chmod(0o644 if invalid == "mode" else 0o600)
                original_fstat = accent.os.fstat

                def wrong_owner(fd, original_fstat=original_fstat):
                    info = original_fstat(fd)
                    if Path(f"/proc/self/fd/{fd}").resolve() == rgb_path:
                        fields = list(info)
                        fields[4] = os.getuid() + 1
                        return os.stat_result(fields)
                    return info

                with patch.object(accent.os, "fstat", wrong_owner if invalid == "owner" else original_fstat):
                    a = create()
                (config / "rgb-mode").write_text("focus-trust")
                before = len(calls)
                focus(a)
                require(a.state.rgb.degraded and a.state.baseline is None
                        and a.state.painted == {"0xa"}
                        and not any(c[0] == "nitro" for c in calls[before:]),
                        "invalid RGB state captured/wrote or blocked borders")
                a.shutdown()
                a = create()
                require(a.state.rgb.degraded, "quarantine silently recovered after restart")
                a.shutdown()
            require(target.read_text() == "operator file", "state symlink target changed")
            # Directory validation never creates a missing session-manager runtime root.
            absent = root / "absent-runtime"
            a = accent.Actuator(ROOT, config, absent / "hyperlab/registry.json", state_dir)
            require(not absent.exists() and not a.state.enabled, "runtime root manufactured")
            a.shutdown()

        # Atomic replacement retains old RGB state on interrupted write.
        (state_dir / "focus-accent/focus-accent-rgb.json.invalid").unlink(missing_ok=True)
        rgb = accent.RGBState(state_dir)
        rgb.baseline = manual
        rgb.save()
        old = rgb.record.path.read_bytes()
        with patch.object(accent.os, "replace", side_effect=OSError("interrupted")):
            rgb.baseline = ["ffffff"] * 4
            try:
                rgb.save()
            except OSError:
                pass
        require(rgb.record.path.read_bytes() == old, "atomic state corrupted")


def check_border_fallback() -> None:
    """Real adapter + fake IPC: palette changes precede global reload deliberately."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config" / "hyperlab"
        config.mkdir(parents=True)
        bindir = root / "bin"
        bindir.mkdir()
        fake = bindir / "hyprctl"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*"\n')
        fake.chmod(0o755)
        palette = root / "palettes"
        palette.mkdir()
        # A copy, so the step below can change the installed palette in place.
        shutil.copytree(ROOT / "themes/trust-model/rendered", palette / "trust-model")
        module = palette / "trust-model/hyperlab-palette-hyprland.lua"
        env = dict(os.environ, XDG_CONFIG_HOME=str(config.parent),
                   HYPERLAB_PALETTE_ROOT=str(palette), PATH=str(bindir) + ":" + os.environ["PATH"],
                   HYPERLAB_COMPOSITOR_BACKEND="hyprland")
        # A removed theme reads as Trust Model; a palette rewritten in place
        # is read again, never served from the previous read.
        for theme, colour, border in (("green", "d0d7deff", None), ("trust-model", "d0d7deff", None),
                                      ("trust-model", "123456ff", "123456ff"),
                                      ("violet", "123456ff", None)):
            if border is not None:
                text = module.read_text()
                module.write_text(text.replace('active_border = "rgba(d0d7deff)"',
                                               f'active_border = "rgba({border})"'))
                os.utime(module, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
            (config / "theme").write_text(theme)
            actuator = load(TOOL, "fallback_actuator").Actuator(
                ROOT, config, root / "runtime/registry.json", root / "state")
            actuator.borders.palette_root = palette
            actuator.borders.read_palette()
            active, inactive, unknown = actuator.borders.palette
            actuator.shutdown()
            require(unknown == UNKNOWN_BORDER, f"Unknown is {unknown}")
            for verb, args, values in (
                ("focus-accent-clear", [active, "123", inactive],
                 (f"rgba({colour})", "rgba(232d3aff)")),
                # A service older than this adapter runs until the session
                # ends and names one theme tone: it takes a colour away too.
                ("focus-accent-clear", [active, "123"], (f"rgba({colour})",) * 2),
                ("focus-accent-set", ["#5b8cff", "123"], ("rgb(5b8cff)",) * 2),
                # The focused window: its colour while focused, the theme's
                # unfocused tone the moment the focus moves.
                ("focus-accent-set", ["#5b8cff", "123", inactive],
                 ("rgb(5b8cff)", "rgba(232d3aff)")),
            ):
                r = subprocess.run(["bash", str(ADAPTER), verb, "0xa", *args],
                                   env=env, capture_output=True, text=True, check=False)
                require(r.returncode == 0 and "getoption" not in r.stdout
                        and "unset" not in r.stdout,
                        "fallback copied stale global border or used unproven reset: " + r.stdout)
                # Both states, in full, each one as asked.
                require(r.stdout.splitlines() == [
                    f'dispatch hl.dsp.window.set_prop({{ prop = "{state}_border_color", '
                    f'value = "{value}", window = "stableid:123" }})'
                    for state, value in zip(("active", "inactive"), values)],
                    f"{verb} does not write both border states of that one window: {r.stdout}")
        # A refused first write is a failed call, whatever the second one does.
        plain = fake.read_text()
        for refused in ("active", "inactive"):
            fake.write_text(f'#!/bin/sh\ncase $* in *\'"{refused}_border\'*) echo refused; exit 1;; '
                            'esac\necho ok\n')
            r = subprocess.run(["bash", str(ADAPTER), "focus-accent-set", "0xa", "#5b8cff", "123"],
                               env=env, capture_output=True, text=True, check=False)
            require(r.returncode not in (0, 3), f"a refused {refused} border was reported written")
        fake.write_text(plain)
        for verb, args in (
            ("focus-accent-clear", ["0xa", "green", "123", "#232d3aff"]),
            ("focus-accent-clear", ["0xa", "#d0d7deff", "bad;ipc", "#232d3aff"]),
            ("focus-accent-clear", ["not-address", "#d0d7deff", "123", "#232d3aff"]),
            ("focus-accent-clear", ["0xa", "#d0d7deff", "123", "green"]),
            ("focus-accent-clear", ["0xa", "#d0d7deff", "123", ""]),
            ("focus-accent-clear", ["0xa", "#d0d7deff"]),
            ("focus-accent-clear", ["0xa", "#d0d7deff", "123", "#232d3aff", "more"]),
            ("focus-accent-set", ["0xa", "green", "123"]),
            ("focus-accent-set", ["0xa", "#5b8cff", "bad;ipc"]),
            ("focus-accent-set", ["0xa", "#5b8cff", "123", "green"]),
            ("focus-accent-set", ["0xa", "#5b8cff", "123", ""]),
            ("focus-accent-set", ["0xa", "#5b8cff", "123", "#232d3aff", "more"]),
        ):
            r = subprocess.run(["bash", str(ADAPTER), verb, *args],
                               env=env, capture_output=True, text=True, check=False)
            require(r.returncode == 2 and not r.stdout, "invalid low-level args reached IPC")
        fake.write_text('#!/bin/sh\ncat <<\'DATA\'\n[{"address":"0xa","stableId":"123","mapped":true},{"address":"0xb","stableId":"124","mapped":false}]\nDATA\n')
        r = subprocess.run(["bash", str(ADAPTER), "window-identities-json"],
                           env=env, capture_output=True, text=True, check=False)
        require(r.returncode == 0 and json.loads(r.stdout) ==
                {"windows": [{"window_id": "0xa", "stable_id": "123"}]},
                "live-window adapter snapshot invalid")



def check_private_child(accent) -> None:
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        shared = root / "hyperlab"
        shared.mkdir(mode=0o755)
        shared.chmod(0o755)
        config = root / "config"
        config.mkdir()
        (config / "theme").write_text("trust-model")
        (config / "rgb-mode").write_text("system-trust")
        manual = ["123456", "234567", "345678", "456789"]

        def nitro(argv):
            if argv[0] == "status":
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                        "runtime": {"per_zone": ",".join([*manual, "45"])}}}
            return {"ok": True}

        with patch.object(accent, "nitro", nitro), \
             patch.dict(os.environ, XDG_STATE_HOME=str(root)):
            a = accent.Actuator(ROOT, config, root / "runtime/registry.json")
            a.on_trust(json.dumps(HOST_TRUST_DEV))
            a.apply()
            require(not a.state.rgb.degraded and a.state.baseline == manual,
                    "0755 shared parent disabled fresh-host RGB")
            record = shared / "focus-accent/focus-accent-rgb.json"
            require(stat.S_IMODE(shared.stat().st_mode) == 0o755
                    and stat.S_IMODE(record.parent.stat().st_mode) == 0o700
                    and stat.S_IMODE(record.stat().st_mode) == 0o600,
                    "private child/file modes or shared mode changed")
            data = record.read_text()
            a.shutdown()
        # Migrate a previously valid same-boot baseline, never recapture trust RGB.
        record.unlink()
        legacy = shared / "focus-accent-rgb.json"
        legacy.write_text(data)
        legacy.chmod(0o600)
        migrated = accent.RGBState(shared)
        require(migrated.baseline == manual and record.exists() and not legacy.exists(),
                "legacy operator baseline lost during private-directory migration")
        record.parent.chmod(0o755)
        require(accent.RGBState(shared).degraded, "unsafe dedicated child accepted")
        record.parent.chmod(0o700)
        shutil.rmtree(record.parent)
        other = root / "other"
        other.mkdir(mode=0o700)
        record.parent.symlink_to(other, target_is_directory=True)
        require(accent.RGBState(shared).degraded and not list(other.iterdir()),
                "symlink dedicated child followed")


class Compositor:
    """The adapter's window verbs over a fake compositor that draws borders.

    `drawn` is what a person sees of a window: the border of the state it is in.
    """

    def __init__(self, *windows: str) -> None:
        self.stable = {window: window[2:] for window in windows}
        self.overrides: dict[str, tuple[str, str]] = {}
        self.focused = ""
        self.writes: list[list[str]] = []
        self.reads = 0
        self.code = 0
        self.write_seconds = 0.0
        self.clock: list[float] | None = None
        self.written_at, self.burst = 0.0, 0
        # What each border showed, from when: (time, window, colour).
        self.history: list[tuple[float, str, str]] = []

    def close(self, window: str) -> None:
        del self.stable[window]
        self.overrides.pop(window, None)

    def open(self, window: str, stable: str | None = None) -> None:
        self.stable[window] = stable or window[2:]

    def slots(self, window: str) -> tuple[str, str]:
        """The two colours the compositor holds for a window, focused and not."""
        return self.overrides.get(window, THEME_BORDER)

    def colour(self, window: str) -> str:
        """What a person sees on the border now; "theme" for the theme's own tone."""
        state = window != self.focused
        seen = self.slots(window)[state]
        return "theme" if seen == THEME_BORDER[state] else seen

    def drawn(self) -> dict[str, str]:
        return {window: self.colour(window) for window in self.stable}

    def listing(self, surfaces: dict[str, dict], hidden: tuple[str, ...] = ()) -> str:
        return json.dumps({"windows": [
            {**surfaces[window], "window_id": window, "stable_id": stable,
             "visible": window not in hidden} for window, stable in self.stable.items()]})

    def command(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        if argv[1] == "window-identities-json":
            self.reads += 1
            return subprocess.CompletedProcess(argv, 0, json.dumps({"windows": [
                {"window_id": w, "stable_id": stable} for w, stable in self.stable.items()]}))
        require(argv[1] in ("focus-accent-set", "focus-accent-clear"), f"unexpected call {argv}")
        self.writes.append(argv)
        if self.clock is not None:
            same = self.clock[0] == self.written_at
            self.burst = self.burst + 1 if same else 0
            require(self.burst < 200, f"the painter writes {argv[2]} without end")
            self.written_at = self.clock[0]
            self.clock[0] += self.write_seconds
        if self.code:
            return subprocess.CompletedProcess(argv, self.code, "")
        window = next((w for w, stable in self.stable.items() if stable == argv[4]), None)
        require(window == argv[2], f"a write reached a closed or reused window: {argv}")
        self.overrides[argv[2]] = (argv[3], argv[5] if len(argv) > 5 else argv[3])
        self.history.append((self.clock[0] if self.clock is not None else 0.0, argv[2],
                             self.colour(argv[2])))
        return subprocess.CompletedProcess(argv, 0, "")


class Answers:
    """A resolver process that answers from a function, after `seconds`."""

    def __init__(self, clock: list[float], resolve) -> None:
        self.clock, self.resolve = clock, resolve
        self.seconds: dict[str, float] = {}
        self.asked: list[tuple[float, str]] = []
        self.pending: tuple[float, object] | None = None
        self.stopped = 0

    def fileno(self) -> None:
        return None

    def ask(self, surface: dict) -> bool:
        require(self.pending is None, "two questions at once")
        require(set(surface) == {"pid", "app_id", "window_id", "xwayland"},
                f"the resolver process was asked {surface}")
        window = surface["window_id"]
        self.asked.append((self.clock[0], window))
        # The answer is what the host was like when it was asked.
        self.pending = self.clock[0] + self.seconds.get(window, 0.05), self.resolve(surface)
        return True

    def take(self) -> tuple[bool, object]:
        if self.pending is None:
            return True, None
        ready, answer = self.pending
        if self.clock[0] < ready:
            return False, None
        self.pending = None
        return True, answer

    def stop(self) -> None:
        self.pending = None
        self.stopped += 1


class Desk:
    """The service over a fake compositor, on a clock that only a check moves."""

    def __init__(self, accent, root: Path, compositor: Compositor, resolve, *,
                 theme: str = "trust-model", rgb_mode: str = "off", held: bool = False) -> None:
        self.accent, self.root, self.compositor, self.resolve = accent, root, compositor, resolve
        # Every visible window shown from the start, and again after a restart.
        self.held = held
        self.clock = [1000.0]
        compositor.clock = self.clock
        self.config = root / "config"
        self.config.mkdir(exist_ok=True)
        (self.config / "theme").write_text(theme)
        (self.config / "rgb-mode").write_text(rgb_mode)
        self.surfaces: dict[str, dict] = {}
        self.hidden: tuple[str, ...] = ()
        # How long the focus loop's own question takes; the painter goes on.
        self.focus_seconds = 0.0
        self.keyboard = ["123456", "234567", "345678", "456789", "42"]
        self.patches = (
            patch.object(accent, "run_command", compositor.command),
            patch.object(accent, "nitro", self.nitro),
            patch.object(accent, "resolve_focus",
                         lambda _resolver, _repo, surface, _registry, **_bound:
                         self.resolve_focused(surface)),
            patch.object(accent.time, "monotonic", lambda: self.clock[0]),
            patch.object(accent.time, "time", lambda: self.clock[0] + 1.8e9),
        )

    def nitro(self, argv):
        if argv == ["status"]:
            return {"ok": True, "status": {"capabilities": {"per_zone": True},
                                          "runtime": {"per_zone": ",".join(self.keyboard)}}}
        self.keyboard[:] = [*argv[2:6], argv[1]]
        return {"ok": True}

    def resolve_focused(self, surface: dict) -> object:
        # The answer is what the host was like when it was asked.
        answer = self.resolve(surface)
        end = self.clock[0] + self.focus_seconds
        while self.clock[0] < end:
            if end - self.clock[0] < self.compositor.write_seconds:
                # A write begun now would hold this answer back, which runs
                # beside the painter: the painter goes on once it is in.
                self.clock[0] = end
                break
            self.borders.step()
            self.clock[0] += min(max(self.painter_wait(), 0.001),
                                 max(end - self.clock[0], 0.0) + 1e-9)
        return answer

    def painter_wait(self) -> float:
        wait = self.borders.wait_seconds()
        if self.worker.pending is not None:
            wait = min(wait, self.worker.pending[0] - self.clock[0])
        return wait

    def __enter__(self) -> "Desk":
        for item in self.patches:
            item.start()
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        if _exc[0] is None:
            self.actuator.shutdown()
        else:
            self.actuator.state.close()
        for item in reversed(self.patches):
            item.stop()

    def start(self) -> None:
        self.actuator = self.accent.Actuator(ROOT, self.config, self.root / "runtime/registry.json",
                                             self.root / "state")
        self.borders = self.actuator.borders
        self.worker = self.borders.worker = Answers(self.clock, self.resolve)
        self.actuator.read_settings()
        if self.held:
            self.hold()

    def listed(self) -> None:
        self.borders.on_windows(self.compositor.listing(self.surfaces, self.hidden))

    def lists(self, *hidden: tuple[str, ...]) -> list[bytes]:
        """What the adapter's watcher writes: one line for each set of hidden windows."""
        return [self.compositor.listing(self.surfaces, now).encode() + b"\n" for now in hidden]

    def read(self, *pieces: bytes) -> None:
        """The painter's own loop over a real pipe, one piece for each read."""
        left, step = list(pieces), self.borders.step
        read, write = os.pipe()

        class Source:
            stdout = os.fdopen(read, "rb", buffering=0)

            def poll(self) -> None:
                return None

            def terminate(self) -> None:
                self.stdout.close()

        def one_pass() -> None:
            step()
            if left:
                os.write(write, left.pop(0))
            else:
                self.borders.stopping = True
                self.borders.wake()

        with patch.object(self.accent, "spawn", lambda _argv: Source()), \
                patch.object(self.borders, "step", one_pass), \
                patch.object(self.worker, "stop", lambda: None):
            self.borders.run()
        os.close(write)
        self.borders.stopping = False
        require(not left and not self.borders.failed, "the painter's loop did not read every piece")

    def focus(self, window: str) -> None:
        """The compositor moves the focus; the adapter reports it."""
        self.compositor.focused = window
        self.actuator.on_focus(json.dumps(
            {**self.surfaces.get(window, {"pid": None, "app_id": ""}), "window_id": window}))

    def set_theme(self, theme: str) -> None:
        (self.config / "theme").write_text(theme)

    def press(self) -> None:
        """Show networks, as the key's signal does, and one pass of the painter."""
        self.borders.press()
        self.actuator.apply()

    def hold(self) -> None:
        """The networks shown until the next press: every visible window's answer."""
        self.press()
        self.press()
        require(self.borders.showing == "held", "two presses did not keep the networks shown")

    def run(self, seconds: float) -> None:
        """Both loops on their own pace: each sleeps no longer than it asks to."""
        end = self.clock[0] + seconds
        while self.clock[0] < end:
            self.actuator.apply()
            wait = min(self.actuator.wait_seconds(), self.painter_wait())
            self.clock[0] += min(max(wait, 0.001), end - self.clock[0] + 1e-9)
        self.actuator.apply()

    def colours(self) -> dict[str, str]:
        return {window: self.compositor.colour(window) for window in self.compositor.stable}


def focus_marks() -> dict[str, str]:
    """What the executed configuration draws around a window, focused or not."""
    from jinja2 import Environment, StrictUndefined

    lua = shutil.which("lua")
    require(lua is not None, "real Lua is required to execute the production configuration")
    source = Environment(undefined=StrictUndefined).from_string(text(HYPRLAND)).render(
        host_desktop_hyprland_monitor_scale=1.25)
    recorder = """
local module = dofile(arg[2])
package.preload["hyperlab_palette"] = function() return module end
local anything
anything = setmetatable({}, {
    __index = function() return anything end, __call = function() return anything end })
package.preload["hyperlab_input"] = function() return anything end
local merged = {}
local function merge(into, from)
    for key, value in pairs(from) do
        if type(value) == "table" and value ~= anything then
            into[key] = type(into[key]) == "table" and into[key] or {}
            merge(into[key], value)
        else
            into[key] = value
        end
    end
end
hl = setmetatable({ config = function(value) merge(merged, value) end }, {
    __index = function() return anything end })
dofile(arg[1])
for _, path in ipairs({ "general.border_size", "general.col.active_border",
                        "general.col.inactive_border", "decoration.shadow.enabled",
                        "decoration.shadow.sharp", "decoration.shadow.range",
                        "decoration.shadow.color", "decoration.shadow.color_inactive" }) do
    local value = merged
    for key in path:gmatch("[^.]+") do
        if type(value) == "table" then value = value[key] else value = nil end
    end
    print(path .. "=" .. tostring(value))
end
"""
    with tempfile.TemporaryDirectory() as name:
        config = Path(name) / "hyprland.lua"
        config.write_text(source, encoding="utf-8")
        result = subprocess.run(
            [lua, "-", str(config), str(MAP.parent / "hyperlab-palette-hyprland.lua")],
            input=recorder, capture_output=True, text=True, timeout=10, check=False)
    require(result.returncode == 0, f"the configuration did not execute: {result.stderr}")
    values = dict(line.split("=", 1) for line in result.stdout.splitlines())

    def tone(key: str) -> str:
        match = re.fullmatch(r"rgba\(([0-9a-f]{8})\)", values[key])
        require(match is not None, f"{key} is {values[key]}")
        return "#" + match.group(1)

    border = tone("general.col.active_border"), tone("general.col.inactive_border")
    require(border == THEME_BORDER, f"the theme's own border is {border}")
    # The focused window's own colour says which one has the focus: no halo
    # around the others, and none that could be taken for a colour.
    require(values["decoration.shadow.enabled"] == "false",
            f"a halo is still drawn around every window: {values}")
    return values


def check_unknown_tone(accent, colours) -> None:
    """Unknown reads as no trust colour, Host grey least of all."""
    def distance(first: str, second: str) -> float:
        channels = [(int(first[i:i + 2], 16), int(second[i:i + 2], 16)) for i in (1, 3, 5)]
        return sum((a - b) ** 2 for a, b in channels) ** 0.5

    palette = text(MAP.parent / "hyperlab-palette-hyprland.lua")
    require(f'    text = "{UNKNOWN_BORDER}",' in palette, "Unknown is not the theme's text tone")
    for identity, colour in colours.items():
        require(distance(UNKNOWN_BORDER, "#" + colour) > 90,
                f"Unknown is hard to tell from {identity}")
    for what, tone in zip(("focused", "unfocused"), THEME_BORDER):
        require(tone[:7] != UNKNOWN_BORDER, f"Unknown is the theme's {what} border")


def detected(trust: str) -> dict:
    return {**provenance(trust), "surface_class": "detected-guest",
            "reason": "detected-transport-resolved"}


UNPLACED = {"resolved": False, "trust": None, "surface_class": "unverified-window",
            "reason": "unregistered-window", "guest_metadata_authoritative": False}

# Four tiled windows: the operator's case of 2026-12-17.
FOUR = {"0x10": "services", "0x20": "dev", "0x40": "host", "0x50": None}


TOO_SOON = {"ok": False, "error": "RGB rate limit active"}


class Refusing:
    """A broker that answers, and refuses the next writes: all of them if -1."""

    def __init__(self, desk: Desk, refusals: int = -1,
                 answer: dict | None = TOO_SOON) -> None:
        self.desk, self.refusals, self.answer = desk, refusals, answer
        self.writes: list[float] = []

    def __call__(self, argv):
        if argv == ["status"]:
            return self.desk.nitro(argv)
        self.writes.append(self.desk.clock[0])
        if self.refusals:
            self.refusals -= 1
            return self.answer
        return self.desk.nitro(argv)


def four_windows(accent, root: Path, answers: dict, **options) -> Desk:
    compositor = Compositor(*FOUR)
    desk = Desk(accent, root, compositor, lambda surface: answers[surface["window_id"]],
                **options)
    desk.surfaces = {window: {"pid": 0x100 + index, "app_id": "foot", "xwayland": False}
                     for index, window in enumerate(FOUR)}
    answers.update({"0x10": detected("services"), "0x20": detected("dev"),
                    "0x40": HOST_WINDOW, "0x50": UNPLACED})
    return desk


def check_focus_only(accent, colours) -> None:
    """Only the focused window wears its answer, and only it is asked about."""
    def wears(identity) -> str:
        return UNKNOWN_BORDER if identity is None else "#" + colours[identity]

    with tempfile.TemporaryDirectory() as name:
        answers: dict = {}
        with four_windows(accent, Path(name), answers, rgb_mode="focus-trust") as desk:
            compositor = desk.compositor
            desk.listed()
            desk.run(5.0)
            require(desk.colours() == dict.fromkeys(FOUR, "theme") and not desk.worker.asked
                    and not compositor.writes,
                    f"without focus the windows wear {desk.colours()}, and "
                    f"{desk.worker.asked} were asked about")
            order = ("0x10", "0x20", "0x40", "0x50", "0x40", "0x20", "0x10", "0x50", "0x20")
            for window in order:
                left = compositor.focused
                desk.focus(window)
                # The compositor alone moves the colour off the window that lost
                # the focus: nothing has to be written for that.
                require(not left or compositor.colour(left) == "theme",
                        f"{left} kept {compositor.colour(left)} when {window} took the focus")
                desk.run(1.0)
                expected = {**dict.fromkeys(FOUR, "theme"), window: wears(FOUR[window])}
                require(desk.colours() == expected,
                        f"with the focus on {window} the windows wear {desk.colours()}")
                # Nothing of an answer stays where nobody sees it, so a window
                # that gets the focus back can never show an old one.
                require(all(compositor.slots(other) == THEME_BORDER
                            for other in FOUR if other != window),
                        f"a window without focus keeps a colour: {compositor.overrides}")
                require(compositor.slots(window)[1] == THEME_BORDER[1],
                        f"{window} would keep its colour when it loses the focus")
                require(desk.keyboard[:4] == (["123456", "234567", "345678", "456789"]
                                              if FOUR[window] is None
                                              else [colours[FOUR[window]]] * 4),
                        f"the keyboard shows {desk.keyboard} for {window}")
            # Nobody but the focus loop was asked: no window without focus is
            # proven while nothing shows its answer.
            require(not desk.worker.asked, f"the resolver process was asked {desk.worker.asked}")
            # A window whose answer changed while it had no focus gets it back:
            # until the focus loop answers, its border shows nothing it said
            # before.
            desk.focus("0x10")
            desk.run(1.0)
            desk.focus("0x20")
            desk.run(1.0)
            answers["0x10"] = detected("lab")
            desk.focus("0x10")
            desk.borders.step()
            require(compositor.colour("0x10") in ("theme", UNKNOWN_BORDER),
                    f"0x10 took the focus back with its old answer: {compositor.colour('0x10')}")
            desk.run(1.0)
            require(compositor.colour("0x10") == "#" + colours["lab"],
                    f"0x10 shows {compositor.colour('0x10')} for its new answer")
            # A Host window keeps its grey steady on the focus loop's proofs.
            desk.focus("0x40")
            desk.run(2.0)
            writes = len(compositor.writes)
            desk.run(30.0)
            require(len(compositor.writes) == writes and compositor.colour("0x40") ==
                    "#" + colours["host"] and not desk.worker.asked,
                    f"a focused Host window wrote {compositor.writes[writes:]} in 30 s")
            # Its grey still goes with its proof when the focus loop stops.
            asked = questions_about(desk)
            answers["0x40"] = detected("dev")
            desk.run(1.0)
            require(asked and compositor.colour("0x40") == "#" + colours["dev"],
                    f"SSH in the focused Host window shows {compositor.colour('0x40')}")


def check_show_networks(accent, colours) -> None:
    """One key shows every visible window's answer for a while, never an old one."""
    require(accent.SHOW_NETWORKS_SECONDS == 4.0, "Show networks must last four seconds")
    grey = "#" + colours["host"]
    with tempfile.TemporaryDirectory() as name:
        answers: dict = {}
        with four_windows(accent, Path(name), answers, rgb_mode="focus-trust") as desk:
            compositor, borders = desk.compositor, desk.borders
            desk.listed()
            desk.focus("0x20")
            desk.run(2.0)
            # The answers changed while nobody looked.
            answers["0x10"] = detected("lab")
            answers["0x50"] = HOST_WINDOW
            desk.worker.seconds = dict.fromkeys(FOUR, 0.1)
            pressed = desk.clock[0]
            desk.press()
            require(borders.showing == "brief", "a press did not show the networks")
            # Before any answer, every window but the focused one reads Unknown.
            require(desk.colours() == {"0x10": UNKNOWN_BORDER, "0x20": "#" + colours["dev"],
                                       "0x40": UNKNOWN_BORDER, "0x50": UNKNOWN_BORDER},
                    f"right after the press the windows wear {desk.colours()}")
            desk.run(1.0)
            shown = {"0x10": "#" + colours["lab"], "0x20": "#" + colours["dev"],
                     "0x40": grey, "0x50": grey}
            require(desk.colours() == shown, f"one second after the press: {desk.colours()}")
            for window in ("0x10", "0x40", "0x50"):
                seen = [colour for at, who, colour in compositor.history
                        if who == window and at >= pressed]
                require(seen and seen[0] == UNKNOWN_BORDER,
                        f"{window} showed {seen} after the press: an old answer first")
            # The focus can move meanwhile: every window keeps showing its own.
            desk.focus("0x40")
            desk.run(0.5)
            require(desk.colours() == shown, f"the focus moved during the show: {desk.colours()}")
            # Then it goes by itself, and the resolver process goes quiet.
            desk.run(accent.SHOW_NETWORKS_SECONDS - 1.6)
            require(borders.showing == "brief", "the networks went early")
            desk.run(0.3)
            ended = [at for at, who, colour in compositor.history if who == "0x10"][-1]
            require(borders.showing == "off" and desk.colours() == {
                **dict.fromkeys(FOUR, "theme"), "0x40": grey},
                f"after the show the windows wear {desk.colours()}")
            require(accent.SHOW_NETWORKS_SECONDS <= ended - pressed
                    <= accent.SHOW_NETWORKS_SECONDS + 0.2,
                    f"the networks were shown for {ended - pressed:.2f} s")
            asked = len(desk.worker.asked)
            desk.run(20.0)
            require(len(desk.worker.asked) == asked,
                    f"after the show the resolver process was asked "
                    f"{desk.worker.asked[asked:]}")
            # Two presses keep them shown, with each Host proof renewed; the
            # third press ends it at once.
            desk.press()
            desk.run(0.5)
            desk.press()
            require(borders.showing == "held", "a second press did not keep the networks")
            desk.run(30.0)
            require(desk.colours() == shown, f"held, the windows wear {desk.colours()}")
            asked = [at for at, who in desk.worker.asked if who == "0x50"][-10:]
            require(max(b - a for a, b in zip(asked, asked[1:])) <= 0.75,
                    f"a Host window without focus was proven at {asked}")
            desk.press()
            desk.run(0.3)
            require(borders.showing == "off"
                    and desk.colours() == {**dict.fromkeys(FOUR, "theme"), "0x40": grey},
                    f"a third press left {desk.colours()}")
            # A hidden window is not on screen and is not shown.
            desk.hidden = ("0x10",)
            desk.listed()
            desk.press()
            desk.run(1.0)
            require(desk.colours()["0x10"] == "theme"
                    and "0x10" not in {who for at, who in desk.worker.asked
                                       if at >= desk.clock[0] - 1.0},
                    "a hidden window was shown")
            # Held, a window that leaves the screen and comes back later reads
            # Unknown until it is asked again, never what it wore before.
            desk.press()
            desk.hidden = ()
            desk.listed()
            desk.run(1.0)
            require(borders.showing == "held" and desk.colours() == shown,
                    f"back on screen while held, the windows wear {desk.colours()}")
            desk.hidden = ("0x10",)
            desk.listed()
            answers["0x10"] = detected("services")
            desk.run(5.0)
            back = desk.clock[0]
            desk.hidden = ()
            desk.listed()
            desk.run(1.0)
            seen = [colour for at, who, colour in compositor.history
                    if who == "0x10" and at >= back]
            require(seen == [UNKNOWN_BORDER, "#" + colours["services"]],
                    f"a window back on screen while the networks are held showed {seen}")
            # The list can also report the departure before focus leaves.
            # An answer supplied by the focus loop then expires with focus.
            desk.hidden = ("0x10",)
            desk.listed()
            desk.focus("0x10")
            desk.run(0.1)
            desk.focus("0x20")
            desk.run(0.1)
            answers["0x10"] = detected("lab")
            back = desk.clock[0]
            desk.hidden = ()
            desk.listed()
            desk.run(1.0)
            seen = [colour for at, who, colour in compositor.history
                    if who == "0x10" and at >= back]
            require(seen == [UNKNOWN_BORDER, "#" + colours["lab"]],
                    f"after focus left a hidden window it showed {seen}")
    check_answer_under_way(accent, colours)
    check_lists_in_one_read(accent, colours)


def check_lists_in_one_read(accent, colours) -> None:
    """A window that left and came back between two reads was gone all the same."""
    def cuts(left: bytes, back: bytes) -> dict[str, list[bytes]]:
        both = left + back
        return {"each in its own read": [left, back],
                "both in one read": [both],
                "cut in the first": [both[:20], both[20:]],
                "cut between line and line end": [both[:len(left) - 1], both[len(left) - 1:]],
                "cut in the second": [both[:len(left) + 20], both[len(left) + 20:]],
                "with an unreadable one between": [left + b"{}\n" + back]}

    for before, after in ((detected("lab"), "services"), (HOST_WINDOW, "lab")):
        for what in cuts(b"", b""):
            with tempfile.TemporaryDirectory() as name:
                answers: dict = {}
                with four_windows(accent, Path(name), answers, rgb_mode="focus-trust",
                                  held=True) as desk:
                    desk.listed()
                    desk.focus("0x20")
                    desk.run(2.0)
                    answers["0x10"] = before
                    desk.worker.seconds = {"0x10": 0.8}
                    for _ in range(400):
                        desk.run(0.01)
                        if desk.worker.pending is not None and desk.worker.asked[-1][1] == "0x10":
                            break
                    require(desk.worker.pending is not None
                            and desk.worker.asked[-1][1] == "0x10",
                            "no question about 0x10 was under way")
                    ready = desk.worker.pending[0]
                    answers["0x10"] = detected(after)
                    gone = desk.clock[0]
                    desk.read(*cuts(*desk.lists(("0x10",), ()))[what])
                    require(desk.clock[0] < ready, "the old answer was not under way any more")
                    desk.run(3.0)
                    seen = [colour for at, who, colour in desk.compositor.history
                            # Out of sight it wears the theme's own border.
                            if who == "0x10" and at >= gone and colour != "theme"]
                    require(seen == [UNKNOWN_BORDER, "#" + colours[after]],
                            f"gone and back, {what}, with an answer under way, 0x10 showed {seen}")
                    # A list that a later one follows opens and closes nothing,
                    # so the compositor is not asked who is right.
                    shown, reads = desk.colours(), desk.compositor.reads
                    full, short = json.loads(desk.lists(())[0]), desk.lists(())[0]
                    full["windows"] = [{**full["windows"][0], "window_id": "0x99",
                                        "stable_id": "99"}]
                    desk.read(json.dumps(full).encode() + b"\n" + short)
                    require(desk.compositor.reads == reads and desk.colours() == shown
                            and "0x99" not in desk.borders.rows,
                            f"a list already replaced cost {desk.compositor.reads - reads} "
                            f"questions and left {desk.colours()}")


def check_answer_under_way(accent, colours) -> None:
    """An answer asked for before a window was forgotten is not its answer."""
    def return_window(desk: Desk, order: str) -> None:
        desk.hidden = ()
        if order == "across two shows":
            desk.press()
            return
        if order == "hidden and back on screen":
            desk.listed()
            return

        if order == "listing before focus":
            desk.listed()
        desk.focus("0x10")
        desk.borders.step()
        if order == "answered before listing":
            desk.actuator.apply()
        else:
            # Give the painter the old reply before the new focus answer.
            desk.focus_seconds = 0.9
        if order != "listing before focus":
            desk.listed()

    for before, after in ((detected("lab"), "services"), (HOST_WINDOW, "lab")):
        for what in ("hidden and back on screen", "across two shows", "focus before listing",
                     "listing before focus", "answered before listing"):
            with tempfile.TemporaryDirectory() as name:
                answers: dict = {}
                with four_windows(accent, Path(name), answers, rgb_mode="focus-trust",
                                  held=True) as desk:
                    desk.listed()
                    desk.focus("0x20")
                    desk.run(2.0)
                    # From here on only this window's answer takes long. The
                    # host is asked while it is still the old one.
                    answers["0x10"] = before
                    desk.worker.seconds = {"0x10": 0.8}
                    asked = len(desk.worker.asked)
                    for _ in range(400):
                        desk.run(0.01)
                        if desk.worker.pending is not None and desk.worker.asked[-1][1] == "0x10":
                            break
                    require(len(desk.worker.asked) > asked and desk.worker.pending is not None
                            and desk.worker.asked[-1][1] == "0x10",
                            "no question about 0x10 was under way")
                    ready = desk.worker.pending[0]
                    answers["0x10"] = detected(after)
                    if what == "across two shows":
                        desk.press()
                        require(desk.borders.showing == "off", "the third press did not end the show")
                    else:
                        desk.hidden = ("0x10",)
                        desk.listed()
                    desk.run(0.1)
                    back = desk.clock[0]
                    require(back < ready, "the old answer was not under way any more")
                    return_window(desk, what)
                    if what == "answered before listing":
                        desk.borders.step()
                        require(desk.colours()["0x10"] == "#" + colours[after],
                                "the returning listing discarded a fresh focus answer")
                    desk.run(3.0)
                    seen = [colour for at, who, colour in desk.compositor.history
                            if who == "0x10" and at >= back - 0.001]
                    require(seen == [UNKNOWN_BORDER, "#" + colours[after]],
                            f"{what} with an answer under way, 0x10 showed {seen}")
                    if desk.compositor.focused != "0x10":
                        questions = [at for at, who in desk.worker.asked if who == "0x10"]
                        require(any(at >= ready - 0.001 for at in questions),
                                f"{what}, 0x10 was not asked about again: {questions}")


def check_keyboard_status(accent, colours) -> None:
    """What the shell is told about the keyboard: following the focus, or why not."""
    with tempfile.TemporaryDirectory() as name:
        answers: dict = {}
        with four_windows(accent, Path(name), answers, rgb_mode="focus-trust") as desk:
            record = desk.root / "runtime" / accent.KEYBOARD_STATUS

            def confirmation() -> dict:
                return json.loads(record.read_text())

            desk.listed()
            desk.focus("0x40")
            desk.run(0.1)
            require(confirmation()["follows"] and desk.keyboard[0] == colours["host"],
                    "the keyboard did not start on Host")
            desk.surfaces["0x20"]["fullscreen"] = True
            answers["0x20"] = {**detected("dev"), "domain": "dev-01"}
            desk.focus("0x20")
            with patch.object(accent, "nitro", Refusing(desk)):
                desk.run(3.1)
                require(desk.keyboard[0] == colours["host"] and not confirmation()["follows"],
                        f"after the cue a refused write reads {confirmation()}")
            desk.run(0.5)
            data = confirmation()
            require(data["follows"] and data.get("surface") == [257, "foot", "0x20", False]
                    and data.get("network") == "dev" and data.get("machine") == "dev-01"
                    and desk.keyboard[0] == colours["dev"],
                    f"the positive record does not name its guest: {data}")
            desk.run(2.4)
            require(confirmation()["written_at"] > data["written_at"],
                    "a new fullscreen colour was not confirmed again within the cue")
            # A different answer on the same surface, then a different
            # surface on the same network. Neither changes the boolean.
            answers["0x20"] = {**detected("dev"), "domain": "dev-02"}
            desk.run(2.1)
            require(confirmation()["machine"] == "dev-02",
                    f"the record still names the previous Machine: {confirmation()}")
            desk.surfaces["0x20"].update(pid=922, app_id="other|viewer", xwayland=True)
            desk.focus("0x20")
            desk.run(0.1)
            require(confirmation()["surface"] == [922, "other|viewer", "0x20", True],
                    f"the record still names the previous surface: {confirmation()}")
            answers["0x20"] = {**detected("lab"), "domain": "dev-02"}
            desk.run(2.1)
            require(confirmation()["network"] == "lab" and desk.keyboard[0] == colours["lab"],
                    f"the record still names the previous network: {confirmation()}")
            # Merely entering fullscreen also needs a fresh read before the
            # cue ends, even when both the surface and answer are unchanged.
            desk.surfaces["0x20"]["fullscreen"] = False
            desk.focus("0x20")
            desk.run(3.0)
            before = confirmation()["written_at"]
            desk.surfaces["0x20"]["fullscreen"] = True
            desk.focus("0x20")
            desk.run(2.5)
            require(confirmation()["written_at"] > before,
                    "entering fullscreen kept the tiled window's keyboard reading")
            # Same network, so no colour needs writing. A prior readback
            # still cannot confirm the new surface if the light is now dark.
            desk.keyboard[4] = "0"
            desk.surfaces["0x20"]["pid"] = 923
            desk.focus("0x20")
            desk.run(0.1)
            require(not confirmation()["follows"] and confirmation()["reason"] == "keyboard-dark",
                    f"a replacement inherited the previous brightness: {confirmation()}")

    with tempfile.TemporaryDirectory() as name:
        answers = {}
        with four_windows(accent, Path(name), answers, rgb_mode="focus-trust") as desk:
            record = desk.root / "runtime" / accent.KEYBOARD_STATUS

            def told() -> dict:
                data = json.loads(record.read_text())
                require(set(data) == {"schema", "follows", "reason", "written_at",
                                      "surface", "machine", "network"}
                        and data["schema"] == 2 and type(data["follows"]) is bool
                        # The shell takes no other pair for an answer.
                        and data["follows"] == (data["reason"] == "focus-trust")
                        and stat.S_IMODE(record.stat().st_mode) == 0o600,
                        f"the keyboard status is {data}")
                return data

            desk.listed()
            desk.run(1.0)
            require(told()["follows"] is True, f"a working keyboard reads {told()}")
            desk.focus("0x20")
            desk.run(1.0)
            require(told()["follows"] is True and desk.keyboard[0] == colours["dev"],
                    f"the keyboard follows the focus and reads {told()}")
            # It is said again while nothing changes, so a silent one is stale.
            first = told()["written_at"]
            desk.run(accent.KEYBOARD_STATUS_SECONDS + 0.5)
            require(told()["written_at"] > first, "the keyboard status is never renewed")
            # The broker is read again before the record is renewed. A dark
            # keyboard tells nothing, and neither does one whose colours
            # something else wrote; what the operator set there is left alone.
            renewal = accent.KEYBOARD_STATUS_SECONDS + 0.5
            mine = list(desk.keyboard)
            for what, live, reason in (
                    ("at brightness 0", [*mine[:4], "0"], "keyboard-dark"),
                    ("with other colours", ["00ff00"] * 4 + [mine[4]], "keyboard-changed"),
                    ("with one other zone", [*mine[:3], "00ff00", mine[4]], "keyboard-changed")):
                desk.keyboard[:] = live
                desk.run(renewal)
                require(told()["follows"] is False and told()["reason"] == reason
                        and desk.keyboard == live,
                        f"a keyboard {what} reads {told()} and shows {desk.keyboard}")
                desk.keyboard[:] = mine
                desk.run(renewal)
                require(told()["follows"] is True, f"the colour is back and it reads {told()}")
            # A new colour written to a dark keyboard is still not seen, and
            # one written over foreign colours is.
            desk.keyboard[:] = ["00ff00"] * 4 + ["0"]
            answers["0x20"] = detected("services")
            desk.run(2.0)
            require(desk.keyboard == [colours["services"]] * 4 + ["0"]
                    and told()["reason"] == "keyboard-dark" and not told()["follows"],
                    f"a colour written at brightness 0 reads {told()}")
            desk.keyboard[:] = ["00ff00"] * 4 + [mine[4]]
            answers["0x20"] = detected("dev")
            desk.run(4.0)
            require(desk.keyboard == [colours["dev"]] * 4 + [mine[4]] and told()["follows"] is True,
                    f"a colour written over foreign ones reads {told()}")
            # A broker that stops answering between two focus changes.
            working = desk.nitro
            with patch.object(accent, "nitro", lambda argv: None):
                desk.run(renewal)
                require(told()["follows"] is False and told()["reason"] == "keyboard-unavailable",
                        f"a broker that went away reads {told()}")
            desk.run(accent.RGB_UNAVAILABLE_BACKOFF_SECONDS + 3.0)
            require(told()["follows"] is True, f"the broker is back and it reads {told()}")
            # The broker misses one question while the focus goes to another
            # network and comes back before the next attempt. It is asked
            # again after the wait, without another change of focus: with the
            # colour to write again, and with nothing to write at all.
            answers["0x10"], answers["0x20"] = detected("services"), detected("dev")
            desk.run(renewal)
            for back, shows in (("0x20", colours["dev"]), ("0x50", "123456")):
                desk.focus(back)
                desk.run(1.0)
                require(desk.keyboard[0] == shows and told()["follows"] is True,
                        f"before the miss, over {back}, it shows {desk.keyboard}: {told()}")
                calls: list[tuple[float, str]] = []

                def miss_once(argv, calls=calls):
                    calls.append((desk.clock[0], argv[0]))
                    return None if len(calls) == 1 else working(argv)

                with patch.object(accent, "nitro", miss_once):
                    desk.focus("0x10")
                    desk.run(0.1)
                    missed = desk.clock[0]
                    desk.focus(back)
                    desk.run(1.0)
                    require(len(calls) == 1 and told()["follows"] is False
                            and told()["reason"] == "keyboard-unavailable",
                            f"back over {back} after one miss it reads {told()}, asked {calls}")
                    if back == "0x20":
                        # It comes back without the colours it had.
                        desk.keyboard[:4] = ["00ff00"] * 4
                    desk.run(accent.RGB_UNAVAILABLE_BACKOFF_SECONDS + 3.0)
                again = [at for at, verb in calls[1:] if verb == "status"]
                require(again and again[0] - missed
                        >= accent.RGB_UNAVAILABLE_BACKOFF_SECONDS - 0.2,
                        f"after one miss the broker was asked at {calls}")
                require(told()["follows"] is True and desk.keyboard[0] == shows,
                        f"the broker is back and over {back} it reads {told()}, {desk.keyboard}")
            desk.focus("0x20")
            desk.run(1.0)
            # The colour can no longer be written.
            with patch.object(accent, "nitro", lambda argv: (
                    working(argv) if argv == ["status"] else {"ok": False, "error": "busy"})):
                answers["0x20"] = detected("lab")
                desk.run(3.0)
                require(told()["follows"] is False and told()["reason"] == "keyboard-unwritable",
                        f"a keyboard that takes no colour reads {told()}")
            desk.run(accent.RGB_UNAVAILABLE_BACKOFF_SECONDS + 3.0)
            require(told()["follows"] is True, f"a keyboard that works again reads {told()}")
            # A broker that keeps saying "too soon". The keyboard still shows
            # the network before, so it does not follow, however often that is
            # said, until the new colour is written.
            refuse = Refusing(desk)
            with patch.object(accent, "nitro", refuse):
                answers["0x20"] = detected("services")
                began = desk.clock[0]
                for _ in range(3):
                    said = told()["written_at"]
                    desk.run(renewal)
                    require(desk.keyboard[0] == colours["lab"] and told()["follows"] is False
                            and told()["reason"] == "keyboard-behind"
                            and told()["written_at"] > said,
                            f"refused the colour of services, the keyboard shows "
                            f"{desk.keyboard} and reads {told()}")
                wait = (desk.clock[0] - began) / len(refuse.writes)
                require(wait >= accent.RGB_RETRY_SECONDS,
                        f"a broker that refuses was asked every {wait:.2f} s")
                refuse.refusals = 0
                desk.run(1.0)
                require(desk.keyboard[0] == colours["services"] and told()["follows"] is True,
                        f"once written, the keyboard shows {desk.keyboard} and reads {told()}")
            # So with the operator's own colours, over a window the host cannot
            # place: until they are written the keyboard names a network.
            refuse = Refusing(desk)
            with patch.object(accent, "nitro", refuse):
                desk.focus("0x50")
                desk.run(renewal)
                require(desk.keyboard[0] == colours["services"] and told()["follows"] is False
                        and told()["reason"] == "keyboard-behind",
                        f"refused the operator's colours, the keyboard shows {desk.keyboard} "
                        f"and reads {told()}")
                refuse.refusals = 0
                desk.run(1.0)
                require(desk.keyboard[0] == "123456" and told()["follows"] is True,
                        f"given back, the keyboard shows {desk.keyboard} and reads {told()}")
            desk.focus("0x20")
            desk.run(1.0)
            # An answer that fails leaves the colour of the window before.
            answers["0x10"] = None
            desk.focus("0x10")
            desk.run(renewal)
            require(desk.keyboard[0] == colours["services"] and told()["follows"] is False
                    and told()["reason"] == "keyboard-behind",
                    f"over a window nothing is known about, the keyboard shows {desk.keyboard} "
                    f"and reads {told()}")
            answers["0x10"] = detected("lab")
            desk.focus("0x10")
            desk.run(1.0)
            require(desk.keyboard[0] == colours["lab"] and told()["follows"] is True,
                    f"answered, the keyboard shows {desk.keyboard} and reads {told()}")
            desk.focus("0x20")
            desk.run(1.0)
            # No keyboard at all.
            with patch.object(accent, "nitro", lambda argv: None):
                desk.actuator.rgb_unavailable_until = 0.0
                answers["0x20"] = detected("dev")
                desk.run(3.0)
                require(told()["follows"] is False and told()["reason"] == "keyboard-unavailable",
                        f"without a keyboard it reads {told()}")
            for mode, reason in (("off", "rgb-mode-off"), ("system-trust", "rgb-mode-system-trust")):
                (desk.config / "rgb-mode").write_text(mode)
                desk.run(1.0)
                require(told()["follows"] is False and told()["reason"] == reason,
                        f"with the keyboard {mode} it reads {told()}")
            (desk.config / "rgb-mode").write_text("focus-trust")
            desk.set_theme("green")
            desk.run(1.0)
            require(told()["reason"] == "theme-not-trust-model" and not told()["follows"],
                    f"under another theme it reads {told()}")
        require(not record.exists(), "a stopped service still says the keyboard follows")
    # A fresh service says nothing it has not seen: the broker is asked first.
    with tempfile.TemporaryDirectory() as name:
        answers = {}
        desk = four_windows(accent, Path(name), answers, rgb_mode="focus-trust")
        desk.keyboard[:] = ["no", "keyboard"]
        with desk:
            desk.run(0.5)
            data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
            require(data["follows"] is False, f"an unconfirmed keyboard reads {data}")
    # One that is dark from the start is said to be.
    with tempfile.TemporaryDirectory() as name:
        desk = four_windows(accent, Path(name), {}, rgb_mode="focus-trust")
        desk.keyboard[4] = "0"
        with desk:
            desk.run(0.5)
            data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
            require(data["follows"] is False and data["reason"] == "keyboard-dark",
                    f"a dark keyboard reads {data}")


FIVE = {"0x10": "services", "0x20": "services", "0x30": "dev", "0x40": "host", "0x50": None}


def five_windows(tree) -> dict[str, dict]:
    """The windows of the operator's rule, on the resolver's own fake host."""
    tree.domain("srv-tz-01", 401, spice=("tcp", "5901"))
    tree.process(410, 1, "virt-viewer", argv=("virt-viewer", "srv-tz-01"))
    tree.connect_tcp(410, 5901)
    tree.terminal(420, 421, provenance_fixture.PTS_A)
    tree.ssh(422, 421, 421, "srv-tz-01", tty=provenance_fixture.PTS_A)
    (tree.repo / "vm-specs/sid.yml").write_text(yaml.safe_dump(
        {"name": "sid", "network_profile": "dev", "device_profile": "vfio",
         "looking_glass": True}))
    display = str(tree.spice / "sid.sock")
    tree.domain("sid", 402, spice=("unix", display), device=tree.device)
    tree.process(430, 1, "looking-glass-client", fds=(tree.device,),
                 argv=("looking-glass-client", "-F"))
    tree.connect_unix(430, display)
    tree.terminal(440, 441, provenance_fixture.PTS_B)
    surfaces = {
        "0x10": {"pid": 410, "app_id": "virt-viewer", "xwayland": False},
        "0x20": {"pid": 420, "app_id": "foot", "xwayland": False},
        "0x30": {"pid": 430, "app_id": "looking-glass-client", "xwayland": False},
        "0x40": {"pid": 440, "app_id": "foot", "xwayland": False},
        "0x50": {"pid": None, "app_id": "foot", "xwayland": False},
    }
    tree.bindings.update({surface["pid"]: [(window, True)] for window, surface in surfaces.items()
                          if surface["pid"] is not None})
    return surfaces


def check_every_window(accent, colours) -> None:
    """With the networks shown, each of five windows wears its own colour."""
    focus_marks()
    expected = {window: UNKNOWN_BORDER if identity is None else "#" + colours[identity]
                for window, identity in FIVE.items()}
    with tempfile.TemporaryDirectory(prefix="hyperlab-borders-") as name:
        root = Path(name)
        (root / "host").mkdir()
        tree = provenance_fixture.ProcTree(root / "host", provenance_fixture.load_module())
        surfaces = five_windows(tree)

        def resolve(surface):
            return tree.resolver.resolve(
                repo=tree.repo, surface=surface, registry={"version": 1, "entries": []},
                proc_root=tree.proc, runtime_dir=tree.runtime)

        compositor = Compositor(*FIVE)
        with Desk(accent, root, compositor, resolve, rgb_mode="focus-trust") as desk:
            desk.surfaces = surfaces
            desk.listed()
            desk.focus("0x20")
            desk.hold()
            desk.run(1.0)
            require(desk.colours() == expected, f"the windows wear {desk.colours()}")
            require(set(desk.actuator.state.receipts) == set(FIVE),
                    "a painted window has no receipt")
            saved = json.loads(desk.actuator.state.path.read_text())
            require(saved["painted"] == sorted(FIVE) and saved["receipts"] == compositor.stable,
                    f"the journal does not hold every painted window: {saved}")

            # Every order of focus: while they are shown, the service writes no
            # border at all, and the keyboard follows the focused window alone.
            for window in ("0x10", "0x30", "0x20", "0x40", "0x50", "0x30", "0x10", "0x40", "0x20"):
                writes = len(compositor.writes)
                desk.focus(window)
                desk.run(0.2)
                require(compositor.writes[writes:] == [] and compositor.drawn() == expected,
                        f"moving focus to {window} wrote {compositor.writes[writes:]} and "
                        f"left {compositor.drawn()}")
                identity = FIVE[window]
                require(desk.keyboard[:4] == (["123456", "234567", "345678", "456789"]
                                              if identity is None else [colours[identity]] * 4),
                        f"the keyboard shows {desk.keyboard} for {window}")

            # A window that changes answer without focus: SSH starts inside
            # the plain foot, then ends. Grey is off a window that reaches a
            # Machine within a second.
            started = desk.clock[0]
            tree.ssh(442, 441, 441, "sid", tty=provenance_fixture.PTS_B)
            writes = len(compositor.writes)
            desk.run(1.0)
            require(compositor.writes[writes:] == [set_border(accent, "0x40", "#" + colours["dev"])]
                    and compositor.history[-1][0] - started <= 1.0,
                    f"SSH in a foot without focus wrote {compositor.writes[writes:]}")
            tree.remove(442)
            writes = len(compositor.writes)
            desk.run(accent.REFRESH_DETECTED_SECONDS + 0.2)
            require(compositor.writes[writes:] == [
                set_border(accent, "0x40", "#" + colours["host"])],
                f"the ended session's window wrote {compositor.writes[writes:]}")

            # A new window is asked at once, without a focus event.
            tree.terminal(460, 461, provenance_fixture.PTS_C)
            tree.ssh(462, 461, 461, "lab-01", tty=provenance_fixture.PTS_C)
            tree.bindings[460] = [("0x60", True)]
            surfaces["0x60"] = {"pid": 460, "app_id": "foot", "xwayland": False}
            compositor.open("0x60")
            desk.listed()
            desk.run(0.5)
            require(desk.colours() == {**expected, "0x60": "#" + colours["lab"]},
                    f"after a window opened the windows wear {desk.colours()}")
            # Closing it drops its receipt and touches nothing else.
            writes = len(compositor.writes)
            compositor.close("0x60")
            desk.listed()
            saved = json.loads(desk.actuator.state.path.read_text())
            require(set(saved["receipts"]) == set(saved["painted"]) == set(FIVE)
                    and "0x60" not in desk.borders.rows and compositor.writes[writes:] == [],
                    f"a closed window left {saved}")

            # A restart after a crash, and another theme, give every border
            # back to the theme; trust-model then paints them all again.
            def restored(what: str) -> None:
                require(all(compositor.overrides[w] == THEME_BORDER for w in FIVE),
                        f"{what} left {compositor.overrides}")
                require(not desk.actuator.state.painted
                        and not json.loads(desk.actuator.state.path.read_text())["painted"],
                        f"{what} left the journal painted")

            desk.actuator.state.close()
            desk.start()
            restored("a restart")
            desk.listed()
            desk.focus("0x10")
            desk.hold()
            desk.run(1.0)
            require(desk.colours() == expected, f"after a restart they wear {desk.colours()}")
            desk.set_theme("green")
            desk.run(0.1)
            restored("another theme")
            asked, writes = len(desk.worker.asked), len(compositor.writes)
            desk.run(5.0)
            require(len(desk.worker.asked) == asked and len(compositor.writes) == writes,
                    "another theme still asks about windows without focus, or paints them")
            # Meanwhile one of them changed: its old answer is never shown.
            tree.remove(422)
            desk.set_theme("trust-model")
            back = desk.clock[0]
            desk.run(1.0)
            require(desk.colours() == {**expected, "0x20": "#" + colours["host"]},
                    f"back in trust-model they wear {desk.colours()}")
            seen = [colour for at, who, colour in compositor.history if who == "0x20" and at >= back]
            require(seen == [UNKNOWN_BORDER, "#" + colours["host"]],
                    f"after the other theme 0x20 showed {seen}: an answer from before it")
        require(all(compositor.overrides[w] == THEME_BORDER for w in FIVE),
                f"a stopped service left {compositor.overrides}")


def check_host_borders(accent, colours) -> None:
    """Host grey on a border stands for a proof less than a second old."""
    grey = "#" + colours["host"]
    detected = {"resolved": True, "trust": "dev", "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "guest_metadata_authoritative": False}
    unverified = {"resolved": False, "trust": None, "surface_class": "unverified-window",
                  "reason": "unregistered-window", "guest_metadata_authoritative": False}
    spoiled = {**unverified, "transport_refusal": "process-tree-changed"}

    def desk_of(root: Path, count: int, answer: dict) -> Desk:
        windows = [hex(0x100 + i) for i in range(count)]
        compositor = Compositor(*windows)
        desk = Desk(accent, root, compositor, lambda surface: answer[surface["window_id"]],
                    held=True)
        desk.surfaces = {w: {"pid": 500 + i, "app_id": "foot", "xwayland": False}
                         for i, w in enumerate(windows)}
        answer.update(dict.fromkeys(windows, HOST_WINDOW))
        return desk

    def grey_seconds(desk: Desk, window: str, since: float) -> float:
        """How long after `since` this border last showed Host."""
        last = [(at, colour) for at, who, colour in desk.compositor.history if who == window][-1]
        return (desk.clock[0] if last[1] == grey else last[0]) - since

    for what in ("hangs", "hangs with focus elsewhere", "dies"):
        with tempfile.TemporaryDirectory() as name:
            answer: dict = {}
            with desk_of(Path(name), 2, answer) as desk:
                window = "0x100"
                desk.listed()
                desk.run(1.0)
                require(desk.colours() == {"0x100": grey, "0x101": grey},
                        f"Host windows without focus wear {desk.colours()}")
                # It keeps its grey as long as it is proven, without a write.
                writes = len(desk.compositor.writes)
                desk.run(20.0)
                require(len(desk.compositor.writes) == writes,
                        "a Host window's border flickered")
                asked = [at for at, who in desk.worker.asked if who == window][-8:]
                gaps = [b - a for a, b in zip(asked, asked[1:])]
                require(min(gaps) >= 0.45 and max(gaps) <= 0.75,
                        f"a Host window without focus is asked every {gaps} s")
                # Nothing answers any more: the grey goes by its own age.
                if what == "dies":
                    desk.worker.ask = lambda surface: False
                else:
                    desk.worker.seconds = {"0x100": 1e9, "0x101": 1e9}
                if what == "hangs with focus elsewhere":
                    desk.focus("0x101")
                proven = [at for at, who in desk.worker.asked if who == window][-1]
                desk.run(3.0)
                require(desk.compositor.colour(window) == UNKNOWN_BORDER
                        and grey_seconds(desk, window, proven) <= accent.HOST_EVIDENCE_MAX_AGE,
                        f"the resolver process {what}: grey stayed "
                        f"{grey_seconds(desk, window, proven):.3f} s")
                if what.startswith("hangs"):
                    # One that never answers is replaced, not waited for.
                    desk.run(accent.ANSWER_TIMEOUT_SECONDS)
                    require(desk.worker.stopped >= 1, "a hung resolver process was kept")
                    desk.worker.seconds = {}
                    desk.run(accent.REFRESH_UNVERIFIED_SECONDS + accent.ANSWER_TIMEOUT_SECONDS)
                    require(desk.colours() == {"0x100": grey, "0x101": grey},
                            f"the borders did not recover: {desk.colours()}")

    # Slow writes are counted in: many greys that expire together are all
    # gone before the first of them is a second old.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 7, answer) as desk:
            desk.compositor.write_seconds = 0.04
            desk.worker.seconds = dict.fromkeys(desk.surfaces, 0.02)
            desk.listed()
            desk.run(3.0)
            require(set(desk.colours().values()) == {grey}, f"seven Host windows: {desk.colours()}")
            desk.worker.ask = lambda surface: False
            proven = {who: at for at, who in desk.worker.asked}
            desk.run(2.0)
            late = {w: grey_seconds(desk, w, proven[w]) for w in desk.surfaces}
            require(max(late.values()) <= accent.HOST_EVIDENCE_MAX_AGE,
                    f"greys that expire together stayed {late}")

    # A scan spoiled by a process that came or went says nothing about the
    # window: its proof stands for the rest of its second, and no longer.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 1, answer) as desk:
            desk.listed()
            desk.run(2.0)
            writes = len(desk.compositor.writes)
            answer["0x100"] = spoiled
            spoilt = len(desk.worker.asked)
            while len(desk.worker.asked) == spoilt:
                desk.run(0.02)
            answer["0x100"] = HOST_WINDOW
            desk.run(2.0)
            require(len(desk.compositor.writes) == writes,
                    "one spoiled scan took a Host window's border away")
            answer["0x100"] = spoiled
            proven = [at for at, _ in desk.worker.asked][-1]
            desk.run(2.0)
            require(desk.compositor.colour("0x100") == UNKNOWN_BORDER
                    and grey_seconds(desk, "0x100", proven) <= accent.HOST_EVIDENCE_MAX_AGE,
                    "spoiled scans kept a Host border past its proof")
            # It never stands for anything but a Host proof.
            answer["0x100"] = detected
            desk.run(3.2)
            require(desk.compositor.colour("0x100") == "#" + colours["dev"], "the network is late")
            answer["0x100"] = spoiled
            desk.run(2.2)
            require(desk.compositor.colour("0x100") == UNKNOWN_BORDER,
                    "a spoiled scan kept a network colour")

    # More Host windows than one resolver process can prove within a second:
    # the same ones stay grey, the others read Unknown, none alternates, and no
    # grey is older than its second. One that closes makes room for another.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 8, answer) as desk:
            desk.worker.seconds = dict.fromkeys(desk.surfaces, 0.17)
            said: list[tuple[str, object]] = []
            with patch.object(accent, "emit", lambda event, payload: said.append((event, payload))):
                desk.listed()
                desk.run(10.0)
            shown = desk.colours()
            # The journal names what the border shows, one line for each write.
            lines = [payload for event, payload in said if event == "accent"]
            wrote = [colour for _, _, colour in desk.compositor.history]
            require(len(lines) == len(wrote) and all(
                (line["identity"] == "host") is (colour == grey)
                and (line["state"] == "resolved") is (colour == grey)
                for line, colour in zip(lines, wrote)),
                f"the journal says {lines} for {wrote}")
            # Shown first as Unknown while not answered, those left out keep
            # it: the service says once why.
            require(any(event == "host-border-capacity" for event, _ in said),
                    f"no line says that the proofs do not fit: {said}")
            greys = [w for w, colour in shown.items() if colour == grey]
            require(len(greys) == 2 and set(shown.values()) == {grey, UNKNOWN_BORDER},
                    f"eight slow Host windows wear {shown}")
            writes = len(desk.compositor.writes)
            desk.run(20.0)
            require(desk.colours() == shown and len(desk.compositor.writes) == writes,
                    "the choice of the Host windows that stay grey alternates")
            # The windows that do not fit are still asked: one that reaches a
            # Machine shows it.
            left_out = next(w for w in shown if w not in greys)
            answer[left_out] = detected
            desk.run(accent.REFRESH_UNVERIFIED_SECONDS + 2.0)
            require(desk.compositor.colour(left_out) == "#" + colours["dev"],
                    "a window past the capacity never took its network")
            answer[left_out] = HOST_WINDOW
            said.clear()
            with patch.object(accent, "emit", lambda event, payload: said.append((event, payload))):
                desk.run(accent.REFRESH_UNVERIFIED_SECONDS + 2.0)
            require(desk.compositor.colour(left_out) == UNKNOWN_BORDER
                    and ("accent", {"identity": None, "state": "capacity"}) in said,
                    f"no capacity record when a network gave way to a withheld proof: {said}")
            desk.compositor.close(greys[0])
            desk.listed()
            desk.run(2 * accent.REFRESH_UNVERIFIED_SECONDS + 2.0)
            require(list(desk.colours().values()).count(grey) == 2,
                    f"a closed Host window made no room: {desk.colours()}")

    # One expensive proof is asked for early enough to replace the last one.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 1, answer) as desk:
            desk.worker.seconds = {"0x100": 0.38}
            desk.listed()
            desk.run(5.0)
            writes = len(desk.compositor.writes)
            desk.run(20.0)
            require(desk.compositor.colour("0x100") == grey
                    and len(desk.compositor.writes) == writes,
                    "a Host window with a slow proof lost its grey")

    # Hidden windows: asked once, then not until they are on screen again, and
    # none of them shows a grey nobody renews.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 3, answer) as desk:
            answer["0x101"] = detected
            desk.hidden = ("0x101", "0x102")
            desk.listed()
            desk.run(5.0)
            asked = [who for _, who in desk.worker.asked]
            require(asked.count("0x101") == asked.count("0x102") == 0,
                    f"hidden windows were asked {asked}")
            require(desk.colours() == {"0x100": grey, "0x101": "theme", "0x102": "theme"},
                    f"with two hidden windows they wear {desk.colours()}")
            answer["0x101"] = unverified
            desk.hidden = ()
            desk.listed()
            desk.run(0.5)
            require(desk.colours() == {"0x100": grey, "0x101": UNKNOWN_BORDER, "0x102": grey},
                    f"windows back on screen wear {desk.colours()}")
            # Hidden again, the grey goes within its second.
            desk.hidden = ("0x102",)
            desk.listed()
            left = desk.clock[0]
            desk.run(2.0)
            require(grey_seconds(desk, "0x102", left) <= accent.HOST_EVIDENCE_MAX_AGE
                    and desk.compositor.colour("0x102") == "theme",
                    "a hidden window kept its grey")

    # A focused window whose reports void every answer of the focus loop is
    # still asked, so its border follows it.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 1, answer) as desk:
            desk.listed()
            desk.focus("0x100")
            desk.run(1.0)
            require(desk.compositor.colour("0x100") == grey, "the focused Host window is not grey")
            answer["0x100"] = detected
            began = desk.clock[0]
            while desk.clock[0] < began + 3.0:
                desk.focus("0x100")
                with patch.object(desk.actuator, "current", lambda token: False):
                    desk.actuator.apply()
                desk.borders.step()
                desk.clock[0] += 0.05
            require(grey_seconds(desk, "0x100", began) <= accent.HOST_EVIDENCE_MAX_AGE
                    and desk.compositor.colour("0x100") == "#" + colours["dev"],
                    f"a window that voids its answers wears {desk.colours()}")


    # The focused window's proof is renewed by the focus loop, and has to come
    # in time as well: a slow one is asked for earlier, makes room for itself
    # among the others, or reads Unknown. Its border never alternates.
    for seconds, write_seconds, greys in ((0.32, 0.03, 4), (0.36, 0.05, 3), (0.6, 0.02, 3)):
        with tempfile.TemporaryDirectory() as name:
            answer = {}
            with desk_of(Path(name), 4, answer) as desk:
                what = f"a focused proof of {seconds} s, with writes of {write_seconds} s,"
                desk.compositor.write_seconds = write_seconds
                desk.focus_seconds = seconds
                desk.listed()
                desk.focus("0x100")
                desk.run(10.0)
                shown, writes = desk.colours(), len(desk.compositor.writes)
                desk.run(20.0)
                require(len(desk.compositor.writes) == writes,
                        f"{what} wrote {len(desk.compositor.writes) - writes} borders in 20 s")
                require(desk.colours() == shown
                        and list(shown.values()).count(grey) == greys
                        and (shown["0x100"] == grey) is (seconds < 0.5),
                        f"{what} left {shown}")

    # A focused window is on screen, whatever a list from before says.
    with tempfile.TemporaryDirectory() as name:
        answer = {}
        with desk_of(Path(name), 1, answer) as desk:
            desk.hidden = ("0x100",)
            desk.listed()
            desk.focus("0x100")
            desk.run(1.0)
            require(desk.compositor.colour("0x100") == grey,
                    "a focused window listed as hidden lost its grey")


class Paced:
    """A desk whose proofs take what a check says, in both resolvers.

    `seconds` maps the moment a proof is asked for to how long it takes. One
    later than a second is refused, as the resolver does, or arrives all the
    same when `refused` is False: the service judges its age by itself.
    """

    STALE = {**UNPLACED, "transport_refusal": "host-evidence-stale"}

    def __init__(self, accent, root: Path, *windows: str, refused: bool = True,
                 **options) -> None:
        self.grey = accent.load_trust_map(MAP)["host"]
        self.refused = refused
        self.seconds = lambda _at: 0.05
        self.answers: dict[str, object] = dict.fromkeys(windows, HOST_WINDOW)
        self.compositor = Compositor(*windows)
        self.desk = desk = Desk(accent, root, self.compositor,
                                lambda surface: self.answers[surface["window_id"]],
                                **{"rgb_mode": "focus-trust", **options})
        desk.surfaces = {window: {"pid": pid, "app_id": "foot", "xwayland": False}
                         for pid, window in enumerate(windows, 7)}
        # What the keyboard showed, from when, and what the service said.
        self.keyboard: list[tuple[float, str]] = []
        self.said: list[tuple[str, dict]] = []
        # Whether the keyboard and the focused border told different things.
        self.apart: list[float] = []
        plain = desk.nitro

        def nitro(argv):
            answer = plain(argv)
            if argv[0] == "rgb":
                self.keyboard.append((desk.clock[0], argv[2]))
            return answer

        desk.patches = (desk.patches[0], patch.object(accent, "nitro", nitro),
                        patch.object(accent, "emit",
                                     lambda event, payload: self.said.append((event, payload))),
                        *desk.patches[2:])

    def __enter__(self) -> "Paced":
        desk = self.desk
        desk.__enter__()
        resolve, ask, apply = desk.resolve_focused, desk.worker.ask, desk.actuator.apply

        def answer(value: object, taken: float) -> object:
            late = value == HOST_WINDOW and taken >= 1.0 and self.refused
            return self.STALE if late else value

        def resolve_focused(surface):
            desk.focus_seconds = self.seconds(desk.clock[0])
            return answer(resolve(surface), desk.focus_seconds)

        def asked(surface):
            taken = desk.worker.seconds[surface["window_id"]] = self.seconds(desk.clock[0])
            taken_up = ask(surface)
            ready, value = desk.worker.pending
            desk.worker.pending = ready, answer(value, taken)
            return taken_up

        def passed():
            apply()
            window = self.compositor.focused
            if window and (self.desk.keyboard[0] == self.grey) != (
                    self.compositor.colour(window) == "#" + self.grey):
                self.apart.append(desk.clock[0])

        desk.resolve_focused, desk.worker.ask, desk.actuator.apply = resolve_focused, asked, passed
        desk.listed()
        return self

    def __exit__(self, *exc) -> None:
        self.desk.__exit__(*exc)

    def late_once(self, taken: float = 1.2) -> float:
        """The next proofs asked for in a moment take this long; since when."""
        start = self.desk.clock[0]
        self.seconds = lambda at: taken if at < start + 0.55 else 0.05
        return start

    def moves(self, window: str, since: float) -> tuple[list[float], list[float]]:
        """When the keyboard and this border turned Host (+) or stopped to (-)."""
        def turns(rows: list[tuple[float, str]], grey: str) -> list[float]:
            found, was = [], None
            for at, colour in rows:
                now = colour == grey
                if was is not None and now is not was and at >= since:
                    found.append(at if now else -at)
                was = now
            return found
        return (turns(self.keyboard, self.grey),
                turns([(at, colour) for at, who, colour in self.compositor.history
                       if who == window], "#" + self.grey))

    def shows(self, window: str) -> tuple[str, str]:
        return self.desk.keyboard[0], self.compositor.colour(window)

    def waits(self) -> list[float]:
        return [payload["seconds"] for event, payload in self.said if event == "host-return-waits"]


def check_host_return(accent, colours) -> None:
    """A Host colour that went for a late proof comes back once they hold.

    It goes within its second as before. The keyboard and the border of the
    focused window get it back together, after five seconds of proofs in time,
    then ten, twenty and forty at most; a minute without a late one is five
    again. The wait is the window's own and holds nothing back but Host.
    """
    grey, dev = colours["host"], colours["dev"]
    host, waiting = (grey, "#" + grey), ("123456", UNKNOWN_BORDER)
    require((accent.HOST_RETURN_SECONDS, accent.HOST_RETURN_LIMIT_SECONDS,
             accent.HOST_CALM_SECONDS) == (5.0, 40.0, 60.0), "the waits are not 5 s to 40 s")

    def loses(bench: Paced, window: str, taken: float = 1.2) -> float:
        """One late proof; when the last of the two colours went."""
        since = bench.late_once(taken)
        bench.desk.run(3.0)
        keyboard, border = bench.moves(window, since)
        require(len(keyboard) == len(border) == 1 and keyboard[0] < 0 and border[0] < 0,
                f"one proof of {taken} s moved the keyboard at {keyboard} and the border at "
                f"{border}, from {since}")
        require(bench.shows(window) == waiting, f"without Host it shows {bench.shows(window)}")
        return max(-keyboard[0], -border[0])

    def returns(bench: Paced, window: str, gone: float, wait: float) -> None:
        """It comes back once, on both, when the proofs held for this long."""
        bench.desk.run(gone + wait - 0.1 - bench.desk.clock[0])
        require(bench.shows(window) == waiting,
                f"{wait} s were to pass, and before that it shows {bench.shows(window)}")
        bench.desk.run(1.5)
        keyboard, border = bench.moves(window, gone + 1e-6)
        require(bench.shows(window) == host and len(keyboard) == len(border) == 1,
                f"after {wait} s of proofs it shows {bench.shows(window)}: the keyboard moved at "
                f"{keyboard}, the border at {border}, from {gone}")

    # 1. One late proof: refused by the resolver, or late by the service's own
    # clock. One departure and one return, together.
    for refused, taken in ((True, 1.2), (False, 1.2), (False, 1.7)):
        with tempfile.TemporaryDirectory() as name, \
                Paced(accent, Path(name), "0x7", refused=refused) as bench:
            bench.desk.focus("0x7")
            bench.desk.run(3.0)
            require(bench.shows("0x7") == host, f"a Host window shows {bench.shows('0x7')}")
            del bench.apart[:]
            returns(bench, "0x7", loses(bench, "0x7", taken), 5.0)
            require(not bench.apart, f"keyboard and border disagreed at {bench.apart}")
            bench.desk.run(30.0)
            require(bench.shows("0x7") == host and bench.waits() == [5.0],
                    f"one wait was told as {bench.waits()}")

    # Each alone does the same: the border with the keyboard left to the
    # operator, and the keyboard where the compositor colours no window.
    for backend, mode, alone in (("hyprland", "off", 1), ("sway", "focus-trust", 0)):
        with tempfile.TemporaryDirectory() as name, \
                patch.dict(os.environ, HYPERLAB_COMPOSITOR_BACKEND=backend,
                           SWAYSOCK="/run/user/test/sway-session.sock"), \
                Paced(accent, Path(name), "0x7", rgb_mode=mode) as bench:
            bench.desk.focus("0x7")
            bench.desk.run(3.0)
            require(bench.shows("0x7")[alone] == host[alone], f"alone it shows {bench.shows('0x7')}")
            since = bench.late_once()
            bench.desk.run(20.0)
            moved = bench.moves("0x7", since)
            require(not moved[1 - alone] and len(moved[alone]) == 2
                    and 5.0 <= sum(moved[alone]) <= 6.5 and bench.waits() == [5.0],
                    f"on {backend}, keyboard mode {mode}, one late proof moved {moved}")
            if backend == "sway":
                # The loop itself wakes too late: no answer says so.
                bench.desk.run(60.0)
                bench.desk.clock[0] += 1.0
                bench.desk.actuator.apply()
                require(bench.desk.keyboard[0] == "123456" and bench.waits() == [5.0, 5.0],
                        f"after a second without a proof the keyboard shows "
                        f"{bench.desk.keyboard}, waits {bench.waits()}")

    # Proofs that have become too slow for the border take the keyboard's
    # colour too, and both wait until they fit again.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
        desk = bench.desk
        desk.focus("0x7")
        desk.run(3.0)
        for taken in (0.35, 0.43):
            bench.seconds = lambda _at, taken=taken: taken
            desk.run(5.0)
        require(bench.shows("0x7") == host, f"slow proofs in time left {bench.shows('0x7')}")
        del bench.apart[:]
        start = desk.clock[0]
        bench.seconds = lambda at, start=start: 0.47 if at < start + 0.5 else 0.43
        desk.run(12.0)
        require(bench.shows("0x7") == waiting and not bench.apart,
                f"proofs too slow for the border left {bench.shows('0x7')}, apart at "
                f"{bench.apart[:5]}")
        bench.seconds = lambda _at: 0.05
        desk.run(4.0)
        require(bench.shows("0x7") == host and not bench.apart and bench.waits() == [5.0],
                f"proofs that fit again left {bench.shows('0x7')}, apart at {bench.apart[:5]}, "
                f"waits {bench.waits()}")

    # Looking whether the session is locked reads the whole process table, most
    # slowly on a busy host. No grey waits for it, neither the one whose loss
    # it decides about nor another that runs out at the same time.
    def slow(bench: Paced) -> None:
        bench.desk.clock[0] += 0.1
        looks.append(bench.desk.clock[0])

    for backend, mode, shown, case in (
            ("sway", "focus-trust", False, "refused"), ("sway", "focus-trust", False, "expired"),
            ("hyprland", "off", False, "refused"), ("hyprland", "off", False, "expired"),
            ("hyprland", "off", False, "capacity"), ("hyprland", "focus-trust", True, "expired")):
        went = []
        for costs in (False, True):
            looks: list[float] = []
            with tempfile.TemporaryDirectory() as name, \
                    patch.dict(os.environ, HYPERLAB_COMPOSITOR_BACKEND=backend,
                               SWAYSOCK="/run/user/test/sway-session.sock"), \
                    Paced(accent, Path(name), "0x7", "0x8", rgb_mode=mode, held=shown) as bench:
                desk = bench.desk
                desk.focus("0x7")
                desk.run(3.0)
                for taken in (0.35, 0.43) if case == "capacity" else ():
                    bench.seconds = lambda _at, taken=taken: taken
                    desk.run(5.0)
                if costs:
                    for screen in (desk.actuator.covered, desk.borders.covered):
                        screen.again = lambda bench=bench: bool(slow(bench))
                since = desk.clock[0]
                if case == "expired":
                    # Nothing answers, or the loop wakes too late.
                    desk.clock[0] += 0.96 if backend == "sway" else 0.92
                    (desk.actuator.apply if backend == "sway" else desk.borders.step)()
                elif case == "capacity":
                    bench.seconds = lambda at, since=since: 0.47 if at < since + 0.6 else 0.05
                    desk.run(2.0)
                else:
                    # Refused after a second, before the painter has to act.
                    bench.answers["0x7"] = {**Paced.STALE}
                    desk.run(0.6)
                went.append((bench.moves("0x7", since), bench.moves("0x8", since)[1]))
                require(bench.waits() == [5.0] and bool(looks) is costs,
                        f"{case} on {backend}: waits {bench.waits()}, looked at {looks}")
        require(went[0] == went[1] and (went[0][0][0] or went[0][0][1]),
                f"{case} on {backend}: the greys went at {went[0]}, and at {went[1]} when the "
                "look for a lock takes 0.1 s")

    # A good proof that comes in while another border is written, after the late
    # one's grey went, does not bring it back before its wait began.
    with tempfile.TemporaryDirectory() as name, \
            Paced(accent, Path(name), "0x7", "0x8", rgb_mode="off", held=True) as bench:
        desk = bench.desk
        desk.focus("0x7")
        desk.run(3.0)
        plain, since = bench.compositor.command, desk.clock[0] + 0.92

        def reported(argv):
            if argv[1] == "focus-accent-set" and argv[2] == "0x8":
                desk.borders.report({**desk.surfaces["0x7"], "window_id": "0x7"}, HOST_WINDOW,
                                    desk.clock[0], 0.05)
            return plain(argv)

        desk.clock[0] = since
        with patch.object(accent, "run_command", reported):
            desk.borders.step()
        border = bench.moves("0x7", since)[1]
        require(len(border) == 1 and border[0] < 0 and bench.waits() == [5.0]
                and bench.moves("0x8", since)[1],
                f"a proof during another write moved the border at {border}, waits {bench.waits()}")

    # The painter begins a wait while the focus loop asks the broker: the grey
    # it was about to write is not written.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
        desk = bench.desk
        desk.focus("0x7")
        desk.run(3.0)
        desk.actuator.rgb_applied = None  # To be written again.
        plain, begun = accent.nitro, []

        def meanwhile(argv):
            if argv == ["status"] and not begun:
                begun.append(desk.borders.returns.gone(
                    {**desk.surfaces["0x7"], "window_id": "0x7"}))
            return plain(argv)

        written = len(bench.keyboard)
        with patch.object(accent, "nitro", meanwhile):
            desk.actuator.apply()
        require(begun == [True] and grey not in [row[1] for row in bench.keyboard[written:]],
                f"with a wait begun during the status call the keyboard got "
                f"{bench.keyboard[written:]}")

    # The focus moves while the keyboard gives a late proof's grey back: the
    # colour went with the focus, and neither window has to wait.
    with tempfile.TemporaryDirectory() as name, \
            patch.dict(os.environ, HYPERLAB_COMPOSITOR_BACKEND="sway",
                       SWAYSOCK="/run/user/test/sway-session.sock"), \
            Paced(accent, Path(name), "0x7", "0x8") as bench:
        desk = bench.desk
        desk.focus("0x7")
        desk.run(3.0)
        plain = accent.nitro

        def moved_away(argv):
            if desk.compositor.focused == "0x7":
                desk.focus("0x8")
            return plain(argv)

        bench.answers["0x7"] = Paced.STALE
        with patch.object(accent, "nitro", moved_away):
            desk.run(1.0)
        require(desk.compositor.focused == "0x8" and desk.keyboard[0] == grey
                and not bench.waits(),
                f"after the focus moved the keyboard shows {desk.keyboard}, waits {bench.waits()}")

    # 2. Late every other second for half a minute: one departure, no return
    # until the proofs hold, and one line for the one wait.
    for refused in (True, False):
        with tempfile.TemporaryDirectory() as name, \
                Paced(accent, Path(name), "0x7", refused=refused) as bench:
            bench.desk.focus("0x7")
            bench.desk.run(3.0)
            start = bench.desk.clock[0]
            bench.seconds = lambda at, start=start: 1.2 if int(at - start) % 2 == 0 else 0.05
            bench.desk.run(30.0)
            keyboard, border = bench.moves("0x7", start)
            require(len(keyboard) == len(border) == 1 and bench.shows("0x7") == waiting,
                    f"proofs late every other second moved the keyboard at {keyboard} and the "
                    f"border at {border}")
            bench.seconds = lambda _at: 0.05
            bench.desk.run(4.5)
            require(bench.shows("0x7") == waiting, "it came back before the proofs held for 5 s")
            bench.desk.run(3.0)
            require(bench.shows("0x7") == host and bench.waits() == [5.0],
                    f"once they hold it shows {bench.shows('0x7')}, after waits {bench.waits()}")

    # 3. Each further loss waits twice as long, forty seconds at most, until a
    # minute passes without a late proof.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
        bench.desk.focus("0x7")
        bench.desk.run(3.0)
        for wait in (5.0, 10.0, 20.0, 40.0, 40.0):
            returns(bench, "0x7", loses(bench, "0x7"), wait)
        bench.desk.run(60.0)
        returns(bench, "0x7", loses(bench, "0x7"), 5.0)
        require(bench.waits() == [5.0, 10.0, 20.0, 40.0, 40.0, 5.0],
                f"the waits were told as {bench.waits()}")

    # 4. An SSH session that starts during the wait shows at its first answer,
    # and the wait does not end early for it.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
        bench.desk.focus("0x7")
        bench.desk.run(3.0)
        loses(bench, "0x7")
        bench.answers["0x7"] = detected("dev")
        bench.desk.run(accent.REFRESH_HOST_SECONDS + 0.1)
        require(bench.shows("0x7") == (dev, "#" + dev),
                f"a network that began during the wait shows {bench.shows('0x7')}")
        bench.answers["0x7"] = HOST_WINDOW
        bench.desk.run(accent.REFRESH_DETECTED_SECONDS + 1.0)
        require(bench.shows("0x7") == waiting, "the session's end cut the wait short")
        bench.desk.run(6.0)
        require(bench.shows("0x7") == host, f"after the session it shows {bench.shows('0x7')}")

    # 5. The wait is the window's own: another Host window shows at its first
    # good proof, and the first one goes on waiting when the focus returns.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7", "0x8") as bench:
        desk = bench.desk
        desk.focus("0x7")
        desk.run(3.0)
        loses(bench, "0x7")
        desk.focus("0x8")
        desk.run(0.2)
        require(bench.shows("0x8") == host,
                f"another Host window waits for the first one: {bench.shows('0x8')}")
        desk.run(2.0)
        desk.focus("0x7")
        desk.run(0.2)
        require(bench.shows("0x7") == waiting,
                f"back on the first window it shows {bench.shows('0x7')}")
        desk.run(4.4)
        require(bench.shows("0x7") == waiting,
                "the time without the focus counted as time in which its proofs held")
        desk.run(1.4)
        require(bench.shows("0x7") == host and bench.waits() == [5.0],
                f"its wait never ended: {bench.shows('0x7')}, {bench.waits()}")
        # With the networks shown it still waits, whoever has the focus.
        loses(bench, "0x7")
        desk.focus("0x8")
        desk.hold()
        desk.run(3.0)
        require(desk.colours() == {"0x7": UNKNOWN_BORDER, "0x8": "#" + grey},
                f"with the networks shown the windows wear {desk.colours()}")
        # Away for longer than a minute, a long wait is a short one again.
        desk.press()
        require(bench.waits() == [5.0, 10.0], f"the waits did not grow: {bench.waits()}")
        desk.run(accent.HOST_CALM_SECONDS)
        desk.focus("0x7")
        desk.run(4.5)
        require(bench.shows("0x7") == waiting, "a minute elsewhere ended the wait")
        desk.run(1.5)
        require(bench.shows("0x7") == host,
                f"after a minute without a late proof the wait is not 5 s: {bench.waits()}")
        loses(bench, "0x7")
        # Closed, its address and process taken by a new window: that one is new.
        bench.compositor.close("0x7")
        bench.compositor.open("0x7", "c7")
        desk.listed()
        desk.focus("0x7")
        desk.run(0.3)
        require(bench.shows("0x7") == host,
                f"a new window took over a closed one's wait: {bench.shows('0x7')}")

    # What takes the colour away without a late proof costs no wait: the lock,
    # panels that are off, another theme, a session that began and ended.
    for what in ("locker_runs", "value", "theme", "session"):
        with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
            desk = bench.desk
            desk.focus("0x7")
            desk.run(3.0)

            def turn(on: bool, desk=desk, bench=bench, what=what) -> None:
                if what == "theme":
                    desk.set_theme("green" if on else "trust-model")
                elif what == "session":
                    bench.answers["0x7"] = detected("dev") if on else HOST_WINDOW
                else:
                    for screen in (desk.actuator.covered, desk.borders.covered):
                        setattr(screen, what, on)

            turn(True)
            desk.run(20.0)
            require(bench.shows("0x7") != host, f"{what}: the Host colour stayed")
            turn(False)
            desk.run(accent.REFRESH_DETECTED_SECONDS + 0.2)
            require(bench.shows("0x7") == host and not bench.waits(),
                    f"{what}: afterwards it shows {bench.shows('0x7')}, waits {bench.waits()}")

    # The proof of before runs out just after another theme took the borders.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
        bench.desk.focus("0x7")
        bench.desk.run(3.0)
        bench.desk.set_theme("green")
        bench.desk.clock[0] += 0.95
        bench.desk.borders.step()
        require(bench.compositor.colour("0x7") == "theme" and not bench.waits(),
                f"another theme cost a wait: {bench.waits()}")

    # Where nobody says that a window closed, the oldest waits are forgotten.
    returns_of = accent.HostReturn()
    with patch.object(accent, "emit", lambda _event, _payload: None):
        for pid in range(1, 3 * accent.MAX_HOST_WAITS):
            surface = {"pid": pid, "window_id": "0x7"}
            require(returns_of.gone(surface) and returns_of.waits(surface),
                    f"window {pid} does not wait")
            # Both loops can find the same loss: it is one.
            require(not returns_of.gone(surface)
                    and returns_of.windows[returns_of.key(surface)].seconds == 5.0,
                    "one loss told by both loops counted twice")
    require(len(returns_of.windows) == accent.MAX_HOST_WAITS,
            f"{len(returns_of.windows)} waits are kept")

    # The painter can see that a proof runs out while the focus loop waits for
    # the next one, and the focus loop can be told first: each wakes the other.
    with tempfile.TemporaryDirectory() as name, Paced(accent, Path(name), "0x7") as bench:
        borders = bench.desk.borders
        bench.desk.focus("0x7")
        bench.desk.run(3.0)
        borders.heard()
        bench.desk.clock[0] += 0.95
        borders.step()
        ready = select.select([borders.told_read], [], [], 0)[0]
        require(ready and bench.compositor.colour("0x7") == UNKNOWN_BORDER,
                "the painter took the grey away and did not tell the focus loop")
        bench.desk.actuator.apply()
        require(bench.shows("0x7") == waiting
                and not select.select([borders.told_read], [], [], 0)[0],
                f"told, the focus loop left {bench.shows('0x7')}")

    # Whatever a busy host does: the two never disagree, no grey outlives its
    # proof, and nothing moves more often than the waits allow.
    for seed in range(4):
        dice = random.Random(seed)
        with tempfile.TemporaryDirectory() as name, \
                Paced(accent, Path(name), "0x7", refused=seed % 2 == 0) as bench:
            desk = bench.desk
            desk.focus("0x7")
            desk.run(2.0)
            start = desk.clock[0]
            bench.seconds = lambda _at, dice=dice: dice.choice((0.05,) * 12 + (0.2, 0.4, 0.7, 1.3))
            del bench.apart[:]
            desk.run(300.0)
            keyboard, border = bench.moves("0x7", start)
            require(not bench.apart,
                    f"seed {seed}: keyboard and border disagreed at {bench.apart[:5]}")
            require(len(keyboard) == len(border) and len(border) <= 30,
                    f"seed {seed}: in 300 s the keyboard moved {len(keyboard)} times and the "
                    f"border {len(border)}")


def check_answer_during_write(accent, colours) -> None:
    """An answer that comes in while a border is written is shown as admitted.

    The focus loop reports from its own thread at any time; the painter takes
    in what came in before each write. An SSH that ended in the focused window
    turns it Host while the painter writes another window's border: the next
    border of the focused window is Host grey, not Unknown for want of room.
    The networks are held shown, so the other window's border is written.
    """
    grey, dev = "#" + colours["host"], "#" + colours["dev"]
    detected = {"resolved": True, "trust": "dev", "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "guest_metadata_authoritative": False}
    unverified = {"resolved": False, "trust": None, "surface_class": "unverified-window",
                  "reason": "unregistered-window", "guest_metadata_authoritative": False}
    with tempfile.TemporaryDirectory() as name:
        answer = {"0x100": detected, "0x101": detected}
        compositor = Compositor("0x100", "0x101")
        desk = Desk(accent, Path(name), compositor, lambda surface: answer[surface["window_id"]])
        desk.surfaces = {"0x100": {"pid": 500, "app_id": "foot", "xwayland": False},
                         "0x101": {"pid": 501, "app_id": "foot", "xwayland": False}}
        said: list[tuple[str, object]] = []
        reported: list[float] = []

        def command(argv: list[str]) -> subprocess.CompletedProcess[str]:
            result = compositor.command(argv)
            if argv[1].startswith("focus-accent-") and argv[2] == "0x101" and not reported:
                # The focus loop's answer, handed over during this write.
                answer["0x100"] = HOST_WINDOW
                reported.append(desk.clock[0])
                desk.borders.report(
                    accent.question({**desk.surfaces["0x100"], "window_id": "0x100"}),
                    HOST_WINDOW, desk.clock[0], 0.01)
            return result

        with desk:
            desk.listed()
            desk.focus("0x100")
            desk.hold()
            desk.run(1.0)
            require(desk.colours() == {"0x100": dev, "0x101": dev},
                    f"two windows on dev wear {desk.colours()}")
            answer["0x101"] = unverified
            with patch.object(accent, "run_command", command), \
                    patch.object(accent, "emit",
                                 lambda event, payload: said.append((event, payload))):
                began = desk.clock[0]
                while not reported and desk.clock[0] < began + 2 * accent.REFRESH_DETECTED_SECONDS:
                    desk.run(0.05)
                require(bool(reported), "the other window's border was never written")
                desk.run(0.5)
            after = [colour for at, window, colour in compositor.history
                     if window == "0x100" and at >= reported[0]]
            require(after == [grey],
                    f"a Host answer that came in during a write showed {after}")
            states = [payload for event, payload in said if event == "accent"]
            require({"identity": None, "state": "capacity"} not in states,
                    f"one Host window that fits was said not to: {states}")


def questions_about(desk) -> list[str]:
    """Record each window the focus loop asks about from now on."""
    asked: list[str] = []
    resolve = desk.resolve_focused

    def counted(surface):
        asked.append(surface["window_id"])
        return resolve(surface)

    desk.resolve_focused = counted
    return asked


def check_new_titles(accent, colours) -> None:
    """A title is not another window: it voids nothing and costs no proof."""
    for reads, value, colour in (("Host", HOST_WINDOW, colours["host"]),
                                 ("a Machine", {**provenance("services"),
                                                "surface_class": "detected-guest"},
                                  colours["services"])):
        for seconds in (0.05, 0.25):
            with tempfile.TemporaryDirectory() as name, \
                    Desk(accent, Path(name), Compositor("0x7"), lambda _surface, value=value: value,
                         rgb_mode="focus-trust") as desk:
                desk.surfaces["0x7"] = {"pid": 7, "app_id": "foot", "xwayland": False}
                desk.listed()
                desk.focus("0x7")
                desk.run(3.0)
                desk.focus_seconds = seconds
                asked, worked = questions_about(desk), len(desk.worker.asked)
                written, keyboard = len(desk.compositor.writes), list(desk.keyboard)
                require(keyboard[:4] == [colour] * 4
                        and desk.colours() == {"0x7": "#" + colour},
                        f"a window that reads {reads} shows {desk.colours()} and {keyboard}")
                desk.run(20.0)
                quiet = len(asked)
                # Ten titles a second, each reported twice as Hyprland does.
                for step in range(200):
                    desk.surfaces["0x7"]["title"] = str(step)
                    desk.focus("0x7")
                    desk.focus("0x7")
                    desk.run(0.1)
                    require(desk.keyboard == keyboard and len(desk.compositor.writes) == written,
                            f"new titles changed the colours of a window that reads {reads}: "
                            f"{desk.colours()}, {desk.keyboard}")
                titled = len(asked) - quiet
                require(titled <= 20 / accent.REFRESH_HOST_SECONDS + 1
                        and (reads != "Host" or titled <= quiet + 2)
                        and len(desk.worker.asked) == worked,
                        f"in 20 s, 400 reports of a window that reads {reads} asked {titled} "
                        f"times, {quiet} without them, and {len(desk.worker.asked) - worked} "
                        "times in the resolver process")
    # A shell renames its window as it starts a command. One that the host could
    # not place is then asked about within half a second, not after its three.
    reads = {"resolved": False, "trust": None, "surface_class": "unverified-window",
             "reason": "unregistered-window", "guest_metadata_authoritative": False}
    with tempfile.TemporaryDirectory() as name, \
            Desk(accent, Path(name), Compositor("0x7"), lambda _surface: reads,
                 rgb_mode="focus-trust") as desk:
        desk.surfaces["0x7"] = {"pid": 7, "app_id": "foot", "xwayland": False}
        desk.listed()
        desk.focus("0x7")
        desk.run(0.2)
        require(desk.keyboard[0] == "123456", f"an unplaced window shows {desk.keyboard}")
        reads = {**provenance("dev"), "surface_class": "detected-guest"}
        desk.surfaces["0x7"]["title"] = "ssh dev-01"
        desk.focus("0x7")
        desk.run(accent.REFRESH_HOST_SECONDS + 0.1)
        require(desk.keyboard[0] == colours["dev"] and desk.colours() == {"0x7": "#" + colours["dev"]},
                f"half a second after a new title the window shows {desk.colours()} and "
                f"{desk.keyboard}")


def check_moving_focus(accent, colours) -> None:
    """What a journal shows when the focus moves, and when it does not.

    A keyboard that alternates between a network and the operator's colours
    while no border changes is the focus going back and forth between two
    windows that each keep their colour.
    """
    answers = {"0x7": {**provenance("services"), "surface_class": "detected-guest"},
               "0x8": {"resolved": False, "trust": None, "surface_class": "unverified-window",
                       "reason": "unregistered-window", "guest_metadata_authoritative": False}}
    for moves in (True, False):
        told: list[tuple[str, object]] = []
        with tempfile.TemporaryDirectory() as name, \
                patch.object(accent, "emit", lambda event, payload, told=told:
                             told.append((event, payload.get("identity")))), \
                Desk(accent, Path(name), Compositor("0x7", "0x8"),
                     lambda surface: answers[surface["window_id"]],
                     rgb_mode="focus-trust", held=True) as desk:
            for pid, window in enumerate(answers, 7):
                desk.surfaces[window] = {"pid": pid, "app_id": "foot", "xwayland": False}
            desk.listed()
            desk.focus("0x8")
            desk.run(1.0)
            desk.focus("0x7")
            desk.run(5.0)
            del told[:]
            for step in range(4):
                desk.focus("0x8" if moves and step % 2 == 0 else "0x7")
                desk.run(2.0)
            require(told == ([("rgb", None), ("rgb", "services")] * 2 if moves else []),
                    f"with the focus {'moving' if moves else 'still'} the journal says {told}")


def check_covered(accent, colours) -> None:
    """Locked, or with the panels off, no Host proof is asked for.

    With the panels off the keyboard can still be seen, and keeps a Machine's
    colour. Locked it shows the operator's own: the host's lock screen asks for
    a password, a fullscreen guest can draw one, and only the guest's may have
    a network's colour under it.
    """
    unknown = {"resolved": False, "trust": None, "surface_class": "unverified-window",
               "reason": "unregistered-window", "guest_metadata_authoritative": False}
    network = {**provenance("dev"), "surface_class": "detected-guest"}
    answers = {"0x7": HOST_WINDOW, "0x8": HOST_WINDOW, "0x9": network, "0xa": unknown}
    grey = "#" + colours["host"]
    for locked, (focused, colour, again) in itertools.product((False, True), (
            ("0x7", colours["host"], 0), ("0x9", colours["dev"], 29), ("0xa", "123456", 0))):
        how = "locked" if locked else "with the panels off"
        with tempfile.TemporaryDirectory() as name, \
                Desk(accent, Path(name), Compositor(*answers),
                     lambda surface: answers[surface["window_id"]],
                     rgb_mode="focus-trust", held=True) as desk:
            for pid, window in enumerate(answers, 7):
                desk.surfaces[window] = {"pid": pid, "app_id": "foot", "xwayland": False}
            desk.listed()
            desk.focus(focused)
            desk.run(5.0)
            shown = {"0x7": grey, "0x8": grey, "0x9": "#" + colours["dev"], "0xa": UNKNOWN_BORDER}
            require(desk.colours() == shown and desk.keyboard[0] == colour,
                    f"in sight the desk shows {desk.colours()} and {desk.keyboard}")
            asked = questions_about(desk)

            def cover(on: bool, desk=desk, what="locker_runs" if locked else "value") -> None:
                for screen in (desk.actuator.covered, desk.borders.covered):
                    setattr(screen, what, on)

            def told(desk=desk) -> tuple[bool, str]:
                data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
                return data["follows"], data["reason"]

            follows = (False, "session-locked") if locked else (True, "focus-trust")
            cover(True)
            desk.run(1.0)
            require(desk.colours() == {**shown, "0x7": UNKNOWN_BORDER, "0x8": UNKNOWN_BORDER},
                    f"out of sight a Host grey outlived its proof: {desk.colours()}")
            del asked[:]
            worked = len(desk.worker.asked)
            desk.run(60.0)
            require(len(desk.worker.asked) == worked and set(asked) <= {"0x9"}
                    and again <= len(asked) <= again + 2,
                    f"{how}, with {focused} focused, the loop asked about {asked} and the "
                    f"resolver process {len(desk.worker.asked) - worked} times")
            require(desk.keyboard[0] == ("123456" if locked or focused == "0x7" else colour),
                    f"{how}, over {focused}, the keyboard shows {desk.keyboard}")
            require(told() == follows, f"{how} the keyboard record says {told()}")
            # One that takes the focus meanwhile is asked about once: only its
            # answer says whether the keyboard has a network to show.
            del asked[:]
            desk.focus("0x8")
            desk.run(3.0)
            require(asked == ["0x8"], f"out of sight, a newly focused Host window cost {asked}")
            require(len(desk.worker.asked) == worked and desk.keyboard[0] == "123456",
                    f"a Host window focused out of sight left {desk.keyboard}")
            desk.focus(focused)
            desk.run(3.0)
            cover(False)
            desk.run(accent.UNCOVERED_CHECK_SECONDS + 0.5)
            require(desk.colours() == shown and desk.keyboard[0] == colour
                    and told() == (True, "focus-trust"),
                    f"back in sight the desk shows {desk.colours()} and {desk.keyboard}, "
                    f"and the record says {told()}")
    # A window that keeps changing its application name voids every answer
    # about it, but not this: the lock does not depend on what has the focus.
    with tempfile.TemporaryDirectory() as name, \
            Desk(accent, Path(name), Compositor("0x9"), lambda _surface: network,
                 rgb_mode="focus-trust") as desk:
        desk.surfaces["0x9"] = {"pid": 9, "app_id": "foot", "xwayland": False}
        desk.listed()
        desk.focus("0x9")
        desk.run(1.0)
        require(desk.keyboard[0] == colours["dev"], f"in sight the keyboard shows {desk.keyboard}")
        names = itertools.count()

        def renamed() -> None:
            desk.surfaces["0x9"]["app_id"] = f"foot-{next(names)}"
            desk.focus("0x9")

        record = desk.root / "runtime" / accent.KEYBOARD_STATUS
        desk.actuator.refresh_inputs = renamed
        desk.actuator.covered.locker_runs = True
        waits: list[float] = []
        sleep = desk.actuator.wait_seconds
        desk.actuator.wait_seconds = lambda: waits.append(sleep()) or waits[-1]
        said = 0.0
        for _ in range(3):
            desk.run(1.0 if not said else accent.KEYBOARD_STATUS_SECONDS + 0.5)
            require(desk.keyboard[0] == "123456",
                    "locked over a window that keeps its answers away the keyboard shows "
                    f"{desk.keyboard}")
            data = json.loads(record.read_text())
            require(data["follows"] is False and data["reason"] == "session-locked"
                    and data["written_at"] > said,
                    f"locked over such a window the keyboard record says {data}")
            said = data["written_at"]
        # Short sleeps are the last one before each renewal, not a loop.
        short = sum(wait < 0.05 for wait in waits)
        require(short <= 12, f"over such a window the loop did not sleep {short} times in 22 s")
        # Unlocked, the same window still keeps every answer away: what is said
        # is renewed, and is not that the keyboard shows its network.
        desk.actuator.covered.locker_runs = False
        del waits[:]
        desk.run(2 * accent.KEYBOARD_STATUS_SECONDS + 1.0)
        data = json.loads(record.read_text())
        short = sum(wait < 0.05 for wait in waits)
        require(data["follows"] is False and data["written_at"] > said and short <= 12,
                f"over a window without an answer the record says {data}, and the loop did not "
                f"sleep {short} times in 21 s")
    # The broker refuses the colours given back once, then works; or it was
    # away before, and the service meant to leave it alone for a minute. The
    # lock screen shows no network for longer than the documents say.
    for case in ("too soon", "away", "away before"):
        answer = [network]
        with tempfile.TemporaryDirectory() as name, \
                Desk(accent, Path(name), Compositor("0x9"),
                     lambda _surface, answer=answer: answer[0],
                     rgb_mode="focus-trust") as desk:
            desk.surfaces["0x9"] = {"pid": 9, "app_id": "foot", "xwayland": False}
            desk.listed()
            desk.focus("0x9")
            desk.run(1.0)
            refuse = Refusing(desk, 1, TOO_SOON if case == "too soon" else None)
            with patch.object(accent, "nitro", refuse):
                if case == "away before":
                    answer[0] = {**network, "trust": "services"}
                    desk.run(3.0)
                    require(len(refuse.writes) == 1 and desk.keyboard[0] == colours["dev"],
                            f"the broker was asked at {refuse.writes}")
                desk.actuator.covered.locker_runs = True
                locked_at = desk.clock[0]
                desk.run(3.0)
                require(desk.keyboard[0] == "123456",
                        f"with the broker {case}, 3 s after the lock the keyboard shows "
                        f"{desk.keyboard}, asked at {refuse.writes} and locked at {locked_at}")
    # One that stays away is asked less and less often, never less than every
    # five seconds, for as long as the host is locked.
    with tempfile.TemporaryDirectory() as name, \
            Desk(accent, Path(name), Compositor("0x9"), lambda _surface: network,
                 rgb_mode="focus-trust") as desk:
        desk.surfaces["0x9"] = {"pid": 9, "app_id": "foot", "xwayland": False}
        desk.listed()
        desk.focus("0x9")
        desk.run(1.0)
        refuse = Refusing(desk, -1, None)
        with patch.object(accent, "nitro", refuse):
            desk.actuator.covered.locker_runs = True
            desk.run(60.0)
            gaps = [b - a for a, b in zip(refuse.writes, refuse.writes[1:])]
            require(gaps and gaps[0] <= 1.1 and max(gaps) <= 5.6 and len(gaps) <= 20,
                    f"a broker that stays away was asked after {gaps}")
            refuse.refusals = 0
            desk.run(5.6)
            require(desk.keyboard[0] == "123456", f"back again it shows {desk.keyboard}")
        # Unlocking needs a write too. While it is refused the keyboard shows
        # the operator's own colours, not the window's network.
        refuse = Refusing(desk)
        with patch.object(accent, "nitro", refuse):
            desk.actuator.covered.locker_runs = False
            said = 0.0
            for _ in range(3):
                desk.run(accent.KEYBOARD_STATUS_SECONDS + 0.5)
                data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
                require(desk.keyboard[0] == "123456" and data["follows"] is False
                        and data["reason"] == "keyboard-behind" and data["written_at"] > said,
                        f"unlocked and refused, the keyboard shows {desk.keyboard} and reads {data}")
                said = data["written_at"]
            refuse.refusals = 0
            desk.run(1.0)
            data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
            require(desk.keyboard[0] == colours["dev"] and data["follows"] is True,
                    f"unlocked and written, the keyboard shows {desk.keyboard} and reads {data}")
        # The broker misses the question asked at the lock, and the host is
        # unlocked over the same guest before the next attempt.
        misses = [None]
        with patch.object(accent, "nitro", lambda argv: (
                misses.pop() if misses else desk.nitro(argv))):
            desk.actuator.covered.locker_runs = True
            desk.actuator.apply()
            desk.actuator.covered.locker_runs = False
            desk.run(3.0)
            data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
            require(not misses and desk.keyboard[0] == colours["dev"] and data["follows"] is True,
                    f"after a miss at the lock dev got {desk.keyboard} and the record says {data}")
        # The operator's colours landed but the reply never came. Unlock
        # before the next attempt and leave the same guest focused.
        def lost_restore(argv):
            result = desk.nitro(argv)
            return result if argv[0] == "status" else None

        with patch.object(accent, "nitro", lost_restore):
            desk.actuator.covered.locker_runs = True
            desk.actuator.apply()
        require(desk.keyboard[0] == "123456", "the unacknowledged restore never landed")
        desk.actuator.covered.locker_runs = False
        desk.run(3.0)
        data = json.loads((desk.root / "runtime" / accent.KEYBOARD_STATUS).read_text())
        require(desk.keyboard[0] == colours["dev"] and data["follows"] is True,
                f"after a lost lock reply, dev got {desk.keyboard} and the record says {data}")
    # system-trust shows the host's own claim, whatever has the focus: there a
    # network's colour never said whose window it is, and the ring stays.
    with tempfile.TemporaryDirectory() as name, \
            Desk(accent, Path(name), Compositor("0x9"), lambda _surface: network,
                 rgb_mode="system-trust") as desk:
        desk.actuator.on_trust(json.dumps({"known": True, "claimed": True, "class": "dev",
                                           "identity": "dev", "level": 2}))
        desk.run(1.0)
        before = list(desk.keyboard)
        require(before[0] == colours["dev"], f"system-trust shows {before}")
        desk.actuator.covered.locker_runs = True
        desk.run(5.0)
        require(desk.keyboard == before, f"locked, system-trust changed {before} to {desk.keyboard}")


def check_covered_facts(accent) -> None:
    """What says that no window can be seen, and that nothing else does."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        connectors, proc = root / "drm", root / "proc"
        for pid, program in (("1", "/usr/bin/init"), ("20", "/usr/bin/foot"), ("30", "")):
            (proc / pid).mkdir(parents=True)
            if program:
                (proc / pid / "exe").symlink_to(program)
        (proc / "self").mkdir()
        (proc / "self/exe").symlink_to(accent.LOCKERS[0])

        def connector(where: str, status: str, dpms: str | None) -> None:
            (connectors / where).mkdir(parents=True, exist_ok=True)
            (connectors / where / "status").write_text(status + "\n")
            (connectors / where / "dpms").unlink(missing_ok=True)
            if dpms is not None:
                (connectors / where / "dpms").write_text(dpms + "\n")

        def covered() -> bool:
            return accent.RealCovered(proc, connectors).now()

        require(not covered(), "a host without a display counts as covered")
        for panel, other, expected in (
                (("connected", "On"), ("disconnected", "Off"), False),
                (("connected", "Off"), ("disconnected", "Off"), True),
                (("connected", "Off"), ("connected", "On"), False),
                (("connected", "Off"), ("connected", "Off"), True),
                (("connected", "Standby"), ("disconnected", "Off"), False),
                (("disconnected", "Off"), ("disconnected", "Off"), False),
                # What cannot be read is not off.
                (("connected", "Off"), ("connected", None), False)):
            connector("card1-eDP-1", *panel)
            connector("card2-HDMI-A-1", *other)
            require(covered() is expected,
                    f"with the panel {panel} and another display {other} the windows are "
                    f"{'covered' if not expected else 'in sight'}")
        connector("card1-eDP-1", "connected", "On")
        connector("card2-HDMI-A-1", "disconnected", "Off")
        for locker in accent.LOCKERS:
            clock = [1000.0]
            with patch.object(accent.time, "monotonic", lambda clock=clock: clock[0]):
                screen = accent.RealCovered(proc, connectors)
                require(not screen.now(), "a session without a locker is locked")
                (proc / "40").mkdir()
                (proc / "40/exe").symlink_to(locker)
                # What was seen last stands for a moment. A proof that runs out
                # just after the lock began needs to know better.
                require(not screen.now() and screen.again() and screen.now(),
                        f"a look at this moment does not find {locker}")
                clock[0] += accent.COVERED_CHECK_SECONDS
                require(screen.now() and screen.session_locked(),
                        f"{locker} does not lock the session")
                # A locked session whose panels went off is still locked, and
                # panels that are off without a locker lock nothing.
                connector("card1-eDP-1", "connected", "Off")
                clock[0] += accent.COVERED_CHECK_SECONDS
                require(screen.now() and screen.session_locked(),
                        f"with the panels off {locker} no longer counts as a lock")
                # The same PID is another program by now.
                (proc / "40/exe").unlink()
                (proc / "40/exe").symlink_to("/usr/bin/foot")
                clock[0] += accent.UNCOVERED_CHECK_SECONDS
                require(screen.now() and not screen.session_locked(),
                        "panels that are off count as a lock")
                connector("card1-eDP-1", "connected", "On")
                clock[0] += accent.UNCOVERED_CHECK_SECONDS
                require(not screen.now(), f"the session stayed locked without {locker}")
            shutil.rmtree(proc / "40")
    script = text(ROOT / "roles/host_desktop_common/files/privatestack-lock.sh")
    require({Path(program).name for program in accent.LOCKERS}
            == set(re.findall(r"\b(?:hypr|sway)lock\b", script)),
            "the lockers are not the ones the lock command runs")


def check_steady_service() -> None:
    """The real loop and its processes for a minute: no colour moves."""
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tests/fixtures/steady_host_grey.py"), "60"],
        capture_output=True, text=True, timeout=300, check=False)
    require(result.returncode == 0, f"the steady service: {result.stdout}{result.stderr}")
    print(result.stdout, end="")


def check_refused_writes(accent, colours) -> None:
    """A grey the compositor would not take back goes soon after it answers again."""
    dev, services = ({**provenance(trust), "surface_class": "detected-guest",
                      "reason": "detected-transport-resolved"} for trust in ("dev", "services"))
    for what, before, after, soon in (
        ("a Host window", HOST_WINDOW, dev, True),
        ("a network", services, dev, False),
    ):
        for restarted in (False, True):
            answer = {"0x1": before}
            compositor = Compositor("0x1")
            with tempfile.TemporaryDirectory() as name, Desk(
                    accent, Path(name), compositor,
                    lambda surface, answer=answer: answer[surface["window_id"]],
                    held=True) as desk:
                desk.surfaces = {"0x1": {"pid": 7, "app_id": "foot", "xwayland": False}}
                desk.listed()
                desk.run(5.0)
                first = compositor.colour("0x1")
                answer["0x1"] = after
                compositor.code = 1
                if restarted:
                    # What the window wears is then known to nobody.
                    desk.actuator.state.close()
                    desk.start()
                    desk.listed()
                passes = []
                step = desk.borders.step
                desk.borders.step = lambda passes=passes, step=step: (passes.append(1), step())
                refused = len(compositor.writes)
                desk.run(40.0)
                refused = len(compositor.writes) - refused
                require(compositor.colour("0x1") == first, "a refused write landed")
                require(len(passes) < 200, f"{what}: {len(passes)} passes in 40 s of refusals")
                compositor.code = 0
                back = desk.clock[0]
                desk.run(70.0)
                changed = [at for at, _, _ in compositor.history if at >= back]
                require(changed and compositor.colour("0x1") == "#" + colours["dev"],
                        f"{what}: the border never recovered")
                # Nothing says Host for longer than it must; the rest may wait.
                if soon or restarted:
                    require(changed[0] - back <= accent.TICK_SECONDS + 0.1,
                            f"{what}{' over a restart' if restarted else ''} kept its colour "
                            f"{changed[0] - back:.1f} s after the compositor answered again")
                else:
                    require(refused <= 8, f"{what}: {refused} writes in 40 s of refusals")


def check_random_desk(accent, colours, seeds: range = range(3)) -> None:
    """Whatever happens, no border shows Host a second after its window last was.

    The networks are shown and hidden again at random as well.
    """
    grey = "#" + colours["host"]
    kinds = (HOST_WINDOW, HOST_WINDOW, provenance("dev"),
             {"resolved": False, "trust": None, "surface_class": "unverified-window",
              "reason": "unregistered-window", "guest_metadata_authoritative": False},
             {"resolved": False, "trust": None, "surface_class": "unverified-window",
              "reason": "unregistered-window", "guest_metadata_authoritative": False,
              "transport_refusal": "process-tree-changed"}, None)
    for seed in seeds:
        dice = random.Random(seed)
        answer: dict[str, object] = {"": {**HOST_WINDOW, "reason": "no-focused-client"}}
        host_until: dict[str, float] = {}
        with tempfile.TemporaryDirectory() as name:
            compositor = Compositor()
            desk = Desk(accent, Path(name), compositor,
                        lambda surface, answer=answer: answer[surface["window_id"]])
            compositor.write_seconds = dice.choice((0.005, 0.02, 0.04))
            plain = compositor.command

            def command(argv, plain=plain, compositor=compositor, dice=dice):
                if argv[1].startswith("focus-accent"):
                    compositor.code = 1 if dice.random() < 0.02 else 0
                return plain(argv)

            desk.patches = (patch.object(accent, "run_command", command), *desk.patches[1:])
            number = 0x100
            with desk:
                for _ in range(120):
                    event = dice.random()
                    live = list(compositor.stable)
                    if event < 0.12 and len(live) < 14 or not live:
                        number += 1
                        window = hex(number)
                        compositor.open(window)
                        answer[window] = dice.choice(kinds)
                        desk.worker.seconds[window] = dice.choice((0.03, 0.06, 0.2, 0.35))
                        desk.surfaces[window] = {"pid": number, "app_id": "x", "xwayland": False}
                        desk.listed()
                    elif event < 0.18:
                        compositor.close(dice.choice(live))
                        desk.listed()
                    elif event < 0.45:
                        window = dice.choice(live)
                        if answer[window] is HOST_WINDOW:
                            host_until[window] = desk.clock[0]
                        answer[window] = dice.choice(kinds)
                    elif event < 0.7:
                        desk.focus_seconds = dice.choice((0.0, 0.05, 0.2, 0.35))
                        desk.focus(dice.choice([*live, ""]))
                    elif event < 0.8:
                        desk.hidden = tuple(w for w in live if dice.random() < 0.3)
                        desk.listed()
                    elif event < 0.83:
                        desk.set_theme(dice.choice(("green", "trust-model", "trust-model")))
                    elif event < 0.9:
                        desk.press()
                    end = desk.clock[0] + dice.choice((0.05, 0.3, 1.5))
                    while desk.clock[0] < end:
                        desk.run(0.02)
                        for window in compositor.stable:
                            since = (desk.clock[0] if answer[window] is HOST_WINDOW
                                     else host_until.get(window, 0.0))
                            # A refused write is tried again after a moment.
                            refused = desk.borders.rows[window].retry_at
                            require(compositor.colour(window) != grey
                                    or desk.clock[0] - since <= 1.0 + 0.1
                                    + (accent.TICK_SECONDS if refused else 0.0),
                                    f"seed {seed}: {window} shows Host "
                                    f"{desk.clock[0] - since:.3f} s after it last was")
                desk.set_theme("trust-model")
                compositor.command = plain
                desk.hidden = ()
                desk.listed()
                while desk.borders.showing != "held":
                    desk.press()
                desk.run(70.0)
                for window in compositor.stable:
                    identity, _ = accent.focus_identity(answer[window])
                    wanted = {UNKNOWN_BORDER if identity is None else "#" + colours[identity]}
                    if answer[window] is HOST_WINDOW:
                        wanted.add(grey)
                    require(compositor.colour(window) in wanted,
                            f"seed {seed}: {window} settled on {compositor.colour(window)}, "
                            f"not {wanted}")


def check_receipt_bound(accent) -> None:
    """Receipts are bounded, and no write reaches a window without one."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        bound = accent.MAX_BORDER_RECEIPTS
        windows = [hex(i) for i in range(1, bound + 10)]
        compositor = Compositor(*windows)
        compositor.stable = {w: format(int(w, 16) + 1000, "x") for w in windows}
        dev = provenance("dev")
        with Desk(accent, root, compositor, lambda surface: dev, held=True) as desk:
            desk.surfaces = {w: {"pid": 7, "app_id": "x", "xwayland": False} for w in windows}
            state = desk.actuator.state
            desk.focus("0x1")
            desk.run(0.1)
            desk.focus("0x2")
            desk.run(0.1)
            require(set(state.receipts) == {"0x1", "0x2"}, "two windows had no receipts")
            # One closes; the other's address is taken by another window.
            compositor.close("0x1")
            compositor.close("0x2")
            compositor.open("0x2", "ffff")
            desk.actuator.on_focus("null")
            writes = len(compositor.writes)
            desk.listed()
            require(not state.receipts and not state.painted
                    and len(compositor.writes) == writes,
                    "closed/reused addresses remained eligible")
            desk.run(4.0)
            require(len(state.receipts) == bound and state.painted == set(state.receipts)
                    and set(compositor.overrides) == set(state.receipts),
                    f"{len(state.receipts)} receipts for {len(compositor.overrides)} borders")
            require(json.loads(state.path.read_text())["receipts"] == state.receipts,
                    "the journal is not what was painted")
            # A window past the bound is left alone, without a retry storm, and
            # takes the first receipt that gets free.
            writes, reads = len(compositor.writes), compositor.reads
            desk.run(30.0)
            require(len(compositor.writes) == writes and compositor.reads == reads,
                    "windows past the bound cost writes")
            gone = next(iter(state.receipts))
            compositor.close(gone)
            desk.listed()
            desk.run(0.1)
            require(len(state.receipts) == bound and gone not in state.receipts
                    and len(compositor.writes) == writes + 1,
                    "a free receipt was not used")

            # Another theme gives all of them back, once each. From then on
            # they follow the palette rewritten in place, as the compositor
            # itself would: it has no way back to its own border.
            palettes = root / "palettes"
            shutil.copytree(MAP.parent, palettes / "trust-model")
            module = palettes / "trust-model/hyperlab-palette-hyprland.lua"
            desk.borders.palette_root = palettes
            stamps = iter(range(1, 100))

            def rewrite(old: str, new: str) -> None:
                source = module.read_text()
                require(old in source, f"the palette has no {old}")
                module.write_text(source.replace(old, new))
                os.utime(module, ns=(time.time_ns() + next(stamps) * 10**9,) * 2)

            desk.set_theme("green")
            writes = len(compositor.writes)
            desk.run(0.1)
            require(len(compositor.writes) == writes + bound and not state.painted
                    and all(compositor.overrides[w] == THEME_BORDER for w in state.receipts),
                    "another theme did not give back every border once")
            for border in ("123456ff", "abcdefff", "d0d7deff"):
                rewrite(re.search(r'active_border = "rgba\([0-9a-f]{8}\)"', module.read_text())
                        .group(), f'active_border = "rgba({border})"')
                writes = len(compositor.writes)
                desk.run(0.1)
                require(len(compositor.writes) == writes + bound and all(
                    compositor.overrides[w] == ("#" + border, THEME_BORDER[1])
                    for w in state.receipts), "borders given back do not follow the palette")
            # Under trust-model only the tone of Unknown comes from the palette.
            desk.set_theme("trust-model")
            desk.run(4.0)
            require(all(compositor.colour(w) == "#5b8cff" for w in state.receipts),
                    "trust-model did not paint the windows again")
            writes = len(compositor.writes)
            rewrite('active_border = "rgba(d0d7deff)"', 'active_border = "rgba(123456ff)"')
            desk.run(1.0)
            require(len(compositor.writes) == writes, "a network colour followed the palette")
            rewrite('active_border = "rgba(123456ff)"', 'active_border = "rgba(d0d7deff)"')

            # What comes in during a write is taken before the next one.
            compositor.close(next(iter(state.receipts)))
            desk.listed()
            desk.set_theme("green")
            armed = [True]
            plain = compositor.command

            def command(argv):
                if armed[0] and argv[1].startswith("focus-accent"):
                    armed[0] = False
                    desk.set_theme("trust-model")
                    desk.borders.focus("0x20")
                return plain(argv)

            with patch.object(accent, "run_command", command):
                desk.borders.step()
            require(desk.borders.focused == "0x20", "a report waited for every border")
            desk.run(4.0)
            require(all(compositor.colour(w) == "#5b8cff" for w in state.receipts),
                    "a theme that came back during a write left borders behind")

            # A missing or malformed palette costs no compositor call, and what
            # is on screen can still be taken back with the last one read.
            desk.borders.palette_root = root / "missing"
            before = len(compositor.writes), compositor.reads
            desk.run(30.0)
            require((len(compositor.writes), compositor.reads) == before,
                    "a missing palette spawned a retry storm")
            path = desk.borders.palette_root / "trust-model/hyperlab-palette-hyprland.lua"
            path.parent.mkdir(parents=True)
            path.write_text('bad palette\nactive_border = "rgba(7ee787ff)"')
            desk.run(30.0)
            require((len(compositor.writes), compositor.reads) == before,
                    "an invalid palette spawned a retry storm")
            desk.set_theme("green")
            desk.run(0.1)
            require(not state.painted and all(compositor.overrides[w] == THEME_BORDER
                                              for w in state.receipts),
                    "a malformed palette left trust colours under another theme")
            path.write_text(module.read_text().replace("d0d7deff", "7ee787ff"))
            os.utime(path, ns=(time.time_ns() + 10**11,) * 2)
            desk.run(0.1)
            require(all(compositor.overrides[w] == ("#7ee787ff", THEME_BORDER[1])
                        for w in state.receipts), "a repaired palette was not read again")
            path.write_text(module.read_text())
            os.utime(path, ns=(time.time_ns() + 2 * 10**11,) * 2)
            desk.run(0.1)

            # A compositor that refuses every write is asked again less and
            # less often, and the receipts stay.
            desk.set_theme("trust-model")
            compositor.code = 1
            desk.run(0.5)
            before = len(compositor.writes)
            desk.run(600.0)
            require(len(compositor.writes) - before <= 20 * bound
                    and len(state.receipts) == bound,
                    f"{len(compositor.writes) - before} refused writes in ten minutes")
            compositor.code = 0
            desk.run(accent.BORDER_RETRY_LIMIT_SECONDS + 1)
            require(all(compositor.colour(w) == "#5b8cff" for w in state.receipts),
                    "the borders did not recover from a compositor that refused")

            # A list of windows that cannot be read changes nothing.
            rows, writes = dict(desk.borders.rows), len(compositor.writes)
            good = json.loads(compositor.listing(desk.surfaces))
            for wrong in ("", "null", "{}", '{"windows": {}}', "[]"):
                desk.borders.on_windows(wrong)
            for change in ({"window_id": "bad;ipc"}, {"stable_id": "G"}, {"pid": True},
                           {"pid": "7"}, {"app_id": None}, {"visible": 1}, {"window_id": None}):
                desk.borders.on_windows(json.dumps(
                    {"windows": [{**good["windows"][0], **change}]}))
            desk.borders.on_windows(json.dumps({"windows": good["windows"][:1] * 2}))
            require(desk.borders.rows == rows and len(compositor.writes) == writes,
                    "a malformed list of windows was used")
        # Oversized on-disk state is rejected, not replayed or silently evicted.
        record = root / "runtime/focus-accent-state.json"
        receipts = {hex(i): format(i, "x") for i in range(1, 1000)}
        for stored in ({"schema": 3, "window": None, "neutralized": receipts},
                       {"schema": 4, "painted": sorted(receipts), "receipts": receipts}):
            record.write_text(json.dumps({"backend": "hyprland", "instance": "contract-instance",
                                          **stored}))
            record.chmod(0o600)
            with patch.object(accent, "run_command", side_effect=AssertionError("unsafe IPC")):
                a = accent.Actuator(ROOT, root / "config", root / "runtime/registry.json",
                                    root / "state")
                require(not a.state.receipts and not a.state.painted,
                        "oversized persisted history accepted")
                a.shutdown()


def check_static() -> None:
    adapter = text(ADAPTER)

    for marker in (
        "focus-accent-set|focus-accent-clear)",
        "${window} =~ ^0x[0-9a-f]{1,16}$",
        'for colour in "${active}" "${inactive}"; do',
        "${colour} =~ ^#[0-9a-f]{6}([0-9a-f]{2})?$",
        "exit 3",
        'window = \\"stableid:${stable}\\"',
        "window-identities-json",
    ):
        require(marker in adapter, f"adapter accent contract lost: {marker}")

    sway_branch = adapter[adapter.index("focus-accent-set|focus-accent-clear)"):]
    sway_branch = sway_branch[:sway_branch.index("hyprland)")]
    require("run_swaymsg" not in sway_branch and "client.focused" not in sway_branch,
            "Sway gained a global, focus-following accent")

    bridge = text(BRIDGE)
    require('exec "${python}" -I -B "${actuator}" --repo "${checkout}" run' in bridge
            and "[[ $# -eq 1 && ( $1 == run || $1 == show-networks ) ]] || usage" in bridge,
            "accent bridge lost its fixed exec")
    check_show_networks_bridge(bridge)

    unit = text(UNIT)
    require("PartOf=graphical-session.target" in unit
            and "ExecStart=/usr/local/bin/privatestack-focus-accent run" in unit,
            "accent unit is not bound to the graphical session")

    tasks = text(TASKS)
    for marker in (
        "dest: /usr/local/bin/privatestack-focus-accent",
        "dest: /etc/systemd/user/hyperlab-focus-accent.service",
        "graphical-session.target.wants/hyperlab-focus-accent.service",
    ):
        require(marker in tasks, f"accent deployment lost: {marker}")

    stage = yaml.safe_load(text(GROUP_VARS))["host_desktop_common_shell_stage"]
    require(stage["keyboard_rgb_default_mode"] == "off"
            and stage["keyboard_rgb_modes"] == ["off", "system-trust", "focus-trust"],
            "RGB mode contract changed")

    theme = text(THEME)
    require("valid_rgb_mode \"${value}\" || value=off" in theme
            and "rgb-mode-toggle) toggle_rgb_mode ;;" in theme,
            "theme controller lost the RGB mode setting")

    require('"rgb-mode-toggle": (\n        "/usr/local/bin/privatestack-theme",\n'
            '        "rgb-mode-toggle",' in text(SHELL_ACTIONS),
            "shell action does not map to the theme controller")

    shared = "\n".join(text(p) for p in QML.glob("*.qml"))
    for forbidden in ("hyperlab-nitro-control", "focus-accent", "focus_accent",
                      "active_border", "set_prop"):
        require(forbidden not in shared,
                f"presentation QML gained accent or RGB authority: {forbidden}")

    tool = text(TOOL)
    require("--scope\", \"runtime\"" in tool and '\"--scope\", \"persistent\"' not in tool,
            "the actuator may write persistent RGB")
    require(re.search(r"hyperlab-rgb-map\.json", tool) is not None,
            "the actuator does not read the rendered trust map")

    machine = text(MACHINE_ACTIONS)
    require('"emulated-recovery" if vfio is True' in machine,
            "VFIO console semantics are not bridge-derived")

    state = text(QML / "ShellState.qml")
    pane = text(QML / "MachineContextPane.qml")
    require('const displays = ["primary", "emulated-recovery", "unknown"];' in state,
            "console display class is not validated")
    require('"Recovery console"' in pane
            and "desktop is on Looking Glass or the GPU output" in pane,
            "VFIO console wording lost")


def check_show_networks_bridge(bridge: str) -> None:
    """The key's command signals the service's main process and asks the shell.

    The two programs it runs are replaced by recorders; one that fails does
    not keep the other from being told, and the command reports it.
    """
    systemctl, qs = "/usr/bin/systemctl", "/usr/bin/qs"
    require(bridge.count(systemctl) == 1 and bridge.count(qs) == 1,
            "the accent bridge runs other programs than the reviewed two")
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        log = root / "calls"
        script = root / "bridge.sh"
        programs = {}
        for program in (systemctl, qs):
            fake = root / Path(program).name
            fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "{program} $*" >> "{log}"\n'
                            f'exit "${{FAIL_{fake.name.upper()}:-0}}"\n')
            fake.chmod(0o755)
            programs[program] = str(fake)
        script.write_text(bridge.replace(systemctl, programs[systemctl])
                          .replace(qs, programs[qs]))
        told = [f"{systemctl} --user kill --kill-whom=main --signal=SIGUSR1 "
                "hyperlab-focus-accent.service",
                f"{qs} -c hyperlab ipc call networks show"]
        for failing, code in ((None, 0), ("SYSTEMCTL", 1), ("QS", 1)):
            log.unlink(missing_ok=True)
            env = {**os.environ, **({f"FAIL_{failing}": "1"} if failing else {})}
            result = subprocess.run(["bash", str(script), "show-networks"], env=env,
                                    capture_output=True, text=True, check=False)
            calls = log.read_text().splitlines() if log.exists() else []
            require(result.returncode == code and calls == told,
                    f"show-networks with {failing or 'nothing'} failing: "
                    f"{result.returncode} {calls}")
        # The service ignores the key until it listens: a press while it
        # starts must not end it. The interpreter it becomes says what it
        # inherited.
        pointer, python = "/etc/hyperlabctl/checkout", "/usr/bin/python3"
        require(bridge.count(pointer) == 1 and bridge.count(python) == 1,
                "the accent bridge reads another checkout or runs another interpreter")
        checkout = root / "checkout"
        (checkout / "tools").mkdir(parents=True)
        (checkout / "tools/focus_accent.py").write_text("")
        (root / "pointer").write_text(f"{checkout}\n")
        fake = root / "python3"
        fake.write_text(f'#!/bin/sh\ngrep "^SigIgn:" /proc/self/status > "{log}"\n')
        fake.chmod(0o755)
        runner = root / "run.sh"
        runner.write_text(script.read_text().replace(pointer, str(root / "pointer"))
                          .replace(python, str(fake)))
        log.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", str(runner), "run"], capture_output=True, text=True, check=False,
            preexec_fn=lambda: signal.signal(signal.SIGUSR1, signal.SIG_DFL))
        ignored = log.read_text().split()[1] if log.exists() else "0"
        require(result.returncode == 0 and int(ignored, 16) & (1 << (signal.SIGUSR1 - 1)),
                f"the actuator starts without ignoring the key: {result.returncode} {ignored}")
        for argv in ([], ["show-networks", "now"], ["networks"], ["run", "run"]):
            log.unlink(missing_ok=True)
            result = subprocess.run(["bash", str(script), *argv], capture_output=True,
                                    text=True, check=False)
            require(result.returncode == 2 and not log.exists(),
                    f"the accent bridge took {argv}")


def check_resolver_follows_checkout(accent) -> None:
    """A resolver pulled into the checkout is used without a new session."""
    import shutil

    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        repo = root / "repo"
        (repo / "tools").mkdir(parents=True)
        shutil.copy(ROOT / "tools/surface_provenance.py", repo / "tools/surface_provenance.py")
        (repo / "themes/trust-model/rendered").mkdir(parents=True)
        shutil.copy(ROOT / "themes/trust-model/rendered/hyperlab-rgb-map.json",
                    repo / "themes/trust-model/rendered/hyperlab-rgb-map.json")
        config = root / "config"
        config.mkdir()
        actuator = accent.Actuator(repo, config, root / "registry.json", root / "state")
        first = actuator.resolver

        actuator.ensure_current_resolver()
        assert actuator.resolver is first, "an unchanged resolver was reloaded"

        source = repo / "tools/surface_provenance.py"
        source.write_text(source.read_text() + "\nPULLED_MARKER = True\n")
        actuator.ensure_current_resolver()
        assert getattr(actuator.resolver, "PULLED_MARKER", False), "a pulled resolver was ignored"

        good = actuator.resolver
        source.write_text("def broken(:\n")
        actuator.ensure_current_resolver()
        assert actuator.resolver is good, "a broken resolver replaced the last good one"


def main() -> int:
    os.environ["HYPERLAB_COMPOSITOR_BACKEND"] = "hyprland"
    os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "contract-instance"
    with tempfile.TemporaryDirectory() as name:
        palette = Path(name)
        (palette / "trust-model").symlink_to(ROOT / "themes/trust-model/rendered",
                                             target_is_directory=True)
        with patch.dict(os.environ, HYPERLAB_PALETTE_ROOT=str(palette)):
            return run_checks()


def run_checks() -> int:
    accent = load(TOOL, "focus_accent_contract")
    colours = check_mapping(accent)
    check_plan(accent, colours)
    check_unverified_windows(accent, colours)
    check_actuator(accent)
    check_sessions(accent)
    check_generations(accent)
    check_x11_flag(accent)
    check_host_window_plan(accent, colours)
    check_host_window_keyboard(accent, colours)
    check_refresh(accent)
    check_service_shutdown(accent)
    check_service(accent, colours)
    check_resolver_process(accent)
    check_hardening(accent)
    check_border_fallback()
    check_private_child(accent)
    check_unknown_tone(accent, colours)
    check_focus_only(accent, colours)
    check_show_networks(accent, colours)
    check_keyboard_status(accent, colours)
    check_every_window(accent, colours)
    check_host_borders(accent, colours)
    check_host_return(accent, colours)
    check_answer_during_write(accent, colours)
    check_new_titles(accent, colours)
    check_moving_focus(accent, colours)
    check_covered(accent, colours)
    check_covered_facts(accent)
    check_refused_writes(accent, colours)
    check_random_desk(accent, colours)
    check_receipt_bound(accent)
    check_static()
    check_resolver_follows_checkout(accent)
    check_steady_service()
    print("HyperLab focus provenance accent contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
