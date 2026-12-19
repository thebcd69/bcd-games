#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Run after prepare.py. Only writes to the lab. Do not use sync-tree or run.sh here.
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
LAB=$(cd "${1:?lab path required}" && pwd)
W="$LAB/src/wine-12.0-rc2"
B="$LAB/engine"
test -s "$LAB/source.sha256" && test -d "$B/build" && test -f "$W/configure" || exit 2
test "$(cat "$LAB/source.sha256")" = "0e4c8123a2ba8566712be857b0167d746fcb2a9c41d350163edb07f6d515f278"
export PATH="/opt/homebrew/opt/bison/bin:$PATH"
jobs="${JOBS:-6}"
python3 -B "$D/editions.py" enable "$W"
mkdir -p "$W/build-native"
(
    cd "$W/build-native"
    if [ ! -f Makefile ]; then ../configure; fi
    make -j"$jobs" tools/all tools/widl/all tools/winebuild/all tools/winegcc/all tools/wrc/all tools/wmc/all include/all nls/all
)
export MINGW="$B/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin"
export PATH="$MINGW:$PATH"
for arch in macos arm64ec aarch64 i386; do
    mkdir -p "$W/build-$arch"
    cd "$W/build-$arch"
    # Reconfigure old lab caches just once if an additional target is missing.
    case "$arch" in
        aarch64) expected=programs/iexplore/aarch64-windows/iexplore.exe ;;
        arm64ec) expected=dlls/msvcr70/arm64ec-windows/msvcr70.dll ;;
        i386) expected=dlls/kerberos/i386-windows/kerberos.dll ;;
        *) expected= ;;
    esac
    if [ ! -f Makefile ] || { [ -n "$expected" ] && ! grep -Fq "$expected:" Makefile; }; then
        if [ "$arch" = macos ]; then
            cc="xcrun -sdk iphoneos clang -arch arm64 -miphoneos-version-min=17.0"
            args=(--enable-win64 --disable-tests CC="$cc" CROSSCC="$cc" --host=aarch64-apple-darwin
                  --build=x86_64-apple-darwin --without-{freetype,fontconfig,x,opengl,vulkan,gnutls,pcsclite,usb,v4l2,gphoto,inotify,sane,pulse,alsa,oss,capi,cups,krb5,ldap,netapi,sdl,udev,unwind})
        else
            args=(--enable-archs="$arch" --enable-winegstreamer --without-x --disable-tests --without-freetype --without-gnutls)
            if [ "$arch" = aarch64 ]; then
                args+=(--enable-{conhost,rpcss,services,wineboot,iexplore}=aarch64)
            elif [ "$arch" = i386 ]; then
                args+=(--enable-kerberos=i386)
            fi
        fi
        ../configure "${args[@]}" --with-wine-tools="$W/build-native"
    fi
    # actxprxy's generated IDL proxies include other generated headers
    # (htiface -> htiframe). Build those first on every architecture,
    # including on an interrupted or strictly serial PE build.
    make -j"$jobs" include/all
    if [ "$arch" = macos ]; then
        if ! grep -q 'BCD iOS' include/config.h; then
            cat >> include/config.h <<'CFG'

/* BCD iOS */
#undef HAVE_PIPE2
#undef HAVE_GETATTRLIST
#ifndef D_TAPE
#define D_TAPE 1
#define D_DISK 2
#define D_TTY 3
#endif
#ifndef SONAME_LIBGNUTLS
#define SONAME_LIBGNUTLS "libgnutls.so.30"
#endif
#define HAVE_GNUTLS_CIPHER_INIT 1
CFG
        fi
        (cd "$B"
         for host in wineserver ntdll-unix win32u-unix; do
             bash "build/$host/build.sh"
         done)
        ASAN_OPTIONS=symbolize=0 python3 -B "$D/check-asf-stream.py" \
            "$B/build/ntdll-unix/winedmo_unixlib_ios.c" "$W/dlls/winedmo/unixlib.h"
        python3 -B "$D/check-context.py" "$B/build/ntdll-unix/signal_arm64_ios.c" "$W/dlls/ntdll"
        python3 -B "$D/check-wow64-cpu.py" "$W/dlls/ntdll"
        python3 "$D/check-win32u-port.py" --engine "$B" --source "$D/../.."
    else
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
            # The HTML host uses the cache already managed by BCD. Its
            # 64-bit control.exe must never replace WoW64 Control Panel.
            html_targets=$(python3 -B "$D/gecko.py")
            while read -r target; do targets+=("$target"); done <<< "$html_targets"
        fi
        test "${#targets[@]}" -gt 0
        if [ "$arch" = arm64ec ] || [ "$arch" = i386 ]; then
            # BCD 2026-12-16. Both ASF handlers can now use the matching
            # winedmo guest table. Keep the generic and MP4 sources unchanged.
            asf_tool="$D/../../tools/patch-wine-mfasfsrcsnk-winedmo.py"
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
            make -f Makefile.bcd-asf -j"$jobs" "${targets[@]}"
            if [ "$arch" = arm64ec ]; then
                python3 -B "$asf_tool" --verify dlls/mfasfsrcsnk/arm64ec-windows/mfasfsrcsnk.dll
            else
                python3 -B "$D/check-media32.py" "$PWD" --dll dlls/mfasfsrcsnk/i386-windows/mfasfsrcsnk.dll
            fi
        else
            make -j"$jobs" "${targets[@]}"
        fi
        if [ "$arch" = arm64ec ] || [ "$arch" = aarch64 ]; then
            python3 -B "$D/profiles.py" "$W" "$arch"
        fi
    fi
done
python3 -B "$D/check-vulkan.py" --engine "$B"
python3 -B "$D/package.py" "$LAB" "${2:?path to prepared BCD backends required}" "$MINGW/llvm-strip"
python3 -B "$D/check-routes.py" --engine "$B" --backends "$2"
