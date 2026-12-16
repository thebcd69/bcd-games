#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""D3D11 local shared handles on the !mach_port texture creation path (opt-in; Issue #102).

WARRIORS OROCHI 3 Ultimate (thebcd69/bcd-games#102, TLin-Y, Steam 1879330):
a shared D3D11 texture created with D3D11_RESOURCE_MISC_SHARED hits
`if (!mach_port)` in dxmt/src/d3d11/d3d11_texture_device.cpp, which previously
logged "DeviceTexture: no mach port for a shared texture; continuing unshared"
and returned S_OK WITHOUT calling tex->ShareLocally() even when
MADEIRA_D3D11_LOCAL_SHARE=1 was set (unlike the !WMTBootstrapRegister branch
right below it). Subsequent GetSharedHandle() then returned E_INVALIDARG.

With env.MADEIRA_D3D11_LOCAL_SHARE = 1 (default off: unchanged for every game
without the switch), the !mach_port branch mirrors the !WMTBootstrapRegister
branch and registers an in-process shared handle via tex->ShareLocally() when
D3D11_RESOURCE_MISC_SHARED_NTHANDLE is not set.

Applied to the 32-bit d3d11.dll (build-ipa.yml) and 64-bit d3d11-src.dll
(BCD_PATCHES in tools/build-d3d11-dll.sh; auto-linked by WineProcessBridge.m
when MADEIRA_D3D11_LOCAL_SHARE=1). Idempotent; fails by name if an anchor moved.
Run from the repository root (or a directory whose dxmt/src/ holds the copy).
"""
import pathlib
import sys

ROOT = pathlib.Path("dxmt/src")
REL = "d3d11/d3d11_texture_device.cpp"
MARKER = "[local-share-nomach] DeviceTexture: no mach port for a shared texture; sharing it within the process"

OLD = """    if (!mach_port) {
      /* ml866: no shareable port means sharing is unavailable here (the
       * remote backend cannot pass IOSurfaces between machines). The texture
       * itself exists, so keep it and carry on unshared: an engine asking for
       * a shared flag it will never exercise loses nothing, while E_FAIL was
       * a fatal in the caller. */
      static bool said = false;
      if (!said) { said = true; ERR("DeviceTexture: no mach port for a shared texture; continuing unshared"); }
      initialize(std::move(allocation));
      auto *tex = ref(new DeviceTexture<tag>(&finalDesc, std::move(texture), pDevice));
      tex->SetMipBias(mip_bias);
      *ppTexture = reinterpret_cast<typename tag::COM_IMPL *>(tex);
      return S_OK;
    }"""

NEW = """    if (!mach_port) {
      /* ml866: no shareable port means sharing is unavailable here (the
       * remote backend cannot pass IOSurfaces between machines). The texture
       * itself exists, so keep it and carry on unshared: an engine asking for
       * a shared flag it will never exercise loses nothing, while E_FAIL was
       * a fatal in the caller.
       * madeira-bcd (thebcd69/bcd-games#102): when opt-in MADEIRA_D3D11_LOCAL_SHARE=1
       * is set, share the texture in-process here too (mirroring !WMTBootstrapRegister
       * below) so GetSharedHandle / OpenSharedResource work when machPort is 0. */
      const bool local_share = LocalShareEnabled() && !(finalDesc.MiscFlags & D3D11_RESOURCE_MISC_SHARED_NTHANDLE);
      static bool said = false;
      if (!said) {
        said = true;
        if (local_share)
          ERR("[local-share-nomach] DeviceTexture: no mach port for a shared texture; sharing it within the process");
        else
          ERR("DeviceTexture: no mach port for a shared texture; continuing unshared");
      }
      initialize(std::move(allocation));
      auto *tex = ref(new DeviceTexture<tag>(&finalDesc, std::move(texture), pDevice));
      tex->SetMipBias(mip_bias);
      if (local_share)
        tex->ShareLocally();
      *ppTexture = reinterpret_cast<typename tag::COM_IMPL *>(tex);
      return S_OK;
    }"""


def main():
    path = ROOT / REL
    if not path.is_file():
        sys.exit(f"patch-dxmt-d11-local-share-nomach: {path} not found (run from repository root)")
    src = path.read_text()
    if MARKER in src:
        print(f"{REL}: local-share on !mach_port already patched; nothing to do")
        return
    if src.count(OLD) != 1:
        sys.exit(f"patch-dxmt-d11-local-share-nomach: !mach_port anchor not found once in {REL} (DXMT changed)")
    path.write_text(src.replace(OLD, NEW, 1))
    print(f"{REL}: enabled opt-in MADEIRA_D3D11_LOCAL_SHARE=1 ShareLocally() on the !mach_port path")


if __name__ == "__main__":
    main()
