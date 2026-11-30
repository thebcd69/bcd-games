#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Validate a device notification handle while holding Wine's service lock."""

from pathlib import Path
import sys

OLD = """BOOL WINAPI I_ScUnregisterDeviceNotification( HDEVNOTIFY handle )
{
    struct device_notify *notify = handle;

    TRACE("%p\\n", handle);

    if (!handle)
        return FALSE;

    EnterCriticalSection( &service_cs );
    list_remove( &notify->entry );
    LeaveCriticalSection(&service_cs);
    free( notify->path );
    free( notify );
    return TRUE;
}
"""

NEW = """/* BCD modification, 2026-11-30: validate notification lifetime before unlinking. */
BOOL WINAPI I_ScUnregisterDeviceNotification( HDEVNOTIFY handle )
{
    struct device_notify *notify, *removed = NULL;

    TRACE("%p\\n", handle);

    if (!handle)
        return FALSE;

    EnterCriticalSection( &service_cs );
    LIST_FOR_EACH_ENTRY( notify, &device_notify_list, struct device_notify, entry )
    {
        if (notify != handle) continue;
        list_remove( &notify->entry );
        removed = notify;
        break;
    }
    LeaveCriticalSection( &service_cs );

    if (!removed)
    {
        WARN("[sechost-notify] notification handle is outside the live list\\n");
        SetLastError( ERROR_INVALID_HANDLE );
        return FALSE;
    }
    free( removed->path );
    free( removed );
    return TRUE;
}
"""


def main():
    source = Path(sys.argv[1]) / "dlls/sechost/service.c"
    text = source.read_text()
    if NEW in text:
        return 0
    if text.count(OLD) != 1:
        print("::error::sechost notification unregister anchor changed")
        return 1
    source.write_text(text.replace(OLD, NEW, 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
