#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Compare four built products. Verify the control and the two private codec switches."""
import argparse
import json
from pathlib import Path
import runpy
import struct
import ddraw_p8
import wma_types
from prepare import ROOT, digest, require, verify_default_resources

TESTS = ('arm64ec-windows/video-test-x64.exe', 'i386-windows/video-test-x86.exe',
         'arm64ec-windows/d3d12-m2-x64.exe', 'i386-windows/ddraw-test-x86.exe')
VARIANTS = {ddraw_p8.DLL, wma_types.DLL}
PE = runpy.run_path(str(ROOT / 'tools/wine-fresh-pe.py'))


def product(folder, dual, enabled):
    app = folder / 'Derived/Build/Products/Debug-iphoneos/Madeira.app'
    require(app.is_dir() and (app / 'Wine12').exists() == dual, 'Unexpected product at ' + str(folder))
    files = json.loads((folder / 'wine11-default.json').read_bytes())
    verify_default_resources(files, app)
    if not dual:
        return files
    w12 = app / 'Wine12'
    data = json.loads((w12 / 'Wine12.json').read_bytes())
    require(data.get('wma_rc2') == digest(Path(wma_types.__file__)), 'Missing RC2 media revision')
    require(data.get('p8_rc2') == digest(Path(ddraw_p8.__file__)), 'Missing RC2 palette revision')
    for name, mod in [('ddraw_p8', ddraw_p8), ('wma_types', wma_types)]:
        expected = digest(Path(mod.__file__)) if enabled else None
        require(data.get(name) == expected, 'Mismatched build of ' + name)
    for file, sha in data['modules'].items():
        path = w12 / file
        require(path.resolve().is_relative_to(w12.resolve()) and path.is_file() and digest(path) == sha, file)
    for test in TESTS:
        require(digest(app / test) == digest(w12 / test), 'Different desktop test ' + test)
        if (ROOT / 'app/Madeira' / test).is_file():
            require(digest(app / test) == digest(ROOT / 'app/Madeira' / test), 'Stale desktop program ' + test)
    return files, w12, data['modules']


def debug_only(before, after):
    # Spatial-audio probes link in a temporary tree. Allow only PE and
    # CodeView timestamps and the eight-byte build id in an LLD RSDS record.
    a, b = before.read_bytes(), after.read_bytes()
    require(len(a) == len(b), 'Changed spatial DLL size')
    offset = struct.unpack_from('<I', a, 0x3c)[0]
    require(a[offset:offset+4] == b'PE\0\0', 'Invalid PE')
    idx = a.index(b'RSDS')
    require(a[idx+12:idx+20] == b'LLD PDB.' and a[idx-16:idx-12] == b'\x02\0\0\0'
            and struct.unpack_from('<I', a, idx-4)[0] == idx, 'Unknown debug record')
    allowed = set(range(offset+8, offset+12)) | set(range(idx-24, idx-20)) | set(range(idx+4, idx+12))
    require(all(i in allowed or x == y for i, (x, y) in enumerate(zip(a, b))), 'Other spatial changes')


def pair(single, dual, enabled):
    files, path, hashes = product(dual, True, enabled)
    require(files == product(single, False, enabled), 'Adding Wine 12 changed Wine 11 defaults')
    return files, path, hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('control', 'dual', 'control_media', 'dual_media', 'llvm_strip'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    a, old, x = pair(args.control, args.dual, False)
    b, new, y = pair(args.control_media, args.dual_media, True)
    require(a.keys() == b.keys() and {k for k in a if a[k] != b[k]} == VARIANTS,
            'Only the two selected modules may change in the default engine')
    # Both RC2 packages include the same WMA getters on all three architectures.
    require(x.keys() == y.keys() and x[ddraw_p8.DLL] == y[ddraw_p8.DLL], 'RC2 P8 changed with the 11.4-only flag')
    for arch in wma_types.TARGETS:
        media = arch + '-windows/winegstreamer.dll'
        require(x[media] == y[media], 'RC2 WMA changed with the 11.4-only flag')
    for k in x:
        if x[k] == y[k]:
            continue
        if Path(k).name == 'mmdevapi-spatial.dll':
            debug_only(old / k, new / k)
        elif Path(k).name in ('bcd-arm64.exe', 'bcd-ec-x64.exe', 'vulkan-1.dll'):
            require(PE['same'](old / k, new / k, str(args.llvm_strip))[0], 'Changed probe code ' + k)
        else:
            raise SystemExit('Unexpected RC2 difference ' + k)
    print('PASS matched control and dual products. Only the two optional media modules changed code.')


if __name__ == '__main__':
    main()
