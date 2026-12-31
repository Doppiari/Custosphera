#!/usr/bin/env python3
"""The host offers Secure Boot with Microsoft's keys to the Machines that ask for it.

Every Windows Machine asks libvirt for `secure-boot` and `enrolled-keys`.
Arch's edk2-ovmf has no firmware with keys enrolled, so roles/kvm_host adds a
variable store and the descriptor that pairs it with Arch's Secure Boot
firmware.

  1. the descriptor is one libvirt accepts, declares what the pair does, and
     names Arch's Secure Boot firmware and the store the role installs; the
     reader that reviews a store refuses one without Secure Boot on or with
     other certificates; where virt-fw-vars is installed, the role's own
     command builds the store with the recorded digest and nothing else in it;
     a store already installed on this host is the same one;
  2. a domain that asks for enrolled keys, as the Windows domains of
     roles/guest do, finds this pair and no other; every other domain finds
     the firmware it finds without the descriptor;
  3. the role installs both files, owned by root and writable by nobody else;
     it builds the store only when the installed one is not the reviewed one,
     never in check mode, and in a directory it removes; check mode does not
     copy into a directory it only announced;
  4. a missing or different input (Arch's firmware, Arch's empty store) stops
     the role before it writes, and a store that was built differently stops it
     before the store and the descriptor are installed, each with a sentence;
  5. QEMU's AppArmor profile lets it read the installed store, never write it;
  6. the Windows workshop asks for the same firmware in its temporary domain.

Contracts 3 and 4 read the role's tasks and evaluate their conditions; they
do not run the role.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import itertools
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/kvm_host"
DESCRIPTOR = ROLE / "files/51-custosphera-ovmf-microsoft-keys.json"
BLOCK = "Offer Secure Boot with Microsoft's keys"
ARCH_DESCRIPTORS = Path("/usr/share/qemu/firmware")

# The features libvirt 12.7.0 knows (src/qemu/qemu_firmware.c).
FEATURES = {
    "acpi-s3", "acpi-s4", "amd-sev", "amd-sev-es", "amd-sev-snp", "intel-tdx", "enrolled-keys",
    "requires-smm", "secure-boot", "host-uefi-vars", "verbose-dynamic", "verbose-static",
}


def flash(code: str, variables: str, machines: list[str], features: list[str]) -> dict[str, Any]:
    return {
        "mapping": {"device": "flash",
                    "executable": {"filename": code, "format": "raw"},
                    "nvram-template": {"filename": variables, "format": "raw"}},
        "targets": [{"architecture": "x86_64", "machines": machines}],
        "features": features,
    }


Q35, ANY_PC = ["pc-q35-*"], ["pc-i440fx-*", "pc-q35-*"]
PLAIN = ["acpi-s3", "acpi-s4", "verbose-dynamic"]
SECURE = ["acpi-s3", "acpi-s4", "requires-smm", "secure-boot", "verbose-dynamic"]
EDK2 = "/usr/share/edk2"
# What edk2-ovmf 202608-1 installs in /usr/share/qemu/firmware.
ARCH = {
    "50-edk2-ovmf-x86_64-secure-4m.json": flash(
        f"{EDK2}/x64/OVMF_CODE.secboot.4m.fd", f"{EDK2}/x64/OVMF_VARS.4m.fd", Q35, [*SECURE, "amd-sev"]),
    "60-edk2-ovmf-microvm-4m.json": {
        "mapping": {"device": "memory", "filename": f"{EDK2}/x64/MICROVM.4m.fd"},
        "targets": [{"architecture": "x86_64", "machines": ["microvm"]}],
        "features": [],
    },
    "60-edk2-ovmf-x86_64-4m.json": flash(
        f"{EDK2}/x64/OVMF_CODE.4m.fd", f"{EDK2}/x64/OVMF_VARS.4m.fd", ANY_PC, [*PLAIN, "amd-sev"]),
    "80-edk2-ovmf-ia32-on-x86_64-secure-4m.json": flash(
        f"{EDK2}/ia32/OVMF_CODE.secboot.4m.fd", f"{EDK2}/ia32/OVMF_VARS.4m.fd", Q35, SECURE),
    "81-edk2-ovmf-ia32-on-x86_64-4m.json": flash(
        f"{EDK2}/ia32/OVMF_CODE.4m.fd", f"{EDK2}/ia32/OVMF_VARS.4m.fd", ANY_PC, PLAIN),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def module(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = loaded
    spec.loader.exec_module(loaded)
    return loaded


def render(expression: str, variables: dict[str, Any]) -> Any:
    """The value of a template, with the two Ansible extensions the role uses."""
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["dirname"] = os.path.dirname
    environment.tests["changed"] = lambda result: result["changed"]
    match = re.fullmatch(r"\{\{(.*)\}\}", expression.strip(), re.S)
    if match and "{{" not in match.group(1):
        return environment.compile_expression(match.group(1).strip(), undefined_to_none=False)(**variables)
    return environment.from_string(expression).render(**variables)


# --- 1. the descriptor and the store -----------------------------------------


def synthetic(tool: Any, variables: dict[str, bytes]) -> bytes:
    """A store in the layout of edk2 that holds these variables."""
    body = b""
    for name, data in variables.items():
        vendor, attributes = tool.VARIABLES.get(name, (tool.GLOBAL, tool.BOOT_TIME))
        title = (name + "\0").encode("utf-16-le")
        body += struct.pack("<HBxLQ16xLLL", 0x55AA, 0x3F, attributes, 0, 0, len(title), len(data))
        body += vendor.bytes_le + title + data
        body += b"\xff" * (-len(body) % 4)
    size = 0x4000
    volume = bytes(16) + tool.NV_DATA.bytes_le + struct.pack("<Q4sLH", 0x84000, b"_FVH", 0, 72)
    head = tool.AUTHENTICATED.bytes_le + struct.pack("<LBB6x", size, 0x5A, 0xFE)
    return volume.ljust(72, b"\0") + (head + body).ljust(size, b"\xff")


def check_reader(tool: Any) -> None:
    """The reader against a store made here, with stand-ins for the certificates."""
    reviewed = tool.CERTIFICATES
    stand_ins = {title: f"certificate {title}".encode() for _, title, _ in reviewed}
    tool.CERTIFICATES = tuple((database, title, tool.digest(stand_ins[title])) for database, title, _ in reviewed)

    def database(name: str, change: dict[str, bytes] | None = None, owner: Any = tool.MICROSOFT) -> bytes:
        found = b""
        for held, title, _ in reviewed:
            if held == name:
                data = (change or {}).get(title, stand_ins[title])
                found += tool.X509.bytes_le + struct.pack("<LLL", 44 + len(data), 0, 16 + len(data))
                found += owner.bytes_le + data
        return found

    good = {"PK": database("PK"), "KEK": database("KEK"), "db": database("db"),
            "SecureBootEnable": b"\1", "CustomMode": b"\0"}
    without = {name: {key: value for key, value in good.items() if key != name} for name in good}
    store = synthetic(tool, good)
    refused = {
        "an empty file": b"",
        "a truncated store": store[:2000],
        "an empty store": synthetic(tool, {}),
        "no platform key": synthetic(tool, without["PK"]),
        "no exchange key": synthetic(tool, without["KEK"]),
        "Secure Boot off": synthetic(tool, {**good, "SecureBootEnable": b"\0"}),
        "Secure Boot unset": synthetic(tool, without["SecureBootEnable"]),
        "keys anyone may change": synthetic(tool, {**good, "CustomMode": b"\1"}),
        "a changed certificate": synthetic(tool, {**good, "db": database("db", {"Windows UEFI CA 2023": b"other"})}),
        "one certificate more": synthetic(tool, {**good, "db": good["db"] + database("PK")}),
        "another owner": synthetic(tool, {**good, "KEK": database("KEK", owner=tool.GLOBAL)}),
        "an unknown variable": synthetic(tool, {**good, "MokList": b"\1"}),
        "data after the last variable": store[:-1] + b"\0",
    }
    try:
        require(tool.problems(store) == [], f"contract 1: the reader refuses a good store: {tool.problems(store)}")
        for name, broken in refused.items():
            require(tool.problems(broken) != [], f"contract 1: the reader accepts {name}")
    finally:
        tool.CERTIFICATES = reviewed


def build_task() -> dict[str, Any]:
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    block = next((task for task in tasks if task["name"] == BLOCK), None)
    require(block is not None, f"contract 3: kvm_host has no block {BLOCK!r}")
    assert block is not None
    found = [task for step in block["block"] for task in step.get("block", []) if "ansible.builtin.command" in task]
    require(len(found) == 1, "contract 1: the role does not build the store with one command")
    return found[0]


def check_pair(defaults: dict[str, Any]) -> str:
    tool = module(ROOT / "tools/build_microsoft_vars.py")
    descriptor = json.loads(DESCRIPTOR.read_text())
    require(set(descriptor) == {"description", "interface-types", "mapping", "targets", "features", "tags"}
            and descriptor["interface-types"] == ["uefi"] and descriptor["mapping"]["device"] == "flash",
            "contract 1: the descriptor is not a UEFI firmware in flash")
    features = descriptor["features"]
    require(set(features) <= FEATURES and len(features) == len(set(features)),
            f"contract 1: libvirt does not know all of these features: {features}")
    require({"secure-boot", "enrolled-keys", "requires-smm"} <= set(features),
            "contract 1: the descriptor does not declare secure-boot, enrolled-keys and requires-smm")
    code, template = (descriptor["mapping"][part] for part in ("executable", "nvram-template"))
    require(code == {"filename": defaults["kvm_host_ovmf_code"], "format": "raw"}
            and code["filename"] == f"{EDK2}/x64/OVMF_CODE.secboot.4m.fd",
            f"contract 1: the descriptor does not start Arch's Secure Boot firmware: {code}")
    check_reader(tool)

    # What the named file holds, where it can be read, is judged before its name.
    named = Path(template["filename"])
    found = tool.problems(named.read_bytes()) if named.is_file() else []
    require(not found, f"contract 1: {named} does not give Secure Boot with Microsoft's keys: {'; '.join(found)}")
    require(template == {"filename": defaults["kvm_host_ovmf_microsoft_store"], "format": "raw"},
            f"contract 1: the descriptor does not name the store the role installs: {template}")
    if named.is_file():
        require(tool.digest(named.read_bytes()) == defaults["kvm_host_ovmf_microsoft_store_sha256"],
                f"contract 1: {named} is not the reviewed store")
    years = {(database, title[-4:]) for database, title, _ in tool.CERTIFICATES}
    require({("KEK", "2011"), ("KEK", "2023"), ("db", "2011"), ("db", "2023")} <= years,
            "contract 1: a Microsoft certificate of 2011 or 2023 is not among the reviewed ones")

    command = shutil.which("virt-fw-vars")
    empty = Path(defaults["kvm_host_ovmf_empty_store"])
    with tempfile.TemporaryDirectory(prefix="secure-boot-firmware-") as directory:
        argv = render(build_task()["ansible.builtin.command"]["argv"],
                      {**defaults, "kvm_host_ovmf_build": {"path": directory}})
        built = Path(directory) / "store.fd"
        require(argv[0] == "/usr/bin/virt-fw-vars" and argv[-1] == str(built)
                and argv[1:3] == ["--input", str(empty)],
                f"contract 1: the role does not build the store from Arch's empty one: {argv}")
        if command is None or not empty.is_file():
            return "store not built: virt-fw-vars or edk2-ovmf is not installed"
        run = subprocess.run([command, *argv[1:]], capture_output=True, text=True, check=False)
        require(run.returncode == 0, f"contract 1: the role's command fails: {run.stderr}")
        store = built.read_bytes()
    found = tool.problems(store)
    require(not found, f"contract 1: the role builds a store without Microsoft's Secure Boot: {'; '.join(found)}")
    require(tool.digest(store) == defaults["kvm_host_ovmf_microsoft_store_sha256"],
            "contract 1: the store the role builds is not the one its defaults record")
    return "store built with the role's command"


# --- 2. which firmware libvirt gives to which domain -------------------------


def fits(domain: dict[str, str | None], firmware: dict[str, Any]) -> bool:
    """qemuFirmwareMatchDomain of libvirt 12.7.0, for what our domains can ask."""
    features = set(firmware["features"])
    if firmware["mapping"]["device"] != "flash" and domain["nvram"] == "yes":
        return False
    if not any(target["architecture"] == "x86_64" and fnmatch.fnmatchcase(str(domain["machine"]), machine)
               for target in firmware["targets"] for machine in target["machines"]):
        return False
    for feature in ("secure-boot", "enrolled-keys"):
        # Not asked is not "no": libvirt then takes whichever comes first.
        if domain[feature] is not None and (domain[feature] == "yes") != (feature in features):
            return False
    if "requires-smm" in features:
        return domain["smm"] != "off" and domain["secure"] != "no"
    return domain["secure"] != "yes"


def select(domain: dict[str, str | None], descriptors: dict[str, dict[str, Any]]) -> str | None:
    """The first descriptor that fits, in the order of the file names."""
    return next((name for name in sorted(descriptors) if fits(domain, descriptors[name])), None)


def asked(os_element: ET.Element | None) -> dict[str, str | None]:
    require(os_element is not None, "contract 2: a domain has no <os>")
    assert os_element is not None

    def feature(name: str) -> str | None:
        node = os_element.find(f"./firmware/feature[@name='{name}']")
        return None if node is None else node.get("enabled")

    loader = os_element.find("./loader")
    return {"machine": "pc-q35-11.1", "secure-boot": feature("secure-boot"),
            "enrolled-keys": feature("enrolled-keys"), "smm": None,
            "secure": None if loader is None else loader.get("secure"), "nvram": "yes"}


def guest_domain(secure_boot: bool) -> dict[str, str | None]:
    """What the managed domain of a Machine asks, from the template itself."""
    template = (ROOT / "roles/guest/templates/domain.xml.j2").read_text()
    match = re.search(r"^  <os\b.*?^  </os>$", template, re.S | re.M)
    require(match is not None, "contract 2: the domain template has no <os>")
    assert match is not None
    text = jinja2.Template(match.group(0), undefined=jinja2.StrictUndefined).render(guest_plan={
        "requires_uefi": True, "requires_secure_boot": secure_boot, "nvram_path": "/nvram"})
    return asked(ET.fromstring(text))


def check_selection() -> str:
    ours = {DESCRIPTOR.name: json.loads(DESCRIPTOR.read_text())}
    sets = {"Arch's descriptors": ARCH}
    installed = {path.name: json.loads(path.read_text()) for path in ARCH_DESCRIPTORS.glob("*.json")}
    if installed:
        sets["the installed ones"] = installed

    windows, linux = guest_domain(True), guest_domain(False)
    lab = asked(ET.parse(ROOT / "tools/lab/hl-lab-host.xml").getroot().find("./os"))
    require((windows["secure-boot"], windows["enrolled-keys"]) == ("yes", "yes"),
            "contract 2: a managed Windows domain no longer asks for enrolled keys")
    require("yes" not in (linux["enrolled-keys"], lab["enrolled-keys"]),
            "contract 2: a Linux domain asks for enrolled keys")
    for where, before in sets.items():
        require(not set(before) & set(ours), f"contract 2: the descriptor replaces one of {where}")
        after = {**before, **ours}
        fitting = [name for name in after if fits(windows, after[name])]
        require(select(windows, before) is None and fitting == [DESCRIPTOR.name],
                f"contract 2: with {where}, a Windows domain finds {fitting}")
        for name, domain in (("a Linux Machine", linux), ("the lab host", lab)):
            require(select(domain, after) == select(domain, before) and select(domain, after) is not None,
                    f"contract 2: with {where}, {name} would now start {select(domain, after)}")
        # Every other request a domain can make.
        for machine, secure_boot, keys, smm, secure, nvram in itertools.product(
                ("pc-q35-11.1", "pc-i440fx-11.1", "microvm"), (None, "yes", "no"), (None, "yes", "no"),
                (None, "on", "off"), (None, "yes", "no"), (None, "yes")):
            domain = {"machine": machine, "secure-boot": secure_boot, "enrolled-keys": keys,
                      "smm": smm, "secure": secure, "nvram": nvram}
            chosen = select(domain, after)
            if keys == "yes":
                require(chosen in (None, DESCRIPTOR.name), f"contract 2: {domain} finds {chosen}")
            else:
                require(chosen == select(domain, before), f"contract 2: with {where}, {domain} now finds {chosen}")
    return f"selection checked on {' and '.join(sets)}"


# --- 3 and 4. the role's tasks -----------------------------------------------

FILE, COPY, STAT, ASSERT = (f"ansible.builtin.{name}" for name in ("file", "copy", "stat", "assert"))
COMMAND, TEMPFILE, DEBUG = (f"ansible.builtin.{name}" for name in ("command", "tempfile", "debug"))
KEYWORDS = {"name", "when", "loop", "register", "changed_when"}


def action(task: dict[str, Any]) -> str:
    found = [key for key in task if key not in KEYWORDS]
    require(len(found) == 1, f"contract 3: {task['name']!r} hides a failure or a change: {found}")
    return found[0]


def runs(task: dict[str, Any], variables: dict[str, Any]) -> bool:
    conditions = task.get("when", [])
    conditions = [conditions] if isinstance(conditions, str) else conditions
    return all(render("{{ " + condition + " }}", variables) for condition in conditions)


def refusal(task: dict[str, Any], variables: dict[str, Any]) -> str | None:
    if all(render("{{ " + condition + " }}", variables) for condition in task[ASSERT]["that"]):
        return None
    return task[ASSERT]["fail_msg"]


def check_role(defaults: dict[str, Any]) -> None:
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [task["name"] for task in tasks]
    require("virt-firmware" in defaults["kvm_host_packages"] and "edk2-ovmf" in defaults["kvm_host_packages"],
            "contract 3: the role does not install what it builds the store with")
    require(names.index("Install the headless KVM stack") < names.index(BLOCK)
            < names.index("Record that the kvm_host brick landed"),
            "contract 3: the firmware is offered before its packages or after the brick is recorded")
    offer = tasks[names.index(BLOCK)]
    require(set(offer) == {"name", "when", "block"}, "contract 3: the block hides a failure or a change")
    builds = [step for step in offer["block"] if "block" in step]
    require(len(builds) == 1 and set(builds[0]) == {"name", "when", "block", "always"},
            "contract 3: the store is not built in one block that cleans up")
    build = builds[0]
    steps = [(None if step is build else action(step), step) for step in offer["block"]]
    inner = [(action(step), step) for step in build["block"]]
    require([kind for kind, _ in steps] == [STAT, STAT, ASSERT, STAT, FILE, DEBUG, None, FILE, COPY],
            f"contract 3: the steps are {[kind for kind, _ in steps]}")
    require([kind for kind, _ in inner] == [TEMPFILE, COMMAND, STAT, ASSERT, COPY],
            f"contract 3: the build does not judge the store before it installs it: {[kind for kind, _ in inner]}")
    firmware, empty, judge, look, directories, announce, _, closed, descriptor = (step for _, step in steps)
    private, _, look_built, judge_built, install = (step for _, step in inner)

    # 3. what is installed and how.
    store, reviewed = defaults["kvm_host_ovmf_microsoft_store"], defaults["kvm_host_ovmf_microsoft_store_sha256"]
    for task, kind, mode in ((directories, FILE, "0755"), (install, COPY, "0644"), (closed, FILE, "0644"),
                             (descriptor, COPY, "0644")):
        arguments = task[kind]
        require((arguments["owner"], arguments["group"], arguments["mode"]) == ("root", "root", mode),
                f"contract 3: {task['name']!r} lets another user change the firmware")
    made = [render(item, defaults) for item in directories["loop"]]
    destination = render(descriptor[COPY]["dest"], defaults)
    require(directories[FILE]["state"] == "directory" and directories[FILE]["path"] == "{{ item }}"
            and {str(Path(store).parent), str(Path(destination).parent)} <= set(made),
            f"contract 3: the role makes {made}, not the directories it installs into")
    require(descriptor[COPY]["src"] == DESCRIPTOR.name and destination == f"/etc/qemu/firmware/{DESCRIPTOR.name}",
            f"contract 3: the descriptor goes to {destination}")
    built = {**defaults, "kvm_host_ovmf_build": {"path": "/private"}}
    require(install[COPY].get("remote_src") is True and render(install[COPY]["dest"], defaults) == store
            and render(install[COPY]["src"], built) == render(look_built[STAT]["path"], built) == "/private/store.fd",
            "contract 3: the store that is installed is not the one that was judged")
    require(render(look[STAT]["path"], defaults) == render(closed[FILE]["path"], defaults) == store
            and closed[FILE]["state"] == "file", "contract 3: the role looks at another file than it installs")
    require(private[TEMPFILE]["state"] == "directory" and private["register"] == "kvm_host_ovmf_build"
            and [task[FILE] for task in build["always"]]
            == [{"path": "{{ kvm_host_ovmf_build.path }}", "state": "absent"}]
            and runs(build["always"][0], built),
            "contract 3: the private directory of the build is not removed")

    # 3. what runs when.
    require(look["register"] == "kvm_host_ovmf_installed" and directories["register"] == "kvm_host_ovmf_directories",
            "contract 3: the role does not record what it finds")
    for state, stat in (("missing", {"exists": False}), ("not a file", {"exists": True, "isreg": False}),
                        ("altered", {"exists": True, "isreg": True, "checksum": "0" * 64}),
                        ("reviewed", {"exists": True, "isreg": True, "checksum": reviewed})):
        for check_mode in (False, True):
            facts = {**defaults, "ansible_check_mode": check_mode, "kvm_host_ovmf_installed": {"stat": stat}}
            wanted = {"build": state != "reviewed" and not check_mode, "announce": state != "reviewed" and check_mode,
                      "close": state == "reviewed"}
            found = {"build": runs(build, facts), "announce": runs(announce, facts), "close": runs(closed, facts)}
            require(found == wanted, f"contract 3: with a store that is {state} and check mode {check_mode}, "
                                     f"the role does {found}")
    for check_mode, changed, wanted_run in ((False, True, True), (False, False, True),
                                            (True, False, True), (True, True, False)):
        require(runs(descriptor, {"ansible_check_mode": check_mode, "kvm_host_ovmf_directories": {"changed": changed}})
                is wanted_run, f"contract 3: the descriptor is wrong when check mode is {check_mode} "
                               f"and its directory is {'new' if changed else 'there'}")
    require(not any("when" in task for task in (firmware, empty, judge, look, directories, look_built, judge_built)),
            "contract 4: a check of the inputs can be skipped")

    # 4. each input and the result, judged before anything rests on it.
    require(all(task[STAT].get("checksum_algorithm") == "sha256" for task in (empty, look, look_built)),
            "contract 4: a store is not compared by SHA-256")
    require((firmware["register"], render(firmware[STAT]["path"], defaults))
            == ("kvm_host_ovmf_firmware", defaults["kvm_host_ovmf_code"])
            and (empty["register"], render(empty[STAT]["path"], defaults))
            == ("kvm_host_ovmf_empty", defaults["kvm_host_ovmf_empty_store"])
            and look_built["register"] == "kvm_host_ovmf_built",
            "contract 4: the role judges other files than it uses")
    good = {
        "kvm_host_ovmf_firmware": {"exists": True, "isreg": True},
        "kvm_host_ovmf_empty": {"exists": True, "isreg": True,
                                "checksum": defaults["kvm_host_ovmf_empty_store_sha256"]},
        "kvm_host_ovmf_built": {"exists": True, "isreg": True, "checksum": reviewed},
    }
    facts = {**defaults, **{name: {"stat": stat} for name, stat in good.items()}}
    require(refusal(judge, facts) is None and refusal(judge_built, facts) is None,
            "contract 4: the role refuses the reviewed files")
    for name, stat in good.items():
        task = judge_built if name == "kvm_host_ovmf_built" else judge
        broken = {"missing": {"exists": False}, "not a file": {**stat, "isreg": False}}
        if "checksum" in stat:
            broken["different"] = {**stat, "checksum": "0" * 64}
        for how, wrong in broken.items():
            message = refusal(task, {**facts, name: {"stat": wrong}})
            require(message is not None and "nothing was installed" in message
                    and "tools/build_microsoft_vars.py" in message,
                    f"contract 4: {name} is {how}, and the role says {message}")


# --- 5. AppArmor -------------------------------------------------------------


def check_profile(defaults: dict[str, Any]) -> None:
    profile = module(ROOT / "tests/qemu_apparmor_contract.py")
    rules = profile.file_rules(profile.render("enforce"))
    store = defaults["kvm_host_ovmf_microsoft_store"]
    require(profile.allowed(rules, store, "r"), f"contract 5: QEMU may not read {store}")
    require(not profile.allowed(rules, store, "w"), f"contract 5: QEMU may write {store}")


# --- 6. the workshop ---------------------------------------------------------


def check_workshop() -> None:
    text = (ROOT / "docs/windows-image-workshop.md").read_text()
    section = text.split("## Temporary workshop domain", 1)[1].split("\n## ", 1)[0]
    blocks = [ET.fromstring(block) for block in re.findall(r"```xml\n(.*?)```", section, re.S)]
    found = [block for block in blocks if block.tag == "os"]
    require(len(found) == 1 and found[0].get("firmware") == "efi",
            "contract 6: the workshop does not show the firmware of its temporary domain")
    windows, workshop = guest_domain(True), asked(found[0])
    require(workshop == windows, f"contract 6: the workshop domain asks for {workshop}, a managed one for {windows}")


def main() -> int:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    built = check_pair(defaults)
    selection = check_selection()
    check_role(defaults)
    check_profile(defaults)
    check_workshop()
    print(f"windows secure boot firmware contract: OK ({built}; {selection})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
