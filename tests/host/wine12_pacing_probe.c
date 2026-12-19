// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Synthetic Win32 operations in an empty, throwaway game folder. No renderer,
// intentional frame cap, Steam login, customer files or measured game FPS.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { warm = 256, samples = 4096, block = 64 * 1024, blocks = 128, readers = 4 };
static LARGE_INTEGER frequency;
static uint64_t elapsed[samples * readers];
static FILE *report;
static HANDLE request, response;
static volatile LONG shuttles;
static unsigned char source[block], dest[block];

static void fail(int line) {
    DWORD code = GetLastError();
    if (report) fprintf(report, "failed line=%d error=%lu\n", line, (unsigned long)code);
    ExitProcess(1);
}
#define CHECK(x) do { if (!(x)) fail(__LINE__); } while (0)
static uint64_t timestamp(void) {
    LARGE_INTEGER t;
    CHECK(QueryPerformanceCounter(&t));
    return (uint64_t)t.QuadPart;
}
static uint64_t ns(uint64_t ticks) {
    return (ticks * 1000000000ull + (uint64_t)frequency.QuadPart / 2) / (uint64_t)frequency.QuadPart;
}
static int cmp(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}
static void stats(const char *label, unsigned n) {
    uint64_t total = 0;
    unsigned i, slow = 0;
    for (i = 0; i < n; ++i) {
        total += elapsed[i];
        if (ns(elapsed[i]) >= 1000000) ++slow;
    }
    qsort(elapsed, n, sizeof(*elapsed), cmp);
#define P(q) ((unsigned long long)ns(elapsed[((q) * n + 999) / 1000 - 1]))
    fprintf(report, "%s n=%u median_ns=%llu p90_ns=%llu p99_ns=%llu p999_ns=%llu worst_ns=%llu mean_ns=%llu ge1ms=%u\n",
            label, n, P(500), P(900), P(990), P(999), P(1000),
            (unsigned long long)(ns(total) / n), slow);
#undef P
}
static DWORD WINAPI shuttle(void *unused) {
    unsigned i;
    (void)unused;
    for (i = 0; i < samples + warm; ++i) {
        if (WaitForSingleObject(request, 10000) != WAIT_OBJECT_0) return 1;
        InterlockedIncrement(&shuttles);
        if (!SetEvent(response)) return 2;
    }
    return 0;
}
static void switch_test(void) {
    HANDLE peer;
    DWORD status;
    request = CreateEventW(NULL, FALSE, FALSE, NULL);
    response = CreateEventW(NULL, FALSE, FALSE, NULL);
    CHECK(request && response);
    peer = CreateThread(NULL, 0, shuttle, NULL, 0, NULL);
    CHECK(peer);
    for (int i = -warm; i < samples; ++i) {
        uint64_t start = timestamp();
        CHECK(SetEvent(request));
        CHECK(WaitForSingleObject(response, 10000) == WAIT_OBJECT_0);
        uint64_t ticks = timestamp() - start;
        if (i >= 0) elapsed[i] = ticks;
    }
    CHECK(WaitForSingleObject(peer, 10000) == WAIT_OBJECT_0);
    CHECK(GetExitCodeThread(peer, &status) && !status && shuttles == samples + warm);
    CHECK(CloseHandle(peer) && CloseHandle(request) && CloseHandle(response));
    stats("two_thread_roundtrip", samples);
}
static void create_test(void) {
    for (int i = -warm; i < samples; ++i) {
        uint64_t start = timestamp();
        HANDLE e = CreateEventW(NULL, FALSE, FALSE, NULL);
        CHECK(e && CloseHandle(e));
        uint64_t ticks = timestamp() - start;
        if (i >= 0) elapsed[i] = ticks;
    }
    stats("event_create_close", samples);
}
static void stream_test(void) {
    DWORD done;
    LARGE_INTEGER zero = {0};
    HANDLE file = CreateFileW(L"streaming-fixture.tmp", GENERIC_READ | GENERIC_WRITE, 0, NULL,
                              CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, NULL);
    CHECK(file != INVALID_HANDLE_VALUE);
    for (unsigned i = 0; i < block; ++i) source[i] = (unsigned char)(i * 31 + 7);
    for (int i = 0; i < blocks; ++i) {
        source[0] = (unsigned char)i;
        CHECK(WriteFile(file, source, block, &done, NULL) && done == block);
    }
    for (int i = -warm; i < samples; ++i) {
        unsigned index = (i + warm) % blocks;
        if (!index) CHECK(SetFilePointerEx(file, zero, NULL, FILE_BEGIN));
        uint64_t start = timestamp();
        CHECK(ReadFile(file, dest, block, &done, NULL));
        uint64_t ticks = timestamp() - start;
        CHECK(done == block && dest[0] == index && dest[block - 1] == source[block - 1]);
        if (i >= 0) elapsed[i] = ticks;
    }
    CHECK(CloseHandle(file));
    stats("cached_read64k", samples);
}
static HANDLE prepared[readers], begin_stream;
static unsigned char destinations[readers][block];
static DWORD WINAPI read_worker(void *param) {
    unsigned id = (unsigned)(uintptr_t)param;
    unsigned char *out = destinations[id];
    WCHAR path[] = L"parallel-0.fixture";
    path[9] = (WCHAR)('0' + id);
    HANDLE file = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, NULL,
                              CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, NULL);
    CHECK(file != INVALID_HANDLE_VALUE);
    DWORD done;
    LARGE_INTEGER zero = {0};
    for (int i = 0; i < blocks; ++i) {
        out[0] = (unsigned char)(i + id);
        out[block - 1] = (unsigned char)(i ^ 0x5a);
        CHECK(WriteFile(file, out, block, &done, NULL) && done == block);
    }
    for (int i = -warm; i < samples; ++i) {
        if (!i) {
            CHECK(SetEvent(prepared[id]));
            CHECK(WaitForSingleObject(begin_stream, 10000) == WAIT_OBJECT_0);
        }
        unsigned index = (i + warm) % blocks;
        if (!index) CHECK(SetFilePointerEx(file, zero, NULL, FILE_BEGIN));
        uint64_t start = timestamp();
        CHECK(ReadFile(file, out, block, &done, NULL));
        uint64_t ticks = timestamp() - start;
        CHECK(done == block && out[0] == index + id && out[block - 1] == (index ^ 0x5a));
        if (i >= 0) elapsed[id * samples + i] = ticks;
    }
    CHECK(CloseHandle(file));
    return 0;
}
static void parallel_test(void) {
    HANDLE jobs[readers];
    begin_stream = CreateEventW(NULL, TRUE, FALSE, NULL);
    CHECK(begin_stream);
    for (unsigned i = 0; i < readers; ++i) {
        prepared[i] = CreateEventW(NULL, TRUE, FALSE, NULL);
        CHECK(prepared[i]);
        jobs[i] = CreateThread(NULL, 0, read_worker, (void *)(uintptr_t)i, 0, NULL);
        CHECK(jobs[i]);
    }
    CHECK(WaitForMultipleObjects(readers, prepared, TRUE, 20000) == WAIT_OBJECT_0);
    uint64_t start = timestamp();
    CHECK(SetEvent(begin_stream));
    CHECK(WaitForMultipleObjects(readers, jobs, TRUE, 30000) == WAIT_OBJECT_0);
    fprintf(report, "parallel_wall_ns=%llu\n", (unsigned long long)ns(timestamp() - start));
    for (unsigned i = 0; i < readers; ++i) {
        DWORD code;
        CHECK(GetExitCodeThread(jobs[i], &code) && !code);
        CHECK(CloseHandle(prepared[i]) && CloseHandle(jobs[i]));
    }
    CHECK(CloseHandle(begin_stream));
    stats("parallel_read64k", samples * readers);
}
int main(void) {
    report = fopen("bench.txt", "wb");
    if (!report) return 1;
    setvbuf(report, NULL, _IONBF, 0);
    CHECK(QueryPerformanceFrequency(&frequency) && frequency.QuadPart > 0);
    fprintf(report, "qpc_hz=%llu warmup=%d\n", (unsigned long long)frequency.QuadPart, warm);
    stream_test();
    create_test();
    switch_test();
    parallel_test();
    fputs("PASS synthetic timings\n", report);
    return fclose(report) != 0;
}
