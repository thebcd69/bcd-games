#!/bin/bash
# Modified by BCD 2026-12-16 for the shared iOS Metal Shader Converter 4.0 beta 4.
# Resolve the Metal Shader Converter dependency for the madeira-d3d12 track.
#
# What the app build needs is in the repository, each file hash-checked here:
#   - the converter's public headers (Apache-2.0), vendored unchanged in
#     madeira-d3d12/third_party/metal-shader-converter;
#   - the iOS library, app/Madeira/d3d12/libmetalirconverter.dylib
#     (distributed under Apple's agreement, see app/Madeira/d3d12/NOTICE.txt).
# Apple's installer package is only needed for the macOS host tools (the
# macOS dylib); it stays local and is never vendored. When it is present its
# hash is checked and its headers must match the vendored copy exactly.
#
# Sourcing this script exports:
#   MSC_INCLUDE   public headers (always)
#   MSC_LIB_IOS   iOS arm64 dylib, what ships in the app (always)
#   MSC_HAVE_PKG  1 when the installer package was found and verified, else 0
#   MSC_ROOT      extraction root                        (package only, else "")
#   MSC_PAYLOAD   .../MetalShaderConverter.pkg/Payload    (package only, else "")
#   MSC_LIB_MACOS macOS universal dylib, host tools only  (package only, else "")
#
# Set MADEIRA_MSC_ROOT to an existing extraction to skip re-extracting.
# On failure it prints why and returns 1 when sourced (exits 1 when run), so a
# caller can report it instead of dying silently.
set -eu
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

_msc_fail() {
    echo "deps: $*" >&2
    return 1
}

_msc_resolve() {
    local vend="$REPO_ROOT/madeira-d3d12/third_party/metal-shader-converter"
    local ios_lib="$REPO_ROOT/app/Madeira/d3d12/libmetalirconverter.dylib"
    # Pinned in MADEIRA_NATIVE_D3D12_EXECUTION_DESIGN.md section 2. A different
    # converter is a different compiler and invalidates every cached shader.
    local pkg="${MADEIRA_MSC_PACKAGE:-$REPO_ROOT/research/GPTK/Metal Shader Converter 4.0 beta 4.pkg}"
    local pkg_sha="7501f6d25dac3d15b34cc3bdab955340d70672699c331fa18fa35984762dab05"
    local ios_lib_sha="502e2fcd1b88dcf7de3e4f794cb834577db961b4089777bc7bbc30d2fe824179"
    local mac_sha="cfb74a34127b98f29e7d1dfa1a4622f6276954fb51d235e66f9c535e27591b48"
    local have cand d

    [[ -f "$vend/SHA256SUMS" ]] || { _msc_fail "missing $vend/SHA256SUMS"; return 1; }
    (cd "$vend" && shasum -a 256 -c --quiet SHA256SUMS >/dev/null 2>&1) ||
        { _msc_fail "vendored converter headers do not match $vend/SHA256SUMS"; return 1; }
    MSC_INCLUDE="$vend/include"

    [[ -f "$ios_lib" ]] || { _msc_fail "missing $ios_lib"; return 1; }
    have="$(shasum -a 256 "$ios_lib" | cut -d' ' -f1)"
    [[ "$have" == "$ios_lib_sha" ]] ||
        { _msc_fail "$ios_lib hash mismatch (expected $ios_lib_sha, found $have)"; return 1; }
    MSC_LIB_IOS="$ios_lib"

    MSC_HAVE_PKG=0 MSC_ROOT="" MSC_PAYLOAD="" MSC_LIB_MACOS=""
    if [[ ! -f "$pkg" ]]; then
        [[ -z "${MADEIRA_MSC_PACKAGE:-}" ]] || { _msc_fail "missing $pkg"; return 1; }
        return 0
    fi

    have="$(shasum -a 256 "$pkg" | cut -d' ' -f1)"
    [[ "$have" == "$pkg_sha" ]] ||
        { _msc_fail "converter package hash mismatch (expected $pkg_sha, found $have)"; return 1; }
    MSC_ROOT="${MADEIRA_MSC_ROOT:-}"
    # A cache from an older package can have the same directory names.
    _msc_matches() {
        local bin="$1/MetalShaderConverter.pkg/Payload/usr/local"
        [[ -f "$bin/lib/libmetalirconverter.dylib" && -f "$bin/lib_iOS/libmetalirconverter.dylib" ]] &&
            [[ "$(shasum -a 256 < "$bin/lib/libmetalirconverter.dylib" | cut -d' ' -f1)" == "$mac_sha" ]] &&
            [[ "$(shasum -a 256 < "$bin/lib_iOS/libmetalirconverter.dylib" | cut -d' ' -f1)" == "$ios_lib_sha" ]] &&
            diff -rq "$bin/include" "$MSC_INCLUDE" >/dev/null
    }
    if [[ -n "$MSC_ROOT" ]]; then
        _msc_matches "$MSC_ROOT" || { _msc_fail "stale or damaged converter extraction"; return 1; }
    else
        for cand in /private/tmp/madeira-msc-*/expanded; do
            if _msc_matches "$cand"; then MSC_ROOT="$cand"; break; fi
        done
    fi
    if [[ -z "$MSC_ROOT" ]]; then
        d="$(mktemp -d /private/tmp/madeira-msc-XXXXXX)"
        echo "deps: expanding converter package into $d/expanded" >&2
        pkgutil --expand-full "$pkg" "$d/expanded" >/dev/null
        MSC_ROOT="$d/expanded"
        _msc_matches "$MSC_ROOT" || { _msc_fail "unexpected extracted converter"; return 1; }
    fi
    MSC_PAYLOAD="$MSC_ROOT/MetalShaderConverter.pkg/Payload"
    MSC_LIB_MACOS="$MSC_PAYLOAD/usr/local/lib/libmetalirconverter.dylib"
    [[ -e "$MSC_LIB_MACOS" ]] || { _msc_fail "extraction incomplete, missing $MSC_LIB_MACOS"; return 1; }
    # One converter version everywhere: the package's headers must be the vendored ones.
    diff -rq "$MSC_PAYLOAD/usr/local/include" "$MSC_INCLUDE" >/dev/null ||
        { _msc_fail "package headers differ from the vendored copy; run build/madeira-d3d12/fetch-converter.sh"; return 1; }
    MSC_HAVE_PKG=1
}

_msc_resolve || return 1 2>/dev/null || exit 1
export MSC_INCLUDE MSC_LIB_IOS MSC_HAVE_PKG MSC_ROOT MSC_PAYLOAD MSC_LIB_MACOS
