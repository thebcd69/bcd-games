# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Keep the ARM64EC HTML bootstrap and its installer DLLs out of the usual DLL search path."""
import runpy
import shutil

from prepare import ROOT, digest, require

FOLDER = 'gecko-x64'
TARGETS = {
    'mshtml.dll': 'dlls/mshtml/arm64ec-windows/mshtml.dll',
    'mshtml.tlb': 'dlls/mshtml.tlb/arm64ec-windows/mshtml.tlb',
    'appwiz.cpl': 'dlls/appwiz.cpl/arm64ec-windows/appwiz.cpl',
    'control.exe': 'programs/control/arm64ec-windows/control.exe',
}
INSTALLER = ('msi', 'mspatcha', 'odbccp32', 'sxs', 'rstrtmgr')


def verify(host):
    folder = host / FOLDER
    ec = host / 'arm64ec-windows'
    require(folder.is_dir() and not folder.is_symlink(), 'No isolated EC HTML folder')
    expected = set(TARGETS) | {name + '.dll' for name in INSTALLER}
    require({f.name for f in folder.iterdir() if f.name != '.gitkeep'} == expected, 'Unexpected EC HTML resources')
    pe = runpy.run_path(str(ROOT / 'tools/audit-wine12-imports.py'))['PE']
    for name in sorted(expected):
        f = folder / name
        require(f.is_file() and not f.is_symlink(), 'Invalid EC HTML resource ' + name)
        arch = pe(f).arch
        if name == 'mshtml.tlb':
            require(not arch['executable'] and arch['kind'] == 'x64', 'Invalid EC HTML type library')
        else:
            require(arch.get('code_map_bytes', {}).get('ARM64EC', 0), 'Missing EC code in ' + name)
        if name in TARGETS:
            require(not (ec / name).exists(), 'EC HTML setup leaked into the standard search path')
        else:
            require(digest(f) == digest(ec / (f.stem + '-optin.dll')), 'Unexpected private ' + name)
    html = (folder / 'mshtml.dll').read_bytes()
    require(r'\sysx64\bcd-gecko\control.exe'.encode('utf-16le') in html, 'Wrong EC HTML helper')
    require('wine-gecko-2.47.4-x86_64'.encode('utf-16le') in html or b'wine-gecko-2.47.4-x86_64' in html,
            'Wrong EC HTML architecture')
    applet = (folder / 'appwiz.cpl').read_bytes()
    pin = 'e590b7d988a32d6aa4cf1d8aa3aa3d33766fdd4cf4c89c2dcc2095ecb28d066f'
    require(pin.encode() in applet or pin.encode('utf-16le') in applet, 'Wrong EC installer pin')


def install(wine, host, strip, hashes, finish):
    folder = host / FOLDER
    require(not folder.is_symlink(), 'Unexpected EC HTML link')
    folder.mkdir(exist_ok=True)
    for item in folder.iterdir():
        if item.name == '.gitkeep':
            continue
        require(item.is_file() and not item.is_symlink(), 'Unexpected EC HTML destination')
    for name, target in TARGETS.items():
        source = wine / 'build-arm64ec' / target
        if name.endswith('.tlb'):
            shutil.copyfile(source, folder / name)
        else:
            finish(str(source), str(folder / name), str(strip), True, 0x10000)
    for name in INSTALLER:
        shutil.copyfile(host / 'arm64ec-windows' / (name + '-optin.dll'), folder / (name + '.dll'))
    verify(host)
    for item in folder.iterdir():
        if item.name == '.gitkeep':
            continue
        hashes[str(item.relative_to(host))] = digest(item)


if __name__ == '__main__':
    print(*TARGETS.values(), sep='\n')
