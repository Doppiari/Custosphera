#!/usr/bin/env python3
"""Validation takes a GPU lease Machine in either reviewed shape and says which (ADR 0019).

  1. tools/guest_xml_contract.py --alternative accepts the expected file or
     the alternative, exactly, and names the one that matched. No legacy flag
     goes with it, and without it the answers are what they were. On these
     definitions it also reads every kind of host device and whether there is
     CPU pinning; for any other Machine it does not.
  2. Validation of a lease plan renders and checks both shapes, and takes
     guest_domain_gpu_run from the tool's answer. Neither shape: refused.
  3. An older contract of a lease Machine is recognised only in the GPU shape.
  4. A plan without the lease is compared as before and observes no shape.
  5. A later render keeps the shape validation observed; a new Machine has the
     GPU. A start asked for no shape runs the one it finds and defines nothing.
  6. guest_gpu_render is only ever a template task's own variable.

The tasks are the role's own, run on the guest memory bench: a recording
libvirt and temporary files instead of the host's.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

import guest_contract as guest
from gpu_lease_shapes_contract import host_view, lease_shapes, planned
from guest_memory_bench import ROLE, Bench

TOOL = guest.XML_CONTRACT
LEGACY_FLAGS = ("--allow-legacy-missing-dac-relabel", "--allow-legacy-missing-spice-sound",
                "--allow-legacy-duplex-codec", "--allow-legacy-shared-identity")
VALIDATION = "Verify the managed domain contract in a transient directory"
OBSERVED = "guest_domain_gpu_run"
RENDER = "guest_gpu_render"
REFUSED = "The inactive domain differs from the managed contract."
PLAYBACK, DUPLEX = '<codec type="output"/>', '<codec type="duplex"/>'
# What the recorded GPU policy step of a managed Machine leaves among the calls.
POLICY = ["python", "-c", "pass", "policy", "ensure"]
DAC = '        <seclabel model="dac" relabel="no"/>\n'
HOSTDEV = ('    <hostdev mode="subsystem" type="pci" managed="yes">\n      <source>\n'
           '        <address domain="0x0000" bus="0x01" slot="0x00" function="0x0"/>\n'
           '      </source>\n    </hostdev>\n')
USB = '    <hostdev mode="subsystem" type="usb" managed="yes"/>\n'
MDEV = '    <hostdev mode="subsystem" type="mdev" model="vfio-pci"/>\n'
VCPU = '<vcpu placement="static">'
# Each part of the reviewed pinning that a run without the GPU must not have:
# where it goes in the GPU-less definition, and what is put there.
PINNING = {
    "cputune": ("  <os", '  <cputune>\n    <vcpupin vcpu="0" cpuset="2"/>\n  </cputune>\n  <os'),
    "iothreads": ("  <os", "  <iothreads>1</iothreads>\n  <os"),
    "disk iothread": ('discard="unmap"', 'discard="unmap" iothread="1"'),
    "vcpu cpuset": (VCPU, '<vcpu placement="static" cpuset="2-5">'),
    "topology": ('check="none" migratable="off"/>',
                 'check="none" migratable="off"><topology sockets="1" cores="2" threads="2"/></cpu>'),
}


def changed(text: str, old: str, new: str) -> str:
    """One replacement that must have something to replace, exactly once."""
    if text.count(old) != 1:
        raise AssertionError(f"{old!r} is there {text.count(old)} times")
    return text.replace(old, new)


def with_hostdev(text: str, device: str = HOSTDEV) -> str:
    return changed(text, "  </devices>\n", device + "  </devices>\n")


class Tool(unittest.TestCase):
    """Contract 1: the comparison itself."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        _, self.with_gpu, self.without_gpu = lease_shapes()
        for name, text in (("expected", self.with_gpu), ("alternative", self.without_gpu)):
            (self.root / name).write_text(text)

    def compare(self, actual: str, *options: str, alternative: bool = True) -> subprocess.CompletedProcess[str]:
        (self.root / "actual").write_text(actual)
        extra = ("--alternative", str(self.root / "alternative")) if alternative else ()
        return guest.run(sys.executable, str(TOOL), "--expected", str(self.root / "expected"),
                         "--actual", str(self.root / "actual"), *extra, *options)

    def test_either_shape_is_named(self) -> None:
        for actual, name in ((self.with_gpu, "expected"), (self.without_gpu, "alternative")):
            with self.subTest(name):
                result = self.compare(actual)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (0, f"domain XML contract: OK ({name})\n", ""))

    def test_neither_shape_is_refused(self) -> None:
        cases = {
            "GPU-less with a host device": (with_hostdev(self.without_gpu), "hostdev_bdfs"),
            "the GPU shape that says without": (
                changed(self.with_gpu, 'gpu-lease="with"', 'gpu-lease="without"'), "metadata"),
            "the GPU-less shape that says with": (
                changed(self.without_gpu, 'gpu-lease="without"', 'gpu-lease="with"'), "hostdev_bdfs"),
            "GPU-less that says nothing": (
                changed(self.without_gpu, ' gpu-lease="without"', ""), "metadata"),
            "GPU-less with a capture device": (changed(self.without_gpu, PLAYBACK, DUPLEX), "sound_codec"),
            "the GPU shape with a capture device": (changed(self.with_gpu, PLAYBACK, DUPLEX), "sound_codec"),
            "GPU-less with a USB host device": (with_hostdev(self.without_gpu, USB), "other_hostdevs"),
            "GPU-less with an mdev host device": (with_hostdev(self.without_gpu, MDEV), "other_hostdevs"),
            "the GPU shape with a USB host device": (with_hostdev(self.with_gpu, USB), "other_hostdevs"),
            "the GPU shape without its pinned topology": (
                re.sub(r"\n *<topology [^>]*/>", "", self.with_gpu), "cpu_pinning"),
            **{f"GPU-less with the pinning's {part}": (changed(self.without_gpu, old, new), "cpu_pinning")
               for part, (old, new) in PINNING.items()},
        }
        for label, (actual, field) in cases.items():
            with self.subTest(label):
                result = self.compare(actual)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                first, second = result.stderr.split("domain XML contract drift from the alternative:\n")
                self.assertTrue(first.startswith("domain XML contract drift:\n- "), result.stderr)
                self.assertTrue(second.startswith("- "), result.stderr)
                self.assertIn(f"- {field}: ", result.stderr)

    def test_no_legacy_flag_beside_an_alternative(self) -> None:
        for flag in LEGACY_FLAGS:
            for actual in (self.with_gpu, self.without_gpu, changed(self.with_gpu, PLAYBACK, DUPLEX)):
                with self.subTest(flag):
                    result = self.compare(actual, flag)
                    self.assertEqual((result.returncode, result.stdout), (2, ""))
                    self.assertIn("--alternative", result.stderr)

    def test_the_alternative_is_checked_like_the_others(self) -> None:
        unsafe = changed(self.without_gpu, "<clipboard",
                         '<listen type="address" address="0.0.0.0"/><clipboard')
        (self.root / "alternative").write_text(unsafe)
        for actual in (self.with_gpu, unsafe):
            result = self.compare(actual)
            self.assertEqual((result.returncode, result.stdout), (1, ""))
            self.assertIn("- alternative: spice graphics listens on '0.0.0.0', not loopback", result.stderr)
        (self.root / "alternative").write_text("<domain>")
        self.assertEqual(self.compare(self.with_gpu).returncode, 2)
        (self.root / "alternative").unlink()
        self.assertEqual(self.compare(self.with_gpu).returncode, 2)

    def test_without_an_alternative_nothing_changed(self) -> None:
        ok = (0, "domain XML contract: OK\n", "")
        duplex = changed(self.with_gpu, PLAYBACK, DUPLEX)
        for label, actual, options, answer in (
                ("equal", self.with_gpu, (), ok),
                ("legacy", duplex, ("--allow-legacy-duplex-codec",), ok),
                ("drift", duplex, (), (1, "", "domain XML contract drift:\n"
                                              "- sound_codec: expected 'output', got 'duplex'\n"))):
            with self.subTest(label):
                result = self.compare(actual, *options, alternative=False)
                self.assertEqual((result.returncode, result.stdout, result.stderr), answer)
        self.assertEqual(self.compare(self.without_gpu, alternative=False).returncode, 1)


    def test_other_machines_are_read_as_before(self) -> None:
        """Without the lease attribute the added fields say nothing, whatever the definition holds."""
        plain = changed(self.without_gpu, ' gpu-lease="without"', "")
        (self.root / "expected").write_text(plain)
        for label, actual in (("USB", with_hostdev(plain, USB)),
                              *((part, changed(plain, old, new)) for part, (old, new) in PINNING.items())):
            with self.subTest(label):
                result = self.compare(actual, alternative=False)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (0, "domain XML contract: OK\n", ""))


class LeaseBench(Bench):
    """dev-01 with the lease, validated by the role's own comparison block. It holds no test.

    Its plan is one the planner gives: a managed Machine on a Linux image, the
    only kind that may have the lease.
    """

    def setUp(self) -> None:
        super().setUp()
        self.lease_plan()
        checker = self.root / "schema-check"
        checker.write_text(f"#!/bin/sh\nprintf '%s\\n' \"${{1##*/}}\" >>'{self.root}/schema'\ntest -f \"$1\"\n")
        checker.chmod(0o700)
        self.variables.update(guest_virt_xml_validate_bin=str(checker), hyperlab_qemu_identity_mode="shared",
                              guest_operation="validate")
        tasks = yaml.safe_load((ROLE / "tasks/validate.yml").read_text())
        binding = next(task for task in tasks if "guest_resolved_memory_mb" in task.get("ansible.builtin.set_fact", {}))
        block = next(task for task in tasks if task["name"] == VALIDATION)
        for task in guest.walk_tasks([block]):
            for module in ("ansible.builtin.copy", "ansible.builtin.template"):
                task.get(module, {}).pop("owner", None)
                task.get(module, {}).pop("group", None)
        (self.root / "validate.yml").write_text(yaml.safe_dump([binding, block], sort_keys=False))
        guest.write_yaml(self.root / "vfio-policy.yml", [{
            "name": "Record the GPU policy step", "check_mode": False, "changed_when": False,
            "ansible.builtin.command": {"argv": ["{{ guest_python_bin }}", *POLICY[1:-1],
                                                 "{{ guest_gpu_handoff_policy_action }}"]}}])

    def lease_plan(self, **spec: Any) -> None:
        """Plan dev-01 from a lease spec, on the paths of this bench."""
        plan = planned(spec_changes={"resources": {"memory_mb": "auto", "vcpus": 4, "disk_gib": None},
                                     "tags": ["managed-machine"], "gpu_handoff_profile": "dev", **spec})
        kept = {key: self.plan[key] for key in ("name", "image_min_memory_mb", "gpu_lock_path", "capacity_lock_path",
                                                "state_path", "xml_path")}
        self.plan.clear()
        self.plan.update(plan, **kept)
        self.variables["guest_vfio"] = host_view(plan)

    def shape(self, name: str | None = None, size: int = 16384, **variables: Any) -> str:
        """What the role's template renders for this plan, with a shape asked for or not.

        Rendered here with the whitespace rule of Ansible's template module;
        gpu_lease_shapes_contract.py holds the two renders equal.
        """
        env = guest.template_env()
        env.trim_blocks = True
        return env.get_template("domain.xml.j2").render(**{
            **self.variables, "guest_resolved_memory_mb": size,
            **({} if name is None else {RENDER: name}), **variables})


class Validation(LeaseBench):
    """Contracts 2 to 5: the role's own comparison block and its renders."""

    def validate(self, defined: str, *, before: list[dict[str, Any]] | None = None,
                 after: list[dict[str, Any]] | None = None, check: bool = False) -> str:
        """One validation of a Machine defined as given; the shape it observed is in self.observed."""
        self.again()
        for name in ("schema", "observed"):
            (self.root / name).unlink(missing_ok=True)
        failure = self.start(managed=defined, inactive=defined, check=check, entry=[
            *(before or []),
            {"ansible.builtin.include_tasks": "validate.yml"},
            {"ansible.builtin.copy": {"dest": str(self.root / "observed"),
                                      "content": "{{ {'shape': " + OBSERVED + "} | to_json }}"},
             "check_mode": False},
            *(after or []),
        ])
        observed = self.root / "observed"
        self.observed = json.loads(observed.read_text())["shape"] if observed.exists() else "<refused>"
        checked = self.root / "schema"
        self.checked = checked.read_text().splitlines() if checked.exists() else []
        self.compared = [call[2:] for call in self.calls if call[0] == "python" and call[1] == str(TOOL)]
        self.assertEqual(list(self.root.glob("privatestack-guest.*")), [], "a transient workspace was left behind")
        return failure

    def files(self, argv: list[str]) -> list[str]:
        """A comparison's argv with its workspace left out."""
        return [Path(word).name if word.startswith("/") else word for word in argv]

    def test_the_observed_shape_is_the_tools_answer(self) -> None:
        for name, check in (("with", False), ("without", False), ("without", True)):
            with self.subTest(name, check=check):
                self.assertEqual(self.validate(self.shape(name), check=check), "", self.output)
                self.assertEqual(self.observed, name)
                self.assertEqual([self.files(argv) for argv in self.compared], [
                    ["--expected", "desired.xml", "--actual", "actual.xml",
                     "--alternative", "desired-without-gpu.xml"]])
                self.assertEqual(self.checked, ["desired.xml", "desired-without-gpu.xml", "managed.xml"])
                self.assertEqual(self.commands(), ["dumpxml"])
                self.assertIn(f"dev-01 is defined {name} the GPU", self.output)

    def test_neither_shape_is_refused(self) -> None:
        failure = self.validate(with_hostdev(self.shape("without")))
        self.assertTrue(failure.startswith(REFUSED), failure)
        self.assertIn("drift from the alternative", failure)
        self.assertEqual(self.observed, "<refused>")
        self.assertEqual(self.commands(), ["dumpxml"])

    def test_an_answer_nobody_knows_is_a_failure(self) -> None:
        """A tool that says yes without saying to which shape has not answered."""
        tool = self.root / "vague.py"
        tool.write_text("print('domain XML contract: OK')\n")
        self.variables["guest_xml_contract_tool"] = str(tool)
        self.assertNotEqual(self.validate(self.shape("with")), "")
        self.assertEqual(self.observed, "<refused>")

    def test_older_contracts_only_in_the_gpu_shape(self) -> None:
        self.variables.update(guest_operation="create")
        with_gpu, without_gpu = self.shape("with"), self.shape("without")
        self.assertEqual(self.validate(changed(with_gpu, DAC, "")), "", self.output)
        self.assertEqual(self.observed, "with")
        self.assertEqual((self.root / "defined.xml").read_text(), with_gpu)
        failure = self.validate(changed(without_gpu, DAC, ""))
        self.assertTrue(failure.startswith(REFUSED), failure)
        self.assertNotIn("define", self.commands())

    def test_older_contracts_never_see_the_alternative(self) -> None:
        # Every legacy comparison runs: this one mode has all four.
        self.variables.update(hyperlab_qemu_identity_mode="per-machine", guest_machine_uid=61000,
                              guest_machine_gid=61000)
        self.assertNotEqual(self.validate(changed(self.shape("without"), PLAYBACK, DUPLEX)), "")
        strict, *legacy = [self.files(argv) for argv in self.compared]
        self.assertIn("--alternative", strict)
        flags = set()
        for argv in legacy:
            self.assertEqual(argv[:4], ["--expected", "desired.xml", "--actual", "actual.xml"])
            self.assertLessEqual(set(argv[4:]), set(LEGACY_FLAGS), argv)
            flags |= set(argv[4:])
        self.assertEqual(flags, set(LEGACY_FLAGS))

    def test_a_plan_without_the_lease_is_compared_as_before(self) -> None:
        self.plan["gpu_lease"] = None
        defined = self.shape()
        self.assertNotIn("gpu-lease", defined)
        stale = {"ansible.builtin.set_fact": {OBSERVED: "without"}}
        self.assertEqual(self.validate(defined, before=[stale]), "", self.output)
        self.assertIsNone(self.observed)
        self.assertEqual([self.files(argv) for argv in self.compared],
                         [["--expected", "desired.xml", "--actual", "actual.xml"]])
        self.assertEqual(self.checked, ["desired.xml", "managed.xml"])
        self.assertNotIn("dev-01 is defined", self.output)

    def test_a_smaller_allocation_keeps_the_shape(self) -> None:
        """The whole offline transaction, as a start enters it, on a Machine that has no GPU now."""
        self.variables.update(guest_capacity_lock_acquire={"rc": 0}, guest_operation="start")
        smaller = [{"ansible.builtin.set_fact": {"guest_resolved_memory_mb": 8192}},
                   {"ansible.builtin.include_tasks": "reconfigure.yml"}]
        self.assertEqual(self.validate(self.shape("without"), after=smaller), "", self.output)
        self.assertEqual((self.root / "defined.xml").read_text(), self.shape("without", 8192))
        self.assertEqual((self.root / "managed.xml").read_text(), self.shape("without", 8192))
        self.assertEqual(self.committed["memory_mb"], 8192)
        self.assertEqual(self.output.count("dev-01 is defined without the GPU"), 2)

    def test_a_start_runs_the_shape_it_finds(self) -> None:
        self.variables.update(guest_operation="start")
        defined = self.shape("without", 8192)
        self.assertEqual(self.start(size=8192, managed=defined, inactive=defined), "", self.output)
        self.assertEqual(self.commands().count("start"), 1)
        self.assertNotIn("define", self.commands())
        self.assertIn("dev-01 is defined without the GPU", self.output)

    def test_the_default_shape(self) -> None:
        for observed, name in (({}, "with"), ({OBSERVED: None}, "with"), ({OBSERVED: "with"}, "with"),
                               ({OBSERVED: "without"}, "without")):
            with self.subTest(observed):
                self.assertEqual(self.shape(**observed), self.shape(name))
        # A shape asked for by the task wins over the one observed.
        self.assertEqual(self.shape("with", **{OBSERVED: "without"}), self.shape("with"))

    def test_a_new_machine_has_the_gpu(self) -> None:
        """Creation's own render, before anything was observed; a reset observed the Machine it replaces."""
        tasks = yaml.safe_load((ROLE / "tasks/create.yml").read_text())
        render = next(task for task in guest.walk_tasks(tasks)
                      if task.get("ansible.builtin.template", {}).get("src") == "domain.xml.j2")
        for key in ("owner", "group"):
            render["ansible.builtin.template"].pop(key)
        self.play([render], guest_resolved_memory_mb=16384)
        self.assertEqual((self.root / "managed.xml").read_text(), self.shape("with"))
        self.play([{"ansible.builtin.set_fact": {OBSERVED: "without"}}, render], guest_resolved_memory_mb=16384)
        self.assertEqual((self.root / "managed.xml").read_text(), self.shape("without"))


class Variables(unittest.TestCase):
    """Contract 6: a fact would outrank the variable each render is given."""

    def test_who_sets_the_shape(self) -> None:
        given: list[tuple[str, str, Any]] = []
        observed: list[tuple[str, str]] = []
        for path in sorted((ROLE / "tasks").glob("*.yml")):
            for task in guest.walk_tasks(yaml.safe_load(path.read_text()) or []):
                facts = {**task.get("ansible.builtin.set_fact", {}), **task.get("set_fact", {})}
                self.assertNotIn(RENDER, facts, f"{path.name}: {task.get('name')}")
                self.assertNotEqual(task.get("register"), RENDER, f"{path.name}: {task.get('name')}")
                if OBSERVED in facts:
                    observed.append((path.name, facts[OBSERVED]))
                if RENDER in (task.get("vars") or {}):
                    module = task.get("ansible.builtin.template", {})
                    self.assertEqual(module.get("src"), "domain.xml.j2", f"{path.name}: {task.get('name')}")
                    given.append((path.name, module["dest"].rsplit("/", 1)[1], task["vars"][RENDER]))
        # Only a start chooses, once; the transaction it enters validates again
        # and says what it found (gpu_lease_start_contract.py).
        self.assertEqual([(name, value if name == "start.yml" else "") for name, value in observed],
                         [("start.yml", "{{ guest_start_gpu }}"), ("validate.yml", ""), ("validate.yml", "")])
        self.assertEqual(given, [("validate.yml", "desired.xml", "with"),
                                 ("validate.yml", "desired-without-gpu.xml", "without")])
        for directory in ("defaults", "vars"):
            for path in (ROLE / directory).glob("*.yml"):
                self.assertNotIn(RENDER, yaml.safe_load(path.read_text()) or {}, str(path))


if __name__ == "__main__":
    unittest.main()
