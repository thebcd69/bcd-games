#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Verify the D3DX9 effect compiler's outputs and owned preprocessed input."""

import os
from pathlib import Path
import runpy
import subprocess
import tempfile


root = Path(__file__).resolve().parents[2]
overlay = runpy.run_path(str(root / "tools/patch-wine-d3dx9-effect-compiler.py"))
wine = Path(os.environ.get("MADEIRA_WINE_SRC", root / "wine"))
upstream = wine / "dlls/d3dx9_36/effect.c"
if upstream.is_file():
    patched = overlay["patch"](upstream.read_text())
    assert overlay["patch"](patched) == patched
    assert 'compiler, messages, srcfile);' in patched

types = r'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define D3DX_SDK_VERSION 34
#define E_NOTIMPL (-1)
#define E_FAIL (-2)
#define D3DERR_INVALIDCALL (-3)
#define D3D_OK 0
#define D3DXFX_NOT_CLONEABLE (1u << 11)
#define D3DXFX_LARGEADDRESSAWARE (1u << 17)
#define D3DCOMPILE_ENABLE_BACKWARDS_COMPATIBILITY 0x1000
#define FAILED(hr) ((hr) < 0)
#define TRACE(...) ((void)0)
#define FIXME(...) ((void)0)
#define ERR(...) ((void)0)
typedef int BOOL, HRESULT;
typedef unsigned DWORD, UINT;
typedef unsigned short WCHAR;
typedef size_t SIZE_T;
typedef long LONG;
static LONG InterlockedIncrement(LONG *value) { return ++*value; }
typedef struct { const char *value; } D3D_SHADER_MACRO;
typedef D3D_SHADER_MACRO D3DXMACRO;
typedef void ID3DInclude, ID3DXInclude;
typedef struct { char bytes[64]; size_t size; } ID3DBlob;
typedef ID3DBlob ID3DXBuffer;
typedef struct { const int *lpVtbl; } ID3DXEffectCompiler;
struct ID3DXEffectCompilerImpl {
    ID3DXEffectCompiler ID3DXEffectCompiler_iface;
    int ref;
    ID3DBlob *source;
    DWORD flags;
};
static int ID3DXEffectCompiler_Vtbl;
static struct ID3DXEffectCompilerImpl *impl_from_ID3DXEffectCompiler(ID3DXEffectCompiler *iface)
{ return (struct ID3DXEffectCompilerImpl *)iface; }
static int enabled, processed, compiled, allocated, released, fail_compile;
static DWORD GetEnvironmentVariableA(const char *name, char *value, DWORD size)
{
    assert(!strcmp(name, "MADEIRA_D3DX9_EFFECT_COMPILER") && size == 2);
    if (!enabled) return 0;
    memcpy(value, "1", 2);
    return 1;
}
static ID3DBlob *blob(const void *text, size_t size)
{
    ID3DBlob *data = calloc(1, sizeof(*data));
    assert(data && size < sizeof(data->bytes));
    memcpy(data->bytes, text, size);
    data->size = size;
    ++allocated;
    return data;
}
static void ID3D10Blob_Release(ID3DBlob *data) { ++released; free(data); }
#define ID3D10Blob_GetBufferPointer(data) ((data)->bytes)
#define ID3D10Blob_GetBufferSize(data) ((data)->size)
static HRESULT D3DPreprocess(const char *data, size_t size, const char *filename,
        const D3D_SHADER_MACRO *defines, ID3DInclude *include, ID3DBlob **result, ID3DBlob **messages)
{
    assert(!filename && !include && data && size);
    ++processed;
    if (messages) *messages = NULL;
    *result = defines ? blob(defines->value, strlen(defines->value)) : blob(data, size);
    return D3D_OK;
}
static HRESULT D3DXPreprocessShaderFromFileW(const WCHAR *file, const D3DXMACRO *defines,
        ID3DXInclude *include, ID3DXBuffer **result, ID3DXBuffer **messages)
{
    assert(file && file[0] == 'f');
    return D3DPreprocess("included", 8, NULL, defines, include, result, messages);
}
static HRESULT D3DCompile(const void *data, size_t size, const char *filename,
        const void *defines, void *include, const char *entry, const char *target,
        UINT flags, UINT effect_flags, ID3DBlob **out, ID3DBlob **errors)
{
    ++compiled;
    assert(!filename && !defines && !include && !entry && !strcmp(target, "fx_2_0") && !effect_flags);
    assert(flags == (D3DCOMPILE_ENABLE_BACKWARDS_COMPATIBILITY | 0x101));
    if (fail_compile) { *errors = blob("bad effect", 10); return E_FAIL; }
    *out = blob(data, size);
    return D3D_OK;
}
'''
cases = r'''
int main(void)
{
    struct ID3DXEffectCompilerImpl object = {0};
    ID3DXEffectCompiler *compiler = &object.ID3DXEffectCompiler_iface;
    ID3DXBuffer *output = (void *)1, *errors = (void *)2;
    char input[] = "source", expanded[] = "expanded";
    const WCHAR file[] = {'f', 0};
    D3D_SHADER_MACRO macro = {expanded};
    assert(d3dx9_effect_compiler_init(&object, input, 6, &macro, NULL, 1, NULL, NULL) == D3D_OK);
    assert(compile(compiler, 0, &output, &errors) == E_NOTIMPL);
    assert(!output && !errors && !processed && !compiled);
    assert(compile(compiler, 0, NULL, NULL) == E_NOTIMPL);

    enabled = 1;
    assert(d3dx9_effect_compiler_init(&object, input, 6, &macro, NULL, 1, NULL, NULL) == D3D_OK);
    memset(input, 'x', sizeof(input));
    memset(expanded, 'y', sizeof(expanded));
    assert(compile(compiler, 0, NULL, &errors) == D3DERR_INVALIDCALL && !errors);
    assert(compile(compiler, 0x100 | D3DXFX_NOT_CLONEABLE, &output, &errors) == D3D_OK);
    assert(output && !strcmp(output->bytes, "expanded") && !errors);
    ID3D10Blob_Release(output);
    fail_compile = 1;
    assert(compile(compiler, 0x100, &output, &errors) == E_FAIL);
    assert(!output && errors && !strcmp(errors->bytes, "bad effect"));
    ID3D10Blob_Release(errors);
    assert(compile(compiler, 0x100, &output, NULL) == E_FAIL && !output);
    ID3D10Blob_Release(object.source);
    object.source = NULL;

    fail_compile = 0;
    assert(d3dx9_effect_compiler_init(&object, NULL, 0, NULL, NULL, 1, NULL, file) == D3D_OK);
    assert(compile(compiler, 0x100, &output, NULL) == D3D_OK);
    assert(output && !strcmp(output->bytes, "included"));
    ID3D10Blob_Release(output);
    ID3D10Blob_Release(object.source);
    assert(processed == 2 && compiled == 4 && allocated == released);
    return 0;
}
'''
with tempfile.TemporaryDirectory(prefix="bcd-d3dx9-effect-") as directory:
    source = Path(directory) / "test.c"
    program = source.with_suffix("")
    source.write_text(types + overlay["SOURCE_INIT"] + "\n"
                      "static HRESULT compile(ID3DXEffectCompiler *iface, DWORD flags, ID3DXBuffer **effect, ID3DXBuffer **error_msgs)\n{\n"
                      + overlay["COMPILE"] + "\n}\n" + cases)
    subprocess.run(["clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                    "-fsanitize=address,undefined", str(source), "-o", str(program)], check=True)
    subprocess.run([str(program)], check=True)

print("check-d3dx9-effect-compiler: PASS")
