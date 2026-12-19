#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise PE selection, OpenGL and Vulkan link changes on a private Mac host prefix.

Compile the real decision and symlink code with BCD_DUAL_WINE. Only paths
and environment variables are tested. The device capability result and
cache root are supplied by the harness. No GPU or Wine server is run.
"""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile

APP = Path(__file__).resolve().parents[2] / 'app/Madeira'
EC, ARM, X86 = 'arm64ec-windows', 'aarch64-windows', 'i386-windows'


DRIVERS = {'moltenvk': 'libMoltenVK.dylib', 'moltenvk-patched': 'libMoltenVK_patched.dylib',
           'kosmickrisp': 'libvulkan_kosmickrisp.dylib'}
GRAPHICS = (*DRIVERS.values(), 'libvulkan_kosmickrisp_real.dylib', 'libOSMesa.dylib', 'libbcd-dxbc-msl.dylib')


def require(condition, label):
    if not condition:
        raise SystemExit('FAIL ' + str(label))


def build(tmp):
    bridge = (APP / 'WineProcessBridge.m').read_text()

    def excerpt(begin, end):
        start = bridge.index(begin)
        return bridge[start:bridge.index(end, start)]

    source = r'''
#import <Foundation/Foundation.h>
#include "BCDGraphicsRoutes.h"
#include "BCDWine12Gecko.h"
#include "BCDHostStatus.h"
static bool bcd_gpu_samples_bc(void) { return getenv("TEST_BC") != NULL; }
#include <assert.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#define LOG(...) ((void)0)
#define madeira_link_wbem(...) ((void)0)
#define MADEIRA_IMAGE_FILE_MACHINE_I386 0x014c
#define MADEIRA_IMAGE_FILE_MACHINE_ARM64 0xaa64
/* INSERT_MODE_SELECTION */
static NSString *fixture;
static int madeira_cfg_get(const char *key, char *out, size_t n)
{
    if (!strcmp(key, "gl-backend")) strlcpy(out, getenv("TEST_GL"), n);
    else if (!strcmp(key, "vulkan")) strlcpy(out, getenv("TEST_DRIVER"), n);
    else return 0;
    return 1;
}
static const char *bcd_kosmickrisp_unusable(void) { return getenv("TEST_BLOCKED"); }
#define NSSearchPathForDirectoriesInDomains(...) (@[fixture])
static int g_kk_cache_dir_set, g_kk_cache_size_set;
'''
    launch = (APP / 'WineServerBridge.m').read_text()
    launch = launch[launch.index('unsigned char bcd_wine_engine12;'):launch.index('int bcd_wine_accepts_prefix(')]
    source = source.replace('/* INSERT_MODE_SELECTION */', launch)
    source += excerpt('static int madeira_env_is_locked(const char *name)', 'static int madeira_cfg_off_word')
    source += excerpt('static BOOL madeira_link_sapi_optin(', '/* The empty system directories wine.inf')
    source += excerpt('static uint16_t madeira_pe_machine(const char *unix_path)', '/* <system_dir>\\wbem:')
    source += excerpt('static int g_gl_love_hint_set;', 'static const char *bcd_kosmickrisp_unusable(').replace(
        'NSBundle.mainBundle.bundlePath', 'fixture')
    source += excerpt('static bool bcd_mip_clamp_auto_level2(', '/* The profile').replace(
        'NSBundle.mainBundle.bundlePath', 'fixture')
    source += r'''
static char *probe(const char *g_prefix_path, const char *program)
{
    const int stable = getenv("TEST_STABLE") != NULL;
    const int shared = getenv("TEST_SHARED") != NULL;
    bcd_wine_select_on_launch(stable ? 0 : (shared ? 2 : 1));
    assert(bcd_wine_is_experimental() == !stable && bcd_wine_is_shared() == (shared && !stable));
    assert(bcd_wine_is_lab() == !shared);
    if (!stable) {
    assert(madeira_env_is_locked("WINEPREFIX"));
    assert(madeira_env_is_locked("WINESERVERSOCKET"));
    assert(madeira_env_is_locked("BCD_TRIAL_PROGRAM"));
    assert(madeira_env_is_locked("WINEDLLPATH"));
    assert(!madeira_env_is_locked("BCD_TRIAL_PROGRAM2"));
    assert(madeira_env_is_locked("MADEIRA_WIN64_FRESH") == !shared);
    assert(madeira_env_is_locked("MADEIRA_USE_ARM64EC") == !shared);
    assert(madeira_env_is_locked("MADEIRA_SWAP_FILE"));
    }
    if (shared) unsetenv("MADEIRA_USE_ARM64EC");
    else setenv("MADEIRA_USE_ARM64EC","1",1);
    setenv("MADEIRA_ARGS","must be cleared",1);
    setenv("MADEIRA_DESKTOP","must be reset",1);
    setenv("MADEIRA_DOCK_SESSION","1",1);
    setenv("MADEIRA_EXE",shared ? program : "old.exe",1);
    setenv("BCD_TRIAL_PROGRAM",shared ? "wrong.exe" : program,1);
'''
    source += excerpt('const char *madeira_exe = getenv("MADEIRA_EXE");',
                      '/* WoW64: the i386 farm, syswow64').replace('[[NSBundle mainBundle] bundlePath]', 'fixture')
    source += '''
        if (has_i386_set) madeira_link_syswow64(fm,prefix,bundlePath);
        if (getenv("TEST_PROFILES")) {
            if (getenv("TEST_DESKTOP")) {
                setenv("MADEIRA_DESKTOP", "1", 1);
                unsetenv("MADEIRA_DOCK_SESSION");
            }
'''
    source += excerpt('/* madeira-bcd (2026-10-22): MADEIRA_MSIEXEC_SYSTEM32=1', '/* ml719: REPAIR THE SHELL FOLDERS.')
    source += '''
        } else {
            bcd_gl_session_setup(bundlePath);
            bcd_vulkan_session_setup(fm,prefix,bundlePath,use_arm64ec);
        }
    }
'''
    source += excerpt('char exe_path[512];', '// Optional MADEIRA_ARGS')
    source += r'''
    assert(!getenv("MADEIRA_USE_ARM64EC"));
    if (shared) {
        assert(!strcmp(getenv("MADEIRA_ARGS"), "must be cleared"));
        if (!getenv("TEST_DESKTOP")) assert(!strcmp(getenv("MADEIRA_DOCK_SESSION"), "1"));
    } else if (!strcmp(program, "explorer.exe")) {
        assert(getenv("MADEIRA_ARGS") && !strcmp(getenv("MADEIRA_ARGS"), "/desktop=shell,1280x720 C:\\windows\\system32\\services.exe"));
        assert(getenv("MADEIRA_DESKTOP") && !strcmp(getenv("MADEIRA_DESKTOP"), "1"));
        assert(!getenv("MADEIRA_DOCK_SESSION"));
    } else {
        assert(!getenv("MADEIRA_ARGS") && !getenv("MADEIRA_DESKTOP"));
    }
    const char *lib = getenv("MADEIRA_VULKAN_LIBRARY");
    const char *want = getenv("TEST_EXPECT");
    if (want) {
        assert(lib && [@(lib) isEqualToString:[fixture stringByAppendingPathComponent:@(want)]]);
    } else assert(!lib);
    const char *gl = getenv("TEST_GL");
    if (!strcmp(gl, "gles") || !strcmp(gl, "zink")) {
        assert(getenv("MADEIRA_GL_BACKEND") && !strcmp(gl, getenv("MADEIRA_GL_BACKEND")));
        assert(getenv("MADEIRA_GL_DIR") && [@(getenv("MADEIRA_GL_DIR")) isEqualToString:[fixture stringByAppendingPathComponent:@"gl"]]);
        if (!strcmp(gl, "gles")) assert(getenv("LOVE_GRAPHICS_USE_OPENGLES") != NULL);
    } else assert(!getenv("MADEIRA_GL_BACKEND") && !getenv("MADEIRA_GL_DIR"));
    if (getenv("TEST_OWNER_CACHE")) {
        assert(getenv("MESA_SHADER_CACHE_DIR") && !strcmp(getenv("MESA_SHADER_CACHE_DIR"), getenv("TEST_OWNER_CACHE")));
        assert(!strcmp(getenv("MESA_SHADER_CACHE_MAX_SIZE"), "71M"));
    } else if (want && strstr(want, "kosmickrisp") && !getenv("MADEIRA_GL_BACKEND")) {
        NSString *dir = stable ? @"KosmicKrisp" : @"KosmicKrisp-Wine12";
        assert(getenv("MESA_SHADER_CACHE_DIR") && [@(getenv("MESA_SHADER_CACHE_DIR")) isEqualToString:[fixture stringByAppendingPathComponent:dir]]);
        assert(!strcmp(getenv("MESA_SHADER_CACHE_MAX_SIZE"), "512M"));
    } else assert(!getenv("MESA_SHADER_CACHE_DIR") && !getenv("MESA_SHADER_CACHE_MAX_SIZE"));
'''
    source += excerpt('unsetenv("MADEIRA_GL_BACKEND"); unsetenv("MADEIRA_GL_DIR");', 'unsetenv("MADEIRA_NLS_EXTRA");')
    source += r'''
    assert(!getenv("MADEIRA_GL_BACKEND") && !getenv("MADEIRA_GL_DIR") && !getenv("MADEIRA_VULKAN_LIBRARY"));
    assert(!getenv("LOVE_GRAPHICS_USE_OPENGLES"));
    if (getenv("TEST_OWNER_CACHE")) {
        assert(getenv("MESA_SHADER_CACHE_DIR") && !strcmp(getenv("MESA_SHADER_CACHE_DIR"), getenv("TEST_OWNER_CACHE")));
        assert(!strcmp(getenv("MESA_SHADER_CACHE_MAX_SIZE"), "71M"));
    } else assert(!getenv("MESA_SHADER_CACHE_DIR") && !getenv("MESA_SHADER_CACHE_MAX_SIZE"));
    printf("%s|%d|%x|%s\n", bundle_subdir, is_i386_target, target_machine, exe_path);
    return strdup(exe_path);
}
int main(int argc, char **argv)
{
    @autoreleasepool {
        fixture = @(argv[1]);
        char *p = probe(argv[2], argv[3]);
        assert(p);
        free(p);
    }
    return 0;
}
'''
    cfile, exe = tmp / 'routes.m', tmp / 'routes'
    cfile.write_text(source)
    subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', 'clang', '-DBCD_DUAL_WINE=1', '-fobjc-arc', '-Werror',
                    '-Wno-incompatible-pointer-types', '-framework', 'Foundation', '-I', APP, cfile,
                    APP / 'BCDGraphicsRoutes.c', APP / 'BCDHostStatus.c', '-o', exe], check=True)
    return exe


def test(farm, drivers, tmp):
    view = (APP / 'ContentView.swift').read_text()
    block = view.split('enum BCDWineTrial {', 1)[1].split('static let samples = [', 1)[1].split(']', 1)[0]
    samples = re.findall(r'"([^"]+\.exe)"', block)
    require(len(samples) >= 8, 'Missing trial programs')
    first = {arch: next(p for p in samples if p.startswith(arch + '/')) for arch in (EC, ARM, X86)}
    stable = tmp.name == 'stable'
    if stable:
        samples = [EC + '/gl-test-x64.exe', ARM + '/explorer.exe', X86 + '/gl-test-x86.exe']
        first = {s.split('/')[0]: s for s in samples}
    exe = build(tmp)
    bundle = tmp / 'Fixture.app'
    (bundle / 'gl').mkdir(parents=True)
    for name in GRAPHICS:
        path = drivers / name
        require(path.is_file() and path.stat().st_size > 4096, 'Missing packaged driver ' + name)
        (bundle / 'gl' / name).symlink_to(path)
    if stable:
        for child in (ARM, EC, X86, 'vulkan'):
            (bundle / child).symlink_to(farm / child)
    else:
        (bundle / 'Wine12').symlink_to(farm)
    shared = tmp.name != 'lab'
    prefix = tmp / ('Documents/wine' if stable else
                    'Library/Application Support/BCD-Wine12-Library' if shared else 'Documents/BCD-Wine12/wine')
    games = prefix / 'drive_c/Games'
    games.mkdir(parents=True)
    windows = prefix / 'drive_c/windows'

    was_active = False

    def launch(sample, driver='off', full=False, gl='off', blocked=False, owner=False, profile=None):
        nonlocal was_active
        arch, name = sample.split('/')
        program = name
        if full:
            (games / name).symlink_to(farm / sample)
            program = 'C:\\Games\\' + name
        env = dict(PATH=os.environ['PATH'], HOME=str(tmp), TEST_DRIVER=driver, TEST_GL=gl, MADEIRA_ENV_LOCKED='')
        active = driver in DRIVERS and not blocked and (bundle / 'gl' / DRIVERS[driver]).is_file()
        if active:
            env['TEST_EXPECT'] = 'gl/' + DRIVERS[driver]
        if blocked:
            env['TEST_BLOCKED'] = 'Metal 4 unavailable'
        if owner:
            env.update(MESA_SHADER_CACHE_DIR=str(tmp), MESA_SHADER_CACHE_MAX_SIZE='71M', TEST_OWNER_CACHE=str(tmp))
        if stable:
            env['TEST_STABLE'] = '1'
        if shared:
            env['TEST_SHARED'] = '1'
        if profile is not None:
            env.update(TEST_PROFILES='1', **profile)
        r = subprocess.run([exe, bundle, prefix, program], capture_output=True, text=True, env=env)
        require(not r.returncode, r.stderr[-1600:])
        host, guest, machine, path = r.stdout.strip().split('|')
        require(host == (EC if arch == EC else ARM), (program, host))
        require(int(guest) == int(arch == X86), (program, guest))
        if full:
            require(int(machine, 16) == {ARM: 0xaa64, EC: 0x8664, X86: 0x14c}[arch], (program, machine))
        expected = program if full else ('C:\\windows\\syswow64\\' if arch == X86 else 'C:\\windows\\system32\\') + name
        require(path == expected, (path, expected))
        if profile is not None:
            return r.stderr
        require((prefix / 'drive_c' / path[3:].replace('\\', '/')).samefile(farm / sample), sample)
        for directory, target in [('system32', host), ('syswow64', X86), ('sysx64', EC), ('sysaa64', ARM)]:
            for dll in ['ntdll.dll', 'kernel32.dll', 'kernelbase.dll', 'win32u.dll', 'apisetschema.dll']:
                require((windows / directory / dll).samefile(farm / target / dll), (program, directory, dll))
        if host == EC:
            require((windows / 'system32/xtajit64.dll').samefile(farm / EC / 'xtajit64.dll'), program)
        if arch == X86:
            for dll in ['xtajit.dll', 'wow64.dll', 'wow64win.dll']:
                require((windows / 'system32' / dll).samefile(farm / ARM / dll), (program, dll))
        for directory, target in [('system32', EC), ('sysx64', EC), ('syswow64', X86)]:
            for dll in ['winevulkan.dll', 'vulkan-1.dll']:
                link = windows / directory / dll
                if active:
                    want = farm / 'vulkan' / target / dll
                elif stable and was_active and host == ARM and directory == 'system32' and dll == 'vulkan-1.dll':
                    # 11.4's cross-link pass keeps the previous valid Vulkan
                    # link, then its session cleanup removes it. The disabled
                    # loader is in sysx64 alone for this launch. Lock that
                    # baseline, and require *both* copies unconditionally in 12.
                    require(not os.path.lexists(link), 'Stale 11.4 Vulkan link ' + str(link))
                    continue
                elif directory != 'syswow64' and dll == 'vulkan-1.dll':
                    want = farm / EC / dll
                else:
                    require(not os.path.lexists(link), 'Stale Vulkan link ' + str(link))
                    continue
                require(link.is_symlink() and link.is_file() and link.samefile(want),
                        f'{program} driver={driver} expected {link} -> {want}')
        was_active = active
        print('ok', tmp.name, path, host, driver if active else 'off', gl)

    for sample in samples:
        launch(sample)
    desktop = ARM + '/explorer.exe'
    require(desktop in samples, 'Missing desktop')
    for sample in set(first.values()) | {desktop}:
        launch(sample, full=True)
    # Keep a single install and prefix. A still-resolvable previous Vulkan
    # symlink used to win over the default stub in the cross-architecture pass.
    for arch, driver in [(EC, 'moltenvk'), (X86, 'moltenvk'), (X86, 'off'),
                         (X86, 'moltenvk'), (ARM, 'off'), (EC, 'moltenvk'),
                         (ARM, 'moltenvk'), (EC, 'off'), (EC, 'moltenvk-patched')]:
        launch(first[arch], driver)
    for arch in (EC, ARM, X86):
        for driver in ('off', *DRIVERS):
            for backend in ('off', 'zink', 'gles'):
                launch(first[arch], driver, gl=backend)
        launch(first[arch], 'kosmickrisp', blocked=True)
        launch(first[arch], 'kosmickrisp', owner=True)
        launch(first[arch], 'invalid', gl='invalid')
    for driver, name in DRIVERS.items():
        path = bundle / 'gl' / name
        path.unlink()  # fixture symlink only
        launch(first[EC], driver)
        path.symlink_to(drivers / name)
    if shared:
        def selected(target, dll, origin, chosen):
            link = windows / target / dll
            actual = os.readlink(link) if link.is_symlink() else ''
            require(link.exists() and link.samefile(farm / origin / chosen),
                    (tmp.name, target, dll, 'expected', chosen, 'found', actual))
            require(('/Wine12/' in actual) == (not stable), (target, chosen, actual))

        def ec_link(dll, chosen):
            for place in ('sysx64', 'system32'):
                selected(place, dll + '.dll', EC, chosen + '.dll')

        # Use the complete production selection block. Repeat in the same
        # prefix to catch stale links across games and architecture changes.
        guest = EC + '/gl-test-x64.exe'
        launch(guest, profile=dict(MADEIRA_NTDLL_SYNC='1', MADEIRA_UCRT_X64_MATH='1',
                                   MADEIRA_FIBER_TRACE='1', MADEIRA_FEX_AVX='1',
                                   MADEIRA_D3D9_X64='dxmt', MADEIRA_DXMT_FRESH='1'))
        for dll, chosen in [('ntdll', 'ntdll-sync'), ('kernel32', 'kernel32-usd'),
                            ('kernelbase', 'kernelbase-fibertrace'), ('ucrtbase', 'ucrtbase-x64math'),
                            ('xtajit64', 'xtajit64-avx'), ('d3d9', 'd3d9-dxmt'),
                            ('dxgi', 'dxgi-src'), ('d3d11', 'd3d11-src'),
                            ('d3d10core', 'd3d10core-src'), ('winemetal', 'winemetal-src')]:
            ec_link(dll, chosen)
        for key, variant in [({}, 'ntdll-fresh'), ({'MADEIRA_NTDLL_SYNC': 'native'}, 'ntdll-fresh-sync'),
                             ({'MADEIRA_NTDLL_SYNC': '1', 'MADEIRA_NTDLL_XSEC': '1'}, 'ntdll-fresh-xsec')]:
            launch(guest, profile=dict(MADEIRA_WIN64_FRESH='1', **key))
            ec_link('ntdll', variant)
            ec_link('kernel32', 'kernel32-fresh')
            ec_link('xtajit64', 'xtajit64')
            selected('sysaa64', 'ntdll.dll', ARM, 'ntdll-fresh.dll')
        launch(guest, profile=dict(MADEIRA_USD_DIRECT='0', MADEIRA_NTDLL_XSEC='1', MADEIRA_AUDIO_SPATIAL_LIFETIME='1'))
        ec_link('kernel32', 'kernel32')
        ec_link('ntdll', 'ntdll-xsec')
        # The optional lifetime variant belongs to RC2. The frozen set
        # keeps its own original even if that experimental key is present.
        sound = 'mmdevapi' if stable else 'mmdevapi-spatial'
        ec_link('mmdevapi', sound)
        for place, arch in [('sysaa64', ARM), ('syswow64', X86)]:
            selected(place, 'mmdevapi.dll', arch, sound + '.dll')
        # The SAPI opt-in lives one level deeper in the new runtime.
        # An OTA changes the parent folder without changing the prefix.
        sapi = windows / 'system32/Speech/Common/sapi.dll'
        sapi.parent.mkdir(exist_ok=True, parents=True)
        nested = 'Wine12/' if not stable else ''
        sapi.symlink_to(tmp / ('Old.app/' + nested + EC + '/sapi-optin.dll'))
        options = 'bluetoothapis glu32 evr dxva2 combase dcomp kernelbase setupapi sechost icuin sfc dxcompiler'
        text = launch(guest, gl='zink', profile=dict(MADEIRA_OPTIN_DLLS=','.join(options.split()) + ',sapi'))
        require('which this build does not ship' not in text, text[-1100:])
        selected('system32', 'Speech/Common/sapi.dll', EC, 'sapi-optin.dll')
        for dll in options.split() + ['opengl32', 'icuuc', 'sfc_os']:
            ec_link(dll, dll + '-optin')
        launch(guest, profile={})
        require(not sapi.is_symlink(), 'SAPI selection leaked into another game')
        for dll in options.split() + ['opengl32', 'icuuc', 'sfc_os', 'ntdll', 'mmdevapi', 'ucrtbase', 'dxgi', 'd3d11', 'd3d9']:
            if dll in ('sfc', 'sfc_os', 'icuin', 'icuuc', 'dxcompiler'):
                # ICU, SFC and DXC are only installed on request.
                for place in ('sysx64', 'system32'):
                    inactive = windows / place / (dll + '.dll')
                    require(not inactive.is_symlink() and not inactive.exists(), 'Unexpected default ' + str(inactive))
            elif stable and not (farm / EC / (dll + '.dll')).is_file():
                # In 11.4 some modules exist solely under their opt-in name.
                # The link must not survive deselection in either directory.
                for d in ('sysx64', 'system32'):
                    path = windows / d / (dll + '.dll')
                    require(not path.is_symlink() or not os.readlink(path).endswith('-optin.dll'),
                            'Stale opt-in link ' + str(path))
            else:
                ec_link(dll, dll)
        sapi.write_bytes(b'local fixture')
        launch(guest, profile=dict(MADEIRA_OPTIN_DLLS='sapi'))
        require(not sapi.is_symlink() and sapi.read_bytes() == b'local fixture', 'User SAPI overwritten')
        launch(desktop, profile=dict(TEST_DESKTOP='1', MADEIRA_DESKTOP_MOVABLE_ICONS='1', MADEIRA_SHELL32_NAVPANE='1'))
        for place in ('sysaa64', 'system32'):
            selected(place, 'explorer.exe', ARM, 'explorer-fresh.exe')
            selected(place, 'shell32.dll', ARM, 'shell32-navpane.dll')
        launch(first[X86], profile=dict(MADEIRA_D3D8='d3d9', MADEIRA_DDRAW='cnc'))
        selected('syswow64', 'd3d8.dll', X86, 'd3d8to9.dll')
        selected('syswow64', 'ddraw.dll', X86, 'cnc-ddraw.dll')
        launch(first[X86], profile={})
        for dll in ('d3d8.dll', 'ddraw.dll'):
            selected('syswow64', dll, X86, dll)
        print('PASS PE profile selection, stock restoration, desktop, audio and speech', tmp.name)
    # Exercise the same cache gate in all three modes. No network or MSI execution.
    if not stable:
        # IDispatch resolves this Automation type library through system32
        # even with no Gecko cache. Test primary, cross-link and native farm.
        native = farm / ARM / 'stdole2.tlb'
        targets = [windows / name / 'stdole2.tlb' for name in ('system32', 'sysaa64')]
        for image in (first[EC], desktop, first[X86]):
            for dest in targets:
                require(dest.is_symlink() and dest.samefile(native), 'Missing 64-bit stdole2')
                dest.unlink()
                dest.symlink_to(tmp / 'old.app/Wine12/aarch64-windows/stdole2.tlb')
            launch(image)
            for dest in targets:
                require(dest.samefile(native), 'Stale 64-bit stdole2')
                dest.unlink()
                dest.write_bytes(b'local type library')
            launch(image)
            for dest in targets:
                require(not dest.is_symlink() and dest.read_bytes() == b'local type library', 'Replaced local stdole2')
                dest.unlink()
                dest.symlink_to(tmp / 'vendor/stdole2.tlb')
            launch(image)
            for dest in targets:
                require(os.readlink(dest) == str(tmp / 'vendor/stdole2.tlb'), 'Replaced foreign stdole2 link')
                dest.unlink()
            launch(image)
            require((windows / 'syswow64/stdole2.tlb').samefile(farm / X86 / 'stdole2.tlb'), 'WoW64 stdole2')
        print('PASS native OLE Automation and protected local files', tmp.name)

    gecko_cache = tmp / 'WineGecko/cache'
    (gecko_cache / 'wine').mkdir(parents=True)
    with (gecko_cache / 'wine/wine-gecko-2.47.4-x86_64.msi').open('wb') as f:
        f.truncate(53_898_752)
    for image in (first[EC], desktop, first[X86]):
        launch(image, profile=dict(XDG_CACHE_HOME=str(gecko_cache)))
        for key in ('sysx64/bcd-gecko', 'sysx64/mshtml.dll', 'sysx64/mshtml.tlb', 'system32/mshtml.tlb'):
            dest = windows / key
            if tmp.name == 'shared':
                source = farm / 'gecko-x64'
                if dest.name != 'bcd-gecko':
                    source /= dest.name
                require(dest.is_symlink() and dest.samefile(source), (tmp.name, image, key))
            else:
                require(not os.path.lexists(dest), (tmp.name, image, key))
        require((windows / 'syswow64/control.exe').samefile(farm / X86 / 'control.exe'), 'WoW64 Control Panel')
        require(not (windows / 'system32/control.exe').exists(), 'Private helper replaced Control Panel')
        require(not (windows / 'sysx64/msi.dll').exists(), 'Private MSI escaped into sysx64')
    launch(desktop)
    require(not os.path.lexists(windows / 'sysx64/mshtml.dll'), 'Stale EC HTML provider')
    print('PASS private Gecko setup, default MSI and WoW64 Control Panel', tmp.name)
    print('PASS Wine PE paths, GL and Vulkan selection', tmp.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--engine', type=Path)
    group.add_argument('--app', type=Path)
    parser.add_argument('--backends', type=Path, default=APP)
    args = parser.parse_args()
    app = (args.app or args.backends).resolve()
    trial = app / 'Wine12' if args.app else args.engine.resolve() / 'app/Madeira'
    with tempfile.TemporaryDirectory() as work:
        for mode in ('lab', 'shared', 'stable'):
            tmp = Path(work) / mode
            tmp.mkdir()
            test(app if mode == 'stable' else trial, app / 'gl', tmp)
