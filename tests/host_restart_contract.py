#!/usr/bin/env python3
"""libvirt asks the running system Machines to stop when the host does.

  1. the block that roles/host_restart writes into qemu.conf holds exactly
     the reviewed settings: nothing is saved to disk, every Machine is asked,
     what still runs after the wait is forced off, and no Machine is marked
     for a start;
  2. an apply adds that block, leaves every other byte alone and starts,
     stops or reloads nothing; a second one changes nothing;
  3. a libvirt that is too old, a libvirt-guests.service that could act too,
     the same settings elsewhere in the file, a damaged block and an unusable
     wait are refused before anything is written;
  4. a check mode run says what an apply would write, also on a host that has
     no libvirt yet, and writes nothing;
  5. the brick, its prerequisite, its playbook and its documentation agree.

The role runs unchanged against a fixture, through its own path variables.
Only a copy of brick_guard loses its root ownership.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/host_restart"
# succeeded, changed tasks, output
Result = tuple[bool, int, str]
BEGIN = "# BEGIN CUSTOSPHERA HOST SHUTDOWN\n"
END = "# END CUSTOSPHERA HOST SHUTDOWN\n"
SETTINGS = {
    "auto_shutdown_try_save": '"none"',
    "auto_shutdown_try_shutdown": '"all"',
    "auto_shutdown_poweroff": '"all"',
    "auto_shutdown_wait": "120",
    "auto_shutdown_restore": "0",
}
BLOCK = BEGIN + "".join(f"{key} = {value}\n" for key, value in SETTINGS.items()) + END
# The shape of the packaged file: every key is there, commented out.
STOCK = """\
# Master configuration file for the QEMU driver.
#auto_dump_bypass_cache = 0
#auto_shutdown_try_save = "persistent"
#auto_shutdown_try_shutdown = "all"
#auto_shutdown_poweroff = "all"
#auto_shutdown_wait = 30
  # auto_shutdown_restore = 1
#auto_save_bypass_cache = 0
user = "libvirt-qemu"
"""
KVMFR = """\
# BEGIN PRIVATESTACK KVMFR CGROUP ACL
cgroup_device_acl = [
    "/dev/null",
    "/dev/kvmfr0"
]
# END PRIVATESTACK KVMFR CGROUP ACL
"""
CONF = STOCK + KVMFR
VERSION = "/usr/bin/libvirtd (libvirt) {}\n"
SHOW = ["show --property=LoadState,UnitFileState,ActiveState libvirt-guests.service"]


def unit(load: str, file_state: str, active: str = "inactive") -> str:
    return f"LoadState={load}\nActiveState={active}\nUnitFileState={file_state}\n"


DISABLED = unit("loaded", "disabled")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def make(directory: Path) -> Path:
    directory.mkdir()
    return directory


def load(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def parsed(text: str) -> dict[str, str]:
    """``key = value`` lines; a repeated key or any other line is an error."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"(\w+) = (\S+)", line)
        require(match is not None and match[1] not in values, f"unexpected line in the block: {line!r}")
        assert match is not None
        values[match[1]] = match[2]
    return values


class Host:
    """A fixture host: qemu.conf, a libvirtd and a systemctl that only answer."""

    def __init__(self, base: Path, *, version: str = VERSION.format("12.7.0"), guests: str = DISABLED,
                 conf: str = CONF, show_fails: bool = False) -> None:
        self.base = base
        self.conf, self.stamps = base / "qemu.conf", base / "bricks"
        self.libvirtd, self.systemctl = base / "libvirtd", base / "systemctl"
        base.mkdir()
        self.conf.write_bytes(conf.encode())
        for program, answer, status in ((self.libvirtd, version, 0), (self.systemctl, guests, int(show_fails))):
            program.with_suffix(".answer").write_text(answer)
            program.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >>'{program}.log'\n"
                               f"cat '{program}.answer'\nexit {status}\n")
            program.chmod(0o755)

    def run(self, *options: str, **variables: object) -> Result:
        return apply(self.base, {"fixture": (self, variables)}, *options)["fixture"]

    def calls(self, program: Path) -> list[str]:
        log = Path(f"{program}.log")
        return log.read_text().splitlines() if log.exists() else []


def apply(base: Path, hosts: dict[str, tuple[Host, dict]], *options: str) -> dict[str, Result]:
    """One run of the real role on every fixture host, each with its own files and variables."""
    guard = base / "roles/brick_guard"
    if not guard.exists():
        # The stamp belongs to root on a real host; the fixture's user is not.
        shutil.copytree(ROOT / "roles/brick_guard", guard)
        for path in guard.rglob("*.yml"):
            path.write_text(re.sub(r"^ +(owner|group): root\n", "", path.read_text(), flags=re.MULTILINE))
    bricks = load(ROOT / "group_vars/all/bricks.yml")
    inventory, play = base / "inventory.yml", base / "play.yml"
    inventory.write_text(yaml.safe_dump({"all": {"hosts": {name: {
        "ansible_connection": "local", "ansible_python_interpreter": sys.executable, **bricks,
        "brick_stamp_dir": str(host.stamps), "host_restart_qemu_conf": str(host.conf),
        "host_restart_libvirtd_bin": str(host.libvirtd), "host_restart_systemctl_bin": str(host.systemctl),
        **variables} for name, (host, variables) in hosts.items()}}}))
    play.write_text(yaml.safe_dump([{"name": "Run the host restart role", "hosts": "all", "gather_facts": False,
                                     "roles": ["host_restart"]}]))
    env = {**os.environ, "ANSIBLE_CONFIG": str(base / "ansible.cfg"), "ANSIBLE_NOCOLOR": "1",
           "ANSIBLE_FORKS": str(min(8, os.cpu_count() or 1)),
           "ANSIBLE_ROLES_PATH": f"{base / 'roles'}:{ROOT / 'roles'}",
           "ANSIBLE_STDOUT_CALLBACK": "ansible.builtin.default",
           "ANSIBLE_LOCAL_TEMP": str(base / "local"), "ANSIBLE_REMOTE_TEMP": str(base / "remote")}
    result = subprocess.run(["ansible-playbook", "-i", str(inventory), *options, str(play)],
                            capture_output=True, text=True, env=env, cwd=base, check=False, timeout=300)
    output = result.stdout + result.stderr
    results: dict[str, Result] = {}
    for name in hosts:
        recap = re.search(rf"^{name}\s*:.*\bchanged=(\d+)\s+unreachable=0\s+failed=(\d+)", output, re.MULTILINE)
        require(recap is not None, f"the role did not run on {name}:\n{output}")
        assert recap is not None
        failure = re.search(rf"^fatal: \[{name}\]: .*?^}}", output, re.MULTILINE | re.DOTALL)
        own = output if len(hosts) == 1 else failure[0] if failure else ""
        results[name] = (recap[2] == "0", int(recap[1]), own)
    require((result.returncode == 0) is all(ok for ok, _, _ in results.values()),
            f"the run and its hosts disagree:\n{output}")
    return results


def check_block() -> None:
    tasks = load(ROLE / "tasks/main.yml")
    flat = [inner for task in tasks for inner in task.get("block", [task])]
    blocks = [task["ansible.builtin.blockinfile"] for task in flat if "ansible.builtin.blockinfile" in task]
    require(len(blocks) == 1, "the role does not write exactly one block")
    defaults = load(ROLE / "defaults/main.yml")
    rendered = jinja2.Template(blocks[0]["block"], undefined=jinja2.StrictUndefined).render(**defaults)
    require(parsed(rendered) == SETTINGS, f"the block sets {parsed(rendered)}")
    require({key: value for key, value in defaults.items() if key != "host_restart_shutdown_wait"} == {
        "host_restart_qemu_conf": "/etc/libvirt/qemu.conf", "host_restart_libvirtd_bin": "/usr/bin/libvirtd",
        "host_restart_systemctl_bin": "/usr/bin/systemctl"}, "the role does not work on the host's own files")


def check_apply(base: Path) -> None:
    host = Host(base / "apply")
    host.conf.chmod(0o640)
    ok, changed, output = host.run()
    require(ok and changed > 0 and "when it next starts" in output, f"the apply failed or did not say when it counts:\n{output}")
    require(host.conf.read_bytes() == (CONF + BLOCK).encode(), "the apply changed more than its own block")
    require(host.conf.stat().st_mode & 0o777 == 0o640, "the apply changed the mode of qemu.conf")
    require((host.stamps / "host_restart").is_file(), "the brick is not recorded")
    ok, changed, output = host.run()
    require(ok and changed == 0 and "when it next starts" not in output, f"a second apply changed {changed} tasks:\n{output}")
    ok, changed, output = host.run(host_restart_shutdown_wait=90)
    require(ok and changed == 1 and host.conf.read_text() == CONF + BLOCK.replace("wait = 120", "wait = 90"),
            f"another wait did not only change its line:\n{output}")
    require(host.calls(host.systemctl) == SHOW * 3, f"the role did more than look: {host.calls(host.systemctl)}")
    require(host.calls(host.libvirtd) == ["--version"] * 3, f"libvirtd was run: {host.calls(host.libvirtd)}")


def check_accepted(base: Path) -> None:
    cases: dict[str, tuple[dict, dict]] = {
        "floor": ({"version": VERSION.format("12.5.0")}, {}),
        "two-digit-minor": ({"version": VERSION.format("12.10.0")}, {}),
        "no-unit": ({"guests": unit("not-found", "")}, {}),
        "masked-unit": ({"guests": unit("masked", "masked")}, {}),
        "shortest-wait": ({}, {"host_restart_shutdown_wait": 10}),
        "longest-wait": ({}, {"host_restart_shutdown_wait": 600}),
        # ansible-playbook -e name=value hands every value over as text.
        "wait-from-the-command-line": ({}, {"host_restart_shutdown_wait": "90"}),
    }

    hosts = {name: (Host(base / name, **fixture), variables) for name, (fixture, variables) in cases.items()}
    for name, (ok, _, output) in apply(base, hosts).items():
        host, variables = hosts[name]
        wait = variables.get("host_restart_shutdown_wait", 120)
        require(ok and host.conf.read_text() == CONF + BLOCK.replace("wait = 120", f"wait = {wait}"),
                f"{name} was not accepted: {output}")


def check_refused(base: Path) -> None:
    old, guests = "needs libvirt 12.5.0 or later", "must never both act"
    stray, damaged = "already sets {} outside", "not one whole block"
    wait = "must be a whole number of seconds from 10 to 600"
    # name: the fixture, the variables, and the sentence that explains it
    cases: dict[str, tuple[dict, dict, str]] = {
        "older-minor": ({"version": VERSION.format("12.4.9")}, {}, old),
        "older-major": ({"version": VERSION.format("11.6.0")}, {}, old),
        "no-version": ({"version": "libvirtd (libvirt)\n"}, {}, old),
        "version-then-text": ({"version": VERSION.format("12.7.0-rc1")}, {}, old),
        "guests-enabled": ({"guests": unit("loaded", "enabled")}, {}, guests),
        "guests-enabled-until-reboot": ({"guests": unit("loaded", "enabled-runtime")}, {}, guests),
        "guests-active": ({"guests": unit("loaded", "disabled", "active")}, {}, guests),
        "guests-half-answered": ({"guests": "ActiveState=inactive\n"}, {}, guests),
        "guests-unanswered": ({"show_fails": True}, {}, "non-zero return code"),
        "stray-restore": ({"conf": CONF + "auto_shutdown_restore = 1\n"}, {}, stray.format("auto_shutdown_restore")),
        "stray-bypass-cache": ({"conf": CONF + "\t auto_save_bypass_cache=1\n"}, {},
                               stray.format("auto_save_bypass_cache")),
        # libvirt also ends a line, and so a comment, at a carriage return.
        "stray-after-return": ({"conf": CONF + "# old\rauto_shutdown_wait = 5\n"}, {},
                               stray.format("auto_shutdown_wait")),
        "stray-beside-block": ({"conf": "auto_shutdown_wait = 5\n" + CONF + BLOCK}, {},
                               stray.format("auto_shutdown_wait")),
        "two-blocks": ({"conf": CONF + BLOCK + BLOCK}, {}, damaged),
        "block-without-end": ({"conf": CONF + BLOCK.replace(END, "")}, {}, damaged),
        "wait-too-short": ({}, {"host_restart_shutdown_wait": 9}, wait),
        "wait-too-long": ({}, {"host_restart_shutdown_wait": 601}, wait),
        "wait-with-unit": ({}, {"host_restart_shutdown_wait": "120s"}, wait),
        "wait-fraction": ({}, {"host_restart_shutdown_wait": 90.5}, wait),
    }

    hosts = {name: (Host(base / name, **fixture), variables) for name, (fixture, variables, _) in cases.items()}
    for name, (ok, changed, output) in apply(base, hosts).items():
        fixture, _, sentence = cases[name]
        host = hosts[name][0]
        require(not ok and changed == 0 and sentence in output, f"{name} was not refused with its reason: {output}")
        require(host.conf.read_bytes() == fixture.get("conf", CONF).encode() and not host.stamps.exists(),
                f"{name} was refused after something was written")


def check_redirected(base: Path) -> None:
    host = Host(base / "redirected")
    target = host.conf.rename(host.base / "elsewhere.conf")
    host.conf.symlink_to(target)
    ok, changed, output = host.run()
    require(not ok and changed == 0 and "is not a regular file" in output and host.conf.is_symlink()
            and target.read_text() == CONF, f"a redirected qemu.conf was accepted:\n{output}")


def check_preview(base: Path) -> None:
    host = Host(base / "preview")
    ok, changed, output = host.run("--check", "--diff")
    require(ok and changed > 0 and all(f"+{line}" in output for line in BLOCK.splitlines()),
            f"a check mode run does not show the block:\n{output}")
    require(host.calls(host.systemctl) == SHOW and host.calls(host.libvirtd) == ["--version"],
            "a check mode run did not make the same checks as an apply")
    require(host.conf.read_text() == CONF and not host.stamps.exists(), "a check mode run wrote something")


def check_without_libvirt(base: Path) -> None:
    bare = Host(base / "bare")
    bare.libvirtd.unlink()
    bare.conf.unlink()
    ok, changed, output = bare.run("--check")
    require(ok and changed == 0 and "libvirt is not installed yet" in output and "waits 120 s" in output,
            f"a check mode run without libvirt does not say what an apply writes:\n{output}")
    require(not bare.conf.exists() and not bare.stamps.exists() and not bare.calls(bare.systemctl),
            "a check mode run without libvirt did more than describe")
    ok, _, output = bare.run("--check", host_restart_shutdown_wait=9)
    require(not ok, f"a check mode run without libvirt accepted an unusable wait:\n{output}")
    ok, changed, output = bare.run()
    require(not ok and changed == 0 and not bare.conf.exists() and not bare.stamps.exists(),
            f"an apply passed over a missing libvirt:\n{output}")


def check_brick() -> None:
    bricks = load(ROOT / "group_vars/all/bricks.yml")
    require(bricks["brick_requires"].get("host_restart") == ["kvm_host"]
            and bricks["brick_playbooks"].get("host_restart") == "playbooks/host-restart.yml",
            "the host restart brick is not in the graph")
    plays = load(ROOT / "playbooks/host-restart.yml")
    require(len(plays) == 1 and plays[0]["hosts"] == "hypervisor" and plays[0]["become"] is True
            and plays[0]["roles"] == [{"role": "brick_guard", "vars": {"brick_guard_brick": "host_restart"}},
                                      "host_restart"],
            "the playbook does not run the role behind its guard")
    page = (ROOT / "docs/playbooks.md").read_text(encoding="utf-8")
    narrow = page.split("\n## Narrow host reconciliation\n")[1].split("\n## ")[0]
    entry = [item for item in re.split(r"^- ", narrow, flags=re.MULTILINE) if item.startswith("`host-restart.yml`")]
    require(len(entry) == 1 and "`host_restart_shutdown_wait`" in entry[0],
            "the narrow playbooks do not describe host-restart.yml and its wait")


def main() -> int:
    check_block()
    check_brick()
    with tempfile.TemporaryDirectory(prefix="host-restart-") as directory:
        checks = (check_apply, check_without_libvirt, check_refused, check_accepted, check_redirected, check_preview)
        # Each check has its own fixture hosts, so they run side by side.
        with ThreadPoolExecutor(max_workers=4) as pool:
            for done in [pool.submit(check, make(Path(directory) / check.__name__)) for check in checks]:
                done.result()
    print("Host restart contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
