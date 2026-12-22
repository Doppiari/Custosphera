#!/usr/bin/env python3
"""The Workbench: Golden Image candidates, their capture and generalization.

See docs/adr/0015-golden-image-capture.md. A domain enters the Workbench only
through an explicit adopt; `seal` copies its shut-off disk, generalizes the
copy offline, scans it for leftovers, hashes it and renders an image manifest
for the existing `image_factory` local import. The source disk is only read.

Every write is atomic, every transaction holds one lock, and a failed seal
removes its staging so nothing half-made survives.

Every staged image carries its build provenance in the manifest: the
checkout commit the Workbench ran from, the base image and its digest, and
the package list read from the image without booting it, kept beside the
manifest and bound to it by digest.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree
from typing import Any

import yaml

from qcow2_header import HeaderError, gate

SCHEMA_VERSION = 1
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
SHA_RE = re.compile(r"^[a-f0-9]{64}$")
COMMIT_RE = re.compile(r"^[a-f0-9]{40}$")
PACKAGE_LINE = re.compile(r"^[A-Za-z0-9@._+-]+ [A-Za-z0-9:._+~^-]+$")
PACKAGE_MANAGERS = ("pacman", "dpkg", "rpm")
STATES = ("candidate", "captured")
PROFILE_NETWORK = {"dev": "dev", "gaming-clean": "clean", "gaming-dirty": "dirty"}

# Every ordinary account (UID_MIN..UID_MAX of login.defs) and its home goes,
# removed by the guest's own userdel inside the copy. virt-sysprep's
# `user-account` operation is not used: its Augeas lens cannot read Arch's
# /etc/login.defs and fails with "aug_get: no matching node".
REMOVE_USERS = (
    "awk -F: '$3 >= 1000 && $3 < 60000 {print $1}' /etc/passwd"
    " | while read -r name; do userdel -r \"$name\" 2>/dev/null || userdel \"$name\"; done"
)

# Generalization of the copy: the default operations, the users, and the
# deletes that cover what the default operations do not. Customizations run
# in command-line order, after the operations; running a command can write a
# machine-id into the guest again, so the machine-id is emptied last.
SYSPREP_ARGS = [
    "--operations", "defaults",
    "--run-command", REMOVE_USERS,
    "--delete", "/home/*",
    "--delete", "/root/.ssh",
    "--delete", "/root/.gnupg",
    "--delete", "/root/.local/share/keyrings",
    "--delete", "/root/.config",
    "--delete", "/root/.cache",
    "--delete", "/root/.npm",
    "--delete", "/var/lib/cloud/instance",
    "--delete", "/var/lib/cloud/instances",
    "--delete", "/var/lib/cloud/data",
    "--delete", "/etc/sudoers.d/90-cloud-init-users",
    "--delete", "/var/cache/pacman/pkg/*",
    "--truncate", "/etc/machine-id",
]

# A derivation (ADR 0026) installs packages offline; apt and dpkg leave their
# downloaded archives, package lists and logs behind. They go before the
# machine-id is emptied, which stays the last step.
APT_DELETES = [
    "--delete", "/var/cache/apt/archives/*.deb",
    "--delete", "/var/cache/apt/*.bin",
    "--delete", "/var/lib/apt/lists/*",
    "--delete", "/var/log/apt/*",
    "--delete", "/var/log/dpkg.log",
]
DERIVE_SYSPREP_ARGS = SYSPREP_ARGS[:-2] + APT_DELETES + SYSPREP_ARGS[-2:]

# Leftover scan: one guestfish script, one marker per probe. A leading `-`
# lets guestfish continue when a path is absent, which is the good case.
SCAN_PROBES = (
    ("home", "-ls /home"),
    ("root", "-ls /root"),
    ("machine-id", "-cat /etc/machine-id"),
    ("ssh-hostkeys", "glob-expand /etc/ssh/ssh_host_*"),
    ("cloud-instances", "-ls /var/lib/cloud/instances"),
    ("sudoers-cloud-init", "-is-file /etc/sudoers.d/90-cloud-init-users"),
    ("passwd", "-cat /etc/passwd"),
    ("apt-archives", "glob-expand /var/cache/apt/archives/*.deb"),
    ("apt-logs", "glob-expand /var/log/apt/*"),
    ("dpkg-log", "-is-file /var/log/dpkg.log"),
)

# How the agent starts in a derived image: a systemd wants link created when
# the package was installed, or a udev rule that pulls the unit in when the
# agent's virtio port appears.
AGENT_ACTIVATION_PROBES = (
    "glob-expand /etc/systemd/system/*.wants/qemu-guest-agent.service",
    "glob-expand /usr/lib/udev/rules.d/*qemu-guest-agent*",
    "glob-expand /lib/udev/rules.d/*qemu-guest-agent*",
)
ROOT_FORBIDDEN = re.compile(r"^(\.ssh|\.gnupg|\.local|\.config|\.cache|\.npm|\..*_history|\.netrc|\.git-credentials|\.aws|\.kube|\.docker)$")


class WorkbenchError(Exception):
    """A request or a state that must be refused."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise WorkbenchError(message)


def require_standalone(path: Path) -> None:
    try:
        gate(path)
    except HeaderError as exc:
        raise WorkbenchError(f"unsafe qcow2 header on {path}: {exc}") from exc


# --------------------------------------------------------------------------
# Registry


def registry_dir(root: Path) -> Path:
    return root / "registry"


def record_path(root: Path, domain: str) -> Path:
    require(bool(NAME_RE.fullmatch(domain)), f"invalid domain name: {domain!r}")
    return registry_dir(root) / f"{domain}.json"


def write_json(path: Path, data: dict[str, Any], mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    except BaseException:
        if os.path.exists(name):
            os.unlink(name)
        raise


def validate_record(data: Any) -> dict[str, Any]:
    require(isinstance(data, dict), "record must be an object")
    require(data.get("schema_version") == SCHEMA_VERSION, "unsupported record version")
    for key in ("domain", "image_id", "base_image"):
        require(isinstance(data.get(key), str) and NAME_RE.fullmatch(data[key]), f"record {key} is invalid")
    require(data.get("profile") in PROFILE_NETWORK, "record profile is invalid")
    require(data.get("state") in STATES, "record state is invalid")
    require(isinstance(data.get("adopted_by"), str) and data["adopted_by"], "record adopted_by is invalid")
    require(isinstance(data.get("adopted_at"), str) and data["adopted_at"], "record adopted_at is invalid")
    if data["state"] == "captured":
        captured = data.get("captured")
        require(isinstance(captured, dict), "a captured record needs its capture evidence")
        require(SHA_RE.fullmatch(str(captured.get("sha256", ""))) is not None, "capture digest is invalid")
        require(isinstance(captured.get("virtual_size_bytes"), int), "capture size is invalid")
    return data


def read_record(root: Path, domain: str) -> dict[str, Any]:
    path = record_path(root, domain)
    require(path.is_file() and not path.is_symlink(), f"{domain} is not in the Workbench")
    try:
        return validate_record(json.loads(path.read_text()))
    except ValueError as error:
        raise WorkbenchError(f"{domain} has an unreadable record: {error}") from None


def list_records(root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    records, errors = [], []
    directory = registry_dir(root)
    if not directory.is_dir():
        return records, errors
    for path in sorted(directory.glob("*.json")):
        try:
            records.append(validate_record(json.loads(path.read_text())))
        except (OSError, ValueError, WorkbenchError) as error:
            errors.append(f"{path.name}: {error}")
    return records, errors


class Lock:
    def __init__(self, root: Path) -> None:
        self.path = root / "workbench.lock"

    def __enter__(self) -> Lock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "w")
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.handle.close()
            raise WorkbenchError("another Workbench transaction is running") from None
        return self

    def __exit__(self, *_: object) -> None:
        fcntl.flock(self.handle, fcntl.LOCK_UN)
        self.handle.close()


# --------------------------------------------------------------------------
# Commands


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def is_placeholder(path: Path, image_id: str) -> bool:
    """A reviewed not-built manifest that only reserves an image id.

    A Template can name an image before its capture exists; the seal then
    replaces this placeholder. Anything with a digest, a recorded source or
    another status is a real manifest and is never replaced.
    """
    if path.is_symlink() or not path.is_file():
        return False
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return False
    return (isinstance(data, dict) and data.get("id") == image_id
            and data.get("status") == "not-built" and data.get("sha256") is None
            and data.get("source_sha256") is None and data.get("source_type") == "local")


def require_not_a_machine(repo: Path, domain: str) -> None:
    """A product Machine holds a person's work; it is never a candidate."""
    projection = repo / "vm-specs" / ".generated" / f"{domain}.yml"
    require(not projection.exists() and not projection.is_symlink(),
            f"{domain} is a product Machine; only a domain built for capture can enter the Workbench")


def cmd_adopt(args: argparse.Namespace) -> dict[str, Any]:
    root, repo = Path(args.root), Path(args.repo)
    require(NAME_RE.fullmatch(args.domain) is not None, "invalid domain name")
    require(NAME_RE.fullmatch(args.image_id) is not None, "invalid image id")
    require(args.profile in PROFILE_NETWORK, f"profile must be one of {', '.join(PROFILE_NETWORK)}")
    require_not_a_machine(repo, args.domain)
    base = repo / "images" / f"{args.base_image}.yml"
    require(base.is_file(), f"base image manifest {base.name} does not exist")
    manifest = repo / "images" / f"{args.image_id}.yml"
    require(not manifest.exists() or is_placeholder(manifest, args.image_id),
            f"images/{args.image_id}.yml already exists; a sealed image is never replaced, pick a new id")
    with Lock(root):
        path = record_path(root, args.domain)
        require(not path.exists(), f"{args.domain} is already in the Workbench")
        records, _ = list_records(root)
        require(all(item["image_id"] != args.image_id for item in records),
                f"image id {args.image_id} is already taken by another candidate")
        record = {
            "schema_version": SCHEMA_VERSION,
            "domain": args.domain,
            "image_id": args.image_id,
            "base_image": args.base_image,
            "profile": args.profile,
            "state": "candidate",
            "adopted_by": args.by,
            "adopted_at": now(),
        }
        write_json(path, validate_record(record))
    return record


def cmd_release(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root)
    with Lock(root):
        record = read_record(root, args.domain)
        staging = root / "staging" / record["image_id"]
        if staging.exists():
            shutil.rmtree(staging)
        record_path(root, args.domain).unlink()
    return {"domain": args.domain, "released": True}


def cmd_list(args: argparse.Namespace) -> dict[str, Any]:
    records, errors = list_records(Path(args.root))
    return {"candidates": records, "errors": errors}


def cmd_show(args: argparse.Namespace) -> dict[str, Any]:
    return read_record(Path(args.root), args.domain)


def failure_detail(text: str) -> str:
    """The lines that say what went wrong, not the tool's closing advice."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    errors = [line for line in lines if "error" in line.lower() and "reporting bugs" not in line.lower()]
    return " | ".join((errors or lines)[-4:])


def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(argv, capture_output=True, text=True, check=False, **kwargs)
    if result.returncode != 0:
        raise WorkbenchError(f"{Path(argv[0]).name} failed: " + failure_detail(result.stderr or result.stdout))
    return result


def domain_disk(domain: str) -> Path:
    state = run(["virsh", "-c", "qemu:///system", "domstate", domain]).stdout.strip()
    require(state == "shut off", f"{domain} must be shut off before capture (it is {state!r})")
    listing = run(["virsh", "-c", "qemu:///system", "domblklist", domain, "--details"]).stdout
    disks = []
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[0] == "file" and fields[1] == "disk":
            disks.append(fields[3])
    require(len(disks) == 1, f"{domain} must have exactly one file disk, found {len(disks)}")
    disk = Path(disks[0])
    require(disk.is_absolute() and disk.is_file(), f"{domain} disk {disk} is not a readable file")
    return disk


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def checkout_provenance(repo: Path) -> dict[str, Any]:
    """The commit the Workbench runs from, and whether tracked files differ.

    The Workbench runs as root over the operator's checkout: no optional
    locks, so `git status` never rewrites the index as root.
    """
    git = ["git", "--no-optional-locks", "-c", f"safe.directory={repo}", "-C", str(repo)]
    commit = run([*git, "rev-parse", "--verify", "HEAD"]).stdout.strip()
    require(COMMIT_RE.fullmatch(commit) is not None, "the Workbench must run from a git checkout")
    changed = run([*git, "status", "--porcelain", "--untracked-files=no"]).stdout.strip()
    return {"workbench_commit": commit, "workbench_tree_dirty": bool(changed)}


def package_list(image: Path) -> tuple[str, list[str]]:
    """The image's installed packages, read by libguestfs inspection only."""
    report = run(["virt-inspector", "--no-icons", "--format", "qcow2", "-a", str(image)]).stdout
    try:
        systems = ElementTree.fromstring(report).findall("operatingsystem")
    except ElementTree.ParseError as error:
        raise WorkbenchError(f"virt-inspector returned unreadable output: {error}") from None
    require(len(systems) == 1, "the image must hold exactly one operating system")
    manager = (systems[0].findtext("package_format") or "").strip()
    require(manager in PACKAGE_MANAGERS, f"unknown package format {manager!r}")
    lines = set()
    for application in systems[0].iterfind("applications/application"):
        name, epoch, version, release = (
            (application.findtext(tag) or "").strip() for tag in ("name", "epoch", "version", "release")
        )
        version += f"-{release}" if release else ""
        if epoch not in ("", "0"):
            version = f"{epoch}:{version}"
        line = f"{name} {version}"
        # Text that came out of the image is kept only in this narrow form.
        require(PACKAGE_LINE.fullmatch(line) is not None, f"unreadable package entry {line[:80]!r}")
        lines.add(line)
    require(bool(lines), "the image's package list is empty")
    return manager, sorted(lines)


def stage_build(staging: Path, image_id: str, image: Path, checkout: dict[str, Any],
                base_id: str, base_sha256: str | None) -> dict[str, Any]:
    manager, lines = package_list(image)
    listing = staging / "packages.txt"
    listing.write_text("\n".join(lines) + "\n")
    os.chmod(listing, 0o644)
    return {
        **checkout,
        "base_image": base_id,
        "base_sha256": base_sha256,
        "packages": {
            "manager": manager,
            "count": len(lines),
            "file": f"packages/{image_id}.txt",
            "sha256": sha256_file(listing),
        },
    }


def scan_script() -> str:
    lines = []
    for marker, command in SCAN_PROBES:
        lines.append(f"echo @@{marker}")
        lines.append(command)
    return "\n".join(lines) + "\n"


def guestfish_read(image: Path, script: str) -> str:
    return run(["guestfish", "--ro", "--format=qcow2", "-a", str(image), "-i"], input=script).stdout


def evaluate_scan(output: str) -> list[str]:
    """Return every leftover the scan output proves; empty means clean."""
    sections: dict[str, list[str]] = {}
    current = None
    for raw in output.splitlines():
        line = raw.strip()
        if line.startswith("@@"):
            current = line[2:]
            sections[current] = []
        elif current is not None and line:
            sections[current].append(line)
    missing = [marker for marker, _ in SCAN_PROBES if marker not in sections]
    if missing:
        return [f"the scan did not run completely (missing {', '.join(missing)})"]

    problems = []
    if sections["home"]:
        problems.append("home directories remain: " + ", ".join(sections["home"]))
    for entry in sections["root"]:
        if ROOT_FORBIDDEN.match(entry):
            problems.append(f"/root/{entry} remains")
    machine_id = [line for line in sections["machine-id"] if line != "uninitialized"]
    if machine_id:
        problems.append("/etc/machine-id is not empty")
    if sections["ssh-hostkeys"]:
        problems.append("SSH host keys remain: " + ", ".join(sections["ssh-hostkeys"]))
    if sections["cloud-instances"]:
        problems.append("cloud-init instance state remains")
    if sections["sudoers-cloud-init"] == ["true"]:
        problems.append("/etc/sudoers.d/90-cloud-init-users remains")
    for entry in sections["passwd"]:
        fields = entry.split(":")
        if len(fields) >= 3 and fields[2].isdigit():
            uid = int(fields[2])
            if 1000 <= uid < 60000:
                problems.append(f"user account {fields[0]} (uid {uid}) remains")
    if sections["apt-archives"]:
        problems.append("downloaded packages remain: " + ", ".join(sections["apt-archives"]))
    if sections["apt-logs"]:
        problems.append("apt logs remain: " + ", ".join(sections["apt-logs"]))
    if "true" in sections["dpkg-log"]:
        problems.append("/var/log/dpkg.log remains")
    return problems


def render_manifest(repo: Path, record: dict[str, Any], sha256: str, virtual_size_bytes: int,
                    build: dict[str, Any]) -> str:
    base = yaml.safe_load((repo / "images" / f"{record['base_image']}.yml").read_text())
    network = PROFILE_NETWORK[record["profile"]]
    size_gib = max(1, math.ceil(virtual_size_bytes / (1024 ** 3)))
    version = record["image_id"].rsplit("-", 1)[-1] if record["image_id"][-8:].isdigit() else now()[:10]
    manifest = {
        "schema_version": 1,
        "id": record["image_id"],
        "display_name": f"HyperLab {record['profile']} workstation",
        "os_family": base["os_family"],
        "os_variant": base["os_variant"],
        "version": version,
        "format": "qcow2",
        "status": "not-built",
        "sha256": None,
        "private": True,
        "contains_personal_data": False,
        "generalized": True,
        "instance_policy": "multiple",
        "source_type": "local",
        "source_url": None,
        "source_checksum_url": None,
        "source_sha256": sha256,
        "filename": f"{record['image_id']}.qcow2",
        "virtual_size_gib": size_gib,
        "minimum_size_gib": size_gib,
        "min_memory_mb": max(int(base.get("min_memory_mb", 2048)), 4096),
        "supports": base["supports"],
        "requires": base["requires"],
        "defaults": {
            "lifecycle": "permanent",
            "device_profile": base["defaults"]["device_profile"],
            "network_profile": network,
        },
        "network_allowlist": [network],
        "licensing": {"redistributable": False},
        "looking_glass_host_build_required": None,
        "looking_glass_host_build_observed": None,
        "notes": (
            f"Captured through the Workbench from {record['domain']} "
            f"({record['profile']} profile) over the {record['base_image']} base. "
            "Generalized offline with virt-sysprep: no user account, home "
            "directory, SSH key, machine identity, history or cloud-init "
            "instance; the leftover scan passed. Machines from this image get "
            "their account from cloud-init and their rice from the profile "
            "playbook."
        ),
        "build": build,
    }
    return "---\n" + yaml.safe_dump(manifest, sort_keys=False, default_flow_style=None)


def cmd_seal(args: argparse.Namespace) -> dict[str, Any]:
    root, repo = Path(args.root), Path(args.repo)
    with Lock(root):
        record = read_record(root, args.domain)
        require(record["state"] == "candidate", f"{args.domain} is already captured; release it first")
        require_not_a_machine(repo, args.domain)
        checkout = checkout_provenance(repo)
        base = yaml.safe_load((repo / "images" / f"{record['base_image']}.yml").read_text())
        source = domain_disk(args.domain)
        staging = root / "staging" / record["image_id"]
        require(not staging.exists(), f"stale staging {staging} exists; release and adopt again")
        staging.mkdir(parents=True, mode=0o700)
        image = staging / f"{record['image_id']}.qcow2"
        try:
            partial = staging / f"{record['image_id']}.qcow2.new"
            require_standalone(source)
            run(["qemu-img", "convert", "-f", "qcow2", "-O", "qcow2", str(source), str(partial)])
            require_standalone(partial)
            # virt-sysprep applies --format only to the -a that follows it.
            run(["virt-sysprep", "--format", "qcow2", "-a", str(partial), *SYSPREP_ARGS])
            problems = evaluate_scan(guestfish_read(partial, scan_script()))
            require(not problems, "the generalized image still holds: " + "; ".join(problems))
            build = stage_build(staging, record["image_id"], partial, checkout,
                                record["base_image"], base.get("sha256"))
            run(["qemu-img", "check", "-f", "qcow2", str(partial)])
            info = json.loads(run(["qemu-img", "info", "-f", "qcow2", "--output=json", str(partial)]).stdout)
            require(info.get("format") == "qcow2" and "backing-filename" not in info,
                    "the captured image must be a standalone qcow2")
            os.replace(partial, image)
            os.chmod(image, 0o600)
            digest = sha256_file(image)
            size = int(info["virtual-size"])
            manifest = render_manifest(repo, record, digest, size, build)
            (staging / "manifest.yml").write_text(manifest)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        record["state"] = "captured"
        record["captured"] = {
            "sha256": digest,
            "virtual_size_bytes": size,
            "staged_image": str(image),
            "captured_at": now(),
        }
        write_json(record_path(root, args.domain), validate_record(record))
    return {
        "domain": args.domain,
        "image_id": record["image_id"],
        "staged_image": str(image),
        "sha256": digest,
        "manifest": str(staging / "manifest.yml"),
        "packages": str(staging / "packages.txt"),
    }


def agent_present(image: Path) -> list[str]:
    """What keeps the QEMU Guest Agent from starting in the image; empty is good."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "image_guest_agent", Path(__file__).resolve().parent / "image_guest_agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    answer = module.evaluate(guestfish_read(image, module.script()))
    problems = []
    if not answer["qemu_guest_agent"]:
        problems.append("the QEMU Guest Agent binary or unit is missing")
    activation = guestfish_read(image, "\n".join(AGENT_ACTIVATION_PROBES) + "\n")
    if not [line for line in activation.splitlines() if line.strip()]:
        problems.append("nothing starts the QEMU Guest Agent (no wants link, no udev rule)")
    return problems


def render_derived_manifest(placeholder: dict[str, Any], sha256: str, virtual_size_bytes: int,
                            build: dict[str, Any]) -> str:
    size_gib = max(1, math.ceil(virtual_size_bytes / (1024 ** 3)))
    manifest = dict(placeholder)
    manifest.update({
        "version": now()[:10].replace("-", ""),
        "status": "not-built",
        "sha256": None,
        "source_sha256": sha256,
        "virtual_size_gib": size_gib,
        "minimum_size_gib": size_gib,
        "build": build,
    })
    return "---\n" + yaml.safe_dump(manifest, sort_keys=False, default_flow_style=None)


def cmd_derive(args: argparse.Namespace) -> dict[str, Any]:
    """Derive an image offline from a sealed base (ADR 0026); nothing boots."""
    root, repo, store = Path(args.root), Path(args.repo), Path(args.store)
    require(NAME_RE.fullmatch(args.image_id) is not None, "invalid image id")
    target = repo / "images" / f"{args.image_id}.yml"
    require(is_placeholder(target, args.image_id),
            f"images/{args.image_id}.yml must be a not-built placeholder; a sealed image is never replaced")
    placeholder = yaml.safe_load(target.read_text(encoding="utf-8"))
    derive = placeholder.get("derive")
    require(isinstance(derive, dict) and isinstance(derive.get("base"), str)
            and isinstance(derive.get("install"), list) and derive["install"],
            f"images/{args.image_id}.yml has no reviewed derive section")
    packages = derive["install"]
    require(all(isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", name) for name in packages),
            "the package list holds an invalid name")
    base_manifest = yaml.safe_load((repo / "images" / f"{derive['base']}.yml").read_text(encoding="utf-8"))
    require(base_manifest.get("status") == "sealed" and SHA_RE.fullmatch(str(base_manifest.get("sha256"))),
            f"base {derive['base']} is not sealed")
    base = store / "bases" / "linux" / base_manifest["filename"]
    require(base.is_file() and not base.is_symlink(), f"base image {base} is missing or redirected")
    require(sha256_file(base) == base_manifest["sha256"],
            f"base {derive['base']} no longer matches its sealed digest")
    checkout = checkout_provenance(repo)
    with Lock(root):
        require(all(item["image_id"] != args.image_id for item in list_records(root)[0]),
                f"image id {args.image_id} is taken by a Workbench candidate")
        staging = root / "staging" / args.image_id
        require(not staging.exists(), f"stale staging {staging} exists; discard it first")
        staging.mkdir(parents=True, mode=0o700)
        image = staging / f"{args.image_id}.qcow2"
        try:
            partial = staging / f"{args.image_id}.qcow2.new"
            require_standalone(base)
            run(["qemu-img", "convert", "-f", "qcow2", "-O", "qcow2", str(base), str(partial)])
            require_standalone(partial)
            # apt in the appliance verifies every package against the archive
            # keys already in the sealed base.
            run(["virt-customize", "--format", "qcow2", "-a", str(partial), "--network",
                 "--install", ",".join(packages)])
            run(["virt-sysprep", "--format", "qcow2", "-a", str(partial), *DERIVE_SYSPREP_ARGS])
            problems = evaluate_scan(guestfish_read(partial, scan_script())) + agent_present(partial)
            require(not problems, "the derived image is refused: " + "; ".join(problems))
            build = stage_build(staging, args.image_id, partial, checkout,
                                derive["base"], base_manifest["sha256"])
            run(["qemu-img", "check", "-f", "qcow2", str(partial)])
            info = json.loads(run(["qemu-img", "info", "-f", "qcow2", "--output=json", str(partial)]).stdout)
            require(info.get("format") == "qcow2" and "backing-filename" not in info,
                    "the derived image must be one flat qcow2")
            partial.rename(image)
            os.chmod(image, 0o600)
            digest = sha256_file(image)
            manifest = render_derived_manifest(placeholder, digest, int(info["virtual-size"]), build)
            (staging / "manifest.yml").write_text(manifest)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return {"image_id": args.image_id, "base": derive["base"], "installed": packages,
            "staged_image": str(image), "sha256": digest, "manifest": str(staging / "manifest.yml"),
            "packages": str(staging / "packages.txt")}


def cmd_discard(args: argparse.Namespace) -> dict[str, Any]:
    """Remove a derived image's staging; a candidate's staging needs release."""
    root = Path(args.root)
    require(NAME_RE.fullmatch(args.image_id) is not None, "invalid image id")
    with Lock(root):
        require(all(item["image_id"] != args.image_id for item in list_records(root)[0]),
                f"{args.image_id} belongs to a Workbench candidate; release the candidate instead")
        staging = root / "staging" / args.image_id
        existed = staging.exists()
        if existed:
            shutil.rmtree(staging)
    return {"image_id": args.image_id, "discarded": existed}


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="workbench", description=__doc__.splitlines()[0])
    root.add_argument("--root", default="/var/lib/hyperlab-workbench")
    commands = root.add_subparsers(dest="command", required=True)

    adopt = commands.add_parser("adopt")
    adopt.add_argument("--repo", required=True)
    adopt.add_argument("--domain", required=True)
    adopt.add_argument("--image-id", required=True)
    adopt.add_argument("--base-image", required=True)
    adopt.add_argument("--profile", required=True)
    adopt.add_argument("--by", required=True)
    adopt.set_defaults(handler=cmd_adopt)

    seal = commands.add_parser("seal")
    seal.add_argument("--repo", required=True)
    seal.add_argument("--domain", required=True)
    seal.set_defaults(handler=cmd_seal)

    derive = commands.add_parser("derive")
    derive.add_argument("--repo", required=True)
    derive.add_argument("--store", required=True)
    derive.add_argument("--image-id", required=True)
    derive.set_defaults(handler=cmd_derive)

    discard = commands.add_parser("discard")
    discard.add_argument("--image-id", required=True)
    discard.set_defaults(handler=cmd_discard)

    for name, handler in (("release", cmd_release), ("show", cmd_show)):
        sub = commands.add_parser(name)
        sub.add_argument("--domain", required=True)
        sub.set_defaults(handler=handler)

    commands.add_parser("list").set_defaults(handler=cmd_list)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        result = args.handler(args)
    except (WorkbenchError, OSError, KeyError, ValueError) as error:
        print(f"workbench: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
