/*
 * SPDX-License-Identifier: LGPL-2.1-or-later OR GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 * Under section 6 this addition to Wine's roapi.c is also licensed under
 * its LGPL terms. Modified by BCD 2026-12-16 for the private 12.0-rc2 port.
 *
 * A single local, unauthenticated Wine profile. No Apple, Xbox, Microsoft,
 * Steam or hardware identity. No age, permission or entitlement responses.
 * ABI names, UUIDs and method order follow the public Windows.System metadata
 * (microsoft/win32metadata, RecompiledIdlHeaders/winrt/windows.system.h).
 * Wine's windows.system.idl has IUser but no IUserStatics definitions.
 */
#include "asyncinfo.h"

static const WCHAR bu_name[] = L"Windows.System.User";
static const IID bu_user_id = {0xdf9a26c6,0xe746,0x4bcd,{0xb5,0xd4,0x12,0x01,0x03,0xc4,0x20,0x9b}};
static const IID bu_statics_id = {0x155eb23b,0x242a,0x45e0,{0xa2,0xe9,0x31,0x71,0xfc,0x6a,0x7f,0xdd}};
static const IID bu_statics2_id = {0x74a37e11,0x2eb5,0x4487,{0xb0,0xd5,0x2c,0x67,0x90,0xe0,0x13,0xe9}};
static const IID bu_operation_id = {0xe44ea1df,0xbb85,0x5a8c,{0xbd,0xdc,0xc8,0xe9,0x60,0xc3,0x55,0xc9}};
static const IID bu_view_id = {0x8cbd762a,0x1222,0x5ee5,{0xb7,0x45,0x48,0x9e,0x7a,0x42,0xc6,0xec}};
static const IID bu_iterable_id = {0xd1bacd1f,0x0376,0x5823,{0x8c,0x29,0x1d,0x45,0xb9,0xf4,0xc1,0x91}};
static const IID bu_iterator_id = {0x326fe162,0x582b,0x5659,{0xb8,0xa4,0x68,0xff,0x0f,0x52,0x57,0x45}};

static BOOL bcd_user_class(HSTRING name)
{
    return WindowsGetStringLen(name) == ARRAY_SIZE(bu_name) - 1 &&
           !memcmp(WindowsGetStringRawBuffer(name, NULL), bu_name, sizeof(bu_name) - sizeof(WCHAR));
}

typedef IInspectable bu_iface;
struct bu_object;
struct bu_slot {
    bu_iface iface;
    const IID *iid;
    struct bu_object *owner;
};
/* A delegate can call Close even from AddRef. Only pin this small internal
 * reference under the operation lock. Do not enter client code there. */
struct bu_delegate {
    LONG refs;
    IUnknown *callback;
};
static void bu_unpin(struct bu_delegate *delegate)
{
    if (delegate && !InterlockedDecrement(&delegate->refs)) {
        IUnknown_Release(delegate->callback);
        free(delegate);
    }
}
struct bu_object {
    struct bu_slot ports[3];
    LONG refs;
    BOOL permanent;
    LONG size;
    LONG number;
    SRWLOCK lock;
    LONG closed;
    BOOL assigned;
    struct bu_delegate *handler;
};

static struct bu_object bu_activation, bu_profile;
static struct bu_object *bu_owner(bu_iface *iface)
{
    return CONTAINING_RECORD(iface, struct bu_slot, iface)->owner;
}

static ULONG WINAPI bu_hold(bu_iface *iface)
{
    return InterlockedIncrement(&bu_owner(iface)->refs);
}

static ULONG WINAPI bu_release(bu_iface *iface)
{
    struct bu_object *obj = bu_owner(iface);
    LONG left = InterlockedDecrement(&obj->refs);
    if (!left && !obj->permanent) {
        bu_unpin(obj->handler);
        free(obj);
    }
    return left;
}

static HRESULT bu_give(bu_iface *iface, bu_iface **out)
{
    if (!out) return E_POINTER;
    bu_hold(iface);
    *out = iface;
    return S_OK;
}

static HRESULT WINAPI bu_query(bu_iface *iface, REFIID iid, void **out)
{
    struct bu_object *obj = bu_owner(iface);
    unsigned i;
    if (!out) return E_POINTER;
    *out = NULL;
    if (!iid) return E_INVALIDARG;
    if (IsEqualGUID(iid, &IID_IUnknown) || IsEqualGUID(iid, &IID_IInspectable) ||
        IsEqualGUID(iid, &IID_IAgileObject))
        return bu_give(&obj->ports[0].iface, (bu_iface **)out);
    for (i = 0; i < ARRAY_SIZE(obj->ports) && obj->ports[i].iid; ++i)
        if (IsEqualGUID(iid, obj->ports[i].iid))
            return bu_give(&obj->ports[i].iface, (bu_iface **)out);
    return E_NOINTERFACE;
}

static HRESULT WINAPI bu_iids(bu_iface *iface, ULONG *count, IID **ids)
{
    struct bu_object *obj = bu_owner(iface);
    ULONG n = 0, i;
    if (!count || !ids) return E_POINTER;
    *count = 0;
    while (n < ARRAY_SIZE(obj->ports) && obj->ports[n].iid) ++n;
    if (!(*ids = CoTaskMemAlloc(n * sizeof(IID)))) return E_OUTOFMEMORY;
    for (i = 0; i < n; ++i) (*ids)[i] = *obj->ports[i].iid;
    *count = n;
    return S_OK;
}

static HRESULT WINAPI bu_classname(bu_iface *iface, HSTRING *out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    if (!bu_owner(iface)->permanent) return E_NOTIMPL;
    return WindowsCreateString(bu_name, ARRAY_SIZE(bu_name)-1, out);
}
static HRESULT WINAPI bu_trust(bu_iface *iface, TrustLevel *out)
{
    if (!out) return E_POINTER;
    *out = BaseTrust;
    return S_OK;
}
#define BU_COMMON {bu_query, bu_hold, bu_release, bu_iids, bu_classname, bu_trust}

/* A Wine 12 prefix represents one local user. Derive no identifier from
 * the device. Wine's flush_key doesn't persist the hive synchronously.
 * Publish an opaque 16-byte ID in the private Windows directory using
 * same-directory rename without replacement. If two processes race, both
 * read the winning file. Never fix up or overwrite an unfamiliar file. */
static BOOL bu_read_id(const WCHAR *name, GUID *id)
{
    BY_HANDLE_FILE_INFORMATION info;
    HANDLE file;
    DWORD got;
    BOOL ok;
    file = CreateFileW(name, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    ok = GetFileInformationByHandle(file, &info) &&
         !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) &&
         info.nNumberOfLinks == 1 && !info.nFileSizeHigh && info.nFileSizeLow == sizeof(*id) &&
         ReadFile(file, id, sizeof(*id), &got, NULL) && got == sizeof(*id);
    CloseHandle(file);
    return ok;
}

static BOOL CALLBACK bu_initialize_id(INIT_ONCE *once, void *param, void **context)
{
    static const WCHAR label[] = L"C:\\windows\\.bcd-winrt-profile";
    WCHAR temp[96] = L"C:\\windows\\.bcd-winrt-temp-";
    GUID id, temp_id;
    HANDLE file;
    DWORD wrote;
    BOOL ok;
    if (GetFileAttributesW(label) == INVALID_FILE_ATTRIBUTES && GetLastError() == ERROR_FILE_NOT_FOUND) {
        if (FAILED(CoCreateGuid(&id)) || FAILED(CoCreateGuid(&temp_id)) ||
            !StringFromGUID2(&temp_id, temp + wcslen(temp), 39)) return FALSE;
        file = CreateFileW(temp, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                           FILE_ATTRIBUTE_HIDDEN | FILE_FLAG_WRITE_THROUGH, NULL);
        if (file == INVALID_HANDLE_VALUE) return FALSE;
        ok = WriteFile(file, &id, sizeof(id), &wrote, NULL) && wrote == sizeof(id) && FlushFileBuffers(file);
        CloseHandle(file);
        if (!ok || !MoveFileW(temp, label)) DeleteFileW(temp);
    }
    return bu_read_id(label, &id) && StringFromGUID2(&id, param, 39) == 39;
}

static HRESULT WINAPI bu_local_id(bu_iface *iface, HSTRING *out)
{
    static INIT_ONCE once = INIT_ONCE_STATIC_INIT;
    static WCHAR id[39];
    if (!out) return E_POINTER;
    *out = NULL;
    if (!InitOnceExecuteOnce(&once, bu_initialize_id, id, NULL)) return E_FAIL;
    return WindowsCreateString(id, 38, out);
}
static HRESULT WINAPI bu_zero(bu_iface *iface, INT32 *out)
{
    if (!out) return E_POINTER;
    *out = 0; /* local user, unauthenticated */
    return S_OK;
}
static HRESULT WINAPI bu_unsupported(bu_iface *iface, bu_iface **out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    return E_NOTIMPL;
}
static HRESULT WINAPI bu_property(bu_iface *iface, void *key, bu_iface **out)
{ return bu_unsupported(iface, out); }
static HRESULT WINAPI bu_picture(bu_iface *iface, int size, bu_iface **out)
{ return bu_unsupported(iface, out); }

static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *id)(bu_iface *, HSTRING *);
    HRESULT (WINAPI *auth)(bu_iface *, INT32 *);
    HRESULT (WINAPI *type)(bu_iface *, INT32 *);
    HRESULT (WINAPI *property)(bu_iface *, void *, bu_iface **);
    HRESULT (WINAPI *properties)(bu_iface *, void *, bu_iface **);
    HRESULT (WINAPI *picture)(bu_iface *, int, bu_iface **);
} bu_user_table = {BU_COMMON, bu_local_id, bu_zero, bu_zero, bu_property, bu_property, bu_picture};
static struct bu_object bu_profile = {
    .ports = {{{&bu_user_table.base}, &bu_user_id, &bu_profile}}, .permanent = TRUE
};

static HRESULT WINAPI bu_default(bu_iface *iface, bu_iface **out)
{
    return bu_give(&bu_profile.ports[0].iface, out);
}
static HRESULT WINAPI bu_from_id(bu_iface *iface, HSTRING id, bu_iface **out)
{
    HSTRING local;
    HRESULT hr;
    INT32 cmp;
    if (!out) return E_POINTER;
    *out = NULL;
    if (WindowsGetStringLen(id) != 38) return S_OK;
    hr = bu_local_id(&bu_profile.ports[0].iface, &local);
    if (FAILED(hr)) return hr;
    hr = WindowsCompareStringOrdinal(id, local, &cmp);
    WindowsDeleteString(local);
    if (FAILED(hr) || cmp) return hr;
    return bu_default(iface, out);
}

/* A snapshot has zero or one entry, depending on the caller's filters. */
static HRESULT bu_new(const IInspectableVtbl *table, const IID *iid, const IInspectableVtbl *extra,
                      const IID *other, LONG size, bu_iface **out)
{
    struct bu_object *obj;
    static LONG sequence;
    if (!out) return E_POINTER;
    *out = NULL;
    if (!(obj = calloc(1, sizeof(*obj)))) return E_OUTOFMEMORY;
    obj->ports[0].iface.lpVtbl = table;
    obj->ports[0].iid = iid;
    obj->ports[0].owner = obj;
    obj->ports[1].iface.lpVtbl = extra;
    obj->ports[1].iid = other;
    obj->ports[1].owner = obj;
    obj->refs = 1;
    obj->size = size;
    obj->number = InterlockedIncrement(&sequence);
    InitializeSRWLock(&obj->lock);
    *out = &obj->ports[0].iface;
    return S_OK;
}
static HRESULT WINAPI bu_has(bu_iface *iface, BYTE *out)
{
    if (!out) return E_POINTER;
    *out = !!InterlockedCompareExchange(&bu_owner(iface)->size, 0, 0);
    return S_OK;
}
static HRESULT WINAPI bu_next(bu_iface *iface, BYTE *out)
{
    if (!out) return E_POINTER;
    InterlockedExchange(&bu_owner(iface)->size, 0);
    *out = 0;
    return S_OK;
}
static HRESULT WINAPI bu_current(bu_iface *iface, bu_iface **out)
{
    BYTE has;
    if (!out) return E_POINTER;
    *out = NULL;
    bu_has(iface, &has);
    return has ? bu_default(iface, out) : E_BOUNDS;
}
static HRESULT WINAPI bu_take(bu_iface *iface, UINT32 cap, bu_iface **items, UINT32 *count)
{
    if (!count || (cap && !items)) return E_POINTER;
    *count = 0;
    if (!cap || !InterlockedExchange(&bu_owner(iface)->size, 0)) return S_OK;
    *count = 1;
    return bu_default(iface, items);
}
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *current)(bu_iface *, bu_iface **);
    HRESULT (WINAPI *has)(bu_iface *, BYTE *);
    HRESULT (WINAPI *next)(bu_iface *, BYTE *);
    HRESULT (WINAPI *many)(bu_iface *, UINT32, bu_iface **, UINT32 *);
} bu_iter_table = {BU_COMMON, bu_current, bu_has, bu_next, bu_take};
static HRESULT WINAPI bu_first(bu_iface *iface, bu_iface **out)
{
    return bu_new(&bu_iter_table.base, &bu_iterator_id, NULL, NULL, bu_owner(iface)->size, out);
}
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *first)(bu_iface *, bu_iface **);
} bu_iterable_table = {BU_COMMON, bu_first};

static HRESULT WINAPI bu_at(bu_iface *iface, UINT32 index, bu_iface **out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    return index >= bu_owner(iface)->size ? E_BOUNDS : bu_default(iface, out);
}
static HRESULT WINAPI bu_size(bu_iface *iface, UINT32 *out)
{
    if (!out) return E_POINTER;
    *out = bu_owner(iface)->size;
    return S_OK;
}
static HRESULT WINAPI bu_index(bu_iface *iface, bu_iface *entry, UINT32 *index, BYTE *out)
{
    if (!index || !out) return E_POINTER;
    *index = 0;
    *out = bu_owner(iface)->size && entry == &bu_profile.ports[0].iface;
    return S_OK;
}
static HRESULT WINAPI bu_many(bu_iface *iface, UINT32 index, UINT32 cap, bu_iface **items, UINT32 *out)
{
    UINT32 size = bu_owner(iface)->size;
    if (!out || (cap && !items)) return E_POINTER;
    *out = 0;
    if (index > size) return E_BOUNDS;
    if (!cap || index == size) return S_OK;
    *out = 1;
    return bu_default(iface, items);
}
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *at)(bu_iface *, UINT32, bu_iface **);
    HRESULT (WINAPI *size)(bu_iface *, UINT32 *);
    HRESULT (WINAPI *index)(bu_iface *, bu_iface *, UINT32 *, BYTE *);
    HRESULT (WINAPI *many)(bu_iface *, UINT32, UINT32, bu_iface **, UINT32 *);
} bu_view_table = {BU_COMMON, bu_at, bu_size, bu_index, bu_many};

/* The local list is already complete when returned. Handlers can query
 * GetResults or Close immediately, including from inside Invoke. */
static HRESULT bu_open(struct bu_object *obj)
{
    return InterlockedCompareExchange(&obj->closed, 0, 0) ? RO_E_CLOSED : S_OK;
}
static HRESULT WINAPI bu_operation_number(bu_iface *iface, UINT32 *out)
{
    if (!out) return E_POINTER;
    *out = bu_owner(iface)->number;
    return bu_open(bu_owner(iface));
}
static HRESULT WINAPI bu_status(bu_iface *iface, INT32 *out)
{
    if (!out) return E_POINTER;
    *out = 1; /* AsyncStatus.Completed */
    return bu_open(bu_owner(iface));
}
static HRESULT WINAPI bu_error(bu_iface *iface, HRESULT *out)
{
    if (!out) return E_POINTER;
    *out = S_OK;
    return bu_open(bu_owner(iface));
}
static HRESULT WINAPI bu_cancel(bu_iface *iface) { return bu_open(bu_owner(iface)); }
static HRESULT WINAPI bu_close(bu_iface *iface)
{
    struct bu_object *obj = bu_owner(iface);
    struct bu_delegate *saved;
    AcquireSRWLockExclusive(&obj->lock);
    InterlockedExchange(&obj->closed, TRUE);
    saved = obj->handler;
    obj->handler = NULL;
    ReleaseSRWLockExclusive(&obj->lock);
    bu_unpin(saved);
    return S_OK;
}
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *id)(bu_iface *, UINT32 *);
    HRESULT (WINAPI *status)(bu_iface *, INT32 *);
    HRESULT (WINAPI *error)(bu_iface *, HRESULT *);
    HRESULT (WINAPI *cancel)(bu_iface *);
    HRESULT (WINAPI *close)(bu_iface *);
} bu_async_table = {BU_COMMON, bu_operation_number, bu_status, bu_error, bu_cancel, bu_close};

struct bu_completion {
    IUnknownVtbl base;
    HRESULT (WINAPI *invoke)(IUnknown *, bu_iface *, INT32);
};
static HRESULT WINAPI bu_set_handler(bu_iface *iface, IUnknown *callback)
{
    struct bu_object *obj = bu_owner(iface);
    struct bu_delegate *delegate = NULL;
    HRESULT hr = S_OK;
    if (callback) {
        if (!(delegate = malloc(sizeof(*delegate)))) return E_OUTOFMEMORY;
        delegate->refs = 1;
        delegate->callback = callback;
        IUnknown_AddRef(callback);
    }
    AcquireSRWLockExclusive(&obj->lock);
    if (obj->closed) hr = RO_E_CLOSED;
    else if (obj->assigned) hr = E_ILLEGAL_DELEGATE_ASSIGNMENT;
    else {
        obj->assigned = TRUE;
        obj->handler = delegate;
        if (delegate) InterlockedIncrement(&delegate->refs);
    }
    ReleaseSRWLockExclusive(&obj->lock);
    if (callback) {
        if (SUCCEEDED(hr)) {
            bu_hold(iface);
            ((const struct bu_completion *)callback->lpVtbl)->invoke(callback, iface, 1);
            bu_release(iface);
        }
        bu_unpin(delegate);
    }
    return hr;
}
static HRESULT WINAPI bu_get_handler(bu_iface *iface, IUnknown **out)
{
    struct bu_object *obj = bu_owner(iface);
    struct bu_delegate *saved;
    HRESULT hr;
    if (!out) return E_POINTER;
    AcquireSRWLockShared(&obj->lock);
    hr = obj->closed ? RO_E_CLOSED : S_OK;
    if ((saved = obj->handler)) InterlockedIncrement(&saved->refs);
    ReleaseSRWLockShared(&obj->lock);
    *out = saved ? saved->callback : NULL;
    if (saved) {
        IUnknown_AddRef(*out);
        bu_unpin(saved);
    }
    return hr;
}
static HRESULT WINAPI bu_results(bu_iface *iface, bu_iface **out)
{
    struct bu_object *obj = bu_owner(iface);
    if (!out) return E_POINTER;
    *out = NULL;
    if (FAILED(bu_open(obj))) return RO_E_CLOSED;
    return bu_new(&bu_view_table.base, &bu_view_id, &bu_iterable_table.base, &bu_iterable_id, obj->size, out);
}
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *put)(bu_iface *, IUnknown *);
    HRESULT (WINAPI *get)(bu_iface *, IUnknown **);
    HRESULT (WINAPI *results)(bu_iface *, bu_iface **);
} bu_operation_table = {BU_COMMON, bu_set_handler, bu_get_handler, bu_results};

static HRESULT WINAPI bu_find_filtered(bu_iface *iface, INT32 type, INT32 status, bu_iface **out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    if (type < 0 || type > 4 || status < 0 || status > 2) return E_INVALIDARG;
    return bu_new(&bu_operation_table.base, &bu_operation_id, &bu_async_table.base, &IID_IAsyncInfo,
                  !type && !status, out);
}
static HRESULT WINAPI bu_find_type(bu_iface *iface, INT32 type, bu_iface **out)
{ return bu_find_filtered(iface, type, 0, out); }
static HRESULT WINAPI bu_find_all(bu_iface *iface, bu_iface **out)
{ return bu_find_type(iface, 0, out); }

static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *watcher)(bu_iface *, bu_iface **);
    HRESULT (WINAPI *find)(bu_iface *, bu_iface **);
    HRESULT (WINAPI *find_type)(bu_iface *, INT32, bu_iface **);
    HRESULT (WINAPI *find_filtered)(bu_iface *, INT32, INT32, bu_iface **);
    HRESULT (WINAPI *from_id)(bu_iface *, HSTRING, bu_iface **);
} bu_statics_table = {BU_COMMON, bu_unsupported, bu_find_all, bu_find_type, bu_find_filtered, bu_from_id};
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *get_default)(bu_iface *, bu_iface **);
} bu_statics2_table = {BU_COMMON, bu_default};
static const struct {
    IInspectableVtbl base;
    HRESULT (WINAPI *activate)(bu_iface *, bu_iface **);
} bu_activation_table = {BU_COMMON, bu_unsupported};

static struct bu_object bu_activation = {
    .ports = {
        {{&bu_activation_table.base}, &IID_IActivationFactory, &bu_activation},
        {{&bu_statics_table.base}, &bu_statics_id, &bu_activation},
        {{&bu_statics2_table.base}, &bu_statics2_id, &bu_activation}
    }, .permanent = TRUE
};
static HRESULT bcd_user_factory(REFIID iid, void **out)
{
    return bu_query(&bu_activation.ports[0].iface, iid, out);
}
#undef BU_COMMON
