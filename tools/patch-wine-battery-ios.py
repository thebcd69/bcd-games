#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Return STATUS_NOT_IMPLEMENTED from Wine's fill_battery_state() on iOS and guard NULL CF properties."""

from pathlib import Path
import sys

INC_OLD = "# include <IOKit/ps/IOPowerSources.h>\n"
INC_NEW = "# include <TargetConditionals.h>\n# include <IOKit/ps/IOPowerSources.h>\n"

FN_OLD = """static NTSTATUS fill_battery_state( SYSTEM_BATTERY_STATE *bs )
{
    CFTypeRef blob = IOPSCopyPowerSourcesInfo();
    CFArrayRef sources = IOPSCopyPowerSourcesList( blob );"""

FN_NEW = """static NTSTATUS fill_battery_state( SYSTEM_BATTERY_STATE *bs )
{
#if defined(TARGET_OS_IPHONE) && TARGET_OS_IPHONE
    /* madeira-bcd (DQH5TE, Spider-Man Launcher 32-bit WPF): iOS does not expose IOKit power sources
     * safely here; return STATUS_NOT_IMPLEMENTED instead of passing NULL CF properties to CFStringCompare. */
    FIXME("SystemBatteryState not implemented on iOS\\n");
    return STATUS_NOT_IMPLEMENTED;
#else
    CFTypeRef blob = IOPSCopyPowerSourcesInfo();
    CFArrayRef sources = blob ? IOPSCopyPowerSourcesList( blob ) : NULL;"""

TAIL_OLD = """        prop = CFDictionaryGetValue( source, CFSTR(kIOPSTransportTypeKey) );
        is_internal = !CFStringCompare( prop, CFSTR(kIOPSInternalType), 0 );

        prop = CFDictionaryGetValue( source, CFSTR(kIOPSIsPresentKey) );
        is_present = CFBooleanGetValue( prop );"""

TAIL_NEW = """        prop = CFDictionaryGetValue( source, CFSTR(kIOPSTransportTypeKey) );
        is_internal = (prop && CFGetTypeID( prop ) == CFStringGetTypeID()) ? !CFStringCompare( prop, CFSTR(kIOPSInternalType), 0 ) : FALSE;

        prop = CFDictionaryGetValue( source, CFSTR(kIOPSIsPresentKey) );
        is_present = (prop && CFGetTypeID( prop ) == CFBooleanGetTypeID()) ? CFBooleanGetValue( prop ) : FALSE;"""

CHARGE_OLD = """    prop = CFDictionaryGetValue( source, CFSTR(kIOPSIsChargingKey) );
    is_charging = CFBooleanGetValue( prop );

    prop = CFDictionaryGetValue( source, CFSTR(kIOPSPowerSourceStateKey) );

    if (!CFStringCompare( prop, CFSTR(kIOPSACPowerValue), 0 ))"""

CHARGE_NEW = """    prop = CFDictionaryGetValue( source, CFSTR(kIOPSIsChargingKey) );
    is_charging = (prop && CFGetTypeID( prop ) == CFBooleanGetTypeID()) ? CFBooleanGetValue( prop ) : FALSE;

    prop = CFDictionaryGetValue( source, CFSTR(kIOPSPowerSourceStateKey) );

    if (prop && CFGetTypeID( prop ) == CFStringGetTypeID() && !CFStringCompare( prop, CFSTR(kIOPSACPowerValue), 0 ))"""

ENDIF_OLD = """    CFRelease( sources );
    return STATUS_SUCCESS;
}

#elif defined(__FreeBSD__)"""

ENDIF_NEW = """    CFRelease( sources );
    return STATUS_SUCCESS;
#endif
}

#elif defined(__FreeBSD__)"""


def patched(source):
    marker = "madeira-bcd (DQH5TE, Spider-Man Launcher 32-bit WPF)"
    if marker in source:
        for needle in (INC_NEW, FN_NEW, TAIL_NEW, CHARGE_NEW, ENDIF_NEW):
            if needle not in source:
                raise ValueError("partial or changed fill_battery_state iOS patch")
        return source
    for anchor, name in (
        (INC_OLD, "IOPowerSources include"),
        (FN_OLD, "fill_battery_state prologue"),
        (TAIL_OLD, "fill_battery_state source properties"),
        (CHARGE_OLD, "fill_battery_state charge properties"),
        (ENDIF_OLD, "fill_battery_state return"),
    ):
        if source.count(anchor) != 1:
            raise ValueError(f"expected one {name}")
    return (
        source.replace(INC_OLD, INC_NEW, 1)
        .replace(FN_OLD, FN_NEW, 1)
        .replace(TAIL_OLD, TAIL_NEW, 1)
        .replace(CHARGE_OLD, CHARGE_NEW, 1)
        .replace(ENDIF_OLD, ENDIF_NEW, 1)
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: patch-wine-battery-ios.py wine/dlls/ntdll/unix/system.c")
    path = Path(sys.argv[1])
    original = path.read_text()
    try:
        result = patched(original)
    except ValueError as error:
        sys.exit(f"patch-wine-battery-ios: {error}: {path}")
    if result != original:
        path.write_text(result)
        print("patch-wine-battery-ios: patched", path)
    else:
        print("patch-wine-battery-ios: already in", path)
