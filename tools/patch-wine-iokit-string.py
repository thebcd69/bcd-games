#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Based on Playport authors' patch 0041, LGPL-2.1-or-later, adapted 2026-12-02.
"""Reserve space for the terminator when copying IOKit data into a C buffer."""

from pathlib import Path
import sys

OLD = "        size_t length = MIN(CFDataGetLength(type_ref), buffer_size);"
NEW = """        /* Playport 0041, adapted for BCD on 2026-12-02: leave room for NUL. */
        size_t length = MIN(CFDataGetLength(type_ref), buffer_size - 1);"""


def patched(source):
    if source.count(NEW) == 1 and OLD not in source:
        return source
    if source.count(OLD) != 1 or NEW in source:
        raise ValueError("expected one unpatched cf_to_string data copy")
    return source.replace(OLD, NEW, 1)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    original = path.read_text()
    try:
        result = patched(original)
    except ValueError as error:
        sys.exit(f"patch-wine-iokit-string: {error}: {path}")
    if result != original:
        path.write_text(result)
