#!/bin/bash
# Portions copyright 2026 Bogdan Seniuc: code taken from https://github.com/thebcd69/bcd-games (pull request #55 by bogsen)
# under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Build DXMT's d3d11.dll (dxmt/src/d3d11 + d3d10) for arm64ec from the submodule
# source, with ID3D11DeviceContext1::SwapDeviceContextState implemented
# (tools/patch-dxmt-context-state-swap.py, applied to a COPY of the sources),
# and ship it NEXT TO upstream's committed binary as
# app/Madeira/arm64ec-windows/d3d11-src.dll.
#
# Why: the 64-bit d3d11.dll in the bundle is a prebuilt binary upstream
# committed (9e8291e); CI never compiled it, so the "Patch DXMT context state
# swap" step changed sources nothing 64-bit was built from. Wine's d2d1 brackets
# its draws with SwapDeviceContextState, which upstream leaves IMPLEMENT_ME
# (abort): the Rockstar Games Launcher exits with code 3 right after
# "err: src\d3d11\d3d11_context_impl.cpp:SwapDeviceContextState is not
# implemented." (build 366, the message still there).
#
# Upstream's d3d11.dll stays the default for every game. WineProcessBridge.m
# links d3d11-src.dll in as C:\windows\system32\d3d11.dll (and sysx64) only
# when env.MADEIRA_D3D11_SRC = 1 is set (the game's own file, or bcd.cfg), or
# env.MADEIRA_DXMT_FRESH = 1, which links the whole fresh 64-bit DXMT set
# (this DLL, dxgi-src.dll, d3d10core-src.dll and winemetal-src.dll).
#
# madeira-bcd: the DXMT core (dxmt/src/dxmt) is compiled from a copy too, with
# small staging rings for the programs env.DXMT_SMALL_RINGS names
# (tools/patch-d3d11-src-small-rings.py, a run-time switch, off by default).
# Opt-in per game, so a missed anchor leaves the copy unpatched and the build
# goes on without it. The d3d11/d3d10 objects of d3d11-src.dll include the
# copy's headers and link the copy's objects; the unpatched DLL of the recipe
# check below is built from the submodule alone, as before.
#
# Built the way DXMT's meson build does (buildtype=release: -O3 -DNDEBUG, the
# project's flags and defines, -fmacro-prefix-map so __FILE__ reads
# "src\d3d11\..." as in upstream's binary, the d3d11 and d3d10 sources in
# meson.build order, DXBCParser/dxmt/util as thin archives so lld pulls the
# same members in the same order, meson's default Windows libraries), with
# the llvm-mingw upstream used (20260421), against import libraries for DXGI.DLL
# (dxmt/src/dxgi/dxgi.def, what meson links: the name and ordinal hints of
# upstream's import table; each name is checked against the shipped dxgi.dll)
# and winemetal.dll (derived from the shipped binary).
#
# Two generated headers of the meson build:
#   version.h       vcs_tag, `git describe --always`. Upstream's binary carries
#                   the describe of its own checkout (with tags); when that
#                   names the pinned commit it is used as is, so the string is
#                   the one meson would write there; else `git describe`.
#   dxmt_command.h  dxmt_command.metal through xcrun metal + metallib + xxd
#                   (src/dxmt/meson.build). Taken byte for byte from the
#                   committed d3d11.dll (its dxmt_command array), so no Metal
#                   compiler is needed and the embedded library is exactly
#                   upstream's. With xcrun (macOS CI) the .metal is also
#                   compiled and compared, as information.
#   dxmt_command_fresh.h  madeira-bcd (2026-11-15): the copy's dxmt_command.metal
#                   (the pin's: the GS/TS marshal fix among it) compiled with the
#                   flags of DXMT's meson build and build/dxmt-ios/build.sh; the
#                   copy's dxmt_command.cpp loads it instead of upstream's library
#                   only when the process has MADEIRA_DXMT_FRESH=1
#                   (tools/patch-d3d11-src-metallib.py). The recipe DLL below
#                   never includes it.
# The airconv shader headers (air_msad.h, ...) are not needed: d3d11 only
# includes airconv's headers (airconv_forward_dep), it compiles none of it.
#
# The workflow runs this BEFORE the DXMT patch steps, so the submodule is the
# pristine pin. To prove the recipe, the DLL is also linked WITHOUT the patch
# (OUT/plain/d3d11.dll) and compared with upstream's committed d3d11.dll: the
# same symbols at the same addresses means this source build is upstream's
# binary plus the patch and nothing else (a mismatch is reported, not fatal;
# llvm-mingw's Linux build differs from the macOS one in libc++abi's embedded
# build paths, which moves .rdata, so off CI the name count is the useful one).
#
# Any failure leaves the bundle untouched (upstream's d3d11.dll ships alone)
# and exits 1 with a ::warning::; the workflow step continues on error.
#
#   D3D11_OUT=<dir>    work directory (default build/dxmt-d3d11)
#   D3D11_NO_SHIP=1    build and check, but do not copy into the bundle
#   MINGW=<dir>        llvm-mingw bin directory (default: the CI toolchain)
#   JOBS=<n>           parallel compiles (default: CPU count)
# Run from the repository root.
set -eu
R="$(pwd)"
MINGW="${MINGW:-$R/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin}"
D="$R/dxmt"
U="$D/src/util"
X="$D/src/dxmt"
G="$D/src/dxgi"
P="$D/libs/DXBCParser"
SHIP="$R/app/Madeira/arm64ec-windows"
OUT="${D3D11_OUT:-$R/build/dxmt-d3d11}"
DEST="$SHIP/d3d11-src.dll"
CXX="$MINGW/arm64ec-w64-mingw32-clang++"
CC="$MINGW/arm64ec-w64-mingw32-clang"
WINDRES="$MINGW/arm64ec-w64-mingw32-windres"
AR="$MINGW/llvm-ar"
READOBJ="$MINGW/llvm-readobj"
NM="$MINGW/llvm-nm"
JOBS="${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)}"
MARK="madeira-bcd: SwapDeviceContextState in use"

fail() {
    echo "::warning::d3d11-src.dll NOT built ($*). Upstream's d3d11.dll ships alone; env.MADEIRA_D3D11_SRC = 1 has no effect in this build."
    exit 1
}

[ -x "$CXX" ] || fail "no arm64ec clang++ at $CXX: llvm-mingw missing"
[ -f "$D/src/d3d11/d3d11_context_impl.cpp" ] && [ -f "$D/src/d3d10/d3d10_device.cpp" ] || fail "dxmt/src/d3d11 is not checked out"
for f in d3d11.dll dxgi.dll winemetal.dll; do
    [ -f "$SHIP/$f" ] || fail "the committed arm64ec $f is missing"
done

# madeira-bcd: since the 2026-10-15 upstream merge the dxmt pin (128b297) has
# both patches (willfaust/dxmt #22 and #28), and so does upstream's committed
# d3d11.dll (Will's build at 2dc8d16). d3d11-src.dll would add nothing: it is
# not built, a stale copy is removed, and env.MADEIRA_D3D11_SRC = 1 keeps
# upstream's d3d11.dll (WineProcessBridge.m logs that). An older pin builds it
# as before.
# madeira-bcd (round 620): BCD's own Direct3D 11 fixes are applied by the
# workflow's "Patch DXMT" steps, which only reach the d3d11.dll the CI compiles
# (the 32-bit one); the 64-bit d3d11.dll is upstream's committed binary. So
# d3d11-src.dll is built again whenever the committed binary lacks one of them
# (BCD_PATCHES: the script, then the marker its code leaves in the DLL), and a
# 64-bit game gets them with env.MADEIRA_D3D11_SRC = 1:
#   tools/patch-dxmt-copy-structure-count.py  F1 2020 (CopyStructureCount without a buffer)
#   tools/patch-dxmt-buffer-rtv.py            Frostbite 2 games (render target views on a buffer, [rtv-fail])
#   tools/patch-dxmt-srv-getdesc-mips.py      Dark Souls III (an SRV's GetDesc reports the real mip count, [srv-getdesc]; round 624)
#   tools/patch-dxmt-d11-query-stuck.py       WRC 9 ([query-stuck], DXMT_QUERY_TS_WATCHDOG; round 624: build 624's first IPA lacked it here)
#   tools/patch-dxmt-d11-query-park.py        opt-in, env.MADEIRA_D3D11_QUERY_PARK = 1: a burst of GetData polls on an event query parks on the queue's
#                                             event instead of spinning (2026-11-25, willfaust/dxmt #58 by Dragooon; [query-park], [gpu-perf] parked polls)
#   tools/patch-dxmt-tess-pso-failed.py       Batman: Arkham City (a mesh pipeline that did not compile: its draws dropped, [mesh-skip] ml870; round 626)
#   tools/patch-dxmt-d11-graphics-pso-failed.py  Ordinary draw guard for a failed graphics pipeline ([graphics-pso-skip], round 722)
#   tools/patch-dxmt-update-subresource-staging.py  FIFA 23 (UpdateSubresource on a STAGING buffer is dropped, [update-subresource-staging]; night round 2026-11-11)
#   tools/patch-dxmt-d11-swapchain-rotation.py      The Battle for Wesnoth / SDL2 (IDXGISwapChain1::SetRotation/GetRotation answer the identity rotation, [swapchain-rotation])
#   tools/patch-dxmt-texture-limit.py         The Witness, Tomb Raider, Transformers, Danganronpa (a texture over Direct3D 11's limits gets E_INVALIDARG, [dxmt-tex-limit])
#   tools/patch-dxmt-layer-format.py          LEGO City Undercover (a back buffer format CAMetalLayer refuses, 0 among them, presents into BGRA8Unorm
#                                             instead of ending the app with CAMetalLayerInvalid, [layer-format]; round 660: the 32-bit DLLs had it
#                                             since build 559, a 64-bit game never did)
#   tools/patch-dxmt-view-private-ref.py      Hatred (opt-in, env.MADEIRA_VIEW_PRIVATE_REF = 1: a view holds its resource with a private reference, [view-ref])
#   tools/patch-dxmt-lsfg.py                  Lossless Scaling frame generation (opt-in: only with MADEIRA_LSFG_CTL, which the app sets for a game's `lossless-scaling` line; [lsfg])
#   tools/patch-dxmt-frames-made.py           the presents of Lossless Scaling's generated frames are marked (MadeiraCtl op 31): the HUD counts them apart
#                                             from the game's ("15+15", build 707; [frames-made])
# madeira-bcd (2026-11-15, owner's decision: every Direct3D 10/11 fix d3d11-src.dll lacked; the audit of the CI-only DXMT patches):
#   tools/patch-dxmt-wsi-tiny-fullscreen.py   a fullscreen swapchain's window under 160x120 gets the monitor's size ([wsi-fullscreen]; American
#                                             Truck Simulator, build 576). Its code is in util, which no binary that calls it compiled: the
#                                             i386 build uses wsi_window_win32.cpp, this DLL compiled util from the pristine submodule. The copy
#                                             holds src/util now, and this DLL links the copy's util (the recipe DLL keeps the submodule's).
#   tools/patch-dxmt-d3d11-fault-info.py      opt-in diagnostic, env.MADEIRA_DXMT_FAULT_INFO = 1: labelled encoders and [fault-enc] after a GPU
#                                             fault, written for GTA V Legacy (64-bit) and never in its d3d11.dll (the reader is #ifndef __i386__).
#                                             It also edits winemetal_unix.c, so the copy holds src/winemetal (only that edit lands there; this
#                                             DLL compiles nothing of it and includes the submodule's winemetal headers).
#   tools/patch-dxmt-bc-half.py               value 2 of MADEIRA_MIP_CLAMP_AUTO / d3d11.mipClampAuto (round 677, G3 S1: Shroom and Gloom,
#                                             Schedule I, Nunholy): the auto clamp from 256 px, and single-level BC textures at half size on a
#                                             GPU without BC, within d3d11.mipClampAutoMB of the limit ([bc-half]; values 0, 1 and unset unchanged)
#   tools/patch-d3d11-src-all-arch.py         the 25 `#if defined(__i386__)` gates of dxmt 1b4f3dc opened: short constant buffers read 0 past
#                                             their end ([cb-short]), 16-bit index ranges at 2 mod 4 realigned ([idx-align]; env.MADEIRA_IDX_REALIGN
#                                             = 0 turns it off) and the [vb-align] census, as every 32-bit Direct3D 10/11 game has them. Last, so
#                                             every other script found its anchors first.
BCD_PATCHES=("patch-dxmt-copy-structure-count.py" "[copy-structure-count] skipped #"
             "patch-dxmt-buffer-rtv.py" "[rtv-fail] #"
             "patch-dxmt-srv-getdesc-mips.py" "[srv-getdesc] madeira-bcd #"
             "patch-dxmt-d11-query-stuck.py" "[query-stuck] madeira-bcd query="
             "patch-dxmt-d11-query-park.py" "[query-park] madeira-bcd: "
             "patch-dxmt-tess-pso-failed.py" "[mesh-skip] ml870 "
             "patch-dxmt-d11-graphics-pso-failed.py" "[graphics-pso-skip] "
             "patch-dxmt-update-subresource-staging.py" "[update-subresource-staging] skipped #"
             "patch-dxmt-d3d11-blend-state.py" "[dxmt-blend-state] CreateBlendState rejected a null descriptor"
             "patch-dxmt-d11-swapchain-rotation.py" "[swapchain-rotation] madeira-bcd: SetRotation("
             "patch-dxmt-x64-swapchain-entry.py" "[graphics-entry] x64 patchable D3D11 swapchain methods enabled (PE entries)"
             "patch-dxmt-texture-limit.py" "[dxmt-tex-limit] CreateTexture2D refused "
             "patch-dxmt-internal-texture-limit.py" "[dxmt-tex-limit] internal 2D texture refused "
             "patch-dxmt-layer-format.py" "[layer-format] madeira-bcd: back buffer format "
             "patch-dxmt-view-private-ref.py" "[view-ref] madeira-bcd #"
             "patch-dxmt-d11-local-share-nomach.py" "[local-share-nomach] DeviceTexture: no mach port for a shared texture; sharing it within the process"
             "patch-dxmt-lsfg.py" "[lsfg] madeira-bcd "
             "patch-dxmt-frames-made.py" "[frames-made] madeira-bcd: "
             "patch-dxmt-wsi-tiny-fullscreen.py" "[wsi-fullscreen] a fullscreen swapchain"
             "patch-dxmt-d3d11-fault-info.py" "[fault-enc] madeira-bcd frame "
             "patch-dxmt-bc-half.py" "[bc-half] madeira-bcd "
             "patch-d3d11-src-all-arch.py" "[cb-short] madeira-bcd #")
SHIP_HAS_BCD=1
for ((i = 1; i < ${#BCD_PATCHES[@]}; i += 2)); do
    LC_ALL=C grep -aqF "${BCD_PATCHES[$i]}" "$SHIP/d3d11.dll" || SHIP_HAS_BCD=0
done
# What the pin's own source already has (upstream merged both in 2026-10): the
# unpatched recipe build then carries their markers too.
PIN_SWAP=0; grep -qF "madeira-bcd: context state swap" "$D/src/d3d11/d3d11_context_impl.cpp" && PIN_SWAP=1
PIN_RINGS=0; grep -qF "[small-rings] madeira-bcd" "$D/src/dxmt/dxmt_ring_bump_allocator.hpp" && PIN_RINGS=1
if [ "$PIN_SWAP" = 1 ] && [ "$PIN_RINGS" = 1 ] && [ "$SHIP_HAS_BCD" = 1 ] \
        && LC_ALL=C grep -aqF "$MARK" "$SHIP/d3d11.dll" \
        && LC_ALL=C grep -aqF "[small-rings] madeira-bcd" "$SHIP/d3d11.dll"; then
    [ "${D3D11_NO_SHIP:-0}" = "1" ] || rm -f "$DEST"
    echo "::notice::d3d11-src.dll not needed: DXMT $(git -C "$D" rev-parse --short HEAD 2>/dev/null || echo unknown) and upstream's committed d3d11.dll both carry SwapDeviceContextState, the opt-in small staging rings (env.DXMT_SMALL_RINGS) and BCD's Direct3D 11 patches; env.MADEIRA_D3D11_SRC = 1 keeps upstream's d3d11.dll"
    exit 0
fi

rm -rf "$OUT"
mkdir -p "$OUT/obj" "$OUT/plain/obj" "$OUT/gen" "$OUT/tree/src"
REV="$(git -C "$D" rev-parse --short HEAD 2>/dev/null || echo unknown)"

exports() { "$READOBJ" --coff-exports "$1" | awk '$1 == "Name:" && $2 != "" { print $2 }' | sort -u; }

# winemetal.dll's import library, from the binary that ships beside it.
{ echo "LIBRARY winemetal.dll"; echo "EXPORTS"; exports "$SHIP/winemetal.dll"; } > "$OUT/winemetal.def"
"$MINGW/llvm-dlltool" -m arm64ec -d "$OUT/winemetal.def" -l "$OUT/libwinemetal.a" || fail "llvm-dlltool failed for winemetal.dll"
# DXGI.DLL's, from dxgi.def as meson's (the import table names DXGI.DLL), and
# every name in it must be exported by the dxgi.dll that ships.
exports "$SHIP/dxgi.dll" > "$OUT/dxgi.exports"
for n in $(awk 'NR > 2 && $1 != "" { print $1 }' "$G/dxgi.def"); do
    grep -qx "$n" "$OUT/dxgi.exports" || fail "the committed dxgi.dll does not export $n (dxgi.def)"
done
"$MINGW/llvm-dlltool" -m arm64ec -d "$G/dxgi.def" -l "$OUT/libdxgi.a" || fail "llvm-dlltool failed for dxgi.def"

# version.h (vcs_tag).
UPVER="$(LC_ALL=C strings -a "$SHIP/d3d11.dll" | grep -m 1 -E '^v[0-9][0-9.]*-[0-9]+-g[0-9a-f]+$' || true)"
case "$UPVER" in
    *-g"$REV") VER="$UPVER" ;;
    *) VER="$(git -C "$D" describe --always 2>/dev/null || echo unknown)" ;;
esac
sed "s/@VCS_TAG@/$VER/" "$D/version.h.in" > "$OUT/gen/version.h"

# dxmt_command.h: upstream's embedded metallib, out of the committed d3d11.dll.
"$NM" --defined-only "$SHIP/d3d11.dll" > "$OUT/nm.ship" || fail "llvm-nm cannot read the committed d3d11.dll"
python3 - "$SHIP/d3d11.dll" "$OUT/nm.ship" "$OUT/gen/dxmt_command.h" "$OUT/gen/dxmt_command.metallib" <<'PY' || fail "could not take dxmt_command (the embedded metallib) out of the committed d3d11.dll"
import struct, sys
dll, nm, header, blob = sys.argv[1:5]
pe = open(dll, "rb").read()
o = struct.unpack_from("<I", pe, 0x3C)[0]
nsec, optsz = struct.unpack_from("<H", pe, o + 6)[0], struct.unpack_from("<H", pe, o + 20)[0]
base = struct.unpack_from("<Q", pe, o + 24 + 24)[0]
secs = [struct.unpack_from("<IIII", pe, o + 24 + optsz + 40 * i + 8) for i in range(nsec)]
def at(va, n):
    rva = va - base
    for vsize, vaddr, rawsize, rawptr in secs:
        if vaddr <= rva and rva + n <= vaddr + min(vsize, rawsize):
            return pe[rawptr + rva - vaddr: rawptr + rva - vaddr + n]
    sys.exit("address 0x%x (+%d) is not in the file" % (va, n))
sym = {}
for line in open(nm):
    f = line.split()
    if len(f) == 3:
        sym[f[2]] = int(f[0], 16)
if "dxmt_command" not in sym or "dxmt_command_len" not in sym:
    sys.exit("no dxmt_command / dxmt_command_len symbol")
n = struct.unpack("<I", at(sym["dxmt_command_len"], 4))[0]
if not 1000 < n < (8 << 20):
    sys.exit("implausible dxmt_command_len %d" % n)
data = at(sym["dxmt_command"], n)
if data[:4] != b"MTLB":
    sys.exit("dxmt_command does not start with a metallib header")
open(blob, "wb").write(data)
with open(header, "w") as h:
    h.write("unsigned char dxmt_command[] = {\n")
    for i in range(0, n, 12):
        h.write("  " + ", ".join("0x%02x" % b for b in data[i:i + 12]) + ("," if i + 12 < n else "") + "\n")
    h.write("};\nunsigned int dxmt_command_len = %d;\n" % n)
print("dxmt_command: %d bytes from the committed d3d11.dll" % n)
PY
METAL_NOTE="metallib taken from upstream's binary"
if command -v xcrun > /dev/null 2>&1 && xcrun -sdk macosx metal --version > /dev/null 2>&1; then
    if (cd "$OUT/gen" && xcrun -sdk macosx metal -o dxmt_command.air -c "$X/dxmt_command.metal" \
            && xcrun -sdk macosx metallib -o dxmt_command.xcrun.metallib dxmt_command.air) > "$OUT/gen/metal.log" 2>&1; then
        if cmp -s "$OUT/gen/dxmt_command.xcrun.metallib" "$OUT/gen/dxmt_command.metallib"; then
            METAL_NOTE="$METAL_NOTE, identical to this Xcode's build of dxmt_command.metal"
        else
            METAL_NOTE="$METAL_NOTE; this Xcode's build of dxmt_command.metal differs ($(wc -c < "$OUT/gen/dxmt_command.xcrun.metallib" | tr -d ' ') vs $(wc -c < "$OUT/gen/dxmt_command.metallib" | tr -d ' ') bytes, compiler version)"
        fi
    fi
fi

# The d3d11 and d3d10 sources with SwapDeviceContextState, on a copy (the
# submodule stays untouched). The patch changes d3d11_context_state.hpp, so
# every d3d11/d3d10 file is compiled from the copy.
cp -R "$D/src/d3d11" "$D/src/d3d10" "$OUT/tree/src/"
python3 "$R/tools/patch-dxmt-context-state-swap.py" "$OUT/tree/src/d3d11" || fail "tools/patch-dxmt-context-state-swap.py did not apply"
grep -q "madeira-bcd: context state swap" "$OUT/tree/src/d3d11/d3d11_context_impl.cpp" || fail "the swap patch left d3d11_context_impl.cpp unchanged"
# madeira-bcd: the DXMT core on a copy as well, with small staging rings
# (run-time switch DXMT_SMALL_RINGS). Opt-in per game, so a missed anchor must
# not cost every game d3d11-src.dll: the copy is left unpatched and the build
# goes on.
cp -R "$D/src/dxmt" "$OUT/tree/src/"
# madeira-bcd (2026-11-15): util too (patch-dxmt-wsi-tiny-fullscreen.py; this DLL links the copy's util, the recipe DLL the
# submodule's), and winemetal as the target of patch-dxmt-d3d11-fault-info.py's unix-side edit (nothing of it is compiled here).
cp -R "$D/src/util" "$D/src/winemetal" "$OUT/tree/src/"
SMALL_RINGS=" + opt-in small staging rings"
python3 "$R/tools/patch-d3d11-src-small-rings.py" "$OUT/tree/src/dxmt" || {
    SMALL_RINGS=""
    echo "::warning::tools/patch-d3d11-src-small-rings.py did not apply: d3d11-src.dll is built without small staging rings (env.DXMT_SMALL_RINGS has no effect)"
}
# madeira-bcd (round 620): BCD's Direct3D 11 patches on the copy. The scripts
# patch "dxmt/src/..." under the directory they run in, so they run in one whose
# "dxmt" is the copy. A patch that does not apply fails the build: d3d11-src.dll
# exists for them now, and a 64-bit game's list line asks for it by name.
mkdir -p "$OUT/patchroot"
ln -sfn "$OUT/tree" "$OUT/patchroot/dxmt"
BCD_NOTE=""
for ((i = 0; i < ${#BCD_PATCHES[@]}; i += 2)); do
    (cd "$OUT/patchroot" && python3 "$R/tools/${BCD_PATCHES[$i]}") || fail "tools/${BCD_PATCHES[$i]} did not apply to the copy"
    BCD_NOTE="$BCD_NOTE + ${BCD_PATCHES[$i]%.py}"
done
# madeira-bcd (Porthole port, item 1): the Lossless Scaling bridge for Direct3D 12 games (tools/patch-d3d11-src-lsfg-bridge.py:
# d3d11_lsfg_bridge.cpp, a fence whose shared event is handed out, three exports), on the copy only: the 32-bit d3d11.dll never gets
# it (Direct3D 12 games are 64-bit) and upstream's d3d11.dll does not have it. It needs patch-dxmt-lsfg.py's d3d11_lsfg.hpp, applied
# just above. Opt-in per game, so a missed anchor must not cost every game d3d11-src.dll: the copy is then left without the bridge
# (a Direct3D 12 game gets no generated frames; Direct3D 11 games are not affected) and the build goes on.
LSFG_BRIDGE=1
PATCHED_DEF="$OUT/tree/src/d3d11/d3d11.def"
python3 "$R/tools/patch-d3d11-src-lsfg-bridge.py" "$OUT/tree/src/d3d11" || {
    LSFG_BRIDGE=0
    PATCHED_DEF="$D/src/d3d11/d3d11.def"
    rm -f "$OUT/tree/src/d3d11/d3d11_lsfg_bridge.cpp"
    echo "::warning::tools/patch-d3d11-src-lsfg-bridge.py did not apply: d3d11-src.dll is built without the Lossless Scaling bridge for Direct3D 12 games"
}
[ "$LSFG_BRIDGE" = 1 ] && BCD_NOTE="$BCD_NOTE + patch-d3d11-src-lsfg-bridge"
# madeira-bcd (2026-11-15): DXMT's internal shaders compiled from the copy's dxmt_command.metal (the pin's: the GS/TS marshal fix
# d811847f among them) with the Metal flags of DXMT's meson build and build/dxmt-ios/build.sh, embedded as dxmt_command_fresh next to
# upstream's library (dxmt_command, above) and loaded instead of it only when the process has MADEIRA_DXMT_FRESH=1
# (tools/patch-d3d11-src-metallib.py on the copy's dxmt_command.cpp; WineProcessBridge.m sets the variable when it linked the fresh
# set). Without a Metal compiler, or if the patch does not apply, the copy is left alone and the build goes on: a session with the
# key then gets upstream's library (the DLL says which in its [dxmt-shaders] line only when the patch is in).
FRESH_SHADERS=0
DXMT_METAL_STD="${DXMT_METAL_STD:-metal3.1}"
if command -v xcrun > /dev/null 2>&1 \
        && (cd "$OUT/gen" && xcrun -sdk macosx metal -std="$DXMT_METAL_STD" --target=air64-apple-macos14.0 \
                -o dxmt_command_fresh.air -c "$OUT/tree/src/dxmt/dxmt_command.metal" \
            && xcrun -sdk macosx metallib -o dxmt_command_fresh.metallib dxmt_command_fresh.air \
            && xxd -n dxmt_command_fresh -i dxmt_command_fresh.metallib dxmt_command_fresh.h) > "$OUT/gen/metal-fresh.log" 2>&1 \
        && python3 "$R/tools/patch-d3d11-src-metallib.py" "$OUT/tree/src/dxmt/dxmt_command.cpp"; then
    FRESH_SHADERS=1
    BCD_NOTE="$BCD_NOTE + patch-d3d11-src-metallib ($(wc -c < "$OUT/gen/dxmt_command_fresh.metallib" | tr -d ' ') bytes, -std=$DXMT_METAL_STD)"
else
    tail -5 "$OUT/gen/metal-fresh.log" 2> /dev/null || true
    echo "::warning::DXMT's internal shaders were not compiled from the pin (no Metal compiler, or tools/patch-d3d11-src-metallib.py did not apply): d3d11-src.dll embeds upstream's library only, and env.MADEIRA_DXMT_FRESH = 1 gets that one"
fi

# DXMT's meson.build: compiler_args, the project defines, buildtype=release
# (-O3, b_ndebug=if-release -> NDEBUG), C++20. -fmacro-prefix-map maps the
# source root away as meson's '-fmacro-prefix-map=../=' does from its build
# directory; it is added per file with the root that file was taken from.
COMMON=(
    -O3 -DNDEBUG
    -Wimplicit-fallthrough -Wno-missing-field-initializers -Wno-unused-parameter
    -Wno-cast-function-type -Wno-unused-private-field -Wno-microsoft-exception-spec
    -Wno-extern-c-compat -Wno-unused-const-variable -Wno-missing-braces -fblocks
    -DNOMINMAX -D_WIN32_WINNT=0xa00 -DDXMT_IOS=1
)
CXXFLAGS=(-std=c++20 "${COMMON[@]}" -DDXMT_PAGE_SIZE=4096)
CFLAGS=("${COMMON[@]}")
# Include paths per meson target (its own directory first, then the
# dependencies' include_directories, then the generated headers). The dxmt
# directory is the one of the root a file is compiled from: the submodule's
# ($X) for the unpatched build, the copy's for d3d11-src.dll.
INC_BASE=(-I"$D/include" -I"$D/libs")
INC_UTIL=(-I"$U" "${INC_BASE[@]}")
INC_PARSER=(-I"$P" "${INC_BASE[@]}")
INC_DXMT=(-I"$U" -I"$D/src/airconv" -I"$D/src/winemetal" "${INC_BASE[@]}" -I"$OUT/gen")

# Compile jobs: one line per object, "<root>\t<source>\t<object>\t<flag set>",
# run JOBS at a time (plain bash 3 job control: N workers over slices).
: > "$OUT/jobs"
job() { printf '%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" >> "$OUT/jobs"; }
compile_one() {  # compile_one <root> <source> <object> <flag set>
    local root="$1" src="$2" obj="$3" set="$4" inc
    case "$set" in
        util)   inc=(-I"$root/src/util" "${INC_BASE[@]}") ;;   # madeira-bcd (2026-11-15): the root's util ($U for the recipe DLL)
        parser) inc=("${INC_PARSER[@]}" -Wno-extern-c-compat -Wno-unknown-pragmas) ;;
        dxmt)   inc=(-I"$root/src/dxmt" -I"$root/src/util" "${INC_DXMT[@]}") ;;
        d3d11)  inc=(-I"$root/src/d3d11" -I"$G" -I"$root/src/dxmt" -I"$D/src/airconv" -I"$D/src/winemetal" -I"$root/src/util" "${INC_BASE[@]}" -I"$OUT/gen") ;;
    esac
    case "$src" in
        *.c) "$CC" "${CFLAGS[@]}" -fmacro-prefix-map="$root/=" -fmacro-prefix-map="$D/=" "${inc[@]}" -c "$src" -o "$obj" ;;
        *)   "$CXX" "${CXXFLAGS[@]}" -fmacro-prefix-map="$root/=" -fmacro-prefix-map="$D/=" "${inc[@]}" -c "$src" -o "$obj" ;;
    esac > "$obj.err" 2>&1 || { echo "$src" >> "$OUT/failed"; return 1; }
}
run_jobs() {
    local w
    rm -f "$OUT/failed"
    for ((w = 0; w < JOBS; w++)); do
        ( awk -F'\t' -v w="$w" -v n="$JOBS" '(NR - 1) % n == w' "$OUT/jobs" | while IFS="$(printf '\t')" read -r root src obj set; do
              compile_one "$root" "$src" "$obj" "$set" || true
          done ) &
    done
    wait
    if [ -s "$OUT/failed" ]; then
        while read -r f; do
            o="$(awk -F'\t' -v s="$f" '$2 == s { print $3; exit }' "$OUT/jobs")"
            echo "=== $f"; grep -m 10 -A3 "error" "$o.err" || tail -20 "$o.err"
        done < "$OUT/failed"
        fail "compiling $(wc -l < "$OUT/failed" | tr -d ' ') file(s) failed, first $(basename "$(head -1 "$OUT/failed")")"
    fi
    while IFS="$(printf '\t')" read -r root src obj set; do
        [ -s "$obj" ] || fail "no object for $(basename "$src")"
    done < "$OUT/jobs"
}

# util_lib (src/util/meson.build: an aarch64 Windows host uses the headless
# wsi files), dxmt_lib (src/dxmt/meson.build) and DXBCParser
# (libs/DXBCParser/meson.build), each in source order.
UTIL_SRC=(util_env.cpp util_string.cpp util_bloom.cpp util_futex.cpp thread.cpp
          com/com_guid.cpp com/com_private_data.cpp config/config.cpp log/log.cpp
          sha1/sha1.c sha1/sha1_util.cpp
          wsi_monitor_headless.cpp wsi_window_headless.cpp wsi_platform_win32.cpp)
DXMT_SRC=(dxmt_format dxmt_names dxmt_command_queue dxmt_command dxmt_capture dxmt_info
          dxmt_device dxmt_buffer dxmt_texture dxmt_context dxmt_dynamic dxmt_staging
          dxmt_hud_state dxmt_allocation dxmt_presenter dxmt_sampler
          dxmt_resource_initializer dxmt_mem_census dxmt_bcn dxmt_shader_cache)
PARSER_SRC=(DXBCUtils BlobContainer ShaderBinary)
# src/d3d11/meson.build: d3d11_src, then d3d10_src.
D3D11_SRC=(d3d11/d3d11_class_linkage d3d11/d3d11_device d3d11/d3d11_input_layout
           d3d11/d3d11_inspection d3d11/d3d11_query d3d11/d3d11_shader
           d3d11/d3d11_state_object d3d11/d3d11_swapchain d3d11/d3d11_texture
           d3d11/d3d11_buffer d3d11/d3d11 d3d11/d3d11_resource_helper
           d3d11/d3d11_resource_view_helper d3d11/d3d11_texture_device
           d3d11/d3d11_texture_linear d3d11/d3d11_texture_dynamic
           d3d11/d3d11_resource_staging d3d11/dxmt_resource_binding d3d11/d3d11_pipeline
           d3d11/d3d11_pipeline_gs d3d11/d3d11_pipeline_ts d3d11/d3d11_enumerable
           d3d11/d3d11_pipeline_cache d3d11/d3d11_context_imm d3d11/d3d11_context_def
           d3d11/d3d11_multithread d3d11/d3d11_fence
           d3d10/d3d10_buffer d3d10/d3d10_device d3d10/d3d10_state_object
           d3d10/d3d10_texture d3d10/d3d10_util d3d10/d3d10_view)
obj_name() { echo "$1" | tr '/.' '__'; }

UTIL_OBJ=(); PLAIN_UTIL_OBJ=(); DXMT_OBJ=(); PLAIN_DXMT_OBJ=(); PARSER_OBJ=(); PLAIN_OBJ=(); PATCHED_OBJ=()
for s in "${UTIL_SRC[@]}"; do   # madeira-bcd (2026-11-15): the submodule's util for the recipe DLL, the copy's for d3d11-src.dll
    o="$OUT/plain/obj/util_$(obj_name "$s").o"; job "$D" "$U/$s" "$o" util; PLAIN_UTIL_OBJ+=("$o")
    o="$OUT/obj/util_$(obj_name "$s").o"; job "$OUT/tree" "$OUT/tree/src/util/$s" "$o" util; UTIL_OBJ+=("$o")
done
for s in "${DXMT_SRC[@]}"; do
    o="$OUT/plain/obj/dxmt_$s.o"; job "$D" "$X/$s.cpp" "$o" dxmt; PLAIN_DXMT_OBJ+=("$o")
    o="$OUT/obj/dxmt_$s.o"; job "$OUT/tree" "$OUT/tree/src/dxmt/$s.cpp" "$o" dxmt; DXMT_OBJ+=("$o")
done
for s in "${PARSER_SRC[@]}"; do
    o="$OUT/obj/parser_$s.o"; job "$D" "$P/$s.cpp" "$o" parser; PARSER_OBJ+=("$o")
done
for s in "${D3D11_SRC[@]}"; do
    o="$OUT/plain/obj/$(obj_name "$s").o"; job "$D" "$D/src/$s.cpp" "$o" d3d11; PLAIN_OBJ+=("$o")
    o="$OUT/obj/$(obj_name "$s").o"; job "$OUT/tree" "$OUT/tree/src/$s.cpp" "$o" d3d11; PATCHED_OBJ+=("$o")
done
if [ "$LSFG_BRIDGE" = 1 ]; then   # madeira-bcd: the Lossless Scaling bridge, in d3d11-src.dll only
    o="$OUT/obj/d3d11_d3d11_lsfg_bridge.o"; job "$OUT/tree" "$OUT/tree/src/d3d11/d3d11_lsfg_bridge.cpp" "$o" d3d11; PATCHED_OBJ+=("$o")
fi
echo "compiling $(wc -l < "$OUT/jobs" | tr -d ' ') files, $JOBS at a time"
run_jobs
"$WINDRES" -i "$D/src/d3d11/version.rc" -o "$OUT/obj/version.o" 2>> "$OUT/build.err" || fail "windres version.rc failed"

# Thin archives in source order, as meson makes them ("csrDT"); the DXMT core
# twice, the submodule's for the unpatched DLL and the copy's for d3d11-src.dll.
"$AR" csrDT "$OUT/plain/libutil.a" "${PLAIN_UTIL_OBJ[@]}"
"$AR" csrDT "$OUT/libutil.a" "${UTIL_OBJ[@]}"
"$AR" csrDT "$OUT/plain/libdxmt.a" "${PLAIN_DXMT_OBJ[@]}"
"$AR" csrDT "$OUT/libdxmt.a" "${DXMT_OBJ[@]}"
"$AR" csrDT "$OUT/libDXBCParser.a" "${PARSER_OBJ[@]}"

# meson: the d3d11/d3d10 objects in order, the resource, the module definition
# file, the dependency libraries in d3d11's dependency order (dxgi, DXBCParser,
# dxmt, winemetal, util), util_dep's -lntdll, -static (libc++ in, UCRT through
# api-ms-win-crt-*), file alignment 4096 and meson's default Windows libraries.
link_dll() {  # link_dll <output> <libdxmt.a> <module definition file> <objects...>
    local out="$1" dxmt="$2" def="$3"; shift 3
    local util="${dxmt%/libdxmt.a}/libutil.a"   # madeira-bcd (2026-11-15): plain/libutil.a (the submodule's util) beside plain/libdxmt.a
    "$CXX" -shared -o "$out" "$@" "$OUT/obj/version.o" "$def" \
        "$OUT/libdxgi.a" "$OUT/libDXBCParser.a" "$dxmt" -L"$OUT" -lwinemetal "$util" -lntdll \
        -static -Wl,--file-alignment=4096 \
        -lkernel32 -luser32 -lgdi32 -lwinspool -lshell32 -lole32 -loleaut32 -luuid -lcomdlg32 -ladvapi32 \
        2>> "$OUT/build.err" || { grep -m 20 "error" "$OUT/build.err"; fail "linking $(basename "$out") failed"; }
}
link_dll "$OUT/plain/d3d11.dll" "$OUT/plain/libdxmt.a" "$D/src/d3d11/d3d11.def" "${PLAIN_OBJ[@]}"
link_dll "$OUT/d3d11.dll" "$OUT/libdxmt.a" "$PATCHED_DEF" "${PATCHED_OBJ[@]}"   # madeira-bcd: the copy's d3d11.def names the bridge's exports

# The new DLL must export exactly what upstream's does, and import from the
# same DLLs (DXGI.DLL, winemetal.dll, the system and UCRT ones).
exports "$SHIP/d3d11.dll" > "$OUT/exports.upstream"
# madeira-bcd: except the Lossless Scaling bridge's three (tools/patch-d3d11-src-lsfg-bridge.py), which must be there with the
# bridge and absent without it.
exports "$OUT/d3d11.dll" > "$OUT/exports.built.all"
grep -vxE 'DXMTLsfg(Begin|Run|Abort)' "$OUT/exports.built.all" > "$OUT/exports.built"
BRIDGE_EXPORTS=$(grep -cxE 'DXMTLsfg(Begin|Run|Abort)' "$OUT/exports.built.all" || true)
if [ "$LSFG_BRIDGE" = 1 ]; then
    [ "$BRIDGE_EXPORTS" = 3 ] || fail "the Lossless Scaling bridge's three exports are not in the result ($BRIDGE_EXPORTS of 3)"
    LC_ALL=C grep -aqF "[lsfg] (Direct3D 12 bridge)" "$OUT/d3d11.dll" || fail "the Lossless Scaling bridge is not in the result"
else
    [ "$BRIDGE_EXPORTS" = 0 ] || fail "the result exports the Lossless Scaling bridge although its patch did not apply"
fi
[ -s "$OUT/exports.upstream" ] || fail "could not read the exports of the committed d3d11.dll"
diff "$OUT/exports.upstream" "$OUT/exports.built" > "$OUT/exports.diff" \
    || { cat "$OUT/exports.diff"; fail "its exports differ from the committed d3d11.dll"; }
imports() { "$READOBJ" --coff-imports "$1" | awk '$1 == "Name:" { print $2 }' | sort -u; }
imports "$SHIP/d3d11.dll" > "$OUT/imports.upstream"
imports "$OUT/d3d11.dll" > "$OUT/imports.built"
diff "$OUT/imports.upstream" "$OUT/imports.built" > "$OUT/imports.diff" \
    || { cat "$OUT/imports.diff"; fail "it imports from other DLLs than the committed d3d11.dll"; }
"$READOBJ" --file-headers "$OUT/d3d11.dll" | grep -q "IMAGE_FILE_MACHINE_ARM64EC" || fail "the result is not an ARM64EC image"
LC_ALL=C grep -aqF "$MARK" "$OUT/d3d11.dll" || fail "the SwapDeviceContextState patch is not in the result"
# The unpatched build may carry a marker only when the pin's own source has it.
if [ "$PIN_SWAP" = 0 ] && LC_ALL=C grep -aqF "$MARK" "$OUT/plain/d3d11.dll"; then
    fail "the unpatched build carries the patch marker: the submodule is not pristine"
fi
if [ -n "$SMALL_RINGS" ]; then
    LC_ALL=C grep -aqF "[small-rings] madeira-bcd" "$OUT/d3d11.dll" || fail "the small staging rings patch is not in the result"
fi
if [ "$PIN_RINGS" = 0 ] && LC_ALL=C grep -aqF "[small-rings] madeira-bcd" "$OUT/plain/d3d11.dll"; then
    fail "the unpatched build carries the small rings marker: the submodule is not pristine"
fi
for ((i = 1; i < ${#BCD_PATCHES[@]}; i += 2)); do
    LC_ALL=C grep -aqF "${BCD_PATCHES[$i]}" "$OUT/d3d11.dll" || fail "${BCD_PATCHES[$((i - 1))]} is not in the result (no \"${BCD_PATCHES[$i]}\")"
    if LC_ALL=C grep -aqF "${BCD_PATCHES[$i]}" "$OUT/plain/d3d11.dll"; then
        fail "the unpatched build carries \"${BCD_PATCHES[$i]}\": the submodule is not pristine"
    fi
done
# madeira-bcd (2026-11-15): tools/patch-d3d11-src-all-arch.py opens three fixes at once; the loop above checked the first one's marker.
for m in "[idx-align] madeira-bcd" "[vb-align] madeira-bcd slot"; do
    LC_ALL=C grep -aqF "$m" "$OUT/d3d11.dll" || fail "tools/patch-d3d11-src-all-arch.py's \"$m\" is not in the result"
    LC_ALL=C grep -aqF "$m" "$OUT/plain/d3d11.dll" && fail "the unpatched build carries \"$m\": the 64-bit build compiled the i386-only code"
done
if [ "$FRESH_SHADERS" = 1 ]; then
    LC_ALL=C grep -aqF "[dxmt-shaders] madeira-bcd" "$OUT/d3d11.dll" || fail "the [dxmt-shaders] switch is not in the result"
    LC_ALL=C grep -aqF "[dxmt-shaders] madeira-bcd" "$OUT/plain/d3d11.dll" && fail "the unpatched build carries the [dxmt-shaders] switch"
fi
LC_ALL=C grep -aqF "$VER" "$OUT/d3d11.dll" || fail "the DXMT version string is not in the result"
# A marker alone cannot prove the generated entry ABI or the 45-word table.
python3 "$R/tests/host/check-x64-graphics-entry.py" --d3d11 "$OUT/d3d11.dll" \
    || fail "the x64 D3D11 swapchain entries failed validation"

# The recipe check: the unpatched link against upstream's binary. Same
# symbols at the same addresses = same code and layout (only the timestamp and
# the build id can differ). Reported, never fatal.
sort "$OUT/nm.ship" > "$OUT/plain/nm.upstream"
"$NM" --defined-only "$OUT/plain/d3d11.dll" | sort > "$OUT/plain/nm.built"
TOTAL=$(wc -l < "$OUT/plain/nm.upstream" | tr -d ' ')
BUILT=$(wc -l < "$OUT/plain/nm.built" | tr -d ' ')
SAME=$(comm -12 "$OUT/plain/nm.upstream" "$OUT/plain/nm.built" | wc -l | tr -d ' ')
awk '{ print $2, $3 }' "$OUT/plain/nm.upstream" | sort > "$OUT/plain/names.upstream"
awk '{ print $2, $3 }' "$OUT/plain/nm.built" | sort > "$OUT/plain/names.built"
NAMES=$(comm -12 "$OUT/plain/names.upstream" "$OUT/plain/names.built" | wc -l | tr -d ' ')
if [ "$TOTAL" -gt 0 ] && [ "$SAME" = "$TOTAL" ] && [ "$BUILT" = "$TOTAL" ]; then
    MATCH="reproduces upstream's d3d11.dll without the patch ($TOTAL symbols at the same addresses)"
else
    MATCH="does NOT reproduce upstream's d3d11.dll without the patch ($SAME of $TOTAL symbols at the same address, $NAMES of $TOTAL names present; built has $BUILT)"
    echo "::warning::d3d11.dll source build $MATCH: the committed binary was built from other sources, flags or toolchain, so d3d11-src.dll may differ from it in more than SwapDeviceContextState -- compare before relying on it ($OUT/plain)"
fi

if [ "${D3D11_NO_SHIP:-0}" = "1" ]; then
    echo "d3d11.dll built at $OUT/d3d11.dll (not shipped, D3D11_NO_SHIP=1; DXMT $VER$SMALL_RINGS$BCD_NOTE, $METAL_NOTE); the recipe $MATCH"
    exit 0
fi
cp "$OUT/d3d11.dll" "$DEST.tmp" && mv -f "$DEST.tmp" "$DEST" || fail "copying into the bundle failed"
echo "::notice::d3d11-src.dll built from DXMT $VER with SwapDeviceContextState$SMALL_RINGS$BCD_NOTE ($(wc -c < "$DEST" | tr -d ' ') bytes, exports and imported DLLs = upstream's; $METAL_NOTE) and shipped next to upstream's d3d11.dll, which stays the default (env.MADEIRA_D3D11_SRC = 1 selects it); the recipe $MATCH"
