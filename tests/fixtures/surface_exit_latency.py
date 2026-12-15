"""Offscreen refresh measurement. All process, compositor and actuator I/O is fixture-backed.

An already fullscreen Foot drops dev when SSH exits and reads Host, grey,
with no ring. A new SSH session then starts without a focus event, and the
answer to the next check is held back for longer than the one-second Host
evidence bound (operator decision of 2026-12-07). The bar must leave Host
and the warning ring return no later than one second after the request
that proved Host, before the held answer shows dev. The accent service sets
the keyboard to Host grey for the Host window, re-asks it every 0.5 s and
turns both the window accent and the keyboard dev within one second of SSH
starting.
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


def measure_bar(tree: provenance.ProcTree, runner: str) -> None:
    directory = runtime.stage()
    source, _ = runtime.scenario_source(1024, 768, runtime.machines(2), "", out="")
    source = source.replace(
        "Qt.exit(window.firstFailure < 0 ? 0 : 40 + window.firstFailure);",
        """
        sharedState.applyFocusPayload(JSON.stringify({pid: 7, window_id: "0x7", app_id: "foot", xwayland: false, fullscreen: true}));
    """,
    )
    source = source.replace(
        "    id: window",
        """    id: window
    function rpc(path,data) {
        const req = new XMLHttpRequest();
        req.open("POST", "http://127.0.0.1:PORT" + path, false);
        req.send(data);
        return req.responseText;
    }
    property int phase: 0
    property bool expiredSeen: false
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
""",
    )
    staged = directory / "ShellState.qml"
    production = (runtime.QML / staged.name).read_text()
    refresh = re.search(
        r"    Timer \{\n        id: provenanceRefresh\n.*?^    \}\n", production, re.M | re.S
    )[0]
    if refresh not in staged.read_text():
        staged.write_text(staged.read_text().replace("    id: state", refresh + "    id: state", 1))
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
    times = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            reply = b"ok"
            if self.path == "/request":
                times["asked"] = time.monotonic()
                server.stdin.write(body + "\n")
                server.stdin.flush()
                reply = server.stdout.readline().encode()
                if "start" in times:
                    assert json.loads(reply)["provenance"]["trust"] == "dev"
                    # Held past the Host evidence bound of the shown answer.
                    time.sleep(1.2)
            elif self.path == "/host":
                times["host"] = times["asked"]
            elif self.path == "/expired":
                times["expired"] = time.monotonic()
            elif self.path == "/exit":
                tree.remove(9)
                times["exit"] = time.monotonic()
            elif self.path == "/start":
                times["start"] = time.monotonic()
                tree.ssh(9, 8, 8, "sid")
            elif self.path == "/refresh":
                times["refresh"] = time.monotonic()
            elif self.path == "/replaced":
                times["replaced"] = time.monotonic()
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
            recovered = times["start"] - times["exit"]
            held = times["expired"] - times["host"]
            assert 0 < recovered < 3
            assert times["host"] < times["start"] < times["refresh"] < times["expired"]
            assert times["refresh"] - times["host"] < 0.5 + 0.25, "Host was not re-asked in 0.5 s"
            assert 0.85 < held <= 1.0 + 0.1, f"Host held {held:.3f} s after its request"
            assert times["expired"] < times["replaced"] - 0.1
            print(f"bar read Host {recovered:.3f} s after SSH exited, left it {held:.3f} s "
                  "after its request while the next answer was held")
    finally:
        shutil.rmtree(directory)


def measure_accent(tree: provenance.ProcTree) -> None:
    module = accent_contract.load(accent_contract.TOOL, "measure_accent")
    config = tree.temp / "config/hyperlab"
    config.mkdir(parents=True)
    (config / "theme").write_text("trust-model")
    (config / "rgb-mode").write_text("focus-trust")
    palette = tree.temp / "palette"
    palette.mkdir()
    (palette / "trust-model").symlink_to(ROOT / "themes/trust-model/rendered")

    class Pipe:
        def __init__(self, argv):
            r, w = os.pipe()
            self.stdout = os.fdopen(r, "rb", buffering=0)
            self.writer = os.fdopen(w, "wb", buffering=0)
            if argv[1] == "focused-window-watch":
                self.writer.write(b'{"pid":7,"app_id":"foot","window_id":"0x7","xwayland":false}\n')

        def terminate(self):
            self.writer.close()

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return None

    times = {}

    def command(argv):
        answer = accent_contract.live_fixture(argv)
        if answer is not None:
            return answer
        if argv[1] == "focus-accent-set":
            assert argv[2] == "0x7"
            if "colour" not in times:
                times["colour"] = argv[3]
            else:
                assert argv[3] == times["colour"], "a Host snapshot set an accent"
                assert "refresh" in times and time.monotonic() - times["refresh"] >= 0.3
                times["replaced"] = time.monotonic()
        if argv[1] == "focus-accent-clear" and "exit" in times:
            times["cleared"] = time.monotonic()
        return subprocess.CompletedProcess(argv, 0, "")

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
            assert "cleared" in times, "the previous accent survived before the next timer"
            times["start"] = time.monotonic()
            tree.ssh(9, 8, 8, "sid")
        else:
            assert live_rgb[:4] == dev, "the keyboard left Host grey for another colour than dev"
            assert "replaced" in times, "the keyboard changed before the window accent"
            times["keyboard"] = time.monotonic()
            signal.setitimer(signal.ITIMER_REAL, 0.02)
        return {"ok": True}

    def resolve(_resolver, _repo, surface, _registry, evidence_deadline=None):
        if "start" in times:
            # The Host proof on the keyboard expires one second after its
            # request: the next one is told to finish by then.
            assert evidence_deadline is not None
            assert evidence_deadline - module.HOST_EVIDENCE_MAX_AGE <= times["start"]
        answer = tree.resolve(surface["pid"])
        if "start" in times:
            assert times["cleared"] <= times["start"]
            times["refresh"] = time.monotonic()
            assert answer["trust"] == "dev"
            assert live_rgb[:4] == grey, "the keyboard left Host grey without an answer"
            time.sleep(0.3)
        return answer

    def stop(*args):
        raise KeyboardInterrupt()

    saved = signal.signal(signal.SIGALRM, stop)
    signal.alarm(6)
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
        ):
            module.run(ROOT)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, saved)
    recovered = times["start"] - times["exit"]
    painted = times["replaced"] - times["start"]
    assert 0 < recovered < 3
    assert times["start"] < times["refresh"] <= times["replaced"] - 0.3
    assert times["refresh"] - times["start"] <= module.REFRESH_HOST_SECONDS + 0.1
    keyboard = times["keyboard"] - times["start"]
    assert painted <= 1.0, f"SSH in a Host window took {painted:.3f} s to paint dev"
    assert keyboard <= 1.0, f"the keyboard kept Host grey {keyboard:.3f} s after SSH started"
    print(f"accent cleared exited SSH in {recovered:.3f} s with the keyboard Host grey, "
          f"then painted dev {painted:.3f} s and the keyboard {keyboard:.3f} s after SSH started")


def main(runner: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tree = provenance.ProcTree(Path(tmp), provenance.load_module())
        tree.terminal(7, 8)
        tree.ssh(9, 8, 8, "sid")
        measure_bar(tree, runner)
        measure_accent(tree)


if __name__ == "__main__":
    main(sys.argv[1])
