#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Count *packaged* code, separately from runtime CPU time and import checks."""
import argparse
from collections import Counter
import json
from pathlib import Path
import runpy
import native_dxc
from prepare import ROOT, digest, require

PE = runpy.run_path(str(ROOT / 'tools/audit-wine12-imports.py'))['PE']
REQUIRED = {
    'system': 'ntdll kernel32 kernelbase user32 win32u combase ole32 rpcrt4',
    'graphics': 'd3d9 d3d10 d3d11 d3d12 d3d12core dxgi d3dcompiler_47 dxva2 winemetal',
    'audio': 'mmdevapi xaudio2_9 x3daudio1_7 winmm',
    'media': 'mf mfplat mfreadwrite mfplay-optin msmpeg2vdec-optin msauddecmft-optin winegstreamer evr',
    'input': 'xinput1_4 dinput8 windows.gaming.input gameinput-optin',
    'crt': 'ucrtbase msvcrt vcruntime140 msvcp140 msvcp140_atomic_wait',
}


def inspect(app):
    result = {}
    for arch in ('arm64ec', 'aarch64', 'i386'):
        root = app / (arch + '-windows')
        images = {}
        formats, ranges = Counter(), Counter()
        for file in sorted(root.iterdir()):
            if not file.is_file() or file.suffix.lower() not in ('.dll', '.drv'):
                continue
            name = file.name.lower()
            require(name not in images, 'Duplicate library ' + name)
            profile = PE(file).arch
            images[name] = profile
            if profile['executable']:
                formats[profile['kind']] += 1
                ranges.update(profile.get('code_map_bytes', {}))
        ec = [name for name, p in images.items() if p.get('code_map_bytes', {}).get('ARM64EC', 0)]
        native = [name for name, p in images.items() if p['kind'] == 'ARM64' and p['executable']]
        result[arch] = dict(files=len(images), executable=sum(formats.values()), formats=dict(formats),
                            ec=len(ec), native=len(native), code_map_bytes=dict(ranges),
                            x64_only=sorted(name for name, p in images.items() if p['kind'] == 'x64' and p['executable']),
                            groups={group: {n: n + '.dll' in ec for n in names.split()}
                                    for group, names in REQUIRED.items()} if arch == 'arm64ec' else {})
    return result


def compare(app):
    data = {v: inspect(path) for v, path in [('11.4', app), ('12.0-rc2', app / 'Wine12')]}
    rc = data['12.0-rc2']
    manifest = json.loads((app / 'Wine12/Wine12.json').read_bytes())
    dxc = manifest.get('dxc_arm64ec')
    if dxc:
        compiler = app / 'Wine12' / native_dxc.MODULE
        require(dxc == manifest['modules'][native_dxc.MODULE] == digest(compiler), 'DXC does not match the RC2 receipt')
        native_dxc.verify(compiler, True)
        native_dxc.verify(app / native_dxc.MODULE, False)
    for arch, key in [('arm64ec', 'ec'), ('aarch64', 'native')]:
        counts = rc[arch]
        # The x64 tracing helper is intentional. Older standalone labs
        # without the native compiler must retain the exact control DXC.
        helpers = ['tftrace-x64.dll'] if arch == 'arm64ec' else []
        if arch == 'arm64ec' and not dxc:
            helpers.insert(0, 'dxcompiler-optin.dll')
        require(counts['x64_only'] == helpers, 'Unexpected x64-only DLLs: ' + str(counts['x64_only']))
        for name in helpers:
            rel = Path('arm64ec-windows') / name
            require(digest(app / rel) == digest(app / 'Wine12' / rel), 'Unexpected x64 backend ' + name)
        require(counts[key] > 0 and counts[key] + len(helpers) == counts['executable'],
                'Unexpected 64-bit code: ' + str(counts['formats']))
    missing = [n for group in rc['arm64ec']['groups'].values() for n, found in group.items() if not found]
    require(not missing, 'RC2 is missing required ARM64EC implementations: ' + ', '.join(missing))
    for version, engines in data.items():
        for arch, summary in engines.items():
            print(version, arch, summary['executable'], summary['formats'], summary['x64_only'])
    return data


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('app', type=Path)
    p.add_argument('--output', type=Path)
    args = p.parse_args()
    report = compare(args.app)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
