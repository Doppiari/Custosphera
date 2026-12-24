#!/usr/bin/env python3
"""The host's clock is set by one time client (problems/host-clock-was-never-set.md).

The base role enables and starts systemd-timesyncd, unless the host profile
says that another client owns the clock. This contract runs the role's own
clock tasks with the installed Ansible, over a fake systemctl that records
every call and keeps its state in files. hardware_probe accepts only the
profiles its own checkout holds, so each fake host has a checkout: a copy of
the two roles, and a hardware.yml with that host's profiles. It requires:

  1. a first run enables and starts the unit, a second one changes nothing;
  2. a check mode run calls nothing that changes the host, and on a host
     without the unit it only describes it, which no other run may do;
  3. the client comes from the profile this computer has, selected by
     hardware_probe's own checks; an unknown, ambiguous or absent computer, or
     an unknown client, refuses before the unit is touched;
  4. no role installs a time server, the isolation ruleset has no rule for
     NTP, and docs/network-flows.md names the flow.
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
UNIT = "systemd-timesyncd.service"
READS = {"show", "is-enabled", "is-active", "list-unit-files"}
# Packages and units that can answer NTP, whatever else they do.
SERVERS = {"chrony", "chronyd", "ntp", "ntpd", "ntpsec", "openntpd", "busybox-ntpd", "ntpd-rs", "ptpd", "linuxptp"}

SYSTEMCTL = r"""#!/usr/bin/env python3
import os, sys
from pathlib import Path
state = Path(os.environ["CLOCK_FIXTURE"])
words = [word for word in sys.argv[1:] if not word.startswith("-")]
with (state / "calls").open("a") as log:
    log.write(" ".join(words) + "\n")
verb, unit = words[0], words[1] if len(words) > 1 else ""
if unit != "systemd-timesyncd.service":
    sys.exit(4)
known = (state / "unit").exists()
if verb == "show":
    print("LoadState=" + ("loaded" if known else "not-found"))
    print("ActiveState=" + ("active" if (state / "active").exists() else "inactive"))
elif not known:
    sys.exit(1)
elif verb == "is-enabled":
    on = (state / "enabled").exists()
    print("enabled" if on else "disabled")
    sys.exit(0 if on else 1)
elif verb == "enable":
    (state / "enabled").touch()
elif verb == "start":
    (state / "active").touch()
else:
    sys.exit(5)
"""

# Two computers, as /proc/bus/pci/devices reports them.
PCI = ("0000\t80869b64\t0\t               0\n"
       "0100\t10de2520\t98\t        a3000000\tvfio-pci\n"
       "0101\t10DE228E\t99\t        a4000000\n")
PROFILES = {
    "this-one": {"label": "This computer", "vfio_ids": ["10de:2520", "10de:228e"]},
    "another": {"label": "Another computer", "vfio_ids": ["10de:249d", "10de:228b"]},
    "no-gpu": {"label": "A host without GPU passthrough", "vfio_ids": [], "gpu_passthrough": False},
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def profiles(**clients: object) -> dict:
    """PROFILES with the time client of some of them set."""
    return {name: {**profile, **({"time_client": clients[name.replace("-", "_")]}
                                 if name.replace("-", "_") in clients else {})}
            for name, profile in PROFILES.items()}


class Host:
    """One fake host: its checkout, its unit, its systemctl and the calls it received."""

    def __init__(self, base: Path, name: str, *, unit: bool = True) -> None:
        self.state = base / name.replace(" ", "-")
        (self.state / "bin").mkdir(parents=True)
        tool = self.state / "bin/systemctl"
        tool.write_text(SYSTEMCTL)
        tool.chmod(0o755)
        (self.state / "pci").write_text(PCI)
        (self.state / "ansible.cfg").write_text("[defaults]\n")
        self.roles = self.state / "checkout/roles"
        for role in ("base", "hardware_probe"):
            shutil.copytree(ROOT / "roles" / role, self.roles / role, ignore=shutil.ignore_patterns("__pycache__"))
        self.policy = self.state / "checkout/group_vars/all/hardware.yml"
        self.policy.parent.mkdir(parents=True)
        if unit:
            (self.state / "unit").touch()

    def run(self, *, check: bool = False, host_profiles: dict = PROFILES,
            **variables: object) -> tuple[bool, int, list[str], str]:
        """(succeeded, changed tasks, systemctl calls, output) of the role's tasks."""
        log = self.state / "calls"
        log.write_text("")
        self.policy.write_text(yaml.safe_dump({"host_profiles": host_profiles}, sort_keys=False))
        given = {"host_profile": "auto",
                 "base_timesyncd_unit_path": str(self.state / "unit"),
                 "base_pci_devices_path": str(self.state / "pci"), **variables}
        play = self.state / "play.yml"
        play.write_text(yaml.safe_dump([{
            "name": "Run the clock tasks", "hosts": "localhost", "gather_facts": False,
            "vars_files": [str(self.policy)], "vars": given,
            "tasks": [{"name": "Clock", "ansible.builtin.include_role": {"name": "base", "tasks_from": "clock"}}],
        }]))
        env = {**os.environ, "PATH": f"{self.state / 'bin'}:{os.environ['PATH']}",
               "CLOCK_FIXTURE": str(self.state), "ANSIBLE_ROLES_PATH": str(self.roles),
               "ANSIBLE_CONFIG": str(self.state / "ansible.cfg"), "ANSIBLE_STDOUT_CALLBACK": "ansible.builtin.default",
               "ANSIBLE_NOCOLOR": "1", "ANSIBLE_PYTHON_INTERPRETER": sys.executable,
               "ANSIBLE_LOCAL_TEMP": str(self.state / "local"), "ANSIBLE_REMOTE_TEMP": str(self.state / "remote")}
        result = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", *(["--check"] if check else []), str(play)],
            capture_output=True, text=True, env=env, cwd=self.state, check=False)
        output = result.stdout + result.stderr
        recap = re.search(r"^localhost\s*:.*\bchanged=(\d+)", output, re.M)
        require(recap is not None, f"the clock tasks did not run:\n{output}")
        return result.returncode == 0, int(recap.group(1)), log.read_text().splitlines(), output

    def synchronizes(self) -> tuple[bool, bool]:
        return (self.state / "enabled").exists(), (self.state / "active").exists()


def writes(calls: list[str]) -> list[str]:
    return [call for call in calls if call.split()[0] not in READS]


def check_role_runs_it() -> None:
    tasks = yaml.safe_load((ROOT / "roles/base/tasks/main.yml").read_text())
    imports = [number for number, task in enumerate(tasks)
               if task.get("ansible.builtin.import_tasks") == "clock.yml"]
    require(len(imports) == 1 and set(tasks[imports[0]]) == {"name", "ansible.builtin.import_tasks"},
            "the base role does not always run its clock tasks")
    stamp = [task["name"] for task in tasks].index("Record that the base brick landed")
    require(imports[0] < stamp, "the base brick is stamped before the clock is set up")
    defaults = yaml.safe_load((ROOT / "roles/base/defaults/main.yml").read_text())
    require(defaults.get("base_timesyncd_unit_path") == f"/usr/lib/systemd/system/{UNIT}",
            "the role looks for another unit")
    require(defaults.get("base_pci_devices_path") == "/proc/bus/pci/devices", "the role reads other PCI identities")


def check_playbooks_run_it() -> None:
    """A normal run of every playbook with the base role reaches the clock.

    Ansible itself lists what it would run, so a tag that hides the task is
    seen wherever it is set: on the task, the import, the role or the play.
    """
    def listed(playbook: str) -> tuple[str, bool]:
        result = subprocess.run(["ansible-playbook", "--list-tasks", "-i", "inventory.ini", f"playbooks/{playbook}"],
                                capture_output=True, text=True, cwd=ROOT, check=False)
        require(result.returncode == 0, f"{playbook} cannot be listed: {result.stderr}")
        return playbook, "base : Keep the host clock synchronized\t" in result.stdout

    with ThreadPoolExecutor(max_workers=4) as pool:
        for playbook, found in pool.map(listed, ("foundation.yml", "lab.yml", "v1-host.yml", "kvm-host.yml")):
            require(found, f"a normal run of playbooks/{playbook} skips the clock")


def check_apply(base: Path) -> None:
    host = Host(base, "fresh")
    ok, changed, calls, output = host.run(check=True)
    require(ok and changed == 1 and not writes(calls), f"a check mode run did not only preview: {calls}\n{output}")
    require(host.synchronizes() == (False, False), "a check mode run changed the host")

    ok, changed, calls, output = host.run()
    require(ok, f"the first apply failed:\n{output}")
    enabled, active = host.synchronizes()
    require(enabled, "systemd-timesyncd is not enabled: the next boot has no time client")
    require(active, "systemd-timesyncd is not started: the clock waits for a reboot")
    require(changed == 1, f"the first apply reports {changed} changes, not one")
    ok, changed, calls, output = host.run()
    require(ok and changed == 0 and not writes(calls), f"the second apply is not changed=0: {calls}\n{output}")


def check_without_the_unit(base: Path) -> None:
    host = Host(base, "bare", unit=False)
    ok, changed, calls, output = host.run(check=True)
    require(ok and changed == 0 and calls == [], f"a check mode run without the unit did not only describe: {output}")
    require("Check mode: systemd-timesyncd is not installed" in output, "the missing unit is not said")
    ok, _, _, output = host.run()
    require(not ok, f"a run that changes the host passed over a missing time client:\n{output}")


def check_owner(base: Path) -> None:
    def attempt(label: str, **variables: object) -> tuple[bool, bool, str]:
        host = Host(base, label)
        ok, _, calls, output = host.run(**variables)
        require(bool(writes(calls)) == all(host.synchronizes()) == any(host.synchronizes()),
                f"{label}: the unit was left half configured")
        return ok, any(host.synchronizes()), output

    # Every case is a host of its own, so they run side by side.
    accepted = (
        ("the profile here names another client", {"host_profiles": profiles(this_one="other")}, False),
        ("another computer names another client", {"host_profiles": profiles(another="other")}, True),
        ("the profile names timesyncd", {"host_profiles": profiles(this_one="systemd-timesyncd")}, True),
        ("a host without GPU names another client", {"host_profiles": profiles(no_gpu="other")}, True),
        ("that host is selected by name",
         {"host_profiles": profiles(no_gpu="other"), "host_profile": "no-gpu"}, False),
        ("a host without GPU selected by name", {"host_profile": "no-gpu"}, True),
        ("a GPU host selected by name", {"host_profile": "this-one"}, True))
    # A second profile complete here too: it shares the GPU with this-one.
    twin = {"twin": {"label": "A twin", "vfio_ids": ["10de:2520", "8086:9b64"]}}
    refused = (
        ("a misspelt client", {"host_profiles": profiles(this_one="systemd-timesynd")}, "time_client"),
        ("an empty client", {"host_profiles": profiles(this_one="")}, "time_client"),
        ("a null client", {"host_profiles": profiles(this_one=None)}, "time_client"),
        ("no matching profile", {"host_profiles": {"another": PROFILES["another"]}}, "found none"),
        ("half of a profile", {"host_profiles": {"another": {
            "label": "Another computer", "vfio_ids": ["10de:2520", "10de:249d"]}}}, "found none"),
        ("two matching profiles that agree", {"host_profiles": {**PROFILES, **twin}}, "found this-one, twin"),
        ("two matching profiles that disagree", {"host_profiles": {**profiles(this_one="other"), **twin}},
         "found this-one, twin"),
        ("a named profile whose devices are absent", {"host_profile": "another"}, "this computer does not have"),
        ("a profile that does not exist", {"host_profile": "nitro"}, "Unknown host_profile=nitro"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = {label: pool.submit(attempt, label, **variables) for label, variables, _ in (*accepted, *refused)}

    for label, _, starts in accepted:
        ok, started, output = runs[label].result()
        require(ok, f"{label}: the role failed:\n{output}")
        require(started is starts, f"{label}: systemd-timesyncd {'started' if started else 'did not start'}")
        require(starts or "another time client" in output, f"{label}: the role does not say who owns the clock")
    for label, _, reason in refused:
        ok, started, output = runs[label].result()
        require(not ok and not started, f"{label} was accepted:\n{output}")
        require(reason in " ".join(output.split()), f"{label} was refused without naming the cause:\n{output}")


def check_pci_reading() -> None:
    """On this machine the file the role reads names the devices sysfs names."""
    listed, sysfs = Path("/proc/bus/pci/devices"), Path("/sys/bus/pci/devices")
    if not listed.exists() or not sysfs.is_dir():
        print("Host clock sync contract: PCI comparison SKIPPED, this machine has no PCI bus")
        return
    role = {f"{line.split()[1][:4]}:{line.split()[1][4:]}".lower() for line in listed.read_text().splitlines()}
    kernel = {f"{(device / 'vendor').read_text().strip()[2:]}:{(device / 'device').read_text().strip()[2:]}".lower()
              for device in sysfs.iterdir()}
    require(role == kernel, f"/proc/bus/pci/devices and sysfs disagree: {sorted(role ^ kernel)}")


def scalars(value: object) -> list[str]:
    if isinstance(value, dict):
        return [found for item in value.items() for part in item for found in scalars(part)]
    if isinstance(value, list):
        return [found for item in value for found in scalars(item)]
    return [value] if isinstance(value, str) else []


def check_no_server() -> None:
    paths = [path for place in ("roles", "playbooks", "group_vars", "host_vars")
             for path in sorted((ROOT / place).rglob("*.yml"))]
    for path in paths:
        for document in yaml.safe_load_all(path.read_text()):
            named = {text.removesuffix(".service") for text in scalars(document)} & SERVERS
            require(not named, f"{path.relative_to(ROOT)} names a time server: {sorted(named)}")

    networks = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    ruleset = jinja2.Template((ROOT / "roles/lab_isolation/templates/lab-isolation.nft.j2").read_text()).render(
        lab_isolation_guest_networks=networks["network_domains"] + networks["lab_host_networks"],
        lab_isolation_table="inet lab_isolation", lab_isolation_lab_bridge="virbr-fixture")
    rules = [line.split("#")[0] for line in ruleset.splitlines()]
    require(any("dport 53" in rule for rule in rules), "the isolation ruleset was not rendered")
    require(not any(re.search(r"\b(123|ntp)\b", rule) for rule in rules), "the isolation ruleset has a rule for NTP")

    page = (ROOT / "docs/network-flows.md").read_text()
    section = re.search(r"^## The host to the internet\n(.*?)(?=^## )", page, re.M | re.S)
    require(section is not None and "UDP 123" in section.group(1) and "systemd-timesyncd" in section.group(1),
            "docs/network-flows.md does not name the host's time client flow")


def main() -> int:
    check_role_runs_it()
    check_playbooks_run_it()
    check_pci_reading()
    check_no_server()
    with tempfile.TemporaryDirectory(prefix="hyperlab-clock-") as temporary:
        # hardware_probe follows no link on the way to its policy.
        base = Path(temporary).resolve()
        check_apply(base)
        check_without_the_unit(base)
        check_owner(base)
    print("Host clock sync contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
