// HyperLab shared shell runtime state (V447-C9.3).
//
// This is the only file that reads host runtime data. Presentation files
// receive plain values and never open a process, a socket or a file.
//
// Every source is a reviewed read-only bridge:
//   privatestack-hyperlab              status, trust claim, inventory and
//                                      opt-in Networks and Nitro readbacks
//   privatestack-compositor-adapter    compositor-neutral workspace/focus
//   privatestack-surface-provenance    reviewed focused-surface provenance
//   privatestack-telemetry             host telemetry snapshot
//   privatestack-theme                 saved wallpaper choice
//   ~/.config/hyperlab/<state file>    session state published by helpers
//
// Trust, workspaces and focus are event-driven. Everything else is polled on
// the reviewed 30 second cadence.
//
// Three rules hold everywhere in this file:
//
//   * an observation that has not arrived is "loading", an observation that
//     failed is "unavailable", and an observation that is too old is
//     "stale" — none of them is ever presented as a value;
//   * a default is never published as an observation, so the shell does not
//     claim an Italian keyboard or a green theme it has not seen;
//   * a claim is only accepted when the host names one of the reviewed
//     identities at its canonical rung.

pragma ComponentBehavior: Bound
import Quickshell
import Quickshell.Io
import QtQuick

Scope {
    id: state

    // The same small JSON subset of YAML is read by the CLI and helpers.
    // An unavailable or invalid input never supplies a fallback identity.
    property string productRaw: ""
    readonly property var productInfo: state.parseProduct(state.productRaw)
    readonly property string productName: state.productInfo ? state.productInfo.name : ""
    readonly property string productByline: state.productInfo ? state.productInfo.byline : ""

    function parseProduct(raw) {
        const match = /^[ \t]*\{[ \t]*"name"[ \t]*:[ \t]*"([A-Za-z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*)"[ \t]*,[ \t]*"byline"[ \t]*:[ \t]*"([A-Za-z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*)"[ \t]*\}[ \t]*(?:\r?\n)?$/.exec(raw);
        return match && match[1].length <= 64 && match[2].length <= 64
            ? {"name": match[1], "byline": match[2]} : null;
    }

    // The existing bridge validates and reads the deployed identity once.
    // QML receives display bytes, never a path or an interpreter command.
    Process {
        id: productProcess
        running: true
        property string buffer: ""
        command: ["/usr/local/bin/privatestack-compositor-adapter", "product-identity"]
        stdout: StdioCollector {
            onStreamFinished: productProcess.buffer = String(this.text)
        }
        onExited: (exitCode, exitStatus) => {
            state.productRaw = exitCode === 0 && exitStatus === 0 ? productProcess.buffer : "";
        }
    }

    readonly property string statusBridge:
        "/usr/local/bin/privatestack-hyperlab"

    readonly property string compositorAdapter:
        "/usr/local/bin/privatestack-compositor-adapter"

    readonly property string telemetryBridge:
        "/usr/local/bin/privatestack-telemetry"

    readonly property string surfaceProvenanceBridge:
        "/usr/local/bin/privatestack-surface-provenance"

    readonly property alias clock: shellClock

    // Three missed slow polls before an observation stops being current.
    readonly property int slowPollSeconds: 30
    readonly property int staleSeconds: 90

    // The shell's own clock for ages and deadlines, in milliseconds. The host
    // may correct its clock backwards while the shell runs: this one then goes
    // on from the last time it gave, so an old reading never becomes fresh
    // again. clockLead is how far it runs ahead of the corrected clock.
    property real clockLast: 0
    property real clockLead: 0

    function wallNow() {
        return Date.now();
    }

    function clockNow() {
        const wall = state.wallNow();
        if (wall + state.clockLead < state.clockLast)
            state.clockLead = state.clockLast - wall;
        state.clockLast = wall + state.clockLead;
        return state.clockLast;
    }

    // Ticks once a minute so every freshness readout re-evaluates without
    // each view owning a timer.
    property real observationNow: Date.now()

    // ---------------------------------------------------------------- state
    // Appearance. Each value is unknown until the host publishes it.

    property var keyboardState: ({ "value": "", "known": false })
    property var themeState: ({ "value": "", "known": false })
    property var wallpaperState: ({ "value": "", "known": false })

    // Whether the Guardian on the product wallpaper may move: subtle or
    // full, read once from the unit's environment. Anything else, and no
    // variable at all, is off: the watcher gets no request, the renderer is
    // not asked for and no output is named below.
    readonly property string guardianMode: Quickshell.env("CUSTOSPHERA_GUARDIAN_MOTION") ?? ""
    readonly property bool guardianMotion:
        state.guardianMode === "subtle" || state.guardianMode === "full"

    // One numbered question to the compositor adapter: is this output's
    // desktop bare on this slot, and where is the pointer. The answer comes
    // back on the watcher's output with the same number. 0 means that
    // nothing was asked.
    property int guardianSequence: 0
    signal guardianSample(int requestId, var observation)

    function requestGuardian(includeCursor) {
        const output = state.guardianOutput;
        const slot = state.workspacePayload.active;
        if (!workspaceProcess.running || !/^[A-Za-z0-9._-]{1,64}$/.test(output)
                || !Number.isInteger(slot) || slot < 1 || slot > 9)
            return 0;

        state.guardianSequence = state.guardianSequence % 2147483647 + 1;
        workspaceProcess.write(state.guardianSequence + " " + output + " " + slot
                               + (includeCursor ? " 1\n" : " 0\n"));
        return state.guardianSequence;
    }

    // What keyboard RGB follows. The file is written by the theme
    // controller; absent is the reviewed default, off.
    property var rgbModeState: ({ "value": "", "known": false })

    // A real accessibility setting, consumed by every animation in the
    // shell. Absent means motion is enabled.
    property bool reducedMotion: false

    // The Sfere seal's atmosphere (its turning rings, dust and light rays),
    // which never carries state. Absent means on; 0 or false means off, 1 or
    // true on; any other content, or a file that cannot be read, means off.
    property bool ambientMotion: true

    // Whether the fullscreen ring stays for as long as the window is
    // fullscreen ("always"), or shows for a few seconds when something
    // changes ("brief", the default). Brief needs the keyboard light: while
    // it does not follow the focused window, the ring stays whatever this
    // says. Unreadable or unrecognised content means always.
    property var fullscreenRingState: ({ "value": "brief", "known": true })

    // The keyboard light as the accent service last described it: whether
    // its colour follows the focused window, and why not. Written by that
    // service in the runtime directory, renewed every ten seconds; missing,
    // unreadable or old means it does not follow.
    property var keyboardRecord: ({ "follows": false, "reason": "keyboard-status-missing" })
    readonly property var keyboardLight: {
        const record = state.keyboardRecord;
        const target = state.fullscreenCueTarget;
        // Read before a lock, whatever has the focus since.
        if (record.follows && record.written_at <= state.keyboardLockedUntil)
            return { "follows": false, "reason": "session-locked" };

        if (record.follows && target
            && (record.key !== target.key || record.network !== target.identity
                || record.machine !== target.machine || record.written_at <= state.keyboardSince))
            return { "follows": false, "reason": "keyboard-behind" };

        return record;
    }

    // That record is about the colour the keyboard is set to. Some keyboards
    // also go dark by themselves when nobody types, and keep reporting their
    // colours (the Nitro does). Set by the shell root: no input of any kind
    // for inputIdleSeconds, so the light may be out. The Nitro's own timeout
    // is not documented; the one known from the same driver is 30 s. Pointer
    // input counts as input too, though it may not wake the light.
    property bool inputIdle: false
    readonly property int inputIdleSeconds: 20

    // "Show networks" (ADR 0077): "off", "brief" for a few seconds, or
    // "held" until the key is pressed again.
    property string networksShown: "off"
    property int networksSerial: 0
    readonly property int networksBriefMs: 4000

    // Only the fullscreen label uses this list from ShellSurfaces. If
    // either output is unknown, the words give way to the host's commands.
    property var commandSurfaceOutputs: null

    function commandSurfaceOn(output) {
        const outputs = state.commandSurfaceOutputs;

        return !Array.isArray(outputs)
            || outputs.some(name => !name || !output || name === output);
    }

    // The fullscreen ring's own appearance: a few seconds whenever a window
    // not proven Host becomes fullscreen, gets the focus while fullscreen,
    // or changes its answer.
    property bool fullscreenCue: false
    property int fullscreenCueSerial: 0
    readonly property int fullscreenCueMs: 3000
    readonly property int keyboardLightStaleSeconds: 30

    // ------------------------------------------------------- source health

    property string trustSourceState: "loading"
    property string gpuSourceState: "loading"
    property string machinesSourceState: "loading"
    property string telemetrySourceState: "loading"
    property string workspaceSourceState: "loading"
    property string focusSourceState: "loading"
    property string ramSourceState: "loading"

    property real trustObservedAt: 0
    property real gpuObservedAt: 0
    property real machinesObservedAt: 0
    property real outsideDomainsObservedAt: 0
    property real telemetryObservedAt: 0
    property real workspaceObservedAt: 0
    property real focusObservedAt: 0
    property real ramObservedAt: 0

    function stale(observedAt) {
        if (observedAt <= 0)
            return false;

        return (state.observationNow - observedAt) / 1000
            > state.staleSeconds;
    }

    // When the shell started. A source that is still "loading" long after
    // start has not answered at all, which is a failure, not a wait.
    readonly property real startedAt: Date.now()

    // One vocabulary for every source: loading, ok, stale, unavailable.
    function sourceState(declared, observedAt) {
        const value = String(declared);

        if (value === "loading")
            return (state.observationNow - state.startedAt) / 1000
                > state.staleSeconds
                ? "unavailable"
                : "loading";

        if (value !== "ok")
            return value;

        return state.stale(observedAt) ? "stale" : "ok";
    }

    function observedText(observedAt) {
        if (observedAt <= 0)
            return "never";

        // On the clock as it is corrected now, like the one the bar shows.
        return Qt.formatDateTime(new Date(observedAt - state.clockLead), "HH:mm");
    }

    function observedAge(observedAt) {
        if (observedAt <= 0)
            return "";

        const seconds =
            Math.max(0, Math.round((state.observationNow - observedAt) / 1000));

        if (seconds < 60)
            return seconds + "s ago";

        if (seconds < 3600)
            return Math.round(seconds / 60) + "m ago";

        return Math.round(seconds / 3600) + "h ago";
    }

    readonly property var sourceHealth: [
        {
            "name": "Trust claim",
            "state": state.sourceState(state.trustSourceState, state.trustObservedAt),
            "at": state.trustObservedAt
        },
        {
            "name": "GPU ownership",
            "state": state.sourceState(state.gpuSourceState, state.gpuObservedAt),
            "at": state.gpuObservedAt
        },
        {
            "name": "Machine inventory",
            "state": state.sourceState(state.machinesSourceState, state.machinesObservedAt),
            "at": state.machinesObservedAt
        },
        {
            "name": "Host telemetry",
            "state": state.sourceState(state.telemetrySourceState, state.telemetryObservedAt),
            "at": state.telemetryObservedAt
        },
        {
            "name": "Compositor workspaces",
            "state": state.sourceState(state.workspaceSourceState, state.workspaceObservedAt),
            "at": state.workspaceObservedAt
        },
        {
            "name": "Focused surface",
            "state": state.sourceState(state.focusSourceState, state.focusObservedAt),
            "at": state.focusObservedAt
        },
        {
            "name": "Host memory",
            "state": state.sourceState(state.ramSourceState, state.ramObservedAt),
            "at": state.ramObservedAt
        }
    ]

    readonly property var degradedSources: {
        const out = [];

        for (let index = 0; index < state.sourceHealth.length; index++) {
            const entry = state.sourceHealth[index];

            if (entry.state !== "ok")
                out.push(entry);
        }

        return out;
    }

    // ---------------------------------------------------------------- seal

    // The three sources the Sfere seal draws, and whether each is fresh: an
    // answer that is not older than twice the slow poll. A failed, missing,
    // stale or switched-off source is not fresh. "at" is its last success.
    readonly property int sealFreshSeconds: state.slowPollSeconds * 2

    function sealSource(name, declared, observedAt) {
        const value = String(declared);
        const age = (state.observationNow - observedAt) / 1000;

        return {
            "name": name,
            "state": value,
            "at": observedAt,
            "fresh": value === "ok" && observedAt > 0 && age <= state.sealFreshSeconds
        };
    }

    readonly property var sealSources: [
        state.sealSource("Network inventory",
            state.networksViewEnabled ? state.networksSourceState : "off",
            state.networksObservedAt),
        state.sealSource("Machine inventory", state.machinesSourceState, state.machinesObservedAt),
        state.sealSource("GPU ownership", state.gpuSourceState, state.gpuObservedAt)
    ]

    // ------------------------------------------------------------ networks

    property bool networksViewEnabled: false
    // Caps Lock is a second Super key on this computer.
    property bool capsLockIsSuper: false
    // Injected once by the root, independent of presentation instances.
    property bool networksPageVisible: false
    property bool networksMachinesVisible: false
    property bool networksMapVisible: false
    readonly property bool networksReadable:
        state.networksViewEnabled && (state.networksPageVisible || state.networksMapVisible || state.networksMachinesVisible)

    readonly property int networksTimeoutMs: 15000
    property int networksGeneration: 0
    property int networksFlightGeneration: -1
    property bool networksInFlight: false
    property bool networksPending: false
    property bool networksRefreshQueued: false
    property string networksSourceState: "loading"
    property real networksObservedAt: 0
    property var networksObserved: []

    readonly property string networksStatus: {
        // Networks starts on demand, possibly long after shell startup.
        // Its own completion deadline turns an unanswered read unavailable.
        const health = state.networksSourceState === "loading" ? "loading"
            : state.sourceState(state.networksSourceState, state.networksObservedAt);
        return health === "ok" ? (state.networksObserved.length ? "ready" : "empty") : health;
    }
    // Old rows never look current, including during a failure or after hiding.
    readonly property var networksRows:
        state.networksReadable && state.networksStatus === "ready"
        ? state.networksObserved : []

    function applyFeatures(raw) {
        // This small document holds at most the three known booleans, each
        // once. Duplicate, additional or nonboolean members and malformed or
        // unreadable content make all three false; a missing member is false
        // by itself.
        const source = String(raw).trim();
        const member = '"(networks_view_enabled|nitro_view_enabled|caps_lock_is_super)"\\s*:\\s*(?:true|false)\\s*';
        const shape = new RegExp("^\\{\\s*" + member + "(?:,\\s*" + member + ")?(?:,\\s*" + member + ")?\\}$")
            .exec(source);
        const names = shape === null ? [] : shape.slice(1).filter(name => name);
        const parsed = names.length > 0 && new Set(names).size === names.length
            ? state.parseJson(source) : null;
        state.networksViewEnabled = parsed !== null && parsed.networks_view_enabled === true;
        state.nitroViewEnabled = parsed !== null && parsed.nitro_view_enabled === true;
        state.capsLockIsSuper = parsed !== null && parsed.caps_lock_is_super === true;
    }

    onNetworksReadableChanged: {
        if (state.networksReadable) {
            state.networksRefreshQueued = state.networksInFlight;
            state.requestNetworks();
        } else {
            state.networksGeneration += 1;
            state.networksPending = false;
            state.networksRefreshQueued = false;
            state.networksObserved = [];
            state.networksObservedAt = 0;
            state.networksSourceState = "loading";
            // The generation is cancelled immediately; its process retains
            // its own generation until exit, so reopening cannot reuse it.
            if (networksProcess.running)
                networksProcess.signal(9);
        }
    }

    function requestNetworks() {
        if (!state.networksReadable || state.networksInFlight)
            return false;

        state.networksGeneration += 1;
        state.networksFlightGeneration = state.networksGeneration;
        state.networksInFlight = true;
        state.networksPending = true;
        networksProcess.generation = state.networksFlightGeneration;
        networksProcess.buffer = "";
        networksDeadline.restart();
        networksProcess.running = true;
        return true;
    }

    // An address as libvirt writes it in a network definition.
    function validAddress(value) {
        return typeof value === "string" && value.length > 0 && value.length <= 64
            && /^[0-9A-Fa-f.:]+$/.test(value);
    }

    // A gateway is an address, false when the definition declares none, or
    // null when it was not read. DHCP is a range object the same way.
    function validGateway(value) {
        return value === null || value === false || state.validAddress(value);
    }

    function validDhcp(value) {
        if (value === null || value === false)
            return true;

        return typeof value === "object" && !Array.isArray(value)
            && Object.keys(value).length === 2
            && state.validAddress(value.start) && state.validAddress(value.end);
    }

    function validNetworks(parsed) {
        if (!Array.isArray(parsed) || parsed.length > 512)
            return null;

        const rows = [];
        const names = [];
        for (const row of parsed) {
            if (row === null || typeof row !== "object" || Array.isArray(row)
                || typeof row.name !== "string"
                || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/.test(row.name)
                || names.indexOf(row.name) >= 0
                || ["active", "inactive", "missing"].indexOf(row.state) < 0
                || !(row.subnet === null || (typeof row.subnet === "string"
                    && row.subnet.length > 0 && row.subnet.length <= 128
                    && !/[\x00-\x1f\x7f]/.test(row.subnet)))
                || !(row.forward === null || (typeof row.forward === "string"
                    && /^[a-z][a-z0-9-]{0,31}$/.test(row.forward)))
                || !state.validGateway(row.gateway)
                || !state.validDhcp(row.dhcp))
                return null;

            names.push(row.name);
            rows.push({"name": row.name, "state": row.state,
                       "subnet": row.subnet, "forward": row.forward,
                       "visual_color": typeof row.visual_color === "string"
                           && /^#[0-9a-fA-F]{6}$/.test(row.visual_color) ? row.visual_color.toLowerCase() : null,
                       "gpuLevel": row.trust === null ? "none"
                           : Number.isInteger(row.trust) && row.trust >= 0 && row.trust <= 3
                               ? String(row.trust) : "unknown",
                       "gateway": row.gateway,
                       "dhcp": row.dhcp === null || row.dhcp === false ? row.dhcp
                           : {"start": row.dhcp.start, "end": row.dhcp.end}});
        }
        return rows;
    }

    function finishNetworks(generation, raw, exitCode) {
        // A retired runner can neither consume nor release a newer flight.
        if (!state.networksInFlight || generation !== state.networksFlightGeneration)
            return false;

        const current = state.networksPending && state.networksReadable
            && generation === state.networksGeneration;
        state.networksPending = false;
        state.networksInFlight = false;
        networksDeadline.stop();
        let accepted = false;
        if (current) {
            const rows = exitCode === 0 ? state.validNetworks(state.parseJson(raw)) : null;
            const observed = rows ?? [];
            if (JSON.stringify(observed) !== JSON.stringify(state.networksObserved))
                state.networksObserved = observed;
            state.networksSourceState = rows === null ? "unavailable" : "ok";
            state.networksObservedAt = rows === null ? 0 : state.clockNow();
            accepted = rows !== null;
        }
        if (state.networksRefreshQueued && state.networksReadable) {
            state.networksRefreshQueued = false;
            state.requestNetworks();
        }
        return accepted;
    }

    function networksTimedOut() {
        if (!state.networksInFlight)
            return false;

        state.networksPending = false;
        if (state.networksReadable) {
            state.networksSourceState = "unavailable";
            state.networksObserved = [];
            state.networksObservedAt = 0;
        }
        if (networksProcess.running)
            networksProcess.signal(9);
        else
            // A failed start need not emit exited; it has the same deadline.
            state.finishNetworks(state.networksFlightGeneration, "", -1);
        return true;
    }

    // --------------------------------------------------------------- nitro

    // Read-only Nitro driver readbacks through the fixed bridge field. The
    // bridge runs only the unprivileged client's status request.
    property bool nitroViewEnabled: false
    // Injected once by the root, independent of presentation instances.
    property bool nitroPageVisible: false
    readonly property bool nitroReadable:
        state.nitroViewEnabled && state.nitroPageVisible

    readonly property int nitroTimeoutMs: 15000
    // The client refuses broker replies above 16 KiB; a longer answer is
    // not a status and is never parsed.
    readonly property int nitroMaxResponseChars: 16384
    property int nitroGeneration: 0
    property int nitroFlightGeneration: -1
    property bool nitroInFlight: false
    property bool nitroPending: false
    property bool nitroRefreshQueued: false
    property string nitroSourceState: "loading"
    property real nitroObservedAt: 0
    property var nitroObserved: null

    // loading, current, unsupported (valid, no readable capability), stale
    // or unavailable (client, broker, transport or validation failure).
    readonly property string nitroStatus: {
        // The read starts on demand; its own deadline reports no answer.
        const health = state.nitroSourceState === "loading" ? "loading"
            : state.sourceState(state.nitroSourceState, state.nitroObservedAt);
        if (health !== "ok")
            return health;
        if (state.nitroObserved === null)
            return "unavailable";
        return state.nitroObserved.supported ? "current" : "unsupported";
    }
    // Old readbacks never look current, during a failure or after hiding.
    readonly property var nitroSnapshot:
        state.nitroReadable
        && (state.nitroStatus === "current" || state.nitroStatus === "unsupported")
        ? state.nitroObserved : null

    onNitroReadableChanged: {
        if (state.nitroReadable) {
            state.nitroRefreshQueued = state.nitroInFlight;
            state.requestNitro();
        } else {
            state.nitroGeneration += 1;
            state.nitroPending = false;
            state.nitroRefreshQueued = false;
            state.nitroObserved = null;
            state.nitroObservedAt = 0;
            state.nitroSourceState = "loading";
            // The flight keeps its own generation until exit, so reopening
            // can neither reuse it nor overlap the retiring bridge.
            if (nitroProcess.running)
                nitroProcess.signal(9);
        }
    }

    function requestNitro() {
        if (!state.nitroReadable || state.nitroInFlight)
            return false;

        state.nitroGeneration += 1;
        state.nitroFlightGeneration = state.nitroGeneration;
        state.nitroInFlight = true;
        state.nitroPending = true;
        nitroProcess.generation = state.nitroFlightGeneration;
        nitroProcess.buffer = "";
        nitroDeadline.restart();
        nitroProcess.running = true;
        return true;
    }

    // The whole envelope validates before anything is published. Only the
    // consumed fields are read; a false capability is absence, and its
    // runtime value is neither read nor shown.
    function validNitroStatus(parsed) {
        const object = value => value !== null && typeof value === "object"
            && !Array.isArray(value);
        if (!object(parsed) || parsed.ok !== true || !object(parsed.status))
            return null;

        const status = parsed.status;
        const capabilities = status.capabilities;
        const runtime = status.runtime;
        if (typeof status.model !== "string"
            || !/^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,63}$/.test(status.model)
            || !object(capabilities) || !object(runtime)
            || typeof capabilities.fan !== "boolean"
            || typeof capabilities.battery_limiter !== "boolean"
            || typeof capabilities.per_zone !== "boolean")
            return null;

        let fan = null;
        if (capabilities.fan) {
            const match = typeof runtime.fan === "string"
                ? /^(100|[1-9]?[0-9]),(100|[1-9]?[0-9])$/.exec(runtime.fan) : null;
            if (match === null)
                return null;
            fan = {"cpu": Number(match[1]), "gpu": Number(match[2])};
        }

        let battery = null;
        if (capabilities.battery_limiter) {
            if (typeof runtime.battery_limiter !== "boolean")
                return null;
            battery = runtime.battery_limiter;
        }

        let keyboard = null;
        if (capabilities.per_zone) {
            const match = typeof runtime.per_zone === "string"
                ? /^([0-9A-Fa-f]{6}),([0-9A-Fa-f]{6}),([0-9A-Fa-f]{6}),([0-9A-Fa-f]{6}),(100|[1-9]?[0-9])$/
                    .exec(runtime.per_zone)
                : null;
            if (match === null)
                return null;
            keyboard = {"zones": match.slice(1, 5).map(zone => "#" + zone.toLowerCase()),
                        "brightness": Number(match[5])};
        }

        return {"model": status.model, "fan": fan, "battery": battery,
                "keyboard": keyboard,
                "supported": fan !== null || battery !== null || keyboard !== null};
    }

    function finishNitro(generation, raw, exitCode) {
        // A retired runner can neither consume nor release a newer flight.
        if (!state.nitroInFlight || generation !== state.nitroFlightGeneration)
            return false;

        const current = state.nitroPending && state.nitroReadable
            && generation === state.nitroGeneration;
        state.nitroPending = false;
        state.nitroInFlight = false;
        nitroDeadline.stop();
        let accepted = false;
        if (current) {
            const text = String(raw);
            const observed = exitCode === 0 && text.length <= state.nitroMaxResponseChars
                ? state.validNitroStatus(state.parseJson(text)) : null;
            state.nitroObserved = observed;
            state.nitroSourceState = observed === null ? "unavailable" : "ok";
            state.nitroObservedAt = observed === null ? 0 : state.clockNow();
            accepted = observed !== null;
        }
        if (state.nitroRefreshQueued && state.nitroReadable) {
            state.nitroRefreshQueued = false;
            state.requestNitro();
        }
        return accepted;
    }

    function nitroTimedOut() {
        if (!state.nitroInFlight)
            return false;

        state.nitroPending = false;
        if (state.nitroReadable) {
            state.nitroSourceState = "unavailable";
            state.nitroObserved = null;
            state.nitroObservedAt = 0;
        }
        if (nitroProcess.running)
            nitroProcess.signal(9);
        else
            // A failed start need not emit exited; it has the same deadline.
            state.finishNitro(state.nitroFlightGeneration, "", -1);
        return true;
    }

    // ---------------------------------------------------------- compositor

    property var workspacePayload: ({
        "active": 0,
        "output": "",
        "occupied": [],
        "urgent": []
    })

    // The output the compositor reports as focused, from the same reviewed
    // snapshot as the workspaces. Empty when unknown; the shell root then
    // falls back to a deterministic live output rather than to "all".
    readonly property string focusedOutput:
        state.workspaceSourceState === "ok"
        && typeof state.workspacePayload.output === "string"
        ? state.workspacePayload.output
        : ""

    // A renderer reading belongs to the desktop configuration at poll
    // launch. A replacement must never inherit an outstanding answer.
    property int guardianGeneration: 0
    property bool guardianGpuObserved: false

    function invalidateGuardianRenderer() {
        state.guardianGeneration++;
        state.guardianGpuObserved = false;
    }

    function refreshGuardianRenderer() {
        if (!state.guardianGpuObserved && state.focusedOutput !== ""
                && state.wallpaperState.known && state.wallpaperState.value === "product"
                && !state.reducedMotion && state.guardianMotion)
            state.refreshTelemetry();
    }

    onFocusedOutputChanged: {
        state.invalidateGuardianRenderer();
        Qt.callLater(state.refreshGuardianRenderer);
    }

    // The focused output, when the Guardian may move on it: the shell's
    // renderer was verified for this generation, both readings are current
    // and the adapter names the same output. Empty otherwise. Quickshell
    // writes to a process whose standard input was never enabled, so the
    // setting is a term here too: off names no output and asks nothing.
    readonly property string guardianOutput:
        state.guardianMotion
        && state.guardianGpuObserved
        && state.sourceState(state.telemetrySourceState, state.telemetryObservedAt) === "ok"
        && state.sourceState(state.workspaceSourceState, state.workspaceObservedAt) === "ok"
        && state.workspacePayload.guardian_output === state.focusedOutput
        ? state.focusedOutput
        : ""

    // No window has the focus and nothing is fullscreen, by a current
    // answer of the compositor. An answer that leaves fullscreen out rules
    // nothing out.
    readonly property bool guardianDesktopExposed:
        state.sourceState(state.focusSourceState, state.focusObservedAt) === "ok"
        && state.focusPayload.pid === null && state.focusPayload.app_id === ""
        && state.focusPayload.window_id === "" && state.focusPayload.fullscreen_ruled_out === true

    // The compositor's own identity for the focused surface. This is host
    // metadata about a host process: it names a window, and it is never a
    // provenance or trust decision. The PID is only a lookup key for the
    // resolver; the window title is never retained. An X11 client declares
    // its own PID, so a snapshot that does not say the surface is a Wayland
    // one is taken as X11, and the resolver refuses its PID.
    property var focusPayload: ({
        "pid": null,
        "app_id": "",
        "window_id": "",
        "fullscreen": false,
        "fullscreen_ruled_out": false,
        "xwayland": false
    })

    readonly property string focusedSurface:
        String(state.focusPayload.app_id)

    // ------------------------------------------ focused-surface provenance
    //
    // Provenance is a separate, reviewed resolution of the compositor
    // identity above, answered by the host-owned resolver behind
    // privatestack-surface-provenance. The shell validates the answer's
    // shape and presents it; it never derives an identity itself.
    //
    // Every focus snapshot becomes one numbered request. Only the answer to
    // the latest request is accepted, and a different surface drops the
    // previous identity at once, so a guest identity can never stay attached
    // to the window that replaced it.

    readonly property int provenanceTimeoutMs: 3000

    readonly property var guestProvenanceIdentities: [
        "clean",
        "dev",
        "services",
        "dirty",
        "lab"
    ]

    // The two Host answers for an actual window, each on evidence at most
    // hostEvidenceMaxAgeMs old: one whose processes reach no Machine, and
    // the platform's own panel, proven by its unit and installed files.
    readonly property var hostWindowReasons: [
        "host-process-no-vm-access",
        "host-shell-panel"
    ]

    // The resolver's reviewed reason vocabulary. A reason outside it makes
    // the whole answer invalid rather than being shown as-is.
    readonly property var provenanceReasons: ({
        "no-focused-client": "No focused window",
        "host-process-no-vm-access":
            "Host window: its processes were read and reach no Machine",
        "host-shell-panel":
            "Host window: the platform's own panel, running as the host installed it",
        "unregistered-window": "Window without a host registration",
        "window-without-pid": "Window without a process identity",
        "managed-surface-resolved": "Registered managed surface",
        "detected-transport-resolved":
            "Window that provably reaches one managed machine",
        "managed-surface-not-registered":
            "Managed transport without a host registration",
        "managed-surface-without-pid":
            "Managed transport without a process identity",
        "registered-process-not-verifiable":
            "Registered process can no longer be verified",
        "registered-pid-start-time-mismatch":
            "Process identity changed since registration",
        "registered-executable-mismatch":
            "Process is not the reviewed transport",
        "registered-arguments-mismatch":
            "Process was not started as this machine's application filter",
        "registered-domain-spec-unavailable":
            "VM specification is unavailable",
        "registered-domain-spec-drift":
            "VM specification changed since launch",
        "registered-domain-name-mismatch":
            "VM specification names another machine",
        "unsupported-network-profile":
            "VM specification has no reviewed network profile",
        "looking-glass-spec-policy-mismatch":
            "VM specification does not permit Looking Glass"
    })

    // Why the resolver could not place a window, in plain words: every
    // refusal it can give (transport_refusal) is listed, so no window reads
    // unresolved without its reason. An unlisted refusal fails validation.
    readonly property var provenanceRefusals: ({
        "arguments-unproven":
            "A transport's command line does not prove where it connects",
        "arguments-unreadable": "A process's command line cannot be read",
        "console-attachment-unproven":
            "A serial console's Machine cannot be proven from the host",
        "datagram-destination-unproven":
            "A datagram socket can send to any address, so its destinations cannot be proven",
        "descendant-not-inspectable":
            "A process of this window cannot be read by the host",
        "descriptors-unreadable": "A process's open files cannot be read",
        "destination-ambiguous": "A connection could belong to more than one Machine",
        "destination-unmatched": "A connection matches no reviewed Machine",
        "detection-failed": "The host could not finish reading this window",
        "display-connection-unproven": "A display connection's Machine cannot be proven",
        "domain-record-unsafe": "A Machine's runtime record is not safe to read",
        "host-evidence-stale":
            "Reading this window took longer than 1 s, so the result is too old to show Host",
        "host-processes-unsettled":
            "Other processes kept starting and ending while this window was read",
        "hypervisor-running":
            "A process of this window runs a virtual machine of its own",
        "inventory-unsafe": "The Machine address inventory is not safe to read",
        "looking-glass-contract-unavailable": "The Looking Glass policy cannot be read",
        "looking-glass-device-held": "A process holds the Looking Glass device",
        "looking-glass-device-not-held": "A viewer does not hold the Looking Glass device",
        "looking-glass-holder-unproven":
            "The Looking Glass device is not held by exactly one Machine",
        "looking-glass-spec-policy-mismatch":
            "The Machine's specification does not permit Looking Glass",
        "loopback-peer-unproven": "A local network connection's other end cannot be proven",
        "machine-display-connected": "A process is connected to a Machine's display",
        "machine-network-peer": "A process is connected into a Machine network",
        "machine-table-unavailable": "The Machine specifications cannot be read",
        "multiplexer-client": "A terminal multiplexer shows sessions the host cannot follow",
        "neighbour-table-unreadable": "The host's neighbour table cannot be read",
        "network-peer-unproven": "A network connection's destination cannot be proven",
        "network-table-unavailable": "The reviewed network policy cannot be read",
        "peer-not-current": "A connection's Machine address is no longer current",
        "peer-outside-network": "A connection's address is outside its Machine's network",
        "panel-identity-unproven":
            "This window runs the panel program, but not as the panel the host installed",
        "other-process-unreadable":
            "Another process of your session cannot be read, so it could hold this window's terminal or pipes",
        "pipe-peer-unproven": "A pipe's other end cannot be proven to stay inside this window",
        "process-table-unreadable": "The host process table cannot be read",
        "process-tree-changed": "The window's processes changed while they were read",
        "relayed-session": "A relay shows a session the host cannot follow",
        "runtime-directory-unsafe": "The runtime directory is not safe to read",
        "session-outside-window":
            "A process outside the window shares its session or holds its terminal",
        "shared-process": "One process draws several surfaces",
        "socket-state-changed": "A connection changed while it was read",
        "socket-unaccounted": "A socket of an unknown kind is open",
        "sockets-unreadable": "The host's socket tables cannot be read",
        "ssh-peer-unproven": "An SSH connection's destination cannot be proven",
        "surface-binding-unproven": "A window opened from this one cannot be told apart",
        "unaccounted-transport": "A transport without a proven destination is running",
        "unattributable-session": "A session cannot be tied to this window",
        "unix-peer-unproven": "A local socket's other end cannot be proven",
        "unsupported-network-profile": "A Machine has no reviewed network profile",
        "window-process-gone": "The window's process ended or is hidden",
        "x11-pid-unverifiable": "An X11 window names its own process, which proves nothing"
    })

    // The request the shell is waiting on, and the line handed to the
    // resolver process for it.
    property int provenanceRequest: 0
    property string provenanceRequestLine: ""
    property bool provenancePending: false

    // The surface the current observation belongs to, as pid/app/window and
    // the X11 flag.
    property string provenanceSurfaceKey: ""

    // The class and reason of the accepted answer for that surface; empty
    // while nothing valid has been accepted for it.
    property string provenanceAnswerClass: ""
    property string provenanceAnswerReason: ""

    // Sessions can start or end without a focus event. Recheck detected
    // guests after 2 s and other unregistered windows after 3 s. A Host
    // window is rechecked after 500 ms: operator decision of 2026-12-07,
    // it reads Host on process evidence no older than hostEvidenceMaxAgeMs
    // (the resolver's HOST_EVIDENCE_MAX_AGE). Each request starts an
    // evidence clock when it is sent; its Host answer is shown only until
    // that clock runs out, then the window reads Unknown with that reason
    // until a fresh answer arrives. So an SSH started in a Host window
    // shows its network, or Unknown, within one second. A scan spoiled by a
    // process that started or ended meanwhile (the resolver's
    // RESCANNED_REFUSALS, without the unreadable descendant, which can
    // last, and with other host processes that kept ending) says nothing
    // about the window: asked again at the Host pace.
    readonly property var provenanceSpoiledScans: [
        "descriptors-unreadable", "host-processes-unsettled",
        "process-tree-changed", "socket-state-changed", "sockets-unreadable"
    ]

    // What a session that is starting or connecting reads as. A surface
    // that was Host keeps the Host pace for provenanceConnectingMs after its
    // last Host answer, so it takes the network within a second of the
    // connection; a session that never proves its peer (a proxy) then falls
    // back to 3 s.
    readonly property var provenanceConnectingRefusals: [
        "ssh-peer-unproven", "unattributable-session"
    ]
    readonly property int provenanceConnectingMs: 10000
    property bool provenanceWasHost: false

    readonly property int provenanceRefreshDetectedMs: 2000
    readonly property int provenanceRefreshUnverifiedMs: 3000
    readonly property int provenanceRefreshHostMs: 500
    readonly property int hostEvidenceMaxAgeMs: 1000

    // The request whose Host window answer is shown (0: none), and the
    // newest request whose evidence clock has run out.
    property int provenanceHostRequest: 0
    property int provenanceEvidenceSpent: 0

    readonly property int provenanceRefreshMs: {
        if (state.focusSourceState !== "ok" || state.focusPayload.pid === null
            || state.provenanceSurfaceKey === ""
            || state.provenanceSurfaceKey !== state.provenanceSurfaceKeyFor(state.focusPayload))
            return 0;

        if (state.provenanceAnswerClass === "host-native"
            && state.hostWindowReasons.indexOf(state.provenanceAnswerReason) >= 0)
            return state.provenanceRefreshHostMs;

        if (state.provenanceAnswerClass === "detected-guest")
            return state.provenanceRefreshDetectedMs;

        if ((state.provenanceAnswerClass === "unverified-window"
             && state.provenanceAnswerReason === "unregistered-window")
            || (state.provenanceAnswerClass === "managed-unresolved"
                && state.provenanceAnswerReason === "managed-surface-not-registered"))
            return state.provenanceSpoiledScans.indexOf(state.provenanceObservation.refusal) >= 0
                || (state.provenanceWasHost
                    && state.provenanceConnectingRefusals.indexOf(
                        state.provenanceObservation.refusal) >= 0)
                ? state.provenanceRefreshHostMs
                : state.provenanceRefreshUnverifiedMs;

        return 0;
    }

    // A Host answer ages from its request, so the next request leaves
    // provenanceRefreshHostMs after the last one was sent, however long the
    // answer took: counted from the answer, two slow ones in a row would
    // outlast the evidence. The gap keeps a slow host from being asked
    // without a pause. A step of the wall clock costs one early or late
    // request; the evidence clocks do not depend on it.
    readonly property int provenanceRefreshGapMs: 100
    property real provenanceAskedAt: 0
    property int provenanceAnswerMs: 0

    readonly property int provenanceRefreshDelayMs:
        state.provenanceAnswerClass === "host-native"
        ? Math.max(state.provenanceRefreshHostMs - state.provenanceAnswerMs,
                   state.provenanceRefreshGapMs)
        : Math.max(state.provenanceRefreshMs, state.provenanceRefreshHostMs)

    property var provenanceObservation: state.provenanceResult(
        "loading", "", "", "", "resolver-loading",
        "Waiting for the provenance resolver"
    )

    // loading    nothing asked or answered yet
    // resolving  asked for this surface, no answer yet
    // resolved   the resolver named a reviewed identity (HOST or a guest)
    // unresolved the resolver refused to name one: fail closed
    // unavailable the resolver or the focus source could not answer
    readonly property var focusedProvenance: {
        const focus = state.sourceState(
            state.focusSourceState,
            state.focusObservedAt
        );

        if (focus === "loading")
            return state.provenanceResult(
                "loading", "", "", "", "focus-loading",
                "Waiting for the focused surface"
            );

        if (focus !== "ok")
            return state.provenanceResult(
                "unavailable", "", "", "", "focus-" + focus,
                "The focused surface is " + focus
            );

        return state.provenanceObservation;
    }

    // ADR 0039: while the focused window is fullscreen it covers the rail and
    // has no border, so the host draws a ring on the overlay layer instead.
    // Fail closed: every fullscreen window gets the ring unless the resolver
    // proved it is the host's own. A verified guest window gives it its
    // network colour; any other window the Unknown tone, because nothing
    // proves what it shows.
    //
    // Around a verified guest the ring shows for a few seconds with a label
    // when it becomes fullscreen, gets the focus or changes its answer, and
    // with "Show networks"; the keyboard light tells the network in between.
    // It stays around any window the host cannot place, while the keyboard
    // light does not follow the focused window or may have gone out because
    // nobody types, or when the setting says always. With "Show networks" a proven Host window
    // gets the Host grey ring as well.
    readonly property var fullscreenSurface: {
        const provenance = state.focusedProvenance;
        const fullscreen = state.focusSourceState === "ok"
            && state.focusPayload.fullscreen === true;
        // The focus report can change before its old answer is cleared.
        const key = state.provenanceSurfaceKeyFor(state.focusPayload);
        const current = state.provenanceSurfaceKey === key;
        const guest = current && provenance.state === "resolved"
            && provenance.source === "host-owned-vm-spec"
            && state.guestProvenanceIdentities.indexOf(provenance.identity) >= 0;
        const host = current && provenance.state === "resolved"
            && provenance.identity === "host"
            && provenance.source === "host-native";

        return {
            "fullscreen": fullscreen,
            "key": key,
            "guest": guest,
            "host": host,
            "identity": guest ? provenance.identity : "",
            "machine": guest ? String(provenance.domain) : "",
            "reason": current && provenance.state === "unresolved" ? provenance.reason : "",
            "pending": provenance.state === "loading" || provenance.state === "resolving"
                || (!current && provenance.available)
        };
    }

    // What the cue follows: the window and its answer, not the reports in
    // between, so the same window asked again with the same answer shows
    // nothing new.
    property var fullscreenCueTarget: null
    property real keyboardSince: 0

    // The lock takes the window's colour off the keyboard, and the ring has
    // to be there when the unlock shows the same window again. The notice
    // comes before the locker runs, so for a moment the service can still
    // confirm the colour: what it wrote up to here does not count. A locker
    // is up and seen well within these seconds, and then the service itself
    // says that the keyboard does not follow until the colour is back.
    readonly property int sessionLockNoticeSeconds: 5
    property real keyboardLockedUntil: 0

    function sessionLocking() {
        state.keyboardLockedUntil = state.wallNow() / 1000 + state.sessionLockNoticeSeconds;
    }

    onFullscreenSurfaceChanged: state.followFullscreenCue()

    function followFullscreenCue() {
        const surface = state.fullscreenSurface;
        const previous = state.fullscreenCueTarget;
        const next = surface.fullscreen && !surface.host ? surface : null;

        if (next === previous)
            return;

        if (previous && next && previous.key === next.key) {
            // A repeated report of this exact surface keeps the last answer
            // while the resolver checks it again.
            if (next.pending || (!previous.pending && previous.identity === next.identity
                    && previous.machine === next.machine && previous.reason === next.reason))
                return;
        }

        state.fullscreenCueTarget = next;
        state.keyboardSince = state.wallNow() / 1000;
        state.startFullscreenCue();
    }

    readonly property var fullscreenFrame: {
        const surface = state.fullscreenSurface;
        const showing = state.networksShown !== "off";
        const always = !state.fullscreenRingState.known
            || state.fullscreenRingState.value === "always";
        const follows = state.keyboardLight.follows === true && !state.inputIdle;
        const labelled = state.fullscreenCue || showing;
        // Only a placed guest lets the ring go: the keyboard then shows its
        // network. A window the host cannot place leaves the keyboard on the
        // operator's own colours, which say nothing, so its ring stays. The
        // same guest asked again keeps its last answer, as the cue does.
        const cue = state.fullscreenCueTarget;
        const placed = cue !== null && cue.guest && cue.key === surface.key
            && (surface.pending || (surface.guest && cue.identity === surface.identity
                && cue.machine === surface.machine));
        const visible = surface.fullscreen && (surface.host
            ? showing
            : always || !follows || labelled || !placed);

        return {
            "visible": visible,
            "identity": surface.guest ? surface.identity : (surface.host ? "host" : ""),
            "resolved": surface.guest || surface.host,
            "host": surface.host,
            "machine": surface.machine,
            "reason": surface.reason,
            "labelled": visible && labelled,
            // Why the ring is not brief: the setting, the keyboard light
            // (which may be out when nobody types), or a window the host
            // cannot place.
            "stays": visible && !surface.host && (always || !follows || !placed),
            "pending": surface.pending
        };
    }

    function startFullscreenCue() {
        state.fullscreenCueSerial += 1;
        state.fullscreenCue = state.fullscreenCueTarget !== null;

        if (state.fullscreenCue)
            fullscreenCueClock.restart();
        else
            fullscreenCueClock.stop();
    }

    // The cue's clock ran out; a later cue has a clock of its own.
    function fullscreenCueExpired(serial) {
        if (serial !== state.fullscreenCueSerial)
            return;

        // Keep the ring while the read is outstanding, even if an earlier
        // poll saw this guest's colour: the keyboard may have changed since.
        if (state.fullscreenCueTarget && state.fullscreenCueTarget.guest) {
            if (state.keyboardRecord.follows)
                state.keyboardRecord = { "follows": false, "reason": "keyboard-behind" };
            keyboardLightFile.reload();
        }

        state.fullscreenCue = false;
    }

    // The "Show networks" key: brief, then held, then off.
    function showNetworks() {
        state.networksSerial += 1;

        if (state.networksShown === "off") {
            state.networksShown = "brief";
            networksClock.restart();
        } else if (state.networksShown === "brief") {
            state.networksShown = "held";
            networksClock.stop();
        } else {
            state.networksShown = "off";
            networksClock.stop();
        }

        return state.networksShown;
    }

    function networksExpired(serial) {
        if (serial === state.networksSerial && state.networksShown === "brief")
            state.networksShown = "off";
    }

    Timer {
        id: fullscreenCueClock
        interval: state.fullscreenCueMs
        repeat: false
        onTriggered: state.fullscreenCueExpired(state.fullscreenCueSerial)
    }

    Timer {
        id: networksClock
        interval: state.networksBriefMs
        repeat: false
        onTriggered: state.networksExpired(state.networksSerial)
    }

    // ------------------------------------------------------ focused Machine
    //
    // Where am I typing? The bar answers from host-side facts only: the
    // focused-surface provenance above, the same resolution that colours
    // guest window borders, and the Machine inventory for the state its
    // sphere draws. A window title, the clipboard or guest-agent data never
    // enter. Anything that is not a proven host surface or one proven
    // Machine is unknown, a surface still being resolved included, so the
    // answer for a previous window never stays on the one that replaced it.
    //
    // host     the host's own desktop (nothing has focus), a window whose
    //          processes the resolver read and found reaching no Machine, or
    //          the platform's own panel, proven as the host installed it
    // machine  a verified viewer of one managed Machine has focus
    // unknown  focus cannot be placed: pending, unresolved, unavailable or
    //          stale, or the inventory names that Machine in another domain
    readonly property var focusedMachine: state.focusedMachineFor(
        state.focusedProvenance,
        state.sourceState(state.machinesSourceState, state.machinesObservedAt) === "ok"
            ? state.machines
            : null
    )

    function focusedMachineFor(provenance, inventory) {
        const unknown = {
            "kind": "unknown",
            "identity": "",
            "name": "",
            "machineState": "",
            "words": "Unknown",
            "reason": String(provenance.reason)
        };

        if (provenance.state !== "resolved")
            return unknown;

        if (provenance.identity === "host" && provenance.source === "host-native")
            return {
                "kind": "host",
                "identity": "host",
                "name": "",
                "machineState": "running",
                "words": "Host",
                "reason": String(provenance.reason)
            };

        if (state.guestProvenanceIdentities.indexOf(provenance.identity) < 0
            || provenance.source !== "host-owned-vm-spec"
            || typeof provenance.domain !== "string"
            || provenance.domain.length === 0)
            return unknown;

        // The inventory confirms the state the sphere draws. It never
        // supplies an identity: when it disagrees with the resolver about
        // the domain, neither is believed.
        let machineState = "";

        for (let index = 0; inventory !== null && index < inventory.length; index++) {
            const row = inventory[index];

            if (String(row.name) !== provenance.domain)
                continue;

            if (row.provenance !== provenance.identity) {
                unknown.reason = "The Machine inventory places " + provenance.domain
                    + " in another domain";
                return unknown;
            }

            machineState = String(row.state);
        }

        return {
            "kind": "machine",
            "identity": provenance.identity,
            "name": provenance.domain,
            "machineState": machineState,
            "words": provenance.domain + " · " + provenance.identity,
            "reason": String(provenance.reason)
        };
    }

    function provenanceResult(status, identity, source, domain, code, reason, refusal) {
        const labels = {
            "loading": "Waiting",
            "resolving": "Resolving",
            "resolved": "",
            "unresolved": "Unresolved",
            "unavailable": "Unavailable"
        };

        return {
            "available": status === "resolved",
            "state": status,
            "label": labels[status],
            "identity": identity,
            "source": source,
            "domain": domain,
            "reasonCode": code,
            "reason": reason,
            "refusal": refusal === undefined ? "" : refusal
        };
    }

    function provenanceUnavailable(code, reason) {
        return state.provenanceResult(
            "unavailable", "", "", "", code, reason
        );
    }

    function provenanceSurfaceKeyFor(surface) {
        return JSON.stringify([
            surface.pid, surface.app_id, surface.window_id, surface.xwayland
        ]);
    }

    // What the resolver is asked about: the lookup key and the X11 flag,
    // never the title.
    function provenanceRequestSurface(surface) {
        return {
            "pid": surface.pid,
            "app_id": surface.app_id,
            "window_id": surface.window_id,
            "xwayland": surface.xwayland
        };
    }

    // Each request starts an evidence clock as it is sent. The clock of the
    // Host answer on screen keeps running while the next request is out, so
    // the two clocks alternate.
    function startEvidenceClock(request) {
        const clock = provenanceEvidenceClockA.running
            && provenanceEvidenceClockA.request === state.provenanceHostRequest
            ? provenanceEvidenceClockB : provenanceEvidenceClockA;
        clock.request = request;
        clock.restart();
        state.provenanceAskedAt = state.clockNow();
    }

    // A request's clock ran out. A Host answer it produced is now too old.
    function provenanceEvidenceExpired(request) {
        state.provenanceEvidenceSpent = Math.max(state.provenanceEvidenceSpent, request);

        if (request <= 0 || request !== state.provenanceHostRequest)
            return;

        state.provenanceHostRequest = 0;
        state.provenanceObservation = state.provenanceResult(
            "unresolved", "", "", "", "host-evidence-expired",
            "The Host reading is older than 1 s and no fresh one has arrived"
        );
    }

    // The surface has not read Host for provenanceConnectingMs.
    function provenanceConnectingExpired() {
        state.provenanceWasHost = false;
    }

    function requestProvenance() {
        const surface = state.focusPayload;
        const key = state.provenanceSurfaceKeyFor(surface);

        // A new title reports the same window again, which a shell does as
        // it starts a command: only another surface forgets it was Host.
        if (key !== state.provenanceSurfaceKey)
            state.provenanceWasHost = false;

        // The Host answer on screen for this same window stays while its own
        // evidence clock runs, as while it is refreshed: without that, each
        // report would draw the warning ring for one resolver round trip.
        // The clock is not started again, so constant reports cannot keep it.
        const keep = key === state.provenanceSurfaceKey
            && state.provenanceHostRequest > 0;

        state.provenanceRequest += 1;
        state.startEvidenceClock(state.provenanceRequest);

        // Even an identical PID/window tuple may have been reused. Only a
        // fresh resolver check may restore any other identity.
        if (!keep) {
            state.provenanceHostRequest = 0;
            state.provenanceObservation = state.provenanceResult(
                "resolving", "", "", "", "resolver-pending",
                "Resolving host provenance"
            );
            state.provenanceAnswerClass = "";
            state.provenanceAnswerReason = "";
        }

        state.provenanceSurfaceKey = key;
        state.provenancePending = true;
        state.provenanceRequestLine = JSON.stringify({
            "request": state.provenanceRequest,
            "surface": state.provenanceRequestSurface(surface)
        });
    }

    // Keep the presentation while refreshing the same surface.
    // Returns true when a request was sent.
    function refreshProvenance() {
        const surface = state.focusPayload;

        if (state.provenancePending || state.provenanceRefreshMs === 0
            || state.provenanceSurfaceKeyFor(surface) !== state.provenanceSurfaceKey)
            return false;

        state.provenanceRequest += 1;
        state.startEvidenceClock(state.provenanceRequest);
        state.provenancePending = true;
        state.provenanceRequestLine = JSON.stringify({
            "request": state.provenanceRequest,
            "surface": state.provenanceRequestSurface(surface)
        });

        return true;
    }

    // The resolver process ended. Whatever it was answering is unknown.
    function provenanceStopped() {
        state.provenanceRequest += 1;
        state.provenanceHostRequest = 0;
        state.provenancePending = false;
        state.provenanceSurfaceKey = "";
        state.provenanceAnswerClass = "";
        state.provenanceAnswerReason = "";
        state.provenanceObservation = state.provenanceUnavailable(
            "resolver-stopped",
            "The provenance resolver is not running"
        );
    }

    // The latest request went unanswered for too long. Returns true when
    // the resolver should be restarted.
    function provenanceTimedOut() {
        if (!state.provenancePending)
            return false;

        state.provenanceRequest += 1;
        state.provenanceHostRequest = 0;
        state.provenancePending = false;
        state.provenanceSurfaceKey = "";
        state.provenanceAnswerClass = "";
        state.provenanceAnswerReason = "";
        state.provenanceObservation = state.provenanceUnavailable(
            "resolver-timeout",
            "The provenance resolver did not answer in time"
        );

        return true;
    }

    function validProvenance(value) {
        const invalid = state.provenanceUnavailable(
            "resolver-invalid",
            "The provenance answer failed validation"
        );

        if (value === null || typeof value !== "object" || Array.isArray(value)
            || value.schema !== 1
            || typeof value.resolved !== "boolean"
            || value.guest_metadata_authoritative !== false)
            return invalid;

        // The answer must be about the process the shell asked about.
        if (value.pid !== state.focusPayload.pid)
            return invalid;

        const code = String(value.reason);

        if (!Object.prototype.hasOwnProperty.call(state.provenanceReasons, code))
            return invalid;

        const reason = state.provenanceReasons[code];

        // A window nobody registered and a managed claim that failed are both
        // unresolved; each class carries only its own reasons.
        const unverifiedCodes = ["unregistered-window", "window-without-pid"];

        if (!value.resolved) {
            const unverified = unverifiedCodes.indexOf(code) >= 0;
            const refusal = value.transport_refusal;

            if (refusal !== undefined
                && (typeof refusal !== "string"
                    || !Object.prototype.hasOwnProperty.call(state.provenanceRefusals, refusal)))
                return invalid;

            if (value.surface_class !== (unverified ? "unverified-window" : "managed-unresolved")
                || value.trust !== null
                || value.presentation_identity !== "host"
                || value.trust_source !== null || value.domain !== null
                || value.network_profile !== null
                || value.wallpaper_allowed !== false || value.rgb_allowed !== false
                || code === "managed-surface-resolved" || code === "no-focused-client"
                || code === "detected-transport-resolved"
                || state.hostWindowReasons.indexOf(code) >= 0
                || (unverified && (code === "window-without-pid") !== (value.pid === null)))
                return invalid;

            return state.provenanceResult(
                "unresolved", "", "", "", code,
                refusal === undefined ? reason : state.provenanceRefusals[refusal],
                refusal === undefined ? "" : refusal
            );
        }

        // The empty desktop, or a Wayland window whose processes the
        // resolver read and found reaching no Machine. The window's answer
        // is Host only while its evidence clock runs (see above); it grants
        // no lasting wallpaper or RGB. The focus accent shows Host on the
        // keyboard under the same one-second bound.
        if (value.surface_class === "host-native") {
            const desktop = code === "no-focused-client"
                && value.pid === null
                && state.focusPayload.app_id === ""
                && state.focusPayload.window_id === "";
            const window = state.hostWindowReasons.indexOf(code) >= 0
                && Number.isInteger(value.pid) && value.pid > 0
                && state.focusPayload.xwayland === false;

            if (value.trust !== "host"
                || value.presentation_identity !== "host"
                || value.trust_source !== "host-native"
                || value.domain !== null || value.network_profile !== null
                || value.wallpaper_allowed !== desktop || value.rgb_allowed !== desktop
                || !(desktop || window))
                return invalid;

            return state.provenanceResult(
                "resolved", "host", "host-native", "", code, reason
            );
        }

        // A registered managed surface, or a window nobody registered whose
        // transport the resolver proved reaches one Machine. Each class
        // carries only its own reason and transport kinds.
        const guestClasses = {
            "managed-guest": {
                "code": "managed-surface-resolved",
                "kinds": ["looking-glass", "spice-console", "ssh", "guest-app"]
            },
            "detected-guest": {
                "code": "detected-transport-resolved",
                "kinds": ["looking-glass", "spice-console", "ssh", "serial-console"]
            }
        };

        if (Object.prototype.hasOwnProperty.call(guestClasses, value.surface_class)) {
            const identity = value.trust;
            const guestClass = guestClasses[value.surface_class];

            if (state.guestProvenanceIdentities.indexOf(identity) < 0
                || value.presentation_identity !== identity
                || value.network_profile !== identity
                || value.trust_source !== "host-owned-vm-spec"
                || typeof value.domain !== "string"
                || value.domain.length === 0
                || value.domain.length > 128
                || value.pid === null || code !== guestClass.code
                || guestClass.kinds.indexOf(value.surface_kind) < 0
                || typeof value.spec !== "string" || value.spec.length === 0
                || typeof value.spec_sha256 !== "string"
                || !/^[0-9a-f]{64}$/.test(value.spec_sha256)
                || value.wallpaper_allowed !== true || value.rgb_allowed !== true)
                return invalid;

            return state.provenanceResult(
                "resolved", identity, "host-owned-vm-spec", value.domain,
                code, reason
            );
        }

        return invalid;
    }

    function applyProvenancePayload(raw) {
        const parsed = state.parseJson(raw);

        // Completed, cancelled and old requests cannot publish another answer.
        if (!state.provenancePending)
            return;

        if (parsed === null || !Number.isInteger(parsed.request)) {
            state.provenancePending = false;
            state.provenanceHostRequest = 0;
            state.provenanceAnswerClass = "";
            state.provenanceAnswerReason = "";
            state.provenanceObservation = state.provenanceUnavailable(
                "resolver-invalid", "The provenance answer failed validation"
            );
            return;
        }

        if (parsed.request !== state.provenanceRequest)
            return;

        state.provenanceAnswerMs = Math.max(0, Math.min(
            state.clockNow() - state.provenanceAskedAt, state.provenanceTimeoutMs));
        state.provenancePending = false;
        state.provenanceHostRequest = 0;

        // Only a valid answer can keep the surface re-asked.
        state.provenanceAnswerClass = "";
        state.provenanceAnswerReason = "";

        if (parsed.schema !== 1) {
            state.provenanceObservation = state.provenanceUnavailable(
                "resolver-schema",
                "The provenance resolver answered with an unknown schema"
            );
            return;
        }

        if (parsed.status === "unavailable") {
            state.provenanceObservation = state.provenanceUnavailable(
                "resolver-refused",
                "Resolver: " + String(parsed.reason).slice(0, 160)
            );
            return;
        }

        if (parsed.status !== "ok") {
            state.provenanceObservation = state.provenanceUnavailable(
                "resolver-invalid",
                "The provenance answer failed validation"
            );
            return;
        }

        state.provenanceObservation = state.validProvenance(parsed.provenance);

        const accepted = state.provenanceObservation.state === "resolved"
            || state.provenanceObservation.state === "unresolved";

        if (state.provenanceObservation.state === "resolved"
            && state.hostWindowReasons.indexOf(state.provenanceObservation.reasonCode) >= 0) {
            state.provenanceWasHost = true;
            provenanceConnectingClock.restart();

            if (parsed.request <= state.provenanceEvidenceSpent)
                state.provenanceObservation = state.provenanceResult(
                    "unresolved", "", "", "", "host-evidence-expired",
                    "The Host reading arrived more than 1 s after it was asked for"
                );
            else
                state.provenanceHostRequest = parsed.request;
        }

        state.provenanceAnswerClass = accepted
            ? String(parsed.provenance.surface_class) : "";
        state.provenanceAnswerReason = accepted
            ? String(parsed.provenance.reason) : "";
    }

    // --------------------------------------------------------------- trust

    property var trustPayload: ({
        "text": "",
        "tooltip": "",
        "class": ""
    })

    // The reviewed GPU handoff ladder. SERVICES is deliberately absent: it
    // sits outside the GPU handoff entirely and can never hold a boot claim.
    readonly property var gpuLadder: ({
        "clean": 3,
        "dev": 2,
        "dirty": 1,
        "lab": 0
    })

    // Explicit host-owned boot claim. The identity is accepted only when the
    // bridge names a ladder identity at that identity's canonical rung; the
    // shell never parses a claim out of free text, a name or an appearance.
    property var trustClaim: ({
        "claimed": false,
        "identity": "",
        "level": -1,
        "outsidePolicy": false
    })

    // The one question every renderer asks before reading `trustClaim`:
    // loading, ok, stale or unavailable. Only "ok" allows "No claim this
    // boot"; any other state keeps the last valid claim, if there was one,
    // and must be presented with that qualifier.
    readonly property string trustClaimState:
        state.sourceState(state.trustSourceState, state.trustObservedAt)

    // Pure schema check, separate from the side effects so it can be tested
    // on its own. Returns the accepted claim, or null for anything that is
    // not an affirmative, internally consistent observation: malformed JSON,
    // arrays, error payloads, missing `known`, an off-ladder identity (which
    // includes SERVICES) or a rung that is not the identity's canonical rung.
    //
    // One unknown is itself an observation: the host saying that a domain
    // outside the GPU policy holds a passthrough device the hook never saw.
    // No rung describes the GPU then, so the recorded one is dropped rather
    // than kept, and only a reboot resets it.
    function validTrustObservation(parsed) {
        if (
            parsed !== null
            && typeof parsed === "object"
            && !Array.isArray(parsed)
            && parsed.ladder === "outside-policy"
        ) {
            if (
                parsed.known !== false
                || parsed.claimed !== false
                || (parsed.identity !== null && parsed.identity !== undefined)
                || (parsed.level !== null && parsed.level !== undefined)
            )
                return null;

            return {
                "claimed": false,
                "identity": "",
                "level": -1,
                "outsidePolicy": true
            };
        }

        if (
            parsed === null
            || typeof parsed !== "object"
            || Array.isArray(parsed)
            || parsed.known !== true
            || typeof parsed.claimed !== "boolean"
            || String(parsed.class) === "error"
        )
            return null;

        if (!parsed.claimed) {
            if (
                (parsed.identity !== null && parsed.identity !== undefined)
                || (parsed.level !== null && parsed.level !== undefined)
            )
                return null;

            return {
                "claimed": false,
                "identity": "",
                "level": -1,
                "outsidePolicy": false
            };
        }

        const identity =
            typeof parsed.identity === "string" ? parsed.identity : "";
        const rung = state.gpuLadder.hasOwnProperty(identity)
            ? state.gpuLadder[identity]
            : undefined;

        if (rung === undefined || parsed.level !== rung)
            return null;

        return {
            "claimed": true,
            "identity": identity,
            "level": rung,
            "outsidePolicy": false
        };
    }

    function applyTrustPayload(raw) {
        const claim = state.validTrustObservation(state.parseJson(raw));

        if (claim === null) {
            // Keep the last valid claim: a restriction that was observed
            // does not disappear because a later read failed. Every renderer
            // qualifies it through trustClaimState.
            state.trustSourceState = "unavailable";
            state.trustPayload = {
                "text": "",
                "tooltip": "Trust claim could not be read",
                "class": "error"
            };
            return;
        }

        state.trustPayload = state.parsePayload(raw, "");
        state.trustClaim = claim;
        state.trustSourceState = "ok";
        state.trustObservedAt = state.clockNow();
    }

    // ----------------------------------------------------------------- GPU

    property var ramPayload: ({ "text": "", "tooltip": "", "class": "" })
    property var gpuPayload: ({ "text": "", "tooltip": "", "class": "" })

    // Structured GPU facts from the bridge. `known` separates "the host
    // reported ownership" from "the host could not tell us"; an empty owner
    // inside a known reading means there is no current owner, which is a
    // different fact from an unknown one.
    property var gpuOwnershipObserved: ({
        "known": false,
        "owner": "",
        "bound": false
    })

    // What presentation reads: the observation while it is current, and
    // "unknown" once it is stale or unavailable. An aged reading of an owner
    // is not a current owner.
    readonly property var gpuOwnership:
        state.sourceState(state.gpuSourceState, state.gpuObservedAt) === "ok"
        ? state.gpuOwnershipObserved
        : ({ "known": false, "owner": "", "bound": false })

    readonly property bool gpuHeld:
        state.gpuOwnership.known
        && String(state.gpuOwnership.owner).length > 0

    function applyGpuPayload(raw) {
        const parsed = state.parseJson(raw);

        if (parsed === null) {
            state.gpuSourceState = "unavailable";
            state.gpuOwnershipObserved = {
                "known": false,
                "owner": "",
                "bound": false
            };
            state.gpuPayload = {
                "text": "",
                "tooltip": "GPU ownership could not be read",
                "class": "error"
            };
            return;
        }

        state.gpuPayload = state.parsePayload(raw, "");

        state.gpuOwnershipObserved =
            parsed.known === true
            ? {
                "known": true,
                "owner":
                    typeof parsed.owner === "string" ? parsed.owner : "",
                "bound": parsed.bound === true
              }
            : {
                "known": false,
                "owner": "",
                "bound": false
              };

        state.gpuSourceState = "ok";
        state.gpuObservedAt = state.clockNow();
    }

    // ------------------------------------------------------------ machines

    property var vmPayload: ({ "text": "", "tooltip": "", "class": "" })

    property var machines: []
    property bool machinesAvailable: false

    // Rises whenever the observed inventory changes, including when it
    // becomes unavailable. A confirmation or capability answer captured
    // against an older generation is invalidated rather than used.
    property int machinesGeneration: 0
    property string machinesSignature: ""

    // Raw libvirt observations own running state, including product drift.
    readonly property int machinesRunning:
        state.observedDomains.filter(row => row.state === "running").length

    readonly property int externalMachinesRunning:
        state.outsideDomains.filter(row => row.state === "running").length

    readonly property int managedMachinesRunning:
        state.machinesRunning - state.externalMachinesRunning

    readonly property string runningMachinesSummary: {
        if (!state.outsideDomainsAvailable)
            return "Running inventory unavailable";

        if (state.observedDomains.some(row => row.state === "unknown"))
            return "Running state unknown";

        const stale = state.sourceState("ok", state.outsideDomainsObservedAt) === "stale";
        const prefix = stale ? "Last observed: " : "";
        const active = row => ["running", "shut off", "crashed", "unknown"].indexOf(row.state) < 0;
        const otherActive = state.observedDomains.filter(active).length;
        if (!state.machinesAvailable)
            return prefix + state.machinesRunning
                + " running · managed membership unavailable"
                + (otherActive ? " · " + otherActive + " active (not running)" : "");

        let summary = prefix + state.managedMachinesRunning + " managed running · "
            + state.externalMachinesRunning + " external running";
        const externalActive = state.outsideDomains.filter(active).length;
        const managedActive = otherActive - externalActive;
        if (managedActive)
            summary += " · " + managedActive + " managed active (not running)";
        if (externalActive)
            summary += " · " + externalActive + " external active (not running)";
        return summary;
    }

    // Product membership stays registry-owned. Other libvirt domains are
    // visible read-only in Machines and Diagnostics, with no native actions.
    property var observedDomains: []
    property bool outsideDomainsAvailable: false

    readonly property var outsideDomains: {
        const product = new Set(state.machines.map(row => row.name));
        return state.observedDomains.filter(row => !product.has(row.name)).map(row =>
            Object.assign({}, row, {
                "lifecycle": state.machinesAvailable ? "external" : "unknown"
            })
        );
    }

    function uniqueMachineNames(rows) {
        return new Set(rows.map(row => row.name)).size === rows.length;
    }

    function outsideDomainKind(row) {
        if (!state.machinesAvailable)
            return "Membership unknown";

        if (row.managed === true)
            return state.productName + " fixture";

        if (row.managed === false)
            return "External domain";

        return "Unreadable domain";
    }

    function observedAttachments(names) {
        return Array.isArray(names) && names.every(name => typeof name === "string"
            && name.trim().length > 0 && !/[\x00-\x1f\x7f]/.test(name)) ? names : null;
    }

    function applyOutsideDomainsPayload(raw) {
        const parsed = state.parseJson(raw);

        if (
            parsed === null
            || parsed.machines_available !== true
            || !Array.isArray(parsed.machines)
            || !parsed.machines.every(
                row => row
                    && typeof row.name === "string"
                    && row.name.length > 0
                    && typeof row.state === "string"
            )
            || !state.uniqueMachineNames(parsed.machines)
        ) {
            state.observedDomains = [];
            state.outsideDomainsAvailable = false;
            return;
        }

        // Attachments are passed through as observed: null when the domain
        // could not be read, never guessed. They grant no identity.
        state.observedDomains = parsed.machines.map(row => ({
            "name": row.name,
            "state": row.state,
            "networks": state.observedAttachments(row.networks),
            "memory_mb": Number.isInteger(row.memory_mb) && row.memory_mb > 0 ? row.memory_mb : null,
            "vcpus": Number.isInteger(row.vcpus) && row.vcpus > 0 ? row.vcpus : null,
            "provenance": "unclassified",
            "managed": row.managed === true
                ? true
                : row.managed === false ? false : null
        }));
        state.outsideDomainsAvailable = true;
        state.outsideDomainsObservedAt = state.clockNow();
    }

    readonly property var provenanceOrder: [
        "clean",
        "dev",
        "services",
        "dirty",
        "lab",
        "unclassified"
    ]

    function machinesWithProvenance(identity) {
        let count = 0;

        for (let index = 0; index < state.machines.length; index++) {
            if (String(state.machines[index].provenance) === String(identity))
                count += 1;
        }

        return count;
    }

    // Selection is an identifier; this resolves it against the current
    // snapshot every time, so a removed machine resolves to null instead of
    // a stale object.
    function machineById(identifier) {
        const name = String(identifier);

        if (name.length === 0)
            return null;

        for (let index = 0; index < state.machines.length; index++) {
            if (String(state.machines[index].name) === name)
                return state.machines[index];
        }

        return null;
    }

    function validMachineRow(row) {
        return row
            && typeof row.name === "string" && row.name.length > 0
            && typeof row.state === "string"
            && typeof row.gpu === "string"
            && state.provenanceOrder.indexOf(row.provenance) >= 0;
    }

    function applyMachinePayload(raw) {
        const parsed = state.parseJson(raw);

        // Clear old observations on failure; never present a stale VM as live.
        if (parsed === null) {
            state.machines = [];
            state.machinesAvailable = false;
            state.machinesSourceState = "unavailable";
            state.vmPayload = {
                "text": "",
                "tooltip": "Machine inventory could not be read",
                "class": "error"
            };
            state.machinesGeneration += 1;
            state.applyCounters(null);
            return;
        }

        state.vmPayload = state.parsePayload(raw, "");

        if (
            parsed.machines_available !== true
            || !Array.isArray(parsed.machines)
            || !parsed.machines.every(row => state.validMachineRow(row))
            || !state.uniqueMachineNames(parsed.machines)
        ) {
            state.machines = [];
            state.machinesAvailable = false;
            state.machinesSourceState = "unavailable";
            state.machinesGeneration += 1;
            state.applyCounters(null);
            return;
        }

        // The generation moves when what the host reports moves: a machine
        // appears, disappears or changes state or configuration. An
        // identical poll is a fresher observation of the same facts, so an
        // open exact-name confirmation is not thrown away every 30 seconds.
        const signature = JSON.stringify(parsed.machines);
        const changed =
            !state.machinesAvailable
            || signature !== state.machinesSignature;

        state.machines = parsed.machines.map(row => Object.assign({}, row, {
            networks: state.observedAttachments(row.networks)
        }));
        state.machinesSignature = signature;
        state.machinesAvailable = true;
        state.machinesSourceState = "ok";
        state.machinesObservedAt = state.clockNow();
        state.applyCounters(parsed.counters);

        if (changed)
            state.machinesGeneration += 1;
    }

    // ----------------------------------------------------- load and traffic
    //
    // The inventory carries raw counters beside its rows (never in them, so
    // the signature above moves only with a fact): each running Machine's
    // CPU time and vCPU count, and per network the bytes its running
    // Machines' interfaces received and sent, with one monotonic sample time.
    // A rate needs two consecutive samples of the same thing. The first
    // sample, a counter that fell (a restart), a different vCPU count or
    // interface set, a gap longer than the stale threshold or an invalid
    // object gives no rate: the fact is unknown, never 0. So does a network
    // with no interface: nothing was observed there.

    property var counterSample: null
    property var machineLoadObserved: ({})
    property var networkTrafficObserved: ({})

    // Share of its vCPUs each running Machine used between the last two
    // samples, 0..1, and each network's bytes per second (received plus
    // sent). A name that is absent has no reading. Both are empty unless
    // the Machine inventory is current.
    readonly property bool countersCurrent:
        state.sourceState(state.machinesSourceState, state.machinesObservedAt) === "ok"
    readonly property var machineLoad: state.countersCurrent ? state.machineLoadObserved : ({})
    readonly property var networkInterfaceRates: state.countersCurrent ? state.networkTrafficObserved : ({})
    readonly property var networkTraffic: {
        const totals = {};
        for (const [name, rates] of Object.entries(state.networkInterfaceRates))
            totals[name] = rates.rx + rates.tx;
        return totals;
    }

    function counterValue(value) {
        return typeof value === "number" && Number.isFinite(value) && value >= 0;
    }

    function validCounters(counters) {
        const plain = value => value !== null && typeof value === "object" && !Array.isArray(value);

        if (!plain(counters) || counters.available !== true
            || !state.counterValue(counters.sampled_ns) || counters.sampled_ns === 0
            || !plain(counters.machines) || !plain(counters.networks))
            return false;

        for (const name of Object.keys(counters.machines)) {
            const row = counters.machines[name];

            if (!plain(row) || !state.counterValue(row.cpu_time_ns)
                || !Number.isInteger(row.vcpus) || row.vcpus <= 0)
                return false;
        }

        for (const name of Object.keys(counters.networks)) {
            const row = counters.networks[name];

            if (!plain(row) || !state.counterValue(row.rx_bytes) || !state.counterValue(row.tx_bytes)
                || !Array.isArray(row.interfaces)
                || !row.interfaces.every(item => typeof item === "string")
                || new Set(row.interfaces).size !== row.interfaces.length)
                return false;
        }

        return true;
    }

    function applyCounters(counters) {
        const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

        if (!state.validCounters(counters)) {
            state.counterSample = null;
            state.machineLoadObserved = ({});
            state.networkTrafficObserved = ({});
            return;
        }

        const previous = state.counterSample;
        const seconds = previous === null ? 0 : (counters.sampled_ns - previous.sampled_ns) / 1e9;
        const loads = {};
        const traffic = {};

        if (seconds > 0 && seconds <= state.staleSeconds) {
            for (const name of Object.keys(counters.machines)) {
                const now = counters.machines[name];
                const then = own(previous.machines, name) ? previous.machines[name] : null;

                if (then === null || then.vcpus !== now.vcpus || now.cpu_time_ns < then.cpu_time_ns)
                    continue;

                loads[name] = Math.min(1, (now.cpu_time_ns - then.cpu_time_ns) / 1e9 / seconds / now.vcpus);
            }

            for (const name of Object.keys(counters.networks)) {
                const now = counters.networks[name];
                const then = own(previous.networks, name) ? previous.networks[name] : null;

                // No interface observed is no reading, not a quiet network.
                if (then === null || now.interfaces.length === 0
                    || then.interfaces.slice().sort().join("\n") !== now.interfaces.slice().sort().join("\n")
                    || now.rx_bytes < then.rx_bytes || now.tx_bytes < then.tx_bytes)
                    continue;

                traffic[name] = {
                    "rx": (now.rx_bytes - then.rx_bytes) / seconds,
                    "tx": (now.tx_bytes - then.tx_bytes) / seconds
                };
            }
        }

        state.counterSample = counters;
        state.machineLoadObserved = loads;
        state.networkTrafficObserved = traffic;
    }

    // ------------------------------------------------- rules between networks
    //
    // The flows the host allows between two different networks, each as
    // { "from", "to", "name" }. The frozen flow matrix (docs/network-flows.md,
    // rendered into roles/lab_isolation's ruleset) declares none: every
    // ordered pair is dropped, so this is empty and the seal draws no rule
    // pulse. tests/sfere_live_layer_contract.py derives the allowed pairs
    // from the rendered ruleset and holds this list equal to them; a fixture
    // may set it to show what a declared rule would look like.
    property var networkRules: []

    // -------------------------------------------------------- capabilities
    //
    // What the reviewed machine bridge says may be done to the selected
    // machine, as an observation like any other. MachineActions carries the
    // request and the raw reply; this object decides whether the reply is
    // the answer to the current question. A reply is accepted only when its
    // request serial is the one outstanding, it names the machine that was
    // asked about, and every entry has the reviewed shape. Anything else is
    // discarded (a superseded request) or recorded as unavailable (a broken
    // answer to the current request), never adopted.

    readonly property var capabilityVerbNames: [
        "start",
        "start-gpu",
        "start-no-gpu",
        "shutdown",
        "reboot",
        "console",
        "ssh",
        "looking-glass",
        "restart-capture",
        "verify-existing",
        "close-access",
        "force-stop",
        "diagnostics"
    ]

    property var capabilityRequest: ({
        "serial": 0,
        "machine": "",
        "generation": -1
    })

    property var machineCapabilities: ({
        "machine": "",
        "generation": -1,
        "state": "idle",
        "verbs": ({}),
        "facts": null,
        "detail": "",
        "observedAt": 0
    })

    function beginCapabilityRequest(serial, machine, generation) {
        const name = String(machine);

        state.capabilityRequest = {
            "serial": serial,
            "machine": name,
            "generation": typeof generation === "number" ? generation : -1
        };

        // A different machine never inherits the previous machine's answer.
        // The same machine keeps its answer, bound to its own generation,
        // until the new one arrives.
        if (state.machineCapabilities.machine !== name) {
            state.machineCapabilities = {
                "machine": name,
                "generation": -1,
                "state": "loading",
                "verbs": ({}),
                "facts": null,
                "detail": "",
                "observedAt": 0
            };
        }
    }

    function clearCapabilities() {
        state.capabilityRequest = {
            "serial": -1,
            "machine": "",
            "generation": -1
        };
        state.machineCapabilities = {
            "machine": "",
            "generation": -1,
            "state": "idle",
            "verbs": ({}),
            "facts": null,
            "detail": "",
            "observedAt": 0
        };
    }

    // Pure schema check. Returns clean verbs and facts, or null.
    // A newer bridge may answer verbs this shell does not know: they are
    // skipped, never offered and never shown. A known verb with another
    // shape, another machine or another phase still refuses the answer.
    function validCapabilityAnswer(parsed, machine) {
        if (
            parsed === null
            || typeof parsed !== "object"
            || Array.isArray(parsed)
            || parsed.phase !== "capabilities"
            || parsed.machine === null
            || typeof parsed.machine !== "object"
            || Array.isArray(parsed.machine)
            || parsed.machine.name !== machine
            || parsed.verbs === null
            || typeof parsed.verbs !== "object"
            || Array.isArray(parsed.verbs)
        )
            return null;

        const verbs = {};

        for (const key of Object.keys(parsed.verbs)) {
            if (state.capabilityVerbNames.indexOf(key) < 0)
                continue;

            const entry = parsed.verbs[key];

            if (
                entry === null
                || typeof entry !== "object"
                || typeof entry.available !== "boolean"
                || typeof entry.reason !== "string"
            )
                return null;

            verbs[key] = {
                "available": entry.available,
                "reason": entry.reason
            };
        }

        const facts = parsed.machine;

        return {
            "verbs": verbs,
            "facts": {
                "name": machine,
                "state": typeof facts.state === "string" ? facts.state : "unknown",
                "managed": typeof facts.managed === "boolean" ? facts.managed : null,
                "vfio": typeof facts.vfio === "boolean" ? facts.vfio : null,
                // Whether its definition lets a start choose the GPU
                // (ADR 0019). Only the bridge's own true is a lease.
                "gpuLease": facts.gpu_lease === true
            }
        };
    }

    function applyCapabilityAnswer(serial, machine, raw, exitCode, detail) {
        const request = state.capabilityRequest;

        // Superseded, cancelled or foreign: not an answer to the question
        // currently being asked.
        if (serial !== request.serial || String(machine) !== request.machine)
            return false;

        // Spend the request before publishing: a late exit after a timeout
        // or a duplicate callback cannot replace this result.
        state.capabilityRequest = { "serial": -1, "machine": "", "generation": -1 };

        const parsed = state.parseJson(raw);
        const answer =
            exitCode === 0
            ? state.validCapabilityAnswer(parsed, request.machine)
            : null;

        if (answer === null) {
            const refusal = parsed !== null && parsed.phase === "refused"
                && typeof parsed.reason === "string" ? parsed.reason.trim() : "";
            state.machineCapabilities = {
                "machine": request.machine,
                "generation": request.generation,
                "state": "unavailable",
                "verbs": ({}),
                "facts": null,
                "detail":
                    String(detail).length > 0
                    ? String(detail)
                    : refusal.length > 0 ? refusal
                    : exitCode !== 0 ? "The machine bridge exited with code " + exitCode
                    : String(raw).trim().length === 0 ? "The machine bridge returned no capability data"
                    : state.shellOutdated ? state.shellOutdatedNotice
                    : "The machine bridge returned invalid capability data",
                "observedAt": 0
            };
            return false;
        }

        state.machineCapabilities = {
            "machine": request.machine,
            "generation": request.generation,
            "state": "ok",
            "verbs": answer.verbs,
            "facts": answer.facts,
            "detail": "",
            "observedAt": state.clockNow()
        };
        return true;
    }

    // ------------------------------------------------------ shell currency
    //
    // An apply that installs newer shell code but cannot replace this shell
    // (ADR 0061 refuses while a Machine connection opened from the shell is
    // its child) leaves a record in the user's runtime directory (ADR 0074).
    // The first reading is the baseline: a record that already existed was
    // written before this process loaded the installed desktop. A different
    // reading later means the installed desktop is newer than the code
    // running here. That cannot change until the shell is replaced, so the
    // state never clears. An unreadable record (null) counts as different;
    // an absent one ("") never does.

    readonly property string shellOutdatedNotice:
        "The shell is older than the installed desktop: close the Machine "
        + "connections opened from the shell, then reapply"

    property bool shellOutdated: false
    property bool shellRecordRead: false
    property var shellRecordBaseline: null

    function shellRecordNewer(baseline, current) {
        return current !== baseline && current !== "";
    }

    function applyShellRecord(text) {
        const current = text === null ? null : String(text);

        if (!state.shellRecordRead) {
            state.shellRecordRead = true;
            state.shellRecordBaseline = current;
            return;
        }

        if (state.shellRecordNewer(state.shellRecordBaseline, current))
            state.shellOutdated = true;
    }

    // --------------------------------------------------------- diagnostics

    // Local results belong to the captured Machine and request, never general
    // activity. A selection change neither cancels nor redirects a collection.
    property var diagnosticsRequest: null
    property var diagnosticsResults: ({})

    function diagnosticsFor(machine) {
        return state.diagnosticsResults[String(machine)] || {
            "state": "idle", "archive": "", "detail": ""
        };
    }

    function setDiagnostics(machine, result) {
        const updated = Object.assign({}, state.diagnosticsResults);
        updated[String(machine)] = result;
        state.diagnosticsResults = updated;
    }

    function beginDiagnostics(requestId, machine) {
        state.diagnosticsRequest = { "id": String(requestId), "machine": String(machine) };
        state.setDiagnostics(machine, { "state": "collecting", "archive": "", "detail": "Collecting diagnostics…" });
    }

    function applyDiagnostics(requestId, machine, raw, exitCode, detail) {
        const request = state.diagnosticsRequest;
        if (request === null || request.id !== requestId || request.machine !== machine)
            return false;
        // Spend the request before publishing any result; late replies cannot
        // overwrite it, and retry gets a distinct id.
        state.diagnosticsRequest = null;
        const result = exitCode === 0 ? state.parseJson(raw) : null;
        const count = value => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
        if (result === null || typeof result !== "object" || Array.isArray(result)
            || result.phase !== "diagnostics" || result.request_id !== request.id
            || result.machine !== request.machine
            || ["host-only", "host-and-guest"].indexOf(result.scope) < 0
            || typeof result.archive !== "string" || result.archive[0] !== "/"
            || result.archive.length > 4096 || /[\x00-\x1f\x7f]/.test(result.archive)
            || !count(result.collected) || result.collected === 0
            || !count(result.unavailable) || !count(result.redactions)) {
            const reasons = ["Diagnostics collection timed out", "Diagnostics collection was interrupted",
                "Diagnostics could not be started", "Diagnostics could not be collected"];
            state.setDiagnostics(machine, { "state": "failed", "archive": "",
                "detail": reasons.indexOf(detail) >= 0 ? detail : "Diagnostics did not return a valid saved archive" });
            return false;
        }
        state.setDiagnostics(machine, { "state": result.unavailable > 0 ? "partial" : "saved",
            "archive": result.archive, "scope": result.scope, "collected": result.collected,
            "unavailable": result.unavailable, "redactions": result.redactions, "detail": "" });
        return true;
    }

    // ------------------------------------------------------- stream health
    //
    // What `hyperlabctl looking-glass health` last said about one Linux
    // Machine's Looking Glass stream (ADR 0045), bound to the request that
    // asked for it. A late, foreign or malformed answer is never adopted; a
    // broken answer to the current request is "unavailable", never a guessed
    // health.

    readonly property var streamHealthWords: [
        "ok", "stalled", "sender-down", "idle", "starting",
        "guest-unresponsive", "unknown"
    ]
    readonly property var streamStateWords: [
        "streaming", "stalled", "restarting", "idle", "starting", "stopped",
        "unknown"
    ]

    property var streamHealthRequest: ({ "serial": 0, "machine": "" })

    property var streamHealth: ({
        "machine": "",
        "state": "idle",
        "health": "",
        "agent": "",
        "sender": "",
        "stream": "",
        "noFrameSeconds": -1,
        "detail": "",
        "observedAt": 0
    })

    function beginStreamHealth(serial, machine) {
        const name = String(machine);

        state.streamHealthRequest = { "serial": serial, "machine": name };

        // Another machine never inherits this one's answer.
        if (state.streamHealth.machine !== name) {
            state.streamHealth = {
                "machine": name,
                "state": "loading",
                "health": "",
                "agent": "",
                "sender": "",
                "stream": "",
                "noFrameSeconds": -1,
                "detail": "",
                "observedAt": 0
            };
        }
    }

    function validStreamHealth(parsed, machine) {
        if (
            parsed === null
            || typeof parsed !== "object"
            || Array.isArray(parsed)
            || parsed.phase !== "stream-health"
            || parsed.machine !== machine
        )
            return null;

        const report = parsed.health;

        if (
            report === null
            || typeof report !== "object"
            || Array.isArray(report)
            || report.machine !== machine
            || state.streamHealthWords.indexOf(report.health) < 0
            || ["yes", "no"].indexOf(report.agent) < 0
            || ["running", "absent"].indexOf(report.sender) < 0
            || state.streamStateWords.indexOf(report.stream) < 0
        )
            return null;

        // How long a streaming sender has had no new frame: information,
        // not a failure (a still desktop probably sends none). Absent or null when
        // the stream is not silent; anything else is a malformed answer.
        const silence = report.no_frame_seconds;

        if (
            silence !== undefined
            && silence !== null
            && !(Number.isInteger(silence) && silence >= 0)
        )
            return null;

        return {
            "health": report.health,
            "agent": report.agent,
            "sender": report.sender,
            "stream": report.stream,
            "noFrameSeconds":
                silence === undefined || silence === null ? -1 : silence
        };
    }

    function applyStreamHealth(serial, machine, raw, exitCode, detail) {
        const request = state.streamHealthRequest;

        if (serial !== request.serial || String(machine) !== request.machine)
            return false;

        const answer =
            exitCode === 0
            ? state.validStreamHealth(state.parseJson(raw), request.machine)
            : null;

        if (answer === null) {
            state.streamHealth = {
                "machine": request.machine,
                "state": "unavailable",
                "health": "",
                "agent": "",
                "sender": "",
                "stream": "",
                "noFrameSeconds": -1,
                "detail":
                    String(detail).length > 0
                    ? String(detail)
                    : "The stream health check did not answer",
                "observedAt": 0
            };
            return false;
        }

        state.streamHealth = {
            "machine": request.machine,
            "state": "ok",
            "health": answer.health,
            "agent": answer.agent,
            "sender": answer.sender,
            "stream": answer.stream,
            "noFrameSeconds": answer.noFrameSeconds,
            "detail": "",
            "observedAt": state.clockNow()
        };
        return true;
    }

    // ------------------------------------------------------------ creation
    //
    // What the reviewed bridge says may be created, as an observation (ADR
    // 0017). The plan is computed by the Machine factory; presentation only
    // shows it and builds a request from it. The bridge checks every request
    // against the plan again and the factory checks it a third time, so a
    // problem found here is advice that saves a round trip, never authority.
    // No password and no key material ever cross this boundary.

    readonly property var createResourceProfiles: [
        "minimum",
        "balanced",
        "performance",
        "custom"
    ]

    property var createPlan: ({
        "state": "idle",
        "templates": [],
        "guestKey": null,
        "pattern": "",
        "hostVcpus": 0,
        "detail": "",
        "observedAt": 0
    })

    function beginCreatePlan() {
        state.createPlan = Object.assign({}, state.createPlan, {
            "state": "loading",
            "detail": ""
        });
    }

    function createInteger(value) {
        return typeof value === "number" && Number.isInteger(value) && value > 0;
    }

    function createWord(value) {
        return typeof value === "string" && /^[a-z0-9][a-z0-9-]{0,63}$/.test(value);
    }

    // Pure schema check. Returns the clean plan, or null.
    function validCreatePlan(parsed) {
        if (
            parsed === null
            || typeof parsed !== "object"
            || parsed.phase !== "create-plan"
            || parsed.plan === null
            || typeof parsed.plan !== "object"
        )
            return null;

        const plan = parsed.plan;
        const key = plan.guest_key;

        if (
            plan.schema !== 1
            || typeof plan.machine_id_pattern !== "string"
            || plan.host === null
            || typeof plan.host !== "object"
            || !state.createInteger(plan.host.vcpus)
            || key === null
            || typeof key !== "object"
            || typeof key.available !== "boolean"
            || typeof key.reason !== "string"
            || !Array.isArray(plan.templates)
        )
            return null;

        const templates = [];

        for (const entry of plan.templates) {
            if (
                entry === null
                || typeof entry !== "object"
                || !state.createWord(entry.id)
                || typeof entry.display_name !== "string"
                || typeof entry.creatable !== "boolean"
                || typeof entry.blocked_reason !== "string"
                || !Array.isArray(entry.lifecycles)
                || entry.lifecycles.length === 0
                || !entry.lifecycles.every(
                    lifecycle => lifecycle === "permanent" || lifecycle === "disposable")
                || !Array.isArray(entry.network_profiles)
                || !entry.network_profiles.every(
                    network => state.provenanceOrder.indexOf(network) >= 0
                        && network !== "unclassified")
                || !Array.isArray(entry.resource_profiles)
                || !entry.resource_profiles.every(
                    profile => state.createResourceProfiles.indexOf(profile) >= 0)
                || entry.profiles === null
                || typeof entry.profiles !== "object"
                || entry.provision === null
                || typeof entry.provision !== "object"
                || typeof entry.provision.password !== "boolean"
            )
                return null;

            const custom = entry.custom;

            if (entry.resource_profiles.indexOf("custom") >= 0) {
                if (
                    custom === null
                    || typeof custom !== "object"
                    || !state.createInteger(custom.memory_mb_min)
                    || !state.createInteger(custom.vcpus_min)
                    || !state.createInteger(custom.vcpus_max)
                    || !state.createInteger(custom.disk_gib_min)
                    || custom.vcpus_min > custom.vcpus_max
                )
                    return null;
            }

            const profiles = {};

            for (const name of entry.resource_profiles) {
                if (name === "custom")
                    continue;

                const values = entry.profiles[name];

                if (
                    values === null
                    || typeof values !== "object"
                    || !(values.memory_mb === "auto" || state.createInteger(values.memory_mb))
                    || !state.createInteger(values.vcpus)
                    || !state.createInteger(values.disk_gib)
                )
                    return null;

                profiles[name] = {
                    "memory_mb": values.memory_mb,
                    "vcpus": values.vcpus,
                    "disk_gib": values.disk_gib
                };
            }

            templates.push({
                "id": entry.id,
                "displayName": entry.display_name,
                "os": typeof entry.os === "string" ? entry.os : "",
                "device": entry.device_capability === "vfio" ? "vfio" : "standard",
                "lifecycles": entry.lifecycles.slice(),
                "defaultLifecycle":
                    entry.lifecycles.indexOf(entry.default_lifecycle) >= 0
                    ? entry.default_lifecycle
                    : entry.lifecycles[0],
                "networks": entry.network_profiles.slice(),
                "defaultNetwork":
                    entry.network_profiles.indexOf(entry.default_network) >= 0
                    ? entry.default_network
                    : entry.network_profiles[0] || "",
                "resourceProfiles": entry.resource_profiles.slice(),
                "defaultProfile":
                    entry.resource_profiles.indexOf(entry.default_resource_profile) >= 0
                    ? entry.default_resource_profile
                    : entry.resource_profiles[0] || "",
                "profiles": profiles,
                "custom": entry.resource_profiles.indexOf("custom") >= 0
                    ? {
                        "memoryMin": custom.memory_mb_min,
                        "vcpusMin": custom.vcpus_min,
                        "vcpusMax": custom.vcpus_max,
                        "diskMin": custom.disk_gib_min
                    }
                    : null,
                "password": entry.provision.password,
                "creatable": entry.creatable,
                "blockedReason": entry.blocked_reason
            });
        }

        return {
            "templates": templates,
            "guestKey": {
                "available": key.available,
                "fingerprint":
                    key.available && typeof key.fingerprint === "string"
                    ? key.fingerprint
                    : "",
                "reason": key.reason
            },
            "pattern": plan.machine_id_pattern,
            "hostVcpus": plan.host.vcpus
        };
    }

    function applyCreatePlan(raw, exitCode, detail) {
        const plan =
            exitCode === 0 ? state.validCreatePlan(state.parseJson(raw)) : null;

        if (plan === null) {
            state.createPlan = {
                "state": "unavailable",
                "templates": [],
                "guestKey": null,
                "pattern": "",
                "hostVcpus": 0,
                "detail":
                    String(detail).length > 0
                    ? String(detail)
                    : "The machine bridge did not return a creation plan",
                "observedAt": 0
            };
            return false;
        }

        state.createPlan = {
            "state": "ok",
            "templates": plan.templates,
            "guestKey": plan.guestKey,
            "pattern": plan.pattern,
            "hostVcpus": plan.hostVcpus,
            "detail": "",
            "observedAt": state.clockNow()
        };
        return true;
    }

    function createTemplate(id) {
        return state.createPlan.templates.find(entry => entry.id === String(id)) || null;
    }

    // A form value is a decimal integer typed by the operator, or nothing.
    function createNumber(text) {
        const value = String(text).trim();
        return /^[1-9][0-9]{0,6}$/.test(value) ? Number(value) : -1;
    }

    // The first reason this request would be refused, or "" when the plan
    // allows it. form: { template, name, lifecycle, network, profile,
    // memory, vcpus, disk }
    function createProblem(form) {
        if (state.createPlan.state !== "ok")
            return "The creation plan has not been read";

        const template = state.createTemplate(form.template);

        if (template === null)
            return "Choose a Template";

        if (!template.creatable)
            return template.blockedReason || "This Template cannot be created";

        const name = String(form.name);

        if (!/^[a-z0-9][a-z0-9-]{1,30}$/.test(name))
            return "The name needs 2 to 31 lowercase letters, digits or dashes";

        if (state.machineById(name) !== null)
            return "A Machine named " + name + " already exists";

        if (template.lifecycles.indexOf(String(form.lifecycle)) < 0)
            return "Choose permanent or disposable";

        if (template.networks.indexOf(String(form.network)) < 0)
            return "Choose a network this Template allows";

        if (template.resourceProfiles.indexOf(String(form.profile)) < 0)
            return "Choose a resource profile this Template allows";

        if (form.profile !== "custom")
            return "";

        const limits = template.custom;
        const memory = state.createNumber(form.memory);
        const vcpus = state.createNumber(form.vcpus);
        const disk = state.createNumber(form.disk);

        if (memory < limits.memoryMin)
            return "Memory must be at least " + limits.memoryMin + " MB";

        if (vcpus < limits.vcpusMin || vcpus > limits.vcpusMax)
            return "vCPUs must be between " + limits.vcpusMin + " and " + limits.vcpusMax;

        if (disk < limits.diskMin)
            return "The disk must be at least " + limits.diskMin + " GiB";

        return "";
    }

    // The bridge's positional arguments for an allowed request, or null.
    function createArguments(form) {
        if (state.createProblem(form) !== "")
            return null;

        const out = [
            String(form.template),
            String(form.name),
            String(form.lifecycle),
            String(form.network),
            String(form.profile)
        ];

        if (form.profile === "custom") {
            out.push(
                String(state.createNumber(form.memory)),
                String(state.createNumber(form.vcpus)),
                String(state.createNumber(form.disk))
            );
        }

        return out;
    }

    // The one availability decision presentation consumes. Every fact it
    // depends on must be current: the machine is in a current inventory, and
    // the bridge answered for this machine against this inventory
    // generation. The bridge re-checks at execution regardless.
    function capabilityFor(machine, verb) {
        const name = String(machine);
        const row = state.machineById(name);

        if (row === null) {
            return {
                "available": false,
                "reason": "This machine is no longer in the inventory",
                "known": true
            };
        }

        if (
            state.sourceState(
                state.machinesSourceState,
                state.machinesObservedAt
            ) !== "ok"
        ) {
            return {
                "available": false,
                "reason": "The machine inventory is not current",
                "known": true
            };
        }

        // Every operation acts on a domain. Without one the bridge has
        // nothing to answer for, and is not asked (MachineStage).
        if (row.state === "not-created") {
            return {
                "available": false,
                "reason": "Not created",
                "known": true
            };
        }

        const observed = state.machineCapabilities;

        if (observed.machine !== name || observed.state === "idle") {
            return {
                "available": false,
                "reason": "Capabilities have not been read for this machine",
                "known": false
            };
        }

        if (observed.state === "loading") {
            return {
                "available": false,
                "reason": "Checking what this machine supports",
                "known": false
            };
        }

        if (observed.state === "unavailable") {
            return {
                "available": false,
                "reason": observed.detail,
                "known": true
            };
        }

        if (observed.generation !== state.machinesGeneration) {
            return {
                "available": false,
                "reason": "Re-checking after an inventory change",
                "known": false
            };
        }

        const entry = observed.verbs[String(verb)];

        if (entry === undefined) {
            return {
                "available": false,
                "reason": "The machine bridge did not report this operation",
                "known": false
            };
        }

        // Only a reviewed display class passes; anything else is unknown.
        const displays = ["primary", "emulated-recovery", "unknown"];

        return {
            "available": entry.available,
            "reason": entry.reason,
            "known": true,
            "display":
                displays.indexOf(entry.display) >= 0 ? entry.display : "unknown"
        };
    }

    // ----------------------------------------------------------- telemetry

    // Telemetry is stored as observed and presented through the views
    // below, which only pass an observation through while the telemetry
    // source is current. A failed, stale or never-answered source reads as
    // unavailable everywhere at once -- rail, panel, Control Center and OSD
    // -- instead of each surface showing the last value as if it were live.
    readonly property bool telemetryCurrent:
        state.sourceState(
            state.telemetrySourceState,
            state.telemetryObservedAt
        ) === "ok"

    readonly property var telemetryWithheld: ({
        "text": "",
        "tooltip": "Host telemetry is not current",
        "class": "unavailable",
        "detail": "",
        "kind": ""
    })

    property var temperatureObserved: ({ "text": "", "tooltip": "", "class": "loading" })
    property var networkObserved: ({ "text": "", "tooltip": "", "class": "loading" })
    property var audioObserved: ({ "text": "", "tooltip": "", "class": "loading" })
    property var batteryObserved: ({ "text": "", "tooltip": "", "class": "loading" })

    readonly property var temperaturePayload:
        state.telemetryCurrent ? state.temperatureObserved : state.telemetryWithheld
    readonly property var networkPayload:
        state.telemetryCurrent ? state.networkObserved : state.telemetryWithheld
    readonly property var audioPayload:
        state.telemetryCurrent ? state.audioObserved : state.telemetryWithheld
    readonly property var batteryPayload:
        state.telemetryCurrent ? state.batteryObserved : state.telemetryWithheld

    // Structured audio. The OSD and the panels read these numbers; nothing
    // downstream parses a localized percentage out of display text.
    property var audioLevelObserved: ({
        "known": false,
        "percent": -1,
        "muted": false,
        "maximum": 125
    })

    readonly property var audioLevel:
        state.telemetryCurrent
        ? state.audioLevelObserved
        : ({ "known": false, "percent": -1, "muted": false, "maximum": 125 })

    // A battery the host does not expose is absent; a battery it cannot read
    // is unavailable. They are different sentences.
    property var batteryPresenceObserved: ({
        "present": false,
        "known": false
    })

    readonly property var batteryPresence:
        state.telemetryCurrent
        ? state.batteryPresenceObserved
        : ({ "present": false, "known": false })

    // The kernel's name for this host, from the telemetry bridge. Empty
    // when the bridge could not read it, sent something that is not an
    // RFC 1123 host name, or is no longer current.
    property string hostNameObserved: ""

    readonly property string hostName:
        state.telemetryCurrent ? state.hostNameObserved : ""

    function parseHostName(reading) {
        const name = reading && typeof reading.name === "string" ? reading.name : "";
        const label = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$/;
        return name.length > 0 && name.length <= 253
            && name.split(".").every(part => label.test(part)) ? name : "";
    }

    readonly property var secondaryPayloads: [
        state.temperaturePayload,
        state.networkPayload,
        state.batteryPayload
    ]

    // ---------------------------------------------------------- operations

    // Observed operation outcomes, newest first. The action layers publish
    // them; this object only remembers what they reported.
    property var operations: []

    function recordOperation(record) {
        const entry = {
            "id": String(record.id),
            "kind": String(record.kind),
            "label": String(record.label),
            "target": String(record.target),
            "phase": String(record.phase),
            "detail": String(record.detail),
            "at": Qt.formatDateTime(new Date(), "HH:mm:ss")
        };

        const next = [entry];

        for (
            let index = 0;
            index < state.operations.length && next.length < 12;
            index++
        ) {
            if (state.operations[index].id !== entry.id)
                next.push(state.operations[index]);
        }

        state.operations = next;
    }

    function latestOperationFor(target) {
        for (let index = 0; index < state.operations.length; index++) {
            if (state.operations[index].target === String(target))
                return state.operations[index];
        }

        return null;
    }

    // ---------------------------------------------------------- appearance

    function keyboardName() {
        if (!state.keyboardState.known)
            return "Unknown";

        switch (state.keyboardState.value) {
        case "us":
            return "English (US)";
        case "ara":
            return "Arabic";
        case "it":
            return "Italian";
        default:
            return "Unknown";
        }
    }

    function keyboardLabel() {
        if (!state.keyboardState.known)
            return "··";

        switch (state.keyboardState.value) {
        case "us":
            return "EN";
        case "ara":
            return "AR";
        default:
            return "IT";
        }
    }

    function themeLabel() {
        if (!state.themeState.known)
            return "Unknown";

        return state.themeState.value === "trust-model"
            ? "Trust Model"
            : "Unknown";
    }

    function wallpaperLabel() {
        if (!state.wallpaperState.known)
            return "Unknown";

        if (state.wallpaperState.value === "product")
            return state.productName;

        return state.wallpaperState.value === "personal"
            ? "Personal"
            : "Trust pool";
    }

    // ------------------------------------------------------ emergency stop

    // The emergency stop (ADR 0047), as the machine bridge's panic-status
    // reports it. "unknown" until it answers, then "clear", "engaged" or
    // "unavailable". A failed read never clears an engaged stop: the
    // Machines are still paused whether or not the record could be read, so
    // the engaged state stays until a valid answer says otherwise.
    property string panicState: "unknown"
    property var panicDomains: []
    property real panicEngagedAt: 0
    property string panicDetail: ""
    property bool panicRestoring: false

    readonly property bool panicEngaged: state.panicState === "engaged"
    readonly property int panicPausedCount:
        state.panicDomains.filter(domain => domain.paused).length
    readonly property int panicLinksDown:
        state.panicDomains.reduce((sum, domain) => sum + domain.links_down, 0)

    function validPanicAnswer(parsed, phase) {
        return parsed !== null && parsed.phase === phase
            && typeof parsed.engaged === "boolean"
            && Array.isArray(parsed.domains)
            && parsed.domains.length <= 512
            && parsed.domains.every(domain => domain !== null && typeof domain === "object"
                && typeof domain.name === "string" && domain.name.length > 0
                && domain.name.length <= 255
                && typeof domain.paused === "boolean"
                && Number.isInteger(domain.links_down) && domain.links_down >= 0)
            && (parsed.engaged_at === null
                || (typeof parsed.engaged_at === "number" && Number.isFinite(parsed.engaged_at)));
    }

    function adoptPanic(parsed) {
        state.panicState = parsed.engaged ? "engaged" : "clear";
        state.panicDomains = parsed.engaged ? parsed.domains : [];
        state.panicEngagedAt = parsed.engaged && parsed.engaged_at !== null
            ? parsed.engaged_at * 1000 : 0;
    }

    function applyPanicStatus(raw, exitCode, detail) {
        const parsed = exitCode === 0 ? state.parseJson(raw) : null;

        if (!state.validPanicAnswer(parsed, "panic")) {
            if (state.panicState !== "engaged")
                state.panicState = "unavailable";
            return false;
        }
        state.adoptPanic(parsed);
        if (!state.panicEngaged)
            state.panicDetail = "";
        return true;
    }

    function beginPanicRestore() {
        state.panicRestoring = true;
        state.panicDetail = "";
    }

    // A restore reports what is left. A partial one keeps the stop engaged
    // and says what failed; restoring again retries only that.
    function applyPanicRestore(raw, exitCode, detail) {
        state.panicRestoring = false;
        const parsed = state.parseJson(raw);

        if (!state.validPanicAnswer(parsed, "panic-restore")) {
            state.panicDetail = String(detail || "").replace(/^HyperLab: /, "").slice(0, 300)
                || "The restore did not report an outcome";
            return false;
        }
        state.adoptPanic(parsed);
        const failures = Array.isArray(parsed.failures) ? parsed.failures : [];
        state.panicDetail = failures.length
            ? "Not everything was restored: " + failures.map(f => String(f)).join("; ").slice(0, 300)
            : "";
        return parsed.ok === true;
    }

    // ------------------------------------------------------------- parsing

    function parseJson(raw) {
        const source = String(raw).trim();

        if (source.length === 0)
            return null;

        try {
            const parsed = JSON.parse(source);

            if (parsed === null || typeof parsed !== "object")
                return null;

            return parsed;
        } catch (error) {
            return null;
        }
    }

    function parsePayload(raw, fallbackText) {
        const parsed = state.parseJson(raw);

        if (parsed === null) {
            return {
                "text": fallbackText,
                "tooltip": state.productName + " status payload unavailable",
                "class": "error"
            };
        }

        return {
            "text":
                parsed.text !== undefined
                ? String(parsed.text)
                : fallbackText,
            "tooltip":
                parsed.tooltip !== undefined
                ? String(parsed.tooltip)
                : "",
            "class":
                parsed.class !== undefined
                ? String(parsed.class)
                : ""
        };
    }

    function normalizeStatusPayload(candidate, fallbackText) {
        if (
            candidate === undefined
            || candidate === null
            || typeof candidate !== "object"
        ) {
            return {
                "text": fallbackText,
                "tooltip": "",
                "class": "unavailable",
                "detail": ""
            };
        }

        return {
            "text":
                candidate.text !== undefined
                ? String(candidate.text)
                : fallbackText,
            "tooltip":
                candidate.tooltip !== undefined
                ? String(candidate.tooltip)
                : "",
            "class":
                candidate.class !== undefined
                ? String(candidate.class)
                : "",
            "detail":
                candidate.detail !== undefined
                ? String(candidate.detail)
                : "",
            // The structured kind of the reading, where the bridge publishes
            // one. Presentation switches on this, never on display text.
            "kind":
                candidate.kind !== undefined
                ? String(candidate.kind)
                : ""
        };
    }

    function applyWorkspacePayload(raw) {
        const parsed = state.parseJson(raw);

        if (
            parsed === null
            || typeof parsed.active !== "number"
            || !Array.isArray(parsed.occupied)
            || !Array.isArray(parsed.urgent)
        ) {
            state.workspaceSourceState = "unavailable";
            return;
        }

        state.workspacePayload = {
            "active": parsed.active,
            "output": typeof parsed.output === "string" ? parsed.output : "",
            "guardian_output": typeof parsed.guardian_output === "string" ? parsed.guardian_output : "",
            "occupied": parsed.occupied,
            "urgent": parsed.urgent
        };
        state.workspaceSourceState = "ok";
        state.workspaceObservedAt = state.clockNow();
    }

    function applyFocusPayload(raw) {
        const parsed = state.parseJson(raw);

        if (parsed === null
            || (parsed.pid !== null && (!Number.isInteger(parsed.pid) || parsed.pid <= 0))
            || typeof parsed.app_id !== "string"
            || typeof parsed.window_id !== "string"
            || (parsed.fullscreen !== undefined && typeof parsed.fullscreen !== "boolean")
            || (parsed.xwayland !== undefined && typeof parsed.xwayland !== "boolean")) {
            state.focusSourceState = "unavailable";
            state.provenanceStopped();
            return;
        }

        state.focusPayload = {
            "pid":
                Number.isInteger(parsed.pid) && parsed.pid > 0
                ? parsed.pid
                : null,
            "app_id":
                typeof parsed.app_id === "string" ? parsed.app_id : "",
            "window_id":
                typeof parsed.window_id === "string" ? parsed.window_id : "",
            "fullscreen": parsed.fullscreen === true,
            // Only the compositor saying false: an answer without the member
            // does not show a fullscreen surface, and does not exclude one.
            "fullscreen_ruled_out": parsed.fullscreen === false,
            "xwayland": parsed.xwayland !== false
        };

        state.focusSourceState = "ok";
        state.focusObservedAt = state.clockNow();
        state.requestProvenance();
    }

    function applyTelemetryPayload(raw, generation) {
        const parsed = state.parseJson(raw);

        if (parsed === null) {
            state.telemetrySourceState = "unavailable";
            return;
        }

        state.hostNameObserved = state.parseHostName(parsed.host);
        state.temperatureObserved =
            state.normalizeStatusPayload(parsed.temperature, "");
        state.networkObserved =
            state.normalizeStatusPayload(parsed.network, "");
        state.audioObserved =
            state.normalizeStatusPayload(parsed.audio, "");
        state.batteryObserved =
            state.normalizeStatusPayload(parsed.battery, "");

        const audio = parsed.audio;

        state.audioLevelObserved =
            audio && typeof audio.percent === "number"
            ? {
                "known": true,
                "percent": audio.percent,
                "muted": audio.muted === true,
                "maximum":
                    typeof audio.maximum === "number" ? audio.maximum : 125
              }
            : {
                "known": false,
                "percent": -1,
                "muted": false,
                "maximum": 125
              };

        const battery = parsed.battery;

        state.batteryPresenceObserved =
            battery && typeof battery.present === "boolean"
            ? { "present": battery.present, "known": true }
            : { "present": false, "known": false };

        state.guardianGpuObserved = generation === state.guardianGeneration && parsed.guardian_gpu === true;
        state.telemetrySourceState = "ok";
        state.telemetryObservedAt = state.clockNow();
    }

    function applyRamPayload(raw) {
        const parsed = state.parseJson(raw);

        if (parsed === null) {
            state.ramSourceState = "unavailable";
            state.ramPayload = {
                "text": "",
                "tooltip": "Host memory could not be read",
                "class": "error"
            };
            return;
        }

        state.ramPayload = state.parsePayload(raw, "");
        state.ramSourceState = "ok";
        state.ramObservedAt = state.clockNow();
    }

    function applyKeyboardLayout(raw) {
        const candidate = String(raw).trim();

        if (
            candidate === "it"
            || candidate === "us"
            || candidate === "ara"
        ) {
            state.keyboardState = { "value": candidate, "known": true };
            return;
        }

        // Unreadable or unrecognised content is not the previous value.
        state.keyboardState = { "value": "", "known": false };
    }

    function applyRgbMode(raw) {
        const candidate = String(raw).trim();

        if (candidate === "system-trust" || candidate === "focus-trust"
            || candidate === "off" || candidate === "") {
            state.rgbModeState = {
                "value": candidate.length > 0 ? candidate : "off",
                "known": true
            };
            return;
        }

        // Unrecognised content is not a mode the actuator will follow.
        state.rgbModeState = { "value": "", "known": false };
    }

    function rgbModeLabel() {
        if (!state.rgbModeState.known)
            return "Unknown";

        switch (state.rgbModeState.value) {
        case "system-trust":
            return "System trust";
        case "focus-trust":
            return "Focused window";
        default:
            return "Off";
        }
    }

    // One whole word and at most one newline, as the controller reads it.
    // Anything else, no answer included, is not the previous value.
    function applyWallpaperMode(raw) {
        const word = raw.endsWith("\n") ? raw.slice(0, -1) : raw;
        state.wallpaperState = ["public", "personal", "product"].includes(word)
            ? { "value": word, "known": true }
            : { "value": "", "known": false };
    }

    // A refresh that arrives during a reading asks for one more after it:
    // the running one may have read the choice before it changed.
    property bool wallpaperModeAgain: false

    function requestWallpaperMode() {
        if (wallpaperModeProcess.running)
            state.wallpaperModeAgain = true;
        else
            wallpaperModeProcess.running = true;
    }

    function finishWallpaperMode(raw) {
        const again = state.wallpaperModeAgain;
        state.wallpaperModeAgain = false;
        state.applyWallpaperMode(raw);

        if (again)
            state.requestWallpaperMode();
    }

    // Trust Model is the only installed theme. A file that still names one
    // of the themes removed on 2026-12-09 reads as Trust Model, exactly as
    // the theme controller reads it before it rewrites the file.
    function applyThemeName(raw) {
        const candidate = String(raw).trim();

        if (
            candidate === "trust-model"
            || candidate === "green"
            || candidate === "violet"
            || candidate === "blue"
            || candidate === "red"
        ) {
            state.themeState = { "value": "trust-model", "known": true };
            return;
        }

        // Unreadable or unrecognised content is not the previous value.
        state.themeState = { "value": "", "known": false };
    }

    function applyReducedMotion(raw) {
        const candidate = String(raw).trim();

        state.reducedMotion = candidate === "1" || candidate === "true";
    }

    // null is an absent file.
    function applyAmbientMotion(raw) {
        if (raw === null) {
            state.ambientMotion = true;
            return;
        }

        const candidate = String(raw).trim();

        state.ambientMotion = candidate === "1" || candidate === "true";
    }

    // The System panel's toggle. The setting is the file: the watcher reads
    // it back, so the shell shows what was written, not what was asked.
    function setAmbientMotion(enabled) {
        ambientMotionStateFile.setText(enabled === true ? "1\n" : "0\n");
    }

    // null is an absent file: brief, the default.
    function applyFullscreenRing(raw) {
        if (raw === null) {
            state.fullscreenRingState = { "value": "brief", "known": true };
            return;
        }

        const candidate = String(raw).trim();

        state.fullscreenRingState = candidate === "always" || candidate === "brief"
            ? { "value": candidate, "known": true }
            : { "value": "", "known": false };
    }

    function setFullscreenRing(always) {
        fullscreenRingStateFile.setText(always === true ? "always\n" : "brief\n");
    }

    // The date of the last record read, and when it was written on the
    // shell's own clock.
    property var keyboardDated: ({ "written_at": 0, "born": 0 })

    // null is an absent file. nowSeconds is the wall clock the record's
    // written_at is compared with.
    function applyKeyboardLight(raw, nowSeconds) {
        const off = reason => ({ "follows": false, "reason": reason });

        if (raw === null) {
            state.keyboardRecord = off("keyboard-status-missing");
            return;
        }

        // A duplicate member, even with an escaped name, would silently
        // take its last value. Count separators outside quoted strings.
        const quoted = /\x22(?:[^\x22\\]|\\.)*\x22/g; // JSON strings delimited by double quotes.
        const fields = String(raw).replace(quoted, "").split(":").length - 1;
        const value = fields === 7 ? state.parseJson(raw) : null;
        const keys = value !== null && typeof value === "object" && !Array.isArray(value)
            ? Object.keys(value).sort().join(",") : "";

        if (keys !== "follows,machine,network,reason,schema,surface,written_at" || value.schema !== 2
            || typeof value.follows !== "boolean" || typeof value.reason !== "string"
            || !/^[a-z0-9-]{1,64}$/.test(value.reason)
            || value.follows !== (value.reason === "focus-trust")
            || typeof value.network !== "string" || typeof value.machine !== "string"
            || (value.surface !== null && (!Array.isArray(value.surface) || value.surface.length !== 4
                || (value.surface[0] !== null && !Number.isInteger(value.surface[0]))
                || typeof value.surface[1] !== "string" || typeof value.surface[2] !== "string"
                || typeof value.surface[3] !== "boolean"))
            || typeof value.written_at !== "number" || !isFinite(value.written_at)) {
            state.keyboardRecord = off("keyboard-status-unreadable");
            return;
        }

        // A record the service stopped renewing says nothing of now. The
        // clock it is dated on may be corrected backwards, and would make it
        // young again: from its first reading on it ages on the shell's own
        // clock, which never runs behind the other.
        const age = nowSeconds - value.written_at;
        const own = state.clockNow() / 1000;

        if (value.written_at !== state.keyboardDated.written_at)
            state.keyboardDated = { "written_at": value.written_at, "born": own - Math.max(0, age) };

        if (age < 0 || own - state.keyboardDated.born > state.keyboardLightStaleSeconds) {
            state.keyboardRecord = off("keyboard-status-stale");
            return;
        }

        state.keyboardRecord = value.follows
            ? { "follows": true, "reason": value.reason, "key": JSON.stringify(value.surface),
                "network": value.network, "machine": value.machine, "written_at": value.written_at }
            : off(value.reason);
    }

    // Why the ring cannot be brief, in plain words; empty when it can.
    function keyboardLightWords() {
        if (state.keyboardLight.follows === true)
            return "";

        switch (state.keyboardLight.reason) {
        case "rgb-mode-off":
            return "Keyboard lighting is off";
        case "rgb-mode-system-trust":
            return "Keyboard lighting shows system trust, not the focused window";
        case "keyboard-unavailable":
            return "The keyboard light cannot be reached";
        case "keyboard-unwritable":
            return "The keyboard light did not take the colour";
        case "keyboard-dark":
            return "The keyboard light's brightness is 0";
        case "keyboard-changed":
            return "Something else changed the keyboard's colours";
        case "keyboard-behind":
            return "The keyboard light does not show this window's colour yet";
        case "session-locked":
            return "The keyboard light was last seen with the session locked";
        default:
            return "The keyboard light is not known to follow the focused window";
        }
    }

    // ------------------------------------------------------------ refresh

    // A poll that never returns is a failure, not a pending answer: past
    // this bound it is stopped, its collector delivers what it has (usually
    // nothing), and the source reads unavailable instead of silently keeping
    // the previous snapshot while every later refresh is skipped.
    readonly property int pollTimeoutMs: 45000

    function startPoll(process) {
        if (process.running) {
            if (state.clockNow() - process.startedAt > state.pollTimeoutMs)
                process.running = false;

            return;
        }

        process.startedAt = state.clockNow();
        process.running = true;
    }

    function refreshSlowMetrics() {
        state.startPoll(ramProcess);
        state.startPoll(gpuProcess);
        state.startPoll(vmProcess);
        state.startPoll(outsideDomainsProcess);
        state.refreshTelemetry();
        state.requestNetworks();
        state.requestNitro();
    }

    function refreshTelemetry() {
        if (!telemetryProcess.running)
            telemetryProcess.generation = state.guardianGeneration;

        state.startPoll(telemetryProcess);
    }

    function refreshInventory() {
        state.startPoll(vmProcess);
        state.startPoll(outsideDomainsProcess);
        state.startPoll(gpuProcess);
    }

    function refreshAppearanceState() {
        themeStateFile.reload();
        state.requestWallpaperMode();
        rgbModeStateFile.reload();
        reducedMotionStateFile.reload();
        ambientMotionStateFile.reload();
        fullscreenRingStateFile.reload();
    }

    // A completed session action publishes its result through the same state
    // files the helpers own. The shell re-reads them instead of assuming the
    // action succeeded.
    function settleAction(action) {
        switch (String(action)) {
        case "keyboard-cycle":
            keyboardStateFile.reload();
            break;
        case "wallpaper-mode-toggle":
        case "rgb-mode-toggle":
        case "theme-cycle":
            // The theme controller publishes one coalesced appearance
            // refresh only after its complete transaction has settled.
            break;
        case "audio-mute-toggle":
        case "audio-volume-up":
        case "audio-volume-down":
            state.refreshTelemetry();
            break;
        default:
            break;
        }
    }

    Component.onCompleted: {
        state.applyThemeName(themeStateFile.text());
        state.applyKeyboardLayout(keyboardStateFile.text());
        state.applyRgbMode(rgbModeStateFile.text());
        state.applyReducedMotion(reducedMotionStateFile.text());
    }

    FileView {
        id: featuresFile
        path: "/etc/xdg/quickshell/hyperlab/features.json"
        watchChanges: true
        printErrors: false
        onFileChanged: {
            state.applyFeatures("");
            reload();
        }
        onLoadFailed: state.applyFeatures("")
        onLoaded: state.applyFeatures(this.text())
    }

    // Read like features.json, but polled on the slow cadence instead of
    // watched: the record may not exist when the shell starts.
    FileView {
        id: shellRecordFile
        path:
            Quickshell.env("XDG_RUNTIME_DIR")
            + "/hyperlab-resident-quickshell-outdated.json"
        printErrors: false
        onLoaded: state.applyShellRecord(this.text())
        onLoadFailed: error => {
            state.applyShellRecord(error === FileViewError.FileNotFound ? "" : null);
        }
    }

    Timer {
        id: shellRecordPoll
        interval: state.slowPollSeconds * 1000
        running: true
        repeat: true
        onTriggered: shellRecordFile.reload()
    }

    Process {
        id: networksProcess
        // Immutable for the life of this flight, including cancellation.
        property int generation: -1
        property string buffer: ""
        command: [state.statusBridge, "network-inventory"]
        stdout: StdioCollector {
            onStreamFinished: networksProcess.buffer = String(this.text)
        }
        onExited: (exitCode, exitStatus) => {
            state.finishNetworks(networksProcess.generation, networksProcess.buffer, exitCode);
        }
    }

    Timer {
        id: networksDeadline
        interval: state.networksTimeoutMs
        repeat: false
        onTriggered: state.networksTimedOut()
    }

    Process {
        id: nitroProcess
        // Immutable for the life of this flight, including cancellation.
        property int generation: -1
        property string buffer: ""
        command: [state.statusBridge, "nitro-status"]
        stdout: StdioCollector {
            onStreamFinished: nitroProcess.buffer = String(this.text)
        }
        onExited: (exitCode, exitStatus) => {
            state.finishNitro(nitroProcess.generation, nitroProcess.buffer, exitCode);
        }
    }

    Timer {
        id: nitroDeadline
        interval: state.nitroTimeoutMs
        repeat: false
        onTriggered: state.nitroTimedOut()
    }

    SystemClock {
        id: shellClock
        precision: SystemClock.Minutes
    }

    FileView {
        id: themeStateFile

        path:
            Quickshell.env("HOME")
            + "/.config/hyperlab/"
            + "theme"

        onTextChanged: {
            state.applyThemeName(this.text());
        }
    }

    FileView {
        id: keyboardStateFile

        path:
            Quickshell.env("HOME")
            + "/.config/hyperlab/"
            + "keyboard-layout"

        watchChanges: true

        onFileChanged: reload()

        onTextChanged: {
            state.applyKeyboardLayout(this.text());
        }
    }

    // The theme controller validates and reads the saved wallpaper choice.
    // The shell receives one word, never the place where it is kept.
    Process {
        id: wallpaperModeProcess
        running: true
        property string buffer: ""
        property string answer: ""
        command: ["/usr/local/bin/privatestack-theme", "mode-get"]
        stdout: StdioCollector {
            onStreamFinished: wallpaperModeProcess.buffer = String(this.text)
        }
        onExited: (exitCode, exitStatus) => {
            wallpaperModeProcess.answer = exitCode === 0 && exitStatus === 0
                ? wallpaperModeProcess.buffer : "";
        }
        // Comes after the exit, and alone when the program cannot start.
        onRunningChanged: {
            if (running)
                return;

            const answer = wallpaperModeProcess.answer;
            wallpaperModeProcess.buffer = "";
            wallpaperModeProcess.answer = "";
            state.finishWallpaperMode(answer);
        }
    }

    FileView {
        id: rgbModeStateFile

        path:
            Quickshell.env("HOME")
            + "/.config/hyperlab/"
            + "rgb-mode"

        // Absence is the reviewed default (off), not a read failure.
        printErrors: false

        onLoadFailed: error => {
            if (error === FileViewError.FileNotFound)
                state.applyRgbMode("");
            else
                state.applyRgbMode("unreadable");
        }

        onTextChanged: {
            state.applyRgbMode(this.text());
        }
    }

    // Accessibility. Absent means motion is enabled; the file is the only
    // authority, and nothing in presentation writes it.
    FileView {
        id: reducedMotionStateFile

        path:
            Quickshell.env("HOME")
            + "/.config/hyperlab/"
            + "reduced-motion"

        // Absence is the reviewed default: normal motion remains enabled.
        // Suppress FileView's generic warning for that expected state while
        // preserving an explicit warning for every other read failure.
        printErrors: false
        watchChanges: true

        onFileChanged: reload()

        onLoadFailed: error => {
            state.applyReducedMotion("");

            if (error !== FileViewError.FileNotFound) {
                console.warn(
                    state.productName + " reduced-motion state read failed: "
                    + FileViewError.toString(error)
                );
            }
        }

        onTextChanged: {
            state.applyReducedMotion(this.text());
        }
    }

    // The seal's ambient motion, read like reduced motion. Only the System
    // panel's toggle writes it, through setAmbientMotion.
    FileView {
        id: ambientMotionStateFile

        path:
            Quickshell.env("HOME")
            + "/.config/hyperlab/"
            + "ambient-motion"

        printErrors: false
        watchChanges: true
        atomicWrites: true

        onFileChanged: reload()

        onLoadFailed: error => {
            if (error === FileViewError.FileNotFound) {
                state.applyAmbientMotion(null);
                return;
            }

            state.applyAmbientMotion("");
            console.warn(
                state.productName + " ambient-motion state read failed: "
                + FileViewError.toString(error)
            );
        }

        onTextChanged: {
            state.applyAmbientMotion(this.text());
        }
    }

    // The fullscreen ring setting, read like ambient motion. Only the
    // Appearance toggle writes it, through setFullscreenRing.
    FileView {
        id: fullscreenRingStateFile

        path:
            Quickshell.env("HOME")
            + "/.config/hyperlab/"
            + "fullscreen-ring"

        printErrors: false
        atomicWrites: true

        onLoadFailed: error => {
            state.applyFullscreenRing(error === FileViewError.FileNotFound ? null : "");
        }

        onTextChanged: {
            state.applyFullscreenRing(this.text());
        }
    }

    // Read when a cue ends and by the poll below: it is replaced whole, and
    // its age matters as much as its content. A record that comes later than
    // the cue's read leaves the ring on until the next poll.
    FileView {
        id: keyboardLightFile

        path:
            Quickshell.env("XDG_RUNTIME_DIR")
            + "/hyperlab/keyboard-light.json"

        printErrors: false

        onLoadFailed: error => {
            state.applyKeyboardLight(
                error === FileViewError.FileNotFound ? null : "", state.wallNow() / 1000);
        }

        onLoaded: state.applyKeyboardLight(this.text(), state.wallNow() / 1000)
    }

    Timer {
        id: keyboardLightPoll
        interval: 15000
        running: true
        repeat: true
        onTriggered: keyboardLightFile.reload()
    }

    // Workspace state is compositor-neutral in QML. The adapter owns
    // translation to Sway or Hyprland and emits one JSON snapshot per event.
    Process {
        id: workspaceProcess
        stdinEnabled: state.guardianMotion

        running: true

        command: [
            state.compositorAdapter,
            "workspace-watch"
        ]

        stdout: SplitParser {
            onRead: data => {
                const reply = state.parseJson(data);
                if (Number.isInteger(reply?.guardian_request))
                    state.guardianSample(reply.guardian_request, reply.observation);
                else
                    state.applyWorkspacePayload(data);
            }
        }

        onRunningChanged: {
            if (!running) {
                state.workspaceSourceState = "unavailable";
                workspaceRestart.start();
            }
        }
    }

    Timer {
        id: workspaceRestart
        interval: 2000
        repeat: false

        onTriggered: {
            if (!workspaceProcess.running)
                workspaceProcess.running = true;
        }
    }

    // The focused host surface, as the compositor names it. Host metadata
    // about a host process; never a provenance or trust decision.
    Process {
        id: focusProcess

        running: true

        command: [
            state.compositorAdapter,
            "focused-window-watch"
        ]

        stdout: SplitParser {
            onRead: data => {
                state.applyFocusPayload(data);
            }
        }

        onRunningChanged: {
            if (!running) {
                state.focusSourceState = "unavailable";
                state.provenanceStopped();
                focusRestart.start();
            }
        }
    }

    Timer {
        id: focusRestart
        interval: 2000
        repeat: false

        onTriggered: {
            if (!focusProcess.running)
                focusProcess.running = true;
        }
    }

    // Focused-surface provenance: one long-lived read-only resolver that
    // answers each numbered focus request on its own line. A restarted
    // resolver is re-asked about the surface that is focused now.
    Process {
        id: provenanceProcess

        running: true
        stdinEnabled: true

        command: [
            state.surfaceProvenanceBridge,
            "stream"
        ]

        readonly property string requestLine: state.provenanceRequestLine

        // The deadline applies whether or not the resolver is running, so a
        // request can never wait silently for a process that is not there.
        onRequestLineChanged: {
            if (requestLine.length === 0)
                return;

            // Churn cannot extend an already outstanding deadline.
            if (!provenanceWatchdog.running)
                provenanceWatchdog.restart();

            if (provenanceProcess.running)
                provenanceProcess.write(requestLine + "\n");
        }

        onStarted: {
            // A new process receives a new serial, never a cancelled request.
            if (state.focusSourceState === "ok")
                state.requestProvenance();
        }

        stdout: SplitParser {
            onRead: data => {
                state.applyProvenancePayload(data);
                if (!state.provenancePending)
                    provenanceWatchdog.stop();
            }
        }

        onRunningChanged: {
            if (!running) {
                provenanceWatchdog.stop();
                state.provenanceStopped();
                provenanceRestart.start();
            }
        }
    }

    Timer {
        id: provenanceRestart
        interval: 2000
        repeat: false

        onTriggered: {
            if (!provenanceProcess.running)
                provenanceProcess.running = true;
        }
    }

    // Bounded re-resolution of the unchanged focused surface. It restarts
    // after every answer and never overlaps one: a Host window is asked again
    // provenanceRefreshHostMs after its last request, any other window its
    // period after the last answer.
    Timer {
        id: provenanceRefresh
        interval: state.provenanceRefreshDelayMs
        repeat: true
        running: state.provenanceRefreshMs > 0 && !state.provenancePending

        onTriggered: state.refreshProvenance()
    }

    // The evidence clocks of startEvidenceClock(): each runs once for one
    // request, from the moment it is sent. A timer may fire a little late,
    // so each runs out 50 ms early: Host never outlives its evidence bound.
    Timer {
        id: provenanceEvidenceClockA
        property int request: 0
        interval: state.hostEvidenceMaxAgeMs - 50
        repeat: false

        onTriggered: state.provenanceEvidenceExpired(request)
    }

    Timer {
        id: provenanceEvidenceClockB
        property int request: 0
        interval: state.hostEvidenceMaxAgeMs - 50
        repeat: false

        onTriggered: state.provenanceEvidenceExpired(request)
    }

    Timer {
        id: provenanceConnectingClock
        interval: state.provenanceConnectingMs
        repeat: false

        onTriggered: state.provenanceConnectingExpired()
    }

    Timer {
        id: provenanceWatchdog
        interval: state.provenanceTimeoutMs
        repeat: false

        onTriggered: {
            if (!state.provenanceTimedOut())
                return;

            if (provenanceProcess.running)
                provenanceProcess.signal(9);
            else
                provenanceRestart.start();
        }
    }

    // Trust remains event-driven through hyperlabctl.
    Process {
        id: trustProcess

        running: true

        command: [
            state.statusBridge,
            "watch",
            "trust"
        ]

        stdout: SplitParser {
            onRead: data => {
                state.applyTrustPayload(data);
            }
        }

        onRunningChanged: {
            if (!running) {
                state.trustSourceState = "unavailable";
                trustRestart.start();
            }
        }
    }

    Timer {
        id: trustRestart
        interval: 2000
        repeat: false

        onTriggered: {
            if (!trustProcess.running)
                trustProcess.running = true;
        }
    }

    Process {
        id: ramProcess

        property real startedAt: 0

        command: [
            state.statusBridge,
            "ram"
        ]

        stdout: StdioCollector {
            onStreamFinished: {
                state.applyRamPayload(this.text);
            }
        }
    }

    Process {
        id: gpuProcess

        property real startedAt: 0

        command: [
            state.statusBridge,
            "gpu"
        ]

        stdout: StdioCollector {
            onStreamFinished: {
                state.applyGpuPayload(this.text);
            }
        }
    }

    Process {
        id: vmProcess

        property real startedAt: 0

        command: [
            state.statusBridge,
            "vms"
        ]

        stdout: StdioCollector {
            onStreamFinished: {
                state.applyMachinePayload(this.text);
            }
        }
    }

    Process {
        id: outsideDomainsProcess

        property real startedAt: 0

        command: [
            state.statusBridge,
            "diagnostics-domains"
        ]

        stdout: StdioCollector {
            onStreamFinished: {
                state.applyOutsideDomainsPayload(this.text);
            }
        }
    }

    Process {
        id: telemetryProcess
        property int generation: -1
        property real startedAt: 0

        onExited: {
            if (generation !== state.guardianGeneration)
                Qt.callLater(state.refreshGuardianRenderer);
        }

        command: [
            state.telemetryBridge,
            "snapshot"
        ]

        stdout: StdioCollector {
            onStreamFinished: {
                state.applyTelemetryPayload(this.text, telemetryProcess.generation);
            }
        }
    }

    Timer {
        interval: 30000
        repeat: true
        running: true
        triggeredOnStart: true

        onTriggered: state.refreshSlowMetrics()
    }

    // Freshness is observed, not assumed: this is the only clock that turns
    // an old observation into a stale one.
    Timer {
        interval: 15000
        repeat: true
        running: true

        onTriggered: state.observationNow = state.clockNow()
    }
}
