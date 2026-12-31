#!/usr/bin/env python3
"""A spec may declare a GPU lease, and its domain has two reviewed shapes (ADR 0019).

  1. The planner and the spec schema take gpu_lease: optional, and nothing
     else, for a vfio spec. The planner wants a Linux image that supports
     both devices, and gives null to every spec without the key.
  2. The two shapes of a lease plan differ only in the GPU functions, the
     Looking Glass command line with its namespace, the CPU pinning and the
     gpu-lease attribute. The domain XML guard reads both.
  3. A plan without the lease renders what it rendered before: no attribute,
     no added byte, whatever shape is asked for, with the whitespace rules of
     Ansible's template module as with Jinja's own.
  4. The hook's side is in tests/gpu_handoff_xml_contract.py, which hands it
     the two shapes made here.
  5. Without guest_gpu_render a lease plan renders the GPU shape, through
     Ansible too, and a shape nobody reviewed renders nothing.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml
from jinja2 import UndefinedError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import guest_contract  # noqa: E402
from schema_validate import RepositoryValidator  # noqa: E402

HL = "https://github.com/importriri/hyperlab-ansible/hyperlab/1"
QEMU = "http://libvirt.org/schemas/domain/qemu/1.0"
NAME = "lease-test"
# The planner only names paths below the store: one name for all plans keeps
# their renders comparable.
STORE = "/var/lib/lease-fixture"
MEMORY_MB = 4096
NOT_A_LEASE: tuple[Any, ...] = ("required", "Optional", "", True, None, ["optional"])
BOTH = {"standard": True, "vfio": True, "cloud_init": True, "qemu_guest_agent": True}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load_guard() -> Any:
    spec = importlib.util.spec_from_file_location("guest_xml_contract", ROOT / "tools/guest_xml_contract.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lease_fixture(directory: Path) -> Path:
    """A Linux image that supports both devices, and a vfio spec with the lease."""
    spec_path, _ = guest_contract.standard_fixture(directory)
    manifest_path = directory / "images/debian.yml"
    manifest = yaml.safe_load(manifest_path.read_text())
    manifest["supports"] = dict(BOTH)
    guest_contract.write_yaml(manifest_path, manifest)
    spec = yaml.safe_load(spec_path.read_text())
    spec.update({
        "name": NAME, "lifecycle": "permanent", "device_profile": "vfio", "network_profile": "dev",
        "resources": {"memory_mb": MEMORY_MB, "vcpus": 4, "disk_gib": None},
        "looking_glass": True, "looking_glass_mode": "linux-experimental", "gpu_lease": "optional",
    })
    lease_spec = spec_path.with_name(f"{NAME}.yml")
    guest_contract.write_yaml(lease_spec, spec)
    return lease_spec


def ask_planner(spec_changes: dict[str, Any] | None = None, dropped: tuple[str, ...] = (),
                manifest_changes: dict[str, Any] | None = None) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        spec_path = lease_fixture(root)
        spec = {**yaml.safe_load(spec_path.read_text()), **(spec_changes or {})}
        for key in dropped:
            del spec[key]
        guest_contract.write_yaml(spec_path, spec)
        manifest_path = root / "images/debian.yml"
        guest_contract.write_yaml(
            manifest_path, {**yaml.safe_load(manifest_path.read_text()), **(manifest_changes or {})})
        return guest_contract.run(sys.executable, str(guest_contract.PLAN), "--root", str(root),
                                  "--spec", str(spec_path), "--store", STORE)


def planned(**request: Any) -> dict[str, Any]:
    result = ask_planner(**request)
    require(result.returncode == 0, f"the plan refused {request}: {result.stderr}")
    return json.loads(result.stdout)


def host_view(plan: dict[str, Any]) -> dict[str, Any]:
    """What tools/vfio_plan.py says of the reference host, CPU pinning included."""
    with tempfile.TemporaryDirectory() as td:
        _, _, report, profiles, trust = guest_contract.vfio_fixture(Path(td))
        result = guest_contract.build_vfio_plan(plan, report, profiles, trust)
    require(result.returncode == 0, result.stderr)
    return json.loads(result.stdout)


def template_variables(plan: dict[str, Any], vfio: dict[str, Any], shape: str | None = None) -> dict[str, Any]:
    looking = yaml.safe_load((ROOT / "group_vars/all/looking-glass.yml").read_text())
    return {
        "guest_plan": plan, "guest_resolved_memory_mb": MEMORY_MB, "guest_vfio": vfio,
        "hyperlab_looking_glass_spice_socket_dir": looking["hyperlab_looking_glass_spice_socket_dir"],
        **({} if shape is None else {"guest_gpu_render": shape}),
    }


def render(plan: dict[str, Any], vfio: dict[str, Any], shape: str | None = None, *, trim: bool = False) -> str:
    """One render; trim is the rule Ansible's template module follows."""
    env = guest_contract.template_env()
    env.trim_blocks = trim
    return env.get_template("domain.xml.j2").render(**template_variables(plan, vfio, shape))


def lease_shapes() -> tuple[str, str, str]:
    """The name and the two shapes, with and without the GPU, of one lease plan."""
    plan = planned()
    vfio = host_view(plan)
    return plan["name"], render(plan, vfio, "with"), render(plan, vfio, "without")


def check_planner() -> None:
    require(planned()["gpu_lease"] == "optional", "contract 1: a lease spec does not plan its lease")
    ordinary = planned(dropped=("gpu_lease",))
    require("gpu_lease" in ordinary and ordinary["gpu_lease"] is None,
            "contract 1: a vfio spec without the key does not plan gpu_lease: null")
    standard = {"device_profile": "standard", "looking_glass": False}
    plain = planned(spec_changes=standard, dropped=("gpu_lease", "looking_glass_mode"))
    require("gpu_lease" in plain and plain["gpu_lease"] is None,
            "contract 1: a standard spec does not plan gpu_lease: null")
    windows = {"os_family": "windows", "supports": {**BOTH, "cloud_init": False}}
    # The same Windows spec without the lease is a good one: only the lease is refused.
    no_glass = {"looking_glass": False}
    planned(spec_changes=no_glass, dropped=("gpu_lease", "looking_glass_mode"), manifest_changes=windows)
    vfio_only = {"supports": {**BOTH, "standard": False}}
    planned(dropped=("gpu_lease",), manifest_changes=vfio_only)
    refused = [
        ("a standard device", "gpu_lease requires device_profile vfio",
         {"spec_changes": standard, "dropped": ("looking_glass_mode",)}),
        ("a Windows image", "gpu_lease requires a Linux image",
         {"spec_changes": no_glass, "dropped": ("looking_glass_mode",), "manifest_changes": windows}),
        ("an image without standard support", "does not support standard guests, which gpu_lease requires",
         {"manifest_changes": vfio_only}),
        ("an image without vfio support", "does not support vfio guests",
         {"manifest_changes": {"supports": {**BOTH, "vfio": False}}}),
        *((f"the value {value!r}", "spec.gpu_lease must be optional or absent", {"spec_changes": {"gpu_lease": value}})
          for value in NOT_A_LEASE),
    ]
    for label, reason, request in refused:
        result = ask_planner(**request)
        require(result.returncode == 2 and not result.stdout and reason in result.stderr,
                f"contract 1: the lease on {label} is not refused with {reason!r}: "
                f"{result.returncode}: {result.stderr}")


def check_schema() -> None:
    schema = yaml.safe_load((ROOT / "schemas/vm-spec.v1.yml").read_text())
    with tempfile.TemporaryDirectory() as td:
        spec_path = lease_fixture(Path(td))
        spec = yaml.safe_load(spec_path.read_text())

    def problems(document: dict[str, Any]) -> list[str]:
        validator = RepositoryValidator(ROOT)
        validator.valid_domains = validator.domains()
        validator.check_document(spec_path, document, schema)
        return validator.result.errors

    require(problems(spec) == [], f"contract 1: the schema refuses a lease spec: {problems(spec)}")
    for value in NOT_A_LEASE:
        found = problems({**spec, "gpu_lease": value})
        require(len(found) == 1 and "gpu_lease" in found[0], f"contract 1: the schema's answer to {value!r}: {found}")


def instance(root: ET.Element) -> ET.Element:
    found = root.findall(f"./metadata/{{{HL}}}instance")
    require(len(found) == 1, "the render has no single metadata element")
    return found[0]


def without_the_gpu(xml: str) -> str:
    """The GPU shape with, taken out one by one, exactly what a run without the GPU has not."""
    root = ET.fromstring(xml)
    devices, disk, cpu = (root.find(path) for path in ("./devices", "./devices/disk/driver", "./cpu"))
    assert devices is not None and disk is not None and cpu is not None
    for parent, tag, count in ((devices, "hostdev", 2), (root, f"{{{QEMU}}}commandline", 1),
                               (root, "iothreads", 1), (root, "cputune", 1), (cpu, "topology", 1)):
        found = parent.findall(tag)
        require(len(found) == count, f"contract 2: the GPU shape has {len(found)} {tag}, not {count}")
        for node in found:
            parent.remove(node)
    require(disk.attrib.pop("iothread", None) == "1", "contract 2: the GPU shape's disk has no iothread")
    require(instance(root).get("gpu-lease") == "with", "contract 2: the GPU shape does not say gpu-lease=with")
    instance(root).set("gpu-lease", "without")
    return canonical(ET.tostring(root, encoding="unicode"))


def canonical(xml: str) -> str:
    return ET.canonicalize(xml, strip_text=True, rewrite_prefixes=True)


def check_shapes(directory: Path) -> None:
    guard = load_guard()
    plan = planned()
    vfio = host_view(plan)
    require(vfio["cpu_pinning"]["enabled"] is True, "the reference host pins no CPU: the shapes prove nothing")
    for trim in (False, True):
        shapes = {shape: render(plan, vfio, shape, trim=trim) for shape in ("with", "without")}
        require(f'xmlns:qemu="{QEMU}"' in shapes["with"], "contract 2: the GPU shape lost the qemu namespace")
        require(QEMU not in shapes["without"], "contract 2: the GPU-less shape still names the qemu namespace")
        require(instance(ET.fromstring(shapes["without"])).get("gpu-lease") == "without",
                "contract 2: the GPU-less shape does not say gpu-lease=without")
        require(canonical(shapes["without"]) == without_the_gpu(shapes["with"]),
                "contract 2: the shapes differ in something else than the GPU, Looking Glass and the pinning")
        signatures = {}
        for shape, xml in shapes.items():
            path = directory / f"{shape}.xml"
            path.write_text(xml)
            signatures[shape] = guard.signature(path)
        differing = {key for key, value in signatures["with"].items() if signatures["without"][key] != value}
        require(differing == {"hostdev_bdfs", "qemu_args", "cpu_pinning", "metadata"},
                f"contract 2: the domain XML guard sees other differences: {sorted(differing)}")
        require(all(signatures["without"][key] == [] for key in ("hostdev_bdfs", "qemu_args", "cpu_pinning")),
                "contract 2: the domain XML guard still reads GPU parts in the GPU-less shape")


def check_other_plans() -> None:
    lease = planned()
    vfio = host_view(lease)
    ordinary = planned(dropped=("gpu_lease",))
    standard = planned(spec_changes={"device_profile": "standard", "looking_glass": False},
                       dropped=("gpu_lease", "looking_glass_mode"))
    for trim in (False, True):
        for label, plan, host in (("VFIO", ordinary, vfio), ("standard", standard, {})):
            xml = render(plan, host, trim=trim)
            require("gpu-lease" not in xml, f"contract 3: a {label} plan without the lease carries gpu-lease")
            require(xml.startswith('<domain type="kvm"') and xml.endswith("</domain>\n"),
                    f"contract 3: a {label} render gained text around its domain")
            hand_built = {key: value for key, value in plan.items() if key != "gpu_lease"}
            for shape in (None, "with", "without"):
                require(render(plan, host, shape, trim=trim) == xml == render(hand_built, host, shape, trim=trim),
                        f"contract 3: a {label} plan without the lease follows the shape {shape}")
        # The GPU shape is the reviewed VFIO render and one attribute, byte for byte.
        attribute = ' gpu-lease="with"'
        with_gpu = render(lease, vfio, "with", trim=trim)
        require(with_gpu.count(attribute) == 1, "contract 2: the GPU shape does not say gpu-lease=with")
        require(with_gpu.replace(attribute, "") == render(ordinary, vfio, trim=trim),
                "contract 3: the GPU shape is not the VFIO render plus its attribute")


def check_default(directory: Path) -> None:
    plan = planned()
    vfio = host_view(plan)
    for trim in (False, True):
        require(render(plan, vfio, trim=trim) == render(plan, vfio, "with", trim=trim),
                "contract 5: a lease plan does not render the GPU shape by itself")
    unreviewed = ("Without", "standard", "", None, False)
    for shape in unreviewed:
        try:
            guest_contract.template_env().get_template("domain.xml.j2").render(
                **{**template_variables(plan, vfio), "guest_gpu_render": shape})
        except UndefinedError:
            continue
        raise AssertionError(f"contract 5: the shape {shape!r} rendered a domain")

    # Ansible has its own undefined values and whitespace rules: the same
    # answers must come from the module the role uses.
    cases = [(None, "default"), ("with", "with"), ("without", "without"), ("standard", "unreviewed")]
    tasks: list[dict[str, Any]] = []
    for shape, label in cases:
        tasks.append({
            "name": f"Render {label}",
            "ansible.builtin.template": {"src": str(ROOT / "roles/guest/templates/domain.xml.j2"),
                                         "dest": str(directory / f"ansible-{label}.xml"), "mode": "0600"},
            **({} if shape is None else {"vars": {"guest_gpu_render": shape}}),
            **({"register": "unreviewed", "ignore_errors": True} if label == "unreviewed" else {}),
        })
    tasks.append({"name": "Require the refusal of the unreviewed shape", "ansible.builtin.assert": {
        "that": ["unreviewed is failed", "\"no attribute 'standard'\" in unreviewed.msg"]}})
    argv, environment = guest_contract.playbook_invocation(
        directory, [{"name": "Render the lease shapes", "hosts": "localhost", "connection": "local",
                     "gather_facts": False, "tasks": tasks}],
        {**template_variables(plan, vfio), "ansible_python_interpreter": sys.executable})
    result = subprocess.run(argv, cwd=directory, env=environment, text=True, capture_output=True, check=False)
    require(result.returncode == 0, f"contract 5: Ansible's renders failed: {result.stdout}{result.stderr}")
    for label, shape in (("default", "with"), ("with", "with"), ("without", "without")):
        require((directory / f"ansible-{label}.xml").read_text() == render(plan, vfio, shape, trim=True),
                f"contract 5: Ansible's {label} render is not the {shape} shape")
    require(not (directory / "ansible-unreviewed.xml").exists(), "contract 5: Ansible rendered an unreviewed shape")


def main() -> int:
    check_planner()
    check_schema()
    with tempfile.TemporaryDirectory() as td:
        check_shapes(Path(td))
        check_other_plans()
        check_default(Path(td))
    print("GPU lease shapes contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
