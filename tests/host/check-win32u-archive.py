#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Build a tiny iOS archive twice, including an unused object and a missing-library control."""
from pathlib import Path
import subprocess
import tempfile

source = Path(__file__).resolve().parents[2] / "build/win32u-unix/build.sh"


def run(*cmd, ok=True):
    out = subprocess.run(cmd, capture_output=True, text=True)
    if (out.returncode == 0) != ok:
        raise AssertionError(f"unexpected status {out.returncode} in {cmd}\n{out.stdout}{out.stderr}")
    return out.stdout + out.stderr


with tempfile.TemporaryDirectory(prefix="win32u-archive-") as temp:
    tree = Path(temp) / "test tree"
    work = tree / "build/win32u-unix"
    obj = work / "obj"
    ft = tree / "build/freetype-ios/build"
    dll = tree / "wine/dlls/win32u"
    app = tree / "app/Madeira"
    shims = tree / "build/ntdll-unix/shims"
    for d in (obj, ft, dll / "dibdrv", app, shims):
        d.mkdir(exist_ok=True, parents=True)
    (work / "build.sh").write_bytes(source.read_bytes())
    (work / "config_ios.h").touch()
    (shims / "wine_ios_exit.h").touch()
    (work / "opengl_ios.c").write_text("int driver(void) { return 1; }\n")
    (dll / "sample.c").write_text("extern int font(void); int sample(void) { return font(); }\n")
    (dll / "dibdrv/sample.c").write_text("int dib(void) { return 1; }\n")
    (ft / "font.c").write_text("int font(void) { return 1; }\n")
    sdk = run("xcrun", "--sdk", "iphoneos", "--show-sdk-path").strip()
    sdk_version = run("xcrun", "--sdk", "iphoneos", "--show-sdk-version").strip()
    run("xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64", "-isysroot", sdk,
        "-miphoneos-version-min=17.0", "-c", ft / "font.c", "-o", ft / "font.o")
    archive = app / "libwin32u_unix.a"
    assert "Missing iOS FreeType" in run("bash", work / "build.sh", ok=False)
    assert not archive.exists()
    run("libtool", "-static", "-o", ft / "libfreetype.a", ft / "font.o")
    # A stale object from a previous source list must not be merged.
    (obj / "stale.o").write_bytes((ft / "font.o").read_bytes())
    first = None
    for attempt in range(2):
        run("bash", work / "build.sh")
        members = run("ar", "-t", archive).splitlines()
        assert "stale.o" not in members and members.count("font.o") == 1
        assert "sample.o" in members and "dibdrv_sample.o" in members
        run("xcrun", "--sdk", "iphoneos", "ld", "-r", "-arch", "arm64",
            "-platform_version", "ios", "17.0", sdk_version, "-o", tree / "combined.o", "-all_load", archive)
        assert "_font" not in run("nm", "-u", tree / "combined.o")
        if first is None:
            first = archive.read_bytes()
        assert first == archive.read_bytes()

print("PASS: missing FreeType refused, stale member ignored and two full archive links identical")
