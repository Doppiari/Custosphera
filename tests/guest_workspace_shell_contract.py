#!/usr/bin/env python3
"""Static contract for the guest HyperLab Workspace Shell and its wiring.

The runtime contract proves the shell behaves; this one pins the decisions
that keep it safe and coherent, so a later edit cannot quietly undo them:

  1. the guest shell shows no trust and knows nothing of the host: no
     hypervisor tool, no provenance vocabulary, no host socket;
  2. the lock stays in hyprlock, a separate program, never in the shell;
  3. every guest key goes through the ALT namespace and through the
     helpers, so the keys keep working when the shell is not running, and a
     failing shell falls back to Waybar;
  4. the role syncs the whole Arch system before installing what it wires,
     pins the reviewed Quickshell API series, validates the image Desks and
     keeps Waybar deployed;
  5. Desk n owns workspaces n*10+1..n*10+9 in the helper and in the shell
     alike.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/guest_desktop_hyprland"
SHELL = ROLE / "files/quickshell/hyperlab-workspace"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"guest workspace shell contract: {message}")


def code_only(source: str) -> str:
    """QML or JavaScript without comments, so prose cannot mask a token."""
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"(?m)//.*$", "", source)


def check_shell_sources() -> None:
    files = sorted(SHELL.glob("*"))
    names = {path.name for path in files}
    require("shell.qml" in names, "shell.qml is missing")
    require(
        SHELL.joinpath("shell.qml").read_text().startswith("//@ pragma ShellId hyperlab-workspace"),
        "shell.qml must declare the hyperlab-workspace shell id",
    )

    # Every component is used by another file; nothing ships unreferenced.
    sources = {path.name: path.read_text() for path in files}
    for path in files:
        if path.suffix == ".qml" and path.name != "shell.qml":
            component = path.stem
            used = any(
                re.search(rf"\b{component}\s*\{{", text)
                for name, text in sources.items() if name != path.name
            )
            require(used, f"{path.name} is not used by any other file")
        if path.suffix == ".js":
            used = any(f'"{path.name}"' in text for text in sources.values())
            require(used, f"{path.name} is not imported")

    forbidden = (
        "hyperlabctl", "virsh", "libvirt", "qemu", "vfio", "gpu_handoff",
        "provenance", "privatestack-hyperlab", "/run/hyperlab", "trust_level",
        "WlSessionLock", "Pam", "sudo", "pkexec",
    )
    for name, text in sources.items():
        code = code_only(text)
        for token in forbidden:
            require(token.lower() not in code.lower(), f"{name} uses {token!r}")

    # "trust" appears once, in the sentence saying a Desk is not isolation.
    mentions = [
        name for name, text in sources.items()
        if "trust" in code_only(text).lower()
    ]
    require(mentions == ["DeskOverview.qml"], f"trust is shown outside the overview: {mentions}")
    overview = sources["DeskOverview.qml"]
    require("It is organisation, not isolation" in overview,
            "the overview must say a Desk is organisation, not isolation")

    # Under Hyprland's Lua configuration `hyprctl dispatch` takes Lua, so the
    # classic dispatcher syntax must not come back anywhere in the shell.
    for name, text in sources.items():
        require("hyprctl\", \"dispatch" not in code_only(text) and "hyprctl dispatch" not in code_only(text),
                f"{name} uses classic hyprctl dispatch syntax")

    # Mutations go through the helper; the shell never dispatches by itself.
    for name, text in sources.items():
        require("Hyprland.dispatch" not in code_only(text),
                f"{name} dispatches to Hyprland directly instead of hyperlab-desk")

    desks = sources["desks.js"]
    require("desk * 10 + slot" in desks and "Math.floor(id / 10)" in desks,
            "desks.js no longer maps Desk n to workspaces n*10+slot")
    helper = (ROLE / "files/hyperlab-desk.py").read_text()
    require("divmod(workspace, 10)" in helper and "desk * 10 + " in helper,
            "hyperlab-desk no longer maps Desk n to workspaces n*10+slot")

    require("hl.dsp.focus(" in helper and "hl.dsp.window.move(" in helper
            and "hl.dsp.exec_cmd(" in helper,
            "hyperlab-desk must dispatch Lua expressions to Hyprland")

    launcher = sources["Launcher.qml"]
    for action in ("logout", "reboot", "poweroff"):
        require(re.search(rf'"id": "{action}"[^}}]*"confirm": true', launcher),
                f"{action} must ask for a second Enter")


def check_hyprland_wiring() -> None:
    lua = (ROLE / "templates/hyprland.lua.j2").read_text()
    require('local main_mod = "ALT"' in lua, "guest namespace is not ALT")
    for bind, command in (
        ('main_mod .. " + D"', "hyperlab-workspace overview"),
        ('main_mod .. " + space"', "hyperlab-workspace launcher"),
        ('main_mod .. " + N"', "hyperlab-workspace new-project"),
        ('main_mod .. " + H"', "hyperlab-workspace cheatsheet"),
        ('main_mod .. " + " .. key', '"hyperlab-desk desk " .. key'),
        ('main_mod .. " + SHIFT + " .. key', '"hyperlab-desk move-to-desk " .. key'),
        ('main_mod .. " + CTRL + " .. key', '"hyperlab-desk workspace " .. key'),
        ('main_mod .. " + CTRL + SHIFT + " .. key', '"hyperlab-desk move-to-workspace " .. key'),
        ('main_mod .. " + Page_Down"', "hyperlab-desk desk-next"),
        ('main_mod .. " + Page_Up"', "hyperlab-desk desk-prev"),
    ):
        pattern = re.escape(bind) + r",\s*\n\s*hl\.dsp\.exec_cmd\(" + r'\s*"?' + re.escape(command.strip('"'))
        require(re.search(pattern, lua), f"binding {bind} does not run {command}")
    require("hyprlauncher" not in lua, "ALT+D still opens hyprlauncher")
    require('hl.exec_cmd("hyperlab-desk desk 1")' in lua, "the session does not land on Desk 1")
    require("{% if guest_desktop_hyprland_shell == 'quickshell' %}" in lua,
            "the bar choice is not driven by guest_desktop_hyprland_shell")

    script = (ROLE / "files/hyperlab-workspace.sh").read_text()
    require("exec waybar" in script, "a failing shell no longer falls back to Waybar")
    require("QS_DISABLE_FILE_WATCHER=1" in script, "the shell would reload mid-deployment")
    require("exec rofi -show drun" in script, "the launcher key has no fallback")
    for call in ("launcher", "overview", "newProject", "cheatsheet"):
        require(f"shell_call {call}" in script, f"{call} does not try the shell first")

    lock = (ROLE / "files/hyprlock.conf").read_text()
    require("cmd[update:5000] hyperlab-desk lock-label" in lock, "the lock no longer says where you were")
    require("$guest_accent" in lock and "IBM Plex" in lock, "the lock lost the workstation style")
    require('"pidof hyprlock || hyprlock"' in lua, "ALT+L no longer locks with hyprlock")


def check_layer_blur() -> None:
    """The islands are blurred through the reviewed Lua layer rule form."""
    import shutil
    import subprocess

    lua = (ROLE / "templates/hyprland.lua.j2").read_text()
    require("-- LAYER-BLUR-BEGIN" in lua and "-- LAYER-BLUR-END" in lua, "the layer blur block is gone")
    block = lua.split("-- LAYER-BLUR-BEGIN", 1)[1].split("-- LAYER-BLUR-END", 1)[0]
    require("{%" not in block and "{{" not in block, "the layer blur block depends on the template")
    require("hl.layer_rule(" in block and "blur = true" in block and "ignore_alpha" in block,
            "the layer rule does not blur behind translucent pixels only")
    namespaces = set(re.findall(r'"(hyperlab-workspace-[a-z]+)"', block))
    declared = {match for path in SHELL.glob("*.qml")
                for match in re.findall(r'WlrLayershell\.namespace: "([^"]+)"', path.read_text())}
    require(namespaces and namespaces <= declared, f"blurred namespaces the shell does not declare: {namespaces - declared}")
    require({"hyperlab-workspace-top", "hyperlab-workspace-dock"} <= namespaces, "the islands are not blurred")
    require("hyperlab-workspace-desktop" not in namespaces, "the wallpaper layer would be blurred")
    luac = shutil.which("luac5.4") or shutil.which("luac")
    if luac:
        result = subprocess.run([luac, "-p", "-"], input=block, text=True, capture_output=True, check=False)
        require(result.returncode == 0, f"the layer blur block is not valid Lua: {result.stderr}")


def check_keys_sheet() -> None:
    """Every ALT binding the guest configures is on the sheet, and back."""
    sheet = json.loads((SHELL / "keys.json").read_text())
    listed = {
        entry["keys"] for group in sheet["groups"] for entry in group["keys"]
    }
    lua = (ROLE / "templates/hyprland.lua.j2").read_text()
    singles = set(re.findall(r'main_mod \.\. " \+ ([A-Za-z]+)"', lua))
    names = {"Return": "ALT+Return", "space": "ALT+Space"}
    for key in singles:
        if key.startswith("XF86") or key in ("left", "right", "up", "down"):
            continue
        if key in ("Page_Down", "Page_Up"):
            continue
        chord = names.get(key, "ALT+" + key.upper() if len(key) == 1 else "ALT+" + key)
        require(chord in listed, f"ALT binding {key!r} is missing from keys.json")
    for chord in ("ALT+1 … 9", "ALT+CTRL+1 … 9", "ALT+SHIFT+1 … 9",
                  "ALT+CTRL+SHIFT+1 … 9", "ALT+arrows", "ALT+SHIFT+arrows",
                  "ALT+Page Down / Up", "ALT+SHIFT+T", "ALT+SHIFT+W", "Right CTRL"):
        require(chord in listed, f"keys.json lost {chord}")
    for key in set(re.findall(r'main_mod \.\. " \+ SHIFT \+ ([A-Za-z])"', lua)):
        require("ALT+SHIFT+" + key.upper() in listed,
                f"ALT+SHIFT binding {key!r} is missing from keys.json")
    # The sheet only promises keys that exist.
    for chord in listed:
        if chord.startswith("ALT+") and len(chord) == 5:
            require(f'main_mod .. " + {chord[-1]}"' in lua,
                    f"keys.json lists {chord}, which is not bound")
        if chord.startswith("ALT+SHIFT+") and len(chord) == 11:
            require(f'main_mod .. " + SHIFT + {chord[-1]}"' in lua,
                    f"keys.json lists {chord}, which is not bound")


def check_role() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    tasks = (ROLE / "tasks/main.yml").read_text()
    packages = defaults["guest_desktop_hyprland_packages"]
    for package in ("quickshell", "ttf-ibm-plex", "waybar", "hyprlock", "rofi"):
        require(package in packages, f"{package} is not installed")
    require(defaults["guest_desktop_hyprland_shell"] == "quickshell", "the shell is not the default")
    require(defaults["guest_desktop_hyprland_quickshell_series"] == "0.3",
            "the reviewed Quickshell series changed without review")
    require(defaults["guest_desktop_hyprland_theme_order"][0] == "hyperlab-workstation",
            "the workstation theme is not first")
    require(defaults["guest_desktop_hyprland_theme_default"] == "hyperlab-workstation",
            "the workstation theme is not the default")
    profiles = defaults["guest_desktop_hyprland_profiles"]
    require(set(profiles) == {"dev", "gaming-clean", "gaming-dirty", "personal"},
            "the guest rice profiles changed without review")
    require(defaults["guest_desktop_hyprland_profile"] == "dev", "dev is not the default profile")
    themes = defaults["guest_desktop_hyprland_theme_order"]
    for name, profile in profiles.items():
        require(1 <= len(profile["desks"]) <= 9, f"{name} must define one to nine Desks")
        require(profile["theme"] in themes, f"{name} starts on an unknown theme")
        require(re.fullmatch(r"images/[a-z]+/02\.png", profile["wallpaper"]),
                f"{name} must use a wordless 02 identity wallpaper")
        require((ROOT / "themes/assets/trust-pool-v3" / profile["wallpaper"]).is_file(),
                f"{name} wallpaper is missing from the identity set")
    # Store accounts live only in gaming-clean; dirty never gets a store client.
    require("steam" in profiles["gaming-clean"]["packages"], "gaming-clean lost Steam")
    for store in ("steam", "flatpak"):
        require(store not in profiles["gaming-dirty"]["packages"],
                f"gaming-dirty must not install the store client {store}")
    require(not profiles["gaming-dirty"].get("flatpaks"), "gaming-dirty must not install store apps")
    # Money and identity accounts: a browser, a password manager and nothing
    # that builds or fetches other software. The base list counts as well,
    # because every profile installs it.
    personal = profiles["personal"]
    toolbox = yaml.safe_load((ROOT / "roles/dev_ide/defaults/main.yml").read_text())["dev_ide_packages"]
    for origin, installed in (("the base list", packages), ("personal", personal["packages"])):
        unwanted = sorted(set(installed) & {
            *toolbox, "steam", "flatpak", "podman", "docker", "gcc", "clang", "base-devel"})
        require(not unwanted, f"{origin} brings {unwanted} to a personal guest")
    require(sorted(personal["packages"]) == ["firefox", "keepassxc"],
            f"the personal packages changed without review: {personal['packages']}")
    require(not personal.get("flatpaks"), "personal must not install store apps")
    require(not personal.get("multilib"), "personal must not enable multilib")
    # It lives on clean, so it wears the identity of clean.
    for part in ("theme", "wallpaper"):
        require(personal[part] == profiles["gaming-clean"][part],
                f"personal does not wear the clean identity: its {part} is {personal[part]}")
    for kind, network in (("dev-vfio", "dev"), ("gaming-clean", "clean"), ("gaming-dirty", "dirty")):
        play = yaml.safe_load((ROOT / f"playbooks/guest-arch-{kind}.yml").read_text())[0]["vars"]
        require(play["workstation_kernel_profile"] == "arch-zen"
                and play["workstation_kernel_remove_fallback"] is False,
                f"guest-arch-{kind} must run the full sync and keep the recovery kernel")
        expected = "dev" if kind == "dev-vfio" else kind
        require(play["guest_desktop_hyprland_profile"] == expected,
                f"guest-arch-{kind} selects the wrong profile")
        spec_name = "arch-dev-vfio" if kind == "dev-vfio" else f"arch-{kind}"
        spec = yaml.safe_load((ROOT / f"vm-specs/{spec_name}.yml").read_text())
        require(spec["network_profile"] == network, f"{spec_name} is on the wrong network")
        if network != "dev":
            require(spec["clipboard"] is False, f"{spec_name} must not share the clipboard")
    gpu = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())["gpu_domain_profiles"]
    require(gpu.get("arch-gaming-clean") == "clean" and gpu.get("arch-gaming-dirty") == "dirty",
            "gaming guests must take the GPU at their own class")
    require("Require every identity wallpaper to match its reviewed digest" in tasks,
            "identity wallpapers are installed without their digest check")

    for needle in (
        "src: quickshell/hyperlab-workspace/",
        "dest: /etc/xdg/quickshell/hyperlab-workspace/",
        "{ src: hyperlab-desk.py, dest: hyperlab-desk }",
        "{ src: hyperlab-workspace.sh, dest: hyperlab-workspace }",
        "validate: /usr/local/bin/hyperlab-desk check %s",
        "dest: /etc/hyperlab-workspace/desks.json",
        "Verify the reviewed Quickshell API series",
        "{ src: waybar.jsonc, dest: waybar/config.jsonc }",
        "{ src: hyprlock.conf, dest: hypr/hyprlock.conf }",
    ):
        require(needle in tasks, f"the role no longer does: {needle}")

    sync = tasks.split(
        "- name: Fully synchronize the Arch package state before installing new packages", 1
    )
    require(len(sync) == 2, "new guest packages are installed without a full system sync")
    sync_task = sync[1].split("\n- name:", 1)[0]
    require("update_cache: true" in sync_task and "upgrade: true" in sync_task,
            "the guest package sync is not a full upgrade")
    require("name:" not in sync_task.split("community.general.pacman:", 1)[1],
            "pacman refuses name together with upgrade")
    require(sync[1].find("- name: Install the official Hyprland guest stack") > 0,
            "the full system sync must run before the install")

    controller = (ROLE / "files/privatestack-guest-theme.py").read_text()
    require('"privatestack-guest/palette.json"' in controller,
            "the theme controller no longer writes the shell palette")
    require('["pgrep", "-x", "waybar"]' in controller,
            "a theme change would start Waybar beside the shell")
    require('"hyperlab-workstation": {' in controller, "the controller lacks the workstation theme")
    theme_lua = controller.split('CONFIG / "hypr/theme.lua"', 1)[1].split('""",', 1)[0]
    require("deg" not in theme_lua and not re.search(r"rgba\([^)]*\) rgba", theme_lua),
            "theme.lua colours must be single rgba() values under the Lua configuration")
    check_theme_lua()


THEME_LUA_CHECK = r"""
local seen
hl = { config = function(value) seen = value end }
dofile(arg[1])
local function colour(value)
    return type(value) == "string" and value:match("^rgba%(%x%x%x%x%x%x%x%x%)$") ~= nil
end
local col = seen.general.col
local active = col.active_border
assert(type(active) == "table", "the active border must be an HL.Gradient table")
for key in pairs(active) do
    assert(key == "colors" or key == "angle", "unknown gradient field " .. tostring(key))
end
assert(#active.colors == 2 and colour(active.colors[1]) and colour(active.colors[2]),
       "the gradient must be two rgba() colours")
assert(active.colors[1] ~= active.colors[2], "a gradient of one colour is a plain border")
assert(math.type(active.angle) == "integer" and active.angle >= 0 and active.angle < 360,
       "the gradient angle must be whole degrees in [0, 360)")
assert(colour(col.inactive_border), "the inactive border stays one rgba() colour")
assert(colour(seen.decoration.shadow.color) and colour(seen.decoration.shadow.color_inactive))
"""


def check_theme_lua() -> None:
    """Every theme renders a theme.lua that Hyprland's Lua form accepts."""
    import importlib.util
    import subprocess
    import tempfile

    spec = importlib.util.spec_from_file_location("guest_theme_lua", ROLE / "files/privatestack-guest-theme.py")
    theme = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(theme)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        check = root / "check.lua"
        check.write_text(THEME_LUA_CHECK)
        for name in theme.THEMES:
            files = theme.palette_files(name, root / "desktop.png", root / "lock.png")
            rendered = root / f"{name}.lua"
            rendered.write_text(files[theme.CONFIG / "hypr/theme.lua"])
            result = subprocess.run(["lua", str(check), str(rendered)],
                                    capture_output=True, text=True, check=False)
            require(result.returncode == 0, f"theme {name}: {result.stderr.strip()}")
            # In mako a later matching section wins: hide everything in the
            # quiet mode first, then let critical notices and the helper's
            # own confirmation through.
            mako = files[theme.CONFIG / "mako/config"]
            order = [mako.find(section) for section in (
                "[mode=do-not-disturb]\ninvisible=1\n",
                "[mode=do-not-disturb urgency=critical]\ninvisible=0\n",
                "[mode=do-not-disturb app-name=hyperlab-desk]\ninvisible=0\n",
            )]
            require(-1 not in order and order == sorted(order),
                    f"theme {name}: the mako quiet mode sections are missing or out of order")
    helper = (ROLE / "files/hyperlab-desk.py").read_text()
    require('QUIET_MODE = "do-not-disturb"' in helper and 'APP_NAME = "hyperlab-desk"' in helper,
            "the Desk helper and the mako quiet mode disagree on names")


def check_identity_themes() -> None:
    """A guest offers its own identity theme and the neutral ones, never another's."""
    import importlib.util
    import json
    import tempfile

    spec = importlib.util.spec_from_file_location("guest_theme", ROLE / "files/privatestack-guest-theme.py")
    theme = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(theme)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        theme.IDENTITY_FILE = root / "guest-identity-theme"
        theme.STATE_FILE = root / "state.json"

        theme.IDENTITY_FILE.write_text("hyperlab-workstation\n")
        allowed = theme.allowed_themes()
        require(allowed[0] == "hyperlab-workstation", f"dev guest starts elsewhere: {allowed}")
        require("hyperlab-gaming-clean" not in allowed and "hyperlab-gaming-dirty" not in allowed,
                f"a dev guest offers another identity: {allowed}")
        require("sakura-circuit" in allowed, "neutral themes disappeared")

        # A choice recorded before the fix falls back to the guest's own identity.
        theme.STATE_FILE.write_text(json.dumps({"theme": "hyperlab-gaming-clean"}))
        require(theme.current_theme("hyperlab-workstation") == "hyperlab-workstation",
                "a foreign identity choice survived")
        seen = set()
        current = "hyperlab-workstation"
        for _ in range(len(allowed)):
            theme.STATE_FILE.write_text(json.dumps({"theme": current}))
            current = theme.next_theme()
            seen.add(current)
        require(seen == set(allowed), f"ALT+SHIFT+T leaves the allowed themes: {seen}")
        try:
            theme.apply_theme("hyperlab-gaming-dirty", runtime=False, rotate=False)
        except RuntimeError as exc:
            require("another kind of Machine" in str(exc), str(exc))
        else:
            raise AssertionError("a dev guest applied the dirty identity")

        # A theme changes colours, never the identity wallpaper.
        theme.HOME = root / "home"
        theme.CONFIG = theme.HOME / ".config"
        theme.STATE_DIR = root / "state-dir"
        theme.STATE_FILE = theme.STATE_DIR / "state.json"
        theme.WALL_ROOT = root / "walls"
        for pool in ("hyperlab-workstation", "sakura-circuit"):
            for surface in ("desktop", "lockscreen"):
                (theme.WALL_ROOT / pool / surface).mkdir(parents=True)
                (theme.WALL_ROOT / pool / surface / "01.png").write_bytes(b"png")
        theme.apply_theme("hyperlab-workstation", runtime=False, rotate=False)
        theme.apply_theme("sakura-circuit", runtime=False, rotate=False)
        state = json.loads(theme.STATE_FILE.read_text())
        require(state["theme"] == "sakura-circuit", f"the theme did not change: {state}")
        require("/hyperlab-workstation/desktop/" in state["desktop_wallpaper"]
                and "/hyperlab-workstation/lockscreen/" in state["lock_wallpaper"],
                f"a theme change replaced the identity wallpaper: {state}")

        # Without a recorded identity no identity theme is offered at all.
        theme.IDENTITY_FILE.unlink()
        require(not set(theme.allowed_themes()) & set(theme.IDENTITY_THEMES),
                "an unknown guest offered an identity theme")

    tasks = (ROLE / "tasks/main.yml").read_text()
    require("Remove the identity themes of other kinds of Machine" in tasks, "foreign identities stay installed")
    require("dest: /etc/privatestack/guest-identity-theme" in tasks, "the guest identity is not recorded")
    require(tasks.index("Record the identity theme this guest may wear")
            < tasks.index("Prepare the selected theme without requiring a graphical session"),
            "the identity must be recorded before the first prepare")


def check_launcher_fallback() -> None:
    """rofi stands in only for a shell that is not running."""
    import os
    import subprocess
    import tempfile

    script = ROLE / "files/hyperlab-workspace.sh"
    require('hl.dsp.exec_cmd("rofi' not in (ROLE / "templates/hyprland.lua.j2").read_text(),
            "a key opens rofi directly on the preferred path")

    def run(qs_answers: str, running: bool) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "calls"
            answers = root / "answers"
            answers.write_text(qs_answers)
            fakes = {
                # Answers in order: 0 succeeds, anything else fails.
                "qs": f'echo "qs $*" >>{log}; a=$(head -c1 {answers}); '
                      f'tail -c +2 {answers} >{answers}.n; mv {answers}.n {answers}; [ "$a" = 0 ]',
                "pgrep": f'echo "pgrep $*" >>{log}; exit {0 if running else 1}',
                "rofi": f'echo "rofi $*" >>{log}',
                "sleep": "exit 0",
            }
            for name, body in fakes.items():
                path = bin_dir / name
                path.write_text("#!/bin/sh\n" + body + "\n")
                path.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "XDG_STATE_HOME": str(root / "state")}
            subprocess.run(["sh", str(script), "launcher"], env=env, check=False, timeout=10)
            state = root / "state/hyperlab-workspace/shell.log"
            return (log.read_text() if log.exists() else "", state.read_text() if state.exists() else "")

    calls, _ = run("0", running=True)
    require("rofi" not in calls and calls.count("ipc call workspace launcher") == 1,
            f"a reachable shell was not used: {calls}")
    calls, _ = run("110", running=True)
    require("rofi" not in calls and calls.count("ipc call workspace launcher") == 3,
            f"a slow running shell was not asked again: {calls}")
    calls, log = run("111", running=True)
    require("rofi" not in calls and "did not answer launcher" in log,
            f"a running shell that never answered was replaced by rofi: {calls}")
    calls, _ = run("1", running=False)
    require("rofi -show drun" in calls, f"a session without its shell got no launcher: {calls}")


def check_wallpaper_rotation() -> None:
    """ALT+SHIFT+W changes only the wallpaper; a theme change still redraws everything."""
    import importlib.util
    import json
    import tempfile

    spec = importlib.util.spec_from_file_location("guest_theme_rotation", ROLE / "files/privatestack-guest-theme.py")
    theme = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(theme)
    calls: list[list[str]] = []

    class Done:
        returncode = 0

    def fake_run(argv, *args, **kwargs):
        calls.append([str(part) for part in argv])
        return Done()

    theme.subprocess.run = fake_run
    theme.subprocess.Popen = fake_run
    theme.shutil.which = lambda name: f"/usr/bin/{name}"
    theme.os.environ["WAYLAND_DISPLAY"] = "wayland-1"
    theme.os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "fixture"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        theme.IDENTITY_FILE = root / "guest-identity-theme"
        theme.IDENTITY_FILE.write_text("hyperlab-workstation\n")
        theme.HOME = root / "home"
        theme.CONFIG = theme.HOME / ".config"
        theme.STATE_DIR = root / "state-dir"
        theme.STATE_FILE = theme.STATE_DIR / "state.json"
        theme.WALL_ROOT = root / "walls"
        for surface in ("desktop", "lockscreen"):
            pool = theme.WALL_ROOT / "hyperlab-workstation" / surface
            pool.mkdir(parents=True)
            for name in ("01.png", "bootstrap.png"):
                (pool / name).write_bytes(b"png")

        theme.apply_theme("hyperlab-workstation", runtime=True, rotate=False)
        require(["hyprctl", "reload"] in calls, f"the first theme apply did not reload: {calls}")

        calls.clear()
        theme.apply_theme("hyperlab-workstation", runtime=True, rotate=True)
        state = json.loads(theme.STATE_FILE.read_text())
        require(state["desktop_wallpaper"].endswith("/desktop/bootstrap.png"),
                f"ALT+SHIFT+W did not move to the next wallpaper: {state}")
        require("bootstrap.png" in (theme.CONFIG / "hypr/hyprlock-theme.conf").read_text(),
                "the lock screen did not follow the new wallpaper")
        programs = [call[0] for call in calls]
        require(set(programs) <= {"awww"}, f"ALT+SHIFT+W redrew more than the wallpaper: {calls}")
        shown = [call for call in calls if call[:2] == ["awww", "img"]]
        require(len(shown) == 1 and shown[0][2].endswith("/desktop/bootstrap.png")
                and shown[0][3:] == theme.WALLPAPER_TRANSITION,
                f"ALT+SHIFT+W did not show the next wallpaper with the short fade: {calls}")
        duration = float(theme.WALLPAPER_TRANSITION[theme.WALLPAPER_TRANSITION.index("--transition-duration") + 1])
        require(duration <= 0.5, f"the wallpaper fade is slow again: {duration}s")

        calls.clear()
        theme.apply_theme("sakura-circuit", runtime=True, rotate=False)
        require(["hyprctl", "reload"] in calls and any(call[0] == "makoctl" for call in calls),
                f"a theme change no longer refreshes the session: {calls}")
        shown = [call for call in calls if call[:2] == ["awww", "img"]]
        require(len(shown) == 1 and shown[0][3:] == theme.THEME_TRANSITION,
                f"a theme change lost its transition: {calls}")



def check_guardian_wallpaper_choices() -> None:
    import importlib.util
    import shutil
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import patch

    spec = importlib.util.spec_from_file_location("guest_guardian", ROLE / "files/privatestack-guest-theme.py")
    theme = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(theme)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        profile = "hyperlab-workstation"
        theme.HOME = root / "home"
        theme.CONFIG = theme.HOME / ".config"
        theme.STATE_DIR = root / "state"
        theme.STATE_FILE = theme.STATE_DIR / "state.json"
        theme.IDENTITY_FILE = root / "guest-identity-theme"
        theme.IDENTITY_FILE.write_text(profile + "\n")
        theme.WALL_ROOT = root / "wallpapers"
        for surface in ("desktop", "lockscreen"):
            pool = theme.WALL_ROOT / profile / surface
            pool.mkdir(parents=True)
            (pool / "01.png").write_bytes(b"fixture")
        guardian = theme.WALL_ROOT / "guardian/desktop.png"
        guardian.parent.mkdir()
        sources = ROLE / "files/guardian"
        shutil.copyfile(sources / "dev.png", guardian)
        custom = theme.HOME / "Personal picture.png"
        shown = []
        theme.runtime_refresh = shown.append
        theme.show_wallpaper = lambda path, transition: shown.append(path)
        desktop_pointer = theme.CONFIG / "privatestack-guest/current-desktop-wallpaper"
        lock_pointer = theme.CONFIG / "privatestack-guest/current-lock-wallpaper"

        def state():
            return json.loads(theme.STATE_FILE.read_text())

        with patch.dict(theme.os.environ, {"WAYLAND_DISPLAY": "fixture"}):
            require(theme.apply_theme(profile, runtime=False, rotate=False), "first prepare had no desktop")
            require(state()["desktop_wallpaper"] == str(guardian) and
                    state()["desktop_wallpaper_mode"] == "guardian", "fresh profile did not choose Guardian")
            require(not theme.apply_theme(profile, runtime=False, rotate=False), "second prepare changed state")
            theme.apply_theme(profile, runtime=True, rotate=False)
            require(shown[-1] == guardian, "session startup did not pass Guardian to the renderer")

            # The GUI control receives a path as data from the guest's chooser.
            shutil.copyfile(sources / "clean.png", custom)
            locked_art = lock_pointer.read_text()
            with patch.object(theme.subprocess, "run",
                              return_value=SimpleNamespace(returncode=0, stdout=str(custom) + "\n")):
                theme.choose_user_wallpaper()
            require(shown[-1] == custom and state()["desktop_wallpaper_mode"] == "custom",
                    "the graphical picker did not persist its selection")
            require(lock_pointer.read_text() == locked_art, "custom desktop affected the lock backdrop")

            # Replace only the managed asset as the inventory would after a network change.
            shutil.copyfile(sources / "dirty.png", guardian)
            require(not theme.apply_theme(profile, runtime=False, rotate=False),
                    "reconciling after a network change altered the saved personal choice")
            theme.apply_theme(profile, runtime=True, rotate=False)
            require(shown[-1] == custom and desktop_pointer.read_text().strip() == str(custom),
                    "login after a network update replaced the personal wallpaper")

            custom.unlink()
            theme.apply_theme(profile, runtime=False, rotate=False)
            require(desktop_pointer.read_text().strip() == str(guardian)
                    and state()["custom_desktop_wallpaper"] == str(custom),
                    "a temporarily missing custom file erased the preference")
            shutil.copyfile(sources / "clean.png", custom)
            theme.apply_theme(profile, runtime=True, rotate=False)
            require(shown[-1] == custom, "a returning custom file was not restored")

            with patch.object(theme.subprocess, "run",
                              return_value=SimpleNamespace(returncode=0, stdout="Restore Guardian Wallpaper\n")) as menu:
                theme.wallpaper_shortcut()
            require(menu.call_args.args[0][:3] == ["rofi", "-dmenu", "-no-custom"],
                    "the graphical fallback accepts an arbitrary menu action")
            require(state()["desktop_wallpaper_mode"] == "guardian" and
                    state()["custom_desktop_wallpaper"] == "" and shown[-1] == guardian,
                    "restore did not select the current network's Guardian")
            require(lock_pointer.read_text() == locked_art, "restoring Guardian affected the lock backdrop")

            # Existing graphical Machines keep their previous managed-pool selection.
            legacy = theme.WALL_ROOT / profile / "desktop/01.png"
            theme.STATE_FILE.unlink()
            desktop_pointer.write_text(str(legacy) + "\n")
            theme.apply_theme(profile, runtime=False, rotate=False)
            require(state()["desktop_wallpaper_mode"] == "pool" and state()["desktop_wallpaper"] == str(legacy),
                    "an earlier theme-controller selection was replaced during upgrade")

    tasks = (ROLE / "tasks/main.yml").read_text()
    require(tasks.index("Install only the guest Guardian used for the desktop default")
            < tasks.index("Prepare the selected theme without requiring a graphical session")
            < tasks.index("Configure Ly for the guest workstation"), "Guardian is not prepared before Ly")
    require("guest_desktop_hyprland_guardian_network | default('neutral')" in tasks
            and "- neutral.png" in tasks, "an unknown realm has no neutral artwork")
    for action in ('"wallpaper-choose"', '"wallpaper-restore"'):
        require(action in (SHELL / "Launcher.qml").read_text(), f"missing launcher action {action}")

def main() -> int:
    check_shell_sources()
    check_hyprland_wiring()
    check_keys_sheet()
    check_layer_blur()
    check_role()
    check_identity_themes()
    check_launcher_fallback()
    check_wallpaper_rotation()
    check_guardian_wallpaper_choices()
    print("HyperLab guest workspace shell contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
