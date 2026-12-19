#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Apply the shared BCD controls to private RC2 sources. 11.4 is never an input tree."""
from pathlib import Path
import runpy
import subprocess
import sys

from prepare import ROOT, RELEASE, require

TOOLS = ROOT / 'tools'


def apply(wine, names, *paths):
    for name in names.split():
        file = name if name.startswith('wineserver-') and name != 'wineserver-sendport-cache' else 'wine-' + name
        script = TOOLS / ('patch-' + file + '.py')
        args = [wine / rel for rel in paths] if paths else [wine]
        subprocess.run([sys.executable, '-B', script, *args], cwd=wine, check=True)


def replace(text, old, new):
    require(text.count(old) == 1, 'Review Wine 12 input: ' + old[:96])
    return text.replace(old, new)


def local_files(wine):
    # RC2 has a separate NTSTATUS path for the FullAttributes server
    # fallback. Route its read only, preserving all subsequent handling.
    src = wine / 'dlls/ntdll/unix/file.c'
    text = src.read_text()
    header = '/***********************************************************************\n *           get_full_path\n'
    helper = (ROOT / 'build/ntdll-unix/app_local_dll_ios.h').read_text()
    text = replace(text, header, '/* BCD 2026-12-16. App-local DLL reads on iOS. */\n' + helper + '\n\n' + header)
    call = 'get_nt_and_unix_names( &new_attr, &nt_name, &unix_name, '
    read = call.replace('get_nt_and_unix_names', 'madeira_dll_read_names')
    text = replace(text, 'else status = ' + call + 'disposition,\n                                         options & FILE_OPEN_REPARSE_POINT );',
                   'else status = ' + read + 'disposition,\n                                          options & FILE_OPEN_REPARSE_POINT, access, options );')
    for before, after in (('    status = ', ';'), ('    if (!(status = ', '))')):
        text = replace(text, before + call + 'FILE_OPEN, TRUE )' + after,
                       before + read + 'FILE_OPEN, TRUE, FILE_READ_ATTRIBUTES, 0 )' + after)
    delete = text.split('NTSTATUS WINAPI NtDeleteFile(', 1)[1].split('NTSTATUS WINAPI NtQueryFullAttributesFile(', 1)[0]
    require(call + 'FILE_OPEN, FALSE' in delete and 'madeira_dll_read_names(' not in delete,
            'Never redirect deletes')
    src.write_text(text)


def server_diagnostics(wine):
    # RC2 collects name, type, root and attributes in object_params.
    # Attach the existing bounded diagnostics after failed opens only.
    script = runpy.run_path(str(TOOLS / 'patch-wineserver-object-open-trace.py'))
    file = wine / 'server/object.c'
    text = file.read_text()
    anchor = script['ANCHOR_COMMENT']
    start = text.index(anchor + 'void *open_named_object( const struct object_params *params )')
    end = text.index('\n}', start)
    fn = text[start:end]
    tail = '        release_object( obj );\n    }\n'
    call = '    madeira_obj_open_fail( params->root, params->ops, &params->name, params->attr );\n'
    fn = replace(fn, tail + '    return NULL;', tail + '#ifdef WINE_IOS\n' + call + '#endif\n    return NULL;')
    file.write_text(text[:start] + script['HELPER'] + fn + text[end:])

    script = runpy.run_path(str(TOOLS / 'patch-wineserver-proc-log.py'))
    file = wine / 'server/process.c'
    text = file.read_text()
    for prefix in ('REFUSE', 'NEW'):
        old, new = [script[prefix + suffix].replace('objattr->attributes', 'params.attr') for suffix in ('_OLD', '_NEW')]
        text = replace(text, old, new)
    file.write_text(text)


def verify_upstream(wine):
    # BCD's fixes for a freed VEH successor and stack wait entries are
    # already upstream. Retain RC2's batching and memory barriers.
    sync = (wine / 'dlls/ntdll/sync.c').read_text()
    acquire = 'ReadPointerAcquire( (void * volatile *)&entry.addr )'
    require(sync.count(acquire) == 1, 'Review RC2 address waiter')
    for name in ('All', 'Single'):
        code = sync.split('void WINAPI RtlWakeAddress' + name + '(', 1)[1].split('\n}', 1)[0]
        pos = [code.index(s) for s in ('tid = entry->tid;', 'list_remove( &entry->entry );',
                                      'WritePointerRelease( (void * volatile *)&entry->addr, NULL );')]
        require(pos == sorted(pos) and 'entry->' not in code[pos[-1]:].split(';', 1)[1], 'Review RC2 wake order')
    text = (wine / 'dlls/ntdll/exception.c').read_text()
    cb = text.split('static LONG call_vectored_handlers(', 1)[1].split('\n}', 1)[0]
    require(cb.count('entry = entry->Flink;') == 1 and
            'RtlEnterCriticalSection( &vectored_handlers_section );\n        entry = entry->Flink;\n'
            '        if (!--*handler->count)' in cb, 'Review RC2 vectored handler lifetime')


def apply_runtime(wine):
    require(wine.name == RELEASE and not wine.is_symlink() and (wine / 'VERSION').is_file(),
            'Private RC2 source required')
    verify_upstream(wine)
    file = 'dlls/ntdll/unix/file.c'
    sync = 'dlls/ntdll/unix/sync.c'
    apply(wine, 'guest-log guest-log-tag guest-log-service guest-log-renpy guest-log-trace '
          'guest-log-redact guest-log-secrets guest-log-ring file-trace file-census globalroot', file)
    local_files(wine)
    apply(wine, 'file-info-fstat hide-host-version-plist dir-storm file-xattr-one-list', file)
    apply(wine, 'dns-trace dns-refuse-crash', 'dlls/ws2_32/unixlib.c')
    apply(wine, 'gl-null-sync d3dx9-volume-resource xaudio2-callbacks')
    from legacy_shaders import patch as patch_compiler
    patch_compiler(wine)
    apply(wine, 'rpc-np-diag rpc-assoc-rebind cpu-error-diag msgbox-timeout wintrust-diag wintrust-root-pin '
          'mf-session-keep-node wmreader-compressed-streams mfplat-d3d9-discard-copy')
    apply(wine, 'waiter-read lock-orphan lock-orphan-default orphan-safe-read yield-mode sleep-kernel-apc', sync)
    apply(wine, 'overlapped-system-apc')
    apply(wine, 'woa-recheck', 'dlls/ntdll/sync.c', sync)
    verify_upstream(wine)
    apply(wine, 'avail-phys iokit-string battery-ios', 'dlls/ntdll/unix/system.c')
    apply(wine, 'wineserver-async-cancel wineserver-sendport-cache')
    server_diagnostics(wine)
    apply(wine, 'enumfonts-facename x64-machine veh-add-log msvcrt-initdiag')
    verify_upstream(wine)
    apply(wine, 'heap-exec-flush', 'dlls/ntdll/heap.c')
    apply(wine, 'loader-import-diag loader-import-appdir dinput-cdecl-callbacks apiset-memory-1-1-7 '
          'dxdiagn-directshow h264-mft-cpu-output')
    apply(wine, 'xinput-vibration', 'dlls/xinput1_3/main.c')
    apply(wine, 'wgi-host-pads', 'dlls/windows.gaming.input')
    apply(wine, 'msvcrt-datasync', 'dlls/msvcrt/main.c')
    apply(wine, 'd2d1-dc-readback', 'dlls/d2d1/dc_render_target.c')


if __name__ == '__main__':
    apply_runtime(Path(sys.argv[1]))
