#!/usr/bin/env python3
"""Behavioural contract for the reviewed Machine provisioner (ADR 0017).

The real provisioner runs against recording hyperlabctl, ansible-playbook
and openssl programs, in a temporary checkout whose playbooks are real,
inert files. Three layers are held:

  * the plan: the provisioner takes the Machine's name alone, matches every
    step against its reviewed shape and checks every playbook file before
    the first step runs, so a bad plan runs nothing and asks nothing;
  * the projection: over the real CLI, a Machine whose generated spec is
    not its record's projection is refused before any step;
  * the secret: in its own process on a real PTY, the password is asked
    twice without echo, reaches openssl on stdin only, and its hash file is
    gone after success, a failed step, SIGINT, SIGTERM and SIGHUP.

Nothing touches libvirt, sudo or a guest.
"""

from __future__ import annotations

import contextlib
import errno
import importlib.util
import io
import json
import os
import pty
import select
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "roles/host_desktop_common/files/privatestack-machine-provision.py"
CLI = ROOT / "tools/hyperlabctl/bin/hyperlabctl"
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.commands import looking_glass  # noqa: E402
from hyperlabctl.errors import ContractError, Unavailable  # noqa: E402
from hyperlabctl.machine_provision import (  # noqa: E402
    PROFILE_PLAYBOOKS,
    WORKSTATION_STEP_IDS,
    provisioning_status,
    receipt_directory,
    verification_lock,
    verify_provisioning,
)

SECRET = "correct horse battery"
KEY_LINE = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f"
            " sid@nitro")
PLAYBOOKS = ("vm-create.yml", "vm-guest-inventory.yml", "guest-close-access.yml",
             *(Path(path).name for path in PROFILE_PLAYBOOKS.values()))
OPENSSL = shutil.which("openssl") or "/usr/bin/openssl"


def require(ok: bool, message: str) -> None:
    if not ok:
        raise AssertionError(message)


def load():
    spec = importlib.util.spec_from_file_location("machine_provision", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def steps(machine: str, workstation: bool, runtime: Path) -> dict:
    """What `hyperlabctl machine provision-steps` prints for a valid Machine."""
    spec = f"vm-specs/.generated/{machine}.yml"
    key = json.dumps({"guest_cloud_init_ssh_public_keys": [" ".join(KEY_LINE.split()[:2])]},
                     separators=(",", ":"))
    inventory = str(runtime / f"{machine}.ini")
    result = [
        {"id": "create-domain", "label": "Create", "password": False,
         "argv": ["ansible-playbook", "playbooks/vm-create.yml", "-K", "-e", f"guest_spec={spec}",
                  "-e", "guest_start_after_create=true", "-e", key]},
        {"id": "inventory", "label": "Inventory", "password": False,
         "argv": ["ansible-playbook", "playbooks/vm-guest-inventory.yml", "-i", "inventory.ini",
                  "-e", f"guest_spec={spec}"]},
    ]
    if workstation:
        profile = ["ansible-playbook", "-i", "inventory.ini", "-i", inventory,
                   "playbooks/guest-arch-dev-vfio.yml"]
        result += [
            {"id": "profile-first", "label": "Profile", "password": True,
             "argv": [*profile, "-e", "@{access_file}"]},
            {"id": "profile-second", "label": "Profile again", "password": False, "argv": profile},
        ]
    result.append({"id": "close-access", "label": "Close", "password": False,
                   "argv": ["ansible-playbook", "-i", "inventory.ini", "-i", inventory,
                            "playbooks/guest-close-access.yml"]})
    if workstation:
        result.append({"id": "verify", "label": "Verify", "password": False,
                       "argv": ["hyperlabctl", "machine", "verify-provisioning", machine]})
    return {"schema": 1, "machine": machine, "spec": spec, "steps": result}


# Records its argv, environment, terminal and, for an @file argument, the
# file as it is while the playbook runs. While `hold` names a token of its
# argv it announces itself in `ready` and waits; it survives the hangup of
# its terminal, so only the provisioner's own SIGTERM ends it, takes
# `linger` seconds (if given) to end, and records whether the hash file was
# still there then. While `fail` names a token it exits 3. While
# `unspawnable` names one it makes itself non-executable, so the next step
# cannot be started.
ANSIBLE = r'''
import json, os, signal, stat, sys, time
base = sys.argv[1]
args = sys.argv[2:]
entry = {"argv": args, "env": dict(os.environ), "tty": os.isatty(0)}
try:
    os.close(os.open("/dev/tty", os.O_RDWR))
    entry["controlling_tty"] = True
except OSError:
    entry["controlling_tty"] = False
for part in args:
    if part.startswith("@"):
        path = part[1:]
        info = os.lstat(path)
        parent = os.lstat(os.path.dirname(path))
        entry.update(file=path, file_mode=stat.S_IMODE(info.st_mode), file_uid=info.st_uid,
                     dir=os.path.dirname(path), dir_mode=stat.S_IMODE(parent.st_mode),
                     dir_uid=parent.st_uid, content=open(path).read())
with open(os.path.join(base, "calls.jsonl"), "a") as stream:
    stream.write(json.dumps(entry) + "\n")
print("fixture playbook output: " + " ".join(args), flush=True)
def token(name):
    try:
        return open(os.path.join(base, name)).read()
    except FileNotFoundError:
        return ""
hold, fail, unspawnable = token("hold"), token("fail"), token("unspawnable")
if unspawnable and unspawnable in " ".join(args):
    os.chmod(os.path.join(base, "bin", "ansible-playbook"), 0o600)
if hold and hold in " ".join(args):
    def terminated(signum, frame):
        time.sleep(float(token("linger") or 0))
        with open(os.path.join(base, "terminated"), "w") as stream:
            json.dump({"file_present": os.path.exists(entry["file"]) if "file" in entry else None}, stream)
        os._exit(143)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, terminated)
    with open(os.path.join(base, "ready.tmp"), "w") as stream:
        json.dump({"pid": os.getpid(), "file": entry.get("file")}, stream)
    os.rename(os.path.join(base, "ready.tmp"), os.path.join(base, "ready"))
    time.sleep(60)
    sys.exit(0)
sys.exit(3 if fail and fail in " ".join(args) else 0)
'''

# Records what it was given, then lets the real openssl answer.
OPENSSL_STUB = r'''
import json, os, subprocess, sys
base = sys.argv[1]
data = sys.stdin.read()
with open(os.path.join(base, "openssl.jsonl"), "a") as stream:
    stream.write(json.dumps({"argv": sys.argv[3:], "env": dict(os.environ), "stdin": data}) + "\n")
result = subprocess.run([sys.argv[2], *sys.argv[3:]], input=data, capture_output=True, text=True)
sys.stdout.write(result.stdout)
sys.exit(result.returncode)
'''

# `machine show` answers record.json (record-locked.json from its second
# call on, when that file exists: what a resumed run reads again under its
# lock), `machine provision-steps` plan.json;
# `machine verify-provisioning`, the last workstation step, prints a line
# and exits with the number in verify_rc (0 when there is none).
CLI_STUB = r'''
import json, os, sys
base = sys.argv[1]
with open(os.path.join(base, "cli.jsonl"), "a") as stream:
    stream.write(json.dumps(sys.argv[2:]) + "\n")
if "verify-provisioning" in sys.argv[2:]:
    print("verified by the fixture")
    path = os.path.join(base, "verify_rc")
    sys.exit(int(open(path).read()) if os.path.exists(path) else 0)
answer = os.path.join(base, "record.json" if "show" in sys.argv[2:] else "plan.json")
shows = sum("show" in json.loads(line) for line in open(os.path.join(base, "cli.jsonl")))
if "show" in sys.argv[2:] and shows > 1 and os.path.exists(os.path.join(base, "record-locked.json")):
    answer = os.path.join(base, "record-locked.json")
if not os.path.exists(answer):
    sys.exit("no such Machine")
sys.stdout.write(open(answer).read())
'''


DIGEST = "ab" * 32


def record(machine: str, template: str, workspace: str, provisioning: dict | None = None) -> dict:
    """The part of a Machine record the provisioner reads."""
    return {"schema_version": 1, "id": machine, "template": {"id": template, "version": 1},
            "device_capability": "standard",
            "presentation": {"workspace_profile": workspace, "looking_glass_mode": "disabled"},
            "provisioning": provisioning or {"status": "unknown", "receipt": "missing",
                                             "record_sha256": DIGEST}}


SERVER = ("server-arch", "server")
WORKSTATION = ("workstation-dev", "dev")


class Fixture:
    """A checkout with inert playbooks, a private runtime directory and stubs."""

    def __init__(self, base: Path, plan: dict | None = None) -> None:
        self.base = base
        self.repo = base / "repo"
        (self.repo / "playbooks").mkdir(parents=True)
        for name in PLAYBOOKS:
            (self.repo / "playbooks" / name).write_text("---\n- hosts: none\n  tasks: []\n")
        self.runtime = base / "runtime"
        self.runtime.mkdir(mode=0o700)
        # Where the provisioner keeps receipts and logs: never the real home.
        self.state = base / "state"
        self.pointer = base / "pointer"
        self.pointer.write_text(str(self.repo))
        self.bin = base / "bin"
        self.bin.mkdir()
        self.cli = self.program("hyperlabctl", CLI_STUB)
        self.ansible = self.program("ansible-playbook", ANSIBLE)
        self.openssl = self.program("openssl", OPENSSL_STUB, OPENSSL)
        if plan is not None:
            self.plan(plan)

    def program(self, name: str, source: str, *fixed: str) -> Path:
        (self.base / f"{name}.py").write_text(source)
        path = self.bin / name
        path.write_text("#!/bin/sh\nexec %s -I %s %s %s \"$@\"\n" % (
            shlex.quote(sys.executable), shlex.quote(str(self.base / f"{name}.py")),
            shlex.quote(str(self.base)), " ".join(shlex.quote(part) for part in fixed)))
        path.chmod(0o755)
        return path

    def plan(self, plan: dict) -> None:
        """The steps; and, unless one was given, the record they belong to."""
        (self.base / "plan.json").write_text(json.dumps(plan))
        if not (self.base / "record.json").exists():
            workstation = any(step.get("id") == "profile-first" for step in plan["steps"])
            self.record(record(plan["machine"], *(WORKSTATION if workstation else SERVER)))

    def record(self, value: dict | str | None) -> None:
        path = self.base / "record.json"
        if value is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(value if isinstance(value, str) else json.dumps(value))

    def configure(self, module) -> None:
        module.CLI = str(self.cli)
        module.ANSIBLE = str(self.ansible)
        module.OPENSSL = str(self.openssl)
        module.POINTER = self.pointer
        module.STATE_HOME = self.state

    def log(self, name: str) -> list:
        path = self.base / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    @property
    def calls(self) -> list[dict]:
        return self.log("calls.jsonl")

    @property
    def private(self) -> Path:
        return self.runtime / "hyperlab/provision"

    @property
    def receipts(self) -> Path:
        return self.state / "hyperlab/provisioning"

    def receipt(self, machine: str) -> dict | None:
        path = self.receipts / f"{machine}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def leftovers(self) -> list[Path]:
        """What is left in the private provisioning directory, if it exists."""
        return list(self.private.iterdir()) if self.private.exists() else []


def argvs(calls: list[dict]) -> list[list[str]]:
    """What a failure message may show of the recorded calls: argv only."""
    return [call["argv"] for call in calls]


def run(module, fixture: Fixture, args: list[str], *, passwords=None, fail_step=""):
    """The provisioner's main() in this process, with getpass answered."""
    if fail_step:
        (fixture.base / "fail").write_text(fail_step)
    answers = iter(passwords or [])
    prompts: list[str] = []

    def getpass(prompt=""):
        prompts.append(prompt)
        return next(answers)

    fixture.configure(module)
    previous = Path.cwd()
    os.chdir(fixture.repo)
    output = io.StringIO()
    try:
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(fixture.runtime)}), \
                patch.object(module.getpass, "getpass", getpass), \
                contextlib.redirect_stdout(output):
            try:
                rc = module.main(args)
            except module.Refused as exc:
                rc = "refused: " + str(exc)
    finally:
        os.chdir(previous)
    return rc, fixture.calls, prompts, output.getvalue()


def check_sequences(module) -> None:
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.plan(steps("srv-a", False, fixture.runtime))
        rc, calls, prompts, _ = run(module, fixture, ["srv-a"])
        require(rc == 0, f"server provisioning failed: {rc}")
        require([call["argv"] for call in calls] == [step["argv"][1:] for step in
                                                     steps("srv-a", False, fixture.runtime)["steps"]],
                f"server steps ran differently: {argvs(calls)}")
        require(not prompts and not fixture.private.exists(), "a server asked for a password")
        repo = str(fixture.repo.resolve())
        require(fixture.log("cli.jsonl") == [["--repo", repo, "machine", "show", "srv-a"],
                                             ["--repo", repo, "machine", "provision-steps", "srv-a"]],
                f"the record and the steps were not asked for this Machine: {fixture.log('cli.jsonl')}")

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.plan(steps("dev-a", True, fixture.runtime))
        rc, calls, prompts, output = run(module, fixture, ["dev-a"], passwords=[SECRET, SECRET])
        require(rc == 0, f"workstation provisioning failed: {rc}")
        require(len(calls) == 5 and calls[4]["argv"][-1] == "playbooks/guest-close-access.yml",
                f"workstation steps: {argvs(calls)}")
        first = calls[2]
        require(first.get("file_mode") == 0o600 and first.get("dir_mode") == 0o700
                and first["dir"] == str(fixture.private), f"hash file not private: {first.get('file_mode')} {first.get('dir_mode')} {first.get('dir')}")
        value = first["content"].split("'")[1]
        require(first["content"].startswith("workstation_access_password_hash: '")
                and module.HASH_RE.fullmatch(value), f"hash file content: {first['content']!r}")
        require(SECRET not in json.dumps(calls) and SECRET not in output, "the password leaked")
        require("@{access_file}" not in json.dumps(calls), "placeholder reached ansible")
        require(not list(fixture.private.iterdir()), "the hash file outlived the first pass")
        require("file" not in calls[3] and "file" not in calls[4], "a later pass read the hash")
        require(len(prompts) == 2, f"the password was not asked exactly twice: {prompts}")

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.plan(steps("dev-b", True, fixture.runtime))
        rc, calls, _, _ = run(module, fixture, ["dev-b"], passwords=[SECRET, SECRET],
                              fail_step="guest-arch-dev-vfio.yml -e")
        require(rc == 3 and len(calls) == 3, f"a failed profile pass did not stop: {rc} {argvs(calls)}")
        require(not list(fixture.private.iterdir()), "a failed pass left the hash file")

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.plan(steps("srv-b", False, fixture.runtime))
        rc, calls, _, _ = run(module, fixture, ["srv-b"], fail_step="vm-create")
        require(rc == 3 and len(calls) == 1, "a failed domain creation did not stop provisioning")

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.plan(steps("dev-c", True, fixture.runtime))
        rc, calls, _, _ = run(module, fixture, ["dev-c"],
                              passwords=["one-password", "two-password", "short", "short",
                                         SECRET, SECRET + "x"])
        require(isinstance(rc, str) and "no password" in rc and len(calls) == 2,
                f"unconfirmed passwords were accepted: {rc}")
        require(not fixture.leftovers(), "an unconfirmed password left a file")


def check_profile_table(module) -> None:
    reviewed = dict(PROFILE_PLAYBOOKS)
    require(reviewed == module.PROFILE_PLAYBOOKS,
            "the provisioner's reviewed profiles differ from hyperlabctl's table: "
            f"{module.PROFILE_PLAYBOOKS} {reviewed}")


def check_plan_refusals(module) -> None:
    """A plan that is not the reviewed one runs nothing and asks nothing."""

    def tampered(change):
        def build(runtime: Path) -> dict:
            plan = steps("dev-t", True, runtime)
            change(plan, runtime)
            return plan
        return build

    def argv(index):
        return lambda plan: plan["steps"][index]["argv"]

    def key_json(value):
        return json.dumps(value, separators=(",", ":"))

    plans = {
        "unreviewed playbook": tampered(lambda p, r: argv(1)(p).__setitem__(1, "playbooks/lab.yml")),
        "variables file": tampered(lambda p, r: argv(0)(p).extend(["-e", "@/etc/shadow"])),
        "become prompt": tampered(lambda p, r: argv(0)(p).remove("-K")),
        "inventory become prompt": tampered(lambda p, r: argv(1)(p).insert(2, "-K")),
        "host privilege": tampered(lambda p, r: argv(3)(p).append("-K")),
        "order": tampered(lambda p, r: p["steps"].reverse()),
        "close-access early": tampered(lambda p, r: p["steps"].insert(2, p["steps"].pop())),
        "close-access as a profile": tampered(lambda p, r: argv(2)(p).__setitem__(
            5, "playbooks/guest-close-access.yml")),
        "close-access dropped": tampered(lambda p, r: p["steps"].pop()),
        "profile-second dropped": tampered(lambda p, r: p["steps"].pop(3)),
        "wrong final step": tampered(lambda p, r: p["steps"][-1].__setitem__(
            "argv", list(p["steps"][3]["argv"]))),
        "another spec": tampered(lambda p, r: p.__setitem__("spec", "vm-specs/arch-dev.yml")),
        "another Machine": tampered(lambda p, r: p.__setitem__("machine", "dev-u")),
        "another binary": tampered(lambda p, r: argv(0)(p).__setitem__(0, "bash")),
        "absolute binary": tampered(lambda p, r: argv(0)(p).__setitem__(0, "/usr/bin/ansible-playbook")),
        "placeholder": tampered(lambda p, r: argv(1)(p).append("{access_file}")),
        "traversal": tampered(lambda p, r: argv(4)(p).__setitem__(
            5, "playbooks/../playbooks/guest-close-access.yml")),
        "absolute playbook": tampered(lambda p, r: argv(1)(p).__setitem__(
            1, str(ROOT / "playbooks/vm-guest-inventory.yml"))),
        "second playbook": tampered(lambda p, r: argv(1)(p).insert(2, "/tmp/other.yml")),
        "unreviewed profile": tampered(lambda p, r: [argv(i)(p).__setitem__(
            5, "playbooks/guest-arch-hyprland.yml") for i in (2, 3)]),
        "profile passes differ": tampered(lambda p, r: argv(3)(p).__setitem__(
            5, PROFILE_PLAYBOOKS["workstation-dev-standard"])),
        # Reviewed, and the same in both passes, but another Template's.
        "another Template's profile": tampered(lambda p, r: [argv(i)(p).__setitem__(
            5, PROFILE_PLAYBOOKS["gaming-dirty"]) for i in (2, 3)]),
        "inventory elsewhere": tampered(lambda p, r: argv(4)(p).__setitem__(4, "/tmp/dev-t.ini")),
        "another inventory": tampered(lambda p, r: argv(2)(p).__setitem__(2, "/etc/ansible/hosts")),
        "extra variable": tampered(lambda p, r: argv(1)(p).extend(["-e", "ansible_python_interpreter=/bin/sh"])),
        "extra option": tampered(lambda p, r: argv(4)(p).append("--step")),
        "two keys": tampered(lambda p, r: argv(0)(p).__setitem__(-1, key_json(
            {"guest_cloud_init_ssh_public_keys": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA",
                                                  "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5BBBB"]}))),
        "key with more": tampered(lambda p, r: argv(0)(p).__setitem__(-1, key_json(
            {"guest_cloud_init_ssh_public_keys": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA"],
             "guest_start_after_create": False}))),
        "unknown step": tampered(lambda p, r: p["steps"][1].__setitem__("id", "shell")),
        "password on a host step": tampered(lambda p, r: p["steps"][0].__setitem__("password", True)),
    }
    for label, build in plans.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.plan(build(fixture.runtime))
            rc, calls, prompts, _ = run(module, fixture, ["dev-t"], passwords=[SECRET] * 2)
            require(isinstance(rc, str) and rc.startswith("refused") and not calls and not prompts,
                    f"tampered steps ({label}) ran or asked: {rc} {argvs(calls)} {prompts}")
            require(not fixture.state.exists(), f"tampered steps ({label}) left a receipt or a log")


def check_record_refusals(module) -> None:
    """The plan must be the one the Machine's own record calls for."""
    def plan_for(machine: str, workstation: bool):
        return lambda runtime: steps(machine, workstation, runtime)

    cases = {
        "a server record": (plan_for("dev-t", True), record("dev-t", *SERVER)),
        "another workstation Template": (plan_for("dev-t", True),
                                         record("dev-t", "workstation-dev-standard", "dev")),
        "an unmapped workstation Template": (plan_for("dev-t", True),
                                             record("dev-t", "workstation-unreviewed", "dev")),
        "a workstation record with server steps": (plan_for("dev-t", False), record("dev-t", *WORKSTATION)),
        "an unmapped Template with server steps": (plan_for("dev-t", False),
                                                   record("dev-t", "workstation-unreviewed", "dev")),
        "another Machine's record": (plan_for("dev-t", True), record("dev-u", *WORKSTATION)),
        "no record": (plan_for("dev-t", True), None),
        "a record that is not JSON": (plan_for("dev-t", True), "id: dev-t\n"),
        "a record without its Template": (plan_for("dev-t", True),
                                          {"id": "dev-t", "presentation": {"workspace_profile": "dev"}}),
        "a record without its digest": (plan_for("dev-t", True),
                                        {**record("dev-t", *WORKSTATION), "provisioning": {"status": "unknown"}}),
        "a record with a malformed digest": (plan_for("dev-t", True), {
            **record("dev-t", *WORKSTATION), "provisioning": {"record_sha256": "AB" * 32}}),
    }
    for label, (build, value) in cases.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.record(value if value is not None else "")
            fixture.plan(build(fixture.runtime))
            if value is None:
                fixture.record(None)
            rc, calls, prompts, _ = run(module, fixture, ["dev-t"], passwords=[SECRET] * 2)
            require(isinstance(rc, str) and rc.startswith("refused") and not calls and not prompts,
                    f"a plan with {label} ran or asked: {rc} {argvs(calls)} {prompts}")


def check_file_refusals(module) -> None:
    """Every playbook is an existing regular file in the real playbooks/
    directory, checked for the whole plan before its first step."""

    def remove(name):
        return lambda f: (f.repo / "playbooks" / name).unlink()

    def link_inside(name, target):
        def change(f):
            (f.repo / "playbooks" / name).unlink()
            (f.repo / "playbooks" / name).symlink_to(target)
        return change

    def link_outside(name):
        def change(f):
            outside = f.base / "outside.yml"
            outside.write_text("---\n")
            (f.repo / "playbooks" / name).unlink()
            (f.repo / "playbooks" / name).symlink_to(outside)
        return change

    def linked_directory(f):
        real = f.base / "elsewhere"
        shutil.copytree(f.repo / "playbooks", real)
        shutil.rmtree(f.repo / "playbooks")
        (f.repo / "playbooks").symlink_to(real)

    def directory(name):
        def change(f):
            (f.repo / "playbooks" / name).unlink()
            (f.repo / "playbooks" / name).mkdir()
        return change

    def fifo(name):
        def change(f):
            (f.repo / "playbooks" / name).unlink()
            os.mkfifo(f.repo / "playbooks" / name)
        return change

    cases = {
        "missing final playbook": remove("guest-close-access.yml"),
        "missing profile": remove("guest-arch-dev-vfio.yml"),
        "missing inventory playbook": remove("vm-guest-inventory.yml"),
        "missing create playbook": remove("vm-create.yml"),
        "final playbook linked inside": link_inside("guest-close-access.yml", "vm-create.yml"),
        "final playbook linked outside": link_outside("guest-close-access.yml"),
        "create playbook linked outside": link_outside("vm-create.yml"),
        "playbooks directory linked": linked_directory,
        "final playbook a directory": directory("guest-close-access.yml"),
        "final playbook a pipe": fifo("guest-close-access.yml"),
    }
    for label, change in cases.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.plan(steps("dev-t", True, fixture.runtime))
            change(fixture)
            rc, calls, prompts, _ = run(module, fixture, ["dev-t"], passwords=[SECRET] * 2)
            require(isinstance(rc, str) and rc.startswith("refused") and not calls and not prompts,
                    f"a plan with a {label} ran or asked: {rc} {argvs(calls)} {prompts}")


def check_arguments(module) -> None:
    for args in (["--spec", "vm-specs/.generated/dev-t.yml", "dev-t"], [], ["dev-t", "dev-t"],
                 ["dev-t", "--verbose"], ["../x"], ["Dev-T"], ["vm-specs/.generated/dev-t.yml"],
                 ["dev-u"], ["dev-t", "--from"], ["dev-t", "--from", "0"], ["dev-t", "--from", "x"],
                 ["dev-t", "--from", "03"], ["dev-t", "--from", "3", "x"], ["--from", "3", "dev-t"],
                 ["dev-t", "--from=3"]):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp))
            fixture.plan(steps("dev-t", True, fixture.runtime))
            rc, calls, prompts, _ = run(module, fixture, args, passwords=[SECRET] * 2)
            require(isinstance(rc, str) and not calls and not prompts, f"bad arguments accepted: {args}")


# --- over the real CLI ----------------------------------------------------

def tree(*bases: Path) -> dict:
    result = {}
    for base in bases:
        for path in sorted(base.rglob("*")):
            info = path.lstat()
            data = path.read_bytes() if path.is_file() and not path.is_symlink() else None
            result[str(path)] = (info.st_mode, data)
    return result


def check_real_cli(module) -> None:
    """The provisioner over the real `provision-steps` of a temporary checkout."""
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        fixture = Fixture(base)
        for name in ("images", "templates"):
            shutil.copytree(ROOT / name, fixture.repo / name)
        for path in (fixture.repo / "templates").glob("*.md"):
            path.unlink()
        unreviewed = yaml.safe_load((fixture.repo / "templates/workstation-dev.yml").read_text())
        unreviewed["id"] = "workstation-unreviewed"
        (fixture.repo / "templates/workstation-unreviewed.yml").write_text(
            yaml.safe_dump(unreviewed, sort_keys=False))
        (fixture.repo / "vm-specs").mkdir()
        home = base / "home"
        (home / ".ssh").mkdir(parents=True)
        (home / ".ssh/hyperlab_ed25519.pub").write_text(KEY_LINE + "\n")
        state = base / "state"
        env = {"HOME": str(home), "XDG_STATE_HOME": str(state), "PYTHONDONTWRITEBYTECODE": "1"}
        # Where the provisioner expects hyperlabctl: the real CLI, with this
        # fixture's home and state, in its own process.
        # The guest proof needs a guest: here it is recorded, and holds.
        fixture.cli.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\n"
            f"os.environ.update({env!r})\n"
            "sys.dont_write_bytecode = True\n"
            "if 'verify-provisioning' in sys.argv:\n"
            f"    open({str(base / 'verified.log')!r}, 'a').write(sys.argv[-1] + '\\n')\n"
            "    sys.exit(0)\n"
            f"sys.path.insert(0, {str(ROOT / 'tools/hyperlabctl')!r})\n"
            "from hyperlabctl.cli import main\n"
            "sys.exit(main(sys.argv[1:]))\n")

        def factory(*args: str) -> None:
            result = subprocess.run([sys.executable, str(CLI), "--repo", str(fixture.repo), *args],
                                    text=True, capture_output=True, check=False,
                                    env={**os.environ, **env})
            require(result.returncode == 0, f"hyperlabctl {args}: {result.stderr}")

        def inventory_call(machine: str) -> list[str]:
            return ["playbooks/vm-guest-inventory.yml", "-i", "inventory.ini",
                    "-e", f"guest_spec=vm-specs/.generated/{machine}.yml"]

        factory("machine", "create", "server-arch", "srv-01", "--resource-profile", "custom",
                "--memory-mb", "2048", "--vcpus", "2", "--disk-gib", "16", "--project")
        rc, calls, prompts, _ = run(module, fixture, ["srv-01"])
        require(rc == 0 and [call["argv"][0] for call in calls]
                == ["playbooks/vm-create.yml", "playbooks/vm-guest-inventory.yml", "-i"]
                and calls[2]["argv"][-1] == "playbooks/guest-close-access.yml" and not prompts,
                f"a projected server was not provisioned over the real CLI: {rc} {argvs(calls)}")
        require(calls[1]["argv"] == inventory_call("srv-01"),
                f"a server's inventory call differs: {calls[1]['argv']}")
        (base / "calls.jsonl").unlink()

        factory("machine", "create", "workstation-dev", "dev-01", "--looking-glass-mode",
                "linux-experimental", "--project")
        rc, calls, prompts, _ = run(module, fixture, ["dev-01"], passwords=[SECRET, SECRET])
        require(rc == 0 and len(calls) == 5 and calls[2]["argv"][3] == str(fixture.runtime / "dev-01.ini")
                and len(prompts) == 2 and not list(fixture.private.iterdir()),
                f"a projected workstation was not provisioned over the real CLI: {rc} {argvs(calls)}")
        require(calls[1]["argv"] == inventory_call("dev-01"),
                f"a workstation's inventory call differs: {calls[1]['argv']}")
        (base / "calls.jsonl").unlink()

        # One vCPU, where `vcpus: true` is equal in Python and wrong in YAML.
        factory("machine", "create", "server-arch", "srv-03", "--resource-profile", "custom",
                "--memory-mb", "2048", "--vcpus", "1", "--disk-gib", "16", "--project")
        for machine, field, change in (
                ("srv-01", "memory", lambda d: d["resources"].__setitem__("memory_mb", 8192)),
                ("srv-01", "device", lambda d: d.__setitem__("device_profile", "vfio")),
                ("srv-01", "network", lambda d: d.__setitem__("network_profile", "lab")),
                ("srv-01", "float memory", lambda d: d["resources"].__setitem__(
                    "memory_mb", float(d["resources"]["memory_mb"]))),
                ("srv-01", "boolean schema", lambda d: d.__setitem__("schema_version", True)),
                ("srv-01", "integer autostart", lambda d: d.__setitem__("autostart", 0)),
                ("srv-03", "vcpus true for 1", lambda d: d["resources"].__setitem__("vcpus", True)),
                ("srv-03", "memory_mb 2048.0 for 2048", lambda d: d["resources"].__setitem__("memory_mb", 2048.0))):
            spec = fixture.repo / f"vm-specs/.generated/{machine}.yml"
            good = spec.read_bytes()
            document = yaml.safe_load(good)
            change(document)
            spec.write_text("---\n" + yaml.safe_dump(document, sort_keys=False))
            before = tree(state, fixture.repo / "vm-specs")
            rc, calls, prompts, _ = run(module, fixture, [machine])
            require(isinstance(rc, str) and "differs from the projection" in rc and not calls and not prompts,
                    f"the provisioner ran with an edited spec ({field}): {rc} {argvs(calls)}")
            require(tree(state, fixture.repo / "vm-specs") == before,
                    f"a refused provisioning changed the registry or a spec ({field})")
            spec.write_bytes(good)
        rc, calls, prompts, _ = run(module, fixture, ["srv-03"])
        require(rc == 0 and len(calls) == 3 and not prompts,
                f"the restored one-vCPU projection was not provisioned: {rc} {argvs(calls)}")
        (base / "calls.jsonl").unlink()

        factory("machine", "create", "workstation-unreviewed", "dev-02", "--looking-glass-mode",
                "linux-experimental", "--project")
        before = tree(state, fixture.repo / "vm-specs")
        rc, calls, prompts, _ = run(module, fixture, ["dev-02"], passwords=[SECRET] * 2)
        require(isinstance(rc, str) and "no reviewed profile playbook" in rc and not calls and not prompts,
                f"an unreviewed workstation was provisioned: {rc} {argvs(calls)}")
        require(tree(state, fixture.repo / "vm-specs") == before, "an unreviewed workstation changed state")

        # What the real CLI reads of the receipts the real provisioner wrote.
        def shown(machine: str) -> dict:
            result = subprocess.run([sys.executable, str(CLI), "--repo", str(fixture.repo), "machine", "show",
                                     machine], text=True, capture_output=True, check=False,
                                    env={**os.environ, **env})
            require(result.returncode == 0, f"machine show {machine}: {result.stderr}")
            return json.loads(result.stdout)["provisioning"]

        for machine in ("srv-01", "dev-01", "srv-03"):
            require(shown(machine)["status"] == "finished" and shown(machine)["text"] == "Provisioned",
                    f"machine show does not read {machine}'s finished receipt: {shown(machine)}")
        require((base / "verified.log").read_text().split() == ["dev-01"],
                "the workstation's last step did not verify it")
        factory("machine", "create", "server-arch", "srv-04", "--resource-profile", "custom",
                "--memory-mb", "2048", "--vcpus", "2", "--disk-gib", "16", "--project")
        rc, _, _, _ = run(module, fixture, ["srv-04"], fail_step="vm-guest-inventory")
        (base / "fail").unlink()
        failed = shown("srv-04")
        require(rc == 3 and failed["status"] == "incomplete"
                and failed["text"] == "Provisioning incomplete: step 2 of 3 "
                                      "(Publish the inventory and pin the SSH host key)"
                and failed["resume"] == "privatestack-machine-provision srv-04 --from 2",
                f"machine show reads a failed provisioning as {failed}")
        factory("machine", "create", "server-arch", "srv-05", "--resource-profile", "custom",
                "--memory-mb", "2048", "--vcpus", "2", "--disk-gib", "16", "--project")
        unknown = shown("srv-05")
        require(unknown["status"] == "unknown" and unknown["text"] == "Not verified yet"
                and unknown["resume"] == "hyperlabctl machine verify-existing srv-05 --asserted-earlier-steps",
                f"machine show reads a Machine without a receipt as {unknown}")

        # A run that died without a word (SIGKILL, power loss) leaves its
        # receipt "running"; the command the reading offers resumes it.
        factory("machine", "create", "server-arch", "srv-06", "--resource-profile", "custom",
                "--memory-mb", "2048", "--vcpus", "2", "--disk-gib", "16", "--project")
        rc, _, _, _ = run(module, fixture, ["srv-06"], fail_step="vm-guest-inventory")
        (base / "fail").unlink()
        (base / "calls.jsonl").unlink()
        path = fixture.receipts / "srv-06.json"
        dead = json.loads(path.read_text())
        dead.update(state="running", ended_at=None, reason="")
        dead["steps"][1].update(result="running", exit=None)
        path.write_text(json.dumps(dead))
        offered = shown("srv-06")
        require(rc == 3 and offered["receipt"] == "interrupted" and offered["resume"].endswith(" --from 2"),
                f"a dead run reads {offered}")
        rc, calls, _, _ = run(module, fixture, shlex.split(offered["resume"])[1:])
        receipt = fixture.receipt("srv-06")
        require(rc == 0 and len(calls) == 2 and receipt["state"] == "finished" and receipt["from_step"] == 2
                and shown("srv-06")["status"] == "finished",
                f"the offered command did not resume a dead run: {rc} {argvs(calls)} {receipt}")

        # The rows the Machines view gets carry the same reading, also when
        # libvirt cannot be read.
        from types import SimpleNamespace

        from hyperlabctl.commands import machine as machine_command
        context = SimpleNamespace(config=SimpleNamespace(repo_root=fixture.repo))
        with patch.object(machine_command.doc, "build", lambda ctx, only: {"domains": None}):
            rows = {row["name"]: row for row in
                    machine_command.build_product_inventory(context, state_home=state)["machines"]}
        require(rows["srv-01"]["provisioning"]["status"] == "finished"
                and rows["srv-04"]["provisioning"] == failed and rows["srv-05"]["provisioning"] == unknown
                and rows["dev-02"]["provisioning"]["status"] == "unknown",
                f"the inventory rows do not carry the provisioning: "
                f"{ {name: row['provisioning']['text'] for name, row in rows.items()} }")


# --- the real program on a real PTY ----------------------------------------

LAUNCHER = """\
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("provisioner", {source!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.CLI, module.ANSIBLE, module.OPENSSL = {cli!r}, {ansible!r}, {openssl!r}
module.POINTER = Path({pointer!r})
module.STATE_HOME = Path({state!r})
sys.exit(module.entry(sys.argv[1:]))
"""


class Terminal:
    """The provisioner in its own session, on a PTY that is its controlling terminal."""

    def __init__(self, fixture: Fixture, machine: str) -> None:
        launcher = fixture.base / "launcher.py"
        launcher.write_text(LAUNCHER.format(source=str(SOURCE), cli=str(fixture.cli),
                                            ansible=str(fixture.ansible), openssl=str(fixture.openssl),
                                            pointer=str(fixture.pointer), state=str(fixture.state)))
        env = {"PATH": "/usr/local/bin:/usr/bin", "HOME": str(fixture.base),
               "XDG_RUNTIME_DIR": str(fixture.runtime), "LANG": "C.UTF-8", "TERM": "xterm-256color"}
        self.transcript = b""
        self.status: int | None = None
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.chdir(fixture.repo)
                os.execve(sys.executable, [sys.executable, "-I", str(launcher), machine], env)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd

    def pump(self, timeout: float) -> None:
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if ready:
            try:
                data = os.read(self.fd, 65536)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                data = b""
            self.transcript += data

    def expect(self, text: str, deadline: float = 20) -> None:
        end = time.monotonic() + deadline
        while text.encode() not in self.transcript:
            require(time.monotonic() < end and self.alive(),
                    f"the provisioner never printed {text!r}: {self.transcript[-400:]!r}")
            self.pump(0.2)

    def answer(self, prompt: str, value: str) -> None:
        seen = self.transcript.count(prompt.encode())
        end = time.monotonic() + 20
        while self.transcript.count(prompt.encode()) <= seen:
            require(time.monotonic() < end and self.alive(),
                    f"no prompt {prompt!r}: {self.transcript[-400:]!r}")
            self.pump(0.2)
        os.write(self.fd, (value + "\n").encode())

    def alive(self) -> bool:
        if self.status is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.status = status
        return self.status is None

    def wait(self, deadline: float = 30) -> int:
        end = time.monotonic() + deadline
        while self.alive():
            if time.monotonic() > end:
                os.kill(self.pid, signal.SIGKILL)
                raise AssertionError(f"the provisioner did not end: {self.transcript[-400:]!r}")
            self.pump(0.1)
        with contextlib.suppress(OSError):
            while True:
                ready, _, _ = select.select([self.fd], [], [], 0)
                if not ready:
                    break
                data = os.read(self.fd, 65536)
                if not data:
                    break
                self.transcript += data
        os.close(self.fd)
        return self.status


def secret_free(fixture: Fixture, transcript: bytes) -> None:
    require(SECRET.encode() not in transcript, "the password was echoed into the terminal")
    for call in fixture.calls:
        require(SECRET not in json.dumps(call["argv"]) and SECRET not in json.dumps(call["env"]),
                f"the password reached a playbook's argv or environment: {call['argv']}")
    for call in fixture.log("openssl.jsonl"):
        require(SECRET not in json.dumps(call["argv"]) and SECRET not in json.dumps(call["env"]),
                "the password reached openssl's argv or environment")


def check_terminal_success(module) -> None:
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-p", True, Path(temp) / "runtime"))
        terminal = Terminal(fixture, "dev-p")
        terminal.answer("New password for the Machine account: ", SECRET)
        terminal.answer("Repeat it: ", SECRET)
        status = terminal.wait()
        require(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0,
                f"workstation provisioning failed on a PTY: {status} {terminal.transcript[-400:]!r}")
        require(terminal.transcript.count(b"New password for the Machine account: ") == 1
                and terminal.transcript.count(b"Repeat it: ") == 1,
                "the password was not asked exactly twice")
        secret_free(fixture, terminal.transcript)
        openssl = fixture.log("openssl.jsonl")
        require(len(openssl) == 1 and openssl[0]["argv"] == ["passwd", "-6", "-stdin"]
                and openssl[0]["stdin"] == SECRET + "\n",
                f"openssl did not get the password on stdin alone: {[o['argv'] for o in openssl]}")
        calls = fixture.calls
        require(len(calls) == 5, f"workstation steps on a PTY: {[c['argv'] for c in calls]}")
        require(all(call["tty"] and call["controlling_tty"] for call in calls),
                "a step ran without the operation terminal, where its become prompt goes")
        first = calls[2]
        require(first.get("file_mode") == 0o600 and first.get("dir_mode") == 0o700
                and first["file_uid"] == os.getuid() and first["dir_uid"] == os.getuid()
                and first["dir"] == str(fixture.private), f"hash file not private: {first.get('file_mode')} {first.get('dir_mode')} {first.get('dir')}")
        hashed = first["content"].split("'")[1]
        require(module.HASH_RE.fullmatch(hashed) and hashed.startswith("$6$"),
                f"not a SHA-512 crypt hash: {first['content']!r}")
        require(all("file" not in call for call in calls[:2] + calls[3:]),
                "the hash file reached a step other than the first profile pass")
        require(stat.S_IMODE(fixture.private.stat().st_mode) == 0o700 and not list(fixture.private.iterdir()),
                "the hash file outlived a successful run")


def check_terminal_failure(module) -> None:
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-f", True, Path(temp) / "runtime"))
        (fixture.base / "fail").write_text("guest-arch-dev-vfio.yml -e")
        terminal = Terminal(fixture, "dev-f")
        terminal.answer("New password for the Machine account: ", SECRET)
        terminal.answer("Repeat it: ", SECRET)
        status = terminal.wait()
        require(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 3,
                f"a failed profile pass did not end the run with its status: {status}")
        require(len(fixture.calls) == 3, f"steps ran after a failure: {[c['argv'] for c in fixture.calls]}")
        require(not list(fixture.private.iterdir()), "a failed step left the hash file")
        secret_free(fixture, terminal.transcript)


def check_terminal_spawn_failure(module) -> None:
    """The first profile pass cannot be started after its hash file was
    written: no playbook exists to stop, the file still goes and no later
    step runs."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-x", True, Path(temp) / "runtime"))
        (fixture.base / "unspawnable").write_text("vm-guest-inventory.yml")
        terminal = Terminal(fixture, "dev-x")
        terminal.answer("New password for the Machine account: ", SECRET)
        terminal.answer("Repeat it: ", SECRET)
        status = terminal.wait()
        require(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 2
                and b"HyperLab provisioning refused" in terminal.transcript,
                f"a playbook that could not be started was not refused: {status} {terminal.transcript[-400:]!r}")
        require(len(fixture.log("openssl.jsonl")) == 1, "fixture: the password was not hashed")
        require(not list(fixture.private.iterdir()), "the hash file outlived a playbook that could not start")
        require(len(fixture.calls) == 2, f"a step ran after a failed start: {argvs(fixture.calls)}")
        secret_free(fixture, terminal.transcript)


def check_terminal_signals(module) -> None:
    """A real signal while the first profile pass holds the hash file."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp), steps("dev-s", True, Path(temp) / "runtime"))
            (fixture.base / "hold").write_text("guest-arch-dev-vfio.yml -e")
            terminal = Terminal(fixture, "dev-s")
            child = None
            try:
                terminal.answer("New password for the Machine account: ", SECRET)
                terminal.answer("Repeat it: ", SECRET)
                ready = fixture.base / "ready"
                end = time.monotonic() + 20
                while not ready.exists():
                    require(time.monotonic() < end and terminal.alive(),
                            f"the first profile pass never started: {terminal.transcript[-400:]!r}")
                    terminal.pump(0.1)
                handshake = json.loads(ready.read_text())
                child = handshake["pid"]
                require(Path(handshake["file"]).is_file(), "fixture: no hash file at the handshake")
                os.kill(terminal.pid, sig)
                status = terminal.wait()
            finally:
                if terminal.alive():
                    os.kill(terminal.pid, signal.SIGKILL)
                    terminal.wait()
            name = signal.Signals(sig).name
            gone = False
            for _ in range(50):
                try:
                    os.kill(child, 0)
                except ProcessLookupError:
                    gone = True
                    break
                time.sleep(0.1)
            if not gone:
                os.kill(child, signal.SIGKILL)
            require(not Path(handshake["file"]).exists() and not list(fixture.private.iterdir()),
                    f"the hash file outlived {name}")
            require(not (os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0),
                    f"{name} was reported as success")
            require(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 128 + sig,
                    f"{name} did not end the provisioner through its handler: {status}")
            require(len(fixture.calls) == 3, f"a step ran after {name}: {[c['argv'] for c in fixture.calls]}")
            require(gone, f"the running playbook outlived {name}")
            stopped = fixture.base / "terminated"
            require(stopped.exists() and json.loads(stopped.read_text()) == {"file_present": True},
                    f"after {name} the running playbook was not stopped before its hash file went")
            secret_free(fixture, terminal.transcript)
            receipt = fixture.receipt("dev-s")
            require(receipt["state"] == "interrupted" and name in receipt["reason"]
                    and results(receipt) == [("ok", 0)] * 2 + [("interrupted", None)] + [("pending", None)] * 3,
                    f"{name} was not recorded as an interrupted step 3: {receipt}")
            shown = reading(fixture, "dev-s")
            require(shown["status"] == "incomplete" and shown["receipt"] == "interrupted"
                    and shown["text"].startswith("Provisioning incomplete: step 3 of 6")
                    and shown["resume"] == "privatestack-machine-provision dev-s --from 3",
                    f"after {name} the Machine reads {shown}")
            require(b"--from 3" in terminal.transcript, f"after {name} the terminal does not say how to resume")


def check_terminal_last_step(module) -> None:
    """The last step cut short: by SIGTERM the receipt says interrupted, by
    SIGKILL it still says running, which no lock holds; neither is finished."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp), steps("srv-k", False, Path(temp) / "runtime"))
            (fixture.base / "hold").write_text("guest-close-access.yml")
            terminal = Terminal(fixture, "srv-k")
            child = None
            try:
                ready = fixture.base / "ready"
                end = time.monotonic() + 20
                while not ready.exists():
                    require(time.monotonic() < end and terminal.alive(),
                            f"the last step never started: {terminal.transcript[-400:]!r}")
                    terminal.pump(0.1)
                child = json.loads(ready.read_text())["pid"]
                os.kill(terminal.pid, sig)
                status_code = terminal.wait()
            finally:
                if terminal.alive():
                    os.kill(terminal.pid, signal.SIGKILL)
                    terminal.wait()
                if child is not None:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(child, signal.SIGKILL)
            name = signal.Signals(sig).name
            receipt = fixture.receipt("srv-k")
            expected = "interrupted" if sig == signal.SIGTERM else "running"
            require(not (os.WIFEXITED(status_code) and os.WEXITSTATUS(status_code) == 0)
                    and receipt["state"] == expected
                    and results(receipt) == [("ok", 0), ("ok", 0), (expected, None)],
                    f"{name} in the last step left {receipt}")
            shown = reading(fixture, "srv-k", False)
            require(shown["status"] == "incomplete" and shown["receipt"] == "interrupted"
                    and shown["text"].startswith("Provisioning incomplete: step 3 of 3")
                    and shown["resume"] == "privatestack-machine-provision srv-k --from 3",
                    f"{name} in the last step reads {shown}")


def check_terminal_repeated_signals(module) -> None:
    """More ending signals arrive while the cancelled run cleans up, as when
    the runner is stopped: its PTY hangs up, it terminates the provisioner,
    systemd signals the unit. The first one ends the run; the others do not
    cut its cleanup short."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-r", True, Path(temp) / "runtime"))
        (fixture.base / "hold").write_text("guest-arch-dev-vfio.yml -e")
        (fixture.base / "linger").write_text("2")
        terminal = Terminal(fixture, "dev-r")
        try:
            terminal.answer("New password for the Machine account: ", SECRET)
            terminal.answer("Repeat it: ", SECRET)
            ready = fixture.base / "ready"
            end = time.monotonic() + 20
            while not ready.exists():
                require(time.monotonic() < end and terminal.alive(),
                        f"the first profile pass never started: {terminal.transcript[-400:]!r}")
                terminal.pump(0.1)
            handshake = json.loads(ready.read_text())
            os.kill(terminal.pid, signal.SIGTERM)
            for later in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT) * 3:
                terminal.pump(0.2)
                if terminal.alive():
                    os.kill(terminal.pid, later)
            status = terminal.wait()
        finally:
            if terminal.alive():
                os.kill(terminal.pid, signal.SIGKILL)
                terminal.wait()
        require(not Path(handshake["file"]).exists() and not list(fixture.private.iterdir()),
                "the hash file outlived repeated signals")
        require(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 128 + signal.SIGTERM,
                f"a later signal took over the cancelled run: {status}")
        require(len(fixture.calls) == 3, f"a step ran after SIGTERM: {argvs(fixture.calls)}")
        stopped = fixture.base / "terminated"
        require(stopped.exists() and json.loads(stopped.read_text()) == {"file_present": True},
                "the running playbook was not stopped before its hash file went")
        secret_free(fixture, terminal.transcript)


# --- the receipt -------------------------------------------------------------

def reading(fixture: Fixture, machine: str, workstation: bool = True, digest: str = DIGEST,
           repo: Path | None = None) -> dict:
    """What hyperlabctl reads of this Machine's receipt."""
    return provisioning_status(record(machine, *(WORKSTATION if workstation else SERVER)),
                               record_sha256=digest, state_home=fixture.state, repo_root=repo)


def results(receipt: dict) -> list[tuple]:
    return [(step["result"], step["exit"]) for step in receipt["steps"]]


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def check_receipts(module) -> None:
    """Only a run whose every step ended with 0 writes "finished"; every
    other end of a run reads incomplete, with the command that resumes it."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("srv-a", False, Path(temp) / "runtime"))
        rc, calls, _, output = run(module, fixture, ["srv-a"])
        receipt = fixture.receipt("srv-a")
        require(rc == 0 and receipt is not None and receipt["state"] == "finished"
                and results(receipt) == [("ok", 0)] * 3 and receipt["record_sha256"] == DIGEST
                and receipt["from_step"] == 1 and receipt["ended_at"] is not None,
                f"a server run that ended with 0 everywhere is not finished: {rc} {receipt}")
        log = fixture.receipts / "srv-a.log"
        require(mode(fixture.receipts) == 0o700 and mode(fixture.receipts / "srv-a.json") == 0o600
                and mode(log) == 0o600, "the receipt, its directory or the log is not private")
        text = log.read_text()
        require(all(f"fixture playbook output: {call['argv'][0]}" in text for call in calls[:2])
                and "playbooks/guest-close-access.yml" in text and "=== Step 3/3" in text
                and "srv-a is provisioned." in text,
                f"the log does not keep the steps' output: {text[-400:]!r}")
        require("fixture playbook output" in output, "the steps' output no longer reaches the terminal")
        shown = reading(fixture, "srv-a", False)
        require(shown["status"] == "finished" and shown["text"] == "Provisioned" and shown["resume"] is None
                and shown["log"] == str(log), f"a finished receipt reads {shown}")

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-a", True, Path(temp) / "runtime"))
        rc, calls, _, _ = run(module, fixture, ["dev-a"], passwords=[SECRET, SECRET])
        receipt = fixture.receipt("dev-a")
        require(rc == 0 and receipt["state"] == "finished" and results(receipt) == [("ok", 0)] * 6
                and [step["id"] for step in receipt["steps"]] == list(WORKSTATION_STEP_IDS),
                f"a workstation run that ended with 0 everywhere is not finished: {rc} {receipt}")
        require(fixture.log("cli.jsonl")[-1][-3:] == ["machine", "verify-provisioning", "dev-a"],
                f"the last step is not the verification: {fixture.log('cli.jsonl')}")
        logged = (fixture.receipts / "dev-a.log").read_text()
        require(SECRET not in logged and "verified by the fixture" in logged,
                "the log lost the verification's output or holds the password")
        # A second run keeps the first one's log beside its own.
        (fixture.base / "calls.jsonl").unlink()
        rc, _, _, _ = run(module, fixture, ["dev-a"], passwords=[SECRET, SECRET])
        require(rc == 0 and (fixture.receipts / "dev-a.log.1").read_text() == logged,
                "a new run did not keep the previous log")

    # Each place a run can fail, the last step included.
    for label, machine, workstation, token, value, number in (
            ("the domain", "srv-f", False, "fail", "vm-create", 1),
            ("the first profile pass", "dev-f", True, "fail", "guest-arch-dev-vfio.yml -e", 3),
            ("close-access", "dev-g", True, "fail", "guest-close-access", 5),
            ("the verification", "dev-h", True, "verify_rc", "1", 6)):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp), steps(machine, workstation, Path(temp) / "runtime"))
            (fixture.base / token).write_text(value)
            rc, _, _, output = run(module, fixture, [machine], passwords=[SECRET, SECRET])
            receipt = fixture.receipt(machine)
            total = 6 if workstation else 3
            exit_code = 1 if token == "verify_rc" else 3
            require(rc == exit_code and receipt["state"] == "failed"
                    and results(receipt) == [("ok", 0)] * (number - 1) + [("failed", exit_code)]
                    + [("pending", None)] * (total - number),
                    f"a failure of {label} was not recorded as a failed step {number}: {rc} {receipt}")
            shown = reading(fixture, machine, workstation)
            label_text = receipt["steps"][number - 1]["label"]
            resume = f"privatestack-machine-provision {machine}" + (f" --from {number}" if number > 1 else "")
            require(shown["status"] == "incomplete" and shown["receipt"] == "failed"
                    and shown["text"] == f"Provisioning incomplete: step {number} of {total} ({label_text})"
                    and shown["resume"] == resume and shown["step"] == number,
                    f"a failure of {label} reads {shown}")
            require(reading(fixture, machine, workstation, repo=fixture.repo)["resume"]
                    == resume, "the resume command exposes the checkout")
            require(resume in output, f"the terminal does not say how to resume: {output[-300:]!r}")

    # A refusal in the middle of the run is a failed step too.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-c", True, Path(temp) / "runtime"))
        rc, _, _, _ = run(module, fixture, ["dev-c"], passwords=["one-password", "two-password"] * 3)
        receipt = fixture.receipt("dev-c")
        require(isinstance(rc, str) and "no password" in rc and receipt["state"] == "failed"
                and results(receipt)[2] == ("failed", None) and "no password" in receipt["reason"],
                f"a refused password was not recorded as a failed step: {receipt}")
        require(reading(fixture, "dev-c")["text"].startswith("Provisioning incomplete: step 3 of 6"),
                "a refused password does not read incomplete")

    # The terminal hint can be copied from inside the checkout without revealing its path.
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp) / "check out; $(x)"
        base.mkdir()
        fixture = Fixture(base, steps("srv-q", False, base / "runtime"))
        (fixture.base / "fail").write_text("vm-guest-inventory")
        rc, _, _, output = run(module, fixture, ["srv-q"])
        resume = reading(fixture, "srv-q", False, repo=fixture.repo.resolve())["resume"]
        require(rc == 3 and resume == "privatestack-machine-provision srv-q --from 2"
                and output.splitlines()[-1] == f"  {resume}", f"wrong terminal resume hint: {output[-300:]!r}")


def check_resume(module) -> None:
    """`--from N` continues only what hyperlabctl read as failed or
    interrupted for the same steps, never past a step that did not end with 0."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-r", True, Path(temp) / "runtime"))
        (fixture.base / "fail").write_text("guest-close-access")
        rc, _, _, _ = run(module, fixture, ["dev-r"], passwords=[SECRET, SECRET])
        require(rc == 3, f"fixture: close-access did not fail: {rc}")
        (fixture.base / "fail").unlink()
        (fixture.base / "calls.jsonl").unlink()
        fixture.record(record("dev-r", *WORKSTATION, reading(fixture, "dev-r")))
        failed = (fixture.receipts / "dev-r.json").read_bytes()
        for args in (["dev-r", "--from", "6"], ["dev-r", "--from", "7"]):
            rc, calls, prompts, _ = run(module, fixture, args)
            require(isinstance(rc, str) and not calls and not prompts
                    and (fixture.receipts / "dev-r.json").read_bytes() == failed,
                    f"{args} skipped the failed step: {rc} {argvs(calls)}")
        rc, calls, prompts, _ = run(module, fixture, ["dev-r", "--from", "5"])
        receipt = fixture.receipt("dev-r")
        require(rc == 0 and [call["argv"][-1] for call in calls] == ["playbooks/guest-close-access.yml"]
                and not prompts and receipt["state"] == "finished" and receipt["from_step"] == 5
                and results(receipt) == [("ok", 0)] * 6,
                f"resuming at the failed step did not finish the run: {rc} {argvs(calls)} {receipt}")
        fixture.record(record("dev-r", *WORKSTATION, reading(fixture, "dev-r")))
        finished = (fixture.receipts / "dev-r.json").read_bytes()
        (fixture.base / "calls.jsonl").unlink()
        rc, calls, _, _ = run(module, fixture, ["dev-r", "--from", "5"])
        require(isinstance(rc, str) and "only a failed or interrupted" in rc and not calls
                and (fixture.receipts / "dev-r.json").read_bytes() == finished,
                f"a finished provisioning was resumed: {rc}")

    # What `machine show` says once the lock is held decides: a run that
    # finished in between is not resumed; a receipt still "running", which
    # only this run's lock now holds, is a dead run and is.
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-o", True, Path(temp) / "runtime"))
        (fixture.base / "fail").write_text("guest-close-access")
        rc, _, _, _ = run(module, fixture, ["dev-o"], passwords=[SECRET, SECRET])
        (fixture.base / "fail").unlink()
        (fixture.base / "calls.jsonl").unlink()
        (fixture.base / "cli.jsonl").unlink()
        failed = reading(fixture, "dev-o")
        fixture.record(record("dev-o", *WORKSTATION, failed))
        before = (fixture.receipts / "dev-o.json").read_bytes()
        finished = {**failed, "status": "finished", "receipt": "finished", "step": None}
        (fixture.base / "record-locked.json").write_text(json.dumps(record("dev-o", *WORKSTATION, finished)))
        rc, calls, _, _ = run(module, fixture, ["dev-o", "--from", "5"])
        require(isinstance(rc, str) and "only a failed or interrupted" in rc and not calls
                and (fixture.receipts / "dev-o.json").read_bytes() == before
                and [entry[-2] for entry in fixture.log("cli.jsonl") if "show" in entry] == ["show", "show"],
                f"a run that finished before the lock was taken was resumed: {rc} {argvs(calls)}")
        (fixture.base / "cli.jsonl").unlink()
        live = {**failed, "receipt": "running", "running": True, "resume": None}
        (fixture.base / "record-locked.json").write_text(json.dumps(record("dev-o", *WORKSTATION, live)))
        rc, calls, _, _ = run(module, fixture, ["dev-o", "--from", "5"])
        require(rc == 0 and fixture.receipt("dev-o")["state"] == "finished",
                f"a dead run, read under this run's own lock, was not resumed: {rc} {argvs(calls)}")

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-q", True, Path(temp) / "runtime"))
        (fixture.base / "fail").write_text("guest-arch-dev-vfio.yml")
        rc, _, _, _ = run(module, fixture, ["dev-q"], passwords=[SECRET, SECRET])
        receipt = fixture.receipt("dev-q")
        require(rc == 3 and results(receipt)[2] == ("failed", 3), f"fixture: profile-first did not fail: {receipt}")
        (fixture.base / "fail").unlink()
        (fixture.base / "calls.jsonl").unlink()
        fixture.record(record("dev-q", *WORKSTATION, reading(fixture, "dev-q")))
        rc, calls, prompts, _ = run(module, fixture, ["dev-q", "--from", "3"], passwords=[SECRET, SECRET])
        require(rc == 0 and len(calls) == 3 and len(prompts) == 2 and fixture.receipt("dev-q")["state"] == "finished"
                and not list(fixture.private.iterdir()),
                f"resuming at the first profile pass did not ask again and finish: {rc} {argvs(calls)}")

    cases = {
        "no receipt": {"status": "unknown", "receipt": "missing", "record_sha256": DIGEST},
        "another plan's steps": {"status": "incomplete", "receipt": "failed", "record_sha256": DIGEST,
                                 "step": 3, "step_ids": ["create-domain", "inventory", "close-access"]},
        "a running provisioning": {"status": "incomplete", "receipt": "running", "record_sha256": DIGEST,
                                   "step": 3, "step_ids": list(WORKSTATION_STEP_IDS)},
        "no first unfinished step": {"status": "incomplete", "receipt": "failed", "record_sha256": DIGEST,
                                     "step": None, "step_ids": list(WORKSTATION_STEP_IDS)},
    }
    for label, provisioning in cases.items():
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp), steps("dev-p", True, Path(temp) / "runtime"))
            fixture.record(record("dev-p", *WORKSTATION, provisioning))
            rc, calls, prompts, _ = run(module, fixture, ["dev-p", "--from", "3"], passwords=[SECRET] * 2)
            require(isinstance(rc, str) and not calls and not prompts and not fixture.state.exists(),
                    f"--from resumed {label}: {rc} {argvs(calls)}")


def check_lock(module) -> None:
    """One run per Machine; a reader tells a live run from a dead one."""
    import fcntl
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-l", True, Path(temp) / "runtime"))
        rc, _, _, _ = run(module, fixture, ["dev-l"], passwords=[SECRET, SECRET])
        require(rc == 0, f"fixture: the first run failed: {rc}")
        (fixture.base / "calls.jsonl").unlink()
        path = fixture.receipts / "dev-l.json"
        document = json.loads(path.read_text())
        document.update(state="running", ended_at=None)
        document["steps"][2:] = [dict(step, result="pending", exit=None) for step in document["steps"][2:]]
        document["steps"][2].update(result="running")
        path.write_text(json.dumps(document))
        before = path.read_bytes()
        fd = os.open(fixture.receipts / "dev-l.lock", os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            rc, calls, prompts, _ = run(module, fixture, ["dev-l"], passwords=[SECRET, SECRET])
            require(isinstance(rc, str) and "another provisioning" in rc and not calls and not prompts
                    and path.read_bytes() == before, f"a second run started while one held the lock: {rc}")
            shown = reading(fixture, "dev-l")
            require(shown["status"] == "incomplete" and shown["receipt"] == "running" and shown["running"]
                    and shown["resume"] is None and shown["text"].endswith("running now"),
                    f"a live run reads {shown}")
        finally:
            os.close(fd)
        shown = reading(fixture, "dev-l")
        require(shown["status"] == "incomplete" and shown["receipt"] == "interrupted" and not shown["running"]
                and shown["resume"] == "privatestack-machine-provision dev-l --from 3",
                f"a run that died without recording its end reads {shown}")

        # A reader's shared probe for an instant does not refuse a run.
        fd = os.open(fixture.receipts / "dev-l.lock", os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_SH)
        release = threading.Timer(0.3, os.close, (fd,))
        release.start()
        try:
            rc, calls, _, _ = run(module, fixture, ["dev-l"], passwords=[SECRET, SECRET])
        finally:
            release.join()
        require(rc == 0 and len(calls) == 5, f"a reader's probe of the lock refused a run: {rc}")

    # The lock is the file at its path. `machine forget` removes it while it
    # holds it, and the next command of that name makes another. A run that
    # waited meanwhile holds a file nobody else will ever find: it is refused
    # before it asks, writes a receipt or opens a log.
    for case, replaced in (("removed", False), ("replaced", True)):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(Path(temp), steps("dev-w", True, Path(temp) / "runtime"))
            fixture.receipts.mkdir(parents=True, mode=0o700)
            lock = fixture.receipts / "dev-w.lock"
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)

            def forgotten(lock=lock, fd=fd, replaced=replaced) -> None:
                lock.unlink()
                if replaced:
                    # Made while the old file is still open: another inode.
                    os.close(os.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
                os.close(fd)

            waited = WaitedFor(forgotten)
            with patch.object(module, "time", waited):
                rc, calls, prompts, _ = run(module, fixture, ["dev-w"], passwords=[SECRET, SECRET])
            require(not waited.pending, f"fixture: the run never waited for the lock that was {case}")
            left = sorted(path.name for path in fixture.receipts.iterdir())
            require(isinstance(rc, str) and "removed or replaced while this run waited" in rc
                    and not calls and not prompts and left == (["dev-w.lock"] if replaced else []),
                    f"a run went on with a lock that was {case} while it waited: {rc} {argvs(calls)} {left}")
            if replaced:
                # The file that is there now is a lock like any other.
                rc, calls, _, _ = run(module, fixture, ["dev-w"], passwords=[SECRET, SECRET])
                require(rc == 0 and len(calls) == 5, f"the lock made after a forget refuses a run: {rc}")


class WaitedFor:
    """The provisioner's `time`, which calls `then` once, the first time the
    run sleeps: a run sleeps only while another process holds its lock."""

    def __init__(self, then) -> None:
        self.pending = [then]

    def __getattr__(self, name: str):
        return getattr(time, name)

    def sleep(self, seconds: float) -> None:
        if self.pending:
            self.pending.pop()()
        time.sleep(seconds)


def check_reader(module) -> None:
    """Whatever cannot be read as this record's finished receipt is never
    "Provisioned"; the provisioner and hyperlabctl agree where it lives."""
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp), steps("dev-v", True, Path(temp) / "runtime"))
        shown = reading(fixture, "dev-v")
        require(shown["status"] == "unknown" and shown["receipt"] == "missing"
                and shown["text"] == "Not verified yet" and shown["asserted"] is False
                and shown["next"] is None
                and shown["checks"] == ["Domain matches spec", "Publish strict inventory",
                                        "SSH with the pinned key", "Guest execution disabled",
                                        "Passwordless sudo closed"]
                and shown["resume"] == "hyperlabctl machine verify-existing dev-v --asserted-earlier-steps",
                f"a Machine without a receipt reads {shown}")
        rc, _, _, _ = run(module, fixture, ["dev-v"], passwords=[SECRET, SECRET])
        require(rc == 0 and reading(fixture, "dev-v")["status"] == "finished", "fixture: no finished receipt")
        path = fixture.receipts / "dev-v.json"
        good = path.read_bytes()
        document = json.loads(good)

        def edited(change):
            def write():
                value = json.loads(good)
                change(value)
                path.write_text(json.dumps(value))
            return write

        def raw(text):
            return lambda: path.write_text(text)

        def linked():
            target = fixture.base / "elsewhere.json"
            target.write_bytes(good)
            path.unlink()
            path.symlink_to(target)

        def steps_of(index, **fields):
            return lambda value: value["steps"][index].update(fields)

        cases = {
            "another record's digest": ("stale", edited(lambda v: v.update(record_sha256="cd" * 32))),
            "another plan's steps": ("stale", edited(lambda v: v.update(steps=v["steps"][:3]))),
            "another Machine": ("unreadable", edited(lambda v: v.update(machine="dev-w"))),
            "a finished run with a failed step": ("unreadable", edited(steps_of(5, result="failed", exit=1))),
            "an ok step with exit 1": ("unreadable", edited(steps_of(4, exit=1))),
            "a boolean exit status": ("unreadable", edited(steps_of(4, exit=False))),
            "a pending step in a finished run": ("unreadable", edited(steps_of(5, result="pending", exit=None))),
            "an ok step after the failed one": ("unreadable", edited(
                lambda v: (v.update(state="failed"), v["steps"][2].update(result="failed", exit=2)))),
            "an unknown state": ("unreadable", edited(lambda v: v.update(state="done"))),
            "an extra field": ("unreadable", edited(lambda v: v.update(ready=True))),
            "a resume past an unfinished step": ("unreadable", edited(
                lambda v: (v.update(state="failed", from_step=6),
                           v["steps"][2].update(result="failed", exit=2),
                           [step.update(result="pending", exit=None) for step in v["steps"][3:]]))),
            "a repeated key": ("unreadable", raw(good.decode().replace('"state"', '"state": "failed", "state"', 1))),
            "no JSON": ("unreadable", raw("state: finished\n")),
            "a link": ("unreadable", linked),
            "a readable mode": ("unreadable", lambda: (path.write_bytes(good), path.chmod(0o644))),
            "an open directory": ("unreadable", lambda: (path.write_bytes(good), fixture.receipts.chmod(0o755))),
        }
        for label, (receipt, change) in cases.items():
            path.unlink(missing_ok=True)
            path.write_bytes(good)
            path.chmod(0o600)
            fixture.receipts.chmod(0o700)
            change()
            shown = reading(fixture, "dev-v")
            require(shown["status"] == "unknown" and shown["receipt"] == receipt
                    and shown["text"] == "Provisioning unknown" and shown["resume"] is not None,
                    f"a receipt with {label} reads {shown}")
        fixture.receipts.chmod(0o700)
        path.unlink()
        path.write_bytes(good)
        path.chmod(0o600)
        require(document["state"] == "finished" and reading(fixture, "dev-v")["status"] == "finished",
                "fixture: the restored receipt does not read finished")

        # Where the provisioner writes is where hyperlabctl reads.
        module.STATE_HOME = None
        for environment, removed in (({"XDG_STATE_HOME": str(fixture.base / "xdg")}, ()),
                                     ({"HOME": str(fixture.base / "home")}, ("XDG_STATE_HOME",))):
            with patch.dict(os.environ, environment):
                for name in removed:
                    os.environ.pop(name, None)
                require(module.state_dir() == receipt_directory(None),
                        f"the provisioner and hyperlabctl disagree on the receipts: {environment}")



EARLIER = ("create-domain", "inventory", "profile-first", "profile-second", "close-access")
CHECK_IDS = ("domain", "inventory", "ssh", "agent", "sudo")


def verification_receipt(state: str = "verified", asserted: tuple = EARLIER, *, failed: str = "",
                         reason: str = "") -> dict:
    """A verification receipt of dev-v, a workstation without Looking Glass."""
    steps_ = [{"id": step, "label": step, "result": "operator-asserted", "exit": None} for step in asserted]
    for step in CHECK_IDS:
        if failed and any(item["result"] in ("failed", "pending") for item in steps_):
            steps_.append({"id": step, "label": step, "result": "pending", "exit": None})
        elif step == failed:
            steps_.append({"id": step, "label": step, "result": "failed", "exit": 1})
        else:
            steps_.append({"id": step, "label": step, "result": "ok", "exit": 0})
    return {"schema": 1, "machine": "dev-v", "record_sha256": DIGEST, "state": state,
            "started_at": "2026-12-01T10:00:00Z", "ended_at": "2026-12-01T10:01:00Z", "from_step": 1,
            "reason": reason, "steps": steps_}


def check_without_domain() -> None:
    """A Machine libvirt does not list is never provisioned nor waiting to be
    verified, whatever its receipt says; a listed one reads as before."""
    import fcntl

    sys.path.insert(0, str(ROOT / "tests"))
    from c10_machine_cli_product_inventory_contract import run_cli, runtime_domain

    from hyperlabctl import cli
    from hyperlabctl.commands import machine
    from hyperlabctl.config import Config, Context
    from hyperlabctl.machine_provision import (
        ACCESS_OPEN,
        ASSERTED,
        earlier_step_ids,
        step_ids,
        verification_checks,
    )
    from hyperlabctl.machine_registry import record_sha256
    from hyperlabctl.runner import RecordedRunner

    with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
        root, state = Path(temp), Path(temp) / "state"
        for directory in ("templates", "images"):
            shutil.copytree(ROOT / directory, root / directory)
        (root / "vm-specs").mkdir()
        value = run_cli(root, state, "create", "server-arch", "srv-g", "--owner", "tester",
                        "--network-profile", "services", "--project")["machine"]
        listed = runtime_domain("srv-g", state="running", device_profile=value["device_capability"],
                                provenance=value["network_profile"], product_managed=True,
                                image=value["image"]["id"], image_sha256=value["image"]["sha256"])
        # Any domain libvirt lists is there: shut off, or not the recorded one.
        present = {"running": listed, "shut off": dict(listed, state="shut off"),
                   "configuration-drift": dict(listed, image_sha256="0" * 64)}
        stack.enter_context(patch.dict(os.environ, XDG_STATE_HOME=str(state)))
        receipts = receipt_directory(state)
        receipts.mkdir(mode=0o700)
        path = receipts / "srv-g.json"

        def write(status: str, results: list[str], ids: list[str] | None = None, reason: str = "") -> bytes:
            exits = {"ok": 0, "failed": 1}
            path.write_text(json.dumps({
                "schema": 1, "machine": "srv-g", "record_sha256": record_sha256("srv-g", state_home=state),
                "state": status, "started_at": "2026-12-20T10:00:00Z",
                "ended_at": None if status == "running" else "2026-12-20T10:01:00Z", "from_step": 1, "reason": reason,
                "steps": [{"id": step, "label": step, "result": result, "exit": exits.get(result)}
                          for step, result in zip(ids or step_ids(value), results, strict=True)]}))
            path.chmod(0o600)
            return path.read_bytes()

        def inventory(domains: list[dict], *flags: str) -> str:
            output = io.StringIO()
            ctx = Context(Config(repo_root=root, read_files=False), RecordedRunner())
            with patch.object(machine.doc, "build", return_value={"domains": domains}), \
                    contextlib.redirect_stdout(output):
                require(cli.main(["machine", "inventory", *flags], ctx=ctx) == 0, "fixture inventory failed")
            return output.getvalue()

        def row(domains: list[dict]) -> dict:
            return json.loads(inventory(domains, "--json"))["machines"][0]

        absent = row([])
        require(absent["state"] == "not-created" and absent["provisioning"]["text"] == "Not created"
                and absent["provisioning"]["receipt"] == "missing" and absent["provisioning"]["resume"] is None,
                f"a Machine without a domain or a receipt reads {absent['provisioning']}")
        require(absent["create_command"] == "privatestack-machine-provision srv-g",
                "a Machine without a domain lost its creation command")
        require(inventory([]).rstrip().endswith("Not created"), "the inventory table does not say Not created")
        created = row([listed])
        require(created["state"] == "running" and created["provisioning"]["text"] == "Not verified yet"
                and created["provisioning"]["resume"] is not None,
                f"a listed Machine without a receipt reads {created['provisioning']}")

        checks = list(verification_checks(value))
        earlier = earlier_step_ids(value)
        for status, results, ids, text in (
                ("finished", ["ok"] * len(step_ids(value)), None, "Provisioned"),
                ("verified", ["ok"] * len(checks), checks, "Provisioning verified 2026-12-20"),
                ("verified", [ASSERTED] * len(earlier) + ["ok"] * len(checks), earlier + checks,
                 "Verified · set up by hand")):
            before = write(status, results, ids)
            gone = row([])["provisioning"]
            require(gone["text"] == "Not created: its domain is gone" and gone["receipt"] == status
                    and gone["resume"] is None, f"a {status} receipt without its domain reads {gone}")
            require(inventory([]).rstrip().endswith("Not created: its domain is gone"),
                    "the inventory table does not say that the domain is gone")
            require(path.read_bytes() == before, "reading the inventory changed the receipt")
            for reads, domain in present.items():
                kept = row([domain])
                require(kept["state"] == reads and kept["provisioning"]["text"] == text,
                        f"a {status} receipt with a domain that is {reads} reads {kept['provisioning']}")
            # A listing that failed proves nothing about the domain.
            unknown = row(None)
            require(unknown["state"] == "runtime-unavailable" and unknown["provisioning"]["text"] == text,
                    f"an unreadable runtime called the domain gone: {unknown['provisioning']}")

        # A failed check described the domain as well: its next command, close
        # the access or verify again, has nothing left to act on.
        passed = checks.index("agent")
        for reason, following in ((ACCESS_OPEN, "close-access"), ("", None)):
            write("verification-failed", ["ok"] * passed + ["failed"] + ["pending"] * (len(checks) - passed - 1),
                  checks, reason)
            kept = row([present["shut off"]])["provisioning"]
            require(kept["text"].startswith("Provisioning incomplete: step ") and kept["next"] == following
                    and kept["resume"] is not None, f"a failed verification with its domain reads {kept}")
            gone = row([])["provisioning"]
            require(gone["text"] == "Not created: its domain is gone" and gone["receipt"] == "verification-failed"
                    and gone["resume"] is None and gone["next"] is None,
                    f"a failed verification without its domain reads {gone}")

        total = len(step_ids(value))
        write("failed", ["failed"] + ["pending"] * (total - 1))
        require(row([])["provisioning"]["text"].startswith(f"Provisioning incomplete: step 1 of {total} ("),
                "a failed creation no longer says where it stopped")
        write("running", ["running"] + ["pending"] * (total - 1))
        lock = receipts / "srv-g.lock"
        lock.touch(mode=0o600)
        with lock.open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            live = row([])
        require(live["state"] == "not-created" and live["provisioning"]["running"] is True
                and live["provisioning"]["step"] == 1 and live["provisioning"]["resume"] is None
                and "create_command" not in live, f"a creation in progress reads {live['provisioning']}")


def check_asserted_reader() -> None:
    """An operator-asserted step is read only in a verified receipt, before
    the observed checks; anywhere else the receipt is unreadable. A check
    that found access open names close-access as the next action."""
    from hyperlabctl.machine_provision import ACCESS_OPEN

    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.receipts.mkdir(parents=True, mode=0o700)
        path = fixture.receipts / "dev-v.json"

        def shown(document: dict) -> dict:
            path.unlink(missing_ok=True)
            path.write_text(json.dumps(document))
            path.chmod(0o600)
            return reading(fixture, "dev-v")

        by_hand = shown(verification_receipt())
        require(by_hand["status"] == "verified" and by_hand["receipt"] == "verified"
                and by_hand["asserted"] is True and by_hand["text"] == "Verified · set up by hand"
                and by_hand["resume"] is None and by_hand["next"] is None,
                f"an asserted verification reads {by_hand}")
        observed = shown(verification_receipt(asserted=()))
        require(observed["status"] == "verified" and observed["asserted"] is False
                and observed["text"] == "Provisioning verified 2026-12-01",
                f"a verification without assertion reads {observed}")
        run_ids = (*EARLIER, "verify")
        factory = {"schema": 1, "machine": "dev-v", "record_sha256": DIGEST, "state": "finished",
                   "started_at": "2026-12-01T10:00:00Z", "ended_at": "2026-12-01T10:01:00Z", "from_step": 1,
                   "reason": "", "steps": [{"id": step, "label": step, "result": "operator-asserted", "exit": None}
                                           for step in run_ids[:5]] + [
                       {"id": "verify", "label": "verify", "result": "ok", "exit": 0}]}
        unreadable = {
            "a finished run with asserted steps": factory,
            "a failed verification with asserted steps": verification_receipt(
                "verification-failed", failed="agent", reason="no"),
            "an asserted step after an observed one": dict(verification_receipt(), steps=[
                *verification_receipt(asserted=())["steps"][:1],
                {"id": "create-domain", "label": "x", "result": "operator-asserted", "exit": None},
                *verification_receipt(asserted=())["steps"][1:]]),
            "an asserted step with an exit status": dict(verification_receipt(), steps=[
                {"id": "create-domain", "label": "x", "result": "operator-asserted", "exit": 0},
                *verification_receipt()["steps"][1:]]),
            "only asserted steps": dict(verification_receipt(), steps=verification_receipt()["steps"][:5]),
        }
        for label, document in unreadable.items():
            value = shown(document)
            require(value["status"] == "unknown" and value["receipt"] == "unreadable"
                    and value["asserted"] is False and value["text"] == "Provisioning unknown",
                    f"a receipt with {label} reads {value}")
        value = shown(verification_receipt(asserted=EARLIER[:3]))
        require(value["status"] == "unknown" and value["receipt"] == "stale",
                f"a receipt asserting other steps than the plan's reads {value}")

        for failed in ("agent", "sudo"):
            value = shown(verification_receipt("verification-failed", (), failed=failed, reason=ACCESS_OPEN))
            require(value["status"] == "incomplete" and value["next"] == "close-access"
                    and value["reason"] == ACCESS_OPEN
                    and value["resume"] == "hyperlabctl machine close-access dev-v",
                    f"access found open at {failed} reads {value}")
        for failed, reason in (("domain", ACCESS_OPEN), ("agent", "the agent did not answer")):
            value = shown(verification_receipt("verification-failed", (), failed=failed, reason=reason))
            require(value["status"] == "incomplete" and value["next"] is None
                    and value["resume"] == "hyperlabctl machine verify-existing dev-v --asserted-earlier-steps",
                    f"a failed {failed} check with {reason!r} offered close-access: {value}")


# --- the last step -----------------------------------------------------------

STUCK = """sender=running
now=1764000100
log_age=4
started=1764000000
line=HyperLab: sender started 2025-11-24T16:00:00+00:00
"""
CONNECTING = STUCK + (
    "line=00:00:00.043 [I] pipewire.c:231 | streamStateChangedCallback | PipeWire stream state change: unconnected -> connecting\n"
    "line=00:00:00.044 [I] pipewire.c:231 | streamStateChangedCallback | PipeWire stream state change: connecting -> paused\n"
)
CAPTURED = CONNECTING + "line=00:00:00.052 [I] app.c:451 | captureStart | ==== [ Capture Start ] ====\n"
NO_CLIENT = STUCK + "line=00:00:03.002 [I]   app.c:933 | captureStop | ==== [ Capture Stop ] ====\n"


def lg_record(device: str = "vfio", mode_name: str = "linux-experimental", template: str = "workstation-dev",
              workspace: str = "dev") -> dict:
    return {"id": "dev-v", "template": {"id": template, "version": 1}, "device_capability": device,
            "presentation": {"workspace_profile": workspace, "looking_glass_mode": mode_name}}


def health_from(text: str) -> dict:
    """What `looking-glass health` reports for a guest whose probe printed `text`."""
    probe = looking_glass.parse_probe(text)
    return {"machine": "dev-v", "agent": "yes", "sender": probe["sender"], "stream": probe["stream"],
            "capture_started": probe["capture_started"],
            "health": looking_glass.verdict(True, probe["sender"], probe["stream"])}


def verified(record_value: dict, sudo=(1, "sudo: a password is required\n"), probes=(CAPTURED,),
             restart_failures: int = 0) -> tuple[dict, dict]:
    calls = {"sudo": 0, "restart": 0, "health": 0, "said": []}
    clock = [0.0]
    answers = list(probes)

    def sudo_probe():
        calls["sudo"] += 1
        if isinstance(sudo, Exception):
            raise sudo
        return sudo

    def restart():
        calls["restart"] += 1
        if calls["restart"] <= restart_failures:
            raise Unavailable("dev-v has no graphical session to capture")

    def health():
        calls["health"] += 1
        return health_from(answers.pop(0) if len(answers) > 1 else answers[0])

    def sleep(seconds):
        clock[0] += seconds

    report = verify_provisioning(record_value, sudo_probe=sudo_probe, restart_capture=restart, health=health,
                                 say=calls["said"].append, sleep=sleep, clock=lambda: clock[0],
                                 deadline=30, poll=3)
    return report, calls


def check_verify() -> None:
    """The final step: sudo must ask for the password, and a VFIO Linux
    Looking Glass sender must get past source selection to Capture Start."""
    report, calls = verified(lg_record())
    require(report["ok"] and report["sudo"] == "refused" and report["looking_glass"] == "captured"
            and calls["restart"] == 1, f"a sender that reached Capture Start failed the step: {report}")
    report, calls = verified(lg_record(), probes=(STUCK,))
    require(not report["ok"] and report["looking_glass"] == "unproven" and "Capture Start" in report["reason"]
            and calls["health"] > 1, f"a sender stopped at source selection passed: {report}")
    report, _ = verified(lg_record(), probes=(NO_CLIENT,))
    require(not report["ok"], f"a sender with no client and no capture passed: {report}")
    report, calls = verified(lg_record(), probes=(STUCK, STUCK, CAPTURED))
    require(report["ok"] and calls["health"] == 3, f"a capture that started later was not seen: {report}")
    report, calls = verified(lg_record(), restart_failures=2)
    require(report["ok"] and calls["restart"] == 3 and any("open looking-glass" in line for line in calls["said"]),
            f"a Machine waiting for its first login was not waited for: {report} {calls}")
    for sudo, label in (((0, ""), "passwordless"), ((255, "ssh: connect to host: refused\n"), "unverified"),
                        ((1, "sudo: unknown user\n"), "unverified"),
                        (Unavailable("SSH inventory is unavailable"), "unverified")):
        report, calls = verified(lg_record(), sudo=sudo)
        require(not report["ok"] and report["sudo"] == label and calls["restart"] == 0 and calls["health"] == 0,
                f"sudo answering {sudo!r} passed the step or went on to Looking Glass: {report}")
    for value in (lg_record(device="standard"), lg_record(mode_name="disabled"),
                  lg_record(device="standard", template="workstation-dev-standard")):
        report, calls = verified(value, probes=(STUCK,))
        require(report["ok"] and report["looking_glass"] == "not-required" and calls["restart"] == 0,
                f"a Machine without VFIO Linux Looking Glass was held to it: {value} {report}")
    try:
        verified(lg_record(template="server-arch", workspace="server"))
    except ContractError:
        pass
    else:
        raise AssertionError("a server, which keeps passwordless sudo, was verified")


def allowed_agent_entries() -> list[dict]:
    from hyperlabctl.machine_provision import CLOSE_ACCESS_RPCS

    defaults = yaml.safe_load((ROOT / "roles/guest_access_close/defaults/main.yml").read_text())
    rpcs = defaults["guest_access_close_agent_rpcs"]
    # The verifier's copy is the list close-access writes into allow-rpcs.
    require(isinstance(rpcs, list) and len(rpcs) == len(set(rpcs)) and set(rpcs) == CLOSE_ACCESS_RPCS,
            "the verifier's close-access calls differ from guest_access_close_agent_rpcs")
    return [{"name": name, "enabled": True} for name in rpcs]


def check_existing() -> None:
    from hyperlabctl.machine_provision import agent_exec_enabled, agent_matches_close_access

    def info(*entries: object) -> str:
        return json.dumps({"return": {"supported_commands": list(entries)}})

    closed = {"name": "guest-exec", "enabled": False}
    allowed = allowed_agent_entries()
    require(agent_matches_close_access(info(*allowed, closed, {"name": "guest-file-write", "enabled": False})),
            "a closed agent's guest-info was not read as closed")
    for answer in (info(*allowed[1:], closed), info(*allowed, closed, allowed[0]),
                   info(*allowed, closed, {"name": "guest-file-write", "enabled": 0}),
                   info(*allowed, closed, None), info(), info(*allowed), info(*allowed, closed, closed),
                   info(*allowed, {"name": "guest-exec", "enabled": True}),
                   info(*allowed, {"name": "guest-exec", "enabled": 0}), info(*allowed, {"name": "guest-exec"}),
                   '{"return": []}', '{"return": {"supported_commands": {}}}', "[]", "", "not json",
                   '{"return": {"supported_commands": []}, "return": {}}'):
        require(not agent_matches_close_access(answer), f"guest-info {answer!r} was read as a closed agent")
        # Only an agent that lists guest-exec as enabled is open; anything
        # else that is not closed is unexplained, not a missing close-access.
        require(agent_exec_enabled(answer) == (answer == info(*allowed, {"name": "guest-exec", "enabled": True})),
                f"guest-info {answer!r} was read wrongly as an open agent")
    for failure in ("sudo", "sudo-unreadable", "sudo-unknown", "ssh-strict", "ssh-path",
                    "ssh-conflict", "ssh-account", "ssh-host", "domain-duplex"):
        check_existing_case(True, failure)
    # Recording the earlier steps as set up by hand takes every check green.
    for server, failure in ((False, ""), (True, ""), (False, "sudo"), (True, "agent-open"), (False, "capture")):
        check_existing_case(server, failure, asserted=True)
    check_existing_case(False, "sudo-nopassword")
    check_existing_case(True, "", server_status="PS")
    check_existing_case(False, "capture-connecting")
    for server, failure in ((False, ""), (False, "sudo"), (False, "capture"),
                            (True, ""), (True, "ssh"), (True, "agent"), (True, "agent-open"),
                            (True, "agent-transport"), (True, "agent-extra"), (True, "record-race"),
                            (True, "domain"), (True, "domain-refusal"), (True, "inventory")):
        check_existing_case(server, failure)


def verification_codec_result(base: Path, codec: str, run) -> int:
    """Evaluate the validator's drift assertion with its strict and legacy comparator results."""
    from jinja2 import Environment, StrictUndefined

    xml = ("<domain><devices><sound model='ich9'><codec type='output'/><audio id='1'/></sound>"
           "<audio id='1' type='spice'/></devices></domain>")
    (base / "expected.xml").write_text(xml)
    (base / "actual.xml").write_text(xml.replace("output", codec))
    compare = [sys.executable, str(ROOT / "tools/guest_xml_contract.py"), "--expected", str(base / "expected.xml"),
               "--actual", str(base / "actual.xml")]
    strict = run(compare, capture_output=True).returncode
    legacy = run([*compare, "--allow-legacy-duplex-codec"], capture_output=True).returncode
    tasks = yaml.safe_load((ROOT / "roles/guest/tasks/validate.yml").read_text())
    assertion = next(task["ansible.builtin.assert"] for group in tasks for task in group.get("block", [])
                     if task["name"] == "Refuse domain drift or an unsafe managed XML migration context")
    env = Environment(undefined=StrictUndefined)
    env.filters["bool"] = bool
    facts = {
        "guest_require_strict_xml": True, "guest_xml_contract_strict": {"rc": strict},
        "guest_has_legacy_duplex_codec": legacy == 0 and strict != 0, "guest_operation": "validate",
        "guest_needs_dac_relabel_migration": False, "guest_needs_spice_sound_migration": False,
        "guest_needs_identity_label_migration": False,
    }
    conditions = [env.compile_expression(condition) for condition in assertion["that"]]
    require(all(check(**{**facts, "guest_require_strict_xml": False}) for check in conditions),
            "ordinary domain validation lost the legacy codec migration")
    return int(not all(check(**facts) for check in conditions))


def check_existing_case(server: bool, failure: str, *, server_status: str = "L", asserted: bool = False) -> None:
    from types import SimpleNamespace

    from hyperlabctl.cli import main as cli_main
    from hyperlabctl.commands import machine, open as connections
    from hyperlabctl.machine_provision import ACCESS_OPEN

    with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
        base = Path(temp)
        (base / "playbooks").mkdir()
        (base / "playbooks/vm-validate.yml").touch()
        value = lg_record(template="server-arch", workspace="server") if server else lg_record()
        name = value["id"]
        stack.enter_context(patch.dict(os.environ, {"XDG_STATE_HOME": temp}))

        def mock(obj, key, **kwargs):
            return stack.enter_context(patch.object(obj, key, **kwargs))

        mock(machine, "read_machine", return_value=value)
        digest = mock(machine, "record_sha256", return_value=DIGEST)
        mock(machine, "project_vm_spec", return_value={"name": name})
        mock(machine, "read_generated_spec", return_value={"name": name})
        mock(connections, "_runtime_inventory_path", return_value=base / "guest.ini")
        publish = mock(connections, "_publish_runtime_inventory",
                       side_effect=Unavailable("publication failed") if failure == "inventory" else None)
        (base / "inventory.ini").touch()
        mock(connections, "_runtime_inventory", return_value=base / "guest.ini")
        mock(connections, "_executable", return_value="ansible-inventory")
        key = str(Path.home() / ".ssh/hyperlab_ed25519")
        hosts = str(Path.home() / ".ssh/hyperlab_known_hosts")
        options = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                   "-o", f"UserKnownHostsFile={hosts}", "-o", "IdentitiesOnly=yes"]
        ssh = ["ssh", "-F", "/dev/null", "-o", "GlobalKnownHostsFile=/dev/null", *options, "-i", key, "test@192.0.2.1"]
        run_local = subprocess.run
        health = mock(looking_glass, "health", return_value=health_from({"capture": STUCK, "capture-connecting": CONNECTING}.get(failure, CAPTURED)))
        mock(looking_glass, "restart_capture", side_effect=AssertionError("restarted capture"))

        def run_probe(argv, **kwargs):
            if argv[:2] == ["/usr/bin/ansible-playbook", "playbooks/vm-validate.yml"]:
                require(argv[2:] == ["-K", "-e", f"guest_spec=vm-specs/.generated/{name}.yml",
                                     "-e", "guest_require_strict_xml=true"], "verification omitted strict XML mode")
                if failure == "domain-duplex" or not failure:
                    rc = verification_codec_result(base, "duplex" if failure else "output", run_local)
                else:
                    rc = 5 if failure == "domain-refusal" else int(failure == "domain")
                return subprocess.CompletedProcess(argv, rc)
            if argv == ["ansible-inventory", "-i", str(base / "inventory.ini"), "-i", str(base / "guest.ini"),
                        "--host", name]:
                args = options.copy()
                if failure == "ssh-strict":
                    del args[2:4]
                if failure == "ssh-path":
                    del args[4:6]
                vars_ = {"ansible_host": "192.0.2.1", "ansible_user": "test", "ansible_ssh_private_key_file": key,
                         "ansible_ssh_common_args": shlex.join(args)}
                if failure == "ssh-conflict":
                    vars_["ansible_ssh_extra_args"] = "-o StrictHostKeyChecking=no"
                if failure in ("ssh-account", "ssh-host"):
                    del vars_["ansible_user" if failure == "ssh-account" else "ansible_host"]
                return subprocess.CompletedProcess(argv, 0, json.dumps(vars_), "")
            if failure.startswith("ssh-") and argv[0] == "ssh":
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv == [*ssh[:-1], "-T", "-o", "ConnectTimeout=1", "-o", "ConnectionAttempts=1", ssh[-1], "true"]:
                return subprocess.CompletedProcess(argv, 255 if failure == "ssh" else 0, "", "Host key verification failed")
            if argv[:-1] == ["virsh", "-c", "qemu:///system", "qemu-agent-command", name] and json.loads(argv[-1]) == {
                "execute": "guest-info"
            }:
                exec_enabled = failure == "agent-open"
                return subprocess.CompletedProcess(argv, 0, json.dumps({"return": {"supported_commands": [
                    *allowed_agent_entries(), {"name": "guest-file-write", "enabled": failure == "agent-extra"},
                    {"name": "guest-exec", "enabled": exec_enabled}]}}), "")
            if argv[:-1] == ["virsh", "-c", "qemu:///system", "qemu-agent-command", name] and json.loads(argv[-1]) == {
                "execute": "guest-exec", "arguments": {"path": "/bin/true"}
            }:
                # An agent that lists guest-exec as enabled would run it.
                require(failure != "agent-open", "guest-exec reached an agent that lists it enabled")
                require(failure != "agent-extra", "guest-exec reached an agent outside the close-access allow-list")
                detail = "agent transport disabled" if failure == "agent-transport" else "guest-exec has been disabled"
                return subprocess.CompletedProcess(argv, int(failure != "agent"), "", detail)
            if argv == [*ssh[:-1], "-T", ssh[-1], "env", "LC_ALL=C", "passwd", "-S"]:
                # A workstation's account is read only once sudo ran without a password.
                require(server or failure in ("sudo", "sudo-nopassword"), "read a workstation's account needlessly")
                state = {"sudo": "P", "sudo-unknown": "?", "sudo-nopassword": "NP"}.get(failure, server_status)
                return subprocess.CompletedProcess(argv, int(failure == "sudo-unreadable"),
                                                   f"test {state} 2026-01-01 0 99999 7 -1", "")
            if argv == [*ssh[:-1], "-T", ssh[-1], "env", "LC_ALL=C", "sudo", "-n", "true"]:
                require(not server or failure == "sudo" or server_status == "PS", "probed sudo without a usable server password")
                return subprocess.CompletedProcess(argv, int(failure not in ("sudo", "sudo-nopassword")), "",
                                                   "sudo: a password is required")
            raise AssertionError(f"unexpected verification command: {argv}")

        commands = mock(subprocess, "run", side_effect=run_probe)

        def verify() -> int:
            with contextlib.redirect_stdout(io.StringIO()):
                return cli_main(["--json", "machine", "verify-existing", name,
                                 *(["--asserted-earlier-steps"] if asserted else [])],
                                SimpleNamespace(config=SimpleNamespace(repo_root=base)))

        with verification_lock(name), contextlib.redirect_stderr(io.StringIO()):
            require(verify() != 0 and not commands.called, "verification raced the provisioner")
        with contextlib.redirect_stderr(io.StringIO()):
            path = receipt_directory() / f"{name}.json"
            path.symlink_to(base / "missing")
            require(verify() != 0 and path.is_symlink() and not commands.called,
                    "verification replaced an unreadable receipt")
            path.unlink()
        if failure == "record-race":
            digest.side_effect = [DIGEST, "cd" * 32]
            with contextlib.redirect_stderr(io.StringIO()) as error:
                require(verify() != 0 and "record changed" in error.getvalue() and not os.path.lexists(path),
                        "verification published a receipt after the record changed")
            return
        result = verify()
        verdict = provisioning_status(value, record_sha256=DIGEST)
        written = json.loads((receipt_directory() / f"{name}.json").read_text())
        earlier = ["create-domain", "inventory", "close-access"] if server else list(EARLIER)
        if failure or not asserted:
            require(all(step["result"] != "operator-asserted" for step in written["steps"]),
                    f"{failure}: an assertion was recorded without a passing verification: {written}")
        else:
            require(written["state"] == "verified"
                    and [step["id"] for step in written["steps"] if step["result"] == "operator-asserted"] == earlier
                    and [step["result"] for step in written["steps"]][:len(earlier)] == ["operator-asserted"] * len(earlier)
                    and verdict["asserted"] is True and verdict["text"] == "Verified · set up by hand",
                    f"the asserted verification was not recorded as set up by hand: {written} {verdict}")
        if failure.startswith("ssh-"):
            require(all(call.args[0][0] != "ssh" for call in commands.call_args_list),
                    "connected before verifying the resolved SSH settings")
        require((result == 0) == (not failure), f"{failure}: unexpected exit {result}")
        if failure:
            require(verdict["status"] == "incomplete" and verdict["receipt"] == "verification-failed"
                    and verdict["step_ids"][verdict["step"] - 1] == failure.split("-")[0],
                    f"{failure}: wrong failed check: {verdict}")
            opened = failure in ("agent-open", "sudo")
            require((verdict["next"] == "close-access") == opened
                    and (verdict["reason"] == ACCESS_OPEN) == opened
                    and verdict["resume"] == (f"hyperlabctl machine close-access {name}" if opened else
                                              f"hyperlabctl machine verify-existing {name} --asserted-earlier-steps"),
                    f"{failure}: wrong next action after the failed check: {verdict}")
            if failure.startswith("domain"):
                require(not publish.called and commands.call_count == 1, "continued after a domain refusal")
            if failure == "domain-refusal":
                require("exit 5" in verdict["reason"], "domain validation hid the playbook exit")
            # Retrying after correcting the failed condition performs all checks anew.
            failure = ""
            publish.side_effect = None
            health.return_value = health_from(CAPTURED)
            corrected = verify()
            verdict = provisioning_status(value, record_sha256=DIGEST)
            require(corrected == 0 and verdict["status"] == "verified" and verdict["asserted"] is asserted,
                    f"a corrected Machine could not complete verification: {verdict}")
        else:
            require(verdict["status"] == "verified"
                    and (asserted or verdict["text"].startswith("Provisioning verified "))
                    and publish.called and health.called == (not server),
                    f"missing verification proof: {verdict}")
            if not server:
                require(health.call_args.kwargs.get("ssh_argv") == ssh, "capture lost the verified SSH settings")
            receipt = (receipt_directory() / f"{name}.json").read_bytes()
            with contextlib.redirect_stderr(io.StringIO()):
                require(verify() != 0 and (receipt_directory() / f"{name}.json").read_bytes() == receipt,
                        "a second verification replaced a successful receipt")
            require(commands.call_count == (7 if server_status == "PS" else 6), "verification skipped or repeated a command")




def check_close_access() -> None:
    """`machine close-access` runs the provisioner's own close-access step,
    and only after a verification of this record found the access open."""
    from types import SimpleNamespace

    from hyperlabctl.cli import main as cli_main
    from hyperlabctl.commands import machine, open as connections
    from hyperlabctl.machine_provision import ACCESS_OPEN, close_access_step

    with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
        base = Path(temp)
        (base / "playbooks").mkdir()
        (base / "playbooks/guest-close-access.yml").touch()
        value = lg_record()
        name = value["id"]
        stack.enter_context(patch.dict(os.environ, {"XDG_STATE_HOME": temp}))

        def mock(obj, key, **kwargs):
            return stack.enter_context(patch.object(obj, key, **kwargs))

        mock(machine, "read_machine", return_value=value)
        digest = mock(machine, "record_sha256", return_value=DIGEST)
        mock(machine, "project_vm_spec", return_value={"name": name})
        stored = mock(machine, "read_generated_spec", return_value={"name": name})
        mock(connections, "_runtime_inventory_path", return_value=base / "guest.ini")
        publish = mock(connections, "_publish_runtime_inventory")
        commands = mock(subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
        expected = ["/usr/bin/ansible-playbook", "-i", "inventory.ini", "-i", str(base / "guest.ini"),
                    "playbooks/guest-close-access.yml"]
        require(close_access_step(str(base / "guest.ini"))["argv"] == ["ansible-playbook", *expected[1:]],
                "close-access is not the provisioner's reviewed step")

        said = io.StringIO()

        def close() -> int:
            commands.reset_mock()
            publish.reset_mock()
            said.seek(0)
            said.truncate(0)
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(io.StringIO()):
                return cli_main(["machine", "close-access", name],
                                SimpleNamespace(config=SimpleNamespace(repo_root=base)))

        directory = receipt_directory()
        path = directory / f"{name}.json"

        def receipt(document: dict | None) -> None:
            path.unlink(missing_ok=True)
            if document is not None:
                with verification_lock(name):
                    pass
                path.write_text(json.dumps(document))
                path.chmod(0o600)

        def failed(step: str, reason: str) -> dict:
            ids = ["domain", "inventory", "ssh", "agent", "sudo", "capture"]
            index = ids.index(step)
            return {"schema": 1, "machine": name, "record_sha256": DIGEST, "state": "verification-failed",
                    "started_at": "2026-12-01T10:00:00Z", "ended_at": "2026-12-01T10:01:00Z", "from_step": 1,
                    "reason": reason, "steps": [
                        {"id": item, "label": item, "result": "ok" if i < index else
                         "failed" if i == index else "pending", "exit": 0 if i < index else 1 if i == index else None}
                        for i, item in enumerate(ids)]}

        refusals = {
            "no receipt": None,
            "a failure that is not open access": failed("agent", "the agent did not answer"),
            "open access read at another check": failed("domain", ACCESS_OPEN),
        }
        for label, document in refusals.items():
            receipt(document)
            require(close() != 0 and not commands.called and not publish.called,
                    f"close-access ran with {label}")
        opened = failed("sudo", ACCESS_OPEN)
        receipt(opened)
        before = path.read_bytes()
        with verification_lock(name):
            require(close() != 0 and not commands.called, "close-access raced a provisioning or verification")
        stored.return_value = {"name": "edited"}
        require(close() != 0 and not commands.called, "close-access ran on a spec that is not the projection")
        stored.return_value = {"name": name}
        digest.return_value = "cd" * 32
        require(close() != 0 and not commands.called, "close-access ran for another record's receipt")
        digest.return_value = DIGEST
        (base / "playbooks/guest-close-access.yml").unlink()
        (base / "playbooks/guest-close-access.yml").symlink_to(base / "playbooks/vm-other.yml")
        (base / "playbooks/vm-other.yml").touch()
        require(close() != 0 and not commands.called, "close-access ran a redirected playbook")
        (base / "playbooks/guest-close-access.yml").unlink()
        (base / "playbooks/guest-close-access.yml").touch()
        require(close() == 0 and publish.called and commands.call_count == 1
                and commands.call_args.args[0] == expected and commands.call_args.kwargs.get("cwd") == base,
                f"close-access did not run exactly the reviewed step: {commands.call_args}")
        require(path.read_bytes() == before, "close-access wrote a receipt; only a verification records")
        commands.return_value = subprocess.CompletedProcess([], 2)
        require(close() != 0 and path.read_bytes() == before, "a failed close-access read as done")
        # The step runs without -K: an account whose sudo already asks for a
        # password needs the same playbook by hand, and the failure says so.
        require("sudo in the guest already asks for a password" in said.getvalue()
                and "docs/first-machine.md" in said.getvalue(),
                f"a failed close-access gives no way on: {said.getvalue()!r}")


# --- the card ----------------------------------------------------------------

CARD = r"""import QtQuick
import QtQuick.Window

Window {
    id: window
    width: 900
    height: 700
    visible: true
    property int firstFailure: -1
    function check(condition, code) {
        if (!condition && window.firstFailure < 0)
            window.firstFailure = code;
    }
    function exposedCommand(item) {
        if (!item || item.visible === false) return false;
        const text = String(item.text || "") + " " + String(item.accessibleName || "");
        return /cd |\/home\/|privatestack-machine-provision/.test(text)
            || (item.children || []).some(child => exposedCommand(child));
    }
    function visibleText(item, text) {
        if (!item || item.visible === false)
            return false;
        if (item.text !== undefined && String(item.text) === text)
            return true;
        const children = item.children || [];
        return children.some(child => visibleText(child, text));
    }
    Tokens { id: sharedTokens }
    Icons { id: sharedIcons }
    Theme {
        id: sharedTheme
        Component.onCompleted: {
            sharedTheme.palette = @@PALETTE@@;
            sharedTheme.paletteAvailable = true;
        }
    }
    readonly property var rows: @@ROWS@@
    Column {
        Repeater {
            id: tiles
            model: window.rows
            delegate: MachineTile {
                required property var modelData
                width: 320
                tokens: sharedTokens
                theme: sharedTheme
                icons: sharedIcons
                machine: modelData
            }
        }
    }
    Timer {
        interval: 50
        running: true
        onTriggered: {
            @@CHECKS@@
            Qt.exit(window.firstFailure < 0 ? 0 : 40 + window.firstFailure);
        }
    }
}
"""


STEP_ONE = "Provisioning incomplete: step 1 of 3 (Create and start the domain)"


def check_card() -> None:
    """A card reports status without publishing the recovery command."""
    sys.path.insert(0, str(ROOT / "tests"))
    import host_quickshell_runtime_contract as runtime

    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    if not runner:
        require(os.environ.get("HYPERLAB_REQUIRE_QML_RUNTIME") != "1", "Qt 6 qmlscene is required here")
        print("  card: SKIPPED (Qt 6 qmlscene is not installed on this host)")
        return
    base = dict(runtime.MACHINE_TEMPLATE, product_managed=True)
    resume = "cd /home/example/checkout && privatestack-machine-provision sid --from 6"
    incomplete = {"status": "incomplete", "text": "Provisioning incomplete: step 6 of 6 (Prove it)",
                  "resume": resume}
    rows = [
        dict(base, name="done-01", provisioning={"status": "finished", "text": "Provisioned", "resume": None}),
        dict(base, name="sid", provisioning=incomplete),
        dict(base, name="old-01"),
        dict(base, name="odd-01", provisioning={"status": "finished-ish", "text": "Ready", "resume": 3}),
        dict(runtime.MACHINE_TEMPLATE, name="outside-01"),
        dict(base, name="checked-01", provisioning={"status": "verified", "text": "Provisioning verified today"}),
        dict(base, name="absent-01", state="not-created"),
        dict(base, name="invalid-01", provisioning={"status": "incomplete",
             "text": f"Provisioning incomplete: step 2 of 3 ({resume})"}),
        dict(base, name="riri", provisioning={"status": "unknown", "receipt": "missing",
             "text": "Not verified yet", "resume": "hyperlabctl machine verify-existing riri --asserted-earlier-steps"}),
        dict(base, name="hand-01", provisioning={"status": "verified", "receipt": "verified", "asserted": True,
             "text": "Verified · set up by hand", "resume": None}),
        dict(base, name="claim-01", provisioning={"status": "verified", "receipt": "verified", "asserted": "yes",
             "text": "Verified · set up by hand"}),
        dict(base, name="stale-01", provisioning={"status": "unknown", "receipt": "stale",
             "text": "Not verified yet"}),
        *(dict(base, name=name, state="not-created", provisioning={
            "status": "incomplete", "receipt": receipt, "running": running, "step": 1, "steps": 3,
            "label": "Create and start the domain", "text": STEP_ONE + suffix, "resume": None})
          for name, receipt, running, suffix in (
              ("live-01", "running", True, ", running now"), ("dead-01", "failed", False, ""),
              ("cut-01", "interrupted", False, ""), ("claims-01", "running", "yes", ", running now"))),
        dict(base, name="gone-01", state="not-created", provisioning={
            "status": "finished", "receipt": "finished", "text": "Not created: its domain is gone", "resume": None}),
        dict(base, name="odd-02", provisioning={"status": "incomplete", "receipt": "running", "running": True,
             "text": "Almost ready", "resume": None}),
        dict(base, name="gone-02", state="not-created", provisioning={
            "status": "incomplete", "receipt": "verification-failed", "running": False, "step": 4, "steps": 5,
            "text": "Not created: its domain is gone", "resume": None, "next": None}),
    ]
    checks = """
            const done = tiles.itemAt(0), sid = tiles.itemAt(1), old = tiles.itemAt(2);
            const odd = tiles.itemAt(3), outside = tiles.itemAt(4);
            check(done.provisioningText === "" && !window.visibleText(done, "Provisioned"),
                  "a finished provisioning is shown on the card");
            check(sid.provisioningText === "Provisioning incomplete: step 6 of 6 (Prove it)"
                  && window.visibleText(sid, "Provisioning incomplete: step 6 of 6 (Prove it)"),
                  "an incomplete provisioning is not visible on the card");
            check(window.rows.every((row, i) => !window.exposedCommand(tiles.itemAt(i))),
                  "the card exposed the command");
            check(tiles.itemAt(5).provisioningText === "" && tiles.itemAt(6).provisioningText === ""
                  && window.visibleText(tiles.itemAt(6), "Not created"),
                  "wrong verified or absent card status");
            check(sid.accessibleName.indexOf("Provisioning incomplete") >= 0,
                  "the card's accessible name hides the incomplete provisioning");
            check(window.visibleText(old, "Setup unknown"),
                  "a product Machine without a reading is not unknown");
            check(window.visibleText(odd, "Setup unknown") && !window.visibleText(odd, "Ready"),
                  "a malformed reading is shown as given");
            check(outside.provisioningText === "",
                  "a domain that is not a product Machine shows provisioning");
            const riri = tiles.itemAt(8), hand = tiles.itemAt(9), claim = tiles.itemAt(10);
            const stale = tiles.itemAt(11);
            // The card has its own words for the setup check; the reading's
            // "Not verified yet" stays hyperlabctl's.
            check(window.visibleText(riri, "Setup not checked") && !window.visibleText(riri, "Setup unknown")
                  && !window.visibleText(riri, "Not verified yet")
                  && riri.accessibleName.indexOf("Setup not checked") >= 0
                  && riri.accessibleName.indexOf("Not verified") < 0,
                  "a Machine without a receipt does not read Setup not checked");
            check(window.visibleText(hand, "Setup checked · done by hand")
                  && hand.accessibleName.indexOf("Setup checked · done by hand") >= 0,
                  "an asserted verification is not shown as done by hand");
            check(claim.provisioningText === "",
                  "a malformed assertion is shown as done by hand");
            check(window.visibleText(stale, "Setup unknown") && !window.visibleText(stale, "Not verified yet"),
                  "a stale receipt reads as a setup that was not checked, which Verify cannot replace");
            function line(name) {
                function walk(item) {
                    if (item.objectName === "machine-provisioning-" + name) return item;
                    for (const child of item.children || []) {
                        const found = walk(child);
                        if (found) return found;
                    }
                    return null;
                }
                return walk(tiles.itemAt(window.rows.findIndex(row => row.name === name)));
            }
            const warning = Qt.color(sharedTheme.palette.warn), working = Qt.color(sharedTheme.palette.subtext);
            check(!Qt.colorEqual(warning, working), "fixture: the palette cannot tell working from warning");
            const live = line("live-01"), dead = line("dead-01");
            check(live.visible && live.text === "Provisioning: step 1 of 3 (Create and start the domain)",
                  "a running provisioning does not read as running on the card");
            check(Qt.colorEqual(live.color, working), "a running provisioning is not in the working colour");
            check(tiles.itemAt(12).accessibleName.indexOf("Provisioning: step 1 of 3") >= 0
                  && tiles.itemAt(12).accessibleName.indexOf("incomplete") < 0,
                  "the card's accessible name calls a running provisioning incomplete");
            for (const stopped of [dead, line("cut-01")])
                check(stopped.visible && stopped.text
                      === "Provisioning incomplete: step 1 of 3 (Create and start the domain)"
                      && Qt.colorEqual(stopped.color, warning),
                      "a stopped provisioning lost its warning on the card");
            check(live.text !== dead.text, "a running and a failed provisioning read the same");
            const claims = line("claims-01");
            check(claims.text.indexOf("Provisioning incomplete: ") === 0 && claims.text.endsWith(", running now")
                  && Qt.colorEqual(claims.color, warning),
                  "a malformed running flag is shown as a running provisioning, or its claim was hidden");
            check(!line("gone-01").visible && window.visibleText(tiles.itemAt(16), "Not created"),
                  "a Machine whose domain is gone does not read Not created alone");
            check(!line("gone-02").visible && window.visibleText(tiles.itemAt(18), "Not created"),
                  "a failed verification still warns on the card of a Machine whose domain is gone");
            check(line("odd-02").text === "Setup unknown" && Qt.colorEqual(line("odd-02").color, warning),
                  "a malformed running reading is shown as work in progress");
    """
    numbered, messages = runtime.number_checks(checks)
    directory = runtime.stage()
    try:
        source = (CARD.replace("@@PALETTE@@", runtime.PALETTE.read_text(encoding="utf-8"))
                  .replace("@@ROWS@@", json.dumps(rows)).replace("@@CHECKS@@", numbered))
        runtime.run(runner, directory, "provisioning card", source, messages)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def main() -> int:
    module = load()
    check_profile_table(module)
    check_sequences(module)
    check_plan_refusals(module)
    check_record_refusals(module)
    check_file_refusals(module)
    check_arguments(module)
    check_real_cli(module)
    check_terminal_success(module)
    check_terminal_failure(module)
    check_terminal_spawn_failure(module)
    check_terminal_signals(module)
    check_terminal_repeated_signals(module)
    check_terminal_last_step(module)
    check_receipts(module)
    check_resume(module)
    check_lock(module)
    check_reader(module)
    check_asserted_reader()
    check_without_domain()
    check_verify()
    check_existing()
    check_close_access()
    check_card()

    source = SOURCE.read_text(encoding="utf-8")
    require("shell=True" not in source and "--become-password" not in source,
            "the provisioner gained a shell or cached the become password")
    print("HyperLab Machine provisioner contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
