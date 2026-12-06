"""PRINT: Sajin Genzo-style prints straight out of the camera, in every mode (build_fauxji.py, plain and --film).

The Smart Filter menu item becomes "Print": Normal / White / Black / Instant. Every print is aged (lifted blacks, softer highlights,
faded and warmer colour) and framed: a thin white or black border, or an instant-photo frame with a thick bottom edge. Only the JPEG
is printed; a RAW stays as it was. The setting is the camera's own, so it is kept when the camera is switched off.

How (static research, stock 008264):
  * Smart Filter is UI setting 0x45, its value in the UI cache at 0xC0D7F300 + 0x50 (0 Normal, 1..3 the three filters). The filter
    reaches the image through 0xC04DB268, which turns the value into CapInfo 0x35 (1 normal, 2 miniature, 4, 3) and switches the
    live-view miniature mode (0xC0470C1C); 0xC04DBEC0 changes a display mode for value 1. Both are pinned to "normal" here, so the
    filters never run, and the places that let a filter switch other things off are made to read 0: the Photo-Style apply
    0xC04D1538 skipped the film look whenever a filter was set, 0xC04CDBDC and 0xC04D2820 cleared two other settings.
  * The finished photo before JPEG encoding is where the date stamp is drawn: the capture code 0xC03C5B70 calls the imprint with
    image = capture info + 0xA8 (tools/film_stamp.py). That image record holds width [+0], height [+4], the Y plane [+0x18] and the
    format [+0x28] (2 = Y plane then a full-size interleaved U/V plane, as the stamp's blitter writes it). `printhook` replaces the
    `ldr lr, [r8, #0x1c8]` just before the stamp check (0xC03C5C4C), so the print is made first and the date goes on top of it.
  * `printfx` runs two table passes (Y through YLUT; U and V bytes through ULUT / VLUT, a word at a time) and then paints the frame.
Code and tables in the dead factory function CProductionModeSystemFunc 0xC0428EC0-0xC0429E24 (tools/liveness.py: no live caller).
Tests: python tools/test_print.py (runs this machine code on a small image against the Python model below).
"""
import struct

import fauxji_ui as ui
from diag_probe import (Asm, R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, IP, LR, AL, EQ, NE, HS, LO, MOV, ORR, AND, SUB, ADD,
                        mov_i, mov_r, add_i, sub_i, cmp_i, cmp_r, tst_i, ldr, str_, push, pop, dp_i, dp_r, lsr_i)

B = ui.B
R11 = 11
HI = 0x8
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

WHITE, BLACK, INSTANT = 1, 2, 3
# frame colours (Y byte x4, U/V word: byte 0 U, byte 1 V) and thickness (1/1024 of the height; sides and top, bottom)
FRAME = {WHITE: (0xF2, 0x7E, 0x82, 31, 31), BLACK: (0x0E, 0x80, 0x80, 31, 31), INSTANT: (0xF0, 0x7E, 0x82, 41, 164)}

# the aged print: Y 0..255 -> lifted blacks, softer highlights; U and V: 82 % chroma, a little less blue and a little more red
BLACK_LIFT, WHITE_TOP, MID_GAMMA = 18, 236, 0.93
CHROMA, U_SHIFT, V_SHIFT = 0.82, -5, 6


def ylut():
    return bytes(min(255, max(0, round(BLACK_LIFT + (WHITE_TOP - BLACK_LIFT) * (y / 255) ** MID_GAMMA))) for y in range(256))


def uvlut(shift):
    return bytes(min(255, max(0, round(128 + (c - 128) * CHROMA + shift))) for c in range(256))


def thickness(h, k):
    return ((h * k >> 10) + 2) & ~3


def model(Y, UV, w, h, mode):
    """Python reference of printfx on bytearrays (same rounding)."""
    yl, ul, vl = ylut(), uvlut(U_SHIFT), uvlut(V_SHIFT)
    Y[:] = bytes(yl[v] for v in Y)
    UV[:] = bytes((ul if i % 2 == 0 else vl)[v] for i, v in enumerate(UV))
    yc, uc, vc, ks, kb = FRAME[mode]
    t, b = thickness(h, ks), thickness(h, kb)

    def span(y, x0, x1):
        for x in range(x0, x1):
            Y[y * w + x] = yc
            UV[y * w + x] = uc if x % 2 == 0 else vc
    for y in range(h):
        if y < t or y >= h - b:
            span(y, 0, w)
        else:
            span(y, 0, t)
            span(y, w - t, w)


# ---- instruction helpers missing from diag_probe
def ldrb_r(rd, rn, rm): return 0xE7D00000 | (rn << 16) | (rd << 12) | rm          # ldrb rd, [rn, rm]
def str_post(rd, rn): return 0xE4800004 | (rn << 16) | (rd << 12)                  # str rd, [rn], #4
def ldr_c(rd, rn, off, cond): return (cond << 28) | 0x05900000 | (rn << 16) | (rd << 12) | off
def mul(rd, rm, rs): return 0xE0000090 | (rd << 16) | (rs << 8) | rm
def and_i(rd, rn, v): return dp_i(AND, rd, rn, v)
def orr_lsl(rd, rn, rm, n): return dp_r(ORR, rd, rn, rm, shift=0, amt=n)
def movs_lsr(rd, rm, n): return dp_r(MOV, rd, 0, rm, s=1, shift=1, amt=n)
def bic_i(rd, rn, v): return dp_i(14, rd, rn, v)
def subs_i(rd, rn, v): return dp_i(SUB, rd, rn, v, s=1)
def mov_pc_lr(cond=AL): return (cond << 28) | 0x01A0F00E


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

    # ---- printfx(r0 = image record, r1 = 1 white / 2 black / 3 instant)
    a.label('printfx')
    a.w(push(0x4FF0), sub_i(13, 13, 8))                    # push {r4-r11, lr}; two words of stack
    a.w(ldr(R2, R0, 0x28), cmp_i(R2, 2))
    a.b(NE, 'pf_out')                                      # not the Y + UV layout: leave the photo alone
    a.w(ldr(R4, R0, 0), ldr(R5, R0, 4), ldr(R6, R0, 0x18), mov_r(R0, R1))
    a.w(cmp_i(R4, 64))
    a.b(LO, 'pf_out')
    a.w(cmp_i(R5, 64))
    a.b(LO, 'pf_out')
    a.w(tst_i(R4, 3))
    a.b(NE, 'pf_out')                                      # width must be whole words
    a.w(mul(R7, R4, R5), dp_r(ADD, R8, R6, R7))           # r7 = N = w*h, r8 = U/V plane
    # Y through YLUT, a word at a time
    a.lit(R9, 0xFFFF0001)                                  # placeholder, patched below: YLUT
    ylit = len(a.items) - 1
    a.w(mov_r(R10, R6), dp_r(ADD, R11, R6, R7))
    a.label('pf_y')
    word_lut(a, R9, R9)
    a.w(cmp_r(R10, R11))
    a.b(LO, 'pf_y')
    # U / V bytes (U V U V ...) through ULUT / VLUT
    a.lit(R9, 0xFFFF0002)                                  # placeholder: ULUT (VLUT = ULUT + 256)
    ulit = len(a.items) - 1
    a.w(add_i(R1, R9, 256), mov_r(R10, R8), dp_r(ADD, R11, R8, R7))
    a.label('pf_uv')
    word_lut(a, R9, R1)
    a.w(cmp_r(R10, R11))
    a.b(LO, 'pf_uv')
    # frame: colours and thickness by mode
    for mode, (yc, uc, vc, ks, kb) in FRAME.items():
        a.w(cmp_i(R0, mode))
        a.b(NE, 'pf_m%d' % (mode + 1))
        a.lit(R9, yc * 0x01010101)
        a.lit(R1, (vc << 24) | (uc << 16) | (vc << 8) | uc)
        a.w(mov_i(R2, ks), mul(R3, R5, R2), lsr_i(R3, R3, 10), add_i(R3, R3, 2), bic_i(R3, R3, 3))   # t
        a.w(mov_i(R2, kb), mul(R10, R5, R2), lsr_i(R10, R10, 10), add_i(R10, R10, 2), bic_i(R10, R10, 3))   # b
        a.b(AL, 'pf_frame')
        a.label('pf_m%d' % (mode + 1))
    a.b(AL, 'pf_out')
    a.label('pf_frame')
    a.w(mov_r(R0, R3))                                     # r0 = t
    a.w(mul(R2, R3, R4), str_(R2, 13, 0))                  # [sp] = t*w (end of the top band)
    a.w(dp_r(SUB, R10, R5, R10), mul(R2, R10, R4), str_(R2, 13, 4))   # [sp+4] = (h-b)*w (start of the bottom band)
    a.w(mov_r(R5, R7))                                     # r5 = N
    a.w(mov_i(R2, 0))
    a.label('pf_top')                                      # whole rows: 0 .. t
    a.w(ldr(R3, 13, 0), cmp_r(R2, R3))
    a.b(HS, 'pf_mid')
    a.w(mov_i(R3, 0), mov_r(IP, R4))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_top')
    a.label('pf_mid')                                      # rows t .. h-b: the two side bars
    a.w(ldr(R3, 13, 4), cmp_r(R2, R3))
    a.b(HS, 'pf_bot')
    a.w(mov_i(R3, 0), mov_r(IP, R0))
    a.b(AL, 'span', link=True)
    a.w(dp_r(SUB, R3, R4, R0), mov_r(IP, R4))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_mid')
    a.label('pf_bot')                                      # whole rows: h-b .. h
    a.w(cmp_r(R2, R5))
    a.b(HS, 'pf_out')
    a.w(mov_i(R3, 0), mov_r(IP, R4))
    a.b(AL, 'span', link=True)
    a.w(dp_r(ADD, R2, R2, R4))
    a.b(AL, 'pf_bot')
    a.label('pf_out')
    a.w(add_i(13, 13, 8), pop(0x8FF0))                     # pop {r4-r11, pc}

    # ---- span(r2 = row offset, r3 = x0, ip = x1): Y bytes = r9 word, U/V bytes = r1 word; uses r10, r11, ip
    a.label('span')
    a.w(dp_r(ADD, R10, R6, R2), dp_r(ADD, R10, R10, R3), dp_r(ADD, R11, R8, R2), dp_r(ADD, R11, R11, R3))
    a.w(dp_r(SUB, IP, IP, R3), movs_lsr(IP, IP, 2), mov_pc_lr(EQ))
    a.label('sp_loop')
    a.w(str_post(R9, R10), str_post(R1, R11), subs_i(IP, IP, 1))
    a.b(NE, 'sp_loop')
    a.w(mov_r(15, LR))

    code_bytes = a.build()
    tables = CODE_AT + ((len(code_bytes) + 3) & ~3)
    # the two table literals (distinct placeholders, so the pool keeps its size)
    a.items[ylit] = ('lit', R9, tables)
    a.items[ulit] = ('lit', R9, tables + 256)
    code_bytes = a.build()
    assert CODE_AT + len(code_bytes) <= tables
    blob = code_bytes.ljust(tables - CODE_AT, b'\0') + ylut() + uvlut(U_SHIFT) + uvlut(V_SHIFT)
    assert CODE_AT + len(blob) <= CODE_END, hex(CODE_AT + len(blob))
    return blob, a.labels


def word_lut(a, t_even, t_odd):
    """r2 = [r10]; each byte through its table (bytes 0 and 2 via t_even, 1 and 3 via t_odd); [r10], #4 = result. Uses r2, r3, ip."""
    a.w(ldr(R2, R10, 0))
    a.w(and_i(R3, R2, 0xFF), ldrb_r(R3, t_even, R3))
    a.w(lsr_i(IP, R2, 8), and_i(IP, IP, 0xFF), ldrb_r(IP, t_odd, IP), orr_lsl(R3, R3, IP, 8))
    a.w(lsr_i(IP, R2, 16), and_i(IP, IP, 0xFF), ldrb_r(IP, t_even, IP), orr_lsl(R3, R3, IP, 16))
    a.w(lsr_i(IP, R2, 24), ldrb_r(IP, t_odd, IP), orr_lsl(R3, R3, IP, 24))
    a.w(str_post(R3, R10))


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
TEXT = {904: 'Print', 1323: 'Print', 906: 'White', 907: 'Black', 908: 'Instant', 1317: 'Black', 1336: 'Instant',
        1287: 'Aged print, white border.', 1288: 'Aged print, white border.', 1302: 'Aged print, black border.',
        1289: 'Aged instant print.', 1290: 'Aged instant print.', 1291: 'Aged instant print.', 1292: 'Aged instant print.'}
