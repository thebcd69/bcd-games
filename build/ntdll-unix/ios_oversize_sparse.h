/* SPDX-License-Identifier: GPL-3.0-only
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 *
 * madeira-bcd [oversize-sparse] (bcd.cfg oversize-reserve-sparse = 1, with oversize-reserve = 1; default off, per game): the decisions of
 * virtual_ios.c's sparse oversized reserves, as pure functions so tests/host/check-oversize-sparse.py can compile this header on the host.
 *
 * WHY: a UE5 Shipping game (PUKEY GODDESS SHOT TRICK, iPad17,1, iPadOS 27, build 1005; auto-tune's ue5-reserve-served-in-part, the same
 * shape as the Dumpster Gang fixture) reserves one unhinted 48 GiB block (0xc00000000, MEM_RESERVE, PAGE_NOACCESS) at start. UE5's binned
 * allocator keeps one pool per small block size, each pool in its own 1 GiB of that block, and commits every pool from the start of its
 * 1 GiB upwards. So the commits land at base + k GiB for k = 0..47, a few MB to a few hundred MB each, across the whole 48 GiB.
 * oversize-reserve = 1 serves the block with one real stretch at its start (15 GiB in the log: [0x7404000000, 0x77c4000000)); the first
 * commit of pool 15 (base + 15 GiB) and of pool 20 (base + 20 GiB) failed with c0000019 and the game waited forever, no window.
 * A real 48 GiB range cannot be had: on iOS 27 the program's band is [0x7000000000, 0x8000000000), 64 GiB that also holds the JIT pool's
 * alias, Wine's furniture, the 32-bit windows and the emulator's 16 GiB arena.
 *
 * WHAT: the block is answered with a base, and only a HEAD of real address space is held at every stride (default 256 MB at every 1 GiB);
 * the address space between the heads holds nothing of the block. The base is picked so that as many heads as possible are free (the first
 * one always), from the top of the band down. A commit inside the block that no view holds gets a view for its range when that address
 * space is free (grown to oversize-sparse-grow-mb, kept clear of the neighbouring views), and is refused cleanly (STATUS_NO_MEMORY, a log
 * line) when it is not. A commit or decommit across two of the block's views is done view by view. The program is never handed memory
 * that another view holds, except the one case nobody can tell apart (a commit wholly inside a foreign view: its owner's own commit).
 *
 * THE EMULATOR'S ARENA (second device run, build 1005 with this key): the base picked was 0x73fc000000, so the block's top 16 GiB were the
 * emulator's own 16 GiB arena [0x7c00000000, 0x8000000000): 14 heads (3.5 GB) went into it, the emulator's call-ret stack for a new thread was
 * then refused as a "stride without a head" commit, the thread could not start and the game ended with 0xbdb2e after 4 s. Now the whole block
 * lies below the arena (ios_osp_pick_base's band_end), no head or growth view is ever made in the arena (the engine's free test), and with the
 * key the arena is the top 8 GB of the map instead of 16 (virtual_ios.c, ios_osp_hold_arena; the emulator used under 2 GB in that run), so a
 * 48 GiB block fits below it with room to choose its base. 32-bit windows whose process has ended are reclaimed before the base is picked,
 * ending their leftover threads as ios_wow_window_reserve's last resort does, since a 4 GB window costs any lattice four strides.
 */
#ifndef IOS_OVERSIZE_SPARSE_H
#define IOS_OVERSIZE_SPARSE_H

#include <stdint.h>
#include <stddef.h>

#define IOS_OSP_MAX            4                /* sparse reserves at a time */
#define IOS_OSP_HEADS_MAX      256              /* a reserve that needs more heads is not served this way */
#define IOS_OSP_GRAN           0x10000ULL       /* 64 KB: a view starts on it (Windows' allocation granularity) */
#define IOS_OSP_ALIGN          0x4000000ULL     /* 64 MB: the base candidates */
#define IOS_OSP_BAND           0x1000000000ULL  /* 64 GiB: the top of the address map the program's memory can have */
#define IOS_OSP_STRIDE_DEFAULT 1024             /* MB: UE5's binned allocator, one pool per 1 GiB */
#define IOS_OSP_HEAD_DEFAULT   256              /* MB */
#define IOS_OSP_GROW_DEFAULT   32               /* MB */

/* bcd.cfg sizes in MB: a value outside [lo, hi] is clamped to it; 0 or less (unset, not a number) is the default */
static inline uint64_t ios_osp_mb( long long v, long long dflt, long long lo, long long hi )
{
    if (v <= 0) v = dflt;
    if (v < lo) v = lo;
    if (v > hi) v = hi;
    return (uint64_t)v << 20;
}

/* how many heads a reserve of `full` bytes has at `stride`; 0 when it is not served this way */
static inline unsigned ios_osp_head_count( uint64_t full, uint64_t stride )
{
    uint64_t n;

    if (!stride || !full) return 0;
    n = (full + stride - 1) / stride;
    return n > IOS_OSP_HEADS_MAX ? 0 : (unsigned)n;
}

/* head k of a reserve [base, base + full): [base + k * stride, + head), clipped to the reserve and to the map's end, its end on 64 KB.
 * 0 when nothing of it is left. */
static inline int ios_osp_head_range( uint64_t base, uint64_t full, uint64_t stride, uint64_t head, unsigned k, uint64_t map_end,
                                      uint64_t *lo, uint64_t *hi )
{
    uint64_t l = base + (uint64_t)k * stride, h = l + head;

    if (l < base || l >= base + full || l >= map_end) return 0;
    if (h > base + full) h = base + full;
    if (h > map_end) h = map_end;
    h &= ~(IOS_OSP_GRAN - 1);
    if (h <= l) return 0;
    *lo = l;
    *hi = h;
    return 1;
}

/* is [lo, lo + len) free for a head? (the engine: no view, no 32-bit window or placeholder, no soft pool, no thin or fixed-only area) */
typedef int (*ios_osp_free_fn)( void *ctx, uint64_t lo, uint64_t len );

/* Head k at its largest free size: head, head / 2, ... down to min_head (a head that is not free whole is halved, so a stride whose start is
 * free still gets one). The size held, 0 when not even min_head is free there; [*lo, *hi) its range. */
static inline uint64_t ios_osp_head_fit( uint64_t base, uint64_t full, uint64_t stride, uint64_t head, uint64_t min_head, unsigned k,
                                         uint64_t map_end, ios_osp_free_fn is_free, void *ctx, uint64_t *lo, uint64_t *hi )
{
    uint64_t h;

    if (min_head < IOS_OSP_GRAN) min_head = IOS_OSP_GRAN;
    for (h = head; h >= min_head; h >>= 1)
        if (ios_osp_head_range( base, full, stride, h, k, map_end, lo, hi ) && *hi - *lo >= min_head && is_free( ctx, *lo, *hi - *lo ))
            return *hi - *lo;
    return 0;
}

/* The base for a reserve of `full` bytes: 64 MB aligned, the WHOLE reserve [base, base + full) inside [band_lo, band_end) (band_end is the
 * start of the emulator's arena: no address of the reserve is ever one the emulator allocates from, so no commit of the emulator's can be taken
 * for the program's or refused as one), its first head free, and as many heads as possible held (at least min_head each; then as many as
 * possible at their full size); from the top down, so the highest base wins a tie (the band's furniture grows from the bottom). 0 when no base
 * has a free first head. *held = the heads the base picked can hold, *whole = how many of them at their full size. */
static inline uint64_t ios_osp_pick_base( uint64_t band_lo, uint64_t band_end, uint64_t full, uint64_t stride, uint64_t head, uint64_t min_head,
                                          ios_osp_free_fn is_free, void *ctx, unsigned *held, unsigned *whole )
{
    unsigned n = ios_osp_head_count( full, stride ), k, best_h = 0, best_w = 0;
    uint64_t top, lo, b, best_b = 0, best_s = 0, map_end = band_end;

    if (held) *held = 0;
    if (whole) *whole = 0;
    if (min_head > head) min_head = head;
    if (!n || !min_head || band_end <= band_lo || full > band_end - band_lo) return 0;
    top = (band_end - full) & ~(IOS_OSP_ALIGN - 1);
    lo = (band_lo + IOS_OSP_ALIGN - 1) & ~(IOS_OSP_ALIGN - 1);
    for (b = top; b >= lo && b <= top; b -= IOS_OSP_ALIGN)
    {
        uint64_t hl, hh, fit;
        unsigned h = 0, w = 0;

        if (ios_osp_head_fit( b, full, stride, head, min_head, 0, map_end, is_free, ctx, &hl, &hh ))
        {
            for (k = 0; k < n; k++)
                if ((fit = ios_osp_head_fit( b, full, stride, head, min_head, k, map_end, is_free, ctx, &hl, &hh )))
                {
                    h++;
                    w += fit >= head;
                }
            if ((uint64_t)h * 1024 + w > best_s)
            {
                best_s = (uint64_t)h * 1024 + w;
                best_b = b;
                best_h = h;
                best_w = w;
                if (h == n && w == n) break;
            }
        }
        if (b < IOS_OSP_ALIGN) break;
    }
    if (held) *held = best_h;
    if (whole) *whole = best_w;
    return best_b;
}

/* What to do with a commit wholly inside a view that is not the reserve's, at offset `off` of stride k (`hw` = the highest committed end seen in
 * that stride, 0 before its first commit): 1 = refuse it (the stride's own next step: UE5 commits a pool from its start upwards, so that is the
 * program's, and it would be handed another owner's memory), 0 = pass it (that view's owner committing its own memory).
 * Build 1005 refused every commit in a stride without a head here (`head_held`, now unused): the emulator's own call-ret stack in its arena
 * was one of them, its thread could not start and the game ended (0xbdb2e) before its window. */
static inline int ios_osp_refuse_foreign( uint64_t off, uint64_t hw, int head_held )
{
    (void)head_held;
    return off == hw;
}

/* The view to make for a commit that needs the free stretch [p, q) (p page aligned, q its end) inside the reserve [rb, re):
 * [gb, ge) holds [p rounded down to 64 KB, q rounded up to 64 KB), grown to `grain` around it, and stays at or above `below_end` (the end of
 * the nearest view below p), below `above_base` (the start of the nearest view at or above q) and below the map's end.
 * 0 when no 64 KB-aligned range holds [p, q) inside those limits. */
static inline int ios_osp_grow_range( uint64_t p, uint64_t q, uint64_t below_end, uint64_t above_base, uint64_t rb, uint64_t re,
                                      uint64_t map_end, uint64_t grain, uint64_t *gb, uint64_t *ge )
{
    uint64_t lo_lim = rb > below_end ? rb : below_end, hi_lim = re, b, e;

    if (above_base < hi_lim) hi_lim = above_base;
    if (map_end < hi_lim) hi_lim = map_end;
    lo_lim = (lo_lim + IOS_OSP_GRAN - 1) & ~(IOS_OSP_GRAN - 1);
    if (q <= p) return 0;
    b = p & ~(IOS_OSP_GRAN - 1);
    e = (q + IOS_OSP_GRAN - 1) & ~(IOS_OSP_GRAN - 1);
    if (b < lo_lim || e > hi_lim || e < q) return 0;
    if (grain > IOS_OSP_GRAN && !(grain % IOS_OSP_GRAN))
    {
        uint64_t g0 = (p / grain) * grain, g1 = ((q + grain - 1) / grain) * grain;

        if (g0 < lo_lim) g0 = lo_lim;
        if (g1 > hi_lim || g1 < q) g1 = hi_lim;
        if (g0 < b) b = g0;
        if (g1 > e) e = g1 & ~(IOS_OSP_GRAN - 1);
    }
    *gb = b;
    *ge = e;
    return 1;
}

#endif /* IOS_OVERSIZE_SPARSE_H */
