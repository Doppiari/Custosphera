#!/usr/bin/env python3
"""The hardware report says which CPU threads share a core.

How a kernel numbers the threads of a core is its own and the firmware's
matter: six cores may be 0,6 1,7 ... or 0,1 2,3 ... A CPU plan for a computer
nobody has measured must come from what its kernel says. hardware_probe
therefore records the lists the kernel gives in
/sys/devices/system/cpu/cpu*/topology/thread_siblings_list, one line after
cpu_threads. tools/cpu_cores.py reads them with the reader hyperlabctl
already has, and answers only when every thread has its list, appears once
and the threads are as many as the role counted. Anything else is recorded
as null and said: the role never guesses the lists and never fails for them.

This contract runs the tool on fixture trees, executes the role's own three
tasks and the report's own text under Ansible on those trees, in a normal
run and in check mode, and reads the role. Nothing is read from this
computer except its own lists, as an ordinary account, and nothing is
written outside a temporary directory.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import site
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import guest_memory  # noqa: E402
from guest_plan import PlanError, UniqueLoader  # noqa: E402

ROLE = ROOT / "roles/hardware_probe"
TOOL = ROOT / "tools/cpu_cores.py"
PROFILES = ROOT / "group_vars/all/hardware.yml"

READ_NAME = "Read which CPU threads share a core"
KEEP_NAME = "Keep the CPU cores only as the tool answered them"
SAY_NAME = "Say that the CPU cores could not be read"
REPORT_NAME = "Record the selected host profile without serial numbers"
PUBLISH_NAME = "Publish the validated host facts"
GUARD_NAME = "Verify isolated CPU cores fixture dependencies"
CORE_NAMES = (READ_NAME, KEEP_NAME, SAY_NAME)
READ_ARGV = ["{{ hardware_probe_python_bin }}", "{{ hardware_probe_cpu_cores_tool }}",
             "--root", "{{ hardware_probe_cpu_topology_root }}",
             "--threads", "{{ hardware_probe_cpu_threads }}"]
REPORT_KEYS = ["host_profile", "label", "vfio_ids", "gpu_passthrough", "vfio_devices", "gpu_pci",
               "gpu_audio_pci", "cpu_threads", "cpu_cores", "detected_pci_ids"]
NULL_ANSWER = '{"cpu_cores": null}\n'

# The first laptop, as its preflight read it; the addresses are the public
# example ones of a GPU and its audio function behind one root port.
PROFILE = "nitro-3060"
VFIO_DEVICES = [{"id": "10de:2520", "pci": "0000:01:00.0"}, {"id": "10de:228e", "pci": "0000:01:00.1"}]
DETECTED = ["10de:228e", "10de:2520", "8086:1901", "8086:9bc4"]

CALLBACK = '''from ansible.plugins.callback import CallbackBase
import json


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "stdout"
    CALLBACK_NAME = "cores_contract"

    def __init__(self):
        super().__init__()
        self.events = []

    def record(self, result, status):
        self.events.append({"task": result._task.get_name(), "status": status,
                            "host": result._host.get_name(), "result": result._result})

    def v2_runner_on_ok(self, result):
        self.record(result, "ok")

    def v2_runner_on_failed(self, result, ignore_errors=False):
        self.record(result, "failed")

    def v2_runner_on_skipped(self, result):
        self.record(result, "skipped")

    def v2_runner_on_unreachable(self, result):
        self.record(result, "unreachable")

    def v2_playbook_on_stats(self, stats):
        print(json.dumps({"events": self.events,
                          "stats": {host: stats.summarize(host) for host in stats.processed}}))
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"host CPU cores contract: {message}")


# --- fixture trees -----------------------------------------------------------

def tree(parent: Path, lists: dict[int, str | None]) -> Path:
    """A /sys with one cpuN directory for each key; None leaves the file out."""
    root = Path(tempfile.mkdtemp(prefix="tree-", dir=parent))
    base = root / "sys/devices/system/cpu"
    base.mkdir(parents=True)
    # What the real directory also holds, and no thread is.
    for other in ("cpufreq", "cpuidle"):
        (base / other).mkdir()
    (base / "online").write_text("0-%d\n" % max(len(lists) - 1, 0), encoding="utf-8")
    for number, text in lists.items():
        topology = base / f"cpu{number}/topology"
        topology.mkdir(parents=True)
        if text is not None:
            (topology / "thread_siblings_list").write_text(text + "\n", encoding="utf-8")
    return root


def offset(cores: int) -> dict[int, str]:
    """Cores paired n, n + cores: what the first laptop's kernel answers."""
    return {thread: f"{thread % cores},{thread % cores + cores}" for thread in range(2 * cores)}


def adjacent(cores: int) -> dict[int, str]:
    """Cores paired 2n, 2n + 1, which the kernel writes as a range."""
    return {thread: f"{thread - thread % 2}-{thread - thread % 2 + 1}" for thread in range(2 * cores)}


def single(cores: int) -> dict[int, str]:
    return {thread: str(thread) for thread in range(cores)}


def changed(lists: dict[int, str], **replaced: str | None) -> dict[int, str | None]:
    return {**lists, **{int(key.removeprefix("cpu")): value for key, value in replaced.items()}}


# name -> (lists, the threads the role counted, the recorded cores)
READABLE: dict[str, tuple[dict[int, str], int, list[list[int]]]] = {
    "four cores paired n, n+4": (offset(4), 8, [[0, 4], [1, 5], [2, 6], [3, 7]]),
    "six cores paired n, n+6": (offset(6), 12, [[0, 6], [1, 7], [2, 8], [3, 9], [4, 10], [5, 11]]),
    "six cores paired 2n, 2n+1": (adjacent(6), 12, [[0, 1], [2, 3], [4, 5], [6, 7], [8, 9], [10, 11]]),
    "two cores with one thread each": (single(2), 2, [[0], [1]]),
}
# name -> (lists, the threads the role counted, what the reason must name)
UNREADABLE: dict[str, tuple[dict[int, str | None], int, str]] = {
    "a thread without its file": (changed(offset(4), cpu3=None), 8, "thread 3 has no"),
    # Kept alone, the first list each thread is in would give four whole pairs.
    "a thread in two lists": (changed(offset(4), cpu5="1,4-5"), 8, "is in two lists"),
    "a list that is not numbers": (changed(offset(4), cpu2="2,x"), 8, "cannot be read as numbers"),
    "fewer threads than the role counted": (offset(4), 12, "not the 12"),
    "more threads than the role counted": (offset(6), 8, "not the 8"),
    "a thread with an empty file": (changed(offset(4), cpu6=""), 8, "thread 6 has no"),
    "a list with no thread in it": (changed(offset(4), cpu0="4-0"), 8, "names no thread"),
    "a list that names a thread the kernel does not": (changed(single(2), cpu0="0,9"), 3, "does not list"),
    "no thread at all": ({}, 8, "no CPU thread"),
}


# --- the tool ---------------------------------------------------------------

def run_tool(root: Path, threads: Any, tool: Path = TOOL,
             environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(tool), "--root", str(root), "--threads", str(threads)],
                          capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
                          env=environment)


def check_answer(context: str, result: subprocess.CompletedProcess[str],
                 expected: list[list[int]] | None, reason: str = "") -> None:
    details = f"rc={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
    require("Traceback (most recent call last):" not in result.stderr,
            f"{context}: the tool crashed instead of answering: {details}")
    require(result.returncode == 0, f"{context}: the tool did not answer with exit 0: {details}")
    if expected is None:
        require(result.stdout == NULL_ANSWER, f"{context}: the answer is not null: {details}")
        prefix = "cpu_cores: "
        require(result.stderr.startswith(prefix) and result.stderr.count("\n") == 1
                and reason in result.stderr,
                f"{context}: the tool does not say in one line that names {reason!r} why: {details}")
    else:
        require(result.stdout == json.dumps({"cpu_cores": expected}) + "\n",
                f"{context}: the recorded lists are not exactly {expected}: {details}")
        require(result.stderr == "", f"{context}: the tool answered and complained: {details}")


def check_tool(workspace: Path) -> None:
    for name, (lists, threads, expected) in READABLE.items():
        check_answer(name, run_tool(tree(workspace, lists), threads), expected)
    for name, (lists, threads, reason) in UNREADABLE.items():
        check_answer(name, run_tool(tree(workspace, lists), threads), None, reason)
    check_answer("a root without /sys", run_tool(workspace / "absent", 8), None, "cannot be listed")

    # The order of the directory is not the order of the answer.
    lists, threads, expected = READABLE["six cores paired n, n+6"]
    shuffled = dict(sorted(lists.items(), key=lambda item: (item[0] * 7) % 12))
    check_answer("six cores written in another order", run_tool(tree(workspace, shuffled), threads), expected)

    # A count the tool cannot compare is a usage error, never an answer.
    for threads in ("eight", "0", "-8", ""):
        result = run_tool(tree(workspace, offset(4)), threads)
        require(result.returncode == 2 and result.stdout == "",
                f"--threads {threads!r} was answered: rc={result.returncode} stdout={result.stdout!r}")

    # Root may run the tool from a checkout that belongs to somebody else:
    # it needs the reader and nothing more, and leaves no compiled copy of it.
    checkout = workspace / "checkout-read-by-another-account"
    package = checkout / "tools/hyperlabctl/hyperlabctl"
    package.mkdir(parents=True)
    shutil.copy(TOOL, checkout / "tools/cpu_cores.py")
    for name in ("__init__.py", "hardware.py"):
        shutil.copy(ROOT / "tools/hyperlabctl/hyperlabctl" / name, package / name)
    held = sorted(str(path.relative_to(checkout)) for path in checkout.rglob("*"))
    lists, threads, expected = READABLE["four cores paired n, n+4"]
    check_answer("a checkout that holds only the tool and its reader",
                 run_tool(tree(workspace, lists), threads, tool=checkout / "tools/cpu_cores.py",
                          environment={"PATH": os.environ.get("PATH", os.defpath)}), expected)
    left = sorted(str(path.relative_to(checkout)) for path in checkout.rglob("*"))
    require(left == held, f"the tool left files in the checkout it ran from: {sorted(set(left) - set(held))}")

    # This computer's own lists, as whoever runs the contract: an answer of
    # one of the two shapes, without privilege and without a crash.
    counted = os.cpu_count() or 1
    result = run_tool(Path("/"), counted)
    require(result.returncode == 0 and "Traceback" not in result.stderr,
            f"the tool cannot read this computer's lists: rc={result.returncode} stderr={result.stderr!r}")
    answer = json.loads(result.stdout)
    require(set(answer) == {"cpu_cores"}, f"this computer's answer has other keys: {answer!r}")
    if answer["cpu_cores"] is not None:
        threads_named = [thread for core in answer["cpu_cores"] for thread in core]
        require(len(threads_named) == len(set(threads_named)) == counted,
                f"this computer's answer is not {counted} threads, each once: {answer!r}")


# --- the role's tasks -------------------------------------------------------

def module_args(task: dict[str, Any]) -> dict[str, Any]:
    for key, value in task.items():
        if key.startswith("ansible.builtin.") and isinstance(value, dict):
            return value
    return {}


def source_yaml(path: Path) -> Any:
    """Refuse a redirected input and a repeated key before anything is selected."""
    current = ROOT
    for part in path.relative_to(ROOT).parts:
        current /= part
        require(not current.is_symlink(), f"redirected source: {current}")
    require(path.is_file(), f"missing source: {path}")

    class Unique(yaml.SafeLoader):
        def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
            self.flatten_mapping(node)
            pairs = self.construct_pairs(node, deep=deep)
            keys = [key for key, _ in pairs]
            require(len(keys) == len(set(keys)), f"duplicate YAML keys in {path}")
            return dict(pairs)

    return yaml.load(path.read_text(encoding="utf-8"), Loader=Unique)  # noqa: S506 - a SafeLoader subclass


def role_tasks() -> list[dict[str, Any]]:
    tasks = source_yaml(ROLE / "tasks/main.yml")
    require(isinstance(tasks, list) and all(isinstance(task, dict) for task in tasks),
            "hardware_probe tasks are not a list of task objects")
    return tasks


def one(tasks: list[dict[str, Any]], name: str) -> dict[str, Any]:
    found = [task for task in tasks if task.get("name") == name]
    require(len(found) == 1, f"hardware_probe does not have exactly one task named {name!r}")
    return found[0]


def check_role() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The three tasks and the report task, fit to run alone on a fixture."""
    tasks = role_tasks()
    names = [task.get("name") for task in tasks]
    read, keep, say = (one(tasks, name) for name in CORE_NAMES)
    report, publish = one(tasks, REPORT_NAME), one(tasks, PUBLISH_NAME)
    positions = [names.index(name) for name in (PUBLISH_NAME, *CORE_NAMES, REPORT_NAME)]
    require(positions == list(range(positions[0], positions[0] + 5)),
            "the cores are not read after the threads are counted and just before the report is written")

    # Only this command may run from the selection: one reader, no shell,
    # no privilege asked for, no handler, no loop.
    require(set(read) == {"name", "ansible.builtin.command", "register", "changed_when", "failed_when",
                          "check_mode"}, f"the reading task carries more than a read needs: {sorted(read)}")
    require(module_args(read) == {"argv": READ_ARGV},
            f"the reading task does not run the tool on the counted threads: {module_args(read)!r}")
    require(read.get("check_mode") is False,
            "the reading task does not run in check mode, so a preview records no cores")
    require(read.get("changed_when") is False, "the reading task only reads but may report a change")
    require(read.get("failed_when") is False, "a reading that fails would stop the apply")
    require(module_args(publish).get("hardware_probe_cpu_threads") == "{{ ansible_facts['processor_vcpus'] | int }}",
            "the threads the tool compares with are not the ones the report records")

    require(set(keep) == {"name", "ansible.builtin.set_fact", "vars"}
            and set(module_args(keep)) == {"hardware_probe_cpu_cores"},
            f"the keeping task does more than keep the cores: {keep!r}")
    require(set(keep["vars"]) == {"hardware_probe_cpu_cores_answer"},
            f"the keeping task takes other inputs: {sorted(keep['vars'])}")
    expression = " ".join(str(module_args(keep)["hardware_probe_cpu_cores"]).split())
    register = read["register"]
    require(expression == "{{ (%s.stdout | from_json).cpu_cores if %s.rc | default(1) == 0 and "
            "%s.stdout | default('') is match(hardware_probe_cpu_cores_answer) else none }}"
            % (register, register, register),
            f"the cores kept are not the tool's answer, or are kept whatever its shape: {expression}")

    require(set(say) == {"name", "when", "ansible.builtin.debug"} and set(module_args(say)) == {"msg"},
            f"the saying task does more than say: {say!r}")
    require(say["when"] == "hardware_probe_cpu_cores is none",
            f"the run does not say it exactly when no cores are recorded: {say['when']!r}")

    content = module_args(report).get("content")
    require(isinstance(content, str), "the report is not written from the task's own text")
    lines = content.splitlines()
    wanted = "cpu_cores: {{ hardware_probe_cpu_cores | to_json }}"
    require(lines.count(wanted) == 1 and sum(line.startswith("cpu_cores:") for line in lines) == 1,
            "the report does not have exactly one cpu_cores line, written from the kept cores")
    require(lines[lines.index(wanted) - 1] == "cpu_threads: {{ hardware_probe_cpu_threads }}",
            "the cpu_cores line does not follow cpu_threads")
    require([line.split(":", 1)[0] for line in lines] == REPORT_KEYS,
            f"the report's keys changed: {[line.split(':', 1)[0] for line in lines]}")
    require(module_args(report).get("dest") == "{{ hardware_probe_host_profile_report_path }}",
            "the report is not written where the role's variable says")

    defaults = source_yaml(ROLE / "defaults/main.yml")
    require(defaults.get("hardware_probe_cpu_cores_tool")
            == "{{ (hardware_probe_repository_root, 'tools/cpu_cores.py') | path_join }}"
            and defaults.get("hardware_probe_repository_root") == "{{ playbook_dir | dirname }}",
            "hardware_probe does not run this repository's tools/cpu_cores.py")
    require(defaults.get("hardware_probe_python_bin") == "/usr/bin/python",
            "hardware_probe does not name python by its absolute path")
    require(defaults.get("hardware_probe_cpu_topology_root") == "/",
            "hardware_probe does not read this computer's own lists")
    require(TOOL.is_file() and not TOOL.is_symlink() and not TOOL.parent.is_symlink(),
            "missing or redirected tool")

    # An ordinary account cannot give a file to root: the fixture writes the
    # task's own text to the task's own destination, and leaves the owner.
    writer = {"name": REPORT_NAME, "ansible.builtin.copy": {
        "content": content, "dest": module_args(report)["dest"], "mode": module_args(report)["mode"]}}
    return [read, keep, say], writer


def child_environment(workspace: Path, configuration: Path) -> dict[str, str]:
    """No inherited Ansible configuration, inventory, callbacks or user state.

    HOME is private, but Python derives its user site from HOME: the
    parent's user base must follow, or an ansible installed with
    pip --user cannot be imported by the child.
    """
    return {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(workspace),
            "TMPDIR": str(workspace), "PYTHONUSERBASE": site.getuserbase(),
            "ANSIBLE_HOME": str(workspace / "ansible"),
            "ANSIBLE_CONFIG": str(configuration), "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_LOCAL_TEMP": str(workspace / "local"),
            "ANSIBLE_REMOTE_TEMP": str(workspace / "remote"), "PYTHONDONTWRITEBYTECODE": "1"}


class Host:
    """One fake host: its tree, its count, its checkout, and what it must record."""

    def __init__(self, context: str, root: Path, threads: int, expected: list[list[int]] | None,
                 reason: str = "", checkout: Path = ROOT, python: str = sys.executable) -> None:
        self.context, self.root, self.threads = context, root, threads
        self.expected, self.reason, self.checkout, self.python = expected, reason, checkout, python


class Lab:
    """The role's tasks run on every fake host by one ansible-playbook.

    Each host is an inventory name reached with the local connection. The
    role's defaults are the inventory's group variables, so that a host's
    own tree, count, checkout and report path take their place the way an
    operator's variables would.
    """

    def __init__(self, workspace: Path, tasks: list[dict[str, Any]], writer: dict[str, Any],
                 hosts: list[Host]) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="lab-", dir=workspace))
        self.hosts = {"host-%02d" % number: host for number, host in enumerate(hosts)}
        callbacks = self.directory / "callbacks"
        callbacks.mkdir()
        (callbacks / "cores_contract.py").write_text(CALLBACK, encoding="utf-8")
        self.configuration = self.directory / "ansible.cfg"
        self.configuration.write_text(f"[defaults]\nstdout_callback = cores_contract\n"
                                      f"callback_plugins = {callbacks}\nretry_files_enabled = False\n"
                                      f"forks = {min(len(hosts), 8)}\n", encoding="utf-8")
        shared = {
            **source_yaml(ROLE / "defaults/main.yml"),
            "ansible_connection": "local", "ansible_python_interpreter": sys.executable,
            "hardware_probe_selected_host_profile": PROFILE, "hardware_probe_gpu_passthrough": True,
            "hardware_probe_vfio_devices": VFIO_DEVICES, "hardware_probe_gpu_pci": VFIO_DEVICES[0]["pci"],
            "hardware_probe_gpu_audio_pci": VFIO_DEVICES[1]["pci"], "hardware_probe_detected_ids": DETECTED,
        }
        inventory: dict[str, Any] = {}
        for name, host in self.hosts.items():
            own = {"hardware_probe_repository_root": str(host.checkout),
                   "hardware_probe_python_bin": host.python,
                   "hardware_probe_cpu_topology_root": str(host.root),
                   "hardware_probe_host_profile_report_path": str(self.report(name))}
            # What the tasks must see on this host: checked under Ansible
            # before the command can run, even if the inventory breaks.
            effective = {**own, "hardware_probe_cpu_cores_tool": str(host.checkout / "tools/cpu_cores.py")}
            inventory[name] = {**own, "hardware_probe_cpu_threads": host.threads, "fixture_effective": effective}
        self.inventory = self.directory / "inventory.yml"
        self.inventory.write_text(yaml.safe_dump({"all": {"vars": shared, "hosts": inventory}}), encoding="utf-8")
        guard = {"name": GUARD_NAME, "ansible.builtin.assert": {"that": [
            f"{key} == fixture_effective.{key}" for key in (
                "hardware_probe_repository_root", "hardware_probe_python_bin",
                "hardware_probe_cpu_topology_root", "hardware_probe_host_profile_report_path",
                "hardware_probe_cpu_cores_tool")]}}
        play = [{"name": "Record the CPU cores of fixture trees", "hosts": "all", "connection": "local",
                 "gather_facts": False, "become": False, "vars_files": [str(PROFILES)],
                 "pre_tasks": [guard], "tasks": [*tasks, writer]}]
        self.play = self.directory / "record.yml"
        self.play.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")

    def report(self, name: str) -> Path:
        return self.directory / f"{name}-hardware-profile.yml"

    def run(self, check: bool) -> dict[str, tuple[list[dict[str, Any]], dict[str, Any]]]:
        """Every host's events after the guard, and its recap."""
        executable = shutil.which("ansible-playbook")
        require(executable is not None, "ansible-playbook is required to run the role's tasks")
        argv = [executable, "-i", str(self.inventory), str(self.play)]
        if check:
            argv.append("--check")
        environment = child_environment(self.directory, self.configuration)
        with subprocess.Popen(argv, cwd=self.directory, env=environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              start_new_session=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=180)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                stdout, stderr = process.communicate()
                require(False, f"ansible-playbook timed out: {stdout}\n{stderr}")
        try:
            report = json.loads(stdout)
        except json.JSONDecodeError:
            require(False, f"ansible-playbook produced no JSON report: rc={process.returncode}\n{stdout}\n{stderr}")
        recorded = report.get("events", [])
        require({event.get("host") for event in recorded} == set(self.hosts)
                and set(report.get("stats", {})) == set(self.hosts),
                "the run did not reach exactly the fixture's hosts")
        results = {}
        for name, host in self.hosts.items():
            events = [event for event in recorded if event["host"] == name]
            require(events[0].get("task") == GUARD_NAME and events[0].get("status") == "ok",
                    f"{host.context}: the fixture's own paths were not the effective ones: {events[0]!r}")
            results[name] = (events[1:], report["stats"][name])
        return results


def read_report(context: str, path: Path, threads: int, expected: list[list[int]] | None) -> bytes:
    """The report: complete, each key once, the cores on the line after the threads."""
    require(path.is_file() and not path.is_symlink(), f"{context}: no report was written")
    data = path.read_bytes()
    text = data.decode("utf-8")
    try:
        report = yaml.load(text, Loader=UniqueLoader)  # noqa: S506 - a SafeLoader subclass
    except (PlanError, yaml.YAMLError) as exc:
        require(False, f"{context}: the report is not YAML that says each key once ({exc}): {text!r}")
    require(isinstance(report, dict), f"{context}: the report is not a mapping: {text!r}")
    profile = yaml.safe_load(PROFILES.read_text(encoding="utf-8"))["host_profiles"][PROFILE]
    require(list(report) == REPORT_KEYS, f"{context}: the report's keys are {list(report)}")
    wanted = {"host_profile": PROFILE, "label": profile["label"], "vfio_ids": profile["vfio_ids"],
              "gpu_passthrough": True, "vfio_devices": VFIO_DEVICES, "gpu_pci": VFIO_DEVICES[0]["pci"],
              "gpu_audio_pci": VFIO_DEVICES[1]["pci"], "cpu_threads": threads, "cpu_cores": expected,
              "detected_pci_ids": DETECTED}
    require(report == wanted, f"{context}: the report is {report!r}, not {wanted!r}")
    line = "cpu_cores: " + json.dumps(expected)
    lines = text.splitlines()
    require(lines.count(line) == 1 and lines[lines.index(line) - 1] == f"cpu_threads: {threads}",
            f"{context}: the report has no line {line!r} after cpu_threads: {lines!r}")

    # The memory planner selects the host profile from this file: the same
    # one with the new line as without it.
    before = path.with_name("without-the-line.yml")
    before.write_text("".join(kept + "\n" for kept in lines if kept != line), encoding="utf-8")
    require(guest_memory.host_profile_report(str(path)) == guest_memory.host_profile_report(str(before))
            == {"host_profile": PROFILE},
            f"{context}: the memory planner reads another host profile from the report with the new line")
    before.unlink()
    return data


def check_hosts(lab: Lab) -> None:
    """First apply, second apply, preview: the same cores, said when missing."""
    recorded: dict[str, bytes] = {}
    for run, check in (("first apply", False), ("second apply", False), ("preview", True)):
        for name, (events, recap) in lab.run(check=check).items():
            host = lab.hosts[name]
            where = f"{host.context}, {run}"
            said = "ok" if host.expected is None else "skipped"
            outcomes = [(event.get("task"), event.get("status")) for event in events]
            require(outcomes == [(READ_NAME, "ok"), (KEEP_NAME, "ok"), (SAY_NAME, said), (REPORT_NAME, "ok")],
                    f"{where}: the tasks ran as {outcomes!r}; the last result is {events[-1].get('result')!r}")
            read, keep, say, write = (event["result"] for event in events)
            require(read.get("changed") is False, f"{where}: reading the lists counts as a change")
            facts = keep.get("ansible_facts", {})
            require("hardware_probe_cpu_cores" in facts and facts["hardware_probe_cpu_cores"] == host.expected,
                    f"{where}: the cores kept are {facts.get('hardware_probe_cpu_cores')!r}, not {host.expected!r}")
            if host.expected is None:
                message = say.get("msg", "")
                require(isinstance(message, str) and "cpu_cores: null" in message and host.reason in message,
                        f"{where}: the run does not say that the cores could not be read, and why: {message!r}")
            first = run == "first apply"
            require(write.get("changed") is first and recap.get("changed") == int(first),
                    f"{where}: the report {'was not written' if first else 'changed again'}: {recap!r}")
            for key in ("failures", "unreachable", "rescued", "ignored"):
                require(recap.get(key) == 0, f"{where}: recap {key} is {recap.get(key)!r}")
            data = read_report(where, lab.report(name), host.threads, host.expected)
            require(recorded.setdefault(name, data) == data, f"{where}: the same tree gave other bytes")
    for host in lab.hosts.values():
        print(f"{host.context}: cpu_cores: {json.dumps(host.expected)}, written once, the same in check mode")


# What a tool that is not this repository's might print: none of it is kept.
STRANGE_ANSWERS = (
    ("a text instead of lists", 'print(\'{"cpu_cores": "0,4 1,5 2,6 3,7"}\')'),
    ("a list of texts", 'print(\'{"cpu_cores": [["0", "4"], ["1", "5"]]}\')'),
    ("an empty list", 'print(\'{"cpu_cores": []}\')'),
    ("a core without threads", 'print(\'{"cpu_cores": [[], [0, 4]]}\')'),
    ("lists outside the document", "print('[[0, 4], [1, 5], [2, 6], [3, 7]]')"),
    ("a second key", 'print(\'{"cpu_cores": [[0, 4]], "cpu_cores_guessed": true}\')'),
    ("lists with an exit status",
     'print(\'{"cpu_cores": [[0, 4], [1, 5], [2, 6], [3, 7]]}\'); raise SystemExit(3)'),
    ("nothing", "pass"),
)


def check_runtime(workspace: Path) -> None:
    tasks, writer = check_role()
    hosts = [Host(name, tree(workspace, lists), threads, expected)
             for name, (lists, threads, expected) in READABLE.items()]
    hosts += [Host(name, tree(workspace, lists), threads, None, reason)
              for name, (lists, threads, reason) in UNREADABLE.items()]

    # The role does not fail for the lists, and does not record what it did
    # not get from the tool in the one shape it knows.
    lists, threads, _ = READABLE["four cores paired n, n+4"]
    empty = workspace / "checkout-without-the-tool"
    (empty / "tools").mkdir(parents=True)
    hosts.append(Host("a checkout without the tool", tree(workspace, lists), threads, None, checkout=empty))
    hosts.append(Host("a host without that python", tree(workspace, lists), threads, None,
                      python=str(workspace / "no-python")))
    for label, body in STRANGE_ANSWERS:
        checkout = Path(tempfile.mkdtemp(prefix="checkout-", dir=workspace))
        (checkout / "tools").mkdir()
        (checkout / "tools/cpu_cores.py").write_text(body + "\n", encoding="utf-8")
        hosts.append(Host(f"a tool that answers {label}", tree(workspace, lists), threads, None,
                          checkout=checkout))
    check_hosts(Lab(workspace, tasks, writer, hosts))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="cpu-cores-contract-") as temporary:
        workspace = Path(temporary)
        check_tool(workspace)
        check_runtime(workspace)
    print("host CPU cores contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
