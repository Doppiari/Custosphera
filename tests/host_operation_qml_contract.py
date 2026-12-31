#!/usr/bin/env python3
"""Execute production operation tracking and dispatch gates with inert transport."""
import shutil

import host_quickshell_runtime_contract as runtime

BODY = r'''
            const state = lifecycle.trackerFixture;
            let refreshed = 0;
            let changes = [];
            state.refreshRequested.connect(() => { refreshed += 1; });
            state.changed.connect(record => { changes.push(record); });
            const one = "a".repeat(32), two = "b".repeat(32), three = "c".repeat(32),
                  four = "d".repeat(32), five = "e".repeat(32);
            const epoch = Date.now() / 1000;
            function payload(id, machine, phase, offset, rc, actionId) {
                return {schema: 1, operation_id: id, machine: machine,
                    action_id: actionId || "vm.managed-start", phase: phase,
                    unit: "hyperlab-operation-" + id,
                    created_at: epoch, updated_at: epoch + offset, rc: rc};
            }
            function phase(id) { return state.records.find(r => r.id === id).phase; }
            check(lifecycle.busyFor("one"), "undiscovered state allowed lifecycle");
            state.snapshot({schema: 1, operations: []});
            check(lifecycle.invoke("start", "one"), "initial request refused");
            check(!lifecycle.invoke("start", "one"), "double click dispatched twice");
            const dispatched = payload(one, "one", "dispatched", 0, null);
            lifecycle.applyOperationLine(JSON.stringify(dispatched));
            lifecycle.runnerFixture.running = false;
            lifecycle.runnerFixture.exited(0, 0);
            check(phase(one) === "dispatched" && lifecycle.busyFor("one"),
                  "dispatch was treated as final");
            check(!lifecycle.busyFor("two"), "busy leaked to another machine");
            check(lifecycle.activeOperationFor("one") !== null
                  && lifecycle.activeOperationFor("one").id === one,
                  "dispatched operation cannot be reattached");
            check(lifecycle.activeOperationFor("two") === null,
                  "reattach offered for a machine without an operation");
            check(!state.apply(payload(two, "two", "running", 1, null), one),
                  "mismatched operation response was accepted");
            state.apply(payload(one, "one", "running", 1, null), one);
            state.apply(dispatched, one);
            check(phase(one) === "running", "stale reply regressed operation");
            state.inventory = [{name: "one", state: "shut off"}];
            state.inventoryObservedAt = (epoch + 3) * 1000;
            state.apply(payload(one, "one", "succeeded", 2, 0), one);
            check(phase(one) === "verifying" && lifecycle.busyFor("one"),
                  "rc zero fabricated Running/completion");
            check(lifecycle.activeOperationFor("one") === null,
                  "finished execution still offered an operation window");
            state.inventory = [{name: "one", state: "running"}];
            state.inventoryObservedAt = (epoch + 4) * 1000;
            check(phase(one) === "completed" && !lifecycle.busyFor("one"),
                  "fresh inventory Running did not verify Start");
            state.apply(payload(one, "one", "running", 8, null), one);
            check(phase(one) === "completed", "late reply revived final operation");
            check(refreshed >= 4, "meaningful transitions did not refresh inventory");
            state.apply(payload(two, "one", "failed", 9, 7), two);
            check(phase(two) === "failed" && phase(one) === "completed",
                  "new result overwrote old operation id");
            check(state.records.find(r => r.id === two).detail.indexOf("7") >= 0,
                  "failure exit code missing");
            state.apply(payload(three, "two", "interrupted", 10, null), three);
            check(phase(three) === "interrupted" && !lifecycle.busyFor("two"),
                  "interruption did not settle safely");
            check(!state.snapshot({schema: 1, operations: [{}]}),
                  "malformed recovery snapshot was accepted");
            check(lifecycle.busyFor("one"), "unknown status silently allowed a duplicate");

            // A fresh shell has no in-memory history: recover the active id.
            recovery.snapshot({schema: 1, operations: [dispatched]});
            check(recovery.busyFor("one") && !recovery.busyFor("two"),
                  "restart failed to rehydrate per-machine busy");
            recovery.inventory = [{name: "one", state: "shut off"}];
            recovery.inventoryObservedAt = (epoch + 5) * 1000;
            recovery.apply(payload(one, "one", "succeeded", 2, 0), one);
            recovery.now = (epoch + 63) * 1000;
            check(recovery.records[0].phase === "unverified",
                  "settling timeout claimed completion or never ended");
            check(!recovery.busyFor("one"), "unverified terminal state stayed busy");
            recovery.records = [];
            recovery.inventory = [{name: "one", state: "running"}];
            recovery.inventoryObservedAt = (epoch + 10) * 1000;
            const later = payload(two, "one", "running", 4, null);
            later.created_at = epoch + 3;
            let falseSuccess = false;
            recovery.changed.connect(r => {
                if (r.id === one && r.phase === "completed") falseSuccess = true;
            });
            recovery.snapshot({schema: 1, operations: [
                payload(one, "one", "succeeded", 2, 0), later]});
            check(!falseSuccess && recovery.busyFor("one"),
                  "recovery verified old success before seeing newer operation");
            check(!recovery.snapshot({schema: 1, operations: [later, later]}),
                  "duplicate operation IDs were accepted");
            recovery.records = [];
            recovery.inventoryObservedAt = (epoch + 90) * 1000;
            recovery.now = (epoch + 90) * 1000;
            recovery.snapshot({schema: 1, operations: [
                payload(one, "one", "succeeded", 2, 0)]});
            check(recovery.records[0].phase === "unverified",
                  "late restart borrowed Running after the verification deadline");

            // Reboot and power-cycle both start and finish in Running.
            // Fresh inventory must not manufacture transition proof.
            recovery.records = [];
            recovery.inventory = [{name: "one", state: "running"}];
            recovery.inventoryObservedAt = (epoch + 4) * 1000;
            recovery.now = (epoch + 4) * 1000;
            recovery.snapshot({schema: 1, operations: [
                payload(four, "one", "succeeded", 2, 0,
                        "vm.managed-reboot")]});
            check(recovery.records.length === 1
                  && recovery.records[0].phase === "unverified",
                  "fresh Running falsely verified Reboot");
            check(recovery.records[0].detail.indexOf(
                      "lifecycle transition was not independently verified") >= 0,
                  "Reboot did not explain missing transition proof");
            check(!recovery.busyFor("one"),
                  "unverified Reboot remained busy");

            recovery.records = [];
            recovery.inventory = [{name: "one", state: "running"}];
            recovery.inventoryObservedAt = (epoch + 4) * 1000;
            recovery.now = (epoch + 4) * 1000;
            recovery.snapshot({schema: 1, operations: [
                payload(five, "one", "succeeded", 2, 0,
                        "vm.power-cycle")]});
            check(recovery.records.length === 1
                  && recovery.records[0].phase === "unverified",
                  "fresh Running falsely verified Power cycle");
            check(recovery.records[0].detail.indexOf(
                      "lifecycle transition was not independently verified") >= 0,
                  "Power cycle did not explain missing transition proof");
            check(!recovery.busyFor("one"),
                  "unverified Power cycle remained busy");

            // A Machine created from the shell is provisioned by one durable
            // operation; it is known, busy while it runs, and verified only
            // by a fresh Running observation of the new domain.
            recovery.records = [];
            recovery.inventory = [];
            recovery.inventoryObservedAt = (epoch + 1) * 1000;
            recovery.now = (epoch + 1) * 1000;
            const six = "f".repeat(32);
            check(recovery.snapshot({schema: 1, operations: [
                payload(six, "made-01", "running", 1, null, "machine.provision")]}),
                  "a provisioning record made the operation snapshot unknown");
            check(recovery.known && recovery.busyFor("made-01")
                  && recovery.records[0].verb === "provision",
                  "provisioning was not tracked as its own operation");
            recovery.apply(payload(six, "made-01", "succeeded", 2, 0, "machine.provision"), six);
            check(recovery.records[0].phase === "verifying",
                  "provisioning success claimed a Machine before inventory saw it");
            recovery.inventory = [{name: "made-01", state: "running"}];
            recovery.inventoryObservedAt = (epoch + 3) * 1000;
            check(recovery.records[0].phase === "completed",
                  "fresh Running did not verify the provisioned Machine");

            // A verification operation completes when inventory reads its receipt.
            recovery.records = [];
            recovery.inventory = [{name: "made-01", state: "running",
                provisioning: {status: "unknown", text: "Provisioning unknown"}}];
            check(recovery.snapshot({schema: 1, operations: [
                payload(six, "made-01", "succeeded", 2, 0, "machine.verify-existing")]}),
                  "an existing Machine verification record was refused");
            check(recovery.records[0].phase === "verifying",
                  "running power state substituted for verified provisioning");
            // A fresh reading of a failed check is not a verification.
            recovery.inventory = [{name: "made-01", state: "running",
                provisioning: {status: "incomplete", receipt: "verification-failed",
                    text: "Provisioning incomplete: step 5 of 6 (Passwordless sudo closed)"}}];
            recovery.inventoryObservedAt = (epoch + 3.5) * 1000;
            check(recovery.records[0].phase === "verifying",
                  "a failed verification settled the operation as completed");
            recovery.inventory = [{name: "made-01", state: "running",
                provisioning: {status: "verified", text: "Provisioning verified 2026-11-25"}}];
            recovery.inventoryObservedAt = (epoch + 4) * 1000;
            check(recovery.records[0].phase === "completed",
                  "the verified receipt did not settle the operation");

            // Closing access records nothing the inventory could show: its
            // success settles as unverified until a verification reads it.
            recovery.records = [];
            const closing = "3".repeat(32);
            check(recovery.snapshot({schema: 1, operations: [
                payload(closing, "made-01", "running", 1, null, "machine.close-access")]}),
                  "a close-access record made the operation snapshot unknown");
            check(recovery.known && recovery.busyFor("made-01") && recovery.records[0].verb === "close-access",
                  "close-access was not tracked as its own operation");
            recovery.apply(payload(closing, "made-01", "succeeded", 2, 0, "machine.close-access"), closing);
            check(recovery.records[0].phase === "unverified"
                  && recovery.records[0].detail.indexOf("verify again") >= 0
                  && !recovery.busyFor("made-01"),
                  "a close-access success claimed verified access or kept the Machine busy");

            // A Workbench seal is its own known operation. The domain stays
            // shut off, so only a fresh Workbench registry reading that shows
            // the candidate captured verifies it.
            recovery.records = [];
            recovery.inventory = [];
            recovery.workbench = [{domain: "arch-dev", state: "candidate"}];
            recovery.workbenchObservedAt = (epoch + 1) * 1000;
            recovery.now = (epoch + 1) * 1000;
            const seven = "1".repeat(32);
            check(recovery.snapshot({schema: 1, operations: [
                payload(seven, "arch-dev", "running", 1, null, "workbench.seal")]}),
                  "a seal record made the operation snapshot unknown");
            check(recovery.known && recovery.busyFor("arch-dev")
                  && recovery.records[0].verb === "seal",
                  "the seal was not tracked as its own operation");
            recovery.apply(payload(seven, "arch-dev", "succeeded", 2, 0, "workbench.seal"), seven);
            recovery.inventory = [{name: "arch-dev", state: "shut off"}];
            recovery.inventoryObservedAt = (epoch + 3) * 1000;
            check(recovery.records[0].phase === "verifying",
                  "a shut-off domain was taken as proof of a seal");
            recovery.workbenchObservedAt = (epoch + 3) * 1000;
            check(recovery.records[0].phase === "verifying",
                  "a candidate not yet captured verified the seal");
            recovery.workbench = [{domain: "arch-dev", state: "captured"}];
            recovery.workbenchObservedAt = (epoch + 4) * 1000;
            check(recovery.records[0].phase === "completed" && !recovery.busyFor("arch-dev"),
                  "a captured candidate did not verify the seal");
            recovery.records = [];
            recovery.workbench = [];
            recovery.snapshot({schema: 1, operations: [
                payload(seven, "arch-dev", "succeeded", 2, 0, "workbench.seal")]});
            recovery.now = (epoch + 2 + 61) * 1000;
            check(recovery.records[0].phase === "unverified"
                  && recovery.records[0].detail.indexOf("did not show the capture") >= 0,
                  "an unobserved seal was not reported unverified");

            // A candidate is not in the product inventory: its Start is
            // verified by a fresh Workbench reading showing it running.
            recovery.records = [];
            recovery.inventory = [];
            recovery.workbench = [{domain: "arch-gaming", state: "candidate", runtime: "shut off"}];
            recovery.workbenchObservedAt = (epoch + 1) * 1000;
            recovery.now = (epoch + 1) * 1000;
            const eight = "2".repeat(32);
            recovery.snapshot({schema: 1, operations: [
                payload(eight, "arch-gaming", "succeeded", 2, 0, "vm.managed-start")]});
            check(recovery.records[0].phase === "verifying",
                  "a candidate's Start was verified by a stale reading");
            recovery.workbench = [{domain: "arch-gaming", state: "candidate", runtime: "running"}];
            recovery.workbenchObservedAt = (epoch + 3) * 1000;
            check(recovery.records[0].phase === "completed",
                  "a fresh Workbench reading did not verify the candidate's Start");

            // A Machine that may hold the GPU is started with it or without
            // it by two actions of their own (ADR 0019). Each is a Start of
            // that Machine: busy while it runs, and verified only by a fresh
            // reading that shows it running.
            const gpuStart = "6".repeat(32);
            const started = () => recovery.records.find(r => r.id === gpuStart) || {};
            for (const action of ["vm.managed-start-gpu", "vm.managed-start-no-gpu"]) {
                recovery.records = [];
                recovery.workbench = [];
                recovery.inventory = [{name: "one", state: "shut off"}];
                recovery.inventoryObservedAt = (epoch + 1) * 1000;
                recovery.now = (epoch + 1) * 1000;
                check(recovery.snapshot({schema: 1, operations: [
                    payload(gpuStart, "one", "running", 1, null, action)]}),
                      action + ": its record made the operation snapshot unknown");
                check(recovery.known && recovery.busyFor("one") && !recovery.busyFor("two")
                      && recovery.records.length === 1 && started().verb === "start",
                      action + ": not tracked as a Start of its Machine");
                recovery.apply(payload(gpuStart, "one", "succeeded", 2, 0, action), gpuStart);
                check(started().phase === "verifying" && recovery.busyFor("one"),
                      action + ": rc zero claimed a running Machine");
                recovery.inventoryObservedAt = (epoch + 2.5) * 1000;
                check(started().phase === "verifying",
                      action + ": a Machine read shut off verified its Start");
                recovery.inventory = [{name: "one", state: "running"}];
                recovery.inventoryObservedAt = (epoch + 3) * 1000;
                check(started().phase === "completed" && !recovery.busyFor("one")
                      && String(started().detail).indexOf("backend state verified: running") >= 0,
                      action + ": a fresh Running reading did not verify the Start");
            }
            // An id that only resembles a start is no known operation.
            for (const action of ["vm.managed-start-gpus", "vm.managed-start-",
                                  "vm.managed-start-with-gpu", "vm.managed-start-nogpu"]) {
                recovery.records = [];
                check(!recovery.snapshot({schema: 1, operations: [
                    payload(gpuStart, "one", "running", 1, null, action)]})
                      && !recovery.known && recovery.records.length === 0,
                      action + ": an unknown action was tracked");
            }

            // The host's clock may be corrected backwards at any moment. What
            // is on screen is verified by a reading that came after the end
            // was seen, within a minute of real time, whatever the dates say.
            const back = epoch - 3600;
            const stepped = "4".repeat(32), second = "5".repeat(32);
            function clockCase(verb, name) {
                recovery.records = [];
                recovery.inventory = [];
                recovery.workbench = [];
                recovery.usb = [];
                recovery.now = epoch * 1000;
                recovery.snapshot({schema: 1, operations: [
                    payload(stepped, name, "running", 1, null, verb)]});
            }
            const steppedPhase = () => recovery.records.find(r => r.id === stepped).phase;
            const shows = {
                "vm.managed-start": ["one", at => {
                    recovery.inventory = [{name: "one", state: "running"}]; recovery.inventoryObservedAt = at; }],
                "machine.verify-existing": ["made-01", at => {
                    recovery.inventory = [{name: "made-01", state: "running", provisioning: {status: "verified"}}];
                    recovery.inventoryObservedAt = at; }],
                "workbench.seal": ["arch-dev", at => {
                    recovery.workbench = [{domain: "arch-dev", state: "captured"}];
                    recovery.workbenchObservedAt = at; }],
                "usb.allow": ["usb:1-2:once:0781:5581", at => {
                    recovery.usb = [{port: "1-2", vendor_id: "0781", product_id: "5581", authorized: 1}];
                    recovery.usbObservedAt = at; }]
            };
            for (const verb of Object.keys(shows)) {
                const name = shows[verb][0], show = shows[verb][1];
                // A reading from before the step is dated after the end.
                clockCase(verb, name);
                show((epoch + 30) * 1000);
                recovery.now = back * 1000;
                recovery.apply(payload(stepped, name, "succeeded", 1.001, 0, verb), stepped);
                recovery.now = (back + 2) * 1000;
                check(steppedPhase() === "verifying",
                      verb + ": a reading older than the end verified it after a clock step back");
                show((back + 3) * 1000);
                check(steppedPhase() === "completed" && !recovery.busyFor(name),
                      verb + ": a fresh reading after a clock step back did not verify the operation");
                // Nothing confirms it: busy for a minute, not for an hour.
                clockCase(verb, name);
                recovery.now = (epoch + 20) * 1000;
                recovery.apply(payload(stepped, name, "succeeded", 19, 0, verb), stepped);
                recovery.now = (epoch + 50) * 1000;
                recovery.now = back * 1000;
                recovery.now = (back + 29) * 1000;
                check(steppedPhase() === "verifying",
                      verb + ": a clock step back ended the verification early");
                recovery.now = (back + 31) * 1000;
                check(steppedPhase() === "unverified" && !recovery.busyFor(name),
                      verb + ": a clock step back kept the target busy past its minute");
                show((back + 32) * 1000);
                check(steppedPhase() === "unverified", verb + ": a reading after the deadline revived it");
            }
            // The bridge is silent past the deadline while a reading arrives:
            // once it answers again, the reading comes too late to count.
            clockCase("vm.managed-start", "one");
            const finished = payload(stepped, "one", "succeeded", 2, 0);
            recovery.apply(finished, stepped);
            recovery.snapshot(null);
            shows["vm.managed-start"][1]((epoch + 10) * 1000);
            recovery.now = back * 1000;
            recovery.now = (back + 61) * 1000;
            check(steppedPhase() === "verifying" && recovery.busyFor("one"),
                  "an unknown status settled an operation");
            recovery.snapshot({schema: 1, operations: [finished]});
            check(steppedPhase() === "unverified", "a reading was taken as proof after the deadline");
            // A shell that starts after the step cannot tell how old a finish
            // dated in the future is, so it never takes credit for it.
            recovery.records = [];
            recovery.now = back * 1000;
            recovery.snapshot({schema: 1, operations: [payload(stepped, "one", "succeeded", 2, 0)]});
            check(steppedPhase() === "unverified" && !recovery.busyFor("one"),
                  "a finish dated in the future was taken as a recent one");
            // The operation launched after the step is dated earlier, and is
            // still the newer one: the older must not borrow its result.
            clockCase("vm.managed-start", "one");
            recovery.apply(payload(stepped, "one", "succeeded", 2, 0), stepped);
            recovery.now = back * 1000;
            const after = payload(second, "one", "running", 0, null);
            after.created_at = back;
            after.updated_at = back + 1;
            recovery.snapshot({schema: 1, operations: [payload(stepped, "one", "succeeded", 2, 0), after]});
            shows["vm.managed-start"][1]((back + 2) * 1000);
            check(steppedPhase() === "unverified" && recovery.busyFor("one"),
                  "an operation took the result of one launched after a clock step back");

            // The Workbench answer is validated by the real transport: a
            // well-formed reading reaches the view and the tracker, anything
            // else is unavailable and never a list of candidates.
            const bench = {phase: "workbench", available: true, errors: [], candidates: [
                {domain: "arch-dev", image_id: "arch-dev-standard", base_image: "arch",
                 profile: "dev", state: "candidate", runtime: "shut off", adopted_at: "",
                 sha256: null}]};
            check(lifecycle.applyWorkbench(JSON.stringify(bench), 0, "")
                  && lifecycle.workbenchState === "ready"
                  && lifecycle.workbenchCandidates.length === 1,
                  "a valid Workbench reading was refused");
            check(lifecycle.trackerFixture.workbench.length === 1
                  && lifecycle.trackerFixture.workbenchObservedAt > 0,
                  "the tracker did not receive the Workbench reading");
            for (const bad of [
                Object.assign({}, bench, {phase: "capabilities"}),
                Object.assign({}, bench, {candidates: [Object.assign({}, bench.candidates[0], {domain: "../etc"})]}),
                Object.assign({}, bench, {candidates: [Object.assign({}, bench.candidates[0], {state: "sealed"})]}),
                Object.assign({}, bench, {candidates: [Object.assign({}, bench.candidates[0], {sha256: "abc"})]})]) {
                check(!lifecycle.applyWorkbench(JSON.stringify(bad), 0, "")
                      && lifecycle.workbenchState === "unavailable",
                      "a malformed Workbench reading was accepted");
            }
            check(!lifecycle.applyWorkbench(JSON.stringify(bench), 2, "HyperLab: registry unreadable")
                  && lifecycle.workbenchDetail === "registry unreadable",
                  "a failed Workbench read did not say why");
            check(lifecycle.applyWorkbench(JSON.stringify(Object.assign({}, bench, {candidates: []})), 0, "")
                  && lifecycle.workbenchState === "empty", "an empty Workbench was not empty");

            // The Machine pane asks for a start that chooses the GPU by its
            // own verb (ADR 0019). The bridge is run with that verb, and the
            // answer is the record of the action that verb launches, no
            // other: the tracker reads both actions as a Start, so only the
            // verb tells them apart. An adopted record holds the Machine; a
            // dispatch that ends without one is said to have failed.
            const gpuStarts = {"start-gpu": "vm.managed-start-gpu",
                               "start-no-gpu": "vm.managed-start-no-gpu"};
            const gpuTracker = lifecycle.trackerFixture;
            let gpuSettled = [];
            lifecycle.settled.connect((verb, machine, phase, detail) => {
                gpuSettled.push([verb, machine, phase].join(":"));
            });
            let gpuCase = 0;
            for (const verb of Object.keys(gpuStarts)) {
                for (const action of ["vm.managed-start-gpu", "vm.managed-start-no-gpu",
                                      "vm.managed-start", "vm.managed-shutdown"]) {
                    const id = "0123456789abcdef"[gpuCase++].repeat(32);
                    const own = action === gpuStarts[verb];
                    lifecycle.runnerFixture.running = false;
                    lifecycle.pendingVerb = "";
                    lifecycle.pendingMachine = "";
                    gpuTracker.records = [];
                    check(gpuTracker.snapshot({schema: 1, operations: []}),
                          "the fixture snapshot of the starts was refused");
                    gpuSettled = [];
                    check(lifecycle.invoke(verb, "four"), verb + " was not dispatched");
                    check(JSON.stringify(lifecycle.runnerFixture.command)
                          === JSON.stringify([lifecycle.bridge, verb, "four"]),
                          verb + " did not run the bridge with its own verb");
                    check(!lifecycle.invoke(verb, "four") && !lifecycle.invoke("start", "four"),
                          "a second start was dispatched beside " + verb);
                    lifecycle.applyOperationLine(JSON.stringify(
                        payload(id, "four", "dispatched", 0, null, action)));
                    lifecycle.runnerFixture.running = false;
                    lifecycle.runnerFixture.exited(0, 0);
                    check(gpuTracker.records.some(r => r.id === id && r.machine === "four"
                                                       && r.verb === "start") === own,
                          verb + (own ? " did not adopt the record of " : " adopted the record of ")
                          + action);
                    check(lifecycle.busyFor("four") === own,
                          verb + " answered by " + action + (own ? " does not hold" : " holds")
                          + " its Machine");
                    check(gpuSettled.join(",") === (own ? "" : verb + ":four:failed"),
                          verb + " answered by " + action + " settled as: " + gpuSettled.join(","));
                }
            }
            check(gpuCase === 8, "the starts that choose the GPU were not all tried");
            check(lifecycle.labelFor("start-gpu") === "Start with the GPU"
                  && lifecycle.labelFor("start-no-gpu") === "Start without the GPU"
                  && !lifecycle.destructive("start-gpu") && !lifecycle.destructive("start-no-gpu")
                  && !lifecycle.isConnection("start-gpu") && !lifecycle.isConnection("start-no-gpu"),
                  "the two starts are not named, or are not plain lifecycle operations");
            // The Power rows the pane may show, the starts that choose first.
            check(JSON.stringify(lifecycle.powerVerbs)
                  === JSON.stringify(["start-gpu", "start-no-gpu", "start", "shutdown", "reboot"])
                  && JSON.stringify(lifecycle.gpuStartVerbs)
                     === JSON.stringify(Object.keys(gpuStarts))
                  && lifecycle.gpuStartVerbs.every(verb => lifecycle.verbs.indexOf(verb) >= 0),
                  "the Power rows do not list the start with the GPU, the start without it, "
                  + "Start, Shut down and Reboot");

            // Allowing a USB device (ADR 0038) is its own operation, bound to
            // the vendor:product the operator saw: one per port whatever its
            // scope or device, its refusal says why, and only a fresh USB
            // reading showing that same device authorized verifies it.
            const usbTracker = lifecycle.trackerFixture;
            lifecycle.runnerFixture.running = false;
            lifecycle.pendingVerb = "";
            lifecycle.pendingMachine = "";
            usbTracker.records = [];
            check(usbTracker.snapshot({schema: 1, operations: []}), "the USB fixture snapshot was refused");
            check(!lifecycle.allowUsb("usb1", "once", "0781:5581")
                  && !lifecycle.allowUsb("1-2", "always", "0781:5581")
                  && !lifecycle.allowUsb("1-2/../x", "once", "0781:5581")
                  && !lifecycle.allowUsb("1-2\n", "once", "0781:5581"),
                  "a malformed USB allow was dispatched");
            // Without the shown id the allow would be bound to the port only.
            for (const device of [undefined, null, "", "0781", "0781:558", "0781:558A",
                                  "0781-5581", "07815581", "0781:5581 ", "dead:null"]) {
                check(!lifecycle.allowUsb("1-2", "once", device),
                      "a USB allow without a valid device id was dispatched");
            }
            check(lifecycle.allowUsb("1-2", "once", "0781:5581"), "a valid USB allow was refused");
            check(JSON.stringify(lifecycle.runnerFixture.command)
                  === JSON.stringify([lifecycle.bridge, "usb-allow", "1-2", "once", "0781:5581"]),
                  "the USB allow did not reach the bridge as its port, scope and device");
            check(lifecycle.pendingMachine === "usb:1-2:once:0781:5581",
                  "the USB allow is not tracked by its bound target");
            check(!lifecycle.allowUsb("1-2", "permanent", "0781:5581")
                  && !lifecycle.allowUsb("1-2", "once", "1234:abcd"),
                  "a second allow of the same port was dispatched");
            const nine = "9".repeat(32);
            lifecycle.applyOperationLine(JSON.stringify(
                payload(nine, "usb:1-2:once:0781:5581", "dispatched", 0, null, "usb.allow")));
            lifecycle.runnerFixture.running = false;
            lifecycle.runnerFixture.exited(0, 0);
            check(usbTracker.records.some(r => r.id === nine),
                  "the dispatched USB record was not adopted");
            check(lifecycle.usbBusy("1-2") && !lifecycle.usbBusy("1-3") && !lifecycle.usbBusy("1-2.1"),
                  "a dispatched USB allow did not hold exactly its own port");
            check(lifecycle.allowUsb("1-3", "permanent", "1234:abcd"),
                  "another port was held by the first allow");
            lifecycle.applyOperationLine(JSON.stringify({phase: "refused",
                reason: "the device at that port is no longer the one shown"}));
            check(lifecycle.runnerFixture.failureDetail.indexOf("no longer the one shown") >= 0,
                  "a USB refusal lost its reason");
            lifecycle.runnerFixture.running = false;
            lifecycle.runnerFixture.exited(2, 0);
            const usbPhase = () => usbTracker.records.find(r => r.id === nine).phase;
            usbTracker.apply(payload(nine, "usb:1-2:once:0781:5581", "succeeded", 2, 0, "usb.allow"), nine);
            check(usbPhase() === "verifying", "a USB allow claimed success before a reading");
            usbTracker.usb = [{port: "1-2", vendor_id: "0781", product_id: "5581", authorized: 0}];
            usbTracker.usbObservedAt = (epoch + 3) * 1000;
            check(usbPhase() === "verifying", "a device still blocked verified the allow");
            usbTracker.usb = [{port: "1-2", vendor_id: "1234", product_id: "abcd", authorized: 1}];
            usbTracker.usbObservedAt = (epoch + 3.5) * 1000;
            check(usbPhase() === "verifying", "another device allowed at that port verified the allow");
            usbTracker.usb = [{port: "1-2", vendor_id: "0781", product_id: "5581", authorized: 1}];
            usbTracker.usbObservedAt = (epoch + 4) * 1000;
            check(usbPhase() === "completed" && !lifecycle.usbBusy("1-2"),
                  "a fresh reading of the allowed device did not verify the allow");

            // The USB answer is validated by the real transport.
            const usbAnswer = {phase: "usb", devices: [
                {port: "1-2", vendor_id: "0781", product_id: "5581", manufacturer: "SanDisk",
                 product: "Ultra", serial: null, authorized: 0, interfaces: ["08"], hid: false}]};
            check(lifecycle.applyUsb(JSON.stringify(usbAnswer), 0, "")
                  && lifecycle.usbState === "ready" && lifecycle.usbDevices.length === 1
                  && usbTracker.usb.length === 1,
                  "a valid USB reading was refused or did not reach the tracker");
            for (const change of [{port: "../1-2"}, {port: "usb1"}, {hid: "no"}, {authorized: 2},
                                  {interfaces: ["3"]}, {vendor_id: "XYZ1"}, {product: 7}]) {
                const bad = {phase: "usb", devices: [Object.assign({}, usbAnswer.devices[0], change)]};
                check(!lifecycle.applyUsb(JSON.stringify(bad), 0, "")
                      && lifecycle.usbState === "unavailable",
                      "a malformed USB reading was accepted");
            }
            check(!lifecycle.applyUsb(JSON.stringify(usbAnswer), 2, "HyperLab: invalid USB device list")
                  && lifecycle.usbDetail === "invalid USB device list",
                  "a failed USB read did not say why");
            check(lifecycle.applyUsb(JSON.stringify({phase: "usb", devices: []}), 0, "")
                  && lifecycle.usbState === "empty", "no USB devices was not empty");


            // The production diagnostics component, including stdout/exit and
            // both deadline handlers, runs with inert process I/O below.
            check(lifecycle.collectDiagnostics("dev-01"), "diagnostics request was refused");
            let diagnostic = lifecycle.diagnosticsRunner;
            check(diagnostic !== null && diagnostic.running
                  && JSON.stringify(diagnostic.command) === JSON.stringify([
                      lifecycle.bridge, "diagnostics", "dev-01", "diagnostics-1"]),
                  "production diagnostics did not bind the reviewed request argv");
            check(diagnostic.deadline.interval === 750000 && diagnostic.deadline.running,
                  "diagnostics did not arm its own overall deadline before spawn");
            check(diagnostic.startDeadline !== undefined && diagnostic.startDeadline.interval === 5000
                  && diagnostic.startDeadline.running,
                  "diagnostics did not arm a short failed-start deadline");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            diagnostic.startDeadline.triggered();
            check(lifecycle.diagnosticsRunner === diagnostic && diagnostic.signals.length === 0,
                  "startup deadline interrupted a running diagnostics bridge");
            check(!lifecycle.collectDiagnostics("other-02") && lifecycle.diagnosticsRunner === diagnostic,
                  "production diagnostics duplicate guard allowed another launch");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            check(lifecycle.probe("other-02", 1), "diagnostics blocked capability/inventory requests");
            check(lifecycle.openConnection("ssh", "other-02"), "diagnostics blocked SSH connections");
            function diagnosticsAnswer(request, changes) {
                return JSON.stringify(Object.assign({phase: "diagnostics", request_id: request.requestId,
                    machine: request.machine, scope: "host-and-guest", archive: "/private/result.tar.gz",
                    collected: 12, unavailable: 0, redactions: 4}, changes || {}));
            }
            function exitDiagnostics(request, raw, code, status) {
                request.stdout.text = raw;
                request.stdout.streamFinished();
                request.stderr.text = "UNREVIEWED_STDERR";
                request.stderr.streamFinished();
                request.running = false;
                request.exited(code, status || 0);
            }
            sharedSurfaces.selectMachine("fixture-002");
            exitDiagnostics(diagnostic, diagnosticsAnswer(diagnostic), 0, 0);
            check(!lifecycle.diagnosticsBusy && sharedState.diagnosticsFor("dev-01").state === "saved"
                  && sharedState.diagnosticsFor("fixture-002").state === "idle",
                  "production completion moved to the selected Machine or stayed busy");
            check(lifecycle.collectDiagnostics("dev-01"), "diagnostics could not retry after completion");
            diagnostic = lifecycle.diagnosticsRunner;
            exitDiagnostics(diagnostic, diagnosticsAnswer(diagnostic, {unavailable: 2}), 0, 0);
            check(sharedState.diagnosticsFor("dev-01").state === "partial"
                  && sharedState.diagnosticsFor("dev-01").unavailable === 2,
                  "production partial result was hidden");
            for (const bad of ["", "{}", "not JSON"]) {
                lifecycle.collectDiagnostics("dev-01");
                diagnostic = lifecycle.diagnosticsRunner;
                exitDiagnostics(diagnostic, bad, 0, 0);
                check(!lifecycle.diagnosticsBusy && sharedState.diagnosticsFor("dev-01").state === "failed"
                      && sharedState.diagnosticsFor("dev-01").archive === "",
                      "rc zero without valid metadata invented diagnostics success");
            }
            for (const changes of [{request_id: "foreign-id"}, {machine: "other-02"}, {collected: -1},
                                   {unavailable: false}, {archive: "relative.tar.gz"}, {scope: "guessed"}]) {
                lifecycle.collectDiagnostics("dev-01");
                diagnostic = lifecycle.diagnosticsRunner;
                exitDiagnostics(diagnostic, diagnosticsAnswer(diagnostic, changes), 0, 0);
                check(sharedState.diagnosticsFor("dev-01").state === "failed",
                      "foreign/malformed production diagnostics result was accepted");
            }
            for (const outcome of [[2, 0], [0, 1]]) {
                lifecycle.collectDiagnostics("dev-01");
                diagnostic = lifecycle.diagnosticsRunner;
                exitDiagnostics(diagnostic, diagnosticsAnswer(diagnostic), outcome[0], outcome[1]);
                check(sharedState.diagnosticsFor("dev-01").state === "failed"
                      && sharedState.diagnosticsFor("dev-01").archive === ""
                      && sharedState.diagnosticsFor("dev-01").detail.indexOf("UNREVIEWED") < 0,
                      "failed/interrupted production diagnostics exposed stderr or claimed success");
            }
            lifecycle.collectDiagnostics("dev-01");
            diagnostic = lifecycle.diagnosticsRunner;
            diagnostic.deadline.triggered();
            check(sharedState.diagnosticsFor("dev-01").state === "failed"
                  && sharedState.diagnosticsFor("dev-01").detail.indexOf("timed out") >= 0
                  && diagnostic.signals.indexOf(15) >= 0 && diagnostic.killDeadline.running,
                  "production deadline did not visibly settle and terminate diagnostics");
            check(!lifecycle.collectDiagnostics("dev-01"), "timeout cleanup allowed a duplicate collector");
            diagnostic.killDeadline.triggered();
            check(!lifecycle.diagnosticsBusy && diagnostic.signals.indexOf(9) >= 0,
                  "production timeout left diagnostics permanently busy");
            if (window.firstFailure >= 0) { Qt.exit(40 + window.firstFailure); return; }
            check(lifecycle.collectDiagnostics("other-02"), "production timeout prevented retry");
            const retry = lifecycle.diagnosticsRunner;
            diagnostic.exited(0, 0);
            check(lifecycle.diagnosticsRunner === retry && lifecycle.diagnosticsBusy,
                  "late exit ended a newer diagnostics request");
            check(!retry.running, "failed-start fixture unexpectedly launched the bridge");
            const oldDeadline = retry.deadline, oldStartDeadline = retry.startDeadline;
            retry.startDeadline.triggered();
            check(!lifecycle.diagnosticsBusy && sharedState.diagnosticsFor("other-02").state === "failed"
                  && sharedState.diagnosticsFor("other-02").detail.indexOf("could not be started") >= 0
                  && sharedState.diagnosticsFor("other-02").archive === ""
                  && !oldDeadline.running && !oldStartDeadline.running && retry.signals.length === 0,
                  "failed-to-start diagnostics did not settle at the short bound");
            check(lifecycle.collectDiagnostics("dev-01"), "failed start prevented diagnostics retry");
            diagnostic = lifecycle.diagnosticsRunner;
            // A late timer or exit from the failed start cannot end the retry.
            oldStartDeadline.triggered();
            retry.exited(0, 0);
            check(lifecycle.diagnosticsRunner === diagnostic && lifecycle.diagnosticsBusy,
                  "late failed-start callback settled a newer diagnostics request");
            exitDiagnostics(diagnostic, diagnosticsAnswer(diagnostic), 0, 0);

'''


def main():
    runner = shutil.which('qmlscene', path='/usr/lib/qt6/bin') or shutil.which('qmlscene6')
    if not runner:
        raise SystemExit('Qt runtime required for lifecycle contract')
    directory = runtime.stage()
    try:
        root = (runtime.QML / 'shell.qml').read_text()
        wiring_start = root.index('        onDiagnosticsRequested:')
        wiring_end = root.index('        onStreamHealthRequested:', wiring_start)
        diagnostics_wiring = root[wiring_start:wiring_end]
        source = (runtime.QML / 'MachineActions.qml').read_text()
        source = source.replace('import Quickshell\nimport Quickshell.Io\n', '')
        source = source.replace('Scope {', 'Item {', 1)
        # Keep the production dispatch-exit handler while substituting only
        # the transport. A short bridge exit must not settle managed work.
        start = source.index('        onExited:', source.index('id: operationRunner'))
        end = source.index('\n    }', start)
        exit_handler = source[start:end]
        diagnostic_start = source.index('    // --------------------------------------------------------- diagnostics')
        diagnostic_end = source.index('    // ------------------------------------------------------- stream health', diagnostic_start)
        capability_start = source.index('    Component {\n        id: capabilityComponent')
        capabilities = source[capability_start:diagnostic_start]
        diagnostics = source[diagnostic_start:diagnostic_end]
        source = source[:diagnostic_start] + source[diagnostic_end:]
        source = runtime.strip_blocks(source, 'Component', 'Process', 'Timer')
        diagnostics = diagnostics.replace('Process {', 'FixtureProcess {').replace('StdioCollector {', 'FixtureCollector {')
        capabilities = capabilities.replace('Process {', 'FixtureProcess {').replace('StdioCollector {', 'FixtureCollector {')
        capabilities = capabilities.replace('property Process ', 'property FixtureProcess ')
        source = source.replace('    id: machineActions', '    id: machineActions\n' + diagnostics + capabilities, 1)
        # Keep capability deadlines and runner ownership real too. Only the
        # process transport and unrelated connection runner are inert.
        source = source.replace('    id: machineActions', '''    id: machineActions
    QtObject {
        id: connectionComponent
        function createObject(parent, values) { return {running: false}; }
    }''', 1)
        (directory / 'FixtureCollector.qml').write_text('''import QtQuick
QtObject { property string text: ""; signal streamFinished() }
''')
        (directory / 'FixtureProcess.qml').write_text('''import QtQuick
Item {
    property var command: []
    property bool running: false
    // The failed-start target never runs and never emits exited.
    onRunningChanged: if (running && command[2] === "other-02") running = false
    property var stdout
    property var stderr
    property var signals: []
    signal exited(int exitCode, int exitStatus)
    function signal(code) { signals = signals.concat([code]); }
}
''')
        source = source.replace('    id: machineActions', '''    id: machineActions
    property alias trackerFixture: operationState
    property alias runnerFixture: operationRunner
    QtObject {
        id: operationRunner
        property bool running: false
        property string failureDetail: ""
        property var command: []
        signal exited(int exitCode, int exitStatus)
        @@EXIT_HANDLER@@
    }'''.replace('@@EXIT_HANDLER@@', exit_handler))
        (directory / 'MachineActions.qml').write_text(source)
        source, messages = runtime.scenario_source(1920, 1080, runtime.machines(3), BODY)
        source = source.replace('    ShellState { id: sharedState }', '''    ShellState { id: sharedState }
    MachineActions { id: lifecycle
    @@DIAGNOSTICS_WIRING@@
    }
    OperationTracker { id: recovery }''')
        source = source.replace('@@DIAGNOSTICS_WIRING@@', diagnostics_wiring)
        runtime.run(runner, directory, 'operation-lifecycle', source, messages)
    finally:
        shutil.rmtree(directory)
    print('HyperLab operation QML contract: OK')


if __name__ == '__main__':
    main()
