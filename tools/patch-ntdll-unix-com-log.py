#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Sample the single Wine COM diagnostic that flooded Great Ace Attorney's PE log."""

from pathlib import Path
import sys


ANCHOR = """    int ret = write( 2, params->str, params->len );
    ios_steam_api_dbg_hook( params->str, params->len );"""
FILTER = """/* madeira-bcd (2026-12-15): Great Ace Attorney logged this one COM error over
 * 1.7 million times in 133 seconds. Sample it before writing to the session file.
 * The PE COM function still returns CO_E_NOTINITIALIZED on every failed call. */
static BOOL ios_skip_repeated_com_log( const char *str, unsigned int len )
{
    static _Thread_local unsigned int occurrences;
    static const char message[] = "err:ole:com_get_class_object apartment not initialised\\n";
    unsigned int prefix, count;

    if (!str || len <= sizeof(message) - 1) return FALSE;
    prefix = len - (sizeof(message) - 1);
    if (prefix != 5 || str[4] != ':' || memcmp( str + prefix, message, sizeof(message) - 1 )) return FALSE;
    for (unsigned int i = 0; i < 4; ++i)
        if (!((str[i] >= '0' && str[i] <= '9') || (str[i] >= 'a' && str[i] <= 'f'))) return FALSE;

    count = ++occurrences;
    /* Retain the first four messages on each thread, then the next powers of two. */
    return count > 4 && (count & (count - 1)) != 0;
}
"""
DECLARATION = "extern void ios_steam_api_dbg_hook( const char *str, unsigned int len );\n"
CALL = "    if (ios_skip_repeated_com_log( params->str, params->len )) return params->len;\n"


def patch(source):
    if "ios_skip_repeated_com_log" in source:
        if (source.count(FILTER) == 1 and source.count(CALL + ANCHOR) == 1
                and source.count("ios_skip_repeated_com_log") == 2):
            return source
        raise ValueError("partial COM diagnostic patch")
    if source.count(ANCHOR) != 1 or source.count(DECLARATION) != 1:
        raise ValueError("expected Wine PE debug-write anchor after the Steam diagnostic hook")
    return source.replace(DECLARATION, DECLARATION + "\n" + FILTER).replace(ANCHOR, CALL + ANCHOR)


def main():
    if len(sys.argv) != 2:
        sys.exit(f"usage: {Path(__file__).name} WINE/dlls/ntdll/unix/debug.c")
    path = Path(sys.argv[1])
    try:
        source = path.read_text()
        result = patch(source)
        if result != source:
            path.write_text(result)
    except (OSError, ValueError) as exc:
        sys.exit(f"{Path(__file__).name}: {exc}")
    print("Wine PE COM diagnostic patch " + ("applied" if result != source else "already applied"))


if __name__ == "__main__":
    main()
