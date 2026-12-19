#!/usr/bin/env python3
# Modified by BCD 2026-12-17. Exercise guarded i386 spills in the full window registry.
"""Lazy WoW64 guest windows (virtual_ios.c); no Wine runs.

Compiles the production guest-window registry and placement code against a fake address map
(stubbed task_info / mach_vm_region / fixed mmap) and checks:
  - a 64-bit-only session reserves nothing at virtual_init: no mmap, no TASK_VM_INFO query,
    not armed, and map_view's top-down bias never consults the candidate slot;
  - a 32-bit main image published by the app arms the session and reserves exactly ONE window
    ahead of time, which the main thread then adopts without another mapping;
  - on a 63 GB map each 32-bit process gets exactly one window, at most two are alive at once,
    and a third is refused cleanly with STATUS_NO_MEMORY;
  - an exited process's window is reused by the next 32-bit process without a new mapping;
  - a 40 GB map refuses the first window cleanly;
  - MADEIRA_WOW_PLACEHOLDERS=1 restores ahead-of-time placeholders (bounded on a small map);
  - once armed, the top-down bias keeps furniture below the free candidate slot.
Also checks the call sites: virtual_init only calls ios_wow_session_start, and map_view skips
all window code when the session has no window, no placeholder and is not armed.
"""
from pathlib import Path
import os, re, subprocess, tempfile

root = Path(__file__).resolve().parents[2]
src = (root / "build/ntdll-unix/virtual_ios.c").read_text()
a = src.index("/* ==== WoW64 guest windows: registry and placement ==== */")
b = src.index("/* ==== end of WoW64 guest windows ==== */")
block = src[a:b]
# the 32-bit image-ceiling policy lives in the same block but needs Wine's image types
if " *           ios_laa_forced / ios_wow_ceiling_for_charact" in block:
    la = block.index("/***********************************************************************\n *           ios_laa_forced")
    lb = block.index("/* Clamp [*start, *end) off the reserved slot [wb, we).")
    block = block[:la] + block[lb:]

# ---- call-site invariants
init = src[src.index("void virtual_init(void)\n{"):]
init = init[:init.index("\n}\n")]
assert re.findall(r"ios_wow_\w+\(", init) == ["ios_wow_session_start("], "virtual_init reserves nothing itself"
mv = src[src.index("static NTSTATUS map_view( struct file_view **view_ret, void *base, size_t size,"):]
mv = mv[:mv.index("\ndone:\n")]
assert "if ((ios_wow_window_count || ios_wow_placeholder_count) &&\n            !ios_wow_limits_in_window( limit_low, limit_high ))" in mv
assert "if (top_down && ceiling_relaxable) end = ios_wow_bias_end( start, end );" in mv
assert "ios_wow_candidate_slot(" not in mv, "map_view reaches the candidate slot only through ios_wow_bias_end"
bias = block[block.index("static void *ios_wow_bias_end("):]
bias = bias[:bias.index("\n}\n")]
assert bias.index("if (!ios_wow_session_armed()) return end;") < bias.index("ios_wow_candidate_slot()")
print("PASS: virtual_init and map_view only reach the window code through the lazy gates")
# build 693 (MADEIRA_WOW_HIGH_SIDE_CAP): map_view bounds the band above the windows, then may search it first, inside the
# window-exclusion branch and before the range is committed; both only for a furniture request (ceiling_relaxable)
hs_end = "hi_end = ios_wow_high_side_end( end, hi_end, ceiling_relaxable );"
hs_call = "ios_wow_high_side( excl_end, hi_end, &wow_hi_start, &wow_hi_end );"
hs_first = "if (ios_wow_high_side_first( excl_start, excl_end, wow_hi_start, wow_hi_end, view_size, ceiling_relaxable ))"
assert mv.index("ios_wow_exclude_windows( &excl_start, &excl_end );") < mv.index(hs_end) < mv.index(hs_call) < mv.index(hs_first) \
    < mv.index("start = excl_start; end = excl_end;"), "the cap's two steps sit between the exclusion and the committed range"
assert mv.count("ios_wow_high_side_end(") == 1 and mv.count("ios_wow_high_side_first(") == 1
assert "ios_wow_high_side_cap = ios_wow_env_ulong( \"MADEIRA_WOW_HIGH_SIDE_CAP\", 0 ) == 1;" in \
    block[block.index("static void ios_wow_session_start(void)"):]
print("PASS: MADEIRA_WOW_HIGH_SIDE_CAP is read once at the session start and used only in map_view's window-exclusion branch")

harness = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stddef.h>
#include <errno.h>
#include <pthread.h>
#include <time.h>
#include <sys/mman.h>
typedef uintptr_t ULONG_PTR; typedef unsigned int ULONG; typedef int NTSTATUS; typedef struct { int x; } PEB;
#define STATUS_SUCCESS 0
#define STATUS_NO_MEMORY ((NTSTATUS)0xc0000017)
#define PtrToUlong(p) ((ULONG)(ULONG_PTR)(p))
typedef int kern_return_t; typedef unsigned int mach_msg_type_number_t; typedef int task_t; typedef int *task_info_t;
/* Darwin's pthread headers already declare this port as unsigned int. */
typedef uint64_t mach_vm_address_t, mach_vm_size_t; typedef unsigned int mach_port_t; typedef int *vm_region_info_t;
typedef struct { int protection; } vm_region_basic_info_data_64_t;
#define KERN_SUCCESS 0
#define TASK_VM_INFO 22
#define TASK_VM_INFO_COUNT 1
#define VM_REGION_BASIC_INFO_64 9
#define VM_REGION_BASIC_INFO_COUNT_64 1
#define VM_PROT_NONE 0
#define MACH_PORT_NULL 0
typedef struct { unsigned long long max_address; } task_vm_info_data_t;
#define IOS_WOW_WINDOW_SIZE ((ULONG_PTR)1 << 32)
#define IOS_CAGE_BASE      0x7200000000ULL
#define IOS_CAGE_REAL_SIZE 0x1ffff0000ULL
#define ERR(...) fprintf( stderr, __VA_ARGS__ )
#define dprintf(fd, ...) fprintf( stderr, __VA_ARGS__ )

/* ---- fake address map: sorted, non-overlapping regions */
struct region { ULONG_PTR lo, hi; int prot; };
static struct region map[256]; static int nmap;
static unsigned long long fake_max;
static int mmap_calls, task_info_calls;
static int ios_cage_holdback_live, ios_cage_window_tail_live;
static int ios_sc_layout_mode, bcd_cage_boot_guard, test_spill;
static ULONG_PTR ios_fex_arena_base_unix;
static int fake_pebs[2];
static const ULONG_PTR host_page_size = 0x4000;
static ULONG_PTR ios_usable_va_floor = 0x7038000000ULL, ios_furniture_ceiling = 0x73ffff0000ULL;
static void *user_space_limit = (void *)0x7fffffff0000ULL;
static void add_region( ULONG_PTR lo, ULONG_PTR hi, int prot ) {
    int i = 0, j;
    while (i < nmap && map[i].lo < lo) i++;
    for (j = nmap; j > i; j--) map[j] = map[j - 1];
    map[i].lo = lo; map[i].hi = hi; map[i].prot = prot; nmap++;
}
static int overlaps( ULONG_PTR lo, ULONG_PTR hi ) {
    int i; for (i = 0; i < nmap; i++) if (map[i].lo < hi && lo < map[i].hi) return 1; return 0; }
static task_t mach_task_self( void ) { return 1; }
static kern_return_t task_info( task_t t, int flavor, task_info_t out, mach_msg_type_number_t *cnt ) {
    (void)t; (void)flavor; (void)cnt; task_info_calls++;
    ((task_vm_info_data_t *)out)->max_address = fake_max; return KERN_SUCCESS; }
static kern_return_t mach_vm_region( task_t t, mach_vm_address_t *a, mach_vm_size_t *s, int f, vm_region_info_t info,
                                     mach_msg_type_number_t *c, mach_port_t *o ) {
    int i; (void)t; (void)f; (void)c; (void)o;
    for (i = 0; i < nmap; i++) if (map[i].hi > *a) {
        if (*a < map[i].lo) *a = map[i].lo;
        *s = map[i].hi - *a; ((vm_region_basic_info_data_64_t *)info)->protection = map[i].prot; return KERN_SUCCESS; }
    return 1; }
static void *anon_mmap_tryfixed( void *start, size_t size, int prot, int flags ) {
    ULONG_PTR lo = (ULONG_PTR)start, hi = lo + size; (void)flags;
    if (hi > fake_max || overlaps( lo, hi )) { errno = EEXIST; return MAP_FAILED; }
    mmap_calls++; add_region( lo, hi, prot ); return start; }
/* The real Mach helper claims exactly one empty interval. Its live-kernel
 * tests are in check-wine12-wow64.py. Keep this synthetic map disjoint. */
static int bcd_cage_try_hold( ULONG_PTR lo, size_t size ) {
    if (!size || lo > fake_max || size > fake_max - lo) return 0;
    return anon_mmap_tryfixed( (void *)lo, size, PROT_NONE, 0 ) != MAP_FAILED;
}
static void *anon_mmap_fixed( void *start, size_t size, int prot, int flags ) {
    ULONG_PTR lo = (ULONG_PTR)start; (void)flags; mmap_calls++;
    if (!overlaps( lo, lo + size )) add_region( lo, lo + size, prot );
    return start; }
/* The split guard fallback may acquire and release a temporary page. Model
 * that release instead of calling the real host munmap on a fake address;
 * new_mappings counts reservations left standing after each attempt. */
static int fake_munmap( void *addr, size_t size ) {
    int i;
    for (i = 0; i < nmap; i++)
        if (map[i].lo == (ULONG_PTR)addr && map[i].hi == (ULONG_PTR)addr + size) {
            memmove( &map[i], &map[i + 1], (nmap - i - 1) * sizeof(map[0]) );
            nmap--; mmap_calls--; return 0;
        }
    errno = EINVAL; return -1;
}
#define munmap fake_munmap
static int reserved_areas;
static void mmap_add_reserved_area( void *addr, size_t size ) { (void)addr; (void)size; reserved_areas++; }
static void ios_va_describe_range( void *addr, ULONG_PTR len, char *buf, size_t n ) { (void)addr; (void)len; snprintf( buf, n, "-" ); }
static void *ios_jit_current_peb( void ) { return NULL; }
/* win32u's two symbols the [gdi-shared] diagnostic in ios_wow_session_arm reads (weak in virtual_ios.c; the app
 * defines them in win32u): the host harness has no win32u, so it gives a not-yet-initialised session. */
int win32u_wow_session; void *ios_win32u_session_peb;
""" + block + r"""
static int teardowns;
/* the image path of the process whose boot thread this is (process_ios.c ios_child_image_path; NULL: a child the table does not know) */
static const char *next_image; static __thread const char *tl_image;
const char *ios_child_image_path( void ) { return tl_image; }
int ios_thread_registry_range_busy( uintptr_t base, uintptr_t size ) { (void)base; (void)size; return 0; }
int ios_thread_registry_end_dead_range( uintptr_t base, uintptr_t size, void *dead_peb, int *kept ) { (void)base; (void)size; (void)dead_peb; if (kept) *kept = 0; return 0; }   /* wow-reap (build 593), signal_arm64_ios.c */
/* round 624: the "already have one" line of ios_wow_window_reserve_once names the slot's process state (signal_arm64_ios.c) */
int ios_peb_is_dead( const void *peb ) { (void)peb; return 0; }
int ios_peb_is_live_child( const void *peb ) { (void)peb; return 0; }
static int ios_wow_window_teardown( ULONG_PTR base, void *dead_peb, unsigned guard_owned )
{ (void)base; (void)dead_peb; (void)guard_owned; teardowns++; return 1; }

static NTSTATUS last_status; static ULONG_PTR last_base;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER; static pthread_cond_t cond = PTHREAD_COND_INITIALIZER;
static int done, quit;
static void *proc( void *arg ) {                /* one 32-bit pseudo-process boot thread */
    int release = arg != NULL; ULONG_PTR b;
    tl_image = next_image;
    last_status = ios_wow_window_reserve();
    b = ios_wow_base();
    if (!last_status) {
        int before = mmap_calls;
        if (ios_wow_window_reserve() || ios_wow_base() != b || mmap_calls != before) { puts( "not idempotent" ); exit( 3 ); }
    }
    if (test_spill && !last_status) ios_wow_window_bind( &fake_pebs[b == 0x7a00000000ULL] );
    last_base = b;
    if (release) ios_wow_window_release_current();
    pthread_mutex_lock( &gate ); done = 1; pthread_cond_broadcast( &cond );
    while (!quit) pthread_cond_wait( &cond, &gate );          /* the process lives on: its */
    pthread_mutex_unlock( &gate );                            /* pthread_t is never reused */
    return NULL; }
static void run_proc( int release ) {
    pthread_t t;
    done = 0;
    pthread_create( &t, NULL, proc, release ? (void *)1 : NULL );
    pthread_mutex_lock( &gate ); while (!done) pthread_cond_wait( &cond, &gate ); pthread_mutex_unlock( &gate ); }

int main( int argc, char **argv ) {
    const char *mode = argv[1];
    fake_max = strtoull( argv[2], NULL, 0 );
    add_region( 0x100000000ULL, 0x300000000ULL, 1 );          /* image, malloc zones, shared cache */
    add_region( 0x7000000000ULL, 0x7038000000ULL, 1 );        /* JIT pool RW alias */
    /* "highside": Social Club's layout 2 (MADEIRA_SC_PA_POOLS = 2) as Steam for Windows has it: the floor is the lowest slot and
     * the [cage] holdback is elsewhere (0x7a00000000), so the band [0x7100000000, ceiling) is the 64-bit programs' whole band */
    if (!strcmp( mode, "highside" )) ios_usable_va_floor = 0x7100000000ULL;
    test_spill = !strncmp( mode, "spill-", 6 );
    if (test_spill) {
        ios_main_image_i386 = 1;
        ios_fex_arena_base_unix = 0x7c00000000ULL;
        if (!strcmp( mode, "spill-shared" )) add_region( 0x7100000000ULL, 0x7900000000ULL, 1 );
        else add_region( 0x7202000000ULL, 0x7a00000000ULL, 1 );
        if (!strcmp( mode, "spill-busy" )) add_region( 0x7a01000000ULL, 0x7a01004000ULL, 1 );
        if (!strcmp( mode, "spill-layout" )) ios_sc_layout_mode = 2;
    }
    if (!test_spill && fake_max > IOS_CAGE_BASE + IOS_CAGE_REAL_SIZE && strcmp( mode, "bias" ) && strcmp( mode, "highside" )) { add_region( IOS_CAGE_BASE, IOS_CAGE_BASE + IOS_CAGE_REAL_SIZE, 0 ); ios_cage_holdback_live = 1; }
    if (!strcmp( mode, "main-i386" )) ios_main_image_i386 = 1;
    ios_wow_session_start();                                   /* the virtual_init hook */
    printf( "start armed=%d mmap=%d taskinfo=%d windows=%u placeholders=%u\n", ios_wow_session_armed(),
            mmap_calls, task_info_calls, ios_wow_window_count, ios_wow_placeholder_count );
    if (!strcmp( mode, "64bit" )) {
        void *end = ios_wow_bias_end( (void *)0x7038000000ULL, (void *)0x73ffff0000ULL );
        printf( "bias end=%llx taskinfo=%d base=%llx\n", (unsigned long long)(ULONG_PTR)end, task_info_calls,
                (unsigned long long)ios_wow_base() );
        return 0;
    }
    if (test_spill) {
        int before;
        run_proc( 0 );
        printf( "parent status=%x base=%llx\n", (unsigned)last_status, (unsigned long long)last_base );
        before = mmap_calls;
        run_proc( 0 );
        printf( "child status=%x base=%llx guard=%u new_mappings=%d\n", (unsigned)last_status,
                (unsigned long long)last_base, ios_wow_windows[1].guard_owned, mmap_calls - before );
        return 0;
    }
    if (!strcmp( mode, "procs" )) {
        int i, n = atoi( argv[3] );
        for (i = 0; i < n; i++) {
            int before = mmap_calls;
            run_proc( argc > 4 && atoi( argv[4] ) == i );
            printf( "proc%d status=%x base=%llx new_mappings=%d\n", i, (unsigned)last_status,
                    (unsigned long long)last_base, mmap_calls - before );
        }
        printf( "teardowns=%d\n", teardowns );
        return 0;
    }
    if (!strcmp( mode, "holdfor" )) {          /* argv[3...]: the image of each 32-bit process in turn ("-": unknown) */
        int i;
        for (i = 3; i < argc; i++) {
            int before = mmap_calls;
            next_image = strcmp( argv[i], "-" ) ? argv[i] : NULL;
            run_proc( 0 );
            printf( "proc%d status=%x base=%llx new_mappings=%d\n", i - 3, (unsigned)last_status, (unsigned long long)last_base, mmap_calls - before );
        }
        return 0;
    }
    if (!strcmp( mode, "main-i386" )) {
        int before = mmap_calls;
        run_proc( 0 );
        printf( "main status=%x base=%llx new_mappings=%d\n", (unsigned)last_status, (unsigned long long)last_base,
                mmap_calls - before );
        return 0;
    }
    if (!strcmp( mode, "bias" )) {
        void *end;
        run_proc( 0 );                                          /* arms, takes the lowest slot */
        end = ios_wow_bias_end( (void *)0x7038000000ULL, (void *)0x73ffff0000ULL );
        printf( "bias end=%llx\n", (unsigned long long)(ULONG_PTR)end );
        return 0;
    }
    if (!strcmp( mode, "highside" )) {          /* map_view's two steps for a furniture request, as the production code calls them */
        void *whole = user_space_limit, *ceil = (void *)ios_furniture_ceiling;
        void *ls = (void *)0x100000000ULL, *le = ceil, *hs = NULL, *he = NULL, *fhs = NULL, *fhe = NULL;
        ios_wow_exclude_windows( &ls, &le );
        ios_wow_high_side( le, ios_wow_high_side_end( ceil, whole, 1 ), &hs, &he );
        ios_wow_high_side( le, ios_wow_high_side_end( ceil, whole, 0 ), &fhs, &fhe );   /* a request with a caller's limit */
        printf( "low=%llx..%llx high=%llx..%llx first=%d first_big=%d limited=%llx..%llx limited_first=%d\n",
                (unsigned long long)(ULONG_PTR)ls, (unsigned long long)(ULONG_PTR)le,
                (unsigned long long)(ULONG_PTR)hs, (unsigned long long)(ULONG_PTR)he,
                ios_wow_high_side_first( ls, le, hs, he, 0x100000, 1 ),
                ios_wow_high_side_first( ls, le, hs, he, (size_t)((ULONG_PTR)he - (ULONG_PTR)hs) + 0x10000, 1 ),
                (unsigned long long)(ULONG_PTR)fhs, (unsigned long long)(ULONG_PTR)fhe,
                ios_wow_high_side_first( ls, le, fhs, fhe, 0x100000, 0 ) );
        ios_usable_va_floor = 0x7038000000ULL;                 /* the ordinary floor: the band below has 3.2 GB */
        printf( "ordinary-floor first=%d\n", ios_wow_high_side_first( (void *)0x100000000ULL, (void *)0x7100000000ULL, hs, he, 0x100000, 1 ) );
        return 0;
    }
    return 2;
}
"""

def run(exe, *args, env=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("MADEIRA_")}
    e.update(env or {})
    out = subprocess.run([str(exe), *args], env=e, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout, out.stderr

BIG, TABLET, SMALL = "0x8000000000", "0xfc0000000", "0xa00000000"
with tempfile.TemporaryDirectory() as t:
    c = Path(t) / "lazy.c"; c.write_text(harness)
    exe = Path(t) / "lazy"
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wno-unused-function", "-Wno-unused-variable",
                    "-Wno-unused-but-set-variable", "-pthread", "-fsanitize=address,undefined",
                    str(c), "-o", str(exe)], check=True)

    for m in (BIG, TABLET):
        out, err = run(exe, "64bit", m)
        assert "start armed=0 mmap=0 taskinfo=0 windows=0 placeholders=0" in out, out + err
        assert "bias end=73ffff0000 taskinfo=0 base=0" in out, out
        assert "[wow-window]" not in err, err
    print("PASS: a 64-bit-only session reserves nothing, asks nothing and biases nothing (512 GB and 63 GB maps)")

    out, err = run(exe, "main-i386", BIG)
    assert "start armed=1 mmap=1 taskinfo=1 windows=0 placeholders=1" in out, out + err
    assert re.search(r"main status=0 base=7100000000 new_mappings=0", out), out + err
    print("PASS: a published 32-bit main image reserves exactly one window at virtual_init, then adopts it")

    for mode, parent, inherited in (("spill-first", "71", 0), ("spill-shared", "79", 1)):
        out, err = run(exe, mode, BIG)
        assert f"parent status=0 base={parent}00000000" in out, out + err
        assert "child status=0 base=7a00000000 guard=1 new_mappings=1" in out, out + err
        assert f"owns the final spill guard B=0x7a00000000 inherited={inherited}" in err, err
    for mode, env in (("spill-first", {"MADEIRA_WOW_SPILL_CEF":"0"}), ("spill-layout", {}), ("spill-busy", {})):
        out, err = run(exe, mode, BIG, env=env)
        assert "parent status=0 base=7100000000" in out, out + err
        assert "child status=c0000017 base=0 guard=0 new_mappings=0" in out, out + err
        assert "owns the final spill guard" not in err, err
    print("PASS: final child slot, owned adjacent guard, disabled spill, layout and collision")

    out, err = run(exe, "procs", TABLET, "3")
    assert re.search(r"proc0 status=0 base=[4-9a]00000000 new_mappings=1\n", out), out + err
    assert re.search(r"proc1 status=0 base=[4-9a]00000000 new_mappings=1\n", out), out + err
    assert "proc2 status=c0000017 base=0 new_mappings=0" in out, out + err
    assert "refused: map too small" in err, err
    print("PASS: 63 GB map: one window per 32-bit process, at most two alive, the third refused cleanly")

    out, err = run(exe, "procs", TABLET, "3", "0")
    b0 = re.search(r"proc0 status=0 base=(\w+) new_mappings=1\n", out)
    b1 = re.search(r"proc1 status=0 base=(\w+) new_mappings=0\n", out)
    assert b0 and b1 and b0.group(1) == b1.group(1), out + err
    assert re.search(r"proc2 status=0 base=[4-9a]00000000 new_mappings=1\n", out), out + err
    assert "teardowns=1" in out, out
    print("PASS: an exited process's window is torn down and reused by the next one without a new mapping")

    out, err = run(exe, "procs", SMALL, "1")
    assert "proc0 status=c0000017 base=0 new_mappings=0" in out and "refused: map too small" in err, out + err
    print("PASS: 40 GB map: the first window is refused cleanly")

    out, err = run(exe, "64bit", TABLET, env={"MADEIRA_WOW_PLACEHOLDERS": "1"})
    assert "start armed=1 mmap=2 taskinfo=1 windows=0 placeholders=2" in out, out + err
    out, err = run(exe, "64bit", BIG, env={"MADEIRA_WOW_PLACEHOLDERS": "1"})
    assert "start armed=1" in out and "placeholders=1" in out, out + err   # 0x72 is the holdback
    print("PASS: MADEIRA_WOW_PLACEHOLDERS=1 restores ahead-of-time placeholders, bounded on a small map")

    # Round 630 (agent R S4, GTA IV through BCD Dock): MADEIRA_WOW_PLACEHOLDER_SLOTS reserves exactly that many windows (at most 2),
    # for a 64-bit launcher chain that starts one 32-bit game; without the key a 64-bit session reserves nothing, as before.
    out, err = run(exe, "64bit", TABLET, env={"MADEIRA_WOW_PLACEHOLDER_SLOTS": "1"})
    assert "start armed=1" in out and "placeholders=1" in out, out + err
    assert "MADEIRA_WOW_PLACEHOLDER_SLOTS=1: 1 window(s) reserved at the session start rev=r630" in err, err
    out, err = run(exe, "64bit", TABLET, env={"MADEIRA_WOW_PLACEHOLDER_SLOTS": "7"})
    assert "start armed=1" in out and "placeholders=2" in out, out + err   # clamped to 2
    out, err = run(exe, "64bit", BIG, env={"MADEIRA_WOW_PLACEHOLDER_SLOTS": "1"})
    assert "start armed=1" in out and "placeholders=1" in out, out + err
    out, err = run(exe, "64bit", BIG)
    assert "start armed=0" in out and "placeholders=0" in out and "rev=r630" not in err, out + err
    print("PASS: MADEIRA_WOW_PLACEHOLDER_SLOTS reserves exactly 1 or 2 windows at the start; unset, a 64-bit session reserves none")

    out, err = run(exe, "bias", BIG)      # no holdback: 0x71 is taken by the first process, 0x72 is the candidate
    assert "bias end=7200000000" in out, out + err
    print("PASS: once armed, top-down furniture is kept below the free candidate slot")

    # Upstream #549 (SC2b), BCD's form: MADEIRA_WOW_HOLD_FOR names the folder whose 32-bit programs alone may adopt the placeholders
    # MADEIRA_WOW_PLACEHOLDER_SLOTS holds at the session start; a program from elsewhere gets any other free slot.
    game = "C:\\Program Files (x86)\\Steam\\steamapps\\common\\Grand Theft Auto IV\\"
    steam_service = "C:\\Program Files (x86)\\Common Files\\Steam\\SteamService.exe"
    game_exe = game + "GTAIV.exe"
    held = {"MADEIRA_WOW_PLACEHOLDER_SLOTS": "1"}
    # no folder named: the first 32-bit program takes the held window, whoever it is (today's behaviour, byte for byte)
    out, err = run(exe, "holdfor", BIG, steam_service, game_exe, env=held)
    assert re.search(r"proc0 status=0 base=7100000000 new_mappings=0\n", out), out + err   # SteamService.exe adopts the placeholder
    assert "held for the game's folder" not in err and "held placeholder" not in err, err
    print("PASS: SLOTS alone, no folder named: the first 32-bit program takes the held window (unchanged)")
    # the folder named: SteamService.exe is refused the placeholder, takes another slot; the game's program adopts it
    for extra in ({"MADEIRA_WOW_HOLD_FOR": "c:/program files (x86)/steam/steamapps/common/grand theft auto iv"},
                  {"MADEIRA_WOW_HOLD_FOR": "\\\\?\\" + game}, {"MADEIRA_WOW_HOLD_FOR_GAME": "1", "MADEIRA_STEAM_HOST_EXPECTED_INSTALL": game[:-1]}):
        out, err = run(exe, "holdfor", BIG, steam_service, game_exe, env=dict(held, **extra))
        assert "1 held placeholder reserved for 32-bit programs in c:\\program files (x86)\\steam\\steamapps\\common\\grand theft auto iv\\" in err, err
        assert "B=0x7100000000 REJECTED: its placeholder is held for the game's folder" in err and "SteamService.exe is outside it" in err, err
        p0 = re.search(r"proc0 status=0 base=(\w+) new_mappings=(\d)\n", out)
        p1 = re.search(r"proc1 status=0 base=(\w+) new_mappings=(\d)\n", out)
        assert p0 and p1 and p0.group(1) != "7100000000" and p0.group(2) == "1", out + err   # the service took a fresh slot
        assert p1.group(1) == "7100000000" and p1.group(2) == "0", out + err                  # the game's program adopted the held window
        print("PASS: the held window is for the game's folder (%s): the service was refused it and took another slot" % list(extra)[0])
    # the same two programs the other way round: the game's own program takes the held window
    out, err = run(exe, "holdfor", BIG, game_exe, env=dict(held, MADEIRA_WOW_HOLD_FOR=game))
    assert re.search(r"proc0 status=0 base=7100000000 new_mappings=0\n", out), out + err
    # a program the process table does not know (no image path) is not refused
    out, err = run(exe, "holdfor", BIG, "-", env=dict(held, MADEIRA_WOW_HOLD_FOR=game))
    assert re.search(r"proc0 status=0 base=7100000000 new_mappings=0\n", out), out + err
    # a folder that is a prefix of a sibling folder is not the game's (trailing backslash): "Grand Theft Auto IV" vs "...IV Extra"
    out, err = run(exe, "holdfor", BIG, game[:-1] + " Extra\\x.exe", env=dict(held, MADEIRA_WOW_HOLD_FOR=game[:-1]))
    assert "outside it" in err and not re.search(r"proc0 status=0 base=7100000000", out), out + err
    # HOLD_FOR_GAME without the Dock's folder, an empty folder, or a 32-bit main image: nothing is held for a folder
    for env in (dict(held, MADEIRA_WOW_HOLD_FOR_GAME="1"), dict(held, MADEIRA_WOW_HOLD_FOR=""), dict(held, MADEIRA_WOW_HOLD_FOR_GAME="0", MADEIRA_STEAM_HOST_EXPECTED_INSTALL=game)):
        out, err = run(exe, "holdfor", BIG, steam_service, env=env)
        assert re.search(r"proc0 status=0 base=7100000000 new_mappings=0\n", out) and "held for the game's folder" not in err, out + err
    out, err = run(exe, "main-i386", BIG, env=dict(MADEIRA_WOW_HOLD_FOR=game))
    assert re.search(r"main status=0 base=7100000000 new_mappings=0", out) and "held placeholder" not in err, out + err
    out, err = run(exe, "holdfor", BIG, steam_service, env={"MADEIRA_WOW_HOLD_FOR": game})   # the key without SLOTS reserves nothing to hold
    assert "held placeholder" not in err, out + err
    print("PASS: a program of the game's folder adopts the held window; unknown programs, sibling folders, HOLD_FOR_GAME without a folder, and a 32-bit main image behave as stated")

    # madeira-bcd (branch steam-client, build 693): env.MADEIRA_WOW_HIGH_SIDE_CAP = 1, for Steam for Windows (Social Club's layout 2,
    # a placeholder for its 32-bit games). Build 691 without it: the band below the held slot was empty, every furniture view
    # failed a full scan of it, and the band above reached to 0x7bffff0000, the web helper's fourth PartitionAlloc pool.
    cap = dict(held, MADEIRA_WOW_HIGH_SIDE_CAP="1")
    out, err = run(exe, "highside", BIG, env=cap)
    assert "MADEIRA_WOW_HIGH_SIDE_CAP=1: furniture above the 32-bit windows keeps its ceiling (0x73ffff0000)" in err, err
    assert "start armed=1" in out and "placeholders=1" in out, out + err
    m = re.search(r"low=(\w+)\.\.(\w+) high=(\w+)\.\.(\w+) first=(\d) first_big=(\d) limited=(\w+)\.\.(\w+) limited_first=(\d)\n", out)
    assert m, out + err
    low_s, low_e, hi_s, hi_e, first, first_big, lim_s, lim_e, lim_first = m.groups()
    assert low_e == "7100000000", out          # the band below ends at the held slot, which is the floor: no room there
    assert hi_s == "7200004000" and hi_e == "73ffff0000", out   # above the slot and its guard page, up to the furniture ceiling
    assert first == "1" and first_big == "0", out                 # searched first, only when it can hold the request
    assert lim_s == "7200004000" and lim_e == "7fffffff0000" and lim_first == "0", out   # a limited request: as before
    assert "ordinary-floor first=0" in out, out                   # a band below with room above the floor: as before
    # without the line: the band above reaches the whole map, and nothing is searched first (every other session)
    out, err = run(exe, "highside", BIG, env=held)
    m = re.search(r"high=(\w+)\.\.(\w+) first=(\d) first_big=(\d)", out)
    assert m and m.group(1) == "7200004000" and m.group(2) == "7fffffff0000" and m.group(3) == "0", out + err
    assert "MADEIRA_WOW_HIGH_SIDE_CAP" not in err, err
    print("PASS: MADEIRA_WOW_HIGH_SIDE_CAP=1 keeps furniture above the held slot below the furniture ceiling and searches there first "
          "when the band below is empty (layout 2's floor); without it, and for limited requests, nothing changes")
