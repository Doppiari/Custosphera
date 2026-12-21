#!/usr/bin/env python3
"""Resolve one guest's memory against live libvirt and M7 service commitments."""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from typing import Any


class BudgetError(ValueError):
    pass


class Once(argparse.Action):
    """An input given twice is a contradiction: refuse it, never keep the last."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{option_string} was given more than once")
        setattr(namespace, self.dest, values)


def unique_policy(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    policy = dict(pairs)
    if len(policy) != len(pairs):
        raise BudgetError("duplicate memory policy field")
    return policy


def parse_domstats(text: str) -> tuple[int, int]:
    active_mb = 0
    count = 0
    for block in re.split(r"(?=^Domain:)", text, flags=re.MULTILINE):
        if not block.startswith("Domain:"):
            continue
        count += 1
        match = re.search(r"^\s*balloon\.maximum=(\d+)\s*$", block, re.MULTILINE)
        if match is None:
            raise BudgetError("an active domain lacks balloon.maximum in virsh domstats")
        active_mb += math.ceil(int(match.group(1)) / 1024)
    return active_mb, count


def positive_int(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise BudgetError(f"host profile memory.{key} must be a non-negative integer")
    return value


def service_reservation(value: str) -> tuple[int, dict[str, int]]:
    try:
        data = json.loads(value)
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
    parser.add_argument("--profile-json", required=True, action=Once)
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
        profile = json.loads(args.profile_json, object_pairs_hook=unique_policy)
        if not isinstance(profile, dict):
            raise BudgetError("profile JSON must be a mapping")
        active_guest_mb, active_domain_count = parse_domstats(sys.stdin.read())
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
