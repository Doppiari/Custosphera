// HyperLab selected machine (V447-C9.3).
//
// One machine, in the order an operator decides things:
//
//   identity   name, provenance, state, how fresh the observation is
//   Connect    which transport to use, and why one is unavailable
//   Power      start, graceful shutdown, guest reboot
//   Advanced   the operations that do not ask the guest first
//   Details    what the host published, with Unknown where it published
//              nothing
//   Activity   what recent operations actually reported
//
// The latest answer also stands in a strip under the list, so that it is read
// where the operation was asked for and not at the end of the pane.
//
// Availability is never guessed. The reviewed machine bridge answers what
// this machine supports right now and why it does not support the rest, and
// that answer is shown verbatim on the disabled control.
//
// What a press loses is said before it is sent: a stop that deletes what is
// in the Machine, or that does not ask the guest, goes through the shared
// question, which names the Machine and its network.
//
// The pane holds a backend identifier, not a copied machine, so a refreshed
// inventory resolves it again and a removed machine becomes "No longer
// available" instead of a stale object with live-looking buttons.

import QtQuick

Item {
    id: pane

    required property var tokens
    required property var theme
    required property var icons
    required property var shellState
    required property var shellSurfaces
    required property var machineActions
    required property var machine

    property bool showBack: false

    readonly property string identifier:
        pane.shellSurfaces.selectedMachineId

    readonly property bool present: pane.machine !== null

    readonly property string stateWord:
        pane.present
        ? pane.icons.machineStateWord(pane.machine.state)
        : "Unknown"

    // The bridge's answer, as ShellState observed and validated it.
    readonly property var capabilities: pane.shellState.machineCapabilities

    readonly property bool capabilitiesReady:
        pane.capabilities.state === "ok"
        && pane.capabilities.machine === pane.identifier

    readonly property bool capabilitiesUnavailable:
        pane.capabilities.state === "unavailable"
        && pane.capabilities.machine === pane.identifier

    readonly property var operation:
        pane.shellState.latestOperationFor(pane.identifier)

    // The row that asked last on this Machine. The strip that answers takes
    // height from the list, and must not take that row out of sight.
    property Item askedRow: null

    onIdentifierChanged: pane.askedRow = null

    readonly property var diagnostics: pane.shellState.diagnosticsFor(pane.identifier)
    readonly property string diagnosticsSummary: {
        const result = pane.diagnostics;
        if (result.state === "idle") return "No diagnostics collected in this session";
        if (result.state === "collecting" || result.state === "failed") return result.detail;
        return (result.state === "partial" ? "Partial archive" : "Saved archive")
            + " · " + (result.scope === "host-only" ? "host only" : "host and guest")
            + " · " + result.collected + " collected · " + result.unavailable
            + " unavailable · " + result.redactions + " redactions";
    }

    // Presentation never decides availability; ShellState applies the
    // bridge's answer and the currency of every fact it depends on.
    function capability(verb) {
        return pane.shellState.capabilityFor(pane.identifier, verb);
    }

    // A Machine whose definition leases the GPU runs with it or without it
    // (ADR 0019), so it is started one way or the other and has no plain
    // Start. The bridge says which Machine that is; until it has answered
    // for this one, the one Start stands, disabled like every other row.
    readonly property bool gpuCapable: pane.capabilitiesReady
        && pane.capabilities.facts !== null && pane.capabilities.facts.gpuLease === true

    function startsMachine(verb) {
        return verb === "start" || pane.machineActions.gpuStartVerbs.indexOf(verb) >= 0;
    }

    // Whether a Power row is this Machine's: its starts, or the one Start.
    function powerOffered(verb) {
        if (pane.machineActions.gpuStartVerbs.indexOf(verb) >= 0)
            return pane.gpuCapable;

        return verb !== "start" || !pane.gpuCapable;
    }

    // Provisioning as hyperlabctl read it (ADR 0073). A product Machine
    // whose setup is neither finished nor verified still starts and opens
    // Looking Glass: the pane only says so.
    readonly property var provisioning: pane.present ? pane.machine.provisioning : null
    readonly property bool unverified: pane.present && pane.machine.product_managed === true
        && pane.machine.state !== "not-created"
        && pane.provisioning?.status !== "finished" && pane.provisioning?.status !== "verified"

    // What the rows that still work say about such a setup. "Not checked"
    // is one cause only, a Machine with no receipt: a run that stopped half
    // way and a check that ran and failed are not complete, and evidence
    // that cannot be read is unknown.
    readonly property string setupNote: {
        if (!pane.unverified)
            return "";

        if (pane.provisioning?.status === "incomplete")
            return "setup not complete";

        return pane.provisioning?.status === "unknown" && pane.provisioning.receipt === "missing"
            ? "setup not checked" : "setup unknown";
    }
    readonly property bool verifiable: pane.present && pane.machine.state !== "not-created"
        && ["missing", "verification-failed"].includes(pane.provisioning?.receipt)
    // A run that still holds its lock. Its window is the shell's only when
    // the shell started it; a run started in a terminal has that terminal.
    readonly property bool provisioningRunning: pane.present && pane.provisioning?.status === "incomplete"
        && pane.provisioning.running === true
    readonly property bool provisioningWindow: pane.provisioningRunning
        && pane.machineActions.activeOperationFor(pane.identifier)?.verb === "provision"
    readonly property bool accessOpen: pane.verifiable
        && pane.provisioning.receipt === "verification-failed" && pane.provisioning.next === "close-access"

    // hyperlabctl names one check of a verification for the code. The pane
    // reads that label, in a failed check and in the list under Verify, and
    // says the same check in its own words, which are the tile's. Every
    // other label is shown as it is written.
    readonly property var checkWords: ({ "Domain matches spec": "Machine matches its definition" })

    function plainWords(text) {
        let plain = String(text);

        for (const written in pane.checkWords)
            plain = plain.split(written).join(pane.checkWords[written]);

        return plain;
    }

    // The setup check in the shell's words, which are the tile's. The
    // reading calls a check that never ran "not verified": the shell keeps
    // those words for a window whose owner is unknown. A Machine without a
    // domain keeps the reading's own words, except for evidence that cannot
    // be read.
    readonly property string setupWords: {
        const reading = pane.provisioning;

        if (!reading)
            return "";

        const absent = pane.machine.state === "not-created";

        if (reading.status === "unknown") {
            if (reading.receipt !== "missing")
                return "Setup unknown";

            if (!absent)
                return "Setup not checked";
        }

        if (!absent && reading.status === "verified" && reading.asserted === true)
            return "Setup checked · done by hand";

        return typeof reading.text === "string" ? pane.plainWords(reading.text) : "";
    }

    // A disposable Machine keeps nothing of what is in it once it stops
    // (ADR 0018). Only a runtime that matches its record says the disk is
    // discarded; otherwise the loss is possible, not certain.
    readonly property bool throwaway: pane.present && pane.machine.lifecycle === "disposable"
    readonly property bool discards: pane.throwaway
        && pane.machine.runtime_present === true && pane.machine.runtime_drift === false
    readonly property string throwawayLoss: "It is a throwaway Machine: everything in it "
        + (pane.discards ? "is deleted." : "may be deleted.")

    // The graphics card, as the inventory read it. Unread is neither a card
    // nor its absence: a Machine whose runtime is not the recorded one is
    // such a row, and may well hold the card.
    readonly property bool hasCard: pane.present && pane.machine.vfio === true
    readonly property bool cardUnread: pane.present && pane.machine.vfio !== true
        && pane.machine.vfio !== false

    // What the shared question says for this verb on this Machine, or
    // undefined for a verb that is sent at once. A guest reboot is one: it
    // keeps the Machine's process, and with it a disposable disk.
    function question(verb) {
        switch (String(verb)) {
        case "shutdown":
            // Shutting down loses something only on a throwaway Machine.
            if (!pane.throwaway)
                return undefined;

            return {
                "title": "Shut down " + pane.identifier + "?",
                "consequence": pane.throwawayLoss,
                "requiresName": false
            };
        case "force-stop":
            return {
                "title": "Force stop this machine?",
                "consequence": "Force stop cuts power to the guest without asking it to "
                    + "shut down. Unsaved guest data is lost"
                    + (pane.hasCard ? ", and its devices may need to be attached again."
                        : pane.cardUnread
                        ? ". If it has the graphics card, its devices may need to be attached again."
                        : ".")
                    + (pane.throwaway ? " " + pane.throwawayLoss : ""),
                "requiresName": true
            };
        case "close-access":
            return {
                "title": "Close access on this machine?",
                "consequence": "Close access runs the reviewed close-access step on this machine: "
                    + "its guest agent keeps only the calls the host needs, and administration in "
                    + "the guest asks for the account's password when it has one. Verify again "
                    + "afterwards to record it.",
                "requiresName": false
            };
        default:
            return undefined;
        }
    }

    // Stream health (ADR 0045): shown only while the bridge offers to
    // restart this machine's capture, which it does only for a running Linux
    // Looking Glass guest. Checked on a timer while shown, and again after a
    // restart settles.
    readonly property bool streamOffered:
        pane.present && pane.capability("restart-capture").available

    readonly property var streamHealth: pane.shellState.streamHealth

    readonly property var streamSummary: {
        const health = pane.streamHealth;

        if (health.machine !== pane.identifier
            || health.state === "loading"
            || health.state === "idle")
            return { "word": "Checking", "detail": "Asking the guest", "alarm": false };

        if (health.state === "unavailable")
            return { "word": "Unknown", "detail": health.detail, "alarm": true };

        const agent =
            health.agent === "yes"
            ? "guest agent answers"
            : "guest agent does not answer";

        switch (health.health) {
        case "ok":
            // A still desktop probably sends no frame: said, never an alarm.
            if (health.noFrameSeconds >= 0)
                return {
                    "word": "Streaming",
                    "detail": "no new frame for " + health.noFrameSeconds + " s · " + agent,
                    "alarm": false
                };
            return { "word": "Frames arriving", "detail": agent, "alarm": false };
        case "stalled":
            return { "word": "Stalled", "detail": "no frames while the guest is alive · " + agent, "alarm": true };
        case "sender-down":
            return { "word": "Sender stopped", "detail": agent, "alarm": true };
        case "idle":
            return { "word": "No client", "detail": "no Looking Glass window is connected · " + agent, "alarm": false };
        case "starting":
            return { "word": "Starting", "detail": agent, "alarm": false };
        case "guest-unresponsive":
            return { "word": "Guest not answering", "detail": "a capture restart would not help", "alarm": true };
        default:
            return { "word": "Unknown", "detail": agent, "alarm": false };
        }
    }

    // The first check as soon as a restart is offered (a new selection, or a
    // fresh capability answer); then every 15 s while the pane is shown.
    onStreamOfferedChanged: {
        if (pane.streamOffered)
            pane.machineActions.checkStream(pane.identifier);
    }

    Timer {
        interval: 15000
        repeat: true
        running: pane.visible && pane.streamOffered
        onTriggered: pane.machineActions.checkStream(pane.identifier)
    }

    Connections {
        target: pane.machineActions

        function onSettled(verb, machine, phase, detail) {
            if (verb === "restart-capture" && machine === pane.identifier)
                pane.machineActions.checkStream(pane.identifier);
        }
    }

    // Every operation goes through the same request. One with a question
    // stops at the shared confirmation, which captures this exact target.
    function request(verb, row) {
        if (!pane.present)
            return;

        const entry = pane.capability(verb);

        if (!entry.available)
            return;

        pane.askedRow = row;

        if (verb === "diagnostics") {
            pane.machineActions.collectDiagnostics(pane.identifier);
            return;
        }

        // A verb the pane has a question for always stops there; one the
        // transport calls destructive without one is not run.
        const confirmation = pane.question(verb);

        if (confirmation === undefined) {
            if (!pane.machineActions.destructive(verb))
                pane.machineActions.invoke(verb, pane.identifier);
            return;
        }

        pane.shellSurfaces.requestConfirmation({
            "kind": "machine",
            "actionId": verb,
            "targetId": pane.identifier,
            "targetName": pane.identifier,
            "targetProvenance": String(pane.machine.provenance),
            "title": confirmation.title,
            "consequence": confirmation.consequence,
            "confirmLabel": pane.machineActions.labelFor(verb),
            "requiresName": confirmation.requiresName,
            "generation": pane.shellState.machinesGeneration
        });
    }

    Rectangle {
        anchors.fill: parent
        color: pane.theme.mantle
    }

    FocusFollow {
        id: follow
        flickable: viewport
    }

    Flickable {
        id: viewport

        // The height before the last change.
        property real heldHeight: 0

        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: answer.top
        contentWidth: width
        contentHeight: column.implicitHeight + pane.tokens.spaceXl * 2
        interactive: contentHeight > height
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        // Only a row that was in view: the user may have scrolled away from
        // it before the answer came.
        onHeightChanged: {
            const before = viewport.heldHeight;
            const row = pane.askedRow;

            viewport.heldHeight = viewport.height;

            if (row === null || viewport.height >= before)
                return;

            const y = row.mapToItem(viewport.contentItem, 0, 0).y;

            if (y < viewport.contentY + before && y + row.height > viewport.contentY)
                follow.reveal(row);
        }

        Column {
            id: column

            x: pane.tokens.spaceXl
            y: pane.tokens.spaceXl
            width: viewport.width - pane.tokens.spaceXl * 2
            spacing: pane.tokens.spaceLg

            // Header.
            Row {
                width: parent.width
                spacing: pane.tokens.spaceSm

                ShellControl {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: pane.showBack
                    tokens: pane.tokens
                    theme: pane.theme
                    flat: true
                    accessibleName: "Back to the inventory"

                    content: [
                        ShellIcon {
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: pane.tokens
                            text: pane.icons.back
                            color: pane.theme.textSecondary
                        }
                    ]

                    onActivated: pane.shellSurfaces.clearMachineSelection()
                }

                ShellLabel {
                    anchors.verticalCenter: parent.verticalCenter
                    width:
                        parent.width
                        - (pane.showBack ? pane.tokens.controlHeight * 2 : 0)
                        - pane.tokens.controlHeight
                        - pane.tokens.spaceSm * 3
                    tokens: pane.tokens
                    role: "label"
                    text: "Machine"
                    color: pane.theme.textSecondary
                }

                ShellControl {
                    anchors.verticalCenter: parent.verticalCenter
                    tokens: pane.tokens
                    theme: pane.theme
                    flat: true
                    accessibleName: "Close this machine"

                    content: [
                        ShellIcon {
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: pane.tokens
                            text: pane.icons.close
                            color: pane.theme.textSecondary
                        }
                    ]

                    onActivated: pane.shellSurfaces.clearMachineSelection()
                }
            }

            Row {
                objectName: "machine-context-header"
                width: parent.width
                spacing: pane.tokens.spaceSm
                ProvenanceMarker {
                    id: headerMark
                    anchors.verticalCenter: parent.verticalCenter
                    tokens: pane.tokens
                    theme: pane.theme
                    identity: pane.present ? pane.machine.provenance : "unclassified"
                }
                ShellLabel {
                    width: parent.width - headerMark.width - parent.spacing
                    tokens: pane.tokens
                    role: "heading"
                    wrapMode: Text.WrapAnywhere
                    text: pane.identifier
                    color: pane.theme.textPrimary
                }
            }

            ShellLabel {
                width: parent.width
                visible: !pane.present
                tokens: pane.tokens
                role: "body"
                wrapMode: Text.WordWrap
                text:
                    "No longer available. This machine is not in the current "
                    + "inventory, so no operation can be offered for it."
                color: pane.theme.semanticStatusColor("warn")
            }

            Row {
                width: parent.width
                visible: pane.present
                spacing: pane.tokens.spaceLg

                ProvenanceTag {
                    anchors.verticalCenter: parent.verticalCenter
                    tokens: pane.tokens
                    theme: pane.theme
                    identity:
                        pane.present
                        ? String(pane.machine.provenance)
                        : "unclassified"
                }

                StateChip {
                    anchors.verticalCenter: parent.verticalCenter
                    tokens: pane.tokens
                    theme: pane.theme
                    icons: pane.icons
                    state: pane.present ? String(pane.machine.state) : ""
                }
            }

            ShellLabel {
                width: parent.width
                visible: pane.present
                tokens: pane.tokens
                role: "meta"
                text:
                    "Observed "
                    + pane.shellState.observedText(
                        pane.shellState.machinesObservedAt
                    )
                    + " · "
                    + pane.shellState.observedAge(
                        pane.shellState.machinesObservedAt
                    )
                color: pane.theme.textQuiet
            }

            ShellDivider {
                width: parent.width
                vertical: false
                tokens: pane.tokens
                theme: pane.theme
            }

            // Connect.
            // An unavailable answer always carries its cause (ShellState):
            // show it here, never a generic substitute. A shell older than
            // the installed desktop says so first: that is the cause to fix.
            SectionHeader {
                objectName: "machine-connect-header"
                width: parent.width
                visible: pane.present
                tokens: pane.tokens
                theme: pane.theme
                label: "Connect"
                description:
                    pane.shellState.shellOutdated
                    ? pane.shellState.shellOutdatedNotice
                    : pane.present && pane.machine.state === "not-created"
                    ? pane.capability("console").reason
                    : pane.capabilitiesReady
                    ? "Ways to open this Machine now"
                    : (
                        pane.capabilitiesUnavailable
                        ? "Unavailable: " + String(pane.capabilities.detail)
                        : "Checking what this machine supports"
                      )
            }

            Column {
                width: parent.width
                visible: pane.present
                spacing: 2

                Repeater {
                    model: pane.machineActions.connectVerbs

                    delegate: PanelRow {
                        id: connectRow

                        required property var modelData

                        readonly property var entry: pane.capability(modelData)

                        objectName: "machine-connect-" + modelData
                        width: parent.width
                        tokens: pane.tokens
                        theme: pane.theme
                        glyph:
                            modelData === "console"
                            ? pane.icons.consoleTransport
                            : pane.icons.connect
                        readonly property bool connected:
                            pane.machineActions.connectionActive(
                                pane.identifier,
                                modelData
                            )

                        // A VFIO guest's console is its emulated display:
                        // real for boot and login, not where its desktop is.
                        readonly property bool recoveryConsole:
                            modelData === "console"
                            && entry.display === "emulated-recovery"

                        title:
                            recoveryConsole
                            ? "Recovery console"
                            : pane.machineActions.labelFor(modelData)
                        interactive: true
                        enabled: entry.available && !connected
                        disabledReason:
                            connected ? "Already open" : entry.reason
                        hint:
                            recoveryConsole
                            ? (connected
                                ? "open now · emulated display"
                                : "boot and login · desktop is on Looking Glass or the GPU output")
                            : (connected ? "open now"
                                : modelData === "looking-glass" && pane.unverified
                                ? pane.setupNote : "open")

                        onActivated: pane.request(modelData, connectRow)
                    }
                }
            }

            ShellDivider {
                width: parent.width
                visible: pane.present
                vertical: false
                tokens: pane.tokens
                theme: pane.theme
            }

            // Stream.
            SectionHeader {
                width: parent.width
                visible: pane.streamOffered
                tokens: pane.tokens
                theme: pane.theme
                label: "Stream"
                description: "Looking Glass frames, read from the guest's sender"
            }

            Column {
                width: parent.width
                visible: pane.streamOffered
                spacing: 2

                PanelRow {
                    objectName: "machine-stream-health"
                    width: parent.width
                    tokens: pane.tokens
                    theme: pane.theme
                    glyph: pane.streamSummary.alarm ? pane.icons.warning : pane.icons.connect
                    tone: pane.streamSummary.alarm ? "danger" : "neutral"
                    title: pane.streamSummary.word
                    hint: pane.streamSummary.detail
                }

                Repeater {
                    model: pane.machineActions.streamVerbs

                    delegate: PanelRow {
                        id: streamRow

                        required property var modelData

                        readonly property var entry: pane.capability(modelData)

                        objectName: "machine-stream-" + modelData
                        width: parent.width
                        tokens: pane.tokens
                        theme: pane.theme
                        glyph: pane.icons.restart
                        title: pane.machineActions.labelFor(modelData)
                        interactive: true
                        enabled: entry.available
                        busy: pane.machineActions.busyFor(pane.identifier)
                        disabledReason: entry.reason
                        hint: "sender and portals · the guest keeps running"

                        onActivated: pane.request(modelData, streamRow)
                    }
                }
            }

            ShellDivider {
                width: parent.width
                visible: pane.streamOffered
                vertical: false
                tokens: pane.tokens
                theme: pane.theme
            }

            // Power.
            SectionHeader {
                width: parent.width
                visible: pane.present
                tokens: pane.tokens
                theme: pane.theme
                label: "Power"
                description: "Lifecycle the guest is asked to cooperate with"
            }

            Column {
                width: parent.width
                visible: pane.present
                spacing: 2

                Repeater {
                    model: pane.machineActions.powerVerbs

                    delegate: PanelRow {
                        id: powerRow

                        required property var modelData

                        readonly property var entry: pane.capability(modelData)
                        // A row that is not this Machine's is off the screen
                        // and cannot be reached.
                        readonly property bool offered: pane.powerOffered(modelData)

                        objectName: "machine-power-" + modelData
                        width: parent.width
                        visible: offered
                        tokens: pane.tokens
                        theme: pane.theme
                        glyph: modelData === "reboot" ? pane.icons.restart : pane.icons.power
                        title: pane.machineActions.labelFor(modelData)
                        interactive: true
                        enabled: offered && entry.available
                        busy: pane.machineActions.busyFor(pane.identifier)
                        disabledReason: entry.reason
                        hint: pane.startsMachine(modelData) && pane.unverified
                            ? pane.setupNote : "run"

                        onActivated: pane.request(modelData, powerRow)
                    }
                }
            }

            // Advanced. Kept separate, because these do not ask the guest.
            SectionHeader {
                width: parent.width
                visible: pane.present
                tokens: pane.tokens
                theme: pane.theme
                label: "Advanced"
                description: "Operations the guest cannot negotiate"
            }

            Column {
                width: parent.width
                visible: pane.present
                spacing: 2

                Repeater {
                    model: pane.machineActions.advancedVerbs

                    delegate: PanelRow {
                        id: advancedRow

                        required property var modelData

                        readonly property var entry: pane.capability(modelData)

                        objectName: "machine-advanced-" + modelData
                        width: parent.width
                        tokens: pane.tokens
                        theme: pane.theme
                        glyph: pane.icons.warning
                        title: pane.machineActions.labelFor(modelData)
                        tone: "danger"
                        interactive: true
                        enabled: entry.available
                        busy: pane.machineActions.busyFor(pane.identifier)
                        disabledReason: entry.reason
                        hint: "confirmation required"

                        onActivated: pane.request(modelData, advancedRow)
                    }
                }
            }

            ShellDivider {
                width: parent.width
                visible: pane.present
                vertical: false
                tokens: pane.tokens
                theme: pane.theme
            }

            // Diagnostics are explicit and local. Selection and refresh only
            // read capability advice; neither starts collection.
            SectionHeader {
                width: parent.width
                tokens: pane.tokens
                theme: pane.theme
                label: "Private diagnostics"
                description: "Running: host and guest sources · shut off: host only"
            }

            PanelRow {
                id: diagnosticsRow
                objectName: "machine-collect-diagnostics"
                readonly property var entry: pane.capability("diagnostics")
                width: parent.width
                tokens: pane.tokens
                theme: pane.theme
                glyph: pane.icons.consoleTransport
                title: "Collect diagnostics"
                interactive: true
                enabled: pane.present && entry.available && !pane.machineActions.diagnosticsBusy
                busy: pane.machineActions.diagnosticsBusy
                disabledReason: pane.machineActions.diagnosticsBusy
                    ? "A diagnostics collection is already running" : entry.reason
                hint: "up to 12½ minutes"
                onActivated: pane.request("diagnostics", diagnosticsRow)
            }

            ShellLabel {
                objectName: "machine-diagnostics-summary"
                width: parent.width
                tokens: pane.tokens
                role: "body"
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: pane.diagnosticsSummary
                color: pane.theme.textPrimary
            }

            ShellLabel {
                objectName: "machine-diagnostics-path"
                width: parent.width
                tokens: pane.tokens
                role: "mono"
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
                text: pane.diagnostics.archive
                visible: text.length > 0
                color: pane.theme.textPrimary
            }

            ShellLabel {
                width: parent.width
                tokens: pane.tokens
                role: "meta"
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: "The archive stays local. Review it before sharing; redaction is not publication clearance. Guest logs remain untrusted content."
                color: pane.theme.textQuiet
            }

            // Details.
            SectionHeader {
                width: parent.width
                visible: pane.present
                tokens: pane.tokens
                theme: pane.theme
                label: "Details"
            }

            ShellLabel {
                objectName: "machine-provisioning-details"
                width: parent.width
                tokens: pane.tokens
                role: "body"
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                readonly property var reading: pane.provisioning
                readonly property bool absent: pane.present && pane.machine.state === "not-created"
                readonly property string guidance: absent && !["matching", "missing"].includes(pane.machine.projection)
                    ? "Check the definition file of this Machine" : ""
                // The provisioner runs only in the reviewed checkout; its
                // path is the operator's and is never printed here.
                // A run in progress has no next command.
                readonly property string command: {
                    if (pane.provisioningRunning) return "";
                    if (absent) {
                        if (pane.machine.projection === "missing")
                            return "hyperlabctl machine project " + pane.identifier;
                        if (pane.machine.projection !== "matching") return "";
                        const start = "privatestack-machine-provision " + pane.identifier;
                        const hint = pane.machine.create_command;
                        if (typeof hint === "string" && (hint === start || hint.endsWith(" && " + start)))
                            return "cd <checkout> && " + start;
                        return "";
                    }
                    const hint = reading?.resume;
                    if (typeof hint !== "string") return "";
                    if (["hyperlabctl machine verify-existing " + pane.identifier,
                         "hyperlabctl machine verify-existing " + pane.identifier + " --asserted-earlier-steps",
                         "hyperlabctl machine close-access " + pane.identifier].includes(hint))
                        return hint;
                    // Earlier inventories prefixed the command with an absolute cd.
                    const match = /(?:^| && )privatestack-machine-provision ([a-z0-9-]+)( --from [1-9][0-9]*)?$/.exec(hint);
                    if (!match || match[1] !== pane.identifier) return "";
                    return "cd <checkout> && privatestack-machine-provision " + pane.identifier + (match[2] || "");
                }
                // From step 2 on the provisioner reads the guest through its
                // agent, and no step starts a domain that is shut off.
                readonly property string condition: pane.present && pane.machine.state === "shut off"
                    && / --from ([2-9]|[1-9][0-9]+)$/.test(command) ? "Start " + pane.identifier + ", then resume:" : ""
                readonly property string summary: pane.provisioningRunning
                    ? pane.plainWords(reading.text).replace("Provisioning incomplete: ", "Provisioning: ")
                    : pane.setupWords
                text: [summary, guidance, condition, command].filter(Boolean).join("\n")
                visible: text.length > 0
                color: pane.theme.textPrimary
            }

            PanelRow {
                objectName: "machine-provisioning-operation"
                width: parent.width
                tokens: pane.tokens
                theme: pane.theme
                glyph: pane.icons.consoleTransport
                title: "Open operation window"
                hint: "attach"
                visible: pane.provisioningRunning
                enabled: pane.provisioningWindow
                disabledReason: "The shell tracks no operation window for this run"
                interactive: true
                onActivated: pane.machineActions.viewOperation(pane.identifier)
            }

            // The one sentence a verification records when it finds the
            // access open; close-access is the next action.
            ShellLabel {
                objectName: "machine-access-finding"
                width: parent.width
                tokens: pane.tokens
                role: "body"
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                visible: pane.accessOpen && text.length > 0
                text: pane.accessOpen && typeof pane.provisioning.reason === "string" ? pane.provisioning.reason : ""
                color: pane.theme.semanticStatusColor("warn")
            }

            PanelRow {
                id: closeAccessRow
                objectName: "machine-close-access"
                readonly property var entry: pane.capability("close-access")
                width: parent.width
                tokens: pane.tokens
                theme: pane.theme
                glyph: pane.icons.warning
                tone: "danger"
                title: pane.machineActions.labelFor("close-access")
                hint: "asks to confirm"
                visible: pane.accessOpen
                enabled: visible && entry.available && !pane.machineActions.busyFor(pane.identifier)
                disabledReason: entry.reason
                interactive: true
                onActivated: pane.request("close-access", closeAccessRow)
            }

            PanelRow {
                id: verifyRow
                objectName: "machine-verify-provisioning"
                readonly property var entry: pane.capability("verify-existing")
                width: parent.width
                tokens: pane.tokens
                theme: pane.theme
                title: pane.machineActions.labelFor("verify-existing")
                hint: "password needed"
                visible: pane.verifiable
                enabled: visible && entry.available && !pane.machineActions.busyFor(pane.identifier)
                disabledReason: entry.reason
                interactive: true
                onActivated: pane.request("verify-existing", verifyRow)
            }

            ShellLabel {
                objectName: "machine-verify-explanation"
                width: parent.width
                tokens: pane.tokens
                role: "meta"
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                visible: pane.verifiable
                // The checks come from hyperlabctl's reading of this record;
                // a list it did not give is not invented here.
                readonly property var checks: pane.provisioning?.checks
                readonly property bool listed: Array.isArray(checks) && checks.length > 0
                    && checks.every(check => typeof check === "string" && check.length > 0 && !/[\r\n]/.test(check))
                text: (listed ? "Verify checks: " + checks.map(pane.plainWords).join(", ") + ". "
                       : "Verify runs the read-only checks a provisioning ends with. ")
                    + "When every check passes, it records the earlier steps as set up by hand. "
                    + "It asks for the administrator password."
                color: pane.theme.textQuiet
            }

            Grid {
                id: details

                // Labels take a fixed column; values get the rest and wrap,
                // so a long network list or name never runs out of the pane.
                readonly property real labelWidth: 88
                readonly property real valueWidth:
                    Math.max(0, details.width - details.labelWidth - details.columnSpacing)

                width: parent.width
                visible: pane.present
                columns: 2
                columnSpacing: pane.tokens.spaceMd
                rowSpacing: pane.tokens.spaceSm

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "Control"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WordWrap
                    tokens: pane.tokens
                    role: "body"
                    text: {
                        if (!pane.present)
                            return "";

                        if (pane.machine.managed === true)
                            return pane.shellState.productName + " manages it";

                        return pane.machine.managed === false
                            ? pane.shellState.productName + " does not manage it"
                            : "Unknown";
                    }
                    color: pane.theme.textPrimary
                }

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "OS"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WordWrap
                    tokens: pane.tokens
                    role: "body"
                    text:
                        pane.present && typeof pane.machine.os === "string"
                        && pane.machine.os.length > 0
                        ? String(pane.machine.os)
                        : "Unknown"
                    color: pane.theme.textPrimary
                }

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "Lifecycle"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WordWrap
                    tokens: pane.tokens
                    role: "body"
                    text:
                        pane.present && pane.machine.lifecycle
                        ? String(pane.machine.lifecycle)
                        : "Unknown"
                    color: pane.theme.textPrimary
                }

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "Memory"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WrapAnywhere
                    tokens: pane.tokens
                    role: "mono"
                    text:
                        pane.present && typeof pane.machine.memory_mb === "number"
                        ? pane.machine.memory_mb + " MiB allocated"
                        : "Unknown"
                    color: pane.theme.textPrimary
                }

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "vCPU"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WrapAnywhere
                    tokens: pane.tokens
                    role: "mono"
                    text:
                        pane.present && typeof pane.machine.vcpus === "number"
                        ? pane.machine.vcpus + " allocated"
                        : "Unknown"
                    color: pane.theme.textPrimary
                }

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "Networks"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WrapAnywhere
                    tokens: pane.tokens
                    role: "mono"
                    text: {
                        if (!pane.present)
                            return "";

                        const networks = pane.machine.networks;

                        if (networks === null || networks === undefined)
                            return "Unknown";

                        return networks.length > 0
                            ? pane.theme.networkLabels(networks)
                            : "None";
                    }
                    color: pane.theme.textPrimary
                }

                ShellLabel { width: details.labelWidth; tokens: pane.tokens; role: "meta"; text: "GPU"; color: pane.theme.textQuiet }
                ShellLabel {
                    width: details.valueWidth
                    wrapMode: Text.WordWrap
                    tokens: pane.tokens
                    role: "body"
                    text: pane.present ? String(pane.machine.gpu) : ""
                    color: pane.theme.textPrimary
                }
            }

            ShellLabel {
                width: parent.width
                visible:
                    pane.present
                    && pane.machine.blocked !== null
                    && pane.machine.blocked !== undefined
                tokens: pane.tokens
                role: "meta"
                wrapMode: Text.WordWrap
                text:
                    pane.present && pane.machine.blocked
                    ? "Cannot start: the host reports "
                        + pane.machine.blocked.short_mb
                        + " MiB short of this allocation."
                    : ""
                color: pane.theme.semanticStatusColor("warn")
            }

            ShellDivider {
                width: parent.width
                visible: pane.operation !== null
                vertical: false
                tokens: pane.tokens
                theme: pane.theme
            }

            // Activity. What the bridge actually reported, never what the
            // interface hoped it would report.
            SectionHeader {
                width: parent.width
                visible: pane.operation !== null
                tokens: pane.tokens
                theme: pane.theme
                label: "Activity"
            }

            ActionFeedback {
                width: parent.width
                visible: pane.operation !== null
                tokens: pane.tokens
                theme: pane.theme
                record: pane.operation
            }

            PanelRow {
                width: parent.width
                // Details already offers the window of a provisioning.
                visible: pane.machineActions.activeOperationFor(pane.identifier) !== null
                    && !pane.provisioningWindow
                tokens: pane.tokens
                theme: pane.theme
                glyph: pane.icons.consoleTransport
                title: "Open operation window"
                interactive: true
                enabled: true
                busy: false
                disabledReason: ""
                hint: "attach"

                onActivated: pane.machineActions.viewOperation(pane.identifier)
            }

            ShellLabel {
                width: parent.width
                visible:
                    pane.present
                    && typeof pane.machine.managed === "boolean"
                tokens: pane.tokens
                role: "meta"
                wrapMode: Text.WordWrap
                text:
                    pane.present && pane.machine.managed === true
                    ? "Power operations for this Machine run as recorded operations of "
                        + pane.shellState.productName + "; their window only shows them."
                    : pane.shellState.productName + " does not manage this Machine: "
                        + "its power operations go directly to the host."
                color: pane.theme.textQuiet
            }
        }
    }

    // The latest answer, always in sight. Activity keeps the same record with
    // its whole detail.
    Item {
        id: answer

        objectName: "machine-answer-strip"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        visible: pane.operation !== null
        height: pane.operation !== null
            ? latest.implicitHeight + pane.tokens.spaceMd * 2 : 0

        ShellDivider {
            anchors.left: parent.left
            anchors.right: parent.right
            vertical: false
            tokens: pane.tokens
            theme: pane.theme
        }

        ActionFeedback {
            id: latest

            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.leftMargin: pane.tokens.spaceXl
            anchors.rightMargin: pane.tokens.spaceXl
            anchors.topMargin: pane.tokens.spaceMd
            tokens: pane.tokens
            theme: pane.theme
            record: pane.operation
            detailLines: 2
        }
    }
}
