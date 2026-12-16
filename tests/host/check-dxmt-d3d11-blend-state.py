#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Run the DXMT wrapper with failing, validation-only and successful requests."""

import os
from pathlib import Path
import runpy
import subprocess
import tempfile


root = Path(__file__).resolve().parents[2]
overlay = runpy.run_path(str(root / "tools/patch-dxmt-d3d11-blend-state.py"))
dxmt = Path(os.environ.get("DXMT_SRC_DIR", root / "dxmt"))
source = dxmt / "src/d3d11/d3d11_device.cpp"
if not source.is_file():
    source = Path.home() / "madeira-bcd/dxmt/src/d3d11/d3d11_device.cpp"
patched = overlay["patch"](source.read_text())
assert overlay["patch"](patched) == patched
start = patched.index("  HRESULT STDMETHODCALLTYPE\n  CreateBlendState(")
end = patched.index("\n  HRESULT STDMETHODCALLTYPE CreateDepthStencilState(", start)
wrapper = patched[start:end]

prefix = r'''
#include <atomic>
#include <cassert>
#include <cstdint>

using HRESULT = int32_t;
constexpr HRESULT S_OK = 0, S_FALSE = 1;
constexpr HRESULT E_INVALIDARG = -1, E_FAIL = -2;
constexpr unsigned FALSE = 0, D3D11_LOGIC_OP_NOOP = 5;
#define STDMETHODCALLTYPE
#define SUCCEEDED(hr) ((hr) >= 0)
static unsigned errors;
#define ERR(...) (++errors)

template <typename T> void InitReturnPtr(T **p) { if (p) *p = nullptr; }
struct TargetBlendDesc {
    unsigned BlendEnable, SrcBlend, DestBlend, BlendOp, SrcBlendAlpha, DestBlendAlpha, BlendOpAlpha;
    unsigned RenderTargetWriteMask, LogicOpEnable, LogicOp;
};
struct D3D11_BLEND_DESC {
    unsigned AlphaToCoverageEnable, IndependentBlendEnable;
    TargetBlendDesc RenderTarget[8];
};
using D3D11_BLEND_DESC1 = D3D11_BLEND_DESC;
struct ID3D11BlendState {};
struct ID3D11BlendState1 : ID3D11BlendState {};
struct Base {
    virtual HRESULT CreateBlendState(const D3D11_BLEND_DESC *, ID3D11BlendState **) = 0;
};
struct Device : Base {
    unsigned calls = 0;
    HRESULT result = S_OK;
    ID3D11BlendState1 state;
    D3D11_BLEND_DESC1 passed{};
    HRESULT CreateBlendState1(const D3D11_BLEND_DESC1 *desc, ID3D11BlendState1 **out) {
        ++calls;
        passed = *desc;
        if (result < 0) return result;
        if (!out) return S_FALSE;
        *out = &state;
        return S_OK;
    }
'''
suffix = r'''
};
int main() {
    Device device;
    ID3D11BlendState previous;
    ID3D11BlendState *out = &previous;
    assert(device.CreateBlendState(nullptr, &out) == E_INVALIDARG && !out);
    assert(device.CreateBlendState(nullptr, nullptr) == E_INVALIDARG && !device.calls && errors == 1);

    D3D11_BLEND_DESC desc{};
    desc.AlphaToCoverageEnable = 1;
    desc.IndependentBlendEnable = 1;
    for (unsigned i = 0; i < 8; ++i) {
        desc.RenderTarget[i] = {i % 2, i + 1, i + 2, i + 3, i + 4, i + 5, i + 6, i + 2, 1, 99};
    }
    assert(device.CreateBlendState(&desc, nullptr) == S_FALSE && device.calls == 1);
    assert(device.CreateBlendState(&desc, &out) == S_OK && out == &device.state && device.calls == 2);
    assert(device.passed.AlphaToCoverageEnable && device.passed.IndependentBlendEnable);
    for (unsigned i = 0; i < 8; ++i) {
        const auto &t = device.passed.RenderTarget[i];
        assert(t.BlendEnable == i % 2 && t.SrcBlend == i + 1 && t.DestBlend == i + 2 && t.BlendOp == i + 3);
        assert(t.SrcBlendAlpha == i + 4 && t.DestBlendAlpha == i + 5 && t.BlendOpAlpha == i + 6);
        assert(t.RenderTargetWriteMask == i + 2 && !t.LogicOpEnable && t.LogicOp == D3D11_LOGIC_OP_NOOP);
    }
    device.result = E_FAIL;
    assert(device.CreateBlendState(&desc, &out) == E_FAIL && !out && device.calls == 3);
    assert(device.CreateBlendState(&desc, nullptr) == E_FAIL && device.calls == 4);
}
'''

with tempfile.TemporaryDirectory(prefix="dxmt-blend-state-") as tmp:
    folder = Path(tmp)
    unit = folder / "blend.cpp"
    unit.write_text(prefix + wrapper + suffix)
    exe = folder / "blend"
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-Wall", "-Wextra", "-Werror",
                    "-fsanitize=address,undefined", str(unit), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)

print("PASS: validated null descriptor, validation-only request, output ownership and original blend fields")
