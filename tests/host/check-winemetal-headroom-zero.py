#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""A zero local memory sample remains usable after the query has worked."""

import os
from pathlib import Path
import runpy
import subprocess
import tempfile


root = Path(__file__).resolve().parents[2]
overlay = runpy.run_path(str(root / "tools/patch-winemetal-headroom-zero.py"))
dxmt = Path(os.environ.get("MADEIRA_DXMT_SRC", root / "dxmt"))
native = dxmt / "src/winemetal/unix/winemetal_unix.c"
start = '  case 7: {   /* ml2000: memory headroom for DXMT'
if native.is_file():
    source = overlay['patch'](native.read_text())
    assert overlay['patch'](source) == source
    case = source[source.index(start):source.index('\n  case 8:', source.index(start))]
else:
    case = """  case 7: {
    task_vm_info_data_t vmi; mach_msg_type_number_t cnt = TASK_VM_INFO_COUNT;
    uint64_t avail, foot;
    if (wmtr_enabled()) break;
    foot = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vmi, &cnt) == KERN_SUCCESS
               ? (uint64_t)vmi.phys_footprint : 0;
    avail = madeira_avail_memory(foot);
""" + overlay['NEW'] + "\n    break;\n  }"

harness = r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
typedef struct { uint64_t phys_footprint; } task_vm_info_data_t;
typedef int mach_msg_type_number_t;
typedef void *task_info_t;
#define TASK_VM_INFO_COUNT 1
#define TASK_VM_INFO 2
#define KERN_SUCCESS 0
struct call { uint64_t ptr, len; unsigned ret; };
static bool remote;
static uint64_t footprint, available;
static int wmtr_enabled(void) { return remote; }
static int mach_task_self(void) { return 1; }
static int task_info(int task, int kind, task_info_t info, mach_msg_type_number_t *count)
{
    assert(task == 1 && kind == TASK_VM_INFO && *count == TASK_VM_INFO_COUNT);
    ((task_vm_info_data_t *)info)->phys_footprint = footprint;
    return footprint ? KERN_SUCCESS : 1;
}
static uint64_t madeira_avail_memory(uint64_t foot) { assert(foot == footprint); return available; }
static struct call sample(bool is_remote, uint64_t used, uint64_t left)
{
    struct call result = {0};
    struct call *a = &result;
    remote = is_remote; footprint = used; available = left;
    switch (7) {
'''
tests = r'''
    }
    return result;
}
int main(void)
{
    assert(sample(true, 1000, 500).ret == 0);
    assert(sample(false, 1000, 0).ret == 0);
    struct call first = sample(false, 1000, 124);
    assert(first.ret == 1 && first.len == 124 && first.ptr == 1000);
    struct call pressure = sample(false, 1124, 0);
    assert(pressure.ret == 1 && pressure.len == 0 && pressure.ptr == 1124);
    assert(sample(false, 0, 0).ret == 0);
    assert(sample(true, 1124, 0).ret == 0);
    struct call recovered = sample(false, 900, 224);
    assert(recovered.ret == 1 && recovered.len == 224 && recovered.ptr == 900);
}
'''
with tempfile.TemporaryDirectory(prefix="bcd-winemetal-headroom-") as temp:
    source = Path(temp) / "check.c"
    binary = source.with_suffix("")
    source.write_text(harness + case + tests)
    subprocess.run(["clang", "-std=c11", "-Wall", "-Wextra", "-Werror", str(source), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)

print("check-winemetal-headroom-zero: PASS")
