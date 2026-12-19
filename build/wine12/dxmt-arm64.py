#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Build an AArch64 DXMT d3d10core.dll for a private Wine 12 staging area.

The old Wine d3d10core imports DXGID3D10CreateDevice. BCD's AArch64 DXGI
does not export that entry. The matching DXMT implementation instead uses
D3D11CoreCreateDevice. Keep flags and libraries in sync with
tools/build-dxmt-src-dlls.sh. Only the explicitly named output is replaced.
"""
import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
UTIL = """util_env.cpp util_string.cpp util_bloom.cpp util_futex.cpp thread.cpp
com/com_guid.cpp com/com_private_data.cpp config/config.cpp log/log.cpp
sha1/sha1.c sha1/sha1_util.cpp wsi_monitor_headless.cpp wsi_window_headless.cpp
wsi_platform_win32.cpp""".split()


def require(ok, msg):
    if not ok:
        raise SystemExit(msg)


def image_size(path):
    with path.open("rb") as f:
        require(f.read(2) == b"MZ", "expected MZ in " + str(path))
        f.seek(0x3c)
        header = int.from_bytes(f.read(4), "little")
        f.seek(header)
        data = f.read(84)
    require(len(data) == 84 and data[:6] == b"PE\0\0\x64\xaa" and data[24:26] == b"\x0b\x02",
            "expected an AArch64 PE32+ image in " + str(path))
    return struct.unpack_from("<I", data, 80)[0]


def build(mingw, dxmt, d3d11, out):
    require(out.name.lower() == "d3d10core.dll", "output must be named d3d10core.dll")
    require(not out.is_symlink(), "unexpected output symlink")
    image_size(d3d11)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as directory:
        tmp = Path(directory).resolve()
        env = dict(os.environ, TMPDIR=str(tmp), PATH=str(mingw) + os.pathsep + os.environ["PATH"])

        def run(tool, *args, capture=False):
            return subprocess.run([mingw / tool, *args], cwd=tmp, env=env, check=True,
                                  text=True, stdout=subprocess.PIPE if capture else None).stdout

        def names(path):
            text = run("llvm-readobj", "--coff-exports", path, capture=True)
            return set(re.findall(r"^\s*Name:[ \t]+(\S+)", text, re.M))

        require("D3D11CoreCreateDevice" in names(d3d11), "D3D11CoreCreateDevice missing from AArch64 d3d11.dll")
        src = dxmt / "src"
        for module in ("d3d11", "dxgi"):
            run("llvm-dlltool", "-m", "arm64", "-d", src / module / (module + ".def"),
                "-l", "lib" + module + ".a")
        flags = ["-O3", "-DNDEBUG", "-Wimplicit-fallthrough", "-Wno-missing-field-initializers",
                 "-Wno-unused-parameter", "-Wno-cast-function-type", "-Wno-unused-private-field",
                 "-Wno-microsoft-exception-spec", "-Wno-extern-c-compat", "-Wno-unused-const-variable",
                 "-Wno-missing-braces", "-fblocks", "-DNOMINMAX", "-D_WIN32_WINNT=0xa00", "-DDXMT_IOS=1",
                 "-fmacro-prefix-map=" + str(dxmt) + "/="]
        cxx = "aarch64-w64-mingw32-clang++"
        objects = []
        for rel in ["util/" + name for name in UTIL] + ["d3d10/d3d10core.cpp"]:
            main = rel.startswith("d3d10/")
            obj = "d3d10core.o" if main else rel.replace("/", "_") + ".o"
            includes = [src / ("d3d10" if main else "util"), dxmt / "include", dxmt / "libs"]
            if main:
                includes += [src / "dxgi", src / "util"]
            compiler = ["aarch64-w64-mingw32-clang"] if rel.endswith(".c") else [
                cxx, "-std=c++20", "-DDXMT_PAGE_SIZE=4096"]
            run(*compiler, *flags, *["-I" + str(i) for i in includes], "-c", src / rel, "-o", obj)
            if not main:
                objects.append(obj)
        run("llvm-ar", "rcs", "libutil.a", *objects)
        run("aarch64-w64-mingw32-windres", "-i", src / "d3d10/version.rc", "-o", "version.o")
        dll = tmp / "d3d10core.dll"
        run(cxx, "-shared", "-o", dll, "d3d10core.o", "version.o", src / "d3d10/d3d10core.def",
            "-L.", "-ld3d11", "-ldxgi", "libutil.a", "-lntdll", "-static", "-Wl,--file-alignment=4096",
            "-Wl,--no-insert-timestamp", "-lkernel32", "-luser32", "-lgdi32", "-lwinspool", "-lshell32",
            "-lole32", "-loleaut32", "-luuid", "-lcomdlg32", "-ladvapi32")
        size = image_size(dll)
        require(names(dll) == {"D3D10CoreCreateDevice", "D3D10CoreRegisterLayers"}, "unexpected D3D10 exports")
        imports = run("llvm-readobj", "--coff-imports", dll, capture=True)
        require("Symbol: D3D11CoreCreateDevice " in imports and "DXGID3D10CreateDevice" not in imports,
                "unexpected D3D10 dependency")
        # Match the other DXMT builds. The PE loader reads up to SizeOfImage.
        if dll.stat().st_size < size + 0x10000:
            with dll.open("ab") as f:
                f.truncate(size + 0x10000)
        dll.replace(out)
        print("Verified AArch64 DXMT d3d10core.dll using D3D11CoreCreateDevice at", out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mingw", type=Path, required=True, help="llvm-mingw bin directory")
    p.add_argument("--dxmt", type=Path, default=ROOT / "dxmt")
    p.add_argument("--d3d11", type=Path, default=ROOT / "app/Madeira/aarch64-windows/d3d11.dll")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    build(args.mingw.resolve(), args.dxmt.resolve(), args.d3d11.resolve(), args.output.absolute())
