"""A small baseline JPEG decoder in pure Python, with scaled decoding (1/1, 1/2, 1/4, 1/8).

Enough for posters and thumbnails from Kodi's texture cache (Kodi writes baseline JPEGs) on
devices without Pillow. Progressive and arithmetic-coded JPEGs are refused (JpegError).
Scaled decoding uses only the low frequencies of every 8x8 block, which is much faster.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, List

# position in the 8x8 block (row * 8 + column) of the k-th coefficient in the file
ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
)  # fmt: skip
SOF_BASELINE = (0xC0, 0xC1)
SOF_OTHER = frozenset(range(0xC2, 0xD0)) - {0xC4, 0xC8, 0xCC}
STANDALONE = frozenset(range(0xD0, 0xD8)) | {0x01}  # markers without a length

Idct = Callable[[List[float]], List[int]]


class JpegError(ValueError):
    """Not a JPEG this module can read."""


class Huffman:
    def __init__(self, counts: bytes, symbols: bytes) -> None:
        self.symbols = symbols
        self.maxcode = [-1] * 17
        self.offset = [0] * 17  # symbol index minus code, per code length
        self.fast: list[tuple[int, int] | None] = [None] * 256  # next 8 bits -> (length, symbol)
        code = index = 0
        for length in range(1, 17):
            for _ in range(counts[length - 1]):
                if length <= 8:
                    shift = 8 - length
                    for low in range(1 << shift):
                        self.fast[(code << shift) | low] = (length, symbols[index])
                code += 1
                index += 1
            self.maxcode[length] = code - 1
            self.offset[length] = index - code
            code <<= 1


class Bits:
    """Reads bits from entropy-coded data (stuffed zero bytes already removed)."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.acc = 0
        self.count = 0

    def _fill(self) -> None:
        while self.count <= 24:
            byte = self.data[self.pos] if self.pos < len(self.data) else 0
            self.pos += 1
            self.acc = ((self.acc & ((1 << self.count) - 1)) << 8) | byte
            self.count += 8

    def take(self, n: int) -> int:
        if self.count < n:
            self._fill()
        self.count -= n
        return (self.acc >> self.count) & ((1 << n) - 1)

    def symbol(self, table: Huffman) -> int:
        if self.count < 16:
            self._fill()
        hit = table.fast[(self.acc >> (self.count - 8)) & 255]
        if hit:
            self.count -= hit[0]
            return hit[1]
        code = self.take(8)
        for length in range(9, 17):
            code = (code << 1) | self.take(1)
            if code <= table.maxcode[length]:
                return table.symbols[code + table.offset[length]]
        raise JpegError("bad Huffman code")


def extend(value: int, size: int) -> int:
    """The signed value of a coefficient of `size` bits."""
    return value if size == 0 or value >= 1 << (size - 1) else value - (1 << size) + 1


def make_idct(n: int) -> Idct:
    """Inverse DCT of the n x n lowest frequencies onto n x n pixels (n = 8 is the full block)."""
    table = [
        [(math.sqrt(0.5) if u == 0 else 1.0) * math.cos((2 * x + 1) * u * math.pi / (2 * n)) / 2
         for u in range(n)]
        for x in range(n)
    ]  # fmt: skip

    def idct(coef: list[float]) -> list[int]:
        if not any(coef[1:]):  # a flat block: only the average
            value = int(coef[0] / 8 + 128.5)
            return [min(255, max(0, value))] * (n * n)
        rows = []
        for v in range(n):
            row = coef[v * n : (v + 1) * n]
            rows.append([sum(c * t for c, t in zip(row, tx)) for tx in table] if any(row) else None)
        out = []
        for ty in table:
            for x in range(n):
                value = 128.5 + sum(r[x] * t for r, t in zip(rows, ty) if r is not None)
                out.append(0 if value < 0 else 255 if value > 255 else int(value))
        return out

    return idct


@dataclass
class Component:
    ident: int
    h: int
    v: int
    table: int
    blocks_x: int = 0  # blocks per line in the plane (whole MCUs)
    blocks_y: int = 0
    plane: bytearray = field(default_factory=bytearray)
    pred: int = 0


@dataclass
class Frame:
    width: int
    height: int
    n: int  # pixels per block edge in the output (8, 4, 2 or 1)
    components: list[Component]
    hmax: int = 1
    vmax: int = 1
    mcus_x: int = 0
    mcus_y: int = 0
    done: bool = False


def scale_for(height: int, min_height: int) -> int:
    """The smallest block size that still gives at least min_height lines."""
    for n in (1, 2, 4):
        if math.ceil(height * n / 8) >= min_height:
            return n
    return 8


def parse_frame(seg: bytes, min_height: int) -> Frame:
    if seg[0] != 8:
        raise JpegError("only 8 bit JPEGs")
    height, width, count = (seg[1] << 8) | seg[2], (seg[3] << 8) | seg[4], seg[5]
    if not height or not width:
        raise JpegError("no image size")
    if count not in (1, 3):
        raise JpegError(f"{count} colour components not supported")
    comps = [
        Component(seg[6 + 3 * i], seg[7 + 3 * i] >> 4, seg[7 + 3 * i] & 15, seg[8 + 3 * i])
        for i in range(count)
    ]
    frame = Frame(width, height, scale_for(height, min_height) if min_height else 8, comps)
    frame.hmax, frame.vmax = max(c.h for c in comps), max(c.v for c in comps)
    if not frame.hmax or not frame.vmax:
        raise JpegError("bad sampling factors")
    frame.mcus_x = math.ceil(width / (8 * frame.hmax))
    frame.mcus_y = math.ceil(height / (8 * frame.vmax))
    for comp in comps:
        comp.blocks_x, comp.blocks_y = frame.mcus_x * comp.h, frame.mcus_y * comp.v
        comp.plane = bytearray(comp.blocks_x * comp.blocks_y * frame.n * frame.n)
    return frame


def parse_dqt(seg: bytes, tables: dict[int, list[int]]) -> None:
    pos = 0
    while pos < len(seg):
        wide, ident = seg[pos] >> 4, seg[pos] & 15
        pos += 1
        if wide:
            tables[ident] = [(seg[pos + 2 * k] << 8) | seg[pos + 2 * k + 1] for k in range(64)]
            pos += 128
        else:
            tables[ident] = list(seg[pos : pos + 64])
            pos += 64


def parse_dht(seg: bytes, dc: dict[int, Huffman], ac: dict[int, Huffman]) -> None:
    pos = 0
    while pos < len(seg):
        kind, ident = seg[pos] >> 4, seg[pos] & 15
        counts = seg[pos + 1 : pos + 17]
        total = sum(counts)
        (ac if kind else dc)[ident] = Huffman(counts, seg[pos + 17 : pos + 17 + total])
        pos += 17 + total


def scan_segments(data: bytes, pos: int) -> tuple[list[bytes], int]:
    """The entropy-coded data from pos, split at restart markers and unstuffed; and the position
    of the marker after it."""
    segments = []
    start = end = pos
    while True:
        mark = data.find(b"\xff", end)
        if mark < 0 or mark + 1 >= len(data):
            raise JpegError("scan without end")
        following = data[mark + 1]
        if following in (0x00, 0xFF):
            end = mark + (2 if following == 0 else 1)
        elif 0xD0 <= following <= 0xD7:
            segments.append(data[start:mark].replace(b"\xff\x00", b"\xff"))
            start = end = mark + 2
        else:
            segments.append(data[start:mark].replace(b"\xff\x00", b"\xff"))
            return segments, mark


@dataclass
class ScanPart:
    comp: Component
    dc: Huffman
    ac: Huffman
    quant: list[int]


class Decoder:
    def __init__(self, data: bytes, min_height: int) -> None:
        self.data = data
        self.min_height = min_height
        self.quant: dict[int, list[int]] = {}
        self.dc: dict[int, Huffman] = {}
        self.ac: dict[int, Huffman] = {}
        self.restart = 0
        self.frame: Frame | None = None
        self.idct: Idct = make_idct(8)
        self.keep: list[int] = []  # k -> index in the n x n coefficients, -1: not needed

    def run(self) -> Frame:
        data = self.data
        if data[:2] != b"\xff\xd8":
            raise JpegError("not a JPEG")
        pos = 2
        while True:
            if pos + 2 > len(data) or data[pos] != 0xFF:
                raise JpegError("marker expected")
            marker = data[pos + 1]
            if marker == 0xD9:
                break
            if marker == 0xFF or marker in STANDALONE:
                pos += 1 if marker == 0xFF else 2
                continue
            length = (data[pos + 2] << 8) | data[pos + 3]
            seg = data[pos + 4 : pos + 2 + length]
            pos = self.segment(marker, seg, pos + 2 + length)
        if not self.frame or not self.frame.done:
            raise JpegError("no image data")
        return self.frame

    def segment(self, marker: int, seg: bytes, after: int) -> int:
        """Handle one marker segment; the position to go on at."""
        if marker in SOF_BASELINE:
            self.frame = parse_frame(seg, self.min_height)
            self._prepare(self.frame.n)
        elif marker in SOF_OTHER:
            raise JpegError("progressive or arithmetic-coded JPEG")
        elif marker == 0xC4:
            parse_dht(seg, self.dc, self.ac)
        elif marker == 0xDB:
            parse_dqt(seg, self.quant)
        elif marker == 0xDD:
            self.restart = (seg[0] << 8) | seg[1]
        elif marker == 0xDA:
            return self.scan(seg, after)
        return after

    def _prepare(self, n: int) -> None:
        self.idct = make_idct(n)
        self.keep = [
            (pos // 8) * n + pos % 8 if pos // 8 < n and pos % 8 < n else -1 for pos in ZIGZAG
        ]

    def _parts(self, seg: bytes, frame: Frame) -> list[ScanPart]:
        parts = []
        for i in range(seg[0]):
            ident, tables = seg[1 + 2 * i], seg[2 + 2 * i]
            comp = next((c for c in frame.components if c.ident == ident), None)
            try:
                if comp is None:
                    raise KeyError(ident)
                dc, ac = self.dc[tables >> 4], self.ac[tables & 15]
                parts.append(ScanPart(comp, dc, ac, self.quant[comp.table]))
            except KeyError as exc:
                raise JpegError(f"scan refers to a missing table or component {exc}") from exc
        return parts

    def scan(self, seg: bytes, pos: int) -> int:
        frame = self.frame
        if frame is None:
            raise JpegError("scan before frame")
        parts = self._parts(seg, frame)
        segments, end = scan_segments(self.data, pos)
        units = self._units(frame, parts)
        interval = self.restart or len(units)
        bits = Bits(b"")
        for number, blocks in enumerate(units):
            if number % interval == 0:
                if number // interval >= len(segments):
                    raise JpegError("scan data too short")
                bits = Bits(segments[number // interval])
                for part in parts:
                    part.comp.pred = 0
            for part, bx, by in blocks:
                self.block(bits, part, bx, by)
        frame.done = True
        return end

    @staticmethod
    def _units(frame: Frame, parts: list[ScanPart]) -> list[list[tuple[ScanPart, int, int]]]:
        """The blocks of every MCU of a scan, in file order."""
        if len(parts) == 1:  # one component: its own blocks, only those inside the image
            part = parts[0]
            comp = part.comp
            wide = math.ceil(math.ceil(frame.width * comp.h / frame.hmax) / 8)
            high = math.ceil(math.ceil(frame.height * comp.v / frame.vmax) / 8)
            return [[(part, bx, by)] for by in range(high) for bx in range(wide)]
        return [
            [
                (part, mx * part.comp.h + h, my * part.comp.v + v)
                for part in parts
                for v in range(part.comp.v)
                for h in range(part.comp.h)
            ]
            for my in range(frame.mcus_y)
            for mx in range(frame.mcus_x)
        ]

    def block(self, bits: Bits, part: ScanPart, bx: int, by: int) -> None:
        assert self.frame
        n = self.frame.n
        quant, keep = part.quant, self.keep
        size = bits.symbol(part.dc)
        part.comp.pred += extend(bits.take(size), size) if size else 0
        coef = [0.0] * (n * n)
        coef[0] = part.comp.pred * quant[0]
        k = 1
        while k < 64:
            rs = bits.symbol(part.ac)
            run, size = rs >> 4, rs & 15
            if not size:
                if run != 15:
                    break
                k += 16
                continue
            k += run
            value = bits.take(size)
            if k < 64 and keep[k] >= 0:
                coef[keep[k]] = extend(value, size) * quant[k]
            k += 1
        pixels = self.idct(coef)
        comp = part.comp
        stride = comp.blocks_x * n
        for row in range(n):
            start = (by * n + row) * stride + bx * n
            comp.plane[start : start + n] = bytes(pixels[row * n : (row + 1) * n])


# YCbCr -> RGB, per value of Cb or Cr
CR_R = [round(1.402 * (i - 128)) for i in range(256)]
CB_G = [round(-0.344136 * (i - 128)) for i in range(256)]
CR_G = [round(-0.714136 * (i - 128)) for i in range(256)]
CB_B = [round(1.772 * (i - 128)) for i in range(256)]
CLAMP = bytes(min(255, max(0, v - 512)) for v in range(1024))  # CLAMP[v + 512]


def _sampler(frame: Frame, comp: Component, width: int) -> tuple[list[int], Callable[[int], int]]:
    """Column positions in the plane and the plane offset of an output row."""
    stride = comp.blocks_x * frame.n
    columns = [x * comp.h // frame.hmax for x in range(width)]

    def row_start(y: int) -> int:
        return (y * comp.v // frame.vmax) * stride

    return columns, row_start


def to_rgb(frame: Frame) -> tuple[int, int, bytearray]:
    width = math.ceil(frame.width * frame.n / 8)
    height = math.ceil(frame.height * frame.n / 8)
    out = bytearray(width * height * 3)
    if len(frame.components) == 1:
        comp = frame.components[0]
        stride = comp.blocks_x * frame.n
        for y in range(height):
            grey = comp.plane[y * stride : y * stride + width]
            base = y * width * 3
            out[base : base + width * 3 : 3] = grey
            out[base + 1 : base + width * 3 : 3] = grey
            out[base + 2 : base + width * 3 : 3] = grey
        return width, height, out
    (ycols, yrow), (bcols, brow), (rcols, rrow) = (
        _sampler(frame, comp, width) for comp in frame.components
    )
    luma, blue, red = (comp.plane for comp in frame.components)
    pos = 0
    for y in range(height):
        y0, b0, r0 = yrow(y), brow(y), rrow(y)
        for x in range(width):
            lum = luma[y0 + ycols[x]] + 512
            cb, cr = blue[b0 + bcols[x]], red[r0 + rcols[x]]
            out[pos] = CLAMP[lum + CR_R[cr]]
            out[pos + 1] = CLAMP[lum + CB_G[cb] + CR_G[cr]]
            out[pos + 2] = CLAMP[lum + CB_B[cb]]
            pos += 3
    return width, height, out


def decode(data: bytes, min_height: int = 0) -> tuple[int, int, bytearray]:
    """(width, height, RGB bytes). With min_height the image is decoded as small as possible
    but at least that high (1/2, 1/4 or 1/8 of the size)."""
    try:
        frame = Decoder(data, min_height).run()
    except IndexError as exc:
        raise JpegError("truncated JPEG") from exc
    return to_rgb(frame)
