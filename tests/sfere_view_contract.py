#!/usr/bin/env python3
"""Execute the Sfere seal with existing shell sources and inert transports.

The view is the seal of ADR 0069: the host keystone (geometry B, ADR 0056)
at the centre, one glass sphere per network of `hyperlabctl --json net list`
on an engraved floor, one port and one spoke per network, sealed and broken
exactly for an isolated network, Machines still on their rings and a panel
with the selected network's facts and cards. The checks run the real QML
over the real net list formatter (each network's live definition rendered by
the role's own libvirt template) and the repository's palette.

Source checks: the deployed files, no colour literal or constructor, one
33 ms timer and no other clock or animation, the palette and character
tables with the same keys, the atmosphere fed only by geometry and a clock,
and no retyped geometry B number.

Small windows: at each size of SIZES, with the five networks and a Machine in
lab, every text of the details can be read (by wheel, by Page Down), the line
that says there is more tells the truth, no text passes the dividing line, no
line of words is drawn over another or leaves the stage, the words give way in
their order, and the panel takes only height the drawing leaves. At 1920x1080
the places and radii of the spheres are the recorded ones, in every fixture.

`--renders DIR` keeps the five 1920x1080 fixture captures and one of each
small window.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import re
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import patch

import jinja2
import yaml

import host_desktop_common_contract as common
import host_quickshell_runtime_contract as runtime
from host_quickshell_qml_wiring_contract import blocks, strip_noise
from machine_sphere_contract import string_literals
from product_symbol_geometry_contract import EXPECTED as GEOMETRY_B
from trust_pool_v3_generated_contract import png_pixels

ROOT = runtime.ROOT
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))
from hyperlabctl.commands.net import NetCommand  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/sfere-view.json"
VIEW_FILES = ("SfereView.qml", "SealFloor.qml", "SealAmbient.qml", "HostKeystone.qml",
              "SealSpoke.qml", "SealNetwork.qml", "SealPanel.qml")
# The atmosphere's whole interface: the seal's geometry and one clock.
AMBIENT_INPUTS = {"tokens", "theme", "active", "time", "centreX", "floorY", "radius", "tilt",
                  "hostX", "hostY", "hostRadius"}

# Each size with how the words must give way there: whether the drawing is
# spread, "isolated · sealed" has its own line, and the host's sentence is
# still drawn. The harness window has a 37 px bar over the page. The last
# word says that the Machine inventory is stale, which makes every line
# longer, the freshness line most of all.
SIZES = (
    (1280, 720, {"spread": True, "apart": False, "sentence": True}, False),
    (1366, 768, {"spread": True, "apart": False, "sentence": True}, False),
    (945, 1037, {"spread": True, "apart": False, "sentence": True}, False),
    (760, 900, {"spread": True, "apart": True, "sentence": True}, False),
    (700, 1000, {"spread": False, "apart": True, "sentence": False}, False),
    (620, 1000, {"spread": True, "apart": True, "sentence": False}, False),
    (800, 640, {"spread": True, "apart": False, "sentence": False}, False),
    (720, 680, {"spread": True, "apart": False, "sentence": False}, False),
    (1920, 1080, {"spread": False, "apart": False, "sentence": True}, False),
    (1280, 720, {"spread": True, "apart": False, "sentence": True}, True),
    (945, 1037, {"spread": True, "apart": True, "sentence": True}, True),
)
# Where every network's details are read to the end, by wheel and by key.
READ_WHOLE = ((1280, 720), (1366, 768), (945, 1037))
# Pages too low for every step: how many pixels of the nearest network's words
# the stage cut off at the bottom before small windows were looked at. The
# steps may not cut more. There the blank space of two lines may meet by a few
# pixels, their letters may not.
LOW = {(800, 640): 22.03, (720, 680): 0}
# Where Machines outside the seal are listed in the corner of a narrow page.
CROWDED = (620, 1000)
EXTERNAL = [{"name": name, "state": "running", "networks": ["hl-lab-testbed"]} for name in ("hl-lab-host", "hl-lab-peer")]
# The drawing at 1920x1080 before small windows were looked at: the seal's
# radius, then the x, y and radius of each sphere on the stage.
FULL_SIZE = {
    "radius": 400.7614,
    "places": {
        "clean": (960.0, 368.7791, 49.1268),
        "dirty": (578.8532, 275.0696, 45.2839),
        "dev": (724.4383, 123.4444, 39.0659),
        "lab": (1195.5617, 123.4444, 39.0659),
        "services": (1341.1468, 275.0696, 45.2839),
    },
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit("Sfere view contract: " + message)


def definitions() -> dict[str, str]:
    """Each declared network rendered by the role's own libvirt template."""
    config = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    leases = yaml.safe_load((ROOT / "group_vars/all/services.yml").read_text())["service_dhcp_leases"]
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(pattern, replacement, value)
    template = environment.from_string((ROOT / "roles/network_domains/templates/net.xml.j2").read_text())
    return {entry["name"]: template.render(item=entry, service_dhcp_leases=leases)
            for entry in config["network_domains"]}


def network_rows() -> list[dict]:
    """The real net list formatter, with a declared and active network fixture."""
    config = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    xml = definitions()
    ctx = SimpleNamespace(config=SimpleNamespace(var=lambda key, default: config.get(key, default)),
                          virsh=lambda verb, name: SimpleNamespace(ok=verb == "net-dumpxml" and name in xml,
                                                                    stdout=xml.get(name, "")))
    with patch("hyperlabctl.commands.net.doc.build", return_value={
        "networks": {"missing": [], "inactive": []}
    }), redirect_stdout(io.StringIO()) as out:
        require(NetCommand().run(SimpleNamespace(net_action="list", json=True), ctx) == 0,
                "net list fixture failed")
    return json.loads(out.getvalue())


def object_literal(source: str, name: str) -> dict:
    match = re.search(r"readonly property var " + name + r":\s*\(\{(.*?)\}\)", source, re.S)
    require(match is not None, f"SfereView.qml has no {name} table")
    return json.loads("{" + match[1] + "}")


def source_contract() -> None:
    import gi
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    coordinator = (runtime.QML / "ShellSurfaces.qml").read_text()
    destinations = re.search(r"readonly property var destinations:\s*(\[[^]]*\])", coordinator)
    require(destinations is not None and json.loads(destinations[1])[0] == "sfere",
            "Sfere is not the first workspace destination")
    deploy = yaml.safe_load((ROOT / "group_vars/all/host-desktop.yml").read_text())
    installed = deploy["host_desktop_common_shell_stage"]["surface_files"]
    colour = Gdk.RGBA()
    timers = 0
    for name in VIEW_FILES:
        require(name in installed, f"{name} is absent from the installed shell")
        source = (runtime.QML / name).read_text()
        literals = string_literals(source)
        require(not any(colour.parse(word) or re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl|hsv)a?\(", word)
                        for word in literals), f"colour literal in {name}")
        clean = strip_noise(source)
        require(not re.search(r"\bQt\.(?:rgba?|hsla?|hsva?|color|darker|lighter|tint)\s*\(", clean),
                f"colour constructor in {name}")
        # `NumberAnimation on angle { ... }` and `Behavior on x { ... }` are
        # the same objects in property-value-source form: refused alike.
        require(not re.search(r"\b(?:\w*Animation|Transition|Behavior|Process|FileView|FrameAnimation)"
                              r"(?:\s+on\s+[\w.]+)?\s*\{", clean),
                f"{name} gained an animation or a data transport")
        timers += len(re.findall(r"\bTimer\s*\{", clean))
        for number in ("0.685", "0.41", "0.555", "0.057", "0.413", "0.46"):
            require(not re.search(r"(?<![\d.])" + re.escape(number) + r"(?!\d)", clean),
                    f"{name} retypes the geometry B number {number}")
    view = strip_noise((runtime.QML / "SfereView.qml").read_text())
    clocks = re.findall(r"\bTimer\s*\{(.*?)\n    \}", view, re.S)
    require(timers == 1 and len(clocks) == 1 and re.search(r"\binterval:\s*33\b", clocks[0]),
            "the seal must have exactly one timer, at 33 ms")
    written = (runtime.QML / "SfereView.qml").read_text()
    palette = object_literal(written, "networkPalette")
    characters = object_literal(written, "networkCharacters")
    require(set(palette) == set(characters), "the palette and character tables have different keys")
    require(all(value == "dom_" + key for key, value in palette.items()),
            "a network colour is not its dom_ palette entry")
    keystone = strip_noise((runtime.QML / "HostKeystone.qml").read_text())
    require(len(list(blocks(keystone, "IsolationGlyph", False))) == 1
            and len(list(blocks(keystone, "NetworkSphere", False))) == 1,
            "the host keystone must reuse geometry B and the host sphere")
    require(len(list(blocks(strip_noise((runtime.QML / "SealNetwork.qml").read_text()),
                            "NetworkSphere", False))) == 1, "a network must be a NetworkSphere")
    ambient = strip_noise((runtime.QML / "SealAmbient.qml").read_text())
    declared = set(re.findall(r"(?m)^    (?:required )?property \w+ (\w+)", ambient))
    inputs = set(re.findall(r"(?m)^    required property \w+ (\w+)", ambient))
    require(inputs == AMBIENT_INPUTS and not (declared - inputs) - {
        "ringTurnSeconds", "rayTurnSeconds", "ringAngle", "rayAngle", "moteCount", "tickCount",
        "rayCount", "tone", "clear"}, f"the atmosphere gained an input: {sorted(declared)}")
    instance = list(blocks(view, "SealAmbient", True))
    require(len(instance) == 1, "the view must draw one atmosphere")
    bound = set(re.findall(r"(?m)^\s{16}(\w+):", instance[0]))
    require(bound <= AMBIENT_INPUTS | {"objectName", "anchors"},
            f"the view passes the atmosphere more than geometry and a clock: {sorted(bound)}")
    require(not re.search(r"\b(?:network|machine|lit|place|port)", ambient, re.I),
            "the atmosphere reads a network or a Machine")
    root = (runtime.QML / "shell.qml").read_text()
    require("networksMapVisible:" in root, "the root does not expose map visibility to the shared network source")


SETUP = r'''
            sharedTokens.reducedMotion = true;
            const fixture = @@CASE@@;
            const networks = @@NETWORKS@@;
            const palette = @@PALETTE@@;
            const ladder = @@LADDER@@;
            const geometry = @@GEOMETRY@@;
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                machines: fixture.machines.map(row => ({name: row.name, state: row.state, networks: row.networks,
                                                       managed: true}))
                    .concat(fixture.external.map(row => Object.assign({managed: false}, row)))}));
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedSurfaces.openWorkspace("sfere");
            const view = find(workspaceSurface, "sfere-view");
            check(view !== null && view.visible, "Sfere view did not open");
            if (!view) { Qt.exit(1); return; }
            function nodes(root, predicate) {
                let out = predicate(root) ? [root] : [];
                for (const child of root.children || []) out = out.concat(nodes(child, predicate));
                return out;
            }
            function named(prefix) { return nodes(view, item => item.objectName.indexOf(prefix) === 0); }
            // The ShapePaths actually drawn under an item, by objectName.
            function drawn(root, name) {
                const out = [];
                for (const node of nodes(root, () => true))
                    for (const path of node.data || [])
                        if (path && path.objectName === name) out.push(path);
                return out;
            }
            function shown(item) {
                for (let node = item; node; node = node.parent) if (!node.visible || node.opacity === 0) return false;
                return true;
            }
            function answerNetworks(rows) {
                if (!sharedState.networksInFlight) sharedState.requestNetworks();
                sharedState.finishNetworks(sharedState.networksFlightGeneration, JSON.stringify(rows), 0);
                keyEvents.wait(30);
            }
            keyEvents.wait(30);
            check(sharedState.networksReadable && sharedState.networksInFlight,
                  "opening Sfere did not reuse the enabled Networks reader");
            answerNetworks(networks);
            const keystone = find(view, "sfere-host");
            const managed = fixture.machines;
            function inNetwork(name) { return managed.filter(row => (row.networks || []).indexOf(name) >= 0); }
            if (fixture.stale === "machines") {
                sharedState.machinesObservedAt = Date.now() - 600000;
                sharedState.observationNow = Date.now();
                keyEvents.wait(30);
            }
'''

CHECKS = r'''
            check(workspaceSurface.destinations[0].id === "sfere", "Sfere is not the first visible tab");
            const machinesCurrent = fixture.stale !== "machines";
            // One port per listed network, in the source's order, and nothing else.
            const ports = named("sfere-port-");
            check(ports.length === networks.length
                  && networks.every((row, i) => ports[i] && ports[i].network === row.name),
                  "port set differs from the network source");
            const spokes = named("sfere-spoke-");
            check(spokes.length === networks.length
                  && networks.every((row, i) => spokes[i] && spokes[i].network === row.name),
                  "spoke set differs from the network source");
            for (let i = 0; i < networks.length; i++) {
                const row = networks[i], isolated = row.forward === "isolated";
                check(ports[i].sealed === isolated && spokes[i].broken === isolated,
                      "sealed port or broken spoke differs from forward isolated");
                // What is drawn, not only what is asked: a whole spoke and an
                // open port exactly when not isolated, the broken ends, the
                // seal and the slash exactly when isolated.
                const whole = drawn(spokes[i], "sfere-path-whole"), broken = drawn(spokes[i], "sfere-path-broken");
                const open = drawn(ports[i], "sfere-path-open"), slash = drawn(ports[i], "sfere-path-slash");
                check(whole.length === 2 && broken.length === 2
                      && whole.every(path => (path.strokeColor.a > 0) === !isolated)
                      && broken.every(path => (path.strokeColor.a > 0) === isolated),
                      "the drawn spoke is whole for an isolated network or broken for another");
                check(open.length === 1 && slash.length === 1
                      && (open[0].fillColor.a > 0) === !isolated && (slash[0].strokeColor.a > 0) === isolated,
                      "the drawn port is open for an isolated network or sealed for another");
                // The spoke leaves from its own port.
                const port = ports[i].mapToItem(spokes[i], ports[i].width / 2, ports[i].height / 2);
                check(Math.hypot(port.x - spokes[i].fromX, port.y - spokes[i].fromY) < 1.5,
                      "a spoke does not leave from its network's port");
                const sphere = find(view, "sfere-sphere-" + row.name);
                const known = Object.prototype.hasOwnProperty.call(palette, "dom_" + row.name)
                    && view.knownNetwork(row.name);
                check(sphere !== null && Qt.colorEqual(sphere.colour,
                          known ? palette["dom_" + row.name] : sharedTheme.textSecondary),
                      "a network sphere is not in its palette colour");
                check(sphere.character === (known ? view.networkCharacters[row.name] : 1),
                      "a network sphere has the wrong character");
                const running = inNetwork(row.name).filter(m => m.state === "running").length;
                check((sphere.lit > 0) === (machinesCurrent && running > 0),
                      "a core is lit where no managed Machine runs, or dark where one does");
                const words = find(view, "sfere-state-" + row.name).text;
                const count = inNetwork(row.name).length;
                if (count === 0)
                    check(words.indexOf(isolated ? "isolated · sealed" : "empty") === 0,
                          "an empty network does not say so");
                else
                    check(words.indexOf(count + (count === 1 ? " machine · " : " machines · ")
                              + (machinesCurrent && running > 0 ? "lit: " : "") + running + " running") === 0
                          && (words.indexOf("isolated · sealed") >= 0) === isolated,
                          "a network's words differ from its Machines");
                // Electrons: one per managed Machine up to eight, then +N.
                const rings = nodes(sphere.parent, item => item.objectName.indexOf("sfere-ring-" + row.name + "-") === 0);
                check(rings.length === Math.min(count, 8), "a network draws the wrong number of rings");
                const more = find(sphere.parent, "sfere-more-" + row.name);
                check(count > 8 ? (more.visible && more.text === "+" + (count - 7)) : true,
                      "a crowded network lost its +N");
                for (const machine of inNetwork(row.name).slice(0, count > 8 ? 0 : 8)) {
                    const dots = nodes(sphere.parent, item => item.objectName === "sfere-electron-" + machine.name
                                                            && item.visible);
                    check(dots.length === 1, "a Machine is not exactly one electron");
                    if (dots.length === 1)
                        check((dots[0].border.width === 0) === (machinesCurrent && machine.state === "running"),
                              "an electron is not bright exactly while its Machine runs and the inventory is current");
                }
            }
            for (const row of fixture.external)
                check(named("sfere-electron-" + row.name).length === 0, "an external Machine sits on a ring");
            const outside = find(view, "sfere-outside");
            for (const row of fixture.external)
                check(visibleText(outside, row.name + " · not managed · outside the seal"),
                      "an external Machine is not listed outside the seal");
            for (const row of managed.filter(row => !row.networks))
                check(visibleText(outside, row.name + " · managed · on no listed network"),
                      "a Machine with unread attachments vanished");
            // Geometry B, from IsolationGlyph and the ADR 0056 table.
            const outer = keystone.outerRadius;
            check(Math.abs(keystone.innerRadius / outer - geometry.arcInnerRatio) < 0.002
                  && Math.abs(keystone.cutOffset / outer - geometry.cutRatio) < 0.002
                  && Math.abs(keystone.ringRadius / outer - geometry.ringRadiusRatio) < 0.002
                  && Math.abs(keystone.ringStroke - Math.max(1, outer * geometry.ringStrokeRatio)) < 0.01
                  && Math.abs(keystone.coreRadius / outer - geometry.coreRadiusRatio) < 0.002,
                  "keystone geometry differs from ADR 0056");
            const core = find(keystone, "sfere-host-core");
            // The host core: character 0 in the glyph's core, in a luminous
            // grey lifted from the host's provenance grey (operator,
            // 2026-11-30): still a grey, lighter than the provenance grey.
            const hostGrey = Qt.color(sharedTheme.provenanceColor("host"));
            const coreTone = Qt.color(core.colour);
            check(core.character === 0 && Math.abs(core.width * core.radiusShare / 2 - keystone.coreRadius) < 0.01
                  && Qt.colorEqual(core.colour, sharedTheme.mix(hostGrey, sharedTheme.textPrimary, 0.45))
                  && Math.max(coreTone.r, coreTone.g, coreTone.b) - Math.min(coreTone.r, coreTone.g, coreTone.b) < 0.06
                  && coreTone.hslLightness > hostGrey.hslLightness + 0.1,
                  "the host core is not the luminous grey sphere in the glyph's core");
            // No arcs around the host: the glyph draws its ring only, and no
            // words are engraved anywhere on the keystone.
            const glyph = find(keystone, "sfere-host-glyph");
            const letters = nodes(keystone, item => item.modelData !== undefined && item.modelData !== null
                                                  && item.modelData.letter !== undefined);
            check(glyph.blades === false && letters.length === 0 && keystone.engravings === undefined,
                  "the host keystone draws blades or engraving");
            // The glow follows the host's light and sits under the core.
            const glow = find(keystone, "sfere-host-glow");
            check(glow !== null && Math.abs(glow.opacity - Math.min(1, keystone.beat)) < 0.001 && glow.z < core.z,
                  "the host glow does not follow the host's light");
            for (const port of ports) {
                const centre = port.mapToItem(keystone, port.width / 2, port.height / 2);
                check(Math.abs(Math.hypot(centre.x - keystone.width / 2, centre.y - keystone.height / 2)
                               - keystone.ringRadius) < 0.75, "a port is not on the host ring");
            }
            // Freshness, in words and in the host's light.
            const words = find(view, "sfere-freshness").text;
            if (fixture.stale === "machines")
                check(words.indexOf("data from ") === 0 && words.indexOf("Machine inventory not answering") > 0
                      && !view.fresh && view.hostLight < 0.2 && view.beat === 0,
                      "a stale source keeps the heartbeat or does not say so");
            else
                check(words === "data current" && view.fresh, "fresh sources do not read as current");
            // The panel: the selected network's facts, from the source.
            const selected = networks[view.selectedIndex];
            check(find(view, "sfere-panel-title").text === view.title(selected.name)
                  && find(view, "sfere-panel-subnet").text === selected.subnet,
                  "the panel does not show the selected network");
            const gateway = selected.gateway === false ? "none" : (selected.gateway === null ? "unknown" : selected.gateway);
            const dhcp = selected.dhcp === false ? "off" : (selected.dhcp === null ? "unknown"
                : selected.dhcp.start + " – " + selected.dhcp.end);
            const rung = ladder.find(row => row.name === selected.name);
            check(find(view, "sfere-fact-Gateway").text === gateway && find(view, "sfere-fact-DHCP").text === dhcp
                  && find(view, "sfere-fact-GPU level").text === (selected.trust === null ? "none" : String(selected.trust))
                  && (rung === undefined) === (selected.trust === null),
                  "the panel's gateway, DHCP or GPU level differ from net list");
            const cards = nodes(find(view, "sfere-panel-cards"), item => item.machine !== undefined && item.visible);
            check(cards.length === inNetwork(selected.name).length
                  && cards.every(card => !find(card, "machine-sphere-" + card.machine.name)
                                         || !find(card, "machine-sphere-" + card.machine.name).visible),
                  "the panel's cards differ from the network's Machines or show spheres");
            // The screen reader list.
            const spoken = nodes(find(view, "sfere-list"), item => item.Accessible.role === Accessible.ListItem)
                .map(item => item.Accessible.name);
            // The host's whole line: who holds the GPU (ADR 0070), whether
            // the host has focus, then the freshness words.
            const holder = fixture.gpu_owner || "";
            const onSeal = row => Array.isArray(row.networks)
                && row.networks.some(name => networks.some(network => network.name === name));
            const hostGpu = holder === "" ? "holds the GPU" : "GPU lent to " + holder
                + (managed.some(row => row.name === holder && onSeal(row)) ? "" : ", outside the seal");
            check(spoken[0] === "Host, every path passes here, " + hostGpu
                      + (sharedState.focusedMachine.kind === "host" ? ", has focus" : "") + ", " + words
                  && networks.every(row => spoken.some(line => line.indexOf(view.title(row.name) + ", ") === 0))
                  && managed.every(row => !row.networks || spoken.some(line => line.indexOf(row.name + ", ") === 0)),
                  "the screen reader list lost a network, a Machine or the freshness line");
            // Every sphere and its words stay on the stage.
            const stage = find(view, "sfere-stage");
            for (const row of networks) {
                const sphere = find(view, "sfere-sphere-" + row.name), label = find(view, "sfere-words-" + row.name);
                for (const item of [sphere, label]) {
                    const corner = item.mapToItem(stage, 0, 0), far = item.mapToItem(stage, item.width, item.height);
                    check(view.zoomed || (corner.x >= 0 && corner.y >= 0 && far.x <= stage.width && far.y <= stage.height),
                          "a network or its words leave the stage");
                }
            }
            check(sharedMachineActions.operations.length === 0, "the seal performed a Machine operation");
'''

INTERACTION = r'''
            const order = networks.map(row => row.name);
            const first = find(view, "sfere-network-" + order[0]);
            check(first.activeFocusOnTab && nodes(view, item => item.objectName.indexOf("sfere-network-") === 0
                                                       && item.activeFocusOnTab).length === 1,
                  "Tab does not enter the stage at one network");
            first.forceActiveFocus();
            for (let index = 0; index < order.length; index++) {
                check(find(view, "sfere-network-" + order[index]).activeFocus, "arrows did not follow seal order");
                keyEvents.keyClick(Qt.Key_Right);
            }
            check(first.activeFocus, "arrows did not wrap in seal order");
            const dev = order.indexOf("dev");
            for (let index = 0; index < dev; index++) keyEvents.keyClick(Qt.Key_Right);
            keyEvents.keyClick(Qt.Key_Return);
            check(view.selected.name === "dev" && !view.zoomed && find(view, "sfere-panel-title").text === "Dev",
                  "Enter did not select the network");
            keyEvents.keyClick(Qt.Key_Return);
            check(view.zoomed && view.entered === dev && view.camS === 2.1 && find(view, "sfere-title").text === "Dev",
                  "Enter again did not enter the network at once with reduced motion");
            keyEvents.keyClick(Qt.Key_Right);
            const devMachines = inNetwork("dev").map(row => row.name);
            check(devMachines.indexOf(view.machineCursor) >= 0, "arrows inside a network did not reach its Machines");
            const cursor = view.machineCursor;
            keyEvents.keyClick(Qt.Key_Return);
            check(find(view, "sfere-panel-cards") && nodes(find(view, "sfere-panel-cards"),
                      item => item.machine !== undefined && item.selected).map(card => card.machine.name).join() === cursor,
                  "Enter on a Machine did not select its card");
            keyEvents.keyClick(Qt.Key_Escape);
            check(!view.zoomed && view.camS === 1 && sharedSurfaces.workspaceOpen,
                  "Esc did not return to the whole seal");
            keyEvents.keyClick(Qt.Key_Plus);
            check(view.zoomed && view.entered === dev, "+ did not enter the network");
            find(view, "sfere-leave").activate();
            check(!view.zoomed, "the whole-seal button did not return");
            find(view, "sfere-enter").activate();
            check(view.zoomed && view.entered === dev, "the Enter button did not enter the selected network");
            find(view, "sfere-leave").activate();
            const lab = find(view, "sfere-network-lab");
            keyEvents.mouseClick(lab, lab.width / 2, lab.height / 2);
            check(view.selected.name === "lab" && !view.zoomed, "a click did not select the network");
            keyEvents.mouseClick(lab, lab.width / 2, lab.height / 2);
            check(view.zoomed && view.networks[view.entered].name === "lab", "a second click did not enter");
            find(view, "sfere-leave").activate();
            view.select(dev);
            const card = nodes(find(view, "sfere-panel-cards"), item => item.machine !== undefined
                               && item.machine.name === "dev-desk")[0];
            check(card !== undefined, "the dev card is missing");
            if (card) card.activated();
            check(sharedSurfaces.workspaceView === "machines" && sharedSurfaces.selectedMachineId === "dev-desk",
                  "a card did not open the existing Machine pane");
            sharedSurfaces.closeWorkspace();
            const identity = find(rail, "rail-identity");
            identity.forceActiveFocus();
            keyEvents.keyClick(Qt.Key_Return);
            check(sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === "sfere" && !sharedSurfaces.launcherOpen,
                  "the glyph did not open Sfere");
            keyEvents.wait(30);
            // Sources that fail never look like an empty seal.
            sharedState.applyFeatures('{"networks_view_enabled":false}');
            keyEvents.wait(30);
            check(named("sfere-port-").length === 0 && find(view, "sfere-absence").visible
                  && find(view, "sfere-freshness").text.indexOf("Network inventory is off on this host") >= 0,
                  "a disabled network read drew networks or kept the data current");
            check(nodes(find(view, "sfere-panel-cards"), item => item.machine !== undefined && item.visible).length
                  === sharedState.machines.length,
                  "with no network shown, a managed Machine is no longer one card away");
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            // The flight started before the switch is retired first; the
            // fresh read it queued is the one that draws again.
            answerNetworks(networks);
            answerNetworks(networks);
            check(view.networks.length === networks.length, "re-enabling the network read drew no network");
            sharedState.applyMachinePayload("unreadable");
            keyEvents.wait(30);
            check(find(view, "sfere-unavailable").visible && !find(view, "sfere-create").visible
                  && view.networks.every(network => !network.lit)
                  && find(view, "sfere-freshness").text.indexOf("Machine inventory not answering") >= 0,
                  "an unreadable Machine inventory lit a core, offered Create or read as current");
            check(find(view, "sfere-panel-empty").text.indexOf("Machines unknown") === 0
                  && find(view, "sfere-panel-summary").text === "Machines unknown",
                  "an unreadable Machine inventory reads as an empty network in the panel");
            check(sharedMachineActions.operations.length === 0, "the seal performed a Machine operation");
'''

MOTION = r'''
            // What moves, and only then.
            sharedTokens.reducedMotion = false;
            sharedState.applyAmbientMotion(null);
            keyEvents.wait(250);
            const ambient = find(view, "sfere-ambient");
            check(view.ambientActive && view.coresMoving && ambient.active,
                  "ambient motion or a lit core does not move on a shown seal");
            let times = [view.ambientTime, view.coreTime];
            keyEvents.wait(300);
            check(view.ambientTime > times[0] && view.coreTime > times[1], "the clock did not advance");
            check(named("sfere-ambient-motes").length === 1 && nodes(ambient, item => item.mote !== undefined).length > 0,
                  "the dust is not drawn while ambient motion is on");
            // The atmosphere is the same for every network: lighting every
            // core changes nothing in it.
            ambient.time = 42;
            const before = JSON.stringify(Array.from({length: ambient.moteCount}, (_, i) => ambient.moteAt(i, 42)))
                + ambient.ringAngle + ambient.rayAngle;
            sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines:
                sharedState.machines.map(row => Object.assign({}, row, {state: "running"}))}));
            keyEvents.wait(30);
            check(view.networks.filter(n => n.lit).length >= 2, "lighting every core failed");
            check(JSON.stringify(Array.from({length: ambient.moteCount}, (_, i) => ambient.moteAt(i, 42)))
                  + ambient.ringAngle + ambient.rayAngle === before,
                  "the atmosphere changed with the networks' state");
            // Uniform motion, so nothing about a place can change it: each
            // mote's x and y are the projection of its place on the seal's
            // unit plane and its rise, it turns round the centre at one
            // steady rate and rises at another, wherever it is.
            for (let i = 0; i < ambient.moteCount; i++) {
                let rate = null, climb = null, uniform = true;
                for (let step = 0; step < 1200; step++) {
                    const t = step * 0.5, a = ambient.moteAt(i, t), b = ambient.moteAt(i, t + 0.5);
                    uniform = uniform
                        && Math.abs(a.x - (ambient.centreX + a.u * ambient.radius)) < 1e-6
                        && Math.abs(a.y - (ambient.floorY + a.v * ambient.radius * ambient.tilt - a.rise)) < 1e-6
                        && Math.abs(Math.hypot(a.u, a.v) - Math.hypot(b.u, b.v)) < 1e-9;
                    let turn = Math.atan2(b.v, b.u) - Math.atan2(a.v, a.u);
                    turn -= Math.round(turn / (2 * Math.PI)) * 2 * Math.PI;
                    rate = rate === null ? turn : rate;
                    uniform = uniform && Math.abs(turn - rate) < 1e-9;
                    if (b.rise >= a.rise) {
                        climb = climb === null ? b.rise - a.rise : climb;
                        uniform = uniform && Math.abs(b.rise - a.rise - climb) < 1e-6;
                    }
                }
                check(uniform, "a mote's motion depends on where it is");
            }
            ambient.time = Qt.binding(() => view.ambientTime);
            // The setting off: only lit cores keep moving.
            sharedState.applyAmbientMotion("0");
            keyEvents.wait(60);
            times = [view.ambientTime, view.coreTime];
            keyEvents.wait(300);
            check(!view.ambientActive && view.ambientTime === times[0] && view.coreTime > times[1]
                  && nodes(ambient, item => item.mote !== undefined).length === 0,
                  "Ambient motion off did not leave only lit cores moving");
            // Reduced motion: nothing moves, the clock stops.
            sharedState.applyAmbientMotion(null);
            sharedTokens.reducedMotion = true;
            keyEvents.wait(60);
            times = [view.ambientTime, view.coreTime];
            keyEvents.wait(300);
            check(!view.clockNeeded && view.ambientTime === times[0] && view.coreTime === times[1] && view.beat === 0,
                  "reduced motion left something moving");
            sharedTokens.reducedMotion = false;
            // The heartbeat: one beat per successful refresh.
            sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines: sharedState.machines}));
            keyEvents.wait(1500);
            check(view.beat === 0 && !view.beatPending, "the heart kept beating after its beat");
            sharedState.applyGpuPayload(JSON.stringify({known: true, owner: "", bound: false}));
            keyEvents.wait(400);
            check(view.beat > 0 && view.hostLight > 0.55, "a successful refresh did not beat");
            keyEvents.wait(1300);
            check(view.beat === 0, "one refresh beat more than once");
            // A stale source: the core stops and dims, whatever else refreshes.
            sharedState.machinesObservedAt = Date.now() - 600000;
            sharedState.observationNow = Date.now();
            sharedState.applyGpuPayload(JSON.stringify({known: true, owner: "", bound: false}));
            keyEvents.wait(400);
            check(!view.fresh && view.beat === 0 && view.hostLight < 0.2
                  && find(view, "sfere-freshness").text.indexOf("Machine inventory not answering") > 0,
                  "the heart beats with a stale source, or the words do not say so");
            // Half resolution while the GPU is lent.
            check(find(view, "sfere-sphere-dev").textureScale === 1, "the GPU at home drew at half resolution");
            sharedState.applyGpuPayload(JSON.stringify({known: true, owner: "dev-desk", bound: true}));
            check(find(view, "sfere-sphere-dev").textureScale === 0.5 && find(view, "sfere-host-core").textureScale === 0.5,
                  "a lent GPU kept full-resolution sphere effects");
            // A hidden view stops the clock.
            sharedSurfaces.switchWorkspace("machines");
            keyEvents.wait(60);
            check(!view.shown && !view.clockNeeded, "a hidden seal kept its clock running");
            sharedSurfaces.switchWorkspace("sfere");
            keyEvents.wait(60);
            check(view.shown && view.clockNeeded, "the shown seal did not restart its clock");
            // A hidden seal dropped its network rows; shown again, it reads them anew.
            check(view.networks.length === 0, "a hidden seal kept old network rows");
            answerNetworks(networks);
            sharedTokens.reducedMotion = true;
'''

FULL_SIZE_CHECK = r'''
            const today = @@FULL_SIZE@@;
            check(Math.abs(view.sealRadius - today.radius) < 0.01
                  && Object.keys(today.places).every(name => {
                      const place = view.places.find(row => row.name === name);
                      return place && Math.abs(place.x - today.places[name][0]) < 0.01
                          && Math.abs(place.y - today.places[name][1]) < 0.01
                          && Math.abs(place.radius - today.places[name][2]) < 0.01;
                  }), "at 1920x1080 the drawing is not the one of a full page");
'''

SMALL = r'''
            const expected = @@EXPECTED@@, everyNetwork = @@EVERY@@, low = @@LOW@@;
            const stage = find(view, "sfere-stage"), panel = find(view, "sfere-panel");
            const details = find(view, "sfere-panel-details"), more = find(view, "sfere-panel-more");
            // Where the words of a label are inside another item: the text as
            // it is laid out, not the room its label was given.
            function box(item, parent) {
                const width = Math.max(item.contentWidth, 1), left = (item.width - width)
                    * (item.horizontalAlignment === Text.AlignHCenter ? 0.5 : 0);
                const from = item.mapToItem(parent, left, 0);
                const to = item.mapToItem(parent, left + width, Math.min(item.height, item.implicitHeight)
                                                                - (item.singleLine ? 0 : item.lineSpace));
                return {left: from.x, top: from.y, right: to.x, bottom: to.y};
            }
            function texts(root) {
                return nodes(root, item => item.text !== undefined && item.contentWidth !== undefined
                                           && String(item.text).length > 0 && shown(item));
            }
            // Whether every text of the details is inside the panel now.
            function inside(item) {
                const at = box(item, panel);
                return at.top >= 0 && at.bottom <= panel.height && at.left >= 0;
            }
            // Contract 1: read the details from the top to the end one step at
            // a time; every text must have been whole inside the panel once.
            function readAll(step) {
                const seen = [];
                for (let turn = 0; turn < 40; turn++) {
                    for (const item of texts(find(view, "sfere-panel-network")))
                        if (inside(item) && seen.indexOf(item.objectName + item.text) < 0)
                            seen.push(item.objectName + item.text);
                    const before = details.contentY;
                    step();
                    for (let wait = 0; wait < 100 && (wait < 2 || details.moving); wait++) keyEvents.wait(10);
                    if (details.contentY <= before) break;
                }
                return texts(find(view, "sfere-panel-network"))
                    .every(item => seen.indexOf(item.objectName + item.text) >= 0);
            }
            check(details !== null && more !== null, "the details under the seal do not scroll");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            let scrolled = 0;
            for (let turn = 1; turn <= networks.length; turn++) {
                details.contentY = details.contentHeight;
                view.select(turn % networks.length);
                keyEvents.wait(40);
                check(details.contentY === 0, "another network does not start from the top of its details");
                const facts = texts(find(view, "sfere-panel-network"));
                check(facts.length === 14, "the details do not show the title, the subnet, the summary, "
                                           + "five facts and the rule");
                const whole = facts.every(inside);
                check(whole === !more.visible, "the line that says there is more of the details is wrong");
                // Contract 2: nothing passes the line beside the details.
                check(facts.every(item => box(item, panel).right <= panel.factsWidth)
                      && facts.every(item => !item.truncated),
                      "a text of the details passes the dividing line or is cut");
                // An address stands on one line, whole.
                check(["sfere-panel-subnet", "sfere-fact-Gateway", "sfere-fact-DHCP"]
                      .every(name => find(view, name).lineCount === 1), "an address is broken");
                if (whole) continue;
                scrolled += 1;
                // Reading takes seconds: every network where the page must
                // fit, one network at the sizes added for the words.
                if (!everyNetwork && scrolled > 1) continue;
                check(readAll(() => keyEvents.mouseWheel(details, details.width / 2, details.height / 2, 0, -120)),
                      "the wheel does not reach every text of the details");
                details.contentY = 0;
                check(readAll(() => keyEvents.keyClick(Qt.Key_PageDown)),
                      "Page Down does not reach every text of the details");
                // The same network read again by a poll stays where it is. The
                // poll brings a change in another network, or nothing is redrawn.
                const kept = details.contentY, other = (turn + 1) % networks.length, seen = panel.detail;
                answerNetworks(networks.map((row, at) => at === other
                    ? Object.assign({}, row, {gateway: "10.10.9.9"}) : row));
                keyEvents.wait(40);
                check(panel.detail !== seen && kept > 0 && details.contentY === kept, "a poll moved the details");
                answerNetworks(networks);
                check(more.y > 0 && more.y + more.height <= details.height + 0.5,
                      "the line that says there is more does not follow the details");
                for (let press = 0; press < 20; press++) keyEvents.keyClick(Qt.Key_PageUp);
                check(details.contentY === 0, "Page Up does not go back to the top of the details");
            }
            // On a full page nothing of the details is out of sight.
            check(window.width < 1920 || scrolled === 0, "the details scroll on a full page");
            // The line beside the details stands still when a network without
            // a DHCP range is selected, and a card fits on its other side.
            const width = panel.factsWidth;
            check(window.width < 700 || panel.width - width - sharedTokens.spaceXl * 2 >= sharedTokens.cardMinWidth,
                  "the details leave no room for a card");
            // Under that width a card is still there to be reached sideways.
            check(find(view, "sfere-panel-cards").contentWidth >= sharedTokens.cardMinWidth,
                  "a card beside the details is cut and cannot be reached");
            const cards = find(view, "sfere-panel-cards");
            if (cards.contentWidth > cards.width) {
                keyEvents.mouseDrag(cards, cards.width - 20, 40, -100, 0);
                for (let wait = 0; wait < 100 && (wait < 2 || cards.moving); wait++) keyEvents.wait(10);
                check(cards.contentX > 0 && sharedSurfaces.workspaceView === "sfere",
                      "a drag does not reach the rest of a card, or opens it");
            }
            answerNetworks(networks.map((row, at) => at === 0 ? Object.assign({}, row, {dhcp: false}) : row));
            view.select(0);
            keyEvents.wait(40);
            check(find(view, "sfere-fact-DHCP").text === "off" && panel.factsWidth === width,
                  "the details change width with the network");
            answerNetworks(networks);
            // Drag, on the last network that needs it.
            if (scrolled > 0) {
                keyEvents.mouseDrag(details, details.width / 2, details.height - 20, 0, -80);
                for (let wait = 0; wait < 100 && (wait < 2 || details.moving); wait++) keyEvents.wait(10);
                check(details.contentY > 0, "a drag does not move the details");
            }
            // The page keys are the page's: a dialog over it and another tab
            // leave the details where they are.
            if (scrolled > 0) {
                const press = () => { keyEvents.keyClick(Qt.Key_PageDown); keyEvents.wait(20); return details.contentY; };
                details.contentY = 0;
                check(sharedSurfaces.requestConfirmation({kind: "session", actionId: "suspend", targetId: "host",
                          targetName: "host", title: "Suspend", consequence: "The host sleeps.",
                          confirmLabel: "Suspend", requiresName: false}), "the dialog did not open");
                keyEvents.wait(40);
                check(sharedSurfaces.confirmation !== null && panel.scrolls && press() === 0,
                      "Page Down moves the details under a dialog");
                sharedSurfaces.cancelConfirmation();
                keyEvents.wait(40);
                check(press() > 0, "Page Down is lost after a dialog");
                details.contentY = 0;
                // The networks stay read for another page of the shell.
                sharedState.networksPageVisible = true;
                sharedSurfaces.switchWorkspace("machines");
                keyEvents.wait(40);
                check(!view.visible && panel.scrolls && press() === 0, "Page Down moves the details of a hidden page");
                sharedSurfaces.switchWorkspace("sfere");
                keyEvents.wait(40);
                sharedState.networksPageVisible = false;
                check(view.networks.length === networks.length && press() > 0, "Page Down is lost after another tab");
                details.contentY = 0;
            }
            // Contract 4.
            const freshness = find(view, "sfere-freshness");
            check(freshness !== null && shown(freshness) && (fixture.stale
                      ? freshness.text.indexOf("Machine inventory not answering") > 0
                      : freshness.text === "data current"),
                  "the freshness line is not on the seal");
            // Contract 3: every line of words, whole and apart from the others.
            const owners = ["sfere-host-words"].concat(networks.map(row => "sfere-words-" + row.name));
            const lines = [];
            for (const owner of owners)
                for (const item of texts(find(view, owner)))
                    lines.push(Object.assign({owner: owner, truncated: item.truncated}, box(item, stage)));
            check(lines.every(line => line.owner === "sfere-words-" + networks[0].name
                                      || line.bottom <= stage.height)
                  && Math.max(...lines.map(line => line.bottom)) - stage.height <= (low || 0),
                  "the stage cuts more off the nearest network's words than before");
            check(lines.length === 12 + (expected.sentence ? 1 : 0), "the words on the seal are not all there");
            check(lines.every(line => !line.truncated && line.left >= 0 && line.top >= 0
                                      && line.right <= stage.width),
                  "words on the seal leave the stage");
            // The hint and the Machines outside the seal, in the corners, are
            // labels like the others.
            const corners = [find(view, "sfere-hint")].concat(texts(find(view, "sfere-outside")));
            check(corners.length === 1 + fixture.external.length, "the words in the corners are not all there");
            for (const item of corners)
                lines.push(Object.assign({owner: "corner", truncated: false}, box(item, stage)));
            // Two lines are apart when their heights are; on a low page, when
            // the letters are: the space round them is `lineSpace`.
            const blank = low === null ? 0 : find(view, "sfere-freshness").lineSpace;
            check(lines.every((one, at) => lines.slice(at + 1).every(other =>
                      one.right <= other.left || other.right <= one.left
                      || one.bottom - blank <= other.top || other.bottom - blank <= one.top)),
                  "words on the seal are drawn over other words");
            // Each step only when the one before is not enough.
            const spread = view.sealRadius * view.tilt / view.depthSpan;
            check((spread > 1.001) === expected.spread,
                  "the drawing is spread where it need not be, or is not where it must");
            const state = find(view, "sfere-state-lab").text, last = fixture.stale ? " · last observed" : "";
            check(state === "1 machine · 0 running" + (expected.apart ? last + "\nisolated · sealed"
                                                                      : " · isolated · sealed" + last),
                  "what isolates lab has a line of its own where it need not, or has not where it must");
            check(visibleText(find(view, "sfere-host-words"), "every path passes here") === expected.sentence,
                  "the host's sentence is left out where it need not be, or kept where it must not");
            check(nodes(find(view, "sfere-list"), item => item.Accessible.name.indexOf("every path passes here") > 0)
                  .length === 1, "the list for a screen reader lost the host's sentence");
            // The floor lies under the spheres however far they spread.
            const floor = find(view, "sfere-floor");
            check(view.places.every(place => Math.abs(Math.hypot((place.floorX - floor.centreX) / floor.radius,
                      (place.floorY - floor.floorY) / (floor.radius * floor.tilt)) - 1) < 0.001),
                  "a sphere does not stand on the floor's ring");
            // More than its share of the page only out of what the drawing leaves.
            // It takes that only where the width already limits the drawing.
            check((low !== null || stage.height >= view.seal.bottom - view.seal.top)
                  && (panel.height + sharedTokens.spaceSm <= Math.ceil(view.height * 0.36)
                      || Math.abs(view.depthSpan - view.maxDepth) < 0.01), "the drawing gave height to the panel");
            check(sharedMachineActions.operations.length === 0, "the seal performed a Machine operation");
'''


def rows_for(case: dict) -> list[dict]:
    return [dict(runtime.MACHINE_TEMPLATE, name=row["name"], provenance=row["domain"],
                 state=row["state"], networks=row["networks"], network=(row["networks"] or [None])[0],
                 lifecycle="disposable" if row["disposable"] else "permanent",
                 gpu_relation="held" if row["name"] == case["gpu_owner"] else "none",
                 gpu="", vfio=False)
            for row in case["machines"]]


# The shared setup enables the network read by hand for the contracts that
# reuse it; this one feeds it the document the role renders from the shipped
# defaults, so a default that hides the networks leaves the seal empty.
HAND_ENABLED = """sharedState.applyFeatures('{"networks_view_enabled":true}');"""


SHIPPED_ENABLED = """sharedState.applyFeatures(@@FEATURES@@);
            check(sharedState.networksViewEnabled && !sharedState.nitroViewEnabled,
                  "the shipped feature document does not show the declared networks alone");
            // Without the read nothing below can hold: report this, not a later error.
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }"""


def shipped_setup() -> str:
    require(SETUP.count(HAND_ENABLED) == 1, "the setup no longer enables the network read once")
    return SETUP.replace(HAND_ENABLED, SHIPPED_ENABLED.replace(
        "@@FEATURES@@", json.dumps(common.shipped_features())))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--renders", type=Path)
    args = parser.parse_args()
    source_contract()
    networks = network_rows()
    lab = next(row for row in networks if row["name"] == "lab")
    require(lab["forward"] == "isolated" and lab["gateway"] == "10.10.4.1" and lab["dhcp"],
            "the fixture lost lab's gateway or DHCP: it has both and no route out")
    palette = json.loads(runtime.PALETTE.read_text())
    levels = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())["gpu_trust_levels"]
    ladder = [{"name": name, "level": level} for name, level in levels.items()]
    cases = json.loads(FIXTURE.read_text())["cases"]
    # A network the palette does not know: neutral, calm, still one port.
    unknown = dict(cases[1], id="unknown-network")
    unknown_rows = networks + [{"name": "staging", "state": "active", "subnet": "10.10.8.0/24",
                                "forward": "nat", "trust": None, "gateway": "10.10.8.1", "dhcp": False}]
    runner = shutil.which("qmlscene6") or shutil.which("qmlscene")
    require(runner is not None, "Qt QML runner is required")
    if args.renders:
        args.renders.mkdir(parents=True, exist_ok=True)
    root = (runtime.QML / "shell.qml").read_text()
    binding = re.search(r"networksMapVisible:\s*(.*?)\n\s*networksPageVisible:", root, re.S)
    require(binding is not None, "missing map visibility binding")
    shipped = shipped_setup()

    def prepare(case: dict, rows: list[dict]) -> str:
        return (shipped.replace("@@CASE@@", json.dumps(case)).replace("@@NETWORKS@@", json.dumps(rows))
                .replace("@@PALETTE@@", json.dumps(palette)).replace("@@LADDER@@", json.dumps(ladder))
                .replace("@@GEOMETRY@@", json.dumps(GEOMETRY_B)))

    def play(name: str, case: dict, size: tuple[int, int], scenario: str, destination: str) -> None:
        source, messages = runtime.scenario_source(*size, rows_for(case), scenario,
            gpu={"known": True, "owner": case["gpu_owner"], "bound": bool(case["gpu_owner"])},
            trust={"known": True, "claimed": True, "identity": "dev", "level": 2}, out=destination)
        source = source.replace("import QtQuick.Window", "import QtQuick.Window\nimport QtTest")
        source = source.replace("ShellState { id: sharedState }", "ShellState { id: sharedState\n"
            "networksMapVisible: " + binding[1] + "\n}"
            "\nTestCase { id: keyEvents; when: false }")
        runtime.run(runner, directory, name, source, messages)
        if destination:
            require(len(set(png_pixels(Path(destination), size))) > 32, "render is blank")

    directory = runtime.stage()
    try:
        for case, rows in [(case, networks) for case in cases] + [(unknown, unknown_rows)]:
            setup = prepare(case, rows)
            enter = ""
            if case.get("enter"):
                enter = f'''
            view.enter(view.networks.findIndex(network => network.name === "{case["enter"]}"));
            keyEvents.wait(30);
            check(view.zoomed && view.camS === 2.1, "the isolated fixture did not enter its network");
'''
            body = setup + enter + CHECKS
            if case is not unknown:
                body += FULL_SIZE_CHECK.replace("@@FULL_SIZE@@", json.dumps(FULL_SIZE))
            if case["id"] == "five-networks":
                body += MOTION + INTERACTION
            if case["id"] == "no-machines":
                body += '''
            check(find(view, "sfere-create").visible, "no Machines must offer one Create action");
            find(view, "sfere-create").activate();
            check(sharedSurfaces.workspaceView === "machines" && find(workspaceSurface, "machine-stage").creating,
                  "Create did not open the existing Create flow");
'''
            capture = setup + enter + CHECKS
            for label, scenario, destination in (("checks", body, ""), ("render", capture,
                    str(args.renders.resolve() / f"{case['id']}-1920x1080.png") if args.renders else "")):
                if label == "render" and (not args.renders or case["id"] == "unknown-network"):
                    continue
                play(case["id"] + " " + label, case, (1920, 1080), scenario, destination)
        small = json.loads(FIXTURE.read_text())["small_window"]
        for width, height, expected, stale in SIZES:
            case = dict(small, stale="machines") if stale else small
            if (width, height) == CROWDED:
                case = dict(case, external=EXTERNAL)
            name = f"{small['id']}{'-stale' if stale else ''}-{width}x{height}"
            scenario = prepare(case, networks) + (
                SMALL.replace("@@EXPECTED@@", json.dumps(expected))
                .replace("@@EVERY@@", json.dumps((width, height) in READ_WHOLE and not stale))
                .replace("@@LOW@@", json.dumps(LOW.get((width, height)))))
            if (width, height) == (1920, 1080):
                scenario += FULL_SIZE_CHECK.replace("@@FULL_SIZE@@", json.dumps(FULL_SIZE))
            play(name + " checks", case, (width, height), scenario, "")
            if args.renders:
                play(name + " render", case, (width, height), prepare(case, networks),
                     str(args.renders.resolve() / f"{name}.png"))
    finally:
        shutil.rmtree(directory)
    print("Sfere view contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
