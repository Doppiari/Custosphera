#!/usr/bin/env python3
"""A sealed workstation image leaves the store for the owner's other computer.

The role's own tasks run under ansible-playbook, one inventory host for each
case, from the classification of the image transaction in main.yml to the
dispatch: the real export.yml, the real validate.yml, the plan
tools/image_plan.py builds, the real qemu-img and the real tools/image_export.py,
on a temporary image store that holds a small qcow2. What a temporary directory
cannot produce is asked of the tool itself: a copy cut half way, a device that
gives other bytes back, a full device and a FAT filesystem.

Without root the files validation requires of root
belong to the account that runs the contract, and the assertion is given that
name. The contract supplies the mount table and free room for the FAT and full
device cases. It injects I/O errors, file substitutions and interruptions at
specific system calls. The flush and cache ordering case records the real calls.

The role runs the tools from a checkout below a home, as it does on a real
computer. What a person sees without -v then names no account: not the
stick, not the checkout. With -v Ansible shows every command it ran, and with
it the checkout's path; the stick's path is not there even then. A refusal by
validation shows validation's own command line, as image-validate.yml does.
"""
from __future__ import annotations

import ast
import errno
import grp
import hashlib
import json
import os
import pwd
import resource
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import yaml
from jinja2 import Environment, StrictUndefined

from image_factory_contract import (
    DEFAULTS,
    LG_BUILD,
    PREPARE,
    SETTINGS,
    VALIDATE,
    Bench,
    base_manifest,
    failed,
    image_plan,
    load_tasks,
    ran,
    receipt_for,
    walk,
    write_yaml,
)
from qcow2_header_contract import create_qcow2

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/image_export.py"
MAIN = ROOT / "roles/image_factory/tasks/main.yml"
EXPORT = ROOT / "roles/image_factory/tasks/export.yml"
PLAYBOOK = ROOT / "playbooks/image-export.yml"
sys.path.insert(0, str(TOOL.parent))

# The account whose name is in the path of the checkout and of the stick, as
# /home/<account> and /run/media/<account> are on a real computer.
ACCOUNT = "carla-who-owns-the-stick"
STRANGER = b"a file of somebody else\n"
FIRST = "Inspect committed and transient image transaction paths"
STAMP = "Record that the image_factory brick is available"
DISPATCH = "Export the selected sealed image"
DIRECTORY = "Require the directory the image is exported to"
PUBLIC = "Refuse to export an image that has a public source"
ELIGIBLE = "Refuse to export anything but a sealed, generalized Linux image in the store"
VALIDATION = "Verify the base and receipt against the current manifest policy"
PLAN = "Plan the export without writing anything"
PREDICTION = "Predict the export in check mode"
PLAN_REFUSAL = "Refuse what the tool refuses before anything is written"
COPY = "Copy the image, read it back and place it beside its manifest and checksum"
COPY_REFUSAL = "Stop on a copy that failed, with the tool's own words"
COMMANDS = "Say how the other computer imports the image"
SOURCE_CHECK = ("Inspect the local import source before any managed write",
                "Refuse an unsafe or changed local import source")
GIB = 1024 * 1024 * 1024


def require(ok: bool, message: str) -> None:
    if not ok:
        raise AssertionError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(directory: Path) -> dict[str, tuple[Any, ...]]:
    """Every entry below a directory: type and mode, owner, size, when it was
    last written and last changed, and the bytes of a file, unless it is the
    sparse one of 4 GiB. Reading leaves all of them alone; a write, a chmod, a
    chown, a rename or a new name does not."""
    entries = {}
    for path in (directory, *sorted(directory.rglob("*"))):
        found = path.lstat()
        small = path.is_file() and not path.is_symlink() and found.st_size < GIB
        content = digest(path.read_bytes()) if small else None
        entries[str(path.relative_to(directory))] = (
            found.st_mode, found.st_uid, found.st_gid, found.st_size, found.st_mtime_ns, found.st_ctime_ns, content)
    return entries


def said(answer: dict[str, Any]) -> str:
    """What Ansible shows of a task's answer up to -vv: all of it but the
    module's own arguments, which only -vvv prints."""
    def shown(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: shown(inner) for key, inner in value.items() if key != "invocation"}
        if isinstance(value, list):
            return [shown(inner) for inner in value]
        return value
    return json.dumps(shown(answer))


def seen_without_v(answer: dict[str, Any]) -> str:
    """What a person sees of a task's answer without -v: all of a failure, the
    message of a debug task, and nothing of any other task."""
    if answer.get("failed"):
        return said(answer)
    if answer.get("_ansible_verbose_always"):
        return json.dumps(answer.get("msg"))
    return ""


def as_the_runner(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validation requires a base and a receipt of root. Only root can make
    them: for any other account the assertion names that account instead."""
    if os.geteuid() == 0:
        return tasks
    user = pwd.getpwuid(os.geteuid()).pw_name
    group = grp.getgrgid(os.getegid()).gr_name
    for task in walk(tasks):
        check = task.get("ansible.builtin.assert")
        if check:
            check["that"] = [condition.replace(".pw_name == 'root'", f".pw_name == '{user}'")
                             .replace(".gr_name == 'root'", f".gr_name == '{group}'") for condition in check["that"]]
    return tasks


def workstation(image_id: str) -> dict[str, Any]:
    """The manifest the Workbench writes for a capture, sealed."""
    manifest = base_manifest(image_id, windows=False)
    manifest.update({"status": "sealed", "source_type": "local", "private": True, "generalized": True,
                     "contains_personal_data": False, "virtual_size_gib": 1, "minimum_size_gib": 1,
                     "licensing": {"redistributable": False}})
    # The inspection of a guest agent claim has its own contract.
    manifest["supports"]["qemu_guest_agent"] = False
    return manifest


class Computer(Bench):
    """One computer for each inventory host: a checkout below a home, an image
    store with a sealed base and its receipt, and a mounted stick."""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        # The dispatch includes the role's task files by name, beside the play.
        (base / "export.yml").write_text(EXPORT.read_text(encoding="utf-8"), encoding="utf-8")
        (base / "validate.yml").write_text(json.dumps(as_the_runner(load_tasks(VALIDATE))), encoding="utf-8")
        # The tools are run from a checkout below the account's home.
        checkout = base / "home" / ACCOUNT / "custosphera"
        checkout.parent.mkdir(parents=True)
        checkout.symlink_to(ROOT)
        self.extra.update({"image_factory_operation": "export", "image_factory_export_dir": "{{ fixture_export_dir }}",
                           "image_factory_repository_root": str(checkout),
                           "image_factory_python_bin": "{{ fixture_python | default('%s') }}" % sys.executable})
        # A Python that can write no file longer than half the fixture's image:
        # the device of the one computer whose copy is cut half way.
        self.short = base / "python-on-a-short-device"
        self.short.write_text(f"#!{sys.executable}\nimport os, resource, sys\n"
                              "resource.setrlimit(resource.RLIMIT_FSIZE, (100000, 100000))\n"
                              "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n", encoding="utf-8")
        self.short.chmod(0o755)
        self.sticks: dict[str, Path] = {}
        self.before: dict[str, dict[str, dict[str, tuple[Any, ...]]]] = {}
        main = load_tasks(MAIN)
        names = [task["name"] for task in main]
        self.tasks = main[names.index(FIRST):names.index(STAMP)]

    def sealed(self, host: str, change: Callable[[dict[str, Any]], None] | None = None, *,
               windows: bool = False, in_store: bool = True) -> dict[str, Any]:
        checkout = self.base / "home" / ACCOUNT / host
        store = self.base / "store" / host
        stick = self.base / "media" / ACCOUNT / host
        for directory in ("cache", "state/images", "bases/linux", "bases/windows"):
            (store / directory).mkdir(parents=True)
        stick.mkdir(parents=True)
        manifest = workstation(host)
        if windows:
            manifest.update({"os_family": "windows", "os_variant": "win11",
                             "looking_glass_host_build_required": LG_BUILD,
                             "looking_glass_host_build_observed": LG_BUILD})
        if change:
            change(manifest)
        base = store / "bases" / manifest["os_family"] / manifest["filename"]
        create_qcow2(base)
        if manifest["status"] == "sealed":
            manifest["sha256"] = digest(base.read_bytes())
        manifest["source_sha256"] = digest(base.read_bytes())
        manifest_path = checkout / f"images/{host}.yml"
        write_yaml(manifest_path, manifest)
        planned = image_plan(checkout, manifest_path, store, "validate")
        require(planned.returncode == 0, planned.stderr)
        plan = json.loads(planned.stdout)
        receipt = Path(plan["receipt_path"])
        write_yaml(receipt, receipt_for(plan, digest(base.read_bytes()), plan["source_basename"] or "capture.qcow2"))
        base.chmod(0o440)
        receipt.chmod(0o640)
        if not in_store:
            base.unlink()
            receipt.unlink()
        self.hosts[host] = {"hyperlab_root": str(store), "image_factory_plan": plan, "fixture_export_dir": str(stick)}
        self.sticks[host] = stick
        return plan

    def freeze(self) -> None:
        """Remember every store, checkout and stick as the cases left them."""
        for host in self.hosts:
            self.before[host] = {name: snapshot(self.base / name / (ACCOUNT if name != "store" else "") / host)
                                 for name in ("store", "home", "media")}

    def unchanged(self, host: str, where: str, *names: str) -> None:
        for name in names:
            now = snapshot(self.base / name / (ACCOUNT if name != "store" else "") / host)
            was = self.before[host][name]
            differ = sorted(entry for entry in {*now, *was} if now.get(entry) != was.get(entry))
            require(not differ, f"{host}, {where}: {name} is not as it was: {differ}")


def changed_base(plan: dict[str, Any]) -> None:
    """Another sound qcow2 of the same size under the base's name: only the
    digest tells it from the sealed one."""
    base = Path(plan["base_path"])
    base.unlink()
    create_qcow2(base, "-o", "lazy_refcounts=on")
    base.chmod(0o440)
    require(digest(base.read_bytes()) != plan["manifest_artifact_sha256"], "the changed base is the sealed one")


def changed_receipt(plan: dict[str, Any]) -> None:
    receipt = Path(plan["receipt_path"])
    data = yaml.safe_load(receipt.read_text(encoding="utf-8"))
    data["policy_sha256"] = "0" * 64
    receipt.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def official(manifest: dict[str, Any]) -> None:
    manifest.update({"source_type": "official-cloud", "private": False, "licensing": {"redistributable": True},
                     "source_url": "https://images.example.org/official.qcow2"})


# Refused by the role before the tool is asked anything: the case, how its
# computer differs from the good one, the task that refuses, the words it says.
ROLE_REFUSALS: list[tuple[str, dict[str, Any], str, str]] = [
    ("not-sealed", {"change": lambda m: m.update(status="not-built", sha256=None)}, ELIGIBLE,
     "image_factory_plan.manifest_status == 'sealed'"),
    ("not-generalized", {"change": lambda m: m.update(generalized=False)}, ELIGIBLE, "generalized"),
    ("personal-data", {"change": lambda m: m.update(contains_personal_data=True)}, ELIGIBLE, "contains_personal_data"),
    ("generalized-not-said", {"change": lambda m: m.pop("generalized")}, ELIGIBLE, "generalized"),
    ("personal-data-not-said", {"change": lambda m: m.pop("contains_personal_data")}, ELIGIBLE,
     "contains_personal_data"),
    ("official", {"change": official}, PUBLIC, "image_factory_plan.source_type == 'local'"),
    ("windows", {"windows": True}, ELIGIBLE, "image_factory_plan.os_family == 'linux'"),
    ("not-in-the-store", {"in_store": False}, ELIGIBLE, "image_factory_transaction_complete"),
]
# Refused by the tool, through the role, while it plans: the case and the words.
# Every other refusal of a directory is asked of the tool itself, below.
TOOL_REFUSALS = {
    "inside-the-store": "inside the image store",
    "name-there": "is already in the export directory",
}
# The computers a preview is run on: one of each kind of answer.
PREVIEWED = ("good", "not-generalized", "official", "changed-base", "no-directory", *TOOL_REFUSALS)


def computers(base: Path) -> tuple[Computer, dict[str, dict[str, Any]]]:
    bench = Computer(base)
    plans = {"good": bench.sealed("good")}
    for host, how, _, _ in ROLE_REFUSALS:
        plans[host] = bench.sealed(host, **how)
    for host in ("changed-base", "changed-receipt", "no-directory", "cut-half-way", *TOOL_REFUSALS):
        plans[host] = bench.sealed(host)
    bench.hosts["cut-half-way"]["fixture_python"] = str(bench.short)
    changed_base(plans["changed-base"])
    changed_receipt(plans["changed-receipt"])
    stick = bench.sticks
    hosts = bench.hosts
    hosts["no-directory"]["fixture_export_dir"] = ""
    hosts["inside-the-store"]["fixture_export_dir"] = str(Path(hosts["inside-the-store"]["hyperlab_root"]) / "cache")
    (stick["name-there"] / "name-there.qcow2").write_bytes(STRANGER)
    bench.freeze()
    # Every computer at once: none waits for another.
    os.environ["ANSIBLE_FORKS"] = str(len(hosts))
    return bench, plans


def refusals(bench: Computer, events: dict[str, list[tuple[str, dict[str, Any]]]], run: str) -> None:
    """Every case but the good one is refused where it should be, by the words
    it should be, and nothing on its computer is different afterwards."""
    for host, _, task, condition in ROLE_REFUSALS:
        if host not in events:
            continue
        require(failed(events[host]) == [task], f"{host}, {run}: refused at {failed(events[host])}, not at {task!r}")
        answer = dict(events[host])[task]
        require(condition in answer.get("assertion", ""),
                f"{host}, {run}: refused for {answer.get('assertion')!r}, not for {condition!r}")
    answer = dict(events["official"])[PUBLIC]["msg"]
    require("playbooks/image-prepare.yml" in answer and "images/official.yml" in answer,
            f"an official image is refused without the way to prepare it on the other computer: {answer}")
    require(failed(events["no-directory"]) == [DIRECTORY],
            f"no-directory, {run}: refused at {failed(events['no-directory'])}")
    require("image_factory_export_dir=" in dict(events["no-directory"])[DIRECTORY]["msg"],
            "an export without a directory does not say how to name one")
    for host, words in (("changed-base", "artifact_sha256"), ("changed-receipt", "policy_sha256")):
        if host in events:
            require(failed(events[host]) == [VALIDATION],
                    f"{host}, {run}: stopped at {failed(events[host])}, not at validation before the tool was asked")
            require(words in dict(events[host])[VALIDATION]["stderr"],
                    f"{host}, {run}: validation refused for {dict(events[host])[VALIDATION]['stderr']!r}")
    for host, words in TOOL_REFUSALS.items():
        require(failed(events[host]) == [PLAN_REFUSAL],
                f"{host}, {run}: refused at {failed(events[host])}, not by the refusal that follows the plan")
        answer = dict(events[host])[PLAN]
        require(answer.get("rc") == 2 and words in answer.get("stderr", "") and not answer.get("stdout"),
                f"{host}, {run}: the tool answered {answer.get('rc')} {answer.get('stderr')!r}, not {words!r}")
        refusal = dict(events[host])[PLAN_REFUSAL]
        require(refusal.get("msg") == answer["stderr"].strip(),
                f"{host}, {run}: the refusal says {refusal.get('msg')!r}, not the tool's own words")
    if "cut-half-way" in events and run == "apply":
        cut = events["cut-half-way"]
        require(failed(cut) == [COPY_REFUSAL], f"cut-half-way, {run}: failed at {failed(cut)}, not after the copy")
        answer = dict(cut)[COPY_REFUSAL]["msg"]
        require(answer == dict(cut)[COPY]["stderr"].strip() and "File too large" in answer
                and "what this run wrote was removed" in answer, f"cut-half-way, {run}: the role says {answer!r}")
        require(dict(cut)[COPY].get("changed") is False, f"cut-half-way, {run}: a copy that failed counts as a change")
        require(COMMANDS not in ran(cut) and not list(bench.sticks["cut-half-way"].iterdir()),
                f"cut-half-way, {run}: the stick holds {sorted(bench.sticks['cut-half-way'].iterdir())}")
        bench.unchanged("cut-half-way", run, "store", "home")
    for host in events:
        if host in ("good", "cut-half-way"):
            continue
        later = (COPY, COPY_REFUSAL, COMMANDS)
        for task in later if host in TOOL_REFUSALS else (PLAN, PLAN_REFUSAL, *later):
            require(task not in ran(events[host]), f"{host}, {run}: {task!r} ran for an export that is refused")
        bench.unchanged(host, run, "store", "home", "media")


def nothing_private(events: dict[str, list[tuple[str, dict[str, Any]]]], run: str) -> None:
    """The stick's path is in nothing Ansible shows up to -vv. Without -v no
    task of the export names the account at all, refusals included."""
    validation = {task["name"] for task in walk(load_tasks(VALIDATE))}
    for host, answers in events.items():
        for task, answer in answers:
            text = said(answer)
            require(f"/media/{ACCOUNT}" not in text, f"{host}, {run}: {task!r} says where the stick is: {text}")
            if task not in validation:
                text = seen_without_v(answer)
                require(ACCOUNT not in text, f"{host}, {run}: {task!r} says the account name: {text}")


def test_export_through_the_role() -> None:
    """Contracts 1, 2, 4, 5 and 6, with the role's own tasks."""
    with tempfile.TemporaryDirectory() as td:
        bench, plans = computers(Path(td) / "first")
        plan = plans["good"]
        image = Path(plan["base_path"]).name
        stick = bench.sticks["good"]
        sealed = digest(Path(plan["base_path"]).read_bytes())
        require(sealed == plan["manifest_artifact_sha256"], "the fixture is not sealed")

        # Check mode first: the same refusals, and nothing written anywhere.
        everyone = bench.hosts
        bench.hosts = {host: everyone[host] for host in PREVIEWED}
        preview = bench.run(bench.tasks, check=True)
        bench.hosts = everyone
        refusals(bench, preview, "check mode")
        nothing_private(preview, "check mode")
        good = preview["good"]
        require(not failed(good), f"the preview of a good export failed at {failed(good)}")
        require(PLAN in ran(good) and PREDICTION in ran(good) and COPY not in ran(good) and COMMANDS not in ran(good),
                f"the preview of a good export ran {ran(good)}")
        bench.unchanged("good", "check mode", "store", "home", "media")
        message = dict(good)[PREDICTION]["msg"]
        size = Path(plan["base_path"]).stat().st_size
        for words in ("CHECK MODE", f"{image} ({size} bytes)", "good.yml (", f"{image}.sha256 (", "bytes free"):
            require(words in message, f"the preview does not say {words!r}: {message}")
        planned = json.loads(dict(good)[PLAN]["stdout"])
        require(planned["written"] is False and planned["required_bytes"] >= size
                and str(planned["required_bytes"]) in message and str(planned["available_bytes"]) in message,
                f"the preview does not say the room the export takes and the room there is: {message}")
        require(dict(good)[PLAN].get("changed") is False and dict(good)[PREDICTION].get("changed") is True,
                "the preview does not count the plan as a read and the export as a change")

        # The apply.
        events = bench.run(bench.tasks)
        refusals(bench, events, "apply")
        nothing_private(events, "apply")
        good = events["good"]
        require(not failed(good), f"a good export failed at {failed(good)}: {dict(good)[failed(good)[0]] if failed(good) else ''}")
        order = [name for name in ran(good) if name in (DISPATCH, ELIGIBLE, VALIDATION, PLAN, COPY, COMMANDS)]
        require(order == [DISPATCH, ELIGIBLE, VALIDATION, PLAN, COPY, COMMANDS],
                f"a good export ran {order}")
        require(PREDICTION not in ran(good), "an apply predicts instead of exporting")
        bench.unchanged("good", "apply", "store", "home")

        # Contract 1: what is on the stick is what the manifest names.
        manifest_bytes = Path(plan["manifest_path"]).read_bytes()
        expected = {image: Path(plan["base_path"]).read_bytes(), "good.yml": manifest_bytes,
                    f"{image}.sha256": f"{sealed}  {image}\n".encode()}
        found = {path.name: path.read_bytes() for path in stick.iterdir()}
        require(found == expected, f"the stick holds {sorted(found)}, or other bytes than the store and the checkout")
        require(digest(found[image]) == yaml.safe_load(manifest_bytes)["sha256"],
                "the exported image does not have the manifest's SHA-256")
        for path in stick.iterdir():
            require(path.stat().st_mode & 0o7777 == 0o600, f"{path.name} is {path.stat().st_mode & 0o7777:o}, not 600")
        judge = subprocess.run(["sha256sum", "-c", f"{image}.sha256"], cwd=stick, capture_output=True, text=True,
                               check=False)
        require(judge.returncode == 0, f"sha256sum -c refuses the file beside the image: {judge.stdout}{judge.stderr}")
        for name, content in found.items():
            require(ACCOUNT.encode() not in content and b"/home/" not in content,
                    f"{name} on the stick holds an account name or a home path")
        answer = json.loads(dict(good)[COPY]["stdout"])
        require(answer["written"] is True and [entry["name"] for entry in answer["files"]] == list(expected)
                and answer["files"][0]["sha256"] == sealed, f"the tool does not answer what it wrote: {answer}")
        require(dict(good)[COPY].get("changed") is True, "an export is not counted as a change")

        # The two commands for the other computer, with a placeholder for the path.
        lines = dict(good)[COMMANDS]["msg"]
        require(isinstance(lines, list) and len([line for line in lines if line.startswith("ansible-playbook ")]) == 2,
                f"the export does not end with the two commands: {lines}")
        commands = [line for line in lines if line.startswith("ansible-playbook ")]
        require(commands[0] == "ansible-playbook -K playbooks/image-prepare.yml -e image_factory_manifest=images/good.yml"
                f" -e image_factory_local_source=/run/media/USER/STICK/{image}"
                and commands[1] == "ansible-playbook -K playbooks/image-validate.yml"
                " -e image_factory_manifest=images/good.yml", f"the two commands are {commands}")
        require(sealed in " ".join(lines), "the export does not say the digest that left")

        # A second export to the same stick replaces nothing.
        bench.hosts = {"good": everyone["good"]}
        bench.freeze()
        again = bench.run(bench.tasks)["good"]
        require(failed(again) == [PLAN_REFUSAL]
                and "is already in the export directory" in dict(again)[PLAN_REFUSAL]["msg"],
                f"a second export to the same directory failed at {failed(again)}")
        nothing_private({"good": again}, "second export")
        bench.unchanged("good", "second export", "store", "home", "media")

        other_computer(Path(td) / "second", stick / image, manifest_bytes)


def other_computer(base: Path, carried: Path, manifest: bytes) -> None:
    """Contract 1, the way in: prepare.yml's own check of a local source takes
    the file from the stick, and refuses it with one byte changed."""
    tasks = [task for task in walk(load_tasks(PREPARE)) if task.get("name") in SOURCE_CHECK]
    require([task["name"] for task in tasks] == list(SOURCE_CHECK), "prepare.yml lost its check of the local source")
    bench = Bench(base)
    changed = base / "changed" / carried.name
    changed.parent.mkdir()
    data = bytearray(carried.read_bytes())
    data[len(data) // 2] ^= 0x01
    changed.write_bytes(bytes(data))
    for host, source in (("carried", carried), ("one-byte-changed", changed)):
        checkout = base / host / "checkout"
        (checkout / "images").mkdir(parents=True)
        (checkout / "images/good.yml").write_bytes(manifest)
        planned = image_plan(checkout, checkout / "images/good.yml", base / host / "store", "prepare",
                             local_source=str(source))
        require(planned.returncode == 0, f"the other computer cannot plan the import: {planned.stderr}")
        bench.hosts[host] = {"hyperlab_root": str(base / host / "store"), "image_factory_plan": json.loads(planned.stdout)}
    events = bench.run(tasks)
    require(not failed(events["carried"]) and ran(events["carried"]) == list(SOURCE_CHECK),
            f"the import refuses the exported image: {events['carried']}")
    require(failed(events["one-byte-changed"]) == [SOURCE_CHECK[1]],
            "the import accepts an image with one byte changed on the stick")
    answer = dict(events["one-byte-changed"])[SOURCE_CHECK[1]]
    require("checksum == image_factory_plan.source_sha256" in answer.get("assertion", ""),
            f"the changed image is refused for {answer.get('assertion')!r}, not for its digest")


class Stick:
    """What the tool is given, without the role: a store with a base that is
    any bytes, a manifest, and a directory with a file of somebody else."""

    def __init__(self, base: Path, size: int = 300_000) -> None:
        self.store = base / "store"
        self.base = self.store / "bases/linux/capture.qcow2"
        self.manifest = base / "home" / ACCOUNT / "checkout/images/capture.yml"
        self.directory = base / "media" / ACCOUNT / "STICK"
        for directory in (self.base.parent, self.manifest.parent, self.directory):
            directory.mkdir(parents=True)
        self.base.write_bytes(os.urandom(size))
        self.base.chmod(0o440)
        self.manifest.write_text("id: capture\nsha256: %s\n" % digest(self.base.read_bytes()), encoding="utf-8")
        (self.directory / "theirs.txt").write_bytes(STRANGER)
        self.request = {"base": str(self.base), "sha256": digest(self.base.read_bytes()), "manifest": str(self.manifest),
                        "manifest_sha256": digest(self.manifest.read_bytes()), "directory": str(self.directory),
                        "store": str(self.store)}
        self.names = ["capture.qcow2", "capture.qcow2.sha256", "capture.yml"]
        self.store_before = snapshot(self.store)
        self.before = snapshot(self.directory)

    def tool(self, *flags: str, request: dict[str, Any] | None = None, limit: int | None = None,
             program: list[str] | None = None) -> subprocess.CompletedProcess[str]:
        def bounded() -> None:
            if limit is not None:
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        return subprocess.run([*(program or [sys.executable, str(TOOL)]), *flags],
                              input=json.dumps(self.request if request is None else request), capture_output=True,
                              text=True, timeout=120, check=False, preexec_fn=bounded)  # noqa: PLW1509

    def untouched(self, where: str, *, wrote: bool = False) -> None:
        """Nothing is different. A run that wrote and removed its own files
        leaves the directory's own times changed, and nothing else."""
        now = snapshot(self.directory)
        differ = sorted(entry for entry in {*now, *self.before} if now.get(entry) != self.before.get(entry)
                        and not (wrote and entry == "." and now[entry][:3] == self.before[entry][:3]))
        require(not differ, f"{where}: the directory is not as it was: {differ}")
        require(snapshot(self.store) == self.store_before, f"{where}: the store is not as it was")
        self.before = now

    def holds(self) -> list[str]:
        return sorted(path.name for path in self.directory.iterdir() if path.name != "theirs.txt")

    def resize(self, size: int) -> None:
        """Make the base a sparse file of another size: only its length is asked."""
        self.base.chmod(0o640)
        os.truncate(self.base, size)
        self.base.chmod(0o440)
        self.store_before = snapshot(self.store)


def refused(result: subprocess.CompletedProcess[str], words: str, where: str) -> None:
    require(result.returncode == 2 and words in result.stderr and not result.stdout,
            f"{where}: the tool answered {result.returncode} {result.stdout!r} {result.stderr!r}, not {words!r}")
    require(ACCOUNT not in result.stderr, f"{where}: the tool says the account name: {result.stderr}")


def test_tool_alone() -> None:
    """Contracts 2, 3 and 6 on the tool as the role starts it."""
    with tempfile.TemporaryDirectory() as td:
        stick = Stick(Path(td) / "plain")
        planned = stick.tool("--plan-only")
        require(planned.returncode == 0, f"a plan is refused: {planned.stderr}")
        stick.untouched("a plan")
        require(ACCOUNT not in planned.stdout and "/" not in planned.stdout,
                f"the plan names a path: {planned.stdout}")
        done = stick.tool()
        require(done.returncode == 0 and stick.holds() == stick.names, f"an export failed: {done.stderr} {stick.holds()}")
        require(ACCOUNT not in done.stdout and "/" not in done.stdout, f"the answer names a path: {done.stdout}")
        require((stick.directory / "capture.qcow2").read_bytes() == stick.base.read_bytes()
                and (stick.directory / "capture.yml").read_bytes() == stick.manifest.read_bytes()
                and (stick.directory / "theirs.txt").read_bytes() == STRANGER
                and snapshot(stick.store) == stick.store_before, "an export changed what it copies, or a stranger's file")

        # A directory that is not one existing directory outside the store,
        # named without a link, and a name that is already there.
        def elsewhere(case: Stick, directory: Path | str) -> None:
            case.request["directory"] = str(directory)

        def linked(case: Stick) -> None:
            (case.directory.parent / "alias").symlink_to(case.directory.name)
            elsewhere(case, case.directory.parent / "alias")

        def through_a_link(case: Stick) -> None:
            (case.directory / "inner").mkdir()
            (case.directory.parent / "alias").symlink_to(case.directory.name)
            elsewhere(case, case.directory.parent / "alias/inner")

        for where, arrange, words in (
            ("relative", lambda case: elsewhere(case, "STICK"), "must be an absolute path"),
            ("missing", lambda case: elsewhere(case, case.directory / "nowhere"), "does not exist"),
            ("a file", lambda case: elsewhere(case, case.directory / "theirs.txt"), "is not a directory"),
            ("a link", linked, "is a link"),
            ("reached through a link", through_a_link, "is reached through a link"),
            ("the store", lambda case: elsewhere(case, case.store), "inside the image store"),
            ("inside the store", lambda case: elsewhere(case, case.base.parent), "inside the image store"),
            ("the image there", lambda case: (case.directory / "capture.qcow2").write_bytes(STRANGER),
             "capture.qcow2 is already in the export directory"),
            ("a partial file there", lambda case: (case.directory / "capture.qcow2.partial").write_bytes(STRANGER),
             "capture.qcow2.partial is already in the export directory"),
            ("the manifest there", lambda case: (case.directory / "capture.yml").write_bytes(STRANGER),
             "capture.yml is already in the export directory"),
            ("the checksum there", lambda case: (case.directory / "capture.qcow2.sha256").symlink_to("theirs.txt"),
             "capture.qcow2.sha256 is already in the export directory"),
        ):
            case = Stick(Path(td) / where)
            arrange(case)
            case.before = snapshot(case.directory)
            for flags in (["--plan-only"], []):
                refused(case.tool(*flags), words, f"a directory that is {where}")
                case.untouched(f"a directory that is {where}")

        # Cut half way: the device takes half of the image and no more.
        cut = Stick(Path(td) / "cut")
        refused(cut.tool(limit=cut.base.stat().st_size // 2), "what this run wrote was removed", "a copy cut half way")
        cut.untouched("a copy cut half way", wrote=True)

        # The base is not the digest any more when it is copied.
        other = Stick(Path(td) / "other-digest")
        refused(other.tool(request={**other.request, "sha256": digest(b"another image")}),
                "is not the sealed image", "a base that is not the digest")
        other.untouched("a base that is not the digest", wrote=True)
        refused(other.tool(request={**other.request, "manifest_sha256": digest(b"another manifest")}),
                "manifest changed", "a manifest changed since the plan")
        other.untouched("a manifest changed since the plan")

        # What the tool is asked is exact, and the base is a file of the store.
        outside = other.store.parent / "elsewhere/capture.qcow2"
        outside.parent.mkdir()
        outside.write_bytes(other.base.read_bytes())
        for request, words in (
            ({key: value for key, value in other.request.items() if key != "store"}, "request"),
            ({**other.request, "replace": "yes"}, "request"),
            ({**other.request, "sha256": "ABC"}, "request"),
            ([other.request], "request"),
            ({**other.request, "base": str(outside)}, "not in the image store"),
            ({**other.request, "base": "bases/linux/capture.qcow2"}, "absolute"),
        ):
            refused(other.tool(request=request), words, f"a request that is {request!r}")
            other.untouched("a request that is not exact")
        alias = other.store / "bases/linux/alias.qcow2"
        alias.symlink_to(other.base)
        other.store_before = snapshot(other.store)
        refused(other.tool(request={**other.request, "base": str(alias)}), "cannot be opened", "a base that is a link")
        other.untouched("a base that is a link")

        # A signal half way: the real handler, in the tool's own process.
        signalled = Stick(Path(td) / "signal")
        child = (f"import os, signal, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, {str(TOOL.parent)!r})\n"
                 "import image_export\n"
                 "image_export.drop_from_cache = lambda descriptor: os.kill(os.getpid(), signal.SIGTERM)\n"
                 "raise SystemExit(image_export.main())\n")
        result = signalled.tool(program=[sys.executable, "-c", child])
        refused(result, "interrupted", "a signal half way")
        signalled.untouched("a signal half way", wrote=True)


def check_close_error(base: Path) -> None:
    """A late I/O error closing a failed write cannot hide the first error."""
    import image_export

    stick = Stick(base)
    real_close = os.close
    failing = None

    def interrupt(descriptor: int) -> None:
        nonlocal failing
        failing = descriptor
        raise image_export.ExportError("interrupted during the copy")

    def close(descriptor: int) -> None:
        real_close(descriptor)
        if descriptor == failing:
            raise OSError(errno.EIO, os.strerror(errno.EIO))

    with patch.object(image_export, "drop_from_cache", interrupt), patch.object(os, "close", close):
        try:
            image_export.export(stick.request, False)
        except image_export.ExportError as error:
            require("interrupted during the copy" in str(error) and os.strerror(errno.EIO) in str(error),
                    f"the refusal lost a reason for failure: {error}")
        except OSError as error:
            raise AssertionError(f"closing the partial hid the first error: {error}") from None
        else:
            raise AssertionError("an interrupted copy succeeded")
    stick.untouched("an interruption and close error", wrote=True)


def check_publication(base: Path) -> None:
    """A competing writer wins the final name at the fallback system call."""
    import image_export

    stick = Stick(base)
    target = stick.directory / "capture.qcow2"

    def race(operation: Callable[..., None]) -> Callable[..., None]:
        def intervene(source: str, destination: str, **kwargs: Any) -> None:
            if destination == target.name:
                target.write_bytes(STRANGER)
            operation(source, destination, **kwargs)
        return intervene

    with patch.object(image_export, "rename_without_replacing", return_value=False), \
            patch.object(os, "rename", race(os.rename)), patch.object(os, "link", race(os.link)):
        try:
            image_export.export(stick.request, False)
        except image_export.ExportError as error:
            require("not replaced" in str(error), f"publication race: {error}")
        else:
            raise AssertionError("the fallback overwrote a file created at publication")
    require(stick.holds() == [target.name] and target.read_bytes() == STRANGER,
            f"publication race: the other file changed or the run left {stick.holds()}")


def check_changed_partial(base: Path, when: str) -> None:
    """A different file can take the partial name, even with identical bytes."""
    import image_export

    stick = Stick(base)
    path = stick.directory / "capture.qcow2.partial"
    replacement = stick.directory / "replacement"
    replacement.write_bytes(stick.base.read_bytes())
    other = replacement.stat()
    real_drop, real_link = image_export.drop_from_cache, os.link

    def swap(descriptor: int) -> None:
        real_drop(descriptor)
        if replacement.exists() and (when == "read back" or
                                     (when == "placement" and (stick.directory / "capture.yml.partial").exists())):
            replacement.replace(path)

    def link(source: str, destination: str, **kwargs: Any) -> None:
        real_link(source, destination, **kwargs)
        if when == "unlink" and source == path.name:
            replacement.replace(path)

    with patch.object(image_export, "drop_from_cache", swap), \
            patch.object(image_export, "rename_without_replacing", return_value=False), patch.object(os, "link", link):
        try:
            image_export.export(stick.request, False)
        except image_export.ExportError as error:
            message = str(error)
        else:
            raise AssertionError(f"the export accepted a partial swapped at {when}")
    require(stick.holds() == [path.name] and os.path.samestat(path.stat(), other),
            f"cleanup removed another writer's partial or left {stick.holds()}")
    require(path.name in message and "changed" in message and "remove it yourself" not in message,
            f"the refusal misidentifies the other writer's file: {message}")
    if when == "read back":
        require("read back" in message, f"the substitution escaped read-back: {message}")


def check_changed_companion(base: Path, collision: bool) -> None:
    """An abort must leave a replacement of an already named file alone."""
    import image_export

    stick = Stick(base)
    checksum = stick.directory / "capture.qcow2.sha256"
    image = stick.directory / "capture.qcow2"
    real_place = image_export.place

    def replace(directory: int, name: str, created: dict[str, int]) -> None:
        if name == image.name:
            checksum.unlink()
            checksum.write_bytes(STRANGER)
            if collision:
                image.write_bytes(STRANGER)
        real_place(directory, name, created)

    with patch.object(image_export, "place", replace):
        try:
            image_export.export(stick.request, False)
        except image_export.ExportError as error:
            message = str(error)
        else:
            raise AssertionError("an export with a different checksum file succeeded")
    expected = [image.name, checksum.name] if collision else [checksum.name]
    require(stick.holds() == expected and all((stick.directory / name).read_bytes() == STRANGER for name in expected),
            f"cleanup removed another writer's companion or left {stick.holds()}")
    require((not collision or "not replaced" in message) and checksum.name in message and "changed" in message
            and "remove it yourself" not in message, f"the refusal misidentifies the companion: {message}")


def check_failed_link_step(base: Path, *, linked: bool) -> None:
    """If the fallback cannot finish, clean up every name it acquired."""
    import image_export

    stick = Stick(base)
    real_unlink = os.unlink
    failed_once = False

    def interrupted(path: str, **kwargs: Any) -> None:
        nonlocal failed_once
        if not failed_once and path == "capture.qcow2.partial":
            failed_once = True
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        real_unlink(path, **kwargs)

    step = (patch.object(os, "unlink", interrupted) if linked else
            patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))))
    with patch.object(image_export, "rename_without_replacing", return_value=False), step:
        try:
            image_export.export(stick.request, False)
        except image_export.ExportError as error:
            require(os.strerror(errno.EIO if linked else errno.ENOTSUP) in str(error),
                    f"the fallback lost the original error: {error}")
        else:
            raise AssertionError(f"the fallback ignored a failed {'unlink' if linked else 'link'}")
    stick.untouched("a failed fallback", wrote=True)


def test_tool_in_process() -> None:
    """Contracts 2 and 3 where only a stand-in can be the device."""
    import image_export

    def export(stick: Stick, plan_only: bool = False) -> dict[str, Any]:
        return image_export.export(stick.request, plan_only)

    def refusal(stick: Stick, words: str, where: str, plan_only: bool = False, wrote: bool = False) -> None:
        try:
            answer = export(stick, plan_only)
        except image_export.ExportError as error:
            require(words in str(error), f"{where}: refused with {error}, not with {words!r}")
            require(ACCOUNT not in str(error), f"{where}: the refusal says the account name: {error}")
        else:
            raise AssertionError(f"{where}: not refused, answered {answer}")
        stick.untouched(where, wrote=wrote)

    with tempfile.TemporaryDirectory() as td:
        # Too little room, with how much is needed and how much there is.
        full = Stick(Path(td) / "full")
        needed = export(full, plan_only=True)["required_bytes"]
        with patch.object(image_export.os, "fstatvfs",
                          return_value=SimpleNamespace(f_bavail=10, f_frsize=4096)):
            refusal(full, f"needs {full.base.stat().st_size // 4096 * 4096 + 4096 * 3} bytes", "a full device")
            refusal(full, "has 40960 bytes free", "a full device", plan_only=True)
        require(needed < full.base.stat().st_size + 3 * 1024 * 1024, f"the room planned is {needed} bytes")
        with patch.object(image_export.os, "fstatvfs",
                          return_value=SimpleNamespace(f_bavail=1 << 40, f_frsize=4096)):
            require(export(full, plan_only=True)["available_bytes"] == (1 << 40) * 4096, "the room is not what the device says")

        # FAT cannot hold a file over 4 GiB - 1. The base is sparse and only
        # its length is asked: a copy that started would be the failure.
        fat = Stick(Path(td) / "my fat stick")
        table = Path(td) / "mountinfo"
        mounted = str(fat.directory).replace(" ", "\\040")
        table.write_text(
            "22 1 0:20 / / rw,relatime shared:1 - ext4 /dev/root rw\n"
            f"98 22 8:17 / {mounted}-other rw,nosuid shared:2 - ext4 /dev/sdc1 rw\n"
            f"99 22 8:33 / {mounted} rw,nosuid,nodev shared:3 - vfat /dev/sdb1 rw,fmask=0022\n", encoding="utf-8")
        plenty = SimpleNamespace(f_bavail=1 << 40, f_frsize=4096)

        def no_copy(*given: Any) -> None:
            raise AssertionError("FAT and a file of 4 GiB: the copy started")

        with patch.object(image_export, "MOUNTINFO", table), patch.object(image_export.os, "fstatvfs", return_value=plenty), \
                patch.object(image_export, "write_all", no_copy):
            require(export(fat, plan_only=True)["filesystem"] == "vfat", "the mount table is not read for the directory")
            fat.resize(4 * GIB - 1)
            require(export(fat, plan_only=True)["files"][0]["bytes"] == 4 * GIB - 1,
                    "FAT refuses the largest file it can hold")
            fat.resize(4 * GIB)
            refusal(fat, "exFAT, ext4 or Btrfs", "FAT and a file of 4 GiB")
            refusal(fat, f"cannot hold a file of {4 * GIB} bytes", "FAT and a file of 4 GiB", plan_only=True)
        for fstype in ("exfat", "ext4", "btrfs"):
            table.write_text(f"99 22 8:33 / {mounted} rw shared:3 - {fstype} /dev/sdb1 rw\n", encoding="utf-8")
            with patch.object(image_export, "MOUNTINFO", table), \
                    patch.object(image_export.os, "fstatvfs", return_value=plenty):
                require(export(fat, plan_only=True)["filesystem"] == fstype, f"{fstype} refuses a file of 4 GiB")
        # The filesystem is the one mounted on a directory above, not the one
        # whose mount point begins with the same letters; the last mount on a
        # point hides the ones before it.
        above = str(fat.directory.parent).replace(" ", "\\040")
        table.write_text(f"97 22 8:49 / {above} rw shared:4 - ext4 /dev/sdd1 rw\n"
                         f"98 22 8:33 / {above} rw shared:3 - vfat /dev/sdb1 rw\n"
                         f"99 22 8:17 / {mounted[:-2]} rw shared:2 - btrfs /dev/sdc1 rw\n", encoding="utf-8")
        with patch.object(image_export, "MOUNTINFO", table), patch.object(image_export.os, "fstatvfs", return_value=plenty), \
                patch.object(image_export, "write_all", no_copy):
            refusal(fat, "(vfat)", "FAT mounted on the directory above, and a file of 4 GiB", plan_only=True)
        with patch.object(image_export, "MOUNTINFO", Path(td) / "no-such-table"):
            refusal(fat, "which filesystem", "a mount table that cannot be read", plan_only=True)

        # Until it was read back, the image exists only as a partial file; it
        # gets its name last; the base and the manifest are opened for reading
        # only, and what is written is created, never opened.
        watched = Stick(Path(td) / "watched")
        seen: list[list[str]] = []
        placed: list[str] = []
        opened: list[tuple[str, int]] = []
        real_open, real_place = os.open, image_export.place

        def recorded_open(path: Any, flags: int, *given: Any, **named: Any) -> int:
            opened.append((str(path), flags))
            return real_open(path, flags, *given, **named)

        def recorded_place(directory: int, name: str, created: dict[str, int]) -> None:
            placed.append(name)
            real_place(directory, name, created)

        with patch.object(image_export, "drop_from_cache", lambda descriptor: seen.append(watched.holds())), \
                patch.object(image_export, "place", recorded_place), \
                patch.object(image_export.os, "open", recorded_open):
            export(watched)
        require(len(seen) == 3 and seen[0] == ["capture.qcow2.partial"]
                and all(name.endswith(".partial") for listing in seen for name in listing),
                f"before the copies were read back the directory held {seen}")
        require(watched.holds() == watched.names, f"an export left {watched.holds()}")
        require(placed == ["capture.qcow2.sha256", "capture.yml", "capture.qcow2"],
                f"the files got their names in this order: {placed}")
        writing = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        for path, flags in opened:
            if flags & os.O_ACCMODE == os.O_RDONLY and not flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                continue
            require(path.endswith(".partial") and "/" not in path and flags & writing == writing,
                    f"{path.replace(ACCOUNT, '...')} is opened for more than reading, with flags {flags:#o}")
        require({str(watched.base), str(watched.manifest)} <= {path for path, _ in opened},
                "the base and the manifest are not opened where the opening is seen")
        for path in watched.directory.iterdir():
            require(path.stat().st_mode & 0o7777 == (0o600 if path.name != "theirs.txt" else path.stat().st_mode & 0o7777),
                    f"{path.name} is {path.stat().st_mode & 0o7777:o}, not 600")

        # What the device is asked, with the real calls written down: every file
        # is flushed after its last byte, then dropped from the page cache
        # whole, and only then opened again to be read; a copy is also flushed
        # as it goes; the directory is flushed once, after the last name.
        asked = Stick(Path(td) / "asked")
        calls: list[tuple[Any, ...]] = []
        real_write, real_flush, real_advice = os.write, os.fsync, os.posix_fadvise

        def written_down_open(path: Any, flags: int, *given: Any, **named: Any) -> int:
            descriptor = real_open(path, flags, *given, **named)
            calls.append(("open", descriptor, str(path), flags))
            return descriptor

        def written_down_write(descriptor: int, data: Any) -> int:
            count = real_write(descriptor, data)
            calls.append(("write", descriptor, count))
            return count

        def written_down_flush(descriptor: int) -> None:
            real_flush(descriptor)
            calls.append(("flush", descriptor))

        def written_down_advice(descriptor: int, offset: int, length: int, advice: int) -> None:
            real_advice(descriptor, offset, length, advice)
            calls.append(("advice", descriptor, offset, length, advice))

        def written_down_place(directory: int, name: str, created: dict[str, int]) -> None:
            real_place(directory, name, created)
            calls.append(("place", name))

        flush_every = 128 * 1024
        with patch.object(image_export.os, "open", written_down_open), \
                patch.object(image_export.os, "write", written_down_write), \
                patch.object(image_export.os, "fsync", written_down_flush), \
                patch.object(image_export.os, "posix_fadvise", written_down_advice), \
                patch.object(image_export, "place", written_down_place), \
                patch.object(image_export, "CHUNK", 64 * 1024), patch.object(image_export, "FLUSH_EVERY", flush_every):
            export(asked)
        require(asked.holds() == asked.names, f"an export with its calls written down left {asked.holds()}")
        places = [number for number, call in enumerate(calls) if call[0] == "place"]
        for name, size in (("capture.qcow2", asked.base.stat().st_size), ("capture.yml", asked.manifest.stat().st_size),
                           ("capture.qcow2.sha256", (asked.directory / "capture.qcow2.sha256").stat().st_size)):
            opens = [number for number, call in enumerate(calls) if call[0] == "open" and call[2] == f"{name}.partial"]
            require(len(opens) == 2 and calls[opens[0]][3] & os.O_ACCMODE == os.O_WRONLY
                    and calls[opens[1]][3] & os.O_ACCMODE == os.O_RDONLY and opens[1] < places[0],
                    f"{name} is not written once and then opened again to be read, before any name is given")
            descriptor = calls[opens[0]][1]
            own = [call for call in calls[opens[0] + 1:opens[1]] if call[1] == descriptor]
            require(sum(call[2] for call in own if call[0] == "write") == size, f"{name} is not written whole")
            require(own[-2:] == [("flush", descriptor), ("advice", descriptor, 0, 0, os.POSIX_FADV_DONTNEED)]
                    and own[-3][0] == "write",
                    f"{name} is not flushed after its last byte and then dropped whole from the page cache, "
                    f"before it is read back: its last calls are {[call[0] for call in own[-4:]]}")
            waiting = 0
            for call in own:
                waiting = 0 if call[0] == "flush" else waiting + (call[2] if call[0] == "write" else 0)
                require(waiting <= flush_every, f"{name} has {waiting} bytes written and not flushed, over {flush_every}")
        directories = [call[1] for call in calls if call[0] == "open" and call[3] & os.O_DIRECTORY]
        require(len(directories) == 1 and calls[places[-1] + 1:] == [("flush", directories[0])],
                f"after the last name the directory is not flushed once: {calls[places[-1] + 1:]}")

        # The device gives back other bytes than it was given.
        def bad_device(stick: Stick, name: str) -> Callable[[int], None]:
            def corrupt(descriptor: int) -> None:
                path = stick.directory / f"{name}.partial"
                if path.exists():
                    data = bytearray(path.read_bytes())
                    data[len(data) // 2] ^= 0x01
                    path.write_bytes(bytes(data))
            return corrupt

        for name in ("capture.qcow2", "capture.yml", "capture.qcow2.sha256"):
            bad = Stick(Path(td) / f"bad-{name}")
            with patch.object(image_export, "drop_from_cache", bad_device(bad, name)):
                refusal(bad, "read back", f"{name} read back different", wrote=True)

        # A device that stops taking changes half way: what cannot be removed
        # stays, the others go, and the run says the first reason and the name.
        stuck = Stick(Path(td) / "stuck")
        real_unlink = os.unlink

        def read_only(path: Any, *given: Any, **named: Any) -> None:
            if path == "capture.qcow2.partial":
                raise OSError(errno.EROFS, os.strerror(errno.EROFS), path)
            real_unlink(path, *given, **named)

        with patch.object(image_export, "drop_from_cache", bad_device(stuck, "capture.qcow2.sha256")), \
                patch.object(image_export.os, "unlink", read_only):
            try:
                export(stuck)
            except image_export.ExportError as error:
                message = str(error)
            except OSError as error:
                raise AssertionError(f"a device that stops taking changes: the removal stopped at {error}") from None
            else:
                raise AssertionError("a device that stops taking changes: the export went on")
        require(stuck.holds() == ["capture.qcow2.partial"],
                f"a device that stops taking changes: the directory holds {stuck.holds()}")
        require("capture.qcow2.sha256 read back" in message and "capture.qcow2.partial (Read-only file system)" in message
                and "capture.yml" not in message and "was removed" not in message and ACCOUNT not in message,
                f"a device that stops taking changes: the run says {message!r}")

        # A directory that cannot be flushed: the reason stays, and the run
        # does not promise that the removal reached the device.
        unflushed = Stick(Path(td) / "unflushed")

        def no_flush(directory: int) -> None:
            raise OSError(errno.EIO, os.strerror(errno.EIO))

        with patch.object(image_export, "sync_directory", no_flush):
            try:
                export(unflushed)
            except image_export.ExportError as error:
                message = str(error)
            except OSError as error:
                raise AssertionError(f"a directory that cannot be flushed: the removal stopped at {error}") from None
            else:
                raise AssertionError("a directory that cannot be flushed: the export went on")
        require(unflushed.holds() == [] and message.count("Input/output error") == 2
                and "may not have reached the device" in message,
                f"a directory that cannot be flushed: the run says {message!r} and left {unflushed.holds()}")

        # Somebody writes the image's name while the copy runs: it is theirs.
        for kernel, step in (("with the kernel's refusal", image_export.rename_without_replacing),
                             ("without it", lambda *given: False)):
            raced = Stick(Path(td) / f"raced {kernel}")

            def theirs(descriptor: int, stick: Stick = raced) -> None:
                (stick.directory / "capture.qcow2").write_bytes(STRANGER)

            with patch.object(image_export, "drop_from_cache", theirs), \
                    patch.object(image_export, "rename_without_replacing", step):
                try:
                    export(raced)
                except image_export.ExportError as error:
                    require("not replaced" in str(error), f"a name written during the copy, {kernel}: {error}")
                else:
                    raise AssertionError(f"a name written during the copy, {kernel}: the export went on")
            require(raced.holds() == ["capture.qcow2"]
                    and (raced.directory / "capture.qcow2").read_bytes() == STRANGER
                    and (raced.directory / "theirs.txt").read_bytes() == STRANGER,
                    f"a name written during the copy, {kernel}: the directory holds {raced.holds()}, or other bytes")

        # A filesystem without the kernel's refusal still gets its export.
        plain = Stick(Path(td) / "no-flag")
        with patch.object(image_export, "rename_without_replacing", lambda *given: False):
            export(plain)
        require(plain.holds() == plain.names, f"without the kernel's refusal an export left {plain.holds()}")

        check_close_error(Path(td) / "close")
        check_publication(Path(td) / "publication")
        for collision in (False, True):
            check_changed_companion(Path(td) / f"companion-{collision}", collision)
        for linked in (False, True):
            check_failed_link_step(Path(td) / f"link-{linked}", linked=linked)
        for when in ("read back", "placement", "unlink"):
            check_changed_partial(Path(td) / f"swap-{when}", when)

        # A partial file that appears after the plan is not this run's to remove.
        late = Stick(Path(td) / "late")

        def somebody_first(path: Any, flags: int, *given: Any, **named: Any) -> int:
            if path == "capture.yml.partial" and flags & os.O_CREAT:
                (late.directory / "capture.yml.partial").write_bytes(STRANGER)
            return real_open(path, flags, *given, **named)

        with patch.object(image_export.os, "open", somebody_first):
            try:
                export(late)
            except image_export.ExportError as error:
                require("what this run wrote was removed" in str(error), f"a partial file of somebody else: {error}")
            else:
                raise AssertionError("a partial file of somebody else was written over")
        require(late.holds() == ["capture.yml.partial"]
                and (late.directory / "capture.yml.partial").read_bytes() == STRANGER,
                f"a partial file of somebody else: the directory holds {late.holds()}")

        # The kernel's own refusal, on the filesystem of the temporary directory.
        own = Path(td) / "rename"
        own.mkdir()
        (own / "old").write_bytes(b"old")
        (own / "new").write_bytes(b"new")
        descriptor = os.open(own, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                supported = image_export.rename_without_replacing(descriptor, "old", "new")
            except FileExistsError:
                supported = True
            else:
                require(supported is False, "a rename onto an existing name succeeded")
            require((own / "new").read_bytes() == b"new" and (own / "old").read_bytes() == b"old",
                    "a rename replaced an existing name")
            if supported:
                require(image_export.rename_without_replacing(descriptor, "old", "free") is True
                        and (own / "free").read_bytes() == b"old" and not (own / "old").exists(),
                        "a rename onto a free name did not move the file")
        finally:
            os.close(descriptor)


def test_tool_is_standard_library_only() -> None:
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            require(node.level == 0, "the export tool imports a module beside it")
            modules.add((node.module or "").split(".")[0])
    foreign = sorted(modules - set(sys.stdlib_module_names))
    require(not foreign, f"the export tool needs more than the standard library: {foreign}")


def test_wiring() -> None:
    defaults = yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))
    require(defaults["image_factory_supported_operations"] == ["prepare", "validate", "rereceipt", "export"],
            "export is not a supported operation beside the three there were")
    require(defaults["image_factory_export_tool"] == "{{ image_factory_repository_root }}/tools/image_export.py",
            "the role does not run this repository's tools/image_export.py")
    settings = yaml.safe_load(SETTINGS.read_text(encoding="utf-8"))
    require(settings["image_factory_export_dir"] == "", "the export directory has a default")

    main = load_tasks(MAIN)
    planning = next(task for task in main if task["name"] == "Build the deterministic image factory plan without side effects")
    arguments = planning["ansible.builtin.command"]["argv"]
    expression = arguments[arguments.index("--operation") + 1]
    render = Environment(undefined=StrictUndefined).from_string(expression).render
    planned = {operation: render(image_factory_operation=operation)
               for operation in defaults["image_factory_supported_operations"]}
    require(planned == {"prepare": "prepare", "validate": "validate", "rereceipt": "validate", "export": "validate"},
            f"the operations are planned as {planned}: an export plans exactly what validation plans")
    dispatch = next(task for task in main if task["name"] == DISPATCH)
    require(dispatch == {"name": DISPATCH, "when": "image_factory_operation == 'export'",
                         "ansible.builtin.include_tasks": "export.yml"}, f"the export is dispatched as {dispatch}")
    names = [task["name"] for task in main]
    require(names.index("Refuse a partial image transaction") < names.index(DISPATCH) < names.index(STAMP),
            "the export is dispatched before the transaction is classified, or after the stamp")

    export = load_tasks(EXPORT)
    order = [task["name"] for task in walk(export)]
    includes = [number for number, task in enumerate(walk(export))
                if task.get("ansible.builtin.include_tasks") == "validate.yml" and "when" not in task]
    require(len(includes) == 1, "export.yml does not run validate.yml once, whatever the image")
    include = includes[0]
    for name in (DIRECTORY, PUBLIC, ELIGIBLE):
        require(order.index(name) < include, f"{name!r} comes after the validation that reads the whole base")
    for name in (PLAN, PLAN_REFUSAL, PREDICTION, COPY, COPY_REFUSAL, COMMANDS):
        require(include < order.index(name), f"{name!r} comes before the validation")
    writers = []
    flat = list(walk(export))
    for number, task in enumerate(flat):
        modules = {key.rsplit(".", 1)[-1] for key in task if "." in key}
        require(modules <= {"assert", "include_tasks", "command", "set_fact", "debug"},
                f"{task['name']!r} uses {sorted(modules)}")
        command = task.get("ansible.builtin.command")
        if command:
            require(command["argv"][:2] == ["{{ image_factory_python_bin }}", "{{ image_factory_export_tool }}"]
                    and set(command) == {"argv", "stdin"}, f"{task['name']!r} runs {command}")
            plans = "--plan-only" in command["argv"]
            require(task.get("when") == (None if plans else "not ansible_check_mode"),
                    f"{task['name']!r} runs when {task.get('when')!r}: only the plan runs in check mode")
            # A failed command is shown with its command line, and the tool is
            # below the checkout: the tool's answer is judged by the next task.
            judge = flat[number + 1]
            require(task.get("failed_when") is False and judge.get("when") == task.get("when")
                    and judge.get("ansible.builtin.assert", {}).get("that") == [f"{task['register']}.rc == 0"]
                    and f"{task['register']}.stderr" in judge["ansible.builtin.assert"].get("fail_msg", "")
                    and set(judge) <= {"name", "when", "ansible.builtin.assert"},
                    f"{task['name']!r} is not followed by a refusal in the tool's own words")
            if "--plan-only" not in command["argv"]:
                writers.append(task)
            else:
                require(task.get("check_mode") is False and task.get("changed_when") is False,
                        "the plan is not a read that check mode makes too")
    require([task["name"] for task in writers] == [COPY] and writers[0].get("when") == "not ansible_check_mode"
            and writers[0]["ansible.builtin.command"]["argv"][2:] == [],
            "more than one task writes, or the one that does also writes in check mode")
    text = EXPORT.read_text(encoding="utf-8")
    require("lock_path" not in text and "become" not in text and "no_log" not in text,
            "the export takes a lock in the store it only reads, or changes who runs it or what is shown")

    play = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))
    sibling = yaml.safe_load((ROOT / "playbooks/image-validate.yml").read_text(encoding="utf-8"))
    require(len(play) == 1 and play[0]["vars"] == {"image_factory_operation": "export"}
            and {key: value for key, value in play[0].items() if key not in ("name", "vars")}
            == {key: value for key, value in sibling[0].items() if key not in ("name", "vars")},
            "playbooks/image-export.yml is not its siblings with the export operation: hosts, become, locale, brick guard")


def main() -> int:
    test_tool_is_standard_library_only()
    test_tool_alone()
    test_tool_in_process()
    test_export_through_the_role()
    test_wiring()
    print("Image export contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
