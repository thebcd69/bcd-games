#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Apply the Wine 12 WoW64 arena handover overlay to FEX's rpmalloc.c before building xtajit.dll."""
from pathlib import Path
import sys

WOW_CODE = Path(__file__).with_name('wow64-arena.c.inc')
ALLOCATOR_REL = Path('External/rpmalloc/rpmalloc/rpmalloc.c')
MARK = '\tif (ios_fex_band_base) {\n\t\ti = ios_va_cat(buf, 0, "[va-profile] ml706 SELECTED base=");'
LOOP = '\tfor (c = 0; c < (int)(sizeof(cand) / sizeof(cand[0])); ++c) {'
PROBE = '\t\tprobe = valloc2(GetCurrentProcess(), 0, 0x10000, MEM_RESERVE, PAGE_NOACCESS, &param, 1);'


def apply(fex_root: Path) -> None:
    path = fex_root / ALLOCATOR_REL
    text = path.read_text()
    if '[va-profile] bcd12 verified the relocated WoW64 arena' in text:
        return
    if text.count(MARK) != 1 or text.index('for (base = 0x0800000000ULL;') >= text.index(MARK):
        sys.exit('WoW64 fallback anchor changed in ' + str(path))
    if text.count(LOOP) != 1 or text.count(PROBE) != 1:
        sys.exit('WoW64 candidate loop anchor changed in ' + str(path))
    if not (text.index(LOOP) < text.index(PROBE) < text.index(MARK)):
        sys.exit('WoW64 candidate probe ordering changed in ' + str(path))
    text = text.replace(LOOP, '\tuintptr_t bcd_wow_first_probe = 0;\n' + LOOP, 1)
    text = text.replace(PROBE, PROBE + '\n\t\tif (!c) bcd_wow_first_probe = (uintptr_t)probe;', 1)
    text = text.replace(MARK, WOW_CODE.read_text() + MARK, 1)
    path.write_text(text)
    print('FEX WoW64: applied bcd12 relocated WoW64 arena handover to', path)


if __name__ == '__main__':
    apply(Path(sys.argv[1]).resolve())
