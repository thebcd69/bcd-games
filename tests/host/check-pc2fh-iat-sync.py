#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
"""Regression test for Spider-Man 2 8V6R84 (Wine 12 ntdll.dll):
NtProtectVirtualMemory's PE-to-pool iat-sync on .text's last 16 KB page must
not overwrite the [pc2fh] RtlPcToFileHeader trampoline placed in .text tail
padding just past VirtualSize.

Compiles the real ios_patch_rtl_pc_to_file_header() and the real iat-sync
.text-skip block extracted directly from build/ntdll-unix/virtual_ios.c,
replays the exact Wine 12 ntdll.dll geometry (.text va=0x10000 vsz=0x89d45,
trampoline at 0x99d60..0x99d80, .hexpthk at 0xa0000, VirtualProtect hook on
NtQueryFullAttributesFile at 0x993a0 rounded to 0x98000..0x9c000), and verifies:
  1. ios_patch_rtl_pc_to_file_header patches the pool copy and records
     pc2fh_tramp_end == 0x99d80 on the matching ios_jit_mappings entry.
  2. Calling ios_patch_rtl_pc_to_file_header a second time is idempotent and
     preserves pc2fh_tramp_end.
  3. Running the real iat-sync partial memcpy on [0x98000, 0x9c000) preserves
     every byte of the [pc2fh] trampoline at 0x99d60..0x99d80 instead of
     clobbering it with 0xCC padding from the PE image.
  4. A non-ntdll mapping (pc2fh_tramp_end == 0) keeps exact original behavior
     and still copies bytes after text_offset + text_size.
"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
native = (root / "build/ntdll-unix/virtual_ios.c").read_text(encoding="utf-8")


def extract_function(src, sig):
    start = src.index(sig)
    return src[start:src.index("\n}", start) + 2] + "\n"


def extract_between(src, first, last):
    start = src.index(first)
    return src[start:src.index(last, start) + len(last)] + "\n"


struct_def = extract_between(native, "#define IOS_JIT_MAX_MAPPINGS", "\n};")
patch_fn = extract_function(native, "int ios_patch_rtl_pc_to_file_header( void *module, const void *export_addr )")
sync_start = native.index("/* Determine .text section bounds within THIS region.")
sync_end = native.index("/* Re-apply DIR64 relocations within the synced region.", sync_start)
sync_block = native[sync_start:sync_end]

assert "pc2fh_tramp_end" in struct_def, "struct ios_jit_mapping missing pc2fh_tramp_end"
assert "pc2fh_tramp_end" in patch_fn, "ios_patch_rtl_pc_to_file_header must record pc2fh_tramp_end"
assert "pc2fh_tramp_end" in sync_block, "iat-sync .text skip must consult pc2fh_tramp_end"

harness = f"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t UINT;
typedef uintptr_t ULONG_PTR;
#define dprintf(fd, ...) do {{ }} while (0)
#define ERR(...) do {{ }} while (0)
static void sys_icache_invalidate( void *addr, size_t len ) {{ (void)addr; (void)len; }}

{struct_def}
static struct ios_jit_mapping ios_jit_mappings[IOS_JIT_MAX_MAPPINGS];
static int ios_jit_mapping_count = 0;

static void *ios_jit_rx_base_global;
static void *ios_jit_rw_base_global;
static size_t ios_jit_pool_size_global;

void *ios_jit_reverse_translate_addr( const void *addr ) {{ return (void *)addr; }}
void *ios_jit_translate_addr( void *addr ) {{
    uintptr_t a = (uintptr_t)addr;
    for (int i = 0; i < ios_jit_mapping_count; i++) {{
        uintptr_t pe = (uintptr_t)ios_jit_mappings[i].pe_base;
        if (a >= pe && a < pe + ios_jit_mappings[i].size)
            return (char *)ios_jit_mappings[i].jit_base + (a - pe);
    }}
    return addr;
}}

{patch_fn}

static void run_iat_sync_copy( int idx, uintptr_t pe_start, char *base, size_t size, char *jit_rw_dest ) {{
    uintptr_t rgn_start = (uintptr_t)base;
    uintptr_t rgn_end   = rgn_start + size;
{sync_block}
}}

static void build_synthetic_ntdll( unsigned char *pe, size_t img_size ) {{
    memset( pe, 0, img_size );
    uint32_t e_lfanew = 0x80;
    memcpy( pe + 0x3c, &e_lfanew, 4 );
    uint16_t nsec = 2, optsz = 0xf0;
    memcpy( pe + e_lfanew + 6, &nsec, 2 );
    memcpy( pe + e_lfanew + 20, &optsz, 2 );
    uint32_t soi = (uint32_t)img_size;
    memcpy( pe + e_lfanew + 24 + 56, &soi, 4 );

    unsigned char *sh = pe + e_lfanew + 24 + optsz;
    /* Section 0: .text va=0x10000 vsz=0x89d45 (exact Wine 12 ntdll.dll geometry) */
    uint32_t vs0 = 0x89d45, va0 = 0x10000;
    memcpy( sh + 8, &vs0, 4 );
    memcpy( sh + 12, &va0, 4 );
    /* Section 1: .hexpthk va=0xa0000 vsz=0x3530 */
    uint32_t vs1 = 0x3530, va1 = 0xa0000;
    memcpy( sh + 40 + 8, &vs1, 4 );
    memcpy( sh + 40 + 12, &va1, 4 );

    /* Fill .text tail padding [0x99d45..0x9c000) with 0xCC just like PE on disk */
    memset( pe + 0x99d45, 0xCC, 0x9c000 - 0x99d45 );

    /* RtlPcToFileHeader export FFS thunk at 0xa0100 jumping to body at 0x36ce8 */
    static const unsigned char ffs[10] = {{ 0x48,0x8b,0xc4,0x48,0x89,0x58,0x20,0x55,0x5d,0xe9 }};
    uint32_t exp_rva = 0xa0100, body_rva = 0x36ce8;
    int32_t rel = (int32_t)((int64_t)body_rva - (int64_t)(exp_rva + 14));
    memcpy( pe + exp_rva, ffs, sizeof(ffs) );
    memcpy( pe + exp_rva + 10, &rel, 4 );

    /* Expected ARM64EC prologue at body_rva */
    uint32_t pro[3] = {{ 0xa9be53f3u, 0xa9017bf5u, 0xaa0003f4u }};
    memcpy( pe + body_rva, pro, sizeof(pro) );
}}

int main( void ) {{
    const size_t img_size = 0x160000;
    unsigned char *pe = calloc( 1, img_size );
    unsigned char *pool = calloc( 1, img_size + 0x10000 );
    assert( pe && pool );
    build_synthetic_ntdll( pe, img_size );
    memcpy( pool + 0x4000, pe, img_size );

    ios_jit_rx_base_global = pool;
    ios_jit_rw_base_global = pool;   /* RX == RW in host test */
    ios_jit_pool_size_global = img_size + 0x10000;

    ios_jit_mapping_count = 1;
    ios_jit_mappings[0].pe_base = pe;
    ios_jit_mappings[0].jit_base = pool + 0x4000;
    ios_jit_mappings[0].size = img_size;
    ios_jit_mappings[0].text_offset = 0x10000;
    ios_jit_mappings[0].text_size = 0x89d45;
    ios_jit_mappings[0].pc2fh_tramp_end = 0;

    /* 1. Patch RtlPcToFileHeader */
    int rc = ios_patch_rtl_pc_to_file_header( pe, pe + 0xa0100 );
    assert( rc == 1 );
    assert( ios_jit_mappings[0].pc2fh_tramp_end == 0x99d80 );

    unsigned char saved_tramp[32];
    memcpy( saved_tramp, pool + 0x4000 + 0x99d60, 32 );
    /* Verify trampoline is NOT 0xCC padding and ends with reverse-translate fn ptr */
    uint32_t first_insn = 0;
    memcpy( &first_insn, saved_tramp, 4 );
    assert( first_insn == 0xa9bf7be1u );

    /* 2. Idempotent second call keeps pc2fh_tramp_end intact */
    ios_jit_mappings[0].pc2fh_tramp_end = 0;
    rc = ios_patch_rtl_pc_to_file_header( pe, pe + 0xa0100 );
    assert( rc == 0 );
    assert( ios_jit_mappings[0].pc2fh_tramp_end == 0x99d80 );

    /* 3. Replay Spider-Man 2 8V6R84: VirtualProtect on NtQueryFullAttributesFile (0x993a0)
     *    rounds to 16 KB host page [0x98000, 0x9c000). PE still has 0xCC at 0x99d60! */
    pe[0x99e00] = 0x5A;   /* sentinel byte past trampoline inside same page */
    run_iat_sync_copy( 0, (uintptr_t)pe, (char *)pe + 0x98000, 0x4000, (char *)pool + 0x4000 + 0x98000 );
    assert( memcmp( pool + 0x4000 + 0x99d60, saved_tramp, 32 ) == 0 );
    assert( pool[0x4000 + 0x99e00] == 0x5A );

    /* 4. Unpatched DLL (pc2fh_tramp_end == 0) keeps exact original copy past text_size */
    ios_jit_mappings[0].pc2fh_tramp_end = 0;
    run_iat_sync_copy( 0, (uintptr_t)pe, (char *)pe + 0x98000, 0x4000, (char *)pool + 0x4000 + 0x98000 );
    assert( pool[0x4000 + 0x99d60] == 0xCC );

    free( pe );
    free( pool );
    printf( "PASS: [pc2fh] trampoline preserved across iat-sync on .text tail page\\n" );
    return 0;
}}
"""

cc = shutil.which("clang") or shutil.which("cc")
if not cc:
    sys.exit("check-pc2fh-iat-sync: no C compiler")

with tempfile.TemporaryDirectory(prefix="madeira-pc2fh-sync-") as td:
    src = Path(td) / "check.c"
    exe = Path(td) / "check"
    src.write_text(harness, encoding="utf-8")
    cmd = [cc, "-Wall", "-Wextra", "-Werror", "-O1", "-fsanitize=address,undefined", str(src), "-o", str(exe)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        # Fallback without ASan if unavailable
        cmd = [cc, "-Wall", "-Wextra", "-Werror", "-O1", str(src), "-o", str(exe)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr)
            sys.exit(r.returncode)
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    print(run.stdout.strip())
