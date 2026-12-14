# Dependencies (pinned)

Everything the Wine Linux layer needs, with the exact revision it was built from. Nothing here is
vendored in the kit except our own patches and the two prebuilt frameworks.

## 1. Game runtime: Zagrios's Voile (download, do not redistribute)

| | |
|---|---|
| Release | Voile **v26.3.0-27** (stable, 5 Dec 2026) |
| Page | https://github.com/Zagrios/Voile/releases/tag/v26.3.0-27 |
| File | https://github.com/Zagrios/Voile/releases/download/v26.3.0-27/voile-v26.3.0-27.tar.xz |
| Size | 507,233,472 bytes |
| SHA-256 | `0af43dc4b6ae310e3007ca34af5cc0816bd0db5a454eece8b2cc6451146f66af` |

The app downloads it on the device (`LinuxRuntimeInstaller.swift`, Settings › Runtimes › Wine Linux) and uses its
`linux/root` (Debian rootfs), `linux/windows`, `linux/wine` (Linux Wine with its 32-bit side, for WoW64) and
`linux/guest`. Its `runtime.json` names the components it was built with (voile-lkd `6748f96`, FEX `2a17283`,
Neptune `8dbe6c04`, DXMT `93c5f16`).

The engine and the runtime change **together**: the -27 runtime needs an engine linked with -27's Neptune render
server (the ring between guest DLLs and server changed). A -26 runtime with this engine, or -27 with the
0.2.183-eac engine, is not supported. `LinuxRuntimeRelease.notOlderThanPinned` stops the update feed from going
below the pin.

The previous pin (0.2.183-eac, published): v26.3.0-26, SHA-256
`16f7b25a8e3c177c6b2ddded3babf7667273d9f7a7f03778bbfca5026a1a47d2`.

## 2. Engine sources (to rebuild ObeliskCore.framework)

| Part | Upstream, exact commit | Our patches (in `source/obelisk/patches/`) |
|---|---|---|
| voile-lkd (LKD, fexdarwin, wsd/input headers) | https://github.com/Zagrios/voile-lkd `6748f96c995b0f4b54266ddbd9ff7040fa0651df` | `2026-12-05/lkd-ios-6748f96.patch` (RAM budget, path cache, donated memory as first swap stage, iOS anonymous regions without `shm_open`), `2026-12-05/fexdarwin-ios-6748f96.patch` |
| FEX (voile-lkd's `fex` submodule) | Zagrios/FEX `2a1728358a7025f7e0b016c01de039bd9614952e` | `2026-12-05/fex-ios-2a17283.patch` (31 files of the iOS port; `External/` untouched), then `2026-12-08/fex-ios-diskcache-2a17283.patch` (FEX code cache, experimental) |
| Neptune render server | https://github.com/Zagrios/neptune `8dbe6c045f819fbfcd9d374f0fb88f884095b346` (the Neptune of Voile -27) | `neptune-embedded.patch` (applies unchanged); libepoxy 1.5.10 release tarball, unmodified |
| DXMT (DXMTNative.framework) | https://github.com/Zagrios/dxmt `93c5f1634a93d1a94b23e302cd156891e57db694` | `dxmt-ios-native.patch` |
| iOS glue: Engine.cpp, JIT arena, WSD display server, input, counters | this kit, `source/obelisk/ios/` | none (our code) |
| ObeliskCore link recipe | this kit, `source/integration/ObeliskCore/` | none (our code) |

`apply-2a17283.sh` (in `patches/2026-12-05/`) checks both revisions and applies the FEX, fexdarwin and LKD patches.
Build outline (macOS arm64 with Xcode, CMake and Ninja; iOS arm64, deployment target 17.4):

```bash
git clone https://github.com/Zagrios/voile-lkd.git voile
git -C voile checkout --detach 6748f96c995b0f4b54266ddbd9ff7040fa0651df
git -C voile submodule update --init fex
git -C voile/fex submodule update --init External/{fmt,range-v3,unordered_dense,xxhash,tracy,rpmalloc}
source/obelisk/patches/2026-12-05/apply-2a17283.sh voile
git -C voile/fex apply source/obelisk/patches/2026-12-08/fex-ios-diskcache-2a17283.patch   # optional (cache)

ios=(-DCMAKE_SYSTEM_NAME=iOS -DCMAKE_SYSTEM_PROCESSOR=arm64 -DCMAKE_OSX_SYSROOT=iphoneos
     -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=17.4 -DCMAKE_BUILD_TYPE=Release)
# FEXCore, mono-process (one Linux "kernel" and every guest process inside the app process)
cmake -G Ninja -S voile/fex -B build/fex-ios "${ios[@]}" \
  -DCMAKE_CXX_FLAGS=-DLKD_MONO_PROCESS=1 -DLKD_MONO_PROCESS:BOOL=ON -DTUNE_CPU=none -DENABLE_LTO=OFF \
  -DENABLE_FEX_ALLOCATOR=OFF -DENABLE_JEMALLOC_GLIBC_ALLOC=OFF -DBUILD_TESTING=OFF -DBUILD_THUNKS=OFF \
  -DBUILD_FEXCONFIG=OFF -DENABLE_CCACHE=OFF -DENABLE_GDB_SYMBOLS=OFF -DENABLE_OFFLINE_TELEMETRY=OFF \
  -DOVERRIDE_VERSION=FEX-2a17283-ios -DOVERRIDE_HASH=2a1728358a7025f7e0b016c01de039bd9614952e
cmake --build build/fex-ios --target FEXCore FEXCore_Base JemallocDummy fmt xxhash cephes_128bit softfloat_3e
# LKD
hello=source/obelisk/obelisk-ios/ios/ObeliskHello
cmake -G Ninja -S voile/lkd -B build/lkd-ios "${ios[@]}" -DLKD_MONO_PROCESS=ON -DCMAKE_C_FLAGS="-I$PWD/$hello/compat"
cmake --build build/lkd-ios --target lkd
# fexdarwin (also compiles DarwinCpuClock.c and Ia32Syscall.cpp, see $hello/engine/CMakeLists.txt)
cmake -G Ninja -S $hello/engine -B build/fexdarwin-ios "${ios[@]}" -DVOILE_DIR=$PWD/voile -DFEX_BUILD_DIR=$PWD/build/fex-ios
cmake --build build/fexdarwin-ios
# ObeliskCore.framework (render = Neptune server + libepoxy built for iOS arm64 17.4)
cmake -G Ninja -S source/integration/ObeliskCore -B build/core-ios "${ios[@]}" \
  -DOBELISK_IOS_DIR=$PWD/source/obelisk/ios -DOBELISK_BUILD_DIR=$PWD/build -DOBELISK_VOILE_DIR=$PWD/voile \
  -DOBELISK_DISPLAY_DIR=$PWD/source/obelisk/ios/ObeliskHello/App -DOBELISK_RENDER_DIR=<render build>
cmake --build build/core-ios
xcrun nm -gjU build/core-ios/ObeliskCore.framework/ObeliskCore   # must equal integration/ObeliskCore/exports.txt
```

`source/obelisk/SOURCES.md` has the full history of each build (0.2.180-eac, 4 Dec, 0.2.183-eac, -27) and
`source/obelisk/patches/2026-12-05/README-fex-amont.md` the original build notes (French).

## 3. Prebuilt binaries in `prebuilt/` (8 Dec 2026, Voile -27 engine)

| File | SHA-256 |
|---|---|
| `ObeliskCore.framework/ObeliskCore` | `db7b67d761cb37bec8ddbc6bdf46750ad4b8cf54741868f44c00476eaaab557c` |
| `DXMTNative.framework/DXMTNative` | `e8af33775ba3156b8fc15788c039b1c29ac271080c32abaaca9ca53baccaf0ed` |
| `obelisk-guestfiles-0.2.183-eac.tar.xz` | `4368814d73a7fafe7bdea0898ce302888d289fb1f23f580a44476a09320a5f38` |

- ObeliskCore: FEX `2a17283` + `fex-ios-2a17283.patch` + the code cache patch; fexdarwin and LKD of `6748f96` with our
  patches; Neptune `8dbe6c04` + `neptune-embedded.patch`; libepoxy 1.5.10; the iOS glue in `source/obelisk/ios`.
  ABI version 5, exports exactly `source/integration/ObeliskCore/exports.txt`. It does **not** link Apple's Metal
  Shader Converter.
- DXMTNative: DXMT `a69fd3e` + `dxmt-ios-native.patch` + the five 4 Dec patches, which is exactly DXMT `93c5f16`
  (the DXMT of Voile -27) + `dxmt-ios-native.patch`.
- Guest files (diagnostics only: `wine --version`, Notepad): Wine 11.0 (Voile build) and Debian trixie packages
  (dash, coreutils, glibc, libgcc_s, freetype, zlib, bzip2, libpng, brotli) from the Voile v26.3.0-24 Linux runtime;
  versions and sources listed in `source/obelisk/SOURCES.md`. Same file as the public 0.2.183-eac release.
- The frameworks are unsigned for your team: `bundle-core.sh` re-signs them with the app's identity.

## 4. Device side

- **JIT:** StikDebug (or an equivalent that attaches a debugger), one contiguous JIT region below 64 GiB
  (`0x10_0000_0000`); the engine refuses a region above it. StikDebug's executable budget is about 1152 MiB.
- **Entitlements:** `com.apple.developer.kernel.extended-virtual-addressing` and
  `com.apple.developer.kernel.increased-memory-limit` (BCD already has both). Without extended VA the Linux
  route cannot reserve its guest window: we do not offer Wine Linux there.
- **Memory host extension** (Madeira's `MadeiraMemoryHost`, also in BCD): donated memory used as the first swap stage.

## 5. Madeira base

The Swift side was written against Madeira 0.2.180 (camhoc's nightly, public) in
https://github.com/User-8753102/madeira-linux, branch `wine-linux-0.2.180` (`ff0fd91c`, 8 Dec 2026), plus the
commits of this kit (four-finger fix, FEX code cache setting, Voile -27).
