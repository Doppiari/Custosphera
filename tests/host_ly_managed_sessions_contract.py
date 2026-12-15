#!/usr/bin/env python3

import base64
import configparser
from pathlib import Path

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.plugins.loader import init_plugin_loader
from ansible.template import Templar


ROOT = Path(__file__).resolve().parents[1]

TASKS = (
    ROOT
    / "roles"
    / "host_desktop_hyprland"
    / "tasks"
    / "main.yml"
)

FILES = (
    ROOT
    / "roles"
    / "host_desktop_hyprland"
    / "files"
)

HYPR = FILES / "hyperlab-hyprland.desktop"
SWAY = FILES / "hyperlab-sway.desktop"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


tasks = TASKS.read_text(encoding="utf-8")


for marker in (
    "Create the private Custosphera Ly session catalog",
    "/etc/ly/hyperlab-sessions",
    (
        "Install only managed Custosphera sessions "
        "into the Ly catalog"
    ),
    (
        "Restrict Ly discovery to the managed "
        "Custosphera session catalog"
    ),
    "key: custom_sessions",
    'key: waylandsessions, value: "null"',
    'key: xsessions, value: "null"',
    'key: xinitrc, value: "null"',
    'key: shell, value: "false"',
):
    require(
        marker in tasks,
        f"Ly managed-session contract missing: {marker}",
    )

# Ly presents the Name field but saves an index. Both the stable file
# names and the controller routes must survive a branding update.
for path, name, comment, backend, desktop in (
    (HYPR, "Custosphera Hyprland", "Custosphera primary host session", "hyprland", "Hyprland"),
    (SWAY, "Custosphera Sway", "Custosphera recovery session", "sway", "sway"),
):
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    parser.read_string(path.read_text(encoding="utf-8"))
    require(parser.sections() == ["Desktop Entry"], f"unexpected session section in {path.name}")
    require(
        dict(parser["Desktop Entry"]) == {
            "Name": name,
            "Comment": comment,
            "Exec": f"/usr/local/bin/privatestack-session-lifecycle launch {backend}",
            "TryExec": "/usr/local/bin/privatestack-session-lifecycle",
            "Type": "Application",
            "DesktopNames": desktop,
        },
        f"Ly identity or lifecycle route changed in {path.name}",
    )

parsed = yaml.safe_load(tasks)
seeds = [task for task in parsed if task.get("ansible.builtin.copy", {}).get("dest") == "/etc/ly/save.txt"]
require(len(seeds) == 1, "Ly preferences must have exactly one seed task")
require(seeds[0]["ansible.builtin.copy"].get("force") is False,
        "an upgrade can overwrite a previously saved Ly session")

for marker in (
    "dest: /etc/ly/save.txt",
    "force: false",
    "host_desktop_hyprland_ly_session_order.index('hyperlab-hyprland.desktop')",
):
    require(
        marker in tasks,
        f"Ly must start on Hyprland until a choice is saved: {marker}",
    )


# Exercise the role's own expressions against fake discovery results. This
# evaluates templates only. Never read a real user's Ly preferences.
init_plugin_loader()
loader = DataLoader()
source = loader.load_from_file(str(TASKS), trusted_as_template=True)
prefix = "host_desktop_hyprland_ly_"
catalog = "/etc/ly/hyperlab-sessions"
entries = [HYPR.name, SWAY.name]
forward = f"{catalog}/hyprland:{catalog}/sway"
backward = f"{catalog}/sway:{catalog}/hyprland"
first = next(i for i, t in enumerate(source) if t.get("register") == prefix + "config")
policy = next(i for i, t in enumerate(source) if "ansible.builtin.lineinfile" in t)
last = next(i for i, t in enumerate(source) if t.get("ansible.builtin.copy", {}).get("dest") == "/etc/ly/save.txt")
require(first < policy < last, "read the old catalog and switch discovery before seeding a fresh preference")
migration = source[first:last + 1]
for task in migration:
    conditions = task["when"]
    require("host_desktop_hyprland_session_lifecycle_enabled" in
            (conditions if isinstance(conditions, list) else [conditions]), "ungated Ly migration task")
    require(task.get("ansible.builtin.copy", {}).get("dest") != catalog + "/{{ item }}",
            "rewriting a flat catalog can reorder a running Ly installation")


def selection(previous, flat, regular=True, saved=True):
    config = f"# unrelated\ncustom_sessions = {previous}\n"
    data = {
        "admin_user": "fixture",
        "host_desktop_hyprland_session_entries": entries,
        prefix + "config": {"content": base64.b64encode(config.encode()).decode()},
        prefix + "save": {"stat": {"exists": saved, "isreg": True}},
        prefix + "flat": {
            "files": [{"path": f"{catalog}/{name}", "isreg": regular} for name in flat],
            "skipped_paths": {},
        },
    }
    for task in migration:
        engine = Templar(loader=loader, variables=data)
        if "ansible.builtin.set_fact" in task:
            data.update(engine.template(task["ansible.builtin.set_fact"]))
        if "ansible.builtin.assert" in task and "loop" not in task:
            if not all(engine.evaluate_conditional(c) for c in task["ansible.builtin.assert"]["that"]):
                return None
        if task.get("ansible.builtin.copy", {}).get("dest") == "/etc/ly/save.txt":
            seed = engine.template(task["ansible.builtin.copy"]["content"])
    keys = [item["value"] for item in engine.template(source[policy]["loop"]) if item["key"] == "custom_sessions"]
    require(len(keys) == 1, "expected exactly one private discovery path list")
    return keys[0], seed


require(selection("/etc/ly/custom-sessions", [], saved=False) == (forward, "0\nfixture:0\n"),
        "fresh Ly default drift")
require(selection("/etc/ly/custom-sessions", []) is None, "foreign preferences treated as a fresh install")
for order, path in ((entries, forward), (entries[::-1], backward)):
    expected = (path, f"0\nfixture:{order.index(HYPR.name)}\n")
    require(selection(catalog, order) == expected, "an upgrade can invert saved session indexes")
    require(selection(path, order[::-1]) == expected, "a repeat apply can revert to stale directory order")
for invalid in ([], entries[:1], entries + ["other.desktop"]):
    require(selection(catalog, invalid) is None, "ambiguous legacy session indexes accepted")
require(selection(catalog, entries, regular=False) is None, "redirected legacy session accepted")
for unknown in ("/other", f"{catalog}\ncustom_sessions = {catalog}"):
    require(selection(unknown, entries) is None, "ambiguous Ly discovery accepted")

print("Ly managed-session catalog contract: OK (fresh, upgrade, repeat, refusal)")
