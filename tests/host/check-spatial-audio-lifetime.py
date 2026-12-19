#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Compile the actual stock and experimental Wine methods with instrumented COM peers."""
import importlib.util
import os
from pathlib import Path
import platform
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
wine = Path(os.getenv("WINE_SRC") or root / "wine").resolve()
source = wine / "dlls/mmdevapi"
spec = importlib.util.spec_from_file_location("audio_builder", root / "tools/build-spatial-audio.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def section(s, start, end):
    a = s.index(start)
    return s[a:s.index(end, a)]


def body(s, start):
    return section(s, start, "\n}\n") + "\n}\n"


def methods(s):
    return (body(s, "static UINT32 AudioObjectType_to_index") +
            section(s, "typedef struct SpatialAudioImpl", "static inline SpatialAudioImpl *impl_from_ISpatialAudioClient") +
            body(s, "static ULONG WINAPI SAORS_AddRef") +
            (body(s, "static void spatial_storage_release") if "static void spatial_storage_release" in s else "") +
            body(s, "static ULONG WINAPI SAORS_Release") +
            body(s, "static ULONG WINAPI SAO_AddRef") +
            body(s, "static ULONG WINAPI SAO_Release") +
            body(s, "static HRESULT WINAPI SAO_GetBuffer") +
            body(s, "static HRESULT WINAPI SAORS_ActivateSpatialAudioObject") +
            body(s, "static HRESULT WINAPI SAORS_BeginUpdatingAudioObjects") +
            body(s, "static void mix_static_object") +
            body(s, "static HRESULT WINAPI SAORS_EndUpdatingAudioObjects"))


harness = r"""
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include "wine/list.h"
typedef int LONG, HRESULT, BOOL, AudioObjectType, IAudioClient, IAudioRenderClient, IMMDevice;
typedef unsigned ULONG, UINT32;
typedef unsigned char BYTE;
typedef struct {void *lpVtbl;} ISpatialAudioObject, ISpatialAudioObjectRenderStream, ISpatialAudioClient, IAudioFormatEnumerator;
typedef struct {struct {unsigned nBlockAlign, nChannels;} Format;} WAVEFORMATEXTENSIBLE;
typedef struct {int StaticObjectTypeMask; void *ObjectFormat, *NotifyObject, *EventHandle;} SpatialAudioObjectRenderStreamActivationParams;
typedef pthread_mutex_t CRITICAL_SECTION;
#define CONTAINING_RECORD(ptr, type, field) ((type *)((char *)(ptr)-offsetof(type,field)))
#define WINAPI
#define S_OK 0
#define TRUE 1
#define FALSE 0
#define FAILED(r) ((r) < 0)
#define E_OUTOFMEMORY -1
#define SPTLAUDCLNT_E_OUT_OF_ORDER -2
#define SPTLAUDCLNT_E_RESOURCES_INVALIDATED -3
#define SPTLAUDCLNT_E_NO_MORE_OBJECTS -4
#define SPTLAUDCLNT_E_STATIC_OBJECT_NOT_AVAILABLE -5
#define SPTLAUDCLNT_E_OBJECT_ALREADY_ACTIVE -6
#define AudioObjectType_None 0
#define AudioObjectType_Dynamic 1
#define TRACE(...)
#define WARN(...)
#define FIXME(...)
#define MESSAGE(...)
#define InterlockedIncrement(p) __atomic_add_fetch(p,1,__ATOMIC_SEQ_CST)
#define InterlockedDecrement(p) __atomic_sub_fetch(p,1,__ATOMIC_SEQ_CST)
#define InterlockedExchange(p,v) __atomic_exchange_n(p,v,__ATOMIC_SEQ_CST)
#define EnterCriticalSection(m) assert(!pthread_mutex_lock(m))
#define LeaveCriticalSection(m) assert(!pthread_mutex_unlock(m))
#define DeleteCriticalSection(m) do { assert(!pthread_mutex_destroy(m)); destroyed++; } while(0)
#define ISpatialAudioObjectRenderStream_Release SAORS_Release
#define IAudioClient_Stop(c) do { assert(!stopped++); } while(0)
#define IAudioRenderClient_Release(c) do { assert(stopped && !render++); } while(0)
#define IAudioClient_Release(c) do { assert(render && !clients++); } while(0)
#define CloseHandle(h) do { assert(clients && !handles++); } while(0)
#define ISpatialAudioClient_Release(c) do { assert(handles && !parents++); } while(0)
#define ISpatialAudioObjectRenderStreamNotify_Release(n) notify()
#define IAudioRenderClient_ReleaseBuffer(c,f,g) release_buffer(f)
#define IAudioRenderClient_GetBuffer(c,f,p) get_buffer(f,p)
static int ISpatialAudioObject_vtbl;
static _Atomic int stopped, clients, handles, parents, destroyed, render, buffers;
static int fail_at;
static void *controlled_alloc(size_t n, size_t size) {
    if (fail_at && --fail_at == 0) return NULL;
    return calloc(n,size);
}
#define calloc controlled_alloc
static float samples[16];
static int get_buffer(UINT32 f, BYTE **p) {assert(f==8); memset(samples,0,sizeof(samples)); *p=(BYTE*)samples; return S_OK;}
static int release_buffer(UINT32 f) {assert(f==8); buffers++; return S_OK;}
static void notify(void);
#include "methods.h"
static SpatialAudioImpl parent;
static ISpatialAudioObject *reentrant;
static void notify(void) {
    assert(!destroyed && clients==1);
    if (reentrant) {
        BYTE *b=NULL; UINT32 n=99;
        assert(SAO_GetBuffer(reentrant,&b,&n)==SPTLAUDCLNT_E_RESOURCES_INVALIDATED);
        assert(!SAO_Release(reentrant));
        assert(!destroyed);
        reentrant=NULL;
    }
}
static ISpatialAudioObjectRenderStream *make_stream(void) {
    stopped=clients=handles=parents=destroyed=render=buffers=0;
    SpatialAudioStreamImpl *s=calloc(1,sizeof(*s));
    s->ref=1;
#if EXPERIMENT
    s->storage_refs=1;
#endif
    s->params.StaticObjectTypeMask=6;
    s->params.ObjectFormat=calloc(1,8);
    s->params.NotifyObject=&parent;
    s->sa_client=&parent; s->period_frames=8; s->update_frames=~0u;
    parent.object_fmtex.Format.nBlockAlign=sizeof(float);
    s->stream_fmtex.Format.nChannels=2;
    s->static_object_map[1]=1;
    assert(!pthread_mutex_init(&s->lock,NULL));
    list_init(&s->objects);
    return &s->ISpatialAudioObjectRenderStream_iface;
}
static ISpatialAudioObject *activate(ISpatialAudioObjectRenderStream *s, int type) {
    ISpatialAudioObject *o=NULL;
    assert(SAORS_ActivateSpatialAudioObject(s,type,&o)==S_OK && o);
    return o;
}
static void begin(ISpatialAudioObjectRenderStream *s) {
    UINT32 count, frames;
    assert(SAORS_BeginUpdatingAudioObjects(s,&count,&frames)==S_OK && !count && frames==8);
}
static void balanced(void) {
    assert(stopped==1 && render==1 && clients==1 && handles==1 && parents==1 && destroyed==1);
}
#if EXPERIMENT
struct run {ISpatialAudioObjectRenderStream *s; ISpatialAudioObject *o; int status;};
static void *sample(void *arg) {
    struct run *r=arg;
    for (int i=0;i<256;i++) {
        BYTE *b=NULL; UINT32 n=0;
        int hr=SAO_GetBuffer(r->o,&b,&n);
        if(hr==SPTLAUDCLNT_E_RESOURCES_INVALIDATED) {assert(!b && !n);break;}
        assert(hr==S_OK && b && n==32);
        *b=0;
    }
    assert(!SAO_Release(r->o));
    return NULL;
}
static void *activate_once(void *arg) {
    struct run *r=arg;
    r->status=SAORS_ActivateSpatialAudioObject(r->s,2,&r->o);
    return NULL;
}
#endif
int main(void) {
    BYTE *b=NULL; UINT32 n=0;
    ISpatialAudioObjectRenderStream *s=make_stream();
    ISpatialAudioObject *o=activate(s,2);
    assert(SAO_GetBuffer(o,&b,&n)==SPTLAUDCLNT_E_OUT_OF_ORDER);
    assert(SAO_AddRef(o)==2 && SAO_Release(o)==1);
    begin(s);
    assert(SAO_GetBuffer(o,&b,&n)==S_OK && b && n==32);
    ((float*)b)[1]=0.75f;
    assert(SAORS_EndUpdatingAudioObjects(s)==S_OK && samples[2]==0.75f && buffers==1);
    assert(!SAO_Release(o) && !stopped && !SAORS_Release(s));
    balanced();
    s=make_stream(); o=activate(s,2);
    begin(s);
#if !EXPERIMENT
    assert(SAORS_Release(s)==1 && !clients && !destroyed);
    assert(SAO_GetBuffer(o,&b,&n)==S_OK && n==32);
    assert(!SAO_Release(o));
    balanced();
#else
    assert(SAORS_AddRef(s)==2 && SAORS_Release(s)==1 && !stopped);
    ISpatialAudioObject *o2=activate(s,4);
    assert(!SAORS_Release(s) && clients==1 && buffers==1 && !destroyed);
    assert(SAO_GetBuffer(o,&b,&n)==SPTLAUDCLNT_E_RESOURCES_INVALIDATED && !b && !n);
    assert(!SAO_Release(o2) && !destroyed && !SAO_Release(o));
    balanced();
    s=make_stream(); reentrant=activate(s,2);
    assert(!SAORS_Release(s) && !reentrant && !buffers);
    balanced();
    s=make_stream();
    for (int i=1;i<=2;i++) {
        fail_at=i;
        assert(SAORS_ActivateSpatialAudioObject(s,2,&o)==E_OUTOFMEMORY);
    }
    struct run a={s,NULL,0}, d={s,NULL,0};
    pthread_t t;
    assert(!pthread_create(&t,NULL,activate_once,&a));
    activate_once(&d);
    assert(!pthread_join(t,NULL));
    assert((a.status==S_OK && d.status==SPTLAUDCLNT_E_OBJECT_ALREADY_ACTIVE) ||
           (d.status==S_OK && a.status==SPTLAUDCLNT_E_OBJECT_ALREADY_ACTIVE));
    assert(!SAO_Release(a.o?a.o:d.o)); assert(!SAORS_Release(s));
    balanced();
    for (int i=0; i<512; i++) {
        s=make_stream();
        struct run run={s,activate(s,2),0};
        begin(s);
        assert(!pthread_create(&t,NULL,sample,&run));
        assert(!SAORS_Release(s));
        assert(!pthread_join(t,NULL));
        assert(buffers==1);
        balanced();
    }
#endif
    return 0;
}
"""

with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / "test.c").write_text(harness)
    raw = (source / "spatialaudio.c").read_text()
    for experimental in (0, 1):
        actual = builder.spatial_source(raw) if experimental else raw
        if experimental:
            assert "obj->storage_refs = 1;" in actual
        (d / "methods.h").write_text(methods(actual))
        for sanitizer in (["address,undefined", "thread"] if platform.system() == "Darwin" else ["address,undefined"]):
            subprocess.run(["cc", "-std=c11", "-pthread", "-O1", "-g", "-fno-omit-frame-pointer",
                            "-fsanitize=" + sanitizer, "-fno-sanitize-recover=all",
                            "-DEXPERIMENT=" + str(experimental), "-iquote", str(wine / "include"),
                            "test.c", "-o", "test"], cwd=d, check=True)
            subprocess.run([d / "test"], cwd=d, check=True)
print("PASS: MMDevAPI stock control, updates, both release orders, callback re-entry, OOM, races and repeated close")

driver = (root / "build/ntdll-unix/audio_null_ios.c").read_text()
client = (source / "client.c").read_text()
assert "wine_unix_call(timer_loop, &params)" in client
assert "stream_release(This->stream, This->timer_thread)" in client
assert "IAudioClient_IsFormatSupported" in raw or "wine_unix_call(is_format_supported, &probe)" in raw
assert "HANDLE timer_thread;" in (source / "unixlib.h").read_text()
timer = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdatomic.h>
#include <pthread.h>
#include <string.h>
#include <unistd.h>
typedef int NTSTATUS, HRESULT;
typedef uint32_t UINT32;
typedef unsigned char BYTE;
typedef void *HANDLE;
typedef uint64_t stream_handle;
#define FALSE 0
#define STATUS_SUCCESS 0
#define AUDCLNT_E_NOT_INITIALIZED -1
#define S_OK 0
#define IOS_AUDIO_SAMPLE_RATE 48000
#define LOG_FN_CALL(n,s)
#define ios_audio_lead_ms() 0u
#define ios_audio_timer_thread_rt() ((void)0)
#define ios_stream_is_live(s) 1
#define ios_audio_io_auto_window(...) ((void)0)
#define mach_to_ns(t) (t)
#define ns_to_mach(t) (t)
static _Atomic uint64_t fake_clock;
#define mach_absolute_time() atomic_fetch_add(&fake_clock,11000000000ull)
#define mach_wait_until(t) ((void)0)
#define elapsed_frames(s) 0
static _Atomic int g_dev_suspended=1,g_io_auto_asked;
static struct { _Atomic uint64_t clamped; UINT32 rate; } g_dev;
static _Atomic int drains, signals;
static int order;
#define ios_stream_drain(s) ((void)atomic_fetch_add(&drains,1))
#define NtSetEvent(...) ((void)atomic_fetch_add(&signals,1))
#define NtWaitForSingleObject(h,a,b) do {assert(order++==0 && !pthread_join(*(pthread_t *)(h),NULL));} while(0)
#define NtClose(h) assert(order++==1)
#define ios_dev_detach(s) assert(order++==2)
#define ios_dev_stop_if_idle() assert(order++==3)
#define stream_unregister(s) assert(order++==4)
#define ios_audio_free_scratch(ptr,g) do {assert(order++==5);free(ptr);} while(0)
#define stream_from_handle(h) ((struct ios_stream *)(uintptr_t)(h))
""" + section(driver,"struct ios_stream {","/* ml739: one stream object per client") + section(
    driver,"struct timer_loop_params {","struct get_render_buffer_params {") + section(
    driver,"struct ios_timer_trace {","static void ios_timer_report(") + body(
    driver,"static void ios_timer_report(") + body(
    driver,"static NTSTATUS ios_timer_loop(void *args)") + body(driver,"static NTSTATUS ios_release_stream(void *args)") + r"""
static void *worker(void *p) {assert(!ios_timer_loop(p));return NULL;}
int main(void) {
    struct ios_stream *s=calloc(1,sizeof(*s));
    s->valid=1; s->started=1; s->ring=calloc(1,256); s->render_scratch=calloc(1,256);
    pthread_t thread;
    struct timer_loop_params args={(stream_handle)(uintptr_t)s};
    assert(!pthread_create(&thread,NULL,worker,&args));
    while (drains<65) usleep(1000);
    assert(!signals);
    s->event=&thread;
    while (!signals) usleep(1000);
    struct release_stream_params release={args.stream,&thread,-1};
    assert(!ios_release_stream(&release) && !release.result && order==6);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / "timer.c").write_text(timer)
    for sanitizer in (["address,undefined", "thread"] if platform.system() == "Darwin" else ["address,undefined"]):
        subprocess.run(["cc", "-std=gnu11", "-pthread", "-O2", "-fsanitize=" + sanitizer,
                        "-fno-sanitize-recover=all", "timer.c", "-o", "timer"], cwd=d, check=True)
        for enabled, trace in (("0", "0"), ("0", "yes"), ("0", "1"), ("1", "0"), ("1", "1")):
            run = subprocess.run([d / "timer"], capture_output=True, text=True, check=True, timeout=30,
                                 env=dict(os.environ, MADEIRA_AUDIO_SPATIAL_LIFETIME=enabled, MADEIRA_AUDIO_TIMER_TRACE=trace))
            if enabled == "1" or trace == "1":
                assert f"[bcd-spatial] timer enter id=1 lifetime_requested={enabled} live=1 " in run.stderr
                assert "[bcd-spatial] timer active" in run.stderr and "loops=64 eventless=64 beat10=63 signals=0" in run.stderr
                assert f"[bcd-spatial] timer exit id=1 lifetime_requested={enabled} live=0 " in run.stderr
                assert "signals=0" not in run.stderr.split("timer exit")[-1]
            else:
                assert "[bcd-spatial] timer " not in run.stderr
print("PASS: actual iOS timer drains without event, accepts a late event and joins before cleanup")

bridge = (root / "app/Madeira/WineProcessBridge.m").read_text()
assert 'unsetenv("MADEIRA_AUDIO_SPATIAL_LIFETIME")' in bridge
assert 'unsetenv("MADEIRA_AUDIO_TIMER_TRACE")' in bridge
workflow = (root / ".github/workflows/build-ipa.yml").read_text()
assert "check-spatial-audio-lifetime.py" in workflow and "build-spatial-audio.py --ipa" in workflow
if platform.system() == "Darwin":
    block = section(bridge, "/* BCD 2026-12-16. The spatial lifetime experiment", "/* End of spatial lifetime selection.")
    objc = r"""
#import <Foundation/Foundation.h>
#include <unistd.h>
#include <stdio.h>
int main(int argc, const char **argv) {
  @autoreleasepool {
    NSString *prefix=@(argv[1]), *bundlePath=@(argv[2]);
    BOOL use_arm64ec=atoi(argv[3]), has_i386_set=YES;
    NSFileManager *fm=[NSFileManager defaultManager];
""" + block + "  }\n}\n"
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "link.m").write_text(objc)
        subprocess.run(["cc", "-Werror", "-fobjc-arc", "-framework", "Foundation", "link.m", "-o", "link"],
                       cwd=d, check=True)
        app = d / "app"
        for use_ec in (0,1):
            farms = {"sysx64":"arm64ec", "sysaa64":"aarch64", "syswow64":"i386",
                     "system32":"arm64ec" if use_ec else "aarch64"}
            for key, fresh, mode in (("1","0","ok"),("0","0","ok"),("01","0","ok"),("1","1","ok"),
                                     ("1","0","missing"),("1","0","custom")):
                for farm, arch in farms.items():
                    path = d / "drive_c/windows" / farm
                    path.mkdir(exist_ok=True,parents=True)
                    base = app / (arch+"-windows")
                    base.mkdir(exist_ok=True,parents=True)
                    (base / "mmdevapi.dll").write_text(arch)
                    variant = base / builder.VARIANT
                    variant.unlink(missing_ok=True)
                    if mode!="missing":
                        variant.write_text(arch+"-spatial")
                    link = path / "mmdevapi.dll"
                    link.unlink(missing_ok=True)
                    if mode=="custom":
                        link.write_text("custom")
                    else:
                        link.symlink_to(base / "mmdevapi.dll")
                subprocess.run([d / "link",d,app,str(use_ec)],capture_output=True,check=True,
                               env=dict(os.environ,MADEIRA_AUDIO_SPATIAL_LIFETIME=key,MADEIRA_WIN64_FRESH=fresh))
                for farm, arch in farms.items():
                    expected = arch+"-spatial" if key=="1" and fresh=="0" and mode=="ok" else arch
                    assert (d / "drive_c/windows" / farm / "mmdevapi.dll").read_text() == (
                        "custom" if mode=="custom" else expected)
        print("PASS: both 64-bit routes, system32, WOW64, exact opt-in, missing variants and nonfarm files")
