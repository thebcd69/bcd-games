#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise BCD's SIGBUS data-fault direction before virtual_handle_fault."""
from pathlib import Path
import subprocess
import sys
import tempfile

src = (Path(__file__).resolve().parents[2] / 'build/ntdll-unix/signal_arm64_ios.c').read_text()
a = src.index('static unsigned int ios_bus_data_access(')
b = src.index('\n}', a) + 2
arm = src[src.index('static void bus_handler('):]
before = arm[:arm.index('if (!virtual_handle_fault( &vrec')]
assert 'vrec.ExceptionInformation[0] = ios_bus_data_access( get_fault_esr( bus_ctx ), PC_sig(bus_ctx) );' in before
assert before.count('vrec.ExceptionInformation[0] =') == 1
assert 'uint32_t f_insn = *' not in before
code = r"""
#include <assert.h>
#include <stdint.h>
enum { EXCEPTION_READ_FAULT = 0, EXCEPTION_WRITE_FAULT = 1 };
static uint32_t current;
static unsigned reads;
static uint32_t ios_read_u32_or_zero(uintptr_t pc)
{
    reads++;
    return pc == 4 ? current : 0;
}
""" + src[a:b] + r"""

static void test(uint32_t insn, int write)
{
    current = insn;
    reads = 0;
    for (unsigned ec = 0x24; ec <= 0x25; ec++)
    {
        for (uint32_t status = 0; status < 64; status++)
        {
            uint64_t esr = (ec << 26) | (1u << 25) | status;
            assert(ios_bus_data_access(esr, 4) == EXCEPTION_READ_FAULT);
            assert(ios_bus_data_access(esr | 64, 4) == EXCEPTION_WRITE_FAULT);
        }
    }
    assert(reads == 0);
    assert(ios_bus_data_access(0, 4) == (unsigned)write && reads == 1);
    assert(ios_bus_data_access(0x82000040, 4) == (unsigned)write && reads == 2);
    assert(ios_bus_data_access(0, UINTPTR_MAX) == EXCEPTION_READ_FAULT && reads == 3);
}

int main(void)
{
    /* 2026-12-16, Apple M5 Max. SIGBUS at a private page, ESR 9200004f
     * (read-only) and 92000007 (unreadable). No device or app data. */
    static const uint32_t writes[] = {
        0xc8e0fe62,0xc8e07e62,0x4860fe62,0xf8e00262,0xf8a00262,
        0xf8e08262,0xf8e01262,0xf8e03262,0xc89ffe62,0xd50b7433
    };
    static const uint32_t loads[] = {
        0xf8bfc260,0xc8dffe60,0xf9400260,0x38bfc260,0x78bfc260,
        0x88dffc20,0x885ffc20,0x58000020,0xa9400820,0,0xd503201f
    };
    for (unsigned i = 0; i < sizeof(writes)/sizeof(*writes); i++) test(writes[i], 1);
    for (unsigned i = 0; i < sizeof(loads)/sizeof(*loads); i++) test(loads[i], 0);
    for (unsigned size = 0; size < 4; size++) for (unsigned order = 0; order < 4; order++)
    {
        uint32_t cas = (size << 30) | ((order & 1) << 22) | ((order >> 1) << 15);
        test(cas | 0x08a07c02u, 1);
        if (size < 2) test(cas | 0x08207c02u, 1);
        for (unsigned op = 0; op <= 8; op++)
            test((size << 30) | 0x38200262u | (order << 22) | (op << 12), 1);
    }
    for (unsigned rn = 0; rn < 32; rn++) test(0xd50b7420u | rn, 1);
    test(0xf9000020u, 1);
    test(0xa9000820u, 1);
    return 0;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    binary = Path(tmp) / 'bus-access'
    subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-x', 'c', '-',
                    '-o', binary], input=code, text=True, check=True)
    subprocess.run([binary], check=True)
print('PASS SIGBUS data direction, checked fallback, LSE/CASP, DC ZVA and negative controls')

# Manual only. Use a process-local page to measure Darwin's actual signal
# and feed its syndrome and instruction back through the production helper.
if '--apple-silicon' in sys.argv:
    probe = code.split('int main(void)')[0] + r"""
#include <signal.h>
#include <setjmp.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/ucontext.h>
#include <unistd.h>

static sigjmp_buf back;
static volatile sig_atomic_t caught;
static volatile uint32_t syndrome;
static volatile uintptr_t pc;

static void handler(int sig, siginfo_t *info, void *ptr)
{
    ucontext_t *ctx = ptr;
    (void)info;
    caught = sig;
    syndrome = ctx->uc_mcontext->__es.__esr;
    pc = ctx->uc_mcontext->__ss.__pc;
    siglongjmp(back, 1);
}

#define ONE(label, operation, write) do { \
    caught = 0; syndrome = 0; pc = 0; \
    if (!sigsetjmp(back, 1)) { \
        __asm__ volatile("mov x0,#0\n mov x1,#0\n mov x2,#1\n mov x3,#2\n" operation \
                         :: "r"(mem) : "x0", "x1", "x2", "x3", "memory"); \
    } \
    assert(caught == SIGBUS && pc && ((syndrome >> 26) & 63) == 0x24); \
    current = *(const uint32_t *)pc; \
    printf("%s sig=%d ESR=%08x instruction=%08x\n", label, caught, syndrome, current); \
    reads = 0; \
    assert(ios_bus_data_access(syndrome, 4) == (write) && !reads); \
    test(current, write); \
} while (0)

int main(void)
{
    size_t len = getpagesize();
    void *mem = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    struct sigaction action = { .sa_sigaction = handler, .sa_flags = SA_SIGINFO };
    assert(mem != MAP_FAILED);
    sigemptyset(&action.sa_mask);
    assert(!sigaction(SIGBUS, &action, NULL) && !sigaction(SIGSEGV, &action, NULL));
    assert(!mprotect(mem, len, PROT_READ));
    ONE("CASAL",   "casal x0,x2,[%0]", 1);
    ONE("CASA",    "casa x0,x2,[%0]", 1);
    ONE("CASPAL",  "caspal x0,x1,x2,x3,[%0]", 1);
    ONE("LDADDAL", "ldaddal x0,x2,[%0]", 1);
    ONE("LDADDA",  "ldadda x0,x2,[%0]", 1);
    ONE("SWPAL",   "swpal x0,x2,[%0]", 1);
    ONE("LDCLRAL", "ldclral x0,x2,[%0]", 1);
    ONE("LDSETAL", "ldsetal x0,x2,[%0]", 1);
    ONE("STLR",    "stlr x2,[%0]", 1);
    ONE("DC_ZVA",  "dc zva,%0", 1);
    assert(!mprotect(mem, len, PROT_NONE));
    ONE("LDAPR",   "ldapr x0,[%0]", 0);
    ONE("LDAR",    "ldar x0,[%0]", 0);
    ONE("LDR",     "ldr x0,[%0]", 0);
    return munmap(mem, len);
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'bus-access-hardware'
        subprocess.run(['xcrun', 'clang', '-arch', 'arm64', '-march=armv8.3-a+lse', '-O2',
                        '-Wall', '-Wextra', '-Werror', '-x', 'c', '-', '-o', binary],
                       input=probe, text=True, check=True)
        subprocess.run([binary], check=True)
    print('PASS Darwin SIGBUS, live ESR and missing-ESR replay on 13 instructions')
