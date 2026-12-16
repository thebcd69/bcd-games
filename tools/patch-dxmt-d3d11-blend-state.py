#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Validate CreateBlendState before translating the descriptor to D3D11.1."""

from pathlib import Path
import sys


PATH = Path("dxmt/src/d3d11/d3d11_device.cpp")
BEGIN = """  CreateBlendState(const D3D11_BLEND_DESC *pBlendStateDesc,
                   ID3D11BlendState **ppBlendState) override {
    ID3D11BlendState1 *pBlendState1;"""
BEGIN_FIXED = """  CreateBlendState(const D3D11_BLEND_DESC *pBlendStateDesc,
                   ID3D11BlendState **ppBlendState) override {
    InitReturnPtr(ppBlendState);
    if (!pBlendStateDesc) {
      static std::atomic_flag reported = ATOMIC_FLAG_INIT;
      if (!reported.test_and_set(std::memory_order_relaxed))
        ERR("[dxmt-blend-state] CreateBlendState rejected a null descriptor");
      return E_INVALIDARG;
    }"""
END = """    auto hr = CreateBlendState1(&desc, &pBlendState1);
    *ppBlendState = pBlendState1;
    return hr;"""
END_FIXED = """    if (!ppBlendState)
      return CreateBlendState1(&desc, nullptr);

    ID3D11BlendState1 *blend = nullptr;
    const auto hr = CreateBlendState1(&desc, &blend);
    if (SUCCEEDED(hr))
      *ppBlendState = blend;
    return hr;"""


def patch(source):
    if source.count(BEGIN_FIXED) == 1 and source.count(END_FIXED) == 1:
        return source
    if source.count(BEGIN) != 1 or source.count(END) != 1:
        raise ValueError("the old CreateBlendState wrapper did not match exactly once")
    if "#include <atomic>" not in source:
        source = source.replace("#include <mutex>\n", "#include <mutex>\n#include <atomic>\n", 1)
    return source.replace(BEGIN, BEGIN_FIXED).replace(END, END_FIXED)


def main():
    try:
        source = PATH.read_text()
        result = patch(source)
        if result != source:
            PATH.write_text(result)
    except (OSError, ValueError) as exc:
        sys.exit(f"{Path(__file__).name}: {exc}")
    print("DXMT blend state validation " + ("applied" if result != source else "already applied"))


if __name__ == "__main__":
    main()
