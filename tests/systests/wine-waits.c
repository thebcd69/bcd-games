// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Standalone host probe. Run in a new, write-isolated test folder with no customer files.
// The default test measures waits. Use --calls to isolate individual API overhead.
// Build with <arch>-w64-mingw32-clang -O2 wine-waits.c -o probe.exe. Do not bundle.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { sample_count = 2048, skip_count = 128 };
static FILE *report;
static uint64_t clock_hz, delays[sample_count];
static HANDLE request, ready;
static LONG replies, apcs;

static void failed(unsigned line)
{
    DWORD error = GetLastError();
    if (report) fprintf(report, "FAIL line=%u win32=%lu\n", line, (unsigned long)error);
    ExitProcess(2);
}

#define MUST(x) do { if (!(x)) failed(__LINE__); } while(0)

static uint64_t now(void)
{
    LARGE_INTEGER q;
    MUST(QueryPerformanceCounter(&q));
    return (uint64_t)q.QuadPart;
}

static uint64_t nanos(uint64_t ticks)
{
    return (ticks * 1000000000ull + clock_hz / 2) / clock_hz;
}

static int order(const void *left, const void *right)
{
    uint64_t a=*(const uint64_t *)left, b=*(const uint64_t *)right;
    return (a>b)-(a<b);
}

static void summarize(const char *name)
{
    unsigned top = (sample_count + 99)/100, slow = 0;
    uint64_t sum=0, tail=0;
    qsort(delays, sample_count, sizeof(*delays), order);
    for (unsigned i=0; i<sample_count; ++i)
    {
        sum += delays[i];
        slow += nanos(delays[i]) >= 1000000;
        if (i >= sample_count-top) tail += delays[i];
    }
    fprintf(report, "%s n=%u p50=%llu p95=%llu p99=%llu tail=%llu mean=%llu max=%llu ge1ms=%u\n",
            name, sample_count, nanos(delays[sample_count/2]), nanos(delays[sample_count*95/100]),
            nanos(delays[sample_count*99/100]), nanos(tail)/top, nanos(sum)/sample_count,
            nanos(delays[sample_count-1]), slow);
}

static VOID CALLBACK notify(ULONG_PTR p)
{
    if (p == 33445) InterlockedIncrement(&apcs);
}

static void semantics(void)
{
    HANDLE a = CreateEventW(NULL,FALSE,FALSE,NULL), b = CreateSemaphoreW(NULL,0,2,NULL);
    HANDLE m = CreateEventW(NULL,TRUE,FALSE,NULL), dup = NULL;
    HANDLE set[2] = {a,b};
    LONG prev=-1;
    InterlockedExchange(&apcs,0);
    MUST(a && b && m);
    MUST(SetEvent(a) && SetEvent(a));
    MUST(WaitForMultipleObjects(2,set,TRUE,0)==WAIT_TIMEOUT);
    MUST(WaitForSingleObject(a,0)==WAIT_OBJECT_0);
    MUST(WaitForSingleObject(a,0)==WAIT_TIMEOUT);
    MUST(ReleaseSemaphore(b,2,&prev) && prev==0);
    MUST(!ReleaseSemaphore(b,1,NULL) && GetLastError()==ERROR_TOO_MANY_POSTS);
    MUST(WaitForMultipleObjects(2,set,TRUE,0)==WAIT_TIMEOUT);
    MUST(SetEvent(a));
    MUST(WaitForMultipleObjects(2,set,TRUE,1000)==WAIT_OBJECT_0);
    MUST(WaitForMultipleObjects(2,set,FALSE,0)==WAIT_OBJECT_0+1);
    MUST(WaitForSingleObject(b,0)==WAIT_TIMEOUT);
    MUST(DuplicateHandle(GetCurrentProcess(),m,GetCurrentProcess(),&dup,0,FALSE,DUPLICATE_SAME_ACCESS));
    MUST(SetEvent(m));
    MUST(WaitForSingleObject(m,0)==WAIT_OBJECT_0);
    MUST(WaitForSingleObject(dup,0)==WAIT_OBJECT_0);
    MUST(ResetEvent(dup));
    MUST(WaitForSingleObject(m,0)==WAIT_TIMEOUT);
    MUST(QueueUserAPC(notify,GetCurrentThread(),33445)!=0);
    MUST(WaitForSingleObject(m,0)==WAIT_TIMEOUT && apcs==0);
    MUST(WaitForSingleObjectEx(m,1000,TRUE)==WAIT_IO_COMPLETION && apcs==1);
    MUST(WaitForSingleObjectEx(m,2,TRUE)==WAIT_TIMEOUT);
    MUST(CloseHandle(dup) && CloseHandle(m) && CloseHandle(b) && CloseHandle(a));
    fprintf(report,"PASS WaitAll, WaitAny, APC, manual and auto events, duplicates, semaphore limit\n");
}

static HANDLE object(int semaphore)
{
    HANDLE h = semaphore ? CreateSemaphoreW(NULL,0,1,NULL) : CreateEventW(NULL,FALSE,FALSE,NULL);
    MUST(h != NULL);
    return h;
}

static void signal_one(HANDLE h, int semaphore)
{
    if (semaphore) MUST(ReleaseSemaphore(h,1,NULL));
    else MUST(SetEvent(h));
}

static DWORD WINAPI respond(void *arg)
{
    int sem = (int)(UINT_PTR)arg;
    for (int i=-skip_count; i<sample_count; ++i)
    {
        MUST(WaitForSingleObject(request,5000)==WAIT_OBJECT_0);
        InterlockedIncrement(&replies);
        signal_one(ready,sem);
    }
    return 0;
}

static void roundtrip(int sem)
{
    DWORD code;
    request=object(sem); ready=object(sem); replies=0;
    HANDLE peer = CreateThread(NULL,0,respond,(void *)(UINT_PTR)sem,0,NULL);
    MUST(peer);
    for (int i=-skip_count; i<sample_count; ++i)
    {
        uint64_t start=now();
        signal_one(request,sem);
        MUST(WaitForSingleObject(ready,5000)==WAIT_OBJECT_0);
        uint64_t delta=now()-start;
        MUST(InterlockedCompareExchange(&replies,0,0)==i+skip_count+1);
        if(i>=0) delays[i]=delta;
    }
    MUST(WaitForSingleObject(peer,5000)==WAIT_OBJECT_0);
    MUST(GetExitCodeThread(peer,&code) && code==0);
    MUST(CloseHandle(peer) && CloseHandle(request) && CloseHandle(ready));
    summarize(sem?"sem_2thread":"event_2thread");
}

static void single(int sem)
{
    HANDLE h=object(sem);
    for (int i=-skip_count; i<sample_count; ++i)
    {
        uint64_t start=now();
        signal_one(h,sem);
        MUST(WaitForSingleObject(h,0)==WAIT_OBJECT_0);
        MUST(WaitForSingleObject(h,0)==WAIT_TIMEOUT);
        if(i>=0)delays[i]=now()-start;
    }
    MUST(CloseHandle(h));
    summarize(sem?"sem_poll":"event_poll");
}

static void measure_calls(void)
{
    volatile uint64_t sink=0;
    HANDLE h = CreateEventW(NULL,TRUE,TRUE,NULL);
    const unsigned count=16384;
    MUST(h);
#define MEASURE(label, expression) do { \
    for (unsigned pass=0; pass<3; ++pass) { \
        uint64_t start=now(); \
        for (unsigned i=0; i<count; ++i) sink += (expression); \
        uint64_t elapsed=now()-start; \
        fprintf(report,"time %-15s %llu ns/call q=%llu\n", #label, nanos(elapsed)/count, sink); \
    } \
} while(0)
    MEASURE(bare,i);
    MEASURE(tick,GetTickCount());
    MEASURE(gettid,GetCurrentThreadId());
    MEASURE(qpc,now());
    MEASURE(wait0,WaitForSingleObject(h,0));
    MEASURE(set,SetEvent(h));
    MEASURE(reset,ResetEvent(h));
    MEASURE(clear0,WaitForSingleObject(h,0));
    MEASURE(yield,SwitchToThread());
#undef MEASURE
    MUST(CloseHandle(h));
}

int main(int argc, char **argv)
{
    LARGE_INTEGER q;
    if (argc > 2 || (argc==2 && strcmp(argv[1],"--calls"))) return 2;
    report=fopen("waits.txt","wbx");
    if (!report) return 1;
    setvbuf(report,NULL,_IONBF,0);
    MUST(QueryPerformanceFrequency(&q));
    MUST(q.QuadPart>0);
    clock_hz=(uint64_t)q.QuadPart;
    fprintf(report,"QPC %llu ns/operation in following lines\n",clock_hz);
    semantics();
    if (argc==2) measure_calls();
    else
    {
        single(0);
        roundtrip(0);
        single(1);
        roundtrip(1);
    }
    semantics();
    fprintf(report,"PASS all timings and postconditions\n");
    return fclose(report)!=0;
}
