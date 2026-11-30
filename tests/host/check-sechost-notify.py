#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Verify the guarded Wine notification lifecycle without creating a Wine session."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
WINE = Path(os.environ.get("WINE_SRC", ROOT / "wine"))
SERVICE = Path("dlls/sechost/service.c")
PATCH = ROOT / "tools/patch-wine-sechost-notify.py"

HARNESS = r'''
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include "wine/list.h"

typedef int BOOL;
typedef void *HDEVNOTIFY;
#define WINAPI
#define TRUE 1
#define FALSE 0
#define TRACE(...) ((void)0)
#define WARN(...) ((void)0)
#define ERROR_INVALID_HANDLE 6
struct device_notify { struct list entry; void *path; };
static struct list device_notify_list = LIST_INIT(device_notify_list);
static int service_cs, last_error;

static void EnterCriticalSection(int *cs) { assert(!*cs); *cs = 1; }
static void LeaveCriticalSection(int *cs) { assert(*cs); *cs = 0; }
static void SetLastError(int error) { assert(!service_cs); last_error = error; }

@FUNCTION@

int main(void)
{
    struct device_notify *first = calloc(1, sizeof(*first));
    struct device_notify *next = calloc(1, sizeof(*next));
    struct device_notify unregistered;
    assert(first && next);
    first->path = malloc(16);
    assert(first->path);
    list_add_tail(&device_notify_list, &first->entry);
    list_add_tail(&device_notify_list, &next->entry);
    assert(I_ScUnregisterDeviceNotification(first));
    assert(list_head(&device_notify_list) == &next->entry);
    assert(!I_ScUnregisterDeviceNotification(&unregistered) && last_error == ERROR_INVALID_HANDLE);
    assert(list_head(&device_notify_list) == &next->entry);
    assert(!I_ScUnregisterDeviceNotification(NULL));
    assert(I_ScUnregisterDeviceNotification(next) && list_empty(&device_notify_list));
    return 0;
}
'''


def main():
    builder = (ROOT / "tools/build-wine-extra-dlls.sh").read_text()
    assert PATCH.name in builder and '"$SHIP/sechost-optin.dll"' in builder
    if not (WINE / SERVICE).is_file():
        print(f"SKIP source checks: no Wine source at {WINE}")
        return
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp)
        service = stage / SERVICE
        service.parent.mkdir(parents=True)
        service.write_bytes(subprocess.check_output(["git", "-C", WINE, "show", f"HEAD:{SERVICE}"]))
        subprocess.run([sys.executable, PATCH, stage], check=True)
        fixed = service.read_text()
        subprocess.run([sys.executable, PATCH, stage], check=True)
        assert service.read_text() == fixed
        start = fixed.index("BOOL WINAPI I_ScUnregisterDeviceNotification(")
        end = fixed.index("\n}\n", start) + 2
        function = fixed[start:end]
        lock = function.index("EnterCriticalSection")
        match = function.index("if (notify != handle)")
        remove = function.index("list_remove")
        unlock = function.index("LeaveCriticalSection")
        assert lock < match < remove < unlock < function.index("free( removed")
        (stage / "test.c").write_text(HARNESS.replace("@FUNCTION@", function))
        subprocess.run(["clang", "-I", WINE / "include", "-fsanitize=address,undefined",
                        stage / "test.c", "-o", stage / "test"], check=True)
        subprocess.run([stage / "test"], check=True)
    print("PASS: live device-registration handles unregister, unknown handles leave the list intact")


if __name__ == "__main__":
    main()
