#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check mad_texture_view_id format-compatibility guard for Metal (KCD II 57V22R / YMMYN8)."""

from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
src = (root / "madeira-d3d12/src/pe/madeira_d3d12.c").read_text()
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)) if (detail and not cond) else ""))
    ok = ok and bool(cond)


start = src.index("static UINT64 mad_texture_view_id(struct mad_device *d, struct mad_resource *r, enum WMTTextureType want,\n"
                  "                                  UINT lvl0, UINT nlvl, UINT sl0, UINT nsl, enum WMTPixelFormat pf, UINT swz) {")
fn = src[start:src.index("\n}\n", start) + 3]
level_beyond = src[src.index("/* mip0-view-test:begin */"):src.index("/* mip0-view-test:end */") + len("/* mip0-view-test:end */")]
swz_macro = [ln for ln in src.splitlines() if ln.startswith("#define MAD_SWZ_IDENTITY")][0]

check("format-compatibility guard exists in mad_texture_view_id",
      "[madeira-d3d12] view-format-incompatible r#%u" in fn and "s_grp != w_grp" in fn)

harness = r'''
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned UINT; typedef uint64_t UINT64; typedef uint32_t UINT32; typedef long LONG; typedef uint64_t obj_handle_t;
typedef struct { int d; } CRITICAL_SECTION;
enum WMTTextureType { WMTTextureType2D = 2, WMTTextureType2DArray = 3, WMTTextureType2DMultisample = 4, WMTTextureTypeCube = 5, WMTTextureTypeCubeArray = 6,
                      WMTTextureType3D = 7, WMTTextureType2DMultisampleArray = 8 };
enum WMTPixelFormat {
    WMTPixelFormatRG8Unorm = 30,
    WMTPixelFormatR32Uint = 53,
    WMTPixelFormatRG16Float = 65,
    WMTPixelFormatRGBA8Unorm = 70,
    WMTPixelFormatBGRA8Unorm = 80,
    WMTPixelFormatBGRA8Unorm_sRGB = 81,
    WMTPixelFormatX32_Stencil8 = 261
};
enum WMTTextureSwizzle { WMTTextureSwizzleZero = 0 };
struct WMTTextureSwizzleChannels { enum WMTTextureSwizzle r, g, b, a; };
#define InterlockedIncrement(p) (__sync_add_and_fetch((p), 1))
#define EnterCriticalSection(c) ((void)(c))
#define LeaveCriticalSection(c) ((void)(c))
''' + swz_macro + r'''
static int nlog_fmt, ncalls;
static enum WMTPixelFormat last_pf;
static void d3d12_log(const char *fmt, ...) {
    if (strstr(fmt, "view-format-incompatible")) nlog_fmt++;
}
struct mad_device { CRITICAL_SECTION view_lock; };
struct mad_resource {
    obj_handle_t texture; int is_depth; enum WMTPixelFormat tex_pf; UINT tex_mips, tex_layers; enum WMTTextureType tex_type; UINT64 gpu_resource_id;
    unsigned nxview, xview_cap; struct mad_xview { UINT type, lvl0, nlvl, sl0, nsl, pf, swz; obj_handle_t tex; UINT64 id; } *xview;
    unsigned serial; const char *name; UINT width, height; struct { unsigned MipLevels; } desc;
};
static UINT64 next_id = 1000;
static LONG g_xview_live;
static obj_handle_t MTLTexture_newTextureView(obj_handle_t src, enum WMTPixelFormat pf, enum WMTTextureType type, uint16_t l0, uint16_t nl, uint16_t s0, uint16_t ns,
                                              struct WMTTextureSwizzleChannels sw, uint64_t *id) {
    (void)src; (void)type; (void)l0; (void)nl; (void)s0; (void)ns; (void)sw;
    last_pf = pf; ncalls++; *id = next_id++; return (obj_handle_t)next_id;
}
static void NSObject_release(obj_handle_t h) { (void)h; }
static void mad_resident(struct mad_device *d, obj_handle_t h) { (void)d; (void)h; }
static void mad_vmap_put_locked(struct mad_device *d, UINT64 id, UINT32 a, UINT32 b) { (void)d; (void)id; (void)a; (void)b; }
static void mad_view_census(const char *k, struct mad_resource *r, unsigned n) { (void)k; (void)r; (void)n; }
static int mad_view_grow(struct mad_resource *r, void **arr, unsigned *cap, unsigned need, size_t elem) {
    (void)r; if (need <= *cap) return 1; *arr = realloc(*arr, (size_t)need * elem); if (!*arr) return 0; *cap = need; return 1;
}
''' + level_beyond + "\n" + fn + r'''
int main(void) {
    struct mad_device dev = {{0}};
    struct mad_resource rg8 = { .texture = 1, .tex_pf = WMTPixelFormatRG8Unorm, .tex_mips = 1, .tex_layers = 4, .tex_type = WMTTextureType2DArray,
                                .gpu_resource_id = 42, .serial = 1, .name = "rt", .width = 1112, .height = 832 };
    int fail = 0;
#define CHECK(c, m) do { if (c) printf("ok   %s\n", m); else { printf("FAIL %s\n", m); fail++; } } while (0)
    /* KCD II whole resource incompatible view: returns gpu_resource_id directly without calling Metal */
    UINT64 id1 = mad_texture_view_id(&dev, &rg8, WMTTextureType2DArray, 0, 1, 0, 4, WMTPixelFormatR32Uint, 0);
    CHECK(id1 == 42 && ncalls == 0 && nlog_fmt == 1, "KCD II whole incompatible RG8->R32Uint view falls back to resource id");

    /* KCD II sub-slice incompatible view: falls back to RG8Unorm instead of R32Uint */
    UINT64 id2 = mad_texture_view_id(&dev, &rg8, WMTTextureType2DArray, 0, 1, 1, 1, WMTPixelFormatR32Uint, 0);
    CHECK(id2 >= 1000 && ncalls == 1 && last_pf == WMTPixelFormatRG8Unorm && nlog_fmt == 2,
          "KCD II sub-slice incompatible RG8->R32Uint view uses tex_pf (30)");

    /* Compatible 32-bit reinterpretations pass through untouched */
    struct mad_resource rgba8 = { .texture = 2, .tex_pf = WMTPixelFormatRGBA8Unorm, .tex_mips = 1, .tex_layers = 1, .tex_type = WMTTextureType2D,
                                  .gpu_resource_id = 99, .serial = 2, .name = "tex32", .width = 64, .height = 64 };
    UINT64 id3 = mad_texture_view_id(&dev, &rgba8, WMTTextureType2D, 0, 1, 0, 1, WMTPixelFormatR32Uint, 0);
    CHECK(id3 >= 1000 && ncalls == 2 && last_pf == WMTPixelFormatR32Uint && nlog_fmt == 2,
          "compatible RGBA8Unorm->R32Uint view passes through unchanged");
    UINT64 id4 = mad_texture_view_id(&dev, &rgba8, WMTTextureType2D, 0, 1, 0, 1, WMTPixelFormatRG16Float, 0);
    CHECK(id4 >= 1000 && ncalls == 3 && last_pf == WMTPixelFormatRG16Float && nlog_fmt == 2,
          "compatible RGBA8Unorm->RG16Float view passes through unchanged");
    return fail ? 1 : 0;
}
'''

with tempfile.TemporaryDirectory(prefix="bcd-d3d12-fmt-") as tmp:
    t = Path(tmp)
    c_file = t / "fmt.c"
    exe = t / "fmt"
    c_file.write_text(harness)
    cc = subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(c_file), "-o", str(exe)], capture_output=True, text=True)
    check("host format compatibility test compiles", cc.returncode == 0, cc.stderr)
    if cc.returncode == 0:
        res = subprocess.run([str(exe)], capture_output=True, text=True)
        print(res.stdout, end="")
        check("host format compatibility test passes", res.returncode == 0, res.stderr)

print("PASS: d3d12 view format compat" if ok else "FAILED: d3d12 view format compat")
sys.exit(0 if ok else 1)
