// HyperLab command surface (V447-C9.3).
//
// A keyboard-first palette over the whole shell: type to filter, arrows to
// move, Return to act, Escape to leave. Results are grouped the way an
// operator thinks about them:
//
//   Destinations  the three native product workspaces
//   Machines      the live inventory, opened and selected by identifier
//   Commands      the reviewed typed host actions, each showing its current
//                 state and where it executes
//
// Dispatch is explicit per kind: a destination goes to ShellSurfaces, a
// machine selects an identifier, and only a reviewed command reaches the
// action bridge. An alias such as "workstation controls" resolves to the one
// destination it means instead of producing a duplicate row.
//
// The surface builds no command line and reaches nothing the action bridge
// does not already allow; the query never leaves the shell. Applications are
// deliberately absent: launching arbitrary desktop entries from shared QML
// would be an execution primitive outside the typed bridge.
//
// One launcher answers at a time, on the output that summoned it.

import Quickshell
import Quickshell.Wayland
import QtQuick

PanelWindow {
    id: launcher

    required property var tokens
    required property var theme
    required property var icons
    required property var shellState
    required property var shellActions
    required property var shellSurfaces

    property var modelData

    screen: modelData

    readonly property string outputName:
        launcher.screen ? String(launcher.screen.name) : ""

    readonly property bool open:
        launcher.shellSurfaces.launcherOpen
        && launcher.shellSurfaces.ownsTransient("launcher", launcher.outputName)

    property string query: ""

    // What is chosen is an entry, never a position: the inventory is read
    // again about every 30 seconds, and a position would then name whatever
    // row took that place. `cursor` is where the entry is now, -1 for none.
    property string choice: ""
    readonly property int cursor: launcher.positionOf(launcher.choice)

    // The query the current choice was made under. A different one means the
    // operator typed; the same one means the list was only made again.
    property string choiceQuery: ""

    // The clipboard target as its row showed it when it was chosen, and the
    // last one that left the list by itself: { name, provenance } or null.
    property var target: null
    property var departed: null

    // Where the pointer was last seen over a row, in scene coordinates, and
    // whether that was since the list opened.
    property bool pointerKnown: false
    property point pointerAt: Qt.point(0, 0)
    property bool pointing: false

    readonly property string mode: launcher.shellSurfaces.launcherMode

    readonly property bool clipboardMode:
        launcher.shellSurfaces.launcherMode === "clipboard"

    // The host key sheet: read-only rows, searchable, nothing to run.
    readonly property bool keysMode:
        launcher.shellSurfaces.launcherMode === "keys"

    readonly property HostKeys hostKeys: HostKeys {
        productName: launcher.shellState.productName
        capsLockIsSuper: launcher.shellState.capsLockIsSuper
    }

    // Native destinations. Aliases resolve to the destination they name, so
    // "workstation controls" and "power" reach the Control Center without
    // becoming rows of their own.
    readonly property var destinations: [
        { title: "Machines", hint: "Inventory and machine operations",
          glyph: launcher.icons.machines, workspace: "machines", page: "",
          aliases: "vm virtual machines guests inventory" },
        { title: "Control Center", hint: "Host settings and session controls",
          glyph: launcher.icons.controlCenter, workspace: "controls",
          page: "session",
          aliases: "workstation controls power session lock settings" },
        { title: "Diagnostics", hint: "Trust, isolation and runtime health",
          glyph: launcher.icons.diagnostics, workspace: "diagnostics",
          page: "overview",
          aliases: "health sources observations problems" },
        { title: "Workbench", hint: "Golden Image candidates, captured and sealed",
          glyph: launcher.icons.workbench, workspace: "workbench",
          page: "candidates",
          aliases: "golden image candidate capture seal" },
        { title: "USB devices", hint: "Blocked USB devices, allowed once or always",
          glyph: launcher.icons.usbDevices, workspace: "devices",
          page: "usb",
          aliases: "usb usbguard device stick allow blocked" },
        { title: "Isolation and GPU", hint: "Ownership, boot claim and policy",
          glyph: launcher.icons.isolation, workspace: "diagnostics",
          page: "isolation", aliases: "gpu vfio passthrough trust ladder" }
    ]

    // The reviewed command catalogue. Section, hint and context are
    // presentation; action is the only thing that leaves the shell.
    readonly property var commands: [
        { title: "Cycle wallpaper mode",
          hint: "Current  " + launcher.shellState.wallpaperLabel(),
          context: "host appearance",
          glyph: launcher.icons.wallpaper,
          action: "wallpaper-mode-toggle", osd: "wallpaper" },
        { title: "Cycle keyboard layout",
          hint: "Current  " + launcher.shellState.keyboardName(),
          context: "host input",
          glyph: launcher.icons.keyboard,
          action: "keyboard-cycle", osd: "keyboard" },
        { title: "Mute or unmute",
          hint: "Audio  " + String(launcher.shellState.audioPayload.text),
          context: "host audio",
          glyph: launcher.icons.audioMuted,
          action: "audio-mute-toggle", osd: "audio" },
        { title: "Volume up", hint: "+5", context: "host audio",
          glyph: launcher.icons.audio,
          action: "audio-volume-up", osd: "audio" },
        { title: "Volume down", hint: "−5", context: "host audio",
          glyph: launcher.icons.audio,
          action: "audio-volume-down", osd: "audio" },
        { title: "Lock the screen", hint: "Immediate", context: "host session",
          glyph: launcher.icons.lock, action: "session-lock", osd: "" }
    ]

    function acronym(text) {
        return String(text)
            .split(/\s+/)
            .map(word => word.charAt(0))
            .join("")
            .toLowerCase();
    }

    // A network answers to its id and to the start of the name shown for it:
    // one letter inside "Trusted" must not keep every Trusted Machine listed.
    function matchesNetwork(identity, needle) {
        return String(identity).indexOf(needle) >= 0
            || launcher.theme.provenanceLabel(identity).toLowerCase().indexOf(needle) === 0;
    }

    function matchesQuery(text, needle) {
        const haystack = String(text).toLowerCase();

        return haystack.indexOf(needle) >= 0
            || launcher.acronym(text).indexOf(needle) === 0;
    }

    // Flat result list with section rows. An empty query favours navigation
    // and reviewed commands; machines appear once an operator asks for them,
    // so opening the palette never lists two hundred rows before the three
    // destinations.
    readonly property var results: {
        const needle = launcher.query.trim().toLowerCase();
        const out = [];

        if (launcher.keysMode) {
            for (const group of launcher.hostKeys.groups) {
                const keys = group.keys.filter(entry =>
                    needle.length === 0
                    || entry.keys.toLowerCase().indexOf(needle) >= 0
                    || entry.does.toLowerCase().indexOf(needle) >= 0
                );

                if (keys.length === 0)
                    continue;

                out.push({ kind: "section", title: group.title });

                for (const entry of keys)
                    out.push({ kind: "key", entry: {
                        title: entry.keys, hint: entry.does,
                        glyph: launcher.icons.keyboard, context: "" } });
            }

            return out;
        }

        // Send clipboard to: running Machines only, each with its
        // host-resolved provenance, and nothing else to choose.
        if (launcher.clipboardMode) {
            const targets = launcher.shellState.machines.filter(machine =>
                String(machine.state) === "running"
                && (
                    needle.length === 0
                    || launcher.matchesQuery(machine.name, needle)
                    || launcher.matchesNetwork(machine.provenance, needle)
                )
            );

            if (targets.length > 0) {
                out.push({ kind: "section", title: "Send the host clipboard to" });

                for (const machine of targets)
                    out.push({ kind: "machine", machine: machine });
            }

            return out;
        }

        const destinations = launcher.destinations.filter(entry =>
            needle.length === 0
            || launcher.matchesQuery(entry.title, needle)
            || entry.aliases.indexOf(needle) >= 0
        );

        if (destinations.length > 0) {
            out.push({ kind: "section", title: "Destinations" });

            for (const entry of destinations)
                out.push({ kind: "destination", entry: entry });
        }

        if (needle.length > 0) {
            const machines = launcher.shellState.machines.filter(machine =>
                launcher.matchesQuery(machine.name, needle)
                || launcher.matchesNetwork(machine.provenance, needle)
                || String(machine.state).indexOf(needle) >= 0
            );

            if (machines.length > 0) {
                out.push({ kind: "section", title: "Machines" });

                for (const machine of machines)
                    out.push({ kind: "machine", machine: machine });
            }
        }

        // Host applications from the reviewed catalogue, once asked for.
        if (needle.length > 0) {
            const applications = launcher.shellActions.applications.filter(application =>
                launcher.matchesQuery(application.name, needle)
                || application.id.indexOf(needle) >= 0
            );

            if (applications.length > 0) {
                out.push({ kind: "section", title: "Applications" });

                for (const application of applications)
                    out.push({ kind: "application", entry: {
                        id: application.id, title: application.name,
                        hint: "host application", glyph: launcher.icons.grid } });
            }
        }

        const commands = launcher.commands.filter(entry =>
            needle.length === 0
            || launcher.matchesQuery(entry.title, needle)
            || entry.context.indexOf(needle) >= 0
        );

        if (commands.length > 0) {
            out.push({ kind: "section", title: "Commands" });

            for (const entry of commands)
                out.push({ kind: "command", entry: entry });
        }

        return out;
    }

    readonly property var selectable: {
        const indices = [];

        for (let index = 0; index < launcher.results.length; index++) {
            if (launcher.results[index].kind !== "section")
                indices.push(index);
        }

        return indices;
    }

    // Keep the bounded result viewport aligned to whole rows. A clipped
    // half-row looks like content has slipped under the footer; scrolling
    // remains available, but the resting viewport always ends cleanly.
    readonly property int resultSpacing: 2

    readonly property real resultViewportHeight: {
        let total = 0;

        for (let index = 0; index < launcher.results.length; index++) {
            const result = launcher.results[index];
            const rowHeight =
                result.kind === "section"
                ? launcher.tokens.fontLabel + launcher.tokens.spaceMd
                : launcher.tokens.launcherRowHeight;
            const spacing =
                index === 0 ? 0 : launcher.resultSpacing;
            const candidate = total + spacing + rowHeight;

            if (candidate > launcher.tokens.launcherListMax)
                break;

            total = candidate;
        }

        return total;
    }

    // The identity of a result, stable while the lists are made again.
    function rowKey(row) {
        switch (row.kind) {
        case "machine":
            return "machine:" + String(row.machine.name);
        case "destination":
            return "destination:" + row.entry.workspace + "/" + row.entry.page;
        case "command":
            return "command:" + row.entry.action;
        case "application":
            return "application:" + row.entry.id;
        case "key":
            return "key:" + row.entry.title + "\n" + row.entry.hint;
        default:
            return "";
        }
    }

    function positionOf(key) {
        let position = 0;

        if (key.length === 0)
            return -1;

        for (const row of launcher.results) {
            if (row.kind === "section")
                continue;

            if (launcher.rowKey(row) === key)
                return position;

            position += 1;
        }

        return -1;
    }

    // The clipboard list has no default (ADR 0020): only the operator
    // chooses there. Every other list starts on its first row.
    function chooseDefault() {
        const first = launcher.results.find(row => row.kind !== "section");

        launcher.target = null;
        launcher.choice =
            launcher.shellSurfaces.launcherMode === "clipboard"
            || first === undefined
            ? ""
            : launcher.rowKey(first);
    }

    // The list was made again. The chosen entry stays chosen while it is
    // listed. In the clipboard list one that left is not replaced; in the
    // others typing, or losing the entry, goes back to the first row.
    onResultsChanged: {
        const typed = launcher.query !== launcher.choiceQuery;
        const listed = launcher.positionOf(launcher.choice) >= 0;

        launcher.choiceQuery = launcher.query;

        if (launcher.shellSurfaces.launcherMode === "clipboard") {
            if (listed || launcher.choice.length === 0)
                return;

            launcher.departed = typed ? null : launcher.target;
            launcher.chooseDefault();
        } else if (typed || !listed) {
            launcher.chooseDefault();
        }
    }

    // A list that opens, or that becomes another one while it is open,
    // starts again: a row reached in the palette is not a clipboard target.
    function begin() {
        launcher.query = "";
        queryInput.text = "";
        launcher.departed = null;
        launcher.pointerKnown = false;
        launcher.chooseDefault();

        if (launcher.open)
            queryInput.forceActiveFocus();
    }

    onOpenChanged: {
        if (launcher.open)
            launcher.begin();
    }

    onModeChanged: launcher.begin()

    function choose(position) {
        const row = launcher.results[launcher.selectable[position]];

        // Choosing the same entry again keeps what its row showed at first.
        if (row === undefined || launcher.rowKey(row) === launcher.choice)
            return;

        launcher.departed = null;
        launcher.target =
            row.kind === "machine"
            ? {
                "name": String(row.machine.name),
                "provenance": String(row.machine.provenance)
            }
            : null;
        launcher.choice = launcher.rowKey(row);
    }

    function moveCursor(delta) {
        const count = launcher.selectable.length;

        if (count === 0)
            return;

        launcher.choose(
            launcher.cursor < 0
            ? (delta > 0 ? 0 : count - 1)
            : (launcher.cursor + delta + count) % count
        );
    }

    // A row and the pointer met. Either of them may have moved: the pointer
    // can have come to rest off the rows, where nothing follows it, before
    // the list grew under it. So this only notes where the pointer is.
    function pointerMet(where) {
        launcher.pointerKnown = true;
        launcher.pointerAt = Qt.point(where.x, where.y);
    }

    // The pointer chooses a row when it moves inside it. A list that opens,
    // scrolls or is made again under a pointer that lies still chooses
    // nothing. The first report after an opening is never a movement: the
    // pointer may have moved while the list was closed.
    function pointerOver(position, where) {
        const moved =
            launcher.pointerKnown
            && (where.x !== launcher.pointerAt.x
                || where.y !== launcher.pointerAt.y);

        launcher.pointerMet(where);

        if (!moved || position < 0)
            return;

        launcher.pointing = true;
        launcher.choose(position);
        launcher.pointing = false;
    }

    // Keep the chosen row in view when a key or a refresh moves it. A row
    // the pointer chose is already under the pointer.
    onCursorChanged: {
        if (launcher.cursor >= 0 && !launcher.pointing)
            Qt.callLater(launcher.revealChoice);
    }

    function revealChoice() {
        if (launcher.cursor >= 0)
            resultList.positionViewAtIndex(
                launcher.selectable[launcher.cursor],
                ListView.Contain
            );
    }

    // In the clipboard list a click sends only to the row already chosen:
    // the row under the pointer may have just changed.
    function tapRow(position) {
        if (launcher.clipboardMode && position !== launcher.cursor)
            launcher.choose(position);
        else
            launcher.activate(position);
    }

    // Whether the host still reports a Machine as its row showed it.
    function asShown(shown) {
        const machine = launcher.shellState.machineById(shown.name);

        return machine !== null
            && String(machine.state) === "running"
            && String(machine.provenance) === shown.provenance;
    }

    // Send to the chosen Machine, once, if it is still what was chosen. If
    // not, nothing is sent, nothing stays chosen and the list stays open.
    function sendToChoice() {
        const shown =
            launcher.cursor >= 0 ? launcher.target : launcher.departed;

        if (shown === null)
            return;

        if (!launcher.asShown(shown)) {
            launcher.departed = null;
            launcher.chooseDefault();
            launcher.shellSurfaces.refuseClipboardSend(
                shown.name,
                launcher.outputName
            );
            return;
        }

        // One that left the list and came back has to be chosen again.
        if (launcher.cursor < 0)
            return;

        launcher.shellSurfaces.closeLauncher();
        launcher.shellSurfaces.requestClipboardSend(
            shown.name,
            launcher.outputName,
            shown.provenance
        );
    }

    // Dispatch is per kind. A destination never travels through the action
    // bridge, and the action bridge never receives anything but a reviewed
    // identifier.
    function activate(position) {
        if (launcher.clipboardMode) {
            if (position === launcher.cursor)
                launcher.sendToChoice();
            return;
        }

        if (position < 0 || position >= launcher.selectable.length)
            return;

        const result = launcher.results[launcher.selectable[position]];

        launcher.shellSurfaces.closeLauncher();

        if (launcher.keysMode)
            return;

        if (result.kind === "destination") {
            launcher.shellSurfaces.openWorkspacePage(
                result.entry.workspace,
                result.entry.page
            );
            return;
        }

        if (result.kind === "machine") {
            launcher.shellSurfaces.selectMachine(
                String(result.machine.name),
                launcher.shellState.machinesGeneration
            );
            return;
        }

        if (result.kind === "application") {
            launcher.shellActions.launchApplication(result.entry.id);
            return;
        }

        const accepted = launcher.shellActions.invoke(result.entry.action);

        if (result.entry.osd.length > 0) {
            launcher.shellSurfaces.showActionOsd(
                result.entry.osd,
                result.entry.action,
                accepted,
                launcher.outputName
            );
        }
    }

    visible: launcher.open

    anchors {
        top: true
        bottom: true
        left: true
        right: true
    }

    exclusiveZone: 0
    color: "transparent"

    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.namespace: "hyperlab-launcher"
    WlrLayershell.keyboardFocus:
        launcher.open ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

    // Click outside closes. Nested tap handlers all see the same tap, so a
    // click inside the card reaches this one too and is left alone here.
    TapHandler {
        onTapped: eventPoint => {
            const where = card.mapFromItem(null, eventPoint.scenePosition);

            if (!card.contains(where))
                launcher.shellSurfaces.closeLauncher();
        }
    }

    Rectangle {
        id: card

        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.round(parent.height * launcher.tokens.launcherTop)

        width: Math.min(
            launcher.tokens.launcherWidth,
            parent.width - launcher.tokens.spaceHuge * 2
        )

        height: Math.min(
            column.implicitHeight + launcher.tokens.panelPadding * 2,
            parent.height - y - launcher.tokens.spaceHuge
        )

        radius: launcher.tokens.radiusSurface
        color: launcher.theme.floating
        border.width: launcher.tokens.borderSize
        border.color: launcher.theme.boundary
        clip: true

        opacity: launcher.open ? 1 : 0

        Accessible.role: Accessible.Dialog
        Accessible.name: launcher.shellState.productName + " command surface"

        Behavior on opacity {
            NumberAnimation {
                duration:
                    launcher.open
                    ? launcher.tokens.motionEnter
                    : launcher.tokens.motionExit
                easing.type: Easing.OutCubic
            }
        }

        TapHandler {
            onTapped: {}
        }

        Column {
            id: column

            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: launcher.tokens.panelPadding
            spacing: launcher.tokens.spaceMd

            // Query field.
            Rectangle {
                width: parent.width
                height: launcher.tokens.launcherFieldHeight
                radius: launcher.tokens.radiusControl
                color: launcher.theme.raised
                border.width:
                    queryInput.activeFocus
                    ? launcher.tokens.focusOutline
                    : launcher.tokens.borderSize
                border.color:
                    queryInput.activeFocus
                    ? launcher.theme.focusRing
                    : launcher.theme.boundary

                Row {
                    anchors.fill: parent
                    anchors.leftMargin: launcher.tokens.spaceLg
                    anchors.rightMargin: launcher.tokens.spaceLg
                    spacing: launcher.tokens.spaceMd

                    ShellIcon {
                        anchors.verticalCenter: parent.verticalCenter
                        tokens: launcher.tokens
                        grid: "control"
                        text: launcher.icons.launcher
                        color: launcher.theme.textSecondary
                    }

                    TextInput {
                        id: queryInput

                        focus: true
                        anchors.verticalCenter: parent.verticalCenter
                        width:
                            parent.width
                            - launcher.tokens.iconControl
                            - launcher.tokens.spaceMd

                        font.family: launcher.tokens.fontSans
                        font.pixelSize: launcher.tokens.fontHeading
                        font.weight: Font.Normal
                        color: launcher.theme.textPrimary
                        selectionColor: launcher.theme.fillSelected
                        selectedTextColor: launcher.theme.textPrimary
                        clip: true

                        Accessible.role: Accessible.EditableText
                        Accessible.name:
                            launcher.clipboardMode
                            ? "Send the host clipboard to a running Machine"
                            : launcher.keysMode
                            ? "Search the host keys"
                            : "Search machines and commands"

                        onTextChanged: launcher.query = text

                        Keys.onEscapePressed:
                            launcher.shellSurfaces.closeLauncher()
                        Keys.onDownPressed: launcher.moveCursor(1)
                        Keys.onUpPressed: launcher.moveCursor(-1)
                        Keys.onTabPressed: launcher.moveCursor(1)
                        Keys.onReturnPressed: launcher.activate(launcher.cursor)
                        Keys.onEnterPressed: launcher.activate(launcher.cursor)

                        ShellLabel {
                            anchors.verticalCenter: parent.verticalCenter
                            visible: queryInput.text.length === 0
                            tokens: launcher.tokens
                            role: "heading"
                            font.weight: Font.Normal
                            text:
                                launcher.clipboardMode
                                ? "Send the host clipboard to…"
                                : launcher.keysMode
                                ? "Search the host keys"
                                : "Search machines and commands"
                            color: launcher.theme.textQuiet
                        }
                    }
                }
            }

            // Results. Virtualized, so a long inventory stays reachable and
            // the selected row is always scrolled into view.
            ListView {
                id: resultList

                width: parent.width
                height: Math.min(
                    contentHeight,
                    launcher.resultViewportHeight
                )

                model: launcher.results
                currentIndex:
                    launcher.cursor >= 0
                    && launcher.cursor < launcher.selectable.length
                    ? launcher.selectable[launcher.cursor]
                    : -1
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                interactive: contentHeight > height
                cacheBuffer: launcher.tokens.launcherRowHeight * 6
                spacing: launcher.resultSpacing

                delegate: Item {
                    id: resultRow

                    required property var modelData

                    // The launcher result model is a tagged union:
                    // section | machine | destination | command.
                    // Normalize that boundary once so bindings never
                    // dereference a member which does not belong to the
                    // current variant, including during delegate lifecycle.
                    readonly property var rowData:
                        modelData === undefined || modelData === null
                        ? ({})
                        : modelData

                    readonly property string kind:
                        resultRow.rowData.kind === undefined
                        ? ""
                        : String(resultRow.rowData.kind)

                    readonly property var entry:
                        resultRow.rowData.entry === undefined
                        || resultRow.rowData.entry === null
                        ? ({})
                        : resultRow.rowData.entry

                    readonly property var machine:
                        resultRow.rowData.machine === undefined
                        || resultRow.rowData.machine === null
                        ? ({})
                        : resultRow.rowData.machine

                    readonly property string sectionTitle:
                        resultRow.rowData.title === undefined
                        ? ""
                        : String(resultRow.rowData.title)
                    required property int index

                    readonly property bool isSection:
                        resultRow.kind === "section"
                    readonly property int position:
                        launcher.selectable.indexOf(index)
                    readonly property bool current:
                        !isSection && position === launcher.cursor

                    width: ListView.view.width
                    height:
                        isSection
                        ? launcher.tokens.fontLabel + launcher.tokens.spaceMd
                        : launcher.tokens.launcherRowHeight

                    ShellLabel {
                        visible: resultRow.isSection
                        anchors.left: parent.left
                        anchors.leftMargin: launcher.tokens.spaceMd
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 2
                        tokens: launcher.tokens
                        role: "label"
                        text: resultRow.isSection ? resultRow.sectionTitle : ""
                        color: launcher.theme.textSecondary
                    }

                    Rectangle {
                        visible: !resultRow.isSection
                        anchors.fill: parent
                        radius: launcher.tokens.radiusControl
                        color:
                            resultRow.current
                            ? launcher.theme.fillSelected
                            : (rowHover.hovered
                                ? launcher.theme.fillHover
                                : "transparent")
                        border.width:
                            resultRow.current
                            ? launcher.tokens.focusOutline
                            : 0
                        border.color: launcher.theme.focusRing

                        Accessible.role: Accessible.Button
                        Accessible.name: {
                            if (resultRow.kind === "machine")
                                return String(resultRow.machine.name);

                            if (resultRow.kind === "section")
                                return "";

                            return String(resultRow.entry.title);
                        }

                        Behavior on color {
                            ColorAnimation {
                                duration: launcher.tokens.motionHover
                            }
                        }

                        // Machine result.
                        Row {
                            visible: resultRow.kind === "machine"
                            anchors.left: parent.left
                            anchors.leftMargin: launcher.tokens.spaceMd
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: launcher.tokens.spaceMd

                            ShellIcon {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                grid: "control"
                                text: launcher.icons.machines
                                color: launcher.theme.textSecondary
                            }

                            ShellLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(120, card.width * 0.32)
                                tokens: launcher.tokens
                                role: "body"
                                font.weight: Font.Medium
                                text:
                                    resultRow.kind === "machine"
                                    ? String(resultRow.machine.name)
                                    : ""
                                color: launcher.theme.textPrimary
                            }

                            ProvenanceTag {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                theme: launcher.theme
                                identity:
                                    resultRow.kind === "machine"
                                    ? String(resultRow.machine.provenance)
                                    : "unclassified"
                            }

                            ShellLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                role: "meta"
                                text:
                                    resultRow.kind === "machine"
                                    ? launcher.icons.machineStateWord(
                                        resultRow.machine.state
                                      )
                                    : ""
                                color: launcher.theme.textSecondary
                            }
                        }

                        // Destination and command results share one row shape.
                        Row {
                            visible:
                                resultRow.kind === "command"
                                || resultRow.kind === "destination"
                                || resultRow.kind === "key"
                                || resultRow.kind === "application"
                            anchors.left: parent.left
                            anchors.leftMargin: launcher.tokens.spaceMd
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: launcher.tokens.spaceMd

                            ShellIcon {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                grid: "control"
                                text:
                                    resultRow.kind === "section"
                                    ? ""
                                    : String(resultRow.entry.glyph)
                                color: launcher.theme.textSecondary
                            }

                            ShellLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                role: "body"
                                font.weight: Font.Medium
                                text:
                                    resultRow.kind === "section"
                                    ? ""
                                    : String(resultRow.entry.title)
                                color: launcher.theme.textPrimary
                            }

                            ShellLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                role: "meta"
                                text:
                                    resultRow.kind === "section"
                                    ? ""
                                    : String(resultRow.entry.hint)
                                color: launcher.theme.textSecondary
                            }
                        }

                        // Where it goes, always visible before it runs.
                        ShellLabel {
                            anchors.right: parent.right
                            anchors.rightMargin: launcher.tokens.spaceMd
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: launcher.tokens
                            role: "meta"
                            text: {
                                switch (resultRow.kind) {
                                case "machine":
                                    return launcher.clipboardMode ? "send" : "open";
                                case "destination":
                                    return "workspace";
                                case "command":
                                    return String(resultRow.entry.context);
                                case "application":
                                    return "host";
                                default:
                                    return "";
                                }
                            }
                            color: launcher.theme.textQuiet
                        }

                        HoverHandler {
                            id: rowHover

                            onHoveredChanged: {
                                if (rowHover.hovered)
                                    launcher.pointerMet(
                                        rowHover.point.scenePosition
                                    );
                            }
                            onPointChanged: {
                                if (rowHover.hovered)
                                    launcher.pointerOver(
                                        resultRow.position,
                                        rowHover.point.scenePosition
                                    );
                            }
                        }

                        TapHandler {
                            onTapped: launcher.tapRow(resultRow.position)
                        }
                    }
                }
            }

            EmptyState {
                width: parent.width
                visible: launcher.selectable.length === 0
                tokens: launcher.tokens
                theme: launcher.theme
                kind: "filtered"
                title: "Nothing matches"
                description:
                    "No destination, machine, application or reviewed command matches "
                    + "this search."
            }

            ShellLabel {
                tokens: launcher.tokens
                role: "meta"
                text:
                    launcher.clipboardMode
                    ? "↑↓ choose · return send once · esc send nothing"
                    : launcher.keysMode
                    ? "type to find a key · esc close"
                    : "↑↓ move · return open · esc close"
                color: launcher.theme.textQuiet
            }
        }
    }
}
