#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Sample the ordinary WoW64 SMC log after its first 256 lines."""

from pathlib import Path
import sys

FILE = 'Source/Windows/WOW64/Module.cpp'
OLD = '          LogMan::Msg::DFmt("Handled self-modifying code: pc: {:X} fault: {:X}", Context->Pc, FaultAddress);'
NEW = '''          // Modified by BCD (2026-12-02): preserve the 256-line diagnostic threshold, then sample repeated faults.
          static std::atomic<uint64_t> HandledSmcWrites {};
          const auto Count = HandledSmcWrites.fetch_add(1, std::memory_order_relaxed) + 1;
          if (Count <= 256 || Count % 4096 == 0) {
            LogMan::Msg::DFmt("Handled self-modifying code: pc: {:X} fault: {:X}", Context->Pc, FaultAddress);
          }'''


if __name__ == '__main__':
    try:
        path = Path(sys.argv[1]) / FILE
        source = path.read_text()
        if source.count(OLD) == 1 and NEW not in source:
            path.write_text(source.replace(OLD, NEW, 1))
        elif source.count(NEW) != 1:
            raise ValueError('WoW64 SMC log site changed')
    except (OSError, ValueError, IndexError) as error:
        sys.exit(f'patch-fex-ios-wow-smc-log: {error}')
    print('FEX WoW64 handled SMC log sampled')
