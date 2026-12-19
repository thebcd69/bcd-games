#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Opt-in ARM64EC experiment. BCD_FEX_AVXHIGH=probe observes the existing
translation. Set 1 to also commit dirty split YMM halves before GuestOpcode.
The Wine 12 build instead uses wine12: no test logging, no extra stores
unless that game requests exact AVX exception state. Unset or 0 makes no edits.

Inspired by the question in dartersfloss/WinMac 966fc2e01d44,
tools/macos/patches-fex/0002-fexcore-flush-avx-high-before-side-effects.patch.
Independent implementation on BCD's FEX-2607, retaining its store emitter.
"""
import os
from pathlib import Path
import sys

CORE = "FEXCore/Source/Interface/Core/Core.cpp"
HEADER = "FEXCore/Source/Interface/Core/OpcodeDispatcher.h"
MODULE = "Source/Windows/ARM64EC/Module.cpp"
CONTEXT = "FEXCore/Source/Interface/Context/Context.h"
MARK = "BCD AVXHigh 2026-12-16"
BOUNDARY = """        if (ExtendedDebugInfo || Thread->OpDispatcher->CanHaveSideEffects(TableInfo, DecodedInfo)) {
          Thread->OpDispatcher->_GuestOpcode(InstAddress - GuestRIP);
        }
"""
NEW_BOUNDARY = """        if (ExtendedDebugInfo || Thread->OpDispatcher->CanHaveSideEffects(TableInfo, DecodedInfo)) {
          // BCD AVXHigh 2026-12-16. Finish the previous guest instruction before this one can fault.
          if (HostFeatures.SupportsAVX && !HostFeatures.SupportsSVE256) {
            Thread->OpDispatcher->FlushAVXHighForException();
          }
          Thread->OpDispatcher->_GuestOpcode(InstAddress - GuestRIP);
        }
"""
SIZES = """    const auto GPRSize = GetGPROpSize();
    const auto VectorSize = GetGuestVectorLength();

"""
LOOP = """    while (Bits != 0) {
      uint32_t Index = 63 - std::countl_zero(Bits);
      Ref Value = RegCache.Value[Index];
"""
CLEAR = """    RegCache.Written &= ~Mask;
    RegCache.Cached &= ~Mask;
    RegCache.Partial &= ~Mask;
"""
WRITE = """    EmitCachedWrites(Bits);
""" + CLEAR + """  }

  // BCD AVXHigh 2026-12-16. The exception path reads avx_high from CPUState.
  // Keep the SSA values available and let the usual emitter pair adjacent stores.
  void FlushAVXHighForException() {
    static_assert(AVXHigh0Index == 48 && AVXHigh15Index == 63);
    constexpr uint64_t HighMask = 0xffffULL << AVXHigh0Index;
    if (const uint64_t Dirty = RegCache.Written & HighMask) {
      EmitCachedWrites(Dirty);
      RegCache.Written &= ~Dirty;
    }
  }

private:
  void EmitCachedWrites(uint64_t Bits) {
""" + SIZES + LOOP
PACKED = """  Args->Context = StoreStateToPackedECContext(Thread, Context.Fpcr, Context.Fpsr);
"""
# The stand-alone x64 test leaves a tag in R10 and a case number in R11.
# Report matches only. Do not dump guest registers or dereference guest pointers.
OBSERVE = """  // BCD AVXHigh 2026-12-16. Only the tagged tests/x64/fex-avx-high.c fault.
  const auto& Packed = Args->Context;
  if (Rec.ExceptionCode == EXCEPTION_ACCESS_VIOLATION && Packed.X4 == 0x424344594d4d3031ULL &&
      Packed.X5 >= 1 && Packed.X5 <= 4) {
    uint64_t Low[2], High[2];
    memcpy(Low, &Packed.V[0], sizeof(Low));
    memcpy(High, &Packed.V[16], sizeof(High));
    const bool LowOK = Low[0] == 0x1122334455667788ULL && Low[1] == 0x99aabbccddeeff00ULL;
    const bool HighOK = Packed.X5 == 2 ? !(High[0] | High[1])
                                      : High[0] == 0x13579bdf2468ace0ULL && High[1] == 0xfedcba9876543210ULL;
    const bool Marked = (Packed.ContextFlags & CONTEXT_ARM64_FEX_YMMSTATE) == CONTEXT_ARM64_FEX_YMMSTATE;
    LogMan::Msg::EFmt("[avx-high] mode=MODE case={} packed-lo={} packed-hi={} ymm-flag={}", Packed.X5, LowOK, HighOK, Marked);
  }
"""


def edits(mode):
    active = {MODULE: [(PACKED, PACKED + OBSERVE.replace("mode=MODE", "mode=" + mode))]}
    if mode in ("1", "wine12"):
        active[CORE] = [(BOUNDARY, NEW_BOUNDARY)]
        # Move the existing write loop into a shared helper. The full flush
        # still calculates flags first and invalidates the exact original mask.
        active[HEADER] = [
            (SIZES + "    // Write backwards.", "    // Write backwards."),
            (LOOP, WRITE),
            (CLEAR + "  }\n\n  IR::OpSize GetGPROpSize()", "  }\n\npublic:\n  IR::OpSize GetGPROpSize()"),
        ]
    if mode == "wine12":
        # Read the choice once before compiling any guest blocks. No probes
        # or test-only tags in production. The shim is also used by AVX
        # without AVX2. The same process opt-in protects the ntdll side.
        del active[MODULE]
        field = "  FEXCore::HostFeatures HostFeatures;\n"
        entry = "  // Track atomic TSO emulation configuration.\n"
        active[CONTEXT] = [(field, field + "  bool BcdSaveAvxForFaults {}; // " + MARK + "\n")]
        active[CORE] = [(entry, """  // BCD AVXHigh 2026-12-16. Opt in per process. Do not change the CPU model.
  if (HostFeatures.SupportsAVX && !HostFeatures.SupportsSVE256) {
    const char* Choice = getenv("MADEIRA_WINE12_AVX_STATE");
    BcdSaveAvxForFaults = Choice && Choice[0] == '1' && Choice[1] == 0;
  }
""" + entry),
                        (BOUNDARY, NEW_BOUNDARY.replace("HostFeatures.SupportsAVX && !HostFeatures.SupportsSVE256",
                                                        "BcdSaveAvxForFaults"))]
    return active


def patch(sources, mode):
    if mode not in ("0", "probe", "1", "wine12"):
        raise ValueError("BCD_FEX_AVXHIGH must be 0, probe, 1 or wine12")
    active = edits(mode) if mode != "0" else {}
    # BCD 2026-12-17. 2612 exposes feature accessors. The exception
    # callback already receives the packed CPU state by reference.
    if mode != "0" and "HostFeatures.SupportsAVX()" in sources[CORE]:
        if MODULE in active:
            anchor = ("static void RaiseException(FEXCore::Core::InternalThreadState* Thread, "
                      "const EXCEPTION_RECORD& Rec, ARM64_NT_CONTEXT& GuestContext) {\n")
            observe = OBSERVE.replace("Args->Context", "GuestContext").replace(
                "(Packed.ContextFlags & CONTEXT_ARM64_FEX_YMMSTATE) == CONTEXT_ARM64_FEX_YMMSTATE",
                "(Packed.ContextFlags & CONTEXT_ARM64_FLOATING_POINT) == CONTEXT_ARM64_FLOATING_POINT")
            active[MODULE] = [(anchor, anchor + observe.replace("mode=MODE", "mode=" + mode))]
        if CORE in active:
            active[CORE] = [(old, new.replace("HostFeatures.SupportsAVX && !HostFeatures.SupportsSVE256",
                                               "HostFeatures.SupportsAVX() && !HostFeatures.SupportsSVE256()"))
                            for old, new in active[CORE]]
    marked = {name for name, text in sources.items() if MARK in text}
    if marked and marked != set(active):
        raise ValueError("partial or mismatched AVXHigh overlay")
    result = dict(sources)
    for name, replacements in active.items():
        text = sources[name]
        if marked:
            # Invert the replacements in reverse order to verify a repeated run.
            for old, new in reversed(replacements):
                if text.count(new) != 1:
                    raise ValueError(f"{name}: incomplete AVXHigh overlay or wrong mode")
                text = text.replace(new, old, 1)
            if MARK in text:
                raise ValueError(f"{name}: duplicate AVXHigh overlay")
        for old, new in replacements:
            if text.count(old) != 1:
                raise ValueError(f"{name}: expected one anchor for {old.strip()[:48]!r}")
            text = text.replace(old, new, 1)
        if marked and text != sources[name]:
            raise ValueError(f"{name}: changed AVXHigh overlay")
        result[name] = text
    return result


def main(root):
    mode = os.environ.get("BCD_FEX_AVXHIGH", "0")
    sources = {name: (root / name).read_text() for name in (CORE, HEADER, MODULE)}
    if mode == "wine12":
        if os.environ.get("BCD_FEX_READFILE_RWX") != "1" or os.environ.get("BCD_RTCS_TRACE", "0") != "0":
            raise ValueError("AVX state is available only in the Wine 12 process build")
        sources[CONTEXT] = (root / CONTEXT).read_text()
    result = patch(sources, mode)
    for name in result:
        if sources[name] != result[name]:
            (root / name).write_text(result[name])
    print(f"FEX ARM64EC: BCD_FEX_AVXHIGH={mode}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} <FEX root>")
    try:
        main(Path(sys.argv[1]))
    except (OSError, ValueError) as exc:
        sys.exit(f"AVXHigh overlay: {exc}")
