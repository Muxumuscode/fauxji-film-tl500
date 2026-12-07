"""PRINT: Sajin Genzo-style prints straight out of the camera, in every mode (build_fauxji.py, plain and --film).

The Smart Filter menu item becomes "Print": Normal / White / Black / 35mm. Every print is aged (lifted blacks, softer highlights,
faded and warmer colour) and framed. White / Black: a thin border, the same all round, painted over the photo's edges (about 3 % a side
is covered; the owner chose this over shrinking, it is faster and keeps the photo sharp). 35mm: the whole photo is shrunk into a 35 mm
film strip (black film edges with sprocket holes along the long sides, like a scan of the negative). None of the
frames has a "top", so they look right whichever way the camera was held. Only the JPEG is printed; a RAW stays as it was. The setting
is the camera's own, so it is kept when the camera is switched off.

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
  * `printfx`, in place, in one buffer. White / Black: the inside of the frame through the print tables a word at a time, then the
    frame. 35mm:
      1. shrink: every output pixel is a bilinear mix of four source pixels (8-bit weights), put through the aged-print tables
         (YLUT for Y, ULUT / VLUT for the U / V bytes) as it is written. The shrunk picture is written from the top-left corner
         forwards; each output pixel only reads source pixels at or after its own position, so nothing is overwritten before it is read;
      2. move the shrunk picture to the middle (rows and words copied from the end backwards, the move is towards higher addresses);
      3. paint the frame around it, and for 35mm the sprocket holes (rounded corners from a 32-step table).
    Sizes: the frame is a share of the height (FRAME); White / Black use it on all four sides, the 35mm picture keeps its shape, so its
    sides come out wider than the film edge on a 4:3 photo. Divisions use a small shift-and-subtract `udiv` (all numerators < 2^28).
Code and tables in the dead factory function CProductionModeSystemFunc 0xC0428EC0-0xC0429E24 (tools/liveness.py: no live caller).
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
CODE_AT, CODE_END = 0xC0428EC0, 0xC0429E24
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

WHITE, BLACK, FILM = 1, 2, 3
# frame colour (Y, U, V) and the top / bottom frame in 1/1024 of the height (84 px on a 2736 px photo; 35mm: 1/8, the film edge)
FRAME = {WHITE: (0xF2, 0x7E, 0x82, 31), BLACK: (0x0E, 0x80, 0x80, 31), FILM: (0x12, 0x7F, 0x81, 128)}
HOLE = (0xE6, 0x7C, 0x86)                                # light through the sprocket holes, a little warm
# 35 mm film, in 1/1024 of the picture height (24 mm): hole pitch 4.75 mm, hole 1.98 x 2.79 mm, 0.7 mm from the picture, corners 0.5 mm
PITCH, HOLE_W, HOLE_H, HOLE_GAP, HOLE_R = 203, 84, 119, 30, 21

# the aged print: Y 0..255 -> lifted blacks, softer highlights; U and V: 82 % chroma, a little less blue and a little more red
BLACK_LIFT, WHITE_TOP, MID_GAMMA = 18, 236, 0.93
CHROMA, U_SHIFT, V_SHIFT = 0.82, -5, 6


def ylut():
    return bytes(min(255, max(0, round(BLACK_LIFT + (WHITE_TOP - BLACK_LIFT) * (y / 255) ** MID_GAMMA))) for y in range(256))


def uvlut(shift):
    return bytes(min(255, max(0, round(128 + (c - 128) * CHROMA + shift))) for c in range(256))


def corner():
    """Inset of a rounded corner, 32 steps of the distance from the hole's edge (0..r), in 1/256 of the radius."""
    return bytes(min(255, round(256 * (1 - math.sqrt(max(0.0, 1 - (1 - (q + 0.5) / 32) ** 2))))) for q in range(32))


def thickness(h, k):
    return ((h * k >> 10) + 2) & ~3


def geometry(w, h, mode):
    """Every size printfx works out, the same integer maths."""
    k = FRAME[mode][3]
    g = {'oy': thickness(h, k)}
    g['dh'] = dh = h - 2 * g['oy']
    if mode != FILM:                                     # White / Black: cropped, the same border all round
        g['ox'] = g['oy']
        g['dw'] = w - 2 * g['ox']
        return g
    g['dw'] = dw = (w * dh // h) & ~7
    g['ox'] = (w - dw) >> 1
    g['stepx'] = ((w - 1) << 16) // dw
    g['stepc'] = (((w >> 1) - 1) << 16) // (dw >> 1)
    g['stepy'] = ((h - 1) << 16) // dh
    if mode == FILM:
        g['P'] = P = dh * PITCH >> 10
        g['hw2'] = hw2 = (dh * HOLE_W >> 10) >> 1
        g['hh'] = hh = dh * HOLE_H >> 10
        g['gap'] = gap = dh * HOLE_GAP >> 10
        g['r'] = dh * HOLE_R >> 10
        c = (w >> 1) + (P >> 1)
        g['xs'] = c - (c + hw2) // P * P
        g['bands'] = (g['oy'] - gap - hh, g['oy'] + dh + gap)
    return g


def model(Y, UV, w, h, mode):
    """Python reference of printfx on bytearrays (same rounding)."""
    yl, ul, vl = ylut(), uvlut(U_SHIFT), uvlut(V_SHIFT)
    g = geometry(w, h, mode)
    dw, dh, ox, oy = g['dw'], g['dh'], g['ox'], g['oy']
    Y0, UV0 = bytes(Y), bytes(UV)

    def bil(src, p0, p1, e, fx, fy):
        a, b, c, d = src[p0], src[p0 + e], src[p1], src[p1 + e]
        t = a + ((b - a) * fx >> 8)
        u = c + ((d - c) * fx >> 8)
        return t + ((u - t) * fy >> 8)
    for yy in range(dh if mode != FILM else 0):          # White / Black: aged where it lies
        row = (oy + yy) * w + ox
        for x in range(dw):
            Y[row + x] = yl[Y0[row + x]]
            UV[row + x] = (ul if x % 2 == 0 else vl)[UV0[row + x]]
    for yy in range(dh if mode == FILM else 0):
        ya = yy * g['stepy']
        r0, fy = (ya >> 16) * w, (ya >> 8) & 255
        dst = (oy + yy) * w + ox
        for x in range(dw):
            X = x * g['stepx']
            i, fx = X >> 16, (X >> 8) & 255
            Y[dst + x] = yl[bil(Y0, r0 + i, r0 + w + i, 1, fx, fy)]
        for p in range(dw >> 1):
            X = p * g['stepc']
            i, fx = (X >> 16) * 2, (X >> 8) & 255
            UV[dst + 2 * p] = ul[bil(UV0, r0 + i, r0 + w + i, 2, fx, fy)]
            UV[dst + 2 * p + 1] = vl[bil(UV0, r0 + i + 1, r0 + w + i + 1, 2, fx, fy)]
    yc, uc, vc, _ = FRAME[mode]

    def span(y, x0, x1, yc, uc, vc):
        for x in range(x0, x1):
            Y[y * w + x] = yc
            UV[y * w + x] = uc if x % 2 == 0 else vc
    for y in range(h):
        if y < oy or y >= oy + dh:
            span(y, 0, w, yc, uc, vc)
        else:
            span(y, 0, ox, yc, uc, vc)
            span(y, w - ox, w, yc, uc, vc)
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
                        span(start + j, x0, x1, *HOLE)
                    xc += g['P']
                    if xc - hw2 >= w:
                        break


# ---- instruction helpers missing from diag_probe
def ldrb_r(rd, rn, rm): return 0xE7D00000 | (rn << 16) | (rd << 12) | rm          # ldrb rd, [rn, rm]
def ldrb_i(rd, rn, off): return 0xE5D00000 | (rn << 16) | (rd << 12) | off         # ldrb rd, [rn, #off]
def strb_post(rd, rn): return 0xE4C00001 | (rn << 16) | (rd << 12)                # strb rd, [rn], #1
def str_x(rd, rn, rm): return 0xE7800000 | (rn << 16) | (rd << 12) | rm            # str rd, [rn, rm]
def str_post(rd, rn): return 0xE4800004 | (rn << 16) | (rd << 12)                  # str rd, [rn], #4
def ldr_x(rd, rn, rm): return 0xE7900000 | (rn << 16) | (rd << 12) | rm            # ldr rd, [rn, rm]
def mul(rd, rm, rs): return 0xE0000090 | (rd << 16) | (rs << 8) | rm               # rd = rm * rs (rd != rm)
def and_i(rd, rn, v): return dp_i(AND, rd, rn, v)
def movs_lsr(rd, rm, n): return dp_r(MOV, rd, 0, rm, s=1, shift=1, amt=n)
def bic_i(rd, rn, v): return dp_i(14, rd, rn, v)
def subs_i(rd, rn, v): return dp_i(SUB, rd, rn, v, s=1)
def add_asr(rd, rn, rm, n): return dp_r(ADD, rd, rn, rm, shift=2, amt=n)
def mov_pc_lr(cond=AL): return (cond << 28) | 0x01A0F00E


# stack frame of printfx
(F_W, F_H, F_DW, F_DH, F_OX, F_OY, F_YP, F_UVP, F_STEPY, F_STEPX, F_STEPC, F_ROW, F_YACC, F_PLANE, F_MODE, F_YCOL, F_UVCOL, F_P,
 F_HW2, F_HH, F_GAP, F_R, F_XS, F_BSTART, F_T0, F_T1, F_T2, F_S) = range(0, 112, 4)          # F_S: bytes a row in the buffer
FRAME_SIZE = 112
PH_YLUT, PH_ULUT, PH_CORNER = 0xFFFF0001, 0xFFFF0002, 0xFFFF0003      # table literals, patched after the first build


def bil(a, c, e, lut):
    """One output byte at lr (top-left source pixel + c): bilinear with ip = fx, r6 = fy, r1 = row length; through table `lut`;
    strb to [r2], #1. Uses r8, r9, r10; lr is back where it was."""
    a.w(ldrb_i(R8, LR, c), ldrb_i(R9, LR, c + e), dp_r(SUB, R9, R9, R8), mul(R9, IP, R9), add_asr(R8, R8, R9, 8))
    a.w(dp_r(ADD, LR, LR, R1))
    a.w(ldrb_i(R10, LR, c), ldrb_i(R9, LR, c + e), dp_r(SUB, R9, R9, R10), mul(R9, IP, R9), add_asr(R10, R10, R9, 8))
    a.w(dp_r(SUB, LR, LR, R1))
    a.w(dp_r(SUB, R10, R10, R8), mul(R10, R6, R10), add_asr(R8, R8, R10, 8))
    a.w(ldrb_r(R8, lut, R8), strb_post(R8, R2))


def scale(a, uv):
    """Shrink one plane (F_PLANE) to dw x dh at its top-left corner, through the print tables."""
    n = 'uv' if uv else 'y'
    a.w(ldr(R0, SP, F_UVP if uv else F_YP), str_(R0, SP, F_PLANE), mov_i(R0, 0), str_(R0, SP, F_ROW), str_(R0, SP, F_YACC))
    a.lit(R7, PH_ULUT if uv else PH_YLUT)
    a.w(add_i(R11, R7, 256), ldr(R5, SP, F_STEPC if uv else F_STEPX))
    a.label('sc_row_' + n)
    a.w(ldr(IP, SP, F_YACC), lsr_i(R6, IP, 8), and_i(R6, R6, 255), lsr_i(IP, IP, 16))                 # r6 = fy, ip = source row
    a.w(ldr(R1, SP, F_S), mul(R0, R1, IP), ldr(R3, SP, F_PLANE), dp_r(ADD, R0, R3, R0))              # r0 = source row 0
    a.w(ldr(IP, SP, F_ROW), mul(R2, R1, IP), dp_r(ADD, R2, R3, R2))                                  # r2 = output row
    a.w(ldr(R3, SP, F_DW), dp_r(ADD, R3, R2, R3), mov_i(R4, 0))                                      # r3 = its end, r4 = x (16.16)
    a.label('sc_px_' + n)
    a.w(lsr_i(IP, R4, 16))
    a.w(dp_r(ADD, LR, R0, IP, shift=0, amt=1 if uv else 0))
    a.w(lsr_i(IP, R4, 8), and_i(IP, IP, 255))
    if uv:
        bil(a, 0, 2, R7)
        bil(a, 1, 2, R11)
    else:
        bil(a, 0, 1, R7)
    a.w(dp_r(ADD, R4, R4, R5), cmp_r(R2, R3))
    a.b(LO, 'sc_px_' + n)
    a.w(ldr(IP, SP, F_YACC), ldr(R0, SP, F_STEPY), dp_r(ADD, IP, IP, R0), str_(IP, SP, F_YACC))
    a.w(ldr(IP, SP, F_ROW), add_i(IP, IP, 1), str_(IP, SP, F_ROW), ldr(R0, SP, F_DH), cmp_r(IP, R0))
    a.b(LO, 'sc_row_' + n)


def tint(a, uv):
    """White / Black: the picture inside the frame (dw x dh at ox, oy) through the print tables where it lies, a word at a time
    (Y: four Y bytes; U/V: U V U V, ox is a multiple of 4 so every word starts on a U)."""
    n = 'uv' if uv else 'y'
    a.w(ldr(R0, SP, F_OY), ldr(R1, SP, F_S), mul(R2, R1, R0), ldr(R3, SP, F_UVP if uv else F_YP), dp_r(ADD, R2, R3, R2))
    a.w(ldr(R0, SP, F_OX), dp_r(ADD, R2, R2, R0), ldr(R4, SP, F_DH))                                  # r2 = first row, r4 = rows
    a.lit(R7, PH_ULUT if uv else PH_YLUT)
    a.w(add_i(R11, R7, 256) if uv else mov_r(R11, R7))                                                # r7 even bytes, r11 odd
    a.label('ti_row_' + n)
    a.w(mov_r(R5, R2), ldr(IP, SP, F_DW))
    a.label('ti_w_' + n)
    a.w(ldr(R0, R5, 0))
    a.w(and_i(R8, R0, 255), ldrb_r(R8, R7, R8))
    a.w(lsr_i(R9, R0, 8), and_i(R9, R9, 255), ldrb_r(R9, R11, R9), dp_r(ORR, R8, R8, R9, shift=0, amt=8))
    a.w(lsr_i(R9, R0, 16), and_i(R9, R9, 255), ldrb_r(R9, R7, R9), dp_r(ORR, R8, R8, R9, shift=0, amt=16))
    a.w(lsr_i(R9, R0, 24), ldrb_r(R9, R11, R9), dp_r(ORR, R8, R8, R9, shift=0, amt=24))
    a.w(str_post(R8, R5), subs_i(IP, IP, 4))
    a.b(NE, 'ti_w_' + n)
    a.w(dp_r(ADD, R2, R2, R1), subs_i(R4, R4, 1))
    a.b(NE, 'ti_row_' + n)


def move(a, plane):
    """Move the shrunk dw x dh block from the top-left corner to (ox, oy), last row and last word first."""
    n = str(plane)
    a.w(ldr(R0, SP, F_OY), ldr(R1, SP, F_S), mul(R2, R1, R0), ldr(R0, SP, F_OX), dp_r(ADD, R2, R2, R0))   # r2 = distance
    a.w(ldr(R4, SP, F_DH), ldr(R7, SP, plane))
    a.label('mv_row_' + n)
    a.w(sub_i(R4, R4, 1), mul(R5, R1, R4), dp_r(ADD, R5, R7, R5), dp_r(ADD, R6, R5, R2))
    a.w(ldr(IP, SP, F_DW), sub_i(IP, IP, 4))
    a.label('mv_w_' + n)
    a.w(ldr_x(R0, R5, IP), str_x(R0, R6, IP), subs_i(IP, IP, 4))
    a.b(HS, 'mv_w_' + n)
    a.w(cmp_i(R4, 0))
    a.b(NE, 'mv_row_' + n)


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
    a.w(push(0x4FF0), sub_i(SP, SP, FRAME_SIZE))           # push {r4-r11, lr}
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
    a.w(dp_r(ORR, R11, R7, R9), tst_i(R11, 3))
    a.b(NE, 'pf_out')                                      # rows and the window's x on word boundaries
    a.w(dp_r(ADD, R11, R9, R4), cmp_r(R11, R7))
    a.b(HI, 'pf_out')                                      # x + width inside the row
    a.w(dp_r(ADD, R11, R10, R5), cmp_r(R11, R8))
    a.b(HI, 'pf_out')                                      # y + height inside the buffer
    a.w(mul(R11, R10, R7), dp_r(ADD, R11, R11, R9))                                                    # window start: y * row + x
    a.w(mul(R2, R7, R8), dp_r(ADD, R2, R6, R2), dp_r(ADD, R2, R2, R11), dp_r(ADD, R6, R6, R11))       # U/V and Y of the window
    a.w(str_(R4, SP, F_W), str_(R5, SP, F_H), str_(R6, SP, F_YP), str_(R2, SP, F_UVP), str_(R7, SP, F_S))
    a.w(str_(R1, SP, F_MODE))
    for mode, (yc, uc, vc, k) in FRAME.items():
        a.w(cmp_i(R1, mode))
        a.b(NE, 'pf_m%d' % (mode + 1))
        a.lit(R9, yc * 0x01010101)
        a.lit(R2, (vc << 24) | (uc << 16) | (vc << 8) | uc)
        a.w(mov_i(R3, k))
        a.b(AL, 'pf_geo')
        a.label('pf_m%d' % (mode + 1))
    a.b(AL, 'pf_out')
    a.label('pf_geo')
    a.w(str_(R9, SP, F_YCOL), str_(R2, SP, F_UVCOL))
    a.w(mul(R0, R5, R3), lsr_i(R0, R0, 10), add_i(R0, R0, 2), bic_i(R0, R0, 3), str_(R0, SP, F_OY))      # oy = frame
    a.w(dp_r(SUB, R1, R5, R0, shift=0, amt=1), str_(R1, SP, F_DH))                                    # dh = h - 2 oy
    # White / Black crop: the same border all round painted over the photo's edges, the inside aged where it lies (no resampling)
    a.w(ldr(R2, SP, F_MODE), cmp_i(R2, FILM))
    a.b(EQ, 'pf_shrink')
    a.w(str_(R0, SP, F_OX), dp_r(SUB, R2, R4, R0, shift=0, amt=1), str_(R2, SP, F_DW))               # ox = oy, dw = w - 2 ox
    tint(a, False)
    tint(a, True)
    a.b(AL, 'pf_frame')
    # 35mm: shrink the whole photo into the film frame
    a.label('pf_shrink')
    a.w(mul(R0, R4, R1), mov_r(R10, R5))
    a.b(AL, 'udiv', link=True)
    a.w(bic_i(R0, R0, 7), str_(R0, SP, F_DW))                                                         # dw = (w dh / h) & ~7
    a.w(dp_r(SUB, R2, R4, R0), lsr_i(R2, R2, 1), str_(R2, SP, F_OX))
    a.w(mov_r(R10, R0), sub_i(R0, R4, 1), lsl_i(R0, R0, 16))
    a.b(AL, 'udiv', link=True)
    a.w(str_(R0, SP, F_STEPX))                                                                        # ((w-1) << 16) / dw
    a.w(ldr(R10, SP, F_DW), lsr_i(R10, R10, 1), lsr_i(R0, R4, 1), sub_i(R0, R0, 1), lsl_i(R0, R0, 16))
    a.b(AL, 'udiv', link=True)
    a.w(str_(R0, SP, F_STEPC))                                                                        # U/V pairs
    a.w(ldr(R10, SP, F_DH), sub_i(R0, R5, 1), lsl_i(R0, R0, 16))
    a.b(AL, 'udiv', link=True)
    a.w(str_(R0, SP, F_STEPY))
    scale(a, False)
    scale(a, True)
    move(a, F_YP)
    move(a, F_UVP)

    # frame: rows 0..oy, the side bars for oy..oy+dh, rows oy+dh..h
    a.label('pf_frame')
    a.w(ldr(R6, SP, F_YP), ldr(R8, SP, F_UVP), ldr(R9, SP, F_YCOL), ldr(R1, SP, F_UVCOL), ldr(R4, SP, F_S), ldr(R7, SP, F_W))
    a.w(ldr(R0, SP, F_OY), mul(R5, R4, R0), str_(R5, SP, F_T0))                                       # end of the top band
    a.w(ldr(R3, SP, F_DH), dp_r(ADD, R0, R0, R3), mul(R5, R4, R0), str_(R5, SP, F_T1))                 # start of the bottom band
    a.w(ldr(R0, SP, F_H), mul(R5, R4, R0), str_(R5, SP, F_T2))                                        # N
    a.w(ldr(R0, SP, F_OX), mov_i(R2, 0))
    a.label('pf_top')
    a.w(ldr(R3, SP, F_T0), cmp_r(R2, R3))
    a.b(HS, 'pf_mid')
    a.w(mov_i(R3, 0), mov_r(IP, R7))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_top')
    a.label('pf_mid')
    a.w(ldr(R3, SP, F_T1), cmp_r(R2, R3))
    a.b(HS, 'pf_bot')
    a.w(mov_i(R3, 0), mov_r(IP, R0))
    a.b(AL, 'span', link=True)
    a.w(dp_r(SUB, R3, R7, R0), mov_r(IP, R7))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_mid')
    a.label('pf_bot')
    a.w(ldr(R3, SP, F_T2), cmp_r(R2, R3))
    a.b(HS, 'pf_holes')
    a.w(mov_i(R3, 0), mov_r(IP, R7))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_bot')

    # 35mm: sprocket holes in the top and bottom film edges
    a.label('pf_holes')
    a.w(ldr(R0, SP, F_MODE), cmp_i(R0, FILM))
    a.b(NE, 'pf_out')
    a.w(ldr(R5, SP, F_DH))
    for k, slot, half in ((PITCH, F_P, 0), (HOLE_W, F_HW2, 1), (HOLE_H, F_HH, 0), (HOLE_GAP, F_GAP, 0), (HOLE_R, F_R, 0)):
        a.w(mov_i(R0, k), mul(R0, R5, R0), lsr_i(R0, R0, 10 + half), str_(R0, SP, slot))
    a.w(ldr(R4, SP, F_W), lsr_i(R0, R4, 1), ldr(R10, SP, F_P), dp_r(ADD, R0, R0, R10, shift=1, amt=1), str_(R0, SP, F_T0))  # c
    a.w(ldr(IP, SP, F_HW2), dp_r(ADD, R0, R0, IP))
    a.b(AL, 'udiv', link=True)
    a.w(ldr(R10, SP, F_P), mul(R3, R10, R0), ldr(R0, SP, F_T0), dp_r(SUB, R0, R0, R3), str_(R0, SP, F_XS))   # xs = c - (c+hw2)/P*P
    a.lit(R9, HOLE[0] * 0x01010101)
    a.lit(R1, (HOLE[2] << 24) | (HOLE[1] << 16) | (HOLE[2] << 8) | HOLE[1])
    for band in (0, 1):
        n = str(band)
        if band == 0:                                       # oy - gap - hh
            a.w(ldr(R0, SP, F_OY), ldr(R3, SP, F_GAP), dp_r(SUB, R0, R0, R3), ldr(R3, SP, F_HH), dp_r(SUB, R0, R0, R3))
        else:                                               # oy + dh + gap
            a.w(ldr(R0, SP, F_OY), ldr(R3, SP, F_DH), dp_r(ADD, R0, R0, R3), ldr(R3, SP, F_GAP), dp_r(ADD, R0, R0, R3))
        a.w(str_(R0, SP, F_BSTART), mov_i(R4, 0))
        a.label('ho_row' + n)
        a.w(ldr(R0, SP, F_HH), sub_i(R0, R0, 1), dp_r(SUB, R0, R0, R4), cmp_r(R0, R4), mov_r(R0, R4, cond=GT))   # d = min(j, hh-1-j)
        a.w(mov_i(R7, 0), ldr(R10, SP, F_R), cmp_r(R0, R10))
        a.b(GE, 'ho_flat' + n)
        a.w(lsl_i(R0, R0, 5))
        a.b(AL, 'udiv', link=True)
        a.lit(R3, PH_CORNER)
        a.w(ldrb_r(R7, R3, R0), ldr(R10, SP, F_R), mul(R7, R10, R7), lsr_i(R7, R7, 8))                  # inset
        a.label('ho_flat' + n)
        a.w(ldr(R2, SP, F_BSTART), dp_r(ADD, R2, R2, R4), ldr(R0, SP, F_S), mul(R2, R0, R2))             # row offset
        a.w(ldr(R5, SP, F_XS))
        a.label('ho_x' + n)
        a.w(ldr(R0, SP, F_HW2), dp_r(SUB, R3, R5, R0), dp_r(ADD, R3, R3, R7), add_i(R3, R3, 2), bic_i(R3, R3, 3))
        a.w(dp_r(ADD, IP, R5, R0), dp_r(SUB, IP, IP, R7), add_i(IP, IP, 2), bic_i(IP, IP, 3))
        a.w(cmp_i(R3, 0), mov_i(R3, 0, cond=LT))
        a.w(ldr(R0, SP, F_W), cmp_r(IP, R0), mov_r(IP, R0, cond=GT))
        a.w(cmp_r(IP, R3))
        a.b(LE, 'ho_skip' + n)
        a.b(AL, 'span', link=True)
        a.label('ho_skip' + n)
        a.w(ldr(R0, SP, F_P), dp_r(ADD, R5, R5, R0), ldr(R0, SP, F_HW2), dp_r(SUB, R0, R5, R0), ldr(R10, SP, F_W), cmp_r(R0, R10))
        a.b(LT, 'ho_x' + n)
        a.w(add_i(R4, R4, 1), ldr(R0, SP, F_HH), cmp_r(R4, R0))
        a.b(LO, 'ho_row' + n)
    a.label('pf_out')
    a.w(add_i(SP, SP, FRAME_SIZE), pop(0x8FF0))           # pop {r4-r11, pc}

    # ---- span(r2 = row offset, r3 = x0, ip = x1; multiples of 4): Y bytes = r9 word, U/V bytes = r1 word, planes r6 / r8;
    #      uses r10, r11, ip
    a.label('span')
    a.w(dp_r(ADD, R10, R6, R2), dp_r(ADD, R10, R10, R3), dp_r(ADD, R11, R8, R2), dp_r(ADD, R11, R11, R3))
    a.w(dp_r(SUB, IP, IP, R3), movs_lsr(IP, IP, 2), mov_pc_lr(EQ))
    a.label('sp_loop')
    a.w(str_post(R9, R10), str_post(R1, R11), subs_i(IP, IP, 1))
    a.b(NE, 'sp_loop')
    a.w(mov_r(15, LR))

    # ---- udiv(r0 = n < 2^28, r10 = d) -> r0 = n / d, r11 = remainder; uses r3, ip
    a.label('udiv')
    a.w(mov_i(R11, 0), mov_i(R3, 0), mov_i(IP, 28))
    a.label('ud_loop')
    a.w(lsl_i(R11, R11, 1), tst_i(R0, 1 << 27), dp_i(ORR, R11, R11, 1, cond=NE), lsl_i(R0, R0, 1), lsl_i(R3, R3, 1))
    a.w(cmp_r(R11, R10), dp_r(SUB, R11, R11, R10, cond=HS), dp_i(ORR, R3, R3, 1, cond=HS), subs_i(IP, IP, 1))
    a.b(NE, 'ud_loop')
    a.w(mov_r(R0, R3), mov_r(15, LR))

    code_bytes = a.build()
    tables = CODE_AT + ((len(code_bytes) + 3) & ~3)
    real = {PH_YLUT: tables, PH_ULUT: tables + 256, PH_CORNER: tables + 768}
    a.items = [('lit', it[1], real[it[2]]) if it[0] == 'lit' and it[2] in real else it for it in a.items]
    code_bytes = a.build()
    assert CODE_AT + len(code_bytes) <= tables
    blob = code_bytes.ljust(tables - CODE_AT, b'\0') + ylut() + uvlut(U_SHIFT) + uvlut(V_SHIFT) + corner()
    assert CODE_AT + len(blob) <= CODE_END, hex(CODE_AT + len(blob))
    return blob, a.labels


def patch(d):
    d = bytearray(d)
    blob, lab = code()
    d[CODE_AT - B:CODE_AT - B + len(blob)] = blob
    for site, stock, new in FILTER_PATCHES + [(HOOK_SITE, HOOK_STOCK, ui._b(HOOK_SITE, lab['printhook'], link=True))]:
        cur = struct.unpack_from('<I', d, site - B)[0]
        assert cur in (stock, new), (hex(site), hex(cur))
        struct.pack_into('<I', d, site - B, new)
    return bytes(d)


# menu text: the item and its three options (SPID string ids), and the help lines that described the filters
TEXT = {904: 'Print', 1323: 'Print', 906: 'White', 907: 'Black', 908: '35mm', 1317: 'Black', 1336: '35mm',
        1287: 'Aged print, white border.', 1288: 'Aged print, white border.', 1302: 'Aged print, black border.',
        1289: 'Aged print on a 35mm film strip.', 1290: 'Aged print on a 35mm film strip.', 1291: 'Aged print on a 35mm film strip.',
        1292: 'Aged print on a 35mm film strip.'}
