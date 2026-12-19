#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Provide the local WinRT user only where RC2 has no registered provider."""
from pathlib import Path
import shutil
import sys
from prepare import HERE, RELEASE, ROOT, digest, require

def apply(wine):
    path = wine / 'dlls/combase/roapi.c'
    header = path.with_name('bcd_winrt_user.h')
    require(wine.name == RELEASE and ROOT not in wine.parents and path.resolve().is_relative_to(wine)
            and not path.is_symlink() and not header.is_symlink(), 'Not an external RC2 tree')
    body = path.read_text()
    mark = '#include "bcd_winrt_user.h"'
    if mark not in body:
        require(not header.exists() and digest(path) == 'f045f78a45aef46a071377db1734705bfe4caa2113e84c97ff04cf5594b81095',
                'Review upstream WinRT activation before porting')
        start = 'WINE_DEFAULT_DEBUG_CHANNEL(combase);'
        lookup = '    hr = get_library_for_classid(WindowsGetStringRawBuffer(classid, NULL), &library);'
        require(body.count(start) == 1 and body.count(lookup) == 1, 'Unexpected WinRT activation')
        body = body.replace(start, start + '\n/* Modified by BCD 2026-12-16. Local user fallback for Wine 12. */\n' + mark)
        body = body.replace(lookup, lookup + '''
    if (hr == REGDB_E_CLASSNOTREG && bcd_user_class(classid))
        return bcd_user_factory(iid, class_factory);''')
    require(body.count(mark) == 1 and body.count('bcd_user_class(classid)') == 1, 'Invalid user overlay')
    shutil.copyfile(HERE / 'winrt-user.h', header)
    path.write_text(body)


if __name__ == '__main__':
    apply(Path(sys.argv[1]).resolve())
