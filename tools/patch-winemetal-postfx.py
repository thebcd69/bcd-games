#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""postfx (opt-in native Metal Post-FX + .cube 3D LUT): routes through winemetal's present-fx emitter when
MADEIRA_POSTFX=1 is set for the session and a Post-FX effect or LUT is active in BCDPostFXEngine.

When off (default for all games unless Post-FX is turned on), bcd_postfx_is_active() is 0 and
MADEIRA_POSTFX is unset: zero extra textures, passes, or behavior changes occur.
Runs after tools/patch-winemetal-frames-made.py. Idempotent; fails by name if an anchor moved.
"""
import pathlib
import sys

PATH = pathlib.Path("dxmt/src/winemetal/unix/winemetal_unix.c")
MARKER = "madeira-bcd: postfx"
NEEDS = "madeira-bcd: present-fx"

A_ON = """static int madeira_pfx_on(void) {
  return madeira_fgl_mode() && !wmtr_enabled() && !atomic_load_explicit(&g_pfx_broken, memory_order_relaxed);
}
"""
NEW_ON = """/* """ + MARKER + """ (tools/patch-winemetal-postfx.py): weak hooks into app's Metal Post-FX engine (inert when off) */
static _Atomic int g_postfx_env = -1;
static int madeira_postfx_env_on(void) {
  int v = atomic_load_explicit(&g_postfx_env, memory_order_relaxed);
  if (v < 0) {
    const char *e = getenv("MADEIRA_POSTFX");
    int next = (e && e[0] == '1' && !e[1]) ? 1 : 0;
    atomic_compare_exchange_strong(&g_postfx_env, &v, next);
    v = next;
  }
  return v;
}
static int madeira_postfx_active(void) {
  extern int bcd_postfx_is_active(void) __attribute__((weak_import));
  return bcd_postfx_is_active && bcd_postfx_is_active();
}
static int madeira_postfx_apply(id<MTLCommandBuffer> cb, id<MTLTexture> src, id<MTLTexture> dst) {
  extern int bcd_postfx_encode(void *cb_ptr, void *src_ptr, void *dst_ptr, int flip_y) __attribute__((weak_import));
  if (!bcd_postfx_encode || !madeira_postfx_active()) return 0;
  return bcd_postfx_encode((__bridge void *)cb, (__bridge void *)src, (__bridge void *)dst, 0);
}
static int madeira_pfx_on(void) {
  return (madeira_fgl_mode() || madeira_postfx_env_on()) && !wmtr_enabled() && !atomic_load_explicit(&g_pfx_broken, memory_order_relaxed);
}
"""

A_RESET = """void madeira_pfx_session_reset(void) {
  atomic_store_explicit(&g_pfx_up_mode, -1, memory_order_relaxed);
  atomic_store_explicit(&g_pfx_broken, 0, memory_order_relaxed);
}
"""
NEW_RESET = """void madeira_pfx_session_reset(void) {
  atomic_store_explicit(&g_pfx_up_mode, -1, memory_order_relaxed);
  atomic_store_explicit(&g_pfx_broken, 0, memory_order_relaxed);
  atomic_store_explicit(&g_postfx_env, -1, memory_order_relaxed);   /* """ + MARKER + """ */
}
"""

A_NEXT = "  if (!enlarged && ow == vw && oh == vh && !madeira_fg_enabled() && !atomic_load_explicit(&g_pfx_force, memory_order_relaxed))\n"
NEW_NEXT = ("  if (!madeira_fgl_mode() && !madeira_postfx_active()) return 0;   /* " + MARKER + ": keep native drawable when present-fx and post-fx are off */\n"
            "  if (!enlarged && ow == vw && oh == vh && !madeira_fg_enabled() && !atomic_load_explicit(&g_pfx_force, memory_order_relaxed) && !madeira_postfx_active())   /* " + MARKER + " */\n")

A_COPY = """  if (iw == ow && ih == oh && src.pixelFormat == dst.pixelFormat) {
    id<MTLBlitCommandEncoder> blit = [cb blitCommandEncoder];
    [blit copyFromTexture:src toTexture:dst];
    [blit endEncoding];
"""
NEW_COPY = """  if (iw == ow && ih == oh && src.pixelFormat == dst.pixelFormat) {
    if (madeira_postfx_apply(cb, src, dst)) {   /* """ + MARKER + """ */
      atomic_fetch_add_explicit(&g_pfx_copied, 1, memory_order_relaxed);
      if (e) atomic_store_explicit(&e->kind, 0, memory_order_relaxed);
      return 1;
    }
    id<MTLBlitCommandEncoder> blit = [cb blitCommandEncoder];
    [blit copyFromTexture:src toTexture:dst];
    [blit endEncoding];
"""

A_SCALER = """      [scaler encodeToCommandBuffer:cb];
      blit = [cb blitCommandEncoder];
      [blit copyFromTexture:e->up toTexture:dst];
      [blit endEncoding];
"""
NEW_SCALER = """      [scaler encodeToCommandBuffer:cb];
      if (!madeira_postfx_apply(cb, e->up, dst)) {   /* """ + MARKER + """ */
        blit = [cb blitCommandEncoder];
        [blit copyFromTexture:e->up toTexture:dst];
        [blit endEncoding];
      }
"""

A_BIL = "    } else if ((pso = madeira_pfx_bilinear(dev, dst.pixelFormat))) {\n"
NEW_BIL = """    } else if (madeira_postfx_active() && madeira_postfx_apply(cb, src, dst)) {   /* """ + MARKER + """ */
      kind = 2;
    } else if ((pso = madeira_pfx_bilinear(dev, dst.pixelFormat))) {
"""

A_CTL30 = """  case 30: {  /* madeira-bcd: present-fx"""
A_CTL30_ON = """    on = madeira_pfx_on();
    if (on) madeira_pfx_up_init();"""
NEW_CTL30_ON = """    on = madeira_fgl_mode() && !wmtr_enabled() && !atomic_load_explicit(&g_pfx_broken, memory_order_relaxed);   /* """ + MARKER + """ */
    if (on) madeira_pfx_up_init();"""

PAIRS = (
    ("madeira_pfx_on", A_ON, NEW_ON),
    ("session_reset", A_RESET, NEW_RESET),
    ("nextDrawable stand-in gate", A_NEXT, NEW_NEXT),
    ("1:1 emit", A_COPY, NEW_COPY),
    ("scaler emit", A_SCALER, NEW_SCALER),
    ("bilinear emit", A_BIL, NEW_BIL),
    ("MadeiraCtl op 30", A_CTL30_ON, NEW_CTL30_ON),
)


def main():
    if not PATH.exists():
        print(f"::error::{PATH} not found (run from the repository root)")
        return 1
    s = PATH.read_text()
    if MARKER in s:
        print(f"{PATH}: postfx already patched")
        return 0
    if NEEDS not in s:
        if "madeira_fg_other_layer" not in s:
            print(f"{PATH}: no present-fx in this tree (older dxmt checkout): postfx is left out")
            return 0
        print(f"::error::{PATH}: tools/patch-winemetal-present-fx.py has to run first")
        return 1
    for name, anchor, _ in PAIRS:
        if s.count(anchor) != 1:
            print(f"::error::{PATH}: {name} anchor found {s.count(anchor)} times, not once -- review tools/patch-winemetal-postfx.py")
            return 1
    for _, anchor, new in PAIRS:
        s = s.replace(anchor, new, 1)
    PATH.write_text(s)
    print(f"{PATH}: postfx patched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
