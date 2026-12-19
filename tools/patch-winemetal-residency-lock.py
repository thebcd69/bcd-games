#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Serialize concurrent MTLResidencySet mutations in winemetal_unix.c (build 1022).

MTLResidencySet's addAllocation:, removeAllocation:, and commit/requestResidency
methods are not thread-safe. madeira-d3d12 calls mad_resident() from worker and
resource-creation threads, mad_unresident() from res_Release() and
mad_mheap_reclaim(), and MTLResidencySet_commit() from queue flush / batch open
concurrently with no lock. In Ghost of Tsushima (HZP968, build 724), that race
faulted inside _MTLResidencySet_commit -> AGXMetalG19P+0x4b0 (addr=0x28).

Protect all four winemetal residency-set unix calls with a leaf os_unfair_lock
(never nested with g_wmt_freed_lock or any PE lock) and fix the missing braces
around @available in _MTLResidencySet_addAllocation. Native only; does not touch
the dxmt submodule or the i386 farm key. Idempotent; fails by name if an anchor
moved. Run from the repository root.
"""
import pathlib
import sys

PATH = pathlib.Path("dxmt/src/winemetal/unix/winemetal_unix.c")
MARKER = "madeira-bcd: residency-set lock"

OLD_ADD_REM = """static NTSTATUS
_MTLResidencySet_addAllocation(void *obj) {
  struct unixcall_generic_obj_obj_noret *params = obj;
  if (wmtr_enabled()) {
    struct rm_arg_handle_u64 a = { params->handle, params->arg };
    wmtr_call(RM_OP_RESIDENCY_ADD, &a, sizeof a, 0, 0, 0);
    return STATUS_SUCCESS;
  }
  if (@available(iOS 18.0, macOS 15.0, *))
    wmt_stale_check(params->arg, "residency add");   /* ml1156 */
    [(id<MTLResidencySet>)params->handle addAllocation:(id<MTLAllocation>)params->arg];
  return STATUS_SUCCESS;
}

/* ml1050: the set RETAINS what it holds, and the D3D12 runtime only ever added.
 * Every texture, buffer and view the application destroyed therefore stayed
 * allocated for the rest of the run. Removal is staged until the next commit. */
static NTSTATUS
_MTLResidencySet_removeAllocation(void *obj) {
  struct unixcall_generic_obj_obj_noret *params = obj;
  if (wmtr_enabled()) return STATUS_SUCCESS;   /* the remote host owns its own set */
  if (@available(iOS 18.0, macOS 15.0, *))
    [(id<MTLResidencySet>)params->handle removeAllocation:(id<MTLAllocation>)params->arg];
  return STATUS_SUCCESS;
}
"""

NEW_ADD_REM = """/* """ + MARKER + """ (build 1022; Ghost of Tsushima HZP968: AGXMetalG19P+0x4b0 SEGV inside
 * _MTLResidencySet_commit): MTLResidencySet mutations are not thread-safe. Serialize
 * addAllocation / removeAllocation / commit / addResidencySet with a strict leaf lock
 * (wmt_stale_check stays outside so it never nests with g_wmt_freed_lock). */
static os_unfair_lock g_wmt_resset_lock = OS_UNFAIR_LOCK_INIT;

static NTSTATUS
_MTLResidencySet_addAllocation(void *obj) {
  struct unixcall_generic_obj_obj_noret *params = obj;
  if (wmtr_enabled()) {
    struct rm_arg_handle_u64 a = { params->handle, params->arg };
    wmtr_call(RM_OP_RESIDENCY_ADD, &a, sizeof a, 0, 0, 0);
    return STATUS_SUCCESS;
  }
  if (@available(iOS 18.0, macOS 15.0, *)) {
    wmt_stale_check(params->arg, "residency add");   /* ml1156 */
    os_unfair_lock_lock(&g_wmt_resset_lock);
    [(id<MTLResidencySet>)params->handle addAllocation:(id<MTLAllocation>)params->arg];
    os_unfair_lock_unlock(&g_wmt_resset_lock);
  }
  return STATUS_SUCCESS;
}

/* ml1050: the set RETAINS what it holds, and the D3D12 runtime only ever added.
 * Every texture, buffer and view the application destroyed therefore stayed
 * allocated for the rest of the run. Removal is staged until the next commit. */
static NTSTATUS
_MTLResidencySet_removeAllocation(void *obj) {
  struct unixcall_generic_obj_obj_noret *params = obj;
  if (wmtr_enabled()) return STATUS_SUCCESS;   /* the remote host owns its own set */
  if (@available(iOS 18.0, macOS 15.0, *)) {
    os_unfair_lock_lock(&g_wmt_resset_lock);
    [(id<MTLResidencySet>)params->handle removeAllocation:(id<MTLAllocation>)params->arg];
    os_unfair_lock_unlock(&g_wmt_resset_lock);
  }
  return STATUS_SUCCESS;
}
"""

OLD_COMMIT_QUEUE = """static NTSTATUS
_MTLResidencySet_commit(void *obj) {
  struct unixcall_generic_obj_noret *params = obj;
  if (wmtr_enabled()) {
    struct rm_arg_handle a = { params->handle };
    wmtr_call(RM_OP_RESIDENCY_COMMIT, &a, sizeof a, 0, 0, 0);
    return STATUS_SUCCESS;
  }
  if (@available(iOS 18.0, macOS 15.0, *)) {
    [(id<MTLResidencySet>)params->handle commit];
    [(id<MTLResidencySet>)params->handle requestResidency];
  }
  return STATUS_SUCCESS;
}

static NTSTATUS
_MTLCommandQueue_addResidencySet(void *obj) {
  struct unixcall_generic_obj_obj_noret *params = obj;
  if (wmtr_enabled()) {
    struct rm_arg_handle_u64 a = { params->handle, params->arg };
    wmtr_call(RM_OP_QUEUE_ADD_RESIDENCY, &a, sizeof a, 0, 0, 0);
    return STATUS_SUCCESS;
  }
  if (@available(iOS 18.0, macOS 15.0, *))
    [(id<MTLCommandQueue>)params->handle addResidencySet:(id<MTLResidencySet>)params->arg];
  return STATUS_SUCCESS;
}
"""

NEW_COMMIT_QUEUE = """static NTSTATUS
_MTLResidencySet_commit(void *obj) {
  struct unixcall_generic_obj_noret *params = obj;
  if (wmtr_enabled()) {
    struct rm_arg_handle a = { params->handle };
    wmtr_call(RM_OP_RESIDENCY_COMMIT, &a, sizeof a, 0, 0, 0);
    return STATUS_SUCCESS;
  }
  if (@available(iOS 18.0, macOS 15.0, *)) {
    os_unfair_lock_lock(&g_wmt_resset_lock);
    [(id<MTLResidencySet>)params->handle commit];
    [(id<MTLResidencySet>)params->handle requestResidency];
    os_unfair_lock_unlock(&g_wmt_resset_lock);
  }
  return STATUS_SUCCESS;
}

static NTSTATUS
_MTLCommandQueue_addResidencySet(void *obj) {
  struct unixcall_generic_obj_obj_noret *params = obj;
  if (wmtr_enabled()) {
    struct rm_arg_handle_u64 a = { params->handle, params->arg };
    wmtr_call(RM_OP_QUEUE_ADD_RESIDENCY, &a, sizeof a, 0, 0, 0);
    return STATUS_SUCCESS;
  }
  if (@available(iOS 18.0, macOS 15.0, *)) {
    os_unfair_lock_lock(&g_wmt_resset_lock);
    [(id<MTLCommandQueue>)params->handle addResidencySet:(id<MTLResidencySet>)params->arg];
    os_unfair_lock_unlock(&g_wmt_resset_lock);
  }
  return STATUS_SUCCESS;
}
"""


def main():
    if not PATH.exists():
        sys.exit(f"patch-winemetal-residency-lock: {PATH} not found (run from the repository root)")
    s = PATH.read_text()
    if MARKER in s:
        print("winemetal_unix.c: residency-set lock already patched")
        return 0
    if s.count(OLD_ADD_REM) != 1:
        sys.exit("patch-winemetal-residency-lock: the _MTLResidencySet_addAllocation/_removeAllocation anchor was not found exactly once in winemetal_unix.c")
    if s.count(OLD_COMMIT_QUEUE) != 1:
        sys.exit("patch-winemetal-residency-lock: the _MTLResidencySet_commit/_MTLCommandQueue_addResidencySet anchor was not found exactly once in winemetal_unix.c")
    s = s.replace(OLD_ADD_REM, NEW_ADD_REM, 1).replace(OLD_COMMIT_QUEUE, NEW_COMMIT_QUEUE, 1)
    PATH.write_text(s)
    print("winemetal_unix.c: serialized MTLResidencySet mutations under g_wmt_resset_lock")
    return 0


if __name__ == "__main__":
    sys.exit(main())
