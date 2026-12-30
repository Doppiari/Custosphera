#!/usr/bin/env python3
"""Changed desktop code refreshes resident presentation, never a session."""
from __future__ import annotations

import ast
from contextlib import ExitStack, contextmanager
import configparser
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator
from unittest.mock import Mock, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "roles/host_desktop_common"
SWAY = ROOT / "roles/host_desktop_sway"
HYPRLAND = ROOT / "roles/host_desktop_hyprland"
SCRIPT = COMMON / "handlers/refresh.py"
SHELL_NOTICE = "Refresh the running HyperLab shell"
PLAN_NOTICE = "Predict whether this apply changes the running shell's code"
COPY_NOTICE = "Install the non-active shared HyperLab Quickshell source"
REMOVAL_NOTICE = "Remove the shell files of the removed Sfere page"
PREFLIGHT_NOTICE = "Refuse a shell code change while the shell has busy children"
CONFIG_ROOT = "{{ host_desktop_common_shell_stage.config_root }}"
FEATURES = CONFIG_ROOT + "/features.json"
BRIDGES = "/usr/local/bin/"
GTK_NOTICE = "Retire the resident HyperLab Control Center"
UNIT = "hyperlab-quickshell.service"
APP_ID = "io.github.importriri.HyperlabControlCenter"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def changed_when(result: str) -> str:
    # A failed or refused refresh prints no answer. Its exit status, not a
    # parse error of the empty output, must be the reported failure.
    return f"{result}.rc == 0 and ({result}.stdout | from_json).changed"


def read_tasks(role: Path) -> list[dict[str, Any]]:
    return yaml.safe_load((role / "tasks/main.yml").read_text())


def deployment_contract() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    common, sway, hyprland = (read_tasks(role) for role in (COMMON, SWAY, HYPRLAND))
    reconcilers = []
    for role, tasks, notice, surface in (
            (COMMON, common, SHELL_NOTICE, "quickshell"),
            (SWAY, sway, GTK_NOTICE, "control-center")):
        matches = [task for task in tasks if task["name"] == notice]
        require(len(matches) == 1, "each deployment needs an unconditional resident-state reconciliation")
        task = matches[0]
        require(task.get("become") is True and task.get("become_user") == "{{ admin_user }}",
                "refresh must run as the configured desktop user")
        require(task.get("when") == "not ansible_check_mode",
                "reconciliation must retry unchanged copies and skip check mode")
        result = task.get("register")
        require(isinstance(result, str)
                and task.get("changed_when") == changed_when(result),
                "only an actual refresh may report changed")
        argv = shlex.split(task["ansible.builtin.script"]["cmd"].replace("{{ role_path }}", str(role)))
        require(len(argv) == 2 and Path(argv[0]).resolve() == SCRIPT and argv[1] == surface,
                "reconciliation must use the reviewed refresh script and surface")
        require(task["ansible.builtin.script"].get("executable") == "/usr/bin/python",
                "refresh interpreter changed")
        require(not any(key in task for key in ("ignore_errors", "failed_when", "check_mode")),
                "refresh errors or check mode suppressed")
        reconcilers.append(task)
    shell = []
    for task in common:
        for module in ("copy", "template", "file"):
            action = task.get("ansible.builtin." + module, {})
            dest = action.get("dest", action.get("path", ""))
            if not dest.startswith("{{ host_desktop_common_shell_stage.config_root }}"):
                continue
            # ShellState.qml's FileView watches this one runtime-data file live.
            if dest == "{{ host_desktop_common_shell_stage.config_root }}/features.json":
                continue
            require(common.index(task) < common.index(reconcilers[0]),
                    "shell config write has no subsequent resident-state reconciliation")
            require(set(task.get("tags", [])) <= set(reconcilers[0].get("tags", [])),
                    "a tagged apply can install shell code without reconciliation")
            shell.append(task)
    copies = [task for task in shell if task.get("ansible.builtin.copy", {}).get("src")
              == "quickshell/hyperlab/"]
    require(len(copies) == 1, "shared shell copy must be unique")
    helpers = next(task for task in sway if task["name"] == "Deploy the cockpit helpers")
    require(sum(item["src"] == "privatestack-hyperlab-domains.py"
                for item in helpers["loop"]) == 1, "recovery code needs one helper-loop copy")
    require(sway.index(helpers) < sway.index(reconcilers[1]), "GTK reconciliation precedes installation")
    require(set(helpers.get("tags", [])) <= set(reconcilers[1].get("tags", [])),
            "a tagged apply can install recovery code without reconciliation")
    # The Hyprland component stages only; v1 reconciles again after it.
    unit_copies = [task for task in hyprland if task.get("ansible.builtin.copy", {}).get("dest")
                   == "/etc/systemd/user/" + UNIT]
    require(len(unit_copies) == 1, "the shell unit needs one installed copy")
    require(Path(unit_copies[0]["ansible.builtin.copy"]["dest"]) == load_refresh().UNIT_PATH,
            "installed freshness does not compare the deployed unit")
    unit = configparser.ConfigParser(interpolation=None)
    unit.read(HYPRLAND / "files" / UNIT)
    require(unit["Service"]["Environment"] == "QS_DISABLE_FILE_WATCHER=1",
            "partial deployment can trigger a file-watcher reload")
    plays = yaml.safe_load((ROOT / "playbooks/v1-host.yml").read_text())
    final = [play for play in plays if "tasks" in play]
    require(len(final) == 1 and len(final[0]["tasks"]) == 1,
            "final reconciliation play must contain only the reviewed task")
    imports = [play.get("import_playbook") for play in plays]
    require(imports.index("host-desktop-hyprland.yml") < plays.index(final[0])
            < imports.index("host-sleep-guard.yml"), "unit deployment is not followed by reconciliation")
    task = final[0]["tasks"][0]
    expected = dict(reconcilers[0], register="host_desktop_common_final_resident_refresh",
                    changed_when=changed_when("host_desktop_common_final_resident_refresh"))
    expected["ansible.builtin.script"] = {
        "cmd": "{{ playbook_dir }}/../roles/host_desktop_common/handlers/refresh.py quickshell",
        "executable": "/usr/bin/python"}
    require(task == expected, "final shell reconciliation differs from the reviewed deployment task")
    require(unit["Service"]["Restart"] == "on-failure", "pinned replacement needs the existing restart policy")
    module = load_refresh()
    observer_paths = {command[0] for command in module.RESIDENT_OBSERVERS}
    deployed = set()
    observer_copies = []
    pipeline = [*common, *sway, *hyprland, task]
    for role_tasks in (common, sway, hyprland):
        for copy in role_tasks:
            action = copy.get("ansible.builtin.copy", {})
            for item in copy.get("loop", [{}]):
                if not isinstance(item, dict):
                    continue
                dest = action.get("dest", "").replace("{{ item.dest }}", item.get("dest", ""))
                if dest not in observer_paths and dest != str(module.CHECKOUT_POINTER):
                    continue
                boundary = reconcilers[0] if role_tasks is common else task
                require(pipeline.index(copy) < pipeline.index(boundary),
                        "observer copy has no subsequent resident-state reconciliation: " + dest)
                require(set(copy.get("tags", [])) <= set(boundary.get("tags", [])),
                        "tagged observer copy has no reconciliation: " + dest)
                if dest in observer_paths:
                    deployed.add(dest)
                    if copy is not helpers:
                        observer_copies.append(copy)
    require(deployed == observer_paths, "observer executable lacks a deployment copy")
    with tempfile.TemporaryDirectory(prefix="observer-generation-") as temporary:
        observer_generation_contract(module, Path(temporary))
    plan, check = preflight_contract_tasks(common, sway, hyprland)
    require(common.index(check) < common.index(reconcilers[0]), "the preflight follows the refresh")
    return [copies[0], helpers, unit_copies[0], *observer_copies], [*reconcilers, task]


def shell_code_copies(common: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every copy that changes code the running shell loads or executes."""
    copies = []
    for task in common:
        action = task.get("ansible.builtin.copy")
        if action is None:
            continue
        dest = action.get("dest", "")
        if dest == FEATURES:
            continue  # Runtime data with its own live observer.
        if dest.startswith(CONFIG_ROOT) or dest.startswith(BRIDGES):
            copies.append(task)
    return copies


def resolved_source(role: Path, source: str) -> str:
    for prefix, base in (("{{ playbook_dir }}/..", ROOT), ("{{ role_path }}/..", role.parent),
                         ("{{ role_path }}/files", role / "files")):
        if source.startswith(prefix):
            return str(Path(str(base) + source[len(prefix):]).resolve())
    return str((role / "files" / source).resolve())


def copy_entries(role: Path, task: dict[str, Any]) -> list[tuple[str, str, Any, Any]]:
    """(source file, destination, mode, directory mode) for every item a copy installs."""
    action = task["ansible.builtin.copy"]
    entries = []
    loop = task.get("loop", [{}])
    # A templated loop or plain items leave "{{ item }}" unresolved.
    items = loop if isinstance(loop, list) and all(isinstance(item, dict) for item in loop) else [{}]
    for item in items:
        def expand(value: Any, item: dict[str, Any] = item) -> Any:
            if not isinstance(value, str):
                return value
            value = value.replace("{{ item.directory_mode | default(omit) }}", item.get("directory_mode", ""))
            for key, replacement in item.items():
                value = value.replace("{{ item." + key + " }}", str(replacement))
            return value

        # A content copy has no source file the prediction could compare.
        source = resolved_source(role, expand(action["src"])) if "src" in action else ""
        entries.append((source, expand(action["dest"]),
                        expand(action["mode"]), expand(action.get("directory_mode")) or None))
    return entries


def plan_entries(plan: dict[str, Any]) -> list[tuple[str, str, Any, Any]]:
    """The same four values for every entry of the prediction."""
    entries = []
    for entry in plan["shell_code_plan"]["entries"]:
        require({"src", "dest", "mode"} <= set(entry) <= {"src", "dest", "mode", "directory_mode"},
                "a predicted entry has other fields: " + json.dumps(entry))
        entries.append((resolved_source(COMMON, entry["src"]), entry["dest"], entry["mode"],
                        entry.get("directory_mode")))
    return entries


def foreign_shell_code_entries(common: list[dict[str, Any]], sway: list[dict[str, Any]],
                               hyprland: list[dict[str, Any]]) -> set[tuple[str, str, Any, Any]]:
    """Copies other roles make of executables the running shell runs.

    These are the refresh script's resident observers and the bridges the
    common role installs; another role installing one of them changes the
    shell's code just the same.
    """
    executables = {command[0] for command in load_refresh().RESIDENT_OBSERVERS}
    executables |= {entry[1] for task in shell_code_copies(common) for entry in copy_entries(COMMON, task)
                    if entry[1].startswith(BRIDGES)}
    entries = set()
    for role, tasks in ((SWAY, sway), (HYPRLAND, hyprland)):
        for task in tasks:
            if "ansible.builtin.copy" not in task:
                continue
            for entry in copy_entries(role, task):
                require(not (entry[1].startswith(BRIDGES) and "{{" in entry[1]),
                        "cannot tell which executable a templated copy installs: " + task["name"])
                if entry[1] in executables:
                    require(entry[0] != "", "a shell executable is installed from content: " + entry[1])
                    require(task["ansible.builtin.copy"].get("owner") == "root"
                            and task["ansible.builtin.copy"].get("group") == "root",
                            "a shell executable is not root-owned like the prediction: " + entry[1])
                    entries.add(entry)
    return entries


def preflight_contract_tasks(common: list[dict[str, Any]], sway: list[dict[str, Any]],
                             hyprland: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The busy-shell refusal precedes every change the role makes."""
    plans = [task for task in common if task.get("name") == PLAN_NOTICE]
    checks = [task for task in common if task.get("name") == PREFLIGHT_NOTICE]
    require(len(plans) == 1 and len(checks) == 1,
            "the role needs one shell-code prediction and one busy-shell preflight")
    plan, check = plans[0], checks[0]
    require(set(plan) == {"name", "tags", "shell_code_plan", "register"},
            "the shell-code prediction must be one unconditional call of the role's module")
    arguments = plan["shell_code_plan"]
    require(set(arguments) == {"owner", "group", "entries", "removed"} and arguments["owner"] == "root"
            and arguments["group"] == "root", "the prediction must compare exactly what the copies install")
    copies = shell_code_copies(common)
    # The role's own shell-code copies, and every copy a later role makes of
    # an executable the shell runs (the Sway role's status bridge).
    expected = sorted({entry for task in copies for entry in copy_entries(COMMON, task)}
                      | foreign_shell_code_entries(common, sway, hyprland), key=str)
    predicted = sorted(plan_entries(plan), key=str)
    require(predicted == expected, "the prediction does not cover exactly the shell-code copies: "
            + json.dumps({"missing": [e for e in expected if e not in predicted],
                          "extra": [p for p in predicted if p not in expected]}))
    require(all(task.get("owner", "root") == "root" for task in copies)
            and all(task["ansible.builtin.copy"].get("owner") == "root"
                    and task["ansible.builtin.copy"].get("group") == "root" for task in copies),
            "a shell-code copy is not root-owned like the prediction")
    plan_result = plan.get("register")
    require(isinstance(plan_result, str), "the prediction must be registered")
    # A removal changes the shell's code too. It takes away only what the
    # prediction answered, which is the only place that names the files.
    removals = [task for task in common if task.get("ansible.builtin.file", {}).get("state") == "absent"
                and (CONFIG_ROOT in json.dumps(task) or plan_result in json.dumps(task))]
    require([(task["name"], task["ansible.builtin.file"], task.get("loop")) for task in removals]
            == [(REMOVAL_NOTICE, {"path": "{{ item }}", "state": "absent"},
                 "{{ " + plan_result + ".removes }}")],
            "shell code is removed without the prediction's answer: " + json.dumps(removals))
    # Only the directory copy is worth skipping; without an answer it fails.
    for task in copies:
        condition = ("(host_desktop_common_shell_stage.config_root ~ '/') in " + plan_result + ".differs"
                     if task["name"] == COPY_NOTICE else None)
        require(task.get("when") == condition, "a shell-code copy has another condition: " + task["name"])
    require(check.get("become") is True and check.get("become_user") == "{{ admin_user }}",
            "the preflight must inspect the configured desktop user's shell")
    argv = shlex.split(check["ansible.builtin.script"]["cmd"].replace("{{ role_path }}", str(COMMON)))
    require(len(argv) == 2 and Path(argv[0]).resolve() == SCRIPT and argv[1] == "quickshell-preflight"
            and check["ansible.builtin.script"].get("executable") == "/usr/bin/python",
            "the preflight must use the reviewed refresh script")
    require(check.get("when") == ["not ansible_check_mode", plan_result + " is changed"],
            "the preflight must run exactly when shell code would change")
    require(check.get("changed_when") is False
            and not any(key in check for key in ("ignore_errors", "failed_when", "check_mode")),
            "a busy-shell refusal must stay fatal and report nothing changed")
    tags = set().union(*(set(task.get("tags", [])) for task in copies))
    for task in (plan, check):
        require(tags <= set(task.get("tags", [])), "a tagged apply can copy shell code without the preflight")
        # Most bridge copies are untagged: skipping a tag must never skip
        # the refusal while those copies still run.
        require("always" in task.get("tags", []),
                "a tag selection can copy shell code without the preflight: " + task["name"])
    # Nothing before the preflight may change the host: only validation and
    # the prediction itself.
    for task in common[:common.index(check)]:
        require(task is plan or set(task) - {"name", "tags"} == {"ansible.builtin.assert"}
                or set(task) - {"name", "tags", "when"} == {"ansible.builtin.assert"},
                "a task runs before the busy-shell preflight: " + str(task.get("name")))
    require(common.index(plan) < common.index(check), "the preflight precedes its prediction")
    return plan, check


def preflight_contract(module: Any) -> None:
    env = {"XDG_RUNTIME_DIR": "/private/runtime"}
    unread = AssertionError("the preflight read state it does not need")
    for state in ("inactive", "failed"):
        with patch.object(module, "shell_properties", return_value=properties(ActiveState=state)), \
                patch.object(module, "require_idle_cgroup") as idle, \
                patch.object(module, "checkpoint", side_effect=unread), \
                patch.object(module, "source_generation", side_effect=unread):
            require(module.preflight_quickshell(env) == {"changed": False, "status": "shell-inactive"},
                    "an inactive shell was inspected for busy children")
            idle.assert_not_called()
    with patch.object(module, "shell_properties", return_value=properties(ActiveState="activating")), \
            patch.object(module, "require_idle_cgroup") as idle:
        refused(lambda: module.preflight_quickshell(env), "a transitional shell passed the preflight")
        idle.assert_not_called()
    with patch.object(module, "shell_properties", return_value=properties()), \
            patch.object(module, "require_idle_cgroup") as idle, \
            patch.object(module, "checkpoint", side_effect=unread), \
            patch.object(module, "source_generation", side_effect=unread):
        require(module.preflight_quickshell(env) == {"changed": False, "status": "shell-idle"},
                "an idle shell did not pass the preflight")
        idle.assert_called_once_with(properties())
    with patch.object(module, "shell_properties", return_value=properties()), \
            patch.object(module, "busy_members", return_value=[7]), \
            patch.object(module, "describe_children", return_value="[7 looking-glass-c]"), \
            patch.object(module, "IDLE_WAIT_SECONDS", 0), patch.object(module.time, "sleep"):
        try:
            module.preflight_quickshell(env)
        except RuntimeError as error:
            require(str(error) == "Shell refresh refused: shell children [7 looking-glass-c] are not "
                    "read-only observers. " + module.BUSY_ADVICE,
                    "the preflight refusal differs from the refresh refusal: " + str(error))
        else:
            raise AssertionError("a busy shell passed the preflight")
    for session in (None, env):
        with patch.object(sys, "argv", ["refresh.py", "quickshell-preflight"]), \
                patch.object(module, "session_environment", return_value=session), \
                patch.object(module, "preflight_quickshell",
                             return_value={"changed": False, "status": "shell-idle"}) as check, \
                patch.object(module, "refresh_quickshell", side_effect=unread), \
                patch.object(module, "refresh_control_center", side_effect=unread), \
                patch("builtins.print") as report:
            require(module.main() == 0, "preflight entrypoint failed")
            answer = json.loads(report.call_args.args[0])
            require(answer["changed"] is False, "the preflight reported a change")
            if session is None:
                check.assert_not_called()
                require(answer["status"] == "no-desktop-session", "absent session was inspected")
            else:
                check.assert_called_once_with(env)


def outdated_record_contract(module: Any, directory: Path) -> None:
    """A refresh the apply could not perform tells a known older shell so."""
    runtime = directory / "outdated-runtime"
    runtime.mkdir(mode=0o700)
    env = {"XDG_RUNTIME_DIR": str(runtime)}
    record = runtime / "hyperlab-resident-quickshell-outdated.json"
    ticks = [50]
    with patch.object(module, "boot_ticks", return_value=200), \
            patch.object(module, "process_ticks", side_effect=lambda _: ticks[0]), \
            module.checkpoint(env, "quickshell") as saved:
        require(not saved.older("b" * 64, 41), "a shell with no checkpoint was judged older")
        saved.record("a" * 64, 100)
        ticks[0] = 110
        require(not saved.older("b" * 64, 41),
                "a shell started after the boundary was judged older without its identity")
        saved.record("a" * 64, 100, 41)
        require(saved.older("b" * 64, 41), "the recorded resident of an older generation is not older")
        require(not saved.older("a" * 64, 41), "the recorded resident of this generation is older")
        require(not saved.older("b" * 64, 42), "another process inherited the resident's age")
        ticks[0] = 120
        require(not saved.older("b" * 64, 41), "a reused PID inherited the resident's age")
        ticks[0] = 110
        saved.state["boot_id"] = "00000000-0000-0000-0000-000000000000"
        require(not saved.older("b" * 64, 41), "another boot's resident was judged older")
        saved.state["boot_id"] = saved.boot_id
        saved.mark_outdated("b" * 64, 41)
        first = record.read_bytes()
        require(json.loads(first) == {"generation": "b" * 64, "resident": [41, 110]}
                and record.stat().st_mode & 0o777 == 0o600,
                "the outdated record is not the private generation answer")
        saved.mark_outdated("c" * 64, 4)
        require(json.loads(record.read_bytes()) == {"generation": "c" * 64, "resident": [4, 110]},
                "a newer outdated record was not rewritten whole")
        saved.clear_outdated()
        require(not record.exists(), "a successful refresh left the outdated record")
        saved.clear_outdated()
        target = directory / "outdated-target"
        target.write_bytes(b"untouched")
        record.symlink_to(target)
        refused(lambda: saved.mark_outdated("b" * 64, 41), "a redirected outdated record was written")
        require(target.read_bytes() == b"untouched", "a redirected outdated record wrote its target")
        record.unlink()
        os.link(target, record)
        refused(lambda: saved.mark_outdated("b" * 64, 41), "a hard-linked outdated record was written")
        record.unlink()
        record.write_bytes(b"x")
        record.chmod(0o644)
        refused(lambda: saved.mark_outdated("b" * 64, 41), "a public outdated record was written")
        record.unlink()
        record.mkdir()
        refused(saved.clear_outdated, "a redirected outdated record was cleared")
        record.rmdir()
    # Through the real refresh: only a refused replacement of the known
    # resident leaves the record, and success removes it.
    pid = [41]
    shell = properties(MainPID="41")
    for case in ("known", "unknown-identity", "no-checkpoint"):
        case_runtime = directory / ("outdated-" + case)
        case_runtime.mkdir(mode=0o700)
        case_env = {"XDG_RUNTIME_DIR": str(case_runtime)}
        case_record = case_runtime / record.name
        ticks[0] = 50
        with patch.object(module, "boot_ticks", return_value=200), \
                patch.object(module, "process_ticks", side_effect=lambda _: ticks[0]):
            if case != "no-checkpoint":
                with module.checkpoint(case_env, "quickshell") as saved:
                    saved.record("a" * 64, 40, 41 if case == "known" else None)
            with patch.object(module, "shell_properties", return_value=shell), \
                    patch.object(module, "source_generation", return_value="b" * 64), \
                    patch.object(module, "replace_shell",
                                 side_effect=RuntimeError("Shell refresh refused: fixture")):
                refused(lambda case_env=case_env: module.refresh_quickshell(case_env),
                        "a refused refresh succeeded")
            require(case_record.exists() is (case == "known"),
                    f"{case}: the outdated record does not follow the checkpoint's knowledge")
            with patch.object(module, "shell_properties", return_value=shell), \
                    patch.object(module, "source_generation", return_value="b" * 64), \
                    patch.object(module, "replace_shell", side_effect=lambda *_: pid[0] + 1):
                require(module.refresh_quickshell(case_env)["changed"] is True, "refresh did not run")
            require(not case_record.exists(), f"{case}: a successful refresh left the outdated record")
    # The refused replacement had already ended the older resident: nobody is
    # left to tell, and the refusal itself must remain the reported error.
    for gone in (FileNotFoundError(2, "gone"), ProcessLookupError(3, "gone")):
        gone_runtime = directory / ("outdated-gone-" + str(gone.errno))
        gone_runtime.mkdir(mode=0o700)
        gone_env = {"XDG_RUNTIME_DIR": str(gone_runtime)}
        refusal = RuntimeError("Shell did not restart with a new resident identity")
        exited = [False]

        def resident_ticks(_: int, gone: OSError = gone, exited: list[bool] = exited) -> int:
            if exited[0]:
                raise gone
            return 50

        def end_resident(*_: Any, refusal: RuntimeError = refusal, exited: list[bool] = exited) -> int:
            exited[0] = True
            raise refusal

        with patch.object(module, "boot_ticks", return_value=200), \
                patch.object(module, "process_ticks", side_effect=resident_ticks), \
                patch.object(module, "shell_properties", return_value=shell), \
                patch.object(module, "source_generation", return_value="b" * 64), \
                patch.object(module, "replace_shell", side_effect=end_resident):
            with module.checkpoint(gone_env, "quickshell") as saved:
                saved.record("a" * 64, 40, 41)
            try:
                module.refresh_quickshell(gone_env)
            except (RuntimeError, OSError) as exc:
                require(exc is refusal, f"an exited resident hid the refusal: {exc!r}")
            else:
                raise AssertionError("a refused refresh succeeded")
        require(not (gone_runtime / record.name).exists(), "an exited resident was recorded as outdated")


def load_refresh() -> Any:
    module = ModuleType("desktop_refresh")
    exec(compile(SCRIPT.read_text(), str(SCRIPT), "exec"), module.__dict__)
    return module


@contextmanager
def observer_sources(module: Any, directory: Path) -> Iterator[dict[str, Path]]:
    """Provide real installed observer files without using host paths."""
    directory.mkdir()
    paths = {argv[0]: directory / Path(argv[0]).name for argv in module.RESIDENT_OBSERVERS}
    for path in paths.values():
        path.write_text("observer one")
    checkout = directory / "checkout"
    (checkout / "tools").mkdir(parents=True)
    (checkout / "tools/surface_provenance.py").write_text("resolver one")
    pointer = directory / "checkout-pointer"
    pointer.write_text(str(checkout) + "\n")
    observers = frozenset((str(paths[argv[0]]), *argv[1:]) for argv in module.RESIDENT_OBSERVERS)
    with patch.object(module, "RESIDENT_OBSERVERS", observers), \
            patch.object(module, "COMPOSITOR_ADAPTER", str(paths[module.COMPOSITOR_ADAPTER])), \
            patch.object(module, "STATUS_BRIDGE", str(paths[module.STATUS_BRIDGE])), \
            patch.object(module, "CHECKOUT_POINTER", pointer):
        yield paths


def observer_generation_contract(module: Any, directory: Path) -> None:
    shell = directory / "shell"
    shell.mkdir()
    (shell / "shell.qml").write_text("shell")
    unit = directory / "unit"
    unit.write_text("unit")
    with observer_sources(module, directory / "observers") as paths, \
            patch.object(module, "SHELL_ROOT", shell), patch.object(module, "UNIT_PATH", unit):
        for original, path in sorted(paths.items()):
            generation = module.source_generation("quickshell")
            path.write_text("observer two")
            require(module.source_generation("quickshell") != generation,
                    "observer executable omitted from installed generation: " + original)
            path.unlink()
            refused(lambda: module.source_generation("quickshell"), "missing observer accepted: " + original)
            path.symlink_to(unit)
            refused(lambda: module.source_generation("quickshell"), "redirected observer accepted: " + original)
            path.unlink()
            path.write_text("observer one")
        pointer = module.CHECKOUT_POINTER
        checkout = Path(pointer.read_text().strip())
        resolver = checkout / "tools/surface_provenance.py"
        generation = module.source_generation("quickshell")
        resolver.write_text("resolver two")
        require(module.source_generation("quickshell") != generation,
                "checkout resolver omitted from installed generation")
        for invalid in (str(checkout) + "\n" + str(checkout) + "\n", "relative\n", ""):
            pointer.write_text(invalid)
            refused(lambda: module.source_generation("quickshell"), "invalid generation checkout pointer accepted")
        pointer.write_text(str(checkout) + "\n")
        resolver.unlink()
        refused(lambda: module.source_generation("quickshell"), "missing generation resolver accepted")
        resolver.symlink_to(unit)
        refused(lambda: module.source_generation("quickshell"), "redirected generation resolver accepted")
        resolver.unlink()
        resolver.write_text("resolver one")
        pointer.unlink()
        refused(lambda: module.source_generation("quickshell"), "missing generation checkout pointer accepted")
        pointer.symlink_to(unit)
        refused(lambda: module.source_generation("quickshell"), "redirected generation checkout pointer accepted")


def symlinked_checkout_contract(module: Any, directory: Path) -> None:
    """Hash the resolved checkout but recognize the observer's literal argv."""
    directory.mkdir()
    shell = directory / "shell"
    shell.mkdir()
    (shell / "shell.qml").write_text("shell")
    unit = directory / "unit"
    unit.write_text("unit")
    with observer_sources(module, directory / "observers"), \
            patch.object(module, "SHELL_ROOT", shell), patch.object(module, "UNIT_PATH", unit):
        pointer = module.CHECKOUT_POINTER
        checkout = Path(pointer.read_text().strip())
        resolver = checkout / "tools/surface_provenance.py"
        leaf = directory / "checkout-link"
        leaf.symlink_to(checkout, target_is_directory=True)
        ancestor = directory / "ancestor-link"
        ancestor.symlink_to(checkout.parent, target_is_directory=True)
        for literal in (leaf, ancestor / checkout.name):
            pointer.write_text(str(literal) + "\n")
            generation = module.source_generation("quickshell")
            resolver.write_text("resolver changed")
            require(module.source_generation("quickshell") != generation,
                    "symlinked checkout resolver omitted from installed generation")
            argv = ("/usr/bin/python3", "-I", "-B", str(literal / "tools/surface_provenance.py"),
                    "--repo", str(literal), "--proc-root", "/proc", "stream", "--registry",
                    f"/run/user/{os.getuid()}/hyperlab/surface-provenance.json")
            require(module.resident_observer(argv), "literal symlinked checkout observer rejected")
            for index in range(len(argv)):
                changed = tuple("unreviewed" if offset == index else value for offset, value in enumerate(argv))
                require(not module.resident_observer(changed), "arbitrary symlinked checkout observer accepted")
            canonical = list(argv)
            canonical[3], canonical[5] = str(resolver), str(checkout)
            require(not module.resident_observer(tuple(canonical)), "canonical checkout observer accepted as literal")
            missing = checkout.rename(directory / "unavailable-checkout")
            refused(lambda: module.source_generation("quickshell"), "missing symlinked checkout accepted")
            refused(lambda argv=argv: module.resident_observer(argv), "missing observer checkout accepted")
            missing.rename(checkout)
            resolver.unlink()
            refused(lambda: module.source_generation("quickshell"), "missing symlinked checkout resolver accepted")
            resolver.symlink_to(unit)
            refused(lambda: module.source_generation("quickshell"), "redirected symlinked checkout resolver accepted")
            refused(lambda argv=argv: module.resident_observer(argv), "redirected symlinked checkout observer accepted")
            resolver.unlink()
            resolver.write_text("resolver one")
            tools = checkout / "tools"
            real_tools = tools.rename(checkout / "real-tools")
            tools.symlink_to(real_tools, target_is_directory=True)
            refused(lambda: module.source_generation("quickshell"), "redirected checkout tools directory accepted")
            refused(lambda argv=argv: module.resident_observer(argv), "redirected observer tools directory accepted")
            tools.unlink()
            real_tools.rename(tools)


def runtime_contract(module: Any, directory: Path) -> None:
    runtime = directory / "runtime"
    uid = os.getuid()
    with patch.object(module, "runtime_path", return_value=runtime):
        require(module.session_environment() is None, "absent session was contacted")
        runtime.mkdir(mode=0o700)
        require(module.session_environment() is None, "absent user bus was contacted")
        with socket.socket(socket.AF_UNIX) as bus:
            bus.bind(str(runtime / "bus"))
            env = module.session_environment()
            require(env["XDG_RUNTIME_DIR"] == str(runtime)
                    and env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=" + str(runtime / "bus"),
                    "session address must come from the validated runtime")
            runtime.chmod(0o755)
            refused(lambda: module.session_environment(), "public runtime accepted")
            runtime.chmod(0o700)
            (runtime / "bus").rename(runtime / "real-bus")
            (runtime / "bus").symlink_to(runtime / "real-bus")
            refused(lambda: module.session_environment(), "redirected bus accepted")
            (runtime / "bus").unlink()
            (runtime / "bus").write_text("not a socket")
            refused(lambda: module.session_environment(), "regular file bus accepted")
        (runtime / "bus").unlink()
        original = runtime.rename(directory / "real-runtime")
        runtime.symlink_to(original, target_is_directory=True)
        refused(lambda: module.session_environment(), "redirected runtime accepted")
    with patch.object(module.os, "getuid", return_value=0):
        refused(module.runtime_path, "root session accepted")
    with patch.object(module.os, "getuid", return_value=4242), \
            patch.dict(module.os.environ, {"XDG_RUNTIME_DIR": "/untrusted"}):
        require(module.runtime_path() == Path("/run/user/4242"), "inherited runtime trusted")
    with patch.object(module.os, "getuid", return_value=uid + 1), \
            patch.object(module, "runtime_path", return_value=original):
        refused(module.session_environment, "foreign runtime accepted")


def refused(action: Any, message: str) -> None:
    try:
        action()
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return
    raise AssertionError(message)


def properties(**changes: str) -> dict[str, str]:
    return dict({"LoadState": "loaded", "ActiveState": "active", "MainPID": "41",
                 "ControlGroup": "/user.slice/shell.service", "NeedDaemonReload": "no",
                 "Restart": "on-failure", "RestartPreventExitStatus": "", "SuccessExitStatus": ""}, **changes)


def refresh_contract(module: Any) -> None:
    env = {"XDG_RUNTIME_DIR": "/private/runtime", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/private/runtime/bus"}
    for active in ("active", "inactive", "failed", "activating"):
        for current in (False, True):
            with patch.object(module, "checkpoint") as store, \
                    patch.object(module, "shell_properties", return_value=properties(ActiveState=active)), \
                    patch.object(module, "source_generation", return_value="a" * 64), \
                    patch.object(module, "replace_shell", return_value=42) as replace:
                saved = store.return_value.__enter__.return_value
                saved.current.return_value = current
                if active == "activating":
                    refused(lambda: module.refresh_quickshell(env), "transitional service state accepted")
                    replace.assert_not_called()
                    continue
                result = module.refresh_quickshell(env)
                stale = active == "active" and not current
                require(result["changed"] is stale, "shell generation did not determine refresh")
                if stale:
                    replace.assert_called_once_with(env, properties())
                    require(saved.record.call_args.args[0] == "a" * 64
                            and saved.record.call_args.args[2] == 42, "replacement identity not recorded")
                else:
                    replace.assert_not_called()
                    saved.record.assert_not_called()
    with patch.object(module, "checkpoint"), \
            patch.object(module, "shell_properties", return_value=properties(LoadState="not-found")), \
            patch.object(module, "replace_shell") as replace:
        require(module.refresh_quickshell(env)["changed"] is False, "missing unit activated")
        replace.assert_not_called()
    with patch.object(module, "checkpoint") as store, \
            patch.object(module, "shell_properties", return_value=properties(NeedDaemonReload="yes")), \
            patch.object(module, "source_generation", return_value="a" * 64), \
            patch.object(module, "replace_shell", return_value=42) as replace:
        store.return_value.__enter__.return_value.current.return_value = True
        require(module.refresh_quickshell(env)["changed"] is True, "stale unit cache ignored")
        replace.assert_called_once()
    for failure in (RuntimeError("busy cgroup"), subprocess.TimeoutExpired("refresh", 30),
                    subprocess.CalledProcessError(1, ["reload"])):
        with patch.object(module, "checkpoint") as store, \
                patch.object(module, "shell_properties", return_value=properties()), \
                patch.object(module, "source_generation", return_value="a" * 64), \
                patch.object(module, "replace_shell", side_effect=failure):
            saved = store.return_value.__enter__.return_value
            saved.current.return_value = False
            refused(lambda: module.refresh_quickshell(env), "unsafe shell refresh accepted")
            saved.record.assert_not_called()
    with patch.object(module, "checkpoint") as store, \
            patch.object(module, "shell_properties", return_value=properties()), \
            patch.object(module, "source_generation", side_effect=["a" * 64, "b" * 64]), \
            patch.object(module, "replace_shell", return_value=42):
        saved = store.return_value.__enter__.return_value
        saved.current.return_value = False
        refused(lambda: module.refresh_quickshell(env), "concurrent source deployment accepted")
        saved.record.assert_not_called()
    for owners, current in (([False], False), ([True], True), ([True, False], False),
                            ([True, True, False], False)):
        with patch.object(module, "checkpoint") as store, \
                patch.object(module, "source_generation", return_value="a" * 64), \
                patch.object(module, "control_center_connection", return_value=object()), \
                patch.object(module, "control_center_running", side_effect=owners), \
                patch.object(module, "control_center_pid", return_value=42), \
                patch.object(module.subprocess, "run") as run, patch.object(module.time, "sleep"):
            saved = store.return_value.__enter__.return_value
            saved.current.return_value = current
            result = module.refresh_control_center(env)
            stale = owners[0] and not current
            require(result["changed"] is stale, "GTK generation did not determine retirement")
            if stale:
                run.assert_called_once_with(["/usr/bin/gapplication", "action", APP_ID, "quit"],
                                            check=True, timeout=15, env=env)
                saved.record.assert_called_once()
            else:
                run.assert_not_called()
    with patch.object(module, "checkpoint") as store, \
            patch.object(module, "source_generation", return_value="a" * 64), \
            patch.object(module, "control_center_connection", return_value=object()), \
            patch.object(module, "control_center_running", return_value=True), \
            patch.object(module, "control_center_pid", return_value=42), \
            patch.object(module.subprocess, "run"), \
            patch.object(module.time, "monotonic", side_effect=[0, 11]):
        saved = store.return_value.__enter__.return_value
        saved.current.return_value = False
        refused(lambda: module.refresh_control_center(env), "resident owner retained after quit")
        saved.record.assert_not_called()
    with patch.object(module, "checkpoint"), \
            patch.object(module, "control_center_connection", side_effect=RuntimeError("bus unavailable")):
        refused(lambda: module.refresh_control_center(env), "GTK bus failure ignored")
    for surface, function in (("quickshell", "refresh_quickshell"),
                              ("control-center", "refresh_control_center")):
        for session in (None, env):
            with patch.object(sys, "argv", ["refresh.py", surface]), \
                    patch.object(module, "session_environment", return_value=session), \
                    patch.object(module, "refresh_quickshell", return_value={"changed": True}) as shell, \
                    patch.object(module, "refresh_control_center", return_value={"changed": True}) as gtk, \
                    patch("builtins.print") as report:
                require(module.main() == 0, "refresh entrypoint failed")
                expected = shell if function == "refresh_quickshell" else gtk
                other = gtk if expected is shell else shell
                other.assert_not_called()
                require(json.loads(report.call_args.args[0])["changed"] is (session is not None),
                        "refresh entrypoint lost structured change status")
                if session is None:
                    expected.assert_not_called()
                else:
                    expected.assert_called_once_with(env)


def state_contract(module: Any, directory: Path) -> None:
    source = directory / "generations"
    source.mkdir()
    qml = source / "shell.qml"
    qml.write_text("one")
    unit = directory / UNIT
    unit.write_text("one")
    features = source / "features.json"
    features.write_text("{}")
    with observer_sources(module, directory / "state-observers"), \
            patch.object(module, "SHELL_ROOT", source), patch.object(module, "UNIT_PATH", unit):
        original = module.source_generation("quickshell")
        features.write_text('{"changed": true}')
        require(module.source_generation("quickshell") == original, "live-watched features trigger shell restart")
        unit.write_text("two")
        require(module.source_generation("quickshell") != original, "service unit omitted from installed generation")
        original = module.source_generation("quickshell")
        qml.write_text("two")
        os.utime(qml, ns=(1, 1))
        require(module.source_generation("quickshell") != original, "preserved file times hide new code")
        original = module.source_generation("quickshell")
        subtree = source / "new"
        subtree.mkdir()
        extra = subtree / "Extra.qml"
        extra.write_text("extra")
        require(module.source_generation("quickshell") != original, "new QML subtree not compared")
        extra.unlink()
        require(module.source_generation("quickshell") == original, "removed source was not compared")
        extra.symlink_to(unit)
        refused(lambda: module.source_generation("quickshell"), "redirected shell source accepted")
        extra.unlink()
        unit.unlink()
        refused(lambda: module.source_generation("quickshell"), "missing installed unit accepted")
    proc = directory / "proc"
    pid = proc / "41"
    pid.mkdir(parents=True)
    (pid / "stat").write_text("41 (shell ) worker) S " + "0 " * 18 + "120 0 0\n")
    with patch.object(module, "PROC_ROOT", proc), patch.object(module, "boot_ticks", return_value=1000):
        require(module.process_ticks(41) == 120, "process start ticks parsed incorrectly")
        (pid / "stat").write_text("malformed")
        refused(lambda: module.process_ticks(41), "malformed process identity accepted")
    cgroup_contract(module, directory)
    env = {"XDG_RUNTIME_DIR": "/private"}
    state = properties()
    with patch.object(module.subprocess, "run", return_value=SimpleNamespace(
            stdout="\n".join(key + "=" + value for key, value in state.items()))) as run:
        require(module.shell_properties(env) == state, "systemd properties not parsed")
        call = run.call_args
        require(call.args[0][:3] == ["/usr/bin/systemctl", "--user", "show"]
                and call.args[0][-1] == UNIT and call.kwargs["check"]
                and call.kwargs["timeout"] == 10 and call.kwargs["env"] == env,
                "unbounded or incorrect service-state probe")
    for text in ("MainPID=41\nMainPID=42", "ActiveState=active", "not a property",
                 "\n".join(key + "=" + ("unknown" if key == "NeedDaemonReload" else value)
                           for key, value in state.items())):
        with patch.object(module.subprocess, "run", return_value=SimpleNamespace(stdout=text)):
            refused(lambda: module.shell_properties(env), "missing or duplicate properties accepted")


def shell_observer_commands() -> set[tuple[str, ...]]:
    """Resolve every Process command in ShellState.qml to its literal argv."""
    qml = (COMMON / "files/quickshell/hyperlab/ShellState.qml").read_text()
    paths = dict(re.findall(r'readonly property string (\w+):\s*"([^"]+)"', qml))
    commands = set()
    for body in re.findall(r"\bcommand:\s*\[([^\]]*)\]", qml):
        argv = []
        for token in (part.strip() for part in body.split(",")):
            if token.startswith("state."):
                argv.append(paths[token.removeprefix("state.")])
            else:
                require(token.startswith('"') and token.endswith('"'), "unresolved shell command " + token)
                argv.append(json.loads(token))
        commands.add(tuple(argv))
    require(len(commands) >= 4, "shell observer commands not found")
    return commands


def cgroup_contract(module: Any, directory: Path) -> None:
    observers = shell_observer_commands()
    require(observers == module.RESIDENT_OBSERVERS,
            "refresh may end exactly the read-only observers ShellState.qml starts")
    others = set()
    for name in ("MachineActions.qml", "ShellActions.qml"):
        qml = (COMMON / "files/quickshell/hyperlab" / name).read_text()
        others.update(re.findall(r'"(/usr/[^"]+)"', qml))
    require(not others & {command[0] for command in observers},
            "an operation bridge is treated as a disposable observer")
    proc = directory / "cgroup-proc"
    cgroups = directory / "cgroups"
    group = cgroups / "user.slice/shell.service"
    group.mkdir(parents=True)
    trust = ("bash", "/usr/local/bin/privatestack-hyperlab", "watch", "trust")
    telemetry = ("/usr/bin/env", "python3", "/usr/local/bin/privatestack-telemetry", "snapshot")

    def process(pid: int, parent: int, argv: tuple[str, ...], name: bytes | None = None) -> None:
        path = proc / str(pid)
        path.mkdir(parents=True, exist_ok=True)
        (path / "stat").write_text(f"{pid} (worker) S {parent} " + "0 " * 20 + "\n")
        (path / "cmdline").write_bytes(b"".join(os.fsencode(arg) + b"\0" for arg in argv))
        if name is not None:
            (path / "comm").write_bytes(name + b"\n")

    def members(*pids: int, child: tuple[int, ...] = ()) -> None:
        (group / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
        if child:
            (group / "child").mkdir(exist_ok=True)
            (group / "child/cgroup.procs").write_text("".join(f"{pid}\n" for pid in child))
        elif (group / "child").exists():
            (group / "child/cgroup.procs").write_text("")

    properties = {"MainPID": "41", "ControlGroup": "/user.slice/shell.service"}
    process(41, 1, ("/usr/bin/qs", "-c", "hyperlab"))
    process(42, 41, trust)
    process(43, 42, ("hyprctl", "events"))
    process(44, 41, telemetry)
    process(50, 41, ("/usr/bin/gio", "launch", "foot.desktop"))
    process(51, 41, ("bash", "/usr/local/bin/privatestack-hyperlab", "power", "off"))
    process(52, 1, trust)
    process(53, 41, ("bash", "-c", " ".join(trust)))
    process(54, 50, ("foot",))
    clock = [0.0]

    def advance(seconds: float) -> None:
        clock[0] += seconds

    with patch.object(module, "CGROUP_ROOT", cgroups), patch.object(module, "PROC_ROOT", proc), \
            patch.object(module.time, "monotonic", side_effect=lambda: clock[0]), \
            patch.object(module.time, "sleep", side_effect=advance):
        members(41)
        module.require_idle_cgroup(properties)
        # Instantiate every original command and its supported interpreter shapes.
        for command in observers:
            for interpreter in module.INTERPRETERS:
                process(45, 41, interpreter + command)
                members(41, 45)
                module.require_idle_cgroup(properties)
        # The post-exec resolver must be a direct shell child, too.
        checkout = directory / "checkout"
        pointer = directory / "checkout-pointer"
        resolver = ("/usr/bin/python3", "-I", "-B", str(checkout / "tools/surface_provenance.py"),
                    "--repo", str(checkout), "--proc-root", "/proc", "stream", "--registry",
                    f"/run/user/{os.getuid()}/hyperlab/surface-provenance.json")
        with patch.object(module, "CHECKOUT_POINTER", pointer):
            process(46, 41, resolver)
            members(41, 46)
            module.require_idle_cgroup(properties)
            process(46, 1, resolver)
            require(module.busy_members(properties) == [46], "foreign resolver parent accepted")
        # Permanent watchers, their helpers and slow polls are recreated by the new shell.
        members(41, 42, 44, child=(43,))
        module.require_idle_cgroup(properties)
        for busy in ((50,), (51,), (52,), (53,), (50, 54), (99,)):
            members(41, 42, child=busy)
            clock[0] = 0.0
            refused(lambda: module.require_idle_cgroup(properties), "shell cgroup child would be killed")
            require(clock[0] >= 5, "busy shell refused without waiting for short work to finish")
        # Machine connections (console, SSH, Looking Glass) still inside the
        # shell's control group, such as those a shell started before ADR 0075
        # gave each its own scope, would be killed and stay refused. The
        # refusal names each one so the operator knows what to close; names
        # are sanitized and an unknown name is not guessed.
        process(60, 41, ("foot", "ssh", "guest"), b"foot")
        process(61, 60, ("ssh", "guest"), b"ssh")
        process(62, 41, ("virt-viewer", "guest"), b"virt-viewer")
        process(63, 41, ("looking-glass-client",), b"looking-glass-c")
        process(64, 41, ("hostile",), b"\x1b]0;x\x07evil\xff-name-beyond-limit")
        members(41, 42, child=(60, 61, 62, 63))
        clock[0] = 0.0
        try:
            module.require_idle_cgroup(properties)
        except RuntimeError as exc:
            require(str(exc) == "Shell refresh refused: shell children [60 foot, 61 ssh, 62 virt-viewer, "
                    "63 looking-glass-c] are not read-only observers. Close the Machine connections and "
                    "applications opened from the shell, or let them finish, then reapply.",
                    "busy shell children are not named in the refusal: " + str(exc))
        else:
            raise AssertionError("open Machine connections would be killed")
        require(module.describe_children([64, 99]) == "[64 ??0?x?evil?-nam, 99 unreadable]",
                "busy child names are not sanitized, bounded and marked unreadable: "
                + module.describe_children([64, 99]))
        # A short operation that ends while the refresh waits does not block it.
        samples = iter(((41, 51), (41, 51), (41,)))
        with patch.object(module, "control_group_members", side_effect=lambda _: set(next(samples))):
            clock[0] = 0.0
            module.require_idle_cgroup(properties)
        members(42)
        refused(lambda: module.require_idle_cgroup(properties), "shell outside its control group accepted")
        (proc / "51").chmod(0o000)
        members(41, child=(51,))
        clock[0] = 0.0
        refused(lambda: module.require_idle_cgroup(properties), "unreadable shell child accepted")
        (proc / "51").chmod(0o755)
        (group / "cgroup.procs").unlink()
        refused(lambda: module.require_idle_cgroup(properties), "missing cgroup membership accepted")
        for invalid in ("", "/", "/../escape"):
            refused(lambda invalid=invalid: module.require_idle_cgroup(dict(properties, ControlGroup=invalid)),
                    "invalid cgroup path accepted")


def gtk_transport_contract(module: Any) -> None:
    """Check the real query shape and the existing application's quit action."""
    cancellable = Mock()
    gio = SimpleNamespace(
        Cancellable=SimpleNamespace(new=Mock(return_value=cancellable)),
        DBusConnection=SimpleNamespace(new_for_address_sync=Mock(return_value="connection")),
        DBusConnectionFlags=SimpleNamespace(AUTHENTICATION_CLIENT=1, MESSAGE_BUS_CONNECTION=2),
        DBusCallFlags=SimpleNamespace(NO_AUTO_START=1))
    glib = SimpleNamespace(Variant=lambda kind, values: (kind, values),
                           VariantType=SimpleNamespace(new=lambda kind: kind))
    with patch.dict(sys.modules, {"gi.repository": SimpleNamespace(Gio=gio, GLib=glib)}), \
            patch("threading.Timer") as timer:
        env = {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/private/bus"}
        require(module.control_center_connection(env) == "connection", "user bus not selected")
        timer.assert_called_once_with(5, cancellable.cancel)
        timer.return_value.start.assert_called_once_with()
        timer.return_value.cancel.assert_called_once_with()
        gio.DBusConnection.new_for_address_sync.assert_called_once_with(env["DBUS_SESSION_BUS_ADDRESS"],
                                                                       3, None, cancellable)
        gio.DBusConnection.new_for_address_sync.side_effect = RuntimeError("authentication failed")
        refused(lambda: module.control_center_connection(env), "connection failure ignored")
        require(timer.return_value.cancel.call_count == 2, "connection failure leaked its deadline")
        connection = Mock()
        connection.call_sync.return_value.unpack.return_value = (True,)
        require(module.control_center_running(connection) is True, "owner query result lost")
        connection.call_sync.assert_called_once_with(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "NameHasOwner", ("(s)", (APP_ID,)), "(b)", 1, 5000, None)
        connection.reset_mock()
        connection.call_sync.side_effect = [
            SimpleNamespace(unpack=lambda: (":1.42",)), SimpleNamespace(unpack=lambda: (42,))]
        require(module.control_center_pid(connection) == 42, "GTK owner PID lost")
        require(connection.call_sync.call_args_list[0].args == (
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "GetNameOwner", ("(s)", (APP_ID,)), "(s)", 1, 5000, None), "GTK unique owner not queried")
        require(connection.call_sync.call_args_list[1].args == (
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "GetConnectionUnixProcessID", ("(s)", (":1.42",)), "(u)", 1, 5000, None),
            "GTK start time did not use the unique bus owner's PID")
    tree = ast.parse((SWAY / "files/privatestack-hyperlab-domains.py").read_text())
    identifier = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "APP_ID"
                              for target in node.targets))
    require(ast.literal_eval(identifier) == APP_ID, "GTK application identity drift")
    application = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                       and node.name == "HyperlabApplication")
    startup = next(node for node in application.body if isinstance(node, ast.FunctionDef)
                   and node.name == "do_startup")
    action, owner = Mock(), Mock()
    namespace = {"Gtk": SimpleNamespace(Application=SimpleNamespace(do_startup=Mock())),
                 "Gio": SimpleNamespace(SimpleAction=SimpleNamespace(new=Mock(return_value=action)))}
    exec(compile(ast.Module(body=[startup], type_ignores=[]), "<GTK startup>", "exec"), namespace)
    namespace["do_startup"](owner)
    namespace["Gio"].SimpleAction.new.assert_called_once_with("quit", None)
    owner.add_action.assert_called_once_with(action)
    signal, callback = action.connect.call_args.args
    require(signal == "activate", "GTK quit action disconnected")
    callback()
    owner.quit.assert_called_once_with()


def ansible_contract(tasks: list[dict[str, Any]], reconcilers: list[dict[str, Any]], directory: Path) -> None:
    """Run real copy scheduling and real freshness decisions with inert session transports."""
    source = directory / "source"
    source.mkdir()
    shell = source / "shell"
    shell.mkdir()
    (shell / "shell.qml").write_text("entry one")
    (shell / "IsolationGlyph.qml").write_text("symbol one")
    manager = next(item for item in tasks[1]["loop"] if item["src"] == "privatestack-hyperlab-domains.py")
    helper = next(item for item in tasks[1]["loop"] if item["src"] != manager["src"])
    # The observers the Sway role installs: the status bridge, the controller.
    names = {Path(command[0]).name for command in load_refresh().RESIDENT_OBSERVERS}
    read = [item for item in tasks[1]["loop"] if item["dest"] in names]
    require({item["dest"] for item in read} == {"privatestack-hyperlab", "privatestack-theme"},
            "the Sway role installs other observers than the fixture expects")
    for item in (manager, helper, *read):
        (source / item["src"]).write_text(item["src"] + " one")
    (source / UNIT).write_text("unit one")
    for task in tasks[3:]:
        (source / task["ansible.builtin.copy"]["src"]).write_text("observer one")
    installed = directory / "installed"
    installed.mkdir()
    checkout = installed / "checkout"
    (checkout / "tools").mkdir(parents=True)
    (checkout / "tools/surface_provenance.py").write_text("resolver one")
    (installed / "checkout-pointer").write_text(str(checkout) + "\n")
    log, running = directory / "refreshes", directory / "running.json"
    fail_refresh = directory / "fail-refresh"
    running.write_text(json.dumps({"quickshell": 1, "control-center": 1}))
    probe = directory / "probe.py"
    # The production comparison and restart/quit decision execute unchanged.
    # Only session discovery, process start timestamps and external calls are fake.
    probe.write_text("import json, pathlib, runpy, sys\n"
                     "from unittest.mock import patch\n"
                     f"m = runpy.run_path({str(SCRIPT)!r})\n"
                     f"root = pathlib.Path({str(installed)!r})\n"
                     f"state_path = pathlib.Path({str(running)!r})\n"
                     "state = json.loads(state_path.read_text())\n"
                     "surface = sys.argv[1]\n"
                     "owner = [True]\n"
                     "def refreshed():\n"
                     f"    if pathlib.Path({str(fail_refresh)!r}).exists():\n"
                     "        raise RuntimeError('injected refresh failure')\n"
                     "    state[surface] = m['boot_ticks']() + 1\n"
                     "    state_path.write_text(json.dumps(state))\n"
                     "    owner[0] = False\n"
                     f"    with open({str(log)!r}, 'a') as stream: stream.write(surface + '\\n')\n"
                     "    return 42\n"
                     "m.update(SHELL_ROOT=root / 'shell', UNIT_PATH=root / 'unit', "
                     f"CONTROL_CENTER_PATH=root / {manager['dest']!r})\n"
                     "m.update(RESIDENT_OBSERVERS=frozenset((str(root / pathlib.Path(argv[0]).name), *argv[1:])\n"
                     "         for argv in m['RESIDENT_OBSERVERS']),\n"
                     "         COMPOSITOR_ADAPTER=str(root / pathlib.Path(m['COMPOSITOR_ADAPTER']).name),\n"
                     "         STATUS_BRIDGE=str(root / pathlib.Path(m['STATUS_BRIDGE']).name),\n"
                     "         CHECKOUT_POINTER=root / 'checkout-pointer')\n"
                     "m.update(process_ticks=lambda pid: state[surface],\n"
                     "         replace_shell=lambda env, properties: refreshed(),\n"
                     "         control_center_connection=lambda env: object(),\n"
                     "         control_center_running=lambda connection: owner[0],\n"
                     "         control_center_pid=lambda connection: 42,\n"
                     "         shell_properties=lambda env: dict(LoadState='loaded', ActiveState='active',\n"
                     "             MainPID='42', ControlGroup='/shell', NeedDaemonReload='no'))\n"
                     "for name, value in m.items():\n"
                     "    if callable(value) and hasattr(value, '__globals__'): value.__globals__.update(m)\n"
                     "with patch('subprocess.run', side_effect=lambda *args, **kwargs: refreshed()):\n"
                     "    result = m['refresh_quickshell' if surface == 'quickshell' "
                     "else 'refresh_control_center']({'XDG_RUNTIME_DIR': str(root)})\n"
                     "print(json.dumps(result))\n")
    copies = [
        {"name": tasks[0]["name"],
         "ansible.builtin.copy": {"src": str(shell) + "/", "dest": str(installed / "shell") + "/", "mode": "0644"}},
        {"name": tasks[1]["name"], "loop": [manager, helper, *read],
         "ansible.builtin.copy": {"src": str(source) + "/{{ item.src }}",
                                  "dest": str(installed) + "/{{ item.dest }}", "mode": "0755"}},
        {"name": tasks[2]["name"],
         "ansible.builtin.copy": {"src": str(source / UNIT), "dest": str(installed / "unit"), "mode": "0644"}},
    ]
    observers = [
        {"name": task["name"], "ansible.builtin.copy": {
            "src": str(source / task["ansible.builtin.copy"]["src"]),
            "dest": str(installed / Path(task["ansible.builtin.copy"]["dest"]).name), "mode": "0755"}}
        for task in tasks[3:]
    ]
    fixture_reconcilers = [
        {"name": task["name"], "when": task["when"], "register": task["register"],
         "ansible.builtin.command": {"argv": [sys.executable, str(probe), surface]},
         "changed_when": task["changed_when"]}
        for task, surface in zip(reconcilers, ("quickshell", "control-center", "quickshell"), strict=True)
    ]
    playbook = directory / "contract.yml"
    env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(directory / "local"),
               ANSIBLE_REMOTE_TEMP=str(directory / "remote"), ANSIBLE_NOCOLOR="1")

    def apply(expected: list[str], changed: bool = True, check: bool = False, fail_later: bool = False,
              success: bool = True, structured: bool = False) -> Any:
        log.write_text("")
        failure = [{"name": "Injected later failure", "ansible.builtin.fail": {"msg": "injected"}}] if fail_later else []
        playbook.write_text(yaml.safe_dump([{"name": "Isolated desktop refresh", "hosts": "localhost",
                                           "gather_facts": False, "become": False,
                                           "tasks": copies[:2] + observers + failure + fixture_reconcilers[:2]
                                           + copies[2:] + fixture_reconcilers[2:]}]))
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(playbook),
                                 *(["--check"] if check else [])],
                                env=dict(env, ANSIBLE_STDOUT_CALLBACK="ansible.posix.json") if structured else env,
                                capture_output=True, text=True, check=False, timeout=60)
        require((result.returncode == 0) is success,
                "isolated Ansible fixture unexpected result: " + result.stdout + result.stderr)
        require(sorted(log.read_text().splitlines()) == sorted(expected),
                "unexpected refresh execution: " + result.stdout + result.stderr)
        if not changed:
            require("changed=0" in result.stdout, "second apply was not idempotent")
        return json.loads(result.stdout) if structured else None

    # Fresh install has no unit until the later play: stage the old unit first.
    (installed / "unit").write_text("unit one")
    apply(["quickshell", "control-center"])
    apply([], changed=False)
    adapter = next(task["ansible.builtin.copy"]["src"] for task in tasks[3:]
                   if task["ansible.builtin.copy"]["dest"] == load_refresh().COMPOSITOR_ADAPTER)
    (source / adapter).write_text("adapter two")
    apply(["quickshell"])
    apply([], changed=False)
    (source / helper["src"]).write_text("helper two")
    apply([])
    (shell / "IsolationGlyph.qml").write_text("symbol two")
    (shell / "shell.qml").write_text("entry two")
    apply([], fail_later=True, success=False)
    apply(["quickshell"])
    apply([], changed=False)
    (source / manager["src"]).write_text("manager two")
    apply([], check=True)
    apply([], fail_later=True, success=False)
    apply(["control-center"])
    (shell / "shell.qml").write_text("entry three")
    fail_refresh.touch()
    report = apply([], success=False, structured=True)
    # A refusal prints nothing on stdout. The apply must fail on the script's
    # exit status and its own message, and report nothing changed.
    failures = [(task["task"]["name"], outcome) for play in report["plays"] for task in play["tasks"]
                for outcome in task["hosts"].values() if outcome.get("failed")]
    require(len(failures) == 1 and failures[0][0] == reconcilers[0]["name"],
            "only the shell reconciliation may fail: " + json.dumps(failures))
    outcome = failures[0][1]
    require(outcome.get("rc") == 1 and outcome.get("changed") is False
            and outcome.get("changed_when_result") is False
            and "changed_when_suppressed_exception" not in outcome
            and outcome.get("stderr_lines", [""])[-1] == "RuntimeError: injected refresh failure",
            "a refused refresh failed on its changed_when instead of its own refusal: " + json.dumps(outcome))
    fail_refresh.unlink()
    apply(["quickshell"])
    # The final check follows unit deployment; the immediate next apply is inert.
    (source / UNIT).write_text("unit two")
    apply(["quickshell"])
    apply([], changed=False)
    # Already stale residents are detected even when both copies are unchanged.
    running.write_text(json.dumps({"quickshell": 1, "control-center": 1}))
    apply(["quickshell", "control-center"])
    apply([], changed=False)


def rewrite(value: Any, replacements: dict[str, str]) -> Any:
    if isinstance(value, str):
        for old, new in replacements.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [rewrite(item, replacements) for item in value]
    if isinstance(value, dict):
        return {key: rewrite(item, replacements) for key, item in value.items()
                if key not in ("owner", "group", "become", "become_user")}
    return value


def tree_hashes(root: Path) -> dict[str, str]:
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def preflight_ansible_contract(common: list[dict[str, Any]], directory: Path) -> None:
    """The role's own prediction, preflight and copies, in role order.

    The role's shell directory task and its removal of a page that is gone are
    kept too, and the Sway role's copy of the bridges the shell reads runs
    after them as a second role. Only destinations move into a
    temporary tree, ownership is dropped and the preflight's script transport
    becomes a local command. The source tree holds every real bridge and three
    real QML files: copying all QML once per apply would only add minutes.
    The refresh script's real busy-child test reads a fixture control group
    holding a real child. Tasks are found by name only, so a misplaced
    preflight fails here on its effect, not on the order check.
    """
    plan = next(task for task in common if task.get("name") == PLAN_NOTICE)
    check = next(task for task in common if task.get("name") == PREFLIGHT_NOTICE)
    copies = shell_code_copies(common)
    removal = next(task for task in common if task.get("name") == REMOVAL_NOTICE)
    root = directory / "preflight"
    installed, bins, cgroup = root / "installed", root / "installed/bin", root / "cgroup/shell"
    for path in (bins, cgroup):
        path.mkdir(parents=True)
    replacements = {"{{ playbook_dir }}/..": str(ROOT), CONFIG_ROOT: str(installed / "shell"),
                    BRIDGES: str(bins) + "/"}
    role = root / "roles/common_fixture"
    (role / "tasks").mkdir(parents=True)
    shutil.copytree(COMMON / "library", role / "library")
    files = role / "files"
    shell_sources = files / "quickshell/hyperlab"
    shell_sources.mkdir(parents=True)
    for name in ("shell.qml", "ShellState.qml", "MachineContextPane.qml"):
        shutil.copy(COMMON / "files/quickshell/hyperlab" / name, shell_sources / name)
    for task in copies:
        source = task["ansible.builtin.copy"]["src"]
        if not source.startswith(("{{", "quickshell/")):
            shutil.copy(COMMON / "files" / source, files / source)
    # The Sway role runs after this one and installs the status bridge and the
    # theme controller the shell reads: its own copy task, reduced to those
    # two items, as a later role.
    helpers = next(task for task in read_tasks(SWAY) if task.get("name") == "Deploy the cockpit helpers")
    read = {item["dest"]: item for item in helpers["loop"]
            if item["dest"] in ("privatestack-hyperlab", "privatestack-theme")}
    require(len(read) == 2, "the Sway role no longer installs the status bridge and the theme controller")
    sway_role = root / "roles/host_desktop_sway"
    (sway_role / "tasks").mkdir(parents=True)
    (sway_role / "files").mkdir()
    for item in read.values():
        shutil.copy(SWAY / "files" / item["src"], sway_role / "files" / item["src"])
    (sway_role / "tasks/main.yml").write_text(yaml.safe_dump([rewrite(dict(helpers, loop=list(read.values())), replacements)]))
    child = subprocess.Popen(["sleep", "300"])
    try:
        probe = root / "probe.py"
        probe.write_text("import pathlib, runpy, sys\n"
                         f"m = runpy.run_path({str(SCRIPT)!r})\n"
                         f"m.update(CGROUP_ROOT=pathlib.Path({str(root / 'cgroup')!r}), IDLE_WAIT_SECONDS=0,\n"
                         f"         session_environment=lambda: {{'XDG_RUNTIME_DIR': {str(root)!r}}},\n"
                         "         shell_properties=lambda env: dict(LoadState='loaded', ActiveState='active',\n"
                         f"             MainPID='{os.getpid()}', ControlGroup='/shell', NeedDaemonReload='no'))\n"
                         "for name, value in m.items():\n"
                         "    if callable(value) and hasattr(value, '__globals__'): value.__globals__.update(m)\n"
                         "sys.argv = ['refresh.py', sys.argv[1]]\n"
                         "raise SystemExit(m['main']())\n")
        tasks = []
        for task in common:
            if task is check:
                argv = shlex.split(task["ansible.builtin.script"]["cmd"].replace("{{ role_path }}", str(COMMON)))
                fixture = {key: value for key, value in task.items()
                           if key not in ("ansible.builtin.script", "become", "become_user")}
                fixture["ansible.builtin.command"] = {"argv": [sys.executable, str(probe), argv[-1]]}
                tasks.append(fixture)
            elif task is plan:
                fixture = rewrite(task, replacements)
                fixture["shell_code_plan"].update(owner=pwd.getpwuid(os.geteuid()).pw_name,
                                                  group=grp.getgrgid(os.getegid()).gr_name)
                tasks.append(fixture)
            elif (any(task is copy for copy in copies) or task is removal
                  or task.get("ansible.builtin.file", {}).get("path") == CONFIG_ROOT):
                tasks.append(rewrite(task, replacements))
        (role / "tasks/main.yml").write_text(yaml.safe_dump(tasks))
        playbook = root / "apply.yml"
        playbook.write_text(yaml.safe_dump([{"name": "Isolated shell-code apply", "hosts": "localhost",
                                             "gather_facts": False, "become": False,
                                             "vars": {"host_desktop_common_shell_stage":
                                                      {"config_root": str(installed / "shell")}},
                                             "roles": ["common_fixture", "host_desktop_sway"]}]))
        env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(root / "local"), ANSIBLE_REMOTE_TEMP=str(root / "remote"),
                   ANSIBLE_NOCOLOR="1", ANSIBLE_ROLES_PATH=str(root / "roles"), ANSIBLE_PIPELINING="1")

        def apply(busy: bool, *options: str) -> tuple[bool, str]:
            members = [os.getpid(), child.pid] if busy else [os.getpid()]
            (cgroup / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in members))
            result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", *options,
                                     str(playbook)], env=env, capture_output=True, text=True, check=False, timeout=300)
            return result.returncode == 0, result.stdout + result.stderr

        def outcome(output: str, notice: str) -> str:
            """The status word of a task's first result line, such as "ok" or "skipping"."""
            require(output.count(f" : {notice}]") == 1, "a task ran not exactly once: " + notice + output)
            return output.split(f" : {notice}]", 1)[1].splitlines()[1].split(":", 1)[0]

        # A fresh install with an idle shell copies everything.
        succeeded, output = apply(busy=False)
        require(succeeded, "isolated fresh shell-code apply failed: " + output)
        shipped = tree_hashes(installed)
        require({"shell/ShellState.qml", "shell/product.yml", "bin/privatestack-machine-actions",
                 "bin/privatestack-hyperlab", "bin/privatestack-theme"} <= set(shipped),
                "the fixture installed no shell code")
        # One stale file of each kind; the refusal must come before any copy.
        # Each one is put back before the next, keeping its installed mode, so
        # that only the file under test differs. The last one stays stale.
        stale = {"bin/privatestack-machine-actions": files / "privatestack-machine-actions.py",
                 **{"bin/" + dest: sway_role / "files" / item["src"] for dest, item in read.items()},
                 "shell/product.yml": ROOT / "tools/product.yml",
                 "shell/ShellState.qml": None}
        for name, source in stale.items():
            (installed / name).write_text("previous release\n")
            before = tree_hashes(installed)
            for options in ((), ("--tags", "hyperlab_provenance")):
                succeeded, output = apply(True, *options)
                require(tree_hashes(installed) == before,
                        "a refused apply replaced shell code before refusing: " + name)
                require(not succeeded and f"Shell refresh refused: shell children [{child.pid} sleep] are not "
                        "read-only observers" in output,
                        "the busy preflight did not refuse with the refresh's words: " + output)
            if source is not None:
                (installed / name).write_bytes(source.read_bytes())
                require(tree_hashes(installed) == shipped, "the fixture did not put back " + name)
        # An older release also left the files of a page that is gone.
        gone = [Path(path).name for path in plan["shell_code_plan"]["removed"]]
        require(len(gone) == 7, "the prediction names other files of the page that is gone: " + json.dumps(gone))
        for name in gone:
            require(f"shell/{name}" not in shipped, "the role installs a file that it removes: " + name)
            (installed / "shell" / name).write_text("previous release\n")
        # The same state with an idle shell is brought up to date: one stale
        # file of the directory is enough to start the directory's copy, and
        # the files of the page that is gone leave.
        succeeded, output = apply(busy=False)
        require(succeeded and tree_hashes(installed) == shipped,
                "an idle shell did not receive the new shell code: " + output)
        require(outcome(output, COPY_NOTICE) == "changed",
                "a different file did not start the directory copy: " + output)
        require(outcome(output, REMOVAL_NOTICE) == "changed", "the removal did not run: " + output)
        # An upgrade that stopped after its copies left only those files.
        # Taking them away changes the running shell's code as much as a copy.
        for present in (gone[:1], gone):
            for item in present:
                (installed / "shell" / item).write_text("previous release\n")
            before = tree_hashes(installed)
            for options in ((), ("--tags", "hyperlab_provenance")):
                succeeded, output = apply(True, *options)
                require(tree_hashes(installed) == before,
                        "a busy shell lost files of the page that is gone: " + output)
                require(not succeeded and f"Shell refresh refused: shell children [{child.pid} sleep] are not "
                        "read-only observers" in output,
                        "the removal alone did not reach the busy preflight: " + output)
        succeeded, output = apply(busy=False)
        # Two changes: the prediction itself and the removal.
        require(succeeded and tree_hashes(installed) == shipped and " changed=2 " in output
                and outcome(output, REMOVAL_NOTICE) == "changed" and outcome(output, COPY_NOTICE) == "skipping",
                "an idle shell kept files of the page that is gone, or changed more: " + output)
        # Something else under one of those names is not the role's to delete:
        # the apply stops before it copies or removes anything.
        (installed / "shell" / gone[0]).write_text("previous release\n")
        (installed / "shell/ShellState.qml").write_text("previous release\n")
        unexpected = installed / "shell" / gone[1]
        unexpected.mkdir()
        (unexpected / "sentinel").write_text("the operator's own\n")
        before = tree_hashes(installed)
        for options in ((), ("--tags", "hyperlab_provenance")):
            succeeded, output = apply(False, *options)
            require(tree_hashes(installed) == before and not succeeded and "not a regular file" in output,
                    "a directory under a removed file's name was not refused untouched: " + output)
        (unexpected / "sentinel").unlink()
        unexpected.rmdir()
        succeeded, output = apply(busy=False)
        require(succeeded and tree_hashes(installed) == shipped, "the shell did not recover: " + output)
        # The second pass changes nothing, starts no directory copy, and an
        # open connection does not block it.
        succeeded, output = apply(busy=True)
        require(succeeded and outcome(output, PREFLIGHT_NOTICE) == "skipping",
                "an unchanged apply inspected the busy shell: " + output)
        require(outcome(output, COPY_NOTICE) == outcome(output, REMOVAL_NOTICE) == "skipping"
                and " changed=0 " in output,
                "an unchanged apply copied the shell directory: " + output)
    finally:
        child.kill()
        child.wait()


def clock_step_contract(module: Any, directory: Path) -> None:
    for surface in ("quickshell", "control-center"):
        for step in (-3600, 3600):
            root = directory / f"clock-{surface}-{step}"
            root.mkdir(mode=0o700)
            shell = root / "shell"
            shell.mkdir()
            code = shell / "shell.qml"
            code.write_text("old code")
            unit = root / "unit"
            unit.write_text("unit")
            env = {"XDG_RUNTIME_DIR": str(root)}
            boot, owner, pid, realtime = [500], [True], [41], [0]
            ticks = {41: 150, 42: 501}
            function = module.refresh_quickshell if surface == "quickshell" else module.refresh_control_center

            def refreshed(*args: Any, boot: list[int] = boot, owner: list[bool] = owner,
                          pid: list[int] = pid, **kwargs: Any) -> int:
                boot[0] = 502
                owner[0] = False
                pid[0] = 42
                return 42

            with observer_sources(module, root / "observers"), \
                    patch.object(module, "SHELL_ROOT", shell), patch.object(module, "UNIT_PATH", unit), \
                    patch.object(module, "CONTROL_CENTER_PATH", code), \
                    patch.object(module, "boot_ticks", side_effect=lambda boot=boot: boot[0]), \
                    patch.object(module, "process_ticks", side_effect=lambda value, ticks=ticks: ticks[value]), \
                    patch.object(module, "shell_properties", side_effect=lambda _, pid=pid: properties(MainPID=str(pid[0]))), \
                    patch.object(module, "control_center_connection", return_value=object()), \
                    patch.object(module, "control_center_pid", side_effect=lambda _, pid=pid: pid[0]), \
                    patch.object(module, "control_center_running", side_effect=lambda _, owner=owner: owner[0]), \
                    patch.object(module.time, "time_ns", side_effect=lambda realtime=realtime: realtime[0]):
                with module.checkpoint(env, surface) as saved:
                    saved.record(module.source_generation(surface), 100, 41)
                checkpoint_path = root / ("hyperlab-resident-" + surface + ".json")
                before = checkpoint_path.read_bytes()
                code.write_text("new code")
                realtime[0] += step * 1_000_000_000
                # Installation is unchanged on retry, and realtime has stepped.
                with patch.object(module, "replace_shell", side_effect=RuntimeError("refresh failed")), \
                        patch.object(module.subprocess, "run", side_effect=RuntimeError("quit failed")):
                    refused(lambda function=function, env=env: function(env), "clock step hid a stale resident")
                require(checkpoint_path.read_bytes() == before, "failed refresh advanced generation")
                with patch.object(module, "replace_shell", side_effect=refreshed), \
                        patch.object(module.subprocess, "run", side_effect=refreshed):
                    require(function(env)["changed"] is True, "clock-step retry lost installed update")
                owner[0] = True  # A later normal open loads the installed GTK code.
                with patch.object(module, "replace_shell") as replace, patch.object(module.subprocess, "run") as run:
                    require(function(env)["changed"] is False, "clock-step second pass refreshed again")
                    replace.assert_not_called()
                    run.assert_not_called()


def checkpoint_contract(module: Any, directory: Path) -> None:
    runtime = directory / "checkpoint-runtime"
    runtime.mkdir(mode=0o700)
    env = {"XDG_RUNTIME_DIR": str(runtime)}
    ticks = [50]
    for surface in ("quickshell", "control-center"):
        path = runtime / ("hyperlab-resident-" + surface + ".json")
        with patch.object(module, "boot_ticks", return_value=200), \
                patch.object(module, "process_ticks", side_effect=lambda _: ticks[0]):
            with module.checkpoint(env, surface) as saved:
                require(not saved.current("a" * 64, 41), "unknown resident assumed current")
                saved.record("a" * 64, 100, 41)
                ticks[0] = 60
                require(not saved.current("a" * 64, 41), "reused PID accepted as recorded resident")
                ticks[0] = 50
            for step in (-3_600_000_000_000, 3_600_000_000_000):
                with patch.object(module.time, "time_ns", return_value=step):
                    with module.checkpoint(env, surface) as saved:
                        require(saved.current("a" * 64, 41), "clock step invalidated known resident")
                        require(not saved.current("b" * 64, 41), "clock step hides changed source")
                    # Unchanged retries of the installed new generation stay stale.
                    with module.checkpoint(env, surface) as saved:
                        require(not saved.current("b" * 64, 41), "unchanged retry forgot stale generation")
            with module.checkpoint(env, surface) as saved:
                saved.record("b" * 64, 100)
                require(not saved.current("b" * 64, 41), "older resident crossed checkpoint boundary")
                ticks[0] = 110
                require(saved.current("b" * 64, 42), "new owner did not inherit installed generation")
                saved.state["boot_id"] = "00000000-0000-0000-0000-000000000000"
                require(not saved.current("b" * 64, 42), "different boot reused checkpoint")
            ticks[0] = 50
            original = path.read_bytes()
            for invalid in (original.replace(b'"boundary": 100', b'"boundary": 100, "boundary": 100'),
                            b'{"boot_id":"x","boot_id":"y"}', b'{"unexpected":true}',
                            b'null', b'{', original.replace(b'"boundary": 100', b'"boundary": 999999')):
                path.write_bytes(invalid)
                refused(lambda surface=surface: open_checkpoint(module, env, surface), "invalid checkpoint accepted")
            path.write_bytes(original + b" " * 9000)
            refused(lambda surface=surface: open_checkpoint(module, env, surface), "oversized checkpoint accepted")
            path.write_bytes(original)
            path.chmod(0o644)
            refused(lambda surface=surface: open_checkpoint(module, env, surface), "public checkpoint accepted")
            path.chmod(0o600)
            real = path.rename(path.with_suffix(".real"))
            path.symlink_to(real)
            refused(lambda surface=surface: open_checkpoint(module, env, surface), "redirected checkpoint accepted")
            path.unlink()
            os.link(real, path)
            refused(lambda surface=surface: open_checkpoint(module, env, surface), "hardlinked checkpoint accepted")
            path.unlink()
            real.rename(path)
            with module.checkpoint(env, surface):
                refused(lambda surface=surface: open_checkpoint(module, env, surface), "concurrent reconciliation accepted")


def open_checkpoint(module: Any, env: dict[str, str], surface: str) -> None:
    with module.checkpoint(env, surface):
        pass


def replacement_contract(module: Any, directory: Path) -> None:
    env = {"XDG_RUNTIME_DIR": "/private"}
    events = []
    paused = Mock()
    paused.terminate.side_effect = lambda: events.append("kill")

    @contextmanager
    def pause(*args: Any) -> Any:
        events.append("stop")
        try:
            yield paused
        finally:
            events.append("leave")

    def reload(argv: list[str], **kwargs: Any) -> None:
        require(argv == ["/usr/bin/systemctl", "--user", "daemon-reload"], "unsafe refresh command")
        require(kwargs == {"check": True, "timeout": 30, "env": env}, "refresh failure/deadline lost")
        events.append("reload")

    def wait_idle(state: Any) -> None:
        require(events == ["reload"], "idle waiting must precede the shell pause")
        events.append("idle")

    def inspect(state: Any) -> list[int]:
        require(events == ["reload", "idle", "stop"], "final inspection did not prevent launches")
        events.append("inspect")
        return []

    with patch.object(module, "shell_properties", side_effect=[properties(), properties(MainPID="42")]), \
            patch.object(module, "process_ticks", return_value=50), \
            patch.object(module, "paused_shell", side_effect=pause), \
            patch.object(module, "require_idle_cgroup", side_effect=wait_idle), \
            patch.object(module, "busy_members", side_effect=inspect), \
            patch.object(module.subprocess, "run", side_effect=reload):
        require(module.replace_shell(env, properties()) == 42, "new shell identity not verified")
        require(events == ["reload", "idle", "stop", "inspect", "kill", "leave"], "unsafe refresh sequence")
    # The review's reproduction: daemon-reload introduces a busy child.
    with patch.object(module, "shell_properties", return_value=properties()), \
            patch.object(module, "process_ticks", return_value=50), \
            patch.object(module, "paused_shell", side_effect=AssertionError("busy shell reached pause")) as pause_mock, \
            patch.object(module, "require_idle_cgroup", side_effect=RuntimeError("late busy child")), \
            patch.object(module.subprocess, "run"):
        paused.reset_mock()
        refused(lambda: module.replace_shell(env, properties()), "child created during reload was killed")
        paused.terminate.assert_not_called()
        pause_mock.assert_not_called()
    for state in (properties(MainPID="99"), properties(Restart="no"),
                  properties(RestartPreventExitStatus="9"), properties(SuccessExitStatus="9"),
                  properties(NeedDaemonReload="yes"),
                  properties(ActiveState="inactive")):
        with patch.object(module, "shell_properties", return_value=state), \
                patch.object(module, "paused_shell", side_effect=AssertionError("unsafe policy reached pause")) as pause_mock, \
                patch.object(module, "process_ticks", return_value=50), patch.object(module.subprocess, "run"):
            refused(lambda: module.replace_shell(env, properties()), "unsafe effective unit policy accepted")
            pause_mock.assert_not_called()
    with patch.object(module, "shell_properties", return_value=properties()), \
            patch.object(module, "process_ticks", return_value=50), \
            patch.object(module, "paused_shell", side_effect=pause), \
            patch.object(module, "require_idle_cgroup"), \
            patch.object(module, "busy_members", return_value=[]), patch.object(module.subprocess, "run"), \
            patch.object(module.time, "monotonic", side_effect=[0, 31]):
        refused(lambda: module.replace_shell(env, properties()), "unchanged resident identity accepted")
    for started, states in ((51, [["S"], ["T"]]), (50, [["T"]])):
        with patch.object(module.os, "pidfd_open", return_value=123), \
                patch.object(module.os, "close"), \
                patch.object(module, "process_ticks", return_value=started), \
                patch.object(module, "thread_states", side_effect=states), \
                patch.object(module.signal, "pidfd_send_signal") as send:
            def enter_pause() -> None:
                with module.paused_shell(41, 50):
                    pass
            refused(enter_pause, "changed identity or already stopped shell accepted")
            send.assert_not_called()
    # No sleep or monotonic deadline is permitted while the pinned shell is stopped.
    # A busy child first seen after SIGSTOP causes an immediate, single-sample refusal.
    # An incomplete stop resumes the shell first; only then may the retry delay run.
    for outcome in ("idle", "late-busy", "late-stop", "never-stops", "identity-changed", "body-incomplete"):
        stop_refresh_case(module, outcome)


def stop_refresh_case(module: Any, outcome: str) -> None:
    env = {"XDG_RUNTIME_DIR": "/private"}
    incomplete = "Shell did not stop every thread; reapply"
    signals: list[tuple[int, int]] = []
    stopped = [False]
    clock = [0.0]
    waits: list[float] = []
    samples: list[bool] = []
    pauses = [0]
    tick_reads = [0]

    def reload(argv: list[str], **kwargs: Any) -> None:
        require(argv == ["/usr/bin/systemctl", "--user", "daemon-reload"], "unsafe refresh command")

    def send_signal(descriptor: int, sent: int) -> None:
        signals.append((descriptor, sent))
        stopped[0] = sent == signal.SIGSTOP

    def paused_clock() -> float:
        require(not stopped[0], "sleep or monotonic wait while the shell is paused")
        return clock[0]

    def paused_sleep(seconds: float) -> None:
        require(not stopped[0], "sleep or monotonic wait while the shell is paused")
        waits.append(seconds)
        clock[0] += seconds

    def members(state: Any) -> list[int]:
        samples.append(stopped[0])
        if stopped[0] and outcome == "body-incomplete":
            raise module.IncompleteStop(incomplete)
        return [99] if stopped[0] and outcome == "late-busy" else []

    def thread_sample(pid: int) -> list[str]:
        require(pid == 41, "thread sample changed the pinned shell")
        if not stopped[0]:
            return ["S", "S"]
        pauses[0] += 1
        require(pauses[0] <= 1000, "incomplete stop was retried without a deadline")
        partial = outcome == "never-stops" or (outcome in ("late-stop", "identity-changed") and pauses[0] == 1)
        return ["T", "S"] if partial else ["T", "T"]

    def ticks(pid: int) -> int:
        tick_reads[0] += 1
        return 51 if outcome == "identity-changed" and tick_reads[0] > 2 else 50

    error: BaseException | None = None
    result = None
    with patch.object(module.os, "pidfd_open", return_value=123) as pin, \
            patch.object(module.os, "close") as close, \
            patch.object(module, "process_ticks", side_effect=ticks), \
            patch.object(module, "thread_states", side_effect=thread_sample) as threads, \
            patch.object(module, "shell_properties", side_effect=[properties(), properties(MainPID="42")]), \
            patch.object(module, "busy_members", side_effect=members), \
            patch.object(module.subprocess, "run", side_effect=reload), \
            patch.object(module.time, "monotonic", side_effect=paused_clock), \
            patch.object(module.time, "sleep", side_effect=paused_sleep), \
            patch.object(module.signal, "pidfd_send_signal", side_effect=send_signal):
        try:
            result = module.replace_shell(env, properties())
        except (RuntimeError, OSError) as exc:
            error = exc
    stop, resume, kill = (123, signal.SIGSTOP), (123, signal.SIGCONT), (123, signal.SIGKILL)
    attempts = pin.call_count
    require(pin.call_args_list == [((41,),)] * attempts and close.call_count == attempts,
            "every pause must pin the same shell and close its descriptor")
    # A changed identity is refused before that pause samples any thread.
    require(threads.call_count == 2 * attempts - (2 if outcome == "identity-changed" else 0),
            "stopped threads must be checked once per pause without polling")
    if outcome in ("idle", "late-stop"):
        require(error is None and result == 42, "shell did not refresh after a complete stop")
    else:
        require(error is not None and result is None, "late child, running thread or changed shell was killed")
    expected = {
        "idle": ([stop, kill], [False, True], []),
        "late-busy": ([stop, resume], [False, True], []),
        "late-stop": ([stop, resume, stop, kill], [False, False, True], [0.05]),
        "identity-changed": ([stop, resume], [False, False], [0.05]),
        "body-incomplete": ([stop, resume], [False, True], []),
    }
    if outcome == "never-stops":
        require(str(error) == incomplete, "persistent incomplete stop did not report itself")
        require(attempts >= 2 and signals == [stop, resume] * attempts,
                "incomplete stop was not resumed before every retry")
        require(samples == [False] * attempts, "running threads reached the paused cgroup inspection")
        require(waits == [0.05] * (attempts - 1) and abs(sum(waits) - 10) < 0.1,
                "incomplete stop retry was not bounded by its ten-second deadline")
        return
    signals_expected, samples_expected, waits_expected = expected[outcome]
    require(signals == signals_expected,
            "paused shell resumed before termination or not resumed on refusal")
    require(samples == samples_expected,
            "every pause needs a live idle inspection and one paused cgroup inspection")
    require(waits == waits_expected, "only an incomplete stop may be retried, once resumed")
    if outcome == "body-incomplete":
        require(str(error) == incomplete, "paused inspection failure was changed")


@contextmanager
def retry_inert_pause(pause: Any, pid: int, started: int) -> Iterator[Any]:
    """Retry only incomplete context entry, with the inert process resumed."""
    deadline = time.monotonic() + 5
    with ExitStack() as stack:
        while True:
            try:
                process = stack.enter_context(pause(pid, started))
            except RuntimeError as exc:
                if str(exc) != "Shell did not stop every thread; reapply":
                    raise
                if time.monotonic() >= deadline:
                    raise AssertionError("inert process never completed its stop") from exc
                time.sleep(0.01)
            else:
                break
        yield process


def inert_pause_retry_contract() -> None:
    for outcome in ("delayed", "exhausted", "other-entry", "os-entry", "body"):
        inert_pause_retry_case(outcome)


def inert_pause_retry_case(outcome: str) -> None:
    incomplete = "Shell did not stop every thread; reapply"
    attempts = 0
    bodies = 0
    paused = False
    marker = object()
    events = []

    @contextmanager
    def pause(pid: int, started: int) -> Iterator[object]:
        nonlocal attempts, paused
        require((pid, started) == (41, 50), "retry changed the pinned identity")
        attempts += 1
        require(attempts <= 2, "incomplete stop was not bounded")
        paused = True
        events.append("stop")
        try:
            if outcome == "exhausted" or (outcome == "delayed" and attempts == 1):
                raise RuntimeError(incomplete)
            if outcome == "other-entry":
                raise RuntimeError("Shell identity changed or was already stopped")
            if outcome == "os-entry":
                raise ProcessLookupError("inert process exited")
            yield marker
        finally:
            paused = False
            events.append("resume")

    ticks = iter([0, 5 if outcome == "exhausted" else 1])

    def clock() -> float:
        require(not paused, "retry deadline read while the inert process is paused")
        return next(ticks)

    def wait(seconds: float) -> None:
        require(not paused, "retry slept before resuming the inert process")
        require(seconds == 0.01, "unexpected inert retry delay")
        events.append("wait")

    error = None
    with patch.object(time, "monotonic", side_effect=clock), \
            patch.object(time, "sleep", side_effect=wait):
        try:
            with retry_inert_pause(pause, 41, 50) as process:
                bodies += 1
                require(process is marker, "retry did not yield the paused process")
                if outcome == "body":
                    raise RuntimeError(incomplete)
        except (RuntimeError, OSError, AssertionError) as exc:
            error = exc
    if outcome == "delayed":
        require(error is None and attempts == 2 and bodies == 1,
                "incomplete stop was not retried to a successful pause")
        require(events == ["stop", "resume", "wait", "stop", "resume"],
                "inert retry did not wait between resumed attempts")
    else:
        expected = {
            "exhausted": (AssertionError, "inert process never completed its stop"),
            "other-entry": (RuntimeError, "Shell identity changed or was already stopped"),
            "os-entry": (ProcessLookupError, "inert process exited"),
            "body": (RuntimeError, incomplete),
        }[outcome]
        require(type(error) is expected[0] and str(error) == expected[1],
                "retry swallowed or changed a non-retryable failure")
        require(attempts == 1 and bodies == (1 if outcome == "body" else 0),
                "retry repeated a body failure or unrelated entry failure")
        require(events == ["stop", "resume"], "failure retried or left the inert process paused")


def inert_replacement_contract(module: Any, directory: Path) -> None:
    env = {"XDG_RUNTIME_DIR": "/private"}
    # A real inert launcher is asked to fork AFTER the final inspection.
    # SIGSTOP prevents that request executing before the pinned SIGKILL.
    marker = directory / "late-child-ran"
    program = ("import pathlib, subprocess, sys\nprint('ready', flush=True)\n"
               "input()\nsubprocess.run([sys.executable, '-c', "
               "'import pathlib, sys; pathlib.Path(sys.argv[1]).touch()', sys.argv[1]], check=True)\n")
    with subprocess.Popen([sys.executable, "-c", program, str(marker)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as launcher:
        require(launcher.stdout.readline().strip() == "ready", "inert launcher did not start")
        try:
            started = module.process_ticks(launcher.pid)
            with retry_inert_pause(module.paused_shell, launcher.pid, started) as process:
                require(all(state == "T" for state in module.thread_states(launcher.pid)), "launcher not stopped")
                launcher.stdin.write("launch\n")
                launcher.stdin.flush()
                process.terminate()
            launcher.wait(timeout=5)
            require(not marker.exists(), "non-observer appeared after the final inspection")
        finally:
            if launcher.poll() is None:
                launcher.kill()
                launcher.wait(timeout=5)
    # Refusal resumes the shell and leaves an existing unrelated process alive.
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as child, \
            subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as shell:
        try:
            samples = []

            def members(state: Any) -> list[int]:
                stopped = all(state == "T" for state in module.thread_states(shell.pid))
                samples.append(stopped)
                return [child.pid] if stopped else []

            pause = module.paused_shell

            with patch.object(module, "busy_members", side_effect=members), \
                    patch.object(module, "shell_properties", return_value=properties(MainPID=str(shell.pid))), \
                    patch.object(module, "paused_shell",
                                 side_effect=lambda pid, started: retry_inert_pause(pause, pid, started)), \
                    patch.object(module.subprocess, "run"):
                try:
                    module.replace_shell(env, properties(MainPID=str(shell.pid)))
                except RuntimeError as exc:
                    name = Path(f"/proc/{child.pid}/comm").read_text().strip()
                    require(str(exc) == f"Shell refresh refused: shell children [{child.pid} {name}] appeared "
                            "before the pause. Close the Machine connections and applications opened from "
                            "the shell, or let them finish, then reapply.",
                            "busy-child fixture refused before its paused cgroup inspection")
                else:
                    raise AssertionError("existing non-observer was killed")
            require(samples == [False, True], "busy-child fixture missed the paused cgroup inspection")
            require(child.poll() is None and "T" not in module.thread_states(shell.pid),
                    "busy refusal killed a child or left shell stopped")
        finally:
            child.terminate()
            shell.terminate()
            child.wait(timeout=5)
            shell.wait(timeout=5)


def restart_wait_contract(module: Any) -> None:
    """systemd may still name the killed shell after its process is gone."""
    env = {"XDG_RUNTIME_DIR": "/private"}
    program = [sys.executable, "-c", "import time; time.sleep(30)"]
    # Real processes: the second answer still names the killed shell, which is
    # reaped before its identity can be read. The third names the new shell.
    with subprocess.Popen(program) as shell, subprocess.Popen(program) as replacement:
        try:
            answers = []

            def answer(_: Any) -> dict[str, str]:
                answers.append(len(answers))
                if len(answers) == 2:
                    require(shell.wait(timeout=5) == -signal.SIGKILL, "the old shell was not killed")
                    require(not Path(f"/proc/{shell.pid}").exists(), "the old shell was not reaped")
                return properties(MainPID=str(shell.pid if len(answers) <= 2 else replacement.pid))

            with patch.object(module, "shell_properties", side_effect=answer), \
                    patch.object(module, "busy_members", return_value=[]), \
                    patch.object(module.subprocess, "run"):
                result = module.replace_shell(env, properties(MainPID=str(shell.pid)))
            require(result == replacement.pid and len(answers) == 3,
                    "an exited shell process was taken for the new one")
            require(replacement.poll() is None, "the new shell was signalled")
        finally:
            for process in (shell, replacement):
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)

    def wait(ticks: Any) -> tuple[int | None, BaseException | None, float]:
        clock = [0.0]
        reads = [0]

        def read(pid: int) -> int:
            reads[0] += 1
            require(reads[0] <= 1000, "the wait for the new shell has no deadline")
            return 50 if reads[0] == 1 else ticks(reads[0])

        def sleep(seconds: float) -> None:
            clock[0] += seconds

        with patch.object(module, "shell_properties", return_value=properties()), \
                patch.object(module, "paused_shell"), patch.object(module, "require_idle_cgroup"), \
                patch.object(module, "busy_members", return_value=[]), \
                patch.object(module, "process_ticks", side_effect=read), \
                patch.object(module.subprocess, "run"), \
                patch.object(module.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(module.time, "sleep", side_effect=sleep):
            try:
                return module.replace_shell(env, properties()), None, clock[0]
            except (RuntimeError, OSError) as exc:
                return None, exc, clock[0]

    # The process can also go between opening its stat file and reading it.
    for gone in (FileNotFoundError(2, "gone"), ProcessLookupError(3, "gone")):
        def exits_once(read: int, gone: OSError = gone) -> int:
            if read == 2:
                raise gone
            return 60

        result, error, _ = wait(exits_once)
        require(result == 41 and error is None, f"one exited process ended the wait: {error!r}")

        def always_gone(read: int, gone: OSError = gone) -> int:
            raise gone

        result, error, waited = wait(always_gone)
        require(result is None and str(error) == "Shell did not restart with a new resident identity"
                and abs(waited - 30) < 0.2, f"a shell that never returns is not its own refusal: {error!r}")
    # Only an exited process is asked for again; any other failure is final.
    for failure in (RuntimeError("Resident process is redirected or belongs to another user"),
                    PermissionError(13, "denied")):
        def unreadable(read: int, failure: Exception = failure) -> int:
            raise failure

        result, error, waited = wait(unreadable)
        require(result is None and error is failure and waited == 0,
                f"an unsafe process identity was asked for again: {error!r}")


def delayed_stop_contract(module: Any, directory: Path) -> None:
    """Signal submission need not stop a real process before its next sample."""
    send = module.signal.pidfd_send_signal
    states = module.thread_states
    delayed: set[int] = set()
    pending = False
    signals: dict[int, list[int]] = {}
    current_pid = 0

    def send_signal(descriptor: int, sent: int) -> None:
        nonlocal pending
        signals.setdefault(current_pid, []).append(sent)
        if sent == signal.SIGSTOP and current_pid not in delayed:
            delayed.add(current_pid)
            pending = True
        send(descriptor, sent)

    def sample(pid: int) -> list[str]:
        nonlocal pending, current_pid
        current_pid = pid
        if pending:
            pending = False
            return ["S"]
        return states(pid)

    with patch.object(module.signal, "pidfd_send_signal", side_effect=send_signal), \
            patch.object(module, "thread_states", side_effect=sample):
        inert_replacement_contract(module, directory)
    require(len(delayed) == 2 and len(signals) == 2, "delayed stopping did not reach both real fixtures")
    # The launcher runs first. Real scheduling may add incomplete-stop retries.
    launcher, busy = signals.values()
    launcher_stops = launcher.count(signal.SIGSTOP)
    busy_stops = busy.count(signal.SIGSTOP)
    require(launcher_stops >= 2 and launcher == [signal.SIGSTOP, signal.SIGCONT] * (launcher_stops - 1)
            + [signal.SIGSTOP, signal.SIGKILL],
            "launcher signal sequence resumed after termination or missed retry cleanup")
    require(busy_stops >= 2 and busy == [signal.SIGSTOP, signal.SIGCONT] * busy_stops,
            "busy-child signal sequence did not resume every stop")


def review_regressions(module: Any, directory: Path) -> None:
    checkout = directory / "checkout"
    (checkout / "tools").mkdir(parents=True)
    (checkout / "tools/surface_provenance.py").write_text("resolver")
    pointer = directory / "checkout-pointer"
    pointer.write_text(str(checkout) + "\n")
    argv = ("/usr/bin/python3", "-I", "-B", str(checkout / "tools/surface_provenance.py"),
            "--repo", str(checkout), "--proc-root", "/proc", "stream", "--registry",
            f"/run/user/{os.getuid()}/hyperlab/surface-provenance.json")
    with patch.object(module, "CHECKOUT_POINTER", pointer):
        require(module.resident_observer(argv), "actual post-exec provenance resolver rejected")
        for index in range(len(argv)):
            changed = tuple("unreviewed" if offset == index else value for offset, value in enumerate(argv))
            require(not module.resident_observer(changed), "arbitrary resolver argv accepted")
        pointer.write_text(str(checkout) + "\n" + str(checkout) + "\n")
        refused(lambda: module.resident_observer(argv), "duplicated checkout pointer accepted")
        pointer.write_text(str(checkout) + "\n")
        resolver = checkout / "tools/surface_provenance.py"
        resolver.rename(resolver.with_suffix(".real"))
        resolver.symlink_to(resolver.with_suffix(".real"))
        refused(lambda: module.resident_observer(argv), "redirected resolver accepted")
        resolver.unlink()
        resolver.with_suffix(".real").rename(resolver)
    plays = yaml.safe_load((ROOT / "playbooks/v1-host.yml").read_text())
    require(any("tasks" in play and any(task.get("name") == SHELL_NOTICE
                for task in play["tasks"]) for play in plays),
            "unit deployment needs a final reconciliation in the same apply")


def main() -> int:
    tasks, handlers = deployment_contract()
    module = load_refresh()
    with tempfile.TemporaryDirectory(prefix="shell-refresh-") as temporary:
        directory = Path(temporary)
        review_regressions(module, directory)
        preflight_contract(module)
        outdated_record_contract(module, directory)
        symlinked_checkout_contract(module, directory / "symlinked-checkouts")
        runtime_contract(module, directory)
        refresh_contract(module)
        state_contract(module, directory)
        checkpoint_contract(module, directory)
        clock_step_contract(module, directory)
        replacement_contract(module, directory)
        inert_pause_retry_contract()
        inert_replacement_contract(module, directory)
        restart_wait_contract(module)
        delayed = directory / "delayed-stop"
        delayed.mkdir()
        delayed_stop_contract(module, delayed)
        gtk_transport_contract(module)
        ansible_contract(tasks, handlers, directory)
        preflight_ansible_contract(read_tasks(COMMON), directory)
    print("Shell reload after apply contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
