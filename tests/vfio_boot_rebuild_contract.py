#!/usr/bin/env python3
"""vfio_boot rebuilds the initramfs itself, before the VFIO entry is the default.

Run the real tasks on a temporary tree. A stand-in for mkinitcpio records
the drop-in, the loader and the installer entry at each call. Check both a
cut after the copy and a failed rebuild that left fresh images behind.
The disk, mount, boot profiles and brick record are stand-ins too.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from vfio_boot_esp_mode_contract import CALLBACK, child_environment
from vfio_boot_hooks_contract import (
    DROP_IN,
    DROP_IN_NAME,
    PRESET,
    TASK_ARGV,
    TASK_NAME,
    Tree,
    installer_hooks,
    load,
    main_file,
    module_of,
    refused,
    run_tool,
)

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/vfio_boot"
TOOL = ROOT / "tools/initramfs_hooks.py"
STOCK_IMAGE = "/boot/initramfs-linux-hardened.img"

PIN = "Record the image paths from the active presets"
SHAPE = "Require a nonempty list of absolute image paths"
COPY = "Early-bind vfio in the initramfs"
DROP_IN_TIME = "Read when the drop-in was written"
NOTE_LOOK = "Look for an unfinished initramfs rebuild"
IMAGE_TIMES = "Read the timestamp of each preset image"
VALIDATE = "Validate the drop-in, rebuild marker and image paths"
DECIDE = "Decide whether the initramfs is behind the drop-in"
SAY = "Say that an apply would rebuild the initramfs"
NOTE = "Mark the initramfs rebuild in progress"
REBUILD = "Rebuild the initramfs before the VFIO entry becomes the default"
FORGET = "Clear the marker after a successful rebuild"
LOADER = "Make VFIO the normal laboratory boot path"
RETIRE = "Retire the installer's unguarded bootstrap entry"
# The tasks that run for real, in the order the role must have them.
REAL = (TASK_NAME, PIN, SHAPE, COPY, DROP_IN_TIME, NOTE_LOOK, IMAGE_TIMES, VALIDATE, DECIDE, SAY,
        NOTE, REBUILD, FORGET, LOADER, RETIRE)
# The tasks that need the host. Here each is a stand-in of the same name.
STAND_INS = frozenset({
    "Check the systemd-boot entries directory",
    "Refuse without systemd-boot in place",
    "Refuse boot rendering without validated VFIO IDs",
    "Read the LUKS UUID at runtime",
    "Verify the UUID shape before it touches a boot entry",
    "Pin the UUID for the templates",
    "Read the mount of every directory the boot files go into",
    "Decide the file mode the ESP keeps",
    "Pin the boot files' mode",
    "Refuse a boot file mode that is not a 0NNN string",
    "Install the boot profiles",
    "Record that the vfio_boot brick landed",
})
GUARD = "Verify the isolated fixture before the role's tasks"
CUT = "The run is cut here"
OWED = "vfio_boot_initramfs_owed | length > 0"
APPLY = ["not ansible_check_mode", OWED]
MKINITCPIO = "{{ vfio_boot_mkinitcpio_bin }}"
MODE = "{{ vfio_boot_loader_file_mode }}"
DROP_IN_PATH = "/etc/mkinitcpio.conf.d/" + DROP_IN_NAME
NOTE_PATH = "/etc/mkinitcpio.conf.d/10-vfio.rebuild"
LOADER_PATH = "/boot/loader/loader.conf"
INSTALLER_ENTRY = "/boot/loader/entries/arch-hardened.conf"
HOST_DIRECTORIES = ("/boot/", "/etc/")
READ_ONLY = frozenset({"ansible.builtin.stat", "ansible.builtin.assert", "ansible.builtin.set_fact",
                       "ansible.builtin.debug"})
WRITERS = frozenset({"ansible.builtin.copy", "ansible.builtin.file", "ansible.builtin.lineinfile",
                     "ansible.builtin.command"})
# What bootstrap/installer writes (install_bootloader).
INSTALLER_LOADER = "default arch-hardened.conf\ntimeout 3\nconsole-mode max\neditor no\n"
VFIO_DEFAULT = "default Arch-Linux-Hardened-Vfio.conf"
CHANGED_REASON = "10-vfio.conf has just changed"
NOTE_REASON = "the previous rebuild did not finish"
# An even second in the past: what the stand-in writes now is newer.
EVEN = 1_700_000_000

STAND_IN = '''#!{python}
import json
import os
import sys
from pathlib import Path


def text(path):
    return Path(path).read_text(encoding="utf-8") if Path(path).is_file() else None


behaviour = Path({behaviour!r}).read_text(encoding="utf-8").strip()
with Path({trace!r}).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps({{"argv": sys.argv[1:], "loader": text({loader!r}),
                             "installer_entry": Path({entry!r}).exists(),
                             "drop_in": text({drop_in!r}), "note": Path({note!r}).exists()}}) + "\\n")
if behaviour in ("builds", "writes-then-fails"):
    fresh = Path({drop_in!r}).stat().st_mtime + 4
    for image in {images!r}:
        Path(image).write_bytes(b"an initramfs from the stand-in\\n")
        os.utime(image, (fresh, fresh))
sys.exit(0 if behaviour == "builds" else 1)
'''


class Red(Exception):
    """One part of the contract is red; the other parts still run."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Red(message)


@dataclass
class Run:
    rc: int
    events: list[dict[str, Any]]
    changed: int
    calls: list[dict[str, Any]]


def outcome(event: dict[str, Any]) -> str:
    if event["status"] != "ok":
        return str(event["status"])
    return "changed" if event["result"].get("changed") else "ok"


def moved(value: Any, root: Path) -> Any:
    """The same value with every /etc and /boot path below the fixture."""
    if isinstance(value, str):
        return f"{root}{value}" if value.startswith(HOST_DIRECTORIES) else value
    if isinstance(value, list):
        return [moved(item, root) for item in value]
    if isinstance(value, dict):
        return {key: moved(item, root) for key, item in value.items()}
    return value


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [found for item in value for found in strings(item)]
    if isinstance(value, dict):
        return [found for item in value.values() for found in strings(item)]
    return []


def role_tasks() -> list[dict[str, Any]]:
    tasks = load(ROLE / "tasks/main.yml")
    require(isinstance(tasks, list) and all(isinstance(task, dict) and isinstance(task.get("name"), str)
                                            for task in tasks),
            "vfio_boot tasks are not a flat list of named tasks")
    names = [task["name"] for task in tasks]
    require(len(set(names)) == len(names), "two tasks of vfio_boot have one name")
    unknown = [name for name in names if name not in REAL and name not in STAND_INS]
    require(not unknown, f"the contract does not know whether to run these tasks or stand in for them: {unknown!r}")
    return tasks


class Fixture:
    """One /etc and /boot as the installer leaves them, and a stand-in for mkinitcpio."""

    def __init__(self, workspace: Path, hooks: str) -> None:
        self.workspace = workspace
        self.root = workspace / "root"
        self.config = self.root / "etc/mkinitcpio.conf"
        self.presets = self.root / "etc/mkinitcpio.d"
        self.drop_in = Path(f"{self.root}{DROP_IN_PATH}")
        self.note = Path(f"{self.root}{NOTE_PATH}")
        self.loader = Path(f"{self.root}{LOADER_PATH}")
        self.installer_entry = Path(f"{self.root}{INSTALLER_ENTRY}")
        self.image = self.root / "boot/initramfs-linux-hardened.img"
        self.fallback = self.root / "boot/initramfs-linux-hardened-fallback.img"
        self.drop_in.parent.mkdir(parents=True)
        self.presets.mkdir()
        self.installer_entry.parent.mkdir(parents=True)
        self.config.write_text(main_file(hooks), encoding="utf-8")
        (self.presets / "linux-hardened.preset").write_text(
            f'ALL_kver="{self.root}/boot/vmlinuz-linux-hardened"\n\nPRESETS=(\'default\' \'fallback\')\n\n'
            f'default_image="{self.image}"\nfallback_image="{self.fallback}"\n'
            'fallback_options="-S autodetect"\n', encoding="utf-8")
        self.loader.write_text(INSTALLER_LOADER, encoding="utf-8")
        self.installer_entry.write_text("title   Arch Linux (Hardened)\n", encoding="utf-8")
        # The installer built the images a day before the role's drop-in.
        for image in (self.image, self.fallback):
            image.write_bytes(b"an initramfs from the installer\n")
            os.utime(image, (time.time() - 86400, time.time() - 86400))
        self.trace = workspace / "mkinitcpio.jsonl"
        self.behaviour = workspace / "behaviour"
        self.behave("builds")
        self.stand_in = workspace / "bin/mkinitcpio"
        self.stand_in.parent.mkdir()
        self.stand_in.write_text(STAND_IN.format(
            python=sys.executable, behaviour=str(self.behaviour), trace=str(self.trace),
            loader=str(self.loader), entry=str(self.installer_entry), drop_in=str(self.drop_in),
            note=str(self.note), images=[str(self.image), str(self.fallback)]), encoding="utf-8")
        self.stand_in.chmod(0o700)
        callbacks = workspace / "callbacks"
        callbacks.mkdir()
        (callbacks / "esp_contract.py").write_text(CALLBACK, encoding="utf-8")
        self.configuration = workspace / "ansible.cfg"
        self.configuration.write_text(f"[defaults]\nstdout_callback = esp_contract\n"
                                      f"callback_plugins = {callbacks}\nretry_files_enabled = False\n",
                                      encoding="utf-8")
        self.runs = 0

    def behave(self, behaviour: str) -> None:
        self.behaviour.write_text(behaviour + "\n", encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        if not self.trace.exists():
            return []
        return [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]

    def snapshot(self) -> dict[str, tuple[bytes | None, int, int]]:
        """Every file and directory of the tree: content, time and mode."""
        found: dict[str, tuple[bytes | None, int, int]] = {}
        for path in sorted(self.root.rglob("*")):
            status = path.lstat()
            content = path.read_bytes() if path.is_file() and not path.is_symlink() else None
            found[str(path.relative_to(self.root))] = (content, status.st_mtime_ns, status.st_mode)
        return found

    def variables(self) -> dict[str, str]:
        return {"vfio_boot_repository_root": str(ROOT), "vfio_boot_python_bin": sys.executable,
                "vfio_boot_mkinitcpio_config": str(self.config),
                "vfio_boot_mkinitcpio_presets": str(self.presets),
                "vfio_boot_mkinitcpio_bin": str(self.stand_in),
                "vfio_boot_loader_file_mode": "0644",
                "ansible_python_interpreter": sys.executable}

    def runnable(self, task: dict[str, Any], handler: bool = False) -> dict[str, Any]:
        """A task of the role with its paths below the fixture, or a refusal to run it."""
        name = task["name"]
        module = module_of(task)
        require(not {"delegate_to", "become", "connection", "environment"} & task.keys(),
                f"{name!r} overrides the fixture execution environment")
        require(module in READ_ONLY | WRITERS, f"{name!r} uses {module}, which this contract does not run")
        task = moved(task, self.root)
        args = task[module]
        if module == "ansible.builtin.copy" and "src" in args:
            require(args["src"] == DROP_IN_NAME, f"{name!r} copies {args['src']!r}, not the role's drop-in")
            args["src"] = str(DROP_IN)
        if module in ("ansible.builtin.copy", "ansible.builtin.file", "ansible.builtin.lineinfile") \
                and os.geteuid() != 0:
            # Only root can give a file to root. The lab runs this as root.
            for key in ("owner", "group"):
                require(args.get(key, "root") == "root", f"{name!r} gives the file to {args.get(key)!r}")
                args.pop(key, None)
        if name == VALIDATE and os.geteuid() != 0:
            # The fixture user owns the marker that root owns in the role.
            args["that"] = [condition.replace("vfio_boot_rebuild_note.stat.uid == 0",
                                              f"vfio_boot_rebuild_note.stat.uid == {os.geteuid()}")
                            for condition in args["that"]]
        if module == "ansible.builtin.command":
            words = args.get("argv") if isinstance(args, dict) else str(args).split()
            if name == TASK_NAME:
                require(words == TASK_ARGV, f"{name!r} does not run the hooks tool on the role's paths: {words!r}")
            else:
                # The stand-in, by the variable or as the first mkinitcpio of PATH.
                require(isinstance(words, list) and words[:1] in ([MKINITCPIO], ["mkinitcpio"]),
                        f"{name!r} runs {words!r}, which this contract does not run")
        if module in WRITERS - {"ansible.builtin.command"}:
            targets = {COPY: self.drop_in, NOTE: self.note, FORGET: self.note,
                       LOADER: self.loader, RETIRE: self.installer_entry}
            require(name in targets and args.get("path", args.get("dest")) == str(targets[name]),
                    f"{name!r} does not write its fixture path")
        if module in WRITERS and name != TASK_NAME:
            for text in strings(args):
                inside = text.startswith((str(self.root) + "/", str(DROP_IN)))
                require(inside or not text.startswith("/"), f"{name!r} names {text!r}, outside the fixture")
                require("{{" not in text or text in (MKINITCPIO, MODE),
                        f"{name!r} takes {text!r} from a variable this contract does not set")
        if handler:
            require(module == "ansible.builtin.command", f"the handler {name!r} is not a command")
        return task

    def run(self, check: bool = False, cut: bool = False) -> Run:
        executable = shutil.which("ansible-playbook")
        require(executable is not None, "ansible-playbook is required for the runtime fixture")
        variables = self.variables()
        guard = {"name": GUARD, "ansible.builtin.assert": {"that": [
            f"{key} == {json.dumps(value)}" for key, value in variables.items()
        ] + [f"vfio_boot_hooks_tool == {json.dumps(str(TOOL))}",
             f"vfio_boot_initramfs_drop_in == {json.dumps(str(DROP_IN))}"]}}
        body: list[dict[str, Any]] = []
        for task in role_tasks():
            if task["name"] in STAND_INS:
                body.append({"name": task["name"], "ansible.builtin.debug": {"msg": "stand-in"}})
                continue
            body.append(self.runnable(task))
            if cut and task["name"] == COPY:
                body.append({"name": CUT, "ansible.builtin.fail": {"msg": "the run is cut here"}})
        play: dict[str, Any] = {"name": "Run the rebuild tasks of vfio_boot on a fixture", "hosts": "localhost",
                                "connection": "local", "gather_facts": False, "become": False,
                                "vars_files": [str(ROLE / "defaults/main.yml")], "pre_tasks": [guard],
                                "tasks": body}
        # A role that went back to a handler is run with it, to show what
        # Ansible does with a handler when a later task fails.
        if (ROLE / "handlers/main.yml").exists():
            play["handlers"] = [self.runnable(handler, handler=True)
                                for handler in load(ROLE / "handlers/main.yml")]
        self.runs += 1
        play_path = self.workspace / f"play-{self.runs}.yml"
        play_path.write_text(yaml.safe_dump([play], sort_keys=False), encoding="utf-8")
        overrides = self.workspace / "overrides.json"
        overrides.write_text(json.dumps(variables), encoding="utf-8")
        environment = child_environment(self.workspace, self.configuration)
        environment["PATH"] = f"{self.stand_in.parent}{os.pathsep}{environment['PATH']}"
        argv = [executable, "-i", "localhost,", "--connection", "local",
                "--extra-vars", f"@{overrides}", str(play_path)]
        if check:
            argv.append("--check")
        before = len(self.calls())
        with subprocess.Popen(argv, cwd=self.workspace, env=environment, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              start_new_session=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=120)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                stdout, stderr = process.communicate()
                require(False, f"ansible-playbook timed out: {stdout}\n{stderr}")
        try:
            report = json.loads(stdout)
        except json.JSONDecodeError:
            require(False, f"ansible-playbook produced no JSON report: rc={process.returncode}\n{stdout}\n{stderr}")
        events = report.get("events", [])
        require(bool(events) and events[0].get("task") == GUARD and events[0].get("status") == "ok",
                f"the fixture guard failed before the role's tasks: {events[:1]!r}")
        require(all(event.get("host") == "localhost" for event in events), "execution escaped localhost")
        return Run(process.returncode, events[1:], report["stats"]["localhost"]["changed"],
                   self.calls()[before:])


def read(run: Run, context: str, *, changed: tuple[str, ...] = (), skipped: tuple[str, ...] = (),
         failed: str | None = None, calls: int = 0) -> None:
    """Check task outcomes, the recap and every recorded invocation."""
    expected: list[tuple[str, str]] = []
    for task in role_tasks():
        name = task["name"]
        if name == failed:
            expected.append((name, "failed"))
            break
        expected.append((name, "changed" if name in changed else "skipped" if name in skipped else "ok"))
        if failed == CUT and name == COPY:
            expected.append((CUT, "failed"))
            break
    found = [(event["task"], outcome(event)) for event in run.events]
    names = [task["name"] for task in role_tasks()] + [CUT]
    late = [event for event in found if event[0] not in names]
    require(not late, f"{context}: a handler ran at the end of the play, after every task of the role: {late!r}")
    differences = [f"{got} where {wanted} was expected" for wanted, got in zip(expected, found) if wanted != got]
    require(len(run.calls) == calls,
            f"{context}: mkinitcpio was called {len(run.calls)} times, not {calls}; the tasks: {found!r}")
    require(found == expected,
            f"{context}: {differences[0] if differences else f'{len(found)} tasks ran, not {len(expected)}'}; "
            f"all of them: {found!r}")
    require(run.rc == (2 if failed else 0), f"{context}: ansible-playbook ended with {run.rc}")
    require(run.changed == len(changed), f"{context}: the recap counts {run.changed} changes, not {len(changed)}")
    require(all(call["argv"] == ["-P"] for call in run.calls),
            f"{context}: mkinitcpio was not called with -P alone: {run.calls!r}")


def reasons(run: Run, context: str) -> list[str]:
    """What the role decided, and that check mode said it when a rebuild is owed."""
    decided = [event for event in run.events if event["task"] == DECIDE]
    require(len(decided) == 1, f"{context}: the decision was not reached")
    owed = decided[0]["result"].get("ansible_facts", {}).get("vfio_boot_initramfs_owed")
    require(isinstance(owed, list) and all(isinstance(reason, str) for reason in owed),
            f"{context}: the decision is not a list of reasons: {owed!r}")
    said = [event for event in run.events if event["task"] == SAY and event["status"] == "ok"]
    if said:
        message = str(said[0]["result"].get("msg", ""))
        require("mkinitcpio -P" in message and all(reason in message for reason in owed) and owed,
                f"{context}: check mode does not say that an apply would rebuild, and why: {message!r}")
    return owed


def before_the_default(call: dict[str, Any], context: str) -> None:
    """What the stand-in saw when it was called: the drop-in in place, the loader as the installer left it."""
    require(call["drop_in"] == DROP_IN.read_text(encoding="utf-8"),
            f"{context}: mkinitcpio ran without the role's drop-in in place")
    require(call["loader"] == INSTALLER_LOADER,
            f"{context}: mkinitcpio ran after loader.conf was written: {call['loader']!r}")
    require(call["installer_entry"] is True, f"{context}: mkinitcpio ran after the installer's entry was removed")
    require(call["note"] is True, f"{context}: mkinitcpio ran without the note that a rebuild has begun")


def landed(fixture: Fixture, context: str) -> None:
    lines = fixture.loader.read_text(encoding="utf-8").splitlines()
    require(lines == [VFIO_DEFAULT, *INSTALLER_LOADER.splitlines()[1:]],
            f"{context}: loader.conf is not the installer's with the VFIO default: {lines!r}")
    require(not fixture.installer_entry.exists(), f"{context}: the installer's entry is still there")
    require(not fixture.note.exists(), f"{context}: the note of a rebuild is still there")


def untouched(fixture: Fixture, context: str) -> None:
    require(fixture.loader.read_text(encoding="utf-8") == INSTALLER_LOADER,
            f"{context}: loader.conf is no longer the installer's")
    require(fixture.installer_entry.is_file(), f"{context}: the installer's entry is gone")


def checked(fixture: Fixture, context: str, **expected: Any) -> list[str]:
    """A check mode run: nothing called, nothing written, and the reasons it gives."""
    before = fixture.snapshot()
    run = fixture.run(check=True)
    read(run, context, calls=0, **expected)
    after = fixture.snapshot()
    different = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    require(not different, f"{context}: check mode wrote {different!r}")
    owed = reasons(run, context)
    said = [event for event in run.events if event["task"] == SAY and event["status"] == "ok"]
    require(bool(said) == bool(owed), f"{context}: a rebuild is {'owed' if owed else 'not owed'} "
            f"and check mode {'says so' if said else 'says nothing'}")
    return owed


NOTHING = {"skipped": (SAY, NOTE, REBUILD, FORGET)}
PREVIEW = (NOTE, REBUILD, FORGET)


def first_run(fixture: Fixture) -> list[str]:
    """Contracts 1, 3 and 5: one rebuild before loader.conf, then none."""
    # Make the changed copy the only reason to build, even on a clock
    # that puts the installed images ahead of the new drop-in.
    ahead = time.time() + 86400
    for image in (fixture.image, fixture.fallback):
        os.utime(image, (ahead, ahead))
    owed = checked(fixture, "a new computer (--check)", changed=(COPY, SAY, LOADER, RETIRE), skipped=PREVIEW)
    require(owed == [CHANGED_REASON], f"a new computer (--check): the reasons are {owed!r}")
    run = fixture.run()
    read(run, "the first run", changed=(COPY, NOTE, REBUILD, FORGET, LOADER, RETIRE), skipped=(SAY,), calls=1)
    before_the_default(run.calls[0], "the first run")
    landed(fixture, "the first run")
    read(fixture.run(), "the run after it", **NOTHING)
    owed = checked(fixture, "an initramfs that is up to date (--check)", **NOTHING)
    require(owed == [], f"an initramfs that is up to date (--check): the reasons are {owed!r}")
    return ["contract 1: the first run rebuilds once, with the drop-in in place and the installer's loader",
            "contract 3: the next run rebuilds nothing and reports no change",
            "contract 5: check mode calls nothing and writes nothing, on a new computer and on one up to date"]


def cut_run(fixture: Fixture) -> list[str]:
    """Contracts 2, 3 and 5: a run cut after the drop-in is caught up by the next."""
    read(fixture.run(cut=True), "the run that is cut", changed=(COPY,), failed=CUT)
    untouched(fixture, "the run that is cut")
    require(fixture.drop_in.is_file(), "the run that is cut: the drop-in was not written")
    older = [f"{image} is older than {DROP_IN_NAME}" for image in (fixture.image, fixture.fallback)]
    owed = checked(fixture, "after the cut (--check)", changed=(SAY, LOADER, RETIRE), skipped=PREVIEW)
    require(owed == older, f"after the cut (--check): the reasons are {owed!r}, not {older!r}")
    run = fixture.run()
    read(run, "the run after the cut", changed=(NOTE, REBUILD, FORGET, LOADER, RETIRE), skipped=(SAY,), calls=1)
    before_the_default(run.calls[0], "the run after the cut")
    landed(fixture, "the run after the cut")
    read(fixture.run(), "the third run", **NOTHING)
    return ["contract 2: a run cut after the drop-in rebuilds nothing; the next run rebuilds before loader.conf",
            "contract 3: the run after that rebuilds nothing and reports no change",
            "contract 5: after the cut, check mode calls nothing and says that both images are older"]


def failed_rebuild(fixture: Fixture) -> list[str]:
    """Contract 4: a mkinitcpio that fails stops the role, and every next run tries again."""
    fixture.behave("fails")
    read(fixture.run(), "a mkinitcpio that fails", changed=(COPY, NOTE), skipped=(SAY,), failed=REBUILD, calls=1)
    untouched(fixture, "a mkinitcpio that fails")
    owed = checked(fixture, "after the failure (--check)", changed=(SAY, LOADER, RETIRE), skipped=PREVIEW)
    require(NOTE_REASON in owed, f"after the failure (--check): the reasons are {owed!r}")
    read(fixture.run(), "a mkinitcpio that fails again", skipped=(SAY, NOTE), failed=REBUILD, calls=1)
    untouched(fixture, "a mkinitcpio that fails again")
    fixture.behave("builds")
    run = fixture.run()
    read(run, "the run after the failures", changed=(REBUILD, FORGET, LOADER, RETIRE), skipped=(SAY, NOTE), calls=1)
    before_the_default(run.calls[0], "the run after the failures")
    landed(fixture, "the run after the failures")
    read(fixture.run(), "the run after the repair", **NOTHING)
    return ["contract 4: a failed rebuild stops the role with the installer's loader and entry; "
            "the next run tries again, and so does the one after",
            "contract 5: after the failure, check mode calls nothing and says that a rebuild did not finish"]


def failed_after_writing(fixture: Fixture) -> list[str]:
    """Contract 4, as mkinitcpio fails: the image is written, then the exit is 1."""
    fixture.behave("writes-then-fails")
    read(fixture.run(), "a mkinitcpio that writes and fails", changed=(COPY, NOTE), skipped=(SAY,),
         failed=REBUILD, calls=1)
    untouched(fixture, "a mkinitcpio that writes and fails")
    written = fixture.drop_in.stat().st_mtime
    require(all(image.stat().st_mtime >= written for image in (fixture.image, fixture.fallback)),
            "a mkinitcpio that writes and fails: the images are not newer than the drop-in, "
            "so this case shows nothing")
    fixture.behave("builds")
    run = fixture.run()
    require(reasons(run, "the run after it") == [NOTE_REASON],
            f"the run after a mkinitcpio that wrote and failed: the reasons are {reasons(run, 'the run after it')!r}")
    read(run, "the run after a mkinitcpio that wrote and failed", changed=(REBUILD, FORGET, LOADER, RETIRE),
         skipped=(SAY, NOTE), calls=1)
    landed(fixture, "the run after a mkinitcpio that wrote and failed")
    read(fixture.run(), "the run after the repair", **NOTHING)
    return ["contract 4: a rebuild that wrote its images and failed is run again, though the images are newer"]


def ages(fixture: Fixture) -> list[str]:
    """Contract 6: times in steps of two seconds, and an image that is gone."""
    def at(path: Path, seconds: float) -> None:
        os.utime(path, ns=(int(seconds * 1_000_000_000),) * 2)

    read(fixture.run(), "the first run", changed=(COPY, NOTE, REBUILD, FORGET, LOADER, RETIRE), skipped=(SAY,),
         calls=1)
    # The drop-in at 1.7 s, an image at 0 s and one at the same instant: the
    # same two seconds, though the first image is the older file.
    at(fixture.drop_in, EVEN + 1.7)
    at(fixture.image, EVEN)
    at(fixture.fallback, EVEN + 1.7)
    read(fixture.run(), "an image in the same two seconds as the drop-in", **NOTHING)
    # 10 ms apart, and in the two seconds before.
    at(fixture.drop_in, EVEN + 2)
    at(fixture.image, EVEN + 3)
    at(fixture.fallback, EVEN + 1.99)
    older = [f"{fixture.fallback} is older than {DROP_IN_NAME}"]
    owed = checked(fixture, "an image in the two seconds before (--check)", changed=(SAY,), skipped=PREVIEW)
    require(owed == older, f"an image in the two seconds before (--check): the reasons are {owed!r}, not {older!r}")
    read(fixture.run(), "an image in the two seconds before", changed=(NOTE, REBUILD, FORGET), skipped=(SAY,),
         calls=1)
    read(fixture.run(), "the run after it", **NOTHING)
    fixture.image.unlink()
    missing = [f"{fixture.image} is missing"]
    owed = checked(fixture, "an image that is gone (--check)", changed=(SAY,), skipped=PREVIEW)
    require(owed == missing, f"an image that is gone (--check): the reasons are {owed!r}, not {missing!r}")
    read(fixture.run(), "an image that is gone", changed=(NOTE, REBUILD, FORGET), skipped=(SAY,), calls=1)
    require(fixture.image.is_file(), "an image that is gone: the stand-in did not write it")
    return ["contract 6: an image in the same two seconds as the drop-in is up to date; "
            "one in the two seconds before, or missing, is rebuilt"]


def unsafe_paths(fixture: Fixture) -> list[str]:
    """A marker may only be removed if it is the empty file the role creates."""
    fixture.drop_in.write_bytes(DROP_IN.read_bytes())
    fixture.drop_in.chmod(0o644)
    fixture.note.mkdir()
    (fixture.note / "keep").write_text("keep", encoding="utf-8")
    read(fixture.run(), "a directory in place of the marker", failed=VALIDATE)
    require((fixture.note / "keep").is_file(), "the marker task deleted a directory")
    shutil.rmtree(fixture.note)
    fixture.note.write_text("unrelated", encoding="utf-8")
    fixture.note.chmod(0o600)
    read(fixture.run(), "an unrelated file at the marker path", failed=VALIDATE)
    fixture.note.write_bytes(b"")
    fixture.note.chmod(0o644)
    read(fixture.run(), "a public marker", failed=VALIDATE)
    fixture.note.chmod(0o600)
    second = fixture.note.with_suffix(".other")
    second.hardlink_to(fixture.note)
    read(fixture.run(), "a marker with another link", failed=VALIDATE)
    fixture.note.unlink()
    fixture.note.symlink_to(second)
    read(fixture.run(), "a redirected marker", failed=VALIDATE)
    fixture.note.unlink()
    fixture.fallback.unlink()
    fixture.fallback.symlink_to(fixture.image)
    read(fixture.run(), "a redirected image", failed=VALIDATE)
    untouched(fixture, "unsafe paths")
    return ["paths: unsafe markers and a linked image stop the role before mkinitcpio"]


class ImageTree(Tree):
    def argv(self, pending: bool = True) -> list[str]:
        return [*super().argv(pending), "--images"]


def check_images(hooks: str) -> list[str]:
    """The tool names the files `mkinitcpio -P` writes, and refuses to guess one."""
    good = main_file(hooks)
    fallback = "/boot/initramfs-linux-hardened-fallback.img"
    uki = "/efi/EFI/Linux/arch-linux-hardened.efi"
    scalar = PRESET.replace("PRESETS=('default')", "PRESETS=default")
    named: dict[str, tuple[dict[str, str], list[str]]] = {
        "the stock preset": ({"linux-hardened.preset": PRESET}, [STOCK_IMAGE]),
        "a fallback image": ({"linux-hardened.preset": PRESET + "PRESETS=('default' 'fallback')\n"
                              f'fallback_image="{fallback}"\nfallback_options="-S autodetect"\n'},
                             [STOCK_IMAGE, fallback]),
        "a fallback image that is not built": ({"linux-hardened.preset": PRESET + f'fallback_image="{fallback}"\n'
                                                'fallback_uki="${ESP}/fallback.efi"\n'}, [STOCK_IMAGE]),
        "PRESETS that grows": ({"linux-hardened.preset": PRESET + "PRESETS+=('fallback')\n"
                                f"fallback_image={fallback}\n"}, [STOCK_IMAGE, fallback]),
        "PRESETS over several lines": ({"linux-hardened.preset": PRESET + "PRESETS=(\n  'default'  # the one\n"
                                        f"  fallback\n)\nfallback_image='{fallback}'\n"}, [STOCK_IMAGE, fallback]),
        "PRESETS as one word": ({"linux-hardened.preset": scalar}, [STOCK_IMAGE]),
        "an image and a unified kernel image": ({"linux-hardened.preset": PRESET + f'default_uki="{uki}"\n'},
                                                [STOCK_IMAGE, uki]),
        "a unified kernel image alone": ({"linux-hardened.preset": PRESET + f'default_image=""\ndefault_uki="{uki}"\n'},
                                         [uki]),
        "the older name of a unified kernel image": ({"linux-hardened.preset": PRESET + f"default_efi_image={uki}\n"},
                                                     [STOCK_IMAGE, uki]),
        "both names of a unified kernel image": ({"linux-hardened.preset": PRESET + "default_efi_image=/efi/old.efi\n"
                                                  f"default_uki={uki}\n"}, [STOCK_IMAGE, uki]),
        "an empty unified kernel image before its older name": (
            {"linux-hardened.preset": PRESET + "default_uki=\ndefault_efi_image=/efi/old.efi\n"}, [STOCK_IMAGE]),
        "an image named twice": ({"linux-hardened.preset": PRESET + "default_image=/boot/other.img\n"},
                                 ["/boot/other.img"]),
        "an image name that grows": ({"linux-hardened.preset": PRESET + "default_image+=.old\n"},
                                     [STOCK_IMAGE + ".old"]),
        "two presets with one image": ({"linux.preset": PRESET, "linux-lts.preset": PRESET}, [STOCK_IMAGE]),
        "two presets": ({"linux.preset": PRESET, "linux-lts.preset": PRESET.replace("linux-hardened", "linux-lts")},
                        ["/boot/initramfs-linux-lts.img", STOCK_IMAGE]),
        "a preset that builds nothing beside one that does": (
            {"linux.preset": PRESET, "empty.preset": "PRESETS=()\ndefault_image=/boot/never.img\n"}, [STOCK_IMAGE]),
    }
    with tempfile.TemporaryDirectory(prefix="rebuild-contract-presets-") as temporary:
        workspace = Path(temporary)
        for index, (case, (presets, images)) in enumerate(named.items()):
            result = run_tool(ImageTree(workspace / f"named-{index}", good, presets=presets).argv())
            require(result.returncode == 0 and not result.stderr, f"{case}: refused: {result.stderr!r}")
            answer = json.loads(result.stdout)
            require(answer.get("images") == images,
                    f"{case}: the tool names {answer.get('images')!r}, not {images!r}")
        guessed = {
            "an image named from a variable": ('ESP="/efi"\ndefault_uki="${ESP}/EFI/Linux/arch.efi"\n',
                                               "from another variable"),
            "PRESETS from a variable": ("PRESETS=($KERNELS)\n", "from another variable"),
            "an image that is an array": (f"default_image=({STOCK_IMAGE})\n", "an array"),
            "an image named from where mkinitcpio is run": ("default_image=boot/initramfs.img\n",
                                                            "does not start at /"),
            "two names in one word of PRESETS": ("PRESETS=('default fallback')\n", "not a plain word"),
            "PRESETS as a string, then an array": ("PRESETS=default\nPRESETS+=(fallback)\n", "a string and an array"),
            "an image as an array, then a string": ("default_image=(/boot/a.img)\ndefault_image+=.old\n",
                                                    "a string and an array"),
            "a scalar replacing only the first element": ("PRESETS=(default fallback)\nPRESETS=default\n",
                                                         "a string and an array"),
            "no name in PRESETS": ("PRESETS=()\n", "name no file"),
            "an empty image and no unified kernel image": ('default_image=""\n', "name no file"),
        }
        for index, (case, (line, reason)) in enumerate(guessed.items()):
            refused(ImageTree(workspace / f"guessed-{index}", good, presets={"linux-hardened.preset": PRESET + line}),
                    case, reason)
        refused(ImageTree(workspace / "no-presets-variable", good,
                          presets={"linux.preset": "default_image=/boot/a.img\n"}),
                "a preset without PRESETS", "name no file")
        linked = ImageTree(workspace / "linked", good)
        (linked.presets / "other.preset").symlink_to(linked.presets / "linux-hardened.preset")
        refused(linked, "a linked preset", "other.preset", "redirected")
        (linked.presets / "other.preset").unlink()
        moved_presets = linked.presets.rename(linked.presets.with_name("elsewhere"))
        linked.presets.symlink_to(moved_presets, target_is_directory=True)
        refused(linked, "a linked preset directory", "mkinitcpio.d is redirected")
    return [f"tool: the files of {len(named)} presets named as mkinitcpio -P writes them, "
            f"{len(guessed) + 3} that it would have to guess refused"]


def check_role() -> list[str]:
    tasks = role_tasks()
    names = [task["name"] for task in tasks]
    by_name = {task["name"]: task for task in tasks}
    present = [name for name in names if name in REAL]
    require(present == list(REAL),
            f"the tasks that decide and run the rebuild are missing or out of order: {present!r}")
    notified = [task["name"] for task in tasks if "notify" in task]
    require(not notified, f"a handler at the end of the play is notified again, by {notified!r}: "
            "Ansible drops it when a later role fails")
    handlers = load(ROLE / "handlers/main.yml") if (ROLE / "handlers/main.yml").exists() else []
    rebuilding = [handler.get("name") for handler in handlers or [] if "mkinitcpio" in " ".join(strings(handler))]
    require(not rebuilding, f"a handler rebuilds the initramfs at the end of the play: {rebuilding!r}")
    callers = [task["name"] for task in tasks
               if task["name"] != TASK_NAME and "mkinitcpio" in " ".join(strings(task.get(module_of(task))))
               and module_of(task) == "ansible.builtin.command"]
    require(callers == [REBUILD], f"mkinitcpio is not run by one task, {REBUILD!r}: {callers!r}")

    rebuild = by_name[REBUILD]
    require(rebuild == {"name": REBUILD, "ansible.builtin.command": {"argv": [MKINITCPIO, "-P"]},
                        "changed_when": True, "when": APPLY},
            f"the rebuild is not `mkinitcpio -P` alone, when owed, with its failure kept: {rebuild!r}")
    defaults = load(ROLE / "defaults/main.yml")
    require(defaults.get("vfio_boot_mkinitcpio_bin") == "/usr/bin/mkinitcpio",
            "vfio_boot does not name mkinitcpio by its absolute path")

    hooks_task = by_name[TASK_NAME]
    register = hooks_task.get("register")
    require(isinstance(register, str) and register != "", "the hooks task does not keep the tool's answer")
    require(by_name[PIN] == {"name": PIN, "ansible.builtin.set_fact": {
        "vfio_boot_initramfs_files": "{{ (%s.stdout | from_json).images }}" % register}},
        f"the files are not the ones the tool named: {by_name[PIN]!r}")
    shape = by_name[SHAPE]
    require(module_of(shape) == "ansible.builtin.assert" and set(shape) == {"name", "ansible.builtin.assert"}
            and shape["ansible.builtin.assert"].get("that") == [
                "vfio_boot_initramfs_files is sequence",
                "vfio_boot_initramfs_files is not string",
                "vfio_boot_initramfs_files is not mapping",
                "vfio_boot_initramfs_files | length > 0",
                "vfio_boot_initramfs_files | select('string') | select('match', '^/') | list "
                "== vfio_boot_initramfs_files"],
            f"an answer that is not a list of absolute paths is not refused: {shape!r}")
    writers = [index for index, task in enumerate(tasks)
               if module_of(task) not in READ_ONLY
               and not (module_of(task) == "ansible.builtin.command" and task.get("changed_when") is False)]
    require(names.index(SHAPE) < min(writers),
            f"the files are named after {names[min(writers)]!r}, which writes")

    copy = by_name[COPY]
    require(copy.get("ansible.builtin.copy", {}).get("dest") == DROP_IN_PATH and isinstance(copy.get("register"), str),
            f"the drop-in is not installed and its result kept: {copy!r}")
    looks = {DROP_IN_TIME: DROP_IN_PATH, NOTE_LOOK: NOTE_PATH, IMAGE_TIMES: "{{ item }}"}
    for name, path in looks.items():
        task = by_name[name]
        args = task.get("ansible.builtin.stat", {})
        require(args.get("path") == path and isinstance(task.get("register"), str),
                f"{name!r} does not look at {path}: {task!r}")
        require(args.get("follow") is False, f"{name!r} may follow a redirected path")
        # An image is tens of megabytes: its time is read, never its content.
        require(args.get("get_checksum") is False,
                f"{name!r} reads the whole file to hash it, on every run")
        require(not {"when", "check_mode", "failed_when", "ignore_errors"} & set(task),
                f"{name!r} does not always look: {sorted(task)!r}")
    require(by_name[IMAGE_TIMES].get("loop") == "{{ vfio_boot_initramfs_files }}",
            f"{IMAGE_TIMES!r} does not look at every file the tool named")
    require(any("vfio_boot_rebuild_note.stat.uid == 0" in condition
                for condition in by_name[VALIDATE]["ansible.builtin.assert"]["that"]),
            "the marker need not belong to root")
    decide = by_name[DECIDE]
    require(module_of(decide) == "ansible.builtin.set_fact"
            and set(decide["ansible.builtin.set_fact"]) == {"vfio_boot_initramfs_owed"}
            and set(decide) <= {"name", "ansible.builtin.set_fact", "vars"},
            f"the decision is not one fact, always decided: {decide!r}")

    say = by_name[SAY]
    require(module_of(say) == "ansible.builtin.debug" and say.get("when") == ["ansible_check_mode", OWED],
            f"check mode does not say when a rebuild is owed: {say!r}")
    note, forget = by_name[NOTE], by_name[FORGET]
    require(note == {"name": NOTE, "ansible.builtin.file": {"path": NOTE_PATH, "state": "touch",
                    "owner": "root", "group": "root", "mode": "0600"},
                    "when": [*APPLY, "not vfio_boot_rebuild_note.stat.exists"]},
            f"the marker is not created before a rebuild: {note!r}")
    require(forget == {"name": FORGET, "ansible.builtin.file": {"path": NOTE_PATH, "state": "absent"}, "when": APPLY},
            f"the marker is not removed after the rebuild: {forget!r}")
    require(not NOTE_PATH.endswith(".conf") and NOTE_PATH.startswith("/etc/mkinitcpio.conf.d/"),
            "mkinitcpio would read the note as a drop-in")
    loader = by_name[LOADER].get("ansible.builtin.lineinfile", {})
    require(loader.get("path") == LOADER_PATH and loader.get("line") == VFIO_DEFAULT,
            f"{LOADER!r} no longer makes the VFIO entry the default: {loader!r}")
    require(by_name[RETIRE].get("ansible.builtin.file") == {"path": INSTALLER_ENTRY, "state": "absent"},
            f"{RETIRE!r} no longer removes the installer's entry")
    return ["role: no handler, one `mkinitcpio -P` by its absolute path, decided and run before loader.conf"]


def main() -> int:
    hooks = installer_hooks()
    role_parts: list[tuple[str, Callable[[Fixture], list[str]]]] = [
        ("first run", first_run), ("cut run", cut_run), ("failed rebuild", failed_rebuild),
        ("failed rebuild that wrote its images", failed_after_writing), ("ages", ages),
        ("unsafe paths", unsafe_paths)]
    red: list[str] = []

    def part(name: str, body: Callable[[], list[str]]) -> list[str]:
        try:
            return body()
        except (Red, SystemExit) as exc:
            red.append(name)
            return [f"RED, {name}: {exc}"]

    def on_fixture(body: Callable[[Fixture], list[str]]) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="rebuild-contract-") as temporary:
            return body(Fixture(Path(temporary), hooks))

    lines = part("role", check_role) + part("tool", lambda: check_images(hooks))
    with ThreadPoolExecutor(max_workers=len(role_parts)) as pool:
        futures = [pool.submit(part, name, lambda body=body: on_fixture(body)) for name, body in role_parts]
        for future in futures:
            lines += future.result()
    print("\n".join(lines))
    if red:
        print(f"vfio_boot rebuild contract: RED in {', '.join(red)}", file=sys.stderr)
        return 1
    print("vfio_boot rebuild contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
