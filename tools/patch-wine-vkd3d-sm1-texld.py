#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Wine vkd3d-utils: retry known failed SM1 texld compiles as ps_2_0.

S.T.A.L.K.E.R.: Clear Sky (11PC6B + black screenshot ZDQM72, S314FX) compiles main_ps_1_1 with
profile="ps_1_1" even on a ps_3_0 device. Wine's vkd3d-shader HLSL front-end emits VSIR_OP_TEXLD
(0x11c) for tex2D(), which d3dbc.c rejects on ps_1_1..ps_1_3 with:
  E7002: Instruction "texld" (0x11c) is not supported for the current target.
Clear Sky then shows "Pixel Shaders v1.1 or higher required" and exits with 0 frames.

On ECJY1H the next shader, main_ps_1_4, failed because the same HLSL writer supplied two source
operands for texld while its ps_1_4 target expected one (E7008).

Retry only the observed E7002/SM1.1–1.3 and texld operand-count E7008/SM1.4 failures once
with profile="ps_2_0". If the retry succeeds, return the ps_2_0 bytecode (which DXMT
and wined3d compile identically on ps_2_0+/ps_3_0 devices); if the retry also fails, keep the
original error and messages untouched. Zero impact on any shader that already compiled cleanly.

Idempotent; fails by name when an anchor moved.
Usage: patch-wine-vkd3d-sm1-texld.py WINE-DIR
"""
import hashlib
from pathlib import Path
import sys

MARKER = "madeira-bcd: hlsl sm1 texld fallback"
FILE = "libs/vkd3d/libs/vkd3d-utils/vkd3d_utils_main.c"
ANCHOR = "HRESULT WINAPI D3DCompile2VKD3D(const void *data, SIZE_T data_size, const char *filename,\n"
BC_OLD = "    struct vkd3d_shader_code byte_code;\n"
BC_NEW = "    struct vkd3d_shader_code byte_code = {0};\n"
CALL = "    ret = vkd3d_shader_compile(&compile_info, &byte_code, &messages);\n"
DUMP_CALL = (
    "    if (ret < 0) /* madeira-bcd: hlsl fail dump */\n"
    "        madeira_hlsl_fail_dump(&compile_info, &preprocess_info, profile, entry_point, flags, messages);\n"
)
HELPER = (
    "/* " + MARKER + " (tools/patch-wine-vkd3d-sm1-texld.py, build 1006, S.T.A.L.K.E.R. Clear Sky 11PC6B):\n"
    " * retry the E7002 failure of ps_1_1..ps_1_3 or the texld source-count E7008 of ps_1_4 (ECJY1H).\n"
    " * A failed ps_2_0 retry preserves the original error and diagnostics. */\n"
    "static int madeira_hlsl_sm1_texld_fallback(struct vkd3d_shader_compile_info *compile_info,\n"
    "        struct vkd3d_shader_hlsl_source_info *hlsl_info, const char *profile,\n"
    "        struct vkd3d_shader_code *byte_code, char **messages, int ret)\n"
    "{\n"
    "    static uint32_t reported;\n"
    "    struct vkd3d_shader_code retry_code = {0};\n"
    "    char *retry_messages = NULL;\n"
    "    const char *error_code, *diagnostic;\n"
    "    int retry_ret;\n"
    "\n"
    "    if (ret >= 0 || !profile || !messages || !*messages)\n"
    "        return ret;\n"
    "    if ((profile[0] != 'p' && profile[0] != 'P') || (profile[1] != 's' && profile[1] != 'S') ||\n"
    "            profile[2] != '_' || profile[3] != '1' || profile[4] != '_' ||\n"
    "            profile[5] < '1' || profile[5] > '4' || profile[6] != '\\0')\n"
    "        return ret;\n"
    "    error_code = profile[5] == '4' ? \"E7008\" : \"E7002\";\n"
    "    diagnostic = profile[5] == '4'\n"
    "            ? \"E7008: Invalid source parameter count 2 for instruction \\\"texld\\\" (\" : error_code;\n"
    "    if (!strstr(*messages, diagnostic) || !strstr(*messages, \"\\\"texld\\\"\") ||\n"
    "            (profile[5] == '4' && !strstr(*messages, \"); expected 1.\")))\n"
    "        return ret;\n"
    "\n"
    "    hlsl_info->profile = \"ps_2_0\";\n"
    "    retry_ret = vkd3d_shader_compile(compile_info, &retry_code, &retry_messages);\n"
    "    hlsl_info->profile = profile;\n"
    "    if (retry_ret < 0)\n"
    "    {\n"
    "        vkd3d_shader_free_messages(retry_messages);\n"
    "        vkd3d_shader_free_shader_code(&retry_code);\n"
    "        return ret;\n"
    "    }\n"
    "\n"
    "    vkd3d_shader_free_messages(*messages);\n"
    "    vkd3d_shader_free_shader_code(byte_code);\n"
    "    *byte_code = retry_code;\n"
    "    *messages = retry_messages;\n"
    "    if (vkd3d_atomic_increment_u32(&reported) <= 4)\n"
    "        ERR(\"[hlsl-sm1-fallback] madeira-bcd: profile %s failed with %s (texld); compiled as ps_2_0\\n\", profile, error_code);\n"
    "    return retry_ret;\n"
    "}\n"
    "\n"
)
RETRY_BLOCK = (
    "    if (ret < 0) /* " + MARKER + " */\n"
    "        ret = madeira_hlsl_sm1_texld_fallback(&compile_info, &hlsl_info, profile, &byte_code, &messages, ret);\n"
)
# The ps_1_1 through ps_1_3 helper that can remain in the warmed Wine checkout.
OLD_HELPER_SHA256 = "fd3c417c46ebb47dd3b47f972da8411632fbc505b02aa0c9c3750199e5c102f2"


def patch(src):
    if MARKER in src:
        if src.count(RETRY_BLOCK) != 1 or src.count(ANCHOR) != 1:
            raise ValueError("partial or changed hlsl sm1 texld fallback patch")
        if src.count(HELPER) == 1:
            return src
        begin = src.find("/* " + MARKER + " (")
        end = src.index(ANCHOR)
        if begin < 0 or begin >= end or hashlib.sha256(src[begin:end].encode()).hexdigest() != OLD_HELPER_SHA256:
            raise ValueError("unknown existing hlsl sm1 texld fallback helper")
        return src[:begin] + HELPER + src[end:]
    if src.count(ANCHOR) != 1:
        raise ValueError("D3DCompile2VKD3D of vkd3d_utils_main.c not found once (vkd3d changed)")
    if src.count(CALL) != 1 or src.index(CALL) < src.index(ANCHOR):
        raise ValueError("vkd3d_shader_compile call of D3DCompile2VKD3D not found once after function (vkd3d changed)")
    anchor_after = (CALL + DUMP_CALL) if (CALL + DUMP_CALL) in src else CALL
    out = src.replace(ANCHOR, HELPER + ANCHOR, 1).replace(anchor_after, anchor_after + RETRY_BLOCK, 1)
    if BC_OLD in out:
        out = out.replace(BC_OLD, BC_NEW, 1)
    return out


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: patch-wine-vkd3d-sm1-texld.py WINE-DIR")
    path = Path(sys.argv[1]) / FILE
    if not path.is_file():
        sys.exit(f"patch-wine-vkd3d-sm1-texld: {path} not found")
    source = path.read_text()
    try:
        result = patch(source)
    except ValueError as err:
        sys.exit(f"patch-wine-vkd3d-sm1-texld: {err}")
    if result == source:
        print("patch-wine-vkd3d-sm1-texld: already in")
    else:
        path.write_text(result)
        print("patch-wine-vkd3d-sm1-texld: patched")


if __name__ == "__main__":
    main()
