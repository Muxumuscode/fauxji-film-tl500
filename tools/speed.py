"""Small speed-ups in Samsung's own code (build_fauxji.py, every build).

Logger 0xC014B968 (262 callers, e.g. "[MMPhoto] Write MAIN Image"): before it even tests the log mask (0xC08ABBD8, 0x04FFFFFF by default)
it fills two 256-byte stack buffers from constant strings (0xC073EC6C, 0xC073ED6C) a byte at a time, 2 x 128 loops of two ldrb / two
strb. Both buffers are then either unused (mask test fails) or overwritten by vsnprintf 0xC066DEF0 (sp + 0x100) and snprintf 0xC066D83C
(sp), which always write their own terminator, and only the formatted text goes to the RAM log 0xC014B6F4. So the copy is skipped: the
first instruction of the copy jumps to the mask test. Nothing after it reads r0-r3 / ip from the copy (r2, r3 and r0, r1 are set again
before each call). About 1 500 instructions saved on every log line; the log itself is unchanged.
"""
import struct

import fauxji_ui as ui

B = ui.B
LOG_COPY, LOG_COPY_STOCK, LOG_MASK_TEST = 0xC014B984, 0xE59F3E7C, 0xC014B9D8   # `ldr r3, =0xC073EC6C` -> `b` the mask test

PATCHES = [(LOG_COPY, LOG_COPY_STOCK, ui._b(LOG_COPY, LOG_MASK_TEST))]


def patch(d):
    d = bytearray(d)
    for site, stock, new in PATCHES:
        cur = struct.unpack_from('<I', d, site - B)[0]
        assert cur in (stock, new), (hex(site), hex(cur))
        struct.pack_into('<I', d, site - B, new)
    return bytes(d)
