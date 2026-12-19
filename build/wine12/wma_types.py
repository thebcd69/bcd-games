#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Build RC2's WMA type getters. The 11.4 control remains an explicit lab opt-in."""
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile
from prepare import ROOT, digest, require

DLL = 'arm64ec-windows/winegstreamer.dll'
SOURCE = 'd0b939f74c32f8e025d34d35451fb9d98949ebaeb9abcee9201bd0078f8951cb'
MODULE = 'dlls/winegstreamer/'
# Modified by BCD 2026-12-16. Native and WoW64 use the same WMA media types.
TARGETS = {
    'arm64ec': ('arm64ec-w64-mingw32-clang', 0x8664),
    'aarch64': ('aarch64-w64-mingw32-clang', 0xaa64),
    'i386': ('i686-w64-mingw32-gcc', 0x014c),
}


def identity():
    flag = os.environ.get('BCD_LAB_WMA', '0')
    require(flag in ('0', '1'), 'BCD_LAB_WMA must be 0 or 1')
    return digest(Path(__file__)) if flag == '1' else None


def patch(source):
    """Source Reader needs independent media types, including codec private data."""
    for stream in ('Input', 'Output'):
        name = 'transform_Get' + stream + 'CurrentType'
        pos = source.index('static HRESULT WINAPI ' + name + '(')
        start = source.index('\n{', pos)
        end = source.index('\n}', start)
        require(source[start:end].count('return E_NOTIMPL;') == 1, 'Recheck ' + name)
        field = 'decoder->' + stream.lower() + '_type'
        body = '''
{
    /* Modified by BCD 2026-12-16. Return a copy of the negotiated WMA type. */
    struct wma_decoder *decoder = impl_from_IMFTransform(iface);

    if (!type) return E_POINTER;
    *type = NULL;
    if (id) return MF_E_INVALIDSTREAMNUMBER;
    if (IsEqualGUID(&FIELD.majortype, &GUID_NULL))
        return MF_E_TRANSFORM_TYPE_NOT_SET;

    return MFCreateMediaTypeFromRepresentation(AM_MEDIA_TYPE_REPRESENTATION, &FIELD, type);'''
        source = source[:start] + body.replace('FIELD', field) + source[end:]
    return source


def command(rules, cache, target, work, inputs, arch):
    recipes = re.findall('^' + re.escape(MODULE + arch + '-windows/' + target) + r': [^\n]+\n\t([^\n]+)', rules, re.M)
    require(len(recipes) == 1, 'Unexpected codec recipe for ' + target)
    line = recipes[0]
    for var in (arch + '_CC', arch + '_CFLAGS', arch + '_LDFLAGS'):
        values = re.findall('^' + var + r' = (.*)$', rules, re.M)
        require(len(values) == 1, 'Missing ' + var)
        line = line.replace('$(' + var + ')', values[0])
    args = []
    for arg in shlex.split(line):
        if arg == '$@':
            arg = str(work / target)
        elif arg.startswith('-I'):
            arg = '-I' + str(cache / arg[2:])
        elif arg == '.' or arg.startswith(('dlls/', 'libs/', '../dlls/', '/')):
            path = (cache / arg).resolve()
            arg = str(inputs.get(path, path))
        require('$' not in arg, 'Unexpected variable in ' + target)
        args.append(arg)
    require(args.count('-o') == 1 and args[args.index('-o') + 1] == str(work / target),
            'Unexpected codec destination')
    require(all(args.count(str(f)) == 1 for f in inputs.values()), 'Missing private WMA input')
    return args


def interface(path, readobj):
    text = subprocess.check_output([readobj, '--coff-imports', '--coff-exports', path], text=True)
    names = [re.sub(r' \(\d+\)$', '', s.strip()) for s in text.splitlines()
             if s.strip().startswith(('Name: ', 'Ordinal: ', 'Symbol: ', 'Import {', 'DelayImport {', 'Export {'))]
    require('Export {' in names and 'Import {' in names, 'Codec has no interface')
    return names


def build(version, wine, mingw, dest, arch='arm64ec'):
    require(arch in TARGETS and (version == '12' or (version == '11' and arch == 'arm64ec' and identity())),
            'Unexpected WMA build or target')
    compiler, machine = TARGETS[arch]
    output = MODULE + arch + '-windows/'
    wine, mingw = wine.resolve(strict=True), mingw.resolve(strict=True)
    require(dest == dest.resolve() and dest.parts[-2:] == (arch + '-windows', 'winegstreamer.dll')
            and not any(dest.is_relative_to(p) for p in (ROOT, wine, mingw)), 'Expected a private codec output')
    source = wine / MODULE / 'wma_decoder.c'
    require(digest(source) == SOURCE, 'Recheck this WMA implementation and ABI')
    cache = wine / ('build-' + arch)
    rules = (cache / 'Makefile').read_text().replace('\\\n', ' ')
    pe = runpy.run_path(str(ROOT / 'tools/wine-fresh-pe.py'))
    strip, readobj = mingw / 'llvm-strip', mingw / 'llvm-readobj'
    keep_symbols = version == '12' and arch != 'i386'
    with tempfile.TemporaryDirectory(prefix='bcd-wma-', dir=dest.parent) as tmp:
        work = Path(tmp)
        env = dict(os.environ, PATH=str(mingw) + os.pathsep + os.environ['PATH'], TMPDIR=tmp)
        local = work / 'wma_decoder.c'
        local.write_text(patch(source.read_text()))
        obj = 'wma_decoder.o'
        cc = command(rules, cache, obj, work, {source: local}, arch)
        require(Path(cc[0]).name == compiler, 'Unexpected codec compiler')
        cc.extend(["-fdebug-compilation-dir=.", "-ffile-prefix-map=" + tmp + "=."])
        subprocess.run(cc, env=env, cwd=work, check=True)
        reference = work / 'original.dll'
        pe['finish'](str(cache / output / dest.name), str(reference), str(strip), keep_symbols, 0x10000)
        if version == '11':
            require(digest(reference) == digest(dest), 'Unexpected Wine 11.4 codec baseline')
        baseline = interface(reference, readobj)
        for candidate in (False, True):
            inputs = {cache / output / obj: work / obj} if candidate else {}
            ld = command(rules, cache, dest.name, work, inputs, arch)
            require(Path(ld[0]).name == 'winegcc', 'Unexpected codec linker')
            if version == '11':
                # tools/build-wine-extra-dlls.sh uses immediate MF imports on 11.4.
                delayed = ('-Wl,-delayload,mfplat.dll', '-Wl,-delayload,mf.dll')
                require(all(ld.count(x) == 1 for x in delayed) or all(x not in ld for x in delayed),
                        'Partial MF delay imports')
                ld = [arg for arg in ld if arg not in delayed]
            # Stamp both PE and export-table timestamps consistently across
            # the control-only and dual products.
            ld.append('-Wl,-timestamp:0')
            subprocess.run(ld, env=env, cwd=work, check=True)
            out = work / ('patched.dll' if candidate else 'control.dll')
            pe['finish'](str(work / dest.name), str(out), str(strip), keep_symbols, 0x10000)
            require(pe['PE'](out.read_bytes()).machine == machine and interface(out, readobj) == baseline,
                    'Changed codec imports, exports or target')
            same, reason = pe['same'](reference, out, strip)
            require(same != candidate, 'Unexpected WMA comparison ' + reason)
        out.replace(dest)
    print('Private WMA current types, Wine', version, arch, digest(dest))
