// HyperLab native surface coordinator (V447-C9.3).
//
// This object owns where the product is, never what the host is. It holds
// the open product workspace, its destination and subpage, the identity of
// the selected machine, the transient surfaces and the one confirmation
// record. Observed host facts live in ShellState; transport lives in the
// action layer.
//
// Two rules make the rest of the shell safe:
//
//   * selection is a stable backend identifier, never a copied snapshot, so
//     a refreshed inventory can never leave a stale object behind;
//   * a confirmation captures its target once and is invalidated by any
//     navigation, selection or capability change, so it can never be
//     redirected at the moment it is executed.
//
// Presentation only: this object never touches a process, file or socket.

import QtQuick

QtObject {
    id: surfaces

    // Product destinations. These are native application destinations, not
    // compositor workspace numbers.
    readonly property var destinations: [
        "sfere",
        "machines",
        "controls",
        "diagnostics",
        "workbench",
        "devices"
    ]

    readonly property var subpages: ({
        "sfere": ["map"],
        "machines": ["inventory"],
        "controls": ["session", "audio", "appearance"],
        "diagnostics": ["overview", "isolation", "inventory", "session"],
        "workbench": ["candidates"],
        "devices": ["usb"]
    })

    property bool networksViewEnabled: false

    onNetworksViewEnabledChanged: {
        if (!surfaces.networksViewEnabled && surfaces.workspaceView === "controls"
            && surfaces.subpage === "networks") {
            surfaces.cancelConfirmation();
            surfaces.subpage = surfaces.defaultSubpage("controls");
        }
    }

    property bool nitroViewEnabled: false

    onNitroViewEnabledChanged: {
        if (!surfaces.nitroViewEnabled && surfaces.workspaceView === "controls"
            && surfaces.subpage === "nitro") {
            surfaces.cancelConfirmation();
            surfaces.subpage = surfaces.defaultSubpage("controls");
        }
    }

    property bool workspaceOpen: false

    // Whether the Create form is up inside Machines, shown or behind
    // another destination, as the view that owns the form reports it.
    property bool createFormOpen: false
    property string workspaceView: "machines"
    property string subpage: "inventory"

    property bool launcherOpen: false
    // "" is the command palette; "clipboard" lists only the Machines the
    // host clipboard may be sent to (ADR 0020); "keys" is the host key
    // sheet. Every opening sets it.
    property string launcherMode: ""
    property bool systemPanelOpen: false
    property bool topRailVisible: true

    // The output each transient surface was summoned from. One launcher,
    // one panel and one OSD answer at a time, each on the output that asked,
    // and showing one never moves another.
    property string launcherOrigin: ""
    property string panelOrigin: ""
    property string osdOrigin: ""

    // Supplied by the shell root from ShellState's observed focused output,
    // resolved against the live screens. A keyboard or IPC request carries no
    // output of its own, so it lands here; the pointer always names its own.
    property string activeOutput: ""

    // Names of the outputs that currently exist, also supplied by the root.
    // A transient whose output disappears is dismissed, never orphaned.
    property var liveOutputs: []

    // The stable backend identifier of the selected machine. Never an object.
    property string selectedMachineId: ""

    // Inventory generation observed when the selection was made, so a
    // confirmation can be invalidated when the inventory underneath changes.
    property int selectionGeneration: -1

    property string osdKind: ""
    property int osdSerial: 0

    // The host action this OSD reports on, if any. While `osdPending` the
    // card says so instead of showing the previous value; only the result of
    // this same action settles it, so an unrelated failure can never be
    // presented on it.
    property string osdAction: ""
    property bool osdPending: false
    property int osdSettledSerial: 0

    // A failed host action is reported on the card that was showing its
    // value, so a refusal is never presented as an unchanged success.
    property string osdFailure: ""

    // The clipboard notice: the network of the Machine the card names, and
    // the words of a refusal the operator can act on, shown as they are.
    property string osdNetwork: ""
    property string osdNotice: ""

    property var confirmation: null

    // A confirmation moves with the workspace window, independently of focus.
    property var workspaceScreen: null

    // Register command surfaces here. The passive OSD and a workspace
    // without a question leave the fullscreen label alone (ADR 0039).
    readonly property var commandSurfaceOutputs: {
        const outputs = [];

        if (surfaces.launcherOpen)
            outputs.push(surfaces.launcherOrigin);
        if (surfaces.systemPanelOpen)
            outputs.push(surfaces.panelOrigin);
        if (surfaces.confirmation && surfaces.confirmation.open)
            outputs.push(surfaces.workspaceScreen ? surfaces.workspaceScreen.name : "");

        // An open surface whose screen is missing or gone could be anywhere.
        const live = surfaces.liveOutputs || [];
        return outputs.map(name => live.indexOf(name) >= 0 ? name : "");
    }

    signal workspaceOpened(string view)

    // The workspace was asked for while it was already open, possibly behind
    // other windows or on another compositor workspace. The window host
    // answers by asking the compositor, through the reviewed adapter, to
    // bring it forward.
    signal workspaceRaiseRequested()
    signal workspaceClosed()
    signal confirmationCancelled()

    // The Create form inside Machines was asked for, or away, from outside
    // the workspace. The window host shows or hides the form; nothing is
    // created until the operator submits it.
    signal createFormRequested(bool open)

    // One host-to-guest clipboard send, aimed at one named Machine. The
    // window host forwards it to the machine bridge; nothing is sent here.
    signal clipboardSendRequested(string machine)

    function validWorkspace(candidate) {
        return surfaces.destinations.indexOf(String(candidate)) >= 0;
    }

    function validSubpage(view, candidate) {
        if (String(view) === "controls" && String(candidate) === "networks")
            return surfaces.networksViewEnabled;
        if (String(view) === "controls" && String(candidate) === "nitro")
            return surfaces.nitroViewEnabled;

        const pages = surfaces.subpages[String(view)];

        if (pages === undefined)
            return false;

        return pages.indexOf(String(candidate)) >= 0;
    }

    function defaultSubpage(view) {
        const pages = surfaces.subpages[String(view)];

        return pages === undefined ? "" : pages[0];
    }

    function toggleTopRail() {
        surfaces.topRailVisible = !surfaces.topRailVisible;
        return surfaces.topRailVisible;
    }

    function showTopRail() {
        surfaces.topRailVisible = true;
    }

    function hideTopRail() {
        surfaces.topRailVisible = false;
    }

    // Opening a destination is explicit. It dismisses transient surfaces,
    // cancels any armed confirmation and presents the workspace.
    function openWorkspace(view) {
        return surfaces.openWorkspacePage(view, "", true);
    }

    // Navigation inside the already-visible HyperLab workspace changes only
    // product state. It must not ask the compositor to refocus the window:
    // doing so can warp the pointer even though the operator never left it.
    function switchWorkspace(view) {
        return surfaces.openWorkspacePage(view, "", false);
    }

    function openWorkspacePage(view, page, raiseExisting) {
        const candidate = String(view);
        const shouldRaise =
            raiseExisting === undefined ? true : raiseExisting === true;

        if (!surfaces.validWorkspace(candidate))
            return false;

        surfaces.cancelConfirmation();
        surfaces.launcherOpen = false;
        surfaces.systemPanelOpen = false;

        const wanted = String(page);

        surfaces.workspaceView = candidate;
        surfaces.subpage =
            surfaces.validSubpage(candidate, wanted)
            ? wanted
            : surfaces.defaultSubpage(candidate);

        if (candidate !== "machines")
            surfaces.selectedMachineId = "";

        const alreadyOpen = surfaces.workspaceOpen;

        surfaces.workspaceOpen = true;
        surfaces.workspaceOpened(candidate);

        if (alreadyOpen && shouldRaise)
            surfaces.workspaceRaiseRequested();

        return true;
    }

    // The Create form is a state of the Machines destination, not a page:
    // the view that owns it answers the request.
    function openCreateForm() {
        if (!surfaces.openWorkspacePage("machines", "", false))
            return false;

        surfaces.createFormRequested(true);
        return true;
    }

    function closeCreateForm() {
        surfaces.createFormRequested(false);
    }

    function openSubpage(page) {
        const wanted = String(page);

        if (!surfaces.validSubpage(surfaces.workspaceView, wanted))
            return false;

        surfaces.cancelConfirmation();
        surfaces.subpage = wanted;
        return true;
    }

    function closeWorkspace() {
        surfaces.cancelConfirmation();
        surfaces.workspaceOpen = false;
        surfaces.workspaceClosed();
    }

    function toggleWorkspace(view) {
        if (
            surfaces.workspaceOpen
            && surfaces.workspaceView === String(view)
        ) {
            surfaces.closeWorkspace();
            return false;
        }

        surfaces.openWorkspace(view);
        return true;
    }

    // Selection carries the backend identity and the generation it was
    // resolved against; the view resolves it against the current snapshot.
    function selectMachine(identifier, generation, raiseExisting) {
        const name = String(identifier);
        const shouldRaise =
            raiseExisting === undefined ? true : raiseExisting === true;

        if (name.length === 0)
            return false;

        surfaces.cancelConfirmation();

        // External selection may raise an existing workspace, but a click
        // inside the already-visible Machines workspace is state-only.
        // Refocusing that same compositor window can warp the pointer.
        surfaces.openWorkspacePage("machines", "", shouldRaise);

        surfaces.selectedMachineId = name;
        surfaces.selectionGeneration =
            typeof generation === "number" ? generation : -1;
        return true;
    }

    function clearMachineSelection() {
        surfaces.cancelConfirmation();
        surfaces.selectedMachineId = "";
        surfaces.selectionGeneration = -1;
    }

    // An empty origin means "wherever the operator is": the observed active
    // output. It never means "every output".
    function resolveOrigin(origin) {
        const requested = String(origin);

        return requested.length > 0 ? requested : surfaces.activeOutput;
    }

    // A transient that summons over a dialog abandons the dialog: its target
    // and consequence are no longer what the operator is looking at.
    function openLauncher(origin, mode) {
        surfaces.cancelConfirmation();
        surfaces.launcherMode =
            ["clipboard", "keys"].indexOf(String(mode)) >= 0 ? String(mode) : "";
        surfaces.launcherOrigin = surfaces.resolveOrigin(origin);
        surfaces.systemPanelOpen = false;
        surfaces.launcherOpen = surfaces.launcherOrigin.length > 0;
    }

    function closeLauncher() {
        surfaces.launcherOpen = false;
    }

    function toggleLauncher(origin) {
        if (surfaces.launcherOpen)
            surfaces.closeLauncher();
        else
            surfaces.openLauncher(origin);
    }

    function openSystemPanel(origin) {
        surfaces.cancelConfirmation();
        surfaces.panelOrigin = surfaces.resolveOrigin(origin);
        surfaces.launcherOpen = false;
        surfaces.systemPanelOpen = surfaces.panelOrigin.length > 0;
    }

    function closeSystemPanel() {
        surfaces.systemPanelOpen = false;
    }

    function toggleSystemPanel(origin) {
        if (surfaces.systemPanelOpen)
            surfaces.closeSystemPanel();
        else
            surfaces.openSystemPanel(origin);
    }

    function dismissAll() {
        surfaces.cancelConfirmation();
        surfaces.launcherOpen = false;
        surfaces.systemPanelOpen = false;
    }

    // The session is being locked: nothing armed survives behind the locker.
    function sessionLocking() {
        surfaces.dismissAll();
    }

    function originFor(kind) {
        switch (String(kind)) {
        case "launcher":
            return surfaces.launcherOrigin;
        case "panel":
            return surfaces.panelOrigin;
        case "osd":
            return surfaces.osdOrigin;
        default:
            return "";
        }
    }

    // A transient surface belongs to the output that summoned it. An output
    // that never claimed one, or one that has been removed, shows nothing,
    // and no surface ever owns anything through an empty name.
    function ownsTransient(kind, name) {
        const output = String(name);
        const origin = surfaces.originFor(kind);

        return output.length > 0 && origin === output;
    }

    onLiveOutputsChanged: {
        const live = surfaces.liveOutputs || [];

        if (surfaces.launcherOpen && live.indexOf(surfaces.launcherOrigin) < 0)
            surfaces.launcherOpen = false;

        if (surfaces.systemPanelOpen && live.indexOf(surfaces.panelOrigin) < 0)
            surfaces.systemPanelOpen = false;

        if (live.indexOf(surfaces.osdOrigin) < 0) {
            surfaces.osdOrigin = "";
            surfaces.osdPending = false;
        }
    }

    function validOsdKind(kind) {
        const candidate = String(kind);

        return candidate === "audio"
            || candidate === "keyboard"
            || candidate === "theme"
            || candidate === "wallpaper"
            || candidate === "lighting"
            || candidate === "clipboard"
            || candidate === "report";
    }

    function validMachineName(name) {
        return /^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/.test(name);
    }

    // Report the send on the OSD as pending, and ask for it once. The
    // network is the one the operator chose the Machine on.
    function requestClipboardSend(machine, origin, network) {
        const name = String(machine);

        if (!surfaces.validMachineName(name))
            return false;

        surfaces.showActionOsd("clipboard", "clipboard:" + name, true, origin);
        surfaces.osdNetwork = String(network);
        surfaces.clipboardSendRequested(name);
        return true;
    }

    // The chosen Machine is no longer what its row showed. Nothing is sent.
    function refuseClipboardSend(machine, origin) {
        const name = String(machine);

        if (!surfaces.validMachineName(name)
            || !surfaces.showOsd("clipboard", origin))
            return false;

        surfaces.osdNotice = name + " changed, choose again";
        surfaces.osdFailure = surfaces.osdNotice;
        surfaces.osdSettledSerial += 1;
        return true;
    }

    // Show the host's current state for a kind, with no action attached:
    // the compositor already performed it (a volume key) or nothing did.
    function showOsd(kind, origin) {
        if (!surfaces.validOsdKind(kind))
            return false;

        const output = surfaces.resolveOrigin(origin);

        if (output.length === 0)
            return false;

        surfaces.osdOrigin = output;
        surfaces.osdKind = String(kind);
        surfaces.osdAction = "";
        surfaces.osdPending = false;
        surfaces.osdFailure = "";
        surfaces.osdNetwork = "";
        surfaces.osdNotice = "";
        surfaces.osdSerial += 1;
        return true;
    }

    // Feedback for a host action the shell itself requested. `accepted` is
    // what the action layer returned: a refused or full queue is a failure
    // now, not a pending card that never settles.
    function showActionOsd(kind, action, accepted, origin) {
        if (!surfaces.showOsd(kind, origin))
            return false;

        surfaces.osdAction = String(action);

        if (accepted === true) {
            surfaces.osdPending = true;
        } else {
            surfaces.osdFailure = "The host did not accept this action";
            surfaces.osdSettledSerial += 1;
        }

        return true;
    }

    // Called with every host action result. Only the result of the action
    // the card is reporting on settles it.
    function settleActionOsd(action, ok, detail) {
        if (
            surfaces.osdAction.length === 0
            || surfaces.osdAction !== String(action)
            || !surfaces.osdPending
        )
            return;

        surfaces.osdPending = false;
        surfaces.osdFailure = ok === true ? "" : String(detail);
        surfaces.osdSettledSerial += 1;
    }

    // Confirmation. The record is captured whole and never re-read from the
    // live selection; `submitConfirmation` returns exactly one record, or
    // null when the dialog has already been spent or invalidated.
    function requestConfirmation(record) {
        if (
            record === null
            || record === undefined
            || typeof record !== "object"
        )
            return false;

        const identifier = String(record.actionId);

        if (identifier.length === 0)
            return false;

        // The dialog lives in the workspace; with no workspace there is
        // nothing to present it in and nothing is armed.
        if (!surfaces.workspaceOpen)
            return false;

        surfaces.confirmation = {
            "open": true,
            "submitted": false,
            "kind": String(record.kind),
            "actionId": identifier,
            "targetId": String(record.targetId),
            "targetName": String(record.targetName),
            // The network of a Machine target, shown beside its name; empty
            // for a target that is not a Machine.
            "targetProvenance":
                typeof record.targetProvenance === "string"
                ? record.targetProvenance
                : "",
            "title": String(record.title),
            "consequence": String(record.consequence),
            "confirmLabel": String(record.confirmLabel),
            "requiresName": record.requiresName === true,
            // What the typed word is, in the operator's words; a machine
            // name unless the record says otherwise.
            "namePrompt":
                typeof record.namePrompt === "string" && record.namePrompt.length > 0
                ? record.namePrompt
                : "Type the exact machine name to continue.",
            "generation":
                typeof record.generation === "number"
                ? record.generation
                : -1,
            "originView": surfaces.workspaceView,
            "originSubpage": surfaces.subpage
        };

        return true;
    }

    function cancelConfirmation() {
        if (surfaces.confirmation === null)
            return;

        surfaces.confirmation = null;
        surfaces.confirmationCancelled();
    }

    // Execution reads the captured record and immediately spends it, so a
    // repeated activation cannot submit the same operation twice.
    function submitConfirmation() {
        const record = surfaces.confirmation;

        if (
            record === null
            || record.open !== true
            || record.submitted === true
        )
            return null;

        surfaces.confirmation = null;
        return record;
    }

    // Any change that could move the target under the dialog invalidates it.
    function invalidateConfirmation(generation) {
        const record = surfaces.confirmation;

        if (record === null)
            return;

        const current =
            typeof generation === "number" ? generation : -1;

        if (
            record.generation >= 0
            && current >= 0
            && record.generation !== current
        ) {
            surfaces.cancelConfirmation();
            return;
        }

        if (
            record.originView !== surfaces.workspaceView
            || record.originSubpage !== surfaces.subpage
            || !surfaces.workspaceOpen
        ) {
            surfaces.cancelConfirmation();
        }
    }
}
