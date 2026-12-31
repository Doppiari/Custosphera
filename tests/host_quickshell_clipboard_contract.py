#!/usr/bin/env python3
"""Execute the launcher's Send clipboard to mode offscreen (ADR 0020).

The real launcher, surfaces and OSD choose one running Machine and report
the send; the request is recorded from the surfaces signal, never sent.
The target is chosen with real key and pointer events, and only by the
operator: a refresh, a scroll or a list that opens under the pointer never
chooses, moves or renews it. The other lists keep their row the same way.
The palette puts Machines first and the best name first in each group, says
each Machine's attached networks and state in words beside the marker of its
provenance, and leads the words people type to a page and to nothing else.
With HYPERLAB_RENDER_OUT=<dir> each scenario saves a capture.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import host_quickshell_runtime_contract as runtime

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab"

PICK = """
            const sent = [];
            sharedSurfaces.clipboardSendRequested.connect(machine => sent.push(machine));
            sharedSurfaces.openLauncher("", "clipboard");
            check(launcher.open && launcher.clipboardMode,
                  "the clipboard key did not open the launcher in clipboard mode");
            const rows = launcher.results.filter(row => row.kind === "machine");
            check(rows.length > 0 && rows.every(row => String(row.machine.state) === "running"),
                  "a Machine that is not running was offered as a target");
            check(launcher.results.every(row => row.kind === "section" || row.kind === "machine"),
                  "clipboard mode offered destinations or commands");
            check(launcher.results[0].title === "Send the host clipboard to",
                  "the clipboard target list is not labelled");
            launcher.query = "fixture-004";
            check(launcher.results.filter(row => row.kind === "machine").length === 1,
                  "filtering the targets did not narrow them");
            launcher.query = "";
            const target = rows[0].machine.name;
            launcher.activate(0);
            check(sent.length === 0 && launcher.open,
                  "a row that was not chosen was sent to");
            launcher.moveCursor(1);
            launcher.activate(launcher.cursor);
            check(!launcher.open, "the launcher stayed open after choosing a target");
            check(sent.length === 1 && sent[0] === target,
                  "choosing a Machine did not request exactly one send to it");
            check(sharedSurfaces.osdKind === "clipboard" && sharedSurfaces.osdPending,
                  "the send is not reported as pending");
            sharedSurfaces.settleActionOsd("clipboard:" + target, true, "");
            check(!sharedSurfaces.osdPending && sharedSurfaces.osdFailure === ""
                  && osd.label === "Sent to" && osd.value === target,
                  "a completed send is not reported with its target");
            // The ordinary palette is unchanged after a clipboard opening.
            sharedSurfaces.openLauncher("");
            check(!launcher.clipboardMode
                  && launcher.results.some(row => row.kind === "destination"),
                  "the command palette inherited clipboard mode");
            sharedSurfaces.closeLauncher();
            sharedSurfaces.openLauncher("", "clipboard");
"""

REFUSED = """
            const sent = [];
            sharedSurfaces.clipboardSendRequested.connect(machine => sent.push(machine));
            check(!sharedSurfaces.requestClipboardSend("../etc", ""),
                  "a malformed target was accepted");
            check(sent.length === 0, "a malformed target reached the transport");
            sharedSurfaces.requestClipboardSend("fixture-000", "");
            sharedSurfaces.settleActionOsd("clipboard:fixture-000", false,
                "fixture-000 has no clipboard receiver");
            check(sharedSurfaces.osdFailure === "fixture-000 has no clipboard receiver"
                  && osd.value === "Failed",
                  "a refused send is not reported as failed with its reason");
            sharedSurfaces.openLauncher("", "clipboard");
            launcher.query = "no-such-machine";
            check(launcher.results.length === 0, "an unmatched query still offered a target");
"""


# Three running Machines on three networks, and one that is not running.
DESKS = (("clean-desk", "clean"), ("dev-desk", "dev"), ("lab-desk", "lab"))

EVENTS = """
            sharedTokens.reducedMotion = true;
            const sent = [];
            sharedSurfaces.clipboardSendRequested.connect(machine => sent.push(machine));
            const inventory = sharedState.machines;
            function refresh(rows) {
                sharedState.applyMachinePayload(JSON.stringify(
                    {machines_available: true, machines: rows}));
                keyEvents.wait(20);
            }
            function key(code) { keyEvents.keyClick(code); keyEvents.wait(20); }
            function chosen() {
                if (launcher.cursor < 0) return "";
                const row = launcher.results[launcher.selectable[launcher.cursor]];
                return row.kind === "machine" ? row.machine.name : row.entry.title;
            }
            function nodes(root, predicate) {
                let out = predicate(root) ? [root] : [];
                for (const child of root.children || []) out = out.concat(nodes(child, predicate));
                return out;
            }
            function rowsDrawn() {
                return nodes(launcher, item => item.isSection === false && item.visible);
            }
            function rowOf(name) {
                return rowsDrawn().find(item => item.machine.name === name);
            }
            function highlighted() {
                return rowsDrawn().filter(item => item.current).map(
                    item => item.kind === "machine" ? item.machine.name : item.entry.title).join(",");
            }
            function open(mode) {
                sharedSurfaces.closeLauncher();
                refresh(inventory);
                sharedSurfaces.openLauncher("", mode);
                keyEvents.wait(20);
            }
            function changed(name, field, value) {
                return inventory.map(row => row.name === name
                    ? Object.assign({}, row, {[field]: value}) : row);
            }
            function only(name) { return sent.length === 1 && sent[0] === name; }
            keyEvents.mouseMove(window.contentItem, 2, 2);
"""

CHOICE = EVENTS + """
            // Nothing is chosen for the operator.
            open("clipboard");
            check(launcher.selectable.length === 3, "the running Machines are not the targets");
            check(chosen() === "" && highlighted() === "", "a target is highlighted on opening");
            key(Qt.Key_Return);
            key(Qt.Key_Enter);
            check(sent.length === 0, "Enter with no target chosen sent the clipboard");
            check(launcher.open && !osd.shown, "Enter with no target chosen did something");

            // Ten refreshes with the same facts, and a letter, move nothing.
            key(Qt.Key_Down);
            check(chosen() === "clean-desk", "the first arrow does not choose the first row");
            key(Qt.Key_Down);
            check(highlighted() === "dev-desk", "the second arrow does not choose the second row");
            for (let turn = 0; turn < 10; turn++) refresh(inventory);
            check(chosen() === "dev-desk" && highlighted() === "dev-desk",
                  "a refresh with the same facts moved the target");
            key(Qt.Key_D);
            key(Qt.Key_E);
            key(Qt.Key_S);
            check(launcher.query === "des" && chosen() === "dev-desk",
                  "a letter that keeps the Machine in the list moved the target");
            // Another Machine above it: the entry keeps the choice, not the place.
            refresh([Object.assign({}, inventory[0], {name: "a-desk"})].concat(inventory));
            check(chosen() === "dev-desk" && highlighted() === "dev-desk",
                  "a Machine that appeared took the target");
            key(Qt.Key_Return);
            check(only("dev-desk"), "Enter did not send exactly once to the chosen Machine");
            check(!launcher.open, "the list stayed open after a send");

            // Up from nothing chosen is the last row.
            open("clipboard");
            key(Qt.Key_Up);
            check(chosen() === "lab-desk", "Up with nothing chosen is not the last row");

            // A letter that hides the target leaves nothing chosen.
            open("clipboard");
            key(Qt.Key_Down);
            key(Qt.Key_V);
            check(chosen() === "" && highlighted() === "", "a target hidden by a letter was replaced");
            key(Qt.Key_Return);
            check(only("dev-desk") && launcher.open, "Enter sent to a row that took the target's place");
            key(Qt.Key_Backspace);
            check(chosen() === "", "a target that came back was chosen again");
            key(Qt.Key_Return);
            check(only("dev-desk"), "Enter sent to a target that came back");
"""

CHANGED = EVENTS + """
            // It stops: its place in the list goes to a neighbour, the choice does not.
            open("clipboard");
            key(Qt.Key_Down);
            key(Qt.Key_Down);
            check(chosen() === "dev-desk", "the second Machine was not chosen");
            refresh(changed("dev-desk", "state", "shut off"));
            check(chosen() === "" && highlighted() === "",
                  "a neighbour took the place of a target that stopped");
            key(Qt.Key_Return);
            check(sent.length === 0, "Enter sent after the chosen Machine stopped");
            check(osd.shown && osd.value === "dev-desk changed, choose again",
                  "the notice does not say that the Machine changed");
            key(Qt.Key_Return);
            check(sent.length === 0, "a second Enter sent to a Machine nobody chose");

            // It stops and comes back: still nothing chosen.
            open("clipboard");
            key(Qt.Key_Down);
            refresh(changed("clean-desk", "state", "shut off"));
            refresh(inventory);
            key(Qt.Key_Return);
            check(chosen() === "" && sent.length === 0, "a Machine that came back was chosen again");

            // The inventory cannot be read: nothing is known to be running.
            open("clipboard");
            key(Qt.Key_Down);
            sharedState.applyMachinePayload("");
            key(Qt.Key_Return);
            check(sent.length === 0, "Enter sent with no inventory");

            // Same Machine, another network, between the arrow and Enter.
            open("clipboard");
            key(Qt.Key_Down);
            key(Qt.Key_Down);
            check(visibleText(rowOf("dev-desk"), "Dev"), "a target does not show the provenance it is checked against");
            refresh(changed("dev-desk", "provenance", "dirty"));
            check(visibleText(rowOf("dev-desk"), "Risky") && !visibleText(rowOf("dev-desk"), "Dev"),
                  "a target shows something else than the provenance it is checked against");
            check(chosen() === "dev-desk", "a Machine that is still listed lost the choice");
            key(Qt.Key_Return);
            check(sent.length === 0, "Enter sent to a Machine whose network had changed");
            check(launcher.open && chosen() === "", "a refused target stayed chosen, or closed the list");
            check(osd.shown && osd.value === "dev-desk changed, choose again"
                  && sharedSurfaces.osdFailure.length > 0 && !osd.namesNetwork,
                  "the notice does not say why nothing was sent");
            check(visibleText(osd, "dev-desk changed, choose again"), "the refusal is not drawn");
            key(Qt.Key_Return);
            check(sent.length === 0, "a second Enter sent without a new choice");
            // Chosen again on the network it shows now, it is sent to.
            key(Qt.Key_Down);
            key(Qt.Key_Down);
            key(Qt.Key_Return);
            check(only("dev-desk") && sharedSurfaces.osdNetwork === "dirty",
                  "a Machine chosen again was not sent to on its new network");
            open("clipboard");
            key(Qt.Key_Down);
            refresh(changed("clean-desk", "provenance", "dirty"));
            key(Qt.Key_Return);
"""

POINTER = EVENTS + """
            // A list that closed too soon has no such row: report the check
            // that failed, not the error that follows it.
            function drawn(name) {
                const row = rowOf(name);
                if (!row && window.firstFailure >= 0) Qt.exit(@@BASE@@ + window.firstFailure);
                return row;
            }
            // Where the pointer is, in the window.
            let at = Qt.point(2, 2);
            function rest(where) {
                at = where;
                keyEvents.mouseMove(window.contentItem, at.x, at.y);
                keyEvents.wait(20);
            }
            function place(name, offset) {
                const row = drawn(name);
                return row.mapToItem(window.contentItem, 200 + offset, row.height / 2);
            }
            function over(name, offset) { rest(place(name, offset)); }
            function click(name, offset) {
                at = place(name, offset);
                keyEvents.mouseClick(window.contentItem, at.x, at.y);
                keyEvents.wait(20);
            }
            function holds(item) {
                return item.contains(item.mapFromItem(window.contentItem, at.x, at.y));
            }
            function under() {
                return rowsDrawn().find(row => holds(row) && holds(row.ListView.view)) || null;
            }
            function named(name) { return under() !== null && under().machine.name === name; }
            // Qt tells a row that it came under a still pointer with a later
            // frame. Wait until it has, not for a time: a slow computer would
            // otherwise pass every check on a still pointer.
            function met() {
                const row = under();
                const probe = row === null ? null : Qt.createQmlObject("import QtQuick; HoverHandler {}", row);
                for (let turn = 0; turn < 250 && probe !== null && !probe.hovered; turn++) {
                    row.opacity = turn % 2 ? 1 : 0.99;
                    keyEvents.wait(20);
                }
                check(probe !== null && probe.hovered, "no row learned that it came under the still pointer");
                row.opacity = 1;
                probe.destroy();
            }
            // The list opens under a pointer that lies still, on its second row.
            open("clipboard");
            over("dev-desk", 0);
            open("clipboard");
            met();
            check(chosen() === "" && highlighted() === "", "the list opened with the row under the pointer chosen");

            // Keys choose; a list made again under that pointer changes nothing.
            key(Qt.Key_Down);
            refresh(inventory);
            met();
            check(chosen() === "clean-desk", "a refresh gave the choice to the row under a still pointer");

            // The pointer chooses when it moves, and a click there sends.
            over("lab-desk", 0);
            over("lab-desk", 4);
            check(chosen() === "lab-desk", "a pointer that moves does not choose its row");
            refresh(changed("lab-desk", "provenance", "dirty"));
            over("lab-desk", 8);
            click("lab-desk", 8);
            check(sent.length === 0, "moving inside the row renewed a target that had changed");

            // The row under the pointer is not the one chosen: the first
            // click only chooses it.
            open("clipboard");
            over("dev-desk", 0);
            over("dev-desk", 4);
            check(chosen() === "dev-desk", "the pointer did not choose the second row");
            refresh(changed("dev-desk", "state", "shut off"));
            met();
            check(chosen() === "", "the row that slid under the pointer was chosen");
            click("lab-desk", 4);
            check(sent.length === 0 && launcher.open, "a click sent to a row that was not chosen");
            check(chosen() === "lab-desk", "a click does not choose its row");
            click("lab-desk", 4);
            check(only("lab-desk"), "a click on the chosen row did not send once");

            // The pointer crosses a row, then comes to rest on the card where a
            // longer list will have its last row. That row arrives under it.
            function reach(name) {
                for (let press = 0; press < 5 && chosen() !== name; press++) key(Qt.Key_Down);
            }
            const longer = inventory.concat([Object.assign({}, inventory[0], {name: "zone"})]);
            open("clipboard");
            refresh(longer);
            const last = place("zone", 0);
            open("clipboard");
            over("dev-desk", 0);
            rest(last);
            check(under() === null, "the pointer does not rest off the rows");
            reach("dev-desk");
            check(chosen() === "dev-desk", "the arrows do not reach the second row");
            refresh(longer);
            check(named("zone"), "the new row is not under the pointer");
            met();
            check(chosen() === "dev-desk" && highlighted() === "dev-desk",
                  "a row that arrived under a still pointer took the choice");
            key(Qt.Key_Return);
            check(sent.length === 2 && sent.pop() === "dev-desk",
                  "Enter sent to the row that arrived under the pointer");

            // The same, when Backspace makes the list longer.
            open("clipboard");
            refresh(longer);
            key(Qt.Key_D);
            check(launcher.selectable.length === 3, "a letter did not narrow the targets to the desks");
            over("dev-desk", 0);
            rest(last);
            reach("dev-desk");
            check(chosen() === "dev-desk" && under() === null, "the narrowed list is not as it should be");
            key(Qt.Key_Backspace);
            check(named("zone"), "Backspace did not bring the row under the pointer");
            met();
            check(chosen() === "dev-desk", "Backspace gave the choice to the row that arrived under the pointer");

            // The same in a search of the palette: its first row stays chosen.
            const wider = inventory.concat([Object.assign({}, inventory[0], {name: "zone-desk"})]);
            function search() {
                open("");
                for (const code of [Qt.Key_Minus, Qt.Key_D, Qt.Key_E, Qt.Key_S, Qt.Key_K]) key(code);
            }
            rest(Qt.point(2, 2));
            search();
            refresh(wider);
            const lowest = place("zone-desk", 0);
            search();
            const top = chosen();
            over("dev-desk", 0);
            rest(lowest);
            check(launcher.cursor === 0 && under() === null, "the pointer that only crossed a row chose it");
            refresh(wider);
            check(named("zone-desk"), "the new row of the search is not under the pointer");
            met();
            check(launcher.cursor === 0 && chosen() === top,
                  "a row that arrived under a still pointer took the choice from the first row");

            // The pointer goes to another row's place while the list is closed.
            open("clipboard");
            const third = place("lab-desk", 0);
            over("dev-desk", 0);
            over("dev-desk", 4);
            check(chosen() === "dev-desk", "the pointer did not choose before the list closed");
            sharedSurfaces.closeLauncher();
            keyEvents.wait(20);
            rest(third);
            sharedSurfaces.openLauncher("", "clipboard");
            keyEvents.wait(20);
            check(named("lab-desk"), "the list did not open with its third row under the pointer");
            met();
            check(chosen() === "" && highlighted() === "",
                  "a pointer moved while the list was closed chose a row on opening");
            over("lab-desk", 4);
            check(chosen() === "lab-desk", "a pointer that moves on the open list does not choose");

            // The list starts again and Qt still counts its row as hovered.
            // The first report can only say where the pointer is now.
            open("clipboard");
            over("dev-desk", 0);
            over("dev-desk", 4);
            check(chosen() === "dev-desk", "the pointer did not choose before the list started again");
            const beside = place("dev-desk", 8);
            launcher.begin();
            rest(beside);
            check(chosen() === "" && highlighted() === "",
                  "the first report of the pointer after an opening chose a row");
            key(Qt.Key_Return);
            check(sent.length === 1 && launcher.open, "Enter sent to a row only an earlier opening had chosen");
            over("dev-desk", 12);
            check(chosen() === "dev-desk", "the second report of a moving pointer does not choose");

            // A list longer than its viewport scrolls under a still pointer.
            const many = [];
            for (let index = 0; index < 16; index++)
                many.push(Object.assign({}, inventory[index % 3], {name: "desk-" + String(index).padStart(2, "0")}));
            function inView(name) {
                const row = rowOf(name);
                const list = row ? row.ListView.view : null;
                return list !== null && row.y >= list.contentY
                    && row.y + row.height <= list.contentY + list.height;
            }
            open("clipboard");
            refresh(many);
            over("desk-03", 0);
            over("desk-03", 4);
            check(chosen() === "desk-03", "the pointer did not choose the fourth row");
            for (let press = 0; press < 8; press++) key(Qt.Key_Down);
            met();
            check(chosen() === "desk-11", "scrolling gave the choice to the row under a still pointer");
            check(inView("desk-11"), "the arrows left the chosen row out of view");
            const above = [0, 1, 2, 3, 4, 5].map(index => Object.assign({}, inventory[0], {name: "above-" + index}));
            refresh(above.concat(many));
            met();
            check(chosen() === "desk-11" && inView("desk-11"), "a refresh left the chosen row out of view");

            // Outside the card a click still closes the list, and sends nothing.
            open("clipboard");
            keyEvents.mouseClick(window.contentItem, 5, 5);
            keyEvents.wait(20);
            check(!launcher.open && sent.length === 1, "a click outside the list did not only close it");
""".replace("@@BASE@@", str(runtime.FAILURE_BASE))

# The launcher in a window of its own that is hidden and shown, as on the desk.
# The other scenes only hide an item. Its rows are the same ones after it.
WINDOW = POINTER[:POINTER.index("            // The list opens under a pointer")].replace(
    "window.contentItem", "own.contentItem").replace(
    "            const sent = [];\n", """
            const own = Qt.createQmlObject(
                "import QtQuick.Window; Window { width: 1920; height: 1080 }", window);
            launcher.parent = own.contentItem;
            launcher.visible = true;
            own.visible = Qt.binding(() => launcher.open);
            const ownKeys = Qt.createQmlObject("import QtTest; TestCase { when: false }", own.contentItem);
            const sent = [];
""", 1) + """
            for (const pause of [0, 100]) {
                open("clipboard");
                over("dev-desk", 0);
                over("dev-desk", 4);
                check(own.visible && chosen() === "dev-desk", "the pointer does not choose in a window of its own");
                const row = rowOf("dev-desk");
                const beside = place("dev-desk", 8);
                sharedSurfaces.closeLauncher();
                keyEvents.wait(50);
                check(!own.visible, "the window was not hidden");
                sharedSurfaces.openLauncher("", "clipboard");
                // The window learns where the pointer is at once, or some frames later.
                if (pause > 0) keyEvents.wait(pause);
                rest(beside);
                check(own.visible && rowOf("dev-desk") === row, "the rows were made again: this shows nothing");
                check(chosen() === "" && highlighted() === "",
                      "a pointer moved inside a row's place while the window was hidden chose it");
                ownKeys.keyClick(Qt.Key_Return);
                keyEvents.wait(20);
                check(sent.length === 0 && launcher.open, "Enter sent to the row of an earlier opening");
                ownKeys.keyClick(Qt.Key_Down);
                keyEvents.wait(20);
                check(chosen() === "clean-desk", "the keys do not reach the window");
            }
"""

NOTICE = EVENTS + """
            // The notice names the Machine and its network, with its marker.
            for (const [presses, name, word] of [[1, "clean-desk", "Trusted"], [2, "dev-desk", "Dev"], [3, "lab-desk", "Offline"]]) {
                open("clipboard");
                for (let press = 0; press < presses; press++) key(Qt.Key_Down);
                key(Qt.Key_Return);
                check(sent.pop() === name, "the arrows did not reach the Machine they name");
                check(!osd.namesNetwork, "a send that has not ended names a network");
                sharedSurfaces.settleActionOsd("clipboard:" + name, true, "");
                keyEvents.wait(20);
                const tag = find(osd, "osd-network");
                check(osd.label === "Sent to" && osd.value === name && visibleText(osd, name),
                      "the notice lost the Machine");
                check(tag.parent.visible && tag.word === word && tag.known && visibleText(tag, word),
                      "the notice lost the network of the Machine");
                check(nodes(osd, item => item.Accessible.name === "Sent to " + name + " · " + word).length === 1,
                      "the notice does not say the network aloud");
            }
            // The network it was chosen on, also when the inventory moves on.
            refresh(changed("lab-desk", "provenance", "dirty"));
            check(find(osd, "osd-network").identity === "lab", "the notice followed a later network");

            // The longest names are drawn whole, on the screen, with the network.
            const longest = "m".repeat(63);
            sharedSurfaces.requestClipboardSend(longest, "", "unclassified");
            sharedSurfaces.settleActionOsd("clipboard:" + longest, true, "");
            keyEvents.wait(20);
            const tag = find(osd, "osd-network");
            const label = nodes(osd, item => item.text === longest)[0];
            const card = label.parent.parent.parent.parent;
            const end = tag.mapToItem(card, tag.width, 0).x;
            check(!label.truncated && tag.word === "Unclassified" && end <= card.width
                  && card.width < osd.width, "a long name cut the notice or its network");
            sharedSurfaces.refuseClipboardSend(longest, "");
            keyEvents.wait(20);
            check(!nodes(osd, item => item.text === longest + " changed, choose again")[0].truncated,
                  "a long name cut the words of the refusal");
            // A card that fades keeps its words: it never turns into "Sent to".
            osd.shown = false;
            check(osd.label === "Clipboard" && osd.value === longest + " changed, choose again" && !osd.namesNetwork,
                  "a refusal reads as a send while it fades");
            sharedSurfaces.requestClipboardSend("clean-desk", "", "clean");
            osd.shown = false;
            check(osd.label === "Clipboard" && osd.value === "Sending…" && !osd.namesNetwork,
                  "a send with no answer reads as done while it fades");
            // The words of a refusal are not those of the next failure.
            sharedSurfaces.requestClipboardSend("clean-desk", "", "clean");
            sharedSurfaces.settleActionOsd("clipboard:clean-desk", false, "no clipboard receiver");
            check(osd.value === "Failed" && !osd.namesNetwork, "a failed send wears an earlier refusal, or a network");
            // Every other kind keeps the one size, and the network leaves with the notice.
            sharedSurfaces.showOsd("audio", "");
            keyEvents.wait(20);
            check(card.width === sharedTokens.osdWidth && !tag.parent.visible,
                  "the clipboard notice changed the size of the others");
            sharedSurfaces.requestClipboardSend("clean-desk", "", "clean");
            sharedSurfaces.settleActionOsd("clipboard:clean-desk", true, "");
"""

ORDINARY = EVENTS + """
            // The other lists open on their first row, and go back to it on typing.
            open("");
            check(chosen() === "Machines", "the palette no longer opens on its first row");
            key(Qt.Key_Down);
            key(Qt.Key_Down);
            check(chosen() === "Diagnostics", "the arrows do not move in the palette");
            refresh(inventory);
            check(highlighted() === "Diagnostics", "a refresh moved the row reached in the palette");
            // Typing goes back to the first row, also when the row reached still matches.
            key(Qt.Key_Down);
            key(Qt.Key_Down);
            check(chosen() === "USB devices", "the arrows do not reach the USB devices");
            key(Qt.Key_D);
            check(launcher.results.some(row => row.kind === "destination" && row.entry.title === "USB devices")
                  && launcher.cursor === 0 && chosen() === "dev-desk",
                  "typing kept the row reached before it");
            for (const code of [Qt.Key_E, Qt.Key_S, Qt.Key_K]) key(code);
            check(launcher.query === "desk" && launcher.cursor === 0, "typing did not go back to the first row");
            const first = chosen();
            key(Qt.Key_Down);
            key(Qt.Key_Down);
            const reached = chosen();
            check(reached !== first && reached !== "", "the arrows do not move in a search");
            for (let turn = 0; turn < 10; turn++) refresh(inventory);
            check(chosen() === reached && highlighted() === reached, "a refresh moved the row reached in a search");
            refresh([Object.assign({}, inventory[0], {name: "a-desk"})].concat(inventory));
            check(chosen() === reached, "a Machine that appeared took the row reached in a search");
            // The entry reached is gone: the first row, as after typing.
            refresh(inventory.filter(row => row.name !== reached));
            check(launcher.cursor === 0, "a row that left did not go back to the first one");

            // A Machine reached in the palette is not a clipboard target.
            open("");
            for (const code of [Qt.Key_D, Qt.Key_E, Qt.Key_V]) key(code);
            while (chosen() !== "dev-desk" && launcher.cursor < launcher.selectable.length - 1) key(Qt.Key_Down);
            check(chosen() === "dev-desk", "the search does not reach the Machine");
            sharedSurfaces.openLauncher("", "clipboard");
            keyEvents.wait(20);
            check(launcher.clipboardMode && chosen() === "" && launcher.selectable.length === 3,
                  "the palette's row became the clipboard target");
            key(Qt.Key_Return);
            check(sent.length === 0, "Enter sent to the row the palette had reached");
            key(Qt.Key_Down);
            sharedSurfaces.openLauncher("", "keys");
            keyEvents.wait(20);
            check(launcher.keysMode && launcher.cursor === 0, "the key sheet does not start on its first row");
"""

# What a word must lead to: the workspace and its page.
POWER, AUDIO, LOOKS = "controls/session", "controls/audio", "controls/appearance"
WORDS = {"stop": POWER, "off": POWER, "shut down": POWER, "reboot": POWER, "suspend": POWER,
         "log out": POWER, "power off": POWER, "shut off": POWER, "wifi": AUDIO, "internet": AUDIO, "sound": AUDIO,
         "volume": AUDIO, "microphone": AUDIO, "theme": LOOKS, "wallpaper": LOOKS, "keyboard": LOOKS}

PALETTE = EVENTS + """
            function type(text) {
                open("");
                for (const letter of text) keyEvents.keyClick(letter);
                keyEvents.wait(20);
                check(launcher.query === text, "the field did not take the word");
            }
            function names(kind) {
                return launcher.results.filter(row => row.kind === kind).map(
                    row => kind === "machine" ? row.machine.name : row.entry.title).join(",");
            }
            // One attached network, the one of its provenance, unless `facts` says otherwise.
            function machine(name, network, state, facts) {
                return Object.assign({}, inventory[0],
                    {name: name, provenance: network, network: network, networks: [network], state: state}, facts || {});
            }
            function marker(name) {
                const found = nodes(rowOf(name), item => item.tone !== undefined && item.known !== undefined
                                    && item.visible);
                return found.length === 1 ? found[0] : {identity: "none", known: null, tone: "transparent"};
            }
            // Every text a row draws, left to right.
            function said(row) {
                return nodes(row, item => item.visible && item.text !== undefined && String(item.text) !== ""
                                  && item.grid === undefined)
                    .sort((a, b) => a.mapToItem(row, 0, 0).x - b.mapToItem(row, 0, 0).x)
                    .map(item => String(item.text)).join("|");
            }
"""

SEARCH = PALETTE + """
            // The Machine dev is first, and Enter opens its pane.
            const plain = inventory.slice();
            inventory.splice(0, inventory.length,
                machine("xdev", "lab", "running"), machine("my-dev", "lab", "running"),
                machine("web", "dev", "running"), machine("devbox", "lab", "paused"),
                machine("dev", "dev", "shut off"),
                machine("odd", "unclassified", "unknown", {network: null, networks: null}),
                machine("planned", "unclassified", "not-created", {network: "dev", networks: ["dev"],
                                                                   network_source: "declared"}),
                machine("split", "unclassified", "configuration-drift", {network: "dev", networks: ["dev", "lab"]}),
                machine("bare", "clean", "running", {network: null, networks: []}));
            type("dev");
            check(chosen() === "dev" && highlighted() === "dev", "typing dev does not put the Machine dev first");
            check(names("machine") === "dev,devbox,my-dev,xdev,web,planned,split",
                  "the Machines are not in the order of their match: " + names("machine"));
            // The rows that follow may be missing: report this, not the error.
            if (window.firstFailure >= 0) { Qt.exit(@@BASE@@ + window.firstFailure); return; }
            check(names("destination") === "USB devices", "dev does not find the USB devices");
            check(launcher.results.map(row => row.kind).join(",")
                  === "section," + "machine,".repeat(7) + "section,destination",
                  "the Machines are not before the pages");
            // Its row: marker, name, network and state, in words.
            check(said(rowOf("dev")) === "dev|Dev|off|open", "the row of a Machine says " + said(rowOf("dev")));
            check(said(rowOf("web")) === "web|Dev|on|open", "the row of a running Machine says " + said(rowOf("web")));
            check(said(rowOf("devbox")) === "devbox|Offline|Paused|open",
                  "a paused Machine is said to be on or off: " + said(rowOf("devbox")));
            for (const [name, identity] of [["dev", "dev"], ["devbox", "lab"]])
                check(marker(name).identity === identity && marker(name).known === true
                      && Qt.colorEqual(marker(name).tone, sharedTheme.provenanceColor(identity))
                      && marker(name).mapToItem(rowOf(name), 0, 0).x
                         < nodes(rowOf(name), item => item.text === name)[0].mapToItem(rowOf(name), 0, 0).x,
                      "the row of a Machine does not start with the marker of its network");
            check(nodes(rowOf("dev"), item => item.Accessible.name === "dev, network Dev, off").length === 1,
                  "the row of a Machine is not read aloud with its network and state");
            // Attached networks are facts, provenance is a judgement: a Machine
            // may have the first without the second, and its marker stays neutral.
            check(said(rowOf("planned")) === "planned|declared Dev|Unclassified|Not created|open",
                  "a declared network is not said to be declared: " + said(rowOf("planned")));
            check(said(rowOf("split")) === "split|Dev, Offline|Unclassified|Configuration drift|open",
                  "the attached networks of an unclassified Machine are not said: " + said(rowOf("split")));
            for (const name of ["planned", "split"])
                check(marker(name).known === false && Qt.colorEqual(marker(name).tone, sharedTheme.textSecondary)
                      && nodes(rowOf(name), item => String(item.text).endsWith("Dev") || String(item.text) === "Dev, Offline")
                          .every(item => Qt.colorEqual(item.color, sharedTheme.textSecondary)),
                      "an attached network gave an unclassified Machine a colour");
            check(nodes(rowOf("split"), item => item.Accessible.name
                        === "split, network Dev, Offline, Unclassified, Configuration drift").length === 1,
                  "the attached networks of an unclassified Machine are not read aloud");
            const before = sharedActions.invoked.length + sharedActions.launched.length;
            key(Qt.Key_Return);
            check(!launcher.open && sharedSurfaces.workspaceOpen && sharedSurfaces.workspaceView === "machines"
                  && sharedSurfaces.selectedMachineId === "dev", "Enter on dev did not open the pane of the Machine");
            check(sharedActions.invoked.length + sharedActions.launched.length === before && sent.length === 0,
                  "Enter on a Machine ran something");
            type("odd");
            check(said(rowOf("odd")) === "odd|unknown network|Unclassified|State unknown|open",
                  "a state nobody read is said to be on or off: " + said(rowOf("odd")));
            for (const state of ["unknown", "configuration-drift", "runtime-unavailable"]) {
                refresh(inventory.map(row => row.name === "odd" ? Object.assign({}, row, {state: state}) : row));
                check(nodes(rowOf("odd"), item => item.visible && item.truncated === true).length === 0,
                      "a row cuts the words of what nobody could read");
            }
            type("bare");
            check(said(rowOf("bare")) === "bare|no network|Trusted|on|open",
                  "a Machine with no network is said to have one: " + said(rowOf("bare")));
            // By the name on the row and by the id.
            for (const word of ["lab", "offline"]) {
                type(word);
                check(names("machine") === "xdev,my-dev,devbox,split", "an attached network does not find its Machines: "
                      + names("machine"));
            }
            for (const word of ["clean", "trusted"]) {
                type(word);
                check(names("machine") === "bare", "a provenance the row says does not find its Machine");
            }
            // However many the networks are, the rest of the row stays whole.
            inventory.push(machine("many", "unclassified", "configuration-drift",
                {networks: ["first-network", "second-network", "third-network", "fourth-network"]}));
            type("many");
            const spots = nodes(rowOf("many"), item => item.visible && item.font !== undefined && item.width > 0
                                && String(item.text || "") !== "")
                .map(item => ({text: String(item.text), from: item.mapToItem(rowOf("many"), 0, 0).x,
                               to: item.mapToItem(rowOf("many"), item.width, 0).x, cut: item.truncated}))
                .sort((a, b) => a.from - b.from);
            check(spots.length === 5 && spots.every((spot, index) => index === 0 || spot.from >= spots[index - 1].to)
                  && spots.filter(spot => spot.cut).length === 1 && spots[1].cut,
                  "a long list of networks covers or cuts the rest of the row");
            inventory.pop();
            // A state is found by its word, and not by letters inside it.
            type("paused");
            check(names("machine") === "devbox", "a state typed in full does not find its Machines");
            type("in");
            check(names("machine") === "", "letters inside a state put its Machines first: " + names("machine"));
            // What a page is called comes before what else it answers to.
            check(chosen() === "Input and appearance" && names("destination")
                  === "Input and appearance,Machines,Audio and network,Control Center",
                  "another word for a page stands before a name: " + names("destination"));
            type("wo");
            check(names("destination") === "Workbench,Audio and network,Control Center",
                  "another word for a page stands before a name: " + names("destination"));
            const catalogue = sharedActions.applications;
            sharedActions.applications = [{id: "files", name: "Zed"}, {id: "nemo", name: "My files"}];
            type("files");
            check(names("application") === "My files,Zed", "the id of an application stands before a name");
            sharedActions.applications = catalogue;

            // No Machine has that name or network: usb and dev find the page.
            inventory.splice(0, inventory.length, machine("web", "lab", "running"));
            for (const word of ["usb", "dev"]) {
                type(word);
                check(chosen() === "USB devices", word + " does not find the USB devices");
            }
            type("volume up");
            check(names("command") === "Volume up", "a command is no longer found by its name");
            type("lock");
            check(chosen() === "Control Center" && names("command") === "Lock the screen",
                  "lock no longer finds the page and the command");

            // Nothing: one plain sentence.
            type("zzz");
            check(launcher.results.length === 0 && visibleText(launcher, "Nothing found"),
                  "a search with no result does not say Nothing found");
            check(nodes(launcher, item => String(item.text || "").indexOf("No destination") >= 0).length === 0,
                  "a search with no result still lists what there is not");

            // The empty search: pages and commands, as they were.
            open("");
            check(names("destination") === "Machines,Control Center,Diagnostics,Workbench,USB devices,Isolation and GPU"
                  && names("command") === launcher.commands.map(entry => entry.title).join(",")
                  && names("machine") === "" && names("application") === "",
                  "the empty search changed: " + names("destination"));
            const hints = {"Machines": "Open, start and stop your Machines",
                           "Control Center": "Settings of this computer, lock, power off",
                           "Diagnostics": "Is everything working?",
                           "Workbench": "Make images for new Machines",
                           "Isolation and GPU": "Who has the graphics card"};
            for (const title in hints) {
                const row = rowsDrawn().find(item => item.entry.title === title);
                check(row && said(row) === title + "|" + hints[title],
                      "the row of a page says " + (row ? said(row) : "nothing"));
            }
            inventory.splice(0, inventory.length, ...plain,
                machine("dev", "dev", "shut off"), machine("devbox", "lab", "running"));
            type("dev");
"""

LEADS = PALETTE + """
            // Machines, running and stopped, and applications of every such
            // name: none of them may answer for a word that leads to a page.
            const words = @@WORDS@@;
            inventory.push(machine("wifi", "lab", "running"), machine("sound-lab", "lab", "shut off"));
            sharedActions.applications = Object.keys(words).map(
                (word, index) => ({id: "app-" + index, name: word}));
            for (const word in words) {
                type(word);
                const rows = launcher.results.filter(row => row.kind !== "section");
                check(rows.length > 0 && rows[0].kind === "destination"
                      && rows[0].entry.workspace + "/" + rows[0].entry.page === words[word],
                      word + " does not lead to its page");
                check(rows.every(row => row.kind === "destination"), word + " lists something that is not a page");
                key(Qt.Key_Return);
                check(sharedSurfaces.workspaceOpen
                      && sharedSurfaces.workspaceView + "/" + sharedSurfaces.subpage === words[word],
                      "Enter on " + word + " opened " + sharedSurfaces.workspaceView + "/" + sharedSurfaces.subpage);
                check(sharedActions.invoked.length === 0 && sharedActions.launched.length === 0
                      && sent.length === 0 && sharedSurfaces.confirmation === null, word + " ran something");
                // An open workspace would be brought forward by the next word.
                sharedSurfaces.closeWorkspace();
            }
            // Before the word is complete, and past it, the Machines are found.
            for (const [part, name] of [["of", "off-desk"], ["off-", "off-desk"], ["wif", "wifi"], ["sound-", "sound-lab"]]) {
                type(part);
                check(chosen() === name, part + " does not find the Machine " + name);
            }
            type("off-desk");
            key(Qt.Key_Return);
            check(sharedSurfaces.workspaceView === "machines" && sharedSurfaces.selectedMachineId === "off-desk",
                  "a Machine whose name starts with a word for a page cannot be opened");
            sharedSurfaces.closeWorkspace();
            type("shut");
            check(chosen() === "Control Center" && names("machine") === "",
                  "the stopped Machines stand before the power controls");
            // The shell has no page that explains the emergency stop.
            type("emergency");
            check(launcher.results.length === 0, "emergency leads somewhere that does not explain it");
            type("shut down");
"""


def desks() -> list[dict]:
    rows = [dict(runtime.MACHINE_TEMPLATE, name=name, provenance=network, network=network, networks=[network])
            for name, network in DESKS]
    return rows + [dict(rows[0], name="off-desk", state="shut off")]


def with_events(source: str) -> str:
    """Give a scene the object that sends real key and pointer events."""
    for old, new in (("import QtQuick.Window\n", "import QtQuick.Window\nimport QtTest\n"),
                     ("    Tokens { id: sharedTokens }\n",
                      "    TestCase { id: keyEvents; when: false }\n    Tokens { id: sharedTokens }\n")):
        if source.count(old) != 1:
            raise SystemExit(f"Clipboard shell contract: the scene has no single {old.strip()!r}")
        source = source.replace(old, new)
    return source


def static_checks() -> None:
    launcher = (QML / "LauncherSurface.qml").read_text(encoding="utf-8")
    surfaces = (QML / "ShellSurfaces.qml").read_text(encoding="utf-8")
    hyprland = (ROOT / "roles/host_desktop_hyprland/templates/hyprland.lua.j2").read_text(encoding="utf-8")
    ipc = (QML / "ShellIpc.qml").read_text(encoding="utf-8")
    for text, needle, message in (
        (launcher, "launcher.shellSurfaces.requestClipboardSend(", "the launcher no longer requests one send"),
        (surfaces, "signal clipboardSendRequested(string machine)", "the surfaces lost the send request"),
        (ipc, 'ipc.shellSurfaces.openLauncher("", "clipboard")', "the IPC no longer opens clipboard mode"),
        (hyprland, 'main_mod .. " + SHIFT + V",\n    hl.dsp.exec_cmd(\n        '
                   '"/usr/bin/qs -c hyperlab ipc call launcher clipboard"', "SUPER + SHIFT + V is not the clipboard key"),
    ):
        if needle not in text:
            raise SystemExit(f"Clipboard shell contract: {message}")
    for name in ("LauncherSurface.qml", "ShellSurfaces.qml", "OsdSurface.qml"):
        source = (QML / name).read_text(encoding="utf-8")
        if "Quickshell.Io" in source or "wl-paste" in source or "Process {" in source:
            raise SystemExit(f"Clipboard shell contract: {name} gained a transport")


def main() -> int:
    static_checks()
    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    if not runner:
        if os.environ.get("HYPERLAB_REQUIRE_QML_RUNTIME") == "1":
            raise SystemExit("Clipboard shell contract: Qt 6 qmlscene is required")
        print("Clipboard shell contract: SKIPPED (Qt 6 qmlscene is not installed on this host)")
        return 0
    if runtime.OUT:
        Path(runtime.OUT).mkdir(parents=True, exist_ok=True)
    directory = runtime.stage()
    try:
        for name, rows, body in (
            ("clipboard-pick", runtime.machines(8), PICK),
            ("clipboard-refused", runtime.machines(8), REFUSED),
            ("clipboard-choice", desks(), CHOICE),
            ("clipboard-changed", desks(), CHANGED),
            ("clipboard-pointer", desks(), POINTER),
            ("clipboard-window", desks(), WINDOW),
            ("clipboard-notice", desks(), NOTICE),
            ("launcher-choice", desks(), ORDINARY),
            ("launcher-search", desks(), SEARCH.replace("@@BASE@@", str(runtime.FAILURE_BASE))),
            ("launcher-words", desks(), LEADS.replace("@@WORDS@@", json.dumps(WORDS))),
        ):
            out = str(Path(runtime.OUT) / f"{name}.png") if runtime.OUT else ""
            source, messages = runtime.scenario_source(1920, 1080, rows, body, out=out)
            runtime.run(runner, directory, name, with_events(source), messages)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    print("HyperLab clipboard shell contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
