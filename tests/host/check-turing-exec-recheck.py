#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Based on the source check by sky9662 (bcd-games #73), adapted 2026-12-02.
"""Compile the patched executable-range query against a controlled Wine mapping."""

import os
from pathlib import Path
import runpy
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
tracker = "Source/Windows/Common/InvalidationTracker.cpp"
pin = Path(os.environ.get("FEX_ROOT") or root / "FEX")
overlay = root / "tools/patch-fex-ios-exec-recheck.py"
build = (root / "tools/build-xtajit64.sh").read_text()
assert build.count(f'python3 "$R/tools/{overlay.name}" "$R/FEX/{tracker}"') == 1
assert tracker in build.split("\ngit -C FEX checkout --", 1)[1].splitlines()[0].split()

if not (pin / tracker).is_file():
    print("Source wiring PASS. Set FEX_ROOT to run the pinned-source and native tests.")
    raise SystemExit(0)

patch = runpy.run_path(str(overlay))
original = subprocess.check_output(["git", "-C", str(pin), "show", f"HEAD:{tracker}"], text=True)
patched = patch["patched"](original)
assert patched != original and patch["patched"](patched) == patched
try:
    patch["patched"](original.replace(patch["ANCHOR"], ""))
except ValueError:
    pass
else:
    raise AssertionError("missing patch anchor accepted")

start = patched.index("\nFEXCore::HLE::ExecutableRangeInfo InvalidationTracker::QueryExecutableRange(uint64_t Address)",
                      patched.index("return QueryExecutableRangeLocked(Address);", patched.index("PromoteDEPRegionLocked(Address)")))
end = patched.index("\nvoid InvalidationTracker::DetectMonoBackpatcherBlock", start)
query = patched[start:end].replace("#endif\n#endif\n  const auto XResult", "#endif\n  const auto XResult", 1)
fixture = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <limits>
#include <mutex>
#include <shared_mutex>
#include <string_view>
#include <vector>

using LPCVOID = const void*;
enum { MEM_COMMIT = 1, MEM_MAPPED = 2, MEM_IMAGE = 3, PAGE_NOACCESS = 1, PAGE_READWRITE = 4,
       PAGE_EXECUTE_READ = 32, PAGE_EXECUTE_READWRITE = 64, PAGE_GUARD = 256 };
struct MEMORY_BASIC_INFORMATION { LPCVOID BaseAddress; uint64_t RegionSize; unsigned State, Type, Protect; };
static MEMORY_BASIC_INFORMATION Memory;
static unsigned Queries;
static bool QuerySucceeds;
static size_t VirtualQuery(LPCVOID, MEMORY_BASIC_INFORMATION* info, size_t size) {
    ++Queries;
    *info = Memory;
    return QuerySucceeds ? size : 0;
}
static bool ProtHasExec(unsigned prot) { return prot & (PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE); }
static bool ProtIsWritable(unsigned prot) { return prot & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE); }
namespace LogMan::Msg { template<class... Args> void EFmt(Args...) {} }
namespace FEXCore {
namespace HLE { struct ExecutableRangeInfo { uint64_t Base, Size; bool Writable; }; }
namespace Utils { constexpr uint64_t FEX_PAGE_SIZE = 0x1000, FEX_PAGE_MASK = ~(FEX_PAGE_SIZE - 1); }
template<class T> struct IntervalList {
    struct Interval { T Offset, End; };
    struct Result { Interval Interval; bool Enclosed; T Size; };
    std::vector<Interval> Entries;
    Result Query(T address) const {
        for (auto entry : Entries)
            if (address >= entry.Offset && address < entry.End)
                return {entry, true, entry.End - entry.Offset};
        return {};
    }
    void Insert(Interval entry) { Entries.push_back(entry); }
};
}
struct InvalidationTracker {
    std::shared_mutex IntervalsLock;
    FEXCore::IntervalList<uint64_t> XIntervals, RWXIntervals;
    FEXCore::HLE::ExecutableRangeInfo QueryExecutableRange(uint64_t Address);
};
'''
fixture += query + r'''
int main(int argc, char** argv) {
    assert(argc == 2);
    const bool enabled = std::string_view(argv[1]) == "enabled";
    constexpr uint64_t page = 0x22000, addr = page + 0x12f;
    const MEMORY_BASIC_INFORMATION valid {reinterpret_cast<LPCVOID>(0x20000), 0x4000,
                                           MEM_COMMIT, MEM_MAPPED, PAGE_EXECUTE_READWRITE};
    InvalidationTracker tracker;
    Memory = valid;
    QuerySucceeds = true;
    if (!enabled) {
        assert(tracker.QueryExecutableRange(addr).Size == 0 && Queries == 0);
        tracker.XIntervals.Insert({page, page + 0x1000});
        assert(tracker.QueryExecutableRange(addr).Size == 0x1000 && Queries == 0);
        return 0;
    }

    for (const unsigned bad : {0u, unsigned(PAGE_READWRITE), unsigned(PAGE_EXECUTE_READWRITE | PAGE_GUARD),
                               unsigned(PAGE_EXECUTE_READWRITE | PAGE_NOACCESS)}) {
        Memory.Protect = bad;
        assert(tracker.QueryExecutableRange(addr).Size == 0);
    }
    Memory = valid;
    Memory.Type = MEM_IMAGE;
    assert(tracker.QueryExecutableRange(addr).Size == 0);
    Memory = valid;
    Memory.State = 0;
    assert(tracker.QueryExecutableRange(addr).Size == 0);
    Memory = valid;
    Memory.RegionSize = 0x2800;
    assert(tracker.QueryExecutableRange(addr).Size == 0);
    Memory = valid;
    QuerySucceeds = false;
    assert(tracker.QueryExecutableRange(addr).Size == 0);
    QuerySucceeds = true;
    auto range = tracker.QueryExecutableRange(addr);
    assert(range.Base == page && range.Size == 0x1000 && range.Writable);
    assert(tracker.XIntervals.Entries.size() == 1 && tracker.RWXIntervals.Entries.size() == 1);
    const auto before = Queries;
    assert(tracker.QueryExecutableRange(addr).Size == 0x1000 && Queries == before);
    assert(!tracker.XIntervals.Query(page - 1).Enclosed && !tracker.XIntervals.Query(page + 0x1000).Enclosed);

    // The existing unmap/protect path removes both intervals. A later lookup
    // must honor the new protection and must never restore the old range.
    tracker.XIntervals.Entries.clear();
    tracker.RWXIntervals.Entries.clear();
    Memory.Protect = PAGE_READWRITE;
    assert(tracker.QueryExecutableRange(addr).Size == 0);
    Memory.Protect = PAGE_EXECUTE_READ;
    range = tracker.QueryExecutableRange(addr);
    assert(range.Base == page && range.Size == 0x1000 && !range.Writable);
}
'''

with tempfile.TemporaryDirectory(prefix="bcd-turing-query-") as tmp:
    source, binary = Path(tmp) / "query.cpp", Path(tmp) / "query"
    source.write_text(fixture)
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-DFEX_IOS_HOST", str(source), "-o", str(binary)], check=True)
    for value in (None, "0", "10", "1"):
        env = os.environ.copy()
        env.pop("MADEIRA_FEX_EXEC_RECHECK", None)
        if value is not None:
            env["MADEIRA_FEX_EXEC_RECHECK"] = value
        subprocess.run([str(binary), "enabled" if value == "1" else "disabled"], env=env, check=True)
print("PASS: opt-in, executable mapped pages only, bounded ranges and protection changes")
