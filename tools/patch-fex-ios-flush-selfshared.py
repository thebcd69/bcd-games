#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""FEX ARM64EC: keep flush/dirty callbacks from deadlocking on this thread's own CodeInvalidationMutex hold (Issue #112).

Football Manager 27 (thebcd69/bcd-games#112, bookun97, 0.1.1009) hits a
deterministic self-deadlock at stage 4 after a heavy guest exception/fault
storm ([fault_rip] cnt=173000, code=c0000005):

  Arm64JITCore::CompileCode (JIT.cpp:1428, libarm64ecfex+0xc05f0)
    -> NtFlushInstructionCache(NtCurrentProcess(), CodeBegin, CodeOnlySize)
    -> ntdll!NtFlushInstructionCache (signal_arm64ec.c:1376, ntdll+0x59958)
    -> libarm64ecfex!BTCpu64FlushInstructionCache (Module.cpp:1789)
    -> InvalidationTracker::InvalidateAlignedInterval -> InvalidateIntervalInternal
    -> std::scoped_lock CodeLock(CTX.GetCodeInvalidationMutex()) [EXCLUSIVE]
    -> WaitOnAddress (libarm64ecfex+0x136504) on the exact same fexlock
       that CompileBlock already holds SHARED (w=00010001).

Normally Dispatcher.cpp's EmitSignalGuardedRegion sets CPUArea->InSyscallCallback=1
before calling CompileBlock, causing ntdll!NtFlushInstructionCache to skip its
callback. When a nested fault/SEH dispatch (ResetToConsistentState or an inner
EmitSignalGuardedRegion exit) clears that 1-byte boolean back to 0 while an outer
CompileBlock still holds CodeInvalidationMutex SHARED, the flush of FEX's own
ARM64 JIT buffer re-enters BTCpu64FlushInstructionCache and deadlocks forever
behind its own shared hold (WritePriorityMutex has no read-to-write upgrade).

Exact same pattern as tools/patch-fex-ios-mapview-selfshared.py: before taking
ThreadCreationMutex + CodeInvalidationMutex exclusively in
FlushInstructionCacheHeavy, BTCpu64FlushInstructionCache, and
BTCpu64NotifyMemoryDirty, check whether this exact thread already holds
CodeInvalidationMutex shared (TEB+0x16f0 depth != 0 && TEB+0x16f8 == stamp) or
is inside an unpublished nested compile (TEB+0x16d0 != 0). Every normal guest
FlushInstructionCache has both slots 0 and runs completely unchanged.

Applied by tools/build-xtajit64.sh to every pin (Module.cpp is restored after
the build); idempotent, all-or-nothing, fails by name when an anchor moves.
Usage: patch-fex-ios-flush-selfshared.py FEX-ROOT
"""
from pathlib import Path
import sys

MARKER = "flush-selfshared-v1 madeira-bcd"

HELPER_ANCHOR = "void FlushInstructionCacheHeavy(const void* Address, SIZE_T Size) {\n"
HELPER = (
    "// " + MARKER + " (thebcd69/bcd-games#112, Football Manager 27):\n"
    "// CompileCode / IOSFlushOneInstr call NtFlushInstructionCache on FEX's own JIT\n"
    "// pool while CompileBlock holds CodeInvalidationMutex SHARED. If a nested guest\n"
    "// fault/SEH cleared CPUArea->InSyscallCallback, Wine's NtFlushInstructionCache\n"
    "// re-enters BTCpu64FlushInstructionCache and takes CodeInvalidationMutex\n"
    "// EXCLUSIVELY on the same thread (guaranteed self-deadlock, w=00010001). Every\n"
    "// normal guest flush runs with TEB+0x16f0 == 0 and TEB+0x16d0 == 0.\n"
    "static bool IosFlushSelfHoldsCodeLock() {\n"
    "  if (!CTX) {\n"
    "    return false;\n"
    "  }\n"
    "  uint64_t Teb = 0;\n"
    "  __asm__ volatile(\"mov %0, x18\" : \"=r\"(Teb));\n"
    "  const uint64_t Stamp = CTX->GetCodeInvalidationMutex().IosStampAddress();\n"
    "  auto SelfHeld = [Stamp](uint64_t T) {\n"
    "    if (!T) {\n"
    "      return false;\n"
    "    }\n"
    "    const bool SharedSelf = *reinterpret_cast<const uint32_t*>(T + 0x16f0) != 0 &&\n"
    "                            *reinterpret_cast<const uint64_t*>(T + 0x16f8) == Stamp;\n"
    "    const bool UnpubSelf = *reinterpret_cast<const uint64_t*>(T + 0x16d0) != 0;\n"
    "    return SharedSelf || UnpubSelf;\n"
    "  };\n"
    "#ifdef FEX_IOS_HOST\n"
    "  const uint64_t TebTsd = reinterpret_cast<uint64_t>(IOSLoadTEB());\n"
    "#else\n"
    "  const uint64_t TebTsd = 0;\n"
    "#endif\n"
    "  return SelfHeld(Teb) || (TebTsd != Teb && SelfHeld(TebTsd));\n"
    "}\n\n"
)

HOOKS = [
    "void FlushInstructionCacheHeavy(const void* Address, SIZE_T Size) {\n",
    "void BTCpu64FlushInstructionCache(const void* Address, SIZE_T Size) {\n",
    "void BTCpu64NotifyMemoryDirty(void* Address, SIZE_T Size) {\n",
]

LOCK_LINE = (
    "  std::scoped_lock Lock(ThreadCreationMutex);\n"
    "  InvalidationTracker->InvalidateAlignedInterval(reinterpret_cast<uint64_t>(Address), static_cast<uint64_t>(Size), false);\n"
)

GUARD = (
    "  if (IosFlushSelfHoldsCodeLock()) {   // " + MARKER + "\n"
    "    static std::atomic<uint32_t> Skips {0};\n"
    "    const auto N = ++Skips;\n"
    "    if (N <= 16) {\n"
    "      LogMan::Msg::EFmt(\"[flush-selfshared] madeira-bcd #{} addr={} size={:#x}: thread already holds CodeInvalidationMutex shared -- skipping self-deadlocking re-entry\",\n"
    "                        N, Address, static_cast<uint64_t>(Size));\n"
    "    }\n"
    "    return;\n"
    "  }\n\n"
)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.strip().splitlines()[-1])
    path = Path(sys.argv[1]) / "Source/Windows/ARM64EC/Module.cpp"
    src = path.read_text()
    if MARKER in src:
        print("ARM64EC/Module.cpp: flush self-shared guard is already in; nothing to do")
        return
    if src.count(HELPER_ANCHOR) != 1:
        sys.exit("patch-fex-ios-flush-selfshared: FlushInstructionCacheHeavy signature not found once (FEX changed)")
    out = src.replace(HELPER_ANCHOR, HELPER + HELPER_ANCHOR, 1)
    for head in HOOKS:
        if out.count(head) != 1:
            sys.exit(f"patch-fex-ios-flush-selfshared: {head.split('(')[0]} not found once (FEX changed)")
        start = out.index(head)
        end = out.find("\n}\n", start)
        if end < 0:
            sys.exit(f"patch-fex-ios-flush-selfshared: end of {head.split('(')[0]} not found (FEX changed)")
        body = out[start:end + 1]
        if body.count(LOCK_LINE) != 1:
            sys.exit(f"patch-fex-ios-flush-selfshared: lock/invalidate anchor not found once in {head.split('(')[0]} (FEX changed)")
        patched_body = body.replace(LOCK_LINE, GUARD + LOCK_LINE, 1)
        out = out[:start] + patched_body + out[end + 1:]
    path.write_text(out)
    print("ARM64EC/Module.cpp: flush/dirty callbacks now skip self-deadlocking CodeInvalidationMutex re-entry")


if __name__ == "__main__":
    main()
