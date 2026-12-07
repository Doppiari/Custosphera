#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Replace one existing file inside a FAT32 boot partition image.

usage: esp-file.py IMAGE /path/in/image NEW-CONTENT-FILE

The file keeps its clusters: the new content must fit in them. No cluster is
allocated or freed, so the rest of the partition stays byte-for-byte equal.
This is enough to rename the boot menu entry and set its kernel options
without mtools.
"""

from pathlib import Path
import struct
import sys


def geometry(image):
    boot = image[:512]
    sector, per_cluster, reserved, fats = struct.unpack_from("<HBHB", boot, 11)
    if boot[82:90] != b"FAT32   ":
        raise SystemExit("not a FAT32 image")
    fat_sectors = struct.unpack_from("<I", boot, 36)[0]
    root = struct.unpack_from("<I", boot, 44)[0]
    return {"sector": sector, "cluster": sector * per_cluster, "fat": reserved * sector,
            "fat_size": fat_sectors * sector, "fats": fats,
            "data": (reserved + fats * fat_sectors) * sector, "root": root}


def chain(image, geo, first):
    clusters = []
    current = first
    while 2 <= current < 0x0FFFFFF8:
        if current in clusters:
            raise SystemExit("cluster loop")
        clusters.append(current)
        current = struct.unpack_from("<I", image, geo["fat"] + 4 * current)[0] & 0x0FFFFFFF
    return clusters


def offset(geo, cluster):
    return geo["data"] + (cluster - 2) * geo["cluster"]


def entries(image, geo, first):
    """(name, entry offset) for every entry of a directory, long names joined."""
    pieces = []
    for cluster in chain(image, geo, first):
        base = offset(geo, cluster)
        for position in range(base, base + geo["cluster"], 32):
            raw = image[position:position + 32]
            if raw[0] == 0:
                return
            if raw[0] == 0xE5:
                pieces = []
                continue
            if raw[11] == 0x0F:
                text = raw[1:11] + raw[14:26] + raw[28:32]
                pieces.insert(0, text.decode("utf-16-le").split("\x00")[0].rstrip("￿"))
                continue
            short = raw[:8].decode("ascii", "replace").rstrip() + (
                "." + raw[8:11].decode("ascii", "replace").rstrip() if raw[8:11].strip() else "")
            yield ("".join(pieces) or short), position
            pieces = []


def find(image, geo, path):
    directory = geo["root"]
    parts = [part for part in path.split("/") if part]
    for index, part in enumerate(parts):
        for name, position in entries(image, geo, directory):
            if name.lower() == part.lower():
                raw = image[position:position + 32]
                first = struct.unpack_from("<H", raw, 20)[0] << 16 | struct.unpack_from("<H", raw, 26)[0]
                if index == len(parts) - 1:
                    return position, first
                if not raw[11] & 0x10:
                    raise SystemExit(f"{part} is not a directory")
                directory = first
                break
        else:
            raise SystemExit(f"{path}: not found")
    raise SystemExit(f"{path}: not found")


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    image_path, inner, source = sys.argv[1:]
    image = bytearray(Path(image_path).read_bytes())
    content = Path(source).read_bytes()
    geo = geometry(image)
    position, first = find(image, geo, inner)
    clusters = chain(image, geo, first)
    if len(content) > len(clusters) * geo["cluster"]:
        raise SystemExit(f"{inner}: {len(content)} bytes do not fit in {len(clusters)} clusters")
    padded = content.ljust(len(clusters) * geo["cluster"], b"\0")
    for index, cluster in enumerate(clusters):
        start = offset(geo, cluster)
        image[start:start + geo["cluster"]] = padded[index * geo["cluster"]:(index + 1) * geo["cluster"]]
    struct.pack_into("<I", image, position + 28, len(content))
    Path(image_path).write_bytes(image)


if __name__ == "__main__":
    main()
