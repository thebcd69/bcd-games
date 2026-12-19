#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Stage all Wine 12.0-rc2 PE modules, selectable profiles, Vulkan, Gecko, spatial audio
and NLS files directly into app/Madeira/ for the single-engine build."""
import argparse
import concurrent.futures
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile

import ddraw_p8
import gecko
import profiles
import wma_types
from prepare import HERE, ROOT, digest, require

FINISH = runpy.run_path(str(ROOT / 'tools/wine-fresh-pe.py'))['finish']
MACHINES = {'arm64ec': 0x8664, 'aarch64': 0xaa64, 'i386': 0x14c}

# Non-Wine binaries that live alongside Wine's PE modules in app/Madeira/{arch}-windows/.
# Everything NOT in this set and NOT built from Wine 12 is a stale Wine 11.4 remnant and is pruned.
KEEP_NON_WINE = {
    'arm64ec': (
        'xtajit64.dll xtajit64-avx.dll nvapi64.dll wineios.drv winemetal.dll '
        'd3d10core.dll d3d11.dll d3d9.dll dxgi.dll d3d12.dll d3d12core.dll madeira_d3d12.dll '
        'd3d9-dxmt.dll d3d10core-src.dll d3d11-src.dll dxgi-src.dll winemetal-src.dll '
        'dxcompiler-optin.dll faultrep.dll icuin-optin.dll icuuc-optin.dll tftrace-x64.dll '
        'winebrowser.exe bcdhost.exe bcd-helper-x64.exe dockhost.exe dock-notices.txt bcd-runtimes-x64.exe '
        '7z.exe 7zFM.exe bcd-systest-x64.exe bcd-smoke-d3d11-x64.exe '
        'hello-x64.exe fileio-x64.exe proc-test-x64.exe child-test-x64.exe sound-test-x64.exe '
        'calltest-x64.exe clocktest-x64.exe cube-x64.exe dxchkmsaa-x64.exe '
        'fib-x64.exe fib2-x64.exe fib3-x64.exe fpconf-x64.exe heap-x64.exe '
        'controller-test-x64.exe d3d9-cube-x64.exe d3d10-cube-x64.exe d3d11-cube-x64.exe '
        'd3d12-cube-x64.exe d3d12-m2-x64.exe d3d12-vfetch-x64.exe '
        'frametime-test-x64.exe gl-test-x64.exe input-test-x64.exe midi-test-x64.exe '
        'resolution-test-x64.exe video-test-x64.exe vulkan-test-x64.exe '
        'vulkan-1.dll'
    ).split(),
    'aarch64': (
        'xtajit.dll winemetal.dll d3d10core.dll d3d11.dll d3d9.dll dxgi.dll winebrowser.exe '
        'child-test.exe proc-test.exe cube.exe texquad.exe triangle.exe winhttp-test.exe'
    ).split(),
    'i386': (
        'winemetal.dll d3d10core.dll d3d11.dll d3d9.dll dxgi.dll d3d9-emulated.dll d3d9shim.dll '
        'd3d8to9.dll cnc-ddraw.dll winebrowser.exe bcd-smoke-d3d9.exe '
        'bcd-systest-x86.exe d3d8-test-x86.exe d3d9-test-x86.exe ddraw-test-x86.exe '
        'gl-test-x86.exe midi-test-x86.exe sound-test-x86.exe video-test-x86.exe '
        'vulkan-test-x86.exe .gitkeep'
    ).split(),
}


def stage_vulkan(wine: Path, app: Path, strip: Path, hashes: dict) -> None:
    audit = runpy.run_path(str(ROOT / 'tools/audit-wine12-imports.py'))
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / 'stub').mkdir()
        subprocess.run([sys.executable, ROOT / 'tools/build-stub-dlls.py', wine, t / 'obj',
                        strip.parent / 'arm64ec-w64-mingw32-clang', strip.parent / 'llvm-readobj',
                        t / 'stub'], check=True)
        default = 'arm64ec-windows/vulkan-1.dll'
        shutil.copyfile(t / 'stub/vulkan-1.dll', app / default)
        hashes[default] = digest(app / default)
        for arch in ('arm64ec', 'i386'):
            name = arch + '-windows'
            vk = app / 'vulkan' / name
            vk.mkdir(parents=True, exist_ok=True)
            active = t / name
            active.mkdir()
            for src in (app / name).iterdir():
                if src.name != 'vulkan-1.dll' and not src.name.startswith('.'):
                    (active / src.name).symlink_to(src)
            for dll in ('winevulkan', 'vulkan-1'):
                src = wine / ('build-' + arch) / 'dlls' / dll / name / (dll + '.dll')
                dest = vk / src.name
                require(not dest.is_symlink(), 'Unexpected Vulkan DLL link: ' + str(dest))
                FINISH(str(src), str(dest), str(strip), arch != 'i386', 0x10000)
                hashes[str(dest.relative_to(app))] = digest(dest)
                (active / dest.name).symlink_to(dest)
            pair = ('winevulkan.dll', 'vulkan-1.dll')
            report = audit['inspect'](active, pair, True)
            problems = [p for p in report['issues'] if p['kind'] != 'export' or p['importer'] in pair]
            require(not report['errors'] and not problems, f'{arch} Vulkan imports {report["errors"][:2]} {problems[:2]}')
            require(set(pair).issubset(report['startup_closure']), 'Vulkan closure missing')
            print(arch, 'Vulkan import/forwarder audit passed', report['counts'])


def stage(wine: Path, app: Path, strip: Path, skip_audit: bool = False) -> None:
    require((wine / 'VERSION').is_file() and app.is_dir(), 'Invalid wine or app path')
    tasks = [line.split('\t') for line in (HERE / 'modules.tsv').read_text().splitlines()]
    tasks.extend(profiles.tasks())

    expected_per_arch = {a: set(n.lower() for n in KEEP_NON_WINE[a]) for a in MACHINES}
    for arch, name, _ in tasks:
        expected_per_arch[arch].add(name.lower())
    for arch in profiles.PROFILES:
        for alias in profiles.aliases(arch):
            expected_per_arch[arch].add(alias.lower())
    for arch in MACHINES:
        expected_per_arch[arch].add('mmdevapi-spatial.dll')

    def install(task):
        arch, name, target = task
        dest = app / (arch + '-windows') / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        source = wine / ('build-' + arch) / target
        require(source.is_file(), f'Missing built Wine 12 module: {source}')
        if arch == 'i386' and name == 'ddraw.dll':
            with tempfile.TemporaryDirectory(prefix='bcd-ddraw-stage-') as td:
                tmp_dest = Path(td).resolve() / 'i386-windows' / 'ddraw.dll'
                tmp_dest.parent.mkdir(parents=True)
                ddraw_p8.build('12', wine, strip.parent, tmp_dest)
                shutil.copyfile(tmp_dest, dest)
        elif name == 'winegstreamer.dll':
            with tempfile.TemporaryDirectory(prefix='bcd-wma-stage-') as td:
                tmp_dest = Path(td).resolve() / (arch + '-windows') / 'winegstreamer.dll'
                tmp_dest.parent.mkdir(parents=True)
                wma_types.build('12', wine, strip.parent, tmp_dest, arch)
                shutil.copyfile(tmp_dest, dest)
        else:
            FINISH(str(source), str(dest), str(strip), arch != 'i386',
                   0x50000 if name in ('ntdll.dll', 'ntdll-sync.dll', 'ntdll-xsec.dll') else 0x10000)
        with dest.open('rb') as pe:
            require(pe.read(2) == b'MZ', name)
            pe.seek(60)
            pe.seek(int.from_bytes(pe.read(4), 'little'))
            header, machine = struct.unpack('<4sH', pe.read(6))
            require(header == b'PE\0\0' and machine == MACHINES[arch], str(dest))
        return str(dest.relative_to(app)), digest(dest)

    workers = min(8, max(1, int(os.environ.get('JOBS', '8'))))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        hashes = dict(pool.map(install, tasks))

    # Build aarch64 d3d10core.dll matching DXMT's aarch64 d3d11.dll
    subprocess.run([sys.executable, HERE / 'dxmt-arm64.py', '--mingw', strip.parent,
                    '--d3d11', app / 'aarch64-windows/d3d11.dll', '--output',
                    app / 'aarch64-windows/d3d10core.dll'], check=True)
    hashes['aarch64-windows/d3d10core.dll'] = digest(app / 'aarch64-windows/d3d10core.dll')

    # Build spatial MMDevAPI sibling for all 3 arches
    for arch in MACHINES:
        directory = app / (arch + '-windows')
        subprocess.run([sys.executable, ROOT / 'tools/build-spatial-audio.py', '--prepared', '--arch', arch,
                        '--build', wine / ('build-' + arch), '--ship', directory],
                       env=dict(os.environ, MINGW=str(strip.parent)), check=True)
        hashes[arch + '-windows/mmdevapi-spatial.dll'] = digest(directory / 'mmdevapi-spatial.dll')

    # Install -fresh.dll and -optin.dll profile aliases and verify
    profiles.install_aliases(app, hashes)
    profiles.verify(app)

    # Prune any leftover Wine 11.4 PE binaries that are not part of the Wine 12 + non-Wine set
    pruned = []
    for arch in MACHINES:
        directory = app / (arch + '-windows')
        for f in sorted(directory.iterdir()):
            if f.name.lower() not in expected_per_arch[arch]:
                pruned.append(f'{arch}-windows/{f.name}')
                f.unlink()
    if pruned:
        print(f'Pruned {len(pruned)} stale Wine 11.4 farm files:', ', '.join(pruned[:20]))

    # Stage Vulkan client DLLs (arm64ec + i386) and unselected-driver vulkan-1.dll stub
    stage_vulkan(wine, app, strip, hashes)

    # Stage isolated 64-bit Gecko HTML host folder (gecko-x64/)
    gecko.install(wine, app, strip, hashes, FINISH)

    # Stage Wine 12 NLS tables: keep app/Madeira/nls/ strictly to the 12 default tables
    # and app/Madeira/nls/extra/ strictly to the 13 opt-in code pages (env.MADEIRA_NLS_EXTRA=1).
    nls_default = (
        'c_1252.nls', 'c_20127.nls', 'c_28591.nls', 'c_437.nls',
        'l_intl.nls', 'locale.nls', 'normidna.nls', 'normnfc.nls',
        'normnfd.nls', 'normnfkc.nls', 'normnfkd.nls', 'sortdefault.nls',
    )
    nls_extra = tuple(
        f'c_{cp}.nls' for cp in (874, 932, 936, 949, 950, 1250, 1251, 1253, 1254, 1255, 1256, 1257, 1258)
    )
    nls = app / 'nls'
    nls.mkdir(exist_ok=True)
    extra_dir = nls / 'extra'
    extra_dir.mkdir(exist_ok=True)
    nls_src = wine / 'build-native/nls'
    for existing in list(nls.iterdir()):
        if existing.is_file() and existing.name not in nls_default:
            existing.unlink()
    for existing in list(extra_dir.iterdir()):
        if existing.is_file() and existing.name not in nls_extra:
            existing.unlink()
    nls_count = 0
    for name in nls_default:
        src = nls_src / name
        require(src.is_file(), f'Missing Wine 12 NLS table: {src}')
        shutil.copyfile(src, nls / name)
        nls_count += 1
    for name in nls_extra:
        src = nls_src / name
        require(src.is_file(), f'Missing Wine 12 extra NLS table: {src}')
        shutil.copyfile(src, extra_dir / name)
        nls_count += 1
    require((nls / 'locale.nls').is_file() and (nls / 'l_intl.nls').is_file(), 'Wine 12 NLS incomplete')

    # Verify 32-bit ASF media reader and strict PE import closure across all 3 farms
    if not skip_audit:
        audit_farms(app)
    print(f'Staged {len(hashes)} Wine 12 PE modules + {nls_count} NLS tables into {app}')


def audit_farms(app: Path) -> None:
    runpy.run_path(str(HERE / 'check-media32.py'))['check_asf'](app / 'i386-windows/mfasfsrcsnk.dll')
    subprocess.run([sys.executable, ROOT / 'tools/audit-wine12-imports.py',
                    '--strict', '--summary', app], check=True)
    print(f'Verified Wine 12 PE import closure across all 3 farms in {app}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--wine', type=Path, default=ROOT / 'wine')
    p.add_argument('--app', type=Path, default=ROOT / 'app/Madeira')
    p.add_argument('--strip', type=Path, default=ROOT / 'toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin/llvm-strip')
    p.add_argument('--skip-audit', action='store_true')
    p.add_argument('--audit-only', action='store_true')
    args = p.parse_args()
    if args.audit_only:
        audit_farms(args.app.resolve())
    else:
        # Keep strip argv[0] intact (llvm-strip dispatches by argv[0]).
        stage(args.wine.resolve(), args.app.resolve(), args.strip.absolute(), skip_audit=args.skip_audit)
