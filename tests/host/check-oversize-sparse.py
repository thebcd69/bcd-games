#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""bcd.cfg oversize-reserve-sparse = 1: sparse oversized reserves (build/ntdll-unix/ios_oversize_sparse.h, the glue in virtual_ios.c).

A UE5 Shipping game reserves one unhinted 48 GiB block and commits each of its binned allocator's pools at base + k GiB. oversize-reserve = 1
served it with 15 GiB real at its start, so the first commit of pool 15 failed (c0000019) and the game waited with no window. With the key, the
block gets a real head at every stride (1024 MB, 256 MB heads, halved down to 16 MB where the whole head is not free) and a view for every
commit where the address space is free.

  1. ios_oversize_sparse.h compiled on the host (it needs no Wine header): the MB sizes (default, clamps), the head count (48 GiB / 1 GiB = 48,
     too many heads = not served), a head's range (clipped to the reserve, the map's end and 64 KB) and its largest free size, the base picked
     in a model of the iOS 27 band of the logs (JIT alias and furniture at the bottom, the emulator's return sentinel page, the images under
     0x7200000000): the whole reserve below the emulator's arena, so with its 16 GB arena at 0x7c00000000 there is no base, and with the key's
     8 GB arena at 0x7e00000000 the base is 0x7200000000 with 48 of 48 heads at full size; a 32-bit window still held costs 4 strides; with no
     free first head anywhere, none; the view grown for a commit (to the grain, held by the views around it, the reserve and the map's end;
     refused where its 64 KB block is not free); and which commits inside a foreign view are refused (only the stride's next step: build 1005
     refused the emulator's own call-ret stack in a stride without a head, and the game ended);
  2. the source: the key is read with oversize-reserve on; the reserve path tries the sparse placement first and falls back to the paths
     without the key; every hook is gated by ios_osp_live_n; the commit hook sees commits only (MEM_COMMIT without MEM_RESERVE); the decommit
     and release hooks follow the soft-pool and unity-va ones; the arena guard lets the reserve's own views through; heads and growth views are
     made only on free address space (views, 32-bit windows, soft pools, the emulator's arena, thin and fixed-only areas, and the kernel's own
     mappings outside Wine's reserved areas); the reserve is placed below the emulator's arena after exited 32-bit windows are reclaimed; with
     the key the arena is the top 8 GB of the map (ios_osp_hold_arena, ios_reserve_fex_arena's first step), never without it.
Needs python3 and a C compiler (the host run is skipped without one).
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

R = Path(__file__).resolve().parents[2]
src = (R / "build/ntdll-unix/virtual_ios.c").read_text(encoding="utf-8")
hdr_path = R / "build/ntdll-unix/ios_oversize_sparse.h"
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("  " + str(detail)) if detail and not cond else ""))
    ok = ok and bool(cond)


harness = r'''
#include <stdio.h>
#include <stdint.h>
#include "ios_oversize_sparse.h"

#define GiB (1ULL << 30)
#define MiB (1ULL << 20)

struct model { unsigned n; uint64_t lo[16], hi[16]; };

static int model_free( void *ctx, uint64_t lo, uint64_t len )
{
    struct model *m = ctx;
    unsigned i;
    for (i = 0; i < m->n; i++) if (m->lo[i] < lo + len && m->hi[i] > lo) return 0;
    return 1;
}

static void add( struct model *m, uint64_t lo, uint64_t hi ) { m->lo[m->n] = lo; m->hi[m->n++] = hi; }

int main( void )
{
    uint64_t lo = 0, hi = 0, b, gb = 0, ge = 0, f, end = 0x8000000000ULL, band = 0x7000000000ULL, full = 0xc00000000ULL;
    unsigned s, w;
    int r;
    struct model m = { 0 };

    printf( "mb %llu %llu %llu %llu\n", (unsigned long long)(ios_osp_mb( 0, 256, 16, 16384 ) >> 20),
            (unsigned long long)(ios_osp_mb( 8, 256, 16, 16384 ) >> 20), (unsigned long long)(ios_osp_mb( 99999, 256, 16, 16384 ) >> 20),
            (unsigned long long)(ios_osp_mb( 1024, 1024, 64, 65536 ) >> 20) );
    printf( "count %u %u %u %u\n", ios_osp_head_count( full, GiB ), ios_osp_head_count( full + 1, GiB ), ios_osp_head_count( 0, GiB ),
            ios_osp_head_count( 1024 * GiB, GiB ) );
    r = ios_osp_head_range( 0x7400000000ULL, full, GiB, 256 * MiB, 0, end, &lo, &hi );
    printf( "head0 %d %llx %llx\n", r, (unsigned long long)lo, (unsigned long long)hi );
    r = ios_osp_head_range( 0x7400000000ULL, full, GiB, 256 * MiB, 47, end, &lo, &hi );
    printf( "head47 %d %llx %llx\n", r, (unsigned long long)lo, (unsigned long long)hi );
    r = ios_osp_head_range( 0x7400000000ULL, full, GiB, 256 * MiB, 48, end, &lo, &hi );
    printf( "head48 %d\n", r );
    r = ios_osp_head_range( 0x7440000000ULL, full, GiB, 256 * MiB, 47, end, &lo, &hi );   /* starts at the map's end */
    printf( "headpast %d\n", r );
    r = ios_osp_head_range( 0x7430000000ULL, full, GiB, 256 * MiB, 47, end, &lo, &hi );   /* 0x7ff0000000 + 256 MB runs past it */
    printf( "headclip %d %llx\n", r, (unsigned long long)hi );

    /* the iOS 27 band of the first device run: JIT pool alias and Wine's furniture, the images and TEBs under 0x7200000000, the arena's first 2 GB */
    add( &m, 0x7000000000ULL, 0x7040000000ULL );
    add( &m, 0x71f37c0000ULL, 0x7200000000ULL );
    add( &m, 0x7c00000000ULL, 0x7c80000000ULL );
    /* with the 16 GB arena at 0x7c00000000 the whole reserve must lie below it: only 0x7000000000 is left, and its first head is the furniture */
    b = ios_osp_pick_base( band, 0x7c00000000ULL, full, GiB, 256 * MiB, 16 * MiB, model_free, &m, &s, &w );
    printf( "arena16 %llx %u %u\n", (unsigned long long)b, s, w );
    /* head 32 of a base at 0x73fc000000 starts 64 MB under the arena's fill: halved to 64 MB */
    f = ios_osp_head_fit( 0x73fc000000ULL, full, GiB, 256 * MiB, 16 * MiB, 32, end, model_free, &m, &lo, &hi );
    printf( "fit %llx %llx %llx\n", (unsigned long long)f, (unsigned long long)lo, (unsigned long long)hi );
    f = ios_osp_head_fit( 0x7400000000ULL, full, GiB, 256 * MiB, 16 * MiB, 32, end, model_free, &m, &lo, &hi );
    printf( "nofit %llx\n", (unsigned long long)f );

    /* the key's layout: the arena is the top 8 GB, so the band ends at 0x7e00000000; the furniture, the emulator's return sentinel page at
     * 0x70ffff0000 and the 64-bit images and TEBs in [0x71e0000000, 0x7200000000) */
    m.n = 0;
    add( &m, 0x7000000000ULL, 0x7040000000ULL );
    add( &m, 0x70ffff0000ULL, 0x70ffff4000ULL );
    add( &m, 0x71e0000000ULL, 0x7200000000ULL );
    b = ios_osp_pick_base( band, 0x7e00000000ULL, full, GiB, 256 * MiB, 16 * MiB, model_free, &m, &s, &w );
    printf( "arena8 %llx %u %u %d\n", (unsigned long long)b, s, w, b + full <= 0x7e00000000ULL );

    /* a 32-bit window (4 GB and its guard page) still held at 0x7200000000: it costs any lattice 4 strides */
    add( &m, 0x7200000000ULL, 0x7300004000ULL );
    b = ios_osp_pick_base( band, 0x7e00000000ULL, full, GiB, 256 * MiB, 16 * MiB, model_free, &m, &s, &w );
    printf( "wow %llx %u %u %d\n", (unsigned long long)b, s, w, model_free( &m, b, 16 * MiB ) );

    /* nothing free at all */
    m.n = 0;
    add( &m, band, end );
    b = ios_osp_pick_base( band, end, full, GiB, 256 * MiB, 16 * MiB, model_free, &m, &s, &w );
    printf( "none %llx %u\n", (unsigned long long)b, s );
    b = ios_osp_pick_base( band, end, 80 * GiB, GiB, 256 * MiB, 16 * MiB, model_free, &m, &s, &w );
    printf( "toobig %llx\n", (unsigned long long)b );
    printf( "foreign %d %d %d %d %d %d\n", ios_osp_refuse_foreign( 0, 0, 1 ), ios_osp_refuse_foreign( 0x100000, 0x200000, 1 ),
            ios_osp_refuse_foreign( 0x200000, 0x200000, 1 ), ios_osp_refuse_foreign( 0x100000, 0, 0 ), ios_osp_refuse_foreign( 0x100000, 0x10000, 0 ),
            ios_osp_refuse_foreign( 0, 0, 0 ) );

    /* growth: a commit of 64 KB at pool 15 of a reserve at 0x73f0000000, nothing around it */
    b = 0x73f0000000ULL;
    r = ios_osp_grow_range( b + 15 * GiB, b + 15 * GiB + 0x10000, 0, b + full, b, b + full, end, 32 * MiB, &gb, &ge );
    printf( "grow %d %llx %llx\n", r, (unsigned long long)gb, (unsigned long long)ge );
    /* the head below ends at the commit and a view of the program lies 8 MB above it: the view is held between them */
    r = ios_osp_grow_range( b + 15 * GiB + 256 * MiB, b + 15 * GiB + 256 * MiB + 0x4000, b + 15 * GiB + 256 * MiB, b + 15 * GiB + 264 * MiB,
                            b, b + full, end, 32 * MiB, &gb, &ge );
    printf( "between %d %llx %llx\n", r, (unsigned long long)gb, (unsigned long long)ge );
    /* a commit in the middle of a 64 KB block whose start a foreign view holds: refused */
    r = ios_osp_grow_range( b + 0x14000, b + 0x18000, b + 0x13000, b + full, b, b + full, end, 32 * MiB, &gb, &ge );
    printf( "block %d\n", r );
    /* the map's end bounds it */
    r = ios_osp_grow_range( end - 0x20000, end - 0x10000, 0, 0x8100000000ULL, 0x7400000000ULL, 0x8100000000ULL, end, 32 * MiB, &gb, &ge );
    printf( "mapend %d %llx\n", r, (unsigned long long)ge );
    r = ios_osp_grow_range( end, end + 0x10000, 0, 0x8100000000ULL, 0x7400000000ULL, 0x8100000000ULL, end, 32 * MiB, &gb, &ge );
    printf( "pastend %d\n", r );
    r = ios_osp_grow_range( b, b, 0, b + full, b, b + full, end, 32 * MiB, &gb, &ge );
    printf( "empty %d\n", r );
    return 0;
}
'''

cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
if not cc:
    print("SKIP host run: no C compiler")
else:
    with tempfile.TemporaryDirectory() as d:
        c = Path(d) / "osp.c"
        exe = Path(d) / ("osp.exe" if os.name == "nt" else "osp")
        c.write_text(harness)
        r = subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(hdr_path.parent), "-o", str(exe), str(c)],
                           capture_output=True, text=True)
        check("ios_oversize_sparse.h compiles on the host with -Wall -Wextra -Werror", r.returncode == 0, r.stderr[-800:])
        if r.returncode == 0:
            out = {}
            for line in subprocess.run([str(exe)], capture_output=True, text=True).stdout.splitlines():
                k, _, v = line.partition(" ")
                out[k] = v.strip()
            check("sizes: 0 is the default, a value under or over the range is clamped", out.get("mb") == "256 16 16384 1024", out.get("mb"))
            check("48 GiB at 1 GiB is 48 heads, one byte more 49; nothing and 1024 heads are not served", out.get("count") == "48 49 0 0", out.get("count"))
            check("head 0 of a reserve at 0x7400000000 is its first 256 MB", out.get("head0") == "1 7400000000 7410000000", out.get("head0"))
            check("head 47 is the stride's first 256 MB 47 GiB up", out.get("head47") == "1 7fc0000000 7fd0000000", out.get("head47"))
            check("there is no head 48", out.get("head48") == "0", out.get("head48"))
            check("a head that starts at the map's end is none", out.get("headpast") == "0", out.get("headpast"))
            check("a head that runs past the map's end is clipped to it", out.get("headclip") == "1 8000000000", out.get("headclip"))
            check("with the 16 GB arena the whole reserve must lie below 0x7c00000000: no base (its only one, 0x7000000000, is the furniture)",
                  out.get("arena16") == "0 0 0", out.get("arena16"))
            check("a head that is not free whole is halved: 64 MB under the arena's fill", out.get("fit") == "4000000 7bfc000000 7c00000000", out.get("fit"))
            check("a head whose start is taken is not held at any size", out.get("nofit") == "0", out.get("nofit"))
            check("with the key's 8 GB arena: base 0x7200000000, 48 of 48 heads at their full size, the whole reserve below 0x7e00000000",
                  out.get("arena8") == "7200000000 48 48 1", out.get("arena8"))
            wow = out.get("wow", "").split()
            check("a 32-bit window still held: it costs the lattice 4 strides (44 of 48), and the base picked has its first head free",
                  len(wow) == 4 and wow[1] == "44" and wow[3] == "1", out.get("wow"))
            check("no free first head anywhere: no base", out.get("none") == "0 0", out.get("none"))
            check("a reserve whose heads cannot fit the band: no base", out.get("toobig") == "0", out.get("toobig"))
            check("inside a foreign view: only the stride's next step is refused (a headless stride's first commit at its start too); the "
                  "emulator's commits elsewhere in a headless stride pass",
                  out.get("foreign") == "1 0 1 0 0 1", out.get("foreign"))
            check("a 64 KB commit at pool 15 gets the 32 MB around it", out.get("grow") == "1 77b0000000 77b2000000", out.get("grow"))
            check("between the head below and a view 8 MB above, the view is [head end, that view)",
                  out.get("between") == "1 77c0000000 77c0800000", out.get("between"))
            check("a commit whose 64 KB block starts in a foreign view is refused", out.get("block") == "0", out.get("block"))
            check("the map's end bounds a grown view", out.get("mapend") == "1 8000000000", out.get("mapend"))
            check("a commit at or past the map's end is refused", out.get("pastend") == "0", out.get("pastend"))
            check("an empty range is refused", out.get("empty") == "0", out.get("empty"))

# ---------------------------------------------------------------- source shape
check("virtual_ios.c includes ios_oversize_sparse.h once", src.count('#include "ios_oversize_sparse.h"') == 1)
check("the key is read once, with oversize-reserve on", src.count('madeira_cfg_bool( "oversize-reserve-sparse", 0 )') == 1 and
      "ios_oversize_real_mb() > 0 &&\n             madeira_cfg_bool( \"oversize-reserve-sparse\", 0 )" in src)
check("the three sizes are read once each",
      all(src.count('madeira_cfg_int( "%s"' % k) == 1 for k in ("oversize-sparse-stride-mb", "oversize-sparse-head-mb", "oversize-sparse-grow-mb")))
res = src[src.index("static NTSTATUS ios_oversize_reserve("):]
res = res[:res.index("\n}\n")]
check("ios_oversize_reserve tries the sparse placement before the virtual anchor and the served-in-part loop",
      "if (ios_osp_on() && !ios_osp_place( ret, size_ptr, want )) return STATUS_SUCCESS;" in res and
      res.index("ios_osp_place(") < res.index("ios_vres_place(") < res.index("for (; real >= floor; real >>= 1)"))
check("the commit hook sees only commits, only while a sparse reserve lives",
      "if (*ret && (type & MEM_COMMIT) && !(type & MEM_RESERVE) && __atomic_load_n( &ios_osp_live_n, __ATOMIC_ACQUIRE ))" in src and
      src.count("ios_osp_commit( ret, size_ptr, type, protect, &osp_status )") == 1)
check("the commit hook keeps each stride's high-water mark and refuses a foreign view at the stride's next step",
      "ios_osp_refuse_foreign( off, ios_osp[i].hw[k], ios_osp[i].held[k] )" in src and src.count("ios_osp_note_hw( i, x, e );") == 2)
check("the decommit and release hooks are gated and follow the soft-pool and unity-va hooks",
      "if (ios_osp_live_n && type == MEM_DECOMMIT && base && size && ios_osp_decommit( base, &size ))" in src and
      "if ((type & MEM_RELEASE) && ios_osp_live_n) ios_osp_released( base );" in src and
      src.index("ios_soft_decommit( base, size ))") < src.index("ios_osp_decommit( base, &size ))") and
      src.index("ios_usva_released( base );") < src.index("ios_osp_released( base );"))
check("the arena guard lets the reserve's own views through", "if (ios_osp_placing) return 0;" in src)
mk = src[src.index("static NTSTATUS ios_osp_make_view("):]
mk = mk[:mk.index("\n}\n")]
check("a head or growth view is a PAGE_NOACCESS reserve at exactly its address, tagged as ours",
      "allocate_virtual_memory( &b, &s, MEM_RESERVE, PAGE_NOACCESS, 0, 0, 0, 0 )" in mk and "v->ios_flags |= IOS_VIEW_OSP;" in mk and
      "ios_osp_placing = 1;" in mk and "ios_osp_placing = 0;" in mk)
fill = src[src.index("static NTSTATUS ios_osp_fill("):]
fill = fill[:fill.index("\n}\n")]
check("growth only on free address space: a foreign view refuses, every view made is checked free first",
      "if (!(v->ios_flags & IOS_VIEW_OSP)) return STATUS_CONFLICTING_ADDRESSES;" in fill and
      fill.count("ios_osp_range_free( NULL, gb, ge - gb )") == 2)
free_fn = src[src.index("static int ios_osp_range_free("):]
free_fn = free_fn[:free_fn.index("\n}\n")]
check("a head never goes on a view, a 32-bit window or placeholder, a soft pool, a thin or fixed-only area, or a kernel mapping",
      "find_view_range( start, len )" in free_fn and "ios_wow_window_covering( start, end )" in free_fn and
      "ios_soft[i].base" in free_fn and "area->thin_only || area->fixed_only" in free_fn and "ios_osp_host_free( start, end )" in free_fn)
flags = re.findall(r'#define (IOS_VIEW_\w+)\s+(0x[0-9a-fA-F]+)', src)
END_FN = "\n}\n"   # the end of a function in virtual_ios.c
place =src[src.index("static NTSTATUS ios_osp_place("):]
place = place[:place.index(END_FN)]
check("the whole reserve is placed below the emulator's arena, and exited 32-bit windows are reclaimed (their leftover threads ended) first",
      "band_end = ios_fex_arena_base_unix > band_lo && ios_fex_arena_base_unix < map_end ? ios_fex_arena_base_unix : map_end;" in place and
      "ios_osp_pick_base( band_lo, band_end," in place and 'ios_osp_free_idle_wow( "a sparse reserve is placed", 1 )' in place and
      "ios_wow_reap_dead_windows()" in src[src.index("static unsigned ios_osp_free_idle_wow("):src.index("static NTSTATUS ios_osp_place(")])
idle = src[src.index("static unsigned ios_osp_free_idle_wow("):src.index("static NTSTATUS ios_osp_place(")]
dead = src[src.index("int ios_teb_in_dead_window( const void *teb )"):]
dead = dead[:dead.index(END_FN)]
check("a window handed back is remembered before its range goes, and exit_thread's dead-window test still knows it (v2 device run: the game's "
      "exiting thread read a vc_redist TEB at 0x73002e0000, now a head of the reserve, and faulted)",
      idle.index("ios_wow_note_retired( base );") < idle.index("remove_reserved_area( (void *)base, size );") and
      "ios_wow_retired[i] + IOS_WOW_WINDOW_SIZE" in dead and "return !ios_wow_live_slot_for_addr( teb );" in dead and
      "if (ios_wow_addr_in_any_window( teb ) && !ios_wow_live_slot_for_addr( teb )) return 1;" in dead)
check("no head or growth view in the emulator's arena",
      "if (ios_fex_arena_base_unix && lo < ios_fex_arena_end_unix && lo + len > ios_fex_arena_base_unix) return 0;" in free_fn and
      "area->fex_only || area->thin_only || area->fixed_only" in free_fn)
hold = src[src.index("static int ios_osp_hold_arena("):]
hold = hold[:hold.index(END_FN)]
arena = src[src.index("void ios_reserve_fex_arena(void)"):]
check("with the key the emulator's arena is the top 8 GB, held natively as PROT_NONE at a fixed address; never without the key",
      "if (tried || !ios_osp_on()) return 0;" in hold and "#define IOS_OSP_ARENA_SIZE 0x200000000ULL" in src and
      "VM_FLAGS_FIXED" in hold and "PROT_NONE" in hold and
      "if (i == 0 && ios_osp_hold_arena( &addr, &size )) goto sc_arena_placed;" in arena and
      arena.index("ios_sc_pa_hold_arena( &addr, &size )") < arena.index("ios_osp_hold_arena( &addr, &size )") and
      "else if (ios_osp_arena_moved) { ios_osp_arena_moved = 0; i--; }" in arena)
check("IOS_VIEW_OSP is a view flag of its own", ("IOS_VIEW_OSP", "0x200") in flags and [v for n, v in flags].count("0x200") == 1, flags)

print("check-oversize-sparse: " + ("ok" if ok else "FAILED"))
raise SystemExit(0 if ok else 1)
