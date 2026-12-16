# Obelisk engine for Wine Linux (prebuilt)

`ObeliskCore.framework` and `DXMTNative.framework`, unchanged from Twenty's porting kit of 13 Dec 2026
(`obelisk-wine-linux-kit-2026-12-13`, its `prebuilt/` folder: built on 8 Dec 2026 for Voile v26.3.0-27; ABI 5,
29 exported `md_obelisk_*` functions). `SHA256SUMS` matches the kit's own sums; the build checks it.

- ObeliskCore: voile-lkd and Neptune by Zagrios (GPL-3.0), FEX (MIT) with Twenty's iOS patches, Twenty's iOS glue.
  Built as a separate image, loaded with dlopen; not linked with Apple's Metal Shader Converter.
- DXMTNative: DXMT (Zagrios's fork) with Twenty's iOS patch.

Their corresponding source and the exact upstream commits are in `DEPENDENCIES.md` (from the kit) and in
https://github.com/User-8753102/madeira-linux (`obelisk/SOURCES.md`, `obelisk/patches/`, `obelisk/ios/`).
Licensing: `docs/wine-linux/`.
