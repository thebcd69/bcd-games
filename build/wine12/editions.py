#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Keep the old Win64 API surface without changing RC2's x86 exports."""
from pathlib import Path
import re
import sys

from prepare import HERE, require

CRT = ('msvcp70', 'msvcp71', 'msvcr70', 'msvcr71', 'msvcrt20', 'msvcrt40')
SPECS = HERE / 'win64-crt-specs'


def write_changed(path, text):
    if not path.exists() or path.read_text() != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def enable(wine):
    # Make these targets available to makedep. The normal i386 builds still
    # read the unmodified Wine 12 specs, including their thiscall conventions.
    require((wine / 'VERSION').is_file(), 'Expected a Wine 12 source tree')
    units = [('dlls/' + name, 'i386', 'arm64ec') for name in CRT]
    units.append(('programs/iexplore', 'i386 x86_64 arm64ec', 'aarch64'))
    for unit, old, arch in units:
        path = wine / unit / 'Makefile.in'
        before = 'ENABLE_ARCHS = ' + old + '\n'
        after = '# Modified by BCD on 2026-12-16 for ' + arch + '.\n' + before.rstrip() + ' ' + arch + '\n'
        text = path.read_text()
        if after in text:
            continue
        require(text.count(before) == 1, 'Unexpected architecture list in ' + unit)
        write_changed(path, text.replace(before, after))


def win64_exports(build):
    # Upstream RC2 no longer declares the old Win64 symbols. Use ONLY the
    # Wine project's export descriptions captured under win64-crt-specs/.
    require(build.name == 'build-arm64ec' and (build.parent / 'VERSION').is_file(), 'Wrong target')
    specdir = build / 'bcd-abi'
    require(specdir.resolve() == specdir, 'Unexpected ABI directory link')
    recipe = build / 'Makefile.bcd-asf'
    text = recipe.read_text()
    for name in CRT:
        file = 'dlls/' + name + '/' + name + '.spec'
        spec = (SPECS / (name + '.spec')).read_text()
        if name in ('msvcr70', 'msvcr71'):
            # The old CRT exported these names with 64-bit time_t on
            # Win64. RC2 split the internal stat routines by time/size.
            def stat_entry(match):
                return match[0] + ' ' + match[1] + ('64' if match[2] else '64i32')
            spec, count = re.subn(r'^@ cdecl (_[fw]?stat)(i64)?\([a-z]+ ptr\)$', stat_entry, spec, flags=re.M)
            require(count == 6, 'Unexpected stat family in ' + file)
        write_changed(specdir / file, '# Wine project. Modified by BCD on 2026-12-16 for ARM64EC.\n' + spec)
        require(text.count('../' + file) >= 2, 'Missing export description for ' + name)
        text = text.replace('../' + file, 'bcd-abi/' + file)
    write_changed(recipe, text)


if __name__ == '__main__':
    {'enable': enable, 'win64': win64_exports}[sys.argv[1]](Path(sys.argv[2]).resolve())
