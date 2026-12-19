#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Apply the opt-in v0 pad adapter to the private RC2 source only."""
from pathlib import Path
import shutil
import sys
from prepare import HERE, RELEASE, ROOT, digest, require


def apply(wine):
    folder = wine / 'dlls/gameinput'
    p = folder / 'gameinput.c'
    require(wine.name == RELEASE and ROOT not in wine.parents and folder.resolve().is_relative_to(wine)
            and not p.is_symlink(), 'Not an external RC2 tree')
    header = folder / 'bcd_gameinput.h'
    data = p.read_text()
    if 'bcd_gameinput_create' not in data:
        require(digest(p) == '288b5d48bebf7b350261ede3a9ea95857467cae41d49a6e8e4673098a67c079c',
                'Recheck the Wine GameInput implementation')
        require(not header.exists() and not header.is_symlink(), 'Unexpected GameInput header')
        data = data.replace('#define COBJMACROS',
                            '/* Modified by BCD 2026-12-16. GameInput v0 over the iOS XInput bridge. */\n'
                            '#define COBJMACROS\n#include "initguid.h"')
        data = data.replace('WINE_DEFAULT_DEBUG_CHANNEL(ginput);',
                            'WINE_DEFAULT_DEBUG_CHANNEL(ginput);\n#include "bcd_gameinput.h"')
        start = data.index('    FIXME(', data.index('HRESULT WINAPI GameInputCreate'))
        end = data.index('\n}', start)
        data = data[:start] + '    return bcd_gameinput_create(out);' + data[end:]
    require(not header.is_symlink() and data.count('#include "bcd_gameinput.h"') == 1, 'Wrong RC2 header')
    shutil.copyfile(HERE / 'gameinput-v0.h', header)
    p.write_text(data)


if __name__ == '__main__':
    apply(Path(sys.argv[1]).resolve())
