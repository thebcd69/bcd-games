#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check the production CHPE parser, bitmap, x18 pre-scan and instruction roles.

With --audit FILE [FILE ...], also reject unhandled x18/w18 references in
the verified EC interval of a newly built ARM64EC component. A hit needs
review. It does not by itself prove that an instruction reads the TEB.
"""
import argparse
import ctypes as C
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
NT = ROOT / "build/ntdll-unix"
SRC = (NT / "virtual_ios.c").read_text()
LEGACY, X64, INVALID, EC = range(4)
BASE, SOURCE, RX = 0x140000000, 0x180000000, 0x400000
WORDS = (0xf9401a40, 0xaa1203e1, 0x9100c242, 0xf9000012, 0xc808fc12, 0xca1200a9, 0xd65f03c0)


class Text(C.Structure):
    _fields_ = [("status", C.c_int), ("rva", C.c_uint32), ("size", C.c_uint32)]

    def row(self):
        return self.status, self.rva, self.size


def function(signature):
    start = SRC.index(signature)
    return SRC[start:SRC.index("\n}", start) + 2] + "\n"


def production(tmp):
    code = r"""
#include "ios_chpe_map.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#define IMAGE_FILE_MACHINE_ARM64 0xaa64
#define VPROT_READ 1
#define VPROT_WRITE 2
#define VPROT_COMMITTED 4
#define ROUND_SIZE(a,n,m) (((n) + ((uintptr_t)(a) & (m)) + (m)) & ~(uintptr_t)(m))
#define ROUND_ADDR(a,m) ((void *)((uintptr_t)(a) & ~(uintptr_t)(m)))
static int ios_chpe_enabled, commits, marks, writable;
static unsigned char bitmap[0x4000] __attribute__((aligned(16384)));
static struct view { void *base; size_t size; } view = {bitmap, sizeof bitmap}, *arm64ec_view = &view;
static size_t page_mask = 0x3fff, expected_size;
static const void *expected_text;
static uintptr_t marked;
static int set_vprot(struct view *v, void *base, size_t size, unsigned int flags)
{
    assert(v == &view && base == bitmap && size == sizeof bitmap && flags == 7);
    commits++;
    return writable;
}
static void set_arm64ec_range(const void *base, size_t size)
{
    assert(writable && commits == 1 && size == expected_size);
    marked = (uintptr_t)base;
    marks++;
}
int ios_x18_patch_stores(const void *image, size_t size) { return 0; }
size_t ios_jit_x18_tramp_need(const char *text, size_t size, int stores)
{
    assert(text == expected_text && size == expected_size && !stores);
    return 0x1000;
}
"""
    code += SRC[SRC.index("#define X18_ROLE_NONE 0"):SRC.index("static int ios_insn_x18_role(uint32_t insn)")]
    for sig in ("static int ios_insn_x18_role(uint32_t", "static int ios_insn_x18_role_ex(",
                "static unsigned char *ios_x18_build_data_map( const char *text, size_t text_size )",
                "static size_t ios_x18_tramp_prealloc_scan(", "static int ios_chpe_mark(",
                "static int ios_jit_mark_ec_ranges_for_copy("):
        code += function(sig)
    code += r"""
int role(uint32_t word, int stores) { return ios_insn_x18_role_ex(word, stores); }
void literal_bits(const char *text, size_t n, unsigned char *out)
{
    unsigned char *bits = ios_x18_build_data_map(text, n);
    assert(bits);
    memcpy(out, bits, n / 32 + 1);
    free(bits);
}
struct ios_chpe_text scan(int on, const void *p, size_t n, uintptr_t src, uintptr_t rx)
{
    return ios_chpe_scan(on, p, n, src, rx);
}
unsigned ranges(const void *p, size_t n, unsigned cap, uint32_t *out)
{
    unsigned used = 999;
    struct ios_chpe_text t = ios_chpe_scan_ranges(1, p, n, 0, 0, (uint32_t (*)[2])out, cap, &used);
    assert(t.status == IOS_CHPE_EC || !used);
    return used;
}
void paths(char *p, size_t n)
{
    char *rx = (char *)0x400000;
    struct ios_chpe_text t = ios_chpe_scan(1, p, n, (uintptr_t)p, (uintptr_t)rx);
    assert(t.status == IOS_CHPE_EC && t.rva == 0x1000 && t.size == 28);
    expected_size = t.size;
    expected_text = p + t.rva;
    ios_chpe_enabled = 0;
    assert(!ios_x18_tramp_prealloc_scan(p, n));
    ios_chpe_enabled = 1;
    assert(ios_x18_tramp_prealloc_scan(p, n) == 0x4000);
    marks = commits = 0;
    writable = 1;
    ios_chpe_mark(rx, t, "parent");
    assert(marks == 1 && marked == 0x401000);
    marks = commits = 0;
    ios_jit_mark_ec_ranges_for_copy(p, rx, n, t);
    assert(marks == 1 && marked == 0x401000);
    marks = commits = 0;
    writable = 0;
    ios_jit_mark_ec_ranges_for_copy(p, rx, n, t);
    assert(!marks && commits == 1);
    commits = 0;
    ios_chpe_mark(rx + 1, t, "unaligned");
    ios_chpe_mark((char *)UINTPTR_MAX - 4095, t, "wrap");
    ios_chpe_mark((char *)0x80000000, t, "bounds");
    t.status = IOS_CHPE_INVALID;
    ios_jit_mark_ec_ranges_for_copy(p, rx, n, t);
    assert(!marks && !commits);
}
"""
    (tmp / "check.c").write_text(code)
    out = tmp / "check.so"
    subprocess.run(["cc", "-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O2", "-shared", "-fPIC",
                    "-I", str(NT), str(tmp / "check.c"), "-o", str(out)], check=True)
    lib = C.CDLL(str(out))
    lib.scan.restype = Text
    lib.scan.argtypes = [C.c_int, C.c_void_p, C.c_size_t, C.c_size_t, C.c_size_t]
    lib.ranges.argtypes = [C.c_void_p, C.c_size_t, C.c_uint, C.POINTER(C.c_uint32)]
    lib.paths.argtypes, lib.paths.restype = [C.c_void_p, C.c_size_t], None
    lib.role.argtypes = [C.c_uint32, C.c_int]
    lib.literal_bits.argtypes, lib.literal_bits.restype = [C.c_void_p, C.c_size_t, C.c_void_p], None
    return lib


def sample():
    pe, opt, sec = 0x80, 0x98, 0x188
    b = bytearray(0x4000)
    put = lambda fmt, off, *v: struct.pack_into("<" + fmt, b, off, *v)
    b[:2] = b"MZ"
    put("I", 0x3c, pe)
    put("IHH", pe, 0x4550, 0x8664, 1)
    put("H", pe + 20, 0xf0)
    put("H", opt, 0x20b)
    put("Q", opt + 24, BASE)
    put("II", opt + 56, len(b), 0x400)
    put("I", opt + 108, 16)
    put("II", opt + 0xc0, 0x3000, 0xd0)
    put("8sII", sec, b".text", 0x1010, 0x1000)
    put("I", sec + 36, 0x60000020)
    put("7I", 0x1000, *WORDS)
    put("I", 0x2000, WORDS[0])  # x64 bytes that look like an x18 load
    put("I", 0x3000, 0xd0)
    put("Q", 0x30c8, BASE + 0x3100)
    put("III", 0x3100, 2, 0x3120, 2)
    put("IIII", 0x3120, 0x1001, 28, 0x2002, 16)
    return b


def cases(lib):
    b = sample()
    p = (C.c_char * len(b)).from_buffer(b)
    scan = lambda: lib.scan(1, p, len(b), SOURCE, RX).row()
    good = (EC, 0x1000, 28)
    assert lib.scan(0, None, 0, 0, 0).row() == (LEGACY, 0, 0)
    assert scan() == good
    lib.paths(p, len(b))
    out = (C.c_uint32 * 8)()
    assert lib.ranges(p, len(b), 4, out) == 1 and list(out[:2]) == [0x1000, 28]
    struct.pack_into("<I", b, 0x3108, 3)
    struct.pack_into("<IIIIII", b, 0x3120, 0x1001, 28, 0x2000, 8, 0x200a, 8)
    assert lib.ranges(p, len(b), 4, out) == 2 and list(out[:4]) == [0x1000, 28, 0x2000, 8]
    assert lib.ranges(p, len(b), 1, out) == 0
    for bad in (0x2003, 0x1002, 0xfffffff0):
        struct.pack_into("<I", b, 0x3130, bad)
        assert lib.ranges(p, len(b), 4, out) == 0
    b[:] = sample()
    for n in range(len(b)):
        assert lib.scan(1, p, n, SOURCE, RX).status != EC
    for base in (BASE, SOURCE, RX):
        struct.pack_into("<Q", b, 0x30c8, base + 0x3100)
        assert scan() == good
    b[:] = sample()
    assert lib.scan(1, p, len(b), BASE + 0x1000, RX).status == INVALID
    for off, fmt, value in [
        (0, "H", 0), (0x3c, "I", 0xffffffff), (0x80, "I", 0), (0x86, "H", 0xffff),
        (0x94, "H", 0xc7), (0x98, "H", 0x10b), (0xd0, "I", 0x4001), (0xd4, "I", 0x190),
        (0x104, "I", 10), (0x158, "I", 0x3f31), (0x15c, "I", 0xcf), (0x15c, "I", 0xffffffff),
        (0x3000, "I", 0xcf), (0x3000, "I", 0xd1), (0x30c8, "Q", 0), (0x30c8, "Q", BASE + 0x3ff8),
        (0x30c8, "Q", 2**64-1), (0x3100, "I", 3), (0x3104, "I", 0x3ff8),
        (0x3108, "I", 0), (0x3108, "I", 0xffffffff), (0x3120, "I", 0x1002),
        (0x3120, "I", 0x1005), (0x3124, "I", 0), (0x3124, "I", 27), (0x3124, "I", 0x1004),
        (0x3128, "I", 0x1012), (0x3128, "I", 0x1022), (0x3128, "I", 0x2001),
        (0x3128, "I", 0x2003), (0x312c, "I", 0xffffffff), (0x190, "I", 24), (0x1ac, "I", 0)]:
        struct.pack_into("<" + fmt, b, off, value)
        assert scan() in ((X64, 0, 0), (INVALID, 0, 0)), (hex(off), value, scan())
        b[:] = sample()
    struct.pack_into("<H", b, 0x84, 0xaa64)
    assert scan() == (LEGACY, 0, 0)
    b[:] = sample()
    struct.pack_into("<I", b, 0x3100, 1)
    struct.pack_into("<I", b, 0x3128, 0x101d)
    assert scan() == (EC, 0x1000, 44)
    # Some ARM64EC linkers pack the table at an odd RVA.
    b[0x3121:0x3131] = b[0x3120:0x3130]
    struct.pack_into("<I", b, 0x3104, 0x3121)
    assert scan() == (EC, 0x1000, 44)
    assert [lib.role(w, 0) for w in WORDS] == [1, 2, 1, 0, 0, 0, 0]
    assert [lib.role(w, 1) for w in WORDS] == [1, 2, 1, 4, 0, 0, 0]
    print("PASS: bounds, relocation, bitmap, x64 exclusion, x18 pre-scan and raw register roles")


def llvm(name):
    for directory in ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin", None):
        tool = shutil.which(name, path=directory)
        if tool:
            return tool


def mapped(path):
    raw = path.read_bytes()
    u32 = lambda off: struct.unpack_from("<I", raw, off)[0]
    pe = u32(0x3c)
    opt = pe + 24
    sections, optsize = struct.unpack_from("<H12xH", raw, pe + 6)
    size, headers = u32(opt + 56), u32(opt + 60)
    if not (0 < headers <= min(len(raw), size) and size <= 256 * 1024 * 1024):
        raise ValueError("invalid or oversized mapped image")
    view = bytearray(size)
    view[:headers] = raw[:headers]
    for i in range(sections):
        rva, length, filepos = struct.unpack_from("<III", raw, opt + optsize + 40 * i + 12)
        if filepos + length > len(raw) or rva + length > size:
            raise ValueError("invalid section")
        view[rva:rva+length] = raw[filepos:filepos+length]
    return view, struct.unpack_from("<Q", raw, opt + 24)[0]


def audit(lib, path, fixture=False, gl_stores=False):
    view, base = mapped(path)
    p = (C.c_char * len(view)).from_buffer(view)
    t = lib.scan(1, p, len(view), 0, 0)
    if t.status != EC:
        raise ValueError("no supported ARM64EC CodeMap (status %d)" % t.status)
    if fixture:
        lib.paths(p, len(view))
        assert struct.unpack_from("<7I", view, t.rva) == WORDS
    flags = (C.c_ubyte * (t.size // 32 + 1))()
    lib.literal_bits(C.byref(p, t.rva), t.size, flags)
    start, stop = base + t.rva, base + t.rva + t.size
    cmd = [llvm("llvm-objdump"), "--triple=arm64ec-pc-windows-msvc", "-d", "-z",
           "--start-address=" + hex(start), "--stop-address=" + hex(stop), str(path)]
    if not cmd[0]:
        raise ValueError("llvm-objdump is required for binary audits")
    bad, found, decoded = [], 0, 0
    with subprocess.Popen(cmd, text=True, stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            m = re.match(r"^\s*([0-9a-fA-F]+):\s+(.*)", line)
            if not m or not start <= int(m[1], 16) < stop:
                continue
            off = int(m[1], 16) - start
            if off != decoded:
                raise ValueError("disassembly skipped bytes at EC offset " + hex(decoded))
            decoded += 4
            if not re.search(r"\b[xw]18\b", m[2]) or flags[off // 32] & 1 << (off // 4 % 8):
                continue
            found += 1
            word = struct.unpack_from("<I", view, t.rva + off)[0]
            if not lib.role(word, gl_stores):
                bad.append((t.rva + off, m[2].strip()))
    if proc.returncode or decoded != t.size:
        raise ValueError("incomplete ARM64EC disassembly (%d of %d bytes)" % (decoded, t.size))
    print("%s: EC=%#x+%#x x18=%d unhandled=%d" % (path.name, t.rva, t.size, found, len(bad)))
    if fixture:
        assert [off for off, _ in bad] == [0x100c, 0x1010, 0x1014], bad
    else:
        for off, description in bad:
            print("  +%#x %s" % (off, description))
    return bad


def check_fixture(lib, tmp):
    if not all(llvm(name) for name in ("clang", "llvm-objdump", "lld-link")):
        print("SKIP: optional linker fixture needs LLVM clang, llvm-objdump and lld-link")
        return
    asm = tmp / "probe.s"
    asm.write_text("""
.text
.globl main
main:
    ldr x0, [x18, #0x30]
    mov x1, x18
    add x2, x18, #0x30
    str x18, [x0]
    stlxr w8, x18, [x0]
    eor x9, x5, x18
    ret
.section .rdata,"dr"
.balign 8
.globl _load_config_used
_load_config_used:
    .word 320
    .space 196
    .xword __chpe_metadata
    .space 112
.globl __chpe_metadata
__chpe_metadata:
    .word 2
    .rva __hybrid_code_map
    .word __hybrid_code_map_count
    .space 100
""")
    subprocess.run([llvm("clang"), "--target=arm64ec-pc-windows-msvc", "-c", "probe.s", "-o", "probe.obj"],
                   cwd=tmp, check=True)
    subprocess.run([llvm("lld-link"), "/machine:arm64ec", "/entry:main", "/nodefaultlib", "/subsystem:console",
                    "/merge:.a64xrm=.rdata", "/merge:.hexpthk=.text", "/out:probe.exe", "probe.obj"],
                   cwd=tmp, check=True)
    audit(lib, tmp / "probe.exe", fixture=True)
    print("PASS: linked ARM64EC image with merged sections, raw STR, STLXR and EOR detected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, nargs="+")
    parser.add_argument("--gl-stores", action="store_true", help="model the opengl32.dll GL session store patch")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        lib = production(tmp)
        if not args.audit:
            cases(lib)
            check_fixture(lib, tmp)
            assert 'ios_chpe_enabled = value && !strcmp( value, "1" )' in SRC
            assert 'ios_chpe_mark( (char *)jit_rx_base + offset, chpe, "parent" )' in SRC
            assert "text_off = chpe.rva;" in SRC and "text_sz = chpe.size;" in SRC
            assert "rw_dest + x18_off, rx_dest + x18_off, x18_size" in SRC
            assert "copy.rva != chpe.rva || copy.size != chpe.size" in SRC
            return 0
        failed = False
        for path in args.audit:
            try:
                stores = args.gl_stores and path.name.lower() == "opengl32.dll"
                failed |= bool(audit(lib, path, gl_stores=stores))
            except (ValueError, OSError, struct.error) as exc:
                print("%s: ERROR %s" % (path.name, exc))
                failed = True
        return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
