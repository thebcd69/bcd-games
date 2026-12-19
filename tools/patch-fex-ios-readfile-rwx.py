#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""BCD_FEX_READFILE_RWX=1 is a build-only experiment for ARM64EC.

Publish a conservative, never-cleared bit before every RWX insertion. Only a
range with no such history can bypass the three locks. Otherwise keep
ThreadCreationMutex through the exact probe: NotifyUnmapViewOfSection removes
the old intervals BEFORE unmapping and releases this mutex AFTER. On any
uncertainty drop both probes before entering the original exclusive path.
"""
from pathlib import Path
import os
import sys

MODULE = "Source/Windows/ARM64EC/Module.cpp"
HEADER = "Source/Windows/Common/InvalidationTracker.h"
TRACKER = "Source/Windows/Common/InvalidationTracker.cpp"
MARK = "BCD ReadFile 2026-12-16"

HISTORY = """  // BCD ReadFile 2026-12-16. A 128 KiB monotone summary. One bit
  // covers 64 KiB (a multiple of both supported SMC granules). Addresses
  // 64 GiB apart deliberately alias. Stale bits and collisions cost a
  // locked lookup, never an untracked write. Never clear on unmap: a
  // section can still be mapped after it leaves the exact interval list.
  class RecordedRWX final : private FEXCore::IntervalList<uint64_t> {
    using List = FEXCore::IntervalList<uint64_t>;
    static constexpr unsigned Words = 1U << 14;
    static_assert(std::atomic<uint64_t>::is_always_lock_free);
    std::atomic<uint64_t> Bits[Words] {};
    std::atomic<bool> Saturated {false};

    static uint64_t Mask(uint64_t First, uint64_t Last, uint64_t Word) {
      const auto Lo = (First >> 6) == Word ? (First & 63) : 0;
      const auto Hi = (Last >> 6) == Word ? (Last & 63) : 63;
      return (UINT64_MAX << Lo) & (UINT64_MAX >> (63 - Hi));
    }

  public:
    using List::Clear;
    using List::Intersect;
    using List::Query;
    using List::Remove;

    void Insert(List::Interval Range) {
      if (Range.Offset == Range.End) return;
      const auto First = Range.Offset >> 16;
      const auto Last = (Range.End - 1) >> 16;
      if (Range.End < Range.Offset || Last - First >= Words * 64U) {
        Saturated.store(true);
      } else {
        for (auto Word = First >> 6; Word <= (Last >> 6); ++Word) {
          Bits[Word % Words].fetch_or(Mask(First, Last, Word));
        }
      }
      List::Insert(Range);
    }

    bool MayContainCode(uint64_t Address, uint64_t Size) const {
      // Limit the number of probes on a large read. Null, wrapping or
      // otherwise ambiguous intervals are always sent to the locked path.
      if (!Address || !Size || Size > (16U << 20) || Size > UINT64_MAX - Address ||
          Address + Size > UINT64_MAX - 65535U || Saturated.load()) return true;
      const auto First = Address >> 16;
      const auto Last = (Address + Size - 1) >> 16;
      for (auto Word = First >> 6; Word <= (Last >> 6); ++Word) {
        if (Bits[Word % Words].load() & Mask(First, Last, Word)) return true;
      }
      return false;
    }
  } RWXIntervals;
"""
MAY = """  bool MayContainCode(uint64_t Address, uint64_t Size) const {
    return RWXIntervals.MayContainCode(Address, Size);
  }
"""
DECL = "  bool BeginUntrackedWriteLocked(uint64_t Address, uint64_t Size);\n"
DEF = "bool InvalidationTracker::BeginUntrackedWriteLocked(uint64_t Address, uint64_t Size) {\n"
PROBE = """// BCD ReadFile 2026-12-16. A false result is a proven miss under the
// same lock order as BeginUntrackedWriteLocked. Never wait on a probe.
bool InvalidationTracker::HasRWXOverlap(uint64_t Address, uint64_t Size) {
  if (!Address || !Size || IntervalsLock.HeldByThisThread()) {
    return true;
  }
  const auto Mask = SMCGranuleMask();
  if (Size > UINT64_MAX - Address || Address + Size > UINT64_MAX - ~Mask) {
    return true;
  }
  const auto Begin = Address & Mask;
  const auto End = (Address + Size + ~Mask) & Mask;
  std::shared_lock Code(CTX.GetCodeInvalidationMutex(), std::try_to_lock);
  if (!Code.owns_lock()) {
    return true;
  }
  std::shared_lock Intervals(IntervalsLock, std::try_to_lock);
  if (!Intervals.owns_lock()) {
    return true;
  }
  return !SMCDetectionDisabled && RWXIntervals.Intersect({Begin, End});
}

"""
GRANULE = """  const auto GranuleMask = SMCGranuleMask();
  const auto End = (Address + Size + ~GranuleMask) & GranuleMask;
  Address &= GranuleMask;
  Size = End - Address;
  std::shared_lock Lock(IntervalsLock);
"""
# A nested callback cannot borrow an outer read's paired AFTER. The low byte
# of the owned TEB slot remains the original flag for the Unix exit hook.
SLOT = """  return reinterpret_cast<bool*>(reinterpret_cast<uintptr_t>(NtCurrentTeb()) + 0x1700);
}
"""
NEW_SLOT = """  // BCD ReadFile 2026-12-16. Use the same TSD-backed TEB as GetCPUArea.
  return Teb ? reinterpret_cast<bool*>(reinterpret_cast<uintptr_t>(Teb) + 0x1700) : nullptr;
}

static uint32_t& IosNestedRWXReads(bool* Slot) {
  // Upper word of our existing Instrumentation[9]. Slot 10 starts at 0x1708.
  return *reinterpret_cast<uint32_t*>(reinterpret_cast<uintptr_t>(Slot) + 4);
}
"""
STATE = "  auto* ThreadState = HasCPUArea() ? GetCPUArea().ThreadState() : nullptr;   // ec-no-cpu-area-v1 madeira-bcd\n"
AFTER = """  bool* InLockedRead = IosInLockedRWXReadSlot();

  if (After) {
    if (*InLockedRead) {
"""
BEFORE = """  if (!InvalidationTracker || !ThreadState) {
    return;
  }

  ThreadCreationMutex.lock();
  CTX->GetCodeInvalidationMutex().lock();
"""
NEW_BEFORE = """  if (*InLockedRead) {
    // The outer syscall already owns both locks. Its lifetime must cover
    // every nested AFTER, even if the CPU area disappears in the meantime.
    ++IosNestedRWXReads(InLockedRead);
    if (InvalidationTracker && ThreadState) {
      InvalidationTracker->BeginUntrackedWriteLocked(reinterpret_cast<uint64_t>(Address), static_cast<uint64_t>(Size));
    }
    return;
  }

  if (!InvalidationTracker || !ThreadState) {
    return;
  }

  if (!InvalidationTracker->MayContainCode(reinterpret_cast<uint64_t>(Address), static_cast<uint64_t>(Size))) {
    return;
  }
  ThreadCreationMutex.lock();
  if (!InvalidationTracker->HasRWXOverlap(reinterpret_cast<uint64_t>(Address), static_cast<uint64_t>(Size))) {
    ThreadCreationMutex.unlock();
    return;
  }
  CTX->GetCodeInvalidationMutex().lock();
"""
EDITS = {
    HEADER: [("  FEXCore::IntervalList<uint64_t> RWXIntervals;\n", HISTORY),
             (DECL, DECL + MAY + "  bool HasRWXOverlap(uint64_t Address, uint64_t Size); // BCD ReadFile 2026-12-16\n")],
    TRACKER: [(DEF, PROBE + DEF)],
    MODULE: [
        ("  InvalidationTracker.emplace(*CTX, Threads);\n",
         '  InvalidationTracker.emplace(*CTX, Threads);\n  LogMan::Msg::IFmt("[readfile-rwx] ARM64EC range history v2");\n'),
        ("static bool* IosInLockedRWXReadSlot() {", "static bool* IosInLockedRWXReadSlot(void* Teb = IOSLoadTEB()) {"),
        (SLOT, NEW_SLOT),
        (STATE + AFTER, AFTER.replace("\n\n", "\n  if (!InLockedRead) return;\n" + STATE + "\n") + """      if (IosNestedRWXReads(InLockedRead)) {
        --IosNestedRWXReads(InLockedRead);
        return;
      }
"""),
        (BEFORE, NEW_BEFORE),
        ("    *InLockedRead = true;", "    IosNestedRWXReads(InLockedRead) = 0;\n    *InLockedRead = true;"),
        ("  auto* InLockedRead = IosInLockedRWXReadSlot();", "  auto* InLockedRead = IosInLockedRWXReadSlot(TebPtr);"),
        ("  if (RWXRead) {\n    *InLockedRead = false;\n    auto* ThreadState = GetCPUArea().ThreadState();",
         "  if (RWXRead) {\n    IosNestedRWXReads(InLockedRead) = 0;\n    *InLockedRead = false;\n"
         "    auto* ThreadState = TebPtr == IOSLoadTEB() && HasCPUArea() ? GetCPUArea().ThreadState() : nullptr;"),
    ],
}


def main(root):
    mode = os.environ.get("BCD_FEX_READFILE_RWX", "0")
    if mode not in ("0", "1"):
        sys.exit("BCD_FEX_READFILE_RWX must be 0 or 1")
    contents = {path: (root / path).read_text() for path in EDITS}
    marked = [MARK in contents[path] for path in EDITS]
    if any(marked) and (mode == "0" or not all(marked)):
        sys.exit("partial or stale ReadFile overlay")
    if mode == "0":
        return
    if contents[TRACKER].count(GRANULE) != 1:
        sys.exit("ReadFile overlay requires the current SMC granule calculation")
    result = {}
    for path, changes in EDITS.items():
        text = contents[path]
        if all(marked):
            for old, new in reversed(changes):
                if text.count(new) != 1:
                    sys.exit(f"{path}: incomplete ReadFile overlay")
                text = text.replace(new, old, 1)
        for old, new in changes:
            if text.count(old) != 1:
                sys.exit(f"{path}: ReadFile anchor changed: {old[:48]!r}")
            text = text.replace(old, new, 1)
        if all(marked) and text != contents[path]:
            sys.exit(f"{path}: mismatched ReadFile overlay")
        result[path] = text
    for path, text in result.items():
        if contents[path] != text:
            (root / path).write_text(text)
    print("FEX ARM64EC: BCD_FEX_READFILE_RWX=1, shared probe for data reads")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} <FEX root>")
    main(Path(sys.argv[1]))
