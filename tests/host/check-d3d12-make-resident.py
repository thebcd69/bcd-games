#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the opt-in D3D12 MakeResident call without a Metal device."""

from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
source = (ROOT / "madeira-d3d12/src/pe/madeira_d3d12.c").read_text()
start = source.index("/* make-resident-test:begin */")
end = source.index("/* make-resident-test:end */", start)
assert "g_device_vtbl.MakeResident                       = device_MakeResident;" in source

PREAMBLE = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STDMETHODCALLTYPE
#define S_OK 0
#define E_INVALIDARG 1
#define E_NOTIMPL 2
#define DXGI_ERROR_DEVICE_REMOVED 3
typedef unsigned UINT;
typedef long LONG;
typedef long HRESULT;
typedef struct mad_device ID3D12Device10;
typedef struct { const void *lpVtbl; } ID3D12Pageable;

static int g_res_vtbl, g_memheap_vtbl, g_heap_vtbl, g_qheap_vtbl, unknown_vtbl;
struct mad_device { LONG device_lost; };
struct mad_resource {
    const void *vtbl;
    struct mad_device *owner;
    struct mad_memheap *placed_heap;
    unsigned long long reserved_bytes;
    int borrowed;
};
struct mad_memheap { const void *vtbl; struct mad_device *device; };
struct mad_heap { const void *vtbl; struct mad_device *owner; };
struct mad_queryheap { const void *vtbl; struct mad_device *device; };

#define T(c) do { if (!(c)) { fprintf(stderr, "line %d: %s\n", __LINE__, #c); exit(1); } } while (0)
static int config_enabled, config_reads, logs, stub_calls;
static LONG InterlockedCompareExchange(volatile LONG *value, LONG next, LONG expected) {
    LONG old = *value;
    if (old == expected) *value = next;
    return old;
}
static int mad_cfg_int_pe(const char *key, int default_value) {
    T(!strcmp(key, "d3d12-make-resident") && default_value == 0);
    ++config_reads;
    return config_enabled;
}
static void d3d12_log(const char *text) {
    T(strstr(text, "d3d12-make-resident = 1"));
    ++logs;
}
static HRESULT stub_ID3D12Device10_MakeResident(ID3D12Device10 *device, UINT count, ID3D12Pageable *const *objects) {
    T(device->device_lost && count == 2 && !objects);
    ++stub_calls;
    return E_NOTIMPL;
}
'''

CASES = r'''
int main(int argc, char **argv) {
    struct mad_device device = {0}, other = {0};
    struct mad_memheap heap = {&g_memheap_vtbl, &device};
    struct mad_heap descriptors = {&g_heap_vtbl, &device};
    struct mad_queryheap query = {&g_qheap_vtbl, &device};
    struct mad_resource resource = {&g_res_vtbl, &device, NULL, 0, 0};
    ID3D12Pageable unknown = {&unknown_vtbl};
    ID3D12Pageable *objects[] = {(ID3D12Pageable *)&resource, (ID3D12Pageable *)&heap,
                               (ID3D12Pageable *)&descriptors, (ID3D12Pageable *)&query};
    (void)argc;
    config_enabled = !strcmp(argv[1], "on");
    if (!config_enabled) {
        device.device_lost = 1;
        T(device_MakeResident(&device, 2, NULL) == E_NOTIMPL);
        config_enabled = 1;
        T(device_MakeResident(&device, 2, NULL) == E_NOTIMPL);
        T(config_reads == 1 && logs == 0 && stub_calls == 2);
        return 0;
    }
    T(device_MakeResident(&device, 4, objects) == S_OK);
    config_enabled = 0;
    T(device_MakeResident(&device, 0, NULL) == S_OK);
    T(device_MakeResident(&device, 1, NULL) == E_INVALIDARG);
    T(device_MakeResident(&other, 1, objects) == E_INVALIDARG);
    T(device_MakeResident(&other, 1, objects + 1) == E_INVALIDARG);
    T(device_MakeResident(&other, 1, objects + 2) == E_INVALIDARG);
    T(device_MakeResident(&other, 1, objects + 3) == E_INVALIDARG);
    resource.placed_heap = &heap;
    T(device_MakeResident(&device, 4, objects) == E_INVALIDARG);
    resource.placed_heap = NULL;
    resource.reserved_bytes = 1;
    T(device_MakeResident(&device, 4, objects) == E_INVALIDARG);
    resource.reserved_bytes = 0;
    resource.borrowed = 1;
    T(device_MakeResident(&device, 4, objects) == E_INVALIDARG);
    resource.borrowed = 0;
    objects[3] = NULL;
    T(device_MakeResident(&device, 4, objects) == E_INVALIDARG);
    objects[3] = &unknown;
    T(device_MakeResident(&device, 4, objects) == E_INVALIDARG);
    device.device_lost = 1;
    T(device_MakeResident(&device, 3, objects) == DXGI_ERROR_DEVICE_REMOVED);
    T(config_reads == 1 && logs == 1 && stub_calls == 0);
    return 0;
}
'''

compiler = shutil.which("cc")
if not compiler:
    raise SystemExit("no host C compiler")
with tempfile.TemporaryDirectory() as directory:
    program = Path(directory) / "test.c"
    executable = Path(directory) / "test"
    program.write_text(PREAMBLE + source[start:end] + CASES)
    subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", str(program), "-o", str(executable)], check=True)
    for option in ("off", "on"):
        subprocess.run([str(executable), option], check=True)
print("PASS: D3D12 MakeResident opt-in, object types, ownership and lost device")
