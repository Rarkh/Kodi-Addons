"""DownloadToLocal: PNG and JPEG decoding and the LOCAL badge (compared with Pillow)."""

from __future__ import annotations

import io
import random
import struct
import zlib

import pytest
from dl_fakes import png_bytes
from downloadtolocal import badge, jpeg, png
from downloadtolocal.badge import BadgeError, Picture
from downloadtolocal.jpeg import Bits, Decoder, Huffman, JpegError, ScanPart
from PIL import Image

# ---- PNG --------------------------------------------------------------------------------


def _predict(kind: int, line: bytes, prev: bytes, i: int, bpp: int) -> int:
    left = line[i - bpp] if i >= bpp else 0
    up_left = prev[i - bpp] if i >= bpp else 0
    return (0, left, prev[i], (left + prev[i]) // 2, png._paeth(left, prev[i], up_left))[kind]


def make_png(width, height, ctype, samples, filters, depth=8, palette=b"", iend=True) -> bytes:
    bpp = png.CHANNELS[ctype]
    stride = width * bpp
    raw = bytearray()
    prev = bytes(stride)
    for y in range(height):
        line = samples[y * stride : (y + 1) * stride]
        kind = filters[y % len(filters)]
        raw.append(kind)
        raw += bytes((line[i] - _predict(kind, line, prev, i, bpp)) & 255 for i in range(stride))
        prev = line
    header = struct.pack(">IIBBBBB", width, height, depth, ctype, 0, 0, 0)
    data = png.SIGNATURE + png._chunk(b"IHDR", header)
    if palette:
        data += png._chunk(b"PLTE", palette)
    data += png._chunk(b"IDAT", zlib.compress(bytes(raw))[:20]) + png._chunk(
        b"IDAT", zlib.compress(bytes(raw))[20:]
    )
    return data + (png._chunk(b"IEND", b"") if iend else b"")


def test_png_round_trip():
    rgb = bytes(range(256)) * 3
    assert png.decode(png.encode(16, 16, rgb)) == (16, 16, bytearray(rgb))


@pytest.mark.parametrize("ctype", [0, 2, 3, 4, 6])
def test_png_colour_types_and_filters(ctype):
    width, height = 7, 5
    rng = random.Random(ctype)
    bpp = png.CHANNELS[ctype]
    samples = bytes(rng.randrange(256) for _ in range(width * height * bpp))
    palette = bytes(rng.randrange(256) for _ in range(3 * 200))
    filters = [0, 1, 2, 3, 4]
    data = make_png(width, height, ctype, samples, filters, palette=palette, iend=ctype != 3)
    if ctype == 2:
        expected = samples
    elif ctype == 6:
        expected = b"".join(samples[i : i + 3] for i in range(0, len(samples), 4))
    elif ctype == 3:
        expected = b"".join(palette[s * 3 : s * 3 + 3].ljust(3, b"\0") for s in samples)
    else:
        expected = b"".join(bytes((s, s, s)) for s in samples[::bpp])
    assert png.decode(data) == (width, height, bytearray(expected))


def test_png_errors():
    with pytest.raises(png.PngError, match="not a PNG"):
        png.decode(b"GIF89a")
    with pytest.raises(png.PngError, match="no header"):
        png.decode(png.SIGNATURE + png._chunk(b"IEND", b""))
    with pytest.raises(png.PngError, match="unsupported"):
        png.decode(make_png(2, 2, 2, bytes(12), [0], depth=16))
    broken = png.SIGNATURE + png._chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
    with pytest.raises(png.PngError):
        png.decode(broken + png._chunk(b"IDAT", b"not zlib"))
    with pytest.raises(png.PngError, match="too short"):
        png.decode(broken + png._chunk(b"IDAT", zlib.compress(b"\0\0")))
    with pytest.raises(png.PngError, match="filter"):
        png.decode(broken + png._chunk(b"IDAT", zlib.compress(b"\x05" + bytes(6) + b"\0" * 7)))


# ---- JPEG -------------------------------------------------------------------------------


def photo(width: int = 96, height: int = 144) -> Image.Image:
    """A smooth picture with some detail and noise, like a poster."""
    rng = random.Random(3)
    image = Image.new("RGB", (width, height))
    image.putdata(
        [
            (
                (x * 255 // width + rng.randrange(20)) % 256,
                (y * 255 // height) % 256,
                (128 + ((x // 8 + y // 8) % 2) * 100 + rng.randrange(10)) % 256,
            )
            for y in range(height)
            for x in range(width)
        ]
    )
    return image


def jpeg_bytes(image: Image.Image, **options) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=92, **options)
    return buffer.getvalue()


def mean_diff(a: bytes | bytearray, b: bytes | bytearray) -> float:
    assert len(a) == len(b)
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def reference(data: bytes, size: tuple[int, int] | None = None) -> bytes:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    return (image.resize(size, Image.Resampling.BOX) if size else image).tobytes()


@pytest.mark.parametrize("subsampling", [0, 2])
def test_jpeg_matches_pillow(subsampling):
    data = jpeg_bytes(photo(), subsampling=subsampling)
    width, height, rgb = jpeg.decode(data)
    assert (width, height) == (96, 144)
    assert mean_diff(rgb, reference(data)) < 6


def test_jpeg_grey_and_restart_markers():
    grey = jpeg_bytes(photo().convert("L"))
    assert mean_diff(jpeg.decode(grey)[2], reference(grey)) < 1
    marked = jpeg_bytes(photo(), restart_marker_blocks=3)
    assert mean_diff(jpeg.decode(marked)[2], reference(marked)) < 6


def test_jpeg_scaled_decoding():
    data = jpeg_bytes(photo(), subsampling=0)
    for min_height, size in ((40, (48, 72)), (30, (24, 36)), (10, (12, 18))):
        width, height, rgb = jpeg.decode(data, min_height)
        assert (width, height) == size
        assert mean_diff(rgb, reference(data, size)) < 20
    assert jpeg.decode(data, 1000)[:2] == (96, 144)


def test_scale_for():
    assert jpeg.scale_for(720, 600) == 8
    assert jpeg.scale_for(1500, 600) == 4
    assert jpeg.scale_for(3000, 600) == 2
    assert jpeg.scale_for(10000, 600) == 1


def test_jpeg_tolerates_fill_bytes_and_standalone_markers():
    data = jpeg_bytes(photo())
    padded = data[:2] + b"\xff\xff\x01" + data[2:-2] + b"\xff" + data[-2:]
    assert jpeg.decode(padded)[2] == jpeg.decode(data)[2]


def _sos(data: bytes) -> int:
    """Position of the first byte after the SOS length."""
    return data.index(b"\xff\xda") + 4


def test_jpeg_errors():
    data = jpeg_bytes(photo())
    cases = [
        (b"GIF89a", "not a JPEG"),
        (b"\xff\xd8\x00\x00", "marker expected"),
        (b"\xff\xd8\xff\xd9", "no image data"),
        (b"\xff\xd8\xff\xc0\x00\x11\x08", "truncated"),
        (b"\xff\xd8\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00", "scan before frame"),
        (jpeg_bytes(photo(), progressive=True), "progressive"),
        (data[:-200], "scan without end"),
        (data[:2] + b"\xff\xdd\x00\x04\x00\x01" + data[2:], "too short"),
    ]
    sos = _sos(data)
    cases.append((data[: sos + 1] + b"\x63" + data[sos + 2 :], "missing"))  # unknown component
    cases.append((data[: sos + 2] + b"\x33" + data[sos + 3 :], "missing"))  # unknown tables
    for broken, message in cases:
        with pytest.raises(JpegError, match=message):
            jpeg.decode(broken)


def test_parse_frame_errors():
    good = bytes([8, 0, 8, 0, 8, 1, 1, 0x11, 0])
    assert jpeg.parse_frame(good, 0).n == 8
    for seg, message in (
        (bytes([12]) + good[1:], "8 bit"),
        (bytes([8, 0, 0, 0, 8, 1, 1, 0x11, 0]), "size"),
        (bytes([8, 0, 8, 0, 8, 4]) + bytes(12), "components"),
        (bytes([8, 0, 8, 0, 8, 1, 1, 0x00, 0]), "sampling"),
    ):
        with pytest.raises(JpegError, match=message):
            jpeg.parse_frame(seg, 0)


def test_parse_dqt_with_8_and_16_bit_tables():
    tables: dict[int, list[int]] = {}
    seg = bytes([0x11]) + b"\x01\x00" * 64 + bytes([0x02]) + bytes(range(64))
    jpeg.parse_dqt(seg, tables)
    assert tables[1] == [256] * 64
    assert tables[2] == list(range(64))


def test_huffman_long_codes_and_bad_codes():
    long_table = Huffman(bytes(8) + bytes([1]) + bytes(7), b"\x07")
    assert Bits(b"\x00\x00").symbol(long_table) == 7
    short_table = Huffman(bytes([1]) + bytes(15), b"\x05")
    assert Bits(b"\x00").symbol(short_table) == 5
    with pytest.raises(JpegError, match="Huffman"):
        Bits(b"\xff\xff\xff").symbol(short_table)
    assert jpeg.extend(0, 0) == 0
    assert jpeg.extend(3, 2) == 3
    assert jpeg.extend(1, 2) == -2


def test_idct_flat_blocks_and_clamping():
    idct = jpeg.make_idct(8)
    assert idct([80.0] + [0.0] * 63) == [138] * 64
    assert idct([-2000.0] + [0.0] * 63) == [0] * 64
    wave = idct([0.0, 2000.0] + [0.0] * 62)
    assert wave[0] == 255 and wave[7] == 0


def test_block_with_zero_runs_and_coefficients_past_the_end():
    dc = Huffman(bytes([1]) + bytes(15), b"\x00")
    ac = Huffman(bytes([0, 4]) + bytes(14), bytes([0xF0, 0x01, 0x00, 0xF1]))
    seg = bytes([8, 0, 8, 0, 8, 1, 1, 0x11, 0])
    for min_height, varied in ((0, True), (1, False)):
        decoder = Decoder(b"", 0)
        frame = decoder.frame = jpeg.parse_frame(seg, min_height)
        decoder._prepare(frame.n)
        part = ScanPart(frame.components[0], dc, ac, [100] * 64)
        # DC 0; ZRL; (0,1)=+1 at k=17; ZRL; ZRL; (15,1) lands past the block
        decoder.block(Bits(b"\x0c\x38"), part, 0, 0)
        assert (len(set(frame.components[0].plane)) > 1) is varied


# ---- badge ------------------------------------------------------------------------------


def test_shrink():
    pic = Picture(4, 10, bytearray(range(120)))
    assert badge.shrink(pic, 10) is pic
    small = badge.shrink(pic, 4)
    assert (small.width, small.height) == (1, 3)
    assert small.rgb == bytearray(pic.rgb[0:3] + pic.rgb[36:39] + pic.rgb[72:75])


def test_fill_row_clips():
    pic = Picture(4, 2, bytearray(24))
    badge.fill_row(pic, -2, 0, 4, b"\x01\x02\x03")
    badge.fill_row(pic, 3, 1, 5, b"\x09\x09\x09")
    badge.fill_row(pic, 0, 5, 4, b"\x07\x07\x07")
    badge.fill_row(pic, 9, 0, 4, b"\x07\x07\x07")
    assert pic.rgb == bytearray(b"\x01\x02\x03" * 2 + bytes(6) + bytes(9) + b"\x09\x09\x09")


def test_draw_paints_a_green_box_with_white_text():
    pic = Picture(300, 450, bytearray(300 * 450 * 3))
    badge.draw(pic)
    colours = {bytes(pic.rgb[i : i + 3]) for i in range(0, len(pic.rgb), 3)}
    assert colours == {bytes(3), badge.FILL, badge.INK}
    assert bytes(pic.rgb[0:3]) == bytes(3)  # top left stays as it was
    tiny = Picture(5, 5, bytearray(75))
    badge.draw(tiny)  # larger than the picture: clipped


def test_decode_png_jpeg_and_unknown():
    assert badge.decode(png_bytes(20, 30)).width == 20
    pic = badge.decode(jpeg_bytes(photo(96, 1400)))
    assert pic.height <= badge.MAX_HEIGHT
    for data in (b"GIF89a", png.SIGNATURE + b"xx", b"\xff\xd8\xff\xd9"):
        with pytest.raises(BadgeError):
            badge.decode(data)
    short_header = png.SIGNATURE + png._chunk(b"IHDR", b"\0\0")
    with pytest.raises(BadgeError):
        badge.decode(short_header)


def test_render_without_and_with_pillow():
    data, ext = badge.render(png_bytes(40, 60))
    assert ext == "png" and png.decode(data)[:2] == (40, 60)
    data, ext = badge.render(jpeg_bytes(photo(96, 1000)), Image)
    assert ext == "jpg"
    assert Image.open(io.BytesIO(data)).size == (96 * badge.MAX_HEIGHT // 1000, badge.MAX_HEIGHT)
    data, ext = badge.render(png_bytes(40, 60), Image)
    assert Image.open(io.BytesIO(data)).size == (40, 60)
    with pytest.raises(BadgeError):
        badge.render(b"garbage", Image)
