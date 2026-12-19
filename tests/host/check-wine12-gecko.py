#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the real RC2 Gecko link gate without Wine, an installer or any network access."""
from pathlib import Path
import os
import platform
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = ROOT / 'app/Madeira'
KEYS = ('sysx64/bcd-gecko', 'system32/mshtml.tlb', 'sysx64/mshtml.tlb', 'sysx64/mshtml.dll')
TARGETS = ('', 'mshtml.tlb', 'mshtml.tlb', 'mshtml.dll')
FILES = ('mshtml.dll', 'mshtml.tlb', 'control.exe', 'appwiz.cpl',
         'msi.dll', 'mspatcha.dll', 'sxs.dll', 'rstrtmgr.dll', 'odbccp32.dll')


def check(tmp):
    run = tmp / 'check'
    subprocess.run(['xcrun', 'clang', '-Wall', '-Wextra', '-Werror', '-fobjc-arc', '-framework', 'Foundation',
                    '-I', APP, HERE / 'wine12_gecko_links.m', '-o', run], check=True)
    win, cache = tmp / 'windows', tmp / 'WineGecko/cache'
    for d in ('system32', 'sysx64', 'syswow64'):
        (win / d).mkdir(parents=True)
    protected = ['system32/mshtml.dll', 'system32/msi.dll', 'sysx64/msi.dll', 'syswow64/mshtml.dll',
                 'syswow64/mshtml.tlb', 'syswow64/control.exe', 'syswow64/appwiz.cpl']
    for k in protected:
        (win / k).write_text(k)
    (cache / 'wine').mkdir(parents=True)
    msi = cache / 'wine/wine-gecko-2.47.4-x86_64.msi'
    bundles = [tmp / n / 'Madeira.app' for n in ('original', 'updated')]
    legacy = tmp / 'legacy/Madeira.app/Wine12'
    for bundle in [*bundles, legacy]:
        (bundle / 'gecko-x64').mkdir(parents=True)
        for name in FILES:
            (bundle / 'gecko-x64' / name).write_text(name)

    def invoke(expected, bundle=bundles[1], folder=cache, conflict=None):
        subprocess.run([run, win, bundle, folder, str(expected)], check=True, stdout=subprocess.PIPE)
        for k, target in zip(KEYS, TARGETS):
            f = win / k
            if expected == 3:
                assert f.is_symlink() and f.resolve(strict=True) == bundle / 'gecko-x64' / target
            elif k != conflict:
                assert not os.path.lexists(f), f
        assert all((win / k).read_text() == k for k in protected)
        assert not (win / 'system32/control.exe').exists() and not (win / 'sysx64/appwiz.cpl').exists()

    invoke(0)
    msi.write_bytes(b'short')
    invoke(0)
    with msi.open('wb') as f:
        f.truncate(53_898_752)
    invoke(3, legacy)
    legacy.parent.rename(tmp / 'legacy-gone.app')
    invoke(3, bundles[0])
    bundles[0].rename(tmp / 'gone.app')
    invoke(3)
    invoke(3)
    invoke(0, folder='')
    invoke(3)
    for kind, k in enumerate(KEYS):
        f = win / k
        if f.is_symlink():
            f.unlink()
        if kind == 0:
            f.mkdir()
            (f / 'data').write_text('existing')
        elif kind == 1:
            f.symlink_to(tmp / 'missing')
        else:
            f.write_text('user file')
        invoke(2, conflict=k)
        if kind == 0:
            assert (f / 'data').read_text() == 'existing'
            (f / 'data').unlink()
            f.rmdir()
        else:
            if kind == 1:
                assert os.readlink(f) == str(tmp / 'missing')
            else:
                assert f.read_text() == 'user file'
            f.unlink()
        invoke(3)
    msi.unlink()
    invoke(0)
    xul = win / 'system32/gecko/2.47.4/wine_gecko/xul.dll'
    xul.parent.mkdir(parents=True)
    xul.write_text('installed')
    invoke(3, folder='')
    (bundles[1] / 'gecko-x64/msi.dll').unlink()
    invoke(2)
    (bundles[1] / 'gecko-x64/msi.dll').write_text('restored')
    other = tmp / 'other'
    (win / 'sysx64').rename(other)
    (win / 'sysx64').symlink_to(other)
    invoke(2)
    assert {p.name for p in other.iterdir()} == {'msi.dll'}


if __name__ == '__main__':
    bridge = (APP / 'WineProcessBridge.m').read_text()
    assert 'NSString *windows = [prefix stringByAppendingPathComponent:@"drive_c/windows"];\n                BOOL ready = bcd_gecko64_available(' in bridge
    assert bridge.count('bcd_gecko64_link(') == 1
    gecko = (APP / 'BCDGecko.swift').read_text()
    assert 'version = "2.47.4"' in gecko and 'bytes: 53_898_752' in gecko
    if platform.system() == 'Darwin':
        with tempfile.TemporaryDirectory() as t:
            check(Path(t).resolve())
        print('PASS RC2 Gecko cache gate, mixed architectures, conflicting paths and bundle changes')
    else:
        print('PASS RC2 Gecko pins and routing. Link test requires Foundation on macOS.')
