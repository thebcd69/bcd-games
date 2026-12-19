// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Independent Windows.System.User ABI client. Does not print any user IDs.
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <initguid.h>
#include <objbase.h>
#include <roapi.h>
#include <winstring.h>
#include <asyncinfo.h>
#include <stdio.h>
#ifndef RO_E_CLOSED
#define RO_E_CLOSED ((HRESULT)0x80000013L)
#endif

typedef IInspectable Obj;
static const GUID statics = {0x155eb23b,0x242a,0x45e0,{0xa2,0xe9,0x31,0x71,0xfc,0x6a,0x7f,0xdd}};
static const GUID statics2 = {0x74a37e11,0x2eb5,0x4487,{0xb0,0xd5,0x2c,0x67,0x90,0xe0,0x13,0xe9}};
static const GUID user_iid = {0xdf9a26c6,0xe746,0x4bcd,{0xb5,0xd4,0x12,0x01,0x03,0xc4,0x20,0x9b}};
static const GUID optional = {0x98ba5628,0xa6e3,0x518e,{0x89,0xd9,0xd3,0xb2,0xb1,0x99,0x1a,0x10}};
static const GUID iterable = {0xd1bacd1f,0x0376,0x5823,{0x8c,0x29,0x1d,0x45,0xb9,0xf4,0xc1,0x91}};
static const GUID op_iid = {0xe44ea1df,0xbb85,0x5a8c,{0xbd,0xdc,0xc8,0xe9,0x60,0xc3,0x55,0xc9}};

typedef struct {
    IInspectableVtbl core;
    HRESULT (WINAPI *watcher)(Obj *, Obj **);
    HRESULT (WINAPI *find)(Obj *, Obj **);
    HRESULT (WINAPI *type)(Obj *, INT32, Obj **);
    HRESULT (WINAPI *status)(Obj *, INT32, INT32, Obj **);
    HRESULT (WINAPI *from)(Obj *, HSTRING, Obj **);
} Users;
typedef struct {
    IInspectableVtbl core;
    HRESULT (WINAPI *get)(Obj *, Obj **);
} Single;
typedef struct {
    IInspectableVtbl core;
    HRESULT (WINAPI *id)(Obj *, HSTRING *);
    HRESULT (WINAPI *status)(Obj *, INT32 *);
    HRESULT (WINAPI *type)(Obj *, INT32 *);
    HRESULT (WINAPI *prop)(Obj *, HSTRING, Obj **);
} User;
typedef struct {
    IInspectableVtbl core;
    HRESULT (WINAPI *put)(Obj *, IUnknown *);
    HRESULT (WINAPI *get)(Obj *, IUnknown **);
    HRESULT (WINAPI *results)(Obj *, Obj **);
} Operation;
typedef struct {
    IInspectableVtbl core;
    HRESULT (WINAPI *at)(Obj *, UINT32, Obj **);
    HRESULT (WINAPI *size)(Obj *, UINT32 *);
    HRESULT (WINAPI *index)(Obj *, Obj *, UINT32 *, BYTE *);
    HRESULT (WINAPI *many)(Obj *, UINT32, UINT32, Obj **, UINT32 *);
} View;
typedef struct {
    IInspectableVtbl core;
    HRESULT (WINAPI *current)(Obj *, Obj **);
    HRESULT (WINAPI *has)(Obj *, BYTE *);
    HRESULT (WINAPI *next)(Obj *, BYTE *);
    HRESULT (WINAPI *many)(Obj *, UINT32, Obj **, UINT32 *);
} Iter;
#define OPS(t,v) ((const t *)(v)->lpVtbl)
#define QI(v,id,z) IInspectable_QueryInterface(v,&id,(void**)&(z))
#define DROP(v) IInspectable_Release(v)
static FILE *file;
static LONG called, refs;
static _Noreturn void fail(int line) {
    fprintf(file, "failed at line %d\n", line);
    fclose(file);
    ExitProcess(1);
}
#define CHECK(expr) do { if (!(expr)) fail(__LINE__); } while (0)

static HRESULT WINAPI query(IUnknown *obj, REFIID id, void **out) {
    if (!out) return E_POINTER;
    *out = NULL;
    if (!IsEqualGUID(id, &IID_IUnknown)) return E_NOINTERFACE;
    *out = obj;
    IUnknown_AddRef(obj);
    return S_OK;
}
static IAsyncInfo *close_on_addref;
static ULONG WINAPI hold(IUnknown *obj) {
    LONG n = InterlockedIncrement(&refs);
    if (close_on_addref) {
        IAsyncInfo *close_me = close_on_addref;
        close_on_addref = NULL;
        CHECK(IAsyncInfo_Close(close_me) == S_OK);
    }
    return n;
}
static ULONG WINAPI drop(IUnknown *obj) { return InterlockedDecrement(&refs); }
static HRESULT WINAPI invoke(IUnknown *obj, Obj *async, INT32 state) {
    IAsyncInfo *info = NULL;
    Obj *view = NULL;
    UINT32 count = 0;
    CHECK(state == 1 && refs > 0 && QI(async, IID_IAsyncInfo, info) == S_OK);
    CHECK(OPS(Operation,async)->results(async, &view) == S_OK && view);
    CHECK(OPS(View,view)->size(view, &count) == S_OK && count == 1);
    DROP(view);
    /* Even a delegate AddRef may reenter the operation and close it. */
    IUnknown *returned = NULL;
    close_on_addref = info;
    CHECK(OPS(Operation,async)->get(async,&returned) == S_OK && returned == obj && !close_on_addref);
    CHECK(IUnknown_Release(returned) > 0);
    CHECK(OPS(Operation,async)->get(async,&returned) == RO_E_CLOSED && !returned);
    CHECK(IAsyncInfo_Close(info) == S_OK);
    IAsyncInfo_Release(info);
    InterlockedIncrement(&called);
    return S_OK;
}
static struct {
    IUnknownVtbl base;
    HRESULT (WINAPI *invoke)(IUnknown *, Obj *, INT32);
} cb_table = {{query, hold, drop}, invoke};
static IUnknown completion = {&cb_table.base};

int main(void) {
    HSTRING cls, id = NULL, other = NULL;
    IAsyncInfo *info = NULL;
    AsyncStatus state;
    HRESULT error;
    Obj *factory, *factory2, *user, *obj, *op, *view, *sequence, *iterator;
    Obj *items[2] = {0};
    INT32 type, auth;
    UINT32 n, size, index;
    BYTE match;
    const WCHAR name[] = L"Windows.System.User";
    file = fopen("users.txt", "wb");
    if (!file) return 2;
    setvbuf(file, NULL, _IONBF, 0);
    CHECK(SUCCEEDED(RoInitialize(RO_INIT_MULTITHREADED)));
    CHECK(WindowsCreateString(name, ARRAYSIZE(name) - 1, &cls) == S_OK);
    CHECK(RoGetActivationFactory(cls, &statics2, (void **)&factory2) == S_OK);
    CHECK(QI(factory2, statics, factory) == S_OK);
    CHECK(OPS(Single,factory2)->get(factory2, &user) == S_OK && user);
    CHECK(QI(user, user_iid, obj) == S_OK && obj == user);
    DROP(obj);
    CHECK(QI(user, optional, obj) == E_NOINTERFACE && !obj);
    CHECK(OPS(User,user)->status(user, &auth) == S_OK && auth == 0);
    CHECK(OPS(User,user)->type(user, &type) == S_OK && type == 0);
    CHECK(OPS(User,user)->id(user, &id) == S_OK && WindowsGetStringLen(id) == 38);
    CHECK(OPS(Users,factory)->from(factory, id, &obj) == S_OK && obj == user);
    DROP(obj);
    CHECK(WindowsCreateString(L"{00000000-0000-0000-0000-000000000000}", 38, &other) == S_OK);
    CHECK(OPS(Users,factory)->from(factory, other, &obj) == S_OK && !obj);
    CHECK(OPS(User,user)->prop(user, other, &obj) == E_NOTIMPL && !obj);
    WindowsDeleteString(other);
    WindowsDeleteString(id);
    fprintf(file, "PASS GetDefault, local unauthenticated, opaque ID, unknown ID and unsupported interfaces\n");
    CHECK(OPS(Users,factory)->find(factory,&op) == S_OK && op);
    CHECK(QI(op, op_iid, obj) == S_OK && obj == op);
    DROP(obj);
    CHECK(QI(op, IID_IAsyncInfo, info) == S_OK);
    CHECK(IAsyncInfo_get_Id(info,&n) == S_OK && n);
    CHECK(IAsyncInfo_get_Status(info,&state) == S_OK && (int)state == 1);
    CHECK(IAsyncInfo_get_ErrorCode(info,&error) == S_OK && error == S_OK);
    CHECK(OPS(Operation,op)->results(op, &view) == S_OK);
    CHECK(OPS(View,view)->size(view,&size) == S_OK && size == 1);
    CHECK(OPS(View,view)->at(view,0,&obj) == S_OK && obj == user);
    DROP(obj);
    CHECK(OPS(View,view)->at(view,1,&obj) == E_BOUNDS && !obj);
    CHECK(OPS(View,view)->index(view,user,&index,&match) == S_OK && match && !index);
    CHECK(OPS(View,view)->many(view,0,2,items,&n) == S_OK && n == 1 && items[0] == user);
    DROP(items[0]);
    CHECK(QI(view,iterable,sequence) == S_OK);
    CHECK(OPS(Single,sequence)->get(sequence,&iterator) == S_OK);
    CHECK(OPS(Iter,iterator)->has(iterator,&match) == S_OK && match);
    CHECK(OPS(Iter,iterator)->current(iterator,&obj) == S_OK && obj == user);
    DROP(obj);
    CHECK(OPS(Iter,iterator)->next(iterator,&match) == S_OK && !match);
    CHECK(OPS(Iter,iterator)->current(iterator,&obj) == E_BOUNDS && !obj);
    DROP(iterator);
    DROP(sequence);
    DROP(view);
    CHECK(OPS(Operation,op)->put(op, &completion) == S_OK && called == 1 && !refs);
    CHECK(OPS(Operation,op)->results(op, &obj) == RO_E_CLOSED && !obj);
    CHECK(IAsyncInfo_get_Status(info, &state) == RO_E_CLOSED);
    IAsyncInfo_Release(info);
    CHECK(!DROP(op));
    CHECK(OPS(Users,factory)->status(factory, 0, 2, &op) == S_OK);
    CHECK(OPS(Operation,op)->results(op,&view) == S_OK);
    CHECK(OPS(View,view)->size(view,&size) == S_OK && !size);
    DROP(view);
    DROP(op);
    CHECK(OPS(Users,factory)->type(factory, -1, &op) == E_INVALIDARG && !op);
    fprintf(file, "PASS FindAllAsync, filtering, view, iterator, completion, reentrant close, bounds and ownership\n");
    DROP(user);
    DROP(factory2);
    DROP(factory);
    WindowsDeleteString(cls);
    RoUninitialize();
    return fclose(file) != 0;
}
