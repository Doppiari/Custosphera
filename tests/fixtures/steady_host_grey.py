"""The accent service on a busy host: an unchanged window keeps its colour.

The real service loop, its painter thread and its resolver process run for a
while in real time, beside a third resolver that asks about the focused window
as the shell does. Only the compositor, the keyboard broker and /proc are
fixtures: four windows are on screen (a Host terminal, another one, a terminal
with an SSH session, and one the host cannot place) among 300 other processes,
while short programs start and end, elsewhere and in the focused terminal, as
on any host.

The focused window changes its title all the time, once a second and in quick
bursts, and the compositor reports each title twice, as Hyprland does. Nothing
about any window changes, so after the first colours nothing may be written:
neither a border nor the keyboard. Then an SSH session starts in the focused
Host terminal, and both must show its network within a second.

With the networks shown (the key pressed twice), every window wears its
answer; otherwise the focused one alone does, and the resolver process is
never asked about another window.

    python tests/fixtures/steady_host_grey.py SECONDS              every pass
    python tests/fixtures/steady_host_grey.py SECONDS host         one of them
    python tests/fixtures/steady_host_grey.py SECONDS host shown   networks shown

Each pass also prints how often each resolver was asked and what the service
used, so that two versions can be compared on the same host: with
HYPERLAB_STEADY_ACCENT and HYPERLAB_STEADY_RESOLVER naming the files to run
and HYPERLAB_STEADY_REPORT set, the figures are printed and nothing is required.
"""

from __future__ import annotations

import copy
import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import focus_provenance_accent_contract as accent_contract  # noqa: E402
import surface_provenance_contract as provenance  # noqa: E402

OTHER_PROCESSES = 300
# The resolver process answers its first question when it has started, which can
# withhold that window's grey until it is asked again three seconds later.
SETTLE_SECONDS = 5.0
# How the title of the focused window changes: the pause before each change.
TITLE_PAUSES = (1.0, 1.0, 1.0, 0.12, 0.12, 0.12, 0.12, 0.12, 0.4, 0.7)
WINDOWS = {"host": "0x7", "other host": "0x17", "network": "0x27", "unknown": "0x37"}
TERMINALS = {"host": provenance.PTS_A, "other host": provenance.PTS_B,
             "network": provenance.PTS_C, "unknown": provenance.PTS_D}
# What a resolver process needs to know of the fixture's host.
BOUND = ("DETECTED_EXECUTABLES", "TERMINAL_EXECUTABLES", "COMPOSITORS", "DESKTOP_SERVICES",
         "SYSTEM_OWNER")


def accent_path() -> Path:
    return Path(os.environ.get("HYPERLAB_STEADY_ACCENT") or accent_contract.TOOL)


def resolver_path() -> Path:
    return Path(os.environ.get("HYPERLAB_STEADY_RESOLVER") or provenance.RESOLVER)


def busy_host(tree: provenance.ProcTree) -> dict[str, dict]:
    """Four windows on a host with 300 other processes."""
    tree.busy_foot(7, provenance.PTS_A)
    tree.busy_foot(27, provenance.PTS_B)
    tree.terminal(47, 48, provenance.PTS_C)
    tree.ssh(49, 48, 48, "srv-tz-01", tty=provenance.PTS_C)
    # An unconnected datagram socket: what it reaches cannot be proven.
    tree.busy_foot(67, provenance.PTS_D)
    (tree.proc / "69/fd/90").symlink_to("socket:[777000]")
    (tree.proc / "69/net/udp").write_text(
        "header\n 1: 00000000:0000 00000000:0000 07 0 0 0 "
        f"{provenance.OWN_UID} 0 777000\n")
    tree.crowd(OTHER_PROCESSES)
    pids = dict(zip(WINDOWS.values(), (7, 27, 47, 67)))
    tree.bindings = {pid: [(window, True)] for window, pid in pids.items()}
    return {window: {"pid": pid, "app_id": "foot", "xwayland": False}
            for window, pid in pids.items()}


def come_and_go(tree: provenance.ProcTree, shell: int, tty: int, over: list,
                ended: list) -> None:
    """Programs that run for a moment, about ten a second, until it is over.

    Each appears and goes whole, as a process does. One in five runs in the
    focused terminal, and one elsewhere ends with it.
    """
    aside = copy.copy(tree)
    aside.proc = tree.temp / "short-lived"
    aside.proc.mkdir()
    pid = 40000
    while not over:
        pid += 1
        names = [str(pid)]
        aside.process(pid, 1, "python3", fds=("/dev/null", "pipe:[6000000]"))
        if pid % 5 == 0:
            names.append(str(pid + 10000))
            aside.process(pid + 10000, shell, "python3", session=shell, tty=tty)
        for entry in names:
            (aside.proc / entry).rename(tree.proc / entry)
        time.sleep(0.03)
        for entry in names:
            (tree.proc / entry).rename(aside.proc / entry)
        ended.extend(names)
        time.sleep(0.07)


def describe(tree: provenance.ProcTree) -> Path:
    """The fixture's host for a resolver in another process."""
    path = tree.temp / "host.json"
    path.write_text(json.dumps({
        "bound": {name: getattr(tree.resolver, name) for name in BOUND},
        "unix": {str(inode): row for inode, row in tree.unix_table.items()},
        "domains": str(tree.resolver.DOMAIN_PIDS), "repo": str(tree.repo),
        "proc": str(tree.proc), "runtime": str(tree.runtime)}))
    return path


def answers(path: Path) -> int:
    """A resolver process: one answer for each request line."""
    host = json.loads(path.read_text())
    resolver = accent_contract.load(resolver_path(), "steady_resolver")
    for name, value in host["bound"].items():
        setattr(resolver, name, tuple(value) if isinstance(value, list) else value)
    table = {int(inode): resolver.UnixSocket(*row) for inode, row in host["unix"].items()}
    resolver.unix_socket_table = lambda: dict(table)
    resolver.DOMAIN_PIDS = Path(host["domains"])
    for line in sys.stdin:
        print(json.dumps(resolver.stream_answer(
            repo=Path(host["repo"]), raw=line.rstrip("\n"), registry_path=None,
            proc_root=Path(host["proc"]))), flush=True)
    return 0


def processor_seconds(pid: int) -> float:
    """What a live process has used so far."""
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def service(seconds: float, focused: str, shown: bool = False) -> dict:
    """Run the service with one window focused; what it wrote and what it cost."""
    module = accent_contract.load(accent_path(), "steady_accent")
    colours = module.load_trust_map(accent_contract.MAP)
    window = WINDOWS[focused]
    began = time.monotonic()
    writes: list[tuple[float, str, str]] = []
    events: list[tuple[float, str, dict]] = []
    asked = {"focus loop": 0, "resolver process": 0, "shell": 0}
    # The windows the resolver process was asked about.
    proven: set[str] = set()
    used = {"resolver process": 0.0, "shell": 0.0}
    started: list[float] = []
    over: list[float] = []
    ended: list[int] = []
    keyboard = ["123456", "234567", "345678", "456789", "42"]

    with tempfile.TemporaryDirectory(prefix="hyperlab-steady-") as name:
        resolver = accent_contract.load(resolver_path(), "steady_focus_resolver")
        tree = provenance.ProcTree(Path(name), resolver)
        surfaces = busy_host(tree)
        host = describe(tree)
        config = tree.temp / "config/hyperlab"
        config.mkdir(parents=True)
        (config / "theme").write_text("trust-model")
        (config / "rgb-mode").write_text("focus-trust")
        palette = tree.temp / "palette"
        palette.mkdir()
        (palette / "trust-model").symlink_to(ROOT / "themes/trust-model/rendered")
        process = [sys.executable, "-B", str(Path(__file__).resolve()), "answers", str(host)]

        def note(kind: str, value: str) -> None:
            writes.append((time.monotonic() - began, kind, value))

        def command(argv):
            if argv[1] == "window-identities-json":
                return subprocess.CompletedProcess(argv, 0, json.dumps({"windows": [
                    {"window_id": w, "stable_id": w[2:]} for w in surfaces]}))
            time.sleep(0.01)  # The adapter and hyprctl.
            note(argv[2], argv[3] if argv[1] == "focus-accent-set" else "theme")
            return subprocess.CompletedProcess(argv, 0, "")

        def nitro(argv):
            time.sleep(0.02)  # The broker.
            if argv == ["status"]:
                return {"ok": True, "status": {"capabilities": {"per_zone": True},
                                              "runtime": {"per_zone": ",".join(keyboard)}}}
            keyboard[:] = [*argv[2:6], argv[1]]
            note("keyboard", argv[2])
            return {"ok": True}

        def resolve(_resolver, _repo, surface, _registry, evidence_deadline=None):
            asked["focus loop"] += 1
            return resolver.resolve(
                repo=tree.repo, surface={key: surface.get(key) for key in (
                    "pid", "app_id", "window_id", "xwayland")},
                registry={"version": 1, "entries": []}, proc_root=tree.proc,
                runtime_dir=tree.runtime, evidence_deadline=evidence_deadline)

        class Watch:
            """One adapter or hyperlabctl watcher."""

            def __init__(self, argv):
                read, write = os.pipe()
                self.stdout = os.fdopen(read, "rb", buffering=0)
                self.writer = os.fdopen(write, "wb", buffering=0)
                if argv[1] == "focused-window-watch":
                    self.report("0")
                    Thread(target=self.titles, daemon=True).start()
                if argv[1] == "windows-watch":
                    if shown:
                        # The service listens for the key by now: pressed twice,
                        # the networks stay shown.
                        Thread(target=self.press_twice, daemon=True).start()
                    self.writer.write(json.dumps({"windows": [
                        {**surface, "window_id": w, "stable_id": w[2:], "visible": True}
                        for w, surface in surfaces.items()]}).encode() + b"\n")

            @staticmethod
            def press_twice() -> None:
                # Two signals at once would be taken as one.
                os.kill(os.getpid(), signal.SIGUSR1)
                time.sleep(0.3)
                os.kill(os.getpid(), signal.SIGUSR1)

            def report(self, title: str) -> None:
                line = json.dumps({**surfaces[window], "window_id": window, "title": title})
                self.writer.write(line.encode() + b"\n")

            def titles(self) -> None:
                number = 0
                while not over:
                    time.sleep(TITLE_PAUSES[number % len(TITLE_PAUSES)])
                    number += 1
                    try:
                        self.report(str(number))
                        time.sleep(0.03)
                        self.report(str(number))
                    except (OSError, ValueError):
                        return

            def terminate(self):
                self.writer.close()

            def poll(self):
                return None

        replaced = {}
        if hasattr(module, "AnswerWorker"):
            class Worker(module.AnswerWorker):
                def __init__(self, repo, registry):
                    super().__init__(repo, registry)
                    self.argv = process

                def ask(self, surface):
                    asked["resolver process"] += 1
                    proven.add(surface.get("window_id"))
                    if self.process is not None:
                        used["resolver process"] = processor_seconds(self.process.pid)
                    return super().ask(surface)

            replaced["AnswerWorker"] = Worker

        def shell() -> None:
            """The bar's own resolver, about the focused window twice a second."""
            with subprocess.Popen(process, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True) as bar:
                while not over:
                    asked["shell"] += 1
                    try:
                        bar.stdin.write(json.dumps({"request": asked["shell"], "surface": {
                            **surfaces[window], "window_id": window}}) + "\n")
                        bar.stdin.flush()
                        bar.stdout.readline()
                        used["shell"] = processor_seconds(bar.pid)
                    except (OSError, ValueError):
                        return
                    time.sleep(0.5)
                bar.stdin.close()

        def conduct() -> None:
            time.sleep(SETTLE_SECONDS + seconds)
            if focused == "host":
                tree.ssh(11, 8, 8, "sid")
                started.append(time.monotonic() - began)
                end = time.monotonic() + 3.0
                dev = colours["dev"]
                while time.monotonic() < end and not (
                        keyboard[0] == dev and any(at > started[0] and who == window
                                                   and colour == "#" + dev
                                                   for at, who, colour in writes)):
                    time.sleep(0.01)
            over.append(time.monotonic() - began)
            os.kill(os.getpid(), signal.SIGTERM)

        with (patch.dict(os.environ, XDG_CONFIG_HOME=str(config.parent),
                         XDG_STATE_HOME=str(tree.temp / "state"),
                         XDG_RUNTIME_DIR=str(tree.runtime),
                         HYPERLAB_PALETTE_ROOT=str(palette),
                         HYPERLAB_COMPOSITOR_BACKEND="hyprland",
                         HYPRLAND_INSTANCE_SIGNATURE="fixture"),
              patch.multiple(module, spawn=Watch, run_command=command, nitro=nitro,
                             resolve_focus=resolve, **replaced,
                             emit=lambda event, payload: events.append(
                                 (time.monotonic() - began, event, payload)))):
            os.environ.pop("SWAYSOCK", None)
            Thread(target=shell, daemon=True).start()
            Thread(target=conduct, daemon=True).start()
            others = Thread(target=come_and_go, daemon=True, args=(
                tree, surfaces[window]["pid"] + 1, TERMINALS[focused], over, ended))
            others.start()
            before = resource.getrusage(resource.RUSAGE_SELF)
            code = module.run(ROOT)
            after = resource.getrusage(resource.RUSAGE_SELF)
            others.join()
    used["service"] = (after.ru_utime + after.ru_stime) - (before.ru_utime + before.ru_stime)
    return {"focused": focused, "shown": shown, "proven": sorted(proven), "code": code, "seconds": round(over[0], 1), "asked": asked,
            "started": started, "short programs": len(ended), "writes": [row for row in writes if row[0] <= over[0]],
            "events": [row for row in events if row[0] <= over[0]],
            "window": window, "colours": colours,
            "used": {what: round(value, 2) for what, value in used.items()}}


def require_steady(result: dict) -> None:
    focused, window, colours = result["focused"], result["window"], result["colours"]
    require = provenance.require
    require(result["code"] == 0, f"{focused}: the service ended with {result['code']}")
    require(result["short programs"] >= 5 * result["seconds"],
            f"{focused}: only {result['short programs']} short programs ran")
    expected = {WINDOWS["host"]: "#" + colours["host"], WINDOWS["other host"]: "#" + colours["host"],
                WINDOWS["network"]: "#" + colours["services"],
                WINDOWS["unknown"]: accent_contract.UNKNOWN_BORDER}
    if not result["shown"]:
        # The focused window alone, and no proof is asked for another.
        expected = {window: expected[window]}
        require(set(result["proven"]) <= {window},
                f"{focused}: with nothing shown, the resolver process was asked about "
                f"{result['proven']}")
    until = result["started"][0] if result["started"] else result["seconds"]
    worn: dict[str, str] = {}
    late = []
    for at, what, colour in result["writes"]:
        if at <= SETTLE_SECONDS:
            worn[what] = colour
        elif at <= until:
            late.append((round(at, 2), what, colour))
    identity = "host" if focused == "host" else "services"
    require(worn == {**expected, "keyboard": colours[identity]},
            f"{focused}: after {SETTLE_SECONDS} s the host shows {worn}")
    require(not late, f"with the {focused} window focused and unchanged, colours moved: "
            f"{late[:8]} ({len(late)} writes)")
    said = [(round(at, 2), event, payload) for at, event, payload in result["events"]
            if SETTLE_SECONDS < at <= until]
    require(not said, f"{focused}: the unchanged service reported {said[:8]}")
    # A title is no reason to ask: one question in half a second, whatever the
    # number of reports. A network is asked again after a new title, so that an
    # ended session shows at once.
    most = 2 * result["seconds"] + 4
    require(result["asked"]["focus loop"] <= most,
            f"{focused}: the focus loop asked {result['asked']['focus loop']} times in "
            f"{result['seconds']} s")
    if focused == "host":
        for what, colour in ((window, "#" + colours["dev"]), ("keyboard", colours["dev"])):
            painted = [at for at, who, shown in result["writes"]
                       if who == what and shown == colour and at >= until]
            require(painted and painted[0] - until <= 1.0,
                    f"{what} took the network "
                    f"{painted[0] - until if painted else 'never':} after SSH started")


def main(argv: list[str]) -> int:
    if argv[0] == "answers":
        return answers(Path(argv[1]))
    if len(argv) in (2, 3):
        result = service(float(argv[0]), argv[1], argv[2:] == ["shown"])
        if os.environ.get("HYPERLAB_STEADY_REPORT"):
            later = [row for row in result["writes"] if SETTLE_SECONDS < row[0] <= (
                result["started"] or [result["seconds"]])[0]]
            print(json.dumps({key: result[key] for key in (
                "focused", "seconds", "asked", "used")}
                | {"writes_while_unchanged": len(later)}))
            return 0
        require_steady(result)
        print(f"{' '.join(argv[1:])} window focused: no colour moved in {argv[0]} s; asked "
              f"{result['asked']}; seconds of processor time {result['used']}")
        return 0
    # Each pass is a service of its own, on a host of its own: all at once, or
    # one after the other where the nine processes would share few processors.
    together = len(os.sched_getaffinity(0)) >= 6
    running, codes = [], []
    for case in (["host", "shown"], ["network", "shown"], ["host"]):
        running.append(subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()),
                                         argv[0], *case]))
        if not together:
            codes.append(running[-1].wait(float(argv[0]) + 60))
    return max(codes or [process.wait(float(argv[0]) + 60) for process in running])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
