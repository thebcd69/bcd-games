// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Throwaway guest diagnostic. The harness supplies a writable current folder.
// Query methods, not just exported names. No storefront, account or network.
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <objbase.h>
#include <mfapi.h>
#include <roapi.h>
#include <stdio.h>
#include <winstring.h>
#include <xinput.h>

static HANDLE out;
static void result(const char *name, HRESULT hr)
{
    char buf[160];
    int n = snprintf(buf, sizeof(buf), "%s=%08lx\r\n", name, (unsigned long)hr);
    DWORD used;
    if (n < 0 || (size_t)n >= sizeof(buf) || !WriteFile(out, buf, n, &used, NULL) || used != (DWORD)n)
        ExitProcess(2);
}
static void module(const char *key, const WCHAR *name)
{
    HMODULE h = LoadLibraryW(name);
    result(key, h ? S_OK : HRESULT_FROM_WIN32(GetLastError()));
}
static void factory(const char *key, const WCHAR *cls)
{
    static const GUID iid = {0x00000035,0x0000,0x0000,{0xc0,0,0,0,0,0,0,0x46}};
    HSTRING s;
    HRESULT hr = WindowsCreateString(cls, lstrlenW(cls), &s);
    if (SUCCEEDED(hr)) {
        IUnknown *p = NULL;
        hr = RoGetActivationFactory(s, &iid, (void **)&p);
        if (SUCCEEDED(hr) && !p) hr = E_UNEXPECTED;
        if (p) IUnknown_Release(p);
        WindowsDeleteString(s);
    }
    result(key, hr);
}
static void media(void)
{
    static const GUID testkey = {0xbcd43,0,0,{1,0,1,1,1,0,0,0}};
    IMFAttributes *attrs = NULL;
    IMFMediaType *type = NULL;
    IMFSample *sample = NULL;
    IMFMediaBuffer *buffer = NULL;
    DWORD size = 0;
    UINT32 value = 0;
    HRESULT hr = MFStartup(MF_VERSION, MFSTARTUP_FULL);
    result("mf.start", hr);
    if (FAILED(hr)) return;
    hr = MFCreateAttributes(&attrs, 2);
    if (SUCCEEDED(hr)) hr = IMFAttributes_SetUINT32(attrs, &testkey, 0xbcd);
    if (SUCCEEDED(hr)) hr = IMFAttributes_GetUINT32(attrs, &testkey, &value);
    if (SUCCEEDED(hr) && value != 0xbcd) hr = E_UNEXPECTED;
    result("mf.attributes", hr);
    hr = MFCreateMediaType(&type);
    if (SUCCEEDED(hr)) hr = IMFMediaType_SetGUID(type, &MF_MT_MAJOR_TYPE, &MFMediaType_Video);
    if (SUCCEEDED(hr)) hr = IMFMediaType_SetGUID(type, &MF_MT_SUBTYPE, &MFVideoFormat_H264);
    result("mf.h264.type", hr);
    hr = MFCreateSample(&sample);
    if (SUCCEEDED(hr)) hr = MFCreateMemoryBuffer(4096, &buffer);
    if (SUCCEEDED(hr)) hr = IMFMediaBuffer_SetCurrentLength(buffer, 1024);
    if (SUCCEEDED(hr)) hr = IMFSample_AddBuffer(sample, buffer);
    if (SUCCEEDED(hr)) hr = IMFSample_GetTotalLength(sample, &size);
    if (SUCCEEDED(hr) && size != 1024) hr = E_UNEXPECTED;
    result("mf.sample", hr);
    if (attrs) IMFAttributes_Release(attrs);
    if (type) IMFMediaType_Release(type);
    if (buffer) IMFMediaBuffer_Release(buffer);
    if (sample) IMFSample_Release(sample);
    result("mf.stop", MFShutdown());
}

int main(void)
{
    typedef HRESULT (WINAPI *create_t)(IUnknown **);
    typedef HRESULT (WINAPI *xaudio_t)(IUnknown **, UINT32, UINT32);
    typedef BOOL (WINAPI *wow_t)(HANDLE, USHORT *, USHORT *);
    typedef BOOL (WINAPI *cpu_t)(PSYSTEM_CPU_SET_INFORMATION, ULONG, PULONG, HANDLE, ULONG);
    HRESULT hr;
    IUnknown *p = NULL;
    ULONG bytes = 0;
    USHORT process = 0, machine = 0;
    XINPUT_STATE pad;
    out = CreateFileW(L"api.txt", GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) return 1;
    HMODULE kernel = GetModuleHandleW(L"kernel32.dll");
    wow_t wow = (wow_t)GetProcAddress(kernel, "IsWow64Process2");
    cpu_t cpu = (cpu_t)GetProcAddress(kernel, "GetSystemCpuSetInformation");
    hr = wow && wow(GetCurrentProcess(), &process, &machine) ? S_OK : E_FAIL;
    result("win.wow", hr);
    result("win.cpuSet", cpu && (cpu(NULL, 0, &bytes, GetCurrentProcess(), 0) || GetLastError() == ERROR_INSUFFICIENT_BUFFER) && bytes ? S_OK : E_FAIL);
    hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    result("com.init", hr);
    HRESULT ro = RoInitialize(RO_INIT_MULTITHREADED);
    result("ro.init", ro);
    factory("ro.pad", L"Windows.Gaming.Input.Gamepad");
    factory("ro.bar", L"Windows.Gaming.UI.GameBar");
    factory("ro.uri", L"Windows.Foundation.Uri");
    factory("ro.language", L"Windows.Globalization.Language");
    factory("ro.user", L"Windows.System.User");
    factory("ro.storage", L"Windows.Storage.ApplicationData");
    media();
    module("load.dxcore", L"dxcore.dll");
    module("load.mfplay", L"mfplay.dll");
    module("load.render", L"evr.dll");
    module("load.dxva2", L"dxva2.dll");
    module("load.h264", L"msmpeg2vdec.dll");
    module("load.aac", L"msauddecmft.dll");
    module("load.x3daudio", L"x3daudio1_7.dll");
    module("load.com", L"coremessaging.dll");
    module("load.msi", L"msi.dll");
    module("load.wintypes", L"wintypes.dll");
    module("load.vcruntime", L"vcruntime140.dll");
    module("load.cpp", L"msvcp140.dll");
    HMODULE audio = LoadLibraryW(L"xaudio2_9.dll");
    xaudio_t ax = audio ? (xaudio_t)GetProcAddress(audio, "XAudio2Create") : NULL;
    HRESULT xr = ax ? ax(&p, 0, 0xffffffffu) : E_NOINTERFACE;
    result("audio.engine", SUCCEEDED(xr) && !p ? E_UNEXPECTED : xr);
    if (p) IUnknown_Release(p);
    p = NULL;
    DWORD rc = XInputGetState(0, &pad);
    result("pad.xinput", HRESULT_FROM_WIN32(rc));
    HMODULE input = LoadLibraryW(L"gameinput.dll");
    create_t gi = input ? (create_t)GetProcAddress(input, "GameInputCreate") : NULL;
    HRESULT ir = gi ? gi(&p) : E_NOINTERFACE;
    result("pad.gameinput", SUCCEEDED(ir) && !p ? E_UNEXPECTED : ir);
    if (p) IUnknown_Release(p);
    if (SUCCEEDED(ro)) RoUninitialize();
    if (SUCCEEDED(hr)) CoUninitialize();
    result("done", S_OK);
    CloseHandle(out);
    return 0;
}
