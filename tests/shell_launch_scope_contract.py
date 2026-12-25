#!/usr/bin/env python3
"""Applications and Machine connections opened from the shell outlive it
(ADR 0075).

A shell refresh restarts `hyperlab-quickshell.service`, and systemd ends
every process in that unit's control group. Anything the shell starts for
the operator therefore runs in a transient user scope of its own:

  * an application from the launcher: `hyperlab-app-<id>-<token>.scope`;
  * a console, SSH or Looking Glass connection:
    `hyperlab-conn-<machine>-<verb>-<token>.scope`, whose name alone gives
    back the Machine and the verb, so a restarted shell can list it.

Checked here, with nothing started outside a temporary directory and no
systemd or libvirt call:

  1. the real bridges' argument vectors: the reviewed scope form, a unit
     name that round-trips, every value a single argument, no expansion;
  2. the connection listing a restarted shell reads, and its refusals;
  3. a stand-in client that keeps running, with its output in a private
     log, after the process that held its pipes is killed;
  4. the refresh rule: a connection in its scope is not a shell child, the
     same process inside the shell's control group is still refused;
  5. the shell's own bookkeeping, run offscreen: a restarted shell adopts
     the listed connections whose verb and Machine their unit encodes,
     refuses duplicates and records each connection accepted once and its
     closure once.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "roles/host_desktop_common/files"
QML = FILES / "quickshell/hyperlab"
CLI = ROOT / "tools/hyperlabctl"
REFRESH = ROOT / "roles/host_desktop_common/handlers/refresh.py"

SCOPE_FORM = ("/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect",
              "--expand-environment=no")
# systemd accepts these characters in a unit name, at most 255 of them.
UNIT_CHARACTERS = re.compile(r"^[A-Za-z0-9:_.\\-]{1,255}$")
APP_UNIT = re.compile(r"^hyperlab-app-foot-[0-9a-f]{8}\.scope$")
# Names a libvirt domain may carry that a shell, systemd or a parser could
# misread: expansion, spaces, separators, escapes, case and non-ASCII.
HOSTILE_NAMES = ("sid", "dev-01", "x-ssh", "a-looking-glass", "Win 11", "$HOME", "${HOME}",
                 "%h", "a_b", "a\\x2d", "ça", "--help", "-x", "a" * 150)


class ExecObserved(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Shell launch scope contract: {message}")


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scope_parts(argv: list[str] | tuple[str, ...]) -> tuple[str, str, list[str]]:
    """Split a scope argv into its unit, description and command."""
    argv = list(argv)
    require(tuple(argv[:len(SCOPE_FORM)]) == SCOPE_FORM,
            f"not the reviewed systemd-run scope form: {argv[:len(SCOPE_FORM) + 1]!r}")
    rest = argv[len(SCOPE_FORM):]
    require(len(rest) >= 4 and rest[0].startswith("--unit=") and rest[1].startswith("--description=")
            and rest[2] == "--", f"unit, description or separator out of place: {rest[:3]!r}")
    unit = rest[0].removeprefix("--unit=")
    require(UNIT_CHARACTERS.fullmatch(unit) is not None, f"not a valid systemd unit name: {unit!r}")
    return unit, rest[1].removeprefix("--description="), rest[3:]


# ------------------------------------------------------------ applications

APP_CHILD = r"""
import importlib.util, json, os, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("shell_actions", sys.argv[1])
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
bridge.APPLICATIONS_DIR = Path(sys.argv[2])
bridge.TRUSTED_UID = os.getuid()
refused_target = sys.argv[4] if len(sys.argv) > 4 else None
bridge.trusted_target = lambda path: str(path) != refused_target
record = sys.argv[3]
real_execv = os.execv
def execv(executable, argv):
    with open(record, "w") as handle:
        json.dump([executable, argv], handle)
    real_execv("/bin/sh", ["/bin/sh", "-c", "echo app-out; echo app-err >&2"])
os.execv = execv
sys.argv = ["privatestack-shell-actions", "app-launch", "foot"]
raise SystemExit(bridge.main())
"""


def application_cases() -> None:
    bridge = load(FILES / "privatestack-shell-actions.py", "shell_actions_scope")
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary) / "applications"
        directory.mkdir()
        bridge.APPLICATIONS_DIR = directory
        bridge.TRUSTED_UID = os.getuid()
        entry = directory / "foot.desktop"
        entry.write_text("[Desktop Entry]\nName=Foot\nExec=foot\n")

        first = bridge.resolve(["app-launch", "foot"])
        second = bridge.resolve(["app-launch", "foot"])
        require(first is not None and second is not None, "a catalogue application was refused")
        unit, description, command = scope_parts(first)
        require(APP_UNIT.fullmatch(unit) is not None, f"wrong application unit name: {unit!r}")
        require(command == ["/usr/bin/gio", "launch", str(entry)],
                f"the scope does not run the reviewed entry alone: {command!r}")
        require(description == "Application foot opened from the shell", f"wrong description: {description!r}")
        require(scope_parts(second)[0] != unit, "two launches share one unit name")
        trusted = {str(entry): True, "/usr/bin/gio": True, SCOPE_FORM[0]: False}
        with patch.object(bridge, "trusted_target", lambda path: trusted.get(str(path), True)), \
                redirect_stdout(io.StringIO()) as probed:
            bridge.probe()
        require(json.loads(probed.getvalue())["actions"]["app-launch"] is False,
                "app-launch was offered without a trusted systemd-run")
        for action in ("workspace-select", "keyboard-cycle"):
            fixed = bridge.resolve([action, "3"] if action == "workspace-select" else [action])
            require(fixed is not None and fixed[0] != SCOPE_FORM[0],
                    f"{action} changed shape: it acts and ends, it is not a launch")

        # The real main() in a child: the caller hears only where the output
        # goes; the application's output lands in the private log.
        state = Path(temporary) / "state"
        record = Path(temporary) / "argv.json"
        env = {"PATH": "/usr/bin:/bin", "HOME": temporary, "XDG_STATE_HOME": str(state)}
        run = subprocess.run([sys.executable, "-I", "-c", APP_CHILD, str(FILES / "privatestack-shell-actions.py"),
                              str(directory), str(record)], env=env, capture_output=True, text=True,
                             timeout=30, check=False)
        log = state / "hyperlab/application-foot.log"
        require(run.returncode == 0, f"the application launch failed: {run.stderr!r}")
        require(run.stdout == "", f"the application's output reached the shell: {run.stdout!r}")
        require(run.stderr == f"Application output: {log}\n",
                f"the shell is not told where the output goes: {run.stderr!r}")
        executable, argv = json.loads(record.read_text())
        require(executable == SCOPE_FORM[0] and scope_parts(argv)[2] == ["/usr/bin/gio", "launch", str(entry)],
                f"main() did not exec the scope form: {argv!r}")
        text = log.read_text()
        require(text.startswith("Application foot started ") and "app-out\n" in text
                and "app-err\n" in text, f"the log does not hold the application's output: {text!r}")
        require(stat.S_IMODE(log.stat().st_mode) == 0o600
                and stat.S_IMODE(log.parent.stat().st_mode) == 0o700,
                "the application log is not private")
        log.unlink()
        log.symlink_to(Path(temporary) / "elsewhere")
        refused = subprocess.run([sys.executable, "-I", "-c", APP_CHILD,
                                  str(FILES / "privatestack-shell-actions.py"), str(directory), str(record)],
                                 env=env, capture_output=True, text=True, timeout=30, check=False)
        require(refused.returncode != 0 and not (Path(temporary) / "elsewhere").exists()
                and "rejected" in refused.stderr,
                f"a redirected application log was followed: {refused.returncode} {refused.stderr!r}")

        # Both targets are checked again just before the exec: systemd-run,
        # and what it runs inside the scope.
        log.unlink()
        record.unlink()
        for target in (SCOPE_FORM[0], "/usr/bin/gio"):
            untrusted = subprocess.run([sys.executable, "-I", "-c", APP_CHILD,
                                        str(FILES / "privatestack-shell-actions.py"), str(directory), str(record),
                                        target], env=env, capture_output=True, text=True, timeout=30, check=False)
            require(untrusted.returncode == 126 and not record.exists() and not log.exists()
                    and untrusted.stderr.endswith(f"{target}\n"),
                    f"an untrusted {target} was not refused before the exec: "
                    f"{untrusted.returncode} {untrusted.stderr!r}")


# --------------------------------------------------------------- ownership

class OwnedPath(type(Path())):
    """A real file whose stat() answers the owner a case names.

    Who owns a file on this computer depends on who runs the contract, and
    in a user namespace that does not map user 0 no file is root's.
    """

    owner: int

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        values = list(super().stat(follow_symlinks=follow_symlinks)[:10])
        values[stat.ST_UID] = self.owner
        return os.stat_result(values)


def user_zero_mapped(uid_map: str) -> bool:
    """Whether a /proc/PID/uid_map gives user 0 an owner outside."""
    rows = [line.split() for line in uid_map.splitlines()]
    require(bool(rows) and all(len(row) == 3 and all(field.isdigit() for field in row) for row in rows),
            f"unreadable user map: {uid_map!r}")
    return any(int(first) == 0 and int(count) > 0 for first, _outside, count in rows)


def ownership_cases(bridge: ModuleType) -> None:
    """The real ownership check: root-owned, not writable by group or
    others, no link. The fixture names each owner, so every case holds
    whoever runs the contract."""
    root, session = 0, 1000
    with tempfile.TemporaryDirectory() as temporary:
        def owned(name: str, owner: int) -> OwnedPath:
            path = OwnedPath(temporary, name)
            path.owner = owner
            return path

        def executable(name: str, owner: int, mode: int = 0o755) -> OwnedPath:
            path = owned(name, owner)
            path.write_text("#!/bin/sh\n")
            path.chmod(mode)
            return path

        root_owned = executable("root-owned", root)
        require(bridge.trusted_executable(root_owned), "a root-owned executable was refused")
        for mode in (0o775, 0o757):
            require(not bridge.trusted_executable(executable(f"writable-{mode:o}", root, mode)),
                    f"a systemd-run writable by group or others ({mode:o}) was trusted")
        require(not bridge.trusted_executable(executable("session-owned", session)),
                "a systemd-run not owned by root was trusted")
        link = owned("link", root)
        link.symlink_to(root_owned)
        require(not bridge.trusted_executable(link), "a linked systemd-run was trusted")
        require(not bridge.trusted_executable(owned("absent", root)), "an absent systemd-run was trusted")

    # One real system file as well, wherever root's files read as root's.
    for uid_map, mapped in (("         0          0 4294967295\n", True), ("0 100000 65536\n", True),
                            ("1000 1000 1\n0 100000 1000\n", True), ("      1000       1000          1\n", False),
                            ("1000 0 1\n", False)):
        require(user_zero_mapped(uid_map) is mapped, f"the user map {uid_map!r} was misread")
    if user_zero_mapped(Path("/proc/self/uid_map").read_text()):
        system = Path("/bin/sh").resolve()
        require(system.stat().st_uid == 0, f"the system's own shell is not root's: {system}")
        require(bridge.trusted_executable(system), f"the system's own shell was refused: {system}")
    else:
        print("Shell launch scope contract: the real /bin/sh case was left out: user 0 is not mapped here")


# ------------------------------------------------------------- connections

def connection_cases() -> None:
    bridge = load(FILES / "privatestack-machine-actions.py", "machine_actions_scope")
    hyperlabctl = "/usr/local/bin/hyperlabctl"

    def run(verb: str, name: str, which: str | None = hyperlabctl,
            trusted_run: bool = True) -> tuple[list[dict[str, Any]], Any]:
        observed: list[Any] = []

        def execv(executable: str, argv: list[str]) -> None:
            observed.append((executable, argv))
            raise ExecObserved()

        out = io.StringIO()
        action = {"console": "vm.console", "ssh": "vm.ssh", "looking-glass": "vm.looking-glass",
                  "restart-capture": "vm.looking-glass-restart"}[verb]
        with patch.object(sys, "argv", ["bridge", verb, name]), \
                patch.object(bridge, "live_machine", lambda machine: {"name": machine}), \
                patch.object(bridge, "managed_spec", lambda machine: None), \
                patch.object(bridge, "choose_action", lambda *args: action), \
                patch.object(bridge, "resolve", lambda action_id, machine, row:
                             ["hyperlabctl", "open", verb, machine]), \
                patch.object(bridge.shutil, "which", lambda command: which if command == "hyperlabctl" else None), \
                patch.object(bridge, "trusted_executable",
                             lambda path: trusted_run if str(path) == SCOPE_FORM[0] else True), \
                patch.object(bridge.os, "execv", execv), \
                patch.object(bridge.os, "execvp", lambda *args: observed.append(("execvp", args))
                             or (_ for _ in ()).throw(ExecObserved())), \
                redirect_stdout(out):
            try:
                bridge.main()
            except ExecObserved:
                pass
            except bridge.Refused as exc:
                observed.append(("refused", str(exc)))
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        return lines, observed[-1] if observed else None

    for verb in bridge.CONNECTION_VERBS:
        units = set()
        for name in HOSTILE_NAMES:
            lines, exec_call = run(verb, name)
            require(len(lines) == 1 and lines[0].get("phase") == "accepted"
                    and lines[0].get("mode") == "connection", f"{verb} {name!r}: not accepted once: {lines!r}")
            require(exec_call is not None and exec_call[0] == SCOPE_FORM[0],
                    f"{verb} {name!r}: the client was not started through systemd-run: {exec_call!r}")
            unit, description, command = scope_parts(exec_call[1])
            require(command == [hyperlabctl, "open", verb, name],
                    f"{verb} {name!r}: the scope does not run the resolved command as single arguments: {command!r}")
            require(lines[0].get("unit") == unit, f"{verb} {name!r}: the shell is not told the unit")
            require(bridge.parse_connection_unit(unit) == (name, verb),
                    f"{verb} {name!r}: the unit name does not give back the Machine and verb: {unit!r}")
            require(description == f"{verb} connection opened from the shell", f"wrong description: {description!r}")
            require(unit.startswith("hyperlab-conn-") and unit.endswith(".scope"), f"wrong unit name {unit!r}")
            units.add(unit)
        require(len(units) == len(HOSTILE_NAMES), f"{verb}: two connections shared a unit name")
        plain = scope_parts(run(verb, "sid")[1][1])[0]
        require(re.fullmatch(r"hyperlab-conn-sid-" + re.escape(verb) + r"-[0-9a-f]{8}\.scope", plain),
                f"a plain Machine name is not readable in its unit: {plain!r}")

        lines, exec_call = run(verb, "a" * 240)
        require(lines == [] and exec_call is not None and exec_call[0] == "refused",
                f"{verb}: a name too long for a unit was accepted: {lines!r} {exec_call!r}")
        lines, exec_call = run(verb, "sid", which=None)
        require(lines == [] and exec_call is not None and exec_call[0] == "refused",
                f"{verb}: a missing client was accepted before it could start: {lines!r}")
        lines, exec_call = run(verb, "sid", trusted_run=False)
        require(lines == [] and exec_call is not None and exec_call[0] == "refused",
                f"{verb}: an untrusted systemd-run was accepted: {lines!r} {exec_call!r}")

    ownership_cases(bridge)

    # A foreground verb ends with its work: it is not a scope.
    lines, exec_call = run("restart-capture", "sid")
    require(lines and lines[0].get("mode") == "foreground" and "unit" not in lines[0]
            and exec_call is not None and exec_call[0] == "execvp",
            f"a foreground verb changed shape: {lines!r} {exec_call!r}")

    for bad in ("hyperlab-conn-sid-telnet-0123abcd.scope", "hyperlab-conn-_73id-ssh-0123abcd.scope",
                "hyperlab-conn-s_zzd-ssh-0123abcd.scope", "hyperlab-conn-sid-ssh-0123ABCD.scope",
                "hyperlab-conn-sid-ssh-0123abc.scope", "hyperlab-conn--ssh-0123abcd.scope",
                "hyperlab-conn-sid-ssh-0123abcd.service", "hyperlab-conn-_ff-ssh-0123abcd.scope",
                "hyperlab-conn-_0a-ssh-0123abcd.scope", "other-sid-ssh-0123abcd.scope"):
        require(bridge.parse_connection_unit(bad) is None, f"a foreign unit name was read: {bad!r}")


def listing_cases() -> None:
    bridge = load(FILES / "privatestack-machine-actions.py", "machine_actions_listing")
    calls: list[list[str]] = []

    def answer(stdout: str, returncode: int = 0):
        def run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
            calls.append(argv)
            return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
        return run

    win = bridge.connection_unit("looking-glass", "Win 11").removesuffix(".scope")[:-9]
    good = (f"hyperlab-conn-sid-looking-glass-0123abcd.scope loaded active running looking-glass connection opened from the shell\n"
            f"{win}-0a0b0c0d.scope loaded active running looking-glass connection opened from the shell\n"
            "hyperlab-conn-dev-01-ssh-89abcdef.scope loaded deactivating stop-sigterm ssh connection opened from the shell\n")
    with patch.object(bridge.subprocess, "run", answer(good)):
        listed = bridge.connections()
    require(calls[-1] == ["/usr/bin/systemctl", "--user", "list-units", "--plain", "--no-legend",
                          "--no-pager", "hyperlab-conn-*.scope"], f"wrong listing command: {calls[-1]!r}")
    require(listed == {"phase": "connections", "connections": [
        {"unit": "hyperlab-conn-sid-looking-glass-0123abcd.scope", "machine": "sid", "verb": "looking-glass"},
        {"unit": f"{win}-0a0b0c0d.scope", "machine": "Win 11", "verb": "looking-glass"}]},
            f"the listing lost a Machine or kept a closing connection: {listed!r}")
    with patch.object(bridge.subprocess, "run", answer("")):
        require(bridge.connections() == {"phase": "connections", "connections": []}, "an empty listing failed")
    for stdout, returncode, why in (
            (good, 1, "a failed listing"),
            ("hyperlab-conn-sid-telnet-0123abcd.scope loaded active running x\n", 0, "a foreign unit"),
            ("hyperlab-conn-sid-ssh-0123abcd.scope loaded\n", 0, "a short line"),
            ("hyperlab-conn-sid-ssh-0123abcd.scope loaded active running x\n" * 2, 0, "a duplicated unit")):
        with patch.object(bridge.subprocess, "run", answer(stdout, returncode)):
            try:
                bridge.connections()
            except bridge.Refused:
                continue
        raise SystemExit(f"Shell launch scope contract: {why} was accepted")
    out = io.StringIO()
    with patch.object(sys, "argv", ["bridge", "connections"]), \
            patch.object(bridge.subprocess, "run", answer(good)), redirect_stdout(out):
        require(bridge.main() == 0, "the connections verb failed")
    require(json.loads(out.getvalue())["connections"][0]["machine"] == "sid", "main() did not list connections")


# ---------------------------------------------------------------- survival

SURVIVAL_CHILD = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from hyperlabctl.commands import open as opener
if sys.argv[6] == "early":
    # Still preparing (SSH readiness, the Looking Glass sender) when the
    # shell dies: this read ends only when the shell's end of stdin closes.
    sys.stdin.read()
if sys.argv[2] == "looking-glass":
    opener._redirect_looking_glass_output(sys.argv[3])
else:
    opener._redirect_connection_output(sys.argv[2], sys.argv[3])
os.execv(sys.executable, [sys.executable, "-I", "-c", sys.argv[4], sys.argv[5]])
"""
CLIENT = r"""
import os, sys, time
beat = 0
while True:
    beat += 1
    # Replaced whole, so the contract never reads a truncated count.
    with open(sys.argv[1] + ".next", "w") as handle:
        handle.write(str(beat))
    os.replace(sys.argv[1] + ".next", sys.argv[1])
    print("beat %d" % beat, flush=True)
    print("err %d" % beat, file=sys.stderr, flush=True)
    time.sleep(0.02)
"""
SHELL = r"""
import subprocess, sys, time
child = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
print(child.pid, flush=True)
time.sleep(600)
"""


def beats(path: Path) -> int:
    try:
        return int(path.read_text() or 0)
    except (OSError, ValueError):
        return 0


def survival_case(kind: str, domain: str, shell_dies: str) -> None:
    """The client keeps running with its output in its log when the process
    holding its pipes dies after the redirect ("late") or before it, while
    the connection is still being prepared ("early")."""
    with tempfile.TemporaryDirectory() as temporary:
        heartbeat = Path(temporary) / "beat"
        state = Path(temporary) / "state"
        env = {"PATH": "/usr/bin:/bin", "HOME": temporary, "XDG_STATE_HOME": str(state)}
        shell = subprocess.Popen([sys.executable, "-I", "-c", SHELL, sys.executable, "-I", "-c", SURVIVAL_CHILD,
                                  str(CLI), kind, domain, CLIENT, str(heartbeat), shell_dies],
                                 env=env, stdout=subprocess.PIPE, text=True)
        client = 0
        try:
            client = int(shell.stdout.readline())
            if shell_dies == "late":
                deadline = time.monotonic() + 15
                while beats(heartbeat) < 5 and time.monotonic() < deadline:
                    time.sleep(0.02)
                require(beats(heartbeat) >= 5, f"{kind}: the stand-in client never ran")
            shell.kill()
            shell.wait(timeout=10)
            at_kill = beats(heartbeat)
            # A dead client never counts on; a live one does within seconds.
            deadline = time.monotonic() + 10
            while beats(heartbeat) <= at_kill + 5 and time.monotonic() < deadline:
                time.sleep(0.05)
            # Its last writes after the kill must have reached the log.
            time.sleep(0.1)
            after = beats(heartbeat)
            require(after > at_kill + 5,
                    f"{kind}: the client stopped when the process holding its pipes died "
                    f"{'before' if shell_dies == 'early' else 'after'} the redirect ({at_kill} -> {after})")
            logs = list((state / "hyperlab").glob(f"{kind}-client-*.log"))
            require(len(logs) == 1, f"{kind}: no single private client log: {logs!r}")
            text = logs[0].read_text()
            require(f"beat {after - 1}\n" in text and f"err {after - 1}\n" in text,
                    f"{kind}: output written after the shell died is not in the log")
            require(stat.S_IMODE(logs[0].stat().st_mode) == 0o600, f"{kind}: the client log is not 0600")
            require(("the caller's pipe closed before the client started\n" in text) == (shell_dies == "early"),
                    f"{kind}: the log does not say whether the caller's pipe was gone before the client")
        finally:
            if shell.poll() is None:
                shell.kill()
                shell.wait(timeout=10)
            if client > 0:
                try:
                    os.kill(client, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def log_name_cases() -> None:
    sys.path.insert(0, str(CLI))
    from hyperlabctl.commands import open as opener  # noqa: PLC0415
    from hyperlabctl.errors import Unavailable  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as temporary:
        for kind, domain in (("ssh", "dev-01"), ("console", "Win 11"), ("console", "../x")):
            path = opener._connection_log_path(kind, domain, Path(temporary))
            require(path.parent == Path(temporary) / "hyperlab" and path.name.startswith(f"{kind}-client-")
                    and "/" not in path.name.removeprefix(f"{kind}-client-") and " " not in path.name,
                    f"{kind} {domain!r}: unsafe client log name {path!r}")
        try:
            opener._connection_log_path("looking-glass", "dev-01", Path(temporary))
        except Unavailable:
            pass
        else:
            raise SystemExit("Shell launch scope contract: an unknown connection kind got a log")
    order = call_lines(CLI / "hyperlabctl/commands/open.py", "OpenCommand", "run")
    steps = ("_register_surface_provenance", "_redirect_looking_glass_output", "_redirect_connection_output",
             "os.execv")
    require(all(len(order.get(step, [])) == 1 for step in steps),
            f"open does not call each step exactly once: { {step: order.get(step) for step in steps} }")
    lines = [order[step][0] for step in steps]
    require(lines == sorted(lines) and len(set(lines)) == len(lines),
            f"console and SSH output is not sent to a private log between provenance and the exec: {lines}")


def call_lines(path: Path, cls: str, method: str) -> dict[str, list[int]]:
    """Line of every call in one method, keyed by the called name."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = [node for top in tree.body if isinstance(top, ast.ClassDef) and top.name == cls
             for node in top.body if isinstance(node, ast.FunctionDef) and node.name == method]
    require(len(found) == 1, f"{path.name}: no single {cls}.{method}")
    calls: dict[str, list[int]] = {}
    for node in ast.walk(found[0]):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            calls.setdefault(name, []).append(node.lineno)
    return calls


# ----------------------------------------------------------------- refresh

def refresh_case() -> None:
    module = load(REFRESH, "refresh_scope")
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        proc = root / "proc"
        cgroups = root / "cgroup"
        service = cgroups / "user.slice/user-1000.slice/user@1000.service/session.slice/hyperlab-quickshell.service"
        scope = (cgroups / "user.slice/user-1000.slice/user@1000.service/app.slice"
                 / "hyperlab-conn-sid-looking-glass-0123abcd.scope")
        for group in (service, scope):
            group.mkdir(parents=True)
        # Every control-group directory has its member list, most empty.
        for group in {*service.parents, *scope.parents}:
            if group.is_relative_to(cgroups / "user.slice"):
                (group / "cgroup.procs").write_text("")

        def process(pid: int, parent: int, argv: tuple[str, ...], name: bytes) -> None:
            path = proc / str(pid)
            path.mkdir(parents=True, exist_ok=True)
            (path / "stat").write_text(f"{pid} (x) S {parent} " + "0 " * 20 + "\n")
            (path / "cmdline").write_bytes(b"".join(os.fsencode(arg) + b"\0" for arg in argv))
            (path / "comm").write_bytes(name + b"\n")

        process(41, 1, ("/usr/bin/qs", "-c", "hyperlab"), b"qs")
        # Still the shell's child by PID: systemd-run moved it, not forked it.
        process(63, 41, ("/usr/bin/looking-glass-client",), b"looking-glass-c")
        properties = {"MainPID": "41", "ControlGroup": "/" + str(service.relative_to(cgroups))}
        with patch.object(module, "CGROUP_ROOT", cgroups), patch.object(module, "PROC_ROOT", proc), \
                patch.object(module, "IDLE_WAIT_SECONDS", 0), patch.object(module.time, "sleep"):
            (service / "cgroup.procs").write_text("41\n")
            (scope / "cgroup.procs").write_text("63\n")
            require(module.busy_members(properties) == [], "a connection in its own scope blocks the refresh")
            module.require_idle_cgroup(properties)
            # An older shell's connection, still in the shell's own group.
            (service / "cgroup.procs").write_text("41\n63\n")
            (scope / "cgroup.procs").write_text("")
            try:
                module.require_idle_cgroup(properties)
            except RuntimeError as exc:
                require("63 looking-glass-c" in str(exc), f"the refusal does not name the child: {exc}")
            else:
                raise SystemExit("Shell launch scope contract: a connection inside the shell's group was killed")


# --------------------------------------------------------------------- QML

QML_MESSAGES = [
    "the listing poll does not ask the bridge for connections",
    "a malformed listing was accepted",
    "a listed connection of an earlier shell was not adopted",
    "an adopted connection was not reported open",
    "a duplicate of an adopted connection was opened",
    "an adopted connection was not recorded as accepted once",
    "a new connection to another Machine was refused",
    "the runner's command is not the bridge's verb and Machine",
    "the shell's own unit was adopted as an earlier shell's",
    "an adopted connection's closure was not reported once",
    "a refused listing changed what the shell knows",
    "the shell's own connection was reported closed twice",
    "the connection limit ignores adopted connections",
    "the shell does not keep listing while it holds an earlier shell's connection",
    "the shell keeps listing with no earlier shell's connection",
    "a listed unit of this shell's runner was not adopted before its accepted line",
    "the shell's own connection was recorded as accepted twice",
    "a unit the bridge wrote was not adopted with its Machine and verb",
]

QML_SCENARIO = r"""import QtQuick

Item {
    id: root
    property var events: []

    function check(condition, code) {
        if (!condition) {
            Qt.exit(40 + code);
            throw new Error("check " + code);
        }
    }

    MachineActions {
        id: actions
        onAccepted: (verb, machine) => root.events = root.events.concat(["accepted " + verb + " " + machine])
        onSettled: (verb, machine, phase, detail) =>
            root.events = root.events.concat(["settled " + verb + " " + machine + " " + phase])
    }

    // A runner the shell started, found by the command it was given.
    function child(command) {
        for (let i = 0; i < actions.children.length; ++i) {
            const item = actions.children[i];
            if (item.command !== undefined && JSON.stringify(item.command) === JSON.stringify(command))
                return item;
        }
        return null;
    }

    // The Timer that asks the bridge for the listing, by its id.
    function poll() {
        return actions.connectionPollTimer;
    }

    function listing(entries) {
        return JSON.stringify({phase: "connections", connections: entries});
    }

    Timer {
        interval: 50
        running: true
        onTriggered: {
            const lg = {unit: "hyperlab-conn-sid-looking-glass-0123abcd.scope", verb: "looking-glass", machine: "sid"};
            const inventory = child([actions.bridge, "connections"]);
            check(inventory !== null && inventory.running === true && poll() !== null && poll().running, 0);
            for (const bad of ["", "{}", "not json", JSON.stringify({phase: "refused", reason: "x"}),
                               listing([{unit: "hyperlab-conn-sid-telnet-0123abcd.scope", verb: "telnet", machine: "sid"}]),
                               listing([{unit: lg.unit, verb: "ssh", machine: ""}]),
                               // The unit name is the record: verb and Machine must be the ones it encodes.
                               listing([{unit: lg.unit, verb: "telnet", machine: "sid"}]),
                               listing([{unit: lg.unit, verb: "ssh", machine: "sid"}]),
                               listing([{unit: lg.unit, verb: "looking-glass", machine: "dev-01"}]),
                               listing([{unit: lg.unit, verb: "looking-glass", machine: "Sid"}]),
                               listing([{unit: "../x", verb: "ssh", machine: "sid"}])])
                check(!actions.applyConnections(bad) && actions.adoptedConnections.length === 0, 1);
            check(actions.applyConnections(listing([lg])), 2);
            check(poll().running, 13);
            check(actions.connectionActive("sid", "looking-glass") && !actions.connectionActive("sid", "ssh"), 3);
            check(!actions.openConnection("looking-glass", "sid"), 4);
            check(root.events.length === 1 && root.events[0] === "accepted looking-glass sid", 5);
            check(actions.openConnection("ssh", "dev-01"), 6);
            // The runner still asks the bridge for the verb and the Machine;
            // the scope is the bridge's business, never the shell's.
            const runner = child([actions.bridge, "ssh", "dev-01"]);
            check(runner !== null, 7);
            const own = "hyperlab-conn-dev-01-ssh-89abcdef.scope";
            // A listing read after the runner's scope exists but before its
            // accepted line: adopted once, then claimed by the runner.
            check(actions.applyConnections(listing([lg, {unit: own, verb: "ssh", machine: "dev-01"}]))
                  && actions.adoptedConnections.length === 2
                  && root.events.filter(e => e === "accepted ssh dev-01").length === 1, 15);
            runner.stdout.read(JSON.stringify({phase: "accepted", mode: "connection", verb: "ssh",
                                               machine: "dev-01", unit: own}));
            check(root.events.filter(e => e === "accepted ssh dev-01").length === 1
                  && actions.adoptedConnections.length === 1, 16);
            check(actions.applyConnections(listing([lg, {unit: own, verb: "ssh", machine: "dev-01"}]))
                  && actions.adoptedConnections.length === 1, 8);
            check(!actions.applyConnections("{}") && actions.connectionActive("sid", "looking-glass"), 10);
            check(actions.applyConnections(listing([{unit: own, verb: "ssh", machine: "dev-01"}]))
                  && !actions.connectionActive("sid", "looking-glass")
                  && actions.applyConnections(listing([{unit: own, verb: "ssh", machine: "dev-01"}]))
                  && root.events.filter(e => e === "settled looking-glass sid closed").length === 1, 9);
            check(!poll().running, 14);
            runner.running = false;
            runner.exited(0, 0);
            check(actions.applyConnections(listing([{unit: own, verb: "ssh", machine: "dev-01"}]))
                  && actions.applyConnections(listing([]))
                  && root.events.filter(e => e.indexOf("settled ssh dev-01") === 0).length === 1
                  && !actions.connectionActive("dev-01", "ssh"), 11);
            const many = [];
            for (let i = 0; i < actions.connectionLimit; ++i)
                many.push({unit: "hyperlab-conn-m" + i + "-ssh-0123abcd.scope", verb: "ssh", machine: "m" + i});
            check(actions.applyConnections(listing(many)) && !actions.openConnection("console", "other"), 12);
            // Units the real bridge wrote, hostile Machine names included.
            for (const written of __BRIDGE_UNITS__)
                check(actions.applyConnections(listing([written]))
                      && actions.adoptedConnections.length === 1
                      && actions.adoptedConnections[0].machine === written.machine
                      && actions.adoptedConnections[0].verb === written.verb, 17);
            Qt.exit(0);
        }
    }
}
"""

FIXTURE_PROCESS = """import QtQuick
Item {
    property var command: []
    property bool running: false
    property var stdout
    property var stderr
    signal started()
    signal exited(int exitCode, int exitStatus)
    function signal(code) {}
}
"""
FIXTURE_COLLECTOR = 'import QtQuick\nQtObject { property string text: ""; signal streamFinished() }\n'
FIXTURE_PARSER = "import QtQuick\nQtObject { signal read(string data) }\n"


def adapt(source: str) -> str:
    source = source.replace("import Quickshell\nimport Quickshell.Io\n", "")
    source = source.replace("Scope {", "Item {", 1)
    # The scenario reads the listing Timer through its id.
    require(source.count("    id: machineActions\n") == 1 and source.count("        id: connectionPoll\n") == 1,
            "MachineActions.qml has no single listing Timer id")
    source = source.replace("    id: machineActions\n",
                            "    id: machineActions\n    property alias connectionPollTimer: connectionPoll\n", 1)
    for real, fixture in (("Process", "FixtureProcess"), ("StdioCollector", "FixtureCollector"),
                          ("SplitParser", "FixtureParser")):
        source = re.sub(r"\b" + real + r"(\s*\{)", fixture + r"\1", source)
        source = source.replace(f"property {real} ", f"property {fixture} ")
    return source


def bridge_units() -> str:
    """Listing entries for units the real Machine bridge names, as JSON."""
    bridge = load(FILES / "privatestack-machine-actions.py", "machine_actions_units")
    entries = []
    for verb in ("console", "ssh", "looking-glass"):
        for name in HOSTILE_NAMES:
            unit = bridge.connection_unit(verb, name)
            require(bridge.parse_connection_unit(unit) == (name, verb), f"{verb} {name!r}: no round trip")
            entries.append({"unit": unit, "verb": verb, "machine": name})
    return json.dumps(entries)


def qml_case() -> None:
    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    require(runner is not None, "Qt runtime required for the connection adoption scenario")
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        (directory / "MachineActions.qml").write_text(adapt((QML / "MachineActions.qml").read_text()))
        shutil.copy(QML / "OperationTracker.qml", directory / "OperationTracker.qml")
        (directory / "FixtureProcess.qml").write_text(FIXTURE_PROCESS)
        (directory / "FixtureCollector.qml").write_text(FIXTURE_COLLECTOR)
        (directory / "FixtureParser.qml").write_text(FIXTURE_PARSER)
        (directory / "scenario.qml").write_text(QML_SCENARIO.replace("__BRIDGE_UNITS__", bridge_units()))
        try:
            result = subprocess.run([runner, str(directory / "scenario.qml")], capture_output=True, text=True,
                                    timeout=90, check=False,
                                    env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
                                         "QT_QUICK_BACKEND": "software", "QT_FORCE_STDERR_LOGGING": "1"})
        except subprocess.TimeoutExpired:
            raise SystemExit("Shell launch scope contract: the QML scenario never completed") from None
    code = result.returncode
    if 40 <= code < 40 + len(QML_MESSAGES):
        raise SystemExit(f"Shell launch scope contract: {QML_MESSAGES[code - 40]}")
    require(code == 0, f"the QML scenario failed ({code}):\n{result.stderr}")


def main() -> int:
    application_cases()
    connection_cases()
    listing_cases()
    log_name_cases()
    for kind, domain, shell_dies in (("ssh", "dev-01", "late"), ("console", "Win 11", "late"),
                                     ("ssh", "dev-01", "early"), ("looking-glass", "dev-01", "early")):
        survival_case(kind, domain, shell_dies)
    refresh_case()
    qml_case()
    print("Shell launch scope contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
