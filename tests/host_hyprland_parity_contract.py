#!/usr/bin/env python3
"""Contract for Host Hyprland non-active configuration installation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]

# The compositor's own way to turn the panel back on when somebody is there.
DISPLAY_WAKE_OPTIONS = ("key_press_enables_dpms", "mouse_move_enables_dpms")

# Prints every value that hl.config receives, in order: path, type, value.
# Everything else the configuration calls is accepted and does nothing.
LUA_CONFIG_RECORDER = r"""
local anything
anything = setmetatable({}, {
    __index = function() return anything end, __call = function() return anything end })
package.preload.hyperlab_input = function() return anything end
package.preload.hyperlab_palette = function() return anything end
os.execute = function() error("host execution forbidden") end
io.popen = function() error("host execution forbidden") end

local function walk(path, value)
    if type(value) ~= "table" then
        io.write(path, "\t", type(value), "\t", tostring(value), "\n")
        return
    end
    for key, inner in pairs(value) do
        walk(path == "" and tostring(key) or path .. "." .. tostring(key), inner)
    end
end
hl = setmetatable({ config = function(value) walk("", value) end },
                  { __index = function() return anything end })
dofile(arg[1])
io.write("end\n")
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"host Hyprland parity contract: {message}")


def text(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


CAPS_HINT = "SUPER (Caps Lock on this computer) host"
# One local host per recorded profile. "absent" has no report, "unknown" names
# no profile, and "fixture" is a computer whose profile differs from the role
# default in more than the keyboard options.
PROFILE_HOSTS = {
    "predator": "predator-3070",
    "nitro": "nitro-3060",
    "absent": None,
    "unknown": "not-a-profile",
    "fixture": "fixture",
}
FIXTURE_OPTIONS = "ctrl:nocaps,caps:super"
READ_REPORT = "Read the recorded hardware profile, when this host has one"


def role_tasks(role: str, names: tuple[str, ...]) -> list[dict]:
    """The named tasks of a role, in the order the role runs them."""
    tasks = yaml.safe_load(text(f"roles/{role}/tasks/main.yml"))
    found = [task for task in tasks if task.get("name") in names]
    require([task["name"] for task in found] == list(names),
            f"{role} does not run {names} once each, in this order")
    return found


def render_profiles(directory: Path) -> dict[str, dict[str, str]]:
    """What the roles' own tasks and templates write for each host profile."""
    group_vars = directory / "group_vars/all"
    group_vars.mkdir(parents=True)
    group_vars.joinpath("host-desktop.yml").write_text(text("group_vars/all/host-desktop.yml"))
    hardware = yaml.safe_load(text("group_vars/all/hardware.yml"))
    hardware["host_profiles"]["fixture"] = {"desktop": {
        "keyboard_layout": "us", "keyboard_variant": "intl",
        "keyboard_options": FIXTURE_OPTIONS,
        "touchpad": {"dwt": "disabled", "middle_emulation": "disabled",
                     "natural_scroll": "disabled", "tap": "disabled"},
    }}
    hardware["host_profile_report_path"] = str(directory) + "/{{ inventory_hostname }}.yml"
    group_vars.joinpath("hardware.yml").write_text(yaml.safe_dump(hardware))
    for host, profile in PROFILE_HOSTS.items():
        (directory / "out" / host).mkdir(parents=True)
        if profile is not None:
            (directory / f"{host}.yml").write_text(f"host_profile: {profile}\n")

    hyprland = ROOT / "roles/host_desktop_hyprland"
    sway = ROOT / "roles/host_desktop_sway"
    defaults = yaml.safe_load((hyprland / "defaults/main.yml").read_text())
    templates = [(str(hyprland / "templates" / item["src"]), item["dest"])
                 for item in defaults["host_desktop_hyprland_config_templates"]]
    templates.append((str(sway / "templates/sway-input.conf.j2"), "sway-input.conf"))
    resolve = (READ_REPORT, "Resolve the per-machine input settings")
    play = directory / "profiles.yml"
    play.write_text(yaml.safe_dump([{
        "name": "Render the input of each host profile", "hosts": "all",
        "gather_facts": False,
        "vars": {"admin_user": "fixture"},
        "vars_files": [str(hyprland / "defaults/main.yml"), str(sway / "defaults/main.yml")],
        "tasks": [
            *role_tasks("host_desktop_common",
                        ("Validate the shared HyperLab desktop product contract",)),
            *role_tasks("host_desktop_hyprland", resolve),
            *role_tasks("host_desktop_sway", resolve),
            *({"name": f"Render {dest}", "ansible.builtin.template": {
                "src": src, "mode": "0600",
                "dest": str(directory / "out") + "/{{ inventory_hostname }}/" + dest}}
              for src, dest in templates),
        ],
    }], sort_keys=False))
    inventory = directory / "inventory.ini"
    inventory.write_text("".join(f"{host} ansible_connection=local\n" for host in PROFILE_HOSTS))
    result = subprocess.run(
        ["ansible-playbook", "-i", str(inventory), str(play)],
        env={**os.environ, "ANSIBLE_NOCOLOR": "1"},
        capture_output=True, text=True, timeout=180, check=False)
    require(result.returncode == 0,
            f"the host profiles did not render: {result.stdout}{result.stderr}")
    return {host: {dest: (directory / "out" / host / dest).read_text(encoding="utf-8")
                   for _, dest in templates} for host in PROFILE_HOSTS}


def check_profile_input() -> None:
    """Caps Lock is a second Super on the Predator, and on no other host."""
    with tempfile.TemporaryDirectory(prefix="hyperlab-profile-input-") as raw:
        rendered = render_profiles(Path(raw))

    def options(host: str) -> str:
        lines = [line.strip() for line in rendered[host]["hyperlab_input.lua"].splitlines()
                 if line.strip().startswith("keyboard_options")]
        require(len(lines) == 1, f"{host}: keyboard_options is set {len(lines)} times")
        return lines[0]

    expected = {"predator": "caps:super", "nitro": "", "absent": "", "unknown": "",
                "fixture": FIXTURE_OPTIONS}
    for host, value in expected.items():
        require(options(host) == f"keyboard_options = {json.dumps(value)},",
                f"{host}: Hyprland got {options(host)!r}, not {value!r}")
        sway = [line.split(maxsplit=1)[1] for line in rendered[host]["sway-input.conf"].splitlines()
                if line.strip().startswith("xkb_options")]
        require(sway == ([value] if value else []), f"{host}: Sway got the options {sway}")

        hint = [line.strip() for line in rendered[host]["hyprlock.conf"].splitlines()
                if "ALT guest" in line]
        name = CAPS_HINT if "caps:super" in value else "SUPER host"
        require(hint == [f"text = {name}  ·  ALT guest  ·  RIGHTCTRL escape"],
                f"{host}: the lock screen says {hint}")
        modifier = [line for line in rendered[host]["hyprland.lua"].splitlines()
                    if line.startswith("local main_mod")]
        require(modifier == ['local main_mod = "SUPER"'],
                f"{host}: the host's modifier is {modifier}")

    # The options are all a profile changes under Hyprland: its other input
    # settings, the bindings and the rest of the lock screen are those of a
    # computer without a recorded profile.
    plain = rendered["absent"]
    for host, value in expected.items():
        files = rendered[host]
        require(files["hyperlab_input.lua"] == plain["hyperlab_input.lua"].replace(
                    'keyboard_options = ""', f"keyboard_options = {json.dumps(value)}"),
                f"{host}: the profile changed more than Hyprland's keyboard options")
        require(files["hyprlock.conf"].replace(CAPS_HINT, "SUPER host") == plain["hyprlock.conf"],
                f"{host}: the lock screen differs in more than its hint")
        require(files["hyprland.lua"] == plain["hyprland.lua"],
                f"{host}: the profile changed the host's bindings")


def configured(source: str) -> list[tuple[str, str, str]]:
    """What the rendered configuration gives hl.config, run by real Lua."""
    lua = shutil.which("lua")
    require(lua is not None, "real Lua is required to execute the configuration")
    rendered = Environment(undefined=StrictUndefined).from_string(source).render(
        host_desktop_hyprland_monitor_scale=1.25)
    with tempfile.TemporaryDirectory(prefix="hyperlab-host-parity-") as directory:
        config = Path(directory) / "hyprland.lua"
        config.write_text(rendered, encoding="utf-8")
        result = subprocess.run(
            [str(lua), "-", str(config)], input=LUA_CONFIG_RECORDER,
            capture_output=True, text=True, timeout=10, check=False)
    require(result.returncode == 0,
            f"the configuration did not run to its end: {result.stderr.strip()}")
    rows = result.stdout.splitlines()
    require(bool(rows) and rows[-1] == "end", "the recorder did not see the end")
    values = []
    for row in rows[:-1]:
        path, kind, value = row.split("\t")
        values.append((path, kind, value))
    return values


def check_display_wake(host: str, guest: str) -> None:
    """Any key or pointer movement turns the host's panel on; a guest has none."""
    values = configured(host)
    for option in DISPLAY_WAKE_OPTIONS:
        given = [(path, kind, value) for path, kind, value in values
                 if path.split(".")[-1].split(":")[-1] == option]
        require(bool(given), f"the host never sets misc.{option}")
        for path, kind, value in given:
            require(path == f"misc.{option}", f"{option} is set outside misc: {path}")
            require((kind, value) == ("boolean", "true"),
                    f"misc.{option} is not true: {kind} {value}")
        require(option not in guest, f"the guest touches display power: {option}")


def main() -> int:
    check_profile_input()

    role = ROOT / "roles/host_desktop_hyprland"
    require(role.is_dir(), "host_desktop_hyprland role is missing")

    defaults = yaml.safe_load(
        text("roles/host_desktop_hyprland/defaults/main.yml")
    )
    shared = yaml.safe_load(
        text("group_vars/all/host-desktop.yml")
    )

    require(
        "host_desktop_hyprland_trust_contract" not in defaults,
        "Hyprland regained private ownership of trust semantics",
    )
    require(
        "host_desktop_hyprland_required_parity" not in defaults,
        "Hyprland regained a private product parity contract",
    )
    require(
        "host_desktop_hyprland_shell_target" not in defaults,
        "Hyprland regained private ownership of the HyperLab Shell",
    )

    tasks = text("roles/host_desktop_hyprland/tasks/main.yml")
    hypr = text(
        "roles/host_desktop_hyprland/templates/hyprland.lua.j2"
    )
    hypr_input = text(
        "roles/host_desktop_hyprland/templates/hyprland-input.lua.j2"
    )
    hypr_idle = text(
        "roles/host_desktop_hyprland/templates/hypridle.conf.j2"
    )
    hypr_lock = text(
        "roles/host_desktop_hyprland/templates/hyprlock.conf.j2"
    )
    hypr_paper = text(
        "roles/host_desktop_hyprland/templates/hyprpaper.conf.j2"
    )
    adapter = text(
        "roles/host_desktop_common/files/"
        "privatestack-compositor-adapter.sh"
    )

    require(
        defaults["host_desktop_hyprland_phase"]
        == "non-active-config",
        "Host Hyprland phase is not non-active-config",
    )
    require(
        defaults["host_desktop_hyprland_config_install_enabled"]
        is True,
        "non-active config installation is not enabled",
    )
    require(
        defaults["host_desktop_hyprland_runtime_enabled"] is False,
        "prerequisite phase unexpectedly enables Hyprland runtime",
    )
    require(
        defaults[
            "host_desktop_hyprland_session_activation_enabled"
        ]
        is False,
        "prerequisite phase unexpectedly activates a Hyprland session",
    )
    require(
        defaults["host_desktop_hyprland_manage_ly"] is False,
        "prerequisite phase unexpectedly manages Ly",
    )
    require(
        defaults["host_desktop_hyprland_preserve_sway_fallback"] is True,
        "Sway fallback is no longer mandatory",
    )
    require(
        defaults["host_desktop_hyprland_preserve_waybar_fallback"] is True,
        "Waybar fallback is no longer mandatory",
    )

    packages = defaults[
        "host_desktop_hyprland_prerequisite_packages"
    ]
    require(
        packages
        == [
            "hyprland",
            "hypridle",
            "hyprlock",
            "hyprpaper",
            "hyprshutdown",
            "hyprpolkitagent",
            "xdg-desktop-portal",
            "xdg-desktop-portal-hyprland",
            "xdg-desktop-portal-gtk",
        ],
        "official prerequisite package set changed",
    )
    require(
        "quickshell" not in packages,
        "Quickshell leaked into the prerequisite phase",
    )
    require(
        "uwsm" not in packages,
        "uwsm was selected before session lifecycle review",
    )

    prerequisite_paths = {
        item["path"]: item["executable"]
        for item in defaults[
            "host_desktop_hyprland_prerequisite_paths"
        ]
    }

    require(
        prerequisite_paths
        == {
            "/usr/bin/Hyprland": True,
            "/usr/bin/hyprctl": True,
            "/usr/bin/hypridle": True,
            "/usr/bin/hyprlock": True,
            "/usr/bin/hyprpaper": True,
            "/usr/bin/hyprshutdown": True,
            "/usr/lib/hyprpolkitagent/hyprpolkitagent": True,
            "/usr/lib/xdg-desktop-portal-hyprland": True,
            "/usr/share/wayland-sessions/hyprland.desktop": False,
            "/usr/share/hypr/hyprland.lua": False,
            (
                "/usr/share/xdg-desktop-portal/"
                "hyprland-portals.conf"
            ): False,
        },
        "package-owned prerequisite artifact contract changed",
    )

    input_defaults = defaults[
        "host_desktop_hyprland_input_defaults"
    ]
    require(
        input_defaults["keyboard_layout"] == "it",
        "Italian must remain the default keyboard layout",
    )
    require(
        input_defaults["keyboard_layout_cycle"] == ["it", "us", "ara"],
        "keyboard cycle changed",
    )

    trust = shared["host_desktop_common_trust_contract"]
    require(
        trust["owner"] == "host",
        "trust identity is not host-owned",
    )
    require(
        trust["guest_self_assignment"] is False,
        "guest trust self-assignment became possible",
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
        "trust rung map changed",
    )
    require(
        trust["classes"]["services"]["gpu_trust_rung"] is False,
        "services became a GPU trust rung",
    )
    require(
        trust["dirty_seamless_window_requires_host_badge"] is True,
        "dirty seamless windows lost host-owned identity",
    )

    product = shared["host_desktop_common_product_contract"]
    shell = product["shell"]

    require(
        defaults["host_desktop_hyprland_monitor_scale"] == 1.0,
        "reviewed physical-host Hyprland scale changed",
    )
    require(
        defaults["host_desktop_hyprland_palette_variants"] == ["trust-model"],
        "Host Hyprland palette parity changed: Trust Model is the only theme",
    )
    require(
        defaults["host_desktop_hyprland_palette_fallback"] == "trust-model",
        "Host Hyprland palette fallback changed",
    )
    require(
        defaults["host_desktop_hyprland_removed_palettes"]
        == ["green", "violet", "blue", "red"],
        "a persisted removed theme no longer falls back to Trust Model",
    )
    require(
        (
            ROOT
            / "themes/trust-model/rendered/"
            "hyperlab-palette-hyprland.lua"
        ).is_file(),
        "trust-model Hyprland runtime palette is missing",
    )

    require(
        product["preferred_compositor"] == "hyprland",
        "Hyprland is no longer the preferred HyperLab compositor",
    )
    require(
        product["supported_compositors"] == ["hyprland", "sway"],
        "HyperLab compositor support contract changed",
    )
    require(
        product["recovery_compositor"] == "sway",
        "Sway recovery ownership disappeared",
    )
    require(
        product["parity_required"] is True,
        "Hyprland/Sway product parity became optional",
    )
    require(
        shell["primary"] == "quickshell",
        "Quickshell is no longer the target shell",
    )
    require(
        shell["phase"] == 2,
        "Quickshell moved into Phase 1",
    )
    require(
        shell["scope"] == "shared",
        "Quickshell became a Hyprland-only shell",
    )
    require(
        shell["fake_controls_allowed"] is False,
        "fake Quickshell controls became allowed",
    )
    require(
        shell["backend_authority"]
        == ["hyperlabctl", "specs", "contracts"],
        "presentation layer gained backend authority",
    )

    forbidden_task_modules = (
        "ansible.builtin.systemd_service:",
        "ansible.builtin.service:",
        "ansible.builtin.command:",
        "ansible.builtin.shell:",
    )

    for marker in forbidden_task_modules:
        require(
            marker not in tasks,
            (
                "prerequisite phase contains forbidden "
                f"mutation module: {marker}"
            ),
        )

    for marker in (
        "community.general.pacman:",
        "ansible.builtin.package_facts:",
        "ansible.builtin.stat:",
        "ansible.builtin.assert:",
        "ansible.builtin.slurp:",
        "ansible.builtin.set_fact:",
        "ansible.builtin.file:",
        "ansible.builtin.template:",
        "ansible.builtin.copy:",
    ):
        require(
            marker in tasks,
            f"prerequisite role missing required module: {marker}",
        )

    require(
        "host_desktop_hyprland_prerequisite_packages" in tasks,
        "package installation is not driven by reviewed defaults",
    )

    for marker in (
        "Create the non-active Host Hyprland config directory",
        "Render the non-active Host Hyprland user configuration",
        "Install the active Host Hyprland palette module",
        "Verify installed non-active Host Hyprland configuration",
        "host_desktop_hyprland_config_templates",
        "hyperlab_palette.lua",
        'remote_src: true',
        'mode: "0700"',
        'mode: "0644"',
    ):
        require(
            marker in tasks,
            f"non-active config installation marker missing: {marker}",
        )

    parsed_tasks = yaml.safe_load(tasks)

    live_verification_names = {
        "Read installed package facts after prerequisite installation",
        "Verify every Host Hyprland prerequisite package is installed",
        "Inspect package-owned Host Hyprland prerequisite artifacts",
        "Verify package-owned Host Hyprland prerequisite artifacts",
    }

    parsed_by_name = {
        item.get("name"): item
        for item in parsed_tasks
        if isinstance(item, dict)
    }

    # LY_LIFECYCLE_POLICY_CONTRACT_V1
    lineinfile_tasks = [
        item
        for item in parsed_tasks
        if isinstance(item, dict)
        and "ansible.builtin.lineinfile" in item
    ]

    require(
        len(lineinfile_tasks) == 1,
        (
            "session lifecycle must contain exactly one "
            "reviewed lineinfile mutation"
        ),
    )

    ly_policy_task = lineinfile_tasks[0]

    require(
        ly_policy_task.get("name")
        == (
            "Restrict Ly discovery to the managed "
            "Custosphera session catalog"
        ),
        "unexpected lineinfile mutation entered the role",
    )

    require(
        ly_policy_task.get("when")
        == "host_desktop_hyprland_session_lifecycle_enabled",
        "Ly discovery policy is not lifecycle-gated",
    )

    ly_policy = ly_policy_task["ansible.builtin.lineinfile"]

    require(
        ly_policy.get("path") == "/etc/ly/config.ini",
        "Ly discovery policy targets an unexpected file",
    )

    require(
        ly_policy.get("regexp")
        == "^{{ item.key | regex_escape }}\\s*=",
        "Ly discovery policy lost targeted replacement",
    )

    require(
        ly_policy.get("line")
        == "{{ item.key }} = {{ item.value }}",
        "Ly discovery policy line rendering changed",
    )

    require(
        ly_policy.get("backup") is False,
        "Ly discovery policy unexpectedly creates backups",
    )

    require(
        ly_policy_task.get("loop")
        == [
            {
                "key": "custom_sessions",
                "value": (
                    "{{ '/etc/ly/hyperlab-sessions/sway:/etc/ly/hyperlab-sessions/hyprland'\n"
                    "   if host_desktop_hyprland_ly_session_order[0] == 'hyperlab-sway.desktop'\n"
                    "   else '/etc/ly/hyperlab-sessions/hyprland:/etc/ly/hyperlab-sessions/sway' }}"
                ),
            },
            {
                "key": "waylandsessions",
                "value": "null",
            },
            {
                "key": "xsessions",
                "value": "null",
            },
            {
                "key": "xinitrc",
                "value": "null",
            },
            {
                "key": "shell",
                "value": "false",
            },
        ],
        "Ly discovery policy set changed",
    )

    require(
        live_verification_names <= parsed_by_name.keys(),
        "live prerequisite verification task set changed",
    )

    for name in sorted(live_verification_names):
        require(
            parsed_by_name[name].get("when")
            == "not ansible_check_mode",
            (
                "live prerequisite verification is not "
                f"check-mode guarded: {name}"
            ),
        )

    install_task_names = {
        "Create the non-active Host Hyprland config directory",
        "Render the non-active Host Hyprland user configuration",
        "Install the active Host Hyprland palette module",
        "Inspect installed non-active Host Hyprland configuration",
        "Verify installed non-active Host Hyprland configuration",
    }

    require(
        install_task_names <= parsed_by_name.keys(),
        "non-active configuration installation task set changed",
    )

    template_task = parsed_by_name[
        "Render the non-active Host Hyprland user configuration"
    ]["ansible.builtin.template"]

    require(
        template_task["src"] == "{{ item.src }}"
        and template_task["dest"]
        == (
            "{{ host_desktop_hyprland_config_dir }}/"
            "{{ item.dest }}"
        )
        and template_task["owner"] == "{{ admin_user }}"
        and template_task["group"] == "{{ admin_user }}"
        and template_task["mode"] == "0644",
        "non-active Hyprland template destination contract changed",
    )

    palette_task = parsed_by_name[
        "Install the active Host Hyprland palette module"
    ]["ansible.builtin.copy"]

    require(
        palette_task["remote_src"] is True
        and palette_task["dest"]
        == (
            "{{ host_desktop_hyprland_config_dir }}/"
            "hyperlab_palette.lua"
        )
        and palette_task["owner"] == "{{ admin_user }}"
        and palette_task["group"] == "{{ admin_user }}"
        and palette_task["mode"] == "0644",
        "Hyprland palette installation contract changed",
    )

    bricks = yaml.safe_load(text("group_vars/all/bricks.yml"))

    require(
        bricks["brick_requires"]["host_desktop_hyprland"]
        == ["host_desktop_sway"],
        "migration brick prerequisite changed",
    )
    require(
        bricks["brick_playbooks"]["host_desktop_hyprland"]
        == "playbooks/host-desktop-hyprland.yml",
        "migration brick mount changed",
    )

    mount_path = ROOT / "playbooks/host-desktop-hyprland.yml"
    require(
        mount_path.is_file(),
        "targeted prerequisite mount playbook is missing",
    )

    mount = yaml.safe_load(
        mount_path.read_text(encoding="utf-8")
    )

    require(
        len(mount) == 1
        and mount[0].get("hosts") == "hypervisor"
        and mount[0].get("become") is True,
        "prerequisite mount lost its privileged host-only boundary",
    )

    mount_roles = mount[0].get("roles", [])

    require(
        len(mount_roles) == 2
        and isinstance(mount_roles[0], dict)
        and mount_roles[0].get("role") == "brick_guard"
        and mount_roles[0].get("vars", {}).get(
            "brick_guard_brick"
        )
        == "host_desktop_hyprland"
        and mount_roles[1] == "host_desktop_hyprland",
        "prerequisite playbook lost its brick guard or role order",
    )


    for active_path in (
        "playbooks/foundation.yml",
        "playbooks/lab.yml",
        "playbooks/host-desktop-sway.yml",
    ):
        require(
            "host_desktop_hyprland" not in text(active_path),
            f"Hyprland prerequisite role leaked into active path: {active_path}",
        )

    require(
        (ROOT / "roles/host_desktop_sway").is_dir(),
        "proven Sway role disappeared",
    )
    require(
        (ROOT / "playbooks/host-desktop-sway.yml").is_file(),
        "Sway recovery playbook disappeared",
    )

    # Hyprland 0.55+ primary configuration is Lua.
    require(
        not (
            role
            / "templates"
            / "hyprland.conf.j2"
        ).exists(),
        "deprecated host hyprlang config returned",
    )
    require(
        not (
            role
            / "templates"
            / "hyprland-input.conf.j2"
        ).exists(),
        "deprecated host hyprlang input returned",
    )

    for template_name in (
        "hyprland.lua.j2",
        "hyprland-input.lua.j2",
        "hypridle.conf.j2",
        "hyprlock.conf.j2",
        "hyprpaper.conf.j2",
    ):
        require(
            (
                role
                / "templates"
                / template_name
            ).is_file(),
            f"non-active render candidate missing: {template_name}",
        )

    for marker in (
        "hl.monitor({",
        'output = ""',
        'mode = "preferred"',
        'position = "auto"',
        (
            "scale = "
            "{{ host_desktop_hyprland_monitor_scale }},"
        ),
        "hl.config({",
        "hl.bind(",
        "hl.dsp.exec_cmd(",
        "hl.dsp.window.fullscreen({",
        "hl.dsp.window.float({",
        "hl.dsp.focus({",
        "hl.dsp.window.move({",
        "hl.dsp.window.resize({",
        "hl.dsp.submap(",
        "hl.define_submap(",
    ):
        require(
            marker in hypr,
            f"current Hyprland Lua API marker missing: {marker}",
        )

    for old_syntax in (
        "bind = ",
        "bindel = ",
        "bindl = ",
        "source = ",
        "$mainMod",
    ):
        require(
            old_syntax not in hypr,
            f"deprecated hyprlang syntax remains: {old_syntax}",
        )

    for marker in (
        'local palette = require("hyperlab_palette")',
        "active_border = palette.active_border",
        "inactive_border = palette.inactive_border",
    ):
        require(
            marker in hypr,
            f"single-source Hyprland palette marker missing: {marker}",
        )

    require(
        'hl.on("hyprland.start"' not in hypr,
        "non-active candidate gained Hyprland startup actions",
    )

    for marker in (
        "HYPERLAB_NON_ACTIVE_RENDER: hyprpaper",
        "HYPERLAB_NON_ACTIVE_RENDER: hypridle",
        "HYPERLAB_NON_ACTIVE_RENDER: hyprpolkitagent",
    ):
        require(
            marker in hypr,
            f"non-active lifecycle marker missing: {marker}",
        )

    for marker in (
        "lock_cmd = /usr/local/bin/privatestack-lock",
        "timeout = 600",
        "timeout = 900",
        (
            "on-timeout = /usr/local/bin/"
            "privatestack-compositor-adapter dpms disable"
        ),
        (
            "on-resume = /usr/local/bin/"
            "privatestack-compositor-adapter dpms enable"
        ),
    ):
        require(
            marker in hypr_idle,
            f"hypridle render contract missing: {marker}",
        )

    require(
        "hyprctl" not in hypr_idle,
        "hypridle regained direct Hyprland IPC",
    )

    check_display_wake(
        hypr, text("roles/guest_desktop_hyprland/templates/hyprland.lua.j2")
    )

    for marker in (
        "hide_cursor = true",
        "immediate_render = true",
        # A dedicated static product asset, so a locked screen cannot leak a
        # blurred desktop or a rotated trust-pool wallpaper.
        "path = /usr/share/backgrounds/hyperlab/lock.png",
        "color = rgb(17, 19, 25)",
        "blur_passes = 0",
        "text = cmd[update:1000] date +%H:%M",
        "input-field {",
    ):
        require(
            marker in hypr_lock,
            f"hyprlock render contract missing: {marker}",
        )

    # Comments explain the rule; the rendered directives must obey it.
    hypr_lock_body = "\n".join(
        line for line in hypr_lock.splitlines()
        if not line.lstrip().startswith("#")
    ).lower()

    image_paths = [line.strip() for line in hypr_lock_body.splitlines()
                   if line.strip().startswith("path =")]
    require(image_paths == ["path = /usr/share/backgrounds/hyperlab/lock.png"],
            "Hyprlock gained an image path outside the static Guardian lock image")
    for forbidden in (
        "screenshot",
        "trust",
        "lockscreen.png",
        "onclick",
        "reload_cmd",
    ):
        require(
            forbidden not in hypr_lock_body,
            f"lock surface gained session-revealing content: {forbidden}",
        )

    require(
        "swaylock" not in hypr_lock,
        "Hyprland lock candidate depends on swaylock",
    )

    require(
        "splash = false" in hypr_paper
        and "ipc = true" in hypr_paper,
        "hyprpaper IPC-only candidate changed",
    )
    require(
        "wallpaper {" not in hypr_paper
        and "preload =" not in hypr_paper,
        "hyprpaper candidate stole dynamic wallpaper policy",
    )

    theme_helper = text(
        "roles/host_desktop_sway/files/privatestack-theme.sh"
    )
    require(
        "hyperlab-palette-hyprland.lua" in theme_helper
        and "hyperlab_palette.lua" in theme_helper,
        "theme controller no longer publishes the active Hyprland palette",
    )

    common_tasks = text(
        "roles/host_desktop_common/tasks/main.yml"
    )
    require(
        "dest: /usr/share/backgrounds/hyperlab/lock.png" in common_tasks,
        "the lock surface references an unmanaged identity asset",
    )
    require(
        "dest: /usr/share/backgrounds/hyperlab/product.png" in common_tasks,
        "the product wallpaper is not deployed by the shared role",
    )

    adapter_contract = defaults[
        "host_desktop_hyprland_compositor_adapter"
    ]
    require(
        adapter_contract["api_version"] == 1,
        "compositor adapter API version changed",
    )
    require(
        adapter_contract["future_installed_path"]
        == "/usr/local/bin/privatestack-compositor-adapter",
        "future compositor adapter path changed",
    )
    require(
        adapter_contract["high_level_helpers_rewired"] is True,
        "accepted high-level helper rewire disappeared",
    )

    require(
        defaults["host_desktop_hyprland_compositor_coupled_helpers"] == [],
        "accepted helpers regained direct compositor coupling",
    )

    for marker in (
        "switchxkblayout",
        "hyprpaper",
        "hl.dsp.window.fullscreen",
        "hl.dsp.window.set_prop",
        "hl.dsp.dpms",
        "focused-window",
        "hyprshutdown",
    ):
        require(
            marker in adapter,
            f"compositor adapter primitive missing: {marker}",
        )

    require(
        'keyboard_layout = '
        '"{{ host_desktop_hyprland_input_defaults.'
        "keyboard_layout_cycle | join(',') }}\""
        in hypr_input,
        "input Lua module no longer renders the reviewed layout cycle",
    )

    for marker in (
        'for workspace = 1, 9 do',
        'main_mod .. " + " .. key',
        'main_mod .. " + SHIFT + " .. key',
        "hl.dsp.window.resize({",
        # The preferred session reaches every HyperLab surface through the
        # shell's fixed IPC receivers. The GTK routes below survive as
        # recovery documentation, never as a binding.
        "ipc call launcher toggle",
        "ipc call workspace machines",
        "ipc call workspace diagnostics",
        "ipc call workspace controls",
        "HYPERLAB_PARITY_ROUTE:",
        "hyperlabctl doctor",
        "hyperlabctl open looking-glass",
        "hyperlabctl open console",
        "wpctl set-volume -l 1.25",
        "@DEFAULT_AUDIO_SINK@ 5%+",
        "wpctl set-mute",
        "brightnessctl set +5%",
        "privatestack-screenshot full",
        "privatestack-screenshot region",
        "privatestack-screenshot report",
        "/usr/local/bin/privatestack-lock",
        "HYPERLAB_QUICKSHELL_PHASE=2",
    ):
        require(
            marker in hypr,
            f"Hyprland parity marker missing: {marker}",
        )

    for boundary in (
        "keyboard-cycle",
        "machine-theme-key",
        "theme-cycle",
        "wallpaper-mode",
        "controls-menu",
        "opacity-toggle",
        "bar-toggle",
    ):
        require(
            f"HYPERLAB_PARITY_ADAPTER_READY: {boundary}"
            in hypr,
            f"accepted adapter route missing: {boundary}",
        )

    # No detached HyperLab surface may be bound in the preferred session.
    for forbidden in (
        'exec_cmd(\n        "/usr/local/bin/privatestack-hyperlab-domains ',
        "--surface drawer --section diagnostics",
        "--surface overlay --section vms",
        "privatestack-controls",
        "privatestack-powermenu",
    ):
        require(
            forbidden not in hypr,
            f"legacy detached HyperLab route returned to Hyprland: {forbidden}",
        )

    for boundary in (
        "wallpaper-daemon",
        "idle-dpms",
    ):
        require(
            f"HYPERLAB_PARITY_ADAPTER_REQUIRED: {boundary}"
            in hypr,
            f"pending runtime adapter gate disappeared: {boundary}",
        )

    # High-level policy helpers must no longer own compositor IPC.
    helper_sources = {
        "keyboard": text(
            "roles/host_desktop_sway/files/privatestack-keyboard.sh"
        ),
        "theme": text(
            "roles/host_desktop_sway/files/privatestack-theme.sh"
        ),
        "controls": text(
            "roles/host_desktop_sway/files/privatestack-controls.sh"
        ),
        # Compositor-neutral helpers live in host_desktop_common.
        "opacity": text(
            "roles/host_desktop_common/files/privatestack-opacity-toggle.sh"
        ),
        "waybar": text(
            "roles/host_desktop_sway/files/privatestack-waybar.sh"
        ),
        "power": text(
            "roles/host_desktop_sway/files/privatestack-powermenu.sh"
        ),
    }

    for name, source in helper_sources.items():
        require(
            "swaymsg" not in source and "hyprctl" not in source,
            f"{name} regained direct compositor IPC",
        )

    legacy_lock = text(
        "roles/host_desktop_sway/files/privatestack-swaylock.sh"
    )
    generic_lock = text(
        "roles/host_desktop_common/files/privatestack-lock.sh"
    )
    require(
        "privatestack-lock" in legacy_lock,
        "Sway lock compatibility route disappeared",
    )
    require(
        "swaylock" in generic_lock and "hyprlock" in generic_lock,
        "generic lock lost one compositor backend",
    )

    qml = list(role.rglob("*.qml"))
    require(
        not qml,
        "prerequisite phase unexpectedly contains Quickshell/QML",
    )

    print(
        "HyperLab host Hyprland Lua static parity contract: OK"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
