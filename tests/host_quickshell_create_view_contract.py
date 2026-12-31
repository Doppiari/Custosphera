#!/usr/bin/env python3
"""Execute the shell's Create view offscreen against a real creation plan (ADR 0017).

The plan is produced by the real hyperlabctl factory code over the checked-in
Templates and images, wrapped the way the bridge relays it, and validated by
the real ShellState. The view's request goes to a recording transport fixture.
With HYPERLAB_RENDER_OUT=<dir> every scenario saves a capture.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

import host_quickshell_runtime_contract as runtime

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.machine_provision import creation_plan  # noqa: E402

VIEW = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab/CreateMachineView.qml"


def real_plan(*, readable: bool = True) -> dict:
    blob = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))).decode()
    with tempfile.TemporaryDirectory() as temporary:
        home = Path(temporary)
        (home / ".ssh").mkdir()
        (home / ".ssh/hyperlab_ed25519.pub").write_text(f"ssh-ed25519 {blob} fixture\n")
        if readable:
            plan = creation_plan(ROOT, home=home, cpu_count=8)
        else:
            # A refused read, also when the check runs as root.
            with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")):
                plan = creation_plan(ROOT, home=home, cpu_count=8)
    return {"phase": "create-plan", "plan": plan}


OPEN = """
            sharedMachineActions.createPlanAnswer = @@PLAN@@;
            sharedSurfaces.openWorkspace("machines");
            const opener = window.find(workspaceSurface, "newMachine");
            check(opener !== null && opener.visible, "Machines has no New Machine control");
            opener.activated();
            check(sharedState.createPlan.state === "ok",
                  "the real creation plan was rejected by ShellState");
"""

SERVER = OPEN + """
            const chosen = @@PLAN@@.plan.templates.filter(
                entry => (window.find(workspaceSurface, "createTemplate-" + entry.id) || {}).selected === true);
            check(chosen.length === 1 && chosen[0].id === "server-arch",
                  "New Machine does not open on the first server without the GPU");
            check(window.find(workspaceSurface, "createName").visible
                  && window.find(workspaceSurface, "createNetwork-" + chosen[0].default_network).selected
                  && window.find(workspaceSurface, "createLifecycle-" + chosen[0].default_lifecycle).selected
                  && window.find(workspaceSurface, "createProfile-" + chosen[0].default_resource_profile).selected
                  && !window.find(workspaceSurface, "createSubmit").enabled,
                  "the Template chosen on opening has not its own defaults, or could be sent without a name");
            check(sharedState.createProblem({template: ""}) === "Choose a Template",
                  "a request without a Template was not explained");
            const arch = window.find(workspaceSurface, "createTemplate-server-arch");
            check(arch !== null && arch.enabled, "server-arch is not offered");
            arch.activated();
            const name = window.find(workspaceSurface, "createName");
            check(name !== null && name.visible, "choosing a Template did not show the form");
            check(window.find(workspaceSurface, "createNetwork-services") !== null
                  && window.find(workspaceSurface, "createNetwork-clean") === null,
                  "the networks are not the Template's allowlist");
            const submit = window.find(workspaceSurface, "createSubmit");
            check(!submit.enabled, "an empty name could be submitted");
            name.text = "fixture-000";
            check(!submit.enabled && window.find(workspaceSurface, "createProblem").text.indexOf("already exists") >= 0,
                  "an existing Machine name was accepted");
            name.text = "srv-arch-02";
            check(submit.enabled, "a valid server request was not allowed: "
                  + window.find(workspaceSurface, "createProblem").text);
            window.find(workspaceSurface, "createNetwork-services").activated();
            submit.activated();
            check(sharedMachineActions.created.length === 1
                  && JSON.stringify(sharedMachineActions.created[0])
                     === JSON.stringify(["server-arch", "srv-arch-02", "permanent", "services", "balanced"]),
                  "the bridge got a different request: "
                  + JSON.stringify(sharedMachineActions.created));
            check(window.find(workspaceSurface, "createKey").text.indexOf("SHA256:") >= 0,
                  "the guest key fingerprint is not shown");
            check(window.find(workspaceSurface, "createProblem").text.indexOf("Recording srv-arch-02") >= 0,
                  "a pending request is not shown as pending");
"""

CUSTOM = OPEN + """
            window.find(workspaceSurface, "createTemplate-server-fedora").activated();
            window.find(workspaceSurface, "createName").text = "srv-fed-02";
            check(window.find(workspaceSurface, "createLifecycle-permanent").selected,
                  "a server does not start as permanent, its Template default");
            window.find(workspaceSurface, "createLifecycle-disposable").activated();
            window.find(workspaceSurface, "createProfile-custom").activated();
            const memory = window.find(workspaceSurface, "createMemory");
            const vcpus = window.find(workspaceSurface, "createVcpus");
            const disk = window.find(workspaceSurface, "createDisk");
            check(memory.visible && memory.text === "2048" && disk.text === "5",
                  "custom fields do not start at the image limits");
            memory.text = "1024";
            check(window.find(workspaceSurface, "createProblem").text === "Memory must be at least 2048 MB",
                  "a memory below the image floor was not explained");
            memory.text = "4096";
            vcpus.text = "9";
            check(window.find(workspaceSurface, "createProblem").text === "vCPUs must be between 1 and 8",
                  "more vCPUs than the host has were allowed");
            vcpus.text = "2";
            disk.text = "4";
            check(window.find(workspaceSurface, "createProblem").text.indexOf("at least 5 GiB") >= 0,
                  "a disk smaller than the sealed image was allowed");
            disk.text = "24";
            check(window.find(workspaceSurface, "createSubmit").enabled, "a valid custom request was refused");
            window.find(workspaceSurface, "createSubmit").activated();
            check(JSON.stringify(sharedMachineActions.created[0])
                  === JSON.stringify(["server-fedora", "srv-fed-02", "disposable", "dev", "custom", "4096", "2", "24"]),
                  "custom values reached the bridge differently: "
                  + JSON.stringify(sharedMachineActions.created));
            // A refusal from the bridge is shown as its own reason.
            sharedMachineActions.createPhase = "refused";
            sharedMachineActions.createDetail = "the Template does not allow that network";
            check(window.find(workspaceSurface, "createProblem").text === "the Template does not allow that network",
                  "a bridge refusal was not shown");
"""

WORKSTATION = OPEN + """
            const work = window.find(workspaceSurface, "createTemplate-workstation-dev");
            check(work !== null && work.enabled, "workstation-dev is not offered");
            work.activated();
            window.find(workspaceSurface, "createName").text = "dev-02";
            check(window.find(workspaceSurface, "createLifecycle-disposable") === null,
                  "a workstation offered a disposable Machine (ADR 0018)");
            check(window.find(workspaceSurface, "createProfile-performance") !== null
                  && window.find(workspaceSurface, "createProfile-minimum") === null,
                  "the resource profiles are not the Template's");
            check(window.find(workspaceSurface, "createSubmit").enabled, "a workstation request was refused");
"""

# Whether these words are drawn whole somewhere in an item.
SHOWS = """
            // As it reaches the screen: every item above it dims it too.
            function drawn(item) { return item ? item.opacity * drawn(item.parent) : 1; }
            function shows(item, words) {
                if (!item || item.visible === false) return false;
                if (item.text === words)
                    return !item.truncated && item.contentWidth <= item.width + 0.5
                        && item.color.a > 0.5 && drawn(item) >= 0.5;
                return Array.from(item.children || []).some(child => shows(child, words));
            }
"""

# The real plan's own words: what every blocked Template must show.
BLOCKED = OPEN + SHOWS + """
            function top(item) { return item.mapToItem(null, 0, 0).y; }
            // Positions and wrapped lines are read once the layout has settled.
            settleTimer.callback = function() {
                const plan = @@PLAN@@.plan.templates;
                const card = entry => window.find(workspaceSurface, "createTemplate-" + entry.id);
                const ready = plan.filter(entry => entry.creatable);
                const blocked = plan.filter(entry => !entry.creatable);
                const done = () => Qt.exit(window.firstFailure < 0 ? 0 : @@BASE@@ + window.firstFailure);
                check(ready.length > 0 && blocked.length > 0,
                      "the plan has not both ready and blocked Templates");
                const problem = window.find(workspaceSurface, "createProblem").text;
                check(problem.startsWith("The name needs"), "New Machine opens on something else than a name to give");
                check(shows(workspaceSurface, "Each ready Template pins one sealed image and what a Machine may be."),
                      "the page says of the blocked Templates that their image is sealed");

                const heading = window.find(workspaceSurface, "createBlockedHeading");
                check(heading !== null && heading.visible && heading.label === "Not available yet",
                      "the blocked Templates have no heading of their own");
                check(plan.every(entry => card(entry) !== null), "a Template of the plan is not listed");
                if (window.firstFailure >= 0) { done(); return; }
                for (const entry of ready)
                    check(card(entry).enabled && card(entry).opacity === 1
                          && top(card(entry)) + card(entry).height <= top(heading),
                          "a ready Template is not above the blocked ones");
                for (const entry of blocked) {
                    const item = card(entry);
                    check(item.visible && item.height > 0, "a blocked Template is not listed");
                    check(top(item) >= top(heading) + heading.height, "a blocked Template is not under its heading");
                    check(!item.enabled && drawn(item) < 1 && drawn(item) >= 0.5, "a blocked Template is not dimmed");
                    check(entry.blocked_reason.length > 0 && shows(item, entry.blocked_reason)
                          && item.Accessible.description === entry.blocked_reason,
                          "a blocked Template does not say what it waits for");
                    check(shows(item, "Server · SSH only · " + entry.os) === entry.id.startsWith("server-"),
                          "a blocked Template is called a server and is none, or the reverse");
                    // By pointer or keyboard, and also past the control itself.
                    item.activate();
                    item.activated();
                    check(!item.selected && !item.activeFocusOnTab
                          && card({id: "server-arch"}).selected
                          && window.find(workspaceSurface, "createProblem").text === problem
                          && !window.find(workspaceSurface, "createSubmit").enabled,
                          "a blocked Template could be selected");
                    check(sharedState.createArguments({template: entry.id, name: "srv-09", lifecycle: entry.default_lifecycle,
                              network: entry.default_network, profile: "balanced", memory: "", vcpus: "", disk: ""}) === null,
                          "a request for a blocked Template could be built");
                }

                // A chosen Template stays chosen when a blocked one is pressed.
                card(ready[0]).activated();
                window.find(workspaceSurface, "createName").text = "srv-09";
                check(card(ready[0]).selected && window.find(workspaceSurface, "createSubmit").enabled,
                      "a ready Template could not be chosen beside the blocked ones");
                card(blocked[0]).activated();
                check(card(ready[0]).selected && !card(blocked[0]).selected
                      && window.find(workspaceSurface, "createSubmit").enabled,
                      "pressing a blocked Template changed the chosen one");
                check(sharedMachineActions.created.length === 0, "a blocked Template reached the bridge");
                done();
            };
            settleTimer.restart();
            return;
"""

# The real plan of a host whose guest key cannot be read: nothing is ready.
NO_KEY = OPEN + SHOWS + """
            check(sharedState.createPlan.templates.length === @@PLAN@@.plan.templates.length
                  && sharedState.createPlan.templates.every(entry => !entry.creatable
                         && entry.blockedReason.startsWith("The guest key ~/")),
                  "a Template does not say that the guest key cannot be read");
            check(window.find(workspaceSurface, "createBlockedHeading").visible
                  && !window.find(workspaceSurface, "createReadyTemplates").visible,
                  "an empty list of ready Templates is still drawn");
            check(shows(window.find(workspaceSurface, "createTemplate-server-arch"), "Server · SSH only · Arch Linux"),
                  "a ready Template lost what it is because the guest key cannot be read");
            check(sharedState.createPlan.templates.every(
                      entry => !window.find(workspaceSurface, "createTemplate-" + entry.id).selected)
                  && window.find(workspaceSurface, "createProblem").text === "Choose a Template"
                  && !window.find(workspaceSurface, "createName").visible,
                  "New Machine opens on a Template that cannot be created");
            window.find(workspaceSurface, "createTemplate-server-arch").activated();
            check(!window.find(workspaceSurface, "createTemplate-server-arch").selected
                  && !window.find(workspaceSurface, "createSubmit").enabled,
                  "a Template without a guest key could be selected");
"""

ALL_READY = OPEN + """
            check(window.find(workspaceSurface, "createTemplate-server-arch").enabled
                  && !window.find(workspaceSurface, "createBlockedHeading").visible,
                  "the heading of the blocked Templates shows without any");
"""

# No server without the GPU: the first Template that can be created.
NO_SERVER = OPEN + """
            const first = @@PLAN@@.plan.templates.find(entry => entry.creatable);
            check(window.find(workspaceSurface, "createTemplate-" + first.id).selected,
                  "New Machine opens on nothing although a Template can be created");
"""

# The plan is read again: the operator's choice and words stay.
KEPT = OPEN + """
            window.find(workspaceSurface, "createTemplate-server-fedora").activated();
            window.find(workspaceSurface, "createNetwork-lab").activated();
            window.find(workspaceSurface, "createName").text = "srv-09";
            sharedMachineActions.requestCreatePlan();
            check(window.find(workspaceSurface, "createTemplate-server-fedora").selected
                  && !window.find(workspaceSurface, "createTemplate-server-arch").selected
                  && window.find(workspaceSurface, "createNetwork-lab").selected
                  && window.find(workspaceSurface, "createName").text === "srv-09",
                  "a new plan replaced what the operator had chosen");
"""

DISPATCH = SERVER + """
            sharedMachineActions.createPhase = "dispatched";
            check(sharedSurfaces.selectedMachineId === "srv-arch-02",
                  "a dispatched creation did not open the new Machine");
            check(window.find(workspaceSurface, "createName") === null,
                  "the Create view stayed open after provisioning started");
            check(window.find(workspaceSurface, "newMachine").visible, "Machines did not come back");
"""

UNAVAILABLE = """
            sharedMachineActions.createPlanAnswer = null;
            sharedSurfaces.openWorkspace("machines");
            window.find(workspaceSurface, "newMachine").activated();
            check(sharedState.createPlan.state === "unavailable",
                  "a bridge failure produced a plan");
            check(!window.find(workspaceSurface, "createSubmit").visible,
                  "a request could be submitted without a plan");
            window.find(workspaceSurface, "createBack").activated();
            check(window.find(workspaceSurface, "newMachine").visible, "Back did not return to Machines");
"""


def static_checks() -> None:
    source = VIEW.read_text(encoding="utf-8")
    for forbidden in ("Process", "Quickshell.Io", "password:", "echoMode", "TextInput.Password"):
        if forbidden in source:
            raise SystemExit(f"Create view contract: the view must not hold {forbidden!r}")
    if "createArguments(view.form)" not in source or "submitCreate(args)" not in source:
        raise SystemExit("Create view contract: the view no longer submits ShellState's arguments")


def main() -> int:
    static_checks()
    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    if not runner:
        if os.environ.get("HYPERLAB_REQUIRE_QML_RUNTIME") == "1":
            raise SystemExit("Create view contract: Qt 6 qmlscene is required")
        print("Create view contract: SKIPPED (Qt 6 qmlscene is not installed on this host)")
        return 0
    plan = real_plan()
    ready = {**plan, "plan": {**plan["plan"], "templates": [
        entry for entry in plan["plan"]["templates"] if entry["creatable"]]}}
    no_server = {**plan, "plan": {**plan["plan"], "templates": [
        entry for entry in plan["plan"]["templates"] if not entry["id"].startswith("server-")]}}
    out_dir = runtime.OUT
    if out_dir:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
    directory = runtime.stage()
    try:
        inventory = runtime.machines(6)
        cases = [
            ("create-server", 1920, 1080, SERVER, plan),
            ("create-custom", 1920, 1080, CUSTOM, plan),
            ("create-workstation", 1366, 768, WORKSTATION, plan),
            ("create-narrow", 800, 600, WORKSTATION, plan),
            ("create-blocked", 1920, 1080, BLOCKED, plan),
            ("create-blocked-narrow", 800, 600, BLOCKED, plan),
            ("create-no-key", 1920, 1080, NO_KEY, real_plan(readable=False)),
            ("create-all-ready", 1920, 1080, ALL_READY, ready),
            ("create-no-server", 1920, 1080, NO_SERVER, no_server),
            ("create-kept", 1920, 1080, KEPT, plan),
            ("create-dispatched", 1920, 1080, DISPATCH, plan),
            ("create-unavailable", 1920, 1080, UNAVAILABLE, plan),
        ]
        for name, width, height, body, answer in cases:
            out = str(Path(out_dir) / f"{name}.png") if out_dir else ""
            body = (body.replace("@@PLAN@@", json.dumps(answer))
                    .replace("@@BASE@@", str(runtime.FAILURE_BASE)))
            source, messages = runtime.scenario_source(width, height, inventory, body, out=out)
            runtime.run(runner, directory, name, source, messages)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    print("HyperLab Create view contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
