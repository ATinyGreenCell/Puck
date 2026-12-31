"""Draws Puck's font, in the sizes the screen has, into src/font_data.c. Needs fonttools, brotli and pillow:

    uv run --with fonttools --with brotli --with pillow tools/make_font.py

What it writes is kept in the repository, so nobody needs this to build PuckOS."""

import io
import math
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONTS = HERE.parents[1] / "server/src/puck_server/dash/static/fonts"
FOREVER, RUB_OUT = 0x221E, 0x232B                          # signs that Fredoka hasn't got: drawn here
LETTERS = [*(c for c in [*range(0x20, 0x7F), *range(0xA1, 0x100)] if c != 0xAD), 0x2013, 0x2014, 0x2019, 0x201C, 0x201D, 0x2026, FOREVER, RUB_OUT]
FIGURES = [ord(c) for c in "0123456789.,:-–°C%×+ hmins"]
SIZES = (("TINY", 400, 15, LETTERS), ("SMALL", 400, 18, LETTERS), ("BODY", 400, 22, LETTERS), ("BOLD", 600, 22, LETTERS),
         ("TITLE", 600, 30, LETTERS), ("BIG", 600, 46, FIGURES), ("HUGE", 600, 104, FIGURES))


def packed(levels: list[int]) -> bytes:
    out, i = bytearray(), 0
    while i < len(levels):
        n = 1
        while n < 16 and i + n < len(levels) and levels[i + n] == levels[i]:
            n += 1
        out.append(levels[i] << 4 | n - 1)
        i += n
    return bytes(out)


def sign(which: int, size: int, bold: bool) -> tuple[Image.Image, int, int]:
    """One of our own signs, how far it takes in 1/64 pixel, and how high above the line it begins."""
    k, high = 16, round(size * 0.72)                       # drawn 16 times as large, and made small again
    w = round(high * (1.75 if which == FOREVER else 1.5))
    big = Image.new("L", (w * k, high * k), 0)
    pen, thick = ImageDraw.Draw(big), high * k * (0.15 if bold else 0.11)
    if which == FOREVER:
        pts = []
        for i in range(241):
            a = 2 * math.pi * i / 240
            d = 1 + math.sin(a) ** 2
            pts.append((w * k / 2 + (w * k / 2 - thick) * math.cos(a) / d, high * k * 0.52 + high * k * 1.02 * math.sin(a) * math.cos(a) / d))
    else:
        l, r, t, b, tip = thick, w * k - thick, high * k * 0.12, high * k * 0.92, w * k * 0.32
        pts = [(l, (t + b) / 2), (tip, t), (r, t), (r, b), (tip, b), (l, (t + b) / 2)]
        cx, cy, arm = (tip + r) / 2, (t + b) / 2, high * k * 0.17
        for dx, dy in ((1, 1), (1, -1)):
            pen.line([(cx - arm * dx, cy - arm * dy), (cx + arm * dx, cy + arm * dy)], fill=255, width=round(thick))
    for a, b in zip(pts, pts[1:]):
        pen.line([a, b], fill=255, width=round(thick))
        pen.ellipse([b[0] - thick / 2, b[1] - thick / 2, b[0] + thick / 2, b[1] + thick / 2], fill=255)
    return big.resize((w, high), Image.Resampling.LANCZOS), (w + 2) * 64, high


def main() -> None:
    out = ["// Made by tools/make_font.py from Fredoka, Copyright 2016 The Fredoka Project Authors, SIL Open Font License 1.1.\n"
           '#include "font.h"\n']
    faces = []
    for name, weight, size, letters in SIZES:
        font = TTFont(FONTS / f"fredoka-{weight}.woff2")
        font.flavor = None
        ttf = io.BytesIO()
        font.save(ttf)
        face = ImageFont.truetype(io.BytesIO(ttf.getvalue()), size)
        has = font.getBestCmap()
        data, glyphs = bytearray(), []
        for letter in sorted(set(letters)):
            if letter in (FOREVER, RUB_OUT):
                image, on, high = sign(letter, size, weight == 600)
                glyphs.append((letter, 1, -high, *image.size, on, len(data)))
                data += packed([(v * 15 + 127) // 255 for v in image.tobytes()])
                continue
            if letter not in has:
                print(f"{name}: no {chr(letter)!r}")
                continue
            c = chr(letter)
            on = round(face.getlength(c) * 64)
            left, top, right, bottom = face.getbbox(c, anchor="ls")
            w, h = max(0, right - left), max(0, bottom - top)
            if w and h:
                image = Image.new("L", (w, h), 0)
                ImageDraw.Draw(image).text((-left, -top), c, 255, font=face, anchor="ls")
                bits = packed([(v * 15 + 127) // 255 for v in image.tobytes()])
            else:
                left = top = w = h = 0
                bits = b""
            glyphs.append((letter, left, top, w, h, on, len(data)))
            data += bits
        digit = max(g[5] for g in glyphs if chr(g[0]) in "0123456789")
        capital = -face.getbbox("H" if ord("H") in letters else "0", anchor="ls")[1]
        out.append(f"static const pk_glyph {name}_G[] = {{")
        out += ["    " + " ".join("{%d,%d,%d,%d,%d,%d,%d}," % g for g in glyphs[i:i + 5]) for i in range(0, len(glyphs), 5)]
        out.append("};")
        out.append(f"static const uint8_t {name}_P[] = {{")
        out += ["    " + "".join(f"{b}," for b in data[i:i + 40]) for i in range(0, len(data), 40)]
        out.append("};\n")
        faces.append(f"    {{ {size}, {capital}, {len(glyphs)}, {digit}, {int(letters is FIGURES)}, {name}_G, {name}_P, sizeof {name}_P }},")
        print(f"{name}: {len(glyphs)} letters, {len(data)} bytes, a capital is {capital} high")
    out += ["const pk_face PK_FACES[] = {", *faces, "};", ""]
    (HERE.parent / "src/font_data.c").write_text("\n".join(out))


if __name__ == "__main__":
    main()
