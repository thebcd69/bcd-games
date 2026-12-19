/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 *
 * Independent x64 test for the low lanes of Wine 12's split ARM64EC
 * contexts. No AVX required. Never packaged. Pass no arguments.
 */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct reg { uint64_t lane[2]; };
struct pattern { struct reg vec[3]; };
static const struct pattern test = {{{{1, 2}}, {{3, 4}}, {{5, 6}}}};
static const struct reg replace = {{0x123456789abcdef0ull, 0x1122334455667788ull}};
static void *page;
static unsigned count, read_ok, changed;
extern void verify(const void *, const void *, void *, unsigned);
extern char fault[], resume[];

__asm__(
    ".text\n"
    "verify:\n"
    ".seh_proc verify\n"
    "sub $40, %rsp\n"
    ".seh_stackalloc 40\n"
    "movdqu %xmm6, 0(%rsp)\n"
    ".seh_savexmm %xmm6, 0\n"
    "movdqu %xmm15, 16(%rsp)\n"
    ".seh_savexmm %xmm15, 16\n"
    ".seh_endprologue\n"
    "movdqu (%rcx), %xmm0\n"
    "movdqu 16(%rcx), %xmm6\n"
    "movdqu 32(%rcx), %xmm15\n"
    "fault:\n"
    "movdqu (%rdx), %xmm0\n"
    "resume:\n"
    "movdqu %xmm0, (%r8)\n"
    "movdqu %xmm6, 16(%r8)\n"
    "movdqu %xmm15, 32(%r8)\n"
    "movdqu 0(%rsp), %xmm6\n"
    "movdqu 16(%rsp), %xmm15\n"
    "add $40, %rsp\n"
    "ret\n"
    ".seh_endproc\n");

static LONG CALLBACK observe(EXCEPTION_POINTERS *ex)
{
    CONTEXT *ctx = ex->ContextRecord;
    const EXCEPTION_RECORD *rec = ex->ExceptionRecord;
    if (ctx->Rip != (uintptr_t)fault || rec->ExceptionCode != EXCEPTION_ACCESS_VIOLATION ||
        rec->NumberParameters < 2 || rec->ExceptionInformation[0] != 0 ||
        rec->ExceptionInformation[1] != (ULONG_PTR)page)
        return EXCEPTION_CONTINUE_SEARCH;
    ++count;
    if ((ctx->ContextFlags & CONTEXT_FLOATING_POINT) == CONTEXT_FLOATING_POINT &&
        !memcmp(&ctx->Xmm0, &test.vec[0], 16) && !memcmp(&ctx->Xmm6, &test.vec[1], 16) &&
        !memcmp(&ctx->Xmm15, &test.vec[2], 16)) ++read_ok;
    if (ctx->R9 == 1) {
        memcpy(&ctx->Xmm15, &replace, 16);
        ++changed;
    }
    ctx->Rip = (uintptr_t)resume;
    __asm__ volatile("pxor %%xmm0, %%xmm0" ::: "xmm0");
    return EXCEPTION_CONTINUE_EXECUTION;
}

int main(void)
{
#ifdef BCD_PRIVATE_TEST_FILE
    if (!freopen("probe.txt", "wb", stdout)) return 4;
#endif
    setvbuf(stdout, NULL, _IONBF, 0);
    page = VirtualAlloc(NULL, 65536, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS);
    if (!page) return 2;
    void *handler = AddVectoredExceptionHandler(1, observe);
    if (!handler) {
        VirtualFree(page, 0, MEM_RELEASE);
        return 3;
    }
    unsigned restored = 0;
    for (unsigned j = 0; j < 16; ++j) {
        struct pattern out = {0}, expected = test;
        if (j & 1) expected.vec[2] = replace;
        verify(&test, page, &out, j & 1);
        if (!memcmp(&expected, &out, sizeof(out))) ++restored;
    }
    RemoveVectoredExceptionHandler(handler);
    VirtualFree(page, 0, MEM_RELEASE);
    printf("[xmm-context] count=%u low=%u edited=%u resume=%u\n", count, read_ok, changed, restored);
    return count != 16 || read_ok != 16 || changed != 8 || restored != 16;
}
