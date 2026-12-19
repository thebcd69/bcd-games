/*
 * SPDX-License-Identifier: LGPL-2.1-or-later OR GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 * Under section 6 this addition to Wine's gameinput.c is also licensed under
 * its LGPL terms. Modified by BCD 2026-12-16 for the private 12.0-rc2 port.
 *
 * The legacy v0 gamepad surface, backed by Wine's XInput and the existing
 * iOS controller bridge. The player explicitly selects this module. Never
 * treat a disconnected slot as a connected controller or a synthetic input.
 * No service, keyboard, mouse, raw HID, system button or OEM claims.
 */
#include "xinput.h"
#include <string.h>

#define PAD_COUNT 4
#define HISTORY 64
#define LISTENERS 16
#define PAD_STATUS (GameInputDeviceConnected | GameInputDeviceInputEnabled | GameInputDeviceOutputEnabled)
typedef v0_IGameInput input_iface;
typedef v0_IGameInputReading reading_iface;
typedef v0_IGameInputDevice device_iface;
typedef GameInputCallbackToken cb_token;

struct sample {
    GameInputGamepadState state;
    UINT64 seq, time;
    unsigned int slot;
};
struct reading {
    reading_iface iface;
    LONG refs;
    struct sample sample;
};
struct pad {
    device_iface iface;
    LONG refs;
    v0_GameInputDeviceInfo info;
    GameInputDeviceStatus status;
    struct sample latest;
};
static struct pad pads[PAD_COUNT];
static struct sample history[HISTORY];
static unsigned int pos, stored;
static UINT64 sequence, frequency;
static SRWLOCK state_lock = SRWLOCK_INIT;
static INIT_ONCE init = INIT_ONCE_STATIC_INIT;
static DWORD (WINAPI *pad_get)(DWORD, XINPUT_STATE *);
static DWORD (WINAPI *pad_set)(DWORD, XINPUT_VIBRATION *);
static const v0_IGameInputDeviceVtbl device_vtbl;
static const v0_IGameInputReadingVtbl reading_vtbl;
static const v0_IGameInputVtbl input_vtbl;
static input_iface manager = { &input_vtbl };
static LONG manager_refs;
static HINSTANCE self;

/* The iOS executable copy of a native PE is outside the original image.
 * Use the loader's mapped address to hold a reference for the worker. */
BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, void *reserved)
{
    if (reason == DLL_PROCESS_ATTACH) self = instance;
    return TRUE;
}
static const GameInputGamepadInfo labels = {
    GameInputLabelXboxMenu, GameInputLabelXboxView, GameInputLabelXboxA, GameInputLabelXboxB,
    GameInputLabelXboxX, GameInputLabelXboxY, GameInputLabelXboxDPadUp, GameInputLabelXboxDPadDown,
    GameInputLabelXboxDPadLeft, GameInputLabelXboxDPadRight, GameInputLabelXboxLeftShoulder,
    GameInputLabelXboxRightShoulder, GameInputLabelXboxLeftStickButton, GameInputLabelXboxRightStickButton
};

static BOOL CALLBACK initialize_pads(INIT_ONCE *once, void *param, void **context)
{
    HMODULE module;
    LARGE_INTEGER hz;
    unsigned int i;
    if (!QueryPerformanceFrequency(&hz) || hz.QuadPart <= 0) return FALSE;
    frequency = hz.QuadPart;
    module = LoadLibraryExW(L"xinput1_4.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!module) return FALSE;
    pad_get = (void *)GetProcAddress(module, "XInputGetState");
    pad_set = (void *)GetProcAddress(module, "XInputSetState");
    if (!pad_get || !pad_set) {
        FreeLibrary(module);
        return FALSE;
    }
    for (i = 0; i < PAD_COUNT; i++) {
        v0_GameInputDeviceInfo *info = &pads[i].info;
        pads[i].iface.lpVtbl = &device_vtbl;
        info->infoSize = sizeof(*info);
        info->usage.page = 1;
        info->usage.id = 5;
        info->deviceFamily = GameInputFamilyVirtual;
        info->supportedInput = GameInputKindGamepad;
        info->supportedRumbleMotors = GameInputRumbleLowFrequency | GameInputRumbleHighFrequency;
        info->gamepadInfo = &labels;
        /* Per-slot virtual ID. Never derive an ID from hardware or an account. */
        memcpy(info->deviceId.value, "BCD XInput", 10);
        info->deviceId.value[10] = i + 1;
        info->deviceRootId = info->deviceId;
    }
    return TRUE;
}

static UINT64 WINAPI stamp(input_iface *iface)
{
    LARGE_INTEGER now;
    if (!QueryPerformanceCounter(&now)) return 0;
    return now.QuadPart / frequency * 1000000 + now.QuadPart % frequency * 1000000 / frequency;
}

static float stick(SHORT value)
{
    return value < 0 ? value / 32768.f : value / 32767.f;
}

static void convert(const XINPUT_GAMEPAD *src, GameInputGamepadState *dst)
{
    static const WORD buttons[] = {
        XINPUT_GAMEPAD_START, XINPUT_GAMEPAD_BACK, XINPUT_GAMEPAD_A, XINPUT_GAMEPAD_B,
        XINPUT_GAMEPAD_X, XINPUT_GAMEPAD_Y, XINPUT_GAMEPAD_DPAD_UP, XINPUT_GAMEPAD_DPAD_DOWN,
        XINPUT_GAMEPAD_DPAD_LEFT, XINPUT_GAMEPAD_DPAD_RIGHT, XINPUT_GAMEPAD_LEFT_SHOULDER,
        XINPUT_GAMEPAD_RIGHT_SHOULDER, XINPUT_GAMEPAD_LEFT_THUMB, XINPUT_GAMEPAD_RIGHT_THUMB
    };
    unsigned int i;
    memset(dst, 0, sizeof(*dst));
    for (i = 0; i < ARRAY_SIZE(buttons); i++)
        if (src->wButtons & buttons[i]) dst->buttons |= (1u << i);
    dst->leftTrigger = src->bLeftTrigger / 255.f;
    dst->rightTrigger = src->bRightTrigger / 255.f;
    dst->leftThumbstickX = stick(src->sThumbLX);
    dst->leftThumbstickY = stick(src->sThumbLY);
    dst->rightThumbstickX = stick(src->sThumbRX);
    dst->rightThumbstickY = stick(src->sThumbRY);
}

/* Serialize samplers, not client code. Never deliver a callback under a lock. */
static SRWLOCK poll_lock = SRWLOCK_INIT;
static void refresh(void)
{
    XINPUT_STATE data[PAD_COUNT] = {0};
    BOOL live[PAD_COUNT];
    UINT64 now;
    unsigned int i;
    AcquireSRWLockExclusive(&poll_lock);
    for (i = 0; i < PAD_COUNT; i++) live[i] = pad_get(i, &data[i]) == ERROR_SUCCESS;
    now = stamp(&manager);
    AcquireSRWLockExclusive(&state_lock);
    for (i = 0; i < PAD_COUNT; i++) {
        struct sample *item = &pads[i].latest;
        GameInputGamepadState value;
        if (!live[i]) {
            pads[i].status = GameInputDeviceNoStatus;
            continue;
        }
        convert(&data[i].Gamepad, &value);
        if (pads[i].status && !memcmp(&item->state, &value, sizeof(value))) continue;
        pads[i].status = PAD_STATUS;
        item->time = now;
        item->slot = i;
        item->seq = ++sequence;
        item->state = value;
        history[pos++ % HISTORY] = *item;
        if (stored < HISTORY) stored++;
    }
    ReleaseSRWLockExclusive(&state_lock);
    ReleaseSRWLockExclusive(&poll_lock);
}

static int slot(device_iface *dev)
{
    int i;
    if (!dev) return -1;
    for (i = 0; i < PAD_COUNT; i++) if (dev == &pads[i].iface) return i;
    return -2;
}

static HRESULT query(IUnknown *obj, REFIID own, REFIID iid, void **ret)
{
    if (!ret) return E_POINTER;
    *ret = NULL;
    if (!iid || (!IsEqualIID(iid, &IID_IUnknown) && !IsEqualIID(iid, own))) return E_NOINTERFACE;
    *ret = obj;
    IUnknown_AddRef(obj);
    return S_OK;
}
#define AS_READING(p) CONTAINING_RECORD((p), struct reading, iface)
#define AS_PAD(p) CONTAINING_RECORD((p), struct pad, iface)
static HRESULT WINAPI dev_query(device_iface *d, REFIID id, void **p)
{ return query((IUnknown *)d, &IID_v0_IGameInputDevice, id, p); }
static ULONG WINAPI dev_add(device_iface *d) { return InterlockedIncrement(&AS_PAD(d)->refs); }
static ULONG WINAPI dev_drop(device_iface *d) { return InterlockedDecrement(&AS_PAD(d)->refs); }
static const v0_GameInputDeviceInfo *WINAPI dev_info(device_iface *d) { return &AS_PAD(d)->info; }
static GameInputDeviceStatus WINAPI dev_status(device_iface *d)
{
    GameInputDeviceStatus s;
    refresh();
    AcquireSRWLockShared(&state_lock);
    s = AS_PAD(d)->status;
    ReleaseSRWLockShared(&state_lock);
    return s;
}
static void WINAPI dev_battery(device_iface *d, GameInputBatteryState *s)
{
    if (!s) return;
    memset(s, 0, sizeof(*s));
    s->status = GameInputBatteryUnknown;
}
static WORD scale_motor(float f) { return !(f > 0) ? 0 : (f >= 1 ? 65535 : (WORD)(f * 65535.f + .5f)); }
static void WINAPI dev_rumble(device_iface *d, const GameInputRumbleParams *p)
{
    XINPUT_VIBRATION v = {0};
    if (p) {
        v.wLeftMotorSpeed = scale_motor(p->lowFrequency);
        v.wRightMotorSpeed = scale_motor(p->highFrequency);
    }
    pad_set(slot(d), &v);
}
static HRESULT WINAPI dev_effect(device_iface *d, uint32_t i, const GameInputForceFeedbackParams *p, v0_IGameInputForceFeedbackEffect **out)
{ if (out) *out = NULL; return E_NOTIMPL; }
static bool WINAPI dev_motor(device_iface *d, uint32_t n) { return false; }
static void WINAPI dev_gain(device_iface *d, uint32_t n, float f) {}
static HRESULT WINAPI dev_haptic(device_iface *d, uint32_t n, const GameInputHapticFeedbackParams *p) { return E_NOTIMPL; }
static void WINAPI dev_sync(device_iface *d, bool b) {}
static void WINAPI dev_hint(device_iface *d) {}
static HRESULT WINAPI dev_raw(device_iface *d, uint32_t n, GameInputRawDeviceReportKind k, IGameInputRawDeviceReport **p)
{ if (p) *p = NULL; return E_NOTIMPL; }
static HRESULT WINAPI dev_feature(device_iface *d, uint32_t n, IGameInputRawDeviceReport **p)
{ if (p) *p = NULL; return E_NOTIMPL; }
static HRESULT WINAPI dev_output(device_iface *d, IGameInputRawDeviceReport *p) { return E_NOTIMPL; }
static HRESULT WINAPI dev_reply(device_iface *d, IGameInputRawDeviceReport *q, IGameInputRawDeviceReport **p)
{ if (p) *p = NULL; return E_NOTIMPL; }
static HRESULT WINAPI dev_ioctl(device_iface *d, uint32_t c, size_t n, const void *a, size_t m, void *b, size_t *used)
{ if (used) *used = 0; return E_NOTIMPL; }
static bool WINAPI dev_exclusive(device_iface *d, uint64_t t) { return false; }
static const v0_IGameInputDeviceVtbl device_vtbl = {
    dev_query, dev_add, dev_drop, dev_info, dev_status, dev_battery, dev_effect, dev_motor,
    dev_gain, dev_haptic, dev_rumble, dev_sync, dev_hint, dev_hint, dev_raw, dev_feature, dev_output,
    dev_output, dev_reply, dev_ioctl, dev_exclusive, dev_hint
};

static HRESULT WINAPI rd_query(reading_iface *r, REFIID id, void **p)
{ return query((IUnknown *)r, &IID_v0_IGameInputReading, id, p); }
static ULONG WINAPI rd_add(reading_iface *r) { return InterlockedIncrement(&AS_READING(r)->refs); }
static ULONG WINAPI rd_drop(reading_iface *r)
{
    struct reading *obj = AS_READING(r);
    LONG left = InterlockedDecrement(&obj->refs);
    if (!left) HeapFree(GetProcessHeap(), 0, obj);
    return left;
}
static GameInputKind WINAPI rd_kind(reading_iface *r) { return GameInputKindGamepad; }
static uint64_t WINAPI rd_seq(reading_iface *r, GameInputKind kind)
{ return !kind || (kind & GameInputKindGamepad) ? AS_READING(r)->sample.seq : 0; }
static uint64_t WINAPI rd_time(reading_iface *r) { return AS_READING(r)->sample.time; }
static void WINAPI rd_device(reading_iface *r, device_iface **out)
{
    if (!out) return;
    *out = &pads[AS_READING(r)->sample.slot].iface;
    dev_add(*out);
}
static bool WINAPI rd_state(reading_iface *r, GameInputGamepadState *out)
{
    if (!out) return false;
    *out = AS_READING(r)->sample.state;
    return true;
}
static bool WINAPI rd_raw(reading_iface *r, IGameInputRawDeviceReport **out)
{ if (out) *out = NULL; return false; }
static uint32_t WINAPI rd_count(reading_iface *r) { return 0; }
#define EMPTY_COUNT(name,T) static uint32_t WINAPI name(reading_iface *r, uint32_t n, T *v) { return 0; }
EMPTY_COUNT(rd_axes, float)
EMPTY_COUNT(rd_buttons, bool)
EMPTY_COUNT(rd_switches, GameInputSwitchPosition)
EMPTY_COUNT(rd_keys, GameInputKeyState)
EMPTY_COUNT(rd_touch, GameInputTouchState)
#undef EMPTY_COUNT
#define EMPTY_STATE(name,T) static bool WINAPI name(reading_iface *r, T *v) { return false; }
EMPTY_STATE(rd_mouse, v0_GameInputMouseState)
EMPTY_STATE(rd_motion, GameInputMotionState)
EMPTY_STATE(rd_arcade, GameInputArcadeStickState)
EMPTY_STATE(rd_flight, GameInputFlightStickState)
EMPTY_STATE(rd_wheel, GameInputRacingWheelState)
EMPTY_STATE(rd_ui, GameInputUiNavigationState)
#undef EMPTY_STATE
static const v0_IGameInputReadingVtbl reading_vtbl = {
    rd_query, rd_add, rd_drop, rd_kind, rd_seq, rd_time, rd_device, rd_raw,
    rd_count, rd_axes, rd_count, rd_buttons, rd_count, rd_switches, rd_count, rd_keys,
    rd_mouse, rd_count, rd_touch, rd_motion, rd_arcade, rd_flight, rd_state, rd_wheel, rd_ui
};

static HRESULT snapshot(const struct sample *src, reading_iface **out)
{
    struct reading *r;
    if (!src->seq) return GAMEINPUT_E_READING_NOT_FOUND;
    if (!(r = HeapAlloc(GetProcessHeap(), 0, sizeof(*r)))) return E_OUTOFMEMORY;
    r->iface.lpVtbl = &reading_vtbl;
    r->refs = 1;
    r->sample = *src;
    *out = &r->iface;
    return S_OK;
}

static HRESULT WINAPI current(input_iface *in, GameInputKind kind, device_iface *dev, reading_iface **out)
{
    struct sample value = {0};
    int i, want = slot(dev);
    if (!out) return E_POINTER;
    *out = NULL;
    if (want == -2) return E_INVALIDARG;
    if (!(kind & GameInputKindGamepad)) return GAMEINPUT_E_READING_NOT_FOUND;
    refresh();
    AcquireSRWLockShared(&state_lock);
    for (i = 0; i < PAD_COUNT; i++)
        if ((want < 0 || want == i) && pads[i].status &&
            pads[i].latest.seq > value.seq) value = pads[i].latest;
    ReleaseSRWLockShared(&state_lock);
    return snapshot(&value, out);
}

enum order { PREVIOUS, NEXT, AT_TIME };
static HRESULT lookup_reading(reading_iface *ref, GameInputKind kind, device_iface *dev, reading_iface **out,
                              enum order order, UINT64 time)
{
    struct sample best = {0};
    UINT64 seq = 0;
    unsigned int i;
    int want = slot(dev);
    if (!out) return E_POINTER;
    *out = NULL;
    if (want == -2) return E_INVALIDARG;
    if (order != AT_TIME) {
        if (!ref || ref->lpVtbl != &reading_vtbl) return E_INVALIDARG;
        seq = AS_READING(ref)->sample.seq;
    }
    if (!(kind & GameInputKindGamepad)) return GAMEINPUT_E_READING_NOT_FOUND;
    if (order != PREVIOUS) refresh();
    AcquireSRWLockShared(&state_lock);
    for (i = 0; i < stored; i++) {
        const struct sample *s = &history[(pos - 1 - i) % HISTORY];
        if (want != -1 && s->slot != want) continue;
        if ((order == PREVIOUS && s->seq < seq) || (order == AT_TIME && s->time <= time)) {
            best = *s;
            break;
        }
        if (order == NEXT && s->seq > seq) best = *s;
    }
    ReleaseSRWLockShared(&state_lock);
    return snapshot(&best, out);
}
static HRESULT WINAPI next_read(input_iface *in, reading_iface *ref, GameInputKind k, device_iface *dev, reading_iface **out)
{ return lookup_reading(ref, k, dev, out, NEXT, 0); }
static HRESULT WINAPI prev_read(input_iface *in, reading_iface *ref, GameInputKind k, device_iface *dev, reading_iface **out)
{ return lookup_reading(ref, k, dev, out, PREVIOUS, 0); }
static HRESULT WINAPI temporal(input_iface *in, uint64_t t, device_iface *dev, reading_iface **out)
{ return lookup_reading(NULL, GameInputKindGamepad, dev, out, AT_TIME, t); }

/* One worker for the process, and only while a client has subscriptions.
 * A token cannot be reused while its callback is in flight. An unregister
 * from the callback itself never blocks that thread on its own return. */
struct listener {
    cb_token token;
    v0_GameInputReadingCallback reading;
    v0_GameInputDeviceCallback device;
    void *context;
    int slot;
    GameInputDeviceStatus filter, status[PAD_COUNT];
    UINT64 seen[PAD_COUNT];
    DWORD dispatch;
    BOOL stop, remove;
};
static struct listener listeners[LISTENERS];
static SRWLOCK listener_lock = SRWLOCK_INIT;
static CONDITION_VARIABLE changed = CONDITION_VARIABLE_INIT;
static UINT64 next_token;
static BOOL worker_running;

static void dispatch_slot(struct listener *l, cb_token id)
{
    unsigned int i;
    for (i = 0; i < PAD_COUNT; i++) {
        struct sample s;
        GameInputDeviceStatus old, status;
        BOOL notify;
        if (l->slot != -1 && i != l->slot) continue;
        AcquireSRWLockShared(&state_lock);
        s = pads[i].latest;
        status = pads[i].status;
        ReleaseSRWLockShared(&state_lock);
        AcquireSRWLockExclusive(&listener_lock);
        if (l->stop) {
            ReleaseSRWLockExclusive(&listener_lock);
            break;
        }
        old = l->status[i];
        notify = l->reading ? status && s.seq > l->seen[i] : ((old ^ status) & l->filter) != 0;
        l->status[i] = status;
        l->seen[i] = s.seq;
        ReleaseSRWLockExclusive(&listener_lock);
        if (!notify) continue;
        if (l->device) l->device(id, l->context, &pads[i].iface, stamp(&manager), status, old);
        else {
            reading_iface *r = NULL;
            if (SUCCEEDED(snapshot(&s, &r))) {
                l->reading(id, l->context, r, false);
                rd_drop(r);
            }
        }
    }
    AcquireSRWLockExclusive(&listener_lock);
    l->dispatch = 0;
    if (l->remove) l->token = 0;
    WakeAllConditionVariable(&changed);
    ReleaseSRWLockExclusive(&listener_lock);
}

static DWORD WINAPI worker(void *module)
{
    for (;;) {
        unsigned int i;
        BOOL active = FALSE, fast = FALSE;
        AcquireSRWLockExclusive(&listener_lock);
        for (i = 0; i < LISTENERS; i++) {
            struct listener *l = &listeners[i];
            if (!l->token || l->stop) continue;
            active = TRUE;
            if (l->reading) fast = TRUE;
        }
        if (!active) worker_running = FALSE;
        ReleaseSRWLockExclusive(&listener_lock);
        if (!active) break;
        refresh();
        for (i = 0; i < LISTENERS; i++) {
            struct listener *l = &listeners[i];
            cb_token token = 0;
            AcquireSRWLockExclusive(&listener_lock);
            if (l->token && !l->stop && !l->dispatch) {
                l->dispatch = GetCurrentThreadId();
                token = l->token;
            }
            ReleaseSRWLockExclusive(&listener_lock);
            if (token) dispatch_slot(l, token);
        }
        Sleep(fast ? 8 : 100);
    }
    FreeLibraryAndExitThread(module, 0);
    return 0;
}

static HRESULT subscribe(device_iface *d, GameInputKind k, void *ctx, v0_GameInputDeviceCallback dc,
                         v0_GameInputReadingCallback rc, GameInputDeviceStatus filter,
                         GameInputEnumerationKind mode, cb_token *out)
{
    int want = slot(d);
    unsigned int i;
    HMODULE module = NULL;
    HANDLE thread;
    struct listener *l;
    cb_token token;
    if (!out) return E_POINTER;
    *out = 0;
    if (want == -2 || (!dc && !rc) || mode > GameInputBlockingEnumeration) return E_INVALIDARG;
    if (!(k & GameInputKindGamepad)) return E_NOTIMPL;
    refresh();
    if (!self || !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS, (LPCWSTR)self, &module)) {
        DWORD error = GetLastError();
        ERR("[bcd-gameinput] callback module reference failed %lu\n", error);
        return error ? HRESULT_FROM_WIN32(error) : E_FAIL;
    }
    if (module != self) {
        FreeLibrary(module);
        return E_FAIL;
    }
    AcquireSRWLockExclusive(&listener_lock);
    for (i = 0; i < LISTENERS; i++) if (!listeners[i].token) break;
    if (i == LISTENERS) {
        ReleaseSRWLockExclusive(&listener_lock);
        FreeLibrary(module);
        return E_OUTOFMEMORY;
    }
    l = &listeners[i];
    memset(l, 0, sizeof(*l));
    l->reading = rc;
    l->device = dc;
    l->slot = want;
    l->filter = filter;
    l->context = ctx;
    if (mode == GameInputBlockingEnumeration) l->dispatch = GetCurrentThreadId();
    if (mode == GameInputNoEnumeration) {
        AcquireSRWLockShared(&state_lock);
        for (i = 0; i < PAD_COUNT; i++) {
            l->status[i] = pads[i].status;
            l->seen[i] = pads[i].latest.seq;
        }
        ReleaseSRWLockShared(&state_lock);
    }
    if (!worker_running) {
        thread = CreateThread(NULL, 0, worker, module, 0, NULL);
        if (!thread) {
            DWORD error = GetLastError();
            ReleaseSRWLockExclusive(&listener_lock);
            FreeLibrary(module);
            ERR("[bcd-gameinput] callback worker not started %lu\n", error);
            return error ? HRESULT_FROM_WIN32(error) : E_FAIL;
        }
        worker_running = TRUE;
        CloseHandle(thread);
        module = NULL;
    }
    *out = token = l->token = ++next_token;
    ReleaseSRWLockExclusive(&listener_lock);
    if (module) FreeLibrary(module);
    if (mode == GameInputBlockingEnumeration) dispatch_slot(l, token);
    return S_OK;
}
static HRESULT WINAPI on_device(input_iface *in, device_iface *d, GameInputKind k, GameInputDeviceStatus f,
                                GameInputEnumerationKind mode, void *ctx, v0_GameInputDeviceCallback cb, cb_token *out)
{ return subscribe(d, k, ctx, cb, NULL, f, mode, out); }
static HRESULT WINAPI on_reading(input_iface *in, device_iface *d, GameInputKind k, float threshold,
                                 void *ctx, v0_GameInputReadingCallback cb, cb_token *out)
{
    if (threshold != 0.f) { if (out) *out = 0; return E_NOTIMPL; }
    return subscribe(d, k, ctx, NULL, cb, 0, GameInputNoEnumeration, out);
}
static void WINAPI stop(input_iface *in, cb_token token)
{
    unsigned int i;
    if (!token) return;
    AcquireSRWLockExclusive(&listener_lock);
    for (i = 0; i < LISTENERS; i++) if (listeners[i].token == token) listeners[i].stop = TRUE;
    ReleaseSRWLockExclusive(&listener_lock);
}
static bool WINAPI unsubscribe(input_iface *in, cb_token token, uint64_t timeout_ms)
{
    UINT64 start = GetTickCount64();
    unsigned int i;
    BOOL ok = FALSE;
    if (!token) return false;
    AcquireSRWLockExclusive(&listener_lock);
    for (i = 0; i < LISTENERS; i++) {
        struct listener *l = &listeners[i];
        if (l->token != token) continue;
        l->stop = TRUE;
        if (l->dispatch == GetCurrentThreadId()) {
            l->remove = TRUE;
            ok = TRUE;
            break;
        }
        while (l->token == token && l->dispatch) {
            UINT64 elapsed = GetTickCount64() - start;
            if (elapsed >= timeout_ms) break;
            if (!SleepConditionVariableSRW(&changed, &listener_lock,
                    timeout_ms - elapsed >= INFINITE ? INFINITE : (DWORD)(timeout_ms - elapsed), 0)) break;
        }
        if (l->token == token && !l->dispatch) {
            l->token = 0;
            ok = TRUE;
        }
        break;
    }
    ReleaseSRWLockExclusive(&listener_lock);
    return !!ok;
}

static HRESULT WINAPI by_id(input_iface *in, const APP_LOCAL_DEVICE_ID *id, device_iface **out)
{
    unsigned int i;
    if (!out) return E_POINTER;
    *out = NULL;
    if (!id) return E_INVALIDARG;
    for (i = 0; i < PAD_COUNT; i++) {
        BOOL known;
        if (memcmp(id, &pads[i].info.deviceId, sizeof(*id))) continue;
        refresh();
        AcquireSRWLockShared(&state_lock);
        known = pads[i].latest.seq != 0;
        ReleaseSRWLockShared(&state_lock);
        if (!known) return GAMEINPUT_E_DEVICE_NOT_FOUND;
        *out = &pads[i].iface;
        dev_add(*out);
        return S_OK;
    }
    return GAMEINPUT_E_DEVICE_NOT_FOUND;
}
static HRESULT WINAPI by_object(input_iface *in, IUnknown *obj, device_iface **out)
{
    int i;
    if (!out) return E_POINTER;
    *out = NULL;
    i = slot((device_iface *)obj);
    if (i < 0) return GAMEINPUT_E_DEVICE_NOT_FOUND;
    *out = &pads[i].iface;
    dev_add(*out);
    return S_OK;
}
static HRESULT WINAPI input_query(input_iface *in, REFIID id, void **out)
{ return query((IUnknown *)in, &IID_v0_IGameInput, id, out); }
static ULONG WINAPI input_add(input_iface *in) { return InterlockedIncrement(&manager_refs); }
static ULONG WINAPI input_drop(input_iface *in) { return InterlockedDecrement(&manager_refs); }
static HRESULT WINAPI on_system(input_iface *in, device_iface *d, GameInputSystemButtons b, void *ctx,
                                v0_GameInputSystemButtonCallback cb, cb_token *t)
{ if (t) *t = 0; return E_NOTIMPL; }
static HRESULT WINAPI on_keyboard(input_iface *in, device_iface *d, void *ctx,
                                  v0_GameInputKeyboardLayoutCallback cb, cb_token *t)
{ if (t) *t = 0; return E_NOTIMPL; }
static HRESULT WINAPI dispatcher(input_iface *in, IGameInputDispatcher **p)
{ if (p) *p = NULL; return E_NOTIMPL; }
static HRESULT WINAPI aggregate(input_iface *in, GameInputKind k, device_iface **p)
{ if (p) *p = NULL; return E_NOTIMPL; }
static HRESULT WINAPI by_handle(input_iface *in, HANDLE h, device_iface **p)
{ if (p) *p = NULL; return GAMEINPUT_E_DEVICE_NOT_FOUND; }
static HRESULT WINAPI by_string(input_iface *in, const WCHAR *s, device_iface **p)
{ if (p) *p = NULL; return GAMEINPUT_E_DEVICE_NOT_FOUND; }
static HRESULT WINAPI oem(input_iface *in, uint16_t vid, uint16_t pid, uint8_t iface, uint8_t coll)
{ return E_NOTIMPL; }
static void WINAPI focus(input_iface *in, GameInputFocusPolicy p) { /* XInput follows the app's focus. */ }
static const v0_IGameInputVtbl input_vtbl = {
    input_query, input_add, input_drop, stamp, current, next_read, prev_read, temporal,
    on_reading, on_device, on_system, on_keyboard, stop, unsubscribe, dispatcher, aggregate,
    by_id, by_object, by_handle, by_string, oem, focus
};

static HRESULT bcd_gameinput_create(input_iface **out)
{
    WCHAR mode[2];
    if (!out) return E_POINTER;
    *out = NULL;
    if (GetEnvironmentVariableW(L"MADEIRA_GAMEINPUT_XINPUT", mode, ARRAY_SIZE(mode)) != 1 || *mode != '1')
        return E_NOTIMPL;
    if (!InitOnceExecuteOnce(&init, initialize_pads, NULL, NULL)) return E_FAIL;
    *out = &manager;
    input_add(&manager);
    return S_OK;
}

#undef PAD_COUNT
#undef HISTORY
#undef LISTENERS
#undef PAD_STATUS
#undef AS_PAD
#undef AS_READING
