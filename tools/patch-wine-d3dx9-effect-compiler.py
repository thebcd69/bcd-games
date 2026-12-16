#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Initialize Wine's D3DX9 effect compiler outputs and add an opt-in FX compiler."""

from pathlib import Path
import sys


MARKER = "madeira-bcd (2026-12-15): D3DX9 effect compiler"
STRUCT = """struct ID3DXEffectCompilerImpl
{
    ID3DXEffectCompiler ID3DXEffectCompiler_iface;
    LONG ref;
};"""
RELEASE = """    if (!refcount)
    {
        free(compiler);
    }"""
STUB = r'''    FIXME("iface %p, flags %#lx, effect %p, error_msgs %p stub!\n", iface, flags, effect, error_msgs);

    return E_NOTIMPL;'''
COMPILE = r'''    struct ID3DXEffectCompilerImpl *compiler = impl_from_ID3DXEffectCompiler(iface);
    static LONG reports;
    ID3DBlob *bytecode = NULL, *errors = NULL;
    UINT compile_flags = (flags | compiler->flags) & ~(D3DXFX_NOT_CLONEABLE | D3DXFX_LARGEADDRESSAWARE);
    HRESULT hr;

    if (effect) *effect = NULL;
    if (error_msgs) *error_msgs = NULL;
    if (!compiler->source)
    {
        FIXME("iface %p, flags %#lx, effect %p, error_msgs %p stub!\n", iface, flags, effect, error_msgs);
        return E_NOTIMPL;
    }
    if (!effect) return D3DERR_INVALIDCALL;

#if D3DX_SDK_VERSION <= 36
    compile_flags |= D3DCOMPILE_ENABLE_BACKWARDS_COMPATIBILITY;
#endif
    hr = D3DCompile(ID3D10Blob_GetBufferPointer(compiler->source), ID3D10Blob_GetBufferSize(compiler->source),
            NULL, NULL, NULL, NULL, "fx_2_0", compile_flags, 0, &bytecode, &errors);
    if (InterlockedIncrement(&reports) <= 8)
        ERR("[d3dx9-effect] target=fx_2_0 status=%#lx bytes=%Iu\n", hr,
                bytecode ? ID3D10Blob_GetBufferSize(bytecode) : 0);
    if (error_msgs)
        *error_msgs = (ID3DXBuffer *)errors;
    else if (errors)
        ID3D10Blob_Release(errors);
    if (FAILED(hr))
    {
        if (bytecode) ID3D10Blob_Release(bytecode);
        return hr;
    }
    if (!bytecode) return E_FAIL;
    *effect = (ID3DXBuffer *)bytecode;
    return hr;'''
INIT = r'''static HRESULT d3dx9_effect_compiler_init(struct ID3DXEffectCompilerImpl *compiler,
        const char *data, SIZE_T data_size, const D3D_SHADER_MACRO *defines, ID3DInclude *include,
        UINT eflags, ID3DBlob **messages)
{
    TRACE("compiler %p, data %p, data_size %Iu, defines %p, include %p, eflags %#x, messages %p.\n",
            compiler, data, data_size, defines, include, eflags, messages);

    compiler->ID3DXEffectCompiler_iface.lpVtbl = &ID3DXEffectCompiler_Vtbl;
    compiler->ref = 1;

    FIXME("ID3DXEffectCompiler implementation is only a stub.\n");

    return D3D_OK;
}'''
SOURCE_INIT = r'''static BOOL bcd_effect_compiler_enabled(void)
{
    char value[2];
    return GetEnvironmentVariableA("MADEIRA_D3DX9_EFFECT_COMPILER", value, sizeof(value)) == 1 && value[0] == '1';
}

static HRESULT d3dx9_effect_compiler_init(struct ID3DXEffectCompilerImpl *compiler,
        const char *data, SIZE_T data_size, const D3D_SHADER_MACRO *defines, ID3DInclude *include,
        UINT eflags, ID3DBlob **messages, const WCHAR *file)
{
    HRESULT hr;

    TRACE("compiler %p, data %p, data_size %Iu, defines %p, include %p, eflags %#x, messages %p.\n",
            compiler, data, data_size, defines, include, eflags, messages);

    compiler->ID3DXEffectCompiler_iface.lpVtbl = &ID3DXEffectCompiler_Vtbl;
    compiler->ref = 1;
    compiler->flags = eflags;
    /* Consume defines and include callbacks while their caller still owns them. */
    if (file)
        hr = D3DXPreprocessShaderFromFileW(file, (const D3DXMACRO *)defines,
                (ID3DXInclude *)include, (ID3DXBuffer **)&compiler->source, (ID3DXBuffer **)messages);
    else if (bcd_effect_compiler_enabled())
        hr = D3DPreprocess(data, data_size, NULL, defines, include, &compiler->source, messages);
    else
    {
        FIXME("ID3DXEffectCompiler implementation is only a stub.\n");
        return D3D_OK;
    }
    if (FAILED(hr) && compiler->source)
    {
        ID3D10Blob_Release(compiler->source);
        compiler->source = NULL;
    }
    return hr;
}'''
CREATE = """HRESULT WINAPI D3DXCreateEffectCompiler(const char *data, UINT data_size, const D3DXMACRO *defines,
        ID3DXInclude *include, DWORD flags, ID3DXEffectCompiler **compiler, ID3DXBuffer **messages)
{"""
CREATE_IMPL = """static HRESULT d3dx9_create_effect_compiler(const char *data, UINT data_size, const D3DXMACRO *defines,
        ID3DXInclude *include, DWORD flags, ID3DXEffectCompiler **compiler, ID3DXBuffer **messages, const WCHAR *file)
{"""
CREATE_END = '    TRACE("Created ID3DXEffectCompiler %p\\n", object);\n\n    return D3D_OK;\n}'
CREATE_WRAPPER = """    return d3dx9_create_effect_compiler(data, data_size, defines, include, flags, compiler, messages, NULL);
}"""
FILE_CHECK = """    if (!srcfile)
        return D3DERR_INVALIDCALL;

    ret = map_view_of_file(srcfile, &buffer, &size);"""
FILE_START = "HRESULT WINAPI D3DXCreateEffectCompilerFromFileW("


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"anchor not found exactly once: {old.splitlines()[0]}")
    return text.replace(old, new, 1)


def patch(source):
    if MARKER in source:
        if all(marker in source for marker in (COMPILE, SOURCE_INIT, CREATE_IMPL, CREATE_WRAPPER,
                                                "ID3D10Blob_Release(compiler->source);",
                                                "compiler, messages, srcfile);")):
            return source
        raise ValueError("partial D3DX9 effect compiler patch")
    source = replace_once(source, STRUCT, f"/* {MARKER} */\n" + STRUCT.replace(
        "    LONG ref;", "    LONG ref;\n    ID3DBlob *source;\n    DWORD flags;"))
    source = replace_once(source, RELEASE, RELEASE.replace(
        "        free(compiler);", "        if (compiler->source) ID3D10Blob_Release(compiler->source);\n        free(compiler);"))
    source = replace_once(source, STUB, COMPILE)
    source = replace_once(source, INIT, SOURCE_INIT)
    prefix, separator, tail = source.partition(CREATE)
    if not separator:
        raise ValueError("missing D3DXCreateEffectCompiler")
    body, separator, suffix = tail.partition(CREATE_END)
    if not separator:
        raise ValueError("missing D3DXCreateEffectCompiler return")
    body = replace_once(body, "if (!data || !compiler)", "if ((!data && !file) || !compiler)")
    body = replace_once(body, "(ID3DInclude *)include, flags, (ID3DBlob **)messages);",
                        "(ID3DInclude *)include, flags, (ID3DBlob **)messages, file);")
    source = prefix + CREATE_IMPL + body + CREATE_END + "\n\n" + CREATE + "\n" + CREATE_WRAPPER + suffix
    prefix, separator, tail = source.partition(FILE_START)
    if not separator:
        raise ValueError("missing D3DXCreateEffectCompilerFromFileW")
    body, end, tail = tail.partition("\n}\n")
    body = replace_once(body, FILE_CHECK, FILE_CHECK.replace("    ret = map_view_of_file", """    if (bcd_effect_compiler_enabled())
        return d3dx9_create_effect_compiler(NULL, 0, defines, include, flags, compiler, messages, srcfile);

    ret = map_view_of_file"""))
    return prefix + separator + body + end + tail


def main():
    if len(sys.argv) != 2:
        sys.exit(f"usage: {Path(__file__).name} WINE-DIR")
    path = Path(sys.argv[1]) / "dlls/d3dx9_36/effect.c"
    try:
        source = path.read_text()
        patched = patch(source)
        if patched != source:
            path.write_text(patched)
    except (OSError, ValueError) as exc:
        sys.exit(f"{Path(__file__).name}: {exc}")
    print("D3DX9 effect compiler patch " + ("applied" if patched != source else "already applied"))


if __name__ == "__main__":
    main()
