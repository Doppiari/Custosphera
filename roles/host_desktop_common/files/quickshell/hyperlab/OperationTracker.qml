// Presentation state only. Execution success never invents a machine state or lifecycle transition.
import QtQuick

QtObject {
    id: tracker
    property var records: []
    property var inventory: []
    property real inventoryObservedAt: 0
    // Workbench candidates as the bridge last reported them; a seal is
    // verified against the registry, never against the domain's power state.
    property var workbench: []
    property real workbenchObservedAt: 0
    // USB devices as the bridge last reported them; an allow is verified
    // against that reading, never against any Machine (ADR 0038).
    property var usb: []
    property real usbObservedAt: 0
    property real now: Date.now()
    property bool known: false
    readonly property int settlingMs: 60000
    readonly property var actionVerbs: ({
        "vm.managed-start": "start", "vm.managed-shutdown": "shutdown",
        "vm.managed-reboot": "reboot", "vm.force-stop": "force-stop",
        "vm.power-cycle": "power-cycle", "vm.reset": "reset",
        "machine.verify-existing": "verify-existing", "machine.close-access": "close-access",
        "machine.provision": "provision", "workbench.seal": "seal",
        "usb.allow": "usb-allow"
    })
    signal changed(var record)
    signal refreshRequested()

    function terminal(phase) {
        return ["completed", "failed", "interrupted", "unverified"].indexOf(phase) >= 0;
    }
    function busyFor(machine) {
        return !tracker.known || tracker.records.some(
            r => r.machine === machine && !tracker.terminal(r.phase));
    }
    function activeFor(machine) {
        return tracker.records.find(
            r => r.machine === machine && !tracker.terminal(r.phase)
                && r.phase !== "verifying") || null;
    }
    function valid(record) {
        return record && record.schema === 1
            && typeof record.operation_id === "string"
            && /^[0-9a-f]{32}$/.test(record.operation_id)
            && record.unit === "hyperlab-operation-" + record.operation_id
            && Object.prototype.hasOwnProperty.call(tracker.actionVerbs, record.action_id)
            && typeof record.machine === "string" && record.machine.length > 0
            && record.machine.length <= 255
            && ["requested", "dispatched", "running", "succeeded", "failed", "interrupted"].indexOf(record.phase) >= 0
            && typeof record.updated_at === "number" && Number.isFinite(record.updated_at)
            && typeof record.created_at === "number" && Number.isFinite(record.created_at)
            && record.created_at > 0
            && record.updated_at >= record.created_at
            && (record.phase === "succeeded" ? record.rc === 0
                : record.phase === "failed" ? Number.isInteger(record.rc) && record.rc !== 0
                : record.rc === null);
    }
    function publish(record) {
        tracker.records = tracker.records.filter(r => r.id !== record.id).concat([record]);
        tracker.changed(record);
    }
    function apply(record, expectedId, deferReconcile) {
        if (!tracker.valid(record) || (expectedId && record.operation_id !== expectedId))
            return false;
        const old = tracker.records.find(r => r.id === record.operation_id);
        if (old && (old.machine !== record.machine
            || old.verb !== tracker.actionVerbs[record.action_id]))
            return false;
        if (old && (record.updated_at * 1000 <= old.updated || tracker.terminal(old.phase)))
            return true;
        const phase = record.phase === "succeeded" ? "verifying" : record.phase;
        const detail = phase === "requested" || phase === "dispatched"
            ? "Operation dispatched to its own unit"
            : phase === "running" ? "Running — authenticate in the operation window if prompted"
            : phase === "verifying" ? "Execution finished — verifying machine state"
            : phase === "failed" ? "Operation failed (exit " + record.rc + ")"
            : "Operation interrupted — its unit stopped before finishing";
        tracker.publish({id: record.operation_id, machine: record.machine,
            verb: tracker.actionVerbs[record.action_id], phase: phase,
            updated: record.updated_at * 1000, created: record.created_at * 1000,
            rc: record.rc, detail: detail});
        tracker.refreshRequested();
        if (!deferReconcile)
            tracker.reconcile();
        return true;
    }
    function snapshot(value) {
        if (!value || value.schema !== 1 || !Array.isArray(value.operations)
            || !value.operations.every(r => tracker.valid(r))) {
            tracker.known = false;
            return false;
        }
        // Missing information cannot erase an unresolved operation.
        if (tracker.records.some(r => !tracker.terminal(r.phase)
            && !value.operations.some(v => v.operation_id === r.id))) {
            tracker.known = false;
            return false;
        }
        const ids = value.operations.map(r => r.operation_id);
        if (ids.some((id, index) => ids.indexOf(id) !== index)) {
            tracker.known = false;
            return false;
        }
        tracker.known = true;
        // Load the whole snapshot before checking inventory: an older
        // success must not borrow the state reached by a newer operation.
        for (const record of value.operations.slice().sort((a, b) => a.created_at - b.created_at)) {
            if (!tracker.apply(record, record.operation_id, true)) {
                tracker.known = false;
                return false;
            }
        }
        tracker.reconcile();
        return true;
    }
    function reconcile() {
        if (!tracker.known) return;
        for (const original of tracker.records) {
            if (original.phase !== "verifying") continue;
            const record = Object.assign({}, original);
            const newer = tracker.records.some(r => r.machine === record.machine
                && r.created > record.created);
            const candidate = tracker.workbench.find(c => c.domain === record.machine);
            const machine = tracker.inventory.find(m => m.name === record.machine);
            // A Workbench candidate is not in the product inventory; its
            // power state comes from the Workbench reading instead.
            const observed = machine ? String(machine.state).toLowerCase()
                : candidate ? String(candidate.runtime).toLowerCase() : "";
            const observedAt = machine ? tracker.inventoryObservedAt : tracker.workbenchObservedAt;
            const needsTransitionProof =
                ["reboot", "power-cycle"].indexOf(record.verb) >= 0;
            // Provisioning creates and starts the domain, so it ends Running.
            const wanted = record.verb === "start" || record.verb === "provision"
                ? "running" : "shut off";

            // Reboot and power-cycle begin and end in Running. A fresh
            // Running inventory observation therefore cannot prove that the
            // requested lifecycle boundary occurred. Until the backend
            // publishes a typed transition proof, execution success is kept
            // explicit and fails closed as unverified presentation state.
            if (record.verb === "usb-allow") {
                // The record names usb:PORT:SCOPE:VVVV:PPPP. Only a USB
                // reading taken after the allow finished, showing that same
                // device authorized at that port, verifies it.
                const parts = String(record.machine).split(":");
                const port = parts.length === 5 ? parts[1] : "";
                const identity = parts.length === 5 ? parts[3] + ":" + parts[4] : "";
                const device = tracker.usb.find(d => d.port === port
                    && d.vendor_id + ":" + d.product_id === identity);
                if (!newer && device
                    && tracker.usbObservedAt >= record.updated
                    && tracker.usbObservedAt <= record.updated + tracker.settlingMs
                    && device.authorized === 1) {
                    record.phase = "completed";
                    record.detail = "Execution succeeded; the device is allowed";
                } else if (newer || tracker.now - record.updated >= tracker.settlingMs) {
                    record.phase = "unverified";
                    record.detail = "Execution succeeded; the USB list did not show the device allowed";
                } else {
                    continue;
                }
            } else if (record.verb === "seal") {
                // A seal leaves the domain shut off; only the Workbench
                // registry, read after it finished, shows the capture.
                if (!newer && candidate
                    && tracker.workbenchObservedAt >= record.updated
                    && tracker.workbenchObservedAt <= record.updated + tracker.settlingMs
                    && candidate.state === "captured") {
                    record.phase = "completed";
                    record.detail = "Execution succeeded; the Workbench shows the capture";
                } else if (newer || tracker.now - record.updated >= tracker.settlingMs) {
                    record.phase = "unverified";
                    record.detail = "Execution succeeded; the Workbench did not show the capture";
                } else {
                    continue;
                }
            } else if (record.verb === "verify-existing") {
                // A verification leaves the power state as it was; only an
                // inventory reading taken after it ended, showing the
                // verified receipt, verifies it.
                if (!newer && observedAt >= record.updated && observedAt <= record.updated + tracker.settlingMs
                    && machine?.provisioning?.status === "verified") {
                    record.phase = "completed";
                    record.detail = "Execution succeeded; the inventory shows the verified receipt";
                } else if (newer || tracker.now - record.updated >= tracker.settlingMs) {
                    record.phase = "unverified";
                    record.detail = "Execution succeeded; the inventory did not show a verified receipt";
                } else {
                    continue;
                }
            } else if (record.verb === "close-access") {
                // Closing access records nothing the inventory could show;
                // only the next verification observes it.
                record.phase = "unverified";
                record.detail = "Execution succeeded; verify again to record the closed access";
            } else if (needsTransitionProof) {
                record.phase = "unverified";
                record.detail =
                    "Execution succeeded; lifecycle transition was not independently verified";
            } else if (!newer && observed.length
                && observedAt >= record.updated
                && observedAt <= record.updated + tracker.settlingMs
                && observed === wanted) {
                record.phase = "completed";
                record.detail =
                    "Execution succeeded; backend state verified: " + wanted;
            } else if (newer || tracker.now - record.updated >= tracker.settlingMs) {
                record.phase = "unverified";
                record.detail =
                    "Execution succeeded; expected machine state was not verified";
            } else {
                continue;
            }
            tracker.publish(record);
            tracker.refreshRequested();
        }
    }
    onInventoryObservedAtChanged: tracker.reconcile()
    onWorkbenchObservedAtChanged: tracker.reconcile()
    onUsbObservedAtChanged: tracker.reconcile()
    onNowChanged: tracker.reconcile()
}
