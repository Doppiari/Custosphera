#!/usr/bin/env python3
"""Reviewed CPU-isolation contract for VFIO guests on both laptops.

The first laptop has two plans written with its thread numbers, reviewed on
that computer. The second has none that anybody read there, so its profile
says `plans: by-core`: tools/vfio_plan.py then builds the plans from the
`cpu_cores` line of the hardware report, with the rule hyperlabctl proposes
plans with (ADR 0050). How a kernel numbers the threads of a core is its
own matter, six cores may be 0,6 1,7 ... or 0,1 2,3 ..., so no number is
written in the profile.

This contract runs the real planner with the argv the guest role gives it,
on reports written the way hardware_probe writes them. It holds that:

1. a GPU Machine on the second laptop gets whole cores of the report, the
   emulator the first core and disk I/O the second while one is free;
2. no core is ever split between the guest and the host, and one whole core
   always stays with the host;
3. a report without usable cores is refused with its reason, and so is a
   number of vCPUs that has no plan;
4. the first laptop answers what it answered before plans by core existed,
   byte for byte, whatever the report says of the cores;
5. the plans are the ones `hyperlabctl doctor --hardware --profile` proposes
   for the same cores.

It also holds where the rule comes from: the planner runs the bytes of its
own checkout's tools/hyperlabctl/hyperlabctl/hardware.py, one regular file
reached without a link, and never a module found by name. A rule that is
missing, redirected or has a second name is a refusal, even when another
copy could be imported. Whatever the rule answers passes the checks made on
written plans. And a GPU Machine the second laptop made before plans by core
keeps a record without pins: the guest role builds today's plan for a start
and refuses the Machine when the two differ.

Nothing is read from this computer and nothing is written outside a
temporary directory.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
PLANNER = ROOT / "tools/vfio_plan.py"
PROFILES = ROOT / "group_vars/all/hardware.yml"
HYPERLABCTL = ROOT / "tools/hyperlabctl/bin/hyperlabctl"
PROBE = ROOT / "roles/hardware_probe/filter_plugins/host_profiles.py"
RULE = "tools/hyperlabctl/hyperlabctl/hardware.py"
RECEIPT_TASK = "Verify immutable state fields against the selected plan"
REBUILD_TASK = "Rebuild the live VFIO contract for hardware-sensitive operations"
SAVED_TASK = "Load the committed VFIO contract for offline state-bound operations"
DISPATCH_BLOCK = "Execute the selected operation under the lifecycle locks"
VFIO_SPEC = "guest_plan.device_profile == 'vfio'"
OPERATIONS = re.compile(r"guest_operation in (\[[^\]]*\])")
# The operations that compare a Machine's record with a plan before they act on it.
COMPARED_WITH_TODAY = {"start", "power-cycle", "reset", "validate"}

PLAN_TASK = "Build the host-local VFIO plan without side effects"
PLAN_ARGV = [
    "{{ guest_python_bin }}", "{{ guest_vfio_plan_tool }}",
    "--report", "{{ guest_host_profile_report_path }}",
    "--profiles-file", "{{ guest_host_profiles_file }}",
    "--profiles-json", "{{ host_profiles | to_json }}",
    "--trust-levels-json", "{{ gpu_trust_levels | to_json }}",
    "--looking-glass-build", "{{ hyperlab_looking_glass_build }}",
    "--looking-glass-device", "{{ hyperlab_looking_glass_device }}",
    "--looking-glass-shm-mb", "{{ hyperlab_looking_glass_shm_mb | int }}",
    "--spice-host", "{{ hyperlab_looking_glass_spice_host }}",
    "--spice-port", "{{ hyperlab_looking_glass_spice_port | int }}",
]
PLAN_STDIN = "{{ guest_plan | to_json }}"

FIRST = "nitro-3060"
SECOND = "predator-3070"
MISSING = object()
REFUSED = "VFIO plan refused: "
PREFLIGHT = "run playbooks/preflight.yml and look at its report"
UNREADABLE = ("the rule for CPU plans by core cannot be read from this checkout as one regular file "
              f"that is not a link ({RULE}: ")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"VFIO CPU pinning contract: {message}")


@dataclass
class Ran:
    """What one run of the planner left: its exit, the bytes it wrote and what it said."""

    returncode: int
    written: bytes
    stderr: str

    @property
    def stdout(self) -> str:
        return self.written.decode("utf-8")


def offset(cores: int) -> list[list[int]]:
    """Cores paired n, n + cores: what the first laptop's kernel answers."""
    return [[core, core + cores] for core in range(cores)]


def adjacent(cores: int) -> list[list[int]]:
    """Cores paired 2n, 2n + 1."""
    return [[2 * core, 2 * core + 1] for core in range(cores)]


# --- the planner, run as the guest role runs it --------------------------------

def group_vars(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / "group_vars/all" / name).read_text(encoding="utf-8"))


def role_argv() -> list[str]:
    """The argv of the task that runs the planner, checked before it is filled in."""
    tasks = yaml.safe_load((ROOT / "roles/guest/tasks/vfio.yml").read_text(encoding="utf-8"))
    found = [task for task in tasks if task.get("name") == PLAN_TASK]
    require(len(found) == 1, f"roles/guest/tasks/vfio.yml does not have exactly one task named {PLAN_TASK!r}")
    command = found[0].get("ansible.builtin.command")
    require(isinstance(command, dict) and command.get("argv") == PLAN_ARGV and command.get("stdin") == PLAN_STDIN,
            "the guest role no longer runs the planner with the argv this contract fills in")
    return list(command["argv"])


class Planner:
    """One planner in one checkout, with the values the role would give it."""

    def __init__(self, workspace: Path, tool: Path = PLANNER, profiles_file: Path = PROFILES,
                 environment: dict[str, str] | None = None) -> None:
        self.workspace = workspace
        self.profiles = yaml.safe_load(profiles_file.read_text(encoding="utf-8"))["host_profiles"]
        looking_glass = group_vars("looking-glass.yml")
        self.values = {
            "{{ guest_python_bin }}": sys.executable,
            "{{ guest_vfio_plan_tool }}": str(tool),
            "{{ guest_host_profiles_file }}": str(profiles_file),
            "{{ host_profiles | to_json }}": json.dumps(self.profiles),
            "{{ gpu_trust_levels | to_json }}": json.dumps(group_vars("networks.yml")["gpu_trust_levels"]),
            "{{ hyperlab_looking_glass_build }}": looking_glass["hyperlab_looking_glass_build"],
            "{{ hyperlab_looking_glass_device }}": looking_glass["hyperlab_looking_glass_device"],
            "{{ hyperlab_looking_glass_shm_mb | int }}": "64",
            "{{ hyperlab_looking_glass_spice_host }}": looking_glass["hyperlab_looking_glass_spice_host"],
            "{{ hyperlab_looking_glass_spice_port | int }}":
                str(looking_glass["hyperlab_looking_glass_spice_port"]),
        }
        self.argv = role_argv()
        self.environment = environment or {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        self.reports = 0

    def report(self, profile: str, threads: int, cores: Any) -> Path:
        """A report as hardware_probe writes it: one key on each line, the values as JSON."""
        card = self.profiles[profile]["vfio_ids"]
        devices = [{"id": device, "pci": f"0000:01:00.{function}"} for function, device in enumerate(card)]
        lines = [
            f"host_profile: {profile}",
            f"label: {json.dumps(self.profiles[profile]['label'])}",
            f"vfio_ids: {json.dumps(card)}",
            "gpu_passthrough: true",
            f"vfio_devices: {json.dumps(devices)}",
            'gpu_pci: "0000:01:00.0"',
            'gpu_audio_pci: "0000:01:00.1"',
            f"cpu_threads: {threads}",
            *([] if cores is MISSING else [f"cpu_cores: {json.dumps(cores)}"]),
            f"detected_pci_ids: {json.dumps(sorted([*card, '8086:1901', '8086:9bc4']))}",
        ]
        self.reports += 1
        path = self.workspace / f"hardware-profile-{self.reports}.yml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def run(self, profile: str, threads: int, cores: Any, vcpus: Any) -> Ran:
        """The planner's exit and what it wrote, byte for byte: no line ending is translated."""
        values = {**self.values, "{{ guest_host_profile_report_path }}": str(self.report(profile, threads, cores))}
        argv = [values[item] if item.startswith("{{") else item for item in self.argv]
        # What guest_plan.py gives a VFIO Machine that shows no Looking Glass.
        plan = {"device_profile": "vfio", "looking_glass": False, "looking_glass_mode": None,
                "memory_overcommit": False, "autostart": False, "network_profile": "clean",
                "gpu_handoff_profile": "clean", "vcpus": vcpus}
        raw = subprocess.run(argv, input=json.dumps(plan).encode("utf-8"), capture_output=True, check=False,
                             env=self.environment)
        return Ran(raw.returncode, raw.stdout, raw.stderr.decode("utf-8"))

    def answer(self, context: str, profile: str, threads: int, cores: Any, vcpus: int) -> dict[str, Any]:
        result = self.run(profile, threads, cores, vcpus)
        require(result.returncode == 0 and result.stderr == "",
                f"{context}: the planner exited {result.returncode} and said {result.stderr.strip()!r}")
        answer = json.loads(result.stdout)
        require(answer["host_profile"] == profile, f"{context}: the plan is for {answer['host_profile']!r}")
        return answer

    def pinning(self, context: str, profile: str, threads: int, cores: Any, vcpus: int) -> dict[str, Any]:
        return self.answer(context, profile, threads, cores, vcpus)["cpu_pinning"]

    def first_laptop(self, context: str) -> None:
        """Written plans need no rule: the first laptop answers as before, to the byte."""
        result = self.run(FIRST, 8, MISSING, 4)
        require((result.returncode, result.written, result.stderr)
                == (0, first_laptop_answer([2, 6, 3, 7], "1,5", 2), ""),
                f"{context}: the first laptop exited {result.returncode} and said "
                f"{(result.stderr or result.stdout).strip()!r}")

    def refusal(self, context: str, profile: str, threads: int, cores: Any, vcpus: Any, reason: str,
                whole: bool = True) -> None:
        """Exit 2, nothing answered and the sentence; `whole` False when it ends with the system's own words."""
        result = self.run(profile, threads, cores, vcpus)
        require(result.returncode == 2 and result.stdout == "",
                f"{context}: not refused; the planner exited {result.returncode} and answered "
                f"{result.stdout.strip()!r}")
        said = result.stderr == REFUSED + reason + "\n" if whole else (
            result.stderr.startswith(REFUSED + reason) and result.stderr.count("\n") == 1)
        require(said, f"{context}: refused as {result.stderr.strip()!r}, not as {REFUSED + reason!r}")


def as_rendered(plan: dict[str, Any]) -> dict[str, Any]:
    """A plan in the shape of the profile, as the planner hands it to the domain template."""
    return {
        "enabled": True,
        "vcpu_pins": [{"vcpu": index, "cpuset": str(thread)} for index, thread in enumerate(plan["vcpu_pins"])],
        "emulator_cpuset": ",".join(str(thread) for thread in plan["emulator_cpus"]),
        "iothread_cpuset": ",".join(str(thread) for thread in plan["iothread_cpus"]),
        "topology": plan["topology"],
    }


def threads_of(cpuset: str) -> set[int]:
    return {int(thread) for thread in cpuset.split(",")}


# --- 1: whole cores of the report ----------------------------------------------

def check_second_laptop_follows_the_report(planner: Planner) -> None:
    cases = (
        ("six cores paired n, n+6", offset(6), [4, 10, 5, 11], "0,6", "1,7"),
        ("six cores paired 2n, 2n+1", adjacent(6), [8, 9, 10, 11], "0,1", "2,3"),
    )
    for context, cores, guest, emulator, disk in cases:
        answer = planner.pinning(context, SECOND, 12, cores, 4)
        expected = {
            "enabled": True,
            "vcpu_pins": [{"vcpu": index, "cpuset": str(thread)} for index, thread in enumerate(guest)],
            "emulator_cpuset": emulator,
            "iothread_cpuset": disk,
            "topology": {"sockets": 1, "dies": 1, "cores": 2, "threads": 2},
        }
        require(answer == expected, f"{context}, 4 vCPUs: the plan is {answer!r}, not {expected!r}")
        print(f"{context}: 4 vCPUs on {' '.join(str(thread) for thread in guest)}, "
              f"the emulator on {emulator}, disk I/O on {disk}")


# --- 2: no core is split, one stays with the host -------------------------------

def check_whole_cores(planner: Planner) -> None:
    for context, cores in (("six cores paired n, n+6", offset(6)), ("six cores paired 2n, 2n+1", adjacent(6)),
                           ("twelve cores of one thread", [[thread] for thread in range(12)])):
        size = len(cores[0])
        counts = [size * taken for taken in range(1, len(cores))]
        for vcpus in counts:
            where = f"{context}, {vcpus} vCPUs"
            answer = planner.pinning(where, SECOND, 12, cores, vcpus)
            pins = [int(pin["cpuset"]) for pin in answer["vcpu_pins"]]
            require([pin["vcpu"] for pin in answer["vcpu_pins"]] == list(range(vcpus)) and len(set(pins)) == vcpus,
                    f"{where}: the vCPUs are not pinned one to a thread: {answer['vcpu_pins']!r}")
            guest = set(pins)
            split = [core for core in cores if guest & set(core) and not set(core) <= guest]
            require(not split, f"{where}: the guest shares the cores {split!r} with the host")
            host = [core for core in cores if not guest & set(core)]
            require(bool(host), f"{where}: no whole core stays with the host")
            for name in ("emulator_cpuset", "iothread_cpuset"):
                require(sorted(threads_of(answer[name])) in host,
                        f"{where}: {name} {answer[name]!r} is not one whole core of the host's")
            # Siblings are neighbours in the guest, as its topology says.
            guest_cores = [pins[index:index + size] for index in range(0, vcpus, size)]
            require(all(core in cores for core in guest_cores),
                    f"{where}: the guest's cores {guest_cores!r} are not cores of the report")
            require(answer["topology"] == {"sockets": 1, "dies": 1, "cores": vcpus // size, "threads": size},
                    f"{where}: the topology is {answer['topology']!r}")
        print(f"{context}: whole cores for {', '.join(str(count) for count in counts)} vCPUs, "
              "one core always the host's")


# --- 3: refusals ------------------------------------------------------------------

def check_refusals(planner: Planner) -> None:
    six = offset(6)
    unreadable = "hardware report cpu_cores must be lists of CPU thread numbers, one list for each core"
    unordered = ("hardware report cpu_cores is not in the order playbooks/preflight.yml writes it: "
                 "the threads of a core ascending, the cores by their first thread")
    cases: tuple[tuple[str, int, Any, Any, str], ...] = (
        ("no cpu_cores line", 12, MISSING, 4,
         f"the hardware report has no cpu_cores line: {PREFLIGHT}"),
        ("cpu_cores: null", 12, None, 4,
         f"the hardware report says cpu_cores: null, the cores could not be read: {PREFLIGHT}"),
        ("a core left out", 12, six[:5], 4,
         "hardware report cpu_cores leaves out threads of this computer: 5, 11"),
        ("four cores for twelve threads", 12, offset(4), 4,
         "hardware report cpu_cores leaves out threads of this computer: 8, 9, 10, 11"),
        ("a thread the computer does not have", 12, [*six[:5], [5, 12]], 4,
         "hardware report cpu_cores names threads this computer does not have: 12"),
        ("a seventh core", 12, [*six, [12, 13]], 4,
         "hardware report cpu_cores names threads this computer does not have: 12, 13"),
        # No later check sees this one: disk I/O would share the emulator's core while a second is free.
        ("the first core twice", 12, [six[0], *six], 4, "hardware report cpu_cores names thread 0 twice"),
        ("a core twice", 12, [*six, [5, 11]], 4, "hardware report cpu_cores names thread 5 twice"),
        ("a thread twice in one core", 12, [*six[:5], [5, 5]], 4, "hardware report cpu_cores names thread 5 twice"),
        ("a thread in two cores", 12, [[0, 6], [1, 6], *six[2:]], 4, "hardware report cpu_cores names thread 6 twice"),
        ("cores of different sizes", 12, [*six[:5], [5], [11]], 4,
         "hardware report cpu_cores has cores of different sizes: a plan by core needs cores of one kind"),
        ("four large cores and four small", 12, [[0, 1], [2, 3], [4, 5], [6, 7], [8], [9], [10], [11]], 4,
         "hardware report cpu_cores has cores of different sizes: a plan by core needs cores of one kind"),
        ("eight threads in the report", 8, offset(4), 4,
         "reviewed CPU pinning does not match the detected host thread count"),
        ("the last core first", 12, [six[5], *six[:5]], 4, unordered),
        ("a core written backwards", 12, [[6, 0], *six[1:]], 4, unordered),
        ("a text instead of lists", 12, "0,6 1,7 2,8 3,9 4,10 5,11", 4, unreadable),
        ("threads as texts", 12, [[str(thread) for thread in core] for core in six], 4, unreadable),
        ("threads as true and false", 12, [[False, True], *six[1:]], 4, unreadable),
        ("a negative thread", 12, [[-1, 6], *six[1:]], 4, unreadable),
        ("a core without threads", 12, [[], *six], 4, unreadable),
        ("no core", 12, [], 4, unreadable),
        ("one list of threads", 12, list(range(12)), 4, unreadable),
        ("3 vCPUs", 12, six, 3,
         "no CPU pinning plan by core exists for 3 vCPUs: the cores of this computer allow "
         "2, 4, 6, 8 or 10 vCPUs"),
        ("12 vCPUs", 12, six, 12,
         "no CPU pinning plan by core exists for 12 vCPUs: the cores of this computer allow "
         "2, 4, 6, 8 or 10 vCPUs"),
        ("12 vCPUs, pairs 2n, 2n+1", 12, adjacent(6), 12,
         "no CPU pinning plan by core exists for 12 vCPUs: the cores of this computer allow "
         "2, 4, 6, 8 or 10 vCPUs"),
        ("one core of twelve threads", 12, [list(range(12))], 4,
         "no CPU pinning plan by core exists for 4 vCPUs: the cores of this computer allow none, "
         "one whole core must stay with the host"),
        ("vCPUs as a text", 12, six, "4", "guest vCPU count must be an integer"),
    )
    for context, threads, cores, vcpus, reason in cases:
        planner.refusal(context, SECOND, threads, cores, vcpus, reason)
    print(f"the second laptop: {len(cases)} reports and numbers of vCPUs refused, each with its reason")


# --- 4: the first laptop is untouched ----------------------------------------------

def device(function: int) -> dict[str, str]:
    return {"bdf": f"0000:01:00.{function}", "short_bdf": f"01:00.{function}", "domain": "0000", "bus": "01",
            "slot": "00", "function": str(function), "xml_domain": "0x0000", "xml_bus": "0x01",
            "xml_slot": "0x00", "xml_function": f"0x{function}"}


def first_laptop_answer(pins: list[int], disk: str, cores: int) -> bytes:
    """The bytes the first laptop's planner wrote before plans by core: one line, ended by a line feed."""
    answer = {
        "schema_version": 1, "host_profile": FIRST, "gpu": device(0), "audio": device(1),
        "devices": [device(0), device(1)], "network_profile": "clean", "gpu_handoff_profile": "clean",
        "trust_level": 3,
        "cpu_pinning": {
            "enabled": True,
            "vcpu_pins": [{"vcpu": index, "cpuset": str(thread)} for index, thread in enumerate(pins)],
            "emulator_cpuset": "0,4", "iothread_cpuset": disk,
            "topology": {"sockets": 1, "dies": 1, "cores": cores, "threads": 2},
        },
        "looking_glass_enabled": False, "looking_glass_mode": None, "looking_glass_build": None,
        "looking_glass_device": None, "looking_glass_shm_mb": None, "looking_glass_shm_bytes": None,
        "spice_host": "127.0.0.1", "spice_port": 5900,
    }
    return (json.dumps(answer, sort_keys=True) + "\n").encode("utf-8")


def check_first_laptop_is_untouched(planner: Planner) -> None:
    answers = {4: first_laptop_answer([2, 6, 3, 7], "1,5", 2), 6: first_laptop_answer([1, 5, 2, 6, 3, 7], "0,4", 3)}
    reports = (
        ("no cpu_cores line", MISSING),
        ("its own pairs", offset(4)),
        ("pairs 2n, 2n+1", adjacent(4)),
        ("cpu_cores: null", None),
        ("a text instead of lists", "0,4 1,5 2,6 3,7"),
    )
    for context, cores in reports:
        for vcpus, expected in answers.items():
            result = planner.run(FIRST, 8, cores, vcpus)
            require((result.returncode, result.stderr) == (0, ""),
                    f"the first laptop, {context}, {vcpus} vCPUs: exit {result.returncode}, {result.stderr.strip()!r}")
            require(result.written == expected,
                    f"the first laptop, {context}, {vcpus} vCPUs: the answer changed: it ends with "
                    f"{result.written[-12:]!r} and its pinning is now {json.loads(result.stdout)['cpu_pinning']!r}")
        planner.refusal(f"the first laptop, {context}, 2 vCPUs", FIRST, 8, cores, 2,
                        "no reviewed CPU pinning plan exists for 2 vCPUs")
    planner.refusal("the first laptop with twelve threads", FIRST, 12, offset(6), 4,
                    "reviewed CPU pinning does not match the detected host thread count")
    print(f"the first laptop: the same answer for 4 and 6 vCPUs with {len(reports)} reports, 2 vCPUs still refused")


# --- 5: one rule ---------------------------------------------------------------------

def proposed_by_doctor(workspace: Path, name: str, cores: list[list[int]]) -> dict[str, Any]:
    """The cpu_pinning `hyperlabctl doctor --hardware --profile` proposes on a computer with these cores."""
    root = workspace / name
    for core in cores:
        for thread in core:
            topology = root / f"sys/devices/system/cpu/cpu{thread}/topology"
            topology.mkdir(parents=True)
            (topology / "thread_siblings_list").write_text(",".join(str(item) for item in core) + "\n",
                                                           encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(HYPERLABCTL), "--json", "doctor", "--hardware", "--profile", SECOND],
        capture_output=True, text=True, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C",
             "HYPERLAB_HARDWARE_ROOT": str(root)})
    # Exit 2 is a failed readiness check: this tree holds CPU lists and nothing else.
    require(result.returncode in (0, 2) and result.stdout.startswith("{"),
            f"hyperlabctl doctor --hardware --profile gave no proposal: exit {result.returncode}, "
            f"{(result.stderr or result.stdout).strip()!r}")
    return json.loads(result.stdout)["profile"][SECOND]["cpu_pinning"]


def check_one_rule(planner: Planner) -> None:
    for name, context, cores in (("offset", "six cores paired n, n+6", offset(6)),
                                 ("adjacent", "six cores paired 2n, 2n+1", adjacent(6))):
        proposed = proposed_by_doctor(planner.workspace, name, cores)
        require(proposed["host_cpu_threads"] == 12 and sorted(proposed["plans"], key=int) == ["2", "4", "6", "8", "10"],
                f"{context}: hyperlabctl proposes {proposed!r}")
        for vcpus in range(13):
            where = f"{context}, {vcpus} vCPUs"
            plan = proposed["plans"].get(str(vcpus))
            if plan is None:
                result = planner.run(SECOND, 12, cores, vcpus)
                require(result.returncode == 2 and result.stdout == ""
                        and result.stderr.startswith(f"{REFUSED}no CPU pinning plan by core exists for {vcpus} vCPUs"),
                        f"{where}: hyperlabctl proposes no plan and the planner answered "
                        f"{(result.stdout or result.stderr).strip()!r}")
                continue
            answer = planner.pinning(where, SECOND, 12, cores, vcpus)
            require(answer == as_rendered(plan),
                    f"{where}: the planner gives {answer!r} and hyperlabctl proposes {plan!r}")
        print(f"{context}: the plans are the ones hyperlabctl doctor --hardware --profile proposes")


# --- the checkout the planner runs from ------------------------------------------------

def copy_of_the_checkout(workspace: Path, name: str) -> Path:
    """The planner, the tools beside it and the rule, as a checkout holds them."""
    checkout = workspace / name
    (checkout / "tools/hyperlabctl").mkdir(parents=True)
    for tool in sorted((ROOT / "tools").glob("*.py")):
        shutil.copy(tool, checkout / "tools" / tool.name)
    shutil.copytree(ROOT / "tools/hyperlabctl/hyperlabctl", checkout / "tools/hyperlabctl/hyperlabctl",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return checkout


def check_the_rule_is_this_checkouts(workspace: Path) -> None:
    """The role runs the planner as root from the operator's checkout: only that checkout's rule is run."""
    checkout = copy_of_the_checkout(workspace, "checkout")
    before = sorted(str(path.relative_to(checkout)) for path in (checkout / "tools/hyperlabctl").rglob("*"))
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONDONTWRITEBYTECODE"}
    planner = Planner(workspace, tool=checkout / "tools/vfio_plan.py", environment=environment)
    answer = planner.pinning("a copy of the checkout", SECOND, 12, offset(6), 4)
    require([pin["cpuset"] for pin in answer["vcpu_pins"]] == ["4", "10", "5", "11"],
            f"a copy of the checkout: the plan is {answer!r}")
    after = sorted(str(path.relative_to(checkout)) for path in (checkout / "tools/hyperlabctl").rglob("*"))
    left = sorted(set(after) - set(before))
    require(not left, f"the planner left files beside the rule it read: {left!r}")
    print("a copy of the checkout: the planner runs the rule it finds there and leaves nothing beside it")

    # Another whole copy of the package that Python finds by name: it must never stand in for the checkout's.
    elsewhere = workspace / "elsewhere"
    shutil.copytree(ROOT / "tools/hyperlabctl/hyperlabctl", elsewhere / "hyperlabctl",
                    ignore=shutil.ignore_patterns("__pycache__"))
    found_by_name = subprocess.run(
        [sys.executable, "-c", "import hyperlabctl.hardware as rule; print(rule.__file__)"],
        capture_output=True, text=True, check=False,
        env={**environment, "PYTHONPATH": str(elsewhere), "PYTHONDONTWRITEBYTECODE": "1"})
    require(found_by_name.stdout.strip() == str(elsewhere / "hyperlabctl/hardware.py"),
            f"the other copy of the rule is not found by name: {(found_by_name.stderr or found_by_name.stdout)!r}")

    def without(checkout: Path) -> None:
        shutil.rmtree(checkout / "tools/hyperlabctl")

    def package_without(checkout: Path) -> None:
        (checkout / RULE).unlink()

    def link(checkout: Path) -> None:
        (checkout / RULE).unlink()
        (checkout / RULE).symlink_to(elsewhere / "hyperlabctl/hardware.py")

    def linked_directory(checkout: Path) -> None:
        shutil.rmtree(checkout / "tools/hyperlabctl/hyperlabctl")
        (checkout / "tools/hyperlabctl/hyperlabctl").symlink_to(elsewhere / "hyperlabctl", target_is_directory=True)

    def linked_parent(checkout: Path) -> None:
        shutil.rmtree(checkout / "tools/hyperlabctl")
        (checkout / "tools/hyperlabctl").symlink_to(elsewhere, target_is_directory=True)

    def second_name(checkout: Path) -> None:
        os.link(checkout / RULE, checkout / "tools/hyperlabctl/hyperlabctl/hardware_too.py")

    def directory(checkout: Path) -> None:
        (checkout / RULE).unlink()
        (checkout / RULE).mkdir()

    def another_rule(text: str) -> Any:
        return lambda checkout: (checkout / RULE).write_text(text, encoding="utf-8")

    redirected: tuple[tuple[str, Any, str, bool], ...] = (
        ("a checkout without the rule's package", without, UNREADABLE, False),
        ("a checkout without the rule's file", package_without, UNREADABLE, False),
        ("a rule that is a link to another copy", link, UNREADABLE, False),
        ("a rule whose directory is a link to another copy", linked_directory, UNREADABLE, False),
        ("a rule below a linked directory", linked_parent, UNREADABLE, False),
        ("a rule that is a directory", directory, UNREADABLE, False),
        ("a rule with a second name", second_name, UNREADABLE + "Expected one regular policy file)", True),
        ("a rule that is not Python", another_rule("def pinning_plans(cores:\n"), UNREADABLE, False),
        ("a rule without pinning_plans", another_rule("PLANS = {}\n"),
         f"the rule for CPU plans by core defines no pinning_plans ({RULE})", True),
        ("a rule whose pinning_plans is not a function", another_rule("pinning_plans = {}\n"),
         f"the rule for CPU plans by core defines no pinning_plans ({RULE})", True),
    )
    importable = {**environment, "PYTHONPATH": str(elsewhere)}
    for number, (context, change, reason, whole) in enumerate(redirected):
        checkout = copy_of_the_checkout(workspace, f"redirected-{number}")
        change(checkout)
        planner = Planner(workspace, tool=checkout / "tools/vfio_plan.py", environment=importable)
        planner.refusal(f"{context}, another copy importable", SECOND, 12, offset(6), 4, reason, whole=whole)
        planner.first_laptop(context)
    print(f"the rule: {len(redirected)} checkouts with a missing, redirected or other rule refused while another "
          "copy could be imported; the first laptop's written plans answered in each")


# --- whatever the rule answers is checked as written plans are --------------------------------

def stand_in(plan: dict[str, Any]) -> str:
    """A rule that gives this plan for 4 vCPUs, whatever the cores."""
    return f"def pinning_plans(cores):\n    return {{'4': {plan!r}}}\n"


def check_the_rules_answer_is_checked(workspace: Path) -> None:
    good = {"vcpu_pins": [4, 10, 5, 11], "emulator_cpus": [0, 6], "iothread_cpus": [1, 7],
            "topology": {"sockets": 1, "dies": 1, "cores": 2, "threads": 2}}
    answers: tuple[tuple[str, Any, str], ...] = (
        ("the guest on the emulator's core", stand_in({**good, "vcpu_pins": [0, 6, 5, 11]}),
         "guest CPU pins must be disjoint from emulator and I/O CPU sets"),
        ("disk I/O on a core of the guest", stand_in({**good, "iothread_cpus": [5, 11]}),
         "guest CPU pins must be disjoint from emulator and I/O CPU sets"),
        ("a topology of six for four vCPUs", stand_in({**good, "topology": {**good["topology"], "cores": 3}}),
         "CPU topology product differs from the guest vCPU count"),
        ("a topology without dies", stand_in({**good, "topology": {"sockets": 1, "cores": 2, "threads": 2}}),
         "CPU topology fields are incomplete"),
        ("a topology with no core", stand_in({**good, "topology": {**good["topology"], "cores": 0}}),
         "CPU topology values must be positive integers"),
        ("six pins for four vCPUs", stand_in({**good, "vcpu_pins": [3, 9, 4, 10, 5, 11]}),
         "reviewed vCPU pin count differs from the guest vCPU count"),
        ("a thread the computer does not have", stand_in({**good, "vcpu_pins": [4, 10, 5, 12]}),
         "reviewed CPU pinning names a CPU outside the detected host"),
        ("a thread twice", stand_in({**good, "vcpu_pins": [4, 4, 5, 11]}),
         "cpu_pinning.plans.4.vcpu_pins contains duplicate CPU IDs"),
        ("no thread for the emulator", stand_in({**good, "emulator_cpus": []}),
         "cpu_pinning.plans.4.emulator_cpus must be a non-empty list"),
        ("plans that are a list", "def pinning_plans(cores):\n    return []\n",
         "cpu_pinning.plans must be a mapping"),
    )
    for number, (context, rule, reason) in enumerate(answers):
        checkout = copy_of_the_checkout(workspace, f"stand-in-{number}")
        (checkout / RULE).write_text(rule, encoding="utf-8")
        planner = Planner(workspace, tool=checkout / "tools/vfio_plan.py")
        planner.refusal(f"a rule that answers {context}", SECOND, 12, offset(6), 4, reason)
    checkout = copy_of_the_checkout(workspace, "stand-in-good")
    (checkout / RULE).write_text(stand_in(good), encoding="utf-8")
    answer = Planner(workspace, tool=checkout / "tools/vfio_plan.py").pinning(
        "a rule that answers a sound plan", SECOND, 12, offset(6), 4)
    require(answer == as_rendered(good), f"a rule that answers a sound plan: the planner gives {answer!r}")
    print(f"the rule's answer: {len(answers)} plans a rule could give refused by the checks made on written plans")


# --- how the planner reads the rule ---------------------------------------------------------------

def functions(path: Path) -> dict[str, ast.FunctionDef]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    require(len({node.name for node in found}) == len(found), f"{path.name} defines a function twice")
    return {node.name: node for node in found}


def check_the_reader() -> None:
    planner, probe = functions(PLANNER), functions(PROBE)
    require("policy_bytes" in planner and "policy_bytes" in probe
            and ast.dump(planner["policy_bytes"]) == ast.dump(probe["policy_bytes"]),
            "the planner does not open the rule with hardware_probe's policy_bytes, word for word")
    require("pinning_rule" in planner, "the planner has no pinning_rule")
    rule = planner["pinning_rule"]
    calls = {node.func.id for node in ast.walk(rule) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    attributes = {node.attr for node in ast.walk(rule) if isinstance(node, ast.Attribute)}
    require("policy_bytes" in calls and not attributes & {"read_bytes", "read_text", "open", "resolve"},
            "pinning_rule opens the rule by name")
    tree = ast.parse(PLANNER.read_text(encoding="utf-8"))
    imported = sorted({alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
                      | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)})
    require(imported == ["__future__", "argparse", "guest_memory", "json", "os", "pathlib", "re", "stat", "sys",
                         "types", "typing"],
            f"the planner imports {imported!r}: the rule is run from the bytes read, never imported")
    print("the planner opens the rule as hardware_probe opens its own, and imports no module for it")


# --- a Machine made before plans by core -------------------------------------------------------------

def nested(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every task of a file, those inside its blocks too."""
    found = []
    for task in tasks:
        found.append(task)
        for part in ("block", "rescue", "always"):
            found.extend(nested(task.get(part) or []))
    return found


def vfio_operations(task: dict[str, Any]) -> set[str]:
    """The operations a task of the guest role runs for, when it runs for VFIO Machines only."""
    conditions = task.get("when")
    lists = [OPERATIONS.fullmatch(condition) for condition in conditions or []]
    require(isinstance(conditions, list) and len(conditions) == 2 and VFIO_SPEC in conditions
            and sum(found is not None for found in lists) == 1,
            f"{task.get('name')!r} no longer runs for a VFIO Machine and a list of operations: {conditions!r}")
    return set(ast.literal_eval(next(found for found in lists if found is not None).group(1)))


def check_the_plan_a_start_compares() -> None:
    """A start compares the record with a plan the planner builds then, never with the record's own."""
    main = yaml.safe_load((ROOT / "roles/guest/tasks/main.yml").read_text(encoding="utf-8"))
    names = [task.get("name") for task in main]
    for name in (REBUILD_TASK, SAVED_TASK, DISPATCH_BLOCK):
        require(names.count(name) == 1, f"the guest role does not have exactly one task named {name!r}")
    rebuild, saved = main[names.index(REBUILD_TASK)], main[names.index(SAVED_TASK)]
    require(rebuild.get("ansible.builtin.include_tasks") == "vfio.yml",
            "the guest role no longer builds today's plan with vfio.yml")
    rebuilt, kept = vfio_operations(rebuild), vfio_operations(saved)
    require(rebuilt >= COMPARED_WITH_TODAY and not kept & COMPARED_WITH_TODAY,
            f"today's plan is built for {sorted(rebuilt)} and the record's own plan is used for {sorted(kept)}: "
            f"{sorted(COMPARED_WITH_TODAY)} must compare the record with today's plan")
    require(names.index(REBUILD_TASK) < names.index(DISPATCH_BLOCK),
            "the guest role dispatches the operation before it builds today's plan")

    def sets_the_plan(tasks: list[dict[str, Any]]) -> list[Any]:
        return [task["ansible.builtin.set_fact"]["guest_vfio"] for task in nested(tasks)
                if "guest_vfio" in (task.get("ansible.builtin.set_fact") or {})]

    from_the_record = sets_the_plan([saved])
    require(sets_the_plan(main) == from_the_record == ["{{ guest_existing_state.vfio }}"],
            "the guest role takes the record's own plan somewhere else than for the operations that keep it")
    vfio = yaml.safe_load((ROOT / "roles/guest/tasks/vfio.yml").read_text(encoding="utf-8"))
    planned = [task for task in vfio if task.get("name") == PLAN_TASK]
    require(len(planned) == 1 and planned[0].get("register") == "guest_vfio_plan_command"
            and sets_the_plan(vfio) == ["{{ guest_vfio_plan_command.stdout | from_json }}"],
            "vfio.yml does not publish what the planner answered as the plan")
    others = sorted(path.name for path in (ROOT / "roles/guest/tasks").glob("*.yml")
                    if path.name not in ("main.yml", "vfio.yml")
                    and sets_the_plan(yaml.safe_load(path.read_text(encoding="utf-8")) or []))
    require(not others, f"the plan is also set in {others!r}")
    print(f"the guest role: {', '.join(sorted(COMPARED_WITH_TODAY))} compare the record with a plan built then; "
          f"{', '.join(sorted(kept))} keep the record's own")


def check_a_machine_made_before(planner: Planner) -> None:
    """Its record holds a plan without pins; the role compares the record with today's plan before it starts."""
    before_profiles = yaml.safe_load(PROFILES.read_text(encoding="utf-8"))
    del before_profiles["host_profiles"][SECOND]["cpu_pinning"]
    before_file = planner.workspace / "hardware-before.yml"
    before_file.write_text(yaml.safe_dump(before_profiles, sort_keys=False), encoding="utf-8")
    before = Planner(planner.workspace, profiles_file=before_file).answer(
        "the second laptop before plans by core", SECOND, 12, offset(6), 4)
    require(before["cpu_pinning"] == {"enabled": False},
            f"the second laptop before plans by core answered {before['cpu_pinning']!r}")
    now = planner.answer("the second laptop", SECOND, 12, offset(6), 4)

    tasks = yaml.safe_load((ROOT / "roles/guest/tasks/validate.yml").read_text(encoding="utf-8"))
    names = [task.get("name") for task in tasks]
    require(names.count(RECEIPT_TASK) == 1, f"validate.yml does not have exactly one task named {RECEIPT_TASK!r}")
    position = names.index(RECEIPT_TASK)
    require(all(set(task) == {"name", "ansible.builtin.assert"} for task in tasks[:position + 1]),
            "validate.yml does something other than an assertion before it compares the record")
    conditions = [condition for condition in tasks[position]["ansible.builtin.assert"]["that"]
                  if "guest_existing_state.vfio" in condition]
    require(len(conditions) == 1, f"the record's VFIO plan is compared {len(conditions)} times")
    same = Environment().compile_expression(conditions[0], undefined_to_none=False)
    plan = {"device_profile": "vfio"}
    require(same(guest_plan=plan, guest_existing_state={"vfio": now}, guest_vfio=now) is True,
            "a Machine made with plans by core is refused by its own record")
    require(same(guest_plan=plan, guest_existing_state={"vfio": before}, guest_vfio=now) is False,
            "a Machine made before plans by core is accepted with a record that has no pins")
    for operation in ("start", "power-cycle", "reset"):
        first = yaml.safe_load((ROOT / f"roles/guest/tasks/{operation}.yml").read_text(encoding="utf-8"))[0]
        require({key: value for key, value in first.items() if key != "name"}
                == {"ansible.builtin.include_tasks": "validate.yml"},
                f"{operation}.yml does not validate the Machine before anything else")
    print("a GPU Machine made before plans by core: its record differs from today's plan, "
          "and a start validates the record first")


# --- the profiles ------------------------------------------------------------------------

def check_profiles() -> None:
    hardware = yaml.safe_load(PROFILES.read_text())
    pinning = hardware["host_profiles"]["nitro-3060"]["cpu_pinning"]
    assert pinning["host_cpu_threads"] == 8
    assert pinning["plans"]["4"] == {
        "vcpu_pins": [2, 6, 3, 7],
        "emulator_cpus": [0, 4],
        "iothread_cpus": [1, 5],
        "topology": {"sockets": 1, "dies": 1, "cores": 2, "threads": 2},
    }
    assert pinning["plans"]["6"] == {
        "vcpu_pins": [1, 5, 2, 6, 3, 7],
        "emulator_cpus": [0, 4],
        "iothread_cpus": [0, 4],
        "topology": {"sockets": 1, "dies": 1, "cores": 3, "threads": 2},
    }
    second = hardware["host_profiles"][SECOND].get("cpu_pinning")
    require(second == {"host_cpu_threads": 12, "plans": "by-core"},
            f"the second laptop's profile says {second!r}: its thread numbers are the report's, never the profile's")
    without_gpu = hardware["host_profiles"]["no-gpu-passthrough"]
    require("cpu_pinning" not in without_gpu, "a host without GPU passthrough has a CPU plan")

    planner = PLANNER.read_text()
    assert "reviewed CPU pinning does not match" in planner
    assert "no reviewed CPU pinning plan exists" in planner
    assert "guest CPU pins must be disjoint" in planner

    domain = (ROOT / "roles/guest/templates/domain.xml.j2").read_text()
    for fragment in (
        "<iothreads>1</iothreads>",
        "<vcpupin",
        "<emulatorpin",
        "<iothreadpin",
        "<topology",
        'iothread="1"',
    ):
        assert fragment in domain

    vfio_tasks = (ROOT / "roles/guest/tasks/vfio.yml").read_text()
    assert vfio_tasks.count("when: guest_vfio.looking_glass_enabled | bool") == 4


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="vfio-cpu-pinning-") as temporary:
        # No link on the way: the planner refuses a rule it reaches through one.
        workspace = Path(temporary).resolve()
        planner = Planner(workspace)
        check_second_laptop_follows_the_report(planner)
        check_whole_cores(planner)
        check_refusals(planner)
        check_first_laptop_is_untouched(planner)
        check_one_rule(planner)
        check_the_rule_is_this_checkouts(workspace)
        check_the_rules_answer_is_checked(workspace)
        check_a_machine_made_before(planner)
    check_the_reader()
    check_the_plan_a_start_compares()
    check_profiles()
    print("VFIO CPU pinning contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
