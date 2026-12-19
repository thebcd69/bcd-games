#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Opt-in reset observations for ARM64EC FEX and the two BCD Wine source layouts.

BCD_RTCS_TRACE=1 is a build option. Apply only to the staged sources. For 11.4
select the rebuilt set (MADEIRA_WIN64_FRESH=1). Keep BCD_FEX_AVXHIGH=0 for
reset-only comparisons. The dispatch slot is a snapshot before the assembly
reload. A missing post event alone does not establish a native continuation.
"""
import argparse
import os
from pathlib import Path

MARK = "BCD reset observation 2026-12-16"
FEX = "Source/Windows/ARM64EC/Module.cpp"
WINE = "dlls/ntdll/signal_arm64ec.c"
EVENT = "[rtcs-native]"
PE = "[rtcs-observe]"

# Keep formatting on the stack. LogMan's general formatter touches the FEX
# allocator, which the overcommit handler may itself have just serviced.
TSD = r"""// BCD reset observation 2026-12-16. A missing published slot drops the
// sample. Avoid IOSLoadTEB's bootstrap fallback to the volatile Apple x18.
static _TEB* BcdObservationTeb() {
  const uint32_t Offset = IosTebTsdOffset;
  if (!Offset) return nullptr;
  uintptr_t Slots;
  __asm__ volatile("mrs %0, TPIDRRO_EL0" : "=r"(Slots));
  return *reinterpret_cast<_TEB**>((Slots & ~uintptr_t(7)) + Offset);
}
"""
HELPER = r"""
extern "C" int WINAPI __wine_dbg_write(const char*, unsigned int);
static void BcdTraceNative(const char* Why, const EXCEPTION_RECORD* Rec, const ARM64_NT_CONTEXT* Native) {
  static std::atomic<uint32_t> Count {0};
  static std::atomic_flag Busy = ATOMIC_FLAG_INIT;
  if (Count.load(std::memory_order_relaxed) >= 40 || Busy.test_and_set(std::memory_order_acquire)) return;
  static_assert(offsetof(__TEB, LastErrorValue) == 0x68 && offsetof(__TEB, LastStatusValue) == 0x1250);
  auto* Base = BcdObservationTeb();
  auto* Teb = reinterpret_cast<__TEB*>(Base);
  if (Teb && Count.fetch_add(1, std::memory_order_relaxed) < 40) {
    const auto Error = Teb->LastErrorValue;
    const auto Status = Teb->LastStatusValue;
    const auto* Area = ThreadCPUArea(Base).Area;
    char Line[192];
    const auto Out = ::fmt::format_to_n(Line, sizeof(Line) - 1,
        "[rtcs-native] tid={:x} rec={:#x} cause={} next={:#x} sim={} sc={}",
        reinterpret_cast<uintptr_t>(Teb->ClientId.UniqueThread), reinterpret_cast<uintptr_t>(Rec),
        Why, Native->Pc, Area ? int(Area->InSimulation) : -1, Area ? int(Area->InSyscallCallback) : -1);
    if (Out.size <= sizeof(Line) - 1) {
      Line[Out.size] = '\n';
      __wine_dbg_write(Line, static_cast<unsigned int>(Out.size + 1));
    }
    Teb->LastErrorValue = Error;
    Teb->LastStatusValue = Status;
  }
  Busy.clear(std::memory_order_release);
}

"""
HEAD = "NTSTATUS ResetToConsistentState(EXCEPTION_RECORD* Exception, CONTEXT* GuestContext, ARM64_NT_CONTEXT* NativeContext) {\n"
CONT1 = """      if (Cont) {
        NtContinueNative(NativeContext, false);
"""
CONT2 = """  if (Cont) {
    NtContinueNative(NativeContext, false);
"""
# Record decisions already made by the private implementation. No second
# walk of the live JIT structures, no change to the callback or NtContinue ABI.
IMPL = "bool ResetToConsistentStateImpl(const ThreadCPUArea CPUArea, EXCEPTION_RECORD* Exception, CONTEXT* GuestContext, ARM64_NT_CONTEXT* NativeContext)"
CALL = "    Cont = ResetToConsistentStateImpl(CPUArea, Exception, GuestContext, NativeContext);"
CLASSIFY = (
    ("    NativeContext->Pc = reinterpret_cast<uintptr_t>(&ExitFunctionSuspendResumePoint); // Jump to the suspend resume point.", '"suspend-resume"'),
    ("    if (FEX::Windows::CallRetStack::HandleAccessViolation(Thread, FaultAddress, NativeContext->X17)) {", '"call-return-stack"'),
    ("reinterpret_cast<__uint128_t*>(NativeContext->V), &NativeContext->Pc)) {", '"guard-page"'),
    ("    if (InvalidationTracker && InvalidationTracker->HandleRWXAccessViolation(Thread, NativeContext->Pc, FaultAddress, &SmcHotPage)) {", '"rwx"'),
    ("  if (Exception->ExceptionCode == EXCEPTION_DATATYPE_MISALIGNMENT && Exception::HandleUnalignedAccess(CPUArea, *NativeContext, IsJIT)) {",
     'IsJIT ? "jit-unaligned" : "other-unaligned"'),
    ("    CPUArea.Area->InSimulation = 0;", 'IsJIT ? "jit-suspend" : "dispatcher-suspend"'),
)
RETHROW = "  if (IsEmulatorStackAddress(CPUArea, reinterpret_cast<uint64_t>(__builtin_frame_address(0)))) {"
FEX_EDITS = (
    (IMPL, IMPL[:-1] + ", const char*& BcdCause)"),
    ("  bool Cont {};\n  if (Exception->ExceptionCode == EXCEPTION_ACCESS_VIOLATION) {",
     '  const char* BcdCause = "resume";\n  bool Cont {};\n  if (Exception->ExceptionCode == EXCEPTION_ACCESS_VIOLATION) {'),
    (CALL, CALL[:-2] + ", BcdCause);"),
    *((key, key + "\n" + ("      " if key.endswith("{") and not key.startswith("  if ") else "    ") +
       "BcdCause = " + cause + ";") for key, cause in CLASSIFY),
    (RETHROW, '  BcdCause = IsJIT ? "jit-rethrow" : "dispatcher-rethrow";\n' + RETHROW),
    (HEAD, TSD + HELPER + HEAD),
    (CONT1, CONT1.replace("        NtContinueNative",
                         '        BcdTraceNative("overcommit", Exception, NativeContext);\n        NtContinueNative')),
    (CONT2, CONT2.replace("    NtContinueNative",
                         '    BcdTraceNative(BcdCause, Exception, NativeContext);\n    NtContinueNative')),
)

# The PE already logs these events. Extend those calls, retaining the CPU-area
# guard. No new callback, CPU-area write or dispatcher branch.
PRE = r'''            ERR( "[rtcs] pre: code=%08x addr=%p armPc=%p ecRip=%p rtcs=%p insim=%u\n",
                 (unsigned int)rec->ExceptionCode, rec->ExceptionAddress,
                 (void *)(ULONG_PTR)arm_ctx->Pc, (void *)(ULONG_PTR)CTX.Rip,
                 pResetToConsistentState, @AREA@ );
'''
BEFORE = r'''        {
            /* BCD reset observation 2026-12-16. A native thread need not have an area. */
            static LONG bcd_pre;
            CHPE_V2_CPU_AREA_INFO *area = get_arm64ec_cpu_area();
            if (InterlockedCompareExchange( &bcd_pre, 0, 0 ) < 40 && InterlockedIncrement( &bcd_pre ) <= 40)
                ERR( "[rtcs] pre: code=%08x addr=%p armPc=%p ecRip=%p rtcs=%p insim=%u"
                     " [rtcs-observe] v=VERSION rec=%p ctx=%p area=%u state=%u sc=%u xs=%u avx=%u\n",
                     (unsigned int)rec->ExceptionCode, rec->ExceptionAddress,
                     (void *)(ULONG_PTR)arm_ctx->Pc, (void *)(ULONG_PTR)CTX.Rip,
                     pResetToConsistentState, area ? area->InSimulation : 0,
                     rec, context, !!area, !!(area && area->EmulatorData[1]), area ? area->InSyscallCallback : 0,
                     (CTX.ContextFlags & CONTEXT_AMD64_XSTATE) == CONTEXT_AMD64_XSTATE, AVX_MASK );
            else
                ERR( "[rtcs] pre: code=%08x addr=%p armPc=%p ecRip=%p rtcs=%p insim=%u\n",
                     (unsigned int)rec->ExceptionCode, rec->ExceptionAddress,
                     (void *)(ULONG_PTR)arm_ctx->Pc, (void *)(ULONG_PTR)CTX.Rip,
                     pResetToConsistentState, area ? area->InSimulation : 0 );
        }
'''
POST = r'''            ERR( "[rtcs] post: code=%08x addr=%p ecRip=%p ecRsp=%p armPc=%p\n",
                 (unsigned int)rec->ExceptionCode, rec->ExceptionAddress,
                 (void *)(ULONG_PTR)CTX.Rip, (void *)(ULONG_PTR)CTX.Rsp,
                 (void *)(ULONG_PTR)arm_ctx->Pc );
'''
AFTER = r'''        {
            CHPE_V2_CPU_AREA_INFO *area = get_arm64ec_cpu_area();
            ERR( "[rtcs] post: code=%08x addr=%p ecRip=%p ecRsp=%p armPc=%p"
                 " [rtcs-observe] rec=%p ctx=%p area=%u sim=%u sc=%u xs=%u avx=%u\n",
                 (unsigned int)rec->ExceptionCode, rec->ExceptionAddress,
                 (void *)(ULONG_PTR)CTX.Rip, (void *)(ULONG_PTR)CTX.Rsp,
                 (void *)(ULONG_PTR)arm_ctx->Pc, rec, context, !!area, area ? area->InSimulation : 0,
                 area ? area->InSyscallCallback : 0,
                 (CTX.ContextFlags & CONTEXT_AMD64_XSTATE) == CONTEXT_AMD64_XSTATE, AVX_MASK );
        }
'''
PATH = r'''                ERR( "[ki-path] code=%08x ctx=%p Rsp=%p Rip=%p -> %s (patched=%d wow64=%p)\n",
                     (unsigned int)rec->ExceptionCode, context,
                     (void *)(ULONG_PTR)CTX.Rsp,
                     (void *)(ULONG_PTR)CTX.Rip,
                     (pWow64PrepareForException || patched) ? "x64-THUNK (guest hook runs)" : "direct dispatch",
                     patched, pWow64PrepareForException );
'''
ROUTE = PATH.replace(r"wow64=%p)\n", r"wow64=%p) [rtcs-observe] rec=%p slot=%p thunk=%p\n").replace(
    "patched, pWow64PrepareForException );",
    "patched, pWow64PrepareForException, rec, __os_arm64x_dispatch_call_no_redirect,\n"
    "                     KiUserExceptionDispatcher_thunk );").replace("x64-THUNK (guest hook runs)", "x64-THUNK requested")


def wine_edits(text):
    rc2 = "prepare_exception_arm64ec( EXCEPTION_RECORD *rec, struct xcontext *context" in text
    ctx = "context->c.AMD64_Context" if rc2 else "context->AMD64_Context"
    # RC2 init_xcontext constructs this aligned, bounded local. Never follow
    # a guest-supplied CONTEXT_EX offset or extend the 11.4 context.
    mask = "!!(((XSTATE *)(((ULONG_PTR)context->xs + 63) & ~(ULONG_PTR)63))->Mask & XSTATE_MASK_AVX)" if rc2 else "0u"
    area = "get_arm64ec_cpu_area()->InSimulation"
    if "pResetToConsistentState, get_arm64ec_cpu_area() ? " in text:
        area = f"get_arm64ec_cpu_area() ? {area} : 0"

    def expand(s):
        return s.replace("CTX", ctx).replace("AVX_MASK", mask).replace("VERSION", "12" if rc2 else "11").replace("@AREA@", area)

    if rc2 and "    init_xcontext( context, arm_ctx );" not in text:
        raise ValueError("RC2 no longer prepares the expected local XSTATE")
    return [(expand(a), expand(b)) for a, b in ((PRE, BEFORE), (POST, AFTER), (PATH, ROUTE))]


def patch(text, wine, enabled):
    if not enabled:
        if MARK in text:
            raise ValueError("stale reset observations in disabled build")
        return text
    edits = wine_edits(text) if wine else FEX_EDITS
    result = text
    if MARK in text:
        for old, new in reversed(edits):
            if result.count(new) != 1:
                raise ValueError("incomplete reset observations")
            result = result.replace(new, old, 1)
    for old, new in edits:
        if result.count(old) != 1:
            raise ValueError("reset observation anchor changed: " + old.strip()[:60])
        result = result.replace(old, new, 1)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path)
    cli.add_argument("--wine", action="store_true")
    cli.add_argument("--check", action="store_true", help="check the requested marker in a finished DLL")
    args = cli.parse_args()
    mode = os.environ.get("BCD_RTCS_TRACE", "0")
    if mode not in ("0", "1"):
        cli.error("BCD_RTCS_TRACE must be 0 or 1")
    enabled = mode == "1"
    if args.check:
        if ((PE if args.wine else EVENT).encode() in args.path.read_bytes()) != enabled:
            cli.error(f"reset observation mismatch in {args.path}")
        return
    path = args.path / (WINE if args.wine else FEX)
    old = path.read_text()
    new = patch(old, args.wine, enabled)
    if old != new:
        path.write_text(new)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        raise SystemExit(str(exc))
