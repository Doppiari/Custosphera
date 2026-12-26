#!/usr/bin/env python3
"""The published Templates resolve, through the real catalogue, to Machines
the existing planners accept, pinned to the sealed Golden Image digest."""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.errors import ContractError  # noqa: E402
from hyperlabctl.machine_factory import (  # noqa: E402
    materialize_machine,
    template_catalog,
    write_projected_vm_spec,
)


def load_tool(relative: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


guest_plan = load_tool("tools/guest_plan.py", "published_guest_plan")
vfio_plan = load_tool("tools/vfio_plan.py", "published_vfio_plan")
projection = load_tool("tests/c10_machine_vm_spec_projection_contract.py", "published_projection")

CREATED_AT = "2026-10-03T20:00:00Z"


def refused(message: str, template: str = "workstation-dev", **kwargs) -> None:
    try:
        materialize_machine(ROOT, template_id=template, machine_id="dev-01",
                            owner="sid", created_at=CREATED_AT, **kwargs)
    except ContractError as exc:
        assert message in str(exc), (message, str(exc))
        return
    raise AssertionError(f"{template} accepted {kwargs}")


def check_catalogue() -> None:
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    assert "workstation-dev" in entries, entries
    template = yaml.safe_load((ROOT / "templates/workstation-dev.yml").read_text())
    image = yaml.safe_load((ROOT / f"images/{template['image']}.yml").read_text())
    assert template["status"] == "ready"
    assert image["status"] == "sealed" and image["generalized"] is True
    assert image["contains_personal_data"] is False
    assert image["sha256"] == image["source_sha256"]
    # The image carries the NVIDIA-only session of the VFIO workstation it was
    # captured from, so the Template offers only VFIO Machines on dev.
    assert template["device_capabilities"] == {"standard": False, "vfio": True}
    assert template["network_allowlist"] == ["dev"]
    assert [name for name, on in template["gpu_handoff_profiles"].items() if on] == ["dev"]
    # Its account and rice are applied after the first boot; a disposable
    # Machine would lose them at every stop (ADR 0018).
    assert template["lifecycles"]["disposable"] is False
    assert template["presentation"]["workspace_profile"] == "dev"


def check_refusals() -> None:
    refused("does not permit device capability standard", device_capability="standard", gpu_handoff_profile=None)
    refused("does not permit network dirty", network_profile="dirty")
    refused("does not permit GPU handoff profile dirty", gpu_handoff_profile="dirty")
    refused("does not permit lifecycle disposable", lifecycle="disposable")
    refused("disk_gib must cover", resource_profile="custom", memory_mb=8192, vcpus=4, disk_gib=40)


def check_machine_to_plan() -> None:
    image = yaml.safe_load((ROOT / "images/arch-dev-20261003.yml").read_text())
    record = materialize_machine(ROOT, template_id="workstation-dev", machine_id="dev-01",
                                 owner="sid", created_at=CREATED_AT,
                                 looking_glass_mode="linux-experimental")
    assert record["image"] == {"id": "arch-dev-20261003", "sha256": image["sha256"]}
    assert record["template"] == {"id": "workstation-dev", "version": "1.0"}
    assert (record["device_capability"], record["gpu_handoff_profile"], record["network_profile"]) == ("vfio", "dev", "dev")

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
        path = write_projected_vm_spec(root, record)
        assert path == "vm-specs/.generated/dev-01.yml", path
        spec = yaml.safe_load((root / path).read_text())
        assert spec["image_sha256"] == image["sha256"]
        assert spec["clipboard"] is False and spec["shared_folders"] is False
        assert "managed-machine" in spec["tags"]

        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["image_sha256"] == image["sha256"]
        assert plan["base_path"].endswith("/bases/linux/arch-dev-20261003.qcow2")
        assert plan["cloud_init"] is True and plan["looking_glass_mode"] == "linux-experimental"
        assert plan["disk_gib"] >= image["virtual_size_gib"]

        result = vfio_plan.build_vfio_plan(
            plan, projection.hardware_report(), projection.host_profiles(),
            projection.TRUST_LEVELS, "B7-263-g0140a3f6fb", "/dev/kvmfr0", 64, "127.0.0.1", 5900,
        )
        assert result["gpu_handoff_profile"] == "dev" and result["trust_level"] == 2


def check_server_arch() -> None:
    template = yaml.safe_load((ROOT / "templates/server-arch.yml").read_text())
    image = yaml.safe_load((ROOT / "images/arch.yml").read_text())
    assert template["status"] == "ready" and image["status"] == "sealed"
    assert template["device_capabilities"] == {"standard": True, "vfio": False}
    assert not any(template["gpu_handoff_profiles"].values()), "a server Template offers the GPU"
    assert template["presentation"]["looking_glass_mode"] == "disabled"
    assert set(template["network_allowlist"]) == {"dev", "services", "lab"}

    refused("does not permit device capability vfio", template="server-arch",
            device_capability="vfio", gpu_handoff_profile="dev")
    refused("does not permit network clean", template="server-arch", network_profile="clean")
    refused("does not permit network dirty", template="server-arch", network_profile="dirty")
    refused("Looking Glass requires VFIO", template="server-arch", looking_glass_mode="linux-experimental")
    refused("does not permit resource profile minimum", template="server-arch", resource_profile="minimum")

    record = materialize_machine(ROOT, template_id="server-arch", machine_id="srv-01",
                                 owner="sid", created_at=CREATED_AT, network_profile="services",
                                 resource_profile="custom", memory_mb=2048, vcpus=2, disk_gib=16)
    assert record["image"] == {"id": "arch", "sha256": image["sha256"]}
    assert record["gpu_handoff_profile"] is None and record["device_capability"] == "standard"
    assert record["resources"] == {"memory_mb": 2048, "vcpus": 2, "disk_gib": 16}

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
        path = write_projected_vm_spec(root, record)
        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["device_profile"] == "standard" and plan["network_profile"] == "services"
        assert plan["looking_glass"] is False and plan["cloud_init"] is True
        assert plan["base_path"].endswith("/bases/linux/arch.qcow2")

    # Server Templates offer disposable Machines: a transient overlay over the
    # sealed base, no snapshots, no backups (ADR 0018).
    for template_id in ("server-arch", "server-debian", "server-fedora"):
        lifecycles = yaml.safe_load((ROOT / f"templates/{template_id}.yml").read_text())["lifecycles"]
        assert lifecycles == {"permanent": True, "disposable": True}, template_id
    throwaway = materialize_machine(ROOT, template_id="server-fedora", machine_id="lab-tmp-01",
                                    owner="sid", created_at=CREATED_AT, lifecycle="disposable",
                                    network_profile="lab", resource_profile="balanced")
    assert throwaway["lifecycle"] == "disposable"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
        path = write_projected_vm_spec(root, throwaway)
        spec = yaml.safe_load((root / path).read_text())
        assert spec["lifecycle"] == "disposable"
        assert spec["snapshot_policy"] == "none" and spec["backup_policy"] == "none"
        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["lifecycle"] == "disposable" and "/disposable/" in plan["disk_path"]


def check_workstation_personal() -> None:
    """The operator's own accounts: a workstation on clean only, without the GPU."""
    from hyperlabctl.machine_provision import PROFILE_PLAYBOOKS
    template = yaml.safe_load((ROOT / "templates/workstation-personal.yml").read_text())
    image = yaml.safe_load((ROOT / "images/arch.yml").read_text())
    entry = {entry["id"]: entry for entry in template_catalog(ROOT)}["workstation-personal"]
    assert entry["ready"] is True and entry["blocked_reason"] is None, entry
    assert image["status"] == "sealed" and image["source_type"] == "official-cloud"
    assert entry["image"] == {"id": "arch", "sha256": image["sha256"]}, entry["image"]

    described = template.pop("description")
    assert "clean network" in described and "without the dedicated GPU" in described, described
    expected = {
        "schema_version": 1,
        "id": "workstation-personal",
        "display_name": "Personal Workstation",
        "version": "1.0",
        "status": "ready",
        "class": "workstation",
        # The upstream image: the Workbench capture of the dev workstation
        # carries the NVIDIA-only session and lists only dev in its receipt.
        "image": "arch",
        # The desktop is installed after the first boot; a disposable
        # Machine would lose it at every stop (ADR 0018).
        "lifecycles": {"permanent": True, "disposable": False},
        "device_capabilities": {"standard": True, "vfio": False},
        "gpu_handoff_profiles": {"clean": False, "dev": False, "dirty": False, "lab": False},
        "network_allowlist": ["clean"],
        # `minimum` on this image is a 2 GiB disk: no desktop fits in it.
        "resource_profiles": {"minimum": False, "balanced": True, "performance": False, "custom": True},
        "presentation": {"looking_glass_mode": "disabled", "recovery_console": True,
                         "workspace_profile": "personal"},
        "defaults": {"lifecycle": "permanent", "device_capability": "standard",
                     "gpu_handoff_profile": None, "network_profile": "clean",
                     "resource_profile": "balanced"},
    }
    for field in sorted(set(expected) | set(template)):
        assert field in expected and template.get(field) == expected[field], \
            f"workstation-personal {field}: {template.get(field)!r}"
    playbook = PROFILE_PLAYBOOKS.get("workstation-personal")
    assert playbook == "playbooks/guest-arch-personal.yml", f"workstation-personal is provisioned by {playbook}"
    assert (ROOT / playbook).is_file(), playbook

    personal = "workstation-personal"
    refused("does not permit network dev", template=personal, network_profile="dev")
    for network in ("dirty", "lab", "services"):
        refused(f"does not permit network {network}", template=personal, network_profile=network)
    refused("does not permit device capability vfio", template=personal,
            device_capability="vfio", gpu_handoff_profile="clean")
    refused("does not permit device capability vfio", template=personal, device_capability="vfio")
    refused("standard Machine cannot carry gpu_handoff_profile", template=personal,
            gpu_handoff_profile="clean")
    refused("does not permit lifecycle disposable", template=personal, lifecycle="disposable")
    refused("does not permit resource profile minimum", template=personal, resource_profile="minimum")
    refused("does not permit resource profile performance", template=personal,
            resource_profile="performance")
    refused("Looking Glass requires VFIO", template=personal, looking_glass_mode="linux-experimental")
    refused("Looking Glass requires VFIO", template=personal, looking_glass_mode="windows")

    record = materialize_machine(ROOT, template_id=personal, machine_id="personal-01",
                                 owner="sid", created_at=CREATED_AT)
    assert record["image"] == {"id": "arch", "sha256": image["sha256"]}
    assert record["template"] == {"id": personal, "version": "1.0"}
    assert (record["lifecycle"], record["device_capability"], record["gpu_handoff_profile"],
            record["network_profile"]) == ("permanent", "standard", None, "clean"), record
    assert record["resources"] == {"memory_mb": "auto", "vcpus": 4, "disk_gib": 20}, record["resources"]
    assert record["presentation"] == {"looking_glass_mode": "disabled", "recovery_console": True,
                                      "workspace_profile": "personal"}, record["presentation"]

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
        path = write_projected_vm_spec(root, record)
        assert path == "vm-specs/.generated/personal-01.yml", path
        spec = yaml.safe_load((root / path).read_text())
        assert spec["clipboard"] is False and spec["shared_folders"] is False, spec
        assert spec["network_profile"] == "clean" and spec["device_profile"] == "standard", spec
        assert spec["image"] == "arch" and spec["image_sha256"] == image["sha256"], spec
        assert spec["lifecycle"] == "permanent" and "managed-machine" in spec["tags"], spec

        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["base_path"].endswith("/bases/linux/arch.qcow2"), plan["base_path"]
        assert plan["image_sha256"] == image["sha256"]
        assert plan["device_profile"] == "standard" and plan["network_profile"] == "clean", plan
        assert plan["looking_glass"] is False and plan["cloud_init"] is True, plan
        assert plan["disk_gib"] == 20 and plan["lifecycle"] == "permanent", plan


def check_workstation_standard() -> None:
    """The no-GPU workstation waits, as a draft, for its Workbench capture."""
    template = yaml.safe_load((ROOT / "templates/workstation-dev-standard.yml").read_text())
    image = yaml.safe_load((ROOT / "images/arch-dev-standard.yml").read_text())
    assert template["status"] == "draft" and template["image"] == "arch-dev-standard"
    assert template["device_capabilities"] == {"standard": True, "vfio": False}
    assert not any(template["gpu_handoff_profiles"].values()), "a no-GPU Template offers the GPU"
    assert template["presentation"]["looking_glass_mode"] == "disabled"
    assert template["lifecycles"]["disposable"] is False, "the rice would be lost at every stop"
    assert image["status"] == "not-built" and image["sha256"] is None and image["source_sha256"] is None
    assert image["source_type"] == "local" and image["supports"]["vfio"] is False
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    assert entries["workstation-dev-standard"]["ready"] is False
    from hyperlabctl.machine_provision import PROFILE_PLAYBOOKS
    assert PROFILE_PLAYBOOKS["workstation-dev-standard"] == "playbooks/guest-arch-dev.yml"
    assert (ROOT / PROFILE_PLAYBOOKS["workstation-dev-standard"]).is_file()


def check_gaming_clean() -> None:
    """The games Machine: the upstream image, clean only, with the graphics card."""
    from hyperlabctl.machine_provision import PROFILE_PLAYBOOKS
    template = yaml.safe_load((ROOT / "templates/gaming-clean.yml").read_text())
    image = yaml.safe_load((ROOT / "images/arch.yml").read_text())
    entry = {entry["id"]: entry for entry in template_catalog(ROOT)}["gaming-clean"]
    assert entry["ready"] is True and entry["blocked_reason"] is None, entry
    assert image["status"] == "sealed" and image["source_type"] == "official-cloud"
    assert entry["image"] == {"id": "arch", "sha256": image["sha256"]}, entry["image"]

    described = template.pop("description")
    for said in ("Steam and Heroic are installed", "sign in by yourself",
                 "only one Machine at a time has the graphics card"):
        assert said in described, (said, described)
    expected = {
        "schema_version": 1,
        "id": "gaming-clean",
        "display_name": "Gaming (clean)",
        "version": "1.1",
        "status": "ready",
        "class": "gaming",
        "image": "arch",
        # The image is 2 GiB and the ready sizes 20 and 40: no game fits.
        "minimum_disk_gib": 100,
        # The desktop and the games are written after the first boot; a
        # disposable Machine would lose them at every stop (ADR 0018).
        "lifecycles": {"permanent": True, "disposable": False},
        "device_capabilities": {"standard": False, "vfio": True},
        # The card at exactly the class of its own network (ADR 0023).
        "gpu_handoff_profiles": {"clean": True, "dev": False, "dirty": False, "lab": False},
        "network_allowlist": ["clean"],
        "resource_profiles": {"minimum": False, "balanced": True, "performance": True, "custom": True},
        "presentation": {"looking_glass_mode": "linux-experimental", "recovery_console": True,
                         "workspace_profile": "gaming-clean"},
        "defaults": {"lifecycle": "permanent", "device_capability": "vfio",
                     "gpu_handoff_profile": "clean", "network_profile": "clean",
                     "resource_profile": "balanced"},
    }
    for field in sorted(set(expected) | set(template)):
        assert field in expected and template.get(field) == expected[field], \
            f"gaming-clean {field}: {template.get(field)!r}"
    assert PROFILE_PLAYBOOKS["gaming-clean"] == "playbooks/guest-arch-gaming-clean.yml"
    assert (ROOT / PROFILE_PLAYBOOKS["gaming-clean"]).is_file()

    games = "gaming-clean"
    for network in ("dev", "dirty", "lab", "services"):
        refused(f"does not permit network {network}", template=games, network_profile=network)
    refused("does not permit device capability standard", template=games, device_capability="standard")
    refused("does not permit lifecycle disposable", template=games, lifecycle="disposable")
    for profile in ("dev", "dirty", "lab"):
        refused(f"does not permit GPU handoff profile {profile}", template=games, gpu_handoff_profile=profile)
    refused("does not permit resource profile minimum", template=games, resource_profile="minimum")
    refused("differs from Template capability", template=games, looking_glass_mode="windows")
    refused("disk_gib must be at least 100", template=games, resource_profile="custom",
            memory_mb=8192, vcpus=4, disk_gib=99)

    record = materialize_machine(ROOT, template_id=games, machine_id="games-01", owner="sid",
                                 created_at=CREATED_AT, looking_glass_mode="linux-experimental")
    assert record["template"] == {"id": games, "version": "1.1"}
    assert record["image"] == {"id": "arch", "sha256": image["sha256"]}
    assert record["resources"] == {"memory_mb": "auto", "vcpus": 4, "disk_gib": 100}, record["resources"]

    # The real profiles of the two laptops, each with a report of its own card.
    laptops = yaml.safe_load((ROOT / "group_vars/all/hardware.yml").read_text())["host_profiles"]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
        path = write_projected_vm_spec(root, record)
        assert path == "vm-specs/.generated/games-01.yml", path
        spec = yaml.safe_load((root / path).read_text())
        assert spec["network_profile"] == "clean" and spec["device_profile"] == "vfio", spec
        assert spec["gpu_handoff_profile"] == "clean", spec
        assert spec["resources"] == {"memory_mb": "auto", "vcpus": 4, "disk_gib": 100}, spec
        assert spec["clipboard"] is False and spec["shared_folders"] is False, spec
        assert spec["image"] == "arch" and spec["image_sha256"] == image["sha256"], spec
        assert spec["lifecycle"] == "permanent" and "managed-machine" in spec["tags"], spec

        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["base_path"].endswith("/bases/linux/arch.qcow2"), plan["base_path"]
        assert plan["disk_gib"] == 100 and plan["cloud_init"] is True, plan
        for laptop, card in (("nitro-3060", ["10de:2520", "10de:228e"]),
                             ("predator-3070", ["10de:249d", "10de:228b"])):
            report = {"host_profile": laptop,
                      "cpu_threads": laptops[laptop].get("cpu_pinning", {}).get("host_cpu_threads"),
                      "gpu_pci": "01:00.0", "gpu_audio_pci": "01:00.1",
                      "vfio_devices": [{"pci": f"01:00.{function}", "id": device}
                                       for function, device in enumerate(card)]}
            result = vfio_plan.build_vfio_plan(
                plan, report, laptops, projection.TRUST_LEVELS,
                "B7-263-g0140a3f6fb", "/dev/kvmfr0", 64, "127.0.0.1", 5900)
            assert result["host_profile"] == laptop, result
            assert result["network_profile"] == "clean", result
            assert result["gpu_handoff_profile"] == "clean" and result["trust_level"] == 3, result
            assert result["looking_glass_mode"] == "linux-experimental", result


def check_gaming_captures() -> None:
    """gaming-dirty waits, as a draft; both captures keep their reserved ids."""
    from hyperlabctl.machine_provision import PROFILE_PLAYBOOKS
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    template = yaml.safe_load((ROOT / "templates/gaming-dirty.yml").read_text())
    assert template["status"] == "draft" and template["class"] == "gaming"
    assert template["image"] == "arch-gaming-dirty" and template["network_allowlist"] == ["dirty"]
    assert template["device_capabilities"] == {"standard": False, "vfio": True}
    assert [name for name, on in template["gpu_handoff_profiles"].items() if on] == ["dirty"], \
        "a gaming Template brings the GPU exactly its own network's class"
    assert template["lifecycles"]["disposable"] is False, "the rice would be lost at every stop"
    assert entries["gaming-dirty"]["ready"] is False
    refused("Template gaming-dirty is not ready", template="gaming-dirty")
    assert PROFILE_PLAYBOOKS["gaming-dirty"] == "playbooks/guest-arch-gaming-dirty.yml"
    assert (ROOT / PROFILE_PLAYBOOKS["gaming-dirty"]).is_file()
    # A capture is still the way to a faster creation, later.
    for profile, network in (("gaming-clean", "clean"), ("gaming-dirty", "dirty")):
        image = yaml.safe_load((ROOT / f"images/arch-{profile}.yml").read_text())
        assert image["status"] == "not-built" and image["sha256"] is None and image["source_sha256"] is None
        assert image["network_allowlist"] == [network] and image["supports"]["vfio"] is True


def check_browser_draft() -> None:
    """browser-disposable waits for its sealed arch-browser capture (ADR 0030)."""
    template = yaml.safe_load((ROOT / "templates/browser-disposable.yml").read_text())
    image = yaml.safe_load((ROOT / "images/arch-browser.yml").read_text())
    assert template["status"] == "draft" and template["class"] == "disposable"
    assert template["lifecycles"] == {"permanent": False, "disposable": True}
    assert template["network_allowlist"] == ["dirty"] and not any(template["gpu_handoff_profiles"].values())
    assert template["device_capabilities"] == {"standard": True, "vfio": False}
    assert image["status"] == "not-built" and image["sha256"] is None
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    assert entries["browser-disposable"]["ready"] is False


def check_services_draft() -> None:
    """svc-jellyfin waits for ADR 0031 and a sealed debian-server."""
    template = yaml.safe_load((ROOT / "templates/svc-jellyfin.yml").read_text())
    assert template["status"] == "draft" and template["class"] == "services"
    assert template["network_allowlist"] == ["services"] and template["image"] == "debian-server"
    assert template["presentation"]["looking_glass_mode"] == "disabled"
    service = yaml.safe_load((ROOT / "service-specs/svc-jellyfin.yml").read_text())
    assert service["network_profile"] == "services"
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    assert entries["svc-jellyfin"]["ready"] is False


def main() -> int:
    check_catalogue()
    check_refusals()
    check_machine_to_plan()
    check_server_arch()
    check_workstation_personal()
    check_workstation_standard()
    check_gaming_clean()
    check_gaming_captures()
    check_browser_draft()
    check_services_draft()
    print("C10 published Template contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
