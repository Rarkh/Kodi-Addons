"""The LOCAL badge: a copy of a poster or thumbnail with a marker in the top right corner.

Pillow is used if Kodi offers it (script.module.pil); otherwise the image is read with the
pure-Python PNG and JPEG decoders and written as PNG.
"""

from __future__ import annotations

import io
import math
import struct
import zlib
from dataclasses import dataclass
from typing import Any

from . import jpeg, png

TEXT = "LOCAL"
FONT = {  # 5 x 7 pixels
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
}
FILL = bytes((46, 125, 50))  # green
INK = bytes((255, 255, 255))
MAX_HEIGHT = 900  # larger images are made smaller first (it is a thumbnail)
MIN_DECODE_HEIGHT = 600  # JPEGs are decoded at 1/2, 1/4 or 1/8 down to about this height


class BadgeError(Exception):
    """The image could not be read."""


@dataclass
class Picture:
    width: int
    height: int
    rgb: bytearray


def shrink(pic: Picture, max_height: int = MAX_HEIGHT) -> Picture:
    """Make a picture smaller by a whole factor (nearest pixel) until it fits."""
    if pic.height <= max_height:
        return pic
    factor = math.ceil(pic.height / max_height)
    width, height = pic.width // factor, pic.height // factor
    out = bytearray()
    for y in range(height):
        row = pic.rgb[y * factor * pic.width * 3 : (y * factor + 1) * pic.width * 3]
        for x in range(width):
            out += row[x * factor * 3 : x * factor * 3 + 3]
    return Picture(width, height, out)


def fill_row(pic: Picture, x: int, y: int, length: int, colour: bytes) -> None:
    x0, x1 = max(0, x), min(pic.width, x + length)
    if 0 <= y < pic.height and x0 < x1:
        start = (y * pic.width + x0) * 3
        pic.rgb[start : start + (x1 - x0) * 3] = colour * (x1 - x0)


def draw(pic: Picture) -> None:
    """Paint the badge: a green rounded box with LOCAL in white, top right."""
    unit = max(1, min(pic.width, pic.height) // 90)
    text_w, text_h = (len(TEXT) * 6 - 1) * unit, 7 * unit
    pad = 2 * unit
    box_w, box_h = text_w + 2 * pad, text_h + 2 * pad
    margin = max(2, min(pic.width, pic.height) // 40)
    left, top = pic.width - box_w - margin, margin
    radius = 2 * unit
    for row in range(box_h):
        dy = max(0, radius - row, row - (box_h - 1 - radius))
        inset = radius - math.isqrt(max(0, radius * radius - dy * dy)) if dy else 0
        fill_row(pic, left + inset, top + row, box_w - 2 * inset, FILL)
    for index, letter in enumerate(TEXT):
        dots = [(gx, gy) for gy, line in enumerate(FONT[letter]) for gx, bit in enumerate(line)]
        for gx, gy in dots:
            if FONT[letter][gy][gx] == "1":
                square(pic, left + pad + (index * 6 + gx) * unit, top + pad + gy * unit, unit)


def square(pic: Picture, x: int, y: int, size: int) -> None:
    for dy in range(size):
        fill_row(pic, x, y + dy, size, INK)


def decode(data: bytes) -> Picture:
    """Read a PNG or JPEG with the built-in decoders."""
    try:
        if data.startswith(png.SIGNATURE):
            width, height, rgb = png.decode(data)
        elif data.startswith(b"\xff\xd8"):
            width, height, rgb = jpeg.decode(data, MIN_DECODE_HEIGHT)
        else:
            raise BadgeError("unknown image format")
    except (ValueError, struct.error, zlib.error) as exc:
        raise BadgeError(str(exc)) from exc
    return shrink(Picture(width, height, rgb))


def decode_pil(pil: Any, data: bytes) -> Picture:
    image = pil.open(io.BytesIO(data)).convert("RGB")
    if image.height > MAX_HEIGHT:
        image = image.resize((max(1, image.width * MAX_HEIGHT // image.height), MAX_HEIGHT))
    return Picture(image.width, image.height, bytearray(image.tobytes()))


def encode_pil(pil: Any, pic: Picture) -> bytes:
    buffer = io.BytesIO()
    pil.frombytes("RGB", (pic.width, pic.height), bytes(pic.rgb)).save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def render(data: bytes, pil: Any = None) -> tuple[bytes, str]:
    """The image with the badge: (file content, extension). Raise BadgeError if unreadable.

    pil is the PIL.Image module or None."""
    if pil is not None:
        try:
            pic = decode_pil(pil, data)
        except Exception as exc:  # noqa: BLE001  (Pillow raises many kinds of errors)
            raise BadgeError(str(exc)) from exc
        draw(pic)
        return encode_pil(pil, pic), "jpg"
    pic = decode(data)
    draw(pic)
    return png.encode(pic.width, pic.height, pic.rgb), "png"
