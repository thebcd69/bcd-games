#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Emit the existing SM4 floating-point ADD and MUL for HLSL half operands."""

from pathlib import Path
import sys

FILE = 'libs/vkd3d/libs/vkd3d-shader/hlsl_codegen.c'
MARKER = 'Modified by BCD (SM4 half arithmetic)'


def patch(source):
    for op in ('ADD', 'MUL'):
        old = (f'        case HLSL_OP2_{op}:\n'
               '            switch (dst_type->e.numeric.type)\n'
               '            {\n'
               '                case HLSL_TYPE_FLOAT:\n'
               f'                    generate_vsir_instr_expr_single_instr_op(ctx, program, expr, VSIR_OP_{op}, 0, 0, true);\n')
        new = old.replace('                case HLSL_TYPE_FLOAT:',
                          f'                case HLSL_TYPE_HALF: /* {MARKER} */\n'
                          '                case HLSL_TYPE_FLOAT:')
        upstream_before = old.replace('                case HLSL_TYPE_FLOAT:',
                                      '                case HLSL_TYPE_HALF:\n'
                                      '                case HLSL_TYPE_FLOAT:')
        upstream_after = old.replace('                case HLSL_TYPE_FLOAT:',
                                     '                case HLSL_TYPE_FLOAT:\n'
                                     '                case HLSL_TYPE_HALF:')
        if (source.count(new) == 1 and old not in source) or (
                (source.count(upstream_before) == 1 or source.count(upstream_after) == 1) and old not in source):
            continue
        if source.count(old) != 1 or new in source:
            raise ValueError(f'SM4 {op} anchor changed')
        source = source.replace(old, new, 1)
    return source


if __name__ == '__main__':
    try:
        path = Path(sys.argv[1]) / FILE
        before = path.read_text()
        after = patch(before)
        if after != before:
            path.write_text(after)
    except (OSError, ValueError, IndexError) as error:
        sys.exit(f'patch-wine-vkd3d-half-arithmetic: {error}')
    print('Wine SM4 half add/multiply ' + ('added' if after != before else 'already applied'))
