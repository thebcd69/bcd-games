#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Portions copyright 2026 sky9662 (bcd-games #73), adapted by BCD on 2026-12-02.
"""Reconcile a missing ARM64EC executable page with its current Wine mapping."""

from pathlib import Path
import sys

MARK = "turing-exec-recheck-v1"
ANCHOR = """#else
FEXCore::HLE::ExecutableRangeInfo InvalidationTracker::QueryExecutableRange(uint64_t Address) {
  std::shared_lock Lock(IntervalsLock);
#endif
  const auto XResult = XIntervals.Query(Address);"""

EDIT = r"""#else
FEXCore::HLE::ExecutableRangeInfo InvalidationTracker::QueryExecutableRange(uint64_t Address) {
  std::shared_lock Lock(IntervalsLock);
#ifdef FEX_IOS_HOST
  // turing-exec-recheck-v1: a live executable view of a data section can miss
  // the ARM64EC image notification. Recover just the missing guest page.
  static const bool Recheck = [] {
    const auto* Value = std::getenv("MADEIRA_FEX_EXEC_RECHECK");
    return Value && Value[0] == '1' && Value[1] == '\0';
  }();
  if (Recheck && !XIntervals.Query(Address).Enclosed) {
    Lock.unlock();
    bool Restored = false;
    const auto Page = Address & FEXCore::Utils::FEX_PAGE_MASK;
    const auto PageSize = FEXCore::Utils::FEX_PAGE_SIZE;
    {
      std::unique_lock WriteLock(IntervalsLock);
      if (!XIntervals.Query(Address).Enclosed && Page <= std::numeric_limits<uint64_t>::max() - PageSize) {
        MEMORY_BASIC_INFORMATION Mem {};
        // As in the WOW64 lookup, take this snapshot while serializing interval
        // changes. Wine remains authoritative for commitment and protection.
        if (VirtualQuery(reinterpret_cast<LPCVOID>(Address), &Mem, sizeof(Mem)) == sizeof(Mem) &&
            Mem.State == MEM_COMMIT && Mem.Type == MEM_MAPPED &&
            !(Mem.Protect & (PAGE_GUARD | PAGE_NOACCESS)) && ProtHasExec(Mem.Protect)) {
          const auto Base = reinterpret_cast<uint64_t>(Mem.BaseAddress);
          if (Page >= Base && Page - Base < Mem.RegionSize && Mem.RegionSize - (Page - Base) >= PageSize) {
            const FEXCore::IntervalList<uint64_t>::Interval Span {Page, Page + PageSize};
            XIntervals.Insert(Span);
            if (ProtIsWritable(Mem.Protect)) {
              RWXIntervals.Insert(Span);
            }
            Restored = true;
          }
        }
      }
    }
    if (Restored) {
      static std::atomic<uint32_t> Logged {0};
      if (Logged.fetch_add(1, std::memory_order_relaxed) < 32) {
        LogMan::Msg::EFmt("[tc-exec-recheck] restored guest page {:#x}", Page);
      }
    }
    Lock.lock();
  }
#endif
#endif
  const auto XResult = XIntervals.Query(Address);"""


def patched(source):
    if source.count(EDIT) == 1 and source.count(MARK) == 1:
        return source
    if MARK in source or source.count(ANCHOR) != 1:
        raise ValueError("expected one unpatched ARM64EC QueryExecutableRange anchor")
    return source.replace(ANCHOR, EDIT, 1)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    original = path.read_text()
    try:
        result = patched(original)
    except ValueError as error:
        sys.exit(f"patch-fex-ios-exec-recheck: {error}: {path}")
    if result != original:
        path.write_text(result)
