// HyperLab fullscreen frame (ADR 0039).
//
// A fullscreen window covers the rail and loses its border, so nothing
// host-drawn would contradict whatever it shows, including a fake host
// desktop. While the focused window is fullscreen, this ring is drawn
// around its output on the overlay layer, above every window: in the
// network colour of a verified guest viewer, and in the Unknown tone for a
// window the resolver cannot place. A window it proved Host, whose
// processes it read and which reaches no Machine, gets none while that proof
// is fresh, except in Host grey while "Show networks" asks for every answer.
//
// The ring comes by itself for a few seconds, with a short label, when a
// window becomes fullscreen, gets the focus or changes its answer; the
// keyboard light tells the network in between. It stays while that light
// does not follow the focused window or may be out because nobody types, or
// when the setting says so. It takes no input and reserves no space. The guest never draws or controls it.

import Quickshell
import Quickshell.Wayland
import QtQuick

PanelWindow {
    id: frame

    required property var tokens
    required property var theme
    required property var shellState

    property var modelData

    screen: modelData

    readonly property var state: frame.shellState.fullscreenFrame
    readonly property string output: frame.screen ? String(frame.screen.name) : ""
    // The focused window's output when known; every output otherwise.
    readonly property bool here:
        frame.shellState.focusedOutput.length === 0
        || frame.shellState.focusedOutput === frame.output

    visible: frame.state.visible && frame.here

    anchors {
        top: true
        bottom: true
        left: true
        right: true
    }

    exclusionMode: ExclusionMode.Ignore
    color: "transparent"

    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.namespace: "hyperlab-fullscreen-frame"
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    // No input region: the ring is seen, never clicked.
    mask: Region {}

    // Unknown wears the same tone as on the bar and on a window border.
    readonly property color tone: frame.state.resolved
        ? frame.theme.provenanceColor(frame.state.identity)
        : frame.theme.textPrimary

    // Machine and network, Host, or what is not known and why. Plain words:
    // never a reason code, never anything the window says about itself.
    readonly property string words: {
        if (frame.state.host)
            return "Host";

        if (frame.state.resolved)
            return frame.state.machine + " · " + frame.theme.provenanceLabel(frame.state.identity);

        const reason = frame.state.pending ? "still checking this window"
            : frame.state.reason || "the host cannot tell what this window shows";
        return "Not verified · " + reason;
    }

    Rectangle {
        objectName: "fullscreen-frame-ring"
        anchors.fill: parent
        color: "transparent"
        border.width: frame.tokens.fullscreenRing
        border.color: frame.tone
    }

    Rectangle {
        objectName: "fullscreen-frame-label"
        // Only the words give way. The ring and both clocks keep running.
        visible: frame.state.labelled && !frame.shellState.commandSurfaceOn(frame.output)
        anchors.top: parent.top
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.topMargin: frame.tokens.fullscreenRing + frame.tokens.spaceSm
        width: Math.min(labelText.implicitWidth + 2 * frame.tokens.controlPadding,
                        parent.width - 2 * (frame.tokens.fullscreenRing + frame.tokens.spaceSm))
        height: labelText.implicitHeight + frame.tokens.spaceSm
        radius: frame.tokens.radiusControl
        color: frame.theme.surface
        border.width: frame.tokens.borderSize
        border.color: frame.tone

        ShellLabel {
            id: labelText

            objectName: "fullscreen-frame-words"
            anchors.centerIn: parent
            width: Math.min(implicitWidth, parent.width - 2 * frame.tokens.controlPadding)
            tokens: frame.tokens
            role: "bar"
            elide: Text.ElideMiddle
            color: frame.theme.textPrimary
            text: frame.words
        }
    }
}
