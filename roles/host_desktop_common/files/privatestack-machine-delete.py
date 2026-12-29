#!/usr/bin/python3 -I
"""Delete one shut-off Machine: its domain first, then what the user keeps.

Run in the reviewed checkout, with the Machine's name as the only argument.
Before anything runs or is asked, the Machine must be the one row of that
name in `hyperlabctl machine inventory`: a product Machine whose domain
libvirt lists, matching its record, shut off and not being provisioned; and
its generated spec and the destroy playbook must be regular files of the
checkout. Anything else is a refusal in one sentence, with exit status 2.

Step 1 runs the reviewed destroy command, `ansible-playbook
playbooks/vm-destroy.yml -K` on the Machine's own projection, with this
terminal as its input: the become prompt is asked here, once. The playbook
itself requires a shut-off domain and the Machine's name as confirmation,
and ends only when nothing of the domain is left. If it does not end with
0, nothing else is touched and this program ends with the playbook's
status.

Step 2 runs `hyperlabctl machine forget NAME --confirm NAME`, which removes
what still names the Machine for this user and keeps its provisioning logs
under provisioning/deleted/, and prints everything it removed or moved.

SIGINT, SIGTERM or SIGHUP before or during step 1 ends the playbook
(SIGTERM, then SIGKILL after PLAYBOOK_GRACE), never starts step 2 and ends
this program with 128 plus the signal. Once the domain is gone, step 2 runs
to its end whatever arrives: cut half way it would leave part of what it
removes, and it takes no input and has a time limit of its own.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
from pathlib import Path

PROGRAM = "privatestack-machine-delete"
CLI = "/usr/local/bin/hyperlabctl"
ANSIBLE = "/usr/bin/ansible-playbook"
POINTER = Path("/etc/hyperlabctl/checkout")
MACHINE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
DESTROY_PLAYBOOK = "playbooks/vm-destroy.yml"
GENERATED_SPECS = "vm-specs/.generated"
# Seconds the inventory read may take before it counts as unavailable.
CLI_TIMEOUT = 60
# Seconds `forget` may take: well above the limits it sets itself for the
# registry lock and for its two looks at libvirt's domain list.
FORGET_TIMEOUT = 120
# Seconds a cancelled playbook gets to end before it is killed, as the
# provisioner gives its own.
PLAYBOOK_GRACE = 10
# How often the wait for the playbook looks for an ending signal, in seconds.
POLL = 0.2
ENDING = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class Refused(ValueError):
    """Nothing was run and nothing was removed."""


class Stop:
    """The first ending signal, and nothing else.

    The handler only notes it. The wait for the playbook reads the note and
    ends the playbook; step 2 never reads it. No exception leaves a handler,
    so no signal can cut short a step that has to be reported.
    """

    def __init__(self) -> None:
        self.signum: int | None = None

    def handle(self, signum: int, frame: object) -> None:
        if self.signum is None:
            self.signum = signum

    @property
    def name(self) -> str:
        return signal.Signals(self.signum).name


STOP = Stop()


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise Refused(reason)


def say(text: str = "", descriptor: int = 1) -> None:
    """One line, written at once: it comes before whatever a step prints
    next. A terminal that hung up does not change how the run ends."""
    data = (text + "\n").encode()
    with contextlib.suppress(OSError):
        while data:
            data = data[os.write(descriptor, data):]


def report(text: str = "") -> None:
    say(text, 2)


def argument(args: list[str]) -> str:
    require(len(args) == 1 and MACHINE_RE.fullmatch(args[0]) is not None,
            f"usage: {PROGRAM} NAME, with the name of one Machine and nothing else")
    return args[0]


def checkout() -> Path:
    """The reviewed checkout, which must be where this program runs."""
    try:
        named = POINTER.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        raise Refused(f"{POINTER} cannot be read, so the reviewed checkout is not known") from None
    repo = Path(named)
    require(named != "" and repo.is_absolute() and repo.is_dir(),
            f"{POINTER} does not name the directory of the reviewed checkout")
    repo = repo.resolve()
    require(Path.cwd().resolve() == repo, f"a Machine is deleted from the reviewed checkout: cd {repo}")
    return repo


def one_line(text: str) -> str:
    return " ".join(text.split())[:300]


def inventory_row(repo: Path, machine: str) -> dict:
    """The one row of this name in `hyperlabctl machine inventory`."""
    unreadable = "the Machine inventory cannot be read"
    try:
        result = subprocess.run([CLI, "--repo", str(repo), "--json", "machine", "inventory"],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=CLI_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise Refused(f"{unreadable}: hyperlabctl did not answer in {CLI_TIMEOUT} seconds") from None
    except (OSError, ValueError) as exc:
        raise Refused(f"{unreadable}: {one_line(str(exc))}") from None
    require(result.returncode == 0,
            f"{unreadable}: {one_line(result.stderr) or f'hyperlabctl ended with status {result.returncode}'}")
    try:
        document = json.loads(result.stdout)
    except ValueError:
        raise Refused(f"{unreadable}: the answer of hyperlabctl is not JSON") from None
    rows = document.get("machines") if isinstance(document, dict) else None
    require(isinstance(rows, list)
            and all(isinstance(row, dict) and isinstance(row.get("name"), str) for row in rows),
            f"{unreadable}: the answer of hyperlabctl is not a list of Machines")
    named = [row for row in rows if row["name"] == machine]
    require(len(named) > 0, f"no Machine named {machine} is in the inventory")
    require(len(named) == 1, f"the inventory lists {machine} {len(named)} times")
    return named[0]


def deletable(machine: str, row: dict) -> None:
    """Each fact is asked by itself: a row that leaves one out, or says it
    in another type, is not the row of a Machine this program deletes."""
    state = row.get("state")
    shown = state if isinstance(state, str) and state.isprintable() and len(state) <= 40 else "unreadable"
    provisioning = row.get("provisioning")
    require(row.get("product_managed") is True,
            f"the inventory does not say that {machine} is a product Machine")
    require(row.get("runtime_present") is True,
            f"the inventory lists no domain for {machine} (state: {shown}); "
            "this command deletes only a Machine that is shut off")
    require(row.get("runtime_drift") is False,
            f"the domain of {machine} does not match its record (state: {shown}); it is not deleted here")
    require(state == "shut off", f"{machine} is not shut off (state: {shown}); shut it down first")
    require(isinstance(provisioning, dict) and provisioning.get("running") is False,
            f"a provisioning of {machine} is running, or the inventory does not say that none is")


def regular_file(repo: Path, relative: str) -> None:
    """An existing regular file of the checkout, below real directories."""
    path = repo
    *directories, name = relative.split("/")
    for directory in directories:
        path = path / directory
        try:
            real = stat.S_ISDIR(path.lstat().st_mode)
        except OSError:
            real = False
        require(real, f"{path.relative_to(repo)}/ is not a real directory in the checkout, "
                      f"so {relative} cannot be used")
    try:
        info = (path / name).lstat()
    except OSError:
        raise Refused(f"{relative} is missing from the checkout") from None
    require(stat.S_ISREG(info.st_mode), f"{relative} is not a regular file")


def destroy_argv(machine: str) -> list[str]:
    """The reviewed vm.destroy command of hyperlabctl's registry, on the
    Machine's own projection; a contract keeps the two equal."""
    return [ANSIBLE, DESTROY_PLAYBOOK, "-K", "-e", f"guest_spec={GENERATED_SPECS}/{machine}.yml",
            "-e", f"guest_confirm_destroy={machine}"]


def forget_argv(repo: Path, machine: str) -> list[str]:
    return [CLI, "--repo", str(repo), "--json", "machine", "forget", machine, "--confirm", machine]


def forget_hint(machine: str) -> str:
    """The same command as its documentation gives it, to type by hand."""
    return f"hyperlabctl machine forget {machine} --confirm {machine}"


def run_playbook(argv: list[str]) -> int:
    """The playbook's status. Its directory, input and output are this
    program's own: it runs in the checkout, and the become prompt is asked
    in this terminal. An ending signal noted while it runs ends it: SIGTERM,
    then SIGKILL after PLAYBOOK_GRACE."""
    child = subprocess.Popen(argv)
    while STOP.signum is None:
        try:
            return child.wait(timeout=POLL)
        except subprocess.TimeoutExpired:
            continue
    child.terminate()
    try:
        return child.wait(timeout=PLAYBOOK_GRACE)
    except subprocess.TimeoutExpired:
        child.kill()
        return child.wait()


def kept_after_destroy(machine: str, argv: list[str]) -> None:
    """What stays when step 1 did not end with 0, and how to finish."""
    report(f"{machine} was not deleted. Nothing else was removed: its record, spec, runtime inventory "
           "and receipt stay.")
    report("These two commands finish it, in this order:")
    report(f"  {shlex.join(argv)}")
    report(f"  {forget_hint(machine)}")


def kept_after_forget(machine: str, message: str) -> None:
    """What stays when the domain is gone and step 2 did not finish."""
    report(f"The domain of {machine} is gone. These stay: its record, spec, runtime inventory, receipt "
           "and provisioning logs, except what the message below says was removed or moved.")
    report(message)
    report("This command finishes it:")
    report(f"  {forget_hint(machine)}")


def forgotten(machine: str, text: str) -> list[str] | None:
    """One line for every entry of forget's `done` list, in its order; None
    when the answer is not the list of this Machine."""
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    done = answer.get("done") if isinstance(answer, dict) else None
    if not isinstance(done, list) or answer.get("machine") != machine:
        return None
    lines = []
    for entry in done:
        if not isinstance(entry, dict) or not all(isinstance(value, str) for value in entry.values()):
            return None
        if set(entry) == {"removed"}:
            lines.append(f"removed {entry['removed']}")
        elif set(entry) == {"moved", "to"}:
            lines.append(f"moved {entry['moved']} to {entry['to']}")
        else:
            return None
    return lines


def forget(repo: Path, machine: str) -> int:
    """Step 2. `forget` runs in a session of its own, without this terminal:
    a Ctrl-C typed here does not reach it."""
    argv = forget_argv(repo, machine)
    say(f"$ {shlex.join(argv)}")
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=FORGET_TIMEOUT, check=False, start_new_session=True)
    except subprocess.TimeoutExpired:
        kept_after_forget(machine, f"`forget` did not end in {FORGET_TIMEOUT} seconds and was stopped.")
        return 1
    except (OSError, ValueError) as exc:
        kept_after_forget(machine, f"`forget` could not be run: {one_line(str(exc))}.")
        return 1
    if result.returncode != 0:
        kept_after_forget(machine, result.stderr.strip()
                          or f"`forget` ended with status {result.returncode} and said nothing.")
        return result.returncode if result.returncode > 0 else 1
    lines = forgotten(machine, result.stdout)
    if lines is None:
        kept_after_forget(machine, "`forget` ended with status 0, but its answer could not be read: "
                                   "it may have removed everything.")
        return 1
    for line in lines:
        say(line)
    say(f"{machine} is deleted.")
    return 0


def delete(repo: Path, machine: str) -> int:
    argv = destroy_argv(machine)
    say(f"Deleting {machine} takes two steps. The first cannot be undone.")
    say(f"\n=== Step 1/2: destroy the domain of {machine}, with its disk and identity state")
    say("It asks for the host password (BECOME password) here, once.")
    say(f"$ {shlex.join(argv)}")
    try:
        status = run_playbook(argv)
    except OSError as exc:
        raise Refused(f"{ANSIBLE} could not be started ({one_line(str(exc))}); "
                      f"nothing of {machine} was removed") from None
    if STOP.signum is not None:
        # Read once, here: a signal noted later belongs to step 2.
        if status == 0:
            report(f"\nStopped by {STOP.name} as step 1 ended with 0; step 2 was not started.")
            kept_after_forget(machine, f"Nothing was removed for your user: stopped by {STOP.name}.")
        else:
            report(f"\nStopped by {STOP.name} in step 1, which may be half done.")
            kept_after_destroy(machine, argv)
        return 128 + STOP.signum
    if status != 0:
        report(f"\nStep 1 failed (exit status {status}).")
        kept_after_destroy(machine, argv)
        return status if status > 0 else 128 - status
    say(f"\n=== Step 2/2: remove what still names {machine} for your user")
    return forget(repo, machine)


def main(args: list[str]) -> int:
    machine = argument(args)
    repo = checkout()
    deletable(machine, inventory_row(repo, machine))
    # The destroy command is derived here; nobody hands this program a path.
    regular_file(repo, f"{GENERATED_SPECS}/{machine}.yml")
    regular_file(repo, DESTROY_PLAYBOOK)
    require(STOP.signum is None, "stopped before step 1")
    return delete(repo, machine)


def entry(args: list[str]) -> int:
    for signum in ENDING:
        signal.signal(signum, STOP.handle)
    try:
        return main(args)
    except Refused as exc:
        if STOP.signum is not None:
            report(f"{PROGRAM}: stopped by {STOP.name} before anything was run; nothing was removed")
            return 128 + STOP.signum
        report(f"{PROGRAM}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(entry(sys.argv[1:]))
