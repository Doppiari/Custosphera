#!/usr/bin/env python3
"""Structural contracts for the operator-facing playbook hierarchy.

The v1 host target, playbooks/v1-host.yml, is followed through its real
imports: the closure is lab.yml's, then the Hyprland component, then the
VFIO sleep guard, each once. Its Hyprland import arms the existing
managed-session lifecycle opt-in, and the installed Ansible engine
evaluates the role tasks with the play's effective variables to prove the
managed session catalog, both session targets and the Quickshell coupling
are staged. A single exact reconciliation play follows final deployment. No task runs and no host is contacted.

The foundation checks the storage before it changes how the computer starts.
Ansible's own listing of playbooks/foundation.yml must show every task of
bootstrap_storage before the first task of vfio_boot, every role of the play
once and in the play's order, each brick_guard just before the brick it
names, and each brick after the bricks it requires. The engine then evaluates
the conditions of bootstrap_storage with the play's own variables: what runs
in the validate operation only reads, except the brick record and its
directory, and no failure of it is ignored. The roles before the boot step
name no boot file in a task that can write. Tasks in rescue and always
sections count like any other.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
V1_HOST = "playbooks/v1-host.yml"
FOUNDATION = "playbooks/foundation.yml"
# The storage check comes before vfio_boot, the first role that writes below
# /boot: a disk the installer did not prepare is refused before the boot
# entries, the initramfs configuration and the default entry are touched.
# base, hardware_probe and kvm_host have run by then, and what they set up
# stays.
FOUNDATION_ROLES = [
    "base",
    "hardware_probe",
    "kvm_host",
    "brick_guard",
    "bootstrap_storage",
    "vfio_boot",
    "network_domains",
    "lab_isolation",
    "gpu_handoff",
    "brick_guard",
    "image_store",
]
# Modules that cannot change the host, whatever their arguments.
READ_ONLY_ACTIONS = {"assert", "stat", "set_fact"}
# What decides how the computer starts: the ESP, and the tools and settings
# that build the early boot image or install a kernel or a loader.
BOOT_FILES = re.compile(r"(?<![\w.-])/boot(?![\w-])|mkinitcpio|dracut|bootctl|kernel-install")
LIFECYCLE = "host_desktop_hyprland_session_lifecycle_enabled"
# Keys a play in the followed closure may carry. A play with tasks,
# pre_tasks, post_tasks or handlers could hide a role from this closure.
PLAY_KEYS = {"name", "hosts", "become", "gather_facts", "roles", "vars"}
IMPORT_KEYS = {"name", "import_playbook", "vars"}

# One explicit post-deployment boundary; all other inline tasks remain refused.
RESIDENT_REFRESH_PLAY = {
    "name": "Reconcile the resident shell after all desktop deployment",
    "hosts": "hypervisor", "become": True, "gather_facts": False,
    "tasks": [{
        "name": "Refresh the running HyperLab shell", "tags": ["hyperlab_provenance"],
        "become": True, "become_user": "{{ admin_user }}",
        "ansible.builtin.script": {
            "cmd": "{{ playbook_dir }}/../roles/host_desktop_common/handlers/refresh.py quickshell",
            "executable": "/usr/bin/python"},
        "register": "host_desktop_common_final_resident_refresh",
        "changed_when": "host_desktop_common_final_resident_refresh.rc == 0"
                        " and (host_desktop_common_final_resident_refresh.stdout | from_json).changed",
        "when": "not ansible_check_mode"}],
}


class UniqueKeyLoader(yaml.SafeLoader):
    """A duplicated key would shadow an import or an opt-in silently."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        self.flatten_mapping(node)
        keys: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in keys:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate YAML key {key!r}", key_node.start_mark
                )
            keys.add(key)
        return super().construct_mapping(node, deep=deep)


class ImportRefused(AssertionError):
    """The playbook closure cannot be established from its source."""


@dataclass
class Closure:
    files: list[str] = field(default_factory=list)
    # (role name, role entry vars, import vars in force, defining file)
    roles: list[tuple[str, dict[str, Any], dict[str, Any], str]] = field(default_factory=list)


def load_yaml(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def playbook_closure(root: Path, entry: str) -> Closure:
    """Follow import_playbook from ``entry``; refuse anything ambiguous.

    Imports are plain relative names inside the entry's directory. A
    missing, escaping, absolute, templated, symlinked, repeated or cyclic
    import is a refusal, as is a play the closure could not see into.
    """
    base = (root / entry).parent.resolve(strict=True)
    closure = Closure()

    def resolve(directory: Path, raw: Any, source: str) -> Path:
        if not isinstance(raw, str) or not raw or "{{" in raw or "{%" in raw:
            raise ImportRefused(f"{source}: import is not a plain file name: {raw!r}")
        if os.path.isabs(raw):
            raise ImportRefused(f"{source}: absolute import {raw!r}")
        lexical = Path(os.path.normpath(directory / raw))
        if not lexical.is_relative_to(base):
            raise ImportRefused(f"{source}: import {raw!r} escapes {base.name}/")
        if not lexical.exists() and not lexical.is_symlink():
            raise ImportRefused(f"{source}: import {raw!r} does not exist")
        try:
            real = lexical.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ImportRefused(f"{source}: import {raw!r} cannot be resolved: {exc}") from exc
        if real != lexical:
            raise ImportRefused(f"{source}: import {raw!r} is redirected by a symlink")
        if not lexical.is_file():
            raise ImportRefused(f"{source}: import {raw!r} is not a regular file")
        return lexical

    def visit(path: Path, inherited: dict[str, Any], stack: tuple[Path, ...]) -> None:
        label = path.relative_to(base).as_posix()
        if path in stack:
            raise ImportRefused(f"{label}: cyclic import")
        if label in closure.files:
            raise ImportRefused(f"{label}: imported twice")
        closure.files.append(label)
        try:
            plays = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ImportRefused(f"{label}: unreadable playbook: {exc}") from exc
        if not isinstance(plays, list) or not plays:
            raise ImportRefused(f"{label}: a playbook is a non-empty list of plays")
        for play in plays:
            if not isinstance(play, dict):
                raise ImportRefused(f"{label}: a play is a mapping")
            local = play.get("vars", {})
            if not isinstance(local, dict):
                raise ImportRefused(f"{label}: play vars are not a mapping")
            scope = {**inherited, **local}
            if "import_playbook" in play:
                if set(play) - IMPORT_KEYS:
                    raise ImportRefused(f"{label}: import carries {sorted(set(play) - IMPORT_KEYS)}")
                child = resolve(path.parent, play["import_playbook"], label)
                visit(child, scope, (*stack, path))
                continue
            if label == "v1-host.yml" and play == RESIDENT_REFRESH_PLAY:
                continue
            if set(play) - PLAY_KEYS:
                raise ImportRefused(f"{label}: play carries {sorted(set(play) - PLAY_KEYS)}")
            entries = play.get("roles")
            if not isinstance(entries, list) or not entries:
                raise ImportRefused(f"{label}: play has no role list")
            for entry_value in entries:
                name = role_name(entry_value)
                entry_vars = entry_value.get("vars", {}) if isinstance(entry_value, dict) else {}
                closure.roles.append((name, entry_vars, scope, label))

    entry_path = root / entry
    if entry_path.is_symlink() or not entry_path.is_file():
        raise ImportRefused(f"{entry}: entrypoint is not a regular file")
    visit(base / entry_path.name, {}, ())
    return closure


def role_name(entry: Any) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return str(entry.get("role"))
    raise AssertionError(f"unexpected role entry: {entry!r}")


def test_foundation_is_the_complete_headless_host_target() -> None:
    plays = load_yaml("playbooks/foundation.yml")
    assert len(plays) == 1
    play = plays[0]
    assert play["hosts"] == "hypervisor"
    # ignore_errors, force_handlers and the like change what a refusal does.
    assert set(play) <= PLAY_KEYS, f"the foundation play carries {sorted(set(play) - PLAY_KEYS)}"
    roles = [role_name(entry) for entry in play["roles"]]
    assert roles == FOUNDATION_ROLES, roles
    assert "host_desktop_sway" not in roles and "looking_glass" not in roles
    assert "guest" not in roles and "image_factory" not in roles


def listed_tasks(entry: str) -> list[tuple[str, str]]:
    """What Ansible itself says ``entry`` would run: (role, task), in order.

    ``ansible-playbook --list-tasks`` loads the playbook, its roles and its
    static imports, connects to nothing and runs nothing. A task that
    includes another role by name is listed without a role; it belongs to
    the role whose tasks it follows. A line this cannot read is a refusal.
    """
    result = subprocess.run(
        ["ansible-playbook", "--list-tasks", "-i", "inventory.ini", entry],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )
    assert result.returncode == 0, f"{entry} cannot be listed: {result.stderr}"
    lines = result.stdout.splitlines()
    assert lines.count("    tasks:") == 1, f"{entry} does not list exactly one play"
    listing: list[tuple[str, str]] = []
    for line in lines[lines.index("    tasks:") + 1:]:
        if not line.strip():
            continue
        assert line.startswith("      ") and line.count("\tTAGS: [") == 1, f"unreadable listing line: {line!r}"
        name = line[6:].partition("\tTAGS: [")[0]
        role, separator, task = name.partition(" : ")
        if separator and (ROOT / "roles" / role).is_dir():
            listing.append((role, task))
            continue
        assert listing, f"{name!r} is listed before any role"
        listing.append((listing[-1][0], name))
    assert listing, f"{entry} lists no task"
    return listing


def role_runs(listing: list[tuple[str, str]]) -> list[str]:
    """The roles of a listing in order, one name per unbroken run of tasks."""
    runs: list[str] = []
    for role, _ in listing:
        if not runs or runs[-1] != role:
            runs.append(role)
    return runs


def test_foundation_checks_storage_before_the_boot_entries() -> None:
    listing = listed_tasks(FOUNDATION)
    storage = [index for index, (role, _) in enumerate(listing) if role == "bootstrap_storage"]
    boot = [index for index, (role, _) in enumerate(listing) if role == "vfio_boot"]
    assert storage and boot, "the listing lost the storage check or the boot step"
    late = [listing[index][1] for index in storage if index > boot[0]]
    assert not late, f"the boot entries are written before the storage check ends: {late}"
    # The validation and the record of it are both part of the check.
    names = [listing[index][1] for index in storage]
    assert "Validate declared topology against the mounted source and fsroot" in names, names
    assert names[-1] == "Record that the bootstrap_storage brick is available", names
    # A condition or a tag on the entry could skip the check and keep the boot step.
    entries = load_yaml(FOUNDATION)[0]["roles"]
    assert [entry for entry in entries if role_name(entry) == "bootstrap_storage"] == ["bootstrap_storage"], (
        "the storage check is not one unconditional role of the play"
    )


def test_foundation_listing_keeps_each_guard_before_its_brick() -> None:
    entries = load_yaml(FOUNDATION)[0]["roles"]
    runs = role_runs(listed_tasks(FOUNDATION))
    # Ansible lists every role the play names, in the play's order.
    assert runs == [role_name(entry) for entry in entries], runs
    bricks = [name for name in runs if name != "brick_guard"]
    assert len(bricks) == len(set(bricks)), f"a role is repeated: {bricks}"
    assert sorted(bricks) == sorted(name for name in FOUNDATION_ROLES if name != "brick_guard"), (
        f"a role is lost or added: {bricks}"
    )
    guarded: list[str] = []
    for index, entry in enumerate(entries):
        if role_name(entry) != "brick_guard":
            continue
        assert index + 1 < len(runs), "a guard is the last role of the play"
        assert entry == {"role": "brick_guard", "vars": {"brick_guard_brick": runs[index + 1]}}, (
            f"a guard does not come just before the brick it guards: {entry!r} before {runs[index + 1]}"
        )
        guarded.append(runs[index + 1])
    assert guarded == ["bootstrap_storage", "image_store"], guarded
    # A guard refuses a brick whose prerequisites did not land earlier.
    requires = load_yaml("group_vars/all/bricks.yml")["brick_requires"]
    for index, name in enumerate(runs):
        if name == "brick_guard":
            continue
        early = [need for need in requires[name] if need not in runs[:index]]
        assert not early, f"{name} runs before {early}, which it requires"


def test_lab_adds_only_the_interactive_host_layer() -> None:
    plays = load_yaml("playbooks/lab.yml")
    assert plays[0]["name"] == "Assemble the headless foundation first"
    assert plays[0]["import_playbook"] == "foundation.yml"
    assert plays[1]["hosts"] == "hypervisor"
    role_entries = plays[1]["roles"]
    roles = [role_name(entry) for entry in role_entries]

    assert roles == [
        "host_desktop_common",
        "brick_guard",
        "host_desktop_sway",
        "brick_guard",
        "looking_glass",
    ]

    assert (
        role_entries[1]["role"] == "brick_guard"
        and role_entries[1]["vars"]["brick_guard_brick"]
        == "host_desktop_sway"
    )

    assert (
        role_entries[3]["role"] == "brick_guard"
        and role_entries[3]["vars"]["brick_guard_brick"]
        == "looking_glass"
    )

    assert (
        roles.index("host_desktop_common")
        < roles.index("host_desktop_sway")
        < roles.index("looking_glass")
    )
    text = (ROOT / "playbooks/lab.yml").read_text(encoding="utf-8")
    assert "guest" not in text and "image_factory" not in text


def test_targeted_playbooks_remain_available() -> None:
    common = load_yaml("playbooks/host-desktop-common.yml")[0]
    host_desktop = load_yaml("playbooks/host-desktop-sway.yml")[0]
    looking_glass = load_yaml("playbooks/looking-glass.yml")[0]

    assert common["hosts"] == "hypervisor"
    assert common["roles"] == ["host_desktop_common"]

    assert host_desktop["hosts"] == "hypervisor"
    host_entries = host_desktop["roles"]
    host_roles = [role_name(entry) for entry in host_entries]

    assert host_roles == [
        "host_desktop_common",
        "brick_guard",
        "host_desktop_sway",
    ]

    assert (
        host_entries[1]["role"] == "brick_guard"
        and host_entries[1]["vars"]["brick_guard_brick"]
        == "host_desktop_sway"
    )

    assert looking_glass["hosts"] == "hypervisor"
    assert [role_name(entry) for entry in looking_glass["roles"]] == [
        "brick_guard",
        "looking_glass",
    ]


def test_operator_docs_match_the_playbook_topology() -> None:
    playbook_map = (ROOT / "docs/playbooks.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    adr = (ROOT / "docs/adr/0014-cockpit-surface.md").read_text(encoding="utf-8")
    desktop_defaults = (ROOT / "roles/host_desktop_sway/defaults/main.yml").read_text(encoding="utf-8")
    assert "`playbooks/lab.yml` imports the complete foundation" in playbook_map
    assert "`host-desktop-sway.yml` and `looking-glass.yml` playbooks remain available for focused" in playbook_map
    assert "which `lab.yml` mounts before `looking_glass`" in adr
    assert "foundation.yml keeps a recovery host blind (TTY)" in desktop_defaults
    stale_claims = (
        "lab.yml` never mounts",
        "never by lab.yml",
        "never pulled in by the base lab playbook",
    )
    current_contract = "\n".join((readme, playbook_map, adr, desktop_defaults))
    assert not any(claim in current_contract for claim in stale_claims)


WRITE_ACTIONS = {"copy", "file", "lineinfile", "template"}
# Starting, restarting or running anything during apply is outside the
# Hyprland component: it stages files and asserts, it never launches.
LAUNCH_ACTIONS = {
    "command", "shell", "raw", "script", "service", "systemd", "systemd_service", "reboot",
}
INACTIVE_ASSERT = "Keep host Hyprland configuration side-by-side and inactive"
BOUNDARY_ASSERT = "Validate the optional Host Hyprland session lifecycle boundary"
LY_KEYS = {
    "custom_sessions": "/etc/ly/hyperlab-sessions/hyprland:/etc/ly/hyperlab-sessions/sway",
    "waylandsessions": "null",
    "xsessions": "null",
    "xinitrc": "null",
    "shell": "false",
}
SESSIONS = ("hyperlab-hyprland.desktop", "hyperlab-sway.desktop")
USER_UNITS = "/etc/systemd/user"
WANTS = f"{USER_UNITS}/hyperlab-hyprland-session.target.wants"


@dataclass(frozen=True)
class Staged:
    role: str
    action: str
    dest: str
    src: str | None
    state: str | None
    line: str | None


@dataclass
class Evaluation:
    staged: list[Staged] = field(default_factory=list)
    hyprland_actions: set[str] = field(default_factory=set)
    # assert task name -> [(condition, value)]
    asserts: dict[str, list[tuple[str, bool]]] = field(default_factory=dict)
    lifecycle: list[Any] = field(default_factory=list)


_ENGINE_READY = False


def load_engine(root: Path, entry: str) -> tuple[Any, Any, Any, Any]:
    """Load ``entry`` with the installed Ansible engine: loader, variables, host, playbook.

    The playbook comes with its imports, role defaults, inventory and
    group_vars. Nothing is executed.
    """
    global _ENGINE_READY
    from ansible.inventory.manager import InventoryManager
    from ansible.parsing.dataloader import DataLoader
    from ansible.playbook import Playbook
    from ansible.plugins.loader import init_plugin_loader
    from ansible.vars.manager import VariableManager

    if not _ENGINE_READY:
        init_plugin_loader()
        _ENGINE_READY = True
    loader = DataLoader()
    loader.set_basedir(str(root))
    inventory = InventoryManager(loader=loader, sources=[str(root / "inventory.ini")])
    manager = VariableManager(loader=loader, inventory=inventory)
    host = inventory.get_host("localhost")
    assert host is not None and "hypervisor" in [g.name for g in host.get_groups()]
    playbook = Playbook.load(str(root / entry), variable_manager=manager, loader=loader)
    return loader, manager, host, playbook


def flat_tasks(blocks: list[Any]) -> Iterator[Any]:
    """Every task of ``blocks``: a rescue or an always section runs on the host too."""
    from ansible.playbook.block import Block

    for block in blocks:
        for item in (*block.block, *block.rescue, *block.always):
            if isinstance(item, Block):
                yield from flat_tasks([item])
            else:
                yield item


def with_included(engine: tuple[Any, Any, Any, Any], play: Any, task: Any) -> Iterator[Any]:
    """``task``, or behind an include the tasks a run would get from it.

    Ansible resolves an included role itself. An included task file is a
    plain name in the tasks of the role that includes it; anything else is
    a refusal, never an include left unread.
    """
    from ansible.playbook.helpers import load_list_of_blocks

    loader, manager, _, _ = engine
    action = task.action.rsplit(".", 1)[-1]
    if action == "include_role":
        blocks, _ = task.get_block_list(play=play, variable_manager=manager, loader=loader)
    elif action == "include_tasks":
        name = task.args.get("_raw_params")
        assert set(task.args) == {"_raw_params"} and isinstance(name, str) and "{" not in name and "/" not in name, (
            f"{task.get_name()}: include is not a plain file name: {task.args!r}"
        )
        assert task._role is not None, f"{task.get_name()}: an include outside a role"
        path = Path(task._role._role_path) / "tasks" / name
        assert path.is_file() and not path.is_symlink(), f"{task.get_name()}: {path} is not a regular file"
        blocks = load_list_of_blocks(
            loader.load_from_file(str(path)), play=play, parent_block=None, role=task._role,
            task_include=task, loader=loader, variable_manager=manager,
        )
    else:
        yield task
        return
    for child in flat_tasks(blocks):
        yield from with_included(engine, play, child)


def evaluate_playbook(root: Path, entry: str) -> Evaluation:
    """Evaluate host_desktop_hyprland and host_sleep_guard task inputs.

    The installed Ansible engine loads the playbook with its imports, role
    defaults, inventory and group_vars, then templates the ``when``, loop
    and arguments of every file-writing task with the variables Ansible
    gives that task. Model a real apply with the fallback palette and a
    fresh Hyprland-first Ly catalog. The managed-session contract separately
    exercises both upgrade orders. Nothing is executed.
    """
    from ansible.template import Templar

    loader, manager, host, playbook = load_engine(root, entry)
    result = Evaluation()
    for play in playbook.get_plays():
        for task in flat_tasks(play.compile()):
            role = task._role.get_name() if task._role is not None else None
            if role not in ("host_desktop_hyprland", "host_sleep_guard"):
                continue
            action = task.action.rsplit(".", 1)[-1]
            if role == "host_desktop_hyprland":
                result.hyprland_actions.add(action)
            variables = dict(manager.get_vars(play=play, host=host, task=task))
            variables["ansible_check_mode"] = False
            if role == "host_desktop_hyprland":
                result.lifecycle.append(variables[LIFECYCLE])
                variables["host_desktop_hyprland_ly_session_order"] = list(SESSIONS)
                variables["host_desktop_hyprland_active_theme"] = variables[
                    "host_desktop_hyprland_palette_fallback"
                ]
            templar = Templar(loader=loader, variables=variables)
            runs = all(templar.evaluate_conditional(condition) for condition in task.when)
            name = task.get_name().split(" : ", 1)[-1]
            if action == "assert" and name in (INACTIVE_ASSERT, BOUNDARY_ASSERT) and runs:
                that = task.args["that"]
                result.asserts[name] = [
                    (condition, bool(templar.evaluate_conditional(condition)))
                    for condition in (that if isinstance(that, list) else [that])
                ]
            if action not in WRITE_ACTIONS or not runs:
                continue
            items = templar.template(task.loop) if task.loop else [None]
            for item in items:
                args = Templar(loader=loader, variables={**variables, "item": item}).template(task.args)
                result.staged.append(
                    Staged(
                        role=role,
                        action=action,
                        dest=str(args.get("dest") or args.get("path")),
                        src=args.get("src"),
                        state=args.get("state"),
                        line=args.get("line"),
                    )
                )
    return result


def managed_lifecycle_gaps(evaluation: Evaluation) -> list[str]:
    """Why the evaluated target does not stage the managed lifecycle."""
    staged = evaluation.staged
    hypr = [item for item in staged if item.role == "host_desktop_hyprland"]
    gaps: list[str] = []

    def has(action: str, dest: str, **fields: Any) -> bool:
        return any(
            item.action == action
            and item.dest == dest
            and all(getattr(item, key) == value for key, value in fields.items())
            for item in hypr
        )

    if not evaluation.lifecycle or not all(value is True for value in evaluation.lifecycle):
        gaps.append(f"lifecycle opt-in is not a YAML true for every task: {evaluation.lifecycle!r}")
    if not has("file", "/etc/ly/hyperlab-sessions", state="directory"):
        gaps.append("managed Ly session catalog directory is not staged")
    for session in SESSIONS:
        backend = session.removeprefix("hyperlab-").removesuffix(".desktop")
        directory = f"/etc/ly/hyperlab-sessions/{backend}"
        if not has("file", directory, state="directory"):
            gaps.append(f"private directory missing for {session}")
        if not has("copy", f"{directory}/{session}", src=session):
            gaps.append(f"managed catalog does not receive {session}")
    ly_lines = {
        item.line.split(" = ", 1)[0]: item.line.split(" = ", 1)[1]
        for item in hypr
        if item.action == "lineinfile" and item.dest == "/etc/ly/config.ini" and item.line
    }
    if ly_lines != LY_KEYS:
        gaps.append(f"Ly discovery is not restricted to the managed catalog: {ly_lines!r}")
    for target in ("hyperlab-hyprland-session.target", "hyperlab-sway-session.target"):
        if not has("copy", f"{USER_UNITS}/{target}", src=target):
            gaps.append(f"session target {target} is not staged")
    if not has("copy", f"{USER_UNITS}/hyperlab-quickshell.service", src="hyperlab-quickshell.service"):
        gaps.append("the Quickshell user unit is not installed")
    if not has("file", WANTS, state="directory"):
        gaps.append("the managed Hyprland target has no wants directory")
    if not has(
        "file",
        f"{WANTS}/hyperlab-quickshell.service",
        src=f"{USER_UNITS}/hyperlab-quickshell.service",
        state="link",
    ):
        gaps.append("Quickshell is not coupled to the managed Hyprland target")
    if not has("copy", "/usr/local/bin/privatestack-session-lifecycle"):
        gaps.append("the session controller is not staged")
    for name in (INACTIVE_ASSERT, BOUNDARY_ASSERT):
        conditions = evaluation.asserts.get(name)
        if not conditions:
            gaps.append(f"{name!r} does not run")
        elif not all(value for _, value in conditions):
            gaps.append(f"{name!r} would fail: {[c for c, v in conditions if not v]!r}")
    launched = evaluation.hyprland_actions & LAUNCH_ACTIONS
    if launched:
        gaps.append(f"the Hyprland component would launch or run something: {sorted(launched)!r}")
    return gaps


def test_v1_host_composes_existing_targets_once() -> None:
    v1 = playbook_closure(ROOT, V1_HOST)
    lab = playbook_closure(ROOT, "playbooks/lab.yml")
    assert v1.files == [
        "v1-host.yml",
        "lab.yml",
        "foundation.yml",
        "host-desktop-hyprland.yml",
        "host-sleep-guard.yml",
    ], v1.files
    roles = [(name, entry_vars) for name, entry_vars, _, _ in v1.roles]
    lab_roles = [(name, entry_vars) for name, entry_vars, _, _ in lab.roles]
    assert roles == lab_roles + [
        ("brick_guard", {"brick_guard_brick": "host_desktop_hyprland"}),
        ("host_desktop_hyprland", {}),
        ("brick_guard", {"brick_guard_brick": "host_sleep_guard"}),
        ("host_sleep_guard", {}),
    ], roles
    names = [name for name, _ in roles if name != "brick_guard"]
    assert len(names) == len(set(names)), names
    # The entrypoint reuses the component playbooks and copies nothing.
    assert {source for *_, source in v1.roles} == set(v1.files[1:])
    plays = yaml.load((ROOT / V1_HOST).read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    assert plays[2] == RESIDENT_REFRESH_PLAY
    imports = [play for index, play in enumerate(plays) if index != 2]
    assert len(plays) == 4
    assert all("import_playbook" in play and set(play) <= IMPORT_KEYS for play in imports)


def test_v1_host_lifecycle_opt_in_is_scoped() -> None:
    plays = yaml.load((ROOT / V1_HOST).read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    scoped = {play["import_playbook"]: play.get("vars") for play in plays if "import_playbook" in play}
    assert scoped == {
        "lab.yml": None,
        "host-desktop-hyprland.yml": {LIFECYCLE: True},
        "host-sleep-guard.yml": None,
    }, scoped
    assert scoped["host-desktop-hyprland.yml"][LIFECYCLE] is True
    defaults = load_yaml("roles/host_desktop_hyprland/defaults/main.yml")
    assert defaults[LIFECYCLE] is False, "the opt-in must stay off by default"
    # Only the Hyprland component's play sees the opt-in; no other play in
    # the closure sets or inherits it.
    for name, _, scope, source in playbook_closure(ROOT, V1_HOST).roles:
        assert (LIFECYCLE in scope) == (source == "host-desktop-hyprland.yml"), (name, source, scope)


def test_v1_host_stages_managed_lifecycle() -> None:
    evaluation = evaluate_playbook(ROOT, V1_HOST)
    gaps = managed_lifecycle_gaps(evaluation)
    assert not gaps, gaps
    guard = {(item.action, item.dest) for item in evaluation.staged if item.role == "host_sleep_guard"}
    assert {
        ("template", "/etc/systemd/system/hyperlab-vfio-inhibit@.service"),
        ("copy", "/etc/libvirt/hooks/qemu.d/60-hyperlab-vfio-sleep-guard"),
    } <= guard, guard
    # The bare component import keeps the lifecycle off and must not pass.
    bare = managed_lifecycle_gaps(evaluate_playbook(ROOT, "playbooks/host-desktop-hyprland.yml"))
    assert any("not a YAML true" in gap for gap in bare), bare
    assert any("managed catalog does not receive" in gap for gap in bare), bare
    assert any("Quickshell is not coupled" in gap for gap in bare), bare


def test_foundation_storage_check_only_reads() -> None:
    """What bootstrap_storage runs for foundation.yml leaves the host as it was.

    The conditions are evaluated with the variables the play gives each
    task, in check mode and outside it. A condition this cannot decide
    without a result of the run is an error, never a task left out. A
    refusal that does not stop the play protects nothing, so no failure
    is ignored.
    """
    from ansible.template import Templar

    loader, manager, host, playbook = load_engine(ROOT, FOUNDATION)
    ran: list[tuple[str, str, Any, Any, dict[str, Any]]] = []
    for play in playbook.get_plays():
        for task in flat_tasks(play.compile()):
            if task._role is None or task._role.get_name() != "bootstrap_storage":
                continue
            if task.action == "meta" and task.implicit:
                continue
            variables = dict(manager.get_vars(play=play, host=host, task=task))
            assert variables["bootstrap_storage_operation"] == "validate", "foundation.yml does not only validate"
            # The engine is loaded from the repository root; a run has the playbook's directory.
            variables["playbook_dir"] = str(ROOT / "playbooks")
            runs = False
            for check_mode in (False, True):
                templar = Templar(loader=loader, variables={**variables, "ansible_check_mode": check_mode})
                runs = all(templar.evaluate_conditional(condition) for condition in task.when) or runs
            if runs:
                ran.append((task.get_name().split(" : ", 1)[-1], task.action.rsplit(".", 1)[-1], play, task, variables))

    assert ran, "the storage check runs nothing"
    writers = [
        (name, action) for name, action, *_ in ran if action not in READ_ONLY_ACTIONS | {"command", "include_role"}
    ]
    assert not writers, f"the storage validation holds a module that can write: {writers}"

    # The engine gives a task the keywords of its block, its role and its play.
    ignored = [name for name, _, _, task, _ in ran if task.ignore_errors or task.ignore_unreachable]
    assert not ignored, f"a failure of the storage check would be ignored: {ignored}"
    notifying = [name for name, _, _, task, _ in ran if task.notify]
    assert not notifying, f"the storage validation notifies a handler: {notifying}"
    # One task may not fail by itself: the attribute read, which the next task judges.
    lenient = [index for index, (*_, task, _) in enumerate(ran) if task.failed_when not in ([], None)]
    assert [ran[index][0] for index in lenient] == ["Read the VM-store NOCOW inheritance attribute"], (
        f"tasks that decide their own failure: {[ran[index][0] for index in lenient]}"
    )
    _, action, _, judge, _ = ran[lenient[0] + 1]
    assert action == "assert" and "bootstrap_storage_lsattr.rc == 0" in judge.args["that"], (
        f"the attribute read is not judged by the task after it: {judge.get_name()}"
    )

    # A command is as harmless as its argv: each one is a read that is known here.
    argvs = []
    for name, action, _, task, variables in ran:
        if action != "command":
            continue
        assert set(task.args) <= {"argv", "stdin"}, f"{name}: {sorted(task.args)}"
        never = task.changed_when if isinstance(task.changed_when, list) else [task.changed_when]
        assert never == [False], f"{name} may report a change"
        argvs.append(Templar(loader=loader, variables=variables).template(task.args["argv"]))
    guard_tool = ROOT / "tools/bootstrap_storage_guard.py"
    assert guard_tool.is_file() and not guard_tool.is_symlink()
    mountpoint, store = "/var/lib/libvirt/images", "/var/lib/libvirt/images/hyperlab"
    assert argvs == [
        ["/usr/bin/findmnt", "-J", "-T", mountpoint, "-o", "TARGET,SOURCE,FSTYPE,FSROOT,OPTIONS"],
        ["/usr/bin/lsattr", "-d", "--", mountpoint],
        ["/usr/bin/python", str(guard_tool), "--mode", "validate",
         "--contract", "/etc/privatestack/bootstrap-storage.yml", "--hyperlab-root", store],
    ], argvs

    # The one write: the record that the brick is there, after every refusal.
    # Ansible resolves the include, so the tasks are the ones a run would get.
    includes = [index for index, (_, action, *_) in enumerate(ran) if action == "include_role"]
    assert includes == [len(ran) - 1], "the brick record is not the single include, after everything else"
    _, _, play, stamp, _ = ran[-1]
    blocks, _ = stamp.get_block_list(play=play, variable_manager=manager, loader=loader)
    written = []
    for task in flat_tasks(blocks):
        action = task.action.rsplit(".", 1)[-1]
        if action in READ_ONLY_ACTIONS or (action == "meta" and task.implicit):
            continue
        assert not task.notify, f"the brick record notifies a handler: {task.notify}"
        variables = dict(manager.get_vars(play=play, host=host, task=task))
        args = Templar(loader=loader, variables=variables).template(task.args)
        written.append((action, args.get("dest") or args.get("path"), args.get("state")))
    assert written == [
        ("file", "/etc/privatestack/bricks", "directory"),
        ("copy", "/etc/privatestack/bricks/bootstrap_storage", None),
    ], written


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from strings(key)
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


def test_foundation_names_no_boot_file_before_the_boot_step() -> None:
    """vfio_boot is the first role that writes what the computer starts from.

    Every task and handler of the roles the play lists before it, the
    included ones too, is read: one that can write may not name /boot, the
    initramfs configuration or a tool that builds or installs a boot file,
    in its arguments as written or as the play's variables resolve them.
    This reads arguments; it does not see what a script or a package's own
    hook does.
    """
    from ansible.errors import AnsibleError
    from ansible.template import Templar

    engine = load_engine(ROOT, FOUNDATION)
    loader, manager, host, playbook = engine
    entries = [role_name(entry) for entry in load_yaml(FOUNDATION)[0]["roles"]]
    early = set(entries[: entries.index("vfio_boot")])
    assert early == {"base", "hardware_probe", "kvm_host", "brick_guard", "bootstrap_storage"}, early
    named: list[tuple[str, str]] = []
    seen = 0
    for play in playbook.get_plays():
        before: list[Any] = []
        for task in flat_tasks(play.compile()):
            if task._role is not None and task._role.get_name() == "vfio_boot":
                break
            before.append(task)
        else:
            raise AssertionError("the play never reaches vfio_boot")
        included = [item for task in before for item in with_included(engine, play, task)]
        # After the includes: an included role brings its handlers to the play.
        handlers = [
            handler for handler in flat_tasks(play.compile_roles_handlers())
            if handler._role is not None and handler._role.get_name() in early
        ]
        for task in (*included, *handlers):
            action = task.action.rsplit(".", 1)[-1]
            if task._role is None or action in READ_ONLY_ACTIONS | {"debug", "fail", "meta"}:
                continue
            assert task._role.get_name() in early, f"{task.get_name()} is not of a role before the boot step"
            seen += 1
            templar = Templar(loader=loader, variables=dict(manager.get_vars(play=play, host=host, task=task)))
            for raw in strings(task.args):
                try:
                    resolved = str(templar.template(raw))
                except AnsibleError:
                    # A result of the run is in it: the words as written still count.
                    resolved = raw
                for text in {raw, resolved}:
                    if BOOT_FILES.search(text):
                        named.append((task.get_name(), text))
    assert seen > 20, f"only {seen} tasks that can write were read"
    assert not named, f"a role before the storage check names a boot file: {named}"


def write_fixture(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def refused(root: Path, entry: str, reason: str) -> None:
    try:
        playbook_closure(root, entry)
    except ImportRefused as exc:
        assert reason in str(exc), (reason, str(exc))
    else:
        raise AssertionError(f"{entry} was accepted; expected refusal: {reason}")


def test_import_resolver_refusals() -> None:
    play = "- name: P\n  hosts: hypervisor\n  roles:\n    - {role}\n"

    def imports(*names: str) -> str:
        return "".join(f"- name: I {n}\n  import_playbook: {n}\n" for n in names)

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        write_fixture(
            root,
            {
                "outside.yml": play.format(role="escaped"),
                "playbooks/child.yml": play.format(role="child_role"),
                "playbooks/other.yml": play.format(role="other_role"),
                "playbooks/ok.yml": (
                    "# - name: Commented\n#   import_playbook: other.yml\n"
                    "#   roles: [other_role]\n" + imports("child.yml")
                ),
                "playbooks/missing.yml": imports("absent.yml"),
                "playbooks/escape.yml": imports("../outside.yml"),
                "playbooks/absolute.yml": imports(str(root / "playbooks/child.yml")),
                "playbooks/templated.yml": imports('"{{ target }}.yml"'),
                "playbooks/repeat.yml": imports("child.yml", "child.yml"),
                "playbooks/cycle-a.yml": imports("cycle-b.yml"),
                "playbooks/cycle-b.yml": imports("cycle-a.yml"),
                "playbooks/self.yml": imports("self.yml"),
                "playbooks/linked.yml": imports("link.yml"),
                "playbooks/duplicate.yml": (
                    "- name: D\n  import_playbook: child.yml\n  import_playbook: other.yml\n"
                ),
                "playbooks/tasks.yml": (
                    "- name: T\n  hosts: hypervisor\n  roles: [child_role]\n"
                    "  tasks:\n    - ansible.builtin.include_role:\n        name: hidden\n"
                ),
                "playbooks/extra.yml": (
                    "- name: E\n  import_playbook: child.yml\n  when: true\n"
                ),
            },
        )
        (root / "playbooks/link.yml").symlink_to("child.yml")
        (root / "playbooks/entry-link.yml").symlink_to("ok.yml")

        accepted = playbook_closure(root, "playbooks/ok.yml")
        assert accepted.files == ["ok.yml", "child.yml"], accepted.files
        # A file name or role in a comment is not part of the closure.
        assert [name for name, *_ in accepted.roles] == ["child_role"], accepted.roles

        refused(root, "playbooks/missing.yml", "does not exist")
        refused(root, "playbooks/escape.yml", "escapes")
        refused(root, "playbooks/absolute.yml", "absolute import")
        refused(root, "playbooks/templated.yml", "not a plain file name")
        refused(root, "playbooks/repeat.yml", "imported twice")
        refused(root, "playbooks/cycle-a.yml", "cyclic import")
        refused(root, "playbooks/self.yml", "cyclic import")
        refused(root, "playbooks/linked.yml", "redirected by a symlink")
        refused(root, "playbooks/entry-link.yml", "not a regular file")
        refused(root, "playbooks/duplicate.yml", "duplicate YAML key")
        refused(root, "playbooks/tasks.yml", "play carries ['tasks']")
        refused(root, "playbooks/extra.yml", "import carries ['when']")


def test_vfio_is_the_managed_loader_default() -> None:
    tasks = (ROOT / "roles/vfio_boot/tasks/main.yml").read_text(encoding="utf-8")
    assert "line: default Arch-Linux-Hardened-Vfio.conf" in tasks
    assert "line: default Arch-Linux-Hardened.conf" not in tasks
    assert "Make VFIO the normal laboratory boot path" in tasks


def main() -> int:
    tests = [
        value
        for name, value in sorted(globals().items())
        if name.startswith("test_") and callable(value)
    ]
    for test in tests:
        test()
        print(f"ok: {test.__name__}")
    print(f"playbook topology contract: OK ({len(tests)} tests)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
