#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise BCD_FEX_READFILE_RWX against FEX's own IntervalList, SMC range
walk, lock ownership check, ReadFile callback and thread-exit callback.
The OS and code-lock instrumentation are host stand-ins.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import fex_chain

root = Path(__file__).resolve().parents[2]
src = Path(os.environ.get("FEX_SRC") or root / "FEX")
name = "patch-fex-ios-readfile-rwx.py"
build = (root / "tools/build-xtajit64.sh").read_text()
assert build.count(f'python3 "$R/tools/{name}" "$R/FEX"\n') == 1
assert build.index("patch-fex-ios-smc-host-granule.py") < build.index(name) < build.rindex("\nbuild\n")
assert name not in (root / "tools/build-xtajit-wow64.sh").read_text()
assert "run: python3 tests/host/check-fex-readfile-rwx.py" in (root / ".github/workflows/build-ipa.yml").read_text()
files = ["Source/Windows/Common/InvalidationTracker.h", "Source/Windows/Common/InvalidationTracker.cpp",
         "Source/Windows/ARM64EC/Module.cpp"]
cleanup = next(line for line in build.splitlines() if line.startswith("git -C FEX checkout -- "))
assert all(path in cleanup.split() for path in files)


def between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def function(text, start):
    i = text.index(start)
    return text[i:text.index("\n}", i) + 2]


def overlay(tree, mode, ok=True):
    env = dict(os.environ)
    if mode is None:
        env.pop("BCD_FEX_READFILE_RWX", None)
    else:
        env["BCD_FEX_READFILE_RWX"] = mode
    result = subprocess.run([sys.executable, root / "tools" / name, tree], env=env, capture_output=True, text=True)
    assert (result.returncode == 0) == ok, (mode, result.stderr)
    return [(tree / path).read_text() for path in files]


TEST = r"""
#include <FEXCore/Utils/TypeDefines.h>
#include <FEXCore/Utils/IntervalList.h>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <shared_mutex>
#include <thread>
#include <random>
using BOOL = int;
using NTSTATUS = int;
using HANDLE = void*;
using ULONG = unsigned;
using SIZE_T = size_t;
struct TEB {
  char pad[0x16f0]{};
  uint32_t depth=0, reserved=0;
  uint64_t stamp=0;
  bool read=false;
  char pad2[3]{};
  uint32_t nested=0;
  uint64_t beacon=0xaabbccddeeff0011ULL;
} teb, foreign;
static_assert(offsetof(TEB,read)==0x1700 && offsetof(TEB,nested)==0x1704 && offsetof(TEB,beacon)==0x1708);
TEB *current=&teb;
TEB* IOSLoadTEB() { return current; }
struct ThreadData { bool InLockedRWXRead=false; } data;
ThreadData* GetFrontendThreadData(ThreadData* t) { return t; }
bool area=true, state=true;
bool HasCPUArea() { assert(current); return area; }
struct Area { ThreadData* ThreadState(){ assert(area); return state?&data:nullptr; } };
Area GetCPUArea(){ return {}; }

struct CodeMutex {
  std::shared_mutex m;
  int writes=0, reads=0;
  bool exclusive=false, reject=false, mustShare=false;
  void (*change)()=nullptr;
  void lock();
  void unlock();
  bool try_lock_shared();
  void unlock_shared();
  uint64_t IosStampAddress(){ return 0x1530; }
} code;
struct {
  int depth=0, taken=0;
  void lock(){ ++taken; assert(!depth && !code.exclusive && !code.reads); ++depth; }
  void unlock(){ assert(depth==1 && !code.exclusive && !code.reads); --depth; }
} ThreadCreationMutex;
void CodeMutex::lock() {
  assert(!mustShare && !exclusive && !reads && ThreadCreationMutex.depth==1);
  m.lock(); exclusive=true; ++writes;
}
void CodeMutex::unlock() {
  assert(exclusive && ThreadCreationMutex.depth==1);
  exclusive=false; m.unlock();
}
bool CodeMutex::try_lock_shared() {
  assert(!exclusive && !reads && ThreadCreationMutex.depth==1);
  if (reject || !m.try_lock_shared()) return false;
  ++reads;
  return true;
}
void CodeMutex::unlock_shared() {
  assert(reads==1 && ThreadCreationMutex.depth==1);
  --reads; m.unlock_shared();
  if (change) { auto f=change; change=nullptr; f(); }
}
struct Context { CodeMutex& GetCodeInvalidationMutex(){return code;} } context;
Context* CTX=&context;
uint64_t granule=4096;
uint64_t SMCGranuleMask(){ return ~(granule-1); }
int invalidated=0;
void* NtCurrentProcess(){return nullptr;}
void NtProtectVirtualMemory(void*,void**,SIZE_T*,ULONG,ULONG*) { assert(code.exclusive); }
struct InvalidationTracker {
  @OWNED@
  @HISTORY@
  bool SMCDetectionDisabled=false;
  Context& CTX=context;
  std::atomic<unsigned> HotPagesUsed{0};
  bool IsHotSMCPage(uint64_t) { assert(false); return false; }
  ULONG GetTrapProt(uint64_t) { return 1; }
  ULONG GetUntrapProt(uint64_t) { return 2; }
  void InvalidateIntervalInternalLocked(uint64_t,uint64_t) { assert(code.exclusive); ++invalidated; }
  @MAY@
  bool HasRWXOverlap(uint64_t, uint64_t);
  bool BeginUntrackedWriteLocked(uint64_t, uint64_t);
  bool ProtectRWXIntervalsInternal(uint64_t, uint64_t, bool);
};
uint64_t InvalidationTracker::OwnedSharedMutex::Self() {
  static thread_local int token;
  return reinterpret_cast<uintptr_t>(&token);
}
@PROBE@
@BEGIN@
@PROTECT@
using Tracker=InvalidationTracker;
Tracker t;
Tracker* InvalidationTracker=&t;
@SLOT@
@CALLBACK@
@EXIT@
void before(uint64_t a, uint64_t s=1) {
  BTCpu64NotifyReadFile(nullptr,reinterpret_cast<void*>(a),s,false,0);
}
void after(int status=0) {
  BTCpu64NotifyReadFile(nullptr,nullptr,0,true,status);
}
void clean() {
  assert(!teb.read && !teb.nested && !code.exclusive && !code.reads && !ThreadCreationMutex.depth);
  assert(teb.beacon==0xaabbccddeeff0011ULL && !teb.depth && !teb.stamp);
}
bool probe(uint64_t address,uint64_t size) {
  ThreadCreationMutex.lock();
  bool result=t.HasRWXOverlap(address,size);
  ThreadCreationMutex.unlock();
  return result;
}
int main() {
  auto& ranges=t.RWXIntervals;
  ranges.Insert({0x11000,0x12000});
  assert(!probe(0x12000,1) && !probe(0x10000,4096));
  assert(probe(0x10000,4097) && probe(0x11fff,1));
  granule=16384;
  assert(probe(0x10000,1) && probe(0x13fff,1) && !probe(0x14000,1));
  assert(probe(0,1) && probe(0x12555,0));
  assert(probe(UINT64_MAX-8,16) && probe(UINT64_MAX-8,1));
  {
    std::unique_lock held(t.IntervalsLock);
    assert(probe(0x40000,1));
  }
  t.SMCDetectionDisabled=true;
  assert(!probe(0x11000,1));
  t.SMCDetectionDisabled=false;
  std::mt19937_64 random(2607);
  for (int pass=0; pass<2; ++pass) {
    granule=pass?16384:4096;
    for (unsigned i=0; i<50000; ++i) {
      uint64_t page=(random()%512+1)*4096;
      if (random()%2) ranges.Insert({page,page+4096}); else ranges.Remove({page,page+4096});
      auto address=random()%(600*4096)+1, size=random()%65536+1;
      bool possible=probe(address,size);
      ThreadCreationMutex.lock();
      code.lock();
      bool actual=t.BeginUntrackedWriteLocked(address,size);
      code.unlock();
      ThreadCreationMutex.unlock();
      assert(possible==actual);
      assert(!actual || t.MayContainCode(address, size));
    }
  }
  ranges.Clear();
  ranges.Insert({0x11000,0x12000});
  invalidated=code.writes=0;
  for (auto status : {0,0x103,-1}) {
    before(0x13fff);
    assert(code.exclusive && data.InLockedRWXRead && teb.read && !teb.nested);
    before(0x40000);
    before(0x11000);
    assert(teb.nested==2 && code.exclusive);
    after(status); after(status);
    assert(teb.read && !teb.nested && data.InLockedRWXRead && code.exclusive);
    after(status);
    clean();
    assert(!data.InLockedRWXRead);
  }
  assert(invalidated==6 && code.writes==3);
  // Nested callbacks with missing thread data or tracker cannot release the outer pair.
  before(0x11000);
  area=false; InvalidationTracker=nullptr;
  before(0x40000); after(-1); assert(code.exclusive && teb.read);
  after(-1); clean();
  before(0x11000); after(); clean();
  area=true; state=false; InvalidationTracker=&t;
  before(0x11000); after(); clean();
  state=true;
  before(0x11000); before(0x40000);
  current=&foreign; area=false;
  uint32_t flags=0;
  assert(BTCpu64IosReleaseThreadHolds(&teb,nullptr,nullptr,&flags)==2 && flags==1);
  assert(!foreign.read && !foreign.nested);
  current=&teb; area=true; clean();
  // Lost try-lock and a positive probe followed by removal both use the locked recheck.
  int writes=code.writes;
  code.reject=true; before(0x40000); after(); code.reject=false;
  assert(code.writes==writes+1); clean();
  code.change=[] { std::unique_lock lock(t.IntervalsLock); t.RWXIntervals.Clear(); };
  before(0x11000); assert(!teb.read && code.writes==writes+2); after(); clean();
  // A compiler holds a real shared code lock concurrently. Data reads may coexist.
  std::atomic<int> phase{0};
  std::thread compiler([&]{
    std::shared_lock held(code.m);
    phase.store(1);
    while (phase.load()==1) std::this_thread::yield();
  });
  while (!phase.load()) std::this_thread::yield();
  writes=code.writes; code.mustShare=true;
  for (int i=0;i<10000;++i) {before(0x40000,65536); after(i%2 ? -1 : 0x103); clean();}
  code.mustShare=false;
  phase.store(2); compiler.join();
  assert(code.writes==writes);
  // Negative ranges take no locks, including while the JIT writer is busy.
  const auto taken = ThreadCreationMutex.taken;
  assert(t.MayContainCode(0,1) && t.MayContainCode(1,0) && t.MayContainCode(UINT64_MAX-4, 12));
  assert(t.MayContainCode(1,UINT64_MAX) && t.MayContainCode(1,17U<<20));
  code.reject = true;
  for(int i=0; i<10000; ++i) { before(0x803ffff0ULL, 65536); after(); clean(); }
  code.reject = false;
  assert(ThreadCreationMutex.taken == taken);
  assert(!t.MayContainCode(0x803ffff0ULL,65536));
  ranges.Insert({0x803fffffULL,0x80400001ULL});
  assert(t.MayContainCode(0x803f0000ULL,1) && t.MayContainCode(0x8040ffffULL,1));
  assert(!t.MayContainCode(0x803e0000ULL,65536) && !t.MayContainCode(0x80410000ULL,1));
  ranges.Clear();
  assert(t.MayContainCode(0x803ffff0ULL,65536) && t.MayContainCode(0x10803ffff0ULL,65536));
  // Concurrent insertions never erase a previously published bit.
  std::atomic<unsigned> published{0};
  std::thread inserter([&]{
    for (unsigned i=0; i<8192; ++i) {
      uint64_t at = 0xc0000000ULL + (uint64_t(i)<<16);
      ranges.Insert({at,at+4096});
      published.store(i+1);
    }
  });
  for (unsigned i=0; i<8192; ++i) {
    while(published.load()<=i) std::this_thread::yield();
    assert(t.MayContainCode(0xc0000000ULL + (uint64_t(i)<<16),1));
  }
  inserter.join();
  ranges.Clear();
  // Exercise isolated bits across the 64-bit address space, including
  // collisions and 4 MiB word boundaries. No false negative is acceptable.
  for (unsigned i=0; i<50000; ++i) {
    const uint64_t at = (random() & 0x0000ffffffffffffULL) + 0x10000;
    const uint64_t size = random() % (16U << 20) + 1;
    const uint64_t hit = at + random() % size;
    ranges.Insert({hit, hit+1});
    assert(t.MayContainCode(at, size) && t.MayContainCode(hit, 1));
    assert(t.MayContainCode(hit ^ (1ULL<<36), 1));
    assert(t.MayContainCode(hit & ~16383ULL, 1));
    ranges.Clear();
    assert(t.MayContainCode(at, size));
  }
  ranges.Insert({1, (1ULL << 36) + 1});
  assert(t.MayContainCode(0x2000011ULL, 10));
  ranges.Clear();
  // A shared interval probe must not wait on a concurrent interval writer.
  phase.store(0);
  std::thread writer([&]{
    std::unique_lock held(t.IntervalsLock);
    phase.store(1);
    while (phase.load()==1) std::this_thread::yield();
  });
  while (!phase.load()) std::this_thread::yield();
  assert(probe(0x40000,1)); clean();
  phase.store(2); writer.join();
  puts("PASS: 100000 SMC and 50000 sparse spans, 8192 concurrent insertions, paired callbacks and 10000 lock-free data reads");
}
"""


with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    tree = fex_chain.copy_sources(src, tmp / "FEX")
    failed = fex_chain.failures(fex_chain.run_chain(root, "ec", tree, before=name))
    assert not failed, failed
    original = [(tree / f).read_text() for f in files]
    assert overlay(tree, None) == overlay(tree, "0") == original
    assert overlay(tree, "yes", False) == original
    (tree / files[1]).write_text(original[1].replace("  Size = End - Address;", "  Size = 0;"))
    assert overlay(tree, "1", False)[0] == original[0]
    assert (tree / files[2]).read_text() == original[2]
    (tree / files[1]).write_text(original[1])
    changed = overlay(tree, "1")
    assert overlay(tree, "1") == overlay(tree, "0", False) == changed
    failed = fex_chain.failures(fex_chain.run_chain(root, "ec", tree, after=name))
    assert not failed, failed
    header, tracker, module = [(tree / f).read_text() for f in files]
    assert "[readfile-rwx] ARM64EC range history v2" in module
    code = TEST.replace("@OWNED@", between(header, "  class OwnedSharedMutex", "  FEXCore::Context::Context& CTX;"))
    for key in ("HasRWXOverlap", "BeginUntrackedWriteLocked", "ProtectRWXIntervalsInternal"):
        token = {"HasRWXOverlap": "PROBE", "BeginUntrackedWriteLocked": "BEGIN", "ProtectRWXIntervalsInternal": "PROTECT"}[key]
        code = code.replace(f"@{token}@", function(tracker, f"bool InvalidationTracker::{key}("))
    code = code.replace("@HISTORY@", between(header, "  class RecordedRWX final", "  } RWXIntervals;") + "  } RWXIntervals;")
    code = code.replace("@MAY@", between(header, "  bool MayContainCode(uint64_t Address, uint64_t Size) const {", "  bool HasRWXOverlap"))
    code = code.replace("@SLOT@", between(module, "static bool* IosInLockedRWXReadSlot(", "void BTCpu64NotifyReadFile("))
    code = code.replace("@CALLBACK@", function(module, "void BTCpu64NotifyReadFile("))
    code = code.replace("@EXIT@", function(module, 'extern "C" uint32_t BTCpu64IosReleaseThreadHolds('))
    vector = tmp / "FEXCore/fextl/vector.h"
    vector.parent.mkdir(parents=True)
    vector.write_text("#pragma once\n#include <vector>\nnamespace fextl { using std::vector; }\n")
    cpp = tmp / "check.cpp"
    cpp.write_text(code)
    exe = tmp / "check"
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-O2", "-pthread", "-I", tmp,
                    "-I", src / "FEXCore/include", cpp, "-o", exe], check=True)
    subprocess.run([exe], check=True, timeout=60)
