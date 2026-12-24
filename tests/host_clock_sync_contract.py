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
     NTP, and docs/network-flows.md names the flow;
  5. an empty wired port does not keep the clock from being set: where the
     installer's wired file exists the role adds one drop-in and has networkd
     read it once, elsewhere it writes nothing, it never restarts a network
     service, and it says so when networkd still calls the computer offline.
     The installer writes the same setting.

The fake networkctl answers like networkd: it reads the network files itself,
at its start and at a reload, and works out from them what is online.
"""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
UNIT = "systemd-timesyncd.service"
READS = {"show", "is-enabled", "is-active", "list-unit-files", "networkctl list"}
# All that the clock tasks may ask of systemd: nothing restarts a network.
ALLOWED = {f"enable {UNIT}", f"start {UNIT}", "networkctl reload"}
WIRED = "20-wired.network"
DROPIN = f"{WIRED}.d/50-custosphera-online.conf"
# The wired file as the installer wrote it until 2026-12-24.
OLD_WIRED = "[Match]\nName=en*\n\n[Network]\nDHCP=yes\n"
# Words of the two messages that the names of their tasks do not have.
OFFLINE = "still calls this computer offline, because of"
SILENT = "it reads the wired drop-in when it next starts"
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
if unit.removesuffix(".service") in ("systemd-networkd", "iwd"):
    print("LoadState=loaded\nActiveState=active")
    sys.exit(0)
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

# networkd on a computer with an empty wired port and a routable Wi-Fi link
# that belongs to iwd. RequiredForOnline= follows systemd.network(5): a boolean,
# or a range of operational states; the link is online inside the range.
NETWORKCTL = r"""#!/usr/bin/env python3
import configparser, json, os, sys
from pathlib import Path
state = Path(os.environ["CLOCK_FIXTURE"])
words = [word for word in sys.argv[1:] if not word.startswith("-")]
if words != ["start"]:
    with (state / "calls").open("a") as log:
        log.write("networkctl " + " ".join(words) + "\n")
STATES = ["missing", "off", "no-carrier", "dormant", "degraded-carrier", "carrier", "degraded", "enslaved", "routable"]
wired, loaded = state / "network/20-wired.network", state / "loaded.json"
if (state / "networkd-stopped").exists():
    sys.exit("Failed to connect to network service")
if words in (["start"], ["reload"]):
    if (state / "reload-refused").exists() and words == ["reload"]:
        sys.exit("Failed to reload")
    dropins = sorted(Path(f"{wired}.d").glob("*.conf"))
    required = "yes"
    for path in ([wired] if wired.is_file() else []) + dropins:
        section = ""
        for line in path.read_text().splitlines():
            if line.startswith("["):
                section = line
            elif section == "[Link]" and line.startswith("RequiredForOnline="):
                required = line.partition("=")[2]
    loaded.write_text(json.dumps({"managed": wired.is_file(), "required": required, "dropins": list(map(str, dropins))}))
elif words == ["list"]:
    now = json.loads(loaded.read_text())
    low, _, high = {"yes": "degraded:routable", "no": ""}.get(now["required"], now["required"]).partition(":")
    def online(operational):
        if not low:
            return None
        inside = STATES.index(low) <= STATES.index(operational) <= STATES.index(high or "routable")
        return "online" if inside else "offline"
    links = [{"Name": "lo", "OperationalState": "carrier", "OnlineState": None},
             {"Name": "wlan0", "OnlineState": None,
              "OperationalState": "no-carrier" if (state / "wifi-away").exists() else "routable"}]
    if now["managed"]:
        links.append({"Name": "enp7s0", "OperationalState": "no-carrier", "OnlineState": online("no-carrier"),
                      "NetworkFile": str(wired), "NetworkFileDropins": now["dropins"]})
    if (state / "another-required-link").exists():
        links.append({"Name": "usb0", "OperationalState": "no-carrier", "OnlineState": "offline",
                      "NetworkFile": "/etc/systemd/network/30-usb.network", "NetworkFileDropins": []})
    print(json.dumps({"Interfaces": links}))
else:
    sys.exit("unknown command")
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
    """One fake host: its checkout, its unit, its systemd tools and the calls they received."""

    def __init__(self, base: Path, name: str, *, unit: bool = True, wired: str | None = None) -> None:
        self.state = base / name.replace(" ", "-")
        (self.state / "bin").mkdir(parents=True)
        for tool, source in (("systemctl", SYSTEMCTL), ("networkctl", NETWORKCTL)):
            (self.state / "bin" / tool).write_text(source)
            (self.state / "bin" / tool).chmod(0o755)
        self.network = self.state / "network"
        self.network.mkdir()
        if wired is not None:
            (self.network / WIRED).write_text(wired)
        self.start_networkd()
        (self.state / "pci").write_text(PCI)
        (self.state / "ansible.cfg").write_text("[defaults]\n")
        self.roles = self.state / "checkout/roles"
        for role in ("base", "hardware_probe"):
            shutil.copytree(ROOT / "roles" / role, self.roles / role, ignore=shutil.ignore_patterns("__pycache__"))
        # An ordinary account cannot give a file to root; check_wired_ownership
        # reads who the role gives its files to.
        tasks = self.roles / "base/tasks/clock.yml"
        tasks.write_text(re.sub(r"^ +(owner|group): root\n", "", tasks.read_text(), flags=re.MULTILINE))
        self.policy = self.state / "checkout/group_vars/all/hardware.yml"
        self.policy.parent.mkdir(parents=True)
        if unit:
            (self.state / "unit").touch()

    def start_networkd(self) -> None:
        subprocess.run([str(self.state / "bin/networkctl"), "start"], check=True,
                       env={**os.environ, "CLOCK_FIXTURE": str(self.state)})

    def set(self, condition: str, on: bool = True) -> None:
        """Turn on or off one of the conditions the fake networkctl looks for."""
        if on:
            (self.state / condition).touch()
        else:
            (self.state / condition).unlink()

    def files(self) -> dict[str, str]:
        """The network configuration, by its path under /etc/systemd/network."""
        return {str(path.relative_to(self.network)): path.read_text()
                for path in sorted(self.network.rglob("*")) if not path.is_dir()}

    def online(self) -> bool:
        """Whether networkd, with the files it last read, lets the time client ask."""
        listed = subprocess.run([str(self.state / "bin/networkctl"), "list"], check=True, capture_output=True,
                                text=True, env={**os.environ, "CLOCK_FIXTURE": str(self.state)})
        states = [link["OnlineState"] for link in json.loads(listed.stdout)["Interfaces"]]
        return "online" in states or "offline" not in states

    def run(self, *, check: bool = False, host_profiles: dict = PROFILES,
            **variables: object) -> tuple[bool, int, list[str], str]:
        """(succeeded, changed tasks, systemctl calls, output) of the role's tasks."""
        log = self.state / "calls"
        log.write_text("")
        self.policy.write_text(yaml.safe_dump({"host_profiles": host_profiles}, sort_keys=False))
        given = {"host_profile": "auto",
                 "base_timesyncd_unit_path": str(self.state / "unit"),
                 "base_pci_devices_path": str(self.state / "pci"),
                 "base_wired_network_path": str(self.network / WIRED), **variables}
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
        calls = log.read_text().splitlines()
        require(set(writes(calls)) <= ALLOWED, f"the clock tasks asked systemd for more than the clock: {calls}")
        return result.returncode == 0, int(recap.group(1)), calls, output

    def synchronizes(self) -> tuple[bool, bool]:
        return (self.state / "enabled").exists(), (self.state / "active").exists()


def writes(calls: list[str]) -> list[str]:
    return [call for call in calls if call.split()[0] not in READS and call not in READS]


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
    require(defaults.get("base_wired_network_path") == f"/etc/systemd/network/{WIRED}",
            "the role looks for another wired file")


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


def link_settings(text: str) -> dict[str, str]:
    parser = configparser.ConfigParser(strict=True, interpolation=None)
    parser.optionxform = str
    parser.read_string(text)
    return dict(parser["Link"]) if parser.has_section("Link") else {}


def installed_wired_file() -> str:
    """The wired file bootstrap/installer writes, without the here-document's tabs."""
    found = re.findall(r'etc/systemd/network/20-wired\.network" <<-NET \\\n.*\n((?:\t.*\n|\n)*?)\tNET\n',
                       (ROOT / "bootstrap/installer").read_text())
    require(len(found) == 1, "the installer's wired file was not found")
    return re.sub(r"^\t+", "", found[0], flags=re.MULTILINE)


def check_wired_ownership() -> None:
    def tasks(entries: list[dict]) -> list[dict]:
        return [task for entry in entries for task in (entry, *tasks(entry.get("block", [])))]

    writers = [(module, task[module]) for task in tasks(yaml.safe_load((ROOT / "roles/base/tasks/clock.yml").read_text()))
               for module in ("ansible.builtin.file", "ansible.builtin.copy") if module in task]
    require([(module, args.get("owner"), args.get("group"), args.get("mode")) for module, args in writers]
            == [("ansible.builtin.file", "root", "root", "0755"), ("ansible.builtin.copy", "root", "root", "0644")],
            f"the network configuration is not root's alone: {writers}")


def check_wired(base: Path) -> None:
    """An empty wired port, on a computer whose Wi-Fi belongs to iwd."""
    def without_a_cable() -> None:
        host = Host(base, "wired", wired=OLD_WIRED)
        require(not host.online(), "the fixture does not show the fault")
        ok, changed, calls, output = host.run(check=True)
        require(ok and changed >= 2 and not writes(calls) and host.files() == {WIRED: OLD_WIRED} and not host.online(),
                f"a check mode run did not only describe the drop-in: {calls}\n{output}")

        ok, _, calls, output = host.run()
        require(ok, f"the first apply failed:\n{output}")
        require(set(host.files()) == {WIRED, DROPIN} and host.files()[WIRED] == OLD_WIRED,
                f"the role did not add one drop-in and nothing else: {sorted(host.files())}")
        require(calls.count("networkctl reload") == 1, f"networkd was not told once to read its files: {calls}")
        require(host.online(), "after the apply an empty wired port still makes this computer offline")
        require(OFFLINE not in output and SILENT not in output, f"the role reports a fault that is not there:\n{output}")
        # systemd-networkd-wait-online passes over a link that is not required,
        # and with no other link it waits until its timeout (problem page).
        written = link_settings(host.files()[DROPIN])
        require(written == {"RequiredForOnline": "no-carrier:routable"},
                f"a computer with a cable would wait for the network until the timeout: {written}")
        require(stat.S_IMODE((host.network / DROPIN).stat().st_mode) == 0o644, "networkd cannot read the drop-in")
        ok, changed, calls, output = host.run()
        require(ok and changed == 0 and not writes(calls), f"the second apply is not changed=0: {calls}\n{output}")

    def installed_now() -> None:
        host = Host(base, "installed now", wired=installed_wired_file())
        require(host.online(), "a new computer without a cable is offline: the installer does not say otherwise")
        ok, _, _, output = host.run()
        require(ok and host.online(), f"a new computer lost its setting:\n{output}")
        require(link_settings(host.files()[WIRED]) == link_settings(host.files()[DROPIN]),
                "the installer and the role write different settings")

    def interrupted() -> None:
        host = Host(base, "refused reload", wired=OLD_WIRED)
        host.set("reload-refused")
        ok, _, _, output = host.run()
        require(not ok, f"a refused reload was passed over:\n{output}")
        host.set("reload-refused", False)
        ok, _, calls, output = host.run()
        require(ok and calls.count("networkctl reload") == 1 and host.online(),
                f"after a refused reload the next apply does not ask again: {calls}\n{output}")

    def nothing_written(label: str, prepare: Callable[[Host], None], **variables: object) -> None:
        host = Host(base, label)
        prepare(host)
        before = host.files()
        ok, _, calls, output = host.run(**variables)
        require(ok, f"{label}: the role failed:\n{output}")
        require(host.files() == before and not (host.network / f"{WIRED}.d").exists(),
                f"{label}: the role wrote {sorted(set(host.files()) - set(before))}")
        require("networkctl reload" not in calls, f"{label}: networkd was reloaded")

    def silent() -> None:
        host = Host(base, "networkd stopped", wired=OLD_WIRED)
        host.set("networkd-stopped")
        ok, _, calls, output = host.run()
        require(ok and DROPIN in host.files() and "networkctl reload" not in calls,
                f"a stopped networkd was asked to reload, or got no drop-in: {calls}\n{output}")
        require(SILENT in output, f"a networkd that does not answer is not said:\n{output}")

    def still_offline(label: str, *conditions: str, files: dict[str, str], names: str | None) -> None:
        """names is the link the message has to name, or None where nothing is to be said."""
        host = Host(base, label)
        for path, text in files.items():
            (host.network / path).parent.mkdir(exist_ok=True)
            (host.network / path).write_text(text)
        for condition in conditions:
            host.set(condition)
        host.start_networkd()
        ok, _, _, output = host.run()
        require(ok, f"{label}: the role failed:\n{output}")
        said = re.findall(f"{OFFLINE} (.*?), although (.*?) ?has a routable address", " ".join(output.split()))
        require(said == ([(names, "wlan0")] if names else []) and (OFFLINE in output) is bool(names),
                f"{label}: the role names {said} as offline and routable:\n{output}")

    def masked(host: Host) -> None:
        (host.network / WIRED).symlink_to("/dev/null")

    def own_client(host: Host) -> None:
        (host.network / WIRED).write_text(OLD_WIRED)

    cases = (
        without_a_cable, installed_now, interrupted, silent,
        lambda: nothing_written("no wired file", lambda host: None),
        lambda: nothing_written("a masked wired file", masked),
        lambda: nothing_written("another client owns the clock", own_client, host_profiles=profiles(this_one="other")),
        lambda: still_offline("a later file requires the port", names="enp7s0", files={
            WIRED: OLD_WIRED, f"{WIRED}.d/90-own.conf": "[Link]\nRequiredForOnline=yes\n"}),
        lambda: still_offline("only another port is required", "another-required-link", files={}, names="usb0"),
        lambda: still_offline("one of two required ports is online", "another-required-link",
                              files={WIRED: OLD_WIRED}, names=None),
        lambda: still_offline("no network at all", "another-required-link", "wifi-away", files={}, names=None))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for run in [pool.submit(case) for case in cases]:
            run.result()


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
    check_wired_ownership()
    with tempfile.TemporaryDirectory(prefix="hyperlab-clock-") as temporary:
        # hardware_probe follows no link on the way to its policy.
        base = Path(temporary).resolve()
        check_apply(base)
        check_without_the_unit(base)
        check_owner(base)
        check_wired(base)
    print("Host clock sync contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
