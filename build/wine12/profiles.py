#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Rebuild BCD's selectable PE profiles from the pinned RC2 source, outside the standard objects."""
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

from prepare import ROOT, RELEASE, digest, require

# A small copied source set per variant. Unchanged objects come from the
# same RC2 architecture build. Never patch in place or copy a stock Wine PE.
# Values are the public name, RC2 target, BCD source transform and input files.
EC = 'arm64ec'
AA = 'aarch64'
PROFILES = {
    EC: [
        ('kernel32-usd.dll', 'kernel32.dll', 'kernel32-usd-direct', 'sync.c'),
        ('combase-optin.dll', 'combase.dll', 'combase-implicit-mta', 'apartment.c'),
        ('dcomp-optin.dll', 'dcomp.dll', 'dcomp-null', 'device.c'),
        ('kernelbase-fibertrace.dll', 'kernelbase.dll', 'kernelbase-fibertrace',
         'kernelbase.h thread.c debug.c file.c sync.c'),
        ('kernelbase-optin.dll', 'kernelbase.dll', 'zero-mitigation-diag', 'process.c kernelbase.spec'),
        ('ntdll-sync.dll', 'ntdll.dll', 'ntdll-sync', 'sync.c ntdll.spec Makefile.in'),
        ('ntdll-xsec.dll', 'ntdll.dll', 'ntdll-xsec', 'signal_arm64ec.c'),
        ('ucrtbase-x64math.dll', 'ucrtbase.dll', 'ucrtbase-x64-math', 'Makefile.in'),
    ],
    AA: [
        ('explorer-fresh.exe', 'explorer.exe', 'explorer-desktop-drag', 'desktop.c'),
        ('shell32-navpane.dll', 'shell32.dll', 'shell32-navpane-null', 'ebrowser.c'),
    ],
}

# 11.4 distinguishes a frozen PE from a local rebuild. In RC2 all of these
# are local rebuilds. Keep the *names* the bridge and the early loader use,
# and verify the alias bytes against the corresponding final RC2 image.
FRESH = {
    EC: ('apisetschema combase d3dcompiler_43 d3dcompiler_47 d3dx9_43 dinput dinput8 kernelbase mf mfplat '
         'msvcr120 msvcrt ntdll opengl32 rpcrt4 setupapi ucrtbase user32 wined3d wintrust'),
    AA: ('apisetschema kernel32 kernelbase mf mfplat msvcr120 msvcrt ntdll rpcrt4 ucrtbase user32 wined3d '
         'wintrust wow64'),
}
OPTIN = 'bluetoothapis dxva2 evr glu32 opengl32 sechost setupapi'


def repair_mapi(wine):
    # BCD 2026-12-16. RC2 mapistub forwards 51 x86 stdcall names to the
    # private implementation instead of mapi32's decorated public entry.
    # Check the ordinal, spelling and signature against the matching .spec.
    # Only the i386 target is packaged. Never change a call convention.
    src = wine / 'dlls/mapistub/mapistub.spec'
    definitions = (wine / 'dlls/mapi32/mapi32.spec').read_text().splitlines()
    lines = src.read_text().splitlines(keepends=True)
    require(len(lines) == len(definitions), 'Review RC2 MAPI ordinals')
    count = 0
    for i, line in enumerate(lines):
        signature, sep, target = line.rstrip().partition(' mapi32.')
        if not sep or '@' not in signature or any(' ' + target + '(' in s for s in definitions):
            continue
        exported = signature.partition('(')[0].split()[-1]
        expected = definitions[i]
        if expected.split()[0] in ('155', '207'):
            expected = re.sub(r'\((?:str|wstr)\)', '(ptr)', expected)
        require(re.fullmatch(r'\w+@\d+', exported) and expected == signature + ' ' + target,
                'MAPI signature mismatch: ' + signature)
        lines[i] = signature + sep + exported + '\n'
        count += 1
    require(count == 51, 'Review RC2 MAPI forwarding surface')
    src.write_text(''.join(lines))


def aliases(arch):
    names = {n + '-fresh.dll': n + '.dll' for n in FRESH.get(arch, '').split()}
    if arch == EC:
        names.update({n + '-optin.dll': n + '.dll' for n in OPTIN.split()})
        names.update({'kernel32-fresh.dll': 'kernel32-usd.dll',
                      'ntdll-fresh-sync.dll': 'ntdll-sync.dll', 'ntdll-fresh-xsec.dll': 'ntdll-xsec.dll'})
    return names


def target(public, original):
    return Path('bcd-profiles') / public / 'bin' / original


def tasks():
    return [(a, n, str(target(n, base))) for a, variants in PROFILES.items() for n, base, _, _ in variants]


def tool(name):
    return ROOT / 'tools' / ('patch-wine-' + name + '.py')


def transform(name, root):
    arg = root / 'dlls/kernel32/sync.c' if name == 'kernel32-usd-direct' else root
    subprocess.run([sys.executable, '-B', tool(name), arg], check=True)


def directory(name):
    return ('programs/' if name.endswith('.exe') else 'dlls/') + Path(name).stem


def rule(make, name):
    # Wine's generated rules have one prerequisite line and one command,
    # each of which may span several physical lines.
    match = re.findall('^' + re.escape(name) + r': [^\n]*\n\t[^\n]+\n', make, re.M)
    require(len(match) == 1, 'Unexpected RC2 recipe for ' + name)
    return match[0]


def check_sources(wine):
    # The old device table lock protected code removed by upstream. RC2
    # performs notification validation under service_cs in sechost.
    setup = (wine / 'dlls/setupapi/devinst.c').read_text()
    require('devinst_table' not in setup and 'get_devinst_for_device_id' not in setup, 'Recheck setupapi device table')
    service = (wine / 'dlls/sechost/service.c').read_text().split('BOOL WINAPI I_ScUnregisterDeviceNotification(', 1)[-1]
    guard = service.find('EnterCriticalSection( &service_cs )')
    require(0 < guard < service.find('notify->magic != DEVICE_NOTIFY_MAGIC') <
            service.find('list_remove( &notify->entry )') < service.find('LeaveCriticalSection(&service_cs)'),
            'Recheck sechost device handle validation')


def write_changed(path, data):
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def isolated_recipe(wine, arch, make, build, public, original, change, inputs):
    # Make all selected source, object, spec and link outputs private.
    # Keeping the final basename is important to the PE's internal module name.
    folder = directory(original)
    common = folder + '/' + arch + '-windows/'
    output = target(public, original)
    stage = output.parent.parent
    for path in (stage, stage / 'obj', stage / 'bin', stage / 'src', stage / 'src' / folder):
        require(build in (build / path).resolve().parents and not (build / path).is_symlink(), str(path))
        (build / path).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='bcd-rc2-', dir=build / 'bcd-profiles') as tmp:
        scratch = Path(tmp)
        work = scratch / folder
        work.mkdir(parents=True)
        for name in inputs.split():
            shutil.copyfile(wine / folder / name, work / name)
        transform(change, scratch)
        files = sorted(f.name for f in work.iterdir() if f.suffix in ('.c', '.spec', '.h'))
        for f in files:
            write_changed(build / stage / 'src' / folder / f, (work / f).read_bytes())
    ld = rule(make, common + original).replace(common + original + ':', str(output) + ':')
    cc = []
    for file in files:
        path = str(stage / 'src' / folder / file)
        if file.endswith('.spec'):
            require(ld.count('../' + folder + '/' + file) == 2, 'RC2 spec inputs moved: ' + original)
            ld = ld.replace('../' + folder + '/' + file, path)
            continue
        if not file.endswith('.c'):
            continue
        obj = Path(file).stem + '.o'
        dest = str(stage / 'obj' / obj)
        if file in ('sync_x64.c', 'x64math.c'):
            # These are hybrid x64 entry points inside an ARM64EC image.
            # Use Wine's actual arm64ec_x64 compile flags for this toolchain.
            ref = 'dlls/ntdll/arm64ec-windows/signal_x86_64.o'
            src = '../dlls/ntdll/signal_x86_64.c'
            line = rule(make, ref).replace(ref + ':', dest + ':')
            require('$(x86_64_CC)' in line and '__arm64ec_x64__' in line, 'RC2 x64 recipe moved')
            match = re.search(re.escape(common) + r'[\w.-]+\.o\b', ld)
            require(match and ld.count(match[0]) == 2, 'RC2 link inputs moved: ' + original)
            ld = ld.replace(match[0], match[0] + ' ' + dest)
        else:
            ref = common + obj
            src = '../' + folder + '/' + file
            line = rule(make, ref).replace(ref + ':', dest + ':')
            require(ld.count(ref) == 2, 'RC2 link object moved: ' + ref)
            ld = ld.replace(ref, dest)
        require(line.count(src) == 2, 'RC2 compile input moved: ' + src)
        cc.append(line.replace(src, path))
        # Recompile on a normal RC2 rebuild, even if the private file
        # stayed identical but the ABI or an included header changed.
        deps = [common + original] + [str(stage / 'src' / folder / h) for h in files if h.endswith('.h')]
        cc.append(dest + ': ' + ' '.join(deps) + '\n')
    require(cc and '$@' in ld, 'No private source for ' + public)
    return ''.join(cc) + ld


def build_profiles(wine, arch):
    wine = wine.resolve()
    build = wine / ('build-' + arch)
    require((wine / 'VERSION').is_file() and build.is_dir() and not build.is_symlink(), 'Requires prepared Wine 12 tree')
    check_sources(wine)
    src = 'Makefile.bcd-asf' if arch == EC else 'Makefile'
    make = (build / src).read_text().replace('\\\n', ' ')
    recipes = ['include ' + src + '\n']
    names = []
    for spec in PROFILES[arch]:
        recipes.append(isolated_recipe(wine, arch, make, build, *spec))
        names.append(str(target(*spec[:2])))
    write_changed(build / 'Makefile.bcd-profiles', '\n'.join(recipes).encode())
    subprocess.run(['make', '-f', 'Makefile.bcd-profiles', '-j1', *names], cwd=build, check=True)
    print('RC2', arch, len(names), 'independent profile builds')


def install_aliases(folder, hashes):
    for arch in PROFILES:
        parent = folder / (arch + '-windows')
        for name, base in aliases(arch).items():
            file = parent / name
            require(not file.is_symlink() and (parent / base).is_file(), 'Missing RC2 source for ' + name)
            shutil.copyfile(parent / base, file)
            hashes[str(file.relative_to(folder))] = digest(file)


def exports(folder, previous):
    audit = runpy.run_path(str(ROOT / 'tools/audit-wine12-imports.py'))
    read = audit['PE']
    # RC2 moved two internal WineD3D methods from the device to its adapter.
    # New callers must use both replacement names. The import pass still
    # rejects any actual caller of a missing entry point.
    changed = {f'wined3d_device_get_video_decode_profile{suffix}':
               f'wined3d_adapter_get_decode_profile{suffix}' for suffix in ('', '_count')}
    compared = 0
    for arch in (EC, AA, 'i386'):
        path = folder / (arch + '-windows')
        for before in sorted((previous / path.name).iterdir()):
            if before.suffix.lower() not in ('.exe', '.dll', '.drv', '.ocx'):
                continue
            after = path / before.name
            old, new = read(before).exports, read(after).exports
            lost = {n for n in old.keys() - new.keys() if isinstance(n, str)}
            if before.name.lower() in ('wined3d.dll', 'wined3d-fresh.dll'):
                lost -= {k for k, v in changed.items() if v in new}
            require(not lost, 'Missing named exports in ' + str(after) + ': ' + ', '.join(sorted(lost)[:8]))
            compared += 1
        # The default audit already checks all static and delay imports.
        # Also resolve unreferenced API families used via GetProcAddress.
        report = audit['inspect'](path, all_forwarders=True)
        focus = {'netapi32.dll', 'shdocvw.dll', 'sfc-optin.dll', 'icuin-optin.dll',
                 'icuuc-optin.dll', 'mapistub.dll', 'twain_32.dll', 'dplay.dll',
                 'dpnaddr.dll', 'dpnlobby.dll', 'rsabase.dll', 'iprop.dll', 'shfolder.dll'}
        failed = [item for item in report['issues'] if item['importer'] in focus]
        require(not report['errors'] and not failed, 'Unresolved PE routes ' + str(report['errors'][:2] + failed[:2]))
    print('Verified named exports across', compared, 'PE paths and supplementary forwarders')


def verify(folder, previous=None):
    for arch in (EC, AA, 'i386'):
        parent = folder / (arch + '-windows')
        for name, base in aliases(arch).items():
            require(digest(parent / name) == digest(parent / base), 'Unexpected RC2 profile ' + name)
        for name, base, script, _ in PROFILES.get(arch, ()):
            variant, default = parent / name, parent / base
            require(digest(variant) != digest(default), 'Inactive RC2 profile ' + name)
            if script in ('ntdll-sync', 'ntdll-xsec', 'kernelbase-fibertrace',
                          'dcomp-null', 'combase-implicit-mta', 'ucrtbase-x64-math'):
                args = [sys.executable, '-B', tool(script), '--verify', variant]
                subprocess.run(args if script == 'ucrtbase-x64-math' else args + [default], check=True)
        if previous:
            def names(p):
                return {f.name.lower() for f in p.iterdir() if f.suffix.lower() in ('.exe', '.dll', '.drv', '.ocx')}
            missing = names(previous / parent.name) - names(parent)
            require(not missing, 'Wine 12 profile gaps in ' + arch + ': ' + ', '.join(sorted(missing)))
    if previous:
        exports(folder, previous)
    print('RC2 variants:', len(tasks()), 'rebuilt,', sum(len(aliases(a)) for a in PROFILES),
          'verified local aliases.' + (' All previous PE paths present.' if previous else ''))


if __name__ == '__main__':
    build_profiles(Path(sys.argv[1]), sys.argv[2])
