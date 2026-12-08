#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Derive the Custosphera avatar exports from the canonical avatar 01.

The canonical file is never edited: every export recolours or masks the
same eight shapes. ``--check`` rebuilds everything in a scratch folder and
compares it with the committed exports; rasters are compared only with the
rasteriser version recorded in ``exports/RASTERIZER``.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CANONICAL = HERE / "custosphera.svg"
EXPORTS = HERE / "exports"
CANONICAL_SHA256 = "6a286ab5540bcb8471b820d1b962191c2d1136104a5b8b196a69233cbf13f7d0"
SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)

# The approved geometry, element by element. A change here is a change to
# the official avatar and needs the owner's approval, not a code review.
GEOMETRY = (
    ("path", {"d": "M75 101 Q79 48 120 18 Q161 48 165 101 L190 211 H50Z",
              "fill": "#222831", "stroke": "#68727e", "stroke-width": "1.5"}),
    ("path", {"d": "M92 79 Q96 46 120 32 Q144 46 148 79 Q120 106 92 79Z", "fill": "#0c1016"}),
    ("path", {"d": "M104 70 Q109 76 114 70 M126 70 Q131 76 136 70", "fill": "none",
              "stroke": "#e1d5bc", "stroke-width": "2.5", "stroke-linecap": "round"}),
    ("path", {"d": "M88 86 A75 75 0 0 0 88 218 L88 186 A48 48 0 0 1 88 118Z", "fill": "#b9c3cf"}),
    ("path", {"d": "M152 86 A75 75 0 0 1 152 218 L152 186 A48 48 0 0 0 152 118Z", "fill": "#b9c3cf"}),
    ("circle", {"cx": "120", "cy": "152", "r": "44", "stroke": "#707d8d", "stroke-width": "1",
                "fill": "#12161d"}),
    ("circle", {"cx": "120", "cy": "152", "r": "30", "fill": "#c8ced6"}),
    ("circle", {"cx": "120", "cy": "152", "r": "24", "stroke": "#e4e9ef", "stroke-width": ".6",
                "fill": "none"}),
)
HOOD, FACE, EYES, LEFT_ARC, RIGHT_ARC, RING, SPHERE, INNER_RING = range(8)

SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
FAVICON_SIZES = (16, 32, 48)
MONO = {"mono-light": "#e4e9ef", "mono-dark": "#12161d"}
NETWORKS = ("clean", "dev", "dirty", "lab", "services")


def canonical() -> bytes:
    source = CANONICAL.read_bytes()
    if sha256(source).hexdigest() != CANONICAL_SHA256:
        raise ValueError("tools/brand/custosphera.svg differs from the approved avatar 01")
    return source


def shapes(source: bytes) -> list[ET.Element]:
    root = ET.fromstring(source)
    if root.get("viewBox") != "0 0 240 240":
        raise ValueError("avatar viewBox changed")
    found = [(child.tag.removeprefix(f"{{{SVG}}}"), dict(child.attrib)) for child in root]
    if found != [(tag, attrs) for tag, attrs in GEOMETRY]:
        raise ValueError("avatar geometry differs from the approved proposal 01")
    return list(root)


def document(children: list[ET.Element], defs: ET.Element | None = None) -> str:
    root = ET.Element(f"{{{SVG}}}svg", viewBox="0 0 240 240")
    if defs is not None:
        root.append(defs)
    root.extend(children)
    return ET.tostring(root, encoding="unicode") + "\n"


def network_variant(source: bytes, colour: str) -> str:
    """Network identity: only the held sphere takes the network colour."""
    children = shapes(source)
    children[SPHERE].set("fill", colour)
    return document(children)


def on_light(source: bytes) -> str:
    """For light backgrounds: the silver mantle arcs get the hood's own edge."""
    children = shapes(source)
    for arc in (children[LEFT_ARC], children[RIGHT_ARC]):
        arc.set("stroke", GEOMETRY[HOOD][1]["stroke"])
        arc.set("stroke-width", "1")
    return document(children)


def mono(source: bytes, colour: str) -> str:
    """One colour: the dark parts of the art become holes in the stencil."""
    children = shapes(source)
    keep = {HOOD: "white", FACE: "black", LEFT_ARC: "white", RIGHT_ARC: "white",
            RING: "black", SPHERE: "white"}
    for index, fill in keep.items():
        children[index].set("fill", fill)
    for index, stroke in ((HOOD, "white"), (EYES, "white"), (RING, "white"), (INNER_RING, "black")):
        children[index].set("stroke", stroke)
    # In one colour the mantle arcs would melt into the hood: a cut of the
    # background separates them, as the silver separates them in colour.
    for arc in (children[LEFT_ARC], children[RIGHT_ARC]):
        arc.set("stroke", "black")
        arc.set("stroke-width", "4")
    defs = ET.Element(f"{{{SVG}}}defs")
    mask = ET.SubElement(defs, f"{{{SVG}}}mask", id="stencil", maskUnits="userSpaceOnUse",
                         x="0", y="0", width="240", height="240")
    mask.extend(children)
    fill = ET.Element(f"{{{SVG}}}rect", width="240", height="240", fill=colour,
                      mask="url(#stencil)")
    return document([fill], defs)


def network_colours() -> dict[str, str]:
    domains = yaml.safe_load((ROOT / "tools/palette/palette.yml").read_text())["domains"]
    return {name: domains[f"dom_{name}"] for name in NETWORKS}


def rasterizer() -> str:
    output = subprocess.run(["rsvg-convert", "--version"], capture_output=True, text=True,
                            check=True, timeout=30).stdout
    return output.splitlines()[0].strip()


def rasterize(svg: str, size: int) -> bytes:
    return subprocess.run(["rsvg-convert", "--width", str(size), "--height", str(size)],
                          input=svg.encode(), capture_output=True, check=True, timeout=30).stdout


def favicon(images: dict[int, bytes]) -> bytes:
    """An ICO holding PNG images, the form every current browser reads."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, payload = b"", b""
    for size, data in images.items():
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        payload += data
    return header + entries + payload


def vectors(source: bytes) -> dict[str, str]:
    files = {"custosphera.svg": source.decode(), "custosphera-on-light.svg": on_light(source)}
    for name, colour in MONO.items():
        files[f"custosphera-{name}.svg"] = mono(source, colour)
    for name, colour in network_colours().items():
        files[f"custosphera-{name}.svg"] = network_variant(source, colour)
    return files


def build(out: Path, *, rasters: bool = True) -> dict[str, bytes]:
    source = canonical()
    shapes(source)
    files: dict[str, bytes] = {name: text.encode() for name, text in vectors(source).items()}
    if rasters:
        art = source.decode()
        for size in SIZES:
            files[f"custosphera-{size}.png"] = rasterize(art, size)
        for name in ("on-light", *MONO, *NETWORKS):
            files[f"custosphera-{name}-256.png"] = rasterize(files[f"custosphera-{name}.svg"].decode(), 256)
        files["favicon.ico"] = favicon({size: files[f"custosphera-{size}.png"] for size in FAVICON_SIZES})
        files["RASTERIZER"] = (rasterizer() + "\n").encode()
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
    sums = "".join(f"{sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files))
    (out / "SHA256SUMS").write_text(sums)
    return files


def check() -> int:
    recorded = (EXPORTS / "RASTERIZER").read_text().strip()
    with tempfile.TemporaryDirectory() as scratch:
        same_rasterizer = shutil.which("rsvg-convert") is not None and rasterizer() == recorded
        built = build(Path(scratch), rasters=same_rasterizer)
    problems = []
    for name, data in built.items():
        committed = EXPORTS / name
        if not committed.is_file() or committed.read_bytes() != data:
            problems.append(name)
    listed = {line.split("  ", 1)[1] for line in (EXPORTS / "SHA256SUMS").read_text().splitlines()}
    for name in sorted(listed):
        data = (EXPORTS / name).read_bytes()
        expected = next(line.split()[0] for line in (EXPORTS / "SHA256SUMS").read_text().splitlines()
                        if line.endswith(f"  {name}"))
        if sha256(data).hexdigest() != expected:
            problems.append(f"{name} (SHA256SUMS)")
    if problems:
        print("avatar exports differ from the canonical avatar: " + ", ".join(problems), file=sys.stderr)
        return 1
    scope = "vectors and rasters" if same_rasterizer else f"vectors (rasters need {recorded})"
    print(f"avatar exports: OK ({scope})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare the committed exports")
    args = parser.parse_args()
    if args.check:
        return check()
    build(EXPORTS)
    print((EXPORTS / "SHA256SUMS").read_text(), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
