"""Builds the Witnessmap pixel art (owl mascot and README banner) from the sprites below.

Standard library only, so the images can be rebuilt anywhere: python docs/art/pixelart.py
"""
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "img"

PALETTE = {
    ".": None,
    "K": (27, 26, 46),      # outline
    "B": (92, 66, 50),      # feathers
    "b": (128, 94, 70),     # light feathers
    "c": (236, 217, 180),   # belly
    "d": (196, 168, 128),   # belly marks
    "W": (247, 244, 234),   # eye white
    "Y": (245, 166, 35),    # iris
    "P": (27, 26, 46),      # pupil
    "G": (255, 255, 255),   # glint
    "O": (255, 112, 32),    # beak
    "F": (230, 98, 26),     # talons
    "T": (70, 52, 40),      # branch
    "t": (104, 78, 58),     # branch light
}

# Left half of the owl (12 columns); the right half is its mirror. "+" marks the glint; both eyes get it on the
# same side, as if lit from one place, so the right eye's glint is moved after mirroring.
OWL_LEFT = [
    "...KK.......",
    "...KbK......",
    "...KBbK.....",
    "...KBBBKKKKK",
    "..KBBBBBBBBB",
    "..KBBbbbbbbb",
    "..KBbWWWWbbb",
    "..KBWWYYWWbb",
    "..KBWYPPYWbb",
    "..KBWYP+YWbb",
    "..KBWWYYWWbO",
    "..KBbWWWWbbO",
    "..KBBbbbbbbK",
    "..KBBBcccccc",
    ".KBBBcdccdcc",
    ".KBBccccdccc",
    ".KBBcdccccdc",
    ".KBBBccdcccc",
    ".KBBBcccccdc",
    "..KBBBcdcccc",
    "..KKBBBccccc",
    "....KBBBBccc",
    "....KKFKFKKK",
    "tTTTTTFTFTTT",
    "tttttttttttt",
]


def owl():
    rows = []
    for half in OWL_LEFT:
        left = half.replace("+", "G")
        right = half.replace("+", "P")[::-1]
        if "+" in half:
            col = 23 - half.index("+")
            right = list(right)
            right[col - 12], right[col - 11] = "P", "G"
            right = "".join(right)
        rows.append(left + right)
    return rows


def blank(w, h, color):
    return [[color] * w for _ in range(h)]


def stamp(canvas, sprite, x, y, scale):
    for j, row in enumerate(sprite):
        for i, ch in enumerate(row):
            color = PALETTE[ch]
            if color is None:
                continue
            for dy in range(scale):
                for dx in range(scale):
                    cy, cx = y + j * scale + dy, x + i * scale + dx
                    if 0 <= cy < len(canvas) and 0 <= cx < len(canvas[0]):
                        canvas[cy][cx] = color


# 5x7 capitals, one string per glyph row.
FONT = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "#..#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
    ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
}

INK = (20, 20, 36)
PAPER = (236, 236, 234)
SIGNAL = (255, 91, 31)
MUTED = (120, 118, 140)
NODE = (52, 52, 84)
NODE_EDGE = (96, 96, 140)
CHECK = (110, 200, 120)
MOON = (38, 40, 74)


def fill(canvas, x, y, w, h, color):
    for cy in range(max(0, y), min(len(canvas), y + h)):
        for cx in range(max(0, x), min(len(canvas[0]), x + w)):
            canvas[cy][cx] = color


def text(canvas, s, x, y, scale, color):
    for ch in s:
        for j, row in enumerate(FONT[ch]):
            for i, bit in enumerate(row):
                if bit == "#":
                    fill(canvas, x + i * scale, y + j * scale, scale, scale, color)
        x += 6 * scale
    return x


def node(canvas, x, y, w, h):
    fill(canvas, x, y, w, h, NODE_EDGE)
    fill(canvas, x + 6, y + 6, w - 12, h - 12, NODE)


def hline(canvas, x1, x2, y, color, dash=0, thick=6):
    for x in range(x1, x2, thick):
        if dash and (x - x1) // (dash * thick) % 2:
            continue
        fill(canvas, x, y, thick, thick, color)


def arrowhead(canvas, x, y, color, thick=6):
    for k in range(4):
        fill(canvas, x - k * thick, y - k * thick, thick, (2 * k + 1) * thick, color)


def tick(canvas, x, y, color, s=6):
    for i, j in [(0, 2), (1, 3), (2, 2), (3, 1), (4, 0)]:
        fill(canvas, x + i * s, y + j * s, s, s, color)


def cross(canvas, x, y, color, s=6):
    for i in range(4):
        fill(canvas, x + i * s, y + i * s, s, s, color)
        fill(canvas, x + (3 - i) * s, y + i * s, s, s, color)


def banner():
    w, h = 1280, 640
    canvas = blank(w, h, INK)
    # Night sky: a pixel moon behind the owl and a few fixed stars.
    cx, cy, r, step = 288, 304, 236, 8
    for y in range(cy - r, cy + r, step):
        for x in range(cx - r, cx + r, step):
            if (x + step / 2 - cx) ** 2 + (y + step / 2 - cy) ** 2 <= r * r:
                fill(canvas, x, y, step, step, MOON)
    for x, y in [(40, 60), (500, 40), (620, 90), (1210, 70), (1100, 300), (980, 600), (60, 590), (520, 560), (1230, 560), (760, 40)]:
        fill(canvas, x, y, 6, 6, MUTED)
    sprite = owl()
    stamp(canvas, sprite, 96, 112, 16)
    x = text(canvas, "WITNESSMAP", 560, 150, 10, PAPER)
    fill(canvas, 560, 240, x - 560 - 10, 8, SIGNAL)
    text(canvas, "EVERY ARROW HAS A WITNESS", 560, 276, 4, MUTED)
    # A tiny map: the verified edge is solid with a tick, the declared one dashed with a cross.
    node(canvas, 560, 380, 132, 84)
    node(canvas, 800, 380, 132, 84)
    node(canvas, 1040, 380, 132, 84)
    hline(canvas, 692, 790, 419, SIGNAL)
    arrowhead(canvas, 794, 419, SIGNAL)
    tick(canvas, 724, 380, CHECK)
    hline(canvas, 932, 1030, 419, MUTED, dash=2)
    arrowhead(canvas, 1034, 419, MUTED)
    cross(canvas, 968, 380, MUTED)
    text(canvas, "JOB", 599, 412, 4, PAPER)
    text(canvas, "API", 839, 412, 4, PAPER)
    text(canvas, "DB", 1091, 412, 4, PAPER)
    text(canvas, "SEEN IN CODE", 638, 500, 3, SIGNAL)
    text(canvas, "DECLARED ONLY", 869, 500, 3, MUTED)
    return canvas


def write_png(path, canvas):
    h, w = len(canvas), len(canvas[0])
    raw = b"".join(b"\x00" + bytes(c for px in row for c in px) for row in canvas)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def pixels(path):
    """Decoded RGB rows of one of our PNGs (filter type 0 only, which is what write_png emits)."""
    data, pos, blob = path.read_bytes(), 8, b""
    while pos < len(data):
        length, tag = struct.unpack(">I4s", data[pos:pos + 8])
        if tag == b"IHDR":
            width = struct.unpack(">I", data[pos + 8:pos + 12])[0]
        if tag == b"IDAT":
            blob += data[pos + 8:pos + 8 + length]
        pos += 12 + length
    raw = zlib.decompress(blob)
    stride = width * 3 + 1
    return [raw[i + 1:i + stride] for i in range(0, len(raw), stride)]


def render():
    sprite = owl()
    scale = 16
    bg = (236, 236, 234)
    canvas = blank(len(sprite[0]) * scale + 64, len(sprite) * scale + 64, bg)
    stamp(canvas, sprite, 32, 32, scale)
    return {"owl.png": canvas, "banner.png": banner()}


def main():
    """Write the images, or with --check verify that the committed ones show exactly these pixels.

    The check compares decoded pixels, not file bytes: zlib builds compress the same pixels differently."""
    import sys
    images = render()
    if "--check" in sys.argv:
        stale = [name for name, canvas in images.items()
                 if pixels(OUT / name) != [bytes(c for px in row for c in px) for row in canvas]]
        print("pixel art matches its source" if not stale else f"out of date: {', '.join(stale)}")
        raise SystemExit(1 if stale else 0)
    for name, canvas in images.items():
        write_png(OUT / name, canvas)
    print(f"wrote {', '.join(str(OUT / n) for n in images)}")


if __name__ == "__main__":
    main()
