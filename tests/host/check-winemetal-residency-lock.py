#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Serialize concurrent MTLResidencySet mutations in winemetal_unix.c (build 1022).

Ghost of Tsushima (HZP968, build 724) faulted inside _MTLResidencySet_commit ->
AGXMetalG19P+0x4b0 (addr=0x28) because madeira-d3d12 calls addAllocation,
removeAllocation, and commit concurrently from multiple threads on the same
MTLResidencySet with no lock.

Checks:
  - tools/patch-winemetal-residency-lock.py exists and CI applies it with the
    other native winemetal patches (before the i386 farm key) and runs this check;
  - applying the patch to the pinned winemetal_unix.c succeeds once, reports
    already patched on a second run, and fails by name if an anchor moves;
  - all four residency-set unix calls acquire and release g_wmt_resset_lock,
    wmt_stale_check stays outside g_wmt_resset_lock (no nesting with
    g_wmt_freed_lock), and @available wraps both statements in addAllocation;
  - compiled 4-thread Objective-C stress harness confirms zero concurrent
    overlap across addAllocation / removeAllocation / commit / addResidencySet.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile


def pinned(p):
    try:
        top = subprocess.run(["git", "-C", str(p.parent), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
        rel = p.resolve().relative_to(pathlib.Path(top).resolve())
        text = subprocess.run(["git", "-C", top, "show", "HEAD:" + rel.as_posix()],
                              capture_output=True, text=True, check=True).stdout
    except (OSError, ValueError, subprocess.CalledProcessError):
        return p
    q = pathlib.Path(tempfile.mkdtemp(prefix="pinned-")) / p.name
    q.write_text(text)
    return q


def extract_fn(text, name):
    a = text.index(name + "(void *obj) {")
    a = text.rindex("static NTSTATUS\n", 0, a)
    b = text.index("{", a)
    depth, c = 1, b + 1
    while depth:
        depth += (text[c] == "{") - (text[c] == "}")
        c += 1
    return text[a:c]


R = pathlib.Path(__file__).resolve().parents[2]
ok = True


def check(name, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        ok = False
        if detail:
            print("     " + str(detail)[:1500])


script = R / "tools/patch-winemetal-residency-lock.py"
check("the patch script exists", script.exists())
wf = (R / ".github/workflows/build-ipa.yml").read_text()
check("CI applies it with the native winemetal patches before the i386 farm key",
      "python3 tools/patch-winemetal-residency-lock.py" in wf
      and wf.index("python3 tools/patch-winemetal-gpu-error-info.py")
      < wf.index("python3 tools/patch-winemetal-residency-lock.py")
      < wf.index("name: i386 farm revision"))
check("CI runs this check", "python3 tests/host/check-winemetal-residency-lock.py" in wf)

src = pathlib.Path(os.environ.get("DXMT_SRC_DIR", R / "dxmt")) / "src"
if not (src / "winemetal/unix/winemetal_unix.c").exists():
    alt = pathlib.Path.home() / "madeira-bcd/dxmt/src"
    src = alt if (alt / "winemetal/unix/winemetal_unix.c").exists() else src
target = pinned(src / "winemetal/unix/winemetal_unix.c")

if target.exists():
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        u = t / "dxmt/src/winemetal/unix/winemetal_unix.c"
        u.parent.mkdir(parents=True)
        shutil.copy(target, u)
        r1 = subprocess.run([sys.executable, str(script)], cwd=t, capture_output=True, text=True)
        r2 = subprocess.run([sys.executable, str(script)], cwd=t, capture_output=True, text=True)
        check("patch applies cleanly to pinned winemetal_unix.c and is idempotent",
              r1.returncode == 0 and "g_wmt_resset_lock" in r1.stdout and "already patched" in r2.stdout,
              r1.stdout + r1.stderr + r2.stdout)

        s = u.read_text()
        check("g_wmt_resset_lock is a static os_unfair_lock",
              "static os_unfair_lock g_wmt_resset_lock = OS_UNFAIR_LOCK_INIT;" in s)

        f_add = extract_fn(s, "_MTLResidencySet_addAllocation")
        f_rem = extract_fn(s, "_MTLResidencySet_removeAllocation")
        f_cmt = extract_fn(s, "_MTLResidencySet_commit")
        f_qad = extract_fn(s, "_MTLCommandQueue_addResidencySet")

        check("addAllocation keeps wmt_stale_check outside g_wmt_resset_lock and braces @available",
              'if (@available(iOS 18.0, macOS 15.0, *)) {' in f_add
              and f_add.index('wmt_stale_check(params->arg, "residency add");')
              < f_add.index("os_unfair_lock_lock(&g_wmt_resset_lock);")
              < f_add.index("addAllocation:")
              < f_add.index("os_unfair_lock_unlock(&g_wmt_resset_lock);"))
        check("removeAllocation serializes removeAllocation: under g_wmt_resset_lock",
              f_rem.index("os_unfair_lock_lock(&g_wmt_resset_lock);")
              < f_rem.index("removeAllocation:")
              < f_rem.index("os_unfair_lock_unlock(&g_wmt_resset_lock);"))
        check("commit serializes commit + requestResidency under g_wmt_resset_lock",
              f_cmt.index("os_unfair_lock_lock(&g_wmt_resset_lock);")
              < f_cmt.index("commit];")
              < f_cmt.index("requestResidency];")
              < f_cmt.index("os_unfair_lock_unlock(&g_wmt_resset_lock);"))
        check("addResidencySet serializes addResidencySet: under g_wmt_resset_lock",
              f_qad.index("os_unfair_lock_lock(&g_wmt_resset_lock);")
              < f_qad.index("addResidencySet:")
              < f_qad.index("os_unfair_lock_unlock(&g_wmt_resset_lock);"))

        # Moved anchor must fail loudly
        broken = target.read_text().replace("_MTLResidencySet_commit(void *obj)", "_MTLResidencySet_commit_moved(void *obj)", 1)
        u.write_text(broken)
        r3 = subprocess.run([sys.executable, str(script)], cwd=t, capture_output=True, text=True)
        check("moved anchor fails by name", r3.returncode != 0 and "anchor was not found" in r3.stderr, r3.stderr)

        # Multi-threaded Objective-C serialization stress test on macOS host
        prog = r"""
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <os/lock.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdatomic.h>

typedef int NTSTATUS;
typedef uint64_t obj_handle_t;
#define STATUS_SUCCESS 0
struct unixcall_generic_obj_obj_noret { obj_handle_t handle; obj_handle_t arg; };
struct unixcall_generic_obj_noret { obj_handle_t handle; };
struct rm_arg_handle_u64 { uint64_t a, b; };
struct rm_arg_handle { uint64_t a; };
#define RM_OP_RESIDENCY_ADD 0
#define RM_OP_RESIDENCY_COMMIT 0
#define RM_OP_QUEUE_ADD_RESIDENCY 0
static int wmtr_enabled(void) { return 0; }
static void wmtr_call(int op, const void *a, size_t al, void *b, size_t bl, int f) { (void)op;(void)a;(void)al;(void)b;(void)bl;(void)f; }
static void wmt_stale_check(uint64_t a, const char *w) { (void)a;(void)w; }

static os_unfair_lock g_wmt_resset_lock = OS_UNFAIR_LOCK_INIT;
""" + f_add + "\n" + f_rem + "\n" + f_cmt + "\n" + f_qad + r"""

static _Atomic int g_active = 0;
static _Atomic int g_overlap = 0;
static _Atomic int g_ops = 0;

static void touch_critical(void) {
  int prev = atomic_fetch_add_explicit(&g_active, 1, memory_order_acq_rel);
  if (prev != 0) atomic_fetch_add(&g_overlap, 1);
  for (volatile int spin = 0; spin < 40; spin++) {}
  atomic_fetch_sub_explicit(&g_active, 1, memory_order_acq_rel);
  atomic_fetch_add(&g_ops, 1);
}

@interface FakeSet : NSObject
@end
@implementation FakeSet
- (void)addAllocation:(id)a { (void)a; touch_critical(); }
- (void)removeAllocation:(id)a { (void)a; touch_critical(); }
- (void)commit { touch_critical(); }
- (void)requestResidency { touch_critical(); }
- (void)addResidencySet:(id)s { (void)s; touch_critical(); }
@end

static FakeSet *g_set;
static void *worker(void *arg) {
  int id = (int)(intptr_t)arg;
  for (int i = 0; i < 5000; i++) {
    if (id == 0) { struct unixcall_generic_obj_obj_noret p = { (obj_handle_t)g_set, 0 }; _MTLResidencySet_addAllocation(&p); }
    else if (id == 1) { struct unixcall_generic_obj_obj_noret p = { (obj_handle_t)g_set, 0 }; _MTLResidencySet_removeAllocation(&p); }
    else if (id == 2) { struct unixcall_generic_obj_noret p = { (obj_handle_t)g_set }; _MTLResidencySet_commit(&p); }
    else { struct unixcall_generic_obj_obj_noret p = { (obj_handle_t)g_set, (obj_handle_t)g_set }; _MTLCommandQueue_addResidencySet(&p); }
  }
  return NULL;
}

int main(void) { @autoreleasepool {
  g_set = [FakeSet new];
  pthread_t th[4];
  for (int i = 0; i < 4; i++) pthread_create(&th[i], NULL, worker, (void *)(intptr_t)i);
  for (int i = 0; i < 4; i++) pthread_join(th[i], NULL);
  int ov = atomic_load(&g_overlap), ops = atomic_load(&g_ops);
  printf("ops=%d overlap=%d\n", ops, ov);
  return (ov == 0 && ops == 25000) ? 0 : 1;
} }
"""
        (t / "r.m").write_text(prog)
        b = subprocess.run(["clang", "-x", "objective-c", "-w", "-framework", "Foundation", "-framework", "Metal",
                            "-lpthread", "-o", str(t / "r"), str(t / "r.m")], capture_output=True, text=True)
        if b.returncode != 0:
            print("skip: host ObjC compiler failed: " + b.stderr.strip()[-300:])
        else:
            r = subprocess.run([str(t / "r")], capture_output=True, text=True)
            check("4-thread stress test shows 25,000 serialized ops and 0 concurrent overlaps",
                  r.returncode == 0 and "overlap=0" in r.stdout, r.stdout + r.stderr)
else:
    print("skip: dxmt winemetal_unix.c not found")

sys.exit(0 if ok else 1)
