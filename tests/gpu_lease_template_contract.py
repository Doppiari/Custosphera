#!/usr/bin/env python3
"""A reviewed Template may offer the GPU lease, and its Machines carry it (ADR 0019).

  1. The review gate takes gpu_lease: optional, and nothing else, from a
     workstation or a gaming Template that offers the vfio device, on a Linux
     image that supports both devices. A server, services or disposable
     Template, a Template without vfio, an image without standard support, a
     Windows image and every other value are refused, each with its reason.
     The gate's two reviews and the factory's catalogue answer alike. The
     schema validator answers with them for what a Template says by itself:
     the value, the class and the missing vfio device.
  2. A Machine made with vfio from such a Template, of either class, records
     the lease, its projected spec carries it and the planner gives gpu_lease
     "optional". Made with standard from the same Template, or with vfio from
     a Template that does not offer the lease, the record and the spec carry
     nothing.
  3. A record with the lease and the standard device, or with any other
     value, is refused by the registry and by the projection, and the value
     by the record schema too.
  4. A record without the lease projects the bytes it projected before the
     lease existed, and every checked-in Template passes the gate.
  5. A repeated key in a Template, its image manifest or a stored Machine
     record is refused even when both values agree. So is a repeated YAML
     merge key, even when what the two merges bring in does not overlap.
  6. A Template must say its default GPU handoff profile, a null for a
     standard default included. Without the key the validator, the catalogue
     and the creation of a Machine refuse it, whatever device is chosen.
"""

from __future__ import annotations

import copy
import importlib.util
import itertools
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

import schema_validate  # noqa: E402
from hyperlabctl.errors import ContractError, Unavailable  # noqa: E402
from hyperlabctl.machine_factory import (  # noqa: E402
    create_from_template,
    materialize_machine,
    project_vm_spec,
    read_generated_spec,
    template_catalog,
    template_class_problems,
    template_lease_problems,
    write_projected_vm_spec,
)
from hyperlabctl.machine_registry import (  # noqa: E402
    create_machine,
    read_machine,
    validate_machine_record,
)

DEV_IMAGE = "arch-dev-20261003"
CREATED_AT = "2026-12-29T09:00:00Z"
NOT_A_LEASE: tuple[Any, ...] = ("required", "Optional", "with", "", True, False, 1, None,
                                ["optional"], {"optional": True})

# What a vfio record and a standard record projected to before the lease
# existed, taken from the projection as it was then. The image is the sealed
# dev image with its digest replaced, so a reseal does not move these bytes.
PINNED_SHA = "a" * 64
BEFORE = {
    "before-vfio": """\
---
schema_version: 1
name: before-vfio
image: arch-dev-20261003
image_sha256: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
lifecycle: permanent
device_profile: vfio
network_profile: dev
resources:
  memory_mb: 8192
  vcpus: 4
  disk_gib: 100
memory_overcommit: false
autostart: false
qemu_guest_agent: true
looking_glass: true
clipboard: false
shared_folders: false
usb_allowlist: []
owner: tester
purpose: A Machine made before any lease
tags:
  - managed-machine
  - linux
  - arch-dev-20261003
  - permanent
  - vfio
  - dev
snapshot_policy: manual
backup_policy: manual
gpu_handoff_profile: dev
looking_glass_mode: linux-experimental
""",
    "before-standard": """\
---
schema_version: 1
name: before-standard
image: arch-dev-20261003
image_sha256: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
lifecycle: permanent
device_profile: standard
network_profile: dev
resources:
  memory_mb: 8192
  vcpus: 4
  disk_gib: 100
memory_overcommit: false
autostart: false
qemu_guest_agent: true
looking_glass: false
clipboard: false
shared_folders: false
usb_allowlist: []
owner: tester
purpose: Before the lease HyperLab Machine
tags:
  - managed-machine
  - linux
  - arch-dev-20261003
  - permanent
  - standard
  - dev
snapshot_policy: manual
backup_policy: manual
""",
}
RECORD_KEYS_BEFORE = ["schema_version", "id", "display_name", "template", "image", "lifecycle",
                      "device_capability", "gpu_handoff_profile", "network_profile", "resources",
                      "presentation", "owner", "created_at"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load_planner() -> Any:
    spec = importlib.util.spec_from_file_location("lease_template_guest_plan", ROOT / "tools/guest_plan.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guest_plan = load_planner()


def write_yaml(path: Path, value: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")


def manifest(image_id: str = DEV_IMAGE, **changes: Any) -> dict[str, Any]:
    """A checked-in image manifest, with the named fields replaced."""
    document = yaml.safe_load((ROOT / f"images/{image_id}.yml").read_text(encoding="utf-8"))
    for key, value in changes.items():
        document[key] = {**document[key], **value} if isinstance(value, dict) else value
    return document


def workstation(**changes: Any) -> dict[str, Any]:
    """A ready workstation Template on the sealed dev image: both devices, standard by default."""
    document: dict[str, Any] = {
        "schema_version": 1,
        "id": "workstation-fixture",
        "display_name": "Workstation fixture",
        "version": "1.0",
        "status": "ready",
        "class": "workstation",
        "image": DEV_IMAGE,
        "lifecycles": {"permanent": True, "disposable": False},
        "device_capabilities": {"standard": True, "vfio": True},
        "gpu_handoff_profiles": {"clean": False, "dev": True, "dirty": False, "lab": False},
        "network_allowlist": ["dev"],
        "resource_profiles": {"minimum": False, "balanced": True, "performance": True, "custom": True},
        "presentation": {"looking_glass_mode": "linux-experimental", "recovery_console": True,
                         "workspace_profile": "dev"},
        "defaults": {"lifecycle": "permanent", "device_capability": "standard",
                     "gpu_handoff_profile": None, "network_profile": "dev",
                     "resource_profile": "balanced"},
    }
    for key, value in changes.items():
        document[key] = {**document[key], **value} if isinstance(value, dict) else value
    return document


def without_gpu(**changes: Any) -> dict[str, Any]:
    """The same Template with the standard device alone, as the classes without a GPU need it."""
    return workstation(**{
        "device_capabilities": {"vfio": False}, "gpu_handoff_profiles": {"dev": False},
        "presentation": {"looking_glass_mode": "disabled"}, **changes,
    })


def gaming(**changes: Any) -> dict[str, Any]:
    """A ready gaming Template on the arch image and the clean network, standard by default."""
    return workstation(**{
        "id": "gaming-fixture", "class": "gaming", "image": "arch", "network_allowlist": ["clean"],
        "gpu_handoff_profiles": {"clean": True, "dev": False},
        "defaults": {"network_profile": "clean"}, **changes,
    })


# Each case: the Template without its lease, the image it names, and the
# reason its lease is refused, or None where the gate takes it. Every one is
# a valid Template of its class once the lease is taken away. The reason is
# the whole sentence and the first one given: a class without the vfio device
# is refused for that too, and one reason must not pass for the other.
def cases() -> dict[str, tuple[dict[str, Any], dict[str, Any], str | None]]:
    dev = manifest()
    arch = manifest("arch")
    return {
        "a workstation on the dev image": (workstation(), dev, None),
        "a workstation that offers vfio alone": (
            workstation(device_capabilities={"standard": False},
                        defaults={"device_capability": "vfio", "gpu_handoff_profile": "dev"}),
            dev, None),
        "a gaming Template": (gaming(), arch, None),
        "a server": (without_gpu(**{"class": "server"}), dev,
                     "a server Template cannot offer the GPU lease"),
        "a services Template with vfio": (
            workstation(**{"class": "services", "image": "arch", "network_allowlist": ["services"],
                           "presentation": {"looking_glass_mode": "disabled"},
                           "defaults": {"network_profile": "services"}}),
            arch, "a services Template cannot offer the GPU lease"),
        "a disposable Template": (
            without_gpu(**{"class": "disposable", "lifecycles": {"permanent": False, "disposable": True},
                           "defaults": {"lifecycle": "disposable"}}),
            dev, "a disposable Template cannot offer the GPU lease"),
        "a workstation without vfio": (without_gpu(), dev,
                                       "a workstation Template offers the GPU lease without the vfio device"),
        "an image without standard support": (
            workstation(device_capabilities={"standard": False},
                        defaults={"device_capability": "vfio", "gpu_handoff_profile": "dev"}),
            manifest(supports={"standard": False}),
            "Template offers the GPU lease but image does not support standard"),
        "a Windows image": (
            workstation(presentation={"looking_glass_mode": "windows"}),
            manifest(os_family="windows"),
            "Template offers the GPU lease but its image is not a Linux image"),
    }


def gate(document: dict[str, Any], image: dict[str, Any]) -> list[str]:
    """Both reviews of the gate: the Template by itself, then against its image."""
    return template_class_problems(document) + template_lease_problems(document, image)


def catalogue(document: dict[str, Any], image: dict[str, Any]) -> str | None:
    """Why the factory's catalogue refuses this one Template; None when it offers it."""
    with tempfile.TemporaryDirectory(prefix="hyperlab-lease-template-") as temporary:
        root = Path(temporary)
        for name in ("images", "templates"):
            (root / name).mkdir()
        write_yaml(root / f"images/{image['id']}.yml", image)
        write_yaml(root / f"templates/{document['id']}.yml", document)
        try:
            entries = template_catalog(root)
        except ContractError as error:
            return str(error)
        require([entry["id"] for entry in entries] == [document["id"]], "the catalogue lost its one Template")
        return None


def validator_errors(document: dict[str, Any], image: dict[str, Any] | None = None) -> list[str]:
    """What the repository's schema validator says of this Template: the
    schema alone without an image, the schema and the policy with one."""
    validator = schema_validate.RepositoryValidator(ROOT)
    validator.valid_domains = validator.domains()
    schema = validator.load_yaml(ROOT / "schemas/template.v1.yml")
    path = ROOT / f"templates/{document['id']}.yml"
    validator.check_document(path, document, schema)
    if image is not None:
        validator.validate_template_policy(path, document, {image["id"]: image})
    return list(validator.result.errors)


def check_gate() -> None:
    for label, (plain, image, reason) in cases().items():
        offered = {**plain, "gpu_lease": "optional"}
        # Without the lease every fixture passes, so a refusal below is the lease's.
        require(gate(plain, image) == [] and catalogue(plain, image) is None,
                f"contract 1: {label} is not a valid Template before it offers the lease: "
                f"{gate(plain, image)} {catalogue(plain, image)}")
        require(validator_errors(plain, image) == [],
                f"contract 1: the validator refuses {label} before it offers the lease: "
                f"{validator_errors(plain, image)}")
        problems, refusal = gate(offered, image), catalogue(offered, image)
        if reason is None:
            require(problems == [] and refusal is None,
                    f"contract 1: the lease of {label} is refused: {problems} {refusal}")
            require(validator_errors(offered, image) == [],
                    f"contract 1: the validator refuses the lease of {label}: {validator_errors(offered, image)}")
            continue
        require(problems[:1] == [reason],
                f"contract 1: the gate does not refuse the lease of {label} with {reason!r}: {problems}")
        require(refusal == reason,
                f"contract 1: the catalogue does not refuse the lease of {label} with {reason!r}: {refusal!r}")
        errors = validator_errors(offered, image)
        for problem in template_class_problems(offered):
            require(any(error.endswith(": " + problem) for error in errors),
                    f"contract 1: the validator misses {problem!r} for {label}: {errors}")

    # The gate reads the manifest it is given. A gaming Template that names
    # the dev image passes it; the catalogue would refuse that Template for
    # its network, which is another rule than the lease's.
    dev = manifest()
    on_dev = gaming(image=DEV_IMAGE, gpu_lease="optional")
    require(gate(on_dev, dev) == [], f"contract 1: a gaming lease on the dev image is refused: {gate(on_dev, dev)}")
    require(template_lease_problems({**workstation(), "gpu_lease": "optional"},
                                    manifest(supports={"vfio": False}))
            == ["Template offers the GPU lease but image does not support vfio"],
            "contract 1: the lease on an image without vfio support is not refused")
    # Only a manifest that says it plainly is taken.
    both = dev["supports"]
    for broken in (
        {"supports": None}, {"supports": ["standard", "vfio"]},
        {"supports": {key: value for key, value in both.items() if key != "standard"}},
        {"supports": {key: value for key, value in both.items() if key != "vfio"}},
        {"supports": {**both, "standard": "yes"}}, {"supports": {**both, "vfio": 1}},
        {"os_family": None}, {"os_family": "Linux"}, {"os_family": ["linux"]},
    ):
        image = {**dev, **broken}
        require(template_lease_problems({**workstation(), "gpu_lease": "optional"}, image) != [],
                f"contract 1: the lease is taken on an image whose manifest says {broken}")
    unsaid = {key: value for key, value in dev.items() if key not in ("os_family", "supports")}
    require(template_lease_problems({**workstation(), "gpu_lease": "optional"}, unsaid) == [
        "Template offers the GPU lease but its image is not a Linux image",
        "Template offers the GPU lease but image does not support standard",
        "Template offers the GPU lease but image does not support vfio",
    ], "contract 1: the lease is taken on an image that says neither its system nor its devices")
    require(template_lease_problems(workstation(), manifest(os_family="windows")) == [],
            "contract 1: a Template that offers no lease is refused for its image")
    # The key being there is the request, for the image's part as for the value's.
    require(template_lease_problems({**workstation(), "gpu_lease": None}, manifest(os_family="windows"))
            == ["Template offers the GPU lease but its image is not a Linux image"],
            "contract 1: a null lease is not held to its image")

    # One value, and the key being there is the request.
    for value in NOT_A_LEASE:
        offered = {**workstation(), "gpu_lease": value}
        reason = "Template gpu_lease must be optional or absent"
        require(gate(offered, dev) == [reason],
                f"contract 1: the lease on the value {value!r} is not refused by the gate: {gate(offered, dev)}")
        refusal = catalogue(offered, dev)
        require(refusal == reason,
                f"contract 1: the lease on the value {value!r} is not refused by the catalogue: {refusal!r}")
        # The schema refuses the value by itself, and the validator's policy
        # gives the gate's reason beside it.
        alone = validator_errors(offered)
        require(len(alone) == 1 and "gpu_lease" in alone[0],
                f"contract 1: the schema's answer to the value {value!r}: {alone}")
        require(any(error.endswith(": " + reason) for error in validator_errors(offered, dev)),
                f"contract 1: the validator does not give the gate's reason for the value {value!r}")

    schema = yaml.safe_load((ROOT / "schemas/template.v1.yml").read_text(encoding="utf-8"))
    require(schema["optional"].get("gpu_lease") == {"type": "str", "enum": ["optional"]}
            and "gpu_lease" not in schema["fields"],
            "contract 1: the Template schema does not take gpu_lease: optional as an optional key")


def repository(root: Path, *templates: dict[str, Any], image: dict[str, Any] | None = None) -> None:
    for name in ("images", "templates", "vm-specs"):
        (root / name).mkdir()
    write_yaml(root / f"images/{DEV_IMAGE}.yml", manifest() if image is None else image)
    for document in templates:
        write_yaml(root / f"templates/{document['id']}.yml", document)


def made(root: Path, template_id: str, machine_id: str, **request: Any) -> dict[str, Any]:
    return materialize_machine(root, template_id=template_id, machine_id=machine_id, owner="tester",
                               created_at=CREATED_AT, **request)


VFIO = {"device_capability": "vfio", "gpu_handoff_profile": "dev", "looking_glass_mode": "linux-experimental"}


def projected(root: Path, record: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The spec as it is stored, and where: the planner reads it from there."""
    path = write_projected_vm_spec(root, record)
    spec = yaml.safe_load((root / path).read_text(encoding="utf-8"))
    require(spec == project_vm_spec(root, record) and read_generated_spec(root, record["id"]) == spec,
            f"contract 2: the stored spec of {record['id']} is not its projection")
    return spec, path


def planned(root: Path, path: str) -> dict[str, Any]:
    return guest_plan.build_plan(root, path, root / "store")


def check_machines() -> None:
    validator = schema_validate.RepositoryValidator(ROOT)
    validator.valid_domains = validator.domains()
    record_schema = validator.load_yaml(ROOT / "schemas/machine-record.v1.yml")
    spec_schema = validator.load_yaml(ROOT / "schemas/vm-spec.v1.yml")

    with tempfile.TemporaryDirectory(prefix="hyperlab-lease-machine-") as temporary:
        root = Path(temporary) / "repository"
        root.mkdir()
        repository(
            root,
            workstation(id="workstation-lease", gpu_lease="optional"),
            workstation(id="workstation-plain"),
            workstation(id="workstation-gpu-first", gpu_lease="optional",
                        defaults={"device_capability": "vfio", "gpu_handoff_profile": "dev"}),
            gaming(id="gaming-lease", gpu_lease="optional"),
        )
        write_yaml(root / "images/arch.yml", manifest("arch"))

        record = made(root, "workstation-lease", "lease-01", **VFIO)
        require(record.get("gpu_lease") == "optional",
                f"contract 2: a vfio Machine of a Template that offers the lease records {record.get('gpu_lease')!r}")
        require(list(record) == [*RECORD_KEYS_BEFORE, "gpu_lease"],
                f"contract 2: the record's keys are {list(record)}")
        validator.check_document(root / "lease-01.yml", record, record_schema)
        require(validator.result.errors == [],
                f"contract 2: the record schema refuses a lease record: {validator.result.errors}")
        spec, path = projected(root, record)
        require(spec.get("gpu_lease") == "optional", "contract 2: the projected spec does not carry the lease")
        validator.check_document(root / "vm-specs/lease-01.yml", spec, spec_schema)
        require(validator.result.errors == [],
                f"contract 2: the spec schema refuses the projected lease spec: {validator.result.errors}")
        plan = planned(root, path)
        require(plan["gpu_lease"] == "optional" and plan["device_profile"] == "vfio",
                f"contract 2: the planner gives gpu_lease {plan['gpu_lease']!r} to the leased Machine")

        # The registry keeps it: what is read back is what was made.
        state = Path(temporary) / "state"
        stored_at = create_from_template(root, state_home=state, template_id="workstation-lease",
                                         machine_id="lease-01", owner="tester", created_at=CREATED_AT, **VFIO)
        require(yaml.safe_load(stored_at.read_text(encoding="utf-8")) == record
                and read_machine("lease-01", state_home=state) == record,
                "contract 2: the registry does not keep the lease of the record")

        # The device the Machine gets decides, also when it is the default.
        first = made(root, "workstation-gpu-first", "lease-02", looking_glass_mode="linux-experimental")
        require(first["device_capability"] == "vfio" and first["gpu_handoff_profile"] == "dev"
                and first.get("gpu_lease") == "optional",
                "contract 2: a Machine that is vfio by its Template's default does not record the lease")

        # The other class that may offer it: its own image, network and profile.
        played = made(root, "gaming-lease", "lease-04", **{**VFIO, "gpu_handoff_profile": "clean"})
        require(played["network_profile"] == played["gpu_handoff_profile"] == "clean"
                and played.get("gpu_lease") == "optional",
                f"contract 2: a vfio Machine of a gaming Template records the lease {played.get('gpu_lease')!r}")
        spec, path = projected(root, played)
        require(spec.get("gpu_lease") == "optional",
                f"contract 2: the spec of a gaming Machine carries the lease {spec.get('gpu_lease')!r}")
        plan = planned(root, path)
        require(plan["gpu_lease"] == "optional" and plan["device_profile"] == "vfio",
                f"contract 2: the planner gives gpu_lease {plan['gpu_lease']!r} to the gaming Machine")

        try:
            made(root, "workstation-gpu-first", "invalid-01", device_capability="standard", gpu_handoff_profile="dev")
        except ContractError as error:
            require(str(error) == "standard Machine cannot carry gpu_handoff_profile",
                    f"contract 2: standard with an explicit GPU profile was refused for another reason: {error}")
        else:
            raise AssertionError("contract 2: standard accepts an explicit GPU profile")

        for template_id, machine_id, request, why in (
            ("workstation-lease", "standard-01", {}, "a standard Machine of a Template that offers the lease"),
            ("workstation-gpu-first", "standard-02", {"device_capability": "standard"},
             "a standard Machine overriding a vfio default"),
            ("workstation-gpu-first", "standard-03", {"device_capability": "standard", "gpu_handoff_profile": None},
             "a standard Machine overriding a vfio default with a null profile"),
            ("workstation-plain", "plain-01", VFIO, "a vfio Machine of a Template that offers no lease"),
            ("workstation-plain", "plain-02", {}, "a standard Machine of a Template that offers no lease"),
        ):
            try:
                record = made(root, template_id, machine_id, **request)
            except ContractError as error:
                raise AssertionError(f"contract 2: {why} cannot be made: {error}") from error
            require("gpu_lease" not in record and list(record) == RECORD_KEYS_BEFORE,
                    f"contract 2: {why} records {list(record)}")
            spec, path = projected(root, record)
            require("gpu_lease" not in spec, f"contract 2: the spec of {why} carries gpu_lease")
            plan = planned(root, path)
            require(plan["gpu_lease"] is None, f"contract 2: the planner gives {why} gpu_lease {plan['gpu_lease']!r}")
            if request.get("device_capability") == "standard":
                require(record["device_capability"] == plan["device_profile"] == "standard"
                        and record["gpu_handoff_profile"] is None and "gpu_handoff_profile" not in spec,
                        f"contract 2: {why} inherits the default device or GPU profile")


def lease_record() -> dict[str, Any]:
    return {
        "schema_version": 1, "id": "lease-03", "display_name": "Lease 03",
        "template": {"id": "workstation-lease", "version": "1.0"},
        "image": {"id": DEV_IMAGE, "sha256": PINNED_SHA},
        "lifecycle": "permanent", "device_capability": "vfio", "gpu_handoff_profile": "dev",
        "network_profile": "dev", "resources": {"memory_mb": 8192, "vcpus": 4, "disk_gib": 100},
        "presentation": {"looking_glass_mode": "linux-experimental", "recovery_console": True,
                         "workspace_profile": "dev"},
        "owner": "tester", "created_at": CREATED_AT, "gpu_lease": "optional",
    }


def refused_record(root: Path, state: Path, record: dict[str, Any], reason: str, label: str) -> None:
    for name, attempt in (
        ("the registry's validation", lambda: validate_machine_record(copy.deepcopy(record))),
        ("a creation", lambda: create_machine(copy.deepcopy(record), state_home=state)),
        ("the projection", lambda: project_vm_spec(root, copy.deepcopy(record))),
        ("a written projection", lambda: write_projected_vm_spec(root, copy.deepcopy(record))),
    ):
        try:
            attempt()
        except ContractError as error:
            require(reason in str(error), f"contract 3: {name} refuses {label} for another reason: {error}")
        else:
            raise AssertionError(f"contract 3: {name} takes {label}")
    require(not state.exists(), f"contract 3: the refused record of {label} left {sorted(state.rglob('*'))}")
    require(not (root / "vm-specs/.generated").exists(), f"contract 3: {label} left a generated spec")


def check_records() -> None:
    validator = schema_validate.RepositoryValidator(ROOT)
    validator.valid_domains = validator.domains()
    schema = validator.load_yaml(ROOT / "schemas/machine-record.v1.yml")
    require(schema["optional"].get("gpu_lease") == {"type": "str", "enum": ["optional"]}
            and "gpu_lease" not in schema["fields"],
            "contract 3: the record schema does not take gpu_lease: optional as an optional key")

    with tempfile.TemporaryDirectory(prefix="hyperlab-lease-record-") as temporary:
        root, state = Path(temporary) / "repository", Path(temporary) / "state"
        root.mkdir()
        repository(root, image=manifest(sha256=PINNED_SHA, source_sha256=PINNED_SHA))

        good = lease_record()
        require(validate_machine_record(copy.deepcopy(good)) == good
                and project_vm_spec(root, good)["gpu_lease"] == "optional",
                "contract 3: a vfio record with the lease is refused")

        standard = {**good, "device_capability": "standard", "gpu_handoff_profile": None,
                    "presentation": {**good["presentation"], "looking_glass_mode": "disabled"}}
        without = {key: value for key, value in standard.items() if key != "gpu_lease"}
        require(validate_machine_record(copy.deepcopy(without)) == without,
                "contract 3: the standard record is not valid before it carries the lease")
        refused_record(root, state, standard, "standard Machine cannot carry gpu_lease",
                       "the lease on a standard Machine")

        for value in NOT_A_LEASE:
            label = f"the lease on the value {value!r}"
            refused_record(root, state, {**good, "gpu_lease": value},
                           "Machine gpu_lease must be optional or absent", label)
            validator.result.errors.clear()
            validator.check_document(root / "lease-03.yml", {**good, "gpu_lease": value}, schema)
            require(any("gpu_lease" in error for error in validator.result.errors),
                    f"contract 3: the record schema takes {label}")
        validator.result.errors.clear()
        validator.check_document(root / "lease-03.yml", good, schema)
        require(validator.result.errors == [], f"contract 3: the record schema refuses the lease: {validator.result.errors}")


def before_record(machine_id: str, device: str) -> dict[str, Any]:
    vfio = device == "vfio"
    record: dict[str, Any] = {
        "schema_version": 1, "id": machine_id, "display_name": "Before the lease",
        "template": {"id": "workstation-fixture", "version": "1.0"},
        "image": {"id": DEV_IMAGE, "sha256": PINNED_SHA},
        "lifecycle": "permanent", "device_capability": device,
        "gpu_handoff_profile": "dev" if vfio else None, "network_profile": "dev",
        "resources": {"memory_mb": 8192, "vcpus": 4, "disk_gib": 100},
        "presentation": {"looking_glass_mode": "linux-experimental" if vfio else "disabled",
                         "recovery_console": True, "workspace_profile": "dev"},
        "owner": "tester", "created_at": CREATED_AT,
    }
    if vfio:
        record["purpose"] = "A Machine made before any lease"
    return record


def check_unchanged() -> None:
    with tempfile.TemporaryDirectory(prefix="hyperlab-lease-before-") as temporary:
        root = Path(temporary)
        repository(root, image=manifest(sha256=PINNED_SHA, source_sha256=PINNED_SHA))
        for machine_id, expected in BEFORE.items():
            path = write_projected_vm_spec(root, before_record(machine_id, machine_id.removeprefix("before-")))
            written = (root / path).read_bytes()
            if written != expected.encode("utf-8"):
                text = written.decode("utf-8", errors="backslashreplace")
                lines = itertools.zip_longest(text.splitlines(keepends=True), expected.splitlines(keepends=True))
                first = next((f"line {number} is {now!r}, expected {before!r}"
                              for number, (now, before) in enumerate(lines, 1) if now != before), "invalid UTF-8")
                raise AssertionError(
                    f"contract 4: {machine_id} no longer projects the bytes it projected before the lease: {first}")

    templates = sorted((ROOT / "templates").glob("*.yml"))
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    require(sorted(entries) == sorted(path.stem for path in templates),
            "contract 4: the catalogue does not offer every checked-in Template")
    for path in templates:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        problems = gate(document, manifest(document["image"]))
        require(problems == [], f"contract 4: {path.name} does not pass the gate: {problems}")
        if not entries[path.stem]["ready"]:
            continue
        # A Machine has the lease only from a Template that offers it.
        record = made(ROOT, path.stem, "lease-check-01")
        require(("gpu_lease" in record)
                is ("gpu_lease" in document and record["device_capability"] == "vfio"),
                f"contract 4: a Machine of {path.name} and its Template disagree on the lease")


def check_duplicates() -> None:
    with tempfile.TemporaryDirectory(prefix="hyperlab-lease-duplicates-") as temporary:
        root = Path(temporary)
        state = root / "state"
        template = workstation(gpu_lease="optional")
        repository(root, template)
        template_path = root / f"templates/{template['id']}.yml"
        image_path = root / f"images/{DEV_IMAGE}.yml"

        def make() -> dict[str, Any]:
            return made(root, template["id"], "lease-duplicate", **VFIO)

        record = make()
        record_path = create_machine(record, state_home=state)
        readers = {"catalogue": lambda: template_catalog(root), "materialization": make}
        image_readers = {**readers, "projection": lambda: project_vm_spec(root, record)}
        # Insert a repeat in the YAML itself. The valid value comes last
        # so a reader that silently overwrites the first one would pass it.
        for path, key, value, conflict, attempts in (
            (template_path, "gpu_lease", "optional", "required", readers),
            (image_path, "standard", "true", "false", image_readers),
            (image_path, "vfio", "true", "false", image_readers),
            (record_path, "gpu_lease", "optional", "required",
             {"registry": lambda: read_machine(record["id"], state_home=state)}),
        ):
            original = path.read_text(encoding="utf-8")
            indent = "  " if path == image_path else ""
            line = f"{indent}{key}: {value}\n"
            require(original.count(line) == 1, f"contract 5: missing unique {key} in {path.name}")
            for first in (conflict, value):
                repeated = f"{indent}{key}: {first}\n" + line
                path.write_text(original.replace(line, repeated), encoding="utf-8")
                for reader, attempt in attempts.items():
                    try:
                        attempt()
                    except (ContractError, Unavailable) as error:
                        require(f"duplicate key {key!r}" in str(error),
                                f"contract 5: {reader} refuses {path.name} for another reason: {error}")
                    else:
                        raise AssertionError(f"contract 5: {reader} takes {key} twice in {path.name} ({first}, {value})")
            path.write_text(original, encoding="utf-8")

        # Two merges whose keys do not overlap: no key of the resulting
        # mapping is repeated, only the merge key itself.
        original = image_path.read_text(encoding="utf-8")
        start = original.index("supports:\n")
        after = original.index("\n", start) + 1
        while original[after:].startswith("  "):
            after = original.index("\n", after) + 1
        rest = "".join(f"  {key}: {str(value).lower()}\n" for key, value in manifest()["supports"].items()
                       if key not in ("standard", "vfio"))
        parts = ("{standard: true}", "{vfio: true}")
        double = "supports:\n" + "".join(f"  <<: {part}\n" for part in parts) + rest
        # The same repeat one level down, where only the merge itself reads it.
        nested = f"supports:\n  <<: {{{', '.join(f'<<: {part}' for part in parts)}}}\n{rest}"
        for text in (double, nested):
            changed = original[:start] + text + original[after:]
            require(yaml.safe_load(changed) == manifest(), f"contract 5: the merge is not the manifest: {text}")
            image_path.write_text(changed, encoding="utf-8")
            for reader, attempt in image_readers.items():
                try:
                    attempt()
                except ContractError as error:
                    require("duplicate key '<<'" in str(error),
                            f"contract 5: {reader} refuses the merge for another reason: {error}")
                else:
                    raise AssertionError(f"contract 5: {reader} takes the merge key twice: {text!r}")
        image_path.write_text(original, encoding="utf-8")


def check_default_profile() -> None:
    reason = "Template defaults must say gpu_handoff_profile, null for a standard default"
    standard = {"device_capability": "standard"}
    for template, request in (
        (without_gpu(), {}),
        (workstation(gpu_lease="optional"), {}),
        (workstation(gpu_lease="optional"), VFIO),
        # The device chosen does not excuse the Template: here the default is
        # vfio, and the Machine asked for would never read the profile.
        (workstation(gpu_lease="optional",
                     defaults={"device_capability": "vfio", "gpu_handoff_profile": "dev"}), standard),
    ):
        label = f"{template['defaults']} with {request}"
        missing = copy.deepcopy(template)
        del missing["defaults"]["gpu_handoff_profile"]
        require(validator_errors(missing) == [
            f"templates/{template['id']}.yml: defaults.gpu_handoff_profile is required"],
            f"contract 6: the schema's answer without the profile: {validator_errors(missing)}")
        refusal = catalogue(missing, manifest())
        require(refusal == reason, f"contract 6: the catalogue's answer without the profile, {label}: {refusal!r}")
        with tempfile.TemporaryDirectory(prefix="hyperlab-lease-profile-") as temporary:
            root = Path(temporary)
            repository(root, missing)
            try:
                made(root, template["id"], "profile-01", **request)
            except ContractError as error:
                require(str(error) == reason, f"contract 6: a creation, {label}, is refused for another reason: {error}")
            else:
                raise AssertionError(f"contract 6: a Machine is made without the default profile, {label}")
            # With the key back, a null included, the same request is served.
            write_yaml(root / f"templates/{template['id']}.yml", template)
            record = made(root, template["id"], "profile-01", **request)
            require(record["gpu_handoff_profile"] == request.get("gpu_handoff_profile"),
                    f"contract 6: {label} records the profile {record['gpu_handoff_profile']!r}")


def main() -> int:
    check_gate()
    check_machines()
    check_records()
    check_unchanged()
    check_duplicates()
    check_default_profile()
    print("GPU lease Template contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
