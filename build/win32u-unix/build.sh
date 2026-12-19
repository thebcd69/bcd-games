#!/bin/bash
# Portions copyright 2026 125hz: code taken from https://github.com/willfaust/Madeira (pull request #353)
# under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Build Wine's win32u unix side as a static lib for iOS (aarch64).
# Mirrors build/ntdll-unix/build.sh — compiles unpatched upstream .c files
# with iOS clang, per-file overrides go in this dir.
#
# Phase 3D step 1: just get every file compiling. All SONAME_LIB*
# deps (freetype, fontconfig, egl, vulkan) forced undefined for now;
# those code paths fall back to stubs.
set -e

BUILD_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$BUILD_DIR/../.." && pwd)"
WINE_SRC="$REPO_ROOT/wine"
WINE_BUILD="$WINE_SRC/build-macos"
NTDLL_SHIMS="$REPO_ROOT/build/ntdll-unix/shims"
SDK=$(xcrun --sdk iphoneos --show-sdk-path)
OBJ_DIR="$BUILD_DIR/obj"
APP_LIB="$REPO_ROOT/app/Madeira/libwin32u_unix.a"

mkdir -p "$OBJ_DIR"

SUCCEEDED=0
FAILED=0
FAILED_FILES=""
OBJECTS=()

FREETYPE_DIR="$REPO_ROOT/build/freetype-ios"

compile_one() {
    local src=$1
    local name=$2
    shift 2
    echo -n "  $name... "

    if xcrun -sdk iphoneos clang \
        -arch arm64 -isysroot "$SDK" -miphoneos-version-min=17.0 \
        -O2 -fPIC -fvisibility=hidden -fno-stack-protector -fno-strict-aliasing \
        -Werror=implicit-function-declaration -Werror=int-conversion -Werror=incompatible-pointer-types \
        -include "$BUILD_DIR/config_ios.h" \
        -include "$REPO_ROOT/build/ntdll-unix/shims/wine_ios_exit.h" \
        -I"$BUILD_DIR" \
        -I"$WINE_BUILD/include" \
        -I"$NTDLL_SHIMS" \
        -I"$WINE_BUILD/dlls/win32u" -I"$WINE_SRC/dlls/win32u" \
        -I"$WINE_BUILD/include" -I"$WINE_SRC/include" \
        -D__WINESRC__ -D_WIN32U_ \
        -D_ACRTIMP= -DWINBASEAPI= \
        -DSYSTEMDLLPATH=\"\" \
        -DWINE_UNIX_LIB -DWINE_IOS=1 \
        -D__wine_unix_lib_init=win32u_unix_lib_init \
        -USONAME_LIBFREETYPE \
        -USONAME_LIBFONTCONFIG \
        -USONAME_LIBEGL \
        -USONAME_LIBVULKAN \
        -USONAME_LIBGNUTLS \
        -UHAVE_FT2BUILD_H \
        "$@" \
        -c "$src" -o "$OBJ_DIR/$name.o" 2>"$OBJ_DIR/$name.err"; then
        echo "OK"
        OBJECTS+=("$OBJ_DIR/$name.o")
        SUCCEEDED=$((SUCCEEDED + 1))
    else
        echo "FAILED"
        FAILED=$((FAILED + 1))
        FAILED_FILES="$FAILED_FILES $name"
    fi
}

echo "=== Building win32u unix (iOS) ==="

# All *.c files except main.c (main.c is the PE side entry — lives in win32u.dll).
# dibdrv/*.c compile as their own translation units.
for src in "$WINE_SRC"/dlls/win32u/*.c "$WINE_SRC"/dlls/win32u/dibdrv/*.c; do
    name=$(basename "$src" .c)

    # main.c is PE-side (DllMain, syscall PE wrappers) — skip.
    [ "$name" = "main" ] && continue

    # dibdrv file collisions: prefix them so we don't overwrite dc.o/bitblt.o/objects.o
    if [[ "$src" == *"/dibdrv/"* ]]; then
        name="dibdrv_$name"
    fi

    # Per-file iOS overrides (analogous to ntdll-unix's pattern).
    case "$name" in
        opengl)
            # Modified by BCD on 2026-12-16. Keep WiniosGL on its matching driver ABI.
            compile_one "$BUILD_DIR/opengl_compat.c" "opengl"
            continue
            ;;
        class)
            compile_one "$BUILD_DIR/class_ios.c" "class"
            continue
            ;;
        winstation)
            compile_one "$BUILD_DIR/winstation_ios.c" "winstation"
            continue
            ;;
        sysparams)
            compile_one "$BUILD_DIR/sysparams_ios.c" "sysparams"
            continue
            ;;
        defwnd)
            compile_one "$BUILD_DIR/defwnd_ios.c" "defwnd"
            continue
            ;;
        driver)
            compile_one "$BUILD_DIR/driver_ios.c" "driver"
            continue
            ;;
        message)
            compile_one "$BUILD_DIR/message_ios.c" "message"
            continue
            ;;
        d3dkmt)
            # madeira-bcd: wraps upstream d3dkmt.c -- [vkmt] trace of the
            # adapter entry points and the opt-in MADEIRA_KMT_ADAPTER adapter
            # (header comment in d3dkmt_ios.c).
            compile_one "$BUILD_DIR/d3dkmt_ios.c" "d3dkmt"
            continue
            ;;
        vulkan)
            # madeira-bcd (Windows Vulkan, docs/BUILDING.md 6c): wraps upstream vulkan.c. The Vulkan library is opened from
            # $MADEIRA_VULKAN_LIBRARY (WineProcessBridge.m sets it only for a game whose file has vulkan = moltenvk; unset =
            # Vulkan off, as before) and the winios Vulkan surface driver (VK_KHR_win32_surface on VK_EXT_metal_surface) is
            # added (vulkan_surface_ios.c, included by vulkan_ios.c; see the header comment there).
            compile_one "$BUILD_DIR/vulkan_ios.c" "vulkan"
            continue
            ;;
        syscall)
            # Wraps upstream syscall.c and adds win32u_zero_bits(), the
            # allocation ceiling of the calling pseudo-process (see the
            # header comment in syscall_ios.c).
            compile_one "$BUILD_DIR/syscall_ios.c" "syscall"
            continue
            ;;
        font)
            compile_one "$BUILD_DIR/font_ios.c" "font"
            continue
            ;;
        freetype)
            # Statically-linked freetype (build/freetype-ios). The wrapper
            # re-defines HAVE_FT2BUILD_H itself; config_ios.h's #undefs win
            # for every other TU.
            compile_one "$BUILD_DIR/freetype_ios.c" "freetype" \
                -I"$FREETYPE_DIR/build/include" \
                -I"$REPO_ROOT/research/freetype/include"
            continue
            ;;
    esac

    compile_one "$src" "$name"
done

# madeira-bcd: the winios OpenGL driver (WGL over Mesa/Zink on MoltenVK, or Apple's OpenGL ES; the app half is
# app/Madeira/Winios/WiniosGL.m). Installed by driver_ios.c only for a session with gl-backend = zink or gles.
compile_one "$BUILD_DIR/opengl_ios.c" "opengl_ios"

echo ""
echo "Results: $SUCCEEDED succeeded, $FAILED failed"
if [ -n "$FAILED_FILES" ]; then
    echo "Failed:$FAILED_FILES"
fi

if [ $FAILED -gt 0 ]; then
    echo ""
    echo "(not linking — errors in $OBJ_DIR/<name>.err)"
    exit 1
fi

echo ""
echo "=== Building libwin32u_unix.a ==="
# Modified by BCD on 2026-12-16.
# Build a fresh archive from this invocation's objects only. Updating the previous
# merged archive with ar would retain all its FreeType members on every rebuild.
# The iOS wrapper takes direct references to FT_* and requires the static library.
if [ ! -f "$FREETYPE_DIR/build/libfreetype.a" ]; then
    echo "Missing iOS FreeType library at $FREETYPE_DIR/build/libfreetype.a" >&2
    exit 1
fi
ZERO_AR_DATE=1 libtool -static -o "$OBJ_DIR/libwin32u_unix.a" "${OBJECTS[@]}" "$FREETYPE_DIR/build/libfreetype.a"
echo "merged libfreetype.a"

echo "Copying to app..."
cp "$OBJ_DIR/libwin32u_unix.a" "$APP_LIB"
echo "libwin32u_unix.a: $(wc -c < "$APP_LIB" | tr -d ' ') bytes"
echo "Done!"
