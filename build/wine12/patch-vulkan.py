#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Apply BCD's Vulkan guest-window and present fixes to the extracted Wine 12 RC2 lab.

The existing tools supply the Wine edits and their attributions. Only the
RC2 inputs and conversion totals differ. Run before compiling ntdll-unix
and win32u-unix. Neither Wine 11.4 nor its expected totals are changed.
"""
import argparse
import hashlib
from pathlib import Path
import re
import runpy

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
WOW = runpy.run_path(str(TOOLS / 'patch-wine-vulkan-wow64.py'))
PRESENT = runpy.run_path(str(TOOLS / 'patch-wine-vulkan-suboptimal.py'))
RING = runpy.run_path(str(TOOLS / 'patch-wine-vulkan-frame-ring.py'))
PACE = runpy.run_path(str(TOOLS / 'patch-wine-vulkan-fps-cap.py'))
INPUT = 'b6862472612f08ddeaf087005cbd8d7f5351e11c93aa8a275101581025c84fc1'
OUTPUT = 'ca0968f12d7b2da7e80f302a3efcffedf4af6b4564b0010c8f5942a225fa0b76'
COUNTS = dict(host=3347, guest=29, kept_host=13, kept_guest=3, unwrap=5)
NOTICE = '/* Modified by BCD on 2026-12-16 for Vulkan on Wine 12 RC2 and iOS. */\n'


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def stamp(files):
    h = hashlib.sha256()
    for name, text in sorted(files.items()):
        h.update(name.encode() + b'\0' + text.encode() + b'\0')
    return h.hexdigest()


def convert(files):
    result = {}
    for name, marker, changes in WOW['FILES']:
        text = files[name]
        if changes is None:
            transformed, counts = WOW['transform_thunks'](text)
            require(counts == COUNTS, f'Unexpected RC2 Vulkan totals {counts}')
            # RC2 has a forward declaration ending in a plain #endif.
            guard = re.compile(r'^#ifdef _WIN64\n.*?^#endif\b', re.S | re.M)
            before = guard.findall(text)
            require(len(before) == text.count('#ifdef _WIN64') and len(before) > 700
                    and before == guard.findall(transformed), '64-bit Vulkan thunk changed')
            text = transformed
        else:
            edits = list(changes)
            if name == 'dlls/win32u/vulkan.c':
                text = WOW['memory_calls'](text)
                edits.extend(PRESENT['EDITS'])
            if name.endswith('/make_vulkan'):
                header = '    def generate_thunks_c(self, f):\n'
                edits.append((header, header + f'        f.write({NOTICE!r})\n'))
            for i, (old, new) in enumerate(edits):
                require(text.count(old) == 1, f'Unexpected RC2 Vulkan input in {name} at edit {i}')
                text = text.replace(old, new)
        if name == 'dlls/win32u/vulkan.c':
            # BCD 2026-12-16. Same per-present limiter and successful-frame
            # hook as the main runtime, outside the surface lock.
            for module in (RING, PACE):
                text = module['patch_text'](text)
                require(text and module['MARKER'] in text, 'Missing RC2 Vulkan frame hook')
        require(marker in text, 'Missing edit in ' + name)
        if name.endswith('/make_vulkan'):
            first, rest = text.split('\n', 1)
            result[name] = first + '\n# Modified by BCD on 2026-12-16 for the iOS guest window.\n' + rest
        else:
            result[name] = NOTICE + text
    return result


def apply(wine, check=False):
    wine = wine.resolve()
    paths = {name: wine / name for name, _, _ in WOW['FILES']}
    for path in paths.values():
        require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
                'Expected a private Wine source file at ' + str(path))
    files = {name: path.read_bytes().decode() for name, path in paths.items()}
    if stamp(files) == OUTPUT:
        print('Wine 12 RC2 Vulkan fixes already applied')
        return
    require(stamp(files) == INPUT, 'Expected the five original Wine 12 RC2 Vulkan source files')
    changed = convert(files)
    require(stamp(changed) == OUTPUT, 'Unexpected Wine 12 RC2 Vulkan result')
    if check:
        print('Wine 12 RC2 Vulkan inputs and all five edits verified')
        return
    for name, path in paths.items():
        path.write_bytes(changed[name].encode())
    print('Wine 12 RC2 Vulkan guest-window and present fixes applied')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wine', type=Path)
    parser.add_argument('--check', action='store_true', help='check inputs and edits without writing')
    args = parser.parse_args()
    apply(args.wine, args.check)
