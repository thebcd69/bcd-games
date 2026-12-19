/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 * A console probe using only native system services. No game data or accounts. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>

static DWORD WINAPI signal_ready(void *event)
{
    return SetEvent(event) ? 0 : 1;
}

static volatile LONG handled;
static LONG WINAPI handle_probe(EXCEPTION_POINTERS *info)
{
    if (info->ExceptionRecord->ExceptionCode != 0xe0424344) return EXCEPTION_CONTINUE_SEARCH;
    InterlockedIncrement(&handled);
    return EXCEPTION_CONTINUE_EXECUTION;
}

int main(void)
{
#if defined(__arm64ec__)
    const char *arch = "arm64ec";
#else
    const char *arch = "arm64";
#endif
    DWORD code = 1, bytes = 0, value = 0, size = sizeof(value), wanted = 0xbcd;
    HKEY key = NULL;
    HANDLE event = CreateEventW(NULL, TRUE, FALSE, NULL);
    HANDLE thread = event ? CreateThread(NULL, 0, signal_ready, event, 0, NULL) : NULL;
    int sync = thread && WaitForSingleObject(event, 5000) == WAIT_OBJECT_0 &&
        WaitForSingleObject(thread, 5000) == WAIT_OBJECT_0 && GetExitCodeThread(thread, &code) && !code;
    if (thread) CloseHandle(thread);
    if (event) CloseHandle(event);
    int registry = !RegCreateKeyExW(HKEY_CURRENT_USER, L"Software\\BCD\\WineLab", 0, NULL,
        REG_OPTION_VOLATILE, KEY_READ | KEY_WRITE, NULL, &key, NULL) &&
        !RegSetValueExW(key, L"Check", 0, REG_DWORD, (BYTE *)&wanted, sizeof(wanted)) &&
        !RegGetValueW(key, NULL, L"Check", RRF_RT_REG_DWORD, NULL, &value, &size) && value == wanted;
    /* Modified by BCD on 2026-12-16. The ANSI path exercises the
     * kernelbase copy of the TEB's StaticUnicodeString on ARM64EC. */
    HKEY reopened = NULL;
    size = sizeof(value);
    value = 0;
    int ansi = registry &&
        !RegOpenKeyExA(HKEY_CURRENT_USER, "Software\\BCD\\WineLab", 0, KEY_QUERY_VALUE, &reopened) &&
        !RegGetValueW(reopened, NULL, L"Check", RRF_RT_REG_DWORD, NULL, &value, &size) && value == wanted;
    if (reopened) RegCloseKey(reopened);
    if (key) RegCloseKey(key);
    HANDLE file = CreateFileW(L"C:\\bcd-probe.tmp", GENERIC_READ | GENERIC_WRITE | DELETE, 0,
        NULL, CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, NULL);
    value = 0;
    int io = file != INVALID_HANDLE_VALUE && WriteFile(file, &wanted, 4, &bytes, NULL) && bytes == 4 &&
        SetFilePointer(file, 0, NULL, FILE_BEGIN) == 0 && ReadFile(file, &value, 4, &bytes, NULL) &&
        bytes == 4 && value == wanted;
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    void *veh = AddVectoredExceptionHandler(1, handle_probe);
    if (veh) RaiseException(0xe0424344, 0, 0, NULL);
    int exceptions = veh && RemoveVectoredExceptionHandler(veh) && handled == 1;
    int ok = sync && registry && ansi && io && exceptions;
    printf("[wine-probe-ansi] arch=%s veh-probe-v2 RegOpenKeyExA=%d\n", arch, ansi);
    printf("[wine-probe] arch=%s sync=%d registry=%d io=%d veh=%d xtajit64=%d xtajit=%d result=%s\n",
           arch, sync, registry, io, exceptions, !!GetModuleHandleW(L"xtajit64.dll"),
           !!GetModuleHandleW(L"xtajit.dll"), ok ? "PASS" : "FAIL");
    fflush(stdout);
    return ok ? 0 : 1;
}
