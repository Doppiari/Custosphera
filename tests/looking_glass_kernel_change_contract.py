#!/usr/bin/env python3
"""The Looking Glass module is judged for the running kernel
(problems/looking-glass-module-of-another-kernel.md).

dkms keeps one build of a module for each kernel. The role used to skip the
build whenever `dkms status` named kvmfr at all, so a line for the kernel
before an upgrade, or one that says only `added`, passed for a module the
running kernel can load, and the role failed later at modprobe.

This contract runs the role's own tasks, from the reading of the module
version to the last build, under ansible-playbook. `dkms` is a stand-in that
answers `status` from a file and records the arguments and the directory of
every call. The status lines are the ones dkms 3.4.3 prints.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/looking_glass"
RECIPE = "Read the dkms recipe of the pinned source"
VERSION_REFUSE = "Refuse a pinned source without exactly one kvmfr version"
STATUS = "Ask dkms what it holds of kvmfr"
REFUSE = "Refuse to build kvmfr for a kernel that waits for a restart"
FIRST_BUILD = "Build and install the kvmfr module through dkms"
REBUILD = "Build the registered kvmfr module for the running kernel"
MODULES = {"ansible.builtin.slurp", "ansible.builtin.assert", "ansible.builtin.command",
           "ansible.builtin.set_fact", "ansible.builtin.stat"}
RESTART = "The system was updated and waits for a restart. Restart, then apply again."

VERSION = "0.0.12"
RUNNING = "7.2.6-hardened1-1-hardened"
BEFORE = "7.2.5-hardened1-1-hardened"
# The file the pinned source carries, with the version this contract asks for.
DKMS_CONF = f'''PACKAGE_NAME="kvmfr"
PACKAGE_VERSION="{VERSION}"
BUILT_MODULE_NAME[0]="${{PACKAGE_NAME}}"
MAKE[0]="make KDIR=${{kernel_source_dir}}"
CLEAN="make KDIR=${{kernel_source_dir}} clean"
DEST_MODULE_LOCATION[0]="/kernel/drivers/misc"
AUTOINSTALL="yes"
'''
STAND_IN = '''#!{python}
import json, os, sys
from pathlib import Path

here = Path(__file__).resolve().parent
with (here / "calls").open("a", encoding="utf-8") as calls:
    calls.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
if sys.argv[1:2] == ["status"]:
    answer = json.loads((here / "answer").read_text(encoding="utf-8"))
    sys.stdout.write(answer["stdout"])
    sys.stderr.write(answer["stderr"])
    sys.exit(answer["rc"])
print("stand-in: done")
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Looking Glass kernel change contract: {message}")


def flat(tasks: list[dict]) -> Iterator[dict]:
    """Every task of the role, the ones inside a block included, in order."""
    for task in tasks:
        yield task
        for part in ("block", "rescue", "always"):
            yield from flat(task.get(part, []))


def dkms_words(task: dict) -> list[str] | None:
    """The words of a task that runs dkms, or None for any other task."""
    command = task.get("ansible.builtin.command")
    if command is None:
        return None
    if isinstance(command, str):
        words = command.split()
    else:
        words = command["argv"] if "argv" in command else command["cmd"].split()
    return words if isinstance(words, list) and Path(words[0]).name == "dkms" else None


def role_tasks() -> list[dict]:
    """The contiguous tasks that settle the module, and nothing else.

    A refusal that is followed by a build or a modprobe in the file would
    not be seen by a run that stops at the refusal, so the order is read
    here, from the whole role.
    """
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    names = [task.get("name") for task in tasks]
    for name in (RECIPE, VERSION_REFUSE, STATUS, REFUSE, FIRST_BUILD, REBUILD):
        require(names.count(name) == 1, f"the role does not have exactly one task {name!r}")
    order = [names.index(name) for name in (RECIPE, VERSION_REFUSE, STATUS, REFUSE)]
    require(order == sorted(order), "the reading, the status and the refusal are out of order")
    builds = sorted(names.index(name) for name in (FIRST_BUILD, REBUILD))
    require(names.index(REFUSE) < builds[0], "a build comes before the refusal of a kernel that waits")
    selected = tasks[names.index(RECIPE):builds[1] + 1]
    for task in selected:
        modules = {key for key in task if "." in key}
        require(len(modules) == 1 and modules <= MODULES, f"unexpected module in {task['name']!r}")
        require("ansible.builtin.command" not in task or dkms_words(task) is not None,
                f"{task['name']!r} runs something other than dkms")
    # Every call of dkms in the role is one this contract runs.
    callers = [task["name"] for task in flat(tasks) if dkms_words(task) is not None]
    require(callers == [task["name"] for task in selected if dkms_words(task) is not None]
            and set(callers) == {STATUS, FIRST_BUILD, REBUILD},
            f"dkms is called by {callers}, not only by the status and the two builds")
    loads = [number for number, task in enumerate(tasks) if "community.general.modprobe" in task]
    require(loads and all(task in tasks for task in flat(tasks) if "community.general.modprobe" in task),
            "the role loads kvmfr inside a block, where the order is not read")
    require(builds[1] < min(loads), "the module is loaded before it is settled for the running kernel")
    return selected


class Bench:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.source = base / "source"
        self.modules = base / "modules"
        self.stand_in = base / "bin"
        self.calls = self.stand_in / "calls"
        self.tasks = role_tasks()
        self.environment = {
            **os.environ,
            "PATH": f"{self.stand_in}{os.pathsep}{os.environ['PATH']}",
            "ANSIBLE_CONFIG": str(base / "ansible.cfg"), "ANSIBLE_STDOUT_CALLBACK": "ansible.posix.json",
            "ANSIBLE_LOCAL_TEMP": str(base / "local"), "ANSIBLE_REMOTE_TEMP": str(base / "remote"),
        }
        (base / "ansible.cfg").touch()
        (self.source / "module").mkdir(parents=True)
        self.conf(DKMS_CONF)
        self.stand_in.mkdir()
        program = self.stand_in / "dkms"
        program.write_text(STAND_IN.format(python=sys.executable), encoding="utf-8")
        program.chmod(0o755)
        # A kernel with its modules and its headers, as after a restart.
        for part in ("kernel", "build/include"):
            (self.modules / RUNNING / part).mkdir(parents=True)

    def conf(self, text: str) -> None:
        (self.source / "module/dkms.conf").write_text(text, encoding="utf-8")

    def run(self, status: str, *, rc: int = 0, stderr: str = "",
            check: bool = False) -> tuple[str | None, str, list[dict], int]:
        """The task that failed, what it said, the calls of dkms after the status, the changes."""
        (self.stand_in / "answer").write_text(json.dumps({"stdout": status, "stderr": stderr, "rc": rc}),
                                              encoding="utf-8")
        self.calls.unlink(missing_ok=True)
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "tasks": self.tasks,
                 "vars": {"ansible_python_interpreter": sys.executable, "ansible_kernel": RUNNING,
                          "looking_glass_src": str(self.source),
                          "looking_glass_modules_root": str(self.modules)}}]
        path = self.base / "play.yml"
        path.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", *(["--check"] if check else []), str(path)],
                                env=self.environment, cwd=self.base, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=120, check=False)
        try:
            report = json.loads(result.stdout[result.stdout.index("{"):])
        except ValueError:
            require(False, f"ansible-playbook gave no report: {result.stdout}\n{result.stderr}")
        answers = {task["task"]["name"]: task["hosts"]["localhost"] for task in report["plays"][0]["tasks"]}
        failed = [name for name, answer in answers.items() if answer.get("failed")]
        require((result.returncode == 0) == (not failed), f"exit {result.returncode} with failures {failed}")
        calls = [json.loads(line) for line in self.calls.read_text(encoding="utf-8").splitlines()] \
            if self.calls.exists() else []
        asked = [call for call in calls if call["argv"][:1] == ["status"]]
        if STATUS in answers:
            require([call["argv"] for call in asked] == [["status", "-m", "kvmfr"]],
                    f"dkms was asked {[call['argv'] for call in asked]}, not once for every line of kvmfr")
        said = " ".join(str(answers[failed[0]].get(key, "")) for key in ("msg", "stderr")) if failed else ""
        return (failed[0] if failed else None, said, [call for call in calls if call not in asked],
                report["stats"]["localhost"]["changed"])


def line(kernel: str, state: str, version: str = VERSION) -> str:
    return f"kvmfr/{version}, {kernel}, x86_64: {state}\n"


ADDED = f"kvmfr/{VERSION}: added\n"
BY_NAME = ["install", "-m", "kvmfr", "-v", VERSION, "-k", RUNNING]

# 1. Answers that mean the running kernel has its module.
INSTALLED: tuple[tuple[str, str], ...] = (
    ("installed for the running kernel", line(RUNNING, "installed")),
    ("installed for both kernels", line(BEFORE, "installed") + line(RUNNING, "installed")),
    ("installed for the running kernel, with a line of another kernel after it",
     line(RUNNING, "installed") + line(f"{RUNNING}-next", "built")),
    ("installed, with dkms's note about the module it replaced",
     line(RUNNING, "installed (Original modules exist)")),
)

# 2. Answers that name kvmfr and leave the running kernel without it.
NOT_INSTALLED: tuple[tuple[str, str], ...] = (
    ("a line for the kernel before the upgrade", line(BEFORE, "installed")),
    ("a line that says only added", ADDED),
    ("built and not installed for the running kernel", line(RUNNING, "built")),
    ("built for the running kernel, installed for the one before",
     line(BEFORE, "installed") + line(RUNNING, "built")),
    ("a registration whose source dkms no longer finds", f"kvmfr/{VERSION}: broken\n"),
    ("a state that only begins like installed", line(RUNNING, "installed-weak from " + BEFORE)),
    ("a kernel whose name begins like the running one", line(f"{RUNNING}-next", "installed")),
    ("another version installed for the running kernel", line(RUNNING, "installed", "0.0.11") + ADDED),
)

# 3. What a kernel upgrade without a restart takes away from the running kernel.
GONE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("no directory of the running kernel", ("",)),
    ("no headers", ("build",)),
    ("headers without their include directory", ("build/include",)),
    ("no module tree", ("kernel",)),
)


def check_installed(bench: Bench, label: str, status: str) -> None:
    for check in (False, True):
        run = "a check mode run" if check else "an apply"
        failed, said, calls, changed = bench.run(status, check=check)
        require(failed is None, f"1: {label}: {run} failed at {failed!r}: {said}")
        require(not calls, f"1: {label}: {run} called dkms {[call['argv'] for call in calls]}")
        require(changed == 0, f"1: {label}: {run} reports {changed} changes")


def check_not_installed(bench: Bench, label: str, status: str) -> None:
    failed, said, calls, changed = bench.run(status)
    require(failed is None, f"2: {label}: the apply failed at {failed!r}: {said}")
    require([call["argv"] for call in calls] == [BY_NAME],
            f"2: {label}: expected one build for {RUNNING} and {VERSION}, got {[call['argv'] for call in calls]}")
    require(changed == 1, f"2: {label}: the build is counted as {changed} changes")


def check_gone(bench: Bench, label: str, gone: tuple[str, ...]) -> None:
    for part in gone:
        shutil.rmtree(bench.modules / RUNNING / part)
    for registered, status in (("registered", ADDED), ("never registered", "")):
        for check in (False, True):
            failed, said, calls, _ = bench.run(status, check=check)
            run = f"{label}, {registered}{', check mode' if check else ''}"
            require(not calls, f"3: {run}: dkms was called {[call['argv'] for call in calls]}")
            require(failed == REFUSE, f"3: {run}: stopped at {failed!r}, not at the refusal: {said}")
            require(RESTART in said, f"3: {run}: the refusal does not say to restart: {said}")
            require(RUNNING in said, f"3: {run}: the refusal does not name the running kernel: {said}")
    # A module that is installed is not judged by what an upgrade removed.
    failed, said, calls, changed = bench.run(line(RUNNING, "installed"))
    require(failed is None and not calls and changed == 0,
            f"3: {label}: a module installed for the running kernel was refused or rebuilt: {failed}: {said}")


def check_status_fails(bench: Bench) -> None:
    error = "Error! Could not locate dkms.conf file."
    for stdout in ("", line(RUNNING, "installed")):
        failed, said, calls, _ = bench.run(stdout, rc=4, stderr=error + "\n")
        require(failed == STATUS, f"4: a status that fails stopped the role at {failed!r}, not at the status")
        require(error in said, f"4: the error of dkms is not shown: {said}")
        require(not calls, f"4: after a status that fails dkms was called {[call['argv'] for call in calls]}")


def check_never_registered(bench: Bench) -> None:
    # A line of another module's version is not a registration of the pinned one.
    for label, status in (("an empty answer", ""), ("only another version", line(RUNNING, "installed", "0.0.11"))):
        failed, said, calls, changed = bench.run(status)
        require(failed is None, f"5: {label}: the apply failed at {failed!r}: {said}")
        require(calls == [{"argv": ["install", "."], "cwd": str(bench.source / "module")}],
                f"5: {label}: expected dkms install . in the module directory, got {calls}")
        require(changed == 1, f"5: {label}: the first build is counted as {changed} changes")
        _, _, calls, _ = bench.run(status, check=True)
        require(not calls, f"5: {label}: a check mode run built the module")


def check_version(bench: Bench) -> None:
    for label, text in (("no version", DKMS_CONF.replace("PACKAGE_VERSION", "PACKAGE_REVISION")),
                        ("two versions", DKMS_CONF + 'PACKAGE_VERSION="0.0.13"\n'),
                        ("a version made by a command", DKMS_CONF.replace(f'"{VERSION}"', '"$(cat version)"'))):
        bench.conf(text)
        failed, said, calls, _ = bench.run(line(RUNNING, "installed"))
        require(failed == VERSION_REFUSE and not calls,
                f"6: a module source with {label} stopped at {failed!r}: {said}")
    # Without quotes the version is the same version.
    bench.conf(DKMS_CONF.replace(f'"{VERSION}"', VERSION))
    failed, said, calls, changed = bench.run(line(RUNNING, "installed"))
    require(failed is None and not calls and changed == 0, f"6: a version without quotes is refused: {said}")


def main() -> int:
    require(shutil.which("ansible-playbook") is not None, "ansible-playbook is required")
    checks: list[tuple[Callable[..., None], tuple]] = [
        *((check_installed, case) for case in INSTALLED),
        *((check_not_installed, case) for case in NOT_INSTALLED),
        *((check_gone, case) for case in GONE),
        (check_status_fails, ()), (check_never_registered, ()), (check_version, ()),
    ]
    with (tempfile.TemporaryDirectory(prefix="looking-glass-kernel-") as temporary,
          ThreadPoolExecutor(max_workers=4) as pool):
        # Every check has its own source, kernel tree and stand-in, so they can overlap.
        running = []
        for number, (check, arguments) in enumerate(checks):
            base = Path(temporary) / str(number)
            base.mkdir()
            running.append(pool.submit(lambda check, base, arguments: check(Bench(base), *arguments),
                                       check, base, arguments))
        try:
            for result in running:
                result.result()
        finally:
            pool.shutdown(cancel_futures=True)
    print("Looking Glass kernel change contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
