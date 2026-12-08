#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise reversible one-item installs and the bounded local mod importer on Darwin."""

from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app/Madeira"
ITCH = APP / "SwiftItch"

with tempfile.TemporaryDirectory(prefix="bcd-mod-packages-") as directory:
    work = Path(directory)
    archives = work / "archives"
    archives.mkdir()

    def archive(name, entries):
        path = archives / f"{name}.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
            for item, contents in entries:
                package.writestr(item, contents)
        return path

    archive("good", [("data/example.txt", b"hello")])
    archive("unsafe-path", [("../other.txt", b"no")])
    archive("duplicate", [("Data.txt", b"a"), ("data.txt", b"b")])
    archive("fomod", [("fomod/ModuleConfig.xml", b"<config/>")])
    link = zipfile.ZipInfo("link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive("special-file", [(link, b"another")])
    archive("over-32mib", [("textures/hd_4k.bin", b"\x00" * (40 << 20))])

    for name, offset, value in [("bad-crc", 16, 0x1100), ("over-limit", 24, 1025 << 20)]:
        path = archive(name, [("item.txt", b"some data")])
        data = bytearray(path.read_bytes())
        struct.pack_into("<I", data, data.index(b"PK\x01\x02") + offset, value)
        path.write_bytes(data)

    c_compiler = shutil.which("cc")
    swift = shutil.which("swiftc")
    if not c_compiler or not swift:
        raise SystemExit("Swift and C compilers are required")
    library = work / "itch-7z.o"
    binary = work / "checks"
    subprocess.run([c_compiler, "-c", "-O1", "-I", ITCH, ITCH / "itch_7z.c", "-o", library], check=True)
    subprocess.run([swift, "-O", "-import-objc-header", ITCH / "itch_7z.h", "-I", ITCH,
                    APP / "BCDMods.swift", *sorted((APP / "BCDMods").glob("BCDMod[A-Z]*.swift")),
                    ITCH / "ItchArchive.swift", ROOT / "tests/host/bcd_mod_package_checks.swift", library,
                    "-llzma", "-lz", "-o", binary], check=True)
    subprocess.run([binary, work], check=True)
