#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the actual prepared RC2 shader compiler, without running a game.

Reuse the fixtures and FX binary reader originally contributed by 125hz
(see tests/host/check-vkd3d-fx2-effects.py). The regular 11.4 test runs
separately, untouched. The comparison compiler here differs in fx.c only.
"""
import argparse
import ast
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

from prepare import ROOT, digest, require
from legacy_shaders import SHADERS


def fixtures():
    # The shared test also runs the entire 11.4 suite at module scope.
    # Load only its fixtures, readers and compiler front end.
    file = ROOT / 'tests/host/check-vkd3d-fx2-effects.py'
    tree = ast.parse(file.read_text(), filename=str(file))
    nodes = []
    active = False
    for node in tree.body:
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == 'DRIVER':
            active = True
        if active and isinstance(node, (ast.Assign, ast.FunctionDef, ast.ClassDef)):
            if not isinstance(node, ast.FunctionDef) or node.name != 'build':
                nodes.append(node)
    ns = dict(os=os, re=re, struct=struct, subprocess=subprocess,
              check=lambda desc, ok, detail='': require(ok, f'{desc}: {detail}'))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(file), 'exec'), ns)
    return ns


def build(wine, pristine, tmp, driver):
    require(digest(pristine) == '675021cfe1bda3af4fa1afe1c1df13edd072ccbf1ec3ab5c4e0c457f49df9bb8',
            'Wrong pristine RC2 fx.c')
    sh = wine / SHADERS
    vk = wine / 'libs/vkd3d'
    gen = wine / 'build-native/include'
    require(gen.is_dir(), 'Build the RC2 generated headers before this test')
    cc = os.environ.get('CC') or shutil.which('clang')
    require(cc and shutil.which('bison') and shutil.which('flex'), 'Need Clang, Bison 3 and flex')
    generated = []
    for base in ('hlsl', 'preproc'):
        parser = tmp / f'{base}.tab.c'
        lexer = tmp / f'{base}.yy.c'
        subprocess.run(['bison', '-o', parser, f'--defines={tmp}/{base}.tab.h', sh / (base + '.y')], check=True)
        subprocess.run(['flex', '-o', lexer, sh / (base + '.l')], check=True)
        generated += [parser, lexer]
    (tmp / 'driver.c').write_text(driver)
    sources = sorted(p for p in sh.glob('*.c') if p.name != 'fx.c')
    sources += [vk / 'libs/vkd3d-common' / (n + '.c') for n in ('debug', 'error', 'memory', 'string')]
    includes = [tmp, vk, vk / 'include', vk / 'include/private', sh, gen, wine / 'include']
    flags = ['-O1', '-w', '-DHAVE_STRTOF_L=1', '-include', 'xlocale.h',
             '-DWINE_NO_NAMELESS_EXTENSION', '-DLIBVKD3D_SHADER_SOURCE', '-D__WINESRC__', '-DWINE_UNIX_LIB',
             '-DHAVE_SYNC_ADD_AND_FETCH=1', '-DHAVE_SYNC_BOOL_COMPARE_AND_SWAP=1']
    flags += ['-I' + str(p) for p in includes]
    common = []
    for i, path in enumerate(sources + generated + [tmp / 'driver.c']):
        obj = tmp / f'u{i}.o'
        subprocess.run([cc, *flags, '-c', path, '-o', obj], check=True)
        common.append(obj)
    reset = 'if (bcd_reset_effect_enabled()) bcd_reset_effect_shader(ctx);'
    live = (sh / 'fx.c').read_text()
    require(live.count(reset) == 1, 'Recheck RC2 reset point')
    (tmp / 'disabled.c').write_text(live.replace(reset, '(void)0;'))
    out = {}
    for name, file in [('patched', sh / 'fx.c'), ('noreset', tmp / 'disabled.c'), ('baseline', pristine)]:
        out[name] = tmp / name
        subprocess.run([cc, *flags, file, *common, '-o', out[name], '-lm', '-lpthread'], check=True)
    loop_driver = tmp / 'loop.c'
    loop_driver.write_text(loop_fixture()[1])
    out['loops'] = tmp / 'loops'
    subprocess.run([cc, *flags, loop_driver, *common[:-1], sh / 'fx.c', '-o', out['loops'], '-lm', '-lpthread'], check=True)
    return out


def verify(ns, exes, tmp):
    compile_with = ns['compile_with']
    new = exes['patched']
    for label, src, check in [('sample', ns['SAMPLE'], ns['check_sample']), ('astro', ns['ASTRO'], ns['check_astro'])]:
        rc, data, err = compile_with(new, 'fx_2_0', src, tmp, label + '-read')
        require(not rc and data, err)
        effect = ns['read_effect'](data)
        effect['_data'] = data
        check(effect)
    caught, total = set(), 0
    for tag, (profile, src) in ns['EFFECTS'].items():
        for kind in ['patched', 'noreset']:
            rows = ns['shaders_vs_alone'](exes[kind], tag, profile, src, tmp)
            require(isinstance(rows, list) and rows, f'{kind} {tag}: {rows}')
            for fn, prof, same in rows:
                if kind == 'noreset':
                    if not same:
                        caught.add((tag, fn, prof))
                else:
                    require(same, f'{tag} {fn} differs from its standalone {prof} binary')
                    total += 1
    # RC2 no longer uses the old constant_defs list. literal-over-uniform
    # must compile correctly but does not need that one particular reset.
    controls = {('two-techniques', 'VS', 'vs_2_0'), ('two-uniforms-one-register', 'PS', 'ps_2_0'),
                ('fx4-two-passes', 'PSA', 'ps_4_0'), ('fx4-two-passes', 'VS', 'vs_4_0'),
                ('fx5-two-passes', 'VS', 'vs_5_0')}
    require(controls <= caught, f'Missing negative controls: {controls - caught}')
    print(f'PASS {len(ns["EFFECTS"])} effects, {total} isolated shader comparisons, {len(caught)} negative controls')
    corpus = {**ns['EFFECTS'], **ns['CORPUS']}
    for tag, (profile, src) in corpus.items():
        effect = profile.startswith('fx')
        entry = '-' if effect else 'main'
        rc, data, err = compile_with(exes['baseline'], profile, src, tmp, tag + '-stock', entry)
        off, original, _ = compile_with(new, profile, src, tmp, tag + '-off', entry, writer='0')
        now, result, detail = compile_with(new, profile, src, tmp, tag + '-on', entry)
        require(rc >= 0 and off == rc and data == original, 'Opt-out mismatch or crash: ' + tag)
        require(now == 0 and result, f'{tag}: {detail[-500:]}')
        if not effect:
            require(not rc and data == result, 'Unrelated shader changed: ' + tag)
        if tag in ('sample', 'astro'):
            require(rc != 0 and 'E5017' in err, 'Recheck baseline for ' + tag)
    print(f'PASS {len(corpus)} opt-out comparisons against pristine RC2 fx.c and separate shader compilation')


def loop_fixture():
    file = ROOT / 'tests/host/check-vkd3d-loop-fallback.py'
    nodes = []
    driver = None
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.FunctionDef) and node.name in (
                'sm1_prepare', 'sm1_execute', 'sm1_equal', 'constant', 'game_texels'):
            nodes.append(node)
        elif isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == 'OPERAND':
            nodes.append(node)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and 'int main(int argc, char **argv)' in node.value:
            driver = node.value
    require(len(nodes) == 6 and driver, 'Recheck shared D3D9 shader harness')
    ns = dict(re=re, math=math)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(file), 'exec'), ns)
    return ns, driver


def check_loops(tmp, binary):
    ns, _ = loop_fixture()
    source = ROOT / 'tests/fixtures/hlsl/loop-runtime-count.hlsl'
    outcomes = []
    for name, setting in [('native', None), ('expanded', '40')]:
        blob = tmp / (name + '.bin')
        env = os.environ.copy()
        if setting:
            env['MADEIRA_HLSL_LOOP_FALLBACK'] = setting
        cmd = [binary, 'hlsl', source, 'ps_3_0', '0x10009', '1', blob]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env, check=True)
        require('ret=0 ' in result.stdout, result.stdout)
        asm = subprocess.check_output([binary, 'asm', blob, 'ps_3_0'], text=True)
        sampler = re.search(r'^texld [^,]+, [^,]+, s(\d+)', asm, re.M)
        require(sampler and ('rep i' in asm) == (setting is None), 'Missing SM3 shader or loop instruction')
        ns['position'] = int(sampler.group(1))
        pr = ns['sm1_prepare'](asm)
        values = []
        for count in range(42):
            values.append(ns['sm1_execute'](pr, {0: [0.3, 0.6, 0.0, 0.0]}, ns['constant'], ns['game_texels'](count)))
        outcomes.append(values)
        print(f'ps_3_0: {name} {blob.stat().st_size} bytes, {asm.count("texldl ")} TEXLDL instructions')
    native, expanded = outcomes
    require(len({tuple(round(x, 12) for x in value) for value in native}) == 42, 'No distinct dynamic loop values')
    differs = [n for n in range(42) if not ns['sm1_equal'](native[n], expanded[n])]
    require(differs == [41], f'SM3 dynamic loop differences: {differs}')
    print('PASS ps_3_0 native REP/BREAK and 40-copy fallback through count 40, with 41 as negative control')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wine', type=Path)
    parser.add_argument('pristine_fx', type=Path)
    args = parser.parse_args()
    for key in ('MADEIRA_FX_WRITER', 'MADEIRA_HLSL_LOOP_FALLBACK', 'MADEIRA_HLSL_FAIL_DUMP'):
        os.environ.pop(key, None)
    ns = fixtures()
    with tempfile.TemporaryDirectory(prefix='bcd-wine12-shaders-') as tmp:
        folder = Path(tmp)
        exes = build(args.wine, args.pristine_fx, folder, ns['DRIVER'])
        verify(ns, exes, folder)
        check_loops(folder, exes["loops"])


if __name__ == '__main__':
    main()
