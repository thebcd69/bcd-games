#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Exercise the real patched FEX lookup-cache constructor under failed allocations."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

repo = Path(__file__).resolve().parents[2]
script = repo / 'tools/patch-fex-ios-lookup-cache-nomem.py'
spec = importlib.util.spec_from_file_location('lookup_cache_patch', script)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)

build = (repo / 'tools/build-xtajit64.sh').read_text()
assert script.name in build and patch.LOOKUP in build.split('\nbuild\ngit -C FEX checkout --')[-1]
assert 'patch-fex-ios-lookup-cache-nomem.py' not in (repo / 'tools/build-xtajit-wow64.sh').read_text()
fex = next((p for p in (Path(os.environ.get('FEX_SRC', repo / 'FEX')), Path.home() / 'madeira-bcd/FEX')
            if (p / patch.LOOKUP).is_file()), None)
if fex is None:
    print('skip: FEX sources unavailable')
    raise SystemExit(0)

with tempfile.TemporaryDirectory(prefix='fex-lookup-cache-') as tmp:
    root = Path(tmp)
    for name in patch.EDITS:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fex / name, root / name)
    assert patch.patch(root) and not patch.patch(root)
    lookup = (root / patch.LOOKUP).read_text()
    core = (root / patch.CORE).read_text()
    assert core.index('if (!Thread->LookupCache->GetL1Pointer())') < core.index('"[TI-IC] decoder"')
    assert 'delete Thread;\n    return nullptr; // the ARM64EC caller unwinds with STATUS_NO_MEMORY' in core
    arm64ec = (fex / 'Source/Windows/ARM64EC/Module.cpp').read_text()
    create_call = "CreateThread()" if "auto* Thread = CTX->CreateThread();" in arm64ec else "CreateThread(0, 0)"
    caller = arm64ec[arm64ec.index('auto* Thread = CTX->' + create_call + ';'):].split('// Default segment setup.')[0]
    assert 'if (!Thread)' in caller and 'return STATUS_NO_MEMORY;' in caller
    assert 'CPUArea.StateFrame() = nullptr;' in caller and 'FEX::Windows::DeinitCRTThread();' in caller

    start = lookup.index('static std::atomic<uint64_t> LookupCacheLive')
    after_destructor = lookup.index('\n}', lookup.index('LookupCache::~LookupCache()')) + 3
    h = root / 'lookup.cpp'
    h.write_text(r'''
#include <atomic>
#include <cassert>
#include <cstddef>
#include <cstdint>
struct LogMan { struct Msg { template<class... Args> static void EFmt(Args...) {} }; };
static uintptr_t result;
static int named, freed, scrubbed, marked, unmarked;
static bool l2;
static bool DisableL2Cache() { return !l2; }
static bool DynamicL1Cache() { return false; }
namespace FEXCore {
namespace Utils { const size_t FEX_PAGE_SIZE = 4096; }
namespace Allocator {
  enum class THPControl { Disable };
  void* VirtualAlloc(size_t, bool, bool commit) { assert(commit); return reinterpret_cast<void*>(result); }
  void VirtualTHPControl(const void* p, size_t, THPControl) { assert(p); }
  void VirtualName(const char*, const void* p, size_t) { assert(p); ++named; }
  void VirtualFree(const void* p, size_t) { assert(p); ++freed; }
  size_t ZeroScrub(const void* p, size_t) { assert(p); ++scrubbed; return 0; }
}
namespace Context {
struct MockSyscalls {
  void MarkOvercommitRange(uintptr_t p, size_t) { assert(p); ++marked; }
  void UnmarkOvercommitRange(uintptr_t p, size_t) { assert(p); ++unmarked; }
};
struct ContextImpl {
  struct { size_t VirtualMemSize = 0x10000000; } Config;
  MockSyscalls* SyscallHandler;
};
}
class LookupCache {
  Context::ContextImpl* ctx;
  static constexpr size_t MAX_L1_SIZE = 0x200000, CODE_SIZE = 0x2000000;
  static constexpr size_t MIN_L1_ENTRIES = 1024, MAX_L1_ENTRIES = 131072;
  size_t AllocationSize, TotalCacheSize, VirtualMemSize, L1PointerMask;
  uintptr_t AllocationBase, PagePointer, PageMemory, L1Pointer;
  bool L2Enabled;
public:
  explicit LookupCache(Context::ContextImpl*);
  ~LookupCache();
  uintptr_t GetL1Pointer() const { return L1Pointer; }
};
}
using FEXCore::LookupCache;
''' + lookup[start:after_destructor] + r'''
int main() {
  FEXCore::Context::MockSyscalls calls;
  FEXCore::Context::ContextImpl ctx { .SyscallHandler = &calls };
  for (int mode = 0; mode < 2; ++mode) {
    l2 = mode != 0;
    named = freed = scrubbed = marked = unmarked = 0;
    result = 0;
    { LookupCache bad(&ctx); assert(!bad.GetL1Pointer()); }
    result = static_cast<uintptr_t>(-1);
    { LookupCache bad(&ctx); assert(!bad.GetL1Pointer()); }
    assert(!named && !freed && !scrubbed && !marked && !unmarked && LookupCacheLive == 0);
    result = 0x10000000;
    { LookupCache good(&ctx); assert(good.GetL1Pointer() >= result && LookupCacheLive == 1); }
    assert(named == mode+1 && scrubbed == mode+1 && freed == 1 && marked == 1 && unmarked == 1);
    assert(LookupCacheLive == 0 && LookupCacheBytesLive == 0);
  }
}
''')
    exe = root / 'lookup-cache'
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++20', '-DFEX_IOS_HOST=1', '-O2', str(h), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
print('PASS: ARM64EC lookup cache rejects both allocation failures and keeps normal L1 and L2 lifetimes')
