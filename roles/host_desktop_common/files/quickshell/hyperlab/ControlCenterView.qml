// HyperLab Control Center (V447-C9.3).
//
// The host's own settings, native, in three sections an operator can name:
// Session, Audio and network, Input and appearance; an opt-in read-only
// Networks page shows declared configuration and libvirt state, and an
// opt-in read-only Nitro page shows driver readbacks. It replaces the old Rofi
// and GTK control routes entirely — nothing here opens a legacy surface —
// and it uses the same rows, cards and confirmation as the rest of the
// product.
//
// Two honesty rules shape what is here:
//
//   * a control exists only where the reviewed bridge can really perform it,
//     so nothing draws a toggle that does nothing;
//   * focused-window operations are shown as the shortcut they are, because
//     opening this window makes this window the focused one — offering them
//     here would act on the Control Center itself.
//
// Log out, reboot and power off go through the one shared confirmation, and
// the confirmation names how many machines are running when the host knows.

import QtQuick

Item {
    id: view

    required property var tokens
    required property var theme
    required property var icons
    required property var shellState
    required property var shellActions
    required property var shellSurfaces

    readonly property var sections: [
        { "id": "session", "label": "Session" },
        { "id": "audio", "label": "Audio and network" },
        { "id": "appearance", "label": "Input and appearance" }
    ].concat(view.shellState.networksViewEnabled
             ? [{ "id": "networks", "label": "Networks" }] : [])
     .concat(view.shellState.nitroViewEnabled
             ? [{ "id": "nitro", "label": "Nitro" }] : [])

    // Present only while the page is enabled, visible and fresh.
    readonly property var nitro: view.shellState.nitroSnapshot

    readonly property string section: view.shellSurfaces.subpage

    readonly property string runningSummary:
        view.shellState.runningMachinesSummary

    function dangerTitle(action) {
        switch (String(action)) {
        case "session-logout":
            return "Log out of this session?";
        case "session-reboot":
            return "Reboot this host?";
        case "session-poweroff":
            return "Power off this host?";
        default:
            return "Run this action?";
        }
    }

    function dangerConsequence(action) {
        switch (String(action)) {
        case "session-logout":
            return "Every host application and every running machine loses "
                + "this session. " + view.runningSummary;
        case "session-reboot":
            return "The host restarts. Running machines are stopped by the "
                + "host, and the GPU boot claim is released. "
                + view.runningSummary;
        case "session-poweroff":
            return "The host powers off. Running machines are stopped by the "
                + "host. " + view.runningSummary;
        default:
            return "";
        }
    }

    function requestDanger(action) {
        view.shellSurfaces.requestConfirmation({
            "kind": "session",
            "actionId": String(action),
            "targetId": "host",
            "targetName": "This host",
            "title": view.dangerTitle(action),
            "consequence": view.dangerConsequence(action),
            "confirmLabel": view.shellActions.labelFor(action),
            "requiresName": false,
            "generation": -1
        });
    }

    WorkspaceFrame {
        id: frame

        anchors.fill: parent
        tokens: view.tokens
        theme: view.theme

        title: "Control Center"
        subtitle: "Host settings and session controls"
        sections: view.sections
        currentSection: view.section
        maxContentWidth: 1040

        onSectionRequested: identifier => {
            view.shellSurfaces.openSubpage(identifier);
        }

        Column {
            width: frame.bodyWidth
            spacing: view.tokens.spaceLg

            Column {
                objectName: "networks-page"
                width: parent.width
                spacing: view.tokens.spaceMd
                visible: view.section === "networks" && view.shellState.networksViewEnabled

                SectionHeader {
                    width: parent.width
                    tokens: view.tokens
                    theme: view.theme
                    label: "Declared networks"
                    description: "Configured policy and observed libvirt state"
                }
                ShellLabel {
                    width: parent.width
                    tokens: view.tokens
                    role: "body"
                    wrapMode: Text.WordWrap
                    text: "Libvirt state does not prove firewall rules, DNS separation, reachability, VPN or host trust."
                    color: view.theme.textSecondary
                }
                EmptyState {
                    width: parent.width
                    visible: view.shellState.networksStatus !== "ready"
                    tokens: view.tokens
                    theme: view.theme
                    kind: view.shellState.networksStatus === "unavailable" ? "unavailable" : "loading"
                    title: {
                        switch (view.shellState.networksStatus) {
                        case "empty": return "No declared networks";
                        case "unavailable": return "Networks unavailable";
                        case "stale": return "Networks observation is stale";
                        default: return "Reading declared networks";
                        }
                    }
                    description: view.shellState.networksStatus === "empty"
                        ? "The inventory returned an empty list."
                        : "Only a fresh, valid inventory can show network state."
                }
                Repeater {
                    model: view.shellState.networksRows
                    delegate: ShellCard {
                        required property var modelData
                        objectName: "network-row-" + modelData.name
                        width: parent.width
                        activeFocusOnTab: true
                        accessibleName: view.theme.networkLabel(modelData.name) + ". Configured subnet: "
                            + (modelData.subnet === null ? "Unknown" : modelData.subnet)
                            + ". Configured forwarding: "
                            + (modelData.forward === null ? "Unknown" : modelData.forward)
                            + ". Libvirt observation: " + modelData.state
                        tokens: view.tokens
                        theme: view.theme
                        Column {
                            width: parent.width
                            spacing: view.tokens.spaceSm
                            ShellLabel {
                                width: parent.width
                                tokens: view.tokens
                                role: "section"
                                text: view.theme.networkLabel(modelData.name)
                                color: view.theme.textPrimary
                            }
                            ShellLabel {
                                width: parent.width
                                tokens: view.tokens
                                role: "body"
                                wrapMode: Text.WordWrap
                                text: "Configured subnet: " + (modelData.subnet === null ? "Unknown" : modelData.subnet)
                                color: view.theme.textSecondary
                            }
                            ShellLabel {
                                width: parent.width
                                tokens: view.tokens
                                role: "body"
                                wrapMode: Text.WordWrap
                                text: "Configured forwarding: " + (modelData.forward === null ? "Unknown" : modelData.forward)
                                color: view.theme.textSecondary
                            }
                            ShellLabel {
                                width: parent.width
                                tokens: view.tokens
                                role: "body"
                                text: "Libvirt observation: " + modelData.state
                                color: view.theme.textPrimary
                            }
                        }
                    }
                }
            }

            // ---------------------------------------------- Nitro (opt-in)

            Column {
                objectName: "nitro-page"
                width: parent.width
                spacing: view.tokens.spaceMd
                visible: view.section === "nitro" && view.shellState.nitroViewEnabled

                SectionHeader {
                    width: parent.width
                    tokens: view.tokens
                    theme: view.theme
                    label: "Nitro hardware"
                    description: "Read-only driver readbacks from the Nitro control client"
                }
                ShellLabel {
                    width: parent.width
                    tokens: view.tokens
                    role: "body"
                    wrapMode: Text.WordWrap
                    text: "This page changes nothing. It does not show firmware effects, per-key lighting, boot defaults or saved settings."
                    color: view.theme.textSecondary
                }
                EmptyState {
                    width: parent.width
                    visible: view.shellState.nitroStatus !== "current"
                    tokens: view.tokens
                    theme: view.theme
                    kind: view.shellState.nitroStatus === "unavailable" ? "unavailable"
                        : (view.shellState.nitroStatus === "unsupported" ? "empty" : "loading")
                    title: {
                        switch (view.shellState.nitroStatus) {
                        case "unsupported": return "No supported Nitro readbacks";
                        case "unavailable": return "Nitro hardware unavailable";
                        case "stale": return "Nitro observation is stale";
                        default: return "Reading Nitro hardware";
                        }
                    }
                    description: {
                        switch (view.shellState.nitroStatus) {
                        case "unsupported":
                            return "The client answered without fan, battery limiter or four-zone keyboard support.";
                        case "unavailable":
                            return "The Nitro client or broker gave no valid status. Nothing is shown in its place.";
                        default:
                            return "Only a fresh, valid status can show hardware readbacks.";
                        }
                    }
                }
                ShellCard {
                    objectName: "nitro-product"
                    width: parent.width
                    visible: view.nitro !== null
                    activeFocusOnTab: true
                    accessibleName: view.nitro === null ? "" : "Product: " + view.nitro.model
                    tokens: view.tokens
                    theme: view.theme
                    ShellLabel {
                        width: parent.width
                        tokens: view.tokens
                        role: "section"
                        textFormat: Text.PlainText
                        text: view.nitro === null ? "" : "Product: " + view.nitro.model
                        color: view.theme.textPrimary
                    }
                }
                ShellCard {
                    id: nitroFan
                    objectName: "nitro-fan"
                    width: parent.width
                    visible: view.nitro !== null && view.nitro.fan !== null
                    activeFocusOnTab: true
                    accessibleName: visible
                        ? "Fan driver settings. CPU " + view.nitro.fan.cpu + " percent, GPU "
                          + view.nitro.fan.gpu + " percent. Not measured speed." : ""
                    tokens: view.tokens
                    theme: view.theme
                    Column {
                        width: parent.width
                        spacing: view.tokens.spaceSm
                        ShellLabel {
                            width: parent.width
                            tokens: view.tokens
                            role: "section"
                            text: "Fan driver settings"
                            color: view.theme.textPrimary
                        }
                        ShellLabel {
                            width: parent.width
                            tokens: view.tokens
                            role: "body"
                            text: nitroFan.visible ? "CPU fan setting: " + view.nitro.fan.cpu + "%" : ""
                            color: view.theme.textPrimary
                        }
                        ShellLabel {
                            width: parent.width
                            tokens: view.tokens
                            role: "body"
                            text: nitroFan.visible ? "GPU fan setting: " + view.nitro.fan.gpu + "%" : ""
                            color: view.theme.textPrimary
                        }
                        ShellLabel {
                            width: parent.width
                            tokens: view.tokens
                            role: "body"
                            wrapMode: Text.WordWrap
                            text: "Fan percentages are driver settings, not measured RPM, temperature or performance."
                            color: view.theme.textSecondary
                        }
                    }
                }
                ShellCard {
                    id: nitroBattery
                    objectName: "nitro-battery"
                    width: parent.width
                    visible: view.nitro !== null && view.nitro.battery !== null
                    activeFocusOnTab: true
                    accessibleName: visible
                        ? "Battery charge limiter readback: " + (view.nitro.battery ? "on" : "off") : ""
                    tokens: view.tokens
                    theme: view.theme
                    ShellLabel {
                        width: parent.width
                        tokens: view.tokens
                        role: "body"
                        text: nitroBattery.visible
                            ? "Battery charge limiter readback: " + (view.nitro.battery ? "on" : "off") : ""
                        color: view.theme.textPrimary
                    }
                }
                ShellCard {
                    id: nitroKeyboard
                    objectName: "nitro-keyboard"
                    width: parent.width
                    visible: view.nitro !== null && view.nitro.keyboard !== null
                    activeFocusOnTab: true
                    accessibleName: visible
                        ? "Four-zone keyboard readback. " + view.nitro.keyboard.zones.join(", ")
                          + ". Brightness " + view.nitro.keyboard.brightness + " percent." : ""
                    tokens: view.tokens
                    theme: view.theme
                    Column {
                        width: parent.width
                        spacing: view.tokens.spaceSm
                        ShellLabel {
                            width: parent.width
                            tokens: view.tokens
                            role: "section"
                            text: "Four-zone keyboard lighting"
                            color: view.theme.textPrimary
                        }
                        Repeater {
                            model: nitroKeyboard.visible ? view.nitro.keyboard.zones : []
                            delegate: Row {
                                required property var modelData
                                required property int index
                                spacing: view.tokens.spaceSm
                                Rectangle {
                                    width: view.tokens.spaceMd
                                    height: view.tokens.spaceMd
                                    anchors.verticalCenter: parent.verticalCenter
                                    radius: view.tokens.radiusControl
                                    color: modelData
                                    border.width: view.tokens.borderSize
                                    border.color: view.theme.boundaryStrong
                                }
                                ShellLabel {
                                    tokens: view.tokens
                                    role: "value"
                                    text: "Zone " + (index + 1) + ": " + modelData
                                    color: view.theme.textPrimary
                                }
                            }
                        }
                        ShellLabel {
                            width: parent.width
                            tokens: view.tokens
                            role: "body"
                            text: nitroKeyboard.visible
                                ? "Keyboard brightness: " + view.nitro.keyboard.brightness + "%" : ""
                            color: view.theme.textPrimary
                        }
                    }
                }
            }

            // ------------------------------------------------- Session

            SectionHeader {
                width: parent.width
                visible: view.section === "session"
                tokens: view.tokens
                theme: view.theme
                objectName: "session-running-summary"
                label: "Session"
                description: view.runningSummary
            }

            ShellCard {
                width: parent.width
                visible: view.section === "session"
                tokens: view.tokens
                theme: view.theme

                Column {
                    id: sessionRows

                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: 2

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.lock
                        title: "Lock"
                        value: "Screen"
                        hint: "immediate"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: view.shellActions.invoke("session-lock")
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.suspend
                        title: "Suspend"
                        value: "Host"
                        hint: "immediate"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: view.shellActions.invoke("session-suspend")
                    }

                    ShellDivider {
                        width: parent.width
                        vertical: false
                        tokens: view.tokens
                        theme: view.theme
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.logout
                        title: "Log out"
                        value: "Session"
                        hint: "confirmation required"
                        tone: "danger"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: view.requestDanger("session-logout")
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.restart
                        title: "Reboot"
                        value: "Host"
                        hint: "confirmation required"
                        tone: "danger"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: view.requestDanger("session-reboot")
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.power
                        title: "Power off"
                        value: "Host"
                        hint: "confirmation required"
                        tone: "danger"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: view.requestDanger("session-poweroff")
                    }
                }
            }

            ActionFeedback {
                width: parent.width
                visible: view.section === "session"
                tokens: view.tokens
                theme: view.theme
                record: view.shellState.latestOperationFor("host")
            }

            // -------------------------------------------------- Audio

            SectionHeader {
                width: parent.width
                visible: view.section === "audio"
                tokens: view.tokens
                theme: view.theme
                label: "Audio"
                description: "Default host sink"
            }

            ShellCard {
                width: parent.width
                visible: view.section === "audio"
                tokens: view.tokens
                theme: view.theme

                Column {
                    id: audioRows

                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: view.tokens.spaceSm

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.audioGlyph(view.shellState.audioLevel)
                        title: "Level"
                        value:
                            view.shellState.audioLevel.known === true
                            ? (
                                view.shellState.audioLevel.muted === true
                                ? "Muted"
                                : view.shellState.audioLevel.percent + "%"
                              )
                            : "Unavailable"
                        valueColor:
                            view.theme.telemetryTextColor(
                                view.shellState.audioPayload
                            )
                        hint: String(view.shellState.audioPayload.detail)
                    }

                    Row {
                        spacing: view.tokens.spaceSm

                        ShellControl {
                            tokens: view.tokens
                            theme: view.theme
                            enabled: view.shellState.audioLevel.known === true
                            disabledReason: "Audio is unavailable"
                            accessibleName: "Mute or unmute"

                            content: [
                                ShellLabel {
                                    anchors.verticalCenter: parent.verticalCenter
                                    tokens: view.tokens
                                    role: "body"
                                    text: "Mute"
                                    color: view.theme.textPrimary
                                }
                            ]

                            onActivated: {
                                view.shellSurfaces.showActionOsd(
                                    "audio",
                                    "audio-mute-toggle",
                                    view.shellActions.invoke("audio-mute-toggle"),
                                    ""
                                );
                            }
                        }

                        ShellControl {
                            tokens: view.tokens
                            theme: view.theme
                            enabled: view.shellState.audioLevel.known === true
                            disabledReason: "Audio is unavailable"
                            accessibleName: "Volume down five percent"

                            content: [
                                ShellLabel {
                                    anchors.verticalCenter: parent.verticalCenter
                                    tokens: view.tokens
                                    role: "body"
                                    text: "−5"
                                    color: view.theme.textPrimary
                                }
                            ]

                            onActivated: {
                                view.shellSurfaces.showActionOsd(
                                    "audio",
                                    "audio-volume-down",
                                    view.shellActions.invoke("audio-volume-down"),
                                    ""
                                );
                            }
                        }

                        ShellControl {
                            tokens: view.tokens
                            theme: view.theme
                            enabled: view.shellState.audioLevel.known === true
                            disabledReason: "Audio is unavailable"
                            accessibleName: "Volume up five percent"

                            content: [
                                ShellLabel {
                                    anchors.verticalCenter: parent.verticalCenter
                                    tokens: view.tokens
                                    role: "body"
                                    text: "+5"
                                    color: view.theme.textPrimary
                                }
                            ]

                            onActivated: {
                                view.shellSurfaces.showActionOsd(
                                    "audio",
                                    "audio-volume-up",
                                    view.shellActions.invoke("audio-volume-up"),
                                    ""
                                );
                            }
                        }
                    }
                }
            }

            SectionHeader {
                width: parent.width
                visible: view.section === "audio"
                tokens: view.tokens
                theme: view.theme
                label: "Network"
                description:
                    "Observed host connectivity. Interface configuration is "
                    + "not yet a reviewed host operation."
            }

            ShellCard {
                width: parent.width
                visible: view.section === "audio"
                tokens: view.tokens
                theme: view.theme

                Column {
                    id: networkRows

                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: 2

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.networkGlyph(
                            view.shellState.networkPayload
                        )
                        title: "Default route"
                        value: String(view.shellState.networkPayload.text)
                        valueColor:
                            view.theme.telemetryTextColor(
                                view.shellState.networkPayload
                            )
                        hint: String(view.shellState.networkPayload.detail)
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.temperature
                        title: "Temperature"
                        value: String(view.shellState.temperaturePayload.text)
                        valueColor:
                            view.theme.telemetryTextColor(
                                view.shellState.temperaturePayload
                            )
                        hint: String(view.shellState.temperaturePayload.detail)
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.battery
                        title: "Battery"
                        value: {
                            if (view.shellState.batteryPresence.known !== true)
                                return "Unavailable";

                            return view.shellState.batteryPresence.present
                                ? String(view.shellState.batteryPayload.text)
                                : "Not present";
                        }
                        valueColor:
                            view.theme.telemetryTextColor(
                                view.shellState.batteryPayload
                            )
                        hint: String(view.shellState.batteryPayload.detail)
                    }
                }
            }

            // --------------------------------------------- Appearance

            SectionHeader {
                width: parent.width
                visible: view.section === "appearance"
                tokens: view.tokens
                theme: view.theme
                label: "Input and appearance"
                description:
                    "Cycling controls are the reviewed host operations. "
                    + "Explicit selection needs a wider bridge."
            }

            ShellCard {
                width: parent.width
                visible: view.section === "appearance"
                tokens: view.tokens
                theme: view.theme

                Column {
                    id: appearanceRows

                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: 2

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.keyboard
                        title: "Keyboard layout"
                        value: view.shellState.keyboardName()
                        hint: "cycle"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: {
                            view.shellSurfaces.showActionOsd(
                                "keyboard",
                                "keyboard-cycle",
                                view.shellActions.invoke("keyboard-cycle"),
                                ""
                            );
                        }
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.theme
                        title: "Theme"
                        objectName: "controls-theme-status"
                        value: view.shellState.themeLabel()
                        hint: "only theme · keeps trust colours"
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.wallpaper
                        title: "Wallpaper source"
                        value: view.shellState.wallpaperLabel()
                        hint: "next source"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: {
                            view.shellSurfaces.showActionOsd(
                                "wallpaper",
                                "wallpaper-mode-toggle",
                                view.shellActions.invoke("wallpaper-mode-toggle"),
                                ""
                            );
                        }
                    }

                    // What the keyboard follows. The colours themselves are
                    // the host's trust identities; this only picks a source.
                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.controlCenter
                        title: "Keyboard lighting"
                        value: view.shellState.rgbModeLabel()
                        hint:
                            view.shellState.themeState.known
                            && view.shellState.themeState.value === "trust-model"
                            ? "off · system trust · focused window"
                            : "applies with the trust-model theme"
                        interactive: true
                        busy: view.shellActions.busy
                        onActivated: {
                            view.shellSurfaces.showActionOsd(
                                "lighting",
                                "rgb-mode-toggle",
                                view.shellActions.invoke("rgb-mode-toggle"),
                                ""
                            );
                        }
                    }

                    // How long the fullscreen ring stays. Brief needs the
                    // keyboard light to follow the focused window; while it
                    // does not, the ring stays and the row says why.
                    PanelRow {
                        objectName: "controls-fullscreen-ring"
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.controlCenter
                        title: "Fullscreen ring"
                        value:
                            view.shellState.fullscreenRingState.known
                            && view.shellState.fullscreenRingState.value === "brief"
                            ? (view.shellState.keyboardLight.follows === true
                               ? "A few seconds" : "Always, for now")
                            : "Always"
                        hint:
                            view.shellState.keyboardLight.follows === true
                            || !view.shellState.fullscreenRingState.known
                            || view.shellState.fullscreenRingState.value === "always"
                            ? "a few seconds · always"
                            : view.shellState.keyboardLightWords()
                        interactive: true
                        onActivated: view.shellState.setFullscreenRing(
                            view.shellState.fullscreenRingState.known
                            && view.shellState.fullscreenRingState.value === "brief")
                    }

                    ShellDivider {
                        width: parent.width
                        vertical: false
                        tokens: view.tokens
                        theme: view.theme
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.controlCenter
                        title: "Top rail"
                        value:
                            view.shellSurfaces.topRailVisible
                            ? "Visible"
                            : "Hidden"
                        hint: "toggle"
                        interactive: true
                        onActivated: view.shellSurfaces.toggleTopRail()
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.details
                        title: "Reduced motion"
                        value:
                            view.shellState.reducedMotion
                            ? "On"
                            : "Off"
                        hint: "host setting"
                    }

                    ShellDivider {
                        width: parent.width
                        vertical: false
                        tokens: view.tokens
                        theme: view.theme
                    }

                    // Focused-window operations act on whatever the compositor
                    // reports as focused. Opening this window makes it the
                    // focused window, so they live on the compositor shortcut
                    // only, until a target-bound operation is reviewed.
                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.machines
                        title: "Focused window fullscreen"
                        value: "SUPER + F"
                        hint: "shortcut"
                    }

                    PanelRow {
                        width: parent.width
                        tokens: view.tokens
                        theme: view.theme
                        glyph: view.icons.machines
                        title: "Focused window opacity"
                        value: "SUPER + O"
                        hint: "shortcut"
                    }
                }
            }
        }
    }
}
