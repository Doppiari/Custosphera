#!/usr/bin/env python3
"""The answer to an operation is read beside the row that asked for it.

The Machine pane is one scrolled list, and its Activity section is the last of
it: the answer to Shut down stood hundreds of pixels under the window. The pane
now also shows the latest answer for the selected Machine in a strip fixed at
its bottom, which takes its height from the list.

The real pane runs in the harness of the runtime contract, at three window
sizes side by side. Each row is clicked with a pointer event and the answer is
recorded as shell.qml records it:

  1. the headline, its time and the pressed row are whole inside the pane;
  2. so they are when the row was at the lowest place where it is whole, also
     after the answer grew to two lines of detail; a list the user scrolled
     away from the row is not pulled back;
  3. the next phase of the operation replaces the text in the same strip;
  4. a refusal of 1200 characters takes two lines there and is whole in
     Activity;
  5. scrolled to the end, the last text of the list ends above the strip;
  6. another Machine without an operation has no strip and a list as high as
     the pane; private diagnostics never make one, and a row pressed on one
     Machine does not move the list of another.

`--renders DIR` keeps a 1920x1080 capture of the pane after Shut down.
What this does not prove: the transport, whose phases are given by hand, and
how the strip reads on a real display.
"""

from __future__ import annotations

import argparse
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import host_quickshell_runtime_contract as runtime

SIZES = ((1920, 1080), (1280, 720), (945, 1037))
VERBS = ("start", "shutdown", "reboot", "restart-capture", "console", "ssh",
         "looking-glass", "verify-existing", "close-access", "force-stop", "diagnostics")
ROWS = {
    "machine-power-start": "start",
    "machine-power-shutdown": "shutdown",
    "machine-power-reboot": "reboot",
    "machine-stream-restart-capture": "restart-capture",
}
REFUSAL = ("the host refused this request and explains why at length; " * 30)[:1199] + "."

SETUP = r"""
            const rows = @@ROWS@@, refusal = @@REFUSAL@@;
            sharedTokens.reducedMotion = true;
            sharedMachineActions.streamAnswer = { phase: "stream-health", machine: "dev-desk",
                health: { machine: "dev-desk", health: "ok", agent: "yes", sender: "running",
                          stream: "streaming", log_age_seconds: 4, no_frame_seconds: null,
                          observed_at: "2026-10-05T19:00:00+00:00" } };
            sharedSurfaces.openWorkspace("machines");
            sharedSurfaces.selectMachine("dev-desk", 1);
            pointer.wait(100);
            const header = find(workspaceSurface, "machine-context-header");
            let list = header, pane = null;
            while (list && !(list instanceof Flickable)) list = list.parent;
            pane = list ? list.parent : null;
            function nodes(item, wanted) {
                let found = wanted(item) ? [item] : [];
                for (const child of item.children) found = found.concat(nodes(child, wanted));
                return found;
            }
            function shown(item) {
                for (let node = item; node; node = node.parent) if (!node.visible) return false;
                return item !== null;
            }
            // Whole on the screen: inside the pane, the window and every
            // ancestor that cuts what leaves it.
            function whole(item) {
                if (!shown(item) || item.width <= 0 || item.height <= 0) return false;
                for (let node = item.parent; node; node = node.parent) {
                    if (!node.clip && node !== pane && node.parent) continue;
                    const at = item.mapToItem(node, 0, 0);
                    if (at.x < -0.5 || at.y < -0.5 || at.x + item.width > node.width + 0.5
                        || at.y + item.height > node.height + 0.5) return false;
                }
                return true;
            }
            const strip = () => find(pane, "machine-answer-strip");
            const part = name => strip() ? find(strip(), name) : null;
            const top = item => item.mapToItem(pane, 0, 0).y;
            const bottom = item => top(item) + item.height;
            // The answer itself, and nothing of it over the row.
            function answered(row, words) {
                const headline = part("feedback-headline");
                return headline !== null && headline.text === words && whole(headline) && !headline.truncated
                    && whole(part("feedback-time")) && whole(row) && bottom(row) <= top(strip()) + 0.5;
            }
            // As shell.qml records what the action layer reports.
            function record(verb, machine, phase, detail) {
                sharedState.recordOperation({ "id": "machine:" + machine + ":" + verb, "kind": "machine",
                    "label": sharedMachineActions.labelFor(verb), "target": machine,
                    "phase": phase, "detail": detail });
                pointer.wait(60);
            }
            function forget() { sharedState.operations = []; pointer.wait(60); }
            // The row whole in the list: at its middle, or as low as it goes.
            function place(row, low) {
                const y = row.mapToItem(list.contentItem, 0, 0).y;
                const wanted = low ? y + row.height - list.height : y + row.height / 2 - list.height / 2;
                list.contentY = Math.round(Math.max(0, Math.min(list.contentHeight - list.height, wanted)));
                pointer.wait(20);
            }
            function press(row, verb) {
                const before = sharedMachineActions.operations.length;
                pointer.mouseClick(row, row.width / 2, row.height / 2);
                return sharedMachineActions.operations.length === before + 1
                    && sharedMachineActions.operations[before] === verb + ":dev-desk";
            }
            check(pane !== null && pane.width > 0 && list.height > 0, "the Machine pane is not on the screen");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
"""

CHECKS = SETUP + r"""
            let lowest = 0;
            for (const name of Object.keys(rows)) {
                const verb = rows[name], row = find(pane, name), label = sharedMachineActions.labelFor(verb);
                check(row !== null && row.actionable, "the row is not offered: " + name);
                if (window.firstFailure >= 0) break;

                // Contracts 1 and 3.
                forget();
                check(!strip() || !shown(strip()), "a strip without an answer");
                place(row, false);
                check(whole(row) && press(row, verb), "contract 1: a click on the row did not ask");
                record(verb, "dev-desk", "requested", "");
                check(answered(row, label + " requested for dev-desk"),
                      "contract 1: the answer or the pressed row is not whole on the screen");
                if (window.firstFailure >= 0) break;
                const first = part("feedback-headline");
                record(verb, "dev-desk", "running", "step one");
                record(verb, "dev-desk", "completed", "it is done");
                check(answered(row, label + " completed on dev-desk") && part("feedback-headline") === first
                      && part("feedback-detail").text === "it is done",
                      "contract 3: the next phase did not replace the answer in the strip");

                // Contract 2.
                forget();
                place(row, true);
                if (Math.abs(bottom(row) - pane.height) < 1) lowest += 1;
                check(whole(row) && press(row, verb), "contract 2: a click on the lowest row did not ask");
                record(verb, "dev-desk", "requested", "");
                check(answered(row, label + " requested for dev-desk"),
                      "contract 2: the strip covers the pressed row");
                record(verb, "dev-desk", "refused", refusal);
                check(answered(row, label + " refused for dev-desk"),
                      "contract 2: the longer answer covers the pressed row");
            }
            // In a taller window the rows already stand above the strip with the
            // list at its top, and cannot be brought lower.
            check(window.height > 720 || lowest === Object.keys(rows).length,
                  "contract 2: a row was not at the bottom of the pane, so nothing was tried");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }

            // Contract 4, on the refusal the last row left.
            const detail = part("feedback-detail");
            check(refusal.length === 1200 && detail.text === refusal && whole(detail)
                  && detail.lineCount === 2 && detail.truncated,
                  "contract 4: a long refusal does not take two lines in the strip");
            const activity = nodes(list.contentItem, item => item.objectName === "feedback-detail" && shown(item));
            check(activity.length === 1 && activity[0].text === refusal && !activity[0].truncated
                  && activity[0].lineCount > 2 && activity[0].height >= activity[0].contentHeight,
                  "contract 4: Activity does not hold the whole refusal");

            // Contract 5.
            list.contentY = list.contentHeight - list.height;
            pointer.wait(20);
            const texts = nodes(list.contentItem, item => item.text !== undefined && item.contentWidth !== undefined
                                                          && String(item.text).length > 0 && shown(item));
            const last = texts.reduce((low, item) => bottom(item) > bottom(low) ? item : low);
            check(whole(last) && bottom(last) <= top(strip()), "contract 5: the strip covers the end of the list");
            check(Math.abs(bottom(strip()) - pane.height) < 0.5 && Math.abs(list.height - top(strip())) < 0.5,
                  "contract 5: the strip does not take its height from the list");

            // Scrolled away from the row, the list stays where the user put it.
            const start = find(pane, "machine-power-start");
            forget();
            place(start, true);
            check(press(start, "start"), "a click on Start did not ask");
            list.contentY = list.contentHeight - list.height;
            pointer.wait(20);
            const kept = list.contentY, left = bottom(start) <= 0;
            // A taller window shows Start and the end of the list together.
            check(left || window.height > 720, "the end of the list still shows Start");
            record("start", "dev-desk", "requested", "");
            check(!left || list.contentY === kept, "the answer pulled the list back to a row the user had left");

            // Contract 6.
            sharedSurfaces.selectMachine("service-db", 1);
            pointer.wait(100);
            check(pane.identifier === "service-db" && (!strip() || !shown(strip())) && list.height === pane.height,
                  "contract 6: a Machine without an operation shows the answer of another");
            check(sharedMachineActions.collectDiagnostics("service-db"), "diagnostics did not start");
            sharedMachineActions.finishDiagnostics("", 1, "the collection failed");
            pointer.wait(60);
            check(sharedState.diagnosticsFor("service-db").state === "failed" && (!strip() || !shown(strip()))
                  && list.height === pane.height, "contract 6: private diagnostics reached the strip");
            sharedSurfaces.selectMachine("dev-desk", 1);
            pointer.wait(60);
            forget();
            place(start, true);
            check(press(start, "start"), "a second click on Start did not ask");
            sharedSurfaces.selectMachine("service-db", 1);
            pointer.wait(100);
            place(start, true);
            const still = list.contentY;
            record("start", "service-db", "requested", "");
            check(shown(strip()) && list.contentY === still,
                  "contract 6: a row pressed on another Machine moved the list");
"""

CAPTURE = SETUP + r"""
            const row = find(pane, "machine-power-shutdown");
            place(row, false);
            check(press(row, "shutdown"), "a click on Shut down did not ask");
            record("shutdown", "dev-desk", "requested", "");
"""


def inventory() -> list[dict]:
    return [dict(runtime.MACHINE_TEMPLATE, name=name, provenance=domain)
            for name, domain in (("dev-desk", "dev"), ("service-db", "services"))]


def play(name: str, size: tuple[int, int], body: str, out: str = "") -> None:
    """Run one scenario in its own copy of the shell."""
    offered = json.dumps({verb: {"available": True, "reason": ""} for verb in VERBS})
    body = body.replace("@@ROWS@@", json.dumps(ROWS)).replace("@@REFUSAL@@", json.dumps(REFUSAL))
    source, messages = runtime.scenario_source(*size, inventory(), body, capability_verbs=offered, out=out)
    source = source.replace("import QtQuick.Window", "import QtQuick.Window\nimport QtTest", 1)
    source = source.replace("ShellState { id: sharedState }",
                            "ShellState { id: sharedState }\n    TestCase { id: pointer; when: false }", 1)
    runner = shutil.which("qmlscene6") or shutil.which("qmlscene")
    if runner is None:
        raise SystemExit("Machine pane answer contract: a Qt QML runner is required")
    directory = runtime.stage()
    try:
        runtime.run(runner, directory, name, source, messages)
    finally:
        shutil.rmtree(directory)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--renders", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(len(SIZES)) as pool:
        runs = [pool.submit(play, f"machine-pane-answer-{size[0]}x{size[1]}", size, CHECKS) for size in SIZES]
        for run in runs:
            run.result()
    if args.renders:
        args.renders.mkdir(parents=True, exist_ok=True)
        play("machine-pane-answer-render", (1920, 1080), CAPTURE,
             str(args.renders.resolve() / "machine-pane-after-shut-down-1920x1080.png"))
    print("Machine pane answer contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
