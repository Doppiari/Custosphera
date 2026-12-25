#!/usr/bin/env python3
"""Contract: the focus accent service runs the code that is in the checkout.

The service is started once per session from the checkout and lives as long
as the session. This contract runs the real service process against a fake
host (`tests/fixtures/focus_accent_host.py`) and replaces its source under
it:

  * a changed source that loads is taken without a new session: the same
    process runs it and it answers the next focus change;
  * the handover leaves nothing behind: the old process gives every border
    back, the receipts and the operator's saved keyboard colours survive,
    no child is left unwaited, and a keyboard colour that stands for the
    focused window goes before nobody watches the focus;
  * a source that loads and then fails leaves no border and no colour of the
    focus behind; only the host's own claim stays on the keyboard;
  * a stop that arrives during the handover is carried out: the cleanup is
    finished and the new file is not started;
  * the Show networks key, pressed at any moment of a handover, ends nothing;
  * a pulled service colours the focused window through the adapter that is
    installed until the next apply, and uses the new one once it is there;
  * a source that does not load, or that loads without reaching its entry
    point, keeps the running version and is named once in the journal;
  * the same bytes written again restart nothing, and the role installs the
    service with declarative tasks only, so an apply never restarts it.
"""

from __future__ import annotations

import argparse
import ast
import configparser
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/focus_accent.py"
HOST = ROOT / "tests/fixtures/focus_accent_host.py"
MAP = ROOT / "themes/trust-model/rendered/hyperlab-rgb-map.json"
PALETTE = ROOT / "themes/trust-model/rendered"
TASKS = ROOT / "roles/host_desktop_common/tasks/main.yml"
UNIT = ROOT / "roles/host_desktop_common/files/hyperlab-focus-accent.service"

# What the operator had on the keyboard: four zones and the brightness.
OPERATOR = ["111111", "222222", "333333", "444444", "70"]

HOST_WINDOW = {"resolved": True, "trust": "host", "surface_class": "host-native",
               "reason": "host-process-no-vm-access", "guest_metadata_authoritative": False}
UNCLAIMED = {"known": True, "claimed": False, "identity": None, "level": None, "class": "ok"}

# The bench's resolver: one fixed answer per window. What the real resolver
# answers is not this contract's subject.
RESOLVER = '''"""A resolver for the bench: one fixed answer per window."""
import json

NETWORKS = {"0xa": "dev", "0xb": "services"}


def _answer(surface):
    window = surface.get("window_id")
    if window in NETWORKS:
        return {"resolved": True, "trust": NETWORKS[window],
                "surface_class": "detected-guest", "reason": "bench",
                "guest_metadata_authoritative": False}
    if window == "0xd":
        return {"resolved": True, "trust": "host", "surface_class": "host-native",
                "reason": "host-process-no-vm-access",
                "guest_metadata_authoritative": False}
    return {"resolved": False, "trust": None, "surface_class": "unverified-window",
            "reason": "unregistered-window", "guest_metadata_authoritative": False}


def optional_registry(path):
    return None


def resolve(*, repo, surface, registry, proc_root, **_bound):
    return _answer(surface)


def stream_answer(*, repo, raw, registry_path, proc_root):
    request = json.loads(raw)
    return {"schema": 1, "status": "ok", "request": request["request"],
            "provenance": _answer(request["surface"])}
'''

# Appended to a source so that everything it says in the journal names it.
MARKER = '''_emit_as_started = emit


def emit(event, payload):
    _emit_as_started(event, {{**payload, "code": {marker!r}}})


'''

ENTRY = 'if __name__ == "__main__":'

# Put before the entry point: the file loads, and its service fails at once.
FAILING = '''def run(repo, handed_over=None):
    return 1


'''

# A stand-in for the service's file in the checks of the follower alone.
STAND_IN = '''import sys
import time

time.sleep({seconds})
if sys.argv[-1] == "validate":
    print("FOCUS_ACCENT=PASS")
# {note}
'''

# One that loads only once something beside it is repaired: the same bytes
# before and after, as a file that reads a broken trust map.
GATED = '''import pathlib
import sys

if sys.argv[-1] == "validate" and (pathlib.Path(__file__).parent / "ready").exists():
    print("FOCUS_ACCENT=PASS")
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"HyperLab focus accent self-update contract: {message}")


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bench_source(root: Path, marker: str = "") -> str:
    """The real source, reaching the bench's host instead of the installed one.

    Only the three executables it runs, how long it waits for a changed file
    and how long one press shows the networks differ from the file under
    test; `marker` makes one more version.
    """
    text = TOOL.read_text(encoding="utf-8")
    executables = {name: repr(str(root / "bin" / role)) for name, role in (
        ("ADAPTER", "adapter"), ("HYPERLABCTL", "hyperlabctl"), ("NITRO_CONTROL", "broker"))}
    # Whether this host is locked or dark while the checks run is none of
    # their business: the bench has its own locker and its own panels.
    session = {"LOCKERS": repr((str(root / "bin/locker"),)),
               "CONNECTORS": f"Path({str(root / 'drm')!r})",
               "CHECKOUT_POINTER": f"Path({str(root / 'checkout')!r})"}
    pace = {"CODE_SETTLE_SECONDS": "0.5", "CODE_RETRY_SECONDS": "1.0",
            "SHOW_NETWORKS_SECONDS": "3600.0"}
    replaced = {**executables, **session, **pace}
    lines = text.splitlines(keepends=True)
    found = set()
    for node in ast.parse(text).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.lineno == node.end_lineno):
            continue
        name = node.targets[0].id
        if name in replaced:
            require(name not in found, f"{name} is assigned twice")
            found.add(name)
            lines[node.lineno - 1] = f"{name} = {replaced[name]}\n"
    require(set(replaced) <= found,
            f"the service no longer names {sorted(set(replaced) - found)}")
    text = "".join(lines)
    # The bench never reaches the installed host, whatever the service gains.
    installed = [node.value for node in ast.walk(ast.parse(text))
                 if isinstance(node, ast.Constant) and isinstance(node.value, str)
                 and node.value.startswith(("/usr/local/", "/usr/bin/", "/usr/libexec/"))]
    require(not installed, f"the bench's service would run {installed}")
    if marker:
        require(text.count(ENTRY) == 1, "the service has no single entry point")
        text = text.replace(ENTRY, MARKER.format(marker=marker) + ENTRY)
    return text


class Bench:
    """One session: the real service process over the fake host."""

    def __init__(self, root: Path, *, windows: tuple[str, ...], focus: str,
                 rgb_mode: str = "focus-trust", shown: bool = True) -> None:
        self.root = root
        # Whether the session shows every window's network: only then does more
        # than the focused window wear a colour that a handover has to give back.
        self.shown = shown
        for name in ("bin", "config/hyperlab", "state/hyperlab", "run", "home",
                     "repo/tools", "repo/themes/trust-model/rendered", "palette"):
            (root / name).mkdir(parents=True)
        for name in ("config", "config/hyperlab", "state", "state/hyperlab", "run"):
            (root / name).chmod(0o700)  # Whatever the umask is.
        for role in ("adapter", "hyperlabctl", "broker"):
            shutil.copy(HOST, root / "bin" / role)
            (root / "bin" / role).chmod(0o755)
        self.repo = root / "repo"
        (self.repo / "tools/surface_provenance.py").write_text(RESOLVER, encoding="utf-8")
        shutil.copy(MAP, self.repo / "themes/trust-model/rendered/hyperlab-rgb-map.json")
        (root / "palette/trust-model").symlink_to(PALETTE, target_is_directory=True)
        (root / "config/hyperlab/theme").write_text("trust-model", encoding="utf-8")
        (root / "config/hyperlab/rgb-mode").write_text(rgb_mode, encoding="utf-8")
        (root / "keyboard.json").write_text(json.dumps(OPERATOR), encoding="utf-8")
        self.windows = windows
        self.put("windows.json", {"windows": [
            {"window_id": window, "stable_id": window[2:], "pid": 100 + index,
             "app_id": "bench", "visible": True, "xwayland": False}
            for index, window in enumerate(windows)]})
        self.focus(focus)
        self.point(self.repo)
        self.source = self.repo / "tools/focus_accent.py"
        self.started = self.write_source(bench_source(root))
        self.process: subprocess.Popen[bytes] | None = None

    def put(self, name: str, document: object) -> None:
        replacement = self.root / (name + ".new")
        replacement.write_text(json.dumps(document), encoding="utf-8")
        os.replace(replacement, self.root / name)

    def point(self, checkout: Path) -> None:
        """The checkout the host names, as the apply writes it."""
        replacement = self.root / "checkout.new"
        replacement.write_text(f"{checkout}\n", encoding="utf-8")
        os.replace(replacement, self.root / "checkout")

    def focus(self, window: str) -> None:
        """The compositor moves the focus; the adapter reports it."""
        self.put("focus.json", {"pid": 100 + self.windows.index(window), "app_id": "bench",
                                "window_id": window, "xwayland": False})

    def write_source(self, text: str) -> str:
        """Replace the file as a checkout does: a new one under the same name."""
        data = text.encode("utf-8")
        replacement = self.source.with_name("focus_accent.py.new")
        replacement.write_bytes(data)
        os.replace(replacement, self.source)
        return hashlib.sha256(data).hexdigest()

    def __enter__(self) -> "Bench":
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.root / "home"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "HYPERLAB_PALETTE_ROOT": str(self.root / "palette"),
            "HYPERLAB_COMPOSITOR_BACKEND": "hyprland",
            "HYPRLAND_INSTANCE_SIGNATURE": "contract-instance",
        }
        with open(self.root / "journal.log", "ab") as journal, \
                open(self.root / "stderr.log", "ab") as errors:
            # As the installed launcher starts it, the key ignored until the
            # service listens, in a session of its own so that nothing of the
            # bench outlives the check.
            self.process = subprocess.Popen(
                ["/usr/bin/bash", "-c", 'trap "" USR1; exec "$@"', "launcher",
                 sys.executable, "-I", "-B", str(self.source), "--repo", str(self.repo), "run"],
                stdin=subprocess.DEVNULL, stdout=journal, stderr=errors,
                env=environment, start_new_session=True)
        if self.shown:
            self.show_networks("start")
        return self

    def __exit__(self, *_exc: object) -> None:
        assert self.process is not None
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait()

    def press(self) -> None:
        """The Show networks key, as the installed command tells the service."""
        assert self.process is not None
        self.process.send_signal(signal.SIGUSR1)

    def listening(self, by: str) -> bool:
        """This version of the service has its own handler for the key."""
        assert self.process is not None
        try:
            status = Path(f"/proc/{self.process.pid}/status").read_text(encoding="utf-8")
        except OSError:
            return False
        caught = next(line.split()[1] for line in status.splitlines()
                      if line.startswith("SigCgt:"))
        # An exec clears what is caught: read first, it is this version's.
        return bool(int(caught, 16) >> (signal.SIGUSR1 - 1) & 1) and self.generation() == by

    def show_networks(self, by: str) -> None:
        """One press, which shows the networks for the rest of the check."""
        self.wait(lambda: self.listening(by), "the service never listened to the key")
        self.press()

    # ------------------------------------------------------------- readings

    def lines(self, name: str) -> list[dict]:
        try:
            text = (self.root / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        entries = []
        for line in text.splitlines(keepends=True):
            if line.endswith("\n"):  # A line still being written is not one yet.
                entries.append(json.loads(line))
        return entries

    def journal(self, event: str) -> list[dict]:
        return [line for line in self.lines("journal.log") if line.get("event") == event]

    def keyboard(self) -> list[str]:
        return json.loads((self.root / "keyboard.json").read_text(encoding="utf-8"))

    def keyboard_writes(self) -> list[dict]:
        return [entry for entry in self.lines("broker.log") if "zones" in entry]

    def borders(self) -> dict[str, tuple[str, str]]:
        """Per window, what it was last given and by which service."""
        last: dict[str, tuple[str, str]] = {}
        for entry in self.lines("adapter.log"):
            if "argv" not in entry:
                continue  # Refused: the border is as it was.
            verb, window, colour = entry["argv"][:3]
            last[window] = (colour if verb == "focus-accent-set" else "theme", entry["by"])
        return last

    def state(self, name: str) -> object:
        try:
            return json.loads((self.root / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def receipts(self) -> object:
        return self.state("run/hyperlab/focus-accent-state.json")

    def saved_colours(self) -> object:
        record = self.state("state/hyperlab/focus-accent/focus-accent-rgb.json")
        return record["zones"] if isinstance(record, dict) else None

    def generation(self) -> str:
        """Which source the process runs: as started, or the one handed over."""
        assert self.process is not None
        try:
            raw = Path(f"/proc/{self.process.pid}/cmdline").read_bytes()
        except OSError:
            return "gone"
        argv = [part.decode() for part in raw.split(b"\0")]
        if "--handed-over" in argv:
            return argv[argv.index("--handed-over") + 1]
        return "start"

    def children(self) -> dict[int, str]:
        """The service's children, each with its state (Z: nobody waited)."""
        assert self.process is not None
        found = {}
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                fields = (entry / "stat").read_text().rpartition(") ")[2].split()
            except OSError:
                continue
            if int(fields[1]) == self.process.pid:
                found[int(entry.name)] = fields[0]
        return found

    def diagnostics(self) -> str:
        tails = []
        for name in ("journal.log", "stderr.log"):
            try:
                tails.append(name + ": " + (self.root / name).read_text(errors="replace")[-1500:])
            except OSError:
                pass
        return "\n".join(tails)

    def wait(self, predicate, what: str, seconds: float = 20.0):
        assert self.process is not None
        end = time.monotonic() + seconds
        while True:
            value = predicate()
            if value:
                return value
            ended = self.process.poll()
            require(ended is None, f"{what}: the service ended with {ended}\n{self.diagnostics()}")
            require(time.monotonic() < end, f"{what}\n{self.diagnostics()}")
            time.sleep(0.02)

    def hold(self, seconds: float, what: str) -> None:
        """Let the service run on; it must stay the process it is."""
        assert self.process is not None
        generation = self.generation()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            require(self.process.poll() is None and self.generation() == generation,
                    f"{what}\n{self.diagnostics()}")
            time.sleep(0.05)

    def ended(self) -> int:
        """How the service ended, which it is about to do."""
        assert self.process is not None
        try:
            return self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            require(False, f"the service did not stop\n{self.diagnostics()}")
            raise

    def stop(self) -> int:
        assert self.process is not None
        self.process.send_signal(signal.SIGTERM)
        return self.ended()


def zones(colours: dict[str, str], identity: str) -> list[str]:
    return [colours[identity]] * 4 + OPERATOR[4:]


def painted(bench: Bench, colours: dict[str, str], by: str) -> bool:
    """Every window of the bench wears its own answer, written by this service."""
    borders = bench.borders()
    networks = {"0xa": "dev", "0xb": "services", "0xd": "host"}
    for window in bench.windows:
        colour, writer = borders.get(window, ("", ""))
        if writer != by or colour == "theme":
            return False
        if window in networks and colour != "#" + colours[networks[window]]:
            return False
    return True


def check_handover(colours: dict[str, str]) -> None:
    """A source that loads is taken by the same process, and nothing is lost."""
    with tempfile.TemporaryDirectory() as name, \
            Bench(Path(name).resolve(), windows=("0xa", "0xb", "0xc"), focus="0xa") as bench:
        bench.wait(lambda: painted(bench, colours, "start")
                   and bench.keyboard() == zones(colours, "dev"),
                   "the service did not present the bench as it started")
        receipts = bench.receipts()
        require(isinstance(receipts, dict)
                and receipts["receipts"] == {"0xa": "a", "0xb": "b", "0xc": "c"}
                and receipts["painted"] == ["0xa", "0xb", "0xc"],
                f"the bench's receipts are {receipts}")
        require(bench.saved_colours() == OPERATOR[:4],
                f"the operator's colours were saved as {bench.saved_colours()}")
        before = dict(bench.children())
        written = len(bench.lines("adapter.log"))
        pressed = len(bench.keyboard_writes())

        digest = bench.write_source(bench_source(bench.root, "second"))
        bench.wait(lambda: bench.generation() == digest,
                   "the service kept running the code it started with")
        require(bench.journal("code-update") == [
            {"event": "code-update", "source": digest[:12]}],
            f"the journal does not name the handover: {bench.journal('code-update')}")

        # No colour stays behind: the old process gave every border back
        # before it was gone, and the new one painted them again.
        bench.show_networks(digest)
        bench.wait(lambda: painted(bench, colours, digest),
                   "the new code did not paint the windows again")
        returned = {}
        for entry in bench.lines("adapter.log")[written:]:
            if entry["by"] == "start":
                returned[entry["argv"][1]] = entry["argv"][0]
        require(returned == dict.fromkeys(bench.windows, "focus-accent-clear"),
                f"the old process left borders to its successor: {returned}")
        require(bench.receipts() == receipts,
                f"the handover changed the receipts: {bench.receipts()}")
        # Nobody follows the focus meanwhile: its colour went first.
        handover = [entry for entry in bench.keyboard_writes()[pressed:]
                    if entry["by"] == "start"]
        require([entry["zones"] for entry in handover] == [OPERATOR[:4]],
                f"a network's colour stayed on the keyboard through the handover: {handover}")
        left = {pid: state for pid, state in bench.children().items() if pid in before}
        require(not left, f"children of the old process were left unwaited: {left}")

        # The next focus change is answered by the new code.
        bench.focus("0xb")
        bench.wait(lambda: bench.keyboard() == zones(colours, "services"),
                   "the new code did not follow the focus to another network")
        # The journal line follows the write it reports.
        bench.wait(lambda: bench.keyboard_writes()[-1]["by"] == digest
                   and {"event": "rgb", "identity": "services", "mode": "focus-trust",
                        "code": "second"} in bench.journal("rgb"),
                   "the focus change was not answered by the new code", 5.0)

        # The operator's saved colours are still the operator's.
        require(bench.saved_colours() == OPERATOR[:4],
                f"the handover saved {bench.saved_colours()} as the operator's colours")
        bench.focus("0xc")
        bench.wait(lambda: bench.keyboard() == OPERATOR,
                   "a window nobody registered did not get the operator's colours back")

        require(bench.stop() == 0, "the new code did not stop cleanly")
        require(all(colour == "theme" for colour, _ in bench.borders().values()),
                f"a stopped service left borders: {bench.borders()}")


def check_broken_source(colours: dict[str, str]) -> None:
    """A source that does not load keeps the running version, and says so."""
    with tempfile.TemporaryDirectory() as name, \
            Bench(Path(name).resolve(), windows=("0xa", "0xb"), focus="0xa") as bench:
        bench.wait(lambda: painted(bench, colours, "start")
                   and bench.keyboard() == zones(colours, "dev"),
                   "the service did not present the bench as it started")
        good = bench_source(bench.root)
        refused = []
        for case, text in (
            ("does not parse", "def broken(:\n"),
            # Half a file can be a whole program that never reaches main().
            ("ends before its entry point", good[:good.index("\ndef main() -> int:")]),
        ):
            refused.append(bench.write_source(text))
            bench.wait(lambda: len(bench.journal("code-update-refused")) == len(refused),
                       f"a source that {case} was not refused in the journal")
        require(bench.journal("code-update-refused") == [
            {"event": "code-update-refused", "reason": "new-source-does-not-load",
             "source": digest[:12]} for digest in refused],
            f"the journal says {bench.journal('code-update-refused')}")

        # The file is looked at again and again; the journal says it once.
        bench.hold(3.5, "a source that does not load replaced the running one")
        require(len(bench.journal("code-update-refused")) == len(refused)
                and not bench.journal("code-update"),
                f"the refusal is repeated: {bench.journal('code-update-refused')}")

        # The running version goes on answering.
        bench.focus("0xb")
        bench.wait(lambda: bench.keyboard() == zones(colours, "services"),
                   "the running version stopped following the focus")
        require(bench.keyboard_writes()[-1]["by"] == "start"
                and painted(bench, colours, "start"),
                "the running version is not the one that was started")

        # A refusal is not final: the next source that loads is taken.
        digest = bench.write_source(bench_source(bench.root, "third"))
        bench.wait(lambda: bench.generation() == digest,
                   "a good source after a broken one was not taken")
        bench.focus("0xa")
        bench.wait(lambda: bench.keyboard() == zones(colours, "dev")
                   and bench.keyboard_writes()[-1]["by"] == digest,
                   "the source taken after a broken one does not follow the focus")
        require(bench.stop() == 0, "the service did not stop cleanly")


def check_checkout_moved(colours: dict[str, str]) -> None:
    """A file in a checkout the host no longer names is not run."""
    with tempfile.TemporaryDirectory() as name, \
            Bench(Path(name).resolve(), windows=("0xa", "0xb"), focus="0xa") as bench:
        bench.wait(lambda: painted(bench, colours, "start")
                   and bench.keyboard() == zones(colours, "dev"),
                   "the service did not present the bench as it started")
        # The apply moved the host to another checkout; this one still changes.
        bench.point(bench.root / "elsewhere")
        digest = bench.write_source(bench_source(bench.root, "second"))
        bench.wait(lambda: bench.journal("code-update-refused"),
                   "a file in a checkout the host no longer names was not refused")
        # Looked at again past its retry period, and still said once.
        bench.hold(3.0, "a file in a checkout the host no longer names was run")
        require(bench.journal("code-update-refused") == [
            {"event": "code-update-refused", "reason": "checkout-not-named",
             "source": digest[:12]}] and not bench.journal("code-update"),
            f"the journal says {bench.journal('code-update-refused')}")
        bench.focus("0xb")
        bench.wait(lambda: bench.keyboard() == zones(colours, "services")
                   and bench.keyboard_writes()[-1]["by"] == "start",
                   "the running version stopped following the focus")
        # Named again, the same file is taken at its next retry.
        bench.point(bench.repo)
        bench.wait(lambda: bench.generation() == digest,
                   "a refused file was not taken once the host named its checkout again")
        require(bench.journal("code-update") == [
            {"event": "code-update", "source": digest[:12]}],
            f"the journal does not name the handover: {bench.journal('code-update')}")
        bench.show_networks(digest)
        bench.wait(lambda: painted(bench, colours, digest),
                   "the file taken after the pointer came back did not paint the windows")
        require(bench.stop() == 0, "the service did not stop cleanly")


def check_unchanged_source(colours: dict[str, str]) -> None:
    """The same bytes written again, as a checkout does, restart nothing."""
    with tempfile.TemporaryDirectory() as name, \
            Bench(Path(name).resolve(), windows=("0xa", "0xb"), focus="0xa") as bench:
        bench.wait(lambda: painted(bench, colours, "start")
                   and bench.keyboard() == zones(colours, "dev"),
                   "the service did not present the bench as it started")
        written = bench.lines("adapter.log")
        identity = bench.source.stat()
        require(bench.write_source(bench.source.read_text(encoding="utf-8")) == bench.started,
                "the bench did not write the same bytes")
        rewritten = bench.source.stat()
        require((identity.st_ino, identity.st_mtime_ns)
                != (rewritten.st_ino, rewritten.st_mtime_ns),
                "the bench did not write the file again")
        bench.hold(4.0, "an unchanged source restarted the service")
        require(not bench.journal("code-update") and not bench.journal("code-update-refused")
                and bench.lines("adapter.log") == written,
                f"an unchanged source was acted on: {bench.lines('journal.log')[-5:]}")
        require(bench.stop() == 0, "the service did not stop cleanly")


def check_host_grey_released(colours: dict[str, str]) -> None:
    """Nobody follows the focus during a handover: a grey that stands for it goes first."""
    with tempfile.TemporaryDirectory() as name, \
            Bench(Path(name).resolve(), windows=("0xc", "0xd"), focus="0xd") as bench:
        bench.wait(lambda: painted(bench, colours, "start")
                   and bench.keyboard() == zones(colours, "host"),
                   "a Host window did not turn the keyboard Host grey")
        written = len(bench.keyboard_writes())
        digest = bench.write_source(bench_source(bench.root, "second"))
        bench.wait(lambda: bench.generation() == digest,
                   "the service kept running the code it started with")
        bench.wait(lambda: bench.keyboard() == zones(colours, "host")
                   and bench.keyboard_writes()[-1]["by"] == digest,
                   "the new code did not prove the Host window again")
        handover = bench.keyboard_writes()[written:]
        require([entry["zones"] for entry in handover if entry["by"] == "start"]
                == [OPERATOR[:4]] and handover[0]["by"] == "start",
                f"Host grey stayed on the keyboard through the handover: {handover}")
        require(bench.saved_colours() == OPERATOR[:4],
                f"the new code saved {bench.saved_colours()} as the operator's colours")
        bench.focus("0xc")
        bench.wait(lambda: bench.keyboard() == OPERATOR,
                   "the operator's colours did not come back after the handover")
        require(bench.stop() == 0, "the service did not stop cleanly")


def check_failing_source(colours: dict[str, str]) -> None:
    """A source that loads and then fails leaves no colour that follows the focus."""
    for mode, shown, kept, saved in (
        ("focus-trust", "dev", OPERATOR, None),
        # The host's own claim speaks for no window: it stays, and so does
        # the record of what the operator had.
        ("system-trust", "host", zones(colours, "host"), OPERATOR[:4]),
    ):
        with tempfile.TemporaryDirectory() as name, \
                Bench(Path(name).resolve(), windows=("0xa", "0xb"), focus="0xa",
                      rgb_mode=mode) as bench:
            presented = zones(colours, shown)
            bench.wait(lambda bench=bench, presented=presented: (
                           painted(bench, colours, "start") and bench.keyboard() == presented),
                       f"{mode}: the service did not present the bench as it started")
            text = bench_source(bench.root)
            digest = bench.write_source(text.replace(ENTRY, FAILING + ENTRY))
            code = bench.ended()
            require(code == 1 and bench.journal("code-update") == [
                {"event": "code-update", "source": digest[:12]}],
                f"{mode}: the failing file was not run: {code}\n{bench.diagnostics()}")
            require(all(colour == "theme" for colour, _ in bench.borders().values()),
                    f"{mode}: a file that fails left borders: {bench.borders()}")
            require(bench.keyboard() == kept,
                    f"{mode}: a file that fails left the keyboard on {bench.keyboard()}")
            require(bench.saved_colours() == saved,
                    f"{mode}: the operator's colours are recorded as {bench.saved_colours()}")


def check_stop_during_handover(colours: dict[str, str]) -> None:
    """A stop that arrives during the handover is carried out, cleanup included."""
    windows = ("0xa", "0xb", "0xc", "0xd", "0xe", "0xf")
    for moment in ("once it is announced", "while the borders are given back"):
        with tempfile.TemporaryDirectory() as name, \
                Bench(Path(name).resolve(), windows=windows, focus="0xa") as bench:
            bench.wait(lambda: painted(bench, colours, "start")
                       and bench.keyboard() == zones(colours, "dev"),
                       "the service did not present the bench as it started")
            # The compositor takes its time with the first border given back,
            # so the stop arrives before the others are, however fast this is.
            hold = bench.root / "hold-clear"
            hold.touch()
            bench.write_source(bench_source(bench.root, "second"))
            bench.wait(lambda: bench.journal("code-update"), "the handover did not begin")
            if moment == "while the borders are given back":
                bench.wait(lambda: any(colour == "theme"
                                       for colour, _ in bench.borders().values()),
                           "the handover gave no border back")
            assert bench.process is not None
            bench.process.send_signal(signal.SIGTERM)
            time.sleep(0.3)
            hold.unlink()
            code = bench.ended()
            require(code == 0, f"a stop {moment} ended the service with {code}\n"
                               f"{bench.diagnostics()}")
            require(bench.borders() == dict.fromkeys(windows, ("theme", "start")),
                    f"a stop {moment} left borders: {bench.borders()}")
            require(bench.keyboard() == OPERATOR,
                    f"a stop {moment} left the keyboard on {bench.keyboard()}")


def check_key_during_handover(colours: dict[str, str]) -> None:
    """The Show networks key ends nothing, at whatever moment of a handover."""
    with tempfile.TemporaryDirectory() as name, \
            Bench(Path(name).resolve(), windows=("0xa", "0xb"), focus="0xa",
                  shown=False) as bench:
        bench.wait(lambda: bench.borders().get("0xa") == ("#" + colours["dev"], "start")
                   and bench.keyboard() == zones(colours, "dev"),
                   "the service did not colour the focused window")
        digest = bench.write_source(bench_source(bench.root, "second"))

        def taken() -> bool:
            # From before the handover until the new code has its own handler.
            bench.press()
            return bench.listening(digest)

        bench.wait(taken, "the key pressed during a handover")
        bench.wait(lambda: bench.borders().get("0xa") == ("#" + colours["dev"], digest)
                   and bench.keyboard() == zones(colours, "dev"),
                   "after a handover with the key pressed the focused window has no colour")
        require(bench.journal("code-update") == [
            {"event": "code-update", "source": digest[:12]}],
            f"the journal does not name one handover: {bench.journal('code-update')}")
        require(bench.stop() == 0, "the service did not stop cleanly")


def check_installed_adapter(colours: dict[str, str]) -> None:
    """Between a pull and its apply the adapter is the one from before."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name).resolve()
        bench = Bench(root, windows=("0xa", "0xb"), focus="0xa", shown=False)
        (root / "one-tone").touch()
        with bench:
            for focused, network, other in (("0xa", "dev", None), ("0xb", "services", "0xa"),
                                            ("0xa", "dev", "0xb")):
                bench.focus(focused)
                bench.wait(lambda focused=focused, network=network, other=other: (
                               bench.borders().get(focused) == ("#" + colours[network], "start")
                               and (other is None or bench.borders()[other][0] == "theme")),
                           f"through the adapter from before, {focused} is focused and the "
                           "windows do not wear its colour alone")
            refused = [entry for entry in bench.lines("adapter.log") if "refused" in entry]
            require(len(refused) == 1, f"the adapter from before was asked again: {refused}")

            # The apply installs the new adapter under the same name.
            (root / "one-tone").unlink()
            replacement = root / "bin/adapter.new"
            shutil.copy(HOST, replacement)
            replacement.chmod(0o755)
            os.replace(replacement, root / "bin/adapter")

            def two_tones() -> bool:
                last = [entry["argv"] for entry in bench.lines("adapter.log")
                        if entry.get("argv", [""] * 2)[1] == "0xa"][-1]
                return last[0] == "focus-accent-set" and len(last) == 5

            bench.wait(two_tones, "the new adapter is not used after the apply")
            require(bench.stop() == 0, "the service did not stop cleanly")
            require(all(colour == "theme" for colour, _ in bench.borders().values()),
                    f"a stopped service left borders: {bench.borders()}")


def stand_in(path: Path, note: str, seconds: float = 0.0) -> str:
    data = STAND_IN.format(seconds=seconds, note=note).encode("utf-8")
    replacement = path.with_name(path.name + ".new")
    replacement.write_bytes(data)
    os.replace(replacement, path)
    return hashlib.sha256(data).hexdigest()


def until(follower, seconds: float = 10.0) -> str:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        digest = follower.poll()
        if digest is not None:
            return digest
        time.sleep(0.01)
    raise SystemExit("HyperLab focus accent self-update contract: a changed file was never taken")


def check_follower(accent) -> None:
    """The follower alone: when a changed file counts, and as what."""
    require(accent.CODE_SETTLE_SECONDS == 2.0 and accent.CODE_RETRY_SECONDS == 60.0
            and accent.CODE_CHECK_POLL_SECONDS <= 0.1,
            "the service's pace for its own file changed")
    with tempfile.TemporaryDirectory() as name:
        root = Path(name).resolve()
        path = root / "service.py"
        first = stand_in(path, "first")
        pointer = root / "pointer"
        pointer.write_text(f"{root}\n", encoding="utf-8")

        # What a process runs after a handover is known only when the file
        # still reads as the one that was checked for it.
        # The next process is started as the launcher starts this one.
        require(accent.OwnCode(path, root).argv(first) == [
            sys.executable, "-I", "-B", str(path), "--repo", str(root),
            "run", "--handed-over", first],
            f"the handover starts {accent.OwnCode(path, root).argv(first)}")
        require(accent.OwnCode(path, root).loaded == first
                and accent.OwnCode(path, root, first).loaded == first
                and accent.OwnCode(path, root, "0" * 64).loaded is None,
                "a file that changed during the handover counts as the one running")

        said: list[tuple[str, dict]] = []
        with patch.object(accent, "CODE_SETTLE_SECONDS", 0.4), \
                patch.object(accent, "CHECKOUT_POINTER", pointer), \
                patch.object(accent, "emit", lambda event, payload: said.append((event, payload))):
            # Nothing is loaded: the file as it is, once settled, is taken.
            follower = accent.OwnCode(path, root, "0" * 64)
            require(follower.poll() is None and follower.check is None
                    and 0.0 < follower.wait_seconds() <= 0.4,
                    "a file was taken before it had settled")
            require(until(follower) == first, "an unknown running version kept running")

            # A file that changes again is not looked at until it stays the same.
            follower = accent.OwnCode(path, root)
            stand_in(path, "second")
            changed = time.monotonic()
            require(follower.poll() is None, "a changed file was taken at once")
            time.sleep(0.25)
            third = stand_in(path, "third")
            again = time.monotonic()
            while time.monotonic() - again < 0.3:
                require(follower.poll() is None and follower.check is None,
                        "a file still being written was checked")
                time.sleep(0.01)
            require(time.monotonic() - changed > 0.4, "the bench is faster than its own clock")
            require(until(follower) == third, "the settled file is not the one taken")
            require(follower.check is None and follower.wait_seconds() == accent.TICK_SECONDS,
                    "a finished check is still waited for")

            # A file that changes while it is checked is not the one checked,
            # even when its date and size read the same.
            follower = accent.OwnCode(path, root)
            stand_in(path, "slow-1", seconds=0.5)
            started = time.monotonic()
            while follower.check is None:
                require(follower.poll() is None and time.monotonic() - started < 10,
                        "a settled file was never checked")
                time.sleep(0.01)
            require(follower.wait_seconds() <= accent.CODE_CHECK_POLL_SECONDS,
                    "the loop sleeps through a running check")
            identity = follower.identity
            final = stand_in(path, "slow-2", seconds=0.0)
            with patch.object(follower, "file_identity", return_value=identity):
                end = time.monotonic() + 10
                while follower.check is not None and time.monotonic() < end:
                    require(follower.poll() is None,
                            "a file that changed during its check was taken")
                    time.sleep(0.01)
            require(until(follower) == final, "the file as it was left is not the one taken")
            require(not said, f"a file that loads was refused: {said}")

            # A check that does not end is a refusal, said once, and tried again.
            with patch.object(accent, "COMMAND_TIMEOUT_SECONDS", 0.3), \
                    patch.object(accent, "CODE_RETRY_SECONDS", 0.3):
                follower = accent.OwnCode(path, root)
                hung = stand_in(path, "hung", seconds=30.0)
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    require(follower.poll() is None, "a check that never ended was accepted")
                    time.sleep(0.01)
                follower.stop_check()
            require(said == [("code-update-refused", {
                "reason": "new-source-does-not-load", "source": hung[:12]})],
                f"a check that never ended was reported as {said}")

            # A refusal is not final for the same bytes: what the file reads
            # can be repaired without the file changing.
            said.clear()
            with patch.object(accent, "CODE_RETRY_SECONDS", 0.5):
                follower = accent.OwnCode(path, root)
                data = GATED.encode("utf-8")
                path.with_name("service.py.new").write_bytes(data)
                os.replace(path.with_name("service.py.new"), path)
                gated = hashlib.sha256(data).hexdigest()
                refusals = (lambda: [entry for entry in said if entry[0] == "code-update-refused"])
                end = time.monotonic() + 10
                while not refusals():
                    require(follower.poll() is None and time.monotonic() < end,
                            "a file that does not load was not refused")
                    time.sleep(0.01)
                # Repaired while the host names another checkout: refused
                # again, for that reason, at the next retry.
                pointer.write_text(f"{root / 'elsewhere'}\n", encoding="utf-8")
                (root / "ready").touch()
                end = time.monotonic() + 5
                while len(refusals()) < 2:
                    require(follower.poll() is None and time.monotonic() < end,
                            "a refused file was not refused for its new reason past its retry period")
                    time.sleep(0.01)
                # Named again: the same bytes are taken at the next retry.
                pointer.write_text(f"{root}\n", encoding="utf-8")
                taken = None
                end = time.monotonic() + 5
                while taken is None and time.monotonic() < end:
                    taken = follower.poll()
                    time.sleep(0.01)
                require(taken == gated, "a refused file was not taken once its checkout was named")
                require(said == [("code-update-refused", {"reason": reason, "source": gated[:12]})
                                 for reason in ("new-source-does-not-load", "checkout-not-named")],
                        f"the journal does not give each refusal once: {said}")

                # Missing, or naming this checkout after another first line,
                # the pointer refuses the file too.
                for case, text in (("is missing", None), ("names it only after a first line",
                                                         f"/\n{root}\n")):
                    said.clear()
                    if text is None:
                        pointer.unlink()
                    else:
                        pointer.write_text(text, encoding="utf-8")
                    follower = accent.OwnCode(path, root, "0" * 64)
                    end = time.monotonic() + 10
                    while not said:
                        require(follower.poll() is None and time.monotonic() < end,
                                f"a file was run while the checkout pointer {case}")
                        time.sleep(0.01)
                    require(said == [("code-update-refused", {
                        "reason": "checkout-not-named", "source": gated[:12]})],
                        f"while the checkout pointer {case} the journal says {said}")
                    follower.stop_check()
                pointer.write_text(f"{root}\n", encoding="utf-8")


def check_release(accent, colours: dict[str, str]) -> None:
    """A colour that stands for the focus goes, within a bound, and only such a one."""
    for mode in ("focus-trust", "system-trust"):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            for directory in ("config", "state", "run"):
                (root / directory).mkdir(mode=0o700)
                (root / directory).chmod(0o700)
            (root / "config/theme").write_text("trust-model", encoding="utf-8")
            (root / "config/rgb-mode").write_text(mode, encoding="utf-8")
            keyboard = list(OPERATOR)
            refusals = [0]

            def broker(argv, keyboard=keyboard, refusals=refusals):
                if argv == ["status"]:
                    return {"ok": True, "status": {"capabilities": {"per_zone": True},
                                                  "runtime": {"per_zone": ",".join(keyboard)}}}
                if refusals[0] > 0:
                    refusals[0] -= 1
                    return {"ok": False, "error": "rate limit"}
                keyboard[:] = [*argv[2:6], argv[1]]
                return {"ok": True}

            def command(argv):
                if argv[1] == "window-identities-json":
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"windows": [
                        {"window_id": "0xd", "stable_id": "d"}]}))
                return subprocess.CompletedProcess(argv, 0, "")

            # Whether this host is locked or dark while the checks run is none
            # of their business.
            with patch.object(accent.Covered, "now", lambda _self: False), \
                    patch.object(accent, "nitro", broker), \
                    patch.object(accent, "run_command", command), \
                    patch.object(accent, "emit", lambda _event, _payload: None), \
                    patch.object(accent, "resolve_focus", return_value=dict(HOST_WINDOW)):
                actuator = accent.Actuator(ROOT, root / "config", root / "run/hyperlab/registry.json",
                                           root / "state")
                try:
                    actuator.read_settings()
                    actuator.on_trust(json.dumps(UNCLAIMED))

                    def grey(actuator=actuator, keyboard=keyboard, mode=mode) -> None:
                        actuator.on_focus(json.dumps(
                            {"pid": 7, "app_id": "bench", "window_id": "0xd"}))
                        actuator.apply()
                        require(keyboard == zones(colours, "host"),
                                f"{mode}: the bench's keyboard is not Host grey: {keyboard}")

                    grey()
                    if mode == "system-trust":
                        # That grey is the host's own claim, whatever has focus.
                        actuator.release_focus_colour()
                        require(keyboard == zones(colours, "host"),
                                "the host's own claim was taken off the keyboard")
                        continue
                    # The broker refuses a write that follows another too soon.
                    refusals[0] = 2
                    actuator.release_focus_colour()
                    require(keyboard == OPERATOR and actuator.state.baseline is None,
                            f"the grey was not released past a busy broker: {keyboard}")
                    # One that never answers delays the handover by a second at
                    # most, and the ownership stays journalled for the successor.
                    grey()
                    refusals[0] = 10 ** 6
                    started = time.monotonic()
                    actuator.release_focus_colour()
                    require(time.monotonic() - started < 2.0
                            and actuator.state.baseline == OPERATOR[:4],
                            "a broker that never answers holds the handover up")
                    refusals[0] = 0
                finally:
                    actuator.shutdown()


def tasks_of(document: object) -> list[dict]:
    found = []
    for task in document if isinstance(document, list) else []:
        found.append(task)
        for nested in ("block", "rescue", "always"):
            found.extend(tasks_of(task.get(nested)))
    return found


def check_deployment(accent) -> None:
    """The apply installs files and restarts nothing: a second one reports no change."""
    # Checking a variable, copying a file and making a link run nothing.
    declarative = {"ansible.builtin.assert", "ansible.builtin.copy", "ansible.builtin.file"}
    naming = []
    for task in tasks_of(yaml.safe_load(TASKS.read_text(encoding="utf-8"))):
        if "focus-accent" not in json.dumps(task):
            continue
        naming.append(task["name"])
        # The prediction names every file the shell runs and only reads them
        # (ADR 0074, tests/shell_code_plan_contract.py): this one shape, whole.
        if set(task) == {"name", "tags", "shell_code_plan", "register"}:
            continue
        modules = set(task) & {key for key in task if "." in key}
        require(modules and modules <= declarative,
                f"the apply acts on the accent service in '{task['name']}': {sorted(modules)}")
    require(len(naming) >= 4, f"the role no longer installs the accent service: {naming}")

    # A handover that cannot start the new file ends the process with a
    # failure, and this policy starts the launcher again.
    unit = configparser.ConfigParser(strict=True, interpolation=None)
    unit.optionxform = str  # type: ignore[assignment]
    unit.read_string(UNIT.read_text(encoding="utf-8"))
    require(unit["Service"]["Restart"] == "on-failure"
            and unit["Service"]["ExecStart"] == "/usr/local/bin/privatestack-focus-accent run",
            "the accent unit no longer restarts its launcher after a failure")

    # The check of a new file is the same command an older service runs.
    result = subprocess.run([sys.executable, "-I", "-B", str(TOOL), "validate"],
                            capture_output=True, text=True, check=False, timeout=60)
    require(result.returncode == 0 and "FOCUS_ACCENT=PASS" in result.stdout.split(),
            f"validate no longer answers what a running service waits for: {result.stdout}")
    # What a handover says to the next process is a digest or a refusal. The
    # service itself is never started here: this is the file under test,
    # which reaches the installed host.
    for digest in ("", "0" * 63, "0" * 63 + "g", "0" * 64):
        with patch.object(sys, "argv", [str(TOOL), "run", "--handed-over", digest]), \
                patch.object(accent, "run", return_value=0) as started, \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                code = accent.main()
            except SystemExit as refusal:
                code = refusal.code
        if digest == "0" * 64:
            require(code == 0 and started.call_args == ((ROOT, digest),),
                    f"a handed-over digest did not reach the service: {started.call_args}")
        else:
            require(code == 2 and not started.called, f"run accepted --handed-over {digest!r}")
    try:
        accent.checked_digest("0" * 63)
        require(False, "a short digest was accepted")
    except argparse.ArgumentTypeError:
        pass


def main() -> int:
    colours = {identity: entry["zones"][0] for identity, entry in json.loads(
        MAP.read_text(encoding="utf-8"))["identities"].items()}
    check_handover(colours)
    check_broken_source(colours)
    check_checkout_moved(colours)
    check_unchanged_source(colours)
    check_host_grey_released(colours)
    check_failing_source(colours)
    check_stop_during_handover(colours)
    check_key_during_handover(colours)
    check_installed_adapter(colours)
    accent = load(TOOL, "focus_accent_self_update_contract_tool")
    check_follower(accent)
    with tempfile.TemporaryDirectory() as name:
        (Path(name) / "trust-model").symlink_to(PALETTE, target_is_directory=True)
        with patch.dict(os.environ, HYPERLAB_PALETTE_ROOT=name,
                        HYPERLAB_COMPOSITOR_BACKEND="hyprland",
                        HYPRLAND_INSTANCE_SIGNATURE="contract-instance"):
            check_release(accent, colours)
    check_deployment(accent)
    print("HyperLab focus accent self-update contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
