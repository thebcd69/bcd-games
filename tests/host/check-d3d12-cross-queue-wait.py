#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Cross-queue Wait -> Signal ordering in madeira-d3d12 (build 1022).

Every D3D12 command queue feeds the single Metal command queue in commit order,
and mad_signal_async() records q->last_serial as the GPU serial mad_fence_worker
must wait for before advancing the fence. When queue B called Queue::Wait(F, v)
on work from queue A and then Queue::Signal(F2, v2) without opening a command
buffer of its own, q->last_serial stayed 0 or stale from an earlier frame so F2
advanced while queue A's batch was still running on the GPU.

Checks:
  - struct mad_fence carries committed_serial;
  - mad_signal_async updates committed_serial from job->serial before
    mad_fence_committed publishes committed;
  - queue_Wait (fast path) and MAD_SUB_WAIT both call mad_queue_note_wait;
  - compiled production mad_queue_note_wait covers: empty queue B (0 -> 100),
    stale queue B (40 -> 100), already-completed fence (zero-lock no-op),
    flushed-but-not-yet-committed fallback to d->gpu_serial_committed,
    monotonicity (never lowers last_serial), and zero-serial no-op;
  - CI runs this check.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
src = (root / "madeira-d3d12/src/pe/madeira_d3d12.c").read_text()
ok = True


def check(name, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        ok = False
        if detail:
            print("     " + str(detail)[:2000])


def function(start):
    a = src.index(start)
    b = src.index("{", a)
    depth, c = 1, b + 1
    while depth:
        depth += (src[c] == "{") - (src[c] == "}")
        c += 1
    return src[a:c]


fence_struct = function("struct mad_fence {")
check("struct mad_fence carries committed_serial",
      "volatile LONG64 committed_serial;" in fence_struct)

sa = function("static int mad_signal_async(struct mad_queue *q, ID3D12Fence *fence, UINT64 value) {")
check("mad_signal_async records job->serial into fence->committed_serial under lock",
      "job->serial = q->last_serial;" in sa
      and "sf->committed_serial" in sa
      and "InterlockedCompareExchange64(&sf->committed_serial, (LONG64)job->serial, cur)" in sa)

qw = function("static HRESULT STDMETHODCALLTYPE queue_Wait(ID3D12CommandQueue *This, ID3D12Fence *fence, UINT64 value) {")
check("queue_Wait calls mad_queue_note_wait before returning on the fast path",
      "mad_queue_note_wait((struct mad_queue *)This, f, value);" in qw
      and qw.index("mad_queue_note_wait((struct mad_queue *)This, f, value);") < qw.index("        return S_OK;\n    }\n    while (waited < 5000)"))

sub_wait_a = src.index("case MAD_SUB_WAIT:\n            mad_device_flush_all")
sub_wait = src[sub_wait_a:src.index("break;", sub_wait_a) + 6]
check("MAD_SUB_WAIT calls mad_queue_note_wait right after mad_wait_committed",
      "mad_queue_note_wait(q, (struct mad_fence *)j->fence, j->value);" in sub_wait
      and sub_wait.index("mad_wait_committed(") < sub_wait.index("mad_queue_note_wait("))

wf = (root / ".github/workflows/build-ipa.yml").read_text()
check("CI runs this check", "python3 tests/host/check-d3d12-cross-queue-wait.py" in wf)

note_fn = function("static void mad_queue_note_wait(struct mad_queue *q, struct mad_fence *f, UINT64 value) {")

harness = r"""
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>

typedef uint64_t UINT64;
typedef long long LONG64;
typedef struct { int unused; } CRITICAL_SECTION;

static int lock_calls, locked;
static void EnterCriticalSection(CRITICAL_SECTION *c) { (void)c; lock_calls++; if (locked++) abort(); }
static void LeaveCriticalSection(CRITICAL_SECTION *c) { (void)c; if (--locked) abort(); }

struct mad_device { volatile LONG64 gpu_serial_committed; };
struct mad_fence {
    UINT64 value;
    volatile LONG64 committed;
    volatile LONG64 committed_serial;
};
struct mad_queue {
    struct mad_device *device;
    UINT64 last_serial;
    CRITICAL_SECTION submit_lock;
};

""" + note_fn + r"""

static int fails;
#define T(cond) do { if (!(cond)) { printf("FAIL line %d: %s\n", __LINE__, #cond); fails++; } } while (0)

int main(void) {
    struct mad_device dev = { .gpu_serial_committed = 100 };
    struct mad_fence f1 = { .value = 0, .committed = 1, .committed_serial = 100 };
    struct mad_queue qb = { .device = &dev, .last_serial = 0 };

    /* 1. Fresh queue B (last_serial=0) waits on queue A's committed fence -> picks up 100 */
    lock_calls = 0;
    mad_queue_note_wait(&qb, &f1, 1);
    T(qb.last_serial == 100 && lock_calls == 1 && locked == 0);

    /* 2. Stale queue B (last_serial=40) waiting on serial 100 -> advances to 100 */
    qb.last_serial = 40;
    lock_calls = 0;
    mad_queue_note_wait(&qb, &f1, 1);
    T(qb.last_serial == 100 && lock_calls == 1);

    /* 3. Fence already completed on GPU -> zero-lock no-op */
    f1.value = 1;
    qb.last_serial = 40;
    lock_calls = 0;
    mad_queue_note_wait(&qb, &f1, 1);
    T(qb.last_serial == 40 && lock_calls == 0);

    /* 4. Signalling thread flushed CB (gpu_serial_committed=105) before bumping f->committed -> falls back to 105 */
    dev.gpu_serial_committed = 105;
    f1.value = 1;
    f1.committed = 1;
    f1.committed_serial = 100;
    qb.last_serial = 40;
    mad_queue_note_wait(&qb, &f1, 2);
    T(qb.last_serial == 105);

    /* 5. Exact fence serial preferred over newer unrelated queue commits when committed >= value */
    dev.gpu_serial_committed = 120;
    f1.value = 0;
    f1.committed = 2;
    f1.committed_serial = 105;
    qb.last_serial = 40;
    mad_queue_note_wait(&qb, &f1, 2);
    T(qb.last_serial == 105);

    /* 6. Monotonicity: older fence never lowers q->last_serial */
    qb.last_serial = 200;
    mad_queue_note_wait(&qb, &f1, 2);
    T(qb.last_serial == 200);

    /* 7. No committed serial yet -> zero-lock no-op */
    dev.gpu_serial_committed = 0;
    f1.committed_serial = 0;
    qb.last_serial = 0;
    lock_calls = 0;
    mad_queue_note_wait(&qb, &f1, 2);
    T(qb.last_serial == 0 && lock_calls == 0);

    return fails ? 1 : 0;
}
"""

cc = shutil.which("clang") or shutil.which("cc")
if not cc:
    check("host C compiler available to run harness", False, "no clang/cc")
else:
    with tempfile.TemporaryDirectory() as tmp:
        cpath = Path(tmp) / "t.c"
        bpath = Path(tmp) / "t"
        cpath.write_text(harness)
        b = subprocess.run([cc, "-Wall", "-Wextra", "-Werror", "-o", str(bpath), str(cpath)],
                           capture_output=True, text=True)
        check("mad_queue_note_wait compiles cleanly with -Wall -Wextra -Werror", b.returncode == 0, b.stderr)
        if b.returncode == 0:
            r = subprocess.run([str(bpath)], capture_output=True, text=True)
            check("mad_queue_note_wait passes all 7 cross-queue ordering assertions", r.returncode == 0, r.stdout + r.stderr)

sys.exit(0 if ok else 1)
