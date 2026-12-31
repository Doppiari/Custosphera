#!/usr/bin/env python3
"""C10 Machine Factory schema contract."""

from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import schema_validate  # noqa: E402

sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.errors import ContractError  # noqa: E402
from hyperlabctl.machine_factory import materialize_machine, template_catalog  # noqa: E402


def write_yaml(path: Path, payload: dict) -> None:
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def verify_minimum_disk(
    validator: schema_validate.RepositoryValidator,
    schema: dict,
    template: dict,
    arch: dict,
) -> None:
    """The smallest useful disk: a whole number from 1 to 2048, or absent.

    The schema and the factory's catalogue answer alike, so a value the
    committed schema refuses is not taken for a default at run time.
    """

    absent = object()
    cases = [
        (absent, True), (1, True), (100, True), (2048, True),
        (0, False), (-1, False), (2049, False), (True, False),
        (100.0, False), ("100", False), (None, False), ([100], False),
    ]

    for value, accepted in cases:
        document = copy.deepcopy(template)
        if value is not absent:
            document["minimum_disk_gib"] = value
        label = "no value" if value is absent else repr(value)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("images", "templates"):
                (root / name).mkdir()
            path = root / "templates/development-workstation.yml"
            write_yaml(root / "images/arch.yml", arch)
            write_yaml(path, document)

            validator.result.errors.clear()
            validator.check_document(path, document, schema)
            require(
                (not validator.result.errors) is accepted,
                f"the schema's answer to minimum_disk_gib {label} is wrong: "
                + repr(validator.result.errors),
            )

            try:
                entry, reason = template_catalog(root)[0], ""
            except ContractError as exc:
                entry, reason = None, str(exc)
            require(
                (entry is not None) is accepted
                and (accepted or "minimum_disk_gib" in reason),
                f"the factory's answer to minimum_disk_gib {label} is wrong: {reason or entry}",
            )

    validator.result.errors.clear()


def verify_draft_reason(
    validator: schema_validate.RepositoryValidator,
    schema: dict,
    template: dict,
    arch: dict,
) -> None:
    """A draft says what it waits for, and the catalogue repeats it.

    The schema wants the sentence from every draft and from no ready
    Template. The factory reads a draft without one, so that it can still
    be listed, and refuses a value that is not one line of text.
    """

    absent = object()
    reason = "Waits for the arch image to be captured and sealed in the Workbench."
    not_built = {"status": "not-built", "sha256": None}
    no_digest = {"status": "sealed", "sha256": None}
    refused = object()
    must = "Template draft_reason must be one line of text"

    # status, draft_reason, image change, the schema's refusal, the
    # catalogue's blocked_reason (or its refusal).
    cases = (
        ("draft", reason, not_built, None, f"{reason} Image arch: not built."),
        ("draft", reason, no_digest, None, f"{reason} Image arch: not sealed."),
        ("draft", reason, {}, None, reason),
        ("draft", absent, {}, "a draft Template needs a draft_reason", "Template is not ready"),
        ("draft", absent, not_built, "a draft Template needs a draft_reason",
         "Template is not ready. Image arch: not built."),
        ("ready", absent, {}, None, None),
        ("ready", absent, not_built, "requires a sealed image", "Image arch: not built"),
        ("ready", absent, no_digest, "requires a sealed image", "Image arch: not sealed"),
        ("ready", reason, {}, "a ready Template cannot carry a draft_reason",
         (refused, "a ready Template cannot carry a draft_reason")),
        ("draft", None, {}, "draft_reason is null", (refused, must)),
        ("draft", "", {}, "draft_reason must be at least 1", (refused, must)),
        ("draft", "Two\nlines.", {}, "does not match", (refused, must)),
        ("draft", ["Waits."], {}, "draft_reason must be str", (refused, must)),
        # The schema's pattern takes these; its validator holds the reason to
        # the factory's rule too, so what it passes the catalogue can load.
        ("draft", "Waits for\tthe image.", {}, must, (refused, must)),
        ("draft", "Waits for the image\x1b.", {}, must, (refused, must)),
        # Text the schema does not take as a sentence is still text to show.
        ("draft", "waits", {}, "does not match", "waits"),
    )

    for status, value, image_change, schema_says, expected in cases:
        document = {**copy.deepcopy(template), "status": status}
        if value is not absent:
            document["draft_reason"] = value
        image = {**copy.deepcopy(arch), **image_change}
        label = f"a {status} Template with draft_reason " + ("absent" if value is absent else repr(value))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("images", "templates"):
                (root / name).mkdir()
            path = root / "templates/development-workstation.yml"
            write_yaml(root / "images/arch.yml", image)
            write_yaml(path, document)

            validator.result.errors.clear()
            validator.check_document(path, document, schema)
            validator.validate_template_policy(path, document, {"arch": image})
            errors = list(validator.result.errors)
            require(
                errors == [] if schema_says is None else any(schema_says in error for error in errors),
                f"the schema's answer to {label}: {errors}, expected {schema_says!r}",
            )

            try:
                answer = template_catalog(root)[0]
            except ContractError as exc:
                require(isinstance(expected, tuple) and expected[1] in str(exc),
                        f"the catalogue refused {label}: {exc}")
                continue
            require(not isinstance(expected, tuple), f"the catalogue accepted {label}")
            require(answer["blocked_reason"] == expected and answer["ready"] is (expected is None),
                    f"the catalogue's reason for {label}: {answer['blocked_reason']!r}, not {expected!r}")

    validator.result.errors.clear()


def verify_ready_sizes(template: dict, arch: dict) -> None:
    """Every ready size, on the 2 GiB image, without and with the field.

    The fixture offers `minimum` too, which no ready Template does.
    """

    today = {
        "minimum": {"memory_mb": 2048, "vcpus": 2, "disk_gib": 2},
        "balanced": {"memory_mb": "auto", "vcpus": 4, "disk_gib": 20},
        "performance": {"memory_mb": "auto", "vcpus": 6, "disk_gib": 40},
    }

    for asked in (None, 1, 30, 100):
        document = copy.deepcopy(template)
        if asked is not None:
            document["minimum_disk_gib"] = asked

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("images", "templates"):
                (root / name).mkdir()
            write_yaml(root / "images/arch.yml", arch)
            write_yaml(root / "templates/development-workstation.yml", document)

            for profile, values in today.items():
                expected = {**values, "disk_gib": max(values["disk_gib"], asked or 0)}
                record = materialize_machine(
                    root,
                    template_id="development-workstation",
                    machine_id="sizes-01",
                    owner="tester",
                    created_at="2026-09-30T20:00:00Z",
                    resource_profile=profile,
                )
                require(
                    record["resources"] == expected,
                    f"{profile} with minimum_disk_gib {asked}: "
                    f"{record['resources']}, not {expected}",
                )


def main() -> int:
    validator = schema_validate.RepositoryValidator(ROOT)
    validator.valid_domains = validator.domains()

    template_schema = validator.load_yaml(
        ROOT / "schemas/template.v1.yml"
    )
    machine_schema = validator.load_yaml(
        ROOT / "schemas/machine-record.v1.yml"
    )

    arch = validator.load_yaml(ROOT / "images/arch.yml")

    require(
        arch.get("status") == "sealed"
        and isinstance(arch.get("sha256"), str),
        "Arch fixture must expose a sealed digest",
    )

    template = {
        "schema_version": 1,
        "id": "development-workstation",
        "display_name": "Development Workstation",
        "version": "1.0",
        "status": "ready",
        "class": "workstation",
        "image": "arch",
        "lifecycles": {
            "permanent": True,
            "disposable": True,
        },
        "device_capabilities": {
            "standard": True,
            "vfio": True,
        },
        "gpu_handoff_profiles": {
            "clean": False,
            "dev": True,
            "dirty": True,
            "lab": True,
        },
        "network_allowlist": [
            "dev",
        ],
        "resource_profiles": {
            "minimum": True,
            "balanced": True,
            "performance": True,
            "custom": True,
        },
        "presentation": {
            "looking_glass_mode": "linux-experimental",
            "recovery_console": True,
            "workspace_profile": "development-blue",
        },
        "defaults": {
            "lifecycle": "permanent",
            "device_capability": "standard",
            "gpu_handoff_profile": None,
            "network_profile": "dev",
            "resource_profile": "balanced",
        },
    }

    machine = {
        "schema_version": 1,
        "id": "development-01",
        "display_name": "Development 01",
        "template": {
            "id": "development-workstation",
            "version": "1.0",
        },
        "image": {
            "id": "arch",
            "sha256": arch["sha256"],
        },
        "lifecycle": "permanent",
        "device_capability": "vfio",
        "gpu_handoff_profile": "dev",
        "network_profile": "services",
        "resources": {
            "memory_mb": 16384,
            "vcpus": 4,
            "disk_gib": 100,
        },
        "presentation": {
            "looking_glass_mode": "linux-experimental",
            "recovery_console": True,
            "workspace_profile": "development-blue",
        },
        "owner": "tester",
        "created_at": "2026-09-30T20:00:00Z",
        "purpose": "Machine Factory contract fixture",
    }

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        template_path = root / "development-workstation.yml"
        machine_path = root / "development-01.yml"

        write_yaml(template_path, template)
        write_yaml(machine_path, machine)

        validator.result.errors.clear()
        validator.check_document(
            template_path,
            template,
            template_schema,
        )
        validator.validate_template_policy(
            template_path,
            template,
            {"arch": arch},
        )

        require(
            not validator.result.errors,
            "valid Template rejected: "
            + repr(validator.result.errors),
        )

        verify_minimum_disk(validator, template_schema, template, arch)
        verify_draft_reason(validator, template_schema, template, arch)
        verify_ready_sizes(template, arch)

        validator.result.errors.clear()
        validator.check_document(
            machine_path,
            machine,
            machine_schema,
        )

        require(
            not validator.result.errors,
            "valid Machine intent rejected: "
            + repr(validator.result.errors),
        )

        require(
            machine["network_profile"] == "services"
            and machine["device_capability"] == "vfio",
            "services/VFIO independence drifted",
        )

        forbidden = {
            "state": "running",
            "trust": "dev",
            "provenance": "dev",
            "gpu_owner": "development-01",
            "transport_available": True,
        }

        for field, value in forbidden.items():
            invalid = copy.deepcopy(machine)
            invalid[field] = value

            validator.result.errors.clear()
            validator.check_document(
                machine_path,
                invalid,
                machine_schema,
            )

            require(
                any(
                    field in error
                    and "not in schema" in error
                    for error in validator.result.errors
                ),
                f"Machine record accepted runtime authority field {field}",
            )

    print("C10 Machine Factory schema contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
