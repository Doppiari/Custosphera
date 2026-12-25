// HyperLab focus item (ADR 0064).
//
// The bar supplies the same reviewed answer as the product core, on one
// line in every state; only a rail narrower than 1280 pixels may put the
// answer under its key, or an inventory warning under the answer. Only the
// Machine name can elide. The prefix, network
// and any inventory warning stay legible, and the button speaks the full
// focus sentence. Host is the empty desktop, a host window the resolver
// proved reaches no Machine, or the platform's own panel; anything else it
// cannot place reads Not verified, and the reason is in the accessible
// description.

import QtQuick

ShellControl {
    id: badge

    required property var icons
    required property var provenance
    required property real maximumWidth
    // Set by a rail of 1280 pixels or more: everything on one line, the name
    // eliding first.
    property bool oneLine: true
    required property var machine

    signal detailsRequested()

    readonly property bool resolved:
        badge.provenance && badge.provenance.available === true

    readonly property string identity:
        badge.resolved ? String(badge.provenance.identity) : ""

    readonly property string kind:
        badge.machine ? String(badge.machine.kind) : "unknown"

    readonly property string stateWords:
        badge.kind === "machine" && !focusSphere.knownState
        ? (focusSphere.state.length > 0 ? focusSphere.state : "state not confirmed")
        : ""

    readonly property color focusTone: badge.kind === "machine" || badge.kind === "host"
        ? badge.theme.provenanceColor(badge.machine.identity) : badge.theme.textPrimary

    readonly property string networkLabel:
        badge.kind === "machine" ? badge.theme.provenanceLabel(badge.machine.identity) : ""

    readonly property string surfaceLabel: badge.kind === "host" ? "Host" : "Not verified"

    readonly property real paddingWidth: 2 * badge.tokens.controlPadding
    readonly property real keyWidth: focusKey.implicitWidth + badge.tokens.spaceXs
    // The name's share of the navigation width, beside its network. An
    // inventory warning after the network adds to the line, not to the name.
    readonly property real nameLimit: Math.max(badge.tokens.spaceXl,
        badge.tokens.navigationWidth - networkWords.advanceWidth - focusPrefix.implicitWidth)

    // One line in every state where it fits, as it does from 1280 pixels
    // up. On a narrower rail the answer goes under its key, or an inventory
    // warning under the answer. Keep enough name to identify an elided run.
    readonly property bool hasState: badge.stateWords.length > 0
    readonly property real minimumAnswerWidth: networkWords.advanceWidth
        + (badge.kind === "machine" ? Math.min(focusName.implicitWidth, badge.tokens.spaceXxl) : 0)
    // On a narrower rail the warning joins the line only when the whole name
    // fits beside it.
    readonly property bool stateBelow: badge.hasState && !badge.oneLine
        && badge.maximumWidth < badge.paddingWidth + badge.keyWidth + focusName.implicitWidth
            + networkWords.advanceWidth + stateMetrics.advanceWidth
    readonly property real minimumWidth: badge.paddingWidth + (badge.oneLine
        ? badge.keyWidth + badge.minimumAnswerWidth
            + (badge.hasState ? stateMetrics.advanceWidth : 0)
        : badge.hasState
        ? Math.max(badge.keyWidth + badge.minimumAnswerWidth, stateLabel.implicitWidth)
        : Math.max(focusKey.implicitWidth, badge.minimumAnswerWidth))
    readonly property bool stackAnswer: !badge.hasState && !badge.oneLine
        && badge.maximumWidth < badge.paddingWidth + badge.keyWidth + badge.minimumAnswerWidth

    accessibleName: "Focus: " + (badge.kind === "machine"
        ? badge.machine.name + " on network " + badge.networkLabel : badge.surfaceLabel)
    Accessible.description: badge.kind === "machine" ? (badge.machine.machineState || badge.stateWords)
        : (badge.machine ? badge.machine.reason : "")

    border.width: badge.activeFocus ? badge.tokens.focusOutline : badge.tokens.borderSize
    border.color: badge.activeFocus ? badge.theme.focusRing : badge.theme.alpha(badge.focusTone, 0.5)

    // Under the control's hover and press feedback, so a new focus tone
    // takes effect immediately, including while a request is pending.
    Rectangle {
        z: -1
        anchors.fill: parent
        radius: badge.radius
        color: badge.theme.alpha(badge.focusTone, 0.1)
    }

    component FocusLabel: ShellLabel {
        tokens: badge.tokens
        role: "bar"
        // Two lines of bar text fit the rail when a narrow one stacks them, so
        // these carry no space above or below.
        topPadding: 0
        bottomPadding: 0
        elide: Text.ElideNone
        color: badge.theme.textPrimary
    }

    TextMetrics {
        id: networkWords

        font: focusWords.font
        text: badge.kind === "machine" ? " · " + badge.networkLabel : badge.surfaceLabel
    }

    TextMetrics {
        id: stateMetrics

        font: focusWords.font
        text: " · " + badge.stateWords
    }

    implicitHeight: Math.max(badge.tokens.controlHeight, layout.implicitHeight)
    content: [
        Column {
            id: layout

            Grid {
                columns: badge.stackAnswer ? 1 : 2
                columnSpacing: badge.tokens.spaceXs
                verticalItemAlignment: Grid.AlignVCenter

                Row {
                    id: focusKey

                    spacing: badge.tokens.spaceXs

                    FocusLabel {
                        id: focusPrefix

                        objectName: "focus-prefix"
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Focus:"
                    }

                    MachineSphere {
                        id: focusSphere

                        objectName: "focus-sphere"
                        anchors.verticalCenter: parent.verticalCenter
                        theme: badge.theme
                        tokens: badge.tokens
                        size: badge.tokens.iconBar
                        isHost: badge.kind === "host"
                        machineName: badge.kind === "machine" ? String(badge.machine.name) : ""
                        domain:
                            badge.kind === "host"
                            ? "host"
                            : (badge.kind === "machine" ? String(badge.machine.identity) : "")
                        state:
                            badge.kind === "host" || badge.kind === "machine"
                            ? String(badge.machine.machineState)
                            : "unclassified"
                    }
                }

                Row {
                    spacing: 0

                    // Keep the network visible when a long Machine name elides.
                    FocusLabel {
                        id: focusName

                        objectName: "focus-name"
                        anchors.verticalCenter: parent.verticalCenter
                        visible: badge.kind === "machine"
                        width: Math.min(implicitWidth, badge.nameLimit, Math.max(badge.tokens.spaceXxl,
                            badge.maximumWidth - badge.paddingWidth - focusWords.implicitWidth
                            - (badge.stackAnswer ? 0 : badge.keyWidth)))
                        elide: Text.ElideRight
                        text: badge.kind === "machine" ? String(badge.machine.name) : ""
                    }

                    // The network, then any inventory warning, on the same line.
                    FocusLabel {
                        id: focusWords

                        objectName: "focus-words"
                        anchors.verticalCenter: parent.verticalCenter
                        font.weight: badge.kind === "unknown" ? Font.Normal : Font.Medium
                        text:
                            badge.kind === "machine"
                            ? " · " + badge.networkLabel
                              + (badge.hasState && !badge.stateBelow ? " · " + badge.stateWords : "")
                            : badge.surfaceLabel
                    }
                }
            }

            // Only where the line would not fit.
            FocusLabel {
                id: stateLabel

                objectName: "focus-state"
                visible: badge.stateBelow
                text: badge.stateWords
            }
        }
    ]

    onActivated: badge.detailsRequested()
}
