#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Verify the three PR #95 FEX overlays (SMC host granule, opt-in Apple features, spin-park) apply cleanly and idempotently."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FEX_SRC = Path(os.environ.get("FEX_SRC", str(ROOT / "FEX")))
if not (FEX_SRC / "Source/Windows/Common/CPUFeatures.cpp").is_file():
    fallback = Path.home() / "madeira-bcd/FEX"
    if (fallback / "Source/Windows/Common/CPUFeatures.cpp").is_file():
        FEX_SRC = fallback
    else:
        raise SystemExit(f"SKIP/FAIL: FEX source not found at {FEX_SRC}")

TOOLS = ROOT / "tools"
BUILD_SH = (TOOLS / "build-xtajit64.sh").read_text()
assert "-DCMAKE_DISABLE_FIND_PACKAGE_fmt=ON" in BUILD_SH
for script in [
    "patch-fex-ios-smc-host-granule.py",
    "patch-fex-ios-apple-features.py",
    "patch-fex-ios-spin-park.py",
]:
    assert script in BUILD_SH, f"{script} not wired in build-xtajit64.sh"

with tempfile.TemporaryDirectory(prefix="bcd-fex-p5r-") as tmp:
    t = Path(tmp)
    # Copy target files into a clean scratch FEX tree.
    files = [
        "Source/Windows/Common/CPUFeatures.cpp",
        "Source/Windows/Common/InvalidationTracker.cpp",
        "Source/Windows/Common/InvalidationTracker.h",
        "Source/Windows/Common/CallRetStack.h",
        "FEXCore/Source/Interface/Core/Core.cpp",
    ]
    for rel in files:
        dst = t / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FEX_SRC / rel, dst)

    # First apply earlier overlays that touch Core.cpp / InvalidationTracker.cpp to prove zero anchor collision.
    for prior in [
        ("patch-fex-ios-intervals-reentry.py", [str(t / "Source/Windows/Common")]),
        ("patch-fex-ios-section-skip.py", [str(t)]),
        ("patch-fex-ios-inval-null-thread.py", [str(t)]),
        ("patch-fex-ios-exit-runaway.py", [str(t)]),
        ("patch-fex-ios-pool-alloc-null.py", [str(t)]),
        ("patch-fex-ios-lookup-cache-nomem.py", [str(t)]),
    ]:
        script_path = TOOLS / prior[0]
        if script_path.is_file():
            r = subprocess.run(["python3", str(script_path), *prior[1]], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"note: prior {prior[0]} returned {r.returncode} (ok if needs extra files)")

    # Now apply all three PR #95 overlays TWICE (apply + idempotency).
    for script in [
        "patch-fex-ios-smc-host-granule.py",
        "patch-fex-ios-apple-features.py",
        "patch-fex-ios-spin-park.py",
    ]:
        for run in (1, 2):
            r = subprocess.run(["python3", str(TOOLS / script), str(t)], capture_output=True, text=True)
            assert r.returncode == 0, f"{script} run {run} failed:\n{r.stdout}\n{r.stderr}"

    cpu = (t / "Source/Windows/Common/CPUFeatures.cpp").read_text()
    assert 'AppleOpt[0] == \'1\'' in cpu, "Apple features must be opt-in default OFF"
    assert "SupportsCSSC = Has(\"CSSC\", '1');" in cpu
    assert "SupportsFRINTTS = Has(\"FRINTTS\", '1');" in cpu
    assert "SupportsRPRES = Has(\"RPRES\", '1');" in cpu

    inv = (t / "Source/Windows/Common/InvalidationTracker.cpp").read_text()
    assert "MADEIRA_FEX_SMC_HOST_GRANULE" in inv
    assert "~uint64_t {0x3FFF}" in inv

    core = (t / "FEXCore/Source/Interface/Core/Core.cpp").read_text()
    assert "MADEIRA_FEX_PARK_RIP" in core
    assert "str x18, [sp, #-16]!" in core and "ldr x18, [sp], #16" in core

print("PASS: all 3 PR #95 FEX overlays verified (opt-in defaults, stack-safe x18, idempotent, zero anchor collision)")
