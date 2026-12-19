#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Prepare a private RC2 source tree outside the checkout. Never update the Wine submodule."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RELEASE = 'wine-12.0-rc2'
ARCHIVE = RELEASE + '.tar.xz'
URL = 'https://dl.winehq.org/wine/source/12.0/' + ARCHIVE
SHA256 = '0e4c8123a2ba8566712be857b0167d746fcb2a9c41d350163edb07f6d515f278'
PIN = '3da92a435a5124a5825f40c17ff850044cf841c8'
HOST = ('ntdll-unix', 'win32u-unix', 'wineserver', 'madsync', 'crypto-unix', 'hidpad')


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def default_resources(root):
    """Measure 11.4 after shared preparation and before either engine-specific step."""
    paths = [root / 'prefix-template.tar.gz']
    for name in ('aarch64-windows', 'arm64ec-windows', 'i386-windows', 'nls',
                 'gl', 'vulkan', 'd3d12', 'compat', 'soundfont', 'fonts-ja', 'x86_64-vcruntime'):
        folder = root / name
        require(folder.is_dir() and not folder.is_symlink(), 'Missing default resources ' + name)
        paths.extend(p for p in folder.rglob('*') if not p.is_dir() or p.is_symlink())
    result = {}
    for path in paths:
        require(path.is_file() and not path.is_symlink(), 'Invalid default resource ' + str(path))
        # Xcode strips Mach-O resources. The converter is checked separately by UUID.
        if path.suffix == '.dylib' and path.parent.name in ('gl', 'd3d12'):
            continue
        result[str(path.relative_to(root))] = digest(path)
    return result


def verify_default_resources(expected, app):
    actual = default_resources(app)
    different = sorted(k for k in set(expected) | set(actual) if expected.get(k) != actual.get(k))
    require(not different, 'Wine 11.4 resource changes: ' + ', '.join(different[:8]))
    print('Unchanged default resources:', len(actual))


def patch(folder, name):
    # Outside any git checkout, to prevent silently skipping paths in a subdirectory.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_CEILING_DIRECTORIES'] = str(folder.parent)
    subprocess.run(['git', 'apply', '--whitespace=nowarn', HERE / name], cwd=folder,
                   check=True, env=env)


def prepare(lab, archive, deps):
    require(digest(archive) == SHA256, 'Expected the pinned WineHQ archive ' + URL)
    require(not lab.exists(), 'Choose an unused lab directory (no existing files will be changed)')
    require(ROOT not in lab.parents and deps not in lab.parents, 'Keep the lab outside the checkouts')
    sub = ROOT / 'wine'
    require(subprocess.check_output(['git', '-C', sub, 'rev-parse', 'HEAD']).decode().strip()
            == PIN, 'Wrong Wine iOS source pin')
    lab.mkdir(parents=True)
    src = lab / 'src'
    src.mkdir()
    # Extract only the authenticated release. No writes to dependencies.
    with tarfile.open(archive, 'r|xz') as source:
        for member in source:
            name = Path(member.name)
            require(name.parts[:1] == (RELEASE,) and '..' not in name.parts, str(name))
            require(member.isdir() or member.isfile() or member.issym(), 'Unexpected tar member')
            if member.issym():
                dest = (src / name.parent / member.linkname).resolve()
                require(src / RELEASE in dest.parents, str(dest))
            source.extract(member, src, **({'filter': 'data'} if hasattr(tarfile, 'data_filter') else {}))
    wine = src / RELEASE
    overlay = json.loads((HERE / 'overlay.json').read_text())
    for name, (base, _) in overlay.items():
        path = wine / name
        require(wine in path.resolve().parents, name)
        if base == 'ios':
            path.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(sub / name, path)
    patch(wine, 'wine.patch')
    for name, (_, stamp) in overlay.items():
        require(digest(wine / name) == stamp, 'Wine overlay mismatch at ' + name)
    patch(wine, 'audio-abi.patch')
    patch(wine, 'arm64ec-teb.patch')
    patch(wine, 'rtcs-guard.patch')
    patch(wine, 'context-ec.patch')
    patch(wine, 'wow64-cpu.patch')
    patch(wine, 'registry-output.patch')
    patch(wine, 'gecko.patch')
    subprocess.run([sys.executable, '-B', ROOT / 'tests/host/check-wine12-registry.py',
                    '--prepared', wine], check=True)
    from profiles import repair_mapi
    repair_mapi(wine)
    subprocess.run([sys.executable, '-B', HERE / 'gameinput.py', wine], check=True)
    subprocess.run([sys.executable, '-B', HERE / 'winrt-user.py', wine], check=True)
    subprocess.run([sys.executable, '-B', HERE / 'patch-vulkan.py', wine], check=True)
    subprocess.run([sys.executable, '-B', HERE / 'runtime.py', wine], check=True)
    subprocess.run([sys.executable, ROOT / 'tools/patch-fex-ios-rtcs-trace.py', '--wine', wine], check=True)
    host = lab / 'engine'
    (host / 'build').mkdir(parents=True)
    (host / 'wine').symlink_to(wine)
    (src / 'build').symlink_to(host / 'build')
    for group in HOST:
        files = subprocess.check_output(['git', '-C', ROOT, 'ls-files', '-z', 'build/' + group]).split(b'\0')
        for raw in filter(None, files):
            f = Path(os.fsdecode(raw))
            require(f.suffix not in ('.a', '.o', '.log'), str(f))
            (host / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, host / f)
    for folder in ['build', 'app/Madeira', 'app/Madeira/Winios']:
        (host / folder).mkdir(parents=True, exist_ok=True)
        for header in (ROOT / folder).glob('*.h'):
            shutil.copyfile(header, host / folder / header.name)
    patch(host, 'host.patch')
    patch(host, 'cage.patch')
    patch(host, 'wow64-media.patch')
    patch(host, 'context-host.patch')
    for name in ['toolchains/ffmpeg-ios', 'toolchains/gnutls-ios', 'research/freetype/include',
                 'build/freetype-ios/build/include', 'build/freetype-ios/build/libfreetype.a',
                 'toolchains/llvm-mingw-20260421-ucrt-macos-universal']:
        require((deps / name).exists(), 'Missing build dependency ' + name)
        (host / name).parent.mkdir(exist_ok=True, parents=True)
        (host / name).symlink_to(deps / name)
    (lab / 'source.sha256').write_text(SHA256 + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('lab', type=Path)
    p.add_argument('archive', type=Path, help=URL)
    p.add_argument('--dependencies', type=Path, default=ROOT)
    args = p.parse_args()
    prepare(args.lab.resolve(), args.archive.resolve(), args.dependencies.resolve())
