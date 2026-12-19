# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Private diagnostic input. BCD_RTCS_TRACE_DIR contains the rebuilt 11.4
ntdll-fresh.dll and xtajit64.dll. Keep it outside both the cache and the lab.
"""
import os
from pathlib import Path
import shutil
import streaming

from prepare import digest, require

EC = 'arm64ec-windows'
FEX = ('xtajit64.dll', 'xtajit64-avx.dll')


def inputs():
    mode = os.environ.get('BCD_RTCS_TRACE', '0')
    require(mode in ('0', '1'), 'BCD_RTCS_TRACE must be 0 or 1')
    if mode == '0':
        return None
    folder = os.environ.get('BCD_RTCS_TRACE_DIR')
    require(folder and Path(folder).is_dir(), 'Supply BCD_RTCS_TRACE_DIR for the private diagnostic build')
    return Path(folder).resolve()


def check(path, marker):
    require(path.is_file() and not path.is_symlink(), 'Missing diagnostic ' + str(path))
    data = path.read_bytes()
    off = int.from_bytes(data[60:64], 'little')
    require(data[:2] == b'MZ' and data[off:off+6] == b'PE\0\0\x64\x86' and marker in data,
            'Unexpected diagnostic ' + str(path))


def validate_fex(trial, control=None):
    """Stop before mixing stale FEX binaries or different experiment modes."""
    stream, wow = streaming.binaries()
    wow_path = trial / 'aarch64-windows/xtajit.dll'
    require(not wow_path.is_symlink() and (streaming.WOW_MARKER in wow_path.read_bytes()) == bool(wow),
            'Unexpected Wine 12 WoW64 backend')
    if wow:
        require(digest(wow_path) == digest(wow), 'Wrong WoW64 build')
    if control:
        stable = control / 'aarch64-windows/xtajit.dll'
        require(not stable.is_symlink() and streaming.WOW_MARKER not in stable.read_bytes(),
                'Unexpected 11.4 WoW64 experiment')
    expected = digest(stream if stream else trial / EC / FEX[0])
    if stream and control:
        # In addition to the separate WoW64 backend, the original xtajit64 pair
        # in the 11.4 package must be bit-identical and uninstrumented.
        base = control / EC / FEX[0]
        data = base.read_bytes()
        require(digest(base) != expected and not any(m in data for m in
                (b'[readfile-rwx]', b'[rtcs-native]', b'[avx-high] mode=', streaming.AVX_STATE)), 'Unexpected default FEX experiment')
        for name in FEX:
            path = control / EC / name
            require(not path.is_symlink() and digest(path) == digest(base), 'Bad stable FEX pair: ' + name)
    avx = os.environ.get("BCD_FEX_AVXHIGH", "0")
    require(avx in ("0", "probe", "1"), "Invalid AVXHigh mode")
    for folder in [trial] + ([control] if control and not stream else []):
        for name in FEX:
            path = folder / EC / name
            require(not path.is_symlink() and digest(path) == expected, "FEX variant mismatch " + name)
    data = (trial / EC / FEX[0]).read_bytes()
    require((streaming.AVX_STATE in data) == bool(stream), 'Wine 12 AVX state mismatch')
    require((b'[readfile-rwx]' in data) == (streaming.MARKER in data), "Stale ReadFile variant")
    for option, marker in (("BCD_RTCS_TRACE", b"[rtcs-native]"),
                           ("BCD_FEX_READFILE_RWX", streaming.MARKER)):
        value = "1" if stream and option == "BCD_FEX_READFILE_RWX" else os.environ.get(option, "0")
        require(value in ("0", "1") and (marker in data) == (value == "1"), option + " mismatch")
    modes = [m for m in ("probe", "1") if ("[avx-high] mode=" + m + " case=").encode() in data]
    require(modes == ([] if avx == "0" else [avx]), "AVXHigh mismatch")


def stage(app, rc2):
    trace = inputs()
    require((b'[rtcs-native]' in (rc2 / EC / FEX[0]).read_bytes()) == bool(trace),
            'Repackage RC2 with the requested BCD_RTCS_TRACE mode')
    if not trace:
        validate_fex(rc2, app)
        return
    check(trace / 'ntdll-fresh.dll', b'[rtcs-observe] v=11 ')
    check(rc2 / EC / 'ntdll.dll', b'[rtcs-observe] v=12 ')
    check(trace / FEX[0], b'[rtcs-native]')
    for name in FEX:
        require(digest(trace / FEX[0]) == digest(rc2 / EC / name), 'Different FEX builds between engines')
    # Only the private stage is writable. Keep the frozen 11.4 ntdll.dll.
    for name in ('ntdll-fresh.dll', *FEX):
        dst = app / EC / name
        require(not dst.is_symlink() and dst.resolve().is_relative_to(app), 'Unsafe diagnostic destination')
        src = trace / name if name == 'ntdll-fresh.dll' else rc2 / EC / name
        shutil.copyfile(src, dst)
        require(digest(dst) == digest(src), 'Diagnostic copy mismatch')
    validate_fex(rc2, app)


def verify(source, app):
    if b'[rtcs-native]' in (source / EC / FEX[0]).read_bytes():
        for name in ('ntdll-fresh.dll', *FEX):
            require(digest(source / EC / name) == digest(app / EC / name), 'Different diagnostic ' + name)
