#!/usr/bin/env python3
"""Contracts for named, runtime-selectable VM resource profiles."""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "tools/guest_plan.py"
MEMORY = ROOT / "tools/guest_memory.py"
PROFILES = ROOT / "group_vars/all/vm-resource-profiles.yml"
HARDWARE = ROOT / "group_vars/all/hardware.yml"
CAMPAIGN = ROOT / "docs/nitro-arch-dev-vfio-campaign.md"
SPEC = ROOT / "vm-specs/arch-dev.yml"
VFIO_SPEC = ROOT / "vm-specs/arch-dev-vfio.yml"
# The specs that take the graphics card. None names a size: each asks for
# `auto`, so the same file fits a computer with 16 GB and one with 32.
GPU_SPECS = {
    name: ROOT / f"vm-specs/{name}.yml"
    for name in ("arch-dev-vfio", "arch-gaming-clean", "arch-gaming-dirty")
}
LAPTOPS = ("nitro-3060", "predator-3070")
# MemTotal as a computer with 16 GB and one with 32 GB report it.
MEMTOTALS_MB = (15800, 31800)
STORE = Path("/var/lib/privatestack/hyperlab")


def plan(
    profile: str | None = None, spec: Path = SPEC
) -> subprocess.CompletedProcess[str]:
    argv = [
        sys.executable,
        str(PLAN),
        "--root",
        str(ROOT),
        "--spec",
        str(spec),
        "--store",
        str(STORE),
        "--resource-profiles",
        str(PROFILES),
    ]
    if profile is not None:
        argv.extend(["--resource-profile", profile])
    return subprocess.run(argv, text=True, capture_output=True, check=False)


def resolve(
    planned: dict[str, Any], laptop: str, memtotal_mb: int, memavailable_mb: int
) -> subprocess.CompletedProcess[str]:
    """The planner's answer sized as the guest role sizes it, on an idle host.

    The budget is the laptop's own, read by the resolver from the reviewed
    file. No virtual machine runs and no service holds a reservation.
    """
    return subprocess.run(
        [
            sys.executable,
            str(MEMORY),
            "--profile-file",
            str(HARDWARE),
            "--profile-name",
            laptop,
            "--memtotal-mb",
            str(memtotal_mb),
            "--memavailable-mb",
            str(memavailable_mb),
            "--request",
            str(planned["memory_request"]),
            "--floor-mb",
            str(planned["image_min_memory_mb"]),
            "--overcommit",
            str(planned["memory_overcommit"]).lower(),
            "--device-profile",
            planned["device_profile"],
            "--candidate-name",
            planned["name"],
        ],
        input="",
        text=True,
        capture_output=True,
        check=False,
    )


def gpu_plans() -> dict[str, dict[str, Any]]:
    """What the planner answers for each GPU spec when no option is given."""
    plans: dict[str, dict[str, Any]] = {}
    for name, path in GPU_SPECS.items():
        accepted = plan(spec=path)
        assert accepted.returncode == 0, f"{name}: {accepted.stderr}"
        plans[name] = json.loads(accepted.stdout)
        assert plans[name]["name"] == name
    return plans


def gpu_specs_ask_for_auto() -> None:
    """A GPU spec names no profile and no size, and the planner accepts it as it is."""
    for name, path in GPU_SPECS.items():
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "resource_profile" not in spec, f"{name} names a resource profile"
        assert spec["resources"] == {
            "memory_mb": "auto",
            "vcpus": 4,
            "disk_gib": 100,
        }, f"{name}: {spec['resources']}"
    for name, planned in gpu_plans().items():
        assert planned["resource_profile"] is None, name
        assert planned["memory_request"] == "auto", name
        assert planned["vcpus"] == 4, name
        assert planned["disk_gib"] == 100, name
        assert planned["device_profile"] == "vfio", name
        assert planned["memory_overcommit"] is False, name


def gpu_specs_fit_each_laptop() -> None:
    """The planner's answer is a size on each laptop, with 16 GB as with 32."""
    hardware = yaml.safe_load(HARDWARE.read_text(encoding="utf-8"))
    ceilings = {
        laptop: hardware["host_profiles"][laptop]["memory"]["max_auto_memory_mb"]
        for laptop in LAPTOPS
    }
    plans = gpu_plans()
    for name, planned in plans.items():
        floor = planned["image_min_memory_mb"]
        assert isinstance(floor, int) and floor >= 512, f"{name}: {floor!r}"
        for laptop in LAPTOPS:
            for memtotal in MEMTOTALS_MB:
                # Nothing else runs: all but 1800 MB is available.
                sized = resolve(planned, laptop, memtotal, memtotal - 1800)
                case = f"{name} on {laptop} with {memtotal} MB"
                assert sized.returncode == 0, f"{case}: {sized.stderr}"
                size = json.loads(sized.stdout)["resolved_memory_mb"]
                assert isinstance(size, int) and size % 1024 == 0, f"{case}: {size!r}"
                assert floor <= size <= ceilings[laptop], f"{case}: {size}"

            # With too little available the answer is a refusal, not a size.
            short = resolve(planned, laptop, 15800, 5000)
            assert short.returncode == 2, f"{name} on {laptop}: {short.stdout}"
            assert f"auto needs at least {floor} MiB" in short.stderr, short.stderr
            assert "5000 MiB available now" in short.stderr, short.stderr

    # The sizes ADR 0007 gives: the smallest of what is left in the budget,
    # the laptop's ceiling and what is available now, in whole GiB.
    for laptop, memtotal, available, expected in (
        ("nitro-3060", 31800, 30000, 16384),
        ("nitro-3060", 31800, 21000, 16384),
        ("nitro-3060", 31800, 20000, 15360),
        ("predator-3070", 15800, 14000, 9216),
        ("predator-3070", 15800, 13000, 8192),
    ):
        for name, planned in plans.items():
            sized = resolve(planned, laptop, memtotal, available)
            case = f"{name} on {laptop}, {available} of {memtotal} MB available"
            assert sized.returncode == 0, f"{case}: {sized.stderr}"
            size = json.loads(sized.stdout)["resolved_memory_mb"]
            assert size == expected, f"{case}: {size}, expected {expected}"


def named_profiles_still_fix_the_size() -> None:
    """A profile asked for by name fixes arch-dev-vfio, and the guard did not move."""
    fixed: dict[str, dict[str, Any]] = {}
    for profile, memory in (("balanced", 8192), ("heavy", 16384)):
        named = plan(profile, spec=VFIO_SPEC)
        assert named.returncode == 0, f"{profile}: {named.stderr}"
        fixed[profile] = json.loads(named.stdout)
        assert fixed[profile]["resource_profile"] == profile
        assert fixed[profile]["memory_request"] == memory, profile
        assert fixed[profile]["vcpus"] == 4, profile
        assert fixed[profile]["disk_gib"] == 100, profile
    for profile, laptop, memtotal, available in (
        ("heavy", "nitro-3060", 31800, 30000),
        ("balanced", "predator-3070", 15800, 14000),
    ):
        sized = resolve(fixed[profile], laptop, memtotal, available)
        assert sized.returncode == 0, f"{profile} on {laptop}: {sized.stderr}"
        assert (
            json.loads(sized.stdout)["resolved_memory_mb"]
            == fixed[profile]["memory_request"]
        ), profile
    # A fixed size that does not fit is refused, never made smaller.
    too_large = resolve(fixed["heavy"], "predator-3070", 15800, 14000)
    assert too_large.returncode == 2, too_large.stdout
    assert "you requested 16384 MiB" in too_large.stderr, too_large.stderr
    assert "only 10160 MiB fits" in too_large.stderr, too_large.stderr


def campaign_commands() -> list[list[str]]:
    """Every command of the Nitro campaign's shell blocks, as its argv."""
    commands: list[list[str]] = []
    fenced = False
    block: list[str] = []
    for line in CAMPAIGN.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            if fenced:
                # One command a line; a trailing backslash continues it.
                for text in "\n".join(block).replace("\\\n", " ").splitlines():
                    if text.strip():
                        commands.append(shlex.split(text))
                block = []
                fenced = False
            else:
                fenced = line.strip() == "```bash"
            continue
        if fenced:
            block.append(line)
    assert not fenced, "the Nitro campaign ends inside a shell block"
    return commands


def campaign_asks_for_heavy_by_name() -> None:
    """The campaign's host gate wants a fixed size, so its commands name the profile.

    A lifecycle command validates the recorded profile against the plan, so
    each one names a reviewed profile. The inventory play reads no size.
    """
    reviewed = set(
        yaml.safe_load(PROFILES.read_text(encoding="utf-8"))["vm_resource_profiles"][
            "arch-dev-vfio"
        ]
    )
    asked: dict[str, str] = {}
    for argv in campaign_commands():
        if argv[0] != "ansible-playbook":
            continue
        playbooks = [word for word in argv if word.startswith("playbooks/")]
        extra = dict(
            argv[index + 1].split("=", 1)
            for index, word in enumerate(argv[:-1])
            if word == "-e" and "=" in argv[index + 1]
        )
        if extra.get("guest_spec") != "vm-specs/arch-dev-vfio.yml":
            continue
        assert len(playbooks) == 1, argv
        if playbooks[0] == "playbooks/vm-guest-inventory.yml":
            assert "guest_resource_profile" not in extra, argv
            continue
        assert extra.get("guest_resource_profile") in reviewed, argv
        asked[playbooks[0]] = extra["guest_resource_profile"]
    assert asked == {
        "playbooks/vm-resize-disk.yml": "balanced",
        "playbooks/vm-reconfigure.yml": "heavy",
    }, asked


def main() -> int:
    profile_root = yaml.safe_load(PROFILES.read_text(encoding="utf-8"))
    profiles = profile_root["vm_resource_profiles"]["arch-dev"]
    vfio_profiles = profile_root["vm_resource_profiles"].get("arch-dev-vfio")
    assert profiles == {
        "balanced": {"memory_mb": 8192, "vcpus": 4},
        "heavy": {"memory_mb": 16384, "vcpus": 4},
    }
    assert vfio_profiles == profiles, f"arch-dev-vfio profiles: {vfio_profiles!r}"

    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    assert spec["resource_profile"] == "balanced"
    assert spec["resources"]["memory_mb"] == 8192
    assert spec["resources"]["vcpus"] == 4

    gpu_specs_ask_for_auto()
    gpu_specs_fit_each_laptop()
    named_profiles_still_fix_the_size()
    campaign_asks_for_heavy_by_name()

    balanced = plan()
    assert balanced.returncode == 0, balanced.stderr
    balanced_data = json.loads(balanced.stdout)
    assert balanced_data["resource_profile"] == "balanced"
    assert balanced_data["memory_request"] == 8192
    assert balanced_data["vcpus"] == 4

    heavy = plan("heavy")
    assert heavy.returncode == 0, heavy.stderr
    heavy_data = json.loads(heavy.stdout)
    assert heavy_data["resource_profile"] == "heavy"
    assert heavy_data["memory_request"] == 16384
    assert heavy_data["vcpus"] == 4
    assert heavy_data["disk_gib"] == balanced_data["disk_gib"]
    assert heavy_data["device_profile"] == balanced_data["device_profile"]

    refused = plan("maximum")
    assert refused.returncode == 2
    assert "balanced or heavy" in refused.stderr

    role = (ROOT / "roles/guest/tasks/main.yml").read_text(encoding="utf-8")
    state = (ROOT / "roles/guest/templates/state.yml.j2").read_text(encoding="utf-8")
    validate = (ROOT / "roles/guest/tasks/validate.yml").read_text(encoding="utf-8")
    assert "--resource-profile" in role
    assert "guest_resource_profiles_file" in role
    assert "resource_profile:" in state
    assert "guest_existing_state.resource_profile" in validate

    print("VM resource profile contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
