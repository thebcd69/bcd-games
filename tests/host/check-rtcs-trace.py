#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise opt-in reset observations. --wine12 points at the staged RC2 source."""
import argparse
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools/patch-fex-ios-rtcs-trace.py"
M = runpy.run_path(str(TOOL))
FEX = Path(os.environ.get("FEX_SRC") or ROOT / "FEX")

# Use the production formatter and observer. Only the Apple TSD read, NT types
# and Wine output function are replaced. The output recursively reenters the
# observer and overwrites both thread errors.
STUB = r"""
#define FMT_HEADER_ONLY
#include <fmt/format.h>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <string>
#define WINAPI
struct EXCEPTION_RECORD {};
struct ARM64_NT_CONTEXT { uint64_t Pc; };
struct AreaInfo { unsigned InSimulation, InSyscallCallback; };
struct __TEB {
  char pad[0x68];
  uint32_t LastErrorValue;
  char tail[0x1250 - 0x6c];
  uint32_t LastStatusValue;
  struct { void* UniqueThread; } ClientId;
  AreaInfo* Area;
};
using _TEB = __TEB;
struct ThreadCPUArea { AreaInfo* Area; ThreadCPUArea(_TEB* t) : Area(t->Area) {} };
static __TEB* current;
static __TEB* BcdObservationTeb() { return current; }
@HELPER@
static unsigned calls;
static EXCEPTION_RECORD rec;
static ARM64_NT_CONTEXT native{0x444};
extern "C" int __wine_dbg_write(const char* s, unsigned n) {
  ++calls;
  assert(n > 0 && n < 192 && s[n-1] == '\n');
  std::string text(s, n);
  assert(text.find("[rtcs-native] tid=abc rec=0x") == 0);
  assert(text.find("cause=jit-rethrow next=0x444") != std::string::npos);
  assert(text.find(current->Area ? "sim=1 sc=0" : "sim=-1 sc=-1") != std::string::npos);
  current->LastErrorValue = current->LastStatusValue = 0x777;
  BcdTraceNative("recursive", &rec, &native);
  return -1;
}
int main() {
  BcdTraceNative("no-slot", &rec, &native);
  assert(calls == 0);
  __TEB teb{};
  teb.LastErrorValue = 2;
  teb.LastStatusValue = 3;
  teb.ClientId.UniqueThread = reinterpret_cast<void*>(0xabc);
  current = &teb;
  AreaInfo area{1,0};
  for (unsigned i = 0; i < 90; ++i) {
    teb.Area = i ? &area : nullptr;
    BcdTraceNative("jit-rethrow", &rec, &native);
    assert(teb.LastErrorValue == 2 && teb.LastStatusValue == 3);
    assert(area.InSimulation == 1 && !area.InSyscallCallback && native.Pc == 0x444);
    assert(calls == (i < 40 ? i + 1 : 40));
  }
}
"""


def run(mode, *args, ok=True):
    env = os.environ.copy()
    env.pop("BCD_RTCS_TRACE", None)
    if mode is not None:
        env["BCD_RTCS_TRACE"] = mode
    proc = subprocess.run([sys.executable, TOOL, *args], env=env, capture_output=True)
    assert (proc.returncode == 0) == ok, (mode, args, proc.stderr)


def check(tmp, orig, wine=False):
    file = tmp / M["WINE" if wine else "FEX"]
    file.parent.mkdir(exist_ok=True, parents=True)
    file.write_text(orig)
    args = ["--wine"] if wine else []
    for mode in (None, "0", "bad"):
        run(mode, *args, tmp, ok=mode != "bad")
        assert file.read_text() == orig
    run("0", *args, "--check", file)
    run("1", *args, tmp)
    patched = file.read_text()
    run("1", *args, tmp)
    run("1", *args, "--check", file)
    run("0", *args, "--check", file, ok=False)
    run(None, *args, tmp, ok=False)
    assert patched == file.read_text() != orig
    # Refuse anchor drift and partial application without writing.
    edits = M["wine_edits"](orig) if wine else M["FEX_EDITS"]
    for source, key in ((orig, edits[-1][0]), (patched, edits[-1][1])):
        damaged = source.replace(key, "/* drift */")
        file.write_text(damaged)
        run("1", *args, tmp, ok=False)
        assert file.read_text() == damaged
    return patched


# Execute the exact two Wine logging blocks with and without a CPU area.
# Use only the aligned local XSTATE storage initialized by the RC2 caller.
PE_STUB = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef unsigned long ULONG_PTR;
typedef long LONG;
typedef struct { unsigned InSimulation, InSyscallCallback; void *EmulatorData[2]; } CHPE_V2_CPU_AREA_INFO;
typedef struct { uint64_t Mask; } XSTATE;
typedef struct { uintptr_t Rip, Rsp; unsigned ContextFlags; } AMD64;
typedef struct { AMD64 AMD64_Context; } EC;
struct xcontext { EC c; unsigned char xs[64 + sizeof(XSTATE)]; };
static CHPE_V2_CPU_AREA_INFO *cpu;
static char msg[512];
#define ERR(...) snprintf(msg, sizeof(msg), __VA_ARGS__)
#define get_arm64ec_cpu_area() cpu
#define InterlockedCompareExchange(a,b,c) (*(a))
#define InterlockedIncrement(a) (++*(a))
#define CONTEXT_AMD64_XSTATE 0x100040
#define XSTATE_MASK_AVX 4
int main(void) {
    struct { unsigned ExceptionCode; void *ExceptionAddress; } record = {0}, *rec = &record;
    struct { uintptr_t Pc; } arm = {0}, *arm_ctx = &arm;
    @CTX@ obj = {0}, *context = &obj;
    CHPE_V2_CPU_AREA_INFO area = {1, 1, {0, &obj}};
    void *pResetToConsistentState = NULL;
    @INIT@
    for (unsigned i = 0; i < 42; ++i) {
        cpu = i ? &area : NULL;
        @PRE@
        if (i >= 40) assert(!strstr(msg, "[rtcs-observe]"));
        else assert(strstr(msg, i ? "area=1 state=1 sc=1" : "area=0 state=0 sc=0"));
        assert(area.InSimulation == 1 && area.InSyscallCallback == 1);
        @POST@
        assert(strstr(msg, i ? "area=1 sim=1 sc=1" : "area=0 sim=0 sc=0"));
        assert(strstr(msg, "@AVX@"));
        assert(area.InSimulation == 1 && area.InSyscallCallback == 1);
    }
}
"""


def check_fields(tmp, orig, version):
    before, after, _ = M["wine_edits"](orig)
    ec = version == 12
    init = """context->c.AMD64_Context.ContextFlags = CONTEXT_AMD64_XSTATE;
    ((XSTATE *)(((uintptr_t)context->xs + 63) & ~(uintptr_t)63))->Mask = XSTATE_MASK_AVX;"""
    src = PE_STUB.replace("@CTX@", "struct xcontext" if ec else "EC").replace("@INIT@", init if ec else "")
    src = src.replace("@PRE@", before[1]).replace("@POST@", after[1])
    (tmp / "pe.c").write_text(src.replace("@AVX@", "xs=1 avx=1" if ec else "xs=0 avx=0"))
    subprocess.run(["cc", "-O1", "-Werror", tmp / "pe.c", "-o", tmp / "pe"], check=True)
    subprocess.run([tmp / "pe"], check=True)


def check_wine(tmp, src, version):
    orig = (src / M["WINE"]).read_text()
    if version == 11:
        guard = runpy.run_path(str(ROOT / "tools/patch-wine-ntdll-rtcs-area.py"))
        orig = orig.replace(guard["OLD"], guard["NEW"])
    obs = check(tmp, orig, True)
    check_fields(tmp, orig, version)
    assert f"[rtcs-observe] v={version} " in obs
    dispatcher = "void __attribute__((naked)) KiUserExceptionDispatcher("
    assert orig[orig.index(dispatcher):] == obs[obs.index(dispatcher):]
    assert re.findall(r"^.*if \(pResetToConsistentState\).*$", obs, re.M) == [
        line for line in orig.splitlines() if "if (pResetToConsistentState)" in line]
    assert "area ? area->InSyscallCallback : 0" in obs
    assert "slot=%p thunk=%p" in obs and "[veh] calling handler " in (src / "dlls/ntdll/exception.c").read_text()
    exe = tmp / "xstate"
    subprocess.run(["cc", "-O2", "-fshort-wchar", "-D__WINESRC__", "-DVERSION=" + str(version),
                    "-I" + str(src), "-I" + str(src / "include"),
                    ROOT / "tests/host/rtcs-xstate.c", "-o", exe], check=True)
    subprocess.run([exe], check=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--wine12", type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        orig = (FEX / M["FEX"]).read_text()
        obs = check(tmp, orig)
        assert obs.count("NtContinueNative(NativeContext, false);") == 2
        # Remove instrumentation only. All conditions, return statements,
        # callback guards and CPU flag stores must be byte-identical.
        restored = obs.replace(M["TSD"] + M["HELPER"], "")
        restored = restored.replace(", const char*& BcdCause)", ")").replace(", BcdCause);", ");")
        restored = re.sub(r'^ +(?:(?:const char\* )?BcdCause = |BcdTraceNative\().*;\n', '', restored, flags=re.M)
        assert restored == orig
        (tmp / "observer.cpp").write_text(STUB.replace("@HELPER@", M["HELPER"]))
        subprocess.run(["c++", "-std=c++20", "-O1", "-I" + str(FEX / "External/fmt/include"),
                        tmp / "observer.cpp", "-o", tmp / "observer"], check=True)
        subprocess.run([tmp / "observer"], check=True)
        check_wine(tmp, ROOT / "wine", 12)
        if args.wine12:
            check_wine(tmp, args.wine12, 12)
    print("PASS: build modes, reset flow, diagnostic reentry, error and flag preservation")


if __name__ == "__main__":
    main()
