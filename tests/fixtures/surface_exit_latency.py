"""Offscreen refresh measurement. All process, compositor and actuator I/O is fixture-backed.

A plain foot runs ssh to the dev Machine; the session ends while the window
keeps focus. Measured: how long the bar and the accent service take to drop
dev and show the foot as the host's own window again.
"""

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
from http.server import BaseHTTPRequestHandler, HTTPServer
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
        sharedState.applyFocusPayload(JSON.stringify({pid: 7, window_id: "0x7", app_id: "foot", xwayland: false}));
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
    Connections {
        target: sharedState
        function onProvenanceRequestLineChanged() {
            const line = sharedState.provenanceRequestLine;
            if (!line || JSON.parse(line).surface.pid !== 7) return;
            const reply = window.rpc("/request", line);
            sharedState.applyProvenancePayload(reply);
            const badge = window.find(rail, "provenance-badge");
            if (badge && badge.identity === "dev") window.rpc("/exit", "");
            else if (badge && badge.kind === "host" && badge.resolved) {window.rpc("/cleared", ""); Qt.quit();}
        }
    }
    Timer { running: true; interval: 5000; onTriggered: Qt.exit(2) }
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
                server.stdin.write(body + "\n")
                server.stdin.flush()
                reply = server.stdout.readline().encode()
            elif self.path == "/exit":
                tree.remove(9)
                times["exit"] = time.monotonic()
            elif self.path == "/cleared":
                times["clear"] = time.monotonic()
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
                with HTTPServer(("127.0.0.1", 0), Handler) as http:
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
            delta = times["clear"] - times["exit"]
            assert 0 < delta < 3
            print(f"bar {delta:.3f} s")
    finally:
        shutil.rmtree(directory)


def measure_accent(tree: provenance.ProcTree) -> None:
    module = accent_contract.load(accent_contract.TOOL, "measure_accent")
    config = tree.temp / "config/hyperlab"
    config.mkdir(parents=True)
    (config / "theme").write_text("trust-model")
    (config / "rgb-mode").write_text("off")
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
            if "exit" not in times:
                # The dev colour is on: the ssh session ends now.
                tree.remove(9)
                times["exit"] = time.monotonic()
                times["colour"] = argv[3]
            elif argv[3] != times["colour"] and "clear" not in times:
                # The foot is the host's own again: the Host colour replaces dev.
                times["clear"] = time.monotonic()
                signal.setitimer(signal.ITIMER_REAL, 0.02)
        if argv[1] == "focus-accent-clear" and "exit" in times and "clear" not in times:
            times["clear"] = time.monotonic()
            signal.setitimer(signal.ITIMER_REAL, 0.02)
        return subprocess.CompletedProcess(argv, 0, "")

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
            patch.object(
                module,
                "resolve_focus",
                lambda r, repo, surface, registry: tree.resolve(surface["pid"]),
            ),
        ):
            module.run(ROOT)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, saved)
    delta = times["clear"] - times["exit"]
    assert 0 < delta < 3
    print(f"accent {delta:.3f} s")


def main(runner: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tree = provenance.ProcTree(Path(tmp), provenance.load_module())
        tree.terminal(7, 8)
        tree.ssh(9, 8, 8, "sid")
        measure_bar(tree, runner)
        tree.ssh(9, 8, 8, "sid")
        measure_accent(tree)


if __name__ == "__main__":
    main(sys.argv[1])
