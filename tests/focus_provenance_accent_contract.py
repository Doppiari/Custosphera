#!/usr/bin/env python3
"""Contract for focus provenance accents and trust-following keyboard RGB.

Pins that the accent and RGB only mirror existing authority -- the surface
provenance resolver, the host trust claim and the rendered trust-model map --
and never originate an identity:

  * accent colour is bound to the resolved window and cleared when its
    provenance is lost; Sway reports unsupported instead of recolouring
    whatever is focused;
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
import json
import os
import stat
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import yaml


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

HOST_TRUST_UNCLAIMED = {"known": True, "claimed": False, "identity": None,
                        "level": None, "class": "ok"}
HOST_TRUST_DEV = {"known": True, "claimed": True, "identity": "dev",
                  "level": 2, "class": "warn"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"HyperLab focus provenance accent contract: {message}")


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def provenance(trust, resolved=True):
    return {"resolved": resolved, "trust": trust,
            "guest_metadata_authoritative": False}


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

    The consumer clears the accent the previous window owned and assigns no
    focus-trust colour for an unverified window, restoring the operator's
    zones instead; system-trust keeps its own
    meaning (the host claim). These windows' processes cannot be found, so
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

        # The actuator: a DEV window owns its accent and the keyboard; each
        # unverified or unregistered managed-looking window clears that
        # accent, gets none of its own and gives the keyboard back the
        # operator's saved colours.
        calls: list[list[str]] = []

        class Result:
            def __init__(self, code):
                self.returncode = code
                self.stdout = ""

        def run_command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            calls.append(argv)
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
                require(actuator.state.window == "0x1"
                        and actuator.rgb_applied == [colours["dev"]] * 4
                        and calls[-1] == dev_write
                        and actuator.state.baseline == ["fff00f", "ff00ff", "fff00f", "ff00ff"],
                        f"the DEV window did not own its accent and the keyboard: {calls[-3:]}")
                before = len(calls)
                actuator.surface = dict(surface)
                actuator.provenance = answer
                actuator.apply()
                made = calls[before:]
                require([c[:3] for c in made if c[0] != "nitro"]
                        == [[accent.ADAPTER, "focus-accent-clear", "0x1"]],
                        f"{surface['app_id']}: the consumer did not just clear the previous "
                        f"accent: {made}")
                require(actuator.state.window is None,
                        f"{surface['app_id']}: an accent is still owned")
                writes = [c for c in made if c[:2] == ["nitro", "rgb"]]
                require(writes == [["nitro", "rgb", "37", "fff00f", "ff00ff", "fff00f",
                                    "ff00ff", "--scope", "runtime"]]
                        and actuator.rgb_applied is None and actuator.state.baseline is None,
                        f"{surface['app_id']}: the keyboard kept a trust colour instead of "
                        f"the operator's saved colours: {writes}")
                require(not any(c[1] == "focus-accent-set" for c in made),
                        f"{surface['app_id']}: an unverified window got an accent")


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
        require(calls[-1] == [accent.ADAPTER, "focus-accent-set", "0x1", "#5b8cff", "1"],
                "the accent was not bound to the resolved window")

        before = len(calls)
        focus("0x1", provenance("dev"))
        require(len(calls) == before, "an unchanged accent was re-applied")

        focus("0x1", provenance(None, resolved=False))
        require(calls[-1] == [accent.ADAPTER, "focus-accent-clear", "0x1", "#d0d7deff", "1"],
                "a window that lost provenance kept its trust colour")

        before = len(calls)
        focus("0x2", None)
        require(len(calls) == before,
                "a window that never had an accent was touched")

        require(not any(c[0] == "nitro" for c in calls),
                "keyboard RGB was driven with the mode off")

        # Sway: unsupported is remembered, never retried as a global colour.
        replies["adapter"] = accent.ACCENT_UNSUPPORTED_EXIT
        focus("0x3", provenance("clean"))
        replies["adapter"] = 0
        before = len(calls)
        focus("0x4", provenance("lab"))
        require(not actuator.accent_supported and len(calls) == before,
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
        clear_failed = False

        def command(argv):
            snapshot = live_fixture(argv)
            if snapshot is not None:
                return snapshot
            calls.append(argv)
            if argv[1] == "focus-accent-clear":
                if clear_failed:
                    return type("Result", (), {"returncode": 1})()
                owned.pop(argv[2], None)  # Closed targets are harmless no-ops.
            else:
                owned[argv[2]] = argv[3]
            require(len(owned) <= 1, "two windows have active overrides")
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
            require(calls[before:before + 2] == [
                [accent.ADAPTER, "focus-accent-clear", "0xa", "#d0d7deff", "a"],
                [accent.ADAPTER, "focus-accent-set", "0xb", "#8b949e", "b"]],
                "DEV -> HOST did not clear before set")
            before = len(calls)
            focus("0xb", "host")
            require(len(calls) == before, "same-window same-colour wrote again")
            focus("0xb", "dev")
            require(owned == {"0xb": "#5b8cff"}, "same-window identity did not update")
            clear_failed = True
            focus("0xc", "host")
            require(owned == {"0xb": "#5b8cff"}, "set proceeded after failed clear")
            clear_failed = False
            for prov in (None, provenance(None, False), {"resolved": True, "trust": "bad"}):
                focus("0xa", "dev")
                actuator.provenance = prov
                actuator.apply()
                require(not owned, "invalid/unavailable provenance retained accent")
            focus("0xa", "dev")
            focus("", "host")
            require(not owned, "missing window retained accent")
            focus("0xa", "dev")
            owned.clear()  # The compositor closed the exact owned window.
            focus("0xb", "host")
            require(owned == {"0xb": "#8b949e"}, "closed window blocked progress")
            actuator.shutdown()
            require(not owned and actuator.state.window is None, "shutdown left an accent")

            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            focus("0xa", "dev")
            actuator.state.close()  # Simulate crash: do not invoke shutdown.
            actuator = accent.Actuator(ROOT, config, registry, config / "state")
            require(not owned and actuator.state.window is None, "restart did not clear old accent")
            settings("focus-trust")
            focus("0xa", "dev")
            require(live[:4] == ["5b8cff"] * 4 and actuator.state.baseline == manual,
                    "operator baseline not captured before trust write")
            state_path = actuator.state.path
            require(stat.S_IMODE(state_path.stat().st_mode) == 0o600
                    and stat.S_IMODE(state_path.parent.stat().st_mode) == 0o700,
                    "runtime modes unsafe")
            saved = json.loads(state_path.read_text())
            require(set(saved) == {"schema", "backend", "instance", "window", "neutralized"},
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
                            if kind == "border") and ["5b8cff"] * 4 not in zones_since(index),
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
                actuator.apply_accent(old_plan["accent"], old_token)
                require(len(writes) == index, "old window/token could mutate current focus")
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
                answer[0] = value
                actuator.on_focus(json.dumps({"pid": 7, "window_id": window,
                                              "xwayland": False}))
                actuator.apply()

            def due(value):
                answer[0] = value
                clock[0] += actuator.refresh_wait()
                actuator.apply()

            focus("0x7", HOST_WINDOW)
            asked = clock[0] - proof_seconds[0]
            require(live == [*grey, "37"],
                    f"a Host window did not turn the keyboard Host grey: {live}")
            require(not any(c[1] == "focus-accent-set" for c in accents),
                    "a Host window got a window accent")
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

            # A session still connecting when the window is asked: the Host
            # pace goes on, also when the terminal changes its title (the
            # compositor then reports the same window again), and the keyboard
            # takes the network within a second of the connection.
            connecting = {**unverified, "transport_refusal": "ssh-peer-unproven"}
            focus("0x7", HOST_WINDOW)
            due(connecting)
            require(live[:4] == operator and abs(actuator.refresh_wait() - 0.5) < 1e-6,
                    f"a connecting window is due in {actuator.refresh_wait()} s")
            focus("0x7", connecting)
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

            # What has focus can hide every answer: a new title or a new
            # application name reports the window again, so a guest in an SSH
            # session can void each resolution while it runs. The grey goes by
            # its own age then, on the loop's own pace, whatever the window
            # would have read.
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
                while clock[0] < shown + 5.0 and live[:4] == grey:
                    clock[0] += actuator.wait_seconds() if waits or not actuator.focus_pending else 0
                    actuator.apply()
                require(live[:4] == operator and written[0] - shown <= 1.0,
                        f"a window whose {what} keeps changing, now {reads}, kept {live} for "
                        f"{(written[0] if live[:4] == operator else clock[0]) - shown:.3f} s")
            # The empty desktop's grey is nobody's proof, so it starts to age at
            # the first report of a window over it. Later reports do not start
            # it again, neither the same window's nor another's.
            def desktop():
                meanwhile[0], proof_seconds[0], status_seconds[0] = None, 0.1, 0.0
                answer[0] = {**HOST_WINDOW, "reason": "no-focused-client"}
                actuator.on_focus(json.dumps({"pid": None, "app_id": "", "window_id": ""}))
                actuator.apply()
                require(live[:4] == grey, "the empty desktop is not Host grey")

            def alternate():
                report(str(clock[0]), window="0x8" if int(clock[0] * 100) % 2 else "0x7")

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
                require(live[:4] == operator and written[0] - shown <= 1.0,
                        f"over the desktop's grey, a Machine whose {what} keeps changing kept "
                        f"{live} for "
                        f"{(written[0] if live[:4] == operator else clock[0]) - shown:.3f} s")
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
                    answer[0], meanwhile[0] = detected, lambda: report(str(clock[0]))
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
            answer[0], proof_seconds[0], meanwhile[0] = detected, 0.3, lambda: report(str(clock[0]))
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

            status_seconds[0] = 0.0
            # A broker that fails then does not make the loop spin.
            meanwhile[0], proof_seconds[0] = None, 0.1
            focus("0x7", HOST_WINDOW)
            broken[0], meanwhile[0] = True, lambda: report(str(clock[0]))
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
            meanwhile[0] = lambda: report(str(clock[0]))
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
    # access is painted within a second. Its answer is a process snapshot
    # and paints no accent. The empty desktop is not a window and is never
    # polled.
    host = HOST_WINDOW
    desktop = {**host, "reason": "no-focused-client"}
    require(accent.focus_identity(host) == (None, "unresolved"),
            "a process-backed Host snapshot acquired an accent identity")
    require(accent.focus_identity(desktop) == ("host", "resolved"),
            "the empty desktop lost its Host identity")
    resolver = load(ROOT / "tools/surface_provenance.py", "accent_host_bound")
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
            require(any(argv[1] == "focus-accent-clear" for argv in writes[index:])
                    and actuator.state.window is None,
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

            class Selector:
                def register(self, *_args):
                    pass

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
                with patch.object(accent, "Actuator", return_value=actuator), \
                     patch.object(accent, "spawn", return_value=Process()), \
                     patch.object(accent, "InputPump"), \
                     patch.object(accent.selectors, "DefaultSelector", return_value=Selector()):
                    require(accent.run(ROOT) == 0, "normal termination did not finish cleanly")
                require(calls[-1] == [accent.ADAPTER, "focus-accent-clear", "0xa", "#d0d7deff", "a"]
                        and actuator.state.window is None, "signal shutdown skipped cleanup")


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
            # Every theme cycle neutralizes all prior receipts from intended palette.
            for theme in ("green", "trust-model", "violet", "trust-model"):
                (config / "theme").write_text(theme)
                before = len(calls)
                focus(a, "clean")
                writes = calls[before:]
                if theme != "trust-model":
                    require(not any(c[1] == "focus-accent-set" for c in writes),
                            "accent created outside trust-model")
                    require(a.state.window is None, "theme exit retained trust ownership")
                else:
                    require(any(c[1] == "focus-accent-set" and c[3] == "#72f2a5"
                                for c in writes), "current trust accent did not replace appearance")
            a.state.close()  # Crash with exact owned window.
            before = len(calls)
            with patch.dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE="new-instance"):
                a = create()
            require(len(calls) == before and a.state.window is None,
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
            require(len(calls) == before and a.state.window is None,
                    "Hyprland ownership reached Sway")
            a.shutdown()
            a = create()
            focus(a)
            a.state.close()
            before = len(calls)
            clear_code = accent.ACCENT_UNSUPPORTED_EXIT
            a = create()
            require(len(calls) == before + 1 and a.state.window is None
                    and not a.state.neutralized, "unsupported cleanup not terminal")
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
            for bad in ("not JSON", json.dumps({"window": "0xdead"})):
                window_path.write_text(bad)
                window_path.chmod(0o600)
                before = len(calls)
                a = create()
                require(a.state.window is None and len(calls) == before,
                        "invalid window state caused IPC")
                focus(a)
                require(a.state.window == "0xa", "bad window state prevented border operation")
                a.shutdown()
            # Unsafe runtime entries are dropped without following targets.
            for kind in ("mode", "symlink", "owner"):
                window_path.unlink(missing_ok=True)
                outside = root / "outside-window-state"
                outside.write_text("untouched")
                if kind == "symlink":
                    window_path.symlink_to(outside)
                else:
                    window_path.write_text(json.dumps({"schema": 2, "backend": "hyprland",
                        "instance": "contract-instance", "window": "0xdead", "neutralized": []}))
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
                require(a.state.window is None and len(calls) == before,
                        "unsafe runtime state caused IPC")
                focus(a)
                require(a.state.window == "0xa", "unsafe runtime state blocked recovery")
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
                        and a.state.window == "0xa"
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
        fake.write_text('#!/bin/sh\nprintf "%s\n" "$*"\n')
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
            actuator.palette_root = palette
            neutral = actuator.neutral_colour()
            actuator.shutdown()
            r = subprocess.run(["bash", str(ADAPTER), "focus-accent-clear", "0xa", neutral, "123"],
                               env=env, capture_output=True, text=True, check=False)
            require(r.returncode == 0 and f"rgba({colour})" in r.stdout
                    and "getoption" not in r.stdout and "unset" not in r.stdout,
                    "fallback copied stale global border or used unproven reset: " + r.stdout)
            require('stableid:123' in r.stdout and 'address:0xa' not in r.stdout,
                    "repaint still targets recycled addresses")
        for args in (["0xa", "green", "123"], ["0xa", "#d0d7deff", "bad;ipc"],
                     ["not-address", "#d0d7deff", "123"]):
            r = subprocess.run(["bash", str(ADAPTER), "focus-accent-clear", *args],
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


def check_repaint_bound(accent) -> None:
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        config = root / "config"
        config.mkdir()
        (config / "theme").write_text("trust-model")
        live = {hex(i): format(i + 1000, "x") for i in range(1, accent.MAX_REPAINT_RECEIPTS + 10)}
        writes = []
        reads = []

        def command(argv):
            if argv[1] == "window-identities-json":
                reads.append(argv)
                return subprocess.CompletedProcess(argv, 0, json.dumps({"windows": [
                    {"window_id": w, "stable_id": stable} for w, stable in live.items()]}))
            writes.append(argv)
            require(argv[4] in live.values(), "write reached closed/reused receipt")
            return subprocess.CompletedProcess(argv, 0, "ok")

        def focus(a, window):
            a.on_focus(json.dumps({"window_id": window, "pid": 7}))
            a.apply()

        with patch.object(accent, "run_command", command), \
             patch.object(accent, "resolve_focus", return_value=provenance("dev")):
            a = accent.Actuator(ROOT, config, root / "runtime/registry.json", root / "state")
            focus(a, "0x1")
            focus(a, "0x2")
            # First receipt closes, second address is reused by a different stable window.
            del live["0x1"]
            live["0x2"] = "ffff"
            before = len(writes)
            a.clear_accent()
            require(not a.state.neutralized and len(writes) == before,
                    "closed/reused addresses remained repaint eligible")
            for window in list(live):
                focus(a, window)
                require(len(a.state.neutralized) <= accent.MAX_REPAINT_RECEIPTS,
                        "receipt bound exceeded")
            require(len(a.state.neutralized) == accent.MAX_REPAINT_RECEIPTS,
                    "capacity fixture did not fill")
            require(a.state.window is None, "untracked accent created at capacity")
            # Per-call repaint work stays bounded, without evicting live owned windows.
            # One theme is installed: the appearance changes when its palette
            # is rewritten in place, and a removed theme's name reads as it.
            palettes = root / "palettes"
            shutil.copytree(ROOT / "themes/trust-model/rendered", palettes / "trust-model")
            module = palettes / "trust-model/hyperlab-palette-hyprland.lua"
            a.palette_root = palettes
            shown = "d0d7deff"
            for step, (theme, border) in enumerate((("green", "123456ff"), ("trust-model", "d0d7deff"),
                                                   ("violet", "abcdefff"), ("trust-model", "d0d7deff"))):
                module.write_text(module.read_text().replace(f'active_border = "rgba({shown})"',
                                                             f'active_border = "rgba({border})"'))
                os.utime(module, ns=(time.time_ns() + (step + 1) * 10**9,) * 2)
                shown, colour = border, f"#{border}"
                (config / "theme").write_text(theme)
                a.read_settings()
                before = len(writes)
                for _ in range(accent.MAX_REPAINT_RECEIPTS + 1):
                    turn = len(writes)
                    a.sync_neutralized(a.correlation())
                    require(len(writes) - turn <= accent.REPAINT_BATCH,
                            "repaint batch blocked unbounded work")
                require(len(writes) - before == accent.MAX_REPAINT_RECEIPTS
                        and all(cmd[3] == colour for cmd in writes[before:]),
                        "live modified windows failed to follow appearance cycles")
            # New input wins before the next repaint, even with a full queue.
            module.write_text(module.read_text().replace(f'active_border = "rgba({shown})"',
                                                         'active_border = "rgba(fedcbaff)"'))
            os.utime(module, ns=(time.time_ns() + 9 * 10**9,) * 2)
            (config / "theme").write_text("green")
            a.read_settings()
            token = a.correlation()
            armed = True

            def refresh():
                nonlocal armed
                if armed:
                    armed = False
                    a.on_focus(json.dumps({"window_id": "0xff", "pid": 8}))
                a.read_settings()

            before = len(writes)
            a.refresh_inputs = refresh
            a.sync_neutralized(token)
            require(len(writes) == before and a.correlation() != token,
                    "stale repaint ignored newest focus generation")
            a.refresh_inputs = a.read_settings
            # Missing or malformed palette issues zero backend subprocesses each tick.
            a.palette_root = root / "missing-palettes"
            before = (len(writes), len(reads))
            for _ in range(20):
                a.sync_neutralized(a.correlation())
            require((len(writes), len(reads)) == before, "missing palette spawned retry storm")
            path = a.palette_root / "trust-model/hyperlab-palette-hyprland.lua"
            path.parent.mkdir(parents=True)
            path.write_text("bad palette")
            for _ in range(20):
                a.sync_neutralized(a.correlation())
            require((len(writes), len(reads)) == before, "invalid palette spawned retry storm")
            path.write_text('active_border = "rgba(7ee787ff)"')
            a.sync_neutralized(a.correlation())
            require(len(writes) == before[0] + 1, "palette repair did not resume repaint")
            a.shutdown()
        # Oversized on-disk state is rejected, not replayed or silently evicted.
        record = root / "runtime/focus-accent-state.json"
        record.write_text(json.dumps({"schema": 3, "backend": "hyprland",
            "instance": "contract-instance", "window": None,
            "neutralized": {hex(i): format(i, "x") for i in range(1, 1000)}}))
        record.chmod(0o600)
        with patch.object(accent, "run_command", side_effect=AssertionError("unsafe IPC")):
            a = accent.Actuator(ROOT, config, root / "runtime/registry.json", root / "state")
            require(not a.state.neutralized, "oversized persisted history accepted")
            a.shutdown()


def check_static() -> None:
    adapter = text(ADAPTER)

    for marker in (
        "focus-accent-set|focus-accent-clear)",
        "${window} =~ ^0x[0-9a-f]{1,16}$",
        "${3:-} =~ ^#[0-9a-f]{6}([0-9a-f]{2})?$",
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
            and "[[ $# -eq 1 && $1 == run ]] || usage" in bridge,
            "accent bridge lost its fixed exec")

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
    check_hardening(accent)
    check_border_fallback()
    check_private_child(accent)
    check_repaint_bound(accent)
    check_static()
    check_resolver_follows_checkout(accent)
    print("HyperLab focus provenance accent contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
