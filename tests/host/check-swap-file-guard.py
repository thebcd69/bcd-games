#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Build 1006 (MGS4 N0AFBG/8C1C18 & feedback MB689V): MADEIRA_SWAP_FILE cannot be clobbered by boolean/non-path config lines.

WineProcessBridge.m arms MADEIRA_SWAP_FILE with <tmp>/madeira-swap.bin when swap-mb >= 64, then exports env.* lines from
bcd.cfg and the game config. A user setting `env.MADEIRA_SWAP_FILE = 1` overwrote the backing-file path with "1", causing
virtual_ios.c ios_swap_init() to fail open("1") with errno 2 (tier OFF) and disabling swap completely.
"""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond):
    global ok
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        ok = False


bridge = (root / "app/Madeira/WineProcessBridge.m").read_text()
virt = (root / "build/ntdll-unix/virtual_ios.c").read_text()
gen = (root / "build/tools/gen-config-catalog.py").read_text()

check("WineProcessBridge tracks swapFileArmedByApp when arming swapPath",
      "BOOL swapFileArmedByApp = NO;" in bridge
      and 'setenv("MADEIRA_SWAP_FILE", swapPath.UTF8String, 1);\n                        swapFileArmedByApp = YES;' in bridge)
check("both bcd.cfg and game config loops ignore MADEIRA_SWAP_FILE when app-armed or non-absolute",
      bridge.count('strcmp(k.UTF8String, "MADEIRA_SWAP_FILE") == 0 && (swapFileArmedByApp || ![v hasPrefix:@"/"])') == 2)
check("virtual_ios.c ios_swap_init rejects non-absolute MADEIRA_SWAP_FILE with a clear hint",
      'if (f[0] != \'/\') { dprintf( 2, "[swap] ml1077 MADEIRA_SWAP_FILE=\\"%s\\" is not an absolute path' in virt)
check("gen-config-catalog.py documents env.MADEIRA_SWAP_FILE as an internal path",
      '"env.MADEIRA_SWAP_FILE":' in gen and "not a 0/1 switch" in gen)

print("PASS: swap file guard" if ok else "FAILED: swap file guard")
sys.exit(0 if ok else 1)
