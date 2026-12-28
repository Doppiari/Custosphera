#!/usr/bin/env python3
"""A GPU workstation guest that boots without its GPU still gets a session.

The rendered Ly login hook runs unchanged against PCI trees made here, and the
session it starts writes down its arguments and its environment. The rendered
Hyprland configuration runs under a recording `hl`, and the command that
creates the headless output then runs under /bin/sh with a recording hyprctl.
No guest, no GPU and no compositor is involved: what a real run shows on the
emulated display is a physical check.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/guest_desktop_hyprland"
HOOK = ROLE / "templates/ly-guest-login.sh.j2"
HYPRLAND = ROLE / "templates/hyprland.lua.j2"
MARKER = "HYPERLAB_GUEST_GPU"
AQ = ("AQ_DRM_DEVICES", "AQ_NO_KMS_REQUIREMENT")
SESSION_ARGV = ["--session", "two words", "hyperlab-hyprland"]

# Vendor and class as the kernel prints them under /sys/bus/pci/devices.
BRIDGE = ("0000:00:00.0", "0x8086", "0x060000")
EMULATED_VGA = ("0000:00:01.0", "0x1234", "0x030000")
VIRTIO_DISK = ("0000:04:00.0", "0x1af4", "0x010000")
NVIDIA_VGA = ("0000:05:00.0", "0x10de", "0x030000")
NVIDIA_3D = ("0000:05:00.0", "0x10de", "0x030200")
NVIDIA_OTHER_DISPLAY = ("0000:05:00.0", "0x10de", "0x038000")
NVIDIA_AUDIO = ("0000:05:00.1", "0x10de", "0x040300")
EMULATED = [BRIDGE, EMULATED_VGA, VIRTIO_DISK]

# bash runs a function whose name has slashes in place of the file of that
# name, so the hook keeps its own text, absolute nvidia-smi path included.
RUNNER = r"""
function /usr/bin/nvidia-smi {
    printf 'nvidia-smi %s\n' "$*" >>"$HOOK_LOG"
    [[ -e "$NVIDIA_READY" ]]
}
source "$0" "$@"
"""

LUA = r"""
package.preload.theme = function() return {} end
local anything
anything = setmetatable({}, {
    __index = function() return anything end,
    __call = function() return anything end,
})
hl = setmetatable({
    monitor = function(value)
        print("MONITOR\t" .. tostring(value.output) .. "\t" .. tostring(value.mode))
    end,
    on = function(event, callback)
        assert(event == "hyprland.start", "unexpected event: " .. tostring(event))
        callback() -- Record the startup commands; never run them here.
    end,
    exec_cmd = function(command) print("START\t" .. command) end,
}, { __index = function() return anything end })
dofile(arg[1])
"""


def require(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def tool(name: str) -> str:
    path = shutil.which(name)
    require(path, f"{name} is required; this contract is never skipped")
    assert path is not None
    return path


def pci_tree(root: Path, devices: list[tuple[str, str, str]], linked: bool = False) -> Path:
    """A stand-in for /sys/bus/pci/devices; `linked` makes entries symlinks, as sysfs has."""
    bus = root / "pci"
    bus.mkdir()
    for address, vendor, device_class in devices:
        entry = bus / address
        if linked:
            real = root / "devices" / address
            real.mkdir(parents=True)
            entry.symlink_to(real)
            entry = real
        else:
            entry.mkdir()
        (entry / "vendor").write_text(vendor + "\n")
        (entry / "class").write_text(device_class + "\n")
    return bus


@dataclass
class Outcome:
    returncode: int
    stderr: str
    log: list[str]
    session: dict[str, object] | None
    drm_device: str

    def describe(self) -> str:
        started = "no session" if self.session is None else "a session"
        return f"exit {self.returncode}, {started}, ran {self.log}, said {self.stderr.strip()!r}"


def run_hook(
    work: Path,
    bus: Path,
    *,
    drm_link: bool,
    nvidia_ready: bool,
    inherited: dict[str, str] | None = None,
    timeout_seconds: int = 1,
    ready_after_first_sleep: bool = False,
) -> Outcome:
    """Render the hook and run it as Ly would: hook, then the session command."""
    drm_device = work / "dri" / "privatestack-nvidia"
    drm_device.parent.mkdir()
    if drm_link:
        drm_device.symlink_to("/dev/null")  # a character device, as a DRM node is
    rendered = Environment(undefined=StrictUndefined, keep_trailing_newline=True).from_string(
        HOOK.read_text(encoding="utf-8")
    ).render(
        guest_desktop_hyprland_nvidia_drm_device=str(drm_device),
        guest_desktop_hyprland_nvidia_ready_timeout_seconds=timeout_seconds,
        guest_desktop_hyprland_pci_devices_root=str(bus),
    )
    lint = subprocess.run(
        [tool("shellcheck"), "-s", "bash", "-"], input=rendered, text=True, capture_output=True, check=False
    )
    require(lint.returncode == 0, f"the rendered login hook does not pass shellcheck:\n{lint.stdout}")
    hook = work / "guest-hyprland-login.sh"
    hook.write_text(rendered, encoding="utf-8")

    log = work / "hook.log"
    log.write_text("")
    ready = work / "nvidia-ready"
    if nvidia_ready:
        ready.write_text("")
    stubs = work / "bin"
    stubs.mkdir()
    sleep = stubs / "sleep"
    make_ready = ': >"$NVIDIA_READY"\n' if ready_after_first_sleep else ""
    sleep.write_text(
        "#!/bin/sh\n"
        'printf \'sleep %s\\n\' "$*" >>"$HOOK_LOG"\n'
        f"{make_ready}"
        f'exec {tool("sleep")} "$@"\n'
    )
    sleep.chmod(0o755)
    record = work / "session.json"
    session = work / "session"
    session.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "with open(os.environ['SESSION_RECORD'], 'w', encoding='utf-8') as handle:\n"
        "    json.dump({'argv': sys.argv[1:], 'env': dict(os.environ)}, handle)\n"
    )
    session.chmod(0o755)

    environment = {
        "PATH": f"{stubs}:{os.defpath}",
        "HOOK_LOG": str(log),
        "NVIDIA_READY": str(ready),
        "SESSION_RECORD": str(record),
        **(inherited or {}),
    }
    result = subprocess.run(
        [tool("bash"), "--noprofile", "--norc", "-c", RUNNER, str(hook), str(session), *SESSION_ARGV],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    started = json.loads(record.read_text(encoding="utf-8")) if record.exists() else None
    return Outcome(result.returncode, result.stderr, log.read_text().splitlines(), started, str(drm_device))


def hook_case(
    devices: list[tuple[str, str, str]] | None,
    *,
    linked: bool = False,
    spoil: Callable[[Path], None] | None = None,
    **options: Any,
) -> Outcome:
    """Run the hook on a bus that carries `devices`; None leaves the PCI root missing."""
    with tempfile.TemporaryDirectory(prefix="guest-login-without-gpu-") as temporary:
        work = Path(temporary)
        bus = work / "pci" if devices is None else pci_tree(work, devices, linked)
        if spoil is not None:
            spoil(bus)
        return run_hook(work, bus, **options)


def side_by_side(cases: dict[str, Callable[[], Outcome]]) -> dict[str, Outcome]:
    """Run the cases at the same time: every one that waits lasts a second."""
    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        running = {label: pool.submit(case) for label, case in cases.items()}
        return {label: future.result() for label, future in running.items()}


def session_of(outcome: Outcome, where: str) -> dict[str, str]:
    """The environment of the session the hook started, with its command unchanged."""
    require(outcome.session is not None and outcome.returncode == 0, f"the session did not start, {where}")
    assert outcome.session is not None
    require(outcome.session["argv"] == SESSION_ARGV, f"the session command changed, {where}")
    env = outcome.session["env"]
    assert isinstance(env, dict)
    return env


def check_session_without_the_gpu() -> None:
    """Contract 1: no NVIDIA display function means the session starts at once."""
    stale = {"AQ_DRM_DEVICES": "/dev/dri/stale", "AQ_NO_KMS_REQUIREMENT": "1"}
    cases = {
        "no NVIDIA function at all": (EMULATED, False),
        "an NVIDIA audio function only": ([*EMULATED, NVIDIA_AUDIO], False),
        "no NVIDIA function, entries linked as in sysfs": (EMULATED, True),
    }
    for label, (devices, linked) in cases.items():
        outcome = hook_case(devices, linked=linked, drm_link=False, nvidia_ready=False, inherited=stale)
        where = f"{label}: {outcome.describe()}"
        env = session_of(outcome, where)
        require(env.get(MARKER) == "absent", f"the session is not told that the GPU is absent, {where}")
        require(not [name for name in AQ if name in env],
                f"the session is still bound to the NVIDIA card: { {name: env.get(name) for name in AQ} }, {where}")
        require(outcome.log == [], f"the hook waited for a GPU that is not on the bus, {where}")


def check_gpu_present_waits_as_before() -> None:
    """Contract 2: with the NVIDIA display function on the bus nothing changes."""
    buses = {display[2]: [*EMULATED, display, NVIDIA_AUDIO] for display in (NVIDIA_VGA, NVIDIA_3D, NVIDIA_OTHER_DISPLAY)}

    # Not ready: no DRM link yet, or a link whose driver does not answer. With
    # a timeout of one second the hook may give up in its first pass, so the
    # wait itself is shown by the late GPU below.
    waiting = side_by_side({
        f"an NVIDIA function of class {device_class} {label}":
            partial(hook_case, gpu, drm_link=drm_link, nvidia_ready=False)
        for device_class, gpu in buses.items()
        for label, drm_link in (("without its DRM link", False), ("with a driver that does not answer", True))
    })
    for label, outcome in waiting.items():
        where = f"{label}: {outcome.describe()}"
        require(outcome.session is None, f"a session started before the GPU was ready, {where}")
        require(outcome.returncode == 75, f"the hook did not give up with 75, {where}")
        require(f"NVIDIA DRM device did not become ready: {outcome.drm_device}" in outcome.stderr,
                f"the hook does not say which device it waited for, {where}")
        if "driver" in label:
            require("nvidia-smi -L" in outcome.log, f"the driver was not asked, {where}")

    # Ready: the session is bound to the NVIDIA card and carries no marker.
    for device_class, gpu in buses.items():
        for inherited in ({}, {MARKER: "absent"}):
            outcome = hook_case(gpu, drm_link=True, nvidia_ready=True, inherited=inherited)
            where = f"an NVIDIA function of class {device_class}, ready: {outcome.describe()}"
            env = session_of(outcome, where)
            require(env.get("AQ_DRM_DEVICES") == outcome.drm_device and env.get("AQ_NO_KMS_REQUIREMENT") == "1",
                    f"the session is not bound to the NVIDIA card: { {name: env.get(name) for name in AQ} }, {where}")
            require(MARKER not in env, f"a session with the GPU is told that it is absent, {where}")
            require(outcome.log == ["nvidia-smi -L"], f"a ready GPU was waited for, {where}")

    # A GPU that becomes ready during the wait gets its session, not the fallback.
    outcome = hook_case(buses[NVIDIA_VGA[2]], drm_link=True, nvidia_ready=False,
                        timeout_seconds=30, ready_after_first_sleep=True)
    where = f"a GPU ready after one second: {outcome.describe()}"
    env = session_of(outcome, where)
    require(env.get("AQ_DRM_DEVICES") == outcome.drm_device and MARKER not in env,
            f"the late GPU did not get its own session, {where}")
    require(outcome.log == ["nvidia-smi -L", "sleep 1", "nvidia-smi -L"], f"the wait changed, {where}")


def check_unread_bus_is_not_absence() -> None:
    """A PCI root that cannot be read completely proves nothing: the wait stays."""
    other = "0000:05:00.0"

    def root_is_a_file(bus: Path) -> None:
        bus.write_text("0x1234\n")

    def without(name: str) -> Callable[[Path], None]:
        return lambda bus: (bus / other / name).unlink()

    network = [*EMULATED, (other, "0x1af4", "0x020000")]
    cases: dict[str, Callable[[], Outcome]] = {
        "a missing PCI root": partial(hook_case, None),
        "a PCI root that is a file": partial(hook_case, None, spoil=root_is_a_file),
        "a PCI root without devices": partial(hook_case, []),
        "a vendor that is not an identifier": partial(hook_case, [*EMULATED, (other, "unknown", "0x020000")]),
        "a class that is not an identifier": partial(hook_case, [*EMULATED, (other, "0x1af4", "network")]),
        "an empty vendor": partial(hook_case, [*EMULATED, (other, "", "0x020000")]),
        "a device without its vendor": partial(hook_case, network, spoil=without("vendor")),
        "a device without its class": partial(hook_case, network, spoil=without("class")),
    }
    outcomes = side_by_side({label: partial(case, drm_link=False, nvidia_ready=False)
                             for label, case in cases.items()})
    for label, outcome in outcomes.items():
        where = f"{label}: {outcome.describe()}"
        require(outcome.session is None, f"a bus that was not read counted as a bus without the GPU, {where}")
        require(outcome.returncode == 75, f"the wait did not stay, {where}")


def rendered_hyprland(headless: bool) -> tuple[list[str], list[tuple[str, str]]]:
    """The startup commands and the monitor rules of the rendered configuration."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
    defaults["guest_desktop_hyprland_headless_monitor"] = headless
    rendered = Environment(undefined=StrictUndefined).from_string(
        HYPRLAND.read_text(encoding="utf-8")).render(**defaults)
    with tempfile.TemporaryDirectory(prefix="guest-login-without-gpu-") as temporary:
        config = Path(temporary) / "hyprland.lua"
        config.write_text(rendered, encoding="utf-8")
        result = subprocess.run([tool("lua"), "-", str(config)], input=LUA, capture_output=True,
                                text=True, timeout=30, check=False)
    require(result.returncode == 0, f"the rendered Hyprland configuration does not run: {result.stderr}")
    starts: list[str] = []
    monitors: list[tuple[str, str]] = []
    for line in result.stdout.splitlines():
        kind, _, rest = line.partition("\t")
        if kind == "START":
            starts.append(rest)
        elif kind == "MONITOR":
            output, _, mode = rest.partition("\t")
            monitors.append((output, mode))
    return starts, monitors


def hyprctl_calls(command: str, marker: str | None) -> list[list[str]]:
    """Run a hyprctl startup command under /bin/sh, with a hyprctl that only records.

    The recording hyprctl is the only program on PATH: nothing else can start.
    Hyprland may first read a leading `[...]` as rules for the windows of the
    command and give the shell only what follows; no_exec_rules() keeps such
    a command out.
    """
    require("hyprctl" in command, f"not a hyprctl command, never run here: {command}")
    with tempfile.TemporaryDirectory(prefix="guest-login-without-gpu-") as temporary:
        work = Path(temporary)
        calls = work / "hyprctl.calls"
        calls.write_text("")
        stubs = work / "bin"
        stubs.mkdir()
        hyprctl = stubs / "hyprctl"
        hyprctl.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "with open(os.environ['HYPRCTL_CALLS'], 'a', encoding='utf-8') as handle:\n"
            "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        )
        hyprctl.chmod(0o755)
        environment = {"PATH": str(stubs), "HYPRCTL_CALLS": str(calls)}
        if marker is not None:
            environment[MARKER] = marker
        result = subprocess.run(["/bin/sh", "-c", command], env=environment, capture_output=True,
                                text=True, timeout=30, check=False)
        require(result.returncode == 0, f"the startup command failed with {marker!r}: {command}: {result.stderr}")
        return [json.loads(line) for line in calls.read_text().splitlines()]


def no_exec_rules(starts: list[str], label: str) -> None:
    """No startup command begins with `[`: Hyprland could take it for exec rules.

    A command such as `[workspace 2] kitty` has its bracketed part read as
    rules and only the rest run. A shell test written `[ ... ] || command`
    would then reach the shell as `|| command`, and nothing would run.
    """
    bracketed = [command for command in starts if command.lstrip().startswith("[")]
    require(not bracketed, f"{label} starts a command that Hyprland may read as exec rules: {bracketed}")


def check_headless_output_only_with_the_gpu() -> None:
    """Contract 3: the headless output is created unless the hook said `absent`."""
    plain_starts, plain_monitors = rendered_hyprland(False)
    no_exec_rules(plain_starts, "an ordinary guest")
    require(plain_monitors == [("", "preferred")], f"an ordinary guest lost its monitor rule: {plain_monitors}")
    require(not [command for command in plain_starts if "hyprctl" in command or MARKER in command],
            f"an ordinary guest now touches outputs at startup: {plain_starts}")

    starts, monitors = rendered_hyprland(True)
    no_exec_rules(starts, "the headless session")
    require(monitors == [("HEADLESS-0", "1920x1080@144")], f"the headless monitor rule changed: {monitors}")
    # Only a hyprctl command can create an output, and only those are run.
    creators = [command for command in starts if "hyprctl" in command]
    require(len(creators) == 1 and starts[0] == creators[0],
            f"the headless session does not start with one hyprctl command: {starts}")
    create = ["output", "create", "headless", "HEADLESS-0"]
    for marker in (None, "", "present", "ABSENT"):
        calls = hyprctl_calls(creators[0], marker)
        require(calls == [create],
                f"with {MARKER}={marker!r} the session does not create exactly its headless output: {calls}")
    calls = hyprctl_calls(creators[0], "absent")
    require(calls == [], f"a session without the GPU still creates an output: {calls}")
    require(starts[1:] == [command for command in plain_starts if command != "hypridle"],
            "the headless session and the ordinary one differ in more than the output and the idle lock")


def tasks_of(document: object) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(document, list):
        for task in document:
            if isinstance(task, dict):
                found.append(task)
                for key in ("block", "rescue", "always"):
                    found += tasks_of(task.get(key))
    return found


def check_hook_only_for_nvidia_guests() -> None:
    """Contract 4: only a guest that asks for the NVIDIA session gets the hook."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
    require(defaults["guest_desktop_hyprland_pci_devices_root"] == "/sys/bus/pci/devices",
            "the login hook does not read the guest's own PCI bus by default")
    require(defaults["guest_desktop_hyprland_nvidia_only"] is False, "the NVIDIA session became the default")
    tasks = tasks_of(yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8")))
    path = "/etc/ly/guest-hyprland-login.sh"

    def module(name: str, key: str, value: str) -> list[dict[str, Any]]:
        return [task for task in tasks if isinstance(task.get(name), dict) and task[name].get(key) == value]

    deploys = module("ansible.builtin.template", "src", HOOK.name)
    require(len(deploys) == 1 and deploys[0]["ansible.builtin.template"]["dest"] == path
            and deploys[0].get("when") == "guest_desktop_hyprland_nvidia_only",
            f"the login hook is not deployed once, only for the NVIDIA session: {deploys}")
    removals = module("ansible.builtin.file", "path", path)
    require(len(removals) == 1 and removals[0]["ansible.builtin.file"]["state"] == "absent"
            and removals[0].get("when") == "not guest_desktop_hyprland_nvidia_only",
            f"the login hook is not removed from every other guest: {removals}")
    login = [item["value"] for task in tasks if task.get("name") == "Configure Ly for the guest workstation"
             for item in task["loop"] if item["key"] == "login_cmd"]
    require(login == ["{{ '" + path + "' if guest_desktop_hyprland_nvidia_only else 'null' }}"],
            f"Ly runs the login hook under another condition: {login}")


def main() -> int:
    check_session_without_the_gpu()
    check_gpu_present_waits_as_before()
    check_unread_bus_is_not_absence()
    check_headless_output_only_with_the_gpu()
    check_hook_only_for_nvidia_guests()
    print("guest login without GPU contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
