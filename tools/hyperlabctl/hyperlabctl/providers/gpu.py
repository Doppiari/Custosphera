"""Which driver holds the passthrough GPU, which domain has it, and what the
GPU path last refused.

Read from sysfs rather than lspci: no parsing of human output, and the sysfs
root is injectable so the whole provider is testable from a fixture tree.

The transaction facts are never inferred from two reads that disagree. A GPU
is "lent" or "returned" only on a libvirt lifecycle event that names the
domain (`hyperlabctl watch` passes them in), checked against the read on the
right side of that event. A refusal is what the qemu hook itself recorded.
"""

import os
import stat
from pathlib import Path

from ..errors import Unavailable
from ..inventory import running
from .base import Provider
from .domains import GPU_POLICY_NAME_RE, ROOT_POLICY_UID

REFUSAL_MAX_BYTES = 4096


def _devices_by_id(root, wanted):
    found = {}
    base = Path(root)
    if not base.is_dir():
        raise Unavailable("%s is not a directory" % root)
    for entry in sorted(base.iterdir()):
        try:
            vendor = (entry / "vendor").read_text().strip()
            device = (entry / "device").read_text().strip()
        except OSError:
            continue
        pci_id = "%s:%s" % (vendor.replace("0x", ""), device.replace("0x", ""))
        if pci_id not in wanted:
            continue
        driver = None
        link = entry / "driver"
        if link.is_symlink() or link.exists():
            driver = Path(link.resolve()).name
        found[entry.name] = {"id": pci_id, "driver": driver}
    return found


class GpuProvider(Provider):
    key = "gpu"
    order = 40
    summary = "passthrough GPU binding and current owner"

    def collect(self, ctx):
        from .host import HostProvider
        profile_name = HostProvider().collect(ctx).get("profile")
        profiles = ctx.config.var("host_profiles", {}) or {}
        wanted = ((profiles.get(profile_name) or {}).get("vfio_ids")) or []
        if not wanted:
            raise Unavailable("profile %r declares no vfio_ids" % profile_name)

        devices = _devices_by_id(ctx.config.sysfs_pci, set(wanted))
        drivers = sorted({info["driver"] for info in devices.values()})
        held_by = None
        held_devices = []
        addresses = set(devices)
        for domain in running(ctx):
            if addresses & set(domain["hostdevs"]):
                held_by = domain["name"]
                held_devices = sorted(addresses & set(domain["hostdevs"]))
                break
        return {
            "ids": list(wanted),
            "devices": devices,
            "driver": drivers[0] if len(drivers) == 1 else None,
            "drivers": drivers,
            "bound": all(info["driver"] == "vfio-pci" for info in devices.values()) and bool(devices),
            "held_by": held_by,
            "held_devices": held_devices,
            "refused": read_refusal(
                ctx.config.gpu_handoff_refusal,
                expected_uid=getattr(ctx, "policy_owner_uid", ROOT_POLICY_UID)),
        }

    def problems(self, ctx, section):
        if not section:
            return []
        missing = set(section["ids"]) - {info["id"] for info in section["devices"].values()}
        if missing:
            return [{
                "id": "gpu.id_absent",
                "severity": "error",
                "message": "profile declares %s but no PCI device carries it"
                           % ", ".join(sorted(missing)),
            }]
        if not section["bound"]:
            return [{
                "id": "gpu.not_bound",
                "severity": "warn",
                "message": "GPU functions are on %s, not vfio-pci: this is not the "
                           "Vfio boot entry" % (", ".join(d or "none" for d in section["drivers"])),
            }]
        return []


def _unknown_refusal(message):
    return {"state": "unknown", "message": message}


def read_refusal(path, *, expected_uid=ROOT_POLICY_UID):
    """The last start the qemu hook refused in this boot, as the hook wrote it.

    `{"state": "none"}` only when neither the record nor its directory
    exists: the hook has refused nothing since boot (or refused before it
    could record, see docs/gpu-handoff-policy.md). `recorded` carries the
    domain, the epoch second and the reason line the hook printed. Anything
    redirected, foreign-owned, writable by others, oversized or malformed is
    `unknown`: never "no refusal", never a guessed one.
    """
    target = Path(path)
    try:
        parent = os.lstat(target.parent)
    except FileNotFoundError:
        return {"state": "none"}
    except OSError as exc:
        return _unknown_refusal("%s is unreadable: %s" % (target.parent, exc.strerror))
    if not stat.S_ISDIR(parent.st_mode):
        return _unknown_refusal("%s is redirected or not a directory" % target.parent)
    try:
        descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"state": "none"}
    except OSError as exc:
        return _unknown_refusal("%s is redirected or unreadable: %s" % (target, exc.strerror))
    try:
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return _unknown_refusal("%s is not a regular file" % target)
            if info.st_uid != expected_uid or info.st_mode & 0o022:
                return _unknown_refusal("%s is not owned and written by the hook alone"
                                        % target)
            raw = handle.read(REFUSAL_MAX_BYTES + 1)
    except OSError as exc:
        return _unknown_refusal("%s is unreadable: %s" % (target, exc.strerror))
    if len(raw) > REFUSAL_MAX_BYTES:
        return _unknown_refusal("%s is larger than any record the hook writes" % target)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _unknown_refusal("%s is not UTF-8" % target)
    if not text.endswith("\n") or any(
            (ord(char) < 0x20 and char != "\n") or ord(char) == 0x7f for char in text):
        return _unknown_refusal("%s is not a record the hook writes" % target)
    lines = text[:-1].split("\n")
    fields = [line.partition(" ") for line in lines]
    if [key for key, _, _ in fields] != ["domain", "at", "reason"]:
        return _unknown_refusal("%s is not a record the hook writes" % target)
    domain, at, reason = (value for _, _, value in fields)
    if (GPU_POLICY_NAME_RE.fullmatch(domain) is None
            or not at.isascii() or not at.isdigit()
            or not reason.strip()):
        return _unknown_refusal("%s is not a record the hook writes" % target)
    return {"state": "recorded", "domain": domain, "at": int(at), "reason": reason}


def _lifecycle(events, domain):
    return [event for event in events
            if event.get("domain") == domain and event.get("kind") in ("started", "stopped")]


def transaction_facts(events, before, after):
    """Lent and returned, each confirmed by an event and a read beside it.

    `events` are the ones that woke this read; `before` is the GPU section
    read before waiting for them, `after` the one read after. A start lends
    the GPU when it is its domain's last start or stop in this wake-up and
    the read after it finds that domain holding the passthrough functions. A
    stop returns it when it is its domain's first start or stop in this
    wake-up and the read before it found that domain holding them; the
    drivers are the ones read after it. The domain always comes from the
    event; a read never names one by itself.
    """
    facts = []
    for event in events:
        domain = event.get("domain")
        kind = event.get("kind")
        if not isinstance(domain, str) or kind not in ("started", "stopped"):
            continue
        sequence = _lifecycle(events, domain)
        if kind == "started" and sequence[-1] is event:
            if isinstance(after, dict) and after.get("held_by") == domain:
                facts.append({"fact": "lent", "domain": domain,
                              "devices": list(after.get("held_devices") or [])})
        elif kind == "stopped" and sequence[0] is event:
            if isinstance(before, dict) and before.get("held_by") == domain:
                drivers = None
                if isinstance(after, dict) and isinstance(after.get("devices"), dict):
                    drivers = {address: info.get("driver")
                               for address, info in sorted(after["devices"].items())}
                facts.append({"fact": "returned", "domain": domain,
                              "detail": event.get("detail"), "drivers": drivers})
    return facts
