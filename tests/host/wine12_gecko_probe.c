// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Private host check for an installer's embedded local HTML. Never navigates to a remote address.
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <ole2.h>
#include <initguid.h>
#include <mshtml.h>
#include <stdio.h>
#include <string.h>
static void report(const char *what, HRESULT hr)
{
    char line[280];
    snprintf(line, sizeof(line), "[offline-document] %s hr=%08lx arch=%d xul=%d mshtml=%d\r\n", what, hr,
             (int)(8 * sizeof(void *)), GetModuleHandleW(L"xul.dll") != NULL,
             GetModuleHandleW(L"mshtml.dll") != NULL);
    OutputDebugStringA(line);
    fputs(line, stderr);
    fflush(stderr);
    // The harness creates C:\bcd in its temporary, offline prefix.
    HANDLE f = CreateFileW(L"C:\\bcd\\result.txt", FILE_APPEND_DATA, FILE_SHARE_READ, NULL, OPEN_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, NULL);
    if (f != INVALID_HANDLE_VALUE)
    {
        DWORD n;
        WriteFile(f, line, (DWORD)strlen(line), &n, NULL);
        CloseHandle(f);
    }
}
static void process(void)
{
    MSG message;
    for (unsigned n = 0; n < 100 && PeekMessageW(&message, NULL, 0, 0, PM_REMOVE); ++n)
    {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    MsgWaitForMultipleObjects(0, NULL, FALSE, 10, QS_ALLINPUT);
}
#define STEP(l, f)                                                                                           \
    do                                                                                                       \
    {                                                                                                        \
        hr = (f);                                                                                            \
        report((l), hr);                                                                                     \
        if (FAILED(hr))                                                                                      \
            goto done;                                                                                       \
    } while (0)
int main(void)
{
    HRESULT hr = OleInitialize(NULL);
    IHTMLDocument2 *doc = NULL;
    IPersistStreamInit *init = NULL;
    IHTMLElement *element = NULL;
    BSTR title = NULL, inner = NULL;
    SAFEARRAY *list = NULL;
    int result = 2;
    VARIANT html;
    VariantInit(&html);
    report("init", hr);
    if (FAILED(hr))
        return 1;
    STEP("CoCreateInstance", CoCreateInstance(&CLSID_HTMLDocument, NULL, CLSCTX_INPROC_SERVER,
                                              &IID_IHTMLDocument2, (void **)&doc));
    ITypeInfo *type = NULL;
    STEP("typeinfo", IHTMLDocument2_GetTypeInfo(doc, 0, 0, &type));
    if (!type)
        goto done;
    ITypeInfo_Release(type);
    LPOLESTR check = L"title";
    DISPID index = DISPID_UNKNOWN;
    STEP("getids", IHTMLDocument2_GetIDsOfNames(doc, &IID_NULL, &check, 1, LOCALE_SYSTEM_DEFAULT, &index));
    if (index == DISPID_UNKNOWN)
        goto done;
    STEP("persist", IHTMLDocument2_QueryInterface(doc, &IID_IPersistStreamInit, (void **)&init));
    STEP("blank", IPersistStreamInit_InitNew(init));
    list = SafeArrayCreateVector(VT_VARIANT, 0, 1);
    if (!list)
    {
        report("array", E_OUTOFMEMORY);
        goto done;
    }
    LONG i = 0;
    V_VT(&html) = VT_BSTR;
    V_BSTR(&html) = SysAllocString(L"<!doctype html><html><head><title>BCD Embedded "
                                   L"HTML</title></head><body>Installer content 68</body></html>");
    if (!V_BSTR(&html))
        goto done;
    STEP("payload", SafeArrayPutElement(list, &i, &html));
    STEP("write", IHTMLDocument2_write(doc, list));
    STEP("close", IHTMLDocument2_close(doc));
    ULONGLONG end = GetTickCount64() + 8000;
    while (GetTickCount64() < end)
    {
        process();
        if (GetModuleHandleW(L"xul.dll") && SUCCEEDED(IHTMLDocument2_get_title(doc, &title)) && title &&
            !wcscmp(title, L"BCD Embedded HTML") && SUCCEEDED(IHTMLDocument2_get_body(doc, &element)) &&
            element && SUCCEEDED(IHTMLElement_get_innerText(element, &inner)) && inner &&
            wcsstr(inner, L"Installer content 68"))
        {
            report("verified-title-and-body", S_OK);
            result = 0;
            break;
        }
        if (element)
        {
            IHTMLElement_Release(element);
            element = NULL;
        }
        SysFreeString(title);
        title = NULL;
        SysFreeString(inner);
        inner = NULL;
    }
    if (result)
        report("missing-content", E_FAIL);
done:
    if (element)
        IHTMLElement_Release(element);
    SysFreeString(title);
    SysFreeString(inner);
    VariantClear(&html);
    if (list)
        SafeArrayDestroy(list);
    if (init)
        IPersistStreamInit_Release(init);
    if (doc)
        IHTMLDocument2_Release(doc);
    OleUninitialize();
    // The minimal Mac host can end before wineserver's first periodic save.
    // Let it run when the next test will reopen this same prefix offline.
    if (!result && GetEnvironmentVariableW(L"BCD_TEST_PERIODIC_SAVE", NULL, 0))
        Sleep(32000);
    report("done", result ? E_FAIL : S_OK);
    return result;
}
