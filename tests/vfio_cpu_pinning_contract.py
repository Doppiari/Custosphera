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

Nothing is read from this computer and nothing is written outside a
temporary directory.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLANNER = ROOT / "tools/vfio_plan.py"
PROFILES = ROOT / "group_vars/all/hardware.yml"
HYPERLABCTL = ROOT / "tools/hyperlabctl/bin/hyperlabctl"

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


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"VFIO CPU pinning contract: {message}")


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

    def run(self, profile: str, threads: int, cores: Any, vcpus: Any) -> subprocess.CompletedProcess[str]:
        values = {**self.values, "{{ guest_host_profile_report_path }}": str(self.report(profile, threads, cores))}
        argv = [values[item] if item.startswith("{{") else item for item in self.argv]
        # What guest_plan.py gives a VFIO Machine that shows no Looking Glass.
        plan = {"device_profile": "vfio", "looking_glass": False, "looking_glass_mode": None,
                "memory_overcommit": False, "autostart": False, "network_profile": "clean",
                "gpu_handoff_profile": "clean", "vcpus": vcpus}
        return subprocess.run(argv, input=json.dumps(plan), text=True, capture_output=True, check=False,
                              env=self.environment)

    def pinning(self, context: str, profile: str, threads: int, cores: Any, vcpus: int) -> dict[str, Any]:
        result = self.run(profile, threads, cores, vcpus)
        require(result.returncode == 0 and result.stderr == "",
                f"{context}: the planner exited {result.returncode} and said {result.stderr.strip()!r}")
        answer = json.loads(result.stdout)
        require(answer["host_profile"] == profile, f"{context}: the plan is for {answer['host_profile']!r}")
        return answer["cpu_pinning"]

    def refusal(self, context: str, profile: str, threads: int, cores: Any, vcpus: Any, reason: str) -> None:
        result = self.run(profile, threads, cores, vcpus)
        require(result.returncode == 2 and result.stdout == "",
                f"{context}: not refused; the planner exited {result.returncode} and answered "
                f"{result.stdout.strip()!r}")
        require(result.stderr == REFUSED + reason + "\n",
                f"{context}: refused as {result.stderr.strip()!r}, not as {REFUSED + reason!r}")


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


def first_laptop_answer(pins: list[int], disk: str, cores: int) -> str:
    """The whole answer of the first laptop, as the planner printed it before plans by core."""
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
    return json.dumps(answer, sort_keys=True) + "\n"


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
            require(result.stdout == expected,
                    f"the first laptop, {context}, {vcpus} vCPUs: the answer changed, its pinning is now "
                    f"{json.loads(result.stdout)['cpu_pinning']!r}")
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

def check_the_checkout(workspace: Path) -> None:
    """The role runs the planner as root from the operator's checkout: the rule's files stay as they are."""
    checkout = workspace / "checkout"
    (checkout / "tools/hyperlabctl").mkdir(parents=True)
    for tool in sorted((ROOT / "tools").glob("*.py")):
        shutil.copy(tool, checkout / "tools" / tool.name)
    shutil.copytree(ROOT / "tools/hyperlabctl/hyperlabctl", checkout / "tools/hyperlabctl/hyperlabctl",
                    ignore=shutil.ignore_patterns("__pycache__"))
    before = sorted(str(path.relative_to(checkout)) for path in (checkout / "tools/hyperlabctl").rglob("*"))
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONDONTWRITEBYTECODE"}
    planner = Planner(workspace, tool=checkout / "tools/vfio_plan.py", environment=environment)
    answer = planner.pinning("a copy of the checkout", SECOND, 12, offset(6), 4)
    require([pin["cpuset"] for pin in answer["vcpu_pins"]] == ["4", "10", "5", "11"],
            f"a copy of the checkout: the plan is {answer!r}")
    after = sorted(str(path.relative_to(checkout)) for path in (checkout / "tools/hyperlabctl").rglob("*"))
    left = sorted(set(after) - set(before))
    require(not left, f"the planner left files beside the rule it read: {left!r}")
    print("a copy of the checkout: the planner reads the rule there and leaves no compiled copy of it")

    # Only a plan by core needs the rule: without it that plan is refused, and written plans are not.
    shutil.rmtree(checkout / "tools/hyperlabctl")
    planner.refusal("a checkout without the rule", SECOND, 12, offset(6), 4,
                    "the rule for CPU plans by core cannot be read (No module named 'hyperlabctl')")
    result = planner.run(FIRST, 8, MISSING, 4)
    require((result.returncode, result.stdout, result.stderr) == (0, first_laptop_answer([2, 6, 3, 7], "1,5", 2), ""),
            f"a checkout without the rule: the first laptop exited {result.returncode} and said "
            f"{(result.stderr or result.stdout).strip()!r}")
    print("a checkout without the rule: a plan by core is refused, the first laptop's written plans are not")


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
        workspace = Path(temporary)
        planner = Planner(workspace)
        check_second_laptop_follows_the_report(planner)
        check_whole_cores(planner)
        check_refusals(planner)
        check_first_laptop_is_untouched(planner)
        check_one_rule(planner)
        check_the_checkout(workspace)
    check_profiles()
    print("VFIO CPU pinning contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
