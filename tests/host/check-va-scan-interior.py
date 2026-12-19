#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Compare the iOS free scan with linear first fit on deterministic maps, both directions."""

from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
v = (root / "build/ntdll-unix/virtual_ios.c").read_text()


def function(prefix):
    i = v.index(prefix)
    return v[i:v.index("\n}\n", i) + 3]


mv = function("static NTSTATUS map_view( struct file_view **view_ret, void *base, size_t size,")
assert mv.index("if (base)\n    {") < mv.index("void *start = address_space_start;") < \
       mv.index("if ((ptr = map_reserved_area( start, end,") < mv.index("int mode = ios_va_interior_mode(")
assert mv.count("map_free_area_scanned(") == 1 and mv.count("ios_va_interior_report(") == 3
assert "scan->mapped = ptr;" in mv and "scan->tries = ios_va_scan_tries - tries0;" in mv
assert "ios_va_scan_tries - tries0 >= 1024" in mv
assert v.count("map_free_area_inner( base, end, size, top_down, unix_prot, align_mask, scan )") == 2
assert v.count("start, size, unix_prot, scan )") == 3
assert "align_mask, NULL );" in function("static void *map_free_area( void *base, void *end,")
assert 'compile_one "$BUILD_DIR/virtual_ios.c" "virtual"' in (root / "build/ntdll-unix/build.sh").read_text()
assert "run: python3 tests/host/check-va-scan-interior.py" in (root / ".github/workflows/build-ipa.yml").read_text()
assert 'key: "env.MADEIRA_VA_SCAN_INTERIOR"' in (root / "app/Madeira/ConfigCatalog.generated.swift").read_text()

production = "".join(function(prefix) for prefix in (
    "static int ios_jit_low_overlaps(", "static int ios_jit_pool_intersects(",
    "static ULONG_PTR ios_wow_slot_reservation(", "static ULONG_PTR ios_wow_window_covering(",
    "static kern_return_t ios_va_scan_query(", "static int ios_skip_occupied(",
    "static inline int ios_in_layerkit(", "static uintptr_t ios_va_map_floor(void)",
    "static uintptr_t ios_va_map_ceiling( int refresh )", "static int ios_va_no_region_in(",
    "static int ios_va_intersects(", "static int ios_va_interior_clear("))
production += v[v.index("/* va-interior:begin */"):v.index("/* va-interior:end */")]
production += "".join(function(prefix) for prefix in (
    "static void* try_map_free_area(", "static int ios_storm_gate(",
    "static int ios_va_interior_mode(", "static void ios_va_interior_report("))

mock = r'''
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WINE_IOS 1
#define MAP_FAILED ((void *)-1)
#define ROUND_ADDR(a,m) ((void *)((uintptr_t)(a) & ~(uintptr_t)(m)))
#define ERR(...) ((void)0)
#define TRACE(...) ((void)0)
static char line[640];
#define dprintf(fd,...) snprintf(line,sizeof(line),__VA_ARGS__)
typedef int NTSTATUS;
typedef uintptr_t ULONG_PTR;
#define MEM_RESERVE 0x2000u
#define MEM_COMMIT 0x1000u
#define MEM_TOP_DOWN 0x100000u
#define SEC_IMAGE 0x1000000u
#define SEC_FILE 0x800000u
#define VPROT_EXEC 4
#define VPROT_ARM64EC 256
#define VPROT_SYSTEM 512
#define VPROT_PLACEHOLDER 1024
#define VPROT_FREE_PLACEHOLDER 2048
static int ios_alloc_ec_code, ios_exe_win_state, ios_layerkit_enforce = 1;
static uintptr_t ios_exe_win_base, ios_exe_win_size;
static unsigned long long ios_layerkit_lo, ios_layerkit_hi;
static uintptr_t ios_fex_arena_base_unix, ios_fex_arena_end_unix, ios_jumbo_hold_base, ios_jumbo_hold_size;
static uintptr_t IOS_CAGE_BASE, IOS_CAGE_REAL_SIZE;
static int ios_cage_holdback_live, ios_cage_window_tail_live;
static unsigned ios_soft_n, ios_wow_window_count, ios_wow_placeholder_count;
static struct { uintptr_t base, size; } ios_soft[1];
struct ios_wow_window { uintptr_t base; int guard_owned; };
static struct ios_wow_window ios_wow_windows[1], ios_wow_placeholders[1];
#define IOS_WOW_WINDOW_SIZE (1ull << 32)
#define ios_wow_guard_size() 0x4000
struct reserved_area { void *base; size_t size; };
static struct reserved_area areas[2];
static unsigned nr;
#define LIST_FOR_EACH_ENTRY(p,l,t,f) for ((p)=areas;(p)!=areas+nr;(p)++)
void *ios_jit_rx_base_global, *ios_jit_rw_base_global;
size_t ios_jit_pool_size_global, ios_jit_low_size_global;
static uintptr_t ios_jit_low_rx_global, ios_jit_low_rw_global;
static unsigned long ios_layerkit_skips;
static unsigned ios_va_scan_tries, ios_va_scan_skips, ios_va_scan_below_floor, ios_va_scan_above_ceiling;
static void *ios_scan_fail_addr;
static int ios_scan_fail_errno;
#define ios_af_set(...) ((void)0)

typedef uintptr_t mach_vm_address_t, mach_vm_size_t;
typedef unsigned mach_port_t, mach_msg_type_number_t;
typedef int kern_return_t;
typedef int *task_info_t, *vm_region_info_t;
typedef struct { uintptr_t min_address, max_address; } task_vm_info_data_t;
typedef struct { unsigned padding; } vm_region_basic_info_data_64_t;
#define TASK_VM_INFO 22
#define TASK_VM_INFO_COUNT 1
#define VM_REGION_BASIC_INFO_64 9
#define VM_REGION_BASIC_INFO_COUNT_64 4
#define KERN_SUCCESS 0
#define KERN_INVALID_ADDRESS 1
#define MACH_PORT_NULL 0
#define MACH_PORT_VALID(p) ((p) && (p)!=~0u)
#define mach_task_self() 1
#define LOW 0x100000000ull
#define HIGH 0x900000000ull
static int task_info(int t,int f,task_info_t out,mach_msg_type_number_t *n)
{
    task_vm_info_data_t *p = (void *)out;
    p->min_address = LOW;
    p->max_address = HIGH;
    return 0;
}
static struct { uintptr_t lo, hi; } blocks[24];
static unsigned nblocks, asked, attempts, issued, released, outstanding, fault;
static uintptr_t second_try;
static unsigned next_block(uintptr_t a)
{
    unsigned i = 0;
    while (i < nblocks && blocks[i].hi <= a) i++;
    return i;
}
static void mach_port_deallocate(int task, mach_port_t port)
{
    assert(outstanding && port == outstanding);
    released++;
    outstanding = 0;
    errno = EBADF;
}
static int mach_vm_region(int t,mach_vm_address_t *p,mach_vm_size_t *n,int flavor,
                         vm_region_info_t info,mach_msg_type_number_t *count,mach_port_t *obj)
{
    unsigned i = next_block(*p);
    assert(!outstanding && !*obj && *count == VM_REGION_BASIC_INFO_COUNT_64);
    asked++;
    if (asked % 5 == 0) *obj = ~0u;
    else if (asked % 7 != 0) *obj = outstanding = ++issued;
    errno = EINVAL;
    if (i == nblocks || (fault == 1 && asked == 2)) return KERN_INVALID_ADDRESS;
    *p = blocks[i].lo;
    *n = blocks[i].hi - blocks[i].lo;
    if (asked == 2 && fault == 2) (*n)++;
    if (asked == 2 && fault == 3) (*count)--;
    if (asked == 1 && fault == 4) *n = UINTPTR_MAX;
    return KERN_SUCCESS;
}
static void *anon_mmap_tryfixed(void *addr, size_t len, int prot, int flags)
{
    uintptr_t a = (uintptr_t)addr;
    unsigned i = next_block(a);
    if (++attempts == 2) second_try = a;
    if (a < LOW || a + len > HIGH || fault == 5) errno = ENOMEM;
    else if (i < nblocks && blocks[i].lo < a + len) errno = EEXIST;
    else return addr;
    return MAP_FAILED;
}
'''

checks = r'''
struct result {
    struct ios_va_scan scan;
    uintptr_t found, first;
    unsigned tries, skips, actual, queries;
    int first_errno, last_errno;
};
static struct result run(uintptr_t lo, uintptr_t hi, size_t size, uintptr_t g, int dir, int mode)
{
    struct result r = {.scan.mode = mode};
    uintptr_t start = dir > 0 ? (lo+g-1)&~(g-1) : dir < 0 ? (hi-size)&~(g-1) : lo;
    ios_va_scan_tries = ios_va_scan_skips = ios_va_scan_below_floor = ios_va_scan_above_ceiling = 0;
    asked = issued = released = attempts = 0;
    second_try = 0;
    ios_scan_fail_addr = NULL;
    ios_scan_fail_errno = errno = 0;
    r.found = (uintptr_t)try_map_free_area((void *)lo, (void *)hi, dir*(ptrdiff_t)g,
                                          (void *)start, size, 0, mode ? &r.scan : NULL);
    r.first = (uintptr_t)ios_scan_fail_addr;
    r.first_errno = ios_scan_fail_errno;
    r.last_errno = r.found ? 0 : errno;
    r.tries = ios_va_scan_tries;
    r.skips = ios_va_scan_skips;
    r.actual = attempts;
    r.queries = asked;
    assert(!outstanding && issued == released);
    if (mode) assert(r.scan.attempts == attempts && r.scan.queries == asked);
    return r;
}
/* Independent first-fit oracle. Test every aligned candidate and every region. */
static uintptr_t linear(uintptr_t lo, uintptr_t hi, size_t size, uintptr_t g, int dir)
{
    uintptr_t last = 0;
    for (uintptr_t a = (lo+g-1)&~(g-1); a+size <= hi; a+=g) {
        if (a < LOW || a+size > HIGH) continue;
        unsigned i = 0;
        while (i < nblocks && (blocks[i].lo >= a+size || a >= blocks[i].hi)) i++;
        if (i == nblocks) { last = a; if (dir > 0) break; }
    }
    return last;
}
static unsigned scans, improved[2];
static void compare(uintptr_t lo, uintptr_t hi, size_t size, uintptr_t g, int dir)
{
    struct result r[3];
    uintptr_t ref = linear(lo, hi, size, g, dir);
    for (int m = 0; m < 3; m++) {
        r[m] = run(lo, hi, size, g, dir, m);
        assert(r[m].found == ref && r[m].first == r[0].first && r[m].first_errno == r[0].first_errno);
        assert(r[m].tries == r[0].tries && r[m].skips == r[0].skips && r[m].last_errno == r[0].last_errno);
    }
    assert(r[0].actual == r[1].actual && r[1].actual == r[2].actual + r[2].scan.refused);
    assert(r[1].scan.refused == r[2].scan.refused && r[1].scan.distance == r[2].scan.distance);
    assert(r[1].scan.proposals == r[2].scan.proposals && r[1].scan.proposed == r[2].scan.proposed);
    if (r[0].actual > r[2].actual) {
        assert(r[0].queries + r[2].scan.proposals + r[2].scan.unconfirmed == r[2].queries + r[2].scan.refused);
        improved[dir > 0]++;
    }
    scans++;
}
static unsigned rnd(unsigned n)
{
    static uint64_t x = 0x41fac71;
    x = x*6364136223846793005ull + 1;
    return (x >> 32) % n;
}
static void random_maps(void)
{
    const uintptr_t page = 0x4000;
    for (int k = 0; k < 12000; k++) {
        uintptr_t lo = LOW + rnd(48)*page, hi = lo + (40+rnd(768))*page;
        uintptr_t a = LOW, g = page << rnd(5), size = (1+rnd(160))*page;
        nblocks = rnd(24);
        for (unsigned i = 0; i < nblocks; i++) {
            blocks[i].lo = a + rnd(64)*page;
            a = blocks[i].hi = blocks[i].lo + (1+rnd(60))*page;
        }
        compare(lo,hi,size,g,1);
        compare(lo,hi,size,g,-1);
    }
    assert(improved[0] > 100 && improved[1] > 100);
    printf("first fit %u scans, fewer calls in %u down and %u up\n", scans, improved[0], improved[1]);
}
static void boundaries(void)
{
    struct ios_va_scan s = {.mode=2};
    uintptr_t shadow = 0;
    void *out = NULL;
    const uintptr_t a = LOW + 0x100000, m = UINTPTR_MAX;
#define NO(start,n,g,down,b,len) assert(!ios_va_try_interior(&s,0,m,start,n,g,down,b,len,&shadow,&out))
    NO(a,0,4,0,a+4,1);
    NO(a,64,0,0,a+4,1);
    NO(a,64,3,0,a+4,1);
    NO(a+1,64,4,0,a+4,1);
    NO(a,64,4,0,a+4,0);
    NO(a,64,4,0,a+64,1);
    NO(a,64,4,0,a-1,1);
    NO(4,64,4,1,16,1);
    NO(m-63,128,8,0,m-31,1);
    NO(m-127,64,8,0,m-95,128);
    NO(m-127,64,8,0,m-95,94);
    assert(!s.queries && !s.proposals && !out && !shadow);
    assert(!try_map_free_area((void *)a,(void *)HIGH,PTRDIFF_MIN,(void *)a,16,0,&s));
    assert(!try_map_free_area((void *)a,(void *)HIGH,4,(void *)a,0,0,&s));
    assert(!try_map_free_area((void *)a,(void *)m,4,(void *)(m-7),16,0,&s));
    assert(!s.attempts);
    uintptr_t lo = a, hi = a+128;
    nr = 1;
    areas[0] = (struct reserved_area){(void *)(lo+24),4};
    assert(!ios_va_interior_clear(lo,hi));
    areas[0] = (struct reserved_area){(void *)(lo-16),16};
    assert(ios_va_interior_clear(lo,hi));
    nr = 2;
    areas[1] = (struct reserved_area){(void *)hi,16};
    assert(ios_va_interior_clear(lo,hi));
    nr = 0;
    ios_exe_win_base = lo+4; ios_exe_win_size = 24;
    assert(!ios_va_interior_clear(lo,hi)); ios_exe_win_base = 0;
    ios_layerkit_lo = lo+4; ios_layerkit_hi = hi;
    assert(!ios_va_interior_clear(lo,hi)); ios_layerkit_hi = 0;
    ios_jit_pool_size_global = 8;
    ios_jit_rx_base_global = (void *)(lo+4);
    assert(!ios_va_interior_clear(lo,hi)); ios_jit_rx_base_global = NULL;
    ios_jit_rw_base_global = (void *)(lo+4);
    assert(!ios_va_interior_clear(lo,hi));
    ios_jit_rw_base_global = (void *)(hi+64);
    ios_jit_low_size_global = 8; ios_jit_low_rx_global = lo+4; ios_jit_low_rw_global = hi+16;
    assert(!ios_va_interior_clear(lo,hi)); ios_jit_low_rx_global = 0;
    ios_jit_low_rw_global = lo-32;
    assert(!ios_va_interior_clear(lo,hi));
    ios_jit_low_size_global = ios_jit_pool_size_global = 0;
    ios_wow_window_count = 1; ios_wow_windows[0].base = lo+4;
    assert(!ios_va_interior_clear(lo,hi)); ios_wow_window_count = 0;
    ios_wow_placeholder_count = 1; ios_wow_placeholders[0].base = lo+4;
    assert(!ios_va_interior_clear(lo,hi)); ios_wow_placeholder_count = 0;
    ios_fex_arena_base_unix = lo+4; ios_fex_arena_end_unix = hi;
    assert(!ios_va_interior_clear(lo,hi)); ios_fex_arena_end_unix = 0;
    ios_jumbo_hold_base = lo+4; ios_jumbo_hold_size = 8;
    assert(!ios_va_interior_clear(lo,hi)); ios_jumbo_hold_size = 0;
    IOS_CAGE_BASE = lo+4; IOS_CAGE_REAL_SIZE = 8; ios_cage_window_tail_live = 1;
    assert(!ios_va_interior_clear(lo,hi)); ios_cage_window_tail_live = 0;
    ios_soft_n = 1; ios_soft[0].base = lo+4; ios_soft[0].size = 8;
    assert(!ios_va_interior_clear(lo,hi)); ios_soft_n = 0;
    assert(ios_va_interior_clear(lo,hi));
}
static void modes(void)
{
    const char *key = "MADEIRA_VA_SCAN_INTERIOR";
    const char *bad[] = {"", "0", "1x", " 1", "true", "3", "22"};
    unsetenv(key);
    assert(!ios_va_interior_mode(MEM_RESERVE,0,0,0));
    for (unsigned i = 0; i < sizeof(bad)/sizeof(*bad); i++) {
        setenv(key,bad[i],1);
        assert(!ios_va_interior_mode(MEM_RESERVE,0,0,0));
    }
    setenv(key,"1",1);
    assert(ios_va_interior_mode(MEM_RESERVE,0,0,0)==1);
    setenv(key,"2",1);
    assert(ios_va_interior_mode(MEM_RESERVE|MEM_COMMIT|MEM_TOP_DOWN,0,0,0)==2);
    assert(!ios_va_interior_mode(MEM_COMMIT,0,0,0));
    assert(!ios_va_interior_mode(MEM_RESERVE,SEC_IMAGE,0,0));
    assert(!ios_va_interior_mode(MEM_RESERVE,VPROT_EXEC,0,0));
    assert(!ios_va_interior_mode(MEM_RESERVE,VPROT_PLACEHOLDER,0,0));
    assert(!ios_va_interior_mode(MEM_RESERVE,0,1,0));
    assert(!ios_va_interior_mode(MEM_RESERVE,0,0,1));
    ios_alloc_ec_code=1;
    assert(!ios_va_interior_mode(MEM_RESERVE,0,0,0));
    ios_alloc_ec_code=0;
}
int main(void)
{
    const uintptr_t mb=1<<20, g=0x10000, size=512*mb, lo=LOW+1024*mb, hi=lo+1024*mb;
    struct result a,b,c;
    modes();
    boundaries();
    nblocks=1;
    blocks[0].lo=lo+100*mb;
    blocks[0].hi=lo+300*mb;
    compare(lo,hi,size,g,1);
    a=run(lo,hi,size,g,1,0);
    b=run(lo,hi,size,g,1,1);
    c=run(lo,hi,size,g,1,2);
    assert(a.actual == 1602 && c.actual == 2 && c.found == blocks[0].hi);
    assert(a.tries == c.tries && c.tries >= 1024);
    ios_va_interior_report(&b.scan,0,(void *)b.found);
    assert(strstr(line,"would-save=1600") && strstr(line,"scan-ns=") && strstr(line,"status=00000000"));
    ios_va_interior_report(&c.scan,0,(void *)c.found);
    assert(strstr(line,"saved=1600") && strstr(line,"attempts=2 queries=2"));
    printf("512 MiB up, attempts %u -> %u, queries %u -> %u, logical failures %u\n",
           a.actual,c.actual,a.queries,c.queries,c.tries);
    for (fault=1; fault<=5; fault++) {
        c=run(lo,hi,size,g,1,2);
        assert(second_try==lo+g);
        if (fault<=3) assert(c.scan.unconfirmed == 1);
        if (fault==5) assert(!c.found && !c.scan.proposals && c.last_errno==ENOMEM);
    }
    fault=0;
    nr=1;
    areas[0]=(struct reserved_area){(void *)blocks[0].lo, g};
    c=run(lo,hi,size,g,1,2);
    assert(c.actual==a.actual && !c.scan.proposals);
    nr=0;
    c=run(lo,hi,size,g,0,2);
    assert(!c.found && c.actual==1 && !c.queries);
    blocks[0].lo=hi-300*mb;
    blocks[0].hi=hi-100*mb;
    compare(lo,hi,size,g,-1);
    a=run(lo,hi,size,g,-1,0);
    c=run(lo,hi,size,g,-1,2);
    assert(c.actual==2 && c.found==blocks[0].lo-size && a.tries==c.tries);
    printf("512 MiB down, attempts %u -> %u, queries %u -> %u, logical failures %u\n",
           a.actual,c.actual,a.queries,c.queries,c.tries);
    blocks[1]=blocks[0];
    nblocks=2;
    blocks[0].lo=hi-size-9*g;
    blocks[0].hi=blocks[0].lo+g;
    compare(lo,hi,size,g,-1);
    c=run(lo,hi,size,g,-1,2);
    assert(c.scan.unconfirmed && second_try == hi-size-g);
    random_maps();
    return 0;
}
'''

with tempfile.TemporaryDirectory() as tmp:
    source, exe = Path(tmp, "va.c"), Path(tmp, "va")
    source.write_text(mock + production + checks)
    subprocess.run(["cc", "-std=gnu11", "-O1", "-Wall", "-Werror", "-fsanitize=address,undefined",
                    "-fno-sanitize-recover=all", str(source), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
print("PASS: interior VA scan, placement, protected ranges, pressure, unconfirmed maps and Mach rights")
