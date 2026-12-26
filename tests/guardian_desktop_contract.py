#!/usr/bin/env python3
"""Check the Guardian's shader, its component and the desktop it may move on.

The shell carries the shader that drew the committed stills: the same source
and the same compiled package, byte for byte. Where xvfb-run, qml6 and the
recorded Mesa are installed, the shell's own component in the theme's silver
draws the host still again, at rest, and must give the bytes of the committed
PNG. Where one of them is missing the contract says which check it skipped.

The compositor adapter says whether the desktop is bare and where the pointer
is. The real adapter runs here beside a stand-in hyprctl and two private
sockets; the command socket answers with bytes written out in this file, so a
repeated field reaches the adapter's own decoder. Nothing touches a real
compositor.

The telemetry bridge says whether the shell draws only on the integrated
graphics. Its own function runs here on made-up /proc and /sys trees.
"""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import re
import runpy
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
from threading import Thread
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab"
STILLS = ROOT / "tools/wallpaper/guardian"
ADAPTER = ROOT / "roles/host_desktop_common/files/privatestack-compositor-adapter.sh"
TELEMETRY = ROOT / "roles/host_desktop_common/files/privatestack-telemetry.py"

sys.path.insert(0, str(STILLS.parent))
from render_guardian_stills import HOST_DIR, RENDERER, render  # noqa: E402

WIDTH, HEIGHT = "3200", "1800"
HOST_STILL = ROOT / HOST_DIR / f"guardian-host-{WIDTH}x{HEIGHT}.png"
SILVER = re.compile(r"^ *readonly property color guardianSilver: (\S.*)$", re.MULTILINE)


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise SystemExit(f"Guardian desktop contract: {detail}")


def shaders() -> None:
    for name in ("guardian.frag", "guardian.frag.qsb"):
        shell = QML / "shaders" / name
        require(shell.is_file() and not shell.is_symlink(), f"the shell's {name} is not a regular file")
        require(shell.read_bytes() == (STILLS / "shaders" / name).read_bytes(),
                f"the shell's {name} is not the one that drew the stills")
    check = subprocess.run(["bash", str(ROOT / "tools/build-shaders.sh"), "--check"],
                           cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    print((check.stdout + check.stderr).strip())
    require(check.returncode == 0, "the shell's shaders differ from their SHADERS.sha256")


def static_pixels(scratch: Path) -> None:
    """Draw the host still with the shell's component in the place of the tools' effect."""
    source = (STILLS / "still.qml").read_text(encoding="utf-8")
    require(source.count("    ShaderEffect {") == 1 and source.count("\n    Timer {") == 1,
            "still.qml no longer has one ShaderEffect before one Timer")
    before, rest = source.split("    ShaderEffect {")
    silver = SILVER.findall((QML / "Theme.qml").read_text(encoding="utf-8"))
    require(len(silver) == 1, "Theme.qml does not have one guardianSilver")
    shutil.copyfile(QML / "GuardianArtwork.qml", scratch / "GuardianArtwork.qml")
    (scratch / "shaders").symlink_to(QML / "shaders", target_is_directory=True)
    scene = scratch / "still.qml"
    scene.write_text(f"""{before}    GuardianArtwork {{
        anchors.fill: parent
        colour: {silver[0]}
    }}

    Timer {{{rest.split("    Timer {")[1]}""", encoding="utf-8")

    png, renderer = render({"width": WIDTH, "height": HEIGHT}, scene=scene)
    recorded = RENDERER.read_text(encoding="utf-8").strip()
    if renderer != recorded:
        print(f"Guardian desktop: host still re-render skipped: {renderer}, recorded with {recorded}")
        return
    require(png == HOST_STILL.read_bytes(),
            f"the shell's Guardian at rest is not the committed {HOST_STILL.name}")
    print(f"Guardian desktop: the shell's component drew {HOST_STILL.name} again with {renderer}")


WORKSPACE = {"id": 1, "monitor": "eDP-1", "windows": 0, "hasfullscreen": False}
MONITOR = {"activeWorkspace": {"id": 1}, "name": "eDP-1", "focused": True, "dpmsStatus": True,
           "disabled": False, "specialWorkspace": {"id": 0}}
SNAPSHOT_KEYS = {"active", "output", "occupied", "urgent"}
# Long enough for a busy computer. Nothing here must happen within a short time.
LIMIT = 20

LOCK_QUERY = b"[[BATCH]]j/locked;j/monitors;j/activeworkspace"
CURSOR_QUERY = LOCK_QUERY + b";j/cursorpos"
UNLOCKED = b'{"locked": false}'
MONITORS = json.dumps([MONITOR, dict(MONITOR, name="HDMI-A-1", focused=False)]).encode()
BARE = json.dumps(WORKSPACE).encode()
CURSOR = b'{"x": 240, "y": -45}'


def batch(lock: bytes = UNLOCKED, monitors: bytes = MONITORS, workspace: bytes = BARE,
          cursor: bytes | None = None) -> bytes:
    """One raw answer of the command socket, framed as Hyprland frames a batch."""
    replies = [lock, monitors, workspace] + ([] if cursor is None else [cursor])
    return b"\n" + b"\n\n\n\n\n".join(replies) + b"\n"


def repeated(raw: bytes, field: bytes) -> bytes:
    """RAW with FIELD written once more, before its first valid copy.

    A decoder that keeps the last copy would find every reading valid.
    """
    name = field.split(b":")[0]
    require(raw.count(name) >= 1, f"the fixture has no {name!r}")
    return raw.replace(name, field + b", " + name, 1)


def adapter_function(name: str) -> dict:
    """The adapter's own Python function NAME, compiled alone."""
    for part in ADAPTER.read_text(encoding="utf-8").split("<<'PY_INNER'\n")[1:]:
        functions = [node for node in ast.parse(part.split("\nPY_INNER", 1)[0]).body
                     if isinstance(node, ast.FunctionDef) and node.name == name]
        if functions:
            namespace: dict = {"re": re}
            exec(compile(ast.Module(body=functions, type_ignores=[]), str(ADAPTER), "exec"), namespace)
            return namespace[name]
    raise SystemExit(f"Guardian desktop contract: the adapter has no {name}")


def monitor_samples() -> None:
    """What one sample must hold before the adapter names the output."""
    observe = adapter_function("guardian_observation")
    cursor = {"x": 520, "y": -130}
    other = dict(MONITOR, name="HDMI-A-1", focused=False)
    unlocked = {"locked": False}
    require(observe("eDP-1", 1, unlocked, [MONITOR, other], WORKSPACE, cursor) == {"output": "eDP-1", **cursor},
            "unique focused monitor was refused")
    require(observe("eDP-1", 1, unlocked, [MONITOR], WORKSPACE) == {"output": "eDP-1"},
            "a sample without a pointer was refused")
    samples = {key: (unlocked, monitors, WORKSPACE) for key, monitors in {
        "powered": [dict(MONITOR, dpmsStatus=False)],
        "duplicate": [MONITOR, MONITOR],
        "conflict": [MONITOR, dict(other, focused=True)],
        "special": [dict(MONITOR, specialWorkspace={"id": -99})],
        "unfocused": [dict(MONITOR, focused=False)],
        "disabled": [dict(MONITOR, disabled=True)],
        "malformed": [MONITOR, None],
        "missing": [MONITOR, {"name": "other"}],
        "wrongType": [MONITOR, dict(other, focused=0)],
        "foreign": [dict(other, focused=True)],
        "duplicateOther": [MONITOR, other, other],
        "wrongSlot": [dict(MONITOR, activeWorkspace={"id": 2})],
        "missingSlot": [dict(MONITOR, activeWorkspace={})],
        "booleanSlot": [dict(MONITOR, activeWorkspace={"id": True})],
        "booleanWorkspace": [dict(MONITOR, specialWorkspace={"id": False})],
        "noMonitor": [],
        "notAList": {"name": "eDP-1"},
    }.items()}
    samples.update({key: (lock, [MONITOR], WORKSPACE) for key, lock in {
        "locked": {"locked": True}, "unknownLock": {}, "numberLock": {"locked": 0}, "noLock": None,
    }.items()})
    samples.update({key: (unlocked, [MONITOR], workspace) for key, workspace in {
        "moved": dict(WORKSPACE, monitor="DP-1"), "new": dict(WORKSPACE, id=2),
        "boolean": dict(WORKSPACE, id=True), "unknownCount": dict(WORKSPACE, windows=False),
        "occupied": dict(WORKSPACE, windows=1), "fullscreen": dict(WORKSPACE, hasfullscreen=True),
        "missingFullscreen": {k: v for k, v in WORKSPACE.items() if k != "hasfullscreen"},
        "malformedWorkspace": None,
    }.items()})
    for key, (lock, monitors, workspace) in samples.items():
        report = observe("eDP-1", 1, lock, monitors, workspace, cursor)
        require(report == {}, f"{key} monitor observation leaked exposure or pointer: {report}")


def fake_hyprctl(directory: Path) -> None:
    """hyprctl for the snapshot: the active workspace is the bytes of a file."""
    command = directory / "hyprctl"
    command.write_text(f"""#!/bin/bash
case "$1" in
    activeworkspace) cat "{directory}/active" ;;
    workspaces|clients) echo '[]' ;;
    *) exit 2 ;;
esac
""", encoding="utf-8")
    command.chmod(0o755)


def adapter_environment(directory: Path, motion: str | None) -> dict[str, str]:
    env = {"HYPERLAB_COMPOSITOR_BACKEND": "hyprland", "HYPRLAND_INSTANCE_SIGNATURE": "test",
           "HYPERLAB_WATCH_HEARTBEAT_SECONDS": "60", "HYPERLAB_COMPOSITOR_TIMEOUT_SECONDS": str(LIMIT),
           "XDG_RUNTIME_DIR": str(directory / "run"), "PATH": f"{directory}:/usr/bin:/bin"}
    if motion is not None:
        env["CUSTOSPHERA_GUARDIAN_MOTION"] = motion
    return env


# One repeated field each; the last copy, the one a plain decoder keeps, is valid.
REPEATED_WORKSPACE = {field: repeated(BARE, field) for field in
                      (b'"id": 2', b'"monitor": "DP-1"', b'"windows": 2', b'"hasfullscreen": true')}


def workspace_samples(scratch: Path) -> None:
    """The complete snapshot command, including the decoding of raw JSON."""
    fake_hyprctl(scratch)

    def run(raw: bytes, motion: str | None) -> subprocess.CompletedProcess:
        (scratch / "active").write_bytes(raw + b"\n")
        return subprocess.run(["bash", str(ADAPTER), "workspaces-json"], timeout=LIMIT * 4, text=True,
                              env=adapter_environment(scratch, motion), capture_output=True, check=False)

    def snapshot(raw: bytes, motion: str | None = "subtle") -> dict:
        result = run(raw, motion)
        require(result.returncode == 0, f"valid workspace {raw!r} gave no snapshot:\n{result.stderr}")
        return json.loads(result.stdout)

    for motion in ("subtle", "full"):
        require(snapshot(BARE, motion) == {"active": 1, "output": "eDP-1", "occupied": [], "urgent": [],
                                           "guardian_output": "eDP-1"}, f"{motion}: bare workspace withheld")
    for motion in (None, "off", "", "Subtle"):
        require(set(snapshot(BARE, motion)) == SNAPSHOT_KEYS, f"motion {motion!r} changed the snapshot's keys")

    # A reading that is valid but not a bare managed workspace is a snapshot.
    for number in (True, 1.0, "1", None, 0, -1, 10, 12):
        payload = snapshot(json.dumps(dict(WORKSPACE, id=number)).encode())
        require(payload["active"] == 0 and payload["guardian_output"] == "" and payload["output"] == "eDP-1",
                f"workspace {number!r} gave {payload}")
    special = json.dumps(dict(WORKSPACE, id=-99, name="special:scratch")).encode()
    require(snapshot(special)["active"] == 0 and snapshot(special, None)["active"] == 0,
            "a special workspace is not a snapshot with active 0")
    covered = [{k: v for k, v in WORKSPACE.items() if k != key} for key in WORKSPACE]
    covered += [dict(WORKSPACE, windows=False), dict(WORKSPACE, windows=1), dict(WORKSPACE, hasfullscreen=True),
                dict(WORKSPACE, monitor="eDP-1;")]
    for workspace in covered:
        require(snapshot(json.dumps(workspace).encode())["guardian_output"] == "",
                f"covered or unknown workspace exposed: {workspace}")

    # An answer that cannot be decoded, or says two things, is no snapshot,
    # with the motion on or off: the shell must read the source as unavailable.
    for raw in (b"{", b"null", b"[]", b"", *REPEATED_WORKSPACE.values()):
        for motion in ("subtle", None):
            result = run(raw, motion)
            print(f"Guardian desktop: activeworkspace {raw.decode()!r}, motion {motion}: "
                  f"status {result.returncode}, output {result.stdout!r}")
            require(result.returncode != 0 and result.stdout == "",
                    f"ambiguous workspace {raw!r} gave a snapshot: {result.stdout!r}")


class Watch:
    """The real adapter's workspace-watch between two private sockets."""

    def __init__(self, directory: Path, motion: str | None, events: socket.socket) -> None:
        self.answers: list[bytes | None] = []
        self.queries: list[bytes] = []
        self.sequence = 0
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.errors = directory / "stderr"
        with self.errors.open("wb") as errors:
            self.process = subprocess.Popen(
                ["bash", str(ADAPTER), "workspace-watch"], env=adapter_environment(directory, motion),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        self.reader = Thread(target=self.read, daemon=True)
        self.reader.start()
        self.events = events
        self.connection: socket.socket | None = None

    def read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")

    def line(self, what: str) -> bytes:
        """The next line, or b"" when the watcher has closed its output."""
        try:
            return self.lines.get(timeout=LIMIT)
        except queue.Empty:
            raise SystemExit(f"Guardian desktop contract: no line for {what}; the adapter said "
                             f"{self.errors.read_text(encoding='utf-8')!r}") from None

    def snapshot(self, what: str) -> dict:
        payload = json.loads(self.line(what) or b"{}")
        require("active" in payload and "guardian_request" not in payload, f"{what} is not a snapshot: {payload}")
        return payload

    def connect(self) -> None:
        """Wait until the reader is connected to the event socket."""
        self.connection, _ = self.events.accept()

    def event(self, line: bytes) -> None:
        assert self.connection is not None
        self.connection.sendall(line + b"\n")

    def send(self, request: bytes) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(request)
        self.process.stdin.flush()

    def ask(self, answer: bytes | None, pointer: bool = True, output: str = "eDP-1", slot: int = 1,
            ) -> tuple[bool, dict]:
        """One request: whether the adapter asked the pointer, and what it observed."""
        self.sequence += 1
        self.answers.append(answer)
        self.send(f"{self.sequence} {output} {slot} {int(pointer)}\n".encode())
        line = self.line(f"request {self.sequence}")
        payload = json.loads(line or b"{}")
        require(set(payload) == {"guardian_request", "observation"}
                and payload["guardian_request"] == self.sequence
                and line == (json.dumps(payload, separators=(",", ":")) + "\n").encode(),
                f"request {self.sequence} was answered with {line!r}")
        require(len(self.queries) == self.sequence and self.queries[-1] in (LOCK_QUERY, CURSOR_QUERY),
                f"request {self.sequence} sent the compositor {self.queries[self.sequence - 1:]}")
        return self.queries[-1] == CURSOR_QUERY, payload["observation"]

    def reader_pid(self) -> int:
        """The process that reads the event socket: a child of the watcher."""
        for entry in Path("/proc").iterdir():
            try:
                parent = int((entry / "stat").read_text().rpartition(")")[2].split()[1])
                argv = (entry / "cmdline").read_bytes().split(b"\0")
            except (OSError, ValueError, IndexError):
                continue
            if parent == self.process.pid and argv[:2] == [b"python3", b"-"] and b".socket2.sock" in argv[2]:
                return int(entry.name)
        raise SystemExit("Guardian desktop contract: the watcher has no event reader")

    def stop(self) -> None:
        # The event reader outlives the watcher until its socket closes, also
        # when nobody accepted its connection.
        if self.connection is not None:
            self.connection.close()
        self.events.close()
        self.process.terminate()
        self.process.wait(timeout=LIMIT)
        assert self.process.stdin is not None
        self.process.stdin.close()
        self.reader.join(timeout=LIMIT)


def open_descriptors(pid: int) -> dict[int, str]:
    found = {}
    for entry in Path(f"/proc/{pid}/fd").iterdir():
        try:
            found[int(entry.name)] = os.readlink(entry)
        except FileNotFoundError:
            continue
    return found


@contextmanager
def watching(scratch: Path, name: str, motion: str | None, active: bytes = BARE) -> Iterator[Watch]:
    directory = scratch / name
    instance = directory / "run/hypr/test"
    instance.mkdir(parents=True)
    fake_hyprctl(directory)
    (directory / "active").write_bytes(active + b"\n")

    class Compositor(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            self.request.settimeout(LIMIT)
            watch.queries.append(self.request.recv(1024))
            answer = watch.answers.pop(0) if watch.answers else b""
            try:
                if answer is None:
                    # Say nothing until the adapter gives up.
                    self.request.recv(1)
                    return
                # The end of the answer comes in a piece of its own.
                self.request.sendall(answer[:-2])
                self.request.sendall(answer[-2:])
            except OSError:
                pass

    with (socket.socket(socket.AF_UNIX) as events,
          socketserver.UnixStreamServer(str(instance / ".socket.sock"), Compositor) as server):
        events.bind(str(instance / ".socket2.sock"))
        events.listen(1)
        events.settimeout(LIMIT)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        watch = Watch(directory, motion, events)
        try:
            yield watch
        finally:
            watch.stop()
            server.shutdown()
            worker.join()


def broken_workspace_ends_the_watch(scratch: Path) -> None:
    """No snapshot and no watcher: the shell reads the source as unavailable."""
    for index, raw in enumerate((b"{", b"null", REPEATED_WORKSPACE[b'"windows": 2'])):
        with watching(scratch, f"broken-{index}", None, active=raw) as watch:
            require(watch.line("a broken first answer") == b"", f"the watch published {raw!r}")
            status = watch.process.wait(timeout=LIMIT)
            require(status != 0, f"the watch ended well after {raw!r}")
            print(f"Guardian desktop: workspace-watch with activeworkspace {raw.decode()!r}: "
                  f"no snapshot, status {status}")

    # The same after a good reading, and a new watch recovers.
    with watching(scratch, "broken-later", None) as watch:
        watch.snapshot("the first reading")
        watch.connect()
        (scratch / "broken-later/active").write_bytes(b"[]\n")
        watch.event(b"workspace>>2")
        require(watch.line("a broken later answer") == b"" and watch.process.wait(timeout=LIMIT) != 0,
                "the watch outlived a broken answer")
    # With the motion on the reader still holds the shell's output for a
    # moment, so there the end of the watcher itself is what the shell sees.
    with watching(scratch, "broken-moving", "subtle") as watch:
        watch.snapshot("the first reading")
        watch.connect()
        (scratch / "broken-moving/active").write_bytes(b"{\n")
        watch.event(b"workspace>>2")
        require(watch.process.wait(timeout=LIMIT) != 0 and watch.lines.empty(),
                "with the motion on the watch outlived a broken answer")
    with watching(scratch, "recovered", None) as watch:
        payload = watch.snapshot("the reading after a broken one")
        require(payload["active"] == 1 and payload["output"] == "eDP-1", f"no recovery: {payload}")
        print(f"Guardian desktop: started again with a valid answer: {json.dumps(payload)}")


def raw_answers(scratch: Path) -> None:
    """Each refusal hides the pointer from the next sample, and only from that one."""
    bare = {"output": "eDP-1"}
    pointed = {**bare, "x": 240, "y": -45}
    refusals: dict[str, bytes | None] = {
        "repeated locked": batch(lock=b'{"locked": true, "locked": false}', cursor=CURSOR),
        **{f"repeated monitor {field.decode()}": batch(monitors=repeated(MONITORS, field), cursor=CURSOR)
           for field in (b'"name": "DP-1"', b'"focused": false', b'"dpmsStatus": false', b'"disabled": true',
                         b'"specialWorkspace": {"id": -99}')},
        "repeated special workspace": batch(monitors=MONITORS.replace(
            b'"specialWorkspace": {"id": 0', b'"specialWorkspace": {"id": -99, "id": 0', 1), cursor=CURSOR),
        **{f"repeated workspace {field.decode()}": batch(workspace=raw, cursor=CURSOR)
           for field, raw in REPEATED_WORKSPACE.items()},
        "locked": batch(lock=b'{"locked": true}', cursor=CURSOR),
        "a window": batch(workspace=BARE.replace(b'"windows": 0', b'"windows": 1'), cursor=CURSOR),
        "broken workspace": batch(workspace=b"{", cursor=CURSOR),
        "three replies of four": batch(),
        "no reply": b"",
        "silent socket": None,
        # Valid but for its length: blank space is stripped before decoding.
        "more than 64 KiB": batch(cursor=CURSOR) + b" " * 65536,
    }
    with watching(scratch, "raw", "subtle") as watch:
        require(watch.snapshot("the first reading")["guardian_output"] == "eDP-1", "the bare desktop has no output")
        watch.connect()
        require(watch.ask(batch()) == (False, bare), "the first sample did not name the output, or took the pointer")
        require(watch.ask(batch(cursor=CURSOR)) == (True, pointed), "the second sample has no pointer")
        for name, raw in refusals.items():
            refused = watch.ask(raw)
            hidden = watch.ask(batch())
            restored = watch.ask(batch(cursor=CURSOR))
            print(f"Guardian desktop: {name}: observed {refused[1]}, then {hidden[1]} "
                  f"{'with' if hidden[0] else 'without'} j/cursorpos, then {restored[1]}")
            require(refused == (True, {}), f"{name}: the desktop still looks bare: {refused}")
            require(hidden == (False, bare), f"{name}: the next sample took the pointer: {hidden}")
            require(restored == (True, pointed), f"{name}: the pointer did not come back: {restored}")

        # The pointer needs the shell's word and a sample of the same place.
        require(watch.ask(batch(), pointer=False) == (False, bare), "the pointer was taken unasked")
        slot = json.dumps([dict(MONITOR, activeWorkspace={"id": 2})]).encode()
        other = json.dumps(dict(WORKSPACE, id=2)).encode()
        require(watch.ask(batch(monitors=slot, workspace=other), slot=2) == (False, bare),
                "another workspace began with the pointer")
        moved = json.dumps([dict(MONITOR, name="DP-1", activeWorkspace={"id": 2})]).encode()
        other = json.dumps(dict(WORKSPACE, id=2, monitor="DP-1")).encode()
        require(watch.ask(batch(monitors=moved, workspace=other), output="DP-1", slot=2)
                == (False, {"output": "DP-1"}), "another output began with the pointer")

    with watching(scratch, "full", "full") as watch:
        watch.snapshot("the first reading")
        require(watch.ask(batch()) == (False, bare), "the full motion gets no observation")


MALFORMED = (b"0 eDP-1 1 1\n", b"01 eDP-1 1 1\n", b"12345678901 eDP-1 1 1\n", b"1 eDP;1 1 1\n", b"1 eDP-1 0 1\n",
             b"1 eDP-1 10 1\n", b"1 eDP-1 1 2\n", b"1 eDP-1 1\n", b"1  eDP-1 1 1\n", b"1 eDP-1 1 1 \n", b"\n",
             b"1 " + b"a" * 65 + b" 1 1\n", b"1 eDP-1 1 1" + b" " * 96 + b"\n")


def malformed_requests(scratch: Path) -> None:
    """A line that is not a request ends the observer, and only the observer."""
    for index, request in enumerate(MALFORMED):
        with watching(scratch, f"malformed-{index}", "subtle") as watch:
            watch.snapshot("the first reading")
            watch.connect()
            pid = watch.reader_pid()
            watch.send(request + b"1 eDP-1 1 0\n")
            # The observer closes the shell's pipe when it ends: after that
            # nothing can answer, so the next line is the event's snapshot.
            limit = time.monotonic() + LIMIT
            while open_descriptors(pid).get(3, "").startswith("pipe:"):
                require(time.monotonic() < limit, f"{request!r} did not end the observer")
                time.sleep(0.02)
            watch.event(b"workspace>>1")
            watch.snapshot(f"the event after {request!r}")
            require(watch.queries == [], f"{request!r} reached the compositor: {watch.queries}")


def motion_off(scratch: Path) -> None:
    """Without the setting the watcher is the one every desktop runs today."""
    for index, motion in enumerate((None, "off")):
        with watching(scratch, f"off-{index}", motion) as watch:
            require(set(watch.snapshot("the first reading")) == SNAPSHOT_KEYS, "motion off changed the snapshot")
            watch.connect()
            watch.send(b"1 eDP-1 1 1\n")
            pid = watch.reader_pid()
            for process, who in ((pid, "event reader"), (watch.process.pid, "watcher")):
                pipes = {number: target for number, target in open_descriptors(process).items()
                         if number in (3, 4) and target.startswith("pipe:")}
                require(not pipes, f"motion {motion!r}: the {who} holds the shell's pipes: {pipes}")
            for _ in range(2):
                watch.event(b"workspace>>1")
                require(set(watch.snapshot("an event")) == SNAPSHOT_KEYS, "motion off changed a later snapshot")
            require(len(list(Path(f"/proc/{pid}/task").iterdir())) == 1, "motion off started an observer")
            require(watch.queries == [], f"motion off asked the compositor: {watch.queries}")


def renderer_samples(scratch: Path) -> None:
    """The bridge's proof that a process draws only on Intel's boot VGA."""
    integrated_only = runpy.run_path(str(TELEMETRY))["integrated_only"]
    scratch = scratch.resolve()
    proc = scratch / "proc"
    descriptors, information = proc / "fd", proc / "fdinfo"
    descriptors.mkdir(parents=True)
    information.mkdir()
    devices = scratch / "devices"
    intel = devices / "pci0000:00/0000:00:03.0"
    intel.mkdir(parents=True)
    (intel / "vendor").write_text("0x8086\n")
    (intel / "boot_vga").write_text("1\n")
    integrated = "drm-driver:\ti915\ndrm-pdev:\t0000:00:03.0\n"

    def accepted() -> bool:
        verdict = integrated_only(proc, devices)
        require(isinstance(verdict, bool), f"the renderer verdict is {verdict!r}, not a boolean")
        return verdict

    require(not accepted(), "a process with no DRM descriptor was accepted")
    (descriptors / "0").symlink_to("/dev/null")
    (descriptors / "7").symlink_to("/dev/dri/renderD128")
    (information / "7").write_text(integrated)
    require(accepted(), "the reviewed Intel device was refused")
    (information / "7").write_text(integrated.replace("i915", "xe"))
    require(accepted(), "the reviewed Intel device with the xe driver was refused")

    # One complete driver and one complete address, whatever the blanks.
    for raw in (
        integrated.replace("drm-driver:\ti915\n", ""),
        integrated.replace("drm-pdev:\t0000:00:03.0\n", ""),
        integrated.replace("i915", ""),
        integrated.replace("i915", "nouveau"),
        integrated.replace("i915", "nvidia i915"),
        integrated + "drm-driver:\ti915\n",
        integrated + "drm-driver: nvidia\n",
        integrated + " drm-driver : xe\n",
        integrated + "drm-driver\n",
        integrated + "drm-pdev: 0000:01:00.0\n",
        integrated.replace("0000:", "extra 0000:"),
        integrated.replace("03.0", "03.8"),
        integrated.replace("03.0", "03.0 extra"),
        integrated.replace("03.0", "03.0:0"),
    ):
        (information / "7").write_text(raw)
        require(not accepted(), f"ambiguous descriptor accepted: {raw!r}")
    (information / "7").write_bytes(b"\xff" + integrated.encode())
    require(not accepted(), "an undecodable descriptor was accepted")
    (information / "7").write_text(integrated)

    for field, wrong, valid in (("vendor", "0x10de", "0x8086"), ("boot_vga", "0", "1")):
        (intel / field).write_text(wrong + "\n")
        require(not accepted(), f"unverified {field} was accepted")
        (intel / field).unlink()
        require(not accepted(), f"missing {field} was accepted")
        (scratch / field).write_text(valid + "\n")
        (intel / field).symlink_to(scratch / field)
        require(not accepted(), f"linked {field} was accepted")
        (intel / field).unlink()
        (intel / field).write_text(valid + "\n")

    # Any descriptor of the other graphics, beside the good one.
    other = descriptors / "8"
    for target in ("/dev/nvidia0", "/dev/nvidiactl", "/dev/kfd"):
        other.symlink_to(target)
        require(not accepted(), f"{target} was accepted beside the integrated graphics")
        other.unlink()
    other.symlink_to("/dev/dri/renderD129")
    require(not accepted(), "a DRM descriptor without its fdinfo entry was accepted")
    second = devices / "pci0000:00/0000:00:04.0"
    shutil.copytree(intel, second)
    for raw in (integrated.replace("00:03.0", "00:04.0"), "", integrated * 2):
        (information / "8").write_text(raw)
        require(not accepted(), f"a second device was accepted: {raw!r}")
    (information / "8").write_text(integrated)
    require(accepted(), "two descriptors of the one Intel device were refused")
    (information / "8").unlink()
    (information / "8").symlink_to(information / "7")
    require(not accepted(), "a linked fdinfo entry was accepted")
    (information / "8").unlink()
    other.unlink()

    # A descriptor may close between the listing and the reading; one that
    # cannot be read for another reason proves nothing.
    listing = Path.iterdir

    def closing(folder: Path) -> Iterator[Path]:
        yield folder / "9"
        yield from listing(folder)

    with patch.object(Path, "iterdir", closing):
        require(accepted(), "a descriptor that closed during the scan was not ignored")
    other.write_text("")
    require(not accepted(), "a descriptor that cannot be read was accepted")
    other.unlink()

    # Behind a bridge, at its real place and through a link to it.
    bridged = devices / "pci0000:00/0000:00:01.0/0000:01:00.0"
    shutil.copytree(intel, bridged)
    (information / "7").write_text(integrated.replace("00:03.0", "01:00.0"))
    require(not accepted(), "a device behind a bridge was accepted")
    (devices / "pci0000:01").symlink_to(bridged.parent, target_is_directory=True)
    require(not accepted(), "a link to a device behind a bridge was accepted")
    (information / "7").write_text(integrated)

    require(accepted(), "the reviewed Intel device is no longer accepted")
    require(not integrated_only(proc / "missing", devices), "a missing process was accepted")
    shutil.rmtree(descriptors)
    descriptors.write_text("")
    require(not accepted(), "an unreadable fd folder was accepted")


def adapter(scratch: Path) -> None:
    renderer_samples(scratch / "renderer")
    monitor_samples()
    workspace_samples(scratch)
    motion_off(scratch)
    broken_workspace_ends_the_watch(scratch)
    raw_answers(scratch)
    malformed_requests(scratch)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--section", choices=("all", "shaders", "adapter", "pixels"), default="all")
    section = parser.parse_args().section
    if section in ("all", "shaders"):
        shaders()
    if section in ("all", "adapter"):
        with tempfile.TemporaryDirectory(prefix="guardian-adapter-") as directory:
            adapter(Path(directory))
    if section in ("all", "pixels"):
        missing = [tool for tool in ("xvfb-run", "qml6") if not shutil.which(tool)]
        if missing:
            print(f"Guardian desktop: host still re-render skipped: {' and '.join(missing)} not found")
        else:
            with tempfile.TemporaryDirectory(prefix="guardian-desktop-") as directory:
                static_pixels(Path(directory))
    print("Guardian desktop contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
