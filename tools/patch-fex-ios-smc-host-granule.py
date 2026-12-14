#!/usr/bin/env python3
"""Arm, lift and invalidate FEX's SMC write trap per 16 KB host page on iOS.

FEX tracks self-modifying code per 4 KB guest page: compiling a block write-
protects the 4 KB page it came from (ReprotectRWXIntervals), and a write fault
there invalidates that 4 KB page and makes it writable again. On iOS the host
page is 16 KB, and Wine has to make the whole host page writable as soon as
any one of its four 4 KB pages is writable. Two things then go wrong:

  * Compiling from one 4 KB page of a fresh RWX section (every page still
    EXECUTE_WRITECOPY) protects only that page; its three neighbours keep the
    host page writable, so the trap is never armed ("[rwx-fault] ... trap:
    OFF: ... a neighbouring 4 KB page of it is WRITECOPY", vprot 25 2d 25 25).
  * A write fault lifts the trap of the faulting 4 KB page, which silently
    lifts it for the other three as well, while their compiled code is kept.

A protected program that rewrites the instruction after the one writing
(Persona 5 Royal's stub at P5R.exe+0x1406b720: `add dword [rip+0],K` then the
decrypted `cpuid`, re-encrypted by `xor dword [rip-0xe],K'`) then runs FEX's
translation of the encrypted bytes, falls into the middle of an instruction
and stops with c000001d ("Invalid instruction in entry block").

With MADEIRA_FEX_SMC_HOST_GRANULE=1 the tracker works in host pages: a block
compile write-protects every RWX 4 KB page of its 16 KB host page, a write
fault invalidates the code of the whole host page, and a hot SMC page makes
its whole host page hot. Off (unset or any other value) nothing changes.

Apply to the temporary ARM64EC build copy (tools/build-xtajit64.sh); the
pinned submodule is never updated. Refuses if an anchor is missing.
"""
from pathlib import Path
import sys

MARKER = "madeira-bcd: smc-host-granule v1"
TRACKER = "Source/Windows/Common/InvalidationTracker.cpp"

HELPERS_ANCHOR = "static bool ProtHasExec(ULONG Prot) {"
HELPERS = """// """ + MARKER + """: the SMC trap in host pages (tools/patch-fex-ios-smc-host-granule.py).
#ifdef FEX_IOS_HOST
static bool SMCHostGranuleEnabled() {
  static const bool Enabled = [] {
    const char* Env = getenv("MADEIRA_FEX_SMC_HOST_GRANULE");
    const bool On = Env && Env[0] == '1' && !Env[1];
    if (On) {
      LogMan::Msg::EFmt("[smc-granule] madeira-bcd MADEIRA_FEX_SMC_HOST_GRANULE=1: the SMC write trap is armed, lifted and "
                        "invalidated per 16 KB host page");
    }
    return On;
  }();
  return Enabled;
}
static uint64_t SMCGranuleMask() {
  return SMCHostGranuleEnabled() ? ~uint64_t {0x3FFF} : static_cast<uint64_t>(FEXCore::Utils::FEX_PAGE_MASK);
}
#else
static uint64_t SMCGranuleMask() {
  return FEXCore::Utils::FEX_PAGE_MASK;
}
#endif
static uint64_t SMCGranuleSize() {
  return ~SMCGranuleMask() + 1;
}

"""

FAULT_OLD = """      InvalidateIntervalInternalLocked(FaultAddress & FEXCore::Utils::FEX_PAGE_MASK, FEXCore::Utils::FEX_PAGE_SIZE);

      // Invalidate, then unprotect the faulting page"""
FAULT_NEW = """      // """ + MARKER + """: lifting the trap of one 4 KB page lifts it for its whole host page.
      InvalidateIntervalInternalLocked(FaultAddress & SMCGranuleMask(), SMCGranuleSize());

      // Invalidate, then unprotect the faulting page"""

HOT_OLD = """  const auto Page = Address & FEXCore::Utils::FEX_PAGE_MASK;
  for (uint32_t i = 0; i < Used; ++i) {
    if (HotPages[i].load(std::memory_order_acquire) == Page) {
      return true;
    }
  }
  return false;
}"""
HOT_NEW = """  // """ + MARKER + """: a hot page keeps its whole host page writable, so the whole host page is hot.
  const auto GranuleMask = SMCGranuleMask();
  const auto Page = Address & GranuleMask;
  for (uint32_t i = 0; i < Used; ++i) {
    const auto Hot = HotPages[i].load(std::memory_order_acquire);
    if (Hot && (Hot & GranuleMask) == Page) {
      return true;
    }
  }
  return false;
}"""

PROTECT_OLD = """bool InvalidationTracker::ProtectRWXIntervalsInternal(uint64_t Address, uint64_t Size, bool ForWriteLocked) {
  const auto End = Address + Size;
  std::shared_lock Lock(IntervalsLock);"""
PROTECT_NEW = """bool InvalidationTracker::ProtectRWXIntervalsInternal(uint64_t Address, uint64_t Size, bool ForWriteLocked) {
  // """ + MARKER + """: the host protects 16 KB at a time; work on every host page the range touches.
  const auto GranuleMask = SMCGranuleMask();
  const auto End = (Address + Size + ~GranuleMask) & GranuleMask;
  Address &= GranuleMask;
  Size = End - Address;
  std::shared_lock Lock(IntervalsLock);"""


def replace_once(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit(f"patch-fex-ios-smc-host-granule: anchor '{what}' found {n} times (expected 1); not applied")
    return text.replace(old, new)


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: patch-fex-ios-smc-host-granule.py <FEX tree>")
    path = Path(sys.argv[1]) / TRACKER
    text = path.read_text()
    if MARKER in text:
        print("FEX: smc-host-granule already applied")
        return
    text = replace_once(text, HELPERS_ANCHOR, HELPERS + HELPERS_ANCHOR, "ProtHasExec")
    text = replace_once(text, FAULT_OLD, FAULT_NEW, "HandleRWXAccessViolation invalidation")
    text = replace_once(text, HOT_OLD, HOT_NEW, "IsHotSMCPage")
    text = replace_once(text, PROTECT_OLD, PROTECT_NEW, "ProtectRWXIntervalsInternal")
    path.write_text(text)
    print("FEX: SMC write trap per 16 KB host page (MADEIRA_FEX_SMC_HOST_GRANULE=1)")


if __name__ == "__main__":
    main()
