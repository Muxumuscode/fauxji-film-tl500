"""Runs the PRINT machine code (tools/print_fx.py) on small images in a tiny ARM interpreter and compares with print_fx.model.

    python tools/test_print.py

Checks, for each print (white, black, 35mm) and for Normal: every Y and U/V byte against the model, nothing written outside the two
planes, callee-saved registers and the stack restored, and the hook's own contract (r0-r3, ip as the capture code expects; lr = the
capture flags word)."""
import os, sys, struct, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capstone as cs
from capstone.arm import *
import print_fx as P

M = 0xFFFFFFFF
REG = {ARM_REG_SP: 13, ARM_REG_LR: 14, ARM_REG_PC: 15, ARM_REG_IP: 12, ARM_REG_FP: 11, ARM_REG_SL: 10, ARM_REG_SB: 9}


class CPU:
    def __init__(self):
        self.mem = bytearray(0)
        self.base = 0
        self.r = [0] * 16
        self.N = self.Z = self.C = self.V = 0
        self.md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_ARM)
        self.md.detail = True
        self.cache = {}
        self.writes = []

    def map(self, base, size):
        """The main region (self.mem / self.base); extra regions with add()."""
        self.base, self.mem = base, bytearray(size)
        self.regions = [(base, self.mem)]

    def add(self, base, size):
        buf = bytearray(size)
        self.regions.append((base, buf))
        return buf

    def _at(self, a):
        for b, buf in self.regions:
            if b <= a < b + len(buf):
                return buf, a - b
        raise Exception('unmapped %x' % a)

    def rd8(self, a):
        buf, o = self._at(a)
        return buf[o]

    def rd32(self, a):
        buf, o = self._at(a)
        return struct.unpack_from('<I', buf, o)[0]

    def wr8(self, a, v):
        buf, o = self._at(a)
        buf[o] = v & 0xFF
        self.writes.append(a)

    def wr32(self, a, v):
        buf, o = self._at(a)
        struct.pack_into('<I', buf, o, v & M)
        self.writes.append(a)

    def ri(self, reg): return REG.get(reg, reg - ARM_REG_R0)

    def val(self, op, pc):
        if op.type == ARM_OP_IMM:
            return op.imm & M
        v = pc + 8 if self.ri(op.reg) == 15 else self.r[self.ri(op.reg)]
        if op.shift.type == ARM_SFT_LSL: v = (v << op.shift.value) & M
        elif op.shift.type == ARM_SFT_LSR: v = v >> op.shift.value
        elif op.shift.type == ARM_SFT_ASR: v = ((v - (1 << 32) if v >> 31 else v) >> op.shift.value) & M
        elif op.shift.type: raise Exception('shift %d' % op.shift.type)
        return v

    def cond(self, c):
        N, Z, C, V = self.N, self.Z, self.C, self.V
        return {ARM_CC_EQ: Z, ARM_CC_NE: not Z, ARM_CC_HS: C, ARM_CC_LO: not C, ARM_CC_HI: C and not Z, ARM_CC_LS: (not C) or Z,
                ARM_CC_GE: N == V, ARM_CC_LT: N != V, ARM_CC_GT: (not Z) and N == V, ARM_CC_LE: Z or N != V, ARM_CC_AL: 1, ARM_CC_INVALID: 1}[c]

    def flags_sub(self, a, b):
        res = (a - b) & M
        self.N, self.Z, self.C, self.V = res >> 31, res == 0, a >= b, (((a ^ b) & (a ^ res)) >> 31) & 1
        return res

    def run(self, entry, ret, limit=20_000_000):
        self.r[15] = entry
        n = 0
        while self.r[15] != ret:
            n += 1
            assert n < limit, 'runaway at %x' % self.r[15]
            pc = self.r[15]
            if pc not in self.cache:
                self.cache[pc] = next(self.md.disasm(struct.pack('<I', self.rd32(pc)), pc))
            i = self.cache[pc]
            ops = i.operands
            self.r[15] = pc + 4
            if not self.cond(i.cc):
                continue
            m = i.id
            if m == ARM_INS_PUSH or (m == ARM_INS_STMDB and 'sp!' in i.op_str):
                regs = [self.ri(o.reg) for o in ops if not (m == ARM_INS_STMDB and o is ops[0])]
                for rg in sorted(regs, reverse=True):
                    self.r[13] -= 4
                    self.wr32(self.r[13], self.r[rg])
            elif m == ARM_INS_POP:
                for rg in sorted(self.ri(o.reg) for o in ops):
                    self.r[rg] = self.rd32(self.r[13]); self.r[13] += 4
            elif m in (ARM_INS_LDM, ARM_INS_STM):
                base = self.ri(ops[0].reg)
                a = self.r[base]
                for o in ops[1:]:
                    if m == ARM_INS_LDM:
                        self.r[self.ri(o.reg)] = self.rd32(a)
                    else:
                        self.wr32(a, self.r[self.ri(o.reg)])
                    a += 4
                if '!' in i.op_str:
                    self.r[base] = a & M
            elif m in (ARM_INS_MOV, ARM_INS_LSR, ARM_INS_LSL, ARM_INS_ASR):
                if m == ARM_INS_MOV:
                    v = self.val(ops[1], pc)
                elif len(ops) == 3:
                    x = self.r[self.ri(ops[1].reg)]
                    n = ops[2].imm if ops[2].type == ARM_OP_IMM else self.r[self.ri(ops[2].reg)] & 0xFF
                    if m == ARM_INS_LSR:
                        v = x >> n if n < 32 else 0
                    elif m == ARM_INS_ASR:
                        v = ((x - (1 << 32) if x >> 31 else x) >> n) & M
                    else:
                        v = (x << n) & M
                else:
                    v = self.val(ops[1], pc)
                if i.update_flags:
                    self.N, self.Z = v >> 31, v == 0
                self.r[self.ri(ops[0].reg)] = v
            elif m in (ARM_INS_ADD, ARM_INS_SUB, ARM_INS_AND, ARM_INS_ORR, ARM_INS_BIC, ARM_INS_RSB):
                if len(ops) == 2:
                    a_, b_ = self.r[self.ri(ops[0].reg)], self.val(ops[1], pc)
                else:
                    a_, b_ = self.val(ops[1], pc), self.val(ops[2], pc)
                v = {ARM_INS_ADD: (a_ + b_) & M, ARM_INS_SUB: (a_ - b_) & M, ARM_INS_AND: a_ & b_, ARM_INS_ORR: a_ | b_,
                     ARM_INS_BIC: a_ & ~b_ & M, ARM_INS_RSB: (b_ - a_) & M}[m]
                if i.update_flags:
                    if m == ARM_INS_SUB:
                        self.flags_sub(a_, b_)
                    else:
                        self.N, self.Z = v >> 31, v == 0
                self.r[self.ri(ops[0].reg)] = v
            elif m == ARM_INS_MUL:
                self.r[self.ri(ops[0].reg)] = (self.val(ops[1], pc) * self.val(ops[2], pc)) & M
            elif m == ARM_INS_CMP:
                self.flags_sub(self.val(ops[0], pc), self.val(ops[1], pc))
            elif m == ARM_INS_TST:
                v = self.val(ops[0], pc) & self.val(ops[1], pc)
                self.N, self.Z = v >> 31, v == 0
            elif m in (ARM_INS_LDR, ARM_INS_LDRB, ARM_INS_STR, ARM_INS_STRB):
                mo = ops[1].mem
                bv = pc + 8 if self.ri(mo.base) == 15 else self.r[self.ri(mo.base)]
                post = len(ops) > 2
                off = mo.disp if not mo.index else self.r[self.ri(mo.index)]
                a = bv if post else (bv + off) & M
                rd = self.ri(ops[0].reg)
                if m == ARM_INS_STR:
                    self.wr32(a, self.r[rd])
                elif m == ARM_INS_STRB:
                    self.wr8(a, self.r[rd])
                elif m == ARM_INS_LDRB:
                    self.r[rd] = self.rd8(a)
                else:
                    self.r[rd] = self.rd32(a)
                if post:
                    self.r[self.ri(mo.base)] = (bv + ops[2].imm) & M
            elif m in (ARM_INS_B, ARM_INS_BL):
                if m == ARM_INS_BL:
                    self.r[14] = pc + 4
                self.r[15] = ops[0].imm & M
            else:
                raise Exception('unsupported %s %s at %x' % (i.mnemonic, i.op_str, pc))


def case(w, h, mode, seed=1, S=None, R=None, x0=0, y0=0, expect_print=True, look=0, count=0):
    """The photo is a w x h window at (x0, y0) of an S-byte-row, R-row buffer (the camera: 3648 x 2736 in 3840 x 2756)."""
    S = S or w
    R = R or h
    rnd = random.Random(seed)
    blob, lab = P.code()
    c = CPU()
    # the code is position-dependent only through its literal pool (absolute table addresses), so load it at CODE_AT
    c.map(P.CODE_AT - 0x80000, 0x100000 + 2 * S * R + 0x80000)
    c.mem[0x80000:0x80000 + len(blob)] = blob
    img = P.CODE_AT + 0x40000                                 # image record
    Yb = P.CODE_AT + 0x50000
    UVb = Yb + S * R
    Yall = bytearray(rnd.randrange(256) for _ in range(S * R))
    UVall = bytearray(rnd.randrange(256) for _ in range(S * R))
    c.mem[Yb - c.base:Yb - c.base + S * R] = Yall
    c.mem[UVb - c.base:UVb - c.base + S * R] = UVall
    for off, v in ((0, S), (4, R), (8, w), (0xC, x0), (0x10, h), (0x14, y0), (0x18, Yb), (0x28, 2)):
        c.wr32(img + off, v)
    uic = c.add(P.UI_CACHE, 0x200)                             # the film look (PHOTO STYLE) the name is taken from
    struct.pack_into('<I', uic, 0x40, look)
    c.wr32(lab['CNT'], count)                                  # 35mm prints so far (the frame number is count % 36 + 1)
    c.writes.clear()
    # call printfx directly with the mode, then check the hook's own path separately
    c.r[:13] = [0xA0 + k for k in range(13)]
    c.r[0], c.r[1] = img, mode
    c.r[13] = P.CODE_AT + 0x3F000
    c.r[14] = 0xDEAD0000
    keep = c.r[4:12]
    c.run(lab['printfx'], 0xDEAD0000)
    bad = []
    if c.r[4:12] != keep or c.r[13] != P.CODE_AT + 0x3F000:
        bad.append('registers / stack not restored')
    # the model works on the window as its own w x h image; everything outside the window must stay as it was
    if expect_print:
        Ywin, UVwin = (bytearray(b''.join(bytes(p[(y0 + y) * S + x0:(y0 + y) * S + x0 + w]) for y in range(h))) for p in (Yall, UVall))
        P.model(Ywin, UVwin, w, h, mode, look=look, frame=count % P.FRAMES + 1)
        for plane, win in ((Yall, Ywin), (UVall, UVwin)):
            for y in range(h):
                plane[(y0 + y) * S + x0:(y0 + y) * S + x0 + w] = win[y * w:(y + 1) * w]
    gotY = c.mem[Yb - c.base:Yb - c.base + S * R]
    gotUV = c.mem[UVb - c.base:UVb - c.base + S * R]
    if gotY != Yall: bad.append('Y differs at %d bytes' % sum(a != b for a, b in zip(gotY, Yall)))
    if gotUV != UVall: bad.append('UV differs at %d bytes' % sum(a != b for a, b in zip(gotUV, UVall)))
    stray = [a for a in c.writes if not (Yb <= a < UVb + S * R) and not (P.CODE_AT + 0x3E000 <= a < P.CODE_AT + 0x3F000)
             and not (lab['CNT'] <= a < lab['YLUT'])]
    if stray: bad.append('%d writes outside the planes and the stack, first %x' % (len(stray), stray[0]))
    return bad


def hook_case(value):
    """printhook with the Print value set to `value`: it prints only for 1..3, then returns to the capture code with lr = the capture
    flags word, r0-r3 kept and the stack as it was. Returns a list of problems."""
    blob, lab = P.code()
    w, h = 128, 256
    c = CPU()
    c.map(P.CODE_AT - 0x80000, 0x100000 + 2 * w * h)
    c.mem[0x80000:0x80000 + len(blob)] = blob
    uicache = c.add(P.UI_CACHE, 0x200)
    struct.pack_into('<I', uicache, P.FILTER_OFF, value)
    info = P.CODE_AT + 0x40000                                # capture info: image record at +0xA8, flags at +0x1C8
    Yb = P.CODE_AT + 0x50000
    c.wr32(info + P.IMAGE_OFF, w); c.wr32(info + P.IMAGE_OFF + 4, h)
    c.wr32(info + P.IMAGE_OFF + 8, w); c.wr32(info + P.IMAGE_OFF + 0x10, h)
    c.wr32(info + P.IMAGE_OFF + 0x18, Yb); c.wr32(info + P.IMAGE_OFF + 0x28, 2)
    c.wr32(info + 0x1C8, 0x00400123)
    for k in range(w * h):
        c.mem[Yb - c.base + k] = 128
    c.writes.clear()
    c.r[:13] = [0xA0 + k for k in range(13)]
    c.r[8] = info
    c.r[13] = P.CODE_AT + 0x3F000
    c.r[14] = 0x1234
    back = 0xBEEF0000
    c.r[15] = lab['printhook']
    # the hook is entered by `bl printhook` from the site: emulate that return address
    c.r[14] = back
    before = c.r[0:12]
    c.run(lab['printhook'], back)
    bad = []
    if c.r[14] != 0x00400123: bad.append('lr is not the capture flags word')
    if c.r[0:12] != before: bad.append('registers changed')
    if c.r[13] != P.CODE_AT + 0x3F000: bad.append('stack moved')
    touched = any(Yb <= a < Yb + 2 * w * h for a in c.writes)
    if touched != (1 <= value <= 3): bad.append('printed=%s for value %d' % (touched, value))
    return bad


if __name__ == '__main__':
    total = 0
    NAME = {P.WHITE: 'white', P.BLACK: 'black', P.FILM: '35mm'}
    for (w, h) in ((128, 128), (136, 160), (200, 128)):
        for mode in (P.WHITE, P.BLACK, P.FILM):
            bad = case(w, h, mode, seed=w + h + mode)
            total += len(bad)
            print('%3dx%-3d %-8s %s' % (w, h, NAME[mode], 'ok' if not bad else '; '.join(bad)))
    # big enough for rounded hole corners and two-pixel text; film names and frame numbers (9 -> 10, 36 -> 1), a look out of range
    for (w, h, look, count) in ((400, 300, 6, 9), (512, 384, 1, 35), (400, 300, 99, 0), (640, 480, 2, 20)):
        bad = case(w, h, P.FILM, seed=7 + look, look=look, count=count)
        total += len(bad)
        print('%dx%d 35mm, look %d, frame %d  %s' % (w, h, look, count % P.FRAMES + 1, 'ok' if not bad else '; '.join(bad)))
    for mode in (P.WHITE, P.BLACK):
        bad = case(640, 480, mode, seed=11, look=6)
        total += len(bad)
        print('640x480 %s, CLASSIC CHROME  %s' % (NAME[mode], 'ok' if not bad else '; '.join(bad)))
    # the camera's layout: the photo is a window of a wider (and taller) buffer; at 0,0 like a full-size photo, and moved (digital zoom)
    for (w, h, S, R, x0, y0) in ((192, 144, 208, 152, 0, 0), (160, 128, 216, 140, 28, 6)):
        for mode in (P.WHITE, P.FILM):
            bad = case(w, h, mode, seed=w + mode, S=S, R=R, x0=x0, y0=y0)
            total += len(bad)
            print('%dx%d in %dx%d at %d,%d %-6s %s' % (w, h, S, R, x0, y0, NAME[mode], 'ok' if not bad else '; '.join(bad)))
    # a window that does not fit, or a row not on a word boundary: the photo is left alone
    for (w, h, S, R, x0, y0) in ((160, 128, 176, 128, 20, 0), (160, 128, 162, 128, 0, 0), (160, 128, 160, 130, 0, 4)):
        bad = case(w, h, P.WHITE, seed=3, S=S, R=R, x0=x0, y0=y0, expect_print=False)
        total += len(bad)
        print('%dx%d in %dx%d at %d,%d refused %s' % (w, h, S, R, x0, y0, 'ok' if not bad else '; '.join(bad)))
    for v in (0, 1, 2, 3, 4, 200):
        bad = hook_case(v)
        total += len(bad)
        print('hook, Print value %3d   %s' % (v, 'ok' if not bad else '; '.join(bad)))
    # the frame sizes on a full-size photo
    for mode in (P.WHITE, P.BLACK, P.FILM):
        g = P.geometry(3648, 2736, mode)
        print('3648x2736 %-6s picture %dx%d (%.1f %%), frame %d px top/bottom, %d px sides' % (NAME[mode], g['dw'], g['dh'],
              100.0 * g['dw'] / 3648, g['oy'], g['ox']) + ('' if mode != P.FILM else ', holes %dx%d every %d px' % (2 * g['hw2'], g['hh'], g['P'])))
    print('print code: bad', total)
