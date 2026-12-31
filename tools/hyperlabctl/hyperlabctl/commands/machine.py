"""C10 product Machine catalogue, registry and derived adapter surface."""

from __future__ import annotations

import datetime
import getpass
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import document as doc
from ..composer import generated_root, remove_spec
from ..errors import ContractError, HyperlabError, Unavailable
from ..inventory import bridge_networks, domain_names
from ..machine_factory import (
    image_os_label,
    materialize_machine,
    project_vm_spec,
    read_generated_spec,
    template_catalog,
    write_projected_vm_spec,
)
from ..machine_provision import (
    ACCESS_OPEN,
    PROVISIONER,
    SERVER_WORKSPACE,
    agent_exec_enabled,
    agent_matches_close_access,
    capture_reached,
    check_existing_provisioning,
    close_access_step,
    creation_plan,
    keep_deleted_logs,
    provision_steps,
    provisioning_running,
    provisioning_status,
    read_receipt,
    same_document,
    sudo_verdict,
    validate_pinned_ssh,
    verification_lock,
    verify_provisioning,
    without_domain,
    write_verification,
)
from ..machine_registry import (
    PublishedRecord,
    _machine_path,
    _registry_directory,
    interruption,
    list_machines,
    publish_machine,
    read_machine,
    record_sha256,
    registry_lock,
    require_machine_absent,
    withdraw_machine,
    withdraw_published,
)
from ..render import DomainSpheres, machine_cards
from .base import Command


# How long forget waits for one libvirt domain list, in seconds: what the
# command runner gives a virsh call by default.
FORGET_VIRSH_TIMEOUT = 15


def _identify(
    path: Path,
) -> tuple[int, int, str]:
    """Device, inode and SHA-256 of one regular file, never through a link."""

    descriptor = os.open(
        path,
        os.O_RDONLY
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
        | os.O_CLOEXEC,
    )

    try:
        info = os.fstat(
            descriptor
        )

        if not stat.S_ISREG(info.st_mode):
            raise ContractError(
                f"{path.name} is not a regular file"
            )

        digest = hashlib.sha256()

        while chunk := os.read(
            descriptor,
            65536,
        ):
            digest.update(
                chunk
            )
    finally:
        os.close(
            descriptor
        )

    return info.st_dev, info.st_ino, digest.hexdigest()


def _remove_staged_spec(
    path: Path,
    staged: tuple[int, int, str],
) -> str | None:
    """Remove the spec a staged creation wrote; say why it stays, if it does."""

    try:
        # Only the file this creation wrote, with its bytes: anything else
        # stays.
        if _identify(
            path
        ) != staged:
            return "it changed after it was written"

        os.unlink(
            path
        )
    except FileNotFoundError:
        return None
    except (OSError, ContractError) as exc:
        return str(
            exc
        )

    return None


def _own_file(
    path: Path,
    what: str,
) -> bool:
    """True for a regular file of this user, False when nothing is there.

    Anything else at that path, a link included, is a refusal: `forget`
    removes only what the platform wrote for the Machine.
    """

    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise Unavailable(
            f"cannot inspect the {what} {path}: {exc.strerror}"
        ) from exc

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
    ):
        raise ContractError(
            f"the {what} {path} is not a regular file of this user"
        )

    return True


def _domain_names_now(
    ctx,
) -> list[str]:
    """The libvirt domain list as it is at this moment.

    `ctx.virsh` answers a repeated call from the first one's result, so a
    second look through `domain_names()` in the same process would only
    read the first again.
    """

    result = ctx.virsh_uncached(
        "list",
        "--all",
        "--name",
        timeout=FORGET_VIRSH_TIMEOUT,
    )

    if result.rc == 127:
        raise Unavailable(
            "virsh is not installed on this host"
        )

    if not result.ok:
        raise Unavailable(
            f"virsh could not list domains: {result.stderr.strip()}"
        )

    return result.lines()


def _forget_stopped(
    name: str,
    reason: str,
    present: list[Path],
    record: Path,
    logs: list[tuple[Path, Path]],
    lock: Path,
) -> str:
    """What a forget that stopped half way removed, moved and kept, and how
    to finish.

    Read from the directories themselves, not from what the steps reported:
    a removal that was made and then could not be synced is still made. A
    log is moved when it is gone from where it was and its kept name is
    there; one that is still where it was is kept, whatever became of the
    other name.
    """

    removed = [
        str(path)
        for path in present
        if not os.path.lexists(path)
    ]
    kept = [
        str(path)
        for path in present
        if os.path.lexists(path)
    ]
    moved = []

    for source, destination in logs:
        if os.path.lexists(source):
            kept.append(
                str(source)
            )
        elif os.path.lexists(destination):
            moved.append(
                f"{source} to {destination}"
            )
        else:
            removed.append(
                str(source)
            )

    # Taken by this command, so it was there: it is the last to go.
    (kept if os.path.lexists(lock) else removed).append(
        str(lock)
    )

    said = (
        f"forgetting {name} stopped ({reason}); "
        f"removed: {', '.join(removed) or 'nothing'}; "
        + (
            f"moved: {', '.join(moved)}; "
            if moved
            else ""
        )
        + f"kept: {', '.join(kept) or 'nothing'}"
    )

    if os.path.lexists(record):
        # The record is what the command finds the Machine by.
        return (
            f"{said}; to finish, run "
            f"hyperlabctl machine forget {name} --confirm {name}"
        )

    if kept:
        return (
            f"{said}; the record of {name} is gone, so move or remove "
            "what is kept by hand"
        )

    return said


def _undo_creation(
    root: Path,
    spec: str | None,
    staged: tuple[int, int, str] | None,
    published: PublishedRecord | None,
) -> list[str]:
    """Undo what one creation wrote, record first; name what stays.

    The caller holds the registry lock. The spec goes only once the record
    it projects is durably withdrawn, so a spec may outlive its record but
    a record never outlives its spec.
    """

    left = []

    if published is not None:
        reason = withdraw_published(
            published
        )

        if reason is not None:
            left.append(
                reason
            )

    if spec is None:
        return left

    if left:
        left.append(
            f"generated spec {spec} is kept, since the record's "
            "withdrawal did not complete"
        )
    elif staged is None:
        left.append(
            f"generated spec {spec} is kept: it could not be identified"
        )
    else:
        reason = _remove_staged_spec(
            root / spec,
            staged,
        )

        if reason is not None:
            left.append(
                f"generated spec {spec} is kept: {reason}"
            )

    return left


def _repo_root(ctx) -> Path:
    value = ctx.config.repo_root

    if value is None:
        raise Unavailable(
            "no HyperLab checkout is available"
        )

    return Path(value).resolve()


def _guest_agent_call(name: str, command: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["virsh", "-c", "qemu:///system", "qemu-agent-command", name,
                           json.dumps(command, separators=(",", ":"))],
                          capture_output=True, text=True, timeout=15, check=False)


def _guest_sudo_probe(ssh: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([*ssh[:-1], "-T", ssh[-1], "env", "LC_ALL=C", "sudo", "-n", "true"],
                          capture_output=True, text=True, timeout=30, check=False)


def _created_at() -> str:
    return (
        datetime.datetime.now(
            datetime.timezone.utc
        )
        .isoformat(
            timespec="seconds"
        )
        .replace(
            "+00:00",
            "Z",
        )
    )


def machine_provisioning(
    record: dict[str, Any],
    *,
    state_home: Path | None = None,
    repo_root: Path | str | None = None,
) -> dict[str, Any]:
    """The provisioning receipt's verdict on one record; never "finished"
    when the record's own digest cannot be read."""
    try:
        digest = record_sha256(
            record["id"],
            state_home=state_home,
        )
    except HyperlabError as exc:
        return {
            "status": "unknown", "receipt": "unreadable", "record_sha256": None,
            "step": None, "steps": None, "label": None, "step_ids": None,
            "running": False, "text": "Provisioning unknown", "resume": None,
            "log": None, "reason": f"the Machine record cannot be read again: {exc}",
            "checks": None, "asserted": False, "next": None,
        }

    return provisioning_status(
        record,
        record_sha256=digest,
        state_home=state_home,
        repo_root=(
            Path(repo_root).resolve()
            if repo_root is not None
            else None
        ),
    )


def _intent_row(
    record: dict[str, Any],
    state: str,
) -> dict[str, Any]:
    resources = record["resources"]

    if state == "runtime-unavailable":
        gpu_text = "Runtime unavailable"
    elif state == "configuration-drift":
        gpu_text = "Runtime configuration drift"
    else:
        gpu_text = "Runtime not created"

    return {
        "name": record["id"],
        "display_name": record["display_name"],
        "state": state,
        # A persistent Machine request is not observed provenance.
        "provenance": "unclassified",
        "gpu": gpu_text,
        "gpu_relation": "unknown",
        "memory_mb": resources["memory_mb"],
        "vcpus": resources["vcpus"],
        # Runtime network attachment is unknown until libvirt says otherwise.
        "network": None,
        "networks": None,
        "managed": None,
        "product_managed": True,
        "vfio": None,
        "lifecycle": record["lifecycle"],
        "device_capability": record["device_capability"],
        "network_profile": record["network_profile"],
        "gpu_handoff_profile": record["gpu_handoff_profile"],
        "template": dict(record["template"]),
        "image": dict(record["image"]),
        "blocked": None,
        "runtime_present": False,
        "runtime_drift": False,
    }


def _runtime_metadata_matches(
    runtime: dict[str, Any],
    record: dict[str, Any],
) -> bool:
    return (
        runtime.get("managed") is True
        and runtime.get("product_managed") is True
        and runtime.get("image")
        == record["image"]["id"]
        and runtime.get("image_sha256")
        == record["image"]["sha256"]
        and runtime.get("lifecycle")
        == record["lifecycle"]
        and runtime.get("device_profile")
        == record["device_capability"]
        and runtime.get("gpu_handoff_profile")
        == record["gpu_handoff_profile"]
        and (
            (
                runtime.get("gpu_policy_state")
                == "verified"
                and runtime.get("gpu_trust_profile")
                == record["gpu_handoff_profile"]
            )
            if record["device_capability"] == "vfio"
            else runtime.get("gpu_policy_state")
            == "not-required"
        )
    )


def _runtime_matches_machine(runtime: dict[str, Any], record: dict[str, Any]) -> bool:
    return (runtime.get("trust_profile") == record["network_profile"]
            and _runtime_metadata_matches(runtime, record))


def _projection_status(repo_root: Path | str | None, record: dict[str, Any]) -> str:
    """Check the same projection the provisioner requires before offering its command."""
    if repo_root is None:
        return "unavailable"
    try:
        expected = project_vm_spec(repo_root, record)
        stored = read_generated_spec(repo_root, record["id"])
    except (HyperlabError, OSError):
        return "unavailable"
    if stored is None:
        return "missing"
    return "matching" if same_document(stored, expected) else "conflicting"


def build_product_inventory(
    ctx,
    *,
    state_home: Path | None = None,
) -> dict[str, Any]:
    """Merge persistent product intent with matching observed runtime only.

    Product membership comes exclusively from the C10 Machine registry.
    Libvirt domains that have no Machine record are deliberately invisible
    here and remain available through Diagnostics/raw inventory.
    """

    records = list_machines(
        state_home=state_home,
    )

    # First install is a valid, available and empty product inventory.
    # Do not touch libvirt just to discover that there are no product Machines.
    if not records:
        return {
            "text": "0/0",
            "class": "ok",
            "tooltip": "No product Machines created",
            "machines_available": True,
            "runtime_available": None,
            "machines": [],
        }

    document = doc.build(
        ctx,
        only={
            "domains",
            "gpu",
        },
    )

    runtime_available = isinstance(
        document.get("domains"),
        list,
    )

    runtime_by_name: dict[str, dict[str, Any]] = {}

    if runtime_available:
        runtime_by_name = {
            row["name"]: row
            for row in document["domains"]
        }

    repo_root = getattr(
        getattr(ctx, "config", None),
        "repo_root",
        None,
    )

    rows = []

    for record in records:
        machine_id = record["id"]

        if not runtime_available:
            row = _intent_row(
                record,
                "runtime-unavailable",
            )

        else:
            runtime = runtime_by_name.get(
                machine_id
            )

            if runtime is None:
                row = _intent_row(
                    record,
                    "not-created",
                )
                # The record supplies the projected spec's network. Only a
                # successful listing proves there is no runtime to observe.
                row["projection"] = _projection_status(repo_root, record)
                network = record["network_profile"]
                row.update(network=network, networks=[network], network_source="declared")

            elif not _runtime_matches_machine(
                runtime,
                record,
            ):
                row = _intent_row(
                    record,
                    "configuration-drift",
                )

                row.update(
                    {
                        "runtime_present": True,
                        "runtime_drift": True,
                        "observed_state": runtime.get(
                            "state"
                        ),
                        "observed_managed": runtime.get(
                            "managed"
                        ),
                    }
                )

                # The attachments libvirt reports are facts even when they are
                # not the recorded ones. Publish them for an otherwise matching
                # record, all of them or none; the row stays drifted and
                # unclassified.
                attached = runtime.get("attached_networks", runtime.get("networks"))
                if (isinstance(attached, list) and attached
                        and all(isinstance(name, str) and name for name in attached)
                        and _runtime_metadata_matches(runtime, record)):
                    row["networks"] = list(attached)
                    row["network"] = attached[0]

            else:
                row = machine_cards(
                    {
                        "domains": [runtime],
                        "gpu": document.get("gpu") or {},
                    }
                )[0]

                row.update(
                    {
                        "display_name": record[
                            "display_name"
                        ],
                        "product_managed": True,
                        "device_capability": record[
                            "device_capability"
                        ],
                        "network_profile": record[
                            "network_profile"
                        ],
                        "gpu_handoff_profile": record[
                            "gpu_handoff_profile"
                        ],
                        "template": dict(
                            record["template"]
                        ),
                        "image": dict(
                            record["image"]
                        ),
                        "runtime_present": True,
                        "runtime_drift": False,
                    }
                )

        # Whether the provisioner finished this record's steps: a Machine
        # cut off half way is never presented as ready.
        row["provisioning"] = machine_provisioning(
            record,
            state_home=state_home,
            repo_root=repo_root,
        )
        if row["state"] == "not-created":
            row["provisioning"] = without_domain(row["provisioning"])

        if (row.get("projection") == "matching" and row["provisioning"]["step_ids"]
                and not row["provisioning"]["running"]
                and provisioning_running(machine_id, state_home=state_home) is False):
            # A previous receipt can describe a domain that no longer exists.
            row["create_command"] = f"{PROVISIONER} {machine_id}"

        # The operating system comes from the Machine's checked-in image,
        # not from anything the guest reports.
        row["os"] = (
            image_os_label(
                repo_root,
                record["image"]["id"],
            )
            if repo_root is not None
            else None
        )

        rows.append(
            row
        )

    running = sum(
        row["state"] == "running"
        for row in rows
    )

    drift = any(
        row["runtime_drift"]
        for row in rows
    )

    degraded = (
        runtime_available is False
        or drift
    )

    tooltip = (
        f"{len(rows)} product Machine"
        + (
            ""
            if len(rows) == 1
            else "s"
        )
    )

    if runtime_available is False:
        tooltip += "; libvirt runtime unavailable"
    elif drift:
        tooltip += "; runtime configuration drift detected"

    return {
        "text": f"{running}/{len(rows)}",
        "class": "warn" if degraded else "ok",
        "tooltip": tooltip,
        "machines_available": True,
        "runtime_available": runtime_available,
        "machines": rows,
    }


# ---------------------------------------------------------------- counters
#
# Raw runtime counters for the shell's live layer: each running product
# Machine's total CPU time and, per network, the bytes every active domain's
# interfaces on it received and sent, managed or not, since a network's
# traffic is all of it. One read-only `virsh domstats` on the existing
# connection, plus the definitions that map each interface to its network;
# the shell computes rates between two samples, so this keeps no state.
# Whatever cannot be read is left out, never written as 0, and a network
# with no active interface is left out too: nothing was observed there.

_STATS_DOMAIN = re.compile(r"^Domain: '(.+)'$")
_STATS_FIELD = re.compile(r"^  ([a-z0-9_.]+)=(.*)$")
_STATS_COUNTER = re.compile(r"^[0-9]+$")


def _parse_domstats(text: str) -> dict[str, dict[str, str]] | None:
    """`Domain: 'name'` then `  field=value` lines; None on any surprise."""

    records: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None

    for line in text.splitlines():
        if not line.strip():
            continue

        domain = _STATS_DOMAIN.match(line)

        if domain is not None:
            if domain.group(1) in records:
                return None
            current = records[domain.group(1)] = {}
            continue

        field = _STATS_FIELD.match(line)

        if field is None or current is None or field.group(1) in current:
            return None

        current[field.group(1)] = field.group(2)

    for record in records.values():
        for key, value in record.items():
            if key in ("cpu.time", "net.count") or key.endswith((".rx.bytes", ".tx.bytes")):
                if _STATS_COUNTER.match(value) is None:
                    return None

    return records


def _interface_sources(ctx, name: str) -> dict[str, tuple[str, str] | None] | None:
    """Each interface's host device -> ("network", name) or ("bridge", name)
    from dumpxml, or None for an interface on neither; None when unreadable."""

    result = ctx.virsh("dumpxml", name)

    if not result.ok:
        return None

    try:
        root = ET.fromstring(result.stdout)
    except ET.ParseError:
        return None

    sources: dict[str, tuple[str, str] | None] = {}

    for interface in root.findall("./devices/interface"):
        target = interface.find("target")
        source = interface.find("source")

        if target is None or not target.get("dev"):
            continue

        if source is not None and source.get("network"):
            sources[target.get("dev")] = ("network", source.get("network"))
        elif source is not None and source.get("bridge"):
            sources[target.get("dev")] = ("bridge", source.get("bridge"))
        else:
            sources[target.get("dev")] = None

    return sources


def runtime_counters(
    ctx,
    machines: list[dict[str, Any]],
    *,
    clock: Callable[[], int] = time.monotonic_ns,
) -> dict[str, Any]:
    """Raw CPU counters of the running product Machines and interface
    counters of every active domain, per network."""

    running = {str(row["name"]): row for row in machines if row.get("state") == "running"}
    before = clock()
    result = ctx.virsh("domstats", "--raw", "--cpu-total", "--interface", "--list-active")
    after = clock()

    if not result.ok:
        return {"available": False}

    records = _parse_domstats(result.stdout)

    if records is None:
        return {"available": False}

    totals: dict[str, dict[str, Any]] = {}
    unknown: set[str] = set()
    loads: dict[str, dict[str, int]] = {}
    bridges: dict[str, str] | None = None
    # A domain whose interfaces cannot be placed may be on any network.
    everywhere = False

    for name, row in running.items():
        if name not in records:
            unknown.update(str(network) for network in row.get("networks") or [])

    for name, record in sorted(records.items()):
        row = running.get(name)
        declared = [str(network) for network in (row or {}).get("networks") or []]

        if row is not None:
            vcpus = row.get("vcpus")

            if ("cpu.time" in record and isinstance(vcpus, int) and not isinstance(vcpus, bool)
                    and vcpus > 0):
                loads[name] = {"cpu_time_ns": int(record["cpu.time"]), "vcpus": vcpus}

        # An interface that cannot be placed may carry a product Machine's
        # declared networks, or, for any other domain, any network at all.
        scope = set(declared) if row is not None and declared else None
        count = int(record["net.count"]) if "net.count" in record else None
        sources = None if count is None else _interface_sources(ctx, name) if count else {}
        unplaced = sources is None
        counted: list[tuple[str, str, int, int]] = []

        for index in range(count if sources is not None else 0):
            prefix = "net.%d." % index
            tap = record.get(prefix + "name") or ""

            if tap not in sources:
                unplaced = True
                break

            source = sources[tap]

            if source is None:
                # On no network and no bridge: no listed network's traffic.
                continue

            kind, value = source

            if kind == "bridge":
                if bridges is None:
                    bridges = bridge_networks(ctx)

                if bridges is None:
                    everywhere = True
                    break

                if value not in bridges:
                    # A bridge no libvirt network owns.
                    continue

                value = bridges[value]

            if prefix + "rx.bytes" not in record or prefix + "tx.bytes" not in record:
                unknown.add(value)
                continue

            counted.append((value, tap, int(record[prefix + "rx.bytes"]), int(record[prefix + "tx.bytes"])))

        if unplaced:
            if scope is None:
                everywhere = True
            else:
                unknown.update(scope)
            continue

        for value, tap, rx_bytes, tx_bytes in counted:
            entry = totals.setdefault(value, {"rx_bytes": 0, "tx_bytes": 0, "interfaces": []})
            entry["rx_bytes"] += rx_bytes
            entry["tx_bytes"] += tx_bytes
            entry["interfaces"].append("%s/%s" % (name, tap))

    return {
        "available": True,
        "sampled_ns": (before + after) // 2,
        "machines": loads,
        "networks": {} if everywhere else {
            network: dict(entry, interfaces=sorted(entry["interfaces"]))
            for network, entry in sorted(totals.items())
            if network not in unknown
        },
    }


class MachineCommand(Command):
    name = "machine"
    help = "manage C10 product Machines"
    order = 14

    def configure(self, parser):
        sub = parser.add_subparsers(
            dest="machine_action",
            required=True,
        )

        sub.add_parser(
            "templates",
            help="list reviewed product Templates",
        )

        sub.add_parser(
            "list",
            help="list persistent product Machines",
        )

        show = sub.add_parser(
            "show",
            help="show one persistent product Machine",
        )
        show.add_argument(
            "machine_id",
        )

        sub.add_parser(
            "inventory",
            help="product Machines merged with matching runtime observations",
        )

        create = sub.add_parser(
            "create",
            help="create persistent Machine intent from a reviewed Template",
        )

        create.add_argument(
            "template_id",
        )
        create.add_argument(
            "machine_id",
        )
        create.add_argument(
            "--display-name",
        )
        create.add_argument(
            "--purpose",
        )
        create.add_argument(
            "--owner",
        )
        create.add_argument(
            "--lifecycle",
            choices=(
                "permanent",
                "disposable",
            ),
        )
        create.add_argument(
            "--device-capability",
            choices=(
                "standard",
                "vfio",
            ),
        )
        create.add_argument(
            "--gpu-handoff-profile",
            choices=(
                "clean",
                "dev",
                "dirty",
                "lab",
            ),
        )
        create.add_argument(
            "--network-profile",
            choices=(
                "clean",
                "dev",
                "services",
                "dirty",
                "lab",
            ),
        )
        create.add_argument(
            "--resource-profile",
            choices=(
                "minimum",
                "balanced",
                "performance",
                "custom",
            ),
        )
        create.add_argument(
            "--memory-mb",
            type=int,
        )
        create.add_argument(
            "--vcpus",
            type=int,
        )
        create.add_argument(
            "--disk-gib",
            type=int,
        )
        create.add_argument(
            "--looking-glass-mode",
            choices=(
                "disabled",
                "windows",
                "linux-experimental",
            ),
        )
        create.add_argument(
            "--project",
            action="store_true",
            help=(
                "also write the projected spec, staged so that a refusal "
                "leaves neither record nor spec"
            ),
        )

        project = sub.add_parser(
            "project",
            help="write the derived legacy VM-spec adapter for one Machine",
        )
        project.add_argument(
            "machine_id",
        )

        withdraw = sub.add_parser(
            "withdraw",
            help=(
                "remove the Machine record with this digest, while no "
                "generated spec matches its projection and no libvirt "
                "domain has its name"
            ),
        )
        withdraw.add_argument(
            "machine_id",
        )
        withdraw.add_argument(
            "--record-sha256",
            required=True,
        )

        forget = sub.add_parser(
            "forget",
            help=(
                "once its domain is destroyed, remove what still names a "
                "Machine: its runtime inventory, generated spec, record "
                "and provisioning receipt; its provisioning logs are kept "
                "under provisioning/deleted/"
            ),
        )
        forget.add_argument(
            "machine_id",
        )
        forget.add_argument(
            "--confirm",
            metavar="NAME",
            help="the Machine's name again, exactly",
        )

        sub.add_parser(
            "create-plan",
            help="what the shell may offer when it creates a Machine (JSON)",
        )

        steps = sub.add_parser(
            "provision-steps",
            help="the reviewed provisioning commands for one projected Machine (JSON)",
        )
        steps.add_argument(
            "machine_id",
        )

        existing = sub.add_parser("verify-existing", help="Verify an existing Machine and record the checks")
        existing.add_argument("machine_id")
        existing.add_argument(
            "--asserted-earlier-steps", action="store_true",
            help="when every check passes, also record the earlier provisioning steps as done by hand",
        )

        close = sub.add_parser(
            "close-access",
            help="run the reviewed close-access step after a verification found the access open",
        )
        close.add_argument("machine_id")

        verify = sub.add_parser(
            "verify-provisioning",
            help=(
                "the last provisioning step: prove sudo asks for the password "
                "and, for VFIO Linux Looking Glass, that the sender reaches capture"
            ),
        )
        verify.add_argument(
            "machine_id",
        )

    def run(self, args, ctx):
        action = args.machine_action

        if action == "templates":
            return self._templates(
                args,
                ctx,
            )

        if action == "list":
            return self._list(
                args,
                ctx,
            )

        if action == "show":
            return self._show(
                args,
                ctx,
            )

        if action == "inventory":
            return self._inventory(
                args,
                ctx,
            )

        if action == "create":
            return self._create(
                args,
                ctx,
            )

        if action == "project":
            return self._project(
                args,
                ctx,
            )

        if action == "withdraw":
            return self._withdraw(
                args,
                ctx,
            )

        if action == "forget":
            return self._forget(
                args,
                ctx,
            )

        if action == "create-plan":
            return self._create_plan(
                ctx,
            )

        if action == "provision-steps":
            return self._provision_steps(
                args,
                ctx,
            )

        if action == "verify-existing":
            try:
                return self._verify_existing(args, ctx)
            except OSError as exc:
                raise Unavailable(f"cannot access verification state: {exc}") from exc

        if action == "close-access":
            try:
                return self._close_access(args, ctx)
            except OSError as exc:
                raise Unavailable(f"cannot access verification state: {exc}") from exc

        if action == "verify-provisioning":
            return self._verify_provisioning(
                args,
                ctx,
            )

        raise Unavailable(
            f"unsupported Machine action {action}"
        )

    def _templates(self, args, ctx):
        entries = template_catalog(
            _repo_root(
                ctx
            )
        )

        if args.json:
            print(
                json.dumps(
                    {
                        "templates": entries,
                    },
                    indent=2,
                )
            )
            return 0

        for entry in entries:
            state = (
                "ready"
                if entry["ready"]
                else "blocked"
            )

            print(
                "%-28s %-10s %s"
                % (
                    entry["id"],
                    entry["version"],
                    state,
                )
            )

        return 0

    def _list(self, args, ctx):
        records = list_machines()

        if args.json:
            print(
                json.dumps(
                    {
                        "machines": records,
                    },
                    indent=2,
                )
            )
            return 0

        spheres = DomainSpheres(ctx.config.repo_root, args.color, ctx.environ)
        identities = {}
        if args.color:
            try:
                identities = {row["name"]: row["provenance"]
                              for row in build_product_inventory(ctx)["machines"]}
            except HyperlabError:
                # Intent alone cannot confirm an observed trust identity.
                identities = {}
        for record in records:
            print(
                spheres.prefix(identities.get(record["id"])) + "%-28s %-11s %-8s %s"
                % (
                    record["id"],
                    record["lifecycle"],
                    record["device_capability"],
                    record["network_profile"],
                )
            )

        return 0

    def _show(self, args, ctx):
        record = read_machine(
            args.machine_id
        )

        print(
            json.dumps(
                {
                    **record,
                    "provisioning": machine_provisioning(
                        record,
                        repo_root=getattr(ctx.config, "repo_root", None),
                    ),
                },
                indent=2,
            )
        )

        return 0

    def _inventory(self, args, ctx):
        payload = build_product_inventory(
            ctx
        )

        if args.json:
            # Counters only where the runtime was read; they sit beside the
            # rows, never in them, so a row changes only when a fact does.
            payload["counters"] = (
                runtime_counters(ctx, payload["machines"])
                if payload.get("runtime_available") is not False
                else {"available": False}
            )
            print(
                json.dumps(
                    payload,
                    indent=2,
                )
            )
            return 0

        for row in payload["machines"]:
            print(
                "%-28s %-22s %-12s %-10s %s"
                % (
                    row["name"],
                    row["state"],
                    row["device_capability"],
                    row["network_profile"],
                    row["provisioning"]["text"],
                )
            )

        return 0

    def _create(self, args, ctx):
        kwargs: dict[str, Any] = {
            "template_id": args.template_id,
            "machine_id": args.machine_id,
            "owner": (
                args.owner
                if args.owner is not None
                else getpass.getuser()
            ),
            "created_at": _created_at(),
        }

        optional = {
            "display_name": args.display_name,
            "purpose": args.purpose,
            "lifecycle": args.lifecycle,
            "device_capability": args.device_capability,
            "gpu_handoff_profile": args.gpu_handoff_profile,
            "network_profile": args.network_profile,
            "resource_profile": args.resource_profile,
            "memory_mb": args.memory_mb,
            "vcpus": args.vcpus,
            "disk_gib": args.disk_gib,
            "looking_glass_mode": args.looking_glass_mode,
        }

        for key, value in optional.items():
            if value is not None:
                kwargs[key] = value

        root = _repo_root(
            ctx
        )

        record = materialize_machine(
            root,
            **kwargs,
        )

        spec = None
        staged = None
        # Filled before os.link, so that whatever is raised after it, a
        # cancellation included, the undo knows which record is this one.
        announced: list[PublishedRecord] = []

        with registry_lock(
            create=True,
        ):
            if args.project:
                # Staged: the spec is written first and the record, which is
                # the Machine's authority, is published last (ADR 0053).
                require_machine_absent(
                    record["id"]
                )

                spec = write_projected_vm_spec(
                    root,
                    record,
                )

            # Until the stored record is read back and its digest is the
            # one published, a failure undoes this creation: no refusal
            # leaves a record behind.
            try:
                if spec is not None:
                    staged = _identify(
                        root / spec
                    )

                published = publish_machine(
                    record,
                    announce=announced.append,
                )

                stored = read_machine(
                    args.machine_id
                )

                # Names this record, and no other, to withdraw.
                digest = record_sha256(
                    args.machine_id
                )

                if digest != published.sha256:
                    raise Unavailable(
                        f"the stored record of {record['id']} is not "
                        "the one this creation published"
                    )
            except BaseException as exc:
                left = _undo_creation(
                    root,
                    spec,
                    staged,
                    announced[0] if announced else None,
                )

                if left:
                    raise Unavailable(
                        f"{interruption(exc)}; cleanup incomplete: "
                        + "; ".join(left)
                    ) from exc

                if not isinstance(exc, Exception):
                    raise Unavailable(
                        f"{interruption(exc)}; nothing this creation "
                        "wrote was left behind"
                    ) from exc

                raise

        payload = {
            "record_path": str(
                published.path
            ),
            "machine": stored,
            "record_sha256": digest,
        }

        if spec is not None:
            payload["spec"] = spec

        if args.json:
            print(
                json.dumps(
                    payload,
                    indent=2,
                )
            )
        else:
            print(
                "created %s"
                % stored["id"]
                + (
                    ", projected to %s" % spec
                    if spec is not None
                    else ""
                )
            )

        return 0

    def _project(self, args, ctx):
        # A withdrawal never runs between reading the record and writing
        # its spec.
        with registry_lock():
            record = read_machine(
                args.machine_id
            )

            spec = write_projected_vm_spec(
                _repo_root(
                    ctx
                ),
                record,
            )

        payload = {
            "machine": record["id"],
            "spec": spec,
        }

        if args.json:
            print(
                json.dumps(
                    payload,
                    indent=2,
                )
            )
        else:
            print(
                spec
            )

        return 0

    def _withdraw(self, args, ctx):
        root = _repo_root(
            ctx
        )

        with registry_lock():
            record = read_machine(
                args.machine_id
            )

            # Only a spec that reads as one YAML mapping may be compared:
            # one that cannot be read proves nothing, and is a refusal.
            existing = read_generated_spec(
                root,
                record["id"],
            )

            # A spec this record projects to means the Machine went past
            # intent; one it does not is a stale file and stays.
            if existing is not None and existing == project_vm_spec(
                root,
                record,
            ):
                raise ContractError(
                    f"{record['id']} is projected; "
                    "only an unprojected record is withdrawn"
                )

            # The spec alone does not prove there is no domain: it can be
            # removed or edited by hand. A domain with this name keeps its
            # record, and an unreadable libvirt list keeps it too.
            if record["id"] in domain_names(
                ctx
            ):
                raise ContractError(
                    f"a libvirt domain named {record['id']} exists; "
                    "its record is not withdrawn"
                )

            withdraw_machine(
                args.machine_id,
                args.record_sha256,
            )

        print(
            json.dumps(
                {
                    "machine": record["id"],
                    "withdrawn": True,
                },
                indent=2,
            )
        )

        return 0

    def _forget(self, args, ctx):
        """Remove what still names a Machine whose domain is gone.

        The root-only image store cannot be seen from here, so this runs
        after `vm-destroy.yml` succeeded and refuses whatever says the
        Machine may be more than files of this user: a domain, a run in
        progress, a creation that stopped in its first step.

        The provisioning logs are not removed: they are kept under
        provisioning/deleted/ with the time of this command, and the
        Machine's lock is the last thing to go, while it is still held.
        """

        from .open import _runtime_inventory_path

        name = args.machine_id

        if args.confirm != name:
            raise ContractError(
                f"forget removes what names {name}; "
                f"repeat it with --confirm {name}"
            )

        root = _repo_root(
            ctx
        )

        with registry_lock():
            # Refuses an unknown Machine, and a name that is not one,
            # before any path is built from it.
            record = read_machine(
                name
            )

            # Names this record, and no other, to withdraw_machine().
            digest = record_sha256(
                name
            )

            record_path = _machine_path(
                _registry_directory(
                    create=False,
                ),
                name,
            )

            # A domain keeps everything that names it, and so does a
            # libvirt list that cannot be read.
            if name in _domain_names_now(
                ctx
            ):
                raise ContractError(
                    f"a libvirt domain named {name} exists; destroy it "
                    f"with vm-destroy.yml before forgetting {name}"
                )

            # Never waited for: a provisioning or a verification holds it
            # for as long as it runs.
            with verification_lock(
                name
            ) as receipt_path:
                receipt, problem = read_receipt(
                    name
                )

                # Only a missing receipt says nothing ran. One that cannot
                # be read may hide a creation that stopped in step 1.
                if receipt is None and problem != "missing":
                    raise ContractError(
                        f"{name} is kept: {problem} ({receipt_path})"
                    )

                # Read under the Machine's lock, "running" is a run that
                # died. Step 1 writes to the image store as root; cut off
                # there, the record and the spec are all that is left to
                # find those files with.
                if (
                    receipt is not None
                    and receipt["record_sha256"] == digest
                    and receipt["state"] in ("failed", "interrupted", "running")
                    and receipt["steps"][0]["result"] != "ok"
                ):
                    raise ContractError(
                        f"The creation of {name} stopped in step 1; the "
                        "image store may still hold part of it, so "
                        f"{name} is kept."
                    )

                inventory = _runtime_inventory_path(
                    name
                )

                # An empty or relative XDG_RUNTIME_DIR would name a file
                # of the working directory, which is nobody's inventory.
                if not inventory.is_absolute():
                    raise Unavailable(
                        "the runtime directory is not an absolute path: "
                        f"{inventory.parent}"
                    )

                spec = generated_root(
                    root
                ) / f"{name}.yml"

                present = [
                    path
                    for path, what in (
                        (inventory, "runtime inventory"),
                        (spec, "generated spec"),
                        (record_path, "Machine record"),
                        (receipt_path, "provisioning receipt"),
                    )
                    if _own_file(
                        path,
                        what,
                    )
                ]

                # As withdraw reads it: a spec or a generated directory
                # that cannot be read is a refusal, never "no spec".
                read_generated_spec(
                    root,
                    name,
                )

                # One time names both logs. Judged now, with nothing
                # moved: a log or a deleted/ that is not safe, or a kept
                # log of this very second, refuses before any removal.
                stamp = datetime.datetime.now(
                    datetime.timezone.utc
                ).strftime(
                    "%Y%m%dT%H%M%SZ"
                )
                logs = keep_deleted_logs(
                    name,
                    stamp,
                    move=False,
                )

                # The file verification_lock() holds, beside the receipt.
                lock = receipt_path.with_name(
                    f"{name}.lock"
                )

                done: list[dict[str, str]] = []

                def removed(path: Path) -> None:
                    done.append(
                        {
                            "removed": str(path),
                        }
                    )

                    if not args.json:
                        print(
                            f"removed {path}",
                            flush=True,
                        )

                # From here on something is removed. The record goes after
                # the files it is found by, and its receipt after it.
                try:
                    if _own_file(
                        inventory,
                        "runtime inventory",
                    ):
                        os.unlink(
                            inventory
                        )
                        removed(
                            inventory
                        )

                    if _own_file(
                        spec,
                        "generated spec",
                    ):
                        remove_spec(
                            root,
                            name,
                            name,
                        )
                        removed(
                            spec
                        )

                    # Withdraw's two checks, once more and now with the
                    # spec gone: a spec put back meanwhile, or a domain
                    # that appeared, keeps the record.
                    existing = read_generated_spec(
                        root,
                        name,
                    )

                    if existing is not None and existing == project_vm_spec(
                        root,
                        record,
                    ):
                        raise ContractError(
                            f"{name} is projected again; "
                            "its record is not withdrawn"
                        )

                    if name in _domain_names_now(
                        ctx
                    ):
                        raise ContractError(
                            f"a libvirt domain named {name} exists; "
                            "its record is not withdrawn"
                        )

                    withdraw_machine(
                        name,
                        digest,
                    )
                    removed(
                        record_path
                    )

                    if _own_file(
                        receipt_path,
                        "provisioning receipt",
                    ):
                        os.unlink(
                            receipt_path
                        )
                        removed(
                            receipt_path
                        )

                    # Nothing names the Machine now but its logs, which
                    # are kept, and the lock this command holds.
                    for source, destination in keep_deleted_logs(
                        name,
                        stamp,
                    ):
                        done.append(
                            {
                                "moved": str(source),
                                "to": str(destination),
                            }
                        )

                        if not args.json:
                            print(
                                f"moved {source} to {destination}",
                                flush=True,
                            )

                    # Last, and still held: until here a provisioning or
                    # a verification of this name finds it taken.
                    os.unlink(
                        lock
                    )
                    removed(
                        lock
                    )
                except (HyperlabError, OSError) as exc:
                    raise Unavailable(
                        _forget_stopped(
                            name,
                            str(exc),
                            present,
                            record_path,
                            logs,
                            lock,
                        )
                    ) from exc

        if args.json:
            print(
                json.dumps(
                    {
                        "machine": name,
                        "done": done,
                    },
                    indent=2,
                )
            )

        return 0

    def _create_plan(self, ctx):
        # Always JSON: the only consumer is the reviewed shell bridge.
        print(
            json.dumps(
                creation_plan(
                    _repo_root(ctx),
                    home=Path.home(),
                    cpu_count=os.cpu_count() or 0,
                ),
                indent=2,
            )
        )
        return 0

    def _provision_steps(self, args, ctx):
        runtime = os.environ.get(
            "XDG_RUNTIME_DIR",
            f"/run/user/{os.getuid()}",
        )
        print(
            json.dumps(
                provision_steps(
                    _repo_root(ctx),
                    args.machine_id,
                    home=Path.home(),
                    runtime_dir=Path(runtime),
                ),
                indent=2,
            )
        )
        return 0

    def _verify_existing(self, args, ctx):
        from . import looking_glass
        from .open import (
            _publish_runtime_inventory,
            _runtime_inventory_path,
            _ssh_argv,
            _validate_runtime_inventory,
            _wait_for_ssh_ready,
        )

        name = args.machine_id
        digest = record_sha256(name)  # Validates the name before constructing state paths.
        root = _repo_root(ctx)
        with verification_lock(name) as path:
            record = read_machine(name)
            reading = provisioning_status(record, record_sha256=digest)
            if reading["receipt"] not in ("missing", "verification-failed") or not reading["step_ids"]:
                raise ContractError("verification requires a missing receipt or a failed verification")

            def domain() -> None:
                spec = f"vm-specs/.generated/{name}.yml"
                if (os.path.lexists(root / "vm-specs" / f"{name}.yml")
                        or not same_document(read_generated_spec(root, name), project_vm_spec(root, record))):
                    raise ContractError("the generated spec is not the unique projection of this Machine")
                play = Path("playbooks/vm-validate.yml")
                if not (root / play).is_file() or (root / play).resolve() != root / play:
                    raise ContractError("the domain validation playbook is redirected")
                result = subprocess.run(["/usr/bin/ansible-playbook", str(play), "-K", "-e", f"guest_spec={spec}",
                                         "-e", "guest_require_strict_xml=true"],
                                        cwd=root, stdout=sys.stderr, check=False)
                if result.returncode != 0:
                    raise Unavailable(
                        f"domain validation could not confirm the spec (vm-validate.yml exit {result.returncode}). "
                        "See the playbook output."
                    )

            def inventory() -> None:
                target = _runtime_inventory_path(name)
                if os.path.lexists(target):
                    _validate_runtime_inventory(target, name)
                _publish_runtime_inventory(ctx, name, target)

            ssh: list[str] = []

            def pinned_ssh() -> None:
                resolved = _ssh_argv(ctx, name, validate=validate_pinned_ssh)
                ssh.extend([resolved[0], "-F", "/dev/null", "-o", "GlobalKnownHostsFile=/dev/null", *resolved[1:]])
                _wait_for_ssh_ready(ssh, name)

            def agent() -> None:
                # guest-info only reads. guest-exec is tried only once the
                # agent lists it as disabled, so it never reaches an agent
                # that would run it.
                info = _guest_agent_call(name, {"execute": "guest-info"})
                if info.returncode == 0 and agent_exec_enabled(info.stdout):
                    raise Unavailable(ACCESS_OPEN)
                if info.returncode != 0 or not agent_matches_close_access(info.stdout):
                    raise Unavailable("guest-info did not confirm the close-access allow-list and disabled guest-exec")
                result = _guest_agent_call(name, {"execute": "guest-exec", "arguments": {"path": "/bin/true"}})
                if result.returncode == 0 or "guest-exec has been disabled" not in result.stderr.lower():
                    raise Unavailable("the agent did not refuse guest-exec as disabled")

            def account() -> str:
                status = subprocess.run([*ssh[:-1], "-T", ssh[-1], "env", "LC_ALL=C", "passwd", "-S"],
                                        capture_output=True, text=True, timeout=30, check=False)
                fields = status.stdout.split()
                if (status.returncode or len(status.stdout.splitlines()) != 1 or len(fields) < 2
                        or fields[0] != ssh[-1].split("@")[0] or fields[1] not in ("L", "LK", "NP", "P", "PS")):
                    raise Unavailable("passwd -S did not confirm the account password status")
                return fields[1]

            def sudo() -> None:
                password = None
                if record["presentation"]["workspace_profile"] == SERVER_WORKSPACE:
                    password = account()
                    if password in ("L", "LK", "NP"):
                        return
                result = _guest_sudo_probe(ssh)
                verdict = sudo_verdict(result.returncode, result.stderr)
                if verdict == "refused":
                    return
                if verdict == "passwordless":
                    # Only an account with a usable password is one that
                    # close-access would take passwordless sudo from.
                    if (password or account()) in ("P", "PS"):
                        raise Unavailable(ACCESS_OPEN)
                    raise Unavailable("sudo runs without a password and the account has none to ask for")
                raise Unavailable("sudo did not require a password")

            def capture() -> None:
                if not capture_reached(looking_glass.health(ctx, name, ssh_argv=ssh)):
                    raise Unavailable("the sender has not reached capture")

            probes = {"domain": domain, "inventory": inventory, "ssh": pinned_ssh,
                "agent": agent, "sudo": sudo, "capture": capture}
            receipt = check_existing_provisioning(record, digest, probes, _created_at,
                                                  asserted=args.asserted_earlier_steps)
            if record_sha256(name) != digest:
                raise ContractError("the Machine record changed during verification")
            write_verification(path, receipt)
            reading = provisioning_status(record, record_sha256=digest)
            if args.json:
                print(json.dumps(reading, indent=2))
            else:
                print(reading["text"])
                if reading["reason"]:
                    print(reading["reason"])
                if reading["next"] == "close-access":
                    print(f"Next: Close access in the Machine's pane, or {reading['resume']}.")
            return 0 if reading["status"] == "verified" else 1

    def _close_access(self, args, ctx):
        """The provisioner's close-access step on its own, for a Machine whose
        verification found the access open. It records nothing: the next
        verification observes what it changed."""
        from .open import _publish_runtime_inventory, _runtime_inventory_path, _validate_runtime_inventory

        name = args.machine_id
        digest = record_sha256(name)  # Validates the name before constructing state paths.
        root = _repo_root(ctx)
        with verification_lock(name):
            record = read_machine(name)
            if provisioning_status(record, record_sha256=digest)["next"] != "close-access":
                raise ContractError("close-access runs only after a verification of this record found its access open")
            if (os.path.lexists(root / "vm-specs" / f"{name}.yml")
                    or not same_document(read_generated_spec(root, name), project_vm_spec(root, record))):
                raise ContractError("the generated spec is not the unique projection of this Machine")
            target = _runtime_inventory_path(name)
            argv = close_access_step(str(target))["argv"]
            play = Path(argv[-1])
            if not (root / play).is_file() or (root / play).resolve() != root / play:
                raise ContractError("the close-access playbook is missing or redirected")
            if os.path.lexists(target):
                _validate_runtime_inventory(target, name)
            _publish_runtime_inventory(ctx, name, target)
            result = subprocess.run(["/usr/bin/ansible-playbook", *argv[1:]], cwd=root, check=False)
            if result.returncode != 0:
                print(f"{name}: close-access failed (exit {result.returncode}); nothing was recorded.")
                print("If sudo in the guest already asks for a password, run the playbook by hand "
                      "with -K: docs/first-machine.md.")
                return 1
            print(f"{name}: access closed. Verify again to record it.")
            return 0

    def _verify_provisioning(self, args, ctx):
        # Imported here: the guest channels live with the commands that
        # open them, and only this action needs them.
        from . import looking_glass
        from .open import _ssh_argv, _wait_for_ssh_ready

        machine_id = args.machine_id
        record = read_machine(
            machine_id
        )

        def sudo_probe() -> tuple[int, str]:
            ssh = _ssh_argv(ctx, machine_id)
            _wait_for_ssh_ready(ssh, machine_id)
            result = _guest_sudo_probe(ssh)
            return result.returncode, result.stderr

        def say(text: str) -> None:
            print(text, file=sys.stderr if args.json else sys.stdout, flush=True)

        report = verify_provisioning(
            record,
            sudo_probe=sudo_probe,
            restart_capture=lambda: looking_glass.restart_capture(ctx, machine_id),
            health=lambda: looking_glass.health(ctx, machine_id),
            say=say,
            sleep=time.sleep,
            clock=time.monotonic,
        )

        if args.json:
            print(
                json.dumps(
                    report,
                    indent=2,
                )
            )
        elif report["ok"]:
            print(f"{machine_id}: provisioning verified")
        else:
            print(f"{machine_id}: provisioning not verified: {report['reason']}")

        return 0 if report["ok"] else 1
