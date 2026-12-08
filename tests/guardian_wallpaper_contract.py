#!/usr/bin/env python3
"""Check the original Guardian's static wallpapers.

The stills are frames of tools/wallpaper/guardian/shaders/guardian.frag, pinned in
STILLS.sha256. Wherever qml6, xvfb-run and the recorded Mesa are installed,
the neutral guest still is re-rendered and must give the committed pixels.
The composer for custom network colours, the lock placement and the PNG
codec are covered by tests/test_guardian_wallpaper.py, run here.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Guardian wallpaper contract: {message}")


def main() -> int:
    check = subprocess.run(
        [sys.executable, str(ROOT / "tools/wallpaper/render_guardian_stills.py"), "--check", "neutral.png"],
        capture_output=True, text=True, timeout=900, check=False)
    print((check.stdout + check.stderr).strip())
    require(check.returncode == 0, "the stills differ from the original shader")
    shaders = subprocess.run(["bash", str(ROOT / "tools/build-shaders.sh"), "--check",
                              str(ROOT / "tools/wallpaper/guardian/shaders")],
                             capture_output=True, text=True, timeout=300, check=False)
    print((shaders.stdout + shaders.stderr).strip())
    require(shaders.returncode == 0, "the Guardian shader and its .qsb differ from SHADERS.sha256")
    sys.path.insert(0, str(ROOT / "tests"))
    suite = unittest.defaultTestLoader.loadTestsFromName("test_guardian_wallpaper")
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    require(result.wasSuccessful(), "the Guardian wallpaper tests failed")
    print("Guardian wallpaper contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
