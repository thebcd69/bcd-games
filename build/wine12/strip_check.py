#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Reject unstripped Wine 12 i386 modules in a staged directory or a dual IPA."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import zipfile

HERE = Path(__file__).resolve().parent
PE = runpy.run_path(str(HERE.parents[1] / 'tools/wine-fresh-pe.py'))['PE']


def modules():
    # P8 and WMA have separate recipes. Shared desktop helpers and the default
    # Wine 11.4 tree are not products of this full-strip step.
    rows = (line.split('\t') for line in (HERE / 'modules.tsv').read_text().splitlines())
    full = {'i386-windows/' + name for arch, name, target in rows
            if arch == 'i386' and target and name not in ('ddraw.dll', 'winegstreamer.dll')}
    if 'i386-windows/wined3d.dll' not in full or 'i386-windows/ntdll.dll' not in full:
        raise SystemExit('Unexpected Wine 12 i386 inventory')
    full.update('vulkan/i386-windows/' + name for name in ('winevulkan.dll', 'vulkan-1.dll'))
    return full


def problem(name, data):
    p = PE(data)
    pad = 0x50000 if name == 'i386-windows/ntdll.dll' else 0x10000
    if p.machine != 0x14c or p.is64:
        return 'wrong architecture'
    if len(data) < p.size_of_image + pad:
        return 'missing padding'
    if p.nsyms:
        return 'COFF symbols'
    for section, *_ in p.sections:
        if section.startswith('/') and section[1:].isdigit():
            # Long PE section names can have a string table even with no symbols.
            offset = int(section[1:])
            size = int.from_bytes(data[p.symtab:p.symtab + 4], 'little')
            if not p.symtab or not 4 <= offset < size or p.symtab + size > len(data):
                return 'invalid COFF string table'
            start = p.symtab + offset
            end = data.find(b'\0', start, p.symtab + size)
            if end == -1:
                return 'unterminated section name'
            section = data[start:end].decode('ascii')
        if section.startswith(('.debug', '.zdebug')):
            return 'DWARF'
    return None


def verify(read):
    hashes = json.loads(read('Wine12.json'))['modules']
    full = modules()
    bad = []
    for name in sorted(full):
        data = read(name)
        if hashes.get(name) != hashlib.sha256(data).hexdigest():
            raise SystemExit('Wine 12 manifest mismatch: ' + name)
        reason = problem(name, data)
        if reason:
            bad.append(f'{name} ({reason})')
    if bad:
        raise SystemExit(f'Wine 12 i386 strip failed for {len(bad)}/{len(full)} modules: ' + ', '.join(bad[:3]))
    print(f'PASS Wine 12 i386 strip: {len(full)} modules including Vulkan, hashes and padding')


def check(path):
    if path.is_dir():
        verify(lambda name: (path / name).read_bytes())
        return
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        manifests = [n for n in names if n.startswith('Payload/') and
                     n.endswith('.app/Wine12/Wine12.json') and n.count('/') == 3]
        if len(manifests) != 1 or len(set(names)) != len(names):
            raise SystemExit('Expected one Wine 12 manifest and unique archive entries')
        prefix = manifests[0].removesuffix('Wine12.json')
        verify(lambda name: z.read(prefix + name))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    check(parser.parse_args().input)
