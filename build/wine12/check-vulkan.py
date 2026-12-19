#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Run the BCD WoW64 Vulkan mock ICD against RC2 host sources and the unstripped i386 DLL.

Only the temporary directory is written. --pristine points to an optional
unpatched RC2 source tree for the negative control after applying the fixes.
"""
import argparse
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import textwrap

HERE = Path(__file__).resolve().parent
HOST = HERE.parents[1] / 'tests/host'
PATCH = runpy.run_path(str(HERE / 'patch-vulkan.py'))
RELS = [name for name, _, _ in PATCH['WOW']['FILES']]


def check(label, passed, detail=''):
    if not passed:
        raise SystemExit(f'FAIL {label}\n{detail}')
    print('ok  ', label, flush=True)


def stubs(src):
    # RC2 moved surface size into the function table and adds fd descriptors.
    edits = [
        ('UINT size, const struct client_surface_funcs *funcs, HWND hwnd',
         'const struct client_surface_funcs *funcs, HWND hwnd, int format, BOOL raw', 1),
        ('calloc( 1, size );', 'calloc( 1, funcs->size );', 1),
        ('surface->hwnd = hwnd;', 'surface->hwnd = hwnd; surface->format = format; surface->raw = raw;', 1),
        ('void add_window_client_surface( HWND hwnd, struct client_surface *surface ) { }', '', 1),
        ('int fd, D3DKMT_HANDLE *global', 'int fd, struct fd_desc desc, D3DKMT_HANDLE *global', 2),
        ('D3DKMT_HANDLE global, HANDLE shared, D3DKMT_HANDLE *mutex',
         'D3DKMT_HANDLE global, HANDLE shared, struct fd_desc *desc, D3DKMT_HANDLE *mutex', 1),
        ('D3DKMT_HANDLE global, HANDLE shared )',
         'D3DKMT_HANDLE global, HANDLE shared, struct fd_desc *desc )', 1),
    ]
    for old, new, count in edits:
        if src.count(old) != count:
            raise SystemExit('Unexpected win32u mock signature ' + old)
        src = src.replace(old, new)
    return src + '''
/* Modified by BCD on 2026-12-16 for the RC2 surface interfaces.
 * The ABI harness has no app or session. Test frame delivery separately. */
volatile int ios_fps_cap;
int madeira_get_vsync_locked(void) { return 0; }
void bcd_frame_ring_push(void) { unexpected( "unexpected present in ABI harness" ); }
extern struct client_surface *ios_vulkan_create_client( HWND hwnd, int format, BOOL raw );
struct client_surface *get_unused_client_surface( HWND hwnd, int format, BOOL raw )
{ return ios_vulkan_create_client( hwnd, format, raw ); }
void use_window_client_surface( struct client_surface *surface, BOOL use ) { }
HWND get_client_surface_window( struct client_surface *surface ) { return surface->hwnd; }

/* Shared resources and presentation are outside this fixture. */
BOOL client_surface_set_color_space( struct client_surface *surface, VkColorSpaceKHR color )
{ unexpected( "client_surface_set_color_space" ); return FALSE; }
NTSTATUS WINAPI NtGdiDdDDIEscape( const D3DKMT_ESCAPE *desc ) { unexpected( "NtGdiDdDDIEscape" ); return 0; }
PEB * WINAPI RtlGetCurrentPeb( void ) { unexpected( "RtlGetCurrentPeb" ); return NULL; }
BOOL get_client_rect( HWND hwnd, RECT *r, UINT dpi ) { unexpected( "get_client_rect" ); return FALSE; }
BOOL get_present_rect( HWND hwnd, RECT *r, UINT dpi ) { unexpected( "get_present_rect" ); return FALSE; }
UINT get_dpi_for_window( HWND hwnd ) { unexpected( "get_dpi_for_window" ); return 0; }
struct ratio get_win_monitor_scale( HWND hwnd ) { unexpected( "get_win_monitor_scale" ); return (struct ratio){0}; }
RECT map_dpi_rect( RECT r, UINT from, UINT to ) { unexpected( "map_dpi_rect" ); return r; }
struct fd_desc wine_server_fd_desc_from_d3dkmt( D3DKMT_FD_DESC_WINE fd )
{ unexpected( "wine_server_fd_desc_from_d3dkmt" ); return (struct fd_desc){0}; }
'''


def frame_test(engine, present, tmp):
    """Run the exact pacing and submission blocks with a deterministic clock. No GPU required."""
    source = (engine / 'build/win32u-unix/vulkan_ios.c').read_text()
    begin = source.index('static __attribute__((unused)) void madeira_vk_fps_cap_pace(void)')
    pacing = source[begin:source.index('\n}', begin) + 2]
    begin = present.index('    madeira_vk_fps_cap_pace();')
    submit = present[begin:present.index('\n    }', begin) + 6]
    # Provide the symbols the iOS app normally links and count timestamps.
    submit = submit.replace('extern void bcd_frame_ring_push(void) __attribute__((weak_import));', '')
    code = r'''
#include <stdint.h>
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#define VK_SUCCESS 0
typedef struct { uint32_t numer, denom; } mach_timebase_info_data_t;
static int mode, pushes, calls, waits, result;
static volatile int ios_fps_cap;
static uint64_t now_ns = 1000000000;
static void mach_timebase_info(mach_timebase_info_data_t *t) { t->numer=1; t->denom=1; }
static uint64_t mach_absolute_time(void) { return now_ns; }
static void mach_wait_until(uint64_t deadline) { assert(deadline > now_ns); now_ns = deadline; ++waits; }
static int madeira_get_vsync_locked(void) { return mode; }
static void bcd_frame_ring_push(void) { ++pushes; }
static int present_now(int queue, void *info) { assert(queue == 7 && !info); ++calls; return result; }
''' + pacing + r'''
static void frame(int response)
{
    struct { int (*p_vkQueuePresentKHR)(int, void *); } d = { present_now }, *device = &d;
    struct { struct { int queue; } host; } q = {{7}}, *queue = &q;
    void *present_info = NULL;
    int res;
    result = response;
''' + submit + r'''
    assert(res == response);
}
int main(int argc, char **argv)
{
    assert(argc == 5);
    mode = atoi(argv[1]);
    ios_fps_cap = atoi(argv[2]);
    uint64_t step = strtoull(argv[3], 0, 10);
    int capped = atoi(argv[4]);
    frame(0);
    assert(pushes == 1 && !waits);
    uint64_t begin = now_ns;
    for (int i = 0; i < 120; i++) frame(0);
    assert(calls == 121 && pushes == 121 && waits == (capped ? 120 : 0));
    assert(now_ns - begin == 120 * step);
    now_ns += 2000000000;
    frame(-1);  /* GPU or swapchain error. No frame or catch-up waits. */
    assert(calls == 122 && pushes == 121 && waits == (capped ? 120 : 0));
    frame(1000001003); /* VK_SUBOPTIMAL_KHR still represents a delivered frame. */
    assert(calls == 123 && pushes == 122);
    mode = ios_fps_cap = 0;
    int before = waits;
    frame(0);
    mode = 3;
    frame(0);
    assert(before == waits && pushes == 124);
    return 0;
}
'''
    src, exe = tmp / 'frame.c', tmp / 'frame'
    src.write_text(code)
    subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-std=c11', '-O1', '-Werror',
                    '-Wno-pointer-bool-conversion', src, '-o', exe], check=True)
    examples = [(0, 0, 0), (1, 0, 60), (2, 0, 0), (3, 0, 30), (4, 0, 40), (0, 24, 24),
                (3, 60, 30), (1, 25, 25), (4, 20, 20), (1, 8, 60), (0, 121, 0)]
    for mode, cap, rate in examples:
        for enabled in ('0', '1'):
            step = int((1 / rate) * 1e9) if rate and enabled == '1' else 0
            subprocess.run([exe, str(mode), str(cap), str(step), str(int(bool(step)))],
                           env=dict(os.environ, MADEIRA_VK_FPS_CAP=enabled), check=True, capture_output=True)
    check('RC2 frame caps, pause clocks, failed and suboptimal presents (22 cases)', True)



def memory_test(vk, tmp):
    # Use the engine's full two probe blocks and verify real dispatch order.
    # The host driver may expose core and KHR independently of one another.
    start = '    if (caller_zero_bits() && physical_device->extensions.has_VK_EXT_map_memory_placed'
    end = '    driver_funcs->p_map_device_extensions( &extensions );'
    def blocks(s):
        i = s.index(start)
        return s[i:s.index(end, i)]
    code = blocks(vk)
    stock = HERE.parents[1] / 'wine/dlls/win32u/vulkan.c'
    if stock.is_file():
        patched = PATCH['WOW']['memory_calls'](stock.read_text())
        check('11.4 and RC2 use the same WoW64 memory queries', blocks(patched) == code)
        check('Cached Vulkan aliases are idempotent', PATCH['WOW']['memory_calls'](patched) == patched)
    harness = r'''
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#define TRACE(...)
#define WARN(...)
#define VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAP_MEMORY_PLACED_FEATURES_EXT 1
#define VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAP_MEMORY_PLACED_PROPERTIES_EXT 2
#define VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_MEMORY_HOST_PROPERTIES_EXT 3
#define VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2 4
#define VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2 5
typedef struct { int sType; int memoryMapPlaced, memoryUnmapReserve; } VkPhysicalDeviceMapMemoryPlacedFeaturesEXT;
typedef struct { int sType; int minPlacedMemoryMapAlignment; } VkPhysicalDeviceMapMemoryPlacedPropertiesEXT;
typedef struct { int sType; int minImportedHostPointerAlignment; } VkPhysicalDeviceExternalMemoryHostPropertiesEXT;
typedef struct { int sType; void *pNext; } VkPhysicalDeviceProperties2;
typedef VkPhysicalDeviceProperties2 VkPhysicalDeviceFeatures2;
typedef void (*query)(int, VkPhysicalDeviceProperties2 *);
struct driver {
    query p_vkGetPhysicalDeviceFeatures2, p_vkGetPhysicalDeviceFeatures2KHR;
    query p_vkGetPhysicalDeviceProperties2, p_vkGetPhysicalDeviceProperties2KHR;
};
struct device {
    struct { int has_VK_EXT_map_memory_placed, has_VK_KHR_map_memory2, has_VK_EXT_external_memory_host; } extensions;
    int map_placed_align, external_memory_align;
};
static int caller, mask, placed, features_called, queried, imported;
static int caller_zero_bits(void) { return caller; }
static void inspect(int d, VkPhysicalDeviceProperties2 *p, int khr) {
    assert(d == 1015 && caller && p->pNext);
    if (p->sType == 5) {
        VkPhysicalDeviceMapMemoryPlacedFeaturesEXT *f = p->pNext;
        assert(f->sType == 1 && !features_called++ && khr == !!(mask & 2));
        f->memoryMapPlaced = placed & 1;
        f->memoryUnmapReserve = placed & 2;
    } else if (*(int *)p->pNext == 2) {
        assert(p->sType == 4 && !queried++ && khr == !(mask & 4));
        ((VkPhysicalDeviceMapMemoryPlacedPropertiesEXT *)p->pNext)->minPlacedMemoryMapAlignment = 16384;
    } else {
        assert(p->sType == 4 && *(int *)p->pNext == 3 && !imported++ && khr == !!(mask & 8));
        ((VkPhysicalDeviceExternalMemoryHostPropertiesEXT *)p->pNext)->minImportedHostPointerAlignment = 4096;
    }
}
static void core(int d, VkPhysicalDeviceProperties2 *p) { inspect(d, p, 0); }
static void ext(int d, VkPhysicalDeviceProperties2 *p) { inspect(d, p, 1); }
static void test(struct driver *instance, struct device *physical_device) {
    const int host_physical_device = 1015;
''' + code + r'''
}
int main(void) {
    for (caller = 0; caller <= 1; ++caller)
    for (mask = 0; mask < 16; ++mask)
    for (placed = 0; placed < 4; ++placed)
    for (int e = 0; e < 8; ++e) {
        struct device d = { .extensions = {e & 1, e & 2, e & 4} };
        struct driver v = {mask & 1 ? core : NULL, mask & 2 ? ext : NULL,
                           mask & 4 ? core : NULL, mask & 8 ? ext : NULL};
        features_called = queried = imported = 0;
        test(&v, &d);
        int f = caller && (mask & 3) && (e & 3) == 3;
        int q = f && placed == 3 && (mask & 12);
        int i = caller && !q && (e & 4) && (mask & 12);
        assert(f == features_called && q == queried && i == imported);
        assert(d.map_placed_align == q * 16384 && d.external_memory_align == i * 4096);
    }
}
'''
    src, exe = tmp / 'queries.c', tmp / 'queries'
    src.write_text(harness)
    subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-std=c11', '-O1', '-Werror', src, '-o', exe], check=True)
    subprocess.run([exe], check=True)
    check('WoW64 Vulkan core/KHR dispatch and unavailable memory routes (1024 cases)', True)


def sources(root):
    return {name: (root / name).read_bytes().decode() for name in RELS}


def run(engine, pristine, tmp):
    wine = engine / 'wine'
    current = sources(wine)
    initial = PATCH['stamp'](current)
    check('RC2 input or output digest', initial in (PATCH['INPUT'], PATCH['OUTPUT']))
    if initial == PATCH['INPUT']:
        pristine = wine
    original = sources(pristine) if pristine else {}
    if original:
        check('Negative control source digest', PATCH['stamp'](original) == PATCH['INPUT'])
    folder = tmp / 'prepared/wine'
    for name, text in (original or current).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    PATCH['apply'](folder)
    after = sources(folder)
    PATCH['apply'](folder)
    check('RC2 input transformed once', sources(folder) == after and PATCH['stamp'](after) == PATCH['OUTPUT'])
    # BCD 2026-12-16. Frame limit before, samples only after a successful
    # present. The pause hook must be outside the surface update lock.
    vk = after['dlls/win32u/vulkan.c']
    present = vk.split('static VkResult win32u_vkQueuePresentKHR(', 1)[1].split('\n}', 1)[0]
    hooks = ['madeira_vk_fps_cap_pace();', 'res = device->p_vkQueuePresentKHR(',
             'if (res >= VK_SUCCESS)\n    {', 'bcd_frame_ring_push();', 'client_surface_present(']
    check('RC2 frame pacing and frame statistics', all(present.count(hook) == 1 for hook in hooks) and
          all(present.index(a) < present.index(b) for a, b in zip(hooks, hooks[1:])))
    frame_test(engine, present, tmp)
    memory_test(vk, tmp)
    if initial == PATCH['OUTPUT']:
        check('The five files under test match this engine', current == after)
    here = tmp / 'fixture'
    here.mkdir()
    for name in ['harness.c', 'mock_icd.c', 'mock_icd.h']:
        shutil.copyfile(HOST / 'vulkan-wow64' / name, here / name)
    stub = HOST / 'vulkan-wow64/win32u_stubs.c'
    (here / stub.name).write_text(stubs(stub.read_text()))

    # Reuse the host harness builder, its three modes, negative control and
    # field-by-field DWARF check without touching the 11.4 fixture or Wine.
    fixture = HOST / 'check-vulkan-wow64.py'
    source = fixture.read_text()
    start = source.index('        def build(name, patched=True):')
    end = source.index('\nprint("PASS" if ok', start)
    body = textwrap.dedent(source[start:end])
    ns = dict(Path=Path, os=os, shutil=shutil, re=re, subprocess=subprocess, check=check,
              root=engine, wine=wine, tmp=tmp, here=here, geninc=wine / 'build-macos/include',
              after1=after, b=folder.parent, VERBOSE=False, CONTROL=bool(original),
              RELS=RELS, pristine=original.__getitem__)
    exec(compile(body, str(fixture), 'exec'), ns)
    check('Complete RC2 i386 ABI comparison', len(ns.get('both', [])) == len(ns.get('host', {})) == 746,
          'Requires llvm-dwarfdump and an unstripped RC2 i386 winevulkan.dll')
    print('PASS RC2 Vulkan (mock ICD)' + (' with unpatched control' if original else ''))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--pristine', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        run(args.engine.resolve(), args.pristine, Path(work))
