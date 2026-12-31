"""What the shell may offer when it creates a Machine, and how it is provisioned.

The creation plan is computed by the same factory code that writes the
Machine record, so the shell only shows limits the factory enforces. The
provisioning steps are the documented commands of docs/first-machine.md,
derived from one Machine record and its projected VM spec; the reviewed
provisioner runs them, never anything a caller supplies. See ADR 0017.

The provisioner leaves a receipt of every run below
$XDG_STATE_HOME/hyperlab/provisioning/; `provisioning_status` reads it, and
only a receipt that says every step of this record's plan ended with 0 reads
as provisioned. An existing Machine can instead earn a dated verification
receipt; with the operator's assertion, the earlier steps are recorded as
set up by hand (ADR 0073). A missing receipt reads "Not verified yet"; an
unreadable or foreign one reads "unknown".
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .errors import ContractError, HyperlabError, Unavailable
from .machine_factory import (
    MACHINE_ID_RE,
    _image,
    _repo_root,
    _resource_values,
    custom_limits,
    join_reasons,
    os_label,
    project_vm_spec,
    read_generated_spec,
    template_catalog,
)
from .machine_registry import _fsync_directory, _state_home, read_machine

# The one guest key of this host. Only the public half is ever read.
GUEST_KEY = Path(".ssh/hyperlab_ed25519.pub")
GUEST_KEY_LIMIT = 4096
KEY_RE = re.compile(r"^ssh-ed25519 (AAAAC3NzaC1lZDI1NTE5[A-Za-z0-9+/]+={0,2})(?: [^\r\n]*)?$")
# A key type is named in a refusal only when it looks like one.
KEY_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9@.-]{0,63}$")

# Reviewed profile playbooks. A Template whose workspace is not a server must
# have one here, or it is not offered for creation.
SERVER_WORKSPACE = "server"
PROFILE_PLAYBOOKS = {
    "workstation-dev": "playbooks/guest-arch-dev-vfio.yml",
    "workstation-dev-standard": "playbooks/guest-arch-dev.yml",
    "workstation-personal": "playbooks/guest-arch-personal.yml",
    "gaming-clean": "playbooks/guest-arch-gaming-clean.yml",
    "gaming-dirty": "playbooks/guest-arch-gaming-dirty.yml",
}

# Placeholder for the private hash file; the provisioner substitutes it.
ACCESS_FILE = "{access_file}"

# The steps of each kind of Machine, in order. A workstation ends by proving
# what the steps before it should have left: passwordless sudo gone and, for
# a VFIO Machine with Linux Looking Glass, a sender that reaches capture.
SERVER_STEP_IDS = ("create-domain", "inventory", "close-access")
WORKSTATION_STEP_IDS = ("create-domain", "inventory", "profile-first", "profile-second",
                        "close-access", "verify")
STEP_LABELS = {
    "create-domain": "Create and start the domain",
    "inventory": "Publish the inventory and pin the SSH host key",
    "profile-first": "Apply the profile and set the password",
    "profile-second": "Apply the profile again (expect no changes)",
    "close-access": "Restrict the guest agent and end passwordless sudo",
}


def guest_key(home: Path) -> dict[str, str]:
    """Validate the host's guest key; return its key line and fingerprint.

    Every refusal names what is wrong and never repeats the file's content.
    """
    path = Path(home) / GUEST_KEY
    try:
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise Unavailable(f"the guest key ~/{GUEST_KEY} is a symbolic link")
        if not stat.S_ISREG(mode):
            raise Unavailable(f"the guest key ~/{GUEST_KEY} is missing")
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise Unavailable(f"the guest key ~/{GUEST_KEY} is missing") from exc
    except OSError as exc:
        # The error's own text holds the full path; the shell shows this one.
        raise Unavailable(f"The guest key ~/{GUEST_KEY} cannot be read") from exc
    if len(data) > GUEST_KEY_LIMIT:
        raise ContractError(f"~/{GUEST_KEY} is too large to be one public key")
    text = data.decode("ascii", "replace")
    if "PRIVATE KEY" in text:
        raise ContractError(f"~/{GUEST_KEY} holds a private key; it must hold the public one")
    # Physical lines, blank ones included; only the final newline is not a line.
    lines = text.removesuffix("\n").split("\n")
    if not text.strip():
        raise ContractError(f"~/{GUEST_KEY} is empty")
    if len(lines) > 1:
        raise ContractError(f"~/{GUEST_KEY} holds {len(lines)} lines; it must hold exactly one public key")
    lines = [lines[0].strip()]
    kind = lines[0].split()[0]
    if kind != "ssh-ed25519":
        named = kind if KEY_TYPE_RE.fullmatch(kind) else "an unknown type"
        raise ContractError(f"~/{GUEST_KEY} is not an ed25519 key ({named})")
    match = KEY_RE.fullmatch(lines[0])
    if match is None:
        raise ContractError(f"~/{GUEST_KEY} is not one ssh-ed25519 public key line")
    try:
        blob = base64.b64decode(match.group(1), validate=True)
    except binascii.Error as exc:
        raise ContractError(f"~/{GUEST_KEY} is not valid base64") from exc
    if len(blob) != 51 or blob[4:15] != b"ssh-ed25519" or blob[15:19] != b"\x00\x00\x00\x20":
        raise ContractError(f"~/{GUEST_KEY} has the wrong ed25519 shape")
    fingerprint = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    # The comment stays on the host: the guest gets type and key only.
    return {"path": f"~/{GUEST_KEY}", "line": f"ssh-ed25519 {match.group(1)}",
            "fingerprint": f"SHA256:{fingerprint}"}


def _provision(template_id: str, workspace: str) -> dict[str, Any]:
    if workspace == SERVER_WORKSPACE:
        return {"profile_playbook": None, "password": False}
    playbook = PROFILE_PLAYBOOKS.get(template_id)
    if playbook is None:
        return {"profile_playbook": None, "password": False,
                "blocked_reason": "no reviewed profile playbook for this Template"}
    return {"profile_playbook": playbook, "password": True}


def creation_plan(repo_root: Path | str, *, home: Path, cpu_count: int) -> dict[str, Any]:
    """Every Template, with what a Machine from it may be.

    One that cannot be created now is listed too, not creatable, with the
    reason and without resources, whatever blocks it: the Template, its image,
    its provisioning or the guest key.
    """
    root = _repo_root(repo_root)
    if not isinstance(cpu_count, int) or cpu_count < 1:
        raise Unavailable("the host CPU count is unknown")

    try:
        key = guest_key(home)
        key_entry = {"available": True, "path": key["path"], "fingerprint": key["fingerprint"],
                     "reason": ""}
    except (Unavailable, ContractError) as exc:
        key_entry = {"available": False, "path": f"~/{GUEST_KEY}", "fingerprint": None,
                     "reason": str(exc)}

    templates = []
    for entry in template_catalog(root):
        image = _image(root, entry["image"]["id"])
        provision = _provision(entry["id"], entry["presentation"]["workspace_profile"])
        unreviewed = provision.pop("blocked_reason", None)
        # The key first: it is the one the operator can mend on this host.
        blocked = [] if key_entry["available"] else [key_entry["reason"]]
        if not entry["ready"]:
            blocked.append(entry["blocked_reason"])
        elif unreviewed is not None:
            blocked.append(unreviewed)
        smallest_disk = entry["minimum_disk_gib"]
        # Nothing is offered from a Template that cannot be created now, and
        # the image of one that is not ready has no reviewed size.
        resource_profiles = [] if blocked else entry["resource_profiles"]
        profiles = {}
        for profile in resource_profiles:
            if profile != "custom":
                profiles[profile] = _resource_values(image, profile, memory_mb=None,
                                                     vcpus=None, disk_gib=None,
                                                     minimum_disk_gib=smallest_disk)
        custom = None
        if "custom" in resource_profiles:
            # The same bounds the factory holds a custom request to.
            custom = custom_limits(image, minimum_disk_gib=smallest_disk, cpu_count=cpu_count)
        templates.append({
            "id": entry["id"],
            "display_name": entry["display_name"],
            "version": entry["version"],
            "image": entry["image"]["id"],
            # The same label the Machine cards show, from the manifest.
            "os": os_label(image),
            "lifecycles": entry["lifecycles"],
            "default_lifecycle": entry["defaults"]["lifecycle"],
            "device_capability": entry["defaults"]["device_capability"],
            "network_profiles": entry["network_profiles"],
            "default_network": entry["defaults"]["network_profile"],
            "resource_profiles": resource_profiles,
            "default_resource_profile": entry["defaults"]["resource_profile"],
            "profiles": profiles,
            "custom": custom,
            "looking_glass_mode": entry["presentation"]["looking_glass_mode"],
            "provision": provision,
            "creatable": not blocked,
            "blocked_reason": join_reasons(blocked),
        })

    return {
        "schema": 1,
        "machine_id_pattern": MACHINE_ID_RE.pattern,
        "host": {"vcpus": cpu_count},
        "guest_key": key_entry,
        "templates": templates,
    }


def same_document(left: Any, right: Any) -> bool:
    """Equality that keeps YAML's scalar types.

    Plain equality takes true for 1, 0 for false and 2048.0 for 2048; the
    spec's readers do not, so neither does the projection comparison.
    """
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return ({(type(key), key) for key in left} == {(type(key), key) for key in right}
                and all(same_document(value, right[key]) for key, value in left.items()))
    if isinstance(left, list):
        return len(left) == len(right) and all(map(same_document, left, right))
    return left == right


def provision_steps(repo_root: Path | str, machine_id: str, *, home: Path,
                    runtime_dir: Path, state_home: Path | None = None) -> dict[str, Any]:
    """The documented commands for one created and projected Machine."""
    root = _repo_root(repo_root)
    if not isinstance(machine_id, str) or MACHINE_ID_RE.fullmatch(machine_id) is None:
        raise ContractError("invalid Machine id")
    record = read_machine(machine_id, state_home=state_home)
    spec = f"vm-specs/.generated/{machine_id}.yml"
    # The record is the authority and the spec only its projection: what
    # stands there must be exactly what the record projects to now. A link,
    # an unreadable or malformed file, or one edited by hand is refused
    # before any step, like a missing one.
    stored = read_generated_spec(root, machine_id)
    if stored is None:
        raise Unavailable(f"{machine_id} is not projected; run hyperlabctl machine project first")
    if not same_document(stored, project_vm_spec(root, record)):
        raise ContractError(f"{spec} differs from the projection of the Machine record {machine_id}")
    provision = _provision(record["template"]["id"], record["presentation"]["workspace_profile"])
    if "blocked_reason" in provision:
        raise ContractError(provision["blocked_reason"])
    key = guest_key(home)
    runtime = Path(runtime_dir)
    if not runtime.is_absolute():
        raise ContractError("the runtime directory must be absolute")
    inventory = str(runtime / f"{machine_id}.ini")

    steps = [
        {"id": "create-domain", "label": STEP_LABELS["create-domain"],
         "password": False,
         "argv": ["ansible-playbook", "playbooks/vm-create.yml", "-K",
                  "-e", f"guest_spec={spec}", "-e", "guest_start_after_create=true",
                  "-e", json.dumps({"guest_cloud_init_ssh_public_keys": [key["line"]]},
                                   separators=(",", ":"))]},
        {"id": "inventory", "label": STEP_LABELS["inventory"],
         "password": False,
         # Runs as the Machine's owner and never escalates: no become prompt.
         "argv": ["ansible-playbook", "playbooks/vm-guest-inventory.yml", "-i", "inventory.ini",
                  "-e", f"guest_spec={spec}"]},
    ]
    playbook = provision["profile_playbook"]
    if playbook is not None:
        profile = ["ansible-playbook", "-i", "inventory.ini", "-i", inventory, playbook]
        steps.append({"id": "profile-first", "label": STEP_LABELS["profile-first"],
                      "password": True, "argv": [*profile, "-e", "@" + ACCESS_FILE]})
        steps.append({"id": "profile-second", "label": STEP_LABELS["profile-second"],
                      "password": False, "argv": profile})
    steps.append(close_access_step(inventory))
    if playbook is not None:
        steps.append({"id": "verify", "label": verify_label(record), "password": False,
                      "argv": ["hyperlabctl", "machine", "verify-provisioning", machine_id]})
    return {"schema": 1, "machine": machine_id, "spec": spec, "steps": steps}


def close_access_step(inventory: str) -> dict[str, Any]:
    """Once the host key is pinned and the profile has run: restrict the
    guest agent, and end passwordless sudo when the account has a password.
    The provisioner runs it as a step; `machine close-access` runs it alone."""
    return {"id": "close-access", "label": STEP_LABELS["close-access"], "password": False,
            "argv": ["ansible-playbook", "-i", "inventory.ini", "-i", inventory,
                     "playbooks/guest-close-access.yml"]}


def step_ids(record: dict[str, Any]) -> list[str] | None:
    """The ids of the steps this record's Template calls for, or None when
    it has no reviewed provisioning."""
    provision = _provision(record["template"]["id"], record["presentation"]["workspace_profile"])
    if "blocked_reason" in provision:
        return None
    return list(WORKSTATION_STEP_IDS if provision["profile_playbook"] else SERVER_STEP_IDS)


def earlier_step_ids(record: dict[str, Any]) -> list[str] | None:
    """The run steps an operator may assert were done by hand: every step but
    the workstation's last, whose proofs the verification itself observes."""
    ids = step_ids(record)
    return None if ids is None else [step for step in ids if step != "verify"]


def looking_glass_proof(record: dict[str, Any]) -> bool:
    """Whether the final step must see the Linux Looking Glass sender capture."""
    return (record["device_capability"] == "vfio"
            and record["presentation"]["looking_glass_mode"] == "linux-experimental")


def verify_label(record: dict[str, Any]) -> str:
    if looking_glass_proof(record):
        return "Prove sudo asks for the password and Looking Glass reaches capture"
    return "Prove sudo asks for the password"


# ------------------------------------------------------------- the receipt
#
# The provisioner and the verification command share the private receipt
# directory, lock and envelope. Each uses its own ordered step IDs.

RECEIPT_SCHEMA = 1
RECEIPT_LIMIT = 256 * 1024
RECEIPT_KEYS = {"schema", "machine", "record_sha256", "state", "started_at", "ended_at",
                "from_step", "reason", "steps"}
RECEIPT_STEP_KEYS = {"id", "label", "result", "exit"}
RECEIPT_STATES = ("running", "finished", "failed", "interrupted", "verified", "verification-failed")
# A step the operator asserted was done by hand. Only a verified receipt
# holds one, before every observed check; it is never a run's own step.
ASSERTED = "operator-asserted"
STEP_RESULTS = ("pending", "running", "ok", "failed", "interrupted", ASSERTED)
# The result the first unfinished step may have in each state of the run.
UNFINISHED_RESULT = {"verification-failed": ("failed",), "running": ("running", "pending"), "failed": ("failed",),
                     "interrupted": ("interrupted", "pending")}
PROBE_ERRORS = (HyperlabError, OSError, subprocess.TimeoutExpired)
PROVISIONER = "privatestack-machine-provision"
# The one sentence a verification records when it finds the access that
# close-access removes still open; its reading names close-access next.
ACCESS_OPEN = ("Access is still open: close-access has not run on this Machine "
               "(its guest agent can run commands, or sudo asks for no password).")
OPEN_ACCESS_CHECKS = ("agent", "sudo")
TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def receipt_directory(state_home: Path | None = None) -> Path:
    return _state_home(state_home) / "hyperlab" / "provisioning"


def _owned_directory(path: Path, *, exact_mode: int | None = None) -> bool:
    """True for a real directory of this user; False when it is absent."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or (exact_mode is not None and stat.S_IMODE(info.st_mode) != exact_mode)):
        raise Unavailable(f"{path} is not a private directory of this user")
    return True


def keep_deleted_logs(machine_id: str, stamp: str, *, state_home: Path | None = None,
                      move: bool = True) -> list[tuple[Path, Path]]:
    """Move a deleted Machine's logs to provisioning/deleted/, under `stamp`.

    NAME.log and NAME.log.1 become deleted/NAME-<stamp>.log and
    deleted/NAME-<stamp>.log.1, so the next Machine of that name neither
    rotates them away nor reads them as its own. `stamp` is a UTC time,
    YYYYMMDDTHHMMSSZ. The caller holds the Machine's lock.

    Everything is judged before anything moves, and nothing is ever
    replaced. A log that is not a regular file of this user, a deleted/ that
    is not a real 0700 directory of this user and a destination that exists
    are refusals. deleted/ is made, 0700, only when there is a log to move;
    a log that is not there is skipped. Returns the moves in order; with
    `move` false, the moves it would make, and it changes nothing.
    """
    if MACHINE_ID_RE.fullmatch(machine_id) is None or re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", stamp) is None:
        raise ContractError("a kept log is named by a Machine name and a UTC time, YYYYMMDDTHHMMSSZ")
    directory = receipt_directory(state_home)
    deleted = directory / "deleted"
    moves: list[tuple[Path, Path]] = []
    try:
        if not (_owned_directory(directory.parent) and _owned_directory(directory, exact_mode=0o700)):
            return moves
        for suffix in ("log", "log.1"):
            source = directory / f"{machine_id}.{suffix}"
            try:
                info = source.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise Unavailable(f"the provisioning log {source} is not a regular file of this user")
            moves.append((source, deleted / f"{machine_id}-{stamp}.{suffix}"))
        # Judged also with no log to move: an unsafe deleted/ is never passed over.
        made = _owned_directory(deleted, exact_mode=0o700)
        for _source, destination in moves:
            if made and os.path.lexists(destination):
                raise Unavailable(f"{destination} exists; a kept log is never replaced")
        if not move or not moves:
            return moves
        if not made:
            with contextlib.suppress(FileExistsError):
                os.mkdir(deleted, 0o700)
            if not _owned_directory(deleted, exact_mode=0o700):
                raise Unavailable(f"{deleted} disappeared")
        for source, destination in moves:
            try:
                # A link, never a rename: it fails where a name is taken.
                os.link(source, destination, follow_symlinks=False)
            except FileExistsError as exc:
                raise Unavailable(f"{destination} exists; a kept log is never replaced") from exc
            # The new name is on disk before the old one goes.
            _fsync_directory(deleted)
            os.unlink(source)
        _fsync_directory(directory)
    except OSError as exc:
        where = f" ({exc.filename})" if exc.filename else ""
        raise Unavailable(f"cannot keep the provisioning logs of {machine_id}: {exc.strerror}{where}") from exc
    return moves


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _value in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("a key is repeated")
    return dict(pairs)


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def receipt_problem(document: Any, machine_id: str) -> str:
    """Why a parsed receipt cannot be read, or "" when it holds."""
    if not isinstance(document, dict) or set(document) != RECEIPT_KEYS:
        return "the receipt does not have the receipt fields"
    if document["schema"] != RECEIPT_SCHEMA or not _integer(document["schema"]):
        return "the receipt has another schema"
    if document["machine"] != machine_id:
        return "the receipt names another Machine"
    state, steps = document["state"], document["steps"]
    if (not isinstance(document["record_sha256"], str)
            or DIGEST_RE.fullmatch(document["record_sha256"]) is None
            or state not in RECEIPT_STATES
            or not isinstance(document["started_at"], str) or TIME_RE.fullmatch(document["started_at"]) is None
            or (document["ended_at"] is not None if state == "running"
                else not isinstance(document["ended_at"], str)
                or TIME_RE.fullmatch(document["ended_at"]) is None)
            or not isinstance(document["reason"], str) or len(document["reason"]) > 1000
            or not _integer(document["from_step"])
            or not isinstance(steps, list) or not steps):
        return "the receipt has an invalid field"
    for step in steps:
        if (not isinstance(step, dict) or set(step) != RECEIPT_STEP_KEYS
                or not isinstance(step["id"], str) or not isinstance(step["label"], str)
                or step["result"] not in STEP_RESULTS
                or not (step["exit"] is None or _integer(step["exit"]))):
            return "the receipt has an invalid step"
        if step["result"] == "ok" and step["exit"] != 0:
            return "a step reads ok without exit status 0"
        if step["result"] in ("pending", "running") and step["exit"] is not None:
            return "a step that has not ended has an exit status"
        if step["result"] == "failed" and step["exit"] == 0:
            return "a failed step has exit status 0"
        if step["result"] == ASSERTED and step["exit"] is not None:
            return "an asserted step has an exit status"
    results = [step["result"] for step in steps]
    asserted = next((index for index, result in enumerate(results) if result != ASSERTED), len(results))
    if ASSERTED in results[asserted:]:
        return "an asserted step follows an observed one"
    if asserted and (state != "verified" or asserted == len(results)):
        return f"a {state} receipt holds asserted steps"
    unfinished = next((index for index, result in enumerate(results) if result not in ("ok", ASSERTED)), None)
    if state in ("finished", "verified"):
        return "" if unfinished is None else f"a {state} receipt has a step that did not end with 0"
    if (unfinished is None or results[unfinished] not in UNFINISHED_RESULT[state]
            or any(result != "pending" for result in results[unfinished + 1:])):
        return f"the steps of a {state} receipt are out of order"
    if not 1 <= document["from_step"] <= unfinished + 1:
        return "the receipt resumed after a step that had not ended with 0"
    return ""


def read_receipt(machine_id: str, *, state_home: Path | None = None) -> tuple[dict[str, Any] | None, str]:
    """The receipt and "", (None, "missing") or (None, why it is unreadable)."""
    try:
        directory = receipt_directory(state_home)
        if not (_owned_directory(directory.parent) and _owned_directory(directory, exact_mode=0o700)):
            return None, "missing"
        path = directory / f"{machine_id}.json"
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None, "missing"
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > RECEIPT_LIMIT):
            return None, "the receipt is not a private regular file of this user"
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as stream:
            data = stream.read(RECEIPT_LIMIT + 1)
        document = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except (HyperlabError, OSError, UnicodeDecodeError, ValueError) as exc:
        return None, f"the receipt cannot be read ({exc})"
    problem = receipt_problem(document, machine_id)
    return (None, problem) if problem else (document, "")


def provisioning_running(machine_id: str, *, state_home: Path | None = None) -> bool | None:
    """Whether a provisioner holds this Machine's lock now; None if unknown."""
    try:
        directory = receipt_directory(state_home)
        if not (_owned_directory(directory.parent.parent) and _owned_directory(directory.parent)
                and _owned_directory(directory, exact_mode=0o700)):
            return False
        path = directory / f"{machine_id}.lock"
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except (HyperlabError, OSError):
        return None
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            return None
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    except OSError:
        return None
    finally:
        os.close(descriptor)


def verification_checks(record: dict[str, Any]) -> dict[str, str]:
    checks = {"domain": "Domain matches spec", "inventory": "Publish strict inventory",
              "ssh": "SSH with the pinned key", "agent": "Guest execution disabled"}
    server = record["presentation"]["workspace_profile"] == SERVER_WORKSPACE
    checks["sudo"] = "Server account sudo policy" if server else "Passwordless sudo closed"
    if not server and looking_glass_proof(record):
        checks["capture"] = "Looking Glass capture"
    return checks


@contextlib.contextmanager
def verification_lock(machine_id: str) -> Iterator[Path]:
    """Use the provisioner's per-Machine lock, including its private directory policy."""
    directory = receipt_directory()
    for path in (directory.parent.parent, directory.parent, directory):
        path.mkdir(mode=0o700, exist_ok=True)
        if not _owned_directory(path, exact_mode=0o700 if path == directory else None):
            raise Unavailable("the provisioning directory disappeared")
    lock = directory / f"{machine_id}.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise Unavailable("unsafe provisioning lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Unavailable("another provisioning or verification is running") from exc
        # The lock is the file at this path. `machine forget` removes it
        # while it holds it, so the file taken here may be one that no
        # provisioning, verification or reader can find any more.
        try:
            there = os.lstat(lock)
        except FileNotFoundError:
            there = None
        if there is None or (there.st_dev, there.st_ino) != (info.st_dev, info.st_ino):
            raise Unavailable(f"the provisioning lock of {machine_id} was removed or replaced "
                              "while it was taken; nothing was changed, run the command again")
        yield directory / f"{machine_id}.json"
    finally:
        os.close(fd)


def check_existing_provisioning(record: dict[str, Any], digest: str, probes: dict[str, Callable[[], object]],
                                timestamp: Callable[[], str], *, asserted: bool = False) -> dict[str, Any]:
    """Observe the checks in order. Keep later checks pending after the first refusal.

    With `asserted`, a verification in which every check passed also records
    the run's earlier steps as asserted by the operator; a failed check
    records no assertion."""
    steps = [{"id": key, "label": label, "result": "pending", "exit": None}
             for key, label in verification_checks(record).items()]
    started = timestamp()
    reason = ""
    for step in steps:
        try:
            probes[step["id"]]()
        except PROBE_ERRORS as exc:
            reason = str(exc) or step["label"]
            step.update(result="failed", exit=1)
            break
        step.update(result="ok", exit=0)
    earlier = earlier_step_ids(record)
    if asserted and not reason and earlier:
        steps = [{"id": step, "label": STEP_LABELS[step], "result": ASSERTED, "exit": None}
                 for step in earlier] + steps
    return {"schema": RECEIPT_SCHEMA, "machine": record["id"], "record_sha256": digest,
            "state": "verification-failed" if reason else "verified", "started_at": started,
            "ended_at": timestamp(), "from_step": 1, "reason": reason[:1000], "steps": steps}


def write_verification(path: Path, receipt: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(receipt, stream)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)


def provisioning_status(record: dict[str, Any], *, record_sha256: str, state_home: Path | None = None,
                        repo_root: Path | str | None = None) -> dict[str, Any]:
    """Report the run or verification for this record. Unreadable evidence reads unknown."""
    machine_id = record["id"]
    expected = step_ids(record)
    try:
        log: Path | None = receipt_directory(state_home) / f"{machine_id}.log"
        if not stat.S_ISREG(log.lstat().st_mode):
            log = None
    except (HyperlabError, OSError):
        log = None
    verify_command = f"hyperlabctl machine verify-existing {machine_id} --asserted-earlier-steps"
    provision_command = f"{PROVISIONER} {machine_id}"
    status: dict[str, Any] = {
        "status": "unknown", "receipt": "missing", "record_sha256": record_sha256,
        "step": None, "steps": len(expected) if expected else None, "label": None,
        "step_ids": expected, "running": False, "text": "Provisioning unknown",
        "resume": provision_command if expected else None,
        "log": str(log) if log is not None else None, "reason": "",
        # What Verify observes, so the shell can say it before it runs.
        "checks": list(verification_checks(record).values()) if expected else None,
        "asserted": False, "next": None,
    }
    if expected is None:
        status.update(receipt="unreadable", reason="this Template has no reviewed provisioning")
        return status
    receipt, problem = read_receipt(machine_id, state_home=state_home)
    if receipt is None:
        if problem == "missing":
            status.update(resume=verify_command, text="Not verified yet")
        status.update(receipt="missing" if problem == "missing" else "unreadable",
                      reason=("no provisioning receipt: provisioned before receipts existed, "
                              "or never provisioned") if problem == "missing" else problem)
        return status
    if receipt["record_sha256"] != record_sha256:
        status.update(receipt="stale", reason="the receipt belongs to another Machine record of this name")
        return status
    verification = receipt["state"] in ("verified", "verification-failed")
    asserted = any(step["result"] == ASSERTED for step in receipt["steps"])
    if verification:
        checks = verification_checks(record)
        expected = ((earlier_step_ids(record) or []) if asserted else []) + list(checks)
        status.update(step_ids=expected, steps=len(expected))
    if [step["id"] for step in receipt["steps"]] != expected:
        status.update(receipt="stale", reason="the receipt's steps are not the ones this Machine calls for")
        return status
    if receipt["state"] == "verified":
        status.update(status="verified", receipt="verified", resume=None, asserted=asserted,
                      text="Verified · set up by hand" if asserted
                      else f"Provisioning verified {receipt['ended_at'][:10]}")
        return status
    if receipt["state"] == "finished":
        status.update(status="finished", receipt="finished", text="Provisioned", resume=None)
        return status
    index = next(index for index, step in enumerate(receipt["steps"]) if step["result"] != "ok")
    step = receipt["steps"][index]
    label = checks[step["id"]] if verification else step["label"]
    state = receipt["state"]
    reason = receipt["reason"]
    if state == "running":
        running = provisioning_running(machine_id, state_home=state_home)
        if running is None:
            status.update(receipt="unreadable", reason="the provisioning lock cannot be read")
            return status
        if running:
            status.update(status="incomplete", receipt="running", running=True, step=index + 1,
                          label=step["label"], resume=None,
                          text=f"Provisioning incomplete: step {index + 1} of {len(expected)} "
                               f"({step['label']}), running now")
            return status
        state, reason = "interrupted", "the run ended without recording how (killed, or the host stopped)"
    status.update(status="incomplete", receipt=state, step=index + 1, label=label, reason=reason,
                  resume=(verify_command if verification else provision_command
                          + (f" --from {index + 1}" if index else "")),
                  text=f"Provisioning incomplete: step {index + 1} of {len(expected)} ({label})")
    if state == "verification-failed" and reason == ACCESS_OPEN and step["id"] in OPEN_ACCESS_CHECKS:
        status.update(next="close-access", resume=f"hyperlabctl machine close-access {machine_id}")
    return status


def without_domain(reading: dict[str, Any]) -> dict[str, Any]:
    """The same reading for a Machine libvirt does not list. A receipt
    describes the domain its run left, or the one a verification looked at;
    without that domain nothing is provisioned, and there is nothing to
    verify or to close either. A run in progress or stopped half way, and
    evidence that cannot be read, keep their words."""
    if reading["receipt"] in ("finished", "verified", "verification-failed"):
        return dict(reading, text="Not created: its domain is gone", resume=None, next=None)
    if reading["receipt"] == "missing":
        return dict(reading, text="Not created", resume=None)
    return reading


# ---------------------------------------------------------- the last step

# Streams in which the Looking Glass sender has started a capture: it got
# past the screen-cast portal's source selection.
CAPTURED_STREAMS = ("starting", "streaming")
VERIFY_DEADLINE = 300.0
VERIFY_POLL = 3.0


def validate_pinned_ssh(hostvars: dict[str, Any], argv: list[str]) -> None:
    """Require the resolved target and options published by vm-guest-inventory.yml."""
    try:
        host = str(ipaddress.IPv4Address(str(hostvars["ansible_host"])))
    except (KeyError, ValueError) as exc:
        raise Unavailable("SSH inventory lacks the managed address") from exc
    user = hostvars.get("ansible_user")
    if not isinstance(user, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", user):
        raise Unavailable("SSH inventory lacks the Machine account")
    key_dir = Path.home() / ".ssh"
    expected = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                "-o", f"UserKnownHostsFile={key_dir / 'hyperlab_known_hosts'}", "-o", "IdentitiesOnly=yes",
                "-i", str(key_dir / "hyperlab_ed25519"), f"{user}@{host}"]
    if argv != expected:
        raise Unavailable("SSH inventory differs from the managed identity or host-key settings")


def sudo_verdict(returncode: int, stderr: str) -> str:
    """`sudo -n true` in the guest: "refused" only when sudo itself asked
    for a password; "passwordless" when it ran; anything else is unproven."""
    if returncode == 0:
        return "passwordless"
    if returncode == 1 and "a password is required" in stderr.lower():
        return "refused"
    return "unverified"


def capture_reached(report: Any) -> bool:
    """A `looking-glass health` report whose sender has started a capture."""
    return (isinstance(report, dict) and report.get("agent") == "yes"
            and report.get("capture_started") is True
            and report.get("sender") == "running" and report.get("stream") in CAPTURED_STREAMS)


# Kept equal to guest_access_close_agent_rpcs by the provisioner contract.
CLOSE_ACCESS_RPCS = frozenset({
    "guest-sync-delimited", "guest-sync", "guest-ping", "guest-info",
    "guest-get-host-name", "guest-network-get-interfaces", "guest-shutdown",
    "guest-file-open", "guest-file-read", "guest-file-close",
})


def _agent_commands(stdout: str) -> dict[str, bool] | None:
    """The calls a `guest-info` answer lists, or None when it is malformed."""
    try:
        document = json.loads(stdout, object_pairs_hook=_unique_object)
    except ValueError:
        return None
    answer = document.get("return") if isinstance(document, dict) else None
    supported = answer.get("supported_commands") if isinstance(answer, dict) else None
    if not isinstance(supported, list):
        return None
    commands: dict[str, bool] = {}
    for entry in supported:
        if not isinstance(entry, dict):
            return None
        name = entry.get("name")
        enabled = entry.get("enabled")
        if not isinstance(name, str) or not name or name in commands or not isinstance(enabled, bool):
            return None
        commands[name] = enabled
    return commands


def agent_matches_close_access(stdout: str) -> bool:
    """Require the reviewed enabled calls and an explicitly disabled guest-exec."""
    commands = _agent_commands(stdout)
    if commands is None:
        return False
    enabled_calls = {name for name, enabled in commands.items() if enabled}
    return commands.get("guest-exec") is False and enabled_calls == CLOSE_ACCESS_RPCS


def agent_exec_enabled(stdout: str) -> bool:
    """A well-formed `guest-info` that lists guest-exec as enabled: an agent
    close-access never restricted. Any other mismatch is not explained."""
    commands = _agent_commands(stdout)
    return commands is not None and commands.get("guest-exec") is True


def verify_provisioning(record: dict[str, Any], *, sudo_probe: Callable[[], tuple[int, str]],
                        restart_capture: Callable[[], Any], health: Callable[[], Any],
                        say: Callable[[str], None], sleep: Callable[[float], None],
                        clock: Callable[[], float], deadline: float = VERIFY_DEADLINE,
                        poll: float = VERIFY_POLL) -> dict[str, Any]:
    """The final step of a workstation's provisioning; `ok` only when every
    proof held. The probes are injected; nothing here reaches a guest."""
    machine_id = record["id"]
    ids = step_ids(record)
    if ids is None or "verify" not in ids:
        raise ContractError(f"{machine_id} has no verification step: a server keeps passwordless sudo")
    report: dict[str, Any] = {"machine": machine_id, "sudo": "unverified",
                              "looking_glass": "not-required", "stream": None, "ok": False, "reason": ""}
    try:
        returncode, stderr = sudo_probe()
    except PROBE_ERRORS as exc:
        report["reason"] = f"sudo -n true could not be run in the guest: {exc}"
        return report
    report["sudo"] = sudo_verdict(returncode, stderr)
    if report["sudo"] == "passwordless":
        report["reason"] = "sudo -n true succeeded in the guest: passwordless sudo is still open"
        return report
    if report["sudo"] != "refused":
        report["reason"] = (f"sudo -n true ended with {returncode} without asking for a password: "
                            f"{stderr.strip()[-200:]}")
        return report
    say("sudo asks for the password: passwordless sudo has ended.")
    if looking_glass_proof(record):
        report["looking_glass"] = "unproven"
        end = clock() + deadline
        restarted = False
        said = ""
        while True:
            try:
                if not restarted:
                    restart_capture()
                    restarted = True
                    say("Capture restarted; waiting for the sender to reach Capture Start.")
                observed = health()
                if capture_reached(observed):
                    report.update(looking_glass="captured", stream=observed["stream"])
                    break
                detail = (f"agent {observed.get('agent')}, sender {observed.get('sender')}, "
                          f"stream {observed.get('stream')}") if isinstance(observed, dict) else "no report"
                report["stream"] = observed.get("stream") if isinstance(observed, dict) else None
            except PROBE_ERRORS as exc:
                detail = str(exc)
            if detail != said:
                say(f"Not yet: {detail}. Open Looking Glass for {machine_id} "
                    f"(hyperlabctl open looking-glass {machine_id}) and log in if asked.")
                said = detail
            if clock() >= end:
                report["reason"] = (f"the Looking Glass sender did not reach Capture Start within "
                                    f"{int(deadline)} s ({detail})")
                return report
            sleep(poll)
        say(f"The Looking Glass sender reached capture (stream {report['stream']}).")
    report["ok"] = True
    return report
