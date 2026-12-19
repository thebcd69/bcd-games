#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Execute the prepared ntdll CPU-area queries with an instrumented XSTATE provider."""
from pathlib import Path
import subprocess
import sys
import tempfile


def main(pe):
    s = (pe / 'process.c').read_text()
    start = s.index('static NTSTATUS get_wow64_cpu_area(')
    end = s.index('/****', s.index('NTSTATUS WINAPI RtlWow64GetCurrentCpuArea(', start))
    assert 'bcd12-wow64-cpu-area' in s[start:end]
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / 'probe.c'
        exe = Path(d) / 'probe'
        src.write_text(PROGRAM.replace('@QUERIES@', s[start:end]))
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                        src, '-o', exe], check=True)
        subprocess.run([exe], check=True)


PROGRAM = r'''
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#define WINAPI
#define TRACE(...) (void)0
#define ARRAY_SIZE(x) (sizeof(x) / sizeof(x[0]))
#define TRUE 1
#define FALSE 0
#define STATUS_INVALID_PARAMETER (-1)
#define STATUS_SUCCESS 0
#define TYPE_ALIGNMENT(x) _Alignof(x)
typedef uint16_t USHORT;
typedef uint32_t ULONG;
typedef uintptr_t ULONG_PTR;
typedef int NTSTATUS, BOOL;
enum { IMAGE_FILE_MACHINE_I386 = 0x14c, IMAGE_FILE_MACHINE_AMD64 = 0x8664,
       IMAGE_FILE_MACHINE_ARMNT = 0x1c4, IMAGE_FILE_MACHINE_ARM64 = 0xaa64,
       CONTEXT_I386_XSTATE = 0x10040, CONTEXT_AMD64 = 0x100000,
       CONTEXT_ARM = 0x200000, CONTEXT_ARM64 = 0x400000, WOW64_TLS_CPURESERVED = 1 };
/* Deliberately use different offsets and alignments to catch constant displacements. */
typedef struct { ULONG ContextFlags; char pad[712]; } I386_CONTEXT;
typedef struct { _Alignas(16) ULONG reg[12], ContextFlags; char pad[1176]; } AMD64_CONTEXT;
typedef struct { ULONG ContextFlags; uint64_t reg[50]; } ARM_CONTEXT;
typedef struct { _Alignas(16) ULONG ContextFlags; char pad[908]; } ARM64_NT_CONTEXT;
typedef struct { USHORT Flags, Machine; } WOW64_CPURESERVED;
typedef struct {
    void *Context, *ContextEx;
    char *ContextFlagsLocation;
    ULONG ContextFlag;
    WOW64_CPURESERVED *CpuReserved;
    USHORT Machine;
    void **CpuAreaEnd;
} WOW64_CPU_AREA_INFO;

static struct { void *TlsSlots[2]; } teb;
#define NtCurrentTeb() (&teb)
static unsigned calls, flags_seen, fail;
static NTSTATUS RtlGetExtendedContextLength(ULONG flags, ULONG *size)
{
    ++calls;
    flags_seen = flags;
    if (fail) return STATUS_INVALID_PARAMETER;
    *size = 1797;
    return STATUS_SUCCESS;
}

@QUERIES@

int main(void)
{
    static const struct { USHORT machine; ULONG flags, size, offset, align; } test[] = {
#define CHECK(m,t,f) { m,f,sizeof(t),offsetof(t,ContextFlags),_Alignof(t) }
        CHECK(IMAGE_FILE_MACHINE_I386,I386_CONTEXT,CONTEXT_I386_XSTATE),
        CHECK(IMAGE_FILE_MACHINE_AMD64,AMD64_CONTEXT,CONTEXT_AMD64),
        CHECK(IMAGE_FILE_MACHINE_ARMNT,ARM_CONTEXT,CONTEXT_ARM),
        CHECK(IMAGE_FILE_MACHINE_ARM64,ARM64_NT_CONTEXT,CONTEXT_ARM64)
#undef CHECK
    };
    _Alignas(16) unsigned char area[4096];
    unsigned base_calls=0, base_probes=0, cases=0;
    for (unsigned shift=0; shift<16; shift+=2)
    for (unsigned i=0; i<ARRAY_SIZE(test); ++i)
    for (fail=0; fail<=1; ++fail)
    {
        memset(area, 0, sizeof area);
        WOW64_CPURESERVED *cpu=(void *)(area+shift);
        teb.TlsSlots[WOW64_TLS_CPURESERVED]=cpu;
        cpu->Machine=test[i].machine;
        char *ctx=(char *)(cpu+1);
        while ((uintptr_t)ctx % test[i].align) ++ctx;
        char *slot=ctx+(fail?test[i].size:1797);
        while ((uintptr_t)slot % sizeof(void *)) ++slot;
        void *cookie=area+3072;
        memcpy(slot,&cookie,sizeof(cookie));
        WOW64_CPU_AREA_INFO info;
        calls=flags_seen=0;
        assert(!RtlWow64GetCpuAreaInfo(cpu,0,&info));
        assert(calls==1 && flags_seen==test[i].flags);
        assert(info.Machine==cpu->Machine && info.Context==ctx && info.ContextEx==slot);
        assert(info.ContextFlagsLocation==ctx+test[i].offset && info.ContextFlag==test[i].flags);
        assert(info.CpuReserved==cpu && info.CpuAreaEnd==(void **)slot+1);
        for (unsigned mask=0; mask<8; ++mask)
        {
            USHORT m=0;
            void *context=NULL, *ext=NULL;
            calls=flags_seen=0;
            assert(!RtlWow64GetCurrentCpuArea(mask&1?&m:NULL, mask&2?&context:NULL, mask&4?&ext:NULL));
            assert(m==(mask&1?cpu->Machine:0));
            assert(context==(mask&2?ctx:NULL) && ext==(mask&4?cookie:NULL));
            if (cpu->Machine==IMAGE_FILE_MACHINE_I386 && !(mask&4))
            {
                ++base_calls;
                base_probes+=calls;
            }
            else assert(calls==1 && flags_seen==test[i].flags);
            ++cases;
        }
        cpu->Machine=0x9999;
        calls=0;
        USHORT m=0xcccc;
        void *context=area, *ext=area;
        assert(RtlWow64GetCurrentCpuArea(&m,&context,&ext)==STATUS_INVALID_PARAMETER);
        assert(!calls && m==0xcccc && context==area && ext==area);
        assert(RtlWow64GetCpuAreaInfo(cpu,0,&info)==STATUS_INVALID_PARAMETER);
    }
    printf("[wow64-cpu] ntdll=12.0-rc2 machine=i386 base-only=%u xstate-probes=%u\n",base_calls,base_probes);
    fflush(stdout);
    assert(cases==512 && base_calls==64 && !base_probes);
    puts("PASS: WoW64 base and extended contexts, 512 paths, all query masks and fallback sizes");
}
'''

if __name__ == '__main__':
    main(Path(sys.argv[1]))
