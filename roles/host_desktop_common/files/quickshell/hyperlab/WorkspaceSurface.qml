// HyperLab product workspace (V447-C9.3).
//
// Sfere, Machines, the Control Center and Diagnostics share one compositor-managed
// window, not a permanently mapped layer surface pretending to be an
// application. It is opened deliberately, it takes keyboard focus like any
// other window, it closes back to the quiet desktop, and the compositor
// places, tiles and stacks it with everything else the operator is running.
//
// One destination navigation frame is shared by every view, so the
// product reads as one application. The single
// confirmation dialog lives here too: it belongs to the workspace, so
// leaving the workspace invalidates it.

import Quickshell
import QtQuick

FloatingWindow {
    id: workspace

    required property var tokens
    required property var theme
    required property var icons
    required property var shellState
    required property var shellActions
    required property var machineActions
    required property var shellSurfaces

    readonly property string view: workspace.shellSurfaces.workspaceView

    readonly property var destinations: [
        { "id": "sfere", "label": workspace.shellState.productName, "glyph": workspace.icons.isolation },
        { "id": "machines", "label": "Machines", "glyph": workspace.icons.machines },
        { "id": "controls", "label": "Control Center", "glyph": workspace.icons.controlCenter },
        { "id": "diagnostics", "label": "Diagnostics", "glyph": workspace.icons.diagnostics },
        { "id": "workbench", "label": "Workbench", "glyph": workspace.icons.workbench },
        { "id": "devices", "label": "USB devices", "glyph": workspace.icons.usbDevices }
    ]

    readonly property bool compact:
        workspace.width < workspace.tokens.breakpointMedium

    title: {
        switch (workspace.view) {
        case "sfere":
            return workspace.shellState.productName;
        case "controls":
            return workspace.shellState.productName + " · Control Center";
        case "diagnostics":
            return workspace.shellState.productName + " · Diagnostics";
        case "workbench":
            return workspace.shellState.productName + " · Workbench";
        case "devices":
            return workspace.shellState.productName + " · USB devices";
        default:
            return workspace.shellState.productName + " · Machines";
        }
    }

    implicitWidth: workspace.tokens.workspaceWidth
    implicitHeight: workspace.tokens.workspaceHeight
    minimumSize: Qt.size(
        workspace.tokens.workspaceMinWidth,
        workspace.tokens.workspaceMinHeight
    )

    color: workspace.theme.workspace

    visible: workspace.shellSurfaces.workspaceOpen

    // Closing the window from the compositor is closing the workspace. The
    // coordinator stays the single authority for whether it is open.
    onVisibleChanged: {
        if (!workspace.visible && workspace.shellSurfaces.workspaceOpen)
            workspace.shellSurfaces.closeWorkspace();
    }

    // Re-requesting an open workspace brings the existing window forward
    // through the reviewed compositor route; the window is never hidden and
    // re-shown to steal focus.
    Connections {
        target: workspace.shellSurfaces

        function onWorkspaceRaiseRequested() {
            workspace.shellActions.invoke("workspace-window-focus");
        }

        // Showing the form creates nothing; creating is the form's submit.
        // A creation in flight keeps its form on screen.
        function onCreateFormRequested(open) {
            if (!open && workspace.machineActions.creating)
                return;

            machineStage.creating = open;
        }
    }

    // Any change that could move a confirmation's target out from under it
    // invalidates the dialog rather than letting it execute against
    // something the operator is no longer looking at.
    Connections {
        target: workspace.shellState

        function onMachinesGenerationChanged() {
            workspace.shellSurfaces.invalidateConfirmation(
                workspace.shellState.machinesGeneration
            );
        }

        // A fresh answer that no longer offers the armed operation for the
        // armed target withdraws the dialog.
        function onMachineCapabilitiesChanged() {
            const record = workspace.shellSurfaces.confirmation;

            if (
                record === null
                || record.kind !== "machine"
                || workspace.shellState.machineCapabilities.machine
                    !== record.targetId
                || workspace.shellState.machineCapabilities.state === "loading"
            )
                return;

            if (
                !workspace.shellState.capabilityFor(
                    record.targetId,
                    record.actionId
                ).available
            )
                workspace.shellSurfaces.cancelConfirmation();
        }
    }

    Item {
        anchors.fill: parent
        focus: true

        Keys.onEscapePressed: {
            if (workspace.shellSurfaces.confirmation !== null)
                workspace.shellSurfaces.cancelConfirmation();
            else
                workspace.shellSurfaces.closeWorkspace();
        }

        // Everything behind the confirmation. While a dialog is open it is
        // disabled as a whole: no background control can take focus, be
        // reached with Tab, answer Enter or accept a click.
        Item {
            id: background

            objectName: "workspace-background"
            anchors.fill: parent
            enabled: !confirmationSurface.modal

            // Destination navigation: one strip, always visible, so every
            // destination is reachable from every destination.
            Rectangle {
                id: destinationBar

                anchors.top: parent.top
                anchors.left: parent.left
                anchors.right: parent.right
                height: workspace.tokens.controlHeightLarge
                    + workspace.tokens.spaceMd * 2
                color: workspace.theme.mantle

                Row {
                    anchors.left: parent.left
                    anchors.leftMargin: workspace.tokens.spaceLg
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: workspace.tokens.spaceMd

                    IsolationGlyph {
                        anchors.verticalCenter: parent.verticalCenter
                        size: workspace.tokens.brandMark
                        stroke: workspace.theme.textSecondary
                        core: workspace.theme.textSecondary
                    }

                    Row {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: workspace.tokens.spaceXs

                        Repeater {
                            model: workspace.destinations

                            delegate: ShellControl {
                                required property var modelData

                                height: workspace.tokens.controlHeightLarge
                                tokens: workspace.tokens
                                theme: workspace.theme
                                flat: true
                                selected: modelData.id === workspace.view
                                accessibleName: modelData.label

                                content: [
                                    ShellIcon {
                                        anchors.verticalCenter: parent.verticalCenter
                                        tokens: workspace.tokens
                                        text: modelData.glyph
                                        color:
                                            modelData.id === workspace.view
                                            ? workspace.theme.textPrimary
                                            : workspace.theme.textSecondary
                                    },

                                    ShellLabel {
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: !workspace.compact
                                        tokens: workspace.tokens
                                        role: "body"
                                        text: modelData.label
                                        color:
                                            modelData.id === workspace.view
                                            ? workspace.theme.textPrimary
                                            : workspace.theme.textSecondary
                                    }
                                ]

                                onActivated:
                                    workspace.shellSurfaces.switchWorkspace(
                                        modelData.id
                                    )
                            }
                        }
                    }
                }

                ShellControl {
                    anchors.right: parent.right
                    anchors.rightMargin: workspace.tokens.spaceLg
                    anchors.verticalCenter: parent.verticalCenter

                    height: workspace.tokens.controlHeightLarge
                    tokens: workspace.tokens
                    theme: workspace.theme
                    flat: true
                    accessibleName: "Close workspace"

                    content: [
                        ShellIcon {
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: workspace.tokens
                            text: workspace.icons.close
                            color: workspace.theme.textSecondary
                        }
                    ]

                    onActivated: workspace.shellSurfaces.closeWorkspace()
                }

                Rectangle {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: 1
                    color: workspace.theme.hairline
                }
            }

            // The emergency stop (ADR 0047), above every destination for as
            // long as it is engaged. Restore goes through the shared
            // confirmation with a typed word, and the bridge runs it.
            Rectangle {
                id: panicBanner

                objectName: "panic-banner"
                anchors.top: destinationBar.bottom
                anchors.left: parent.left
                anchors.right: parent.right
                visible: workspace.shellState.panicEngaged
                height: visible ? panicRow.implicitHeight + workspace.tokens.spaceMd * 2 : 0
                color: workspace.theme.mantle

                Accessible.role: Accessible.AlertMessage
                Accessible.name: "Emergency stop: Machines paused, networks cut"

                Rectangle {
                    anchors.left: parent.left
                    anchors.top: parent.top
                    anchors.bottom: parent.bottom
                    width: workspace.tokens.spaceXs
                    color: workspace.theme.semanticStatusColor("error")
                }

                Row {
                    id: panicRow

                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.leftMargin: workspace.tokens.spaceLg
                    anchors.rightMargin: workspace.tokens.spaceLg
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: workspace.tokens.spaceMd

                    ShellIcon {
                        id: panicIcon

                        anchors.verticalCenter: parent.verticalCenter
                        tokens: workspace.tokens
                        text: workspace.icons.warning
                        color: workspace.theme.semanticStatusColor("error")
                    }

                    Column {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - restoreControl.width
                            - panicIcon.width - workspace.tokens.spaceMd * 2
                        spacing: workspace.tokens.spaceXs

                        ShellLabel {
                            width: parent.width
                            tokens: workspace.tokens
                            role: "heading"
                            elide: Text.ElideRight
                            text: "Emergency stop: Machines paused, networks cut"
                            color: workspace.theme.textPrimary
                        }

                        ShellLabel {
                            objectName: "panic-detail"
                            width: parent.width
                            tokens: workspace.tokens
                            role: "meta"
                            wrapMode: Text.Wrap
                            text: workspace.shellState.panicDetail.length > 0
                                ? workspace.shellState.panicDetail
                                : workspace.shellState.panicPausedCount + " paused, "
                                    + workspace.shellState.panicLinksDown
                                    + " network links cut"
                                    + (workspace.shellState.panicEngagedAt > 0
                                        ? " since " + Qt.formatTime(
                                            new Date(workspace.shellState.panicEngagedAt), "HH:mm")
                                        : "")
                                    + ". Restore reconnects and resumes exactly what the stop changed."
                            color: workspace.shellState.panicDetail.length > 0
                                ? workspace.theme.semanticStatusColor("warn")
                                : workspace.theme.textSecondary
                        }
                    }

                    ShellControl {
                        id: restoreControl

                        objectName: "panic-restore"
                        anchors.verticalCenter: parent.verticalCenter
                        tokens: workspace.tokens
                        theme: workspace.theme
                        busy: workspace.shellState.panicRestoring
                        accessibleName: "Restore after the emergency stop"

                        content: [
                            ShellLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: workspace.tokens
                                role: "body"
                                text: workspace.shellState.panicRestoring ? "Restoring" : "Restore"
                                color: workspace.theme.textPrimary
                            }
                        ]

                        onActivated: {
                            workspace.shellSurfaces.requestConfirmation({
                                "kind": "panic",
                                "actionId": "panic-restore",
                                "targetId": "emergency-stop",
                                "targetName": "restore",
                                "title": "Restore after the emergency stop?",
                                "consequence":
                                    "Every Machine the emergency stop paused resumes, and "
                                    + "every network link it cut is reconnected. Machines "
                                    + "that were paused or disconnected before it stay so.",
                                "confirmLabel": "Restore",
                                "requiresName": true,
                                "namePrompt": "Type restore to continue.",
                                "generation": -1
                            });
                        }
                    }
                }

                Rectangle {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: 1
                    color: workspace.theme.hairline
                }
            }

            Item {
                id: viewHost

                anchors.top: panicBanner.bottom
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom

                ShellControl {
                    id: mapControl

                    anchors.top: parent.top
                    anchors.right: parent.right
                    anchors.rightMargin: workspace.tokens.spaceLg
                    tokens: workspace.tokens
                    theme: workspace.theme
                    visible: workspace.view === "sfere" && workspace.shellState.networksViewEnabled
                    height: visible ? implicitHeight : 0
                    accessibleName: selected ? "Return to the existing Sfere view" : "Open Interactive Map"
                    onActivated: selected = !selected

                    content: ShellLabel {
                        tokens: workspace.tokens
                        role: "meta"
                        text: mapControl.selected ? "Sfere overview" : "Interactive Map"
                        color: workspace.theme.textPrimary
                    }
                }

                InteractiveMapSurface {
                    anchors.top: mapControl.bottom
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    visible: mapControl.visible && mapControl.selected
                    theme: workspace.theme
                    shellState: workspace.shellState

                    onMachineRequested: identifier => {
                        machineStage.creating = false;
                        workspace.shellSurfaces.selectMachine(
                            identifier, workspace.shellState.machinesGeneration, false);
                    }
                }

                SfereView {
                    anchors.top: mapControl.bottom
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    visible: workspace.view === "sfere" && (!mapControl.visible || !mapControl.selected)
                    tokens: workspace.tokens
                    theme: workspace.theme
                    shellState: workspace.shellState
                    icons: workspace.icons

                    onMachineRequested: identifier => {
                        machineStage.creating = false;
                        if (identifier.length > 0)
                            workspace.shellSurfaces.selectMachine(
                                identifier, workspace.shellState.machinesGeneration, false);
                        else
                            workspace.shellSurfaces.switchWorkspace("machines");
                    }

                    onCreateRequested: {
                        workspace.shellSurfaces.switchWorkspace("machines");
                        machineStage.creating = true;
                    }
                }

                MachineStage {
                    id: machineStage
                    anchors.fill: parent
                    visible: workspace.view === "machines"

                    tokens: workspace.tokens
                    theme: workspace.theme
                    icons: workspace.icons
                    shellState: workspace.shellState
                    machineActions: workspace.machineActions
                    shellSurfaces: workspace.shellSurfaces

                    // The coordinator reports where the product is, the
                    // Create form included.
                    onCreatingChanged:
                        workspace.shellSurfaces.createFormOpen = machineStage.creating
                }

                ControlCenterView {
                    anchors.fill: parent
                    visible: workspace.view === "controls"

                    tokens: workspace.tokens
                    theme: workspace.theme
                    icons: workspace.icons
                    shellState: workspace.shellState
                    shellActions: workspace.shellActions
                    shellSurfaces: workspace.shellSurfaces
                }

                WorkbenchView {
                    anchors.fill: parent
                    visible: workspace.view === "workbench"

                    tokens: workspace.tokens
                    theme: workspace.theme
                    icons: workspace.icons
                    machineActions: workspace.machineActions
                    shellSurfaces: workspace.shellSurfaces
                }

                DevicesView {
                    anchors.fill: parent
                    visible: workspace.view === "devices"

                    tokens: workspace.tokens
                    theme: workspace.theme
                    icons: workspace.icons
                    machineActions: workspace.machineActions
                    shellSurfaces: workspace.shellSurfaces
                }

                DiagnosticsView {
                    anchors.fill: parent
                    visible: workspace.view === "diagnostics"

                    tokens: workspace.tokens
                    theme: workspace.theme
                    icons: workspace.icons
                    shellState: workspace.shellState
                    shellSurfaces: workspace.shellSurfaces
                }
            }
        }

        ConfirmationSurface {
            id: confirmationSurface

            anchors.fill: parent

            tokens: workspace.tokens
            theme: workspace.theme
            shellSurfaces: workspace.shellSurfaces

            // The captured record is what executes. Routing is the only thing
            // this layer adds, and it adds nothing to the record.
            onConfirmed: record => {
                if (record.kind === "panic") {
                    // Re-read before it runs: a stop that is no longer
                    // engaged has nothing to restore.
                    if (workspace.shellState.panicEngaged)
                        workspace.machineActions.restorePanic();
                    return;
                }

                if (record.kind === "machine") {
                    // Revalidate the captured target, never a new selection:
                    // a machine that is no longer in the inventory is refused
                    // here, and the bridge re-checks everything again.
                    if (workspace.shellState.machineById(record.targetId) === null) {
                        workspace.shellState.recordOperation({
                            "id": "machine:" + record.targetId + ":" + record.actionId,
                            "kind": "machine",
                            "label": workspace.machineActions.labelFor(record.actionId),
                            "target": record.targetId,
                            "phase": "refused",
                            "detail": "The machine is no longer in the inventory"
                        });
                        return;
                    }

                    // A transport that cannot take it now (another power
                    // operation is in flight) is a visible refusal, not a
                    // dialog that closed and did nothing.
                    if (
                        !workspace.machineActions.invoke(
                            record.actionId,
                            record.targetId
                        )
                    ) {
                        workspace.shellState.recordOperation({
                            "id": "machine:" + record.targetId + ":" + record.actionId,
                            "kind": "machine",
                            "label": workspace.machineActions.labelFor(record.actionId),
                            "target": record.targetId,
                            "phase": "refused",
                            "detail": "Another power operation is still running"
                        });
                    }
                    return;
                }

                workspace.shellActions.invoke(record.actionId);
            }
        }
    }
}
