// HyperLab command surface (V447-C9.3).
//
// A keyboard-first palette over the whole shell: type to filter, arrows to
// move, Return to act, Escape to leave. Results are grouped the way an
// operator thinks about them, Machines first:
//
//   Machines      the live inventory, opened and selected by identifier
//   Destinations  the pages of the product workspace
//   Applications  the reviewed host applications
//   Commands      the reviewed typed host actions, each showing its current
//                 state and where it executes
//
// Inside a group the closest name comes first: the name typed in full, a
// name that starts with it, a word that starts with it, then a match inside
// a word. What an entry is not called on its row comes after every name. The
// words people type for a thing ("stop", "wifi") are different: typed in full
// they list the page that has it and nothing else, not even a Machine.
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
    // becoming rows of their own. `words` are what people type for a thing
    // the page has: one of them typed in full lists that page alone. A page
    // inside a destination is `searched`: the empty search leaves it out.
    readonly property var destinations: [
        { title: "Machines", hint: "Open, start and stop your Machines",
          glyph: launcher.icons.machines, workspace: "machines", page: "",
          aliases: ["vm", "virtual machines", "guests", "inventory"],
          words: [], searched: false },
        { title: "Control Center",
          hint: "Settings of this computer, lock, power off",
          glyph: launcher.icons.controlCenter, workspace: "controls",
          page: "session",
          aliases: ["workstation controls", "power", "session", "lock", "settings"],
          words: ["stop", "off", "power off", "shut off", "shut down",
                  "reboot", "suspend", "log out"],
          searched: false },
        { title: "Diagnostics", hint: "Is everything working?",
          glyph: launcher.icons.diagnostics, workspace: "diagnostics",
          page: "overview",
          aliases: ["health", "sources", "observations", "problems"],
          words: [], searched: false },
        { title: "Workbench", hint: "Make images for new Machines",
          glyph: launcher.icons.workbench, workspace: "workbench",
          page: "candidates",
          aliases: ["golden image", "candidate", "capture", "seal"],
          words: [], searched: false },
        { title: "USB devices", hint: "Blocked USB devices, allowed once or always",
          glyph: launcher.icons.usbDevices, workspace: "devices",
          page: "usb",
          aliases: ["usb", "usbguard", "device", "stick", "allow", "blocked"],
          words: [], searched: false },
        { title: "Isolation and GPU", hint: "Who has the graphics card",
          glyph: launcher.icons.isolation, workspace: "diagnostics",
          page: "isolation",
          aliases: ["gpu", "vfio", "passthrough", "trust ladder"],
          words: [], searched: false },
        { title: "Audio and network", hint: "Volume, mute and this computer's connection",
          glyph: launcher.icons.audio, workspace: "controls",
          page: "audio", aliases: [],
          words: ["wifi", "internet", "sound", "volume", "microphone"],
          searched: true },
        { title: "Input and appearance", hint: "Keyboard, theme and wallpaper",
          glyph: launcher.icons.theme, workspace: "controls",
          page: "appearance", aliases: [],
          words: ["theme", "wallpaper", "keyboard"],
          searched: true }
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

    // In the clipboard list a network answers to its id and to the start of
    // the name shown for it: one letter inside "Trusted" must not keep every
    // Trusted Machine listed.
    function matchesNetwork(identity, needle) {
        return String(identity).indexOf(needle) >= 0
            || launcher.theme.provenanceLabel(identity).toLowerCase().indexOf(needle) === 0;
    }

    function matchesQuery(text, needle) {
        const haystack = String(text).toLowerCase();

        return haystack.indexOf(needle) >= 0
            || launcher.acronym(text).indexOf(needle) === 0;
    }

    // How close a match is, best first. The four ranks of a visible name come
    // before the same four of anything else an entry answers to.
    readonly property int nameRanks: 4
    readonly property int unmatched: launcher.nameRanks * 2

    // 0 the whole name, 1 its start, 2 the start of a word, 3 inside a word
    // or its initials.
    function matchRank(text, needle) {
        const name = String(text).toLowerCase();

        if (name === needle)
            return 0;

        let at = name.indexOf(needle);

        if (at === 0)
            return 1;

        if (at < 0)
            return launcher.acronym(text).indexOf(needle) === 0
                ? 3 : launcher.unmatched;

        for (; at > 0; at = name.indexOf(needle, at + 1)) {
            if (/[\s\-_.:\/()]/.test(name.charAt(at - 1)))
                return 2;
        }

        return 3;
    }

    function rankOf(name, others, needle) {
        const rank = launcher.matchRank(name, needle);

        if (rank < launcher.nameRanks)
            return rank;

        return Math.min(launcher.unmatched, ...others.map(
            other => launcher.nameRanks + launcher.matchRank(other, needle)));
    }

    // The networks the host lists for a Machine: the declared one before it
    // exists, the attached ones after. null when nobody could read them. They
    // are facts and give no provenance. A list that a drawn row was given is
    // Qt's own, which Array.isArray() refuses.
    function networksOf(machine) {
        const networks = machine.networks;

        return typeof networks?.join === "function" ? Array.from(networks) : null;
    }

    function networkWords(machine) {
        const networks = launcher.networksOf(machine);

        if (networks === null)
            return "unknown network";

        if (networks.length === 0)
            return "no network";

        return (machine.network_source === "declared" ? "declared " : "")
            + launcher.theme.networkLabels(networks);
    }

    // Whether the one attached network is that of a confirmed provenance:
    // then its name says both, and wears the colour.
    function networkIsProvenance(machine) {
        const networks = launcher.networksOf(machine);

        return networks !== null && networks.length === 1
            && machine.network_source !== "declared"
            && String(networks[0]) === String(machine.provenance)
            && launcher.theme.knownProvenance(machine.provenance);
    }

    // What a Machine's row says beside its name, also read aloud. The
    // clipboard list says the provenance alone: it is what a send compares
    // with the row (ADR 0020).
    function rowFacts(machine) {
        const provenance = launcher.theme.provenanceLabel(machine.provenance);
        const networks =
            launcher.clipboardMode ? "" : launcher.networkWords(machine);

        return {
            "networks": networks,
            "provenance":
                networks.length > 0 && launcher.networkIsProvenance(machine)
                ? "" : provenance,
            "power": launcher.powerWord(machine.state),
            "spoken":
                (launcher.networksOf(machine) || []).length > 0
                && networks.length > 0
                ? "network " + networks : networks
        };
    }

    // A Machine answers to its name first, then to the start of one of its
    // networks, of its provenance or of its state. A network and a provenance
    // answer to the name on the row and to the id. Not to "shut off": those
    // letters are how people ask for the power controls, and every stopped
    // Machine would stand before them.
    function machineRank(machine, needle) {
        const rank = launcher.matchRank(machine.name, needle);

        if (rank < launcher.nameRanks)
            return rank;

        const networks = launcher.networksOf(machine) || [];
        const facts = networks.concat(
            networks.map(name => launcher.theme.networkLabel(name)),
            [machine.provenance,
             launcher.theme.provenanceLabel(machine.provenance)],
            launcher.powerWord(machine.state) === "off" ? [] : [machine.state]
        );

        return facts.some(fact =>
            String(fact).toLowerCase().indexOf(needle) === 0)
            ? launcher.nameRanks : launcher.unmatched;
    }

    // The entries that match, closest first. Equal ones keep their order.
    function ranked(entries, rank) {
        const ranks = entries.map(rank);
        const out = [];

        for (let step = 0; step < launcher.unmatched; step++)
            out.push(...entries.filter((entry, index) => ranks[index] === step));

        return out;
    }

    // "on" and "off" are only what the host said. A paused Machine, or one
    // whose state nobody could read, keeps its own word.
    function powerWord(state) {
        switch (String(state).toLowerCase()) {
        case "running":
            return "on";
        case "shut off":
        case "shutoff":
            return "off";
        default:
            return launcher.icons.machineStateWord(state);
        }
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

        const typed = needle.replace(/\s+/g, " ");
        const asked = typed.length > 0;

        function group(title, kind, entries) {
            if (entries.length === 0)
                return;

            out.push({ kind: "section", title: title });

            for (const entry of entries)
                out.push({ kind: kind, entry: entry });
        }

        // A complete word for a place lists that place and nothing else: no
        // Machine of a similar name, and nothing that runs.
        const places = launcher.destinations.filter(
            entry => entry.words.indexOf(typed) >= 0);

        if (places.length > 0) {
            group("Destinations", "destination", places);
            return out;
        }

        if (asked) {
            const machines = launcher.ranked(
                launcher.shellState.machines,
                machine => launcher.machineRank(machine, typed)
            );

            if (machines.length > 0) {
                out.push({ kind: "section", title: "Machines" });

                for (const machine of machines)
                    out.push({ kind: "machine", machine: machine });
            }
        }

        group("Destinations", "destination", launcher.ranked(
            launcher.destinations.filter(entry => asked || !entry.searched),
            entry => launcher.rankOf(
                entry.title, entry.aliases.concat(entry.words), typed)
        ));

        // Host applications from the reviewed catalogue, once asked for.
        if (asked) {
            group("Applications", "application", launcher.ranked(
                launcher.shellActions.applications,
                application => launcher.rankOf(
                    application.name, [application.id], typed)
            ).map(application => ({
                id: application.id, title: application.name,
                hint: "host application", glyph: launcher.icons.grid })));
        }

        group("Commands", "command", launcher.ranked(
            launcher.commands,
            entry => launcher.rankOf(entry.title, [entry.context], typed)
        ));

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

                    readonly property string provenance:
                        resultRow.kind === "machine"
                        ? String(resultRow.machine.provenance)
                        : "unclassified"

                    readonly property color provenanceTone:
                        launcher.theme.knownProvenance(resultRow.provenance)
                        ? launcher.theme.provenanceColor(resultRow.provenance)
                        : launcher.theme.textSecondary

                    readonly property var facts:
                        resultRow.kind === "machine"
                        ? launcher.rowFacts(resultRow.machine)
                        : ({ "networks": "", "provenance": "", "power": "", "spoken": "" })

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
                                return [
                                    String(resultRow.machine.name),
                                    resultRow.facts.spoken,
                                    resultRow.facts.provenance,
                                    resultRow.facts.power
                                ].filter(word => word.length > 0).join(", ");

                            if (resultRow.kind === "section")
                                return "";

                            return String(resultRow.entry.title);
                        }

                        Behavior on color {
                            ColorAnimation {
                                duration: launcher.tokens.motionHover
                            }
                        }

                        // Machine result: the marker of its provenance, its
                        // name, its networks, the provenance when they do not
                        // say it, and whether it is on. The marker takes an
                        // icon's place, so names line up.
                        Row {
                            visible: resultRow.kind === "machine"
                            anchors.left: parent.left
                            anchors.leftMargin: launcher.tokens.spaceMd
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: launcher.tokens.spaceMd

                            Item {
                                anchors.verticalCenter: parent.verticalCenter
                                width: launcher.tokens.iconControl
                                height: launcher.tokens.iconControl

                                ProvenanceMarker {
                                    anchors.centerIn: parent
                                    tokens: launcher.tokens
                                    theme: launcher.theme
                                    identity: resultRow.provenance
                                }
                            }

                            ShellLabel {
                                id: machineName

                                anchors.verticalCenter: parent.verticalCenter
                                // A search row says more beside the name.
                                width: Math.max(
                                    120,
                                    card.width
                                    * (launcher.clipboardMode ? 0.32 : 0.25)
                                )
                                tokens: launcher.tokens
                                role: "body"
                                font.weight: Font.Medium
                                text:
                                    resultRow.kind === "machine"
                                    ? String(resultRow.machine.name)
                                    : ""
                                color: launcher.theme.textPrimary
                            }

                            // The only text that gives way: the provenance
                            // and the state are always whole.
                            ShellLabel {
                                anchors.verticalCenter: parent.verticalCenter
                                visible: resultRow.facts.networks.length > 0
                                width: Math.min(
                                    implicitWidth,
                                    resultRow.width
                                    - launcher.tokens.iconControl
                                    - machineName.width
                                    - (provenanceName.visible
                                        ? provenanceName.implicitWidth
                                          + launcher.tokens.spaceMd
                                        : 0)
                                    - powerName.implicitWidth
                                    - goesTo.implicitWidth
                                    - launcher.tokens.spaceMd * 6
                                )
                                tokens: launcher.tokens
                                // Capitals are for a provenance.
                                role:
                                    resultRow.facts.provenance.length === 0
                                    ? "label" : "meta"
                                text: resultRow.facts.networks
                                color:
                                    resultRow.facts.provenance.length === 0
                                    ? resultRow.provenanceTone
                                    : launcher.theme.textSecondary
                            }

                            ShellLabel {
                                id: provenanceName

                                anchors.verticalCenter: parent.verticalCenter
                                visible: resultRow.facts.provenance.length > 0
                                tokens: launcher.tokens
                                role: "label"
                                text: resultRow.facts.provenance
                                color: resultRow.provenanceTone
                            }

                            ShellLabel {
                                id: powerName

                                anchors.verticalCenter: parent.verticalCenter
                                tokens: launcher.tokens
                                role: "meta"
                                text: resultRow.facts.power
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
                            id: goesTo

                            anchors.right: parent.right
                            anchors.rightMargin: launcher.tokens.spaceMd
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: launcher.tokens
                            role: "meta"
                            text: {
                                switch (resultRow.kind) {
                                case "machine":
                                    return launcher.clipboardMode ? "send" : "open";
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
                title: "Nothing found"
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
