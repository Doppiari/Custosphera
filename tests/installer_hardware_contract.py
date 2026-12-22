#!/usr/bin/env python3
"""The installer and hardware_probe accept the same computers.

The installer decides before it erases a disk; hardware_probe decides again
at the first start. This contract copies the profiles, the probe and the
planner into a disposable checkout, changes the profiles there, and asks both
sides: the real select.yml under ansible-playbook, and the real planner and
guided installer over a fixture PCI bus, read from the checkout and from the
files the live medium carries. A second copy of the PCI IDs, or a second rule, gives two answers.
"""
from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
PROFILES = "group_vars/all/hardware.yml"
RULE = "roles/hardware_probe/files/host_profiles.py"
FILTER = "roles/hardware_probe/filter_plugins/host_profiles.py"
PLANNER = "bootstrap/tools/installation_plan.py"
NITRO = ("8086:9bc4", "10de:2520", "10de:228e")
PREDATOR = ("8086:9bc4", "10de:249d", "10de:228b")
OTHER = ("8086:9bc4", "10de:9999", "10de:8888")
WIDE_DOMAIN = "10000:e1:00.0"
BUSES = {"nitro": NITRO, "predator": PREDATOR, "other": OTHER, "both": (*NITRO, *PREDATOR), "half": NITRO[:2],
         "none": ()}

PLAY = """- hosts: localhost
  gather_facts: false
  tasks:
    - name: Ask the probe about every bus
      ansible.builtin.include_tasks: ask.yml
      loop: "{{ buses | dict2items }}"
      loop_control:
        loop_var: bus
    - name: Write the answers
      ansible.builtin.copy:
        content: "{{ answers | to_json }}"
        dest: "{{ out }}"
        mode: "0600"
"""
ASK = """- name: One bus
  block:
    - name: Select
      ansible.builtin.include_role:
        name: hardware_probe
        tasks_from: select.yml
      vars:
        hardware_probe_detected_ids: "{{ bus.value }}"
    - name: Keep the profile
      ansible.builtin.set_fact:
        answers: "{{ answers | default({}) | combine({bus.key: hardware_probe_selected_host_profile}) }}"
  rescue:
    - name: Keep the refusal
      ansible.builtin.set_fact:
        answers: "{{ answers | default({}) | combine({bus.key: none}) }}"
"""
# The installer's last word before a wipe, on both routes: the plan's verdict
# and the review of an empty disk, then the guided installer itself, from its
# first page to the wipe of an occupied disk. Everything but the PCI bus is
# acceptable, so only the profiles can refuse; answers that disagree are
# "inconsistent", which no probe answer equals.
ASK_INSTALLER = """
import json, pathlib, sys
sys.path[:0] = [sys.argv[1], sys.argv[3]]
import fake_gtk
import installation_plan as planning
import installation_run as run
wizard = fake_gtk.load("wizard_without_a_display", pathlib.Path(sys.argv[1]) / "installation_wizard.py")
disk = {"type": "disk", "path": "/dev/contract0", "tran": "nvme", "size": 512 * 10**9, "ro": False,
        "rm": False, "mountpoints": [None]}
part = {"type": "part", "path": "/dev/contract0p1", "start": 2048, "size": 10**9, "fstype": "ntfs",
        "mountpoints": [None]}

class Now:
    def __init__(self, target, args=(), daemon=None):
        self.start = lambda: target(*args)

wizard.Thread = Now

def observe(root, node):
    facts = planning.disk_facts({"blockdevices": [node]}, sequence_for=lambda path: 7)
    return planning.discover(root, root, kvm_path=pathlib.Path("/dev/null"), storage_probe=lambda: facts,
                             efi_size_probe=lambda: planning.GIB)

def no_wifi():
    raise OSError

def forbidden(*_arguments, **_options):
    raise AssertionError("the contract stops at the wipe")

def guided(observed):
    # The page the installer opens on, and whether its worker reaches the wipe.
    erased = []
    def wipe(path, confirmation, *, expected):
        erased.append((path, confirmation, expected["path"]))
        raise run.TargetChanged("contract")
    window = wizard.Wizard(None, observed, wifi_factory=no_wifi, online=lambda _timeout: True, idle=lambda: None,
                           wipe=wipe, rediscover=lambda: observed, installer=forbidden, finalize=forbidden,
                           release=forbidden, boot_disk=lambda: None, describe=lambda _path: ("Disk", "nvme"),
                           boot_next=forbidden, boot_entry=forbidden)
    page = window.stack.get_visible_child_name()
    if page == "unsupported":
        # No page leads to the worker: ask it by itself.
        window.install_state = {"wipe": True, "current": None}
        window.install_worker(planning.plan(observed, wizard.PROFILE, "iso", disk["path"]), "user", "p", "r", "p")
    else:
        window.advance()
        window.advance()
        for row in window.disk_list.children:
            if row.get_activatable() and row.disk_path == disk["path"]:
                window.disk_list.select_row(row)
        window.advance()
        for key in ("password", "password2", "passphrase", "passphrase2"):
            window.entries[key].set_text("long enough")
        window.advance()
        for item in list(window.walk()):
            if isinstance(item, fake_gtk.CheckButton):
                item.click()
        window.advance()
    return page, erased == [(disk["path"],) * 3]

answers = {}
for name, root in json.loads(sys.argv[2]).items():
    root = pathlib.Path(root)
    observed = observe(root, disk)
    candidate = planning.plan(observed, "standard-workstation", "iso", disk["path"])
    support = candidate["capabilities"]["supported-computer"]
    try:
        review = planning.review_bootstrap(candidate, observed)
    except ValueError:
        review = None
    reviewed = review is not None and review["target"] == disk["path"]
    page, wiped = guided(observe(root, {**disk, "pttype": "gpt", "children": [part]}))
    verdict = (support["status"], reviewed, page, wiped)
    if verdict == ("SUPPORTED", True, "welcome", True):
        answers[name] = support["evidence"]["profile"]
    elif verdict == ("UNSUPPORTED", False, "unsupported", False) and review is None:
        answers[name] = None
    else:
        answers[name] = f"inconsistent: plan {verdict[0]}, reviewed {reviewed}, page {page}, wipe reached {wiped}"
print(json.dumps(answers))
"""
EFI_GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"installer hardware contract: {message}")


def copy_checkout(target: Path) -> None:
    for relative in ("roles/hardware_probe", "bootstrap/tools", "bootstrap/iso/live-installer"):
        shutil.copytree(ROOT / relative, target / relative, ignore=shutil.ignore_patterns("__pycache__"))
    (target / PROFILES).parent.mkdir(parents=True)
    shutil.copy(ROOT / PROFILES, target / PROFILES)
    shutil.copy(ROOT / "ansible.cfg", target / "ansible.cfg")


def probe_answers(checkout: Path, buses: dict[str, tuple[str, ...]] = BUSES,
                  override: dict[str, Any] | None = None) -> dict[str, str | None]:
    (checkout / "play.yml").write_text(PLAY, encoding="utf-8")
    (checkout / "ask.yml").write_text(ASK, encoding="utf-8")
    out = checkout / "answers.json"
    out.unlink(missing_ok=True)
    extra = {"buses": {name: list(ids) for name, ids in buses.items()}, "out": str(out)}
    if override is not None:
        extra["host_profiles"] = override
    environment = {**os.environ, "ANSIBLE_CONFIG": str(checkout / "ansible.cfg"),
                   "ANSIBLE_LOCAL_TEMP": str(checkout / "tmp"), "ANSIBLE_REMOTE_TEMP": str(checkout / "tmp"),
                   "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", "-e", f"@{checkout / PROFILES}",
         "-e", json.dumps(extra), "-e", json.dumps({"ansible_python_interpreter": sys.executable}),
         str(checkout / "play.yml")],
        cwd=checkout, env=environment, capture_output=True, text=True, check=False)
    require(result.returncode == 0 and out.is_file(), f"the probe did not run:\n{result.stdout}{result.stderr}")
    return json.loads(out.read_text(encoding="utf-8"))


def eligible_computer(root: Path) -> None:
    """Everything the installer checks besides the PCI bus, acceptable:
    64-bit UEFI with Secure Boot off, VT-x and 16 GiB of memory."""
    variables = root / "firmware/efi/efivars"
    variables.mkdir(parents=True)
    (root / "firmware/efi/fw_platform_size").write_text("64\n", encoding="utf-8")
    for variable in ("SecureBoot", "SetupMode"):
        (variables / f"{variable}-{EFI_GLOBAL}").write_bytes(bytes([6, 0, 0, 0, 0]))
    (root / "cpuinfo").write_text("processor : 0\nflags : vmx lm\n", encoding="utf-8")
    (root / "meminfo").write_text(f"MemTotal: {16 * 2**20} kB\nMemAvailable: 1024 kB\n", encoding="utf-8")
    (root / "cmdline").write_text("quiet\n", encoding="utf-8")


def buses(folder: Path) -> dict[str, str]:
    roots = {}
    for name, identities in BUSES.items():
        root = folder / name
        root.mkdir(parents=True)
        eligible_computer(root)
        for index, identity in enumerate(identities):
            # Linux gives a domain above ffff five digits (Intel VMD starts
            # at 10000). The Nitro's audio function sits there in this bus.
            address = WIDE_DOMAIN if (name, identity) == ("nitro", NITRO[-1]) else f"0000:{index:02x}:00.0"
            device = root / "bus/pci/devices" / address
            device.mkdir(parents=True)
            for key, value in zip(("vendor", "device"), identity.split(":"), strict=True):
                (device / key).write_text(f"0x{value}\n", encoding="utf-8")
        roots[name] = str(root)
    return roots


def installer_answers(tools: Path, roots: dict[str, str]) -> dict[str, str | None]:
    result = subprocess.run([sys.executable, "-B", "-c", ASK_INSTALLER, str(tools), json.dumps(roots),
                             str(ROOT / "bootstrap/tests")],
                            capture_output=True, text=True, check=False)
    require(result.returncode == 0, f"the installer did not answer:\n{result.stderr}")
    return json.loads(result.stdout)


def medium(checkout: Path, target: Path) -> Path:
    """The tools and platform files as they lie on the live medium."""
    shutil.copytree(checkout / "bootstrap/tools", target / "tools")
    subprocess.run([sys.executable, "-I", str(checkout / "bootstrap/iso/live-installer/platform-files.py"),
                    str(checkout), str(target / "platform")], check=True)
    return target / "tools"


def same_answers(change: Callable[[dict[str, Any]], None], expected: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory(prefix="custosphera-hardware-") as temporary:
        checkout = Path(temporary) / "checkout"
        copy_checkout(checkout)
        data = yaml.safe_load((checkout / PROFILES).read_text(encoding="utf-8"))
        change(data["host_profiles"])
        (checkout / PROFILES).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        roots = buses(Path(temporary) / "buses")
        wanted = {name: expected.get(name) for name in BUSES}
        answers = {
            "hardware_probe": probe_answers(checkout),
            "the installer in a checkout": installer_answers(checkout / "bootstrap/tools", roots),
            "the installer on the medium": installer_answers(medium(checkout, Path(temporary) / "medium"), roots),
        }
        for side, given in answers.items():
            require(given == wanted, f"{side} answers {given}, expected {wanted}")


def unchanged(_profiles: dict[str, Any]) -> None:
    pass


def replaced(profiles: dict[str, Any]) -> None:
    profiles["nitro-3060"]["vfio_ids"] = list(OTHER[1:])


def added(profiles: dict[str, Any]) -> None:
    profiles["other-laptop"] = {**profiles["nitro-3060"], "label": "Other laptop", "vfio_ids": list(OTHER[1:])}


def removed(profiles: dict[str, Any]) -> None:
    del profiles["predator-3070"]


CASES: Sequence[tuple[Callable[[dict[str, Any]], None], dict[str, str]]] = (
    (unchanged, {"nitro": "nitro-3060", "predator": "predator-3070"}),
    (replaced, {"other": "nitro-3060", "predator": "predator-3070", "both": "predator-3070"}),
    (added, {"nitro": "nitro-3060", "predator": "predator-3070", "other": "other-laptop"}),
    (removed, {"nitro": "nitro-3060", "both": "nitro-3060"}),
)


def same_memory_minimum() -> None:
    """`hyperlabctl doctor --hardware` and the installer draw one line."""
    script = ("import sys\n"
              "sys.path[:0] = sys.argv[1:]\n"
              "import pathlib, tempfile\n"
              "import installation_plan as planning\n"
              "from hyperlabctl import hardware\n"
              "facts = hardware.read_host(pathlib.Path(tempfile.mkdtemp()))\n"
              "minimum = planning.MIN_MEMORY_BYTES // 2**20\n"
              "for memory, refused in ((minimum - 1, True), (minimum, False)):\n"
              "    status, = [item['status'] for item in hardware.assess({**facts, 'memory_mb': memory})\n"
              "               if item['id'] == 'memory']\n"
              "    assert (status == 'fail') is refused, (memory, status)\n")
    result = subprocess.run([sys.executable, "-B", "-c", script, str(ROOT / "bootstrap/tools"),
                             str(ROOT / "tools/hyperlabctl")], capture_output=True, text=True, check=False)
    require(result.returncode == 0, f"the two memory minimums differ:\n{result.stderr}")


def invalid_policy(case: str) -> None:
    """Ansible may have collapsed duplicate keys before a filter sees the values."""
    with tempfile.TemporaryDirectory(prefix="custosphera-policy-") as temporary:
        root = Path(temporary)
        checkout = root / "checkout"
        copy_checkout(checkout)
        path = checkout / PROFILES
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        profiles = data["host_profiles"]
        nitro = profiles["nitro-3060"]
        if case == "duplicate key":
            # The last pair would match a bus missing the audio function.
            text = path.read_text(encoding="utf-8").replace(
                '      - "10de:228e"', '      - "10de:228e"\n    vfio_ids: ["10de:2520", "8086:9bc4"]')
        else:
            if case == "repeated ID":
                nitro["vfio_ids"] = [NITRO[1], NITRO[1]]
            elif case == "one ID":
                nitro["vfio_ids"] = [NITRO[1]]
            elif case == "disabled with IDs":
                profiles["no-gpu-passthrough"]["vfio_ids"] = list(OTHER[1:])
            elif case == "invalid boolean":
                profiles["predator-3070"]["gpu_passthrough"] = "false"
            else:
                raise AssertionError(case)
            text = yaml.safe_dump(data, sort_keys=False)
        path.write_text(text, encoding="utf-8")
        roots = buses(root / "buses")
        cases = {name: BUSES[name] for name in ("nitro", "half", "predator")}
        refused = dict.fromkeys(cases)
        probe = probe_answers(checkout, cases)
        planner = installer_answers(checkout / "bootstrap/tools", {key: roots[key] for key in cases})
        export = subprocess.run(
            [sys.executable, "-I", str(checkout / "bootstrap/iso/live-installer/platform-files.py"),
             str(checkout), str(root / "platform")], capture_output=True, check=False)
        require(probe == refused and planner == refused and export.returncode != 0,
                f"{case}: probe {probe}, planner {planner}, export {export.returncode}")


def profiles_given_on_the_command_line() -> None:
    """The first start takes its profiles from the reviewed file only: a set
    given by extra variables would decide there and not in the installer."""
    with tempfile.TemporaryDirectory(prefix="custosphera-override-") as temporary:
        checkout = Path(temporary) / "checkout"
        copy_checkout(checkout)
        cases = {name: BUSES[name] for name in ("nitro", "predator", "other")}
        reviewed = probe_answers(checkout, cases)
        require(reviewed == {"nitro": "nitro-3060", "predator": "predator-3070", "other": None},
                f"the reviewed profiles answer {reviewed}")
        profiles = yaml.safe_load((checkout / PROFILES).read_text(encoding="utf-8"))["host_profiles"]
        replaced(profiles)
        given = probe_answers(checkout, cases, override=profiles)
        require(given == dict.fromkeys(cases), f"profiles from extra variables answer {given}")


def redirected_policy(kind: str) -> None:
    """The profiles are one regular file with one name. A link in its place,
    or a second name for it, is refused where the unchanged copy is read."""
    with tempfile.TemporaryDirectory(prefix="custosphera-redirect-") as temporary:
        root = Path(temporary)
        checkout = root / "checkout"
        copy_checkout(checkout)
        path = checkout / PROFILES
        if kind == "symbolic link":
            path.rename(root / "elsewhere.yml")
            path.symlink_to(root / "elsewhere.yml")
        elif kind == "second name":
            os.link(path, root / "second-name.yml")
        else:
            raise AssertionError(kind)
        cases = {name: BUSES[name] for name in ("nitro", "predator")}
        roots = buses(root / "buses")
        refused = dict.fromkeys(cases)
        probe = probe_answers(checkout, cases)
        planner = installer_answers(checkout / "bootstrap/tools", {key: roots[key] for key in cases})
        require(probe == refused and planner == refused, f"{kind}: probe {probe}, planner {planner}")


# Appended to a copy of the rule: it leaves a mark if the copy ever runs.
SUBSTITUTE = "\nimport pathlib as _substitute\n_substitute.Path({marker!r}).write_text('ran')\n"


def redirected_rule(kind: str) -> None:
    """The rule is one regular file with one name too. A substituted rule
    behind a link, in place of the file or of its directory, never runs on
    either side; a second name for the reviewed rule is refused as well."""
    with tempfile.TemporaryDirectory(prefix="custosphera-rule-") as temporary:
        root = Path(temporary)
        checkout = root / "checkout"
        copy_checkout(checkout)
        path = checkout / RULE
        marker = root / "substitute-ran"
        substitute = path.read_text(encoding="utf-8") + SUBSTITUTE.format(marker=str(marker))
        if kind == "symbolic link":
            (root / "elsewhere.py").write_text(substitute, encoding="utf-8")
            path.unlink()
            path.symlink_to(root / "elsewhere.py")
        elif kind == "linked directory":
            elsewhere = root / "elsewhere"
            shutil.copytree(path.parent, elsewhere)
            (elsewhere / path.name).write_text(substitute, encoding="utf-8")
            shutil.rmtree(path.parent)
            path.parent.symlink_to(elsewhere)
        elif kind == "second name":
            os.link(path, root / "second-name.py")
        else:
            raise AssertionError(kind)
        cases = {name: BUSES[name] for name in ("nitro", "predator")}
        roots = buses(root / "buses")
        refused = dict.fromkeys(cases)
        probe = probe_answers(checkout, cases)
        planner = installer_answers(checkout / "bootstrap/tools", {key: roots[key] for key in cases})
        export = subprocess.run(
            [sys.executable, "-I", str(checkout / "bootstrap/iso/live-installer/platform-files.py"),
             str(checkout), str(root / "platform")], capture_output=True, check=False)
        require(not marker.exists(), f"rule {kind}: the substituted rule ran")
        require(probe == refused and planner == refused and export.returncode != 0,
                f"rule {kind}: probe {probe}, planner {planner}, export {export.returncode}")


def replaced_while_read(kind: str) -> None:
    """The first start parses the bytes of the file it opened, component by
    component, without following a link. Here the file, or its directory,
    becomes a link to an identical copy at the moment something is opened:
    a reader that checks the name first and opens it afterwards accepts it."""
    with tempfile.TemporaryDirectory(prefix="custosphera-replaced-") as temporary:
        root = Path(temporary).resolve()
        checkout = root / "checkout"
        copy_checkout(checkout)
        spec = importlib.util.spec_from_file_location("host_profiles_under_test", checkout / FILTER)
        assert spec is not None and spec.loader is not None
        rule = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rule)
        path = checkout / PROFILES
        role = str(checkout / "roles/hardware_probe")
        profiles = rule.shared_rule().parse_profiles(path.read_bytes(), exported=False)
        require(rule.reviewed_host_profiles(profiles, role) is True, "the unchanged policy file is refused")
        moved = root / "moved"
        target = path if kind == "file" else path.parent
        replaced: list[bool] = []
        real_os_open, real_io_open = os.open, io.open

        def replace(name: object) -> None:
            # A descriptor is an open file already: os.fdopen of the rule passes one.
            if replaced or isinstance(name, int) or Path(os.fspath(name)).name not in {target.name, path.name}:  # type: ignore[arg-type]
                return
            replaced.append(True)
            target.rename(moved)
            target.symlink_to(moved)

        def os_open(name: Any, *arguments: Any, **options: Any) -> int:
            replace(name)
            return real_os_open(name, *arguments, **options)

        def io_open(name: Any, *arguments: Any, **options: Any) -> Any:
            replace(name)
            return real_io_open(name, *arguments, **options)

        with patch.object(os, "open", os_open), patch.object(io, "open", io_open):
            try:
                accepted = rule.reviewed_host_profiles(profiles, role)
            except (OSError, ValueError):
                accepted = False
        require(bool(replaced), f"{kind}: nothing was replaced, the fixture proves nothing")
        require(path.read_bytes() == (moved if kind == "file" else moved / path.name).read_bytes(),
                f"{kind}: the copy differs")
        require(accepted is False, f"{kind}: the probe accepted a policy file replaced by a link while it read it")


def one_policy_reader() -> None:
    """The planner and the probe's filter both read the rule file before they
    can run it, so each carries its own `policy_bytes` and `load_rule`. Both
    must stay the same functions; the filter keeps no rule of its own, and
    reads every policy file through them."""
    def functions(relative: str) -> dict[str, ast.FunctionDef]:
        tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
        found = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
        require(len({node.name for node in found}) == len(found), f"{relative} defines a function twice")
        return {node.name: node for node in found}

    planner, probe = functions(PLANNER), functions(FILTER)
    for name in ("policy_bytes", "load_rule"):
        require(name in planner and name in probe, f"{name} is missing on one side")
        require(ast.dump(planner[name]) == ast.dump(probe[name]),
                f"the planner and the probe differ in {name}")
    require(set(probe) == {"policy_bytes", "load_rule", "shared_rule", "reviewed_host_profiles",
                           "matching_host_profiles"}, f"the probe's filter defines {sorted(probe)}")
    rule = functions(RULE)
    require(not set(rule) & {"policy_bytes", "load_rule", "reviewed_host_profiles"},
            "the shared rule reads files itself")
    for name in ("shared_rule", "reviewed_host_profiles"):
        calls = {node.func.id for node in ast.walk(probe[name])
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        attributes = {node.attr for node in ast.walk(probe[name]) if isinstance(node, ast.Attribute)}
        require("policy_bytes" in calls and not attributes & {"read_bytes", "read_text", "open"},
                f"{name} opens a policy file by name")


INVALID = ("duplicate key", "repeated ID", "one ID", "disabled with IDs", "invalid boolean")
REDIRECTED = ("symbolic link", "second name")


def main() -> None:
    # Each profile set has a checkout of its own, so they run side by side.
    with ThreadPoolExecutor(max_workers=len(CASES)) as pool:
        for finished in [pool.submit(same_answers, change, expected) for change, expected in CASES]:
            finished.result()
        override = pool.submit(profiles_given_on_the_command_line)
        list(pool.map(invalid_policy, INVALID))
        list(pool.map(redirected_policy, REDIRECTED))
        list(pool.map(redirected_rule, (*REDIRECTED, "linked directory")))
        override.result()
    # These replace `os.open` for a moment, so they run with no thread beside them.
    one_policy_reader()
    for kind in ("file", "directory"):
        replaced_while_read(kind)
    same_memory_minimum()
    print(f"installer hardware contract: OK ({len(CASES)} profile sets, three readers, one memory minimum)")


if __name__ == "__main__":
    main()
