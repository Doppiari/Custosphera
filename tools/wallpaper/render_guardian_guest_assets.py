#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build bundled guest Guardian wallpapers from the authoritative palette."""
import argparse
from hashlib import sha256
from pathlib import Path

from render_guardian import NEUTRAL_GUEST, palette_domains, rasterize, render

SIZE = (1920, 1080)


def generate(output):
    colours = {token.removeprefix("dom_"): colour for token, colour in palette_domains().items()
               if token != "dom_host"}
    colours["neutral"] = NEUTRAL_GUEST
    output.mkdir(parents=True, exist_ok=True)
    for name, colour in sorted(colours.items()):
        asset = f"{name}.png"
        payload = rasterize(render(colour, *SIZE), *SIZE)
        (output / asset).write_bytes(payload)
        print(f"{sha256(payload).hexdigest()}  {asset}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    generate(parser.parse_args().out)


if __name__ == "__main__":
    main()
