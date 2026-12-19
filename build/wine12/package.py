#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Finish the RC2 PE modules without reading or overwriting the 11.4 DLL farm."""
import argparse
import concurrent.futures
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import struct
from pathlib import Path
import ddraw_p8
import wma_types
import runtime_receipts
import rtcs
import gecko
import profiles
import streaming
import native_dxc
import strip_check
from prepare import HERE, ROOT, RELEASE, SHA256, digest, require

FINISH = runpy.run_path(str(ROOT / 'tools/wine-fresh-pe.py'))['finish']
MACHINES = {'arm64ec': 0x8664, 'aarch64': 0xaa64, 'i386': 0x14c}
# Only third-party backends, the app's own helpers and smoke programs. Never copy a Wine module.
SHARED = {
    'arm64ec': 'xtajit64.dll xtajit64-avx.dll nvapi64.dll wineios.drv winemetal.dll d3d10core.dll d3d11.dll d3d9.dll dxgi.dll '
               'd3d12.dll d3d12core.dll madeira_d3d12.dll winebrowser.exe hello-x64.exe fileio-x64.exe '
               'bcdhost.exe bcd-helper-x64.exe dockhost.exe '
               'd3d10core-src.dll d3d11-src.dll dxgi-src.dll winemetal-src.dll '
               'calltest-x64.exe clocktest-x64.exe cube-x64.exe dxchkmsaa-x64.exe '
               'fib-x64.exe fib2-x64.exe fib3-x64.exe fpconf-x64.exe heap-x64.exe '
               # BCD's own faultrep includes WerReportHang. Qt needs the complete
               # ICU4C pair, not Wine's same-named forwarders to an absent icu.dll.
               'tftrace-x64.dll dxcompiler-optin.dll faultrep.dll icuin-optin.dll icuuc-optin.dll '
               'proc-test-x64.exe child-test-x64.exe sound-test-x64.exe bcd-smoke-d3d11-x64.exe '
               'd3d12-cube-x64.exe d3d12-m2-x64.exe d3d12-vfetch-x64.exe',
    'aarch64': 'child-test.exe proc-test.exe cube.exe texquad.exe triangle.exe winhttp-test.exe '
               'xtajit.dll winemetal.dll d3d10core.dll d3d11.dll d3d9.dll dxgi.dll winebrowser.exe',
    'i386': 'winemetal.dll d3d10core.dll d3d11.dll d3d9.dll dxgi.dll d3d9-emulated.dll '
            'd3d9shim.dll bcd-smoke-d3d9.exe winebrowser.exe',
}

# BCD 2026-12-16. The desktop installs shortcuts from the selected package
# only. Keep the same BCD programs, assets embedded in them, and 7-Zip.
DESKTOP = {
    'arm64ec': ('7z.exe 7zFM.exe bcd-systest-x64.exe '
                'controller-test-x64.exe d3d9-cube-x64.exe d3d10-cube-x64.exe d3d11-cube-x64.exe '
                'frametime-test-x64.exe gl-test-x64.exe input-test-x64.exe midi-test-x64.exe '
                'resolution-test-x64.exe video-test-x64.exe vulkan-test-x64.exe d3d9-dxmt.dll'),
    'i386': ('bcd-systest-x86.exe d3d8-test-x86.exe d3d9-test-x86.exe ddraw-test-x86.exe '
             'gl-test-x86.exe midi-test-x86.exe sound-test-x86.exe video-test-x86.exe '
             'vulkan-test-x86.exe d3d8to9.dll cnc-ddraw.dll'),
}
for arch, tools in DESKTOP.items():
    SHARED[arch] += ' ' + tools


def vulkan(wine, host, strip, hashes):
    """The Vulkan client is visible only when the user selects a driver."""
    audit = runpy.run_path(str(ROOT / 'tools/audit-wine12-imports.py'))
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / 'stub').mkdir()
        subprocess.run([sys.executable, ROOT / 'tools/build-stub-dlls.py', wine, t / 'obj',
                        strip.parent / 'arm64ec-w64-mingw32-clang', strip.parent / 'llvm-readobj',
                        t / 'stub'], check=True)
        # Just as in 11.4, an unselected Vulkan backend must report no GPU
        # through a working loader rather than fail to load a forwarded export.
        default = 'arm64ec-windows/vulkan-1.dll'
        shutil.copyfile(t / 'stub/vulkan-1.dll', host / default)
        hashes[default] = digest(host / default)
        for arch in ('arm64ec', 'i386'):
            name = arch + '-windows'
            vk = host / 'vulkan' / name
            require(vk.resolve() == vk, 'Unexpected Vulkan output link')
            vk.mkdir(parents=True, exist_ok=True)
            active = t / name
            active.mkdir()
            for src in (host / name).iterdir():
                if src.name != 'vulkan-1.dll':
                    (active / src.name).symlink_to(src)
            for dll in ('winevulkan', 'vulkan-1'):
                src = wine / ('build-' + arch) / 'dlls' / dll / name / (dll + '.dll')
                dest = vk / src.name
                require(not dest.is_symlink(), 'Unexpected Vulkan DLL link')
                FINISH(str(src), str(dest), str(strip), arch != 'i386', 0x10000)
                hashes[str(dest.relative_to(host))] = digest(dest)
                (active / dest.name).symlink_to(dest)
            pair = ('winevulkan.dll', 'vulkan-1.dll')
            report = audit['inspect'](active, pair, True)
            problems = [p for p in report['issues'] if p['kind'] != 'export' or p['importer'] in pair]
            require(not report['errors'] and not problems, f'{arch} Vulkan imports {report["errors"][:2]} {problems[:2]}')
            require(set(pair).issubset(report['startup_closure']), 'Vulkan closure missing')
            print(arch, 'Vulkan import/forwarder audit passed', report['counts'])


def package(lab, backends, strip):
    host = lab / 'engine/app/Madeira'
    wine = lab / 'src' / RELEASE
    require(host.is_dir() and not host.is_symlink() and lab in host.resolve().parents, 'No private build')
    require(host != backends and host != ROOT / 'app/Madeira', 'Refusing shared destination')
    tasks = [line.split('\t') for line in (HERE / 'modules.tsv').read_text().splitlines()]
    tasks.extend(profiles.tasks())
    tasks.append(('arm64ec', runtime_receipts.PROGRAM, ''))
    for arch, names in SHARED.items():
        tasks.extend((arch, name, '') for name in names.split())
    p8 = ddraw_p8.identity()
    wma = wma_types.identity()
    stream, wow = streaming.binaries()
    compiler = os.environ.get(native_dxc.KEY)
    dxc = native_dxc.product(Path(compiler)) if compiler else None
    trace = rtcs.inputs()
    if trace:
        rtcs.check(trace / rtcs.FEX[0], b'[rtcs-native]')
    entries = {(a + '-windows/' + n).lower() for a, n, _ in tasks}
    require(len(tasks) == len(entries), 'Duplicate module')
    for arch in profiles.PROFILES:
        for name in profiles.aliases(arch):
            key = arch + '-windows/' + name
            require(key not in entries, 'Repeated RC2 alias ' + key)
            entries.add(key)
    extras = {'aarch64': 'bcd-arm64.exe', 'arm64ec': 'bcd-ec-x64.exe'}
    entries.update(a + '-windows/' + n for a, n in extras.items())
    entries.update(a + '-windows/mmdevapi-spatial.dll' for a in MACHINES)
    for arch in MACHINES:
        directory = host / (arch + '-windows')
        require(not directory.is_symlink(), 'Unexpected destination link')
        directory.mkdir(exist_ok=True)
        for f in directory.iterdir():
            require(str(f.relative_to(host)).lower() in entries and not f.is_symlink(), 'Unexpected PE ' + f.name)

    def install(task):
        arch, name, target = task
        dest = host / (arch + '-windows') / name
        if name == runtime_receipts.PROGRAM:
            runtime_receipts.build(backends, host, strip.parent)
        elif target:
            source = wine / ('build-' + arch) / target
            # The 11.4 optional experiment does not govern the RC2 CPU path.
            if dest == host / ddraw_p8.DLL:
                ddraw_p8.build('12', wine, strip.parent, dest)
            elif name == 'winegstreamer.dll':
                # RC2's ASF Source Reader asks the WMA decoder for its negotiated types.
                # The 11.4 trial flag still governs only the optional 11.4 experiment.
                wma_types.build('12', wine, strip.parent, dest, arch)
            else:
                FINISH(str(source), str(dest), str(strip), arch != 'i386',
                       0x50000 if name in ('ntdll.dll', 'ntdll-sync.dll', 'ntdll-xsec.dll') else 0x10000)
        else:
            source = backends / dest.relative_to(host)
            if name in ('sound-test-x64.exe', 'sound-test-x86.exe', 'd3d12-m2-x64.exe', 'video-test-x64.exe', 'video-test-x86.exe'):
                source = ROOT / 'app/Madeira' / dest.relative_to(host)
            if dxc and dest.relative_to(host).as_posix() == native_dxc.MODULE:
                source = dxc
            if trace and arch == 'arm64ec' and name in rtcs.FEX:
                source = trace / rtcs.FEX[0]
            if stream and arch == 'arm64ec' and name in rtcs.FEX:
                source = stream
            if wow and arch == 'aarch64' and name == 'xtajit.dll':
                source = wow
            require(source.is_file(), 'Missing backend ' + name)
            shutil.copyfile(source, dest)
        with dest.open('rb') as pe:
            require(pe.read(2) == b'MZ', name)
            pe.seek(60)
            pe.seek(int.from_bytes(pe.read(4), 'little'))
            header, machine = struct.unpack('<4sH', pe.read(6))
            require(header == b'PE\0\0' and machine == MACHINES[arch], str(dest))
        if arch == 'arm64ec' and name in ('ntdll.dll', *rtcs.FEX):
            kind = ['--wine'] if name == 'ntdll.dll' else []
            subprocess.run([sys.executable, ROOT / 'tools/patch-fex-ios-rtcs-trace.py', '--check', *kind, dest], check=True)
        return str(dest.relative_to(host)), digest(dest)

    manifest = host / 'Wine12.json'
    manifest.unlink(missing_ok=True)
    workers = min(6, max(1, int(os.environ.get('JOBS', '6'))))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        hashes = dict(pool.map(install, tasks))
    subprocess.run([sys.executable, HERE / 'dxmt-arm64.py', '--mingw', strip.parent,
                    '--d3d11', host / 'aarch64-windows/d3d11.dll', '--output',
                    host / 'aarch64-windows/d3d10core.dll'], check=True)
    rtcs.validate_fex(host)
    hashes['aarch64-windows/d3d10core.dll'] = digest(host / 'aarch64-windows/d3d10core.dll')
    for arch, name in extras.items():
        dest = host / (arch + '-windows') / name
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / name
            subprocess.run([strip.parent / (arch + '-w64-mingw32-clang'), '-O2', '-Wall', '-Werror',
                            HERE / 'probe.c', '-ladvapi32', '-o', src], check=True)
            FINISH(str(src), str(dest), str(strip), False, 0x10000)
        hashes[str(dest.relative_to(host))] = digest(dest)
    for arch in MACHINES:
        directory = host / (arch + '-windows')
        subprocess.run([sys.executable, ROOT / 'tools/build-spatial-audio.py', '--prepared', '--arch', arch,
                        '--build', wine / ('build-' + arch), '--ship', directory],
                       env=dict(os.environ, MINGW=str(strip.parent)), check=True)
        hashes[arch + '-windows/mmdevapi-spatial.dll'] = digest(directory / 'mmdevapi-spatial.dll')
    profiles.install_aliases(host, hashes)
    profiles.verify(host)
    vulkan(wine, host, strip, hashes)
    gecko.install(wine, host, strip, hashes, FINISH)
    subprocess.run([sys.executable, ROOT / 'tools/audit-wine12-imports.py',
                    '--strict', '--summary', host], check=True)
    modules = len(hashes)
    nls = host / 'nls'
    require(not nls.is_symlink(), 'Unexpected NLS link')
    nls.mkdir(exist_ok=True)
    for f in sorted((wine / 'build-native/nls').glob('*.nls')):
        dest = nls / f.name
        require(not dest.is_symlink(), str(dest))
        shutil.copyfile(f, dest)
        hashes['nls/' + f.name] = digest(dest)
    require('nls/locale.nls' in hashes and 'nls/l_intl.nls' in hashes, 'NLS set incomplete')
    for arch in MACHINES:
        require(arch + '-windows/winegstreamer.dll' in hashes, 'Missing WMA decoder ' + arch)
    runpy.run_path(str(HERE / 'check-media32.py'))['check_asf'](host / 'i386-windows/mfasfsrcsnk.dll')
    info = dict(release=RELEASE, source=SHA256, protocol=993, gdi=111, modules=hashes,
                wma_rc2=digest(Path(wma_types.__file__)), p8_rc2=digest(Path(ddraw_p8.__file__)))
    if dxc:
        require(hashes[native_dxc.MODULE] == digest(dxc), 'Mismatched native DXC')
        info['dxc_arm64ec'] = digest(dxc)
    if stream:
        info['readfile_rwx'] = digest(stream)
        info['wow64_arena'] = digest(wow)
    if p8:
        info['ddraw_p8'] = p8
    if wma:
        info['wma_types'] = wma
    manifest.write_text(json.dumps(info, indent=2, sort_keys=True) + '\n')
    strip_check.check(host)
    print('Verified', modules, 'PE modules and', len(hashes) - modules, 'NLS files')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('lab', type=Path)
    p.add_argument('backends', type=Path)
    p.add_argument('strip', type=Path)
    args = p.parse_args()
    # llvm-strip dispatches by argv[0]. Resolving its symlink silently runs
    # llvm-objcopy without a strip option on the full-strip path.
    package(args.lab.resolve(), args.backends.resolve(), args.strip.absolute())
