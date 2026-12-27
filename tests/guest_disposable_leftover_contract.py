#!/usr/bin/env python3
"""A stopped disposable Machine leaves nothing behind, and the host checks it (ADR 0018).

libvirt keeps the writes of a running disposable Machine in
`<name>.qcow2.TRANSIENT-<name>`, beside the Machine's disk, and deletes that
file when it sees the Machine stop. The firmware's variables are a second file
of the Machine. The role's own start, shutdown, stop and power cycle tasks run
here under Ansible, on plans the planner built in a temporary store, against a
libvirt stand-in that creates and removes that file.

  1. a disposable Machine with UEFI starts with `--reset-nvram`, once; a
     permanent Machine and a disposable one without UEFI never do;
  2. after a shutdown or a forced stop the role looks for the file for ten
     seconds: when it goes within them the operation says that everything
     written is gone, when it stays the operation fails, names the Machine and
     the file, and leaves the file as it is;
  3. the file of another Machine whose name begins the same way is not counted;
  4. a start that finds the file while the Machine is off is refused before
     the capacity gate, a definition or a launch;
  5. a permanent Machine gets neither the look nor the sentence.
"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "roles/guest/tasks"
LOOK = "disposable-leftover.yml"
OPERATIONS = ("start", "shutdown", "stop", "power-cycle")
WINDOW = "guest_disposable_leftover_seconds"
REPORT = "guest_disposable_leftover_stopped"
SENTENCE = "Everything written in %s since its start is gone."
SECTIONS = ("block", "rescue", "always")

sys.path.insert(0, str(ROOT / "tests"))

import guest_contract  # noqa: E402

LIBVIRT = '''#!{python} -I
"""A libvirt stand-in for one Machine: its power state and its temporary overlay.

A start writes <disk>.TRANSIENT-<name>, as libvirt does for a <transient/>
disk. A stop removes it at once, some seconds after the role first asked its
Python for anything, or never. Every argv is logged.
"""
import json
import subprocess
import sys
from pathlib import Path

LATER = """
import sys, time
from pathlib import Path
overlay, asked, seconds = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
deadline = time.monotonic() + 300
while not asked.exists():
    if not asked.parent.exists() or time.monotonic() > deadline:
        sys.exit(0)
    time.sleep(0.05)
time.sleep(seconds)
overlay.unlink(missing_ok=True)
"""

here = Path(__file__).resolve().parent
argv = sys.argv[1:]
with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(argv) + "\\n")
machine = json.loads((here / "machine.json").read_text(encoding="utf-8"))
state = here / "state"
overlay = Path(machine["overlay"])
if argv[-1] != machine["name"]:
    sys.exit("error: failed to get domain '" + argv[-1] + "'")
if argv[0] == "domstate":
    print(state.read_text(encoding="utf-8"))
elif argv[0] == "start":
    if state.read_text(encoding="utf-8") != "shut off":
        sys.exit("error: Domain is already active")
    if machine["transient"]:
        overlay.write_text("written by the new boot\\n", encoding="utf-8")
    state.write_text("running", encoding="utf-8")
elif argv[0] in ("shutdown", "destroy"):
    state.write_text("shut off", encoding="utf-8")
    if not machine["transient"] or machine["removal"] is None:
        pass
    elif machine["removal"] == 0:
        overlay.unlink(missing_ok=True)
    else:
        subprocess.Popen(
            [sys.executable, "-I", "-c", LATER, str(overlay), str(here / "python-asked"),
             str(machine["removal"])],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
else:
    sys.exit("error: unexpected call " + argv[0])
'''

# The role's Python: it records that it was asked, then is the real one.
PYTHON = '''#!{python} -I
import os
import sys
from pathlib import Path

(Path(__file__).resolve().parent / "python-asked").touch()
os.execv({python!r}, [{python!r}, *sys.argv[1:]])
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


@dataclass(frozen=True)
class Case:
    """One operation on one Machine, named like the case."""

    operation: str
    state: str
    lifecycle: str = "disposable"
    uefi: bool = True
    # Seconds libvirt takes to remove the overlay after a stop; None is never.
    removal: float | None = 0
    # A file with libvirt's temporary name beside the disk of a Machine that is off.
    left: bool = False
    # The overlay of a running Machine with this name, in the same folder.
    neighbour: str = ""
    # A shorter look than the role's own, for the cases where the file stays.
    window: int | None = None
    check: bool = False


@dataclass
class Outcome:
    name: str
    overlay: Path
    disk: Path
    calls: list[list[str]]
    passed: bool
    failure: str | None
    said: bool
    looked: bool
    sized: bool
    locks: list[str]
    neighbour: Path | None = None

    def verbs(self) -> list[str]:
        return [argv[0] for argv in self.calls]

    def starts(self) -> list[list[str]]:
        return [argv for argv in self.calls if argv[0] == "start"]

    def left(self) -> str | None:
        return self.overlay.read_text(encoding="utf-8") if self.overlay.exists() else None


CASES: dict[str, Case] = {
    # Contract 1: which start resets the firmware's variables.
    "uefi-start": Case("start", "shut off"),
    "bios-start": Case("start", "shut off", uefi=False),
    "kept-start": Case("start", "shut off", lifecycle="permanent", left=True),
    "uefi-cycle": Case("power-cycle", "running"),
    "kept-cycle": Case("power-cycle", "running", lifecycle="permanent"),
    "uefi-dry": Case("start", "shut off", check=True),
    # Contract 2: the look after a stop.
    "shut-slow": Case("shutdown", "running", removal=3),
    "stop-slow": Case("stop", "running", removal=3),
    "shut-stays": Case("shutdown", "running", removal=None, window=1),
    "stop-stays": Case("stop", "running", removal=None, window=1),
    "shut-off-clean": Case("shutdown", "shut off"),
    "stop-off-clean": Case("stop", "shut off"),
    "shut-off-left": Case("shutdown", "shut off", left=True, window=1),
    "stop-off-left": Case("stop", "shut off", left=True, window=1),
    "shut-dry": Case("shutdown", "running", check=True),
    "stop-dry": Case("stop", "running", check=True),
    "shut-off-dry-left": Case("shutdown", "shut off", left=True, window=1, check=True),
    # Contract 3: a name that begins the same way.
    "web": Case("shutdown", "running", neighbour="web-2"),
    "app": Case("start", "shut off", neighbour="app-2"),
    # Contract 4: the look before a start.
    "start-left": Case("start", "shut off", left=True, window=1),
    "start-dry-left": Case("start", "shut off", left=True, window=1, check=True),
    "cycle-stays": Case("power-cycle", "running", removal=None, window=1),
    "cycle-slow": Case("power-cycle", "running", removal=3),
    # Contract 5: a permanent Machine, with a file of that name beside its disk.
    "kept-shut": Case("shutdown", "running", lifecycle="permanent", left=True),
    "kept-stop": Case("stop", "running", lifecycle="permanent", left=True),
    "kept-off": Case("shutdown", "shut off", lifecycle="permanent", left=True),
}


def walk(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for task in tasks:
        found.append(task)
        for section in SECTIONS:
            found.extend(walk(task.get(section) or []))
    return found


def load(name: str) -> list[dict[str, Any]]:
    return guest_contract.load_unique((TASKS / name).read_text(encoding="utf-8"))


class Bench:
    """The role's lifecycle task files beside fixture gates, and one store per case."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.tasks = root / "lifecycle"
        self.tasks.mkdir()
        self.defaults = yaml.safe_load((ROOT / "roles/guest/defaults/main.yml").read_text(encoding="utf-8"))
        for name in (*(f"{operation}.yml" for operation in OPERATIONS), LOOK):
            shutil.copy(TASKS / name, self.tasks / name)
        # Validation, capacity and inspection have their own contracts. The
        # capacity gate leaves a mark: a refused start must not reach it.
        guest_contract.write_yaml(self.tasks / "validate.yml", [{  # type: ignore[arg-type]
            "name": "Use the validated fixture domain", "ansible.builtin.debug": {"msg": "valid"}}])
        guest_contract.write_yaml(self.tasks / "memory.yml", [  # type: ignore[arg-type]
            {"name": "Mark the capacity gate", "check_mode": False, "ansible.builtin.copy": {
                "content": "sized", "dest": "{{ fixture_out }}/sized", "mode": "0600"}},
            {"name": "Use the fixture capacity",
             "ansible.builtin.set_fact": {"guest_resolved_memory_mb": 2048}}])
        guest_contract.write_yaml(self.tasks / "inspect.yml", [{  # type: ignore[arg-type]
            "name": "Observe the stopped fixture",
            "ansible.builtin.set_fact": {"guest_domain_state": "shut off"}}])

    def prepare(self, label: str, case: Case) -> tuple[dict[str, Any], Outcome]:
        """The store, the stand-ins and the variables of one case."""
        out = self.root / label
        repository = out / "repository"
        repository.mkdir(parents=True)
        run = out / "run"
        run.mkdir(mode=0o755)
        fixture, store = guest_contract.standard_fixture(repository)
        spec = fixture.with_name(f"{label}.yml")
        guest_contract.write_yaml(spec, {**yaml.safe_load(fixture.read_text(encoding="utf-8")),
                                         "name": label, "lifecycle": case.lifecycle})
        # The agent's proofs of a new boot have their own contract.
        plan = {**guest_contract.build_plan(repository, spec, store),
                "requires_uefi": case.uefi, "qemu_guest_agent": False}
        require(plan["lifecycle"] == case.lifecycle and plan["name"] == label, f"{label}: {plan}")
        for key in guest_contract.LOCK_KEYS:
            path = Path(plan[key])
            if path.is_relative_to("/run"):
                plan[key] = str(run / path.relative_to("/run"))
        disk = Path(plan["disk_path"])
        require(disk == store / case.lifecycle / f"{label}.qcow2", f"{label}: the disk is {disk}")
        disk.parent.mkdir()
        disk.write_text("lifecycle overlay\n", encoding="utf-8")
        overlay = disk.with_name(f"{disk.name}.TRANSIENT-{label}")
        if case.left or (case.state == "running" and case.lifecycle == "disposable"):
            overlay.write_text("written by the last boot\n", encoding="utf-8")
        neighbour = None
        if case.neighbour:
            neighbour = disk.with_name(f"{case.neighbour}.qcow2.TRANSIENT-{case.neighbour}")
            neighbour.with_name(f"{case.neighbour}.qcow2").write_text("lifecycle overlay\n", encoding="utf-8")
            neighbour.write_text("written by the neighbour\n", encoding="utf-8")
        stub = out / "stub"
        stub.mkdir()
        for name, source in (("virsh", LIBVIRT), ("python", PYTHON)):
            (stub / name).write_text(source.format(python=sys.executable), encoding="utf-8")
            (stub / name).chmod(0o700)
        (stub / "state").write_text(case.state, encoding="utf-8")
        (stub / "machine.json").write_text(json.dumps({
            "name": label, "overlay": str(overlay), "removal": case.removal,
            "transient": case.lifecycle == "disposable"}), encoding="utf-8")
        variables = {
            **self.defaults, "guest_shutdown_timeout_seconds": 10,
            "ansible_python_interpreter": sys.executable,
            "guest_plan": plan, "guest_domain_state": case.state,
            "guest_existing_state": {"memory_mb": 2048}, "guest_repository_root": str(ROOT),
            "guest_python_bin": str(stub / "python"), "guest_virsh_bin": str(stub / "virsh"),
            "guest_rmdir_bin": "/usr/bin/rmdir", "guest_wait_for_qga": False,
            "guest_confirm_stop": label, "guest_confirm_power_cycle": label,
            "fixture_out": str(out), "fixture_operation": case.operation,
            **({} if case.window is None else {"fixture_window": case.window}),
        }
        outcome = Outcome(name=label, overlay=overlay, disk=disk, calls=[], passed=False, failure=None,
                          said=False, looked=False, sized=False, locks=[], neighbour=neighbour)
        return variables, outcome

    def run(self, cases: dict[str, Case], *options: str) -> dict[str, Outcome]:
        """Every case is its own inventory host, so no fact of one reaches another."""
        prepared = {label: self.prepare(label, case) for label, case in cases.items()}
        inventory = self.root / "inventory.yml"
        guest_contract.write_yaml(inventory, {"all": {"hosts": {
            label: variables for label, (variables, _) in prepared.items()}}})
        record = {"check_mode": False}
        play = {
            "name": "Run one operation on each Machine", "hosts": "all", "connection": "local",
            "gather_facts": False,
            "tasks": [
                # A fact outranks the look's own value; an inventory variable does not.
                {"name": "Shorten the look", "when": "fixture_window is defined",
                 "ansible.builtin.set_fact": {WINDOW: "{{ fixture_window }}"}},
                {"name": "Run the operation",
                 "block": [
                     {"name": "Include the role's own tasks",
                      "ansible.builtin.include_tasks": str(self.tasks) + "/{{ fixture_operation }}.yml"},
                     {"name": "Record that it ended well", **record, "ansible.builtin.copy": {
                         "content": "passed", "dest": "{{ fixture_out }}/passed", "mode": "0600"}},
                 ],
                 "rescue": [{"name": "Record the refusal", **record, "ansible.builtin.copy": {
                     "content": "{{ ansible_failed_result.msg | default('no message') }}",
                     "dest": "{{ fixture_out }}/failure", "mode": "0600"}}]},
            ],
        }
        result = guest_contract.run_playbook(self.root, [play], {}, "--forks", str(len(prepared)), *options,
                                             inventory=inventory)
        require(result.returncode == 0, "the fixture playbook failed:\n" + result.stdout[-4000:] + result.stderr)
        outcomes = {}
        for label, (_, outcome) in prepared.items():
            out = self.root / label
            failure = out / "failure"
            outcome.calls = guest_contract.stub_calls(out / "stub")
            outcome.passed = (out / "passed").exists()
            outcome.failure = " ".join(failure.read_text(encoding="utf-8").split()) if failure.exists() else None
            outcome.said = SENTENCE % label in result.stdout
            outcome.looked = (out / "stub/python-asked").exists()
            outcome.sized = (out / "sized").exists()
            outcome.locks = sorted(str(path.relative_to(out / "run")) for path in (out / "run").rglob("*.lock"))
            require(outcome.passed != (outcome.failure is not None), f"{label}: neither passed nor refused")
            require(outcome.disk.read_text(encoding="utf-8") == "lifecycle overlay\n",
                    f"{label}: the Machine's own disk was touched")
            outcomes[label] = outcome
        return outcomes


def refused(outcome: Outcome, contract: int) -> None:
    """The operation failed, named the Machine and the file, and left the file alone."""
    name = outcome.name
    require(not outcome.passed, f"contract {contract}: {name}: the operation passed over {outcome.overlay.name}")
    failure = outcome.failure or ""
    require(f"{name} is shut off" in failure and str(outcome.overlay) in failure,
            f"contract {contract}: {name}: the refusal names neither the Machine nor the file: {failure}")
    require("Nothing was removed" in failure and f"guest={name}" in failure and "as root" in failure,
            f"contract {contract}: {name}: the refusal does not say what to do: {failure}")
    require(not outcome.said, f"contract {contract}: {name}: a refused operation says everything is gone")
    require(outcome.left() == "written by the last boot\n",
            f"contract {contract}: {name}: the file was touched: {outcome.left()!r}")


def clean_stop(outcome: Outcome, contract: int) -> None:
    name = outcome.name
    require(outcome.passed, f"contract {contract}: {name}: refused: {outcome.failure}")
    require(outcome.said, f"contract {contract}: {name}: a clean stop does not say that everything is gone")
    require(outcome.left() is None, f"contract {contract}: {name}: {outcome.overlay.name} is still there")


def check_reset(ran: dict[str, Outcome]) -> None:
    for label, expected in (("uefi-start", [["start", "--reset-nvram", "uefi-start"]]),
                            ("uefi-cycle", [["start", "--reset-nvram", "uefi-cycle"]]),
                            ("bios-start", [["start", "bios-start"]]),
                            ("kept-start", [["start", "kept-start"]]),
                            ("kept-cycle", [["start", "kept-cycle"]]),
                            ("uefi-dry", [])):
        outcome = ran[label]
        require(outcome.passed, f"contract 1: {label}: refused: {outcome.failure}")
        require(outcome.starts() == expected, f"contract 1: {label}: started with {outcome.starts()}")
    require(ran["uefi-cycle"].verbs()[:2] == ["destroy", "domstate"], f"contract 1: {ran['uefi-cycle'].calls}")
    power = load("power-cycle.yml")
    require(power[-1].get("ansible.builtin.include_tasks") == "start.yml",
            "contract 1: power cycle starts outside the shared path")


def check_stop(ran: dict[str, Outcome]) -> None:
    for label in ("shut-slow", "stop-slow", "shut-off-clean", "stop-off-clean"):
        clean_stop(ran[label], 2)
    for label in ("shut-stays", "stop-stays", "shut-off-left", "stop-off-left", "shut-off-dry-left"):
        refused(ran[label], 2)
    for label, verbs in (("shut-slow", ["shutdown", "domstate"]), ("stop-slow", ["destroy"]),
                         ("shut-stays", ["shutdown", "domstate"]), ("stop-stays", ["destroy"])):
        require(ran[label].verbs() == verbs, f"contract 2: {label}: {ran[label].calls}")
    for label in ("shut-off-clean", "stop-off-clean", "shut-off-left", "stop-off-left", "shut-off-dry-left"):
        require(ran[label].calls == [], f"contract 2: {label}: a Machine that was off was stopped again")
    # A dry run stops nothing: the overlay of the running Machine belongs there.
    for label in ("shut-dry", "stop-dry"):
        outcome = ran[label]
        require(outcome.passed and outcome.calls == [], f"contract 2: {label}: {outcome.failure} {outcome.calls}")
        require(not outcome.looked and not outcome.said,
                f"contract 2: {label}: a dry run looked for the overlay of a running Machine")
        require(outcome.left() == "written by the last boot\n", f"contract 2: {label}: the overlay was touched")


def check_look() -> None:
    """The look only reads, for ten seconds, and the sentence is only a stop's."""
    tasks = load(LOOK)
    modules = [sorted(key for key in task if key.startswith("ansible.")) for task in walk(tasks)]
    require(modules == [["ansible.builtin.command"], ["ansible.builtin.assert"], ["ansible.builtin.debug"]],
            f"contract 2: the look is made of {modules}")
    look, refusal, sentence = tasks
    require(look.get("vars") == {WINDOW: 10}, f"contract 2: the look lasts {look.get('vars')}")
    argv = look["ansible.builtin.command"]["argv"]
    require(argv[:2] == ["{{ guest_python_bin }}", "-c"] and argv[3:] == [
        "{{ guest_plan.disk_path | dirname }}", "{{ guest_plan.disk_path | basename }}.TRANSIENT-",
        "{{ %s }}" % WINDOW], f"contract 2: the look is given {argv[:2] + argv[3:]}")
    used = {node.attr for node in ast.walk(ast.parse(argv[2])) if isinstance(node, ast.Attribute)}
    used |= {node.id for node in ast.walk(ast.parse(argv[2])) if isinstance(node, ast.Name)}
    require(used <= {"json", "os", "sys", "time", "argv", "monotonic", "listdir", "startswith", "sleep",
                     "dumps", "path", "join", "folder", "prefix", "seconds", "deadline", "left", "entry",
                     "sorted", "float", "print"},
            f"contract 2: the look does more than list a folder: {sorted(used)}")
    require(look.get("check_mode") is False and look.get("changed_when") is False,
            "contract 2: the look is skipped in a dry run, or reports a change")
    for task in (look, refusal):
        for key in ("ignore_errors", "failed_when", "when", "no_log"):
            require(key not in task, f"contract 2: {task['name']} has {key}")
    require(refusal["ansible.builtin.assert"]["that"] == [
        "guest_disposable_leftover.stdout | from_json | length == 0"],
        f"contract 2: the refusal asks {refusal['ansible.builtin.assert']['that']}")
    require(sentence.get("when") == f"{REPORT} | default(false) | bool",
            f"contract 2: the sentence is said when {sentence.get('when')}")
    require(sentence["ansible.builtin.debug"] == {"msg": SENTENCE % "{{ guest_plan.name }}"},
            f"contract 2: the sentence is {sentence['ansible.builtin.debug']}")


def check_prefix(ran: dict[str, Outcome]) -> None:
    clean_stop(ran["web"], 3)
    app = ran["app"]
    require(app.passed and app.starts() == [["start", "--reset-nvram", "app"]],
            f"contract 3: app: the overlay of app-2 refused its start: {app.failure}")
    for label in ("web", "app"):
        neighbour = ran[label].neighbour
        require(neighbour is not None and neighbour.read_text(encoding="utf-8") == "written by the neighbour\n",
                f"contract 3: {label}: the overlay of its neighbour was touched")


def check_start(ran: dict[str, Outcome]) -> None:
    for label in ("start-left", "start-dry-left"):
        outcome = ran[label]
        refused(outcome, 4)
        require(outcome.calls == [["domstate", label]],
                f"contract 4: {label}: libvirt was asked for more than the state: {outcome.calls}")
        require(not outcome.sized, f"contract 4: {label}: the refusal came after the capacity gate")
        require(outcome.locks == [], f"contract 4: {label}: the refused start left {outcome.locks}")
    stays = ran["cycle-stays"]
    refused(stays, 4)
    require(stays.starts() == [] and not stays.sized, f"contract 4: cycle-stays: {stays.calls}")
    slow = ran["cycle-slow"]
    require(slow.passed and slow.starts() == [["start", "--reset-nvram", "cycle-slow"]],
            f"contract 4: cycle-slow: a start right after the stop did not wait for libvirt: {slow.failure}")
    require(slow.left() == "written by the new boot\n", f"contract 4: cycle-slow: {slow.left()!r}")
    for label in ("uefi-start", "uefi-cycle", "cycle-slow", "app"):
        require(not ran[label].said, f"contract 4: {label}: a start says that everything is gone")

    start = load("start.yml")
    gate = next(task for task in start
                if task.get("name") == "Gate and start the shut-off domain atomically against other starts")
    names = [task.get("name") for task in gate["block"]]
    includes = [task for task in walk(start) if task.get("ansible.builtin.include_tasks") == LOOK]
    require(len(includes) == 1 and includes[0] in gate["block"],
            f"contract 4: start.yml looks {len(includes)} times, or outside its locks")
    look = includes[0]
    require(look.get("when") == "guest_plan.lifecycle == 'disposable'" and "vars" not in look,
            f"contract 4: the look before a start runs when {look.get('when')} with {look.get('vars')}")
    order = [names.index("Refuse a domain that is no longer shut off"), names.index(look["name"]),
             names.index("Refuse a GPU that a domain outside HyperLab already defines"),
             names.index("Define the chosen GPU shape"),
             names.index("Recheck exclusive PCI and SPICE ownership under the GPU lock"),
             names.index("Recheck live memory while holding the capacity lock"),
             names.index("Reduce an automatic allocation that no longer fits"),
             names.index("Start QEMU and verify that it stayed up")]
    require(order == sorted(order), f"contract 4: the look is not between the state and the gates: {order}")


def check_permanent(ran: dict[str, Outcome]) -> None:
    for label in ("kept-shut", "kept-stop", "kept-off", "kept-start", "kept-cycle"):
        outcome = ran[label]
        require(outcome.passed, f"contract 5: {label}: a permanent Machine was refused: {outcome.failure}")
        require(not outcome.said, f"contract 5: {label}: a permanent Machine is said to have kept nothing")
    for label in ("kept-shut", "kept-stop", "kept-off"):
        outcome = ran[label]
        require(not outcome.looked, f"contract 5: {label}: the role looked beside a permanent disk")
        require(outcome.left() == "written by the last boot\n", f"contract 5: {label}: the file was touched")
    for name in ("shutdown.yml", "stop.yml"):
        tasks = load(name)
        includes = [task for task in walk(tasks) if task.get("ansible.builtin.include_tasks") == LOOK]
        require(len(includes) == 1 and includes[0] is tasks[-1],
                f"contract 5: {name} looks {len(includes)} times, or not as its last task")
        require(includes[0].get("when") == [
            "guest_plan.lifecycle == 'disposable'", "guest_domain_state == 'shut off' or not ansible_check_mode"],
            f"contract 5: {name} looks when {includes[0].get('when')}")
        require(includes[0].get("vars") == {REPORT: True}, f"contract 5: {name}: {includes[0].get('vars')}")
    others = sorted(path.name for path in TASKS.glob("*.yml")
                    if path.name not in ("start.yml", "shutdown.yml", "stop.yml")
                    and any(task.get("ansible.builtin.include_tasks") == LOOK for task in walk(load(path.name))))
    require(others == [], f"contract 5: the look also runs from {others}")


def main() -> int:
    failures: list[str] = []
    ran: dict[str, Outcome] = {}
    with tempfile.TemporaryDirectory() as td:
        try:
            for check in (False, True):
                root = Path(td) / ("dry" if check else "real")
                root.mkdir()
                ran.update(Bench(root).run(
                    {label: case for label, case in CASES.items() if case.check == check},
                    *(["--check"] if check else [])))
        except (AssertionError, OSError, yaml.YAMLError) as error:
            failures.append(f"the role's tasks did not run: {error}")
        # Every part runs, so one break shows each contract that sees it.
        parts = [check_look] if not ran or failures else [
            lambda: check_reset(ran), lambda: check_stop(ran), check_look, lambda: check_prefix(ran),
            lambda: check_start(ran), lambda: check_permanent(ran)]
        for part in parts:
            try:
                part()
            except (AssertionError, OSError, KeyError, ValueError, StopIteration, SyntaxError,
                    yaml.YAMLError) as error:
                failures.append(f"{type(error).__name__}: {error}" if not isinstance(error, AssertionError)
                                else str(error))
    if failures:
        print("GUEST DISPOSABLE LEFTOVER CONTRACT FAILED", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print(f"guest disposable leftover contract: OK ({len(ran)} operations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
