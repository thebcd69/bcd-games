#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check WINEDLLOVERRIDES enforcement in load_so_dll and apisetschema-fresh selection in loader_ios.c."""

from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
src = (root / "build/ntdll-unix/loader_ios.c").read_text()
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)) if (detail and not cond) else ""))
    ok = ok and bool(cond)


load_so_idx = src.rindex("static NTSTATUS load_so_dll( void *args )")
load_so = src[load_so_idx:src.index("static NTSTATUS unwind_builtin_dll", load_so_idx)]
check("load_so_dll refuses bundle fallback for LO_DISABLED and LO_NATIVE",
      "get_load_order( &params->nt_name )" in load_so
      and "lo == LO_DISABLED || lo == LO_NATIVE" in load_so
      and "return STATUS_DLL_NOT_FOUND;" in load_so
      and load_so.index("LO_NATIVE") < load_so.index("find_builtin_dll("))

map_idx = src.index("static unsigned int map_apiset_schema(")
map_fn = src[map_idx:src.index("\n}\n", map_idx) + 3]
check("map_apiset_schema prefers apisetschema-fresh.dll when MADEIRA_WIN64_FRESH=1 and falls back to apisetschema.dll",
      "ios_win64_fresh_on()" in map_fn
      and "apisetschema-fresh.dll" in map_fn
      and "apisetschema.dll" in map_fn
      and map_fn.index("apisetschema-fresh.dll") < map_fn.index("%s%s/apisetschema.dll"))

with tempfile.TemporaryDirectory(prefix="bcd-loader-override-") as tmp:
    t = Path(tmp)
    c_file = t / "test.c"
    c_file.write_text(r'''
#include <assert.h>
#include <stdio.h>
typedef int NTSTATUS;
typedef unsigned short USHORT;
typedef unsigned long ULONG_PTR;
typedef size_t SIZE_T;
typedef int BOOL;
#define FALSE 0
#define STATUS_SUCCESS 0
#define STATUS_DLL_NOT_FOUND ((NTSTATUS)0xC0000135)
enum loadorder { LO_INVALID, LO_DISABLED, LO_NATIVE, LO_BUILTIN, LO_NATIVE_BUILTIN, LO_BUILTIN_NATIVE, LO_DEFAULT };
typedef struct { USHORT Length, MaximumLength; unsigned short *Buffer; } UNICODE_STRING;
typedef struct { USHORT Length; } ANSI_STRING;
typedef struct { int x; } SECTION_IMAGE_INFORMATION;
struct load_so_dll_params { UNICODE_STRING nt_name; void **module; };
static enum loadorder g_lo = LO_BUILTIN;
static USHORT current_machine = 0x8664;
static int g_builtin_calls = 0;
static enum loadorder get_load_order(const UNICODE_STRING *n) { (void)n; return g_lo; }
static NTSTATUS find_builtin_dll(UNICODE_STRING *a, ANSI_STRING *b, void **c, SIZE_T *d, SECTION_IMAGE_INFORMATION *e,
                                 ULONG_PTR f, ULONG_PTR g, USHORT h, USHORT i, BOOL j, off_t k) {
    (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h; (void)i; (void)j; (void)k;
    g_builtin_calls++;
    return STATUS_SUCCESS;
}
#define WINE_IOS 1
''' + load_so + r'''
int main(void) {
    void *mod = NULL;
    struct load_so_dll_params p = {{0, 0, NULL}, &mod};
    g_lo = LO_NATIVE;
    assert(load_so_dll(&p) == STATUS_DLL_NOT_FOUND && g_builtin_calls == 0);
    g_lo = LO_DISABLED;
    assert(load_so_dll(&p) == STATUS_DLL_NOT_FOUND && g_builtin_calls == 0);
    g_lo = LO_NATIVE_BUILTIN;
    assert(load_so_dll(&p) == STATUS_SUCCESS && g_builtin_calls == 1);
    g_lo = LO_BUILTIN;
    assert(load_so_dll(&p) == STATUS_SUCCESS && g_builtin_calls == 2);
    puts("PASS: load_so_dll load-order gate");
    return 0;
}
''')
    exe = t / "test"
    cc = subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(c_file), "-o", str(exe)], capture_output=True, text=True)
    check("load_so_dll host model compiles", cc.returncode == 0, cc.stderr)
    if cc.returncode == 0:
        res = subprocess.run([str(exe)], capture_output=True, text=True)
        print(res.stdout, end="")
        check("load_so_dll host model passes", res.returncode == 0, res.stderr)

print("PASS: loader override and apiset" if ok else "FAILED: loader override and apiset")
sys.exit(0 if ok else 1)
