#!/usr/bin/env python3
"""C10 creation plan and provisioning steps behind the shell's Create view (ADR 0017).

The provisioning steps are held to docs/first-machine.md twice: by literal
expectations written here, and by the ansible-playbook commands parsed out
of the document itself and compared with what the real `provision-steps`
CLI prints for Machines named as in the document. A projection that is not
exactly what the Machine record projects to is refused before any step.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools/hyperlabctl/bin/hyperlabctl"
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.errors import ContractError, Unavailable  # noqa: E402
from hyperlabctl.machine_factory import create_from_template, write_projected_vm_spec  # noqa: E402
from hyperlabctl.machine_provision import (  # noqa: E402
    PROFILE_PLAYBOOKS,
    creation_plan,
    guest_key,
    provision_steps,
)
from hyperlabctl.machine_registry import read_machine  # noqa: E402

DOC = ROOT / "docs/first-machine.md"

KEY_RAW = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
KEY_BLOB = base64.b64encode(KEY_RAW).decode()
# What `ssh-keygen -lf` prints for this key, computed here and never by
# the helper under test: unpadded base64 of the SHA-256 of the blob.
KEY_FINGERPRINT = "SHA256:" + base64.b64encode(hashlib.sha256(KEY_RAW).digest()).decode().rstrip("=")
KEY_LINE = f"ssh-ed25519 {KEY_BLOB} sid@nitro"


# What New Machine offers, Template by Template: each ready size and the
# smallest custom disk. Written here and not computed, so a rule meant for one
# Template cannot move the numbers of another.
BALANCED = {"memory_mb": "auto", "vcpus": 4}
PERFORMANCE = {"memory_mb": "auto", "vcpus": 6}
SIZES = {
    "gaming-clean": ({"balanced": {**BALANCED, "disk_gib": 100},
                      "performance": {**PERFORMANCE, "disk_gib": 100}}, 100),
    "gaming-dirty": ({"balanced": {**BALANCED, "disk_gib": 100},
                      "performance": {**PERFORMANCE, "disk_gib": 100}}, 100),
    "server-arch": ({"balanced": {**BALANCED, "disk_gib": 20}}, 2),
    "server-fedora": ({"balanced": {**BALANCED, "disk_gib": 20}}, 5),
    "workstation-dev": ({"balanced": {**BALANCED, "disk_gib": 100},
                         "performance": {**PERFORMANCE, "disk_gib": 100}}, 100),
    "workstation-personal": ({"balanced": {**BALANCED, "disk_gib": 20}}, 2),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def refuses(call, kind, text: str) -> None:
    try:
        call()
    except kind as exc:
        require(text in str(exc), f"refused for the wrong reason: {exc}")
    else:
        raise AssertionError(f"accepted what must be refused ({text})")


def prepare(root: Path) -> tuple[Path, Path, Path]:
    repo = root / "repo"
    for name in ("images", "templates"):
        shutil.copytree(ROOT / name, repo / name)
    (repo / "vm-specs").mkdir()
    for path in (repo / "templates").glob("*.md"):
        path.unlink()
    unreviewed = yaml.safe_load((repo / "templates/workstation-dev.yml").read_text())
    unreviewed["id"] = "workstation-unreviewed"
    (repo / "templates/workstation-unreviewed.yml").write_text(yaml.safe_dump(unreviewed, sort_keys=False))
    home = root / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh/hyperlab_ed25519.pub").write_text(KEY_LINE + "\n")
    # A private key beside it must never be read; make it unreadable proof.
    private = home / ".ssh/hyperlab_ed25519"
    private.write_text("PRIVATE")
    private.chmod(0)
    state = root / "state"
    return repo, home, state


# The published drafts, and the image each one's reason ends with.
DRAFTS = {"browser-disposable": "arch-browser", "server-debian": "debian-server",
          "svc-jellyfin": "debian-server", "workstation-dev-standard": "arch-dev-standard"}


def check_resolves_nothing(plan: dict, label: str) -> int:
    """No entry that cannot be created offers resources, whatever blocks it."""
    blocked = [entry for entry in plan["templates"] if not entry["creatable"]]
    for entry in blocked:
        require(entry["blocked_reason"] != "", f"{label}: {entry['id']} is blocked without a reason")
        require(entry["profiles"] == {} and entry["custom"] is None and entry["resource_profiles"] == [],
                f"{label}: {entry['id']} is blocked and still offers resources: {entry}")
    return len(blocked)


def check_blocked(repo: Path, by_id: dict[str, dict]) -> None:
    """The plan lists every Template; a draft says why and resolves nothing."""
    published = {path.stem for path in (repo / "templates").glob("*.yml")}
    require(set(by_id) == published, f"the plan lists {sorted(by_id)}, the repository has {sorted(published)}")
    drafts = {name for name in published
              if yaml.safe_load((repo / f"templates/{name}.yml").read_text())["status"] == "draft"}
    require(drafts == set(DRAFTS), f"the drafts changed: {sorted(drafts)}")
    for name, image in DRAFTS.items():
        entry = by_id[name]
        written = yaml.safe_load((repo / f"templates/{name}.yml").read_text())["draft_reason"]
        require(entry["creatable"] is False, f"{name} is a draft and can be created: {entry}")
        require(entry["blocked_reason"] == f"{written} Image {image}: not built.",
                f"{name} does not say what it waits for: {entry['blocked_reason']!r}")


def check_plan(repo: Path, home: Path) -> None:
    plan = creation_plan(repo, home=home, cpu_count=8)
    require(plan["schema"] == 1 and plan["host"] == {"vcpus": 8}, f"bad plan header: {plan}")
    require(plan["guest_key"]["available"] and plan["guest_key"]["fingerprint"] == KEY_FINGERPRINT,
            f"guest key not reported: {plan['guest_key']}")
    require("line" not in plan["guest_key"] and KEY_BLOB not in json.dumps(plan),
            "the plan carries key material; the shell needs only the fingerprint")
    by_id = {entry["id"]: entry for entry in plan["templates"]}

    check_blocked(repo, by_id)
    require(check_resolves_nothing(plan, "a good key") == len(DRAFTS) + 1,
            "more is blocked than the drafts and the unreviewed workstation")
    server = by_id["server-arch"]
    require(server["creatable"] and server["provision"] == {"profile_playbook": None, "password": False},
            f"server Template not offered as SSH-only: {server}")
    require(server["custom"] == {"memory_mb_min": 2048, "vcpus_min": 1, "vcpus_max": 8, "disk_gib_min": 2},
            f"custom limits do not come from the image: {server['custom']}")
    require(server["network_profiles"] == ["dev", "services", "lab"] and server["default_network"] == "dev",
            f"networks not from the Template: {server}")
    require(set(server["profiles"]) == {"balanced"} and server["profiles"]["balanced"]["vcpus"] == 4,
            f"profile resolution differs from the factory: {server['profiles']}")
    require(by_id["server-fedora"]["network_profiles"] == ["dev", "lab"], "Fedora allowlist lost")
    require(server["lifecycles"] == ["permanent", "disposable"] and server["default_lifecycle"] == "permanent",
            f"server lifecycles: {server['lifecycles']}")
    require(server["os"] == "Arch Linux" and by_id["server-fedora"]["os"] == "Fedora 44",
            f"the plan does not use the Machine cards' OS label: {server['os']}")

    work = by_id["workstation-dev"]
    require(work["creatable"] and work["provision"]["password"] is True
            and work["provision"]["profile_playbook"] == PROFILE_PLAYBOOKS["workstation-dev"],
            f"workstation does not ask for a password: {work}")
    require(work["custom"]["disk_gib_min"] == 100, "a workstation disk could be smaller than its image")
    require(work["device_capability"] == "vfio", "workstation device lost")

    # The personal workstation: the upstream Arch image on clean only, without
    # the GPU, with its own profile playbook and the password step.
    personal = by_id["workstation-personal"]
    require(personal["creatable"] and personal["blocked_reason"] == "",
            f"the personal workstation is not offered: {personal}")
    require(personal["image"] == "arch" and personal["os"] == "Arch Linux"
            and personal["device_capability"] == "standard"
            and personal["looking_glass_mode"] == "disabled",
            f"the personal workstation is not a standard Machine on the upstream image: {personal}")
    require(personal["network_profiles"] == ["clean"] and personal["default_network"] == "clean",
            f"the personal workstation leaves the clean network: {personal['network_profiles']}")
    require(personal["lifecycles"] == ["permanent"] and personal["default_lifecycle"] == "permanent",
            f"personal lifecycles: {personal['lifecycles']}")
    require(personal["resource_profiles"] == ["balanced", "custom"]
            and personal["default_resource_profile"] == "balanced"
            and personal["profiles"] == {"balanced": {"memory_mb": "auto", "vcpus": 4, "disk_gib": 20}},
            f"personal resource profiles: {personal['resource_profiles']} {personal['profiles']}")
    require(personal["custom"]["disk_gib_min"] == 2, "the personal custom floor is not the image's size")
    require(personal["provision"] == {"profile_playbook": "playbooks/guest-arch-personal.yml",
                                      "password": True},
            f"the personal workstation is not provisioned by its own profile: {personal['provision']}")

    # The two games Machines: the upstream Arch image, each on its own network
    # alone, with the graphics card, and a disk that holds games although the
    # image is 2 GiB.
    for network in ("clean", "dirty"):
        name = f"gaming-{network}"
        require(name in by_id, f"{name} is not offered")
        games = by_id[name]
        require(games["creatable"] and games["blocked_reason"] == "", f"{name} is not creatable: {games}")
        require(games["display_name"] == f"Gaming ({network})" and games["version"] == "1.1"
                and games["image"] == "arch" and games["os"] == "Arch Linux",
                f"{name} is not the reviewed Template on the upstream image: {games}")
        require(games["device_capability"] == "vfio" and games["looking_glass_mode"] == "linux-experimental"
                and games["network_profiles"] == [network] and games["default_network"] == network
                and games["lifecycles"] == ["permanent"],
                f"{name} offers something else than a permanent Machine with the card on {network}: {games}")
        require(games["resource_profiles"] == ["balanced", "performance", "custom"]
                and games["default_resource_profile"] == "balanced",
                f"{name} sizes: {games['resource_profiles']}")
        require(games["provision"] == {"profile_playbook": f"playbooks/guest-arch-{name}.yml",
                                       "password": True},
                f"{name} is not provisioned by its own profile: {games['provision']}")

    sizes = {name: (entry["profiles"], entry["custom"]["disk_gib_min"]) for name, entry in by_id.items()
             if name != "workstation-unreviewed" and name not in DRAFTS}
    require(set(sizes) == set(SIZES), f"the ready Templates changed: {sorted(sizes)}")
    for name, expected in SIZES.items():
        require(sizes[name] == expected, f"{name} sizes: {sizes[name]}, not {expected}")

    blocked = by_id["workstation-unreviewed"]
    require(not blocked["creatable"] and "no reviewed profile playbook" in blocked["blocked_reason"],
            f"an unreviewed workstation Template was offered: {blocked}")

    wide = {entry["id"]: entry for entry in creation_plan(repo, home=home, cpu_count=512)["templates"]}
    require(wide["server-arch"]["custom"]["vcpus_max"] == 256, "vCPU limit exceeds the factory's")
    refuses(lambda: creation_plan(repo, home=home, cpu_count=0), Unavailable, "CPU count")


def check_games_disk(repo: Path, state: Path, template: str, prefix: str) -> None:
    """The factory holds a games Machine to the disk the plan shows."""
    def create(name: str, disk: int) -> None:
        create_from_template(repo, state_home=state, template_id=template, machine_id=name,
                             owner="sid", created_at="2026-10-04T00:00:00Z",
                             looking_glass_mode="linux-experimental", resource_profile="custom",
                             memory_mb=8192, vcpus=4, disk_gib=disk)

    refuses(lambda: create(f"{prefix}-small", 99), ContractError, "disk_gib must be at least 100")
    require(not (state / f"hyperlab/machines/{prefix}-small.yml").exists(), "a refused disk left a record")
    for name, disk in ((f"{prefix}-exact", 100), (f"{prefix}-large", 250)):
        create(name, disk)
        require(read_machine(name, state_home=state)["resources"]
                == {"memory_mb": 8192, "vcpus": 4, "disk_gib": disk}, f"{name} did not get {disk} GiB")


def check_key_refusals(root: Path, repo: Path) -> None:
    cases = {
        "missing": None,
        "two keys": KEY_LINE + "\n" + KEY_LINE + "\n",
        "rsa": "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ== x\n",
        "private": "-----BEGIN OPENSSH PRIVATE KEY-----\n",
        "short": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== x\n",
    }
    for label, content in cases.items():
        home = root / f"home-{label.replace(' ', '-')}"
        (home / ".ssh").mkdir(parents=True)
        if content is not None:
            (home / ".ssh/hyperlab_ed25519.pub").write_text(content)
        plan = creation_plan(repo, home=home, cpu_count=4)
        require(not plan["guest_key"]["available"], f"{label} key accepted")
        require(all(not entry["creatable"] for entry in plan["templates"]),
                f"a Template was creatable without a valid guest key ({label})")
        check_resolves_nothing(plan, f"{label} key")
    home = root / "home-link"
    (home / ".ssh").mkdir(parents=True)
    target = root / "elsewhere.pub"
    target.write_text(KEY_LINE)
    (home / ".ssh/hyperlab_ed25519.pub").symlink_to(target)
    refuses(lambda: guest_key(home), Unavailable, "symbolic link")


UNREADABLE = "The guest key ~/.ssh/hyperlab_ed25519.pub cannot be read"


def check_unreadable_key(root: Path, repo: Path) -> None:
    """A key that cannot be read is a sentence, without errno or a full path."""
    def judge(home: Path, label: str) -> None:
        refuses(lambda: guest_key(home), Unavailable, UNREADABLE)
        plan = creation_plan(repo, home=home, cpu_count=4)
        require(plan["guest_key"] == {"available": False, "path": "~/.ssh/hyperlab_ed25519.pub",
                                      "fingerprint": None, "reason": UNREADABLE},
                f"{label}: {plan['guest_key']}")
        for entry in plan["templates"]:
            require(not entry["creatable"] and entry["blocked_reason"].startswith("The guest key ~/"),
                    f"{label}: {entry['id']} does not name the key: {entry['blocked_reason']!r}")
            if entry["id"] in DRAFTS:
                require(f"Image {DRAFTS[entry['id']]}: not built." in entry["blocked_reason"],
                        f"{label}: {entry['id']} lost what it waits for: {entry['blocked_reason']!r}")
        require(check_resolves_nothing(plan, label) == len(plan["templates"]), f"{label}: a Template is creatable")
        text = json.dumps(plan)
        require("/home/" not in text and str(home) not in text and "Errno" not in text,
                f"{label}: the plan repeats a path of this host: {text}")

    home = root / "guest/home/unreadable"
    (home / ".ssh").mkdir(parents=True)
    key = home / ".ssh/hyperlab_ed25519.pub"
    key.write_text(KEY_LINE + "\n")

    # The read itself fails with the full path in its message, as root too.
    def denied(self: Path) -> bytes:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(self))

    with mock.patch.object(Path, "read_bytes", denied):
        judge(home, "a refused read")
    if os.geteuid() != 0:
        # As root a mode-000 file and directory are readable; the case above
        # covers root.
        key.chmod(0)
        judge(home, "a key of mode 000")
        key.chmod(0o600)
        (home / ".ssh").chmod(0)
        try:
            judge(home, "a directory of mode 000")
        finally:
            (home / ".ssh").chmod(0o700)


def inventory_argv(machine: str) -> list[str]:
    return ["ansible-playbook", "playbooks/vm-guest-inventory.yml", "-i", "inventory.ini",
            "-e", f"guest_spec=vm-specs/.generated/{machine}.yml"]


def become_steps(steps: list[dict]) -> list[str]:
    return [step["id"] for step in steps if "-K" in step["argv"]]


def become_values(node: object) -> list[object]:
    """Every `become` of a playbook, on a play, a block, a task or a handler."""
    if isinstance(node, dict):
        return [value for key, value in node.items() if key == "become"] + [
            found for value in node.values() for found in become_values(value)]
    return [found for item in node for found in become_values(item)] if isinstance(node, list) else []


def check_inventory_never_escalates() -> None:
    """Why the inventory step may run without a become prompt."""
    values = become_values(yaml.safe_load((ROOT / "playbooks/vm-guest-inventory.yml").read_text()))
    require(bool(values) and all(value is False for value in values),
            f"the inventory step has no become prompt, but its playbook escalates: {values}")


def check_steps(repo: Path, home: Path, state: Path) -> None:
    runtime = Path("/run/user/1000")
    create_from_template(repo, state_home=state, template_id="server-arch", machine_id="srv-test",
                         owner="sid", created_at="2026-10-04T00:00:00Z",
                         resource_profile="custom", memory_mb=2048, vcpus=2, disk_gib=16)
    refuses(lambda: provision_steps(repo, "srv-test", home=home, runtime_dir=runtime, state_home=state),
            Unavailable, "not projected")
    write_projected_vm_spec(repo, read_machine("srv-test", state_home=state))
    server = provision_steps(repo, "srv-test", home=home, runtime_dir=runtime, state_home=state)
    require([step["id"] for step in server["steps"]] == ["create-domain", "inventory", "close-access"],
            f"server steps differ from docs/first-machine.md: {server}")
    require(server["steps"][2]["argv"] == ["ansible-playbook", "-i", "inventory.ini", "-i",
                                           "/run/user/1000/srv-test.ini", "playbooks/guest-close-access.yml"],
            f"the close-access step differs: {server['steps'][2]}")
    create = server["steps"][0]["argv"]
    require(create[:3] == ["ansible-playbook", "playbooks/vm-create.yml", "-K"]
            and "guest_spec=vm-specs/.generated/srv-test.yml" in create
            and "guest_start_after_create=true" in create, f"create step: {create}")
    keys = json.loads(create[-1])["guest_cloud_init_ssh_public_keys"]
    require(keys == [f"ssh-ed25519 {KEY_BLOB}"], f"the guest got the wrong key or the comment: {keys}")
    require(server["steps"][1]["argv"] == inventory_argv("srv-test"),
            f"inventory step differs: {server['steps'][1]}")
    require(become_steps(server["steps"]) == ["create-domain"],
            f"not the create step alone asks for the host password: {become_steps(server['steps'])}")

    create_from_template(repo, state_home=state, template_id="workstation-dev", machine_id="dev-test",
                         owner="sid", created_at="2026-10-04T00:00:00Z",
                         looking_glass_mode="linux-experimental")
    write_projected_vm_spec(repo, read_machine("dev-test", state_home=state))
    work = provision_steps(repo, "dev-test", home=home, runtime_dir=runtime, state_home=state)
    ids = [step["id"] for step in work["steps"]]
    require(ids == ["create-domain", "inventory", "profile-first", "profile-second", "close-access", "verify"],
            f"steps: {ids}")
    require(work["steps"][5] == {"id": "verify", "password": False,
                                 "label": "Prove sudo asks for the password and Looking Glass reaches capture",
                                 "argv": ["hyperlabctl", "machine", "verify-provisioning", "dev-test"]},
            f"the last step does not prove the provisioning: {work['steps'][5]}")
    require(work["steps"][0]["argv"][:3] == ["ansible-playbook", "playbooks/vm-create.yml", "-K"],
            f"workstation create step: {work['steps'][0]}")
    require(work["steps"][1]["argv"] == inventory_argv("dev-test"),
            f"workstation inventory step differs: {work['steps'][1]}")
    require(become_steps(work["steps"]) == ["create-domain"],
            f"not the create step alone asks for the host password: {become_steps(work['steps'])}")
    create_from_template(repo, state_home=state, template_id="workstation-dev", machine_id="dev-plain",
                         owner="sid", created_at="2026-10-04T00:00:00Z")
    write_projected_vm_spec(repo, read_machine("dev-plain", state_home=state))
    plain = provision_steps(repo, "dev-plain", home=home, runtime_dir=runtime, state_home=state)["steps"]
    require(plain[-1]["label"] == "Prove sudo asks for the password"
            and plain[-1]["argv"] == ["hyperlabctl", "machine", "verify-provisioning", "dev-plain"],
            f"a workstation without Looking Glass is held to it: {plain[-1]}")
    first, second = work["steps"][2], work["steps"][3]
    require(first["password"] is True and second["password"] is False, "password step misplaced")
    require(first["argv"][-2:] == ["-e", "@{access_file}"], f"hash file not a placeholder: {first}")
    require(second["argv"] == first["argv"][:-2], "the second pass differs from the first")
    require(second["argv"][:5] == ["ansible-playbook", "-i", "inventory.ini", "-i", "/run/user/1000/dev-test.ini"]
            and "-K" not in second["argv"], f"profile pass: {second['argv']}")
    require(all("password" not in " ".join(step["argv"]).lower() for step in work["steps"]),
            "a password reached an argument vector")

    # The personal workstation gets the same six steps with its own profile;
    # it has no GPU, so its last step proves the password alone.
    create_from_template(repo, state_home=state, template_id="workstation-personal",
                         machine_id="personal-test", owner="sid", created_at="2026-10-04T00:00:00Z")
    write_projected_vm_spec(repo, read_machine("personal-test", state_home=state))
    personal = provision_steps(repo, "personal-test", home=home, runtime_dir=runtime,
                               state_home=state)["steps"]
    require([step["id"] for step in personal]
            == ["create-domain", "inventory", "profile-first", "profile-second", "close-access", "verify"],
            f"personal steps: {[step['id'] for step in personal]}")
    profile = ["ansible-playbook", "-i", "inventory.ini", "-i", "/run/user/1000/personal-test.ini",
               "playbooks/guest-arch-personal.yml"]
    require(personal[2]["argv"] == [*profile, "-e", "@{access_file}"] and personal[2]["password"] is True,
            f"the first personal pass does not set the password: {personal[2]}")
    require(personal[3]["argv"] == profile and personal[3]["password"] is False,
            f"the second personal pass differs from the first: {personal[3]}")
    require([step["argv"].count("@{access_file}") for step in personal] == [0, 0, 1, 0, 0, 0]
            and [step["password"] for step in personal] == [False, False, True, False, False, False],
            f"the hash file is not the first personal pass's alone: {personal}")
    require("guest_spec=vm-specs/.generated/personal-test.yml" in personal[0]["argv"],
            f"personal create step: {personal[0]}")
    require(personal[5] == {"id": "verify", "password": False,
                            "label": "Prove sudo asks for the password",
                            "argv": ["hyperlabctl", "machine", "verify-provisioning", "personal-test"]},
            f"the personal workstation's last step: {personal[5]}")

    # The games Machines take the same road, each with its own profile twice.
    # The playbook comes from the Template's id and the record carries the
    # profile's name: both must say the same one.
    for template, machine in (("gaming-clean", "games-test"), ("gaming-dirty", "mods-test")):
        create_from_template(repo, state_home=state, template_id=template, machine_id=machine,
                             owner="sid", created_at="2026-10-04T00:00:00Z",
                             looking_glass_mode="linux-experimental")
        record = read_machine(machine, state_home=state)
        require(record["presentation"]["workspace_profile"] == template,
                f"{machine} records another profile than its playbook applies: {record['presentation']}")
        write_projected_vm_spec(repo, record)
        games = provision_steps(repo, machine, home=home, runtime_dir=runtime, state_home=state)["steps"]
        profile = ["ansible-playbook", "-i", "inventory.ini", "-i", f"/run/user/1000/{machine}.ini",
                   f"playbooks/guest-arch-{template}.yml"]
        require([step["id"] for step in games]
                == ["create-domain", "inventory", "profile-first", "profile-second", "close-access", "verify"],
                f"{machine} steps: {[step['id'] for step in games]}")
        require(games[2]["argv"] == [*profile, "-e", "@{access_file}"] and games[3]["argv"] == profile,
                f"the profile of {machine} does not run twice: {games[2]} {games[3]}")
        require([step["password"] for step in games] == [False, False, True, False, False, False],
                f"the hash file is not the first pass's alone: {games}")
        require(games[5]["label"] == "Prove sudo asks for the password and Looking Glass reaches capture",
                f"the last step does not prove the picture of {machine}: {games[5]}")

    refuses(lambda: provision_steps(repo, "../etc", home=home, runtime_dir=runtime, state_home=state),
            ContractError, "invalid Machine id")
    refuses(lambda: provision_steps(repo, "srv-test", home=home, runtime_dir=Path("run"), state_home=state),
            ContractError, "absolute")


def snapshot(repo: Path, state: Path) -> dict[str, object]:
    """Every path below the state home and the VM specs, with mode and bytes."""
    tree: dict[str, object] = {}
    for base in (state, repo / "vm-specs"):
        for path in sorted(base.rglob("*")):
            info = path.lstat()
            content = None
            if path.is_file() and not path.is_symlink():
                content = path.read_bytes() if info.st_mode & 0o400 else info.st_size
            tree[str(path)] = (info.st_mode, content)
    return tree


def check_projection(root: Path, repo: Path, home: Path, state: Path) -> None:
    """Only the projection of the record itself is provisioned.

    Each case changes what stands where the spec goes; the steps are refused
    and the registry and the specs stay exactly as the case left them.
    """
    runtime = Path("/run/user/1000")
    spec = repo / "vm-specs/.generated/srv-test.yml"
    good = spec.read_bytes()
    document = yaml.safe_load(good)

    def edited(change) -> bytes:
        copy = json.loads(json.dumps(document))
        change(copy)
        return b"---\n" + yaml.safe_dump(copy, sort_keys=False).encode()

    def link_to_copy() -> None:
        outside = root / "outside-srv-test.yml"
        outside.write_bytes(good)
        spec.unlink()
        spec.symlink_to(outside)

    def directory() -> None:
        spec.unlink()
        spec.mkdir()

    def unreadable() -> None:
        spec.chmod(0)

    cases = {
        "memory": (lambda: spec.write_bytes(edited(lambda d: d["resources"].__setitem__("memory_mb", 4096))),
                   ContractError, "differs from the projection"),
        "vcpus": (lambda: spec.write_bytes(edited(lambda d: d["resources"].__setitem__("vcpus", 3))),
                  ContractError, "differs from the projection"),
        "device": (lambda: spec.write_bytes(edited(lambda d: d.__setitem__("device_profile", "vfio"))),
                   ContractError, "differs from the projection"),
        "added field": (lambda: spec.write_bytes(edited(lambda d: d.__setitem__("clipboard", True))),
                        ContractError, "differs from the projection"),
        # Equal in Python, not in YAML: true is not 1, 0 is not false and
        # 2048.0 is not 2048. The spec's readers refuse those types.
        "boolean for integer": (lambda: spec.write_bytes(edited(lambda d: d.__setitem__("schema_version", True))),
                                ContractError, "differs from the projection"),
        "integer for boolean": (lambda: spec.write_bytes(edited(lambda d: d.__setitem__("autostart", 0))),
                                ContractError, "differs from the projection"),
        "float for integer": (lambda: spec.write_bytes(edited(
            lambda d: d["resources"].__setitem__("memory_mb", float(d["resources"]["memory_mb"])))),
            ContractError, "differs from the projection"),
        "malformed": (lambda: spec.write_bytes(b"name: [\n"), ContractError, "not one valid YAML document"),
        "repeated key": (lambda: spec.write_bytes(good + b"name: srv-test\n"), ContractError, "duplicate key"),
        "not a mapping": (lambda: spec.write_bytes(b"- srv-test\n"), ContractError, "not a YAML mapping"),
        "link": (link_to_copy, ContractError, "cannot be read"),
        "directory": (directory, ContractError, "not a regular file"),
        "missing": (spec.unlink, Unavailable, "not projected"),
    }
    if os.geteuid() != 0:
        # As root a mode-000 file is readable; the other cases cover root.
        cases["unreadable"] = (unreadable, ContractError, "cannot be read")
    for label, (tamper, kind, text) in cases.items():
        tamper()
        before = snapshot(repo, state)
        try:
            refuses(lambda: provision_steps(repo, "srv-test", home=home, runtime_dir=runtime,
                                            state_home=state), kind, text)
        except AssertionError as exc:
            raise AssertionError(f"projection case {label}: {exc}") from None
        require(snapshot(repo, state) == before, f"projection case {label} changed the registry or a spec")
        if spec.is_dir() and not spec.is_symlink():
            spec.rmdir()
        elif spec.exists() or spec.is_symlink():
            spec.unlink()
        spec.write_bytes(good)
        spec.chmod(0o600)
    require(provision_steps(repo, "srv-test", home=home, runtime_dir=runtime, state_home=state)["machine"]
            == "srv-test", "the restored projection is refused")

    # One vCPU, where `vcpus: true` is equal in Python and wrong in YAML.
    create_from_template(repo, state_home=state, template_id="server-arch", machine_id="srv-one",
                         owner="sid", created_at="2026-10-04T00:00:00Z",
                         resource_profile="custom", memory_mb=2048, vcpus=1, disk_gib=16)
    write_projected_vm_spec(repo, read_machine("srv-one", state_home=state))
    one = repo / "vm-specs/.generated/srv-one.yml"
    projected = one.read_bytes()
    require(provision_steps(repo, "srv-one", home=home, runtime_dir=runtime, state_home=state)["machine"]
            == "srv-one", "a one-vCPU projection is refused")
    for label, change in (("vcpus true for 1", lambda d: d["resources"].__setitem__("vcpus", True)),
                          ("memory_mb 2048.0 for 2048", lambda d: d["resources"].__setitem__("memory_mb", 2048.0))):
        typed = yaml.safe_load(projected)
        change(typed)
        require(typed == yaml.safe_load(projected), f"fixture: {label} is not equal in Python")
        one.write_bytes(b"---\n" + yaml.safe_dump(typed, sort_keys=False).encode())
        before = snapshot(repo, state)
        try:
            refuses(lambda: provision_steps(repo, "srv-one", home=home, runtime_dir=runtime,
                                            state_home=state), ContractError, "differs from the projection")
        except AssertionError as exc:
            raise AssertionError(f"projection case {label}: {exc}") from None
        require(snapshot(repo, state) == before, f"projection case {label} changed the registry or a spec")
    one.write_bytes(projected)

    # A workstation Template without a reviewed profile playbook is refused
    # even when its Machine was recorded and projected.
    create_from_template(repo, state_home=state, template_id="workstation-unreviewed",
                         machine_id="dev-unrev", owner="sid", created_at="2026-10-04T00:00:00Z",
                         looking_glass_mode="linux-experimental")
    write_projected_vm_spec(repo, read_machine("dev-unrev", state_home=state))
    before = snapshot(repo, state)
    refuses(lambda: provision_steps(repo, "dev-unrev", home=home, runtime_dir=runtime, state_home=state),
            ContractError, "no reviewed profile playbook")
    require(snapshot(repo, state) == before, "an unreviewed workstation changed the registry or a spec")


VERIFY = ["hyperlabctl", "machine", "verify-provisioning"]


def doc_commands(section_titles: tuple[str, ...]) -> list[list[str]]:
    """The ansible-playbook and verify-provisioning commands of the named
    sections, in document order."""
    text = DOC.read_text(encoding="utf-8")
    sections = re.split(r"^## ", text, flags=re.MULTILINE)
    commands = []
    for title in section_titles:
        matches = [body for body in sections if body.split("\n", 1)[0].strip() == title]
        require(len(matches) == 1, f"docs/first-machine.md has no single section {title!r}")
        for block in re.findall(r"^```bash\n(.*?)^```", matches[0], flags=re.MULTILINE | re.DOTALL):
            for line in block.replace("\\\n", " ").splitlines():
                argv = shlex.split(line)
                if argv and (argv[0] == "ansible-playbook" or argv[:3] == VERIFY):
                    commands.append(argv)
    return commands


def shape(argv: list[str]) -> tuple[str, bool, list[str], list[object]]:
    """What a playbook run means: playbook, become prompt, inventories, extra vars."""
    require(argv[0] == "ansible-playbook", f"not a playbook run: {argv}")
    playbook, become, inventories, extra = None, False, [], []
    index = 1
    while index < len(argv):
        part = argv[index]
        if part == "-K":
            become = True
        elif part in ("-i", "-e"):
            value = argv[index + 1]
            index += 1
            if part == "-i":
                inventories.append(value)
            else:
                extra.append(json.loads(value) if value.startswith("{") else value)
        else:
            require(not part.startswith("-") and playbook is None, f"unexpected argument {part!r} in {argv}")
            playbook = part
        index += 1
    require(playbook is not None, f"no playbook in {argv}")
    return playbook, become, inventories, extra


def step_shape(argv: list[str]) -> tuple:
    return tuple(argv) if argv[:3] == VERIFY else shape(argv)


def documented(argv: list[str], machine: str, runtime: str, key: str) -> tuple:
    """A documented command with the shell's spellings replaced by values."""
    if argv[:3] == VERIFY:
        return tuple(argv)
    playbook, become, inventories, extra = shape(argv)
    inventories = [value.replace("/run/user/$UID/", runtime + "/") for value in inventories]
    values: list[object] = []
    for value in extra:
        if value == f"@/run/user/$UID/{machine}-access.yml":
            value = "@{access_file}"
        elif isinstance(value, dict):
            # The document hands over the whole key file; the provisioner
            # hands over type and key only, the comment stays on the host.
            keys = value.get("guest_cloud_init_ssh_public_keys")
            require(keys == ["$(command cat ~/.ssh/hyperlab_ed25519.pub)"],
                    f"the documented key argument changed: {value}")
            value = {"guest_cloud_init_ssh_public_keys": [key]}
        values.append(value)
    return playbook, become, inventories, values


def check_docs(repo: Path, home: Path, state: Path) -> None:
    """The real provision-steps CLI prints the documented commands, in order."""
    runtime = "/run/user/4242"
    env = {**os.environ, "HOME": str(home), "XDG_STATE_HOME": str(state),
           "XDG_RUNTIME_DIR": runtime, "PYTHONDONTWRITEBYTECODE": "1"}
    create_from_template(repo, state_home=state, template_id="server-arch", machine_id="srv-01",
                         owner="sid", created_at="2026-10-04T00:00:00Z",
                         resource_profile="custom", memory_mb=2048, vcpus=2, disk_gib=16)
    create_from_template(repo, state_home=state, template_id="workstation-dev", machine_id="dev-01",
                         owner="sid", created_at="2026-10-04T00:00:00Z",
                         looking_glass_mode="linux-experimental")
    for machine in ("srv-01", "dev-01"):
        write_projected_vm_spec(repo, read_machine(machine, state_home=state))
    key = f"ssh-ed25519 {KEY_BLOB}"

    def steps(machine: str) -> list[dict]:
        result = subprocess.run([str(CLI), "--repo", str(repo), "machine", "provision-steps", machine],
                                text=True, capture_output=True, check=False, env=env)
        require(result.returncode == 0, result.stderr + result.stdout)
        plan = json.loads(result.stdout)
        require(plan["machine"] == machine and plan["spec"] == f"vm-specs/.generated/{machine}.yml",
                f"plan header: {plan}")
        return plan["steps"]

    server = steps("srv-01")
    docs = doc_commands(("A server Machine",))
    require([step_shape(step["argv"]) for step in server]
            == [documented(argv, "srv-01", runtime, key) for argv in docs],
            f"server steps differ from docs/first-machine.md:\n{server}\n{docs}")
    require([step["id"] for step in server] == ["create-domain", "inventory", "close-access"],
            f"server step ids: {server}")

    work = steps("dev-01")
    docs = doc_commands(("2. The domain", "3. The rice"))
    require([step_shape(step["argv"]) for step in work]
            == [documented(argv, "dev-01", runtime, key) for argv in docs],
            f"workstation steps differ from docs/first-machine.md:\n{work}\n{docs}")
    require([step["id"] for step in work]
            == ["create-domain", "inventory", "profile-first", "profile-second", "close-access", "verify"],
            f"workstation step ids: {work}")
    # Independent of the document: the hash file goes to the first pass only.
    require([step["password"] for step in work] == [False, False, True, False, False, False]
            and [step["argv"].count("@{access_file}") for step in work] == [0, 0, 1, 0, 0, 0],
            f"the hash file is not the first profile pass's alone: {work}")
    require(work[3]["argv"] == ["ansible-playbook", "-i", "inventory.ini", "-i", f"{runtime}/dev-01.ini",
                                PROFILE_PLAYBOOKS["workstation-dev"]],
            f"second profile pass: {work[3]}")
    require(work[4]["argv"] == ["ansible-playbook", "-i", "inventory.ini", "-i", f"{runtime}/dev-01.ini",
                                "playbooks/guest-close-access.yml"],
            f"close-access step: {work[4]}")
    require(work[5]["argv"] == [*VERIFY, "dev-01"], f"verify step: {work[5]}")

    # The Machines that take the same road from another Template: each section
    # names what it uses and sends to steps 2 and 3 instead of repeating them.
    offered = {entry["id"]: entry for entry in creation_plan(repo, home=home, cpu_count=8)["templates"]}
    for title, template, network, playbook, viewer in (
            ("Machines for your accounts", "workstation-personal", "clean",
             "playbooks/guest-arch-personal.yml", "console"),
            ("A Machine for games", "gaming-clean", "clean",
             "playbooks/guest-arch-gaming-clean.yml", "looking-glass"),
            ("Mods and other launchers", "gaming-dirty", "dirty",
             "playbooks/guest-arch-gaming-dirty.yml", "looking-glass")):
        # A subsection is held on its own, not as a part of the one above it.
        sections = [body for body in re.split(r"^###? ", DOC.read_text(encoding="utf-8"), flags=re.MULTILINE)
                    if body.split("\n", 1)[0].strip() == title]
        require(len(sections) == 1, f"docs/first-machine.md has no single section {title!r}")
        section = sections[0]
        require("ansible-playbook" not in section, f"the section {title!r} repeats an ansible-playbook command")
        fence = r"^```bash\n(.*?)^```"
        lines = [shlex.split(line)
                 for block in re.findall(fence, section, flags=re.MULTILINE | re.DOTALL)
                 for line in block.replace("\\\n", " ").splitlines()]
        prose = re.sub(fence, "", section, flags=re.MULTILINE | re.DOTALL)
        named = {" ".join(span.split()) for span in re.findall(r"`([^`]+)`", prose)}
        for name in (template, network, playbook):
            require(name in named, f"the section {title!r} does not name {name}")

        # The Template it tells the reader to create is offered, and its own
        # commands make a Machine. Other Templates may be named beside it.
        creates = [argv for argv in lines if argv[:3] == ["hyperlabctl", "machine", "create"]]
        require([argv[3] for argv in creates] == [template],
                f"the section {title!r} creates something else: {creates}")
        require(offered.get(template, {}).get("creatable") is True,
                f"the section {title!r} creates a Template the plan does not offer: {template}")
        machine = creates[0][4]
        require(lines == [creates[0], ["hyperlabctl", "machine", "project", machine]],
                f"the section {title!r} is not one create and its projection: {lines}")
        for argv in lines:
            result = subprocess.run([str(CLI), "--repo", str(repo), *argv[1:]],
                                    text=True, capture_output=True, check=False, env=env)
            require(result.returncode == 0, f"the documented {argv} fails: {result.stderr}{result.stdout}")
        require(f"hyperlabctl open {viewer} {machine}" in named,
                f"the section {title!r} does not open {machine}")
        # By hand and from the shell the Machine is shown the same way.
        require(read_machine(machine, state_home=state)["presentation"]["looking_glass_mode"]
                == offered[template]["looking_glass_mode"],
                f"the section {title!r} makes {machine} with another Looking Glass mode than the shell")

        # "The same steps with these two names changed" is what the CLI prints.
        swapped = [[part.replace("dev-01", machine).replace(PROFILE_PLAYBOOKS["workstation-dev"], playbook)
                    for part in argv] for argv in docs]
        require([step_shape(step["argv"]) for step in steps(machine)]
                == [documented(argv, machine, runtime, key) for argv in swapped],
                f"the steps of {machine} are not steps 2 and 3 with its names:\n{steps(machine)}\n{swapped}")


def check_cli(repo: Path, home: Path, state: Path) -> None:
    env = {**os.environ, "HOME": str(home), "XDG_STATE_HOME": str(state),
           "XDG_RUNTIME_DIR": "/run/user/4242", "PYTHONDONTWRITEBYTECODE": "1"}

    def run(*args: str) -> dict:
        result = subprocess.run([str(CLI), "--repo", str(repo), "machine", *args], text=True,
                                capture_output=True, check=False, env=env)
        require(result.returncode == 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    plan = run("create-plan")
    require(plan["guest_key"]["available"] and plan["host"]["vcpus"] == (os.cpu_count() or 0),
            f"CLI plan: {plan['guest_key']}")
    steps = run("provision-steps", "srv-test")
    require(steps["steps"][0]["argv"][1] == "playbooks/vm-create.yml", "CLI steps")
    steps = run("provision-steps", "dev-test")
    require(steps["steps"][3]["argv"][4] == "/run/user/4242/dev-test.ini",
            "the inventory path does not follow XDG_RUNTIME_DIR")


def main() -> int:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        repo, home, state = prepare(root)
        check_plan(repo, home)
        check_games_disk(repo, state, "gaming-clean", "games")
        check_games_disk(repo, state, "gaming-dirty", "mods")
        check_key_refusals(root, repo)
        check_unreadable_key(root, repo)
        check_inventory_never_escalates()
        check_steps(repo, home, state)
        check_projection(root, repo, home, state)
        check_docs(repo, home, state)
        check_cli(repo, home, state)
        (home / ".ssh/hyperlab_ed25519").chmod(0o600)
    print("C10 Machine creation plan contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
