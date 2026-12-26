#!/usr/bin/env python3
"""A boot removes the overlays a power loss left in disposable/ (ADR 0018).

libvirt keeps the writes of a running disposable Machine in
`<name>.qcow2.TRANSIENT-<name>` and deletes that file when it sees the Machine
stop. After a power loss nobody deletes it, so image_store installs one
tmpfiles.d rule that does, at boot only.

  1. the rendered file holds exactly one rule, boot only, under hyperlab_root;
  2. its glob matches libvirt's temporary overlays and nothing else in the
     store: no lifecycle overlay, no other directory, nothing deeper;
  3. the store root is not a system directory, and the role validates it
     before it writes the rule;
  4. the rule is installed root:root 0644, checked by a dry run, and notifies
     no handler;
  5. no task, handler or playbook runs the removal for real: on a running host
     it would delete the overlay of a running Machine;
  6. the installed systemd-tmpfiles, only ever asked for a dry run, reads the
     rule the same way;
  7. ADR 0018 names the installed file and this contract.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/image_store"
ADR = ROOT / "docs/adr/0018-disposable-discards-on-stop.md"
TEMPLATE = "hyperlab-disposable-overlays.conf.j2"
SWEEP_VARIABLE = "image_store_disposable_sweep_path"
SWEEP_PATH = "/etc/tmpfiles.d/hyperlab-disposable-overlays.conf"
VALIDATE = "/usr/bin/systemd-tmpfiles --dry-run --boot --remove %s"
SECTIONS = ("block", "rescue", "always")
PLAY_SECTIONS = ("pre_tasks", "tasks", "post_tasks", "handlers")

sys.path.insert(0, str(ROOT / "tools"))
from guest_plan import NAME_RE  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def render(root: str) -> str:
    source = (ROLE / "templates" / TEMPLATE).read_text(encoding="utf-8")
    return jinja2.Template(source, undefined=jinja2.StrictUndefined,
                           keep_trailing_newline=True).render(hyperlab_root=root)


def rules(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def glob_matches(pattern: str, path: str) -> bool:
    """Match one path segment at a time, as glob(3) does: `*` never crosses `/`."""
    wanted, given = pattern.split("/"), path.split("/")
    return len(wanted) == len(given) and all(
        fnmatch.fnmatchcase(segment, glob) for segment, glob in zip(given, wanted))


def flatten(tasks: Any) -> list[dict[str, Any]]:
    """Every task, with each block replaced by its own keys and its children."""
    found: list[dict[str, Any]] = []
    for task in tasks or []:
        require(isinstance(task, dict), f"a task is not a mapping: {task!r}")
        found.append({key: value for key, value in task.items() if key not in SECTIONS})
        for section in SECTIONS:
            found.extend(flatten(task.get(section)))
    return found


def commands(value: Any) -> list[str]:
    """Every string in a task; a list of words, such as an argv, is one string."""
    if isinstance(value, dict):
        return [text for item in value.values() for text in commands(item)]
    if isinstance(value, list):
        if all(not isinstance(item, (dict, list)) for item in value):
            return [" ".join(str(item) for item in value)]
        return [text for item in value for text in commands(item)]
    return [str(value)]


def runs_the_sweep(task: dict[str, Any]) -> bool:
    """Does this task call systemd-tmpfiles on the rule without a dry run?"""
    # The name is prose: it neither runs anything nor excuses what does.
    texts = commands({key: value for key, value in task.items() if key != "name"})
    marks = ("--remove", "--boot", Path(SWEEP_PATH).name, SWEEP_VARIABLE)
    if not any(mark in text for text in texts for mark in marks):
        return False
    return any("systemd-tmpfiles" in text and "--dry-run" not in text for text in texts)


def check_rule(root: str) -> None:
    expected = "/disposable/*.qcow2.TRANSIENT-*"
    found = rules(render(root))
    require(found == [f"r! {root}{expected}"],
            f"contract 1: the rule for the declared store is {found}")
    second = rules(render("/srv/hl-sweep-test"))
    require(len(second) == 1 and second[0].startswith("r! /srv/hl-sweep-test/disposable/"),
            f"contract 1: the rule does not follow hyperlab_root: {second}")


def check_glob(root: str) -> None:
    longest = "a" + "b-1" * 10
    names = ("a1", "srv-fed-01", longest)
    require(len(longest) == 31 and all(NAME_RE.match(name) for name in names),
            "contract 2: the test names are not Machine names")
    for rule in rules(render(root)):
        pattern = rule.split(None, 1)[1]
        for name in names:
            overlay = f"{name}.qcow2.TRANSIENT-{name}"
            require(glob_matches(pattern, f"{root}/disposable/{overlay}"),
                    f"contract 2: {pattern} leaves disposable/{overlay}")
            require(not glob_matches(pattern, f"{root}/disposable/{name}.qcow2"),
                    f"contract 2: {pattern} removes the lifecycle overlay disposable/{name}.qcow2")
            for other in (*(f"{directory}/{overlay}" for directory in
                            ("permanent", "cloud-init", "nvram", "bases", "state")),
                          f"disposable/x/{overlay}"):
                require(not glob_matches(pattern, f"{root}/{other}"),
                        f"contract 2: {pattern} removes {other}")


def sweep_tasks() -> tuple[list[dict[str, Any]], int]:
    """The role's tasks in order, and the place of the one that installs the rule."""
    tasks = flatten(load(ROLE / "tasks/main.yml"))
    installs = [index for index, task in enumerate(tasks)
                if (task.get("ansible.builtin.template") or {}).get("src") == TEMPLATE]
    require(len(installs) == 1, f"contract 4: {len(installs)} tasks install {TEMPLATE}")
    return tasks, installs[0]


def check_root(storage: dict[str, Any]) -> None:
    root = storage["hyperlab_root"]
    require(root not in storage["hyperlab_forbidden_roots"],
            f"contract 3: the store root {root} is a system directory")
    tasks, install = sweep_tasks()
    validations = [index for index, task in enumerate(tasks)
                   if task.get("ansible.builtin.include_tasks") == "validate.yml"]
    require(len(validations) == 1 and validations[0] < install,
            "contract 3: the rule is written before validate.yml has checked the store root")


def check_task() -> None:
    tasks, install = sweep_tasks()
    task = tasks[install]
    require(task["ansible.builtin.template"] == {
        "src": TEMPLATE,
        "dest": "{{ %s }}" % SWEEP_VARIABLE,
        "owner": "root",
        "group": "root",
        "mode": "0644",
        "validate": VALIDATE,
    }, f"contract 4: the rule is installed with {task['ansible.builtin.template']}")
    require("notify" not in task, "contract 4: installing the rule notifies a handler")
    default = load(ROLE / "defaults/main.yml").get(SWEEP_VARIABLE)
    require(default == SWEEP_PATH, f"contract 4: the rule is installed at {default}")


def check_no_live_sweep() -> int:
    sweep = {"name": "Sweep now, with --dry-run in the name only"}
    argv = ["/usr/bin/systemd-tmpfiles", "--boot", "--remove", "{{ %s }}" % SWEEP_VARIABLE]
    for refused in (
        {**sweep, "ansible.builtin.command": {"argv": argv}},
        {**sweep, "ansible.builtin.command": " ".join(argv)},
        {**sweep, "ansible.builtin.command": "systemd-tmpfiles {{ how }}", "vars": {"how": "--remove"}},
    ):
        require(any(runs_the_sweep(task) for task in flatten([{"block": [refused]}])),
                f"contract 5: the scan accepts {refused}")
    dry = {**sweep, "ansible.builtin.command": {"argv": [argv[0], "--dry-run", *argv[1:]]}}
    require(not runs_the_sweep(dry), "contract 5: the scan refuses a dry run")

    scanned: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted([*ROOT.glob("roles/*/tasks/*.yml"), *ROOT.glob("roles/*/handlers/*.yml")]):
        scanned.extend((path, task) for task in flatten(load(path)))
    for path in sorted(ROOT.glob("playbooks/*.yml")):
        for play in load(path) or []:
            for section in PLAY_SECTIONS:
                scanned.extend((path, task) for task in flatten(play.get(section)))
    require(any("systemd-tmpfiles" in text and "--create" in text
                for _, task in scanned for text in commands(task)),
            "contract 5: the scan does not reach the looking_glass --create task")
    for path, task in scanned:
        require(not runs_the_sweep(task),
                f"contract 5: {path.relative_to(ROOT)}: {task.get('name')!r} runs the removal "
                "on a running host")
    return len(scanned)


def check_real_binary() -> str:
    binary = shutil.which("systemd-tmpfiles")
    environment = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"}

    def call(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(binary), *arguments], env=environment, text=True, check=False,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)

    if binary is None or "--dry-run" not in call("--help").stdout:
        return "SKIP: systemd-tmpfiles without --dry-run"
    with tempfile.TemporaryDirectory(prefix="hl-sweep-") as directory:
        store = Path(directory).resolve() / "store"
        leftover = store / "disposable/a1.qcow2.TRANSIENT-a1"
        files = (store / "disposable/a1.qcow2", leftover, store / "permanent/b1.qcow2.TRANSIENT-b1")
        for path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("kept\n", encoding="utf-8")
        config = Path(directory).resolve() / "sweep.conf"
        config.write_text(render(str(store)), encoding="utf-8")
        for boot, expected in ((("--boot",), [str(leftover)]), ((), [])):
            result = call("--dry-run", *boot, "--remove", str(config))
            require(result.returncode == 0,
                    f"contract 6: systemd-tmpfiles refuses the rule: {result.stdout.strip()}")
            found = re.findall(r'^Would remove "(.*)"\.?$', result.stdout, flags=re.MULTILINE)
            require(found == expected and result.stdout.count("Would remove") == len(expected),
                    f"contract 6: with {boot or 'no --boot'} it would remove: {result.stdout.strip()}")
        require(all(path.read_text(encoding="utf-8") == "kept\n" for path in files),
                "contract 6: the dry run changed the store")
    return "systemd-tmpfiles agrees"


def check_adr() -> None:
    text = ADR.read_text(encoding="utf-8")
    for name in (SWEEP_PATH, f"tests/{Path(__file__).name}"):
        require(name in text, f"contract 7: ADR 0018 does not name {name}")


def main() -> int:
    storage = load(ROOT / "group_vars/all/storage.yml")
    root = storage["hyperlab_root"]
    results: dict[str, Any] = {}
    failures: list[str] = []
    # Every part runs, so one broken rule shows each check that sees it.
    for name, part in (
        ("rule", lambda: check_rule(root)),
        ("glob", lambda: check_glob(root)),
        ("root", lambda: check_root(storage)),
        ("task", check_task),
        ("scan", check_no_live_sweep),
        ("binary", check_real_binary),
        ("adr", check_adr),
    ):
        try:
            results[name] = part()
        except (AssertionError, OSError, jinja2.TemplateError) as error:
            failures.append(str(error))
    if failures:
        print("DISPOSABLE OVERLAY SWEEP CONTRACT FAILED", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print(f"disposable overlay sweep contract: OK ({results['scan']} tasks scanned; {results['binary']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
