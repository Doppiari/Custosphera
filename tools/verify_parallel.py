#!/usr/bin/env python3
"""Run the checks of verify.sh, the independent ones side by side.

    python3 tools/verify_parallel.py

verify.sh stays the reference: this runs the same commands, no more and no
fewer, and ends with the same verdict and exit status. Only the order, the
number of checks at once and the layout of the output differ.
tests/verify_parallel_parity_contract.py runs both with recording stubs and
compares them.

The cheap checks start first, so a lint or syntax error shows within seconds;
then the render suite and the rest, the slowest first. After a typed password
the render suite starts before everything, because the password is in a file
until it ends. The checks in RUN_ALONE run after all the others, one at a time.

Each check gets its own ANSIBLE_LOCAL_TEMP outside the checkout, and an empty
standard input, because two checks cannot share a terminal. The environment
is otherwise passed on as it is.
"""

from __future__ import annotations

import argparse
import getpass
import glob
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, NoReturn

ROOT = Path(__file__).resolve().parents[1]

# The checks that must not share the machine, each with its reason. A name is
# the one printed for the check, without its level: it covers every level
# that runs it.
RUN_ALONE: dict[str, str] = {
    "tests/focus_provenance_accent_contract.py":
        "gives the accent service a few seconds of real time to prove a window; "
        "a busy machine uses them up and the window reads Unknown",
    "tests/focus_accent_self_update_contract.py":
        "waits a bounded time for the accent service to restart itself",
    "tests/documentation_capture_contract.py":
        "renders a 3840x2160 scene on the CPU within a fixed time limit",
    "tests/sfere_view_contract.py":
        "checks the resolution the view picks from the frame time it measures",
    "tests/sfere_live_layer_contract.py":
        "compares the movement of a live layer over real frames",
    "tests/network_sphere_contract.py":
        "starts its own Xvfb servers and expects the display numbers it picks to "
        "stay free; levels 0e and 0j both run it",
    "tests/host_identity_asset_contract.py":
        "draws each wallpaper on the CPU within a fixed time limit",
    "tests/hyperlabctl_contract.py":
        "gives a query of the compositor half a second; a busy machine uses it up "
        "and a fullscreen change reads as failed",
    "tests/qcow2_header_contract.py":
        "expects the header reader to answer within one second",
}

# Seconds measured on an 8-core laptop, only to start the slowest first. A
# check that is not listed starts after these, the largest file first.
SECONDS: dict[str, int] = {
    "tests/guest_memory_outcome_contract.py": 678,
    "tests/guest_memory_rollback_contract.py": 646,
    "tests/guest_inventory_contract.py": 584,
    "tests/release_acceptance_contract.py": 511,
    "tests/host_identity_asset_contract.py": 365,
    "tests/shell_reload_after_apply_contract.py": 361,
    "tests/guest_memory_start_contract.py": 322,
    "tests/trust_pool_v3_generated_contract.py": 273,
    "tests/guest_contract.py": 199,
    "ansible-lint": 167,
    "tests/contract_mutations.py": 155,
    "tests/host_quickshell_runtime_contract.py": 134,
    "tests/image-store-refusals.yml": 93,
    "tests/machine_showcase_contract.py": 70,
    "tests/release_probe_contract.py": 66,
    "tests/verify_parallel_parity_contract.py": 65,
    "tests/host_clock_sync_contract.py": 61,
    "tests/hyperlabctl_contract.py": 59,
    "tests/host_machine_provision_contract.py": 59,
    "tests/host_compositor_adapter_behaviour_contract.py": 54,
    "tests/guest_memory_contract.py": 54,
    "tests/shell_code_plan_contract.py": 53,
    "tests/c10_machine_create_plan_contract.py": 51,
    "tests/acceptance_scripts_contract.py": 46,
    "tests/vfio_boot_esp_mode_contract.py": 40,
    "tests/bar_core_focus_contract.py": 39,
    "tests/host_desktop_common_contract.py": 34,
    "tests/guest_desk_helper_contract.py": 34,
    "tests/guest_workspace_shell_runtime_contract.py": 33,
    "bats": 32,
    "tests/machine_sphere_contract.py": 30,
    "tests/host_operation_integration_contract.py": 30,
    "tests/docs_contract.py": 27,
    "tests/theme_registry_contract.py": 24,
    "tests/guardian_wallpaper_contract.py": 23,
}

# A contract that names one of these opens a Qt scene, which draws on the CPU.
SCENE = re.compile(rb"qmlscene|Xvfb|quickshell_runtime")

SHELL_SCRIPTS = (
    "grep", "-rIlE", "^#!(/usr)?/bin/(env )?(ba)?sh", "--exclude-dir=.git",
    "--exclude-dir=bootstrap", "--exclude-dir=evidence", "--exclude=*.md", ".",
)
PLAYBOOK = ("ansible-playbook", "-i", "inventory.ini")
RENDER = "tests/render.yml"
LAST_LINES = 25
POLL_SECONDS = 0.05
STOP_SECONDS = 5


@dataclass(frozen=True)
class Check:
    level: str
    name: str
    command: tuple[str, ...]
    # Text for its standard input, which is otherwise empty.
    text: str = ""
    # Show what it reports when it passes too, as verify.sh does for level 0j.
    reported: bool = False
    scene: bool = False

    @property
    def label(self) -> str:
        return f"{self.level} {self.name}"

    @property
    def alone(self) -> bool:
        return self.name in RUN_ALONE


@dataclass(frozen=True)
class Render:
    """How level 2b runs, decided as run_render in verify.sh decides it."""

    command: tuple[str, ...] = ()
    # Why the suite cannot run at all: a failure, never a skip.
    refusal: str = ""
    judge_missing: bool = False
    password_file: Path | None = None


@dataclass
class Running:
    check: Check
    process: subprocess.Popen[bytes]
    log: Path
    started: float


def say(text: str) -> None:
    print(text, flush=True)


def complain(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def requirements() -> bool:
    for collection in ("community.general", "community.libvirt"):
        listed = shutil.which("ansible-galaxy") and subprocess.run(
            ["ansible-galaxy", "collection", "list", collection],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0
        if not listed:
            complain("Missing collections. Run: ansible-galaxy collection install "
                     "-r collections/requirements.yml")
            return False
    missing = [tool for tool in ("ansible-lint", "ruff", "shellcheck", "bats", "python")
               if shutil.which(tool) is None]
    if missing:
        complain(f"Missing tools: {' '.join(missing)}")
        complain("On Arch: sudo pacman -S ansible-lint ruff shellcheck bats python")
        return False
    return True


def sudo(*arguments: str, text: str = "", quiet: bool = False) -> bool:
    try:
        return subprocess.run(
            ["sudo", *arguments], input=text.encode(), check=False,
            stderr=subprocess.DEVNULL if quiet else None,
        ).returncode == 0
    except OSError:
        return False


def ask_password(password_file: Path) -> str:
    """Write a password that sudo accepts to the file, or return the refusal."""
    for attempt in (1, 2, 3):
        try:
            password = getpass.getpass(f"BECOME password (attempt {attempt}/3): ")
        except EOFError:
            return "Render tests could not read sudo credentials."
        if not password:
            complain("The become password cannot be empty.")
            continue
        if sudo("-S", "-k", "-p", "", "-v", text=f"{password}\n"):
            password_file.write_text(f"{password}\n", encoding="utf-8")
            # Prove the suite uses this credential, not a timestamp that
            # happens to be valid in this shell.
            sudo("-k")
            return ""
    return "Render tests could not validate sudo credentials."


@contextmanager
def select_render() -> Iterator[Render]:
    """The branches of run_render in verify.sh, in the same order.

    The only sudo calls are the ones verify.sh makes. A password is asked
    before any check starts, not between the lines of the others. Its file
    exists only until the render suite ends, as in verify.sh, but here other
    checks run beside that suite.
    """
    supplied = os.environ.get("PRIVATESTACK_BECOME_PASSWORD_FILE", "")
    if supplied:
        if not os.access(supplied, os.R_OK):
            yield Render(refusal="Configured become password file is not readable.")
            return
        yield Render(("ansible-playbook", "--become-password-file", supplied,
                      "-i", "inventory.ini", RENDER))
        return
    if os.environ.get("CUSTOSPHERA_RENDER_ISOLATED") == "1":
        say("Running the render judge in a disposable network namespace.")
        yield Render(("unshare", "--user", "--map-root-user", "--net", "--",
                      *PLAYBOOK, RENDER, "-e", "ansible_become=false"))
        return
    if os.isatty(0):
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        if not runtime.is_dir() or runtime.stat().st_uid != os.geteuid():
            yield Render(refusal=f"Render tests require a private user runtime directory: {runtime}")
            return
        try:
            # Created readable and writable by its owner only.
            handle, name = tempfile.mkstemp(prefix="privatestack-verify-become.", dir=runtime)
        except OSError:
            yield Render(refusal="Render tests could not create a private become password file.")
            return
        os.close(handle)
        password_file = Path(name)
        try:
            refusal = ask_password(password_file)
            if refusal:
                yield Render(refusal=refusal)
                return
            yield Render(("ansible-playbook", "--become-password-file", name,
                          "-i", "inventory.ini", RENDER), password_file=password_file)
        finally:
            password_file.unlink(missing_ok=True)
        return
    if sudo("-n", "true", quiet=True):
        yield Render((*PLAYBOOK, RENDER))
        return
    complain("Render tests require sudo credentials for the nft -c judge. Set "
             "PRIVATESTACK_BECOME_PASSWORD_FILE or run interactively. Running the other render "
             "invariants with --skip-tags privileged.")
    yield Render((*PLAYBOOK, RENDER, "--skip-tags", "privileged"), judge_missing=True)


def matching(pattern: str) -> list[str]:
    return sorted(glob.glob(pattern))


def is_scene(path: str) -> bool:
    try:
        return SCENE.search(Path(path).read_bytes()) is not None
    except OSError:
        # Running it reports the same problem.
        return False


def slowest_first(check: Check) -> tuple[int, int]:
    try:
        size = os.path.getsize(check.name)
    except OSError:
        size = 0
    return -SECONDS.get(check.name, 0), -size


def list_checks(render: tuple[str, ...], render_first: bool = False) -> list[Check]:
    """Every check of verify.sh for the tree in the current directory, in starting order."""
    def python(level: str, script: str, *arguments: str, program: str = "python") -> Check:
        return Check(level, script, (program, script, *arguments))

    scripts = subprocess.run(
        SHELL_SCRIPTS, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, check=False,
    ).stdout
    cheap = [Check("0h", "ruff", ("ruff", "check", "."))]
    if scripts:
        cheap.append(Check("0a", "shellcheck", ("xargs", "shellcheck"), text=scripts))
    cheap += [
        python("0c", "tests/schema_validate.py"),
        python("0b", "tests/static_contract.py"),
        python("0g", "tools/palette/audit_palette.py", "tools/palette/palette.yml",
               program="python3"),
        python("0g", "tools/palette/verify_surfaces.py", "themes", program="python3"),
        python("0g", "tools/choices/choices.py", "check", program="python3"),
        python("0g", "tools/choices/test_choices.py", program="python3"),
        python("0g", "tools/choices/test_consistency.py", program="python3"),
    ]
    # As in the shell, a pattern without a match stays as it is and fails.
    cheap += [Check("1", playbook, ("ansible-playbook", "--syntax-check", "-i", "inventory.ini",
                                    playbook))
              for playbook in matching("playbooks/*.yml") or ["playbooks/*.yml"]]

    rest = [
        python("0d", "tests/schema_mutations.py"),
        python("0d", "tests/contract_mutations.py"),
        Check("0f", "tools/shell-tests/run.sh", ("sh", "tools/shell-tests/run.sh")),
        Check("0i", "ansible-lint", ("ansible-lint",)),
        Check("0j", "tests/network_sphere_contract.py",
              ("python", "tests/network_sphere_contract.py"), reported=True, scene=True),
    ]
    rest += [Check("0e", contract, ("python", contract), scene=is_scene(contract))
             for contract in matching("tests/*_contract.py")]
    rest += [Check("2a", suite, (*PLAYBOOK, suite)) for suite in matching("tests/*-refusals.yml")]
    protocols = matching("tests/*.bats")
    if protocols:
        rest.append(Check("3", "bats", ("bats", *protocols)))
    rest.sort(key=slowest_first)
    suite = [Check("2b", RENDER, render)] if render else []
    return suite + cheap + rest if render_first else cheap + suite + rest


def next_check(waiting: list[Check], running: list[Running], slots: int,
               scene_slots: int) -> Check | None:
    """The next check that may start now; one from RUN_ALONE needs an idle machine."""
    if len(running) >= slots or any(one.check.alone for one in running):
        return None
    scenes = sum(one.check.scene for one in running)
    for check in waiting:
        if not check.alone and (not check.scene or scenes < scene_slots):
            return check
    if running or not waiting:
        return None
    return waiting[0]


def start(check: Check, workspace: Path) -> Running:
    ansible = workspace / "ansible"
    ansible.mkdir(parents=True)
    text = workspace / "input"
    text.write_text(check.text, encoding="utf-8")
    log = workspace / "log"
    environment = {**os.environ, "PWD": str(ROOT), "ANSIBLE_LOCAL_TEMP": str(ansible)}
    began = time.monotonic()
    with text.open("rb") as source, log.open("wb") as output:
        command = check.command
        try:
            process = launch(command, source, output, environment)
        except OSError as error:
            # What the shell does with a command it cannot start.
            output.write(f"{command[0]}: {error.strerror}\n".encode())
            output.flush()
            process = launch((sys.executable, "-c", "raise SystemExit(127)"), source, output,
                             environment)
    return Running(check, process, log, began)


def launch(command: tuple[str, ...], source: IO[bytes], output: IO[bytes],
           environment: dict[str, str]) -> subprocess.Popen[bytes]:
    # A session of its own, so that an interrupted run can stop all of it.
    return subprocess.Popen(command, cwd=ROOT, env=environment, stdin=source, stdout=output,
                            stderr=subprocess.STDOUT, start_new_session=True)


def stop(running: list[Running]) -> None:
    for send in (signal.SIGTERM, signal.SIGKILL):
        for one in running:
            try:
                os.killpg(one.process.pid, send)
            except OSError:
                pass
        deadline = time.monotonic() + STOP_SECONDS
        for one in running:
            try:
                one.process.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass


def report(one: Running, code: int) -> None:
    seconds = time.monotonic() - one.started
    say(f"{'OK  ' if code == 0 else 'FAIL'}  {one.check.label}  {seconds:.1f} s")
    if code == 0 and not one.check.reported:
        return
    lines = one.log.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines if code == 0 else lines[-LAST_LINES:]:
        say(f"   | {line}")


def leave(number: int, _frame: object) -> NoReturn:
    raise SystemExit(128 + number)


def on_signals(handler: Callable[[int, object], object]) -> None:
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        # What the caller ignores stays ignored, as nohup asks for SIGHUP.
        if signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, handler)


@contextmanager
def deferred_signals() -> Iterator[list[int]]:
    """Note a signal instead of leaving at once.

    Leaving between the start of a check and its entry in the running list
    would forget the check and leave it running.
    """
    noted: list[int] = []
    on_signals(lambda received, _frame: noted.append(received))
    try:
        yield noted
    finally:
        on_signals(leave)


def run_checks(checks: list[Check], render: Render, slots: int, scene_slots: int) -> list[Check]:
    """Run every check and return the ones that failed."""
    waiting = list(checks)
    running: list[Running] = []
    failed: list[Check] = []
    with deferred_signals() as noted, \
            tempfile.TemporaryDirectory(prefix="verify-parallel-") as directory:
        try:
            while waiting or running:
                while (check := next_check(waiting, running, slots, scene_slots)) is not None:
                    waiting.remove(check)
                    number = len(checks) - len(waiting)
                    running.append(start(check, Path(directory) / f"{number:03}"))
                    if noted:
                        break
                if noted:
                    leave(noted[0], None)
                time.sleep(POLL_SECONDS)
                for one in list(running):
                    code = one.process.poll()
                    if code is None:
                        continue
                    running.remove(one)
                    if one.check.level == "2b" and render.password_file is not None:
                        render.password_file.unlink(missing_ok=True)
                    report(one, code)
                    if code != 0:
                        failed.append(one.check)
        finally:
            stop(running)
    return failed


def verdict(failed: bool, judge_missing: bool) -> int:
    """The last lines and the exit status of verify.sh."""
    say("")
    if failed:
        say("VERIFICATION FAILED - read above. No commit until this is green.")
        if judge_missing:
            say("The privileged nft -c judge did not run either (no sudo credentials).")
        return 1
    if judge_missing:
        say("VERIFICATION INCOMPLETE - every check that ran passed, but the privileged "
            "nft -c judge did not run.")
        say("Not a commit or release result: run ./verify.sh again with sudo credentials.")
        return 1
    say("ALL GREEN - ready to commit.")
    say("(level 4 - the real world - runs on the host: --check --diff, run, changed=0)")
    return 0


def main() -> int:
    argparse.ArgumentParser(
        description="Run the checks of verify.sh, the independent ones side by side."
    ).parse_args()
    on_signals(leave)
    os.chdir(ROOT)
    if not requirements():
        return 1

    slots = max(2, (os.cpu_count() or 2) - 2)
    scene_slots = slots // 2
    with select_render() as render:
        checks = list_checks(render.command, render_first=render.password_file is not None)
        last = sum(check.alone for check in checks)
        say(f"{len(checks)} checks, up to {slots} at once; the last {last} run alone.")
        if render.refusal:
            say(f"FAIL  2b {RENDER}  not started")
            say(f"   | {render.refusal}")
        failed = run_checks(checks, render, slots, scene_slots)
    if render.judge_missing:
        say(f"   NOT RUN - the privileged nft -c judge of {RENDER} (no sudo credentials)")
    names = [check.label for check in failed]
    if render.refusal:
        names.append(f"2b {RENDER}")
    if names:
        say("")
        say("Failed:")
        for name in names:
            say(f"  {name}")
    return verdict(bool(names), render.judge_missing)


if __name__ == "__main__":
    raise SystemExit(main())
