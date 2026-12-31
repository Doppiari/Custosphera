#!/usr/bin/env python3
"""Isolated Qt runtime contract for the shared HyperLab shell.

Static contracts cannot tell whether the shell can instantiate. C9.2 shipped a
root that assigned a property the rail does not declare while the component
that required it received none, and every text-matching gate stayed green.

This contract loads the real production QML in an offscreen Qt process with
controlled fixtures and no bridge, service, compositor or hardware access. It
asserts three things:

  1. the tree instantiates and Qt reports nothing on stderr -- a binding
     error, an unknown property or a type error all surface there;
  2. the truth rules hold under adversarial input: an unreadable source never
     looks empty, a default is never published as an observation, and a claim
     is only accepted at its canonical rung;
  3. the behaviour rules hold: every destination opens, selection resolves by
     identifier, confirmation is target-bound and spent exactly once, and
     nothing lands outside a small viewport.

Layer-shell and floating-window hosts are adapted to plain items in a
temporary copy, each given a named output fixture (two outputs, as a laptop
with an external display reports them), so empty output names can never mask
a routing fault. Capability replies are bridge-shaped JSON passed through the
real ShellState correlation and validation.

What this harness does NOT prove, and what therefore remains physical
acceptance: the real shell.qml root under Quickshell (its wiring is pinned by
text in check_root_wiring), native window activation and compositor focus,
real process lifetimes and cancellation ordering, layer-shell keyboard grabs,
and hotplug of real outputs. Nothing here writes to the repository, and no
fixture value ever reaches runtime.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab"
PALETTE = ROOT / "themes/trust-model/rendered/hyperlab-palette-quickshell.json"
OUT = os.environ.get("HYPERLAB_RENDER_OUT")

# Surfaces whose host is a compositor window in production.
WINDOW_FILES = (
    "FullscreenFrame.qml",
    "HyperLabDesktop.qml",
    "HyperLabBar.qml",
    "OsdSurface.qml",
    "LauncherSurface.qml",
    "SystemPanel.qml",
    "WorkspaceSurface.qml",
)

# Replaced by fixtures: transport, not truth or presentation.
STUBBED = ("ShellActions.qml", "MachineActions.qml", "ShellIpc.qml", "shell.qml")
SCENE_TIMEOUT = 90


def strip_blocks(source: str, *type_names: str) -> str:
    """Remove whole `Type { ... }` object blocks, braces balanced."""
    for name in type_names:
        while True:
            match = re.search(r"(?m)^([ \t]*)" + name + r"[ \t]*\{", source)
            if not match:
                break

            index = match.end()
            depth = 1
            while index < len(source) and depth:
                if source[index] == "{":
                    depth += 1
                elif source[index] == "}":
                    depth -= 1
                index += 1

            source = source[:match.start()] + source[index:]

    return source


def adapt_window(source: str) -> str:
    """Adapt a layer-shell or floating window host to a plain rectangle."""
    for line in (
        "import Quickshell.Wayland\n",
        "import Quickshell.Io\n",
        "import Quickshell\n",
    ):
        source = source.replace(line, "")

    floating = "FloatingWindow {" in source

    source = source.replace("PanelWindow {", "Rectangle {")
    source = source.replace("FloatingWindow {", "Rectangle {")
    source = source.replace("    screen: modelData\n", "")

    # Window-host properties are declared rather than stripped, so the
    # bindings that compute them stay under test.
    if floating:
        source = source.replace(
            "Rectangle {\n    id: workspace\n",
            "Rectangle {\n    id: workspace\n\n"
            "    property string title\n"
            "    property var minimumSize\n"
            "    property var screen: null\n",
            1,
        )

    source = re.sub(
        r"    anchors \{\n        top: true\n        bottom: true\n"
        r"        left: true\n        right: true\n    \}\n",
        "    anchors.fill: parent\n",
        source,
    )
    source = re.sub(
        r"    anchors \{\n        top: true\n        left: true\n"
        r"        right: true\n    \}\n",
        "    anchors.left: parent.left\n    anchors.right: parent.right\n"
        "    anchors.top: parent.top\n    height: implicitHeight\n",
        source,
    )
    source = re.sub(
        r"(?m)^\s*WlrLayershell\.keyboardFocus:\n\s+.*\n", "", source
    )
    source = re.sub(
        r"(?m)^\s*(exclusiveZone: .*|exclusionMode: .*|WlrLayershell\..*)\n",
        "",
        source,
    )
    source = source.replace("    mask: Region {}\n", "")
    source = re.sub(r"    mask: Region \{.*?\n    \}\n\n", "", source, flags=re.S)

    # A plain item has no output of its own; the harness gives every surface
    # a named screen fixture, exactly as production screens are named, so
    # an empty origin can never silently own a transient surface.
    source = source.replace(
        "    property var modelData\n", "    property var screen: null\n"
    )

    return source


def adapt_state(source: str) -> str:
    """Keep every truth rule; remove only the process and file transport."""
    source = source.replace("import Quickshell\nimport Quickshell.Io\n", "")
    source = source.replace("Scope {", "Item {", 1)
    # The Guardian's motion setting comes from the unit's environment and is
    # read once. Here a scenario sets it, and it starts empty, as on a host
    # where nothing sets the variable: every other scenario runs with it off.
    motion = ('    readonly property string guardianMode: '
              'Quickshell.env("CUSTOSPHERA_GUARDIAN_MOTION") ?? ""\n')
    if source.count(motion) != 1:
        raise SystemExit("HyperLab Quickshell runtime contract: ShellState does not read the "
                         "Guardian's motion setting once, from CUSTOSPHERA_GUARDIAN_MOTION")
    source = source.replace(motion, '    property string guardianMode: ""\n')
    telemetry_process = re.search(r"    Process \{\n        id: telemetryProcess\n.*?^    \}\n",
                                  source, re.M | re.S)
    network_process = re.search(r"    Process \{\n        id: networksProcess\n.*?^    \}\n",
                                source, re.M | re.S)
    features_file = re.search(r"    FileView \{\n        id: featuresFile\n.*?^    \}\n",
                              source, re.M | re.S)
    network_deadline = re.search(r"    Timer \{\n        id: networksDeadline\n.*?^    \}\n",
                                source, re.M | re.S)
    nitro_process = re.search(r"    Process \{\n        id: nitroProcess\n.*?^    \}\n",
                              source, re.M | re.S)
    nitro_deadline = re.search(r"    Timer \{\n        id: nitroDeadline\n.*?^    \}\n",
                               source, re.M | re.S)
    wallpaper_process = re.search(r"    Process \{\n        id: wallpaperModeProcess\n.*?^    \}\n",
                                  source, re.M | re.S)
    workspace_process = re.search(r"    Process \{\n        id: workspaceProcess\n.*?^    \}\n",
                                  source, re.M | re.S)
    workspace_restart = re.search(r"    Timer \{\n        id: workspaceRestart\n.*?^    \}\n",
                                  source, re.M | re.S)
    ring_file = re.search(r"    FileView \{\n        id: fullscreenRingStateFile\n.*?^    \}\n",
                          source, re.M | re.S)
    evidence_clocks = re.findall(r"    Timer \{\n        id: (?:provenance(?:EvidenceClock[AB]"
                                 r"|ConnectingClock)|fullscreenCueClock|networksClock)"
                                 r"\n.*?^    \}\n",
                                 source, re.M | re.S)
    # One function reads the host's clock, so a scenario can move it. Every
    # age and deadline goes through clockNow(); only the two values taken
    # while the shell is created read it directly.
    wall = "    function wallNow() {\n        return Date.now();\n    }\n"
    direct = re.findall(r"(?m)^.*Date\.now\(\).*$", source.replace(wall, ""))
    if (source.count(wall) != 1 or direct != ["    property real observationNow: Date.now()",
                                              "    readonly property real startedAt: Date.now()"]):
        raise SystemExit("HyperLab Quickshell runtime contract: ShellState reads the host's clock "
                         f"outside clockNow(): {direct}")
    source = source.replace(wall, "    property real wallFixtureShift: 0\n"
                                  + wall.replace("Date.now()", "Date.now() + state.wallFixtureShift"))
    source = strip_blocks(source, "Process", "FileView", "SystemClock", "Timer")
    # The Host evidence clocks stay real: a scenario reads which request each
    # one times and expires them through provenanceEvidenceExpired(). So does
    # the clock that ends the fast period of a window that was Host, and those
    # of the fullscreen ring's cue and of "Show networks".
    if len(evidence_clocks) == 5:
        source = source.replace("    id: state\n", "    id: state\n" + "".join(evidence_clocks) + """
    function provenanceFixtureClocks() {
        return [[provenanceEvidenceClockA.running, provenanceEvidenceClockA.request],
                [provenanceEvidenceClockB.running, provenanceEvidenceClockB.request]];
    }
    readonly property bool provenanceFixtureConnecting: provenanceConnectingClock.running
        && provenanceConnectingClock.interval === state.provenanceConnectingMs
    QtObject {
        id: keyboardLightFile
        property int reads: 0
        function reload() { reads++; }
    }
    readonly property int fixtureKeyboardReads: keyboardLightFile.reads
    readonly property var fixtureCueClock: fullscreenCueClock
    readonly property var fixtureNetworksClock: networksClock
""", 1)
    source = source.replace(
        '    property string productRaw: ""',
        "    property string productRaw: " + json.dumps((ROOT / "tools/product.yml").read_text(encoding="utf-8")),
    )
    source = source.replace(
        "    readonly property alias clock: shellClock\n",
        "    property var clock: QtObject {\n"
        "        readonly property date date: new Date(2026, 8, 22, 9, 41)\n"
        "    }\n",
    )
    source = re.sub(r"(?m)^\s+(themeStateFile|keyboardStateFile"
                    r"|rgbModeStateFile|reducedMotionStateFile"
                    r"|ambientMotionStateFile|fullscreenRingStateFile|paletteFile)\.reload\(\);\n",
                    "", source)
    source = re.sub(
        r"    Component\.onCompleted: \{[^}]*\}\n", "", source
    )
    source = re.sub(
        r"(?m)^\s+if \(!\w+Process\.running\)\n\s+\w+Process\.running = true;\n",
        "",
        source,
    )
    if (network_process and features_file and network_deadline
            and nitro_process and nitro_deadline and ring_file and wallpaper_process
            and workspace_process and workspace_restart and telemetry_process):
        process = process_stand_in(network_process[0], "networksProcess")
        nitro = process_stand_in(nitro_process[0], "nitroProcess")
        wallpaper = process_stand_in(wallpaper_process[0], "wallpaperModeProcess")
        # Started with the shell, and ending as Quickshell 0.3 reports it: the
        # output, the exit, then running, which already reads false. The
        # shell's own handler of that signal stays and records the launches.
        record = "launches = launches.concat([command.slice()]);"
        for old, new in ((f"        onRunningChanged: if (running) {record}\n", ""),
                         ("            if (running)\n                return;\n",
                          f"            if (running) {{\n                {record}\n                return;\n            }}\n"),
                         ("        running: true\n", "        Component.onCompleted: running = true\n"),
                         ("            running = false;\n            exited(code, 0);\n",
                          "            exited(code, 0);\n            running = false;\n")):
            if wallpaper.count(old) != 1:
                raise SystemExit("HyperLab Quickshell runtime contract: the wallpaper reading "
                                 f"does not start with the shell or lost a handler: {old!r}")
            wallpaper = wallpaper.replace(old, new)
        # The workspace watcher runs from the start and gives one line per
        # snapshot; its handlers and the timer that starts it again are real.
        # So is the rule that opens its standard input; a line written to it
        # is recorded, never sent.
        workspace = workspace_process[0]
        for old, new in (("    Process {\n", "    QtObject {\n"),
                         ("        id: workspaceProcess\n",
                          "        id: workspaceProcess\n        property var command\n"
                          "        property QtObject stdout\n        property var written: []\n"
                          "        function write(data) { written = written.concat([data]); }\n"),
                         ("        stdinEnabled: ", "        property bool stdinEnabled: "),
                         ("        running: true\n", "        property bool running: true\n"),
                         ("SplitParser {\n", "QtObject {\n            signal read(string data)\n")):
            if workspace.count(old) != 1:
                raise SystemExit("HyperLab Quickshell runtime contract: the workspace watcher "
                                 f"does not run from the start or lost a handler: {old!r}")
            workspace = workspace.replace(old, new)
        features = features_file[0].replace("FileView {", "QtObject {", 1)
        features = features.replace("        id: featuresFile\n", """        id: featuresFile
        property string path
        property bool watchChanges
        property bool printErrors
        property string contents: ""
        signal fileChanged()
        signal loadFailed()
        signal loaded()
        signal textChanged()
        function reload() {}
        function text() { return contents; }
""")
        # The fullscreen ring's setting: a write is recorded, never performed,
        # and what the file then holds comes in through the real handlers.
        ring = ring_file[0].replace("FileView {", "QtObject {", 1)
        ring = ring.replace('Quickshell.env("HOME")', '"/home/fixture"')
        ring = ring.replace("FileViewError.FileNotFound", "2")
        ring = ring.replace("        id: fullscreenRingStateFile\n", """        id: fullscreenRingStateFile
        property string path
        property bool printErrors
        property bool atomicWrites
        property string contents: ""
        property var writes: []
        signal textChanged()
        signal loadFailed(int error)
        function text() { return contents; }
        function setText(text) { writes = writes.concat([text]); }
""")
        # The telemetry poll keeps its generation, its collector and its exit
        # handler; a scenario answers it by hand.
        sources = process_stand_in(telemetry_process[0], "telemetryProcess")
        for identifier in ("ramProcess", "gpuProcess", "vmProcess",
                           "outsideDomainsProcess"):
            sources += ("    QtObject { id: " + identifier
                        + "; property bool running: false; property real startedAt: 0 }\n")
        source = source.replace("    id: state\n", "    id: state\n" + sources + process + nitro + wallpaper + features + ring
                                + workspace + workspace_restart[0] + """
    readonly property var workspaceFixtureProcess: workspaceProcess
    readonly property var workspaceFixtureRestart: workspaceRestart
    readonly property var telemetryFixtureProcess: telemetryProcess
    readonly property var wallpaperFixtureLaunches: wallpaperModeProcess.launches
    function wallpaperFixtureComplete(raw, code) { wallpaperModeProcess.complete(raw, code); }
    function wallpaperFixtureFailedStart() { wallpaperModeProcess.running = false; }
    readonly property string fullscreenRingFixturePath: fullscreenRingStateFile.path
    readonly property var fullscreenRingFixtureWrites: fullscreenRingStateFile.writes
    function fullscreenRingFixtureLoad(raw) {
        fullscreenRingStateFile.contents = raw;
        fullscreenRingStateFile.textChanged();
    }
    function fullscreenRingFixtureFailed(error) { fullscreenRingStateFile.loadFailed(error); }
    QtObject { id: networksDeadline; function restart() {} function stop() {} }
    // The ambient-motion setting file: a write is recorded, never performed.
    QtObject { id: ambientMotionStateFile; property var writes: []
        function setText(text) { writes = writes.concat([text]); } }
    readonly property var ambientMotionFixtureWrites: ambientMotionStateFile.writes
    readonly property var networkFixtureLaunches: networksProcess.launches
    readonly property var networkFixtureSignals: networksProcess.signals
    function networkFixtureComplete(raw, code) { networksProcess.complete(raw, code); }
    function networkFixtureLoad(raw) { featuresFile.contents = raw; featuresFile.textChanged(); featuresFile.loaded(); }
    function networkFixtureUnreadable() { featuresFile.loadFailed(); }
    function networkFixtureChanged() { featuresFile.fileChanged(); }
    function networkFixtureLoadedWithoutTextChange() { featuresFile.loaded(); }
    function networkFixtureFailedStart() { networksProcess.running = false; }
    readonly property int networkFixtureDeadline: networksDeadline.interval
    readonly property string networkFixturePath: featuresFile.path
    function networkFixtureTimeout() { networksDeadline.triggered(); }
    QtObject { id: nitroDeadline; function restart() {} function stop() {} }
    readonly property var nitroFixtureLaunches: nitroProcess.launches
    readonly property var nitroFixtureSignals: nitroProcess.signals
    function nitroFixtureComplete(raw, code) { nitroProcess.complete(raw, code); }
    function nitroFixtureFailedStart() { nitroProcess.running = false; }
    readonly property int nitroFixtureDeadline: nitroDeadline.interval
    readonly property bool nitroFixtureDeadlineArmed: nitroDeadline.running
    function nitroFixtureTimeout() { nitroDeadline.triggered(); }
""", 1)
        source = source.replace(
            "    QtObject { id: networksDeadline; function restart() {} function stop() {} }",
            network_deadline[0], 1,
        )
        source = source.replace(
            "    QtObject { id: nitroDeadline; function restart() {} function stop() {} }",
            nitro_deadline[0], 1,
        )
    else:
        # Without the transport blocks no scenario could prove polling,
        # deadlines or correlation; refuse rather than run a weaker harness.
        raise SystemExit("HyperLab Quickshell runtime contract: ShellState "
                         "feature or bridge transport blocks are missing")
    return source


def with_receivers(source: str, directory: Path) -> str:
    """The scenario with the real ShellIpc.qml beside the state, handlers adapted.

    The adaptation is the one the documentation renders use. A command reaches
    the shell only through these receivers, so a scenario that calls the state
    itself says nothing about the command.
    """
    sys.path.insert(0, str(ROOT / "tools/docs"))
    import render_demo

    (directory / "ShellIpc.qml").write_text(
        render_demo.adapt_ipc((QML / "ShellIpc.qml").read_text(encoding="utf-8")),
        encoding="utf-8")
    anchor = "ShellState { id: sharedState }"
    if source.count(anchor) != 1:
        raise SystemExit("HyperLab Quickshell runtime contract: the harness lost its ShellState")
    return source.replace(anchor, anchor + """
    ShellIpc { id: sharedIpc; shellState: sharedState; shellSurfaces: sharedSurfaces; theme: sharedTheme }
    function ipcTarget(name) {
        for (const object of sharedIpc.resources)
            if (object.target === name)
                return object;
        return null;
    }""")


def process_stand_in(block: str, identifier: str) -> str:
    """Replace a real bridge Process with a recording stand-in.

    The production command binding, buffer, stdout handler and exit handler
    stay in place; only launching and signalling become observable records.
    """
    process = block.replace("Process {", "QtObject {", 1)
    process = process.replace(f"        id: {identifier}\n", f"""        id: {identifier}
        property var command
        property bool running: false
        property QtObject stdout
        property var launches: []
        property var signals: []
        signal exited(int code, int status)
        function signal(number) {{ signals = signals.concat([number]); }}
        function complete(raw, code) {{
            stdout.text = raw;
            stdout.streamFinished();
            running = false;
            exited(code, 0);
        }}
        onRunningChanged: if (running) launches = launches.concat([command.slice()]);
""")
    return process.replace("StdioCollector {", "QtObject {\n"
                           "            property string text: \"\"\n"
                           "            signal streamFinished()", 1)


def adapt_theme(source: str) -> str:
    source = source.replace("import Quickshell\nimport Quickshell.Io\n", "")
    source = source.replace("Scope {", "QtObject {", 1)
    source = strip_blocks(source, "FileView")
    source = re.sub(r"    Component\.onCompleted: \{.*?\n    \}\n", "", source,
                    flags=re.S)
    source = source.replace("        paletteFile.reload();\n", "")
    source += (
        "\n// Fixture: the reviewed rendered palette, applied directly.\n"
    )
    return source


def stage() -> Path:
    directory = Path(tempfile.mkdtemp(prefix="hyperlab-runtime-"))

    for path in QML.glob("*.qml"):
        if path.name in STUBBED:
            continue

        text = path.read_text(encoding="utf-8")

        if path.name in WINDOW_FILES:
            text = adapt_window(text)
        elif path.name == "ShellState.qml":
            text = adapt_state(text)
        elif path.name == "Theme.qml":
            text = adapt_theme(text)

        (directory / path.name).write_text(text)

    shutil.copytree(QML / "interactive-map", directory / "interactive-map")
    return directory


MACHINE_TEMPLATE = {
    "state": "running",
    "provenance": "clean",
    "gpu": "GPU held",
    "gpu_relation": "held",
    "memory_mb": 8192,
    "vcpus": 4,
    "network": "clean",
    "networks": ["clean"],
    "managed": True,
    "vfio": True,
    "lifecycle": "permanent",
    "device_profile": "vfio",
    "blocked": None,
    "os": "Arch Linux",
}


def machines(count: int) -> list[dict]:
    order = ("clean", "dev", "services", "dirty", "lab", "unclassified")
    states = ("running", "shut off", "paused", "unknown")
    rows = []

    for index in range(count):
        row = dict(MACHINE_TEMPLATE)
        row["name"] = f"fixture-{index:03d}"
        row["provenance"] = order[index % len(order)]
        row["state"] = states[index % len(states)]
        row["gpu_relation"] = "held" if index == 0 else "configured"
        if index % 5 == 0:
            row["os"] = None
            row["networks"] = None
            row["network"] = None
            row["vcpus"] = None
        rows.append(row)

    return rows


HARNESS = """import QtQuick
import QtQuick.Window

Window {
    id: window

    width: @@WIDTH@@
    height: @@HEIGHT@@
    visible: true
    color: sharedTheme.base

    // This Qt build emits nothing for console output, so the first failing
    // check is reported through the exit code and resolved back to its
    // source text by the harness.
    property int firstFailure: -1

    function check(condition, code) {
        if (!condition && window.firstFailure < 0)
            window.firstFailure = code;
    }

    function find(item, name) {
        if (!item)
            return null;

        if (item.objectName === name)
            return item;

        const children = item.children || [];

        for (let index = 0; index < children.length; index++) {
            const found = find(children[index], name);

            if (found)
                return found;
        }

        return null;
    }

    function visibleText(item, text) {
        if (!item || item.visible === false)
            return false;
        if (item.text !== undefined && String(item.text) === text)
            return true;
        const children = item.children || [];
        return children.some(child => visibleText(child, text));
    }

    Tokens { id: sharedTokens }
    Icons { id: sharedIcons }

    Theme {
        id: sharedTheme
        Component.onCompleted: {
            sharedTheme.palette = @@PALETTE@@;
            sharedTheme.paletteAvailable = true;
        }
    }

    // Two named outputs, as a laptop with an external display reports them.
    // activeOutput mirrors the shell root's resolution (pinned statically to
    // shell.qml by main()): the observed focused output when it is live,
    // otherwise the first live output -- never "every output".
    ShellSurfaces {
        id: sharedSurfaces

        networksViewEnabled: sharedState.networksViewEnabled
        nitroViewEnabled: sharedState.nitroViewEnabled
        liveOutputs: ["eDP-1", "HDMI-A-1"]
        workspaceScreen: workspaceSurface.screen
        activeOutput: {
            const focused = sharedState.focusedOutput;

            return sharedSurfaces.liveOutputs.indexOf(focused) >= 0
                ? focused
                : (sharedSurfaces.liveOutputs.length > 0
                    ? sharedSurfaces.liveOutputs[0]
                    : "");
        }
    }
    // Other executed contracts inject their objects beside this declaration.
    ShellState { id: sharedState }
    readonly property bool networksFixturePageVisible: sharedSurfaces.workspaceOpen
        && sharedSurfaces.workspaceView === "controls"
        && sharedSurfaces.subpage === "networks"
    onNetworksFixturePageVisibleChanged:
        sharedState.networksPageVisible = networksFixturePageVisible
    readonly property bool nitroFixturePageVisible: sharedSurfaces.workspaceOpen
        && sharedSurfaces.workspaceView === "controls"
        && sharedSurfaces.subpage === "nitro"
    onNitroFixturePageVisibleChanged:
        sharedState.nitroPageVisible = nitroFixturePageVisible
    Binding {
        target: sharedState
        property: "commandSurfaceOutputs"
        value: sharedSurfaces.commandSurfaceOutputs
    }

    // Transport fixtures. They record intent and perform nothing.
    QtObject {
        id: sharedActions

        property var invoked: []
        property var workspaces: []
        property bool busy: false
        // False simulates a full queue: the action layer refuses.
        property bool accepting: true

        function labelFor(action) { return String(action); }

        function invoke(action) {
            if (!accepting)
                return false;
            invoked.push(String(action));
            return true;
        }

        function invokeWorkspace(slot) {
            if (!Number.isInteger(Number(slot)) || slot < 1 || slot > 9)
                return false;
            workspaces.push(Number(slot));
            return true;
        }

        // The bridge's reviewed host application catalogue, as listed.
        property var applications: [
            { "id": "foot", "name": "Foot", "icon": "foot" },
            { "id": "nemo", "name": "Files", "icon": "system-file-manager" }
        ]
        property var launched: []

        function launchApplication(identifier) {
            if (!applications.some(entry => entry.id === String(identifier)))
                return false;
            launched.push(String(identifier));
            return true;
        }
    }

    // Transport fixture. The capability reply is bridge-shaped JSON handed to
    // the real ShellState correlation and validation, so what the pane shows
    // is what production validation accepts -- not a hand-written answer.
    QtObject {
        id: sharedMachineActions

        property var operations: []
        property string capabilityState: @@CAPABILITY_STATE@@
        property var capabilityVerbs: @@CAPABILITY_VERBS@@
        property int serial: 0
        property var connections: []
        property bool busy: false
        property bool diagnosticsBusy: false
        property var diagnosticsCalls: []
        function collectDiagnostics(machine) {
            if (diagnosticsBusy) return false;
            const id = "diagnostics-" + (diagnosticsCalls.length + 1);
            diagnosticsBusy = true;
            diagnosticsCalls = diagnosticsCalls.concat([{id: id, machine: String(machine)}]);
            sharedState.beginDiagnostics(id, String(machine));
            return true;
        }
        function finishDiagnostics(raw, code, detail) {
            const request = diagnosticsCalls[diagnosticsCalls.length - 1];
            diagnosticsBusy = false;
            sharedState.applyDiagnostics(request.id, request.machine, raw, code, detail || "");
        }

        readonly property var verbs: ["start", "start-gpu", "start-no-gpu", "shutdown", "reboot",
            "console", "ssh", "looking-glass", "restart-capture", "verify-existing", "close-access", "force-stop"]
        readonly property var connectVerbs: ["console", "ssh", "looking-glass"]
        readonly property var streamVerbs: ["restart-capture"]

        // Stream health transport (ADR 0045): the answer is bridge-shaped
        // JSON handed to the real ShellState validation; null is a bridge
        // that could not answer.
        signal settled(string verb, string machine, string phase, string detail)
        property var streamAnswer: null
        property var streamChecks: []
        property int streamSerial: 0
        function checkStream(machine) {
            streamSerial += 1;
            streamChecks = streamChecks.concat([String(machine)]);
            sharedState.beginStreamHealth(streamSerial, String(machine));
            if (streamAnswer !== null)
                sharedState.applyStreamHealth(streamSerial, String(machine),
                                              JSON.stringify(streamAnswer), 0, "");
            else
                sharedState.applyStreamHealth(streamSerial, String(machine), "", 2,
                                              "fixture bridge unavailable");
            return true;
        }
        readonly property var powerVerbs: ["start-gpu", "start-no-gpu", "start", "shutdown", "reboot"]
        readonly property var gpuStartVerbs: ["start-gpu", "start-no-gpu"]
        readonly property var advancedVerbs: ["force-stop"]

        // Active durable operations by machine, shaped like the tracker's
        // presentation records ({id, machine, verb, phase, ...}). Empty means
        // no operation to reattach to; a scenario may add one.
        property var activeOperations: ({})
        property var viewed: []

        function activeOperationFor(machine) {
            return activeOperations[String(machine)] || null;
        }
        function viewOperation(machine) {
            const record = activeOperationFor(machine);
            if (record === null)
                return false;
            viewed = viewed.concat([record.id]);
            return true;
        }

        // Mirrors MachineActions.labelFor so the fixture reads like the
        // product rather than like its verb identifiers.
        function busyFor(machine) { return busy; }
        function labelFor(verb) {
            switch (String(verb)) {
            case "start": return "Start";
            case "start-gpu": return "Start with the GPU";
            case "start-no-gpu": return "Start without the GPU";
            case "shutdown": return "Shut down";
            case "reboot": return "Reboot guest";
            case "console": return "Console";
            case "ssh": return "SSH";
            case "looking-glass": return "Looking Glass";
            case "restart-capture": return "Restart capture";
            case "force-stop": return "Force stop";
            case "verify-existing": return "Verify";
            case "close-access": return "Close access";
            case "seal": return "Seal";
            default: return "Operation";
            }
        }

        function destructive(verb) { return ["force-stop", "close-access"].indexOf(String(verb)) >= 0; }

        // The Machines whose definition leases the GPU (ADR 0019), and what
        // the bridge says of the lease; a scenario may give it another type.
        property var gpuLeased: []
        property var gpuLeaseWord: true

        function reply(machine) {
            return JSON.stringify({
                phase: "capabilities",
                machine: { name: String(machine), state: "running",
                           managed: true, vfio: true,
                           gpu_lease: gpuLeased.indexOf(String(machine)) >= 0
                               ? gpuLeaseWord : false },
                verbs: capabilityVerbs
            });
        }

        property var probes: []

        function probe(machine, generation) {
            serial += 1;
            probes = probes.concat([String(machine)]);
            sharedState.beginCapabilityRequest(serial, String(machine), generation);
            const row = sharedState.machineById(String(machine));
            // What the bridge answers when libvirt does not list the domain.
            if (row !== null && row.state === "not-created")
                sharedState.applyCapabilityAnswer(serial, String(machine), "", 1,
                    "machine is not uniquely present in live inventory");
            else if (capabilityState === "ok")
                sharedState.applyCapabilityAnswer(
                    serial, String(machine), reply(machine), 0, "");
            else
                sharedState.applyCapabilityAnswer(
                    serial, String(machine), "", 2, "fixture bridge unavailable");
            return true;
        }
        function clearCapabilities() {
            serial += 1;
            sharedState.clearCapabilities();
        }
        function connectionActive(machine, verb) {
            return connections.indexOf(String(verb) + "\n" + String(machine)) >= 0;
        }
        function invoke(verb, machine) {
            operations.push(String(verb) + ":" + String(machine));
            return true;
        }

        // Creation transport (ADR 0017). The plan answer is bridge-shaped
        // JSON handed to the real ShellState validation; null simulates a
        // bridge that could not answer. Submissions are recorded only.
        property var createPlanAnswer: null
        property var created: []
        property string createMachine: ""
        property string createPhase: ""
        property string createDetail: ""
        property bool creating: false

        function requestCreatePlan() {
            sharedState.beginCreatePlan();
            if (createPlanAnswer !== null)
                sharedState.applyCreatePlan(JSON.stringify(createPlanAnswer), 0, "");
            else
                sharedState.applyCreatePlan("", 2, "fixture bridge unavailable");
            return true;
        }
        function submitCreate(args) {
            created = created.concat([args]);
            createMachine = String(args[1]);
            createPhase = "pending";
            return true;
        }

        // Workbench transport (ADR 0015). The answer is what the real
        // MachineActions.applyWorkbench accepted; null is a bridge that
        // could not answer.
        signal inventoryRefreshRequested()
        readonly property var workbenchVerbs: ["seal"]
        property var workbenchAnswer: null
        property var workbenchCandidates: []
        property var workbenchErrors: []
        property string workbenchState: "unknown"
        property string workbenchDetail: ""
        property int workbenchReads: 0

        function requestWorkbench() {
            workbenchReads += 1;
            if (workbenchAnswer === null) {
                workbenchState = "unavailable";
                workbenchDetail = "fixture bridge unavailable";
                return true;
            }
            workbenchCandidates = workbenchAnswer.candidates;
            workbenchErrors = workbenchAnswer.errors || [];
            workbenchState = workbenchAnswer.candidates.length ? "ready" : "empty";
            workbenchDetail = "";
            return true;
        }

        // USB transport (ADR 0038). The answer is what the real
        // MachineActions.applyUsb accepted; null is a bridge that could not
        // answer. Allows are recorded only, as "PORT SCOPE DEVICE".
        property var usbAnswer: null
        property var usbDevices: []
        property string usbState: "unknown"
        property string usbDetail: ""
        property int usbReads: 0
        property var usbAllowed: []

        function requestUsb() {
            usbReads += 1;
            if (usbAnswer === null) {
                usbState = "unavailable";
                usbDetail = "fixture bridge unavailable";
                return true;
            }
            usbDevices = usbAnswer.devices;
            usbState = usbAnswer.devices.length ? "ready" : "empty";
            usbDetail = "";
            return true;
        }
        function usbBusy(port) { return busy; }

        // Emergency stop transport (ADR 0047). The answer is bridge-shaped
        // JSON handed to the real ShellState; null is a bridge that could
        // not answer. A restore is recorded only.
        property var panicAnswer: null
        property var panicRestores: []
        function requestPanicStatus() {
            if (panicAnswer === null)
                sharedState.applyPanicStatus("", 2, "fixture bridge unavailable");
            else
                sharedState.applyPanicStatus(JSON.stringify(panicAnswer), 0, "");
            return true;
        }
        function restorePanic() {
            panicRestores = panicRestores.concat(["restore"]);
            sharedState.beginPanicRestore();
            return true;
        }
        // Mirrors MachineActions.validUsbIdentity.
        function validUsbIdentity(device) {
            return typeof device === "string" && /^[0-9a-f]{4}:[0-9a-f]{4}$/.test(device);
        }
        function allowUsb(port, scope, device) {
            usbAllowed = usbAllowed.concat(
                [String(port) + " " + String(scope) + " " + String(device)]);
            return true;
        }
    }

    Rectangle { anchors.fill: parent; color: sharedTheme.base }

    FullscreenFrame {
        id: fullscreenFrame
        screen: ({ "name": "eDP-1" })
        tokens: sharedTokens; theme: sharedTheme; shellState: sharedState
    }

    HyperLabDesktop {
        id: desktop
        screen: ({ "name": "eDP-1" })
        anchors.fill: parent
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellSurfaces: sharedSurfaces
    }

    WorkspaceSurface {
        id: workspaceSurface
        screen: ({ "name": "eDP-1" })
        anchors.fill: parent
        anchors.topMargin: sharedTokens.barHeight
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellActions: sharedActions
        machineActions: sharedMachineActions; shellSurfaces: sharedSurfaces
    }

    HyperLabBar {
        id: rail
        screen: ({ "name": "eDP-1" })
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellActions: sharedActions
        shellSurfaces: sharedSurfaces
    }

    SystemPanel {
        id: systemPanel
        screen: ({ "name": "eDP-1" })
        anchors.fill: parent
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellActions: sharedActions
        shellSurfaces: sharedSurfaces
    }

    OsdSurface {
        id: osd
        screen: ({ "name": "eDP-1" })
        anchors.fill: parent
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellSurfaces: sharedSurfaces
    }

    LauncherSurface {
        id: launcher
        screen: ({ "name": "eDP-1" })
        anchors.fill: parent
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellActions: sharedActions
        shellSurfaces: sharedSurfaces
    }

    // The same surfaces on the second output. Exactly one of each pair may
    // ever be visible.
    SystemPanel {
        id: systemPanelExternal
        screen: ({ "name": "HDMI-A-1" })
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellActions: sharedActions
        shellSurfaces: sharedSurfaces
    }

    OsdSurface {
        id: osdExternal
        screen: ({ "name": "HDMI-A-1" })
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellSurfaces: sharedSurfaces
    }

    LauncherSurface {
        id: launcherExternal
        screen: ({ "name": "HDMI-A-1" })
        tokens: sharedTokens; theme: sharedTheme; icons: sharedIcons
        shellState: sharedState; shellActions: sharedActions
        shellSurfaces: sharedSurfaces
    }

    Component.onCompleted: {
        sharedState.applyMachinePayload(JSON.stringify(@@INVENTORY@@));
        sharedState.applyTrustPayload(JSON.stringify(@@TRUST@@));
        sharedState.applyGpuPayload(JSON.stringify(@@GPU@@));
        sharedState.applyTelemetryPayload(JSON.stringify(@@TELEMETRY@@));
        sharedState.applyWorkspacePayload(JSON.stringify(@@WORKSPACES@@));
        sharedState.applyFocusPayload(JSON.stringify(@@FOCUS@@));
    }

    Timer {
        id: settleTimer

        property var callback: null

        interval: 400
        repeat: false

        onTriggered: if (settleTimer.callback) settleTimer.callback()
    }

    Timer {
        interval: 400
        running: true
        repeat: false

        onTriggered: {
            @@SCENARIO@@
            @@GRAB@@
        }
    }
}
"""


FAILURE_BASE = 40

# The scenarios that reach the state through the real ShellIpc.qml receivers.
RECEIVER_SCENARIOS = ("fullscreen-frame", "fullscreen-label", "fullscreen-label-short")


def number_checks(body: str) -> tuple[str, list[str]]:
    """Replace each check message with an index, keeping the text."""
    messages: list[str] = []
    out: list[str] = []
    index = 0

    while True:
        position = body.find("check(", index)

        if position < 0:
            out.append(body[index:])
            break

        out.append(body[index:position])

        cursor = position + len("check(")
        depth = 1
        comma = -1

        while cursor < len(body) and depth:
            character = body[cursor]

            if character in "([{":
                depth += 1
            elif character in ")]}":
                depth -= 1
            elif character == "," and depth == 1 and comma < 0:
                comma = cursor
            elif character == '"':
                cursor += 1
                while cursor < len(body) and body[cursor] != '"':
                    cursor += 2 if body[cursor] == "\\" else 1

            cursor += 1

        condition = body[position + len("check("):comma].strip()
        message = body[comma + 1:cursor - 1].strip()

        out.append(f"check({condition}, {len(messages)})")
        messages.append(" ".join(message.split()))

        index = cursor

    return "".join(out), messages


def scenario_source(
    width: int,
    height: int,
    inventory: list[dict],
    body: str,
    capability_state: str = '"ok"',
    capability_verbs: str | None = None,
    trust: dict | None = None,
    gpu: dict | None = None,
    out: str = "",
) -> tuple[str, list[str]]:
    verbs = capability_verbs or json.dumps({
        "start": {"available": False, "reason": "machine is already running"},
        "start-gpu": {"available": False, "reason": "This Machine has no GPU lease"},
        "start-no-gpu": {"available": False, "reason": "This Machine has no GPU lease"},
        "shutdown": {"available": True, "reason": ""},
        "reboot": {"available": True, "reason": ""},
        "console": {"available": True, "reason": ""},
        "ssh": {
            "available": False,
            "reason": "strict runtime SSH inventory is unavailable",
        },
        "looking-glass": {"available": True, "reason": ""},
        "restart-capture": {
            "available": False,
            "reason": "only a Linux Looking Glass capture can be restarted",
        },
        "verify-existing": {"available": True, "reason": ""},
        "close-access": {"available": True, "reason": ""},
        "force-stop": {"available": True, "reason": ""},
        "diagnostics": {"available": True, "reason": ""},
    })

    exit_call = (
        "Qt.exit(window.firstFailure < 0 ? 0 : "
        + str(FAILURE_BASE)
        + " + window.firstFailure);"
    )

    # A surface that has just opened is mid-animation, so the screenshot
    # waits for the entry transition to settle before grabbing.
    grab = (
        "settleTimer.callback = function() { "
        "window.contentItem.grabToImage(function(result) { "
        f'result.saveToFile("{out}"); {exit_call} }}); }}; '
        "settleTimer.restart();"
        if out else exit_call
    )

    numbered, messages = number_checks(body)

    return (
        HARNESS
        .replace("@@WIDTH@@", str(width))
        .replace("@@HEIGHT@@", str(height))
        .replace("@@PALETTE@@", PALETTE.read_text(encoding="utf-8"))
        .replace("@@CAPABILITY_STATE@@", capability_state)
        .replace("@@CAPABILITY_VERBS@@", verbs)
        .replace(
            "@@INVENTORY@@",
            json.dumps({
                "text": f"{len(inventory)}/{len(inventory)}",
                "class": "ok",
                "machines_available": True,
                "machines": inventory,
            }),
        )
        .replace(
            "@@TRUST@@",
            json.dumps(trust or {
                "text": "clean 3", "tooltip": "GPU claimed for clean",
                "class": "warn", "known": True, "claimed": True,
                "identity": "clean", "level": 3,
            }),
        )
        .replace(
            "@@GPU@@",
            json.dumps(gpu or {
                "text": "fixture-000", "class": "",
                "known": True, "owner": "fixture-000", "bound": True,
            }),
        )
        .replace(
            "@@TELEMETRY@@",
            json.dumps({
                "temperature": {"text": "48°C", "class": "", "detail": "cpu"},
                "network": {
                    "text": "wifi", "class": "", "detail": "wlan0 up",
                    "kind": "wifi",
                },
                "audio": {
                    "text": "110%", "class": "", "detail": "default sink",
                    "percent": 110, "muted": False, "maximum": 125,
                },
                "battery": {
                    "text": "80%", "class": "", "detail": "Discharging",
                    "present": True, "capacity": 80,
                },
                "host": {
                    "text": "fixture-host-01", "class": "",
                    "detail": "kernel host name", "name": "fixture-host-01",
                },
            }),
        )
        .replace(
            "@@WORKSPACES@@",
            json.dumps({"active": 2, "output": "eDP-1",
                        "occupied": [1, 2, 5], "urgent": [5]}),
        )
        .replace(
            "@@FOCUS@@", json.dumps({"app_id": "foot", "window_id": "0x1"})
        )
        .replace("@@SCENARIO@@", numbered)
        .replace("@@GRAB@@", grab)
    ), messages


def run(
    runner: str,
    directory: Path,
    name: str,
    source: str,
    messages: list[str],
) -> None:
    scene = directory / "scenario.qml"
    scene.write_text(source)

    try:
        result = subprocess.run(
            [runner, str(scene)],
            capture_output=True,
            text=True,
            timeout=SCENE_TIMEOUT,
            env={
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QUICK_BACKEND": "software",
                # Without a controlling terminal Qt logs to journald, which
                # would hide binding errors from the noise check below.
                "QT_FORCE_STDERR_LOGGING": "1",
            },
            check=False,
        )
    except subprocess.TimeoutExpired:
        # An uncaught JavaScript exception stops the scenario before it can
        # exit, so a hang is a runtime failure, not a slow machine.
        raise SystemExit(
            "HyperLab Quickshell runtime contract: "
            f"{name} never completed -- an uncaught runtime error"
        ) from None

    noise = "\n".join(
        line for line in result.stderr.splitlines()
        if line.strip()
        and "Could not find the Qt platform plugin" not in line
        and "QStandardPaths" not in line
        and not line.startswith("qt.tools.qmlscene.deprecated:")
    )

    code = result.returncode

    if code >= FAILURE_BASE and code - FAILURE_BASE < len(messages):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: "
            f"{name}: {messages[code - FAILURE_BASE]}"
        )

    if code or noise:
        raise SystemExit(
            "HyperLab Quickshell runtime contract: "
            f"{name} failed ({code})\n{noise}\n{result.stdout}"
        )

    print(f"  runtime scenario OK: {name}")


NETWORK_ROWS = [
    {"name": "fixture-up", "state": "active", "subnet": "192.0.2.0/26",
     "forward": "nat", "trust": 3, "gateway": "192.0.2.1",
     "dhcp": {"start": "192.0.2.10", "end": "192.0.2.50"}},
    {"name": "fixture-down", "state": "inactive", "subnet": None,
     "forward": None, "trust": None, "gateway": False, "dhcp": False},
    {"name": "fixture-absent", "state": "missing", "subnet": "198.51.100.0/24",
     "forward": "isolated", "trust": 0, "gateway": None, "dhcp": None},
]

NETWORKS_DISABLED = r"""
            sharedSurfaces.openWorkspace("controls");
            check(!sharedState.networksViewEnabled, "Networks starts enabled");
            check(sharedState.networkFixtureDeadline === 15000,
                  "Networks completion deadline differs from its documented bound");
            check(sharedState.networkFixturePath === "/etc/xdg/quickshell/hyperlab/features.json",
                  "Networks feature file path differs from deployment");
            check(!sharedSurfaces.openSubpage("networks"), "disabled direct Networks navigation succeeded");
            check(find(workspaceSurface, "section-networks") === null
                  && find(workspaceSurface, "chip-networks") === null,
                  "disabled Networks tab exists");
            check(!sharedState.requestNetworks(), "disabled Networks read accepted");
            check(sharedState.networkFixtureLaunches.length === 0,
                  "disabled Networks page launched a request");
            for (const raw of ["", "{", "null", "[]", '{}',
                              '{"networks_view_enabled":"false"}',
                              '{"networks_view_enabled":1}',
                              '{"networks_view_enabled":null}',
                              '{"networks_view_enabled":true,"networks_view_enabled":false}',
                              '{"networks_view_enabled":false,"networks_view_enabled":true}',
                              '{"networks_view_enabled":true,"extra":false}']) {
                sharedState.applyFeatures('{"networks_view_enabled":true}');
                sharedState.applyFeatures(raw);
                check(!sharedState.networksViewEnabled, "invalid feature document enabled Networks");
                check(!sharedSurfaces.openSubpage("networks"), "invalid feature permitted direct navigation");
            }
            // Whether Caps Lock is a second Super: a third member of the same
            // document, with the same refusals.
            check(!sharedState.capsLockIsSuper, "a document without the Caps Lock member claims it");
            sharedState.networkFixtureLoad(
                '{"networks_view_enabled": true, "nitro_view_enabled": false, "caps_lock_is_super": true}\n');
            check(sharedState.capsLockIsSuper && sharedState.networksViewEnabled
                  && !sharedState.nitroViewEnabled, "the document of a Caps Lock host was not read");
            sharedState.applyFeatures('{"caps_lock_is_super":false,"networks_view_enabled":true}');
            check(!sharedState.capsLockIsSuper && sharedState.networksViewEnabled,
                  "a false Caps Lock member was not read independently");
            for (const raw of ["", "{}", '{"networks_view_enabled":true}',
                              '{"caps_lock_is_super":"true"}', '{"caps_lock_is_super":1}',
                              '{"caps_lock_is_super":true,"extra":false}',
                              '{"caps_lock_is_super":true,"caps_lock_is_super":true}',
                              '{"caps_lock_is_super":true,"nitro_view_enabled":true,"caps_lock_is_super":true}',
                              '{"networks_view_enabled":true,"nitro_view_enabled":true,"caps_lock_is_super":true,"networks_view_enabled":true}',
                              '{"nitro_view_enabled":true,"nitro_view_enabled":true,"caps_lock_is_super":true}']) {
                sharedState.applyFeatures('{"caps_lock_is_super":true}');
                check(sharedState.capsLockIsSuper, "a single Caps Lock member was not read");
                sharedState.applyFeatures(raw);
                check(!sharedState.capsLockIsSuper && !sharedState.nitroViewEnabled,
                      "a document without a valid Caps Lock member claims it: " + raw);
            }
            sharedState.networkFixtureLoad('{"networks_view_enabled":true}');
            sharedState.networkFixtureUnreadable();
            check(!sharedState.networksViewEnabled, "unreadable feature document kept Networks enabled");
            sharedState.networkFixtureLoad('{"networks_view_enabled":true}');
            sharedState.networkFixtureChanged();
            check(!sharedState.networksViewEnabled, "changed feature document kept cached enablement");
            sharedState.networkFixtureLoadedWithoutTextChange();
            check(sharedState.networksViewEnabled, "successful unchanged feature reload did not restore enablement");
            sharedState.applyFeatures('{"networks_view_enabled":false}');
            sharedSurfaces.openWorkspacePage("controls", "networks", false);
            check(sharedSurfaces.subpage === "session", "disabled page opened by workspace navigation");
            check(sharedState.networkFixtureLaunches.length === 0,
                  "invalid features launched network inventory");
"""

# The host's clock is corrected backwards while the shell runs.
CLOCK_STEP = """
            function at(shift) {
                sharedState.wallFixtureShift = shift;
                sharedState.observationNow = sharedState.clockNow();
            }
            const trusted = () => sharedState.sourceState(sharedState.trustSourceState, sharedState.trustObservedAt);
            const sealed = () => sharedState.sealSources.some(source => source.fresh);
            function readings() {
                return [trusted(), sharedState.sourceState("ok", sharedState.machinesObservedAt),
                        sharedState.sourceState("ok", sharedState.telemetryObservedAt)];
            }
            at(0);
            check(readings().every(value => value === "ok") && sharedState.gpuOwnership.known,
                  "fixture readings are not current");

            // Already stale, then the clock goes back by an hour.
            at(120000);
            check(readings().every(value => value === "stale") && !sharedState.gpuOwnership.known && !sealed(),
                  "two minutes without a reading left one current");
            at(120000 - 3600000);
            check(readings().every(value => value === "stale") && !sharedState.gpuOwnership.known && !sealed(),
                  "a clock step back made a stale reading current again");
            at(150000 - 3600000);
            check(readings().every(value => value === "stale") && !sharedState.gpuOwnership.known && !sealed(),
                  "a stale reading became current after a clock step back");

            // Only a new reading restores it, shows the corrected time, and
            // ages from there like any other, across a second step too.
            sharedState.applyGpuPayload(JSON.stringify({text: "", known: true, owner: "fixture-000", bound: true}));
            check(sharedState.gpuOwnership.known, "a fresh reading after a clock step back is not current");
            check(sharedState.observedText(sharedState.gpuObservedAt)
                  === Qt.formatDateTime(new Date(sharedState.wallNow()), "HH:mm"),
                  "a reading after a clock step back shows the time before the correction");
            at(210000 - 3600000);
            check(sharedState.gpuOwnership.known, "a reading a minute old is not current");
            at(210000 - 7200000);
            check(sharedState.gpuOwnership.known, "a clock step back aged a current reading");
            at(241000 - 7200000);
            check(!sharedState.gpuOwnership.known, "a reading taken after a clock step back never ages");

            // A poll that hangs across a step is still stopped at its bound.
            const poll = {running: false, startedAt: 0};
            sharedState.startPoll(poll);
            at(243000 - 7200000);
            at(243000 - 10800000);
            sharedState.startPoll(poll);
            check(poll.running, "a clock step back stopped a young poll");
            at(290000 - 10800000);
            sharedState.startPoll(poll);
            check(!poll.running, "a hung poll outlived its bound after a clock step back");
"""

NETWORKS_LOADING = r"""
            const rows = @@NETWORK_ROWS@@;
            sharedState.observationNow = sharedState.startedAt + 91000;
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedSurfaces.openWorkspacePage("controls", "networks", false);
            check(sharedState.networksStatus === "loading",
                  "Networks first read after shell uptime became unavailable");
            check(visibleText(workspaceSurface, "Reading declared networks")
                  && !visibleText(workspaceSurface, "Networks unavailable"),
                  "Networks first read after shell uptime lost its loading label");
            // The simulated wait ends when the fixture's fresh answer arrives.
            sharedState.observationNow = Date.now();
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksStatus === "ready",
                  "Networks first answer after shell uptime did not become ready");
            sharedSurfaces.closeWorkspace();
            sharedState.observationNow = sharedState.startedAt + 182000;
            sharedSurfaces.openWorkspacePage("controls", "networks", false);
            check(sharedState.networksStatus === "loading",
                  "Networks reopening after shell uptime became unavailable");
            check(visibleText(workspaceSurface, "Reading declared networks")
                  && !visibleText(workspaceSurface, "Networks unavailable"),
                  "Networks reopening after shell uptime lost its loading label");
            sharedState.networkFixtureTimeout();
            check(sharedState.networksStatus === "unavailable"
                  && visibleText(workspaceSurface, "Networks unavailable"),
                  "Networks aged-shell read did not fail at its own deadline");
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksStatus === "unavailable",
                  "Networks aged-shell timeout accepted a late answer");
            sharedState.requestNetworks();
            sharedState.observationNow = Date.now();
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksStatus === "ready",
                  "Networks aged-shell read did not recover with a fresh answer");
"""

NETWORKS = r"""
            const rows = @@NETWORK_ROWS@@;
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            check(sharedState.networksViewEnabled, "boolean true did not enable Networks");
            check(sharedState.networkFixtureLaunches.length === 0,
                  "enabled hidden Networks page polled");
            sharedSurfaces.openWorkspace("controls");
            check(sharedSurfaces.openSubpage("networks"), "enabled Networks navigation refused");
            const generation = sharedState.networksFlightGeneration;
            check(JSON.stringify(sharedState.networkFixtureLaunches[0])
                  === JSON.stringify(["/usr/local/bin/privatestack-hyperlab", "network-inventory"]),
                  "Networks transport command differs");
            check(sharedState.networkFixtureLaunches.length === 1,
                  "opening Networks did not request once");
            sharedState.refreshSlowMetrics();
            check(!sharedState.requestNetworks(), "overlapping Networks read accepted");
            check(sharedState.networkFixtureLaunches.length === 1,
                  "overlapping Networks process launched");
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksStatus === "ready", "valid Networks result rejected");
            check(sharedState.networksRows.length === 3, "Networks row count changed");
            check(sharedState.networksRows[1].state === "inactive",
                  "inactive network normalized to active");
            check(sharedState.networksRows[2].state === "missing",
                  "missing network normalized to active");
            check(!Object.prototype.hasOwnProperty.call(sharedState.networksRows[0], "trust"),
                  "numeric network trust published for presentation");
            check(sharedState.networksRows[0].gateway === rows[0].gateway
                  && JSON.stringify(sharedState.networksRows[0].dhcp) === JSON.stringify(rows[0].dhcp)
                  && sharedState.networksRows[1].gateway === false && sharedState.networksRows[1].dhcp === false
                  && sharedState.networksRows[2].gateway === null && sharedState.networksRows[2].dhcp === null,
                  "network gateway or DHCP changed between the CLI and presentation");
            // Allow repeaters and layout to settle before inspecting real labels.
            settleTimer.callback = function() {
                const sidebarTab = find(workspaceSurface, "section-networks");
                const tab = sidebarTab && sidebarTab.visible ? sidebarTab
                    : find(workspaceSurface, "chip-networks");
                check(tab !== null && tab.visible, "enabled Networks tab invisible");
                check(visibleText(workspaceSurface, "fixture-up")
                      && visibleText(workspaceSurface, "fixture-down")
                      && visibleText(workspaceSurface, "fixture-absent"),
                      "Networks names not visible");
                check(visibleText(workspaceSurface, "Libvirt observation: active")
                      && visibleText(workspaceSurface, "Libvirt observation: inactive")
                      && visibleText(workspaceSurface, "Libvirt observation: missing"),
                      "Networks observed state labels changed");
                check(visibleText(workspaceSurface, "Configured subnet: 192.0.2.0/26")
                      && visibleText(workspaceSurface, "Configured forwarding: isolated")
                      && visibleText(workspaceSurface, "Configured subnet: Unknown"),
                      "Networks configuration labels changed");
                check(visibleText(workspaceSurface, "Libvirt state does not prove firewall rules, DNS separation, reachability, VPN or host trust."),
                      "Networks isolation limits not visible");
                check(sharedState.networksRows[0].subnet === rows[0].subnet,
                      "Networks configured subnet changed");
                const page = find(workspaceSurface, "networks-page");
                check(page && page.width > 0 && page.width <= workspaceSurface.width,
                      "Networks page escapes small viewport");
                tab.forceActiveFocus();
                check(tab.activeFocus && tab.activeFocusOnTab, "Networks tab cannot take keyboard focus");
                const next = tab.nextItemInFocusChain(true);
                check(next && next !== tab, "Networks keyboard navigation is trapped");
                const last = find(workspaceSurface, "network-row-fixture-absent");
                check(last && last.activeFocusOnTab, "Network rows cannot be reached with Tab");
                last.forceActiveFocus();
                check(last.activeFocus, "Network row did not take keyboard focus");
                const point = last.mapToItem(window.contentItem, 0, 0);
                check(point.x >= 0 && point.x + last.width <= window.width
                      && point.y >= 0 && point.y + last.height <= window.height,
                      "focused Network row remains outside small viewport");
                sharedSurfaces.openSubpage("session");
                tab.activate();
                check(sharedSurfaces.subpage === "networks", "Networks keyboard control failed to navigate");
                sharedState.applyFeatures('{"networks_view_enabled":false}');
                check(sharedSurfaces.subpage === "session", "disabling Networks failed to withdraw page");
                check(!visibleText(workspaceSurface, "fixture-up"), "disabled Networks content stays visible");
                Qt.exit(window.firstFailure < 0 ? 0 : 40 + window.firstFailure);
            };
            settleTimer.restart();
            return;
"""

NETWORKS_FAILURES = r"""
            const rows = @@NETWORK_ROWS@@;
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedSurfaces.openWorkspacePage("controls", "networks", false);
            function answer(raw, code) {
                if (!sharedState.networksInFlight)
                    sharedState.requestNetworks();
                sharedState.networkFixtureComplete(raw, code);
                return sharedState.networksStatus === "ready" || sharedState.networksStatus === "empty";
            }
            check(answer("[]", 0), "empty network array rejected");
            check(sharedState.networksStatus === "empty", "empty network array not explicitly empty");
            check(visibleText(workspaceSurface, "No declared networks"), "empty Networks label missing");
            for (const raw of ["", "{", "null", '{}', '{"class":"error"}',
                              JSON.stringify([rows[0], rows[0]]),
                              JSON.stringify([rows[0], null]),
                              JSON.stringify([rows[0], []]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {state: "up"})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {name: "../bad"})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {subnet: 3})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {forward: false})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {gateway: undefined})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {dhcp: undefined})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {gateway: "gw;rm"})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {gateway: true})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {dhcp: "on"})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1], {dhcp: {start: "10.0.0.2"}})]),
                              JSON.stringify([rows[0], Object.assign({}, rows[1],
                                  {dhcp: {start: "10.0.0.2", end: "10.0.0.9", hosts: 3}})]),
                              JSON.stringify([rows[0], {name: "bad", state: "active"}]),
                              JSON.stringify([Object.assign({}, rows[0], {subnet: "bad\nvalue"})]),
                              JSON.stringify([Object.assign({}, rows[0], {subnet: ""})]),
                              JSON.stringify([Object.assign({}, rows[0], {subnet: "x".repeat(129)})]),
                              JSON.stringify([Object.assign({}, rows[0], {forward: "bad value"})]),
                              JSON.stringify([Object.assign({}, rows[0], {forward: "x".repeat(33)})]),
                              JSON.stringify([Object.assign({}, rows[0], {name: "x".repeat(64)})]),
                              JSON.stringify(Array.from({length: 513}, (_, index) =>
                                  Object.assign({}, rows[0], {name: "net-" + index})))]) {
                check(!answer(raw, 0), "malformed Networks inventory accepted");
                check(sharedState.networksStatus === "unavailable" && sharedState.networksRows.length === 0,
                      "bad Networks inventory published an empty result or valid prefix");
                check(visibleText(workspaceSurface, "Networks unavailable"),
                      "unavailable Networks label missing");
                check(answer(JSON.stringify(rows), 0), "Networks did not recover after malformed result");
            }
            check(!answer(JSON.stringify(rows), 1) && sharedState.networksStatus === "unavailable",
                  "failed Networks process published rows");
            check(answer(JSON.stringify(rows), 0), "Networks process failure did not recover");
            sharedState.observationNow = sharedState.networksObservedAt + 90000;
            check(sharedState.networksStatus === "ready", "Networks expired before shared freshness boundary");
            sharedState.observationNow = sharedState.networksObservedAt + 90001;
            check(sharedState.networksStatus === "stale" && sharedState.networksRows.length === 0,
                  "stale Networks observation appears current");
            check(visibleText(workspaceSurface, "Networks observation is stale"),
                  "stale Networks label missing");
            sharedState.observationNow = Date.now();
            check(answer(JSON.stringify(rows), 0) && sharedState.networksStatus === "ready",
                  "fresh Networks answer did not recover from stale");
            sharedState.requestNetworks();
            sharedState.networkFixtureTimeout();
            check(sharedState.networksStatus === "unavailable", "Networks timeout did not become unavailable");
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksStatus === "unavailable",
                  "late answer after Networks timeout was published");
            check(sharedState.networkFixtureSignals.indexOf(9) >= 0,
                  "Networks timeout did not stop its owned process");
            check(answer(JSON.stringify(rows), 0), "Networks timeout did not recover");
            sharedState.refreshSlowMetrics();
            check(sharedState.networksInFlight, "slow cadence failed to request visible Networks");
            sharedState.networkFixtureFailedStart();
            sharedState.networkFixtureTimeout();
            check(sharedState.networksStatus === "unavailable" && !sharedState.networksInFlight,
                  "Networks failed start did not settle within its deadline");
            check(answer(JSON.stringify(rows), 0), "Networks failed start did not recover");
"""

NETWORKS_LATE = r"""
            const rows = @@NETWORK_ROWS@@;
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedSurfaces.openWorkspacePage("controls", "networks", false);
            const old = sharedState.networksFlightGeneration;
            sharedSurfaces.closeWorkspace();
            check(!sharedState.networksPending, "hiding Networks kept a pending observation");
            check(sharedState.networkFixtureSignals.indexOf(9) >= 0,
                  "Networks hide did not stop its bridge process");
            sharedSurfaces.openWorkspacePage("controls", "networks", false);
            check(sharedState.networkFixtureLaunches.length === 1,
                  "reopening Networks overlapped a retiring process");
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksRows.length === 0,
                  "hidden Networks answer published on reopen");
            const next = sharedState.networksFlightGeneration;
            check(next !== old && sharedState.networkFixtureLaunches.length === 2,
                  "reopened Networks did not launch a new generation");
            check(!sharedState.finishNetworks(old, JSON.stringify(rows), 0),
                  "old Networks generation replaced outstanding new request");
            check(sharedState.networksPending && sharedState.networksRows.length === 0,
                  "old Networks answer consumed the new request");
            const signalsBeforeDisable = sharedState.networkFixtureSignals.length;
            sharedState.applyFeatures('{"networks_view_enabled":false}');
            check(sharedState.networkFixtureSignals.length === signalsBeforeDisable + 1
                  && sharedState.networkFixtureSignals[signalsBeforeDisable] === 9,
                  "Networks disable did not stop its bridge process");
            check(sharedSurfaces.subpage === "session", "disabled Networks subpage retained");
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedSurfaces.openSubpage("networks");
            sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
            check(sharedState.networksRows.length === 0,
                  "disabled and re-enabled Networks accepted late answer");
            const current = sharedState.networksFlightGeneration;
            check(current !== next, "Networks disable/re-enable reused request generation");
            check(sharedState.finishNetworks(current, JSON.stringify(rows), 0)
                  && sharedState.networksStatus === "ready", "current Networks reply did not recover");
            sharedSurfaces.openSubpage("audio");
            const launches = sharedState.networkFixtureLaunches.length;
            sharedState.refreshSlowMetrics();
            check(!sharedState.requestNetworks() && sharedState.networkFixtureLaunches.length === launches,
                  "hidden Networks page polled");
"""


# The broker's status envelope as the unprivileged client prints it
# (hyperlab-nitro-control-client.py: json.dumps(response, sort_keys=True)).
NITRO_STATUS = {
    "ok": True,
    "status": {
        "capabilities": {"battery_limiter": True, "effect": False,
                         "fan": True, "per_zone": True},
        "model": "Nitro AN515-55",
        "persistence": {"overrides": [], "saved": {"battery_limiter": None,
                        "fan": None, "per_zone": None},
                        "scope_default": "runtime", "supported": True},
        "runtime": {"battery_limiter": True, "fan": "40,55",
                    "per_zone": "ff0000,00ff00,0000ff,FFFFFF,60"},
    },
}

# The exact bytes the common role installs with Networks switched off
# (host_desktop_common_contract); the shipped default turns Networks on.
NITRO_FEATURES_OFF = r"'{\"networks_view_enabled\": false, \"nitro_view_enabled\": false}\n'"
NITRO_FEATURES_ON = r"'{\"networks_view_enabled\": false, \"nitro_view_enabled\": true}\n'"

NITRO_HELPERS = r"""
            const status = @@NITRO_STATUS@@;
            function nitroVariant(change) {
                const copy = JSON.parse(JSON.stringify(status));
                change(copy);
                return JSON.stringify(copy);
            }
            function nitroAnswer(raw, code) {
                if (!sharedState.nitroInFlight)
                    sharedState.requestNitro();
                sharedState.nitroFixtureComplete(raw, code);
                return sharedState.nitroStatus === "current"
                    || sharedState.nitroStatus === "unsupported";
            }
            function nitroControls(item) {
                if (!item || item.visible === false)
                    return 0;
                const own = item.interactive === true || item.actionable === true
                    || item.checkable === true || item.editable === true ? 1 : 0;
                const children = item.children || [];
                return own + children.reduce((sum, child) => sum + nitroControls(child), 0);
            }
            const readbackLabels = ["CPU fan setting: 40%", "GPU fan setting: 55%",
                "Battery charge limiter readback: on", "Zone 1: #ff0000", "Zone 2: #00ff00",
                "Zone 3: #0000ff", "Zone 4: #ffffff", "Keyboard brightness: 60%"];
            function anyReadback() {
                return readbackLabels.some(label => visibleText(workspaceSurface, label))
                    || visibleText(workspaceSurface, "Battery charge limiter readback: off");
            }
"""

# One network for each id and three whose id reads like a display name. One
# Machine in each of them, one known only by its attachment and one only by its
# identity. No Machine is named after a network.
NAMED_NETWORKS = [
    {"name": name, "state": "active", "subnet": f"192.0.2.{index * 32}/27", "forward": forward,
     "trust": trust, "gateway": f"192.0.2.{index * 32 + 1}", "dhcp": False}
    for index, (name, forward, trust) in enumerate((
        ("clean", "nat", 3), ("dev", "nat", 2), ("services", "nat", None), ("dirty", "nat", 1),
        ("lab", "isolated", 0), ("trusted", "nat", None), ("Trusted", "nat", None), ("Offline", "nat", None)))
]
NAMED_MACHINES = [
    dict(MACHINE_TEMPLATE, name=f"desk-{index}", provenance=name, network=name, networks=[name],
         gpu="No passthrough", gpu_relation="none", runtime_present=True, runtime_drift=False)
    for index, name in enumerate(("clean", "dev", "services", "dirty", "lab"))
]
NAMED_MACHINES += [dict(NAMED_MACHINES[4], name="desk-5", provenance="unclassified"),
                   dict(NAMED_MACHINES[0], name="desk-6", network=None, networks=None)]
NAMED_MACHINES += [
    dict(NAMED_MACHINES[5], name=f"desk-{index}", network=name, networks=[name])
    for index, name in enumerate(("trusted", "Trusted", "Offline"), start=7)
]
NAMED_PLAN = {"phase": "create-plan", "plan": {
    "schema": 1, "machine_id_pattern": "^[a-z0-9][a-z0-9-]{1,30}$", "host": {"vcpus": 8},
    "guest_key": {"available": True, "reason": "", "fingerprint": "SHA256:fixture"},
    "templates": [{
        "id": "any-network", "display_name": "Any network", "creatable": True, "blocked_reason": "",
        "lifecycles": ["permanent"], "default_lifecycle": "permanent",
        "network_profiles": ["clean", "dev", "services", "dirty", "lab"], "default_network": "dev",
        "resource_profiles": ["balanced"], "default_resource_profile": "balanced",
        "profiles": {"balanced": {"memory_mb": 4096, "vcpus": 2, "disk_gib": 24}},
        "custom": None, "provision": {"password": False}}],
}}

# The names a network has on screen, and the ids that stay below it.
NETWORK_NAMES = r"""
            const shown = {clean: "Trusted", dev: "Dev", services: "Services", dirty: "Risky", lab: "Offline"};
            function texts(item, out) {
                if (!item || item.visible === false) return out;
                for (const text of [item.text, item.accessibleName, item.Accessible.name, item.Accessible.description])
                    if (typeof text === "string" && text.length > 0) out.push(text);
                for (const child of item.children || []) texts(child, out);
                return out;
            }
            function nodes(item, wanted) {
                const out = wanted(item) ? [item] : [];
                return out.concat(...Array.from(item.children || []).map(child => nodes(child, wanted)));
            }
            function ids(root) { return texts(root, []).filter(text => /\b(clean|dirty|lab)\b/i.test(text)); }
            function says(root, word) { return texts(root, []).some(text => text === word); }
            // The heading of a group as it is drawn, and not the words of its tiles.
            function heading(group) {
                const found = nodes(group, item => item.Accessible.role === Accessible.Heading && item.visible);
                if (found.length !== 1) return "";
                return found[0].font.capitalization === Font.AllUppercase ? found[0].text.toUpperCase() : found[0].text;
            }
            // The words are drawn whole: nothing cut, and no line broken inside a word.
            function whole(root, words) {
                const found = nodes(root, item => item.visible && item.truncated !== undefined && item.text === words);
                return found.length > 0 && found.every(item => !item.truncated && item.contentWidth <= item.width + 0.5
                                                               && item.lineCount <= words.split(" ").length);
            }
            // Three networks are not reviewed and read like one that is.
            const custom = {trusted: "custom trusted", Trusted: "custom Trusted", Offline: "custom Offline"};
            const every = Object.values(shown).concat(Object.values(custom)).join(",");

            for (const id in shown)
                check(sharedTheme.provenanceLabel(id) === shown[id] && sharedTheme.networkLabel(id) === shown[id],
                      "a network id lost its display name");
            check(sharedTheme.provenanceLabel("other") === "Unknown" && sharedTheme.provenanceLabel("trusted") === "Unknown",
                  "an identity outside the reviewed set is not Unknown");
            check(sharedTheme.provenanceLabel("unclassified") === "Unclassified" && sharedTheme.provenanceLabel("") === "Unclassified",
                  "an unclassified identity is not Unclassified");
            for (const [name, label] of Object.entries(custom).concat([["host", "custom host"], ["DEV", "custom DEV"],
                                         ["hl-lab-testbed", "hl-lab-testbed"], ["trusted-2", "trusted-2"], ["Clean", "Clean"],
                                         // An observed attachment may hold spaces.
                                         ["custom trusted", "custom custom trusted"], ["Custom Trusted", "custom Custom Trusted"],
                                         [" Trusted", "custom  Trusted"], ["my net", "my net"]]))
                check(sharedTheme.networkLabel(name) === label,
                      "a network that is not one of the five borrowed a reviewed name");

            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                machines: sharedState.machines.concat([{name: "outside-1", state: "running", networks: ["dirty", "trusted"],
                    memory_mb: 2048, vcpus: 2, lifecycle: "external"}, {name: "outside-2", state: "running", networks: null,
                    memory_mb: 2048, vcpus: 2, lifecycle: "external"}])}));
            sharedState.networksMachinesVisible = true;
            sharedSurfaces.openWorkspace("machines");
            sharedState.requestNetworks();
            sharedState.networkFixtureComplete(JSON.stringify(@@NAMED_NETWORKS@@), 0);
            check(sharedState.networksStatus === "ready", "the network fixture was refused");
            const stage = find(workspaceSurface, "machine-stage");
            settleTimer.callback = function() {
                for (const id in shown) {
                    const card = find(stage, "band-entry-" + id);
                    check(card !== null && says(card, shown[id])
                          && card.Accessible.name.indexOf("Network " + shown[id] + ", ") === 0,
                          "a network card does not show the display name");
                    check(heading(find(stage, "machine-group-" + id)) === shown[id].toUpperCase(),
                          "the heading of a group is not the display name of its network");
                }
                for (const id in custom) {
                    const card = find(stage, "band-entry-" + id);
                    check(says(card, custom[id]) && card.Accessible.name.indexOf("Network " + custom[id] + ", ") === 0,
                          "the card of a custom network reads like a reviewed one");
                    check(heading(find(stage, "machine-group-" + id)) === custom[id],
                          "the heading of a custom network reads like another one");
                }
                for (const [index, name] of Object.values(shown).concat(["", "", ...Object.values(custom)]).entries())
                    check(name === "" || (whole(find(stage, "machine-tile-desk-" + index), name)
                                          && whole(find(stage, "band-entry-" + sharedState.machines[index].network), name)),
                          "a card or a tile cuts the name of a network");
                check(texts(find(stage, "external-machine-outside-1"), []).some(text => text === "Network Risky, custom trusted"),
                      "an external Machine does not show the names of its networks");
                for (const layout of ["grid", "list"]) {
                    stage.layoutMode = layout;
                    check(texts(stage, []).length > 20 && ids(stage).length === 0,
                          "the Machines page shows the id of a network as its name");
                }
                // The list has its own headings, one above the first row of each network.
                const list = find(stage, "machine-dense-list");
                const headings = [];
                for (let index = 0; index < list.count; index++) {
                    list.positionViewAtIndex(index, ListView.Contain);
                    list.forceLayout();
                    headings.push(heading(list.itemAtIndex(index)));
                }
                // The five in their order; the others follow the inventory.
                const drawn = headings.filter(text => text !== "");
                check(drawn.slice(0, 5).join(",") === Object.values(shown).map(name => name.toUpperCase()).join(",")
                      && drawn.slice(5).sort().join(",") === Object.values(custom).concat(["NETWORK UNKNOWN"]).sort().join(","),
                      "a heading of the list is not the name of its network, or reads like another one");
                stage.layoutMode = "grid";

                // The field finds a network by what the page shows and by its id.
                for (const [query, found, outside] of [
                        ["risky", "desk-3", "outside-1"], ["dirty", "desk-3", "outside-1"], ["services", "desk-2", ""],
                        ["offline", "desk-4,desk-5,desk-9", ""], ["lab", "desk-4,desk-5", ""],
                        ["trusted", "desk-0,desk-6,desk-7,desk-8", "outside-1"], ["clean", "desk-0,desk-6", ""],
                        ["outside", "", "outside-1,outside-2"]]) {
                    stage.query = query;
                    check(stage.filteredOutside.map(row => row.name).join(",") === outside,
                          "the filter does not find an external Machine by the name and the id of its network");
                    check(stage.filtered.map(row => row.name).sort().join(",") === found,
                          "the filter does not find a network by its name and by its id");
                }
                stage.query = "";
                find(stage, "band-entry-dirty").activated();
                check(stage.networkFilter === "dirty" && stage.filtered.length === 1,
                      "a network card no longer filters by the id");
                stage.networkFilter = "";

                sharedSurfaces.selectMachine("desk-4", sharedState.machinesGeneration, false);
                const pane = find(stage, "machine-context-header").parent;
                check(says(pane, "Offline") && ids(pane).length === 0, "the pane of a Machine shows the id of its network");
                sharedSurfaces.clearMachineSelection();

                sharedMachineActions.createPlanAnswer = @@NAMED_PLAN@@;
                find(workspaceSurface, "newMachine").activated();
                find(workspaceSurface, "createTemplate-any-network").activated();
                for (const id in shown) {
                    const choice = find(workspaceSurface, "createNetwork-" + id);
                    check(choice !== null && says(choice, shown[id]) && choice.accessibleName === shown[id] + " network",
                          "New Machine does not show the display name of a network");
                }
                // The whole page: the Back control stands in its heading, the form in its body.
                let form = find(workspaceSurface, "createBack");
                while (form !== null && form.bodyTop === undefined) form = form.parent;
                check(form !== null && find(form, "createSubmit") !== null && says(form, "Network")
                      && ids(form).length === 0,
                      "New Machine shows the id of a network as its name");
                find(workspaceSurface, "createName").text = "desk-10";
                find(workspaceSurface, "createNetwork-dirty").activated();
                find(workspaceSurface, "createSubmit").activated();
                check(sharedMachineActions.created.length === 1
                      && JSON.stringify(sharedMachineActions.created[0])
                         === JSON.stringify(["any-network", "desk-10", "permanent", "dirty", "balanced"]),
                      "a Machine on Risky does not send the id dirty");

                // No page shows the map, but its surface is still shipped.
                const map = Qt.createComponent(Qt.resolvedUrl("InteractiveMapSurface.qml")).createObject(
                    window.contentItem, {width: 900, height: 600, shellState: sharedState, theme: sharedTheme});
                check(map.visible && map.listEntries.map(row => row.title).join(",") === every
                      && map.topology.networks[3].id === "dirty"
                      && map.topology.networks[3].machines[0].networks.join(",") === "Risky",
                      "the map shows the id of a network as its name");
                for (const query of ["risky", "dirty"]) {
                    find(map, "map-search").text = query;
                    check(map.listEntries.map(row => row.title).join(",") === "Risky",
                          "the map does not find a network by its name and by its id");
                }
                map.destroy();

                sharedSurfaces.openWorkspacePage("controls", "networks", false);
                sharedState.networkFixtureComplete(JSON.stringify(@@NAMED_NETWORKS@@), 0);
                const page = find(workspaceSurface, "networks-page");
                check(says(page, "Trusted") && says(page, "Offline") && Object.values(custom).every(name => says(page, name)) && ids(page).length === 0,
                      "the Networks page shows the id of a network as its name");

                // The ladder of the graphics card, as the documentation writes it.
                sharedSurfaces.openWorkspacePage("diagnostics", "isolation", false);
                check(["Trusted rung 3", "Dev rung 2", "Risky rung 1", "Offline rung 0"].every(
                          words => says(workspaceSurface, words)) && ids(workspaceSurface).length === 0
                      && nodes(workspaceSurface, item => item.rung !== undefined && item.identity !== undefined).filter(
                          cell => nodes(cell, item => item.visible && item.truncated !== undefined
                                        && item.text === shown[cell.identity]).length === 1).length === 4,
                      "the ladder shows the id of a network as its name");

                for (const mode of ["", "clipboard"]) {
                    sharedSurfaces.openLauncher("", mode);
                    check(launcher.clipboardMode === (mode === "clipboard"), "the launcher opened in another mode");
                    for (const query of ["risky", "dirty"]) {
                        launcher.query = query;
                        check(launcher.results.filter(row => row.kind === "machine").map(row => row.machine.name).join(",") === "desk-3",
                              "the launcher does not find a network by its name and by its id");
                    }
                }
                Qt.exit(window.firstFailure < 0 ? 0 : 40 + window.firstFailure);
            };
            settleTimer.restart();
            return;
"""

NITRO_DISABLED = r"""
            sharedSurfaces.openWorkspace("controls");
            check(!sharedState.nitroViewEnabled, "Nitro starts enabled");
            check(sharedState.nitroFixtureDeadline === 15000,
                  "Nitro completion deadline differs from its documented bound");
            check(!sharedSurfaces.openSubpage("nitro"), "disabled direct Nitro navigation succeeded");
            sharedSurfaces.openWorkspacePage("controls", "nitro", false);
            check(sharedSurfaces.subpage === "session", "disabled Nitro workspace page opened");
            check(find(workspaceSurface, "section-nitro") === null
                  && find(workspaceSurface, "chip-nitro") === null,
                  "disabled Nitro tab exists");
            check(!sharedState.requestNitro(), "disabled Nitro read accepted");
            sharedState.refreshSlowMetrics();
            check(sharedState.nitroFixtureLaunches.length === 0,
                  "disabled Nitro page launched a request");
            sharedState.networkFixtureLoad(@@OFF@@);
            check(!sharedState.nitroViewEnabled && !sharedState.networksViewEnabled,
                  "all-off generated feature document enabled a page");
            sharedState.networkFixtureLoad(@@ON@@);
            check(sharedState.nitroViewEnabled && !sharedState.networksViewEnabled,
                  "generated Nitro opt-in did not enable only Nitro");
            sharedState.networkFixtureLoad('{"networks_view_enabled": true, "nitro_view_enabled": false}\n');
            check(sharedState.networksViewEnabled && !sharedState.nitroViewEnabled,
                  "Networks opt-in enabled Nitro");
            sharedState.applyFeatures('{"nitro_view_enabled":true}');
            check(sharedState.nitroViewEnabled && !sharedState.networksViewEnabled,
                  "single Nitro member was not read independently");
            for (const invalid of ["", "{", "null", "[]", "{}",
                                   '{"nitro_view_enabled":"true"}',
                                   '{"nitro_view_enabled":"false"}',
                                   '{"nitro_view_enabled":1}',
                                   '{"nitro_view_enabled":null}',
                                   '{"nitro_view_enabled":true,"nitro_view_enabled":false}',
                                   '{"nitro_view_enabled":false,"nitro_view_enabled":true}',
                                   '{"nitro_view_enabled":true,"extra":false}',
                                   '{"networks_view_enabled":true}',
                                   '{"networks_view_enabled":"true","nitro_view_enabled":true}',
                                   '{"nitro_view_enabled":true,"networks_view_enabled":false,"nitro_view_enabled":true}']) {
                sharedState.applyFeatures('{"networks_view_enabled":true,"nitro_view_enabled":true}');
                sharedState.applyFeatures(invalid);
                check(!sharedState.nitroViewEnabled, "invalid feature document enabled Nitro");
                check(!sharedSurfaces.openSubpage("nitro"), "invalid Nitro feature permitted direct navigation");
            }
            sharedState.applyFeatures('{"networks_view_enabled":true,"nitro_view_enabled":"true"}');
            check(!sharedState.networksViewEnabled,
                  "malformed Nitro member left Networks enabled");
            sharedState.networkFixtureLoad(@@ON@@);
            sharedState.networkFixtureUnreadable();
            check(!sharedState.nitroViewEnabled, "unreadable feature document kept Nitro enabled");
            sharedState.networkFixtureLoad(@@ON@@);
            sharedState.networkFixtureChanged();
            check(!sharedState.nitroViewEnabled, "changed feature document kept cached Nitro enablement");
            sharedState.networkFixtureLoadedWithoutTextChange();
            check(sharedState.nitroViewEnabled, "unchanged feature reload did not restore Nitro");
            sharedState.networkFixtureLoad(@@OFF@@);
            sharedSurfaces.openWorkspacePage("controls", "nitro", false);
            check(sharedSurfaces.subpage === "session", "restored all-off document kept Nitro reachable");
            check(sharedState.nitroFixtureLaunches.length === 0,
                  "invalid or disabled features launched a Nitro read");
"""

NITRO = r"""
            sharedState.networkFixtureLoad(@@ON@@);
            check(sharedState.nitroViewEnabled, "generated opt-in did not enable Nitro");
            sharedState.refreshSlowMetrics();
            sharedSurfaces.openWorkspace("controls");
            check(sharedState.nitroFixtureLaunches.length === 0,
                  "Nitro polled while its page was hidden");
            check(sharedSurfaces.openSubpage("nitro"), "enabled Nitro navigation refused");
            check(JSON.stringify(sharedState.nitroFixtureLaunches[0])
                  === JSON.stringify(["/usr/local/bin/privatestack-hyperlab", "nitro-status"]),
                  "Nitro transport command differs");
            check(sharedState.nitroFixtureLaunches.length === 1,
                  "opening Nitro did not request once");
            check(sharedState.nitroFixtureDeadlineArmed,
                  "Nitro request did not arm its completion deadline");
            check(sharedState.nitroStatus === "loading"
                  && visibleText(workspaceSurface, "Reading Nitro hardware"),
                  "Nitro first read is not presented as loading");
            check(!sharedState.requestNitro() && sharedState.nitroFixtureLaunches.length === 1,
                  "overlapping Nitro read accepted");
            sharedState.nitroFixtureComplete(JSON.stringify(status), 0);
            check(!sharedState.nitroFixtureDeadlineArmed,
                  "settled Nitro read kept its deadline armed");
            check(sharedState.nitroStatus === "current", "valid Nitro status rejected");
            const snapshot = sharedState.nitroSnapshot;
            check(snapshot.model === "Nitro AN515-55" && snapshot.fan.cpu === 40
                  && snapshot.fan.gpu === 55 && snapshot.battery === true
                  && JSON.stringify(snapshot.keyboard.zones)
                     === JSON.stringify(["#ff0000", "#00ff00", "#0000ff", "#ffffff"])
                  && snapshot.keyboard.brightness === 60,
                  "Nitro snapshot differs from the validated status");
            check(!Object.prototype.hasOwnProperty.call(snapshot, "persistence")
                  && !Object.prototype.hasOwnProperty.call(snapshot, "effect"),
                  "Nitro persistence or effect data published for presentation");
            settleTimer.callback = function() {
                const sidebarTab = find(workspaceSurface, "section-nitro");
                const tab = sidebarTab && sidebarTab.visible ? sidebarTab
                    : find(workspaceSurface, "chip-nitro");
                check(tab !== null && tab.visible, "enabled Nitro tab invisible");
                for (const name of ["session", "audio", "appearance"]) {
                    const existing = find(workspaceSurface, "section-" + name)
                        || find(workspaceSurface, "chip-" + name);
                    check(existing !== null, "existing Control Center section lost beside Nitro");
                }
                check(visibleText(workspaceSurface, "Product: Nitro AN515-55"),
                      "Nitro product not visible");
                check(readbackLabels.every(label => visibleText(workspaceSurface, label)),
                      "Nitro readback labels changed");
                check(visibleText(workspaceSurface,
                      "Fan percentages are driver settings, not measured RPM, temperature or performance."),
                      "Nitro fan settings are not labelled as driver settings");
                check(!visibleText(workspaceSurface, "Apply")
                      && nitroControls(find(workspaceSurface, "nitro-page")) === 0,
                      "Nitro page offers an editable control or Apply action");
                const page = find(workspaceSurface, "nitro-page");
                check(page && page.width > 0 && page.width <= workspaceSurface.width,
                      "Nitro page escapes small viewport");
                tab.forceActiveFocus();
                check(tab.activeFocus && tab.activeFocusOnTab, "Nitro tab cannot take keyboard focus");
                const next = tab.nextItemInFocusChain(true);
                check(next && next !== tab, "Nitro keyboard navigation is trapped");
                const last = find(workspaceSurface, "nitro-keyboard");
                check(last && last.activeFocusOnTab, "Nitro readback cards cannot be reached with Tab");
                last.forceActiveFocus();
                check(last.activeFocus, "Nitro readback card did not take keyboard focus");
                const point = last.mapToItem(window.contentItem, 0, 0);
                check(point.x >= 0 && point.x + last.width <= window.width
                      && point.y >= 0 && point.y + last.height <= window.height,
                      "focused Nitro card remains outside small viewport");
                sharedSurfaces.openSubpage("session");
                tab.activate();
                check(sharedSurfaces.subpage === "nitro", "Nitro keyboard control failed to navigate");
                const signalsBefore = sharedState.nitroFixtureSignals.length;
                sharedState.refreshSlowMetrics();
                check(sharedState.nitroInFlight, "slow cadence did not refresh visible Nitro");
                sharedState.networkFixtureLoad(@@OFF@@);
                check(sharedSurfaces.subpage === "session", "disabling Nitro failed to withdraw page");
                check(!sharedState.nitroPending && sharedState.nitroFixtureSignals.length === signalsBefore + 1,
                      "disabling an open Nitro page kept its pending observation");
                check(!anyReadback() && !visibleText(workspaceSurface, "Product: Nitro AN515-55"),
                      "disabled Nitro content stays visible");
                Qt.exit(window.firstFailure < 0 ? 0 : 40 + window.firstFailure);
            };
            settleTimer.restart();
            return;
"""

NITRO_FAILURES = r"""
            sharedState.networkFixtureLoad(@@ON@@);
            sharedSurfaces.openWorkspacePage("controls", "nitro", false);
            check(nitroAnswer(nitroVariant(copy => {
                      copy.status.capabilities.battery_limiter = false;
                      copy.status.runtime.battery_limiter = false;
                  }), 0), "status without the battery capability rejected");
            check(sharedState.nitroSnapshot.battery === null
                  && !visibleText(workspaceSurface, "Battery charge limiter readback: off")
                  && !visibleText(workspaceSurface, "Battery charge limiter readback: on"),
                  "false battery capability shown as an observation");
            check(visibleText(workspaceSurface, "CPU fan setting: 40%")
                  && visibleText(workspaceSurface, "Zone 1: #ff0000"),
                  "battery absence hid other supported readbacks");
            check(nitroAnswer(nitroVariant(copy => {
                      copy.status.runtime.battery_limiter = false;
                  }), 0) && visibleText(workspaceSurface, "Battery charge limiter readback: off"),
                  "observed disabled battery limiter not shown");
            check(nitroAnswer(JSON.stringify(status), 0)
                  && visibleText(workspaceSurface, "Zone 1: #ff0000"),
                  "Nitro RGB readback missing");
            check(nitroAnswer(nitroVariant(copy => {
                      copy.status.capabilities.per_zone = false;
                  }), 0), "status without the per-zone capability rejected");
            check(sharedState.nitroSnapshot.keyboard === null
                  && !visibleText(workspaceSurface, "Zone 1: #ff0000")
                  && !visibleText(workspaceSurface, "Keyboard brightness: 60%"),
                  "RGB readback stayed visible after capability loss");
            check(nitroAnswer(nitroVariant(copy => {
                      copy.status.capabilities.fan = false;
                      copy.status.runtime.fan = "bad";
                  }), 0) && !visibleText(workspaceSurface, "CPU fan setting: 40%"),
                  "false fan capability consumed or showed a fan readback");
            check(nitroAnswer(nitroVariant(copy => {
                      copy.status.capabilities = {battery_limiter: false, effect: false,
                                                  fan: false, per_zone: false};
                  }), 0), "valid Nitro status without capabilities rejected");
            check(sharedState.nitroStatus === "unsupported",
                  "Nitro status without capabilities is not explicitly unsupported");
            check(visibleText(workspaceSurface, "No supported Nitro readbacks")
                  && visibleText(workspaceSurface, "Product: Nitro AN515-55"),
                  "unsupported Nitro label or validated product missing");
            check(!anyReadback(), "unsupported Nitro showed readbacks");
            const bad = [
                "", "{", "null", "[]", '{"ok":true}',
                '{"alt":"error","class":"error","text":"?","tooltip":"Nitro status is unavailable"}',
                JSON.stringify(status) + " ".repeat(16385),
                nitroVariant(copy => { copy.ok = "true"; }),
                nitroVariant(copy => { copy.ok = false; }),
                nitroVariant(copy => { copy.status = null; }),
                nitroVariant(copy => { copy.status = []; }),
                nitroVariant(copy => { copy.status.capabilities.fan = "true"; }),
                nitroVariant(copy => { copy.status.capabilities.battery_limiter = "false"; }),
                nitroVariant(copy => { copy.status.capabilities.per_zone = 1; }),
                nitroVariant(copy => { delete copy.status.capabilities.per_zone; }),
                nitroVariant(copy => { copy.status.capabilities = null; }),
                nitroVariant(copy => { copy.status.capabilities = [true, true, true]; }),
                nitroVariant(copy => { delete copy.status.runtime; }),
                nitroVariant(copy => { copy.status.runtime = "40,55"; }),
                nitroVariant(copy => { copy.status.runtime.fan = "101,40"; }),
                nitroVariant(copy => { copy.status.runtime.fan = "40"; }),
                nitroVariant(copy => { copy.status.runtime.fan = "-1,40"; }),
                nitroVariant(copy => { copy.status.runtime.fan = "40,55,1"; }),
                nitroVariant(copy => { copy.status.runtime.fan = "040,55"; }),
                nitroVariant(copy => { copy.status.runtime.fan = "40, 55"; }),
                nitroVariant(copy => { copy.status.runtime.fan = 40; }),
                nitroVariant(copy => { copy.status.runtime.fan = null; }),
                nitroVariant(copy => { copy.status.runtime.battery_limiter = "1"; }),
                nitroVariant(copy => { copy.status.runtime.battery_limiter = 1; }),
                nitroVariant(copy => { copy.status.runtime.battery_limiter = null; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = "ff0000,00ff00,0000ff,ffffff"; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = "gg0000,00ff00,0000ff,ffffff,60"; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = "ff0000,00ff00,0000ff,ffffff,101"; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = "#ff0000,00ff00,0000ff,ffffff,60"; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = "ff0000,00ff00,0000ff,ffffff,ffffff,60"; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = null; }),
                nitroVariant(copy => { copy.status.runtime.per_zone = 7; }),
                nitroVariant(copy => { copy.status.model = ""; }),
                nitroVariant(copy => { copy.status.model = 3; }),
                nitroVariant(copy => { copy.status.model = "N".repeat(65); }),
                nitroVariant(copy => { copy.status.model = "Nitro\nAN515-55"; }),
                nitroVariant(copy => { copy.status.model = "<b>Nitro</b>"; }),
                nitroVariant(copy => { delete copy.status.model; }),
            ];
            for (const raw of bad) {
                check(!nitroAnswer(raw, 0), "malformed Nitro status accepted");
                check(sharedState.nitroStatus === "unavailable" && sharedState.nitroSnapshot === null,
                      "bad Nitro status published a valid prefix");
                check(visibleText(workspaceSurface, "Nitro hardware unavailable")
                      && !visibleText(workspaceSurface, "Product: Nitro AN515-55") && !anyReadback(),
                      "unavailable Nitro kept old readbacks or lost its label");
                check(nitroAnswer(JSON.stringify(status), 0), "Nitro did not recover after malformed status");
            }
            check(!nitroAnswer(JSON.stringify(status), 1) && sharedState.nitroStatus === "unavailable",
                  "failed Nitro process published readbacks");
            check(nitroAnswer(JSON.stringify(status), 0), "Nitro process failure did not recover");
            sharedState.observationNow = sharedState.nitroObservedAt + 90000;
            check(sharedState.nitroStatus === "current", "Nitro expired before shared freshness boundary");
            sharedState.observationNow = sharedState.nitroObservedAt + 90001;
            check(sharedState.nitroStatus === "stale" && sharedState.nitroSnapshot === null,
                  "stale Nitro observation appears current");
            check(visibleText(workspaceSurface, "Nitro observation is stale") && !anyReadback(),
                  "stale Nitro label missing or old readbacks visible");
            sharedState.observationNow = Date.now();
            check(nitroAnswer(JSON.stringify(status), 0) && sharedState.nitroStatus === "current",
                  "fresh Nitro answer did not recover from stale");
            sharedState.requestNitro();
            check(sharedState.nitroFixtureDeadlineArmed, "Nitro refresh did not arm its deadline");
            sharedState.nitroFixtureTimeout();
            check(sharedState.nitroStatus === "unavailable" && !anyReadback(),
                  "Nitro timeout did not become unavailable");
            check(sharedState.nitroFixtureSignals.indexOf(9) >= 0,
                  "Nitro timeout did not stop its owned process");
            sharedState.nitroFixtureComplete(JSON.stringify(status), 0);
            check(sharedState.nitroStatus === "unavailable",
                  "late answer after Nitro timeout was published");
            check(nitroAnswer(JSON.stringify(status), 0), "Nitro timeout did not recover");
            sharedState.refreshSlowMetrics();
            check(sharedState.nitroInFlight, "slow cadence failed to request visible Nitro");
            sharedState.nitroFixtureFailedStart();
            sharedState.nitroFixtureTimeout();
            check(sharedState.nitroStatus === "unavailable" && !sharedState.nitroInFlight,
                  "Nitro failed start did not settle within its deadline");
            check(nitroAnswer(JSON.stringify(status), 0), "Nitro failed start did not recover");
"""

NITRO_LATE = r"""
            sharedState.networkFixtureLoad(@@ON@@);
            sharedSurfaces.openWorkspacePage("controls", "nitro", false);
            const old = sharedState.nitroFlightGeneration;
            sharedSurfaces.closeWorkspace();
            check(!sharedState.nitroPending, "hiding Nitro kept a pending observation");
            check(sharedState.nitroFixtureSignals.indexOf(9) >= 0,
                  "Nitro hide did not stop its bridge process");
            sharedSurfaces.openWorkspacePage("controls", "nitro", false);
            check(sharedState.nitroFixtureLaunches.length === 1,
                  "reopening Nitro overlapped a retiring process");
            sharedState.nitroFixtureComplete(JSON.stringify(status), 0);
            check(sharedState.nitroSnapshot === null && sharedState.nitroStatus === "loading",
                  "hidden Nitro answer published on reopen");
            const next = sharedState.nitroFlightGeneration;
            check(next !== old && sharedState.nitroFixtureLaunches.length === 2,
                  "reopened Nitro did not launch a new generation");
            check(!sharedState.finishNitro(old, JSON.stringify(status), 0),
                  "old Nitro generation replaced outstanding new request");
            check(sharedState.nitroPending && sharedState.nitroSnapshot === null,
                  "old Nitro answer consumed the new request");
            const signalsBeforeReload = sharedState.nitroFixtureSignals.length;
            sharedState.networkFixtureChanged();
            check(sharedState.nitroFixtureSignals.length === signalsBeforeReload + 1
                  && sharedState.nitroFixtureSignals[signalsBeforeReload] === 9,
                  "Nitro feature file reload did not stop its bridge process");
            check(sharedSurfaces.subpage === "session" && !sharedState.nitroPending,
                  "Nitro feature file reload kept the page or its observation");
            sharedState.networkFixtureLoadedWithoutTextChange();
            check(sharedState.nitroViewEnabled && sharedSurfaces.subpage === "session",
                  "Nitro feature reload re-entered the page by itself");
            sharedSurfaces.openSubpage("nitro");
            sharedState.nitroFixtureComplete(JSON.stringify(status), 0);
            check(sharedState.nitroSnapshot === null,
                  "Nitro reply from before the feature reload was published");
            const reloaded = sharedState.nitroFlightGeneration;
            check(reloaded !== next && sharedState.nitroFixtureLaunches.length === 3,
                  "Nitro feature reload reused request generation");
            const signalsBeforeDisable = sharedState.nitroFixtureSignals.length;
            sharedState.applyFeatures(@@OFF@@);
            check(sharedState.nitroFixtureSignals.length === signalsBeforeDisable + 1
                  && sharedState.nitroFixtureSignals[signalsBeforeDisable] === 9,
                  "Nitro disable did not stop its bridge process");
            check(sharedSurfaces.subpage === "session", "disabled Nitro subpage retained");
            sharedState.applyFeatures(@@ON@@);
            sharedSurfaces.openSubpage("nitro");
            sharedState.nitroFixtureComplete(JSON.stringify(status), 0);
            check(sharedState.nitroSnapshot === null,
                  "disabled and re-enabled Nitro accepted late answer");
            const current = sharedState.nitroFlightGeneration;
            check(current !== reloaded, "Nitro disable/re-enable reused request generation");
            check(sharedState.finishNitro(current, JSON.stringify(status), 0)
                  && sharedState.nitroStatus === "current", "current Nitro reply did not recover");
            sharedSurfaces.openSubpage("audio");
            const launches = sharedState.nitroFixtureLaunches.length;
            sharedState.refreshSlowMetrics();
            check(!sharedState.requestNitro() && sharedState.nitroFixtureLaunches.length === launches,
                  "hidden Nitro page polled");
"""

NITRO_LOADING = r"""
            sharedState.observationNow = sharedState.startedAt + 91000;
            sharedState.networkFixtureLoad(@@ON@@);
            sharedSurfaces.openWorkspacePage("controls", "nitro", false);
            check(sharedState.nitroStatus === "loading"
                  && visibleText(workspaceSurface, "Reading Nitro hardware")
                  && !visibleText(workspaceSurface, "Nitro hardware unavailable"),
                  "Nitro first read after shell uptime became unavailable");
            sharedState.observationNow = Date.now();
            sharedState.nitroFixtureComplete(JSON.stringify(status), 0);
            check(sharedState.nitroStatus === "current",
                  "Nitro first answer after shell uptime did not become current");
"""


def nitro_scenario(body: str) -> str:
    return (
        (NITRO_HELPERS + body)
        .replace("@@NITRO_STATUS@@", json.dumps(NITRO_STATUS))
        .replace("@@ON@@", NITRO_FEATURES_ON)
        .replace("@@OFF@@", NITRO_FEATURES_OFF)
    )


IDLE = """
            check(!sharedSurfaces.workspaceOpen,
                  "startup opened a product workspace");
            check(!workspaceSurface.visible,
                  "the workspace is visible on a quiet desktop");
            check(sharedState.machinesAvailable,
                  "the fixture inventory was rejected");
            check(rail.visible, "the rail is not visible at idle");
"""

DESTINATIONS = """
            for (const destination of ["machines", "controls", "workbench", "devices",
                                       "diagnostics"]) {
                check(sharedSurfaces.openWorkspace(destination),
                      "destination refused: " + destination);
                check(sharedSurfaces.workspaceOpen,
                      "destination did not open: " + destination);
                check(sharedSurfaces.workspaceView === destination,
                      "destination did not stick: " + destination);
                check(workspaceSurface.visible,
                      "workspace hidden on: " + destination);
            }

            for (const page of ["overview", "isolation", "inventory",
                                "session"]) {
                check(sharedSurfaces.openSubpage(page),
                      "diagnostics subpage refused: " + page);
            }

            check(!sharedSurfaces.openSubpage("machines"),
                  "a foreign subpage was accepted");
            check(!sharedSurfaces.openWorkspace("nonsense"),
                  "an unknown destination was accepted");

            sharedSurfaces.closeWorkspace();
            check(!sharedSurfaces.workspaceOpen, "the workspace did not close");
"""

# The mark is the way in from the empty desktop. The clicks and keys are real
# events on the rail; the page's old name is refused like any other word.
IDENTITY_MARK = """
            const input = Qt.createQmlObject("import QtTest; TestCase { when: false }", window.contentItem);
            const mark = find(rail, "rail-identity");
            check(mark !== null && mark.visible, "the rail lost its mark");
            if (window.firstFailure >= 0) { Qt.exit(@@BASE@@ + window.firstFailure); return; }
            function place() {
                return JSON.stringify([sharedSurfaces.workspaceOpen, sharedSurfaces.workspaceView,
                    sharedSurfaces.subpage, sharedSurfaces.selectedMachineId, sharedSurfaces.launcherOpen,
                    sharedSurfaces.systemPanelOpen, workspaceSurface.visible, workspaceSurface.title]);
            }
            function machinesShown() {
                return sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === "machines"
                    && sharedSurfaces.subpage === "inventory" && workspaceSurface.visible
                    && !sharedSurfaces.createFormOpen
                    && find(workspaceSurface, "machine-inventory-summary").visible;
            }
            check(mark.Accessible.description === "Open Machines", "the mark does not say that it opens Machines");
            check(sharedSurfaces.workspaceView === "machines" && sharedSurfaces.destinations[0] === "machines"
                  && workspaceSurface.destinations[0].id === "machines",
                  "Machines is not the first page and the default one");
            check(JSON.stringify(workspaceSurface.destinations.map(entry => entry.id))
                  === JSON.stringify(sharedSurfaces.destinations), "the tabs differ from the destinations");
            check(!sharedSurfaces.workspaceOpen && !workspaceSurface.visible, "the desktop is not empty at the start");

            // The old page, from the empty desktop and over an open page.
            let before = place();
            check(!sharedSurfaces.openWorkspace("sfere") && !sharedSurfaces.switchWorkspace("sfere")
                  && place() === before, "the removed page opened from the empty desktop");
            sharedSurfaces.openWorkspacePage("diagnostics", "isolation", false);
            before = place();
            check(!sharedSurfaces.openWorkspace("sfere") && place() === before,
                  "asking for the removed page changed the open one");
            sharedSurfaces.closeWorkspace();

            input.mouseClick(mark, mark.width / 2, mark.height / 2);
            check(machinesShown(), "a click on the mark over the empty desktop did not open Machines");
            sharedSurfaces.openWorkspace("diagnostics");
            input.mouseClick(mark, mark.width / 2, mark.height / 2);
            check(machinesShown(), "a click on the mark over another page did not open Machines");
            for (const key of [Qt.Key_Return, Qt.Key_Space]) {
                sharedSurfaces.closeWorkspace();
                mark.forceActiveFocus();
                input.keyClick(key);
                check(machinesShown(), "a key on the mark did not open Machines");
            }
            sharedSurfaces.closeWorkspace();
            mark.Accessible.pressAction();
            check(machinesShown(), "the accessible press of the mark did not open Machines");
            sharedSurfaces.closeWorkspace();

            // A New Machine form left open is not what the mark opens: not from
            // the empty desktop, not from another page, not over the form.
            function leaveForm(place) {
                sharedSurfaces.openCreateForm();
                check(sharedSurfaces.createFormOpen && !find(workspaceSurface, "machine-inventory-summary").visible,
                      "the New Machine form did not open");
                if (place === "desktop") sharedSurfaces.closeWorkspace();
                else if (place !== "form") sharedSurfaces.openWorkspace(place);
            }
            for (const place of ["desktop", "diagnostics", "form"]) {
                leaveForm(place);
                input.mouseClick(mark, mark.width / 2, mark.height / 2);
                check(machinesShown(), "the mark showed the New Machine form again");
            }
            // A creation in flight keeps its form, and the mark still opens Machines.
            for (const place of ["desktop", "diagnostics"]) {
                leaveForm(place);
                sharedMachineActions.creating = true;
                input.mouseClick(mark, mark.width / 2, mark.height / 2);
                check(sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === "machines"
                      && workspaceSurface.visible && sharedSurfaces.createFormOpen
                      && !find(workspaceSurface, "machine-inventory-summary").visible,
                      "the mark hid a creation in flight");
                sharedMachineActions.creating = false;
                input.mouseClick(mark, mark.width / 2, mark.height / 2);
                check(machinesShown(), "the form stayed after the creation ended");
            }
            // A selected Machine stays selected: beside the list in a wide
            // window, in its place in a narrow one until the back arrow.
            const stage = find(workspaceSurface, "machine-stage");
            check(sharedSurfaces.selectMachine("fixture-001", sharedState.machinesGeneration),
                  "the fixture Machine was not selected");
            sharedSurfaces.closeWorkspace();
            input.mouseClick(mark, mark.width / 2, mark.height / 2);
            check(sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === "machines"
                  && sharedSurfaces.selectedMachineId === "fixture-001"
                  && stage.wide === (window.width > 1000)
                  && find(workspaceSurface, "machine-inventory-summary").visible === stage.wide,
                  "the mark lost the selected Machine, or shows other parts of the page with it");
            sharedSurfaces.clearMachineSelection();
            check(machinesShown(), "the list did not return after the selection");
            sharedSurfaces.closeWorkspace();
"""

SELECTION = """
            sharedSurfaces.openWorkspace("machines");
            check(sharedSurfaces.selectMachine("fixture-001", 1),
                  "selection refused");
            check(sharedSurfaces.selectedMachineId === "fixture-001",
                  "selection is not an identifier");
            check(sharedState.machineById("fixture-001") !== null,
                  "identifier did not resolve against the snapshot");
            check(sharedState.machineById("gone") === null,
                  "a removed identifier resolved to something");
            check(sharedState.machineCapabilities.machine === "fixture-001",
                  "capabilities were not requested for the selection");
            check(sharedState.capabilityFor("fixture-001", "shutdown").available
                  === (sharedMachineActions.capabilityState === "ok"),
                  "the validated bridge answer did not reach presentation");

            // Selecting never operates.
            check(sharedMachineActions.operations.length === 0,
                  "selection performed an operation");
"""

# The Connect header names the cause the bridge reported: its stderr detail,
# or its structured refusal when stderr is empty. Never a generic message.
CAPABILITY_CAUSE = SELECTION + """
            const header = window.find(workspaceSurface, "machine-connect-header");
            check(header !== null && header.visible,
                  "the Connect header is not shown for the selection");
            check(header !== null
                  && header.description.indexOf("fixture bridge unavailable") >= 0,
                  "the Connect header hid the bridge's reported cause");
            sharedState.beginCapabilityRequest(90, "fixture-001", 1);
            sharedState.applyCapabilityAnswer(90, "fixture-001", JSON.stringify({
                phase: "refused", reason: "fixture inventory refused"
            }), 2, "");
            check(sharedState.capabilityFor("fixture-001", "shutdown").reason
                  === "fixture inventory refused",
                  "a structured refusal lost its reason before presentation");
            check(header !== null
                  && header.description.indexOf("fixture inventory refused") >= 0
                  && header.description.indexOf("did not answer") < 0,
                  "the Connect header replaced a known refusal with a generic message");
"""

# A refresh the apply could not perform leaves a record behind. The record a
# shell finds when it starts is its baseline: that shell already loaded the
# installed desktop. A record written later means the installed desktop is
# newer than the running shell, and the shell says so in words.
SHELL_OUTDATED_NOTICE = ("The shell is older than the installed desktop: close the "
                         "Machine connections opened from the shell, then reapply")

SHELL_OUTDATED = SELECTION + """
            const notice = @@NOTICE@@;
            check(sharedState.shellOutdatedNotice === notice,
                  "the outdated-shell notice changed its words");
            for (const [baseline, current, newer] of [
                    ["", "", false], ["one", "one", false], ["one", "", false],
                    ["", "one", true], ["one", "two", true], [null, null, false],
                    ["", null, true], ["one", null, true], [null, "one", true]]) {
                check(sharedState.shellRecordNewer(baseline, current) === newer,
                      "record " + JSON.stringify([baseline, current])
                      + " judged " + !newer);
            }

            const header = window.find(workspaceSurface, "machine-connect-header");
            check(header !== null && header.visible,
                  "the Connect header is not shown for the selection");
            check(!sharedState.shellOutdated, "a shell with no reading is older");
            sharedState.applyShellRecord('{"generation":"one"}');
            sharedState.applyShellRecord('{"generation":"one"}');
            sharedState.applyShellRecord("");
            check(!sharedState.shellOutdated,
                  "the record present at start marked the shell older");
            sharedState.beginCapabilityRequest(95, "fixture-001", 1);
            sharedState.applyCapabilityAnswer(95, "fixture-001", "not json", 0, "");
            check(header !== null
                  && header.description.indexOf("invalid capability data") >= 0
                  && header.description.indexOf(notice) < 0,
                  "a current shell blamed its age: " + (header && header.description));

            sharedState.applyShellRecord('{"generation":"two"}');
            check(sharedState.shellOutdated, "a later record did not mark the shell older");
            check(header !== null && header.description.indexOf(notice) >= 0
                  && header.description.indexOf("invalid capability data") < 0,
                  "the Machine pane did not say the shell is older: "
                  + (header && header.description));
            sharedState.beginCapabilityRequest(96, "fixture-001", 1);
            sharedState.applyCapabilityAnswer(96, "fixture-001", "not json", 0, "");
            check(sharedState.capabilityFor("fixture-001", "shutdown").reason === notice,
                  "an older shell called a newer answer invalid data");
            sharedState.beginCapabilityRequest(97, "fixture-001", 1);
            sharedState.applyCapabilityAnswer(97, "fixture-001", JSON.stringify({
                phase: "refused", reason: "fixture inventory refused"
            }), 2, "");
            check(sharedState.capabilityFor("fixture-001", "shutdown").reason
                  === "fixture inventory refused",
                  "the notice replaced a cause the bridge reported");
            sharedState.applyShellRecord("");
            check(sharedState.shellOutdated, "the older shell forgot that it is older");

            sharedSurfaces.openWorkspacePage("diagnostics", "overview");
            const frame = window.find(workspaceSurface, "diagnostics-frame");
            check(frame !== null && frame.subtitle === notice,
                  "Diagnostics did not say the shell is older: " + (frame && frame.subtitle));
            const row = window.find(workspaceSurface, "diagnostics-shell-outdated");
            check(row !== null && row.visible && row.hint === notice,
                  "the Diagnostics overview has no outdated-shell row");
""".replace("@@NOTICE@@", json.dumps(SHELL_OUTDATED_NOTICE))

# A current shell shows neither notice.
SHELL_CURRENT = SELECTION + """
            sharedState.applyShellRecord("");
            sharedSurfaces.openWorkspacePage("diagnostics", "overview");
            const row = window.find(workspaceSurface, "diagnostics-shell-outdated");
            check(row !== null && !row.visible,
                  "a current shell shows the outdated-shell row");
            const frame = window.find(workspaceSurface, "diagnostics-frame");
            check(frame !== null && frame.subtitle.indexOf("older") < 0,
                  "a current shell says it is older");
"""

CONFIRMATION = """
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", 1);

            check(sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "t", consequence: "c", confirmLabel: "Force stop",
                requiresName: true, generation: 1
            }), "confirmation refused");
            check(sharedSurfaces.confirmation !== null,
                  "confirmation was not armed");
            check(sharedMachineActions.operations.length === 0,
                  "arming executed the operation");

            // Arm A, select B: the dialog must not survive to be redirected.
            sharedSurfaces.selectMachine("fixture-002", 1);
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived a changed selection");

            // Arm, then leave the destination.
            sharedSurfaces.selectMachine("fixture-001", 1);
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "t", consequence: "c", confirmLabel: "Force stop",
                requiresName: true, generation: 1
            });
            sharedSurfaces.openWorkspace("diagnostics");
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived leaving its destination");

            // Arm, then a new inventory generation.
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", 7);
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "t", consequence: "c", confirmLabel: "Force stop",
                requiresName: true, generation: 7
            });
            sharedSurfaces.invalidateConfirmation(8);
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived a changed inventory generation");

            // Submit spends the record exactly once.
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "t", consequence: "c", confirmLabel: "Force stop",
                requiresName: true, generation: 7
            });
            const captured = sharedSurfaces.submitConfirmation();
            check(captured !== null, "submit returned nothing");
            check(captured.targetId === "fixture-001",
                  "submit returned a different target");
            check(sharedSurfaces.submitConfirmation() === null,
                  "a spent confirmation submitted twice");

            function arm(kind, action, target, generation) {
                return sharedSurfaces.requestConfirmation({
                    kind: kind, actionId: action,
                    targetId: target, targetName: target,
                    title: "t", consequence: "c", confirmLabel: "Go",
                    requiresName: kind === "machine", generation: generation
                });
            }

            // Summoning the launcher or panel over a dialog abandons it --
            // session confirmations included, which carry no generation.
            sharedSurfaces.openWorkspacePage("controls", "session");
            check(arm("session", "session-poweroff", "host", -1),
                  "a session confirmation could not be armed");
            sharedSurfaces.openLauncher("");
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived opening the launcher");
            sharedSurfaces.closeLauncher();

            arm("session", "session-reboot", "host", -1);
            sharedSurfaces.openSystemPanel("");
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived opening the system panel");
            sharedSurfaces.closeSystemPanel();

            // Locking the session withdraws anything armed.
            arm("session", "session-logout", "host", -1);
            sharedSurfaces.sessionLocking();
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived the session locking");

            // Closing the workspace withdraws it; nothing can be armed with
            // no workspace to present it in.
            arm("session", "session-logout", "host", -1);
            sharedSurfaces.closeWorkspace();
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived leaving the workspace");
            check(!arm("session", "session-logout", "host", -1),
                  "a confirmation was armed with no workspace open");

            // An identical inventory poll is not a change: the dialog stays.
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", sharedState.machinesGeneration);
            arm("machine", "force-stop", "fixture-001", sharedState.machinesGeneration);
            const unchanged = JSON.stringify({ machines_available: true,
                machines: sharedState.machines });
            sharedState.applyMachinePayload(unchanged);
            check(sharedSurfaces.confirmation !== null,
                  "an unchanged inventory poll threw the dialog away");

            // The target's state changes: it is withdrawn.
            const moved = sharedState.machines.map(row => Object.assign({}, row));
            moved[1].state = moved[1].state === "running" ? "paused" : "running";
            sharedState.applyMachinePayload(JSON.stringify(
                { machines_available: true, machines: moved }));
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived its target changing state");

            // The target disappears: withdrawn.
            sharedSurfaces.selectMachine("fixture-001", sharedState.machinesGeneration);
            arm("machine", "force-stop", "fixture-001", sharedState.machinesGeneration);
            sharedState.applyMachinePayload(JSON.stringify({
                machines_available: true,
                machines: moved.filter(row => row.name !== "fixture-001")
            }));
            check(sharedSurfaces.confirmation === null,
                  "a confirmation survived its target disappearing");
"""

LAUNCHER = """
            // SUPER+SPACE / IPC: no origin. It must appear on the focused
            // output -- a named output, not an empty-string match.
            sharedSurfaces.openLauncher("");
            check(sharedSurfaces.launcherOpen, "the launcher did not open");
            check(launcher.visible, "the launcher is not visible on its output");
            check(!launcherExternal.visible,
                  "the launcher appeared on more than one output");

            // Focus moves to the external output: the next request follows.
            sharedSurfaces.closeLauncher();
            sharedState.applyWorkspacePayload(JSON.stringify(
                { active: 3, output: "HDMI-A-1", occupied: [3], urgent: [] }));
            sharedSurfaces.openLauncher("");
            check(launcherExternal.visible && !launcher.visible,
                  "an IPC launcher did not follow the focused output");

            // That output is unplugged: the launcher is dismissed, not orphaned.
            sharedSurfaces.liveOutputs = ["eDP-1"];
            check(!sharedSurfaces.launcherOpen,
                  "a launcher survived the removal of its output");

            // Unknown focused output: deterministic first live output.
            sharedState.applyWorkspacePayload(JSON.stringify(
                { active: 2, output: "", occupied: [2], urgent: [] }));
            sharedSurfaces.openLauncher("");
            check(launcher.visible, "an unknown focus did not fall back to a live output");
            sharedSurfaces.liveOutputs = ["eDP-1", "HDMI-A-1"];
            sharedSurfaces.closeLauncher();

            // The pointer names its own output.
            sharedSurfaces.openLauncher("HDMI-A-1");
            check(launcherExternal.visible && !launcher.visible,
                  "a pointer-summoned launcher ignored its output");
            sharedSurfaces.closeLauncher();

            sharedSurfaces.openLauncher("");
            check(launcher.results.length > 0, "the launcher has no results");

            // An empty query favours navigation, not the whole inventory.
            let machineRows = 0;
            for (const row of launcher.results)
                if (row.kind === "machine") machineRows += 1;
            check(machineRows === 0,
                  "an empty query listed machines before destinations");

            // A destination never travels through the action bridge.
            const before = sharedActions.invoked.length;
            launcher.query = "diagnostics";
            launcher.activate(0);
            check(sharedActions.invoked.length === before,
                  "a destination reached the action bridge");
            check(sharedSurfaces.workspaceView === "diagnostics",
                  "the destination did not open");

            // An alias resolves to the destination it means.
            sharedSurfaces.openLauncher("");
            launcher.query = "workstation controls";
            check(launcher.results.length >= 2,
                  "an alias produced no destination");
            launcher.activate(0);
            check(sharedSurfaces.workspaceView === "controls",
                  "the alias did not resolve to the Control Center");

            // The page that left has no result under its old name, however it is
            // written. A Machine of that name is still found.
            const inventory = sharedState.machines;
            const kinds = () => JSON.stringify(launcher.results
                .filter(row => row.kind !== "section").map(row => row.kind));
            sharedSurfaces.openLauncher("");
            for (const old of ["sfere", "Sfere", " SFERE "]) {
                launcher.query = old;
                check(kinds() === "[]", "the launcher still answers to the removed page: " + old);
            }
            sharedState.machines = inventory.concat([
                Object.assign({}, inventory[0], { id: "sfere-lab", name: "sfere-lab" })]);
            check(kinds() === '["machine"]', "a Machine named like the removed page is not found alone");
            sharedState.machines = inventory;

            // A machine result selects an identifier.
            sharedSurfaces.openLauncher("");
            launcher.query = "fixture-002";
            let position = -1;
            for (let index = 0; index < launcher.selectable.length; index++) {
                if (launcher.results[launcher.selectable[index]].kind
                    === "machine") {
                    position = index;
                    break;
                }
            }
            check(position >= 0, "a machine query produced no machine result");
            launcher.activate(position);
            check(sharedSurfaces.selectedMachineId === "fixture-002",
                  "the machine result did not select its identifier");

            // A reviewed command reaches the bridge, and only by identifier.
            sharedSurfaces.openLauncher("");
            launcher.query = "cycle wallpaper mode";
            for (let index = 0; index < launcher.selectable.length; index++) {
                if (launcher.results[launcher.selectable[index]].kind
                    === "command") {
                    launcher.activate(index);
                    break;
                }
            }
            check(sharedActions.invoked.indexOf("wallpaper-mode-toggle") >= 0,
                  "a reviewed command did not reach the bridge");
            // One theme is installed: the launcher offers nothing to cycle.
            sharedSurfaces.openLauncher("");
            launcher.query = "cycle theme";
            for (let index = 0; index < launcher.selectable.length; index++)
                check(launcher.results[launcher.selectable[index]].action !== "theme-cycle",
                      "the launcher still offers a theme cycle");
"""

TRANSIENTS = """
            // A keyboard/IPC request carries no output: it lands on the
            // observed focused output, and only there.
            sharedSurfaces.openSystemPanel("");
            check(systemPanel.visible, "the system panel did not open");
            check(!systemPanelExternal.visible,
                  "the system panel opened on a second output too");
            check(!sharedSurfaces.launcherOpen,
                  "the panel left the launcher open");

            // Plain OSD: the host's current value, on the focused output.
            sharedSurfaces.showOsd("audio", "");
            check(osd.shown, "the OSD did not appear");
            check(!osdExternal.shown, "the OSD appeared on a second output too");
            check(osd.value === "110%",
                  "the OSD did not read the structured audio level");
            check(!sharedSurfaces.showOsd("nonsense", ""),
                  "the OSD accepted an unknown kind");

            // Action OSD: pending until that action's own result.
            sharedSurfaces.showActionOsd("audio", "audio-volume-up", true, "");
            check(osd.value === "Applying…",
                  "an in-flight action showed the previous value as current");
            sharedSurfaces.settleActionOsd("theme-cycle", false, "unrelated");
            check(osd.value === "Applying…",
                  "an unrelated action's failure settled this OSD");
            sharedSurfaces.settleActionOsd("audio-volume-up", false, "bridge refused");
            check(osd.value === "Failed",
                  "a failed action still read as a value");
            sharedSurfaces.showActionOsd("audio", "audio-volume-up", true, "");
            sharedSurfaces.settleActionOsd("audio-volume-up", true, "");
            check(osd.value === "110%",
                  "a settled action did not show the read-back value");

            // A refused request (full queue) is a failure now, not a card
            // waiting for a result that will never come.
            sharedSurfaces.showActionOsd("theme", "theme-cycle", false, "");
            check(osd.value === "Failed",
                  "a refused host action was shown as pending or applied");

            // Showing the OSD never moves the panel.
            sharedSurfaces.showOsd("keyboard", "HDMI-A-1");
            check(osdExternal.shown && !osd.shown,
                  "an explicit OSD origin was ignored");
            check(systemPanel.visible && !systemPanelExternal.visible,
                  "showing the OSD moved the system panel");

            // Workspace chips leave through the reviewed operation only.
            check(sharedActions.invokeWorkspace(3),
                  "a valid workspace slot was refused");
            check(!sharedActions.invokeWorkspace(0),
                  "workspace slot 0 was accepted");
            check(!sharedActions.invokeWorkspace(12),
                  "workspace slot 12 was accepted");
"""

TRUTH = """
            // An unreadable inventory is never an empty one.
            sharedState.applyMachinePayload("not json");
            check(!sharedState.machinesAvailable,
                  "a malformed inventory looked available");
            check(sharedState.machines.length === 0,
                  "a malformed inventory kept stale rows");
            check(sharedState.machinesSourceState === "unavailable",
                  "a malformed inventory did not report unavailable");

            sharedState.applyMachinePayload(JSON.stringify(
                { machines_available: true, machines: [] }));
            check(sharedState.machinesAvailable,
                  "an empty inventory looked failed");

            sharedState.applyMachinePayload(JSON.stringify({
                machines_available: true,
                machines: [{ name: "x", state: "running", gpu: "",
                             provenance: "root" }]
            }));
            check(!sharedState.machinesAvailable,
                  "an invalid provenance was accepted");

            // Raw libvirt domains are a Diagnostics observation only. A
            // domain that matches a product Machine is not listed again, and
            // nothing observed here ever joins the Machines inventory.
            sharedState.applyMachinePayload(JSON.stringify({
                machines_available: true,
                machines: [{ name: "development-01", state: "not-created",
                             gpu: "Runtime not created",
                             provenance: "unclassified" }]
            }));
            sharedState.applyOutsideDomainsPayload(JSON.stringify({
                machines_available: true,
                machines: [
                    { name: "development-01", state: "running",
                      managed: true },
                    { name: "arch-dev-vfio", state: "running",
                      managed: true },
                    { name: "external-01", state: "shut off",
                      managed: false }
                ]
            }));
            check(sharedState.outsideDomainsAvailable,
                  "an observed domain list looked unavailable");
            check(sharedState.outsideDomains.length === 2
                  && sharedState.outsideDomains[0].name === "arch-dev-vfio"
                  && sharedState.outsideDomains[1].name === "external-01",
                  "outside domains did not exclude the product Machine");
            check(sharedState.machines.length === 1
                  && sharedState.machines[0].name === "development-01",
                  "an observed fixture joined the product inventory");
            check(sharedState.outsideDomainKind(
                      sharedState.outsideDomains[0]) === sharedState.productName + " fixture"
                  && sharedState.outsideDomainKind(
                      sharedState.outsideDomains[1]) === "External domain",
                  "outside domain kinds were misclassified");

            sharedState.applyOutsideDomainsPayload("not json");
            check(!sharedState.outsideDomainsAvailable
                  && sharedState.outsideDomains.length === 0,
                  "a malformed domain observation kept stale rows");

            // A boot claim is accepted only from an affirmative, internally
            // consistent observation, and every failure is visibly a failure:
            // never "No claim this boot", never a silent rail.
            sharedSurfaces.openWorkspacePage("diagnostics", "isolation");
            const claimText = window.find(workspaceSurface, "boot-claim-text");
            const badge = window.find(rail, "gpu-badge");
            check(claimText !== null, "the boot claim readout is not rendered");
            check(badge !== null, "the rail GPU badge is not rendered");

            // Nobody holds the GPU, so the badge speaks only about the claim.
            sharedState.applyGpuPayload(JSON.stringify(
                { known: true, owner: "", bound: true }));

            const valid = [
                { payload: { known: true, claimed: true, identity: "dev", level: 2,
                             class: "warn" },
                  claimed: true, label: "· rung 2 until reboot" },
                { payload: { known: true, claimed: false, identity: null, level: null,
                             class: "ok" },
                  claimed: false, label: "No claim this boot" }
            ];
            for (const entry of valid) {
                sharedState.applyTrustPayload(JSON.stringify(entry.payload));
                check(sharedState.trustClaimState === "ok",
                      "a valid claim observation was rejected");
                check(sharedState.trustClaim.claimed === entry.claimed,
                      "a valid claim was misread");
                check(claimText.text === entry.label,
                      "valid claim rendered as: " + claimText.text);
            }
            check(!badge.visible, "a known idle GPU with no claim was not quiet");

            const broken = [
                "{}",
                "[]",
                "garbage",
                "",
                JSON.stringify({ claimed: false, identity: null, level: null }),
                JSON.stringify({ known: true, claimed: false, class: "error" }),
                JSON.stringify({ known: false, claimed: false }),
                JSON.stringify({ known: true, claimed: "no" }),
                JSON.stringify({ known: true, claimed: true, identity: "dev", level: 3 }),
                JSON.stringify({ known: true, claimed: true, identity: "services", level: 2 }),
                JSON.stringify({ known: true, claimed: true, identity: "root", level: 9 }),
                JSON.stringify({ known: true, claimed: false, identity: "clean", level: 3 })
            ];
            for (const raw of broken) {
                // Recover to a valid unclaimed reading, then break it.
                sharedState.applyTrustPayload(JSON.stringify(
                    { known: true, claimed: false, identity: null, level: null }));
                sharedState.applyTrustPayload(raw);
                check(sharedState.trustClaimState === "unavailable",
                      "a broken claim reading looked healthy: " + raw);
                check(claimText.text.indexOf("No claim this boot") < 0,
                      "a broken claim reading said No claim: " + raw);
                check(badge.visible && badge.stateText === "Claim unknown",
                      "a broken claim reading was silent on the rail: " + raw);
            }

            // A restriction that was seen is kept, qualified, when the next
            // read fails -- it never silently disappears.
            sharedState.applyTrustPayload(JSON.stringify(
                { known: true, claimed: true, identity: "dirty", level: 1 }));
            sharedState.applyTrustPayload("garbage");
            check(sharedState.trustClaim.claimed
                  && sharedState.trustClaim.identity === "dirty",
                  "a failed read dropped a previously observed restriction");
            check(claimText.text.indexOf("last seen") >= 0,
                  "a retained claim was not qualified: " + claimText.text);
            check(badge.stateText.indexOf("last seen") >= 0,
                  "the rail did not qualify a retained claim");

            // Recovery restores a normal reading.
            sharedState.applyTrustPayload(JSON.stringify(
                { known: true, claimed: true, identity: "dirty", level: 1 }));
            check(claimText.text === "· rung 1 until reboot",
                  "a recovered claim did not read normally");

            // Unknown ownership and no current owner are different facts.
            sharedState.applyGpuPayload(JSON.stringify(
                { known: true, owner: "", bound: false }));
            check(sharedState.gpuOwnership.known && !sharedState.gpuHeld,
                  "no current owner was confused with unknown");
            sharedState.applyGpuPayload(JSON.stringify({ known: false }));
            check(!sharedState.gpuOwnership.known,
                  "unknown ownership was confused with free");
            sharedState.applyGpuPayload("");
            check(sharedState.gpuSourceState === "unavailable",
                  "an unreadable GPU source looked healthy");

            // A default is never published as an observation.
            check(sharedState.keyboardName() === "Unknown",
                  "an unobserved keyboard layout was invented");
            check(sharedState.themeLabel() === "Unknown",
                  "an unobserved theme was invented");
            check(sharedState.wallpaperLabel() === "Unknown",
                  "an unobserved wallpaper source was invented");
            sharedState.applyKeyboardLayout("us");
            check(sharedState.keyboardName() === "English (US)",
                  "an observed keyboard layout was not adopted");
            sharedState.applyKeyboardLayout("klingon");
            check(sharedState.keyboardName() === "Unknown",
                  "an invalid keyboard layout kept or adopted a value");

            // Keyboard lighting: absent is the reviewed default, off; an
            // unrecognised value is unknown, never the previous mode.
            sharedState.applyRgbMode("");
            check(sharedState.rgbModeLabel() === "Off",
                  "an absent RGB mode was not the reviewed default");
            sharedState.applyRgbMode("focus-trust");
            check(sharedState.rgbModeLabel() === "Focused window",
                  "an observed RGB mode was not adopted");
            sharedState.applyRgbMode("rainbow");
            check(sharedState.rgbModeLabel() === "Unknown",
                  "an invalid RGB mode kept or adopted a value");

            // Focused-surface provenance is never derived in the shell.
            check(sharedState.focusedProvenance.available === false,
                  "the shell claimed a focused provenance resolution");

            // Battery absence and battery unreadability stay distinct.
            sharedState.applyTelemetryPayload(JSON.stringify({
                battery: { text: "—", class: "unavailable", present: false }
            }));
            check(sharedState.batteryPresence.known
                  && !sharedState.batteryPresence.present,
                  "an absent battery was not reported as absent");
            sharedState.applyTelemetryPayload(JSON.stringify({
                battery: { text: "—", class: "unavailable" }
            }));
            check(!sharedState.batteryPresence.known,
                  "an unreadable battery was reported as absent");
"""

GEOMETRY = """
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", 1);

            function within(item, name) {
                if (!item || !item.visible) return;
                const point = item.mapToItem(window.contentItem, 0, 0);
                check(point.x >= -1 && point.y >= -1,
                      name + " starts off screen");
                check(point.x + item.width <= window.width + 1,
                      name + " runs past the right edge");
                check(point.y + item.height <= window.height + 1,
                      name + " runs past the bottom edge");
            }

            within(rail, "the rail");
            within(workspaceSurface, "the workspace");

            sharedSurfaces.openWorkspace("controls");
            within(workspaceSurface, "the Control Center");
            sharedSurfaces.openWorkspace("diagnostics");
            within(workspaceSurface, "Diagnostics");

            check(sharedSurfaces.subpage === "overview",
                  "a destination did not open on its first subpage");

            const chip = window.find(workspaceSurface, "chip-overview");
            const otherChip = window.find(workspaceSurface, "chip-inventory");
            check(chip === null || chip.selected === true,
                  "the open section is not marked in the compact navigation");
            check(otherChip === null || otherChip.selected === false,
                  "a closed section is marked in the compact navigation");

            sharedSurfaces.openLauncher("");
            check(launcher.visible, "the launcher did not become visible");
            within(launcher, "the launcher");
            sharedSurfaces.closeLauncher();

            sharedSurfaces.openSystemPanel("");
            check(systemPanel.visible,
                  "the system panel did not become visible");
            within(systemPanel, "the system panel");
"""


CAPABILITIES = """
            // Replies are bound to the request that is outstanding: its serial
            // and the machine it named. Everything else is discarded or, for
            // the current request, recorded as unavailable -- never adopted.
            const good = JSON.stringify({
                phase: "capabilities",
                machine: { name: "fixture-001", state: "running",
                           managed: true, vfio: true },
                verbs: { shutdown: { available: true, reason: "" },
                         start: { available: false, reason: "already running" } }
            });

            sharedState.beginCapabilityRequest(10, "fixture-001",
                                               sharedState.machinesGeneration);
            // A -> B: B asked after A.
            sharedState.beginCapabilityRequest(11, "fixture-002",
                                               sharedState.machinesGeneration);
            // A's late reply arrives while B is outstanding.
            check(!sharedState.applyCapabilityAnswer(10, "fixture-001", good, 0, ""),
                  "a superseded reply was accepted");
            check(sharedState.machineCapabilities.machine === "fixture-002"
                  && sharedState.machineCapabilities.state === "loading",
                  "a superseded reply replaced the current request's state");

            // A reply for the current serial that names a different machine.
            check(!sharedState.applyCapabilityAnswer(11, "fixture-001", good, 0, ""),
                  "a reply naming a different machine was accepted");
            // The current request answered with the wrong machine inside.
            sharedState.applyCapabilityAnswer(11, "fixture-002", good, 0, "");
            check(sharedState.machineCapabilities.state === "unavailable",
                  "an answer about another machine was adopted");
            check(!sharedState.capabilityFor("fixture-002", "shutdown").available,
                  "a mismatched answer made an operation available");

            // B -> A: A asked again and answered correctly.
            sharedState.beginCapabilityRequest(12, "fixture-001",
                                               sharedState.machinesGeneration);
            check(sharedState.applyCapabilityAnswer(12, "fixture-001", good, 0, ""),
                  "a correct answer to the current request was refused");
            check(sharedState.capabilityFor("fixture-001", "shutdown").available,
                  "a validated capability did not reach presentation");
            check(!sharedState.capabilityFor("fixture-001", "force-stop").available,
                  "an unreported operation was treated as available");

            let serial = 12;

            // A newer bridge may answer a verb this shell does not know. The
            // known verbs are adopted exactly as without it; the unknown one
            // is never offered and never shown.
            const every = {};
            for (const name of sharedState.capabilityVerbNames)
                every[name] = { available: name !== "start",
                                reason: name === "start" ? "already running" : "" };
            const answer = verbs => JSON.stringify({ phase: "capabilities",
                machine: { name: "fixture-001", state: "running",
                           managed: true, vfio: true },
                verbs: verbs });
            sharedState.beginCapabilityRequest(13, "fixture-001",
                                               sharedState.machinesGeneration);
            check(sharedState.applyCapabilityAnswer(13, "fixture-001", answer(every), 0, ""),
                  "an answer with every known verb was refused");
            const knownOnly = JSON.stringify(sharedState.machineCapabilities.verbs);
            const knownFacts = JSON.stringify(sharedState.machineCapabilities.facts);
            const knownOffers = sharedState.capabilityVerbNames.map(name =>
                JSON.stringify(sharedState.capabilityFor("fixture-001", name)));
            const futures = [
                answer(Object.assign({}, every,
                    { "future-verb": { available: true, reason: "" } })),
                answer(Object.assign({}, every, { "future-verb": "yes" })),
                answer(Object.assign({}, every, { "future-verb": null })),
                answer(every).replace('"verbs":{',
                    '"verbs":{"__proto__":{"available":true,"reason":""},')
            ];
            serial = 13;
            for (const raw of futures) {
                serial += 1;
                sharedState.beginCapabilityRequest(serial, "fixture-001",
                                                   sharedState.machinesGeneration);
                check(sharedState.applyCapabilityAnswer(serial, "fixture-001", raw, 0, ""),
                      "an unknown verb rejected the whole answer: " + raw);
                check(sharedState.machineCapabilities.state === "ok"
                      && JSON.stringify(sharedState.machineCapabilities.verbs) === knownOnly
                      && JSON.stringify(sharedState.machineCapabilities.facts) === knownFacts,
                      "an unknown verb changed the adopted answer: " + raw);
                check(Object.keys(sharedState.machineCapabilities.verbs).every(name =>
                          sharedState.capabilityVerbNames.indexOf(name) >= 0),
                      "an unknown verb was kept: " + raw);
                check(JSON.stringify(sharedState.capabilityVerbNames.map(name =>
                          JSON.stringify(sharedState.capabilityFor("fixture-001", name))))
                      === JSON.stringify(knownOffers),
                      "an unknown verb changed what is offered: " + raw);
                check(!sharedState.capabilityFor("fixture-001", "future-verb").available,
                      "an unknown verb was offered: " + raw);
            }

            // Malformed answers to the current request.
            const malformed = [
                JSON.stringify({ phase: "capabilities",
                    machine: { name: "fixture-001" }, verbs: null }),
                JSON.stringify({ phase: "capabilities",
                    machine: { name: "fixture-001" }, verbs: [] }),
                JSON.stringify({ phase: "capabilities",
                    machine: { name: "fixture-001" },
                    verbs: { shutdown: { available: "yes", reason: "" } } }),
                // An unknown verb never rescues a malformed known one.
                JSON.stringify({ phase: "capabilities",
                    machine: { name: "fixture-001" },
                    verbs: { "rm -rf": { available: true, reason: "" },
                             shutdown: { available: "yes", reason: "" } } }),
                JSON.stringify({ phase: "capabilities",
                    machine: { name: "fixture-001" },
                    verbs: { "future-verb": { available: true, reason: "" },
                             shutdown: { available: true } } }),
                JSON.stringify({ phase: "capabilities",
                    machine: { name: "fixture-002" },
                    verbs: { "future-verb": { available: true, reason: "" } } }),
                JSON.stringify({ phase: "operation",
                    machine: { name: "fixture-001" },
                    verbs: { "future-verb": { available: true, reason: "" } } }),
                JSON.stringify({ phase: "operation",
                    machine: { name: "fixture-001" }, verbs: {} }),
                "not json"
            ];
            serial = 20;
            for (const raw of malformed) {
                serial += 1;
                sharedState.beginCapabilityRequest(serial, "fixture-001",
                                                   sharedState.machinesGeneration);
                sharedState.applyCapabilityAnswer(serial, "fixture-001", raw, 0, "");
                check(sharedState.machineCapabilities.state === "unavailable",
                      "a malformed capability answer was adopted: " + raw);
                check(!sharedState.capabilityFor("fixture-001", "shutdown").available,
                      "a malformed answer enabled an operation: " + raw);
            }

            // A bridge failure is unavailable with its reason, not a guess.
            serial += 1;
            sharedState.beginCapabilityRequest(serial, "fixture-001",
                                               sharedState.machinesGeneration);
            sharedState.applyCapabilityAnswer(serial, "fixture-001", "", 2,
                                              "bridge unavailable");
            check(sharedState.capabilityFor("fixture-001", "shutdown").reason
                  === "bridge unavailable",
                  "a bridge failure lost its reason");

            // An answer bound to an older inventory generation is not used.
            serial += 1;
            sharedState.beginCapabilityRequest(serial, "fixture-001",
                                               sharedState.machinesGeneration);
            sharedState.applyCapabilityAnswer(serial, "fixture-001", good, 0, "");
            const moved = sharedState.machines.map(row => Object.assign({}, row));
            moved[2].state = moved[2].state === "running" ? "paused" : "running";
            sharedState.applyMachinePayload(JSON.stringify(
                { machines_available: true, machines: moved }));
            check(!sharedState.capabilityFor("fixture-001", "shutdown").available,
                  "an answer from an older inventory generation was used");

            // The target disappears.
            sharedState.applyMachinePayload(JSON.stringify({
                machines_available: true,
                machines: moved.filter(row => row.name !== "fixture-001")
            }));
            check(sharedState.capabilityFor("fixture-001", "shutdown").reason
                  === "This machine is no longer in the inventory",
                  "a vanished machine kept its operations");

            // Cleared: nothing answers for anything.
            sharedState.clearCapabilities();
            check(!sharedState.applyCapabilityAnswer(serial, "fixture-001", good, 0, ""),
                  "a reply after clearing was accepted");
"""

FRESHNESS = """
            // Healthy sources, then time passes with no observation at all.
            check(sharedState.telemetryCurrent, "fixture telemetry not current");
            check(sharedState.audioLevel.known, "fixture audio not known");
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-000", sharedState.machinesGeneration);
            check(sharedState.capabilityFor("fixture-000", "shutdown").available,
                  "fixture capability not available");

            sharedState.observationNow = Date.now() + 200000;

            // Stale telemetry is withheld everywhere at once.
            check(!sharedState.telemetryCurrent, "stale telemetry still current");
            check(!sharedState.audioLevel.known,
                  "a stale audio level was presented as known");
            check(!sharedState.batteryPresence.known,
                  "a stale battery reading was presented as known");
            check(sharedState.audioPayload.class === "unavailable",
                  "a stale audio readout kept its old value");

            // A stale GPU owner is not a current owner.
            const badge = window.find(rail, "gpu-badge");
            check(badge !== null && badge.visible
                  && badge.stateText === "Stale reading",
                  "a stale GPU owner was presented as current");
            check(!sharedState.gpuOwnership.known,
                  "a stale ownership reading still reads as known");

            // Operations that depend on a stale inventory are disabled.
            check(!sharedState.capabilityFor("fixture-000", "shutdown").available,
                  "an operation stayed enabled on a stale inventory");

            // A source that never answered is unavailable, not loading.
            check(sharedState.sourceState("loading", 0) === "unavailable",
                  "a source that never answered still reads as loading");

            // Fresh observations restore normal operation.
            sharedState.applyTelemetryPayload(JSON.stringify({
                audio: { text: "40%", class: "", percent: 40, muted: false }
            }));
            sharedState.observationNow = Date.now();
            check(sharedState.audioLevel.known && sharedState.audioLevel.percent === 40,
                  "a fresh telemetry reading was not restored");

            // Malformed telemetry after success is unavailable, not old data.
            sharedState.applyTelemetryPayload("not json");
            check(!sharedState.audioLevel.known,
                  "malformed telemetry left the previous level presented");
"""

MODAL = """
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", sharedState.machinesGeneration);
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "Force stop this machine?", consequence: "c",
                confirmLabel: "Force stop", requiresName: true,
                generation: sharedState.machinesGeneration
            });

            const background = window.find(workspaceSurface, "workspace-background");
            const field = window.find(workspaceSurface, "confirmation-name");
            const cancel = window.find(workspaceSurface, "confirmation-cancel");
            const confirm = window.find(workspaceSurface, "confirmation-confirm");

            check(background !== null && !background.enabled,
                  "the workspace behind the dialog is still enabled");
            check(cancel !== null && cancel.activeFocus,
                  "Cancel is not the default focus");
            check(confirm !== null && !confirm.enabled,
                  "confirm is enabled before the exact name is typed");

            function within(item, root) {
                for (let node = item; node; node = node.parent)
                    if (node === root)
                        return true;
                return false;
            }

            function inDialog(item) {
                for (let node = item; node; node = node.parent)
                    if (node.objectName === "confirmation-footer"
                        || node === field)
                        return true;
                return false;
            }

            // Tab order never reaches the workspace behind the dialog: every
            // item on the focus chain from Cancel, in both directions, is in
            // the dialog. (In production the rail and transients are other
            // windows with their own chains; the harness hosts them in one
            // window, so items outside the workspace are not background.)
            let dialogStops = 0;
            for (const forward of [true, false]) {
                let item = cancel;
                for (let step = 0; step < 12; step++) {
                    item = item.nextItemInFocusChain(forward);
                    check(item !== null, "the focus chain broke");
                    if (item === null)
                        break;
                    check(inDialog(item) || !within(item, workspaceSurface),
                          "Tab reached a workspace control behind the dialog");
                    if (inDialog(item))
                        dialogStops += 1;
                }
            }
            check(dialogStops > 0, "the dialog's own controls are not on the focus chain");
            check(cancel.KeyNavigation.tab === field,
                  "Tab from Cancel does not reach the name field while confirm is disabled");

            // A partial or wrong name never enables the destructive button.
            field.text = "fixture-00";
            check(!confirm.enabled, "a partial name enabled confirm");
            field.text = "fixture-001 ";
            check(!confirm.enabled, "a padded name enabled confirm");
            field.text = "fixture-001";
            check(confirm.enabled, "the exact name did not enable confirm");
            check(cancel.KeyNavigation.tab === confirm,
                  "Tab from Cancel does not reach confirm once it is enabled");

            // A replacement record starts clean: empty name, Cancel focused.
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-002", targetName: "fixture-002",
                title: "Force stop this machine?", consequence: "c",
                confirmLabel: "Force stop", requiresName: true,
                generation: sharedState.machinesGeneration
            });
            check(field.text === "", "a replaced record kept the typed name");
            check(cancel.activeFocus, "a replaced record did not reset focus");

            // Exact name, submit once: exactly one operation on the captured
            // target, and a repeated activation does nothing.
            field.text = "fixture-002";
            confirm.activate();
            confirm.activate();
            check(sharedMachineActions.operations.length === 1
                  && sharedMachineActions.operations[0] === "force-stop:fixture-002",
                  "confirm did not run exactly one operation on the captured target: "
                  + sharedMachineActions.operations.join(","));
            check(sharedSurfaces.confirmation === null,
                  "the dialog stayed open after submission");
            check(background.enabled,
                  "the workspace stayed disabled after the dialog closed");

            // A target that vanished between arming and submission is
            // refused at submission, never redirected.
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "ghost", targetName: "ghost",
                title: "t", consequence: "c", confirmLabel: "Force stop",
                requiresName: true, generation: -1
            });
            field.text = "ghost";
            confirm.activate();
            check(sharedMachineActions.operations.length === 1,
                  "a vanished target was executed");
            check(sharedState.latestOperationFor("ghost") !== null
                  && sharedState.latestOperationFor("ghost").phase === "refused",
                  "a vanished target was not reported as refused");

            // Escape cancels.
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "t", consequence: "c", confirmLabel: "Force stop",
                requiresName: true, generation: sharedState.machinesGeneration
            });
            sharedSurfaces.cancelConfirmation();
            check(sharedSurfaces.confirmation === null && background.enabled,
                  "cancelling did not restore the workspace");
"""

def backend_trust_payloads() -> dict[str, str]:
    """Trust payloads produced by the real backend path.

    Context.read_text -> TrustProvider -> document.build -> waybar_field,
    exactly as `hyperlabctl watch --field trust` publishes them. Read
    failures are injected at Path.read_text for the trust file only; nothing
    outside the fixture's temporary directory is read.
    """
    import errno
    import sys
    from unittest import mock

    sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))
    sys.path.insert(0, str(ROOT / "tools/hyperlabctl/tests"))

    import world
    from hyperlabctl import document
    from hyperlabctl.render import waybar_field

    def payload(trust, error=None, domains=None):
        ctx = world.build(trust=trust, domains=domains)
        target = str(ctx.config.gpu_handoff_state)
        real = Path.read_text

        def read_text(self, *args, **kwargs):
            if error is not None and str(self) == target:
                raise error
            return real(self, *args, **kwargs)

        # The managed GPU policy surface is root-owned on the host; the
        # fixture answers it as readable and empty, never from /etc.
        with mock.patch.object(Path, "read_text", read_text), mock.patch(
            "hyperlabctl.providers.domains.observe_managed_gpu_policies",
            return_value=({}, "ok"),
        ):
            built = document.build(ctx, only={"trust"})
        return json.dumps(waybar_field(built, "trust"))

    # A running domain in neither GPU policy surface holds a PCI hostdev,
    # attached after its prepare: the hook recorded DEV/2 without seeing it.
    rogue = [{"name": "rogue-tmp", "state": "running", "memory_mb": 1024,
              "network": "lab", "vfio": True}]

    return {
        "dev": payload(2),
        "absent": payload(None),
        "permission": payload(2, PermissionError(errno.EACCES, "Permission denied")),
        "io": payload(2, OSError(errno.EIO, "Input/output error")),
        "malformed": payload("garbage"),
        "outside": payload(2, domains=rogue),
    }


# Windows that a host process draws but nobody registered and the resolver
# cannot read through: what Foot, virt-manager and spicy report, an app id no
# list anticipates and a spoof of the managed ssh id. Their PIDs are not in
# any registry and their processes cannot be inspected.
UNREGISTERED_WINDOWS = {
    "foot": (910, "foot"),
    "virt-manager": (911, "virt-manager"),
    "spicy": (912, "spicy"),
    "unfamiliar": (913, "org.example.unfamiliar-viewer"),
    "spoof": (914, "hyperlab-managed-ssh-dev"),
}


def resolver_answers() -> dict[str, dict]:
    """Provenance answers produced by the real reviewed resolver.

    DEV for a verified Looking Glass registration; fail-closed for an
    unregistered Looking Glass surface; an unverified window for every
    unregistered window whose process cannot be inspected and for a PID-less
    window; HOST for the empty desktop and for a window whose one process the
    resolver read and found reaching no Machine. The unverified and HOST
    answers are the same from resolve(), from the resolve command and from
    the stream command, and the returned answers are those. The reviewed
    executable is bound to a fixture binary for the DEV case only; nothing
    outside the fixture's temporary directory is read, but the reviewed
    network and Looking Glass files.
    """
    import hashlib
    import importlib.util
    import sys

    import yaml

    spec = importlib.util.spec_from_file_location(
        "surface_provenance_runtime_fixture",
        ROOT / "tools/surface_provenance.py",
    )
    assert spec is not None and spec.loader is not None
    resolver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(resolver)

    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-") as name:
        temp = Path(name)
        repo = temp / "repo"
        (repo / "vm-specs").mkdir(parents=True)
        spec_path = repo / "vm-specs/arch-dev-vfio.yml"
        spec_path.write_text(yaml.safe_dump({
            "name": "arch-dev-vfio",
            "device_profile": "vfio",
            "network_profile": "dev",
            "looking_glass": True,
        }), encoding="utf-8")
        digest = hashlib.sha256(spec_path.read_bytes()).hexdigest()

        transport = temp / "looking-glass-client"
        transport.write_text("#!/bin/sh\n", encoding="utf-8")
        resolver.EXPECTED_EXECUTABLES["looking-glass"] = str(transport.resolve())

        for pid in [901] + [pid for pid, _ in UNREGISTERED_WINDOWS.values()]:
            proc = temp / "proc" / str(pid)
            proc.mkdir(parents=True)
            (proc / "stat").write_text(
                f"{pid} (host) S " + "0 " * 18 + "4242 0 0\n",
                encoding="utf-8",
            )
            (proc / "exe").symlink_to(transport)

        # A host window: one readable process of the operator's, with no
        # child, no socket and nothing that reaches a Machine. The proof
        # reads the reviewed network and Looking Glass files.
        (repo / "group_vars/all").mkdir(parents=True)
        for policy in ("networks.yml", "looking-glass.yml"):
            (repo / "group_vars/all" / policy).write_bytes(
                (ROOT / "group_vars/all" / policy).read_bytes())
        application = temp / "host-application"
        application.write_text("#!/bin/sh\n", encoding="utf-8")
        proc = temp / "proc" / "920"
        (proc / "fd").mkdir(parents=True)
        (proc / "stat").write_text("920 (foot) S 1 1 1 0 -1 " + "0 " * 13 + "4242 0 0\n",
                                   encoding="utf-8")
        uid = os.getuid()
        (proc / "status").write_text(f"Name:\tfoot\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
                                     encoding="utf-8")
        (proc / "exe").symlink_to(application)
        (proc / "cmdline").write_bytes(b"foot\0")

        entry = {
            "pid": 901,
            "process_start_ticks": "4242",
            "executable": str(transport.resolve()),
            "surface_kind": "looking-glass",
            "domain": "arch-dev-vfio",
            "spec_sha256": digest,
            "registered_by": "hyperlabctl",
        }
        registry = {"version": 1, "entries": [entry]}

        # The commands run with the reviewed executable path, so their
        # registry names it; the unregistered PIDs are absent either way.
        registry_path = temp / "surface-provenance.json"
        registry_path.write_text(json.dumps({"version": 1, "entries": [dict(
            entry, executable="/usr/local/bin/looking-glass-client")]}), encoding="utf-8")
        registry_path.chmod(0o600)
        common = [sys.executable, "-I", "-B", str(ROOT / "tools/surface_provenance.py"),
                  "--repo", str(repo), "--proc-root", str(temp / "proc")]

        def direct(surface: dict) -> dict:
            return resolver.resolve(
                repo=repo,
                surface=surface,
                registry=registry,
                proc_root=temp / "proc",
            )

        def answer(pid: int, app_id: str) -> dict:
            return direct({"pid": pid, "app_id": app_id, "window_id": "0x1", "xwayland": False})

        surfaces = {label: {"pid": pid, "app_id": app_id, "window_id": "0x1", "xwayland": False}
                    for label, (pid, app_id) in UNREGISTERED_WINDOWS.items()}
        surfaces["pidless"] = {"pid": None, "app_id": "foot", "window_id": "0x1f"}
        surfaces["desktop"] = {"pid": None, "app_id": "", "window_id": ""}
        surfaces["host"] = {"pid": 920, "app_id": "foot", "window_id": "0x1", "xwayland": False}

        lines = "".join(json.dumps({"request": number, "surface": surface}) + "\n"
                        for number, surface in enumerate(surfaces.values(), start=1))
        streamed = subprocess.run(
            [*common, "stream", "--registry", str(registry_path)],
            input=lines, capture_output=True, text=True, timeout=60, check=False,
        )
        if streamed.returncode != 0:
            raise SystemExit("HyperLab Quickshell runtime contract: the resolver "
                             f"stream failed: {streamed.stderr.strip()}")
        stream_answers = [json.loads(line) for line in streamed.stdout.splitlines()]

        produced = {}
        for number, (label, surface) in enumerate(surfaces.items()):
            printed = subprocess.run(
                [*common, "resolve", "--surface-json", json.dumps(surface),
                 "--registry", str(registry_path)],
                capture_output=True, text=True, timeout=60, check=False,
            )
            from_stream = stream_answers[number] if number < len(stream_answers) else {}
            value = direct(surface)
            if (printed.returncode != 0 or json.loads(printed.stdout) != value
                    or from_stream.get("request") != number + 1
                    or from_stream.get("status") != "ok"
                    or from_stream.get("provenance") != value):
                raise SystemExit("HyperLab Quickshell runtime contract: resolve(), the "
                                 f"resolve command and the stream disagree on {label}")
            produced[label] = value

        return {
            "dev": answer(901, "looking-glass-client"),
            "unresolved": answer(902, "looking-glass-client"),
            "desktop": produced.pop("desktop"),
            "pidless": produced.pop("pidless"),
            "host": produced.pop("host"),
            # The platform's own panel, as the resolver words it once proven.
            "panel": resolver.host_panel(surface={"pid": 930, "app_id": "org.quickshell",
                                                  "window_id": "0x30", "xwayland": False}),
            "windows": produced,
        }


PROVENANCE = """
            const real = @@PROVENANCE@@;
            const badge = window.find(rail, "provenance-badge");

            function answer(provenance, request) {
                sharedState.applyProvenancePayload(JSON.stringify({
                    "schema": 1,
                    "status": "ok",
                    "request": request === undefined
                        ? sharedState.provenanceRequest : request,
                    "provenance": provenance
                }));
            }

            function focus(pid, app, windowId) {
                sharedState.applyFocusPayload(JSON.stringify({
                    "pid": pid, "app_id": app, "window_id": windowId,
                    "title": "CLEAN trusted title"
                }));
            }

            // A surface the compositor says is a Wayland one.
            function focusWayland(pid, app, windowId) {
                sharedState.applyFocusPayload(JSON.stringify({
                    "pid": pid, "app_id": app, "window_id": windowId,
                    "title": "CLEAN trusted title", "xwayland": false
                }));
            }

            function forged(change) {
                const value = JSON.parse(JSON.stringify(real.dev));
                change(value);
                return value;
            }

            check(badge !== null, "the rail provenance badge is not rendered");

            function forgedFrom(base, change) {
                const value = JSON.parse(JSON.stringify(base));
                change(value);
                return value;
            }

            function unverified(code, what) {
                check(sharedState.focusedProvenance.state === "unresolved"
                      && !sharedState.focusedProvenance.available
                      && sharedState.focusedProvenance.identity === ""
                      && sharedState.focusedProvenance.source === ""
                      && sharedState.focusedProvenance.domain === ""
                      && sharedState.focusedProvenance.reasonCode === code,
                      what + " was not presented as an unverified window");
                check(sharedState.focusedProvenance.reason.length > 0
                      && sharedState.focusedMachine.reason === sharedState.focusedProvenance.reason
                      && badge.Accessible.description === sharedState.focusedProvenance.reason,
                      what + " reads unresolved without its reason");
                const prefix = window.find(rail, "focus-prefix");
                const words = window.find(rail, "focus-words");
                check(sharedState.focusedMachine.kind === "unknown"
                      && badge.kind === "unknown" && !badge.resolved
                      && badge.identity === ""
                      && prefix !== null && prefix.visible && prefix.text === "Focus:"
                      && words !== null && words.visible && words.text === "Not verified"
                      && badge.accessibleName === "Focus: Not verified",
                      what + ": the rail badge did not say Focus: Not verified");
                // One line: the reason is spoken, not drawn under the pill.
                check(window.find(rail, "focus-unresolved") === null,
                      what + ": the pill drew a second line");
            }

            // A window the resolver cannot read through: it names nobody,
            // context unchanged.
            focus(910, "foot", "0x10");
            check(sharedState.focusedProvenance.state === "resolving"
                  && sharedState.focusedProvenance.identity === "",
                  "a newly focused surface did not start without an identity");
            const sent = JSON.parse(sharedState.provenanceRequestLine);
            check(sent.surface.pid === 910
                  && sent.request === sharedState.provenanceRequest,
                  "the focused PID did not reach the resolver request");
            check(sharedState.provenanceRequestLine.indexOf("title") < 0
                  && sharedState.provenanceRequestLine.indexOf("CLEAN") < 0,
                  "the window title reached the resolver request");
            const hostRequest = sharedState.provenanceRequest;
            answer(real.windows.foot);
            unverified("unregistered-window", "an unreadable Foot window");
            check(sharedState.focusedSurface === "foot",
                  "compositor context changed with provenance");

            // Every unregistered window, whatever its app id and title.
            const windows = @@WINDOWS@@;
            for (const label of Object.keys(windows)) {
                focus(windows[label][0], windows[label][1], "0x1" + label.length);
                answer(real.windows[label]);
                unverified("unregistered-window", "the " + label + " window");
            }

            // A PID-less snapshot that still names a window.
            focus(null, "foot", "0x1f");
            answer(real.pidless);
            unverified("window-without-pid", "a PID-less window");

            // The genuinely empty desktop keeps HOST.
            focus(null, "", "");
            answer(real.desktop);
            check(sharedState.focusedProvenance.available
                  && sharedState.focusedProvenance.identity === "host"
                  && sharedState.focusedProvenance.source === "host-native"
                  && sharedState.focusedProvenance.reasonCode === "no-focused-client",
                  "the empty desktop did not present HOST");
            check(badge.resolved && badge.identity === "host" && badge.kind === "host",
                  "the rail badge did not present HOST on the empty desktop");

            // Operator decision of 2026-12-07: a Wayland window the resolver
            // read through and found reaching no Machine reads Host, grey,
            // on evidence at most 1 s old. Each request starts an evidence
            // clock as it is sent; the Host answer holds while it runs.
            function host(request, what) {
                check(sharedState.focusedProvenance.state === "resolved"
                      && sharedState.focusedProvenance.identity === "host"
                      && sharedState.focusedProvenance.source === "host-native"
                      && sharedState.focusedProvenance.reasonCode === "host-process-no-vm-access"
                      && sharedState.focusedProvenance.reason.indexOf("reach no Machine") >= 0
                      && sharedState.focusedMachine.kind === "host"
                      && sharedState.provenanceHostRequest === request,
                      what + " did not read Host");
                check(badge.resolved && badge.identity === "host" && badge.kind === "host"
                      && badge.accessibleName === "Focus: Host",
                      what + ": the rail badge did not say Focus: Host");
            }
            function expired(code, what) {
                check(sharedState.focusedProvenance.state === "unresolved"
                      && sharedState.focusedProvenance.reasonCode === code
                      && sharedState.focusedProvenance.reason.indexOf("1 s") >= 0
                      && sharedState.focusedMachine.kind === "unknown"
                      && sharedState.provenanceHostRequest === 0
                      && !badge.resolved
                      && badge.accessibleName === "Focus: Not verified"
                      && badge.Accessible.description === sharedState.focusedProvenance.reason,
                      what + " kept Host on old evidence, or lost its reason");
            }
            check(sharedState.hostEvidenceMaxAgeMs === 1000
                  && sharedState.provenanceRefreshHostMs === 500,
                  "the Host evidence bound is not 1 s with a 500 ms refresh");
            focusWayland(920, "foot", "0x20");
            const hostAsked = sharedState.provenanceRequest;
            let clocks = sharedState.provenanceFixtureClocks();
            check(clocks[0][0] && clocks[0][1] === hostAsked,
                  "a request was sent without starting its evidence clock");
            answer(real.host);
            host(hostAsked, "a plain Foot");
            check(sharedState.provenanceRefreshMs === 500,
                  "a Host window is not re-asked every 500 ms");

            // The refresh starts the other clock; the shown answer keeps its own.
            check(sharedState.refreshProvenance() === true
                  && JSON.parse(sharedState.provenanceRequestLine).surface.pid === 920,
                  "the Host window was not re-asked");
            const refreshAsked = sharedState.provenanceRequest;
            host(hostAsked, "a Foot being re-asked");
            clocks = sharedState.provenanceFixtureClocks();
            check(clocks[0][0] && clocks[0][1] === hostAsked
                  && clocks[1][0] && clocks[1][1] === refreshAsked,
                  "the refresh restarted the shown answer's evidence clock");

            // Its clock runs out before the fresh answer: Unknown, with why.
            sharedState.provenanceEvidenceExpired(hostAsked);
            expired("host-evidence-expired", "a Foot whose Host answer is 1 s old");
            answer(real.host);
            host(refreshAsked, "a Foot with a fresh answer");

            // The next refresh uses the clock that ran out, never the one
            // guarding the answer on screen.
            sharedState.refreshProvenance();
            const sshAsked = sharedState.provenanceRequest;
            clocks = sharedState.provenanceFixtureClocks();
            check(clocks[1][1] === refreshAsked && clocks[0][1] === sshAsked && clocks[0][0],
                  "the evidence clocks did not alternate");
            answer(forgedFrom(real.dev, v => {
                v.pid = 920; v.surface_class = "detected-guest";
                v.reason = "detected-transport-resolved"; v.surface_kind = "ssh";
                v.domain = "sid"; v.machines = ["sid"]; }));
            check(sharedState.focusedProvenance.identity === "dev"
                  && sharedState.focusedMachine.kind === "machine"
                  && sharedState.provenanceHostRequest === 0,
                  "an ssh started in a host window did not take its Machine's network");
            sharedState.provenanceEvidenceExpired(refreshAsked);
            sharedState.provenanceEvidenceExpired(sshAsked);
            check(sharedState.focusedProvenance.identity === "dev",
                  "an old Host clock changed a Machine answer");
            sharedState.refreshProvenance();
            answer(real.host);
            host(sharedState.provenanceRequest, "a Foot whose SSH session exited");

            // An answer that arrives after its own clock ran out never shows Host.
            sharedState.refreshProvenance();
            const lateAsked = sharedState.provenanceRequest;
            sharedState.provenanceEvidenceExpired(lateAsked);
            host(lateAsked - 1, "a Foot whose next answer is late");
            answer(real.host);
            expired("host-evidence-expired", "a Host answer that arrived after 1 s");
            check(sharedState.provenanceRefreshMs === 500,
                  "an expired Host window is no longer re-asked every 500 ms");
            sharedState.refreshProvenance();
            answer(real.host);
            host(sharedState.provenanceRequest, "a Foot after a late answer");

            // The same window reported again (a heartbeat, a new title) keeps
            // the answer on screen until that answer's own clock runs out.
            const reportedAsked = sharedState.provenanceRequest;
            focusWayland(920, "foot", "0x20");
            host(reportedAsked, "a Foot reported again");
            check(sharedState.provenancePending
                  && sharedState.provenanceRequest === reportedAsked + 1,
                  "a Foot reported again was not asked about again");
            sharedState.provenanceEvidenceExpired(reportedAsked);
            expired("host-evidence-expired", "a Foot reported again, its answer 1 s old");
            answer(real.host);

            // A new focus, a stopped resolver and a timeout drop the clock's hold.
            focusWayland(920, "foot", "0x2a");
            check(sharedState.provenanceHostRequest === 0
                  && sharedState.focusedMachine.kind === "unknown",
                  "a newly focused window kept the previous window's Host answer");
            focusWayland(920, "foot", "0x20");
            answer(real.host);
            sharedState.provenanceStopped();
            check(sharedState.provenanceHostRequest === 0
                  && sharedState.focusedMachine.kind === "unknown",
                  "a stopped resolver kept Host");
            focusWayland(920, "foot", "0x20");
            answer(real.host);
            host(sharedState.provenanceRequest, "a Foot after the resolver restarted");
            sharedState.refreshProvenance();
            check(sharedState.provenanceTimedOut()
                  && sharedState.provenanceHostRequest === 0
                  && sharedState.focusedMachine.kind === "unknown",
                  "a resolver timeout kept Host");

            // The platform's own panel: Host on its identity, under the same
            // one-second clock and 500 ms refresh as any Host window.
            focusWayland(930, "org.quickshell", "0x30");
            const panelAsked = sharedState.provenanceRequest;
            answer(real.panel);
            check(sharedState.focusedProvenance.state === "resolved"
                  && sharedState.focusedProvenance.identity === "host"
                  && sharedState.focusedProvenance.source === "host-native"
                  && sharedState.focusedProvenance.reasonCode === "host-shell-panel"
                  && sharedState.focusedProvenance.reason.indexOf("own panel") >= 0
                  && sharedState.focusedMachine.kind === "host"
                  && sharedState.provenanceHostRequest === panelAsked
                  && sharedState.provenanceRefreshMs === 500
                  && badge.resolved && badge.accessibleName === "Focus: Host",
                  "the platform's panel did not read Host in its own words");
            sharedState.provenanceEvidenceExpired(panelAsked);
            expired("host-evidence-expired", "the panel whose Host answer is 1 s old");
            focusWayland(930, "org.quickshell", "0x31");
            answer(forgedFrom(real.windows.foot, v => {
                v.pid = 930; v.transport_refusal = "panel-identity-unproven"; }));
            check(sharedState.focusedProvenance.state === "unresolved"
                  && sharedState.focusedProvenance.refusal === "panel-identity-unproven"
                  && sharedState.focusedProvenance.reason.indexOf("panel program") >= 0
                  && sharedState.focusedMachine.kind === "unknown"
                  && badge.kind === "unknown" && !badge.resolved
                  && badge.accessibleName === "Focus: Not verified"
                  && badge.Accessible.description.indexOf("panel program") >= 0,
                  "a quickshell that is not the installed panel was not explained");

            // Every refusal reads Unknown with its reason in plain words, the
            // observed browser's unconnected datagram socket included.
            focusWayland(920, "foot", "0x20");
            answer(forgedFrom(real.windows.foot, v => {
                v.pid = 920; v.transport_refusal = "datagram-destination-unproven"; }));
            check(sharedState.focusedProvenance.state === "unresolved"
                  && sharedState.focusedProvenance.refusal === "datagram-destination-unproven"
                  && sharedState.focusedProvenance.reason.indexOf("datagram socket") >= 0
                  && sharedState.focusedMachine.reason === sharedState.focusedProvenance.reason
                  && badge.kind === "unknown"
                  && badge.Accessible.description.indexOf("datagram") >= 0,
                  "a browser's datagram refusal was not explained");
            for (const refused of [null, 7, "not-a-refusal", "host-process-no-vm-access"]) {
                focusWayland(920, "foot", "0x20");
                answer(forgedFrom(real.windows.foot, v => {
                    v.pid = 920; v.transport_refusal = refused; }));
                check(sharedState.focusedProvenance.reasonCode === "resolver-invalid",
                      "an unlisted refusal was shown: " + refused);
            }

            // The host-window answer is refused for an X11 surface, whose
            // client declares its PID, for another process, and in any
            // other shape.
            const hostRefused = [
                [920, "foot", "0x20", false, real.host],
                [921, "foot", "0x21", true, real.host],
                [920, "foot", "0x20", true, forgedFrom(real.host, v => { v.pid = null; })],
                [920, "foot", "0x20", true, forgedFrom(real.host, v => {
                    v.reason = "no-focused-client"; })],
                [920, "foot", "0x20", true, forgedFrom(real.host, v => { v.resolved = false; })],
                [920, "foot", "0x20", true, forgedFrom(real.host, v => {
                    v.wallpaper_allowed = true; })],
                [920, "foot", "0x20", true, forgedFrom(real.host, v => {
                    v.trust_source = "host-owned-vm-spec"; })],
                [920, "foot", "0x20", true, forgedFrom(real.windows.foot, v => {
                    v.reason = "host-process-no-vm-access"; })],
                [930, "org.quickshell", "0x30", false, real.panel],
                [930, "org.quickshell", "0x30", true, forgedFrom(real.panel, v => {
                    v.rgb_allowed = true; })],
                [930, "org.quickshell", "0x30", true, forgedFrom(real.windows.foot, v => {
                    v.pid = 930; v.reason = "host-shell-panel"; })]
            ];
            for (let index = 0; index < hostRefused.length; index++) {
                const [pid, app, windowId, wayland, refusedAnswer] = hostRefused[index];
                if (wayland)
                    focusWayland(pid, app, windowId);
                else
                    focus(pid, app, windowId);
                answer(refusedAnswer);
                check(sharedState.focusedProvenance.state === "unavailable"
                      && sharedState.focusedProvenance.reasonCode === "resolver-invalid"
                      && sharedState.focusedMachine.kind === "unknown"
                      && badge.kind !== "host",
                      "a host-window answer was presented where it does not hold (case "
                      + index + ")");
            }

            // A resolved HOST answer the resolver did not give for this
            // window is refused, whoever forged it: by PID, by app id, by
            // window id, by its old reason.
            const forgedHost = [
                [910, "foot", "0x10", forgedFrom(real.desktop, v => { v.pid = 910; })],
                [910, "", "", forgedFrom(real.desktop, v => { v.pid = 910; })],
                [910, "foot", "0x10", forgedFrom(real.desktop, v => {
                    v.pid = 910; v.reason = "unregistered-host-process"; })],
                [null, "foot", "0x1f", real.desktop],
                [null, "", "0x1f", real.desktop],
                [null, "foot", "", real.desktop],
                [910, "foot", "0x10", forgedFrom(real.windows.foot, v => {
                    v.resolved = true; v.trust = "host"; v.trust_source = "host-native";
                    v.surface_class = "host-native"; v.wallpaper_allowed = true;
                    v.rgb_allowed = true; })],
                [910, "foot", "0x10", forgedFrom(real.windows.foot, v => {
                    v.surface_class = "managed-unresolved"; })],
                [910, "foot", "0x10", forgedFrom(real.windows.foot, v => {
                    v.reason = "window-without-pid"; })],
                [null, "foot", "0x1f", forgedFrom(real.pidless, v => {
                    v.reason = "unregistered-window"; })],
                [902, "looking-glass-client", "0x12", forgedFrom(real.unresolved, v => {
                    v.surface_class = "unverified-window"; })],
                [910, "foot", "0x10", forgedFrom(real.windows.foot, v => {
                    v.wallpaper_allowed = true; })]
            ];
            for (let index = 0; index < forgedHost.length; index++) {
                const [pid, app, windowId, forgedAnswer] = forgedHost[index];
                focus(pid, app, windowId);
                answer(forgedAnswer);
                check(sharedState.focusedProvenance.state === "unavailable"
                      && sharedState.focusedProvenance.reasonCode === "resolver-invalid"
                      && sharedState.focusedProvenance.identity === ""
                      && sharedState.focusedMachine.kind === "unknown",
                      "a forged answer for an actual window was presented (case " + index + ")");
                check(badge.kind !== "host" && !badge.resolved,
                      "a forged answer put HOST on the badge (case " + index + ")");
            }
            focus(910, "foot", "0x10");

            // Managed DEV: the previous identity is dropped at once, and a
            // late answer to an older request is ignored.
            focus(901, "looking-glass-client", "0x11");
            check(!sharedState.focusedProvenance.available
                  && sharedState.focusedProvenance.identity === "",
                  "the previous identity stayed attached to a new surface");
            answer(real.windows.foot, hostRequest);
            check(sharedState.focusedProvenance.state === "resolving",
                  "an answer to an older request was applied");
            answer(real.dev);
            check(sharedState.focusedProvenance.available
                  && sharedState.focusedProvenance.identity === "dev"
                  && sharedState.focusedProvenance.domain === "arch-dev-vfio"
                  && sharedState.focusedProvenance.source
                     === "host-owned-vm-spec",
                  "a verified managed surface did not present DEV");
            check(sharedState.focusedSurface === "looking-glass-client",
                  "provenance replaced the compositor context");
            check(badge.identity === "dev", "the rail badge did not present DEV");

            for (const identity of ["clean", "services"]) {
                focus(901, "looking-glass-client", "0x11");
                answer(forged(v => {
                    v.trust = identity;
                    v.presentation_identity = identity;
                    v.network_profile = identity;
                }));
                check(sharedState.focusedProvenance.identity === identity,
                      "a reviewed identity was lost in presentation");
            }
            check(sharedState.gpuLadder.services === undefined,
                  "SERVICES entered the GPU ladder");

            // An identical tuple still needs revalidation (PID reuse).
            focus(901, "looking-glass-client", "0x11");
            check(sharedState.focusedProvenance.identity === "",
                  "an identical tuple retained stale provenance");

            // Back to a host window: DEV never follows it.
            focus(910, "foot", "0x10");
            check(sharedState.focusedProvenance.identity === "",
                  "DEV stayed attached to a host window");
            answer(real.dev);
            check(sharedState.focusedProvenance.state === "unavailable"
                  && sharedState.focusedProvenance.reasonCode
                     === "resolver-invalid",
                  "an answer about another process was accepted");

            // Unregistered managed transport: fail closed, visibly.
            focus(902, "looking-glass-client", "0x12");
            answer(real.unresolved);
            check(sharedState.focusedProvenance.state === "unresolved"
                  && !sharedState.focusedProvenance.available
                  && sharedState.focusedProvenance.identity === ""
                  && sharedState.focusedProvenance.reasonCode
                     === "managed-surface-not-registered",
                  "an unregistered managed surface did not fail closed");
            check(badge.kind === "unknown" && !badge.resolved && badge.surfaceLabel === "Not verified",
                  "the rail badge hid a fail-closed surface");

            // Every inconsistent shape is rejected, never presented.
            const invalid = [
                forged(v => { v.network_profile = "clean"; }),
                forged(v => { v.trust = "host"; }),
                forged(v => { v.presentation_identity = "clean"; }),
                forged(v => { v.trust_source = "guest"; }),
                forged(v => { v.guest_metadata_authoritative = true; }),
                forged(v => { v.reason = "guest-says-so"; }),
                forged(v => { v.domain = ""; }),
                forged(v => { v.schema = 2; }),
                forged(v => { v.surface_class = "guest"; }),
                forged(v => { v.resolved = "yes"; }),
                forged(v => { v.resolved = false; }),
                forged(v => { v.reason = "unregistered-host-process"; }),
                forged(v => { v.spec_sha256 = "bad"; }),
                forged(v => { v.surface_kind = "guest"; }),
                forged(v => { v.wallpaper_allowed = false; })
            ];
            for (let index = 0; index < invalid.length; index++) {
                focus(901, "looking-glass-client", "0x2" + index);
                answer(invalid[index]);
                check(sharedState.focusedProvenance.state === "unavailable"
                      && sharedState.focusedProvenance.identity === "",
                      "an inconsistent provenance answer was presented");
            }

            focus(901, "looking-glass-client", "0x11");
            sharedState.applyProvenancePayload(JSON.stringify({
                "schema": 1, "status": "unavailable",
                "request": sharedState.provenanceRequest,
                "reason": "surface registry mode must be exactly 0600"
            }));
            check(sharedState.focusedProvenance.state === "unavailable"
                  && sharedState.focusedProvenance.reasonCode
                     === "resolver-refused",
                  "a resolver refusal was not reported as unavailable");

            focus(901, "looking-glass-client", "0x11");
            sharedState.applyProvenancePayload(JSON.stringify({
                "schema": 2, "status": "ok",
                "request": sharedState.provenanceRequest,
                "provenance": real.dev
            }));
            check(sharedState.focusedProvenance.reasonCode === "resolver-schema",
                  "an unknown answer schema was accepted");

            // Lifecycle: a silent or stopped resolver is unavailable.
            focus(901, "looking-glass-client", "0x11");
            check(sharedState.provenanceTimedOut() === true
                  && sharedState.focusedProvenance.reasonCode
                     === "resolver-timeout",
                  "an unanswered request did not time out");
            check(sharedState.provenanceTimedOut() === false,
                  "a timeout fired without an outstanding request");
            answer(real.dev);
            check(sharedState.focusedProvenance.reasonCode === "resolver-timeout",
                  "a late answer restored trust after timeout");
            sharedState.provenanceStopped();
            answer(real.dev);
            check(sharedState.focusedProvenance.state === "unavailable"
                  && sharedState.focusedProvenance.reasonCode
                     === "resolver-stopped",
                  "a stopped resolver kept its last answer");
            focus(901, "looking-glass-client", "0x11");
            check(sharedState.focusedProvenance.state === "resolving",
                  "an answer from a stopped resolver was reused");

            // Invalid snapshots must never be recast as a host desktop.
            for (const pid of ["901", true, -1, 0]) {
                focus(pid, "foot", "0x13");
                check(sharedState.focusedProvenance.state === "unavailable"
                      && !sharedState.provenancePending,
                      "a malformed PID was forwarded to the resolver");
            }

            focus(901, "looking-glass-client", "0x11");
            sharedState.applyProvenancePayload("not json");
            check(sharedState.focusedProvenance.state === "unavailable",
                  "a malformed answer did not invalidate provenance");
            answer(real.dev);
            check(sharedState.focusedProvenance.state === "unavailable",
                  "a second answer replaced a rejected answer");

            // A -> B -> A: a late answer for A never lands on B, and A needs
            // a fresh answer when it comes back.
            focus(901, "looking-glass-client", "0x11");
            const oldDev = sharedState.provenanceRequest;
            focus(910, "foot", "0x10");
            const footRequest = sharedState.provenanceRequest;
            answer(real.dev, oldDev);
            check(sharedState.focusedProvenance.state === "resolving"
                  && sharedState.focusedMachine.kind === "unknown",
                  "a late DEV answer landed on the Foot window");
            answer(real.windows.foot);
            answer(real.dev, oldDev);
            unverified("unregistered-window", "Foot after a late DEV answer");
            focus(901, "looking-glass-client", "0x11");
            answer(real.windows.foot, footRequest);
            check(sharedState.focusedProvenance.state === "resolving"
                  && badge.kind === "unknown",
                  "the Foot answer was reused for the Looking Glass window");
            answer(real.dev);
            check(sharedState.focusedProvenance.identity === "dev",
                  "returning to the guest did not resolve it again");

            // A resolver restart while an unverified window has focus.
            focus(910, "foot", "0x10");
            answer(real.windows.foot);
            sharedState.provenanceStopped();
            check(sharedState.focusedProvenance.state === "unavailable"
                  && badge.kind === "unknown" && !badge.resolved,
                  "a stopped resolver left an identity on the Foot window");
            focus(910, "foot", "0x10");
            answer(real.windows.foot);
            unverified("unregistered-window", "Foot after a resolver restart");

            // A window nobody registered whose transport the resolver proved
            // reaches one Machine takes its network, and is re-asked while it
            // keeps focus: the shown answer stays until the fresh one lands.
            const detected = forgedFrom(real.dev, v => {
                v.pid = 910; v.surface_class = "detected-guest";
                v.reason = "detected-transport-resolved"; v.surface_kind = "ssh";
                v.domain = "sid"; v.machines = ["sid"]; });
            focus(910, "foot", "0x10");
            check(sharedState.provenanceRefreshMs === 0,
                  "a surface still resolving was scheduled for refresh");
            answer(detected);
            check(sharedState.focusedProvenance.state === "resolved"
                  && sharedState.focusedProvenance.identity === "dev"
                  && sharedState.focusedProvenance.domain === "sid"
                  && sharedState.focusedProvenance.source === "host-owned-vm-spec"
                  && sharedState.focusedMachine.kind === "machine"
                  && badge.identity === "dev",
                  "a detected SSH window did not present its Machine's network");
            check(sharedState.provenanceRefreshMs === 2000
                  && sharedState.provenanceRefreshDetectedMs === 2000,
                  "a detected window is not re-asked every 2 s");
            const beforeRefresh = sharedState.provenanceRequest;
            check(sharedState.refreshProvenance() === true
                  && sharedState.provenanceRequest === beforeRefresh + 1
                  && sharedState.provenancePending
                  && JSON.parse(sharedState.provenanceRequestLine).surface.pid === 910,
                  "the refresh did not re-ask about the focused surface");
            check(sharedState.focusedProvenance.identity === "dev"
                  && sharedState.focusedProvenance.state === "resolved",
                  "a refresh dropped the shown answer before the fresh one");
            check(sharedState.refreshProvenance() === false
                  && sharedState.provenanceRequest === beforeRefresh + 1,
                  "a second refresh overlapped an outstanding one");
            // The session ended: the fresh answer no longer names the Machine.
            answer(real.windows.foot);
            unverified("unregistered-window", "Foot after its ssh session ended");
            check(sharedState.provenanceRefreshMs === 3000
                  && sharedState.provenanceRefreshUnverifiedMs === 3000,
                  "a window nobody registered is not re-asked every 3 s");
            check(sharedState.provenanceRefreshDelayMs === 3000,
                  "a window nobody registered waits " + sharedState.provenanceRefreshDelayMs
                  + " ms after its answer");
            // A scan spoiled by a starting or ending process is repeated at
            // the Host pace; any other refusal keeps the 3 s period.
            const refusals = [["process-tree-changed", 500], ["descriptors-unreadable", 500],
                              ["host-processes-unsettled", 500],
                              ["descendant-not-inspectable", 3000],
                              ["other-process-unreadable", 3000],
                              ["ssh-peer-unproven", 3000], ["unattributable-session", 3000],
                              ["pipe-peer-unproven", 3000], ["host-evidence-stale", 3000]];
            for (let index = 0; index < refusals.length; index++) {
                sharedState.refreshProvenance();
                answer(forgedFrom(real.windows.foot, v => {
                    v.transport_refusal = refusals[index][0]; }));
                unverified("unregistered-window", "Foot refused for " + refusals[index][0]);
                check(sharedState.provenanceRefreshMs === refusals[index][1],
                      "a window refused for " + refusals[index][0] + " is re-asked every "
                      + sharedState.provenanceRefreshMs + " ms");
            }
            // A window that was Host a moment ago and whose session is still
            // starting or connecting keeps the Host pace for a named time,
            // also when a new title makes the compositor report it again.
            function refused(code) {
                answer(forgedFrom(real.windows.foot, v => {
                    v.pid = 920; v.transport_refusal = code; }));
                check(sharedState.focusedProvenance.state === "unresolved",
                      "a connecting window was presented");
                return sharedState.provenanceRefreshMs;
            }
            focusWayland(920, "foot", "0x20");
            // A Host window is due half a second after its request, whatever
            // its answer took, but never without a pause.
            for (const took of [[0, 500], [350, 150], [900, 100]]) {
                sharedState.refreshProvenance();
                sharedState.provenanceAskedAt = Date.now() - took[0];
                answer(real.host);
                check(Math.abs(sharedState.provenanceRefreshDelayMs - took[1]) <= 40,
                      "a Host window answered in " + took[0] + " ms is asked again "
                      + sharedState.provenanceRefreshDelayMs + " ms later");
            }
            sharedState.refreshProvenance();
            check(refused("ssh-peer-unproven") === 500 && sharedState.provenanceFixtureConnecting
                  && sharedState.provenanceConnectingMs === 10000,
                  "a connecting session after Host is not re-asked every 500 ms");
            sharedState.refreshProvenance();
            check(refused("destination-unmatched") === 3000,
                  "a lasting refusal after Host is re-asked at the Host pace");
            focusWayland(920, "foot", "0x20");
            check(refused("unattributable-session") === 500,
                  "the same window reported again lost the Host pace");
            sharedState.provenanceConnectingExpired();
            check(sharedState.provenanceRefreshMs === 3000,
                  "a session that never connects keeps the Host pace");
            sharedState.refreshProvenance();
            answer(real.host);
            focusWayland(920, "foot", "0x21");
            check(refused("ssh-peer-unproven") === 3000,
                  "a window that was never Host got the Host pace");
            focus(910, "foot", "0x10");
            answer(real.windows.foot);
            check(sharedState.refreshProvenance() === true,
                  "a window nobody registered was not re-asked");
            answer(detected);
            check(sharedState.focusedProvenance.identity === "dev",
                  "a session started in a plain terminal was not picked up");
            // A refresh answer that fails validation stops the polling.
            check(sharedState.refreshProvenance() === true, "the detected window was not re-asked");
            answer(forgedFrom(detected, v => { v.surface_kind = "guest"; }));
            check(sharedState.focusedProvenance.state === "unavailable"
                  && sharedState.provenanceRefreshMs === 0
                  && sharedState.refreshProvenance() === false,
                  "a rejected refresh answer kept the window polled");
            // A refresh in flight never lands on the window focused next.
            focus(910, "foot", "0x10");
            answer(detected);
            sharedState.refreshProvenance();
            const staleRefresh = sharedState.provenanceRequest;
            focus(902, "looking-glass-client", "0x12");
            answer(detected, staleRefresh);
            check(sharedState.focusedProvenance.state === "resolving"
                  && sharedState.focusedProvenance.identity === "",
                  "a refresh answer landed on the next window");
            answer(real.unresolved);
            check(sharedState.provenanceRefreshMs === 3000,
                  "an unregistered managed-looking window is not re-asked");
            // Each class keeps its own reason and transport kinds.
            const crossed = [
                forgedFrom(detected, v => { v.reason = "managed-surface-resolved"; }),
                forgedFrom(real.dev, v => { v.reason = "detected-transport-resolved"; }),
                forgedFrom(real.dev, v => { v.surface_kind = "serial-console"; }),
                forgedFrom(detected, v => { v.trust_source = "detected"; }),
                forgedFrom(detected, v => { v.network_profile = "lab"; }),
                forgedFrom(real.windows.foot, v => { v.reason = "detected-transport-resolved"; })
            ];
            for (let index = 0; index < crossed.length; index++) {
                focus(910, "foot", "0x10");
                answer(crossed[index]);
                check(sharedState.focusedProvenance.state === "unavailable"
                      && sharedState.focusedProvenance.identity === ""
                      && sharedState.provenanceRefreshMs === 0,
                      "a crossed detected answer was presented (case " + index + ")");
            }
            focus(910, "foot", "0x10");
            answer(forgedFrom(detected, v => { v.surface_kind = "serial-console"; }));
            check(sharedState.focusedProvenance.identity === "dev",
                  "a detected serial console was refused");
            // Never polled: a registered managed surface and the empty desktop.
            focus(901, "looking-glass-client", "0x11");
            answer(real.dev);
            check(sharedState.provenanceRefreshMs === 0
                  && sharedState.refreshProvenance() === false,
                  "a registered managed surface was polled");
            focus(null, "", "");
            answer(real.desktop);
            check(sharedState.provenanceRefreshMs === 0,
                  "the empty desktop was polled");

            // A failed focus source makes provenance unavailable.
            sharedState.applyFocusPayload("not json");
            check(sharedState.focusedProvenance.state === "unavailable"
                  && sharedState.focusedProvenance.reasonCode
                     === "focus-unavailable",
                  "provenance outlived its focus source");

            focus(902, "looking-glass-client", "0x12");
            answer(real.unresolved);
            sharedSurfaces.openWorkspacePage("diagnostics", "session");
            check(sharedSurfaces.subpage === "session",
                  "Diagnostics did not open on Session");
"""

TRUST_PROVIDER_PATH = """
            // Real backend payloads (see backend_trust_payloads): a read
            // failure must never become an affirmative "unclaimed", and must
            // never erase the previously observed restriction.
            const payloads = @@TRUST_PAYLOADS@@;
            sharedSurfaces.openWorkspacePage("diagnostics", "isolation");
            const claimText = window.find(workspaceSurface, "boot-claim-text");
            const badge = window.find(rail, "gpu-badge");
            sharedState.applyGpuPayload(JSON.stringify(
                { known: true, owner: "", bound: true }));

            sharedState.applyTrustPayload(payloads.dev);
            check(sharedState.trustClaimState === "ok"
                  && sharedState.trustClaim.identity === "dev"
                  && sharedState.trustClaim.level === 2,
                  "a valid backend DEV/2 claim was not accepted");

            for (const failure of ["permission", "io", "malformed"]) {
                sharedState.applyTrustPayload(payloads[failure]);
                check(sharedState.trustClaimState === "unavailable",
                      "a backend read failure looked healthy: " + failure);
                check(sharedState.trustClaim.claimed
                      && sharedState.trustClaim.identity === "dev"
                      && sharedState.trustClaim.level === 2,
                      "a backend read failure erased the observed claim: " + failure);
                check(claimText.text.indexOf("No claim this boot") < 0
                      && claimText.text.indexOf("last seen") >= 0,
                      "a backend read failure rendered as: " + claimText.text);
                check(badge.visible && badge.stateText.indexOf("last seen") >= 0,
                      "the rail hid a backend read failure: " + failure);

                // Recovery accepts the next valid observation.
                sharedState.applyTrustPayload(payloads.dev);
                check(sharedState.trustClaimState === "ok"
                      && claimText.text === "· rung 2 until reboot",
                      "recovery after a read failure was not accepted: " + failure);
            }

            // A genuine absence is still reported as unclaimed.
            sharedState.applyTrustPayload(payloads.absent);
            check(sharedState.trustClaimState === "ok"
                  && !sharedState.trustClaim.claimed
                  && claimText.text === "No claim this boot",
                  "a genuine unclaimed observation was hidden");

            // A failure after a genuine unclaimed reading is unknown, and
            // invents neither a claim nor a GPU owner.
            sharedState.applyTrustPayload(payloads.io);
            check(!sharedState.trustClaim.claimed
                  && claimText.text.indexOf("Unknown") === 0,
                  "a read failure after unclaimed was not shown as unknown");
            check(sharedState.gpuOwnership.known
                  && sharedState.gpuOwnership.owner === "",
                  "a trust read failure changed GPU ownership");

            // A passthrough holder outside the GPU policy replaces the
            // recorded rung: the GPU state is unknown until a reboot.
            sharedState.applyTrustPayload(payloads.dev);
            sharedState.applyTrustPayload(payloads.outside);
            check(sharedState.trustClaimState === "ok"
                  && !sharedState.trustClaim.claimed
                  && sharedState.trustClaim.outsidePolicy === true
                  && sharedState.trustClaim.level === -1,
                  "an outside-policy holder kept the recorded rung");
            check(claimText.text === "Unknown, reboot to reset",
                  "an outside-policy holder rendered as: " + claimText.text);
            check(badge.visible && badge.stateText === "Unknown, reboot to reset",
                  "the rail hid an outside-policy holder: " + badge.stateText);

            // The outside domain is usually the GPU's current owner: the rail
            // then names it and still carries the reboot instruction.
            sharedState.applyGpuPayload(JSON.stringify(
                { known: true, owner: "rogue-tmp", bound: true }));
            const qualifier = window.find(badge, "gpu-badge-claim-qualifier");
            check(badge.visible && badge.stateText === "rogue-tmp",
                  "the rail did not name the outside holder: " + badge.stateText);
            check(qualifier !== null && qualifier.visible
                  && qualifier.text.indexOf("Unknown, reboot to reset") >= 0,
                  "the rail dropped the reboot instruction for a named holder: "
                  + (qualifier === null ? "no qualifier" : qualifier.text));
            sharedState.applyGpuPayload(JSON.stringify(
                { known: true, owner: "", bound: true }));
            sharedState.applyTrustPayload(payloads.io);
            check(!sharedState.trustClaim.claimed
                  && claimText.text.indexOf("rung") < 0,
                  "a read failure after outside-policy restored a rung");
"""


LONG_TARGET = "x" * 255
# A Machine name too long for one line of a question, as one word.
LONG_NAME = "m" + "0123456789" * 12

LONG_CONFIRM = """
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "@@LONG@@", targetName: "@@LONG@@",
                title: "Force stop this machine?",
                consequence: "Force stop cuts power to the guest without "
                    + "asking it to shut down. Unsaved guest data is lost, "
                    + "and its devices may need to be attached again.",
                confirmLabel: "Force stop", requiresName: true, generation: -1
            });
            const footer = window.find(workspaceSurface, "confirmation-footer");
            const confirm = window.find(workspaceSurface, "confirmation-confirm");
            check(footer !== null && footer.visible, "the dialog footer is missing");
            const point = footer.mapToItem(window.contentItem, 0, 0);
            check(point.y >= 0 && point.y + footer.height <= window.height,
                  "the dialog buttons fell outside a short window");
            check(point.x + footer.width <= window.width,
                  "the dialog buttons fell past the right edge");
            check(confirm !== null && confirm.width > 0,
                  "the confirm button collapsed");
""".replace("@@LONG@@", LONG_TARGET)


# Presentation scenarios: each one leaves a surface open so the optional
# screenshot output shows the state an operator would actually see.
CONTROL_CENTER = """
            sharedState.applyKeyboardLayout("it");
            sharedState.applyThemeName("trust-model");
            sharedState.applyWallpaperMode("product");
            sharedSurfaces.openWorkspacePage("controls", "session");
            check(sharedSurfaces.subpage === "session",
                  "the Control Center did not open on Session");
"""

# The controller alone reads the saved wallpaper choice; the shell asks it.
WORKSPACE_SOURCE = r"""
            const watcher = sharedState.workspaceFixtureProcess;
            const restart = sharedState.workspaceFixtureRestart;
            const snapshot = JSON.stringify({active: 3, output: "eDP-1", occupied: [3], urgent: []});
            function at(shift) {
                sharedState.wallFixtureShift = shift;
                sharedState.observationNow = sharedState.clockNow();
            }
            check(watcher.running && JSON.stringify(watcher.command)
                  === JSON.stringify([sharedState.compositorAdapter, "workspace-watch"]),
                  "the workspace watcher does not run from the start");
            watcher.stdout.read(snapshot);
            const seen = sharedState.workspaceObservedAt;
            check(sharedState.workspaceSourceState === "ok" && seen > 0, "a snapshot is not an observation");

            // The adapter gives no snapshot for an answer it cannot read: it ends.
            at(10000);
            watcher.running = false;
            check(sharedState.workspaceSourceState === "unavailable",
                  "a watcher that ended left the workspace source healthy");
            check(sharedState.workspaceObservedAt === seen, "the end of the watcher counted as an observation");
            check(restart.running && restart.interval === 2000, "the watcher is not started again");

            // Starting again proves nothing yet, and neither does half a line.
            at(20000);
            restart.triggered();
            check(watcher.running, "the watcher did not start again");
            check(sharedState.workspaceSourceState === "unavailable" && sharedState.workspaceObservedAt === seen,
                  "a new watcher counted as an observation");
            watcher.stdout.read("{");
            check(sharedState.workspaceSourceState === "unavailable" && sharedState.workspaceObservedAt === seen,
                  "a broken line counted as an observation");
            watcher.stdout.read(snapshot);
            check(sharedState.workspaceSourceState === "ok" && sharedState.workspaceObservedAt >= seen + 20000,
                  "a snapshot after the restart did not recover the source");
"""

# What the shell's state knows about the Guardian's desktop (ADR 0078). No
# surface reads it yet. The scenarios answer the telemetry poll and the
# workspace watcher by hand.
GUARDIAN_FIXTURE = r"""
            const watcher = sharedState.workspaceFixtureProcess;
            const restart = sharedState.workspaceFixtureRestart;
            const telemetry = sharedState.telemetryFixtureProcess;
            const polls = () => telemetry.launches.length;
            const answer = reading => telemetry.complete(JSON.stringify(reading), 0);
            const poll = reading => {
                sharedState.refreshTelemetry();
                answer(reading);
            };
            const snapshot = (slot, output, named) => watcher.stdout.read(JSON.stringify(
                {active: slot, output: output, occupied: [], urgent: [], guardian_output: named}));
            const fresh = (declared, observedAt) => sharedState.sourceState(declared, observedAt) === "ok";
            const done = () => Qt.exit(window.firstFailure < 0 ? 0 : @@BASE@@ + window.firstFailure);
            function at(shift) {
                sharedState.wallFixtureShift = shift;
                sharedState.observationNow = sharedState.clockNow();
            }
"""

# Nothing sets the motion setting yet, so this is the shell as it is installed.
GUARDIAN_OFF = GUARDIAN_FIXTURE + r"""
            check(sharedState.guardianMode === "", "the harness sets a motion setting by itself");
            check(watcher.stdinEnabled === false, "the watcher's standard input is open with no motion setting");
            sharedState.applyWallpaperMode("product");
            check(sharedState.focusedOutput === "eDP-1" && sharedState.wallpaperState.value === "product"
                  && !sharedState.reducedMotion && !sharedState.guardianGpuObserved,
                  "the fixture is not a desktop whose wallpaper could move");
            sharedState.refreshGuardianRenderer();
            check(polls() === 0, "the renderer was asked for with no motion setting");

            // Only the two reviewed settings move anything.
            for (const mode of ["off", "banana", "SUBTLE", "subtle ", " full", "subtle\n", "1", "true"]) {
                sharedState.guardianMode = mode;
                sharedState.refreshGuardianRenderer();
                check(!watcher.stdinEnabled && polls() === 0,
                      "a setting that is not subtle or full opened standard input or asked for the renderer: "
                      + JSON.stringify(mode));
            }
            for (const mode of ["subtle", "full"]) {
                sharedState.guardianMode = mode;
                check(watcher.stdinEnabled, "a moving setting left standard input closed: " + mode);
            }
            sharedState.guardianMode = "";
            check(!watcher.stdinEnabled, "standard input stayed open after the setting went");

            // Quickshell 0.3.1 writes to a process whose standard input was
            // never enabled, so the shell's own rule has to refuse. Answers
            // that an adapter and a bridge without the setting never give
            // still name no output and ask nothing.
            snapshot(2, "eDP-1", "eDP-1");
            poll({guardian_gpu: true});
            check(polls() === 1 && sharedState.guardianGpuObserved
                  && sharedState.workspacePayload.guardian_output === "eDP-1"
                  && fresh(sharedState.telemetrySourceState, sharedState.telemetryObservedAt)
                  && fresh(sharedState.workspaceSourceState, sharedState.workspaceObservedAt),
                  "the fixture's answers were not taken");
            check(sharedState.guardianOutput === "", "an output was named with no motion setting");
            check(sharedState.requestGuardian(true) === 0 && sharedState.requestGuardian(false) === 0
                  && watcher.written.length === 0 && sharedState.guardianSequence === 0,
                  "a request was written with no motion setting");

            // A new focused output starts nothing either, and the ordinary
            // poll goes on as before.
            snapshot(3, "HDMI-A-1", "HDMI-A-1");
            settleTimer.callback = function() {
                check(polls() === 1 && !telemetry.running,
                      "a new focused output asked for the renderer with no motion setting");
                sharedState.refreshSlowMetrics();
                check(polls() === 2 && telemetry.running, "the ordinary telemetry poll no longer starts");
                check(JSON.stringify(telemetry.launches[1])
                      === JSON.stringify([sharedState.telemetryBridge, "snapshot"]),
                      "the telemetry poll runs another command");
                done();
            };
            settleTimer.restart();
            return;
"""

GUARDIAN_RENDERER = GUARDIAN_FIXTURE + r"""
            sharedState.guardianMode = "subtle";
            sharedState.applyWallpaperMode("product");
            snapshot(2, "eDP-1", "eDP-1");
            check(sharedState.focusedOutput === "eDP-1" && polls() === 0,
                  "the fixture does not start on a quiet eDP-1");

            // The renderer must have been verified by a poll.
            check(sharedState.guardianOutput === "", "an output was named before any renderer answer");
            for (const reading of [{}, {guardian_gpu: "true"}, {guardian_gpu: 1}, {guardian_gpu: null},
                                   {guardian_gpu: false}]) {
                poll(reading);
                check(sharedState.guardianOutput === "",
                      "an output was named without a verified renderer: " + JSON.stringify(reading));
            }
            sharedState.applyTelemetryPayload(JSON.stringify({guardian_gpu: true}));
            check(sharedState.guardianOutput === "", "an answer that belongs to no poll verified the renderer");
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "eDP-1", "a verified renderer on the adapter's output was not named");

            // An answer that no longer verifies the renderer takes the output
            // away at once, on the same output, and no request is written.
            for (const reading of [{guardian_gpu: false}, {}, {guardian_gpu: "true"}]) {
                poll({guardian_gpu: true});
                const asked = sharedState.requestGuardian(false);
                const written = watcher.written.length;
                check(sharedState.guardianGpuObserved && sharedState.guardianOutput === "eDP-1" && asked > 0,
                      "the fixture's renderer was not verified again");
                poll(reading);
                check(!sharedState.guardianGpuObserved && sharedState.guardianOutput === ""
                      && sharedState.requestGuardian(true) === 0 && watcher.written.length === written,
                      "a renderer that is no longer verified kept its output or wrote a request: "
                      + JSON.stringify(reading));
            }
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "eDP-1", "a renderer verified again did not name the output");

            // The adapter must name the focused output, as a string.
            for (const named of ["", "HDMI-A-1", "edp-1", "eDP-1 "]) {
                snapshot(2, "eDP-1", named);
                check(sharedState.guardianOutput === "" && sharedState.workspacePayload.guardian_output === named,
                      "an output the adapter did not name was named: " + JSON.stringify(named));
            }
            for (const named of [undefined, null, true, 1, ["eDP-1"], {"output": "eDP-1"}]) {
                snapshot(2, "eDP-1", named);
                check(sharedState.guardianOutput === "" && sharedState.workspacePayload.guardian_output === "",
                      "an answer of the adapter that is not a string was kept: " + JSON.stringify(named));
            }
            snapshot(2, "eDP-1", "eDP-1");
            check(sharedState.guardianOutput === "eDP-1", "the same output read again lost its renderer");

            // Both readings must be fresh, each by itself.
            at(100000);
            snapshot(2, "eDP-1", "eDP-1");
            check(sharedState.guardianGpuObserved
                  && fresh(sharedState.workspaceSourceState, sharedState.workspaceObservedAt),
                  "the fixture's workspace reading is not the fresh one");
            check(sharedState.guardianOutput === "", "an output was named on old telemetry");
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "eDP-1", "fresh telemetry did not name the output again");
            at(200000);
            poll({guardian_gpu: true});
            check(sharedState.guardianGpuObserved
                  && fresh(sharedState.telemetrySourceState, sharedState.telemetryObservedAt),
                  "the fixture's telemetry is not the fresh one");
            check(sharedState.guardianOutput === "", "an output was named on an old workspace reading");
            snapshot(2, "eDP-1", "eDP-1");
            check(sharedState.guardianOutput === "eDP-1", "a fresh workspace reading did not name the output again");
            sharedState.refreshTelemetry();
            telemetry.complete("not json", 0);
            check(sharedState.guardianOutput === "", "an output was named after telemetry could not be read");
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "eDP-1", "telemetry that came back did not name the output again");

            // A renderer answer belongs to the output its poll started on.
            sharedState.refreshTelemetry();
            const started = telemetry.generation;
            const running = polls();
            check(telemetry.running && started === sharedState.guardianGeneration,
                  "a poll does not take the generation it starts in");
            snapshot(3, "HDMI-A-1", "HDMI-A-1");
            check(sharedState.guardianGeneration !== started && !sharedState.guardianGpuObserved
                  && sharedState.guardianOutput === "", "the renderer seen on one output was used on another");
            sharedState.refreshTelemetry();
            sharedState.refreshGuardianRenderer();
            sharedState.refreshSlowMetrics();
            check(polls() === running && telemetry.running && telemetry.generation === started,
                  "a running poll took the new generation, or another started beside it");
            check(sharedState.temperatureObserved.text !== "71\u00b0C" && !sharedState.audioLevelObserved.known,
                  "the fixture already holds the readings of the late answer");
            answer({guardian_gpu: true,
                    temperature: {"text": "71\u00b0C", "class": "", "detail": "cpu"},
                    audio: {"text": "35%", "class": "", "detail": "default sink",
                            "percent": 35, "muted": false, "maximum": 125}});
            check(sharedState.guardianOutput === "" && !sharedState.guardianGpuObserved,
                  "an answer started before the output changed was used after it");
            check(fresh(sharedState.telemetrySourceState, sharedState.telemetryObservedAt)
                  && sharedState.temperatureObserved.text === "71\u00b0C"
                  && sharedState.audioLevelObserved.known && sharedState.audioLevelObserved.percent === 35,
                  "the rest of that answer was thrown away with its renderer");
            poll({guardian_gpu: false});
            check(sharedState.guardianOutput === "", "a fresh answer that is not the integrated graphics named the output");
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "HDMI-A-1", "a fresh verified renderer did not name the new output");

            // The ordinary poll carries the generation too.
            snapshot(4, "DP-2", "DP-2");
            sharedState.refreshSlowMetrics();
            check(polls() === running + 3 && telemetry.running
                  && telemetry.generation === sharedState.guardianGeneration,
                  "the ordinary poll does not carry the generation");
            answer({guardian_gpu: true});
            check(sharedState.guardianOutput === "DP-2", "the ordinary poll cannot verify the renderer");

            // The renderer is asked for only where the wallpaper could move.
            const asks = () => {
                const before = polls();
                sharedState.refreshGuardianRenderer();
                if (polls() === before)
                    return false;
                answer({});
                return true;
            };
            check(!asks(), "a verified renderer was asked for again");
            poll({});
            check(asks(), "the renderer of a product wallpaper that may move was not asked for");
            sharedState.guardianMode = "full";
            check(asks(), "the renderer was not asked for with the full setting");
            sharedState.reducedMotion = true;
            check(!asks(), "the renderer was asked for under reduced motion");
            sharedState.reducedMotion = false;
            for (const mode of ["personal", "public", "banana"]) {
                sharedState.applyWallpaperMode(mode);
                check(!asks(), "the renderer was asked for behind another wallpaper: " + mode);
            }
            sharedState.applyWallpaperMode("product");
            sharedState.guardianMode = "off";
            check(!asks(), "the renderer was asked for with the setting off");
            sharedState.guardianMode = "subtle";
            watcher.running = false;
            check(sharedState.focusedOutput === "" && !asks(), "the renderer was asked for with no focused output");
            restart.triggered();
            snapshot(4, "DP-2", "DP-2");
            check(asks(), "the renderer was not asked for after the watcher came back");

            // A poll that never returns is still ended.
            sharedState.refreshTelemetry();
            sharedState.wallFixtureShift += sharedState.pollTimeoutMs - 5000;
            sharedState.refreshTelemetry();
            check(telemetry.running, "a telemetry poll was ended before its time limit");
            sharedState.wallFixtureShift += 5001;
            const limited = polls();
            sharedState.refreshTelemetry();
            check(!telemetry.running && polls() === limited, "a telemetry poll that never returns was not ended");
            answer({});
            at(sharedState.wallFixtureShift);
            snapshot(2, "eDP-1", "eDP-1");
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "eDP-1", "the fixture did not come back to a verified eDP-1");

            // What was left for the end of the turn runs first; then a new
            // focused output asks for its renderer by itself.
            settleTimer.callback = function() {
                const quiet = polls();
                check(!telemetry.running, "a verified desktop asked for its renderer again");
                snapshot(5, "HDMI-A-1", "HDMI-A-1");
                settleTimer.callback = function() {
                    check(polls() === quiet + 1 && telemetry.running
                          && telemetry.generation === sharedState.guardianGeneration,
                          "a new focused output did not ask for its renderer");
                    // The output changes again during that poll.
                    snapshot(6, "eDP-1", "eDP-1");
                    settleTimer.callback = function() {
                        check(polls() === quiet + 1 && telemetry.generation !== sharedState.guardianGeneration,
                              "a poll started beside the running one, or the running one took the new generation");
                        answer({guardian_gpu: true});
                        check(sharedState.guardianOutput === "", "the answer of the outdated poll was used");
                        settleTimer.callback = function() {
                            check(polls() === quiet + 2 && telemetry.running
                                  && telemetry.generation === sharedState.guardianGeneration,
                                  "the end of an outdated poll did not ask again");
                            answer({guardian_gpu: true});
                            check(sharedState.guardianOutput === "eDP-1", "the poll asked again did not verify the renderer");
                            settleTimer.callback = function() {
                                check(polls() === quiet + 2 && !telemetry.running,
                                      "the end of a current poll asked again");
                                done();
                            };
                            settleTimer.restart();
                        };
                        settleTimer.restart();
                    };
                    settleTimer.restart();
                };
                settleTimer.restart();
            };
            settleTimer.restart();
            return;
"""

GUARDIAN_DESKTOP = GUARDIAN_FIXTURE + r"""
            const verify = (slot, output) => {
                snapshot(slot, output, output);
                poll({guardian_gpu: true});
            };
            const lines = () => watcher.written;
            const last = () => lines()[lines().length - 1];
            const refused = () => {
                const before = lines().length;
                const number = sharedState.guardianSequence;
                return sharedState.requestGuardian(true) === 0 && lines().length === before
                    && sharedState.guardianSequence === number;
            };
            // The line the adapter's observer reads; any other ends it.
            const accepted = /^[1-9][0-9]{0,9} [A-Za-z0-9._-]{1,64} [1-9] [01]\n$/;
            sharedState.guardianMode = "subtle";
            sharedState.applyWallpaperMode("product");
            check(watcher.stdinEnabled && lines().length === 0, "the watcher cannot be asked with the subtle setting");

            // A request names a verified output and a managed slot.
            check(refused(), "a request was written before the output was verified");
            verify(2, "eDP-1");
            check(sharedState.guardianOutput === "eDP-1", "the fixture's output was not verified");
            check(sharedState.requestGuardian(true) === 1 && sharedState.requestGuardian(false) === 2
                  && sharedState.requestGuardian() === 3, "requests are not numbered from 1");
            check(JSON.stringify(lines()) === JSON.stringify(["1 eDP-1 2 1\n", "2 eDP-1 2 0\n", "3 eDP-1 2 0\n"]),
                  "the request lines are not the adapter's: " + JSON.stringify(lines()));
            sharedState.guardianSequence = 2147483646;
            check(sharedState.requestGuardian(true) === 2147483647 && last() === "2147483647 eDP-1 2 1\n"
                  && sharedState.requestGuardian(true) === 1 && last() === "1 eDP-1 2 1\n",
                  "the request number does not go from 2147483647 back to 1");
            for (let slot = 1; slot <= 9; slot++) {
                snapshot(slot, "eDP-1", "eDP-1");
                const number = sharedState.requestGuardian(false);
                check(number === slot + 1 && last() === number + " eDP-1 " + slot + " 0\n",
                      "a managed slot was not asked for: " + slot);
            }
            for (const slot of [0, 10, -1, 1.5, 100]) {
                snapshot(slot, "eDP-1", "eDP-1");
                check(sharedState.guardianOutput === "eDP-1" && refused(),
                      "a request was written for a workspace outside 1 to 9: " + slot);
            }
            for (const name of ["eDP 1", "eDP-1\n", "eDP-1\n9 eDP-1 1 1", "eDP/1", "eDP-1;", "\u00e9DP-1",
                                "a".repeat(65)]) {
                verify(2, name);
                check(sharedState.guardianOutput === name && refused(),
                      "a request was written for an output that is not a plain connector name: "
                      + JSON.stringify(name));
            }
            for (const name of ["a".repeat(64), "DP-1.2_b"]) {
                verify(2, name);
                const number = sharedState.requestGuardian(true);
                check(number > 0 && last() === number + " " + name + " 2 1\n",
                      "a plain connector name was refused: " + name);
            }
            check(lines().length === 16 && lines().every(line => accepted.test(line)),
                  "a written line is not one the adapter reads: " + JSON.stringify(lines()));

            // Each refusal by itself: here only the watcher's own state says
            // that nobody would read the line.
            verify(2, "eDP-1");
            watcher.running = false;
            sharedState.workspaceSourceState = "ok";
            poll({guardian_gpu: true});
            check(sharedState.guardianOutput === "eDP-1" && refused(),
                  "a request was written to a watcher that is not running");
            restart.triggered();
            verify(2, "eDP-1");
            check(watcher.running && sharedState.requestGuardian(false) > 0 && lines().length === 17,
                  "the watcher that started again cannot be asked");

            // The full setting names the output and asks as the subtle one does.
            sharedState.guardianMode = "full";
            verify(2, "eDP-1");
            const full = sharedState.requestGuardian(true);
            check(watcher.stdinEnabled && sharedState.guardianOutput === "eDP-1" && full > 0
                  && lines().length === 18 && last() === full + " eDP-1 2 1\n",
                  "the full setting names no output or cannot ask");
            sharedState.guardianMode = "subtle";
            check(sharedState.guardianOutput === "eDP-1", "the subtle setting lost the output the full one had");

            // The adapter's answer goes to whoever asked, and is not a
            // reading of the workspaces.
            const samples = [];
            sharedState.guardianSample.connect((request, observation) => samples.push([request, observation]));
            const seen = sharedState.workspaceObservedAt;
            at(10000);
            watcher.stdout.read('{"guardian_request":7,"observation":{}}');
            check(samples.length === 1 && samples[0][0] === 7 && JSON.stringify(samples[0][1]) === "{}",
                  "an observation line did not reach whoever asked");
            check(sharedState.workspaceSourceState === "ok" && sharedState.workspaceObservedAt === seen
                  && sharedState.workspacePayload.active === 2,
                  "an observation line renewed or ended the workspace reading");
            watcher.stdout.read(JSON.stringify({guardian_request: 8, observation: {output: "eDP-1", x: 3, y: -4},
                                                active: 5, output: "HDMI-A-1", occupied: [5], urgent: []}));
            check(samples.length === 2 && samples[1][0] === 8 && samples[1][1].output === "eDP-1"
                  && samples[1][1].x === 3 && samples[1][1].y === -4, "an observation lost its number or its content");
            check(sharedState.workspaceObservedAt === seen && sharedState.workspacePayload.active === 2
                  && sharedState.focusedOutput === "eDP-1", "an observation line was read as a workspace snapshot");
            snapshot(2, "eDP-1", "eDP-1");
            check(sharedState.workspaceSourceState === "ok" && sharedState.workspaceObservedAt >= seen + 10000
                  && samples.length === 2, "a snapshot line no longer renews the workspace reading");
            for (const request of ["7", 7.5, null, true, [7]]) {
                snapshot(2, "eDP-1", "eDP-1");
                watcher.stdout.read(JSON.stringify({guardian_request: request, observation: {}}));
                check(samples.length === 2 && sharedState.workspaceSourceState === "unavailable",
                      "a line without a whole request number was taken for an observation: "
                      + JSON.stringify(request));
            }
            snapshot(2, "eDP-1", "eDP-1");

            // The desktop is bare only on a fresh focus answer with no window
            // and no fullscreen.
            const focus = reading => sharedState.applyFocusPayload(JSON.stringify(reading));
            const bare = {pid: null, app_id: "", window_id: "", fullscreen: false, xwayland: false};
            check(!sharedState.guardianDesktopExposed, "the desktop was bare before the compositor said so");
            focus(bare);
            check(sharedState.guardianDesktopExposed, "a fresh focus answer with no window is not a bare desktop");
            // An answer that does not say whether a surface is fullscreen is
            // still a focus answer, but it rules nothing out.
            focus({pid: null, app_id: "", window_id: "", xwayland: false});
            check(sharedState.focusSourceState === "ok" && sharedState.focusPayload.fullscreen === false
                  && fresh(sharedState.focusSourceState, sharedState.focusObservedAt),
                  "a focus answer without the fullscreen member is no longer read");
            check(!sharedState.guardianDesktopExposed,
                  "a focus answer that does not say whether a surface is fullscreen left the desktop bare");
            focus(bare);
            check(sharedState.guardianDesktopExposed, "the compositor's word that nothing is fullscreen was not taken");
            for (const covered of [{pid: 4242}, {app_id: "foot"}, {window_id: "0x1"}, {fullscreen: true},
                                   {pid: 4242, app_id: "foot", window_id: "0x1"}]) {
                focus(bare);
                focus(Object.assign({}, bare, covered));
                check(!sharedState.guardianDesktopExposed,
                      "a desktop with a window or a fullscreen surface is bare: " + JSON.stringify(covered));
            }
            focus(bare);
            sharedState.applyFocusPayload("{");
            check(!sharedState.guardianDesktopExposed, "a focus answer that could not be read left the desktop bare");
            focus(bare);
            sharedState.observationNow = sharedState.focusObservedAt + 90000;
            check(sharedState.guardianDesktopExposed, "a focus answer was old before its time");
            sharedState.observationNow = sharedState.focusObservedAt + 90001;
            check(!sharedState.guardianDesktopExposed, "an old focus answer left the desktop bare");
            sharedState.observationNow = sharedState.clockNow();
            done();
            return;
"""

WALLPAPER_CHOICE = r"""
            const launches = () => sharedState.wallpaperFixtureLaunches.length;
            const label = () => sharedState.wallpaperLabel();
            check(launches() === 1, "the wallpaper choice was not asked for once at the start");
            check(JSON.stringify(sharedState.wallpaperFixtureLaunches[0])
                  === JSON.stringify(["/usr/local/bin/privatestack-theme", "mode-get"]),
                  "the shell asks for the wallpaper choice another way");
            check(label() === "Unknown", "a choice was shown before the controller answered");
            sharedState.wallpaperFixtureComplete("personal\n", 0);
            check(label() === "Personal", "the controller's answer was not shown");
            check(launches() === 1, "a reading nobody asked for was started");

            // Two refreshes during a reading are one more reading after it.
            sharedState.refreshAppearanceState();
            check(launches() === 2, "a refresh did not ask the controller again");
            sharedState.refreshAppearanceState();
            sharedState.refreshAppearanceState();
            check(launches() === 2, "a refresh started a second reading beside the first");
            sharedState.wallpaperFixtureComplete("personal\n", 0);
            check(launches() === 3, "a refresh during a reading was lost");
            sharedState.wallpaperFixtureComplete("product\n", 0);
            check(label() === sharedState.productName, "the last reading was not shown");
            check(launches() === 3, "the readings do not stop");

            // A refusal, words beside a refusal and a program that cannot
            // start are all unknown, never the previous choice.
            const known = () => {
                sharedState.refreshAppearanceState();
                sharedState.wallpaperFixtureComplete("personal\n", 0);
                check(label() === "Personal", "a valid answer was not shown");
                sharedState.refreshAppearanceState();
            };
            known();
            sharedState.wallpaperFixtureComplete("", 1);
            check(label() === "Unknown", "a refused reading kept the previous choice");
            known();
            sharedState.wallpaperFixtureComplete("personal\n", 1);
            check(label() === "Unknown", "the words of a failed reading were shown");
            known();
            sharedState.wallpaperFixtureFailedStart();
            check(label() === "Unknown", "a reading that never started kept the previous choice");

            for (const pair of [["product", sharedState.productName], ["product\n", sharedState.productName],
                                ["personal\n", "Personal"], ["public\n", "Trust pool"]]) {
                sharedState.applyWallpaperMode(pair[0]);
                check(label() === pair[1], "a valid choice was refused: " + JSON.stringify(pair[0]));
            }
            for (const unclear of @@UNCLEAR@@) {
                sharedState.applyWallpaperMode("personal");
                sharedState.applyWallpaperMode(unclear);
                check(label() === "Unknown" && !sharedState.wallpaperState.known
                      && sharedState.wallpaperState.value === "",
                      "an unclear choice was read as a mode: " + JSON.stringify(unclear));
            }
""".replace("@@UNCLEAR@@", json.dumps([
    "personal\nproduct\n", "product\npersonal\n", "banana\n", "", "\n", "personal\n\n",
    " personal\n", "personal \n", "personal\r\n", "\npersonal", "Personal\n"]))

CONTROL_CENTER_APPEARANCE = """
            sharedState.applyKeyboardLayout("it");
            sharedState.applyThemeName("trust-model");
            sharedState.applyWallpaperMode("product");
            sharedSurfaces.openWorkspacePage("controls", "appearance");
            check(sharedSurfaces.subpage === "appearance",
                  "the Control Center did not open on appearance");
            const themeRow = find(workspaceSurface, "controls-theme-status");
            check(themeRow !== null && themeRow.visible && themeRow.value === "Trust Model"
                  && !themeRow.actionable && !themeRow.activeFocusOnTab,
                  "the Control Center's sole theme must read as status");
            sharedState.applyWallpaperMode("personal");
            check(sharedState.wallpaperLabel() === "Personal",
                  "Trust Model hid the selected personal wallpaper");
            sharedState.applyWallpaperMode("public");
            check(sharedState.wallpaperLabel() === "Trust pool",
                  "the old public preference no longer names the trust pool");
            sharedState.applyWallpaperMode("product");
"""

DIAGNOSTICS_OVERVIEW = """
            sharedSurfaces.openWorkspacePage("diagnostics", "overview");
            check(sharedSurfaces.subpage === "overview",
                  "Diagnostics did not open on Overview");
"""

DIAGNOSTICS_ISOLATION = """
            sharedSurfaces.openWorkspacePage("diagnostics", "isolation");
            check(sharedSurfaces.subpage === "isolation",
                  "Diagnostics did not open on Isolation and GPU");

            const chosen = window.find(workspaceSurface, "section-isolation");
            const other = window.find(workspaceSurface, "section-inventory");
            check(chosen !== null, "the section navigation is not rendered");
            check(chosen !== null && chosen.current === true,
                  "the open section is not marked current in the navigation");
            check(other !== null && other.current === false,
                  "a section that is not open is marked current");
"""

WORKBENCH_ANSWER = {
    "candidates": [
        {"domain": "arch-dev", "image_id": "arch-dev-standard", "base_image": "arch",
         "profile": "dev", "state": "candidate", "runtime": "shut off",
         "adopted_at": "", "sha256": None},
        {"domain": "arch-gaming", "image_id": "arch-gaming-clean-20261005",
         "base_image": "arch", "profile": "gaming-clean", "state": "candidate",
         "runtime": "running", "adopted_at": "", "sha256": None},
        {"domain": "arch-old", "image_id": "arch-dev-20261003", "base_image": "arch",
         "profile": "dev", "state": "captured", "runtime": "shut off", "adopted_at": "",
         "sha256": "f016ef0a888fb30db1edb88ea6486fe2af3e5e7072c7128eb199877d4480194e"},
    ],
    "errors": ["broken.json: invalid state or profile"],
}

WORKBENCH = """
            sharedMachineActions.workbenchAnswer = @@WORKBENCH@@;
            check(sharedSurfaces.openWorkspace("workbench"), "the Workbench destination was refused");
            check(sharedMachineActions.workbenchReads >= 1, "opening the Workbench did not read it");
            check(sharedMachineActions.workbenchState === "ready", "the Workbench answer was not shown");
            function control(verb, domain) {
                return window.find(workspaceSurface, "workbench-" + verb + "-" + domain);
            }
            check(control("seal", "arch-dev") !== null && control("seal", "arch-dev").enabled,
                  "a shut-off candidate cannot be sealed");
            check(control("start", "arch-dev").enabled && !control("shutdown", "arch-dev").enabled,
                  "a shut-off candidate offers the wrong power action");
            check(!control("seal", "arch-gaming").enabled, "a running candidate offered Seal");
            check(control("shutdown", "arch-gaming").enabled && control("console", "arch-gaming").enabled
                  && !control("start", "arch-gaming").enabled,
                  "a running candidate offers the wrong actions");
            check(!control("seal", "arch-old").enabled, "a captured candidate offered Seal again");
            check(sharedState.machineById("arch-dev") === null,
                  "a Workbench candidate appeared among the product Machines");
            control("seal", "arch-dev").activated();
            check(sharedMachineActions.operations.indexOf("seal:arch-dev") >= 0,
                  "Seal did not reach the machine bridge");
"""

WORKBENCH_EMPTY = """
            sharedMachineActions.workbenchAnswer = {candidates: [], errors: []};
            check(sharedSurfaces.openWorkspace("workbench"), "the Workbench destination was refused");
            check(sharedMachineActions.workbenchState === "empty", "an empty Workbench was not empty");
            check(window.find(workspaceSurface, "workbench-seal-arch-dev") === null,
                  "an empty Workbench showed a candidate");
"""

WORKBENCH_UNAVAILABLE = """
            sharedMachineActions.workbenchAnswer = null;
            check(sharedSurfaces.openWorkspace("workbench"), "the Workbench destination was refused");
            check(sharedMachineActions.workbenchState === "unavailable",
                  "an unreadable Workbench was not reported");
"""

USB_ANSWER = {
    "phase": "usb",
    "devices": [
        {"port": "1-2", "vendor_id": "0781", "product_id": "5581", "manufacturer": "SanDisk",
         "product": "Ultra", "serial": "4C530001", "authorized": 0, "interfaces": ["08"],
         "hid": False},
        {"port": "1-3.4", "vendor_id": "1234", "product_id": "abcd", "manufacturer": None,
         "product": "Stick with a keyboard", "serial": None, "authorized": 0,
         "interfaces": ["03", "08"], "hid": True},
        {"port": "1-5", "vendor_id": "0408", "product_id": "a061", "manufacturer": "SunplusIT Inc",
         "product": "HD User Facing", "serial": None, "authorized": 1, "interfaces": ["0e"],
         "hid": False},
        {"port": "1-6", "vendor_id": "dead", "product_id": None, "manufacturer": None,
         "product": "No product id", "serial": None, "authorized": 0, "interfaces": ["08"],
         "hid": False},
    ],
}

USB = """
            sharedMachineActions.usbAnswer = @@USB@@;
            check(sharedSurfaces.openWorkspace("devices"), "the USB devices destination was refused");
            check(sharedMachineActions.usbReads >= 1, "opening USB devices did not read them");
            check(sharedMachineActions.usbState === "ready", "the USB answer was not shown");
            function control(scope, port) {
                return window.find(workspaceSurface, "usb-" + scope + "-" + port);
            }
            function reason(port) {
                return window.find(workspaceSurface, "usb-reason-" + port);
            }
            check(window.find(workspaceSurface, "usb-1-2") !== null,
                  "a blocked device was not listed");
            check(control("once", "1-2") !== null && control("once", "1-2").enabled
                  && control("permanent", "1-2") !== null && control("permanent", "1-2").enabled,
                  "a blocked storage device cannot be allowed once and always");
            check(!reason("1-2").visible, "an allowable device shows a refusal");
            check(!control("once", "1-3.4").enabled && !control("permanent", "1-3.4").enabled,
                  "a device that presents a keyboard was offered an allow");
            check(reason("1-3.4").visible
                  && reason("1-3.4").text.indexOf("keyboard or mouse is allowed only from a terminal") >= 0
                  && control("once", "1-3.4").disabledReason === reason("1-3.4").text,
                  "a keyboard device's disabled action does not say why");
            check(!control("once", "1-5").enabled && reason("1-5").text === "Already allowed",
                  "an allowed device was offered an allow");
            check(sharedState.machineById("1-2") === null,
                  "a USB device appeared among the product Machines");
            check(!control("once", "1-6").enabled && !control("permanent", "1-6").enabled
                  && reason("1-6").text.indexOf("vendor or product id could not be read") >= 0,
                  "a device without a readable id was offered an allow");
            control("once", "1-2").activated();
            check(sharedMachineActions.usbAllowed.length === 1
                  && sharedMachineActions.usbAllowed[0] === "1-2 once 0781:5581",
                  "Allow once did not reach the bridge exactly once with its port, scope and the shown id");
            check(!control("once", "1-3.4").actionable && !control("permanent", "1-5").actionable,
                  "a disabled allow can still be activated");
"""

USB_UNAVAILABLE = """
            sharedMachineActions.usbAnswer = null;
            check(sharedSurfaces.openWorkspace("devices"), "the USB devices destination was refused");
            check(sharedMachineActions.usbState === "unavailable",
                  "unreadable USB devices were not reported as unavailable");
            check(window.find(workspaceSurface, "usb-once-1-2") === null,
                  "unreadable USB devices still offered an allow");
"""

PANIC_ANSWER = {
    "phase": "panic", "engaged": True, "engaged_at": 1760000000.5,
    "domains": [{"name": "fixture-001", "paused": True, "links_down": 2},
                {"name": "fixture-002", "paused": True, "links_down": 1}],
    "failures": [], "notes": [],
}

PANIC = """
            sharedMachineActions.panicAnswer = @@PANIC@@;
            sharedMachineActions.requestPanicStatus();
            check(sharedState.panicEngaged, "an engaged emergency stop was not adopted");
            const chip = window.find(rail, "rail-panic");
            check(chip !== null && chip.visible, "the rail does not show the emergency stop");
            chip.activated();
            check(sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === "machines",
                  "the rail's emergency stop does not open Machines");
            const banner = window.find(workspaceSurface, "panic-banner");
            check(banner !== null && banner.visible && banner.height > 0,
                  "the workspace does not show the emergency stop");
            const detail = window.find(workspaceSurface, "panic-detail");
            check(detail.text.indexOf("2 paused, 3 network links cut") === 0,
                  "the emergency stop does not say what it changed: " + detail.text);
            for (const destination of ["controls", "diagnostics", "workbench", "devices"]) {
                sharedSurfaces.switchWorkspace(destination);
                check(banner.visible, "the emergency stop is hidden on " + destination);
            }
            sharedSurfaces.switchWorkspace("machines");
            window.find(workspaceSurface, "panic-restore").activated();
            check(sharedMachineActions.panicRestores.length === 0,
                  "Restore ran before it was confirmed");
            check(sharedSurfaces.confirmation !== null
                  && sharedSurfaces.confirmation.kind === "panic"
                  && sharedSurfaces.confirmation.requiresName === true,
                  "Restore did not ask for a typed confirmation");
            const field = window.find(workspaceSurface, "confirmation-name");
            const confirm = window.find(workspaceSurface, "confirmation-confirm");
            check(!confirm.enabled, "Restore can be confirmed before the word is typed");
            field.text = "restor";
            check(!confirm.enabled, "a partial word enabled Restore");
            field.text = "Restore";
            check(!confirm.enabled, "a differently cased word enabled Restore");
            field.text = "restore";
            check(confirm.enabled, "the exact word did not enable Restore");
            confirm.activated();
            check(sharedMachineActions.panicRestores.length === 1,
                  "the confirmed Restore did not reach the bridge exactly once");
            check(sharedState.panicRestoring, "the restore in flight is not shown");
            sharedState.applyPanicRestore(JSON.stringify({phase: "panic-restore", ok: false,
                engaged: true, engaged_at: 1760000000.5,
                domains: [{name: "fixture-002", paused: true, links_down: 0}],
                failures: ["fixture-002: could not be resumed"], notes: []}), 1, "");
            check(banner.visible && detail.text.indexOf("could not be resumed") >= 0,
                  "a partial restore did not keep the stop and say what failed");
            sharedState.applyPanicStatus("", 2, "fixture bridge unavailable");
            check(banner.visible, "an unreadable record cleared an engaged emergency stop");
            sharedState.applyPanicRestore(JSON.stringify({phase: "panic-restore", ok: true,
                engaged: false, engaged_at: null, domains: [], failures: [], notes: []}), 0, "");
            check(!banner.visible && !chip.visible && !sharedState.panicEngaged,
                  "a full restore left the emergency stop shown");
"""

# Presentation: the stop engaged, the typed confirmation open over it.
PANIC_OPEN = """
            sharedMachineActions.panicAnswer = @@PANIC@@;
            sharedMachineActions.requestPanicStatus();
            sharedSurfaces.openWorkspace("machines");
            window.find(workspaceSurface, "panic-restore").activated();
            const footer = window.find(workspaceSurface, "confirmation-footer");
            check(footer !== null && footer.visible, "the Restore dialog has no footer");
            const point = footer.mapToItem(window.contentItem, 0, 0);
            check(point.y >= 0 && point.y + footer.height <= window.height
                  && point.x + footer.width <= window.width,
                  "the Restore dialog buttons fell outside the window");
            const restore = window.find(workspaceSurface, "panic-restore");
            const corner = restore.mapToItem(window.contentItem, 0, 0);
            check(corner.x >= 0 && corner.x + restore.width <= window.width,
                  "the Restore button fell outside the window");
"""

PANIC_CLEAR = """
            sharedMachineActions.panicAnswer = {phase: "panic", engaged: false, engaged_at: null,
                                                domains: [], failures: [], notes: []};
            sharedMachineActions.requestPanicStatus();
            check(sharedState.panicState === "clear", "a clear answer was not adopted");
            sharedSurfaces.openWorkspace("machines");
            check(!window.find(workspaceSurface, "panic-banner").visible,
                  "the emergency stop is shown without a record");
            check(!window.find(rail, "rail-panic").visible,
                  "the rail shows an emergency stop without a record");
            sharedMachineActions.panicAnswer = null;
            sharedMachineActions.requestPanicStatus();
            check(sharedState.panicState === "unavailable"
                  && !window.find(workspaceSurface, "panic-banner").visible,
                  "an unreadable answer was shown as an engaged stop");
            sharedMachineActions.panicAnswer = {phase: "panic", engaged: true, engaged_at: 1,
                                                domains: [{name: "x", paused: "yes", links_down: 1}]};
            sharedMachineActions.requestPanicStatus();
            check(!sharedState.panicEngaged, "a malformed answer was adopted");
"""

APPLICATIONS = """
            sharedSurfaces.openLauncher("");
            check(!launcher.results.some(result => result.kind === "application"),
                  "an empty query listed host applications");
            launcher.query = "files";
            const row = launcher.results.findIndex(result => result.kind === "application");
            check(row >= 0 && launcher.results[row].entry.id === "nemo",
                  "a catalogue application did not match its name");
            check(launcher.results[row - 1].kind === "section"
                  && launcher.results[row - 1].title === "Applications",
                  "host applications are not grouped");
            launcher.activate(launcher.selectable.indexOf(row));
            check(sharedActions.launched.length === 1 && sharedActions.launched[0] === "nemo",
                  "choosing an application did not ask the bridge to start it");
            check(sharedActions.invoked.length === 0,
                  "an application reached the fixed command path");
            sharedSurfaces.openLauncher("");
            launcher.query = "firefox";
            check(!launcher.results.some(result => result.kind === "application"),
                  "an application outside the catalogue was listed");
"""

STREAM_HEALTH = """
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", 1);

            // The bridge does not offer a capture restart (a Windows or
            // non-Looking Glass guest): no stream section and no check.
            const healthRow = find(workspaceSurface, "machine-stream-health");
            check(healthRow !== null, "the stream health row is missing");
            check(healthRow === null || !healthRow.visible,
                  "the stream section showed for a machine that cannot restart its capture");
            check(sharedMachineActions.streamChecks.length === 0,
                  "stream health was asked for a machine that cannot restart its capture");

            function report(machine, health, agent, sender, stream, silence) {
                return { phase: "stream-health", machine: machine,
                         health: { machine: machine, health: health, agent: agent,
                                   sender: sender, stream: stream,
                                   log_age_seconds: 4,
                                   no_frame_seconds: silence === undefined ? null : silence,
                                   observed_at: "2026-10-05T19:00:00+00:00" } };
            }

            // Offered, and the guest reports a stalled stream.
            sharedMachineActions.streamAnswer =
                report("fixture-001", "stalled", "yes", "running", "stalled");
            const offered = JSON.parse(JSON.stringify(sharedMachineActions.capabilityVerbs));
            offered["restart-capture"] = { available: true, reason: "" };
            sharedState.beginCapabilityRequest(50, "fixture-001", sharedState.machinesGeneration);
            check(sharedState.applyCapabilityAnswer(50, "fixture-001", JSON.stringify({
                    phase: "capabilities",
                    machine: { name: "fixture-001", state: "running", managed: true, vfio: true },
                    verbs: offered }), 0, ""),
                  "a capability answer offering restart-capture was refused");
            // The pane's timer asks as soon as the restart is offered.
            check(sharedMachineActions.streamChecks.indexOf("fixture-001") >= 0,
                  "stream health was not asked when the restart became available");
            check(healthRow !== null && healthRow.visible,
                  "the stream section is hidden while a restart is offered");
            check(healthRow !== null && healthRow.title === "Stalled"
                  && healthRow.tone === "danger",
                  "a stalled stream is not shown as an alarm: "
                  + (healthRow ? healthRow.title + "/" + healthRow.tone : "none"));
            check(healthRow !== null && healthRow.hint.indexOf("guest agent answers") >= 0,
                  "the agent's yes is not shown");

            // The action runs through the typed bridge, once, on this machine.
            const restartRow = find(workspaceSurface, "machine-stream-restart-capture");
            check(restartRow !== null && restartRow.enabled,
                  "the restart action is not offered");
            if (restartRow !== null)
                restartRow.activated();
            check(sharedMachineActions.operations.indexOf("restart-capture:fixture-001") >= 0,
                  "Restart capture did not run on the selected machine: "
                  + sharedMachineActions.operations.join(","));
            check(sharedSurfaces.confirmation === null,
                  "restarting the capture asked for a destructive confirmation");

            // A settled restart is followed by a fresh check.
            const before = sharedMachineActions.streamChecks.length;
            sharedMachineActions.streamAnswer =
                report("fixture-001", "ok", "yes", "running", "streaming");
            sharedMachineActions.settled("restart-capture", "fixture-001", "succeeded", "");
            check(sharedMachineActions.streamChecks.length === before + 1,
                  "the stream was not checked again after the restart settled");
            check(healthRow !== null && healthRow.title === "Frames arriving"
                  && healthRow.tone === "neutral",
                  "a healthy stream is not shown as healthy");

            // A still desktop probably sends no frame: the silence is said, as
            // information, never as an alarm.
            sharedMachineActions.streamAnswer =
                report("fixture-001", "ok", "yes", "running", "streaming", 125);
            sharedMachineActions.checkStream("fixture-001");
            check(healthRow !== null && healthRow.title === "Streaming"
                  && healthRow.tone === "neutral"
                  && healthRow.hint.indexOf("no new frame for 125 s") >= 0,
                  "a silent stream is not shown as information: "
                  + (healthRow ? healthRow.title + "/" + healthRow.tone + "/" + healthRow.hint : "none"));
            sharedMachineActions.streamAnswer =
                report("fixture-001", "ok", "yes", "running", "streaming", -5);
            sharedMachineActions.checkStream("fixture-001");
            check(sharedState.streamHealth.state === "unavailable",
                  "a negative silence was adopted");

            // An unresponsive guest is named, not called a stream problem.
            sharedMachineActions.streamAnswer =
                report("fixture-001", "guest-unresponsive", "no", "running", "streaming");
            sharedMachineActions.checkStream("fixture-001");
            check(healthRow !== null && healthRow.title === "Guest not answering",
                  "an unresponsive guest agent was not shown");

            // Late, foreign and malformed answers are never adopted.
            sharedState.beginStreamHealth(90, "fixture-001");
            sharedState.beginStreamHealth(91, "fixture-001");
            check(!sharedState.applyStreamHealth(90, "fixture-001",
                    JSON.stringify(report("fixture-001", "ok", "yes", "running", "streaming")), 0, ""),
                  "a superseded stream answer was adopted");
            const malformed = [
                report("fixture-002", "ok", "yes", "running", "streaming"),
                report("fixture-001", "fine", "yes", "running", "streaming"),
                report("fixture-001", "ok", "maybe", "running", "streaming"),
                report("fixture-001", "ok", "yes", "zombie", "streaming"),
                report("fixture-001", "ok", "yes", "running", "flowing"),
                { phase: "capabilities", machine: "fixture-001", health: {} }
            ];
            let serial = 100;
            for (const answer of malformed) {
                serial += 1;
                sharedState.beginStreamHealth(serial, "fixture-001");
                sharedState.applyStreamHealth(serial, "fixture-001", JSON.stringify(answer), 0, "");
                check(sharedState.streamHealth.state === "unavailable",
                      "a malformed stream answer was adopted: " + JSON.stringify(answer));
            }
            check(healthRow !== null && healthRow.title === "Unknown" && healthRow.tone === "danger",
                  "an unreadable stream answer was not shown as unknown");

            // Another machine never inherits this one's answer.
            sharedState.beginStreamHealth(200, "fixture-002");
            check(sharedState.streamHealth.machine === "fixture-002"
                  && sharedState.streamHealth.state === "loading",
                  "another machine inherited the stream answer");
"""

FULLSCREEN_FIXTURE = """
            const real = @@PROVENANCE@@;
            function answer(provenance) {
                sharedState.applyProvenancePayload(JSON.stringify({
                    "schema": 1, "status": "ok",
                    "request": sharedState.provenanceRequest, "provenance": provenance }));
            }
            function focus(pid, app, windowId, fullscreen, wayland) {
                const snapshot = {
                    "pid": pid, "app_id": app, "window_id": windowId, "title": "x",
                    "fullscreen": fullscreen };
                if (wayland === true)
                    snapshot.xwayland = false;
                sharedState.applyFocusPayload(JSON.stringify(snapshot));
            }
            // Deliver the real timers' signals without waiting for wall time.
            function fire(clock) {
                check(clock.running, "the expiry clock was never started");
                clock.stop();
                clock.triggered();
            }
"""

FULLSCREEN = FULLSCREEN_FIXTURE + """
            const ring = window.find(fullscreenFrame, "fullscreen-frame-ring")
                || fullscreenFrame.children[0];

            // A guest window, not fullscreen: its border carries the colour.
            focus(901, "looking-glass-client", "0x21", false);
            answer(real.dev);
            check(sharedState.focusedProvenance.identity === "dev", "the fixture guest did not resolve");
            check(!fullscreenFrame.visible, "the ring showed around a window that is not fullscreen");

            // The same guest fullscreen: the host ring in the dev colour.
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            check(fullscreenFrame.visible, "no host ring around a fullscreen guest");
            check(Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev")),
                  "the ring is not the guest's provenance colour");
            check(ring.border.width === sharedTokens.fullscreenRing, "the ring width is not the token");

            // Without a keyboard light that follows the focused window (none
            // is described here yet) the ring stays as long as the window is
            // fullscreen. Unknown wears the tone it wears on the bar and on
            // a window border, never the warning amber.
            check(!Qt.colorEqual(sharedTheme.textPrimary, sharedTheme.semanticStatusColor("warn")),
                  "the Unknown tone is the warning colour");
            function warned(what) {
                check(fullscreenFrame.visible
                      && Qt.colorEqual(ring.border.color, sharedTheme.textPrimary),
                      what + " did not get the Unknown ring");
                check(!sharedState.fullscreenFrame.resolved
                      && sharedState.fullscreenFrame.identity === "",
                      what + " gave the ring an identity");
            }

            // A fullscreen Host window gets no ring while its Host answer
            // is fresh; once its evidence is 1 s old it is warned again.
            focus(920, "foot", "0x20", true, true);
            warned("a fullscreen host window still resolving");
            const hostAsked = sharedState.provenanceRequest;
            answer(real.host);
            check(!fullscreenFrame.visible && !sharedState.fullscreenFrame.visible
                  && sharedState.focusedMachine.kind === "host",
                  "a fullscreen Host window got the warning ring");

            // The compositor reports the same window again: every 30 s, and
            // with each new title. The answer on screen stays, as while it
            // is refreshed, but a new question is asked and the answer still
            // ends with its own evidence, however many reports arrive.
            function keptHost(what) {
                check(!fullscreenFrame.visible && sharedState.focusedMachine.kind === "host"
                      && sharedState.provenanceHostRequest === hostAsked,
                      what + " took a Host window's reading away");
            }
            for (let again = 1; again <= 3; again++) {
                focus(920, "foot", "0x20", true, true);
                keptHost("an unchanged report");
                check(sharedState.provenancePending
                      && sharedState.provenanceRequest === hostAsked + again,
                      "an unchanged report did not ask the resolver again");
            }
            // The clocks of the questions that followed are not its clock.
            sharedState.provenanceEvidenceExpired(hostAsked + 1);
            keptHost("another question's clock");
            sharedState.provenanceEvidenceExpired(hostAsked);
            warned("a fullscreen window whose Host answer is 1 s old");
            focus(920, "foot", "0x20", true, true);
            warned("the same window reported after its Host answer ran out");
            answer(real.host);
            check(!fullscreenFrame.visible, "the answer to a repeated report did not lift the ring");
            // Another window, process or X11 flag is another surface.
            focus(920, "foot", "0x2f", true, true);
            warned("another window of the same process");
            focus(920, "foot", "0x20", true, true);
            answer(real.host);
            focus(921, "foot", "0x20", true, true);
            warned("another process behind the same window");
            focus(920, "foot", "0x20", true, true);
            answer(real.host);
            focus(920, "foot", "0x20", true, false);
            warned("the same window now reported as X11");
            focus(920, "foot", "0x20", true, true);
            answer(real.host);
            // An answer that is not Host replaces it at once.
            focus(920, "foot", "0x20", true, true);
            answer(Object.assign({}, real.windows.foot, { "pid": 920 }));
            warned("a Host window that turned unreadable");
            sharedState.refreshProvenance();
            answer(real.host);
            check(!fullscreenFrame.visible, "a fresh Host answer did not lift the ring");
            sharedState.refreshProvenance();
            answer(Object.assign({}, real.dev, {
                "pid": 920, "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "surface_kind": "ssh",
                "domain": "sid", "machines": ["sid"] }));
            check(fullscreenFrame.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev")),
                  "SSH started in a fullscreen Host window did not take dev's ring");
            focus(920, "foot", "0x20", true, false);
            answer(real.host);
            warned("a fullscreen X11 window naming a host window's PID");

            // A window the resolver cannot read through: nothing proves what
            // it shows, so it gets the warning ring, never HOST or no ring.
            focus(910, "foot", "0x10", true);
            warned("a fullscreen Foot window still resolving");
            answer(real.windows.foot);
            check(sharedState.focusedProvenance.reasonCode === "unregistered-window",
                  "the fixture Foot window is not unverified");
            warned("a fullscreen unreadable terminal");

            // Every other unregistered window, and a PID-less one.
            const windows = @@WINDOWS@@;
            for (const label of Object.keys(windows)) {
                focus(windows[label][0], windows[label][1], "0x3" + label.length, true);
                answer(real.windows[label]);
                warned("the fullscreen " + label + " window");
            }
            focus(null, "foot", "0x1f", true);
            answer(real.pidless);
            warned("a fullscreen PID-less window");

            // A forged HOST answer for the fullscreen terminal is refused.
            focus(910, "foot", "0x10", true);
            answer(Object.assign({}, real.desktop, { "pid": 910 }));
            check(sharedState.focusedProvenance.reasonCode === "resolver-invalid",
                  "a forged HOST answer for a fullscreen window was accepted");
            warned("a fullscreen window with a forged HOST answer");

            // A -> B -> A: the guest's colour never stays on B, a delayed
            // answer for A cannot suppress or recolour B's ring, and A
            // regains its colour only from a fresh answer.
            focus(901, "looking-glass-client", "0x21", true);
            const guestRequest = sharedState.provenanceRequest;
            answer(real.dev);
            check(Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev")),
                  "the fullscreen guest lost its colour");
            focus(910, "foot", "0x10", true);
            warned("B right after the guest");
            sharedState.applyProvenancePayload(JSON.stringify({
                "schema": 1, "status": "ok", "request": guestRequest, "provenance": real.dev }));
            warned("B after a delayed guest answer");
            const footRequest = sharedState.provenanceRequest;
            answer(real.windows.foot);
            warned("B once resolved");
            focus(901, "looking-glass-client", "0x21", true);
            sharedState.applyProvenancePayload(JSON.stringify({
                "schema": 1, "status": "ok", "request": footRequest,
                "provenance": real.windows.foot }));
            warned("A before its fresh answer");
            answer(real.dev);
            check(fullscreenFrame.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev")),
                  "the guest did not regain its ring colour from a fresh answer");

            // A resolver restart while B is fullscreen keeps B's ring.
            focus(910, "foot", "0x10", true);
            answer(real.windows.foot);
            sharedState.provenanceStopped();
            warned("B while the resolver is stopped");
            focus(910, "foot", "0x10", true);
            warned("B asked again after the restart");
            answer(real.windows.foot);
            warned("B answered after the restart");

            // The desktop itself is never fullscreen; nothing has focus.
            focus(null, "", "", false);
            answer(real.desktop);
            check(sharedState.focusedProvenance.identity === "host" && !fullscreenFrame.visible,
                  "the empty desktop drew a ring or lost HOST");

            // Fail closed: fullscreen and not resolved, or resolving.
            focus(902, "looking-glass-client", "0x22", true);
            check(fullscreenFrame.visible, "a fullscreen surface still resolving got no ring");
            answer(real.unresolved);
            check(fullscreenFrame.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.textPrimary),
                  "an unresolved fullscreen surface did not get the Unknown ring");

            // Another output: the ring stays on the focused window's output.
            fullscreenFrame.screen = { "name": "HDMI-A-1" };
            check(sharedState.focusedOutput === "eDP-1", "the fixture does not name the focused output");
            check(!fullscreenFrame.visible,
                  "the ring showed on an output that does not hold the focused window");
            fullscreenFrame.screen = { "name": "eDP-1" };

            // The ring by itself: a few seconds with a label when a window
            // not proven Host becomes fullscreen, gets the focus or changes
            // its answer, while the keyboard light tells the network.
            const label = window.find(fullscreenFrame, "fullscreen-frame-label");
            const words = window.find(fullscreenFrame, "fullscreen-frame-words");
            check(label !== null && words !== null, "the ring has no label");
            const cueClock = sharedState.fixtureCueClock;
            const showClock = sharedState.fixtureNetworksClock;
            check(cueClock.interval === 3000 && !cueClock.repeat
                  && showClock.interval === 4000 && !showClock.repeat && !showClock.running,
                  "the ring and Show networks need one-shot clocks of three and four seconds");
            // The receivers of ShellIpc.qml, as the key and the lock helper
            // reach them, over the same state.
            const networks = ipcTarget("networks");
            const session = ipcTarget("session");
            check(networks !== null && typeof networks.show === "function",
                  "the Show networks key reaches no networks.show receiver");
            check(session !== null && typeof session.locking === "function",
                  "the lock helper reaches no session.locking receiver");
            if (window.firstFailure >= 0) { Qt.exit(@@BASE@@ + window.firstFailure); return; }
            for (const [refusal, explanation] of [
                    ["ssh-peer-unproven", "An SSH connection's destination cannot be proven"],
                    ["x11-pid-unverifiable", "An X11 window names its own process, which proves nothing"]]) {
                focus(910, "foot", "0x10", true);
                answer(Object.assign({}, real.windows.foot, { "transport_refusal": refusal }));
                check(label.visible && words.text === "Not verified · " + explanation,
                      "the fullscreen label omitted the reviewed refusal: " + words.text);
            }
            focus(910, "foot", "0x10", true);
            answer(Object.assign({}, real.windows.foot, { "transport_refusal": "invented" }));
            check(label.visible && words.text === "Not verified · the host cannot tell what this window shows",
                  "the fullscreen label trusted an invalid refusal");
            focus(920, "foot", "0x20", true, true);
            answer(real.host);
            check(!cueClock.running, "the cue clock kept running over a proven Host window");
            // Simulate the read after the service has had a second to
            // confirm this focus, without sleeping in the scenario.
            const now = Date.now() / 1000 + 1;
            function record(changes) {
                const f = sharedState.focusPayload;
                const p = sharedState.focusedProvenance;
                return Object.assign({
                    "schema": 2, "follows": true, "reason": "focus-trust",
                    "written_at": now, "surface": [f.pid, f.app_id, f.window_id, f.xwayland],
                    "network": p.identity === "host" ? "" : p.identity, "machine": p.domain
                }, changes);
            }
            function readLight(data) {
                sharedState.applyKeyboardLight(JSON.stringify(data), now);
            }
            function light(follows, reason, writtenAt) {
                const status = follows ? {} : { "surface": null, "machine": "", "network": "" };
                readLight(record(Object.assign(status, { "follows": follows, "reason": reason,
                    "written_at": writtenAt === undefined ? now : writtenAt })));
            }
            function expire() {
                const reads = sharedState.fixtureKeyboardReads;
                fire(cueClock);
                check(!sharedState.fullscreenCue, "the cue clock did not end its cue");
                if (sharedState.fullscreenSurface.guest)
                    check(sharedState.fixtureKeyboardReads === reads + 1,
                          "the cue ended without reloading the keyboard record");
            }
            light(true, "focus-trust");
            check(sharedState.keyboardLight.follows === true, "a fresh keyboard record was refused");
            const hostPoll = record();
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            check(!sharedState.keyboardLight.follows,
                  "the Host poll counted as confirmation of the guest");
            expire();
            readLight(hostPoll);
            check(fullscreenFrame.visible && !label.visible,
                  "a late Host reading let the guest lose its ring");
            light(false, "keyboard-behind");
            check(fullscreenFrame.visible && sharedState.keyboardLightWords().length > 0,
                  "a refused guest colour let the ring go");
            light(true, "focus-trust");
            check(!fullscreenFrame.visible, "the ring stayed after the guest's write succeeded");

            focus(901, "looking-glass-client", "0x21", false);
            answer(real.dev);
            check(!fullscreenFrame.visible, "a tiled guest got the ring");
            focus(901, "looking-glass-client", "0x21", true);
            check(fullscreenFrame.visible && label.visible
                  && words.text === "Not verified · still checking this window",
                  "a window becoming fullscreen did not show the ring with its state: "
                  + words.text);
            answer(real.dev);
            check(fullscreenFrame.visible && label.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev"))
                  && words.text === real.dev.domain + " · " + sharedTheme.provenanceLabel("dev"),
                  "the ring does not name the Machine and its network: " + words.text);
            expire();
            check(fullscreenFrame.visible && !label.visible,
                  "entering fullscreen reused the previous guest reading");
            // A late file load must name the same window and answer and
            // have been written for this visit, even on a quick return.
            for (const mismatch of [
                    { "surface": [902, "looking-glass-client", "0x21", true] },
                    { "surface": [901, "other|viewer", "0x21", true] },
                    { "surface": [901, "looking-glass-client", "0x22", true] },
                    { "surface": [901, "looking-glass-client", "0x21", false] },
                    { "network": "lab" }, { "machine": "other" },
                    { "written_at": now - 2 }]) {
                readLight(record(mismatch));
                check(fullscreenFrame.visible && sharedState.fullscreenFrame.stays
                      && sharedState.keyboardLightWords().length > 0,
                      "the ring trusted a keyboard reading for a different visit or answer");
            }
            light(true, "focus-trust");
            check(!fullscreenFrame.visible && !label.visible,
                  "the ring stayed although the keyboard light follows the focused window");
            // The same window and answer reported again: nothing to show,
            // not even while it is asked again.
            focus(901, "looking-glass-client", "0x21", true);
            check(!fullscreenFrame.visible, "a guest asked again showed the ring before its answer");
            answer(real.dev);
            check(!fullscreenFrame.visible, "a repeated report brought the ring back");
            // The compositor can reuse an address. Each other part of the
            // surface key independently ends the old guest's exemption.
            for (const [pid, app, wayland] of [
                    [922, "looking-glass-client", false],
                    [901, 'other|viewer:"id"', false],
                    [901, "looking-glass-client", true]]) {
                focus(pid, app, "0x21", true, wayland);
                warned("a replacement guest at the previous address");
                check(label.visible && sharedState.fullscreenFrame.pending
                      && !sharedState.keyboardLight.follows,
                      "the replacement did not show a pending cue without a keyboard confirmation");
                const pending = sharedState.fullscreenCueSerial;
                answer(Object.assign({}, real.dev, { "pid": pid }));
                check(fullscreenFrame.visible && label.visible
                      && sharedState.fullscreenCueSerial > pending && sharedState.fullscreenFrame.resolved,
                      "the replacement did not get its own resolved cue");
                expire();
                check(fullscreenFrame.visible, "a replacement inherited a keyboard confirmation");
                light(true, "focus-trust");
                check(!fullscreenFrame.visible, "the replacement's own confirmation was ignored");
                focus(901, "looking-glass-client", "0x21", true);
                answer(real.dev);
                light(true, "focus-trust");
                expire();
                check(fullscreenFrame.visible, "the ring went before the cue's read came back");
                light(true, "focus-trust");
                check(!fullscreenFrame.visible, "the original guest did not regain its colour");
            }
            // Another answer brings it back, and it goes again: SSH started
            // in a fullscreen Host window.
            focus(920, "foot", "0x20", true, true);
            answer(real.host);
            check(!fullscreenFrame.visible, "a proven Host window kept the cue");
            sharedState.refreshProvenance();
            answer(Object.assign({}, real.dev, {
                "pid": 920, "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "surface_kind": "ssh",
                "domain": "sid", "machines": ["sid"] }));
            check(fullscreenFrame.visible && label.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev"))
                  && words.text === "sid · " + sharedTheme.provenanceLabel("dev"),
                  "a changed answer did not bring the ring back with the new network");
            // Another Machine on the same network is another answer, though
            // the colour stays: the ring comes back and names it.
            expire();
            check(fullscreenFrame.visible && !label.visible,
                  "a changed answer inherited the last keyboard confirmation");
            light(true, "focus-trust");
            check(!fullscreenFrame.visible, "the ring for SSH to the first Machine did not go");
            sharedState.refreshProvenance();
            answer(Object.assign({}, real.dev, {
                "pid": 920, "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "surface_kind": "ssh",
                "domain": "sid-two", "machines": ["sid-two"] }));
            check(fullscreenFrame.visible && label.visible
                  && words.text === "sid-two · " + sharedTheme.provenanceLabel("dev"),
                  "another Machine on the same network did not bring the ring back: " + words.text);
            const lateSerial = sharedState.fullscreenCueSerial;
            sharedState.fullscreenCueExpired(lateSerial - 1);
            check(fullscreenFrame.visible, "an earlier cue's clock took the ring away");
            expire();
            check(fullscreenFrame.visible && !label.visible,
                  "a changed answer inherited the last keyboard confirmation");
            light(true, "focus-trust");
            check(!fullscreenFrame.visible, "the ring for a changed answer did not go");
            // The same Machine now on another network needs its own confirmation too.
            sharedState.refreshProvenance();
            answer(Object.assign({}, real.dev, {
                "pid": 920, "surface_class": "detected-guest",
                "reason": "detected-transport-resolved", "surface_kind": "ssh",
                "domain": "sid-two", "machines": ["sid-two"],
                "trust": "lab", "presentation_identity": "lab", "network_profile": "lab" }));
            check(label.visible && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("lab")),
                  "a new network did not start a labelled cue");
            expire();
            readLight(record({ "network": "dev" }));
            check(fullscreenFrame.visible, "the previous network's colour let the ring go");
            light(true, "focus-trust");
            check(!fullscreenFrame.visible, "the new network's colour was ignored");
            // Another fullscreen window that gets the focus.
            focus(910, "foot", "0x10", true);
            check(fullscreenFrame.visible && label.visible,
                  "a fullscreen window that got the focus showed no ring");
            answer(real.windows.foot);
            expire();
            // The host cannot place it: the keyboard shows the operator's own
            // colours, not a network, so the ring stays without its label.
            check(fullscreenFrame.visible && !label.visible && sharedState.fullscreenFrame.stays
                  && Qt.colorEqual(ring.border.color, sharedTheme.textPrimary),
                  "the ring around a window the host cannot place went with its cue");
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            expire();
            check(fullscreenFrame.visible && !label.visible,
                  "a changed answer inherited the last keyboard confirmation");
            light(true, "focus-trust");
            check(!fullscreenFrame.visible, "the cue for the focused guest did not go");

            // After a while without input the keyboard may have gone dark by
            // itself, whatever the record says: the ring comes back, and goes
            // with the next input.
            check(sharedState.inputIdleSeconds > 0 && sharedState.inputIdleSeconds < 30,
                  "the ring waits longer than the shortest known keyboard timeout");
            sharedState.inputIdle = true;
            check(sharedState.keyboardLight.follows === true && fullscreenFrame.visible
                  && !label.visible && sharedState.fullscreenFrame.stays
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev")),
                  "nobody typed for a while and the ring stayed away from a keyboard that may be dark");
            focus(901, "looking-glass-client", "0x21", true);
            check(fullscreenFrame.visible, "a guest asked again while nobody types lost the ring");
            answer(real.dev);
            sharedState.inputIdle = false;
            check(!fullscreenFrame.visible, "the ring stayed after the next input");

            // A keyboard light that does not follow the focused window, for
            // whatever reason, keeps the ring: no label once its seconds are
            // over, and the setting says why.
            for (const [follows, reason, age] of [
                    [false, "rgb-mode-off", 0], [false, "keyboard-unavailable", 0],
                    [false, "keyboard-unwritable", 0], [false, "rgb-mode-system-trust", 0],
                    [false, "keyboard-dark", 0], [false, "keyboard-changed", 0],
                    [false, "session-locked", 0], [false, "keyboard-behind", 0],
                    [true, "focus-trust", 31], [true, "focus-trust", -31]]) {
                light(follows, reason, now - age);
                check(sharedState.keyboardLight.reason === (age ? "keyboard-status-stale" : reason),
                      "the keyboard reading lost its refusal or age");
                check(fullscreenFrame.visible && !label.visible
                      && sharedState.fullscreenFrame.stays
                      && sharedState.keyboardLightWords().length > 0,
                      "the ring went although the keyboard light (" + reason + ", " + age
                      + " s old) does not follow the focused window");
            }
            const valid = JSON.stringify(record());
            const duplicate = field => "{" + field + "," + valid.slice(1);
            for (const raw of [null, "", "{}", "[]", "not json",
                    JSON.stringify({ "schema": 1, "follows": true, "reason": "focus-trust",
                                     "written_at": now }),
                    ...[{ "schema": 1 }, { "follows": "yes" }, { "extra": 1 },
                        { "reason": "Focus Trust" }, { "surface": [901] },
                        { "surface": [901, "foot", "0x21", 1] }, { "machine": null },
                        { "network": 1 }].map(change => JSON.stringify(record(change))),
                    // A field written twice: only the last one would count.
                    duplicate('"follows":false'), duplicate('"reason":"session-locked"'),
                    duplicate('"schema":1'), duplicate('"written_at":1'),
                    duplicate('"f\\\\u006fllows":false'), duplicate('"surface":null'),
                    duplicate('"machine":"other"'), duplicate('"network":"lab"'),
                    // It follows, for the reason why it does not.
                    ...["rgb-mode-off", "rgb-mode-system-trust", "theme-not-trust-model",
                        "keyboard-state-unsafe", "session-locked", "keyboard-unavailable",
                        "keyboard-unwritable", "keyboard-dark", "keyboard-changed",
                        "keyboard-behind", ""].map(reason => JSON.stringify(record({ "reason": reason }))),
                    // And the other way round.
                    JSON.stringify(record({ "follows": false }))]) {
                sharedState.applyKeyboardLight(raw, now);
                check(sharedState.keyboardLight.follows === false && fullscreenFrame.visible,
                      "the keyboard record " + raw + " let the ring go");
                check(sharedState.keyboardLight.reason === (raw === null
                          ? "keyboard-status-missing" : "keyboard-status-unreadable"),
                      "the keyboard record " + raw + " reads " + sharedState.keyboardLight.reason);
            }
            light(true, "focus-trust");
            check(!fullscreenFrame.visible, "a working keyboard light again did not let the ring go");
            // The setting, through its real control and its real file
            // handlers: a press writes the other choice, and nothing changes
            // until the file is read back.
            sharedSurfaces.openWorkspacePage("controls", "appearance");
            const setting = find(workspaceSurface, "controls-fullscreen-ring");
            check(setting !== null && setting.visible && setting.interactive
                  && setting.value === "A few seconds" && setting.hint === "a few seconds · always",
                  "the fullscreen ring control is missing or does not say a few seconds");
            check(sharedState.fullscreenRingFixturePath
                  === "/home/fixture/.config/hyperlab/fullscreen-ring",
                  "the fullscreen ring setting is another file");
            function wrote(expected, what) {
                check(JSON.stringify(sharedState.fullscreenRingFixtureWrites) === JSON.stringify(expected),
                      what + " wrote " + JSON.stringify(sharedState.fullscreenRingFixtureWrites));
            }
            function kept(what) {
                check(fullscreenFrame.visible && !label.visible && sharedState.fullscreenFrame.stays
                      && setting.value === "Always",
                      what + " did not keep the ring, or the control reads " + setting.value);
            }
            wrote([], "opening the page");
            setting.activated();
            wrote(["always\\n"], "choosing Always");
            check(!fullscreenFrame.visible && setting.value === "A few seconds",
                  "the control showed a choice before the file was read back");
            sharedState.fullscreenRingFixtureLoad("always\\n");
            kept("the setting always");
            setting.activated();
            wrote(["always\\n", "brief\\n"], "choosing a few seconds");
            kept("the setting always, until the file is read back,");
            sharedState.fullscreenRingFixtureLoad("brief\\n");
            check(!fullscreenFrame.visible && setting.value === "A few seconds",
                  "the setting brief kept the ring, or the control reads " + setting.value);
            // Content the shell cannot read keeps the ring, and so does a
            // file it may not read. The control then offers a few seconds.
            for (const raw of ["sometimes", "", "Always", "brief always"]) {
                sharedState.fullscreenRingFixtureLoad(raw);
                kept("the setting " + JSON.stringify(raw));
                sharedState.fullscreenRingFixtureLoad("brief\\n");
            }
            sharedState.fullscreenRingFixtureFailed(3);
            kept("a setting that cannot be read");
            setting.activated();
            wrote(["always\\n", "brief\\n", "brief\\n"], "a press over an unreadable setting");
            sharedState.fullscreenRingFixtureFailed(2);
            check(!fullscreenFrame.visible && setting.value === "A few seconds",
                  "without the file the setting is not a few seconds");
            // Brief while the keyboard does not follow: the control says so.
            light(false, "rgb-mode-off");
            check(fullscreenFrame.visible && setting.value === "Always, for now"
                  && setting.hint === "Keyboard lighting is off",
                  "the control does not say why the ring stays: " + setting.value + ", " + setting.hint);
            light(true, "focus-trust");
            sharedSurfaces.closeWorkspace();

            // A lock and its unlock between two polls, over the same guest.
            // The lock takes the colour off the keyboard, so nothing read or
            // written before it lets the ring go when the guest is back.
            const cueBefore = sharedState.fullscreenCueSerial;
            const lockedAt = Date.now() / 1000;
            function lightAt(seconds, changes) {
                sharedState.applyKeyboardLight(
                    JSON.stringify(record(Object.assign({ "written_at": lockedAt + seconds }, changes))),
                    lockedAt + seconds);
            }
            function ringed(what) {
                check(fullscreenFrame.visible && !label.visible && sharedState.fullscreenFrame.stays
                      && !sharedState.keyboardLight.follows
                      && sharedState.keyboardLightWords().length > 0,
                      what + " let the ring go");
            }
            sharedState.keyboardSince = lockedAt - 10;  // Its cue is long over.
            lightAt(-0.5);
            check(!fullscreenFrame.visible, "the ring is there before the lock");
            check(session.locking() === "dismissed", "the lock notice was not taken in");
            ringed("the lock notice");
            check(sharedState.keyboardLight.reason === "session-locked",
                  "after the lock notice the keyboard reads " + sharedState.keyboardLight.reason);
            lightAt(-0.2);
            ringed("a reading from before the lock that came late");
            lightAt(2);
            ringed("a reading from between the notice and the locker");
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            ringed("the same guest reported again");
            // Unlocked after seven seconds, the first write refused.
            lightAt(7.1, { "follows": false, "reason": "keyboard-behind",
                           "surface": null, "machine": "", "network": "" });
            ringed("a refused colour after the unlock");
            lightAt(7.2, { "machine": "other" });
            ringed("another Machine's confirmation after the unlock");
            lightAt(2);
            ringed("the reading from before the locker, again,");
            lightAt(7.5);
            check(!fullscreenFrame.visible && sharedState.keyboardLight.follows
                  && sharedState.fullscreenCueSerial === cueBefore,
                  "a confirmation from after the unlock did not let the ring go");
            // Tiled too: the page must not call a reading from before current.
            focus(901, "looking-glass-client", "0x21", false);
            answer(real.dev);
            session.locking();
            lightAt(0);
            check(!sharedState.keyboardLight.follows,
                  "behind a lock a tiled guest kept its keyboard reading");
            sharedState.keyboardLockedUntil = 0;

            // The host's clock corrected backwards. The service dates the
            // record on that clock: one it stopped renewing must not become
            // young again, and one it renews still counts.
            const clockShift = sharedState.wallFixtureShift;
            const stepAt = Date.now() / 1000;
            function clockAt(seconds) {
                sharedState.wallFixtureShift = clockShift + seconds * 1000;
            }
            function dated(seconds) {
                sharedState.applyKeyboardLight(JSON.stringify(record({ "written_at": stepAt + seconds })),
                                               sharedState.wallNow() / 1000);
            }
            function old(what) {
                check(sharedState.keyboardLight.reason === "keyboard-status-stale" && fullscreenFrame.visible,
                      what + " let the ring go: " + sharedState.keyboardLight.reason);
            }
            function current(what) {
                check(sharedState.keyboardLight.follows && !fullscreenFrame.visible,
                      what + " did not let the ring go: " + sharedState.keyboardLight.reason);
            }
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            expire();
            sharedState.keyboardSince = stepAt - 1000;  // Its cue is long over.
            dated(-1);
            current("a fresh record");
            clockAt(40);
            dated(-1);
            old("a record 41 s old");
            clockAt(5);
            dated(-1);
            old("a clock step back over a record nobody renews");
            sharedState.applyKeyboardLight(null, sharedState.wallNow() / 1000);
            dated(-1);
            old("the same record, missing for one reading,");
            dated(4);
            current("a record renewed after the step back");
            // First read when it was 20 s old: those seconds count too.
            clockAt(24);
            dated(3.5);
            current("a record 20 s old");
            clockAt(36);
            sharedState.clockNow();
            clockAt(26);
            dated(3.5);
            old("a clock step back over a record already 20 s old when first read");
            // The marks a record is compared with are on the clock it is
            // dated on: a cue and a lock after a step back wait for the next
            // record, not for the clock to catch up.
            clockAt(-60);
            focus(923, "looking-glass-client", "0x23", true);
            answer(Object.assign({}, real.dev, { "pid": 923 }));
            expire();
            clockAt(-58);
            dated(-58.5);
            current("the first record of a cue after a clock step back");
            session.locking();
            clockAt(-50);
            dated(-50.5);
            current("the first record after a lock and a clock step back");
            clockAt(0);
            sharedState.keyboardLockedUntil = 0;

            // "Show networks": brief, held until the next press, then off.
            // A proven Host window shows its grey with the label as well.
            focus(920, "foot", "0x20", true, true);
            answer(real.host);
            check(!fullscreenFrame.visible, "a proven Host window got the ring");
            check(networks.show() === "brief" && fullscreenFrame.visible && label.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("host"))
                  && words.text === "Host",
                  "Show networks did not show the Host window's grey");
            fire(showClock);
            check(sharedState.networksShown === "off" && !fullscreenFrame.visible,
                  "Show networks did not go by itself");
            networks.show();
            const briefSerial = sharedState.networksSerial;
            check(showClock.running && networks.show() === "held" && !showClock.running,
                  "a second press did not keep the networks and stop the clock");
            sharedState.networksExpired(briefSerial);
            sharedState.networksExpired(sharedState.networksSerial);
            check(sharedState.networksShown === "held" && fullscreenFrame.visible,
                  "held networks went by themselves");
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            light(true, "focus-trust");
            expire();
            check(fullscreenFrame.visible && label.visible
                  && Qt.colorEqual(ring.border.color, sharedTheme.provenanceColor("dev")),
                  "held networks did not show the guest's ring");
            light(true, "focus-trust");
            check(networks.show() === "off" && !showClock.running,
                  "a third press did not end the networks");
            check(!fullscreenFrame.visible, "the ring stayed after the networks were hidden");
            sharedState.applyKeyboardLight(null, now);

            // A non-boolean fullscreen field makes the focus source unavailable.
            sharedState.applyFocusPayload(JSON.stringify({
                "pid": 901, "app_id": "x", "window_id": "0x21", "fullscreen": "yes" }));
            check(sharedState.focusSourceState === "unavailable", "a malformed fullscreen field was accepted");
"""

# Only the words give way to host commands on this output (ADR 0039).
FULLSCREEN_LABEL = FULLSCREEN_FIXTURE + """
            function focusedOn(output) {
                sharedState.applyWorkspacePayload(output === null ? "unreadable" : JSON.stringify({
                    "active": 2, "output": output, "occupied": [1, 2, 5], "urgent": [5] }));
            }
            // The output of the one frame the harness holds.
            function frameOn(output) {
                fullscreenFrame.screen = output === null ? null : { "name": output };
            }
            function ask() {
                return sharedSurfaces.requestConfirmation({
                    kind: "machine", actionId: "force-stop",
                    targetId: "fixture-001", targetName: "fixture-001",
                    title: "Force stop this machine?", targetProvenance: "dev",
                    consequence: "Force stop cuts power to the guest.",
                    confirmLabel: "Force stop", requiresName: true, generation: 1 });
            }
            const ring = window.find(fullscreenFrame, "fullscreen-frame-ring");
            const label = window.find(fullscreenFrame, "fullscreen-frame-label");
            const words = window.find(fullscreenFrame, "fullscreen-frame-words");
            const badge = window.find(rail, "provenance-badge");
            const networks = ipcTarget("networks");
            const cueClock = sharedState.fixtureCueClock;
            const showClock = sharedState.fixtureNetworksClock;
            check(ring !== null && label !== null && words !== null && badge !== null
                  && networks !== null && typeof networks.show === "function",
                  "the scenario lost the ring, its label, the bar's badge or the Show networks receiver");
            if (window.firstFailure >= 0) { Qt.exit(@@BASE@@ + window.firstFailure); return; }
            // The ring as ADR 0039 draws it, whatever happens to its words.
            function ringIs(colour) {
                const first = ring.mapToItem(fullscreenFrame, 0, 0);
                const last = ring.mapToItem(fullscreenFrame, ring.width, ring.height);
                return fullscreenFrame.visible && ring.visible && ring.opacity === 1
                    && first.x === 0 && first.y === 0 && fullscreenFrame.width > 0
                    && last.x === fullscreenFrame.width && last.y === fullscreenFrame.height
                    && ring.border.width === sharedTokens.fullscreenRing
                    && Qt.colorEqual(ring.border.color, colour);
            }
            function says(text) {
                return label.visible && words.text === text;
            }
            const devColour = sharedTheme.provenanceColor("dev");
            const devWords = real.dev.domain + " · " + sharedTheme.provenanceLabel("dev");
            const unknownColour = sharedTheme.textPrimary;
            check(!Qt.colorEqual(devColour, unknownColour), "the fixture network has the Unknown tone");

            // A verified guest in fullscreen, with "Show networks" held.
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            networks.show();
            check(networks.show() === "held" && ringIs(devColour) && says(devWords),
                  "held networks did not show a fullscreen guest's ring with its label");

            check(sharedSurfaces.showOsd("audio", "") && osd.visible && says(devWords),
                  "a passive volume display took the label away");

            // The panel leaves the ring and the name in the bar alone.
            check(ipcTarget("panel").system() === "open" && systemPanel.visible && !label.visible,
                  "the label is drawn over the open system panel");
            check(ringIs(devColour), "the system panel took the guest's ring or its colour away");
            check(sharedState.focusedProvenance.domain === real.dev.domain
                  && badge.provenance.domain === real.dev.domain
                  && window.visibleText(badge, real.dev.domain),
                  "the open panel changed the window the bar names");
            check(!window.visibleText(systemPanel, real.dev.domain),
                  "the system panel repeated the Machine name");
            ipcTarget("panel").dismiss();
            check(says(devWords) && ringIs(devColour),
                  "closing the panel under held networks did not bring the label back");

            // The launcher, in each of its modes.
            for (const mode of ["", "clipboard", "keys"]) {
                sharedSurfaces.openLauncher("", mode);
                check(launcher.visible && sharedSurfaces.launcherMode === mode && !label.visible,
                      "the label is drawn over the open launcher");
                check(ringIs(devColour), "the launcher took the guest's ring or its colour away");
                sharedSurfaces.closeLauncher();
                check(says(devWords),
                      "closing the launcher under held networks did not bring the label back");
            }

            // Only the question inside the workspace counts.
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", 1);
            check(says(devWords), "the product's window without a question took the label away");
            check(ask() && window.visibleText(workspaceSurface, "Force stop this machine?")
                  && !label.visible,
                  "the label is drawn over an open question");
            check(ringIs(devColour), "a question took the guest's ring or its colour away");
            sharedSurfaces.cancelConfirmation();
            check(says(devWords), "a cancelled question did not bring the label back");
            check(ask() && !label.visible && sharedSurfaces.submitConfirmation() !== null
                  && says(devWords),
                  "an answered question did not bring the label back");

            // The guest is on the external display. Switch the panel between outputs.
            focusedOn("HDMI-A-1");
            frameOn("HDMI-A-1");
            check(says(devWords) && ringIs(devColour),
                  "the ring and its label did not follow the focused output");
            sharedSurfaces.openSystemPanel("eDP-1");
            check(systemPanel.visible && !systemPanelExternal.visible && says(devWords),
                  "a panel on another output took the label away");
            sharedSurfaces.openSystemPanel("HDMI-A-1");
            check(systemPanelExternal.visible && !systemPanel.visible && !label.visible
                  && ringIs(devColour),
                  "the label is drawn over a panel on the second output");
            sharedSurfaces.openLauncher("eDP-1");
            check(launcher.visible && !sharedSurfaces.systemPanelOpen && says(devWords),
                  "a launcher on another output took the label away");
            sharedSurfaces.closeLauncher();

            // A question belongs to its window. Changing focus leaves it
            // there, moving the window carries the question with it.
            focusedOn("eDP-1");
            frameOn("eDP-1");
            check(ask() && !label.visible, "the label is drawn over a question on the first output");
            focusedOn("HDMI-A-1");
            frameOn("HDMI-A-1");
            check(sharedSurfaces.activeOutput === "HDMI-A-1" && sharedSurfaces.confirmation !== null
                  && says(devWords),
                  "a question on another output took the label away");
            workspaceSurface.screen = { "name": "HDMI-A-1" };
            check(!label.visible && ringIs(devColour),
                  "moving a question onto this output left the label over it");
            workspaceSurface.screen = { "name": "eDP-1" };
            check(says(devWords), "moving a question away did not bring the label back");
            sharedSurfaces.cancelConfirmation();
            check(ask() && says(devWords), "a new question followed focus to the wrong output");
            // With no focused output known every output draws the ring, and
            // only the one that holds the question loses the words.
            focusedOn(null);
            check(sharedState.focusedOutput === "" && says(devWords),
                  "a question on another output took the label away while the focused output is unknown");
            frameOn("eDP-1");
            check(!label.visible && ringIs(devColour),
                  "the label is drawn over a question while the focused output is unknown");
            sharedSurfaces.cancelConfirmation();
            check(says(devWords), "the question's end did not bring the label back");

            // An unknown output on either side cannot rule out overlap.
            frameOn(null);
            check(says(devWords) && ringIs(devColour),
                  "a frame that cannot name its output lost its label with nothing open");
            sharedSurfaces.openSystemPanel("HDMI-A-1");
            check(!label.visible && ringIs(devColour),
                  "a frame that cannot name its output drew the label while a panel is open");
            sharedSurfaces.closeSystemPanel();
            frameOn("HDMI-A-1");
            workspaceSurface.screen = null;
            check(ask() && !label.visible && ringIs(devColour),
                  "a question without a screen guessed the first live output");
            sharedSurfaces.cancelConfirmation();
            workspaceSurface.screen = { "name": "eDP-1" };
            const live = sharedSurfaces.liveOutputs;
            sharedSurfaces.liveOutputs = [];
            check(sharedSurfaces.activeOutput === "" && ask() && !label.visible && ringIs(devColour),
                  "a question that cannot name its output left the label on the second output");
            frameOn("eDP-1");
            check(!label.visible && ringIs(devColour),
                  "a question that cannot name its output left the label on the first output");
            sharedSurfaces.cancelConfirmation();
            sharedSurfaces.liveOutputs = live;
            check(says(devWords), "the label did not come back with the outputs");
            // The screen of an open question disappears before the window moves.
            check(ask() && !label.visible, "the label is drawn over a question asked on this output");
            frameOn("HDMI-A-1");
            check(says(devWords), "a question on the first output took the label away on the second");
            sharedSurfaces.liveOutputs = ["HDMI-A-1"];
            check(sharedSurfaces.confirmation !== null && !label.visible && ringIs(devColour),
                  "a question whose output has gone left the label");
            sharedSurfaces.liveOutputs = live;
            check(says(devWords), "the question's output came back and the label did not");
            sharedSurfaces.cancelConfirmation();
            frameOn("eDP-1");
            // A missing or malformed list cannot rule out overlap either.
            for (const broken of [null, undefined, "eDP-1", ({ "eDP-1": true })]) {
                sharedState.commandSurfaceOutputs = broken;
                check(!label.visible && ringIs(devColour),
                      "a list of open surfaces that cannot be read left the label");
            }
            sharedState.commandSurfaceOutputs = sharedSurfaces.commandSurfaceOutputs;
            check(sharedState.commandSurfaceOutputs.length === 0 && says(devWords),
                  "the label did not come back with a readable list");

            // A window the host cannot place, with the ring's own cue: the
            // panel takes the words and leaves the Unknown ring.
            focusedOn("eDP-1");
            check(networks.show() === "off" && cueClock.running && says(devWords),
                  "the guest's own cue is not running under the networks");
            fire(cueClock);
            check(!label.visible && ringIs(devColour), "the guest's cue did not end with its clock");
            focus(910, "foot", "0x10", true);
            answer(Object.assign({}, real.windows.foot, { "transport_refusal": "ssh-peer-unproven" }));
            const unknownWords = "Not verified · An SSH connection's destination cannot be proven";
            check(ringIs(unknownColour) && says(unknownWords) && cueClock.running,
                  "a window that is not verified did not get the Unknown ring with its label");
            const cue = sharedState.fullscreenCueSerial;
            sharedSurfaces.openSystemPanel("");
            check(systemPanel.visible && !label.visible,
                  "the label of a window that is not verified is drawn over the open panel");
            check(ringIs(unknownColour) && !sharedState.fullscreenFrame.resolved,
                  "the panel took the ring or its Unknown tone away from a window that is not verified");
            // Closed while the cue still runs: the same cue shows its words
            // again. Closed after it ended: nothing comes back.
            sharedSurfaces.closeSystemPanel();
            check(says(unknownWords) && cueClock.running,
                  "closing the panel while the cue runs did not bring its label back");
            sharedSurfaces.openSystemPanel("");
            fire(cueClock);
            check(!sharedState.fullscreenCue && !label.visible && ringIs(unknownColour),
                  "the cue did not end under the open panel");
            sharedSurfaces.closeSystemPanel();
            check(!label.visible && !sharedState.fullscreenCue && !cueClock.running,
                  "closing the panel after the cue had ended brought the label back");
            check(sharedState.fullscreenCueSerial === cue,
                  "a surface that opened or closed began another cue");
            check(ringIs(unknownColour), "the ring of a window that is not verified went with the panel");
            // The four seconds of "Show networks" end under the launcher.
            check(networks.show() === "brief" && says(unknownWords),
                  "Show networks did not show the label for a few seconds");
            sharedSurfaces.openLauncher("");
            fire(showClock);
            sharedSurfaces.closeLauncher();
            check(sharedState.networksShown === "off" && !label.visible && ringIs(unknownColour),
                  "closing the launcher after Show networks had ended brought the label back");
            // And the cue of a verified guest ends under a question.
            focus(901, "looking-glass-client", "0x21", true);
            answer(real.dev);
            check(says(devWords) && cueClock.running, "a verified guest did not get its cue");
            check(ask() && !label.visible && ringIs(devColour),
                  "the label of the guest's cue is drawn over an open question");
            fire(cueClock);
            sharedSurfaces.cancelConfirmation();
            check(!label.visible && ringIs(devColour),
                  "closing the question after the cue had ended brought the label back");
            sharedSurfaces.closeWorkspace();

            // With the cue over, only held networks can bring back the label.
            networks.show();
            check(networks.show() === "held" && says(devWords),
                  "held networks did not show the label again");
            sharedSurfaces.openSystemPanel("");
            sharedSurfaces.closeSystemPanel();
            check(!sharedState.fullscreenCue && says(devWords) && ringIs(devColour),
                  "closing the panel lost held networks after cue expiry");

            // Leave the panel open for the optional offscreen capture. The
            // fullscreen window covers the desktop and the rail.
            sharedSurfaces.openSystemPanel("");
            check(systemPanel.visible && !label.visible && ringIs(devColour),
                  "the photographed state has a label over the panel or no ring");
            Qt.createQmlObject('import QtQuick; Rectangle { anchors.fill: parent; z: 1;'
                               + ' color: "#14171c" }', window.contentItem, "guestWindow");
            systemPanel.z = 2;
            fullscreenFrame.z = 3;
"""

LAUNCHER_OPEN = """
            sharedSurfaces.openLauncher("");
            launcher.query = "f";
            check(launcher.visible, "the launcher is not visible");
"""

PANEL_OPEN = """
            sharedState.applyKeyboardLayout("it");
            sharedState.applyThemeName("trust-model");
            sharedState.applyWallpaperMode("product");
            sharedSurfaces.openSystemPanel("");
            check(systemPanel.visible, "the system panel is not visible");
            const themeRow = find(systemPanel, "system-theme-status");
            check(themeRow !== null && themeRow.visible && themeRow.value === "Trust Model"
                  && !themeRow.actionable && !themeRow.activeFocusOnTab,
                  "the system panel's sole theme must read as status");
"""

AMBIENT_MOTION = r"""
            check(sharedState.ambientMotion, "ambient motion is not on before its file is read");
            for (const [raw, on] of [[null, true], ["0", false], ["false\n", false], ["1\n", true],
                                     ["true", true], [" 0 ", false], ["", false], ["yes", false],
                                     ["on", false]]) {
                sharedState.applyAmbientMotion(raw);
                check(sharedState.ambientMotion === on, "ambient-motion file content read wrongly");
            }
            sharedState.applyAmbientMotion(null);
            sharedSurfaces.openSystemPanel("");
            const row = find(systemPanel, "system-ambient-motion");
            check(row !== null && row.visible && row.value === "On", "Ambient motion row missing or wrong");
            if (row) row.activated();
            check(JSON.stringify(sharedState.ambientMotionFixtureWrites) === JSON.stringify(["0\n"]),
                  "turning ambient motion off did not write 0");
            check(sharedState.ambientMotion && row.value === "On",
                  "the row showed a value before the file was read back");
            sharedState.applyAmbientMotion("0\n");
            check(row.value === "Off", "the row does not show the setting read back");
            row.activated();
            check(JSON.stringify(sharedState.ambientMotionFixtureWrites) === JSON.stringify(["0\n", "1\n"]),
                  "turning ambient motion on did not write 1");
            check(sharedActions.invoked.length === 0, "the ambient motion row invoked a host action");
"""

CONFIRM_OPEN = """
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001", 1);
            sharedSurfaces.requestConfirmation({
                kind: "machine", actionId: "force-stop",
                targetId: "fixture-001", targetName: "fixture-001",
                title: "Force stop this machine?",
                targetProvenance: "dev",
                consequence: "Force stop cuts power to the guest without "
                    + "asking it to shut down. Unsaved guest data is lost, "
                    + "and its devices may need to be attached again.",
                confirmLabel: "Force stop",
                requiresName: true, generation: 1
            });
            check(sharedSurfaces.confirmation !== null,
                  "the confirmation is not armed");
"""


# shell.qml is stubbed in the harness, so the root wiring the harness mirrors
# is pinned here: keyboard/IPC transients resolve through the observed focused
# output, capability replies go through ShellState's correlation, and only the
# result of the action an OSD reports on can settle it.
MACHINE_VERIFICATION = r"""
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-000");
            const details = find(workspaceSurface, "machine-provisioning-details");
            // The reading says "Not verified yet" (hyperlabctl's words); the
            // pane says what it means for a setup check, and keeps "Not
            // verified" for a window whose owner is unknown.
            check(sharedState.machineById("fixture-000").provisioning.text === "Not verified yet",
                  "the fixture no longer reads as hyperlabctl writes it: the check is empty");
            check(details && details.visible && details.text === "Setup not checked\n"
                  + "hyperlabctl machine verify-existing fixture-000 --asserted-earlier-steps",
                  "a Machine without a receipt does not read Setup not checked with its command");
            function texts(item) {
                if (!item || item.visible === false) return [];
                let found = [item.text, item.title, item.hint, item.description, item.disabledReason]
                    .filter(value => typeof value === "string" && value.length > 0);
                for (const child of item.children || []) found = found.concat(texts(child));
                return found;
            }
            function saysNotVerified() {
                return texts(workspaceSurface).some(value => /not verified/i.test(value));
            }
            // What the pane and the cards say on the screen, not what their
            // source holds: a label that hyperlabctl wrote is a text of the
            // pane once the pane shows it.
            function described(item, found) {
                if (!item || item.visible === false) return found;
                if (typeof item.setupNote === "string" || String(item.objectName).startsWith("machine-tile-"))
                    return found.concat(texts(item));
                for (const child of item.children || []) found = described(child, found);
                return found;
            }
            function jargon() {
                return described(workspaceSurface, []).filter(value => /@@JARGON@@/i.test(value));
            }
            check(described(workspaceSurface, []).indexOf("Setup not checked") >= 0
                  && described(workspaceSurface, []).indexOf("Verify") >= 0
                  && described(workspaceSurface, []).indexOf("fixture-005") >= 0,
                  "the words of the pane and of the cards could not be told from the rest: the check is empty");
            // The note of a row, not the status line of another Machine's card.
            function notChecked() {
                return texts(workspaceSurface).filter(value => value === "setup not checked");
            }
            // The note beside Start and Looking Glass for the selected Machine.
            function notes() {
                const start = find(workspaceSurface, "machine-power-start");
                const glass = find(workspaceSurface, "machine-connect-looking-glass");
                return [start ? start.hint : "", glass ? glass.hint : ""].join(" | ");
            }
            check(texts(workspaceSurface).indexOf("Setup not checked") >= 0,
                  "the words of the pane and the tiles could not be read: the check is empty");
            check(!saysNotVerified(), "a setup that was never checked reads Not verified");
            const verify = find(workspaceSurface, "machine-verify-provisioning");
            check(verify && verify.visible && verify.enabled && verify.title === "Verify"
                  && verify.hint === "password needed",
                  "the one Verify action is unavailable or does not say it asks for the password");
            const explained = find(workspaceSurface, "machine-verify-explanation");
            check(sharedState.machineById("fixture-000").provisioning.checks[0] === "Domain matches spec",
                  "the fixture no longer names the check as hyperlabctl writes it: the check is empty");
            check(explained && explained.visible && explained.text
                  === "Verify checks: Machine matches its definition, SSH with the pinned key, "
                  + "Guest execution disabled. "
                  + "When every check passes, it records the earlier steps as set up by hand. "
                  + "It asks for the administrator password.",
                  "the pane does not say what Verify checks and records");
            check(jargon().length === 0,
                  "a Machine whose setup was not checked is described in the words of the code: "
                  + jargon().join(" | "));
            const closing = find(workspaceSurface, "machine-close-access");
            check(closing && !closing.visible, "close-access was offered before a verification found access open");
            // Start and Looking Glass warn, never refuse.
            const start = find(workspaceSurface, "machine-power-start");
            const glass = find(workspaceSurface, "machine-connect-looking-glass");
            check(start && start.hint === "setup not checked"
                  && glass && glass.enabled && glass.hint === "setup not checked",
                  "Start or Looking Glass on a Machine whose setup was not checked has no note, or is refused");
            if (verify) verify.activate();
            check(sharedMachineActions.operations.join(",") === "verify-existing:fixture-000",
                  "verification was not dispatched for the selected Machine");
            // A verification that found the access open offers close-access
            // next, behind its own confirmation, and Verify again.
            sharedSurfaces.selectMachine("fixture-003");
            const open = find(workspaceSurface, "machine-provisioning-details");
            check(open && open.text === "Provisioning incomplete: step 3 of 3 (Guest execution disabled)\n"
                  + "hyperlabctl machine close-access fixture-003",
                  "the open access result does not give its next command");
            const finding = find(workspaceSurface, "machine-access-finding");
            check(finding && finding.visible
                  && finding.text === "Access is still open: close-access has not run on this Machine.",
                  "the open access result is not said in one sentence");
            const next = find(workspaceSurface, "machine-close-access");
            check(next && next.visible && next.enabled && next.title === "Close access",
                  "close-access is not offered after a verification found access open");
            check(find(workspaceSurface, "machine-verify-provisioning").visible,
                  "Verify is not offered again after a failed verification");
            // The check ran and failed: nothing says it never ran.
            check(notes() === "setup not complete | setup not complete" && notChecked().length === 0,
                  "a setup whose check failed is called not checked: " + notes());
            if (next) next.activate();
            const asked = sharedSurfaces.confirmation;
            check(asked !== null && asked.actionId === "close-access" && asked.targetId === "fixture-003"
                  && asked.confirmLabel === "Close access" && asked.requiresName === false
                  && asked.consequence.indexOf("Verify again") >= 0,
                  "close-access ran without its own confirmation");
            check(sharedMachineActions.operations.join(",") === "verify-existing:fixture-000",
                  "close-access was dispatched before it was confirmed");
            find(workspaceSurface, "confirmation-confirm").activate();
            check(sharedSurfaces.confirmation === null
                  && sharedMachineActions.operations.join(",")
                     === "verify-existing:fixture-000,close-access:fixture-003",
                  "a confirmed close-access did not run once on its own Machine");
            // Verified with the operator's assertion: set up by hand, nothing to do.
            sharedSurfaces.selectMachine("fixture-004");
            const hand = find(workspaceSurface, "machine-provisioning-details");
            check(hand && hand.text === "Setup checked · done by hand" && !saysNotVerified(),
                  "an asserted verification does not read Setup checked, done by hand");
            check(!find(workspaceSurface, "machine-verify-provisioning").visible
                  && !find(workspaceSurface, "machine-close-access").visible
                  && !find(workspaceSurface, "machine-access-finding").visible
                  && find(workspaceSurface, "machine-power-start").hint === "run",
                  "a verified Machine still offers Verify, close-access or the unverified note");
            // A Machine that is shut off and not verified starts at once: the
            // note neither disables Start nor asks anything first.
            sharedMachineActions.capabilityVerbs = Object.assign({}, sharedMachineActions.capabilityVerbs,
                {start: {available: true, reason: ""}});
            sharedSurfaces.selectMachine("fixture-005");
            const stopped = find(workspaceSurface, "machine-power-start");
            check(stopped && stopped.enabled && stopped.hint === "setup not checked" && !saysNotVerified(),
                  "Start on a Machine that is shut off and was not checked is refused or has no note");
            if (stopped) stopped.activate();
            check(sharedSurfaces.confirmation === null
                  && sharedMachineActions.operations.slice(2).join(",") === "start:fixture-005",
                  "Start on an unverified Machine did not run at once");
            // A stopped run resumes with the provisioner, in the checkout,
            // whose path the pane never prints; it is not verified instead.
            sharedSurfaces.selectMachine("fixture-001");
            const resumed = find(workspaceSurface, "machine-provisioning-details");
            check(resumed && resumed.visible && resumed.text
                  === "Provisioning incomplete: step 3 of 6 (Apply the profile and set the password)\n"
                  + "Start fixture-001, then resume:\ncd <checkout> && privatestack-machine-provision fixture-001 --from 3",
                  "the resume command is missing from Details or names the checkout");
            const offered = find(workspaceSurface, "machine-verify-provisioning");
            check(offered && !offered.visible, "a stopped provisioning run offered verification");
            check(notes() === "setup not complete | setup not complete" && notChecked().length === 0,
                  "a setup that stopped half way is called not checked: " + notes());
            sharedSurfaces.selectMachine("fixture-002");
            const legacy = find(workspaceSurface, "machine-provisioning-details");
            check(legacy && legacy.visible && legacy.text
                  === "Provisioning incomplete: step 2 of 3 (Inventory)\n"
                  + "cd <checkout> && privatestack-machine-provision fixture-002 --from 2",
                  "Details exposed the legacy checkout path");
            // Evidence that cannot be read is unknown, in the same words.
            const unread = sharedState.machines.map(row => row.name === "fixture-002"
                ? Object.assign({}, row, {provisioning: {status: "unknown", receipt: "unreadable",
                    text: "Provisioning unknown", resume: null}}) : row);
            sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines: unread}));
            sharedSurfaces.selectMachine("fixture-002");
            check(find(workspaceSurface, "machine-provisioning-details").text === "Setup unknown"
                  && texts(workspaceSurface).filter(value => value === "Setup unknown").length === 2
                  && !saysNotVerified(),
                  "a setup that cannot be read does not read Setup unknown in Details and on its tile");
            check(notes() === "setup unknown | setup unknown" && notChecked().length === 0,
                  "a setup that cannot be read is called not checked: " + notes());
            // hyperlabctl names some of its checks for the code. A check that
            // failed is shown on the card and in Details, and the list of
            // checks under Verify: none of them in those words.
            const written = @@JARGON_LABELS@@;
            check(written.indexOf("Domain matches spec") >= 0,
                  "no label of hyperlabctl is written for the code: the check is empty");
            for (const label of written) {
                const failed = sharedState.machines.map(row => row.name === "fixture-002"
                    ? Object.assign({}, row, {provisioning: {status: "incomplete", receipt: "verification-failed",
                        step: 1, text: "Provisioning incomplete: step 1 of 3 (" + label + ")",
                        checks: written.concat(["SSH with the pinned key"]),
                        resume: "hyperlabctl machine verify-existing fixture-002 --asserted-earlier-steps"}}) : row);
                sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines: failed}));
                sharedSurfaces.selectMachine("fixture-002");
                check(sharedState.machineById("fixture-002").provisioning.text.indexOf(label) >= 0
                      && find(workspaceSurface, "machine-provisioning-details").text.indexOf("step 1 of 3") >= 0
                      && find(workspaceSurface, "machine-verify-explanation").visible,
                      "the failed check is not on the screen: the check is empty");
                check(jargon().length === 0,
                      "a check hyperlabctl names for the code reaches the screen as written: "
                      + jargon().join(" | "));
                if (label !== "Domain matches spec") continue;
                const said = "Provisioning incomplete: step 1 of 3 (Machine matches its definition)";
                check(find(workspaceSurface, "machine-provisioning-details").text === said + "\n"
                      + "hyperlabctl machine verify-existing fixture-002 --asserted-earlier-steps"
                      && texts(workspaceSurface).filter(value => value === said).length === 1
                      && find(workspaceSurface, "machine-verify-explanation").text
                         .indexOf("Verify checks: Machine matches its definition, ") === 0,
                      "the check that compares a Machine with its definition is not said in the pane's words");
            }
"""


# What a press loses is said before it is sent (contracts 1, 3 and the shared
# question's network): the rows are activated as a click activates them, and
# the question is answered with its own buttons.
MACHINE_QUESTIONS = r"""
            sharedSurfaces.openWorkspace("machines");
            const sent = () => sharedMachineActions.operations.join(",");
            const row = name => find(workspaceSurface, name);
            function select(name) {
                sharedSurfaces.selectMachine(name, sharedState.machinesGeneration);
            }
            function press(machine, name) {
                select(machine);
                const target = row(name);
                check(target !== null && target.visible && target.enabled, "a row is not offered: " + name);
                if (target) target.activate();
                return sharedSurfaces.confirmation;
            }
            const surface = name => find(workspaceSurface, name);
            function shown(item) {
                for (let node = item; node; node = node.parent) if (node.visible === false) return false;
                return item !== null;
            }
            // The network stands beside the name: on its line, after it.
            function networkShown(machine, identity, word) {
                const name = surface("confirmation-target-name"), tag = surface("confirmation-network");
                if (!name || !tag || !shown(name) || !shown(tag)) return false;
                // Both are laid out with the next frame, which this does not wait for.
                tag.forceLayout();
                tag.parent.forceLayout();
                const at = tag.mapToItem(name, 0, 0);
                return name.text === machine && tag.identity === identity && tag.word === word
                    && visibleText(tag, word) && at.x >= name.width
                    && at.y >= -0.5 && at.y + tag.height <= name.height + 0.5;
            }
            const loss = "It is a throwaway Machine: everything in it is deleted.";
            const maybe = "It is a throwaway Machine: everything in it may be deleted.";
            const force = "Force stop cuts power to the guest without asking it to shut down. "
                + "Unsaved guest data is lost";
            const devices = ", and its devices may need to be attached again.";
            const unread = ". If it has the graphics card, its devices may need to be attached again.";

            // Contract 1. A permanent Machine is shut down at once, as before.
            check(press("perm-01", "machine-power-shutdown") === null && sent() === "shutdown:perm-01",
                  "Shut down on a permanent Machine was not sent at once");

            // A throwaway one asks first, and sends nothing until answered.
            let asked = press("throw-01", "machine-power-shutdown");
            check(sent() === "shutdown:perm-01",
                  "Shut down on a throwaway Machine was sent before the question was answered");
            check(asked !== null && asked.kind === "machine" && asked.actionId === "shutdown"
                  && asked.targetId === "throw-01" && asked.title === "Shut down throw-01?"
                  && asked.consequence === loss && asked.confirmLabel === "Shut down",
                  "Shut down on a throwaway Machine does not say what is deleted");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            check(visibleText(workspaceSurface, "Shut down throw-01?") && visibleText(workspaceSurface, loss),
                  "the question about a throwaway Machine is not on the screen");
            check(asked.requiresName === false && !shown(surface("confirmation-name"))
                  && surface("confirmation-confirm").enabled,
                  "Shut down on a throwaway Machine asks for its name to be written again");
            check(networkShown("throw-01", "lab", "Offline"),
                  "the question does not show the Machine's network beside its name");
            surface("confirmation-cancel").activate();
            check(sharedSurfaces.confirmation === null && sent() === "shutdown:perm-01",
                  "Cancel sent the shutdown of a throwaway Machine");
            press("throw-01", "machine-power-shutdown");
            surface("confirmation-confirm").activate();
            surface("confirmation-confirm").activate();
            check(sharedSurfaces.confirmation === null && sent() === "shutdown:perm-01,shutdown:throw-01",
                  "answering the question did not send one shutdown to the Machine it named");

            // A runtime that does not say the disk is discarded: possible, not certain.
            for (const name of ["throw-02", "throw-03", "throw-04"]) {
                asked = press(name, "machine-power-shutdown");
                check(asked !== null && asked.consequence === maybe && asked.title === "Shut down " + name + "?",
                      "an unknown discard is promised or passed over in silence: " + name);
                sharedSurfaces.cancelConfirmation();
            }
            check(sent() === "shutdown:perm-01,shutdown:throw-01", "a cancelled question sent a shutdown");

            // A guest reboot keeps the Machine's process and so its disk.
            check(press("throw-01", "machine-power-reboot") === null
                  && sent() === "shutdown:perm-01,shutdown:throw-01,reboot:throw-01",
                  "Reboot guest on a throwaway Machine asked a question about a loss it does not cause");

            // Contract 3. Force stop always asks, with the name to write
            // again and the network; devices only with the card, and the
            // loss of everything only on a throwaway Machine. A card that
            // was not read is neither: the devices are a possibility, said
            // as one. A Machine whose runtime is not the recorded one is
            // such a row, whatever card it has.
            const drifted = sharedState.machineById("throw-02");
            check(drifted !== null && drifted.state === "configuration-drift" && drifted.vfio === null
                  && drifted.runtime_drift === true && drifted.observed_state === "running",
                  "the fixture is not a drifted Machine as the inventory writes it: the check is empty");
            for (const [name, identity, word, consequence] of [
                    ["perm-01", "clean", "Trusted", force + devices],
                    ["plain-01", "services", "Services", force + "."],
                    ["throw-01", "lab", "Offline", force + ". " + loss],
                    ["throw-02", "unclassified", "Unclassified", force + unread + " " + maybe],
                    ["odd-01", "unclassified", "Unclassified", force + unread]]) {
                asked = press(name, "machine-advanced-force-stop");
                check(asked !== null && asked.actionId === "force-stop" && asked.targetId === name
                      && asked.title === "Force stop this machine?" && asked.requiresName === true,
                      "Force stop does not ask with the name to write again: " + name);
                check(asked !== null && asked.consequence === consequence,
                      "the question for force stop names the wrong loss for " + name + ": "
                      + (asked ? asked.consequence : ""));
                check(consequence.includes(devices) === (name === "perm-01")
                      && consequence.includes(unread) === (name === "throw-02" || name === "odd-01")
                      && consequence.includes("devices") === (name !== "plain-01" && name !== "throw-01"),
                      "the fixture no longer tells a card that is there, one that is not and one "
                      + "that was not read: " + name);
                check(networkShown(name, identity, word),
                      "the question for force stop does not show the network of " + name);
                check(shown(surface("confirmation-name")) && !surface("confirmation-confirm").enabled,
                      "Force stop can be confirmed without the name: " + name);
                sharedSurfaces.cancelConfirmation();
            }
            check(sent() === "shutdown:perm-01,shutdown:throw-01,reboot:throw-01",
                  "a question about force stop sent something");
            press("plain-01", "machine-advanced-force-stop");
            surface("confirmation-name").text = "plain-01";
            surface("confirmation-confirm").activate();
            check(sent() === "shutdown:perm-01,shutdown:throw-01,reboot:throw-01,force-stop:plain-01",
                  "a confirmed force stop of a Machine without the card was not sent");

            // A question that is not about a Machine shows no network, and a
            // name too long for one line keeps the title inside the card.
            sharedSurfaces.openWorkspacePage("controls", "session");
            sharedSurfaces.requestConfirmation({ kind: "session", actionId: "session-poweroff",
                targetId: "host", targetName: "This host", targetProvenance: "clean",
                title: "t", consequence: "c",
                confirmLabel: "Power off", requiresName: false, generation: -1 });
            check(shown(surface("confirmation-target-name")) && !shown(surface("confirmation-network")),
                  "a question about the host shows a Machine's network");
            sharedSurfaces.cancelConfirmation();
            sharedSurfaces.openWorkspace("machines");
            asked = press("@@LONG@@", "machine-power-shutdown");
            const title = surface("confirmation-title");
            check(asked !== null && title !== null && title.lineCount > 1
                  && title.contentWidth <= title.width + 0.5,
                  "a long name takes the title of the question out of its card");
            check(shown(surface("confirmation-network")) && surface("confirmation-network").identity === "dev",
                  "a long name takes the network out of the question");
            sharedSurfaces.cancelConfirmation();
"""


def drifted_row(name: str) -> dict:
    """A running disposable Machine with the graphics card, attached to a
    network that is not the recorded one, as the product inventory writes it:
    the row is the record's, and says nothing of the card."""
    from types import SimpleNamespace
    from unittest import mock

    sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))
    from hyperlabctl.commands import machine as inventory

    record = {"id": name, "display_name": name, "resources": {"memory_mb": 8192, "vcpus": 4},
              "lifecycle": "disposable", "device_capability": "vfio", "network_profile": "dirty",
              "gpu_handoff_profile": "fixture", "template": {"id": "fixture"},
              "image": {"id": "fixture", "sha256": "0" * 64}}
    runtime = {"name": name, "state": "running", "managed": True, "product_managed": True,
               "vfio": True, "trust_profile": "lab", "networks": ["lab"]}
    reading = {"status": "finished", "receipt": "finished", "step_ids": ["fixture"],
               "running": False, "text": "Provisioned", "resume": None}
    with (mock.patch.object(inventory, "list_machines", return_value=[record]),
          mock.patch.object(inventory.doc, "build", return_value={"domains": [runtime], "gpu": {}}),
          mock.patch.object(inventory, "machine_provisioning", return_value=reading),
          mock.patch.object(inventory, "image_os_label", return_value="Arch Linux")):
        rows = inventory.build_product_inventory(
            SimpleNamespace(config=SimpleNamespace(repo_root=None)))["machines"]
    if len(rows) != 1 or rows[0].get("runtime_drift") is not True or rows[0].get("vfio") is not None:
        raise SystemExit("HyperLab Quickshell runtime contract: the inventory no longer writes a "
                         "drifted Machine without its card: the fixture is empty")
    return rows[0]


def hyperlabctl_labels() -> set[str]:
    """The labels hyperlabctl can put in a setup reading: the steps of a run
    and the checks of a verification."""
    sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))
    from hyperlabctl import machine_provision as provision

    labels = set(provision.STEP_LABELS.values())
    for workspace in (provision.SERVER_WORKSPACE, "fixture-workstation"):
        for capability, mode in (("vfio", "linux-experimental"), ("standard", "")):
            record = {"device_capability": capability,
                      "presentation": {"workspace_profile": workspace, "looking_glass_mode": mode}}
            labels.add(provision.verify_label(record))
            labels.update(provision.verification_checks(record).values())
    if len(labels) < 12:
        raise SystemExit("HyperLab Quickshell runtime contract: hyperlabctl's labels could not be read")
    return labels


def hyperlabctl_jargon() -> list[str]:
    """Those of hyperlabctl's labels that hold a word of the code."""
    return sorted(label for label in hyperlabctl_labels() if MACHINE_JARGON.search(label))


def question_rows() -> list[dict]:
    """Machines that differ in what a stop loses: lifecycle, what the runtime
    says about the discard, the graphics card and the network."""
    def row(name: str, **facts: object) -> dict:
        return dict(MACHINE_TEMPLATE, name=name, **facts)

    plain = {"vfio": False, "gpu": "No passthrough configured", "gpu_relation": "none",
             "device_profile": "standard"}
    return [
        row("perm-01"),
        row("plain-01", provenance="services", **plain),
        row("throw-01", provenance="lab", lifecycle="disposable", runtime_present=True,
            runtime_drift=False, **plain),
        drifted_row("throw-02"),
        row("throw-03", provenance="lab", lifecycle="disposable", **plain),
        row("throw-04", provenance="lab", lifecycle="disposable", runtime_present=False,
            runtime_drift=False, **plain),
        # The card could not be read: no device is promised, and none is ruled out.
        row("odd-01", provenance="unclassified", vfio=None, gpu="GPU assignment unknown",
            gpu_relation="unknown"),
        row(LONG_NAME, provenance="dev", lifecycle="disposable", runtime_present=True,
            runtime_drift=False, **plain),
    ]


def verification_rows(populated: list[dict]) -> list[dict]:
    """Product Machines as the inventory reads their setup: never checked, a
    stopped run (two forms), access found open, checked by hand, and never
    checked while shut off."""
    return [
        dict(populated[0], product_managed=True,
             provisioning={"status": "unknown", "text": "Not verified yet", "receipt": "missing",
                           "checks": ["Domain matches spec", "SSH with the pinned key", "Guest execution disabled"],
                           "resume": "hyperlabctl machine verify-existing fixture-000 --asserted-earlier-steps"}),
        dict(populated[1], product_managed=True,
             provisioning={"status": "incomplete", "receipt": "failed", "step": 3,
                           "text": "Provisioning incomplete: step 3 of 6 (Apply the profile and set the password)",
                           "resume": "privatestack-machine-provision fixture-001 --from 3"}),
        dict(populated[2], product_managed=True,
             provisioning={"status": "incomplete", "receipt": "failed", "step": 2,
                           "text": "Provisioning incomplete: step 2 of 3 (Inventory)",
                           "resume": "cd '/home/example/old checkout' && privatestack-machine-provision fixture-002 --from 2"}),
        dict(populated[3], product_managed=True,
             provisioning={"status": "incomplete", "receipt": "verification-failed", "step": 3,
                           "text": "Provisioning incomplete: step 3 of 3 (Guest execution disabled)",
                           "reason": "Access is still open: close-access has not run on this Machine.",
                           "next": "close-access", "resume": "hyperlabctl machine close-access fixture-003"}),
        dict(populated[4], product_managed=True,
             provisioning={"status": "verified", "receipt": "verified", "asserted": True,
                           "text": "Verified · set up by hand", "resume": None}),
        dict(populated[5], product_managed=True, state="shut off",
             provisioning={"status": "unknown", "text": "Not verified yet", "receipt": "missing",
                           "resume": "hyperlabctl machine verify-existing fixture-005 --asserted-earlier-steps"}),
    ]


# A live run and a stopped one, in the selected Machine's pane.
MACHINE_PROVISIONING = r"""
            const command = "privatestack-machine-provision";
            function details(name) {
                sharedSurfaces.selectMachine(name);
                return find(workspaceSurface, "machine-provisioning-details");
            }
            function windowRow() { return find(workspaceSurface, "machine-provisioning-operation"); }
            function openRows(item) {
                if (!item || item.visible === false) return [];
                let rows = item.title === "Open operation window" ? [item] : [];
                for (const child of item.children || []) rows = rows.concat(openRows(child));
                return rows;
            }
            sharedMachineActions.activeOperations = {
                "live-01": {id: "a".repeat(32), machine: "live-01", verb: "provision", phase: "running"},
                "hand-01": {id: "b".repeat(32), machine: "hand-01", verb: "start", phase: "running"}};
            sharedSurfaces.openWorkspace("machines");
            const live = details("live-01");
            check(live && live.visible && live.text
                  === "Provisioning: step 1 of 3 (Create and start the domain), running now",
                  "Details do not read a running provisioning as running, or offer a command");
            check(windowRow() !== null, "Details have no Open operation window row");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            let rows = openRows(workspaceSurface);
            check(rows.length === 1 && rows[0] === windowRow() && rows[0].enabled,
                  "a running provisioning does not offer its operation window once");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            rows[0].activate();
            check(sharedMachineActions.viewed.join(",") === "a".repeat(32),
                  "Open operation window did not attach to the provisioning");
            // A domain defined by step 1 is listed while the run goes on.
            check(details("hand-01").text === "Provisioning: step 3 of 6 (Apply the profile), running now",
                  "a running provisioning of a listed Machine offers a command");
            check(windowRow().visible && !windowRow().enabled
                  && windowRow().disabledReason === "The shell tracks no operation window for this run",
                  "a run started outside the shell offers a window it does not have");
            rows = openRows(workspaceSurface);
            check(rows.length === 2 && rows.some(row => row !== windowRow() && row.enabled),
                  "another operation of the Machine lost its window");
            // Stopped: the warning text and the command, no operation window.
            check(details("dead-01").text === "Provisioning incomplete: step 1 of 3 (Create and start the domain)\n"
                  + "cd <checkout> && " + command + " dead-01" && openRows(workspaceSurface).length === 0,
                  "a failed provisioning lost its command or offers a window");
            // Step 2 on reads the guest through its agent: a Machine that is
            // shut off must be started first, a running one must not.
            check(details("off-01").text === "Provisioning incomplete: step 2 of 3 (Inventory)\n"
                  + "Start off-01, then resume:\ncd <checkout> && " + command + " off-01 --from 2",
                  "the resume command of a Machine that is shut off does not say to start it");
            check(details("on-01").text === "Provisioning incomplete: step 2 of 3 (Inventory)\n"
                  + "cd <checkout> && " + command + " on-01 --from 2",
                  "a running Machine is told to start before it resumes");
            check(details("first-01").text === "Provisioning incomplete: step 1 of 3 (Create and start the domain)\n"
                  + "cd <checkout> && " + command + " first-01",
                  "a run that starts again at step 1 asks for a started Machine");
            check(details("check-01").text === "Provisioning incomplete: step 3 of 3 (Guest execution disabled)\n"
                  + "hyperlabctl machine verify-existing check-01 --asserted-earlier-steps",
                  "a failed verification is announced as a run to resume");
"""


def provisioning_rows() -> list[dict]:
    create = "Create and start the domain"

    def row(name: str, state: str, step: int, steps: int, label: str, *, receipt: str = "failed",
            resume: str | None = None, **extra: object) -> dict:
        running = receipt == "running"
        return dict(MACHINE_TEMPLATE, name=name, state=state, product_managed=True, provisioning={
            "status": "incomplete", "receipt": receipt, "running": running, "step": step, "steps": steps,
            "label": label, "resume": resume,
            "text": f"Provisioning incomplete: step {step} of {steps} ({label})"
                    + (", running now" if running else "")}, **extra)

    provisioner = "privatestack-machine-provision"
    # The live rows carry a command hyperlabctl never sends with them: the
    # pane refuses it on its own.
    return [
        row("live-01", "not-created", 1, 3, create, receipt="running", projection="matching",
            create_command=f"{provisioner} live-01"),
        row("hand-01", "running", 3, 6, "Apply the profile", receipt="running",
            resume=f"{provisioner} hand-01 --from 3"),
        row("dead-01", "not-created", 1, 3, create, projection="matching",
            create_command=f"{provisioner} dead-01"),
        row("off-01", "shut off", 2, 3, "Inventory", receipt="interrupted",
            resume=f"{provisioner} off-01 --from 2"),
        row("on-01", "running", 2, 3, "Inventory", resume=f"{provisioner} on-01 --from 2"),
        row("first-01", "shut off", 1, 3, create, resume=f"{provisioner} first-01"),
        row("check-01", "shut off", 3, 3, "Guest execution disabled", receipt="verification-failed",
            resume="hyperlabctl machine verify-existing check-01 --asserted-earlier-steps"),
    ]


# A Machine without a domain: the bridge has nothing to answer about it.
MACHINE_NOT_CREATED = r"""
            function reasons(item) {
                if (!item) return [];
                let found = typeof item.disabledReason === "string" && item.interactive === true
                    && item.visible ? [item] : [];
                for (const child of item.children || []) found = found.concat(reasons(child));
                return found;
            }
            function says(item, text) {
                return item && item.visible !== false && (String(item.text || "").indexOf(text) >= 0
                    || String(item.description || "").indexOf(text) >= 0
                    || String(item.disabledReason || "").indexOf(text) >= 0
                    || (item.children || []).some(child => says(child, text)));
            }
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("absent-01");
            const pane = find(workspaceSurface, "machine-power-start").parent.parent;
            check(sharedMachineActions.probes.length === 0,
                  "the bridge was asked what a Machine without a domain supports");
            check(!says(workspaceSurface, "live inventory"), "the pane shows the bridge's refusal");
            const rows = reasons(pane).filter(row => row.objectName.startsWith("machine-") || row.title === "Force stop");
            for (const name of ["machine-connect-console", "machine-connect-ssh", "machine-connect-looking-glass",
                                "machine-power-start", "machine-power-shutdown", "machine-power-reboot",
                                "machine-collect-diagnostics"])
                check(rows.some(row => row.objectName === name), "a row of the pane is missing: the check is empty");
            check(rows.some(row => row.title === "Force stop"), "Force stop is missing: the check is empty");
            check(rows.every(row => !row.enabled && row.disabledReason === "Not created"),
                  "a row of a Machine without a domain does not say Not created");
            check(find(workspaceSurface, "machine-connect-header").description === "Not created",
                  "Connect does not say Not created");
            check(find(workspaceSurface, "machine-provisioning-details").text
                  === "Not created: its domain is gone\ncd <checkout> && privatestack-machine-provision absent-01",
                  "Details of a Machine whose domain is gone do not say so");
            find(workspaceSurface, "machine-power-start").activate();
            check(sharedMachineActions.operations.length === 0, "a row of a Machine without a domain acted");
            // Another inventory that still has no domain asks nothing either.
            function update(state) {
                const changed = sharedState.machines.map(row => row.name === "absent-01"
                    ? Object.assign({}, row, {state: state, memory_mb: row.memory_mb + 1}) : row);
                sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines: changed}));
            }
            update("not-created");
            check(sharedMachineActions.probes.length === 0, "a refreshed inventory asked the bridge again");
            // Once its domain exists the bridge answers again, and stops
            // counting the moment the domain is gone.
            update("running");
            check(sharedMachineActions.probes.join(",") === "absent-01"
                  && find(workspaceSurface, "machine-power-shutdown").enabled,
                  "a created Machine was not asked for its capabilities");
            update("not-created");
            check(sharedMachineActions.probes.length === 1
                  && find(workspaceSurface, "machine-power-shutdown").disabledReason === "Not created",
                  "a removed domain kept the previous answer or asked the bridge again");
            // An old inventory proves neither: header and rows give one reason.
            sharedState.machinesSourceState = "unavailable";
            check(find(workspaceSurface, "machine-power-start").disabledReason === "The machine inventory is not current"
                  && find(workspaceSurface, "machine-connect-header").description
                     === "The machine inventory is not current",
                  "Connect calls a Machine not created from an inventory that is not current");
            sharedState.machinesSourceState = "ok";
            check(find(workspaceSurface, "machine-connect-header").description === "Not created",
                  "Connect does not follow the inventory once it is current again");
            sharedSurfaces.selectMachine("fixture-000");
            check(sharedMachineActions.probes.join(",") === "absent-01,fixture-000"
                  && find(workspaceSurface, "machine-power-shutdown").enabled,
                  "another Machine lost its capabilities");
"""


MACHINE_GPU_STARTS = r"""
            // A Machine whose definition leases the GPU is started with it or
            // without it (ADR 0019): the pane shows those two rows, "with"
            // first, and no Start. Every other Machine shows Start, as before.
            sharedSurfaces.openWorkspace("machines");
            const power = ["start-gpu", "start-no-gpu", "start", "shutdown", "reboot"];
            const row = verb => find(workspaceSurface, "machine-power-" + verb);
            const sent = () => sharedMachineActions.operations.join(",");
            function shown(item) {
                for (let node = item; node; node = node.parent) if (node.visible === false) return false;
                return item !== null;
            }
            // The Power rows on the screen, from the top.
            function rows() {
                const found = power.map(row).filter(item => shown(item));
                found.forEach(item => item.parent.forceLayout());
                return found.sort((a, b) => a.y - b.y).map(item => item.title).join(" | ");
            }
            // A row that is not shown leaves no room where it would be: the
            // rows on the screen follow each other from the top of Power.
            function packed() {
                const found = power.map(row).filter(item => shown(item));
                found.forEach(item => item.parent.forceLayout());
                found.sort((a, b) => a.y - b.y);
                return found.length > 0 && found[0].y === 0 && found.every((item, index) =>
                    index === 0 || item.y === found[index - 1].y + found[index - 1].height + 2);
            }
            function select(name) {
                sharedSurfaces.selectMachine(name, sharedState.machinesGeneration);
            }
            function offers(changes) {
                sharedMachineActions.capabilityVerbs =
                    Object.assign({}, sharedMachineActions.capabilityVerbs, changes);
            }
            // The bridge answers again for the selected Machine.
            function asked(name) {
                sharedMachineActions.probe(name, sharedState.machinesGeneration);
            }
            const yes = { available: true, reason: "" };
            const both = "Start with the GPU | Start without the GPU | Shut down | Reboot guest";
            const one = "Start | Shut down | Reboot guest";

            select("fixture-001");
            check(power.every(verb => row(verb) !== null),
                  "a Power row is missing: the check is empty");
            check(sharedState.machineCapabilities.state === "ok"
                  && sharedState.machineCapabilities.facts.gpuLease === false,
                  "a Machine without the lease is not read as one");
            check(rows() === one, "a Machine without the lease does not show Start alone: " + rows());
            check(packed(), "the Power rows of a Machine without the lease leave room for hidden ones");

            // The same Machine, shut off, once its definition leases the GPU.
            sharedMachineActions.gpuLeased = ["fixture-001"];
            offers({ "start": yes, "start-gpu": yes, "start-no-gpu": yes,
                     "shutdown": { available: false, reason: "The Machine is not running" },
                     "reboot": { available: false, reason: "The Machine is not running" } });
            asked("fixture-001");
            check(sharedState.machineCapabilities.facts.gpuLease === true,
                  "the lease the bridge reports did not reach the shell's state");
            check(rows() === both,
                  "a GPU-capable Machine does not show the two starts, with the GPU first: " + rows());
            check(!shown(row("start")), "a GPU-capable Machine still shows Start");
            check(packed(), "the Power rows of a GPU-capable Machine leave room for the hidden Start");
            check(row("start-gpu").enabled && row("start-no-gpu").enabled
                  && row("start-gpu").hint === "run" && row("start-no-gpu").hint === "run",
                  "an offered start of a GPU-capable Machine cannot be pressed");
            // Start is not on the screen, and does nothing if it is reached.
            row("start").activate();
            check(sent() === "", "a hidden Start acted on a GPU-capable Machine");
            row("start-gpu").activate();
            check(sent() === "start-gpu:fixture-001" && sharedSurfaces.confirmation === null,
                  "Start with the GPU did not run the bridge with its verb, at once: " + sent());
            row("start-no-gpu").activate();
            check(sent() === "start-gpu:fixture-001,start-no-gpu:fixture-001"
                  && sharedSurfaces.confirmation === null,
                  "Start without the GPU did not run the bridge with its verb, at once: " + sent());

            // What the bridge refuses is disabled with its reason; the other
            // start is still offered.
            offers({ "start-gpu": { available: false, reason: "The GPU is in use by fixture-000" } });
            asked("fixture-001");
            check(rows() === both && !row("start-gpu").enabled
                  && row("start-gpu").disabledReason === "The GPU is in use by fixture-000"
                  && row("start-no-gpu").enabled,
                  "a refused start with the GPU is not shown disabled with the bridge's reason");
            row("start-gpu").activate();
            check(sent() === "start-gpu:fixture-001,start-no-gpu:fixture-001",
                  "a refused start with the GPU acted");
            offers({ "start-gpu": yes });

            // A setup that was not checked is noted on both, as on Start.
            sharedState.applyMachinePayload(JSON.stringify({ machines_available: true,
                machines: sharedState.machines.map(entry => entry.name !== "fixture-001" ? entry
                    : Object.assign({}, entry, { product_managed: true,
                        provisioning: { status: "unknown", receipt: "missing", running: false,
                                        resume: null, text: "Setup not checked" } })) }));
            select("fixture-001");
            check(sharedState.machineCapabilities.generation === sharedState.machinesGeneration
                  && rows() === both && row("start-gpu").hint === "setup not checked"
                  && row("start-no-gpu").hint === "setup not checked"
                  && row("start-gpu").enabled && row("start-no-gpu").enabled,
                  "the starts of a GPU-capable Machine whose setup was not checked have no note, "
                  + "or are refused");

            // Another Machine keeps nothing of it.
            select("fixture-002");
            check(sharedState.machineCapabilities.machine === "fixture-002"
                  && sharedState.machineCapabilities.facts.gpuLease === false && rows() === one
                  && !shown(row("start-gpu")) && !shown(row("start-no-gpu")),
                  "a Machine without the lease shows a start that chooses the GPU: " + rows());
            row("start-gpu").activate();
            row("start-no-gpu").activate();
            check(sent() === "start-gpu:fixture-001,start-no-gpu:fixture-001",
                  "a hidden start acted on a Machine without the lease");
            row("start").activate();
            check(sent() === "start-gpu:fixture-001,start-no-gpu:fixture-001,start:fixture-002",
                  "Start on a Machine without the lease did not run: " + sent());

            // Only the bridge's own true is a lease.
            select("fixture-001");
            check(rows() === both, "the GPU-capable Machine lost its two starts: " + rows());
            for (const word of ["optional", "true", 1, null, ({}), ["fixture-001"]]) {
                sharedMachineActions.gpuLeaseWord = word;
                asked("fixture-001");
                check(sharedState.machineCapabilities.state === "ok"
                      && sharedState.machineCapabilities.facts.gpuLease === false && rows() === one,
                      "a lease said in another type was taken as one: " + JSON.stringify(word));
            }
            sharedMachineActions.gpuLeaseWord = true;
            asked("fixture-001");
            check(rows() === both, "a true lease after another type was not read: " + rows());

            // Until the bridge answers for it, a Machine shows the one Start,
            // disabled like every other row.
            sharedMachineActions.capabilityState = "unavailable";
            asked("fixture-001");
            check(rows() === one && !row("start").enabled
                  && row("start").disabledReason === "fixture bridge unavailable",
                  "a Machine the bridge did not answer for shows a start that chooses the GPU");
"""


MACHINE_DIAGNOSTICS = r'''
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("fixture-001");
            let collect = find(workspaceSurface, "machine-collect-diagnostics");
            check(collect !== null, "Machine diagnostics action is absent");
            if (collect === null) { Qt.exit(40 + window.firstFailure); return; }
            check(sharedMachineActions.diagnosticsCalls.length === 0,
                  "selection or capabilities started collection");
            check(collect.enabled && collect.title === "Collect diagnostics",
                  "bridge availability did not enable diagnostics");
            collect.activate();
            collect.activate();
            check(sharedMachineActions.diagnosticsCalls.length === 1
                  && sharedMachineActions.diagnosticsCalls[0].machine === "fixture-001",
                  "one diagnostics click did not bind exactly one immutable target");
            check(!collect.enabled && collect.busy && collect.disabledReason.length > 0,
                  "collection did not disable duplicate clicks with a reason");
            sharedSurfaces.selectMachine("fixture-002");
            check(find(workspaceSurface, "machine-diagnostics-path").text === "",
                  "selection switch inherited an archive path");
            const result = {phase: "diagnostics", request_id: "diagnostics-1",
                machine: "fixture-001", scope: "host-and-guest", archive: "/private/<b>diagnostics.tar.gz",
                collected: 12, unavailable: 0, redactions: 3};
            check(!sharedState.applyDiagnostics("foreign-id", "fixture-001", JSON.stringify(result), 0, ""),
                  "foreign diagnostics id was accepted");
            check(sharedState.diagnosticsFor("fixture-001").state === "collecting",
                  "foreign response settled the current collection");
            sharedMachineActions.finishDiagnostics(JSON.stringify(result), 0, "");
            check(find(workspaceSurface, "machine-diagnostics-path").text === "",
                  "completed diagnostics was reassigned to current selection");
            sharedSurfaces.selectMachine("fixture-001");
            let path = find(workspaceSurface, "machine-diagnostics-path");
            let summary = find(workspaceSurface, "machine-diagnostics-summary");
            check(path.text === result.archive && path.textFormat === Text.PlainText,
                  "actual archive path was lost or treated as rich text");
            check(summary.text.indexOf("Saved") >= 0 && summary.text.indexOf("12 collected") >= 0
                  && summary.text.indexOf("0 unavailable") >= 0 && summary.text.indexOf("3 redactions") >= 0,
                  "complete archive counts were not presented");
            check(!sharedState.applyDiagnostics("diagnostics-1", "fixture-001", "{}", 0, ""),
                  "late diagnostics reply replaced a settled result");
            collect = find(workspaceSurface, "machine-collect-diagnostics");
            collect.activate();
            const partial = Object.assign({}, result, {request_id: "diagnostics-2", scope: "host-only",
                collected: 5, unavailable: 1, redactions: 2});
            sharedMachineActions.finishDiagnostics(JSON.stringify(partial), 0, "");
            check(summary.text.indexOf("Partial") >= 0 && summary.text.indexOf("host only") >= 0
                  && summary.text.indexOf("1 unavailable") >= 0,
                  "partial/host-only diagnostics result was hidden");
            check(sharedState.operations.every(r => String(r.detail).indexOf("/private/") < 0),
                  "private archive path entered general activity");
            collect.activate();
            sharedMachineActions.finishDiagnostics("", -1, "Diagnostics collection timed out");
            check(path.text === "" && summary.text.indexOf("timed out") >= 0 && collect.enabled,
                  "timeout invented an archive or prevented retry");
            collect.activate();
            sharedMachineActions.finishDiagnostics("{}", 0, "UNREVIEWED_STDERR");
            check(path.text === "" && sharedState.diagnosticsFor("fixture-001").state === "failed"
                  && summary.text.indexOf("UNREVIEWED") < 0,
                  "malformed rc-zero result invented success or displayed stderr");
            for (const observation of [
                {state: "loading"}, {state: "unavailable", detail: "Diagnostics refused"},
                {generation: -1}, {verbs: {}},
                {verbs: {diagnostics: {available: false, reason: "Requires a product Machine"}}}]) {
                sharedMachineActions.probe("fixture-001", sharedState.machinesGeneration);
                sharedState.machineCapabilities = Object.assign({}, sharedState.machineCapabilities, observation);
                check(!collect.enabled && collect.disabledReason.length > 0,
                      "loading, refused, stale or missing capability enabled diagnostics");
            }
            sharedMachineActions.probe("fixture-001", sharedState.machinesGeneration);
            sharedState.machinesSourceState = "unavailable";
            check(!collect.enabled && collect.disabledReason.length > 0,
                  "unavailable inventory left diagnostics enabled");
'''


ROOT_WIRING = (
    "networksViewEnabled: sharedState.networksViewEnabled",
    "networksPageVisible: sharedSurfaces.workspaceOpen",
    '&& sharedSurfaces.workspaceView === "controls"',
    '&& sharedSurfaces.subpage === "networks"',
    "nitroViewEnabled: sharedState.nitroViewEnabled",
    "nitroPageVisible: sharedSurfaces.workspaceOpen",
    '&& sharedSurfaces.subpage === "nitro"',
    "activeOutput: {",
    "const focused = sharedState.focusedOutput;",
    "liveOutputs: Quickshell.screens.map(screen => String(screen.name))",
    "sharedState.beginCapabilityRequest(serial, machine, generation);",
    "sharedState.applyCapabilityAnswer(",
    "onCapabilitiesCleared: sharedState.clearCapabilities()",
    "sharedSurfaces.settleActionOsd(action, ok, detail);",
    '''            if (action === "session-lock") {
                sharedSurfaces.sessionLocking();
                sharedState.sessionLocking();
            }
''',
    "sharedState.applyPanicStatus(raw, exitCode, detail);",
    "onPanicRestoreRequested: sharedState.beginPanicRestore()",
    "sharedState.applyPanicRestore(raw, exitCode, detail);",
)


def check_host_window_vocabulary() -> None:
    """Every refusal the resolver gives has plain words, and the Host bound agrees."""
    resolver = (ROOT / "tools/surface_provenance.py").read_text(encoding="utf-8")
    state = (QML / "ShellState.qml").read_text(encoding="utf-8")
    raised = set(re.findall(r'TransportRefused\("([a-z0-9-]+)"\)', resolver))
    raised |= set(re.findall(r'"transport_refusal"\] = "([a-z0-9-]+)"', resolver))
    raised |= set(re.findall(r'refusal = \[\], "([a-z0-9-]+)"', resolver))
    block = re.search(r"readonly property var provenanceRefusals: \(\{\n(.*?)\n    \}\)", state, re.S)
    listed = set(re.findall(r'^        "([a-z0-9-]+)":', block[1], re.M)) if block else set()
    if not raised or raised != listed:
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell's refusal words do not match "
            f"the resolver's refusals: unlisted {sorted(raised - listed)}, "
            f"stale {sorted(listed - raised)}")
    rescanned = re.search(r"^RESCANNED_REFUSALS = frozenset\(\{(.*?)\}\)", resolver, re.M | re.S)
    spoiled = re.search(r"readonly property var provenanceSpoiledScans: \[(.*?)\]", state, re.S)
    if (rescanned is None or spoiled is None
            # An unreadable descendant (sudo) can last: it keeps the 3 s.
            or set(re.findall(r'"([a-z-]+)"', rescanned[1]))
            | {"host-processes-unsettled"}
            != {*re.findall(r'"([a-z-]+)"', spoiled[1]), "descendant-not-inspectable"}
            or len(re.findall(r'"([a-z-]+)"', spoiled[1])) != 5):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell's spoiled scans are not "
            "the resolver's rescanned refusals")
    # The bar and the keyboard must not disagree while a session connects.
    accent = (ROOT / "tools/focus_accent.py").read_text(encoding="utf-8")
    words = re.search(r"^CONNECTING_REFUSALS = frozenset\(\{(.*?)\}\)", accent, re.M | re.S)
    seconds = re.search(r"^CONNECTING_SECONDS = ([0-9.]+)$", accent, re.M)
    listed_words = re.search(
        r"readonly property var provenanceConnectingRefusals: \[(.*?)\]", state, re.S)
    listed_ms = re.search(r"readonly property int provenanceConnectingMs: ([0-9]+)$", state, re.M)
    if (words is None or seconds is None or listed_words is None or listed_ms is None
            or not re.findall(r'"([a-z-]+)"', words[1])
            or set(re.findall(r'"([a-z-]+)"', words[1]))
            != set(re.findall(r'"([a-z-]+)"', listed_words[1]))
            or int(listed_ms[1]) != round(float(seconds[1]) * 1000)):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell and the focus accent do not "
            "share one rule for a connecting session")
    bound = re.search(r"^HOST_EVIDENCE_MAX_AGE = ([0-9.]+)$", resolver, re.M)
    shell = re.search(r"readonly property int hostEvidenceMaxAgeMs: ([0-9]+)$", state, re.M)
    if (bound is None or shell is None or float(bound[1]) != 1.0
            or int(shell[1]) != round(float(bound[1]) * 1000)):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell's Host evidence bound "
            "is not the resolver's one second")


# Words of the implementation, not of the person at the Machine pane. "spec"
# counts as a whole word: "inspect" is plain English.
MACHINE_JARGON = re.compile(r"vfio|managed|\bspecs?\b|transport", re.IGNORECASE)
QML_TOKEN = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`', re.S)


def qml_strings(source: str) -> list[tuple[int, str]]:
    """Every string of a QML source with its line; comments are not strings."""
    return [(source.count("\n", 0, token.start()) + 1, token.group()[1:-1])
            for token in QML_TOKEN.finditer(source)
            if not token.group().startswith(("//", "/*"))]


def read_words(name: str, source: str) -> tuple[dict[str, str], set[tuple[int, str]]]:
    """The labels a file reads from hyperlabctl with the words it shows for
    each (its one `checkWords` table), and where those labels stand in it.

    A label in that table is a text the file reads, never one it shows: it is
    the only string that may hold a word of the code, and only there."""
    tables = list(re.finditer(r"(?m)^    readonly property var checkWords: \(\{(.*?)\}\)$", source, re.S))
    if len(tables) != 1:
        raise SystemExit(
            f"HyperLab Quickshell runtime contract: {name} does not hold one table of the "
            "labels it reads from hyperlabctl")
    first = source.count("\n", 0, tables[0].start(1)) + 1
    parts = qml_strings(tables[0].group(1))
    pairs = re.fullmatch(r'\s*(?:"[^"\\]*"\s*:\s*"[^"\\]*"\s*,?\s*)+', tables[0].group(1))
    labels = [(first + line - 1, value) for line, value in parts[0::2]]
    words = dict(zip((value for _, value in labels), (value for _, value in parts[1::2])))
    if pairs is None or len(parts) % 2 or len(words) != len(labels):
        raise SystemExit(
            f"HyperLab Quickshell runtime contract: the table of labels in {name} could not be read")
    return words, set(labels)


def check_machine_words() -> None:
    """No string of the Machine pane or of a Machine tile is written for the
    code, and none calls a setup that was never checked "not verified": those
    are the words of a window whose owner is unknown.

    hyperlabctl writes some labels for the code. The pane and the tile read
    exactly those, each in one table, and show other words for them."""
    written, tables = hyperlabctl_labels(), {}
    for name in ("MachineContextPane.qml", "MachineTile.qml"):
        source = (QML / name).read_text(encoding="utf-8")
        strings = qml_strings(source)
        if len(strings) < 40:
            raise SystemExit(
                f"HyperLab Quickshell runtime contract: the strings of {name} could not be read")
        tables[name], read = read_words(name, source)
        for label in tables[name]:
            if label not in written or [value for _, value in strings].count(label) != 1:
                raise SystemExit(
                    "HyperLab Quickshell runtime contract: a text hyperlabctl does not write, or "
                    f"one that {name} also shows, stands among the labels it reads: {label}")
        if sorted(tables[name]) != hyperlabctl_jargon():
            raise SystemExit(
                f"HyperLab Quickshell runtime contract: {name} does not put into plain words "
                f"exactly the labels hyperlabctl writes for the code: {sorted(tables[name])}")
        for line, value in strings:
            if (line, value) in read:
                continue
            if MACHINE_JARGON.search(value):
                raise SystemExit(
                    "HyperLab Quickshell runtime contract: a text of the Machine pane or tile "
                    f"is written for programmers ({name}:{line}): {value}")
            if re.search(r"not verified", value, re.IGNORECASE):
                raise SystemExit(
                    "HyperLab Quickshell runtime contract: a Machine's setup is called "
                    f"not verified ({name}:{line}): {value}")
    if tables["MachineContextPane.qml"] != tables["MachineTile.qml"]:
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the Machine pane and the Machine tile do not "
            "say hyperlabctl's labels in the same words")


def check_root_wiring() -> None:
    root = (QML / "shell.qml").read_text(encoding="utf-8")
    missing = [marker for marker in ROOT_WIRING if marker not in root]

    if missing:
        raise SystemExit(
            "HyperLab Quickshell runtime contract: shell.qml wiring "
            f"mirrored by the harness is missing: {missing}"
        )

    # A question lives in the workspace window even after focus moves.
    # Check the two bindings on their actual owners, ignoring comments.
    source = without_comments(root)
    states = object_properties(source, "ShellState", "sharedState")
    surfaces = object_properties(source, "ShellSurfaces", "sharedSurfaces")
    windows = object_properties(source, "WorkspaceSurface", "workspaceSurface")
    if (len(states) != 1 or states[0].get("commandSurfaceOutputs") != "sharedSurfaces.commandSurfaceOutputs"
            or len(surfaces) != 1 or surfaces[0].get("workspaceScreen") != "workspaceSurface.screen"
            or len(windows) != 1):
        raise SystemExit("HyperLab Quickshell runtime contract: shell.qml lost the command surface outputs")


def check_idle_wiring(root: str, state: str) -> None:
    """The shell root tells the state how long nobody gave any input.

    The fullscreen ring leans on it: a monitor that respects inhibitors never
    reports idle while a guest viewer is on screen.
    """
    root, state = without_comments(root), without_comments(state)
    blocks = re.findall(r"(?m)^    IdleMonitor \{\n(.*?)^    \}\n", root, re.S)
    properties = dict(re.findall(r"(?m)^        (\w+): (.+)$", blocks[0])) if blocks else {}
    held = re.findall(r"(?m)^        inputIdle: (.+)$", root)
    if (len(blocks) != 1 or properties != {
            "id": "inputRest", "timeout": "sharedState.inputIdleSeconds",
            "respectInhibitors": "false"}
            or held != ["inputRest.isIdle"]
            or re.findall(r"(?m)^import (Quickshell\.Wayland)$", root) != ["Quickshell.Wayland"]
            or re.findall(r"\binputIdle\b *[:=](?!=)", state) != ["inputIdle:"]):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell root does not report input "
            f"idleness past inhibitors: {properties}, inputIdle {held}")


def without_comments(source: str) -> str:
    """The source without its comments; strings stay, their slashes included."""
    out: list[str] = []
    index = 0
    while index < len(source):
        if source.startswith("//", index):
            end = source.find("\n", index)
            index = len(source) if end < 0 else end
        elif source.startswith("/*", index):
            end = source.find("*/", index + 2)
            # The lines stay, so that what follows keeps its place.
            stop = len(source) if end < 0 else end + 2
            out.append("\n" * source.count("\n", index, stop))
            index = stop
        elif source[index] in "\"'`":
            end = index + 1
            while end < len(source) and source[end] != source[index]:
                end += 2 if source[end] == "\\" else 1
            out.append(source[index:end + 1])
            index = end + 1
        else:
            out.append(source[index])
            index += 1
    return "".join(out)


def object_properties(source: str, type_name: str, identifier: str) -> list[dict[str, str]]:
    """The properties of every top-level object of that type with that id."""
    found = []
    for block in re.findall(r"(?m)^    " + type_name + r" \{\n(.*?)^    \}\n", source, re.S):
        parts = [" ".join(part.split()).partition(":")
                 for part in re.split(r"(?m)^        (?=\w+:)", block) if part.strip()]
        properties = {name: value.strip() for name, _, value in parts}
        if properties.get("id") == identifier:
            # A property written twice would hide one of its two values.
            found.append(properties if len(properties) == len(parts) else {})
    return found


def check_keyboard_record_wiring(state: str, service: str) -> None:
    """The shell reads the accent service's keyboard record, and reads it again.

    Nothing else tells it that the keyboard stopped following the focused
    window: a record read once would let the ring go for the whole session.
    The scenarios call applyKeyboardLight() by hand, without file or timer.
    """
    state = without_comments(state)
    names = [node.value.value for node in ast.parse(service).body
             if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
             and [getattr(target, "id", "") for target in node.targets] == ["KEYBOARD_STATUS"]]
    stale = re.findall(r"(?m)^    readonly property int keyboardLightStaleSeconds: (\d+)$", state)
    files = object_properties(state, "FileView", "keyboardLightFile")
    polls = object_properties(state, "Timer", "keyboardLightPoll")
    interval = polls[0].pop("interval", "") if len(polls) == 1 else ""
    # The record is dated on the host's clock, not on the shell's own.
    now = "state.wallNow() / 1000)"
    if (len(names) != 1 or files != [{
            "id": "keyboardLightFile",
            "path": f'Quickshell.env("XDG_RUNTIME_DIR") + "/hyperlab/{names[0]}"',
            "printErrors": "false",
            "onLoadFailed": "error => { state.applyKeyboardLight( "
                            f'error === FileViewError.FileNotFound ? null : "", {now}; }}',
            "onLoaded": f"state.applyKeyboardLight(this.text(), {now}"}]):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell does not take in the keyboard "
            f"record {names} whatever reading it gives: {files}")
    if (polls != [{"id": "keyboardLightPoll", "running": "true", "repeat": "true",
                   "onTriggered": "keyboardLightFile.reload()"}]
            # Only the poll and the end of a cue reload the file by id.
            or len(re.findall(r"\bkeyboardLightPoll\b", state)) != 1
            or len(re.findall(r"\bkeyboardLightFile\b", state)) != 3
            or len(stale) != 1 or not interval.isdecimal()
            or not 0 < int(interval) < int(stale[0]) * 1000):
        raise SystemExit(
            "HyperLab Quickshell runtime contract: the shell does not read the keyboard record "
            f"again before it is {stale} s old: {polls}, every {interval or 'no'} ms")


def check_commented_wiring(root: str, state: str, service: str) -> None:
    """What is commented out is not there, for the two wiring checks themselves."""
    for source, opening, check in (
            (state, "    Timer {\n        id: keyboardLightPoll\n",
             lambda broken: check_keyboard_record_wiring(broken, service)),
            (state, "    FileView {\n        id: keyboardLightFile\n",
             lambda broken: check_keyboard_record_wiring(broken, service)),
            (root, "    IdleMonitor {\n        id: inputRest\n",
             lambda broken: check_idle_wiring(broken, state))):
        start = source.find(opening)
        end = source.find("\n    }\n", start) + len("\n    }\n")
        if source.count(opening) != 1 or end <= start:
            raise SystemExit(f"HyperLab Quickshell runtime contract: no single {opening!r}")
        block = source[start:end]
        for broken in ("/*\n" + block + "*/\n",
                       "".join("//" + line for line in block.splitlines(keepends=True))):
            try:
                check(source[:start] + broken + source[end:])
            except SystemExit:
                continue
            raise SystemExit("HyperLab Quickshell runtime contract: the wiring check takes "
                             f"{opening.split()[-1]} for real when it is commented out")


def main() -> int:
    check_root_wiring()
    check_idle_wiring((QML / "shell.qml").read_text(encoding="utf-8"),
                      (QML / "ShellState.qml").read_text(encoding="utf-8"))
    check_keyboard_record_wiring((QML / "ShellState.qml").read_text(encoding="utf-8"),
                                 (ROOT / "tools/focus_accent.py").read_text(encoding="utf-8"))
    check_commented_wiring((QML / "shell.qml").read_text(encoding="utf-8"),
                           (QML / "ShellState.qml").read_text(encoding="utf-8"),
                           (ROOT / "tools/focus_accent.py").read_text(encoding="utf-8"))
    check_host_window_vocabulary()
    check_machine_words()

    runner = (
        shutil.which("qmlscene", path="/usr/lib/qt6/bin")
        or shutil.which("qmlscene6")
    )

    if not runner:
        # The acceptance runner sets this: there, a missing Qt runtime is a
        # failure, not a pass.
        if os.environ.get("HYPERLAB_REQUIRE_QML_RUNTIME") == "1":
            raise SystemExit(
                "HyperLab Quickshell runtime contract: Qt 6 qmlscene is "
                "required on this runner but not installed"
            )

        print(
            "HyperLab Quickshell runtime contract: SKIPPED "
            "(Qt 6 qmlscene is not installed on this host)"
        )
        return 0

    subprocess.run(
        [sys.executable, str(ROOT / "tests/fixtures/surface_exit_latency.py"), runner],
        check=True, timeout=60,
    )

    if OUT:
        Path(OUT).mkdir(parents=True, exist_ok=True)

    directory = stage()

    try:
        populated = machines(6)
        fullscreen_label = (FULLSCREEN_LABEL.replace("@@PROVENANCE@@", json.dumps(resolver_answers()))
                            .replace("@@BASE@@", str(FAILURE_BASE)))

        cases = [
            ("networks-disabled", 800, 600, populated, NETWORKS_DISABLED),
            ("networks-loading", 800, 600, populated,
             NETWORKS_LOADING.replace("@@NETWORK_ROWS@@", json.dumps(NETWORK_ROWS))),
            ("networks", 1920, 1080, populated,
             NETWORKS.replace("@@NETWORK_ROWS@@", json.dumps(NETWORK_ROWS))),
            ("networks-small", 800, 600, populated,
             NETWORKS.replace("@@NETWORK_ROWS@@", json.dumps(NETWORK_ROWS))),
            ("networks-failures", 800, 600, populated,
             NETWORKS_FAILURES.replace("@@NETWORK_ROWS@@", json.dumps(NETWORK_ROWS))),
            ("networks-late", 800, 600, populated,
             NETWORKS_LATE.replace("@@NETWORK_ROWS@@", json.dumps(NETWORK_ROWS))),
            *((f"network-names-{width}", width, height, NAMED_MACHINES,
               NETWORK_NAMES.replace("@@NAMED_NETWORKS@@", json.dumps(NAMED_NETWORKS))
               .replace("@@NAMED_PLAN@@", json.dumps(NAMED_PLAN)))
              for width, height in ((1920, 1080), (1280, 820))),
            ("nitro-disabled", 800, 600, populated, nitro_scenario(NITRO_DISABLED)),
            ("nitro-loading", 800, 600, populated, nitro_scenario(NITRO_LOADING)),
            ("nitro", 1920, 1080, populated, nitro_scenario(NITRO)),
            ("nitro-small", 800, 600, populated, nitro_scenario(NITRO)),
            ("nitro-failures", 800, 600, populated, nitro_scenario(NITRO_FAILURES)),
            ("nitro-late", 800, 600, populated, nitro_scenario(NITRO_LATE)),
            ("idle", 1920, 1080, populated, IDLE),
            ("destinations", 1920, 1080, populated, DESTINATIONS),
            ("identity-mark", 1920, 1080, populated, IDENTITY_MARK.replace("@@BASE@@", str(FAILURE_BASE))),
            ("identity-mark-narrow", 800, 600, populated, IDENTITY_MARK.replace("@@BASE@@", str(FAILURE_BASE))),
            ("selection", 1920, 1080, populated, SELECTION),
            ("machine-verification", 1920, 1080, verification_rows(populated),
             MACHINE_VERIFICATION.replace("@@JARGON@@", MACHINE_JARGON.pattern)
             .replace("@@JARGON_LABELS@@", json.dumps(hyperlabctl_jargon()))),
            ("machine-questions", 1920, 1080, question_rows(),
             MACHINE_QUESTIONS.replace("@@LONG@@", LONG_NAME)),
            ("machine-questions-narrow", 800, 600, question_rows(),
             MACHINE_QUESTIONS.replace("@@LONG@@", LONG_NAME)),
            ("machine-provisioning", 1920, 1080, provisioning_rows(), MACHINE_PROVISIONING),
            ("machine-not-created", 1920, 1080, [*populated, dict(
                MACHINE_TEMPLATE, name="absent-01", state="not-created", product_managed=True,
                projection="matching", create_command="privatestack-machine-provision absent-01",
                provisioning={"status": "finished", "receipt": "finished", "running": False, "resume": None,
                              "text": "Not created: its domain is gone"})], MACHINE_NOT_CREATED),
            ("machine-gpu-starts", 1920, 1080, populated, MACHINE_GPU_STARTS),
            ("machine-gpu-starts-narrow", 800, 600, populated, MACHINE_GPU_STARTS),
            ("machine-diagnostics", 1920, 1080, populated, MACHINE_DIAGNOSTICS),
            ("confirmation", 1920, 1080, populated, CONFIRMATION),
            ("launcher", 1920, 1080, populated, LAUNCHER),
            ("transients", 1920, 1080, populated, TRANSIENTS),
            ("truth", 1920, 1080, populated, TRUTH),
            ("workspace-source", 1920, 1080, populated, WORKSPACE_SOURCE),
            ("wallpaper-choice", 1920, 1080, populated, WALLPAPER_CHOICE),
            ("guardian-off", 1920, 1080, populated,
             GUARDIAN_OFF.replace("@@BASE@@", str(FAILURE_BASE))),
            ("guardian-renderer", 1920, 1080, populated,
             GUARDIAN_RENDERER.replace("@@BASE@@", str(FAILURE_BASE))),
            ("guardian-desktop", 1920, 1080, populated,
             GUARDIAN_DESKTOP.replace("@@BASE@@", str(FAILURE_BASE))),
            ("capabilities", 1920, 1080, populated, CAPABILITIES),
            ("shell-outdated", 1920, 1080, populated, SHELL_OUTDATED),
            ("shell-current", 1920, 1080, populated, SHELL_CURRENT),
            ("trust-provider-path", 1920, 1080, populated,
             TRUST_PROVIDER_PATH.replace(
                 "@@TRUST_PAYLOADS@@",
                 json.dumps(backend_trust_payloads()),
             )),
            ("freshness", 1920, 1080, populated, FRESHNESS),
            ("clock-step", 1920, 1080, populated, CLOCK_STEP),
            ("provenance", 1920, 1080, populated,
             PROVENANCE.replace(
                 "@@PROVENANCE@@",
                 json.dumps(resolver_answers()),
             ).replace("@@WINDOWS@@", json.dumps(UNREGISTERED_WINDOWS))),
            ("modal", 1920, 1080, populated, MODAL),
            ("long-confirmation-short", 800, 480, populated, LONG_CONFIRM),
            ("long-confirmation-laptop", 1366, 768, populated, LONG_CONFIRM),
            ("empty-inventory", 1920, 1080, [], DESTINATIONS),
            ("single-machine", 1920, 1080, machines(1), DESTINATIONS),
            ("large-inventory", 1920, 1080, machines(200), DESTINATIONS),
            ("laptop", 1366, 768, populated, GEOMETRY),
            ("narrow", 800, 600, populated, GEOMETRY),
            ("short", 1280, 720, populated, GEOMETRY),
            ("control-center", 1920, 1080, populated, CONTROL_CENTER),
            ("control-appearance", 1920, 1080, populated,
             CONTROL_CENTER_APPEARANCE),
            ("diagnostics-overview", 1920, 1080, populated,
             DIAGNOSTICS_OVERVIEW),
            ("diagnostics-isolation", 1920, 1080, populated,
             DIAGNOSTICS_ISOLATION),
            ("launcher-open", 1920, 1080, populated, LAUNCHER_OPEN),
            ("applications", 1920, 1080, populated, APPLICATIONS),
            ("system-panel", 1920, 1080, populated, PANEL_OPEN),
            ("ambient-motion", 1920, 1080, populated, AMBIENT_MOTION),
            ("confirmation-open", 1920, 1080, populated, CONFIRM_OPEN),
            ("machines-dense", 1920, 1080, machines(24), SELECTION),
            ("workbench", 1920, 1080, populated,
             WORKBENCH.replace("@@WORKBENCH@@", json.dumps(WORKBENCH_ANSWER))),
            ("workbench-narrow", 800, 600, populated,
             WORKBENCH.replace("@@WORKBENCH@@", json.dumps(WORKBENCH_ANSWER))),
            ("workbench-empty", 1920, 1080, populated, WORKBENCH_EMPTY),
            ("workbench-unavailable", 1920, 1080, populated, WORKBENCH_UNAVAILABLE),
            ("usb-devices", 1920, 1080, populated,
             USB.replace("@@USB@@", json.dumps(USB_ANSWER))),
            ("usb-devices-narrow", 800, 600, populated,
             USB.replace("@@USB@@", json.dumps(USB_ANSWER))),
            ("usb-devices-unavailable", 1920, 1080, populated, USB_UNAVAILABLE),
            ("emergency-stop", 1920, 1080, populated,
             PANIC.replace("@@PANIC@@", json.dumps(PANIC_ANSWER))),
            ("emergency-stop-narrow", 800, 600, populated,
             PANIC.replace("@@PANIC@@", json.dumps(PANIC_ANSWER))),
            ("emergency-stop-clear", 1920, 1080, populated, PANIC_CLEAR),
            ("emergency-stop-open", 1920, 1080, populated,
             PANIC_OPEN.replace("@@PANIC@@", json.dumps(PANIC_ANSWER))),
            ("emergency-stop-open-narrow", 800, 600, populated,
             PANIC_OPEN.replace("@@PANIC@@", json.dumps(PANIC_ANSWER))),
            ("stream-health", 1920, 1080, populated, STREAM_HEALTH),
            ("fullscreen-frame", 1920, 1080, populated,
             FULLSCREEN.replace("@@PROVENANCE@@", json.dumps(resolver_answers()))
             .replace("@@WINDOWS@@", json.dumps(UNREGISTERED_WINDOWS))
             .replace("@@BASE@@", str(FAILURE_BASE))),
            ("fullscreen-label", 1920, 1080, populated, fullscreen_label),
            ("fullscreen-label-short", 1280, 720, populated, fullscreen_label),
        ]

        for name, width, height, inventory, body in cases:
            out = str(Path(OUT) / f"{name}.png") if OUT else ""
            source, messages = scenario_source(
                width, height, inventory, body, out=out
            )
            if name in RECEIVER_SCENARIOS:
                source = with_receivers(source, directory)
            run(runner, directory, name, source, messages)

        # Capabilities the bridge could not read must disable operations and
        # say why, never fall back to a guess.
        source, messages = scenario_source(
            1920, 1080, machines(3), CAPABILITY_CAUSE,
            capability_state='"unavailable"',
            capability_verbs="({})",
        )
        run(runner, directory, "capabilities-unavailable", source, messages)

        # An unclaimed, unknown-owner host must still render every surface.
        source, messages = scenario_source(
            1920, 1080, machines(3), DESTINATIONS,
            trust={"text": "unclaimed", "class": "ok", "known": True,
                   "claimed": False, "identity": None, "level": None},
            gpu={"text": "free", "class": "", "known": False},
        )
        run(runner, directory, "unclaimed-host", source, messages)
    finally:
        shutil.rmtree(directory, ignore_errors=True)

    print("HyperLab Quickshell runtime contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
