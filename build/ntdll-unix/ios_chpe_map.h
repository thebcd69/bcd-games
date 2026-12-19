/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 *
 * Experimental ARM64EC detection for a readable, mapped PE image. The
 * linker can merge .a64xrm and .hexpthk into other sections. Even .text
 * can contain x64 code. Only an EC span from a checked CodeMap can be used
 * for the ARM64EC bitmap, x18 preallocation and the actual patch pass.
 */
#ifndef IOS_CHPE_MAP_H
#define IOS_CHPE_MAP_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>

enum ios_chpe_result { IOS_CHPE_LEGACY, IOS_CHPE_X64, IOS_CHPE_INVALID, IOS_CHPE_EC };
struct ios_chpe_text
{
    enum ios_chpe_result status;
    uint32_t rva, size;
};

static inline uint16_t ios_chpe_u16( const unsigned char *p )
{
    uint16_t v;
    memcpy( &v, p, sizeof(v) );
    return v;
}

static inline uint32_t ios_chpe_u32( const unsigned char *p )
{
    uint32_t v;
    memcpy( &v, p, sizeof(v) );
    return v;
}

static inline uint64_t ios_chpe_u64( const unsigned char *p )
{
    uint64_t v;
    memcpy( &v, p, sizeof(v) );
    return v;
}

static inline int ios_chpe_fits( size_t size, uint64_t rva, uint64_t bytes )
{
    return bytes && rva <= size && bytes <= size - rva;
}

/* One contiguous EC span matches the single text interval accepted by
 * ios_jit_patch_x18. Reject split EC spans, mixed 4 KiB pages and unknown
 * formats. Never fall back to marking an entire AMD64 image on this path.
 * No pointers into the source escape the scan. All PE values are LE. */
static inline struct ios_chpe_text ios_chpe_scan_ranges( int enabled, const void *view, size_t bytes,
                                                        uintptr_t source, uintptr_t rx,
                                                        uint32_t (*ranges)[2], unsigned capacity, unsigned *used )
{
    const struct ios_chpe_text legacy = { IOS_CHPE_LEGACY, 0, 0 };
    const struct ios_chpe_text x64 = { IOS_CHPE_X64, 0, 0 };
    const struct ios_chpe_text bad = { IOS_CHPE_INVALID, 0, 0 };
    const unsigned char *image = view, *opt, *sec, *cfg, *meta;
    uint32_t size, headers, dir, dir_size, map, count, i, start = 0, length = 0, end = 0;
    uint16_t opt_size, sections;
    uint64_t pointer, bases[3], meta_rva = 0;
    size_t pe, section_table;

    unsigned n = 0;
    if (used) *used = 0;
    if (!enabled) return legacy;
    if (!image || bytes < 0x40 || memcmp( image, "MZ", 2 )) return bad;
    pe = ios_chpe_u32( image + 0x3c );
    if (pe < 0x40 || !ios_chpe_fits( bytes, pe, 24 ) || memcmp( image + pe, "PE\0\0", 4 )) return bad;
    if (ios_chpe_u16( image + pe + 4 ) != 0x8664) return legacy;
    sections = ios_chpe_u16( image + pe + 6 );
    opt_size = ios_chpe_u16( image + pe + 20 );
    if (!sections || opt_size < 0xc8 || !ios_chpe_fits( bytes, pe + 24, opt_size )) return bad;
    opt = image + pe + 24;
    if (ios_chpe_u16( opt ) != 0x20b) return bad;
    size = ios_chpe_u32( opt + 56 );
    headers = ios_chpe_u32( opt + 60 );
    section_table = pe + 24 + opt_size;
    if (size > bytes || headers > size || !ios_chpe_fits( headers, section_table, 40u * sections )) return bad;
    if (ios_chpe_u32( opt + 108 ) <= 10) return x64;
    dir = ios_chpe_u32( opt + 0xc0 );
    dir_size = ios_chpe_u32( opt + 0xc4 );
    if (!dir || dir_size < 0xd0) return x64;
    if (dir < headers || !ios_chpe_fits( size, dir, dir_size )) return bad;
    cfg = image + dir;
    if (ios_chpe_u32( cfg ) < 0xd0) return x64;
    if (ios_chpe_u32( cfg ) > dir_size) return bad;
    pointer = ios_chpe_u64( cfg + 0xc8 );
    if (!pointer) return x64;

    /* The load-config slot is a VA. The CodeMap and its entries are RVAs.
     * Accept the preferred, mapped or relocated RX base by subtraction.
     * Two different in-image interpretations are ambiguous. */
    bases[0] = ios_chpe_u64( opt + 24 );
    bases[1] = source;
    bases[2] = rx;
    for (i = 0; i < 3; i++)
    {
        uint64_t off;
        if (!bases[i] || pointer < bases[i]) continue;
        off = pointer - bases[i];
        if (off < headers || !ios_chpe_fits( size, off, 12 )) continue;
        if (meta_rva && meta_rva != off) return bad;
        meta_rva = off;
    }
    if (!meta_rva || (meta_rva & 3)) return bad;
    meta = image + meta_rva;
    if (ios_chpe_u32( meta ) != 1 && ios_chpe_u32( meta ) != 2) return bad;
    map = ios_chpe_u32( meta + 4 );
    count = ios_chpe_u32( meta + 8 );
    /* LLVM can place this table at an odd RVA. Read every field with memcpy. */
    if (map < headers || count > 65536 || !ios_chpe_fits( size, map, 8ull * count )) return bad;
    for (i = 0; i < count; i++)
    {
        const unsigned char *entry = image + map + i * 8;
        uint32_t tagged = ios_chpe_u32( entry ), kind = tagged & 3;
        uint32_t rva = tagged & ~3u, len = ios_chpe_u32( entry + 4 );
        if (kind == 3 || rva < headers || rva < end || !ios_chpe_fits( size, rva, len )) return bad;
        /* BCD 2026-12-16. Publish only after the complete scan succeeded.
         * Keep ARM and EC spans separate from every x64 forwarding stub.
         * A short output buffer disables the optimization, never truncates it. */
        if (ranges && kind <= 1)
        {
            if ((len & 3) || n >= capacity) ranges = NULL;
            else { ranges[n][0] = rva; ranges[n++][1] = len; }
        }
        if (kind == 1)
        {
            if ((len & 3) || (length ? rva != start + length : (rva & 4095))) return bad;
            if (!length) start = rva;
            length += len;
        }
        else if (length && ((start + length - 1) >> 12) == (rva >> 12)) return bad;
        end = rva + len;
    }
    if (!length) return bad;

    /* An x64 run can span padding between sections. Only the selected EC
     * bytes are walked as instructions and must fit one executable section. */
    sec = image + section_table;
    for (i = 0; i < sections; i++, sec += 40)
    {
        uint32_t rva = ios_chpe_u32( sec + 12 ), len = ios_chpe_u32( sec + 8 );
        if (!(ios_chpe_u32( sec + 36 ) & 0x20000000)) continue;
        if (rva >= headers && ios_chpe_fits( size, rva, len ) && start >= rva &&
            ios_chpe_fits( len, start - rva, length ))
        {
            if (ranges && used) *used = n;
            return (struct ios_chpe_text){ IOS_CHPE_EC, start, length };
        }
    }
    return bad;
}

static inline struct ios_chpe_text ios_chpe_scan( int enabled, const void *view, size_t bytes,
                                                 uintptr_t source, uintptr_t rx )
{
    return ios_chpe_scan_ranges( enabled, view, bytes, source, rx, NULL, 0, NULL );
}

#endif /* IOS_CHPE_MAP_H */
