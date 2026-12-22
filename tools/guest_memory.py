#!/usr/bin/env python3
"""Resolve one guest's memory against live libvirt and M7 service commitments."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
from typing import Any

import yaml

# One strict loader for every input that decides a size: the planner's.
from guest_plan import PlanError, UniqueLoader


class BudgetError(ValueError):
    pass


class Once(argparse.Action):
    """An input given twice is a contradiction: refuse it, never keep the last."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{option_string} was given more than once")
        setattr(namespace, self.dest, values)


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object that names a key twice is refused, at any depth."""
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise BudgetError(f"duplicate JSON key: {key}")
        seen[key] = value
    return seen


def read_yaml_once(path: str, label: str) -> Any:
    """One YAML file read without following a link, each key once.

    A caller that parsed the file first has already reduced a repeated key
    to its last value. Reading the bytes here, without following a link and
    with a loader that refuses a repeated key or an alias, is what makes two
    answers in the file a refusal instead of whichever came last.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise BudgetError(f"{label} cannot be opened as a regular file that is not a link ({exc.strerror})") from exc
    try:
        # A directory opens read-only too: look at what was opened first.
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise BudgetError(f"{label} is not a regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read()
    except OSError as exc:
        raise BudgetError(f"{label} cannot be read ({exc.strerror})") from exc
    finally:
        os.close(descriptor)
    try:
        return yaml.load(data.decode("utf-8"), Loader=UniqueLoader)  # noqa: S506 - a SafeLoader subclass
    except PlanError as exc:
        raise BudgetError(f"{label} is ambiguous: {exc}") from exc
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise BudgetError(f"{label} cannot be read as YAML") from exc


def host_profile_report(path: str) -> dict[str, str]:
    """The host profile the hardware report selects, and so the margin this host keeps.

    Read here, not by the caller's YAML parser: a report that names two
    profiles would otherwise select whichever came last.
    """
    report = read_yaml_once(path, "the host profile report")
    name = report.get("host_profile") if isinstance(report, dict) else None
    if not isinstance(name, str) or not name:
        raise BudgetError("the host profile report names no host profile")
    return {"host_profile": name}


def reviewed_policy(path: str, name: str) -> dict[str, Any]:
    """The memory policy of one host profile, from the reviewed file itself."""
    reviewed = read_yaml_once(path, "the reviewed host profile file")
    profiles = reviewed.get("host_profiles") if isinstance(reviewed, dict) else None
    profile = profiles.get(name) if isinstance(profiles, dict) else None
    policy = profile.get("memory") if isinstance(profile, dict) else None
    if not isinstance(policy, dict):
        raise BudgetError(f"the reviewed host profile file has no memory policy for {name}")
    return policy


def parse_domstats(text: str) -> tuple[int, list[str]]:
    """What the active domains hold, and their names."""
    active_mb = 0
    names: list[str] = []
    for block in re.split(r"(?=^Domain:)", text, flags=re.MULTILINE):
        if not block.startswith("Domain:"):
            continue
        name = re.match(r"Domain:\s+'?([^'\n]+?)'?\s*$", block, re.MULTILINE)
        if name is None:
            raise BudgetError("an active domain has no name in virsh domstats")
        names.append(name.group(1))
        match = re.search(r"^\s*balloon\.maximum=(\d+)\s*$", block, re.MULTILINE)
        if match is None:
            raise BudgetError("an active domain lacks balloon.maximum in virsh domstats")
        active_mb += math.ceil(int(match.group(1)) / 1024)
    return active_mb, names


def positive_int(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise BudgetError(f"host profile memory.{key} must be a non-negative integer")
    return value


def service_reservation(value: str) -> tuple[int, dict[str, int]]:
    try:
        data = json.loads(value, object_pairs_hook=unique_object)
    except json.JSONDecodeError as exc:
        raise BudgetError(f"service reservations JSON is invalid: {exc}") from exc
    if not isinstance(data, dict):
        raise BudgetError("service reservations JSON root must be a mapping")
    reserved = data.get("reserved_mb", 0)
    reservations = data.get("reservations", {})
    if not isinstance(reserved, int) or isinstance(reserved, bool) or reserved < 0:
        raise BudgetError("service reserved_mb must be a non-negative integer")
    if not isinstance(reservations, dict):
        raise BudgetError("service reservations must be a mapping")
    if any(not isinstance(name, str) or not isinstance(memory, int) or isinstance(memory, bool) or memory < 512
           for name, memory in reservations.items()):
        raise BudgetError("service reservation entries are invalid")
    if sum(reservations.values()) != reserved:
        raise BudgetError("service reserved_mb differs from reservation entries")
    return reserved, reservations


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile-json", action=Once, help="the memory policy the caller holds")
    parser.add_argument("--profile-file", action=Once, help="the reviewed host profile file, read here")
    parser.add_argument("--profile-name", action=Once, help="the host profile to take from that file")
    parser.add_argument("--memtotal-mb", required=True, type=int, action=Once)
    parser.add_argument("--memavailable-mb", required=True, type=int, action=Once)
    parser.add_argument("--request", required=True, action=Once)
    parser.add_argument("--recorded-mb", type=int, action=Once, help="committed allocation on a shut-off start")
    parser.add_argument("--floor-mb", required=True, type=int, action=Once)
    parser.add_argument("--overcommit", choices=["true", "false"], required=True, action=Once)
    parser.add_argument("--device-profile", choices=["standard", "vfio"], required=True, action=Once)
    parser.add_argument("--service-reservations-json", action=Once)
    parser.add_argument("--candidate-name", action=Once)
    args = parser.parse_args()
    try:
        if not 0 <= args.memavailable_mb <= args.memtotal_mb:
            raise BudgetError("expected a MemAvailable reading between zero and MemTotal")
        available_mb = args.memavailable_mb
        if (args.profile_file is None) != (args.profile_name is None):
            raise BudgetError("a reviewed host profile file and the profile name go together")
        if args.profile_json is None and args.profile_file is None:
            raise BudgetError("no host memory policy was given")
        handed = None if args.profile_json is None else json.loads(args.profile_json, object_pairs_hook=unique_object)
        if args.profile_json is not None and not isinstance(handed, dict):
            raise BudgetError("profile JSON must be a mapping")
        # Both sources must say the same thing: a policy that was overridden
        # or parsed from another copy is not the reviewed one.
        profile = handed if args.profile_file is None else reviewed_policy(args.profile_file, args.profile_name)
        if handed is not None and handed != profile:
            raise BudgetError(
                f"the memory policy handed over for {args.profile_name} differs from the reviewed host profile file"
            )
        active_guest_mb, active_names = parse_domstats(sys.stdin.read())
        active_domain_count = len(active_names)
        # The reading counts every active domain as another virtual machine.
        # The candidate among them is already running: sizing it as a start
        # would count it twice and could shrink the definition it runs from.
        if args.candidate_name and args.candidate_name in active_names:
            raise BudgetError(
                f"{args.candidate_name} is already active in libvirt, so it cannot be sized as a "
                "Machine about to start. Nothing was changed."
            )
        host_reserved_mb = positive_int(profile, "host_reserved_mb")
        host_headroom_mb = positive_int(profile, "host_headroom_mb")
        qemu_overhead_mb = positive_int(profile, "qemu_overhead_per_domain_mb")
        legacy_services_reserved_mb = positive_int(profile, "services_reserved_mb")
        vfio_fixed_overhead_mb = positive_int(profile, "vfio_fixed_overhead_mb")
        max_auto_mb = positive_int(profile, "max_auto_memory_mb")
        ratio = profile.get("standard_overcommit_ratio")
        if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or ratio < 1.0:
            raise BudgetError("standard_overcommit_ratio must be >= 1.0")
        if legacy_services_reserved_mb != 0:
            raise BudgetError("profile services_reserved_mb must stay 0; M7 uses registered service receipts")
        dynamic_services_reserved_mb, service_reservations = service_reservation(
            args.service_reservations_json or '{"reserved_mb":0,"reservations":{}}')
        overcommit = args.overcommit == "true"
        if args.device_profile == "vfio" and overcommit:
            raise BudgetError("VFIO memory cannot be overcommitted because the IOMMU pins it")

        candidate_fixed_mb = vfio_fixed_overhead_mb if args.device_profile == "vfio" else 0
        overhead_mb = (active_domain_count + 1) * qemu_overhead_mb + candidate_fixed_mb
        base_pool_mb = (
            args.memtotal_mb
            - host_reserved_mb
            - legacy_services_reserved_mb
            - dynamic_services_reserved_mb
            - overhead_mb
        )
        physical_remaining_mb = base_pool_mb - active_guest_mb
        if overcommit and physical_remaining_mb >= 0:
            commit_limit_mb = math.floor(base_pool_mb * float(ratio))
            selected_remaining_mb = commit_limit_mb - active_guest_mb
        else:
            commit_limit_mb = base_pool_mb
            selected_remaining_mb = physical_remaining_mb
        # MemAvailable already reflects the running domains and their QEMU
        # processes. Only this candidate has yet to consume its overhead.
        limits = {
            "budget": selected_remaining_mb,
            "available": available_mb - host_headroom_mb - qemu_overhead_mb - candidate_fixed_mb,
        }
        automatic = args.request == "auto"
        if automatic:
            limits["ceiling"] = max_auto_mb
            if args.recorded_mb is not None:
                limits["ceiling"] = min(max_auto_mb, args.recorded_mb)
        limiting_factor = min(limits, key=limits.__getitem__)
        capacity_mb = limits[limiting_factor]
        if automatic:
            resolved_mb = (capacity_mb // 1024) * 1024
        else:
            try:
                resolved_mb = int(args.request)
            except ValueError as exc:
                raise BudgetError("memory request must be auto or an integer") from exc
        if not automatic and resolved_mb < args.floor_mb:
            raise BudgetError(
                f"you requested {resolved_mb} MiB, but the image needs at least "
                f"{args.floor_mb} MiB — choose a larger size."
            )
        if resolved_mb < args.floor_mb or resolved_mb > capacity_mb:
            # Name the limit that decided and the remedy that moves it. A
            # smaller size is advice only while the image minimum still fits.
            need = (f"auto needs at least {args.floor_mb} MiB" if automatic
                    else f"you requested {resolved_mb} MiB (image minimum {args.floor_mb} MiB)")
            smaller = " or choose a smaller size" if capacity_mb >= args.floor_mb else ""
            if limiting_factor == "available":
                raise BudgetError(
                    f"{need}, but only {max(0, capacity_mb)} MiB fits "
                    f"({available_mb} MiB available now, host keeps {host_headroom_mb} MiB) "
                    f"— close programs on the host{smaller}."
                )
            if limiting_factor == "budget":
                left = f"only {capacity_mb} MiB is" if capacity_mb > 0 else "nothing is"
                # The remedy follows what actually holds the memory. A
                # reservation outlives the shutdown of every virtual machine.
                if active_domain_count:
                    remedy = f"stop a virtual machine{smaller}"
                elif dynamic_services_reserved_mb:
                    remedy = f"review the service registrations{smaller}"
                elif smaller:
                    remedy = "choose a smaller size"
                else:
                    remedy = "this host cannot give this image its minimum"
                raise BudgetError(
                    f"{need}, but {left} left to promise (running virtual machines hold "
                    f"{active_guest_mb} MiB, registered services reserve "
                    f"{dynamic_services_reserved_mb} MiB) — {remedy}."
                )
            raise BudgetError(
                f"{need}, but automatic sizing stops at {capacity_mb} MiB for this "
                "Machine — reconfigure it or give it a fixed size."
            )
        if not automatic and args.recorded_mb is not None and args.recorded_mb != resolved_mb:
            raise BudgetError("explicit size differs from the recorded allocation, reconfigure it offline")
        print(json.dumps({
            "resolved_memory_mb": resolved_mb,
            "candidate_name": args.candidate_name or "",
            "device_profile": args.device_profile,
            "memtotal_mb": args.memtotal_mb,
            "memavailable_mb": available_mb,
            "host_reserved_mb": host_reserved_mb,
            "host_headroom_mb": host_headroom_mb,
            "limiting_factor": limiting_factor,
            "services_reserved_mb": legacy_services_reserved_mb,
            "dynamic_services_reserved_mb": dynamic_services_reserved_mb,
            "service_reservations": service_reservations,
            "active_guest_mb": active_guest_mb,
            "active_domain_count": active_domain_count,
            "qemu_overhead_per_domain_mb": qemu_overhead_mb,
            "vfio_fixed_overhead_mb": candidate_fixed_mb,
            "overhead_mb": overhead_mb,
            "base_pool_mb": base_pool_mb,
            "physical_remaining_mb": physical_remaining_mb,
            "standard_overcommit_ratio": ratio,
            "commit_limit_mb": commit_limit_mb,
            "selected_remaining_mb": selected_remaining_mb,
        }, sort_keys=True))
    except (BudgetError, json.JSONDecodeError) as exc:
        print(f"guest memory refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
