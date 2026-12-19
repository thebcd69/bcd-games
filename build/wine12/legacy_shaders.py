#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Apply BCD's older HLSL compatibility to RC2 without replacing its compiler."""
import runpy

from prepare import require
from runtime import TOOLS, apply, replace

SHADERS = 'libs/vkd3d/libs/vkd3d-shader'
NOTICE = '/* Modified by BCD on 2026-12-16 for the Wine 12 RC2 compiler. */\n'


def script(name):
    return runpy.run_path(str(TOOLS / ('patch-wine-' + name + '.py')))


def lexer(folder):
    file = folder / 'hlsl.l'
    text = file.read_text()
    # Retain namespace-aware name lookup. A qualified name wins the
    # longest match against each of the compatibility spellings.
    resolve = 'return resolve_identifier(ctx, yytext, &yylval->identifier);'
    require(text.count(resolve) == 1 and 'WS                      [ ' in text,
            'Review Wine 12 HLSL token handling')
    for word, token in [('point', 'KW_POINT')] + script('vkd3d-keyword-names')['WORDS']:
        original = script('vkd3d-keyword-names')['old_rule'](word, token)
        new = (word + '/({WS}|{NEWLINE})+[A-Za-z_] {return ' + token + ';}\n'
               + word.ljust(24) + '{\n'
               + '                            struct hlsl_ctx *ctx = yyget_extra(yyscanner);\n'
               + '                            ' + resolve + '\n                        }\n')
        text = replace(text, original, new)
    file.write_text(NOTICE + text)


def reservations(folder):
    file = folder / 'hlsl.y'
    # RC2 separates namespace-qualified names from stage/register names.
    # Preserve all four of its unqualified_identifier productions.
    patch = script('vkd3d-register-target')['patch']
    state = patch.__globals__
    tails = {}
    for key, tail in state['TAIL_OLD'].items():
        tail = tail.replace('any_identifier', 'unqualified_identifier')
        if key == 'reg,space':
            tail = tail.replace("expr ']' ','", "expr ']'\n            ','")
        tails[key] = tail
    state['TAIL_OLD'] = tails
    file.write_text(NOTICE + patch(file.read_text()))


def unroll(folder):
    file = folder / 'hlsl_codegen.c'
    text = file.read_text()
    # RC2 supports SM4 half ADD and MUL natively. It also added a second
    # loop analysis pass. Never retry in that analysis-only pass.
    for op in ['ADD', 'MUL']:
        cases = ('HALF', 'FLOAT') if op == 'ADD' else ('FLOAT', 'HALF')
        native = (f'case HLSL_TYPE_{cases[0]}:\n                case HLSL_TYPE_{cases[1]}:\n'
                  '                    generate_vsir_instr_expr_single_instr_op(ctx, program, expr, VSIR_OP_'
                  + op + ', 0, 0, true);')
        require(native in text, 'Recheck native half support: ' + op)
    patch = script('vkd3d-loop-fallback')['patch']
    state = patch.__globals__
    state['UNROLL'] = ('static bool loop_unrolling_unroll_loop(struct hlsl_ctx *ctx, struct hlsl_block *block,\n'
                       '        struct hlsl_ir_loop *loop, unsigned int unroll_limit, bool identify_limiter)\n')
    for key in ('CALL', 'CALL_NEW', 'HELPER'):
        for arg in ('unroll_limit', 'copies'):
            old = 'loop_unrolling_unroll_loop(ctx, program, loop, ' + arg
            state[key] = state[key].replace(old + ')', old + ', false)')
    file.write_text(NOTICE + patch(text))


def hresults(wine):
    # The D3DX10 compiler moved into d3dx9_36. Preserve its SDK-specific
    # D3DCompileFromMemory call and return its actual HRESULT in both paths.
    patch = script('d3dx-hresult')
    effect, modern, extra = patch['EDITS']
    file = wine / 'dlls/d3dx9_36/d3dx10_compiler.c'
    text = file.read_text()
    start = text.index('HRESULT WINAPI D3DX10CompileFromMemory(')
    begin = text.index('#if D3DX10_SDK_VERSION < 40\n', start)
    end = text.index('#endif\n}', begin) + len('#endif\n')
    block = text[begin:end]
    require(block.count('return D3DCompile') == 2, 'Review D3DX10 SDK variants')
    new = block.replace('return D3DCompile', 'hr = D3DCompile')
    new += '    ' + patch['NOTE'] + '    if (hresult)\n        *hresult = hr;\n    return hr;\n'
    edits = [effect[1][0], (block, new), *extra[1]]
    file.write_text(NOTICE + patch['patch_file'](str(file), edits, text))
    file = wine / modern[0]
    file.write_text(NOTICE + patch['patch_file'](str(file), modern[1], file.read_text()))


# BCD's per-shader state reset, adapted to RC2. Old constant_defs and
# d3dsincosconst were removed by upstream. Only effect modules use this.
RESET = r"""static bool bcd_reset_effect_enabled(void)
{
    const char *mode = getenv("MADEIRA_FX_WRITER");
    return !mode || strcmp(mode, "0");
}

static void bcd_reset_effect_shader(struct hlsl_ctx *ctx)
{
    struct hlsl_ir_var *var, *next;
    struct hlsl_buffer *buffer;
    struct hlsl_scope *scope;
    unsigned int k;

    LIST_FOR_EACH_ENTRY_SAFE(var, next, &ctx->globals->vars, struct hlsl_ir_var, scope_entry)
    {
        if (!var->is_synthetic) continue;
        list_remove(&var->scope_entry);
        list_add_tail(&ctx->dummy_scope->vars, &var->scope_entry);
    }
    ctx->ssa_count = ctx->temp_count = ctx->indexable_temp_count = 0;
    LIST_FOR_EACH_ENTRY(scope, &ctx->scopes, struct hlsl_scope, entry)
    {
        LIST_FOR_EACH_ENTRY(var, &scope->vars, struct hlsl_ir_var, scope_entry)
        {
            memset(var->regs, 0, sizeof(var->regs));
            memset(var->bind_count, 0, sizeof(var->bind_count));
            var->is_read = false;
            for (k = 0; k <= HLSL_REGSET_LAST_OBJECT; ++k)
                if (var->objects_usage[k])
                    memset(var->objects_usage[k], 0, var->data_type->reg_size[k] * sizeof(*var->objects_usage[k]));
        }
    }
    LIST_FOR_EACH_ENTRY(buffer, &ctx->buffers, struct hlsl_buffer, entry)
    {
        buffer->size = buffer->used_size = 0;
        memset(&buffer->reg, 0, sizeof(buffer->reg));
        buffer->manually_packed_elements = buffer->automatically_packed_elements = false;
    }
}

"""


def fx2(text):
    """Adapt 125hz's 11.4 writer to RC2's own resolver and shader compiler.

    The source is in the existing pinned Wine iOS submodule. Never edit it.
    Old and new share the same FX2 state and resource encoding. Keep RC2's
    handling of multi-argument numeric assignments, including with the
    extra FX2 writer disabled.
    """
    import hashlib
    source = (TOOLS.parent / 'wine' / SHADERS / 'fx.c').read_bytes()
    require(hashlib.sha256(source).hexdigest() ==
            '69a817994ff07b0de5cd255d741b7cced0defaf994891f5b3f5ef5a2a083f820',
            'Review Wine iOS FX2 writer changes before porting to RC2')
    lines = source.decode().splitlines(keepends=True)

    def shared(first, last):
        return ''.join(lines[first-1:last])

    def edit(start, end, transform):
        nonlocal text
        i = text.index(start)
        j = text.index(end, i + len(start))
        text = text[:i] + transform(text[i:j]) + text[j:]

    ops = '    const struct fx_write_context_ops *ops;'
    text = replace(text, ops, shared(313, 336) + ops)
    head = 'static void write_fx_2_pass('
    text = replace(text, head, 'static bool bcd_reset_effect_enabled(void);\n\n' + head)
    edit(head, 'enum fx_4_type_constants', lambda s: replace(s,
        '    count = write_state_block(var, 0, fx);',
        '''    fx->fx_2_target.element = ~0u;
    fx->fx_2_target.state = 0;
    count = write_state_block(var, 0, fx);'''))
    edit('static void write_fx_2_technique(', 'static uint32_t write_fx_2_default_value(',
         lambda s: replace(s, '        write_pass(pass, fx);', '''        fx->fx_2_target.technique = fx->technique_count;
        fx->fx_2_target.index = count;
        write_pass(pass, fx);'''))
    edit('static uint32_t write_fx_2_default_value(', 'static bool bcd_reset_effect_enabled(void)\n{',
         lambda s: replace(s, '    if (!value)\n        return 0;', '''    if (!value)
    {
        if (!bcd_reset_effect_enabled()) return 0;
        comp_count = hlsl_type_component_count(value_type);
        for (i = 0; i < comp_count; ++i)
            put_u32(buffer, 0);
        return offset;
    }'''))
    initializers = shared(2083, 2190).replace('fx_writer_enabled()', 'bcd_reset_effect_enabled()')
    initializers = replace(initializers, 'if (var->state_blocks)',
                           'if (var->state_blocks && i < var->state_block_count && var->state_blocks[i])')
    edit('static uint32_t write_fx_2_object_initializer(', 'static uint32_t write_fx_2_initial_value(',
         lambda _: initializers)
    helpers = shared(2349, 2504).replace('write_fx_2_state_type(', 'bcd_fx_2_state_type(')
    helpers = replace(helpers, '    /* A sampler', '''    if (!bcd_reset_effect_enabled() || entry->args_count != 1)
    {
        rc2_write_fx_2_state_assignment(var, entry, fx);
        ++fx->fx_2_target.state;
        return;
    }

    /* A sampler''')
    # A sampler may also carry an RC2 multiple-argument constant. Its
    # assignment records must target the sampler's temporary state buffer.
    def original(s):
        s = replace(s, 'static void write_fx_2_state_assignment(', 'static void rc2_write_fx_2_state_assignment(')
        s = replace(s, 'struct vkd3d_bytecode_buffer *buffer = &fx->structured;',
                    'struct vkd3d_bytecode_buffer *buffer = fx->fx_2_state_buffer ? fx->fx_2_state_buffer : &fx->structured;')
        return s + helpers

    edit('static void write_fx_2_state_assignment(', 'static void resolve_fx_2_state_block_values(', original)
    edit('    put_u32(structured, fx.object_variable_count - 1);',
         '    set_u32(structured, parameter_count, fx.parameter_count);',
         lambda _: shared(2538, 2547))
    text = replace(text, '    vkd3d_free(fx.objects.data);',
                   '    vkd3d_free(fx.objects.data);\n    vkd3d_free(fx.resources.data);')
    text = replace(text, '    if (!replace_context->values)\n        return false;',
                   '''    bool fx2 = ctx->profile->major_version == 2 && bcd_reset_effect_enabled();
    if (!replace_context->values && !fx2)
        return false;''')
    text = replace(text, '    if (!get_fx_4_state_enum_value(replace_context->values, state_constant->name, &value))',
                   '''    if (fx2 && !ascii_strcasecmp(state_constant->name, "FALSE"))
        value = 0;
    else if (fx2 && !ascii_strcasecmp(state_constant->name, "TRUE"))
        value = 1;
    else if (!replace_context->values)
        return false;
    else if (!get_fx_4_state_enum_value(replace_context->values, state_constant->name, &value))''')
    return text


def effects(folder):
    file = folder / 'fx.c'
    text = file.read_text()
    head = 'static bool compile_shader(const struct hlsl_ir_compile *compile, struct fx_write_context *fx,'
    text = replace(text, head, RESET + head)
    emit = '    ret = hlsl_emit_vsir(ctx, &compile_info, compile->decl, &compile->initializers, &program, &reflection);'
    text = replace(text, emit, '    if (bcd_reset_effect_enabled()) bcd_reset_effect_shader(ctx);\n' + emit)
    check = '        if (!is_type_supported_fx_2(ctx, var->data_type, &var->loc))'
    text = replace(text, check, '        if (var->is_synthetic && bcd_reset_effect_enabled()) continue;\n' + check)
    file.write_text(NOTICE + '/* FX2 writer adapted from Wine iOS by 125hz and BCD, LGPL-2.1-or-later. */\n'
                    + fx2(text))


def patch(wine):
    folder = wine / SHADERS
    lexer(folder)
    reservations(folder)
    hresults(wine)
    apply(wine, 'd3dcompile-diag vkd3d-hlsl-fail-dump vkd3d-sm1-texld d3dx9-effect-compiler')
    unroll(folder)
    effects(folder)
