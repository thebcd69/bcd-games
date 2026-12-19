#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Build the optional DXC for the private Wine 12 runtime from the local x64 pin.

BCD 2026-12-17. The normal build still owns its work tree, tools and x64
artifact. Do not change its patch, cache or the per-game selection policy.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

from prepare import ROOT, digest, require

PIN = '01b62ad47db7dee3dd33f90e7339cf9e860b3f93'
KEY = 'BCD_WINE12_DXC_DIR'
MODULE = 'arm64ec-windows/dxcompiler-optin.dll'
BINARY = 'dxcompiler.dll'
PATCH = ROOT / 'build/dxc-win/0001-mingw-w64-build.patch'
TOOLCHAIN = ROOT / 'build/dxc-win/mingw-x86_64.cmake'
CHECK = runpy.run_path(str(ROOT / 'tools/check-dxcompiler-shipped.py'))['problems']
PE = runpy.run_path(str(ROOT / 'tools/audit-wine12-imports.py'))['PE']


def adapt(file):
    # The MinGW ARM64EC target defines __x86_64__ for ABI compatibility.
    # LLVM's x86 CPUID and XGETBV inline asm cannot run on the host core.
    # Use LLVM's generic host fallback for both questions, never for x64.
    require(digest(file) == '1fe51b39c303d9d88380ce801621eeabd61f16f17c41f643d74d05c7a65450df',
            'Unexpected DXC host probes')
    old = ('#if defined(i386) || defined(__i386__) || defined(__x86__) || defined(_M_IX86)\\\n'
           ' || defined(__x86_64__) || defined(_M_AMD64) || defined (_M_X64)')
    src = file.read_text()
    require(src.count(old) == 2, 'Expected DXC CPU name and feature tests')
    file.write_text(src.replace(old, '// BCD 2026-12-17. ARM64EC uses the generic host query.\n'
                               '#if !defined(__arm64ec__) && (' + old[4:] + ')'))


def verify(file, native):
    require(file.is_file() and not file.is_symlink(), 'Missing DXC product or unexpected link')
    errors = CHECK(file)
    require(not errors, 'Invalid DXC: ' + ', '.join(errors))
    arch = PE(file).arch
    if native:
        code = arch.get('code_map_bytes', {})
        require(arch['kind'] == 'ARM64EC+x64' and code.get('ARM64EC', 0) > 10 * 1024**2
                and 0 < code.get('x64', 0) < code['ARM64EC'] // 100, 'Expected DXC with EC code and entry thunks')
    else:
        require(arch['kind'] == 'x64', 'The original DXC must remain x64')
    require(b'01b62ad4-dirty' in file.read_bytes(), 'Unexpected DXC source version')


def identity():
    require('DXC_COMMIT=' + PIN + '\n' in (ROOT / 'tools/build-dxcompiler.sh').read_text(),
            'Update the ARM64EC and x64 pins together')
    return dict(pin=PIN, port=digest(PATCH), compiler=digest(TOOLCHAIN), native=digest(Path(__file__)))


def product(folder):
    meta = json.loads((folder / 'built.json').read_text())
    file = folder / BINARY
    require(meta['source'] == identity() and meta['sha256'] == digest(file), 'Stale DXC build')
    verify(file, True)
    return file


def build(cache, scratch, mingw):
    """Reuse the normal host generators. Keep EC intermediates outside both checkouts."""
    cache, scratch, mingw = cache.resolve(), scratch.resolve(), mingw.resolve()
    require(all(p != scratch and p not in scratch.parents for p in (ROOT, cache)), 'Use external DXC scratch')
    work = cache / 'build/dxc-win/work'
    origin = work / 'src'
    programs = [work / 'host/bin' / (name + '-tblgen') for name in ('llvm', 'clang')]
    require(all(p.is_file() for p in programs) and (work / 'src.stamp').read_text().strip() == PIN + ' ' + digest(PATCH),
            'Prepare the normal pinned x64 DXC source and host tools first')
    require(subprocess.check_output(['git', '-C', origin, 'rev-parse', 'HEAD'], text=True).strip() == PIN,
            'DXC local source is not at the shared pin')
    key = dict(source=identity(), generators=[digest(p) for p in programs],
               tools=[digest(mingw / ('arm64ec-w64-mingw32-' + name)) for name in ('clang++', 'strip')],
               x64=digest(cache / 'app/Madeira' / MODULE))
    stamp = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    scratch.mkdir(exist_ok=True, parents=True)
    target = scratch / stamp
    require(not target.is_symlink(), 'Unexpected DXC cache link')
    if target.exists():
        require(json.loads((target / 'built.json').read_text())['inputs'] == key, 'DXC cache identity changed')
        product(target)
        return target
    folder = Path(tempfile.mkdtemp(prefix='build-', dir=scratch))
    src = folder / 'src'
    # One commit, as in the normal build. The DXIL compiler identity embeds
    # the commit count, abbreviated hash and dirty flag. A tarball loses all three.
    subprocess.run(['git', 'init', '-q', src], check=True)
    for argv in (['fetch', '-q', '--depth=1', '--no-tags', origin, PIN],
                 ['checkout', '-q', '--detach', PIN], ['apply', PATCH]):
        subprocess.run(['git', '-C', src, *argv], check=True)
    adapt(src / 'lib/Support/Host.cpp')
    toolchain = folder / 'mingw-ec.cmake'
    toolchain.write_text(TOOLCHAIN.read_text().replace('x86_64', 'arm64ec').replace('x86-64', 'ARM64EC'))
    flags = (f'-ffile-prefix-map={folder}=build -ffile-prefix-map={src}=dxc '
             f'-ffile-prefix-map={mingw.parent}=toolchain')
    env = dict(os.environ, MINGW_BIN=str(mingw), PATH=str(mingw) + os.pathsep + os.environ['PATH'])
    out = folder / 'ec'
    jobs = min(10, max(1, int(os.environ.get('JOBS', '6'))))
    with (folder / 'build.log').open('wb') as log:
        for argv in (
                ['cmake', '-S', src, '-B', out, '-G', 'Ninja', '-C', src / 'cmake/caches/PredefinedParams.cmake',
                 '-DCMAKE_BUILD_TYPE=Release', '-DHLSL_INCLUDE_TESTS=OFF', '-DENABLE_SPIRV_CODEGEN=OFF',
                 '-DSPIRV_BUILD_TESTS=OFF', '-DLLVM_INCLUDE_TESTS=OFF', '-DCLANG_INCLUDE_TESTS=OFF',
                 '-DLLVM_BUILD_TESTS=OFF', '-DLLVM_APPEND_VC_REV=OFF', '-DLLVM_ENABLE_ASSERTIONS=OFF',
                 '-DHLSL_BUILD_DXILCONV=OFF', f'-DCMAKE_TOOLCHAIN_FILE={toolchain}',
                 f'-DLLVM_TABLEGEN={programs[0]}', f'-DCLANG_TABLEGEN={programs[1]}',
                 '-DCMAKE_C_FLAGS=' + flags, '-DCMAKE_CXX_FLAGS=' + flags,
                 # Keep the COFF header and CodeView record stable across builds.
                 '-DCMAKE_SHARED_LINKER_FLAGS=-static -Wl,--gc-sections,--no-insert-timestamp'],
                ['ninja', '-C', out, f'-j{jobs}', 'dxcompiler']):
            subprocess.run(argv, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    file = folder / BINARY
    subprocess.run([mingw / 'arm64ec-w64-mingw32-strip', '-o', file, out / 'bin' / BINARY], check=True)
    verify(file, True)
    with file.open('rb') as dll:
        dll.seek(60)
        dll.seek(int.from_bytes(dll.read(4), 'little') + 8)
        require(dll.read(4) == bytes(4), 'Unexpected ARM64EC DXC linker timestamp')
    (folder / 'built.json').write_text(json.dumps(
        dict(inputs=key, source=key['source'], sha256=digest(file)), sort_keys=True) + '\n')
    # Retain a usable incremental build directory at its original absolute path.
    with tempfile.TemporaryDirectory(dir=scratch) as staging:
        temp = Path(staging) / 'ready'
        temp.mkdir()
        for name in ('built.json', BINARY):
            shutil.copyfile(folder / name, temp / name)
        temp.rename(target)
    product(target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('cache', 'scratch', 'mingw'):
        parser.add_argument(arg, type=Path)
    print(build(**vars(parser.parse_args())))
