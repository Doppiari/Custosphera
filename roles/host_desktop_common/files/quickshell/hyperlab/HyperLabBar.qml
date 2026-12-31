// HyperLab top rail (V447-C9.3).
//
// The rail is shell chrome: an opaque surface running edge to edge with one
// hairline beneath it. Inside the 37-unit reserve it answers three
// questions, in three bounded regions:
//
//   left    where am I          identity, compositor workspaces
//   centre  when, and on what   the clock, the focused host surface
//   right   what is the host doing   focus, GPU, system readouts
//
// One more question is answered on both sides at once: where am I typing?
// The core of the product glyph and the focus item follow the Machine that
// owns the focused window (ADR 0064), from ShellState.focusedMachine.
//
// The side regions are bounded, so the clock keeps the display centre while
// there is room for it and the rail reduces in a defined order rather than
// colliding: the context elides, the date goes, the wordmark collapses to
// the mark, and workspace chips fold into a counted overflow.
//
// Presentation only. Data arrives from ShellState, actions leave through
// ShellActions, surfaces are summoned through ShellSurfaces, and no
// compositor, hypervisor or privileged call exists here.

import Quickshell
import Quickshell.Wayland
import QtQuick

PanelWindow {
    id: bar

    visible: bar.shellSurfaces.topRailVisible

    required property var tokens
    required property var theme
    required property var icons
    required property var shellState
    required property var shellActions
    required property var shellSurfaces

    property var modelData

    screen: modelData

    readonly property string outputName:
        bar.screen ? String(bar.screen.name) : ""

    // Reduction thresholds, in logical units of available rail width.
    readonly property bool wideRail: bar.width >= 1280
    readonly property bool mediumRail: bar.width >= 1000
    readonly property bool narrowRail: bar.width < 820

    // The bar core (ADR 0064): the palette colour of the host or of the
    // Machine that has focus; hollow, in the neutral outline tone, while
    // focus cannot be placed. A new colour fades in from the rail, never
    // through another hue, and only when the proven colour differs from the
    // last one drawn. Every re-validation of the same window, on each focus
    // event and on the adapter's 30-second heartbeat, still reads unrecognised
    // until the resolver answers again: only a fresh answer restores an
    // identity. Reduced motion makes the fade instant.
    //
    // The core and the focus item read this one answer, so they never
    // disagree: an incomplete domain palette or an unknown identity makes
    // a host or Machine answer unrecognised for both.
    readonly property var focusedMachine: {
        const answer = bar.shellState.focusedMachine;

        if (answer.kind !== "host" && answer.kind !== "machine")
            return answer;

        if (bar.theme.provenanceAvailable
            && bar.theme.knownProvenance(String(answer.identity)))
            return answer;

        return {
            "kind": "unknown",
            "identity": "",
            "name": "",
            "machineState": "",
            "words": "Unknown",
            "reason": "The palette cannot display the focused identity"
        };
    }

    readonly property bool coreKnown:
        bar.focusedMachine.kind === "host" || bar.focusedMachine.kind === "machine"

    readonly property string coreIdentity:
        bar.coreKnown ? String(bar.focusedMachine.identity) : ""

    readonly property color coreTone:
        bar.coreKnown
        ? bar.theme.provenanceColor(bar.coreIdentity)
        : bar.theme.textPrimary

    property color coreFill: bar.theme.textPrimary
    property real coreLevel: 1

    function followCore() {
        if (!bar.coreKnown || Qt.colorEqual(bar.coreTone, bar.coreFill))
            return;

        bar.coreFill = bar.coreTone;
        coreFade.stop();

        if (bar.tokens.reducedMotion) {
            bar.coreLevel = 1;
            return;
        }

        bar.coreLevel = 0;
        coreFade.start();
    }

    onCoreToneChanged: bar.followCore()
    Component.onCompleted: bar.followCore()

    NumberAnimation {
        id: coreFade

        target: bar
        property: "coreLevel"
        to: 1
        duration: bar.tokens.motionExpand
        easing.type: Easing.OutCubic
    }

    anchors {
        top: true
        left: true
        right: true
    }

    implicitHeight: bar.tokens.barHeight
    exclusiveZone: bar.tokens.barHeight
    color: "transparent"

    WlrLayershell.namespace: "hyperlab-bar"

    Rectangle {
        id: barChrome

        anchors.fill: parent
        color: bar.theme.rail

        Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            height: 1
            color: bar.theme.hairline
        }

        // Share the space between the workspace strip and focus after the
        // fixed readouts, clock and gaps. Neither flexible item's current
        // width enters this budget, so they can resize independently.
        readonly property real workspaceAndFocusWidth:
            bar.width - rightGroup.anchors.rightMargin - leftGroup.x - workspaceStrip.x
            - contextCluster.clockWidth - (bar.narrowRail ? bar.tokens.spaceXs : bar.tokens.spaceXl)
            - bar.tokens.spaceXs - rightGroup.fixedWidth

        // Where am I.
        Row {
            id: leftGroup

            anchors.left: parent.left
            anchors.leftMargin: bar.tokens.gapOuter - bar.tokens.spaceSm
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: -1
            spacing: bar.narrowRail ? bar.tokens.spaceXs : bar.tokens.spaceMd

            IdentityMark {
                objectName: "rail-identity"
                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
                core:
                    bar.coreKnown
                    ? bar.theme.alpha(bar.coreFill, bar.coreLevel)
                    : bar.theme.textPrimary
                coreHollow: !bar.coreKnown
                productName: bar.shellState.productName
                productByline: bar.shellState.productByline
                wordmarkVisible: bar.mediumRail
                subtitleVisible: false

                onLauncherRequested: {
                    bar.shellSurfaces.openWorkspace("machines");
                    // The inventory, not a form left open. A creation in
                    // flight keeps its form.
                    bar.shellSurfaces.closeCreateForm();
                }

                onDiagnosticsRequested: {
                    bar.shellSurfaces.openWorkspace("diagnostics");
                }

                onControlCenterRequested: {
                    bar.shellSurfaces.openWorkspace("controls");
                }
            }

            ShellDivider {
                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
            }

            WorkspaceStrip {
                id: workspaceStrip

                objectName: "rail-workspaces"
                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
                payload: bar.shellState.workspacePayload
                sourceState:
                    bar.shellState.sourceState(
                        bar.shellState.workspaceSourceState,
                        bar.shellState.workspaceObservedAt
                    )
                maximumMessageWidth: barChrome.workspaceAndFocusWidth - focusBadge.minimumWidth
                // Reserve the measured clock and its gaps before allocating
                // chips. Overflow needs its own width when not all observed
                // workspaces fit; it is additional to the visible slots.
                maximumSlots: {
                    const limit = bar.wideRail ? 9 : (bar.mediumRail ? 6 : 4);
                    const available = Math.floor(barChrome.workspaceAndFocusWidth - focusBadge.width);
                    const slots = Math.min(limit, Math.floor(available / bar.tokens.workspaceSlot));

                    if (workspaceStrip.observedWorkspaces.length <= slots)
                        return Math.max(1, slots);

                    return Math.max(1, Math.min(limit, Math.floor(
                        (available - bar.tokens.workspaceOverflow) / bar.tokens.workspaceSlot
                    )));
                }

                onWorkspaceRequested: slot => {
                    bar.shellActions.invokeWorkspace(slot);
                }
            }
        }

        // Host state.
        Row {
            id: rightGroup

            anchors.right: parent.right
            anchors.rightMargin: bar.tokens.gapOuter - bar.tokens.spaceSm
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: -1
            // Controls retain their own padding; release the extra gaps on
            // narrow rails so focus words and unavailable readouts still fit.
            spacing: bar.narrowRail ? 0 : bar.tokens.spaceSm

            readonly property real fixedWidth:
                (panic.visible ? panic.width + spacing : 0)
                + (gpu.visible ? gpu.width + spacing : 0)
                + divider.width + systemCluster.width + controls.width + 3 * spacing

            // The emergency stop (ADR 0047) is never hidden while engaged:
            // it is the first thing on the host side of every rail, and it
            // opens Machines, where Restore is.
            ShellControl {
                id: panic

                objectName: "rail-panic"
                anchors.verticalCenter: parent.verticalCenter
                visible: bar.shellState.panicEngaged
                height: bar.tokens.controlHeight
                tokens: bar.tokens
                theme: bar.theme
                flat: true
                accessibleName: "Emergency stop: Machines paused, networks cut"

                content: [
                    ShellIcon {
                        anchors.verticalCenter: parent.verticalCenter
                        tokens: bar.tokens
                        text: bar.icons.warning
                        color: bar.theme.semanticStatusColor("error")
                    },

                    ShellLabel {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: !bar.narrowRail
                        tokens: bar.tokens
                        role: "meta"
                        text: "Emergency stop"
                        color: bar.theme.semanticStatusColor("error")
                    }
                ]

                onActivated: bar.shellSurfaces.openWorkspace("machines")
            }

            // Where am I typing, in shape and words. Always shown: it is the
            // answer the core gives in colour.
            ProvenanceBadge {
                id: focusBadge

                objectName: "provenance-badge"
                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
                icons: bar.icons
                provenance: bar.shellState.focusedProvenance
                machine: bar.focusedMachine
                maximumWidth: barChrome.workspaceAndFocusWidth - workspaceStrip.minimumWidth
                oneLine: bar.wideRail

                onDetailsRequested: {
                    bar.shellSurfaces.openWorkspacePage(
                        "diagnostics",
                        "overview"
                    );
                }
            }

            GpuBadge {
                id: gpu

                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
                icons: bar.icons
                payload: bar.shellState.gpuPayload
                claim: bar.shellState.trustClaim
                claimState: bar.shellState.trustClaimState
                compact: bar.narrowRail
                ownership: bar.shellState.gpuOwnership
                sourceState:
                    bar.shellState.sourceState(
                        bar.shellState.gpuSourceState,
                        bar.shellState.gpuObservedAt
                    )

                onDetailsRequested: {
                    bar.shellSurfaces.openWorkspacePage(
                        "diagnostics",
                        "isolation"
                    );
                }
            }

            ShellDivider {
                id: divider

                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
            }

            SystemCluster {
                id: systemCluster

                objectName: "rail-system"
                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
                icons: bar.icons
                audioPayload: bar.shellState.audioPayload
                audioLevel: bar.shellState.audioLevel
                batteryPayload: bar.shellState.batteryPayload
                batteryPresence: bar.shellState.batteryPresence
                networkPayload: bar.shellState.networkPayload
                selected: bar.shellSurfaces.systemPanelOpen

                attentionClass:
                    bar.theme.worstStatusClass(
                        bar.shellState.secondaryPayloads
                    )

                onPanelRequested: {
                    bar.shellSurfaces.toggleSystemPanel(bar.outputName);
                }

                onVolumeUpRequested: {
                    bar.shellSurfaces.showActionOsd(
                        "audio",
                        "audio-volume-up",
                        bar.shellActions.invoke("audio-volume-up"),
                        bar.outputName
                    );
                }

                onVolumeDownRequested: {
                    bar.shellSurfaces.showActionOsd(
                        "audio",
                        "audio-volume-down",
                        bar.shellActions.invoke("audio-volume-down"),
                        bar.outputName
                    );
                }
            }

            ControlEntry {
                id: controls

                objectName: "rail-controls"
                anchors.verticalCenter: parent.verticalCenter
                tokens: bar.tokens
                theme: bar.theme
                icons: bar.icons
                selected:
                    bar.shellSurfaces.workspaceOpen
                    && bar.shellSurfaces.workspaceView === "controls"

                onActivated: {
                    bar.shellSurfaces.toggleWorkspace("controls");
                }
            }
        }

        // When, and on what. The clock holds the display centre while both
        // side regions still fit beside it; below that the rail reserves a
        // centre block instead of letting the regions overlap.
        ContextCluster {
            id: contextCluster

            readonly property real widestSide:
                Math.max(leftGroup.width, rightGroup.width)

            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: -1

            tokens: bar.tokens
            theme: bar.theme
            context: bar.shellState.focusedSurface
            clock: bar.shellState.clock
            dateVisible: bar.mediumRail

            // Half the clock sits on each side of the centre.
            centeredClock:
                parent.width / 2 - contextCluster.widestSide
                > contextCluster.clockWidth / 2 + bar.tokens.railClockGuard

            centerX:
                contextCluster.centeredClock
                ? parent.width / 2
                : Math.min(
                    rightGroup.x - bar.tokens.spaceXs - contextCluster.clockWidth / 2,
                    leftGroup.x + leftGroup.width
                        + (bar.narrowRail ? bar.tokens.spaceXs : bar.tokens.spaceXl)
                        + contextCluster.clockWidth / 2
                  )

            maximumContextWidth:
                bar.narrowRail
                ? 0
                : Math.max(
                    0,
                    Math.round(contextCluster.centerX - 48)
                    - (leftGroup.x + leftGroup.width)
                    - bar.tokens.spaceHuge
                )
        }
    }
}
