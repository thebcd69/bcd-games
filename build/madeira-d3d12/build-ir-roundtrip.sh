#!/usr/bin/env bash
# Modified by BCD on 2026-12-16 to build the current host shader service.
# Offline proof that runtime DXIL conversion works on a Mac.
#
# Runs the same service the device uses over the same argument struct, so a
# broken conversion is caught here rather than by an empty window on a phone.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$DIR/../.." && pwd)"
source "$DIR/deps.sh"
[[ "$MSC_HAVE_PKG" == 1 ]] || { echo "$(basename "$0"): needs the macOS converter library from Apple's installer package (see deps.sh)" >&2; exit 1; }

[[ -f "$REPO_ROOT/dxmt/include/native/directx/d3d11.h" ]] || {
    echo "Missing DXMT's pinned dxmt/include/native/directx submodule." >&2
    exit 1
}

R="$REPO_ROOT/madeira-d3d12"
OUT="${OUT:-$DIR/out}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
SDKROOT="$(xcrun --sdk macosx --show-sdk-path)"
export SDKROOT

# The application build prepares llvm-tblgen on the Mac, then builds LLVM
# libraries for iOS. Host binaries need their own LLVM 15 libraries. Reuse a
# prepared host tree or build the missing components locally under OUT.
LLVM_SRC="${LLVM_SRC:-$REPO_ROOT/toolchains/llvm-project/llvm}"
HOST="$REPO_ROOT/toolchains/llvm-host-build"
if [[ -n "${LLVM_HOST_BUILD:-}" ]]; then
    HOST="$LLVM_HOST_BUILD"
elif [[ ! -f "$HOST/lib/libLLVMPasses.a" || ! -f "$HOST/lib/libLLVMBitWriter.a" ]]; then
    [[ -f "$LLVM_SRC/CMakeLists.txt" ]] || {
        echo "Need LLVM 15 sources in LLVM_SRC or a prepared LLVM_HOST_BUILD." >&2
        exit 1
    }
    options=(-DLLVM_TARGETS_TO_BUILD= -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF)
    if [[ -x "$HOST/bin/llvm-tblgen" ]]; then options+=("-DLLVM_TABLEGEN=$HOST/bin/llvm-tblgen"); fi
    HOST="$OUT/llvm-host"
    cmake -S "$LLVM_SRC" -B "$HOST" -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=/usr/bin/clang -DCMAKE_CXX_COMPILER=/usr/bin/clang++ \
        "${options[@]}"
    cmake --build "$HOST" --target LLVMPasses LLVMBitWriter
fi
[[ -f "$HOST/lib/cmake/llvm/LLVMConfig.cmake" && -f "$HOST/lib/libLLVMPasses.a" &&
   -f "$HOST/lib/libLLVMBitWriter.a" ]] || {
    echo "LLVM_HOST_BUILD needs LLVM 15 with LLVMPasses and LLVMBitWriter for macOS." >&2
    exit 1
}

# Match DXMT's native Metal helpers, keeping generated files out of the iOS build.
(
    cd "$OUT"
    for shader in air_msad air_samplepos air_tessellation; do
        src="$REPO_ROOT/dxmt/src/airconv/shaders/$shader.metal"
        if [[ "$shader" == air_tessellation ]]; then
            cp "$src" "$OUT/air_tessellation.metal"
            src="$OUT/air_tessellation.metal"
            python3 "$REPO_ROOT/tools/patch-dxmt-metal-atomics.py" --source "$src" --if-needed
        fi
        xcrun -sdk macosx metal -c "$src" \
            -std=metal3.1 --target=air64-apple-macos14.0 -o "$shader.air"
        xxd -i "$shader.air" | sed "s/${shader}_air/${shader}/g" > "$shader.h.new"
        if cmp -s "$shader.h.new" "$shader.h"; then
            rm "$shader.h.new"
        else
            mv "$shader.h.new" "$shader.h"
        fi
    done
)

xcrun clang -O1 -std=c11 -c "$R/src/unix/madeira_sc_pack.c" -o "$OUT/sc_pack.o"
cmake -S "$DIR/ir-roundtrip" -B "$OUT/host" -G Ninja \
    -DCMAKE_C_COMPILER=/usr/bin/clang -DCMAKE_CXX_COMPILER=/usr/bin/clang++ \
    -DCMAKE_OBJCXX_COMPILER=/usr/bin/clang++ -DMSC_INCLUDE="$MSC_INCLUDE" \
    -DLLVM_DIR:PATH="$HOST/lib/cmake/llvm" -DPACK_OBJECT:FILEPATH="$OUT/sc_pack.o"
cmake --build "$OUT/host" --target ir_roundtrip

# Force both passes through the real compiler without reading game preferences.
echo "=== runtime shader conversion round trip (macOS host) ==="
unset MADEIRA_CFG_GAME MADEIRA_IR_NO_BOUNDS_CHECK
MADEIRA_DOCS_DIR="$OUT/host" \
MADEIRA_MSC_DYLIB="$MSC_LIB_MACOS" MADEIRA_D3D12_DXIL_CACHE=0 MADEIRA_D3D12_ONEPASS=0 \
    "$OUT/ir_roundtrip"
