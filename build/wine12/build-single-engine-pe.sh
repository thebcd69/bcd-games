#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Build Wine 12.0-rc2 PE modules (arm64ec, aarch64, i386) from the pinned wine/ submodule
# directly inside wine/build-<arch>, with BCD's ASF, Win64 CRT ABI, Gecko, Vulkan and
# selectable profile variants.
# Usage: bash build/wine12/build-single-engine-pe.sh [arm64ec|aarch64|i386|all]
set -euo pipefail

D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
R="$(cd "$D/../.." && pwd)"
W="$R/wine"
MINGW="${MINGW:-$R/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin}"
export PATH="/opt/homebrew/opt/bison/bin:$MINGW:$PATH"
JOBS="${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || echo 8)}"
MODE="${1:-all}"

[ -f "$W/configure" ] && [ -f "$W/VERSION" ] || { echo "Missing Wine 12 source at $W" >&2; exit 2; }
[ -x "$W/build-native/tools/widl/widl" ] || { echo "Missing native Wine tools in $W/build-native" >&2; exit 2; }
[ -x "$MINGW/arm64ec-w64-mingw32-clang" ] || { echo "Missing llvm-mingw at $MINGW" >&2; exit 2; }

restore_editions() {
    git -C "$W" checkout -- \
        dlls/msvcp70/Makefile.in dlls/msvcp71/Makefile.in \
        dlls/msvcr70/Makefile.in dlls/msvcr71/Makefile.in \
        dlls/msvcrt20/Makefile.in dlls/msvcrt40/Makefile.in \
        programs/iexplore/Makefile.in 2>/dev/null || true
}
trap restore_editions EXIT

python3 -B "$D/editions.py" enable "$W"

case "$MODE" in
    all) ARCHES=(arm64ec aarch64 i386) ;;
    arm64ec|aarch64|i386) ARCHES=("$MODE") ;;
    *) echo "Unknown arch: $MODE" >&2; exit 2 ;;
esac

for arch in "${ARCHES[@]}"; do
    B="$W/build-$arch"
    mkdir -p "$B"
    cd "$B"
    case "$arch" in
        aarch64) expected=programs/iexplore/aarch64-windows/iexplore.exe ;;
        arm64ec) expected=dlls/msvcr70/arm64ec-windows/msvcr70.dll ;;
        i386) expected=dlls/kerberos/i386-windows/kerberos.dll ;;
    esac
    if [ ! -f Makefile ] || ! grep -Fq "$expected:" Makefile; then
        args=(--enable-archs="$arch" --enable-winegstreamer --without-x --disable-tests --without-freetype --without-gnutls)
        if [ "$arch" = aarch64 ]; then
            args+=(--enable-{conhost,rpcss,services,wineboot,iexplore}=aarch64)
        elif [ "$arch" = i386 ]; then
            args+=(--enable-kerberos=i386)
        fi
        echo "=== Configuring Wine 12 PE ($arch) ==="
        ../configure "${args[@]}" --with-wine-tools="$W/build-native"
    fi

    echo "=== Building Wine 12 headers ($arch) ==="
    make -j"$JOBS" include/all

    if [ "$arch" = arm64ec ] && [ ! -L dlls/stdole2.tlb/aarch64-windows ]; then
        mkdir -p dlls/stdole2.tlb
        ln -s arm64ec-windows dlls/stdole2.tlb/aarch64-windows
    fi

    targets=()
    while read -r a file target; do
        if [ "$a" = "$arch" ]; then targets+=("$target"); fi
    done < "$D/modules.tsv"
    if [ "$arch" != aarch64 ]; then
        targets+=("dlls/winevulkan/$arch-windows/winevulkan.dll" "dlls/vulkan-1/$arch-windows/vulkan-1.dll")
    fi
    if [ "$arch" = arm64ec ]; then
        html_targets=$(python3 -B "$D/gecko.py")
        while read -r target; do targets+=("$target"); done <<< "$html_targets"
        targets+=("libs/winecrt0/arm64ec-windows/libwinecrt0.a" "dlls/ntdll/arm64ec-windows/libntdll.a")
    elif [ "$arch" = i386 ]; then
        targets+=("libs/winecrt0/i386-windows/libwinecrt0.a" "dlls/ntdll/i386-windows/libntdll.a" "dlls/dbghelp/i386-windows/libdbghelp.a")
    fi
    test "${#targets[@]}" -gt 0

    echo "=== Building ${#targets[@]} Wine 12 PE targets ($arch, -j$JOBS) ==="
    if [ "$arch" = arm64ec ] || [ "$arch" = i386 ]; then
        asf_tool="$R/tools/patch-wine-mfasfsrcsnk-winedmo.py"
        mkdir -p bcd-asf/dlls/mfsrcsnk
        cp ../dlls/mfsrcsnk/media_source.c bcd-asf/dlls/mfsrcsnk/media_source.c
        python3 -B "$asf_tool" bcd-asf
        python3 -B - "$arch" <<'ASF'
from pathlib import Path
import sys
arch = sys.argv[1]
source = 'dlls/mfsrcsnk/media_source.c'
original = '../' + source
recipe = (f'dlls/mfasfsrcsnk/{arch}-windows/media_source.o: ' + original + '\n'
          f'\t$({arch}_CC) -c -o $@ ' + original + ' ')
text = Path('Makefile').read_text()
if text.count(recipe) != 1:
    raise SystemExit('Unexpected RC2 ASF compile recipe')
Path('Makefile.bcd-asf').write_text(text.replace(recipe, recipe.replace(original, 'bcd-asf/' + source)))
ASF
        if [ "$arch" = arm64ec ]; then
            python3 -B "$D/editions.py" win64 "$PWD"
        fi
        make -f Makefile.bcd-asf -j"$JOBS" "${targets[@]}"
        if [ "$arch" = arm64ec ]; then
            python3 -B "$asf_tool" --verify dlls/mfasfsrcsnk/arm64ec-windows/mfasfsrcsnk.dll
        else
            python3 -B "$D/check-media32.py" "$PWD" --dll dlls/mfasfsrcsnk/i386-windows/mfasfsrcsnk.dll
        fi
    else
        make -j"$JOBS" "${targets[@]}"
    fi

    if [ "$arch" = arm64ec ] || [ "$arch" = aarch64 ]; then
        echo "=== Building Wine 12 selectable profiles ($arch) ==="
        python3 -B "$D/profiles.py" "$W" "$arch"
    fi
done
