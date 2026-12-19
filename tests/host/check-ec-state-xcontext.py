#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Verify Wine 12 ARM64EC ec_state() sits past struct xcontext inside the CPU-area page.

In Wine 12 dispatch_emulation() initializes get_arm64ec_cpu_area()->ContextAmd64 as a full
struct xcontext (ARM64EC_NT_CONTEXT + CONTEXT_EX + 64-byte-aligned XSTATE, 0x670 bytes).
When ec_state() only skipped sizeof(ARM64EC_NT_CONTEXT) (0x4d0), KiUserEmulationDispatcher
overwrote ec_win.lo/hi/emu_lo with CONTEXT_EX (0x00000630fffffb30 / 0x000004d0fffffb30 /
0x0000014000000020) and ec_stack_window_begin() clobbered ContextAmd64's CONTEXT_EX/XSTATE.
"""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
wine = Path(os.environ["WINE_SRC"]) if os.environ.get("WINE_SRC") else (
    root / "wine" if (root / "wine/dlls/ntdll/signal_arm64ec.c").is_file() else Path.home() / "madeira-bcd/wine"
)
workflow = (root / ".github/workflows/build-ipa.yml").read_text()
assert "python3 tests/host/check-ec-state-xcontext.py" in workflow

rules = (root / "build/tools/autotune_rules.py").read_text()
assert '"id": "ec-state-xcontext-overlap"' in rules
assert '"fixedIn": 1021' in rules
fixture = root / "tests/fixtures/autotune/got-ec-state-xcontext-overlap-2026-12-17.log"
assert fixture.is_file(), f"missing fixture {fixture}"

sig_path = wine / "dlls/ntdll/signal_arm64ec.c"
if not sig_path.is_file():
    print("Source wiring PASS. Wine tree checks require WINE_SRC or ~/madeira-bcd/wine.")
    sys.exit(0)

sig = sig_path.read_text()
assert "C_ASSERT( sizeof(struct xcontext) == 0x670 );" in sig
assert "struct xcontext *context = (void *)get_arm64ec_cpu_area()->ContextAmd64;" in sig

m = re.search(
    r"static inline struct ec_thread_state \*ec_state\(\s*void\s*\)\s*\{(?P<body>.*?)\n\}",
    sig,
    re.S,
)
assert m, "ec_state() not found in signal_arm64ec.c"
body = m.group("body")
assert "sizeof(struct xcontext)" in body, f"ec_state() must skip sizeof(struct xcontext): {body}"
assert "sizeof(ARM64EC_NT_CONTEXT)" not in body, f"ec_state() still uses ARM64EC_NT_CONTEXT: {body}"
assert re.search(
    r"C_ASSERT\s*\(\s*FIELD_OFFSET\(\s*CHPE_V2_CPU_AREA_INFO,\s*EmulatorDataInline\s*\)\s*"
    r"\+\s*sizeof\(struct xcontext\)\s*\+\s*16\s*\+\s*sizeof\(struct ec_thread_state\)\s*<=\s*0x1000\s*\)",
    sig,
), "missing compile-time page bound C_ASSERT for ec_thread_state"

HARNESS = r'''
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint64_t ULONG_PTR;
typedef uint64_t ULONG64;
typedef uint32_t ULONG;
typedef int32_t LONG;
typedef int BOOL;

#define FIELD_OFFSET(type, field) ((size_t)offsetof(type, field))

typedef struct {
    uint8_t bytes[0x4d0];
} ARM64EC_NT_CONTEXT;
typedef ARM64EC_NT_CONTEXT CONTEXT;

typedef struct {
    LONG Offset;
    ULONG Length;
} CONTEXT_CHUNK;

typedef struct {
    CONTEXT_CHUNK All;
    CONTEXT_CHUNK Legacy;
    CONTEXT_CHUNK XState;
    ULONG64 align;
} CONTEXT_EX;

typedef struct {
    ULONG64 Mask;
    ULONG64 CompactionMask;
    ULONG64 Reserved[6];
    uint8_t YmmContext[16 * 16];
} XSTATE;

struct xcontext {
    ARM64EC_NT_CONTEXT c;
    CONTEXT_EX c_ex;
    char xs[sizeof(XSTATE) + 64];
};

_Static_assert(sizeof(ARM64EC_NT_CONTEXT) == 0x4d0, "ARM64EC_NT_CONTEXT size");
_Static_assert(sizeof(CONTEXT_EX) == 0x20, "CONTEXT_EX size");
_Static_assert(sizeof(XSTATE) == 0x140, "XSTATE size");
_Static_assert(sizeof(struct xcontext) == 0x670, "struct xcontext size");

typedef struct {
    uint8_t pad[0x50];
    ULONG64 EmulatorDataInline;
} CHPE_V2_CPU_AREA_INFO;

_Static_assert(FIELD_OFFSET(CHPE_V2_CPU_AREA_INFO, EmulatorDataInline) == 0x50, "EmulatorDataInline offset");

struct ec_stack_window {
    ULONG_PTR lo, hi;
    ULONG_PTR emu_lo, emu_hi;
    ULONG_PTR last_frame;
    ULONG_PTR last_pc;
    ULONG steps, budget;
    ULONG repeats;
    BOOL on_emu;
};

struct ec_thread_state {
    struct ec_stack_window win;
    int root_used;
};

static CHPE_V2_CPU_AREA_INFO *g_area;
static inline CHPE_V2_CPU_AREA_INFO *get_arm64ec_cpu_area(void) { return g_area; }
static struct ec_thread_state ec_state_fallback;

static inline struct ec_thread_state *ec_state(void)
{
@EC_STATE_BODY@
}

static void sim_init_xcontext(struct xcontext *ctx)
{
    XSTATE *xs = (XSTATE *)(((ULONG_PTR)ctx->xs + 63) & ~63ull);
    memset(&ctx->c, 0x5a, sizeof(ctx->c));
    ctx->c_ex.Legacy.Length = sizeof(CONTEXT);
    ctx->c_ex.Legacy.Offset = -(LONG)sizeof(CONTEXT);
    ctx->c_ex.XState.Length = sizeof(*xs);
    ctx->c_ex.XState.Offset = (ULONG)((char *)xs - (char *)&ctx->c_ex);
    ctx->c_ex.All.Offset = ctx->c_ex.Legacy.Offset;
    ctx->c_ex.All.Length = sizeof(CONTEXT) + ctx->c_ex.XState.Offset + ctx->c_ex.XState.Length;
    xs->Mask = 4;
    xs->CompactionMask = 0;
    memset(xs->Reserved, 0, sizeof(xs->Reserved));
    memset(xs->YmmContext, 0xa5, sizeof(xs->YmmContext));
}

int main(void)
{
    _Alignas(4096) uint8_t page[0x1000];
    memset(page, 0, sizeof(page));
    g_area = (CHPE_V2_CPU_AREA_INFO *)page;

    struct xcontext *xctx = (struct xcontext *)&g_area->EmulatorDataInline;
    struct ec_thread_state *st = ec_state();
    uintptr_t xctx_start = (uintptr_t)xctx - (uintptr_t)page;
    uintptr_t xctx_end = xctx_start + sizeof(*xctx);
    uintptr_t st_start = (uintptr_t)st - (uintptr_t)page;
    uintptr_t st_end = st_start + sizeof(*st);

    assert((st_start & 15) == 0);
    assert(st_start >= xctx_end);
    assert(st_end <= 0x1000);

    /* Confirm the old +sizeof(ARM64EC_NT_CONTEXT) offset reproduces C8RT0Z's exact hex corruption. */
    struct ec_thread_state *old_buggy = (struct ec_thread_state *)(page + 0x50 + sizeof(ARM64EC_NT_CONTEXT));
    old_buggy->win.emu_hi = 0x00000071FE270000ull;
    sim_init_xcontext(xctx);
    assert(old_buggy->win.lo == 0x00000630FFFFFB30ull);
    assert(old_buggy->win.hi == 0x000004D0FFFFFB30ull);
    assert(old_buggy->win.emu_lo == 0x0000014000000020ull);
    assert(old_buggy->win.emu_hi == 0x00000071FE270000ull);

    /* Now verify the fixed ec_state() is 100% isolated in both directions. */
    st->win.lo = 0x0000007027210000ull;
    st->win.hi = 0x0000007027A10000ull;
    st->win.emu_lo = 0x00000071FE230000ull;
    st->win.emu_hi = 0x00000071FE270000ull;
    st->win.budget = 65536;
    st->root_used = 1;

    sim_init_xcontext(xctx);
    assert(st->win.lo == 0x0000007027210000ull);
    assert(st->win.hi == 0x0000007027A10000ull);
    assert(st->win.emu_lo == 0x00000071FE230000ull);
    assert(st->win.emu_hi == 0x00000071FE270000ull);
    assert(st->win.budget == 65536);
    assert(st->root_used == 1);

    uint8_t xctx_snap[sizeof(struct xcontext)];
    memcpy(xctx_snap, xctx, sizeof(xctx_snap));
    memset(st, 0xee, sizeof(*st));
    assert(memcmp(xctx_snap, xctx, sizeof(xctx_snap)) == 0);

    printf("PASS: ec_state [0x%zx..0x%zx) disjoint from xcontext [0x%zx..0x%zx) within 0x1000 CPU-area page\n",
           st_start, st_end, xctx_start, xctx_end);
    return 0;
}
'''

with tempfile.TemporaryDirectory(prefix="bcd-ec-xctx-") as tmp:
    src = Path(tmp) / "ec_xctx.c"
    exe = Path(tmp) / "ec_xctx"
    src.write_text(HARNESS.replace("@EC_STATE_BODY@", body))
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", str(src), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
