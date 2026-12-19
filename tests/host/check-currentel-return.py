#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the actual guest-only ARM64 CurrentEL path with modelled Mach state."""
from pathlib import Path
import subprocess
import tempfile

src = (Path(__file__).resolve().parents[2] / 'build/ntdll-unix/signal_arm64_ios.c').read_text()
start = src.index('if (!handled && thread_teb && req->exception == EXC_BAD_INSTRUCTION)')
end = src.index('/* ml939:', start)
publish = src.index('ios_commit_currentel:', end)
assert src.index('ios_mach_deliver_guest_exception( thread, &state', end) < publish
assert 'thread_set_state( thread, ARM_THREAD_STATE64,' in src[publish:publish + 160]
assert '[rx-text-store]' in src
fixture = r"""
#include <stdint.h>
#include <assert.h>
#include <string.h>
#define EXC_BAD_INSTRUCTION 2
#define __darwin_arm_thread_state64_get_pc(s) (s).__pc
#define __darwin_arm_thread_state64_set_pc_fptr(s,p) (s).__pc=(uintptr_t)(p)
struct registers { uint64_t __x[29], __fp, __lr, __sp, __pc, __cpsr; };
static int known, readable;
static uint32_t insn;

int ios_jit_addr_is_text(uintptr_t pc) { return known && pc == 0x100004000; }
static int ios_ajan2_read(uintptr_t pc, void *out, size_t n) {
    assert(n == 4 && ios_jit_addr_is_text(pc));
    if (!readable) return 0;
    memcpy(out, &insn, n);
    return 1;
}
static int dispatch(struct registers *out, uintptr_t thread_teb, int exception) {
    struct registers state = *out;
    struct { int exception; } message = { exception }, *req = &message;
    int handled = 0;
""" + src[start:end] + r"""
    return 0;
ios_commit_currentel:
    assert(handled);
    *out = state;
    return 1;
}

int main(void) {
    struct registers before = {0};
    for (int i = 0; i < 29; ++i) before.__x[i] = 0x10000 + i;
    before.__x[17] = 0x200000000;
    before.__pc = 0x100004000;
    before.__fp = 0x44000;
    before.__lr = 0x55000;
    before.__sp = 0x66000;
    before.__cpsr = 0xa0000000;
    known = readable = 1;
    for (int live = 0; live <= 1; live++) for (unsigned i = 0; i < 32; ++i) {
        struct registers actual = before, want = before;
        if (!live) { actual.__x[18] = 0; want.__x[18] = 0x1234; }
        insn = 0xd5384240u | i;
        want.__pc += 4;
        if (i < 29) want.__x[i] = 0;
        if (i == 29) want.__fp = 0;
        if (i == 30) want.__lr = 0;
        assert(dispatch(&actual, 0x1234, 2));
        assert(!memcmp(&actual, &want, sizeof(want)));
        if (i == 16) assert(actual.__x[17] + 0xd00 == 0x200000d00);
    }
    for (int i = 0; i < 8; ++i) {
        struct registers actual = before;
        known = i != 0; readable = i != 1;
        if (i == 2) actual.__pc++;
        if (i == 3) actual.__cpsr |= 0x10;
        insn = i == 4 ? 0xd5384210u : i == 5 ? 0x80000000u : 0xd5384250u;
        struct registers want = actual;
        assert(!dispatch(&actual, i == 6 ? 0 : 0x1234, i == 7 ? 1 : 2));
        assert(!memcmp(&actual, &want, sizeof(want)));
    }
    return 0;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    binary = Path(tmp) / 'currentel'
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2', '-x', 'c',
                    '-', '-o', binary], input=fixture, text=True, check=True)
    subprocess.run([binary], check=True)
print('PASS CurrentEL guest registers, PC, x17 data address and unrelated exception fallback')
