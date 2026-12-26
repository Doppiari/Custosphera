#!/usr/bin/env python3
"""A window of a Machine's application names its Machine from the host's evidence.

Such a window belongs to the filter (tools/guest_app_filter.py), one process
per Machine (ADR 0041). Python runs many programs, so the registered PID counts
only with the filter's exact command line, which names the Machine's socket.

  1. a registered filter resolves to its Machine, network and specification,
     whatever class or title the window declares, another Machine's included;
  2. another start time, executable, script or argument, or another Machine's
     socket, is unresolved;
  3. a Python window nobody registered is never shown as a Machine's, and a
     filter nobody registered is not the host's own window either;
  4. a new Python version changes nothing for a filter that runs on it, in a
     resolver that was already running too, and what an old one left in the
     registry costs no other window its answer;
  5. the three other kinds keep their fixed executables, and their arguments
     are not looked at;
  6. the shell accepts the kind for a registered window only.

The process table, the registry and the checkout are fixtures in a temporary
directory; the entries are written by hyperlabctl's own function. One case runs
the real filter and reads the real process table.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import surface_provenance_contract as provenance

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl import surface_registry  # noqa: E402

SHELL = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml"
KIND = "guest-app"
PYTHON = "/usr/bin/python3"
FIXED = {
    "looking-glass": "/usr/local/bin/looking-glass-client",
    "spice-console": "/usr/bin/virt-viewer",
    "ssh": "/usr/bin/foot",
}
# A Machine of the fixture and its network.
MACHINE, NETWORK = "sid", "dev"
OTHER, OTHER_NETWORK = "srv-tz-01", "services"


def require(ok: bool, message: str) -> None:
    if not ok:
        raise SystemExit(f"Guest application provenance contract: {message}")


class Host:
    """One host: a checkout, a process table, a registry and its Python."""

    def __init__(self, temp: Path) -> None:
        self.resolver: ModuleType = provenance.load_module()
        self.tree = provenance.ProcTree(temp, self.resolver)
        self.registry = self.tree.runtime / "hyperlab/surface-provenance.json"
        self.script = self.tree.repo.resolve() / "tools/guest_app_filter.py"
        self.link = temp / "python3"
        self.versions = temp / "versions"
        self.versions.mkdir()
        self.resolver.PYTHON = self.link
        surface_registry.PYTHON = self.link
        self.install("python3.14")

    def install(self, version: str) -> None:
        """This Python is now the one that /usr/bin/python3 leads to."""
        program = self.versions / version
        program.write_text("#!/bin/sh\n", encoding="utf-8")
        self.tree.exe[version] = program
        self.link.unlink(missing_ok=True)
        self.link.symlink_to(program)
        self.version = version

    def socket(self, machine: str) -> str:
        return str(self.tree.runtime / "custosphera-apps" / machine / "wayland-0")

    def argv(self, machine: str = MACHINE) -> tuple[str, ...]:
        return (PYTHON, "-I", "-B", str(self.script), "--socket", self.socket(machine))

    def spec(self, machine: str) -> Path:
        specs = self.tree.repo / "vm-specs"
        return next(path for path in (specs / f"{machine}.yml", specs / f".generated/{machine}.yml")
                    if path.exists())

    def start(self, pid: int, argv: tuple[str, ...], *, exe: str | None = None) -> None:
        self.tree.process(pid, 1, exe or self.version, comm="python3", argv=argv)

    def register(self, pid: int, machine: str = MACHINE) -> None:
        surface_registry.register_managed_surface(
            spec_path=self.spec(machine), domain=machine, surface_kind=KIND, executable=PYTHON,
            runtime_root=self.tree.runtime, proc_root=self.tree.proc, pid=pid)

    def answer(self, pid: int, app_id: str = "kitty", title: str = "~") -> dict:
        """What the shell's resolver process says, from the registry file on."""
        os.environ["XDG_RUNTIME_DIR"] = str(self.tree.runtime)
        reply = self.resolver.stream_answer(
            repo=self.tree.repo,
            raw=json.dumps({"request": 1, "surface": {
                "pid": pid, "app_id": app_id, "title": title, "window_id": f"0x{pid:x}",
                "xwayland": False}}),
            registry_path=self.registry, proc_root=self.tree.proc)
        require(reply["status"] == "ok", f"the resolver answers nothing at all: {reply}")
        return reply["provenance"]


def require_machine(host: Host, answer: dict, machine: str, network: str, what: str) -> None:
    spec = host.spec(machine)
    expected = {
        "resolved": True, "trust": network, "presentation_identity": network,
        "network_profile": network, "domain": machine, "trust_source": "host-owned-vm-spec",
        "surface_class": "managed-guest", "surface_kind": KIND,
        "reason": "managed-surface-resolved", "spec": str(spec.resolve()),
        "spec_sha256": hashlib.sha256(spec.read_bytes()).hexdigest(),
        "guest_metadata_authoritative": False,
    }
    found = {key: answer.get(key) for key in expected}
    require(found == expected, f"{what} does not read {machine} on {network}: {answer}")


def require_unresolved(answer: dict, reason: str, what: str) -> None:
    require(answer["resolved"] is False and answer["trust"] is None and answer["domain"] is None
            and answer["network_profile"] is None and answer["wallpaper_allowed"] is False
            and answer["rgb_allowed"] is False and answer["surface_class"] == "managed-unresolved",
            f"contract 2: {what} is shown as a Machine's: {answer}")
    require(answer["reason"] == reason, f"contract 2: {what} reads {answer['reason']}, not {reason}")


def check_origin(host: Host) -> None:
    host.start(700, host.argv())
    host.start(701, host.argv(OTHER))
    host.register(700)
    host.register(701, OTHER)
    for app_id, title in (("kitty", "~"), ("", ""), (OTHER, f"{OTHER} · {OTHER_NETWORK}"),
                          ("win11clean-valley", "CLEAN"), ("looking-glass-client", "HOST"),
                          ("hyperlab-managed-ssh", "lab-01"), ("org.quickshell", "HOST")):
        require_machine(host, host.answer(700, app_id, title), MACHINE, NETWORK,
                        f"contract 1: the filter's window that calls itself {app_id!r}, {title!r}")
    require_machine(host, host.answer(701, MACHINE, MACHINE), OTHER, OTHER_NETWORK,
                    "contract 1: the filter of the second Machine")


def check_real_filter(host: Host) -> None:
    """The real program, as the kernel describes it, not as the fixture does."""
    host.resolver.PYTHON = surface_registry.PYTHON = Path(PYTHON)
    host.tree.proc = Path("/proc")
    host.script.parent.mkdir()
    shutil.copyfile(ROOT / "tools/guest_app_filter.py", host.script)
    place = Path(host.socket(MACHINE)).parent
    place.mkdir(parents=True)
    place.chmod(0o700)
    environment = {"XDG_RUNTIME_DIR": str(host.tree.runtime), "WAYLAND_DISPLAY": "wayland-1"}
    with subprocess.Popen(host.argv(), env=environment, stdout=subprocess.PIPE, text=True) as program:
        try:
            require(program.stdout is not None and program.stdout.readline() == "ready\n",
                    "contract 1: the real filter does not start")
            host.register(program.pid)
            require_machine(host, host.answer(program.pid, OTHER, OTHER), MACHINE, NETWORK,
                            "contract 1: the real filter")
        finally:
            program.terminate()


def check_refusals(host: Host) -> None:
    good = host.argv()
    script = str(host.script)
    arguments = {
        "another Machine's socket": host.argv(OTHER),
        "another script": (*good[:3], str(host.script.with_name("surface_provenance.py")), *good[4:]),
        "a script of that name elsewhere": (*good[:3], "/tmp/guest_app_filter.py", *good[4:]),
        "a relative script": (*good[:3], "tools/guest_app_filter.py", *good[4:]),
        "no script": (PYTHON,),
        "an argument more": (*good, "--verbose"),
        "an empty argument more": (*good, ""),
        "a second socket": (*good, "--socket", host.socket(OTHER)),
        "no socket": good[:4],
        "the socket joined to its option": (*good[:4], f"--socket={good[5]}"),
        "another socket of the Machine": (*good[:5], good[5][:-1] + "1"),
        "a socket outside the runtime directory": (*good[:5], f"/tmp/custosphera-apps/{MACHINE}/wayland-0"),
        "a socket path spelled with dots": (*good[:5], good[5].replace("/wayland-0", "/../sid/wayland-0")),
        "no isolation": (PYTHON, "-B", *good[3:]),
        "another order": (PYTHON, "-B", "-I", *good[3:]),
        "joined options": (PYTHON, "-IB", *good[3:]),
        "code before the script": (PYTHON, "-I", "-B", "-c", "pass", script, *good[4:]),
        "another name for Python": ("python3", *good[1:]),
        "the versioned Python": (f"{PYTHON}.14", *good[1:]),
    }
    for number, (what, argv) in enumerate(arguments.items(), start=710):
        host.start(number, argv)
        host.register(number)
        require_unresolved(host.answer(number), "registered-arguments-mismatch", what)

    host.start(740, good)
    host.register(740)
    command = host.tree.proc / "740/cmdline"
    for what, raw in (("a command line that is not text", b"\xff\0"), ("an empty command line", b"")):
        command.write_bytes(raw)
        require_unresolved(host.answer(740), "registered-arguments-mismatch", what)
    command.unlink()
    require_unresolved(host.answer(740), "registered-arguments-mismatch", "an unreadable command line")

    host.start(741, good)
    host.register(741)
    stat = host.tree.proc / "741/stat"
    stat.write_text(stat.read_text().replace(" 4242 ", " 4243 "))
    require_unresolved(host.answer(741), "registered-pid-start-time-mismatch", "another start time")

    host.start(742, good, exe="foot")
    host.register(742)
    require_unresolved(host.answer(742), "registered-executable-mismatch", "another executable")

    # The registry's own word for the executable grants nothing either.
    entries = json.loads(host.registry.read_text())
    entry = next(item for item in entries["entries"] if item["pid"] == 742)
    entry["executable"] = str(host.tree.exe["foot"].resolve())
    host.registry.write_text(json.dumps(entries))
    require_unresolved(host.answer(742), "registered-executable-mismatch",
                       "an executable that only the registry names")

    for executable in (str(host.link.resolve()), "/usr/bin/python3.14", "/usr/bin/foot", "python3"):
        try:
            surface_registry.register_managed_surface(
                spec_path=host.spec(MACHINE), domain=MACHINE, surface_kind=KIND, executable=executable,
                runtime_root=host.tree.runtime, proc_root=host.tree.proc, pid=741)
        except surface_registry.Unavailable:
            continue
        require(False, f"contract 2: the registry takes the executable {executable} from a request")


def check_unregistered(host: Host) -> None:
    host.start(750, host.argv())
    host.register(750)
    host.start(751, (PYTHON, "/home/sid/game.py"))
    host.start(752, host.argv())
    # The application's end of the connection is held outside the filter.
    host.tree.unix_table[8001] = (host.socket(MACHINE), 8002, int(socket.SOCK_STREAM), 1, provenance.OWN_UID)
    host.tree.unix_table[8002] = (None, 8001)
    host.tree.descriptor(752, 5, "socket:[8001]", "02")
    for app_id in ("kitty", MACHINE, "guest-app"):
        for pid, what in ((751, "a Python program"), (752, "a filter nobody registered")):
            answer = host.answer(pid, app_id, MACHINE)
            require(answer["domain"] is None and answer["network_profile"] is None
                    and answer["trust"] in (None, "host"),
                    f"contract 3: {what} is shown as a Machine's: {answer}")
        require(answer["resolved"] is False and answer["trust"] is None,
                f"contract 3: a filter nobody registered is a host window: {answer}")


def check_new_python(host: Host) -> None:
    host.start(760, host.argv())
    host.register(760)
    require_machine(host, host.answer(760), MACHINE, NETWORK, "contract 4: the filter before the update")
    # The same resolver process goes on; the old filter still runs.
    host.install("python3.15")
    host.start(761, host.argv(OTHER))
    host.register(761, OTHER)
    recorded = {entry["pid"]: entry["executable"] for entry in json.loads(host.registry.read_text())["entries"]}
    require(recorded.get(761) == str((host.versions / "python3.15").resolve()),
            f"contract 4: the new filter is registered with {recorded.get(761)}")
    require(760 in recorded, "contract 4: the old filter's entry is gone, so its case proves nothing")
    require_machine(host, host.answer(761), OTHER, OTHER_NETWORK, "contract 4: a filter on the new Python")
    require_unresolved(host.answer(760), "registered-executable-mismatch", "a filter on the old Python")


def check_other_kinds(host: Host) -> None:
    for name, module in (("resolver", provenance.load_module()), ("registry", surface_registry)):
        programs = module.EXPECTED_EXECUTABLES
        require(programs == {**FIXED, KIND: PYTHON}, f"contract 5: the {name} expects {programs}")
        for kind, path in FIXED.items():
            require(module.expected_executable(kind) == path,
                    f"contract 5: the {name} expects another executable for {kind}")
    kinds = host.resolver.MANAGED_SURFACE_KINDS
    require(sorted(kinds) == sorted((*FIXED, KIND)), f"contract 5: the resolver knows {kinds}")

    foot = str(host.tree.exe["foot"].resolve())
    host.resolver.EXPECTED_EXECUTABLES["ssh"] = foot
    host.start(770, ("foot", "--app-id=hyperlab-managed-ssh", "ssh"), exe="foot")
    digest = hashlib.sha256(host.spec(MACHINE).read_bytes()).hexdigest()
    entry = provenance.registry_entry(pid=770, start="4242", executable=foot, kind="ssh",
                                      domain=MACHINE, spec_sha=digest)
    host.registry.parent.mkdir(mode=0o700)
    host.registry.touch(mode=0o600)
    host.registry.write_text(json.dumps({"version": 1, "entries": [entry]}))
    answer = host.answer(770)
    require(answer["trust"] == NETWORK and answer["surface_kind"] == "ssh",
            f"contract 5: a registered terminal is refused: {answer}")
    # A fixed kind with another executable still refuses the registry as a whole.
    entry["executable"] = "/usr/bin/xterm"
    host.registry.write_text(json.dumps({"version": 1, "entries": [entry]}))
    try:
        host.resolver.load_registry(host.registry)
    except host.resolver.ProvenanceError:
        return
    require(False, "contract 5: the registry may name another executable for a fixed kind")


def check_shell(_host: Host) -> None:
    source = SHELL.read_text(encoding="utf-8")
    found = re.findall(r"const guestClasses = (\{.*?\n        \});", source, re.DOTALL)
    require(len(found) == 1, "contract 6: the shell's window classes are not where they were")
    classes = json.loads(found[0])
    require(classes == {
        "managed-guest": {"code": "managed-surface-resolved", "kinds": [*FIXED, KIND]},
        "detected-guest": {"code": "detected-transport-resolved", "kinds": [*FIXED, "serial-console"]},
    }, f"contract 6: the shell accepts {classes}")


def main() -> int:
    checks: tuple[Callable[[Host], None], ...] = (
        check_origin, check_real_filter, check_refusals, check_unregistered, check_new_python,
        check_other_kinds, check_shell)
    environment = os.environ.get("XDG_RUNTIME_DIR")
    link = surface_registry.PYTHON
    try:
        for check in checks:
            with tempfile.TemporaryDirectory(prefix="hyperlab-guest-app-") as name:
                check(Host(Path(name)))
    finally:
        surface_registry.PYTHON = link
        if environment is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = environment
    print("GUEST_APP_SURFACE_PROVENANCE_CONTRACT=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
