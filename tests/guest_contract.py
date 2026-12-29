#!/usr/bin/env python3
"""Host-independent structural and mutation tests for the M4 guest brick."""
from __future__ import annotations

import base64
import configparser
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import site
import stat
import subprocess
import sys
import tempfile
import time
import types
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "tools/guest_plan.py"
VFIO_PLAN = ROOT / "tools/vfio_plan.py"
MEMORY = ROOT / "tools/guest_memory.py"
XML_CONTRACT = ROOT / "tools/guest_xml_contract.py"
STATE_GUARD = ROOT / "tools/guest_state_guard.py"
VFIO_REGISTRY = ROOT / "tools/vfio_registry.py"
GUEST_LOCK = ROOT / "roles/guest/files/guest-lock.py"
LOCK_KEYS = ("lock_path", "registry_lock_path", "capacity_lock_path", "gpu_lock_path")
LG_BUILD = "B7-263-g0140a3f6fb"


def run(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, input=stdin, text=True, capture_output=True, check=False)


def write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def standard_fixture(root: Path) -> tuple[Path, Path]:
    (root / "images").mkdir()
    (root / "vm-specs").mkdir()
    store = root / "store"
    base = store / "bases/linux/debian.qcow2"
    base.parent.mkdir(parents=True)
    base.write_bytes(b"sealed synthetic base\n")
    manifest = {
        "schema_version": 1,
        "id": "debian",
        "display_name": "Debian fixture",
        "os_family": "linux",
        "os_variant": "debian12",
        "version": "fixture",
        "format": "qcow2",
        "status": "sealed",
        "sha256": hashlib.sha256(base.read_bytes()).hexdigest(),
        "private": False,
        "contains_personal_data": False,
        "generalized": True,
        "instance_policy": "multiple",
        "source_type": "local",
        "source_url": None,
        "source_checksum_url": None,
        "filename": "debian.qcow2",
        "virtual_size_gib": 20,
        "minimum_size_gib": 8,
        "min_memory_mb": 2048,
        "supports": {"standard": True, "vfio": False, "cloud_init": True, "qemu_guest_agent": True},
        "requires": {"uefi": True, "secure_boot": False, "tpm2": False},
        "defaults": {"lifecycle": "permanent", "device_profile": "standard", "network_profile": "dev"},
        "network_allowlist": ["dev", "lab"],
        "licensing": {"redistributable": True},
        "looking_glass_host_build_required": None,
    }
    spec = {
        "schema_version": 1,
        "name": "debian-test",
        "image": "debian",
        "lifecycle": "disposable",
        "device_profile": "standard",
        "network_profile": "lab",
        "resources": {"memory_mb": "auto", "vcpus": 2, "disk_gib": None},
        "memory_overcommit": False,
        "autostart": False,
        "qemu_guest_agent": True,
        "looking_glass": False,
        "clipboard": False,
        "shared_folders": False,
        "usb_allowlist": [],
        "owner": "sid",
        "purpose": "fixture",
        "tags": ["test"],
    }
    spec_path = root / "vm-specs/debian-test.yml"
    write_yaml(root / "images/debian.yml", manifest)
    write_yaml(spec_path, spec)
    return spec_path, store


def vfio_fixture(root: Path) -> tuple[Path, Path, Path, dict[str, Any], dict[str, int]]:
    (root / "images").mkdir()
    (root / "vm-specs").mkdir()
    store = root / "store"
    base = store / "bases/windows/win11clean.qcow2"
    base.parent.mkdir(parents=True)
    base.write_bytes(b"sealed synthetic Windows base\n")
    manifest = {
        "schema_version": 1,
        "id": "win11clean",
        "display_name": "Windows fixture",
        "os_family": "windows",
        "os_variant": "win11",
        "version": "fixture",
        "format": "qcow2",
        "status": "sealed",
        "sha256": hashlib.sha256(base.read_bytes()).hexdigest(),
        "private": True,
        "contains_personal_data": True,
        "generalized": False,
        "instance_policy": "singleton",
        "source_type": "local",
        "source_url": None,
        "source_checksum_url": None,
        "filename": "win11clean.qcow2",
        "virtual_size_gib": 128,
        "minimum_size_gib": 80,
        "min_memory_mb": 6144,
        "supports": {"standard": True, "vfio": True, "cloud_init": False, "qemu_guest_agent": True},
        "requires": {"uefi": True, "secure_boot": True, "tpm2": True},
        "defaults": {"lifecycle": "permanent", "device_profile": "vfio", "network_profile": "clean"},
        "network_allowlist": ["clean"],
        "licensing": {"redistributable": False},
        "looking_glass_host_build_required": LG_BUILD,
    }
    spec = {
        "schema_version": 1,
        "name": "win11clean-test",
        "image": "win11clean",
        "lifecycle": "permanent",
        "device_profile": "vfio",
        "network_profile": "clean",
        "resources": {"memory_mb": "auto", "vcpus": 6, "disk_gib": None},
        "memory_overcommit": False,
        "autostart": False,
        "qemu_guest_agent": True,
        "looking_glass": True,
        "looking_glass_mode": "windows",
        "clipboard": True,
        "shared_folders": False,
        "usb_allowlist": [],
        "owner": "sid",
        "purpose": "VFIO fixture",
        "tags": ["windows", "vfio"],
        "benchmark": "unigine-valley",
    }
    report = {
        "host_profile": "nitro-3060",
        "vfio_ids": ["10de:2520", "10de:228e"],
        "vfio_devices": [
            {"id": "10de:2520", "pci": "01:00.0"},
            {"id": "10de:228e", "pci": "01:00.1"},
        ],
        "gpu_pci": "01:00.0",
        "gpu_audio_pci": "01:00.1",
        "cpu_threads": 8,
    }
    profiles = {
        "nitro-3060": {
            "vfio_ids": ["10de:2520", "10de:228e"],
            "memory": {
                "host_reserved_mb": 2048,
                "host_headroom_mb": 3072,
                "qemu_overhead_per_domain_mb": 512,
                "services_reserved_mb": 0,
                "vfio_fixed_overhead_mb": 256,
                "max_auto_memory_mb": 6144,
                "standard_overcommit_ratio": 1.0,
            },
            "cpu_pinning": {
                "host_cpu_threads": 8,
                "plans": {
                    "4": {
                        "vcpu_pins": [2, 6, 3, 7],
                        "emulator_cpus": [0, 4],
                        "iothread_cpus": [1, 5],
                        "topology": {
                            "sockets": 1, "dies": 1, "cores": 2, "threads": 2
                        },
                    },
                    "6": {
                        "vcpu_pins": [1, 5, 2, 6, 3, 7],
                        "emulator_cpus": [0, 4],
                        "iothread_cpus": [0, 4],
                        "topology": {
                            "sockets": 1, "dies": 1, "cores": 3, "threads": 2
                        },
                    },
                },
            },
        }
    }
    trust = {"clean": 3, "dev": 2, "dirty": 1, "lab": 0}
    spec_path = root / "vm-specs/win11clean-test.yml"
    report_path = root / "hardware-profile.yml"
    write_yaml(root / "images/win11clean.yml", manifest)
    write_yaml(spec_path, spec)
    write_yaml(report_path, report)
    return spec_path, store, report_path, profiles, trust


def build_plan(root: Path, spec: Path, store: Path) -> dict[str, Any]:
    result = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def build_vfio_plan(plan: dict[str, Any], report: Path, profiles: dict[str, Any], trust: dict[str, int],
                    build: str = LG_BUILD) -> subprocess.CompletedProcess[str]:
    return run(
        sys.executable,
        str(VFIO_PLAN),
        "--report", str(report),
        "--profiles-file", str(ROOT / "group_vars/all/hardware.yml"),
        "--profiles-json", json.dumps(profiles),
        "--trust-levels-json", json.dumps(trust),
        "--looking-glass-build", build,
        "--looking-glass-device", "/dev/kvmfr0",
        "--looking-glass-shm-mb", "64",
        "--spice-host", "127.0.0.1",
        "--spice-port", "5900",
        stdin=json.dumps(plan),
    )


def test_standard_plan() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec, store = standard_fixture(root)
        plan = build_plan(root, spec, store)
        second = build_plan(root, root / "vm-specs/debian-test.yml", store)
        assert second["uuid"] == plan["uuid"]
        assert second["mac"] == plan["mac"]
        assert plan["device_profile"] == "standard"
        assert plan["looking_glass"] is False
        assert plan["looking_glass_mode"] is None
        # A lock below the store would outlive the boot that took it.
        assert {key: plan[key] for key in LOCK_KEYS} == {
            "lock_path": "/run/hyperlab-guest-locks/vm-debian-test.lock",
            "registry_lock_path": "/run/hyperlab-guest-locks/registry.lock",
            "capacity_lock_path": "/run/hyperlab-guest-locks/capacity.lock",
            "gpu_lock_path": "/run/hyperlab-guest-locks/gpu.lock",
        }, "a lifecycle lock left /run"

        manifest_path = root / "images/debian.yml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["status"] = "not-built"
        manifest["sha256"] = None
        write_yaml(manifest_path, manifest)
        refused = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))
        assert refused.returncode == 2 and "not sealed" in refused.stderr

        manifest["status"] = "sealed"
        manifest["sha256"] = hashlib.sha256((store / "bases/linux/debian.qcow2").read_bytes()).hexdigest()
        write_yaml(manifest_path, manifest)
        data = yaml.safe_load(spec.read_text())
        data["device_profile"] = "vfio"
        write_yaml(spec, data)
        refused = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))
        assert refused.returncode == 2 and "does not support vfio" in refused.stderr

        data["device_profile"] = "standard"
        data["shared_folders"] = True
        write_yaml(spec, data)
        refused = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))
        assert refused.returncode == 2 and "shared folders" in refused.stderr

        outside = root / "outside.yml"
        shutil.copy(spec, outside)
        refused = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(outside), "--store", str(store))
        assert refused.returncode == 2 and "below vm-specs" in refused.stderr


def test_vfio_plan() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec, store, report, profiles, trust = vfio_fixture(root)
        plan = build_plan(root, spec, store)
        result = build_vfio_plan(plan, report, profiles, trust)
        assert result.returncode == 0, result.stderr
        vfio = json.loads(result.stdout)
        assert vfio["gpu"]["bdf"] == "0000:01:00.0"
        assert vfio["audio"]["bdf"] == "0000:01:00.1"
        assert vfio["trust_level"] == 3
        assert vfio["looking_glass_shm_bytes"] == 64 * 1024 * 1024
        assert vfio["looking_glass_mode"] == "windows"
        assert vfio["spice_port"] == 5900
        assert vfio["cpu_pinning"]["enabled"] is True
        assert [item["cpuset"] for item in vfio["cpu_pinning"]["vcpu_pins"]] == [
            "1", "5", "2", "6", "3", "7"
        ]
        assert vfio["cpu_pinning"]["emulator_cpuset"] == "0,4"
        assert vfio["cpu_pinning"]["iothread_cpuset"] == "0,4"

        data = yaml.safe_load(spec.read_text())
        data["gpu_handoff_profile"] = "clean"
        data["network_profile"] = "lab"
        write_yaml(spec, data)
        manifest_path = root / "images/win11clean.yml"
        manifest_data = yaml.safe_load(manifest_path.read_text())
        manifest_data["network_allowlist"] = ["clean", "lab"]
        write_yaml(manifest_path, manifest_data)
        refused = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))
        assert refused.returncode == 2 and "ranks above network lab" in refused.stderr, refused.stderr
        data["network_profile"] = "clean"
        data.pop("gpu_handoff_profile")
        write_yaml(spec, data)

        mismatch = build_vfio_plan(plan, report, profiles, trust, build="B7-999-g0123456789")
        assert mismatch.returncode == 2 and "differs" in mismatch.stderr

        report_data = yaml.safe_load(report.read_text())
        report_data["gpu_audio_pci"] = "02:00.1"
        report_data["vfio_devices"][1]["pci"] = "02:00.1"
        write_yaml(report, report_data)
        split = build_vfio_plan(plan, report, profiles, trust)
        assert split.returncode == 2 and "share one PCI slot" in split.stderr

        spec_data = yaml.safe_load(spec.read_text())
        spec_data["autostart"] = True
        write_yaml(spec, spec_data)
        refused = run(sys.executable, str(PLAN), "--root", str(root), "--spec", str(spec), "--store", str(store))
        assert refused.returncode == 2 and "cannot autostart" in refused.stderr


def template_env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(ROOT / "roles/guest/templates")),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    env.filters.update({"bool": bool, "to_json": json.dumps})
    return env


class UniqueKeyLoader(yaml.SafeLoader):
    """A YAML loader that refuses a mapping with a repeated key."""


def _unique_mapping(loader: UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    seen: set[Any] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        assert key not in seen, f"duplicate YAML key {key!r} on line {key_node.start_mark.line + 1}"
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def load_unique(text: str) -> Any:
    return yaml.load(text, Loader=UniqueKeyLoader)  # noqa: S506 - a SafeLoader subclass


def test_inspect_transaction() -> None:
    """Render the role's observations, report and clean gate at each cut in a permanent clone."""
    from ansible.parsing.dataloader import DataLoader
    from ansible.template import Templar

    loader = DataLoader()
    role = ROOT / "roles/guest"
    main = loader.load_from_file(str(role / "tasks/main.yml"), trusted_as_template=True)
    inspect = loader.load_from_file(str(role / "tasks/inspect.yml"), trusted_as_template=True)
    report, = [task for task in main if task.get("when") == "guest_operation == 'inspect'"]
    assert len(report["block"]) == 5, (
        "inspect must list the domains, confirm its reading, report, check the expectation and end the host")
    listing, confirm, show, gate, _ = report["block"]
    assert set(listing) == {"name", "ansible.builtin.command", "register", "changed_when", "failed_when",
                            "check_mode"}, listing
    assert set(confirm) == {"name", "ansible.builtin.assert"}, confirm
    assert set(show) == {"name", "ansible.builtin.debug"}, show
    assert set(gate) == {"name", "when", "ansible.builtin.assert"}, gate
    assertion = gate["ansible.builtin.assert"]
    # Both an unknown name and a connection error can give dominfo status 1.
    down = "error: failed to connect to the hypervisor"
    could_not = f"Cannot inspect debian-test. Failed to list libvirt domains: {down}"
    conflict = "Cannot inspect debian-test. The libvirt domain list disagrees with dominfo."
    for dominfo, listed, lines, stderr, refusal in [
        (1, 0, ["other", ""], "", None),
        (1, 0, [], "", None),
        (1, 0, ["debian-test-2", "a-debian-test", ""], "", None),
        (0, 0, ["other", " debian-test ", ""], "", None),
        (1, 1, [], down, could_not),
        (0, 1, [], down, could_not),
        (1, 0, ["debian-test", ""], "", conflict),
        (0, 0, ["other", ""], "", conflict),
        (0, 0, ["debian-test", "debian-test"], "", conflict),
    ]:
        templar = Templar(loader=loader, variables={
            "guest_plan": {"name": "debian-test"}, "guest_domain_defined": dominfo == 0,
            listing["register"]: {"rc": listed, "stdout_lines": lines, "stderr": stderr}})
        passed = all(templar.evaluate_conditional(condition)
                     for condition in confirm["ansible.builtin.assert"]["that"])
        assert passed == (refusal is None), (dominfo, listed, lines)
        if refusal is not None:
            actual = templar.template(confirm["ansible.builtin.assert"]["fail_msg"])
            assert actual == refusal, (dominfo, listed, lines, actual)
    default = load_unique((role / "defaults/main.yml").read_text())["guest_inspect_expect"]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec, store = standard_fixture(root)
        write_yaml(spec, {**load_unique(spec.read_text()), "lifecycle": "permanent"})
        plan = build_plan(root, spec, store)

    seed = {plan[key] for key in ("seed_dir", "seed_user_data", "seed_meta_data", "seed_image")}
    committed = seed | {plan["disk_path"]}
    defined = committed | {plan["xml_path"]}
    complete = defined | {plan["state_path"]}
    staging = plan["disk_path"] + ".new"
    paths = complete | {staging, plan["seed_image"] + ".new", plan["nvram_path"], plan["tpm_path"]}
    cases = [
        ("empty", set(), False, "clean"),
        ("during clone", seed | {staging}, False, "partial"),
        ("disk committed", committed, False, "partial"),
        ("defined before state", defined, True, "partial"),
        ("before first boot", complete, True, "complete"),
        ("after first boot", complete | {plan["nvram_path"]}, True, "complete"),
        ("domain alone", set(), True, "partial"),
        *((path, {path}, False, "partial") for path in sorted(paths)),
    ]
    for label, present, domain, classification in cases:
        facts: dict[str, Any] = {
            "guest_plan": plan, "guest_dominfo": {"rc": 0 if domain else 1, "stdout": ""},
            "guest_domstate": {"stdout": "shut off"}, "guest_network_info": {"rc": 1},
        }
        for task in inspect:
            templar = Templar(loader=loader, variables=facts)
            if "ansible.builtin.stat" in task:
                path = templar.template(task["ansible.builtin.stat"]["path"])
                observed = {"exists": True, "path": path} if path in present else {"exists": False}
                facts[task["register"]] = {"stat": observed}
            if "ansible.builtin.set_fact" in task:
                facts.update(templar.template(task["ansible.builtin.set_fact"]))

        # A misspelt or mistyped expectation is refused, never read as "no expectation".
        for expect in (default, "clean", "claen", "partial", True, None):
            templar = Templar(loader=loader, variables={**facts, "guest_inspect_expect": expect})
            message = templar.template(show["ansible.builtin.debug"]["msg"])
            assert message["name"] == plan["name"], (label, message)
            assert message["classification"] == classification, (label, message)
            assert message["domain_defined"] is domain, (label, message)
            assert sorted(message["paths"]) == sorted(present), (label, message)
            refused = templar.evaluate_conditional(gate["when"]) and not all(
                templar.evaluate_conditional(condition) for condition in assertion["that"])
            known = isinstance(expect, str) and expect in ("", "clean")
            assert refused == (not known or (expect == "clean" and classification != "clean")), (label, expect)
            if refused:
                reason = (f"guest_inspect_expect must be clean or empty, not {json.dumps(expect)}" if not known
                          else "debian-test has a complete transaction in the image store"
                          if classification == "complete"
                          else "The creation of debian-test was cut off: the image store holds part of it")
                actual = templar.template(assertion["fail_msg"])
                assert actual == reason, (label, expect, actual)


def run_playbook(tmp: Path, playbook: list[dict[str, Any]], extra_vars: dict[str, Any],
                 *options: str, inventory: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run one playbook with the real ansible-playbook on this host only."""
    argv, environment = playbook_invocation(tmp, playbook, extra_vars, *options, inventory=inventory)
    return subprocess.run(argv, cwd=tmp, env=environment, text=True, capture_output=True, check=False)


def playbook_invocation(tmp: Path, playbook: list[dict[str, Any]], extra_vars: dict[str, Any],
                        *options: str, inventory: Path | None = None) -> tuple[list[str], dict[str, str]]:
    """The argv and environment run_playbook uses, for a run kept in the background."""
    executable = shutil.which("ansible-playbook")
    assert executable is not None, "ansible-playbook is required for guest runtime fixtures"
    path = tmp / f"playbook-{len(list(tmp.glob('playbook-*.yml')))}.yml"
    write_yaml(path, playbook)  # type: ignore[arg-type]
    variables = tmp / f"{path.stem}-vars.json"
    variables.write_text(json.dumps(extra_vars), encoding="utf-8")
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp),
        # CI installs Ansible with pip --user. A private HOME must not move
        # its Python packages to an empty user site in the fixture.
        "PYTHONUSERBASE": site.getuserbase(),
        "LC_ALL": "C.UTF-8",
        "ANSIBLE_CONFIG": str(ROOT / "ansible.cfg"),
        "ANSIBLE_HOME": str(tmp / "ansible-home"),
        "ANSIBLE_LOCAL_TEMP": str(tmp / "ansible-local"),
        "ANSIBLE_REMOTE_TEMP": str(tmp / "ansible-remote"),
        "ANSIBLE_RETRY_FILES_ENABLED": "false",
        "ANSIBLE_NOCOLOR": "1",
    }
    argv = [str(Path(executable).absolute()), "-i", str(inventory) if inventory else "localhost,",
            "-e", f"@{variables}", *options, str(path)]
    return argv, environment


CLOSE_ROLE = ROOT / "roles/guest_access_close"
AGENT_CONF = "/etc/qemu/qemu-ga.conf"
AGENT_RESTART = ["systemctl", "restart", "qemu-guest-agent.service"]


def tree(directory: Path) -> dict[str, tuple[int, int, int, bytes | str]]:
    """Every path below a directory with its type, mode, size, modification time and content."""
    found: dict[str, tuple[int, int, int, bytes | str]] = {}
    for path in sorted(directory.rglob("*")):
        status = path.lstat()
        content: bytes | str = (path.read_bytes() if stat.S_ISREG(status.st_mode)
                                else os.readlink(path) if stat.S_ISLNK(status.st_mode) else b"")
        found[str(path.relative_to(directory))] = (status.st_mode, status.st_size, status.st_mtime_ns, content)
    return found


def checkout_fixture(checkout: Path) -> None:
    """What the role's schema validation reads of a checkout, without any bytecode cache."""
    without_caches = shutil.ignore_patterns("__pycache__", ".generated")
    for directory in ("schemas", "images", "templates", "vm-specs", "tools/hyperlabctl/hyperlabctl"):
        shutil.copytree(ROOT / directory, checkout / directory, ignore=without_caches)
    for file in ("tests/schema_validate.py", "tools/schema_select.py", "tools/guest_store_guard.py",
                 "group_vars/all/networks.yml", "group_vars/all/looking-glass.yml"):
        (checkout / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / file, checkout / file)


def store_fixture(store: Path, *, management: bool) -> None:
    """Lay a store out as the image-store role does; a first creation finds no management directories."""
    layout = load_unique((ROOT / "roles/image_store/defaults/main.yml").read_text())["image_store_layout"]
    directories = [entry["path"] for entry in layout]
    for relative in directories + (["state/vms", "state/domains", "state/locks"] if management else []):
        (store / relative).mkdir(parents=True, exist_ok=True)
    write_yaml(store / "state/layout.yml", {
        "root": str(store), "directories": directories, "administered_by": "root:root",
        "qemu_identity": "qemu:qemu", "swtpm_identity": "swtpm:swtpm",
    })


def test_inspect_run() -> None:
    """Run the role's own tasks as the play does: only inspect stops there, and it writes nothing."""
    role = ROOT / "roles/guest"
    main = load_unique((role / "tasks/main.yml").read_text())
    play, = load_unique((ROOT / "playbooks/vm-inspect.yml").read_text())
    by_name = {task["name"]: task for task in main}
    # Whatever follows the include, under whatever condition it has.
    at, = [index for index, task in enumerate(main) if task.get("ansible.builtin.include_tasks") == "inspect.yml"]
    report = main[at + 1]
    content = ["checksum", "mimetype", "charset", "attributes", "attr_flags", "version"]
    absent = {"rc": 1, "stderr": "error: failed to get domain 'debian-test'"}
    down = {"rc": 1, "stderr": "error: failed to connect to the hypervisor"}
    # label: operation, expectation, management directories, a cut-off clone, dominfo, the domain list
    hosts: dict[str, tuple[str, str, bool, bool, dict[str, Any], dict[str, Any]]] = {
        "report": ("inspect", "", True, True, absent, {"stdout": "other\n\n"}),
        "refuse-cut": ("inspect", "clean", True, True, absent, {"stdout": "\n"}),
        "refuse-unknown": ("inspect", "claen", False, False, absent, {"stdout": "\n"}),
        # A first creation cut off before the role made its directories.
        "first-store": ("inspect", "clean", False, False, absent, {"stdout": "\n"}),
        "libvirt-down": ("inspect", "clean", False, False, down, down),
        "listed-anyway": ("inspect", "clean", False, False, absent, {"stdout": "other\ndebian-test\n\n"}),
        "defined": ("inspect", "", True, True, {"stdout": "Name: debian-test\n"},
                    {"stdout": "debian-test\nother\n\n"}),
        "redirected": ("inspect", "", False, False, absent, {"stdout": "\n"}),
        "missing-root": ("inspect", "clean", False, False, absent, {"stdout": "\n"}),
        "validate": ("validate", "clean", True, True, absent, {"stdout": "\n"}),
        "validate-first-store": ("validate", "", False, False, absent, {"stdout": "\n"}),
    }
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td).resolve()
        checkout = tmp / "checkout"
        checkout_fixture(checkout)
        cases = {}
        stores = {}
        staging = {}
        # One host per case, so one run shows who stops, who is refused and who goes on.
        for label, (operation, expect, management, cut, dominfo, listed) in hosts.items():
            root = tmp / label
            root.mkdir()
            spec, store = standard_fixture(root)
            write_yaml(spec, {**load_unique(spec.read_text()), "lifecycle": "permanent"})
            store_fixture(store, management=management)
            plan = build_plan(root, spec, store)
            staging[label] = plan["disk_path"] + ".new"
            if cut:
                Path(staging[label]).write_bytes(b"a clone cut off before its commit\n")
            stub = write_stub_virsh(root / "stub", {
                "dominfo": [dominfo], "domstate": [{"stdout": "shut off\n"}], "net-info": [{"rc": 1}],
                "list": [listed]})
            cases[label] = {"operation": operation, "expect": expect, "cut": cut, "plan": plan,
                            "virsh": str(stub), "store": str(store)}
            stores[label] = store
        elsewhere = tmp / "elsewhere"
        elsewhere.mkdir()
        (stores["redirected"] / "state/vms").symlink_to(elsewhere)
        (stores["missing-root"] / "nvram").rmdir()
        before = {label: tree(store) for label, store in stores.items()}
        source = tree(checkout)
        inventory = tmp / "inventory.ini"
        inventory.write_text("".join(f"{label}\n" for label in cases), encoding="utf-8")
        result = run_playbook(tmp, [{
            "name": "Inspect with the role's own tasks",
            "hosts": "all",
            "connection": "local",
            "gather_facts": False,
            "environment": play["environment"],
            "module_defaults": play["module_defaults"],
            "vars": {
                "cases": cases,
                "guest_operation": "{{ cases[inventory_hostname].operation }}",
                "guest_inspect_expect": "{{ cases[inventory_hostname].expect }}",
                "guest_plan": "{{ cases[inventory_hostname].plan }}",
                "guest_virsh_bin": "{{ cases[inventory_hostname].virsh }}",
                "hyperlab_root": "{{ cases[inventory_hostname].store }}",
                "guest_python_bin": sys.executable,
                "guest_repository_root": str(checkout),
                "guest_spec": "vm-specs/debian-dev.yml",
                "guest_schema_validator": str(checkout / "tools/schema_select.py"),
                "guest_store_guard_tool": str(checkout / "tools/guest_store_guard.py"),
            },
            "tasks": [
                by_name["Validate the selected VM spec against the repository schema"],
                by_name["Verify managed store paths before inspecting guest-owned artefacts"],
                {"name": "Inspect existing guest-owned state",
                 "ansible.builtin.include_tasks": str(role / "tasks/inspect.yml")},
                {"name": "Require the file's status and nothing read from it",
                 "ansible.builtin.assert": {"that": [
                     "guest_disk_new_stat.stat.exists == cases[inventory_hostname].cut",
                     f"guest_disk_new_stat.stat.keys() | intersect({content!r}) | length == 0",
                 ], "fail_msg": "inspect read more than the file's status"}},
                report,
                {"name": "Reach the lifecycle", "ansible.builtin.fail": {"msg": "reached the lifecycle"}},
            ],
        }], {}, inventory=inventory)
        after = {label: tree(store) for label, store in stores.items()}
        left = tree(checkout)
        asked = {label: stub_calls(tmp / label / "stub") for label in cases}

    decoder = json.JSONDecoder()
    output = result.stdout + result.stderr
    recap = {host: (int(changed), int(failed)) for host, changed, failed in re.findall(
        r"(?m)^([\w-]+)\s+: ok=\d+\s+changed=(\d+)\s+unreachable=0\s+failed=(\d+)\s", result.stdout)}
    assert set(recap) == set(cases), output
    refusals = {}
    for failure in re.finditer(r"(?m)^fatal: \[([\w-]+)\]: FAILED! => ", result.stdout):
        answer = decoder.raw_decode(result.stdout, failure.end())[0]
        refusals[failure[1]] = answer.get("stderr") or answer["msg"]
    assert refusals == {
        "refuse-cut": "The creation of debian-test was cut off: the image store holds part of it",
        "refuse-unknown": 'guest_inspect_expect must be clean or empty, not "claen"',
        "libvirt-down": "Cannot inspect debian-test. Failed to list libvirt domains: "
                        "error: failed to connect to the hypervisor",
        "listed-anyway": "Cannot inspect debian-test. The libvirt domain list disagrees with dominfo.",
        "redirected": "guest store refused: guest management directory state/vms is not a real directory: "
                      f"{stores['redirected']}/state/vms",
        "missing-root": f"guest store refused: managed store directory nvram is missing: {stores['missing-root']}/nvram",
        # Every other operation passes the block and goes on, and still needs its directories.
        "validate": "reached the lifecycle",
        "validate-first-store": "guest store refused: guest management directory is missing: "
                                f"{stores['validate-first-store']}/state/vms",
    }, output
    assert recap == {host: (0, int(host in refusals)) for host in cases}, output
    assert result.returncode == 2, output

    # What a plain run shows the operator, read from the run itself.
    sections = re.split(r"(?m)^TASK \[(.*?)\] \*+$", result.stdout)
    debug, = [task["name"] for task in report["block"] if "ansible.builtin.debug" in task]
    shown = dict(zip(sections[1::2], sections[2::2], strict=True))[debug]
    reports = {answer[1]: decoder.raw_decode(shown, answer.end())[0]["msg"]
               for answer in re.finditer(r"(?m)^ok: \[([\w-]+)\] => ", shown)}

    def expected(label: str, classification: str, *, domain: bool) -> dict[str, Any]:
        return {"name": "debian-test", "classification": classification,
                "paths": [staging[label]] if cases[label]["cut"] else [], "domain_defined": domain}

    assert reports == {
        "report": expected("report", "partial", domain=False),
        "refuse-cut": expected("refuse-cut", "partial", domain=False),
        "refuse-unknown": expected("refuse-unknown", "clean", domain=False),
        "first-store": expected("first-store", "clean", domain=False),
        "defined": expected("defined", "partial", domain=True),
    }, output

    # The questions libvirt was really asked, and about which name.
    dominfo, network, listing = ["dominfo", "debian-test"], ["net-info", "lab"], ["list", "--all", "--name"]
    assert asked == {
        **{label: [dominfo, network, listing] for label in cases},
        "defined": [dominfo, ["domstate", "debian-test"], network, listing],
        "redirected": [], "missing-root": [], "validate-first-store": [],
        "validate": [dominfo, network],
    }, asked

    assert after == before, "inspect changed a store"
    assert all("state/layout.yml" in found for found in before.values()), "the fixture stores are empty"
    assert not any("__pycache__" in path or path.endswith(".pyc") for path in source), "the fixture has caches"
    assert left == source, sorted(set(left) - set(source))


def close_role_agent_conf() -> tuple[list[str], str]:
    """The allowlist and the file guest_access_close writes, from that role."""
    rpcs = yaml.safe_load((CLOSE_ROLE / "defaults/main.yml").read_text())["guest_access_close_agent_rpcs"]
    tasks = yaml.safe_load((CLOSE_ROLE / "tasks/main.yml").read_text())
    copy = next(task for task in tasks
                if task["name"] == "Restrict the QEMU Guest Agent to the calls HyperLab uses")["ansible.builtin.copy"]
    assert copy["dest"] == AGENT_CONF and copy["owner"] == copy["group"] == "root"
    content = Environment(undefined=StrictUndefined, keep_trailing_newline=True).from_string(copy["content"]).render(
        guest_access_close_agent_rpcs=rpcs)
    return rpcs, content


def render_seeds(cases: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Render user-data.j2 through Ansible with the guest role's own defaults."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        out = tmp / "seeds"
        out.mkdir()
        playbook = [{
            "name": "Render guest seeds the way the create operation does",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars_files": [str(ROOT / "roles/guest/defaults/main.yml")],
            "vars": {"guest_repository_root": str(ROOT)},
            "tasks": [{
                "name": "Render one seed",
                "ansible.builtin.copy": {
                    "content": "{{ lookup('ansible.builtin.template', seed_template, template_vars=item.value) }}",
                    "dest": "{{ seed_out }}/{{ item.key }}",
                    "mode": "0600",
                },
                "loop": "{{ seed_cases | dict2items }}",
            }],
        }]
        result = run_playbook(tmp, playbook, {
            "seed_template": str(ROOT / "roles/guest/templates/user-data.j2"),
            "seed_out": str(out),
            "seed_cases": cases,
        })
        assert result.returncode == 0, result.stdout + result.stderr
        return {name: (out / name).read_text(encoding="utf-8") for name in cases}


def seed_case(changes: dict[str, Any], variant: str = "debian12") -> dict[str, Any]:
    """Template variables for one fixture Machine, its plan built by guest_plan.py."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec_path, store = standard_fixture(root)
        manifest_path = root / "images/debian.yml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["os_variant"] = variant
        write_yaml(manifest_path, manifest)
        spec = yaml.safe_load(spec_path.read_text())
        spec.update(changes)
        write_yaml(spec_path, spec)
        plan = build_plan(root, spec_path, store)
    groups = yaml.safe_load((ROOT / "group_vars/all/guest.yml").read_text())["guest_admin_groups"]
    return {
        "guest_plan": plan,
        "guest_resolved_timezone": "Europe/Rome",
        "guest_cloud_init_user": "sid",
        "guest_admin_group": groups[re.sub(r"[0-9.]+$", "", variant)],
        "guest_cloud_init_ssh_public_keys": ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGateFixture gate"],
        "guest_vault_listener": (ROOT / "roles/guest/files/hyperlab-vault-listen.py").read_text(),
    }


def agent_entries(seed: dict[str, Any]) -> tuple[list[dict[str, Any]], list[Any]]:
    files = [item for item in (seed.get("write_files") or []) if item["path"] == AGENT_CONF]
    restarts = [command for command in (seed.get("runcmd") or []) if command == AGENT_RESTART]
    return files, restarts


def test_disposable_seed() -> None:
    """ADR 0018: every disposable boot restores the agent restriction itself."""
    rpcs, content = close_role_agent_conf()
    cases = {
        "arch": seed_case({}, "archlinux"),
        "debian": seed_case({}, "debian12"),
        "fedora": seed_case({}, "fedora44"),
        "permanent": seed_case({"lifecycle": "permanent"}),
        "no-agent": seed_case({"qemu_guest_agent": False}),
    }
    rendered = render_seeds(cases)
    for name in ("arch", "debian", "fedora"):
        text = rendered[name]
        assert text.startswith("#cloud-config\n"), f"{name}: the seed lost its header"
        seed = load_unique(text)
        files, restarts = agent_entries(seed)
        assert len(files) == 1, f"{name}: the disposable seed has no agent restriction"
        entry = files[0]
        assert entry["owner"] == "root:root" and entry["permissions"] == "0644", (
            f"{name}: the agent configuration is not root-owned 0644: {entry}")
        assert "defer" not in entry and "append" not in entry and "encoding" not in entry, (
            f"{name}: the agent configuration is not written whole in the init stage: {entry}")
        assert entry["content"] == content, (
            f"{name}: the seed's agent configuration differs from guest_access_close's:\n{entry['content']}")
        configuration = configparser.ConfigParser(interpolation=None, strict=True)
        configuration.read_string(entry["content"])
        assert configuration.sections() == ["general"]
        allowed = [configuration["general"]["allow-rpcs"].split(",")]
        assert allowed == [rpcs], f"{name}: the seed's allowlist differs from the close role: {allowed}"
        assert "guest-exec" not in allowed[0] and "guest-exec-status" not in allowed[0]
        # write_files runs in cloud-init's init stage and runcmd in its final
        # stage, so the restart reads the file the same boot just wrote. The
        # restart comes first: nothing else in the seed waits for it.
        assert restarts == [AGENT_RESTART] and seed["runcmd"][0] == AGENT_RESTART, (
            f"{name}: the restriction is never activated on this boot: {seed.get('runcmd')}")
        assert seed["users"][0]["sudo"] == "ALL=(ALL:ALL) NOPASSWD:ALL"
        assert seed["users"][0]["lock_passwd"] is True
    for name in ("permanent", "no-agent"):
        seed = load_unique(rendered[name])
        assert "write_files" not in seed and "runcmd" not in seed, (
            f"{name}: a Machine that is not a disposable agent Machine gained boot files")

    # The canonical list is read, never copied: the seed follows the file
    # the guest role points at, and that file is guest_access_close's.
    defaults = yaml.safe_load((ROOT / "roles/guest/defaults/main.yml").read_text())
    assert defaults["guest_disposable_agent_policy_file"] == (
        "{{ guest_repository_root }}/roles/guest_access_close/defaults/main.yml"), "the seed reads another policy"
    with tempfile.TemporaryDirectory() as td:
        other = Path(td) / "policy.yml"
        write_yaml(other, {"guest_access_close_agent_rpcs": ["guest-sync", "guest-ping"]})
        moved = render_seeds({"moved": {**cases["debian"], "guest_disposable_agent_policy_file": str(other)}})
    files, _ = agent_entries(load_unique(moved["moved"]))
    assert files and files[0]["content"].endswith("allow-rpcs=guest-sync,guest-ping\n"), (
        "the seed keeps an allowlist of its own instead of reading the close role's")
    check_allowlist_gate(rpcs)


GATE = "Refuse a disposable seed without the canonical agent allowlist"


def check_allowlist_gate(rpcs: list[str]) -> None:
    """create and reset refuse a seed whose allowlist is not the reviewed shape."""
    main = yaml.safe_load((ROOT / "roles/guest/tasks/main.yml").read_text())
    names = [task.get("name") for task in main]
    gate = main[names.index(GATE)]
    assert gate["when"] == ["guest_operation in ['create', 'reset']", "guest_plan.cloud_init",
                            "guest_plan.lifecycle == 'disposable'", "guest_plan.qemu_guest_agent"]
    assert names.index(GATE) < names.index("Install lifecycle dependencies after every read-only gate"), (
        "the allowlist is checked after a host write")
    candidates: dict[str, Any] = {
        "canonical": rpcs, "widened": rpcs + ["guest-file-write"], "narrowed": rpcs[:-1],
        "empty": [], "string": ",".join(rpcs), "missing": None,
        "guest-exec": rpcs + ["guest-exec"], "guest-exec-status": rpcs + ["guest-exec-status"],
        "duplicate": rpcs + [rpcs[0]], "newline": rpcs + ["guest-ping\nallow-rpcs=guest-exec"],
        "comma": rpcs + ["guest-ping,guest-exec"], "mapping": {"guest-ping": True},
    }
    widened = rpcs + ["guest-file-write"]
    # Variables that point the seed away from the close role's own policy.
    redirects: dict[str, dict[str, Any]] = {
        # The seed reads a widened list from another file, consistently.
        "redirected policy file": {"guest_disposable_agent_rpcs": widened, "policy": widened},
        # Inventory gives permanent Machines another list than the seed's.
        "inventory override widened": {"guest_disposable_agent_rpcs": rpcs,
                                       "guest_access_close_agent_rpcs": widened},
        "inventory override narrowed": {"guest_disposable_agent_rpcs": rpcs,
                                        "guest_access_close_agent_rpcs": rpcs[:-1]},
    }
    agreeing = {"guest_disposable_agent_rpcs": rpcs, "guest_access_close_agent_rpcs": rpcs}
    check = {key: value for key, value in gate.items() if key != "when"}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        plays = []
        variants: dict[str, dict[str, Any]] = {
            **{label: {} if candidate is None else {"guest_disposable_agent_rpcs": candidate}
               for label, candidate in candidates.items()},
            **redirects, "inventory override equal": agreeing,
        }
        for label, variant in variants.items():
            policy_file = str(CLOSE_ROLE / "defaults/main.yml")
            variant = dict(variant)
            if "policy" in variant:
                policy_file = str(tmp / f"{label}.yml")
                write_yaml(Path(policy_file), {"guest_access_close_agent_rpcs": variant.pop("policy")})
            plays.append({
                "name": f"Gate {label}", "hosts": "localhost", "connection": "local", "gather_facts": False,
                "vars": {"guest_plan": {"name": "srv-fix-01"},
                         "guest_repository_root": str(ROOT),
                         "guest_disposable_agent_policy_file": policy_file, **variant},
                "tasks": [{"name": "Try the gate", "block": [check, {
                    "name": "Record acceptance", "ansible.builtin.copy": {
                        "content": "accepted", "dest": str(tmp / label), "mode": "0600"}}],
                    "rescue": [{"name": "Record refusal", "ansible.builtin.copy": {
                        "content": "refused", "dest": str(tmp / label), "mode": "0600"}}]}],
            })
        result = run_playbook(tmp, plays, {})
        assert result.returncode == 0, result.stdout + result.stderr
        outcome = {label: (tmp / label).read_text() for label in variants}
    assert outcome.pop("canonical") == "accepted", "the canonical allowlist is refused"
    assert outcome.pop("inventory override equal") == "accepted", "an override equal to the policy is refused"
    accepted = [label for label, verdict in outcome.items() if verdict != "refused"]
    assert not accepted, f"the gate let these allowlists reach a seed: {accepted}"


STUB_VIRSH = '''#!{python} -I
"""A virsh stand-in: answers from scenario.json, logs every argv."""
import json
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
argv = sys.argv[1:]
with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(argv) + "\\n")
if "qemu-agent-command" in argv:
    key = json.loads(argv[-1])["execute"]
elif "domifaddr" in argv:
    key = "domifaddr"
else:
    key = argv[0]
scenario = json.loads((here / "scenario.json").read_text(encoding="utf-8"))
answers = scenario.get(key) or [{{"rc": 1, "stderr": "error: unexpected call " + key}}]
counter = here / ("count-" + key)
used = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(used + 1))
answer = answers[min(used, len(answers) - 1)]
sys.stdout.write(answer.get("stdout", ""))
sys.stderr.write(answer.get("stderr", ""))
sys.exit(answer.get("rc", 0))
'''


def write_stub_virsh(directory: Path, scenario: dict[str, list[dict[str, Any]]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / "virsh"
    stub.write_text(STUB_VIRSH.format(python=sys.executable), encoding="utf-8")
    stub.chmod(0o700)
    (directory / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
    for old in list(directory.glob("count-*")) + list(directory.glob("calls.jsonl")):
        old.unlink()
    return stub


def stub_calls(directory: Path) -> list[list[str]]:
    log = directory / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


# Calls a Linux qemu-ga knows besides the close role's allowlist.
AGENT_OTHER_RPCS = ("guest-exec", "guest-exec-status", "guest-file-write", "guest-set-user-password",
                    "guest-fsfreeze-freeze")


def agent_info(exec_enabled: bool, *, also_enabled: tuple[str, ...] = (), disabled: tuple[str, ...] = (),
               missing: tuple[str, ...] = ()) -> dict[str, Any]:
    """A guest-info reply: the restricted agent (only the allowlist enabled) or an open one.

    also_enabled, disabled and missing move single calls away from that shape.
    """
    policy = close_role_agent_conf()[0]
    commands = [{"name": name, "success-response": True,
                 "enabled": exec_enabled or name in also_enabled or (name in policy and name not in disabled)}
                for name in (*policy, *AGENT_OTHER_RPCS) if name not in missing]
    return {"rc": 0, "stdout": json.dumps({"return": {"version": "9.2.0", "supported_commands": commands}})}


AGENT_DOWN = {"rc": 1, "stderr": "error: Guest agent is not responding: QEMU guest agent is not connected\n"}
EXEC_DISABLED = {"rc": 1, "stderr": "error: internal error: unable to execute QEMU agent command 'guest-exec': "
                                    "Command guest-exec has been disabled\n"}
def boot_result(content: str | None = None) -> dict[str, list[dict[str, Any]]]:
    if content is None:
        content = json.dumps({"v1": {"datasource": "DataSourceNoCloud", "errors": []}})
    return {
        "guest-file-open": [{"rc": 1, "stderr": "file not found"}, {"stdout": '{"return":5}'}],
        "guest-file-read": [{"stdout": json.dumps({"return": {
            "count": len(content), "eof": True, "buf-b64": base64.b64encode(content.encode()).decode()}})}],
        "guest-file-close": [{"stdout": '{"return":{}}'}],
    }


START_TASKS = ROOT / "roles/guest/tasks/start.yml"
DECIDE = "Decide whether this start makes a new disposable boot"
QGA_WAIT = "Wait for QEMU Guest Agent readiness"
PROVE = "Prove a new disposable boot closed its agent before the start succeeds"
STARTED = "Say which GPU shape a leased Machine was started in"


def walk_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for task in tasks:
        found.append(task)
        for section in ("block", "rescue", "always"):
            found.extend(walk_tasks(task.get(section, [])))
    return found


def start_tasks() -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    tasks = yaml.safe_load(START_TASKS.read_text(encoding="utf-8"))
    by_name = {task.get("name"): task for task in tasks}
    return tasks, by_name[DECIDE], by_name[PROVE]


def qga_wait_task() -> dict[str, Any]:
    tasks = yaml.safe_load(START_TASKS.read_text(encoding="utf-8"))
    return next(task for task in tasks if task.get("name") == QGA_WAIT)


def disposable_start_plan(**changes: Any) -> dict[str, Any]:
    return {"name": "srv-fix-01", "lifecycle": "disposable", "cloud_init": True,
            "qemu_guest_agent": True, **changes}


def run_start_proofs(tmp: Path, cases: dict[str, dict[str, Any]], *options: str,
                     ) -> dict[str, tuple[list[list[str]], str | None, str | None]]:
    """Run start.yml's own decision and proof tasks, one play per case, against stub virsh.

    Each case gives a stub scenario and optionally the domain state and plan.
    The shared agent readiness wait runs between them, as in start.yml.
    The result per case is the stub's calls, the recorded decision (None when
    the proof failed) and the failure message (None when it passed).
    """
    _, decide, prove = start_tasks()
    ready = qga_wait_task()
    defaults = yaml.safe_load((ROOT / "roles/guest/defaults/main.yml").read_text())
    plays = []
    for label, case in cases.items():
        out = tmp / label
        out.mkdir()
        stub = write_stub_virsh(out / "stub", {
            **boot_result(), "guestinfo": [{"stdout": "hostname: fixture"}],
            "destroy": [{}], "domstate": [{"stdout": "shut off"}], **case["scenario"]})
        plays.append({
            "name": f"Exercise the managed start's disposable proof: {label}",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                **defaults,
                "guest_repository_root": str(ROOT),
                "guest_python_bin": sys.executable,
                "guest_plan": case.get("plan", disposable_start_plan()),
                "guest_domain_state": case.get("state", "shut off"),
                "guest_virsh_bin": str(stub),
                "guest_qga_timeout_seconds": 2,
                "guest_disposable_agent_poll_seconds": 1,
                "guest_wait_for_qga": True,
            },
            "tasks": [{
                "name": "Run the start's proof",
                "block": [decide, ready, prove, {
                    "name": "Record the decision",
                    "check_mode": False,
                    "ansible.builtin.copy": {"content": "{{ guest_start_new_disposable_boot | bool }}",
                                             "dest": str(out / "decision"), "mode": "0600"},
                }],
                "rescue": [{
                    "name": "Record the failure",
                    "check_mode": False,
                    "ansible.builtin.copy": {"content": "{{ ansible_failed_result.msg | default('') }}",
                                             "dest": str(out / "failure"), "mode": "0600"},
                }],
            }],
        })
    result = run_playbook(tmp, plays, {}, *options)
    assert result.returncode == 0, result.stdout + result.stderr
    outcome = {}
    for label in cases:
        out = tmp / label
        decision = out / "decision"
        failure = out / "failure"
        outcome[label] = (stub_calls(out / "stub"), decision.read_text() if decision.exists() else None,
                          failure.read_text() if failure.exists() else None)
    return outcome


def agent_calls(calls: list[list[str]]) -> list[str]:
    return [json.loads(argv[-1])["execute"] for argv in calls if "qemu-agent-command" in argv]


def stopped_after_agent(calls: list[list[str]]) -> bool:
    """The domain was destroyed, and asked for its state, after the last agent call."""
    last_agent = max((i for i, argv in enumerate(calls) if "qemu-agent-command" in argv), default=-1)
    tail = calls[last_agent + 1:]
    return tail[:2] == [["destroy", "srv-fix-01"], ["domstate", "srv-fix-01"]]


def test_disposable_start_proof() -> None:
    """A new disposable boot is started only once its agent proves guest-exec closed."""
    tasks, decide, prove = start_tasks()
    names = [task.get("name") for task in tasks]
    gate = next(task for task in tasks if task.get("name") == "Gate and start the shut-off domain atomically against other starts")
    assert names.index(DECIDE) < names.index(gate["name"]), "the boot is decided after QEMU started"
    assert names.index(QGA_WAIT) < names.index(PROVE), "the proof precedes agent readiness"
    # The proof is the last thing that can fail. After it a start only says
    # which GPU shape it started, and says it nowhere else.
    assert names[names.index(PROVE) + 1:] == [STARTED], f"something else follows the disposable proof: {names}"
    assert tasks[-1]["when"] == ["guest_start_needed", "not ansible_check_mode",
                                 "guest_plan.gpu_lease | default(none) is not none"], tasks[-1]
    said = [task["name"] for task in walk_tasks(tasks)
            if str(task.get("ansible.builtin.debug", {}).get("msg", "")).startswith("started ")]
    assert said == [STARTED], f"a start is reported by {said}"
    assert prove["when"] == "guest_start_new_disposable_boot | bool"
    boot_wait = prove["block"][0]
    assert boot_wait["name"] == "Wait for this boot's cloud-init to finish without errors", (
        "a restricted base agent can pass readiness before this boot's configuration finishes")
    probes = [task for task in prove["block"] if "ansible.builtin.command" in task
              and "qemu-agent-command" in task["ansible.builtin.command"]["argv"]]
    for task in probes:
        argv = task["ansible.builtin.command"]["argv"]
        assert argv[1:4] == ["qemu-agent-command", "--timeout", "{{ guest_agent_call_timeout_seconds }}"], (
            f"an agent call can block forever: {argv}")
    executes = [json.loads(task["ansible.builtin.command"]["argv"][-1])["execute"] for task in probes]
    assert executes == ["guest-info", "guest-exec"], f"the proof calls {executes}"
    exec_call = json.loads(probes[1]["ansible.builtin.command"]["argv"][-1])
    assert exec_call == {"execute": "guest-exec", "arguments": {"path": "/bin/true"}}, (
        "the probe runs something in the guest")
    power = yaml.safe_load((ROOT / "roles/guest/tasks/power-cycle.yml").read_text())
    assert power[-1]["ansible.builtin.include_tasks"] == "start.yml", "power cycle starts outside the shared path"
    create = [task for task in walk_tasks(yaml.safe_load((ROOT / "roles/guest/tasks/create.yml").read_text()))
              if task.get("name") == "Start after create only when explicitly requested"]
    assert [task["ansible.builtin.include_tasks"] for task in create] == ["start.yml"], (
        "create starts outside the shared path")

    closed = "did not prove its QEMU Guest Agent closed"
    stopped = "It has been stopped"
    cases: dict[str, dict[str, Any]] = {
        # The restricted agent comes up after one restart: open, then gone,
        # then listed with guest-exec disabled.
        "restarted": {"scenario": {"guest-info": [agent_info(True), AGENT_DOWN, agent_info(False)],
                                   "guest-exec": [EXEC_DISABLED]}},
        "guest-exec ran": {"scenario": {"guest-info": [agent_info(False)],
                                        "guest-exec": [{"rc": 0, "stdout": '{"return":{"pid":7}}'}]}},
        "agent unavailable at the probe": {"scenario": {"guest-info": [agent_info(False)], "guest-exec": [AGENT_DOWN]}},
        "probe timed out": {"scenario": {"guest-info": [agent_info(False)], "guest-exec": [{
            "rc": 1, "stderr": "error: Guest agent is not responding: Guest agent not available for now\n"}]}},
        "unrelated RPC error": {"scenario": {"guest-info": [agent_info(False)], "guest-exec": [{
            "rc": 1, "stderr": "error: internal error: unable to execute QEMU agent command 'guest-exec': "
                               "Invalid parameter 'path'\n"}]}},
        "unrelated disabled message": {"scenario": {"guest-info": [agent_info(False)], "guest-exec": [{
            "rc": 1, "stderr": "error: argument unsupported: QEMU guest agent is disabled\n"}]}},
        # Without the restriction on this boot (a seed from before it) or
        # without an agent, guest-exec is never even tried.
        "cloud-init failed": {"scenario": boot_result('{"v1":{"errors":["runcmd failed"]}}')},
        "cloud-init malformed": {"scenario": boot_result('not JSON')},
        "cloud-init missing errors": {"scenario": boot_result('{"v1":{}}')},
        "cloud-init unfinished": {"scenario": {"guest-file-open": [AGENT_DOWN]}},
        "cloud-init unreadable": {"scenario": {"guest-file-read": [AGENT_DOWN]}},
        "old seed": {"scenario": {"guest-info": [agent_info(True)]}},
        # guest-exec is off, but not by this seed's allowlist: something else
        # blocked it, and calls outside the policy stay open, or the policy's
        # own calls are not the ones answering.
        "exec blocked elsewhere": {"scenario": {"guest-info": [agent_info(False, also_enabled=("guest-file-write",))]}},
        "allowlist call disabled": {"scenario": {"guest-info": [agent_info(False, disabled=("guest-file-read",))]}},
        "allowlist call missing": {"scenario": {"guest-info": [agent_info(False, missing=("guest-file-read",))]}},
        "agent never answers": {"scenario": {"guest-info": [AGENT_DOWN]}},
        "agent never comes up": {"scenario": {"guestinfo": [AGENT_DOWN], "guest-file-open": [AGENT_DOWN]}},
        "no supported_commands": {"scenario": {"guest-info": [{"rc": 0, "stdout": '{"return":{}}'}]}},
        "not JSON": {"scenario": {"guest-info": [{"rc": 0, "stdout": "guest-exec disabled"}]}},
        # The open boot cannot be stopped: the failure must say so.
        "stop refused": {"scenario": {"guest-info": [agent_info(True)],
                                      "destroy": [{"rc": 1, "stderr": "error: Failed to destroy domain\n"}],
                                      "domstate": [{"stdout": "running"}]}},
        # Not a new disposable boot: nothing is asked of the agent.
        "already running": {"state": "running", "scenario": {}},
        "permanent": {"plan": disposable_start_plan(lifecycle="permanent"), "scenario": {}},
        "no cloud-init": {"plan": disposable_start_plan(cloud_init=False), "scenario": {}},
        "no agent": {"plan": disposable_start_plan(qemu_guest_agent=False), "scenario": {}},
    }
    with tempfile.TemporaryDirectory() as td:
        outcome = run_start_proofs(Path(td), cases)
    with tempfile.TemporaryDirectory() as td:
        checked = run_start_proofs(Path(td), {"check mode": {"scenario": {}}}, "--check")

    for case_calls, _, _ in outcome.values():
        for argv in case_calls:
            if "qemu-agent-command" in argv:
                command = json.loads(argv[-1])
                if command["execute"] == "guest-file-open":
                    assert command["arguments"] == {"path": "/run/cloud-init/result.json", "mode": "r"}

    calls, decided, failure = outcome.pop("restarted")
    assert failure is None and decided == "True", f"a new disposable boot did not start: {failure} {decided}"
    assert agent_calls(calls) == ["guest-file-open", "guest-file-open", "guest-file-read", "guest-file-close",
                                  "guest-info", "guest-info", "guest-info", "guest-exec"], calls
    assert not any(argv[0] in ("guestinfo", "destroy") for argv in calls), (
        f"a proved boot was stopped, or waited on outside its proof: {calls}")
    for label in ("guest-exec ran", "agent unavailable at the probe", "probe timed out", "unrelated RPC error",
                  "unrelated disabled message"):
        calls, decided, failure = outcome.pop(label)
        assert decided is None and failure and closed in failure, f"{label}: the start succeeded ({failure})"
        assert agent_calls(calls)[-1] == "guest-exec", f"{label}: {calls}"
        assert stopped_after_agent(calls) and stopped in failure, f"{label}: the open boot was left running: {calls}"
    for label in ("old seed", "exec blocked elsewhere", "allowlist call disabled", "allowlist call missing",
                  "agent never answers", "agent never comes up", "no supported_commands", "not JSON",
                  "cloud-init failed", "cloud-init malformed", "cloud-init missing errors",
                  "cloud-init unfinished", "cloud-init unreadable"):
        calls, decided, failure = outcome.pop(label)
        assert decided is None and failure and closed in failure, f"{label}: the start succeeded ({failure})"
        assert "guest-exec" not in agent_calls(calls), f"{label}: guest-exec was tried: {calls}"
        assert stopped_after_agent(calls) and stopped in failure, f"{label}: the open boot was left running: {calls}"
        if label.startswith("cloud-init") or label == "agent never comes up":
            assert "guest-info" not in agent_calls(calls), f"{label}: readiness ran before cloud-init finished"
    calls, decided, failure = outcome.pop("stop refused")
    assert decided is None and failure and closed in failure and stopped not in failure, (
        f"a boot that could not be stopped was reported stopped: {failure}")
    assert "may still be running" in failure, f"stop refused: the operator is not told: {failure}"
    for label, (calls, decided, failure) in {**outcome, **checked}.items():
        assert failure is None, f"{label}: {failure}"
        assert decided == "False" and agent_calls(calls) == [], (
            f"{label}: treated as a new disposable boot ({decided}, {calls})")
        assert not any(argv[0] == "destroy" for argv in calls), f"{label}: the domain was stopped: {calls}"


class StartBench:
    """The role's own locks and start on planner-built plans, on a host whose /run a boot empties.

    The plan's paths below /run point into `boot`; every other path stays
    where the planner put it, in the fixture's store, which a boot keeps.
    """

    LOCKED = ("Check whether the operation lock already exists",
              "Execute the selected operation under the lifecycle locks")

    def __init__(self, root: Path) -> None:
        self.root = root
        self.boot = root / "boot"
        self.boot.mkdir(mode=0o755)
        (root / "repository").mkdir()
        self.spec, self.store = standard_fixture(root / "repository")
        self.old_locks = self.store / "state/locks"
        self.old_locks.mkdir(parents=True)
        self.plan = self.machine("debian-test")
        self.tasks = root / "lifecycle"
        self.tasks.mkdir()
        main = load_unique((ROOT / "roles/guest/tasks/main.yml").read_text(encoding="utf-8"))
        names = [task.get("name") for task in main]
        first, last = (names.index(name) for name in self.LOCKED)
        write_yaml(self.tasks / "locked.yml", main[first:last + 1])
        # The receipt is read again under the lock; this Machine has none, before or after.
        for filename in ("start.yml", "receipt.yml"):
            shutil.copy(ROOT / "roles/guest/tasks" / filename, self.tasks / filename)
        write_yaml(self.tasks / "validate.yml", [{  # type: ignore[arg-type]
            "name": "Use the validated fixture domain", "ansible.builtin.debug": {"msg": "valid"}}])
        for step in ("vfio-registry", "memory", "libvirt-registry", "create", "reset"):
            # Each gate records which locks exist while it runs, in a dry run
            # too, as the real ones read the host in both. A run told to pause
            # stays in the last gate until the test kills it.
            gate: list[dict[str, Any]] = [{
                "name": f"Record the locks held at {step}",
                "ansible.builtin.command": {"argv": [
                    sys.executable, "-c", HELD_LOCKS, step, str(root / "held.jsonl"),
                    *(f"{{{{ guest_plan.{key} }}}}" for key in LOCK_KEYS),
                    "{{ fixture_pause | default('') }}" if step == "memory" else ""]},
                "changed_when": False, "check_mode": False}]
            if step == "memory":
                gate.append({"name": "Use the fixture capacity",
                             "ansible.builtin.set_fact": {"guest_resolved_memory_mb": 2048}})
            write_yaml(self.tasks / f"{step}.yml", gate)  # type: ignore[arg-type]

    def machine(self, name: str, device_profile: str = "vfio") -> dict[str, Any]:
        """The planner's plan for one Machine, its /run the fixture's."""
        spec = self.spec.with_name(f"{name}.yml")
        write_yaml(spec, {**yaml.safe_load(self.spec.read_text(encoding="utf-8")), "name": name})
        plan = {**build_plan(self.root / "repository", spec, self.store), "device_profile": device_profile,
                "lifecycle": "permanent", "qemu_guest_agent": False, "tags": ["fixture"]}
        for key in LOCK_KEYS:
            path = Path(plan[key])
            if path.is_relative_to("/run"):
                plan[key] = str(self.boot / path.relative_to("/run"))
        return plan

    def lock(self, key: str) -> Path:
        return Path(self.plan[key])

    def locks(self) -> list[str]:
        return [key for key in LOCK_KEYS if os.path.lexists(self.plan[key])]

    def reboot(self) -> None:
        shutil.rmtree(self.boot)
        self.boot.mkdir(mode=0o755)

    def invocation(self, plan: dict[str, Any], start: dict[str, Any], pause: Path | None,
                   operation: str = "start") -> tuple[list[str], dict[str, str]]:
        # A start reads the power state again under its locks, then waits for
        # running; a domain that failed to start is still shut off.
        stub = write_stub_virsh(self.root / "stub", {"start": [start], "domstate": [
            {"stdout": "shut off"}, {"stdout": "shut off" if start.get("rc") else "running"}]})
        (self.root / "held.jsonl").unlink(missing_ok=True)
        return playbook_invocation(self.root, [{
            "name": "Start one Machine under the lifecycle locks", "hosts": "localhost", "connection": "local",
            "gather_facts": False, "vars_files": [str(ROOT / "roles/guest/defaults/main.yml")],
            "tasks": [{"name": "Run the locked lifecycle",
                       "ansible.builtin.include_tasks": str(self.tasks / "locked.yml")}]}], {
            "guest_operation": operation, "guest_plan": plan, "guest_domain_state": "shut off",
            "guest_existing_state": {"memory_mb": 2048}, "guest_repository_root": str(ROOT),
            "guest_python_bin": sys.executable, "guest_virsh_bin": str(stub),
            "guest_mkdir_bin": "/usr/bin/mkdir", "guest_rmdir_bin": "/usr/bin/rmdir",
            "guest_wait_for_qga": False, "fixture_pause": str(pause or ""),
        })

    def start(self, plan: dict[str, Any] | None = None, start: dict[str, Any] | None = None,
              operation: str = "start", check_mode: bool = False) -> tuple[int, str, list[str]]:
        """Exit status, output and the virsh verbs of one managed start (or another operation)."""
        argv, environment = self.invocation(plan or self.plan, start or {}, None, operation)
        if check_mode:
            argv.insert(-1, "--check")
        result = subprocess.run(argv, cwd=self.root, env=environment, text=True, capture_output=True, check=False)
        return result.returncode, result.stdout + result.stderr, [call[0] for call in stub_calls(self.root / "stub")]

    def lose_power(self) -> None:
        """Start, and kill Ansible while it holds every start lock: nothing runs `always`."""
        paused = self.root / "paused"
        paused.unlink(missing_ok=True)
        argv, environment = self.invocation(self.plan, {}, paused)
        with (self.root / "killed.log").open("w", encoding="utf-8") as log:
            ansible = subprocess.Popen(argv, cwd=self.root, env=environment, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 120
                while not paused.exists():
                    assert ansible.poll() is None and time.monotonic() < deadline, (
                        (self.root / "killed.log").read_text(encoding="utf-8"))
                    time.sleep(0.05)
            finally:
                ansible.send_signal(signal.SIGKILL)
                ansible.wait()
        # The gate sees this and ends, so no worker outlives the test.
        paused.unlink()

    def held(self) -> list[list[Any]]:
        """The gates that ran, in order, each with the locks that existed then."""
        if not (self.root / "held.jsonl").exists():
            return []
        return [json.loads(line) for line in (self.root / "held.jsonl").read_text(encoding="utf-8").splitlines()]


HELD_LOCKS = '''
import json, os, pathlib, sys, time
step, log, *locks, pause = sys.argv[1:]
with open(log, "a", encoding="utf-8") as record:
    record.write(json.dumps([step, [os.path.basename(path) for path in locks if os.path.isdir(path)]]) + "\\n")
if pause:
    paused = pathlib.Path(pause)
    paused.touch()
    deadline = time.monotonic() + 120
    while paused.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
'''


def test_start_locks() -> None:
    """A start's locks refuse a second start in the same boot, and nothing in the next one."""
    with tempfile.TemporaryDirectory() as td:
        bench = StartBench(Path(td))
        held = ["vm-debian-test.lock", "capacity.lock", "gpu.lock"]

        status, output, calls = bench.start()
        assert status == 0, output
        assert calls == ["domstate", "start", "domstate"], calls
        assert bench.held() == [["vfio-registry", held], ["memory", held]], bench.held()
        assert bench.locks() == [], f"a start left {bench.locks()} behind"

        # A dry run predicts from the same gates: it holds the GPU and capacity
        # locks while they run, never the Machine's own, and starts nothing.
        status, output, calls = bench.start(check_mode=True)
        assert status == 0 and "CHECK MODE: would start debian-test" in output, output
        assert calls == ["domstate"], f"a dry run did more than read the state: {calls}"
        assert bench.held() == [["vfio-registry", held[1:]], ["memory", held[1:]]], (
            f"the locks a dry run held at its gates: {bench.held()}")
        assert bench.locks() == [], f"a dry run left {bench.locks()} behind"

        status, output, calls = bench.start(start={"rc": 1, "stderr": "error: fixture start failed"})
        assert status != 0 and "fixture start failed" in output, output
        assert bench.locks() == [], f"a failed start left {bench.locks()} behind"

        bench.lose_power()
        assert bench.locks() == ["lock_path", "capacity_lock_path", "gpu_lock_path"], bench.locks()
        # The same boot: the Machine itself is refused by its own lock, another
        # one by the GPU lock and, without a GPU start under way, by capacity.
        # A Machine without a GPU is refused by capacity whoever holds the GPU.
        other, standard = bench.machine("other-01"), bench.machine("plain-01", "standard")
        for plan, key in ((bench.plan, "lock_path"), (other, "gpu_lock_path"), (standard, "capacity_lock_path"),
                          (other, "capacity_lock_path")):
            if plan is other and key == "capacity_lock_path":
                bench.lock("gpu_lock_path").rmdir()
            before = bench.locks()
            status, output, calls = bench.start(plan)
            text = " ".join(output.replace("\\n", " ").split())
            assert status != 0 and calls == [], f"{plan['name']}: {key}: a second start ran in the same boot: {calls}"
            assert bench.held() == [], f"{plan['name']}: {key}: a refused start reached its gates: {bench.held()}"
            assert f"{bench.plan[key]} was taken " in text, f"{key}: the refusal does not name the lock: {output}"
            assert re.search(r"was taken (\d+ h )?(\d+ min )?\d+ s ago", text), f"{key}: no age: {output}"
            assert f"sudo rmdir {bench.plan[key]}" in text, f"{key}: the refusal does not say what to do: {output}"
            assert bench.locks() == before, f"{key}: a refused start changed {before} into {bench.locks()}"
            if plan is not bench.plan:
                assert not os.path.lexists(plan["lock_path"]), f"{plan['name']} kept its own lock"
            if key == "gpu_lock_path":
                assert "capacity.lock" not in text, f"capacity was tried before the GPU lock: {output}"

        # Neither validation nor a dry run takes the Machine's own lock, so only
        # the check before the acquisition can refuse them while it is held.
        bench.lock("capacity_lock_path").rmdir()
        for label, arguments in (("validation", {"operation": "validate"}), ("a dry run", {"check_mode": True})):
            status, output, calls = bench.start(**arguments)
            text = " ".join(output.replace("\\n", " ").split())
            assert status != 0 and calls == [], f"{label} ran on a Machine another operation holds: {calls}"
            assert f"{bench.plan['lock_path']} was taken " in text, f"{label}: not refused by the lock: {output}"
            assert "Use the validated fixture domain" not in output, f"{label} reached validation: {output}"
            assert bench.locks() == ["lock_path"], f"{label} changed the locks: {bench.locks()}"

        bench.reboot()
        # What a start before this change left on the store refuses nothing either.
        for name in ("gpu.lock", "capacity.lock", "debian-test.lock"):
            (bench.old_locks / name).mkdir(exist_ok=True)
        status, output, calls = bench.start()
        assert status == 0, f"a lock of another boot refused the start: {output}"
        assert calls == ["domstate", "start", "domstate"], calls
        assert bench.locks() == [], bench.locks()

        bench.reboot()
        status, output, calls = bench.start(operation="validate")
        assert status == 0 and "Use the validated fixture domain" in output, f"a free Machine was not validated: {output}"
        assert calls == [] and list(bench.boot.iterdir()) == [], "validation wrote below /run"


def test_lock_names() -> None:
    """A Machine may be called like a global lock: its operations hold both, and release both."""
    with tempfile.TemporaryDirectory() as td:
        bench = StartBench(Path(td))
        for name, profile, operation, gates in (
            ("capacity", "standard", "start", ["memory"]),
            ("gpu", "vfio", "start", ["vfio-registry", "memory"]),
            ("registry", "standard", "create", ["libvirt-registry", "create"]),
        ):
            plan = bench.machine(name, profile)
            paths = [plan[key] for key in LOCK_KEYS]
            assert len(set(paths)) == 4, f"Machine {name} shares a lock path: {paths}"
            held = [f"vm-{name}.lock"] + {"create": ["registry.lock"], "start": ["capacity.lock"]}[operation]
            held += ["gpu.lock"] * (profile == "vfio")
            status, output, calls = bench.start(plan, operation=operation)
            assert status == 0, f"Machine {name} refused its own {operation}: {output}"
            assert bench.held() == [[gate, held] for gate in gates], f"{name}: {bench.held()}"
            assert calls == (["domstate", "start", "domstate"] if operation == "start" else []), calls
            left = [path for path in paths if os.path.lexists(path)]
            assert left == [], f"{name}: {operation} left {left} behind"


def test_registry_lock() -> None:
    """A refused create or reset leaves the registry lock to the operation that holds it."""
    with tempfile.TemporaryDirectory() as td:
        bench = StartBench(Path(td))
        registry = bench.lock("registry_lock_path")
        registry.parent.mkdir(mode=0o700)
        registry.mkdir(mode=0o700)
        for operation in ("create", "reset"):
            status, output, _ = bench.start(operation=operation)
            assert status != 0 and bench.held() == [], f"{operation} ran beside another one: {bench.held()}"
            assert f"{registry} was taken " in " ".join(output.split()), f"{operation}: {output}"
            assert bench.locks() == ["registry_lock_path"], (
                f"a refused {operation} removed the registry lock of another operation: {bench.locks()}")


def test_update_from_store_locks() -> None:
    """The update procedure names an older operation's locks, which a start of this revision cannot see."""
    page = (ROOT / "problems/start-locks-outlived-a-boot.md").read_text(encoding="utf-8")
    section = page.split("\n## Updating a host that ran the older code\n", 1)[1].split("\n## ", 1)[0]
    command = shlex.split(section.split("```bash\n", 1)[1].split("```", 1)[0])
    root = yaml.safe_load((ROOT / "group_vars/all/storage.yml").read_text(encoding="utf-8"))["hyperlab_root"]
    assert command[:3] == ["sudo", "find", f"{root}/state/locks"], command
    # The operator's page sends whoever recovers a killed start to the directory the plan uses.
    operator = [part for part in (ROOT / "docs/playbooks.md").read_text(encoding="utf-8").split("\n\n")
                if part.startswith("A managed start, and its `--check` prediction")]
    assert len(operator) == 1, "docs/playbooks.md: the paragraph on the start locks is gone"
    named = re.findall(r"`(/[^`]+)`", operator[0])
    planned = re.search(r'^LIFECYCLE_LOCK_ROOT = Path\("([^"]+)"\)$', PLAN.read_text(encoding="utf-8"), re.MULTILINE)
    assert planned and named == [planned[1]], f"docs/playbooks.md names {named} for the start locks"
    with tempfile.TemporaryDirectory() as td:
        bench = StartBench(Path(td))

        def listed() -> list[str]:
            result = run("find", str(bench.old_locks), *command[3:])
            assert result.returncode == 0, result.stderr
            return sorted(Path(line).name for line in result.stdout.splitlines())

        # An older start, by the names its planner gave.
        older = ["capacity.lock", "debian-test.lock", "gpu.lock"]
        for name in older:
            (bench.old_locks / name).mkdir()
        assert listed() == older, f"the procedure does not show the older start: {listed()}"
        status, output, _ = bench.start()
        assert status == 0, f"a start of this revision sees the older locks, and the page says it does not: {output}"
        assert listed() == older
        for name in older:
            (bench.old_locks / name).rmdir()
        assert listed() == [], "the procedure never allows the update"


def test_lock_tool() -> None:
    """The lock is one mkdir in a directory only its owner can write; anything planted refuses."""
    def lock(verb: str, path: Path | str) -> subprocess.CompletedProcess[str]:
        return run(sys.executable, "-I", str(GUEST_LOCK), verb, "--lock", str(path))

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        root = tmp / "locks"
        gpu = root / "gpu.lock"

        assert lock("check", gpu).returncode == 0, "check refused a free lock"
        assert not root.exists(), "check wrote to the host"
        assert lock("acquire", gpu).returncode == 0, "acquire refused a free lock"
        for made in (root, gpu):
            info = made.lstat()
            assert stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700, oct(info.st_mode)
        os.utime(gpu, (time.time() - 7384, time.time() - 7384))
        for verb in ("check", "acquire"):
            refused = lock(verb, gpu)
            assert refused.returncode == 2, f"{verb} accepted a held lock"
            assert f"{gpu} was taken 2 h 3 min " in refused.stderr, refused.stderr
            assert f"sudo rmdir {gpu}" in refused.stderr, refused.stderr
        assert gpu.is_dir()
        gpu.rmdir()

        # One of many takes it.
        racers = [subprocess.Popen([sys.executable, "-I", str(GUEST_LOCK), "acquire", "--lock", str(gpu)],
                                   stderr=subprocess.DEVNULL) for _ in range(12)]
        outcomes = sorted(racer.wait() for racer in racers)
        assert outcomes == [0] + [2] * 11, f"one lock, taken by many at once: {outcomes}"
        gpu.rmdir()

        # Planted in place of the lock.
        elsewhere = tmp / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        for label, plant in (("link to a directory", lambda: gpu.symlink_to(elsewhere)),
                             ("dangling link", lambda: gpu.symlink_to(tmp / "nowhere")),
                             ("file", lambda: gpu.write_text("", encoding="utf-8"))):
            plant()
            for verb in ("check", "acquire"):
                refused = lock(verb, gpu)
                assert refused.returncode == 2, f"{label}: {verb} accepted it"
                assert f"{gpu} is not a lock" in refused.stderr, f"{label}: {refused.stderr}"
                assert "rmdir" not in refused.stderr, f"{label}: {refused.stderr}"
            gpu.unlink()
        # A lock is an empty directory: rmdir would not give a filled one back.
        gpu.mkdir()
        (gpu / "planted").touch()
        for verb in ("check", "acquire"):
            refused = lock(verb, gpu)
            assert refused.returncode == 2, f"filled directory: {verb} accepted it"
            assert f"{gpu} is not a lock" in refused.stderr, f"filled directory: {refused.stderr}"
            assert "rmdir" not in refused.stderr and "was taken" not in refused.stderr, refused.stderr
        assert (gpu / "planted").exists(), "a filled directory was emptied"
        for bad in ("gpu.lock", "/", f"{root}/../gpu.lock"):
            assert lock("acquire", bad).returncode == 2, f"{bad} was accepted as a lock path"
        shutil.rmtree(root)

        # Planted in place of the directory that holds the locks.
        for label, plant in (("link", lambda: root.symlink_to(elsewhere)),
                             ("file", lambda: root.write_text("", encoding="utf-8")),
                             ("group-writable", lambda: (root.mkdir(), root.chmod(0o770))),
                             ("world-writable", lambda: (root.mkdir(), root.chmod(0o1777)))):
            plant()
            for verb in ("check", "acquire"):
                refused = lock(verb, gpu)
                assert refused.returncode == 2 and str(root) in refused.stderr, f"{label}: {verb}: {refused}"
            assert list(elsewhere.iterdir()) == [], f"{label}: the lock was made through it"
            if root.is_dir() and not root.is_symlink():
                assert list(root.iterdir()) == [], f"{label}: the lock was made in it"
                root.rmdir()
            else:
                root.unlink()

        # A directory of another account. Its owner check runs in process, so
        # it needs no second account and holds when the tests run as root.
        spec = importlib.util.spec_from_file_location("guest_lock_tool", GUEST_LOCK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root.mkdir(mode=0o700)
        module.os = types.SimpleNamespace(**{**vars(os), "geteuid": lambda: os.geteuid() + 1})
        for verb in (module.check, module.acquire):
            try:
                verb(gpu)
            except module.LockRefused as exc:
                assert str(root) in str(exc), exc
            else:
                raise AssertionError(f"{verb.__name__} used another account's directory")
        assert list(root.iterdir()) == [], "a lock was made in another account's directory"


def check_no_guest_sleep(rendered: str) -> None:
    """The guest is offered no sleep state, and a Machine defined before that still validates."""
    domain = ET.fromstring(rendered)
    blocks = domain.findall("./pm")
    assert len(blocks) == 1, f"the domain has {len(blocks)} <pm> elements, not one"
    states = sorted((node.tag, sorted(node.attrib.items())) for node in blocks[0])
    assert states == [("suspend-to-disk", [("enabled", "no")]), ("suspend-to-mem", [("enabled", "no")])], (
        f"the guest can put itself to sleep: {states}")
    domain.remove(blocks[0])
    with tempfile.TemporaryDirectory() as td:
        expected, actual = Path(td) / "expected.xml", Path(td) / "actual.xml"
        expected.write_text(rendered, encoding="utf-8")
        actual.write_text(ET.tostring(domain, encoding="unicode"), encoding="utf-8")
        older = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual))
    assert older.returncode == 0, f"a Machine defined before <pm> is refused: {older.stderr}"


def test_domain_templates() -> None:
    env = template_env()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec, store = standard_fixture(root)
        plan = build_plan(root, spec, store)
        rendered = env.get_template("domain.xml.j2").render(
            guest_plan=plan, guest_resolved_memory_mb=2048, guest_vfio={}
        )
        domain = ET.fromstring(rendered)
        check_no_guest_sleep(rendered)
        assert domain.find("./devices/hostdev") is None
        # A permanent Machine without a GPU is like neither of the other two renders.
        write_yaml(spec, {**yaml.safe_load(spec.read_text(encoding="utf-8")), "lifecycle": "permanent"})
        permanent = build_plan(root, spec, store)
        assert (permanent["lifecycle"], permanent["device_profile"]) == ("permanent", "standard")
        check_no_guest_sleep(env.get_template("domain.xml.j2").render(
            guest_plan=permanent, guest_resolved_memory_mb=2048, guest_vfio={}))
        # ADR 0018: a disposable disk is transient, so every stop discards it.
        assert plan["lifecycle"] == "disposable"
        assert domain.find("./devices/disk[@device='disk']/transient") is not None
        assert domain.find("./devices/disk[@device='cdrom']/transient") is None
        with tempfile.TemporaryDirectory() as xml_dir:
            expected = Path(xml_dir) / "expected.xml"
            actual = Path(xml_dir) / "actual.xml"
            expected.write_text(rendered, encoding="utf-8")
            actual.write_text(rendered.replace("<transient/>", ""), encoding="utf-8")
            kept = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual))
            assert kept.returncode == 1 and "disk_transient" in kept.stderr, kept.stderr
        disk_source = domain.find("./devices/disk[@device='disk']/source")
        disk_dac = disk_source.find("./seclabel[@model='dac']")
        assert disk_dac is not None and disk_dac.get("relabel") == "no"
        assert domain.find("./devices/graphics").get("autoport") == "yes"
        sound = domain.find("./devices/sound")
        assert sound is not None and sound.get("model") == "ich9"
        assert sound.find("./codec").get("type") == "output", "a guest got a capture device"
        assert sound.find("./audio").get("id") == "1"
        audio = domain.find("./devices/audio")
        assert audio is not None and audio.attrib == {"id": "1", "type": "spice"}
        assert domain.find("./devices/input[@type='tablet']") is not None
        assert domain.find("./features/ps2") is None
        assert domain.find("./devices/memballoon").get("model") == "virtio"

        public_keys = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGateFixture gate"]
        state = yaml.safe_load(env.get_template("state.yml.j2").render(
            guest_plan=plan,
            guest_resolved_memory_mb=2048,
            guest_vfio=None,
            guest_cloud_init_user="sid",
            guest_cloud_init_ssh_public_keys=public_keys,
        ))
        assert state["cloud_init_user"] == "sid"
        assert state["cloud_init_ssh_public_keys"] == public_keys

        user_data = yaml.safe_load(env.get_template("user-data.j2").render(
            guest_plan=plan,
            guest_cloud_init_user="sid",
            guest_cloud_init_ssh_public_keys=public_keys,
            guest_resolved_timezone="Europe/Rome",
            guest_admin_group="wheel",
            guest_disposable_agent_conf=close_role_agent_conf()[1],
        ))
        assert user_data["timezone"] == "Europe/Rome"
        assert user_data["users"][0]["groups"] == ["wheel"]
        assert "password" not in json.dumps(user_data).lower().replace("ssh_pwauth", "")
        assert user_data["disable_root"] is True
        assert user_data["users"][0]["lock_passwd"] is True
        assert user_data["ssh_pwauth"] is False

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec, store, report, profiles, trust = vfio_fixture(root)
        plan = build_plan(root, spec, store)
        result = build_vfio_plan(plan, report, profiles, trust)
        assert result.returncode == 0, result.stderr
        vfio = json.loads(result.stdout)
        looking = yaml.safe_load(
            (ROOT / "group_vars/all/looking-glass.yml").read_text()
        )
        rendered = env.get_template("domain.xml.j2").render(
            guest_plan=plan,
            guest_resolved_memory_mb=6144,
            guest_vfio=vfio,
            hyperlab_looking_glass_spice_socket_dir=looking[
                "hyperlab_looking_glass_spice_socket_dir"
            ],
        )
        domain = ET.fromstring(rendered)
        check_no_guest_sleep(rendered)
        hostdevs = domain.findall("./devices/hostdev")
        assert len(hostdevs) == 2
        assert plan["lifecycle"] == "permanent"
        assert domain.find("./devices/disk[@device='disk']/transient") is None
        assert all(node.get("managed") == "yes" for node in hostdevs)
        disk_source = domain.find("./devices/disk[@device='disk']/source")
        disk_dac = disk_source.find("./seclabel[@model='dac']")
        assert disk_dac is not None and disk_dac.get("relabel") == "no"
        graphics = domain.find("./devices/graphics")
        assert graphics.get("port") is None
        spice_listen = graphics.find("./listen")
        assert spice_listen is not None
        assert spice_listen.get("type") == "socket"
        assert spice_listen.get("socket", "").startswith("/run/hyperlab-spice/")
        assert spice_listen.get("socket", "").endswith(".sock")
        sound = domain.find("./devices/sound")
        assert sound is not None and sound.get("model") == "ich9"
        assert sound.find("./audio").get("id") == "1"
        audio = domain.find("./devices/audio")
        assert audio is not None and audio.get("type") == "spice"
        assert domain.find("./devices/input[@type='mouse'][@bus='virtio']") is not None
        assert domain.find("./devices/input[@type='keyboard'][@bus='virtio']") is not None
        ps2 = domain.find("./features/ps2")
        assert ps2 is not None and ps2.get("state") == "off"
        assert domain.find("./devices/memballoon").get("model") == "none"
        assert domain.find("./iothreads").text == "1"
        pins = domain.findall("./cputune/vcpupin")
        assert [(node.get("vcpu"), node.get("cpuset")) for node in pins] == [
            ("0", "1"), ("1", "5"), ("2", "2"),
            ("3", "6"), ("4", "3"), ("5", "7"),
        ]
        assert domain.find("./cputune/emulatorpin").get("cpuset") == "0,4"
        assert domain.find("./cputune/iothreadpin").get("cpuset") == "0,4"
        topology = domain.find("./cpu/topology")
        assert topology.attrib == {
            "sockets": "1", "dies": "1", "cores": "3", "threads": "2"
        }
        disk_driver = domain.find("./devices/disk[@device='disk']/driver")
        assert disk_driver.get("iothread") == "1"
        qemu_args = [node.get("value") for node in domain.findall(
            "./{http://libvirt.org/schemas/domain/qemu/1.0}commandline/"
            "{http://libvirt.org/schemas/domain/qemu/1.0}arg"
        )]
        assert any("/dev/kvmfr0" in value for value in qemu_args if value)
        assert any("67108864" in value for value in qemu_args if value)


def test_state_guard() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec, store = standard_fixture(root)
        plan = build_plan(root, spec, store)
        state_root = store / "state/vms"
        empty = run(sys.executable, str(STATE_GUARD), "--state-root", str(state_root), stdin=json.dumps(plan))
        assert empty.returncode == 0, empty.stderr
        state_root.mkdir(parents=True)
        collision = {
            "schema_version": 1,
            "name": "other",
            "uuid": "6d7aca2e-5a7b-5c3c-a168-5b094fc306fa",
            "mac": plan["mac"],
            "image": "other-image",
            "instance_policy": "multiple",
        }
        write_yaml(state_root / "other.yml", collision)
        refused = run(sys.executable, str(STATE_GUARD), "--state-root", str(state_root), stdin=json.dumps(plan))
        assert refused.returncode == 2 and "planned MAC collides" in refused.stderr


def test_memory() -> None:
    profile = {
        "host_reserved_mb": 2048,
        "host_headroom_mb": 3072,
        "qemu_overhead_per_domain_mb": 512,
        "services_reserved_mb": 0,
        "vfio_fixed_overhead_mb": 256,
        "max_auto_memory_mb": 6144,
        "standard_overcommit_ratio": 1.0,
    }
    standard = run(
        sys.executable, str(MEMORY),
        "--profile-json", json.dumps(profile),
        "--memtotal-mb", "16384",
        "--memavailable-mb", "14000",
        "--request", "auto",
        "--floor-mb", "2048",
        "--overcommit", "false",
        "--device-profile", "standard",
    )
    assert standard.returncode == 0, standard.stderr
    standard_result = json.loads(standard.stdout)
    assert standard_result["resolved_memory_mb"] == 6144
    assert standard_result["overhead_mb"] == 512

    vfio = run(
        sys.executable, str(MEMORY),
        "--profile-json", json.dumps(profile),
        "--memtotal-mb", "16384",
        "--memavailable-mb", "14000",
        "--request", "auto",
        "--floor-mb", "6144",
        "--overcommit", "false",
        "--device-profile", "vfio",
    )
    assert vfio.returncode == 0, vfio.stderr
    vfio_result = json.loads(vfio.stdout)
    assert vfio_result["vfio_fixed_overhead_mb"] == 256
    assert vfio_result["overhead_mb"] == 768

    refused = run(
        sys.executable, str(MEMORY),
        "--profile-json", json.dumps(profile),
        "--memtotal-mb", "16384",
        "--memavailable-mb", "14000",
        "--request", "6144",
        "--floor-mb", "6144",
        "--overcommit", "true",
        "--device-profile", "vfio",
    )
    assert refused.returncode == 2 and "cannot be overcommitted" in refused.stderr


def domain_xml(name: str, bdfs: list[str], port: str = "5900") -> str:
    hostdevs = []
    for bdf in bdfs:
        domain, bus, tail = bdf.split(":")
        slot, function = tail.split(".")
        hostdevs.append(
            "<hostdev type='pci'><source><address "
            f"domain='0x{domain}' bus='0x{bus}' slot='0x{slot}' function='0x{function}'/>")
        hostdevs[-1] += "</source></hostdev>"
    return f"<domain><name>{name}</name><devices>{''.join(hostdevs)}<graphics type='spice' port='{port}' listen='127.0.0.1'/></devices></domain>"


def managed_vfio_xml(name: str, bdfs: list[str], *, profile: str = "vfio", kvmfr: bool = False,
                     namespace: str = "https://github.com/importriri/hyperlab-ansible/hyperlab/1") -> str:
    xml = domain_xml(name, bdfs, port="")
    metadata = f"<metadata><hyperlab:instance xmlns:hyperlab='{namespace}' device-profile='{profile}'/></metadata>"
    xml = xml.replace("<devices>", metadata + "<devices>", 1)
    if kvmfr:
        qemu = "http://libvirt.org/schemas/domain/qemu/1.0"
        xml = xml.replace("<domain>", f"<domain xmlns:qemu='{qemu}'>", 1).replace("</domain>", (
            "<qemu:commandline><qemu:arg value='-object'/><qemu:arg value=\"{'qom-type':'memory-backend-file',"
            "'id':'looking-glass','mem-path':'/dev/kvmfr0','size':67108864,'share':true}\"/></qemu:commandline></domain>"))
    return xml


def test_vfio_registry() -> None:
    planned = ["0000:01:00.0", "0000:01:00.1"]
    safe_payload = {
        "planned_name": "win11clean-test",
        "planned_bdfs": planned,
        "domains": [{"name": "win11clean-test", "xml": domain_xml("win11clean-test", planned)}],
        "active_names": [],
        "spice_port": 5900,
        "mode": "start",
    }
    safe = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(safe_payload))
    assert safe.returncode == 0, safe.stderr

    collision = dict(safe_payload)
    collision["mode"] = "define"
    collision["domains"] = [{"name": "other", "xml": domain_xml("other", [planned[0]])}]
    refused = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(collision))
    assert refused.returncode == 2 and "already assigned" in refused.stderr

    # The GPU is a boot-scoped lease: another managed VFIO domain may name the
    # same functions, but only one of them may run.
    managed = managed_vfio_xml("arch-dev-vfio", planned)
    shared = dict(safe_payload)
    shared["mode"] = "define"
    shared["domains"] = [{"name": "arch-dev-vfio", "xml": managed}]
    accepted = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(shared))
    assert accepted.returncode == 0, accepted.stderr
    legacy = dict(shared)
    legacy["domains"] = [{"name": "arch-dev-vfio", "xml": managed_vfio_xml(
        "arch-dev-vfio", planned, namespace="https://github.com/importriri/privatestack-ansible/hyperlab/1")}]
    accepted = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(legacy))
    assert accepted.returncode == 0, accepted.stderr
    standard = dict(shared)
    standard["domains"] = [{"name": "arch-dev", "xml": managed_vfio_xml("arch-dev", planned, profile="standard")}]
    refused = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(standard))
    assert refused.returncode == 2 and "does not manage" in refused.stderr

    lease = dict(safe_payload)
    lease["planned_name"] = "dev-01"
    lease["domains"] = [
        {"name": "dev-01", "xml": managed_vfio_xml("dev-01", planned, kvmfr=True)},
        {"name": "arch-dev-vfio", "xml": managed_vfio_xml("arch-dev-vfio", planned, kvmfr=True)},
    ]
    accepted = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(lease))
    assert accepted.returncode == 0, accepted.stderr
    running = dict(lease, active_names=["arch-dev-vfio"])
    refused = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(running))
    assert refused.returncode == 2 and "in use by running domain arch-dev-vfio" in refused.stderr

    transport = dict(lease, active_names=["lg-only"])
    transport["domains"] = lease["domains"] + [{"name": "lg-only", "xml": managed_vfio_xml("lg-only", [], kvmfr=True)}]
    refused = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(transport))
    assert refused.returncode == 2 and "/dev/kvmfr0 is in use by running domain lg-only" in refused.stderr

    port_collision = dict(safe_payload)
    port_collision["domains"] = [
        {"name": "win11clean-test", "xml": domain_xml("win11clean-test", planned)},
        {"name": "other", "xml": domain_xml("other", [], port="5900")},
    ]
    port_collision["active_names"] = ["other"]
    refused = run(sys.executable, str(VFIO_REGISTRY), stdin=json.dumps(port_collision))
    assert refused.returncode == 2 and "fixed SPICE port" in refused.stderr


def test_xml_contract() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        expected = root / "expected.xml"
        actual = root / "actual.xml"
        expected.write_text(domain_xml("vm", ["0000:01:00.0", "0000:01:00.1"]), encoding="utf-8")
        actual.write_text(domain_xml("vm", ["0000:01:00.0", "0000:01:00.1"]), encoding="utf-8")
        ok = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual))
        assert ok.returncode == 0, ok.stderr
        actual.write_text(domain_xml("vm", ["0000:02:00.0", "0000:02:00.1"]), encoding="utf-8")
        drift = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual))
        assert drift.returncode == 1 and "hostdev_bdfs" in drift.stderr

        current_metadata_namespace = (
            "https://github.com/importriri/hyperlab-ansible/hyperlab/1"
        )
        legacy_metadata_namespace = (
            "https://github.com/importriri/privatestack-ansible/hyperlab/1"
        )
        metadata_attributes = (
            "schema='1' image='arch' lifecycle='permanent' "
            "device-profile='vfio' network-profile='dev'"
        )
        expected.write_text(
            f"<domain><metadata><hyperlab:instance xmlns:hyperlab='{current_metadata_namespace}' "
            f"{metadata_attributes}/></metadata><devices/></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            f"<domain><metadata><hyperlab:instance xmlns:hyperlab='{legacy_metadata_namespace}' "
            f"{metadata_attributes}/></metadata><devices/></domain>",
            encoding="utf-8",
        )
        legacy_metadata = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert legacy_metadata.returncode == 0, legacy_metadata.stderr

        actual.write_text(
            "<domain><metadata><foreign:instance xmlns:foreign='urn:foreign' "
            f"{metadata_attributes}/></metadata><devices/></domain>",
            encoding="utf-8",
        )
        foreign_metadata = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert foreign_metadata.returncode == 1 and "metadata" in foreign_metadata.stderr

        actual.write_text(
            "<domain><metadata>"
            f"<current:instance xmlns:current='{current_metadata_namespace}' {metadata_attributes}/>"
            f"<legacy:instance xmlns:legacy='{legacy_metadata_namespace}' {metadata_attributes}/>"
            "</metadata><devices/></domain>",
            encoding="utf-8",
        )
        duplicate_metadata = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert duplicate_metadata.returncode == 2
        assert "multiple supported HyperLab metadata instances" in duplicate_metadata.stderr

        expected.write_text(
            "<domain><devices><disk device='disk'><source file='/disk.qcow2'>"
            "<seclabel model='dac' relabel='no'/></source></disk></devices></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            "<domain><devices><disk device='disk'><source file='/disk.qcow2'/>"
            "</disk></devices></domain>",
            encoding="utf-8",
        )
        missing_dac = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert missing_dac.returncode == 1 and "disk_dac_relabel" in missing_dac.stderr
        legacy_dac = run(
            sys.executable,
            str(XML_CONTRACT),
            "--expected",
            str(expected),
            "--actual",
            str(actual),
            "--allow-legacy-missing-dac-relabel",
        )
        assert legacy_dac.returncode == 0, legacy_dac.stderr

        expected.write_text(
            "<domain><devices><sound model='ich9'><codec type='output'/>"
            "<audio id='1'/></sound><audio id='1' type='spice'/></devices></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            "<domain><devices><audio id='1' type='spice'/></devices></domain>",
            encoding="utf-8",
        )
        missing_sound = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert missing_sound.returncode == 1 and "sound_model" in missing_sound.stderr
        legacy_sound = run(
            sys.executable,
            str(XML_CONTRACT),
            "--expected",
            str(expected),
            "--actual",
            str(actual),
            "--allow-legacy-missing-spice-sound",
        )
        assert legacy_sound.returncode == 0, legacy_sound.stderr

        # A domain defined with the duplex codec is recognised as legacy,
        # never as the playback-only contract, and nothing else passes.
        for codec, strict_ok, legacy_ok in (("duplex", False, True), ("micro", False, False),
                                            ("output", True, True)):
            actual.write_text(
                f"<domain><devices><sound model='ich9'><codec type='{codec}'/>"
                "<audio id='1'/></sound><audio id='1' type='spice'/></devices></domain>",
                encoding="utf-8",
            )
            strict = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected),
                         "--actual", str(actual))
            legacy = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected),
                         "--actual", str(actual), "--allow-legacy-duplex-codec")
            assert (strict.returncode == 0) is strict_ok, (codec, strict.stderr)
            assert (legacy.returncode == 0) is legacy_ok, (codec, legacy.stderr)

        actual.write_text(
            "<domain><devices><sound model='ac97'><audio id='1'/></sound>"
            "<audio id='1' type='spice'/></devices></domain>",
            encoding="utf-8",
        )
        unsafe_sound = run(
            sys.executable,
            str(XML_CONTRACT),
            "--expected",
            str(expected),
            "--actual",
            str(actual),
            "--allow-legacy-missing-spice-sound",
        )
        assert unsafe_sound.returncode == 1 and "sound_model" in unsafe_sound.stderr

        expected.write_text(
            "<domain><devices><disk device='disk'><source file='/disk.qcow2'>"
            "<seclabel model='dac' relabel='no'/></source></disk></devices></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            "<domain><devices><disk device='disk'><source file='/disk.qcow2'>"
            "<seclabel model='dac' relabel='yes'/></source></disk></devices></domain>",
            encoding="utf-8",
        )
        unsafe_dac = run(
            sys.executable,
            str(XML_CONTRACT),
            "--expected",
            str(expected),
            "--actual",
            str(actual),
            "--allow-legacy-missing-dac-relabel",
        )
        assert unsafe_dac.returncode == 1 and "disk_dac_relabel" in unsafe_dac.stderr

        actual.write_text(
            "<domain><devices><disk device='disk'><source file='/disk.qcow2'>"
            "<seclabel model='selinux' relabel='no'/></source></disk></devices></domain>",
            encoding="utf-8",
        )
        foreign_label = run(
            sys.executable,
            str(XML_CONTRACT),
            "--expected",
            str(expected),
            "--actual",
            str(actual),
            "--allow-legacy-missing-dac-relabel",
        )
        assert foreign_label.returncode == 1 and "disk_security_labels" in foreign_label.stderr

        expected.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='q35'>hvm</type>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='pc-q35-11.0'>hvm</type>"
            "<firmware><feature enabled='yes' name='secure-boot'/>"
            "<feature enabled='no' name='enrolled-keys'/></firmware>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        canonical = run(sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual))
        assert canonical.returncode == 0, canonical.stderr

        actual.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='pc-i440fx-11.0'>hvm</type>"
            "<firmware><feature enabled='yes' name='secure-boot'/>"
            "<feature enabled='no' name='enrolled-keys'/></firmware>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        wrong_chipset = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert wrong_chipset.returncode == 1 and "machine" in wrong_chipset.stderr

        expected.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='pc-q35-10.0'>hvm</type>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='pc-q35-11.0'>hvm</type>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        pinned_version = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert pinned_version.returncode == 1 and "machine" in pinned_version.stderr

        expected.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='q35'>hvm</type>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )

        actual.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='pc-q35-11.0'>hvm</type>"
            "<firmware><feature enabled='yes' name='secure-boot'/>"
            "<feature enabled='yes' name='enrolled-keys'/></firmware>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        secure_drift = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert secure_drift.returncode == 1 and "enrolled_keys" in secure_drift.stderr

        expected.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='q35'>hvm</type>"
            "<firmware><feature enabled='yes' name='secure-boot'/>"
            "<feature enabled='yes' name='enrolled-keys'/></firmware>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        actual.write_text(
            "<domain><os firmware='efi'><type arch='x86_64' machine='pc-q35-11.0'>hvm</type>"
            "<firmware><feature enabled='yes' name='secure-boot'/>"
            "<feature enabled='no' name='enrolled-keys'/></firmware>"
            "</os><devices/></domain>",
            encoding="utf-8",
        )
        secure_required = run(
            sys.executable, str(XML_CONTRACT), "--expected", str(expected), "--actual", str(actual)
        )
        assert secure_required.returncode == 1 and "enrolled_keys" in secure_required.stderr


def test_role_structure() -> None:
    role = ROOT / "roles/guest/tasks"
    text = "\n".join(path.read_text(encoding="utf-8") for path in role.glob("*.yml"))
    assert "ansible.builtin.shell" not in text
    assert "guest_confirm_destroy == guest_plan.name" in text
    assert "guest_confirm_reset == guest_plan.name" in text
    assert "guest_confirm_stop == guest_plan.name" in text
    create = (role / "create.yml").read_text(encoding="utf-8")
    validate = (role / "validate.yml").read_text(encoding="utf-8")
    state = (ROOT / "roles/guest/templates/state.yml.j2").read_text(encoding="utf-8")
    assert create.index("Require safe host-local SSH public keys") < create.index(
        "Validate an already-created guest instead of recreating it"
    )
    assert "cloud_init_user | default('')" in validate
    assert "cloud_init_ssh_public_keys | default([])" in validate
    assert "runtime key while reusing an old seed" in validate
    assert "cloud_init_ssh_public_keys:" in state
    zone_read = create.index("Read the hypervisor time zone for a new Machine")
    zone_check = create.index("Refuse an unknown time zone before any seed is written")
    assert zone_read < zone_check < create.index("Render secret-free cloud-init user data")
    zone_block = create[zone_read:zone_check]
    assert "follow: false" in zone_block
    assert "guest_create_new_transaction" in zone_block
    assert "'UTC' if not guest_host_localtime.stat.exists" in zone_block
    assert "guest_resolved_timezone is match(guest_timezone_pattern)" in create
    assert "'..' not in guest_resolved_timezone" in create
    assert "timezone" not in validate and "timezone" not in state
    admin_read = create.index("Resolve the administrator group of the new Machine's distribution")
    admin_check = create.index("Refuse a distribution without a reviewed administrator group")
    assert admin_read < admin_check < create.index("Render secret-free cloud-init user data")
    assert "guest_create_new_transaction" in create[admin_read:admin_check]
    assert "guest_admin_group" not in validate and "guest_admin_group" not in state
    guest_vars = yaml.safe_load((ROOT / "group_vars/all/guest.yml").read_text(encoding="utf-8"))
    admin_groups = guest_vars["guest_admin_groups"]
    assert admin_groups["archlinux"] == "wheel" and admin_groups["fedora"] == "wheel"
    assert admin_groups["debian"] == "sudo"
    assert "root" not in admin_groups.values()
    for manifest in sorted((ROOT / "images").glob("*.yml")):
        image = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        if image.get("os_family") == "linux":
            family = re.sub(r"[0-9.]+$", "", image["os_variant"])
            assert family in admin_groups, f"{manifest.name}: no administrator group for {family}"
    assert guest_vars["guest_cloud_init_timezone"] == ""
    zone = re.compile(guest_vars["guest_timezone_pattern"].strip())
    for good in ("Europe/Rome", "UTC", "America/Argentina/Buenos_Aires", "Etc/GMT+1"):
        assert zone.fullmatch(good), good
    for bad in ("", "Europe/Rome\nruncmd: [x]", "/etc/passwd", "Europe/../x", "a b"):
        assert not zone.fullmatch(bad), bad
    assert "- -F\n              - qcow2" in create
    assert "guest_plan.base_path" not in "\n".join(
        line for line in create.splitlines() if "state: absent" in line
    )
    destroy = (role / "destroy.yml").read_text(encoding="utf-8")
    assert "guest_plan.base_path" not in destroy
    template = (ROOT / "roles/guest/templates/domain.xml.j2").read_text(encoding="utf-8")
    assert "<hostdev" in template
    assert "qemu:commandline" in template
    assert "guest_vfio.looking_glass_device" in template
    assert "org.qemu.guest_agent.0" in template
    main = (role / "main.yml").read_text(encoding="utf-8")
    assert "vfio.yml" in main
    assert "guest_plan.lock_path" in main
    start = (role / "start.yml").read_text(encoding="utf-8")
    assert "guest_plan.gpu_lock_path" in start
    assert "vfio-registry.yml" in start
    assert "guest_gpu_lock_release.rc != 0" in start


def main() -> int:
    tests = [
        test_inspect_transaction,
        test_inspect_run,
        test_standard_plan,
        test_vfio_plan,
        test_domain_templates,
        test_disposable_seed,
        test_disposable_start_proof,
        test_start_locks,
        test_lock_names,
        test_registry_lock,
        test_update_from_store_locks,
        test_lock_tool,
        test_state_guard,
        test_memory,
        test_vfio_registry,
        test_xml_contract,
        test_role_structure,
    ]
    for test in tests:
        test()
    print("guest contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
