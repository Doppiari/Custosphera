#!/usr/bin/env python3
"""Structural contract for shared host desktop compositor primitives."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"host desktop common contract: {message}")


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


FEATURE_FLAGS = {
    "host_desktop_common_networks_view_enabled": ("networks_view_enabled", "Networks"),
    "host_desktop_common_nitro_view_enabled": ("nitro_view_enabled", "Nitro"),
}
# The shipped defaults: the declared networks are on, the Nitro page is off.
FEATURE_DEFAULTS = {
    "host_desktop_common_networks_view_enabled": True,
    "host_desktop_common_nitro_view_enabled": False,
}
# Whether Caps Lock is a second Super key comes from the recorded profile.
CAPS_MEMBER = "caps_lock_is_super"
READ_REPORT = "Read the recorded hardware profile, when this host has one"
SHELL_DOC = "docs/hyperlab-shell.md"
NETWORKS_SECTION = "### Declared networks (on by default)"


def feature_bytes(values: dict, caps: bool = False) -> bytes:
    """The exact document the shell parses (host_quickshell_runtime_contract)."""
    return ('{"networks_view_enabled": %s, "nitro_view_enabled": %s, "caps_lock_is_super": %s}\n' % (
        *(json.dumps(values[flag]) for flag in FEATURE_FLAGS), json.dumps(caps))).encode()


def feature_tasks() -> tuple[list[dict], dict]:
    """The role's flag assertions and the task that copies its feature document.

    The task that reads the recorded hardware profile comes last of the first.
    """
    tasks = yaml.safe_load(text("roles/host_desktop_common/tasks/main.yml"))
    first_install = next(i for i, task in enumerate(tasks)
                         if "community.general.pacman" in task)
    assertions = []
    for flag, (_, label) in FEATURE_FLAGS.items():
        found = [task for task in tasks if flag + " is boolean" in
                 task.get("ansible.builtin.assert", {}).get("that", [])]
        require(len(found) == 1, f"{label} flag needs one boolean validation")
        require(tasks.index(found[0]) < first_install,
                f"{label} flag validation must precede installation")
        assertions.append(found[0])
    copies = [task for task in tasks if task.get("ansible.builtin.copy", {})
              .get("dest", "").endswith("/features.json")]
    require(len(copies) == 1, "feature document needs one installation")
    copy = copies[0]["ansible.builtin.copy"]
    require(copy["dest"] == "{{ host_desktop_common_shell_stage.config_root }}/features.json"
            and copy["owner"] == "root" and copy["group"] == "root"
            and copy["mode"] == "0644", "feature document deployment changed")
    reports = [task for task in tasks if task.get("name") == READ_REPORT]
    require(len(reports) == 1 and tasks.index(reports[0]) < tasks.index(copies[0]),
            "the recorded profile is not read once, before the feature document")
    return [*assertions, reports[0]], copies[0]


def stage_feature_play(directory: Path, before: list[dict], install: dict) -> tuple[Path, Path]:
    """A disposable local play running the actual tasks before the copy, and it.

    Only destination, ownership and the place of the recorded profile are
    adapted; no role is applied. Without a report.yml there, the host has none.
    """
    output = directory / "features.json"
    copy = install["ansible.builtin.copy"]
    task_copy = {key: value for key, value in copy.items()
                 if key not in ("owner", "group")}
    task_copy["dest"] = str(output)
    group_vars = directory / "group_vars" / "all"
    group_vars.mkdir(parents=True)
    hardware = yaml.safe_load(text("group_vars/all/hardware.yml"))
    hardware["host_profile_report_path"] = str(directory / "report.yml")
    for name, options in (("list", "ctrl:nocaps,caps:super"), ("near", "caps:super_r")):
        hardware["host_profiles"][name] = {"desktop": {"keyboard_options": options}}
    hardware["host_profiles"]["bare"] = {"label": "No desktop settings"}
    (group_vars / "hardware.yml").write_text(yaml.safe_dump(hardware))
    play = directory / "features.yml"
    play.write_text(yaml.safe_dump([{
        "name": "Check feature document", "hosts": "localhost",
        "gather_facts": False, "tasks": [*before, {
            **install, "ansible.builtin.copy": task_copy}]
    }]))
    return play, output


def run_feature_play(play: Path, extra_vars: dict | None) -> subprocess.CompletedProcess:
    argv = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)]
    if extra_vars is not None:
        argv += ["--extra-vars", json.dumps(extra_vars)]
    return subprocess.run(argv, env={**os.environ, "ANSIBLE_NOCOLOR": "1"},
                          capture_output=True, text=True, timeout=60, check=False)


def shipped_features() -> str:
    """Render the feature document from the shipped group_vars, no extra-vars.

    The shipped variables file sits beside the disposable play, so Ansible
    resolves the flags exactly as a play without overrides does.
    """
    assertions, copy = feature_tasks()
    with tempfile.TemporaryDirectory(prefix="hyperlab-features-default-") as raw:
        directory = Path(raw)
        play, output = stage_feature_play(directory, assertions, copy)
        shutil.copyfile(ROOT / "group_vars/all/host-desktop.yml",
                        directory / "group_vars/all/host-desktop.yml")
        result = run_feature_play(play, None)
        require(result.returncode == 0 and output.is_file(),
                f"the shipped defaults did not render: {result.stdout}")
        require(output.stat().st_mode & 0o777 == 0o644,
                "the shipped feature document mode differs")
        return output.read_text(encoding="utf-8")


def check_feature_deployment(shared: dict) -> None:
    for flag, (_, label) in FEATURE_FLAGS.items():
        default = FEATURE_DEFAULTS[flag]
        require(shared.get(flag) is default,
                f"{label} feature must default to boolean {json.dumps(default)}")
    assertions, copy = feature_tasks()
    with tempfile.TemporaryDirectory(prefix="hyperlab-features-") as raw:
        play, output = stage_feature_play(Path(raw), assertions, copy)
        cases = [(flag, value) for flag in FEATURE_FLAGS
                 for value in (False, True, "false", "true", 0, 1, None, [], {})]
        cases.append((None, True))
        for varied, value in cases:
            values = {flag: (value if varied in (None, flag) else False)
                      for flag in FEATURE_FLAGS}
            label = "both flags" if varied is None else FEATURE_FLAGS[varied][1]
            output.unlink(missing_ok=True)
            result = run_feature_play(play, values)
            if type(value) is bool:
                require(result.returncode == 0 and output.is_file(),
                        f"{label} boolean did not render: {value}: {result.stdout}")
                document = json.loads(output.read_text())
                expected = {key: values[flag] for flag, (key, _) in FEATURE_FLAGS.items()}
                expected[CAPS_MEMBER] = False
                require(document == expected
                        and all(type(item) is bool for item in document.values())
                        and output.stat().st_mode & 0o777 == 0o644,
                        f"{label} generated document differs: {document}")
                require(output.read_bytes() == feature_bytes(values),
                        f"{label} written bytes differ: {output.read_bytes()!r}")
            else:
                require(result.returncode != 0 and not output.exists(),
                        f"{label} nonboolean reached installation: {value!r}")
                marker = "FAILED! => "
                require(marker in result.stdout,
                        f"{label} refusal did not report its assertion: {result.stdout}")
                failure, _ = json.JSONDecoder().raw_decode(result.stdout.split(marker, 1)[1])
                require(failure.get("assertion") == varied + " is boolean"
                        and failure.get("evaluated_to") is False,
                        f"{label} refusal failed for an unrelated reason: {failure}")
        # The recorded profile alone says whether Caps Lock is a second Super.
        for profile, caps in (("predator-3070", True), ("nitro-3060", False),
                              ("no-gpu-passthrough", False), ("unknown", False),
                              ("list", True), ("near", False), ("bare", False)):
            (Path(raw) / "report.yml").write_text(f"host_profile: {profile}\n")
            output.unlink(missing_ok=True)
            result = run_feature_play(play, FEATURE_DEFAULTS)
            require(result.returncode == 0 and output.is_file(),
                    f"the document of {profile} did not render: {result.stdout}")
            require(output.read_bytes() == feature_bytes(FEATURE_DEFAULTS, caps),
                    f"{profile}: written bytes differ: {output.read_bytes()!r}")
    shipped = shipped_features()
    require(shipped.encode() == feature_bytes(FEATURE_DEFAULTS),
            f"the shipped defaults render a different document: {shipped!r}")
    check_feature_docs(json.loads(shipped))


def fences(section: str) -> list[tuple[str, str]]:
    """The fenced blocks of a Markdown section, as (language, body)."""
    found = []
    lines = section.splitlines()
    index = 0
    while index < len(lines):
        opening = lines[index]
        if opening.startswith("```"):
            closing = next((i for i in range(index + 1, len(lines))
                            if lines[i] == "```"), None)
            require(closing is not None, f"unclosed fence in {SHELL_DOC}")
            found.append((opening[3:].strip(), "\n".join(lines[index + 1:closing])))
            index = closing
        index += 1
    return found


def check_feature_docs(shipped: dict) -> None:
    """The documented default, example and switch agree with the render."""
    doc = text(SHELL_DOC)
    headings = [line for line in doc.splitlines() if line.startswith("#")]
    require(headings.count(NETWORKS_SECTION) == 1,
            f"{SHELL_DOC} needs one section {NETWORKS_SECTION!r}")
    start = doc.index(NETWORKS_SECTION + "\n")
    rest = doc[start + len(NETWORKS_SECTION) + 1:]
    following = [i for i in (rest.find("\n## "), rest.find("\n### ")) if i >= 0]
    section = rest[:min(following)] if following else rest
    blocks = fences(section)
    examples = [json.loads(body) for language, body in blocks if language == "json"]
    require(examples == [shipped],
            f"{SHELL_DOC} shows a feature document other than the shipped one: {examples}")
    flag = "host_desktop_common_networks_view_enabled"
    switches = []
    for language, body in blocks:
        if language != "bash":
            continue
        for line in body.splitlines():
            argv = shlex.split(line, comments=True)
            if argv[:1] != ["ansible-playbook"]:
                continue
            require(argv.count("--extra-vars") <= 1,
                    f"{SHELL_DOC} deployment command repeats --extra-vars: {line}")
            switches.append(json.loads(argv[argv.index("--extra-vars") + 1])
                            if "--extra-vars" in argv else {})
    # Turning the view off needs the one override; the shipped default needs
    # none, so restoring it is the same command without extra-vars.
    require(switches == [{flag: not FEATURE_DEFAULTS[flag]}, {}],
            f"{SHELL_DOC} must switch the shipped default off and restore it: {switches}")


def main() -> int:
    graph = yaml.safe_load(text("group_vars/all/bricks.yml"))
    shared = yaml.safe_load(
        text("group_vars/all/host-desktop.yml")
    )

    check_feature_deployment(shared)

    product = shared["host_desktop_common_product_contract"]
    trust = shared["host_desktop_common_trust_contract"]
    parity = shared["host_desktop_common_required_parity"]

    require(
        product["preferred_compositor"] == "hyprland",
        "Hyprland is no longer the preferred compositor",
    )
    require(
        product["supported_compositors"] == ["hyprland", "sway"],
        "supported compositor set or order changed",
    )
    require(
        product["recovery_compositor"] == "sway",
        "Sway is no longer the recovery compositor",
    )
    require(
        product["parity_required"] is True,
        "cross-compositor product parity became optional",
    )
    require(
        product["trust_compositor_independent"] is True
        and product["themes_compositor_independent"] is True,
        "trust or themes became compositor-specific",
    )
    require(
        product["shell"]
        == {
            "primary": "quickshell",
            "phase": 2,
            "scope": "shared",
            "fake_controls_allowed": False,
            "backend_authority": [
                "hyperlabctl",
                "specs",
                "contracts",
            ],
        },
        "shared HyperLab Shell contract changed",
    )

    stage = shared["host_desktop_common_shell_stage"]

    require(
        stage["implementation"] == "quickshell"
        and stage["config_name"] == "hyperlab"
        and stage["config_root"]
        == "/etc/xdg/quickshell/hyperlab",
        "shared shell deployment identity changed",
    )
    require(
        stage["reviewed_api_series"] == "0.3",
        "reviewed Quickshell API series changed",
    )
    require(
        stage["runtime_enabled"] is False
        and stage["replacement_enabled"] is False,
        "Phase 2A unexpectedly activates the shared shell",
    )
    require(
        stage["waybar_fallback_required"] is True
        and stage["gtk_surface_fallback_required"] is True,
        "Phase 2A recovery surfaces became optional",
    )
    require(
        stage["compositor_specific_imports_allowed"] is False,
        "shared shell may import a compositor-specific API",
    )
    require(
        product["shared_surfaces"]
        == [
            "trust-model",
            "themes",
            "hyperlab-shell",
            "control-center",
            "drawers",
            "vm-workflows",
            "wallpaper-policy",
            "keyboard-policy",
            "lock-policy",
            "power-controls",
            "security-semantics",
        ],
        "shared product surface set changed",
    )

    require(
        trust["owner"] == "host"
        and trust["guest_self_assignment"] is False,
        "trust authority left the host",
    )
    require(
        {
            name: value["level"]
            for name, value in trust["classes"].items()
            if name != "services"
        }
        == {
            "clean": 3,
            "dev": 2,
            "dirty": 1,
            "lab": 0,
        },
        "shared trust ladder changed",
    )
    require(
        trust["classes"]["services"]["gpu_trust_rung"] is False,
        "services became a GPU trust rung",
    )

    require(
        parity
        == [
            "workspaces-1-9",
            "move-to-workspace",
            "focus-move-resize",
            "fullscreen",
            "floating",
            "terminal",
            "file-manager",
            "launcher",
            "power-menu",
            "hyperlab-drawer",
            "hyperlab-diagnostics",
            "hyperlab-control-center",
            "hyperlab-doctor",
            "looking-glass",
            "spice-console",
            "audio-125",
            "audio-mute",
            "brightness",
            "screenshot-full",
            "screenshot-region",
            "keyboard-cycle",
            "machine-theme-key",
            "theme-cycle",
            "wallpaper-mode",
            "wallpaper-daemon",
            "lock",
            "idle-dpms",
        ],
        "required compositor parity set changed",
    )

    require(
        graph["brick_requires"]["host_desktop_common"] == [],
        "common brick must have no compositor prerequisite",
    )
    require(
        graph["brick_requires"]["host_desktop_sway"]
        == ["host_desktop_common"],
        "Sway must consume the shared host desktop primitive",
    )
    require(
        graph["brick_requires"]["host_desktop_hyprland"]
        == ["host_desktop_sway"],
        "Hyprland must preserve the proven Sway fallback chain",
    )
    require(
        graph["brick_playbooks"]["host_desktop_common"]
        == "playbooks/host-desktop-common.yml",
        "common brick mount changed",
    )

    common_play = yaml.safe_load(
        text("playbooks/host-desktop-common.yml")
    )
    require(
        common_play[0]["roles"] == ["host_desktop_common"],
        "common playbook must mount only the common brick",
    )

    sway_play = yaml.safe_load(
        text("playbooks/host-desktop-sway.yml")
    )[0]
    roles = sway_play["roles"]

    require(
        roles[0] == "host_desktop_common",
        "common brick must land before Sway",
    )
    require(
        isinstance(roles[1], dict)
        and roles[1].get("role") == "brick_guard"
        and roles[1].get("vars", {}).get("brick_guard_brick")
        == "host_desktop_sway",
        "Sway prerequisite guard is missing",
    )
    require(
        roles[2] == "host_desktop_sway",
        "Sway role order changed",
    )

    lab = yaml.safe_load(text("playbooks/lab.yml"))
    require(
        len(lab) == 2
        and lab[0].get("import_playbook") == "foundation.yml",
        "lab.yml foundation boundary changed",
    )

    lab_roles = lab[1].get("roles", [])

    require(
        len(lab_roles) == 5,
        "lab.yml cockpit role count changed",
    )
    require(
        lab_roles[0] == "host_desktop_common",
        "lab.yml does not mount the common desktop primitive first",
    )
    require(
        isinstance(lab_roles[1], dict)
        and lab_roles[1].get("role") == "brick_guard"
        and lab_roles[1].get("vars", {}).get("brick_guard_brick")
        == "host_desktop_sway",
        "lab.yml does not guard the Sway dependency",
    )
    require(
        lab_roles[2] == "host_desktop_sway",
        "lab.yml lost the proven Sway cockpit",
    )
    require(
        isinstance(lab_roles[3], dict)
        and lab_roles[3].get("role") == "brick_guard"
        and lab_roles[3].get("vars", {}).get("brick_guard_brick")
        == "looking_glass",
        "lab.yml Looking Glass prerequisite guard changed",
    )
    require(
        lab_roles[4] == "looking_glass",
        "lab.yml lost the Looking Glass host role",
    )

    common_tasks = text(
        "roles/host_desktop_common/tasks/main.yml"
    )
    require(
        "privatestack-compositor-adapter.sh" in common_tasks
        and "/usr/local/bin/privatestack-compositor-adapter"
        in common_tasks,
        "common adapter deployment missing",
    )
    require(
        "brick_guard_brick: host_desktop_common" in common_tasks,
        "common brick stamp missing",
    )

    require(
        (
            ROOT
            / "roles/host_desktop_common/files"
            / "privatestack-compositor-adapter.sh"
        ).is_file(),
        "shared adapter source missing",
    )
    require(
        not (
            ROOT
            / "roles/host_desktop_hyprland/files"
            / "privatestack-compositor-adapter.sh"
        ).exists(),
        "adapter still belongs to the Hyprland-specific role",
    )

    helper_paths = (
        "roles/host_desktop_sway/files/privatestack-keyboard.sh",
        "roles/host_desktop_sway/files/privatestack-theme.sh",
        "roles/host_desktop_sway/files/privatestack-controls.sh",
        "roles/host_desktop_common/files/privatestack-opacity-toggle.sh",
        "roles/host_desktop_sway/files/privatestack-waybar.sh",
        "roles/host_desktop_sway/files/privatestack-powermenu.sh",
        "roles/host_desktop_sway/files/privatestack-hyperlab-domains.py",
    )

    for path in helper_paths:
        source = text(path)
        require(
            "swaymsg" not in source,
            f"high-level helper still owns Sway IPC: {path}",
        )
        require(
            "hyprctl" not in source,
            f"high-level helper owns Hyprland IPC: {path}",
        )

    require(
        "privatestack-compositor-adapter"
        in text(
            "roles/host_desktop_sway/files/"
            "privatestack-keyboard.sh"
        ),
        "keyboard helper does not use adapter",
    )
    require(
        "privatestack-compositor-adapter"
        in text(
            "roles/host_desktop_sway/files/"
            "privatestack-theme.sh"
        ),
        "theme helper does not use adapter",
    )

    generic_lock = text(
        "roles/host_desktop_common/files/privatestack-lock.sh"
    )
    legacy_lock = text(
        "roles/host_desktop_sway/files/privatestack-swaylock.sh"
    )

    require(
        "privatestack-theme lock-image" in generic_lock
        and "swaylock" in generic_lock
        and "hyprlock" in generic_lock,
        "generic lock does not preserve both compositor backends",
    )
    require(
        "exec /usr/local/bin/privatestack-lock" in legacy_lock,
        "legacy Sway lock entry point is not a compatibility wrapper",
    )

    sway = text("roles/host_desktop_sway/files/sway.config")
    require(
        "/usr/local/bin/privatestack-lock" in sway,
        "Sway config does not use generic lock entry point",
    )
    require(
        "/usr/local/bin/privatestack-swaylock" not in sway,
        "live Sway config still depends on legacy lock name",
    )

    guest_defaults = text(
        "roles/guest_desktop_hyprland/defaults/main.yml"
    )
    require(
        "/usr/local/bin/privatestack-lock" in guest_defaults
        and "/usr/local/bin/privatestack-compositor-adapter"
        in guest_defaults,
        "guest host-artifact cleanup is incomplete",
    )

    print("HyperLab host desktop common contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
