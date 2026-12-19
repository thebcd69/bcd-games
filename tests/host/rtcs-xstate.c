/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <stdarg.h>
#include "ntstatus.h"
#define WIN32_NO_STATUS
#include "windef.h"
#include "winbase.h"
#include "winternl.h"
#include "dlls/ntdll/unwind.h"

static ULONG64 active;
ULONG64 WINAPI RtlGetEnabledExtendedFeatures(ULONG64 mask) { return active & mask; }
int main(void) {
    ARM64_NT_CONTEXT in = {0}, out = {0};
    in.ContextFlags = CONTEXT_ARM64_FULL | 0x40;
    for (unsigned i = 0; i < sizeof(in.V); ++i) ((unsigned char*)in.V)[i] = (unsigned char)(i * 17 + 1);
    unsigned char zeros[sizeof(in.V) / 2] = {0};
    _Static_assert(sizeof(in.V) == 512, "32 vectors");
#if VERSION == 11
    ARM64EC_NT_CONTEXT ec = {0};
    context_arm_to_x64(&ec, &in);
    context_x64_to_arm(&out, &ec);
    assert(!memcmp(out.V,in.V,256));
    assert(!memcmp(out.V + 16,zeros,256));
    puts("11.4: lower 16 vectors preserved, upper 16 zeroed");
#else
    struct {
        ARM64EC_NT_CONTEXT c;
        CONTEXT_EX c_ex;
        char storage[sizeof(XSTATE) + 64];
    } ec = {0};
    XSTATE *xs = (XSTATE*)(((uintptr_t)ec.storage + 63) & ~(uintptr_t)63);
    ec.c_ex.XState.Offset = (char *)xs - (char *)&ec.c_ex;
    ec.c_ex.XState.Length = sizeof(*xs);
    for (unsigned enabled=0; enabled < 2; ++enabled) {
        active = enabled ? XSTATE_MASK_AVX : 0;
        xs->Mask = XSTATE_MASK_AVX & RtlGetEnabledExtendedFeatures(XSTATE_MASK_AVX);
        context_arm_to_x64(&ec.c, &in, CONTEXT_AMD64_FULL | CONTEXT_AMD64_XSTATE);
        assert(!context_x64_to_arm(&out, &ec.c));
        assert(!memcmp(out.V,in.V,256));
        assert(!memcmp(out.V + 16, enabled ? (void*)(in.V + 16) : (void*)zeros, 256));
    }
    ec.c_ex.XState.Length = sizeof(XSAVE_AREA_HEADER);
    assert(context_x64_to_arm(&out, &ec.c)==STATUS_BUFFER_OVERFLOW);
    assert(!memcmp(out.V + 16,zeros,256));
    ec.c_ex.XState.Length = sizeof(*xs)+1;
    assert(context_x64_to_arm(&out, &ec.c)==STATUS_INVALID_PARAMETER);
    puts("12 RC2: upper 16 survive when AVX mask is enabled, zero without it. Short and long XSTATE rejected.");
#endif
    return 0;
}
