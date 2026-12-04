"""Builds the Witnessmap pixel art (owl mascot, README banner and its animated SVG) from the sprites below.

Every image is a list of filled rectangles, so one drawing gives both the PNGs and the SVG, whose parts appear on a
10 s loop: the first arrow is seen in code, the second is only declared, and the third claims writes until the code
shows reads. With reduced motion the SVG shows the final frame, which is also banner.png.

Standard library only, so the images can be rebuilt anywhere: python docs/art/pixelart.py
"""
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "img"
CYCLE = 10.0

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
EYE = set("WYPG")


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


def eyelids():
    """The owl with its eyes shut: feathers over every eye pixel and a dark line across the middle row."""
    rows = []
    for j, row in enumerate(owl()):
        lid = "K" if j == 9 else "b"
        rows.append("".join(lid if ch in EYE else "." for ch in row))
    return rows


def fill(art, x, y, w, h, color):
    art.append((x, y, w, h, color))


def stamp(art, sprite, x, y, scale):
    """One rectangle per run of equal pixels in a sprite row."""
    for j, row in enumerate(sprite):
        i = 0
        while i < len(row):
            k = i
            while k < len(row) and row[k] == row[i]:
                k += 1
            if PALETTE[row[i]] is not None:
                fill(art, x + i * scale, y + j * scale, (k - i) * scale, scale, PALETTE[row[i]])
            i = k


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
WRONG = (236, 72, 112)


def text(art, s, x, y, scale, color):
    for ch in s:
        for j, row in enumerate(FONT[ch]):
            i = 0
            while i < len(row):
                k = i
                while k < len(row) and row[k] == row[i]:
                    k += 1
                if row[i] == "#":
                    fill(art, x + i * scale, y + j * scale, (k - i) * scale, scale, color)
                i = k
        x += 6 * scale
    return x


def node(art, x, y, w, h):
    fill(art, x, y, w, h, NODE_EDGE)
    fill(art, x + 6, y + 6, w - 12, h - 12, NODE)


def hline(art, x1, x2, y, color, dash=0, thick=6):
    for x in range(x1, x2, thick):
        if dash and (x - x1) // (dash * thick) % 2:
            continue
        fill(art, x, y, thick, thick, color)


def vline(art, x, y1, y2, color, dash=0, thick=6):
    for y in range(y1, y2, thick):
        if dash and (y - y1) // (dash * thick) % 2:
            continue
        fill(art, x, y, thick, thick, color)


def arrowhead(art, x, y, color, thick=6):
    for k in range(4):
        fill(art, x - k * thick, y - k * thick, thick, (2 * k + 1) * thick, color)


def arrowhead_left(art, x, y, color, thick=6):
    for k in range(4):
        fill(art, x + k * thick, y - k * thick, thick, (2 * k + 1) * thick, color)


def tick(art, x, y, color, s=6):
    for i, j in [(0, 2), (1, 3), (2, 2), (3, 1), (4, 0)]:
        fill(art, x + i * s, y + j * s, s, s, color)


def cross(art, x, y, color, s=6):
    for i in range(4):
        fill(art, x + i * s, y + i * s, s, s, color)
        fill(art, x + (3 - i) * s, y + i * s, s, s, color)


def sweep(art, n, axis="x", reverse=False):
    """Cut a drawing into n slices along one axis, so the slices can appear one after another."""
    lo = min(r[0] if axis == "x" else r[1] for r in art)
    hi = max(r[0] + r[2] if axis == "x" else r[1] + r[3] for r in art)
    edges = [lo + (hi - lo) * k // n for k in range(n + 1)]
    slices = []
    for a, b in zip(edges, edges[1:]):
        part = []
        for x, y, w, h, c in art:
            if axis == "x" and max(x, a) < min(x + w, b):
                part.append((max(x, a), y, min(x + w, b) - max(x, a), h, c))
            elif axis == "y" and max(y, a) < min(y + h, b):
                part.append((x, max(y, a), w, min(y + h, b) - max(y, a), c))
        slices.append(part)
    return slices[::-1] if reverse else slices


def drawn(parts, start, step, off, final=True):
    """Slices that appear one by one from `start`, `step` seconds apart, and all leave at `off`."""
    return [(part, [(start + k * step, off)], final) for k, part in enumerate(parts)]


def banner():
    """The static drawing and the timed parts: (rectangles, [(on, off) seconds], shown in the final frame)."""
    base = []
    # Night sky: a pixel moon behind the owl and a few fixed stars.
    cx, cy, r, step = 288, 304, 236, 8
    for y in range(cy - r, cy + r, step):
        xs = [x for x in range(cx - r, cx + r, step) if (x + step / 2 - cx) ** 2 + (y + step / 2 - cy) ** 2 <= r * r]
        if xs:
            fill(base, xs[0], y, xs[-1] + step - xs[0], step, MOON)
    for x, y in [(40, 60), (500, 40), (620, 90), (1210, 70), (1100, 300), (980, 610), (60, 590), (520, 590), (1250, 600), (760, 40)]:
        fill(base, x, y, 6, 6, MUTED)
    stamp(base, owl(), 96, 112, 16)
    x = text(base, "WITNESSMAP", 560, 150, 10, PAPER)
    fill(base, 560, 240, x - 560 - 10, 8, SIGNAL)
    text(base, "EVERY ARROW HAS A WITNESS", 560, 276, 4, MUTED)
    # A tiny map: JOB -> API -> DB on top, and TASK -> DB below, routed up the right side.
    for nx in (560, 800, 1040):
        node(base, nx, 344, 132, 80)
    node(base, 560, 488, 132, 80)
    text(base, "JOB", 599, 370, 4, PAPER)
    text(base, "API", 839, 370, 4, PAPER)
    text(base, "DB", 1091, 370, 4, PAPER)
    text(base, "TASK", 580, 514, 4, PAPER)

    parts = []
    lids = []
    stamp(lids, eyelids(), 96, 112, 16)
    parts.append((lids, [(0.5, 0.62), (6.0, 6.12), (6.3, 6.42)], False))

    # Seen in code: a solid arrow with a tick.
    a1 = []
    hline(a1, 692, 790, 381, SIGNAL)
    arrowhead(a1, 794, 381, SIGNAL)
    parts += drawn(sweep(a1, 8), 0.8, 0.1, 9.4)
    mark1 = []
    tick(mark1, 724, 342, CHECK)
    text(mark1, "SEEN IN CODE", 600, 438, 3, SIGNAL)
    parts.append((mark1, [(1.7, 9.4)], True))

    # Declared only: a dashed arrow with a cross.
    a2 = []
    hline(a2, 932, 1030, 381, MUTED, dash=2)
    arrowhead(a2, 1034, 381, MUTED)
    parts += drawn(sweep(a2, 8), 2.3, 0.1, 9.4)
    mark2 = []
    cross(mark2, 968, 342, MUTED)
    text(mark2, "DECLARED ONLY", 866, 438, 3, MUTED)
    parts.append((mark2, [(3.2, 9.4)], True))

    # Declared writes: drawn dashed, then the code shows reads and it turns into a contradiction.
    def elbow(color, dash):
        bottom, side, top = [], [], []
        hline(bottom, 692, 1228, 525, color, dash=dash)
        vline(side, 1222, 381, 531, color, dash=dash)
        hline(top, 1198, 1228, 381, color, dash=dash)
        arrowhead_left(top, 1178, 381, color)
        return bottom, side, top

    bottom, side, top = elbow(MUTED, 2)
    parts += drawn(sweep(bottom, 8), 4.0, 0.1, 6.0, final=False)
    parts += drawn(sweep(side, 3, axis="y", reverse=True), 4.8, 0.1, 6.0, final=False)
    parts.append((top, [(5.1, 6.0)], False))
    claim = []
    text(claim, "WRITES", 720, 496, 3, MUTED)
    parts.append((claim, [(4.3, 6.0)], False))
    wrong = [r for piece in elbow(WRONG, 0) for r in piece]
    text(wrong, "WRITES", 720, 496, 3, WRONG)
    fill(wrong, 714, 505, 116, 4, WRONG)
    parts.append((wrong, [(6.0, 9.4)], True))
    reads = []
    text(reads, "READS", 846, 496, 3, WRONG)
    parts.append((reads, [(6.4, 9.4)], True))
    verdict = []
    text(verdict, "KIND CONTRADICTED", 720, 545, 3, WRONG)
    parts.append((verdict, [(6.8, 9.4)], True))
    return (1280, 640), INK, base, parts


def rasterize(size, background, rects):
    w, h = size
    canvas = [[background] * w for _ in range(h)]
    for x, y, rw, rh, color in rects:
        for cy in range(max(0, y), min(h, y + rh)):
            row = canvas[cy]
            for cx in range(max(0, x), min(w, x + rw)):
                row[cx] = color
    return canvas


def final_frame(size, background, base, parts):
    return rasterize(size, background, base + [r for rects, _, final in parts if final for r in rects])


def hexcolor(c):
    return "#%02x%02x%02x" % c


def paths(rects):
    """Consecutive rectangles of one colour become one path; order is kept because later ones paint over."""
    out, run, color = [], [], None
    for x, y, w, h, c in rects:
        if c != color and run:
            out.append(f'<path fill="{hexcolor(color)}" d="{"".join(run)}"/>')
            run = []
        color = c
        run.append(f"M{x} {y}h{w}v{h}h-{w}z")
    if run:
        out.append(f'<path fill="{hexcolor(color)}" d="{"".join(run)}"/>')
    return "".join(out)


def keyframes(name, windows):
    pct = lambda t: f"{t * 100 / CYCLE:.2f}%".replace(".00%", "%")
    steps = [f"0%{{opacity:0}}"]
    for on, off in windows:
        steps.append(f"{pct(on - 0.01)}{{opacity:0}}{pct(on)},{pct(off)}{{opacity:1}}{pct(off + 0.01)}{{opacity:0}}")
    return f"@keyframes {name}{{{''.join(steps)}100%{{opacity:0}}}}"


def svg(size, background, base, parts):
    w, h = size
    css = [".a{animation-duration:%gs;animation-iteration-count:infinite;animation-timing-function:linear;"
           "animation-fill-mode:both}" % CYCLE,
           "@media (prefers-reduced-motion:reduce){.a{animation:none}.h{opacity:0}}"]
    groups = []
    for i, (rects, windows, final) in enumerate(parts):
        css.append(keyframes(f"k{i}", windows) + f".k{i}{{animation-name:k{i}}}")
        groups.append(f'<g class="a k{i}{"" if final else " h"}">{paths(rects)}</g>')
    label = ("Witnessmap: a pixel-art owl watches a small map draw itself. One arrow is seen in code, one is "
             "declared only, and one that claims writes turns out to read: kind contradicted.")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'shape-rendering="crispEdges" role="img" aria-label="{label}"><title>{label}</title>'
            f'<style>{"".join(css)}</style><rect width="{w}" height="{h}" fill="{hexcolor(background)}"/>'
            f"{paths(base)}{''.join(groups)}</svg>\n")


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
    mascot = []
    stamp(mascot, sprite, 32, 32, scale)
    size = (len(sprite[0]) * scale + 64, len(sprite) * scale + 64)
    scene = banner()
    return ({"owl.png": rasterize(size, (236, 236, 234), mascot), "banner.png": final_frame(*scene)},
            {"banner.svg": svg(*scene)})


def main():
    """Write the images, or with --check verify that the committed ones match this source.

    PNGs are compared by decoded pixels, not file bytes: zlib builds compress the same pixels differently."""
    import sys
    images, vectors = render()
    if "--check" in sys.argv:
        stale = [name for name, canvas in images.items()
                 if pixels(OUT / name) != [bytes(c for px in row for c in px) for row in canvas]]
        stale += [name for name, doc in vectors.items()
                  if not (OUT / name).exists() or (OUT / name).read_text(encoding="utf-8") != doc]
        print("pixel art matches its source" if not stale else f"out of date: {', '.join(stale)}")
        raise SystemExit(1 if stale else 0)
    for name, canvas in images.items():
        write_png(OUT / name, canvas)
    for name, doc in vectors.items():
        (OUT / name).write_text(doc, encoding="utf-8")
    print(f"wrote {', '.join(str(OUT / n) for n in [*images, *vectors])}")


if __name__ == "__main__":
    main()
