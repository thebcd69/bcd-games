#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Replay both possible compile starts inside the iOS generation sweep.

Use FEX_SRC for a candidate checkout. --legacy-control is only for the
original 2607 reference. Run one thread, with the cache lock boundary serving
as a deterministic point for the interrupted compiler to resume.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

args = argparse.ArgumentParser(description=__doc__)
args.add_argument("--legacy-control", action="store_true")
legacy = args.parse_args().legacy_control
root = Path(__file__).resolve().parents[2]
tree = Path(os.environ.get("FEX_SRC", root / "FEX")).resolve(strict=True)
core = tree / "FEXCore/Source/Interface/Core"
header = (core / "CPUBackend.h").read_text()
backend = (core / "CPUBackend.cpp").read_text()
entry = (core / "Core.cpp").read_text()
start = backend.index("  int CPUBackend::IosRemoteMigrateStale(")
remote = backend[start:backend.index("\n  }", start) + 4]
if legacy:
    rev = subprocess.check_output(["git", "-C", tree, "rev-parse", "HEAD"], text=True).strip()
    assert rev == "f6e2fa61dee240d531a40971ab7f3fe9a17cbc0a"
    assert "IosCompileDepth" not in backend and "IosCompileScope" not in entry
    scope = "struct IosCompileScope { explicit IosCompileScope(CPUBackend&) {} };"
    methods = ""
else:
    scope = header[header.index("    class IosCompileScope {"):header.index("    int IosRemoteMigrateStale(")]
    assert "std::atomic<uint32_t> IosCompileDepth {};" in header
    methods = backend[backend.index("  CPUBackend::IosCompileScope::IosCompileScope("):start]
    assert "IosCompileDepth.fetch_sub(1, std::memory_order_release)" in methods
    assert methods.index("IosMigrateLockGuard") < methods.index("IosCompileDepth.fetch_add(")
    assert remote.count("IosCompileDepth.load(std::memory_order_acquire)") == 2
    for name, first_use in (("CompileBlock", "FEXCORE_PROFILE_ACCUMULATION("),
                            ("CompileSingleStep", "SyscallHandler->PreCompile(")):
        a = entry.index("uintptr_t ContextImpl::" + name + "(")
        body = entry[a:entry.index("\n}", a)]
        marker = "#ifdef FEX_IOS_HOST\n  FEXCore::CPU::CPUBackend::IosCompileScope CompileScope {*Thread->CPUBackend};\n#endif"
        assert body.index(marker) < body.index(first_use), name
    assert "case -2: Raced++" in backend

# Compile the real scope and migration code. Model the lock ownership, map
# changes and call/return cache explicitly, without any CPU scheduling race.
source = r"""
#include <atomic>
#include <cassert>
#include <functional>
#include <memory>
#include <optional>
#include <utility>
#include <vector>
namespace fextl { using std::shared_ptr; }
static int maps, resets, attempts;
static std::function<void()> before_write;
static std::atomic<uint64_t> owner;
struct IosMigrateLockGuard {
  explicit IosMigrateLockGuard(std::atomic<uint64_t>& lock) {
    assert(&lock == &owner && !owner.exchange(1));
  }
  ~IosMigrateLockGuard() { assert(owner.exchange(0) == 1); }
};
struct CodeBuffer;
struct Cache {
  int AcquireWriteLock() {
    assert(!owner.load());
    ++attempts;
    if (before_write) before_write();
    return 42;
  }
  void ChangeGuestToHostMapping(CodeBuffer&, Cache&, int token) {
    assert(token == 42 && owner.load());
    ++maps;
  }
};
struct CodeBuffer {
  std::shared_ptr<Cache> LookupCache = std::make_shared<Cache>();
};
struct Frame { unsigned SignalHandlerRefCounter = 0; };
struct State { Frame* CurrentFrame; Cache* LookupCache; };
namespace FEXCore::Core {
  void ResetCallRetStack(State*, const char*) { assert(owner.load()); ++resets; }
}
struct CPUBackend {
  std::atomic<uint64_t>& IosMigrateLock = owner;
  std::atomic<uint32_t> IosCompileDepth {};
  std::shared_ptr<CodeBuffer> CurrentCodeBuffer;
  std::vector<int> SignalHandlerCodeBuffers {1};
  State* ThreadState {};
  int IosRemoteMigrateStale(const std::shared_ptr<CodeBuffer>&);
""" + scope + "\n};\n" + methods + remote + r"""

static int replay(bool during_lock) {
  maps = resets = attempts = 0;
  Frame frame;
  Cache cache;
  State state {&frame, &cache};
  CPUBackend backend;
  backend.ThreadState = &state;
  auto prev = std::make_shared<CodeBuffer>();
  auto next = std::make_shared<CodeBuffer>();
  backend.CurrentCodeBuffer = prev;
  auto sweep = [&] { return backend.IosRemoteMigrateStale(next); };
  using Scope = CPUBackend::IosCompileScope;
  std::optional<Scope> active;
  if (during_lock) {
    before_write = [&] { active.emplace(backend); };
  } else {
    active.emplace(backend);
    { Scope nested(backend); }
  }
  int ret = sweep();
  before_write = {};
  assert(active && !owner.load());
#ifdef LEGACY_CONTROL
  // Reproduce the actual old behavior while the compiler still owns prev.
  assert(ret == 1 && maps == 1 && resets == 1 && backend.CurrentCodeBuffer == next);
#else
  if (ret != -2 || maps || resets || backend.CurrentCodeBuffer != prev ||
      backend.SignalHandlerCodeBuffers.empty() || attempts != int(during_lock)) return 10 + during_lock;
  active.reset();
  assert(backend.IosCompileDepth == 0);
  frame.SignalHandlerRefCounter = 1;
  assert(sweep() == -1 && !maps && !resets && backend.CurrentCodeBuffer == prev);
  frame.SignalHandlerRefCounter = 0;
  assert(sweep() == 1 && maps == 1 && resets == 1 && backend.CurrentCodeBuffer == next);
  assert(backend.SignalHandlerCodeBuffers.empty());
  assert(sweep() == 0 && maps == 1 && resets == 1 && !owner.load());
#endif
  return 0;
}
int main() {
  if (int rc = replay(false)) return rc;
  return replay(true);
}
"""
with tempfile.TemporaryDirectory(prefix="bcd-fex-compile-") as work:
    cpp, binary = Path(work) / "scope.cpp", Path(work) / "scope"
    cpp.write_text(source)
    command = [os.environ.get("CXX", "clang++"), "-std=c++20", "-O1",
               "-fsanitize=address,undefined", "-fno-sanitize-recover=all", cpp, "-o", binary]
    if legacy:
        command.insert(1, "-DLEGACY_CONTROL=1")
    subprocess.run(command, check=True)
    subprocess.run([binary], check=True)
print("CONTROL: 2607 migrated during both simulated compiles" if legacy else
      "PASS: both compile windows, nested release, pinned frame, retry and single migration")
