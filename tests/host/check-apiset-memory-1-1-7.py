#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Verify tools/patch-wine-apiset-memory-1-1-7.py and ApiSetQueryApiSetPresenceEx contract matching."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
wine = Path(os.environ.get("WINE_SRC") or (root / "wine" if (root / "wine/dlls/ntdll/loader.c").is_file() else Path.home() / "madeira-bcd/wine"))
patch = root / "tools/patch-wine-apiset-memory-1-1-7.py"
fresh_sh = (root / "tools/build-wine-fresh-dlls.sh").read_text()
workflow = (root / ".github/workflows/build-ipa.yml").read_text()
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)) if (detail and not cond) else ""))
    ok = ok and bool(cond)


baked = (wine / "dlls/ntdll/loader.c").is_file() and "memory-l1-1-7" in (wine / "dlls/ntdll/loader.c").read_text()
check("build-wine-fresh-dlls.sh applies patch-wine-apiset-memory-1-1-7.py",
      "patch-wine-apiset-memory-1-1-7.py @W@" in fresh_sh)
check("apiset memory-l1-1-7 is baked into Wine 12 or applied by build-ipa.yml, and CI runs this check",
      "python3 tests/host/check-apiset-memory-1-1-7.py" in workflow and (
          baked or ("python3 tools/patch-wine-apiset-memory-1-1-7.py wine" in workflow
                    and "dlls/apisetschema/apisetschema.spec" in workflow)))

if not (wine / "dlls/ntdll/loader.c").is_file():
    print("Source wiring PASS. Wine tree checks skipped without WINE_SRC / ~/madeira-bcd/wine.")
    sys.exit(0 if ok else 1)

with tempfile.TemporaryDirectory(prefix="bcd-apiset-") as tmp:
    t = Path(tmp)
    (t / "dlls/apisetschema").mkdir(parents=True)
    shutil.copytree(wine / "dlls/ntdll", t / "dlls/ntdll")
    shutil.copy(wine / "dlls/apisetschema/apisetschema.spec", t / "dlls/apisetschema/apisetschema.spec")

    r1 = subprocess.run([sys.executable, str(patch), str(t)], capture_output=True, text=True)
    r2 = subprocess.run([sys.executable, str(patch), str(t)], capture_output=True, text=True)
    spec_out = (t / "dlls/apisetschema/apisetschema.spec").read_text()
    loader_out = (t / "dlls/ntdll/loader.c").read_text()
    check("patch applies idempotently to pinned apisetschema.spec and ntdll/loader.c",
          r1.returncode == 0 and r2.returncode == 0 and "already in" in r2.stdout
          and "apiset api-ms-win-core-memory-l1-1-7 = kernelbase.dll" in spec_out
          and "apiset api-ms-win-core-memory-l1-1-4 = kernelbase.dll" not in spec_out,
          r1.stdout + r1.stderr + r2.stdout + r2.stderr)

    # Also verify compatibility with i386 loader patches that touch ntdll/loader.c first.
    diag = root / "tools/patch-wine-loader-import-diag.py"
    appdir = root / "tools/patch-wine-loader-import-appdir.py"
    shutil.copy(wine / "dlls/apisetschema/apisetschema.spec", t / "dlls/apisetschema/apisetschema.spec")
    shutil.copy(wine / "dlls/ntdll/loader.c", t / "dlls/ntdll/loader.c")
    if diag.is_file() and appdir.is_file():
        d1 = subprocess.run([sys.executable, str(diag), str(t)], capture_output=True, text=True)
        d2 = subprocess.run([sys.executable, str(appdir), str(t)], capture_output=True, text=True)
        d3 = subprocess.run([sys.executable, str(patch), str(t)], capture_output=True, text=True)
        check("patch composes after loader-import-diag and loader-import-appdir",
              d1.returncode == 0 and d2.returncode == 0 and d3.returncode == 0,
              d1.stderr + d2.stderr + d3.stderr)

    # Extract and test apiset_name_matches on host.
    h_start = loader_out.index("/* madeira-bcd (OpenSmash, memory-l1-1-7):")
    h_end = loader_out.index("NTSTATUS WINAPI ApiSetQueryApiSetPresenceEx(", h_start)
    helper = loader_out[h_start:h_end]
    c_file = t / "apiset_test.c"
    c_file.write_text(r'''
#include <assert.h>
#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>
typedef uint16_t WCHAR;
typedef uint32_t ULONG;
typedef int BOOL;
#define TRUE 1
#define FALSE 0
static int wcsnicmp(const WCHAR *a, const WCHAR *b, ULONG n) {
    for (ULONG i = 0; i < n; i++) {
        int ca = tolower((unsigned char)a[i]), cb = tolower((unsigned char)b[i]);
        if (ca != cb) return ca - cb;
    }
    return 0;
}
''' + helper + r'''
static void make_w(WCHAR *dst, const char *s, ULONG *len) {
    ULONG n = 0;
    while (s[n]) { dst[n] = (unsigned char)s[n]; n++; }
    *len = n;
}
int main(void) {
    WCHAR sch[64], req[64];
    ULONG slen, rlen;
    make_w(sch, "api-ms-win-core-memory-l1-1-7", &slen);
    ULONG sbytes = slen * sizeof(WCHAR);

    make_w(req, "api-ms-win-core-memory-l1-1-7", &rlen);
    assert(apiset_name_matches(sch, sbytes, req, rlen) == TRUE);
    make_w(req, "api-ms-win-core-memory-l1-1-4", &rlen);
    assert(apiset_name_matches(sch, sbytes, req, rlen) == TRUE);
    make_w(req, "api-ms-win-core-memory-l1-1-0", &rlen);
    assert(apiset_name_matches(sch, sbytes, req, rlen) == TRUE);
    make_w(req, "api-ms-win-core-memory-l1-1-8", &rlen);
    assert(apiset_name_matches(sch, sbytes, req, rlen) == FALSE);
    make_w(req, "api-ms-win-core-memory-l2-1-0", &rlen);
    assert(apiset_name_matches(sch, sbytes, req, rlen) == FALSE);
    make_w(req, "api-ms-win-core-memory-l1-1-foo", &rlen);
    assert(apiset_name_matches(sch, sbytes, req, rlen) == FALSE);
    puts("PASS: apiset_name_matches contract revisions");
    return 0;
}
''')
    exe = t / "apiset_test"
    cc = subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(c_file), "-o", str(exe)], capture_output=True, text=True)
    check("apiset_name_matches host test compiles", cc.returncode == 0, cc.stderr)
    if cc.returncode == 0:
        res = subprocess.run([str(exe)], capture_output=True, text=True)
        print(res.stdout, end="")
        check("apiset_name_matches host test passes", res.returncode == 0, res.stderr)

print("PASS: apiset memory-l1-1-7" if ok else "FAILED: apiset memory-l1-1-7")
sys.exit(0 if ok else 1)
