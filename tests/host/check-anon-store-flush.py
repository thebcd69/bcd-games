#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check env.MADEIRA_ANON_STORE_FLUSH = 1 (Atomfall, issue #87): off by default, hardened for pool-low, DLL images, and reads."""

from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
src = (root / "build/ntdll-unix/signal_arm64_ios.c").read_text()
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)) if (detail and not cond) else ""))
    ok = ok and bool(cond)


check('the switch is read once, by name', src.count('getenv( "MADEIRA_ANON_STORE_FLUSH" )') == 1)
check('pool-low and pool-image exclusions are present',
      "ios_jit_low_contains( (uintptr_t)fault_pc )" in src and "!ios_jit_pool_image_pc( (uintptr_t)fault_pc, NULL )" in src)
check('write-only ESR check and non-TXM bus_handler guard are present',
      "ios_anon_store_is_write( thread )" in src
      and "int aliased = (ios_alias_honor_prot_on() || ios_anon_store_flush_on()) && ios_addr_in_exec_alias( (uintptr_t)siginfo->si_addr );" in src)

say_start = src.index("static int ios_anon_store_page_say( unsigned long long addr )")
should_start = src.index("static int ios_anon_store_should_hand( thread_t thread, unsigned long long addr )")
say_fn = src[say_start:src.index("static int ios_anon_store_is_write(")]
should_fn = src[should_start:src.index("#endif", should_start)]

branch_start = src.index("if (ios_anon_store_flush_on() && !in_jit)")
branch_end = src.index("/* build 623 (Slay the Spire 2", branch_start)
branch = src[branch_start:branch_end]

harness = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define STDERR_FILENO 2
static int logged;
#define dprintf(fd, ...) do { logged++; } while (0)
typedef unsigned thread_t;
static int g_flush_on, g_in_low, g_in_pool_img, g_is_write = 1, g_alias_match = 1;
static int ios_anon_store_flush_on(void) { return g_flush_on; }
static int ios_jit_low_contains(uintptr_t a) { (void)a; return g_in_low; }
static int ios_jit_pool_image_pc(uintptr_t pc, uintptr_t *out) { (void)pc; (void)out; return g_in_pool_img; }
static int ios_anon_store_is_write(thread_t t) { (void)t; return g_is_write; }
static uintptr_t ios_jit_anon_alias_lookup(uintptr_t a) { return g_alias_match ? (a + 0x100000ull) : 0; }
static volatile unsigned ios_anon_store_handed;
static struct { thread_t thread; unsigned long long addr; unsigned n; } ios_anon_store_last[64];
''' + say_fn + "\n" + should_fn + r'''
static int run_step(thread_t thread, int in_jit, uintptr_t fault_pc, uint64_t fault_addr, uint32_t insn, int *handed_out)
{
    uintptr_t rx = 0x160000000ull, sz = 0x1000000ull;
    uintptr_t rw_addr = (uintptr_t)(fault_addr + 0x100000ull);
    int anon_cas_handoff = 0, fell_through_to_emulate = 0;
''' + branch + r'''
    fell_through_to_emulate = 1;
anon_store_handed: ;
    *handed_out = anon_cas_handoff;
    return fell_through_to_emulate;
}

int main(void)
{
    int fail = 0, handed = 0, emu = 0;
#define CHECK(c, m) do { if (c) printf("ok   %s\n", m); else { printf("FAIL %s\n", m); fail++; } } while (0)
    /* 1. Default OFF: immediately emulates without handing off */
    g_flush_on = 0;
    emu = run_step(1, 0, 0x160001000ull, 0x702eb20014ull, 0xb9000000u, &handed);
    CHECK(emu == 1 && handed == 0, "off: never hands off, emulates directly");

    /* 2. ON in main JIT pool: 3 hand-offs then 4th emulates */
    g_flush_on = 1; g_in_low = 0; g_in_pool_img = 0; g_is_write = 1; g_alias_match = 1;
    for (int i = 1; i <= 3; i++) {
        emu = run_step(0x11, 0, 0x160001000ull, 0x702eb20014ull, 0xb9000000u, &handed);
        CHECK(emu == 0 && handed == 1, "on (main pool): hand-off attempt leaves emulate skipped");
    }
    emu = run_step(0x11, 0, 0x160001000ull, 0x702eb20014ull, 0xb9000000u, &handed);
    CHECK(emu == 1 && handed == 0, "on (main pool): 4th arrival emulates cleanly");

    /* 3. ON in pool-low (region C): still hands off cleanly */
    g_in_low = 1;
    emu = run_step(0x22, 0, 0x140001000ull, 0x702eb20020ull, 0xb9000000u, &handed);
    CHECK(emu == 0 && handed == 1, "on (pool-low): region C translated block is handed to FEX");
    g_in_low = 0;

    /* 4. Excluded cases: pool-copied DLL, read fault, in_jit */
    g_in_pool_img = 1;
    emu = run_step(0x33, 0, 0x160001000ull, 0x702eb20030ull, 0xb9000000u, &handed);
    CHECK(emu == 1 && handed == 0, "on: pool-copied ARM64EC DLL code never delays writes");
    g_in_pool_img = 0;

    g_is_write = 0;
    emu = run_step(0x44, 0, 0x160001000ull, 0x702eb20040ull, 0xb9400000u, &handed);
    CHECK(emu == 1 && handed == 0, "on: load / read faults are never handed off");
    g_is_write = 1;

    emu = run_step(0x55, 1, 0x160001000ull, 0x702eb20050ull, 0xb9000000u, &handed);
    CHECK(emu == 1 && handed == 0, "on: in_jit pool writes are excluded");
    return fail ? 1 : 0;
}
'''

with tempfile.TemporaryDirectory(prefix="bcd-anon-store-") as tmp:
    t = Path(tmp)
    c_file = t / "test.c"
    exe = t / "test"
    c_file.write_text(harness)
    cc = subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(c_file), "-o", str(exe)], capture_output=True, text=True)
    check("host branch compiles cleanly", cc.returncode == 0, cc.stderr)
    if cc.returncode == 0:
        res = subprocess.run([str(exe)], capture_output=True, text=True)
        print(res.stdout, end="")
        check("host branch behavior passes", res.returncode == 0, res.stderr)

print("PASS: anon-store-flush" if ok else "FAILED: anon-store-flush")
sys.exit(0 if ok else 1)
