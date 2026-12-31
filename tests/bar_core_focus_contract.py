#!/usr/bin/env python3
"""The host bar's core and focus item say which Machine has focus.

ADR 0064 makes the core of the product glyph in the host bar a trust
indicator: the domain colour of the Machine that owns the focused window,
the HOST grey while nothing has focus (the empty host desktop), and a
hollow core with a neutral
outline when the resolver cannot place focus. The labelled focus
segment shows the same answer in words and as a MachineSphere. Its wash and
border track the palette identity. Its accessible name retains the full name
and network even if the visible Machine name elides.

This contract runs the whole host-side chain on fixtures, for Sway and for
Hyprland:

  compositor focus (fake swaymsg / hyprctl) -> the real compositor adapter
      -> the real ShellState (runtime harness) -> its resolver request
      -> the real provenance resolver's answer -> the real bar

and reads the captured bar pixels, the runtime properties and the words for
six states: the empty host desktop, a dev viewer, a dirty viewer, a window
with no mapping, a plain host terminal and a stale focus source. The
terminal is a readable foot that reaches no Machine: the real resolver
answers Host and the bar reads "Focus: Host" in grey, as the empty desktop
does (operator rule of 2026-11-25, bounded to 1 s evidence by the decision
of 2026-12-07).
Every fixture window carries a title that names another Machine, so a
mapping that read titles would be caught. It also proves the resolver's
answer does not depend on the title and that the shell's mapping reads
nothing but host provenance and the inventory.
Removing each domain palette key makes the core hollow and focus Not verified
under host and Machine focus; restoring it recovers the current answer.
Inventory states crashed and unknown keep the proven domain core, draw a
neutral sphere and display the state word beside the Machine name and domain.

Long Machine names cannot elide the domain or unsupported-state words. Both
wide and 800-pixel rails keep the focus item, clock and required readouts
inside the rail without overlap, including five occupied workspaces and
fresh focus alongside stale workspace, GPU and inventory data. The
geometry is measured only when Qt holds both fonts Tokens.qml names; a
fallback family has other advances, so the contract refuses it.

`--renders DIR` keeps the wide and narrow bar captures.
What this does not prove: the real Quickshell runtime, real compositor
events and how the core reads on a real display. That is the operator's
check on the Nitro under both compositors.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

import host_quickshell_runtime_contract as runtime
from trust_pool_v3_generated_contract import png_pixels

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab"
ADAPTER = ROOT / "roles/host_desktop_common/files/privatestack-compositor-adapter.sh"
RESOLVER = ROOT / "tools/surface_provenance.py"
FIXTURE = ROOT / "tests/fixtures/bar-core-focus.json"
DISPLAY_NAMES = {"clean": "Trusted", "dev": "Dev", "services": "Services", "dirty": "Risky", "lab": "Offline"}
PALETTE = ROOT / "themes/trust-model/rendered/hyperlab-palette-quickshell.json"
COMPOSITORS = ("sway", "hyprland")
DOMAINS = ("host", "clean", "dev", "services", "dirty", "lab")
# The pill keeps one line on the common screens as on the narrowest.
WIDTHS, HEIGHT = (1440, 800, 1280, 1920), 900
# Least per-channel distance between the Unknown core outline and the HOST
# grey or any domain colour (the neutral distance of ADR 0064).
NEUTRAL_DISTANCE = 48

# What the shell's mapping may read: host provenance, the reviewed identity
# list and the inventory row of the same Machine. Nothing a window or a guest
# supplies.
MAPPING_READS = {
    "provenance": {"state", "identity", "source", "domain", "reason"},
    "row": {"name", "provenance", "state"},
    "state": {"guestProvenanceIdentities"},
}

SCENARIO = r"""
            const states = @@STATES@@;
            const extra = @@EXTRA@@;
            const normalWorkspaces = sharedState.workspacePayload;
            const crowdedWorkspaces = Object.assign({}, normalWorkspaces, {
                occupied: [1, 2, 3, 4, 5]
            });
            const workspaces = window.find(rail, "rail-workspaces");
            const workspaceMessage = window.find(workspaces, "workspace-message");
            const glyph = window.find(rail, "identity-glyph");
            const badge = window.find(rail, "provenance-badge");
            const sphere = window.find(rail, "focus-sphere");
            const words = window.find(rail, "focus-words");
            const prefix = window.find(rail, "focus-prefix");
            const machineName = window.find(rail, "focus-name");
            const stateLabel = window.find(rail, "focus-state");
            // The geometry is measured in the fonts the shell names. A
            // fallback family has other advances, so its verdict says
            // nothing about the product rail.
            const families = Qt.fontFamilies();
            check(families.indexOf(sharedTokens.fontSans) >= 0
                  && families.indexOf(sharedTokens.fontMono) >= 0,
                  "the shell fonts named by Tokens.fontSans and Tokens.fontMono are not installed; the rail geometry would be measured in fallback fonts");
            check(glyph !== null && badge !== null && sphere !== null && words !== null,
                  "the bar has no glyph core, focus item, sphere or words");
            if (window.firstFailure >= 0) {
                Qt.exit(@@BASE@@ + window.firstFailure);
                return;
            }
            check(badge.visible, "the focus item is hidden on the rail");

            // The workspace message takes the wrapped line height only when
            // its natural width exceeds its budget. A line height read from
            // the label's own width flipped while the text changed, and
            // re-entered the label's layout from inside its size update.
            let wrappedFittingMessage = "";
            if (workspaceMessage) {
                workspaceMessage.lineHeightChanged.connect(() => {
                    if (workspaceMessage.lineHeight !== 1.3
                            && workspaceMessage.implicitWidth <= workspaces.maximumMessageWidth)
                        wrappedFittingMessage = workspaceMessage.text;
                });
            }

            function visibleWords() {
                return (prefix && prefix.visible ? prefix.text + " " : "")
                    + (machineName && machineName.visible ? machineName.text : "") + words.text
                    + (stateLabel && stateLabel.visible ? " · " + stateLabel.text : "");
            }

            // Every state on one line from 1280 pixels up: one row of
            // single-line labels. A narrower rail may put the answer under
            // its key, or an inventory warning under the answer. No rail has
            // a line for an unresolved marker.
            function oneLine() {
                const middle = item => item.mapToItem(badge, 0, item.height / 2).y;
                const labels = [prefix, words].concat(machineName.visible ? [machineName] : []);
                const wide = rail.width >= 1280;
                return labels.every(item => item.lineCount === 1
                                    && (!wide || Math.abs(middle(item) - middle(prefix)) <= 1))
                    && (!wide || stateLabel === null || !stateLabel.visible)
                    && window.find(rail, "focus-unresolved") === null;
            }

            function fits(label, container) {
                const point = label.mapToItem(container, 0, 0);
                return !label.truncated && label.paintedWidth <= label.width + 1
                    && point.x >= 0 && point.x + label.paintedWidth <= container.width
                    && point.y >= 0 && point.y + label.paintedHeight <= container.height;
            }

            function geometry() {
                return ["rail-identity", "rail-workspaces", "rail-clock",
                        "provenance-badge", "gpu-badge", "rail-system", "rail-controls"].map(name => {
                    const item = window.find(rail, name);
                    if (!item)
                        return {name: name, visible: false, x: 0, y: 0, width: 0, height: 0};
                    const point = item.mapToItem(rail, 0, 0);
                    return {name: name, visible: item.visible, x: point.x, y: point.y,
                            width: item.width, height: item.height};
                });
            }

            function focus(event) {
                if (!event.focusOnly)
                    sharedState.observationNow = Date.now();
                sharedState.applyFocusPayload(event.line);
                // The stale fixture advanced the test clock. Stamp this new
                // observation at that time; the other sources stay aged.
                if (event.focusOnly)
                    sharedState.focusObservedAt = sharedState.observationNow;
                check(Object.keys(sharedState.focusPayload).indexOf("title") < 0,
                      "the focused window title entered shell state");
                const asked = JSON.parse(sharedState.provenanceRequestLine).surface;
                check(asked.pid === event.request.pid && asked.app_id === event.request.app_id
                      && asked.window_id === event.request.window_id
                      && asked.xwayland === event.request.xwayland
                      && Object.keys(asked).length === 4,
                      "the resolver was asked about something other than the focused process");
                check(sharedState.focusedMachine.kind === "unknown" && glyph.coreHollow
                      && visibleWords() === "Focus: Not verified",
                      "a surface still being resolved kept the previous answer");
            }

            function answer(event) {
                sharedState.applyProvenancePayload(JSON.stringify({
                    "schema": 1, "status": "ok",
                    "request": sharedState.provenanceRequest,
                    "provenance": event.answer
                }));
                if (event.stale_seconds)
                    sharedState.observationNow = Date.now() + event.stale_seconds * 1000;
            }

            function record(event) {
                const core = glyph.mapToItem(rail, glyph.width / 2, glyph.height / 2);
                const ball = sphere.mapToItem(rail, sphere.width / 2, sphere.height / 2);
                const nameOrigin = machineName.mapToItem(rail, 0, 0);
                console.log("BARCORE " + JSON.stringify({
                    "name": event.name, "kind": rail.focusedMachine.kind,
                    "core": [core.x, core.y], "coreRadius": glyph.coreRadius,
                    "outerRadius": glyph.outerRadius,
                    "hollow": glyph.coreHollow, "level": rail.coreLevel,
                    "sphere": [ball.x, ball.y], "sphereSize": sphere.size,
                    "classified": sphere.classified, "sphereDomain": sphere.domain,
                    "sphereTone": String(sphere.tone),
                    "sphereName": sphere.Accessible.name,
                    "isHost": sphere.isHost, "sphereState": String(sphere.state),
                    "words": visibleWords(), "wordsVisible": words.visible,
                    "wordsColour": String(words.color), "text": String(sharedTheme.textPrimary),
                    "accessible": badge.Accessible.name, "description": badge.Accessible.description,
                    "rail": String(sharedTheme.rail),
                    "domainWords": {text: words.text, truncated: words.truncated,
                                    paintedWidth: words.paintedWidth, width: words.width},
                    "nameRect": [nameOrigin.x, nameOrigin.y, machineName.width, machineName.height],
                    "nameTruncated": machineName.truncated,
                    "workspaces": {observed: workspaces.observedWorkspaces,
                                   visible: workspaces.visibleWorkspaces,
                                   maximumSlots: workspaces.maximumSlots,
                                   overflow: workspaces.overflowCount},
                    "geometry": geometry(),
                    "width": rail.width, "height": rail.height
                }));
            }

            let index = 0;
            let lastProven = null;

            function next() {
                if (index >= states.length) {
                    finish();
                    return;
                }
                const event = states[index];
                if (!event.focusOnly) {
                    sharedState.applyWorkspacePayload(JSON.stringify(
                        event.name.indexOf("long-") === 0 ? crowdedWorkspaces : normalWorkspaces
                    ));
                    sharedState.applyMachinePayload(JSON.stringify(event.inventory));
                }
                focus(event);
                answer(event);
                if (event.focusOnly)
                    check(workspaces.sourceState === "stale"
                          && sharedState.stale(sharedState.gpuObservedAt)
                          && sharedState.stale(sharedState.machinesObservedAt),
                          "a focus-only refresh revived another observation");
                if (!event.focusOnly && event.inventoryMode === "stale")
                    sharedState.machinesObservedAt = Date.now() - 600000;
                if (sharedState.focusedMachine.kind === "machine")
                    check(sharedState.focusedMachine.words === event.answer.domain + " · " + event.expect,
                          "the shell answer lost the resolved Machine name or domain");
                if (event.machineState) {
                    check(String(sphere.state) === event.machineState && !sphere.classified,
                          "an unsupported Machine state was normalized or drawn as supported");
                    check(visibleWords() === event.words,
                          "an unsupported Machine state has no visible state word");
                }
                // A new proven colour fades in; it never jumps or blends
                // through another hue.
                if (event.expect !== "unknown" && (!lastProven || event.expect !== lastProven.expect))
                    check(rail.coreLevel < 1, "a new core colour did not fade in");
                if (event.expect !== "unknown")
                    lastProven = event;
                settleTimer.callback = function() {
                    if (event.focusOnly || event.stale_seconds)
                        check(workspaceMessage && workspaceMessage.visible
                              && workspaceMessage.text === "Workspaces unavailable"
                              && fits(workspaceMessage, workspaces),
                              "the stale workspace warning is truncated or clipped");
                    check(prefix && fits(prefix, badge), "the focus prefix is missing or clipped");
                    check(fits(words, badge),
                          "the painted domain/state words are truncated or escape the focus badge");
                    check(oneLine(), "the focus item takes more than one line");
                    if (stateLabel && stateLabel.visible)
                        check(fits(stateLabel, badge), "the inventory state is truncated or clipped");
                    if (event.longName)
                        check(machineName && machineName.visible && machineName.truncated
                              && machineName.elide === Text.ElideRight,
                              "the long Machine name must elide right without hiding the domain");
                    else if (rail.focusedMachine.kind === "machine")
                        check(fits(machineName, badge), "the short Machine name is truncated or clipped");
                    record(event);
                    rail.grabToImage(function(result) {
                        check(result.saveToFile(@@OUT@@ + "-" + event.name + ".png"),
                              "the bar capture could not be saved");
                        index += 1;
                        next();
                    });
                };
                settleTimer.restart();
            }

            function finish() {
                const dev = states[1];
                const host = states[0];
                sharedState.applyMachinePayload(JSON.stringify(dev.inventory));

                // Re-validating the same Machine reads Unknown until the
                // resolver answers (checked in focus()), and the answer then
                // restores the colour without restarting the fade.
                focus(lastProven);
                answer(lastProven);
                check(sharedState.focusedMachine.kind === "machine" && rail.coreLevel === 1,
                      "re-validating the same Machine restarted the fade");

                // A missing domain colour makes both signals Unknown, even
                // when it belongs to another domain. Check live palette
                // changes as well as answers received during the gap.
                const palette = sharedTheme.palette;
                for (const event of [host, dev]) {
                    focus(event);
                    answer(event);
                    for (const domain of sharedTheme.provenanceIdentities) {
                        const partial = Object.assign({}, palette);
                        delete partial["dom_" + domain];
                        sharedTheme.palette = partial;
                        check(!sharedTheme.provenanceAvailable,
                              "the partial palette is still complete");
                        checkPaletteGap(event);
                        focus(event);
                        answer(event);
                        checkPaletteGap(event);
                        sharedTheme.palette = palette;
                        check(sharedTheme.provenanceAvailable && !glyph.coreHollow
                              && visibleWords() === event.words && sphere.classified
                              && rail.focusedMachine.kind === sharedState.focusedMachine.kind,
                              "restoring the palette did not restore the focus answer");
                    }
                }

                function checkPaletteGap(event) {
                    check(sharedState.focusedMachine.kind ===
                          (event.expect === "host" ? "host" : "machine")
                          && rail.focusedMachine.kind === "unknown" && glyph.coreHollow
                          && visibleWords() === "Focus: Not verified" && !sphere.classified
                          && badge.Accessible.name === "Focus: Not verified",
                          "an incomplete palette left the core and the focus item disagreeing");
                }

                // An X11 client declares its own PID: a snapshot that does
                // not say Wayland asks about an X11 surface, and a flag that
                // is not a boolean is no snapshot at all.
                for (const [flag, expected] of [[undefined, true], [true, true], [false, false]]) {
                    const line = JSON.parse(dev.line);
                    delete line.xwayland;
                    if (flag !== undefined)
                        line.xwayland = flag;
                    sharedState.applyFocusPayload(JSON.stringify(line));
                    check(JSON.parse(sharedState.provenanceRequestLine).surface.xwayland === expected,
                          "the X11 flag " + flag + " did not reach the resolver as " + expected);
                }
                const malformed = JSON.parse(dev.line);
                malformed.xwayland = "false";
                sharedState.applyFocusPayload(JSON.stringify(malformed));
                check(sharedState.focusSourceState === "unavailable",
                      "a snapshot with a non-boolean X11 flag was accepted");
                focus(dev);
                answer(dev);

                // With reduced motion a colour change is instant.
                sharedTokens.reducedMotion = true;
                focus(host);
                answer(host);
                check(sharedState.focusedMachine.kind === "host" && rail.coreLevel === 1,
                      "reduced motion still faded the core");
                sharedTokens.reducedMotion = false;

                // Two host sources that disagree prove nothing.
                sharedState.applyMachinePayload(JSON.stringify(extra.contradiction));
                focus(dev);
                answer(dev);
                check(sharedState.focusedMachine.kind === "unknown" && glyph.coreHollow
                      && visibleWords() === "Focus: Not verified",
                      "the inventory named another domain and the bar still chose one");

                // A Machine the inventory has not confirmed keeps its proven
                // domain; only its state is not drawn.
                sharedState.applyMachinePayload(JSON.stringify(extra.unlisted));
                focus(dev);
                answer(dev);
                check(sharedState.focusedMachine.kind === "machine" && !glyph.coreHollow
                      && visibleWords() === dev.words + " · state not confirmed" && !sphere.classified,
                      "an unconfirmed Machine state was drawn, or its domain was lost");

                // State updates do not need a new focus or resolver answer.
                const request = sharedState.provenanceRequest;
                for (const event of states.filter(event => event.machineState
                                                  && event.answer.domain === dev.answer.domain)) {
                    sharedState.applyMachinePayload(JSON.stringify(event.inventory));
                    check(sharedState.provenanceRequest === request
                          && rail.focusedMachine.kind === "machine" && !glyph.coreHollow
                          && rail.coreIdentity === dev.expect && !sphere.classified
                          && String(sphere.state) === event.machineState
                          && words.visible && visibleWords() === event.words,
                          "an inventory-only update hid the unsupported state or its domain");
                }
                sharedState.applyMachinePayload(JSON.stringify(dev.inventory));
                check(sharedState.provenanceRequest === request && sphere.classified
                      && String(sphere.state) === "running" && visibleWords() === dev.words,
                      "a confirmed running state did not clear the unsupported-state word");

                check(wrappedFittingMessage === "",
                      "the workspace message took the wrapped line height although it fits its budget");

                Qt.exit(window.firstFailure < 0 ? 0 : @@BASE@@ + window.firstFailure);
            }

            next();
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit("Bar core focus contract: " + message)


def load_fixture() -> dict:
    try:
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"Bar core focus contract: unreadable fixture: {error}") from None
    names = [state["name"] for state in fixture["states"]]
    require(names == ["host", "dev", "dirty", "unmapped", "terminal", "stale"],
            f"the fixture must hold the six reviewed states in order: {names}")
    host = fixture["states"][0]
    require(host["sway"] == {} and host["hyprland"] == {},
            "the host state must be the empty desktop")
    terminal = fixture["states"][4]
    require(terminal["expect"] == "host" and terminal["words"] == "Focus: Host"
            and terminal["hyprland"].get("xwayland") is False
            and terminal["sway"].get("shell") == "xdg_shell",
            "the terminal state must be a Wayland host window that reads Host")
    require(len({machine["name"] for machine in fixture["machines"]}) == len(fixture["machines"]),
            "duplicated fixture Machine")
    require([case["state"] for case in fixture["inventory_states"]] == ["crashed", "unknown"],
            "the fixture must exercise crashed and unknown inventory states")
    require(len(fixture["machines"][-1]["name"]) == 31,
            "the long-name Machine must exercise the 31-character limit")
    require([case["name"] for case in fixture["long_name_inventory"]]
            == ["long-crashed", "long-unlisted", "long-stale-inventory"],
            "the long-name fixture must exercise crashed, unlisted and stale inventory")
    return fixture


def focus_states(fixture: dict) -> list[dict]:
    """Exercise unsupported and unconfirmed inventory with short and long names."""
    dev = fixture["states"][1]
    unsupported = [
        dict(dev, name="dev-" + case["state"], machine_state=case["state"], words=case["words"])
        for case in fixture["inventory_states"]
    ]
    long_names = [dict(fixture["long_name_focus"], **case)
                  for case in fixture["long_name_inventory"]]
    # After all observations age out, refresh just the foreground surface.
    mixed = [dict(state, name="refresh-" + state["name"], focus_only=True)
             for state in (fixture["states"][0], long_names[-1], fixture["states"][3])]
    return fixture["states"][:-1] + long_names + unsupported + fixture["states"][-1:] + mixed


# ------------------------------------------------------------ compositors

def adapter_lines(fixture: dict, scratch: Path) -> dict[str, list[str]]:
    """The focus line the real adapter prints for every state and compositor."""
    bindir = scratch / "bin"
    bindir.mkdir()
    for name, body in (
        ("swaymsg", '#!/bin/bash\ncase "$*" in *get_tree*) cat "$FAKE_FOCUS" ;; *) exit 1 ;; esac\n'),
        ("hyprctl", '#!/bin/bash\n[[ $1 == activewindow ]] && cat "$FAKE_FOCUS" || exit 1\n'),
    ):
        (bindir / name).write_text(body, encoding="utf-8")
        (bindir / name).chmod(0o755)
    environment = {key: value for key, value in os.environ.items()
                   if key not in ("HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK")}
    environment["PATH"] = str(bindir) + os.pathsep + environment.get("PATH", "")
    lines: dict[str, list[str]] = {}
    for compositor in COMPOSITORS:
        lines[compositor] = []
        for state in focus_states(fixture):
            node = dict(state[compositor])
            if compositor == "sway":
                node["focused"] = True
                node = {"id": 1, "nodes": [{"id": 2, "nodes": [node], "floating_nodes": []}],
                        "floating_nodes": []}
            payload = scratch / f"{compositor}-{state['name']}.json"
            payload.write_text(json.dumps(node), encoding="utf-8")
            result = subprocess.run(
                ["bash", str(ADAPTER), "focused-window-json"], capture_output=True, text=True,
                timeout=30, check=False,
                env=dict(environment, HYPERLAB_COMPOSITOR_BACKEND=compositor,
                         FAKE_FOCUS=str(payload)),
            )
            require(result.returncode == 0 and result.stdout.count("\n") == 1,
                    f"{compositor}: the adapter did not print one focus line: {result.stderr.strip()}")
            lines[compositor].append(result.stdout.strip())
    return lines


# --------------------------------------------------------------- resolver

def load_resolver():
    spec = importlib.util.spec_from_file_location("bar_core_focus_resolver", RESOLVER)
    require(spec is not None and spec.loader is not None, "the resolver cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolver_context(fixture: dict, scratch: Path):
    """The real resolver bound to fixture specs, transports and /proc.

    The terminal's process is a readable foot of the operator's with no child
    and no socket; the resolver reads it, with the reviewed network and
    Looking Glass files, and finds nothing that reaches a Machine.
    """
    resolver = load_resolver()
    repo = scratch / "repo"
    (repo / "vm-specs").mkdir(parents=True)
    (repo / "group_vars/all").mkdir(parents=True)
    for policy in ("networks.yml", "looking-glass.yml"):
        (repo / "group_vars/all" / policy).write_bytes(
            (ROOT / "group_vars/all" / policy).read_bytes())
    terminal = fixture["states"][4]["hyprland"]["pid"]
    foot = scratch / "foot"
    foot.write_text("#!/bin/sh\n", encoding="utf-8")
    proc = scratch / "proc" / str(terminal)
    (proc / "fd").mkdir(parents=True)
    (proc / "stat").write_text(f"{terminal} (foot) S 1 1 1 0 -1 " + "0 " * 13 + "4141 0 0\n",
                               encoding="utf-8")
    uid = os.getuid()
    (proc / "status").write_text(f"Name:\tfoot\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
                                 encoding="utf-8")
    (proc / "exe").symlink_to(foot)
    (proc / "cmdline").write_bytes(b"foot\0")
    entries = []
    for machine in fixture["machines"]:
        spec = {"name": machine["name"], "network_profile": machine["network_profile"]}
        if machine["surface_kind"] == "looking-glass":
            spec.update(device_profile="vfio", looking_glass=True)
        spec_path = repo / "vm-specs" / f"{machine['name']}.yml"
        spec_path.write_text(yaml.safe_dump(spec), encoding="utf-8")
        transport = scratch / f"transport-{machine['surface_kind']}"
        transport.write_text("#!/bin/sh\n", encoding="utf-8")
        resolver.EXPECTED_EXECUTABLES[machine["surface_kind"]] = str(transport.resolve())
        proc = scratch / "proc" / str(machine["pid"])
        proc.mkdir(parents=True)
        (proc / "stat").write_text(
            f"{machine['pid']} (viewer) S " + "0 " * 18 + f"{machine['start_ticks']} 0 0\n",
            encoding="utf-8")
        (proc / "exe").symlink_to(transport)
        entries.append({
            "pid": machine["pid"], "process_start_ticks": machine["start_ticks"],
            "executable": str(transport.resolve()), "surface_kind": machine["surface_kind"],
            "domain": machine["name"],
            "spec_sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
            "registered_by": "hyperlabctl",
        })
    registry = {"version": 1, "entries": entries}

    def resolve(surface: dict) -> dict:
        return resolver.resolve(repo=repo, surface=surface, registry=registry,
                                proc_root=scratch / "proc")

    return resolve


def title_independence(fixture: dict, lines: dict[str, list[str]], resolve) -> None:
    """The resolver's answer is the same whatever the window says it is."""
    names = [machine["name"] for machine in fixture["machines"]] + ["host", "", "CLEAN trusted"]
    for compositor in COMPOSITORS:
        for state, line in zip(focus_states(fixture), lines[compositor], strict=True):
            surface = json.loads(line)
            surface.pop("fullscreen", None)
            plain = dict(surface, title="")
            expected = resolve(plain)
            for title in names:
                require(resolve(dict(surface, title=title)) == expected,
                        f"{compositor}/{state['name']}: the resolver answer follows the title {title!r}")

    tree = ast.parse(RESOLVER.read_text(encoding="utf-8"))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "resolve"]
    require(len(functions) == 1, "the resolver has no single resolve()")
    read = {node.value for node in ast.walk(functions[0])
            if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    require("title" not in read, "resolve() reads the window title")


# ------------------------------------------------------------ shell source

def function_body(source: str, name: str) -> str:
    match = re.search(r"(?m)^    function " + name + r"\(([^)]*)\) \{", source)
    require(match is not None, f"ShellState has no {name}()")
    index, depth = match.end(), 1
    while index < len(source) and depth:
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        index += 1
    return match.group(1) + "\n" + source[match.end():index - 1]


def mapping_contract() -> None:
    """The mapping reads host provenance and the inventory, nothing else."""
    source = (QML / "ShellState.qml").read_text(encoding="utf-8")
    body = function_body(source, "focusedMachineFor")
    code = re.sub(r"//[^\n]*", "", body)
    code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', code)
    parameters = [part.strip() for part in code.split("\n", 1)[0].split(",")]
    require(parameters == ["provenance", "inventory"],
            f"focusedMachineFor() takes {parameters}, not (provenance, inventory)")
    for owner, member in re.findall(r"\b(\w+)\s*\.\s*(\w+)", code):
        if owner in MAPPING_READS:
            require(member in MAPPING_READS[owner],
                    f"the focus mapping reads {owner}.{member}")
    require(not re.search(r"\b(?:title|clipboard|agent|focusPayload|focusedSurface)\b", code),
            "the focus mapping reads a window or guest field")
    binding = re.search(r"readonly property var focusedMachine:\s*state\.focusedMachineFor\(\s*"
                        r"state\.focusedProvenance\s*,", source)
    require(binding is not None, "focusedMachine is not derived from focusedProvenance")


# ------------------------------------------------------------------ scene

def inventory(fixture: dict) -> list[dict]:
    rows = []
    for machine in fixture["machines"]:
        row = dict(runtime.MACHINE_TEMPLATE)
        row.update(name=machine["name"], provenance=machine["network_profile"],
                   state=machine["state"], network=machine["network_profile"],
                   networks=[machine["network_profile"]], gpu_relation="configured",
                   gpu="Passthrough configured")
        rows.append(row)
    return rows


def scene(fixture: dict, lines: list[str], resolve, out: Path, width: int) -> tuple[str, list[str]]:
    def payload(machines: list[dict]) -> dict:
        return {"text": f"{len(machines)}/{len(machines)}", "class": "ok",
                "machines_available": True, "machines": machines}

    rows = inventory(fixture)
    states = []
    for state, line in zip(focus_states(fixture), lines, strict=True):
        surface = json.loads(line)
        request = {"pid": surface["pid"], "app_id": surface["app_id"],
                   "window_id": surface["window_id"], "xwayland": surface["xwayland"]}
        answer = resolve(request)
        machines = [dict(row, state=state["machine_state"])
                    if "machine_state" in state and state.get("inventory_mode") != "stale"
                    and row["name"] == answer["domain"] else row
                    for row in rows]
        if state.get("inventory_mode") == "unlisted":
            machines = [row for row in machines if row["name"] != answer["domain"]]
        states.append({"name": state["name"], "expect": state["expect"],
                       "words": state["words"], "stale_seconds": state.get("stale_seconds", 0),
                       "line": line, "request": request, "answer": answer,
                       "focusOnly": state.get("focus_only", False),
                       "longName": len(answer["domain"] or "") == 31,
                       "machineState": state.get("machine_state", ""),
                       "inventoryMode": state.get("inventory_mode", ""), "inventory": payload(machines)})
    contradiction = [dict(row, provenance="clean") if row["name"] == "dev-01" else row for row in rows]
    unlisted = [row for row in rows if row["name"] != "dev-01"]

    body = (SCENARIO
            .replace("@@STATES@@", json.dumps(states))
            .replace("@@EXTRA@@", json.dumps({"contradiction": payload(contradiction),
                                              "unlisted": payload(unlisted)}))
            .replace("@@OUT@@", json.dumps(str(out)))
            .replace("@@BASE@@", str(runtime.FAILURE_BASE)))
    harness = runtime.HARNESS
    require(harness.count("@@GRAB@@") == 1, "the runtime harness changed shape")
    runtime.HARNESS = harness.replace("@@GRAB@@", "")
    try:
        return runtime.scenario_source(width, HEIGHT, rows, body)
    finally:
        runtime.HARNESS = harness


def run_scene(directory: Path, source: str, messages: list[str], compositor: str) -> list[dict]:
    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    require(bool(runner), "Qt 6 qmlscene is required")
    path = directory / "bar-core.qml"
    path.write_text(source, encoding="utf-8")
    try:
        result = subprocess.run(
            [str(runner), str(path)], capture_output=True, text=True, timeout=120, check=False,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                 "QT_FORCE_STDERR_LOGGING": "1", "QML_DISABLE_DISK_CACHE": "1",
                 "XDG_CACHE_HOME": str(directory / "cache")},
        )
    except subprocess.TimeoutExpired:
        raise SystemExit(f"Bar core focus contract: {compositor}: the scene never completed") from None
    lines = (result.stdout + result.stderr).splitlines()
    records = [json.loads(line.split("BARCORE ", 1)[1]) for line in lines if "BARCORE " in line]
    noise = [line for line in lines if line.strip() and "BARCORE " not in line
             and "Could not find the Qt platform plugin" not in line
             and "QStandardPaths" not in line
             and not line.startswith("qt.tools.qmlscene.deprecated:")]
    code = result.returncode
    if code >= runtime.FAILURE_BASE and code - runtime.FAILURE_BASE < len(messages):
        raise SystemExit(f"Bar core focus contract: {compositor}: "
                         f"{messages[code - runtime.FAILURE_BASE]}")
    require(code == 0 and not noise, f"{compositor}: Qt execution failed ({code}): {noise[:6]}")
    return records


# ----------------------------------------------------------------- pixels

def rgb(colour: str) -> tuple[int, int, int]:
    require(re.fullmatch(r"#[0-9a-fA-F]{6}", colour) is not None, f"colour {colour!r}")
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def distance(first: tuple[int, ...], second: tuple[int, ...]) -> int:
    return max(abs(a - b) for a, b in zip(first, second, strict=True))


def pixel(image: bytes, width: int, x: float, y: float) -> tuple[int, int, int]:
    offset = (int(y) * width + int(x)) * 3
    red, green, blue = image[offset:offset + 3]
    return red, green, blue


def hue_nearest(colour: tuple[int, int, int], palette: dict) -> str:
    """The domain whose colour points the same way in RGB."""
    def unit(value: tuple[int, ...]) -> tuple[float, ...]:
        norm = sum(channel * channel for channel in value) ** 0.5 or 1.0
        return tuple(channel / norm for channel in value)

    here = unit(colour)
    return max(DOMAINS, key=lambda domain: sum(
        a * b for a, b in zip(here, unit(rgb(palette["dom_" + domain])), strict=True)))


def check_render(compositor: str, state: dict, record: dict, image: bytes, palette: dict) -> None:
    where = f"{compositor}/{state['name']}"
    width = int(record["width"])
    if state["name"].startswith("long-"):
        workspaces = record["workspaces"]
        require(workspaces["observed"] == [1, 2, 3, 4, 5]
                and {2, 5} <= set(workspaces["visible"])
                and len(workspaces["visible"]) + workspaces["overflow"] == 5,
                f"{where}: the crowded workspace fixture lost occupied, active or urgent slots")
    bounds = []
    for item in record["geometry"]:
        require(item["visible"] and item["width"] > 0 and item["height"] > 0,
                f"{where}: required item {item['name']} is hidden or has no geometry")
        require(0 <= item["x"] < item["x"] + item["width"] <= width
                and 0 <= item["y"] < item["y"] + item["height"] <= record["height"],
                f"{where}: {item['name']} escapes the {width}-pixel rail: {item}")
        for other in bounds:
            require(item["x"] + item["width"] <= other["x"]
                    or other["x"] + other["width"] <= item["x"]
                    or item["y"] + item["height"] <= other["y"]
                    or other["y"] + other["height"] <= item["y"],
                    f"{where}: {item['name']} overlaps {other['name']} on the {width}-pixel rail")
        bounds.append(item)
    ground = rgb(record["rail"])
    text = rgb(record["text"])
    identities = {domain: rgb(palette["dom_" + domain]) for domain in DOMAINS}
    cx, cy = record["core"]
    centre = pixel(image, width, cx, cy)
    expect = state["expect"]

    require(record["kind"] == ("unknown" if expect == "unknown"
                               else "host" if expect == "host" else "machine"),
            f"{where}: the bar placed focus on {record['kind']}")
    require(record["words"] == state["words"] and record["wordsVisible"],
            f"{where}: the focus item says {record['words']!r}")
    require(rgb(record["wordsColour"]) == text,
            f"{where}: the focus words carry a colour; the sphere and the core do")

    segment = next(item for item in bounds if item["name"] == "provenance-badge")
    tone = text if expect == "unknown" else identities[expect]

    def tint(alpha: float) -> tuple[int, ...]:
        return tuple(round(back + alpha * (front - back))
                     for back, front in zip(ground, tone, strict=True))

    x = segment["x"] + segment["width"] / 2
    y = segment["y"]
    wash = pixel(image, width, x, y + 2)
    require(distance(wash, tint(0.10)) <= 2, f"{where}: incorrect focus segment wash: {wash}")
    # Qt composites the translucent border over the segment's fill.
    rim = pixel(image, width, x, y)
    require(distance(rim, tint(0.55)) <= 3, f"{where}: incorrect focus segment border: {rim}")

    sphere = pixel(image, width, *record["sphere"])
    if expect == "unknown" or "machine_state" in state:
        require(distance(sphere, wash) <= 6, f"{where}: the neutral sphere is filled: {sphere}")
        sx, sy = record["sphere"]
        reach = record["sphereSize"] / 2
        ring = [pixel(image, width, sx + dx, sy + dy)
                for dy in range(-int(reach), int(reach) + 1)
                for dx in range(-int(reach), int(reach) + 1)
                if (dx + 0.5) ** 2 + (dy + 0.5) ** 2 <= reach ** 2]
        brightest = max(ring, key=sum)
        require(rgb(record["sphereTone"]) == text,
                f"{where}: the outline differs from the neutral text tone")
        # The one-pixel rim is antialiased at bar size. Its pixels must be
        # the text tone composited over the segment wash, with a visible coverage.
        coverage = (sum(brightest) - sum(wash)) / (sum(text) - sum(wash))
        composite = tuple(round(back + coverage * (front - back))
                          for back, front in zip(wash, text, strict=True))
        require(0.75 <= coverage <= 1 and distance(brightest, composite) <= 6,
                f"{where}: the neutral sphere has no neutral outline: {brightest}")
        for identity, colour in identities.items():
            require(distance(brightest, colour) >= NEUTRAL_DISTANCE,
                    f"{where}: the neutral outline uses the {identity} colour")

    if expect == "unknown":
        require(record["hollow"], f"{where}: Unknown is not drawn hollow")
        # The mark sits on its own control fill. Its ground is read in the
        # gap above the core, where geometry B draws nothing.
        mark = pixel(image, width, cx, cy - (record["coreRadius"] + record["outerRadius"]) / 2)
        require(distance(centre, mark) <= 6, f"{where}: the Unknown core is filled: {centre}")
        reach = record["coreRadius"]
        ring = [pixel(image, width, cx + dx, cy + dy)
                for dy in range(-int(reach) - 1, int(reach) + 2)
                for dx in range(-int(reach) - 1, int(reach) + 2)
                if (dx + 0.5) ** 2 + (dy + 0.5) ** 2 <= (reach + 1) ** 2]
        brightest = max(ring, key=sum)
        require(distance(brightest, mark) > NEUTRAL_DISTANCE,
                f"{where}: the Unknown core has no visible outline")
        for domain, colour in identities.items():
            require(distance(brightest, colour) >= NEUTRAL_DISTANCE,
                    f"{where}: Unknown is drawn in the {domain} colour: {brightest}")
        require(not record["classified"], f"{where}: the Unknown sphere is coloured")
        require(record["accessible"] == "Focus: Not verified" and record["description"],
                f"{where}: accessible name {record['accessible']!r}")
        return

    if expect != "host":
        x, y, w, h = record["nameRect"]
        require(segment["x"] <= x < x + w <= segment["x"] + segment["width"]
                and segment["y"] <= y < y + h <= segment["y"] + segment["height"],
                f"{where}: Machine name escapes the focus segment")
        # Sample strictly inside the label, away from the neighbouring
        # sphere, separator and border. Antialiased ink approaches textPrimary.
        require(any(distance(pixel(image, width, px, py), text) < 32
                    for py in range(math.ceil(y) + 1, math.floor(y + h) - 1)
                    for px in range(math.ceil(x) + 1, math.floor(x + w) - 1)),
                f"{where}: Machine name has no painted foreground")

    domain = "host" if expect == "host" else expect
    require(not record["hollow"] and record["level"] == 1, f"{where}: the core is not filled")
    require(distance(centre, identities[domain]) <= 6,
            f"{where}: the core is {centre}, not the {domain} colour {identities[domain]}")
    require(record["sphereDomain"] == domain and record["isHost"] == (domain == "host"),
            f"{where}: the focus sphere is not the {domain} sphere")
    identity_words = record["words"]
    if "machine_state" in state:
        require(not record["classified"] and record["sphereState"] == state["machine_state"],
                f"{where}: an unsupported Machine state was normalized or drawn as supported")
        state_word = state["machine_state"] or "state not confirmed"
        require(state_word in record["words"].split(" · ")
                and record["description"] == state_word,
                f"{where}: the unsupported Machine state is not visible and accessible")
        identity_words = identity_words.removesuffix(" · " + state_word)
    else:
        require(record["classified"] and hue_nearest(sphere, palette) == domain,
                f"{where}: the focus sphere is drawn {sphere}, not in the {domain} colour")
    # A screen reader hears the same network from the sphere as from the words.
    if domain != "host":
        machine = identity_words.removeprefix("Focus: ").split(" · ")[0]
        heard = f"{machine}, {DISPLAY_NAMES[domain]}, "
        require(record["sphereName"].startswith(heard)
                and ("machine_state" in state or record["sphereName"] == heard + "running"),
                f"{where}: the focus sphere is read aloud as {record['sphereName']!r}")
    # Colour never stands alone: a coloured sphere has its domain as a word.
    require(identity_words == "Focus: Host" if domain == "host"
            else identity_words.endswith(" · " + DISPLAY_NAMES[domain]),
            f"{where}: the focus item shows a colour without the domain word")
    spoken = ("Focus: Host" if domain == "host"
              else identity_words.replace(" · ", " on network "))
    require(record["accessible"] == spoken,
            f"{where}: accessible name {record['accessible']!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renders", type=Path, help="keep the bar captures in this directory")
    args = parser.parse_args()

    fixture = load_fixture()
    mapping_contract()
    palette = json.loads(PALETTE.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(prefix="bar-core-focus-") as temporary:
        scratch = Path(temporary)
        lines = adapter_lines(fixture, scratch)
        resolve = resolver_context(fixture, scratch)
        title_independence(fixture, lines, resolve)

        staged = runtime.stage()
        try:
            for compositor, width in ((compositor, width) for compositor in COMPOSITORS
                                      for width in WIDTHS):
                label = compositor if width == WIDTHS[0] else f"{compositor}-{width}"
                out = scratch / label
                source, messages = scene(fixture, lines[compositor], resolve, out, width)
                records = run_scene(staged, source, messages, label)
                require([record["name"] for record in records]
                         == [state["name"] for state in focus_states(fixture)],
                         f"{compositor}: not every state was captured")
                if args.renders:
                    args.renders.mkdir(parents=True, exist_ok=True)
                    (args.renders / f"{label}.json").write_text(
                        json.dumps(records, indent=2) + "\n", encoding="utf-8")
                images = []
                for state, record in zip(focus_states(fixture), records, strict=True):
                    capture = Path(f"{out}-{state['name']}.png")
                    image = png_pixels(capture, (int(record["width"]), int(record["height"])))
                    if args.renders:
                        args.renders.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(capture, args.renders / capture.name)
                    check_render(label, state, record, image, palette)
                    images.append(image)
                require(len(set(images[:4])) == 4,
                        f"{compositor}: two focus states share one bar drawing")
        finally:
            shutil.rmtree(staged, ignore_errors=True)

    print("Bar core focus contract: OK (Sway and Hyprland: empty desktop, dev, dirty, unmapped, "
          "terminal and stale focus; focus-only recovery on stale rails; painted Machine names; "
          "title-independent focus sentences and palette tints; hollow Unknown core; "
          "unelided domain/state words for 31-character names; one line in every state; "
          "1440/800/1280/1920-pixel geometry with five occupied workspaces; fade and "
          "reduced motion)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
