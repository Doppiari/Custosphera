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
     missing; no Host answer is published on evidence a second old;
  4. a compositor that fails or does not answer gives an error and no list,
     within two seconds;
  5. the list has at most 200 windows with fixed fields on one line, and
     counts those it left out; the resolvers it started end with it;
  6. under Sway the list is not available.

The resolver is the real one, on a fixture process table and registry, for
what it proves, and a stand-in that answers in the real one's own shapes for
its timing and its failures.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import surface_provenance_contract as provenance
import yaml

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "roles/host_desktop_common/files/privatestack-compositor-adapter.sh"
RESOLVER = ROOT / "tools/surface_provenance.py"
BRIDGE = "/usr/local/bin/privatestack-surface-provenance"
ASKING = "ASKING_SECONDS = 0.9\n"

FIELDS = {"workspace", "x", "y", "width", "height", "state", "machine", "network", "reason", "age_ms"}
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
        log.write(json.dumps(message) + "\\n")
    answer = answers.get(str(message["surface"]["pid"]), answers["any"])
    time.sleep(answer.get("delay", 0))
    if answer.get("dies"):
        sys.exit(1)
    reply = {{"schema": 1, "request": message["request"], "status": "ok",
             "provenance": dict(answer.get("provenance") or {{}}, pid=message["surface"]["pid"])}}
    reply.update(answer.get("reply", {{}}))
    print(answer.get("raw") or json.dumps(reply), flush=True)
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
                        HYPERLAB_COMPOSITOR_BACKEND="hyprland", XDG_RUNTIME_DIR=str(scratch))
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

    def show(self, clients: list[dict] | bytes, answers: dict | None = None,
             monitors: list[dict] | None = None) -> None:
        raw = clients if isinstance(clients, bytes) else json.dumps(clients).encode()
        (self.scratch / "clients").write_bytes(raw)
        (self.scratch / "monitors").write_text(json.dumps(MONITORS if monitors is None else monitors))
        self.answers.write_text(json.dumps({"any": HOST, **(answers or {})}))
        self.log.write_text("")

    def run(self, *arguments: str, **env: str) -> tuple[subprocess.CompletedProcess[str], float]:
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
            require(row["age_ms"] is None or type(row["age_ms"]) is int and row["age_ms"] >= 0,
                    f"{what}: the age {row['age_ms']!r} is not one")
            require(row["state"] != "host" or row["age_ms"] is not None and row["age_ms"] < 1000,
                    f"{what}: Host is published on evidence {row['age_ms']} ms old")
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
    ], {"101": PANEL})
    answer = desk.listed("contract 1")
    require([place(row) for row in answer["windows"]] == [
        (1, 0.0, 0.5, 0.25, 0.5), (1, 1.0, 0.0, 0.0, 0.0), (-98, 0.0, 0.0, 0.5, 1.0),
        (1, None, None, None, None), (None, None, None, None, None)],
        f"contract 1: the places at the edges are {[place(row) for row in answer['windows']]}")
    require(answer["windows"][0]["state"] == "host", "contract 1: the platform's own panel is not Host")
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
        return json.dumps([{**row, "age_ms": 0} for row in rows])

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
    desk.program(desk.bridge, stand_in)
    desk.patient(False)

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
        "a reason that is a sentence": {"provenance": {**UNVERIFIED["provenance"], "transport_refusal": "Zq Zq"}},
        "another process": {"reply": {"provenance": {**host, "pid": 4242}}},
        "another question": {**HOST, "reply": {"request": 4242}},
        "another schema": {**HOST, "reply": {"schema": 2}},
        "a refusal": {"reply": {"status": "unavailable", "reason": "Zq", "provenance": None}},
        "no JSON": {"raw": "Zq"},
        "a number": {"raw": "7"},
        "nothing": {"dies": True},
    }
    for what, answer in broken.items():
        desk.show([window(1)], {"101": answer})
        row = desk.listed(f"contract 3, {what}")["windows"][0]
        require(told(row) == {"state": "unverified", **NOBODY, "reason": "resolver-unavailable"},
                f"contract 3: a resolver that answers {what} reads {row}")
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
    until = time.monotonic() + 2
    while any(Path(f"/proc/{pid}").exists() for pid in processes) and time.monotonic() < until:
        time.sleep(0.02)
    require(not any(Path(f"/proc/{pid}").exists() for pid in processes),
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


def check_dead(desk: Desk) -> None:
    desk.show([window(1)])
    whole = f'cat "{desk.scratch}/clients"; exit 1'
    twice = f'cat "{desk.scratch}/clients" "{desk.scratch}/clients"'
    for what, answers in {
            "that does not answer": {"clients": "sleep 20", "monitors": "sleep 20"},
            "that stops answering": {"monitors": "sleep 20"},
            "that ignores the signal to stop": {"clients": "trap '' TERM; sleep 20"},
            "that is gone": {"clients": "echo no socket; exit 1", "monitors": "exit 1"},
            "that fails after its answer": {"clients": whole},
            "whose second answer fails": {"monitors": f'cat "{desk.scratch}/monitors"; exit 1'},
            "that is cut short": {"clients": "echo '[{'"},
            "that answers no list": {"clients": "echo '{}'"},
            "that lists no window": {"clients": "echo '[7]'"},
            "that answers twice": {"clients": twice},
            "that fails after three answers": {"clients": f'{twice} "{desk.scratch}/clients"; exit 1'},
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
    desk.compositor()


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
    with tempfile.TemporaryDirectory(prefix="custosphera-windows-") as name:
        desk = Desk(Path(name))
        for check in (check_places, check_names, check_unproven, check_time, check_dead, check_bound, check_sway):
            check(desk)
    print("Compositor windows list contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
