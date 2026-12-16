#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Pass zero remaining memory through after a successful local headroom sample."""

from pathlib import Path
import sys


OLD = """    if (!avail) break;
    a->len = avail;
    a->ptr = foot;
    a->ret = 1;"""
NEW = """    /* BCD (2026-12-15): zero headroom after a valid local reading is pressure.
     * Keep it distinct from an unavailable metric so auto clamp can recover. */
    static atomic_bool headroom_measured;
    if (avail)
      atomic_store_explicit(&headroom_measured, true, memory_order_relaxed);
    else if (!foot || !atomic_load_explicit(&headroom_measured, memory_order_relaxed))
      break;
    a->len = avail;
    a->ptr = foot;
    a->ret = 1;"""
OLD_NOTE = """               * bytes (0 when task_info fails), ret = 1. ret stays 0 when the
               * limit is unknown (0 from os_proc_available_memory) and in
               * remote mode, where textures live on the other machine. No"""
NEW_NOTE = """               * bytes (0 when task_info fails), ret = 1 for a known metric.
               * ret stays 0 before the first usable sample and in remote mode,
               * where textures live on the other machine. No"""


def patch(source):
    if source.count(NEW) == 1 and source.count(NEW_NOTE) == 1:
        return source
    if source.count(OLD) != 1 or source.count(OLD_NOTE) != 1:
        raise ValueError("headroom query anchor did not match exactly once")
    return source.replace(OLD, NEW).replace(OLD_NOTE, NEW_NOTE)


def main():
    if len(sys.argv) > 2:
        sys.exit(f"usage: {Path(__file__).name} DXMT/src/winemetal/unix/winemetal_unix.c")
    path = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("dxmt/src/winemetal/unix/winemetal_unix.c")
    try:
        source = path.read_text()
        result = patch(source)
        if result != source:
            path.write_text(result)
    except (OSError, ValueError) as exc:
        sys.exit(f"{Path(__file__).name}: {exc}")
    print("WineMetal headroom query patch " + ("applied" if result != source else "already applied"))


if __name__ == "__main__":
    main()
