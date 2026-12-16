#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Verify BCD's native Swift aspect ratio mod catalog, INI rewriter, WINEDLLOVERRIDES merger, and safe installer."""

import hashlib
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app/Madeira"
ITCH = APP / "SwiftItch"

# 1. Static repo/packaging integrity checks.
catalog_path = APP / "aspect-ratio-catalog.json"
assert catalog_path.is_file(), "Missing app/Madeira/aspect-ratio-catalog.json"
catalog_bytes = catalog_path.read_bytes()
catalog_sha = hashlib.sha256(catalog_bytes).hexdigest()
core_swift = (APP / "BCDAspectRatioMods.swift").read_text()
assert f'pinnedCatalogSHA256 = "{catalog_sha}"' in core_swift, f"Catalog SHA mismatch with BCDAspectRatioMods.swift: {catalog_sha}"
catalog = json.loads(catalog_bytes.decode("utf-8"))
assert catalog["schema_version"] == 3 and len(catalog["mods"]) == 208

pbx = (ROOT / "app/Madeira.xcodeproj/project.pbxproj").read_text()
for name in [
    "BCDAspectRatioMods.swift",
    "BCDAspectRatioInstaller.swift",
    "BCDAspectRatioModsLive.swift",
    "aspect-ratio-catalog.json in Resources",
]:
    assert name in pbx, f"Missing from project.pbxproj: {name}"

assert "BCDAspectRatioModsLive.installedModsPreventMove(" in (APP / "ExternalDrives.swift").read_text()
assert (ROOT / "LICENSES/MIT-SteamAnyAspectRatioMods.txt").is_file()
assert "SteamAnyAspectRatioMods" in (ROOT / "THIRD-PARTY-NOTICES.md").read_text()
print(f"ok static packaging, pinned SHA ({catalog_sha[:12]}), license and GameMover guard verified")

# 2. Build fixture ZIPs and compile+run the Swift host test suite on Darwin.
with tempfile.TemporaryDirectory(prefix="bcd-aspect-ratio-") as directory:
    work = Path(directory)
    archives = work / "archives"
    archives.mkdir()

    def make_zip(name, entries):
        path = archives / f"{name}.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for item, contents in entries:
                zf.writestr(item, contents)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (archives / f"{name}.sha256").write_text(digest)
        return path, digest

    # Archive A: destination + mirror + INI pixels + ASI plugin
    make_zip("kakarot-sample", [
        ("winhttp.dll", b"FAKE_WINHTTP_DLL"),
        ("DBZK_ARFix.asi", b"FAKE_ASI_PLUGIN"),
        ("DBZK_ARFix.ini", b"\xef\xbb\xbf[Resolution]\r\nWidth = 1920 ; default width\r\nHeight = 1080 # default height\r\n"),
    ])

    # Archive B: legacy backup_file (Undertale data.win replacement)
    make_zip("undertale-sample", [
        ("data.win", b"MODDED_WIDESCREEN_DATA_WIN"),
    ])

    # Archive C: launcher_replacement (Elden Ring style)
    make_zip("elden-sample", [
        ("Game/dinput8.dll", b"FAKE_DINPUT8"),
        ("Game/start_game_in_offline_mode.exe", b"OFFLINE_LAUNCHER_BYTES"),
    ])

    # Archive D: zip-slip path traversal
    make_zip("zip-slip", [
        ("../outside.dll", b"EVIL"),
    ])

    # Archive E: Unix symlink inside ZIP
    link = zipfile.ZipInfo("evil.dll")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    make_zip("symlink-zip", [
        (link, b"/etc/passwd"),
    ])

    # Directory-source files (Ninja Gaiden Sigma 2 style)
    dir_src = work / "dir-mod"
    dir_src.mkdir()
    dir_files = {
        "dinput8.dll": b"DIR_DINPUT8_BYTES",
        "NinjaGaidenMCFix.asi": b"DIR_ASI_BYTES",
        "NinjaGaidenMCFix.ini": b"[Custom Resolution]\nWidth = 1280\nHeight = 720\n",
    }
    dir_hashes = {}
    for fname, content in dir_files.items():
        (dir_src / fname).write_bytes(content)
        dir_hashes[fname] = hashlib.sha256(content).hexdigest()
    (dir_src / "hashes.json").write_text(json.dumps(dir_hashes))

    c_compiler = shutil.which("cc")
    swift = shutil.which("swiftc")
    if not c_compiler or not swift:
        raise SystemExit("Swift and C compilers are required")

    library = work / "itch-7z.o"
    binary = work / "aspect_checks"
    subprocess.run([c_compiler, "-c", "-O1", "-I", ITCH, ITCH / "itch_7z.c", "-o", library], check=True)
    subprocess.run([
        swift, "-O", "-parse-as-library",
        "-import-objc-header", ITCH / "itch_7z.h", "-I", ITCH,
        APP / "BCDMods.swift",
        APP / "BCDGameSetupTables.swift",
        APP / "BCDAspectRatioMods.swift",
        APP / "BCDMods/BCDModPackages.swift",
        APP / "BCDMods/BCDModImport.swift",
        APP / "BCDMods/BCDAspectRatioInstaller.swift",
        ITCH / "ItchArchive.swift",
        ROOT / "tests/host/bcd_aspect_ratio_checks.swift",
        library, "-llzma", "-lz", "-o", binary,
    ], check=True)
    subprocess.run([binary, work, catalog_path], check=True)
