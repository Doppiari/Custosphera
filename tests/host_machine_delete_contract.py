#!/usr/bin/env python3
"""Behavioural contract for `privatestack-machine-delete NAME` (ADR 0053).

The real program runs in its own session on a PTY, in a temporary checkout,
against recording `hyperlabctl` and `ansible-playbook` programs. Both write
into one list, so the order of the calls across the two is what is compared.
The inventory rows are built as `hyperlabctl machine inventory` builds them;
the playbook's exit status and the answer of `forget` are set per case.

  1. A shut-off Machine: the inventory read, the registry's own `vm.destroy`
     command with the terminal as its input, then `forget`, whose every
     removal and move is printed in its order.
  2. A playbook that does not end with 0: `forget` is not called, and the
     exit status is the playbook's.
  3. Every refusal runs neither the playbook nor `forget`. What
     `hyperlabctl` reads of real receipts and locks decides which
     provisioning verdicts are refused.
  4. A `forget` that fails after the domain is gone says so, with what
     stays and when its command still applies.
  5. A signal while the playbook runs ends the playbook and starts nothing
     else; a signal once `forget` has started changes nothing.
  6. The role installs the program, and predicts it, as root 0755.

Nothing touches libvirt, sudo or a guest.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import pty
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import host_machine_provision_contract as provision  # noqa: E402
from hyperlabctl import registry  # noqa: E402
from hyperlabctl.commands.machine import _intent_row  # noqa: E402
from hyperlabctl.machine_provision import SERVER_STEP_IDS, STEP_LABELS  # noqa: E402

SOURCE = ROOT / "roles/host_desktop_common/files/privatestack-machine-delete.py"
TASKS = ROOT / "roles/host_desktop_common/tasks/main.yml"
INSTALLED = "/usr/local/bin/privatestack-machine-delete"
PROGRAM = "privatestack-machine-delete"
MACHINE = "srv-del"
SPEC = f"vm-specs/.generated/{MACHINE}.yml"
FORGET_HINT = f"hyperlabctl machine forget {MACHINE} --confirm {MACHINE}"
KEPT = (f"{MACHINE} was not deleted. Nothing else was removed: its record, spec, runtime inventory "
        "and receipt stay.")
RETRY = "Run the first command again, and the second only after the first has ended with 0:"
HALF = (f"Do not run the second while the first fails. If `hyperlabctl machine inventory` then shows "
        f"{MACHINE} as not-created, the first stopped after it removed the domain, and part of the disk "
        "or identity state may be left: the record and the spec are what that part is found by, so see "
        "what the playbook reports before anything else is removed.")
GONE = f"The domain of {MACHINE} is gone. These stay:"
GONE_LINE = (f"{GONE} its record, spec, runtime inventory, receipt and provisioning logs, except what "
             "the message below says was removed or moved.")
WHILE = f"While `hyperlabctl machine list` still shows {MACHINE}, this command finishes it:"
BY_HAND = (f"Once the record of {MACHINE} is gone that command finds no Machine: move or remove by hand "
           "what the message above names as kept.")
PLAYBOOK_SAID = "fixture playbook output"

require = provision.require


# Records its argv, directory and terminal, prints a line, then the text of
# `playbook_says` if there is one, and exits with the number in
# `playbook_rc` (0 when there is none). While `hold` exists it
# announces itself in `ready` and waits for the program's SIGTERM, which it
# records in `terminated`, after `linger` seconds if given: "obedient" then
# exits 143, "finishes" exits 0 as a playbook that had just ended would,
# "stubborn" ignores it, and "interactive" also ends with 99 on the
# terminal's own SIGINT, as ansible-playbook does. It ignores SIGHUP, so
# only the program ends it.
PLAYBOOK_STUB = r'''
import json, os, signal, sys, time
base, args = sys.argv[1], sys.argv[2:]
def token(name):
    try:
        return open(os.path.join(base, name)).read().strip()
    except FileNotFoundError:
        return ""
entry = {"program": "ansible-playbook", "argv": args, "cwd": os.getcwd(), "tty": os.isatty(0)}
try:
    os.close(os.open("/dev/tty", os.O_RDWR))
    entry["controlling_tty"] = True
except OSError:
    entry["controlling_tty"] = False
with open(os.path.join(base, "calls.jsonl"), "a") as stream:
    stream.write(json.dumps(entry) + "\n")
print("fixture playbook output", flush=True)
if token("playbook_says"):
    print(token("playbook_says"), flush=True)
hold = token("hold")
if hold:
    def terminated(signum, frame):
        time.sleep(float(token("linger") or 0))
        with open(os.path.join(base, "terminated"), "w") as stream:
            stream.write(signal.Signals(signum).name)
        os._exit(0 if hold == "finishes" else 143)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, (lambda signum, frame: os._exit(99)) if hold == "interactive"
                  else signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN if hold == "stubborn" else terminated)
    with open(os.path.join(base, "ready.tmp"), "w") as stream:
        stream.write(str(os.getpid()))
    os.rename(os.path.join(base, "ready.tmp"), os.path.join(base, "ready"))
    time.sleep(60)
    sys.exit(0)
sys.exit(int(token("playbook_rc") or 0))
'''

# Records its argv and terminal. `machine inventory` answers inventory.out,
# inventory.err and inventory_rc; `machine forget` answers forget.out,
# forget.err and forget_rc. While inventory_hold or forget_hold holds a
# number it announces itself (inventory_ready, forget_ready), records every
# ending signal it receives in forget_signalled or inventory_signalled, and
# answers only after that many seconds.
CLI_STUB = r'''
import json, os, signal, sys, time
base, args = sys.argv[1], sys.argv[2:]
def token(name):
    try:
        return open(os.path.join(base, name)).read()
    except FileNotFoundError:
        return ""
with open(os.path.join(base, "calls.jsonl"), "a") as stream:
    stream.write(json.dumps({"program": "hyperlabctl", "argv": args, "tty": os.isatty(0)}) + "\n")
kind = "forget" if "forget" in args else "inventory" if "inventory" in args else ""
if not kind:
    sys.exit(97)
hold = token(kind + "_hold").strip()
if hold:
    def signalled(signum, frame):
        with open(os.path.join(base, kind + "_signalled"), "a") as stream:
            stream.write(signal.Signals(signum).name + "\n")
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, signalled)
    with open(os.path.join(base, kind + "_ready.tmp"), "w") as stream:
        stream.write(str(os.getpid()))
    os.rename(os.path.join(base, kind + "_ready.tmp"), os.path.join(base, kind + "_ready"))
    end = time.monotonic() + float(hold)
    while time.monotonic() < end:
        time.sleep(0.05)
sys.stdout.write(token(kind + ".out"))
sys.stderr.write(token(kind + ".err"))
sys.exit(int(token(kind + "_rc").strip() or 0))
'''

LAUNCHER = """\
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("machine_delete", {source!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.CLI, module.ANSIBLE, module.POINTER = {cli!r}, {ansible!r}, Path({pointer!r})
for name, value in {limits!r}.items():
    getattr(module, name)
    setattr(module, name, value)
sys.exit(module.entry(sys.argv[1:]))
"""


def module():
    """The program as a module, for its constants only; nothing runs."""
    spec = importlib.util.spec_from_file_location("machine_delete", SOURCE)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def record(machine: str) -> dict:
    """The part of a Machine record an inventory row is made from."""
    return {"id": machine, "display_name": machine, "resources": {"memory_mb": 2048, "vcpus": 2},
            "lifecycle": "permanent", "device_capability": "standard", "network_profile": "dev",
            "gpu_handoff_profile": None, "template": {"id": "server-arch", "version": 1},
            "image": {"id": "arch", "sha256": "ab" * 32}}


FINISHED = {"status": "finished", "receipt": "finished", "record_sha256": provision.DIGEST,
            "step": None, "steps": 3, "label": None, "step_ids": list(SERVER_STEP_IDS),
            "running": False, "text": "Provisioned", "resume": None, "log": None,
            "reason": "", "checks": None, "asserted": False, "next": None}


def row(machine: str = MACHINE, state: str = "shut off", *, running: bool | None = False,
        provisioning: dict | None = None, **changes) -> dict:
    """One row of `hyperlabctl machine inventory --json`.

    A Machine without a domain and a drifted one are the rows the CLI's own
    `_intent_row()` gives; a matching domain adds what the CLI adds to it.
    """
    value = _intent_row(record(machine), state)
    if state == "configuration-drift":
        value.update(runtime_present=True, runtime_drift=True, observed_state="shut off",
                     observed_managed=True)
    elif state not in ("not-created", "runtime-unavailable"):
        value.update(runtime_present=True, runtime_drift=False, managed=True, provenance="dev",
                     network="dev", networks=["dev"], gpu="No GPU", vfio=False)
    value["provisioning"] = dict(FINISHED, running=running) if provisioning is None else provisioning
    value.update(changes)
    return value


class Pairs(list):
    """A JSON object written with its keys as they are given, a repeated
    one included."""


def written(value: object) -> str:
    """JSON text of a value; only a Pairs can repeat a key."""
    if isinstance(value, Pairs):
        return "{" + ", ".join(f"{json.dumps(key)}: {written(item)}" for key, item in value) + "}"
    if isinstance(value, dict):
        return written(Pairs(value.items()))
    if isinstance(value, list):
        return "[" + ", ".join(written(item) for item in value) + "]"
    return json.dumps(value)


def repeated(value: dict, key: str, first: object) -> Pairs:
    """The same object with `key` written twice: `first`, then its own."""
    return Pairs([(key, first), *value.items()])


def receipt(state: str, results: tuple[str, ...], reason: str = "", digest: str = provision.DIGEST) -> dict:
    """A server's provisioning receipt, as the provisioner writes it."""
    return {"schema": 1, "machine": MACHINE, "record_sha256": digest, "state": state,
            "started_at": "2026-12-29T10:00:00Z",
            "ended_at": None if state == "running" else "2026-12-29T10:05:00Z",
            "from_step": 1, "reason": reason,
            "steps": [{"id": step, "label": STEP_LABELS[step], "result": result,
                       "exit": {"ok": 0, "failed": 2}.get(result)}
                      for step, result in zip(SERVER_STEP_IDS, results, strict=True)]}


def document(rows: list) -> dict:
    return {"text": f"0/{len(rows)}", "class": "ok", "tooltip": f"{len(rows)} product Machines",
            "machines_available": True, "runtime_available": True, "machines": rows,
            "counters": {"available": True}}


class Fixture(provision.Fixture):
    """The provisioner contract's checkout, pointer and wrappers, with this
    contract's two programs, the destroy playbook and one generated spec."""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.cli = self.program("hyperlabctl", CLI_STUB)
        self.ansible = self.program("ansible-playbook", PLAYBOOK_STUB)
        self.playbook = self.repo / "playbooks/vm-destroy.yml"
        self.playbook.write_text("---\n- hosts: none\n  tasks: []\n")
        self.spec = self.repo / SPEC
        self.spec.parent.mkdir(parents=True)
        self.spec.write_text(f"name: {MACHINE}\n")
        self.inventory(row())
        self.set("forget.out", json.dumps({"machine": MACHINE, "done": self.done()}, indent=2))

    def set(self, name: str, value: object) -> None:
        (self.base / name).write_text(str(value))

    def inventory(self, *rows: dict) -> None:
        self.set("inventory.out", json.dumps(document(list(rows)), indent=2))

    def done(self) -> list[dict]:
        """What `forget` reports for a provisioned Machine, in its order."""
        state = self.state / "hyperlab"
        logs = state / "provisioning"
        kept = logs / "deleted" / f"{MACHINE}-20261229T101500Z"
        return [{"removed": str(self.runtime / f"{MACHINE}.ini")},
                {"removed": str(self.spec)},
                {"removed": str(state / "machines" / f"{MACHINE}.yml")},
                {"removed": str(logs / f"{MACHINE}.json")},
                {"moved": str(logs / f"{MACHINE}.log"), "to": f"{kept}.log"},
                {"moved": str(logs / f"{MACHINE}.log.1"), "to": f"{kept}.log.1"},
                {"removed": str(logs / f"{MACHINE}.lock")}]

    def reading(self, document: dict | str | None, *, lock: str = "") -> dict:
        """What `hyperlabctl` itself reads of this Machine's provisioning,
        from a receipt written here and, if asked, a lock that is a link."""
        self.receipts.mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in (self.state, self.state / "hyperlab", self.receipts):
            directory.chmod(0o700)
        path = self.receipts / f"{MACHINE}.json"
        if document is not None:
            path.write_text(document if isinstance(document, str) else json.dumps(document))
            path.chmod(0o600)
        if lock == "link":
            (self.receipts / f"{MACHINE}.lock").symlink_to(self.base / "elsewhere.lock")
        return provision.reading(self, MACHINE, workstation=False)

    def wait_for(self, name: str, terminal: Terminal) -> int:
        """The pid a held stub announced in the file `name`."""
        path = self.base / name
        end = time.monotonic() + 20
        while not path.exists():
            require(time.monotonic() < end and terminal.alive(),
                    f"the fixture never reached {name}: {terminal.transcript[-400:]!r}")
            terminal.pump(0.05)
        return int(path.read_text())


class Terminal(provision.Terminal):
    """The program in its own session, on a PTY that is its controlling
    terminal; reading it and waiting for it are the provisioner contract's."""

    def __init__(self, fixture: Fixture, args: list[str], *, cwd: Path | None = None,
                 limits: dict | None = None) -> None:
        launcher = fixture.base / "launcher.py"
        launcher.write_text(LAUNCHER.format(source=str(SOURCE), cli=str(fixture.cli),
                                            ansible=str(fixture.ansible),
                                            pointer=str(fixture.pointer), limits=limits or {}))
        env = {"PATH": "/usr/local/bin:/usr/bin", "HOME": str(fixture.base),
               "XDG_RUNTIME_DIR": str(fixture.runtime), "LANG": "C.UTF-8", "TERM": "xterm-256color"}
        self.transcript = b""
        self.status: int | None = None
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.chdir(cwd or fixture.repo)
                os.execve(sys.executable, [sys.executable, "-I", str(launcher), *args], env)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd

    def end(self, deadline: float = 30) -> tuple[int, str]:
        """The exit status and everything the terminal showed."""
        try:
            status = self.wait(deadline)
        except AssertionError:
            raise AssertionError(f"{PROGRAM} did not end: {self.transcript[-400:]!r}") from None
        return os.waitstatus_to_exitcode(status), self.text

    @property
    def text(self) -> str:
        return self.transcript.decode("utf-8", "replace").replace("\r\n", "\n")

    def stop(self) -> None:
        if self.alive():
            os.kill(self.pid, signal.SIGKILL)
            with contextlib.suppress(AssertionError, OSError):
                self.wait(5)


def run(fixture: Fixture, args: list[str] | None = None, *, cwd: Path | None = None,
        limits: dict | None = None) -> tuple[int, str, list[dict]]:
    terminal = Terminal(fixture, [MACHINE] if args is None else args, cwd=cwd, limits=limits)
    try:
        code, text = terminal.end()
    finally:
        terminal.stop()
    return code, text, fixture.calls


def shown(calls: list[dict]) -> list:
    """What a failure message may show of the recorded calls."""
    return [[call["program"], *call["argv"]] for call in calls]


def started(calls: list[dict]) -> list[str]:
    """Which of the two steps were started, in order."""
    return ["destroy" if call["program"] == "ansible-playbook" else "forget"
            for call in calls if call["program"] == "ansible-playbook" or "forget" in call["argv"]]


def gone(pid: int) -> bool:
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)
    return False


def said(entry: dict) -> str:
    """The line of one `done` entry, as `forget` itself prints it."""
    return (f"moved {entry['moved']} to {entry['to']}" if "moved" in entry
            else f"removed {entry['removed']}")


def in_order(text: str, parts: list[str]) -> bool:
    """Each part once, on a line of its own, in this order."""
    lines = text.splitlines()
    places = [lines.index(part) for part in parts if lines.count(part) == 1]
    return len(places) == len(parts) and places == sorted(places)


def destroy_command(fixture: Fixture) -> list[str]:
    """The registry's own vm.destroy command for this Machine's projection."""
    argv = registry.resolve("vm.destroy", repo_root=fixture.repo, spec=SPEC, domain=MACHINE)
    require(argv[0] == "ansible-playbook", f"fixture: vm.destroy is no longer a playbook: {argv}")
    return argv


def check_reviewed_names() -> None:
    """The paths the contract replaces are the reviewed ones."""
    program = module()
    require(SOURCE.read_text(encoding="utf-8").splitlines()[0] == "#!/usr/bin/python3 -I",
            "the program does not run isolated from the user's Python environment")
    require(program.CLI == "/usr/local/bin/hyperlabctl" and program.ANSIBLE == "/usr/bin/ansible-playbook"
            and str(program.POINTER) == "/etc/hyperlabctl/checkout",
            f"the program runs other programs or reads another pointer: {program.CLI} "
            f"{program.ANSIBLE} {program.POINTER}")
    require(program.MACHINE_RE.pattern == r"^[a-z0-9][a-z0-9-]{1,30}$"
            and program.MACHINE_RE.pattern == provision.load().MACHINE_RE.pattern,
            f"a Machine name is not what the provisioner accepts: {program.MACHINE_RE.pattern}")
    require(program.PLAYBOOK_GRACE == 10 and program.PLAYBOOK_GRACE == provision.load().PLAYBOOK_GRACE,
            f"a cancelled playbook does not get the provisioner's ten seconds: {program.PLAYBOOK_GRACE}")
    source = SOURCE.read_text(encoding="utf-8")
    require("shell=True" not in source and "--become-password" not in source,
            "the program gained a shell or handles the become password")
    # Started by its own name, with no argument: the refusal comes before
    # the pointer is read, so nothing of this computer is looked at.
    result = subprocess.run([sys.executable, "-I", str(SOURCE)], capture_output=True, text=True,
                            timeout=30, check=False, cwd=tempfile.gettempdir())
    require(result.returncode == 2 and result.stdout == ""
            and result.stderr.startswith(f"{PROGRAM}: usage: ") and result.stderr.count("\n") == 1,
            f"the program itself does not refuse a missing name: {result.returncode} {result.stderr!r}")


def check_deletes() -> None:
    """Contract 1: the three calls, their argv, their order and what is said."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        # Another Machine, running, listed first: the row is found by name.
        fixture.inventory(row("dev-01", "running"), row())
        expected = destroy_command(fixture)
        code, text, calls = run(fixture)
        repo = str(fixture.repo.resolve())
        require(code == 0, f"a shut-off Machine was not deleted: {code} {text[-600:]!r}")
        require([[call["program"], *call["argv"]] for call in calls] == [
            ["hyperlabctl", "--repo", repo, "--json", "machine", "inventory"],
            ["ansible-playbook", *expected[1:]],
            ["hyperlabctl", "--repo", repo, "--json", "machine", "forget", MACHINE, "--confirm", MACHINE],
        ], f"the calls are not the inventory, the reviewed destroy and forget, in order: {shown(calls)}")
        playbook = calls[1]
        require(playbook["cwd"] == repo, f"the playbook ran outside the checkout: {playbook['cwd']}")
        require(playbook["tty"] and playbook["controlling_tty"],
                "the playbook's input is not the terminal, where the become prompt is asked")
        require(not calls[2]["tty"], "forget was given the terminal as its input")
        command = "$ " + shlex.join([str(fixture.ansible), *expected[1:]])
        lines = [said(entry) for entry in fixture.done()]
        require(in_order(text, [command, PLAYBOOK_SAID, *lines, f"{MACHINE} is deleted."]),
                "the output is not the destroy command, the playbook's own output, every removal "
                f"and move of forget in its order, then the result: {text!r}")
        require(GONE not in text and "was not deleted" not in text,
                f"a deleted Machine is reported as kept: {text!r}")

    # Without a terminal, on a pipe: the command still comes before the
    # playbook's output, and the result is the same.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        launcher = fixture.base / "launcher.py"
        launcher.write_text(LAUNCHER.format(source=str(SOURCE), cli=str(fixture.cli),
                                            ansible=str(fixture.ansible),
                                            pointer=str(fixture.pointer), limits={}))
        result = subprocess.run([sys.executable, "-I", str(launcher), MACHINE], cwd=fixture.repo,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, timeout=60, check=False)
        command = "$ " + shlex.join([str(fixture.ansible), *destroy_command(fixture)[1:]])
        require(result.returncode == 0 and started(fixture.calls) == ["destroy", "forget"]
                and in_order(result.stdout, [command, PLAYBOOK_SAID,
                                             *(said(entry) for entry in fixture.done()),
                                             f"{MACHINE} is deleted."]),
                f"on a pipe the run or its order differs: {result.returncode} {result.stdout!r}")


def check_destroy_fails() -> None:
    """Contract 2: nothing follows a playbook that did not end with 0."""
    # The second case ends after the playbook said that it removed the
    # domain: this program cannot tell, so it says the same in both.
    undefined = "TASK [guest : Undefine the managed domain and remove identity state] changed"
    for status, says in ((2, ""), (4, ""), (2, undefined)):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.set("playbook_rc", status)
            fixture.set("playbook_says", says)
            code, text, calls = run(fixture)
            require(started(calls) == ["destroy"],
                    f"after a playbook that ended with {status}: {shown(calls)}")
            require(code == status, f"a playbook that ended with {status} gave exit {code}")
            command = "  " + shlex.join([str(fixture.ansible), *destroy_command(fixture)[1:]])
            require(in_order(text, [PLAYBOOK_SAID, *([says] if says else []), KEPT, RETRY, command,
                                    "  " + FORGET_HINT, HALF]),
                    "a failed destroy does not say what stays, the two commands with the second only "
                    f"after the first has ended with 0, and what a missing domain then means: {text!r}")
            require("is deleted" not in text and GONE not in text,
                    f"a failed destroy is reported as a deletion: {text!r}")
            require(fixture.spec.is_file(), "fixture: the spec is gone")


def refused(label: str, reason: str, change=None, *, args: list[str] | None = None,
            cwd: str | None = None, inventory_read: bool = True, limits: dict | None = None) -> None:
    """One refusal: exit 2, one sentence that names its reason, and neither
    the playbook nor forget."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        if change is not None:
            change(fixture)
        code, text, calls = run(fixture, args, cwd=fixture.base / cwd if cwd else None, limits=limits)
        lines = [line for line in text.splitlines() if line.strip()]
        require(not started(calls), f"{label}: a step ran: {shown(calls)}")
        require(code == 2, f"{label}: not refused with exit 2: {code} {text!r}")
        require(len(lines) == 1 and lines[0].startswith(f"{PROGRAM}: ") and reason in lines[0],
                f"{label}: the refusal is not one sentence that says {reason!r}: {text!r}")
        require(inventory_read or not calls, f"{label}: the inventory was read: {shown(calls)}")
        require(inventory_read is False or len(calls) == 1,
                f"{label}: refused before the inventory was read, so for another reason: {shown(calls)}")


def check_refusals() -> None:
    """Contract 3."""

    def inventory(*rows: dict):
        return lambda fixture: fixture.inventory(*rows)

    def answer(text: str, status: int = 0, error: str = ""):
        def change(fixture: Fixture) -> None:
            fixture.set("inventory.out", text)
            fixture.set("inventory_rc", status)
            fixture.set("inventory.err", error)
        return change

    def spec_link(fixture: Fixture) -> None:
        real = fixture.base / "elsewhere.yml"
        fixture.spec.rename(real)
        fixture.spec.symlink_to(real)

    def generated_link(fixture: Fixture) -> None:
        real = fixture.base / "generated"
        fixture.spec.parent.rename(real)
        fixture.spec.parent.symlink_to(real)

    def playbook_link(fixture: Fixture) -> None:
        real = fixture.base / "destroy.yml"
        fixture.playbook.rename(real)
        fixture.playbook.symlink_to(real)

    def playbooks_link(fixture: Fixture) -> None:
        real = fixture.base / "playbooks"
        (fixture.repo / "playbooks").rename(real)
        (fixture.repo / "playbooks").symlink_to(real)

    def spec_directory(fixture: Fixture) -> None:
        fixture.spec.unlink()
        fixture.spec.mkdir()

    def elsewhere(fixture: Fixture) -> None:
        (fixture.base / "other").mkdir()

    def pointer(value: str | None):
        def change(fixture: Fixture) -> None:
            if value is None:
                fixture.pointer.unlink()
            else:
                fixture.pointer.write_text(value.format(base=fixture.base, repo=fixture.repo))
            (fixture.base / "other").mkdir()
        return change

    def pointer_link(fixture: Fixture) -> None:
        real = fixture.base / "pointer.real"
        fixture.pointer.rename(real)
        fixture.pointer.symlink_to(real)

    def pointer_directory(fixture: Fixture) -> None:
        fixture.pointer.unlink()
        fixture.pointer.mkdir()

    def pointer_pipe(fixture: Fixture) -> None:
        fixture.pointer.unlink()
        os.mkfifo(fixture.pointer)

    def pointer_written_pipe(fixture: Fixture) -> None:
        # A pipe that answers with the checkout: this end stays open, so
        # the line is there for whoever reads the pointer.
        pointer_pipe(fixture)
        fixture.pipe = os.open(fixture.pointer, os.O_RDWR | os.O_NONBLOCK)
        os.write(fixture.pipe, f"{fixture.repo}\n".encode())

    def pointer_bytes(fixture: Fixture) -> None:
        fixture.pointer.write_bytes(os.fsencode(fixture.repo) + b"\xff\n")

    without_running = row()
    del without_running["provisioning"]["running"]
    without_provisioning = row()
    del without_provisioning["provisioning"]
    without_drift = row()
    del without_drift["runtime_drift"]

    # The states a Machine can be listed in, as the CLI builds their rows.
    refused("a running Machine", "is not shut off (state: running)", inventory(row(state="running")))
    refused("a paused Machine", "is not shut off (state: paused)", inventory(row(state="paused")))
    refused("a Machine without a domain", "no domain", inventory(row(state="not-created")))
    refused("a Machine libvirt could not be asked about", "no domain",
            inventory(row(state="runtime-unavailable")))
    refused("a drifted Machine", "does not match its record",
            inventory(row(state="configuration-drift")))
    refused("a name absent from the inventory", f"no Machine named {MACHINE}",
            inventory(row("dev-01"), row("srv-delete")))
    refused("an empty inventory", f"no Machine named {MACHINE}", inventory())
    refused("a Machine being provisioned", "provisioning", inventory(row(running=True)))

    # A row is taken only whole: each fact is asked by itself.
    refused("a name listed twice", "2 times", inventory(row(), row()))
    refused("a shut-off row that says it drifted", "does not match its record",
            inventory(row(runtime_drift=True)))
    refused("a row that does not say whether it drifted", "does not match its record",
            inventory(without_drift))
    refused("a shut-off row without a domain", "no domain", inventory(row(runtime_present=False)))
    refused("a row whose presence is not a boolean", "no domain", inventory(row(runtime_present="yes")))
    refused("a domain that is not a product Machine", "product Machine",
            inventory(row(product_managed=None)))
    refused("a row that does not say whether it is being provisioned", "provisioning",
            inventory(without_running))
    refused("a row without provisioning", "provisioning", inventory(without_provisioning))
    refused("a provisioning that may be running", "provisioning", inventory(row(running=None)))
    refused("a state in another case", "is not shut off", inventory(row(state="Shut off")))
    for label, verdict in {
        "a receipt word this program does not know": dict(FINISHED, receipt="done"),
        "no receipt word": {key: value for key, value in FINISHED.items() if key != "receipt"},
        "a receipt word that is not text": dict(FINISHED, receipt=None),
        "a failed run that names no step": dict(FINISHED, status="incomplete", receipt="failed", step=None),
        "a failed run whose step is true": dict(FINISHED, status="incomplete", receipt="failed", step=True),
        "a failed run whose step is text": dict(FINISHED, status="incomplete", receipt="failed", step="2"),
        "a failed run in step 0": dict(FINISHED, status="incomplete", receipt="interrupted", step=0),
    }.items():
        refused(label, "cannot be judged", inventory(row(provisioning=verdict)))

    # An inventory that cannot be read is not an empty one.
    refused("an inventory the CLI refused", "cannot be read", answer("", 2, "hyperlabctl: libvirt is away\n"))
    refused("an inventory that is not JSON", "cannot be read", answer("not json"))
    refused("an inventory that is a list", "cannot be read", answer(json.dumps([row()])))
    refused("an inventory without rows", "cannot be read", answer(json.dumps({"machines": None})))
    refused("an inventory with a row that is not one", "cannot be read",
            answer(json.dumps({"machines": [row(), "srv-del"]})))
    refused("an inventory with a row without a name", "cannot be read",
            answer(json.dumps({"machines": [row(), {"state": "shut off"}]})))
    refused("an inventory that fails with rows", "cannot be read",
            answer(json.dumps(document([row()])), 1, "hyperlabctl: half an answer\n"))
    refused("an inventory that does not answer", "cannot be read",
            lambda fixture: fixture.set("inventory_hold", 20), limits={"CLI_TIMEOUT": 1})

    # A key written twice says two things: the answer is not read, whichever
    # of the two a parser would keep.
    refused("an inventory with two lists of Machines", "cannot be read",
            answer(written(repeated(document([row()]), "machines", [row(state="running")]))))
    refused("a row with two states", "cannot be read",
            answer(written(document([repeated(row(), "state", "running")]))))
    refused("a row with two names", "cannot be read",
            answer(written(document([repeated(row(), "name", "dev-01")]))))
    refused("a provisioning that is and is not running", "cannot be read",
            answer(written(document([row(provisioning=repeated(FINISHED, "running", True))]))))
    refused("a row with two provisioning verdicts", "cannot be read",
            answer(written(document([repeated(row(), "provisioning", dict(FINISHED, running=True))]))))

    # The two files the playbook is given.
    refused("a missing spec", SPEC, lambda fixture: fixture.spec.unlink())
    refused("a spec that is a link", SPEC, spec_link)
    refused("a spec that is a directory", SPEC, spec_directory)
    refused("a linked directory of generated specs", "vm-specs/.generated", generated_link)
    refused("a missing destroy playbook", "playbooks/vm-destroy.yml",
            lambda fixture: fixture.playbook.unlink())
    refused("a destroy playbook that is a link", "playbooks/vm-destroy.yml", playbook_link)
    refused("a linked playbooks directory", "playbooks", playbooks_link)

    # Where it runs: nothing is asked of the CLI before this holds.
    refused("another directory", "checkout", elsewhere, cwd="other", inventory_read=False)
    refused("a directory inside the checkout", "checkout", cwd="repo/playbooks", inventory_read=False)
    refused("no pointer", "checkout", pointer(None), cwd="other", inventory_read=False)
    refused("a pointer that is not absolute", "checkout", pointer("repo"), inventory_read=False)
    refused("a pointer at a file", "checkout", pointer("{base}/pointer"), inventory_read=False)
    refused("an empty pointer", "checkout", pointer(""), inventory_read=False)
    # The pointer is one regular file that holds one line, as the shell's
    # refresh requires of it: a link to a valid pointer is not the pointer.
    refused("a pointer that is a link to a valid one", "checkout", pointer_link, inventory_read=False)
    refused("a pointer with a blank line after the checkout", "checkout", pointer("{repo}\n\n"),
            inventory_read=False)
    refused("a pointer with a blank line before the checkout", "checkout", pointer("\n{repo}\n"),
            inventory_read=False)
    refused("a pointer that names the checkout twice", "checkout", pointer("{repo}\n{repo}\n"),
            inventory_read=False)
    refused("a pointer with a space before the checkout", "checkout", pointer(" {repo}\n"),
            inventory_read=False)
    refused("a pointer that is only a newline", "checkout", pointer("\n"), inventory_read=False)
    refused("a pointer that is a directory", "checkout", pointer_directory, inventory_read=False)
    refused("a pointer that is a pipe", "checkout", pointer_pipe, inventory_read=False)
    refused("a pointer that is a pipe holding the checkout's path", "is not a regular file",
            pointer_written_pipe, inventory_read=False)
    refused("a pointer that is not text", "checkout", pointer_bytes, inventory_read=False)

    # What it is given.
    for label, args in {
        "no name": [], "a capital": ["Srv-Del"], "a path": ["../srv-del"], "one character": ["s"],
        "thirty-two characters": ["s" * 32], "an underscore": ["srv_del"], "a leading hyphen": ["-srv"],
        "an empty name": [""], "a name that ends with a newline": [MACHINE + "\n"],
        "a spec path": [SPEC], "the name twice": [MACHINE, MACHINE], "an option": [MACHINE, "--force"],
        "an option first": ["--yes", MACHINE], "a confirmation": [MACHINE, "--confirm", MACHINE],
    }.items():
        refused(label, "usage: ", args=args, inventory_read=False)


def check_provisioning_verdicts() -> None:
    """What `hyperlabctl` reads of the Machine's receipt and lock decides.

    Each verdict is the one `provisioning_status()` gives for a receipt and
    a lock written here. A verdict that cannot be read, and a creation that
    stopped in its first step, are refused before the disk is destroyed:
    `forget` would keep such a Machine's record afterwards. A run that
    stopped in a later step, and a Machine without a receipt, are deleted.
    """
    step_one = "stopped in step 1"
    unjudged = "cannot be judged"
    failed_first = receipt("failed", ("failed", "pending", "pending"), "step 1 ended with exit status 2")
    refusals = {
        "a lock that cannot be read": (
            receipt("running", ("ok", "running", "pending")), "link", "unreadable", None, unjudged),
        "a creation that failed in step 1": (
            receipt("failed", ("failed", "pending", "pending"), "step 1 ended with exit status 2"),
            "", "failed", 1, step_one),
        "a creation interrupted in step 1": (
            receipt("interrupted", ("interrupted", "pending", "pending"), "stopped by SIGTERM"),
            "", "interrupted", 1, step_one),
        "a run that died in step 1": (
            receipt("running", ("running", "pending", "pending")), "", "interrupted", 1, step_one),
        "a receipt that is not JSON": ("state: finished\n", "", "unreadable", None, unjudged),
        "a receipt of another record of this name": (
            receipt("finished", ("ok", "ok", "ok"), digest="cd" * 32), "", "stale", None, unjudged),
        # `forget` keeps this one too: the creation it records failed.
        "a receipt whose steps are not this Machine's": (
            dict(failed_first, steps=failed_first["steps"][:2]), "", "stale", None, unjudged),
    }
    for label, (document_, lock, word, step, reason) in refusals.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            verdict = fixture.reading(document_, lock=lock)
            require(verdict["receipt"] == word and verdict["step"] == step and verdict["running"] is False,
                    f"fixture: {label} reads {verdict}")
            fixture.inventory(row(provisioning=verdict))
            code, text, calls = run(fixture)
            lines = [line for line in text.splitlines() if line.strip()]
            require(not started(calls), f"{label}: a step ran: {shown(calls)}")
            require(code == 2 and len(lines) == 1 and lines[0].startswith(f"{PROGRAM}: ")
                    and reason in lines[0],
                    f"{label}: not refused in one sentence that says {reason!r}: {code} {text!r}")

    # A Template without reviewed provisioning: its receipt is never read,
    # so nothing says what `forget` will find there.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        verdict = provision.provisioning_status(
            provision.record(MACHINE, "workstation-unreviewed", "dev"),
            record_sha256=provision.DIGEST, state_home=fixture.state)
        require(verdict["receipt"] == "unreadable" and verdict["running"] is False
                and verdict["steps"] is None, f"fixture: an unreviewed Template reads {verdict}")
        fixture.inventory(row(provisioning=verdict))
        code, text, calls = run(fixture)
        lines = [line for line in text.splitlines() if line.strip()]
        require(code == 2 and not started(calls) and len(lines) == 1 and unjudged in lines[0]
                and "no reviewed provisioning" in lines[0],
                f"a Machine of a Template without reviewed provisioning: not refused in one sentence "
                f"that gives the reason: {code} {shown(calls)} {text!r}")

    deleted = {
        "a run that failed in step 2": (
            receipt("failed", ("ok", "failed", "pending"), "step 2 ended with exit status 2"), "failed", 2),
        "a run interrupted in step 3": (
            receipt("interrupted", ("ok", "ok", "interrupted"), "stopped by SIGHUP"), "interrupted", 3),
        "a run that died in step 2": (receipt("running", ("ok", "running", "pending")), "interrupted", 2),
        "a finished run": (receipt("finished", ("ok", "ok", "ok")), "finished", None),
        "no receipt": (None, "missing", None),
    }
    for label, (document_, word, step) in deleted.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            verdict = fixture.reading(document_)
            require(verdict["receipt"] == word and verdict["step"] == step and verdict["running"] is False,
                    f"fixture: {label} reads {verdict}")
            fixture.inventory(row(provisioning=verdict))
            code, text, calls = run(fixture)
            require(code == 0 and started(calls) == ["destroy", "forget"],
                    f"{label}: not deleted: {code} {shown(calls)} {text!r}")

    # A verification looks at a domain that exists; its verdict, a failed
    # one included, says nothing against the creation. These two rows are
    # written here, with the words `provisioning_status()` uses.
    for label, verdict in {
        "a verified Machine": dict(FINISHED, status="verified", receipt="verified"),
        "a verification that failed at its first check": dict(
            FINISHED, status="incomplete", receipt="verification-failed", step=1),
    }.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.inventory(row(provisioning=verdict))
            code, text, calls = run(fixture)
            require(code == 0 and started(calls) == ["destroy", "forget"],
                    f"{label}: not deleted: {code} {shown(calls)} {text!r}")


def check_pointer_forms() -> None:
    """The pointer may end its one line with a newline, and may name the
    checkout through a link to its directory."""

    def newline(fixture: Fixture) -> None:
        fixture.pointer.write_text(f"{fixture.repo}\n")

    def linked_directory(fixture: Fixture) -> None:
        link = fixture.base / "checkout"
        link.symlink_to(fixture.repo)
        fixture.pointer.write_text(f"{link}\n")

    for label, change in {"a newline after the checkout": newline,
                          "a link to the checkout's directory": linked_directory}.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            change(fixture)
            code, text, calls = run(fixture)
            require(code == 0 and started(calls) == ["destroy", "forget"]
                    and calls[0]["argv"][:2] == ["--repo", str(fixture.repo.resolve())],
                    f"a pointer with {label} was not taken: {code} {shown(calls)} {text!r}")


def check_forget_fails() -> None:
    """Contract 4: the domain is gone and `forget` did not finish."""
    stopped = (f"hyperlabctl: forgetting {MACHINE} stopped (no space left); removed: /run/user/1000/"
               f"{MACHINE}.ini; kept: /state/machines/{MACHINE}.yml; to finish, run {FORGET_HINT}")

    def failed(fixture: Fixture) -> None:
        fixture.set("forget.out", "")
        fixture.set("forget.err", stopped + "\n")
        fixture.set("forget_rc", 2)

    def silent(fixture: Fixture) -> None:
        fixture.set("forget.out", "")
        fixture.set("forget_rc", 3)

    def answered(text: str):
        return lambda fixture: fixture.set("forget.out", text)

    # What `forget` says when the record went and something after it did not.
    orphaned = (f"hyperlabctl: forgetting {MACHINE} stopped (no space left); removed: /run/user/1000/"
                f"{MACHINE}.ini, /state/machines/{MACHINE}.yml; kept: /state/provisioning/{MACHINE}.json; "
                f"the record of {MACHINE} is gone, so move or remove what is kept by hand")

    def withdrawn(fixture: Fixture) -> None:
        fixture.set("forget.out", "")
        fixture.set("forget.err", orphaned + "\n")
        fixture.set("forget_rc", 2)

    def slow(fixture: Fixture) -> None:
        fixture.set("forget_hold", 20)

    done = Fixture.done
    cases = {
        "a forget that stopped half way": (failed, 2, stopped, None),
        "a forget that stopped after the record went": (withdrawn, 2, orphaned, None),
        "a forget that fails without a word": (silent, 3, "status 3", None),
        "an answer with two lists": (
            lambda f: f.set("forget.out", written(repeated({"machine": MACHINE, "done": []}, "done", done(f)))),
            1, "could not be read", None),
        "an answer with two Machines": (
            lambda f: f.set("forget.out", written(repeated({"machine": MACHINE, "done": done(f)},
                                                           "machine", "dev-01"))),
            1, "could not be read", None),
        "an entry with two removals": (
            answered(written({"machine": MACHINE,
                              "done": [repeated({"removed": "/somewhere"}, "removed", "/elsewhere")]})),
            1, "could not be read", None),
        "an answer that is not JSON": (answered("removed everything"), 1, "could not be read", None),
        "an answer for another Machine": (
            lambda f: f.set("forget.out", json.dumps({"machine": "dev-01", "done": done(f)})),
            1, "could not be read", None),
        "an answer whose list is not one": (
            answered(json.dumps({"machine": MACHINE, "done": "everything"})), 1, "could not be read", None),
        "an entry that is neither a removal nor a move": (
            lambda f: f.set("forget.out", json.dumps(
                {"machine": MACHINE, "done": [*done(f), {"kept": "/somewhere"}]})),
            1, "could not be read", None),
        "a move without its new name": (
            lambda f: f.set("forget.out", json.dumps(
                {"machine": MACHINE, "done": [{"moved": "/somewhere"}]})),
            1, "could not be read", None),
        "a path that is not text": (
            answered(json.dumps({"machine": MACHINE, "done": [{"removed": 7}]})), 1, "could not be read", None),
        "a forget that does not end": (
            slow, 1, "did not end in 1 seconds and was stopped: it may have removed part", {"FORGET_TIMEOUT": 1}),
    }
    for label, (change, status, message, limits) in cases.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            change(fixture)
            code, text, calls = run(fixture, limits=limits)
            require(started(calls) == ["destroy", "forget"], f"{label}: {shown(calls)}")
            require(code == status, f"{label}: exit {code}, not {status}: {text!r}")
            lines = text.splitlines()
            require(in_order(text, [GONE_LINE, WHILE, "  " + FORGET_HINT, BY_HAND])
                    and message in text and text.index(GONE_LINE) < text.index(message) < text.index(WHILE)
                    and lines.index("  " + FORGET_HINT) == lines.index(WHILE) + 1,
                    f"{label}: the output does not say that the domain is gone, each thing that stays, "
                    "forget's own message, the command for as long as the record is there and what "
                    f"is left to do by hand afterwards, in that order: {text!r}")
            # No line promises that the command finishes it whatever is left.
            require(not any("finishes it" in line and line != WHILE for line in lines),
                    f"{label}: the command is promised to finish it without its condition: {text!r}")
            require("is deleted" not in text and "was not deleted" not in text
                    and not any(line.startswith(("removed ", "moved ")) for line in text.splitlines()),
                    f"{label}: reported as a deletion, or as a destroy that failed: {text!r}")


def check_signals() -> None:
    """Contract 5: an ending signal while the playbook runs."""
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        name = signal.Signals(sig).name
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.set("hold", "obedient")
            terminal = Terminal(fixture, [MACHINE])
            try:
                child = fixture.wait_for("ready", terminal)
                os.kill(terminal.pid, sig)
                code, text = terminal.end()
            finally:
                terminal.stop()
            ended = gone(child)
            stopped = fixture.base / "terminated"
            require(stopped.exists() and stopped.read_text() == "SIGTERM" and ended,
                    f"{name}: the playbook was not ended with SIGTERM")
            require(started(fixture.calls) == ["destroy"], f"{name}: {shown(fixture.calls)}")
            require(code == 128 + sig, f"{name}: exit {code}, not {128 + sig}: {text!r}")
            command = "  " + shlex.join([str(fixture.ansible), *destroy_command(fixture)[1:]])
            require("Nothing else was removed: its record, spec, runtime inventory and receipt stay."
                    in text and name in text and in_order(text, [command, "  " + FORGET_HINT]),
                    f"{name}: the output does not say what stays and how to finish: {text!r}")
            require("is deleted" not in text and GONE not in text,
                    f"{name}: an interrupted destroy is reported as done: {text!r}")

    # Ctrl-C in the terminal reaches the playbook too, which ends by itself
    # with its own status: the run still ends as interrupted.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("hold", "interactive")
        terminal = Terminal(fixture, [MACHINE])
        try:
            child = fixture.wait_for("ready", terminal)
            os.write(terminal.fd, b"\x03")
            code, text = terminal.end()
        finally:
            terminal.stop()
        require(gone(child) and started(fixture.calls) == ["destroy"]
                and code == 128 + signal.SIGINT and "Nothing else was removed" in text,
                f"Ctrl-C in step 1: {code} {shown(fixture.calls)} {text!r}")

    # The playbook is slow to end and more signals arrive, as when a runner
    # is stopped: the first one decides, and the playbook is waited for.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("hold", "obedient")
        fixture.set("linger", 1.5)
        terminal = Terminal(fixture, [MACHINE])
        try:
            child = fixture.wait_for("ready", terminal)
            os.kill(terminal.pid, signal.SIGTERM)
            for later in (signal.SIGHUP, signal.SIGINT) * 3:
                terminal.pump(0.2)
                if terminal.alive():
                    os.kill(terminal.pid, later)
            code, text = terminal.end()
        finally:
            terminal.stop()
        require((fixture.base / "terminated").exists() and gone(child),
                "the program ended before the playbook it had cancelled")
        require(code == 128 + signal.SIGTERM and started(fixture.calls) == ["destroy"],
                f"a later signal took over, or a step followed: {code} {shown(fixture.calls)} {text!r}")

    # A playbook that ignores SIGTERM is killed when its grace is over.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("hold", "stubborn")
        terminal = Terminal(fixture, [MACHINE], limits={"PLAYBOOK_GRACE": 1})
        try:
            child = fixture.wait_for("ready", terminal)
            before = time.monotonic()
            os.kill(terminal.pid, signal.SIGTERM)
            code, text = terminal.end(deadline=20)
            took = time.monotonic() - before
        finally:
            terminal.stop()
        require(gone(child), "a playbook that ignores SIGTERM outlived the program")
        require(code == 128 + signal.SIGTERM and started(fixture.calls) == ["destroy"] and took >= 0.9,
                f"a playbook that ignores SIGTERM: exit {code} after {took:.1f}s {shown(fixture.calls)}")

    # The playbook had just ended with 0 when the signal was answered: the
    # domain is gone, and step 2 is still not started.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("hold", "finishes")
        terminal = Terminal(fixture, [MACHINE])
        try:
            fixture.wait_for("ready", terminal)
            os.kill(terminal.pid, signal.SIGTERM)
            code, text = terminal.end()
        finally:
            terminal.stop()
        require(code == 128 + signal.SIGTERM and started(fixture.calls) == ["destroy"],
                f"a playbook that ended with 0 under a signal: {code} {shown(fixture.calls)}")
        require(GONE in text and in_order(text, ["  " + FORGET_HINT]) and "was not deleted" not in text
                and "is deleted" not in text,
                f"a destroy that ended with 0 under a signal is not said done, with forget left: {text!r}")

    # The window is closed: the terminal hangs up, nothing can be printed,
    # and the run ends the same way.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("hold", "obedient")
        terminal = Terminal(fixture, [MACHINE])
        status = None
        try:
            child = fixture.wait_for("ready", terminal)
            os.close(terminal.fd)
            end = time.monotonic() + 30
            while status is None and time.monotonic() < end:
                pid, raw = os.waitpid(terminal.pid, os.WNOHANG)
                status = raw if pid else None
                time.sleep(0.05)
            terminal.status = status
        finally:
            if status is None:
                os.kill(terminal.pid, signal.SIGKILL)
                os.waitpid(terminal.pid, 0)
        require(status is not None, "the program did not end when its terminal was closed")
        code = os.waitstatus_to_exitcode(status)
        require(gone(child) and (fixture.base / "terminated").exists(),
                "the playbook outlived a closed terminal")
        require(code == 128 + signal.SIGHUP and started(fixture.calls) == ["destroy"],
                f"a closed terminal: exit {code} {shown(fixture.calls)}")


def check_signal_before_step_one() -> None:
    """A signal that arrives while the inventory is read starts nothing."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("inventory_hold", 1)
        terminal = Terminal(fixture, [MACHINE])
        try:
            fixture.wait_for("inventory_ready", terminal)
            os.kill(terminal.pid, signal.SIGTERM)
            code, text = terminal.end()
        finally:
            terminal.stop()
        require(not started(fixture.calls), f"a step started after SIGTERM: {shown(fixture.calls)}")
        require(not any(line.startswith(("$ ", "=== ")) for line in text.splitlines()),
                f"a step was announced after SIGTERM: {text!r}")
        require(code == 128 + signal.SIGTERM and "SIGTERM" in text and "nothing was removed" in text,
                f"a signal before step 1: exit {code} {text!r}")


def check_signal_in_step_two() -> None:
    """Once the domain is gone, `forget` runs to its end whatever arrives:
    cut half way it would leave part of what it removes."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.set("forget_hold", 1.5)
        terminal = Terminal(fixture, [MACHINE])
        try:
            fixture.wait_for("forget_ready", terminal)
            os.kill(terminal.pid, signal.SIGTERM)
            terminal.pump(0.2)
            os.write(terminal.fd, b"\x03")
            terminal.pump(0.2)
            os.kill(terminal.pid, signal.SIGHUP)
            code, text = terminal.end()
        finally:
            terminal.stop()
        received = fixture.base / "forget_signalled"
        require(not received.exists(),
                "forget received a signal meant for the program: "
                + (received.read_text() if received.exists() else ""))
        # The terminal echoes the Ctrl-C it was given.
        text = text.replace("^C", "")
        require(code == 0 and started(fixture.calls) == ["destroy", "forget"]
                and in_order(text, [*(said(entry) for entry in fixture.done()), f"{MACHINE} is deleted."]),
                f"a signal during forget changed the run: {code} {shown(fixture.calls)} {text!r}")


def check_install() -> None:
    """Contract 6: one copy as root 0755, and the same file in the
    prediction of what an apply changes under the running shell."""
    tasks = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
    copies = [task for task in tasks
              if isinstance(task.get("ansible.builtin.copy"), dict)
              and task["ansible.builtin.copy"].get("dest") == INSTALLED]
    require(len(copies) == 1, f"the role installs {INSTALLED} {len(copies)} times")
    require(set(copies[0]) == {"name", "ansible.builtin.copy"}
            and copies[0]["ansible.builtin.copy"] == {
                "src": SOURCE.name, "dest": INSTALLED, "owner": "root", "group": "root", "mode": "0755"},
            f"the install is conditional, or not the program as root 0755: {copies[0]}")
    plans = [task["shell_code_plan"] for task in tasks if "shell_code_plan" in task]
    require(len(plans) == 1 and plans[0].get("owner") == "root" and plans[0].get("group") == "root",
            "the role does not predict its shell code once, as root")
    entries = [entry for entry in plans[0]["entries"] if entry.get("dest") == INSTALLED]
    require(entries == [{"src": "{{ role_path }}/files/" + SOURCE.name, "dest": INSTALLED, "mode": "0755"}],
            f"the prediction does not hold the program as it is installed: {entries}")
    names = [task.get("name") for task in tasks]
    plan = next(index for index, task in enumerate(tasks) if "shell_code_plan" in task)
    require(plan < names.index(copies[0]["name"]), "the program is installed before the prediction")
    require((ROOT / "roles/host_desktop_common/files" / SOURCE.name).is_file()
            and not os.path.islink(SOURCE), "the program is not a file of the role")


def main() -> int:
    check_reviewed_names()
    check_deletes()
    check_destroy_fails()
    check_refusals()
    check_provisioning_verdicts()
    check_pointer_forms()
    check_forget_fails()
    check_signals()
    check_signal_before_step_one()
    check_signal_in_step_two()
    check_install()
    print("Machine deletion contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
