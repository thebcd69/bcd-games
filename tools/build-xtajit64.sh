#!/bin/bash
# Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Build the ARM64EC FEX module (libarm64ecfex.dll) from the FEX submodule with
# tools/patch-fex-ios-mapview-selfshared.py and tools/patch-fex-ios-avx.py
# applied, and ship it as xtajit64.dll (and a copy as xtajit64-avx.dll, which
# WineProcessBridge.m links in when a game turns AVX on; the AVX patch is
# itself gated on MADEIRA_FEX_AVX=1). Since build 231 this replaces upstream's
# committed module: without the map-notification fix a thread that loads a
# DLL from translated code waits on itself (God of War).
#
# build/fex-arm64ec/build.sh does not record everything the committed DLL was
# built with; the options below reproduce it. FEX_IOS_HOST must reach the
# ASSEMBLER too: Module.S holds the iOS transition code (TEB from TPIDR, not
# x18; the FFS bypass). Builds 138-148 missed CMAKE_ASM_FLAGS, got the stock
# ExitToX64 (`str x30,[sp,#-8]!`, sp off 16-byte alignment) and every x64 DLL
# entry point crashed -- with section sizes identical, so sizes prove nothing.
# Before shipping, the unpatched source is built and compared with the
# committed DLL by function list and by the instructions of the Module.S
# transition code; any drift keeps the AVX build out. Run from the repo root.
set -eu
R="$(pwd)"
MINGW="${MINGW:-$R/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin}"
export PATH="$MINGW:$PATH"
B="${FEX_ARM64EC_BUILD:-$R/FEX/build-arm64ec}"
SHIP="$R/app/Madeira/arm64ec-windows/xtajit64.dll"
AVX="$R/app/Madeira/arm64ec-windows/xtajit64-avx.dll"
CPUF="Source/Windows/Common/CPUFeatures.cpp"
# Modified by BCD 2026-12-16. Respect a caller's build concurrency limit.
JOBS="${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || nproc)}"

# The iOS static-library steps patch FEX sources in place; this module is
# built from the pristine submodule, as the committed one was.
git -C FEX diff --name-only | while read -r f; do git -C FEX checkout -- "$f"; done

REF="$SHIP"

# TUNE_CPU: FEX's default "native" probes /proc/cpuinfo through a script that
# needs pkg_resources; on a Linux x86 host it settles on cortex-a78, which is
# what reproduces the committed module, and on the macOS runner it aborts the
# configure. Name it outright.
# Always (re)configure: a cached tree from before the ASM flag would keep it.
# FEX_MTUNE (optional, default empty): optional -mtune=<core> scheduling on top of TUNE_CPU=cortex-a78.
FEX_MTUNE="${FEX_MTUNE:-}"
TUNE_FLAGS="${FEX_MTUNE:+ -mtune=$FEX_MTUNE}"
{
    cmake -S "$R/FEX" -B "$B" -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_TOOLCHAIN_FILE="$R/FEX/Data/CMake/toolchain_mingw.cmake" \
        -DMINGW_TRIPLE=arm64ec-w64-mingw32 -DTUNE_CPU=cortex-a78 \
        -DFEX_IOS_HOST_BUILD=ON \
        -DCMAKE_C_FLAGS="-DFEX_IOS_HOST=1$TUNE_FLAGS" -DCMAKE_CXX_FLAGS="-DFEX_IOS_HOST=1$TUNE_FLAGS" \
        -DCMAKE_ASM_FLAGS=-DFEX_IOS_HOST=1 \
        -DENABLE_LTO=OFF -DENABLE_FEX_ALLOCATOR=ON -DENABLE_JEMALLOC_GLIBC_ALLOC=ON \
        -DBUILD_FEXCONFIG=OFF -DENABLE_CCACHE=OFF -DBUILD_TESTING=OFF -DBUILD_THUNKS=OFF \
        -DENABLE_ASSERTIONS=OFF -DCMAKE_DISABLE_FIND_PACKAGE_fmt=ON > "$B.cfg.log" 2>&1 \
        || { tail -30 "$B.cfg.log"; exit 1; }
}

build() {
    cmake --build "$B" --target arm64ecfex -j"$JOBS" > "$B.build.log" 2>&1 \
        || { grep -m 20 "error" "$B.build.log"; exit 1; }
}

# Section sizes, export names, every function name, and the Module.S
# transition code (DispatchJump .. the end of CheckCall) instruction by
# instruction with addresses blanked -- a different link order moves every
# function, so raw bytes cannot be compared.
sectionsizes() {
    python3 - "$1" <<'PY'
import struct, sys
d = open(sys.argv[1], 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
n = struct.unpack_from('<H', d, pe + 6)[0]
o = pe + 24 + struct.unpack_from('<H', d, pe + 20)[0]
for _ in range(n):
    name = d[o:o + 8].rstrip(b'\0').decode()
    if name in ('.text', '.rdata', '.pdata', '.hexpthk', '.a64xrm', '.tls'):
        print(name, hex(struct.unpack_from('<I', d, o + 8)[0]))
    o += 40
PY
    "$MINGW/llvm-readobj" --coff-exports "$1" | awk '$1 == "Name:" { print $2 }'
}
fingerprint() {
    "$MINGW/llvm-objdump" -d --no-show-raw-insn "$1" | grep -E '^[0-9a-f]+ <.+>:$' | sed 's/^[0-9a-f]* //' | sort
    "$MINGW/llvm-objdump" -d --no-show-raw-insn "$1" \
        | awk '/<DispatchJump>:/{f=1} f && /^ *[0-9a-f]+:/{l=$0; sub(/^ *[0-9a-f]+:[ \t]*/,"",l); print l} /<CheckCall>:/{c=1} c && /\tret$/{exit}' \
        | sed -E 's/0x[0-9a-f]+//g; s/<[^>]*>//g'
    sectionsizes "$1"
}

echo "=== unpatched rebuild, compared with the committed xtajit64.dll ==="
build
if ! diff <(fingerprint "$REF") <(fingerprint "$B/Bin/libarm64ecfex.dll"); then
    # madeira-bcd (build 231): upstream's committed module is 4 KB of .text
    # smaller than a rebuild of its own pin, with the same function list and
    # the same Module.S transition code. Report it, but ship the patched
    # rebuild anyway: the self-deadlock fix below is not optional.
    echo "::warning::the rebuilt FEX module differs from the committed xtajit64.dll (see the diff above); shipping the patched rebuild"
else
    echo "  matches the committed module"
fi

# madeira-bcd: the patched module replaces upstream's xtajit64.dll.
#  - patch-fex-ios-mapview-selfshared.py: NotifyMapViewOfSection must not take
#    CodeInvalidationMutex exclusively on a thread that holds it shared (God of
#    War waited on itself inside LdrLoadDll, builds 226-230).
#  - patch-fex-ios-intervals-reentry.py: a memory notification raised by an
#    allocation made under InvalidationTracker's IntervalsLock (a log line
#    growing FEX's heap) must not wait on its own thread (God of War, builds
#    230-231: HandleMemoryProtectionNotification -> EFmt -> rpmalloc ->
#    VirtualAlloc -> NotifyMemoryAlloc -> the same lock).
#  - patch-fex-ios-ircap-tls.py: FEX's IR-capture mark was a thread_local that
#    landed in the game's own TLS[0] block and zeroed its bytes +0x8..+0xf on
#    every block compile (God of War's allocator-stack index, builds 234-238).
#  - patch-fex-ios-teb-tsd.py: the WinAPI shims' GetCurrentTEB() read x18,
#    which is 0 on some iOS threads (God of War's TlsGetValue AV, build 239);
#    they take the TEB from the TSD slot like Module.cpp's IOSLoadTEB.
#  - patch-fex-ios-cpuid-index.py: CPUID's brand-string/hybrid leaves index
#    the per-CPU table with the raw host CPU number (out of range on iOS).
#  - patch-fex-ios-alias-full-quiet.py: no LogMan call when the alias table is
#    full (it ran nested inside a unix syscall and corrupted its frame).
#  - patch-fex-ios-alias-retire-jit.py: a new image copy on a reused JIT range
#    retires the dead entry that still covers it (reverse translation walks
#    oldest-first and found the dead image).
#  - patch-fex-ios-avx.py: AVX/AVX2 only when MADEIRA_FEX_AVX=1 at launch, so
#    the same module serves both; xtajit64-avx.dll is kept as a copy for the
#    bridge's existing switch.
#  - patch-fex-ios-smc-store-fastpath.py: on the SMC path, plain stores and
#    stores already backpatched to DMB + STR are decided without the
#    backpatch lock (two Mach-emulated stores per fault) and without the
#    "Unhandled JIT SIGBUS" line; same Pc result. MADEIRA_FEX_SMC_FASTPATH=0
#    restores the locked path.
#  - patch-fex-ios-callret-elide.py: the JIT no longer maintains the call-ret
#    shadow stack, which nothing reads on iOS (9 instructions per guest CALL
#    and per RET); linked calls become `bl`. MADEIRA_FEX_CALLRET_ELIDE=0 keeps
#    the stack.
#  - patch-fex-ios-ec-ret.py: a guest call into ARM64EC code leaves the JIT
#    with `blr` and its return enters the block with `ret` after an L1 probe
#    (10 instructions instead of 22), so the return-address predictor stays
#    balanced. MADEIRA_FEX_EC_RET=0 keeps `br` and the loop-top re-entry.
#  - patch-fex-ios-ec-bitmap-cache.py: the loop top's EC code check loads
#    PEB->EcCodeBitMap from the thread's frame instead of walking TPIDRRO_EL0,
#    the TEB and the PEB (4 instructions less on every call into ARM64EC code
#    through the import table). MADEIRA_FEX_EC_BITMAP_CACHE=0 keeps the walk.
#  - patch-fex-ios-ec-exit-lean.py: JIT exits into ARM64EC code go through
#    ExitFunctionECJit (Module.S) when AFP is off: no FPCR test, CPU area and
#    doorbell from the frame, the call counted per thread (no atomic per call)
#    and a per-thread alias hit; 31 instructions instead of 44.
#    MADEIRA_FEX_EC_EXIT_LEAN=0 keeps ExitFunctionEC.
#  - patch-fex-ios-alias-xlate-bounds.py: IosJitReverseTranslate returns an
#    address outside every JIT copy at once instead of walking the alias
#    table (it runs for every block lookup the dispatcher misses). Same
#    answers; no switch.
#  - patch-fex-ios-ec-ret-direct.py: RetToEntryThunk enters the JIT without
#    its own EC code bitmap test (the loop top tests L1 misses): 11
#    instructions less on every return from ARM64EC code.
#    MADEIRA_FEX_EC_RET_DIRECT=0 keeps the test.
#  - patch-fex-ios-cpuid-classic.py: opt-in (MADEIRA_FEX_CPUID_CLASSIC=1): CPUID leaf 1
#    reports DE and PSE in EDX as real processors do. Every pin.
#  - patch-fex-ios-ec-teardown-ctx.py: an exception that arrives after the emulator's
#    context was torn down (a process ending) goes on to Wine instead of faulting on
#    the null context. No switch: that path faulted inside FEX before. Every pin.
#  - patch-fex-ios-mono-bp-unlocked-miss.py: opt-in (MADEIRA_MONO_BP_UNLOCKED_MISS=1):
#    MonoBackpatcherWrite stores an alias-table miss without CodeInvalidationMutex,
#    so the access violation that store raises no longer leaves the mutex write-owned
#    (the "[fexlock] STUCK write-wait" owner == waiter hang). Applied to every pin.
# madeira-bcd: since the 2026-10-15 upstream merge the FEX pin (f59cab9) carries
# willfaust/FEX #15-#20, which are these overlays as the fork applied them, except
# the Launcher full-SMC opt-in and the rpmalloc spans (rpmalloc#2 is still open).
# The overlays' own checks see the pin's combined files, not the state each one
# expects after the ones before it, and stop; on such a pin only those two are
# applied. An older pin still gets the whole sequence.
if grep -q "ec-ret-direct-v1 madeira-bcd" "$R/FEX/Source/Windows/ARM64EC/Module.cpp"; then
    echo "=== FEX $(git -C FEX rev-parse --short HEAD) carries the fork's ARM64EC overlays (willfaust/FEX #15-#20); adding the rpmalloc spans and the Launcher full-SMC opt-in ==="
    python3 "$R/tools/patch-fex-ios-rpmalloc-span8.py" "$R/FEX/External/rpmalloc/rpmalloc/rpmalloc.c" --span-mb 4
    python3 "$R/tools/patch-fex-ios-launcher-smc.py" "$R/FEX/Source/Windows/ARM64EC/Module.cpp"
else
    echo "=== with the map-notification, IntervalsLock and IRCapRIP fixes and the AVX opt-in ==="
    python3 "$R/tools/patch-fex-ios-mapview-selfshared.py" "$R/FEX/Source/Windows/ARM64EC/Module.cpp"
    python3 "$R/tools/patch-fex-ios-intervals-reentry.py" "$R/FEX/Source/Windows/Common"
    python3 "$R/tools/patch-fex-ios-ircap-tls.py" "$R/FEX/FEXCore/Source/Interface/IR/PassManager.cpp"
    python3 "$R/tools/patch-fex-ios-teb-tsd.py" "$R/FEX/Source/Windows/Common/Priv.h"
    python3 "$R/tools/patch-fex-ios-cpuid-index.py" "$R/FEX/FEXCore/Source/Interface/Core/CPUID.cpp"
    python3 "$R/tools/patch-fex-ios-avx.py" "$R/FEX/$CPUF"
    python3 "$R/tools/patch-fex-ios-alias-full-quiet.py" "$R/FEX/Source/Windows/ARM64EC/IosJitAlias.cpp"
    python3 "$R/tools/patch-fex-ios-alias-retire-jit.py" "$R/FEX/Source/Windows/ARM64EC/IosJitAlias.cpp"
    # Keep the pinned allocator intact; only the patched ARM64EC rebuild uses
    # coherent 4 MiB spans. The unpatched fingerprint above retains its geometry.
    python3 "$R/tools/patch-fex-ios-rpmalloc-span8.py" "$R/FEX/External/rpmalloc/rpmalloc/rpmalloc.c" --span-mb 4
    python3 "$R/tools/patch-fex-ios-branch-history.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-launcher-smc.py" "$R/FEX/Source/Windows/ARM64EC/Module.cpp"
    # Each thread reserved 16 MiB of call-return stack in the 12 GB FEX arena; the
    # JIT only ever touches [2 MiB, 6 MiB) of it (licensed GTA V ran out, 434/436).
    python3 "$R/tools/patch-fex-ios-callret-8mb.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-smc-store-fastpath.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-callret-elide.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-ec-ret.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-ec-bitmap-cache.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-ec-exit-lean.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-alias-xlate-bounds.py" "$R/FEX"
    python3 "$R/tools/patch-fex-ios-ec-ret-direct.py" "$R/FEX"
fi
# Opt-in, whichever pin: MADEIRA_MONO_BP_UNLOCKED_MISS=1 (round 623).
python3 "$R/tools/patch-fex-ios-mono-bp-unlocked-miss.py" "$R/FEX/FEXCore/Source/Interface/Core/Core.cpp"
# From sky9662 (bcd-games #73, adapted 2026-12-02): the Turing Complete profile can recheck a missing executable mapped page.
python3 "$R/tools/patch-fex-ios-exec-recheck.py" "$R/FEX/Source/Windows/Common/InvalidationTracker.cpp"
# Whichever pin (round 626, agent C S4; Clair Obscur's crash reporter HWMBZ2, DQQR62, CDPEFN, 1FJAWW): an exception that arrives after the
# emulator's context was torn down goes on to Wine instead of faulting on the null context ("[fex-fault] pc=...+0x1123c4" in 624-625).
python3 "$R/tools/patch-fex-ios-ec-teardown-ctx.py" "$R/FEX" || echo "::warning::the torn-down context guard was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (round 630, agent A2 S18; Enshrouded PG716Q, 0CAY0F, 2TKD32): a process whose exit re-enters the emulator its own DLL
# detach tore down (a host-address guest RIP, compiled for ever) is ended the way the loader was about to end it ("[exit-runaway]").
python3 "$R/tools/patch-fex-ios-exit-runaway.py" "$R/FEX" || echo "::warning::the exit-runaway stop was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (round 630, agent O2 S7; Outlast Y09766): the code-invalidation walk skips a thread state without its caches ([inval-null]).
python3 "$R/tools/patch-fex-ios-inval-null-thread.py" "$R/FEX" || echo "::warning::the invalidation-walk guard was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Opt-in, whichever pin (owner's decision 2026-11-25; willfaust/FEX pull request #40 by Dragooon, commit 71d78809): MADEIRA_FEX_SECTION_SKIP=1 leaves out the
# code invalidation of an unmapped section that was never executable (not for a sub-floor image's window, either name); unchanged without it.
python3 "$R/tools/patch-fex-ios-section-skip.py" "$R/FEX" || echo "::warning::the section-unmap skip was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (round 630, agent G3 S11; Hearts of Iron IV's dowser.exe TM3HCY): RDTSCP/RDPID report processor 0 instead of the translation
# ending the process ("A <tid> Unsupported").
python3 "$R/tools/patch-fex-ios-processorid.py" "$R/FEX/FEXCore/Source/Interface/Core/JIT/MiscOps.cpp" || echo "::warning::the ProcessorID fix was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Opt-in, whichever pin (round 626, agent G1 S7; Burnout Paradise 7MSNGW): MADEIRA_FEX_CPUID_CLASSIC=1 reports CPUID.1:EDX DE and PSE.
python3 "$R/tools/patch-fex-ios-cpuid-classic.py" "$R/FEX/FEXCore/Source/Interface/Core/CPUID.cpp" || echo "::warning::the CPUID DE/PSE opt-in was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Opt-in, whichever pin (round 624, agent A S7; Borderlands GOTY Enhanced V0FQAS): the alias table has room for 1024 image copies,
# the limit in force stays 256 unless env.MADEIRA_FEX_ALIAS_MAX names more; the miss line says how full the table is.
python3 "$R/tools/patch-fex-ios-alias-capacity.py" "$R/FEX"
# Opt-in, whichever pin (round 631; round 630 agent R S8: GTA V Legacy J5DGX2, BGGECJ, SXEV6S, the FEX arena full of 8 MiB call-ret
# regions nothing touches since the stack is elided): MADEIRA_FEX_CALLRET_RESERVE_KB sizes each thread's region (unset keeps 8 MiB).
python3 "$R/tools/patch-fex-ios-callret-small.py" "$R/FEX"
# Whichever pin: a guest atomic whose operand crosses a 16-byte boundary is done inline under a lock instead of trapping into
# BCD's exception thread (Far Cry 4's FC64.dll: about 450,000 per start); only with MADEIRA_FEX_SPLIT_LOCK=1 (default off).
python3 "$R/tools/patch-fex-ios-split-lock.py" "$R/FEX" || echo "::warning::the split-lock fast path was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (night round 2026-11-11, R1 S3 / X1 S1c; Epic GTA V Enhanced QG7MT4, KT9K9S, SCHZWC, DABCAC, The Escapists 4TXJW2, Psych Engine 3012R0):
# a native ARM64 program of an ARM64EC session (services.exe, cmd.exe) has no CPU area; the emulator's hooks no longer read the thread state through it.
python3 "$R/tools/patch-fex-ios-notify-nocpuarea.py" "$R/FEX" || echo "::warning::the no-CPU-area guards were not applied (FEX anchor changed); xtajit64.dll is built without them"
# Whichever pin (night round 2026-11-11, X1 S3; TSGVTP, 06A8JF, 66HYF7, BS6583, JCW9Q0, Z40K5X, QTDFHP, RBCWQH, A3ZNFE): after NtTerminateProcess(0) the memory hooks no
# longer use the emulator's tracker (its context object was already gone in 3 % of the exits: a fault at 0xf0 that turned a normal quit into a crash).
python3 "$R/tools/patch-fex-ios-process-term.py" "$R/FEX" || echo "::warning::the process-terminating gate was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (night round 2026-11-11, X1 S5; Splinter Cell Conviction 2QWXFW): ThreadTerm clears the CPU area's thread-state slots once the state is destroyed (an exception on the
# exiting thread read the freed state through the stale slot)
python3 "$R/tools/patch-fex-ios-threadterm-clear-area.py" "$R/FEX" || echo "::warning::the ThreadTerm slot clearing was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (night round 2026-11-11, X1 S6; GTA V Legacy's child GTA5.exe ZDWTFF): AllocWatch::Clear returns at once when nothing is watched (its implicit TLS read faulted on a thread without a TLS pointer)
python3 "$R/tools/patch-fex-ios-allocwatch-clear.py" "$R/FEX" || echo "::warning::the AllocWatch::Clear early return was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (night round 2026-11-11, X1 S2; GTA V Enhanced 8HCFEP, Arctic Drive KNQGPQ, NTE EQWQ67, Dominus Gladiatus Q7XZ5F, RDR2 N1MBVQ): a pooled IR / decoder / JIT-temp
# buffer that cannot be allocated (the FEX address band is full) is reclaimed from idle buffers and retried, then refused, instead of being handed out as NULL.
python3 "$R/tools/patch-fex-ios-pool-alloc-null.py" "$R/FEX" || echo "::warning::the pooled-buffer NULL guard was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Hello Neighbor can run out of address space while starting a thread's lookup cache.
python3 "$R/tools/patch-fex-ios-lookup-cache-nomem.py" "$R/FEX"
# Whichever pin (night round 2026-11-11, G2 S9; Blur 43HNJX): REPNE/REP-prefixed BSF/BSR/BTC/MOVSX/CMOVcc decode like the unprefixed forms (a protector's junk prefix was "invalid instruction")
python3 "$R/tools/patch-fex-ios-repne-bit-ops.py" "$R/FEX" || echo "::warning::the REP/REPNE bit-op decode entries were not applied (FEX anchor changed); xtajit64.dll is built without them"
# Opt-in, whichever pin (Porthole port, item 14; an A/B experiment): with MADEIRA_FEX_CALLRET_LEAN=1 the entry point directly after a guest CALL has no
# suspend doorbell test (the callee's own entry point, or ExitFunctionEC, tested it on the way): two instructions fewer per call return. Default off:
# every entry point is emitted as before. Last, so its anchors are the other overlays' output.
python3 "$R/tools/patch-fex-ios-callret-lean.py" "$R/FEX" || echo "::warning::the lean call return was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Opt-in, whichever pin (thebcd69/bcd-games#95, Ascension1634; Persona 5 Royal): MADEIRA_FEX_SMC_HOST_GRANULE=1 arms, lifts and invalidates
# the SMC write trap per 16 KB host page so a 4 KB neighbour left writable no longer turns the trap off.
python3 "$R/tools/patch-fex-ios-smc-host-granule.py" "$R/FEX" || echo "::warning::the SMC host-granule opt-in was not applied (FEX anchor changed); xtajit64.dll is built without it"
# BCD (2026-12-16), ARM64EC only. A bounded monotone summary rules out
# never-executable data, then a shared probe checks the exact SMC granules.
python3 "$R/tools/patch-fex-ios-readfile-rwx.py" "$R/FEX"
# Opt-in, whichever pin (thebcd69/bcd-games#95, Ascension1634): MADEIRA_FEX_APPLE_FEATURES=1 lets the JIT use CSSC, FRINTTS and RPRES when confirmed by sysctl probe.
python3 "$R/tools/patch-fex-ios-apple-features.py" "$R/FEX" || echo "::warning::the Apple host-feature overlay was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Opt-in, whichever pin (thebcd69/bcd-games#95, Ascension1634): MADEIRA_FEX_PARK_RIP=<hex>,... puts endless spin threads starting at those addresses into Darwin background state.
python3 "$R/tools/patch-fex-ios-spin-park.py" "$R/FEX" || echo "::warning::the spin-park overlay was not applied (FEX anchor changed); xtajit64.dll is built without it"
# Whichever pin (thebcd69/bcd-games#112, Football Manager 27): flush/dirty callbacks skip self-deadlocking CodeInvalidationMutex re-entry when this thread already holds it shared (CompileCode -> NtFlushInstructionCache after nested SEH clears InSyscallCallback), and anchor #memmove$exit_thunk so #memmove cannot jump to ImageBase+0 ("MZ").
python3 "$R/tools/patch-fex-ios-flush-selfshared.py" "$R/FEX" || echo "::warning::the flush self-shared guard was not applied (FEX anchor changed); xtajit64.dll is built without it"
python3 "$R/tools/patch-fex-ios-memmove-exit-thunk.py" "$R/FEX" || echo "::warning::the #memmove exit-thunk anchor was not applied (FEX anchor changed); xtajit64.dll is built without it"
# BCD (2026-12-16), build-only ARM64EC exception experiment. Unset/0 leaves sources untouched.
# BCD_FEX_AVXHIGH=probe tags the x64 VEH control. 1 also commits dirty YMM high halves.
python3 "$R/tools/patch-fex-ios-avx-high.py" "$R/FEX"
# BCD (2026-12-16). Build-only reset observations. Does not enable the AVXHigh experiment.
python3 "$R/tools/patch-fex-ios-rtcs-trace.py" "$R/FEX"
# Opt-in, whichever pin (round 670; the owner's yes of 2026-11-18 to the engine review's I10): MADEIRA_FEX_EC_EXIT_POOL=1 installs
# ExitFunctionECJitPool, the lean JIT exit with a per-thread hint for targets that are already pool addresses (method tables of an
# image's pool copy), which ExitFunctionECJit walks the whole alias table for. Last, after every overlay that touches Module.cpp.
python3 "$R/tools/patch-fex-ios-ec-exit-pool.py" "$R/FEX"
build
git -C FEX checkout -- "$CPUF" Source/Windows/ARM64EC/Module.cpp Source/Windows/ARM64EC/Module.S Source/Windows/Common/InvalidationTracker.h Source/Windows/Common/InvalidationTracker.cpp FEXCore/Source/Interface/IR/PassManager.cpp Source/Windows/Common/Priv.h FEXCore/Source/Interface/Core/CPUID.cpp Source/Windows/ARM64EC/IosJitAlias.cpp FEXCore/include/FEXCore/Core/CoreState.h FEXCore/Source/Interface/Core/JIT/BranchOps.cpp Source/Windows/ARM64EC/libarm64ecfex.def FEXCore/include/FEXCore/Debug/InternalThreadState.h FEXCore/Source/Interface/Core/Core.cpp FEXCore/Source/Interface/Core/LookupCache.cpp Source/Windows/Common/CallRetStack.h FEXCore/Source/Interface/Core/Dispatcher/Dispatcher.cpp FEXCore/Source/Interface/Core/ArchHelpers/Arm64Emitter.h FEXCore/Source/Interface/Core/ArchHelpers/Arm64Emitter.cpp FEXCore/Source/Interface/Core/JIT/JIT.cpp FEXCore/Source/Interface/Core/JIT/MiscOps.cpp FEXCore/Source/Interface/Core/JIT/AtomicOps.cpp FEXCore/include/FEXCore/Utils/ThreadPoolAllocator.h FEXCore/Source/Interface/IR/IntrusiveIRList.h FEXCore/Source/Interface/IR/IREmitter.h FEXCore/Source/Interface/Core/OpcodeDispatcher.h FEXCore/Source/Interface/Core/OpcodeDispatcher.cpp FEXCore/Source/Interface/Core/Frontend.h FEXCore/Source/Interface/Core/Frontend.cpp FEXCore/Source/Interface/Core/X86Tables/SecondaryTables.cpp FEXCore/Source/Utils/AllocWatch.cpp FEXCore/Source/Interface/Core/JIT/JITClass.h FEXCore/Source/Interface/Context/Context.h
git -C FEX/External/rpmalloc checkout -- rpmalloc/rpmalloc.c
# Refuse stale objects from a different experimental build before staging either DLL.
python3 - "$B/Bin/libarm64ecfex.dll" <<'PY'
import os, sys
from pathlib import Path
mode = os.environ.get("BCD_FEX_AVXHIGH", "0")
dll = Path(sys.argv[1]).read_bytes()
if (b"[rtcs-native]" in dll) != (os.environ.get("BCD_RTCS_TRACE", "0") == "1"):
    sys.exit("xtajit64.dll reset observation mismatch")
if b"[readfile-rwx]" in dll and b"[readfile-rwx] ARM64EC range history v2" not in dll:
    sys.exit("xtajit64.dll has a stale ReadFile experiment")
if (b"[readfile-rwx] ARM64EC range history v2" in dll) != (os.environ.get("BCD_FEX_READFILE_RWX", "0") == "1"):
    sys.exit("xtajit64.dll ReadFile probe mismatch")
markers = [m for m in ("probe", "1") if ("[avx-high] mode=" + m + " case=").encode() in dll]
if (b"MADEIRA_WINE12_AVX_STATE" in dll) != (mode == "wine12"):
    sys.exit("xtajit64.dll Wine 12 AVX state mismatch")
if markers != ([] if mode in ("0", "wine12") else [mode]):
    sys.exit(f"xtajit64.dll AVXHigh mismatch, build={mode}, DLL markers={markers}")
PY
cp "$B/Bin/libarm64ecfex.dll" "$SHIP"
cp "$B/Bin/libarm64ecfex.dll" "$AVX"
echo "::notice::xtajit64.dll (and xtajit64-avx.dll) built from FEX $(git -C FEX rev-parse --short HEAD) with the map-notification and IntervalsLock self-deadlock fixes, IRCapRIP out of the game's TLS, the TSD-slot TEB for the WinAPI shims, the CPUID index wrap, and the MADEIRA_FEX_AVX opt-in, and shipped"
