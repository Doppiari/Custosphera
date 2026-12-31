#!/usr/bin/env python3
"""The compositor adapter's list of every window, by workspace.

`windows-list` says where each window stands and what the surface provenance
resolver answers for it. Runs the real adapter against an inert `hyprctl` in
a temporary directory; nothing touches a real compositor.

  1. every window is listed once, with its workspace and its place and size
     as shares of its own screen, between 0 and 1;
  2. a title or an application id changes nothing and is nowhere in the
     answer, whatever a Machine writes there; the resolver gets no title;
  3. a window the resolver does not prove is not verified, whatever network
     its name suggests, and so is one whose answer is not consistent, late or
     missing; no Host answer is published on evidence a second old, and what
     is published says when its second ends, however late it is delivered;
  4. a compositor that fails or does not answer gives an error and no list,
     within two seconds, and no process of its client's group outlives the
     command, an interrupted one included; the group is signalled only while
     its number is certainly its own;
  5. the list has at most 200 windows with fixed fields on one line, and
     counts those it left out; the resolvers it started end with it;
  6. under Sway the list is not available.

The resolver is the real one, on a fixture process table and registry, for
what it proves, and a stand-in that answers in the real one's own shapes for
its timing and its failures.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest import mock

import surface_provenance_contract as provenance
import yaml

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "roles/host_desktop_common/files/privatestack-compositor-adapter.sh"
RESOLVER = ROOT / "tools/surface_provenance.py"
BRIDGE = "/usr/local/bin/privatestack-surface-provenance"
ASKING = "ASKING_SECONDS = 0.9\n"
PR_SET_CHILD_SUBREAPER = 36
COMPOSITOR = "COMPOSITOR_SECONDS = 0.7\n"
LIMIT = float(COMPOSITOR.split()[-1])

FIELDS = {"workspace", "x", "y", "width", "height", "state", "machine", "network", "reason", "asked_ms"}
NOBODY = {"machine": None, "network": None}

# A plain screen, and one scaled and turned on its side: 1920x1200 logical
# pixels standing at 1920, 0 as 1200x1920.
MONITORS = [
    {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "transform": 0},
    {"id": 1, "name": "DP-1", "x": 1920, "y": 0, "width": 2880, "height": 1800, "scale": 1.5, "transform": 1},
]

STAND_IN = """#!{python} -IS
import json, os, sys, time
with open({log!r}, "a") as log:
    log.write(json.dumps({{"process": os.getpid(), "argv": sys.argv[1:]}}) + "\\n")
answers = json.load(open({answers!r}))
for line in sys.stdin:
    message = json.loads(line)
    with open({log!r}, "a") as log:
        log.write(json.dumps(dict(message, at=time.monotonic())) + "\\n")
    answer = answers.get(str(message["surface"]["pid"]), answers["any"])
    time.sleep(answer.get("delay", 0))
    if answer.get("dies"):
        sys.exit(1)
    reply = {{"schema": 1, "request": message["request"], "status": "ok",
             "provenance": dict(answer.get("provenance") or {{}}, pid=message["surface"]["pid"])}}
    reply.update(answer.get("reply", {{}}))
    print(answer.get("raw") or json.dumps(reply), flush=True)
"""

# Python runs this before the adapter's code. As soon as a process has been
# waited for, its number counts as given to somebody else: a signal to that
# group is written down and not sent.
NUMBERS = """import os
waitpid, waitid, killpg, write, given_away = os.waitpid, os.waitid, os.killpg, os.write, set()
# Open from the start: the interpreter still reaps when it can open no more.
log = os.open({log!r}, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)

def note(event, number):
    write(log, (event + " " + str(number) + "\\n").encode())

def reaped(number):
    given_away.add(number)
    note("reaped", number)

def noted_waitpid(pid, options):
    found = waitpid(pid, options)
    if found[0]:
        reaped(found[0])
    return found

def noted_waitid(kind, number, options):
    found = waitid(kind, number, options)
    if found is not None and not options & os.WNOWAIT:
        reaped(found.si_pid)
    return found

def noted_killpg(number, sent):
    note("stranger" if number in given_away else "own", number)
    if number not in given_away:
        killpg(number, sent)

os.waitpid, os.waitid, os.killpg = noted_waitpid, noted_waitid, noted_killpg
"""

# With LAST_EVENT, the adapter's clock stands still. Only the last event of the
# first answer moves it, by that many seconds; the file tells the compositor
# that nothing else is waited for. The second answer takes no time, so only the
# first can be late.
CLOCK = """
if "LAST_EVENT" in os.environ:
    import selectors, time
    now = 1000.0

    class Events(selectors.DefaultSelector):
        def select(self, timeout=None):
            global now
            last = len(self.get_map()) == 1 and not os.path.exists({last!r})
            if last:
                open({last!r}, "w").close()
            ready = super().select(20)
            if last:
                now += float(os.environ["LAST_EVENT"])
            return ready

    time.monotonic, selectors.DefaultSelector = lambda: now, Events
"""


def require(ok: bool, message: str) -> None:
    if not ok:
        raise SystemExit(f"Compositor windows list contract: {message}")


def window(number: int, **changes: Any) -> dict[str, Any]:
    return {"address": f"0x{number:x}", "stableId": f"{number:x}", "mapped": True, "hidden": False,
            "at": [0, 0], "size": [960, 1080], "workspace": {"id": 1, "name": "1"}, "monitor": 0,
            "class": "foot", "initialClass": "foot", "title": "~", "initialTitle": "~",
            "pid": 100 + number, "xwayland": False, "pinned": False, **changes}


class Desk:
    """One staged adapter, its compositor and its resolver."""

    def __init__(self, scratch: Path) -> None:
        self.scratch = scratch
        self.bin = scratch / "bin"
        self.bin.mkdir()
        self.log = scratch / "questions"
        self.answers = scratch / "answers.json"
        self.left = scratch / "left"
        self.numbers = scratch / "numbers"
        self.last = scratch / "last"
        (scratch / "python").mkdir()
        (scratch / "python/sitecustomize.py").write_text(
            NUMBERS.format(log=str(self.numbers)) + CLOCK.format(last=str(self.last)))
        self.bridge = scratch / "bridge"
        self.adapter = scratch / "adapter"
        source = ADAPTER.read_text(encoding="utf-8")
        require(source.count(BRIDGE) == 1, "the adapter does not name the installed resolver bridge once")
        require(source.count(ASKING) == 1, "the adapter does not bound its questions once")
        self.source = source.replace(BRIDGE, str(self.bridge))
        self.patient(False)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK")}
        self.env.update(PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                        HYPERLAB_COMPOSITOR_BACKEND="hyprland", XDG_RUNTIME_DIR=str(scratch),
                        PYTHONPATH=str(scratch / "python"))
        self.program(self.bridge, STAND_IN.format(python=sys.executable, log=str(self.log),
                                                  answers=str(self.answers)))
        self.compositor()

    def patient(self, patient: bool) -> None:
        """The adapter as it is, or the same one with more time to ask."""
        self.adapter.write_text(
            self.source.replace(ASKING, "ASKING_SECONDS = 4.0\n") if patient else self.source, encoding="utf-8")

    @staticmethod
    def program(path: Path, body: str) -> None:
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)

    def compositor(self, clients: str = "", monitors: str = "") -> None:
        """The two answers are the files; an argument is run in place of one."""
        self.program(self.bin / "hyprctl", f"""#!/bin/bash
case "$*" in
  "clients -j") {clients or f'cat "{self.scratch}/clients"'} ;;
  "monitors -j") {monitors or f'cat "{self.scratch}/monitors"'} ;;
  *) exit 9 ;;
esac
""")

    def leaves(self, redirected: str = "", program: str = "sleep 20") -> str:
        """A command that leaves a process behind and writes down which."""
        return f'{program} {redirected} & echo "$$ $!" >> "{self.left}"'

    @staticmethod
    def running(pids: list[int], seconds: float) -> list[int]:
        """Those that have not ended in this time; the others are reaped.

        Whatever a finished command leaves behind is a child of this process,
        so an ended one is seen without its entry in /proc having to go. One
        that is no child was reaped by its own parent, and its number may be
        somebody else's by now: it is never signalled. For the same reason a
        number written down twice counts once.
        """
        until = time.monotonic() + seconds
        left = list(dict.fromkeys(pids))
        while True:
            for pid in list(left):
                try:
                    ended = os.waitpid(pid, os.WNOHANG)[0] == pid
                except ChildProcessError:
                    ended = True
                if ended:
                    left.remove(pid)
            if not left or time.monotonic() >= until:
                return left
            time.sleep(0.02)

    def end(self, pids: list[int]) -> None:
        """Kill the children among these; not yet reaped, they own their numbers."""
        for pid in self.running(pids, 0):
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)

    def written_down(self) -> list[int]:
        """The clients that left a process behind, and those processes."""
        text = self.left.read_text() if self.left.exists() else ""
        self.left.unlink(missing_ok=True)
        return [int(number) for number in text.split()]

    def nothing_left(self, what: str, seconds: float = 2) -> None:
        """Every process written down has ended, whatever it held open."""
        alive = self.running(self.written_down(), seconds)
        self.end(alive)
        require(not alive, f"contract 4: a compositor {what} has a process that outlived the command")

    def own_numbers(self, what: str) -> None:
        """The groups were signalled, and before their clients were reaped."""
        events = [line.split()[0] for line in self.numbers.read_text().splitlines()] if self.numbers.exists() else []
        self.numbers.unlink(missing_ok=True)
        require("stranger" not in events,
                f"contract 4: a compositor {what} has a group signalled when its number may be another's")
        require("own" in events and "reaped" in events,
                f"contract 4: a compositor {what} has no group killed and client reaped, but {events}")

    def show(self, clients: list[dict] | bytes, answers: dict | None = None,
             monitors: list[dict] | None = None) -> None:
        raw = clients if isinstance(clients, bytes) else json.dumps(clients).encode()
        (self.scratch / "clients").write_bytes(raw)
        (self.scratch / "monitors").write_text(json.dumps(MONITORS if monitors is None else monitors))
        self.answers.write_text(json.dumps({"any": HOST, **(answers or {})}))
        self.log.write_text("")

    def run(self, *arguments: str, **env: str) -> tuple[subprocess.CompletedProcess[str], float]:
        # What earlier commands left behind has been looked at.
        with contextlib.suppress(ChildProcessError):
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        self.numbers.unlink(missing_ok=True)
        started = time.monotonic()
        result = subprocess.run(["bash", str(self.adapter), *(arguments or ("windows-list",))],
                                env={**self.env, **env}, capture_output=True, text=True, timeout=30,
                                stdin=subprocess.DEVNULL, check=False)
        return result, time.monotonic() - started

    def listed(self, what: str) -> dict[str, Any]:
        result, _ = self.run()
        require(result.returncode == 0 and result.stdout.count("\n") == 1
                and result.stdout.endswith("\n") and not result.stderr,
                f"{what}: ended {result.returncode} with {result.stdout!r} and {result.stderr!r}")
        self.said = result.stdout
        answer = json.loads(result.stdout)
        require(set(answer) == {"windows", "omitted"}, f"{what}: the answer has the fields {sorted(answer)}")
        for row in answer["windows"]:
            require(set(row) == FIELDS, f"{what}: a window has the fields {sorted(row)}")
            require(row["asked_ms"] is None or type(row["asked_ms"]) is int and row["asked_ms"] >= 0,
                    f"{what}: the time of the question {row['asked_ms']!r} is not one")
            require(row["state"] == "unverified" or row["asked_ms"] is not None,
                    f"{what}: a {row['state']} answer does not say when it was asked for")
        return answer

    def questions(self) -> list[dict]:
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [row for row in rows if "surface" in row]

    def processes(self) -> list[int]:
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        require(all(row["argv"] == ["stream"] for row in rows if "argv" in row),
                "the resolver bridge is not asked for its stream")
        return [row["process"] for row in rows if "process" in row]


resolver = provenance.load_module()
SURFACE = {"pid": 1, "app_id": "foot", "window_id": "0x1", "title": "", "xwayland": False}
HOST = {"provenance": resolver.host_window(surface=SURFACE)}
PANEL = {"provenance": resolver.host_panel(surface=SURFACE)}
UNVERIFIED = {"provenance": {**resolver.unverified(surface=SURFACE, reason="unregistered-window"),
                             "transport_refusal": "datagram-destination-unproven"}}
SSH = {"provenance": resolver.detected(surface=SURFACE, destinations=[resolver.Destination(
    "dev", "arch-dev-vfio", Path("/specs/arch-dev-vfio.yml"), "ssh", "0" * 64)])}


def place(row: dict) -> tuple:
    return row["workspace"], row["x"], row["y"], row["width"], row["height"]


def told(row: dict) -> dict:
    return {key: row[key] for key in ("state", "machine", "network", "reason")}


def check_places(desk: Desk) -> None:
    desk.show([
        window(1),
        window(2, at=[960, 270], size=[480, 540]),
        window(3, workspace={"id": 5, "name": "5"}, monitor=1, at=[1920, 960], size=[600, 960]),
    ], {"102": SSH, "103": UNVERIFIED})
    answer = desk.listed("contract 1")
    require(answer["omitted"] == 0, f"contract 1: {answer['omitted']} windows are said to be left out")
    require([place(row) for row in answer["windows"]] == [
        (1, 0.0, 0.0, 0.5, 1.0), (1, 0.5, 0.25, 0.25, 0.5), (5, 0.0, 0.5, 0.5, 0.5)],
        f"contract 1: the places are {[place(row) for row in answer['windows']]}")
    require([told(row) for row in answer["windows"]] == [
        {"state": "host", **NOBODY, "reason": None},
        {"state": "machine", "machine": "arch-dev-vfio", "network": "dev", "reason": None},
        {"state": "unverified", **NOBODY, "reason": "datagram-destination-unproven"}],
        f"contract 1: the answers are {[told(row) for row in answer['windows']]}")

    # Past an edge, wholly outside, on a special workspace, on no screen, on
    # no workspace, and one the compositor does not show at all.
    desk.show([
        window(1, at=[-480, 540], size=[960, 1080]),
        window(2, at=[5000, -3000], size=[100, 100]),
        window(3, workspace={"id": -98, "name": "special:notes"}),
        window(4, monitor=-1),
        window(5, workspace=None, at=None),
        window(6, mapped=False),
        # Behind another of its group, and on a workspace no screen shows.
        window(7, hidden=True, workspace={"id": 7, "name": "7"}),
        window(8, visible=False, workspace={"id": 8, "name": "8"}),
        window(9, hidden=True, visible=False, workspace={"id": 9, "name": "9"}),
    ], {"101": PANEL, "107": SSH, "108": SSH})
    answer = desk.listed("contract 1")
    require([place(row) for row in answer["windows"]] == [
        (1, 0.0, 0.5, 0.25, 0.5), (1, 1.0, 0.0, 0.0, 0.0), (-98, 0.0, 0.0, 0.5, 1.0),
        (1, None, None, None, None), (None, None, None, None, None),
        (7, 0.0, 0.0, 0.5, 1.0), (8, 0.0, 0.0, 0.5, 1.0), (9, 0.0, 0.0, 0.5, 1.0)],
        f"contract 1: the places at the edges are {[place(row) for row in answer['windows']]}")
    require(answer["windows"][0]["state"] == "host", "contract 1: the platform's own panel is not Host")
    require([row["network"] for row in answer["windows"][5:]] == ["dev", "dev", None]
            and answer["windows"][7]["state"] == "host",
            f"contract 1: the windows nobody sees read {[told(row) for row in answer['windows'][5:]]}")
    require("notes" not in desk.said, "contract 1: the name of a workspace is in the answer")

    desk.show([])
    require(desk.listed("contract 1") == {"windows": [], "omitted": 0}, "contract 1: an empty desk has windows")


def check_names(desk: Desk) -> None:
    def same(clients: list[dict] | bytes, what: str) -> str:
        desk.show(clients, {"102": SSH, "103": UNVERIFIED})
        rows = desk.listed(f"contract 2, {what}")["windows"]
        require(all(set(question["surface"]) == {"pid", "app_id", "window_id", "xwayland"}
                    for question in desk.questions()) and len(desk.questions()) == 3,
                f"contract 2, {what}: the resolver is asked {desk.questions()}")
        return json.dumps([{**row, "asked_ms": 0} for row in rows])

    plain = same([window(1), window(2), window(3)], "plain titles")
    for number, name in enumerate((
            "personal-clean", "Zq\"},{\"address\":\"0x9\"}],\"windows\":[", "Zq\nend\n[]\n", "Zq\\u0022\\", "Zq'$(id)`id`",
            "Zq" * 4000)):
        for field in ("title", "initialTitle", "class", "initialClass"):
            what = f"name {number} as {field}"
            found = same([window(1, **{field: name}), window(2, **{field: name}), window(3)], what)
            require(found == plain, f"contract 2, {what}: it changes the answer to {found}")
            require("Zq" not in desk.said and "personal" not in desk.said,
                    f"contract 2, {what}: it is in the answer")
    # Bytes that are no text, and a line break the compositor did not escape.
    raw = json.dumps([window(1, title="Zq"), window(2), window(3)]).encode()
    for name in (b"Zq\xff\xfe", b"Zq\n\x07end\n"):
        found = same(raw.replace(b'"Zq"', b'"' + name + b'"'), f"the title {name!r}")
        require(found == plain and "Zq" not in desk.said,
                f"contract 2, the title {name!r}: the answer is {found}")


def check_unproven(desk: Desk) -> None:
    """The real resolver, with one registered application window."""
    repo, proc, runtime = desk.scratch / "repo", desk.scratch / "proc", desk.scratch / "hyperlab"
    (repo / "vm-specs").mkdir(parents=True)
    proc.mkdir()
    runtime.mkdir(mode=0o700)
    spec = repo / "vm-specs/arch-dev-vfio.yml"
    spec.write_text(yaml.safe_dump({"name": "arch-dev-vfio", "network_profile": "dev"}))
    # A Machine on a network nobody reviewed: which networks exist is the
    # resolver's to say, the adapter keeps no list of them.
    odd = repo / "vm-specs/odd.yml"
    odd.write_text(yaml.safe_dump({"name": "odd", "network_profile": "home"}))
    program = resolver.expected_executable("guest-app")
    for pid in (101, 102, 103, 104, 108):
        provenance.write_proc(proc, pid=pid, start_ticks="777", executable=Path(program))
        (proc / str(pid) / "cmdline").write_bytes(b"".join(
            part.encode() + b"\0"
            for part in resolver.guest_app_argv(repo, desk.scratch, "odd" if pid == 108 else "arch-dev-vfio")))
    registry = runtime / "surface-provenance.json"
    registry.write_text(json.dumps({"version": 1, "entries": [{
        "pid": pid, "process_start_ticks": "777", "executable": program, "surface_kind": "guest-app",
        "domain": path.stem, "spec_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "registered_by": "hyperlabctl"} for pid, path in ((101, spec), (108, odd))]}))
    registry.chmod(0o600)
    stand_in = desk.bridge.read_text()
    desk.program(desk.bridge, f"""#!/bin/bash
exec "{sys.executable}" -I -B "{RESOLVER}" --repo "{repo}" --proc-root "{proc}" "$1" --registry "{registry}"
""")
    # What is proven does not depend on how fast this computer is.
    desk.patient(True)
    desk.show([
        window(1, **{"class": "kitty", "title": "personal-clean"}),
        window(2, **{"class": "arch-dev-vfio", "title": "arch-dev-vfio"}),
        window(3, **{"class": "dev", "title": "Dev"}),
        window(4, **{"class": "hyperlab-managed-ssh"}),
        window(5, **{"class": "clean"}, pid=-1),
        window(6, **{"class": "dev"}, pid=101, xwayland=True),
        {key: value for key, value in window(7, pid=101).items() if key != "xwayland"},
        window(8),
    ])
    rows = [told(row) for row in desk.listed("contract 3")["windows"]]
    require(rows[0] == {"state": "machine", "machine": "arch-dev-vfio", "network": "dev", "reason": None},
            f"contract 3: the registered window reads {rows[0]}")
    for number, row in enumerate(rows[1:], 2):
        require({**row, "reason": None} == {"state": "unverified", **NOBODY, "reason": None} and row["reason"],
                f"contract 3: window {number}, which nothing proves, reads {row}")
    require([row["reason"] for row in rows[4:]]
            == ["window-without-pid", "x11-pid-unverifiable", "x11-pid-unverifiable", "unsupported-network-profile"],
            f"contract 3: the reasons are {[row['reason'] for row in rows[4:]]}")

    # A name a Machine makes so long that the resolver refuses the question,
    # and answers without its number, takes no other window's answer away:
    # one such window for every resolver, then the registered one.
    long = "\x7f" * 3000
    desk.show([*(window(number, **{"class": long}) for number in range(2, 6)), window(1)])
    listed = desk.listed("contract 3, names too long to ask about")["windows"]
    require([told(row) for row in listed[:4]]
            == [{"state": "unverified", **NOBODY, "reason": "resolver-unavailable"}] * 4
            and all(row["asked_ms"] is None for row in listed[:4]),
            f"contract 3: the windows with names too long read {listed[:4]}")
    require(told(listed[4]) == rows[0], f"contract 3: after four names too long, the registered window reads {listed[4]}")
    desk.program(desk.bridge, stand_in)
    desk.patient(False)

    # The longest question the resolver takes is asked, one more is not.
    room = resolver.STREAM_LINE_LIMIT - len(json.dumps({"request": 1, "surface": {
        "pid": 101, "app_id": "", "window_id": "0x1", "xwayland": False}}))
    for spare, asked in ((0, 1), (1, 0)):
        desk.show([window(1, **{"class": "a" * (room + spare)})])
        desk.listed("contract 3, the longest name")
        require(len(desk.questions()) == asked,
                f"contract 3: a question {spare} characters over the limit is asked {len(desk.questions())} times")

    # Answers that say two things, or that are none.
    guest, host = SSH["provenance"], HOST["provenance"]
    broken = {
        "another network than its specification": {"provenance": {**guest, "network_profile": "lab"}},
        "another network than it presents": {"provenance": {**guest, "presentation_identity": "lab"}},
        "a network that is no name": {"provenance": {
            **guest, "trust": "Zq Zq", "network_profile": "Zq Zq", "presentation_identity": "Zq Zq"}},
        "Host as a network": {"provenance": {
            **guest, "trust": "host", "network_profile": "host", "presentation_identity": "host"}},
        "a Machine called on by the guest": {"provenance": {**guest, "guest_metadata_authoritative": True}},
        "a network from elsewhere": {"provenance": {**guest, "trust_source": "title"}},
        "a Machine without a name": {"provenance": {**guest, "domain": None}},
        "a name that is no Machine's": {"provenance": {**guest, "domain": "dev\n\"}"}},
        "unresolved with a network": {"provenance": {**guest, "resolved": False}},
        "Host for another reason": {"provenance": {**host, "reason": "no-focused-client"}},
        "Host with a Machine": {"provenance": {**host, "domain": "arch-dev-vfio"}},
        "Host that presents a network": {"provenance": {**host, "presentation_identity": "dev"}},
        "Host that presents nothing": {"provenance": {
            key: value for key, value in host.items() if key != "presentation_identity"}},
        "Host that says nothing of a network": {"provenance": {
            key: value for key, value in host.items() if key != "network_profile"}},
        "Host with a refusal": {"provenance": {**host, "transport_refusal": "host-evidence-stale"}},
        "Host with a refusal of nothing": {"provenance": {**host, "transport_refusal": None}},
        "Host for good": {"provenance": {**host, "rgb_allowed": True}},
        "Host in another schema": {"provenance": {**host, "schema": 2}},
        "Host in a schema that is no number": {"provenance": {**host, "schema": True}},
        "a Machine with a refusal": {"provenance": {**guest, "transport_refusal": "sockets-unreadable"}},
        "a Machine for a reason of another": {"provenance": {**guest, "reason": "managed-surface-resolved"}},
        "a Machine that may not show its colour": {"provenance": {**guest, "rgb_allowed": False}},
        "a Machine in another schema": {"provenance": {**guest, "schema": 2}},
        "nothing proven that presents a network": {"provenance": {
            **UNVERIFIED["provenance"], "presentation_identity": "dev"}},
        "a reason that is a sentence": {"provenance": {**UNVERIFIED["provenance"], "transport_refusal": "Zq Zq"}},
        "a refusal of nothing": {"provenance": {**UNVERIFIED["provenance"], "transport_refusal": None}},
        "another process": {"reply": {"provenance": {**host, "pid": 4242}}},
        "a refusal": {"reply": {"status": "unavailable", "reason": "Zq", "provenance": None}},
    }
    for what, answer in broken.items():
        desk.show([window(1)], {"101": answer})
        row = desk.listed(f"contract 3, {what}")["windows"][0]
        require(told(row) == {"state": "unverified", **NOBODY, "reason": "resolver-unavailable"},
                f"contract 3: a resolver that answers {what} reads {row}")

    # Without an answer to this very question there is no time of it either.
    good = json.dumps({"schema": 1, "request": 1, "status": "ok", "provenance": {**host, "pid": 101}})
    for what, answer in {
            "nothing": {"dies": True},
            "no JSON": {"raw": "Zq"},
            "a number": {"raw": "7"},
            "too deep a list": {"raw": "[" * 60000},
            "another question": {**HOST, "reply": {"request": 4242}},
            "a question that is no number": {**HOST, "reply": {"request": True}},
            "another schema": {**HOST, "reply": {"schema": 2}},
            "a schema that is no number": {**HOST, "reply": {"schema": True}},
            "whether it is resolved twice": {
                "raw": good.replace('"resolved": true', '"resolved": false, "resolved": true')},
            "its number twice": {"raw": good.replace('"request": 1', '"request": 2, "request": 1')},
            "a field nobody reads twice": {"raw": good.replace('"status"', '"Zq": 1, "Zq": 2, "status"')},
    }.items():
        desk.show([window(1)], {"101": answer})
        row = desk.listed(f"contract 3, {what}")["windows"][0]
        require(told(row) == {"state": "unverified", **NOBODY, "reason": "resolver-unavailable"}
                and row["asked_ms"] is None,
                f"contract 3: a resolver that answers {what} reads {row}")
    desk.show([window(1)], {"101": {"raw": good}})
    require(desk.listed("contract 3")["windows"][0]["state"] == "host", "contract 3: the whole answer is not Host")
    # An X11 window has no Host answer, whatever comes back.
    desk.show([window(1, xwayland=True)])
    require(desk.listed("contract 3")["windows"][0]["state"] == "unverified", "contract 3: an X11 window reads Host")

    bridge = desk.bridge.read_text()
    desk.bridge.unlink()
    desk.show([window(1), window(2)])
    rows = desk.listed("contract 3, no resolver")["windows"]
    require([told(row) for row in rows] == [{"state": "unverified", **NOBODY, "reason": "resolver-unavailable"}] * 2,
            f"contract 3: without a resolver the windows read {rows}")
    desk.program(desk.bridge, bridge)


def check_time(desk: Desk) -> None:
    slow = {**HOST, "delay": 0.25}
    desk.show([window(number) for number in range(1, 41)], {"any": slow})
    started = time.monotonic()
    rows = desk.listed("contract 3, a slow resolver")["windows"]
    took = time.monotonic() - started
    require(took < 2.5, f"contract 3: forty slow windows took {took:.1f} s")
    late = [row for row in rows if row["state"] != "host"]
    require(len(rows) == 40 and late and all(
        told(row) == {"state": "unverified", **NOBODY, "reason": "not-read-in-time"} for row in late),
        f"contract 3: the windows there was no time for read {late}")
    require(0 < len(desk.processes()) <= 4, f"contract 5: {len(desk.processes())} resolvers were started")

    # One that is still busy with its answer would not see its input close.
    desk.show([window(1)], {"101": {**HOST, "delay": 8}})
    rows = desk.listed("contract 3, a stuck resolver")["windows"]
    require(told(rows[0]) == {"state": "unverified", **NOBODY, "reason": "not-read-in-time"},
            f"contract 3: a window with a stuck resolver reads {rows}")
    processes = desk.processes()
    alive = desk.running(processes, 2)
    desk.end(alive)
    require(not alive,
            "contract 5: a resolver was left running")

    # The same adapter with more time to ask: what was read first is too old
    # for Host when the last answer comes. A network does not go with age.
    desk.patient(True)
    desk.show([window(1), window(2), window(3)], {"102": SSH, "103": {**UNVERIFIED, "delay": 1.3}})
    rows = desk.listed("contract 3, old evidence")["windows"]
    require([(row["state"], row["reason"]) for row in rows] == [
        ("unverified", "host-evidence-stale"), ("machine", None), ("unverified", "datagram-destination-unproven")],
        f"contract 3: on old evidence the windows read {rows}")
    desk.patient(False)


def check_expiry(desk: Desk) -> None:
    """Host ends one second after its question, however late the list comes.

    A surface starts a clock when it runs the verb and takes Host away when
    the clock says `asked_ms` plus a second. The list can be held back on its
    way for any time: what the surface shows as Host is never older than a
    second, because the clock was already running.
    """
    desk.compositor(clients=f'sleep 0.3; cat "{desk.scratch}/clients"')
    desk.show([window(1), window(2)], {"any": {**HOST, "delay": 0.6}})
    invoked = time.monotonic()
    rows = desk.listed("contract 3, a late delivery")["windows"]
    received = time.monotonic()
    desk.compositor()
    proven = {question["surface"]["pid"] - 100: question["at"] for question in desk.questions()}
    require([row["state"] for row in rows] == ["host", "host"], f"contract 3: the late windows read {rows}")
    for number, row in enumerate(rows, 1):
        until = invoked + row["asked_ms"] / 1000 + 1
        # The resolver reads nothing before the question reaches it.
        require(until <= proven[number] + 1,
                f"contract 3: Host is shown {until - proven[number] - 1:.3f} s after its proof ended")
        require(row["asked_ms"] >= 300,
                f"contract 3: the question is said to come {row['asked_ms']} ms after the start, before the windows")
        for held in (0.0, 0.2, 1.0, 5.0):
            now = received + held
            require(not now < until or now < proven[number] + 1,
                    f"contract 3: a list held back {held} s shows Host on a proof that ended")


def screens(*numbers: Any, turned: bool = False) -> str:
    """A command that answers these screens, of two different widths."""
    rows = [{**MONITORS[0], "id": number, "width": width}
            for number, width in zip(numbers, (1920, 3840), strict=True)]
    return f"echo '{json.dumps(rows[::-1] if turned else rows)}'"


def check_dead(desk: Desk) -> None:
    desk.show([window(1)])
    whole = f'cat "{desk.scratch}/clients"; exit 1'
    twice = f'cat "{desk.scratch}/clients" "{desk.scratch}/clients"'
    for what, answers in {
            "that does not answer": {"clients": "sleep 20", "monitors": "sleep 20"},
            "that stops answering": {"monitors": "sleep 20"},
            "that ignores the signal to stop": {"clients": "trap '' TERM; sleep 20"},
            "that waits for a process of its own": {"clients": f"{desk.leaves()}; wait"},
            "that leaves a process holding its answer": {
                "clients": f'cat "{desk.scratch}/clients"; {desk.leaves()}'},
            "that fails and leaves a process holding its errors": {"clients": f"{desk.leaves('>/dev/null')}; exit 1"},
            "that fails and leaves a process holding nothing": {
                "clients": f"{desk.leaves('>/dev/null 2>&1')}; exit 1"},
            "whose second answer waits for a process of its own": {"monitors": f"{desk.leaves()}; wait"},
            "whose second answer leaves a process holding it": {
                "monitors": f'cat "{desk.scratch}/monitors"; {desk.leaves()}'},
            "whose second answer fails and leaves a process": {
                "monitors": f"{desk.leaves('>/dev/null 2>&1')}; exit 1"},
            "that never stops answering": {"clients": "while :; do echo '[]'; done"},
            "that closes its answer and does not end": {"clients": f'cat "{desk.scratch}/clients"; exec >&-; sleep 20'},
            "that is gone": {"clients": "echo no socket; exit 1", "monitors": "exit 1"},
            "that fails after its answer": {"clients": whole},
            "whose second answer fails": {"monitors": f'cat "{desk.scratch}/monitors"; exit 1'},
            "that is cut short": {"clients": "echo '[{'"},
            "that answers no list": {"clients": "echo '{}'"},
            "that lists no window": {"clients": "echo '[7]'"},
            "that answers twice": {"clients": twice},
            "that fails after three answers": {"clients": f'{twice} "{desk.scratch}/clients"; exit 1'},
            "that fails after all the adapter waits for": {"clients": """echo '[][]"end"'; exit 1"""},
            "that says all the adapter waits for at once": {"clients": """echo '[][]"end"'""", "monitors": ":"},
            "that answers twice, then nothing": {"clients": "echo '[][]'", "monitors": ":"},
            "that answers nothing, then twice": {"clients": ":", "monitors": "echo '[][]'"},
            "that names two screens the same": {"monitors": screens(0, 0)},
            "that names two screens the same, the other first": {"monitors": screens(0, 0, turned=True)},
            "that does not number a screen": {"monitors": screens(0, None)},
            "that numbers a screen with a word": {"monitors": screens(0, "Zq")},
            "that numbers a screen with a truth": {"monitors": screens(0, True)},
            "that says a window's process twice": {
                "clients": """echo '[{"address":"0x1","mapped":true,"pid":1,"pid":2}]'"""},
            "that names two windows the same": {
                "clients": """echo '[{"address":"0x1"},{"address":"0x1"}]'"""},
            "that does not name a window": {"clients": """echo '[{"address":"Zq"}]'"""},
    }.items():
        desk.compositor(**answers)
        result, took = desk.run()
        require(result.returncode != 0 and result.stdout == "",
                f"contract 4: a compositor {what} gives {result.returncode} and {result.stdout!r}")
        require("no window list" in result.stderr and "Zq" not in result.stderr
                and "Traceback" not in result.stderr,
                f"contract 4: a compositor {what} is told as {result.stderr!r}")
        require(took < 2, f"contract 4: a compositor {what} is told after {took:.1f} s")
        require(not desk.questions(), f"contract 4: a compositor {what} has the resolver asked")
        desk.nothing_left(what)
        desk.own_numbers(what)

    # A whole answer is one, but what its client left behind ends all the same.
    behind = desk.leaves(">/dev/null 2>&1")
    for what, answers in {
            "that answers and leaves a process holding nothing": {
                kind: f'cat "{desk.scratch}/{kind}"; {behind}' for kind in ("clients", "monitors")},
            "that ends a little after its answer": {"clients": f'cat "{desk.scratch}/clients"; exec >&-; sleep 0.2'},
    }.items():
        desk.compositor(**answers)
        require(len(desk.listed(f"contract 4, a compositor {what}")["windows"]) == 1,
                f"contract 4: a compositor {what} gives no window")
        desk.nothing_left(what)
        desk.own_numbers(what)

    # One that leaves the group cannot be killed with it, but holds nobody up.
    what = "whose process leaves its group"
    desk.compositor(clients=desk.leaves(program="setsid sleep 20"))
    result, took = desk.run()
    written = desk.written_down()
    alive = desk.running(written, 0)
    desk.end(alive)
    require(result.returncode != 0 and result.stdout == "" and "no window list" in result.stderr,
            f"contract 4: a compositor {what} gives {result.returncode} and {result.stdout!r}")
    require(took < 2, f"contract 4: a compositor {what} is told after {took:.1f} s")
    # Without that process, or with its output closed, the case shows nothing.
    require(len(written) == 2, f"contract 4: a compositor {what} wrote down {written}, not its client and that process")
    require(alive == written[1:], f"contract 4: a compositor {what} has {alive} alive of {written}, not that process")
    require(took >= LIMIT, f"contract 4: a compositor {what} is told after {took:.1f} s, its output not held open")
    desk.own_numbers(what)
    desk.compositor()


def check_late(desk: Desk) -> None:
    """A whole answer is refused when its last event comes at the limit or later.

    The wait for an event can end later than it was asked to. The clock is the
    contract's, so how fast this computer is changes nothing.
    """
    desk.show([window(1)])
    wait = f'until [[ -e "{desk.last}" ]]; do sleep 0.02; done'
    for what, after in {"whose output is closed last": f"{{ {wait}; }} &",
                        "whose client ends last": f"exec >&-; {wait}"}.items():
        desk.compositor(clients=f'cat "{desk.scratch}/clients"; {after}')
        for seconds in (LIMIT - 0.0004, LIMIT, LIMIT + 0.0004):
            desk.last.unlink(missing_ok=True)
            result, _ = desk.run(LAST_EVENT=str(seconds))
            told = f"contract 4: a compositor {what}, after {seconds:.4f} s,"
            require(desk.last.exists(), f"{told} had no last event")
            if seconds < LIMIT:
                proper = result.returncode == 0 and len(json.loads(result.stdout)["windows"]) == 1
            else:
                proper = result.returncode != 0 and result.stdout == "" and "no window list" in result.stderr
            require(proper, f"{told} gives {result.returncode} and {result.stdout!r}")
            desk.own_numbers(what)
    desk.compositor()


def check_interrupted(desk: Desk) -> None:
    """An interrupt while a process of a client that has ended holds the answer.

    The adapter has more time here, so that only the interrupt can end it.
    """
    what = "that is interrupted"
    require(desk.source.count(COMPOSITOR) == 1, "the adapter does not bound its reads of the compositor once")
    desk.adapter.write_text(desk.source.replace(COMPOSITOR, "COMPOSITOR_SECONDS = 15.0\n"), encoding="utf-8")
    desk.show([window(1)])
    desk.compositor(clients=desk.leaves())
    # A command started in the background ignores interrupts, and so would
    # everything it starts; a handler here is the default again in the adapter.
    desk.numbers.unlink(missing_ok=True)
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    command = subprocess.Popen(["bash", str(desk.adapter), "windows-list"], env=desk.env, text=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               start_new_session=True)
    try:
        until = time.monotonic() + 10
        while not ended(desk.left):
            require(time.monotonic() < until, "contract 4: the client to interrupt did not end")
            time.sleep(0.02)
        os.killpg(command.pid, signal.SIGINT)
        started = time.monotonic()
        output, _ = command.communicate(timeout=30)
        took = time.monotonic() - started
    finally:
        signal.signal(signal.SIGINT, before)
        if command.poll() is None:
            os.killpg(command.pid, signal.SIGKILL)
    require(command.returncode != 0 and not output,
            f"contract 4: a compositor {what} gives {command.returncode} and {output!r}")
    desk.nothing_left(what)
    desk.own_numbers(what)
    require(took < 2, f"contract 4: a compositor {what} is told after {took:.1f} s")
    desk.compositor()
    desk.patient(False)


def ended(left: Path) -> bool:
    """The client that wrote the line has ended and nobody has waited for it."""
    text = left.read_text() if left.exists() else ""
    if not text.endswith("\n"):
        return False
    try:
        return Path(f"/proc/{text.split()[0]}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


def check_fixture(desk: Desk) -> None:
    """What the contract takes for ended, for running, and for not its own."""
    ended_one = subprocess.Popen(["true"])
    os.waitid(os.P_PID, ended_one.pid, os.WEXITED | os.WNOWAIT)
    require(Path(f"/proc/{ended_one.pid}").exists(), "fixture: an unreaped process has no entry")
    desk.left.write_text(f"{ended_one.pid}\n")
    desk.nothing_left("of the fixture that ended", 0)

    running = subprocess.Popen(["sleep", "20"])
    desk.left.write_text(f"{running.pid}\n")
    try:
        desk.nothing_left("of the fixture that runs", 0)
    except SystemExit as refusal:
        require("outlived the command" in str(refusal), f"fixture: a running process is told as {refusal}")
    else:
        raise SystemExit("Compositor windows list contract: fixture: a running process counts as ended")
    require(not desk.running([running.pid], 0), "fixture: a process that outlived its command was not ended")

    # The child of another process stands for a number that was given away.
    parent = subprocess.Popen(["bash", "-c", "sleep 20 & echo $!; wait"], stdout=subprocess.PIPE, text=True)
    try:
        stranger = int(parent.stdout.readline())
        desk.left.write_text(f"{ended_one.pid} {stranger}\n")
        with mock.patch.object(os, "kill") as kill:
            desk.nothing_left("of the fixture whose number was given away", 0)
            desk.end([stranger])
        require(not kill.called, "fixture: a process that is not its own was signalled")
    finally:
        parent.kill()
        parent.wait()
        parent.stdout.close()
    # Its parent is dead. Were it not a child of this process now, whatever a
    # command leaves behind would count as ended.
    require(desk.running([stranger], 0) == [stranger], "fixture: a process left behind was not adopted")
    desk.end([stranger])

    # As soon as it is reaped, the number belongs to another running child.
    number = 41
    with (mock.patch.object(os, "kill") as kill,
          mock.patch.object(os, "waitpid", lambda pid, options: (0 if options & os.WNOHANG else pid, 0))):
        desk.end([number, number])
    require(kill.call_args_list == [mock.call(number, signal.SIGKILL)],
            f"fixture: a number written down twice was signalled {kill.call_count} times")


def adopt() -> None:
    """Make this process the parent of whatever its commands leave behind."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "set child subreaper")


def check_bound(desk: Desk) -> None:
    for number, omitted in ((200, 0), (203, 3)):
        desk.show([window(index, workspace={"id": index, "name": ""}) for index in range(1, number + 1)])
        answer = desk.listed(f"contract 5, {number} windows")
        require([row["workspace"] for row in answer["windows"]] == list(range(1, 201))
                and answer["omitted"] == omitted,
                f"contract 5: of {number} windows {len(answer['windows'])} are listed, {answer['omitted']} left out")
        require(len(desk.questions()) <= 200, "contract 5: the resolver is asked about windows left out")


def check_sway(desk: Desk) -> None:
    for arguments, backend, status in ((("windows-list",), "sway", 3), (("windows-list", "extra"), "sway", 2),
                                       (("windows-list", "extra"), "hyprland", 2)):
        result, _ = desk.run(*arguments, HYPERLAB_COMPOSITOR_BACKEND=backend)
        require(result.returncode == status and not result.stdout,
                f"contract 6: {arguments} under {backend} ended {result.returncode} with {result.stdout!r}")
        require(status != 3 or "not available" in result.stderr,
                f"contract 6: Sway is told as {result.stderr!r}")


def main() -> int:
    adopt()
    with tempfile.TemporaryDirectory(prefix="custosphera-windows-") as name:
        desk = Desk(Path(name))
        for check in (check_fixture, check_places, check_names, check_unproven, check_time, check_expiry, check_dead,
                      check_late, check_interrupted, check_bound, check_sway):
            check(desk)
    print("Compositor windows list contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
