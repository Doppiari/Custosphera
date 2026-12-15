#!/usr/bin/env python3
"""Structural contract for the one installed theme, Trust Model, and the wallpaper modes."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / "roles/host_desktop_sway/files/privatestack-theme.sh"


def wallpaper_migration_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="wallpaper-migration-") as directory:
        fixture = Path(directory)
        config = fixture / "config/hyperlab"
        state = fixture / "state/hyperlab"
        personal = fixture / "personal"
        trust = fixture / "trust/host"
        for path in (config, state, trust):
            path.mkdir(parents=True)
        guardian = fixture / "guardian.png"
        guardian.touch()
        for name in ("01.png", "02.png"):
            (trust / name).touch()
        adapter = fixture / "adapter"
        adapter.write_text(
            '#!/bin/sh\n'
            'test "$1" = wallpaper-set && test "$#" -eq 2 || exit 2\n'
            'if test -e "$RETRY"; then mv "$RETRY" "$RETRY.used"; exit 1; fi\n'
            'test ! -e "$REJECT" || exit 1\n'
            'printf "%s\\n" "$2" >"$WALLPAPER_LOG"\n',
            encoding="utf-8",
        )
        adapter.chmod(0o700)
        env = {
            "PATH": os.defpath,
            "XDG_CONFIG_HOME": str(config.parent),
            "XDG_STATE_HOME": str(state.parent),
            "XDG_DATA_HOME": str(fixture / "data"),
            "HYPERLAB_PERSONAL_WALLPAPER_ROOT": str(personal),
            "HYPERLAB_TRUST_WALLPAPER_ROOT": str(trust.parent),
            "HYPERLAB_PRODUCT_WALLPAPER": str(guardian),
            "HYPERLAB_COMPOSITOR_ADAPTER": str(adapter),
            "WALLPAPER_LOG": str(fixture / "wallpaper"),
            "RETRY": str(fixture / "retry"),
            "REJECT": str(fixture / "reject"),
        }

        def controller(*args: str, ok: bool = True) -> str:
            result = subprocess.run(
                ["bash", str(CONTROLLER), *args],
                env=env, capture_output=True, text=True, timeout=5, check=False,
            )
            require((result.returncode == 0) == ok, f"{args}: {result.stderr}")
            return result.stdout.strip()

        def selected(image: Path) -> None:
            require((fixture / "wallpaper").read_text().strip() == str(image),
                    f"compositor received the wrong wallpaper for {image.name}")
            require((state / "desktop-wallpaper").read_text().strip() == str(image),
                    "the last applied wallpaper disagrees with the compositor")

        # Fresh install. The first compositor request can precede IPC readiness.
        (fixture / "retry").touch()
        controller("wallpaper-start")
        selected(guardian)
        require((fixture / "retry.used").exists(), "startup did not retry IPC")
        require(controller("current") == "trust-model", "fresh theme fallback drifted")

        theme = config / "theme"
        wallpaper_mode = config / "wallpaper-mode"
        pool = config / "personal-wallpaper-pool"
        wallpaper_mode.write_text("personal\n", encoding="utf-8")
        index = state / "wallpaper-index"
        for old_theme in ("green", "violet", "blue", "red"):
            directory = personal / old_theme
            directory.mkdir()
            for name in ("01.png", "02.png", "03.png"):
                (directory / name).write_bytes(name.encode())
            theme.write_text(old_theme + "\n", encoding="utf-8")
            index.write_text("2\n", encoding="utf-8")
            controller("wallpaper-start")
            selected(directory / "03.png")
            require(theme.read_text().strip() == "trust-model", "legacy theme was kept")
            require(pool.read_text().strip() == old_theme, "personal pool was lost")
            require(wallpaper_mode.read_text().strip() == "personal", "personal mode was lost")
            controller("wallpaper-start")
            selected(directory / "03.png")
            require((directory / "03.png").read_bytes() == b"03.png", "personal image was rewritten")
            require(json.loads(controller("mode-json"))["class"] == "personal",
                    "personal mode is labelled as the trust pool")
            controller("next", "--quiet")
            selected(directory / "01.png")

        (fixture / "reject").touch()
        controller("next", "--quiet", ok=False)
        selected(personal / "red/01.png")
        require(index.read_text().strip() == "0", "failed IPC advanced the saved index")
        controller("mode-set", "product", ok=False)
        selected(personal / "red/01.png")
        require(controller("mode") == "personal", "failed IPC replaced the saved preference")
        (fixture / "reject").unlink()
        pool.write_text("../outside\n", encoding="utf-8")
        controller("wallpaper-start")
        selected(trust / "01.png")
        require(json.loads(controller("mode-json"))["class"] == "fallback",
                "missing personal pool did not report its fallback")
        require(wallpaper_mode.read_text().strip() == "personal", "fallback changed the preference")


def require(condition: bool, message: str) -> None:
    if not condition: raise SystemExit(f"desktop theme contract: {message}")
def text(relative: str) -> str: return (ROOT / relative).read_text(encoding="utf-8")
def main() -> int:
    sway = text("roles/host_desktop_sway/files/sway.config")
    for marker in (
        "privatestack-waybar toggle", "privatestack-theme cycle",
        "privatestack-theme mode-toggle", "privatestack-theme daemon",
        "privatestack-hyperlab-session",
        "/usr/share/backgrounds/hyperlab/product.png",
    ): require(marker in sway, f"Sway integration missing: {marker}")
    theme = text("roles/host_desktop_sway/files/privatestack-theme.sh")
    for marker in (
        "readonly themes=(trust-model)",
        "removed_theme() { case ${1:-} in green|violet|blue|red) return 0",
        "is the only installed theme", "local value=product",
        "personal_wallpaper_count", "active_wallpaper_count",
        "personal_pool_file", "personal_wallpaper_root", "wallpaper_mode_file",
        "mode-toggle", "mode-json", "hyperlab-palette-swaylock.conf",
        "/usr/share/backgrounds/hyperlab/lock.png",
    ): require(marker in theme, f"theme controller missing: {marker}")
    palette_tasks = text("roles/host_desktop_sway/tasks/palette.yml")
    host_tasks = text("roles/host_desktop_sway/tasks/main.yml")
    host_defaults = text("roles/host_desktop_sway/defaults/main.yml")
    require(
        "hyperlab-palette-hyprland.lua" in host_defaults,
        "Hyprland palette is not published in the shared runtime pool",
    )
    for marker in (
        "Inspect the persisted runtime theme",
        "Resolve the active runtime palette",
        "host_desktop_sway_active_palette",
        "Refuse an invalid persisted runtime palette",
        "Seed the persisted runtime theme without overwriting a user toggle",
        "Seed the wallpaper preference without overwriting the user's choice",
    ):
        require(marker in palette_tasks, f"runtime theme preservation missing: {marker}")
    require(
        "themes/{{ host_desktop_sway_active_palette }}/rendered/{{ item.src }}" in palette_tasks,
        "active palette copies must follow the persisted theme, not the repository default",
    )
    for removed in ("green", "violet", "blue", "red"):
        require(f"/usr/share/hyperlab/palettes/{removed}" in host_tasks,
                f"the host keeps the removed {removed} palette")
        require(not (ROOT / f"roles/host_desktop_sway/files/palette/{removed}").exists()
                and not (ROOT / f"roles/host_desktop_sway/files/wallpapers/{removed}").exists(),
                f"the repository still carries the removed {removed} theme")
    public = "/usr/share/backgrounds/privatestack/public"
    require(f"{public}\n" not in host_tasks, "upgrade removes unrelated wallpaper directories")
    for removed in ("frog", "green", "violet", "blue", "red"):
        require(f"{public}/{removed}\n" in host_tasks, f"upgrade keeps the {removed} wallpaper pool")
    require(
        "superfile" not in palette_tasks.lower(),
        "retired Superfile palette still has active ownership",
    )
    require(
        "superfile" not in theme.lower(),
        "theme controller still copies retired Superfile assets",
    )
    require(
        "hyperlab-palette-gtk.css" in palette_tasks
        and "gtk-3.0/gtk.css" in host_tasks
        and "gtk-4.0/gtk.css" in host_tasks,
        "managed GTK palette is no longer the file-manager visual source of truth",
    )

    status = text("roles/host_desktop_sway/files/privatestack-swaybar-status.py")
    require('"trust-model"' in status, "fallback Swaybar palette missing: trust-model")
    for removed in ("green", "violet", "blue", "red"):
        require(f'"{removed}"' not in status, f"fallback Swaybar still offers {removed}")
    require('block("wallpaper"' in status and '"mode-toggle"' in status,
            "fallback wallpaper toggle missing")
    waybar = text("roles/host_desktop_sway/files/waybar.jsonc")
    require('"custom/wallpaper-mode"' in waybar and '"signal": 9' in waybar,
            "Waybar wallpaper-mode toggle missing")
    variant = "trust-model"
    lock = ROOT / f"themes/{variant}/rendered/hyperlab-palette-swaylock.conf"
    require(lock.is_file(), f"swaylock palette missing: {variant}")
    content = lock.read_text(encoding="utf-8")
    require("ring-color=" in content and "inside-wrong-color=" in content,
            f"swaylock colors incomplete: {variant}")
    hyprland = ROOT / f"themes/{variant}/rendered/hyperlab-palette-hyprland.lua"
    require(hyprland.is_file(), f"Hyprland palette missing: {variant}")
    hyprland_content = hyprland.read_text(encoding="utf-8")
    require("\\n" not in hyprland_content,
            f"Hyprland palette contains literal newline escapes: {variant}")
    require(hyprland_content.splitlines()[1] == "return {"
            and hyprland_content.splitlines()[-1] == "}",
            f"Hyprland palette is not a Lua return-table module: {variant}")
    for marker in (
        "Generated by theme_render.py; do not edit by hand.",
        "active_border = ", "inactive_border = ", "urgent_border = ",
        "dom_clean = ", "dom_dev = ", "dom_lab = ", "dom_dirty = ", "dom_services = ",
    ):
        require(marker in hyprland_content, f"Hyprland palette incomplete: {variant}: {marker}")
    require("wallpapers/personal/" in text(".gitignore"),
            "personal wallpaper ignore rule missing")
    hyprpaper = text("roles/host_desktop_hyprland/files/hyperlab-hyprpaper.service")
    require("ExecStartPost=-/usr/bin/timeout 5s /usr/local/bin/privatestack-theme wallpaper-start"
            in hyprpaper, "Hyprland no longer restores the user's wallpaper on login")
    wallpaper_migration_contract()
    print("Custosphera one-theme and wallpaper-mode contract: OK")
    return 0
if __name__ == "__main__": raise SystemExit(main())
