#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Validate internal 2D texture requests and account only for allocated textures."""

from pathlib import Path
import sys

MARKER = 'Modified by BCD (2026-12-02, internal DXMT texture bounds)'
RESOURCE = 'd3d11/d3d11_resource_helper.cpp'
SWAPCHAIN = 'd3d11/d3d11_swapchain.cpp'
TEXTURE = 'dxmt/dxmt_texture.cpp'
EDITS = {
    RESOURCE: (
        '''  if (Width == 0 || Height == 0 || Depth == 0 || ArraySize == 0 || SampleCount == 0)
    return E_INVALIDARG;
''',
        '''  if (Width == 0 || Height == 0 || Depth == 0 || ArraySize == 0 || SampleCount == 0)
    return E_INVALIDARG;

  // ''' + MARKER + '''
  if (Dimension == D3D11_RESOURCE_DIMENSION_TEXTURE2D &&
      (Width > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION || Height > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION ||
       ArraySize > D3D11_REQ_TEXTURE2D_ARRAY_AXIS_DIMENSION)) {
    static std::atomic<unsigned> refused{0};
    if (++refused <= 8)
      WARN("[dxmt-tex-limit] internal 2D texture refused ", Width, "x", Height, " array=", ArraySize);
    return E_INVALIDARG;
  }
'''),
    SWAPCHAIN: (
        '''    if (Width == 0 || Height == 0) {
      wsi::getWindowSize(hWnd, &desc_.Width, &desc_.Height);
    } else {
      desc_.Width = Width;
      desc_.Height = Height;
    }
''',
        '''    // ''' + MARKER + '''
    if (Width == 0 || Height == 0) {
      Width = desc_.Width;
      Height = desc_.Height;
      wsi::getWindowSize(hWnd, &Width, &Height);
    }
    if (Width > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION || Height > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION) {
      static std::atomic<unsigned> refused{0};
      if (++refused <= 8)
        WARN("[dxmt-tex-limit] ResizeBuffers refused ", Width, "x", Height);
      return DXGI_ERROR_INVALID_CALL;
    }
    desc_.Width = Width;
    desc_.Height = Height;
'''),
    TEXTURE: (
        '''  auto *ta = new TextureAllocation(this, std::move(texture), info, flags);
  ta->census_owner_ = MEMOWN_TEX_PRIVATE;                  /* ml677 */
  ta->census_bytes_ = mem_census_texture_bytes(info);
''',
        '''  // ''' + MARKER + '''
  const uint64_t allocated_bytes = texture ? mem_census_texture_bytes(info) : 0;
  auto *ta = new TextureAllocation(this, std::move(texture), info, flags);
  ta->census_owner_ = MEMOWN_TEX_PRIVATE;                  /* ml677 */
  ta->census_bytes_ = allocated_bytes;
'''),
}


def patch(root):
    changes = {}
    for name, (old, new) in EDITS.items():
        file = root / name
        text = file.read_text()
        if text.count(new) == 1:
            continue
        if text.count(old) != 1 or MARKER in text:
            raise ValueError(f'anchor changed in {name}')
        text = text.replace(old, new, 1)
        if name != TEXTURE and '#include <atomic>' not in text:
            index = text.index('#include')
            text = text[:index] + '#include <atomic>\n' + text[index:]
        changes[file] = text
    for file, text in changes.items():
        file.write_text(text)
    return bool(changes)


if __name__ == '__main__':
    try:
        changed = patch(Path('dxmt/src'))
    except (ValueError, OSError) as error:
        sys.exit(f'patch-dxmt-internal-texture-limit: {error}')
    print('DXMT internal 2D texture bounds ' + ('added' if changed else 'already applied'))
