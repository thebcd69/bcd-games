#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the shipped compatibility format, FPS collector and read-only Steam wire types."""

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app/Madeira"
TESTS = ROOT / "tests/host"
swift = shutil.which("swiftc")
if not swift:
    raise SystemExit("swiftc is needed")

with tempfile.TemporaryDirectory(prefix="bcd-tester-features-") as scratch:
    for name, sources in (
        ("compatibility", [APP / "BCDCompatibilityCore.swift", APP / "FeedbackUploadCore.swift",
                           TESTS / "bcd_compatibility_checks.swift"]),
        ("fps", [APP / "BCDPerfTraceCore.swift", TESTS / "bcd_performance_checks.swift"]),
        ("achievements", [APP / "SwiftSteam/Core/SteamError.swift", APP / "SwiftSteam/Proto/SteamProtoMessages.swift",
                          APP / "BCDAchievements/BCDAchievementWire.swift", TESTS / "bcd_achievement_checks.swift"]),
    ):
        exe = Path(scratch) / name
        subprocess.run([swift, "-O", *sources, "-o", exe], check=True)
        subprocess.run([exe], check=True)

subprocess.run(["python3", str(ROOT / "tools/audit-compatibility-inbox.py"), "--verify-only"], check=True)
