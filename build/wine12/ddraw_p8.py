#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Handle the otherwise unsupported P8 to X8R8G8B8 copy in the i386 DirectDraw CPU path."""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
from prepare import ROOT, digest, require

declaration = 'static HRESULT ddraw_surface_blt(struct ddraw_surface *dst_surface, const RECT *dst_rect,'
dispatch = '''    return wined3d_device_context_blt(ddraw->immediate_context,
            ddraw_surface_get_any_texture(dst_surface, DDRAW_SURFACE_RW), dst_surface->sub_resource_idx, dst_rect,
            ddraw_surface_get_any_texture(src_surface, DDRAW_SURFACE_READ), src_surface->sub_resource_idx, src_rect,
            wined3d_flags, fx, filter);'''
helper = r'''#ifdef __i386__
/* Modified by BCD on 2026-12-16. Wine's CPU blitter has no P8 -> X8R8G8B8
 * converter. Only DirectDraw knows the palette of this offscreen surface.
 * The caller holds the wined3d mutex for the palette snapshot and copy. */
static BOOL bcd_plain_blt_rect(const struct ddraw_surface *surface, const RECT *r)
{
    const struct ddraw_texture *texture;
    const DDSURFACEDESC2 *desc = &surface->surface_desc;

    if (!r || !surface->wined3d_texture
            || desc->ddsCaps.dwCaps != (DDSCAPS_SYSTEMMEMORY | DDSCAPS_OFFSCREENPLAIN)
            || r->left < 0 || r->top < 0 || r->right <= r->left || r->bottom <= r->top
            || r->right > desc->dwWidth || r->bottom > desc->dwHeight)
        return FALSE;
    /* Mip descriptors drop DDSD_LPSURFACE. The internal texture descriptor
     * tracks memory supplied at creation and by a later SetSurfaceDesc. */
    texture = wined3d_texture_get_parent(surface->wined3d_texture);
    return texture && !(texture->surface_desc.dwFlags & DDSD_LPSURFACE);
}

static HRESULT bcd_blt_p8_xrgb(struct ddraw_surface *dst, RECT dr,
        struct ddraw_surface *src, RECT sr)
{
    DDSURFACEDESC2 in = {sizeof(in)}, out = {sizeof(out)};
    PALETTEENTRY entries[256];
    unsigned int x, y, width = sr.right - sr.left, height = sr.bottom - sr.top;
    HRESULT hr, unlock_hr;

    if (FAILED(hr = wined3d_palette_get_entries(src->palette->wined3d_palette,
            0, 0, ARRAY_SIZE(entries), entries)))
        return hr;
    if (FAILED(hr = ddraw_surface7_Lock(&src->IDirectDrawSurface7_iface, &sr,
            &in, DDLOCK_WAIT | DDLOCK_READONLY, NULL)))
        return hr;
    if (SUCCEEDED(hr = ddraw_surface7_Lock(&dst->IDirectDrawSurface7_iface, &dr,
            &out, DDLOCK_WAIT | DDLOCK_WRITEONLY, NULL)))
    {
        if (!in.lpSurface || !out.lpSurface || in.lPitch <= 0 || out.lPitch <= 0
                || sr.right > in.lPitch || dr.right > out.lPitch / 4)
            hr = DDERR_INVALIDPARAMS;
        else
        {
            for (y = 0; y < height; ++y)
            {
                const BYTE *s = (const BYTE *)in.lpSurface + (SIZE_T)y * in.lPitch;
                BYTE *d = (BYTE *)out.lpSurface + (SIZE_T)y * out.lPitch;
                for (x = 0; x < width; ++x, d += 4)
                {
                    const PALETTEENTRY *e = &entries[s[x]];
                    d[0] = e->peBlue;
                    d[1] = e->peGreen;
                    d[2] = e->peRed;
                    d[3] = 0xff;
                }
            }
        }
        unlock_hr = ddraw_surface7_Unlock(&dst->IDirectDrawSurface7_iface, &dr);
        if (SUCCEEDED(hr))
            hr = unlock_hr;
    }
    unlock_hr = ddraw_surface7_Unlock(&src->IDirectDrawSurface7_iface, &sr);
    return FAILED(hr) ? hr : unlock_hr;
}
#endif

'''
branch = r'''#ifdef __i386__
    if ((ddraw->flags & DDRAW_NO3D) && flags == DDBLT_WAIT && !fx
            && src_surface && src_surface->ddraw == ddraw && !dst_surface->clipper
            && src_surface->surface_desc.ddpfPixelFormat.dwFlags == (DDPF_RGB | DDPF_PALETTEINDEXED8)
            && src_surface->surface_desc.ddpfPixelFormat.dwRGBBitCount == 8
            && dst_surface->surface_desc.ddpfPixelFormat.dwFlags == DDPF_RGB
            && wined3dformat_from_ddrawformat(&dst_surface->surface_desc.ddpfPixelFormat) == WINED3DFMT_B8G8R8X8_UNORM
            && src_surface->palette && src_surface->palette->wined3d_palette
            && (src_surface->palette->flags & DDPCAPS_8BIT)
            && !(src_surface->palette->flags & (DDPCAPS_8BITENTRIES | DDPCAPS_ALPHA))
            && bcd_plain_blt_rect(src_surface, src_rect) && bcd_plain_blt_rect(dst_surface, dst_rect)
            && src_rect->right - src_rect->left == dst_rect->right - dst_rect->left
            && src_rect->bottom - src_rect->top == dst_rect->bottom - dst_rect->top)
        return bcd_blt_p8_xrgb(dst_surface, *dst_rect, src_surface, *src_rect);
#endif

'''

update = '''    if (DDSD->dwFlags & DDSD_PIXELFORMAT)
        surface->surface_desc.ddpfPixelFormat = DDSD->ddpfPixelFormat;
'''
remember = '''#ifdef __i386__
    /* Modified by BCD on 2026-12-16. A successful SetSurfaceDesc always
     * installs caller memory. Mark only the private texture descriptor.
     * Do not retain the address or alter the public surface descriptor. */
    if (surface->surface_desc.ddsCaps.dwCaps == (DDSCAPS_SYSTEMMEMORY | DDSCAPS_OFFSCREENPLAIN))
    {
        struct ddraw_texture *texture = wined3d_texture_get_parent(surface->wined3d_texture);

        if (texture)
            texture->surface_desc.dwFlags |= DDSD_LPSURFACE;
    }
#endif
'''


def patch(root):
    target = root / 'dlls/ddraw/surface.c'
    source = target.read_text()
    changes = [(declaration, helper + declaration), (dispatch, branch + dispatch), (update, update + remember)]
    if all(source.count(new) == 1 for _, new in changes):
        return
    if 'bcd_blt_p8_xrgb' in source or remember in source or any(source.count(old) != 1 for old, _ in changes):
        raise SystemExit('Unexpected DirectDraw blit implementation at ' + str(target))
    for old, new in changes:
        source = source.replace(old, new)
    target.write_text(source)


DLL = 'i386-windows/ddraw.dll'
MINGW = 'toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin'
SOURCE = {
    '11': '3835e1729abd31ffa70be59ebf9fd76026b7f9299b4e856e4359efe8ec95a46e',
    '12': '3b6cbbf2258743533b998fe748221006513956c93fe028c3445df31f4bb19632',
}


def identity():
    flag = os.environ.get('BCD_LAB_DDRAW_P8', '0')
    require(flag in ('0', '1'), 'BCD_LAB_DDRAW_P8 must be 0 or 1')
    return digest(Path(__file__)) if flag == '1' else None


def recipe(rules, target):
    hit = re.search('^' + re.escape(target) + r':[^\n]*\n\t([^\n]+)$', rules, re.M)
    require(hit and hit[1].count('$@') == 1, 'Unexpected ddraw rule for ' + target)
    command = hit[1].replace('$@', target)
    for var in ('i386_CC', 'i386_CFLAGS', 'i386_LDFLAGS'):
        item = re.search('^' + var + r' = (.*)$', rules, re.M)
        require(item, 'Missing compiler variable ' + var)
        command = command.replace('$(' + var + ')', item[1])
    require('$' not in command, 'Unsupported ddraw recipe')
    return shlex.split(command)


def exports(path, readobj):
    text = subprocess.check_output([readobj, '--file-headers', '--coff-exports', path], text=True)
    names = re.findall(r'Ordinal: (\d+)\s+Name:[ \t]*([^\n]*)\s+RVA: (0x[0-9a-fA-F]+)', text)
    require('Machine: IMAGE_FILE_MACHINE_I386 ' in text and any(n == 'DirectDrawCreateEx' for _, n, _ in names),
            'Invalid i386 ddraw.dll ' + str(path))
    return [(o, n, bool(int(rva, 16))) for o, n, rva in names]


def build(version, wine, mingw, dest):
    """Link only in a private temporary tree. Reuse unmodified objects from this Wine version."""
    require(version == '12' or (version == '11' and identity()), 'Unexpected DirectDraw request')
    wine, mingw = wine.resolve(strict=True), mingw.resolve(strict=True)
    source = wine / 'dlls/ddraw/surface.c'
    require(digest(source) == SOURCE[version], 'Recheck this DirectDraw source revision before enabling P8')
    cache = wine / 'build-i386'
    tools = (wine / 'build-native' if version == '12' else cache) / 'tools'
    rules = (cache / 'Makefile').read_text().replace('\\\n', ' ')
    require(dest == dest.resolve() and dest.parts[-2:] == ('i386-windows', 'ddraw.dll')
            and not any(dest.is_relative_to(p) for p in (ROOT, wine, mingw)), 'Expected a private ddraw.dll output')
    stock = cache / 'dlls/ddraw/i386-windows/ddraw.dll'
    expected = exports(stock, mingw / 'llvm-readobj')
    with tempfile.TemporaryDirectory(prefix='bcd-ddraw-', dir=dest.parent) as tmp:
        work = Path(tmp)
        build_dir = work / 'build-i386'
        obj = 'dlls/ddraw/i386-windows/surface.o'
        dll = 'dlls/ddraw/i386-windows/ddraw.dll'
        (build_dir / obj).parent.mkdir(parents=True)
        local = work / 'dlls/ddraw'
        local.mkdir(parents=True)
        (local / 'surface.c').write_bytes(source.read_bytes())
        (local / 'ddraw_private.h').symlink_to(source.parent / 'ddraw_private.h')
        (work / 'include').symlink_to(wine / 'include')
        (build_dir / 'include').symlink_to(cache / 'include')
        patch(work)
        cc, ld = recipe(rules, obj), recipe(rules, dll)
        require(cc[0] == 'i686-w64-mingw32-gcc' and '../dlls/ddraw/surface.c' in cc and
                ld[0].endswith('/winegcc') and ld.count(obj) == 1, 'Unexpected i386 compiler or linker')
        # Work only on new output files. Old rules may name a different absolute lab path.
        for i, item in enumerate(ld):
            if item.endswith(('/winegcc', '/winebuild')):
                tool = Path(item).name
                ld[i] = str(tools / tool / tool)
            elif item == '.':
                ld[i] = str(cache)
            elif item not in (obj, dll) and item.startswith(('dlls/', 'libs/', '../dlls/')):
                ld[i] = str((cache / item).resolve(strict=True))
        if '--winebuild' not in ld:
            ld[1:1] = ['--winebuild', str(tools / 'winebuild/winebuild')]
        env = dict(os.environ, PATH=str(mingw) + os.pathsep + os.environ['PATH'], TMPDIR=tmp)
        for cmd in [cc + ['-fdebug-compilation-dir=.'], ld + ['-Wl,-timestamp:0']]:
            subprocess.run(cmd, cwd=build_dir, env=env, check=True)
        output = work / 'ddraw.dll'
        subprocess.run([sys.executable, '-B', ROOT / 'tools/wine-fresh-pe.py', 'finish',
                        build_dir / dll, output, mingw / 'llvm-strip', '--keep-symbols'],
                       cwd=build_dir, env=env, check=True)
        require(exports(output, mingw / 'llvm-readobj') == expected, 'DirectDraw exports changed')
        output.replace(dest)
    print('Verified P8 blit, Wine', version, digest(dest))
