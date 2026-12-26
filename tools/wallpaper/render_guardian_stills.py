#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the static Guardian wallpapers from the original shader.

Each still is one frame of tools/wallpaper/guardian/still.qml, drawn by qml6
on a virtual X display (xvfb-run) with Mesa's software rasteriser, so the
pixels do not depend on the GPU of the machine that renders them. Qt writes
a PPM and guardian_png encodes it. STILLS.sha256 pins every committed still
and RENDERER names the qml6 and Mesa that drew them: --check always checks
the digests and, with the same renderer installed, re-renders the stills
named on the command line (all of them by default) and compares pixels.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from guardian_png import decode, encode, read_ppm
from render_guardian import HOST, NEUTRAL_GUEST, palette_domains

ROOT = Path(__file__).resolve().parents[2]
GUARDIAN = Path(__file__).with_name("guardian")
MANIFEST = GUARDIAN / "STILLS.sha256"
RENDERER = GUARDIAN / "RENDERER"
HOST_DIR = "roles/host_desktop_common/files/wallpapers"
GUEST_DIR = "roles/guest_desktop_hyprland/files/guardian"
# The sleeping Guardian sits low, below the lockers' clock, date and
# password field. In guardian.frag the hood's ellipse is centred 0.98 R above
# the sphere with a radius of 0.27 R, and R is 0.29 of the frame at zoom 1:
# the tip of the hood is 1.25 R above the sphere, times the zoom.
LOCK = {"eyes": "0", "lit": "0.22", "scale": "0.62", "centre": "0.83"}
HOOD_ABOVE_SPHERE = 1.25 * 0.29


def stills() -> dict[str, dict[str, str]]:
    table = {
        # 3200x1800 fills 2560x1600 without enlarging and keeps the grain of
        # the original under the repository's 5 MiB limit for one file.
        f"{HOST_DIR}/guardian-host-3200x1800.png": {"width": "3200", "height": "1800", "colour": HOST},
        f"{HOST_DIR}/guardian-lock-3840x2160.png": {"width": "3840", "height": "2160", "colour": HOST, **LOCK},
    }
    guests = {token.removeprefix("dom_"): colour for token, colour in palette_domains().items()
              if token != "dom_host"}
    guests["neutral"] = NEUTRAL_GUEST
    for name, colour in sorted(guests.items()):
        table[f"{GUEST_DIR}/{name}.png"] = {"width": "1920", "height": "1080", "colour": colour}
    for name, colour in (("black", "#000000"), ("white", "#ffffff")):
        table[f"tools/wallpaper/guardian/basis-{name}-1920x1080.png"] = {
            "width": "1920", "height": "1080", "colour": colour}
    return table


def environment() -> dict[str, str]:
    return {**os.environ, "LIBGL_ALWAYS_SOFTWARE": "1", "QSG_RHI_BACKEND": "opengl",
            "QT_QPA_PLATFORM": "xcb", "QT_LOGGING_RULES": "qt.rhi.general=true",
            "QT_FORCE_STDERR_LOGGING": "1"}


def command(parameters: dict[str, str], out: Path, scene: Path = GUARDIAN / "still.qml") -> list[str]:
    width, height = parameters["width"], parameters["height"]
    return ["xvfb-run", "-a", "-s", f"-screen 0 {width}x{height}x24", "qml6", str(scene),
            *(f"--{key}={value}" for key, value in parameters.items()), f"--out={out}"]


def render(parameters: dict[str, str], *, scene: Path = GUARDIAN / "still.qml") -> tuple[bytes, str]:
    """One still as a PNG, and the renderer that drew it."""
    with tempfile.TemporaryDirectory() as scratch:
        frame = Path(scratch) / "frame.ppm"
        result = subprocess.run(command(parameters, frame, scene), capture_output=True, text=True,
                                timeout=600, env=environment(), check=False)
        if result.returncode != 0 or not frame.is_file():
            raise RuntimeError(f"qml6 could not render the Guardian: {result.stderr.strip()[-400:]}")
        width, height, pixels = read_ppm(frame.read_bytes())
    if (str(width), str(height)) != (parameters["width"], parameters["height"]):
        raise RuntimeError("the virtual display cut the frame")
    found = re.search(r"OpenGL VENDOR: Mesa RENDERER: (llvmpipe \(LLVM [0-9.]+)[^)]*\) "
                      r"VERSION: .*?(Mesa \S+)", result.stderr)
    if not found:
        raise RuntimeError("the frame was not drawn by Mesa's software rasteriser")
    return encode(width, height, pixels), f"{found.group(2)} {found.group(1)})"


def installed() -> bool:
    return all(shutil.which(tool) for tool in ("xvfb-run", "qml6"))


def build() -> int:
    renderers, lines = set(), []
    for relative, parameters in stills().items():
        png, renderer = render(parameters)
        renderers.add(renderer)
        (ROOT / relative).write_bytes(png)
        lines.append(f"{sha256(png).hexdigest()}  {relative}")
        print(lines[-1])
    if len(renderers) != 1:
        raise RuntimeError(f"the stills were drawn by different renderers: {sorted(renderers)}")
    RENDERER.write_text(renderers.pop() + "\n")
    MANIFEST.write_text("\n".join(lines) + "\n")
    return 0


def check(names: list[str]) -> int:
    recorded = dict(reversed(line.split("  ", 1)) for line in MANIFEST.read_text().splitlines())
    table = stills()
    problems = sorted(set(table) ^ set(recorded))
    for relative, digest in recorded.items():
        path = ROOT / relative
        if not path.is_file() or path.is_symlink() or sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{relative} (digest)")
    if problems:
        print("Guardian stills differ from STILLS.sha256: " + ", ".join(problems), file=sys.stderr)
        return 1
    if not installed():
        print("Guardian stills: digests OK; re-render skipped: xvfb-run or qml6 not found")
        return 0
    chosen = [relative for relative in table if not names or Path(relative).name in names]
    for relative in chosen:
        png, renderer = render(table[relative])
        if renderer != RENDERER.read_text().strip():
            print(f"Guardian stills: digests OK; re-render skipped: {renderer}, "
                  f"recorded with {RENDERER.read_text().strip()}")
            return 0
        if decode(png) != decode((ROOT / relative).read_bytes()):
            print(f"Guardian stills: {relative} does not re-render to the committed pixels", file=sys.stderr)
            return 1
    print(f"Guardian stills: digests OK; re-rendered {len(chosen)} with {renderer}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check the committed stills")
    parser.add_argument("names", nargs="*", help="with --check, re-render only these files")
    args = parser.parse_args()
    try:
        return check(args.names) if args.check else build()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Guardian stills: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
