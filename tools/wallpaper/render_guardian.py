#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the approved Guardian as a locally generated static wallpaper."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import yaml

ROOT = Path(__file__).resolve().parents[2]
ARTWORK = Path(__file__).with_name("assets") / "custosphera.svg"
REFERENCE = "4ff8d6c5e157f0e89cbc415ec8150a70a7c60dcd76b3b1238ba16b100f6f66ad"
SVG = "http://www.w3.org/2000/svg"
NEUTRAL_GUEST = "#939caa"
ET.register_namespace("", SVG)


def palette_domains():
    return yaml.safe_load((ROOT / "tools/palette/palette.yml").read_text())["domains"]


def domain_colour(domain):
    if domain == "host":
        # The host wallpaper uses the approved silver. The operational
        # provenance token remains independent of this presentation layer.
        return "#c8ced6"
    try:
        return palette_domains()[f"dom_{domain}"]
    except KeyError as error:
        raise ValueError(f"No registered colour for network {domain!r}") from error


def guardian(colour, sleeping=False):
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", colour):
        raise ValueError("Colour must be a six-digit RGB value prefixed with #")
    source = ARTWORK.read_bytes()
    if sha256(source).hexdigest() != REFERENCE:
        raise ValueError("Guardian source differs from the approved canonical SVG")
    art = ET.fromstring(source)
    guide, _, eyes, sphere, *_ = art
    guide.set("stroke", colour)
    sphere.set("fill", colour)
    if sleeping:
        eyes.set("d", "M73 80 Q84.5 92 96 80 M144 80 Q155.5 92 167 80")
        sphere.set("fill-opacity", ".65")
    return art


def render(colour, width, height, sleeping=False, *, sway_lock=False):
    if not 16 <= width <= 16384 or not 16 <= height <= 16384:
        raise ValueError("Canvas dimensions must be between 16 and 16384")
    art = guardian(colour, sleeping or sway_lock)
    scale = min(height / 540, width / 480)
    canvas = ET.Element(f"{{{SVG}}}svg", viewBox=f"0 0 {width} {height}")
    defs = ET.SubElement(canvas, "defs")
    gradient = ET.SubElement(defs, "radialGradient", id="glow")
    ET.SubElement(gradient, "stop", {"stop-color": colour, "stop-opacity": ".09"})
    ET.SubElement(gradient, "stop", {"offset": "1", "stop-color": "#111319", "stop-opacity": "0"})
    ET.SubElement(canvas, "rect", width=str(width), height=str(height), fill="#111319")
    ET.SubElement(canvas, "ellipse", cx=f"{width / 2:g}", cy=f"{height * .5277778:g}",
                  rx=f"{width * 830 / 1920:g}", ry=f"{height * 500 / 1080:g}", fill="url(#glow)")
    if sway_lock:
        # swaylock's authentication ring is centered. The art sits above it
        # and stays compact when the locker fits the image to the output.
        scale = min(height / 1120, width / 920)
        top = height * 0.18 - 105 * scale
    else:
        top = height * 265 / 1080
    group = ET.SubElement(canvas, "g", transform=(
        f"translate({width / 2 - 120 * scale:g} {top:g}) scale({scale:g})"))
    group.extend(art)
    return ET.tostring(canvas, encoding="unicode") + "\n"



def rasterize(svg, width, height):
    return subprocess.run(
        ["rsvg-convert", "--width", str(width), "--height", str(height)],
        input=svg.encode("utf-8"), capture_output=True, check=True, timeout=30,
    ).stdout

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--domain", help="network key in the authoritative palette, or host")
    source.add_argument("--colour", help="custom RGB supplied by a network metadata consumer")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--png-out", type=Path, help="write a raster image with rsvg-convert")
    parser.add_argument("--sleep", action="store_true", help="render the host Guardian asleep")
    args = parser.parse_args()
    if args.sleep and args.domain != "host":
        parser.error("--sleep is reserved for the host Guardian")
    try:
        svg = render(args.colour or domain_colour(args.domain), args.width, args.height, args.sleep)
        if args.png_out:
            args.png_out.write_bytes(rasterize(svg, args.width, args.height))
        else:
            sys.stdout.write(svg)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
