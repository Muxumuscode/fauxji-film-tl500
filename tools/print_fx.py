"""PRINT: Sajin Genzo-style prints straight out of the camera, in every mode (build_fauxji.py, plain and --film).

The Smart Filter menu item becomes "Print": Normal / White / Black / 35mm. Every print gets a clean lab-scan tone (blacks just off
black, whites just under paper white, colour left to the film look) and is framed, painted over the photo's edges (nothing is resized): White / Black, an 84 px border all round with
"FAUXJIFILM <film>" in the bottom-right corner; 35mm, the FAUXJIFILM edge print: dark film edges top and bottom with sprocket holes,
"FAUXJIFILM <film>" and the frame number in orange along the top, a bar code with "<n>A" along the bottom. The film name is the look
the photo was taken with. Only the JPEG is printed; a RAW stays as it was. The setting is the camera's own, kept when switched off.

How (static research, stock 008264):
  * Smart Filter is UI setting 0x45, its value in the UI cache at 0xC0D7F300 + 0x50 (0 Normal, 1..3 the three filters). The filter
    reaches the image through 0xC04DB268, which turns the value into CapInfo 0x35 (1 normal, 2 miniature, 4, 3) and switches the
    live-view miniature mode (0xC0470C1C); 0xC04DBEC0 changes a display mode for value 1. Both are pinned to "normal" here, so the
    filters never run, and the places that let a filter switch other things off are made to read 0: the Photo-Style apply
    0xC04D1538 skipped the film look whenever a filter was set, 0xC04CDBDC and 0xC04D2820 cleared two other settings.
  * The finished photo before JPEG encoding is where the date stamp is drawn: the capture code 0xC03C5B70 calls the imprint with
    image = capture info + 0xA8 (tools/film_stamp.py). That image record holds the buffer's bytes a row [+0] and rows [+4], the photo
    as a window of it: width [+8] at x [+0xC], height [+0x10] at y [+0x14] (the capture code 0xC03C5A80 fills them from the size and
    zoom tables 0xC079EBF4 / 0xC079ED84: a 3648 x 2736 photo sits at 0, 0 in a 3840-byte row, the JPEG keeps only the window), the Y
    plane [+0x18] and the format [+0x28] (2 = Y plane then a full-size interleaved U/V plane at Y + [+0] * [+4], as the stamp's blitter
    writes it). The first camera test used [+0] as the width and centred the print on 3840 columns: the right frame was cut off. `printhook` replaces the
    `ldr lr, [r8, #0x1c8]` just before the stamp check (0xC03C5C4C), so the print is made first and the date goes on top of it.
  * `printfx`, in place: the inside of the frame through the print tables (YLUT for Y, ULUT / VLUT for the U / V bytes) two words at
    a time; the frame (spans of words); for 35mm the sprocket holes (rounded corners from a 32-step table); then the text (`draw`: a 5 x 9
    font, each font pixel a sx x sy block from `blk`, clipped to the photo) and the bar code (`bars`). All sizes are shares of the height.
Code and tables in dead factory code 0xC0428EC0-0xC042A49C: CProductionModeSystemFunc (to 0xC0429E24) and the functions 0xC0429E24,
0xC0429EF8, 0xC0429F44, 0xC042A0B0, 0xC042A168, 0xC042A3F4 after it (tools/liveness.py: no data-referenced ancestor; their only callers
are in the factory dispatcher at 0xC042DAA4..0xC042DBD4; the words at 0xC0843FF8.. that point at start+4 are unwind entries).
Tests: python tools/test_print.py (runs this machine code on small images against the Python model below).
"""
import math
import struct

import fauxji_ui as ui
from diag_probe import (Asm, R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, IP, LR, AL, EQ, NE, HS, LO, GE, LT, MOV, ORR, AND, SUB,
                        ADD, mov_i, mov_r, add_i, sub_i, cmp_i, cmp_r, tst_i, ldr, str_, push, pop, dp_i, dp_r, lsr_i, lsl_i)

B = ui.B
R11 = 11
SP = 13
HI, GT, LE = 0x8, 0xC, 0xD
CODE_AT, CODE_END = 0xC0428EC0, 0xC042A49C          # CProductionModeSystemFunc and the five factory functions after it (all dead)
HOOK_SITE, HOOK_STOCK = 0xC03C5C4C, 0xE598E1C8          # ldr lr, [r8, #0x1c8] (capture flags) before the stamp check
UI_CACHE, FILTER_OFF = 0xC0D7F300, 0x50                  # Smart Filter value
IMAGE_OFF = 0xA8                                         # image record inside the capture info (as the stamp call passes it)

# Smart Filter switched off: (address, stock word, new word)
FILTER_PATCHES = [
    (0xC04DB2C8, 0xE1A00009, 0xE3A00001),   # mov r0, sb  ->  mov r0, #1      CapInfo 0x35 is always "normal"
    (0xC04DB2D8, 0xE35A0001, 0xE35A00FF),   # cmp sl, #1  ->  cmp sl, #0xff   live-view miniature mode never on
    (0xC04DBF00, 0xE3580001, 0xE35800FF),   # cmp r8, #1  ->  cmp r8, #0xff   no miniature display mode
    (0xC04D1548, 0xE59EE050, 0xE3A0E000),   # ldr lr, [lr, #0x50] -> mov lr, #0   Photo Style (the film look) is applied
    (0xC04CDCE8, 0xE59EE050, 0xE3A0E000),   #   ... does not clear UI field +0x104
    (0xC04D282C, 0xE59EE050, 0xE3A0E000),   #   ... does not clear UI field +0x2c
]
# (FAUXJI72 also made Print's apply 0xC04D13E0 run with a film look on, `ldr lr, [lr, #0x40]` at 0xC04D13EC -> `mov lr, #0`. Owner on
#  TL-F73: with Print on, the AE-L button's ACROS no longer turned the screen black and white and the photos came out PROVIA; with
#  Print off it worked. Samsung skips that apply with a Photo Style set for a reason, so FAUXJI74 leaves it stock. The Print lock the
#  owner hit was in M, which kept Samsung's option masks until FAUXJI73's unlock covered M.)

# FAUXJI73: the rest of Samsung's rules that tied Print / the film look to other settings or to the shooting mode
NOP = 0xE1A00000
UNLOCK_PATCHES = [
    (0xC04D283C, 0xE59EE040, 0xE3A0E000),   # item 0x3a apply: a film look no longer switches UI +0x2c (face detection) off
    (0xC04D1448, 0x1A000001, NOP),          # Print apply: no longer resets UI +0x38 when it is 2 or 3
    (0xC04D14C8, 0x0A000013, 0xEA000013),   # Print apply: no longer forces UI +0x6c >= 3, +0x70 = 7, +0x7c = 0 (Miniature's movie rules)
    (0xC04D0950, 0x2A000020, 0x2A00001A),   # film look on mode entry: modes 8+ load the saved look (was PROVIA)
    (0xC04D0964, 0xC04D09D8, 0xC04D09C0),   #   ... mode 0
    (0xC04D0968, 0xC04D09D8, 0xC04D09C0),   #   ... mode 1
    (0xC04D0994, 0x1A000003, 0xEA000003),   #   ... mode 7 whatever system value 0x5d is
    (0xC04D0A6C, 0xEA000019, 0xEA000013),   # Print on mode entry: every mode loads the saved Print (was Normal outside 2..5 / 7)
    (0xC04D0A80, 0xEA000014, 0xEA00000E),   #   ... modes above 5
    (0xC04D0A94, 0x1A000003, 0xEA000003),   #   ... mode 7 whatever system value 0x5d is
    (0xC04D2CF8, 0xE58EC050, NOP),          # mode-change reset: Print is kept
    (0xC04D2D2C, 0xE35E0001, 0xE35E00FF),   # mode-change reset: Bleach Bypass (stock Sketch) is kept
    (0xC04D2D3C, 0xE35E0002, 0xE35E00FF),   #   ... Nostalgic Neg. (stock Defog) is kept
]

WHITE, BLACK, FILM = 1, 2, 3
ORANGE = (181, 49, 181)                                  # the film's edge-print orange (255, 170, 40) as Y, U, V
# per print: frame colour, text colour (Y, U, V), frame top / bottom and sides in 1/1024 of the height, text scale in 1/2^20 of the height
MODES = {WHITE: dict(frame=(0xF2, 0x7E, 0x82), text=(57, 125, 130), ky=31, kx=31, sx=1534, sy=1917),   # 84 px border, 4 x 5 px font pixels
         BLACK: dict(frame=(0x0E, 0x80, 0x80), text=ORANGE, ky=31, kx=31, sx=1534, sy=1917),
         FILM: dict(frame=(0x0B, 0x7F, 0x81), text=ORANGE, ky=90, kx=15, sx=2683, sy=3450)}     # 240 px film edges, 40 px frame gaps, 7 x 9
HOLE = (0x19, 0x7F, 0x81)                                # sprocket holes: dark grey, just lighter than the film
# 35mm, in 1/1024 of the height (the 70 % strip): hole pitch, hole width / height, gap to the picture, corner radius
PITCH, HOLE_W, HOLE_H, HOLE_GAP, HOLE_R = 106, 62, 44, 8, 11
# edge print: margin from the frame gap, arrow and label spacing, bar pitch, gap between bars (1/1024 of h), bar height (1/1024 of the band)
EDGE_M, ARROW_SP, LABEL_SP, BAR_UNIT, BAR_GAP, BAR_H = 11, 15, 19, 10, 3, 635
BARS = 0b11010011101101001110101100111010               # long (1) and short (0) bars, repeated
FRAMES = 36                                              # the frame number counts 1 .. 36 over the 35mm prints since power on
PREFIX = 'FAUXJIFILM  '
LOOK_NAMES = ('PROVIA', 'BLEACH BYPASS', 'NOSTALGIC NEG.', 'ASTIA', 'VELVIA', 'REALA ACE', 'CLASSIC CHROME', 'CLASSIC NEG.',
              'ETERNA', 'ACROS', 'SEPIA')                # PHOTO STYLE 0 .. 10 (film_exif.NAMES, upper case)
# 5 x 9 bold condensed pixel font for the edge print: one byte a row, bit 4 = the left column
FONT = {
    'A': (0x0E, 0x1B, 0x1B, 0x1B, 0x1F, 0x1B, 0x1B, 0x1B, 0x1B),
    'B': (0x1E, 0x1B, 0x1B, 0x1E, 0x1B, 0x1B, 0x1B, 0x1B, 0x1E),
    'C': (0x0E, 0x1B, 0x18, 0x18, 0x18, 0x18, 0x18, 0x1B, 0x0E),
    'E': (0x1F, 0x18, 0x18, 0x1E, 0x18, 0x18, 0x18, 0x18, 0x1F),
    'F': (0x1F, 0x18, 0x18, 0x1E, 0x18, 0x18, 0x18, 0x18, 0x18),
    'G': (0x0E, 0x1B, 0x18, 0x18, 0x1B, 0x1B, 0x1B, 0x1B, 0x0F),
    'H': (0x1B, 0x1B, 0x1B, 0x1F, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B),
    'I': (0x1E, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x1E),
    'J': (0x07, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x1B, 0x0E),
    'L': (0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x1F),
    'M': (0x11, 0x1B, 0x1F, 0x1F, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B),
    'N': (0x1B, 0x1D, 0x1D, 0x1F, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B),
    'O': (0x0E, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x0E),
    'P': (0x1E, 0x1B, 0x1B, 0x1B, 0x1E, 0x18, 0x18, 0x18, 0x18),
    'R': (0x1E, 0x1B, 0x1B, 0x1B, 0x1E, 0x1B, 0x1B, 0x1B, 0x1B),
    'S': (0x0E, 0x1B, 0x18, 0x1C, 0x0E, 0x07, 0x03, 0x1B, 0x0E),
    'T': (0x1F, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C),
    'U': (0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x0E),
    'V': (0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x0E, 0x0E, 0x04),
    'X': (0x1B, 0x1B, 0x0E, 0x0E, 0x04, 0x0E, 0x0E, 0x1B, 0x1B),
    'Y': (0x1B, 0x1B, 0x1B, 0x0E, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C),
    '0': (0x0E, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x1B, 0x0E),
    '1': (0x0C, 0x1C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x1E),
    '2': (0x0E, 0x1B, 0x03, 0x03, 0x06, 0x0C, 0x18, 0x18, 0x1F),
    '3': (0x0E, 0x1B, 0x03, 0x03, 0x06, 0x03, 0x03, 0x1B, 0x0E),
    '4': (0x03, 0x07, 0x0F, 0x1B, 0x1B, 0x1F, 0x03, 0x03, 0x03),
    '5': (0x1F, 0x18, 0x18, 0x1E, 0x03, 0x03, 0x03, 0x1B, 0x0E),
    '6': (0x0E, 0x1B, 0x18, 0x1E, 0x1B, 0x1B, 0x1B, 0x1B, 0x0E),
    '7': (0x1F, 0x03, 0x03, 0x06, 0x06, 0x0C, 0x0C, 0x0C, 0x0C),
    '8': (0x0E, 0x1B, 0x1B, 0x0E, 0x1B, 0x1B, 0x1B, 0x1B, 0x0E),
    '9': (0x0E, 0x1B, 0x1B, 0x1B, 0x0F, 0x03, 0x03, 0x1B, 0x0E),
    '.': (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    '>': (0x18, 0x1C, 0x1E, 0x1F, 0x1F, 0x1E, 0x1C, 0x18, 0x00),
}


# the print's tone (FAUXJI73: a clean lab scan; FAUXJI69-72 aged it: blacks 18, whites 236, gamma 0.93, 82 % chroma, U -5, V +6,
# which faded the film look a second time and left the photo greyer than its own frame): Y 0..255 -> blacks just off black, whites
# just under the white border (242) and paper white; the colour is the film look's own, so the U / V pass is left out when its tables
# change nothing (UV_PASS)
BLACK_LIFT, WHITE_TOP, MID_GAMMA = 6, 248, 1.0
CHROMA, U_SHIFT, V_SHIFT = 1.0, 0, 0


def ylut():
    return bytes(min(255, max(0, round(BLACK_LIFT + (WHITE_TOP - BLACK_LIFT) * (y / 255) ** MID_GAMMA))) for y in range(256))


def uvlut(shift):
    return bytes(min(255, max(0, round(128 + (c - 128) * CHROMA + shift))) for c in range(256))


UV_PASS = any(uvlut(k) != bytes(range(256)) for k in (U_SHIFT, V_SHIFT))


def corner():
    """Inset of a rounded corner, 32 steps of the distance from the hole's edge (0..r), in 1/256 of the radius."""
    return bytes(min(255, round(256 * (1 - math.sqrt(max(0.0, 1 - (1 - (q + 0.5) / 32) ** 2))))) for q in range(32))


def thickness(h, k):
    return ((h * k >> 10) + 2) & ~3


def u(h, k):
    return h * k >> 10


def geometry(w, h, mode):
    """Every size printfx works out, the same integer maths (sizes in 1/1024 of the photo's height, text scales in 1/2^20)."""
    m = MODES[mode]
    g = dict(oy=thickness(h, m['ky']), ox=thickness(h, m['kx']))
    g['dh'], g['dw'] = h - 2 * g['oy'], w - 2 * g['ox']
    g['sx'], g['sy'] = max(1, h * m['sx'] >> 20), max(1, h * m['sy'] >> 20)
    g['th'] = 9 * g['sy']
    if mode == FILM:
        g['P'] = max(1, u(h, PITCH))
        g['hw2'] = h * HOLE_W >> 11
        g['hh'], g['gap'], g['r'] = u(h, HOLE_H), u(h, HOLE_GAP), u(h, HOLE_R)
        c = w >> 1
        g['xs'] = c - (c + g['hw2']) // g['P'] * g['P']
        g['tp'] = g['oy'] - g['gap'] - g['hh']                    # the band between the holes and the film's outer edge
        g['bands'] = (g['tp'], h - g['oy'] + g['gap'])
        g['m'], g['sp'], g['bg'] = u(h, EDGE_M), u(h, ARROW_SP), u(h, LABEL_SP)
        g['unit'] = max(2, u(h, BAR_UNIT))
        g['barw'] = max(1, g['unit'] - u(h, BAR_GAP))
        g['bh'] = g['tp'] * BAR_H >> 10
    return g


def strw(s):
    """Width in font columns, each character with its 2-column spacing (7), a space 4."""
    return sum(4 if ch == ' ' else 7 for ch in s)


def model(Y, UV, w, h, mode, look=0, frame=1):
    """Python reference of printfx on bytearrays (a w x h photo, rows of w bytes)."""
    yl, ul, vl = ylut(), uvlut(U_SHIFT), uvlut(V_SHIFT)
    g = geometry(w, h, mode)
    ox, oy, dw, dh, sx, sy = g['ox'], g['oy'], g['dw'], g['dh'], g['sx'], g['sy']
    for yy in range(oy, oy + dh):                         # the print's tone where it lies
        for x in range(ox, ox + dw):
            Y[yy * w + x] = yl[Y[yy * w + x]]
            UV[yy * w + x] = (ul if x % 2 == 0 else vl)[UV[yy * w + x]]
    yc, uc, vc = MODES[mode]['frame']

    def span(y, x0, x1, c):
        for x in range(x0, x1):
            Y[y * w + x] = c[0]
            UV[y * w + x] = c[1] if x % 2 == 0 else c[2]
    for y in range(h):
        if y < oy or y >= oy + dh:
            span(y, 0, w, (yc, uc, vc))
        else:
            span(y, 0, ox, (yc, uc, vc))
            span(y, w - ox, w, (yc, uc, vc))
    if mode == FILM:
        ins, r, hh, hw2 = corner(), g['r'], g['hh'], g['hw2']
        for start in g['bands']:
            for j in range(hh):
                d = min(j, hh - 1 - j)
                inset = r * ins[d * 32 // r] >> 8 if d < r else 0
                xc = g['xs']
                while True:
                    x0 = max(0, (xc - hw2 + inset + 2) & ~3)
                    x1 = min(w, (xc + hw2 - inset + 2) & ~3)
                    if x1 > x0:
                        span(start + j, x0, x1, HOLE)
                    xc += g['P']
                    if xc - hw2 >= w:
                        break
    tc = MODES[mode]['text']

    def blk(x, y, bw, bh):
        for yy in range(max(0, y), min(h, y + bh)):
            for xx in range(max(0, x), min(w, x + bw)):
                Y[yy * w + xx] = tc[0]
                UV[yy * w + xx] = tc[1] if xx % 2 == 0 else tc[2]

    def draw(s, x, y):
        for ch in s:
            if ch == ' ':
                x += 4 * sx
                continue
            if ch in FONT:
                for row, bits in enumerate(FONT[ch]):
                    for col in range(5):
                        if bits >> (4 - col) & 1:
                            blk(x + col * sx, y + row * sy, sx, sy)
            x += 7 * sx
        return x
    name = LOOK_NAMES[look if 0 <= look < len(LOOK_NAMES) else 0]
    tw = (strw(PREFIX) + strw(name) - 2) * sx
    if mode != FILM:                                      # bottom-right corner of the border
        y = h - oy + ((oy - g['th']) >> 1)
        draw(name, draw(PREFIX, w - ox - tw, y), y)
        return
    num, lab = str(frame), str(frame) + 'A'
    numw, m = (strw(num) - 2) * sx, g['m']
    tp, th = g['tp'], g['th']
    ty = (tp - th) >> 1                                    # top edge: frame number, FAUXJIFILM <film>, frame number
    draw(num, ox + m, ty)
    draw(name, draw(PREFIX, (w - tw) >> 1, ty), ty)
    draw(num, w - ox - m - numw, ty)
    by = h - tp + ((tp - g['bh']) >> 1)                    # bottom edge: number, arrow, bar code, <n>A, bar code
    ly = by + ((g['bh'] - th) >> 1)
    draw(num, ox + m, ly)
    ax = ox + m + numw + g['sp']
    draw('>', ax, ly)
    labw = (strw(lab) - 2) * sx
    lx = (w - labw) >> 1

    def bars(x, x1):
        i = 0
        while x + g['unit'] <= x1:
            hg = g['bh'] if BARS >> (31 - (i & 31)) & 1 else g['bh'] >> 1
            blk(x, by + g['bh'] - hg, g['barw'], hg)
            x += g['unit']
            i += 1
    bars(ax + 5 * sx + g['sp'], lx - g['bg'])
    bars(lx + labw + g['bg'], w - ox - m)
    draw(lab, lx, ly)


# ---- instruction helpers missing from diag_probe
def cc(word, cond): return (word & 0x0FFFFFFF) | (cond << 28)
def ldrb_r(rd, rn, rm): return 0xE7D00000 | (rn << 16) | (rd << 12) | rm          # ldrb rd, [rn, rm]
def ldrb_i(rd, rn, off): return 0xE5D00000 | (rn << 16) | (rd << 12) | off         # ldrb rd, [rn, #off]
def ldrb_post(rd, rn): return 0xE4D00001 | (rn << 16) | (rd << 12)                # ldrb rd, [rn], #1
def strb_i(rd, rn, off): return 0xE5C00000 | (rn << 16) | (rd << 12) | off         # strb rd, [rn, #off]
def strb_r(rd, rn, rm): return 0xE7C00000 | (rn << 16) | (rd << 12) | rm           # strb rd, [rn, rm]
def strb_post(rd, rn): return 0xE4C00001 | (rn << 16) | (rd << 12)                # strb rd, [rn], #1
def str_x(rd, rn, rm): return 0xE7800000 | (rn << 16) | (rd << 12) | rm            # str rd, [rn, rm]
def str_post(rd, rn): return 0xE4800004 | (rn << 16) | (rd << 12)                  # str rd, [rn], #4
def mul(rd, rm, rs): return 0xE0000090 | (rd << 16) | (rs << 8) | rm               # rd = rm * rs (rd != rm)
def and_i(rd, rn, v): return dp_i(AND, rd, rn, v)
def bic_i(rd, rn, v): return dp_i(14, rd, rn, v)
def rsb_i(rd, rn, v): return dp_i(3, rd, rn, v)
def subs_i(rd, rn, v): return dp_i(SUB, rd, rn, v, s=1)
def movs_lsr(rd, rm, n): return dp_r(MOV, rd, 0, rm, s=1, shift=1, amt=n)
def asr_i(rd, rm, n): return dp_r(MOV, rd, 0, rm, shift=2, amt=n)
def lsr_r(rd, rm, rs): return 0xE1A00030 | (rd << 12) | (rs << 8) | rm             # mov rd, rm, lsr rs
def ldm(rn, regs): return 0xE8900000 | (rn << 16) | sum(1 << r for r in regs)      # ldmia rn, {regs}
def stm_wb(rn, regs): return 0xE8A00000 | (rn << 16) | sum(1 << r for r in regs)   # stmia rn!, {regs}
def mov_pc_lr(cond=AL): return (cond << 28) | 0x01A0F00E


FP = R11                                                  # printfx's frame, kept in r11 by every routine
SLOTS = ('W H S YP UVP MODE OY OX DH DW YCOL UVCOL TCOL SX SY TH P HW2 HH GAP R XS BSTART T0 T1 T2 TP BH BY LY NUMW LABW LX AX '
         'NAME M SPC BG UNIT BARW').split()
F = {n: 4 * i for i, n in enumerate(SLOTS)}
FRAME_SIZE = (4 * len(SLOTS) + 7) & ~7
# data after the code: placeholders in the literal pool, replaced once the code's size is known
DATA = ('CNT', 'NUMBUF', 'LABBUF', 'YLUT', 'ULUT', 'CORNER', 'ORDER', 'GLYPHS', 'NAMES', 'PREFIX', 'ARROW')
PH = {n: 0xFFFF0100 + i for i, n in enumerate(DATA)}


def data_blob():
    """(bytes, {name: offset}) of everything after the code."""
    out, at = bytearray(), {}

    def put(n, b, align=1):
        while len(out) % align:
            out.append(0)
        at[n] = len(out)
        out.extend(b)
    order = ''.join(FONT)
    put('CNT', bytes(4), 4)
    put('NUMBUF', bytes(4))
    put('LABBUF', bytes(4))
    put('YLUT', ylut())
    put('ULUT', uvlut(U_SHIFT) + uvlut(V_SHIFT))
    put('CORNER', corner())
    put('ORDER', order.encode() + b'\0')
    put('GLYPHS', b''.join(bytes(FONT[c]) for c in order))
    offs, strs = [], b''
    for n in LOOK_NAMES:
        offs.append(len(LOOK_NAMES) + len(strs))
        strs += n.encode() + b'\0'
    assert max(offs) < 256
    put('NAMES', bytes(offs) + strs)
    put('PREFIX', PREFIX.encode() + b'\0')
    put('ARROW', b'>\0')
    return bytes(out), at


def uh(a, rd, k):
    """rd = h * k >> 10 (clobbers ip)."""
    assert k < 256
    a.w(ldr(rd, FP, F['H']), mov_i(IP, k), mul(rd, IP, rd), lsr_i(rd, rd, 10))


def tint(a, uv):
    """The inside of the frame (dw x dh at ox, oy) through the print tables where it lies, two words at a time
    (Y: Y bytes; U/V: U V U V, ox is a multiple of 4 so every word starts on a U). r7 = table for even bytes, r6 for odd bytes."""
    n = 'uv' if uv else 'y'
    a.w(ldr(R0, FP, F['OY']), ldr(R1, FP, F['S']), mul(R2, R1, R0), ldr(R3, FP, F['UVP' if uv else 'YP']), dp_r(ADD, R2, R3, R2))
    a.w(ldr(R0, FP, F['OX']), dp_r(ADD, R2, R2, R0), ldr(R4, FP, F['DH']))         # r2 = first row, r4 = rows
    a.lit(R7, PH['ULUT'] if uv else PH['YLUT'])
    a.w(add_i(R6, R7, 256) if uv else mov_r(R6, R7))
    a.w(cmp_i(R4, 0))
    a.b(LE, 'ti_end_' + n)
    a.label('ti_row_' + n)
    a.w(mov_r(R5, R2), ldr(IP, FP, F['DW']))
    a.label('ti_w_' + n)
    a.w(ldm(R5, (R0, R3)))
    for src, dst in ((R0, R8), (R3, R10)):
        a.w(and_i(dst, src, 255), ldrb_r(dst, R7, dst))
        a.w(lsr_i(R9, src, 8), and_i(R9, R9, 255), ldrb_r(R9, R6, R9), dp_r(ORR, dst, dst, R9, shift=0, amt=8))
        a.w(lsr_i(R9, src, 16), and_i(R9, R9, 255), ldrb_r(R9, R7, R9), dp_r(ORR, dst, dst, R9, shift=0, amt=16))
        a.w(lsr_i(R9, src, 24), ldrb_r(R9, R6, R9), dp_r(ORR, dst, dst, R9, shift=0, amt=24))
    a.w(stm_wb(R5, (R8, R10)), subs_i(IP, IP, 8))
    a.b(NE, 'ti_w_' + n)
    a.w(dp_r(ADD, R2, R2, R1), subs_i(R4, R4, 1))
    a.b(NE, 'ti_row_' + n)
    a.label('ti_end_' + n)


def call_draw(a, s_ph=None, s_slot=None, x=None, y_slot='LY'):
    """draw(string, x, y): the string from a data placeholder or a frame slot; x already in r1 unless given as code."""
    if s_ph is not None:
        a.lit(R0, PH[s_ph])
    else:
        a.w(ldr(R0, FP, F[s_slot]))
    a.w(ldr(R2, FP, F[y_slot]))
    a.b(AL, 'draw', link=True)


def strw_of(a, s_ph=None, s_slot=None):
    """r0 = strw(string)."""
    if s_ph is not None:
        a.lit(R0, PH[s_ph])
    else:
        a.w(ldr(R0, FP, F[s_slot]))
    a.b(AL, 'strw', link=True)


def code():
    a = Asm(CODE_AT)
    # ---- replaces `ldr lr, [r8, #0x1c8]` in the capture code: print when the Print setting is 1..3, then the stock load
    a.label('printhook')
    a.w(push(0x500F))                                      # push {r0-r3, ip, lr}
    a.lit(R1, UI_CACHE)
    a.w(ldr(R1, R1, FILTER_OFF), cmp_i(R1, 0))
    a.b(EQ, 'ph_done')
    a.w(cmp_i(R1, 3))
    a.b(HI, 'ph_done')
    a.w(add_i(R0, R8, IMAGE_OFF))
    a.b(AL, 'printfx', link=True)
    a.label('ph_done')
    a.w(pop(0x500F), mov_r(IP, LR), ldr(LR, R8, 0x1C8), mov_r(15, IP))

    # ---- printfx(r0 = image record, r1 = 1 white / 2 black / 3 35mm)
    a.label('printfx')
    a.w(push(0x4FF0), sub_i(SP, SP, FRAME_SIZE), mov_r(FP, SP))        # push {r4-r11, lr}; r11 = the frame
    a.w(ldr(R2, R0, 0x28), cmp_i(R2, 2))
    a.b(NE, 'pf_out')                                      # not the Y + UV layout: leave the photo alone
    # the photo is a window of the buffer: width [+8] at x [+0xC], height [+0x10] at y [+0x14]; the buffer is [+0] bytes a row
    # (3840 for a 3648 photo) and [+4] rows, its U/V plane at Y + [+0] * [+4]
    a.w(ldr(R4, R0, 8), ldr(R5, R0, 0x10), ldr(R6, R0, 0x18), ldr(R7, R0, 0), ldr(R8, R0, 4), ldr(R9, R0, 0xC), ldr(R10, R0, 0x14))
    for reg, lim, cond in ((R4, 128, LO), (R5, 128, LO), (R4, 4096, HS), (R5, 4096, HS), (R9, 4096, HS), (R10, 4096, HS),
                           (R7, 8192, HS), (R8, 8192, HS)):
        a.w(cmp_i(reg, lim))
        a.b(cond, 'pf_out')                                # 128 .. 4095 pixels each way, the window and the buffer in range
    a.w(tst_i(R4, 7))
    a.b(NE, 'pf_out')                                      # width a multiple of 8
    a.w(dp_r(ORR, R3, R7, R9), tst_i(R3, 3))
    a.b(NE, 'pf_out')                                      # rows and the window's x on word boundaries
    a.w(dp_r(ADD, R3, R9, R4), cmp_r(R3, R7))
    a.b(HI, 'pf_out')                                      # x + width inside the row
    a.w(dp_r(ADD, R3, R10, R5), cmp_r(R3, R8))
    a.b(HI, 'pf_out')                                      # y + height inside the buffer
    a.w(mul(R3, R10, R7), dp_r(ADD, R3, R3, R9))                                                       # window start: y * row + x
    a.w(mul(R2, R7, R8), dp_r(ADD, R2, R6, R2), dp_r(ADD, R2, R2, R3), dp_r(ADD, R6, R6, R3))          # U/V and Y of the window
    a.w(str_(R4, FP, F['W']), str_(R5, FP, F['H']), str_(R6, FP, F['YP']), str_(R2, FP, F['UVP']), str_(R7, FP, F['S']))
    a.w(str_(R1, FP, F['MODE']))
    # the film look's name (PHOTO STYLE, UI cache + 0x40; out of range: the first)
    a.lit(R3, UI_CACHE)
    a.w(ldr(R0, R3, 0x40), cmp_i(R0, len(LOOK_NAMES) - 1), mov_i(R0, 0, HI))
    a.lit(R3, PH['NAMES'])
    a.w(ldrb_r(R0, R3, R0), dp_r(ADD, R0, R3, R0), str_(R0, FP, F['NAME']))
    # the mode's colours and sizes
    for mode, m in MODES.items():
        a.w(cmp_i(R1, mode))
        a.b(NE, 'pf_m%d' % (mode + 1))
        yc, uc, vc = m['frame']
        ty, tu, tv = m['text']
        a.lit(R9, yc * 0x01010101)
        a.lit(R2, (vc << 24) | (uc << 16) | (vc << 8) | uc)
        a.lit(R3, ty | (tu << 8) | (tv << 16))
        a.w(str_(R9, FP, F['YCOL']), str_(R2, FP, F['UVCOL']), str_(R3, FP, F['TCOL']))
        a.w(mov_i(R6, m['ky']), mov_i(R7, m['kx']))
        a.lit(R8, m['sx'])
        a.lit(R9, m['sy'])
        a.b(AL, 'pf_geo')
        a.label('pf_m%d' % (mode + 1))
    a.b(AL, 'pf_out')
    a.label('pf_geo')
    for kreg, slot in ((R6, 'OY'), (R7, 'OX')):            # thickness: ((h k >> 10) + 2) & ~3
        a.w(mul(R0, kreg, R5), lsr_i(R0, R0, 10), add_i(R0, R0, 2), bic_i(R0, R0, 3), str_(R0, FP, F[slot]))
    a.w(ldr(R0, FP, F['OY']), dp_r(SUB, R1, R5, R0, shift=0, amt=1), str_(R1, FP, F['DH']))         # dh = h - 2 oy
    a.w(ldr(R0, FP, F['OX']), dp_r(SUB, R1, R4, R0, shift=0, amt=1), str_(R1, FP, F['DW']))         # dw = w - 2 ox
    for kreg, slot in ((R8, 'SX'), (R9, 'SY')):            # text scale: max(1, h k >> 20)
        a.w(mul(R0, kreg, R5), lsr_i(R0, R0, 20), cmp_i(R0, 0), mov_i(R0, 1, EQ), str_(R0, FP, F[slot]))
    a.w(dp_r(ADD, R0, R0, R0, shift=0, amt=3), str_(R0, FP, F['TH']))                                # th = 9 sy
    tint(a, False)
    if UV_PASS:                                            # the U / V tables change nothing: skip the pass
        tint(a, True)

    # frame: rows 0..oy, the side bars for oy..oy+dh, rows oy+dh..h
    a.w(ldr(R6, FP, F['YP']), ldr(R8, FP, F['UVP']), ldr(R9, FP, F['YCOL']), ldr(R1, FP, F['UVCOL']), ldr(R4, FP, F['S']),
        ldr(R7, FP, F['W']))
    a.w(ldr(R0, FP, F['OY']), mul(R5, R4, R0), str_(R5, FP, F['T0']))                                # end of the top band
    a.w(ldr(R3, FP, F['DH']), dp_r(ADD, R0, R0, R3), mul(R5, R4, R0), str_(R5, FP, F['T1']))         # start of the bottom band
    a.w(ldr(R0, FP, F['H']), mul(R5, R4, R0), str_(R5, FP, F['T2']))                                # N
    a.w(ldr(R0, FP, F['OX']), mov_i(R2, 0))
    a.label('pf_top')
    a.w(ldr(R3, FP, F['T0']), cmp_r(R2, R3))
    a.b(HS, 'pf_mid')
    a.w(mov_i(R3, 0), mov_r(IP, R7))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_top')
    a.label('pf_mid')
    a.w(ldr(R3, FP, F['T1']), cmp_r(R2, R3))
    a.b(HS, 'pf_bot')
    a.w(mov_i(R3, 0), mov_r(IP, R0))
    a.b(AL, 'span', link=True)
    a.w(dp_r(SUB, R3, R7, R0), mov_r(IP, R7))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_mid')
    a.label('pf_bot')
    a.w(ldr(R3, FP, F['T2']), cmp_r(R2, R3))
    a.b(HS, 'pf_frame_done')
    a.w(mov_i(R3, 0), mov_r(IP, R7))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_bot')
    a.label('pf_frame_done')
    a.w(ldr(R0, FP, F['MODE']), cmp_i(R0, FILM))
    a.b(EQ, 'pf_film')

    # White / Black: FAUXJIFILM <film> in the bottom-right corner of the border
    strw_of(a, 'PREFIX')
    a.w(mov_r(R4, R0))
    strw_of(a, s_slot='NAME')
    a.w(dp_r(ADD, R0, R0, R4), sub_i(R0, R0, 2), ldr(R1, FP, F['SX']), mul(R2, R0, R1))                 # r2 = text width
    a.w(ldr(R1, FP, F['W']), ldr(R0, FP, F['OX']), dp_r(SUB, R1, R1, R0), dp_r(SUB, R1, R1, R2))        # x = w - ox - width
    a.w(ldr(R0, FP, F['OY']), ldr(R2, FP, F['TH']), dp_r(SUB, R2, R0, R2), asr_i(R2, R2, 1), ldr(R3, FP, F['H']),
        dp_r(SUB, R3, R3, R0), dp_r(ADD, R2, R2, R3), str_(R2, FP, F['LY']))                           # y = h - oy + (oy - th) / 2
    call_draw(a, 'PREFIX')
    call_draw(a, s_slot='NAME')
    a.b(AL, 'pf_out')

    # 35mm: sprocket holes in the top and bottom film edges
    a.label('pf_film')
    for k, slot, half in ((PITCH, 'P', 0), (HOLE_W, 'HW2', 1), (HOLE_H, 'HH', 0), (HOLE_GAP, 'GAP', 0), (HOLE_R, 'R', 0)):
        a.w(ldr(R5, FP, F['H']), mov_i(R0, k), mul(R0, R5, R0), lsr_i(R0, R0, 10 + half), str_(R0, FP, F[slot]))
    a.w(ldr(R0, FP, F['P']), cmp_i(R0, 0), mov_i(R0, 1, EQ), str_(R0, FP, F['P']))
    a.w(ldr(R0, FP, F['OY']), ldr(R3, FP, F['GAP']), dp_r(SUB, R0, R0, R3), ldr(R3, FP, F['HH']), dp_r(SUB, R0, R0, R3),
        str_(R0, FP, F['TP']))                                                                          # tp = oy - gap - hh
    a.w(ldr(R4, FP, F['W']), lsr_i(R0, R4, 1), str_(R0, FP, F['T0']))                                  # c = w / 2
    a.w(ldr(IP, FP, F['HW2']), dp_r(ADD, R0, R0, IP), ldr(R10, FP, F['P']))
    a.b(AL, 'udiv', link=True)
    a.w(ldr(R10, FP, F['P']), mul(R3, R10, R0), ldr(R0, FP, F['T0']), dp_r(SUB, R0, R0, R3), str_(R0, FP, F['XS']))  # xs = c - (c+hw2)/P*P
    a.lit(R9, HOLE[0] * 0x01010101)
    a.lit(R1, (HOLE[2] << 24) | (HOLE[1] << 16) | (HOLE[2] << 8) | HOLE[1])
    a.w(ldr(R6, FP, F['YP']), ldr(R8, FP, F['UVP']))
    for band in (0, 1):
        n = str(band)
        if band == 0:                                       # tp
            a.w(ldr(R0, FP, F['TP']))
        else:                                               # h - oy + gap
            a.w(ldr(R0, FP, F['H']), ldr(R3, FP, F['OY']), dp_r(SUB, R0, R0, R3), ldr(R3, FP, F['GAP']), dp_r(ADD, R0, R0, R3))
        a.w(str_(R0, FP, F['BSTART']), mov_i(R4, 0))
        a.w(ldr(R0, FP, F['HH']), cmp_i(R0, 0))
        a.b(LE, 'ho_end' + n)
        a.label('ho_row' + n)
        a.w(ldr(R0, FP, F['HH']), sub_i(R0, R0, 1), dp_r(SUB, R0, R0, R4), cmp_r(R0, R4), mov_r(R0, R4, cond=GT))   # d = min(j, hh-1-j)
        a.w(mov_i(R7, 0), ldr(R10, FP, F['R']), cmp_r(R0, R10))
        a.b(GE, 'ho_flat' + n)
        a.w(lsl_i(R0, R0, 5))
        a.b(AL, 'udiv', link=True)
        a.lit(R3, PH['CORNER'])
        a.w(ldrb_r(R7, R3, R0), ldr(R10, FP, F['R']), mul(R7, R10, R7), lsr_i(R7, R7, 8))                  # inset
        a.label('ho_flat' + n)
        a.w(ldr(R2, FP, F['BSTART']), dp_r(ADD, R2, R2, R4), ldr(R0, FP, F['S']), mul(R2, R0, R2))         # row offset
        a.w(ldr(R5, FP, F['XS']))
        a.label('ho_x' + n)
        a.w(ldr(R0, FP, F['HW2']), dp_r(SUB, R3, R5, R0), dp_r(ADD, R3, R3, R7), add_i(R3, R3, 2), bic_i(R3, R3, 3))
        a.w(dp_r(ADD, IP, R5, R0), dp_r(SUB, IP, IP, R7), add_i(IP, IP, 2), bic_i(IP, IP, 3))
        a.w(cmp_i(R3, 0), mov_i(R3, 0, cond=LT))
        a.w(ldr(R0, FP, F['W']), cmp_r(IP, R0), mov_r(IP, R0, cond=GT))
        a.w(cmp_r(IP, R3))
        a.b(LE, 'ho_skip' + n)
        a.b(AL, 'span', link=True)
        a.label('ho_skip' + n)
        a.w(ldr(R0, FP, F['P']), dp_r(ADD, R5, R5, R0), ldr(R0, FP, F['HW2']), dp_r(SUB, R0, R5, R0), ldr(R10, FP, F['W']), cmp_r(R0, R10))
        a.b(LT, 'ho_x' + n)
        a.w(add_i(R4, R4, 1), ldr(R0, FP, F['HH']), cmp_r(R4, R0))
        a.b(LO, 'ho_row' + n)
        a.label('ho_end' + n)

    # the frame number (1 .. 36, counting each 35mm print) as "n" and "nA"
    a.lit(R0, PH['CNT'])
    a.w(ldr(R1, R0, 0), add_i(R1, R1, 1), cmp_i(R1, FRAMES), mov_i(R1, 1, HI), str_(R1, R0, 0))
    a.w(mov_i(R2, 0))
    a.label('fn_tens')
    a.w(cmp_i(R1, 10), cc(sub_i(R1, R1, 10), HS), cc(add_i(R2, R2, 1), HS))
    a.b(HS, 'fn_tens')
    a.w(add_i(R1, R1, ord('0')))
    for buf, tail in (('NUMBUF', b''), ('LABBUF', b'A')):
        a.lit(R3, PH[buf])
        a.w(cmp_i(R2, 0), cc(add_i(R0, R2, ord('0')), NE), cc(strb_post(R0, R3), NE), strb_post(R1, R3))
        for ch in tail:
            a.w(mov_i(R0, ch), strb_post(R0, R3))
        a.w(mov_i(R0, 0), strb_post(R0, R3))
    # sizes of the edge print
    for k, slot in ((EDGE_M, 'M'), (ARROW_SP, 'SPC'), (LABEL_SP, 'BG')):
        uh(a, R0, k)
        a.w(str_(R0, FP, F[slot]))
    uh(a, R0, BAR_UNIT)
    a.w(cmp_i(R0, 2), mov_i(R0, 2, LT), str_(R0, FP, F['UNIT']))
    uh(a, R1, BAR_GAP)
    a.w(dp_r(SUB, R0, R0, R1), cmp_i(R0, 1), mov_i(R0, 1, LT), str_(R0, FP, F['BARW']))
    a.w(ldr(R0, FP, F['TP']))
    a.lit(R1, BAR_H)
    a.w(mul(R2, R0, R1), asr_i(R2, R2, 10), str_(R2, FP, F['BH']))                                     # bh = tp * BAR_H >> 10
    strw_of(a, 'NUMBUF')
    a.w(sub_i(R0, R0, 2), ldr(R1, FP, F['SX']), mul(R2, R0, R1), str_(R2, FP, F['NUMW']))
    # top edge: number, FAUXJIFILM <film> centred, number
    a.w(ldr(R0, FP, F['TP']), ldr(R1, FP, F['TH']), dp_r(SUB, R0, R0, R1), asr_i(R0, R0, 1), str_(R0, FP, F['LY']))   # ty
    a.w(ldr(R1, FP, F['OX']), ldr(R0, FP, F['M']), dp_r(ADD, R1, R1, R0))
    call_draw(a, 'NUMBUF')
    strw_of(a, 'PREFIX')
    a.w(mov_r(R4, R0))
    strw_of(a, s_slot='NAME')
    a.w(dp_r(ADD, R0, R0, R4), sub_i(R0, R0, 2), ldr(R1, FP, F['SX']), mul(R2, R0, R1))
    a.w(ldr(R1, FP, F['W']), dp_r(SUB, R1, R1, R2), asr_i(R1, R1, 1))
    call_draw(a, 'PREFIX')
    call_draw(a, s_slot='NAME')
    a.w(ldr(R1, FP, F['W']), ldr(R0, FP, F['OX']), dp_r(SUB, R1, R1, R0), ldr(R0, FP, F['M']), dp_r(SUB, R1, R1, R0),
        ldr(R0, FP, F['NUMW']), dp_r(SUB, R1, R1, R0))
    call_draw(a, 'NUMBUF')
    # bottom edge: number, arrow, bar code, <n>A in the middle, bar code
    a.w(ldr(R0, FP, F['TP']), ldr(R1, FP, F['BH']), dp_r(SUB, R2, R0, R1), asr_i(R2, R2, 1), ldr(R3, FP, F['H']),
        dp_r(SUB, R3, R3, R0), dp_r(ADD, R2, R2, R3), str_(R2, FP, F['BY']))                            # by = h - tp + (tp - bh) / 2
    a.w(ldr(R0, FP, F['TH']), dp_r(SUB, R1, R1, R0), asr_i(R1, R1, 1), dp_r(ADD, R2, R2, R1), str_(R2, FP, F['LY']))   # ly
    a.w(ldr(R1, FP, F['OX']), ldr(R0, FP, F['M']), dp_r(ADD, R1, R1, R0))
    call_draw(a, 'NUMBUF')
    a.w(ldr(R1, FP, F['OX']), ldr(R0, FP, F['M']), dp_r(ADD, R1, R1, R0), ldr(R0, FP, F['NUMW']), dp_r(ADD, R1, R1, R0),
        ldr(R0, FP, F['SPC']), dp_r(ADD, R1, R1, R0), str_(R1, FP, F['AX']))
    call_draw(a, 'ARROW')
    strw_of(a, 'LABBUF')
    a.w(sub_i(R0, R0, 2), ldr(R1, FP, F['SX']), mul(R2, R0, R1), str_(R2, FP, F['LABW']))
    a.w(ldr(R1, FP, F['W']), dp_r(SUB, R1, R1, R2), asr_i(R1, R1, 1), str_(R1, FP, F['LX']))
    a.w(ldr(R0, FP, F['AX']), ldr(R1, FP, F['SX']), dp_r(ADD, R1, R1, R1, shift=0, amt=2), dp_r(ADD, R0, R0, R1),
        ldr(R1, FP, F['SPC']), dp_r(ADD, R0, R0, R1))                                                   # ax + 5 sx + sp
    a.w(ldr(R1, FP, F['LX']), ldr(R2, FP, F['BG']), dp_r(SUB, R1, R1, R2))
    a.b(AL, 'bars', link=True)
    a.w(ldr(R0, FP, F['LX']), ldr(R1, FP, F['LABW']), dp_r(ADD, R0, R0, R1), ldr(R1, FP, F['BG']), dp_r(ADD, R0, R0, R1))
    a.w(ldr(R1, FP, F['W']), ldr(R2, FP, F['OX']), dp_r(SUB, R1, R1, R2), ldr(R2, FP, F['M']), dp_r(SUB, R1, R1, R2))
    a.b(AL, 'bars', link=True)
    a.w(ldr(R1, FP, F['LX']))
    call_draw(a, 'LABBUF')

    a.label('pf_out')
    a.w(add_i(SP, SP, FRAME_SIZE), pop(0x8FF0))           # pop {r4-r11, pc}

    # ---- span(r2 = row offset, r3 = x0, ip = x1; multiples of 4): Y bytes = r9 word, U/V bytes = r1 word, planes r6 / r8;
    #      uses r10, r3, ip
    a.label('span')
    a.w(dp_r(SUB, IP, IP, R3), movs_lsr(IP, IP, 2), mov_pc_lr(EQ))
    a.w(dp_r(ADD, R10, R6, R2), dp_r(ADD, R10, R10, R3), dp_r(ADD, R3, R3, R2), dp_r(ADD, R3, R3, R8))
    a.label('sp_loop')
    a.w(str_post(R9, R10), str_post(R1, R3), subs_i(IP, IP, 1))
    a.b(NE, 'sp_loop')
    a.w(mov_r(15, LR))

    # ---- udiv(r0 = n < 2^28, r10 = d) -> r0 = n / d; uses r3, r5, ip
    a.label('udiv')
    a.w(mov_i(R5, 0), mov_i(R3, 0), mov_i(IP, 28))
    a.label('ud_loop')
    a.w(lsl_i(R5, R5, 1), tst_i(R0, 1 << 27), dp_i(ORR, R5, R5, 1, cond=NE), lsl_i(R0, R0, 1), lsl_i(R3, R3, 1))
    a.w(cmp_r(R5, R10), dp_r(SUB, R5, R5, R10, cond=HS), dp_i(ORR, R3, R3, 1, cond=HS), subs_i(IP, IP, 1))
    a.b(NE, 'ud_loop')
    a.w(mov_r(R0, R3), mov_r(15, LR))

    # ---- strw(r0 = string) -> r0 = columns (7 a character, 4 a space); uses r1, r2
    a.label('strw')
    a.w(mov_i(R1, 0))
    a.label('sw_loop')
    a.w(ldrb_post(R2, R0), cmp_i(R2, 0))
    a.b(EQ, 'sw_done')
    a.w(cmp_i(R2, 32), cc(add_i(R1, R1, 4), EQ), cc(add_i(R1, R1, 7), NE))
    a.b(AL, 'sw_loop')
    a.label('sw_done')
    a.w(mov_r(R0, R1), mov_r(15, LR))

    # ---- draw(r0 = string, r1 = x, r2 = y) in the text colour, sx x sy blocks a font pixel -> r1 = x after it; keeps r4-r11
    a.label('draw')
    a.w(push(0x47F0), mov_r(R4, R0), mov_r(R5, R1), mov_r(R6, R2))                                     # push {r4-r10, lr}
    a.label('dr_ch')
    a.w(ldrb_post(R7, R4), cmp_i(R7, 0))
    a.b(EQ, 'dr_done')
    a.w(cmp_i(R7, 32))
    a.b(NE, 'dr_find')
    a.w(ldr(R0, FP, F['SX']), dp_r(ADD, R5, R5, R0, shift=0, amt=2))
    a.b(AL, 'dr_ch')
    a.label('dr_find')
    a.lit(R8, PH['ORDER'])
    a.w(mov_i(R9, 0))
    a.label('dr_fl')
    a.w(ldrb_r(R0, R8, R9), cmp_i(R0, 0))
    a.b(EQ, 'dr_adv')                                      # no glyph: a blank character
    a.w(cmp_r(R0, R7), cc(add_i(R9, R9, 1), NE))
    a.b(NE, 'dr_fl')
    a.lit(R8, PH['GLYPHS'])
    a.w(dp_r(ADD, R9, R9, R9, shift=0, amt=3), dp_r(ADD, R8, R8, R9), mov_i(R9, 0))                   # r8 = the glyph, r9 = row
    a.label('dr_row')
    a.w(ldrb_r(R10, R8, R9), mov_i(R7, 0))
    a.label('dr_col')
    a.w(tst_i(R10, 0x10))
    a.b(EQ, 'dr_skip')
    a.w(ldr(R2, FP, F['SX']), mul(R0, R7, R2), dp_r(ADD, R0, R0, R5))
    a.w(ldr(R3, FP, F['SY']), mul(R1, R9, R3), dp_r(ADD, R1, R1, R6))
    a.b(AL, 'blk', link=True)
    a.label('dr_skip')
    a.w(lsl_i(R10, R10, 1), add_i(R7, R7, 1), cmp_i(R7, 5))
    a.b(LT, 'dr_col')
    a.w(add_i(R9, R9, 1), cmp_i(R9, 9))
    a.b(LT, 'dr_row')
    a.label('dr_adv')
    a.w(ldr(R0, FP, F['SX']), mov_i(R1, 7), mul(R2, R0, R1), dp_r(ADD, R5, R5, R2))
    a.b(AL, 'dr_ch')
    a.label('dr_done')
    a.w(mov_r(R1, R5), pop(0x87F0))                       # pop {r4-r10, pc}

    # ---- bars(r0 = x, r1 = end): the bar code from x while a bar fits before the end; keeps r4-r11
    a.label('bars')
    a.w(push(0x40F0), mov_r(R4, R0), mov_r(R5, R1), mov_i(R6, 0), ldr(R7, FP, F['UNIT']))              # push {r4-r7, lr}
    a.label('ba_loop')
    a.w(dp_r(ADD, R0, R4, R7), cmp_r(R0, R5))
    a.b(GT, 'ba_done')
    a.lit(R2, BARS)
    a.w(and_i(R3, R6, 31), rsb_i(R3, R3, 31), lsr_r(R2, R2, R3), ldr(R3, FP, F['BH']), tst_i(R2, 1), cc(lsr_i(R3, R3, 1), EQ))
    a.w(ldr(R1, FP, F['BY']), ldr(R2, FP, F['BH']), dp_r(ADD, R1, R1, R2), dp_r(SUB, R1, R1, R3))     # y = by + bh - hg
    a.w(mov_r(R0, R4), ldr(R2, FP, F['BARW']))
    a.b(AL, 'blk', link=True)
    a.w(dp_r(ADD, R4, R4, R7), add_i(R6, R6, 1))
    a.b(AL, 'ba_loop')
    a.label('ba_done')
    a.w(pop(0x80F0))                                       # pop {r4-r7, pc}

    # ---- blk(r0 = x, r1 = y, r2 = width, r3 = height): a block in the text colour, clipped to the photo; keeps r4-r11
    a.label('blk')
    a.w(push(0x41F0), dp_r(ADD, R2, R0, R2), dp_r(ADD, R3, R1, R3))                                   # push {r4-r8, lr}; ends
    a.w(cmp_i(R0, 0), mov_i(R0, 0, LT), cmp_i(R1, 0), mov_i(R1, 0, LT))
    a.w(ldr(R4, FP, F['W']), cmp_r(R2, R4), mov_r(R2, R4, cond=GT), ldr(R4, FP, F['H']), cmp_r(R3, R4), mov_r(R3, R4, cond=GT))
    a.w(cmp_r(R2, R0))
    a.b(LE, 'bk_out')
    a.w(cmp_r(R3, R1))
    a.b(LE, 'bk_out')
    a.w(ldr(R4, FP, F['S']), mul(R5, R1, R4), ldr(R6, FP, F['YP']), dp_r(ADD, R6, R6, R5), ldr(R7, FP, F['UVP']),
        dp_r(ADD, R7, R7, R5), ldrb_i(R8, FP, F['TCOL']))
    a.label('bk_row')
    a.w(mov_r(IP, R0))
    a.label('bk_px')
    a.w(strb_r(R8, R6, IP), tst_i(IP, 1), cc(ldrb_i(LR, FP, F['TCOL'] + 1), EQ), cc(ldrb_i(LR, FP, F['TCOL'] + 2), NE),
        strb_r(LR, R7, IP), add_i(IP, IP, 1), cmp_r(IP, R2))
    a.b(LT, 'bk_px')
    a.w(dp_r(ADD, R6, R6, R4), dp_r(ADD, R7, R7, R4), add_i(R1, R1, 1), cmp_r(R1, R3))
    a.b(LT, 'bk_row')
    a.label('bk_out')
    a.w(pop(0x81F0))                                       # pop {r4-r8, pc}

    data, at = data_blob()
    code_bytes = a.build()
    tables = CODE_AT + ((len(code_bytes) + 3) & ~3)
    real = {PH[n]: tables + at[n] for n in DATA}
    a.items = [('lit', it[1], real[it[2]]) if it[0] == 'lit' and it[2] in real else it for it in a.items]
    code_bytes = a.build()
    assert CODE_AT + len(code_bytes) <= tables
    blob = code_bytes.ljust(tables - CODE_AT, b'\0') + data
    assert CODE_AT + len(blob) <= CODE_END, hex(CODE_AT + len(blob))
    a.labels.update({n: tables + at[n] for n in DATA})
    return blob, a.labels


def patch(d):
    d = bytearray(d)
    blob, lab = code()
    d[CODE_AT - B:CODE_AT - B + len(blob)] = blob
    for site, stock, new in FILTER_PATCHES + UNLOCK_PATCHES + [(HOOK_SITE, HOOK_STOCK, ui._b(HOOK_SITE, lab['printhook'], link=True))]:
        cur = struct.unpack_from('<I', d, site - B)[0]
        assert cur in (stock, new), (hex(site), hex(cur))
        struct.pack_into('<I', d, site - B, new)
    return bytes(d)


# menu text: the item and its three options (SPID string ids), and the help lines that described the filters
TEXT = {904: 'Print', 1323: 'Print', 906: 'White', 907: 'Black', 908: '35mm', 1317: 'Black', 1336: '35mm',
        1287: 'Film print, white border.', 1288: 'Film print, white border.', 1302: 'Film print, black border.',
        1289: 'Film print on a 35mm film strip.', 1290: 'Film print on a 35mm film strip.', 1291: 'Film print on a 35mm film strip.',
        1292: 'Film print on a 35mm film strip.'}
