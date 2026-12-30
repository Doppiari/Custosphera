#!/usr/bin/env python3
"""The shell-code prediction answers as ansible.builtin.copy does, in one module start.

Real Ansible runs the role's module beside the real copy in check mode, on the
same fixture trees, with the current user in place of root.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import grp
import json
import os
from pathlib import Path
import pwd
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any, Callable
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/host_desktop_common"
LIBRARY = ROLE / "library"
MODULE = LIBRARY / "shell_code_plan.py"
PLAN_NOTICE = "Predict whether this apply changes the running shell's code"
USER = pwd.getpwuid(os.geteuid()).pw_name
GROUP = grp.getgrgid(os.getegid()).gr_name
OTHER_USER = next(entry.pw_name for entry in pwd.getpwall() if entry.pw_uid != os.geteuid())
OTHER_GROUP = next(entry.gr_name for entry in grp.getgrall() if entry.gr_gid != os.getegid())
# Ansible processes at once: the copies start hundreds of modules.
WORKERS = 3
FAILURE = "Cannot compare the shell code with the installed files: "


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def play(directory: Path, tasks: list[dict[str, Any]], *options: str,
         interpreter: str = sys.executable, pipelining: str = "1") -> dict[str, dict[str, Any]]:
    """Run the tasks with real Ansible; the result of each one by name."""
    playbook = directory / "play.yml"
    playbook.write_text(yaml.safe_dump([{"name": "Compare", "hosts": "localhost", "gather_facts": False,
                                         "become": False, "tasks": tasks}]))
    environment = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(directory / "local"),
                       ANSIBLE_REMOTE_TEMP=str(directory / "remote"), ANSIBLE_NOCOLOR="1",
                       ANSIBLE_PIPELINING=pipelining,
                       ANSIBLE_LIBRARY=str(LIBRARY), ANSIBLE_STDOUT_CALLBACK="ansible.posix.json")
    result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", "-e",
                             json.dumps({"ansible_python_interpreter": interpreter}), *options, str(playbook)],
                            env=environment, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            check=False, timeout=600)
    require(result.returncode == 0, "the fixture play failed: " + result.stdout + result.stderr)
    answers = {task["task"]["name"]: task["hosts"]["localhost"]
               for part in json.loads(result.stdout)["plays"] for task in part["tasks"]}
    require(set(answers) == {task["name"] for task in tasks}, "a fixture task did not run")
    return answers


def plays(directory: Path, groups: list[list[dict[str, Any]]], *options: str) -> dict[str, dict[str, Any]]:
    """Run independent groups of tasks in a few Ansible processes side by side."""
    shares = [[task for group in groups[start::WORKERS] for task in group] for start in range(WORKERS)]
    places = [directory / f"play{number}" for number in range(WORKERS)]
    for place in places:
        place.mkdir(exist_ok=True)
    with ThreadPoolExecutor(WORKERS) as pool:
        answers: dict[str, dict[str, Any]] = {}
        for share in pool.map(lambda place, tasks: play(place, tasks, *options), places, shares):
            answers.update(share)
    return answers


def snapshot(root: Path) -> dict[str, tuple[Any, ...]]:
    """Content, type, mode, owner and times of a whole tree.

    The access time is left out: reading a file may move it, and is no write.
    """
    answer = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        content: Any = None
        if stat.S_ISLNK(info.st_mode):
            content = os.readlink(path)
        elif stat.S_ISREG(info.st_mode) and os.access(path, os.R_OK):
            content = path.read_bytes()
        answer[str(path.relative_to(root))] = (content, info.st_mode, info.st_uid, info.st_gid, info.st_ino,
                                               info.st_mtime_ns, info.st_ctime_ns)
    return answer


def build(case: Path) -> tuple[Path, Path]:
    """A source tree, a source file and both installed as the copy leaves them."""
    source, target = case / "source", case / "target"
    for name, content in (("tree/shell.qml", "entry"), ("tree/shaders/sphere.qsb", "\0binary\xff"),
                          ("tree/maps/deep/map.js", "map"), ("bridge.sh", "bridge")):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (source / "tree/empty").mkdir()
    shutil.copytree(source, target)
    for path in [target, *target.rglob("*")]:
        path.chmod(0o755 if path.is_dir() or path.name == "bridge.sh" else 0o644)
    return source, target


def entries(source: Path, target: Path) -> list[dict[str, str]]:
    return [{"src": f"{source}/tree/", "dest": f"{target}/tree/", "mode": "0644", "directory_mode": "0755"},
            {"src": f"{source}/bridge.sh", "dest": f"{target}/bridge.sh", "mode": "0755"}]


def prediction(name: str, listed: list[dict[str, str]], owner: str = USER, group: str = GROUP) -> dict[str, Any]:
    return {"name": name, "shell_code_plan": {"owner": owner, "group": group, "entries": listed}}


def relink(path: Path, destination: Path) -> None:
    path.unlink()
    path.symlink_to(destination)


def swap(path: Path, make: Callable[[Path], Any]) -> None:
    path.unlink()
    make(path)


# What is done to the source and the installed tree, then the entries that
# differ: "tree" (the directory), "bridge" (the single file).
CASES: dict[str, tuple[Callable[[Path, Path], Any], set[str]]] = {
    "nothing different": (lambda s, t: None, set()),
    "one byte changed": (lambda s, t: (t / "tree/maps/deep/map.js").write_text("mbp"), {"tree"}),
    "one byte added": (lambda s, t: (s / "tree/shell.qml").write_text("entry\n"), {"tree"}),
    "one mode changed": (lambda s, t: (t / "tree/shaders/sphere.qsb").chmod(0o664), {"tree"}),
    "one set-user bit": (lambda s, t: (t / "tree/shell.qml").chmod(0o4644), {"tree"}),
    "one file missing": (lambda s, t: (t / "tree/shaders/sphere.qsb").unlink(), {"tree"}),
    "the subdirectory missing": (lambda s, t: shutil.rmtree(t / "tree/shaders"), {"tree"}),
    "everything missing": (lambda s, t: shutil.rmtree(t / "tree"), {"tree"}),
    "the empty directory missing": (lambda s, t: (t / "tree/empty").rmdir(), {"tree"}),
    # The copy sets directory_mode only on a directory it creates and on one
    # with no file below it.
    "an empty directory with another mode": (lambda s, t: (t / "tree/empty").chmod(0o700), {"tree"}),
    "a directory of files with another mode": (lambda s, t: (t / "tree/shaders").chmod(0o700), set()),
    "a directory with a file two levels below and another mode": (
        lambda s, t: (t / "tree/maps").chmod(0o700), set()),
    "extra files": (lambda s, t: ((t / "tree/extra.qml").write_text("extra"),
                                  (t / "tree/more").mkdir()), set()),
    "a link to the same bytes": (lambda s, t: relink(t / "tree/shell.qml", s / "tree/shell.qml"), {"tree"}),
    "a broken link": (lambda s, t: relink(t / "tree/shell.qml", t / "nothing"), {"tree"}),
    "a pipe": (lambda s, t: swap(t / "tree/shell.qml", os.mkfifo), {"tree"}),
    "the single file changed": (lambda s, t: (t / "bridge.sh").write_text("brigde"), {"bridge"}),
    "the single file with another mode": (lambda s, t: (t / "bridge.sh").chmod(0o644), {"bridge"}),
    "the single file missing": (lambda s, t: (t / "bridge.sh").unlink(), {"bridge"}),
    "the single file is a link": (lambda s, t: relink(t / "bridge.sh", s / "bridge.sh"), {"bridge"}),
    "both changed": (lambda s, t: ((t / "bridge.sh").write_text("x"), (t / "tree/shell.qml").write_text("x")),
                     {"tree", "bridge"}),
}
OWNERS = {"another owner": (OTHER_USER, GROUP), "another group": (USER, OTHER_GROUP)}


def copy_answer_contract(directory: Path) -> None:
    """Contracts 1 and 2: the answer of the real copy, and not one write."""
    plans, copies, trees, expected = [], [], {}, {}
    for number, name in enumerate([*CASES, *OWNERS]):
        case = directory / f"case{number}"
        source, target = build(case)
        change, differing = CASES.get(name, (lambda s, t: None, {"tree", "bridge"}))
        change(source, target)
        owner, group = OWNERS.get(name, (USER, GROUP))
        listed = entries(source, target)
        plans.append([prediction(f"plan: {name}", listed, owner, group)])
        # A case that changes only the single file copies only that one: the
        # untouched directory is the one of "nothing different".
        copies.append([{"name": f"copy {key}: {name}", "check_mode": True,
                        "ansible.builtin.copy": {**entry, "owner": owner, "group": group}}
                       for key, entry in zip(("tree", "bridge"), listed, strict=True)
                       if key in differing or name == "nothing different" or (key == "tree" and not differing)])
        trees[name], expected[name] = case, differing
    before = {name: snapshot(case) for name, case in trees.items()}
    copied = plays(directory, copies)
    for name, case in trees.items():
        answer = {key for key in ("tree", "bridge") if copied.get(f"copy {key}: {name}", {}).get("changed")}
        require(answer == expected[name], f"{name}: the copy itself answers {sorted(answer)}")
        require(snapshot(case) == before[name], f"{name}: the copy in check mode wrote in the fixture tree")
    # A module that writes only outside check mode would show in the second
    # run, one that is skipped in check mode in the first.
    for options in (("--check",), ()):
        answers = plays(directory, plans, *options)
        for name, case in trees.items():
            require(snapshot(case) == before[name], f"{name}: the comparison wrote in the fixture tree")
            answer = answers[f"plan: {name}"]
            wanted = [entry["dest"] for key, entry in zip(
                ("tree", "bridge"), entries(case / "source", case / "target"), strict=True)
                if key in expected[name]]
            require(answer.get("differs") == wanted and answer["changed"] is bool(wanted),
                    f"{name}: the answer differs from the copy's {sorted(expected[name])}: {json.dumps(answer)}")


def failure_contract(directory: Path) -> None:
    """Contract 3: what cannot be compared fails, whoever runs this."""
    def tree(change: Callable[[Path, Path], Any]) -> Callable[[Path, Path], list[dict[str, str]]]:
        def listed(source: Path, target: Path) -> list[dict[str, str]]:
            change(source, target)
            return entries(source, target)
        return listed

    def edited(**changes: str) -> Callable[[Path, Path], list[dict[str, str]]]:
        return lambda source, target: [{**entries(source, target)[0], **changes}]

    cases: dict[str, Callable[[Path, Path], list[dict[str, str]]]] = {
        "a missing source file": tree(lambda s, t: (s / "bridge.sh").unlink()),
        "a missing source directory": tree(lambda s, t: shutil.rmtree(s / "tree")),
        "a source link": tree(lambda s, t: relink(s / "tree/shell.qml", s / "bridge.sh")),
        "a source pipe": tree(lambda s, t: swap(s / "bridge.sh", os.mkfifo)),
        "a source directory without files": tree(lambda s, t: (shutil.rmtree(s / "tree"), (s / "tree").mkdir())),
        "a destination below a file": tree(lambda s, t: (shutil.rmtree(t / "tree/shaders"),
                                                         (t / "tree/shaders").write_text("file"))),
        "an empty list": lambda s, t: [],
        "a repeated destination": lambda s, t: [entries(s, t)[1], entries(s, t)[1]],
        "a mode in words": edited(mode="u=rw"),
        "a relative source": edited(src="tree/"),
        "a directory without its final slash": lambda s, t: [
            {**entries(s, t)[0], "dest": f"{t}/tree"}],
    }
    if os.geteuid() != 0:  # Root reads these; the in-process cases below hold for it too.
        cases["an unreadable source"] = tree(lambda s, t: (s / "tree/shell.qml").chmod(0))
        cases["an unreadable source directory"] = tree(lambda s, t: (s / "tree/maps").chmod(0))
        cases["an unreadable destination"] = tree(lambda s, t: (t / "tree/shell.qml").chmod(0))
        cases["an unreadable destination directory"] = tree(lambda s, t: (t / "tree/shaders").chmod(0))
    tasks, trees = [], []
    try:
        for number, (name, listed) in enumerate(cases.items()):
            case = directory / f"failure{number}"
            trees.append(case)
            tasks.append(dict(prediction(name, listed(*build(case))), ignore_errors=True))
        for name, answer in plays(directory, [[task] for task in tasks]).items():
            require(answer.get("failed") is True and "differs" not in answer
                    and answer["msg"].startswith(FAILURE), f"{name}: not a refusal: {json.dumps(answer)}")
    finally:
        for case in trees:  # The temporary directory must be removable.
            for path in (case / "source/tree/maps", case / "target/tree/shaders"):
                if path.is_dir():
                    path.chmod(0o755)

    # An error of the system on each path in turn, also for root, with
    # everything else equal and with an earlier difference already found.
    source, target = build(directory / "errors")
    module = runpy.run_path(str(MODULE))
    differing, owner = module["differing"], (os.geteuid(), os.getegid())
    listed = entries(source, target)
    require(differing(listed, owner) == [], "the error fixture is not equal")
    real = {name: getattr(os, name) for name in ("open", "lstat", "scandir")}
    paths = [*source.rglob("*"), *target.rglob("*")]
    for changed in (False, True):
        if changed:
            (target / "tree/maps/deep/map.js").write_text("changed")
        for path in paths:
            calls = ("open",) if path.is_file() else ("scandir",) if source in path.parents else ("lstat",)
            for call in calls:
                def failing(name: Any, *args: Any, call: str = call, path: Path = path, **options: Any) -> Any:
                    if str(name) == str(path):
                        raise PermissionError(13, "injected", str(path))
                    return real[call](name, *args, **options)

                with patch.object(os, call, failing):
                    try:
                        answer = differing(listed, owner)
                    except PermissionError:
                        continue
                raise AssertionError(f"a read error of {call} on {path.relative_to(directory)} "
                                     f"was answered {answer}")


def redirected_directory_contract(directory: Path) -> None:
    """Stricter than the copy, which writes through it: the refresh refuses such a tree."""
    source, target = build(directory / "redirected")
    (target / "tree/shaders").rename(target / "elsewhere")
    (target / "tree/shaders").symlink_to(target / "elsewhere")
    answer = play(directory, [prediction("redirected", entries(source, target))])["redirected"]
    require(answer["differs"] == [f"{target}/tree/"], "a redirected directory passed: " + json.dumps(answer))


def directory_for_file_contract(directory: Path) -> None:
    """Stricter than the copy, which installs inside it once and is then content."""
    source, target = build(directory / "swapped")
    for path in (target / "tree/shell.qml", target / "bridge.sh"):
        swap(path, Path.mkdir)
    listed = entries(source, target)
    copies = [{"name": f"{turn} copy {number}", "ansible.builtin.copy": entry}
              for turn in ("first", "second") for number, entry in enumerate(listed)]
    answers = play(directory, [*copies, prediction("swapped", listed)])
    require([answers[task["name"]]["changed"] for task in copies] == [True, True, False, False],
            "the copy now answers otherwise for a directory in place of a file: " + json.dumps(answers))
    require(answers["swapped"].get("differs") == [entry["dest"] for entry in listed],
            "a directory in place of a file passed: " + json.dumps(answers["swapped"]))


def removal_contract(directory: Path) -> None:
    """What the apply takes away: named only when it is a file, never touched here."""
    kinds: dict[str, Callable[[Path], Any]] = {
        "file": lambda path: path.write_text("old"),
        "directory": lambda path: (path.mkdir(), (path / "sentinel").write_text("kept")),
        "link": lambda path: path.symlink_to(path.parent / "shell.qml"),
        "broken link": lambda path: path.symlink_to(path.parent / "nothing"),
        "pipe": os.mkfifo,
    }
    tasks, wanted, trees = [], {}, {}

    def case(name: str, make: Callable[[Path], Any], answer: Any) -> None:
        source, target = build(directory / f"removal{len(trees)}")
        make(target)
        task = prediction(name, entries(source, target))
        # The first name is never there; the last is a file in every case.
        paths = [f"{target}/tree/{item}" for item in ("Absent.qml", "Old.qml", "Older.qml")]
        task["shell_code_plan"]["removed"] = paths
        tasks.append(dict(task, ignore_errors=True))
        wanted[name] = None if answer is None else [paths[index] for index in answer]
        trees[name] = directory / f"removal{len(trees)}"

    case("nothing there", lambda target: None, ())
    for kind, make in kinds.items():
        def both(target: Path, make: Callable[[Path], Any] = make) -> None:
            make(target / "tree/Old.qml")
            (target / "tree/Older.qml").write_text("old")
        case(kind, both, (1, 2) if kind == "file" else None)

    def redirect(target: Path) -> None:
        (target / "tree").rename(target / "elsewhere")
        (target / "tree").symlink_to(target / "elsewhere")
        (target / "elsewhere/Old.qml").write_text("old")
    case("redirected directory", redirect, None)

    def redirect_above(target: Path, old: bool = True) -> None:
        if old:
            (target / "tree/Old.qml").write_text("old")
        target.rename(target.parent / "elsewhere")
        target.symlink_to(target.parent / "elsewhere")
    case("redirected ancestor", redirect_above, None)
    case("redirected ancestor and nothing to remove", lambda target: redirect_above(target, old=False), None)
    case("missing directory", lambda target: shutil.rmtree(target / "tree"), ())
    # A path through ".." can pass a link that its shortened form does not show.
    for name, listed in (("relative", ["tree/Old.qml"]), ("repeated", ["{}/tree/Old.qml"] * 2),
                         ("indirect", ["{}/tree/shaders/../Old.qml"]), ("installed", ["{}/bridge.sh"])):
        source, target = build(directory / name)
        task = prediction(name, entries(source, target))
        task["shell_code_plan"]["removed"] = [path.format(target) for path in listed]
        tasks.append(dict(task, ignore_errors=True))
        wanted[name], trees[name] = None, directory / name

    before = {name: snapshot(tree) for name, tree in trees.items()}
    for options in (("--check",), ()):
        answers = plays(directory, [[task] for task in tasks], *options)
        for name, paths in wanted.items():
            answer = answers[name]
            require(snapshot(trees[name]) == before[name], f"{name}: the prediction of a removal wrote")
            if paths is None:
                require(answer.get("failed") is True and "removes" not in answer
                        and answer["msg"].startswith(FAILURE), f"{name}: not a refusal: {json.dumps(answer)}")
                continue
            require(answer.get("removes") == paths, f"{name}: another removal: {json.dumps(answer)}")
            missing = name == "missing directory"
            require(bool(answer["differs"]) is missing and answer["changed"] is (missing or bool(paths)),
                    f"{name}: a removal alone must be a change: {json.dumps(answer)}")


def module_start_contract(directory: Path) -> None:
    """Contract 6: the role's own task and list start one module.

    Ansible starts every module with the configured interpreter: a wrapper
    writes one line for each start, then becomes the real interpreter.
    Without pipelining that line holds the name of the module.
    """
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    plan = next(task for task in tasks if task.get("name") == PLAN_NOTICE)
    installed, log, wrapper = directory / "installed", directory / "starts", directory / "python"
    text = json.dumps(plan)
    for old, new in (("{{ playbook_dir }}", str(ROOT / "playbooks")), ("{{ role_path }}", str(ROLE)),
                     ("{{ host_desktop_common_shell_stage.config_root }}", f"{installed}/shell"),
                     ("/usr/local/bin/", f"{installed}/bin/")):
        text = text.replace(old, new)
    require("{{" not in text, "the prediction has a variable this fixture does not know: " + text)
    plan = json.loads(text)
    plan["shell_code_plan"].update(owner=USER, group=GROUP)
    listed = plan["shell_code_plan"]["entries"]
    require(sum(len(files) for entry in listed if entry["src"].endswith("/")
                for _, _, files in os.walk(entry["src"])) > 50, "the real list has no large directory")
    wrapper.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >>'{log}'\nexec '{sys.executable}' \"$@\"\n")
    wrapper.chmod(0o755)

    def starts(task: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        log.write_text("")
        answer = play(directory, [task], interpreter=str(wrapper), pipelining="0")[task["name"]]
        return log.read_text().splitlines(), answer

    lines, answer = starts(plan)
    require(len(lines) == 1 and "shell_code_plan" in lines[0],
            f"the prediction started {len(lines)} modules instead of one: {lines[:4]}")
    require(answer["differs"] == [entry["dest"] for entry in listed],
            "a fresh install does not differ in every entry: " + json.dumps(answer))
    # The same counter sees each file of a copy, so it can count.
    source, target = build(directory / "counted")
    lines, _ = starts({"name": "Copy", "check_mode": True, "ansible.builtin.copy": entries(source, target)[0]})
    require(len(lines) > 3, f"the counter missed the module starts of a copy: {lines}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="shell-code-plan-") as temporary:
        directory = Path(temporary).resolve()  # A linked temporary directory is no part of a case.
        for contract in (copy_answer_contract, failure_contract, redirected_directory_contract,
                         directory_for_file_contract, removal_contract, module_start_contract):
            (directory / contract.__name__).mkdir()
            contract(directory / contract.__name__)
    print("Shell code plan contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
