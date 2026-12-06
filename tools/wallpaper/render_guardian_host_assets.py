#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the three static host Guardian PNGs from the approved SVG."""
import argparse
from hashlib import sha256
from pathlib import Path
import xml.etree.ElementTree as ET

from render_guardian import domain_colour, guardian, rasterize, render

DESKTOP = "guardian-host-3840x2160.png"
LOCK = "guardian-lock-3840x2160.png"
MEDALLION = "guardian-lock-symbol-480x420.png"
SIZES = {DESKTOP: (3840, 2160), LOCK: (3840, 2160), MEDALLION: (480, 420)}


def host_sources():
    colour = domain_colour("host")
    return {
        DESKTOP: render(colour, *SIZES[DESKTOP]),
        LOCK: render(colour, *SIZES[LOCK], sway_lock=True),
        MEDALLION: ET.tostring(guardian(colour, sleeping=True), encoding="unicode"),
    }


def generate(out):
    out.mkdir(parents=True, exist_ok=True)
    for name, svg in host_sources().items():
        width, height = SIZES[name]
        payload = rasterize(svg, width, height)
        (out / name).write_bytes(payload)
        print(f"{sha256(payload).hexdigest()}  {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    generate(args.out)


if __name__ == "__main__":
    main()
