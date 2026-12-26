#!/usr/bin/env python3
"""Words stand in the middle of their control, cards keep their edge, one icon means one thing.

ShellLabel.qml used to give every text a line height of 1.3. Qt puts that
space only below the line, so the words stood up to 3.5 pixels too high in
their button, and it made every height a fraction, so a card cut the bottom
edge off its last buttons. `Icons.qml` named a bug with a tick "view grid
outline", and one power sign stood for five different actions.

The real components are drawn offscreen with Qt's software renderer and the
checks read the captured pixels and the live items:

  1. in a control of every height, alone and beside an icon, the capitals of
     every text role stand within 1 pixel of the control's centre;
  2. on every page of the workspace, with and without networks to show, in the
     System panel and in the launcher, every visible label has a whole height,
     at most 2 pixels a line more than at a line height of 1.3; a text of
     several lines keeps that line height, and under the seal every network's
     rule of up to three lines takes the same height;
  3. on USB devices and Workbench no child of a card reaches outside the part
     the card draws, and every button shows its bottom edge;
  4. every code point of Icons.qml is in the installed Nerd Font, under the
     name its comment gives;
  5. Lock, Suspend, Reboot, Log out and Power off have five glyphs, and the
     same action has the same one in Control Center, the System panel, the
     launcher and the pane of a Machine.

What it does not read: the bar, whose workspace message sets its own line
height. What it does not prove: how the text looks on a real display, and at an
output scale other than 1, where a whole pixel of the shell is not a whole
pixel of the screen.

`--renders DIR` keeps the captures.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import host_quickshell_runtime_contract as runtime
from trust_pool_v3_generated_contract import png_pixels

ICONS = runtime.QML / "Icons.qml"
NERD_FONT = "JetBrainsMono Nerd Font"
SANS_FONT = "Adwaita Sans"
ROLES = ("display", "title", "heading", "section", "body", "meta", "label", "bar", "value", "mono")
SESSION = ("Lock", "Suspend", "Reboot", "Log out", "Power off")
SCENE_TIMEOUT = 60
GRID = (1200, 900)
PAGE_SIZES = ((1920, 1080), (800, 600))
# The rule under the seal always has room for three lines, so that selecting
# another network does not resize the panel. On a narrow page it may need more.
KEPT_LINES = {"sfere-panel-rule": 3}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit("Shell finish contract: " + message)


# --- Icons.qml against the font -------------------------------------------

def icon_constants(source: str) -> dict[str, tuple[int, str]]:
    """Name -> (code point, comment) of every constant that names a glyph."""
    found: dict[str, tuple[int, str]] = {}
    for line in source.splitlines():
        code = line.split("//", 1)[0]
        if "icons.glyph(" not in code:
            continue
        match = re.fullmatch(
            r"    readonly property string (\w+): icons\.glyph\(0x([0-9A-F]+)\) +// (\S+)", line)
        require(match is not None, f"an icon has no single code point and glyph name: {line.strip()}")
        name, point, comment = match.groups()
        require(name not in found, f"the icon {name} is declared twice")
        found[name] = (int(point, 16), comment)
    require(bool(found), "Icons.qml declares no glyph")
    return found


def font_file(family: str) -> Path | None:
    """The installed file fontconfig gives for exactly this family."""
    if shutil.which("fc-match") is None:
        return None
    answer = subprocess.run(
        ["fc-match", "--format", "%{family[0]}\n%{file}", f"{family}:style=Regular"],
        capture_output=True, text=True, check=True).stdout.split("\n")
    return Path(answer[1]) if answer[0] == family else None


def glyph_names(font: bytes) -> dict[int, str]:
    """Code point -> glyph name, from a TrueType font's cmap and post tables."""
    count = struct.unpack_from(">H", font, 4)[0]
    tables = {}
    for index in range(count):
        tag, _, offset, length = struct.unpack_from(">4sIII", font, 12 + 16 * index)
        tables[tag] = (offset, length)
    require(b"cmap" in tables and b"post" in tables, "the Nerd Font has no cmap or post table")

    post, length = tables[b"post"]
    require(struct.unpack_from(">I", font, post)[0] == 0x00020000, "the Nerd Font names no glyph")
    total = struct.unpack_from(">H", font, post + 32)[0]
    indexes = struct.unpack_from(f">{total}H", font, post + 34)
    own: list[str] = []
    position, end = post + 34 + 2 * total, post + length
    while position < end:
        size = font[position]
        own.append(font[position + 1:position + 1 + size].decode("latin-1"))
        position += 1 + size

    # Format 12 is the only one that reaches the glyphs above U+FFFF.
    cmap = tables[b"cmap"][0]
    names: dict[int, str] = {}
    for index in range(struct.unpack_from(">H", font, cmap + 2)[0]):
        start = cmap + struct.unpack_from(">I", font, cmap + 4 + 8 * index + 4)[0]
        if struct.unpack_from(">H", font, start)[0] != 12:
            continue
        for group in range(struct.unpack_from(">I", font, start + 12)[0]):
            first, last, glyph = struct.unpack_from(">III", font, start + 16 + 12 * group)
            for point in range(first, last + 1):
                # The first 258 indexes are the standard Macintosh names.
                name = indexes[glyph + point - first] - 258
                if name >= 0:
                    names[point] = own[name]
    require(bool(names), "the Nerd Font maps no glyph above U+FFFF")
    return names


def check_icons(constants: dict[str, tuple[int, str]]) -> str:
    """Every glyph is in the font under its comment's name. Returns what was skipped."""
    path = font_file(NERD_FONT)
    if path is None:
        return f"glyph names SKIPPED, {NERD_FONT} is not installed"
    names = glyph_names(path.read_bytes())
    for name, (point, comment) in constants.items():
        require(point in names, f"the icon {name} (U+{point:X}) is not in {NERD_FONT}")
        require(names[point] == "md-" + comment,
                f"the icon {name} (U+{point:X}) is {names[point]} in {NERD_FONT}, not md-{comment}")
    return ""


# --- The scenes ------------------------------------------------------------

# Every role in a control of every height, alone and beside an icon.
GRID_SCENE = """
import QtQuick
import QtQuick.Window

Window {
    id: window
    width: @@WIDTH@@
    height: @@HEIGHT@@
    visible: true

    readonly property var roles: @@ROLES@@
    readonly property var heights: [metrics.controlHeight, metrics.controlHeightLarge, metrics.rowHeight]
    property var controls: []

    Tokens { id: metrics; reducedMotion: true }
    Icons { id: glyphs }
    Theme {
        id: look
        Component.onCompleted: { look.palette = @@PALETTE@@; look.paletteAvailable = true; }
    }
    // grabToImage reads the content item, not the window's colour.
    Rectangle { anchors.fill: parent; color: "black" }

    Component {
        id: button
        ShellControl {
            id: control
            property string role
            property bool withIcon
            property alias label: words
            tokens: metrics
            theme: look
            content: [
                ShellIcon {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: control.withIcon
                    tokens: metrics
                    text: glyphs.power
                    color: "white"
                },
                ShellLabel {
                    id: words
                    anchors.verticalCenter: parent.verticalCenter
                    tokens: metrics
                    role: control.role
                    text: "HEH"
                    color: "white"
                }
            ]
        }
    }
    Component { id: words; ShellLabel { tokens: metrics; color: "transparent" } }
    Component { id: fontMetrics; FontMetrics {} }

    Component.onCompleted: {
        window.heights.forEach((height, column) => window.roles.forEach((role, row) => {
            for (const withIcon of [false, true])
                window.controls.push(button.createObject(window.contentItem, {
                    role: role, withIcon: withIcon, height: height,
                    x: 20 + column * 380 + (withIcon ? 180 : 0), y: 20 + row * 60
                }));
        }));
    }

    // A text of one line whatever its length, and three that may have two.
    function lines() {
        const out = [];
        for (const role of window.roles) {
            const measure = role === "value" || role === "mono" ? metrics.fontMono : metrics.fontSans;
            for (const shape of [
                {name: "one line", lines: 1, properties: {text: "Hx"}},
                {name: "one line at most", lines: 1,
                 properties: {text: "Hx Hx Hx Hx", width: 40, wrapMode: Text.Wrap, maximumLineCount: 1}},
                {name: "a line break", lines: 2, properties: {text: "Hx\\nHx"}},
                {name: "wrapped", lines: 2,
                 properties: {text: "Hx Hx", width: 10, wrapMode: Text.WordWrap}},
                {name: "wrappable but short", lines: 1,
                 properties: {text: "Hx", width: 140, wrapMode: Text.Wrap}}
            ]) {
                const label = words.createObject(window.contentItem, Object.assign({role: role}, shape.properties));
                const face = fontMetrics.createObject(window, {font: label.font});
                out.push({role: role, shape: shape.name, expected: shape.lines, lines: label.lineCount,
                          height: label.height, baseline: label.baselineOffset, line: Math.ceil(face.height),
                          family: face.font.family === measure});
                label.destroy();
                face.destroy();
            }
        }
        return out;
    }

    Timer {
        interval: 300
        running: true
        onTriggered: {
            try { window.report(); } catch (error) { console.error(String(error)); Qt.exit(1); }
        }
    }

    function report() {
        const measured = window.controls.map(item => {
            const origin = item.mapToItem(null, 0, 0);
            const label = item.label.mapToItem(null, 0, 0);
            return {role: item.role, icon: item.withIcon, y: origin.y, height: item.height,
                    left: label.x, width: item.label.width, border: item.border.width};
        });
        const texts = window.lines();
        window.contentItem.grabToImage(result => {
            if (!result.saveToFile(@@OUTPUT@@))
                throw new Error("capture failed");
            console.log("FINISH " + JSON.stringify({controls: measured, texts: texts,
                                                    fonts: Qt.fontFamilies()}));
            Qt.exit(0);
        });
    }
}
"""

# Runs inside the runtime harness: every page in turn, then what floats over it.
PAGES = r"""
            const features = '{"networks_view_enabled":true,"nitro_view_enabled":true}';
            sharedState.applyKeyboardLayout("it");
            sharedState.applyThemeName("trust-model");
            sharedState.applyWallpaperMode("product");
            sharedState.applyFeatures(features);
            sharedMachineActions.usbAnswer = @@USB@@;
            sharedMachineActions.workbenchAnswer = @@WORKBENCH@@;
            const report = {pages: [], session: {}, glyphs: {}, machine: {}, panelLock: []};

            function shown(item) {
                return item && item.visible && item.width > 0 && item.height > 0;
            }
            function walk(item, visit) {
                if (!shown(item))
                    return;
                visit(item);
                Array.from(item.children).forEach(child => walk(child, visit));
            }
            const faces = {};
            function lineOf(label) {
                const key = label.font.family + " " + label.font.pixelSize + " " + label.font.weight;
                if (!(key in faces)) {
                    const face = Qt.createQmlObject("import QtQuick; FontMetrics {}", window);
                    face.font = label.font;
                    faces[key] = Math.ceil(face.height);
                }
                return faces[key];
            }
            function rectangle(item, frame) {
                const at = item.mapToItem(frame, 0, 0);
                return [at.x, at.y, item.width, item.height];
            }
            function measure(name, root) {
                const page = {name: name, labels: [], cards: []};
                walk(root, item => {
                    if (item instanceof ShellLabel)
                        page.labels.push({name: item.objectName, text: item.text.slice(0, 60), role: item.role, height: item.height,
                                          lines: item.lineCount, line: lineOf(item)});
                    if (item instanceof ShellCard) {
                        const card = {name: item.objectName, padding: item.padding, height: item.height,
                                      width: item.width, children: [], buttons: []};
                        walk(item, child => {
                            if (child === item)
                                return;
                            card.children.push([String(child).split("(")[0].split("_QML")[0]]
                                .concat(rectangle(child, item)));
                            if (child instanceof ShellControl)
                                card.buttons.push([child.accessibleName].concat(rectangle(child, null)));
                        });
                        page.cards.push(card);
                    }
                    if (item instanceof PanelRow && @@SESSION@@.indexOf(item.title) >= 0)
                        report.session[item.title] = item.glyph;
                    if (item instanceof PanelRow && item.objectName.startsWith("machine-power-"))
                        report.machine[item.objectName.slice(14)] = item.glyph;
                    if (item instanceof ShellControl && item.accessibleName === "Lock the screen")
                        walk(item, child => {
                            if (child instanceof ShellIcon)
                                report.panelLock.push(child.text);
                        });
                });
                report.pages.push(page);
            }

            const networks = @@NETWORKS@@;
            // The map is measured without networks first. Then these arrive and
            // stay, for the pages after it too.
            const selections = networks.map((row, at) => ["sfere/" + row.name, workspaceSurface, () => {
                if (at === 0) {
                    sharedState.networksMapVisible = true;
                    sharedState.networkFixtureComplete(JSON.stringify(networks), 0);
                }
                const seal = find(workspaceSurface, "sfere-view");
                seal.select(seal.networks.findIndex(network => network.name === row.name));
                return seal.selected !== null && seal.selected.name === row.name;
            }]);
            const steps = [];
            for (const view of sharedSurfaces.destinations) {
                const pages = sharedSurfaces.subpages[view]
                    .concat(view === "controls" ? ["networks", "nitro"] : []);
                for (const page of pages)
                    steps.push([view + "/" + page, workspaceSurface, () => {
                        sharedSurfaces.openWorkspacePage(view, page);
                        return sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === view
                            && sharedSurfaces.subpage === page;
                    }]);
                if (view === "sfere")
                    steps.push(...selections);
            }
            steps.push(["machines/selected", workspaceSurface, () =>
                sharedSurfaces.openWorkspace("machines") !== false
                && sharedSurfaces.selectMachine("fixture-001", 1)]);
            steps.push(["system panel", systemPanel, () => {
                sharedSurfaces.dismissAll();
                sharedSurfaces.openSystemPanel("");
                return systemPanel.visible;
            }]);
            steps.push(["launcher", launcher, () => {
                sharedSurfaces.dismissAll();
                sharedSurfaces.openLauncher("");
                launcher.query = "f";
                return launcher.visible;
            }]);

            // An error ends the scene at once, with its text, not at the time limit.
            function guarded(act) {
                try {
                    act();
                } catch (error) {
                    console.error(String(error));
                    Qt.exit(1);
                }
            }

            let index = 0;
            function next() {
                if (index >= steps.length) {
                    for (const name of ["power", "lock", "suspend", "restart", "logout", "grid", "stateOff"])
                        report.glyphs[name] = sharedIcons[name];
                    report.launcherLock = launcher.commands
                        .filter(entry => entry.action === "session-lock").map(entry => entry.glyph);
                    console.log("FINISH " + JSON.stringify(report));
                    Qt.exit(0);
                    return;
                }
                const [name, root, open] = steps[index];
                if (!open())
                    throw new Error("could not open " + name);
                settleTimer.callback = () => guarded(() => {
                    measure(name, root);
                    index += 1;
                    if (["devices/usb", "workbench/candidates"].indexOf(name) < 0 || @@OUTPUT@@ === "") {
                        next();
                        return;
                    }
                    window.contentItem.grabToImage(result => guarded(() => {
                        if (!result.saveToFile(@@OUTPUT@@ + "-" + name.replace("/", "-") + ".png"))
                            throw new Error("capture failed");
                        next();
                    }));
                });
                settleTimer.interval = 250;
                settleTimer.restart();
            }
            guarded(next);
            return;
"""


def run_scene(runner: str, directory: Path, source: str, name: str) -> dict:
    scene = directory / "scenario.qml"
    scene.write_text(source, encoding="utf-8")
    try:
        result = subprocess.run(
            [runner, str(scene)], capture_output=True, text=True, timeout=SCENE_TIMEOUT, check=False,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                 "QT_FORCE_STDERR_LOGGING": "1", "QT_SCALE_FACTOR": "1"})
    except subprocess.TimeoutExpired as error:
        output = (error.stderr or b"").decode(errors="replace")
        raise SystemExit(f"Shell finish contract: {name} never completed\n{output}") from None
    lines = result.stderr.splitlines()
    reports = [line.split("FINISH ", 1)[1] for line in lines if "FINISH " in line]
    noise = [line for line in lines if line.strip() and "FINISH " not in line
             and "QStandardPaths" not in line and not line.startswith("qt.tools.qmlscene.deprecated:")]
    require(result.returncode == 0 and len(reports) == 1 and not noise,
            f"{name} failed ({result.returncode})\n" + "\n".join(noise))
    return json.loads(reports[0])


class Picture:
    """The brightness of one capture, by pixel."""

    def __init__(self, path: Path, size: tuple[int, int]) -> None:
        self.width, self.height = size
        self.data = png_pixels(path, size)

    def level(self, x: int, y: int) -> int:
        at = 3 * (y * self.width + x)
        return sum(self.data[at:at + 3])


def ink_centre(picture: Picture, control: dict) -> float:
    """The middle of the drawn capitals, from the top of their control."""
    edge = control["border"] + 1
    top, bottom = round(control["y"]) + edge, round(control["y"] + control["height"]) - edge
    columns = range(round(control["left"]), round(control["left"] + control["width"]))
    rows = [max(picture.level(x, y) for x in columns) for y in range(top, bottom)]
    # A letter's edge that covers less than half a pixel is not its body.
    inked = [index for index, level in enumerate(rows) if 2 * level > 3 * 255]
    require(bool(inked), f"no text was drawn for {control['role']}")
    return edge + (inked[0] + inked[-1] + 1) / 2


def check_centres(picture: Picture, report: dict) -> str:
    require(len(report["controls"]) == 2 * 3 * len(ROLES), "the grid lost a control")
    worst = 0.0
    for control in report["controls"]:
        off = ink_centre(picture, control) - control["height"] / 2
        worst = max(worst, abs(off))
        require(abs(off) <= 1,
                f"the capitals of {control['role']} stand {off:+.1f} px from the centre of a control "
                f"{control['height']:g} px high" + (", beside an icon" if control["icon"] else ""))
    return f"{worst:.1f}"


def check_height(where: str, height: float, lines: int, line: int) -> None:
    require(height == int(height), f"{where} is {height:.4f} px high, not a whole number")
    require(height - 1.3 * line * lines <= 2 * lines,
            f"{where} is {height:g} px high, more than 2 px a line over {1.3 * line * lines:.1f}")


def check_texts(report: dict) -> None:
    for text in report["texts"]:
        where = f"{text['role']}, {text['shape']},"
        require(text["family"], f"{where} is not measured in the shell's font")
        require(text["lines"] == text["expected"], f"{where} has {text['lines']} lines")
        check_height(where, text["height"], text["lines"], text["line"])
        pitch = text["height"] / text["lines"] / text["line"]
        require(abs(pitch * text["line"] - 1.3 * text["line"]) <= 0.5,
                f"{where} has lines of {pitch:.2f}, not 1.3")
    for role in ROLES:
        baseline = {text["shape"]: text["baseline"] for text in report["texts"] if text["role"] == role}
        require(baseline["one line at most"] == baseline["one line"],
                f"{role}: a text limited to one line does not stand where one line stands")


def check_labels(size: str, report: dict) -> int:
    count = 0
    for page in report["pages"]:
        require(bool(page["labels"]), f"{page['name']} at {size} shows no text")
        for label in page["labels"]:
            check_height(f"{page['name']} at {size}: {label['text']!r}",
                         label["height"], max(label["lines"], KEPT_LINES.get(label["name"], 0)), label["line"])
            count += 1
    return count


def check_rules(size: str, report: dict) -> None:
    """The rule of every network is drawn, and takes the same height up to three lines."""
    heights = {}
    for row in runtime.NETWORK_ROWS:
        found = [label for page in report["pages"] if page["name"] == f"sfere/{row['name']}"
                 for label in page["labels"] if label["name"] == "sfere-panel-rule"]
        require(len(found) == 1, f"the panel under the seal shows no rule for {row['name']} at {size}")
        if found[0]["lines"] <= KEPT_LINES["sfere-panel-rule"]:
            heights[row["name"]] = found[0]["height"]
    # Only the narrow page may be short of room for the longer rules.
    require(len(heights) == len(runtime.NETWORK_ROWS) or size != f"{PAGE_SIZES[0][0]}x{PAGE_SIZES[0][1]}",
            f"a rule under the seal needs more than three lines at {size}")
    require(len(set(heights.values())) == 1,
            f"the rule under the seal changes height with the network at {size}: {heights}")


def cards_of(report: dict, name: str) -> list[dict]:
    pages = [page for page in report["pages"] if page["name"] == name]
    require(len(pages) == 1 and len(pages[0]["cards"]) >= 3, f"{name} shows no cards")
    return pages[0]["cards"]


def check_cards(size: str, report: dict, capture: Callable[[str], Picture] | None) -> int:
    buttons = 0
    for name in ("devices/usb", "workbench/candidates"):
        picture = capture(name) if capture else None
        for card in cards_of(report, name):
            where = f"{name} at {size}: the card {card['name'] or 'without a name'}"
            for kind, x, y, width, height in card["children"]:
                # The card draws its content only inside its padding.
                inside = 0 if (x, y) == (0, 0) or height <= 4 else card["padding"]
                require(x >= inside and y >= inside and x + width <= card["width"] - inside + 0.001
                        and y + height <= card["height"] - inside + 0.001,
                        f"{where} has a {kind} that reaches outside it: {x}, {y}, {width} x {height}")
            for label, x, y, width, height in card["buttons"] if picture else ():
                middle = round(x + width / 2)
                upper, lower = round(y), round(y + height) - 1
                ground = picture.level(middle, upper - 2)
                drawn = [abs(picture.level(middle, row) - ground) for row in (upper, lower)]
                require(min(drawn) >= 10 and abs(drawn[0] - drawn[1]) <= 3,
                        f"{where}: the button {label!r} lost its bottom edge")
                buttons += 1
    return buttons


def check_glyphs(report: dict) -> None:
    glyphs, session = report["glyphs"], report["session"]
    require(set(session) == set(SESSION), f"Control Center shows only {sorted(session)}")
    require(len(set(session.values())) == len(SESSION),
            "two of Lock, Suspend, Reboot, Log out and Power off have the same glyph")
    require([session[title] for title in SESSION]
            == [glyphs[name] for name in ("lock", "suspend", "restart", "logout", "power")],
            "a session action has another action's glyph")
    require(report["launcherLock"] == [glyphs["lock"]], "Lock in the launcher has another glyph")
    require(report["panelLock"] == [glyphs["lock"]], "Lock in the System panel has another glyph")
    require(report["machine"] == {"start": glyphs["power"], "shutdown": glyphs["power"],
                                  "reboot": glyphs["restart"]},
            "a Machine's power actions have other glyphs than the host's")
    require(glyphs["stateOff"] == glyphs["power"], "the state off lost the power sign")


def grid_scene(output: Path) -> str:
    return (GRID_SCENE
            .replace("@@WIDTH@@", str(GRID[0])).replace("@@HEIGHT@@", str(GRID[1]))
            .replace("@@ROLES@@", json.dumps(ROLES)).replace("@@OUTPUT@@", json.dumps(str(output)))
            .replace("@@PALETTE@@", runtime.PALETTE.read_text(encoding="utf-8")))


def pages_scene(size: tuple[int, int], output: str) -> str:
    body = (PAGES.replace("@@USB@@", json.dumps(runtime.USB_ANSWER))
            .replace("@@NETWORKS@@", json.dumps(runtime.NETWORK_ROWS))
            .replace("@@WORKBENCH@@", json.dumps(runtime.WORKBENCH_ANSWER))
            .replace("@@SESSION@@", json.dumps(SESSION)).replace("@@OUTPUT@@", json.dumps(output)))
    source, messages = runtime.scenario_source(*size, runtime.machines(6), body)
    require(not messages, "the page scene has checks its exit code cannot carry")
    return source


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--renders", type=Path, metavar="DIR")
    arguments = parser.parse_args()

    constants = icon_constants(ICONS.read_text(encoding="utf-8"))
    skipped = check_icons(constants)
    if skipped:
        print("  " + skipped)

    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    if not runner:
        require(os.environ.get("HYPERLAB_REQUIRE_QML_RUNTIME") != "1",
                "Qt 6 qmlscene is required on this runner but not installed")
        print("Shell finish contract: OK (drawn checks SKIPPED, no Qt 6 qmlscene)")
        return 0

    with tempfile.TemporaryDirectory(prefix="hyperlab-finish-") as temporary:
        renders = arguments.renders.resolve() if arguments.renders else Path(temporary)
        renders.mkdir(parents=True, exist_ok=True)
        scenes = {"grid": grid_scene(renders / "grid.png")}
        for size in PAGE_SIZES:
            # Only the wide page shows every card at once.
            output = str(renders / "page") if size == PAGE_SIZES[0] else ""
            scenes[f"{size[0]}x{size[1]}"] = pages_scene(size, output)
        stages = {name: runtime.stage() for name in scenes}
        try:
            with ThreadPoolExecutor(len(scenes)) as pool:
                running = {name: pool.submit(run_scene, runner, stages[name], source, name)
                           for name, source in scenes.items()}
                reports = {name: future.result() for name, future in running.items()}
        finally:
            for directory in stages.values():
                shutil.rmtree(directory, ignore_errors=True)

        grid = reports.pop("grid")
        missing = [font for font in (SANS_FONT, NERD_FONT) if font not in grid["fonts"]]
        if missing:
            print(f"  centres and line heights SKIPPED, not installed: {', '.join(missing)}")
        else:
            check_texts(grid)
            worst = check_centres(Picture(renders / "grid.png", GRID), grid)
            print(f"  the capitals stand at most {worst} px from the centre of their control")
        labels = buttons = 0
        for size, report in reports.items():
            check_glyphs(report)
            labels += check_labels(size, report)
            check_rules(size, report)
            wide = size == f"{PAGE_SIZES[0][0]}x{PAGE_SIZES[0][1]}"
            buttons += check_cards(size, report, (
                lambda name: Picture(renders / f"page-{name.replace('/', '-')}.png", PAGE_SIZES[0])) if wide else None)
        require(buttons >= 10, "the cards show no buttons")

    print(f"Shell finish contract: OK ({len(constants)} icons, {labels} labels, {buttons} buttons on cards)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
