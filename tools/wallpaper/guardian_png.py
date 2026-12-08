# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and write the Guardian's PNGs without any image library.

The stills are written as 8-bit RGB with no row filter, so reading them is
one zlib call: the composer runs on a host with nothing but Python.
"""
from __future__ import annotations

import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def encode(width: int, height: int, rgb: bytes) -> bytes:
    stride = width * 3
    if len(rgb) != stride * height:
        raise ValueError("pixel data does not match the size")
    rows = b"".join(b"\0" + rgb[y * stride:(y + 1) * stride] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(rows, 9)) + _chunk(b"IEND", b"")


def decode(data: bytes) -> tuple[int, int, bytes]:
    """Decode a PNG written by encode(); anything else is refused."""
    if not data.startswith(SIGNATURE):
        raise ValueError("not a PNG")
    position, header, idat = len(SIGNATURE), None, []
    while position < len(data):
        (length,) = struct.unpack(">I", data[position:position + 4])
        kind = data[position + 4:position + 8]
        body = data[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if header is None or header[2:] != (8, 2, 0, 0, 0):
        raise ValueError("only 8-bit RGB without interlace is read")
    width, height = header[:2]
    rows = zlib.decompress(b"".join(idat))
    stride = width * 3 + 1
    if len(rows) != stride * height or any(rows[y * stride] for y in range(height)):
        raise ValueError("only unfiltered rows are read")
    return width, height, b"".join(rows[y * stride + 1:(y + 1) * stride] for y in range(height))


def read_ppm(data: bytes) -> tuple[int, int, bytes]:
    """Read the binary PPM that Qt writes (P6, maximum value 255)."""
    fields, position = [], 0
    while len(fields) < 4:
        while data[position:position + 1].isspace():
            position += 1
        if data[position:position + 1] == b"#":
            position = data.index(b"\n", position) + 1
            continue
        end = position
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[position:end])
        position = end
    if fields[0] != b"P6" or fields[3] != b"255":
        raise ValueError("not an 8-bit binary PPM")
    width, height = int(fields[1]), int(fields[2])
    pixels = data[position + 1:position + 1 + width * height * 3]
    if len(pixels) != width * height * 3:
        raise ValueError("truncated PPM")
    return width, height, pixels
