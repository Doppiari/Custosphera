#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Give the original Guardian any network colour, without a GPU.

The original shader (tools/wallpaper/guardian/shaders/guardian.frag) adds the
sphere's colour linearly before its tone curve: every pixel is A + b * C in
linear light, then tone-mapped, vignetted and gamma-encoded. Two committed
stills of the same frame, one with a black sphere and one with a white
sphere, give A and b back; this tool applies any colour C and encodes the
result. The bundled network wallpapers are real renders; this composition
serves only a network without one. The guest role runs it on the Ansible
controller with nothing but Python.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import re
import sys

import yaml

from guardian_png import decode, encode

ROOT = Path(__file__).resolve().parents[2]
BASIS = Path(__file__).with_name("guardian")
BLACK = BASIS / "basis-black-1920x1080.png"
WHITE = BASIS / "basis-white-1920x1080.png"
HOST = "#c8ced6"
NEUTRAL_GUEST = "#939caa"
GAMMA = 2.2
# The tone curve x / (1 + 0.55 x) never reaches 1 / 0.55; a saturated pixel
# is read back just below it.
TONE = 0.55
TONE_CEILING = 1 / TONE - 1e-3


def palette_domains() -> dict[str, str]:
    return yaml.safe_load((ROOT / "tools/palette/palette.yml").read_text())["domains"]


def domain_colour(domain: str) -> str:
    if domain == "host":
        # The host's presentation silver; the operational provenance token
        # (dom_host) stays independent of the artwork.
        return HOST
    try:
        return palette_domains()[f"dom_{domain}"]
    except KeyError as error:
        raise ValueError(f"No registered colour for network {domain!r}") from error


def linear(colour: str) -> tuple[float, float, float]:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
        raise ValueError("Colour must be a six-digit RGB value prefixed with #")
    return tuple((int(colour[i:i + 2], 16) / 255) ** GAMMA for i in (1, 3, 5))


def vignette(width: int, height: int) -> list[float]:
    """The shader's vignette at every pixel centre, row by row."""
    aspect = width / height

    def smooth(edge0: float, edge1: float, x: float) -> float:
        t = min(max((x - edge0) / (edge1 - edge0), 0.0), 1.0)
        return t * t * (3.0 - 2.0 * t)

    values = []
    for y in range(height):
        py = 0.5 - (y + 0.5) / height
        for x in range(width):
            px = ((x + 0.5) / width - 0.5) * aspect
            values.append(1.0 - 0.55 * smooth(0.35, 1.05, math.sqrt((px / 0.95) ** 2 + py * py)))
    return values


def compose(colour: str) -> bytes:
    """The Guardian with this sphere colour, as an unfiltered RGB PNG."""
    tint = linear(colour)
    width, height, black = decode(BLACK.read_bytes())
    *size, white = decode(WHITE.read_bytes())
    if tuple(size) != (width, height):
        raise ValueError("the two basis stills differ in size")
    decoded = [(level / 255) ** GAMMA for level in range(256)]
    out = bytearray(black)
    inverse = 1 / GAMMA
    for index, vig in enumerate(vignette(width, height)):
        base = index * 3
        for channel in range(3):
            low, high = black[base + channel], white[base + channel]
            if low == high:
                continue
            dark = min(decoded[low] / vig, TONE_CEILING)
            light = min(decoded[high] / vig, TONE_CEILING)
            dark /= 1 - TONE * dark
            light /= 1 - TONE * light
            lit = dark + (light - dark) * tint[channel]
            value = (lit / (1 + TONE * lit) * vig) ** inverse
            out[base + channel] = min(255, max(0, int(value * 255 + 0.5)))
    return encode(width, height, bytes(out))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--domain", help="network key in the authoritative palette, or host")
    source.add_argument("--colour", help="custom RGB supplied by a network metadata consumer")
    parser.add_argument("--png-out", type=Path, required=True, help="where to write the PNG")
    args = parser.parse_args()
    try:
        args.png_out.write_bytes(compose(args.colour or domain_colour(args.domain)))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
