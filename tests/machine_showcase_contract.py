#!/usr/bin/env python3
"""Execute the native Machines showcase and render its GTK comparison.

Only host transports are substituted by the shared offscreen Qt harness.
The network definitions are rendered from the role and read by the CLI formatter;
no host inventory, service, compositor or Machine action is accessed.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stdout
import fcntl
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import sys
import tempfile
from unittest.mock import patch

from c10_machine_cli_product_inventory_contract import run_cli, runtime_domain
import host_desktop_common_contract as common
import host_quickshell_runtime_contract as runtime
import sfere_view_contract as seal
from host_quickshell_qml_wiring_contract import blocks, components, resolve, strip_noise
from machine_sphere_contract import string_literals
from recovery_gpu_ladder_contract import descendants, gtk_display, load_manager, run_gtk_worker
from trust_pool_v3_generated_contract import png_pixels

from hyperlabctl import cli
from hyperlabctl.commands import machine
from hyperlabctl.config import Config, Context
from hyperlabctl.domainxml import HL
from hyperlabctl.machine_provision import receipt_directory, step_ids
from hyperlabctl.machine_registry import record_sha256
from hyperlabctl.providers.domains import DomainProvider
from hyperlabctl.render import machine_cards
from hyperlabctl.runner import RecordedRunner, Result

ROWS = [dict(runtime.MACHINE_TEMPLATE, name=name, provenance=domain, network=domain, trust_profile=domain,
             networks=[domain], runtime_present=True, runtime_drift=False, state=state, lifecycle=lifecycle, gpu_relation=gpu,
             vfio=gpu in {"held", "configured"})
        for name, domain, state, lifecycle, gpu in (
            ("clean-desk", "clean", "shut off", "permanent", "none"),
            ("dev-desk", "dev", "running", "permanent", "held"),
            ("dev-build", "dev", "shut off", "permanent", "configured"),
            ("service-desk", "services", "paused", "permanent", "none"),
            ("lab-test", "lab", "shut off", "disposable", "none"),
            ("lab-desk", "lab", "shut off", "permanent", "none"),
        )]
EXTERNAL = dict(runtime.MACHINE_TEMPLATE, name="outside-desk", provenance="dev", state="running",
                managed=False, lifecycle="external", gpu_relation="none", vfio=False)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit("Machine showcase contract: " + message)


def source_contract() -> None:
    import gi
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk
    colour = Gdk.RGBA()
    catalogue = components()
    require("state" in resolve("MachineSphere", catalogue, "declared"),
            "QML wiring lost the inherited Item.state property")
    require(catalogue["Icons"]["base"] == "QtObject", "the negative wiring fixture must be a QtObject")
    require("state" not in resolve("Icons", catalogue, "declared")
            and "state" not in resolve("Theme", catalogue, "declared"),
            "QML wiring gave a non-Item the Item.state property")
    paths = [runtime.QML / name for name in (
        "MachineStage.qml", "MachineTile.qml", "MachineListRow.qml", "MachineContextPane.qml", "NetworkBand.qml")]
    for path in paths:
        require(path.is_file(), f"{path.name} is missing")
        source = path.read_text(encoding="utf-8")
        if path.name != "NetworkBand.qml":
            for kind in ("MachineSphere", "NetworkSphere", "SphereStill"):
                require(not list(blocks(strip_noise(source), kind, False)),
                        f"{path.name} draws a {kind} on a Machine")
        literals = string_literals(source)
        require(not any(re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl|hsv)a?\(", word)
                        for word in literals), f"colour literal in {path.name}")
        require(not any(colour.parse(word) for word in literals), f"named colour literal in {path.name}")
        # QML colour-valued properties must bind to Theme, never a named colour.
        require(not re.search(r'\b(?:color|[A-Za-z]+Color)\s*:\s*["\']', source),
                f"named colour literal in {path.name}")
        require(not re.search(r"\bQt\.(?:rgba?|hsla?|hsva?|color)\s*\(", source),
                f"colour constructor in {path.name}")


SETUP = r'''
            sharedTokens.reducedMotion = true;
            const networks = @@NETWORKS@@;
            // The document the role renders from the shipped defaults.
            sharedState.applyFeatures(@@FEATURES@@);
            check(sharedState.networksViewEnabled && !sharedState.nitroViewEnabled,
                  "the shipped feature document does not show the declared networks alone");
            // Without the read nothing below can hold: report this, not a later error.
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            sharedState.applyOutsideDomainsPayload(JSON.stringify({
                machines_available: true, machines: sharedState.machines.concat([@@EXTERNAL@@]) }));
            sharedSurfaces.openWorkspace("machines");
            check(sharedState.networkFixtureLaunches.length === 1, "Machines must issue one network read");
            check(sharedState.networksInFlight, "Machines did not request the network inventory");
            sharedState.networkFixtureComplete(JSON.stringify(networks), 0);
            const stage = find(workspaceSurface, "machine-stage");
            function nodes(root, predicate) {
                let out = predicate(root) ? [root] : [];
                for (const child of root.children || []) out = out.concat(nodes(child, predicate));
                return out;
            }
            function sphere(root) {
                return nodes(root, item => item.domainWord !== undefined && item.drawnState !== undefined)[0];
            }
            function tile(name) { return find(stage, "machine-tile-" + name); }
            function detailsFor(card) {
                card.activated();
                keyEvents.wait(30);
                return find(stage, "machine-provisioning-details");
            }
            function viewportFor(item) {
                let view = item.parent;
                while (view && view.contentY === undefined) view = view.parent;
                return view;
            }
            function update(rows) {
                sharedSurfaces.clearMachineSelection();
                sharedState.applyMachinePayload(JSON.stringify({machines_available: true, machines: rows}));
                stage.query = "";
                stage.layoutMode = "grid";
                keyEvents.wait(30);
            }
            keyEvents.wait(40);
            keyEvents.mouseMove(window.contentItem, 0, 0);
            keyEvents.wait(30);
'''.replace("@@EXTERNAL@@", json.dumps(EXTERNAL))

CHECKS = r'''
            check(stage.groups.map(group => group.identity).join(",") === "clean,dev,services,lab",
                  "groups must follow palette order and omit empty domains");
            check(nodes(stage, item => item.objectName.indexOf("machine-group-") === 0
                        && item.visible).map(item => item.objectName).join(",")
                  === "machine-group-clean,machine-group-dev,machine-group-services,machine-group-lab",
                  "drawn groups differ from the nonempty inventory groups");
            const band = find(stage, "network-band");
            function entry(name) { return find(band, "band-entry-" + name); }
            const entries = nodes(band, item => item.objectName.startsWith("band-entry-"));
            check(entries.length === networks.length && networks.every(net => entry(net.name))
                  && entries.map(card => card.modelData.name).join(",") === "clean,dev,services,dirty,lab",
                  "band order or network membership changed");
            if (window.firstFailure >= 0) {
                Qt.exit(40 + window.firstFailure);
                return;
            }
            for (const net of networks) {
                const card = entry(net.name);
                const attached = sharedState.machines.filter(row => row.networks.includes(net.name));
                const running = attached.filter(row => row.state === "running").length;
                const ball = find(card, "network-core");
                const outline = find(card, "network-outline");
                check(ball.visible === (attached.length > 0) && ball.stillForm
                      && ball.lit === (running > 0 ? 1 : 0) && ball.time === 0
                      && Qt.colorEqual(ball.colour, sharedTheme.palette["dom_" + net.name])
                      && Qt.colorEqual(outline.border.color, sharedTheme.palette["dom_" + net.name])
                      && outline.visible === !attached.length && outline.color.a === 0 && outline.border.width > 0,
                      "drawn network sphere disagrees with managed inventory");
                const count = attached.length === 0 ? "no machines" : attached.length
                    + (attached.length === 1 ? " machine · " : " machines · ") + running + " running";
                check(visibleText(card, count), "network count differs from Machine inventory");
                for (const [label, value] of [["Subnet", net.subnet], ["Gateway", net.gateway],
                        ["DHCP", net.dhcp.start + " – " + net.dhcp.end],
                        ["GPU level", net.trust === null ? "none" : String(net.trust)],
                        ["Mode", net.forward === "isolated" ? "Isolated" : "NAT"],
                        ["Outbound", @@EGRESS@@[net.name]]]) {
                    check(visibleText(card, value) && card.Accessible.name.includes(label + " " + value),
                          "band " + label + " differs from source for " + net.name);
                }
            }
            check(band.Accessible.role === Accessible.List
                  && visibleText(band, "fixture-host-01 · " + @@REACH@@),
                  "missing host name, host reachability or keyboard list");
            entry("clean").forceActiveFocus();
            keyEvents.keyClick(Qt.Key_Right);
            check(entry("dev").activeFocus, "arrow did not focus next network");
            keyEvents.keyClick(Qt.Key_Return);
            check(stage.filtered.length === 2 && stage.filteredOutside.length === 0
                  && stage.groups.length === 1 && stage.groups[0].identity === "dev",
                  "band selection did not filter Machine groups");
            keyEvents.keyClick(Qt.Key_Return);
            check(stage.filtered.length === 6, "second activation did not clear network filter");
            entry("clean").activate();
            keyEvents.wait(30);
            const filteredExternal = find(stage, "external-machine-outside-desk");
            check(filteredExternal && filteredExternal.visible && filteredExternal.activated === undefined
                  && visibleText(entry("clean"), "1 machine · 0 running"),
                  "filter lost an attached read-only domain or counted it as managed");
            keyEvents.mouseClick(entry("lab"));
            check(stage.filtered.length === 2 && stage.groups[0].identity === "lab",
                  "pointer did not filter to isolated network");
            keyEvents.keyClick(Qt.Key_Escape);
            check(stage.filtered.length === 6 && sharedSurfaces.workspaceOpen,
                  "Escape did not clear the network filter");
            for (const row of sharedState.machines) {
                const card = tile(row.name);
                check(card && card.visible, "Machine tile missing");
                if (!card) continue;
                check(!sphere(card), "tile draws a Machine sphere");
                check(card.Accessible.name.includes(row.name) && card.activeFocusOnTab
                      && card.Accessible.name.includes("Memory 8 GiB") && card.Accessible.name.includes("vCPU 4")
                      && card.Accessible.name.includes("Network " + sharedTheme.networkLabel(row.networks[0])),
                      "tile lost labelled allocation or keyboard focus");
                const footer = row.gpu_relation === "held" ? "Holds the GPU"
                    : row.lifecycle === "disposable" ? "Disposable · discarded at shutdown"
                    : row.gpu_relation === "configured" ? "Passthrough configured" : "No passthrough";
                check([stage.icons.machineStateWord(row.state), row.name, row.os,
                       "8 GiB", "4", sharedTheme.networkLabel(row.networks[0]), footer].every(word => visibleText(card, word)),
                      "tile lost state, name, OS, allocation or footer");
                check(card.width >= 300 && card.width <= 420 && card.height >= 150,
                      "tile dimensions escape the reviewed range");
                check(!Qt.colorEqual(card.color, sharedTheme.raised), "tile has no domain wash");
                check(Qt.colorEqual(card.color,
                      sharedTheme.mix(sharedTheme.provenanceColor(row.provenance), sharedTheme.raised, 0.07)),
                      "tile domain wash must remain the subtle seven-percent mix");
            }
            for (const group of stage.groups) {
                const section = find(stage, "machine-group-" + group.identity);
                const net = networks.find(row => row.name === group.identity);
                check(visibleText(section, "Subnet " + net.subnet + " · Mode "
                                  + (net.forward === "nat" ? "NAT" : "Isolated"))
                      && visibleText(section, group.machines.length + (group.machines.length === 1 ? " Machine" : " Machines")),
                      "group lost its subnet, mode or count");
            }
            const cards = sharedState.machines.map(row => tile(row.name));
            for (let left = 0; left < cards.length; left++) {
                const a = cards[left].mapToItem(stage, 0, 0);
                check(a.x >= 0 && a.x + cards[left].width <= stage.width,
                      "tile escapes the workspace horizontally");
                for (let right = left + 1; right < cards.length; right++) {
                    const b = cards[right].mapToItem(stage, 0, 0);
                    check(a.x + cards[left].width <= b.x || b.x + cards[right].width <= a.x
                          || a.y + cards[left].height <= b.y || b.y + cards[right].height <= a.y,
                          "Machine tiles overlap");
                }
            }
            check(visibleText(tile("dev-build"), "Passthrough configured")
                  && visibleText(tile("dev-desk"), "Holds the GPU"),
                  "tile lost passthrough configuration or ownership words");
            const hoverCard = tile("clean-desk");
            const restingFill = Qt.rgba(hoverCard.color.r, hoverCard.color.g, hoverCard.color.b, hoverCard.color.a);
            const feedbackFill = sharedTheme.mix(sharedTheme.textPrimary, restingFill, 0.05);
            keyEvents.mouseMove(hoverCard, hoverCard.width / 2, hoverCard.height / 2);
            keyEvents.wait(30);
            check(hoverCard.hovered === true, "real pointer motion must hover the Machine tile");
            check(Qt.colorEqual(hoverCard.color, feedbackFill)
                  && !Qt.colorEqual(hoverCard.color, restingFill),
                  "hover must lighten the Machine tile wash");
            keyEvents.mousePress(hoverCard, hoverCard.width / 2, hoverCard.height / 2);
            keyEvents.wait(30);
            check(hoverCard.pressed === true && Qt.colorEqual(hoverCard.color, feedbackFill),
                  "press must retain Machine tile wash feedback");
            check(sharedSurfaces.selectedMachineId === "", "press alone must not select a Machine");
            keyEvents.mouseRelease(hoverCard, hoverCard.width / 2, hoverCard.height / 2);
            keyEvents.wait(30);
            check(sharedSurfaces.selectedMachineId === "clean-desk"
                  && Qt.colorEqual(hoverCard.color, sharedTheme.mix(sharedTheme.textPrimary, restingFill, 0.08)),
                  "selected tile feedback must take precedence over hover");
            keyEvents.mouseMove(window.contentItem, 1, 1);
            sharedSurfaces.clearMachineSelection();
            keyEvents.wait(30);
            check(!hoverCard.hovered, "pointer exit must clear tile hover");
            check(!hoverCard.pressed, "pointer release must clear tile press");
            check(Qt.colorEqual(hoverCard.color, restingFill),
                  "leaving a tile must restore its wash");
            hoverCard.enabled = false;
            keyEvents.mouseMove(hoverCard, hoverCard.width / 2, hoverCard.height / 2);
            keyEvents.wait(30);
            check(Qt.colorEqual(hoverCard.color, restingFill), "disabled tile gained hover feedback");
            keyEvents.mouseMove(window.contentItem, 0, 0);
            hoverCard.enabled = true;
            const external = find(stage, "external-machine-outside-desk");
            check(external && external.visible && !sphere(external), "external tile draws a sphere or is missing");
            if (external) {
                check(external.color.a === 0 && Qt.colorEqual(external.border.color, sharedTheme.textPrimary),
                      "external tile borrowed a domain colour or fill");
                check(visibleText(external, "Memory 8192 MiB · vCPU 4")
                      && visibleText(external, "Network Trusted") && visibleText(external, "Read only · external"),
                      "external allocation, attachment or read-only footer disagrees with projection");
                check(external.Accessible.name.indexOf("outside-desk") >= 0
                      && !external.activeFocusOnTab && external.activated === undefined,
                      "external tile lost accessibility or gained selection");
                check(external.width === tile("clean-desk").width,
                      "external and managed grid tile widths must match");
                const last = tile("lab-desk").mapToItem(stage, 0, 0);
                check(external.mapToItem(stage, 0, 0).y > last.y,
                      "external group must follow every managed group");
            }
            // A GridView cell includes its trailing gap; exercise a full
            // row and the next one so a lost final column cannot hide.
            const inventoryFrame = find(stage, "machine-inventory-summary");
            const columns = Math.floor((inventoryFrame.bodyWidth + stage.tokens.cardGap)
                                      / (tile("clean-desk").width + stage.tokens.cardGap));
            const outsideRows = Array.from({length: columns + 1}, (_, index) =>
                Object.assign({}, @@EXTERNAL@@, {name: "outside-" + index}));
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                machines: sharedState.machines.concat(outsideRows)}));
            keyEvents.wait(30);
            const grid = find(stage, "external-machine-list");
            const firstOutside = find(stage, "external-machine-outside-0");
            const lastInRow = find(stage, "external-machine-outside-" + (columns - 1));
            const nextRow = find(stage, "external-machine-outside-" + columns);
            check(firstOutside && lastInRow && nextRow, "external grid row fixture was not drawn");
            if (firstOutside && lastInRow && nextRow) {
                const firstPoint = firstOutside.mapToItem(grid, 0, 0);
                const lastPoint = lastInRow.mapToItem(grid, 0, 0);
                const nextPoint = nextRow.mapToItem(grid, 0, 0);
                check(lastPoint.y === firstPoint.y
                      && lastPoint.x + lastInRow.width <= inventoryFrame.bodyWidth
                      && nextPoint.x === firstPoint.x && nextPoint.y === firstPoint.y + grid.cellHeight,
                      "external grid must fit the same full columns as managed tiles");
            }
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                machines: sharedState.machines.concat([@@EXTERNAL@@])}));
            keyEvents.wait(30);
            const unselectedWidth = band.width;
            tile("dev-desk").activated();
            keyEvents.wait(30);
            const selectedBandBottom = band.mapToItem(stage, 0, band.height);
            const header = find(stage, "machine-context-header");
            check(header && visibleText(header, "dev-desk") && !sphere(header),
                  "context header must follow the selected Machine without a sphere");
            check(band.width === unselectedWidth
                  && header.mapToItem(stage, 0, 0).y >= selectedBandBottom.y,
                  "selected Machine pane must sit below the full-width network band");
            tile("lab-test").activated();
            keyEvents.wait(30);
            check(visibleText(header, "lab-test") && !sphere(header),
                  "context header did not follow selection");
            check(sharedMachineActions.operations.length === 0, "selection started a Machine");
            sharedSurfaces.clearMachineSelection();
            keyEvents.wait(30);
            tile("dev-desk").forceActiveFocus();
            keyEvents.keyClick(Qt.Key_Right);
            check(tile("dev-build").activeFocus, "Right did not move to the next tile");
            keyEvents.keyClick(Qt.Key_Left);
            check(tile("dev-desk").activeFocus, "Left did not return to the previous tile");
            keyEvents.keyClick(Qt.Key_Down);
            check(tile("service-desk").activeFocus, "Down did not cross a domain group");
            keyEvents.keyClick(Qt.Key_Up);
            check(tile("dev-desk").activeFocus, "Up did not return to the nearest tile");
            // Give adjacent groups a second column for this key sequence.
            // A single SERVICES tile would reset the current column to zero.
            update(@@ROWS@@.concat([Object.assign({}, @@ROWS@@[3], {name: "service-build"})]));
            tile("dev-build").forceActiveFocus();
            keyEvents.keyClick(Qt.Key_Down);
            check(tile("service-build").activeFocus,
                  "Down must keep the nearest second column across domain groups");
            keyEvents.keyClick(Qt.Key_Down);
            check(tile("lab-desk").activeFocus,
                  "Down must keep the nearest second column across domain groups");
            keyEvents.keyClick(Qt.Key_Up);
            check(tile("service-build").activeFocus,
                  "Up must keep the nearest second column across domain groups");
            keyEvents.keyClick(Qt.Key_Up);
            check(tile("dev-build").activeFocus,
                  "Up must keep the nearest second column across domain groups");
            update(@@ROWS@@);
            tile("dev-desk").forceActiveFocus();
            const viewport = viewportFor(tile("dev-desk"));
            check(viewport !== null, "showcase has no scroll viewport");
            if (viewport) {
                viewport.contentY = 0;
                const target = tile("lab-desk");
                const before = target.mapToItem(viewport, 0, 0);
                check(before.y + target.height > viewport.height,
                      "focus-scroll fixture must start with the LAB tile below the viewport");
                keyEvents.keyClick(Qt.Key_Down);
                keyEvents.keyClick(Qt.Key_Down);
                keyEvents.keyClick(Qt.Key_Right);
                keyEvents.wait(30);
                const after = target.mapToItem(viewport, 0, 0);
                check(target.activeFocus && viewport.contentY > 0
                      && after.y >= 0 && after.y + target.height <= viewport.height
                      && after.x >= 0 && after.x + target.width <= viewport.width,
                      "arrow focus must scroll the complete LAB tile into the viewport");
                tile("dev-desk").forceActiveFocus();
            }
            let activations = 0;
            tile("dev-desk").activated.connect(function() { activations += 1; });
            keyEvents.keyClick(Qt.Key_Return);
            check(activations === 1, "Enter must activate a tile exactly once");
            check(sharedSurfaces.selectedMachineId === "dev-desk", "Enter did not open the pane");
            sharedSurfaces.clearMachineSelection();
            const search = nodes(stage, item => item.Accessible.name === "Filter machines")[0];
            search.text = "lab-test";
            keyEvents.wait(30);
            check(stage.groups.length === 1 && stage.groups[0].identity === "lab"
                  && nodes(stage, item => item.objectName.indexOf("machine-tile-") === 0
                           && item.visible).length === 1 && stage.filteredOutside.length === 0,
                  "filter no longer controls the drawn tiles");
            search.text = "";
            stage.stateFilter = "running";
            check(stage.filtered.length === 1 && stage.filteredOutside.length === 1,
                  "running filter changed semantics");
            stage.stateFilter = "all";
            stage.layoutMode = "list";
            keyEvents.wait(30);
            const dense = nodes(stage, item => item.objectName.startsWith("machine-list-row-") && item.visible);
            check(dense.length === 6 && dense.every(item => !sphere(item)), "dense rows missing or draw spheres");
            for (const row of dense) {
                const facts = "Memory 8 GiB · vCPU 4 · Network " + sharedTheme.networkLabels(row.machine.networks);
                check(visibleText(row, facts) && row.Accessible.name.includes(facts),
                      "dense row lost its labelled allocation or observed networks");
            }
            update([]);
            check(find(band, "band-host").visible && visibleText(entry("lab"), "no machines"),
                  "empty registry has no host line or empty network");
            const creates = nodes(stage, item => item.visible && item.accessibleName !== undefined
                                  && /^(New Machine|Create a Machine)$/.test(item.accessibleName));
            check(creates.length === 1 && creates[0].accessibleName === "Create a Machine",
                  "empty registry must offer one Create a Machine action");
            check(visibleText(stage, "No Machines yet") && find(stage, "external-machine-outside-desk").visible,
                  "empty registry hid first-Machine guidance or external inventory");
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true, machines: []}));
            keyEvents.wait(30);
            check(nodes(stage, item => item.visible && typeof item.activated === "function"
                        && !item.objectName.startsWith("band-entry-")).length === 1
                  && !search.visible, "an empty view must expose only the creation action");
            creates[0].activated();
            check(stage.creating, "empty creation action did not open the existing Create view");
            stage.creating = false;
            sharedState.applyMachinePayload("{}");
            check(!find(stage, "machine-empty-state").visible
                  && visibleText(stage, "Machine inventory cannot be read"),
                  "unavailable inventory was presented as empty");
            update(@@ROWS@@);
            stage.query = "absent-name";
            keyEvents.wait(30);
            check(visibleText(stage, "No machine matches this filter")
                  && !find(stage, "machine-empty-state").visible,
                  "filtered inventory was presented as empty");
            stage.query = "";
            const unknown = Object.assign({}, @@ROWS@@[0], {memory_mb: null, vcpus: null,
                provenance: "unclassified", networks: null, state: "crashed", gpu_relation: "unknown"});
            update([unknown]);
            const unknownTile = tile(unknown.name);
            check(unknownTile.Accessible.name.includes("Memory unknown, vCPU unknown, Network unknown")
                  && visibleText(unknownTile, "Crashed") && visibleText(unknownTile, "Passthrough unknown")
                  && !sphere(unknownTile) && Qt.colorEqual(unknownTile.color, sharedTheme.raised),
                  "missing facts became a classified or plausible default");
            const labOutline = find(entry("lab"), "network-outline");
            check(visibleText(entry("lab"), "machines unknown")
                  && labOutline.visible && labOutline.border.width > 0
                  && Qt.colorEqual(labOutline.border.color, sharedTheme.provenanceColor("lab"))
                  && !find(entry("lab"), "network-core").visible,
                  "an unreadable attachment must preserve the outline and unknown total");
            update([Object.assign({}, @@ROWS@@[1], {networks: ["lab", "services"]})]);
            entry("lab").activate();
            check(stage.groups.length === 1 && stage.groups[0].identity === "lab"
                  && tile("dev-desk") && visibleText(entry("services"), "1 machine · 1 running"),
                  "band filter or membership follows provenance instead of attachment");
            entry("lab").activate();
            sharedState.machinesObservedAt -= 180000;
            check(visibleText(entry("lab"), "machines unknown") && !find(entry("lab"), "network-core").visible
                  && !find(entry("lab"), "network-outline").visible, "stale inventory claims a network state");
            update(@@ROWS@@);
            const extra = {name: "fixture-link", subnet: null, gateway: null, dhcp: false, trust: 0,
                           forward: null, state: "inactive"};
            sharedState.requestNetworks();
            sharedState.networkFixtureComplete(JSON.stringify([extra, Object.assign({}, networks[0], {
                gateway: false, dhcp: null, trust: 1
            })]), 0);
            keyEvents.wait(30);
            const changed = entry(networks[0].name);
            check(changed && changed.Accessible.name.includes("GPU level 1")
                  && changed.Accessible.name.includes("DHCP unknown") && visibleText(changed, "none")
                  && entry("fixture-link").Accessible.name.includes("DHCP off")
                  && visibleText(entry("fixture-link"), "unknown")
                  && nodes(band, item => item.objectName.startsWith("band-entry-")).length === 2,
                  "network re-read lost observed values, unknowns or source membership");
            entry("fixture-link").activate();
            sharedState.applyFeatures('{"networks_view_enabled":false}');
            check(!sharedState.networksReadable && !sharedState.requestNetworks()
                  && stage.networkFilter === "" && visibleText(band, "Network inventory off"),
                  "disabling the source left network rows or a hidden filter");
            sharedState.applyFeatures('{"networks_view_enabled":true}');
            sharedState.networkFixtureComplete(JSON.stringify(networks), 0);
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                machines: @@ROWS@@.concat([@@EXTERNAL@@])}));
            check(stage.total === 7 && stage.filteredOutside.length === 1,
                  "render fixture did not restore all seven domains");
'''.replace("@@ROWS@@", json.dumps(ROWS)).replace("@@EXTERNAL@@", json.dumps(EXTERNAL))


def registry_record(name: str, network: str, lifecycle: str) -> dict:
    return {"id": name, "display_name": name, "lifecycle": lifecycle,
            "resources": {"memory_mb": 8192, "vcpus": 4}, "network_profile": network,
            "device_capability": "standard", "gpu_handoff_profile": None, "template": {},
            "image": {"id": "arch", "sha256": "a" * 64}}


def product_row(record: dict, domains: list[dict] | None) -> dict:
    with (tempfile.TemporaryDirectory() as state,
          patch.object(machine, "list_machines", return_value=[record]),
          patch.object(machine.doc, "build", return_value={"domains": domains})):
        return machine.build_product_inventory(object(), state_home=Path(state))["machines"][0]


def fixture_receipt(record: dict, state: Path, status: str) -> Path:
    name = record["id"]
    ids = step_ids(record)
    require(ids is not None and len(ids) >= 2, "fixture needs a reviewed multi-step plan")
    results = ["ok"] * len(ids)
    if status != "finished":
        results[1:] = [status] + ["pending"] * (len(ids) - 2)
    steps = [{"id": step, "label": step, "result": result, "exit": {"ok": 0, "failed": 1}.get(result)}
             for step, result in zip(ids, results, strict=True)]
    when = "2026-01-01T00:00:00Z"
    receipt = {
        "schema": 1, "machine": name, "record_sha256": record_sha256(name, state_home=state),
        "state": status, "started_at": when, "ended_at": None if status == "running" else when,
        "from_step": 1, "reason": "", "steps": steps,
    }
    directory = receipt_directory(state)
    directory.mkdir(mode=0o700)
    path = directory / f"{name}.json"
    path.write_text(json.dumps(receipt))
    path.chmod(0o600)
    return directory / f"{name}.lock"


def not_created_rows(*, projection_cases: bool = False, receipt: str = "", locked: bool = False,
                     lock_case: str = "") -> list[dict]:
    """Read the projected Machine and its five neighbours through machine inventory --json."""
    fixture = json.loads((runtime.ROOT / "tests/fixtures/machines-not-created.json").read_text())
    with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
        root = Path(temporary)
        state = root / "state"
        for directory in ("templates", "images"):
            shutil.copytree(runtime.ROOT / directory, root / directory)
        (root / "vm-specs").mkdir()
        domains = []
        for entry in fixture:
            name = entry["name"]
            created = run_cli(root, state, "create", entry["template"], name, "--owner", "tester",
                              "--network-profile", entry["network_profile"], "--project")
            record = created["machine"]
            if receipt and name == "nd":
                lock_path = fixture_receipt(record, state, receipt)
                if locked:
                    lock_path.touch(mode=0o600)
                    lock = stack.enter_context(lock_path.open("w"))
                    fcntl.flock(lock, fcntl.LOCK_EX)
            if entry["runtime_state"] is not None:
                domains.append(runtime_domain(
                    name, state=entry["runtime_state"], device_profile=record["device_capability"],
                    provenance=record["network_profile"], product_managed=True,
                    image=record["image"]["id"], image_sha256=record["image"]["sha256"],
                ))
        if lock_case:
            directory = receipt_directory(state)
            directory.mkdir(mode=0o700)
            path = directory / "nd.lock"
            if lock_case == "fifo":
                os.mkfifo(path, 0o600)
            elif lock_case == "redirected":
                target = root / "redirected"
                directory.rename(target)
                directory.symlink_to(target, target_is_directory=True)
            elif lock_case == "public-directory":
                directory.chmod(0o755)
            elif lock_case != "missing":
                path.touch(mode=0o600)
                if lock_case == "public-lock":
                    path.chmod(0o644)
                elif lock_case == "foreign-owner":
                    lock_info = path.stat()
                    real_fstat = os.fstat

                    def foreign_lock_owner(fd: int) -> os.stat_result:
                        info = real_fstat(fd)
                        if not os.path.samestat(info, lock_info):
                            return info
                        fields = list(info)
                        fields[stat.ST_UID] = info.st_uid + 1
                        return os.stat_result(fields)

                    stack.enter_context(patch.object(os, "fstat", foreign_lock_owner))
        if projection_cases:
            for name in ("unprojected", "conflicting", "unreadable", "bad-key", "bad-date", "bad-tag"):
                run_cli(root, state, "create", "workstation-dev", name, "--owner", "tester",
                        "--network-profile", "dev")
            directory = root / "vm-specs/.generated"
            (directory / "bad-key.yml").write_text("? [a, b]\n: value\n")
            (directory / "bad-tag.yml").write_text("date: !!timestamp invalid\n")
            (directory / "bad-date.yml").write_text("date: 2026-02-31\n")
            (directory / "conflicting.yml").write_text("different: true\n")
            (directory / "unreadable.yml").symlink_to(directory / "nd.yml")
        output = io.StringIO()
        ctx = Context(Config(repo_root=root, read_files=False), RecordedRunner())
        with (patch.dict(os.environ, XDG_STATE_HOME=str(state)),
              patch.object(machine.doc, "build", return_value={"domains": domains}),
              redirect_stdout(output)):
            if lock_case == "fifo":
                def timeout(_signal, _frame) -> None:
                    raise SystemExit("inventory exceeded the FIFO deadline")

                stack.callback(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, timeout))
                signal.alarm(5)
                stack.callback(signal.alarm, 0)
            require(cli.main(["machine", "inventory", "--json"], ctx=ctx) == 0, "fixture inventory failed")
        return json.loads(output.getvalue())["machines"]


def check_inventory_lock(lock_case: str) -> None:
    rows = {row["name"]: row for row in not_created_rows(lock_case=lock_case)}
    fixture = json.loads((runtime.ROOT / "tests/fixtures/machines-not-created.json").read_text())
    for entry in fixture:
        if entry["runtime_state"] is not None:
            row = rows[entry["name"]]
            require(row["state"] == entry["runtime_state"] and row["networks"] == [entry["network_profile"]],
                    f"{lock_case} lock changed the healthy inventory for {entry['name']}")
    nd = rows["nd"]
    require(nd["projection"] == "matching", f"{lock_case} lock lost the matching projection")
    if lock_case in ("missing", "idle"):
        require(nd.get("create_command") == "privatestack-machine-provision nd",
                f"{lock_case} lock lost the creation command")
    else:
        require("create_command" not in nd, f"{lock_case} lock exposed the creation command")


def check_declared_network(rows: list[dict]) -> None:
    nd = next(row for row in rows if row["name"] == "nd")
    require(nd["state"] == "not-created" and nd["network"] == "dev" and nd["networks"] == ["dev"]
            and nd.get("network_source") == "declared" and nd["runtime_present"] is False
            and nd["provenance"] == "unclassified", "nd lost its declared Dev network or acquired runtime trust")
    record = registry_record("nd", "dev", "permanent")
    for domains in (None, [{"name": "nd", "state": "unknown"}]):
        row = product_row(record, domains)
        require(row["networks"] is None and row["network"] is None and row.get("network_source") != "declared",
                "a registry declaration replaced an unknown runtime network")


def disposable_rows() -> list[dict]:
    record = registry_record("lab-test", "lab", "disposable")
    observed = runtime_domain(record["id"], state="shut off", device_profile="standard", provenance="lab",
                              product_managed=True, image="arch", image_sha256=record["image"]["sha256"])
    cases = [[observed], None, [], [dict(observed, lifecycle="disposable")]]
    rows = [product_row(record, domains) for domains in cases]
    # Older payloads without runtime match flags carry no evidence of discard.
    rows.append(dict(rows[-1], runtime_drift=None))
    return rows


def observed_domains(definitions: dict[str, str], record: dict, interfaces: dict[str, str]) -> list[dict]:
    """The provider's rows for domains with these interfaces; only the record's own has its metadata."""
    runner = RecordedRunner()
    config = Config(repo_root=runtime.ROOT, read_files=False)
    ctx = Context(config, runner)
    virsh = [config.virsh_bin, "-c", config.libvirt_uri, "-q"]
    runner.register(virsh + ["list", "--all", "--name"], "\n".join(interfaces))
    metadata = (f"<metadata><hl:instance xmlns:hl='{HL}' product-machine='true' "
                f"image='arch' image-sha256='{record['image']['sha256']}' lifecycle='permanent' "
                "device-profile='standard' network-profile='dev'/></metadata>")
    for name, body in interfaces.items():
        header = metadata if name == record["id"] else ""
        runner.register(virsh + ["dumpxml", name],
                        f"<domain><name>{name}</name>{header}<devices>{body}</devices></domain>")
        runner.register(virsh + ["domstate", name], "running")
    runner.register(virsh + ["net-list", "--all", "--name"], "dev\nlab")
    for name in ("dev", "lab"):
        runner.register(virsh + ["net-dumpxml", name], definitions.get(name, Result([], 1, "", "unavailable")))
    with patch("hyperlabctl.providers.memory.budget", return_value={"assignable_mb": 8192}), patch(
            "hyperlabctl.providers.domains.observe_managed_gpu_policies", return_value=({}, "ok")):
        return DomainProvider().collect(ctx)


def bridge_rows(definitions: dict[str, str]) -> list[dict]:
    """Run both domain interfaces through the normal provider and shell formatter."""
    record = registry_record("dev-desk", "dev", "permanent")
    bridge = "<interface type='bridge'><source bridge='virbr-dev'/></interface>"
    domains = observed_domains(definitions, record, {"dev-desk": bridge, "outside-desk": bridge})
    managed = product_row(record, domains)
    require(managed["runtime_drift"] and managed["provenance"] == "unclassified",
            "bridge resolution granted runtime agreement or provenance")
    return [managed, machine_cards({"domains": [domains[1]]})[0]]


def two_network_rows(definitions: dict[str, str], second: str = "lab") -> list[dict]:
    """The Dev Machine with a second interface: network sources first, then bridge sources."""
    record = registry_record("dev-desk", "dev", "permanent")
    rows = []
    for kind, prefix in (("network", ""), ("bridge", "virbr-")):
        body = "".join(f"<interface type='{kind}'><source {kind}='{prefix}{name}'/></interface>"
                       for name in ("dev", second))
        rows.append(product_row(record, observed_domains(definitions, record, {"dev-desk": body})))
    return rows


def check_two_networks(definitions: dict[str, str]) -> None:
    record = registry_record("dev-desk", "dev", "permanent")
    drifted = dict(machine._intent_row(record, "configuration-drift"), runtime_present=True, runtime_drift=True,
                   observed_state="running", observed_managed=True)
    for kind, row in zip(("network", "bridge"), two_network_rows(definitions)):
        require(row["networks"] == ["dev", "lab"] and row["network"] == "dev",
                f"two {kind} interfaces read {row['networks']}, not both networks")
        require(row["state"] == "configuration-drift" and row["runtime_drift"] is True
                and row["provenance"] == "unclassified" and row["gpu_relation"] == "unknown"
                and row["managed"] is None and row["vfio"] is None,
                f"two {kind} interfaces gained trust or runtime agreement")
        changed = sorted(key for key, value in drifted.items()
                         if key not in ("network", "networks") and row.get(key, "absent") != value)
        added = sorted(set(row) - set(drifted) - {"provisioning", "os"})
        require(not changed and not added,
                f"two {kind} interfaces changed other facts of the drifted row: {changed + added}")
    orphan = two_network_rows(definitions, "nowhere")[1]
    for row in (orphan, two_network_rows({"dev": definitions["dev"]})[1]):
        require(row["state"] == "configuration-drift" and row["networks"] is None and row["network"] is None,
                f"an unresolved bridge published {row['networks']}")


def matrix_captions() -> dict[str, str]:
    matrix = (runtime.ROOT / "docs/network-flows.md").read_text()
    captions = {"yes, NAT": "Internet via NAT", "**no**": "No route out"}
    return {cells[0]: captions[cells[-1]] for line in matrix.splitlines() if line.startswith("| ")
            and (cells := [cell.strip() for cell in line.strip("|").split("|")])[-1] in captions}


NOT_CREATED = r'''
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                machines: sharedState.machines.filter(row => row.runtime_present)}));
            for (const [name, count] of [["clean", "no machines"], ["dirty", "no machines"], ["lab", "no machines"],
                    ["dev", "5 machines · 2 running"], ["services", "1 machine · 1 running"]]) {
                const card = find(stage, "band-entry-" + name);
                const outline = find(card, "network-outline");
                const core = find(card, "network-core");
                const empty = count === "no machines";
                check(visibleText(card, count) && outline.visible === empty && core.visible === !empty
                      && (empty ? Qt.colorEqual(outline.border.color, sharedTheme.provenanceColor(name)) : core.lit === 1),
                      "declared Machine fixture lost an exact count or network colour");
            }
            const nd = tile("nd");
            check(visibleText(nd, "Not created") && !visibleText(nd, "Setup unknown")
                  && !nodes(nd, item => /privatestack-machine-provision|hyperlabctl machine|\bcd |\/home\//.test(item.text || "")).length
                  && !/privatestack-machine-provision|hyperlabctl machine|\bcd |\/home\//.test(nd.Accessible.name)
                  && visibleText(nd, "Declared network") && visibleText(nd, "Dev"),
                  "nd must show its declared state and network without exposing a command");
            const label = nodes(nd, item => item.text === "Declared network")[0];
            check(label && !label.truncated && label.contentWidth <= label.parent.width
                  && label.contentHeight <= label.height, "declared heading exceeds its column");
'''


LIFECYCLE = r'''
            for (const observed of @@DISPOSABLE@@) {
                update([observed]);
                for (const layout of ["grid", "list"]) {
                    stage.layoutMode = layout;
                    keyEvents.wait(30);
                    const card = layout === "grid" ? tile(observed.name) : find(stage, "machine-list-row-" + observed.name);
                    const matched = observed.state === "shut off" && observed.runtime_drift === false;
                    const footer = matched ? "Disposable · discarded at shutdown" : "Disposable configured · discard unknown";
                    check(visibleText(card, stage.icons.machineStateWord(observed.state))
                          && visibleText(card, footer) && card.Accessible.name.includes(footer)
                          && (matched || (!card.Accessible.name.includes("discarded at shutdown")
                              && !visibleText(card, "Disposable · discarded at shutdown"))),
                          "discard wording must follow observed runtime agreement in both layouts");
                }
            }
'''

ATTACHMENTS = r'''
            for (const invalid of ["dev", [42], [""], ["dev", null]]) {
                const row = Object.assign({}, @@ROW@@, {networks: invalid});
                update([row]);
                sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true,
                    machines: [Object.assign({}, row, {name: "outside-invalid"})]}));
                stage.query = row.name;
                check(sharedState.machines[0].networks === null && sharedState.outsideDomains[0].networks === null
                      && stage.groups.length === 1 && stage.groups[0].title === "Network unknown"
                      && visibleText(tile(row.name), "unknown"), "malformed attachments must remain unreadable");
                stage.query = "";
                const dev = find(stage, "band-entry-dev");
                dev.activate();
                check(!stage.filtered.length && !stage.filteredOutside.length && visibleText(dev, "machines unknown")
                      && find(dev, "network-outline").visible, "malformed attachment changed the filter, count or outline");
                dev.activate();
            }
            update([Object.assign({}, @@ROW@@, {networks: []})]);
            check(stage.groups[0].title === "No network" && find(find(stage, "band-entry-dev"), "network-outline").visible,
                  "a readable empty interface list lost its meaning");
'''

BRIDGES = r'''
            const rows = @@BRIDGED@@;
            update([rows[0]]);
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true, machines: rows}));
            const dev = find(stage, "band-entry-dev");
            dev.activate();
            check(stage.groups.length === 1 && stage.groups[0].identity === "dev" && tile("dev-desk")
                  && find(stage, "external-machine-outside-desk") && visibleText(dev, "1 machine · 1 running")
                  && find(dev, "network-core").lit === 1, "Dev lost a bridge-backed attachment");
            update([Object.assign({}, rows[0], {observed_state: "shut off"})]);
            check(visibleText(dev, "1 machine · 0 running") && find(dev, "network-core").lit === 0,
                  "external bridge domain lit the managed activity core");
            for (const pair of @@UNRESOLVED@@) {
                update([pair[0]]);
                sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true, machines: pair}));
                const outline = find(dev, "network-outline");
                check(sharedState.outsideDomains[0].networks === null && visibleText(dev, "machines unknown")
                      && outline.visible && outline.border.width > 0
                      && Qt.colorEqual(outline.border.color, sharedTheme.provenanceColor("dev")),
                      "an unresolved bridge must keep the outline and unknown count");
            }
            // Once in each network's group, once in the total (ADR 0071).
            sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true, machines: []}));
            for (const row of @@TWO_NETWORKS@@) {
                stage.networkFilter = "";
                update([row]);
                sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true, machines: [row]}));
                keyEvents.wait(30);
                const cards = () => nodes(stage, item => item.objectName === "machine-tile-dev-desk" && item.visible);
                check(stage.total === 1 && stage.filtered.length === 1 && stage.filteredOutside.length === 0
                      && stage.groups.map(group => group.identity + group.machines.length).join(",") === "dev1,lab1"
                      && cards().length === 2, "two networks must show one Machine, once in each group");
                check(cards().every(card => visibleText(card, "Dev, Offline")
                      && card.Accessible.name.includes("Network Dev, Offline")
                      && visibleText(card, stage.icons.machineStateWord("configuration-drift"))),
                      "a card lost one of two networks or its drift warning");
                for (const name of ["dev", "lab"]) {
                    const entry = find(stage, "band-entry-" + name);
                    check(visibleText(entry, "1 machine · 1 running"), "a network lost its two-network Machine");
                    entry.activate();
                    keyEvents.wait(30);
                    check(stage.networkFilter === name && cards().length === 1 && visibleText(cards()[0], "Dev, Offline"),
                          "a network filter must show a two-network Machine once");
                    entry.activate();
                    keyEvents.wait(30);
                }
            }
'''

RUNNING = r'''
            for (const active of [false, true]) {
                update(@@THIRTY@@.map(row => row.name === "unread-01" && active
                    ? Object.assign({}, row, {state: "running"}) : row));
                for (const [name, count] of [["clean", 7], ["services", 5]]) {
                    const entry = find(stage, "band-entry-" + name);
                    const ball = find(entry, "network-core");
                    check(visibleText(entry, "≥" + count + " machines · " + (active ? "unknown" : "0") + " running")
                          && ball.visible === !active && ball.lit === 0 && find(entry, "network-outline").visible === active,
                          "an unplaced stopped Machine cannot make the running count unknown");
                }
            }
'''

EGRESS = r'''
            const dev = networks.find(row => row.name === "dev");
            const definitions = [dev, Object.assign({}, dev, {name: "fixture-nat"}),
                                 Object.assign({}, networks.find(row => row.name === "lab"), {forward: "nat"})];
            sharedState.requestNetworks();
            sharedState.networkFixtureComplete(JSON.stringify(definitions), 0);
            for (const row of definitions) {
                const card = find(stage, "band-entry-" + row.name);
                const expected = row.name === "dev" ? "Internet via NAT" : "unknown";
                check(card.Accessible.name.includes("Mode NAT") && card.Accessible.name.includes("Outbound " + expected)
                      && visibleText(card, expected), "outbound must agree with the flow matrix and observed mode");
            }
'''

DENSE_EXTERNAL = r'''
            for (const mode of ["list", "auto"]) {
                const row = @@EXTERNAL@@;
                const others = mode === "auto" ? Array.from({length: 60}, (_, i) => Object.assign({}, row, {name: "other-" + i})) : [];
                sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available: true, machines: [row].concat(others)}));
                stage.layoutMode = mode;
                keyEvents.wait(30);
                const card = find(stage, "external-machine-outside-desk");
                const labels = nodes(card, item => item.visible && item.text !== undefined).map(item => item.text).join(" ");
                check(stage.layout === "list" && ["Memory 8192 MiB", "vCPU 4", "Network Trusted", "Read only · external"]
                      .every(word => labels.includes(word)), "external list row lost visible allocation or read-only status");
            }
'''

REFRESH = r'''
            const dev = find(stage, "band-entry-dev");
            dev.forceActiveFocus();
            let replacements = 0;
            sharedState.networksObservedChanged.connect(() => { ++replacements; });
            for (const rows of [networks, networks.map(row => row.name === "dev"
                    ? Object.assign({}, row, {dhcp: false}) : row), networks.filter(row => row.name !== "clean")]) {
                sharedState.requestNetworks();
                sharedState.networkFixtureComplete(JSON.stringify(rows), 0);
                keyEvents.wait(30);
                if (rows === networks)
                    check(replacements === 0, "identical network replies replaced the observation");
                const current = find(stage, "band-entry-dev");
                check(current === dev && current.activeFocus, "a network refresh replaced the focused Dev card");
                keyEvents.keyClick(Qt.Key_Return);
                check(stage.networkFilter === "dev", "Enter after a refresh lost its network target");
                keyEvents.keyClick(Qt.Key_Return);
                check(stage.networkFilter === "", "Dev did not clear its filter after a refresh");
            }
'''


# The host's reachability, from the flow matrix in docs/network-flows.md.
REACH = ("reaches every network · from a network only DHCP and DNS on its own gateway,"
         " nothing else unless a rule says so")

# The host's name comes from the kernel through the telemetry bridge. A
# name that is missing, invalid, malformed or stale leaves "Host" alone.
HOST_NAME = r'''
            const band = find(stage, "network-band");
            const title = find(band, "band-host-title");
            const line = find(band, "band-host-line");
            const reach = @@REACH@@;
            function shows(name) {
                const wanted = name ? name + " · " + reach : reach;
                return title !== null && line !== null && title.visible && line.visible
                    && title.text === "Host" && line.text === wanted && visibleText(band, wanted)
                    && !/unknown/i.test(title.text + " " + line.text);
            }
            function observe(host) {
                const payload = {battery: {text: "80%", class: "", present: true, capacity: 80}};
                if (host !== undefined) payload.host = host;
                sharedState.applyTelemetryPayload(JSON.stringify(payload));
            }
            check(shows("fixture-host-01"), "the band must name the fixture host from telemetry");
            observe(undefined);
            check(shows(""), "a reading without a host kept or invented a name");
            observe({text: "fixture-host-01", class: "", name: "fixture-host-01"});
            check(shows("fixture-host-01"), "a fresh host name was not shown again");
            observe(null);
            check(shows(""), "a null host reading named the host");
            observe({text: "—", tooltip: "The host name could not be read", class: "unavailable", name: null});
            check(shows(""), "the bridge's unreadable reading named the host");
            observe({text: "bad name", class: "", name: "bad name"});
            check(shows(""), "a name with a space was shown as the host's name");
            observe({text: "-lab", class: "", name: "-lab"});
            check(shows(""), "a label starting with a hyphen was shown as the host's name");
            observe({text: "x", class: "", name: "a".repeat(64)});
            check(shows(""), "a 64-character label was shown as the host's name");
            observe({text: "x", class: "", name: Array(5).fill("a".repeat(63)).join(".")});
            check(shows(""), "a name over 253 characters was shown as the host's name");
            observe({text: "7", class: "", name: 7});
            check(shows(""), "a number was shown as the host's name");
            observe({text: "fixture-host-01", class: "", name: "fixture-host-01"});
            sharedState.applyTelemetryPayload("not json");
            check(shows(""), "malformed telemetry left the previous host name shown");
            observe({text: "fixture-host-01", class: "", name: "fixture-host-01"});
            check(shows("fixture-host-01"), "a valid host name after a failure was not shown");
            sharedState.observationNow = Date.now() + 200000;
            check(shows(""), "a stale host name was shown as current");
'''.replace("@@REACH@@", json.dumps(REACH))


def native(output: Path | None) -> None:
    runner = shutil.which("qmlscene6") or shutil.which("qmlscene")
    require(runner is not None, "Qt QML runner is required")
    root = (runtime.QML / "shell.qml").read_text()
    binding = re.search(r"(networksMachinesVisible:.*?networksMapVisible:.*?)\n\s*networksPageVisible:", root, re.S)
    require(binding is not None, "missing Machines network visibility binding")
    setup = (SETUP.replace("@@NETWORKS@@", json.dumps(seal.network_rows()))
             .replace("@@FEATURES@@", json.dumps(common.shipped_features())))

    def scenario(width: int, height: int, rows: list[dict], body: str, destination: str,
                 owner: str = "dev-desk") -> None:
        source, messages = runtime.scenario_source(width, height, rows, setup + body, out=destination,
            gpu={"text": owner, "class": "", "known": True, "owner": owner, "bound": bool(owner)})
        source = source.replace("import QtQuick.Window", "import QtQuick.Window\nimport QtTest")
        source = source.replace("ShellState { id: sharedState }", "ShellState { id: sharedState\n"
                                + binding[1] + "\n}\nTestCase { id: keyEvents; when: false }")
        runtime.run(runner, directory, f"showcase {width}x{height}", source, messages)
        if destination:
            require(len(set(png_pixels(Path(destination), (width, height)))) > 32, "native render is blank")

    directory = runtime.stage()
    try:
        rows = not_created_rows()
        scenario(1920, 1080, rows, NOT_CREATED, str(output / "machines-not-created.png") if output else "", "")
        scenario(1440, 900, rows, NOT_CREATED + r'''
            sharedSurfaces.openWorkspace("sfere");
            if (sharedState.networksInFlight)
                sharedState.networkFixtureComplete(JSON.stringify(networks), 0);
            keyEvents.wait(30);
            const view = find(workspaceSurface, "sfere-view");
            check(nodes(view, item => item.objectName.startsWith("sfere-ring-dev-")).length === 4
                  && visibleText(find(view, "sfere-outside"), "nd · managed · on no listed network"),
                  "Sfere must draw four Dev rings and list nd outside");
        ''', "", "")
        scenario(1920, 1080, not_created_rows(projection_cases=True), r'''
            const projected = tile("nd");
            const creation = detailsFor(projected);
            check(creation.command === "cd <checkout> && privatestack-machine-provision nd"
                  && creation.text.includes(creation.command) && visibleText(stage, creation.text),
                  "matching projection must retain its reviewed provision command");
            const missing = tile("unprojected");
            const project = detailsFor(missing);
            check(project.command === "hyperlabctl machine project unprojected"
                  && project.text.includes(project.command) && visibleText(stage, project.text)
                  && !visibleText(missing, "hyperlabctl machine project unprojected"),
                  "unprojected Machine must show its project command first");
            check(tile("dev-01").machine.state === "running", "invalid projection hid a healthy Machine");
            for (const name of ["bad-key", "bad-date", "bad-tag"])
                check(tile(name).machine.projection === "unavailable", "malformed spec must be unavailable");
            for (const name of ["conflicting", "unreadable", "bad-key", "bad-date", "bad-tag"]) {
                const card = tile(name);
                const details = detailsFor(card);
                check(details.text.includes("Check the definition file of this Machine") && visibleText(stage, details.text)
                      && details.command === "",
                      "an invalid projection must refuse creation guidance");
            }
        ''', "", "")
        for receipt, locked in (("finished", False), ("failed", False), ("running", True), ("failed", True)):
            history = not_created_rows(receipt=receipt, locked=locked)
            scenario(1920, 1080, history, r'''
                const nd = tile("nd");
                const history = nd.machine.provisioning;
                check(history.receipt === @@RECEIPT@@, "absent domain lost receipt history");
                const details = detailsFor(nd);
                if (@@LOCKED@@)
                    check(details.command === "", "active run offered a competing command");
                else
                    check(details.command === "cd <checkout> && privatestack-machine-provision nd"
                          && details.text.includes(details.command) && visibleText(stage, details.text),
                          "absent domain must start at the create step");
            '''.replace("@@RECEIPT@@", json.dumps(receipt)).replace("@@LOCKED@@", json.dumps(locked)), "", "")
        for case in ("missing", "idle", "fifo", "public-lock", "foreign-owner", "public-directory", "redirected"):
            check_inventory_lock(case)
        check_declared_network(rows)
        definitions = seal.definitions()
        check_two_networks(definitions)
        ambiguous = dict(definitions, lab=definitions["lab"].replace("virbr-lab", "virbr-dev"))
        thirty = next(case for case in json.loads(seal.FIXTURE.read_text())["cases"] if case["id"] == "thirty")
        for body in (
            LIFECYCLE.replace("@@DISPOSABLE@@", json.dumps(disposable_rows())),
            BRIDGES.replace("@@BRIDGED@@", json.dumps(bridge_rows(definitions)))
                   .replace("@@UNRESOLVED@@", json.dumps([bridge_rows({}), bridge_rows(ambiguous)]))
                   .replace("@@TWO_NETWORKS@@", json.dumps(two_network_rows(definitions))),
            RUNNING.replace("@@THIRTY@@", json.dumps(seal.rows_for(thirty))),
            EGRESS, ATTACHMENTS.replace("@@ROW@@", json.dumps(ROWS[1])),
            DENSE_EXTERNAL.replace("@@EXTERNAL@@", json.dumps(EXTERNAL)), REFRESH, HOST_NAME,
        ):
            scenario(1920, 1080, ROWS, body, "")
        for width, height in ((1440, 900), (1920, 1080)):
            destination = str(output / f"native-showcase-{width}x{height}.png") if output else ""
            scenario(width, height, ROWS, CHECKS.replace("@@EGRESS@@", json.dumps(matrix_captions()))
                     .replace("@@REACH@@", json.dumps(REACH)), destination)
            if output:
                captures = {
                    "lower": 'const view = viewportFor(tile("lab-desk")); view.contentY = view.contentHeight - view.height;',
                    "selected": 'tile("dev-desk").activated();',
                    "empty": 'sharedState.applyOutsideDomainsPayload(JSON.stringify({machines_available:true, machines:[]})); update([]);',
                }
                for label, body in captures.items():
                    scenario(width, height, ROWS, body, str(output / f"native-showcase-{width}x{height}-{label}.png"))
        if output:
            for case in json.loads(seal.FIXTURE.read_text())["cases"]:
                if case["id"] not in {"no-machines", "five-networks", "thirty", "isolated"}:
                    continue
                rows = [dict(row, runtime_present=True, runtime_drift=False) for row in seal.rows_for(case)]
                observed = rows if case["id"] == "thirty" else rows + case["external"]
                outside = json.dumps(observed)
                body = f"sharedState.applyOutsideDomainsPayload(JSON.stringify({{machines_available:true, machines:{outside}}}));"
                if case["id"] == "thirty":
                    body += 'check(stage.total === 30, "thirty-Machine capture must show exactly 30 domains");'
                else:
                    body += f'check(stage.total === {len(observed)}, "capture population changed");'
                if case["id"] == "five-networks":
                    body += 'tile("dev-desk").activated();'
                if case.get("enter"):
                    body += 'find(stage, "band-entry-lab").activate();'
                    body += 'check(stage.networkFilter === "lab" && stage.groups.length === 0, "isolated selection failed");'
                scenario(1920, 1080, rows, body, str(output / (case["id"] + "-1920x1080.png")), case["gpu_owner"])
    finally:
        shutil.rmtree(directory)


def recovery() -> int:
    """Render the real GTK builder, not a reproduction of its styling."""
    with gtk_display() as gtk:
        from gi.repository import Gdk, GLib, Graphene
        namespace = load_manager(gtk)
        namespace.update(Path=Path, os=os)
        window = namespace["HyperlabWindow"]()
        window.model = namespace["Model"](
            domains=ROWS + [EXTERNAL],
            specs=[{"spec": {"name": row["name"], "network_profile": row["provenance"],
                              "lifecycle": row["lifecycle"]}} for row in ROWS],
            product_inventory={"machines_available": True, "machines": ROWS},
        )
        window.selected_vm = None
        window._grid_columns = {}
        css = gtk.CssProvider()
        palette = runtime.ROOT / "themes/trust-model/rendered/hyperlab-palette-gtk.css"
        css.load_from_data((palette.read_text() + "\n" + namespace["CSS"]).encode())
        gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        require([window._domain_for_vm(row) for row in ROWS] == [row["provenance"] for row in ROWS],
                "GTK comparison lost the reviewed domain identities")
        page = window._build_vm_showcase(columns=3)
        labels = [item.get_text() for item in descendants(page) if isinstance(item, gtk.Label)]
        require(all(row["name"] in labels for row in ROWS + [EXTERNAL]), "GTK comparison lost a Machine")
        host = gtk.Window()
        host.set_decorated(False)
        host.set_default_size(1440, 900)
        scroll = gtk.ScrolledWindow()
        scroll.set_child(page)
        host.set_child(scroll)
        host.present()
        context = GLib.MainContext.default()
        for _ in range(40):
            while context.pending():
                context.iteration(False)
            GLib.usleep(5000)
        # Capture the allocated showcase itself, including the groups below
        # the scroll viewport, without scaling a constrained display window.
        width, height = page.get_width(), page.get_height()
        require(width > 0 and height > 0, "GTK showcase was not allocated")
        paintable = gtk.WidgetPaintable.new(page)
        snapshot = gtk.Snapshot()
        ground = Gdk.RGBA()
        require(ground.parse(json.loads(runtime.PALETTE.read_text())["base"]), "GTK ground is not a palette colour")
        snapshot.append_color(ground, Graphene.Rect().init(0, 0, width, height))
        paintable.snapshot(snapshot, width, height)
        node = snapshot.to_node()
        require(node is not None, "GTK snapshot is empty")
        texture = host.get_renderer().render_texture(node, Graphene.Rect().init(0, 0, width, height))
        destination = Path(os.environ["MACHINE_SHOWCASE_OUTPUT"]) / "gtk-showcase.png"
        require(texture.save_to_png(str(destination)), "GTK capture failed")
        host.destroy()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render-dir", type=Path)
    args = parser.parse_args()
    source_contract()
    if args.render_dir:
        args.render_dir.mkdir(parents=True, exist_ok=True)
        args.render_dir = args.render_dir.resolve()
    native(args.render_dir)
    if args.render_dir:
        os.environ["MACHINE_SHOWCASE_OUTPUT"] = str(args.render_dir)
        require(run_gtk_worker(Path(__file__)) == 0, "GTK comparison failed")
    print("Machine showcase contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(recovery() if "--gtk-worker" in sys.argv else main())
