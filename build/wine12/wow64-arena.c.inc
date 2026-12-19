/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 * Applied only to a disposable copy of rpmalloc during the Wine 12 build.
 */
#if defined(__aarch64__) && !defined(__arm64ec__) && !defined(_M_ARM64EC)
	/* Modified by BCD 2026-12-17. Wine 12 experimental WoW64.
	 * A displaced 16 GiB reservation on a wide host can straddle 512 GiB.
	 * With no band, retain the original last resort. If even the first
	 * 64 KiB probe landed inside the clipped reservation, the selector
	 * can also succeed but strand all later users in a tiny prefix.
	 * Validate 1 GiB entirely in the omitted tail before handing the
	 * published range to all three allocators. Leave other bands alone. */
	const uintptr_t split = 0x8000000000ULL;
	const int clipped = ios_fex_band_base == 0x7c00000000ULL &&
	                    ios_fex_band_end == split - 1 &&
	                    bcd_wow_first_probe > ios_fex_band_base &&
	                    bcd_wow_first_probe < split;
	if (!ios_fex_band_base || clipped) {
		HMODULE nt = GetModuleHandleW(L"ntdll.dll");
		const uintptr_t* lo = nt ? (const uintptr_t*)(void*)GetProcAddress(nt, "ios_fex_arena_base") : NULL;
		const uintptr_t* hi = nt ? (const uintptr_t*)(void*)GetProcAddress(nt, "ios_fex_arena_end") : NULL;
		const uintptr_t base = lo ? *lo : 0;
		const uintptr_t end = hi ? *hi : 0;
		const uintptr_t floor = clipped ? split : base;
		if ((clipped ? (base > ios_fex_band_base && bcd_wow_first_probe >= base)
		             : (base > 0x7fc0000000ULL && base < split)) &&
		    end > floor && end - floor >= 0x40000000 &&
		    end > base &&
		    end - base == 0x400000000ULL && !(base & 0xffff) &&
		    end - 1 <= (uintptr_t)si.lpMaximumApplicationAddress) {
			MEM_ADDRESS_REQUIREMENTS req;
			MEM_EXTENDED_PARAMETER param;
			void* probe;
			memset(&req, 0, sizeof(req));
			memset(&param, 0, sizeof(param));
			req.Alignment = 0x10000;
			req.LowestStartingAddress = (PVOID)floor;
			req.HighestEndingAddress = (PVOID)(end - 1);
			param.Type = MemExtendedParameterAddressRequirements;
			param.Pointer = &req;
			probe = valloc2(GetCurrentProcess(), 0, 0x40000000, MEM_RESERVE, PAGE_NOACCESS, &param, 1);
			if (probe) {
				uintptr_t got = (uintptr_t)probe;
				if (VirtualFree(probe, 0, MEM_RELEASE) && got >= floor && got <= end - 0x40000000 &&
				    !(got & 0xffff)) {
					ios_fex_band_base = base;
					ios_fex_band_end = end - 1;
					i = ios_va_cat(buf, 0, clipped ?
					    "[va-profile] bcd12 verified the full WoW64 arena with a 1 GiB tail reservation\n" :
					    "[va-profile] bcd12 verified the relocated WoW64 arena with a 1 GiB reservation\n");
					ios_va_emit(buf, i);
				}
			}
		}
	}
#endif
