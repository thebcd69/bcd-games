#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Run the FEX split-register cache and reconstruction logic against an
instrumented store sink. This tests IR emission, not Wine or a device JIT.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import fex_chain

root = Path(__file__).resolve().parents[2]
src = Path(os.environ.get("FEX_SRC") or root / "FEX")
name = "patch-fex-ios-avx-high.py"
script = root / "tools" / name
header = "FEXCore/Source/Interface/Core/OpcodeDispatcher.h"
core = "FEXCore/Source/Interface/Core/Core.cpp"
module = "Source/Windows/ARM64EC/Module.cpp"
build = (root / "tools/build-xtajit64.sh").read_text()
assert build.count(f'python3 "$R/tools/{name}" "$R/FEX"\n') == 1
assert name not in (root / "tools/build-xtajit-wow64.sh").read_text()
assert "run: python3 tests/host/check-fex-avx-high.py" in (root / ".github/workflows/build-ipa.yml").read_text()
cleanup = next(line for line in build.splitlines() if line.startswith("git -C FEX checkout -- "))
assert all(path in cleanup.split() for path in (header, core, module))
assert build.index(name) < build.rindex("\nbuild\n") < build.index(cleanup)
assert build.index(cleanup) < build.index("xtajit64.dll AVXHigh mismatch") < build.index('cp "$B/Bin/libarm64ecfex.dll" "$SHIP"')


def between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


# Compile the original and patched methods from this checkout. Intercept the
# IR output rather than recreating FEX's write loop or its register masks.
HARNESS = r"""
#include <FEXCore/Core/CoreState.h>
#include <Interface/Core/X86Tables/X86Tables.h>
#include <bit>
#include <cassert>
#include <algorithm>
#include <cstdio>
#undef LOGMAN_THROW_A_FMT
#define LOGMAN_THROW_A_FMT(expr, ...) assert(expr)
#ifndef ARRAY_OFFSETOF
#define ARRAY_OFFSETOF(type, field, index) (offsetof(type, field) + sizeof(type::field[0]) * (index))
#endif
namespace FEXCore::Core {
struct InternalThreadState { CpuStateFrame *CurrentFrame; };
}
namespace FEXCore::IR {
using Word = __uint128_t;
enum class RegClass { GPRFixed, FPRFixed, GPR, FPR };
enum class OpSize { i8Bit=1, i16Bit=2, i32Bit=4, i64Bit=8, i128Bit=16 };
unsigned OpSizeToSize(OpSize s) { return static_cast<unsigned>(s); }
struct PhysicalRegister {
  int Raw;
  PhysicalRegister(RegClass, int n) : Raw(n) {}
};
struct Node { Word data; int Reg; };
using Ref = Node*;
struct Fixture {
  struct { bool Is64BitMode = true; } Config;
  struct { bool SupportsAVX = true, SupportsSVE256 = false; } HostFeatures;
  Core::CpuStateFrame frame {};
  Fixture *OpDispatcher = this;
  enum { CFInvertedABI = 0 };
  int stores=0, pairs=0, flags=0, carry=0, guest=-1;
  unsigned touched=0;
  void _GuestOpcode(uint64_t) { guest = stores + pairs; }
  void CalculateDeferredFlags() { ++flags; }
  void RectifyCarryInvert(int) { ++carry; }
  OpSize GetGPROpSize() const { return OpSize::i64Bit; }
  OpSize GetGuestVectorLength() const { return OpSize::i128Bit; }
  void _StorePF(Ref, OpSize) { assert(false); }
  void _StoreAF(Ref, OpSize) { assert(false); }
  void _StoreContextGPR(OpSize, Ref, unsigned) { assert(false); }
  Ref _StoreRegister(Ref v, OpSize) { return v; }
  Ref Constant(unsigned) { assert(false); return nullptr; }
  void store(OpSize size, RegClass cls, Ref value, unsigned offset) {
    assert(size == OpSize::i128Bit && cls == RegClass::FPR);
    unsigned index = (offset - offsetof(Core::CPUState, avx_high)) / sizeof(Word);
    assert(index < 16 && !(offset % 16) && !(touched & (1u << index)));
    touched |= 1u << index;
    memcpy(frame.State.avx_high[index], &value->data, sizeof(Word));
  }
  void StoreContextHelper(OpSize s, RegClass c, Ref v, unsigned o) { ++stores; store(s,c,v,o); }
  void _StoreContextPair(OpSize s, RegClass c, Ref a, Ref b, unsigned o) {
    ++pairs; store(s,c,a,o); store(s,c,b,o + sizeof(Word));
  }
  @CACHE@
  @SIDE@
  @FLUSH@
public:
  void boundary(X86Tables::DecodedInst* DecodedInfo, bool ExtendedDebugInfo=false) {
    const auto TableInfo = DecodedInfo->TableInfo;
    auto Thread = this;
    uint64_t InstAddress = 12, GuestRIP = 4;
    @BOUNDARY@
  }
  @RECONSTRUCT@
};
void test() {
  using Type = X86Tables::DecodedOperand::OpType;
  X86Tables::DecodedInst mem {};
  mem.Src[0].Type = Type::GPRDirect;
  constexpr uint64_t Other = (1ULL << Fixture::MM0Index) | (1ULL << Fixture::DFIndex);
  constexpr Word Sentinel = ~Word{0};
  unsigned long long singles=0, pairs=0;
  for (uint64_t mask=0; mask < 65536; ++mask) {
    Fixture f;
    auto& cache = f.RegCache;
    Node nodes[16] {};
    cache.Written = (mask << 48) | Other;
    cache.Cached = (0xffffULL << 48) | Other;
    cache.Partial = 1ULL << Fixture::MM0Index;
    const auto old = cache;
    for (int i=0; i<16; ++i) {
      nodes[i].data = i == 0 ? 0 : (Word(i + 1) << 80) | (mask + i);
      cache.Value[48+i] = &nodes[i];
      memcpy(f.frame.State.avx_high[i], &Sentinel, sizeof(Word));
      memcpy(f.frame.State.xmm.sse.data[i], &nodes[i].data, sizeof(Word));
    }
    f.boundary(&mem);
    assert(f.guest == f.stores + f.pairs && f.flags == 1 && f.carry == 0);
    assert(cache.Partial == old.Partial && cache.Cached == old.Cached);
    assert(cache.Written == (FIX ? Other : old.Written));
    assert(f.touched == (FIX ? mask : 0));
    assert(f.stores + f.pairs * 2 == (FIX ? std::popcount(mask) : 0));
    if (FIX && mask == 65535) assert(f.pairs == 8 && f.stores == 0);
    Core::InternalThreadState thread{&f.frame};
    Word low[16], high[16];
    f.ReconstructXMMRegisters(&thread, low, high);
    for (int i=0; i<16; ++i) {
      assert(cache.Value[48+i] == &nodes[i]);
      assert(low[i] == nodes[i].data);
      assert(high[i] == ((FIX && (mask & (1u << i))) ? nodes[i].data : Sentinel));
    }
    int issued = f.guest;
    f.boundary(&mem);
    assert(f.guest == issued);
    singles += f.stores;
    pairs += f.pairs;
    // A subsequent full flush commits pending highs exactly once even in the control.
    cache.Written &= ~Other;
    f.FlushRegisterCache();
    assert(f.touched == mask && !cache.Written && !cache.Cached && !cache.Partial);
    assert(f.carry == 1);
  }
  for (int mode=0; mode<8; ++mode) {
    Fixture f;
    Node n{7,0};
    f.RegCache.Value[63] = &n;
    f.RegCache.Written = f.RegCache.Cached = 1ULL << 63;
    f.HostFeatures.SupportsAVX = !(mode & 1);
    f.HostFeatures.SupportsSVE256 = mode & 2;
    X86Tables::DecodedInst op {};
    op.Dest.Type = Type::GPR;
    f.boundary(&op, mode & 4);
    assert(f.guest == ((mode & 4) ? int(FIX && mode==4) : -1));
    assert(f.touched == ((FIX && mode==4) ? 0x8000u : 0u));
  }
  for (auto type : {Type::GPRDirect, Type::GPRIndirect, Type::RIPRelative, Type::SIB}) {
    for (int i=0; i<4; ++i) {
      X86Tables::DecodedInst op {};
      (i == 3 ? op.Dest : op.Src[i]).Type = type;
      assert(Fixture::CanHaveSideEffects(nullptr, &op));
    }
  }
  printf("AVXHigh fix=%d masks=65536 single=%llu pair=%llu\n", FIX, singles, pairs);
}
}
int main() { FEXCore::IR::test(); }
"""


def exercise(tmp, data, fix):
    h, c = data[header], data[core]
    text = HARNESS.replace("@CACHE@", between(h, "  static const int GPR0Index", "  void InvalidateReg("))
    text = text.replace("@SIDE@", between(h, "  static bool CanHaveSideEffects(", "  template<typename F>"))
    text = text.replace("@FLUSH@", between(h, "  void FlushRegisterCache(", "  IR::OpSize GetGPROpSize()"))
    text = text.replace("@BOUNDARY@", between(c, "        Thread->OpDispatcher->FlushRegisterCache(true);",
                                             "        if (Config.SMCChecks"))
    reconstruct = between(c, "void ContextImpl::ReconstructXMMRegisters(", "void ContextImpl::SetXMMRegistersFromState(")
    text = text.replace("@RECONSTRUCT@", reconstruct.replace("ContextImpl::", ""))
    if "HostFeatures.SupportsAVX()" in c:
        text = text.replace(
            "struct { bool SupportsAVX = true, SupportsSVE256 = false; } HostFeatures;",
            """struct {
    bool AVX = true, SVE256 = false;
    bool SupportsAVX() const { return AVX; }
    bool SupportsSVE256() const { return SVE256; }
  } HostFeatures;""")
        text = text.replace("f.HostFeatures.SupportsAVX =", "f.HostFeatures.AVX =")
        text = text.replace("f.HostFeatures.SupportsSVE256 =", "f.HostFeatures.SVE256 =")
    cpp, exe = tmp / "check.cpp", tmp / "check"
    cpp.write_text(text)
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-O2", "-DFEX_IOS_HOST=1",
                    "-DARCHITECTURE_arm64ec=1", f"-DFIX={int(fix)}", "-I", src / "FEXCore/include",
                    "-I", src / "FEXCore/Source", "-I", src / "FEXHeaderUtils", "-I", src / "External/fmt/include",
                    cpp, "-o", exe], check=True)
    subprocess.run([exe], check=True)


def run(tree, mode, ok=True, *, stream=False):
    env = dict(os.environ, BCD_FEX_READFILE_RWX="1" if stream else "0", BCD_RTCS_TRACE="0")
    if mode is None:
        env.pop("BCD_FEX_AVXHIGH", None)
    else:
        env["BCD_FEX_AVXHIGH"] = mode
    process = subprocess.run([sys.executable, script, tree], env=env, capture_output=True, text=True)
    assert (process.returncode == 0) == ok, (mode, process.stderr)
    return {f: (tree / f).read_text() for f in (header, core, module)}


with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    tree = fex_chain.copy_sources(src, tmp / "FEX")
    failed = fex_chain.failures(fex_chain.run_chain(root, "ec", tree, before=name))
    assert not failed, failed
    orig = {f: (tree / f).read_text() for f in (header, core, module)}
    assert run(tree, None) == run(tree, "0") == orig
    assert run(tree, "yes", False) == orig
    # BCD 2026-12-16. Wine 12 compiles an optional correction, with no
    # instrumented register probe or logging in the distributed DLL.
    ctx = tree / "FEXCore/Source/Interface/Context/Context.h"
    saved = ctx.read_text()
    assert run(tree, "wine12", False) == orig
    live = run(tree, "wine12", stream=True)
    assert run(tree, "wine12", stream=True) == live
    assert run(tree, "1", False) == live and run(tree, "0", False) == live
    assert live[module] == orig[module] and "[avx-high]" not in live[module]
    assert live[core].count("BcdSaveAvxForFaults") == 2 and "bool BcdSaveAvxForFaults {};" in ctx.read_text()
    assert 'Choice[0] == \'1\' && Choice[1] == 0' in live[core]
    assert 'getenv("MADEIRA_WINE12_AVX_STATE")' in live[core]
    for f, text in orig.items():
        (tree / f).write_text(text)
    ctx.write_text(saved)
    a = run(tree, "probe")
    assert run(tree, "probe") == a and run(tree, "1", False) == a
    assert a[header] == orig[header] and a[core] == orig[core] and "mode=probe case=" in a[module]
    exercise(tmp, a, False)
    (tree / module).write_text(orig[module])
    (tree / core).write_text(orig[core].replace("->_GuestOpcode(", "->MovedGuestOpcode("))
    assert run(tree, "1", False)[header] == orig[header] and (tree / module).read_text() == orig[module]
    (tree / core).write_text(orig[core])
    b = run(tree, "1")
    assert run(tree, "1") == b and run(tree, "0", False) == b
    assert b[module] == a[module].replace("mode=probe case=", "mode=1 case=")
    assert live[header] == b[header]
    exercise(tmp, b, True)
    failed = fex_chain.failures(fex_chain.run_chain(root, "ec", tree, after=name))
    assert not failed, failed
    print("PASS: FEX ARM64EC split AVXHigh control, writeback and build order")

# The workflow restores LLVM-MinGW later. When already available, verify the
# exact adjacent x64 instructions and the two distinct restart addresses.
mingw = Path(os.environ.get("MINGW") or root / "toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin")
cc = mingw / "x86_64-w64-mingw32-clang"
if cc.is_file():
    with tempfile.TemporaryDirectory() as td:
        pe = Path(td) / "probe.exe"
        subprocess.run([cc, "-O2", "-Wall", "-Wextra", "-Werror", "-mno-avx",
                        root / "tests/x64/fex-avx-high.c", "-o", pe], check=True)
        image = pe.read_bytes()
        load, fault, resume = bytes.fromhex("c5fe6f01"), bytes.fromhex("c5fe6f02"), bytes.fromhex("c4c17e7f00")
        assert image.count(load + fault + resume) == 1
        assert image.count(load + bytes.fromhex("c5fa6fc0") + fault + resume) == 1
        assert image.count(bytes.fromhex("49ba31304d4d59444342")) == 2
        print("PASS: x64 VEH diagnostic built, fault and resume sequences checked")
        subprocess.run([cc, "-O2", "-Wall", "-Wextra", "-Werror", "-mno-avx",
                        root / "tests/x64/fex-xmm-resume.c", "-o", pe], check=True)
        assert b"[xmm-context]" in pe.read_bytes()
        print("PASS: x64 SSE exception round trip built without AVX")
else:
    print("SKIP: optional x64 VEH cross-compile (LLVM-MinGW unavailable)")
