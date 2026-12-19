/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 *
 * Stand-alone x64 diagnostic for the ARM64EC translator, never bundled.
 * Build with x86_64-w64-mingw32-clang -O2 -Wall -Wextra -Werror -mno-avx
 * tests/x64/fex-avx-high.c -o fex-avx-high.exe
 * Run in an empty test prefix on the probe and 1 builds separately.
 * Compare [avx-high] packed-lo/hi with the VEH and resume results.
 * Repeat with MADEIRA_FEX_AVX=1 and 2. Without AVX expect exit 77.
 * Pass --nested for an additional fault inside the handler.
 */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <cpuid.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct pattern { uint64_t q[4]; };
static const struct pattern full = {{0x1122334455667788ULL, 0x99aabbccddeeff00ULL,
                                      0x13579bdf2468ace0ULL, 0xfedcba9876543210ULL}};
static const uint64_t changed[] = {0x1020304050607080ULL, 0x8877665544332211ULL};
static void *page;
static int nested;
static struct result {
    int seen, low, xstate, high, changed;
    unsigned avx_mask, avx_bytes;
    struct pattern resumed;
} results[6];

/* The first faulting load must follow the register write in the SAME block.
 * Use a separate VEX.128 path, with no branch between write and fault. */
extern void probe_full(const void *, const void *, void *, unsigned);
extern void probe_zero(const void *, const void *, void *, unsigned);
extern void control(const void *, void *);
extern const char fault_full[], resume_full[], fault_zero[], resume_zero[];

__asm__(
    ".text\n"
    "control:\n"
    "vmovdqu (%rcx), %ymm0\n"
    "vmovdqu %ymm0, (%rdx)\n"
    "vzeroupper\n"
    "ret\n"
    "probe_full:\n"
    "movabs $0x424344594d4d3031, %r10\n"
    "mov %r9d, %r11d\n"
    "vmovdqu (%rcx), %ymm0\n"
    "fault_full:\n"
    "vmovdqu (%rdx), %ymm0\n"
    "resume_full:\n"
    "vmovdqu %ymm0, (%r8)\n"
    "vzeroupper\n"
    "ret\n"
    "probe_zero:\n"
    "movabs $0x424344594d4d3031, %r10\n"
    "mov %r9d, %r11d\n"
    "vmovdqu (%rcx), %ymm0\n"
    "vmovdqu %xmm0, %xmm0\n"
    "fault_zero:\n"
    "vmovdqu (%rdx), %ymm0\n"
    "resume_zero:\n"
    "vmovdqu %ymm0, (%r8)\n"
    "vzeroupper\n"
    "ret\n");

static LONG CALLBACK observe(EXCEPTION_POINTERS *ex)
{
    EXCEPTION_RECORD *rec = ex->ExceptionRecord;
    CONTEXT *ctx = ex->ContextRecord;
    if (rec->ExceptionCode != EXCEPTION_ACCESS_VIOLATION || rec->NumberParameters < 2 ||
        rec->ExceptionInformation[0] != 0 || rec->ExceptionInformation[1] != (ULONG_PTR)page ||
        ctx->R10 != 0x424344594d4d3031ULL || ctx->R11 < 1 || ctx->R11 > 4)
        return EXCEPTION_CONTINUE_SEARCH;
    unsigned n = (unsigned)ctx->R11;
    if (ctx->Rip != (uintptr_t)(n == 2 ? fault_zero : fault_full) || (nested && n != 1))
        return EXCEPTION_CONTINUE_SEARCH;

    struct result *r = &results[nested ? 5 : n];
    ++r->seen;
    r->low = (ctx->ContextFlags & CONTEXT_FLOATING_POINT) == CONTEXT_FLOATING_POINT &&
             !memcmp(&ctx->FltSave.XmmRegisters[0], full.q, 16);
    DWORD64 mask = 0;
    if ((ctx->ContextFlags & CONTEXT_XSTATE) == CONTEXT_XSTATE && GetXStateFeaturesMask(ctx, &mask)) {
        DWORD length = 0;
        void *hi = LocateXStateFeature(ctx, XSTATE_AVX, &length);
        r->avx_mask = !!(mask & XSTATE_MASK_AVX);
        r->avx_bytes = length;
        if (hi && length >= 16) {
            const uint64_t zeros[2] = {0};
            r->xstate = 1;
            /* A component in its architectural initial state can be absent. */
            r->high = (mask & XSTATE_MASK_AVX) ? !memcmp(hi, n == 2 ? zeros : full.q + 2, 16) : (n == 2);
            if (n == 3 && SetXStateFeaturesMask(ctx, mask | XSTATE_MASK_AVX)) {
                memcpy(hi, changed, 16);
                r->changed = 1;
            }
        }
    }
    if (n == 4) {
        nested = 1;
        probe_full(&full, page, &results[5].resumed, 1);
        nested = 0;
    }
    ctx->Rip = (uintptr_t)(n == 2 ? resume_zero : resume_full);
    /* A handler's own YMM use must not become the restored guest state. */
    __asm__ volatile("vxorps %%ymm0, %%ymm0, %%ymm0" ::: "xmm0");
    return EXCEPTION_CONTINUE_EXECUTION;
}

int main(int argc, char **argv)
{
    unsigned a, b, c, d;
    if (!__get_cpuid(1, &a, &b, &c, &d) ||
        (c & (bit_AVX | bit_OSXSAVE)) != (bit_AVX | bit_OSXSAVE)) {
        puts("[avx-high] SKIP AVX or OSXSAVE unavailable");
        return 77;
    }
    __asm__ volatile("xgetbv" : "=a"(a), "=d"(d) : "c"(0));
    if ((a & 6) != 6) {
        puts("[avx-high] SKIP XCR0 has no AVX state");
        return 77;
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    struct pattern copy = {0};
    control(&full, &copy);
    if (memcmp(&copy, &full, sizeof(copy))) {
        puts("[avx-high] FAIL no-fault copy");
        return 1;
    }
    printf("[avx-high] no-fault=ok avx2=%d\n", __get_cpuid_count(7, 0, &a, &b, &c, &d) && (b & bit_AVX2));
    page = VirtualAlloc(NULL, 65536, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS);
    if (!page) return 2;
    void *handler = AddVectoredExceptionHandler(1, observe);
    if (!handler) {
        VirtualFree(page, 0, MEM_RELEASE);
        return 2;
    }
    unsigned last = argc == 2 && !strcmp(argv[1], "--nested") ? 5 : 3;
    int failed = 0;
    for (unsigned n = 1; n <= last; ++n) {
        struct result *r = &results[n];
        if (n != 5) (n == 2 ? probe_zero : probe_full)(&full, page, &r->resumed, n);
        struct pattern expected = full;
        if (n == 2) memset(expected.q + 2, 0, 16);
        if (n == 3) memcpy(expected.q + 2, changed, 16);
        int resumed = !memcmp(&r->resumed, &expected, sizeof(expected));
        printf("[avx-high] case=%u veh=%d low=%d xstate=%d high=%d changed=%d resume=%d avx-mask=%u avx-bytes=%u\n",
               n, r->seen, r->low, r->xstate, r->high, r->changed, resumed, r->avx_mask, r->avx_bytes);
        failed |= r->seen != 1 || !r->low || !r->xstate || !r->high || (n == 3 && !r->changed) || !resumed;
    }
    RemoveVectoredExceptionHandler(handler);
    VirtualFree(page, 0, MEM_RELEASE);
    return failed;
}
