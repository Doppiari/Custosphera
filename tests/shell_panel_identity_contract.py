#!/usr/bin/env python3
"""Contract for the identity of the platform's own panel (ADR 0039).

The panel, the main process of `hyperlab-quickshell.service`, keeps libvirt
connections and starts programs all the time, so the proof that a window's
processes reach no Machine cannot hold for it. It reads Host on an identity
of its own: what the operator's user manager says of its unit and main
process, and the ownership of the unit, the program, the installed QML and
every file it runs code from, all read again for every answer.

The fixture is a fake /proc and a fake root-owned installation below a
temporary directory: the resolver's lstat seam reports those files as
root's, except the operator's home and the ones a case gives to another
account, and a real Varlink server stands in for the user manager. The
directories above the fixture read as root's, mode 755, wherever TMPDIR is
and whoever runs the contract.
"""

from __future__ import annotations

import configparser
import copy
import importlib.util
import json
import os
import socket
import stat
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "tools/surface_provenance.py"
UNIT_SOURCE = ROOT / "roles/host_desktop_hyprland/files/hyperlab-quickshell.service"
HYPRLAND_TASKS = ROOT / "roles/host_desktop_hyprland/tasks/main.yml"
DESKTOP_VARS = ROOT / "group_vars/all/host-desktop.yml"

MANAGER, PANEL = 660, 700


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Custosphera panel identity contract: {message}")


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    require(spec is not None and spec.loader is not None, f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURES = load("surface_provenance_fixtures", ROOT / "tests/surface_provenance_contract.py")
OWN_UID = FIXTURES.OWN_UID
# The owner of the operator's files: never root, also when the suite runs as root.
OPERATOR_UID = OWN_UID or 1000


def require_panel(answer: dict, pid: int, what: str) -> None:
    """Host grey for the panel: its own reason, the one-second presentation."""
    require(
        set(answer) == FIXTURES.HOST_KEYS
        and answer["resolved"] is True
        and answer["presentation_identity"] == answer["trust"] == "host"
        and answer["trust_source"] == "host-native"
        and answer["surface_class"] == "host-native"
        and answer["reason"] == "host-shell-panel"
        and answer["pid"] == pid
        and answer["domain"] is None and answer["network_profile"] is None
        and answer["guest_metadata_authoritative"] is False
        and answer["wallpaper_allowed"] is False and answer["rgb_allowed"] is False,
        f"{what} did not read Host as the panel: {answer}",
    )


def require_unknown(answer: dict, what: str, refusal: str = "panel-identity-unproven") -> None:
    require(
        answer.get("resolved") is False and answer.get("trust") is None
        and answer.get("surface_class") == "unverified-window"
        and answer.get("reason") == "unregistered-window"
        and answer.get("wallpaper_allowed") is False and answer.get("rgb_allowed") is False
        and answer.get("transport_refusal") == refusal,
        f"{what} gained a trusted identity or presentation, or another refusal "
        f"than {refusal!r}: {answer}",
    )


class ManagerServer:
    """The user manager's Varlink socket, answering io.systemd.Unit.List."""

    def __init__(self, path: Path, answer: Callable[[dict], bytes]) -> None:
        self.answer = answer
        self.requests: list[dict] = []
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.path = path
        self.listener.bind(str(path))
        self.listener.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            with connection:
                data = b""
                while b"\0" not in data:
                    chunk = connection.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                if b"\0" not in data:
                    continue
                message = json.loads(data[:data.index(b"\0")])
                self.requests.append(message)
                try:
                    connection.sendall(self.answer(message))
                except OSError:
                    pass

    def close(self) -> None:
        """Stop listening: a blocked accept() keeps a closed socket alive."""
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()
        self.thread.join(timeout=5)
        self.path.unlink(missing_ok=True)


def root_directory(status: os.stat_result) -> os.stat_result:
    """The same directory as root's, writable by nobody else."""
    values = list(status[:10])
    values[stat.ST_MODE] = stat.S_IFDIR | 0o755
    values[stat.ST_UID] = 0
    return os.stat_result(values)


class Panel:
    """The fake installation, user manager and panel process for one resolver."""

    def __init__(self, temp: Path, resolver) -> None:
        self.resolver = resolver
        self.tree = FIXTURES.ProcTree(temp, resolver)
        system = (temp / "system").resolve()
        self.system = system
        for directory in ("etc/systemd/user", "usr/bin", "usr/lib",
                          "etc/xdg/quickshell/hyperlab/shaders"):
            (system / directory).mkdir(parents=True)
        self.unit_file = system / "etc/systemd/user/hyperlab-quickshell.service"
        self.unit_file.write_text(UNIT_SOURCE.read_text(encoding="utf-8"), encoding="utf-8")
        self.executable = system / "usr/bin/quickshell"
        self.executable.write_text("#!/bin/sh\n", encoding="utf-8")
        self.program = system / "usr/bin/qs"
        self.program.symlink_to("quickshell")
        self.config = system / "etc/xdg/quickshell/hyperlab"
        for name in ("shell.qml", "ShellState.qml", "shaders/sphere.frag.qsb"):
            (self.config / name).write_text("// installed\n", encoding="utf-8")
        self.library = system / "usr/lib/libQt6Core.so.6"
        self.library.write_text("\x7fELF\n", encoding="utf-8")
        for path in system.rglob("*"):
            if not path.is_symlink():
                path.chmod(0o755 if path.is_dir() or path == self.executable else 0o644)
        system.chmod(0o755)
        self.home = (temp / "home").resolve()
        (self.home / ".config").mkdir(parents=True)
        (self.home / ".cache").mkdir()
        self.user_library = self.home / ".cache/libQt6Core.so.6"
        self.user_library.write_text("\x7fELF\n", encoding="utf-8")
        for path in (self.home, self.home / ".config", self.home / ".cache"):
            path.chmod(0o755)
        self.user_library.chmod(0o644)

        resolver.SYSTEM_ROOT = str(system)
        resolver.PANEL_UNIT_FILE = str(self.unit_file)
        resolver.PANEL_PROGRAM = str(self.program)
        resolver.PANEL_EXECUTABLE = str(self.executable)
        resolver.PANEL_ARGV = [str(self.program), "-c", "hyperlab"]
        resolver.PANEL_CONFIG = str(self.config)
        resolver.operator_home = lambda: str(self.home)

        # Files of another account: an owner other than root, also when the
        # suite itself runs as root. The home and what it holds are the
        # operator's, except what a case gives to root.
        self.foreign: set[str] = set()
        self.roots: set[str] = set()
        self.above = [str(path) for path in temp.resolve().parents]
        real_lstat = os.lstat

        def file_status(path: str) -> os.stat_result:
            result = real_lstat(path)
            if str(path) in self.above:
                return root_directory(result)
            values = list(result[:10])
            if str(path) in self.foreign:
                values[stat.ST_UID] = OWN_UID + 1
            elif Path(path).is_relative_to(self.home) and str(path) not in self.roots:
                values[stat.ST_UID] = OPERATOR_UID
            else:
                values[stat.ST_UID] = 0
            return os.stat_result(values)

        resolver.file_status = file_status
        self.pidfds: dict[int, int] = {}

        def pidfd_inode(pid: int) -> int:
            if pid not in self.pidfds:
                raise ProcessLookupError(pid)
            return self.pidfds[pid]

        resolver.pidfd_inode = pidfd_inode
        self.peer, self.peer_uid = MANAGER, OWN_UID
        resolver.peer_credentials = lambda _channel: (self.peer, self.peer_uid)

        # The user manager: not dumpable, init's child, in its init scope.
        tree = self.tree
        tree.exe["quickshell"] = self.executable
        tree.process(MANAGER, 1, "systemd", argv=tuple(resolver.USER_MANAGER), readable=False)
        (tree.proc / str(MANAGER) / "cgroup").write_text(
            f"0::/user.slice/user-{OWN_UID}.slice/user@{OWN_UID}.service/init.scope\n")
        tree.hide_descriptors(MANAGER)
        own = tree.proc / "self" / "ns"
        own.mkdir(parents=True)
        (own / "mnt").symlink_to("mnt:[4026531832]")
        (own / "user").symlink_to("user:[4026531837]")

        self.panel(PANEL)
        self.record = self.unit_record(PANEL)
        self.raw: bytes | None = None
        (tree.runtime / "systemd").mkdir()
        self.server = ManagerServer(tree.runtime / "systemd" / "io.systemd.Manager",
                                    self.answer)

    def answer(self, message: dict) -> bytes:
        require(message == {"method": "io.systemd.Unit.List",
                            "parameters": {"name": "hyperlab-quickshell.service"}},
                f"the resolver asked the user manager something else: {message}")
        if self.raw is not None:
            return self.raw
        return json.dumps({"parameters": self.record}).encode() + b"\0"

    def group(self, unit: str = "hyperlab-quickshell.service") -> str:
        return f"/user.slice/user-{OWN_UID}.slice/user@{OWN_UID}.service/app.slice/{unit}"

    def environment(self) -> dict[str, str]:
        return {
            "HOME": str(self.home), "LANG": "C.UTF-8", "PATH": "/usr/local/bin:/usr/bin",
            "WAYLAND_DISPLAY": "wayland-1", "XDG_RUNTIME_DIR": str(self.tree.runtime),
            "XDG_DATA_DIRS": f"{self.home}/.local/share/flatpak/exports/share:/usr/share",
            "XDG_CURRENT_DESKTOP": "Hyprland", "INVOCATION_ID": "81ebc1e9f5f4",
            "QS_DISABLE_FILE_WATCHER": "1",
        }

    def panel(self, pid: int, *, parent: int = MANAGER, argv: tuple[str, ...] | None = None,
              environment: dict[str, str] | None = None) -> None:
        """A quickshell process as the unit starts it."""
        tree = self.tree
        tree.process(pid, parent, "quickshell", comm="qs", session=pid,
                     argv=argv or tuple(self.resolver.PANEL_ARGV))
        directory = tree.proc / str(pid)
        (directory / "status").write_text(
            f"Name:\tqs\nUid:\t{OWN_UID}\t{OWN_UID}\t{OWN_UID}\t{OWN_UID}\nTracerPid:\t0\n",
            encoding="utf-8")
        (directory / "cgroup").write_text(f"0::{self.group()}\n", encoding="utf-8")
        env = self.environment() if environment is None else environment
        (directory / "environ").write_bytes(
            b"".join(f"{name}={value}".encode() + b"\0" for name, value in env.items()))
        (directory / "ns").mkdir()
        (directory / "ns/mnt").symlink_to("mnt:[4026531832]")
        (directory / "ns/user").symlink_to("user:[4026531837]")
        (directory / "root").symlink_to("/")
        self.maps(pid, [(self.executable, "r-xp"), (self.library, "r-xp"),
                        (self.library, "r--p"), (self.home / ".cache/libQt6Core.so.6", "rw-p")])
        self.pidfds[pid] = 880_000 + pid

    def maps(self, pid: int, files: list[tuple[Path, str]], *, extra: tuple[str, ...] = ()) -> None:
        lines = []
        for number, (path, mode) in enumerate(files):
            lines.append(f"7f00000{number:05x}000-7f00000{number:05x}fff {mode} 00000000 00:23 "
                         f"{os.lstat(path).st_ino}                    {path}")
        lines += [
            "7f1000000000-7f1000001000 r-xs 00000000 00:01 2048          /memfd:JITCode:QtQml (deleted)",
            "7f2000000000-7f2000001000 rwxp 00000000 00:00 0 ",
            "7ffd00000000-7ffd00002000 r-xp 00000000 00:00 0                  [vdso]",
            *extra,
        ]
        (self.tree.proc / str(pid) / "maps").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def unit_record(self, main: int) -> dict[str, Any]:
        return {
            "context": {
                "ID": "hyperlab-quickshell.service",
                "Transient": False,
                "FragmentPath": str(self.unit_file),
                "Description": "HyperLab shared Quickshell presentation for Hyprland",
                "Service": {"Type": "simple", "ExecStart": [{
                    "path": str(self.program), "arguments": list(self.resolver.PANEL_ARGV),
                    "ignoreFailure": False, "viaShell": False}]},
            },
            "runtime": {
                "LoadState": "loaded", "ActiveState": "active", "SubState": "running",
                "NeedDaemonReload": False,
                "CGroup": {"ID": 16650, "Path": self.group()},
                "Service": {"MainPID": {"pid": main, "pidfdId": self.pidfds[main],
                                        "bootId": "d27b2477f0e0402f8c0abc28ce1b14d4"}},
            },
        }

    @contextmanager
    def record_changed(self, change: Callable[[dict], None]) -> Iterator[None]:
        saved = copy.deepcopy(self.record)
        change(self.record)
        try:
            yield
        finally:
            self.record = saved

    @contextmanager
    def file_changed(self, path: Path, content: str) -> Iterator[None]:
        saved = path.read_bytes()
        path.write_text(content, encoding="utf-8")
        try:
            yield
        finally:
            path.write_bytes(saved)

    def resolve(self, pid: int = PANEL, app_id: str = "org.quickshell") -> dict:
        return self.tree.resolve(pid, app_id)


@contextmanager
def fixture(resolver) -> Iterator[Panel]:
    with tempfile.TemporaryDirectory(prefix="custosphera-panel-") as name:
        panel = Panel(Path(name), resolver)
        # The walk to a domain record reads its directories by descriptor.
        above = [os.stat(path) for path in panel.above]
        real_fstat = os.fstat

        def fstat(descriptor: int) -> os.stat_result:
            result = real_fstat(descriptor)
            if any(os.path.samestat(result, directory) for directory in above):
                return root_directory(result)
            return result

        try:
            with patch.object(os, "fstat", fstat):
                yield panel
        finally:
            panel.server.close()


def check_installed_panel(resolver) -> None:
    """Contract 1: the panel as installed reads Host, also while it starts programs."""
    with fixture(resolver) as panel:
        tree = panel.tree
        scans: list[str] = []
        real_table, real_detect = resolver.process_table, resolver.detect_transport

        def counted_table(proc_root):
            scans.append("table")
            return real_table(proc_root)

        def counted_detect(**kwargs):
            scans.append("detect")
            return real_detect(**kwargs)

        resolver.process_table, resolver.detect_transport = counted_table, counted_detect
        require_panel(panel.resolve(), PANEL, "the installed panel")
        require(len(panel.server.requests) == 1,
                "the user manager was not asked once for one answer")
        # Every answer reads everything again: nothing is kept between two.
        require_panel(panel.resolve(), PANEL, "the installed panel asked again")
        require(len(panel.server.requests) == 2, "the second answer reused the first")

        # What spoiled the process proof on the Nitro: a status bridge that
        # starts and ends, a libvirt query, a child of another account, a
        # pipe with one end, an unconnected socket.
        tree.process(701, PANEL, "python3", session=PANEL,
                     fds=("socket:[777001]", "pipe:[777002]"))
        tree.process(702, PANEL, "virsh", session=PANEL,
                     argv=("virsh", "-c", "qemu:///system", "list", "--all", "--name"))
        tree.foreign(703, PANEL)
        require_panel(panel.resolve(), PANEL, "the panel with busy children")

        # A child starts and another ends while the answer is read.
        real_manager = resolver.manager_unit

        def churning(runtime_dir, unit):
            if (tree.proc / "702").exists():
                tree.remove(702)
            if not (tree.proc / "704").exists():
                tree.process(704, PANEL, "python3", session=PANEL)
            return real_manager(runtime_dir, unit)

        resolver.manager_unit = churning
        try:
            require_panel(panel.resolve(), PANEL, "the panel while it starts and ends programs")
        finally:
            resolver.manager_unit = real_manager
        require(scans == [], f"the panel's answer scanned the processes: {scans}")
        resolver.process_table, resolver.detect_transport = real_table, real_detect


def check_lookalikes(resolver) -> None:
    """Contract 2: whatever only looks like the panel reads Unknown."""
    with fixture(resolver) as panel:
        tree = panel.tree
        # Another process with the panel's class and title, holding what the
        # panel holds. Its own proof fails; the class adds nothing.
        tree.process(720, MANAGER, "python3", argv=("python3", "-m", "panel"))
        tree.foreign(721, 720)
        for title in ("Custosphera", "Machines"):
            answer = tree.resolver.resolve(
                repo=tree.checkout,
                surface={"pid": 720, "app_id": "org.quickshell", "window_id": "0x2d0",
                         "xwayland": False, "title": title},
                registry={"version": 1, "entries": []},
                proc_root=tree.proc, runtime_dir=tree.runtime)
            require_unknown(answer, f"a program with the panel's class and title {title!r}",
                            refusal="descendant-not-inspectable")
        # A quiet one, whose processes reach nothing: under any other class
        # it is a host window, under the panel's it is not the panel.
        tree.process(724, MANAGER, "python3", argv=("python3", "-m", "quiet"))
        FIXTURES.require_host(tree.resolve(724, "org.example.tool"), 724,
                              "a quiet program under a class of its own")
        for title in ("Custosphera", "Machines"):
            answer = tree.resolver.resolve(
                repo=tree.checkout,
                surface={"pid": 724, "app_id": "org.quickshell", "window_id": "0x2d4",
                         "xwayland": False, "title": title},
                registry={"version": 1, "entries": []},
                proc_root=tree.proc, runtime_dir=tree.runtime)
            require_unknown(answer, f"a quiet program with the panel's class and title {title!r}")
        # The real panel with the same child still reads Host.
        tree.foreign(722, PANEL)
        require_panel(panel.resolve(), PANEL, "the panel with a child of another account")

        # A second quickshell with another configuration, and one with the
        # panel's own, started by hand outside the unit (and moved into its
        # cgroup), in the operator's session.
        panel.panel(730, argv=(str(panel.program), "-c", "other"))
        require_unknown(panel.resolve(730), "a second qs with another configuration")
        panel.panel(731, argv=(str(panel.program), "-p", str(panel.config)))
        require_unknown(panel.resolve(731), "a second qs given the panel's path")
        panel.panel(732)
        require_unknown(panel.resolve(732), "a second qs -c hyperlab outside the unit")
        require_panel(panel.resolve(), PANEL, "the panel beside a second qs")
        # The same PID number, another process: the pidfd identity differs.
        panel.pidfds[PANEL] += 1
        require_unknown(panel.resolve(), "a new process under the panel's old PID")
        panel.pidfds[PANEL] -= 1

        # The user manager's view of the unit.
        user_unit = f"{panel.home}/.config/systemd/user/hyperlab-quickshell.service"
        for change, what in (
            (lambda r: r["context"].__setitem__("DropInPaths", [
                f"{panel.home}/.config/systemd/user/hyperlab-quickshell.service.d/override.conf"]),
             "a user drop-in"),
            (lambda r: r["context"].__setitem__("DropInPaths", [
                f"{panel.home}/.config/systemd/user/hyperlab-.service.d/override.conf"]),
             "a user drop-in for every hyperlab- unit"),
            (lambda r: r["runtime"].__setitem__("NeedDaemonReload", True),
             "a unit changed on disk since it was loaded"),
            (lambda r: r["context"].__setitem__("FragmentPath", user_unit),
             "a user unit masking the installed one"),
            (lambda r: r["context"].__setitem__("SourcePath", "/run/user/generated"),
             "a generated unit"),
            (lambda r: r["context"].__setitem__("Transient", True), "a transient unit"),
            (lambda r: r["context"]["Service"]["ExecStart"][0]["arguments"].append("--debug"),
             "another ExecStart"),
            (lambda r: r["context"]["Service"]["ExecStart"].append(
                r["context"]["Service"]["ExecStart"][0]), "two ExecStart lines"),
            (lambda r: r["runtime"].__setitem__("ActiveState", "deactivating"),
             "a unit on its way out"),
            (lambda r: r["runtime"].__setitem__("LoadState", "not-found"),
             "a unit whose file is gone"),
            (lambda r: r["runtime"]["Service"]["MainPID"].__setitem__("pid", 732),
             "another main process"),
            (lambda r: r["runtime"]["Service"]["MainPID"].pop("pidfdId"),
             "a main process without its pidfd identity"),
            (lambda r: r["runtime"]["CGroup"].__setitem__("Path", panel.group("other.service")),
             "another cgroup"),
            (lambda r: r.pop("runtime"), "an answer without the unit's state"),
        ):
            with panel.record_changed(change):
                require_unknown(panel.resolve(), f"the panel under {what}")
        for raw, what in (
            (json.dumps({"error": "io.systemd.Unit.NoSuchUnit", "parameters": {}}).encode()
             + b"\0", "a manager that does not know the unit"),
            (b'{"parameters": {"context": {}, "context": {}}}\0', "an ambiguous answer"),
            (json.dumps({"parameters": panel.record}).encode() + b"\0{}\0", "two answers"),
            (b"", "no answer"),
        ):
            panel.raw = raw
            require_unknown(panel.resolve(), f"the panel with {what}")
            panel.raw = None
        # Someone other than the panel's parent, or not the manager, answers.
        panel.peer = 720
        require_unknown(panel.resolve(), "an answer from a process that is not the panel's parent")
        panel.peer = MANAGER
        # The manager's socket answered by another account.
        panel.peer_uid = OWN_UID + 1
        require_unknown(panel.resolve(), "an answer from another account's socket")
        panel.peer_uid = OWN_UID
        cgroup = tree.proc / str(MANAGER) / "cgroup"
        with panel.file_changed(cgroup, f"0::/user.slice/user-{OWN_UID}.slice/session-2.scope\n"):
            require_unknown(panel.resolve(), "an answer from a process outside the manager's scope")
        panel.server.close()
        require_unknown(panel.resolve(), "the panel with no user manager to ask")


def check_installation(resolver) -> None:
    """Contract 2: a user configuration, file or library replaces nothing."""
    with fixture(resolver) as panel:
        tree = panel.tree
        qml = panel.config / "ShellState.qml"

        # A QML file anyone may write, or another account's.
        qml.chmod(0o666)
        require_unknown(panel.resolve(), "the panel with a QML file anyone may write")
        qml.chmod(0o664)
        require_unknown(panel.resolve(), "the panel with a QML file its group may write")
        qml.chmod(0o644)
        for path, what in (
            (qml, "a QML file of another account"),
            (panel.config / "shaders", "a QML directory of another account"),
            (panel.config.parent, "a configuration root of another account"),
            (panel.unit_file, "a unit file of another account"),
            (panel.executable, "a program of another account"),
            (panel.library, "a library of another account"),
            (panel.system / "usr/lib", "a library directory of another account"),
        ):
            panel.foreign.add(str(path))
            require_unknown(panel.resolve(), f"the panel with {what}")
            panel.foreign.discard(str(path))
        (panel.config / "shaders").chmod(0o777)
        require_unknown(panel.resolve(), "the panel with a QML directory anyone may write")
        (panel.config / "shaders").chmod(0o755)
        (panel.config / "Extra.qml").symlink_to(panel.home / "Extra.qml")
        require_unknown(panel.resolve(), "the panel with a link in its QML")
        (panel.config / "Extra.qml").unlink()
        require_panel(panel.resolve(), PANEL, "the panel restored")

        # The command the unit runs names another program, root's as well.
        other = panel.system / "usr/bin/other"
        other.write_text("#!/bin/sh\n", encoding="utf-8")
        other.chmod(0o755)
        panel.program.unlink()
        panel.program.symlink_to("other")
        require_unknown(panel.resolve(), "the panel whose command names another program")
        panel.program.unlink()
        panel.program.symlink_to("quickshell")
        require_panel(panel.resolve(), PANEL, "the panel with its program again")

        # The proven panel showing a console's app id still needs that
        # console's registration.
        FIXTURES.require_refused(panel.resolve(app_id="remote-viewer"), None,
                                 "the panel showing a managed console's app id",
                                 reason="managed-surface-not-registered")

        # A user configuration Quickshell would load first.
        for name in ("hyperlab", "manifest.conf"):
            place = panel.home / ".config/quickshell" / name
            place.parent.mkdir(exist_ok=True)
            place.mkdir() if name == "hyperlab" else place.write_text("hyperlab = /x\n")
            require_unknown(panel.resolve(), f"the panel with ~/.config/quickshell/{name}")
            place.rmdir() if name == "hyperlab" else place.unlink()
        require_panel(panel.resolve(), PANEL, "the panel beside an empty user quickshell directory")

        # An environment that chooses what the panel loads.
        environ = tree.proc / str(PANEL) / "environ"
        for name, value in (
            ("LD_LIBRARY_PATH", f"{panel.home}/.cache"),
            ("LD_PRELOAD", f"{panel.home}/.cache/libQt6Core.so.6"),
            ("QML2_IMPORT_PATH", f"{panel.home}/qml"),
            ("QML_IMPORT_PATH", f"{panel.home}/qml"),
            ("QT_PLUGIN_PATH", f"{panel.home}/plugins"),
            ("QS_CONFIG_PATH", f"{panel.home}/shell.qml"),
            ("QS_MANIFEST", f"{panel.home}/manifest.conf"),
            ("XDG_CONFIG_HOME", f"{panel.home}/elsewhere"),
            ("XDG_CONFIG_DIRS", f"{panel.home}/xdg:/etc/xdg"),
            ("HOME", f"{panel.home}/elsewhere"),
            ("QS_DISABLE_FILE_WATCHER", "0"),
        ):
            env = panel.environment()
            env[name] = value
            with panel.file_changed(environ, ""):
                environ.write_bytes(b"".join(f"{k}={v}".encode() + b"\0" for k, v in env.items()))
                require_unknown(panel.resolve(), f"the panel started with {name}={value}")
        env = panel.environment()
        del env["QS_DISABLE_FILE_WATCHER"]
        with panel.file_changed(environ, ""):
            environ.write_bytes(b"".join(f"{k}={v}".encode() + b"\0" for k, v in env.items()))
            require_unknown(panel.resolve(), "the panel without its unit's environment")
            environ.write_bytes(environ.read_bytes() + b"HOME=/root\0")
            require_unknown(panel.resolve(), "the panel with two homes")

        # The code it runs: a library replaced since it was mapped, one deleted.
        maps = tree.proc / str(PANEL) / "maps"
        saved = maps.read_text(encoding="utf-8")
        panel.maps(PANEL, [(panel.executable, "r-xp")], extra=(
            f"7f3000000000-7f3000001000 r-xp 00000000 00:23 {os.lstat(panel.library).st_ino + 1}"
            f"      {panel.library}",))
        require_unknown(panel.resolve(), "the panel running a library replaced since")
        panel.maps(PANEL, [(panel.executable, "r-xp")], extra=(
            f"7f3000000000-7f3000001000 r-xp 00000000 00:23 4711      {panel.library} (deleted)",))
        require_unknown(panel.resolve(), "the panel running a deleted library")
        panel.maps(PANEL, [(panel.executable, "r-xp")], extra=("not a map line",))
        require_unknown(panel.resolve(), "the panel with an unreadable memory map")
        maps.write_text(saved, encoding="utf-8")
        require_panel(panel.resolve(), PANEL, "the panel with its own map again")

        # The process itself.
        directory = tree.proc / str(PANEL)
        for path, content, what in (
            (directory / "status",
             f"Name:\tqs\nUid:\t{OWN_UID}\t{OWN_UID}\t{OWN_UID}\t{OWN_UID}\nTracerPid:\t4242\n",
             "a traced panel"),
            (directory / "status",
             f"Name:\tqs\nUid:\t{OWN_UID}\t{OWN_UID + 1}\t{OWN_UID}\t{OWN_UID}\nTracerPid:\t0\n",
             "a panel with another effective account"),
            (directory / "cgroup", f"0::{panel.group('other.service')}\n", "a panel moved out"),
            (directory / "cmdline", "/usr/bin/qs\0-c\0hyperlab\0", "a panel started by another path"),
        ):
            with panel.file_changed(path, content):
                require_unknown(panel.resolve(), f"the panel as {what}")
        for link, target, what in (("ns/mnt", "mnt:[4026532000]", "another mount namespace"),
                                   ("ns/user", "user:[4026532001]", "another user namespace"),
                                   ("root", "/srv/chroot", "another root")):
            path = directory / link
            path.unlink()
            path.symlink_to(target)
            require_unknown(panel.resolve(), f"the panel in {what}")
            path.unlink()
            path.symlink_to({"ns/mnt": "mnt:[4026531832]",
                             "ns/user": "user:[4026531837]"}.get(link, "/"))
        (directory / "stat").write_text((directory / "stat").read_text().replace(
            f" {MANAGER} ", " 1 ", 1), encoding="utf-8")
        require_unknown(panel.resolve(), "a panel whose parent is not the user manager")


def check_home_library(resolver) -> None:
    """Contract 2: a library below the home is refused for who owns it."""
    with fixture(resolver) as panel:
        panel.maps(PANEL, [(panel.executable, "r-xp"), (panel.user_library, "r-xp")])
        require_unknown(panel.resolve(), "the panel running a library from the home directory")
        # Root's library in a directory of the operator's, who may replace it.
        panel.roots.add(str(panel.user_library))
        require_unknown(panel.resolve(),
                        "the panel running a library of root's from the operator's home directory")
        # With every directory root's as well nothing else refuses it: the
        # owner alone decided the two answers above.
        panel.roots.update((str(panel.home), str(panel.user_library.parent)))
        require_panel(panel.resolve(), PANEL, "the panel running a library only root may change")


def check_freshness(resolver) -> None:
    """The proof runs within the one-second bound and ends on the same process."""
    with fixture(resolver) as panel:
        real_clock = resolver.evidence_clock
        for seconds, proven in ((0.9, True), (1.2, False)):
            resolver.evidence_clock = iter((5000.0, 5000.0 + seconds)).__next__
            try:
                answer = panel.resolve()
            finally:
                resolver.evidence_clock = real_clock
            if proven:
                require_panel(answer, PANEL, f"the panel proven in {seconds} s")
            else:
                require_unknown(answer, f"the panel proven in {seconds} s",
                                refusal="host-evidence-stale")
        # The caller's deadline, earlier than the second: the instant the
        # answer on screen runs out.
        answer = resolver.resolve(
            repo=panel.tree.checkout,
            surface={"pid": PANEL, "app_id": "org.quickshell", "window_id": "0x2bc",
                     "xwayland": False},
            registry={"version": 1, "entries": []}, proc_root=panel.tree.proc,
            runtime_dir=panel.tree.runtime, evidence_deadline=resolver.evidence_clock() - 0.01)
        require_unknown(answer, "the panel proven after its caller's deadline",
                        refusal="host-evidence-stale")
        real_manager = resolver.manager_unit

        def replaced(runtime_dir, unit):
            answer = real_manager(runtime_dir, unit)
            panel.pidfds[PANEL] += 1
            return answer

        resolver.manager_unit = replaced
        try:
            require_unknown(panel.resolve(), "a panel replaced while it was read")
        finally:
            resolver.manager_unit = real_manager


def check_consoles(resolver) -> None:
    """Contract 3: a window the panel opens keeps its own answer."""
    with fixture(resolver) as panel:
        tree = panel.tree
        # The managed SSH terminal: a Foot below the panel, ssh to dev-01.
        tree.terminal(800, 801, parent=PANEL)
        tree.ssh(802, 801, 801, "sid")
        FIXTURES.require_detected(tree.resolve(800, "foot"), "dev", "sid", "ssh",
                                  "an SSH terminal the panel opened")
        # A SPICE console.
        tree.domain("srv-tz-01", 401, spice=("tcp", "5901"))
        tree.process(810, PANEL, "remote-viewer", session=810,
                     argv=("remote-viewer", "spice://127.0.0.1:5901"))
        tree.connect_tcp(810, 5901)
        FIXTURES.require_detected(tree.resolve(810, "remote-viewer"), "services", "srv-tz-01",
                                  "spice-console", "a SPICE console the panel opened")
        # A Looking Glass client.
        socket_path = str(tree.spice / "arch-dev-vfio.sock")
        tree.domain("arch-dev-vfio", 402, spice=("unix", socket_path), device=tree.device)
        tree.process(820, PANEL, "looking-glass-client", session=820, fds=(tree.device,),
                     argv=("looking-glass-client", "-F"))
        tree.connect_unix(820, socket_path)
        FIXTURES.require_detected(tree.resolve(820, "looking-glass-client"), "dev",
                                  "arch-dev-vfio", "looking-glass",
                                  "a Looking Glass client the panel opened")
        # The panel with all three open is still the panel.
        require_panel(panel.resolve(), PANEL, "the panel with three consoles open")
        # A console's own window never borrows the panel's identity, also
        # when it calls itself the panel.
        FIXTURES.require_detected(tree.resolve(800, "org.quickshell"), "dev", "sid", "ssh",
                                  "an SSH terminal the panel opened, named like the panel")


def check_installed_names() -> None:
    """The resolver's panel is the one the roles install."""
    resolver = load("surface_provenance_names", RESOLVER)
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str  # type: ignore[assignment]
    unit.read_string(UNIT_SOURCE.read_text(encoding="utf-8"))
    service = unit["Service"]
    require(service["ExecStart"].split() == resolver.PANEL_ARGV
            and resolver.PANEL_ARGV[0] == resolver.PANEL_PROGRAM,
            "the unit runs another program than the resolver proves")
    environment = dict(item.split("=", 1) for item in service["Environment"].split())
    require(environment == resolver.PANEL_ENVIRONMENT,
            "the unit's environment is not the one the resolver allows")
    tasks = yaml.safe_load(HYPRLAND_TASKS.read_text(encoding="utf-8"))
    installed = [task["ansible.builtin.copy"]["dest"] for task in tasks
                 if isinstance(task, dict)
                 and task.get("ansible.builtin.copy", {}).get("src") == UNIT_SOURCE.name]
    require(installed == [resolver.PANEL_UNIT_FILE]
            and Path(resolver.PANEL_UNIT_FILE).name == resolver.PANEL_UNIT,
            f"the unit is installed elsewhere: {installed}")
    stage = yaml.safe_load(DESKTOP_VARS.read_text(encoding="utf-8"))
    require(stage["host_desktop_common_shell_stage"]["config_root"] == resolver.PANEL_CONFIG
            and resolver.PANEL_ARGV[-1] == stage["host_desktop_common_shell_stage"]["config_name"],
            "the shell is installed elsewhere than the resolver checks")
    require(resolver.SYSTEM_ROOT == "/" and resolver.ROOT_UID == 0,
            "the ownership walk does not end at the root directory, or trusts another owner")


def main() -> int:
    check_installed_names()
    check_installed_panel(load("surface_provenance_installed", RESOLVER))
    check_lookalikes(load("surface_provenance_lookalikes", RESOLVER))
    check_installation(load("surface_provenance_installation", RESOLVER))
    check_home_library(load("surface_provenance_home_library", RESOLVER))
    check_freshness(load("surface_provenance_freshness", RESOLVER))
    check_consoles(load("surface_provenance_consoles", RESOLVER))
    print("Custosphera panel identity contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
