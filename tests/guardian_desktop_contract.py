#!/usr/bin/env python3
"""Check the Guardian's shader and the component that draws it in the shell.

The shell carries the shader that drew the committed stills: the same source
and the same compiled package, byte for byte. Where xvfb-run, qml6 and the
recorded Mesa are installed, the shell's own component in the theme's silver
draws the host still again, at rest, and must give the bytes of the committed
PNG. Where one of them is missing the contract says which check it skipped.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab"
STILLS = ROOT / "tools/wallpaper/guardian"

sys.path.insert(0, str(STILLS.parent))
from render_guardian_stills import HOST_DIR, RENDERER, render  # noqa: E402

WIDTH, HEIGHT = "3200", "1800"
HOST_STILL = ROOT / HOST_DIR / f"guardian-host-{WIDTH}x{HEIGHT}.png"
SILVER = re.compile(r"^ *readonly property color guardianSilver: (\S.*)$", re.MULTILINE)


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise SystemExit(f"Guardian desktop contract: {detail}")


def shaders() -> None:
    for name in ("guardian.frag", "guardian.frag.qsb"):
        shell = QML / "shaders" / name
        require(shell.is_file() and not shell.is_symlink(), f"the shell's {name} is not a regular file")
        require(shell.read_bytes() == (STILLS / "shaders" / name).read_bytes(),
                f"the shell's {name} is not the one that drew the stills")
    check = subprocess.run(["bash", str(ROOT / "tools/build-shaders.sh"), "--check"],
                           cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    print((check.stdout + check.stderr).strip())
    require(check.returncode == 0, "the shell's shaders differ from their SHADERS.sha256")


def static_pixels(scratch: Path) -> None:
    """Draw the host still with the shell's component in the place of the tools' effect."""
    source = (STILLS / "still.qml").read_text(encoding="utf-8")
    require(source.count("    ShaderEffect {") == 1 and source.count("\n    Timer {") == 1,
            "still.qml no longer has one ShaderEffect before one Timer")
    before, rest = source.split("    ShaderEffect {")
    silver = SILVER.findall((QML / "Theme.qml").read_text(encoding="utf-8"))
    require(len(silver) == 1, "Theme.qml does not have one guardianSilver")
    shutil.copyfile(QML / "GuardianArtwork.qml", scratch / "GuardianArtwork.qml")
    (scratch / "shaders").symlink_to(QML / "shaders", target_is_directory=True)
    scene = scratch / "still.qml"
    scene.write_text(f"""{before}    GuardianArtwork {{
        anchors.fill: parent
        colour: {silver[0]}
    }}

    Timer {{{rest.split("    Timer {")[1]}""", encoding="utf-8")

    png, renderer = render({"width": WIDTH, "height": HEIGHT}, scene=scene)
    recorded = RENDERER.read_text(encoding="utf-8").strip()
    if renderer != recorded:
        print(f"Guardian desktop: host still re-render skipped: {renderer}, recorded with {recorded}")
        return
    require(png == HOST_STILL.read_bytes(),
            f"the shell's Guardian at rest is not the committed {HOST_STILL.name}")
    print(f"Guardian desktop: the shell's component drew {HOST_STILL.name} again with {renderer}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--section", choices=("all", "shaders", "pixels"), default="all")
    section = parser.parse_args().section
    if section in ("all", "shaders"):
        shaders()
    if section in ("all", "pixels"):
        missing = [tool for tool in ("xvfb-run", "qml6") if not shutil.which(tool)]
        if missing:
            print(f"Guardian desktop: host still re-render skipped: {' and '.join(missing)} not found")
        else:
            with tempfile.TemporaryDirectory(prefix="guardian-desktop-") as directory:
                static_pixels(Path(directory))
    print("Guardian desktop contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
