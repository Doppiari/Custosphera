#!/usr/bin/env python3
"""The creation plan agrees with the factory, and a refused creation leaves nothing (ADR 0017).

The shell offers what `hyperlabctl machine create-plan` reports and submits
it through `privatestack-machine-actions create`. This contract holds both
halves to the factory that writes the Machine record:

  * every profile value in the plan equals the resources of the record that
    `machine create` writes for it, and every custom limit is exactly where
    the factory starts refusing;
  * the guest key is one public ed25519 line, refused with a named reason
    otherwise, and the private key beside it is never opened;
  * the real bridge over the real CLI records and projects a Machine in one
    staged `machine create --project`, and every refusal (a name in use, a
    stale spec, a link or a directory where the spec goes, an unreadable
    libvirt list) leaves the registry and the generated specs as they were;
  * a failure at the real publication or after it (the directory sync,
    the read-back, the digest, a digest of other bytes, a cancellation
    right after os.link, at the inspection or at the sync) undoes the
    record and then the spec under
    the lock, and an undo that cannot finish says so and keeps what is not
    this creation's (including a different inode with identical bytes), and
    the spec while the record stays;
  * `machine withdraw` removes only the record whose digest it is given, and
    keeps it while its projection exists, while a libvirt domain has its
    name or the domain list cannot be read, while the registry is locked,
    and while the spec where its projection goes cannot be read as one YAML
    mapping;
  * `machine forget` removes what still names a Machine whose domain is gone
    (the runtime inventory, the generated spec, the record, the receipt, in
    that order, under the registry lock and the Machine's own), then moves
    its provisioning logs to `provisioning/deleted/` under one UTC stamp,
    never over a file that is there, and removes the Machine's lock last;
    it refuses with every file as it was while anything says the Machine
    may be more than that or a log could not be kept safely, and a step
    that fails stops the rest and says what was removed, moved and kept.

The plan's shape and the provisioning steps are held by
`c10_machine_creation_plan_contract.py`. Everything here runs in a temporary
checkout, HOME, XDG_STATE_HOME and XDG_RUNTIME_DIR; the operation runner is
a recorder and virsh a stub.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools/hyperlabctl/bin/hyperlabctl"
BRIDGE = ROOT / "roles/host_desktop_common/files/privatestack-machine-actions.py"
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.errors import ContractError, Unavailable  # noqa: E402
from hyperlabctl.machine_factory import template_catalog  # noqa: E402
from hyperlabctl.machine_provision import (  # noqa: E402
    STEP_LABELS,
    creation_plan,
    guest_key,
    keep_deleted_logs,
)

KEY_RAW = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
KEY_BLOB = base64.b64encode(KEY_RAW).decode()
# What `ssh-keygen -lf` prints for this key, computed here and never by
# the helper under test: unpadded base64 of the SHA-256 of the blob.
KEY_FINGERPRINT = "SHA256:" + base64.b64encode(hashlib.sha256(KEY_RAW).digest()).decode().rstrip("=")
KEY_LINE = f"ssh-ed25519 {KEY_BLOB} sid@nitro"
PRIVATE = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----\n"


# Installed in the CLI's own process by the wrapper while fault.json exists.
# Every fault strikes the real code at a real system call or at the call
# after it; nothing replaces the publication itself. The log records what
# the fault saw, so a case proves the record had been published by the real
# os.link before the failure, and that every removal ran under the lock.
# With "watch-forget" it also records each removal made for the Machine and
# each log linked into provisioning/deleted/, in the order of the real system
# calls, and any made without the Machine's lock; where each log was judged
# safe to go before the first removal; and the command's clock moves an hour
# at every reading after the first, so a stamp taken twice names two places.
FAULTS = """
import datetime, errno, fcntl, hashlib, json, os, pathlib, types

from hyperlabctl import machine_provision, machine_registry
from hyperlabctl.commands import machine as command
from hyperlabctl.errors import Unavailable


def install(config_path):
    config = json.loads(config_path.read_text())
    faults = set(config["faults"])
    registry = pathlib.Path(config["registry"])
    specs = pathlib.Path(config["specs"])
    record = registry / (config["name"] + ".yml")
    spec = specs / (config["name"] + ".yml")
    provisioning = pathlib.Path(config["provisioning"])
    runtime = pathlib.Path(config["runtime"])
    receipt = provisioning / (config["name"] + ".json")
    machine_lock = provisioning / (config["name"] + ".lock")
    deleted = provisioning / "deleted"
    domains = pathlib.Path(config["domains"])
    log = pathlib.Path(config["log"])
    fired = set()

    def note(event):
        with log.open("a") as handle:
            handle.write(event + "\\n")

    def once(fault):
        if fault in faults and fault not in fired:
            fired.add(fault)
            note(fault + (" with the record published" if record.is_file() else " with no record"))
            return True
        return False

    real_flock = fcntl.flock

    def lock_held(path=registry / ".lock"):
        try:
            descriptor = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except FileNotFoundError:
            return False
        try:
            real_flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(descriptor)
        return False

    def replace(path, data=b"replaced: true\\n"):
        other = path.with_name(".replacement")
        other.write_bytes(data)
        other.chmod(0o600)
        os.replace(other, path)

    def observe(path):
        info = path.lstat()
        data = path.read_bytes()
        return {"identity": [info.st_dev, info.st_ino], "mode": info.st_mode,
                "bytes": data.hex(), "sha256": hashlib.sha256(data).hexdigest()}

    real_fsync = machine_registry._fsync_directory

    def fsync(directory):
        if record.is_file() and once("interrupt-fsync"):
            raise KeyboardInterrupt
        if record.is_file() and once("fsync"):
            if once("replace-record"):
                replace(record)
            if once("rewrite-record"):
                # The same file, its bytes changed in place.
                record.write_bytes(b"rewritten: true\\n")
            if once("copy-record"):
                # Another file with the very same bytes is still not this one.
                replace(record, record.read_bytes())
            if once("replace-spec"):
                replace(spec)
            if once("copy-spec"):
                other = spec.with_name(".replacement")
                other.write_bytes(spec.read_bytes())
                other.chmod(0o600)
                # Observe both while the original still exists: its inode
                # cannot be reused for the replacement we just allocated.
                observed = {"original": observe(spec), "replacement": observe(other),
                            "lock_held": lock_held()}
                os.replace(other, spec)
                pathlib.Path(config["copy_spec"]).write_text(json.dumps(observed))
            raise OSError(errno.EIO, "injected directory fsync failure")
        if fired and once("fsync-again"):
            raise OSError(errno.EIO, "injected second directory fsync failure")
        return real_fsync(directory)

    machine_registry._fsync_directory = fsync

    real_kept_sync = machine_provision._fsync_directory

    def kept_sync(directory):
        # The sync that puts a kept log's new name on disk.
        if pathlib.Path(directory) == deleted and once("sync-deleted"):
            raise OSError(errno.EIO, "injected deleted directory fsync failure")
        if pathlib.Path(directory) == provisioning and once("sync-provisioning"):
            raise OSError(errno.EIO, "injected provisioning directory fsync failure")
        return real_kept_sync(directory)

    machine_provision._fsync_directory = kept_sync

    real_inspect = machine_registry._inspect_record_file

    def inspect(path, *args, **kwargs):
        if pathlib.Path(path) == record and record.is_file() and once("interrupt-inspect"):
            raise KeyboardInterrupt
        return real_inspect(path, *args, **kwargs)

    machine_registry._inspect_record_file = inspect

    real_read = command.read_machine

    def read(*args, **kwargs):
        if record.is_file() and once("read"):
            raise Unavailable("injected record read failure")
        return real_read(*args, **kwargs)

    command.read_machine = read

    real_digest = command.record_sha256

    def digest(*args, **kwargs):
        if record.is_file() and once("digest"):
            raise Unavailable("injected record digest failure")
        if record.is_file() and once("wrong-digest"):
            # A well-formed digest of other bytes.
            return "0" * 64
        return real_digest(*args, **kwargs)

    command.record_sha256 = digest

    real_link = os.link

    def link(source, destination, *args, **kwargs):
        target = pathlib.Path(os.fsdecode(destination))
        if target.parent == deleted:
            # A log on its way to provisioning/deleted/.
            if not lock_held():
                note("link without the lock: " + target.name)
            if "watch-forget" in faults and not lock_held(machine_lock):
                note("link without the Machine lock: " + target.name)
            if target.name.endswith(".log.1") and once("link-earlier-log"):
                raise OSError(errno.EACCES, "injected log link failure")
            if target.name.endswith(".log") and once("name-taken"):
                # Another writer takes the name after it was judged free.
                taken = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.write(taken, b"another writer's\\n")
                os.close(taken)
            result = real_link(source, destination, *args, **kwargs)
            if "watch-forget" in faults:
                note("linked deleted/" + target.name)
            return result
        if pathlib.Path(destination) == record and once("link"):
            raise OSError(errno.EIO, "injected link failure")
        if pathlib.Path(destination) == record and "interrupt-after-link" in faults:
            real_link(source, destination, *args, **kwargs)
            once("interrupt-after-link")
            raise KeyboardInterrupt
        return real_link(source, destination, *args, **kwargs)

    os.link = link

    real_unlink = os.unlink

    def unlink(path, *args, **kwargs):
        target = pathlib.Path(os.fsdecode(path))
        if target.parent in (registry, specs, provisioning, runtime):
            if not lock_held():
                note("unlink without the lock: " + target.name)
            if "watch-forget" in faults and not lock_held(machine_lock):
                note("unlink without the Machine lock: " + target.name)
            if target == machine_lock and once("unlink-lock"):
                raise OSError(errno.EACCES, "injected lock unlink failure")
            if target == record and once("unlink-record"):
                raise OSError(errno.EACCES, "injected record unlink failure")
            if target == spec and once("unlink-spec"):
                raise OSError(errno.EACCES, "injected spec unlink failure")
            if target == receipt and once("unlink-receipt"):
                raise OSError(errno.EACCES, "injected receipt unlink failure")
            if target == spec and "respawn-spec" in faults:
                # A writer that ignores the lock puts the same spec back.
                data = spec.read_bytes()
                real_unlink(path, *args, **kwargs)
                spec.write_bytes(data)
                spec.chmod(0o600)
                once("respawn-spec")
                return None
            if target == spec and once("domain-appears"):
                # libvirt gains a domain of this name after the first look.
                domains.write_text(config["name"] + "\\n")
        result = real_unlink(path, *args, **kwargs)
        if "watch-forget" in faults and target.parent in (registry, specs, provisioning, runtime):
            note("unlinked " + target.parent.name + "/" + target.name)
        return result

    os.unlink = unlink

    def flock(descriptor, operation):
        # The Machine's lock, opened and not yet taken: another forget that
        # ends just now removes it, and the next command makes a new one.
        try:
            opened, there = os.fstat(descriptor), os.lstat(machine_lock)
            ours = (opened.st_dev, opened.st_ino) == (there.st_dev, there.st_ino)
        except OSError:
            ours = False
        if ours and operation & fcntl.LOCK_EX:
            if once("lock-removed"):
                real_unlink(machine_lock)
            if once("lock-replaced"):
                real_unlink(machine_lock)
                os.close(os.open(machine_lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
        return real_flock(descriptor, operation)

    fcntl.flock = flock

    if "watch-forget" in faults:
        real_keep = command.keep_deleted_logs

        def keep(machine_id, stamp, **options):
            moves = real_keep(machine_id, stamp, **options)
            if not options.get("move", True):
                # Where the logs were found safe to go, before any removal.
                for _source, destination in moves:
                    note("judged deleted/" + destination.name)
            return moves

        command.keep_deleted_logs = keep

        class Clock(datetime.datetime):
            # Each reading after the first is an hour later than the one
            # before: a time that is read twice does not name one place.
            readings = 0

            @classmethod
            def now(cls, tz=None):
                Clock.readings += 1
                return datetime.datetime.now(tz) + datetime.timedelta(hours=Clock.readings - 1)

        # The module as the command sees it, with nothing else changed.
        clock = types.ModuleType("datetime")
        vars(clock).update(vars(datetime))
        clock.datetime = Clock
        command.datetime = clock
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class Lab:
    """A temporary checkout, home, state home and runtime directory, with the real CLI over them."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "repo"
        for name in ("images", "templates"):
            shutil.copytree(ROOT / name, self.repo / name)
        for path in (self.repo / "templates").glob("*.md"):
            path.unlink()
        (self.repo / "vm-specs").mkdir()
        self.home = root / "home"
        (self.home / ".ssh").mkdir(parents=True)
        (self.home / ".ssh/hyperlab_ed25519.pub").write_text(KEY_LINE + "\n")
        (self.home / ".ssh/hyperlab_ed25519").write_text(PRIVATE)
        self.state = root / "state"
        # Private, as the session's own: the host's /run/user is never read.
        self.runtime = root / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.env = {**os.environ, "HOME": str(self.home), "XDG_STATE_HOME": str(self.state),
                    "XDG_RUNTIME_DIR": str(self.runtime), "PYTHONDONTWRITEBYTECODE": "1"}
        # The CLI's virsh is a stub that lists the names in `domains`, or
        # fails while `virsh-fails` exists; the host's libvirt is never asked.
        self.domains = root / "domains"
        self.domains.write_text("")
        self.virsh_fails = root / "virsh-fails"
        virsh = root / "virsh"
        virsh.write_text(
            f"#!{sys.executable}\n"
            "import pathlib, sys\n"
            f"if pathlib.Path({str(self.virsh_fails)!r}).exists():\n"
            "    sys.exit('error: failed to connect to the hypervisor')\n"
            "if sys.argv[1:] != ['-c', 'qemu:///system', '-q', 'list', '--all', '--name']:\n"
            "    sys.exit('unexpected virsh call: %r' % sys.argv[1:])\n"
            f"sys.stdout.write(pathlib.Path({str(self.domains)!r}).read_text())\n")
        virsh.chmod(0o700)
        config = self.home / ".config/hyperlabctl"
        config.mkdir(parents=True)
        (config / "config.yml").write_text(json.dumps({"virsh_bin": str(virsh),
                                                        "libvirt_uri": "qemu:///system"}))

    def cli(self, *args: str, runtime: str | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
        """The real CLI; with `runtime`, under that XDG_RUNTIME_DIR instead of the Lab's."""
        env = self.env if runtime is None else {**self.env, "XDG_RUNTIME_DIR": runtime}
        return subprocess.run([sys.executable, str(CLI), "--repo", str(self.repo), "--json", *args],
                              text=True, capture_output=True, check=False, env=env, cwd=cwd)

    def ok(self, *args: str) -> Any:
        result = self.cli(*args)
        require(result.returncode == 0, f"hyperlabctl {' '.join(args)} failed: {result.stderr}")
        return json.loads(result.stdout)

    def wrapper(self) -> Path:
        """An executable that stands where the bridge expects hyperlabctl.

        It runs the real CLI in its own process; while `fault.json` exists it
        first installs the faults that file names (FAULTS below).
        """
        path = self.root / "bin/hyperlabctl"
        if path.exists():
            return path
        path.parent.mkdir()
        (self.root / "faults.py").write_text(FAULTS)
        path.write_text(
            f"#!{sys.executable}\n"
            "import os, pathlib, sys\n"
            f"os.environ.update({{'HOME': {str(self.home)!r}, 'XDG_STATE_HOME': {str(self.state)!r},"
            f" 'XDG_RUNTIME_DIR': {str(self.runtime)!r}, 'PYTHONDONTWRITEBYTECODE': '1'}})\n"
            "sys.dont_write_bytecode = True\n"
            f"sys.path.insert(0, {str(ROOT / 'tools/hyperlabctl')!r})\n"
            f"config = pathlib.Path({str(self.root / 'fault.json')!r})\n"
            "if config.exists():\n"
            f"    sys.path.insert(0, {str(self.root)!r})\n"
            "    import faults\n"
            "    faults.install(config)\n"
            "from hyperlabctl.cli import main\n"
            f"sys.exit(main(['--repo', {str(self.repo)!r}, *sys.argv[1:]]))\n")
        path.chmod(0o700)
        return path

    def faulty(self, faults: list[str], name: str, *args: str) -> subprocess.CompletedProcess:
        """The real CLI with `faults` installed for Machine `name`."""
        self.arm(faults, name)
        try:
            return subprocess.run([str(self.wrapper()), "--json", *args], text=True,
                                  capture_output=True, check=False, env=self.env)
        finally:
            self.disarm()

    def arm(self, faults: list[str], name: str) -> None:
        self.wrapper()
        self.fault_log.write_text("")
        (self.root / "copy-spec.json").write_text("null")
        (self.root / "fault.json").write_text(json.dumps({
            "faults": faults, "name": name, "log": str(self.fault_log),
            "copy_spec": str(self.root / "copy-spec.json"),
            "registry": str(self.state / "hyperlab/machines"),
            "specs": str(self.repo / "vm-specs/.generated"),
            "provisioning": str(self.state / "hyperlab/provisioning"),
            "runtime": str(self.runtime), "domains": str(self.domains)}))

    def disarm(self) -> None:
        (self.root / "fault.json").unlink()

    @property
    def fault_log(self) -> Path:
        return self.root / "fault.log"

    def events(self) -> list[str]:
        return self.fault_log.read_text().splitlines()

    def snapshot(self) -> dict[str, Any]:
        """Every path below the state home, the generated specs and the runtime
        directory, with mode and bytes, or where a link points."""
        tree: dict[str, Any] = {}
        for base in (self.state, self.repo / "vm-specs", self.runtime):
            if not base.exists():
                continue
            for path in sorted(base.rglob("*")):
                info = path.lstat()
                content = None
                if path.is_symlink():
                    content = os.readlink(path)
                elif path.is_file():
                    # A file made unreadable on purpose is held by its size.
                    content = path.read_bytes() if info.st_mode & 0o400 else info.st_size
                tree[str(path.relative_to(self.root))] = (info.st_mode, content)
        return tree

    def records(self) -> list[str]:
        return [row["id"] for row in self.ok("machine", "list")["machines"]]


def check_plan_matches_factory(lab: Lab) -> None:
    plan = lab.ok("machine", "create-plan")
    require(plan["guest_key"]["available"] is True and plan["guest_key"]["fingerprint"] == KEY_FINGERPRINT,
            f"the plan does not report the guest key's fingerprint: {plan['guest_key']}")
    catalog = {entry["id"]: entry for entry in template_catalog(lab.repo)}
    ready = sorted(name for name, entry in catalog.items() if entry["ready"])
    listed = {entry["id"]: entry for entry in plan["templates"]}
    require(len(plan["templates"]) == len(listed) and sorted(listed) == sorted(catalog),
            f"the plan lists {sorted(listed)}, the factory has {sorted(catalog)}")
    offered = {name: entry for name, entry in listed.items() if entry["creatable"]}
    require(sorted(offered) == ready and ready, f"the plan offers {sorted(offered)}, the factory has {ready} ready")
    for name in sorted(set(listed) - set(offered)):
        require(listed[name]["blocked_reason"] == catalog[name]["blocked_reason"] != "",
                f"{name}: the plan's reason is not the catalogue's: {listed[name]['blocked_reason']!r}")
        before = lab.snapshot()
        result = lab.cli("machine", "create", name, "plan-draft")
        require(result.returncode != 0 and lab.snapshot() == before, f"the factory created from the blocked {name}")

    serial = 0
    for template_id, entry in offered.items():
        named = [profile for profile in entry["resource_profiles"] if profile != "custom"]
        require(sorted(entry["profiles"]) == sorted(named),
                f"{template_id}: the plan resolves {sorted(entry['profiles'])}, the Template allows {named}")
        for profile in named:
            serial += 1
            created = lab.ok("machine", "create", template_id, f"plan-{serial:02d}",
                             "--resource-profile", profile)
            require(entry["profiles"][profile] == created["machine"]["resources"],
                    f"{template_id}/{profile}: the plan differs from the record create writes: "
                    f"{entry['profiles'][profile]} != {created['machine']['resources']}")

        limits = entry["custom"]
        if "custom" not in entry["resource_profiles"]:
            require(limits is None, f"{template_id}: custom limits without the custom profile")
            continue
        low = {"memory_mb": limits["memory_mb_min"], "vcpus": limits["vcpus_min"],
               "disk_gib": limits["disk_gib_min"]}
        for values in (low, {**low, "vcpus": limits["vcpus_max"]}):
            serial += 1
            created = lab.ok("machine", "create", template_id, f"plan-{serial:02d}", "--resource-profile",
                             "custom", "--memory-mb", str(values["memory_mb"]), "--vcpus",
                             str(values["vcpus"]), "--disk-gib", str(values["disk_gib"]))
            require(created["machine"]["resources"] == values,
                    f"{template_id}: the factory changed a custom request at the limits: {created['machine']}")
        for field, below in (("memory_mb", low["memory_mb"] - 1), ("vcpus", low["vcpus"] - 1),
                             ("disk_gib", low["disk_gib"] - 1)):
            values = {**low, field: below}
            before = lab.snapshot()
            result = lab.cli("machine", "create", template_id, "plan-below", "--resource-profile", "custom",
                             "--memory-mb", str(values["memory_mb"]), "--vcpus", str(values["vcpus"]),
                             "--disk-gib", str(values["disk_gib"]))
            require(result.returncode != 0,
                    f"{template_id}: the factory accepted {field}={below}, below the plan's limit")
            require(lab.snapshot() == before, f"{template_id}: a refused create changed the registry")


KEY_CASES: dict[str, tuple[str | None, str]] = {
    "missing": (None, "is missing"),
    "empty": ("", "is empty"),
    "blank": ("\n \n", "is empty"),
    "two keys": (KEY_LINE + "\n" + KEY_LINE + "\n", "holds 2 lines"),
    "leading blank": ("\n" + KEY_LINE + "\n", "holds 2 lines"),
    "trailing blank": (KEY_LINE + "\n\n", "holds 2 lines"),
    "no final newline": (KEY_LINE + "\n" + KEY_LINE, "holds 2 lines"),
    "rsa": ("ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ== x\n", "not an ed25519 key (ssh-rsa)"),
    "security key": ("sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29t x\n",
                     "not an ed25519 key (sk-ssh-ed25519@openssh.com)"),
    "private": (PRIVATE, "holds a private key"),
    "short": ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA== x\n", "wrong ed25519 shape"),
    "garbage": ("ssh-ed25519 not*base64\n", "not one ssh-ed25519 public key line"),
    "huge": ("ssh-ed25519 " + "A" * 5000 + "\n", "too large"),
}


def check_key_refusals(lab: Lab) -> None:
    opened: list[str] = []
    watching = [False]

    def audit(event: str, args: tuple) -> None:
        if watching[0] and event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
            opened.append(os.fsdecode(args[0]))

    def watched(call):
        watching[0] = True
        try:
            return call()
        finally:
            watching[0] = False

    sys.addaudithook(audit)
    try:
        key = watched(lambda: guest_key(lab.home))
        require(key["fingerprint"] == KEY_FINGERPRINT and key["line"] == f"ssh-ed25519 {KEY_BLOB}",
                f"a valid guest key was not accepted: {key}")
        bare = lab.root / "key-without-newline"
        (bare / ".ssh").mkdir(parents=True)
        (bare / ".ssh/hyperlab_ed25519.pub").write_text(KEY_LINE)
        require(watched(lambda: guest_key(bare)) == key, "a key line without its final newline was refused")
        for label, (content, reason) in KEY_CASES.items():
            home = lab.root / ("key-" + label.replace(" ", "-"))
            (home / ".ssh").mkdir(parents=True)
            (home / ".ssh/hyperlab_ed25519").write_text(PRIVATE)
            if content is not None:
                (home / ".ssh/hyperlab_ed25519.pub").write_text(content)
            try:
                watched(lambda home=home: guest_key(home))
            except (ContractError, Unavailable) as exc:
                require(reason in str(exc), f"{label} key refused for the wrong reason: {exc}")
                require("PRIVATE" not in str(exc) and KEY_BLOB not in str(exc),
                        f"{label} key: the refusal repeats key material: {exc}")
            else:
                raise AssertionError(f"{label} key accepted")
            plan = watched(lambda home=home: creation_plan(lab.repo, home=home, cpu_count=4))
            require(plan["guest_key"]["available"] is False and reason in plan["guest_key"]["reason"],
                    f"{label} key: the plan does not name the reason: {plan['guest_key']}")
            require(all(not entry["creatable"] and entry["blocked_reason"] for entry in plan["templates"]),
                    f"{label} key: a Template stayed creatable")
        linked = lab.root / "key-link"
        (linked / ".ssh").mkdir(parents=True)
        (linked / ".ssh/hyperlab_ed25519.pub").symlink_to(lab.home / ".ssh/hyperlab_ed25519.pub")
        try:
            watched(lambda: guest_key(linked))
        except Unavailable as exc:
            require("symbolic link" in str(exc), f"a linked key refused for the wrong reason: {exc}")
        else:
            raise AssertionError("a symlinked guest key was accepted")
    finally:
        watching[0] = False
    private = [path for path in opened if path.endswith("/hyperlab_ed25519")]
    require(not private, f"the private guest key was opened: {private}")
    require(any(path.endswith("/hyperlab_ed25519.pub") for path in opened),
            "fixture: the audit hook saw no public key being read")


def load_bridge(lab: Lab):
    spec = importlib.util.spec_from_file_location("hyperlab_machine_bridge_create", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.HYPERLABCTL = str(lab.wrapper())
    return module


def check_bridge(lab: Lab) -> None:
    bridge = load_bridge(lab)
    launched: list[tuple[str, str]] = []
    calls: list[tuple[str, ...]] = []
    real_cli = bridge.cli_json

    def recording_cli(*args: str, **kwargs: Any) -> Any:
        calls.append(args)
        return real_cli(*args, **kwargs)

    bridge.cli_json = recording_cli
    bridge.privileged = lambda action, name: launched.append((action, name))

    def attempt(*args: str) -> str:
        calls.clear()
        launched.clear()
        try:
            bridge.create(list(args))
        except bridge.Refused as exc:
            return "refused: " + str(exc)
        return "launched"

    spec = lab.repo / "vm-specs/.generated"

    # A first creation on an empty state home leaves no record when the
    # projection is refused. The registry directory and its lock may appear;
    # no record does.
    spec.mkdir(mode=0o700)
    (spec / "srv-01.yml").write_text("stale: true\n")
    result = attempt("server-arch", "srv-01", "permanent", "dev", "balanced")
    require(result.startswith("refused") and "already exists" in result,
            f"a refused projection on a fresh registry: {result}")
    records = sorted(path.name for path in (lab.state / "hyperlab/machines").glob("*"))
    require(records in ([], [".lock"]) and lab.records() == [] and not launched,
            f"a refused projection left a record on a fresh registry: {records}")
    require((spec / "srv-01.yml").read_text() == "stale: true\n", "a stale spec was changed")
    (spec / "srv-01.yml").unlink()

    # A Template the plan lists as blocked goes no further than the bridge,
    # which answers with the plan's own reason.
    result = attempt("server-debian", "srv-02", "permanent", "dev", "balanced")
    require(result.startswith("refused: Waits for the debian-server image")
            and result.endswith("Image debian-server: not built.")
            and calls == [("machine", "create-plan")] and not launched,
            f"a blocked Template was not refused with its reason: {result} {calls}")

    result = attempt("server-arch", "srv-02", "permanent", "dev", "balanced")
    require(result == "launched" and launched == [("machine.provision", "srv-02")],
            f"a valid request was not recorded, projected and handed to the runner: {result} {launched}")
    require(calls[1:] == [("machine", "create", "server-arch", "srv-02", "--lifecycle", "permanent",
                           "--network-profile", "dev", "--resource-profile", "balanced", "--project")],
            f"the bridge did not create and project in one staged call: {calls}")
    shown = lab.ok("machine", "show", "srv-02")
    require(shown["id"] == "srv-02" and (spec / "srv-02.yml").is_file(),
            "the Machine record or its projected spec is missing")

    # Refused by create: the name exists.
    before = lab.snapshot()
    result = attempt("server-arch", "srv-02", "permanent", "dev", "balanced")
    require(result.startswith("refused") and "already exists" in result, f"duplicate name: {result}")
    require(lab.snapshot() == before and not launched, "a refusal by create changed the registry")

    # Refused at the projection, whatever stands where the spec goes, and
    # whether or not libvirt answers.
    (spec / "srv-03.yml").write_text("stale: true\n")
    (spec / "srv-09.yml").symlink_to(lab.root / "elsewhere.yml")
    (spec / "srv-10.yml").mkdir()
    for name, reason, virsh_down in (("srv-03", "already exists", False), ("srv-09", "symlink", False),
                                     ("srv-10", "already exists", False), ("srv-03", "already exists", True)):
        if virsh_down:
            lab.virsh_fails.write_text("")
        before = lab.snapshot()
        try:
            result = attempt("server-arch", name, "permanent", "dev", "balanced")
        finally:
            if lab.virsh_fails.exists():
                lab.virsh_fails.unlink()
        require(any(call[:2] == ("machine", "create") for call in calls),
                f"fixture: {name} did not reach the factory: {calls}")
        require(result.startswith("refused") and reason in result,
                f"{name}: a refused projection was not reported with its reason: {result}")
        require(lab.snapshot() == before and name not in lab.records(),
                f"{name}: a refused projection left the registry or the specs changed")
        require(not launched, f"{name}: a refused projection reached the runner")
    require(not (lab.root / "elsewhere.yml").exists(), "a projection followed the link at srv-09")

    # Refused by the bridge before anything runs.
    before = lab.snapshot()
    for args in (("server-arch", "srv-04", "-p", "dev", "balanced"),
                 ("server-arch", "srv-04", "permanent", "dev", "custom", "2048", "--vcpus=9", "20")):
        result = attempt(*args)
        require(result.startswith("refused") and not calls, f"{args} was not refused before use: {calls}")
    require(lab.snapshot() == before, "a refused request changed the registry")


def bridge_with_recorder(lab: Lab):
    """The real bridge over the wrapper; the runner is a recorder."""
    bridge = load_bridge(lab)
    launched: list[tuple[str, str]] = []
    bridge.privileged = lambda action, name: launched.append((action, name))

    def attempt(*args: str) -> str:
        launched.clear()
        try:
            bridge.create(list(args))
        except bridge.Refused as exc:
            return "refused: " + str(exc)
        return "launched"

    return attempt, launched


# A fault, where it strikes, and what the refusal must say.
UNDONE = (
    (["link"], "with no record", "cannot publish Machine record"),
    (["fsync"], "with the record published", "durability is uncertain"),
    (["read"], "with the record published", "injected record read failure"),
    (["digest"], "with the record published", "injected record digest failure"),
    (["wrong-digest"], "with the record published", "is not the one this creation published"),
    # A handled cancellation is undone like any failure, record first.
    (["interrupt-after-link"], "with the record published", "interrupted"),
    (["interrupt-inspect"], "with the record published", "interrupted"),
    (["interrupt-fsync"], "with the record published", "interrupted"),
)


def check_publication_faults(lab: Lab) -> None:
    """A creation that fails after its record was published undoes it (ADR 0053).

    The bridge runs over the real CLI; each fault strikes after the real
    os.link published the record (or, for "link", at it). Where the undo
    succeeds, the registry and the generated specs equal their snapshot and
    nothing reaches the runner. Where it cannot finish, the refusal says so,
    bytes that are not this creation's stay, and the spec stays while the
    record does.
    """
    attempt, launched = bridge_with_recorder(lab)
    spec = lab.repo / "vm-specs/.generated"
    registry = lab.state / "hyperlab/machines"

    def struck(faults: list[str], name: str) -> str:
        lab.arm(faults, name)
        try:
            return attempt("server-arch", name, "permanent", "dev", "balanced")
        finally:
            lab.disarm()

    for serial, (faults, when, reason) in enumerate(UNDONE):
        name = f"pub-{serial:02d}"
        before = lab.snapshot()
        result = struck(faults, name)
        events = lab.events()
        require(not [event for event in events if "without the lock" in event],
                f"{faults}: a removal ran without the registry lock: {events}")
        require(events[:1] == [f"{faults[0]} {when}"], f"fixture: {faults} struck as {events}")
        after = lab.snapshot()
        require(after == before and not launched,
                f"{faults}: a creation refused {when} left a record or spec behind "
                f"(record kept: {(registry / (name + '.yml')).exists()}, "
                f"spec kept: {(spec / (name + '.yml')).exists()}): {result}")
        require(result.startswith("refused") and reason in result and "incomplete" not in result,
                f"{faults}: the refusal does not name the failure: {result}")

    # Without --project the record alone is undone, on the manual path too.
    before = lab.snapshot()
    result = lab.faulty(["fsync"], "pub-10", "machine", "create", "server-arch", "pub-10")
    require(result.returncode != 0 and "durability is uncertain" in result.stderr
            and lab.events()[:1] == ["fsync with the record published"] and lab.snapshot() == before,
            f"a plain create that failed after publication kept its record: {result.stderr}")

    # The undo cannot finish. Each case names what stays.
    record = registry / "pub-20.yml"
    staged = spec / "pub-20.yml"
    replaced = b"replaced: true\n"
    for faults, then, record_left, spec_left in (
        (["fsync", "unlink-record"], "with the record published", "published", "staged"),
        (["fsync", "replace-record"], "with the record published", replaced, "staged"),
        (["fsync", "copy-record"], "with the record published", "copy", "staged"),
        (["fsync", "rewrite-record"], "with the record published", b"rewritten: true\n", "staged"),
        (["fsync", "fsync-again"], "with no record", None, "staged"),
        (["fsync", "replace-spec"], "with the record published", None, replaced),
        (["fsync", "copy-spec"], "with the record published", None, "copy"),
        (["fsync", "unlink-spec"], "with no record", None, "staged"),
        (["interrupt-fsync", "unlink-record"], "with the record published", "published", "staged"),
        (["interrupt-inspect", "fsync-again"], "with no record", None, "staged"),
    ):
        before = lab.snapshot()
        result = struck(faults, "pub-20")
        events = lab.events()
        expected = [f"{faults[0]} with the record published", f"{faults[1]} {then}"]
        require(sorted(events) == sorted(expected), f"fixture: {faults} struck as {events}")
        if spec_left == "copy":
            observed = json.loads((lab.root / "copy-spec.json").read_text())
            original, replacement = observed["original"], observed["replacement"]
            require(original["identity"] != replacement["identity"]
                    and stat.S_ISREG(original["mode"]) and stat.S_ISREG(replacement["mode"]),
                    f"fixture: copy-spec did not replace a regular file with another inode: {observed}")
            original_bytes = bytes.fromhex(original["bytes"])
            require(original_bytes == bytes.fromhex(replacement["bytes"])
                    and original["sha256"] == replacement["sha256"]
                    == hashlib.sha256(original_bytes).hexdigest(),
                    f"fixture: copy-spec did not preserve the exact staged bytes and digest: {observed}")
            require(observed["lock_held"] is True, "fixture: copy-spec ran without the registry lock")
            # Check preservation before the refusal wording, so digest-only
            # cleanup fails for deleting the replacement, even if it reports
            # the original fsync failure without an incomplete cleanup.
            require(staged.is_file() and not staged.is_symlink(),
                    f"{faults}: the same-bytes replacement spec was removed: {result}")
            kept = staged.lstat()
            require([kept.st_dev, kept.st_ino] == replacement["identity"]
                    and staged.read_bytes() == original_bytes
                    and hashlib.sha256(staged.read_bytes()).hexdigest() == replacement["sha256"],
                    f"{faults}: the same-bytes replacement spec changed after rollback")
        require(result.startswith("refused") and "cleanup incomplete" in result and not launched,
                f"{faults}: an unfinished undo was not reported as such: {result}")
        if record_left is None:
            require(not record.exists() and "pub-20" not in lab.records(),
                    f"{faults}: the record this creation published stayed: {result}")
        elif record_left == "copy":
            require(record.is_file() and lab.ok("machine", "show", "pub-20")["id"] == "pub-20"
                    and "not the file this creation wrote" in result,
                    f"{faults}: a copy of the record was taken for it: {result}")
        elif record_left == "published":
            require(record.is_file() and lab.ok("machine", "show", "pub-20")["id"] == "pub-20",
                    f"{faults}: the record that could not be removed is gone: {result}")
        else:
            require(record.read_bytes() == record_left, f"{faults}: bytes this creation did not write were removed")
        require(staged.is_file() and not staged.is_symlink(), f"{faults}: the spec was removed: {result}")
        if spec_left == replaced:
            require(staged.read_bytes() == replaced, f"{faults}: a replaced spec was not kept as it was")
        else:
            require(staged.read_bytes().startswith(b"---\nschema_version: 1\nname: pub-20\n"),
                    f"{faults}: the staged spec changed: {staged.read_bytes()[:80]!r}")
        # The fixture clears what the refusal named and the tree is as before.
        for path in (record, staged):
            if path.exists():
                path.unlink()
        require(lab.snapshot() == before, f"{faults}: something besides the named files changed")

    # A fresh state home: the registry directories and the lock may appear,
    # nothing else.
    fresh = Lab(lab.root / "fresh")
    attempt, launched = bridge_with_recorder(fresh)
    fresh.arm(["fsync"], "pub-30")
    try:
        result = attempt("server-arch", "pub-30", "permanent", "dev", "balanced")
    finally:
        fresh.disarm()
    created = sorted(path.relative_to(fresh.state).as_posix() for path in fresh.state.rglob("*"))
    require(result.startswith("refused") and fresh.events()[:1] == ["fsync with the record published"]
            and created == ["hyperlab", "hyperlab/machines", "hyperlab/machines/.lock"]
            and not list((fresh.repo / "vm-specs").rglob("*.yml")) and not launched,
            f"a refused first creation left more than the registry and its lock: {created} {result}")


def check_withdraw(lab: Lab) -> None:
    created = lab.ok("machine", "create", "server-fedora", "srv-05")
    digest = created["record_sha256"]
    record = Path(created["record_path"])
    require(len(digest) == 64 and digest == hashlib.sha256(record.read_bytes()).hexdigest(),
            f"create did not report the digest of the record it wrote: {created}")
    for value, reason in (("0" * 64, "not the record"), ("ABC", "64 lowercase hex"),
                          (digest.upper(), "64 lowercase hex")):
        result = lab.cli("machine", "withdraw", "srv-05", "--record-sha256", value)
        require(result.returncode != 0 and reason in result.stderr,
                f"withdraw with digest {value!r}: {result.returncode} {result.stderr}")
        require(record.is_file(), "withdraw removed a record it did not write")
    result = lab.cli("machine", "withdraw", "srv-06", "--record-sha256", digest)
    require(result.returncode != 0 and record.is_file(), "withdraw of an unknown Machine")

    projected = lab.ok("machine", "create", "server-fedora", "srv-07")
    lab.ok("machine", "project", "srv-07")
    result = lab.cli("machine", "withdraw", "srv-07", "--record-sha256", projected["record_sha256"])
    require(result.returncode != 0 and "projected" in result.stderr and "srv-07" in lab.records(),
            f"withdraw removed a projected Machine: {result.stderr}")

    # No generated spec, but a domain with its name: the spec was removed or
    # never needed, and the record still answers for the domain.
    hand = lab.ok("machine", "create", "server-fedora", "srv-08")
    lab.domains.write_text("arch-dev-vfio\nsrv-08\n")
    result = lab.cli("machine", "withdraw", "srv-08", "--record-sha256", hand["record_sha256"])
    require(result.returncode != 0 and "libvirt domain named srv-08" in result.stderr
            and "srv-08" in lab.records(), f"withdraw removed a record whose domain exists: {result.stderr}")
    lab.domains.write_text("")
    lab.virsh_fails.write_text("")
    result = lab.cli("machine", "withdraw", "srv-08", "--record-sha256", hand["record_sha256"])
    require(result.returncode != 0 and "virsh could not list" in result.stderr and "srv-08" in lab.records(),
            f"withdraw went on without the libvirt domain list: {result.stderr}")
    lab.virsh_fails.unlink()

    # While another process holds the registry lock, neither withdraw nor
    # project goes on.
    lock = os.open(lab.state / "hyperlab/machines/.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = lab.cli("machine", "withdraw", "srv-08", "--record-sha256", hand["record_sha256"])
        require(result.returncode != 0 and "busy" in result.stderr and "srv-08" in lab.records(),
                f"withdraw did not wait for the registry lock: {result.stderr}")
        result = lab.cli("machine", "project", "srv-08")
        require(result.returncode != 0 and "busy" in result.stderr
                and not (lab.repo / "vm-specs/.generated/srv-08.yml").exists(),
                f"project did not wait for the registry lock: {result.stderr}")
        before = lab.snapshot()
        result = lab.cli("machine", "create", "server-fedora", "srv-12", "--project")
        require(result.returncode != 0 and "busy" in result.stderr and lab.snapshot() == before,
                f"a staged creation did not wait for the registry lock: {result.stderr}")
    finally:
        os.close(lock)
    lab.ok("machine", "withdraw", "srv-08", "--record-sha256", hand["record_sha256"])

    answer = lab.ok("machine", "withdraw", "srv-05", "--record-sha256", digest)
    require(answer == {"machine": "srv-05", "withdrawn": True} and answer["withdrawn"] is True
            and not record.exists()
            and "srv-05" not in lab.records(), f"an unprojected record was not withdrawn: {answer}")


SERVER_STEPS = ("create-domain", "inventory", "close-access")
FORGOTTEN = ("inventory", "spec", "record", "receipt")
LOGS = ("log", "log.1")
STAMP = re.compile(r"[0-9]{8}T[0-9]{6}Z")
STEP_ONE = "The creation of {0} stopped in step 1; the image store may still hold part of it, so {0} is kept."


class Forgettable:
    """A Machine as a provisioning leaves it, and libvirt without its domain.

    The receipt, the logs and the lock are written as the provisioner writes
    them: private files in the 0700 provisioning directory. The inventory is
    a private file in the runtime directory, as the publication leaves it.
    """

    def __init__(self, lab: Lab, name: str, *, project: bool = True, inventory: bool = True,
                 run: bool = True) -> None:
        self.lab = lab
        self.name = name
        created = lab.ok("machine", "create", "server-fedora", name, *(["--project"] if project else []))
        self.digest = created["record_sha256"]
        provisioning = lab.state / "hyperlab/provisioning"
        self.paths = {
            "inventory": lab.runtime / f"{name}.ini",
            "spec": lab.repo.resolve() / f"vm-specs/.generated/{name}.yml",
            "record": Path(created["record_path"]),
            "receipt": provisioning / f"{name}.json",
        }
        self.left = {key: provisioning / f"{name}.{key}" for key in (*LOGS, "lock")}
        self.provisioning = provisioning
        self.deleted = provisioning / "deleted"
        # What the logs were, and the UTC seconds around the last forget.
        self.logs: dict[str, Any] = dict.fromkeys(LOGS)
        self.began = self.ended = ""
        require(self.paths["spec"].is_file() == project, f"fixture: {name} has no spec where forget looks")
        if inventory:
            self.private(self.paths["inventory"], f"[managed]\n{name} ansible_host=192.0.2.10\n".encode())
        if run:
            provisioning.mkdir(mode=0o700, exist_ok=True)
            self.private(self.left["log"], b"the last run\n")
            self.private(self.left["log.1"], b"the run before it\n")
            self.private(self.left["lock"], b"")

    @staticmethod
    def private(path: Path, data: bytes) -> None:
        if path.is_symlink() or path.exists():
            path.unlink()
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)

    def receipt(self, state: str, results: tuple[str, ...], *, digest: str | None = None,
                reads: str | None = None, step: int | None = None) -> None:
        """Write the receipt; with `reads`, the real CLI must read it as that."""
        exits = {"ok": 0, "failed": 1}
        document = {
            "schema": 1, "machine": self.name, "record_sha256": digest or self.digest, "state": state,
            "started_at": "2026-12-01T10:00:00Z",
            "ended_at": None if state == "running" else "2026-12-01T10:05:00Z",
            "from_step": 1, "reason": "",
            "steps": [{"id": identity, "label": STEP_LABELS[identity], "result": result, "exit": exits.get(result)}
                      for identity, result in zip(SERVER_STEPS, results)],
        }
        self.private(self.paths["receipt"], json.dumps(document).encode())
        if reads is not None:
            shown = self.lab.ok("machine", "show", self.name)["provisioning"]
            require((shown["receipt"], shown["step"]) == (reads, step),
                    f"fixture: the {state} receipt of {self.name} reads {shown['receipt']!r} at step {shown['step']}")

    def identity(self, *keys: str) -> dict[str, Any]:
        """Inode, mode and bytes of the named files; None for one that is not there."""
        every = {**self.paths, **self.left}
        observed: dict[str, Any] = {}
        for key in keys or tuple(every):
            path = every[key]
            if not os.path.lexists(path):
                observed[key] = None
                continue
            info = path.lstat()
            observed[key] = (info.st_ino, info.st_mode, path.read_bytes() if stat.S_ISREG(info.st_mode) else None)
        return observed

    @staticmethod
    def now() -> str:
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())

    def forget(self, *faults: str) -> subprocess.CompletedProcess:
        """The real `machine forget`, watched: every removal, every log kept and both locks."""
        self.logs = self.identity(*LOGS)
        self.began = self.now()
        try:
            return self.lab.faulty(["watch-forget", *faults], self.name,
                                   "machine", "forget", self.name, "--confirm", self.name)
        finally:
            self.ended = self.now()

    def calls(self) -> list[str]:
        """The removals and the links into deleted/, as the system calls were made."""
        return [event for event in self.lab.events() if event.startswith(("unlinked ", "linked "))]

    def kept_logs(self, stamp: str) -> dict[str, Path]:
        """Where the logs that were there go under `stamp`."""
        return {key: self.deleted / f"{self.name}-{stamp}.{key}" for key in LOGS if self.logs[key] is not None}

    def stamp_of(self, destinations: list[str], case: str) -> str:
        """The one UTC stamp of the destinations forget reported, taken while it ran."""
        found = {Path(destination).name.removeprefix(f"{self.name}-").split(".", 1)[0]
                 for destination in destinations}
        require(len(found) <= 1, f"{case}: the logs were not kept under one stamp: {destinations}")
        stamp = found.pop() if found else self.began
        require(STAMP.fullmatch(stamp) is not None and self.began <= stamp <= self.ended,
                f"{case}: {stamp!r} is not the UTC time of the forget ({self.began} to {self.ended})")
        return stamp

    def expect_kept(self, stamp: str, case: str) -> None:
        """Each log that was there is under deleted/ as it was, and nothing of the Machine beside it."""
        kept = self.kept_logs(stamp)
        for key, path in kept.items():
            require(os.path.lexists(path), f"{case}: {self.name}.{key} was not kept as {path}")
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
                    and info.st_mode == self.logs[key][1] and path.read_bytes() == self.logs[key][2],
                    f"{case}: {path} is not the log as it was, a private regular file with the same bytes")
        if kept:
            info = self.deleted.lstat()
            require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
                    and info.st_uid == os.getuid(), f"{case}: {self.deleted} is not a private directory")
            under = sorted(path.name for path in self.deleted.iterdir()
                           if path.name.startswith(f"{self.name}-{stamp}"))
            require(under == sorted(path.name for path in kept.values()),
                    f"{case}: deleted/ holds something else under this stamp: {under}")
        stays = sorted(path.name for path in self.provisioning.iterdir()
                       if path.name.startswith((f"{self.name}.", f".{self.name}.")))
        require(not stays, f"{case}: {stays} still name {self.name} in the provisioning directory")

    def expect_forgotten(self, result: subprocess.CompletedProcess, keys: tuple[str, ...], case: str) -> str:
        """Forget succeeded: it removed exactly `keys`, then kept each log that
        was there, then removed the lock, in that order and under both locks.
        Returns the stamp the logs were kept under."""
        require(result.returncode == 0, f"{case}: forget failed: {result.stderr}")
        answer = json.loads(result.stdout)
        done = answer.get("done") if isinstance(answer, dict) else None
        require(isinstance(done, list) and all(isinstance(entry, dict) for entry in done),
                f"{case}: forget did not report a list of what it did: {answer}")
        stamp = self.stamp_of([entry["to"] for entry in done if "to" in entry], case)
        kept = self.kept_logs(stamp)
        require(answer == {"machine": self.name, "done": [
            *({"removed": str(self.paths[key])} for key in keys),
            *({"moved": str(self.left[key]), "to": str(path)} for key, path in kept.items()),
            {"removed": str(self.left["lock"])}]},
            f"{case}: forget did not report {keys}, then the logs {tuple(kept)}, then the lock, in order: {answer}")
        events = self.lab.events()
        require(not [event for event in events if "without the" in event],
                f"{case}: a removal or a move ran without the registry lock or the Machine's: {events}")
        names = {"inventory": f"runtime/{self.name}.ini", "spec": f".generated/{self.name}.yml",
                 "record": f"machines/{self.name}.yml", "receipt": f"provisioning/{self.name}.json"}
        expected = [f"unlinked {names[key]}" for key in keys]
        for key, path in kept.items():
            # A log has its new name before it loses the old one.
            expected += [f"linked deleted/{path.name}", f"unlinked provisioning/{self.name}.{key}"]
        expected.append(f"unlinked provisioning/{self.name}.lock")
        require(self.calls() == expected,
                f"{case}: the system calls were not made in the order reported: {self.calls()}")
        # Read with a clock that never gives the same time twice.
        judged = [event.removeprefix("judged ") for event in events if event.startswith("judged ")]
        require(judged == [f"deleted/{path.name}" for path in kept.values()],
                f"{case}: the logs were kept elsewhere than where they were judged safe to go: {judged}")
        gone = [key for key in FORGOTTEN if os.path.lexists(self.paths[key])]
        require(not gone and self.name not in self.lab.records(),
                f"{case}: forget left {gone}, or the record still lists")
        self.expect_kept(stamp, case)
        return stamp


def check_kept_logs_are_never_replaced(state: Path) -> None:
    """Contract 4 of `check_forget`: the function that keeps the logs, twice
    with one stamp, for the logs of a Machine created again under the name."""
    kept_from = state / "hyperlab/provisioning"
    kept_in = kept_from / "deleted"
    first, later = "20261228T101500Z", "20261228T101501Z"

    def refused(kind: type[Exception], needle: str, name: str, stamp: str, **options: Any) -> None:
        try:
            answer = keep_deleted_logs(name, stamp, state_home=state, **options)
        except kind as exc:
            require(needle in str(exc), f"keeping the logs of {name!r} under {stamp!r} refused otherwise: {exc}")
            return
        raise AssertionError(f"keeping the logs of {name!r} under {stamp!r} was not refused: {answer}")

    def moves(stamp: str) -> list[tuple[Path, Path]]:
        return [(kept_from / f"fgt-40.{key}", kept_in / f"fgt-40-{stamp}.{key}") for key in LOGS]

    def observed(*found: Path) -> list[Any]:
        return [((info := path.lstat()).st_ino, info.st_mode, path.read_bytes()) if os.path.lexists(path) else None
                for path in found]

    require(keep_deleted_logs("fgt-40", first, state_home=state) == [] and not state.exists(),
            "with no provisioning directory there is a log to keep, or a directory was made")
    kept_from.mkdir(parents=True)
    kept_from.chmod(0o700)
    require(keep_deleted_logs("fgt-40", first, state_home=state) == [] and not kept_in.exists(),
            "with no log there is one to keep, or deleted/ was made for nothing")
    for (source, _destination), data in zip(moves(first), (b"first life\n", b"first life, the run before\n")):
        Forgettable.private(source, data)
    sources = observed(*(source for source, _destination in moves(first)))
    require(keep_deleted_logs("fgt-40", first, state_home=state, move=False) == moves(first)
            and not kept_in.exists() and observed(*(source for source, _destination in moves(first))) == sources,
            "judging the logs without moving them changed something, or planned other moves")
    require(keep_deleted_logs("fgt-40", first, state_home=state) == moves(first)
            and observed(*(destination for _source, destination in moves(first))) == sources
            and observed(*(source for source, _destination in moves(first))) == [None, None]
            and stat.S_IMODE(kept_in.lstat().st_mode) == 0o700
            and all(stat.S_IMODE(mode) == 0o600 for _inode, mode, _data in sources),
            "the logs were not moved to deleted/ as the files they were")
    kept = observed(*(destination for _source, destination in moves(first)))
    for (source, _destination), data in zip(moves(first), (b"second life\n", b"second life, the run before\n")):
        Forgettable.private(source, data)
    sources = observed(*(source for source, _destination in moves(first)))
    for options in ({"move": False}, {}):
        refused(Unavailable, f"{moves(first)[0][1]} exists", "fgt-40", first, **options)
    # Every destination is judged before any log moves: with only the
    # earlier log's destination taken, the other log stays where it is.
    moves(first)[0][1].unlink()
    refused(Unavailable, f"{moves(first)[1][1]} exists", "fgt-40", first)
    require(observed(*(source for source, _destination in moves(first))) == sources
            and observed(*(destination for _source, destination in moves(first))) == [None, kept[1]],
            "a refusal to replace a kept log moved or replaced something")
    require(keep_deleted_logs("fgt-40", later, state_home=state) == moves(later)
            and observed(*(destination for _source, destination in moves(later))) == sources
            and observed(moves(first)[1][1]) == [kept[1]],
            "under another stamp the logs of the second Machine were not kept beside the first's")
    # A log, or a deleted/, of another user. No test can make one without
    # root, so the file's own lstat answers with another owner.
    for (source, _destination), data in zip(moves(first), (b"third life\n", b"third life, the run before\n")):
        Forgettable.private(source, data)
    sources = observed(*(source for source, _destination in moves(first)))
    there = sorted(path.name for path in kept_in.iterdir())
    real_lstat = Path.lstat
    for foreign, needle in ((moves(first)[0][0], "is not a regular file of this user"),
                            (moves(first)[1][0], "is not a regular file of this user"),
                            (kept_in, "is not a private directory of this user")):
        def lstat(path: Path, foreign: Path = foreign) -> os.stat_result:
            info = real_lstat(path)
            return os.stat_result((*info[:4], info.st_uid + 1, *info[5:10])) if path == foreign else info

        for options in ({"move": False}, {}):
            with patch.object(Path, "lstat", lstat):
                refused(Unavailable, needle, "fgt-40", "20261228T101502Z", **options)
        require(observed(*(source for source, _destination in moves(first))) == sources
                and sorted(path.name for path in kept_in.iterdir()) == there,
                f"a refusal for {foreign.name} of another user moved something")
    for source, _destination in moves(first):
        source.unlink()
    # A name or a stamp of another shape would name another path.
    for name, stamp in (("fgt-40", "2026-12-28T10:15:00Z"), ("fgt-40", f"../{first}"), ("fgt-40", ""),
                        ("fgt-40", first + "\n"), ("fgt-40", first.lower()), ("../fgt-40", first),
                        ("FGT-40", first), ("", first)):
        refused(ContractError, "YYYYMMDDTHHMMSSZ", name, stamp)
        refused(ContractError, "YYYYMMDDTHHMMSSZ", name, stamp, move=False)
    require(sorted(path.name for path in kept_from.rglob("*"))
            == sorted(["deleted", *(destination.name for stamp in (first, later)
                                    for _source, destination in moves(stamp)[(stamp == first):])]),
            f"the refusals left something behind: {sorted(path.name for path in kept_from.rglob('*'))}")


def check_forget(lab: Lab) -> None:
    """`machine forget` removes what names a Machine whose domain is gone (ADR 0053).

    Contract 1: everything a finished provisioning left that names the
    Machine goes; its logs are kept under provisioning/deleted/ as they
    were, its lock is removed, and the name is free again with no log.
    Contract 2: inventory, spec, record, receipt, the log, the earlier log,
    the lock, in that order, under both locks; a step that fails stops the
    rest and says what was removed, moved and kept.
    Contract 3: every refusal leaves every file as it was.
    Contract 4: a kept log is never replaced, and what a Machine never had
    is skipped.
    """
    generated = lab.repo / "vm-specs/.generated"
    lab.domains.write_text("another-machine\n")

    # Contract 1.
    machine = Forgettable(lab, "fgt-01")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    listed = [row["name"] for row in lab.ok("machine", "inventory")["machines"]]
    require("fgt-01" in listed, f"fixture: the inventory does not list fgt-01 before it is forgotten: {listed}")
    require(None not in machine.identity().values(), "fixture: fgt-01 lacks a file a provisioning leaves")
    require(lab.ok("machine", "show", "fgt-01")["provisioning"]["log"] == str(machine.left["log"]),
            "fixture: the reading of fgt-01 does not name its log")
    require(not os.path.lexists(machine.deleted), "fixture: provisioning/deleted exists before the first forget")
    stamp = machine.expect_forgotten(machine.forget(), FORGOTTEN, "a provisioned Machine without a domain")
    listed = [row["name"] for row in lab.ok("machine", "inventory")["machines"]]
    require("fgt-01" not in listed, f"the inventory still lists a forgotten Machine: {listed}")
    require(machine.identity(*LOGS, "lock") == dict.fromkeys((*LOGS, "lock"))
            and sorted(path.name for path in machine.deleted.iterdir())
            == [f"fgt-01-{stamp}.log", f"fgt-01-{stamp}.log.1"],
            "forget did not keep both logs under deleted/ and remove the lock")
    again = lab.ok("machine", "create", "server-fedora", "fgt-01", "--project")
    require(again["machine"]["id"] == "fgt-01" and (generated / "fgt-01.yml").is_file(),
            "the name of a forgotten Machine could not be used again")
    # The next Machine of the name has no log yet: the kept ones are not its.
    require(lab.ok("machine", "show", "fgt-01")["provisioning"]["log"] is None,
            "a Machine created after a forgotten one of its name reads that one's log")

    # Contract 2: the spec cannot be removed. The inventory is gone, the
    # record and the receipt are the files they were, and the same command
    # finishes.
    machine = Forgettable(lab, "fgt-02")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("unlink-spec")
    events = lab.events()
    require("unlink-spec with the record published" in events,
            f"fixture: the spec's removal was not struck with the record in place: {events}")
    require(result.returncode != 0, f"a forget that could not remove the spec reported success: {result.stdout}")
    require(not [event for event in events if "without the" in event],
            f"a removal ran without the registry lock or the Machine's: {events}")
    after = machine.identity()
    require(after == {**before, "inventory": None},
            f"a forget that could not remove the spec did not stop there: "
            f"{[key for key in after if after[key] != before[key]]} changed")
    said = result.stderr
    require(f"removed: {machine.paths['inventory']};" in said
            and all(str(machine.paths[key]) in said.split("kept: ")[1] for key in ("spec", "record", "receipt"))
            and "hyperlabctl machine forget fgt-02 --confirm fgt-02" in said,
            f"a forget that stopped does not name what it removed, what stays and the command: {said}")
    machine.expect_forgotten(machine.forget(), ("spec", "record", "receipt"), "the command the refusal named")

    # The record cannot be withdrawn: the receipt, which says how far its
    # creation went, stays with it.
    machine = Forgettable(lab, "fgt-03")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("unlink-record")
    require("unlink-record with the record published" in lab.events(),
            f"fixture: the record's removal was not struck: {lab.events()}")
    require(result.returncode != 0, f"a forget that could not withdraw the record reported success: {result.stdout}")
    after = machine.identity()
    require(after == {**before, "inventory": None, "spec": None},
            f"a forget that could not withdraw the record removed its receipt, or kept its spec: "
            f"{[key for key in after if after[key] != before[key]]} changed")
    require("hyperlabctl machine forget fgt-03 --confirm fgt-03" in result.stderr,
            f"a forget that kept the record does not name the command that finishes: {result.stderr}")
    machine.expect_forgotten(machine.forget(), ("record", "receipt"), "the command the refusal named")

    # The receipt cannot be removed once the record is gone: the command
    # would find no Machine, so the refusal names the path instead.
    machine = Forgettable(lab, "fgt-04")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("unlink-receipt")
    require("unlink-receipt with no record" in lab.events(),
            f"fixture: the receipt's removal was not struck after the record went: {lab.events()}")
    require(result.returncode != 0, f"a forget that could not remove the receipt reported success: {result.stdout}")
    after = machine.identity()
    require(after == {**before, "inventory": None, "spec": None, "record": None},
            "a forget that could not remove the receipt left something else, or changed the receipt")
    require(str(machine.paths["receipt"]) in result.stderr.split("kept: ")[1]
            and "by hand" in result.stderr and "machine forget" not in result.stderr,
            f"with the record gone the refusal must name the path left, not the command: {result.stderr}")
    machine.paths["receipt"].unlink()

    # The earlier log cannot be kept: the log before it is already under
    # deleted/, and is said to be moved, never removed. The earlier log and
    # the lock are the files they were.
    machine = Forgettable(lab, "fgt-07")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("link-earlier-log")
    require("link-earlier-log with no record" in lab.events(),
            f"fixture: the earlier log's move was not struck after the record went: {lab.events()}")
    require(result.returncode != 0, f"a forget that could not keep a log reported success: {result.stdout}")
    after = machine.identity()
    require(after == {**before, **dict.fromkeys(FORGOTTEN), "log": None},
            f"a forget that could not keep the earlier log did not stop there: "
            f"{[key for key in after if after[key] != before[key]]} changed")
    there = sorted(path for path in machine.deleted.iterdir() if path.name.startswith("fgt-07-"))
    stamp = machine.stamp_of([str(path) for path in there], "the earlier log cannot be kept")
    require(there == [machine.deleted / f"fgt-07-{stamp}.log"] and there[0].read_bytes() == before["log"][2],
            f"the log moved before the failure is not under deleted/ alone: {there}")
    said = result.stderr
    require(f"moved: {machine.left['log']} to {there[0]};" in said
            and str(machine.left["log"]) not in said.split("removed: ")[1].split(";")[0]
            and all(str(machine.paths[key]) in said.split("removed: ")[1].split(";")[0] for key in FORGOTTEN)
            and [part.strip() for part in said.split("kept: ")[1].split(";")[0].split(",")]
            == [str(machine.left["log.1"]), str(machine.left["lock"])]
            and "by hand" in said and "machine forget" not in said,
            f"a forget that stopped between the logs does not say what it removed, moved and kept: {said}")

    # The new name of a log cannot be put on disk: the old one stays, so a
    # power cut finds the log under one name at least, and it is said kept.
    machine = Forgettable(lab, "fgt-09")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("sync-deleted")
    require("sync-deleted with no record" in lab.events(),
            f"fixture: the sync of deleted/ was not struck: {lab.events()}")
    require(result.returncode != 0, f"a forget that could not sync a kept log reported success: {result.stdout}")
    after = machine.identity()
    require(after == {**before, **dict.fromkeys(FORGOTTEN)},
            f"a log lost its name before its new one was on disk, or the forget went on: "
            f"{[key for key in after if after[key] != before[key]]} changed")
    there = sorted(path for path in machine.deleted.iterdir() if path.name.startswith("fgt-09-"))
    require(len(there) == 1 and there[0].name.endswith(".log") and there[0].lstat().st_ino == before["log"][0],
            f"fixture: the log was not linked under deleted/ before the sync: {there}")
    require("; moved: " not in result.stderr
            and [part.strip() for part in result.stderr.split("kept: ")[1].split(";")[0].split(",")]
            == [str(machine.left[key]) for key in (*LOGS, "lock")],
            f"a log that is still where it was is not said kept: {result.stderr}")

    # The name a log goes to is taken after it was judged free: the move
    # itself refuses, and what took the name is not replaced.
    machine = Forgettable(lab, "fgt-12")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("name-taken")
    require("name-taken with no record" in lab.events(),
            f"fixture: the log's new name was not taken before its move: {lab.events()}")
    require(result.returncode != 0 and "exists; a kept log is never replaced" in result.stderr,
            f"a forget went on over a name taken at the move: {result.stdout} {result.stderr}")
    there = sorted(path for path in machine.deleted.iterdir() if path.name.startswith("fgt-12-"))
    require(len(there) == 1 and there[0].name.endswith(".log") and there[0].read_bytes() == b"another writer's\n"
            and str(there[0]) in result.stderr,
            f"a name taken at the move was replaced, or the refusal does not name it: {there} {result.stderr}")
    require(machine.identity() == {**before, **dict.fromkeys(FORGOTTEN)}
            and "; moved: " not in result.stderr
            and [part.strip() for part in result.stderr.split("kept: ")[1].split(";")[0].split(",")]
            == [str(machine.left[key]) for key in (*LOGS, "lock")],
            f"a forget refused at the move did not keep both logs and the lock where they were: {result.stderr}")

    # The removal of the old names cannot be put on disk: both logs are
    # under deleted/, and the lock stays, since the forget did not finish.
    machine = Forgettable(lab, "fgt-13")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("sync-provisioning")
    require("sync-provisioning with no record" in lab.events(),
            f"fixture: the sync of the provisioning directory was not struck: {lab.events()}")
    require(result.returncode != 0 and machine.identity() == {**dict.fromkeys(before), "lock": before["lock"]}
            and result.stderr.split("kept: ")[1].split(";")[0] == str(machine.left["lock"])
            and all(f"{machine.left[key]} to " in result.stderr.split("; moved: ")[1].split(";")[0] for key in LOGS),
            f"a forget that could not sync the moves went on, or does not say what it moved: "
            f"{result.stdout} {result.stderr}")

    # The lock cannot be removed: everything else is done, and it is named.
    machine = Forgettable(lab, "fgt-08")
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    before = machine.identity()
    result = machine.forget("unlink-lock")
    require("unlink-lock with no record" in lab.events(),
            f"fixture: the lock's removal was not struck last: {lab.events()}")
    require(result.returncode != 0, f"a forget that could not remove the lock reported success: {result.stdout}")
    after = machine.identity()
    require(after == {**dict.fromkeys(before), "lock": before["lock"]},
            f"a forget that could not remove the lock left {[key for key in after if after[key] is not None]}")
    require(result.stderr.split("kept: ")[1].split(";")[0] == str(machine.left["lock"])
            and all(f"{machine.left[key]} to " in result.stderr.split("; moved: ")[1].split(";")[0] for key in LOGS)
            and "by hand" in result.stderr,
            f"a forget that kept only the lock does not say so: {result.stderr}")

    # The record goes only while nothing says the Machine is more than
    # intent, looked at again once the spec is removed: a spec put back, or a
    # domain that appeared meanwhile, keeps the record and its receipt.
    # (A name for each: two forgets of one name in the same second would
    # give its logs the same stamp, which is a refusal.)
    for fault, reason, each in (("respawn-spec", "is projected", "fgt-05"),
                                ("domain-appears", "a libvirt domain named", "fgt-06")):
        machine = Forgettable(lab, each)
        machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
        before = machine.identity("record", "receipt")
        try:
            result = machine.forget(fault)
        finally:
            lab.domains.write_text("another-machine\n")
        require([event for event in lab.events() if event.startswith(fault)],
                f"fixture: {fault} did not strike: {lab.events()}")
        require(result.returncode != 0 and reason in result.stderr,
                f"{fault}: the record was withdrawn without a second look: {result.stdout} {result.stderr}")
        require(machine.identity("record", "receipt") == before and each in lab.records(),
                f"{fault}: the record or its receipt changed")
        machine.expect_forgotten(machine.forget(), ("spec", "record", "receipt") if fault == "respawn-spec"
                                 else ("record", "receipt"), f"after {fault}")

    # Contract 3: each refusal leaves every file as it was.
    machine = Forgettable(lab, "fgt-10")
    name, paths = machine.name, machine.paths
    machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")
    every = {**paths, **machine.left, "deleted": machine.deleted}
    require(machine.deleted.is_dir() and not machine.deleted.is_symlink(),
            "fixture: no provisioning/deleted to make unsafe")
    elsewhere = lab.root / "elsewhere-forget"
    elsewhere.write_text("not this Machine's\n")
    elsewhere_deleted = lab.root / "elsewhere-deleted"
    elsewhere_deleted.mkdir(mode=0o700)
    aside = lab.root / "aside-forget"
    held: list[int] = []

    def hold_lock() -> None:
        held.append(os.open(machine.left["lock"], os.O_RDWR))
        fcntl.flock(held[0], fcntl.LOCK_EX)

    def release_lock() -> None:
        os.close(held.pop())

    def receipt(state: str, results: tuple[str, ...], reads: str):
        return lambda: machine.receipt(state, results, reads=reads, step=1)

    def finished() -> None:
        machine.receipt("finished", ("ok", "ok", "ok"), reads="finished")

    def linked(key: str, target: Path = elsewhere):
        def arrange() -> None:
            every[key].rename(aside)
            every[key].symlink_to(target)
        return arrange

    def unlinked(key: str):
        def undo() -> None:
            every[key].unlink()
            aside.rename(every[key])
        return undo

    def log_directory() -> None:
        every["log.1"].rename(aside)
        every["log.1"].mkdir()

    def no_log_directory() -> None:
        every["log.1"].rmdir()
        aside.rename(every["log.1"])

    def deleted_file() -> None:
        machine.deleted.rename(aside)
        Forgettable.private(machine.deleted, b"")

    def directory() -> None:
        paths["inventory"].rename(aside)
        paths["inventory"].mkdir()

    def no_directory() -> None:
        paths["inventory"].rmdir()
        aside.rename(paths["inventory"])

    def malformed() -> None:
        paths["spec"].rename(aside)
        Forgettable.private(paths["spec"], b"name: [fgt-10\n")

    def linked_generated() -> None:
        generated.rename(lab.repo / "vm-specs/.generated-real")
        generated.symlink_to(".generated-real")

    def real_generated() -> None:
        generated.unlink()
        (lab.repo / "vm-specs/.generated-real").rename(generated)

    def other_receipt() -> None:
        machine.receipt("finished", ("ok", "ok", "ok"))
        document = json.loads(paths["receipt"].read_text())
        Forgettable.private(paths["receipt"], json.dumps({**document, "machine": "fgt-11"}).encode())

    nothing = lambda: None  # noqa: E731
    step_one = STEP_ONE.format(name)
    refusals: list[tuple[str, tuple[str, ...], Any, Any, str]] = [
        ("no --confirm", (name,), nothing, nothing, f"--confirm {name}"),
        ("another --confirm", (name, "--confirm", "fgt-1"), nothing, nothing, f"--confirm {name}"),
        ("--confirm in capitals", (name, "--confirm", name.upper()), nothing, nothing, f"--confirm {name}"),
        ("an unknown Machine", ("fgt-99", "--confirm", "fgt-99"), nothing, nothing, "does not exist"),
        ("a domain with the name", (), lambda: lab.domains.write_text(f"another-machine\n{name}\n"),
         lambda: lab.domains.write_text("another-machine\n"), f"a libvirt domain named {name} exists"),
        ("a domain list that cannot be read", (), lambda: lab.virsh_fails.write_text(""),
         lab.virsh_fails.unlink, "virsh could not list"),
        ("the Machine lock held", (), hold_lock, release_lock, "another provisioning or verification is running"),
        ("a creation that failed in step 1", (), receipt("failed", ("failed", "pending", "pending"), "failed"),
         finished, step_one),
        ("a creation interrupted in step 1", (),
         receipt("interrupted", ("interrupted", "pending", "pending"), "interrupted"), finished, step_one),
        # Read with no lock held, a receipt still "running" is a run that died.
        ("a creation that died in step 1", (), receipt("running", ("running", "pending", "pending"), "interrupted"),
         finished, step_one),
        ("a creation that died before step 1", (),
         receipt("running", ("pending", "pending", "pending"), "interrupted"), finished, step_one),
        ("a receipt that is not JSON", (), lambda: Forgettable.private(paths["receipt"], b"{"), finished,
         "the receipt cannot be read"),
        ("a receipt that is a link", (), linked("receipt"), unlinked("receipt"),
         "not a private regular file of this user"),
        ("a receipt of another Machine", (), other_receipt, finished, "the receipt names another Machine"),
        ("an inventory that is a link", (), linked("inventory"), unlinked("inventory"),
         "is not a regular file of this user"),
        ("an inventory that is a directory", (), directory, no_directory, "is not a regular file of this user"),
        ("a spec that is a link", (), linked("spec"), unlinked("spec"), "is not a regular file of this user"),
        ("a spec that cannot be read", (), malformed, unlinked("spec"), "not one valid YAML document"),
        ("a linked generated directory", (), linked_generated, real_generated, "must be a real directory"),
        ("a log that is a link", (), linked("log"), unlinked("log"), "is not a regular file of this user"),
        ("an earlier log that is a link", (), linked("log.1"), unlinked("log.1"),
         "is not a regular file of this user"),
        ("an earlier log that is a directory", (), log_directory, no_log_directory,
         "is not a regular file of this user"),
        ("a linked deleted directory", (), linked("deleted", elsewhere_deleted), unlinked("deleted"),
         "is not a private directory of this user"),
        ("a deleted directory others can read", (), lambda: machine.deleted.chmod(0o755),
         lambda: machine.deleted.chmod(0o700), "is not a private directory of this user"),
        ("a deleted directory that is a file", (), deleted_file, unlinked("deleted"),
         "is not a private directory of this user"),
    ]
    for case, args, arrange, undo, reason in refusals:
        arrange()
        before = lab.snapshot()
        result = lab.cli("machine", "forget", *(args or (name, "--confirm", name)))
        after = lab.snapshot()
        require(result.returncode != 0 and reason in result.stderr and not result.stdout,
                f"{case}: forget went on, or refused for another reason: "
                f"{result.returncode} {result.stdout} {result.stderr}")
        require(after == before,
                f"{case}: a refused forget changed "
                f"{sorted(key for key in {*before, *after} if before.get(key) != after.get(key))}")
        # One line each; the YAML reader's own refusal quotes the document.
        require(len(result.stderr.strip().splitlines()) == 1 or case == "a spec that cannot be read",
                f"{case}: the refusal is not one line: {result.stderr}")
        undo()
    require(elsewhere.read_text() == "not this Machine's\n" and not aside.exists()
            and not list(elsewhere_deleted.iterdir()),
            "a refused forget reached through a link, or the fixture left a file aside")

    # The runtime directory is where the inventory is looked for: one that is
    # missing, a link, or not an absolute path is no place to remove from.
    # With an empty XDG_RUNTIME_DIR the name would be read in the working
    # directory, where a file of that name is not the Machine's inventory.
    working = lab.root / "working"
    working.mkdir()
    Forgettable.private(working / f"{name}.ini", b"not an inventory\n")
    linked_runtime = lab.root / "runtime-link"
    linked_runtime.symlink_to(lab.runtime)
    for case, runtime, reason in (("a missing runtime directory", str(lab.root / "no-runtime"), "is unavailable"),
                                  ("a linked runtime directory", str(linked_runtime), "is not a real directory"),
                                  ("an empty XDG_RUNTIME_DIR", "", "is not an absolute path"),
                                  ("a relative XDG_RUNTIME_DIR", ".", "is not an absolute path")):
        before = lab.snapshot()
        result = lab.cli("machine", "forget", name, "--confirm", name, runtime=runtime, cwd=working)
        require(result.returncode != 0 and reason in result.stderr and not result.stdout,
                f"{case}: forget went on, or refused for another reason: {result.stdout} {result.stderr}")
        require(lab.snapshot() == before and (working / f"{name}.ini").read_bytes() == b"not an inventory\n",
                f"{case}: a refused forget changed a file")
    # The same Machine, with nothing in the way, is forgotten: each refusal
    # above had the reason it gave and no other.
    machine.expect_forgotten(machine.forget(), FORGOTTEN, "the Machine every refusal kept")

    # Contract 4: a kept log is never replaced.
    check_kept_logs_are_never_replaced(lab.root / "kept-logs-state")

    # What the Machine never had is skipped.
    machine = Forgettable(lab, "fgt-20", project=False, inventory=False)
    machine.expect_forgotten(machine.forget(), ("record",), "a record with no spec, receipt or inventory")

    machine = Forgettable(lab, "fgt-21")
    machine.logs = machine.identity(*LOGS)
    machine.began = Forgettable.now()
    plain = subprocess.run([sys.executable, str(CLI), "--repo", str(lab.repo), "machine", "forget", "fgt-21",
                            "--confirm", "fgt-21"], text=True, capture_output=True, check=False, env=lab.env)
    machine.ended = Forgettable.now()
    lines = plain.stdout.splitlines()
    stamp = machine.stamp_of([line.rsplit(" to ", 1)[1] for line in lines if line.startswith("moved ")],
                             "the plain output")
    require(plain.returncode == 0
            and lines == [*(f"removed {machine.paths[key]}" for key in ("inventory", "spec", "record")),
                          *(f"moved {machine.left[key]} to {path}" for key, path in machine.kept_logs(stamp).items()),
                          f"removed {machine.left['lock']}"]
            and len(lines) == 6
            and not [key for key in FORGOTTEN if os.path.lexists(machine.paths[key])],
            f"a Machine with no receipt was not forgotten with one line for each path: {plain.stdout} {plain.stderr}")
    machine.expect_kept(stamp, "the plain output")

    # One log and no earlier one: the one that is there is kept.
    machine = Forgettable(lab, "fgt-25")
    machine.left["log.1"].unlink()
    stamp = machine.expect_forgotten(machine.forget(), ("inventory", "spec", "record"), "a Machine with one log")
    require(list(machine.kept_logs(stamp)) == ["log"], "fixture: fgt-25 had more than one log")

    # No log at all, and no lock before this command took it.
    machine = Forgettable(lab, "fgt-26", run=False)
    here = sorted(path.name for path in machine.deleted.iterdir())
    machine.expect_forgotten(machine.forget(), ("inventory", "spec", "record"), "a Machine that never ran")
    require(sorted(path.name for path in machine.deleted.iterdir()) == here,
            "forgetting a Machine with no log put something under deleted/")

    # The lock is the file at its path. One that another forget removes, or
    # that the next command makes again, between the moment this forget
    # opens it and the moment it takes it, is not the lock a provisioning
    # or a verification would find: nothing is removed under it.
    machine = Forgettable(lab, "fgt-27")
    for fault, replaced in (("lock-removed", False), ("lock-replaced", True)):
        opened = machine.identity("lock")["lock"]
        before = lab.snapshot()
        result = machine.forget(fault)
        after = lab.snapshot()
        require([event for event in lab.events() if event.startswith(fault)],
                f"fixture: {fault} did not strike: {lab.events()}")
        require(result.returncode != 0 and not result.stdout and len(result.stderr.strip().splitlines()) == 1
                and "was removed or replaced while it was taken" in result.stderr and not machine.calls(),
                f"{fault}: forget went on under a lock that is not at its path: "
                f"{result.returncode} {result.stdout} {result.stderr} {machine.calls()}")
        changed = sorted(key for key in {*before, *after} if before.get(key) != after.get(key))
        found = machine.identity("lock")["lock"]
        require(changed == ([] if replaced else ["state/hyperlab/provisioning/fgt-27.lock"])
                and (found is not None and found[0] != opened[0] if replaced else found is None),
                f"{fault}: a refused forget changed {changed}, or the fixture did not change the lock")
        if not replaced:
            Forgettable.private(machine.left["lock"], b"")
    machine.expect_forgotten(machine.forget(), ("inventory", "spec", "record"),
                             "a Machine whose lock was removed and made again")

    # A refusal is found under the Machine's lock, which forget makes when
    # it is not there: a Machine that never ran is left with an empty lock,
    # and with nothing else changed. The next forget removes it.
    machine = Forgettable(lab, "fgt-28", run=False)
    machine.deleted.chmod(0o755)
    before = lab.snapshot()
    result = lab.cli("machine", "forget", "fgt-28", "--confirm", "fgt-28")
    after = lab.snapshot()
    machine.deleted.chmod(0o700)
    require(result.returncode != 0 and "is not a private directory of this user" in result.stderr
            and not result.stdout, f"fixture: a deleted/ others can read did not refuse: {result.stderr}")
    require({key: after.get(key) for key in {*before, *after} if before.get(key) != after.get(key)}
            == {"state/hyperlab/provisioning/fgt-28.lock": (stat.S_IFREG | 0o600, b"")},
            "a refused forget of a Machine that never ran left more, or less, than its empty lock")
    machine.expect_forgotten(machine.forget(), ("inventory", "spec", "record"),
                             "a Machine that never ran, after a refusal")

    # A receipt of an earlier record of this name goes with it.
    machine = Forgettable(lab, "fgt-22")
    machine.receipt("finished", ("ok", "ok", "ok"), digest="0" * 64, reads="stale")
    machine.expect_forgotten(machine.forget(), FORGOTTEN, "a receipt of another record")

    # Past step 1 the store holds what vm-destroy.yml removed: not a refusal.
    for state, results, reads, each in (("failed", ("ok", "failed", "pending"), "failed", "fgt-23"),
                                        ("running", ("ok", "running", "pending"), "interrupted", "fgt-24")):
        machine = Forgettable(lab, each)
        machine.receipt(state, results, reads=reads, step=2)
        machine.expect_forgotten(machine.forget(), FORGOTTEN, f"a creation {reads} in step 2")

    # On a state home that never saw a provisioning, forget leaves nothing
    # that names the Machine: not the lock it took, and no deleted/ made for
    # logs that were never written.
    fresh = Lab(lab.root / "forget-fresh")
    fresh.ok("machine", "create", "server-fedora", "fgt-30", "--project")
    # A refusal there makes the provisioning directory and the lock, no more.
    (fresh.runtime / "fgt-30.ini").mkdir()
    before = fresh.snapshot()
    result = fresh.cli("machine", "forget", "fgt-30", "--confirm", "fgt-30")
    after = fresh.snapshot()
    (fresh.runtime / "fgt-30.ini").rmdir()
    require(result.returncode != 0 and "is not a regular file of this user" in result.stderr
            and {key: after[key] for key in after if before.get(key) != after[key]}
            == {"state/hyperlab/provisioning": (stat.S_IFDIR | 0o700, None),
                "state/hyperlab/provisioning/fgt-30.lock": (stat.S_IFREG | 0o600, b"")}
            and not [key for key in before if key not in after],
            f"a refused first forget left more than a private provisioning directory and an empty lock: "
            f"{result.stderr} {sorted(key for key in {*before, *after} if before.get(key) != after.get(key))}")
    answer = fresh.ok("machine", "forget", "fgt-30", "--confirm", "fgt-30")
    left = sorted(path.relative_to(fresh.root).as_posix()
                  for base in (fresh.state, fresh.repo / "vm-specs", fresh.runtime) for path in base.rglob("*"))
    require(answer["done"]
            == [{"removed": str(fresh.repo.resolve() / "vm-specs/.generated/fgt-30.yml")},
                {"removed": str(fresh.state / "hyperlab/machines/fgt-30.yml")},
                {"removed": str(fresh.state / "hyperlab/provisioning/fgt-30.lock")}]
            and left == ["repo/vm-specs/.generated", "state/hyperlab", "state/hyperlab/machines",
                         "state/hyperlab/machines/.lock", "state/hyperlab/provisioning"],
            f"a first forget left more than the registry, its lock and an empty provisioning directory: "
            f"{left} {answer}")
    lab.domains.write_text("")


def check_withdraw_reads_the_spec(lab: Lab) -> None:
    """A spec withdraw cannot read as one YAML mapping is a refusal, never "no spec"."""
    created = lab.ok("machine", "create", "server-fedora", "srv-13")
    digest = created["record_sha256"]
    generated = lab.repo / "vm-specs/.generated"
    path = generated / "srv-13.yml"
    other = lab.root / "other-spec.yml"
    other.write_text("name: elsewhere\n")

    def fifo(target: Path) -> None:
        os.mkfifo(target, 0o600)

    cases: list[tuple[str, Any, str]] = [
        ("malformed", "name: [srv-13\n", "not one valid YAML document"),
        ("two documents", "---\nname: srv-13\n---\nname: srv-13\n", "single document"),
        ("duplicate key", "name: srv-13\nimage: server-fedora\nname: srv-13\n", "duplicate key 'name'"),
        ("not UTF-8", b"name: \xff\xfe\n", "not one valid YAML document"),
        ("not a mapping", "- srv-13\n", "not a YAML mapping"),
        ("empty", "", "not a YAML mapping"),
        ("too large", "name: srv-13\n" + "# padding\n" * 8000, "exceeds"),
        ("symlink", lambda target: target.symlink_to(other), "cannot be read"),
        ("directory", lambda target: target.mkdir(), "not a regular file"),
        ("fifo", fifo, "not a regular file"),
    ]
    if os.geteuid() != 0:
        # root reads a mode-000 file; the other cases hold for root too.
        cases.append(("unreadable", lambda target: (target.write_text("name: srv-13\n"), target.chmod(0)), "cannot be read"))
    for label, content, reason in cases:
        if callable(content):
            content(path)
        elif isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
        before = lab.snapshot()
        result = lab.cli("machine", "withdraw", "srv-13", "--record-sha256", digest)
        require(result.returncode != 0 and "generated spec srv-13" in result.stderr and reason in result.stderr,
                f"withdraw went on with a {label} spec: {result.returncode} {result.stdout} {result.stderr}")
        require(lab.snapshot() == before and "srv-13" in lab.records(),
                f"a refused withdraw with a {label} spec changed the record or the spec")
        if path.is_dir() and not path.is_symlink():
            path.rmdir()
        else:
            path.chmod(0o600) if not path.is_symlink() else None
            path.unlink()

    # A generated directory that is a link elsewhere is no place to look.
    aside = lab.repo / "vm-specs/.generated-real"
    generated.rename(aside)
    generated.symlink_to(aside.name)
    try:
        before = lab.snapshot()
        result = lab.cli("machine", "withdraw", "srv-13", "--record-sha256", digest)
        require(result.returncode != 0 and "srv-13" in lab.records() and lab.snapshot() == before,
                f"withdraw went on through a linked generated directory: {result.stderr}")
    finally:
        generated.unlink()
        aside.rename(generated)

    # Nor is a dangling one: a link to nothing is not "no spec".
    generated.rename(aside)
    generated.symlink_to("missing-generated")
    try:
        before = lab.snapshot()
        result = lab.cli("machine", "withdraw", "srv-13", "--record-sha256", digest)
        require(result.returncode != 0 and "is not a real directory" in result.stderr
                and "srv-13" in lab.records() and lab.snapshot() == before,
                f"withdraw went on through a dangling generated directory link: {result.stdout} {result.stderr}")
    finally:
        generated.unlink()
        aside.rename(generated)

    # A spec that parses and differs from the projection is stale: it stays,
    # and the record, which never got past intent, is withdrawn.
    path.write_text("---\nname: srv-13\nstale: true\n")
    answer = lab.ok("machine", "withdraw", "srv-13", "--record-sha256", digest)
    require(answer == {"machine": "srv-13", "withdrawn": True} and "srv-13" not in lab.records()
            and path.read_text() == "---\nname: srv-13\nstale: true\n",
            f"a stale but well-formed spec stopped the withdrawal or was touched: {answer}")
    path.unlink()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hyperlab-create-plan-") as temporary:
        root = Path(temporary)
        lab = Lab(root)
        check_key_refusals(lab)
        check_bridge(lab)
        check_publication_faults(lab)
        check_withdraw(lab)
        check_withdraw_reads_the_spec(lab)
        check_forget(lab)
        check_plan_matches_factory(lab)
    print("C10 Machine create-plan and intent contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
