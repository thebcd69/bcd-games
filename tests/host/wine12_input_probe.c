// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Compile with the pinned Wine IDL header on the private host. No hardware input is sent.
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define _GAMEINPUT_
#include <windows.h>
#include <initguid.h>
#include <gameinput.h>
#include <stdio.h>
#include <xinput.h>
#include <math.h>

static FILE *report;
static volatile LONG callbacks, self_stopped, poll_failures;
static v0_IGameInput *input;
static void WINAPI connected(GameInputCallbackToken token, void *context, v0_IGameInputDevice *dev, uint64_t t,
                             GameInputDeviceStatus status, GameInputDeviceStatus before)
{
    if (!token || !dev || !t || !status || before != 0 || !v0_IGameInputDevice_GetDeviceInfo(dev))
        InterlockedIncrement(&poll_failures);
    InterlockedIncrement(&callbacks);
    if (context == input && v0_IGameInput_UnregisterCallback(input, token, 500))
        InterlockedIncrement(&self_stopped);
}
static DWORD WINAPI poll(void *context)
{
    unsigned int i;
    for (i = 0; i < 300; i++) {
        v0_IGameInputReading *r = NULL;
        GameInputGamepadState state;
        if (v0_IGameInput_GetCurrentReading(input, GameInputKindGamepad, context, &r) != S_OK || !r) return 1;
        if (!v0_IGameInputReading_GetGamepadState(r, &state)) InterlockedIncrement(&poll_failures);
        v0_IGameInputReading_Release(r);
    }
    return 0;
}

#define CHECK(x) do { if (!(x)) { fprintf(report, "failed at %d: %s\n", __LINE__, #x); fclose(report); return 1; } } while (0)
int main(void)
{
    HRESULT (WINAPI *create)(v0_IGameInput **);
    HMODULE module;
    v0_IGameInputReading *r = NULL, *same = NULL;
    v0_IGameInputDevice *device = NULL, *by_id = NULL;
    const v0_GameInputDeviceInfo *info;
    GameInputGamepadState pad;
    GameInputCallbackToken token = 0;
    XINPUT_STATE expected;
    IUnknown *unknown = NULL;
    HANDLE jobs[3];
    int i;
    DWORD status;
    uint64_t start, stamp;
    report = fopen("input.txt", "wb");
    if (!report) return 2;
    setvbuf(report, NULL, _IONBF, 0);
    module = LoadLibraryW(L"gameinput.dll");
    CHECK(module);
    create = (void *)GetProcAddress(module, "GameInputCreate");
    CHECK(create);
    SetEnvironmentVariableW(L"MADEIRA_GAMEINPUT_XINPUT", L"0");
    CHECK(create(&input) == E_NOTIMPL && !input);
    SetEnvironmentVariableW(L"MADEIRA_GAMEINPUT_XINPUT", L"1");
    CHECK(create(NULL) == E_POINTER);
    CHECK(create(&input) == S_OK && input);
    CHECK(v0_IGameInput_QueryInterface(input, &IID_IUnknown, (void **)&unknown) == S_OK);
    CHECK((void *)unknown == (void *)input);
    IUnknown_Release(unknown);
    CHECK(v0_IGameInput_QueryInterface(input, &IID_v2_IGameInput, (void **)&unknown) == E_NOINTERFACE && !unknown);
    start = v0_IGameInput_GetCurrentTimestamp(input);
    CHECK(v0_IGameInput_GetCurrentReading(input, GameInputKindMouse, NULL, &r) == (HRESULT)GAMEINPUT_E_READING_NOT_FOUND && !r);
    CHECK(v0_IGameInput_GetCurrentReading(input, GameInputKindGamepad, NULL, NULL) == E_POINTER);
    CHECK(v0_IGameInput_GetCurrentReading(input, GameInputKindGamepad, NULL, &r) == S_OK && r);
    CHECK(v0_IGameInputReading_GetInputKind(r) == GameInputKindGamepad);
    CHECK(v0_IGameInputReading_GetSequenceNumber(r, GameInputKindGamepad) != 0);
    CHECK(v0_IGameInputReading_GetGamepadState(r, &pad));
    CHECK(pad.leftTrigger >= 0 && pad.rightTrigger <= 1 && pad.leftThumbstickX >= -1 && pad.leftThumbstickX <= 1);
    stamp = v0_IGameInputReading_GetTimestamp(r);
    CHECK(stamp >= start && stamp <= v0_IGameInput_GetCurrentTimestamp(input));
    v0_IGameInputReading_GetDevice(r, &device);
    CHECK(device && (v0_IGameInputDevice_GetDeviceStatus(device) & GameInputDeviceConnected));
    info = v0_IGameInputDevice_GetDeviceInfo(device);
    CHECK(info && info->infoSize == sizeof(*info) && info->gamepadInfo);
    CHECK(info->deviceId.value[10] >= 1 && info->deviceId.value[10] <= 4);
    CHECK(!XInputGetState(info->deviceId.value[10] - 1, &expected));
    CHECK(fabs(pad.leftTrigger - expected.Gamepad.bLeftTrigger / 255.0) < .0001);
    CHECK(!!(pad.buttons & GameInputGamepadA) == !!(expected.Gamepad.wButtons & XINPUT_GAMEPAD_A));
    CHECK(v0_IGameInput_FindDeviceFromId(input, &info->deviceId, &by_id) == S_OK && by_id == device);
    v0_IGameInputDevice_Release(by_id);
    CHECK(v0_IGameInput_GetTemporalReading(input, stamp, device, &same) == S_OK && same);
    CHECK(v0_IGameInputReading_GetSequenceNumber(same, GameInputKindGamepad) == v0_IGameInputReading_GetSequenceNumber(r, GameInputKindGamepad));
    v0_IGameInputReading_Release(same);
    fprintf(report, "PASS v0 creation, opt-out, QI, reading, temporal history, timestamps, device and XInput agreement\n");
    HRESULT registration = v0_IGameInput_RegisterDeviceCallback(input, device, GameInputKindGamepad,
          GameInputDeviceConnected, GameInputBlockingEnumeration, NULL, connected, &token);
    fprintf(report, "blocking=%08lx\n", (unsigned long)registration);
    CHECK(registration == S_OK);
    CHECK(token && callbacks == 1);
    v0_IGameInput_StopCallback(input, token);
    CHECK(v0_IGameInput_UnregisterCallback(input, token, 1000));
    CHECK(!v0_IGameInput_UnregisterCallback(input, token, 0));
    CHECK(v0_IGameInput_RegisterDeviceCallback(input, device, GameInputKindGamepad, GameInputDeviceConnected,
          GameInputAsyncEnumeration, input, connected, &token) == S_OK);
    for (i = 0; i < 500 && !self_stopped; i++) Sleep(10);
    CHECK(callbacks == 2 && self_stopped == 1 && !poll_failures);
    fprintf(report, "PASS blocking and async enumeration, stop, unregister and reentrant unregister\n");
    for (i = 0; i < 3; i++) {
        jobs[i] = CreateThread(NULL, 0, poll, device, 0, NULL);
        CHECK(jobs[i]);
    }
    CHECK(WaitForMultipleObjects(3, jobs, TRUE, 15000) == WAIT_OBJECT_0);
    for (i = 0; i < 3; i++) {
        CHECK(GetExitCodeThread(jobs[i], &status) && !status);
        CloseHandle(jobs[i]);
    }
    CHECK(!poll_failures);
    v0_IGameInputDevice_Release(device);
    v0_IGameInputReading_Release(r);
    CHECK(!v0_IGameInput_Release(input));
    fprintf(report, "PASS 900 concurrent reads and shutdown\n");
    fclose(report);
    return 0;
}
