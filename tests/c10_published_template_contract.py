#!/usr/bin/env python3
"""The published Templates resolve, through the real catalogue, to Machines
the existing planners accept, pinned to the sealed Golden Image digest.

workstation-dev, gaming-clean and gaming-dirty offer the GPU lease (ADR 0019),
and no other published Template does:

  1. A Machine made from one of them records the lease, its spec and its plan
     carry it, and its first definition is the shape with the GPU.
  2. Its provisioning steps are those of the same Machine without the lease.
  3. The catalogue takes the offers.
"""

from __future__ import annotations

import base64
import importlib.util
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.errors import ContractError  # noqa: E402
from hyperlabctl.machine_factory import (  # noqa: E402
    create_from_template,
    materialize_machine,
    template_catalog,
    write_projected_vm_spec,
)
from hyperlabctl.machine_provision import GUEST_KEY, provision_steps  # noqa: E402
from hyperlabctl.machine_registry import read_machine  # noqa: E402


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
HL = "https://github.com/importriri/hyperlab-ansible/hyperlab/1"
QEMU = "http://libvirt.org/schemas/domain/qemu/1.0"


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
    # Each Template that offers the lease is a decision of its own (ADR 0019).
    offers = {path.stem: document["gpu_lease"] for path in sorted((ROOT / "templates").glob("*.yml"))
              if "gpu_lease" in (document := yaml.safe_load(path.read_text()))}
    assert offers == dict.fromkeys(("gaming-clean", "gaming-dirty", "workstation-dev"), "optional"), \
        f"the Templates that offer the GPU lease: {offers}"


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
    assert record.get("gpu_lease") == "optional", f"the record's lease: {record.get('gpu_lease')!r}"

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
        assert spec.get("gpu_lease") == "optional", f"the spec's lease: {spec.get('gpu_lease')!r}"

        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["image_sha256"] == image["sha256"]
        assert plan["base_path"].endswith("/bases/linux/arch-dev-20261003.qcow2")
        assert plan["cloud_init"] is True and plan["looking_glass_mode"] == "linux-experimental"
        assert plan["disk_gib"] >= image["virtual_size_gib"]
        assert plan["gpu_lease"] == "optional", f"the plan's lease: {plan['gpu_lease']!r}"

        result = vfio_plan.build_vfio_plan(
            plan, projection.hardware_report(), projection.host_profiles(),
            projection.TRUST_LEVELS, "B7-263-g0140a3f6fb", "/dev/kvmfr0", 64, "127.0.0.1", 5900,
        )
        assert result["gpu_handoff_profile"] == "dev" and result["trust_level"] == 2
        check_first_definition(plan, result)


def check_first_definition(plan: dict[str, Any], vfio: dict[str, Any]) -> None:
    """A creation asks for no shape: what it defines has the GPU, which the
    first profile pass needs."""
    env = Environment(loader=FileSystemLoader(str(ROOT / "roles/guest/templates")),
                      undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
    looking = yaml.safe_load((ROOT / "group_vars/all/looking-glass.yml").read_text())

    def render(**shape: str) -> str:
        return env.get_template("domain.xml.j2").render(
            guest_plan=plan, guest_resolved_memory_mb=8192, guest_vfio=vfio,
            hyperlab_looking_glass_spice_socket_dir=looking["hyperlab_looking_glass_spice_socket_dir"], **shape)

    first = render()
    domain = ET.fromstring(first)
    instance = domain.find(f"./metadata/{{{HL}}}instance")
    assert instance is not None and instance.get("gpu-lease") == "with", "the first definition is not the GPU shape"
    assert len(domain.findall("./devices/hostdev")) == 2, "the first definition lacks a GPU function"
    assert len(domain.findall(f"./{{{QEMU}}}commandline")) == 1, "the first definition lacks Looking Glass"
    assert first == render(guest_gpu_render="with") != render(guest_gpu_render="without")


def check_provisioning_is_unchanged(template_id: str, machine: str) -> None:
    """The lease changes no provisioning step: the same Machine, from the
    Template as it is and from a copy that offers no lease."""
    steps = {}
    for offered in (True, False):
        with tempfile.TemporaryDirectory() as temporary:
            root, home, state = (Path(temporary) / name for name in ("repository", "home", "state"))
            for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
                shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
            if not offered:
                path = root / f"templates/{template_id}.yml"
                template = yaml.safe_load(path.read_text())
                template.pop("gpu_lease", None)
                path.write_text(yaml.safe_dump(template, sort_keys=False))
            key = home / GUEST_KEY
            key.parent.mkdir(parents=True)
            blob = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32)).decode()
            key.write_text(f"ssh-ed25519 {blob}\n")
            create_from_template(root, state_home=state, template_id=template_id, machine_id=machine,
                                 owner="sid", created_at=CREATED_AT, looking_glass_mode="linux-experimental")
            record = read_machine(machine, state_home=state)
            assert ("gpu_lease" in record) is offered, f"{template_id}, offered={offered}: {record}"
            write_projected_vm_spec(root, record)
            steps[offered] = provision_steps(root, machine, home=home, runtime_dir=Path("/run/user/4242"),
                                             state_home=state)
    assert steps[True] == steps[False], f"the lease changes the provisioning of {template_id}: {steps}"
    assert [step["id"] for step in steps[True]["steps"]] == [
        "create-domain", "inventory", "profile-first", "profile-second", "close-access", "verify"], steps[True]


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


def check_gaming(network: str, trust_level: int, machine: str, described_as: tuple[str, ...]) -> None:
    """A games Machine: the upstream image, its own network alone, with the graphics card."""
    games = f"gaming-{network}"
    from hyperlabctl.machine_provision import PROFILE_PLAYBOOKS
    template = yaml.safe_load((ROOT / f"templates/{games}.yml").read_text())
    image = yaml.safe_load((ROOT / "images/arch.yml").read_text())
    entry = {entry["id"]: entry for entry in template_catalog(ROOT)}[games]
    assert entry["ready"] is True and entry["blocked_reason"] is None, entry
    assert image["status"] == "sealed" and image["source_type"] == "official-cloud"
    assert entry["image"] == {"id": "arch", "sha256": image["sha256"]}, entry["image"]

    described = template.pop("description")
    for said in (*described_as, "can also be started without the graphics card, for downloads and settings",
                 "games need the card"):
        assert said in described, (said, described)
    expected = {
        "schema_version": 1,
        "id": games,
        "display_name": f"Gaming ({network})",
        "version": "1.1",
        "status": "ready",
        "class": "gaming",
        "image": "arch",
        # The image is 2 GiB and the ready sizes 20 and 40: no game fits.
        "minimum_disk_gib": 100,
        # The desktop and the games are written after the first boot; a
        # disposable Machine would lose them at every stop (ADR 0018).
        "lifecycles": {"permanent": True, "disposable": False},
        # Created and provisioned with the card; a later start may leave it to
        # another Machine (ADR 0019).
        "device_capabilities": {"standard": False, "vfio": True},
        "gpu_lease": "optional",
        # The card at exactly the class of its own network (ADR 0023).
        "gpu_handoff_profiles": {profile: profile == network for profile in ("clean", "dev", "dirty", "lab")},
        "network_allowlist": [network],
        "resource_profiles": {"minimum": False, "balanced": True, "performance": True, "custom": True},
        "presentation": {"looking_glass_mode": "linux-experimental", "recovery_console": True,
                         "workspace_profile": games},
        "defaults": {"lifecycle": "permanent", "device_capability": "vfio",
                     "gpu_handoff_profile": network, "network_profile": network,
                     "resource_profile": "balanced"},
    }
    for field in sorted(set(expected) | set(template)):
        assert field in expected and template.get(field) == expected[field], \
            f"{games} {field}: {template.get(field)!r}"
    assert PROFILE_PLAYBOOKS[games] == f"playbooks/guest-arch-{games}.yml", PROFILE_PLAYBOOKS[games]
    assert (ROOT / PROFILE_PLAYBOOKS[games]).is_file()

    for other in sorted({"clean", "dev", "dirty", "lab", "services"} - {network}):
        refused(f"does not permit network {other}", template=games, network_profile=other)
    refused("does not permit device capability standard", template=games, device_capability="standard")
    refused("does not permit lifecycle disposable", template=games, lifecycle="disposable")
    for profile in sorted({"clean", "dev", "dirty", "lab"} - {network}):
        refused(f"does not permit GPU handoff profile {profile}", template=games, gpu_handoff_profile=profile)
    refused("does not permit resource profile minimum", template=games, resource_profile="minimum")
    refused("differs from Template capability", template=games, looking_glass_mode="windows")
    refused("disk_gib must be at least 100", template=games, resource_profile="custom",
            memory_mb=8192, vcpus=4, disk_gib=99)

    record = materialize_machine(ROOT, template_id=games, machine_id=machine, owner="sid",
                                 created_at=CREATED_AT, looking_glass_mode="linux-experimental")
    assert record["template"] == {"id": games, "version": "1.1"}
    assert record["image"] == {"id": "arch", "sha256": image["sha256"]}
    assert record["resources"] == {"memory_mb": "auto", "vcpus": 4, "disk_gib": 100}, record["resources"]
    assert record.get("gpu_lease") == "optional", f"the record's lease on {games}: {record.get('gpu_lease')!r}"

    # The real profiles of the two laptops, each with a report of its own card.
    laptops = yaml.safe_load((ROOT / "group_vars/all/hardware.yml").read_text())["host_profiles"]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("images", "templates", "vm-specs", "group_vars", "schemas"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".generated"))
        path = write_projected_vm_spec(root, record)
        assert path == f"vm-specs/.generated/{machine}.yml", path
        spec = yaml.safe_load((root / path).read_text())
        assert spec["network_profile"] == network and spec["device_profile"] == "vfio", spec
        assert spec["gpu_handoff_profile"] == network, spec
        assert spec.get("gpu_lease") == "optional", f"the spec's lease on {games}: {spec.get('gpu_lease')!r}"
        assert spec["resources"] == {"memory_mb": "auto", "vcpus": 4, "disk_gib": 100}, spec
        assert spec["clipboard"] is False and spec["shared_folders"] is False, spec
        assert spec["image"] == "arch" and spec["image_sha256"] == image["sha256"], spec
        assert spec["lifecycle"] == "permanent" and "managed-machine" in spec["tags"], spec

        plan = guest_plan.build_plan(root, path, root / "store")
        assert plan["base_path"].endswith("/bases/linux/arch.qcow2"), plan["base_path"]
        assert plan["disk_gib"] == 100 and plan["cloud_init"] is True, plan
        assert plan["gpu_lease"] == "optional", f"the plan's lease on {games}: {plan['gpu_lease']!r}"
        for laptop, card in (("nitro-3060", ["10de:2520", "10de:228e"]),
                             ("predator-3070", ["10de:249d", "10de:228b"])):
            threads = laptops[laptop]["cpu_pinning"]["host_cpu_threads"]
            # The second laptop's plans are built from the cores of its report.
            report = {"host_profile": laptop,
                      "cpu_threads": threads,
                      "cpu_cores": [[core, core + threads // 2] for core in range(threads // 2)],
                      "gpu_pci": "01:00.0", "gpu_audio_pci": "01:00.1",
                      "vfio_devices": [{"pci": f"01:00.{function}", "id": device}
                                       for function, device in enumerate(card)]}
            result = vfio_plan.build_vfio_plan(
                plan, report, laptops, projection.TRUST_LEVELS,
                "B7-263-g0140a3f6fb", "/dev/kvmfr0", 64, "127.0.0.1", 5900)
            assert result["host_profile"] == laptop, result
            assert result["network_profile"] == network, result
            assert result["gpu_handoff_profile"] == network and result["trust_level"] == trust_level, result
            assert result["looking_glass_mode"] == "linux-experimental", result
            assert result["cpu_pinning"]["enabled"] is True, result
            assert len(result["cpu_pinning"]["vcpu_pins"]) == 4, result
            check_first_definition(plan, result)


def check_gaming_captures() -> None:
    """Both captures keep their reserved ids: still the way to a faster creation, later."""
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


# What each draft waits for beside its image: a reason that loses one of these
# still reads well and no longer says the whole of it.
DRAFT_WAITS = {
    "browser-disposable": ("captured and sealed in the Workbench",),
    "server-debian": ("built and sealed", "no guest agent", "SSH key"),
    "svc-jellyfin": ("built and sealed", "the decision on how a service is created", "ADR 0031"),
    "workstation-dev-standard": ("captured and sealed in the Workbench",),
}


def check_draft_reasons() -> None:
    """Every draft names the image it waits for, in words an operator reads."""
    drafts = set()
    for path in sorted((ROOT / "templates").glob("*.yml")):
        template = yaml.safe_load(path.read_text())
        if template["status"] != "draft":
            assert "draft_reason" not in template, path.name
            continue
        drafts.add(path.stem)
        reason = template["draft_reason"]
        assert reason.startswith("Waits for ") and f"the {template['image']} image" in reason, (path.name, reason)
        for word in ("QEMU", "libvirt", "cloud-init", "playbook", "hyperlabctl", ".yml"):
            assert word not in reason, (path.name, word, reason)
        for words in DRAFT_WAITS[path.stem]:
            assert words in reason, (path.name, words, reason)
    assert drafts == set(DRAFT_WAITS), drafts


def main() -> int:
    check_catalogue()
    check_refusals()
    check_machine_to_plan()
    for template_id, machine in (("workstation-dev", "dev-01"), ("gaming-clean", "games-01"),
                                 ("gaming-dirty", "mods-01")):
        check_provisioning_is_unchanged(template_id, machine)
    check_server_arch()
    check_workstation_personal()
    check_workstation_standard()
    check_gaming("clean", 3, "games-01", (
        "Steam and Heroic are installed", "sign in by yourself",
        "only one Machine at a time has the graphics card"))
    check_gaming("dirty", 1, "mods-01", (
        "Lutris and Wine are installed", "Never sign in here with an account that owns purchases",
        "clean and dev Machines need a restart of the computer"))
    check_gaming_captures()
    check_browser_draft()
    check_services_draft()
    check_draft_reasons()
    print("C10 published Template contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
