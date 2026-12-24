#!/usr/bin/env python3
"""tools/verify_parallel.py runs what verify.sh runs and ends as it ends.

Both programs run in temporary checkouts where every tool they call, sudo
included, is a recording stub: no real check, password, sudo or Ansible run
is involved. The contract compares them and then checks what only the runner
does.

1. Same commands. In a copy of this tree both run the same commands, each the
   same number of times. A contract, refusal suite, playbook, bats file and
   shell script added to the copy are run by both, with no edit to either.
2. Same verdict. In a small tree, for every way a render credential can be
   given, missing or refused (the password prompt on a terminal included), and
   with a check made to fail or not: the same commands, sudo calls, last lines
   and exit status. A run without the privileged nft judge is incomplete, never
   green.
3. Every failure counts. Each command is made to fail in turn: the runner
   exits 1, prints the check's name and its last 25 lines, and still runs all
   the others.
4. Nothing shared. Every check has an ANSIBLE_LOCAL_TEMP of its own, outside
   the checkout and removed afterwards, and the DISPLAY the runner was given.
   Every check starts in the checkout and none is given a terminal. A typed
   password is in a file only until the render suite, then the first check to
   start, ends.
5. The run-alone list. Every name on it, and on the list of durations, is a
   check of this tree, and has a reason. These checks overlap no other, while
   the ordinary ones do overlap, Qt scenes up to a limit. The cheap checks
   start first, then the slowest contracts.
6. An interrupted run stops its checks, removes the password file and gives
   no verdict. A hangup that the caller ignores, as nohup does, changes
   nothing.
"""

from __future__ import annotations

import importlib.util
import os
import pty
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
VERIFY = Path("verify.sh")
RUNNER = Path("tools/verify_parallel.py")

GREEN = "ALL GREEN - ready to commit."
FAILED = "VERIFICATION FAILED - read above. No commit until this is green."
INCOMPLETE = (
    "VERIFICATION INCOMPLETE - every check that ran passed, "
    "but the privileged nft -c judge did not run."
)
VERDICTS = (GREEN, FAILED, INCOMPLETE)
JUDGE_NOT_RUN = "   NOT RUN - the privileged nft -c judge of tests/render.yml (no sudo credentials)"
SPHERE = "tests/network_sphere_contract.py"
RENDER = "tests/render.yml"
# Levels whose checks take about a second each.
CHEAP = {"0a", "0b", "0c", "0g", "0h", "1"}

STUBBED = (
    "ansible-galaxy", "ansible-lint", "ansible-playbook", "bats", "python", "python3",
    "ruff", "sh", "shellcheck", "sudo", "unshare",
)
REAL = ("awk", "chmod", "dirname", "grep", "ls", "mktemp", "rm", "sed", "sleep", "tail", "xargs")
PASSWORD = "the right one"
PASSWORD_FILES = "privatestack-verify-become."
PROMPT = b"BECOME password (attempt "

FIELD = "\x1f"
RECORD = "\x1e"
# Records one invocation in a file of its own: the environment the check was
# given, whether a typed password is on disk, the directory, whether standard
# input is a terminal, and the arguments. Then it fails if it is the command
# the fixture names. An exec keeps the process
# number, so what unshare starts is recorded in the same file.
STUB = """#!/bin/sh
name=${0##*/}
sep=$(printf '\\037')
joined=$name
for arg in "$@"; do
  joined="$joined$sep$arg"
done
own=missing
if [ -d "${ANSIBLE_LOCAL_TEMP-}" ]; then own=present; fi
typed=no
for file in "$XDG_RUNTIME_DIR"/@PASSWORD_FILES@*; do
  if [ -e "$file" ]; then typed=yes; fi
done
terminal=no
if [ -t 0 ]; then terminal=yes; fi
directory=$(pwd -P) || exit 125
seen=$own$sep${ANSIBLE_LOCAL_TEMP-}$sep${DISPLAY-}$sep$typed$sep$directory$sep$terminal
printf 'start %s\\n' "$$" >> "$PARITY_EVENTS" || exit 125
printf '%s\\036' "$seen$sep$joined" \\
  >> "$PARITY_RECORDS/$$" || exit 125
if [ "$name" = sudo ]; then
  case "$1" in
    -n) exit "$STUB_SUDO_STATUS" ;;
    -S) IFS= read -r given; [ "$given" = "@PASSWORD@" ]; exit ;;
    *) exit 0 ;;
  esac
fi
if [ "$1" = --become-password-file ]; then
  IFS= read -r given < "$2"
  if [ "$given" != "@PASSWORD@" ]; then
    echo "wrong password in the file"
    exit 1
  fi
fi
if [ "$joined" = "${PARITY_FAIL-}" ]; then
  line=1
  while [ "$line" -le 30 ]; do
    echo "failing line $line"
    line=$((line + 1))
  done
  exit 1
fi
if [ "$name" = unshare ]; then
  shift 4
  exec "$@"
fi
# ansible-galaxy answers before the first check starts; only checks take time.
if [ -n "${PARITY_SLEEP-}" ] && [ "$name" != ansible-galaxy ]; then sleep "$PARITY_SLEEP"; fi
echo "passed: $name $*"
printf 'end %s\\n' "$$" >> "$PARITY_EVENTS"
""".replace("@PASSWORD_FILES@", PASSWORD_FILES).replace("@PASSWORD@", PASSWORD)
TIMEOUT = 120
# Much less than the minute that an interrupted check would still sleep.
GONE_SECONDS = 10

Command = tuple[str, ...]


@dataclass(frozen=True)
class Call:
    process: str
    own_temporary: bool
    temporary: str
    display: str
    typed_password: bool
    directory: str
    terminal: bool
    command: Command


@dataclass
class Result:
    code: int
    output: str
    calls: list[Call]
    # The process number of every start and end, in order.
    events: list[tuple[str, str]]

    def commands(self) -> Counter[Command]:
        """Every command, with the random part of a password file's name removed."""
        return Counter(
            tuple(PASSWORD_FILES if Path(part).name.startswith(PASSWORD_FILES) else part
                  for part in call.command)
            for call in self.calls
        )

    def verdict(self) -> list[str]:
        """From the blank line before the verdict to the end."""
        lines = self.output.splitlines()
        found = [number for number, line in enumerate(lines) if line in VERDICTS]
        return lines[found[0]:] if len(found) == 1 else [f"{len(found)} verdicts"]


@dataclass(frozen=True)
class Credential:
    name: str
    # The verdict when no check fails.
    verdict: str
    file: str = ""
    isolated: str = ""
    sudo_status: str = "1"
    # What is typed at each prompt; None when standard input is no terminal.
    typed: tuple[str, ...] | None = None


CREDENTIALS = (
    Credential("a readable password file", GREEN, file="readable"),
    Credential("a missing password file", FAILED, file="missing"),
    Credential("an unreadable password file", FAILED, file="unreadable"),
    Credential("a password file and isolation", GREEN, file="readable", isolated="1"),
    Credential("isolation", GREEN, isolated="1"),
    Credential("isolation switched off", INCOMPLETE, isolated="0"),
    Credential("passwordless sudo", GREEN, sudo_status="0"),
    Credential("no credential", INCOMPLETE),
    Credential("the right password", GREEN, typed=(f"{PASSWORD}\n",)),
    Credential("the right password at the third try", GREEN,
               typed=("wrong\n", "\n", f"{PASSWORD}\n")),
    Credential("three wrong passwords", FAILED, typed=("wrong\n", "wrong\n", "wrong\n")),
    # A refused password never falls back to sudo that works without one.
    Credential("end of input at the prompt", FAILED, sudo_status="0", typed=("\x04",)),
)
FILE, NONE, TYPED = CREDENTIALS[0], CREDENTIALS[7], CREDENTIALS[8]


def show(command: Command) -> str:
    return shlex.join(command)


@dataclass
class Fixture:
    """The two programs in one checkout, and a PATH of stubs."""

    base: Path
    checkout: Path
    runs: int = 0
    path: str = field(init=False)
    bash: str = field(init=False)

    def __post_init__(self) -> None:
        stubs = self.base / "stubs"
        real = self.base / "real"
        for directory in (stubs, real, self.base / "home", self.base / "runtime",
                          self.base / "inherited"):
            directory.mkdir()
        for name in STUBBED:
            (stubs / name).write_text(STUB, encoding="utf-8")
            (stubs / name).chmod(0o755)
        for name in (*REAL, "bash"):
            found = shutil.which(name)
            if found is None:
                raise FileNotFoundError(f"{name} is not installed")
            if name == "bash":
                self.bash = found
            else:
                (real / name).symlink_to(found)
        self.path = f"{stubs}{os.pathsep}{real}"
        for name in ("readable", "unreadable"):
            (self.base / name).write_text(f"{PASSWORD}\n", encoding="utf-8")
        (self.base / "unreadable").chmod(0)

    def environment(self, credential: Credential, fail: Command, display: str,
                    sleep: str) -> dict[str, str]:
        self.runs += 1
        records = self.base / f"records-{self.runs}"
        records.mkdir()
        environment = {
            "PATH": self.path,
            "HOME": str(self.base / "home"),
            "LC_ALL": "C",
            "XDG_RUNTIME_DIR": str(self.base / "runtime"),
            "ANSIBLE_LOCAL_TEMP": str(self.base / "inherited"),
            "PARITY_RECORDS": str(records),
            "PARITY_EVENTS": str(self.base / f"events-{self.runs}"),
            "PARITY_FAIL": FIELD.join(fail),
            "PARITY_SLEEP": sleep,
            "STUB_SUDO_STATUS": credential.sudo_status,
        }
        if display:
            environment["DISPLAY"] = display
        if credential.isolated:
            environment["CUSTOSPHERA_RENDER_ISOLATED"] = credential.isolated
        if credential.file:
            environment["PRIVATESTACK_BECOME_PASSWORD_FILE"] = str(self.base / credential.file)
        return environment

    def run(self, program: Path, credential: Credential = FILE, *, fail: Command = (),
            display: str = "", sleep: str = "",
            meanwhile: Callable[[subprocess.Popen[bytes]], None] | None = None) -> Result:
        interpreter = self.bash if program == VERIFY else sys.executable
        environment = self.environment(credential, fail, display, sleep)
        output = self.base / f"output-{self.runs}"
        with output.open("wb") as sink:
            code = self.execute([interpreter, str(self.checkout / program)], environment, sink,
                                credential.typed, meanwhile)
        calls = []
        for record in sorted(Path(environment["PARITY_RECORDS"]).iterdir()):
            text = record.read_text(encoding="utf-8")
            if not text.endswith(RECORD):
                raise ValueError(f"unterminated stub record in {record}")
            for entry in text.split(RECORD)[:-1]:
                own, temporary, shown, typed, directory, terminal, *command = entry.split(FIELD)
                calls.append(Call(record.name, own == "present", temporary, shown,
                                  typed == "yes", directory, terminal == "yes",
                                  tuple(command)))
        events = Path(environment["PARITY_EVENTS"])
        lines = events.read_text(encoding="utf-8").splitlines() if events.exists() else []
        return Result(code, output.read_text(encoding="utf-8"), calls,
                      [(kind, process) for kind, process in map(str.split, lines)])

    def execute(self, argv: list[str], environment: dict[str, str], sink: object,
                typed: tuple[str, ...] | None,
                meanwhile: Callable[[subprocess.Popen[bytes]], None] | None) -> int:
        """Run away from the checkout, and away from any terminal of our own."""
        master = slave = None
        if typed is not None:
            master, slave = pty.openpty()
        try:
            process = subprocess.Popen(
                argv, cwd=self.base, env=environment, start_new_session=True, stdout=sink,
                stdin=subprocess.DEVNULL if slave is None else slave,
                stderr=subprocess.STDOUT if slave is None else slave,
            )
        finally:
            if slave is not None:
                os.close(slave)
        typist = None
        if master is not None:
            typist = threading.Thread(target=answer, args=(master, typed or ()), daemon=True)
            typist.start()
        try:
            if meanwhile is not None:
                meanwhile(process)
            return process.wait(timeout=TIMEOUT)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            if typist is not None:
                typist.join(TIMEOUT)
            if master is not None:
                os.close(master)


def answer(terminal: int, typed: tuple[str, ...]) -> None:
    """Type each answer when its prompt appears, until the terminal closes."""
    seen = b""
    given = 0
    while True:
        try:
            data = os.read(terminal, 4096)
        except OSError:
            # EIO once every writer has closed the terminal.
            return
        if not data:
            return
        seen += data
        while given < len(typed) and f"{PROMPT.decode()}{given + 1}/3): ".encode() in seen:
            os.write(terminal, typed[given].encode())
            given += 1


def load_runner(checkout: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_parallel", checkout / RUNNER)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {RUNNER}")
    module = importlib.util.module_from_spec(spec)
    # The dataclasses look their own module up here.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def planned(runner: ModuleType, checkout: Path) -> list:
    """The runner's checks for this checkout, in starting order."""
    before = Path.cwd()
    os.chdir(checkout)
    try:
        return runner.list_checks(("ansible-playbook", "-i", "inventory.ini", RENDER))
    finally:
        os.chdir(before)


def write(checkout: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = checkout / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def compare_commands(where: str, verify: Result, runner: Result, errors: list[str]) -> None:
    ours, reference = runner.commands(), verify.commands()
    for command, count in sorted((reference - ours).items()):
        errors.append(f"{where}: only verify.sh runs {show(command)} ({count} more)")
    for command, count in sorted((ours - reference).items()):
        errors.append(f"{where}: only the runner runs {show(command)} ({count} more)")


def check_isolation(where: str, fixture: Fixture, result: Result, display: str,
                    errors: list[str]) -> None:
    owners: dict[str, str] = {}
    for call in result.calls:
        if call.display != display:
            errors.append(f"{where}: {show(call.command)} was given display {call.display!r}, "
                          f"not {display!r}")
        # Asked before the checks, not checks themselves.
        if call.command[0] in ("ansible-galaxy", "sudo"):
            continue
        if call.directory != str(fixture.checkout):
            errors.append(f"{where}: {show(call.command)} starts in {call.directory}, "
                          "not in the checkout")
        if call.terminal:
            errors.append(f"{where}: {show(call.command)} was given the terminal")
        if not call.own_temporary or call.temporary == str(fixture.base / "inherited"):
            errors.append(f"{where}: {show(call.command)} has no ANSIBLE_LOCAL_TEMP of its own")
        elif Path(call.temporary).is_relative_to(fixture.checkout):
            errors.append(f"{where}: {show(call.command)} keeps ANSIBLE_LOCAL_TEMP in the checkout")
        elif owners.setdefault(call.temporary, call.process) != call.process:
            errors.append(f"{where}: two checks share one ANSIBLE_LOCAL_TEMP, one of them is "
                          f"{show(call.command)}")
        if Path(call.temporary).exists() and call.temporary != str(fixture.base / "inherited"):
            errors.append(f"{where}: {show(call.command)} left its ANSIBLE_LOCAL_TEMP behind")


def check_this_tree(base: Path, errors: list[str]) -> None:
    checkout = base / "checkout"
    shutil.copytree(ROOT, checkout, symlinks=True, ignore=shutil.ignore_patterns(
        ".git", ".ansible", ".lap", ".ruff_cache", "__pycache__"))
    fixture = Fixture(base, checkout)
    runner = load_runner(checkout)

    checks = planned(runner, checkout)
    names = {check.name for check in checks}
    for name, reason in runner.RUN_ALONE.items():
        if name not in names:
            errors.append(f"the run-alone list names no check of this tree: {name}")
        if not reason.strip():
            errors.append(f"the run-alone list gives no reason for {name}")
    for name in sorted(set(runner.SECONDS) - names):
        errors.append(f"the list of durations names no check of this tree: {name}")
    levels = [check.level for check in checks]
    first_slow = next(number for number, level in enumerate(levels) if level not in CHEAP)
    late = [check.label for check in checks[first_slow:] if check.level in CHEAP]
    if late:
        errors.append(f"cheap checks wait for slower ones: {late}")
    seconds = [runner.SECONDS.get(check.name, 0) for check in checks if check.level == "0e"]
    if seconds != sorted(seconds, reverse=True) or not any(seconds):
        errors.append("the slowest contracts do not start first")

    compare_commands("this tree", fixture.run(VERIFY), fixture.run(RUNNER), errors)

    added = {
        "tests/zz_added_contract.py": "",
        "tests/zz-added-refusals.yml": "",
        "tests/zz_added.bats": "",
        "playbooks/zz-added.yml": "",
        "tools/zz-added.sh": "#!/bin/sh\n",
    }
    write(checkout, added)
    verify, ours = fixture.run(VERIFY), fixture.run(RUNNER)
    compare_commands("this tree with one more of each", verify, ours, errors)
    arguments = {part.removeprefix("./") for command in ours.commands() for part in command}
    for name in added:
        if name not in arguments:
            errors.append(f"the added {name} was not run")
    check_isolation("this tree", fixture, ours, "", errors)


def small_tree(base: Path, runner: ModuleType) -> Fixture:
    checkout = base / "checkout"
    write(checkout, {
        **dict.fromkeys(runner.RUN_ALONE, ""),
        SPHERE: "",
        "tests/one_contract.py": "",
        "tests/two_contract.py": "",
        "tests/scene_contract.py": "qmlscene",
        "tests/other_scene_contract.py": "qmlscene",
        "tests/three-refusals.yml": "",
        "tests/four.bats": "",
        "playbooks/five.yml": "",
        "playbooks/six.yml": "",
        "tools/seven": "#!/usr/bin/env bash\n",
    })
    for program in (VERIFY, RUNNER):
        (checkout / program).parent.mkdir(exist_ok=True)
        shutil.copy2(ROOT / program, checkout / program)
    return Fixture(base, checkout)


def check_credentials(fixture: Fixture, errors: list[str]) -> None:
    contract = ("python", "tests/one_contract.py")
    for credential in CREDENTIALS:
        # Root reads a mode 0 file anyway; the missing file covers it.
        if credential.file == "unreadable" and os.geteuid() == 0:
            continue
        for fail in ((), contract):
            where = credential.name + (" and a failing contract" if fail else "")
            verify = fixture.run(VERIFY, credential, fail=fail)
            ours = fixture.run(RUNNER, credential, fail=fail)
            compare_commands(where, verify, ours, errors)
            wanted = FAILED if fail else credential.verdict
            code = 0 if wanted == GREEN else 1
            if ours.code != code or ours.code != verify.code:
                errors.append(f"{where}: the runner exited {ours.code}, verify.sh {verify.code}, "
                              f"expected {code}")
            if ours.verdict()[0] != wanted or ours.verdict() != verify.verdict():
                errors.append(f"{where}: the runner ended {ours.verdict()}, verify.sh "
                              f"{verify.verdict()}, expected {wanted!r}")
            for program, result in (("the runner", ours), ("verify.sh", verify)):
                missing = result.output.splitlines().count(JUDGE_NOT_RUN)
                if missing != (credential.verdict == INCOMPLETE):
                    errors.append(f"{where}: {program} reports the missing judge {missing} times")
            left = sorted(path.name for path in (fixture.base / "runtime").iterdir())
            if left:
                errors.append(f"{where}: a password file was left behind: {left}")
                return


def check_every_failure(fixture: Fixture, runner: ModuleType, errors: list[str]) -> None:
    whole = fixture.run(RUNNER, display=":7")
    check_isolation("the small tree", fixture, whole, ":7", errors)
    shown = [line for line in whole.output.splitlines() if line.startswith("   | passed: ")]
    if shown != [f"   | passed: python {SPHERE}"]:
        errors.append(f"a passing run shows {shown}, not only what level 0j reports")

    labels: dict[Command, list[str]] = {}
    for check in planned(runner, fixture.checkout):
        # A stub records what xargs starts, not xargs.
        command = check.command
        if command[0] == "xargs":
            command = (*command[1:], *check.text.split())
        if check.level == "2b":
            command = ("ansible-playbook", "--become-password-file",
                       str(fixture.base / "readable"), *command[1:])
        labels.setdefault(command, []).append(check.label)
    ran = {command for command in whole.commands() if command[0] != "ansible-galaxy"}
    if set(labels) != ran:
        errors.append(f"the runner's list and what it ran differ: {set(labels) ^ ran}")

    tail = [f"   | failing line {number}" for number in range(6, 31)]
    for command in sorted(ran & set(labels)):
        where = f"{show(command)} failing"
        result = fixture.run(RUNNER, fail=command)
        if result.code != 1 or result.verdict() != [FAILED]:
            errors.append(f"{where}: exited {result.code} and ended {result.verdict()}")
        if result.commands() != whole.commands():
            errors.append(f"{where}: the other checks did not all run")
        lines = result.output.splitlines()
        for label in labels[command]:
            at = [number for number, line in enumerate(lines) if line.startswith(f"FAIL  {label}  ")]
            if len(at) != 1:
                errors.append(f"{where}: {label} is reported as failed {len(at)} times")
            elif lines[at[0] + 1:at[0] + 27] != [*tail, lines[at[0] + 26]] or (
                    lines[at[0] + 26].startswith("   | ")):
                errors.append(f"{where}: {label} is not followed by its last 25 lines")
        failures = sum(line.startswith("FAIL  ") for line in lines)
        if failures != len(labels[command]):
            errors.append(f"{where}: {failures} checks are reported as failed")


def check_requirements(fixture: Fixture, errors: list[str]) -> None:
    galaxy = ("ansible-galaxy", "collection", "list", "community.libvirt")
    bats = fixture.base / "stubs/bats"
    for where, fail in (("a missing collection", galaxy), ("a missing tool", ())):
        if not fail:
            bats.rename(fixture.base / "bats")
        verify, ours = fixture.run(VERIFY, fail=fail), fixture.run(RUNNER, fail=fail)
        if not fail:
            (fixture.base / "bats").rename(bats)
        compare_commands(where, verify, ours, errors)
        if (ours.code, ours.output) != (verify.code, verify.output) or ours.code != 1:
            errors.append(f"{where}: the runner exited {ours.code} with {ours.output!r}, "
                          f"verify.sh {verify.code} with {verify.output!r}")


def check_absent_program(fixture: Fixture, errors: list[str]) -> None:
    """Neither program looks for python3 first; a check that needs it must fail."""
    stub = fixture.base / "stubs/python3"
    stub.rename(fixture.base / "python3")
    verify, ours = fixture.run(VERIFY), fixture.run(RUNNER)
    (fixture.base / "python3").rename(stub)
    compare_commands("python3 not installed", verify, ours, errors)
    if (ours.code, ours.verdict()) != (1, [FAILED]) or verify.code != 1:
        errors.append(f"python3 not installed: the runner exited {ours.code} and ended "
                      f"{ours.verdict()}, verify.sh exited {verify.code}")


def check_scene_limit(runner: ModuleType, errors: list[str]) -> None:
    scene = runner.Check("0e", "a scene", ("python", "scene"), scene=True)
    plain = runner.Check("0e", "a plain check", ("python", "plain"))
    drawing = [runner.Running(scene, None, Path(), 0.0)]
    if runner.next_check([scene, plain], drawing, 4, 1) is not plain:
        errors.append("a scene past the limit starts, or keeps a plain check from starting")
    if runner.next_check([scene, plain], drawing, 4, 2) is not scene:
        errors.append("a scene within the limit does not start in its turn")
    scenes = {check.name for check in planned(runner, ROOT) if check.scene}
    if not {SPHERE, "tests/host_quickshell_runtime_contract.py"} <= scenes:
        errors.append(f"contracts that open a scene are not recognized: {sorted(scenes)}")


def check_run_alone(fixture: Fixture, runner: ModuleType, errors: list[str]) -> None:
    result = fixture.run(RUNNER, TYPED, sleep="0.2")
    check_isolation("a typed password", fixture, result, "", errors)
    # sudo and ansible-galaxy answer before the first check starts.
    names = {call.process: call.command[-1] for call in result.calls
             if call.command[0] not in ("ansible-galaxy", "sudo")}
    alone = {process for process, name in names.items() if name in runner.RUN_ALONE}
    running: set[str] = set()
    most = 0
    ordinary = set(names) - alone
    for kind, process in result.events:
        if process not in names:
            continue
        if kind == "end":
            running.discard(process)
            ordinary.discard(process)
            continue
        beside = running | ({process} if running else set())
        if beside & alone:
            errors.append("a run-alone check ran beside another: "
                          f"{sorted(names[one] for one in beside)}")
        if process in alone and ordinary:
            errors.append(f"{names[process]} did not wait for the ordinary checks")
        running.add(process)
        most = max(most, len(running))
    if len(alone) != len(runner.RUN_ALONE) + 1:
        errors.append(f"{len(alone)} run-alone checks ran, expected the list and level 0j again")
    if most < 2:
        errors.append("no two ordinary checks ran side by side")
    kept = [show(call.command) for call in result.calls
            if call.typed_password and call.process in alone]
    if kept:
        errors.append(f"the typed password was still on disk after the render suite: {kept}")
    # The checks' directories are numbered in starting order; the order in which
    # the stubs report is not exact for checks that start together.
    first = min((call for call in result.calls if call.process in names),
                key=lambda call: call.temporary)
    if first.command[-1] != RENDER:
        errors.append(f"{show(first.command)} started before the render suite, with the typed "
                      "password on disk")


def exists(process: int) -> bool:
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    return True


def check_interruption(fixture: Fixture, errors: list[str]) -> None:
    def send(number: int) -> Callable[[subprocess.Popen[bytes]], None]:
        """Send the signal once the third check has started."""
        def meanwhile(process: subprocess.Popen[bytes]) -> None:
            records = fixture.base / f"records-{fixture.runs}"
            deadline = time.monotonic() + TIMEOUT
            while not any(b"schema_validate" in path.read_bytes() for path in records.iterdir()):
                if process.poll() is not None or time.monotonic() > deadline:
                    return
                time.sleep(0.02)
            process.send_signal(number)
        return meanwhile

    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        result = fixture.run(RUNNER, sleep="0.1", meanwhile=send(signal.SIGHUP))
    finally:
        signal.signal(signal.SIGHUP, before)
    if result.code != 0 or result.verdict()[0] != GREEN:
        errors.append(f"an ignored hangup ended the run: exit {result.code}, {result.verdict()}")

    result = fixture.run(RUNNER, TYPED, sleep="60", meanwhile=send(signal.SIGTERM))
    if result.code != 128 + signal.SIGTERM or result.verdict() != ["0 verdicts"]:
        errors.append(f"an interrupted run exited {result.code} and ended {result.verdict()}")
    if any((fixture.base / "runtime").iterdir()):
        errors.append("an interrupted run left the password file behind")
    # A killed process answers until its new parent has collected it.
    deadline = time.monotonic() + GONE_SECONDS
    for call in result.calls:
        while exists(int(call.process)):
            if time.monotonic() > deadline:
                errors.append(f"an interrupted run left {show(call.command)} running")
                break
            time.sleep(0.02)


def collect_errors() -> list[str]:
    errors: list[str] = []
    for relative in (VERIFY, RUNNER):
        path = ROOT / relative
        try:
            regular = stat.S_ISREG(path.lstat().st_mode) and path.resolve() == path
        except OSError as error:
            return [f"cannot read {relative}: {error}"]
        if not regular:
            return [f"{relative}: must be a regular, unredirected file"]
    with tempfile.TemporaryDirectory(prefix="custosphera-verify-parallel-") as temporary:
        base = Path(temporary).resolve()
        for name in ("this-tree", "small"):
            (base / name).mkdir()
        try:
            check_this_tree(base / "this-tree", errors)
            runner = load_runner(ROOT)
            fixture = small_tree(base / "small", runner)
            check_requirements(fixture, errors)
            check_absent_program(fixture, errors)
            check_scene_limit(runner, errors)
            check_credentials(fixture, errors)
            check_every_failure(fixture, runner, errors)
            check_run_alone(fixture, runner, errors)
            check_interruption(fixture, errors)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            errors.append(f"the fixture could not run: {error}")
    return errors


def main() -> int:
    errors = collect_errors()
    if errors:
        print("VERIFY PARALLEL PARITY CONTRACT FAILED", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("verify parallel parity contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
