"""Reading and writing PNG images in pure Python (8 bit, not interlaced), as RGB."""

from __future__ import annotations

import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}  # colour type -> samples per pixel


class PngError(ValueError):
    """Not a PNG this module can read."""


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _none(line: bytearray, prev: bytearray, bpp: int) -> None:
    """Filter 0: the bytes are stored as they are."""


def _sub(line: bytearray, prev: bytearray, bpp: int) -> None:
    for i in range(bpp, len(line)):
        line[i] = (line[i] + line[i - bpp]) & 255


def _up(line: bytearray, prev: bytearray, bpp: int) -> None:
    for i in range(len(line)):
        line[i] = (line[i] + prev[i]) & 255


def _average(line: bytearray, prev: bytearray, bpp: int) -> None:
    for i in range(len(line)):
        left = line[i - bpp] if i >= bpp else 0
        line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255


def _paeth_filter(line: bytearray, prev: bytearray, bpp: int) -> None:
    for i in range(len(line)):
        left, up_left = (line[i - bpp], prev[i - bpp]) if i >= bpp else (0, 0)
        line[i] = (line[i] + _paeth(left, prev[i], up_left)) & 255


FILTERS = (_none, _sub, _up, _average, _paeth_filter)


def _unfilter(kind: int, line: bytearray, prev: bytearray, bpp: int) -> None:
    if kind >= len(FILTERS):
        raise PngError(f"unknown filter {kind}")
    FILTERS[kind](line, prev, bpp)


def _chunks(data: bytes) -> dict[bytes, bytes]:
    """IHDR, PLTE and all IDAT data (joined)."""
    found: dict[bytes, bytes] = {b"IDAT": b""}
    pos = len(SIGNATURE)
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if kind == b"IEND":
            break
        found[kind] = found[kind] + body if kind == b"IDAT" else body
    return found


def _to_rgb(row: bytearray, ctype: int, colours: list[bytes]) -> bytes | bytearray:
    if ctype == 2:
        return row
    if ctype == 3:
        return b"".join(colours[i] for i in row)
    step = CHANNELS[ctype]  # 6: RGBA, 0: grey, 4: grey and alpha
    out = bytearray(len(row) // step * 3)
    if ctype == 6:
        out[0::3], out[1::3], out[2::3] = row[0::4], row[1::4], row[2::4]
    else:
        out[0::3] = out[1::3] = out[2::3] = row[0::step]
    return out


def decode(data: bytes) -> tuple[int, int, bytearray]:
    """(width, height, RGB bytes); transparency is dropped."""
    if not data.startswith(SIGNATURE):
        raise PngError("not a PNG")
    found = _chunks(data)
    if b"IHDR" not in found:
        raise PngError("no header")
    width, height, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", found[b"IHDR"])
    if depth != 8 or interlace or ctype not in CHANNELS:
        raise PngError("unsupported PNG (only 8 bit, not interlaced)")
    bpp = CHANNELS[ctype]
    stride = width * bpp
    try:
        raw = zlib.decompress(found[b"IDAT"])
    except zlib.error as exc:
        raise PngError(str(exc)) from exc
    if len(raw) < height * (stride + 1):
        raise PngError("image data too short")
    palette = found.get(b"PLTE", b"")
    colours = [palette[i * 3 : i * 3 + 3].ljust(3, b"\0") for i in range(256)]
    rgb = bytearray()
    prev = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        line = bytearray(raw[start + 1 : start + 1 + stride])
        _unfilter(raw[start], line, prev, bpp)
        rgb += _to_rgb(line, ctype, colours)
        prev = line
    return width, height, rgb


def _chunk(kind: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(kind + body) & 0xFFFFFFFF
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def encode(width: int, height: int, rgb: bytes | bytearray) -> bytes:
    stride = width * 3
    raw = b"".join(b"\0" + bytes(rgb[y * stride : (y + 1) * stride]) for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 6))
        + _chunk(b"IEND", b"")
    )
