"""Function-menu icons for Print (tools/print_fx.py): the Smart Filter icons (miniature, vignetting, fish-eye) become a white print, a
black print and a 35 mm film strip, drawn in Samsung's own icon style (white-to-pale-blue fill, dark outline, rounded print shape).
Normal keeps Samsung's 'filter OFF' camera.

Skin images (stock 008264), one per set: large 115 x 115 (menu), white 64 x 64, faded 64 x 64 (the same at a quarter opacity):
  option 1 Miniature -> White:  86 / 425 / 432
  option 2 Vignetting -> Black: 85 / 428 / 431
  option 3 Fish-eye  -> 35mm:   84 / 427 / 430

Run from project root:  python tools/print_icons.py preview <out.png>
"""
import os, struct, sys
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(__file__))
import skin

KEY = (255, 0, 255, 255)
INK = (56, 55, 55)                      # Samsung's outline grey
SETS = {'large': {86: 'white', 85: 'black', 84: 'film'},
        'white': {425: 'white', 428: 'black', 427: 'film'},
        'faded': {432: 'white', 431: 'black', 430: 'film'}}
SS = 8                                  # drawn 8x larger, then scaled down


def _light(h):
    """The light fill: white at the top to pale blue at the bottom, as Samsung's icons."""
    g = Image.new('RGB', (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        g.putpixel((0, y), (round(255 - 40 * t), round(255 - 28 * t), round(255 - 8 * t)))
    return g


def draw(kind, size):
    S = size * SS
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # the small icons get a flat fill: a gradient changes every row and the RLE no longer fits their slots
    light = _light(S).resize((S, S)) if size >= 100 else Image.new('RGB', (S, S), (236, 240, 250))
    u = S / 115.0                       # drawn on the large icon's grid
    ol = round(3.5 * u)                 # outline width

    def rr(box, r, fill):
        d.rounded_rectangle([round(v * u) for v in box], radius=round(r * u), fill=fill)

    def light_shape(box, r):
        m = Image.new('L', (S, S), 0)
        ImageDraw.Draw(m).rounded_rectangle([round(v * u) for v in box], radius=round(r * u), fill=255)
        im.paste(light, (0, 0), m)

    def mountains(box, col):
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        pts = [(x0, y1), (x0 + 0.30 * w, y0 + 0.35 * h), (x0 + 0.48 * w, y0 + 0.62 * h), (x0 + 0.66 * w, y0 + 0.20 * h), (x1, y1)]
        d.polygon([(round(x * u), round(y * u)) for x, y in pts], fill=col)
        cx, cy, r = x0 + 0.22 * w, y0 + 0.22 * h, 0.11 * h
        d.ellipse([round((cx - r) * u), round((cy - r) * u), round((cx + r) * u), round((cy + r) * u)], fill=col)

    if kind in ('white', 'black'):
        outer, r = (14, 24, 101, 91), 10
        rr((outer[0] - 3.5, outer[1] - 3.5, outer[2] + 3.5, outer[3] + 3.5), r + 3, INK + (255,))
        pic = (30, 38, 85, 77)
        if kind == 'white':             # a thick light border around a dark photo with light mountains
            light_shape(outer, r)
            rr((pic[0] - 2.5, pic[1] - 2.5, pic[2] + 2.5, pic[3] + 2.5), 3, INK + (255,))
            mountains((pic[0] + 3, pic[1] + 4, pic[2] - 3, pic[3] - 1), (232, 238, 250, 255))
        else:                           # a thick dark border (light rim) around a light photo with dark mountains
            light_shape(outer, r)
            rr((outer[0] + 4, outer[1] + 4, outer[2] - 4, outer[3] - 4), r - 3, INK + (255,))
            light_shape(pic, 2)
            mountains((pic[0] + 3, pic[1] + 4, pic[2] - 3, pic[3]), INK + (255,))
    else:                               # 35 mm: a light film strip, dark sprocket holes along both edges, a dark frame window
        strip = (6, 22, 109, 93)
        rr((strip[0] - 3.5, strip[1] - 3.5, strip[2] + 3.5, strip[3] + 3.5), 6, INK + (255,))
        light_shape(strip, 4)
        for x in range(12, 104, 16):
            rr((x, 27, x + 9, 34), 2, INK + (255,))
            rr((x, 81, x + 9, 88), 2, INK + (255,))
        win = (22, 40, 93, 75)
        rr(win, 3, INK + (255,))
        mountains((win[0] + 6, win[1] + 5, win[2] - 6, win[3]), (232, 238, 250, 255))
    return im.resize((size, size), Image.LANCZOS if size >= 100 else Image.BOX)       # BOX: no ringing, so the small ones RLE-fit


def to_skin(im, faded=False):
    """RGBA -> Samsung's form: fully transparent pixels become the magenta key, the rest keep their alpha (quartered when faded);
    colours are rounded so the RLE stays small."""
    out = Image.new('RGBA', im.size, KEY)
    src, op = im.load(), out.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = src[x, y]
            if a < 10:
                continue
            c = [min(255, v * 255 // a) for v in (r, g, b)]
            c = [min(255, (v + 4) // 8 * 8) for v in c]
            a = 255 if a > 245 else a // 16 * 16 + 8
            op[x, y] = tuple(c) + ((a + 2) // 4 if faded else a,)
    return out


def patch_skin(k):
    k = bytearray(k)
    offs = skin.images(bytes(k))
    for name, icons in SETS.items():
        for idx, kind in icons.items():
            a = offs[idx]
            w, h, size, typ = struct.unpack_from('<4I', k, a)
            assert typ == 3 and w == h, (idx, w, h, typ)
            blk = skin.encode(w, h, to_skin(draw(kind, w), faded=(name == 'faded')).tobytes())
            if len(blk) > size:
                raise ValueError('Print icon for image %d is %d bytes, slot %d' % (idx, len(blk), size))
            k[a:a + len(blk)] = blk
    return bytes(k)


def preview(path):
    bg = (72, 72, 92)
    sheet = Image.new('RGB', (3 * 260 + 20, 2 * 150 + 20), bg)
    for n, kind in enumerate(('white', 'black', 'film')):
        for row, size in enumerate((115, 64)):
            im = to_skin(draw(kind, size))
            px = im.load()
            for y in range(im.height):
                for x in range(im.width):
                    if px[x, y] == KEY:
                        px[x, y] = (0, 0, 0, 0)
            big = im.resize((size * 2 if size < 100 else size, size * 2 if size < 100 else size), Image.NEAREST)
            sheet.paste(big, (20 + n * 260, 10 + row * 150), big)
    sheet.save(path)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'preview':
        preview(sys.argv[2])
    else:
        print(__doc__)
