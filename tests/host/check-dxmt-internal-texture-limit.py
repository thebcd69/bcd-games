#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Compile the production DXMT guards with valid and invalid descriptor inputs."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

repo = Path(__file__).resolve().parents[2]
script = repo / 'tools/patch-dxmt-internal-texture-limit.py'
spec = importlib.util.spec_from_file_location('internal_texture_limit', script)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)
for integration in ('.github/workflows/build-ipa.yml', 'tools/build-d3d11-dll.sh'):
    assert script.name in (repo / integration).read_text()
candidates = (Path(os.environ.get('DXMT_SRC', repo / 'dxmt')) / 'src', Path.home() / 'madeira-bcd/dxmt/src')
dxmt = next((p for p in candidates if (p / patch.RESOURCE).is_file()), None)
if dxmt is None:
    print('skip: no DXMT sources')
    raise SystemExit(0)

with tempfile.TemporaryDirectory(prefix='dxmt-internal-textures-') as tmp:
    root = Path(tmp)
    for name in patch.EDITS:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dxmt / name, root / name)
    patch.patch(root)
    assert not patch.patch(root)
    code = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <climits>
#define WARN(...)
using UINT = unsigned;
constexpr int E_INVALIDARG = -2, DXGI_ERROR_INVALID_CALL = -3, D3D11_RESOURCE_DIMENSION_TEXTURE2D = 2;
constexpr UINT D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION = 16384, D3D11_REQ_TEXTURE2D_ARRAY_AXIS_DIMENSION = 2048;
static int texture2d(int Dimension, UINT Width, UINT Height, UINT ArraySize) {
  UINT Depth = 1, SampleCount = 1;
@RESOURCE@
  return 0;
}
struct Size { UINT Width, Height; };
static Size window {800, 600};
namespace wsi {
void getWindowSize(int, UINT *w, UINT *h) { *w = window.Width; *h = window.Height; }
}
static int resize(UINT Width, UINT Height, Size &desc_) {
  int hWnd = 0;
@SWAPCHAIN@
  return 0;
}
int main() {
  assert(texture2d(2, UINT_MAX, UINT_MAX, 1) == E_INVALIDARG);
  assert(texture2d(2, 16384, 16385, 1) == E_INVALIDARG);
  assert(texture2d(2, 16384, 16384, 2049) == E_INVALIDARG);
  assert(texture2d(2, 16384, 16384, 2048) == 0);
  assert(texture2d(2, 0, 16, 1) == E_INVALIDARG);
  assert(texture2d(1, 2049, 16, 1) == 0);
  Size desc {640, 480};
  assert(resize(UINT_MAX, UINT_MAX, desc) == DXGI_ERROR_INVALID_CALL);
  assert(desc.Width == 640 && desc.Height == 480);
  assert(resize(0, 600, desc) == 0 && desc.Width == 800 && desc.Height == 600);
  window = {UINT_MAX, 900};
  assert(resize(0, 0, desc) == DXGI_ERROR_INVALID_CALL && desc.Width == 800 && desc.Height == 600);
  window = {0, 0};
  assert(resize(0, 0, desc) == 0 && desc.Width == 0 && desc.Height == 0);
}
'''
    for tag, name in [('RESOURCE', patch.RESOURCE), ('SWAPCHAIN', patch.SWAPCHAIN)]:
        source = (root / name).read_text()
        new = patch.EDITS[name][1]
        assert source.count(new) == 1
        code = code.replace('@' + tag + '@', new)
    source = (root / patch.TEXTURE).read_text()
    assert 'const uint64_t allocated_bytes = texture ? mem_census_texture_bytes(info) : 0;' in source
    assert 'ta->census_bytes_ = allocated_bytes;\n  mem_census_add(MEMOWN_TEX_PRIVATE, ta->census_bytes_);' in source
    c = root / 'size.cpp'
    exe = root / 'size'
    c.write_text(code)
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Werror', str(c), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
print('PASS: oversized internal 2D textures and swap-chain dimensions are rejected before allocation')
