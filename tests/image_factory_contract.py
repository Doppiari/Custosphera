#!/usr/bin/env python3
"""Host-independent contracts for M5 acquisition, receipts and guest provenance."""
from __future__ import annotations

import grp
import hashlib
import json
import os
import pwd
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from qcow2_header_contract import create_qcow2

ROOT = Path(__file__).resolve().parents[1]
IMAGE_PLAN = ROOT / "tools/image_plan.py"
IMAGE_INSPECT = ROOT / "tools/image_inspect.py"
RECEIPT_GUARD = ROOT / "tools/image_receipt_guard.py"
PREPARE = ROOT / "roles/image_factory/tasks/prepare.yml"
VALIDATE = ROOT / "roles/image_factory/tasks/validate.yml"
SETTINGS = ROOT / "group_vars/all/image-factory.yml"
DEFAULTS = ROOT / "roles/image_factory/defaults/main.yml"
LG_BUILD = "B7-263-g0140a3f6fb"
GIB = 1024 * 1024 * 1024
CLAIM = "image_factory_claims_guest_agent"
CLAIMING_LINUX = ["image_factory_plan.os_family == 'linux'", f"{CLAIM} | bool"]
NO_NETWORK = "stand-in: the package cannot be installed, the mirrors do not answer"


def run(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, input=stdin, text=True, capture_output=True, check=False)


def write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fake_qemu_img(root: Path) -> Path:
    script = root / "qemu-img"
    script.write_text(
        """#!/usr/bin/env python3
import json
import pathlib
import sys

command = sys.argv[1]
path = pathlib.Path(sys.argv[-1])
if command == "info":
    size = 128 if "win11" in path.name else 20
    payload = {"format": "qcow2", "virtual-size": size * 1024 * 1024 * 1024}
    if "backed" in path.name:
        payload["backing-filename"] = "/unsafe/base.qcow2"
    if "wrong-size" in path.name:
        payload["virtual-size"] = 1
    print(json.dumps(payload))
    raise SystemExit(0)
if command == "check":
    raise SystemExit(1 if "broken" in path.name else 0)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def base_manifest(image_id: str, *, windows: bool) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": image_id,
        "display_name": image_id,
        "os_family": "windows" if windows else "linux",
        "os_variant": "win11" if windows else "debian12",
        "version": "fixture",
        "format": "qcow2",
        "status": "not-built",
        "sha256": None,
        "private": windows,
        "contains_personal_data": windows,
        "generalized": not windows,
        "instance_policy": "singleton" if windows else "multiple",
        "source_type": "local" if windows else "official-cloud",
        "source_url": None,
        "source_checksum_url": None,
        "filename": f"{image_id}.qcow2",
        "virtual_size_gib": 128 if windows else 20,
        "minimum_size_gib": 80 if windows else 8,
        "min_memory_mb": 6144 if windows else 2048,
        "supports": {
            "standard": True,
            "vfio": windows,
            "cloud_init": not windows,
            "qemu_guest_agent": True,
        },
        "requires": {"uefi": True, "secure_boot": windows, "tpm2": windows},
        "defaults": {
            "lifecycle": "permanent",
            "device_profile": "vfio" if windows else "standard",
            "network_profile": "clean" if windows else "dev",
        },
        "network_allowlist": ["clean"] if windows else ["dev", "lab"],
        "licensing": {"redistributable": not windows},
        "looking_glass_host_build_required": LG_BUILD if windows else None,
        "looking_glass_host_build_observed": None,
    }


def image_plan(
    root: Path,
    manifest: Path,
    store: Path,
    operation: str,
    *,
    source_url: str = "",
    source_sha256: str = "",
    local_source: str = "",
    observed_build: str = "",
) -> subprocess.CompletedProcess[str]:
    return run(
        sys.executable,
        str(IMAGE_PLAN),
        "--root",
        str(root),
        "--manifest",
        str(manifest),
        "--store",
        str(store),
        "--operation",
        operation,
        "--source-url",
        source_url,
        "--source-sha256",
        source_sha256,
        "--local-source",
        local_source,
        "--looking-glass-observed-build",
        observed_build,
    )


def receipt_for(plan: dict[str, Any], artifact_sha: str, source_basename: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": plan["id"],
        "policy_sha256": plan["policy_sha256"],
        "base_path": plan["base_path"],
        "artifact_sha256": artifact_sha,
        "format": plan["format"],
        "virtual_size_bytes": plan["virtual_size_gib"] * GIB,
        "source_type": plan["source_type"],
        "source_url": None if plan["private"] else plan["source_url"],
        "source_basename": source_basename,
        "source_sha256": plan["source_sha256"],
        "private": plan["private"],
        "looking_glass_host_build_required": plan["looking_glass_host_build_required"],
        "looking_glass_host_build_observed": plan["looking_glass_host_build_observed"],
        "qemu_img_check": "pass",
    }


def test_official_cloud_policy_stability() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "images").mkdir()
        store = root / "store"
        manifest_path = root / "images/debian.yml"
        manifest = base_manifest("debian", windows=False)
        write_yaml(manifest_path, manifest)
        source = root / "debian.qcow2"
        source.write_bytes(b"official fixture")
        source_hash = sha256(source)
        url = "https://downloads.example.invalid/debian.qcow2"

        prepared = image_plan(
            root,
            manifest_path,
            store,
            "prepare",
            source_url=url,
            source_sha256=source_hash,
        )
        assert prepared.returncode == 0, prepared.stderr
        plan = json.loads(prepared.stdout)
        assert plan["source_url"] == url
        assert plan["source_basename"] == "debian.qcow2"
        assert plan["local_source"] is None

        manifest["status"] = "sealed"
        manifest["sha256"] = source_hash
        manifest["source_url"] = url
        manifest["source_sha256"] = source_hash
        write_yaml(manifest_path, manifest)
        validated = image_plan(root, manifest_path, store, "validate")
        assert validated.returncode == 0, validated.stderr
        sealed_plan = json.loads(validated.stdout)
        assert sealed_plan["policy_sha256"] == plan["policy_sha256"]

        insecure = image_plan(
            root,
            manifest_path,
            store,
            "prepare",
            source_url="http://downloads.example.invalid/debian.qcow2",
            source_sha256=source_hash,
        )
        assert insecure.returncode == 2 and "HTTPS" in insecure.stderr


def test_private_local_policy_and_receipt() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "images").mkdir()
        store = root / "store"
        manifest_path = root / "images/win11clean.yml"
        manifest = base_manifest("win11clean", windows=True)
        write_yaml(manifest_path, manifest)
        source = root / "private-workshop-output.qcow2"
        create_qcow2(source, size_gib=128)
        source_hash = sha256(source)
        qemu_img = fake_qemu_img(root)

        prepared = image_plan(
            root,
            manifest_path,
            store,
            "prepare",
            source_sha256=source_hash,
            local_source=str(source),
            observed_build=LG_BUILD,
        )
        assert prepared.returncode == 0, prepared.stderr
        plan = json.loads(prepared.stdout)
        assert plan["private"] is True
        assert plan["local_source"] == str(source)

        base = Path(plan["base_path"])
        base.parent.mkdir(parents=True)
        base.write_bytes(source.read_bytes())
        receipt_path = Path(plan["receipt_path"])
        write_yaml(receipt_path, receipt_for(plan, source_hash, source.name))

        prepared_guard = run(
            sys.executable,
            str(RECEIPT_GUARD),
            "--receipt",
            str(receipt_path),
            "--base",
            str(base),
            "--qemu-img",
            str(qemu_img),
            "--mode",
            "prepared",
            stdin=json.dumps(plan),
        )
        assert prepared_guard.returncode == 0, prepared_guard.stderr

        manifest["status"] = "sealed"
        manifest["sha256"] = source_hash
        manifest["source_sha256"] = source_hash
        manifest["looking_glass_host_build_observed"] = LG_BUILD
        write_yaml(manifest_path, manifest)
        validated = image_plan(root, manifest_path, store, "validate")
        assert validated.returncode == 0, validated.stderr
        sealed_plan = json.loads(validated.stdout)
        assert sealed_plan["policy_sha256"] == plan["policy_sha256"]
        assert sealed_plan["local_source"] is None

        sealed_guard = run(
            sys.executable,
            str(RECEIPT_GUARD),
            "--receipt",
            str(receipt_path),
            "--base",
            str(base),
            "--qemu-img",
            str(qemu_img),
            "--mode",
            "sealed",
            stdin=json.dumps(sealed_plan),
        )
        assert sealed_guard.returncode == 0, sealed_guard.stderr

        leaked = receipt_for(plan, source_hash, source.name)
        leaked["local_source"] = str(source)
        write_yaml(receipt_path, leaked)
        refused = run(
            sys.executable,
            str(RECEIPT_GUARD),
            "--receipt",
            str(receipt_path),
            "--base",
            str(base),
            "--qemu-img",
            str(qemu_img),
            "--mode",
            "prepared",
            stdin=json.dumps(plan),
        )
        assert refused.returncode == 2 and "host-local source path" in refused.stderr


def test_plan_refusals() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "images").mkdir()
        store = root / "store"
        source = root / "candidate.qcow2"
        source.write_bytes(b"fixture")
        source_hash = sha256(source)
        manifest_path = root / "images/win11clean.yml"
        manifest = base_manifest("win11clean", windows=True)
        write_yaml(manifest_path, manifest)

        missing_build = image_plan(
            root,
            manifest_path,
            store,
            "prepare",
            source_sha256=source_hash,
            local_source=str(source),
        )
        assert missing_build.returncode == 2 and "host-build evidence" in missing_build.stderr

        inside_store = store / "candidate.qcow2"
        inside_store.parent.mkdir(parents=True)
        inside_store.write_bytes(b"fixture")
        refused = image_plan(
            root,
            manifest_path,
            store,
            "prepare",
            source_sha256=sha256(inside_store),
            local_source=str(inside_store),
            observed_build=LG_BUILD,
        )
        assert refused.returncode == 2 and "outside the managed image store" in refused.stderr

        validate_with_path = image_plan(
            root,
            manifest_path,
            store,
            "validate",
            source_sha256=source_hash,
            local_source=str(source),
            observed_build=LG_BUILD,
        )
        assert validate_with_path.returncode == 2 and "must not depend" in validate_with_path.stderr

        manifest["source_type"] = "official-iso"
        write_yaml(manifest_path, manifest)
        refused = image_plan(
            root,
            manifest_path,
            store,
            "prepare",
            source_sha256=source_hash,
            local_source=str(source),
            observed_build=LG_BUILD,
        )
        assert refused.returncode == 2 and "workshop input" in refused.stderr

        outside_manifest = root / "outside.yml"
        write_yaml(outside_manifest, manifest)
        refused = image_plan(
            root,
            outside_manifest,
            store,
            "prepare",
            source_sha256=source_hash,
            local_source=str(source),
            observed_build=LG_BUILD,
        )
        assert refused.returncode == 2 and "below images" in refused.stderr


def test_qcow2_inspection() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        qemu_img = fake_qemu_img(root)
        good = root / "debian.qcow2"
        create_qcow2(good, size_gib=20)
        result = run(
            sys.executable,
            str(IMAGE_INSPECT),
            "--path",
            str(good),
            "--qemu-img",
            str(qemu_img),
            "--expected-format",
            "qcow2",
            "--expected-size-gib",
            "20",
        )
        assert result.returncode == 0, result.stderr
        evidence = json.loads(result.stdout)
        assert evidence["sha256"] == sha256(good)
        assert evidence["qemu_img_check"] == "pass"

        backed = root / "backed.qcow2"
        backed.write_bytes(good.read_bytes())
        refused = run(
            sys.executable,
            str(IMAGE_INSPECT),
            "--path",
            str(backed),
            "--qemu-img",
            str(qemu_img),
            "--expected-format",
            "qcow2",
            "--expected-size-gib",
            "20",
        )
        assert refused.returncode == 2 and "backing file" in refused.stderr

        symlink = root / "redirect.qcow2"
        symlink.symlink_to(good)
        refused = run(
            sys.executable,
            str(IMAGE_INSPECT),
            "--path",
            str(symlink),
            "--qemu-img",
            str(qemu_img),
            "--expected-format",
            "qcow2",
            "--expected-size-gib",
            "20",
        )
        assert refused.returncode == 2 and "non-symlink" in refused.stderr


def test_role_structure() -> None:
    role = ROOT / "roles/image_factory"
    main = (role / "tasks/main.yml").read_text(encoding="utf-8")
    prepare = (role / "tasks/prepare.yml").read_text(encoding="utf-8")
    validate = (role / "tasks/validate.yml").read_text(encoding="utf-8")
    receipt = (role / "templates/receipt.yml.j2").read_text(encoding="utf-8")
    guest_main = (ROOT / "roles/guest/tasks/main.yml").read_text(encoding="utf-8")
    guest_base = (ROOT / "roles/guest/tasks/verify-base.yml").read_text(encoding="utf-8")
    bricks = yaml.safe_load((ROOT / "group_vars/all/bricks.yml").read_text(encoding="utf-8"))

    parrot = yaml.safe_load((ROOT / "images/parrot.yml").read_text(encoding="utf-8"))

    assert main.index("Build the deterministic image factory plan without side effects") < main.index(
        "Inspect committed and transient image transaction paths"
    )
    assert main.index("Refuse a partial image transaction") < main.index("Prepare the selected image transaction")
    assert "--operation" in main
    assert "checksum: \"sha256:{{ image_factory_plan.source_sha256 }}\"" in prepare
    assert "remote_src: true" in prepare
    assert "Validate an already-prepared image instead of replacing it" in prepare
    assert prepare.index("Acquire the per-image factory lock") < prepare.index("Download the pinned official cloud image")
    assert "image_factory_plan.base_path" in prepare
    assert "failed new image transaction" in prepare
    owns = prepare.index('image_factory_new_transaction: "{{ image_factory_transaction_clean }}"')
    assert owns < prepare.index("- name: Prepare a new image transaction")
    assert "when: image_factory_new_transaction\n" in prepare
    assert "when: image_factory_transaction_clean" not in prepare, (
        "the commit flips image_factory_transaction_clean, which would skip the "
        "post-commit validation and the lock release"
    )
    assert "image_factory_new_transaction:" not in prepare[owns + 1:], "the ownership copy must not change"
    assert "local_source" not in receipt
    assert "source_sha256" in receipt
    assert parrot["source_type"] == "local"
    assert parrot["source_url"] is None
    assert "ISO itself is never" in parrot["notes"]
    assert "image_factory_plan.manifest_status" in validate
    assert "source_sha256={{ image_factory_plan.source_sha256 }}" in validate

    assert bricks["brick_requires"]["image_factory"] == ["image_store"]
    assert bricks["brick_requires"]["guest"] == ["image_factory", "network_domains"]
    assert "Verify the sealed base before any operation that depends on it" in guest_main
    assert guest_main.index("Verify the sealed base before any operation that depends on it") < guest_main.index(
        "Install lifecycle dependencies after every read-only gate"
    )
    assert "guest_image_receipt_guard_tool" in guest_base
    assert "--mode\n      - sealed" in guest_base
    assert guest_base.index("Rebuild the immutable image provenance plan") < guest_base.index(
        "Refuse a mutable, misplaced or changed sealed base"
    )

    guest_base_tasks = yaml.safe_load(guest_base)
    read_only_commands = {
        task["name"]: task
        for task in guest_base_tasks
        if "ansible.builtin.command" in task
    }
    for task_name in (
        "Rebuild the immutable image provenance plan",
        "Verify the Windows workshop receipt before guest operations",
        "Resolve the sealed base path as the kernel would",
        "Verify the committed base against its M5 provenance receipt",
        "Inspect sealed qcow2 metadata independently",
    ):
        assert read_only_commands[task_name]["check_mode"] is False


def load_tasks(path: Path) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def walk(tasks: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Every task, the ones inside a block, a rescue or an always included, in file order."""
    for task in tasks:
        yield task
        for section in ("block", "rescue", "always"):
            yield from walk(task.get(section, []))


def conditions(task: dict[str, Any]) -> list[str]:
    when = task.get("when", [])
    return when if isinstance(when, list) else [when]


def package_module(task: dict[str, Any]) -> str | None:
    """The module of a task that installs or removes packages, or None for any
    other task. A command, a shell, a raw or a script task that names pacman
    is one of them: the program does what the module does."""
    for key, arguments in task.items():
        module = key.rsplit(".", 1)[-1]
        if module in {"pacman", "package"}:
            return key
        if module in {"command", "shell", "raw", "script"}:
            given = arguments if isinstance(arguments, dict) else {"cmd": arguments}
            said = [given.get("cmd"), given.get("_raw_params"), *(given.get("argv") or [])]
            if any("pacman" in re.findall(r"[\w.+-]+", str(part)) for part in said if part is not None):
                return key
    return None


def one(tasks: list[dict[str, Any]], what: str, matches: Any) -> dict[str, Any]:
    found = [task for task in tasks if matches(task)]
    assert len(found) == 1, f"{len(found)} tasks {what}, not one: {[task.get('name') for task in found]}"
    return found[0]


def argv(task: dict[str, Any]) -> list[str]:
    command = task.get("ansible.builtin.command", {})
    return command.get("argv", []) if isinstance(command, dict) else []


def claim_reading(tasks: list[dict[str, Any]], where: str) -> dict[str, Any]:
    return one(tasks, f"of {where} read the guest agent claim",
               lambda task: CLAIM in task.get("ansible.builtin.set_fact", {}))


def inspection_block(validate: list[dict[str, Any]]) -> dict[str, Any]:
    return one(validate, "of validate.yml look inside the image for the guest agent",
               lambda task: any("{{ image_factory_guest_agent_tool }}" in argv(inner)
                                for inner in task.get("block", [])))


def new_transaction(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    return one(tasks, "of prepare.yml hold the new image transaction", lambda task: "block" in task)


def inspector_installation(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    return one(list(walk(tasks)), "of prepare.yml install a package", lambda task: package_module(task) is not None)


def test_inspector_installed_before_acquisition() -> None:
    """Validation looks inside a Linux image that claims the guest agent, after
    the commit, and removes a base it cannot look into. What it looks with is
    installed before anything is acquired, and for those images only."""
    role = {path.name: load_tasks(path) for path in sorted((ROOT / "roles/image_factory/tasks").glob("*.yml"))}
    installing = [name for name, tasks in role.items() for task in walk(tasks) if package_module(task)]
    assert installing == ["prepare.yml"], f"the role installs packages in {installing}, not once and while preparing"

    tasks = role["prepare.yml"]
    install = inspector_installation(tasks)
    owner = new_transaction(tasks)
    assert conditions(owner) == ["image_factory_new_transaction"]
    siblings = owner["block"]
    assert any(task is install for task in siblings), (
        "the installation is inside a block of the transaction: a failure there has a lock to release or a "
        "rollback to run"
    )

    order = list(walk(tasks))

    def position(what: str, matches: Any) -> int:
        task = one(order, f"of prepare.yml {what}", matches)
        return next(number for number, other in enumerate(order) if other is task)

    at = position("install a package", lambda task: task is install)
    free = position("refuse a store without free space", lambda task: any(
        "image_factory_required_free_bytes" in line for line in task.get("ansible.builtin.assert", {}).get("that", [])))
    later = {
        "the receipt and lock roots": position(
            "create the receipt and lock roots",
            lambda task: task.get("ansible.builtin.file", {}).get("state") == "directory"),
        "the lock": position(
            "take the image lock",
            lambda task: argv(task) == ["{{ image_factory_mkdir_bin }}", "{{ image_factory_plan.lock_path }}"]),
        "the download": position("download the image", lambda task: "ansible.builtin.get_url" in task),
        "the copy": position("copy the image", lambda task: "ansible.builtin.copy" in task),
    }
    assert free < at, "the installation comes before the free space refusal"
    late = [what for what, number in later.items() if number < at]
    assert not late, f"the installation comes after {late}"

    validate = role["validate.yml"]
    read, judged = claim_reading(siblings, "the new transaction"), claim_reading(validate, "validate.yml")
    assert next(number for number, task in enumerate(order) if task is read) < at, (
        "the claim is read after the installation that depends on it"
    )

    def reading(task: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        return conditions(task), {key: " ".join(value.split())
                                  for key, value in task["ansible.builtin.set_fact"].items()}

    assert reading(read) == reading(judged), "preparation and validation read the guest agent claim differently"
    assert conditions(install) == conditions(inspection_block(validate)) == CLAIMING_LINUX, (
        f"the installation runs when {conditions(install)}, not for the images validation looks into"
    )
    # No check_mode, failed_when or ignore_errors: in check mode the module
    # only predicts, and outside it a failure stops the run.
    assert set(install) == {"name", "when", "community.general.pacman"}, sorted(install)
    assert install["community.general.pacman"] == {
        "name": "{{ image_factory_guestfish_package }}", "state": "present"}, install["community.general.pacman"]

    settings = yaml.safe_load(SETTINGS.read_text(encoding="utf-8"))
    names = list(settings)
    assert settings["image_factory_guestfish_bin"] == "/usr/bin/guestfish"
    assert settings.get("image_factory_guestfish_package") == "libguestfs", (
        "the package that owns /usr/bin/guestfish on Arch Linux is libguestfs"
    )
    assert names.index("image_factory_guestfish_package") == names.index("image_factory_guestfish_bin") + 1, (
        "the package is not named beside the program it provides"
    )


def tree(directory: Path) -> list[tuple[str, bool, int]]:
    return sorted((str(path.relative_to(directory)), path.is_dir(), 0 if path.is_dir() else path.stat().st_size)
                  for path in directory.rglob("*"))


class Bench:
    """Tasks of the role under ansible-playbook, with one inventory host for each image.

    Every host has its own repository root, manifest, source and image store
    below a temporary directory. The plan is the one tools/image_plan.py
    builds; the variables are the role's own defaults and group variables.
    Only `df` is a stand-in, so that the size of the temporary filesystem
    does not decide the run.
    """

    def __init__(self, base: Path) -> None:
        self.base = base
        self.hosts: dict[str, dict[str, Any]] = {}
        self.stores: dict[str, tuple[Path, list[tuple[str, bool, int]]]] = {}
        base.mkdir()
        (base / "ansible.cfg").touch()
        df = base / "df"
        df.write_text(f"#!{sys.executable}\nprint('Avail')\nprint(1 << 60)\n", encoding="utf-8")
        df.chmod(0o755)
        self.extra = {
            "ansible_python_interpreter": sys.executable,
            "image_factory_repository_root": str(ROOT),
            "image_factory_df_bin": str(df),
            "image_factory_base_group": grp.getgrgid(os.getegid()).gr_name,
        }

    def image(self, host: str, *, windows: bool = False, claims_agent: bool = True) -> dict[str, Any]:
        """A local import of one image, planned for an empty store. Returns the plan."""
        root = self.base / host
        store = root / "store"
        for directory in ("cache", "state", "bases/linux", "bases/windows"):
            (store / directory).mkdir(parents=True)
        manifest = base_manifest(host, windows=windows)
        manifest["source_type"] = "local"
        manifest["supports"]["qemu_guest_agent"] = claims_agent
        manifest_path = root / f"images/{host}.yml"
        write_yaml(manifest_path, manifest)
        source = root / "source.qcow2"
        create_qcow2(source, size_gib=manifest["virtual_size_gib"])
        planned = image_plan(root, manifest_path, store, "prepare", source_sha256=sha256(source),
                             local_source=str(source), observed_build=LG_BUILD if windows else "")
        assert planned.returncode == 0, planned.stderr
        plan = json.loads(planned.stdout)
        self.hosts[host] = {
            "hyperlab_root": str(store),
            "image_factory_plan": plan,
            "image_factory_transaction_complete": False,
            "image_factory_transaction_clean": True,
        }
        self.stores[host] = (store, tree(store))
        return plan

    def run(self, tasks: list[dict[str, Any]], *, check: bool = False) -> dict[str, list[tuple[str, dict[str, Any]]]]:
        """For every host, each task that reached it with its answer, in order."""
        if os.geteuid() != 0:
            # Without root a task that gives a file to root stops at its chown.
            # The files go to this account, so that a list that reaches a write
            # is judged by what it wrote.
            mine = {"owner": pwd.getpwuid(os.geteuid()).pw_name, "group": grp.getgrgid(os.getegid()).gr_name}
            for task in walk(tasks):
                for arguments in task.values():
                    if isinstance(arguments, dict):
                        arguments.update({key: name for key, name in mine.items() if arguments.get(key) == "root"})
        files = {
            "inventory.yml": {"all": {"hosts": self.hosts}},
            "extra.json": self.extra,
            "play.yml": [{"hosts": "all", "connection": "local", "gather_facts": False,
                          "vars_files": [str(SETTINGS), str(DEFAULTS)], "tasks": tasks}],
        }
        for name, content in files.items():
            (self.base / name).write_text(json.dumps(content), encoding="utf-8")
        result = subprocess.run(
            ["ansible-playbook", "-i", "inventory.yml", "-e", "@extra.json", *(["--check"] if check else []),
             "play.yml"],
            cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, check=False,
            env={**os.environ, "ANSIBLE_CONFIG": str(self.base / "ansible.cfg"),
                 "ANSIBLE_STDOUT_CALLBACK": "ansible.posix.json",
                 "ANSIBLE_LOCAL_TEMP": str(self.base / "local"), "ANSIBLE_REMOTE_TEMP": str(self.base / "remote")})
        try:
            report = json.loads(result.stdout[result.stdout.index("{"):])
        except ValueError:
            raise AssertionError(f"ansible-playbook gave no report: {result.stdout}\n{result.stderr}") from None
        return {host: [(entry["task"]["name"], entry["hosts"][host])
                       for entry in report["plays"][0]["tasks"] if host in entry["hosts"]]
                for host in self.hosts}

    def written(self, host: str) -> list[tuple[str, bool, int]]:
        """What the store of a host holds now and did not hold when it was planned."""
        store, before = self.stores[host]
        return [entry for entry in tree(store) if entry not in before]


def ran(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [name for name, answer in events if not answer.get("skipped")]


def failed(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [name for name, answer in events if answer.get("failed")]


def preparation_without_mirrors() -> tuple[list[dict[str, Any]], str, list[str], str]:
    """prepare.yml with its package step replaced by one that fails.

    Returns the tasks, the name of that step, the names of the tasks before
    it and the name of the check mode prediction.
    """
    tasks = load_tasks(PREPARE)
    install = inspector_installation(tasks)
    order = list(walk(tasks))
    before = [task["name"] for task in order[:next(number for number, task in enumerate(order) if task is install)]]
    prediction = one(new_transaction(tasks)["block"], "of the new transaction predict it in check mode",
                     lambda task: "ansible.builtin.debug" in task)["name"]
    del install[package_module(install)]
    install["ansible.builtin.fail"] = {"msg": NO_NETWORK}
    return tasks, install["name"], before, prediction


def test_failed_installation_leaves_the_store_untouched() -> None:
    """A host that cannot reach its mirrors stops before the lock, the staging
    file and the base exist, with nothing to roll back."""
    with tempfile.TemporaryDirectory() as td:
        tasks, install, before, _ = preparation_without_mirrors()
        bench = Bench(Path(td) / "import")
        plan = bench.image("claims")
        events = bench.run(tasks)["claims"]
        assert failed(events) == [install], (
            f"an import without mirrors failed at {failed(events)}, not only at {install!r}"
        )
        assert dict(events)[install].get("msg") == NO_NETWORK, dict(events)[install]
        early = [name for name in ran(events) if name not in (*before, install)]
        assert not early, f"these tasks ran in an import that could not install its inspector: {early}"
        assert not bench.written("claims"), (
            f"an import that could not install its inspector left {bench.written('claims')} in the store"
        )
        for key in ("lock_path", "cache_new_path", "base_new_path", "base_path", "receipt_new_path",
                    "receipt_path"):
            assert not Path(plan[key]).exists(), f"{key} exists after an import that could not install its inspector"
        assert not Path(plan["lock_path"]).parent.exists(), "the lock root was created before the installation"

        # Check mode reaches the step, where the real module only predicts,
        # and the images validation does not look into never reach it.
        tasks, install, _, prediction = preparation_without_mirrors()
        preview = Bench(Path(td) / "preview")
        preview.image("claims")
        preview.image("plain", claims_agent=False)
        preview.image("windows", windows=True)
        answers = preview.run(tasks, check=True)
        assert failed(answers["claims"]) == [install], (
            f"check mode does not reach the installation for an image that claims the agent: {ran(answers['claims'])}"
        )
        for host, image in (("plain", "a Linux image that claims no agent"), ("windows", "a Windows image")):
            assert not failed(answers[host]), f"the preview of {image} failed at {failed(answers[host])}"
            assert install not in ran(answers[host]), f"{image} installs the inspector of Linux guest agents"
            assert prediction in ran(answers[host]), f"the preview of {image} stops before its prediction"
        for host in answers:
            assert not preview.written(host), f"check mode left {preview.written(host)} in the store of {host}"


def test_validation_installs_nothing_and_refuses_without_guestfish() -> None:
    """Validation changes nothing on the host: without guestfish it refuses,
    and the claim is never taken on trust."""
    validate = load_tasks(VALIDATE)
    installing = [task["name"] for task in walk(validate) if package_module(task)]
    assert not installing, f"validation installs packages: {installing}"

    block = inspection_block(validate)
    inner = block["block"]
    probe = one(inner, "of the inspection look for guestfish",
                lambda task: task.get("ansible.builtin.stat", {}).get("path") == "{{ image_factory_guestfish_bin }}")
    refusal = one(inner, "of the inspection refuse a missing guestfish",
                  lambda task: "ansible.builtin.assert" in task and "ignore_errors" not in task
                  and "failed_when" not in task and not conditions(task)
                  and set(task["ansible.builtin.assert"]["that"]) == {
                      f"{probe.get('register')}.stat.exists", f"{probe.get('register')}.stat.executable"})
    look = one(inner, "of the inspection open the image", lambda task: "{{ image_factory_guest_agent_tool }}" in argv(task))
    places = [next(number for number, task in enumerate(inner) if task is wanted) for wanted in (probe, refusal, look)]
    assert places == sorted(places), "the image is opened before guestfish is required"

    with tempfile.TemporaryDirectory() as td:
        bench = Bench(Path(td) / "validate")
        for host in ("missing", "not-a-program"):
            plan = bench.image(host)
            Path(plan["base_path"]).write_bytes(b"qcow2 fixture")
            bench.hosts[host]["fixture_guestfish"] = str(bench.base / host / "guestfish")
        (bench.base / "not-a-program/guestfish").write_text("#!/bin/sh\n", encoding="utf-8")
        (bench.base / "not-a-program/guestfish").chmod(0o644)
        bench.extra["image_factory_guestfish_bin"] = "{{ fixture_guestfish }}"
        answers = bench.run([claim_reading(validate, "validate.yml"), block])
        for host, events in answers.items():
            assert failed(events) == [refusal["name"]], (
                f"validation with guestfish {host} failed at {failed(events)}, not only at its refusal"
            )
            message = dict(events)[refusal["name"]].get("msg", "")
            assert bench.hosts[host]["fixture_guestfish"] in message and "install libguestfs" in message, message
            assert look["name"] not in ran(events), f"the image was opened with guestfish {host}"


def main() -> int:
    tests = [
        test_official_cloud_policy_stability,
        test_private_local_policy_and_receipt,
        test_plan_refusals,
        test_qcow2_inspection,
        test_role_structure,
        test_inspector_installed_before_acquisition,
        test_failed_installation_leaves_the_store_untouched,
        test_validation_installs_nothing_and_refuses_without_guestfish,
    ]
    for test in tests:
        test()
    print("image factory contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
