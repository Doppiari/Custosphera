"""Offscreen refresh measurement. All process, compositor and actuator I/O is fixture-backed.

An already fullscreen Foot drops dev when SSH exits and reads Host, grey,
with no ring. A new SSH session then starts without a focus event, and the
answer to the next check is held back for longer than the one-second Host
evidence bound (operator decision of 2026-12-07). The bar must leave Host
and the warning ring return no later than one second after the request
that proved Host, before the held answer shows dev. The accent service sets
the keyboard and the window's border to Host grey for the Host window,
re-asks it every 0.5 s and turns both dev within one second of SSH starting.
The two are written by two threads, so neither waits for the other.

A second pass asks about a Host window while its SSH client is still
connecting: the answer names no Machine, and the bar, the border and the
keyboard must still show dev within one second of the connection.

A third pass answers every question about an unchanged Host window slowly:
the bar must read Host all along, with no ring, because the next answer
arrives before the shown one is a second old.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import host_quickshell_runtime_contract as runtime  # noqa: E402
import surface_provenance_contract as provenance  # noqa: E402
import focus_provenance_accent_contract as accent_contract  # noqa: E402


def stage_bar(script: str) -> tuple[Path, str]:
    """A staged shell and its scene, with `script` watching a fullscreen Foot."""
    directory = runtime.stage()
    source, _ = runtime.scenario_source(1024, 768, runtime.machines(2), "", out="")
    source = source.replace(
        "Qt.exit(window.firstFailure < 0 ? 0 : 40 + window.firstFailure);",
        """
        sharedState.applyFocusPayload(JSON.stringify({pid: 7, window_id: "0x7", app_id: "foot", xwayland: false, fullscreen: true}));
    """,
    )
    source = source.replace("    id: window", """    id: window
    function rpc(path,data) {
        const req = new XMLHttpRequest();
        req.open("POST", "http://127.0.0.1:PORT" + path, false);
        req.send(data);
        return req.responseText;
    }
    property int phase: 0
    function unknown() {
        const badge = window.find(rail, "provenance-badge");
        return badge && !badge.resolved && badge.identity === ""
            && sharedState.focusedMachine.kind === "unknown"
            && sharedState.fullscreenFrame.visible && !sharedState.fullscreenFrame.resolved;
    }
    function host() {
        const badge = window.find(rail, "provenance-badge");
        return badge && badge.resolved && badge.kind === "host"
            && badge.accessibleName === "Focus: Host"
            && sharedState.focusedMachine.kind === "host"
            && !sharedState.fullscreenFrame.visible;
    }
""" + script)
    staged = directory / "ShellState.qml"
    production = (runtime.QML / staged.name).read_text()
    refresh = re.search(
        r"    Timer \{\n        id: provenanceRefresh\n.*?^    \}\n", production, re.M | re.S
    )[0]
    if refresh not in staged.read_text():
        staged.write_text(staged.read_text().replace("    id: state", refresh + "    id: state", 1))
    return directory, source


HELD_ANSWER = """
    property bool expiredSeen: false
    // Watch the held phase: the Host answer must give way on its own clock.
    Timer {
        running: window.phase === 2 && !window.expiredSeen
        interval: 5
        repeat: true
        onTriggered: {
            if (window.host()) return;
            if (!window.unknown()
                || sharedState.focusedProvenance.reasonCode !== "host-evidence-expired") {
                Qt.exit(8);
                return;
            }
            window.expiredSeen = true;
            window.rpc("/expired", "");
        }
    }
    Connections {
        target: sharedState
        function onProvenanceRequestLineChanged() {
            const line = sharedState.provenanceRequestLine;
            if (!line || JSON.parse(line).surface.pid !== 7) return;
            if (window.phase === 2) {
                if (!window.host()) { Qt.exit(3); return; }
                window.rpc("/refresh", "");
                const req = new XMLHttpRequest();
                req.onreadystatechange = function() {
                    if (req.readyState !== XMLHttpRequest.DONE) return;
                    if (req.status !== 200 || !window.expiredSeen || !window.unknown()) {
                        Qt.exit(4);
                        return;
                    }
                    sharedState.applyProvenancePayload(req.responseText);
                    if (sharedState.focusedMachine.identity !== "dev"
                        || !sharedState.fullscreenFrame.resolved) { Qt.exit(5); return; }
                    window.rpc("/replaced", "");
                    Qt.quit();
                };
                req.open("POST", "http://127.0.0.1:PORT/request", true);
                req.send(line);
                return;
            }
            sharedState.applyProvenancePayload(window.rpc("/request", line));
            const badge = window.find(rail, "provenance-badge");
            if (window.phase === 0 && badge && badge.identity === "dev") {
                window.phase = 1;
                window.rpc("/exit", "");
            } else if (window.phase === 1) {
                if (!window.host()) {
                    Qt.exit(6);
                    return;
                }
                window.rpc("/host", "");
                window.phase = 2;
                window.rpc("/start", "");
                if (!window.host() || sharedState.provenancePending) { Qt.exit(7); return; }
            }
        }
    }
    Timer { running: true; interval: 7000; onTriggered: Qt.exit(2) }
"""

CONNECTING = """
    Connections {
        target: sharedState
        function onProvenanceRequestLineChanged() {
            const line = sharedState.provenanceRequestLine;
            if (!line || JSON.parse(line).surface.pid !== 7) return;
            sharedState.applyProvenancePayload(window.rpc("/request", line));
            if (window.phase === 0) {
                if (!window.host()) { Qt.exit(3); return; }
                window.phase = 1;
                window.rpc("/connecting", "");
            } else if (window.phase === 1) {
                if (!window.unknown()
                    || sharedState.focusedProvenance.refusal !== "ssh-peer-unproven") {
                    Qt.exit(4);
                    return;
                }
                window.phase = 2;
                window.rpc("/connected", "");
            } else if (window.phase === 2) {
                if (sharedState.focusedMachine.identity !== "dev"
                    || !sharedState.fullscreenFrame.resolved) { Qt.exit(5); return; }
                window.phase = 3;
                window.rpc("/painted", "");
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 9000; onTriggered: Qt.exit(2) }
"""

# An unchanged Host window, every answer slow: sampled all along.
STEADY = """
    property int answers: 0
    Timer {
        running: window.answers > 0
        interval: 5
        repeat: true
        onTriggered: {
            if (window.host()) return;
            window.rpc("/lost", sharedState.focusedProvenance.reasonCode);
            Qt.exit(3);
        }
    }
    Connections {
        target: sharedState
        function onProvenanceRequestLineChanged() {
            const line = sharedState.provenanceRequestLine;
            if (!line || JSON.parse(line).surface.pid !== 7) return;
            const req = new XMLHttpRequest();
            req.onreadystatechange = function() {
                if (req.readyState !== XMLHttpRequest.DONE) return;
                sharedState.applyProvenancePayload(req.responseText);
                if (req.status !== 200 || !window.host()) { Qt.exit(4); return; }
                window.answers += 1;
                if (window.answers === 5) Qt.quit();
            };
            req.open("POST", "http://127.0.0.1:PORT/request", true);
            req.send(line);
        }
    }
    Timer { running: true; interval: 9000; onTriggered: Qt.exit(2) }
"""

SLOW_ANSWER = 0.35


def connecting_ssh(tree: provenance.ProcTree) -> None:
    """An SSH client whose connection has been sent but not answered."""
    tree.ssh(9, 8, 8, "sid", state="02")


def connect_ssh(tree: provenance.ProcTree) -> None:
    table = tree.proc / "9/net/tcp"
    rows = table.read_text(encoding="utf-8")
    connected = rows.replace(":0016 02 ", ":0016 01 ")
    assert connected != rows, "the fixture's SSH client was not connecting"
    table.write_text(connected, encoding="utf-8")


def run_bar(tree: provenance.ProcTree, runner: str, script: str, route) -> None:
    """Run the scene against the real resolver; `route` sees every request."""
    directory, source = stage_bar(script)
    program = f"""
import sys,importlib.util
spec=importlib.util.spec_from_file_location('r',{str(provenance.RESOLVER)!r})
r=importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
r.DETECTED_EXECUTABLES={tree.resolver.DETECTED_EXECUTABLES!r}
r.TERMINAL_EXECUTABLES={tree.resolver.TERMINAL_EXECUTABLES!r}
r.DOMAIN_PIDS=r.Path({str(tree.resolver.DOMAIN_PIDS)!r})
r.SYSTEM_OWNER={tree.resolver.SYSTEM_OWNER!r}
sys.exit(r.main())
"""
    reg = tree.runtime / "registry.json"
    reg.write_text('{"version":1,"entries":[]}')
    reg.chmod(0o600)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()

            def ask() -> bytes:
                server.stdin.write(body + "\n")
                server.stdin.flush()
                return server.stdout.readline().encode()

            reply = route(self.path, ask) or b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    try:
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                program,
                "--repo",
                str(tree.repo),
                "--proc-root",
                str(tree.proc),
                "stream",
                "--registry",
                str(reg),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "XDG_RUNTIME_DIR": str(tree.runtime)},
        ) as server:
            try:
                with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
                    thread = Thread(target=http.serve_forever, daemon=True)
                    thread.start()
                    try:
                        scene = directory / "scenario.qml"
                        scene.write_text(source.replace("PORT", str(http.server_port)))
                        subprocess.run(
                            [runner, str(scene)],
                            timeout=12,
                            check=True,
                            env={
                                **os.environ,
                                "QT_QPA_PLATFORM": "offscreen",
                                "QT_QUICK_BACKEND": "software",
                            },
                        )
                    finally:
                        http.shutdown()
                        thread.join()
            finally:
                server.stdin.close()
    finally:
        shutil.rmtree(directory)


def measure_bar(tree: provenance.ProcTree, runner: str) -> None:
    times = {}

    def route(path, ask):
        if path == "/request":
            times["asked"] = time.monotonic()
            reply = ask()
            if "start" in times:
                assert json.loads(reply)["provenance"]["trust"] == "dev"
                # Held past the Host evidence bound of the shown answer.
                time.sleep(1.2)
            return reply
        if path == "/host":
            times["host"] = times["asked"]
            return None
        if path == "/exit":
            tree.remove(9)
        times[path[1:]] = time.monotonic()
        if path == "/start":
            tree.ssh(9, 8, 8, "sid")
        return None

    run_bar(tree, runner, HELD_ANSWER, route)
    recovered = times["start"] - times["exit"]
    held = times["expired"] - times["host"]
    assert 0 < recovered < 3
    assert times["host"] < times["start"] < times["refresh"] < times["expired"]
    assert times["refresh"] - times["host"] < 0.5 + 0.25, "Host was not re-asked in 0.5 s"
    assert 0.85 < held <= 1.0 + 0.1, f"Host held {held:.3f} s after its request"
    assert times["expired"] < times["replaced"] - 0.1
    print(f"bar read Host {recovered:.3f} s after SSH exited, left it {held:.3f} s "
          "after its request while the next answer was held")


def measure_connecting_bar(tree: provenance.ProcTree, runner: str) -> None:
    times = {}

    def route(path, ask):
        if path == "/request":
            return ask()
        if path == "/connecting":
            connecting_ssh(tree)
        elif path == "/connected":
            connect_ssh(tree)
        times[path[1:]] = time.monotonic()
        return None

    run_bar(tree, runner, CONNECTING, route)
    painted = times["painted"] - times["connected"]
    assert painted <= 1.0, f"the bar took the network {painted:.3f} s after SSH connected"
    print(f"bar painted dev {painted:.3f} s after a connecting SSH was answered")


def measure_steady_bar(tree: provenance.ProcTree, runner: str) -> None:
    """Host stays up while each answer takes SLOW_ANSWER, the resolver included."""
    asked: list[float] = []
    lost: list[float] = []

    def route(path, ask):
        if path == "/lost":
            lost.append(time.monotonic())
            return None
        asked.append(time.monotonic())
        reply = ask()
        time.sleep(max(0.0, asked[-1] + SLOW_ANSWER - time.monotonic()))
        return reply

    try:
        run_bar(tree, runner, STEADY, route)
    except subprocess.CalledProcessError as error:
        assert not lost, (
            f"an unchanged Host window left Host {lost[0] - asked[0]:.3f} s after the first "
            f"of {len(asked)} questions, each answered in {SLOW_ANSWER} s")
        raise error
    gaps = [after - before for before, after in zip(asked, asked[1:])]
    assert len(gaps) == 4 and min(gaps) >= 0.45, f"the Host window was asked too often: {gaps}"
    print(f"bar read Host through {len(asked)} answers of {SLOW_ANSWER} s each, "
          f"asked every {max(gaps):.3f} s at most")


def run_accent(tree: provenance.ProcTree, module, command, nitro, resolve) -> None:
    """Run the accent service loop until the fixture's alarm stops it."""
    config = tree.temp / "config/hyperlab"
    config.mkdir(parents=True, exist_ok=True)
    (config / "theme").write_text("trust-model")
    (config / "rgb-mode").write_text("focus-trust")
    palette = tree.temp / "palette"
    if not palette.exists():
        palette.mkdir()
        (palette / "trust-model").symlink_to(ROOT / "themes/trust-model/rendered")

    class Pipe:
        def __init__(self, argv):
            r, w = os.pipe()
            self.stdout = os.fdopen(r, "rb", buffering=0)
            self.writer = os.fdopen(w, "wb", buffering=0)
            if argv[1] == "focused-window-watch":
                self.writer.write(b'{"pid":7,"app_id":"foot","window_id":"0x7","xwayland":false}\n')
            if argv[1] == "windows-watch":
                self.writer.write(b'{"windows":[{"pid":7,"app_id":"foot","window_id":"0x7",'
                                  b'"stable_id":"7","xwayland":false,"visible":true}]}\n')

        def terminate(self):
            self.writer.close()

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return None

    class NoWorker:
        """The process that answers for other windows; here it never does."""

        def __init__(self, *_args):
            pass

        def fileno(self):
            return None

        def ask(self, _surface):
            return True

        def take(self):
            return False, None

        def stop(self):
            pass

    def stop(*args):
        raise KeyboardInterrupt()

    saved = signal.signal(signal.SIGALRM, stop)
    signal.alarm(8)
    try:
        with (
            patch.dict(
                os.environ,
                XDG_CONFIG_HOME=str(config.parent),
                XDG_STATE_HOME=str(tree.temp / "state"),
                XDG_RUNTIME_DIR=str(tree.runtime),
                HYPERLAB_PALETTE_ROOT=str(palette),
                HYPERLAB_COMPOSITOR_BACKEND="hyprland",
                HYPRLAND_INSTANCE_SIGNATURE="fixture",
            ),
            patch.object(module, "spawn", Pipe),
            patch.object(module, "run_command", command),
            patch.object(module, "nitro", nitro),
            patch.object(module, "resolve_focus", resolve),
            patch.object(module, "AnswerWorker", NoWorker),
        ):
            assert module.run(ROOT) == 0, "the border painter failed"
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, saved)


def border_writes(borders: list[tuple[float, str]]):
    """The adapter behind the painter: every border of window 0x7, and when."""
    def command(argv):
        answer = accent_contract.live_fixture(argv)
        if answer is not None:
            return answer
        assert argv[2] == "0x7", f"another window was written: {argv}"
        borders.append((time.monotonic(), argv[3] if argv[1] == "focus-accent-set" else "theme"))
        return subprocess.CompletedProcess(argv, 0, "")
    return command


def stop_when(ready) -> None:
    """Stop the service as soon as both threads wrote what the pass waits for."""
    def poll():
        while not ready():
            time.sleep(0.01)
        signal.setitimer(signal.ITIMER_REAL, 0.02)
    Thread(target=poll, daemon=True).start()


def measure_accent(tree: provenance.ProcTree) -> None:
    module = accent_contract.load(accent_contract.TOOL, "measure_accent")
    times = {}
    borders: list[tuple[float, str]] = []
    colours = module.load_trust_map(accent_contract.MAP)
    grey, dev = [colours["host"]] * 4, [colours["dev"]] * 4
    live_rgb = ["123456", "234567", "345678", "456789", "42"]

    def nitro(argv):
        if argv == ["status"]:
            return {"ok": True, "status": {"capabilities": {"per_zone": True},
                                          "runtime": {"per_zone": ",".join(live_rgb)}}}
        live_rgb[:] = [*argv[2:6], argv[1]]
        assert live_rgb[4] == "42", "the operator's brightness changed"
        if "exit" not in times:
            assert live_rgb[:4] == dev, "the SSH window did not turn the keyboard dev"
            tree.remove(9)
            times["exit"] = time.monotonic()
        elif "start" not in times:
            assert live_rgb[:4] == grey, "a Host window did not turn the keyboard Host grey"
            times["start"] = time.monotonic()
            tree.ssh(9, 8, 8, "sid")
        else:
            assert live_rgb[:4] == dev, "the keyboard left Host grey for another colour than dev"
            times["keyboard"] = time.monotonic()
        return {"ok": True}

    def resolve(_resolver, _repo, surface, _registry, evidence_deadline=None):
        if "start" in times:
            # The Host proof on the keyboard expires one second after its
            # request: the next one is told to finish by then.
            assert evidence_deadline is not None or "keyboard" in times
            assert "keyboard" in times or (
                evidence_deadline - module.HOST_EVIDENCE_MAX_AGE <= times["start"])
        answer = tree.resolve(surface["pid"])
        if "start" in times and "refresh" not in times:
            times["refresh"] = time.monotonic()
            assert answer["trust"] == "dev"
            assert live_rgb[:4] == grey, "the keyboard left Host grey without an answer"
            time.sleep(0.3)
        return answer

    stop_when(lambda: "keyboard" in times and borders[-1:]
              and borders[-1][1] == "#" + colours["dev"] and borders[-1][0] > times["refresh"])
    run_accent(tree, module, border_writes(borders), nitro, resolve)
    assert [colour for _, colour in borders] == [
        "#" + colours["dev"], "#" + colours["host"], "#" + colours["dev"], "theme"], (
        f"the window's border went through {borders}")
    recovered = borders[1][0] - times["exit"]
    painted = borders[2][0] - times["start"]
    assert 0 < recovered < 3 and 0 < times["start"] - times["exit"] < 3
    assert times["start"] < times["refresh"] <= borders[2][0] - 0.3
    assert times["refresh"] - times["start"] <= module.REFRESH_HOST_SECONDS + 0.1
    keyboard = times["keyboard"] - times["start"]
    assert painted <= 1.0, f"SSH in a Host window took {painted:.3f} s to paint dev"
    assert keyboard <= 1.0, f"the keyboard kept Host grey {keyboard:.3f} s after SSH started"
    print(f"the border of an exited SSH read Host in {recovered:.3f} s, "
          f"then dev {painted:.3f} s and the keyboard {keyboard:.3f} s after SSH started")


def measure_connecting_accent(tree: provenance.ProcTree) -> None:
    module = accent_contract.load(accent_contract.TOOL, "measure_connecting_accent")
    colours = module.load_trust_map(accent_contract.MAP)
    grey, dev = [colours["host"]] * 4, [colours["dev"]] * 4
    operator = ["123456", "234567", "345678", "456789"]
    live_rgb = [*operator, "42"]
    times = {}
    borders: list[tuple[float, str]] = []

    def nitro(argv):
        if argv == ["status"]:
            return {"ok": True, "status": {"capabilities": {"per_zone": True},
                                          "runtime": {"per_zone": ",".join(live_rgb)}}}
        live_rgb[:] = [*argv[2:6], argv[1]]
        if "connecting" not in times:
            assert live_rgb[:4] == grey, "a Host window did not turn the keyboard Host grey"
            times["connecting"] = time.monotonic()
            connecting_ssh(tree)
        elif "connected" not in times:
            assert live_rgb[:4] == operator, "a connecting SSH kept the Host grey"
            connect_ssh(tree)
            times["connected"] = time.monotonic()
        else:
            assert live_rgb[:4] == dev, "the keyboard did not take the network"
            times["keyboard"] = time.monotonic()
        return {"ok": True}

    def resolve(_resolver, _repo, surface, _registry, evidence_deadline=None):
        answer = tree.resolve(surface["pid"])
        if "connecting" in times and "connected" not in times:
            assert answer.get("transport_refusal") == "ssh-peer-unproven", answer
        return answer

    stop_when(lambda: "keyboard" in times and borders[-1:]
              and borders[-1][1] == "#" + colours["dev"])
    run_accent(tree, module, border_writes(borders), nitro, resolve)
    if borders[0][1] == "theme":
        # The service of the pass before left a receipt: the palette may have
        # changed since, so that window's border is written once more.
        borders.pop(0)
    assert [colour for _, colour in borders] == [
        "#" + colours["host"], accent_contract.UNKNOWN_BORDER, "#" + colours["dev"], "theme"], (
        f"the window's border went through {borders}")
    assert borders[2][0] > times["connected"], "a network was painted before SSH connected"
    painted = borders[2][0] - times["connected"]
    keyboard = times["keyboard"] - times["connected"]
    assert max(painted, keyboard) <= 1.0, (
        f"the border took the network {painted:.3f} s and the keyboard {keyboard:.3f} s "
        "after SSH connected")
    print(f"the border read dev {painted:.3f} s and the keyboard {keyboard:.3f} s "
          "after a connecting SSH was answered")


def main(runner: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tree = provenance.ProcTree(Path(tmp), provenance.load_module())
        tree.terminal(7, 8)
        tree.ssh(9, 8, 8, "sid")
        measure_bar(tree, runner)
        measure_accent(tree)
        # The sessions above left SSH running: a plain Host window again.
        tree.remove(9)
        measure_connecting_bar(tree, runner)
        tree.remove(9)
        measure_connecting_accent(tree)
        tree.remove(9)
        measure_steady_bar(tree, runner)


if __name__ == "__main__":
    main(sys.argv[1])
