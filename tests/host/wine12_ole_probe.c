// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Private fixture only. Load and inspect the library without registering it.
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <ole2.h>
#include <oleauto.h>
#include <stdio.h>
#include <string.h>
static const GUID libid = {0x20430, 0, 0, {0xc0, 0, 0, 0, 0, 0, 0, 0x46}};
static int inspect(int use_reg)
{
    ITypeLib *lib = NULL;
    ITypeInfo *disp = NULL;
    TLIBATTR *attr = NULL;
    TYPEATTR *dispatch = NULL;
    HRESULT h = use_reg ? LoadRegTypeLib(&libid, 2, 0, 0, &lib)
                        : LoadTypeLibEx(L"C:\\windows\\system32\\stdole2.tlb", REGKIND_NONE, &lib);
    char trace[256];
    int ok = 0;
    if (SUCCEEDED(h))
        h = ITypeLib_GetLibAttr(lib, &attr);
    if (SUCCEEDED(h))
        h = ITypeLib_GetTypeInfoOfGuid(lib, &IID_IDispatch, &disp);
    if (SUCCEEDED(h))
        h = ITypeInfo_GetTypeAttr(disp, &dispatch);
    if (SUCCEEDED(h))
        ok = IsEqualGUID(&attr->guid, &libid) && attr->wMajorVerNum == 2 && attr->wMinorVerNum == 0 &&
             attr->syskind == (sizeof(void *) == 8 ? SYS_WIN64 : SYS_WIN32) &&
             IsEqualGUID(&dispatch->guid, &IID_IDispatch) && dispatch->cFuncs == 4;
    snprintf(trace, sizeof(trace), "[ole-typeinfo] bits=%d reg=%d hr=%08lx sys=%d funcs=%d pass=%d\r\n",
             (int)sizeof(void *) * 8, use_reg, h, attr ? (int)attr->syskind : -1,
             dispatch ? (int)dispatch->cFuncs : -1, ok);
    OutputDebugStringA(trace);
    FILE *f = fopen("C:\\bcd\\result.txt", "ab");
    if (f)
    {
        fputs(trace, f);
        fclose(f);
    }
    if (dispatch)
        ITypeInfo_ReleaseTypeAttr(disp, dispatch);
    if (disp)
        ITypeInfo_Release(disp);
    if (attr)
        ITypeLib_ReleaseTLibAttr(lib, attr);
    if (lib)
        ITypeLib_Release(lib);
    return ok;
}
int main(void)
{
    if (FAILED(OleInitialize(NULL)))
        return 2;
    int reg = inspect(1);
    int file = inspect(0);
    OleUninitialize();
    return (reg && file) ? 0 : 1;
}
