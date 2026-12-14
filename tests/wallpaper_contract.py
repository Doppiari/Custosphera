#!/usr/bin/env python3
"""Contract for the removed public pools and untracked personal wallpaper data.

Green, Violet, Blue and Red and their twenty-image public nature pools were
removed on 2026-12-09: Trust Model is the only theme, and its wallpapers are
the Guardian and the trust pool. Personal wallpapers stay the user's own and
never enter the repository.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POOL = ROOT / "roles/host_desktop_sway/files/wallpapers"
REMOVED = ("green", "violet", "blue", "red")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"wallpaper contract: {message}")


def main() -> int:
    for theme in REMOVED:
        require(not (POOL / theme).exists(), f"the removed {theme} public pool is back")
    require(not (POOL / "personal").exists(),
            "personal wallpaper data must never exist in the repository tree")
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
    require("roles/host_desktop_sway/files/wallpapers/personal/" in ignored,
            "repository-local personal pool is not explicitly ignored")
    require("personal-wallpapers/" in ignored,
            "package-staging personal pool is not explicitly ignored")
    print("removed public pools and personal wallpaper boundary contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
