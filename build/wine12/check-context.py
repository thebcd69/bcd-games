#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the actual iOS ARM64EC split vector transfer code from the prepared runtime."""
from pathlib import Path
import subprocess
import sys
import tempfile


def between(source, first, last):
    assert source.count(first) == 1, first
    start = source.index(first)
    return source[start:source.index(last, start)]


def test(signal, pe):
    source = signal.read_text()
    read = between(source, "    if (needed_flags & (CONTEXT_FLOATING_POINT | CONTEXT_ARM64_FLOATING_POINT_LOW))",
                   "    if (needed_flags & CONTEXT_DEBUG_REGISTERS)")
    write = between(source, "    if (flags & (CONTEXT_FLOATING_POINT | CONTEXT_ARM64_FLOATING_POINT_LOW))",
                    "    if (flags & CONTEXT_ARM64_X18)")
    # The assembly return restores the merged vector file only when bit 2 is set.
    for anchor in ('stp q0,  q1,  [x10, #0x130]', 'stp q30, q31, [x10, #0x310]',
                   'tbz x16, #2, 1f', 'ldp q0,  q1,  [sp, #0x130]', 'ldp q30, q31, [sp, #0x310]'):
        assert anchor in source, anchor
    signal_ec = (pe / 'signal_arm64ec.c').read_text()
    exceptions = (pe / 'exception.c').read_text()
    enabled = between(signal_ec, 'if (emulated_processor_features[PF_XSAVE_ENABLED]', 'status = create_cross_process_work_list')
    assert 'emulated_processor_features[PF_AVX_INSTRUCTIONS_AVAILABLE]' in enabled
    assert 'bcd_init_avx_state();' in enabled and 'PF_AVX2' not in enabled
    assert 'p->arch_flag == CONTEXT_AMD64 && bcd_use_avx_state' in exceptions
    assert 'return bcd_use_avx_state ? &bcd_avx_config : &user_shared_data->XState;' in exceptions
    setup = between(exceptions, 'void bcd_init_avx_state(void)', '#endif')
    assert 'L"MADEIRA_WINE12_AVX_STATE"' in setup
    assert 'user_shared_data->XState.EnabledFeatures) return;' in setup
    assert "value.Length == sizeof(WCHAR) && buffer[0] == '1'" in setup
    with tempfile.TemporaryDirectory() as tmp:
        body = Path(tmp) / 'context.c'
        exe = Path(tmp) / 'context'
        body.write_text(PROGRAM.replace('@READ@', read).replace('@WRITE@', write))
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2', body, '-o', exe], check=True)
        subprocess.run([exe], check=True)


PROGRAM = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#define CONTEXT_ARM64 0x400000u
#define CONTEXT_FLOATING_POINT (CONTEXT_ARM64 | 4u)
#define CONTEXT_ARM64_FLOATING_POINT_LOW (CONTEXT_ARM64 | 64u)
#define CONTEXT_ARM64_FLOATING_POINT_HIGH (CONTEXT_ARM64 | 128u)
struct ctx { unsigned ContextFlags, Fpcr, Fpsr; uint64_t V[32][2]; };
struct syscall { unsigned restore_flags, fpcr, fpsr; uint64_t v[32][2]; };
static void read_regs(struct ctx *context, const struct syscall *frame, unsigned needed_flags) {
@READ@
}
static void write_regs(const struct ctx *context, struct syscall *frame, unsigned flags) {
@WRITE@
    frame->restore_flags |= flags;
}
int main(void) {
    for (unsigned n=0;n<8;n++) {
        unsigned f=((n&1)?4:0)|((n&2)?64:0)|((n&4)?128:0);
        unsigned lo=f & (4|64), hi=f & (4|128);
        struct ctx c={.ContextFlags=CONTEXT_ARM64|1, .Fpcr=9, .Fpsr=10};
        struct syscall s={.restore_flags=1, .fpcr=11, .fpsr=12};
        for (unsigned i=0;i<32;i++) for (unsigned j=0;j<2;j++) {
            c.V[i][j]=100+i*2+j; s.v[i][j]=300+i*2+j;
        }
        struct ctx dest=c;
        struct syscall frame=s;
        write_regs(&c,&frame,f);
        read_regs(&dest,&s,f);
        assert(dest.ContextFlags==(CONTEXT_ARM64|1|f));
        assert(frame.restore_flags==(1|f|(n?4u:0u)));
        assert(frame.fpcr==(lo?9u:11u) && frame.fpsr==(lo?10u:12u));
        assert(dest.Fpcr==(lo?11u:9u) && dest.Fpsr==(lo?12u:10u));
        for (unsigned i=0;i<32;i++) for(unsigned j=0;j<2;j++) {
            int take=i<16?lo:hi;
            assert(dest.V[i][j]==(take?s.v[i][j]:c.V[i][j]));
            assert(frame.v[i][j]==(take?c.V[i][j]:s.v[i][j]));
        }
    }
    puts("PASS: ARM64EC vectors, 8 read/write flag combinations, 32 registers, FPCR/FPSR and opt-in checks");
}
'''


if __name__ == '__main__':
    test(Path(sys.argv[1]), Path(sys.argv[2]))
