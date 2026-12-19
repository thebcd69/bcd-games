#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check tools/patch-wine-battery-ios.py idempotency and CoreFoundation NULL guards."""

import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
wine = Path(os.environ["WINE_SRC"]) if os.environ.get("WINE_SRC") else (
    root / "wine" if (root / "wine/dlls/ntdll/unix/system.c").is_file() else Path.home() / "madeira-bcd/wine"
)
tool = root / "tools/patch-wine-battery-ios.py"
workflow = (root / ".github/workflows/build-ipa.yml").read_text()
assert "python3 tests/host/check-wine-battery-ios.py" in workflow
baked_src = (wine / "dlls/ntdll/unix/system.c").read_text() if (wine / "dlls/ntdll/unix/system.c").is_file() else ""
assert (f"python3 tools/{tool.name} wine/dlls/ntdll/unix/system.c" in workflow
        or ("TARGET_OS_IPHONE" in baked_src and "fill_battery_state" in baked_src))

if not (wine / "dlls/ntdll/unix/system.c").is_file():
    print("Source wiring PASS. Wine tree checks require WINE_SRC or ~/madeira-bcd/wine.")
    sys.exit(0)

original = subprocess.check_output(["git", "-C", str(wine), "show", "HEAD:dlls/ntdll/unix/system.c"], text=True)
patched_fn = runpy.run_path(str(tool))["patched"]
once = patched_fn(original)
if "TARGET_OS_IPHONE" in original and "fill_battery_state" in original:
    assert once == original and patched_fn(once) == once
else:
    assert once != original and patched_fn(once) == once
assert "TARGET_OS_IPHONE" in once and "return STATUS_NOT_IMPLEMENTED;" in once

if sys.platform != "darwin":
    print("Patch idempotency PASS. CoreFoundation compile check requires macOS.")
    sys.exit(0)

apple_block = once.rindex("#elif defined(__APPLE__)")
start = once.index("static NTSTATUS fill_battery_state( SYSTEM_BATTERY_STATE *bs )", apple_block)
end = once.index("\n}\n", start) + 3
fn_body = once[start:end]

with tempfile.TemporaryDirectory(prefix="bcd-battery-ios-") as tmp:
    c_file = Path(tmp) / "bat.c"
    c_file.write_text(r'''
#include <TargetConditionals.h>
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/ps/IOPowerSources.h>
#include <IOKit/ps/IOPSKeys.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
typedef int NTSTATUS;
typedef int BOOLEAN;
typedef uint32_t ULONG;
#ifndef FALSE
#define FALSE 0
#define TRUE 1
#endif
#define STATUS_SUCCESS 0
#define STATUS_ACCESS_DENIED ((NTSTATUS)0xC0000022)
#define STATUS_NOT_IMPLEMENTED ((NTSTATUS)0xC0000002)
#define FIXME(...) ((void)0)
typedef struct {
    BOOLEAN AcOnLine, BatteryPresent, Charging, Discharging;
    uint32_t MaxCapacity, RemainingCapacity, Rate, EstimatedTime, DefaultAlert1, DefaultAlert2;
} SYSTEM_BATTERY_STATE;
''' + fn_body + r'''
int main(void) {
    SYSTEM_BATTERY_STATE bs = {0};
#if defined(TARGET_OS_IPHONE) && TARGET_OS_IPHONE
    assert(fill_battery_state(&bs) == STATUS_NOT_IMPLEMENTED);
#else
    (void)fill_battery_state(&bs);
#endif
    puts("PASS: fill_battery_state compiles cleanly with iOS and NULL guards");
    return 0;
}
''')
    exe = Path(tmp) / "bat"
    cc = subprocess.run(["cc", "-O2", "-framework", "CoreFoundation", "-framework", "IOKit", str(c_file), "-o", str(exe)],
                        capture_output=True, text=True)
    assert cc.returncode == 0, cc.stderr
    res = subprocess.run([str(exe)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    print(res.stdout, end="")
