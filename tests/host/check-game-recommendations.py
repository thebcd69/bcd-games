#!/usr/bin/env python3
# Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
"""BCD's built-in recommended settings per game (owner's decision 2026-10-09).

Source checks (every host): the lists in recommended/recommendations.json (the
app's built-in copy since 2026-10-18, read by GameRecommendationsList.swift)
match the working lists they were taken from (Red Dead Redemption 2's line for
line), every key that is not env.NAME is one Madeira reads (the generated
settings catalog), no list carries DLL overrides for Rockstar's Social Club,
nothing a list or GameProfile writes into a game's config says "Madeira" (owner,
2026-10-18: a list starts "# BCD's recommended settings for ..."), and the app
applies them where the owner asked: a game's first sight (library start-up,
saving an entry, Game details, a start, the madeira-bcd home screen) and Reset
to Recommended at the bottom of both settings pages.

The Swift fixture (macOS CI) compiles the real GameRecommendations*.swift (the
lists read from the JSON) and GameRecommendationsApply.swift against small
stand-ins for the app types and checks how games are recognised (Steam games by
App ID or by their folder under steamapps\\common, every other game by its
program's name, GTA V Enhanced inside or outside a Steam library), the
first-sight, update and reset rules, and that a newer list (a download) reaches
untouched configs and never a changed one. Linux hosts without Swift run the
source checks; --require-swift turns a missing compiler into a failure.
"""
from pathlib import Path
import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--require-swift', action='store_true')
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
app = root / 'app/Madeira'
lists_src = (app / 'GameRecommendations.swift').read_text()
apply_src = (app / 'GameRecommendationsApply.swift').read_text()
library = (app / 'Library.swift').read_text()
files = (app / 'GameFiles.swift').read_text()
content = (app / 'ContentView.swift').read_text()
profiles = (app / 'GameProfiles.swift').read_text()
catalog = (app / 'ConfigCatalog.generated.swift').read_text()
project = (root / 'app/Madeira.xcodeproj/project.pbxproj').read_text()


def block(source, start, end):
    i = source.index(start)
    return source[i:source.index(end, i) + len(end)]


# The lists, as the app reads them (GameRecommendationsList.swift): recommended/recommendations.json,
# its rules in order (the first rule that matches a game wins).
recs_path = root / 'recommended/recommendations.json'
recs = json.loads(recs_path.read_text())


def text(line):
    """A config line as the file writes it: a string, or an object for some builds only."""
    return line if isinstance(line, str) else line['line']


def builds(line):
    """The builds a config line is for: (first, last); a plain string is for every build."""
    if isinstance(line, str):
        return (0, 10 ** 9)
    return (line.get('minBuild', 0), line.get('maxBuild', 10 ** 9))


def swift_switches(rule):
    """The switches in the words of the Swift literals they replaced (2026-10-18), in
    GameRecommendation's argument order, so the expectations below stay word for word."""
    words = []
    for key in ('avx', 'nvidia', 'wineVCRT', 'fastSync', 'semaphoreFastPath', 'fpsMode', 'resolution', 'display'):
        if key not in rule.get('switches', {}):
            continue
        value = rule['switches'][key]
        if isinstance(value, bool):
            value = 'true' if value else 'false'
        elif isinstance(value, int):
            value = str(value)
        elif key == 'resolution' and value == 'screen@720':
            value = 'GameRecommendation.screen720'
        else:
            value = json.dumps(value)
        words.append(f'{key}: {value}')
    return ', '.join(words)


presets = {}
for r in recs['rules']:
    assert set(r) <= {'id', 'title', 'version', 'minBuild', 'match', 'config', 'smallRAMConfig', 'switches', 'notes'}, r['id']
    assert set(r.get('switches', {})) <= {'avx', 'nvidia', 'wineVCRT', 'fastSync', 'semaphoreFastPath', 'fpsMode', 'resolution',
                                          'display'}, r['id']
    presets[r['id']] = dict(title=r['title'], version=r['version'], lines=[text(line) for line in r['config']],
                            small=[text(line) for line in r.get('smallRAMConfig', [])], switches=swift_switches(r),
                            line_builds=[builds(line) for line in r['config']],
                            small_builds=[builds(line) for line in r.get('smallRAMConfig', [])],
                            match=r.get('match'))
# Turing Complete (build 726): pin the new profile before comparing older snapshots.
_turing = next(r for r in recs['rules'] if r['id'] == 'turing-complete')
assert _turing['version'] == 1 and _turing['minBuild'] == 726 and _turing['match'] == {'steamAppIDs': [1444480]}
assert _turing['config'] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.FEX_SMCCHECKS = full', 'env.MADEIRA_FEX_EXEC_RECHECK = 1',
                             'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'gl-backend = zink']
assert [r['id'] for r in recs['rules'] if 'MADEIRA_FEX_EXEC_RECHECK' in json.dumps(r['config'])] == ['turing-complete']
presets.pop('turing-complete')
# Build 1009 (QE1ZAJ device proof + Rockstar archive check): all 10 Rockstar Launcher rows get pool-fg (652) + arena-reap (668).
ROUND1009_ROCKSTAR = {
    'rdr2-steam': 17,
    'rdr2-other': 9,
    'gta5e-steam': 9,
    'gta5e-other': 9,
    'gta5l-steam': 7,
    'gta5l-other': 6,
    'gta4-steam': 11,
    'gtasa-de-steam': 3,
    'rdr1-steam': 4,
    'max-payne-3': 4,
}
_r1009_lines = [
    ('env.MADEIRA_POOL_CODE_FOREGROUND = 1', 652, 1000000000),
    ('env.MADEIRA_FEX_ARENA_REAP = 1', 668, 1000000000),
]
for _id, _ver in ROUND1009_ROCKSTAR.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _r1009_lines:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if (text(c), *builds(c)) == (_line, _lo, _hi)]
        assert len(_ri) == 1, (_id, _line)
        del _r['config'][_ri[0]]
    _r['notes'].pop()
    _p['version'] = _r['version'] = _ver - 1
_pent = presets['pentiment']
_pentr = next(r for r in recs['rules'] if r['id'] == 'pentiment')
assert _pent['version'] == 2 and _pentr['version'] == 2 and _pent['line_builds'][-1] == (725, 1000000000), _pent
_pent['line_builds'][-1] = (724, 1000000000)
_pentr['config'][-1] = {'line': 'env.MADEIRA_OPTIN_DLLS = sapi', 'minBuild': 724}
_pentr['notes'].pop()
_pent['version'] = _pentr['version'] = 1
NEW1006 = {
    'kingdom-come-deliverance-epic': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.BCD_EPIC_HOST_START = 1'],
                                      [(0, 1000000000), (598, 1000000000)],
                                      {'programs': [{'name': 'kingdomcome.exe', 'steam': False, 'beside': 'EOSSDK-Win64-Shipping.dll'}]},
                                      ['swap-mb = 3072', 'swap-mode = 2', 'swap-min-mb = 1'],
                                      [(600, 1000000000), (600, 1000000000), (600, 1000000000)]),
    'silent-hill-f': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'd3d12-heap-va-align = 1'],
                      [(0, 1000000000), (576, 1000000000), (626, 1000000000)],
                      {'steamAppIDs': [2947440], 'steamFolders': ['silent hill f'], 'programs': [{'name': 'shf.exe'}, {'name': 'shf-win64-shipping.exe'}]}, [], []),
    'battlefield-3': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_BUFFER_RTV_EMPTY = 1', 'env.MADEIRA_PAUSE_IN_BACKGROUND = 1'],
                      [(0, 1000000000), (620, 1000000000), (623, 1000000000)],
                      {'steamFolders': ['battlefield 3'], 'programs': [{'name': 'bf3.exe'}]}, [], []),
    'beholder': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'],
                 [(0, 1000000000), (563, 1000000000)],
                 {'steamAppIDs': [475550], 'steamFolders': ['beholder'], 'programs': [{'name': 'beholder.exe'}]}, [], []),
    'operation-lovecraft-fallen-doll-demo': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = dxva2', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'],
                                             [(0, 1000000000), (575, 1000000000), (576, 1000000000)],
                                             {'steamAppIDs': [1811180], 'steamFolders': ['operation lovecraft fallen doll demo'],
                                              'programs': [{'name': 'fallendoll.exe'}, {'name': 'paralogue-win64-shipping.exe'}]},
                                             ['swap-mb = 4096', 'swap-mode = 2', 'swap-min-mb = 1'],
                                             [(708, 1000000000), (708, 1000000000), (708, 1000000000)]),
    'queens-domain-demo': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = msvproc', 'env.MADEIRA_WG_VPROC = 1'],
                           [(0, 1000000000), (626, 1000000000), (626, 1000000000), (626, 1000000000)],
                           {'steamAppIDs': [4081520], 'steamFolders': ['queens domain demo'], 'programs': [{'name': 'queensdomain-win64-shipping.exe'}]}, [], []),
    'sunset-overdrive': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'],
                         [(0, 1000000000), (576, 1000000000)],
                         {'steamAppIDs': [847370], 'steamFolders': ['sunset overdrive'], 'programs': [{'name': 'sunset.exe'}]},
                         ['swap-mb = 3072', 'swap-mode = 2', 'swap-min-mb = 1'],
                         [(708, 1000000000), (708, 1000000000), (708, 1000000000)]),
    'warriors-abyss': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9_X64 = dxmt'],
                       [(0, 1000000000), (595, 1000000000)],
                       {'steamFolders': ['warriors abyss'], 'programs': [{'name': 'warriorsabyss.exe'}]}, [], []),
    'guns-of-eschaton-demo': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1'],
                              [(0, 1000000000), (576, 1000000000), (598, 1000000000)],
                              {'programs': [{'name': 'gunsofeschaton-win64-shipping.exe'}]}, [], []),
    'resident-evil-7-teaser': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod', 'env.MADEIRA_DXMT_FRESH = 1'],
                               [(0, 1000000000), (580, 1000000000), (580, 1000000000), (717, 1000000000)],
                               {'steamAppIDs': [530620], 'steamFolders': ['resident evil 7 biohazard teaser beginning hour'], 'programs': [{'name': 're7trial.exe'}]},
                               ['dxmt = d3d11.mipClampBC=1', 'env.MADEIRA_MIP_CLAMP_AUTO = 1', 'swap-mode = 2', 'swap-mb = 3072'],
                               [(625, 1000000000), (625, 1000000000), (708, 1000000000), (708, 1000000000)]),
    'blood-omen-legacy-of-kain': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'],
                                  [(0, 1000000000), (563, 1000000000)],
                                  {'steamFolders': ['blood omen'], 'programs': [{'name': 'kain.exe'}]}, [], []),
    'danganronpa-v3-killing-harmony': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = msvproc', 'env.MADEIRA_WG_VPROC = 1'],
                                       [(0, 1000000000), (626, 1000000000), (626, 1000000000), (626, 1000000000)],
                                       {'steamAppIDs': [567640], 'steamFolders': ['danganronpa v3'], 'programs': [{'name': 'dangan3win.exe'}]}, [], []),
    'hitman-absolution': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_POOL_CLAMP_SECTIONS = 1'],
                          [(0, 1000000000), (1006, 1000000000)],
                          {'steamAppIDs': [203140], 'steamFolders': ['hitman absolution'], 'programs': [{'name': 'hma.exe'}]}, [], []),
    'sheepy-a-short-adventure': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1'],
                                 [(0, 1000000000), (576, 1000000000), (598, 1000000000)],
                                 {'steamAppIDs': [1568400], 'steamFolders': ['sheepy a short adventure'], 'programs': [{'name': 'sheepyashortadventure.exe'}]}, [], []),
    'persona-5-strikers': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9_X64 = dxmt', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'],
                           [(0, 1000000000), (595, 1000000000), (576, 1000000000)],
                           {'steamAppIDs': [1382330], 'steamFolders': ['p5s']}, [], []),
    'kunitsu-gami': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 240', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.FEX_MULTIBLOCK = 0', 'env.MADEIRA_SPAWN_BLOCK = CrashReport'],
                     [(0, 1000000000), (575, 1000000000), (576, 1000000000), (630, 1000000000), (598, 1000000000)],
                     {'steamFolders': ['kunitsu-gami'], 'programs': [{'name': 'kunitsugami.exe'}]}, [], []),
    # Batch 1013 (Issues #100, #101, #102 by TLin-Y):
    'hades': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.SDL_JOYSTICK_RAWINPUT = 0'],
              [(0, 1000000000), (1013, 1000000000)],
              {'steamAppIDs': [1145360], 'steamFolders': ['hades'], 'programs': [{'name': 'hades.exe'}]}, [], []),
    'ninja-gaiden-sigma-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9_X64 = dxmt', 'env.MADEIRA_OPTIN_DLLS = dxva2'],
                             [(0, 1000000000), (595, 1000000000), (575, 1000000000)],
                             {'steamAppIDs': [1580790], 'programs': [{'name': 'ninja gaiden sigma2.exe'}]}, [], []),
    'warriors-orochi-3-ultimate': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9_X64 = dxmt', 'env.MADEIRA_OPTIN_DLLS = dxva2', 'env.MADEIRA_D3D11_LOCAL_SHARE = 1'],
                                   [(0, 1000000000), (595, 1000000000), (575, 1000000000), (1013, 1000000000)],
                                   {'steamAppIDs': [1879330]}, [], []),
}
for _id, (_ver, _lines, _builds, _match, _small, _sbuilds) in NEW1006.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and _p['small'] == _small, (_id, _p)
    assert _p.get('small_builds', []) == _sbuilds or not _small, (_id, _p)
    assert _p['match'] == _match and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]

# Round 1006 updates to existing rules: (version now, removed config lines, restore config lines, expected smallRAMConfig, old match, note count added)
ROUND1006 = {
    'sleeping-dogs-definitive-edition': (3, [('env.MADEIRA_PAD_EARLY_SLOT = 1', 630, 1000000000)], [],
                                         [('dxmt = d3d11.mipClampBC=1', 625, 1000000000), ('env.MADEIRA_CAGE_RELEASE = 1', 600, 1000000000)], None, 1),
    'the-witcher-2': (2, [('env.MADEIRA_D3D9 = emulated', 598, 1000000000)], [], None, None, 1),
    'unreal-tournament-goty': (2, [('env.MADEIRA_FEX_MOFFS_RIP = 1', 630, 1000000000)], [], None, None, 1),
    'watch-dogs': (2, [('env.MADEIRA_X64_HOOK_ZONE = 1', 652, 1000000000), ('env.MADEIRA_SELF_WRITE = 1', 652, 1000000000)], [], None, None, 1),
    'far-cry-4-folder': (2, [('env.MADEIRA_X64_HOOK_ZONE = 1', 652, 1000000000), ('env.MADEIRA_SELF_WRITE = 1', 652, 1000000000), ('env.MADEIRA_CAGE_RELEASE = 2', 652, 1000000000)], [], None, None, 1),
    'far-cry-3-folder': (3, [('env.MADEIRA_AUDIO_LEAD_MS = 0', 652, 1000000000)], [], None, None, 1),
    'dead-as-disco': (2, [('env.MADEIRA_OPTIN_DLLS = tbs', 580, 651), ('env.MADEIRA_OPTIN_DLLS = tbs,mfplay', 652, 1000000000), ('env.MADEIRA_X64_IMAGE_NOCOPY = 1', 576, 1000000000)],
                      [('env.MADEIRA_OPTIN_DLLS = tbs', 580, 1000000000, 3)], None, None, 1),
    'dead-island-definitive': (2, [], [], [('dxmt = d3d11.mipClampBC=1', 625, 1000000000)], None, 1),
    'hollow-knight': (2, [('pool-split = 1', 598, 1000000000)], [],
                      [('swap-mb = 4096', 708, 1000000000), ('swap-mode = 2', 708, 1000000000)], None, 1),
    'garrys-mod': (3, [('env.MADEIRA_OPTIN_DLLS = dxva2', 598, 1000000000)], [], None, None, 1),
    'dmc-devil-may-cry': (2, [('env.MADEIRA_X86_FAULT_DUMP = 1', 598, 1000000000)], [], None, None, 1),
    'smite-2': (2, [('env.MADEIRA_OPTIN_DLLS = sensapi', 591, 1000000000), ('pool-split = 1', 598, 1000000000)], [], None, None, 1),
    'risk-of-rain-2': (3, [], [], [('swap-mb = 3072', 708, 1000000000), ('swap-mode = 2', 708, 1000000000), ('swap-min-mb = 1', 708, 1000000000)], None, 1),
    'stellar-blade-demo': (3, [], [], [('swap-mb = 3072', 708, 1000000000), ('swap-mode = 2', 708, 1000000000), ('swap-min-mb = 1', 708, 1000000000)], None, 1),
    'final-fantasy-xv-demo': (4, [], [], None, {'steamAppIDs': [671210], 'steamFolders': ['final fantasy xv playable demo'], 'programs': [{'name': 'ffxv_s.exe'}]}, 1),
    'outrun-2006-coast-2-coast': (2, [('env.FEX_MULTIBLOCK = 0', 630, 1000000000)], [], None, None, 1),
}
for _id, (_ver, _rm_lines, _add_lines, _exp_small, _old_match, _rm_notes) in ROUND1006.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _rm_lines:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if (text(c), *builds(c)) == (_line, _lo, _hi)]
        assert len(_ri) == 1, (_id, _line)
        del _r['config'][_ri[0]]
    for _line, _lo, _hi, _idx in _add_lines:
        _p['lines'].insert(_idx, _line)
        _p['line_builds'].insert(_idx, (_lo, _hi))
        _r['config'].insert(_idx, {'line': _line, 'minBuild': _lo} if _hi == 1000000000 else {'line': _line, 'minBuild': _lo, 'maxBuild': _hi})
    if _exp_small is not None:
        assert list(zip(_p['small'], _p['small_builds'])) == [(l, (lo, hi)) for l, lo, hi in _exp_small], (_id, _p['small'])
        _p['small'] = []
        _p['small_builds'] = []
        _r.pop('smallRAMConfig', None)
    if _old_match is not None:
        _p['match'] = _old_match
        _r['match'] = _old_match
    if _rm_notes:
        del _r['notes'][-_rm_notes:]
    _p['version'] = _r['version'] = _ver - 1
for _proof_id in ('skyrim-special-edition', 'baba-is-you', 'dark-souls-remastered'):
    _pr = next(r for r in recs['rules'] if r['id'] == _proof_id)
    assert _pr['notes'][-1].startswith('Round 1006 device proof:'), (_proof_id, _pr['notes'][-1])
    _pr['notes'].pop()
NEW1002 = {
    'atomfall': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.SteamTenfoot = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1',
                     'env.MADEIRA_KUSER_KEEP_REGS = 1', 'env.MADEIRA_ANON_STORE_FLUSH = 1'],
                 [(0, 1000000000), (1002, 1000000000), (1002, 1000000000), (1002, 1000000000), (1002, 1000000000)],
                 {'steamAppIDs': [801800], 'steamFolders': ['atomfall'], 'programs': [{'name': 'atomfall_dx12.exe'}, {'name': 'atomfall.exe'}]}, [], []),
    'rimworld': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DOTNET_EnableWriteXorExecute = 0'],
                 [(0, 1000000000), (576, 1000000000)],
                 {'steamAppIDs': [294100], 'steamFolders': ['rimworld'], 'programs': [{'name': 'rimworld.exe'}]}, [], []),
    'pentiment': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = sapi'],
                  [(0, 1000000000), (724, 1000000000)],
                  {'steamAppIDs': [1205520], 'steamFolders': ['pentiment'], 'programs': [{'name': 'pentiment.exe'}]}, [], []),
    'astlibra-revision': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_NLS_EXTRA = 1'],
                          [(0, 1000000000), (598, 1000000000)],
                          {'steamAppIDs': [1718570], 'steamFolders': ['astlibra'], 'programs': [{'name': 'astlibra.exe'}]}, [], []),
    'morrowind': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'],
                  [(0, 1000000000), (632, 1000000000)],
                  {'steamAppIDs': [22320], 'steamFolders': ['morrowind'], 'programs': [{'name': 'morrowind.exe'}, {'name': 'morrowind launcher.exe'}]}, [], []),
    'smite-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'd3d12-device9 = 1'],
                [(0, 1000000000), (658, 1000000000)],
                {'steamAppIDs': [2437170], 'steamFolders': ['smite 2'], 'programs': [{'name': 'hemingway.exe'}, {'name': 'hemingway-win64-shipping.exe'}]}, [], []),
    'car-parking-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'],
                      [(0, 1000000000), (632, 1000000000)],
                      {'steamAppIDs': [4252340], 'steamFolders': ['cpm2'], 'programs': [{'name': 'car parking 2.exe'}]}, [], []),
    'wolfenstein-the-new-order': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'],
                                  [(0, 1000000000), (632, 1000000000)],
                                  {'steamAppIDs': [201810], 'steamFolders': ['wolfenstein the new order'], 'programs': [{'name': 'wolfneworder_x64.exe'}]}, [], []),
    'vintage-story': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink', 'env.DOTNET_EnableWriteXorExecute = 0', 'env.DOTNET_GCRegionRange = 400000000'],
                      [(0, 1000000000), (632, 1000000000), (576, 1000000000), (579, 1000000000)],
                      {'programs': [{'name': 'vintagestory.exe'}]}, [], []),
}
for _id, (_ver, _lines, _builds, _match, _small, _sbuilds) in NEW1002.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and _p['small'] == _small, (_id, _p)
    assert _p.get('small_builds', []) == _sbuilds or not _small, (_id, _p)
    assert _p['match'] == _match and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]

ROUND1002 = {
    'resident-evil-4-2023': (2, [('env.MADEIRA_OPTIN_DLLS = windows.gaming.ui.gamebar', 1002, 1000000000)], None),
    'stardew-valley': (4, [('env.MADEIRA_ALIAS_HONOR_PROT = 1', 632, 1000000000)], None),
    'fallout-new-vegas': (5, [], {'steamAppIDs': [22380], 'steamFolders': ['fallout new vegas'],
                                  'programs': [{'name': 'falloutnv.exe', 'steam': True}, {'name': 'falloutnvlauncher.exe', 'steam': True}]}),
    'garrys-mod': (2, [('env.MADEIRA_D3D9_X64 = dxmt', 598, 1000000000)], {'steamFolders': ['garrysmod'], 'programs': [{'name': 'gmod.exe'}]}),
}
for _id, (_ver, _rm_lines, _old_match) in ROUND1002.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _rm_lines:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if (text(c), *builds(c)) == (_line, _lo, _hi)]
        assert len(_ri) == 1, (_id, _line)
        del _r['config'][_ri[0]]
    if _old_match is not None:
        _p['match'] = _old_match
        _r['match'] = _old_match
    _p['version'] = _r['version'] = _ver - 1
# ROUND707A-BEGIN (generated from the list before and after round 707: lead-scratch gen707test.py)
# Round 707 (owner 2026-11-22): the rows the round changed, before any older pin reads them (rounds stack: the newest comes off first):
# (version now, config now, smallRAMConfig now, match now; the version before, its config, smallRAMConfig and match, and how many
# note lines the round added). Each is checked as it is now, then taken back to the version before the round.
CHANGED707 = {
    'rdr2-other': (8, ["# BCD's recommended settings for Red Dead Redemption 2 outside Steam.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'd3d12-caps-log = 2', 'd3d12-shader-pack = 1', {'line': 'replay-split = 1', 'maxBuild': 664}, 'ring-share = 1', 'pool-low = 1', 'pool-mid = 1', 'pool-page-fit = 1', 'pool-split = 1', 'vram-mb = 2304', 'swap-mb = 8192', 'swap-mode = 2', {'line': 'swap-min-mb = 1', 'maxBuild': 664}, {'line': 'swap-images = 1', 'maxBuild': 664}, 'pso-warm = 2', 'fence-chain = 6', 'avail-phys = 1', 'indirect-fast = 1', 'ind-probe = 0', 'fullscreen-window = 1', 'env.WINE_D3D_CONFIG = renderer=no3d', 'env.FEX_VECTORTSOENABLED = 0', 'env.MADEIRA_BAND_CENSUS = 1', 'env.MADEIRA_RDR2_VA_HOLD = 1', 'env.MADEIRA_SWAP_RESERVE_MAX_MB = 9216', 'env.MADEIRA_THREAD_STACK_SPILL = 1', 'env.MADEIRA_SMALL_STACK_EXES = RDR2.exe', 'env.MADEIRA_D3D11_SRC = 1', 'env.MADEIRA_DXGI_SRC = 1', 'env.MADEIRA_DXGI_BUDGET_EVENTS = 1', 'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1', 'env.DXMT_SMALL_RINGS = Launcher.exe;SocialClubHelper.exe', 'env.MADEIRA_EXECREQ_LEAVE = 1', 'env.MADEIRA_LOCK_ORPHAN = stamped', 'env.MADEIRA_PIN_GRAPHICS_DLLS = 1', 'env.MADEIRA_PRELOAD_DLLS = xinput1_4.dll', 'env.MADEIRA_POOL_HEAD_RESERVE_MB = 128', 'env.MADEIRA_POOL_LOW_IMAGES = 1', 'env.MADEIRA_POOL_RECYCLE_IMAGES = 1', 'env.MADEIRA_SC_PA_POOLS = 2', 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler;.be\\vc_redist', 'env.MADEIRA_TOUCH_MOUSE = 1', 'env.MADEIRA_WOW_MIN_FREE_GB = 2', 'env.MADEIRA_X64_GRAPHICS_ENTRY = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', {'line': 'env.WINEDLLOVERRIDES = video64=', 'maxBuild': 615}, {'line': 'env.WINEDLLOVERRIDES = video64=;socialclub=n,b;version=n,b', 'minBuild': 616}, {'line': 'env.MADEIRA_DLL_LOCAL = socialclub.dll=version.dll', 'minBuild': 616}, 'env.MADEIRA_DEVICE_STATS = 1', 'env.MADEIRA_METAL_HUD_MAIN = 1', 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_OPTIN_DLLS = tbs', 'minBuild': 579}, {'line': 'env.MADEIRA_POOL_LAZY_WINDOWS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'minBuild': 580}, {'line': 'totalphys-cap = 8191', 'minBuild': 631}, {'line': 'env.MADEIRA_STEAM_IDENTITY = none', 'minBuild': 624}, {'line': 'env.BCD_EPIC_HOST_START = 1', 'minBuild': 598}, {'line': 'mempool-mb = 4096', 'minBuild': 634, 'maxBuild': 664}, {'line': 'env.MADEIRA_DONOR_BROWSERS = 0', 'minBuild': 634}, {'line': 'env.MADEIRA_BG_QOS_DELAY_S = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_PROBES = light', 'minBuild': 665}, {'line': 'env.MADEIRA_LEAN_DIAG = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_ECO_NATIVE = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_FEX_CALLRET_LEAN = 1', 'minBuild': 665}, {'line': 'mempool-mb = 16384', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_MARGIN_MB = 1024', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_MORE = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_FEX = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_MIN_KB = 64', 'minBuild': 665}, {'line': 'swap-min-mb = 8', 'minBuild': 665}, {'line': 'swap-images = 0', 'minBuild': 665}, {'line': 'heap-untracked = 1', 'minBuild': 665}, {'line': 'sampler-reduction = 3', 'minBuild': 665}, {'line': 'typed-view-unlocked = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_D3D12_ONEPASS = 1', 'minBuild': 665}, {'line': 'async-submit = 1', 'minBuild': 665}, {'line': 'fence-early = 2', 'minBuild': 665}, {'line': 'f6-rar = 1', 'minBuild': 665}, {'line': 'rp-carry = 1', 'minBuild': 665}, {'line': 'rp-discard = 1', 'minBuild': 665}, {'line': 'replay-split = 0', 'minBuild': 665}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'programs': [{'name': 'rdr2.exe', 'steam': False}, {'name': 'playrdr2.exe', 'steam': False}, {'name': 'rdr2launcher.exe', 'steam': False}, {'name': 'launcher.exe', 'steam': False, 'beside': 'rdr2.exe'}]},
        7, ["# BCD's recommended settings for Red Dead Redemption 2 outside Steam.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'd3d12-caps-log = 2', 'd3d12-shader-pack = 1', {'line': 'replay-split = 1', 'maxBuild': 664}, 'ring-share = 1', 'pool-low = 1', 'pool-mid = 1', 'pool-page-fit = 1', 'pool-split = 1', 'vram-mb = 2304', 'swap-mb = 8192', 'swap-mode = 2', {'line': 'swap-min-mb = 1', 'maxBuild': 664}, {'line': 'swap-images = 1', 'maxBuild': 664}, 'pso-warm = 2', 'fence-chain = 6', 'avail-phys = 1', 'indirect-fast = 1', 'ind-probe = 0', 'fullscreen-window = 1', 'env.WINE_D3D_CONFIG = renderer=no3d', 'env.FEX_VECTORTSOENABLED = 0', 'env.MADEIRA_BAND_CENSUS = 1', 'env.MADEIRA_RDR2_VA_HOLD = 1', 'env.MADEIRA_SWAP_RESERVE_MAX_MB = 9216', 'env.MADEIRA_THREAD_STACK_SPILL = 1', 'env.MADEIRA_SMALL_STACK_EXES = RDR2.exe', 'env.MADEIRA_D3D11_SRC = 1', 'env.MADEIRA_DXGI_SRC = 1', 'env.MADEIRA_DXGI_BUDGET_EVENTS = 1', 'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1', 'env.DXMT_SMALL_RINGS = Launcher.exe;SocialClubHelper.exe', 'env.MADEIRA_EXECREQ_LEAVE = 1', 'env.MADEIRA_LOCK_ORPHAN = stamped', 'env.MADEIRA_PIN_GRAPHICS_DLLS = 1', 'env.MADEIRA_PRELOAD_DLLS = xinput1_4.dll', 'env.MADEIRA_POOL_HEAD_RESERVE_MB = 128', 'env.MADEIRA_POOL_LOW_IMAGES = 1', 'env.MADEIRA_POOL_RECYCLE_IMAGES = 1', 'env.MADEIRA_SC_PA_POOLS = 2', 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler;.be\\vc_redist', 'env.MADEIRA_TOUCH_MOUSE = 1', 'env.MADEIRA_WOW_MIN_FREE_GB = 2', 'env.MADEIRA_X64_GRAPHICS_ENTRY = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', {'line': 'env.WINEDLLOVERRIDES = video64=', 'maxBuild': 615}, {'line': 'env.WINEDLLOVERRIDES = video64=;socialclub=n,b;version=n,b', 'minBuild': 616}, {'line': 'env.MADEIRA_DLL_LOCAL = socialclub.dll=version.dll', 'minBuild': 616}, 'env.MADEIRA_DEVICE_STATS = 1', 'env.MADEIRA_METAL_HUD_MAIN = 1', 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_OPTIN_DLLS = tbs', 'minBuild': 579}, {'line': 'env.MADEIRA_POOL_LAZY_WINDOWS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'minBuild': 580}, {'line': 'totalphys-cap = 8191', 'minBuild': 631}, {'line': 'env.MADEIRA_STEAM_IDENTITY = none', 'minBuild': 624}, {'line': 'env.BCD_EPIC_HOST_START = 1', 'minBuild': 598}, {'line': 'mempool-mb = 4096', 'minBuild': 634, 'maxBuild': 664}, {'line': 'env.MADEIRA_DONOR_BROWSERS = 0', 'minBuild': 634}, {'line': 'env.MADEIRA_BG_QOS_DELAY_S = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_PROBES = light', 'minBuild': 665}, {'line': 'env.MADEIRA_LEAN_DIAG = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_ECO_NATIVE = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_FEX_CALLRET_LEAN = 1', 'minBuild': 665}, {'line': 'mempool-mb = 16384', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_MARGIN_MB = 1024', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_MORE = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_FEX = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_POOL_MIN_KB = 64', 'minBuild': 665}, {'line': 'swap-min-mb = 8', 'minBuild': 665}, {'line': 'swap-images = 0', 'minBuild': 665}, {'line': 'heap-untracked = 1', 'minBuild': 665}, {'line': 'sampler-reduction = 3', 'minBuild': 665}, {'line': 'typed-view-unlocked = 1', 'minBuild': 665}, {'line': 'env.MADEIRA_D3D12_ONEPASS = 1', 'minBuild': 665}, {'line': 'async-submit = 1', 'minBuild': 665}, {'line': 'fence-early = 2', 'minBuild': 665}, {'line': 'f6-rar = 1', 'minBuild': 665}, {'line': 'rp-carry = 1', 'minBuild': 665}, {'line': 'rp-discard = 1', 'minBuild': 665}, {'line': 'replay-split = 0', 'minBuild': 665}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'programs': [{'name': 'rdr2.exe', 'steam': False}, {'name': 'playrdr2.exe', 'steam': False}, {'name': 'rdr2launcher.exe', 'steam': False}]}, 2),
    'metal-gear-solid-v': (3, ["# BCD's recommended settings for METAL GEAR SOLID V: THE PHANTOM PAIN.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'exe-window-mb = 176', 'minBuild': 575}, {'line': 'env.MADEIRA_WIN64_FRESH = 1', 'minBuild': 663}, {'line': 'env.MADEIRA_CODESIGN_ROOTS = 1', 'minBuild': 708}], None, {'steamAppIDs': [287700], 'steamFolders': ['mgs_tpp'], 'programs': [{'name': 'mgsvtpp.exe'}]},
        2, ["# BCD's recommended settings for METAL GEAR SOLID V: THE PHANTOM PAIN.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'exe-window-mb = 176', 'minBuild': 575}, {'line': 'env.MADEIRA_WIN64_FRESH = 1', 'minBuild': 663}], None, {'steamAppIDs': [287700], 'steamFolders': ['mgs_tpp'], 'programs': [{'name': 'mgsvtpp.exe'}]}, 6),
    'marvels-spider-man-miles-morales': (3, ["# BCD's recommended settings for Marvel's Spider-Man: Miles Morales.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, 'mip0-full = 1', 'quiet-log = 1', {'line': 'write-buffer-immediate = 1', 'minBuild': 593}, 'pso-warm = 2', {'line': 'low-graphics-tip = 1', 'minBuild': 622}], [{'line': 'swap-mb = 3072', 'minBuild': 708}, {'line': 'swap-mode = 2', 'minBuild': 708}, {'line': 'swap-min-mb = 1', 'minBuild': 708}], {'steamAppIDs': [1817190], 'steamFolders': ["marvel's spider-man miles morales"], 'programs': [{'name': 'milesmorales.exe'}]},
        2, ["# BCD's recommended settings for Marvel's Spider-Man: Miles Morales.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, 'mip0-full = 1', 'quiet-log = 1', {'line': 'write-buffer-immediate = 1', 'minBuild': 593}, 'pso-warm = 2', {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'steamAppIDs': [1817190], 'steamFolders': ["marvel's spider-man miles morales"], 'programs': [{'name': 'milesmorales.exe'}]}, 5),
    'clair-obscur-expedition-33': (4, ["# BCD's recommended settings for Clair Obscur: Expedition 33.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'd3d12-heap-va-align = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_OPTIN_DLLS = mfplay,dbgcore', 'minBuild': 652}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 100000', 'minBuild': 630}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], [{'line': 'swap-mb = 3072', 'minBuild': 708}, {'line': 'swap-mode = 2', 'minBuild': 708}, {'line': 'swap-min-mb = 1', 'minBuild': 708}], {'steamAppIDs': [1903340], 'steamFolders': ['expedition 33'], 'programs': [{'name': 'expedition33_steam.exe'}, {'name': 'sandfall-win64-shipping.exe'}]},
        3, ["# BCD's recommended settings for Clair Obscur: Expedition 33.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'd3d12-heap-va-align = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_OPTIN_DLLS = mfplay,dbgcore', 'minBuild': 652}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 100000', 'minBuild': 630}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'steamAppIDs': [1903340], 'steamFolders': ['expedition 33'], 'programs': [{'name': 'expedition33_steam.exe'}, {'name': 'sandfall-win64-shipping.exe'}]}, 5),
    'gta4-steam': (10, ["# BCD's recommended settings for Grand Theft Auto IV: The Complete Edition (Steam).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_FEX_AVX = 0', 'minBuild': 576}, {'line': 'env.MADEIRA_SC_PA_POOLS = 2', 'minBuild': 576}, {'line': 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler', 'minBuild': 576}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'pool-low = 1', 'minBuild': 576}, {'line': 'pool-page-fit = 1', 'minBuild': 576}, {'line': 'pool-split = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_POOL_HEAD_RESERVE_MB = 128', 'minBuild': 576}, {'line': 'env.MADEIRA_POOL_LOW_IMAGES = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_POOL_RECYCLE_IMAGES = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_WOW_MIN_FREE_GB = 2', 'minBuild': 576}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 626}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 626}, {'line': 'env.MADEIRA_SRV_POLLOUT_GUARD = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_WOW_PLACEHOLDER_SLOTS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_WOW_HOLD_FOR_GAME = 1', 'minBuild': 669}, {'line': 'env.MADEIRA_OPTIN_DLLS = tbs', 'minBuild': 579}, {'line': 'env.MADEIRA_POOL_LAZY_WINDOWS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_SC_ALIGN1G = 1', 'minBuild': 631}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [12210], 'steamFolders': ['grand theft auto iv'], 'programs': [{'name': 'playgtaiv.exe', 'steam': True}, {'name': 'gtaiv.exe', 'steam': True}]},
        9, ["# BCD's recommended settings for Grand Theft Auto IV: The Complete Edition (Steam).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_FEX_AVX = 0', 'minBuild': 576}, {'line': 'env.MADEIRA_SC_PA_POOLS = 2', 'minBuild': 576}, {'line': 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler', 'minBuild': 576}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'pool-low = 1', 'minBuild': 576}, {'line': 'pool-page-fit = 1', 'minBuild': 576}, {'line': 'pool-split = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_POOL_HEAD_RESERVE_MB = 128', 'minBuild': 576}, {'line': 'env.MADEIRA_POOL_LOW_IMAGES = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_POOL_RECYCLE_IMAGES = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_WOW_MIN_FREE_GB = 2', 'minBuild': 576}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 626}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 626}, {'line': 'env.MADEIRA_SRV_POLLOUT_GUARD = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_WOW_PLACEHOLDER_SLOTS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_WOW_HOLD_FOR_GAME = 1', 'minBuild': 669}, {'line': 'env.MADEIRA_OPTIN_DLLS = tbs', 'minBuild': 579}, {'line': 'env.MADEIRA_POOL_LAZY_WINDOWS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_SC_ALIGN1G = 1', 'minBuild': 631}], None, {'steamAppIDs': [12210], 'steamFolders': ['grand theft auto iv'], 'programs': [{'name': 'playgtaiv.exe', 'steam': True}, {'name': 'gtaiv.exe', 'steam': True}]}, 4),
    'unrailed-2-back-on-track': (3, ["# BCD's recommended settings for Unrailed! 2: Back on Track.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.DOTNET_GCRegionRange = 400000000', 'minBuild': 579}, {'line': 'gl-backend = zink', 'minBuild': 632}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 626}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 626}, {'line': 'env.DOTNET_EnableWriteXorExecute = 0', 'minBuild': 575}], None, {'steamAppIDs': [2211170], 'steamFolders': ['unrailed! 2 back on track']},
        2, ["# BCD's recommended settings for Unrailed! 2: Back on Track.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.DOTNET_GCRegionRange = 400000000', 'minBuild': 579}, {'line': 'gl-backend = zink', 'minBuild': 632}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 626}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 626}], None, {'steamAppIDs': [2211170], 'steamFolders': ['unrailed! 2 back on track']}, 3),
    'resident-evil-7': (2, ["# BCD's recommended settings for Resident Evil 7 biohazard.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_WG_64BIT = 1', 'minBuild': 580}, {'line': 'env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod', 'minBuild': 580}, {'line': 'env.MADEIRA_DXMT_FRESH = 1', 'minBuild': 717}], None, {'steamAppIDs': [418370], 'steamFolders': ['resident evil 7 biohazard'], 'programs': [{'name': 're7.exe'}]},
        1, ["# BCD's recommended settings for Resident Evil 7 biohazard.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_WG_64BIT = 1', 'minBuild': 580}, {'line': 'env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod', 'minBuild': 580}], None, {'steamAppIDs': [418370], 'steamFolders': ['resident evil 7 biohazard'], 'programs': [{'name': 're7.exe'}]}, 4),
    'dark-souls-iii': (5, ["# BCD's recommended settings for DARK SOULS III.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_D3D11_SRC = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_SRV_GETDESC_RESOLVE = 1', 'minBuild': 624}], [{'line': 'env.MADEIRA_MIP_CLAMP_AUTO = 1', 'minBuild': 625}, {'line': 'dxmt = d3d11.mipClampBC=1', 'minBuild': 625}], {'steamAppIDs': [374320], 'steamFolders': ['dark souls iii'], 'programs': [{'name': 'darksoulsiii.exe'}]},
        4, ["# BCD's recommended settings for DARK SOULS III.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_D3D11_SRC = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_SRV_GETDESC_RESOLVE = 1', 'minBuild': 624}], [{'line': 'env.MADEIRA_MIP_CLAMP_AUTO = 1', 'minBuild': 625}, {'line': 'dxmt = d3d11.mipClampBC=1', 'minBuild': 625}], {'steamAppIDs': [374320], 'steamFolders': ['dark souls iii'], 'programs': [{'name': 'darksoulsiii.exe'}]}, 4),
    'marvels-spider-man-remastered': (5, ["# BCD's recommended settings for Marvel's Spider-Man Remastered.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, 'mip0-full = 1', 'quiet-log = 1', {'line': 'write-buffer-immediate = 1', 'minBuild': 593}, 'pso-warm = 2', {'line': 'env.MADEIRA_CAGE_RELEASE = 1', 'minBuild': 650}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], [{'line': 'swap-mb = 3072', 'minBuild': 708}, {'line': 'swap-mode = 2', 'minBuild': 708}, {'line': 'swap-min-mb = 1', 'minBuild': 708}], {'steamAppIDs': [1817070], 'steamFolders': ["marvel's spider-man remastered"], 'programs': [{'name': 'spider-man.exe'}]},
        4, ["# BCD's recommended settings for Marvel's Spider-Man Remastered.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, 'mip0-full = 1', 'quiet-log = 1', {'line': 'write-buffer-immediate = 1', 'minBuild': 593}, 'pso-warm = 2', {'line': 'env.MADEIRA_CAGE_RELEASE = 1', 'minBuild': 650}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'steamAppIDs': [1817070], 'steamFolders': ["marvel's spider-man remastered"], 'programs': [{'name': 'spider-man.exe'}]}, 5),
    'marvels-spider-man-2': (9, ["# BCD's recommended settings for Marvel's Spider-Man 2.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_JUMBO_HALF = 1', 'env.MADEIRA_CAGE_RELEASE = 1', 'env.MADEIRA_ALIAS_RELEASE = 1', 'env.LC_ALL = en_US.UTF-8', 'env.MADEIRA_VA_PRESSURE_GAP_OK = 1', 'env.MADEIRA_SRV_FGETPATH = 1', 'env.MADEIRA_LEAN_DIAG = 1', 'env.MADEIRA_FREE_DELAY_MS = 0', {'line': 'env.MADEIRA_ECO_NATIVE = 1', 'minBuild': 619}, {'line': 'env.FEX_TSOENABLED = 0', 'minBuild': 619}, 'env.FEX_VECTORTSOENABLED = 0', {'line': 'env.FEX_MEMCPYSETTSOENABLED = 0', 'minBuild': 619}, 'env.WINEDEBUG = err+all,err-virtual,fixme-all', 'mip0-full = 1', 'quiet-log = 1', 'pso-lazy-libs = 1', 'fence-early = 2', 'fence-poll-backoff = 64', 'fence-chain = 6', 'rp-carry = 1', 'swap-mb = 2048', 'swap-mode = 2', 'swap-min-mb = 16', {'line': 'env.MADEIRA_KEYED_EVENT_PER_PROCESS = 1', 'minBuild': 598}, {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'steamAppIDs': [2651280], 'steamFolders': ["marvel's spider-man 2"], 'programs': [{'name': 'spider-man2.exe'}]},
        8, ["# BCD's recommended settings for Marvel's Spider-Man 2.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_JUMBO_HALF = 1', 'env.MADEIRA_CAGE_RELEASE = 1', 'env.MADEIRA_ALIAS_RELEASE = 1', 'env.LC_ALL = en_US.UTF-8', 'env.MADEIRA_VA_PRESSURE_GAP_OK = 1', 'env.MADEIRA_SRV_FGETPATH = 1', 'env.MADEIRA_LEAN_DIAG = 1', 'env.MADEIRA_FREE_DELAY_MS = 0', {'line': 'env.MADEIRA_ECO_NATIVE = 1', 'minBuild': 619}, {'line': 'env.FEX_TSOENABLED = 0', 'minBuild': 619}, 'env.FEX_VECTORTSOENABLED = 0', {'line': 'env.FEX_MEMCPYSETTSOENABLED = 0', 'minBuild': 619}, 'env.WINEDEBUG = err+all,err-virtual,fixme-all', 'mip0-full = 1', 'quiet-log = 1', 'pso-lazy-libs = 1', 'fence-early = 2', 'fence-poll-backoff = 64', 'fence-chain = 6', 'rp-carry = 1', 'swap-mb = 2048', 'swap-mode = 2', 'swap-min-mb = 16', {'line': 'low-graphics-tip = 1', 'minBuild': 622}], None, {'steamAppIDs': [2651280], 'steamFolders': ["marvel's spider-man 2"], 'programs': [{'name': 'spider-man2.exe'}]}, 3),
    'batman-arkham-city-goty': (6, ["# BCD's recommended settings for Batman: Arkham City GOTY.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.FEX_X87REDUCEDPRECISION = 0', 'minBuild': 580}, {'line': 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'minBuild': 580}, {'line': 'dxmt = d3d11.noMeshShaders=1', 'minBuild': 580, 'maxBuild': 625}, {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx,amd', 'minBuild': 626}], None, {'steamAppIDs': [200260], 'steamFolders': ['batman arkham city goty'], 'programs': [{'name': 'batmanac.exe'}, {'name': 'bmlauncher.exe', 'beside': 'BatmanAC.exe'}]},
        5, ["# BCD's recommended settings for Batman: Arkham City GOTY.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.FEX_X87REDUCEDPRECISION = 0', 'minBuild': 580}, {'line': 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'minBuild': 580}, {'line': 'dxmt = d3d11.noMeshShaders=1', 'minBuild': 580, 'maxBuild': 625}, {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx,amd', 'minBuild': 626}], None, {'steamAppIDs': [200260], 'steamFolders': ['batman arkham city goty'], 'programs': [{'name': 'batmanac.exe'}, {'name': 'bmlauncher.exe', 'beside': 'BatmanAC.exe'}]}, 3),
    'trails-in-the-sky-1st-chapter': (3, ["# BCD's recommended settings for Trails in the Sky 1st Chapter.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_VDCFG_PATH = 1', 'minBuild': 580}], None, {'steamAppIDs': [3375780, 3902570], 'steamFolders': ['trails in the sky 1st chapter', 'sora no kiseki the 1st'], 'programs': [{'name': 'sora_1st.exe', 'steam': True}, {'name': 'sora_1st.exe', 'steam': False}]},
        2, ["# BCD's recommended settings for Trails in the Sky 1st Chapter.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_VDCFG_PATH = 1', 'minBuild': 580}], None, {'steamAppIDs': [3375780], 'steamFolders': ['trails in the sky 1st chapter', 'sora no kiseki the 1st'], 'programs': [{'name': 'sora_1st.exe', 'steam': True}, {'name': 'sora_1st.exe', 'steam': False}]}, 2),
    'final-fantasy-tactics-ivalice-chronicles': (6, ["# BCD's recommended settings for FINAL FANTASY TACTICS - The Ivalice Chronicles.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_USER_VA_GB = 32', 'minBuild': 591}, {'line': 'd3d12-list8 = 1', 'minBuild': 632}, {'line': 'd3d12-hold-view-lists = 1', 'minBuild': 632}, {'line': 'd3d12-bc-decode = 1', 'minBuild': 632}, {'line': 'attachless-split = 1', 'minBuild': 632}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 598}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 1500', 'minBuild': 598}, {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}, 'd3d12-tiled-resources = 1', 'd3d12-tile-based = 0', 'd3d12-msaa8 = 1', 'd3d12-typed-uav-load = 1', 'd3d12-caps-log = 2', {'line': 'oversize-reserve = 1', 'minBuild': 632}, {'line': 'fft-arena-patch = 1', 'minBuild': 632}, {'line': 'd3d12-pipeline-library = 1', 'minBuild': 576}], None, {'steamAppIDs': [1004640], 'steamFolders': ['final fantasy tactics - the ivalice chronicles'], 'programs': [{'name': 'fft_enhanced.exe'}]},
        4, ["# BCD's recommended settings for FINAL FANTASY TACTICS - The Ivalice Chronicles.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_USER_VA_GB = 32', 'minBuild': 591}, {'line': 'd3d12-list8 = 1', 'minBuild': 632}, {'line': 'd3d12-hold-view-lists = 1', 'minBuild': 632}, {'line': 'd3d12-bc-decode = 1', 'minBuild': 632}, {'line': 'attachless-split = 1', 'minBuild': 632}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 598}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 1500', 'minBuild': 598}, {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}], None, {'steamAppIDs': [1004640], 'steamFolders': ['final fantasy tactics - the ivalice chronicles'], 'programs': [{'name': 'fft_enhanced.exe'}]}, 9),
    'nfs-most-wanted': (3, ["# BCD's recommended settings for Need for Speed: Most Wanted (speed.exe).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_WOW_RWX_PLAIN = 1', 'minBuild': 598}], None, {'programs': [{'name': 'speed.exe'}]},
        2, ["# BCD's recommended settings for Need for Speed: Most Wanted (speed.exe).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598}], None, {'programs': [{'name': 'speed.exe'}]}, 3),
    'mudrunner': (2, ["# BCD's recommended settings for MudRunner.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598}, {'line': 'env.BCD_EPIC_HOST_START = 1', 'minBuild': 598}], None, {'steamAppIDs': [675010], 'steamFolders': ['mudrunner'], 'programs': [{'name': 'mudrunner.exe'}]},
        1, ["# BCD's recommended settings for MudRunner.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598}], None, {'steamAppIDs': [675010], 'steamFolders': ['mudrunner'], 'programs': [{'name': 'mudrunner.exe'}]}, 3),
    'stardew-valley': (3, ["# BCD's recommended settings for Stardew Valley.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_ANON_CAS_FLUSH = 1', 'minBuild': 598}, {'line': 'gl-backend = zink', 'minBuild': 632}, {'line': 'env.WINEDLLOVERRIDES = galaxy64=', 'minBuild': 715}], None, {'steamAppIDs': [413150], 'steamFolders': ['stardew valley'], 'programs': [{'name': 'stardew valley.exe'}]},
        2, ["# BCD's recommended settings for Stardew Valley.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_ANON_CAS_FLUSH = 1', 'minBuild': 598}, {'line': 'gl-backend = zink', 'minBuild': 632}], None, {'steamAppIDs': [413150], 'steamFolders': ['stardew valley'], 'programs': [{'name': 'stardew valley.exe'}]}, 3),
    'counter-strike-source': (3, ["# BCD's recommended settings for Counter-Strike: Source.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598}, {'line': 'env.MADEIRA_DIRCACHE = 1', 'minBuild': 632}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [240], 'steamFolders': ['counter-strike source'], 'programs': [{'name': 'cstrike_win64.exe'}]},
        2, ["# BCD's recommended settings for Counter-Strike: Source.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598}, {'line': 'env.MADEIRA_DIRCACHE = 1', 'minBuild': 632}], None, {'steamAppIDs': [240], 'steamFolders': ['counter-strike source'], 'programs': [{'name': 'cstrike_win64.exe'}]}, 4),
    'no-more-room-in-hell': (4, ["# BCD's recommended settings for No More Room in Hell.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598}, {'line': 'env.MADEIRA_DIRCACHE = 1', 'minBuild': 632}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 652}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [224260], 'steamFolders': ['nmrih'], 'programs': [{'name': 'nmrih.exe'}, {'name': 'nmrih_win64.exe'}]},
        3, ["# BCD's recommended settings for No More Room in Hell.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598}, {'line': 'env.MADEIRA_DIRCACHE = 1', 'minBuild': 632}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 652}], None, {'steamAppIDs': [224260], 'steamFolders': ['nmrih'], 'programs': [{'name': 'nmrih.exe'}, {'name': 'nmrih_win64.exe'}]}, 4),
    'rise-of-the-tomb-raider': (3, ["# BCD's recommended settings for Rise of the Tomb Raider.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1', {'line': 'env.MADEIRA_D3D11_SRC = 1', 'minBuild': 652}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 630}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 2000', 'minBuild': 630}], None, {'steamAppIDs': [391220], 'steamFolders': ['rise of the tomb raider'], 'programs': [{'name': 'rottr.exe'}]},
        2, ["# BCD's recommended settings for Rise of the Tomb Raider.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1', {'line': 'env.MADEIRA_D3D11_SRC = 1', 'minBuild': 652}], None, {'steamAppIDs': [391220], 'steamFolders': ['rise of the tomb raider'], 'programs': [{'name': 'rottr.exe'}]}, 2),
    'dead-space-2023': (2, ["# BCD's recommended settings for Dead Space (2023).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'exe-window-mb = 448', 'minBuild': 575}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}], None, {'steamAppIDs': [1693980], 'steamFolders': ['dead space (2023)'], 'programs': [{'name': 'dead space.exe'}]},
        1, ["# BCD's recommended settings for Dead Space (2023).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'exe-window-mb = 448', 'minBuild': 575}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}], None, {'steamAppIDs': [1693980], 'steamFolders': ['dead space (2023)']}, 2),
    'requiem-avenging-angel': (4, ["# BCD's recommended settings for Requiem: Avenging Angel.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_FRAME_STATS = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_GPU_TRACE = 8,2,1', 'minBuild': 598, 'maxBuild': 629}, {'line': 'env.MADEIRA_GPU_TRACE = 20,2,1', 'minBuild': 630, 'maxBuild': 651}, {'line': 'env.DXMT_DUMP_D9_SHADER = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_GPU_TRACE = 14,2,1', 'minBuild': 652}, {'line': 'env.MADEIRA_WOW_RWX_PLAIN = 1', 'minBuild': 563}], None, {'steamAppIDs': [493310], 'programs': [{'name': '3dfx.exe'}]},
        3, ["# BCD's recommended settings for Requiem: Avenging Angel.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_FRAME_STATS = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_GPU_TRACE = 8,2,1', 'minBuild': 598, 'maxBuild': 629}, {'line': 'env.MADEIRA_GPU_TRACE = 20,2,1', 'minBuild': 630, 'maxBuild': 651}, {'line': 'env.DXMT_DUMP_D9_SHADER = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_GPU_TRACE = 14,2,1', 'minBuild': 652}], None, {'steamAppIDs': [493310], 'programs': [{'name': '3dfx.exe'}]}, 4),
    'fifa-22': (2, ["# BCD's recommended settings for FIFA 22.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', 'minBuild': 595, 'maxBuild': 651}, {'line': 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'minBuild': 652}, {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}], None, {'steamAppIDs': [1506830]},
        1, ["# BCD's recommended settings for FIFA 22.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', 'minBuild': 595}], None, {'steamAppIDs': [1506830]}, 7),
    'hitman-blood-money': (3, ["# BCD's recommended settings for Hitman: Blood Money.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 6000', 'minBuild': 598}, {'line': 'env.FEX_MULTIBLOCK = 0', 'minBuild': 630}, {'line': 'env.FEX_SMCCHECKS = full', 'minBuild': 715}], None, {'steamAppIDs': [6860], 'steamFolders': ['hitman blood money'], 'programs': [{'name': 'hitmanbloodmoney.exe'}]},
        2, ["# BCD's recommended settings for Hitman: Blood Money.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 6000', 'minBuild': 598}, {'line': 'env.FEX_MULTIBLOCK = 0', 'minBuild': 630}], None, {'steamAppIDs': [6860], 'steamFolders': ['hitman blood money'], 'programs': [{'name': 'hitmanbloodmoney.exe'}]}, 5),
    'stalker-xray-engine': (4, ["# BCD's recommended settings for the S.T.A.L.K.E.R. games (X-Ray engine).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 630}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 4000', 'minBuild': 630}, {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_HLSL_FAIL_DUMP = 1', 'minBuild': 668}, {'line': 'env.MADEIRA_HLSL_LOOP_FALLBACK = 40', 'minBuild': 708}, {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}], None, {'steamAppIDs': [4500, 20510, 41700], 'steamFolders': ['stalker clear sky'], 'programs': [{'name': 'xrengine.exe'}]},
        2, ["# BCD's recommended settings for the S.T.A.L.K.E.R. games (X-Ray engine).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 630}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 4000', 'minBuild': 630}, {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_HLSL_FAIL_DUMP = 1', 'minBuild': 668}], None, {'steamAppIDs': [4500, 20510, 41700], 'steamFolders': ['stalker clear sky'], 'programs': [{'name': 'xrengine.exe'}]}, 9),
    'vampire-bloodlines': (2, ["# BCD's recommended settings for Vampire: The Masquerade - Bloodlines.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 626}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 626}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'programs': [{'name': 'vampire.exe', 'beside': 'launcher.dll'}]},
        1, ["# BCD's recommended settings for Vampire: The Masquerade - Bloodlines.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 626}, {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 626}], None, {'programs': [{'name': 'vampire.exe', 'beside': 'launcher.dll'}]}, 4),
    'tekken-7': (2, ["# BCD's recommended settings for TEKKEN 7.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_THREAD_FAULT_ISOLATE = GfeSDK.dll', 'minBuild': 630}, {'line': 'env.MADEIRA_WER = 1', 'minBuild': 708}], None, {'steamAppIDs': [389730], 'steamFolders': ['tekken 7'], 'programs': [{'name': 'tekken 7.exe'}, {'name': 'tekkengame-win64-shipping.exe'}]},
        1, ["# BCD's recommended settings for TEKKEN 7.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_THREAD_FAULT_ISOLATE = GfeSDK.dll', 'minBuild': 630}], None, {'steamAppIDs': [389730], 'steamFolders': ['tekken 7'], 'programs': [{'name': 'tekken 7.exe'}, {'name': 'tekkengame-win64-shipping.exe'}]}, 3),
    'cyberpunk-2077': (3, ["# BCD's recommended settings for Cyberpunk 2077.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_JUMBO_HALF = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_X64_NOCOPY_DATAIMP = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'oversize-reserve = 1', 'minBuild': 652}, {'line': 'oversize-reserve-min-mb = 16384', 'minBuild': 652}, {'line': 'oversize-reserve-eager = 1', 'minBuild': 652}, {'line': 'oversize-reserve-mb = 4096', 'minBuild': 652}], None, {'steamAppIDs': [1091500], 'steamFolders': ['cyberpunk 2077'], 'programs': [{'name': 'cyberpunk2077.exe'}, {'name': 'redprelauncher.exe'}]},
        2, ["# BCD's recommended settings for Cyberpunk 2077.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_JUMBO_HALF = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_X64_NOCOPY_DATAIMP = 1', 'minBuild': 626}], None, {'steamAppIDs': [1091500], 'steamFolders': ['cyberpunk 2077'], 'programs': [{'name': 'cyberpunk2077.exe'}]}, 6),
    'burnout-paradise': (3, ["# BCD's recommended settings for Burnout Paradise: The Ultimate Box.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_FEX_CPUID_CLASSIC = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}, {'line': 'env.MADEIRA_PAD_EARLY_SLOT = 1', 'minBuild': 630}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [24740], 'programs': [{'name': 'burnoutparadise.exe'}]},
        2, ["# BCD's recommended settings for Burnout Paradise: The Ultimate Box.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_FEX_CPUID_CLASSIC = 1', 'minBuild': 626}, {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}, {'line': 'env.MADEIRA_PAD_EARLY_SLOT = 1', 'minBuild': 630}], None, {'steamAppIDs': [24740], 'programs': [{'name': 'burnoutparadise.exe'}]}, 4),
    'saints-row-the-third': (2, ["# BCD's recommended settings for Saints Row: The Third.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}], None, {'steamAppIDs': [55230], 'steamFolders': ['saints row the third'], 'programs': [{'name': 'saintsrowthethird_dx11.exe'}]},
        1, ["# BCD's recommended settings for Saints Row: The Third.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}], None, {'steamAppIDs': [55230], 'steamFolders': ['saints row the third']}, 2),
    'sleeping-dogs-definitive-edition': (2, ["# BCD's recommended settings for Sleeping Dogs: Definitive Edition.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}], None, {'steamAppIDs': [307690], 'steamFolders': ['sleepingdogsdefinitiveedition'], 'programs': [{'name': 'sdhdship.exe'}]},
        1, ["# BCD's recommended settings for Sleeping Dogs: Definitive Edition.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}], None, {'steamAppIDs': [307690], 'steamFolders': ['sleepingdogsdefinitiveedition']}, 2),
    'call-of-duty-black-ops': (4, ["# BCD's recommended settings for Call of Duty: Black Ops.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}, {'line': 'gpu-card = nvidia-7900gs', 'minBuild': 632}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [42700], 'steamFolders': ['call of duty black ops'], 'programs': [{'name': 'blackops.exe'}]},
        2, ["# BCD's recommended settings for Call of Duty: Black Ops.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}, {'line': 'gpu-card = nvidia-7900gs', 'minBuild': 632}], None, {'steamAppIDs': [42700], 'steamFolders': ['call of duty black ops']}, 6),
    'the-binding-of-isaac-rebirth': (5, ["# BCD's recommended settings for The Binding of Isaac: Rebirth.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'gl-backend = zink', 'minBuild': 632}, {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_WOW_JUMBO_INSIDE = 2', 'minBuild': 668}, {'line': 'env.MADEIRA_WOW_ALLOC_INSIDE = 1', 'minBuild': 708}], None, {'steamAppIDs': [250900], 'steamFolders': ['the binding of isaac rebirth'], 'programs': [{'name': 'isaac-ng.exe'}]},
        3, ["# BCD's recommended settings for The Binding of Isaac: Rebirth.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'gl-backend = zink', 'minBuild': 632}, {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_WOW_JUMBO_INSIDE = 2', 'minBuild': 668}], None, {'steamAppIDs': [250900], 'steamFolders': ['the binding of isaac rebirth'], 'programs': [{'name': 'isaac-ng.exe'}]}, 9),
    'borderlands-2': (2, ["# BCD's recommended settings for Borderlands 2.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [49520], 'steamFolders': ['borderlands 2'], 'programs': [{'name': 'borderlands2.exe'}]},
        1, ["# BCD's recommended settings for Borderlands 2.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0'], None, {'steamAppIDs': [49520], 'steamFolders': ['borderlands 2'], 'programs': [{'name': 'borderlands2.exe'}]}, 4),
    'dark-souls-remastered': (2, ["# BCD's recommended settings for Dark Souls: Remastered.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_PAD_EARLY_SLOT = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_TOTAL_PHYS_MB = 8192', 'minBuild': 708}], None, {'steamAppIDs': [570940], 'steamFolders': ['dark souls remastered'], 'programs': [{'name': 'darksoulsremastered.exe'}]},
        1, ["# BCD's recommended settings for Dark Souls: Remastered.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576}, {'line': 'env.MADEIRA_PAD_EARLY_SLOT = 1', 'minBuild': 630}], None, {'steamAppIDs': [570940], 'steamFolders': ['dark souls remastered'], 'programs': [{'name': 'darksoulsremastered.exe'}]}, 5),
    'call-of-duty-world-at-war': (2, ["# BCD's recommended settings for Call of Duty: World at War.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FRAME_STATS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_PAUSE_IN_BACKGROUND = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 6000', 'minBuild': 630}, {'line': 'env.DXMT_D9_VB_RANGE = 1', 'minBuild': 710}], None, {'steamAppIDs': [10090], 'steamFolders': ['call of duty world at war'], 'programs': [{'name': 'codwaw.exe'}]},
        1, ["# BCD's recommended settings for Call of Duty: World at War.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FRAME_STATS = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_PAUSE_IN_BACKGROUND = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 6000', 'minBuild': 630}], None, {'steamAppIDs': [10090], 'steamFolders': ['call of duty world at war'], 'programs': [{'name': 'codwaw.exe'}]}, 5),
    'buckshot-roulette': (2, ["# BCD's recommended settings for Buckshot Roulette.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'gl-backend = zink', 'minBuild': 632}, {'line': 'env.MADEIRA_CHILD_ARGS = Buckshot Roulette.exe --rendering-driver opengl3', 'minBuild': 708}], None, {'steamFolders': ['buckshot roulette'], 'programs': [{'name': 'buckshot roulette.exe'}]},
        1, ["# BCD's recommended settings for Buckshot Roulette.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'gl-backend = zink', 'minBuild': 632}], None, {'steamFolders': ['buckshot roulette'], 'programs': [{'name': 'buckshot roulette.exe'}]}, 4),
    'the-elder-scrolls-iv-oblivion': (3, ["# BCD's recommended settings for The Elder Scrolls IV: Oblivion.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1', 'minBuild': 591}, {'line': 'env.MADEIRA_REG_TRACE = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_WIN_TEXT = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 6000', 'minBuild': 630}, {'line': 'env.MADEIRA_DINPUT_PAD = 1', 'minBuild': 708}], None, {'steamAppIDs': [22330], 'steamFolders': ['oblivion'], 'programs': [{'name': 'oblivion.exe'}, {'name': 'oblivionlauncher.exe'}]},
        2, ["# BCD's recommended settings for The Elder Scrolls IV: Oblivion.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1', 'minBuild': 591}, {'line': 'env.MADEIRA_REG_TRACE = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_WIN_TEXT = 1', 'minBuild': 624}, {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 630}, {'line': 'env.MADEIRA_FILE_TRACE_LIMIT = 6000', 'minBuild': 630}], None, {'steamAppIDs': [22330], 'steamFolders': ['oblivion'], 'programs': [{'name': 'oblivion.exe'}, {'name': 'oblivionlauncher.exe'}]}, 3),
    'need-for-speed-most-wanted-2012': (3, ["# BCD's recommended settings for Need for Speed: Most Wanted (2012).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', 'minBuild': 579, 'maxBuild': 651}, {'line': 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'minBuild': 652}, {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}], None, {'steamAppIDs': [1262560], 'steamFolders': ['need for speed(tm) most wanted'], 'programs': [{'name': 'nfs13.exe'}]},
        2, ["# BCD's recommended settings for Need for Speed: Most Wanted (2012).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', 'minBuild': 579, 'maxBuild': 651}, {'line': 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr', 'minBuild': 652}, {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}], None, {'steamAppIDs': [1262560], 'steamFolders': ['need for speed(tm) most wanted'], 'programs': [{'name': 'nfs13.exe'}]}, 3),
    'kof-xiv-steam': (2, ["# BCD's recommended settings for THE KING OF FIGHTERS XIV (Steam).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'gl-backend = zink', 'minBuild': 652}, {'line': 'env.MESA_GL_VERSION_OVERRIDE = 4.3', 'minBuild': 652}, {'line': 'env.MESA_GLSL_VERSION_OVERRIDE = 430', 'minBuild': 652}], None, {'steamAppIDs': [571260], 'steamFolders': ['the king of fighters xiv'], 'programs': [{'name': 'kofxiv.exe'}]},
        1, ["# BCD's recommended settings for THE KING OF FIGHTERS XIV (Steam).", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'gl-backend = zink', 'minBuild': 652}, {'line': 'env.MESA_GL_VERSION_OVERRIDE = 4.3', 'minBuild': 652}, {'line': 'env.MESA_GLSL_VERSION_OVERRIDE = 430', 'minBuild': 652}], None, {'steamAppIDs': [571260], 'steamFolders': ['the king of fighters xiv'], 'programs': [{'name': 'kofxiv.exe'}]}, 3),
    'day-of-the-tentacle-remastered': (2, ["# BCD's recommended settings for Day of the Tentacle Remastered.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink', 'env.MADEIRA_GUEST_LOG = all', {'line': 'env.WINEDEBUG = err+all,err-virtual,fixme-d3dcompiler,warn+wgl', 'minBuild': 624}], None, {'steamAppIDs': [388210], 'steamFolders': ['day of the tentacle remastered'], 'programs': [{'name': 'dott.exe'}]},
        1, ["# BCD's recommended settings for Day of the Tentacle Remastered.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink', 'env.MADEIRA_GUEST_LOG = all'], None, {'steamAppIDs': [388210], 'steamFolders': ['day of the tentacle remastered'], 'programs': [{'name': 'dott.exe'}]}, 3),
    'kingdom-come-deliverance-ii': (2, ["# BCD's recommended settings for Kingdom Come: Deliverance II.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', {'line': 'd3d12-pipeline-library = 1', 'minBuild': 576}], None, {'steamAppIDs': [1771300], 'steamFolders': ['kingdomcomedeliverance2'], 'programs': [{'name': 'kingdomcome.exe', 'beside': 'WHGameArm.dll'}]},
        1, ["# BCD's recommended settings for Kingdom Come: Deliverance II.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = rstrtmgr'], None, {'steamAppIDs': [1771300], 'steamFolders': ['kingdomcomedeliverance2'], 'programs': [{'name': 'kingdomcome.exe', 'beside': 'WHGameArm.dll'}]}, 3),
    'final-fantasy-xiii': (2, ["# BCD's recommended settings for FINAL FANTASY XIII.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.DXMT_MAX_VRAM_MB = 2048', 'minBuild': 668}, {'line': 'env.MADEIRA_D3D9_LAST = 1', 'minBuild': 597}, {'line': 'env.WINE_D3D_CONFIG = renderer=no3d,VideoMemorySize=2000', 'minBuild': 626}, {'line': 'env.WINEDEBUG = err+all,err-virtual,+dxdiag', 'minBuild': 626}], None, {'steamAppIDs': [292120], 'steamFolders': ['final fantasy xiii'], 'programs': [{'name': 'ffxiiiimg.exe'}]},
        1, ["# BCD's recommended settings for FINAL FANTASY XIII.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.DXMT_MAX_VRAM_MB = 2048', 'minBuild': 668}, {'line': 'env.MADEIRA_D3D9_LAST = 1', 'minBuild': 597}], None, {'steamAppIDs': [292120], 'steamFolders': ['final fantasy xiii'], 'programs': [{'name': 'ffxiiiimg.exe'}]}, 3),
    'hitman-world-of-assassination': (2, ["# BCD's recommended settings for HITMAN World of Assassination.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'oversize-reserve = 1', 'minBuild': 632}, {'line': 'oversize-reserve-virtual = 1', 'minBuild': 663}, {'line': 'd3d12-pipeline-library = 1', 'minBuild': 643}], None, {'steamAppIDs': [1659040], 'steamFolders': ['hitman 3', 'hitman world of assassination'], 'programs': [{'name': 'hitman3.exe'}]},
        1, ["# BCD's recommended settings for HITMAN World of Assassination.", "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'oversize-reserve = 1', 'minBuild': 632}, {'line': 'oversize-reserve-virtual = 1', 'minBuild': 663}], None, {'steamAppIDs': [1659040], 'steamFolders': ['hitman 3', 'hitman world of assassination'], 'programs': [{'name': 'hitman3.exe'}]}, 5),
}
for _id, (_ver, _cfg, _small, _match, _over, _ocfg, _osmall, _omatch, _notes) in CHANGED707.items():
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert (_r['version'], _r['config'], _r.get('smallRAMConfig'), _r['match']) == (_ver, _cfg, _small, _match), (_id, _r)
    _r['version'], _r['config'], _r['match'], _r['notes'] = _over, _ocfg, _omatch, _r['notes'][:-_notes]
    if _osmall is None: _r.pop('smallRAMConfig', None)
    else: _r['smallRAMConfig'] = _osmall
    presets[_id].update(version=_over, lines=[text(line) for line in _ocfg], small=[text(line) for line in _osmall or []],
                        line_builds=[builds(line) for line in _ocfg], small_builds=[builds(line) for line in _osmall or []], match=_omatch)
# ROUND707A-END
# Build 622 (owner, 2026-10-28): the heavy games BCD runs get a 30 FPS limit at first sight (the player can change it) and,
# as their last line from build 622 on, the one-time graphics tip before the first start (BCDGraphicsTip). Checked here;
# the line pins below are the lists before the tip.
HEAVY = ('rdr2-steam', 'rdr2-other', 'gta5e-steam', 'gta5e-other', 'gta5l-steam', 'gta5l-other', 'ghost-of-tsushima', 'god-of-war',
         'horizon-zero-dawn', 'horizon-forbidden-west', 'ratchet-clank-rift-apart', 'marvels-spider-man-remastered',
         'marvels-spider-man-2', 'marvels-spider-man-miles-morales', 'crysis-remastered', 'crysis-2-remastered', 'crysis-3-remastered',
         'batman-arkham-knight', 'reanimal',   # round 625 (owner's items 12 and 14): the same recipe, no forced resolution
         'ghpc',   # round 626 (agent T S6): the same recipe, plus the swap tier on small devices
         'clair-obscur-expedition-33',   # round 626 (agent C S2; HWMBZ2, Lumen and Nanite, ~10 FPS reported): the same recipe
         'the-last-of-us-part-1')   # v25 (owner 2026-11-14): the same tip and the 30 FPS start
for r in recs['rules']:
    tips = [line for line in r['config'] + r.get('smallRAMConfig', []) if 'low-graphics-tip' in (line if isinstance(line, str) else line['line'])]
    if r['id'] in HEAVY:
        assert tips == [{'line': 'low-graphics-tip = 1', 'minBuild': 622}] and r['config'][-1] == tips[0], (r['id'], tips)
        assert r['switches'].get('fpsMode') == 3, (r['id'], 'a heavy game starts at 30 FPS')
        assert presets[r['id']]['lines'][-1] == 'low-graphics-tip = 1' and presets[r['id']]['line_builds'][-1] == (622, 1000000000)
        presets[r['id']]['lines'].pop(); presets[r['id']]['line_builds'].pop()
    else:
        assert not tips, (r['id'], 'the graphics tip is the heavy games\' only')
# Build 665 (owner 2026-11-15: "adamın satırlarını koyalım direkt"): both RDR2 rows end with netheritenee's settings from a BCD 0.1.659
# fork, each from build 665, after build 634's lines and before the tip; the four lines they replace (replay-split, swap-min-mb,
# swap-images, mempool-mb) keep their old values up to build 664. Checked here and taken off.
R665 = ["env.MADEIRA_BG_QOS_DELAY_S = 1", "env.MADEIRA_PROBES = light", "env.MADEIRA_LEAN_DIAG = 1", "env.MADEIRA_ECO_NATIVE = 1",
        "env.MADEIRA_FEX_CALLRET_LEAN = 1", "mempool-mb = 16384", "env.MADEIRA_POOL_MARGIN_MB = 1024", "env.MADEIRA_POOL_MORE = 1",
        "env.MADEIRA_POOL_FEX = 1", "env.MADEIRA_POOL_MIN_KB = 64", "swap-min-mb = 8", "swap-images = 0", "heap-untracked = 1",
        "sampler-reduction = 3", "typed-view-unlocked = 1", "env.MADEIRA_D3D12_ONEPASS = 1", "async-submit = 1", "fence-early = 2",
        "f6-rar = 1", "rp-carry = 1", "rp-discard = 1", "replay-split = 0"]
for _id in ('rdr2-steam', 'rdr2-other'):
    _got = list(zip(presets[_id]['lines'][-len(R665):], presets[_id]['line_builds'][-len(R665):]))
    assert _got == [(l, (665, 1000000000)) for l in R665], (_id, _got)
    del presets[_id]['lines'][-len(R665):]
    del presets[_id]['line_builds'][-len(R665):]
    for _l in ('replay-split = 1', 'swap-min-mb = 1', 'swap-images = 1'):
        assert presets[_id]['line_builds'][presets[_id]['lines'].index(_l)] == (0, 664), (_id, _l)
    assert presets[_id]['line_builds'][presets[_id]['lines'].index('mempool-mb = 4096')] == (634, 664), _id
    presets[_id]['line_builds'][presets[_id]['lines'].index('mempool-mb = 4096')] = (634, 1000000000)   # build 634's pin below as it was
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_BG_QOS_DELAY_S' in json.dumps(r['config'])) == ['rdr2-other', 'rdr2-steam']
# Build 634 (the owner's RDR2 tests B1/B2, 2026-11-06: "Bu Red Dead Redemption 2 listesini de yeni haliyle sabitle"): both RDR2 rows end with
# helper memory for the game (mempool-mb = 4096) and Social Club's browser kept out of it (env.MADEIRA_DONOR_BROWSERS = 0), after round
# 631's lines and before the tip, from build 634 (no older build reads the list policy's new names). Checked here and taken off.
R634 = {'rdr2-steam': [('mempool-mb = 4096', 634), ('env.MADEIRA_DONOR_BROWSERS = 0', 634)],
        'rdr2-other': [('mempool-mb = 4096', 634), ('env.MADEIRA_DONOR_BROWSERS = 0', 634)]}
for _id, _want in R634.items():
    _got = list(zip(presets[_id]['lines'][-len(_want):], presets[_id]['line_builds'][-len(_want):]))
    assert _got == [(l, (b, 1000000000)) for l, b in _want], (_id, _got)
    del presets[_id]['lines'][-len(_want):]
    del presets[_id]['line_builds'][-len(_want):]
# The Last of Us Part I v13 (build 646) carries mempool-mb = 4096 too: the owner's line of 2026-11-08 19:59, checked with its list below.
for _key, _want in (('mempool-mb', ['enshrouded', 'rdr2-other', 'rdr2-steam', 'the-last-of-us-part-1']), ('MADEIRA_DONOR_BROWSERS', ['rdr2-other', 'rdr2-steam'])):   # round 668: Enshrouded's 2048 (bcd-games #57)
    _rows = sorted(r['id'] for r in recs['rules'] if _key in json.dumps(r['config']))
    assert _rows == _want, (_key, _rows)
# Round 631 (Rockstar after the 2026-11-03 Launcher/Social Club update; agents R1, R3, round 630 R S1/S8 and the owner's decisions of
# 2026-11-04): these rows end with the round's lines, after the launcher's tbs and before the tip. Checked here and taken off, so
# the pins below are the lists before round 631.
_LAZY, _TLS = ('env.MADEIRA_POOL_LAZY_WINDOWS = 1', 630), ('env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 580)
_CALLRET, _A1G, _CAP = ('env.MADEIRA_FEX_CALLRET_RESERVE_KB = 64', 631), ('env.MADEIRA_SC_ALIGN1G = 1', 631), ('totalphys-cap = 8191', 631)
R631 = {
    'rdr2-steam': [_LAZY, _TLS, _CAP],
    'rdr2-other': [_LAZY, _TLS, _CAP, ('env.MADEIRA_STEAM_IDENTITY = none', 624), ('env.BCD_EPIC_HOST_START = 1', 598)],
    'gta5e-steam': [_LAZY, _TLS, _CALLRET], 'gta5e-other': [_LAZY, _TLS, _CALLRET],
    'gta5l-steam': [_LAZY, _TLS, _CALLRET], 'gta5l-other': [_LAZY, _TLS, _CALLRET],
    'gta4-steam': [_LAZY, _A1G], 'rdr1-steam': [_LAZY],
}
for _id, _want in R631.items():
    _got = list(zip(presets[_id]['lines'][-len(_want):], presets[_id]['line_builds'][-len(_want):]))
    assert _got == [(l, (b, 1000000000)) for l, b in _want], (_id, _got)
    del presets[_id]['lines'][-len(_want):]
    del presets[_id]['line_builds'][-len(_want):]
for _key in ('MADEIRA_POOL_LAZY_WINDOWS', 'MADEIRA_FEX_CALLRET_RESERVE_KB', 'MADEIRA_SC_ALIGN1G', 'totalphys-cap'):
    _rows = sorted(r['id'] for r in recs['rules'] if _key in json.dumps(r['config']))
    # night round 2026-11-11: L.A. Noire (new) and Max Payne 3 (v3) carry the helper-memory window line too (agent R1 S9, S13)
    # round 668 (T1 S2, G2 S9): Far Cry 3 (Steam) v4 carries the call-ret line too
    _NIGHT = {'MADEIRA_POOL_LAZY_WINDOWS': ['la-noire-steam', 'max-payne-3'], 'MADEIRA_FEX_CALLRET_RESERVE_KB': ['far-cry-3']}.get(_key, [])
    assert _rows == sorted([i for i, w in R631.items() if any(_key in l for l, _ in w)] + _NIGHT), (_key, _rows)
assert 'ConfigOption(key: "low-graphics-tip"' in catalog and '"Windows, display & input"' in catalog.split('ConfigOption(key: "low-graphics-tip"')[1].split('\n')[0]
assert 'static let key = "low-graphics-tip"' in apply_src and 'enum BCDGraphicsTip' in apply_src
# The tip comes before the start: every start of BCD's interface goes through begin(), the front end shows it, OK starts the game.
_live = (app / 'BCDLiveStore.swift').read_text()
_front = (app / 'BCDLiveFrontEnd.swift').read_text()
_start = _live[_live.index('    private func start(_ game: BCDGame) {'):_live.index('    /// A start: a heavy game\'s one-time graphics tip first')]
# round 632: itch.io's and EA's starts (itchPlayEntry, eaPlayEntry) go through begin() too, as GOG's and Epic's (check-bcd-live.py names each)
# Porthole port, item 13: the experimental Amazon Games store's (amazonPlayEntry) too: seven
assert _start.count('begin(entry, launch)') == 7 and 'launch(entry)' not in _start.replace('begin(entry, launch)', ''), _start
assert 'if BCDGraphicsTip.due(entry) {' in _live and 'BCDGraphicsTip.markShown(entry)' in _live and 'launch?(entry)' in _live
assert '.alert(BCDGraphicsTip.title, isPresented:' in _front and 'Button("OK") { live.graphicsTipAnswered() }' in _front
assert 'Very Low' in apply_src and 'AMD FSR' in apply_src and 'set it to Performance.' in apply_src and '30 FPS' in apply_src
assert list(presets) == ['rdr2-steam', 'rdr2-other', 'gta5e-steam', 'gta5e-other', 'gta5l-steam', 'gta5l-other', 'ghost-of-tsushima', 'god-of-war',
                         'horizon-zero-dawn', 'horizon-forbidden-west', 'ratchet-clank-rift-apart', 'crysis-remastered',
                         'crysis-2-remastered', 'crysis-3-remastered', 'msfs-2024', 'counter-strike-2', 'warcraft-2-bne',
                         'breakneck', 'spelunky-2', 'albion-online', 'megabonk', 'no-im-not-a-human', 'over-the-hill', 'fort-solis', 'dragon-ball-sparking-zero', 'final-fantasy-vii-steam', 'messiah',   # round 630
                         'animal-well', 'hogwarts-legacy', 'metal-gear-solid-v', 'stellar-blade-demo', 'star-wars-galactic-racer', 'minecraft-dungeons-2', 'denshattack', 'final-fantasy-resonance-demo', 'no-rest-for-the-wicked', 'quaver', 'dying-light', 'beamng-drive', 'monster-hunter-stories-3-trial', 'pwaat', 'lego-party', '1000xresist', 'american-truck-simulator', 'marvels-spider-man-miles-morales', 'diablo-ii-resurrected', 'clair-obscur-expedition-33', 'gta4-steam', 'gtasa-de-steam', 'unrailed-2-back-on-track', 'resident-evil-2', 'resident-evil-7', 'blazblue-entropy-effect', 'dark-souls-iii', 'marvels-spider-man-remastered', 'marvels-spider-man-2', 'raidou-remastered', 'yakuza-like-a-dragon', 'batman-arkham-asylum-goty', 'batman-arkham-city-goty', 'metal-gear-solid-peace-walker', 'lonely-mountains-snow-riders', 'trails-in-the-sky-1st-chapter', 'subnautica-2', 'rdr1-steam', 'resident-evil-requiem', 'resident-evil-requiem-demo', 'resident-evil-6', 'resident-evil-revelations-2',
                         'bioshock-infinite-epic', 'danganronpa-trigger-happy-havoc', 'life-is-strange-remastered', 'life-is-strange-2', 'project-zomboid', 'spiderheck', 'rounds', 'plateup', 'final-fantasy-tactics-ivalice-chronicles', 'age-of-empires-ii-hd', 'fallout-new-vegas', 'digimon-story-cyber-sleuth', 'final-fantasy-xv-demo', 'borderlands-3', 'zenless-zone-zero', 'jetboard-joust', 'sword-and-fairy-3', 'dead-as-disco', 'tung', 'darksiders-ii-deathinitive', 'nfs-most-wanted', 'nfs-underground-2', 'sekiro-shadows-die-twice', 'mudrunner', 'indivisible', 'terraria', 'risk-of-rain-2', 'jackal', 'stardew-valley', 'counter-strike-source', 'chuchel', 'botanicula', 'fallout-4', 'skyrim-special-edition', 'lego-batman-the-videogame', 'silent-hunter-3', 'just-cause-3', 'glyphica-typing-survival', 'grand-theft-auto-iii', 'postal-2', 'hotline-miami', 'max-payne-2', 'pico-park', 'dont-starve-together', 'a-hat-in-time', 'the-adventures-of-elliot', 'forza-horizon-4', 'tiny-tinas-wonderlands', 'far-cry-3', 'barotrauma', 'slay-the-spire-2', 'resident-evil-3', 'marvel-cosmic-invasion', 'vampire-crawlers', 'fumes', 'haste', 'big-walk', 'ball-x-pit', 'just-volleyball-demo', 'farming-simulator-22-epic', 'max-payne-3', 'f1-2020', 'need-for-speed-the-run', 'bloons-td-6',
                         'control', 'no-more-room-in-hell', 'red-faction', 'from-the-darkness', 'metal-gear-solid-4-master-collection', 'mycopunk', 'arctic-awakening', 'supermarket-together', 'robocop-rogue-city', 'blasphemous', 'nwjs-game-exe', 'kerbal-space-program', 'mafia-2', 'fallout-3', 'overlord-ii', 'rise-of-the-tomb-raider', 'lucieneslife', 'ubisoft-connect', 'unreal-gold', 'repo', 'osu', 'outlast', 'satisfactory', 'the-witcher-3', 'yakuza-6-the-song-of-life', 'euro-truck-simulator-2', 'gal-gun-2', 'hello-neighbor', 'borderlands-goty-enhanced', 'dead-space-2023', 'schedule-i', 'dokimon-quest', 'sonic-adventure-dx', 'requiem-avenging-angel', 'friends-vs-friends', 'fallout-4-other', 'skyrim-special-edition-other', 'wrc-9', 'doki-doki-literature-club',   # round 624
                         'outlast-2', 'batman-arkham-knight', 'dead-rising', 'reanimal', 'pragmata', 'what-lies-in-the-multiverse', 'muv-luv-photonflowers',   # round 625
                         'nioh-2', 'ghpc', 'murder-miners', 'crosscode', 'dead-island-definitive', 'football-manager-27', 'dead-or-alive-6', 'fifa-22', 'darksiders-warmastered-edition', 'grandchase', 'rotfront', 'bioshock', 'aliens-colonial-marines', 'hitman-blood-money', 'hitman-contracts', 'guacamelee-gold', 'nfs-porsche-unleashed', 'resident-evil-5', 'stalker-xray-engine', 'tales-of-zestiria', 'the-witcher-enhanced-edition', 'cult-of-the-lamb', 'baldurs-gate-3', 'vampire-bloodlines', 'goldsrc-hl-exe', 'arcade-paradise', 'toem', 'bendy-and-the-ink-machine', 'shroom-and-gloom', 'peak', 'tekken-7', 'call-of-duty-modern-warfare-2-2009', 'cyberpunk-2077', 'deadlock',
                         'power-drill-massacre', 'hellblade-senuas-sacrifice', 'valheim', 'overcooked-2',
                         'oxygen-not-included', 'caravan-sandwitch', 'dragon-age-origins', 'reskate', 'haak',
                         'bioshock-remastered-epic', 'hollow-knight-silksong', 'hollow-knight',   # round 626
                         'burnout-paradise',   # round 626 G1 S7 (7MSNGW)
                         'poppy-playtime',   # round 626 A2 S7 (6DS3FK)
                         'dark-souls-ptde', 'saints-row-the-third', 'sleeping-dogs-definitive-edition', 'call-of-duty-black-ops',   # round 626 A1 S7
                         'the-wolf-among-us-remastered', 'sable', 'the-darkside-detective-2',   # round 630 T2 S14, S10
                         'payday-2',   # round 630 G2 S6
                         'halo-the-master-chief-collection', 'football-manager-26',   # round 630 Discord (agent D S2, S7)
                         'the-binding-of-isaac-rebirth', 'mewgenics', 'doom-3-bfg-edition', 'darkest-dungeon', 'battle-brothers', 'balatro',   # build 632: gl-backend (OpenGL)
                         'borderlands-2', 'the-escapists-2', 'dark-souls-remastered',   # round 632 (the Steam CEG fix; D1.8, D1.9, D1.5)
                         'the-last-of-us-part-1',   # round 634 (the sixteen 512 GB reservations; tlou1-2026-11-06)
                         'slime-rancher-2',   # 2026-11-08 (a tester's wintypes.dll copy; Discord)
                         'far-cry-4',   # build 652 (Ubisoft Connect's games)
                         'trackmania',   # build 666 (pull request #55; minBuild 666)
                         'dying-light-the-beast', 'eslabong', 'find-the-needle-demo', 'fifa-23', 'grand-theft-auto-vice-city', 'la-noire-steam',
                         'call-of-duty-world-at-war', 'dishonored', 'buckshot-roulette', 'arctic-drive-demo', 'brotato', 'quake-ii', 'resonance', 'replaced',
                         'need-for-speed-shift', 'bulletstorm', 'doom-64', 'deponia-the-complete-journey', 'sc-jogos-barro-gt', 'angry-birds', 'into-the-breach',
                         'freshwomen-season-1', 'gp-bikes', 'polybius', 'noita', 'battlefield-1942', 'mafia-classic', 'killer-instinct', 'the-witcher-2',
                         'the-elder-scrolls-iv-oblivion', 'astro-tripper', 'baba-is-you', 'fear-and-hunger-2-termina', 'hearts-of-iron-iv', 'inscryption',
                         'half-sword-demo', 'sonic-generations', 'yakuza-kiwami-3-dark-ties', 'call-of-duty-infinite-warfare', 'call-of-duty-modern-warfare-4',
                         'bluefield', 'assassins-creed-brotherhood', 'metaphor-refantazio', 'prince-of-persia-the-lost-crown', 'football-manager-other', 'mirrors-edge',
                         'need-for-speed-most-wanted-2012', 'crash-bandicoot-n-sane-trilogy', 'dark-deception-chapter-1', 'far-cry-3-folder', 'far-cry-4-folder',
                         'kof-xiv-steam', 'dmc-devil-may-cry',   # night round 2026-11-11 (the new rows, in the list's order)
                         'football-manager-2020', 'momo-game', 'watch-dogs', 'assassins-creed-black-flag-resynced', 'dragon-ball-fighterz',   # night round 2026-11-11, second part (rows that name an opt-in DLL W-OPTIN adds)
                         'firewatch',   # round 660 (M044: smallRAMConfig only, minBuild 660; pinned below)
                         'final-fantasy-resonance', 'bugsnax', 'fernbus-simulator',   # round 660 (M065, M113, M122: minBuild 660; pinned below)
                         'unreal-tournament-goty',   # round 660 (M077: the x86 fault dump only, minBuild 660; pinned below)
                         'state-of-decay-year-one', 'wreckfest',   # round 660 (M068, M078: minBuild 660; pinned below)
                         'anodyne', 'day-of-the-tentacle-remastered',   # round 660 (M057, M062: minBuild 660; pinned below)
                         'hitman-2016', 'metal-gear-solid-2-mc',   # round 660 (M038, M047: minBuild 660; pinned below)
                         'demons-tilt', 'operator',   # round 660 (M027, M028: minBuild 660; pinned below)
                         'planet-zoo-2', 'planet-coaster-2', 'onimusha-way-of-the-sword',   # round 660 (M020, M019: minBuild 660; pinned below)
                         'meccha-chameleon',   # round 660 (M017: combase for the UE5 loading thread, minBuild 660; pinned below)
                         'kingdom-come-deliverance-ii',   # round 660 (M015: the game DLL's RstrtMgr import, minBuild 660; pinned below)
                         'lego-city-undercover',   # round 660 (LEGO City Undercover: d3d11-src.dll with the layer-format fix, minBuild 660; pinned below)
                         'persona-3-reload',   # 2026-11-14, build 660 (upstream Madeira #568; pinned below with the night round's new rows)
                         'skate2-pc',   # round 663 (item 7c: BCD's dxcompiler.dll for wgpu's Direct3D 12 shaders, minBuild 663; pinned below)
                         'final-fantasy-xiii', 'one-more-lawn', 'enshrouded', 'the-sims-legacy-collection',
                         'baldurs-gate-ii-enhanced-edition', 'days-gone', 'darwins-paradox', 'game-of-thrones-kingsroad',
                         'nora-to-koujo-to-noraneko-heart', 'the-coffin-of-andy-and-leyley', 'brawlhalla', 'ground-branch', 'x-plane-12',   # round 668 (pinned below: NEW668)
                         'the-plucky-squire', 'hitman-world-of-assassination', 'alice-madness-returns', 'dead-rising-2', 'catmailco',
                         'legacy-of-kain-soul-reaver-1-2-remastered', 'sleeping-dogs-2012', 'jurassic-world-evolution',   # round 669 (pinned below: NEW669)
                         'digimon-story-time-stranger', 'dumpster-gang', 'outrun-2006-coast-2-coast', 'one-piece-pirate-warriors-3',   # round 669, agent D
                         'disney-speedstorm', 'devil-may-cry-hd-collection',   # round 677 (pinned below: NEW677)
                         'persona-5-royal', 'the-phantom', 'car-for-sale-simulator-2023', 'tears-of-metal', 'turbodismount2',
                         'mega-man-battle-network-legacy-collection-vol-1', 'far-cry-primal', 'demon-slayer-hinokami-chronicles-2',   # round 677 (S1)
                         'slime-rancher', 'snapshot', 'the-long-dark', 'windbound-epic',   # round 677 (G4)
                         'frostpunk-epic', 'assassins-creed-mirage',   # round 677 (G2)
                         'thief-deadly-shadows',   # round 677 (A1)
                         'nunholy',   # round 677 (G3 S1; taken out with the MIP_CLAMP_AUTO = 2 rows below)
                         'battlefield-4', 'mass-effect-andromeda', 'need-for-speed-2015', 'need-for-speed-heat', 'star-wars-jedi-fallen-order',
                         'the-sims-4', 'mass-effect-legendary-edition', 'unravel', 'vrchat', 'dont-starve', 'echo-weaver', 'pes-2021', 'naruto-ultimate-ninja-storm',
                         'dragonsword-awakening', 'ultimate-marvel-vs-capcom-3', 'batman-arkham-asylum-epic', 'detroit-become-human', 'metro-exodus-enhanced-edition',
                         'bright-memory-infinite', 'resident-evil-4-2023', 'shadow-of-the-tomb-raider', 'little-nightmares', 'cryptid-park',
                         'old-school-runescape', 'slow-roads', 'underkeep', 'we-steal-from-old-people', 'fields-of-mistria', 'bloodborne-launcher',
                         'half-life-2', 'resident-evil-4-2005', 'alan-wake', 'blur', 'ultra-street-fighter-iv', 'mount-and-blade-warband',
                         'team-fortress-2', 'garrys-mod', 'left-4-dead-2', 'half-life-2-deathmatch', 'call-of-duty-modern-warfare-3', 'skyrim-2011',
                         'splinter-cell-double-agent', 'teardown', 'dead-space-2', 'crysis', 'kingdom-come-deliverance', 'grim-dawn', 'little-nightmares-enhanced',
                         'neon-abyss',   # round 707 .. round 714 (pinned below: NEW707)
                         'standard'], list(presets)
# ROUND707B-BEGIN (generated from the list before and after round 707: lead-scratch gen707test.py)
# Round 707 (owner 2026-11-22, "hepsi uygun"): the new rows, pinned and peeled off as the rounds before did.
NEW707 = {
    'battlefield-4': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1238860], 'steamFolders': ['battlefield 4']}, [], []),
    'mass-effect-andromeda': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1238000], 'steamFolders': ['mass effect andromeda']}, [], []),
    'need-for-speed-2015': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1262540], 'steamFolders': ['need for speed']}, [], []),
    'need-for-speed-heat': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1222680]}, [], []),
    'star-wars-jedi-fallen-order': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1172380], 'steamFolders': ['jedi fallen order']}, [], []),
    'the-sims-4': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1222670], 'steamFolders': ['the sims 4']}, [], []),
    'mass-effect-legendary-edition': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1328670], 'steamFolders': ['mass effect legendary edition']}, [], []),
    'unravel': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], {'steamAppIDs': [1225560], 'steamFolders': ['unravel']}, [], []),
    'vrchat': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DOCK_GAME_SCM = 1'], [(0, 1000000000), (576, 1000000000)], {'steamAppIDs': [438100], 'steamFolders': ['vrchat']}, [], []),
    'dont-starve': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9 = emulated'], [(0, 1000000000), (598, 1000000000)], {'steamAppIDs': [219740], 'programs': [{'name': 'dontstarve_steam.exe'}]}, [], []),
    'echo-weaver': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 1500'], [(0, 1000000000), (598, 1000000000), (598, 1000000000)], {'programs': [{'name': 'echo weaver.exe'}]}, [], []),
    'pes-2021': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = dxdiagn,ddraw'], [(0, 1000000000), (652, 1000000000)], {'programs': [{'name': 'pes2021.exe'}]}, [], []),
    'naruto-ultimate-ninja-storm': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DINPUT_PAD = 1'], [(0, 1000000000), (708, 1000000000)], {'steamAppIDs': [495140], 'programs': [{'name': 'nsuns1.exe'}]}, [], []),
    'dragonsword-awakening': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'typed-view-shadow = 1', 'typed-view-align = 4', 'view-census = 1'], [(0, 1000000000), (0, 1000000000), (0, 1000000000), (0, 1000000000)], {'steamAppIDs': [4570720], 'steamFolders': ['dragonsword  awakening'], 'programs': [{'name': 'dsclient-win64-shipping.exe'}, {'name': 'dsclient.exe'}]}, [], []),
    'ultimate-marvel-vs-capcom-3': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9_X64 = dxmt'], [(0, 1000000000), (595, 1000000000)], {'steamAppIDs': [357190], 'steamFolders': ['ultimate marvel vs. capcom 3'], 'programs': [{'name': 'umvc3.exe'}]}, [], []),
    'batman-arkham-asylum-epic': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_SPAWN_SWAP = BmLauncher.exe=ShippingPC-BmGame.exe'], [(0, 1000000000), (598, 1000000000)], {'programs': [{'name': 'batman.exe', 'steam': False, 'beside': 'ShippingPC-BmGame.exe'}, {'name': 'bmlauncher.exe', 'steam': False, 'beside': 'ShippingPC-BmGame.exe'}]}, [], []),
    'detroit-become-human': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'vulkan = kosmickrisp', 'env.MADEIRA_GUEST_LOG_LIMIT = 4000', 'env.MADEIRA_X86_FAULT_DUMP = 1'], [(0, 1000000000), (668, 1000000000), (598, 1000000000), (598, 1000000000)], {'steamAppIDs': [1222140, 1224230], 'steamFolders': ['detroit become human', 'detroit become human demo'], 'programs': [{'name': 'detroitbecomehuman.exe'}]}, [], []),
    'metro-exodus-enhanced-edition': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'd3d12-fl-12-1 = 1', 'd3d12-raytracing-tier = 10'], [(0, 1000000000), (540, 1000000000), (540, 1000000000)], {'steamAppIDs': [1449560], 'steamFolders': ['metro exodus enhanced edition']}, [], []),
    'bright-memory-infinite': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = mfplay'], [(0, 1000000000), (652, 1000000000)], {'steamAppIDs': [1178830], 'steamFolders': ['brightmemoryinfinite'], 'programs': [{'name': 'brightmemoryinfinite-win64-shipping.exe'}]}, [], []),
    'resident-evil-4-2023': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_KMT_ADAPTER = 1'], [(0, 1000000000), (598, 1000000000)], {'steamAppIDs': [2050650], 'steamFolders': ['resident evil 4  biohazard re4'], 'programs': [{'name': 're4.exe'}]}, [], []),
    'shadow-of-the-tomb-raider': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 2000'], [(0, 1000000000), (630, 1000000000), (630, 1000000000)], {'steamAppIDs': [750920], 'steamFolders': ['shadow of the tomb raider'], 'programs': [{'name': 'sottr.exe'}]}, [], []),
    'little-nightmares': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WER = 1'], [(0, 1000000000), (708, 1000000000)], {'steamAppIDs': [424840], 'steamFolders': ['little nightmares'], 'programs': [{'name': 'littlenightmares.exe'}]}, [], []),
    'cryptid-park': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (575, 1000000000)], {'programs': [{'name': 'cryptid park.exe'}]}, [], []),
    'old-school-runescape': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], {'steamAppIDs': [1343370], 'steamFolders': ['old school runescape'], 'programs': [{'name': 'osclient.exe'}]}, [], []),
    'slow-roads': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'oversize-reserve = 1', 'oversize-reserve-min-mb = 65000', 'env.MADEIRA_JUMBO_HALF = 2'], [(0, 1000000000), (652, 1000000000), (652, 1000000000), (652, 1000000000)], {'steamAppIDs': [3431300], 'steamFolders': ['slow roads'], 'programs': [{'name': 'slowroads.exe'}]}, [], []),
    'underkeep': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], {'programs': [{'name': 'underkeep.exe'}]}, [], []),
    'we-steal-from-old-people': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DOTNET_GCRegionRange = 400000000', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800'], [(0, 1000000000), (579, 1000000000), (598, 1000000000), (598, 1000000000)], {'steamAppIDs': [5051080], 'steamFolders': ['we steal from old people the game'], 'programs': [{'name': 'westealfromoldpeople.exe'}]}, [], []),
    'fields-of-mistria': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], {'steamAppIDs': [2142790], 'steamFolders': ['fields of mistria'], 'programs': [{'name': 'fieldsofmistria.exe'}]}, [], []),
    'bloodborne-launcher': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = icuuc,icuin'], [(0, 1000000000), (708, 1000000000)], {'programs': [{'name': 'bloodborne.exe'}, {'name': 'play bloodborne.exe'}]}, [], []),
    'half-life-2': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_GUARD_NEIGHBOUR_PASS = 1', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (708, 1000000000), (710, 1000000000)], {'steamAppIDs': [220], 'steamFolders': ['half-life 2'], 'programs': [{'name': 'hl2.exe', 'steam': False}]}, [], []),
    'resident-evil-4-2005': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamAppIDs': [254700], 'steamFolders': ['resident evil 4'], 'programs': [{'name': 'bio4.exe'}]}, [], []),
    'alan-wake': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['alan wake'], 'programs': [{'name': 'alanwake.exe'}]}, [], []),
    'blur': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'programs': [{'name': 'blur.exe'}]}, [], []),
    'ultra-street-fighter-iv': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'programs': [{'name': 'ssfiv.exe'}]}, [], []),
    'mount-and-blade-warband': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['mountblade warband'], 'programs': [{'name': 'mb_warband.exe'}]}, [], []),
    'team-fortress-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['team fortress 2'], 'programs': [{'name': 'tf_win64.exe'}]}, [], []),
    'garrys-mod': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['garrysmod'], 'programs': [{'name': 'gmod.exe'}]}, [], []),
    'left-4-dead-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['left 4 dead 2'], 'programs': [{'name': 'left4dead2.exe'}]}, [], []),
    'half-life-2-deathmatch': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['half-life 2 deathmatch'], 'programs': [{'name': 'hl2mp_win64.exe'}]}, [], []),
    'call-of-duty-modern-warfare-3': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['call of duty modern warfare 3'], 'programs': [{'name': 'iw5sp.exe'}]}, [], []),
    'skyrim-2011': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['skyrim'], 'programs': [{'name': 'tesv.exe'}]}, [], []),
    'splinter-cell-double-agent': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_D9_VB_RANGE = 1'], [(0, 1000000000), (710, 1000000000)], {'steamFolders': ['splinter cell - double agent'], 'programs': [{'name': 'splintercell4.exe'}]}, [], []),
    'teardown': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'indirect-expand = 1'], [(0, 1000000000), (712, 1000000000)], {'steamAppIDs': [1167630], 'steamFolders': ['teardown'], 'programs': [{'name': 'teardown.exe'}]}, [], []),
    'dead-space-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.FEX_X87REDUCEDPRECISION = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1'], [(0, 1000000000), (580, 1000000000), (630, 1000000000)], {'steamAppIDs': [47780], 'steamFolders': ['dead space 2'], 'programs': [{'name': 'deadspace2.exe'}]}, [], []),
    'crysis': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0'], [(0, 1000000000)], {'steamAppIDs': [17300], 'steamFolders': ['crysis'], 'programs': [{'name': 'crysis.exe', 'beside': 'CrySystem.dll'}]}, [], []),
    'kingdom-come-deliverance': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0'], [(0, 1000000000)], {'steamAppIDs': [379430], 'steamFolders': ['kingdomcome'], 'programs': [{'name': 'kingdomcome.exe', 'beside': 'WHGame.dll'}]}, ['swap-mb = 3072', 'swap-mode = 2', 'swap-min-mb = 1'], [(600, 1000000000), (600, 1000000000), (600, 1000000000)]),
    'grim-dawn': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 1500'], [(0, 1000000000), (630, 1000000000), (598, 1000000000), (598, 1000000000)], {'steamAppIDs': [219990], 'steamFolders': ['grim dawn'], 'programs': [{'name': 'grim dawn.exe'}]}, [], []),
    'little-nightmares-enhanced': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'd3d12-bc-decode = 1'], [(0, 1000000000), (632, 1000000000)], {'programs': [{'name': 'little_nightmares_enhanced.exe'}, {'name': 'atlas-win64-shipping.exe'}]}, ['vram-mb = 512', 'pool = 512', 'pool-split = 1', 'swap-images = 1', 'swap-mb = 8192', 'swap-mode = 2', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_SWAP_MIN_KB = 64'], [(715, 1000000000), (715, 1000000000), (715, 1000000000), (715, 1000000000), (715, 1000000000), (715, 1000000000), (715, 1000000000), (715, 1000000000)]),
    'neon-abyss': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 1500'], [(0, 1000000000), (598, 1000000000), (598, 1000000000)], {'programs': [{'name': 'neonabyss.exe'}]}, [], []),
}
for _id, (_ver, _lines, _builds, _match, _small, _sbuilds) in NEW707.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and _p['small'] == _small, (_id, _p)
    assert _p.get('small_builds', []) == _sbuilds or not _small, (_id, _p)
    assert _p['match'] == _match and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]
# ROUND707B-END

# Round 669 (2026-11-17): the rows that got a line this round, taken back first (rounds stack: the newest comes off first), and the new rows,
# pinned whole and taken out. Yakuza: Like a Dragon's v3 is its AVX switch (LAD-1).
ROUND669 = {
    'hogwarts-legacy': (3, [('env.MADEIRA_X64_IMAGE_NOCOPY = 1', 576, 1000000000), ('pool-split = 1', 0, 1000000000),
                            ('env.MADEIRA_X86_FAULT_DUMP = 1', 598, 1000000000)]),   # A S11
    'star-wars-galactic-racer': (3, [('env.MADEIRA_X86_FAULT_DUMP = 1', 598, 1000000000)]),   # A S2
    'persona-3-reload': (3, [('env.MADEIRA_POOL_HEAD_RESERVE_MB = 128', 576, 1000000000)]),   # C P3R-1
    'marvels-spider-man-remastered': (4, [('env.MADEIRA_CAGE_RELEASE = 1', 650, 1000000000)]),   # C SPM-1
    'the-wolf-among-us-remastered': (None, [('dxmt = d3d11.mipClampBC=1', 577, 1000000000)]),   # C WOLF-1
    'unrailed-2-back-on-track': (2, [('gl-backend = zink', 632, 1000000000), ('env.MADEIRA_GUEST_LOG = all', 626, 1000000000),
                                     ('env.MADEIRA_GUEST_LOG_LIMIT = 800', 626, 1000000000)]),   # B S3
    'doki-doki-literature-club': (2, [('env.MADEIRA_IMPORT_APPDIR = 1', 669, 1000000000)]),   # B S7
    'gta4-steam': (9, [('env.MADEIRA_WOW_HOLD_FOR_GAME = 1', 669, 1000000000)]),   # 669: older builds' policy lacks the name   # E S1 (R7JQMP): the held window for the game's own folder
}
for _id, (_ver, _add) in ROUND669.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    _ver = _ver or _r['version']
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _add:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if (text(c), *builds(c)) == (_line, _lo, _hi)]
        assert len(_ri) == 1, (_id, _line)
        del _r['config'][_ri[0]]
    _p['version'] = _r['version'] = _ver - 1
_lad = presets['yakuza-like-a-dragon']
_lad_r = next(r for r in recs['rules'] if r['id'] == 'yakuza-like-a-dragon')
assert _lad['version'] == 3 and _lad_r['switches'] == {'avx': True} and _lad['switches'] == 'avx: true', (_lad['switches'], _lad_r.get('switches'))
del _lad_r['switches']
_lad['switches'] = ''
_lad['version'] = _lad_r['version'] = 2
NEW669 = {
    'the-plucky-squire': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_OPTIN_DLLS = mfplay'],
        [(0, 1000000000), (576, 1000000000), (652, 1000000000)],
        {'steamAppIDs': [1627570], 'steamFolders': ['the plucky squire'], 'programs': [{'name': 'storybook-win64-shipping.exe'}]}),
    'hitman-world-of-assassination': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'oversize-reserve = 1', 'oversize-reserve-virtual = 1'],
        [(0, 1000000000), (632, 1000000000), (663, 1000000000)],
        {'steamAppIDs': [1659040], 'steamFolders': ['hitman 3', 'hitman world of assassination'], 'programs': [{'name': 'hitman3.exe'}]}),
    'alice-madness-returns': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_GUEST_LOG = all',
                                  'env.MADEIRA_GUEST_LOG_LIMIT = 800'], [(0, 1000000000), (598, 1000000000), (630, 1000000000), (630, 1000000000)],
        {'steamAppIDs': [19680], 'steamFolders': ['alice madness returns'], 'programs': [{'name': 'alicemadnessreturns.exe'}]}),
    'dead-rising-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 6000'],
        [(0, 1000000000), (598, 1000000000), (598, 1000000000), (630, 1000000000)],
        {'steamAppIDs': [45740], 'steamFolders': ['dead rising 2'], 'programs': [{'name': 'deadrising2.exe'}]}),
    'catmailco': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [4380490], 'steamFolders': ['catmailco'], 'programs': [{'name': 'catmailco.exe'}]}),
    'legacy-of-kain-soul-reaver-1-2-remastered': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)],
        {'steamAppIDs': [2521380], 'steamFolders': ['soul reaver i-ii'], 'programs': [{'name': 'srx.exe'}]}),
    'sleeping-dogs-2012': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1'], [(0, 1000000000), (669, 1000000000)],
        {'programs': [{'name': 'hkship.exe'}]}),
    'jurassic-world-evolution': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 448', 'env.BCD_EPIC_HOST_START = 1'],
        [(0, 1000000000), (575, 1000000000), (598, 1000000000)], {'programs': [{'name': 'jwe.exe'}]}),   # E S2 (YXH5G8)
    'digimon-story-time-stranger': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'oversize-reserve = 1', 'oversize-reserve-virtual = 1', 'oversize-reserve-mb = 4096',
                                        'env.MADEIRA_X86_FAULT_DUMP = 1'], [(0, 1000000000), (632, 1000000000), (663, 1000000000), (632, 1000000000), (652, 1000000000)],
        {'steamAppIDs': [1984270], 'steamFolders': ['digimon story time stranger'], 'programs': [{'name': 'digimon story time stranger.exe'}]}),   # D S6
    'dumpster-gang': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'oversize-reserve = 1', 'oversize-reserve-min-mb = 32768', 'oversize-reserve-mb = 30720',
                          'env.MADEIRA_CHILD_ARGS = RaccoonGame-Win64-Shipping.exe -ansimalloc', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800',
                          'env.MADEIRA_X86_FAULT_DUMP = 1'],
        [(0, 1000000000), (632, 1000000000), (652, 1000000000), (632, 1000000000), (630, 1000000000), (652, 1000000000), (652, 1000000000), (652, 1000000000)],
        {'steamAppIDs': [4895870], 'steamFolders': ['dumpster gang demo', 'dumpster gang'], 'programs': [{'name': 'raccoongame-win64-shipping.exe'}]}),   # D S5
    'outrun-2006-coast-2-coast': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 8000'],
        [(0, 1000000000), (598, 1000000000), (598, 1000000000), (630, 1000000000)],
        {'steamAppIDs': [4730], 'steamFolders': ['outrun2006 coast 2 coast'], 'programs': [{'name': 'or2006c2c.exe'}]}),   # D S7
    'one-piece-pirate-warriors-3': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 8000',
                                        'env.MADEIRA_GUEST_LOG = all'], [(0, 1000000000), (598, 1000000000), (598, 1000000000), (630, 1000000000), (598, 1000000000)],
        {'steamAppIDs': [331600], 'steamFolders': ['oppw3'], 'programs': [{'name': 'oppw3.exe'}]}),   # D S8
}
# Round 677 (2026-11-19): the new rows, pinned whole and taken out first (the newest round comes off first).
NEW677 = {
    'disney-speedstorm': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = mfplay'], [(0, 1000000000), (652, 1000000000)],
        {'steamAppIDs': [1537830], 'steamFolders': ['disneyspeedstorm'], 'programs': [{'name': 'disney_speedstorm_x64_rtl.exe'}]}),   # G1 S3
    'devil-may-cry-hd-collection': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = msvproc,mfasfsrcsnk,wmvdecod,wmadmod',
                                        'env.MADEIRA_WG_VPROC = 1'], [(0, 1000000000), (626, 1000000000), (626, 1000000000), (626, 1000000000)],
        {'steamAppIDs': [631510], 'steamFolders': ['devil may cry hd collection'], 'programs': [{'name': 'dmc3.exe'}, {'name': 'dmc2.exe'}, {'name': 'dmc1.exe'}]}),   # G1 S4
    'persona-5-royal': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 416', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1', 'pool-above-window = 1'],
        [(0, 1000000000), (575, 1000000000), (576, 1000000000), (0, 1000000000), (602, 1000000000)],   # G2-S6: pool-above-window
        {'steamAppIDs': [1687950], 'steamFolders': ['p5r'], 'programs': [{'name': 'p5r.exe'}]}),   # S1-S1 (proof PFHB6Z)
    'the-phantom': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1', 'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1',
                        'env.MADEIRA_FEX_AVX = 1'], [(0, 1000000000), (575, 1000000000), (0, 1000000000), (0, 1000000000), (0, 1000000000)],
        {'programs': [{'name': 'the phantom.exe'}]}),   # S1-S9 (proof XHXA2T)
    'car-for-sale-simulator-2023': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [2248760], 'steamFolders': ['car for sale simulator 2023'], 'programs': [{'name': 'car for sale simulator 2023.exe'}]}),   # S1-S8
    'tears-of-metal': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [1913120], 'steamFolders': ['tears of metal'], 'programs': [{'name': 'tom.exe'}]}),   # S1-S8
    'turbodismount2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [2280350], 'steamFolders': ['turbodismount2'], 'programs': [{'name': 'turbodismount2.exe'}]}),   # S1-S8
    'mega-man-battle-network-legacy-collection-vol-1': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 192'], [(0, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [1798010], 'steamFolders': ['megaman_battlenetwork_legacycollection_vol1'], 'programs': [{'name': 'mmbn_lc1.exe'}]}),   # S1-S4
    'far-cry-primal': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 192'], [(0, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [371660], 'steamFolders': ['far cry primal'], 'programs': [{'name': 'fcprimal.exe'}]}),   # S1-S5
    'demon-slayer-hinokami-chronicles-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 512'], [(0, 1000000000), (575, 1000000000)],
        {'programs': [{'name': 'apk2.exe'}, {'name': 'apk2-win64-shipping.exe'}]}),   # S1-S3
    'slime-rancher': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_MIP_CLAMP_AUTO = 1'], [(0, 1000000000), (625, 1000000000)],
        {'steamAppIDs': [433340], 'steamFolders': ['slime rancher'], 'programs': [{'name': 'slimerancher.exe'}]}),   # G4-S2 (1FMBDV)
    'snapshot': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_MIP_CLAMP_AUTO = 1'], [(0, 1000000000), (625, 1000000000)],
        {'programs': [{'name': 'snapshot!.exe'}]}),   # G4-S2 (ZSRCD4)
    'the-long-dark': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (575, 1000000000)],
        {'steamFolders': ['thelongdark'], 'programs': [{'name': 'tld.exe'}]}),   # G4-S7 (FEEQ9C)
    'windbound-epic': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.BCD_EPIC_HOST_START = 1'], [(0, 1000000000), (598, 1000000000)],
        {'programs': [{'name': 'windbound.exe', 'steam': False}]}),   # G4-S6 (MZN07P)
    'frostpunk-epic': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.BCD_EPIC_HOST_START = 1'], [(0, 1000000000), (598, 1000000000)],
        {'programs': [{'name': 'frostpunk.exe', 'steam': False}]}),   # G2-S1 (APCRNF)
    'assassins-creed-mirage': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 544', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'],
        [(0, 1000000000), (575, 1000000000), (576, 1000000000)], {'programs': [{'name': 'acmirage.exe'}]}),   # G2-S4 (CB607Y)
    'thief-deadly-shadows': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D8 = d3d9', 'env.MADEIRA_X86_FAULT_DUMP = 1'],
        [(0, 1000000000), (602, 1000000000), (624, 1000000000)], {'programs': [{'name': 't3.exe'}, {'name': 't3main.exe'}]}),   # A1-S11 (C6YVG8)
}
# Round 677 (A1 S2): Need for Speed: Most Wanted (2012) v2 (the EA launcher's service manager and the EA app's DLL set), taken back to v1 for the pins below.
_nfs = presets['need-for-speed-most-wanted-2012']
_nfs_r = next(r for r in recs['rules'] if r['id'] == 'need-for-speed-most-wanted-2012')
assert _nfs['version'] == 2 and _nfs['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = rstrtmgr',
                                                     'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr', 'env.MADEIRA_DOCK_GAME_SCM = 1'], _nfs
assert _nfs['line_builds'][2:] == [(0, 1000000000), (579, 651), (652, 1000000000), (576, 1000000000)], _nfs['line_builds']
assert _nfs_r['config'][3:] == [{'line': 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', 'minBuild': 579, 'maxBuild': 651},
                                {'line': 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr', 'minBuild': 652},
                                {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}], _nfs_r['config']
_nfs['lines'] = _nfs['lines'][:4]
_nfs['line_builds'] = _nfs['line_builds'][:3] + [(579, 1000000000)]
_nfs_r['config'] = _nfs_r['config'][:3] + [{'line': 'env.MADEIRA_OPTIN_DLLS = rstrtmgr', 'minBuild': 579}]
_nfs_r['notes'] = _nfs_r['notes'][:-2]
_nfs['version'] = _nfs_r['version'] = 1
assert _nfs['match'] == _nfs_r['match'] == {'steamAppIDs': [1262560], 'steamFolders': ['need for speed(tm) most wanted'], 'programs': [{'name': 'nfs13.exe'}]}, _nfs['match']   # round 677 (G2 S3)
_nfs['match'] = _nfs_r['match'] = {'steamAppIDs': [1262560]}
# Round 677 (G3 S1; the owner's decision of 2026-11-19): MADEIRA_MIP_CLAMP_AUTO = 2 (build 680, tools/patch-dxmt-bc-half.py, d3d11-src.dll) for
# Shroom and Gloom, Schedule I and the new Nunholy row. 2026-11-20 (the owner's rule that nothing that works may break): no
# env.MADEIRA_D3D11_SRC = 1 line (Schedule I plays on devices whose GPU samples BC); from build 681 the app links d3d11-src.dll for value 2
# only on a GPU that cannot sample BC (WineProcessBridge.m bcd_gpu_samples_bc), so "= 2" starts at 681 and each "= 1" line ends at 680
# (Shroom and Gloom v3, Schedule I v4, Nunholy v2; versions 2, 3 and 1 of build 680 were never published). Taken back for the pins below.
_sg, _sg_r = presets['shroom-and-gloom'], next(r for r in recs['rules'] if r['id'] == 'shroom-and-gloom')
assert _sg['version'] == 3 and _sg['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'], _sg
assert _sg['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1', 'env.MADEIRA_MIP_CLAMP_AUTO = 2'] \
    and _sg['small_builds'] == [(625, 680), (681, 1000000000)], _sg
assert _sg['match'] == _sg_r['match'] == {'steamAppIDs': [3271280], 'steamFolders': ['shroom and gloom'], 'programs': [{'name': 'shroom and gloom.exe'}]}
_sg['small'], _sg['small_builds'] = ['env.MADEIRA_MIP_CLAMP_AUTO = 1'], [(625, 1000000000)]
_sg_r['smallRAMConfig'] = [{'line': 'env.MADEIRA_MIP_CLAMP_AUTO = 1', 'minBuild': 625}]
_sg['match'] = _sg_r['match'] = {'programs': [{'name': 'shroom and gloom.exe'}]}
_sg_r['notes'] = _sg_r['notes'][:-8]
_sg['version'] = _sg_r['version'] = 1
_si, _si_r = presets['schedule-i'], next(r for r in recs['rules'] if r['id'] == 'schedule-i')
assert _si['version'] == 4 and _si['lines'][-2:] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1', 'env.MADEIRA_MIP_CLAMP_AUTO = 2'] \
    and _si['line_builds'][-2:] == [(625, 680), (681, 1000000000)] and _si['small'] == [], _si
_si['lines'], _si['line_builds'] = _si['lines'][:-1], _si['line_builds'][:-2] + [(625, 1000000000)]
_si_r['config'] = _si_r['config'][:-2] + [{'line': 'env.MADEIRA_MIP_CLAMP_AUTO = 1', 'minBuild': 625}]
_si_r['notes'] = _si_r['notes'][:-8]
_si['version'] = _si_r['version'] = 2
_nh = presets['nunholy']
assert _nh['version'] == 2 and _nh['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'] and _nh['line_builds'][2:] == [(0, 1000000000)] \
    and _nh['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 2'] and _nh['small_builds'] == [(681, 1000000000)] \
    and _nh['match'] == {'programs': [{'name': 'nunholy.exe'}]} and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == 'nunholy'), _nh
del presets['nunholy']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'nunholy']
for _id, (_ver, _lines, _builds, _match) in NEW677.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and _p['small'] == [], (_id, _p)
    assert _p['match'] == _match and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]
for _id, (_ver, _lines, _builds, _match) in NEW669.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and _p['small'] == [], (_id, _p)
    assert _p['match'] == _match and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]

catalog_keys = set(re.findall(r'ConfigOption\(key: "([^"]+)"', catalog))
for ident, p in presets.items():
    assert p['version'] >= 1, ident
    # The owner, 2026-10-18: the first line says BCD (it said "# Madeira's recommended settings for").
    assert p['lines'][0].startswith("# BCD's recommended settings for ") and p['lines'][0].endswith('.'), (ident, p['lines'][0])
    assert p['lines'][1] == "# Reset to Recommended, at the bottom of the game's settings, brings them back.", (ident, p['lines'][1])
    for lines, spans in ((p['lines'][2:], p['line_builds'][2:]), (p['small'], p['small_builds'])):
        seen = {}
        for line, span in zip(lines, spans):
            assert line == line.strip() and not line.startswith('#'), (ident, line)
            key, sep, value = line.partition(' = ')
            assert sep and key and value, (ident, line)
            # A key twice only when the two lines are for builds that do not overlap (e.g. 577-593 and 594 on, 2026-10-23):
            # every build then writes the key once.
            assert all(span[1] < other[0] or other[1] < span[0] for other in seen.get(key, [])), (ident, 'twice', key)
            seen.setdefault(key, []).append(span)
            if key.startswith('env.'):
                assert re.fullmatch(r'env\.[A-Za-z_][A-Za-z0-9_]*', key), (ident, key)
            else:
                assert key in catalog_keys, (ident, 'not a key Madeira reads', key)
            # Madeira's own settings only: nothing that loads a replaced Social Club, except rdr2-other's
            # owner-verified local DLL lines from build 616 (2026-10-27). SocialClubHelper.exe
            # may be named as a program in a list (env.DXMT_SMALL_RINGS), never in a DLL override.
            named = line.lower()
            if key != 'env.WINEDLLOVERRIDES':
                named = named.replace('socialclubhelper.exe', '')
            if ident != 'rdr2-other':
                assert 'socialclub' not in named and 'MADEIRA_DLL_LOCAL' not in line, (ident, line)
# The owner, 2026-10-18: nothing BCD writes into a game's config says Madeira: no list line (comments
# included; env.MADEIRA_* names are not the name), no title, and not the header GameProfile.set writes
# into a game's empty file.
for ident, p in presets.items():
    for line in p['lines'] + p['small'] + [p['title']]:
        assert 'Madeira' not in line, (ident, line)
header = block(profiles, '        if lines.isEmpty { lines = [', ']')
assert 'Madeira' not in header and '# BCD settings for' in header, header
print('PASS: forty-six lists in order, each starting "# BCD\'s recommended settings for", no key twice, every non-env key in '
      'the settings catalog, no Social Club DLL lines, "Madeira" in no line, title or GameProfile header')

# Night round 2026-11-11 (the lead's list v56): the new rows are pinned here (with their match), then taken out of `presets` and `recs`; the lines and
# versions added to rows that already existed are checked and taken off too, so every pin below reads the lists as they were before the night (the
# way round 631's and build 634's lines are). NIGHT: row -> (the new version, the lines added as (text, first build, last build), the old lines that now
# end at build 651 because a newer line replaces them from 652, as (text, first build)).
NIGHT = {
    'dragon-ball-sparking-zero': (2, [('typed-view-shadow = 1', 0, 1000000000), ('typed-view-align = 4', 0, 1000000000)], []),
    'dying-light': (3, [('env.MADEIRA_GUEST_LOG = all', 652, 1000000000), ('env.MADEIRA_GUEST_LOG_LIMIT = 800', 652, 1000000000)], []),
    '1000xresist': (2, [('env.MADEIRA_REAL_SUSPEND = 1', 620, 1000000000)], []),
    'dark-souls-iii': (3, [], []),
    'nfs-underground-2': (3, [('env.MADEIRA_WOW_RWX_PLAIN = 1', 598, 1000000000)], []),
    'just-cause-3': (3, [('env.MADEIRA_GPU_TRACE = slow=150,30,1', 652, 1000000000)], [('env.MADEIRA_GPU_TRACE = slow=150,30,3', 624)]),
    'slay-the-spire-2': (6, [('pool-window-cut = 1', 624, 1000000000)], []),
    'max-payne-3': (3, [('env.MADEIRA_GUEST_LOG = all', 626, 1000000000), ('env.MADEIRA_GUEST_LOG_LIMIT = 800', 626, 1000000000), ('env.MADEIRA_POOL_LAZY_WINDOWS = 1', 630, 1000000000)], []),
    'control': (2, [('env.MADEIRA_DOCK_KEEP_ALIVE = Control_DX11.exe;Control_DX12.exe', 652, 1000000000), ('env.MADEIRA_SPIN_DUMP_REGS = 1', 652, 1000000000)], []),
    'no-more-room-in-hell': (3, [('env.MADEIRA_X64_IMAGE_NOCOPY = 1', 652, 1000000000)], []),
    'fallout-3': (3, [('env.MADEIRA_WIN_TEXT = 1', 624, 1000000000), ('env.MADEIRA_REG_TRACE = 1', 624, 1000000000)], []),
    'the-witcher-3': (3, [('env.MADEIRA_JUMBO_HALF = 2', 652, 1000000000), ('oversize-reserve = 1', 632, 1000000000), ('oversize-reserve-mb = 6144', 632, 1000000000)], [('env.MADEIRA_JUMBO_HALF = 1', 624)]),
    'requiem-avenging-angel': (3, [('env.MADEIRA_GPU_TRACE = 14,2,1', 652, 1000000000)], [('env.MADEIRA_GPU_TRACE = 20,2,1', 630)]),
    'reanimal': (2, [('env.MADEIRA_D3D12_CAPS_BY_FAMILY = 1', 652, 1000000000)], []),
    'pragmata': (2, [('env.MADEIRA_KUSER_KEEP_REGS = 1', 602, 1000000000)], []),
    'resident-evil-requiem': (4, [('env.MADEIRA_KUSER_KEEP_REGS = 1', 602, 1000000000)], []),   # round 660 (M020)
    'crosscode': (2, [('env.MADEIRA_OPTIN_DLLS = dxva2', 652, 1000000000)], []),
    'football-manager-27': (3, [('env.MADEIRA_KUSER_KEEP_REGS = 1', 652, 1000000000)], []),
    'bioshock': (2, [('env.MADEIRA_FILE_TRACE_LIMIT = 20000', 652, 1000000000)], [('env.MADEIRA_FILE_TRACE_LIMIT = 6000', 630)]),
    'hitman-contracts': (2, [('env.MADEIRA_D3D8 = d3d9', 602, 1000000000)], []),
    'resident-evil-5': (2, [('env.MADEIRA_APP_DLL_SHADOW = winmm.dll', 630, 1000000000)], []),
    'burnout-paradise': (2, [('env.MADEIRA_DOCK_INSTALL_SKIP = directx', 626, 1000000000), ('env.MADEIRA_PAD_EARLY_SLOT = 1', 630, 1000000000)], []),
    'halo-the-master-chief-collection': (2, [('env.MADEIRA_OPTIN_DLLS = dxva2', 575, 1000000000)], []),
    'the-binding-of-isaac-rebirth': (2, [('env.MADEIRA_X86_FAULT_DUMP = 1', 624, 1000000000)], []),
    'mewgenics': (2, [('env.MADEIRA_THIN_RESERVE = 1', 652, 1000000000), ('env.MADEIRA_THIN_RESERVE_MB = 16', 652, 1000000000)], []),
    'balatro': (2, [('env.MADEIRA_GUEST_LOG = all', 598, 1000000000), ('env.MADEIRA_GUEST_LOG_LIMIT = 400', 598, 1000000000), ('env.MADEIRA_FRAME_STATS = 1', 598, 1000000000), ('env.MADEIRA_FILE_TRACE = 1', 630, 1000000000), ('env.MADEIRA_FILE_TRACE_LIMIT = 4000', 630, 1000000000)], []),
    'ghost-of-tsushima': (6, [('env.MADEIRA_OPTIN_DLLS = tbs,ntdsapi,evr', 652, 1000000000)], []),
}
# The new rows: version, lines after the two header lines, their builds, smallRAMConfig, and the match.
NIGHT_NEW = {
    'dying-light-the-beast': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.LC_ALL = en_US.UTF-8', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'd3d12-fl-12-1 = 1', 'd3d12-pipeline-library = 1'], [(0, 1000000000), (0, 1000000000), (576, 1000000000), (598, 1000000000), (598, 1000000000), (540, 1000000000), (576, 1000000000)], [], {'steamAppIDs': [3008130], 'steamFolders': ['dying light the beast'], 'programs': [{'name': 'dyinglightgame_thebeast_x64_rwdi.exe'}]}),
    'eslabong': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_LOCK_ORPHAN = stamped'], [(0, 1000000000), (480, 1000000000)], [], {'steamAppIDs': [4560660], 'steamFolders': ['eslabong'], 'programs': [{'name': 'eslabong.exe'}]}),
    'find-the-needle-demo': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_CHILD_ARGS = FindTheNeedle.exe --rendering-driver d3d12', 'd3d12-typed-uav-load = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 1500'], [(0, 1000000000), (630, 1000000000), (0, 1000000000), (630, 1000000000), (630, 1000000000)], [], {'steamAppIDs': [5165210], 'steamFolders': ['find the needle demo'], 'programs': [{'name': 'findtheneedle.exe'}]}),
    'fifa-23': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D11_SRC = 1'], [(0, 1000000000), (652, 1000000000)], [], {'programs': [{'name': 'fifa23.exe'}]}),
    'grand-theft-auto-vice-city': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D8 = d3d9'], [(0, 1000000000), (602, 1000000000)], [], {'steamAppIDs': [12110], 'steamFolders': ['grand theft auto vice city'], 'programs': [{'name': 'gta-vc.exe'}]}),
    'la-noire-steam': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DOCK_GAME_SCM = 1', 'env.MADEIRA_FEX_AVX = 0', 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1', 'env.MADEIRA_OPTIN_DLLS = tbs', 'env.MADEIRA_POOL_LAZY_WINDOWS = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800'], [(0, 1000000000), (576, 1000000000), (576, 1000000000), (576, 1000000000), (576, 1000000000), (576, 1000000000), (579, 1000000000), (630, 1000000000), (626, 1000000000), (626, 1000000000)], [], {'steamAppIDs': [110800], 'steamFolders': ['l.a.noire'], 'programs': [{'name': 'playlan.exe', 'steam': True}, {'name': 'lan.exe', 'steam': True}]}),
    'call-of-duty-world-at-war': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FRAME_STATS = 1', 'env.MADEIRA_PAUSE_IN_BACKGROUND = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 6000'], [(0, 1000000000), (630, 1000000000), (630, 1000000000), (630, 1000000000), (630, 1000000000), (630, 1000000000)], [], {'steamAppIDs': [10090], 'steamFolders': ['call of duty world at war'], 'programs': [{'name': 'codwaw.exe'}]}),
    'dishonored': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_PAUSE_IN_BACKGROUND = 1'], [(0, 1000000000), (630, 1000000000)], [], {'steamAppIDs': [205100], 'steamFolders': ['dishonored'], 'programs': [{'name': 'dishonored.exe'}]}),
    'buckshot-roulette': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamFolders': ['buckshot roulette'], 'programs': [{'name': 'buckshot roulette.exe'}]}),
    'arctic-drive-demo': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'], [(0, 1000000000), (624, 1000000000)], [], {'steamAppIDs': [4601500], 'steamFolders': ['arctic drive demo'], 'programs': [{'name': 'arctic drive.exe'}]}),
    'brotato': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_PAD_EARLY_SLOT = 1', 'gl-backend = zink'], [(0, 1000000000), (630, 1000000000), (632, 1000000000)], [], {'steamFolders': ['brotato'], 'programs': [{'name': 'brotato.exe'}]}),
    'quake-ii': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_AUDIO_IO_MS = 5', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 60000', 'env.MADEIRA_REG_TRACE = 1', 'env.MADEIRA_GUEST_LOG = all'], [(0, 1000000000), (625, 1000000000), (630, 1000000000), (630, 1000000000), (624, 1000000000), (598, 1000000000)], [], {'steamAppIDs': [2320], 'steamFolders': ['quake 2'], 'programs': [{'name': 'quake2ex_steam.exe'}]}),
    'resonance': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_AUDIO_IO_MS = 5'], [(0, 1000000000), (625, 1000000000)], [], {'programs': [{'name': 'resonance.exe'}]}),
    # v2 (2026-11-16, thebcd69/bcd-games#42): darkaeden's working set from build 665 (pool copy, real suspension, wintypes, split pool).
    'replaced': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_VDCFG_PATH = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_REAL_SUSPEND = 1',
                     'env.MADEIRA_WINTYPES = 1', 'pool-split = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800'],
                 [(0, 1000000000), (580, 1000000000)] + [(665, 1000000000)] * 4 + [(626, 1000000000), (626, 1000000000)], [], {'steamAppIDs': [4261860], 'steamFolders': ['replaced demo'], 'programs': [{'name': 'replaced.exe'}]}),
    'need-for-speed-shift': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_D3D9_LAST = 1'], [(0, 1000000000), (630, 1000000000), (598, 1000000000)], [], {'programs': [{'name': 'shift.exe'}]}),
    'bulletstorm': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1'], [(0, 1000000000), (630, 1000000000), (600, 1000000000)], [], {'steamAppIDs': [99810], 'steamFolders': ['bulletstorm'], 'programs': [{'name': 'shippingpc-stormgame.exe'}]}),
    'doom-64': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [1148590], 'steamFolders': ['doom 64'], 'programs': [{'name': 'doom64_x64.exe'}]}),
    'deponia-the-complete-journey': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [292910], 'steamFolders': ['deponia the complete journey'], 'programs': [{'name': 'deponia.exe'}]}),
    'sc-jogos-barro-gt': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [1990740], 'steamFolders': ['sc jogos'], 'programs': [{'name': 'sc jogos launcher.exe'}, {'name': 'barro gt.exe'}]}),
    'angry-birds': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'programs': [{'name': 'angrybirds.exe'}]}),
    'into-the-breach': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [590380], 'steamFolders': ['into the breach'], 'programs': [{'name': 'breach.exe'}]}),
    'freshwomen-season-1': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink', 'env.MADEIRA_GUEST_LOG = all'], [(0, 1000000000), (632, 1000000000), (598, 1000000000)], [], {'steamAppIDs': [1350650], 'steamFolders': ['freshwomen']}),
    'gp-bikes': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [848050], 'steamFolders': ['gp bikes'], 'programs': [{'name': 'gpbikes.exe'}]}),
    'polybius': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [906120], 'steamFolders': ['polybius'], 'programs': [{'name': 'polybius.exe'}]}),
    'noita': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [881100], 'steamFolders': ['noita'], 'programs': [{'name': 'noita.exe'}]}),
    'battlefield-1942': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D8 = d3d9'], [(0, 1000000000), (602, 1000000000)], [], {'programs': [{'name': 'bf1942.exe'}]}),
    'mafia-classic': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D8 = d3d9', 'env.MADEIRA_X86_FAULT_DUMP = 1'], [(0, 1000000000), (602, 1000000000), (624, 1000000000)], [], {'steamFolders': ['mafia'], 'programs': [{'name': 'game.exe', 'beside': 'ls3df.dll'}, {'name': 'setup.exe', 'beside': 'ls3df.dll'}, {'name': 'mafiasetup.exe', 'beside': 'ls3df.dll'}]}),
    'killer-instinct': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0'], [(0, 1000000000)], [('env.MADEIRA_MIP_CLAMP_AUTO = 1', 625, 1000000000)], {'steamAppIDs': [577940], 'steamFolders': ['killer instinct'], 'programs': [{'name': 'killerinstinctx64_r.exe'}]}),
    'the-witcher-2': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 40000', 'env.MADEIRA_REG_TRACE = 1'], [(0, 1000000000), (597, 1000000000), (597, 1000000000), (624, 1000000000)], [], {'steamAppIDs': [20920], 'steamFolders': ['the witcher 2'], 'programs': [{'name': 'witcher2.exe'}]}),
    # round 668 (A1, merge N045): v2 adds the file trace (PM0T90: the launcher exits 0 after Play, nothing failing)
    'the-elder-scrolls-iv-oblivion': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1', 'env.MADEIRA_REG_TRACE = 1', 'env.MADEIRA_WIN_TEXT = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 6000'], [(0, 1000000000), (591, 1000000000), (624, 1000000000), (624, 1000000000), (630, 1000000000), (630, 1000000000)], [], {'steamAppIDs': [22330], 'steamFolders': ['oblivion'], 'programs': [{'name': 'oblivion.exe'}, {'name': 'oblivionlauncher.exe'}]}),
    'astro-tripper': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 4000', 'env.MADEIRA_GUEST_LOG = all'], [(0, 1000000000), (580, 1000000000), (630, 1000000000), (630, 1000000000), (630, 1000000000), (630, 1000000000)], [], {'steamAppIDs': [110600], 'steamFolders': ['astrotripper', 'astro tripper'], 'programs': [{'name': 'astrotripper.exe'}]}),
    'baba-is-you': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D9_X64 = dxmt'], [(0, 1000000000), (595, 1000000000)], [], {'steamFolders': ['baba is you'], 'programs': [{'name': 'baba is you.exe'}]}),
    'fear-and-hunger-2-termina': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_CHILD_ARGS = Game.exe --disable-accelerated-video-decode --disable-accelerated-video-encode', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 400'], [(0, 1000000000), (630, 1000000000), (598, 1000000000), (598, 1000000000)], [], {'steamAppIDs': [2171440], 'steamFolders': ['fear & hunger 2 termina'], 'programs': [{'name': 'game.exe', 'beside': 'nw_elf.dll'}, {'name': 'game.exe', 'beside': 'nw.dll'}]}),
    'hearts-of-iron-iv': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr'], [(0, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [394360], 'steamFolders': ['hearts of iron iv'], 'programs': [{'name': 'hoi4.exe'}, {'name': 'dowser.exe'}]}),
    'inscryption': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'], [(0, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [1092790], 'steamFolders': ['inscryption'], 'programs': [{'name': 'inscryption.exe'}]}),
    'half-sword-demo': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_MIP_CLAMP_AUTO = 1'], [(0, 1000000000), (652, 1000000000)], [('swap-mb = 3072', 630, 1000000000), ('swap-mode = 2', 630, 1000000000), ('swap-min-mb = 1', 630, 1000000000)], {'steamAppIDs': [2642680], 'steamFolders': ['half sword demo'], 'programs': [{'name': 'halfswordue5.exe'}]}),   # v2: round 660 (M018, the small-RAM swap lines)
    'sonic-generations': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1'], [(0, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [71340], 'steamFolders': ['sonic generations'], 'programs': [{'name': 'sonicgenerations.exe'}]}),
    'yakuza-kiwami-3-dark-ties': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 512', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_KUSER_KEEP_REGS = 1'], [(0, 1000000000), (575, 1000000000), (576, 1000000000), (602, 1000000000)], [], {'steamAppIDs': [3937550], 'steamFolders': ['yakuzakiwami3'], 'programs': [{'name': 'yakuzakiwami3.exe'}]}),
    'call-of-duty-infinite-warfare': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'oversize-reserve = 1'], [(0, 1000000000), (632, 1000000000)], [], {'steamAppIDs': [292730], 'steamFolders': ['call of duty - infinite warfare'], 'programs': [{'name': 'iw7_ship.exe'}]}),
    'call-of-duty-modern-warfare-4': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FEX_AVX = 1', 'env.MADEIRA_OPTIN_DLLS = tbs'], [(0, 1000000000), (576, 1000000000), (579, 1000000000)], [], {'steamFolders': ['cod-mw4'], 'programs': [{'name': 'sp26-cod.exe'}]}),
    'bluefield': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = tbs'], [(0, 1000000000), (579, 1000000000)], [], {'programs': [{'name': 'bluefield-win64-shipping.exe'}, {'name': 'bluefield.exe'}]}),
    'assassins-creed-brotherhood': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 4000'], [(0, 1000000000), (630, 1000000000), (630, 1000000000), (630, 1000000000)], [], {'programs': [{'name': 'acbsp.exe'}, {'name': 'assassinscreedbrotherhood.exe'}]}),
    'metaphor-refantazio': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 352', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_KUSER_KEEP_REGS = 1'], [(0, 1000000000), (575, 1000000000), (576, 1000000000), (602, 1000000000)], [], {'steamAppIDs': [2679460], 'steamFolders': ['metaphor'], 'programs': [{'name': 'metaphor.exe'}]}),
    'prince-of-persia-the-lost-crown': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_KUSER_KEEP_REGS = 1', 'env.MADEIRA_USD_OSVERSION = 1'], [(0, 1000000000), (602, 1000000000), (630, 1000000000)], [], {'steamAppIDs': [2751000], 'steamFolders': ['prince of persia the lost crown'], 'programs': [{'name': 'thelostcrown.exe'}]}),
    'football-manager-other': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_KUSER_KEEP_REGS = 1'], [(0, 1000000000), (652, 1000000000)], [], {'programs': [{'name': 'fm.exe', 'steam': False}]}),
    'mirrors-edge': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_NLS_EXTRA = 1'], [(0, 1000000000), (652, 1000000000)], [], {'programs': [{'name': 'mirrorsedge.exe'}]}),
    'need-for-speed-most-wanted-2012': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = rstrtmgr'], [(0, 1000000000), (579, 1000000000)], [], {'steamAppIDs': [1262560]}),
    'crash-bandicoot-n-sane-trilogy': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1', 'env.DXMT_DISPLAY_MODE_STATS = 1', 'env.MADEIRA_X86_FAULT_DUMP = 1'], [(0, 1000000000), (630, 1000000000), (630, 1000000000), (652, 1000000000), (598, 1000000000)], [],   # v2: round 660 (M061) the x86 fault dump
      {'steamAppIDs': [731490], 'steamFolders': ['crash bandicoot - n sane trilogy'], 'programs': [{'name': 'crashbandicootnsanetrilogy.exe'}]}),
    'dark-deception-chapter-1': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 400'], [(0, 1000000000), (598, 1000000000), (598, 1000000000)], [], {'programs': [{'name': 'ddeception.exe'}, {'name': 'ddeception-win64-shipping.exe'}]}),
    'far-cry-3-folder': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 8000', 'env.MADEIRA_REG_TRACE = 1', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_OVERLAPPED_SYSTEM_APC = 1', 'env.MADEIRA_FEX_ARENA_REAP = 1'], [(0, 1000000000), (576, 1000000000), (576, 1000000000), (624, 1000000000), (630, 1000000000), (666, 1000000000), (668, 1000000000)], [], {'programs': [{'name': 'farcry3.exe', 'beside': 'fc3.dll'}, {'name': 'farcry3_d3d11.exe', 'beside': 'fc3.dll'}]}),
    'far-cry-4-folder': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 8000', 'env.MADEIRA_REG_TRACE = 1'], [(0, 1000000000), (576, 1000000000), (576, 1000000000), (624, 1000000000)], [], {'programs': [{'name': 'farcry4.exe', 'beside': 'fc64.dll'}]}),
    'kof-xiv-steam': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink', 'env.MESA_GL_VERSION_OVERRIDE = 4.3', 'env.MESA_GLSL_VERSION_OVERRIDE = 430'], [(0, 1000000000), (652, 1000000000), (652, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [571260], 'steamFolders': ['the king of fighters xiv'], 'programs': [{'name': 'kofxiv.exe'}]}),
    'dmc-devil-may-cry': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_GUEST_LOG = all'], [(0, 1000000000), (598, 1000000000)], [], {'steamAppIDs': [220440], 'steamFolders': ['dmc devil may cry'], 'programs': [{'name': 'dmc-devilmaycry.exe'}]}),
    'football-manager-2020': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 512', 'env.MADEIRA_OPTIN_DLLS = avicap32'], [(0, 1000000000), (575, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [1100600], 'steamFolders': ['football manager 2020'], 'programs': [{'name': 'fm.exe', 'steam': True}]}),
    'momo-game': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = coremessaging'], [(0, 1000000000), (652, 1000000000)], [], {'programs': [{'name': 'momo game.exe'}]}),
    'watch-dogs': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = dxdiagn,ddraw'], [(0, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [243470], 'programs': [{'name': 'watch_dogs.exe'}]}),
    'assassins-creed-black-flag-resynced': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_OPTIN_DLLS = gameinput'], [(0, 1000000000), (0, 1000000000), (652, 1000000000)], [], {'steamAppIDs': [3751950], 'steamFolders': ["assassin's creed black flag resynced"], 'programs': [{'name': 'acblackflag.exe'}]}),
    'dragon-ball-fighterz': (2, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = twinapi.appcore,msvcp_win', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'], [(0, 1000000000), (652, 1000000000), (576, 1000000000)], [], {'steamAppIDs': [678950], 'programs': [{'name': 'dbfighterz.exe'}, {'name': 'red-win64-shipping.exe'}]}),
}
def _tup(item):
    return (item, 0, 10 ** 9) if isinstance(item, str) else (item['line'], item.get('minBuild', 0), item.get('maxBuild', 10 ** 9))
for _id, (_ver, _lines, _builds, _small, _match) in NIGHT_NEW.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and \
        list(zip(_p['small'], [b[0] for b in _p['small_builds']], [b[1] for b in _p['small_builds']])) == _small, (_id, _p)
    assert _p['match'] == _match and _p['switches'] == '' and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
import copy
recs = copy.deepcopy(recs)
recs['rules'] = [r for r in recs['rules'] if r['id'] not in NIGHT_NEW]
# Round 660 M023 (agent K7R, build 663): The Witcher 3 v4 (oversize-reserve-virtual, oversize-scan, the fault report) and HITMAN (2016) v2
# (oversize-reserve-virtual). Checked here, then taken out, so every pin below reads the two rows as they were (v3 and v1).
ROUND663 = {
    'the-witcher-3': (4, [('oversize-reserve-virtual = 1', 663, 10 ** 9), ('oversize-scan = 1', 663, 10 ** 9), ('env.MADEIRA_X86_FAULT_DUMP = 1', 652, 10 ** 9)]),
    'hitman-2016': (2, [('oversize-reserve-virtual = 1', 663, 10 ** 9)]),
}
for _id, (_ver, _add) in ROUND663.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    assert [(l, b) for l, b in zip(_p['lines'], _p['line_builds'])][-len(_add):] == [(l, (lo, hi)) for l, lo, hi in _add], (_id, _p['lines'])
    for _line, _lo, _hi in _add:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if _tup(c) == (_line, _lo, _hi)]
        assert len(_ri) == 1, (_id, _line)
        del _r['config'][_ri[0]]
    _p['version'] = _r['version'] = _ver - 1
# Port of 2026-11-14 (build 660; upstream Madeira #568 by Henry Morin and its follow-up 43c2011 by 125hz): Persona 3 Reload. The rule starts with build
# 660, so no older build gets it (its AVX switch included); typed-view-align/typed-view-shadow are the Horizon fix, the other lines the tester's working
# list, real-suspend in its downloadable form (env.MADEIRA_REAL_SUSPEND, minBuild 620 as for 1000xRESIST). Pinned here, then taken out like the night
# round's new rows, so the pins below read the lists as before.
_p3r_r = next(r for r in recs['rules'] if r['id'] == 'persona-3-reload')
_p3r = presets['persona-3-reload']
# round 668 (K1 S12; G8AT1P): v2 adds exe-window-mb = 384 (minBuild 575)
assert _p3r_r['version'] == 2 and _p3r_r['minBuild'] == 660 and _p3r_r['switches'] == {'avx': True}, _p3r_r
assert _p3r['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'typed-view-align = 16', 'typed-view-shadow = 1', 'pool-split = 1',
                             'env.MADEIRA_REAL_SUSPEND = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'exe-window-mb = 384'] \
    and _p3r['line_builds'][2:] == [(0, 10 ** 9)] * 4 + [(620, 10 ** 9), (576, 10 ** 9), (575, 10 ** 9)] and _p3r['small'] == [], _p3r
assert _p3r['match'] == {'steamAppIDs': [2161700], 'steamFolders': ['p3r'], 'programs': [{'name': 'p3r.exe'}]}, _p3r['match']
assert 'Ported on 2026-11-14 from the tested list of Henry Morin (willfaust/Madeira #568' in ' '.join(_p3r_r['notes'])
del presets['persona-3-reload']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'persona-3-reload']
# Round 660 (M002): LEGO City Undercover, a 64-bit Direct3D 11 game whose first Present ended the app (CAMetalLayer pixel format 0): the
# layer-format fix reaches it only through d3d11-src.dll from build 660. Pinned, then taken out like the rows above.
_lego_r = next(r for r in recs['rules'] if r['id'] == 'lego-city-undercover')
_lego = presets['lego-city-undercover']
assert _lego_r['version'] == 1 and _lego_r['minBuild'] == 660 and 'switches' not in _lego_r, _lego_r
assert _lego['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_D3D11_SRC = 1'] \
    and _lego['line_builds'][2:] == [(0, 10 ** 9), (660, 10 ** 9)] and _lego['small'] == [], _lego
assert _lego['match'] == {'steamAppIDs': [578330], 'steamFolders': ['lego city undercover'], 'programs': [{'name': 'legolcur_dx11.exe'}]}, _lego['match']
del presets['lego-city-undercover']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'lego-city-undercover']
# Round 660 (M015): Kingdom Come: Deliverance II's game DLL imports RstrtMgr.DLL; the row starts with build 660.
_kcd_r = next(r for r in recs['rules'] if r['id'] == 'kingdom-come-deliverance-ii')
_kcd = presets['kingdom-come-deliverance-ii']
assert _kcd_r['version'] == 1 and _kcd_r['minBuild'] == 660 and 'switches' not in _kcd_r, _kcd_r
assert _kcd['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = rstrtmgr'] and _kcd['small'] == [], _kcd
assert _kcd['match'] == {'steamAppIDs': [1771300], 'steamFolders': ['kingdomcomedeliverance2'],
                         'programs': [{'name': 'kingdomcome.exe', 'beside': 'WHGameArm.dll'}]}, _kcd['match']
del presets['kingdom-come-deliverance-ii']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'kingdom-come-deliverance-ii']
# Round 660 (M017): MECCHA CHAMELEON, the UE5 loading thread without COM; the row starts with build 660.
_mc_r = next(r for r in recs['rules'] if r['id'] == 'meccha-chameleon')
_mc = presets['meccha-chameleon']
assert _mc_r['version'] == 1 and _mc_r['minBuild'] == 660 and 'switches' not in _mc_r, _mc_r
assert _mc['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = combase'] and _mc['small'] == [], _mc
assert _mc['match'] == {'steamAppIDs': [4704690], 'programs': [{'name': 'penguinhotel.exe'}, {'name': 'penguinhotel-win64-shipping.exe'}]}, _mc['match']
del presets['meccha-chameleon']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'meccha-chameleon']
# Round 663 (item 7c): skate. 2 PC port, a wgpu program: BCD's dxcompiler.dll (DXC 1.9) for its Direct3D 12 shaders, which Wine's FXC cannot
# compile (JQ0202), and the shared fence wgpu creates (0XWQCV); the row starts with build 663, the first build that ships dxcompiler-optin.dll.
_sk_r = next(r for r in recs['rules'] if r['id'] == 'skate2-pc')
_sk = presets['skate2-pc']
assert _sk_r['version'] == 1 and _sk_r['minBuild'] == 663 and 'switches' not in _sk_r, _sk_r
assert _sk['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'd3d12-fence-flags = 1', 'env.MADEIRA_OPTIN_DLLS = dxcompiler'] and _sk['small'] == [], _sk
assert _sk['match'] == {'programs': [{'name': 'skate2-pc.exe'}]}, _sk['match']
del presets['skate2-pc']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'skate2-pc']
# Round 660 (M020, M019): Planet Zoo 2, Planet Coaster 2, ONIMUSHA: the lines auto-tune kept on the device and the KUSER line; from build 660.
for _id, _lines, _match in (
        ('final-fantasy-resonance', ['env.MADEIRA_KUSER_KEEP_REGS = 1', 'env.MADEIRA_VCRT_ARM64_KEY = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'],   # v2 (round 668, G2 S16)
         {'steamAppIDs': [3259780]}),
        ('bugsnax', ['env.MADEIRA_FRAME_STATS = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 400', 'env.MADEIRA_FILE_TRACE = 1',
                     'env.MADEIRA_FILE_TRACE_LIMIT = 20000'], {'steamAppIDs': [674140], 'programs': [{'name': 'bugsnax.exe'}]}),
        ('fernbus-simulator', ['exe-window-mb = 512', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'],
         {'steamFolders': ['fernbus simulator'], 'programs': [{'name': 'fernbus-win64-shipping.exe'}]}),
        ('unreal-tournament-goty', ['env.MADEIRA_X86_FAULT_DUMP = 1'],
         {'steamAppIDs': [13240], 'steamFolders': ['unreal tournament'], 'programs': [{'name': 'unrealtournament.exe'}]}),
        ('state-of-decay-year-one', ['gpu-card = nvidia-gtx1060'], {'steamAppIDs': [329430], 'steamFolders': ['state of decay yose'], 'programs': [{'name': 'stateofdecay.exe'}]}),
        ('wreckfest', ['env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1', 'env.DXMT_DISPLAY_MODE_STATS = 1', 'env.MADEIRA_GUEST_LOG = all'],
         {'steamAppIDs': [228380], 'steamFolders': ['wreckfest'], 'programs': [{'name': 'wreckfest_x64.exe'}, {'name': 'wreckfest.exe'}]}),
        ('anodyne', ['env.MADEIRA_WOW_RWX_PLAIN = 1', 'env.MADEIRA_D3D9_LAST = 1'], {'programs': [{'name': 'anodyne.exe'}]}),   # v2 (round 668, T1: AIR, not Mono)
        ('day-of-the-tentacle-remastered', ['gl-backend = zink', 'env.MADEIRA_GUEST_LOG = all'],
         {'steamAppIDs': [388210], 'steamFolders': ['day of the tentacle remastered'], 'programs': [{'name': 'dott.exe'}]}),
        ('hitman-2016', ['oversize-reserve = 1'], {'steamAppIDs': [236870], 'steamFolders': ['hitman'], 'programs': [{'name': 'hitman.exe'}]}),
        ('metal-gear-solid-2-mc', ['env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = msvproc', 'env.MADEIRA_WG_VPROC = 1', 'env.MADEIRA_GUEST_LOG = all',
                                   'env.MADEIRA_GUEST_LOG_LIMIT = 800'], {'steamFolders': ['mgs2'], 'programs': [{'name': 'metal gear solid2.exe'}]}),
        ('demons-tilt', ['env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1'], {'programs': [{'name': "demon's tilt.exe"}]}),
        ('operator', ['dxmt = d3d11.mipClampBC=2'],
         {'steamAppIDs': [1913370], 'steamFolders': ['operator'], 'programs': [{'name': 'operator.exe', 'steam': True}]}),
        ('planet-zoo-2', ['exe-window-mb = 512', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_OPTIN_DLLS = sfc,sfc_os,tbs', 'env.MADEIRA_KUSER_KEEP_REGS = 1'],
         {'steamAppIDs': [3219030], 'programs': [{'name': 'planetzoo2.exe'}]}),
        ('planet-coaster-2', ['exe-window-mb = 512', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_KUSER_KEEP_REGS = 1'],
         {'steamAppIDs': [2688950], 'programs': [{'name': 'planetcoaster2.exe'}]}),
        ('onimusha-way-of-the-sword', ['exe-window-mb = 608', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_KUSER_KEEP_REGS = 1'],
         {'steamFolders': ['onimushawots'], 'programs': [{'name': 'onimushawots.exe'}]})):
    _rr = next(r for r in recs['rules'] if r['id'] == _id)
    _pp = presets[_id]
    assert _rr['version'] == {'final-fantasy-resonance': 2, 'anodyne': 2}.get(_id, 1) and _rr['minBuild'] == 660 and 'switches' not in _rr, _rr   # round 668: FF Resonance v2, Anodyne v2
    assert _pp['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'] + _lines and _pp['small'] == [] and _pp['match'] == _match, (_id, _pp)
    assert 'FEX_MULTIBLOCK' not in json.dumps(_rr), _id   # an emulator experiment inside a protection layer is the owner's decision (round 660, section 4)
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]
# Round 660 (M044): Firewatch, the clamp on devices under 10 GB only; a 12 GB device gets the standard lines.
_fw = presets['firewatch']
_fw_r = next(r for r in recs['rules'] if r['id'] == 'firewatch')
assert _fw_r['version'] == 1 and _fw_r['minBuild'] == 660 and 'switches' not in _fw_r, _fw_r
assert _fw['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'] and _fw['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1'], _fw
assert _fw['small_builds'] == [(625, 1000000000)] and _fw['match'] == {'steamAppIDs': [383870], 'programs': [{'name': 'firewatch.exe'}]}, _fw
del presets['firewatch']
recs['rules'] = [r for r in recs['rules'] if r['id'] != 'firewatch']
# Round 660: rows the night round had already changed, changed again; their round-660 lines are taken out first, so NIGHT reads them as before.
ROUND660 = {
    'mewgenics': (3, [('env.MADEIRA_AUDIO_IO_MS = 5', 625, 1000000000)]),   # M029: the device evidence (NZ3EFT, XX0KAV): audio passes 695 ms short
    'rise-of-the-tomb-raider': (2, [('env.MADEIRA_D3D11_SRC = 1', 652, 1000000000)]),   # M050: d3d11-src.dll refuses the oversized back buffer (SBZ4D6)
    'final-fantasy-resonance-demo': (4, [('env.MADEIRA_KUSER_KEEP_REGS = 1', 602, 1000000000)]),   # M065/M020: the protector's KUSER read
    'resident-evil-requiem-demo': (4, [('env.MADEIRA_X86_FAULT_DUMP = 1', 598, 1000000000)]),   # M083: the registers behind the table object
    'doom-3-bfg-edition': (2, [('env.MADEIRA_GL_EXTENSIONS_MAX = 0', 660, 1000000000)]),   # M063: the whole GL_EXTENSIONS text (MSSWB4)
    'metal-gear-solid-peace-walker': (2, [('env.MADEIRA_GUEST_LOG = all', 598, 1000000000), ('env.MADEIRA_GUEST_LOG_LIMIT = 800', 598, 1000000000)]),   # M086
    'quaver': (2, [('env.MADEIRA_GUEST_LOG = all', 598, 1000000000), ('env.MADEIRA_FILE_TRACE = 1', 598, 1000000000),
                   ('env.MADEIRA_FILE_TRACE_LIMIT = 8000', 630, 1000000000)]),   # M131: what it reads before 'already running'
    'clair-obscur-expedition-33': (3, [('env.MADEIRA_OPTIN_DLLS = mfplay,dbgcore', 652, 1000000000), ('env.MADEIRA_FILE_TRACE = 1', 598, 1000000000),
                                       ('env.MADEIRA_FILE_TRACE_LIMIT = 100000', 630, 1000000000)]),   # M064: the WmfMedia experiment
}
# Round 668 (2026-11-16): the rows that got a line this round, taken back to their round-660 state first (rounds stack: the newest
# comes off first). Quaver (K1 S9), The Binding of Isaac (K1 S7), REANIMAL (K1 S10; its App IDs and folders are checked here too).
ROUND668 = {
    'quaver': (3, [('gl-backend = zink', 632, 1000000000)]),
    'the-binding-of-isaac-rebirth': (3, [('env.MADEIRA_WOW_JUMBO_INSIDE = 2', 668, 1000000000)]),   # 668: lists may set it from this build
    'reanimal': (3, [('env.MADEIRA_X64_IMAGE_NOCOPY = 1', 576, 1000000000)]),
    'the-last-of-us-part-1': (26, [('env.MADEIRA_MFC_DOCK = 1', 591, 1000000000)]),   # A1 S8: MFC in a Dock start
    'final-fantasy-tactics-ivalice-chronicles': (4, [('env.MADEIRA_GUEST_LOG = all', 598, 1000000000), ('env.MADEIRA_GUEST_LOG_LIMIT = 1500', 598, 1000000000),
                                                     ('env.MADEIRA_X86_FAULT_DUMP = 1', 598, 1000000000)]),   # G2 S13: the game's own D3D12 lines
    'zenless-zone-zero': (2, [('env.MADEIRA_GUEST_LOG = all', 630, 1000000000), ('env.MADEIRA_GUEST_LOG_LIMIT = 800', 630, 1000000000)]),   # N047
    'goldsrc-hl-exe': (2, [('gl-backend = zink', 632, 1000000000)]),   # N074 (G3): BCD's OpenGL for hw.dll; Half-Life's App ID and folder, checked below
}
assert presets['reanimal']['match'] == {'steamAppIDs': [2129530, 4019420], 'steamFolders': ['reanimal', 'reanimal demo'], 'programs': [{'name': 'reanimal.exe'}]}
for _id, (_ver, _add) in ROUND668.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _add:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if _tup(c) == (_line, _lo, _hi)]
        assert len(_ri) == 1
        del _r['config'][_ri[0]]
    _p['version'] = _r['version'] = _ver - 1
presets['reanimal']['match'] = {'programs': [{'name': 'reanimal.exe'}]}
assert presets['goldsrc-hl-exe']['match'] == {'steamAppIDs': [70], 'steamFolders': ['half-life'], 'programs': [{'name': 'hl.exe', 'beside': 'sw.dll'}]}
presets['goldsrc-hl-exe']['match'] = {'programs': [{'name': 'hl.exe', 'beside': 'sw.dll'}]}
next(r for r in recs['rules'] if r['id'] == 'goldsrc-hl-exe')['match'] = {'programs': [{'name': 'hl.exe', 'beside': 'sw.dll'}]}
next(r for r in recs['rules'] if r['id'] == 'reanimal')['match'] = {'programs': [{'name': 'reanimal.exe'}]}
# Round 668: the new rows (K1 S6 FINAL FANTASY XIII, K1 S5 One More Lawn, G2 S1 Enshrouded, G4 S3 The Sims Legacy Collection), pinned whole.
NEW668 = {
    'final-fantasy-xiii': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DXMT_MAX_VRAM_MB = 2048', 'env.MADEIRA_D3D9_LAST = 1'],
        [(0, 1000000000), (668, 1000000000), (597, 1000000000)], {'steamAppIDs': [292120], 'steamFolders': ['final fantasy xiii'], 'programs': [{'name': 'ffxiiiimg.exe'}]}),
    'one-more-lawn': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'oversize-reserve = 1', 'oversize-reserve-min-mb = 65000'],
        [(0, 1000000000), (632, 1000000000), (652, 1000000000)], {'steamAppIDs': [5378110], 'steamFolders': ['one more lawn'], 'programs': [{'name': 'onemorelawn.exe'}]}),
    # + the memory lines of bcd-games #57 (RageMC): helper memory small enough that iOS keeps the Metal compiler service
    'enshrouded': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'vulkan = kosmickrisp', 'env.MADEIRA_GUEST_LOG_LIMIT = 4000', 'env.MADEIRA_X86_FAULT_DUMP = 1',
                       'mempool-mb = 2048', 'env.MADEIRA_POOL_MARGIN_MB = 3072', 'swap-mb = 4096', 'swap-mode = 2', 'vram-mb = 4096'],
        [(0, 1000000000), (668, 1000000000), (598, 1000000000), (598, 1000000000), (658, 1000000000), (665, 1000000000), (630, 1000000000),
         (630, 1000000000), (658, 1000000000)], {'steamAppIDs': [1203620], 'steamFolders': ['enshrouded'], 'programs': [{'name': 'enshrouded.exe'}]}),
    'the-sims-legacy-collection': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'vulkan = moltenvk'],
        [(0, 1000000000), (660, 1000000000)], {'steamAppIDs': [3314060], 'steamFolders': ['the sims legacy collection']}),
    # Merge N021 (G1): Baldur's Gate II: EE, OpenGL only; the 1998 original has the same program name, hence beside OpenAL32.dll
    'baldurs-gate-ii-enhanced-edition': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink'], [(0, 1000000000), (632, 1000000000)],
        {'steamAppIDs': [257350], 'steamFolders': ["baldur's gate ii enhanced edition"], 'programs': [{'name': 'baldur.exe', 'beside': 'OpenAL32.dll'}]}),
    # G1 (merge N041, N022): Days Gone: the nocopy line auto-tune kept, the BC clamp it named after the kill, no spatial audio (668)
    'days-gone': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'dxmt = d3d11.mipClampBC=1', 'env.MADEIRA_AUDIO_SPATIAL = 0'],
        [(0, 1000000000), (576, 1000000000), (577, 1000000000), (668, 1000000000)], {'steamAppIDs': [1259420], 'steamFolders': ['days gone'], 'programs': [{'name': 'daysgone.exe'}]}),
    # Merge N042 (K1 S10): the standing nocopy line as an experiment for two Unreal games whose first start filled the JIT pool
    'darwins-paradox': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'], [(0, 1000000000), (576, 1000000000)],
        {'steamAppIDs': [2989180], 'steamFolders': ["darwin's paradox"], 'programs': [{'name': 'darwinparadox-win64-shipping.exe'}]}),
    'game-of-thrones-kingsroad': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'], [(0, 1000000000), (576, 1000000000)],
        {'steamAppIDs': [3183280], 'steamFolders': ['game of thrones kingsroad'], 'programs': [{'name': 'projectt-win64-shipping.exe'}]}),
    # Merge N043 (A1): log only (the file trace and the guest log name what the game read before its logger's NULL read)
    'nora-to-koujo-to-noraneko-heart': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 6000',
                                            'env.MADEIRA_GUEST_LOG = all'], [(0, 1000000000), (630, 1000000000), (630, 1000000000), (626, 1000000000)],
        {'steamAppIDs': [3027620], 'programs': [{'name': 'ノラと皇女と野良猫ハート.exe'}]}),
    # Merge N048 (A1): the NW.js row's lines for a Dock start by App ID, plus the 32-bit fault dump
    'the-coffin-of-andy-and-leyley': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0',
        'env.MADEIRA_CHILD_ARGS = Game.exe --disable-accelerated-video-decode --disable-accelerated-video-encode', 'env.MADEIRA_GUEST_LOG = all',
        'env.MADEIRA_GUEST_LOG_LIMIT = 400', 'env.MADEIRA_X86_FAULT_DUMP = 1'],
        [(0, 1000000000), (630, 1000000000), (598, 1000000000), (598, 1000000000), (598, 1000000000)],
        {'steamAppIDs': [2378900], 'steamFolders': ['the coffin of andy and leyley'], 'programs': [{'name': 'game.exe', 'beside': 'nw_elf.dll'}]}),
    # Merge N007 (G1): Brawlhalla's Adobe AIR.dll: the five msi DLLs and mscms (mscms-optin.dll from build 668)
    'brawlhalla': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,mscms'],
        [(0, 1000000000), (668, 1000000000)], {'steamAppIDs': [291550], 'steamFolders': ['brawlhalla'], 'programs': [{'name': 'brawlhalla.exe'}]}),
    # Merge N077 (T1): Ground Branch, the two lines auto-tune kept in a 20-minute session (no graphics tip: that is the heavy games' only)
    'ground-branch': (1, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_OPTIN_DLLS = dxva2'],
        [(0, 1000000000), (576, 1000000000), (575, 1000000000)],
        {'steamAppIDs': [16900], 'steamFolders': ['ground branch'], 'programs': [{'name': 'groundbranch.exe'}, {'name': 'groundbranch-win64-shipping.exe'}]}),
    # The owner's X-Plane 12 test (build 667): BCD's OpenGL for the context its plugins use, and its own log lines
    # v3 (round 669): its profile needs Vulkan memory and semaphores shared with OpenGL: KosmicKrisp, its opaque fds, Zink on it
    # v7 (the owner's tests on 699 and 700, build 701): every graphics default in X-Plane's own settings.txt at its lowest
    # v8 (the owner's test on 701): the swap tier, which carried the flight past the 8 GB limit; v10: 4096 again after v9's 3072
    'x-plane-12': (10, ['env.MADEIRA_EC_HOOK_TRACE = 0', 'gl-backend = zink', 'env.MADEIRA_KMT_ADAPTER = 1',   # v2: the KMT LUID for Vulkan
                   'env.MADEIRA_GUEST_LOG = all',
                       'env.MADEIRA_GUEST_LOG_LIMIT = 1500', 'vulkan = kosmickrisp',
                       'swap-mb = 4096', 'swap-mode = 2', 'swap-min-mb = 1',
                       'env.MADEIRA_KK_OPAQUE_FD = 1',
                       'env.MADEIRA_ZINK_VULKAN = kosmickrisp',
                       # v4 (build 673): the two Chromium lines of the owner's test and KosmicKrisp's SNORM blending
                       'env.MADEIRA_SC_PA_POOLS = 2', 'env.MADEIRA_CEF_POOL_IMAGES = x-plane.exe,cefclient.exe',
                       'env.MADEIRA_KK_SNORM_BLEND = 1',
                       # v6 (the owner's test on 674): stores to the multisampled HDR image left out
                       'env.MADEIRA_KK_MS_STORE_DROP = 1',
                       # v5 (the owner's test on 673): the owner's own GL lines and NOCOPY, which Reset to Recommended had dropped
                       'env.MESA_GL_VERSION_OVERRIDE = 4.6', 'env.MESA_GLSL_VERSION_OVERRIDE = 460', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1',
                       'xplane-graphics = lowest'],
        [(0, 1000000000), (632, 1000000000), (668, 1000000000), (598, 1000000000), (598, 1000000000), (668, 1000000000),
         (0, 1000000000), (0, 1000000000), (0, 1000000000),
         (669, 1000000000), (669, 1000000000), (671, 1000000000), (671, 1000000000), (673, 1000000000), (675, 1000000000),
         (652, 1000000000), (652, 1000000000), (576, 1000000000), (701, 1000000000)],
        {'steamAppIDs': [2014780], 'steamFolders': ['x-plane 12'], 'programs': [{'name': 'x-plane.exe'}]}),
}
for _id, (_ver, _lines, _builds, _match) in NEW668.items():
    _p = presets[_id]
    assert _p['version'] == _ver and _p['lines'][2:] == _lines and _p['line_builds'][2:] == _builds and _p['small'] == [], (_id, _p)
    assert _p['match'] == _match and 'minBuild' not in next(r for r in recs['rules'] if r['id'] == _id), (_id, _p['match'])
    del presets[_id]
    recs['rules'] = [r for r in recs['rules'] if r['id'] != _id]
for _id, (_ver, _add) in ROUND660.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _add:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if _tup(c) == (_line, _lo, _hi)]
        assert len(_ri) == 1
        del _r['config'][_ri[0]]
    _p['version'] = _r['version'] = _ver - 1
# Round 660 (M025): Project Zomboid v4, the 3000-line mirror and the memory-order experiment; taken back to v3 for the pins below.
_pz = presets['project-zomboid']
_pz_r = next(r for r in recs['rules'] if r['id'] == 'project-zomboid')
assert _pz['version'] == 4 and _pz['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env._JAVA_OPTIONS = -XX:-UseZGC', 'env.MADEIRA_GUEST_LOG = all',
                                                    'env.MADEIRA_GUEST_LOG_LIMIT = 3000', 'env.FEX_VECTORTSOENABLED = 1', 'env.FEX_MEMCPYSETTSOENABLED = 1'], _pz
assert _pz['line_builds'][-3:] == [(598, 1000000000), (0, 1000000000), (619, 1000000000)], _pz['line_builds']
del _pz['lines'][-2:], _pz['line_builds'][-2:], _pz_r['config'][-2:]
_pz['lines'][-1] = 'env.MADEIRA_GUEST_LOG_LIMIT = 800'
_pz_r['config'][-1] = {'line': 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'minBuild': 598}
_pz['version'] = _pz_r['version'] = 3
# Round 660 (M043): Dark Souls III v4, the blanket BC clamp beside the pressure clamp on devices under 10 GB; taken out so NIGHT reads v3.
_d3 = presets['dark-souls-iii']
_d3_r = next(r for r in recs['rules'] if r['id'] == 'dark-souls-iii')
assert _d3['version'] == 4 and _d3['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1', 'dxmt = d3d11.mipClampBC=1'], _d3
assert _d3['small_builds'] == [(625, 1000000000), (625, 1000000000)]   # 625 as the pressure clamp: the harness's build 602 sees neither
del _d3['small'][1], _d3['small_builds'][1], _d3_r['smallRAMConfig'][1]
_d3['version'] = _d3_r['version'] = 3
# Round 660 (M022, M073; owner decision 2026-11-15, M142): Football Manager 27 v4 and Hitman: Blood Money v2 add the emulator experiment
# env.FEX_MULTIBLOCK = 0 (630), FM27 also the fault dump (598), at the end of the list; taken back so the pins below read v3 and v1.
for _id, _ver, _new in (('football-manager-27', 4, [('env.FEX_MULTIBLOCK = 0', 630), ('env.MADEIRA_X86_FAULT_DUMP = 1', 598)]),
                        ('hitman-blood-money', 2, [('env.FEX_MULTIBLOCK = 0', 630)])):
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    assert _r['config'][-len(_new):] == [{'line': l, 'minBuild': b} for l, b in _new], (_id, _r['config'][-3:])
    assert _p['lines'][-len(_new):] == [l for l, _ in _new] and _p['line_builds'][-len(_new):] == [(b, 1000000000) for _, b in _new], (_id, _p)
    del _p['lines'][-len(_new):], _p['line_builds'][-len(_new):], _r['config'][-len(_new):]
    _p['version'] = _r['version'] = _ver - 1
for _id, (_ver, _add, _lim) in NIGHT.items():
    _p = presets[_id]
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    assert _p['version'] == _ver and _r['version'] == _ver, (_id, _p['version'])
    for _line, _lo, _hi in _add:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, _hi)]
        assert len(_at) == 1, (_id, _line)
        del _p['lines'][_at[0]], _p['line_builds'][_at[0]]
        _ri = [i for i, c in enumerate(_r['config']) if _tup(c) == (_line, _lo, _hi)]
        assert len(_ri) == 1
        del _r['config'][_ri[0]]
    for _line, _lo in _lim:
        _at = [i for i, (l, b) in enumerate(zip(_p['lines'], _p['line_builds'])) if l == _line and b == (_lo, 651)]
        assert len(_at) == 1, (_id, _line)
        _p['line_builds'][_at[0]] = (_lo, 10 ** 9)
        _ri = [i for i, c in enumerate(_r['config']) if isinstance(c, dict) and _tup(c) == (_line, _lo, 651)]
        assert len(_ri) == 1
        del _r['config'][_ri[0]]['maxBuild']
    _p['version'] = _r['version'] = _ver - 1
# Dark Souls III v3: a smallRAMConfig (devices under 10 GB) that the row did not have
_ds3 = presets['dark-souls-iii']
_ds3_r = next(r for r in recs['rules'] if r['id'] == 'dark-souls-iii')
assert _ds3['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1'] and _ds3['small_builds'] == [(625, 1000000000)]
_ds3['small'], _ds3['small_builds'] = [], []   # the version was taken back by NIGHT above
del _ds3_r['smallRAMConfig']
# Oxygen Not Included v2: the clamp line moved from smallRAMConfig into config, for every device (it acts only within 1536 MB of the limit; Send Log 445G5W)
_oni = presets['oxygen-not-included']
_oni_r = next(r for r in recs['rules'] if r['id'] == 'oxygen-not-included')
assert _oni['version'] == 2 and _oni['small'] == [] and _oni['lines'][-1] == 'env.MADEIRA_MIP_CLAMP_AUTO = 1' and _oni['line_builds'][-1] == (625, 1000000000)
del _oni['lines'][-1], _oni['line_builds'][-1], _oni_r['config'][-1]
_oni['small'], _oni['small_builds'], _oni['version'] = ['env.MADEIRA_MIP_CLAMP_AUTO = 1'], [(625, 1000000000)], 1
_oni_r['smallRAMConfig'], _oni_r['version'] = [{'line': 'env.MADEIRA_MIP_CLAMP_AUTO = 1', 'minBuild': 625}], 1

# Red Dead Redemption 2 from Steam: the owner's list of 2026-10-09 (build 463), line for line,
# plus the lines of build 466's test (version 2), build 467's (version 3), build 470's (version 4) and
# build 472's (version 5: pool-mid), build 475's (version 6: ring-share), build 476's (version 7:
# swap-images, small DXMT rings for the launcher and Social Club, the ExecuteIndirect probe off)
# and build 480's (version 9: xinput1_4.dll loaded with the D3D12 device, the pool back to 128 MB of
# image headroom after 479's 192 starved the game's code buffer, the orphan-lock reaper stamped-only)
# and build 514's (version 10: the VC++ setup's elevated engine is not started; it crashed with a lock
# held and the first install waited forever).
rdr2 = '''d3d12-caps-log = 2
d3d12-shader-pack = 1
replay-split = 1
ring-share = 1
pool-low = 1
pool-mid = 1
pool-page-fit = 1
pool-split = 1
vram-mb = 2304
swap-mb = 8192
swap-mode = 2
swap-min-mb = 1
swap-images = 1
pso-warm = 2
fence-chain = 6
avail-phys = 1
indirect-fast = 1
ind-probe = 0
fullscreen-window = 1
env.WINE_D3D_CONFIG = renderer=no3d
env.FEX_VECTORTSOENABLED = 0
env.MADEIRA_BAND_CENSUS = 1
env.MADEIRA_RDR2_VA_HOLD = 1
env.MADEIRA_SWAP_RESERVE_MAX_MB = 9216
env.MADEIRA_THREAD_STACK_SPILL = 1
env.MADEIRA_SMALL_STACK_EXES = RDR2.exe
env.MADEIRA_D3D11_SRC = 1
env.MADEIRA_DOCK_GAME_SCM = 1
env.MADEIRA_DOCK_KEEP_ALIVE = Launcher.exe;RDR2.exe
env.MADEIRA_DXGI_SRC = 1
env.MADEIRA_DXGI_BUDGET_EVENTS = 1
env.DXMT_WSI_MONITOR_IDENTITY = 1
env.DXMT_WSI_MODE_TABLE = 1
env.DXMT_SMALL_RINGS = Launcher.exe;SocialClubHelper.exe
env.MADEIRA_EXECREQ_LEAVE = 1
env.MADEIRA_FEX_AVX = 0
env.MADEIRA_LOCK_ORPHAN = stamped
env.MADEIRA_PIN_GRAPHICS_DLLS = 1
env.MADEIRA_PRELOAD_DLLS = xinput1_4.dll
env.MADEIRA_POOL_HEAD_RESERVE_MB = 128
env.MADEIRA_POOL_LOW_IMAGES = 1
env.MADEIRA_POOL_RECYCLE_IMAGES = 1
env.MADEIRA_SC_PA_POOLS = 2
env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler;.be\\vc_redist
env.MADEIRA_TOUCH_MOUSE = 1
env.MADEIRA_WOW_MIN_FREE_GB = 2
env.MADEIRA_X64_GRAPHICS_ENTRY = 1
env.MADEIRA_X64_IMAGE_NOCOPY = 1
env.WINEDLLOVERRIDES = video64=
env.MADEIRA_DEVICE_STATS = 1
env.MADEIRA_METAL_HUD_MAIN = 1'''.split('\n')
# Round 630 (a player on the owner's Discord, 2026-11-04; RDR2 S29BE1, JRBQ8D, Q2G5WK, 8JSG87, GTA V Legacy KTD37Z): the Rockstar Games
# Launcher 1.0.110.3139 (2026-11-03) imports tbs.dll; without it the launcher ends with c0000135 and the game cannot start. Every list
# that starts the Rockstar Games Launcher gets BCD's opt-in tbs (shipped since build 579) before its tip: rule
# rockstar-launcher-tbs-import gives the same line to a copy without a row.
tbs630 = 'env.MADEIRA_OPTIN_DLLS = tbs'
_tbs630_rows = ('rdr2-steam', 'rdr2-other', 'gta5e-steam', 'gta5e-other', 'gta5l-steam', 'gta5l-other', 'gta4-steam', 'gtasa-de-steam',
                'rdr1-steam', 'max-payne-3')
for _id in _tbs630_rows:
    _row = next(r for r in recs['rules'] if r['id'] == _id)
    assert [c for c in _row['config'] if isinstance(c, dict) and c.get('line') == tbs630] == [{'line': tbs630, 'minBuild': 579}], _id
    _cfg631 = [c for c in _row['config'] if c != {'line': 'low-graphics-tip = 1', 'minBuild': 622}]
    _cfg631 = _cfg631[:len(_cfg631) - len(R631.get(_id, [])) - len(R634.get(_id, []))
                      - (len(R665) if _id in ('rdr2-steam', 'rdr2-other') else 0)]   # round 631's lines (and builds 634 and 665's) follow the tbs line
    assert _cfg631[-1] == {'line': tbs630, 'minBuild': 579}, _id
assert sorted(r['id'] for r in recs['rules'] if any(isinstance(c, dict) and c.get('line') == tbs630 for c in r['config'])) == sorted(
    _tbs630_rows + ('dead-as-disco', 'football-manager-26', 'football-manager-27'))
assert presets['rdr2-steam']['lines'][2:] == rdr2 + [tbs630], 'the RDR2 list differs from the owner\'s (plus the launcher\'s tbs, round 630)'
assert presets['rdr2-steam']['version'] == 16, presets['rdr2-steam']['version']   # 16: build 665 (R665); 11 (2026-10-21): env.MADEIRA_FEX_AVX = 0; 12: 30 FPS + tip (build 622); 13: tbs (round 630); 14: round 631 (R631); 15: build 634 (R634)
assert presets['rdr2-steam']['switches'] == ('avx: false, nvidia: false, wineVCRT: false, fastSync: true, '
                                             'semaphoreFastPath: false, fpsMode: 3, resolution: GameRecommendation.screen720, display: "fit"'), presets['rdr2-steam']['switches']
assert 'static let screen720 = "screen@720"' in lists_src and 'resolution == Self.screen720 ? "this screen\'s shape at 720 lines" : resolution' in lists_src
# Red Dead Redemption 2 outside Steam (owner's request, 2026-10-12, after GTA V Enhanced's two lists): the
# Steam copy's lines without the two only Madeira Dock reads, plus the ec-hook reporter off, which GTA V
# Enhanced's other copy has; the same switches.
rdr2_other = presets['rdr2-other']
dock_only = ['env.MADEIRA_DOCK_GAME_SCM = 1', 'env.MADEIRA_DOCK_KEEP_ALIVE = Launcher.exe;RDR2.exe']
assert all(line in rdr2 for line in dock_only), 'the Dock lines are the Steam copy\'s'
# The AVX pin (v11 of the Steam list, 2026-10-21: auto-tune's fex-avx-on kept AVX on in the Rockstar Launcher's
# process only and every such session failed at the Launcher's service connection) is the Steam lists' alone.
avx_pin = 'env.MADEIRA_FEX_AVX = 0'
assert avx_pin in rdr2 and avx_pin in presets['gta5e-steam']['lines'] and avx_pin in presets['gta5l-steam']['lines']
# Round 624 (agent R, S23): GTA V Enhanced outside Steam (v4) carries the Rockstar-chain lines of the Steam copy, the AVX pin with them
# (every start of it stopped at the same launcher before; gta5l-other has had it since its own list). RDR2 outside Steam keeps AVX
# as it was: a copy of it played with its list (W9AC45).
assert avx_pin not in rdr2_other['lines'] and avx_pin in presets['gta5e-other']['lines']
_rdr2_other_base = [line for line in rdr2 if line not in dock_only and line != avx_pin]   # rdr2: the owner's lines, without tbs630
_wdo_idx = _rdr2_other_base.index('env.WINEDLLOVERRIDES = video64=')
assert rdr2_other['lines'][2:] == (
    _rdr2_other_base[:_wdo_idx + 1]
    + ['env.WINEDLLOVERRIDES = video64=;socialclub=n,b;version=n,b', 'env.MADEIRA_DLL_LOCAL = socialclub.dll=version.dll']
    + _rdr2_other_base[_wdo_idx + 1:]
    + ['env.MADEIRA_EC_HOOK_TRACE = 0', tbs630]
), rdr2_other['lines']
assert rdr2_other['version'] == 7 and rdr2_other['switches'] == presets['rdr2-steam']['switches'], rdr2_other   # 6: build 634 (R634); 7: build 665 (R665)
assert 'env.MADEIRA_EC_HOOK_TRACE = 0' in presets['gta5e-other']['lines']
# Every other game (owner's decision, 2026-10-12): the ec-hook reporter off, nothing else, no switches.
standard = presets['standard']
assert standard['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'] and standard['switches'] == '' and standard['version'] == 1, standard
assert 'if size != GameRecommendation.screen720 { entry.resolution = size }\n            else if let lines720 = ResolutionChoices.screen720Value { entry.resolution = lines720 }' in apply_src
gta = presets['gta5e-steam']
assert 'env.MADEIRA_CHILD_ARGS = PlayGTAV.exe -nobattleye' in gta['lines']
assert 'env.MADEIRA_DOCK_KEEP_ALIVE = Launcher.exe;GTA5_Enhanced.exe' in gta['lines']
assert 'semaphoreFastPath: true, fpsMode: 3' in gta['switches'] and 'nvidia: true' in gta['switches']   # 40 -> 30 FPS (owner, build 622)
assert 'env.MADEIRA_FASTSYNC_SEM = 1' in presets['gta5e-other']['lines']
# Version 2 of both GTA lists (2026-10-12): the orphan-lock reaper's stamped mode, as RDR2 and
# Horizon Zero Dawn have. The default mode released a busy SocialClubHelper.exe lock at Story Mode.
for ident in ('gta5e-steam', 'gta5e-other', 'rdr2-steam', 'rdr2-other', 'horizon-zero-dawn'):
    assert 'env.MADEIRA_LOCK_ORPHAN = stamped' in presets[ident]['lines'], ident
# Version 3 of the Steam list (build 514): the VC++ setup's elevated engine is not started, as for RDR2.
# steam 4 (2026-10-21): env.MADEIRA_FEX_AVX = 0
# other 4 (round 624): the Rockstar-chain lines of the Steam copy and env.MADEIRA_STEAM_IDENTITY = none (minBuild 624).
# other 6 (round 630, agent R S11): env.BCD_EPIC_HOST_START = 1 (minBuild 598) before the tip: an Epic start keeps BCD Host first.
# steam 7, other 7 (round 630): the launcher's tbs (tbs630) before the tip.
assert presets['gta5e-steam']['version'] == 8 and presets['gta5e-other']['version'] == 8 \
    and 'env.BCD_EPIC_HOST_START = 1' in presets['gta5e-other']['lines'] and 'env.BCD_EPIC_HOST_START = 1' not in presets['gta5e-steam']['lines'], \
    (presets['gta5e-steam']['version'], presets['gta5e-other']['version'])
for ident in ('rdr2-steam', 'rdr2-other', 'gta5e-steam'):
    assert 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler;.be\\vc_redist' in presets[ident]['lines'], ident
# GTA V Legacy (Steam) v1: the owner's 2026-10-15 lines; DirectX 11, so no D3D12 lines and no DualSense mode.
legacy = presets['gta5l-steam']
# v2 (owner, build 547): no vram-mb and no swap-mb in the list; a device under 12 GB gets the 3 GB RAM swap.
assert legacy['version'] == 6 and legacy['title'] == 'GTA V Legacy (Steam)', legacy   # 3: env.MADEIRA_FEX_AVX = 0; 4: 30 FPS + tip; 5: tbs (round 630); 6: round 631 (R631)
assert not any(line.startswith(('vram-mb', 'swap-mb')) for line in legacy['lines']), legacy['lines']
assert legacy['small'] == ['swap-mb = 3072'], legacy['small']
assert 'static var smallRAMDevice: Bool { deviceRAMBytes < 10 << 30 }' in lists_src
# Round 624 (agent E1): Euro Truck Simulator 2 gets the BC texture clamp on a device under 10 GB only (2MJ7AZ, K299DR: killed at the
# limit of an 8 GB phone while loading 1.36 GB of BC textures).
assert [ident for ident, p in presets.items() if p['small']] == ['gta5e-steam', 'gta5e-other', 'gta5l-steam', 'gta5l-other', 'metal-gear-solid-4-master-collection', 'euro-truck-simulator-2', 'outlast-2', 'ghpc', 'shroom-and-gloom', 'oxygen-not-included']   # ghpc, gta5e: round 626 swap tier; ONI: round 626 clamp; Shroom and Gloom: round 630 clamp (U S12)
assert presets['oxygen-not-included']['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1'] and presets['oxygen-not-included']['small_builds'] == [(625, 1000000000)]
# Round 626 (agent P S7; AK97GE, CKTRQX, 4HHFA0): GTA V Enhanced on an 8 GB phone gets broad swap coverage with an 8192 MB cap after its list.
for _id in ('gta5e-steam', 'gta5e-other'):
    assert presets[_id]['small'] == ['swap-mb = 8192', 'swap-mode = 2'] and presets[_id]['small_builds'] == [(0, 1000000000)] * 2, presets[_id]
# Round 625 (agent L4 S2-a; XGFZMC, N3RS4C: killed at 4076 and 4090 of 4096 MB while an A16 expanded the game's BC textures): METAL GEAR
# SOLID 4 v2 gets the blanket clamp on a device under 10 GB only; its v1 lines (the launcher's wintypes, the 578 MB program without a pool
# copy) are unchanged. The clamp is the line auto-tune's rule mgs4-bc-decode-memory-kill gives, so the list key blocks nothing new.
_mgs4 = presets['metal-gear-solid-4-master-collection']
assert _mgs4['version'] == 2 and _mgs4['small'] == ['dxmt = d3d11.mipClampBC=1'] and _mgs4['small_builds'] == [(577, 1000000000)], _mgs4
assert _mgs4['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'], _mgs4['lines']
assert presets['euro-truck-simulator-2']['small'] == ['dxmt = d3d11.mipClampBC=1'] and presets['euro-truck-simulator-2']['small_builds'] == [(577, 1000000000)]
# Round 625 (owner's item 10, agent D2 S12; YAYHHE, 0XAKVY): Outlast 2's selective clamp, on a device under 10 GB only; it acts only within
# 1536 MB of the process limit, so in practice on 4 GB-limit phones. Nothing else in the list. Given by DXMT's environment switch
# MADEIRA_MIP_CLAMP_AUTO (build 625 in lists), never as a dxmt line: a list key blocks an auto-tune rule with the same key, and the
# game's rule outlast2-bc-decode-memory-kill gives dxmt = d3d11.mipClampBC=1 after a kill (agent L4 2.6: with a dxmt list line the
# engine passed the clamp over and tried the swap tier, which cannot help a GPU-memory kill).
assert presets['outlast-2']['small'] == ['env.MADEIRA_MIP_CLAMP_AUTO = 1'] and presets['outlast-2']['small_builds'] == [(625, 1000000000)]
_spec = __import__('importlib.util').util.spec_from_file_location('autotune_rules', root / 'build/tools/autotune_rules.py')
_tune = __import__('importlib.util').util.module_from_spec(_spec)
_spec.loader.exec_module(_tune)
_o2_rule = next(r for r in _tune.RULES if r['id'] == 'outlast2-bc-decode-memory-kill')
assert _o2_rule['lines'] == ['dxmt = d3d11.mipClampBC=1'], _o2_rule['lines']
_o2_row = next(r for r in recs['rules'] if r['id'] == 'outlast-2')
assert not any(text(x).split('=')[0].strip() == 'dxmt' for x in _o2_row['config'] + _o2_row.get('smallRAMConfig', [])), 'no dxmt list line for Outlast 2: it would block its rule'
assert presets['outlast-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'] and presets['outlast-2']['version'] == 1, presets['outlast-2']
# Round 625 (the owner's item 26; T3CXNQ, 4FD24J): the two 32-bit games that stopped for want of mfc140u.dll take Microsoft's 32-bit MFC
# (downloaded in Settings) from build 625; nothing else in their lists, and no other row sets the switch.
for _id in ('what-lies-in-the-multiverse', 'muv-luv-photonflowers'):
    _mv = _id == 'muv-luv-photonflowers'   # round 630 (O2 S4): version 2 adds a WINEDEBUG trace after the MFC line
    assert presets[_id]['version'] == (2 if _mv else 1) and presets[_id]['lines'][2:4] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_MFC32 = 1'] \
        and presets[_id]['line_builds'][3] == (625, 1000000000), presets[_id]
    assert presets[_id]['lines'][4:] == (['env.WINEDEBUG = err+all,err-virtual,+loaddll,+file,+reg'] if _mv else []), presets[_id]
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_MFC32' in json.dumps(r['config'])) == ['muv-luv-photonflowers', 'what-lies-in-the-multiverse']
# Round 625 (agent L4 S3-a, NGEDJT): PRAGMATA's 372 MiB program has its relocations stripped; the window for it at 0x140000000 and no pool
# copy are the two lines auto-tune kept, from the first start. Its stop in its own start-up code is a known verdict (pragmata-startup-wild-read).
assert presets['pragmata']['version'] == 1 and presets['pragmata']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 400',
       'env.MADEIRA_X64_IMAGE_NOCOPY = 1'] and presets['pragmata']['line_builds'][3:] == [(575, 1000000000), (576, 1000000000)], presets['pragmata']
# GTA V Legacy outside Steam (Epic, Rockstar's store; owner 2026-10-24): the Steam list's lines without its two Dock lines, plus
# no Steam identity from build 598 (error 113 in every Epic start of build 592); the same RAM swap and switches.
_legacy_other = presets['gta5l-other']
_dock = ('env.MADEIRA_DOCK_GAME_SCM = 1', 'env.MADEIRA_DOCK_KEEP_ALIVE = Launcher.exe;GTA5.exe')
# v3 (round 630, agent R S11): + env.BCD_EPIC_HOST_START = 1 (minBuild 598), the Epic start through BCD Host.
# v4 (round 630): + the launcher's tbs (minBuild 579) after them, as in the Steam list.
assert _legacy_other['version'] == 5 and _legacy_other['title'] == 'GTA V Legacy (not Steam)', _legacy_other
assert legacy['lines'][-1] == tbs630 and legacy['line_builds'][-1] == (579, 1000000000), legacy['lines'][-3:]
assert _legacy_other['lines'][2:] == [l for l in legacy['lines'][2:] if l not in _dock and l != tbs630] + ['env.MADEIRA_STEAM_IDENTITY = none', 'env.BCD_EPIC_HOST_START = 1', tbs630], _legacy_other['lines']
assert _legacy_other['line_builds'][-3:] == [(598, 1000000000), (598, 1000000000), (579, 1000000000)] and set(_legacy_other['line_builds'][:-3]) == {(0, 1000000000)}
assert _legacy_other['small'] == legacy['small'] and _legacy_other['switches'] == legacy['switches']
assert 'env.MADEIRA_DOCK_KEEP_ALIVE = Launcher.exe;GTA5.exe' in legacy['lines']
assert 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler;.be\\vc_redist' in legacy['lines']
assert 'env.DXMT_WSI_MODE_TABLE = 1' in legacy['lines'] and 'env.MADEIRA_EC_HOOK_TRACE = 0' in legacy['lines']
assert not any(line.startswith(('d3d12-', 'pso-warm', 'env.MADEIRA_PAD_MODE', 'env.MADEIRA_D3D11_SRC', 'env.MADEIRA_GUEST_LOG'))
               for line in legacy['lines']), legacy['lines']
assert legacy['switches'] == ('avx: false, nvidia: true, wineVCRT: false, fastSync: true, semaphoreFastPath: true, fpsMode: 3, '
                              'display: "fit"'), legacy['switches']
assert 'resolution: "1280x720"' in presets['ghost-of-tsushima']['switches'] and 'avx: true' in presets['ghost-of-tsushima']['switches']
assert 'resolution: "1920x1080"' in presets['god-of-war']['switches']
# Horizon Zero Dawn, still being brought up: build 477's test list (register spaces other than 0,
# DXGI lists the virtual monitor's own modes so the game can pick this screen's resolution, its
# window is made foreground while none is, XInput pads reach Windows.Gaming.Input, and the
# shaders the converter refuses are retried with sized ranges, remembered and replaced by
# placeholder pipelines; pipelines are warmed in the background). Version 5 (build 480): the
# orphan-lock reaper releases only locks a live thread has stamped. Version 6 (build 481): shader
# libraries only for pipelines in use, rectangle clears, the game's memory in the swap file
# (broad, from 1 MB), and no pso-warm (its queue held 24,570 pipelines when iOS closed the game).
# Version 7 (build 483): the skin-check and view-census diagnostics for its compute-skinned
# characters (missing faces, missing hair, spikes every few frames on 481, gpu-sync or not).
# Version 8 (build 484): every candidate fix at once, one line each, to be halved if it helps:
# no wave operations, raw views readable as typed, ShaderAtomic on R32 typed UAVs, and FEX's
# x86 ordering for vector, memcpy and split-lock accesses and for images with volatile metadata.
# Version 9 (build 485): none of those helped (owner, 484 test), so they are gone again;
# typed buffer views start at Apple's 16-byte boundary, and skin-check traces whole frames and
# dumps the compute skinning's data, comparing what the GPU read with what the CPU wrote.
# Version 10 (build 486): the characters came out whole on 485; typed views start exactly at
# their first element where the probe allows (plants and lighting still flickered), and the
# skinning diagnostics are gone again (view-census stays, it counts views left with an offset).
# Version 11 (build 487): nothing changed on 486 (the GPU rounds a texture buffer's start down
# to 16 bytes; walls, trees and plants vanished for single frames); typed views of upload
# memory off a 16-byte boundary read an aligned copy, a queue's wait holds until the awaited
# work is committed, and vis-trace logs every frame's draws and the culling pyramid.
# Version 12 (build 489): desc-guard logs descriptors rewritten while a batch on the GPU uses them.
# Version 13 (build 490): the readback buffers (the culling pyramid) on Metal's own memory, not the swap tier.
# Version 14 (build 491): single constant buffers of descriptor tables read when the draw is recorded.
# Version 15 (build 492): the game rendered right on 491; the list without fence-strict, static-cbv,
# readback-swap and the trace diagnostics stayed clean, and without typed-view-shadow it broke again.
# Version 16 (build 494): + quiet-log and MADEIRA_SRV_FGETPATH, for frame rate (493, 2026-10-11).
hzd = presets['horizon-zero-dawn']
# Horizon Forbidden West, version 1: build 517's eleventh try (2026-10-13 10:55), its first list. AVX on,
# frees released at once, its programs from their own image, the swap file from 64 KB, a 3 GB budget with
# budget events, HZD's typed-view alignment without the aligned copies, open render passes across lists,
# and the frame-rate switches (quiet-log, lazy shader libraries, eco, lean diagnostics, quiet fixmes).
# Version 2 (build 526's test): the aligned copies on (vegetation in the sky without them, 525) and
# discarded targets loaded again (black squares in FSR 3's generated frames with rp-discard, 525).
# Version 3 (build 528's test): vegetation still in the sky on 526; the census and skin-check
# diagnostics that found HZD's view, without quiet-log (it hides their lines).
# Version 4 (build 529's test): the GPU read what the CPU wrote (528), but 1,789 typed views were
# R32G32B32 with no Metal format: typed-view-rgb32 on; the diagnostics off and quiet-log back.
# Version 5 (build 534): mip0-full, the fix for FSR 3's black squares (its inpainting pyramid, MipLevels 0;
# build 533: the squares are gone).
hfw = presets['horizon-forbidden-west']
assert hfw['lines'][2:] == ['vram-mb = 3072', 'swap-mb = 8192', 'swap-mode = 2', 'swap-min-mb = 1', 'swap-images = 1',
                            'typed-view-align = 16', 'typed-view-shadow = 1', 'typed-view-rgb32 = 1', 'mip0-full = 1', 'rp-carry = 1',
                            'quiet-log = 1', 'pso-lazy-libs = 1', 'eco = 1',
                            'env.MADEIRA_DXGI_SRC = 1', 'env.MADEIRA_DXGI_BUDGET_EVENTS = 1', 'env.MADEIRA_SWAP_MIN_KB = 64',
                            'env.MADEIRA_SWAP_RESERVE_MAX_MB = 9216', 'env.MADEIRA_INPUT_FOREGROUND = 1',
                            'env.MADEIRA_WGI_HOST_PADS = 1', 'env.MADEIRA_LOCK_ORPHAN = stamped', 'env.MADEIRA_SRV_FGETPATH = 1',
                            'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FREE_DELAY_MS = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1',
                            'env.MADEIRA_PAD_MODE = hid', 'env.MADEIRA_LEAN_DIAG = 1',
                            'env.WINEDEBUG = err+all,err-virtual,fixme-all'], hfw['lines']
assert hfw['version'] == 6 and hfw['switches'] == ('avx: true, nvidia: true, wineVCRT: false, fastSync: true, fpsMode: 3, '
                                                   'display: "fit"'), hfw
assert hzd['lines'][2:] == ['dxbc-register-spaces = 1', 'msc-unbounded-retry = 1', 'msc-fail-memo = 1',
                            'pso-placeholder = 1', 'pso-lazy-libs = 1', 'clear-rects = 1',
                            'typed-view-align = 16', 'typed-view-shadow = 1', 'view-census = 1',
                            'quiet-log = 1',
                            'swap-mb = 6144', 'swap-mode = 2', 'swap-min-mb = 1',
                            'env.DXMT_WSI_MONITOR_IDENTITY = 1', 'env.DXMT_WSI_MODE_TABLE = 1',
                            'env.MADEIRA_INPUT_FOREGROUND = 1', 'env.MADEIRA_WGI_HOST_PADS = 1',
                            'env.MADEIRA_LOCK_ORPHAN = stamped', 'env.MADEIRA_SRV_FGETPATH = 1',
                            'env.WINEDEBUG = fixme-input',
                            # Version 17 (2026-10-23, build 591): the Dock start's MFC link; a Dock session of this game cannot start without it
                            'env.MADEIRA_MFC_DOCK = 1'], hzd['lines']
rca = presets['ratchet-clank-rift-apart']
mm = presets['marvels-spider-man-miles-morales']
smr = presets['marvels-spider-man-remastered']   # 2026-10-23: the owner's latest Spider-Man settings (quiet-log, mip0-full, swap lines)
sm2 = presets['marvels-spider-man-2']
mcd2 = presets['minecraft-dungeons-2']   # 2026-10-24 (thebcd69/bcd-games#16 by le0-VV): the PR's recipe, quiet-log included
assert not any(line.startswith('env.MADEIRA_SRV_FGETPATH')
               for p in presets.values() if p not in (hzd, hfw, rca, sm2) for line in p['lines']), \
    'the build 494 fgetpath switch is the two Horizon games\', Rift Apart\'s and Spider-Man 2\'s only'
assert not any(line.startswith('quiet-log')
               for p in presets.values() if p not in (hzd, hfw, rca, mm, smr, sm2, mcd2, presets['the-last-of-us-part-1']) for line in p['lines']), \
    'quiet-log is the two Horizon games\', Rift Apart\'s, the three Spider-Man games\', Minecraft Dungeons II\'s and The Last of Us Part I\'s only'
assert hzd['version'] == 18 and hzd['switches'] == 'avx: false, nvidia: false, wineVCRT: false, fastSync: true, fpsMode: 3, display: "fit"', hzd
assert not any(line.startswith(('d3d12-wave-ops', 'd3d12-raw-typed-views', 'typed-uav-atomic', 'ignore-volatile-metadata',
                                 'env.FEX_MEMCPYSETTSOENABLED = 1', 'env.FEX_STRICTINPROCESSSPLITLOCKS'))
               for ident, p in presets.items() if ident != 'osu' for line in p['lines']), 'the build 484 experiment is in no list'
# Round 625 (owner's item 16, agent A S13; osu! SV6C4C): osu! alone tries the ordered vector and block-copy accesses (the game page's
# "Compatibility" FEX preset) as an experiment, after its two diagnostics; nothing else of the build 484 experiment.
_osu = presets['osu']
assert _osu['version'] == 2 and _osu['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_GUEST_LOG = all',
                                                      'env.FEX_VECTORTSOENABLED = 1', 'env.FEX_MEMCPYSETTSOENABLED = 1'], _osu
assert _osu['line_builds'][-2:] == [(0, 1000000000), (619, 1000000000)], _osu['line_builds']
assert not any(line.startswith('clear-rects')
               for p in presets.values() if p is not hzd for line in p['lines']), 'clear-rects is Horizon Zero Dawn\'s only'
assert not any(line.startswith('pso-lazy-libs')
               for p in presets.values() if p not in (hzd, hfw, rca, sm2, presets['the-last-of-us-part-1']) for line in p['lines']), \
    'pso-lazy-libs is the two Horizon games\', Rift Apart\'s, Spider-Man 2\'s and The Last of Us Part I\'s only'
assert not any(line.startswith(('skin-check', 'skin-dump', 'fence-strict', 'vis-trace', 'readback-far', 'desc-guard', 'readback-swap',
                                 'static-cbv', 'env.FEX_VECTORTSOENABLED = 1'))
               for ident, p in presets.items() if ident != 'osu' for line in p['lines']), 'the build 482-491 experiments are in no list'   # osu!: round 625, below
# Ghost of Tsushima, version 2 (build 492): Horizon Zero Dawn's proven typed-view fix, with the census.
# Version 3 (build 515, the owner's working list): the ec-hook reporter off, a 4 GB swap file, and
# thread stacks that may take the kernel's pick (a thread the game could not create froze it, 15:39).
got = presets['ghost-of-tsushima']
# Version 5 (owner, 2026-11-01): the swap file in broad mode (swap-mode = 2, swap-min-mb = 8) and 1 GB (was 4 GB); the rest unchanged.
assert got['lines'][2:] == ['dxil-tess = 0', 'sampler-reduction = 3', 'ind-count = 6000', 'typed-view-align = 16',
                            'typed-view-shadow = 1', 'view-census = 1', 'swap-mode = 2', 'swap-min-mb = 8', 'swap-mb = 1024',
                            'env.MADEIRA_PAD_MODE = hid', 'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_THREAD_STACK_SPILL = 1'], got['lines']
assert got['version'] == 5, got['version']   # 4: 30 FPS + tip (build 622); 5: broad swap, 1 GB
assert got['switches'] == ('avx: true, nvidia: true, wineVCRT: false, fastSync: true, semaphoreFastPath: false, fpsMode: 3, '
                           'resolution: "1280x720", display: "fit"'), got['switches']
assert not any(line.startswith('typed-view-rgb32') for p in presets.values() if p not in (hfw, rca)
               for line in p['lines']), 'typed-view-rgb32 is HFW\'s and Rift Apart\'s only'
assert not any(line.startswith('mip0-full') for p in presets.values() if p not in (hfw, rca, mm, smr, sm2)
               for line in p['lines']), 'mip0-full is HFW\'s, Rift Apart\'s and the three Spider-Man games\' only'
# Ratchet & Clank: Rift Apart, version 1 (2026-10-14): not yet seen running (a tester's first try on 531 ended
# seconds after start with AVX off). HFW v5's general lines: no Decima typed-view alignment or copies, no
# rp-carry, no eco; AVX and NVIDIA on.
assert rca['lines'][2:] == ['vram-mb = 2048', 'swap-mb = 8192', 'swap-mode = 2', 'swap-min-mb = 1', 'swap-images = 1',
                            'typed-view-rgb32 = 1', 'mip0-full = 1', 'quiet-log = 1', 'pso-lazy-libs = 1', 'fence-early = 1',
                            'env.MADEIRA_DXGI_SRC = 1', 'env.MADEIRA_DXGI_BUDGET_EVENTS = 1', 'env.MADEIRA_SWAP_MIN_KB = 64',
                            'env.MADEIRA_SWAP_RESERVE_MAX_MB = 9216', 'env.MADEIRA_INPUT_FOREGROUND = 1',
                            'env.MADEIRA_WGI_HOST_PADS = 1', 'env.MADEIRA_LOCK_ORPHAN = stamped', 'env.MADEIRA_SRV_FGETPATH = 1',
                            'env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FREE_DELAY_MS = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1',
                            'env.MADEIRA_PAD_MODE = hid', 'env.MADEIRA_LEAN_DIAG = 1', 'env.MADEIRA_JUMBO_HALF = 1',
                            'env.MADEIRA_CAGE_RELEASE = 1', 'env.MADEIRA_ALIAS_RELEASE = 1', 'env.LC_ALL = en_US.UTF-8',
                            'env.WINEDEBUG = err+all,err-virtual,fixme-all', 'env.MADEIRA_VA_PRESSURE_GAP_OK = 1'], rca['lines']
# Version 2 (build 550): env.MADEIRA_JUMBO_HALF, the owner's 549 try (22:07:15) ran out of 8 GB holes for
# the engine's arena probes after the intro videos. Rift Apart's only.
# Version 3 (build 550, 23:21:48, the game ran): env.MADEIRA_CAGE_RELEASE, the 8 GB V8 cage holdback goes to
# the guest band when it runs out (R6025 at 10-43 s before: secur32.dll found no VA). Rift Apart's only.
# Version 4 (build 553, 10:43:45 and 10:45:10: R6025 again): env.LC_ALL = en_US.UTF-8 back. v3 had left it
# out, and without it the game throws right after loading a non-English code page (857) (as on 550 22:49:00).
# Version 5 (build 555, 12:32:19: the save that froze on 553 loaded): env.MADEIRA_ALIAS_RELEASE, the JIT pool
# records of a released arena go with it (553 11:21:36 and 11:22:59 froze on the stale ones).
# Version 6 (owner, 2026-10-16, the game set aside): the owner's 558 run (15:58:00) line for line -- vram-mb 2048 and
# swap-mb 1024 as the owner ran them from 553 on, fence-early, and env.MADEIRA_VA_PRESSURE_GAP_OK (8 "not latched",
# 0 [steer], 5.45 GB peak, where 13:23 without it had 15 [steer] and 6.9 GB).
RCA_OWN = {'env.MADEIRA_JUMBO_HALF = 1', 'env.MADEIRA_CAGE_RELEASE = 1', 'env.MADEIRA_ALIAS_RELEASE = 1',
           'env.LC_ALL = en_US.UTF-8', 'fence-early = 1', 'env.MADEIRA_VA_PRESSURE_GAP_OK = 1'}
# Version 7 (owner, 2026-10-28): swap-mb = 8192; from build 622 swap-mb caps broad mode's disk for every commit (check-swap-cap.py),
# and 1024 would have kept in memory what the 2026-10-16 runs put on the disk (0.9-2.5 GB).
assert rca['version'] == 8, rca['version']   # 8: tip (build 622)
assert set(rca['lines'][2:]) - RCA_OWN - {'vram-mb = 2048', 'swap-mb = 8192'} < set(hfw['lines'][2:]), \
    'Rift Apart\'s lines are a subset of HFW\'s, apart from its own lines and its vram-mb / swap-mb values'
assert not any(line.startswith(('env.MADEIRA_JUMBO_HALF', 'env.MADEIRA_CAGE_RELEASE', 'env.MADEIRA_ALIAS_RELEASE',
                                'env.LC_ALL', 'fence-early', 'env.MADEIRA_VA_PRESSURE_GAP_OK')) for p in presets.values()
               if p is not rca for line in p['lines'] if not (p is sm2 and line in ('env.MADEIRA_JUMBO_HALF = 1', 'env.MADEIRA_CAGE_RELEASE = 1', 'env.MADEIRA_ALIAS_RELEASE = 1', 'env.LC_ALL = en_US.UTF-8', 'env.MADEIRA_VA_PRESSURE_GAP_OK = 1', 'fence-early = 2'))
               and not (p is presets['dying-light'] and line == 'env.LC_ALL = en_US.UTF-8')
               # round 626 (agent G1 S14): Dead Island DE / Riptide DE, Dying Light's engine and stop (DCXRHJ)
               and not (p is presets['dead-island-definitive'] and line == 'env.LC_ALL = en_US.UTF-8')
               # round 624 (agent C, VCBB6X): The Witcher 3 asks for 32 GB in one piece and goes on with a NULL when refused; jumbo-half
               # (with its small-map step of build 624) gives it the half. Its only line of the six.
               and not (p is presets['the-witcher-3'] and line == 'env.MADEIRA_JUMBO_HALF = 1')
               # round 626 (agent G1 S11): Cyberpunk 2077, the same 32/64 GB reserve experiment
               and not (p is presets['cyberpunk-2077'] and line == 'env.MADEIRA_JUMBO_HALF = 1')
               # round 630 (agent T1 S31, Q335M7): PEAK started from its own folder; auto-tune found and kept cage-release, "Runs good"
               and not (p is presets['peak'] and line == 'env.MADEIRA_CAGE_RELEASE = 1')
               # 2026-11-10 (build 650, the owner's start of 08:11): The Last of Us Part I ran out of Wine's band (an 8 MB thread stack)
               # with the unclaimed cage holdback holding half of it
               and not (p is presets['the-last-of-us-part-1'] and line in ('env.MADEIRA_CAGE_RELEASE = 1', 'env.MADEIRA_CAGE_RELEASE = 2'))
               # build 666 (pull request #55, bogsen's tested Trackmania settings): alias-release in the JIT pool
               and not (p is presets['trackmania'] and line == 'env.MADEIRA_ALIAS_RELEASE = 1')), \
    'jumbo-half, cage-release, alias-release, LC_ALL, fence-early and va-pressure-gap are Rift Apart\'s and Spider-Man 2\'s only (LC_ALL: Dying Light\'s and Dead Island DE\'s too; jumbo-half: The Witcher 3\'s and Cyberpunk 2077\'s too; cage-release: PEAK\'s and The Last of Us Part I\'s too; alias-release: Trackmania\'s too)'
# 2026-10-23 (owner: the list carries the latest Spider-Man settings, not running yet)
# v3 (owner, 2026-10-28): pso-warm = 2 (the 621 stutter in a new area was pipelines built at their first draw; the owner found it
# smooth with it), 30 FPS and the tip.
assert smr['version'] == 3 and smr['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'mip0-full = 1',
                                                    'quiet-log = 1', 'write-buffer-immediate = 1', 'pso-warm = 2'], smr
assert smr['switches'] == 'avx: false, nvidia: true, wineVCRT: false, fpsMode: 3, display: "fit"', smr['switches']
assert sm2['version'] == 8 and sm2['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1',
                                                    'env.MADEIRA_JUMBO_HALF = 1', 'env.MADEIRA_CAGE_RELEASE = 1',
                                                    'env.MADEIRA_ALIAS_RELEASE = 1', 'env.LC_ALL = en_US.UTF-8',
                                                    'env.MADEIRA_VA_PRESSURE_GAP_OK = 1', 'env.MADEIRA_SRV_FGETPATH = 1',
                                                    'env.MADEIRA_LEAN_DIAG = 1', 'env.MADEIRA_FREE_DELAY_MS = 0',
                                                    'env.MADEIRA_ECO_NATIVE = 1', 'env.FEX_TSOENABLED = 0',
                                                    'env.FEX_VECTORTSOENABLED = 0', 'env.FEX_MEMCPYSETTSOENABLED = 0',
                                                    'env.WINEDEBUG = err+all,err-virtual,fixme-all', 'mip0-full = 1',
                                                    'quiet-log = 1', 'pso-lazy-libs = 1', 'fence-early = 2',
                                                    'fence-poll-backoff = 64', 'fence-chain = 6', 'rp-carry = 1',
                                                    'swap-mb = 2048', 'swap-mode = 2', 'swap-min-mb = 16'] and sm2['switches'] == 'avx: true, nvidia: true, wineVCRT: false, fastSync: true, fpsMode: 3, display: "fit"', sm2
assert rca['version'] == 8 and rca['switches'] == ('avx: true, nvidia: true, wineVCRT: false, fastSync: true, fpsMode: 3, '
                                                   'display: "fit"'), rca
# (The Last of Us Part I v21, build 656 only: view-census = 1, log only, names its R32G32B32 typed buffer views.)
assert not any(line.startswith(('view-census', 'typed-view-align', 'typed-view-shadow'))
               for p in presets.values() if p not in (hzd, got, hfw) for line in p['lines']
               if not (p is presets['the-last-of-us-part-1'] and line == 'view-census = 1')), \
    'the typed-view fix is HZD\'s, GoT\'s and HFW\'s only (TLOU: the census line alone)'
# Crysis Remastered, version 1 (build 528, 2026-10-13 22:08, the owner: it ran perfectly): the standard
# list's line with every switch off, at Fit.
crysis = presets['crysis-remastered']
assert crysis['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'], crysis['lines']
assert crysis['version'] == 2 and crysis['switches'] == 'avx: false, nvidia: false, wineVCRT: false, fpsMode: 3, display: "fit"', crysis
# Crysis 2 and 3 Remastered, version 1 (owner, 2026-10-15; not yet run with them): build 540's tries stopped with
# AVX off (Crysis 2) and in Microsoft's msvcp140 (Crysis 3), so AVX on, and Wine's C++ runtime for Crysis 3.
c = presets['crysis-2-remastered']
assert c['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'], c['lines']
assert c['version'] == 2 and c['switches'] == 'avx: true, nvidia: false, wineVCRT: false, fpsMode: 3, display: "fit"', c
# Crysis 3 Remastered, version 2 (547, 15:08:17): the same stop; the game's own x64 vcruntime140.dll next to Wine's
# ARM64EC msvcp140. env.MADEIRA_APP_DLL_SHADOW refuses that copy; Wine's C++ runtime switch off again.
c = presets['crysis-3-remastered']
assert c['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_APP_DLL_SHADOW = vcruntime140.dll'], c['lines']
assert c['version'] == 3 and c['switches'] == 'avx: true, nvidia: false, wineVCRT: false, fpsMode: 3, display: "fit"', c
# Round 624 (agent E2, S1): Outlast's OLGame.exe dies in msvcp100's start because Wine's ARM64EC msvcp100 calls the game's own x64 msvcr100
# (056DW5, 5KK967, ZEJDSW, 4GV864; every log of the game); its list takes Wine's msvcr100 and msvcp100 together.
assert presets['outlast']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_APP_DLL_SHADOW = msvcr100.dll;msvcp100.dll',
                                           'env.MADEIRA_D3D9_X64 = dxmt'], presets['outlast']['lines']
assert not any(line.startswith('env.MADEIRA_APP_DLL_SHADOW') for p in presets.values() if p is not c and p is not presets['outlast']
               and p is not presets['hitman-contracts'] and p is not presets['guacamelee-gold']
               for line in p['lines']), \
    'the app-local DLL shadow is Crysis 3 Remastered\'s, (round 624) Outlast\'s and (round 630, 32-bit msvcrt) Hitman: Contracts\' and Guacamelee\'s only'
for _id in ('hitman-contracts', 'guacamelee-gold'):   # round 630 O2 S1: the i386 branch of the key exists from build 630
    assert presets[_id]['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_APP_DLL_SHADOW = msvcrt.dll'] and presets[_id]['line_builds'][-1] == (630, 1000000000), _id
# Microsoft Flight Simulator 2024, version 1 (for build 538): being brought up. Build 534 stopped in the loader
# (srvcli.dll missing, 2026-10-14 20:27); the owner's test settings: the standard line, AVX and NVIDIA on, Fit.
# Version 2: on 538 (21:20) the JIT pool ran out at CoherentGTCore.dll, so pure-x64 images get no pool copy.
# Version 3: on 538 (21:41) the game asked for a feature level 12_1 device; d3d12-fl-12-1 claims it (539, cancelled).
# Version 4: d3d12-sm-6-7 too; the game requires shader model 6.7 (540).
# Version 5: 540 stopped with the game's "FiberError"; env.MADEIRA_FIBER_TRACE = 1 logged the fiber calls (541's test).
# Version 6 (owner, 2026-10-15): the trace leaves the list; MSFS 2024's fibers are its own (547), the game is on hold.
msfs = presets['msfs-2024']
assert msfs['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'd3d12-fl-12-1 = 1',
                             'd3d12-sm-6-7 = 1'], msfs['lines']
assert not any(line.startswith('env.MADEIRA_FIBER_TRACE') for p in presets.values() for line in p['lines']), \
    'the fiber trace is a diagnostic, in no list'
assert not any(line.startswith(('d3d12-fl-12-1', 'd3d12-sm-6-7')) for p in presets.values() if p is not msfs for line in p['lines']), \
    'd3d12-fl-12-1 and d3d12-sm-6-7 are MSFS 2024\'s only'
assert msfs['version'] == 6 and msfs['switches'] == 'avx: true, nvidia: true, wineVCRT: false, display: "fit"', msfs
# Counter-Strike 2, version 1 (owner, 2026-10-16; not yet run): Direct3D 11 through DXMT like Crysis Remastered, the
# standard line, every switch off (CS2 needs SSE4.2, which FEX reports, and no AVX). Version 2 (owner's runs,
# 2026-10-20): the JIT pool shrank and filled while cs2.exe loaded; pool-split = 1 started it.
cs2 = presets['counter-strike-2']
assert cs2['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'pool-split = 1'], cs2['lines']
assert cs2['version'] == 2 and cs2['switches'] == 'avx: false, nvidia: false, wineVCRT: false, display: "fit"', cs2
# Spelunky 2 and Albion Online's launcher, version 1 (2026-10-20 logs J2YJF8, BYBFCH, PGKTDD): the same full pool;
# the standard line plus the split pool, every switch off.
# Spelunky 2 version 2 (2026-10-21, logs XKGV37 / JBNAZ1): plus the two DXMT monitor lines RDR2's list uses.
# Spelunky 2 version 3 (round 579): NOCOPY instead of the split pool (JBNAZ1 got furthest with NOCOPY alone; the 558 MiB
# exe fits no split-pool region).
q = presets['spelunky-2']
# Spelunky 2 version 4 (round 626, agent U2 S5; ZR4NTC, 9BHTK8): the hinted-reservation storm key from build 626.
assert q['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.DXMT_WSI_MONITOR_IDENTITY = 1',
                          'env.DXMT_WSI_MODE_TABLE = 1', 'env.MADEIRA_HINT_STORM_N = 4096'], q['lines']
assert q['line_builds'][-1] == (626, 10 ** 9), q['line_builds']
assert q['version'] == 4 and q['switches'] == 'avx: false, nvidia: false, wineVCRT: false, display: "fit"', q
assert {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576} in next(r for r in recs['rules'] if r['id'] == 'spelunky-2')['config']
for ident, extra, ver in (('albion-online', [], 1),):
    q = presets[ident]
    assert q['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'pool-split = 1'] + extra, (ident, q['lines'])
    assert q['version'] == ver and q['switches'] == 'avx: false, nvidia: false, wineVCRT: false, display: "fit"', q
# Warcraft II BNE, version 1 (tester's build 559 logs, 2026-10-16): the standard line and plain RWX memory for its
# self-modifying blitters, every switch off.
wc2 = presets['warcraft-2-bne']
assert wc2['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'], wc2['lines']
assert wc2['version'] == 1 and wc2['switches'] == 'avx: false, nvidia: false, wineVCRT: false, display: "fit"', wc2
# Breakneck, version 1 (the owner's build 562 runs, 2026-10-17): an old 32-bit Unity game; the same plain RWX memory
# for Mono's JIT chunks, every switch off.
bn = presets['breakneck']
assert bn['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'], bn['lines']
assert bn['version'] == 1 and bn['switches'] == 'avx: false, nvidia: false, wineVCRT: false, display: "fit"', bn
# Round 624 (agent D2, PA7PQB): From the Darkness, a 32-bit Unity game whose Mono call-site patcher wrote through the store emulator
# 92,000 times a second (3.4 FPS), gets the plain RWX memory Aegis Defenders runs with.
assert presets['from-the-darkness']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'], presets['from-the-darkness']['lines']
# Round 626 (agent P S9, 641PEM): Power Drill Massacre, a 32-bit Unity game whose Mono code emitter took 10.19 M store exceptions in
# 305 s, gets the same line.
assert presets['power-drill-massacre']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1', 'env.MADEIRA_WG_VPROC = 1'], presets['power-drill-massacre']['lines']   # v2: round 626 V
# Round 626 (agent U2 S3, FFTMY3): Overcooked! 2, Mono's unaligned atomic swap on its RWX chunk, the same line.
assert presets['overcooked-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'], presets['overcooked-2']['lines']
# Round 630 (agent T2 S10, CKCAAD): The Darkside Detective: A Fumble in the Dark, a 32-bit Unity game with 17 M emulated stores, the same line.
assert presets['the-darkside-detective-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'], presets['the-darkside-detective-2']['lines']
# Round 632 (D1.9, upstream's device test "works perfect"): The Escapists 2, a 32-bit Unity game on its own old mono.dll, the same line; the rule is for build 632 on.
assert presets['the-escapists-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'] \
    and presets['the-escapists-2']['line_builds'][3] == (563, 1000000000), presets['the-escapists-2']
assert not any(line.startswith('env.MADEIRA_WOW_RWX_PLAIN') for p in presets.values()
               if p not in (wc2, bn, presets['pwaat'], presets['from-the-darkness'], presets['power-drill-massacre'], presets['overcooked-2'],
                            presets['the-darkside-detective-2'], presets['the-escapists-2'])
               for line in p['lines']), \
    'plain RWX memory is Warcraft II\'s, Breakneck\'s, PWAAT\'s, From the Darkness\'s, Power Drill Massacre\'s, Overcooked! 2\'s, The Darkside Detective 2\'s and The Escapists 2\'s only'
print('PASS: RDR2 (Steam) is the owner\'s 463 list plus the 466, 467, 470, 472, 475, 476, 480 and 514 test lines and the AVX pin (v11), line for line with its switches (720 lines of this screen), and outside Steam the same without the Dock lines, with the ec-hook reporter off (v1); GTA V Enhanced keeps its tested lines plus the stamped orphan-lock mode (v2) and, from Steam, the VC++ engine block (v3) and the AVX pin (v4), GoW its tested lines; Horizon Zero Dawn has build 491\'s proven list plus build 494\'s frame-rate switches (v16), GoT the owner\'s build 515 list (v3); Horizon Forbidden West its eleventh try\'s list with the aligned copies on and discarded targets loaded (v4: float3 views get a copy too; v5: MipLevels 0 textures get their full chain); Rift Apart HFW\'s general lines with AVX and NVIDIA on (v1); GTA V Legacy from Steam the owner\'s DirectX 11 lines (v1), without vram-mb and swap-mb and with the 3 GB RAM swap only under 12 GB of RAM (v2) and the AVX pin (v3); Crysis Remastered the standard line with every switch off (v1); Crysis 3 Remastered with its own vcruntime140.dll refused (v2); MSFS 2024 the standard line with AVX and NVIDIA on (v1), pure-x64 images without a pool copy (v2), feature level 12_1 (v3), shader model 6.7 (v4), the fiber trace (v5), then without it (v6); Counter-Strike 2 the standard line with every switch off (v1), then the split pool (v2); Spelunky 2 and Albion Online the split pool (v1); Warcraft II BNE plain RWX memory (v1); Breakneck the same (v1); every other game the standard list (v1)')

# Megabonk v2 (round 620, thebcd69/bcd-games#18 and #25, tested by the reporter on build 614): the Windows.Gaming.Input pad and the real
# SuspendThread the IL2CPP GC needs when a match starts; the second only for build 620, which lets a downloaded list set it.
assert presets['megabonk']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1', 'env.MADEIRA_WGI_HOST_PADS = 1',
                                             'env.MADEIRA_REAL_SUSPEND = 1'] and presets['megabonk']['version'] == 2, presets['megabonk']
assert presets['megabonk']['line_builds'][-1] == (620, 1000000000), presets['megabonk']['line_builds']
assert presets['no-im-not-a-human']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'] and presets['no-im-not-a-human']['version'] == 1, presets['no-im-not-a-human']
# Round 630 (agent T2 S14): v2 adds DXMT's auto mip clamp (build 625) for the scene loads that end at the memory limit.
assert presets['over-the-hill']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1', 'env.MADEIRA_MIP_CLAMP_AUTO = 1'] \
    and presets['over-the-hill']['version'] == 2 and presets['over-the-hill']['line_builds'][-1] == (625, 1000000000), presets['over-the-hill']
assert presets['fort-solis']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = dxva2'] and presets['fort-solis']['version'] == 1, presets['fort-solis']
assert presets['dragon-ball-sparking-zero']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = dxva2'] and presets['dragon-ball-sparking-zero']['version'] == 1, presets['dragon-ball-sparking-zero']
# Round 624 (agent B S6, MMJZ8K): FINAL FANTASY VII's .NET launcher shows its own exception box; the diagnostic logs the box's details pane.
# Round 624 (Discord: "NoDriver calling waveOutOpen"): v2 adds BCD's default WINEDEBUG with warn+winmm (err-virtual kept), build 624 on.
# Round 630 (agents D S3 and O3 S1, 03ZW5E): v3 adds the Message window class in every program, build 630 on.
assert presets['final-fantasy-vii-steam']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WIN_TEXT = 1',
                                                           'env.WINEDEBUG = err+all,err-virtual,fixme-d3dcompiler,warn+winmm',
                                                           'env.MADEIRA_MESSAGE_CLASS = 1'] \
    and presets['final-fantasy-vii-steam']['version'] == 3 \
    and presets['final-fantasy-vii-steam']['line_builds'][-3:] == [(624, 1000000000), (624, 1000000000), (630, 1000000000)], presets['final-fantasy-vii-steam']
# Round 630 (agent O3, the owner's J0R6MM): Messiah gets the Message window class (630) and winmm/MCI warnings for its cutscenes (624).
assert presets['messiah']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_MESSAGE_CLASS = 1',
                                           'env.WINEDEBUG = err+all,err-virtual,fixme-d3dcompiler,warn+winmm,warn+mci,fixme+mci'] \
    and presets['messiah']['version'] == 1 \
    and presets['messiah']['line_builds'][-2:] == [(630, 1000000000), (624, 1000000000)], presets['messiah']
assert presets['animal-well']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = xpsprint', 'present-lum = 1'] and presets['animal-well']['version'] == 2, presets['animal-well']
# v2 (round 624, agent E1, GBQRKH): the Epic build's program is 451.9 MiB, 3.7 MiB more than v1's 448 MB window; 512 MB holds both programs.
assert presets['hogwarts-legacy']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 512'] and presets['hogwarts-legacy']['version'] == 2, presets['hogwarts-legacy']
assert presets['metal-gear-solid-v']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 176', 'env.MADEIRA_WIN64_FRESH = 1'] and presets['metal-gear-solid-v']['version'] == 2, presets['metal-gear-solid-v']   # round 668 (G3 S10): v2 adds the rebuilt 64-bit set (the [wintrust] lines)
assert presets['stellar-blade-demo']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 320', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'] and presets['stellar-blade-demo']['version'] == 2, presets['stellar-blade-demo']
assert presets['star-wars-galactic-racer']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'exe-window-mb = 496', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'] and presets['star-wars-galactic-racer']['version'] == 2, presets['star-wars-galactic-racer']
assert presets['denshattack']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_VCRT_ARM64_KEY = 1'] and presets['denshattack']['version'] == 1, presets['denshattack']
# v3 (round 620, J4DADQ/TQ3VF6): the 474.1 MiB relocation-stripped game exe needs a 496 MB window at 0x140000000.
assert presets['final-fantasy-resonance-demo']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_VCRT_ARM64_KEY = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'exe-window-mb = 496'] and presets['final-fantasy-resonance-demo']['version'] == 3, presets['final-fantasy-resonance-demo']
# Round 620 (2026-10-28): twelve new lists, each from the round's logs or a tester's report on GitHub (notes in the list). A line that
# needs build 620 (the gamingtcui DLL, the real-suspend switch a download may set) carries minBuild 620; the others reuse older keys.
_r620 = {
    'forza-horizon-4': ['env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_OPTIN_DLLS = dxva2,gamingtcui'],
    'tiny-tinas-wonderlands': ['env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_OPTIN_DLLS = sensapi', 'd3d12-pipeline-library = 1'],
    'far-cry-3': ['env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1'],
    'barotrauma': ['env.DOTNET_GCRegionRange = 400000000'],
    'slay-the-spire-2': ['env.DOTNET_GCRegionRange = 400000000'],
    'resident-evil-3': ['env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod'],
    'marvel-cosmic-invasion': ['env.MADEIRA_WGI_HOST_PADS = 1'],
    'haste': ['env.MADEIRA_WGI_HOST_PADS = 1', 'dxmt = d3d11.mipClampBC=1'],
    'big-walk': ['env.MADEIRA_REAL_SUSPEND = 1'],
    'ball-x-pit': ['env.MADEIRA_REAL_SUSPEND = 1'],
    'just-volleyball-demo': ['d3d12-typed-uav-load = 1'],
    'farming-simulator-22-epic': ['env.BCD_EPIC_HOST_START = 1'],
}
# Round 624 (agent E2, S2a: RN1Z90, JVJQNH): Slay the Spire 2 v2 also runs its 853 MB program from its image on the first start.
_r620['slay-the-spire-2'] = _r620['slay-the-spire-2'] + ['env.MADEIRA_X64_IMAGE_NOCOPY = 1']
# Round 624 (agent E1 S9, Far Cry 3's updater): v2 logs the failed registry requests (MADEIRA_REG_TRACE, build 624). Marvel Cosmic Invasion v2
# (Discord W6): the program match no longer needs a Steam copy (the ParisEngine.dll check beside it stays); its lines are unchanged.
_r620['far-cry-3'] = _r620['far-cry-3'] + ['env.MADEIRA_REG_TRACE = 1']
# Build 652: v3 shows DXMT's DXGI an AMD adapter (the clear-value assumption), splits the pool with its retry, plays the plain 10 ms audio beat, and
# turns on the four Ubisoft Connect switches of build 652 the game was played with.
_r620['far-cry-3'] = _r620['far-cry-3'] + ['dxmt = dxgi.customVendorId=1002;dxgi.customDeviceId=7340', 'pool-split = 1', 'pool-split-retry = 1',
                                           'env.MADEIRA_AUDIO_LEAD_MS = 0', 'env.MADEIRA_POOL_CODE_FOREGROUND = 1', 'env.MADEIRA_SLEEP_KERNEL_APC = 1',
                                           'env.MADEIRA_WOA_RECHECK = 1', 'env.MADEIRA_KILL_REAP = 1', 'env.MADEIRA_SELF_WRITE = 1',
                                           'env.MADEIRA_FEX_SPLIT_LOCK = 1']
# Round 624 (agent E2, S2b: BMVD7C): v3 serves Godot 4.5's composition swap chain on the game's window (build 624).
_r620['slay-the-spire-2'] = _r620['slay-the-spire-2'] + ['env.MADEIRA_DXGI_SRC = 1', 'env.MADEIRA_DXGI_COMPOSITION = 1', 'env.MADEIRA_OPTIN_DLLS = dcomp']
# Round 625 (agent L4 S1-a: ZXCXT5, BMVD7C): v4 switches the .NET runtime's write-xor-execute code memory off (the fail-fast at its write
# barrier, c0000602) and gives the 32-bit LDADDAL emulation auto-tune added to every log that went further (build 608).
_r620['slay-the-spire-2'] = _r620['slay-the-spire-2'] + ['env.DOTNET_EnableWriteXorExecute = 0', 'env.MADEIRA_ANON_LDADDAL32 = 1']
# 2026-11-01 (58D8SD build 626, 1R1NCG build 625): v5 gives the game its own keyed event (RtlRunOnceComplete, Control's line) from build 624,
# the build whose list policy takes the key.
_r620['slay-the-spire-2'] = _r620['slay-the-spire-2'] + ['env.MADEIRA_KEYED_EVENT_PER_PROCESS = 1']
# Round 668 (T1 S2, G2 S9; PE74HK, D6J99X): v4 lets UplayService's pending poll deliver its completions, frees 8 MB of call-ret region
# per 64-bit thread and gives an ended program's emulator views back.
_r620['far-cry-3'] = _r620['far-cry-3'] + ['env.MADEIRA_OVERLAPPED_SYSTEM_APC = 1', 'env.MADEIRA_FEX_CALLRET_RESERVE_KB = 64',
                                           'env.MADEIRA_FEX_ARENA_REAP = 1']
_r620_v = {'slay-the-spire-2': 5, 'far-cry-3': 4, 'marvel-cosmic-invasion': 2}
for _id, _lines in _r620.items():
    assert presets[_id]['version'] == _r620_v.get(_id, 1) and presets[_id]['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'] + _lines, (_id, presets[_id])
assert presets['slay-the-spire-2']['line_builds'][-7:] == [(576, 1000000000), (624, 1000000000), (624, 1000000000), (624, 1000000000),
                                                          (576, 1000000000), (608, 1000000000), (624, 1000000000)], presets['slay-the-spire-2']['line_builds']
assert presets['far-cry-3']['line_builds'][-14:] == [(624, 1000000000), (577, 1000000000), (0, 1000000000), (598, 1000000000)] + [(652, 1000000000)] * 7 + [(666, 1000000000), (631, 1000000000), (668, 1000000000)], \
    presets['far-cry-3']['line_builds']
for _id, _line in (('forza-horizon-4', 'env.MADEIRA_OPTIN_DLLS = dxva2,gamingtcui'), ('big-walk', 'env.MADEIRA_REAL_SUSPEND = 1'),
                   ('ball-x-pit', 'env.MADEIRA_REAL_SUSPEND = 1')):
    _i = presets[_id]['lines'].index(_line)
    assert presets[_id]['line_builds'][_i] == (620, 1000000000), (_id, presets[_id]['line_builds'])
# Round 620, after the Discord reports: two 64-bit/32-bit Direct3D 11 fixes that need build 620's DXMT. F1 2020 is 64-bit, so its line
# selects d3d11-src.dll (the only 64-bit d3d11.dll with BCD's patches); Need for Speed: The Run is 32-bit and needs only the switch.
for _id, _line in (('f1-2020', 'env.MADEIRA_D3D11_SRC = 1'), ('need-for-speed-the-run', 'env.MADEIRA_BUFFER_RTV_EMPTY = 1')):
    _extra = ['env.MADEIRA_PAUSE_IN_BACKGROUND = 1'] if _id == 'f1-2020' else []
    assert presets[_id]['version'] == (3 if _id == 'f1-2020' else 1) and presets[_id]['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', _line] + _extra, (_id, presets[_id])   # F1 2020 v3: any copy (round 624)
    assert presets[_id]['line_builds'][presets[_id]['lines'].index(_line)] == (620, 1000000000), (_id, presets[_id]['line_builds'])
# F1 2020 v2 (owner, 2026-10-28; it runs on 0.1.622, logs KV4KKE/TX41T6): the switches of the runs that worked, and the pause in the
# background from build 623 (the build whose allowedEnvNames has it); no swap line (6.7 GB at 1112x832).
assert presets['f1-2020']['line_builds'][-1] == (623, 1000000000) and presets['f1-2020']['switches'] == 'avx: false, nvidia: false, wineVCRT: true', presets['f1-2020']
assert '"MADEIRA_PAUSE_IN_BACKGROUND",   // build 623' in (app / 'GameRecommendationsList.swift').read_text()
# Resident Evil 3's program name is shared with another project's re3.exe: only beside the RE Engine's data file.
assert presets['resident-evil-3']['match']['programs'] == [{'name': 're3.exe', 'beside': 're_chunk_000.pak'}], presets['resident-evil-3']['match']
# MARVEL Cosmic Invasion's program is a generic Game.exe: only beside its engine (v2, round 624: in any library, not only Steam's; the owner's
# rule makes no difference between stores, and a copy added with the + button got no pad).
assert presets['marvel-cosmic-invasion']['match']['programs'] == [{'name': 'game.exe', 'beside': 'ParisEngine.dll'}]
# Farming Simulator 22's line matters only for an Epic start; the program is matched only outside a Steam library.
assert presets['farming-simulator-22-epic']['match'] == {'programs': [{'name': 'farmingsimulator2022.exe', 'steam': False}]}
# Round 626 (agent C S2; HWMBZ2, MKX1Z2): the heap address alignment from build 626 (the tip line is checked with the heavy games).
assert presets['clair-obscur-expedition-33']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'd3d12-heap-va-align = 1'] and presets['clair-obscur-expedition-33']['line_builds'][2:] == [(0, 1000000000), (576, 1000000000), (626, 1000000000)] and presets['clair-obscur-expedition-33']['version'] == 2 and presets['clair-obscur-expedition-33']['switches'] == 'fpsMode: 3', presets['clair-obscur-expedition-33']
# Build 579 (2026-10-21): the two Rockstar Launcher titles outside the GTA V / RDR2 lists (Send Logs 4GAWSA, MM0DAY: the Launcher's
# RockstarService.exe found no service manager, "[svc] Unable to open SC manager! (1722)"): GTA V's Launcher lines and no engine line.
_scm = {'line': 'env.MADEIRA_DOCK_GAME_SCM = 1', 'minBuild': 576}
# Round 620: Max Payne 3 starts the same Launcher (FXY57T, YXFHTE): the San Andreas DE lines, plus pool-split for the pool that shrank
# to 560 MB before RockstarService.exe's code buffers were refused.
assert presets['max-payne-3']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DOCK_GAME_SCM = 1', 'env.MADEIRA_FEX_AVX = 0',
    'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1', tbs630] and presets['max-payne-3']['version'] == 2
for _id in ('gta4-steam', 'gtasa-de-steam'):
    _rule = next(r for r in recs['rules'] if r['id'] == _id)
    # (no KEEP_ALIVE: GTA V's line, with no evidence in these logs; the lead left it out)
    # (GTA IV's version 2, 2026-10-23, adds Social Club's layout 2 after the AVX pin: the Launcher's browser had no PartitionAlloc pools in
    # J1J40D and 3JTHRV; San Andreas DE and RDR1 stay without it, unproven)
    _sc2 = ['env.MADEIRA_SC_PA_POOLS = 2'] if _id == 'gta4-steam' else []
    # (GTA IV's version 3, round 624, agent R S16: the pool lines of the other Rockstar lists and the 32-bit window's free-space line; none of
    # the 36 GTA IV Steam Dock sessions of the archive reached the game, 12 of 32 ran out of pool, and 151 Rockstar-chain sessions with these
    # lines had no pool exhaustion)
    _pool4 = ['pool-low = 1', 'pool-page-fit = 1', 'pool-split = 1', 'env.MADEIRA_POOL_HEAD_RESERVE_MB = 128', 'env.MADEIRA_POOL_LOW_IMAGES = 1',
              'env.MADEIRA_POOL_RECYCLE_IMAGES = 1', 'env.MADEIRA_WOW_MIN_FREE_GB = 2'] if _id == 'gta4-steam' else []
    # (GTA IV's version 4, round 626, agent R S2: the Launcher's whole log mirrored from build 626, for 9GYNAV's code 234)
    _diag626 = ['env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'env.MADEIRA_SRV_POLLOUT_GUARD = 1'] if _id == 'gta4-steam' else []   # + R S1 guard (v5)
    _slot630 = ['env.MADEIRA_WOW_PLACEHOLDER_SLOTS = 1'] if _id == 'gta4-steam' else []   # v6: round 630 agent R S4
    assert presets[_id]['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_DOCK_GAME_SCM = 1', 'env.MADEIRA_FEX_AVX = 0'] + _sc2 + [
                                         'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'] + _pool4 + _diag626 + _slot630 + [tbs630], presets[_id]
    assert presets[_id]['version'] == (8 if _id == 'gta4-steam' else 2) and presets[_id]['switches'] == '' and not presets[_id]['small'], presets[_id]
    # every line after the standard one goes to builds from 576 on; none of GTA V's engine, DXGI, adapter or pool lines (GTA IV: the layout only)
    assert all(isinstance(l, dict) and l.get('minBuild') == (630 if l.get('line', '').startswith('env.MADEIRA_WOW_PLACEHOLDER_SLOTS') else
                                                            626 if l.get('line', '').startswith(('env.MADEIRA_GUEST_LOG', 'env.MADEIRA_SRV_POLLOUT_GUARD')) else
                                                            579 if l.get('line') == tbs630 else 576)
               for l in _rule['config'][3:len(_rule['config']) - len(R631.get(_id, []))]), _id
    assert not any(k in ' '.join(l for l in presets[_id]['lines'] if l not in _pool4) for k in ('pool-split', 'DXGI', 'D3D11_SRC', 'KMT_ADAPTER',
                                                                  'DXMT_', 'LOCK_ORPHAN', 'EXECREQ_LEAVE', 'CHILD_ARGS', 'vc_redist')), _id
    assert ('SC_PA_POOLS' in ' '.join(presets[_id]['lines'])) == (_id == 'gta4-steam'), _id
assert _scm in next(r for r in recs['rules'] if r['id'] == 'gta4-steam')['config']
# Senua's Saga: Hellblade II has no list: the only log (XJ7Z6Y) was a copy outside Steam; its DLL and auto-tune rule are engine-level.
# Build 579 (2026-10-21): Unrailed! 2 (Send Log CR8H6H): a .NET 7+ garbage collector reserves 256 GB; DOTNET_GCRegionRange = 16 GB (hex), build 579 on.
assert presets['unrailed-2-back-on-track']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DOTNET_GCRegionRange = 400000000'] and presets['unrailed-2-back-on-track']['version'] == 1 and presets['unrailed-2-back-on-track']['switches'] == '', presets['unrailed-2-back-on-track']
assert {'line': 'env.DOTNET_GCRegionRange = 400000000', 'minBuild': 579} in next(r for r in recs['rules'] if r['id'] == 'unrailed-2-back-on-track')['config']
# Resident Evil 2, version 1 (2026-10-22; build 579 log re2-ipadm4-579: the ASF byte stream handler's DLL is missing and the game reads NULL after
# its first cutscene): BCD's 64-bit media decoders and the three opt-in DLLs, for build 580 and later; nothing else (docs/MEDIA.md, ASF and WMV).
assert presets['resident-evil-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod'] and presets['resident-evil-2']['version'] == 1 and presets['resident-evil-2']['switches'] == '', presets['resident-evil-2']
_re2 = next(r for r in recs['rules'] if r['id'] == 'resident-evil-2')
assert {'line': 'env.MADEIRA_WG_64BIT = 1', 'minBuild': 580} in _re2['config'] and {'line': 'env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod', 'minBuild': 580} in _re2['config'], _re2['config']
# Resident Evil 7 biohazard: the same failure chain (log 5MXS1S, build 576), the same two lines; only these two games list them
assert presets['resident-evil-7']['lines'][2:] == presets['resident-evil-2']['lines'][2:] and presets['resident-evil-7']['version'] == 1, presets['resident-evil-7']
assert [r['id'] for r in recs['rules'] if any(n in json.dumps(r['config']) for n in ('mfasfsrcsnk', 'wmvdecod', 'wmadmod', 'MADEIRA_WG_64BIT'))] == ['resident-evil-2', 'resident-evil-7', 'fallout-4', 'skyrim-special-edition', 'resident-evil-3', 'fallout-4-other', 'skyrim-special-edition-other', 'cult-of-the-lamb', 'hollow-knight-silksong', 'hollow-knight']  # Cult of the Lamb: round 668 (K1 S1); Silksong, Hollow Knight: round 626 V (their video lines, minBuild 626); Fallout 4 v2 (round 624): wmadmod alone, its xWMA voices and music (0PT2YV vs WRSNC8); Skyrim SE: wmadmod alone, its xWMA voice lines (2026-10-24); Resident Evil 3: RE2's lines (round 620)
# Build 580 list (2026-10-22, the tur580 log wave; docs/DURUM.md section 2): lists for games that fail today, each line from a log. Every
# line that names a key a download may set only from build 580 (FEX_X87REDUCEDPRECISION, MADEIRA_TLS_CLEAR_OWN_PROCESS, MADEIRA_VDCFG_PATH:
# build 579's policy does not know them and would reject the whole download) carries minBuild 580.
_std = 'env.MADEIRA_EC_HOOK_TRACE = 0'
_nocopy = 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'
for _id in ('blazblue-entropy-effect', 'dark-souls-iii', 'raidou-remastered'):   # Spider-Man Remastered: v2 (2026-10-23), pinned above
    # Dark Souls III v2 (round 624, agent C S1: EQKH79, SJ0TZ6 and 8 older logs): the source-built Direct3D 11 with the SRV mip-count fix,
    # both from build 624; and its program match no longer needs a Steam install.
    _more = ['env.MADEIRA_D3D11_SRC = 1', 'env.MADEIRA_SRV_GETDESC_RESOLVE = 1'] if _id == 'dark-souls-iii' else []
    assert presets[_id]['lines'][2:] == [_std, _nocopy] + _more and presets[_id]['version'] == 2 and presets[_id]['switches'] == '', presets[_id]   # all v2 (round 624: DS3's fix, the other two any copy)
    assert {'line': _nocopy, 'minBuild': 576} in next(r for r in recs['rules'] if r['id'] == _id)['config'], _id
assert presets['dark-souls-iii']['line_builds'][-2:] == [(624, 1000000000), (624, 1000000000)]
assert presets['yakuza-like-a-dragon']['lines'][2:] == [_std, 'exe-window-mb = 416', _nocopy] and presets['yakuza-like-a-dragon']['version'] == 2, presets['yakuza-like-a-dragon']
# Round 624 (Discord forum item 5): Dead Space (2023), a 419 MiB fixed-base program; its siblings' two lines, by App ID and folder only.
assert presets['dead-space-2023']['lines'][2:] == [_std, 'exe-window-mb = 448', _nocopy] and presets['dead-space-2023']['version'] == 1, presets['dead-space-2023']
# Round 624 (Discord): controller experiments for two Unity games and a diagnostic line for a slow 32-bit Direct3D 8 game.
# Round 630 (agent T1 S1; N9PJHQ, DQKXK3): Dokimon Quest v2 connects player 1 from the session start (the game's file is read from build 630).
for _id in ('dokimon-quest',):
    assert presets[_id]['lines'][2:] == [_std, 'env.MADEIRA_WGI_HOST_PADS = 1', 'env.MADEIRA_PAD_EARLY_SLOT = 1'] and presets[_id]['version'] == 2 \
        and presets[_id]['line_builds'][-2:] == [(624, 1000000000), (630, 1000000000)], presets[_id]
# Round 630 (agent T2 S14, 8G315S): Schedule I v2 adds DXMT's auto mip clamp (build 625).
assert presets['schedule-i']['lines'][2:] == [_std, 'env.MADEIRA_WGI_HOST_PADS = 1', 'env.MADEIRA_MIP_CLAMP_AUTO = 1'] \
    and presets['schedule-i']['version'] == 2 and presets['schedule-i']['line_builds'][-2:] == [(624, 1000000000), (625, 1000000000)], presets['schedule-i']
assert presets['sonic-adventure-dx']['lines'][2:] == [_std, 'env.MADEIRA_FRAME_STATS = 1'] and presets['sonic-adventure-dx']['version'] == 1, presets['sonic-adventure-dx']
assert presets['requiem-avenging-angel']['lines'][2:] == [_std, 'env.MADEIRA_FRAME_STATS = 1', 'env.MADEIRA_GPU_TRACE = 8,2,1',
                                                     'env.MADEIRA_GPU_TRACE = 20,2,1', 'env.DXMT_DUMP_D9_SHADER = 1'] \
    and presets['requiem-avenging-angel']['version'] == 2 \
    and presets['requiem-avenging-angel']['line_builds'][-3:-1] == [(598, 629), (630, 1000000000)], presets['requiem-avenging-angel']   # LEGO Batman's diagnostic set; round 630 (O1 S2): the GPU frame at +20 s
assert presets['friends-vs-friends']['lines'][2:] == [_std, 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800'] \
    and presets['friends-vs-friends']['version'] == 1, presets['friends-vs-friends']   # agent E1 S4 (YKCQXE): the game's own log
assert presets['batman-arkham-city-goty']['lines'][2:] == [_std, 'env.FEX_X87REDUCEDPRECISION = 0', 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'dxmt = d3d11.noMeshShaders=1', 'env.MADEIRA_DOCK_INSTALL_SKIP = directx,amd'] and presets['batman-arkham-city-goty']['version'] == 5, presets['batman-arkham-city-goty']   # v2 (2026-10-23): BmLauncher.exe beside BatmanAC.exe
_bat = next(r for r in recs['rules'] if r['id'] == 'batman-arkham-city-goty')
assert {'line': 'env.FEX_X87REDUCEDPRECISION = 0', 'minBuild': 580} in _bat['config'] and {'line': 'env.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1', 'minBuild': 580} in _bat['config'], _bat['config']
# v4 (round 626, agent T S2): up to build 625 the tessellation/geometry draws are dropped (a failed mesh PSO crashed the driver); 626 drops only failed ones
assert {'line': 'dxmt = d3d11.noMeshShaders=1', 'minBuild': 580, 'maxBuild': 625} in _bat['config'], _bat['config']
for _id in ('metal-gear-solid-peace-walker', 'lonely-mountains-snow-riders'):   # Lonely Mountains v2 (round 624): any copy; v3 (round 630, U S8): the real suspend
    _lm = _id == 'lonely-mountains-snow-riders'
    assert presets[_id]['lines'][2:] == [_std, 'env.MADEIRA_WINTYPES = 1'] + (['env.MADEIRA_REAL_SUSPEND = 1'] if _lm else []) \
        and presets[_id]['version'] == (3 if _lm else 1), presets[_id]
assert presets['trails-in-the-sky-1st-chapter']['lines'][2:] == [_std, 'env.MADEIRA_VDCFG_PATH = 1'] and presets['trails-in-the-sky-1st-chapter']['version'] == 2, presets['trails-in-the-sky-1st-chapter']   # v2 (round 623): a program-folder start matches too
assert {'line': 'env.MADEIRA_VDCFG_PATH = 1', 'minBuild': 580} in next(r for r in recs['rules'] if r['id'] == 'trails-in-the-sky-1st-chapter')['config']
assert presets['subnautica-2']['lines'][2:] == [_std, _nocopy] and presets['subnautica-2']['version'] == 2, presets['subnautica-2']
assert presets['rdr1-steam']['lines'][2:] == [_std, 'env.MADEIRA_DOCK_GAME_SCM = 1', 'env.MADEIRA_SPAWN_BLOCK = RockstarErrorHandler', _nocopy, tbs630] and presets['rdr1-steam']['version'] == 3, presets['rdr1-steam']
assert all(isinstance(l, dict) and l.get('minBuild') == {tbs630: 579, _LAZY[0]: 630}.get(l.get('line'), 576) for l in next(r for r in recs['rules'] if r['id'] == 'rdr1-steam')['config'][3:])
assert not any('FEX_AVX' in l for l in presets['rdr1-steam']['lines']), 'RDR1 leaves out gta4-steam\'s AVX pin (no c000001d in its log)'
# Build 591 list (2026-10-23, the tur591 log wave; docs/DURUM.md section 2): lists for games that fail today, each line from a log. Every line
# whose switch is read only from build 591 on (the first five names below, and _JAVA_OPTIONS) carries minBuild 591; the older switches keep the
# build their neighbours use. The game's own line list, in order, is pinned for each new rule.
def _cfg(_id):
    return next(r for r in recs['rules'] if r['id'] == _id)['config']
_req = presets['resident-evil-requiem']
assert _req['lines'][2:] == [_std, 'exe-window-mb = 592', _nocopy, 'd3d12-pso-cached-blob = 1'] and _req['version'] == 3 and _req['switches'] == '', _req   # v2: build 598's cached-blob line (list v8); v3 (round 624): any copy
assert {'line': 'exe-window-mb = 592', 'minBuild': 575} in _cfg('resident-evil-requiem') and {'line': _nocopy, 'minBuild': 576} in _cfg('resident-evil-requiem')
assert presets['life-is-strange-remastered']['lines'][2:] == [_std, _nocopy] and presets['life-is-strange-remastered']['version'] == 2, presets['life-is-strange-remastered']
assert presets['life-is-strange-2']['lines'][2:] == [_std, 'exe-window-mb = 400', _nocopy] and presets['life-is-strange-2']['version'] == 2, presets['life-is-strange-2']
for _id in ('life-is-strange-remastered', 'life-is-strange-2'):
    assert {'line': _nocopy, 'minBuild': 576} in _cfg(_id), _id
# a fixed-base window is the image plus 16-20 MiB and fits the free run above 0x140000000 (751 MiB in the RE Requiem logs, 721 in Life is Strange 2's)
assert 575.07 < 592 < 720 and 379.2 < 400 < 720
# Round 630 (agent T2 S3): v3 copies the JVM's own logs into BCD's log (a diagnostic for the CriticalSection spin).
assert presets['project-zomboid']['lines'][2:] == [_std, 'env._JAVA_OPTIONS = -XX:-UseZGC', 'env.MADEIRA_GUEST_LOG = all',
                                                    'env.MADEIRA_GUEST_LOG_LIMIT = 800'] and presets['project-zomboid']['version'] == 3, presets['project-zomboid']
assert {'line': 'env._JAVA_OPTIONS = -XX:-UseZGC', 'minBuild': 591} in _cfg('project-zomboid')
_new591 = {
    'spiderheck': 'env.MADEIRA_FAULT_GUARD_RATE = 1', 'rounds': 'env.MADEIRA_FAULT_GUARD_RATE = 1', 'plateup': 'env.MADEIRA_FAULT_GUARD_RATE = 1',
    'final-fantasy-tactics-ivalice-chronicles': 'env.MADEIRA_USER_VA_GB = 32', 'age-of-empires-ii-hd': 'env.MADEIRA_MFC_DOCK = 1',
    'fallout-new-vegas': 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1', 'digimon-story-cyber-sleuth': 'env.MADEIRA_OPTIN_DLLS = oledlg',
    'final-fantasy-xv-demo': 'env.MADEIRA_OPTIN_DLLS = fwpuclnt', 'borderlands-3': 'env.MADEIRA_OPTIN_DLLS = sensapi',
    'jetboard-joust': 'env.MADEIRA_ANON_CAS_FLUSH = 1', 'sword-and-fairy-3': 'env.MADEIRA_NLS_EXTRA = 1',
}
for _id, _line in _new591.items():
    # Round 630 (agent T2 S14, 8BQ1Z4): the FINAL FANTASY XV demo v3 adds DXMT's auto mip clamp (build 625).
    assert presets[_id]['lines'][2:] == [_std, _line] + (['env.MADEIRA_D3D9_LAST = 1', 'gpu-card = nvidia-7900gs', 'env.MADEIRA_DOCK_INSTALL_SKIP = directx'] if _id == 'fallout-new-vegas'
                                                          else ['env.MADEIRA_MIP_CLAMP_AUTO = 1'] if _id == 'final-fantasy-xv-demo'
                                                          else ['d3d12-list8 = 1', 'd3d12-hold-view-lists = 1', 'd3d12-bc-decode = 1', 'attachless-split = 1'] if _id == 'final-fantasy-tactics-ivalice-chronicles'
                                                          else ['gl-backend = zink'] if _id == 'jetboard-joust' else []) \
        and presets[_id]['version'] == (4 if _id == 'fallout-new-vegas' else 3 if _id in ('final-fantasy-xv-demo', 'final-fantasy-tactics-ivalice-chronicles', 'jetboard-joust') else 1 if _id in ('age-of-empires-ii-hd', 'sword-and-fairy-3') else 2) \
        and presets[_id]['switches'] == '', (_id, presets[_id])   # Fallout: New Vegas: + build 598's diagnostic (v2, list v8) and build 623's card (v3), below;
        # round 624: the seven Steam-only program matches of this batch match any copy (v2)
    assert {'line': _line, 'minBuild': 591} in _cfg(_id), _id
# Build 632 (upstream Madeira's Final Fantasy Tactics set, ml1300-ml1311; agent ajan66): FFT's list v3 turns on four opt-in Direct3D 12 switches
# (they are off for every other game and not tried on a device): List8, the view lists' lock held until each draw is encoded, CPU decode of BC uploads
# on a GPU without BC sampling, and one encoder per draw in a pass without render targets.
for _k in ('d3d12-list8 = 1', 'd3d12-hold-view-lists = 1', 'd3d12-bc-decode = 1', 'attachless-split = 1'):
    assert {'line': _k, 'minBuild': 632} in _cfg('final-fantasy-tactics-ivalice-chronicles'), _k
    assert all(_k not in presets[_o]['lines'] for _o in presets if _o != 'final-fantasy-tactics-ivalice-chronicles'), _k
# bcd-games issue #13 (2026-10-23): Unreal start-up programs that ask for the ARM64 VC++ redistributable
assert presets['dead-as-disco']['lines'][2:] == [_std, 'env.MADEIRA_OPTIN_DLLS = tbs', 'env.MADEIRA_VCRT_ARM64_KEY = 1'] and presets['dead-as-disco']['version'] == 1, presets['dead-as-disco']
assert {'line': 'env.MADEIRA_OPTIN_DLLS = tbs', 'minBuild': 580} in _cfg('dead-as-disco') and {'line': 'env.MADEIRA_VCRT_ARM64_KEY = 1', 'minBuild': 576} in _cfg('dead-as-disco')
assert presets['tung']['lines'][2:] == [_std, 'env.MADEIRA_VCRT_ARM64_KEY = 1'] and {'line': 'env.MADEIRA_VCRT_ARM64_KEY = 1', 'minBuild': 576} in _cfg('tung')
# Darksiders II Deathinitive Edition (64-bit Direct3D 9, 2026-10-23): DXMT's Direct3D 9 for 64-bit programs, an opt-in line from build 595.
# Wine's d3d9.dll stays every other game's (tests/host/check-d3d9-x64.py).
_ds2 = presets['darksiders-ii-deathinitive']['lines'][2:]
assert _ds2[:2] == [_std, 'env.MADEIRA_D3D9_X64 = dxmt'] and presets['darksiders-ii-deathinitive']['version'] == 1 \
    and presets['darksiders-ii-deathinitive']['switches'] == '', presets['darksiders-ii-deathinitive']
assert {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 595} in _cfg('darksiders-ii-deathinitive')
# Build 597 (ajan17-ds2, 2026-10-23): the crash after the second intro video is a NULL object in the game's own code; three diagnostic lines, all
# from build 597, make the next log name it (DXMT's last-calls ring and the 64-bit fault report of d3d9-dxmt.dll, Wine's file open trace).
# They are not fixes. Only this list carries them (tests/host/check-d3d9-fault-dump.py).
assert _ds2[2:] == ['env.MADEIRA_D3D9_LAST = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 30000'], _ds2
for _l in ('env.MADEIRA_D3D9_LAST = 1', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 30000'):
    assert {'line': _l, 'minBuild': 597} in _cfg('darksiders-ii-deathinitive'), _l
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_D3D9_LAST' in json.dumps(r['config'])) == ['darksiders-ii-deathinitive', 'fallout-3', 'fallout-new-vegas', 'goldsrc-hl-exe']   # + Fallout: New Vegas (ajan20, build 598, a diagnostic); round 630: the Half-Life engine (O3 S14)
# Terraria (2026-10-24, build 598): a diagnostic only, the file trace, for its "Failed to load asset" box (four logs); no fix, no other game.
assert presets['terraria']['lines'][2:] == [_std, 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 60000'] and presets['terraria']['version'] == 1 \
    and presets['terraria']['switches'] == '', presets['terraria']
for _l in ('env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 60000'):
    assert {'line': _l, 'minBuild': 598} in _cfg('terraria'), _l
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_FILE_TRACE' in json.dumps(r['config'])) == ['aliens-colonial-marines', 'bendy-and-the-ink-machine', 'bioshock', 'bioshock-infinite-epic', 'blasphemous', 'call-of-duty-modern-warfare-2-2009', 'caravan-sandwitch', 'danganronpa-trigger-happy-havoc', 'darksiders-ii-deathinitive', 'darksiders-warmastered-edition', 'doki-doki-literature-club', 'haak', 'hitman-blood-money', 'nfs-most-wanted', 'nfs-underground-2', 'overlord-ii', 'resident-evil-requiem-demo', 'terraria']   # round 630: BioShock (O1 S11), MW2 (G1 S5), Darksiders WE (G1 S9) and RE Requiem demo (G2 S15) diagnostics; + BioShock Infinite (Epic) and Danganronpa (ajan20, build 598, diagnostics); round 624: Doki Doki, the two Need for Speed lists; round 626: Caravan SandWitch, HAAK
# ajan23/loglar (2026-10-24, build 598): two more 64-bit Direct3D 9 games that crash on the failed Direct3DCreate9 (MudRunner, Indivisible), and
# Sekiro, whose unhandled C++ exception follows two lookups of code page 932. Each list's own line only, opt-in, from build 598.
for _id, _line in (('mudrunner', 'env.MADEIRA_D3D9_X64 = dxmt'), ('indivisible', 'env.MADEIRA_D3D9_X64 = dxmt'), ('sekiro-shadows-die-twice', 'env.MADEIRA_NLS_EXTRA = 1')):
    assert presets[_id]['lines'][2:] == [_std, _line] and presets[_id]['version'] == 1 and presets[_id]['switches'] == '', (_id, presets[_id])
    assert {'line': _line, 'minBuild': 598} in _cfg(_id), _id
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_D3D9_X64' in json.dumps(r['config'])) == ['a-hat-in-time', 'counter-strike-source', 'darksiders-ii-deathinitive', 'dont-starve-together', 'far-cry-4', 'indivisible', 'mudrunner', 'no-more-room-in-hell', 'outlast', 'pico-park'], 'only Darksiders II, MudRunner, Indivisible, Counter-Strike: Source (round 2026-10-24), PICO PARK, Don\'t Starve Together, A Hat in Time (round 602), No More Room in Hell, Outlast (round 624) and Far Cry 4 (build 652) carry the 64-bit D3D9 line'
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_NLS_EXTRA' in json.dumps(r['config'])) == ['sekiro-shadows-die-twice', 'sword-and-fairy-3'], 'only Sword and Fairy 3 and Sekiro carry the extra code pages'
assert presets['counter-strike-source']['lines'][2:] == [_std, 'env.MADEIRA_D3D9_X64 = dxmt', 'env.MADEIRA_DIRCACHE = 1'] and {'line': 'env.MADEIRA_D3D9_X64 = dxmt', 'minBuild': 598} in _cfg('counter-strike-source') and presets['counter-strike-source']['version'] == 2
# build 632 (ajan63, Wine fork commit 11f6aa3a9): the two Source-engine rows turn the opt-in directory listing cache on, from build 632 only; lists may set the key to 0 or 1.
for _id in ('counter-strike-source', 'no-more-room-in-hell'):
    assert {'line': 'env.MADEIRA_DIRCACHE = 1', 'minBuild': 632} in _cfg(_id) and presets[_id]['version'] == 2 and presets[_id]['lines'][-1] == 'env.MADEIRA_DIRCACHE = 1', _id
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_DIRCACHE' in json.dumps(r['config'])) == ['counter-strike-source', 'no-more-room-in-hell'], 'only the two Source-engine rows carry the directory cache'
assert '"MADEIRA_DIRCACHE",' in (app / 'GameRecommendationsList.swift').read_text() and 'MADEIRA_DIRCACHE is 0 or 1' in (app / 'GameRecommendationsList.swift').read_text()
# Round 2026-10-24 (ajan22, builds 598 and later): two games whose log stop has a cause with an existing opt-in switch, each line from build 598.
# Risk of Rain 2: Rewired_WindowsGamingInput.dll's RoGetActivationFactory finds no wintypes.dll and throws an uncaught C++ exception (Send Log 1M1KDQ).
# Stardew Valley: the .NET 6 CoreCLR's emulated CAS leaves FEX's translation stale and its main thread spins (Send Log 7FZXF2; Jetboard Joust's cause).
for _id, _line in (('risk-of-rain-2', 'env.MADEIRA_WINTYPES = 1'), ('stardew-valley', 'env.MADEIRA_ANON_CAS_FLUSH = 1')):
    # Round 626 (agent U2 S6, NG91GS): Risk of Rain 2 version 2 adds the Mono chunk line (build 624) after it.
    # Stardew Valley version 2 adds the OpenGL line (MonoGame DesktopGL; from build 632, off for every older build).
    _more = ['env.MADEIRA_MZ_VIEW_CHECK = 1'] if _id == 'risk-of-rain-2' else ['gl-backend = zink'] if _id == 'stardew-valley' else []
    assert presets[_id]['lines'][2:] == [_std, _line] + _more and presets[_id]['version'] == (2 if _more else 1) and presets[_id]['switches'] == '', (_id, presets[_id])
    assert {'line': _line, 'minBuild': 598} in _cfg(_id), _id
assert {'line': 'env.MADEIRA_MZ_VIEW_CHECK = 1', 'minBuild': 624} in _cfg('risk-of-rain-2')
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_ANON_CAS_FLUSH' in json.dumps(r['config'])) == ['baldurs-gate-3', 'jetboard-joust', 'stardew-valley'], 'only the CoreCLR programs carry the CAS flush (round 630: BG3\'s .NET launcher)'
assert '"MADEIRA_D3D9_X64"' in (app / 'GameRecommendationsList.swift').read_text() and 'guard value == "dxmt" || value == "wined3d"' in (app / 'GameRecommendationsList.swift').read_text()
# Build 598 (ajan21-loglar, 2026-10-24): the report of a 32-bit program's access violation or int3 (ios_x86_fault_diag.h) for the two Need for Speed
# games that stop at a fixed place of their own program (speed.exe at 0x81AB7A, SPEED2.EXE at 0x4405A9). Log only, a diagnostic and no fix;
# only these two lists carry it (tests/host/check-x86-fault-diag.py).
# Round 624 (agent A S12, B1MR64/MVZAD0): version 2 adds the file trace, to see whether the track loader read its file completely.
for _id in ('nfs-most-wanted', 'nfs-underground-2'):
    assert presets[_id]['lines'][2:] == [_std, 'env.MADEIRA_X86_FAULT_DUMP = 1', 'env.MADEIRA_FILE_TRACE = 1'] and presets[_id]['version'] == 2 \
        and presets[_id]['switches'] == '', (_id, presets[_id])
    assert {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598} in _cfg(_id) and {'line': 'env.MADEIRA_FILE_TRACE = 1', 'minBuild': 598} in _cfg(_id), _id
# Round 2026-10-24 (ajan22): the two Adobe AIR games (32-bit; Send Logs 3YS003, Z8054X, 4Y7X8M, WF7MW9) get the same log-only report.
for _id in ('chuchel', 'botanicula'):
    assert presets[_id]['lines'][2:] == [_std, 'env.MADEIRA_X86_FAULT_DUMP = 1'] and presets[_id]['version'] == 1 and presets[_id]['switches'] == '', (_id, presets[_id])
    assert {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598} in _cfg(_id), _id
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_X86_FAULT_DUMP' in json.dumps(r['config'])) == ['aliens-colonial-marines', 'bioshock', 'botanicula', 'chuchel', 'crosscode', 'doki-doki-literature-club', 'fallout-3', 'grand-theft-auto-iii', 'hitman-blood-money', 'hotline-miami', 'mafia-2', 'nfs-most-wanted', 'nfs-underground-2', 'osu', 'overlord-ii', 'resident-evil-5', 'stalker-xray-engine', 'tales-of-zestiria', 'ubisoft-connect', 'unreal-gold', 'vampire-bloodlines']   # round 624: six diagnostic lists; round 630: Vampire: Bloodlines (O3 S10)
assert presets['wrc-9']['lines'][2:] == [_std, 'env.MADEIRA_D3D11_SRC = 1', 'env.DXMT_QUERY_TS_WATCHDOG = 1'] and presets['wrc-9']['version'] == 1 \
    and presets['wrc-9']['line_builds'][-2:] == [(624, 1000000000), (624, 1000000000)], presets['wrc-9']   # agent D2 S11 (JDJ8KE): the timestamp watchdog
for _id, _mb in (('fallout-4-other', 614), ('skyrim-special-edition-other', 598)):   # round 624: the voice line for a copy outside Steam (no launcher swap)
    assert presets[_id]['lines'][2:] == [_std, 'env.MADEIRA_OPTIN_DLLS = wmadmod'] and presets[_id]['version'] == 1, presets[_id]
    assert {'line': 'env.MADEIRA_OPTIN_DLLS = wmadmod', 'minBuild': _mb} in _cfg(_id), _id
assert presets['doki-doki-literature-club']['lines'][2:] == [_std, 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 12000', 'env.MADEIRA_GUEST_LOG = all',
                                                              'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'env.MADEIRA_X86_FAULT_DUMP = 1'] \
    and presets['doki-doki-literature-club']['version'] == 1, presets['doki-doki-literature-club']   # agent E1 S7 (TS8ME1): Ren'Py's exit(-1)
assert {'line': 'env.MADEIRA_GUEST_LOG = all', 'minBuild': 623} in _cfg('doki-doki-literature-club'), 'the Ren\'Py mirror ships from 623'
_ug = ' '.join(next(r for r in recs['rules'] if r['id'] == 'unreal-gold')['notes'])
assert 'Fire.dll+0x15E62' in _ug and 'shortened' not in _ug and ' ...' not in _ug, 'the Unreal Gold note says what the logs show (no placeholder)'
assert '"MADEIRA_X86_FAULT_DUMP"' in (app / 'GameRecommendationsList.swift').read_text()
# Build 598 (ajan28-ozellik, 2026-10-24): Fallout 4's Steam launch entry is its launcher alone (Fallout4Launcher.exe, key 0), which cannot start here; the
# game's list swaps it for Fallout4.exe of the same folder (env.MADEIRA_SPAWN_SWAP, tests/host/check-spawn-swap.py). Only Steam's copy: a copy outside
# Steam keeps the standard list (its launcher is how a player enables mods there).
assert presets['fallout-4']['lines'][2:] == [_std, 'env.MADEIRA_SPAWN_SWAP = Fallout4Launcher.exe=Fallout4.exe', 'env.MADEIRA_OPTIN_DLLS = wmadmod'] and presets['fallout-4']['version'] == 2 and presets['fallout-4']['switches'] == ''
assert {'line': 'env.MADEIRA_OPTIN_DLLS = wmadmod', 'minBuild': 614} in _cfg('fallout-4')   # round 624: from build 613 the line also brings MADEIRA_WG_64BIT
assert {'line': 'env.MADEIRA_SPAWN_SWAP = Fallout4Launcher.exe=Fallout4.exe', 'minBuild': 598} in _cfg('fallout-4')
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_SPAWN_SWAP' in json.dumps(r['config'])) == ['fallout-4', 'skyrim-special-edition']
assert {'line': 'env.MADEIRA_SPAWN_SWAP = SkyrimSELauncher.exe=SkyrimSE.exe', 'minBuild': 598} in _cfg('skyrim-special-edition')
assert {'line': 'env.MADEIRA_OPTIN_DLLS = wmadmod', 'minBuild': 598} in _cfg('skyrim-special-edition')
# Round tur600 (ajan38, build 600): Glyphica: Typing Survival (neosphere.exe, ChakraCore) ends in a fail-fast over an unwritten mitigation policy; the Wine fork's
# kernelbase zeroes it when env.MADEIRA_ZERO_MITIGATION_POLICY is 1. The new rule and its line both carry minBuild 600; no other list has the line
# (tests/host/check-zero-mitigation-policy.py holds the rest).
# v2 (round 624): from build 601 on; the public build 600 does not know the key and refused the whole online list for it.
assert {'line': 'env.MADEIRA_ZERO_MITIGATION_POLICY = 1', 'minBuild': 601} in _cfg('glyphica-typing-survival')
assert next(r for r in recs['rules'] if r['id'] == 'glyphica-typing-survival')['minBuild'] == 600
# Round 630 (agent U S2): Football Manager 27 v2 has the line too (an experiment, minBuild 630; the key brings the opt-in kernelbase from 630).
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_ZERO_MITIGATION_POLICY' in json.dumps(r['config'])) == ['football-manager-27', 'glyphica-typing-survival']
assert {'line': 'env.MADEIRA_ZERO_MITIGATION_POLICY = 1', 'minBuild': 630} in _cfg('football-manager-27')
# Round 602 (ajan41/tur602): the Direct3D 8 games. Each list is the standard line and the d3d8to9 line, which only builds from 602 apply; nothing else names the key.
_d8 = ['grand-theft-auto-iii', 'postal-2', 'hotline-miami', 'max-payne-2', 'red-faction']   # Red Faction: round 624 (agent D2, 8R8V3Z)
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_D3D8' in json.dumps(r['config'])) == sorted(_d8), 'only the five Direct3D 8 games carry env.MADEIRA_D3D8'
for _id in _d8:
    _r = next(r for r in recs['rules'] if r['id'] == _id)
    if _id == 'hotline-miami':   # round 630 (A2 S15): version 2 adds the 32-bit fault report after the d3d8to9 line
        assert _r['config'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D8 = d3d9', 'minBuild': 602},
                                    {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 624}] and _r['version'] == 2 and 'minBuild' not in _r, _id
        continue
    if _id == 'grand-theft-auto-iii':   # round 668 (R1 S1; RFRCPV): version 2 adds the 32-bit fault report too
        assert _r['config'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D8 = d3d9', 'minBuild': 602},
                                    {'line': 'env.MADEIRA_X86_FAULT_DUMP = 1', 'minBuild': 598}] and _r['version'] == 2 and 'minBuild' not in _r, _id
        continue
    assert _r['config'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', {'line': 'env.MADEIRA_D3D8 = d3d9', 'minBuild': 602}] and _r['version'] == 1 and 'minBuild' not in _r, _id
assert not [r['id'] for r in recs['rules'] if 'MADEIRA_DDRAW' in json.dumps(r['config'])], 'no list sets cnc-ddraw yet (no log shows a 2D DirectDraw game that fails)'
# Upstream port 2026-10-25 (ajan45, build 602): The Adventures of Elliot (Steam 3483510, a 473 MiB fixed-base program; BCD log 8Q0SJ8, build 592, c0000018 for want of
# a window). The rule and every line carry minBuild 602; env.MADEIRA_KUSER_KEEP_REGS and pool-above-window (both off unless set) are set by this list and nothing else
# (exe-window-mb = 480, the image not copied and the pool settings are the game's own, as the other large-program lists have them).
_elliot = ['exe-window-mb = 480', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1', 'pool-low = 1', 'pool-low-margin = 32', 'pool-above-window = 1',
           'env.MADEIRA_KUSER_KEEP_REGS = 1']
assert [l for l in _cfg('the-adventures-of-elliot') if isinstance(l, dict)] == [{'line': l, 'minBuild': 602} for l in _elliot]
assert [l for l in _cfg('the-adventures-of-elliot') if isinstance(l, str) and not l.startswith('#')] == ['env.MADEIRA_EC_HOOK_TRACE = 0']
assert next(r for r in recs['rules'] if r['id'] == 'the-adventures-of-elliot')['minBuild'] == 602
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_KUSER_KEEP_REGS' in json.dumps(r['config'])) == ['the-adventures-of-elliot']
assert sorted(r['id'] for r in recs['rules'] if 'pool-above-window' in json.dumps(r['config'])) == ['the-adventures-of-elliot']
assert '"MADEIRA_KUSER_KEEP_REGS"' in (app / 'GameRecommendationsList.swift').read_text()
assert '"MADEIRA_SPAWN_SWAP"' in (app / 'GameRecommendationsList.swift').read_text() and 'case "MADEIRA_SPAWN_SWAP":' in (app / 'GameRecommendationsList.swift').read_text()
# ZZZ: dxva2 is an old opt-in name (Fort Solis, Dragon Ball Sparking Zero carry it at 575)
assert presets['zenless-zone-zero']['lines'][2:] == [_std, 'env.MADEIRA_OPTIN_DLLS = dxva2'] and {'line': 'env.MADEIRA_OPTIN_DLLS = dxva2', 'minBuild': 575} in _cfg('zenless-zone-zero')
# the two rules that already existed: GTA IV gains Social Club's layout 2 (version 2), Horizon Zero Dawn the Dock MFC link (version 17)
assert presets['gta4-steam']['version'] == 8 and 'env.MADEIRA_SC_PA_POOLS = 2' in presets['gta4-steam']['lines'] and presets['gta4-steam']['lines'][-3:] == ['env.MADEIRA_SRV_POLLOUT_GUARD = 1', 'env.MADEIRA_WOW_PLACEHOLDER_SLOTS = 1', tbs630]   # 7: round 630 the launcher's tbs   # 6: round 630 R S4 one 32-bit window at the start   # 5: round 626 R S1 POLLOUT guard; 4: round 626 log lines; 3: round 624 pool lines and {'line': 'env.MADEIRA_SC_PA_POOLS = 2', 'minBuild': 576} in _cfg('gta4-steam')
for _id in ('gtasa-de-steam', 'rdr1-steam'):
    assert not any('SC_PA_POOLS' in l for l in presets[_id]['lines']), _id + ': unproven, left alone'
assert presets['horizon-zero-dawn']['version'] == 18 and presets['horizon-zero-dawn']['lines'][-1] == 'env.MADEIRA_MFC_DOCK = 1'
assert {'line': 'env.MADEIRA_MFC_DOCK = 1', 'minBuild': 591} in _cfg('horizon-zero-dawn') and presets['horizon-zero-dawn']['lines'][2:-1] == [l for l in presets['horizon-zero-dawn']['lines'][2:] if 'MFC_DOCK' not in l]
# no other game of the list carries a build 591 switch: only these rules name them (Far Cry 3: the install-script registry, round 620)
_names591 = ('MADEIRA_FAULT_GUARD_RATE', 'MADEIRA_USER_VA_GB', 'MADEIRA_MFC_DOCK', 'MADEIRA_DOCK_SCRIPT_REGISTRY', 'MADEIRA_ANON_CAS_FLUSH', 'MADEIRA_NLS_EXTRA', '_JAVA_OPTIONS')
assert sorted(r['id'] for r in recs['rules'] if any(n in json.dumps(r['config']) for n in _names591)) == sorted([i for i in _new591 if 'OPTIN_DLLS' not in _new591[i]] + ['project-zomboid', 'horizon-zero-dawn', 'sekiro-shadows-die-twice', 'stardew-valley', 'far-cry-3', 'fallout-3', 'the-witcher-enhanced-edition', 'baldurs-gate-3'])   # Sekiro: build 598's NLS_EXTRA; Fallout 3: round 624 (New Vegas's script-registry line); The Witcher EE: round 630 (O3 S6)
# the names a list line may use only from build 591 are in the policy, with a value check
_policy_src = (app / 'GameRecommendationsList.swift').read_text()
for _name in _names591:
    assert '"%s"' % _name in _policy_src, _name
assert 'case "MADEIRA_FAULT_GUARD_RATE", "MADEIRA_MFC_DOCK", "MADEIRA_DOCK_SCRIPT_REGISTRY", "MADEIRA_ANON_CAS_FLUSH", "MADEIRA_NLS_EXTRA", "MADEIRA_WG_VIDEO":' in _policy_src
assert 'case "MADEIRA_USER_VA_GB":' in _policy_src and 'guard value == "-XX:-UseZGC" else' in _policy_src
# The three fixed-base / pool games that already had a list keep their old lines and gain the new one at the end.
for _id, _lines in (('star-wars-galactic-racer', [_nocopy]), ('beamng-drive', [_nocopy]), ('no-rest-for-the-wicked', ['env.MADEIRA_WINTYPES = 1', 'env.MADEIRA_CTX_FRAME = 1'])):
    assert presets[_id]['lines'][-len(_lines):] == _lines, _id
# the names a list line may use only from build 580 are in the policy, with a 0-or-1 check
for _name in ('FEX_X87REDUCEDPRECISION', 'MADEIRA_TLS_CLEAR_OWN_PROCESS', 'MADEIRA_VDCFG_PATH'):
    _policy_src = (app / 'GameRecommendationsList.swift').read_text()
    assert '"%s"' % _name in _policy_src and 'case "FEX_X87REDUCEDPRECISION", "MADEIRA_TLS_CLEAR_OWN_PROCESS", "MADEIRA_VDCFG_PATH":' in _policy_src, _name
    assert any(isinstance(l, dict) and l['line'].startswith('env.%s ' % _name) and l.get('minBuild') == 580 for r in recs['rules'] for l in r['config']), _name
# a new rule's notes quote the log lines they come from
for _id in ['blazblue-entropy-effect', 'dark-souls-iii', 'marvels-spider-man-remastered', 'marvels-spider-man-2', 'raidou-remastered', 'yakuza-like-a-dragon', 'batman-arkham-city-goty',
            'metal-gear-solid-peace-walker', 'lonely-mountains-snow-riders', 'trails-in-the-sky-1st-chapter', 'subnautica-2', 'rdr1-steam'] + list(_new591) + ['resident-evil-requiem', 'life-is-strange-remastered', 'life-is-strange-2', 'project-zomboid']:
    _notes = ' '.join(next(r for r in recs['rules'] if r['id'] == _id)['notes'])
    assert re.search(r'\bL[0-9]{3,6}\b', _notes), _id
# Build 579 (2026-10-21): the NOCOPY line of the three games whose images got no JIT-pool copy (Send Logs YBX2WT, AVFMGC, EJDV7Z, YBF7CN)
# goes to builds from 576 on, which know the key (it is older, but the line is new to these games' lists).
for _id in ('stellar-blade-demo', 'final-fantasy-resonance-demo', 'clair-obscur-expedition-33'):
    _rule = next(r for r in recs['rules'] if r['id'] == _id)
    assert {'line': 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'minBuild': 576} in _rule['config'], _id
# Stellar Blade Demo and FINAL FANTASY RESONANCE DEMO carry no pool-split: no region of a split pool takes their 314 / 474 MiB exe.
assert not any('pool-split' in l for _id in ('stellar-blade-demo', 'final-fantasy-resonance-demo', 'clair-obscur-expedition-33') for l in presets[_id]['lines'])
assert presets['no-rest-for-the-wicked']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_FEX_BAND_KEEP_MB = 6144', 'dxmt = d3d11.mipClampBC=1', 'env.MADEIRA_WINTYPES = 1', 'env.MADEIRA_CTX_FRAME = 1'] and presets['no-rest-for-the-wicked']['version'] == 4, presets['no-rest-for-the-wicked']
assert presets['quaver']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.DOTNET_EnableWriteXorExecute = 0'] and presets['quaver']['version'] == 1, presets['quaver']
assert presets['dying-light']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.LC_ALL = en_US.UTF-8', 'env.MADEIRA_OPTIN_DLLS = setupapi', 'env.MADEIRA_OPTIN_DLLS = setupapi,ddraw'] and presets['dying-light']['line_builds'][4:] == [(577, 593), (594, 10 ** 9)] and presets['dying-light']['version'] == 2, presets['dying-light']   # v2 (2026-10-23): English locale; setupapi for 577-593, setupapi,ddraw from 594
assert presets['beamng-drive']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_MACHINE = 1', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'] and presets['beamng-drive']['version'] == 2, presets['beamng-drive']
assert presets['diablo-ii-resurrected']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_OPTIN_DLLS = sfc,sfc_os,tbs', 'env.MADEIRA_NTDLL_XSEC = 1', 'env.MADEIRA_SHARED_SECTION_EXEC = 1', 'env.MADEIRA_NTDLL_DATA_SYNC_RANGE = 1', 'env.MADEIRA_FAULT_LOOP_GUEST_PROGRESS = 1', 'env.MADEIRA_D2R_PROBE_RECOVERY = 1'] and presets['diablo-ii-resurrected']['version'] == 2 and presets['diablo-ii-resurrected']['switches'] == '', presets['diablo-ii-resurrected']   # v2 (2026-10-24): the five executable-section switches of bcd-games#4 (build 598)
assert presets['american-truck-simulator']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_TINY_WINDOW_FIX = 1'] and presets['american-truck-simulator']['version'] == 1 and presets['american-truck-simulator']['switches'] == '', presets['american-truck-simulator']
assert presets['monster-hunter-stories-3-trial']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1'] and presets['monster-hunter-stories-3-trial']['version'] == 1, presets['monster-hunter-stories-3-trial']
assert presets['pwaat']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WOW_RWX_PLAIN = 1'] and presets['pwaat']['version'] == 1, presets['pwaat']
for ident in ('lego-party', '1000xresist'):
    assert presets[ident]['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1'] and presets[ident]['version'] == 1, presets[ident]
# Marvel's Spider-Man: Miles Morales, version 1 (2026-10-21; logs PD7S1E 574 and the 10:37 build 576 run end on Metal's "level range (2) must
# be <= mipmapLevelCount (1)" after a MipLevels 0 UAV texture; HQFPWG, build 574; the 548 fixture's JIT pool): mip0-full, quiet-log, the standard
# line and auto-tune's own NOCOPY line; NVIDIA on as in the logs that rendered. Rift Apart's other lines are left out on purpose
# (swap tier, DXGI source, cage/jumbo/alias, LC_ALL, va-pressure-gap: the notes say why for each).
# Version 2 (owner, 2026-10-28): Spider-Man Remastered's lines and switches (the same Nixxes engine), for the Steam copy and
# the DRM-free one (milesmorales.exe in any folder).
assert mm['lines'][2:] == smr['lines'][2:] and mm['version'] == 2, mm
assert mm['line_builds'] == smr['line_builds'] and mm['switches'] == smr['switches'], mm
assert mm['match'] == {'steamAppIDs': [1817190], 'steamFolders': ["marvel's spider-man miles morales"],
                       'programs': [{'name': 'milesmorales.exe'}]}, mm['match']
assert not any(line.startswith(('vram-mb', 'swap-', 'env.MADEIRA_VA_PRESSURE_GAP_OK', 'env.MADEIRA_OPTIN_DLLS', 'env.LC_ALL'))
               for line in mm['lines']), 'Miles Morales\' list has none of Rift Apart\'s memory, locale or address-space lines, and no evr opt-in'
mm_notes = ' '.join(n for r in recs['rules'] if r['id'] == 'marvels-spider-man-miles-morales' for n in r['notes'])
assert all(t in mm_notes for t in ('mip0-full = 1:', 'L83617', 'quiet-log = 1:', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1:', 'Left out on purpose',
                                   'MADEIRA_VA_PRESSURE_GAP_OK', 'MADEIRA_OPTIN_DLLS = evr', 'not tried on a device')), 'the notes give each line\'s reason'
# Recognition: Steam by App ID or steamapps\common folder; everything else by the program's name. Each
# rule's "match" is what match() of the Swift literals did (until 2026-10-18), rule by rule; the first
# rule that matches wins, so Enhanced (GTA5_Enhanced.exe beside the program) comes before Legacy.
MATCH = {
    'rdr2-steam': {'steamAppIDs': [1174180], 'steamFolders': ['red dead redemption 2'],
                   'programs': [{'name': 'rdr2.exe', 'steam': True}, {'name': 'playrdr2.exe', 'steam': True}]},
    'rdr2-other': {'programs': [{'name': 'rdr2.exe', 'steam': False}, {'name': 'playrdr2.exe', 'steam': False}, {'name': 'rdr2launcher.exe', 'steam': False}]},
    'gta5e-steam': {'steamAppIDs': [3240220], 'steamFolders': ['grand theft auto v enhanced'],
                    'programs': [{'name': 'playgtav.exe', 'steam': True, 'beside': 'GTA5_Enhanced.exe'},
                                 {'name': 'gta5_enhanced.exe', 'steam': True, 'beside': 'GTA5_Enhanced.exe'}]},
    'gta5e-other': {'programs': [{'name': 'playgtav.exe', 'steam': False, 'beside': 'GTA5_Enhanced.exe'},
                                 {'name': 'gta5_enhanced.exe', 'steam': False, 'beside': 'GTA5_Enhanced.exe'}]},
    'gta5l-steam': {'steamAppIDs': [271590], 'steamFolders': ['grand theft auto v'],
                    'programs': [{'name': 'playgtav.exe', 'steam': True, 'beside': 'GTA5.exe', 'notBeside': 'GTA5_Enhanced.exe'},
                                 {'name': 'gta5.exe', 'steam': True}]},
    'gta5l-other': {'programs': [{'name': 'playgtav.exe', 'steam': False, 'beside': 'GTA5.exe', 'notBeside': 'GTA5_Enhanced.exe'},
                                 {'name': 'gta5.exe', 'steam': False}]},
    'ghost-of-tsushima': {'steamAppIDs': [2215430], 'steamFolders': ["ghost of tsushima director's cut", 'ghost of tsushima'],
                          'programs': [{'name': 'ghostoftsushima.exe'}]},
    'god-of-war': {'steamAppIDs': [1593500], 'steamFolders': ['godofwar', 'god of war'], 'programs': [{'name': 'gow.exe'}]},
    'horizon-zero-dawn': {'steamAppIDs': [1151640], 'steamFolders': ['horizon zero dawn'], 'programs': [{'name': 'horizonzerodawn.exe'}]},
    'horizon-forbidden-west': {'steamAppIDs': [2420110], 'steamFolders': ['horizon forbidden west complete edition'],
                               'programs': [{'name': 'horizonforbiddenwest.exe'}]},
    'ratchet-clank-rift-apart': {'steamAppIDs': [1895880], 'steamFolders': ['ratchet & clank - rift apart'],
                                 'programs': [{'name': 'riftapart.exe'}]},
    'crysis-remastered': {'steamAppIDs': [1715130], 'steamFolders': ['crysis remastered'], 'programs': [{'name': 'crysisremastered.exe'}]},
    'crysis-2-remastered': {'steamAppIDs': [2096600], 'steamFolders': ['crysis 2 remastered'],
                            'programs': [{'name': 'crysis2remastered.exe'}]},
    'crysis-3-remastered': {'steamAppIDs': [2096610], 'steamFolders': ['crysis 3 remastered'],
                            'programs': [{'name': 'crysis3remastered.exe'}]},
    'msfs-2024': {'steamAppIDs': [2537590], 'steamFolders': ['msfs2024'], 'programs': [{'name': 'flightsimulator2024.exe'}]},
    'counter-strike-2': {'steamAppIDs': [730], 'steamFolders': ['counter-strike global offensive'], 'programs': [{'name': 'cs2.exe'}]},
    'warcraft-2-bne': {'programs': [{'name': 'warcraft ii bne.exe'}]},
    'breakneck': {'steamAppIDs': [432940], 'steamFolders': ['breakneck'], 'programs': [{'name': 'breakneck.exe'}]},
    'spelunky-2': {'steamAppIDs': [418530], 'steamFolders': ['spelunky 2'], 'programs': [{'name': 'spel2.exe'}]},
    'albion-online': {'steamAppIDs': [761890], 'steamFolders': ['albion online'], 'programs': [{'name': 'albionlauncher.exe'}]},
    'megabonk': {'steamAppIDs': [3405340], 'steamFolders': ['megabonk'], 'programs': [{'name': 'megabonk.exe'}]},
    'no-im-not-a-human': {'steamAppIDs': [3180070], 'steamFolders': ["no, i'm not a human"], 'programs': [{'name': 'noimnotahuman.exe'}]},
    'over-the-hill': {'steamAppIDs': [2929250], 'steamFolders': ['over the hill'], 'programs': [{'name': 'over the hill.exe'}]},
    'fort-solis': {'steamAppIDs': [1931730], 'steamFolders': ['fort solis'], 'programs': [{'name': 'fortsolis.exe'}]},
    'dragon-ball-sparking-zero': {'steamAppIDs': [1790600], 'steamFolders': ['dragon ball sparking! zero'], 'programs': [{'name': 'sparkingzero-win64-shipping.exe'}]},
    'final-fantasy-vii-steam': {'steamAppIDs': [39140], 'steamFolders': ['final fantasy vii steam edition'], 'programs': [{'name': 'ffvii_launcher.exe'}]},
    'messiah': {'steamAppIDs': [577980], 'steamFolders': ['messiah'], 'programs': [{'name': 'messiahglide3x.exe'}]},   # round 630
    'animal-well': {'steamAppIDs': [813230], 'steamFolders': ['animal well'], 'programs': [{'name': 'animal well.exe'}]},
    'hogwarts-legacy': {'steamAppIDs': [990080], 'steamFolders': ['hogwarts legacy'], 'programs': [{'name': 'hogwartslegacy.exe'}]},
    'metal-gear-solid-v': {'steamAppIDs': [287700], 'steamFolders': ['mgs_tpp'], 'programs': [{'name': 'mgsvtpp.exe'}]},
    'stellar-blade-demo': {'steamAppIDs': [3564860], 'steamFolders': ['stellarbladedemo'], 'programs': [{'name': 'sb-win64-shipping.exe'}]},
    'star-wars-galactic-racer': {'steamAppIDs': [4078430], 'steamFolders': ['star wars galactic racer'], 'programs': [{'name': 'swgr-win64-shipping.exe'}]},
    # Minecraft Dungeons II: the Steam folder only (the PR's own paths; no App ID or log yet). Its programs, Dungeons.exe and
    # Dungeons-Win64-Shipping.exe, are Minecraft Dungeons' (the first game's) names too, so no program entry.
    'minecraft-dungeons-2': {'steamFolders': ['minecraft dungeons ii']},
    'denshattack': {'steamAppIDs': [2524850], 'steamFolders': ['denshattack'], 'programs': [{'name': 'denshattack_proto.exe'}]},
    'final-fantasy-resonance-demo': {'steamAppIDs': [4474710], 'steamFolders': ['final fantasy resonance demo'], 'programs': [{'name': 'ffrs.exe'}]},
    'no-rest-for-the-wicked': {'steamAppIDs': [1371980], 'steamFolders': ['norestforthewicked'], 'programs': [{'name': 'norestforthewicked.exe'}]},
    'quaver': {'steamAppIDs': [980610], 'steamFolders': ['quaver'], 'programs': [{'name': 'quaver.exe'}]},
    'dying-light': {'steamAppIDs': [239140], 'steamFolders': ['dying light'], 'programs': [{'name': 'dyinglightgame.exe'}]},
    'beamng-drive': {'steamAppIDs': [284160], 'steamFolders': ['beamng.drive'], 'programs': [{'name': 'beamng.drive.exe'}]},
    'monster-hunter-stories-3-trial': {'steamAppIDs': [3470630], 'steamFolders': ['monster_hunter_stories_3_twisted_reflection_trial'], 'programs': [{'name': 'monster_hunter_stories_3_twisted_reflection_trial.exe'}]},
    'pwaat': {'steamAppIDs': [787480], 'steamFolders': ['phoenix wright ace attorney trilogy'], 'programs': [{'name': 'pwaat.exe'}]},
    'lego-party': {'steamAppIDs': [1969370], 'steamFolders': ['lego party'], 'programs': [{'name': 'lego party.exe'}]},
    '1000xresist': {'steamAppIDs': [1675830], 'steamFolders': ['1000xresist'], 'programs': [{'name': '1000xresist.exe'}]},
    'american-truck-simulator': {'steamAppIDs': [270880], 'steamFolders': ['american truck simulator'], 'programs': [{'name': 'amtrucks.exe'}]},
    'marvels-spider-man-miles-morales': {'steamAppIDs': [1817190], 'steamFolders': ["marvel's spider-man miles morales"], 'programs': [{'name': 'milesmorales.exe'}]},
    'diablo-ii-resurrected': {'steamAppIDs': [2536520], 'steamFolders': ['diablo ii resurrected'], 'programs': [{'name': 'd2r.exe'}]},
    'clair-obscur-expedition-33': {'steamAppIDs': [1903340], 'steamFolders': ['expedition 33'], 'programs': [{'name': 'expedition33_steam.exe'}, {'name': 'sandfall-win64-shipping.exe'}]},
    'gta4-steam': {'steamAppIDs': [12210], 'steamFolders': ['grand theft auto iv'], 'programs': [{'name': 'playgtaiv.exe', 'steam': True}, {'name': 'gtaiv.exe', 'steam': True}]},
    'gtasa-de-steam': {'steamAppIDs': [1547000], 'steamFolders': ['gta san andreas - the definitive edition'], 'programs': [{'name': 'playgtasanandreas.exe', 'steam': True}]},
    'unrailed-2-back-on-track': {'steamAppIDs': [2211170], 'steamFolders': ['unrailed! 2 back on track']},
    'resident-evil-2': {'steamAppIDs': [883710], 'steamFolders': ['resident evil 2  biohazard re2'], 'programs': [{'name': 're2.exe'}]},
    'resident-evil-7': {'steamAppIDs': [418370], 'steamFolders': ['resident evil 7 biohazard'], 'programs': [{'name': 're7.exe'}]},
    'blazblue-entropy-effect': {'steamAppIDs': [2273430], 'steamFolders': ['blazblueentropyeffect'], 'programs': [{'name': 'blazblueentropyeffect.exe'}]},
    'dark-souls-iii': {'steamAppIDs': [374320], 'steamFolders': ['dark souls iii'], 'programs': [{'name': 'darksoulsiii.exe'}]},   # v2 (round 624): any copy
    'marvels-spider-man-remastered': {'steamAppIDs': [1817070], 'steamFolders': ["marvel's spider-man remastered"], 'programs': [{'name': 'spider-man.exe'}]},
    'marvels-spider-man-2': {'steamAppIDs': [2651280], 'steamFolders': ["marvel's spider-man 2"], 'programs': [{'name': 'spider-man2.exe'}]},
    'raidou-remastered': {'steamAppIDs': [2288350], 'steamFolders': ['raidou tmotsa'], 'programs': [{'name': 'raidou tmotsa.exe'}]},
    'yakuza-like-a-dragon': {'steamAppIDs': [1235140], 'steamFolders': ['yakuza like a dragon'], 'programs': [{'name': 'yakuzalikeadragon.exe'}]},
    'batman-arkham-asylum-goty': {'steamAppIDs': [35140], 'steamFolders': ['batman arkham asylum goty']},   # round 630 A2 S14 (60GN7A)
    'batman-arkham-city-goty': {'steamAppIDs': [200260], 'steamFolders': ['batman arkham city goty'], 'programs': [{'name': 'batmanac.exe'}, {'name': 'bmlauncher.exe', 'beside': 'BatmanAC.exe'}]},
    'metal-gear-solid-peace-walker': {'steamAppIDs': [2492660], 'steamFolders': ['mgs_pw']},
    'lonely-mountains-snow-riders': {'steamAppIDs': [2545360], 'steamFolders': ['lmsr'], 'programs': [{'name': 'lmsr_windows64_steam.exe'}]},
    'trails-in-the-sky-1st-chapter': {'steamAppIDs': [3375780], 'steamFolders': ['trails in the sky 1st chapter', 'sora no kiseki the 1st'], 'programs': [{'name': 'sora_1st.exe', 'steam': True}, {'name': 'sora_1st.exe', 'steam': False}]},
    'subnautica-2': {'steamAppIDs': [1962700], 'steamFolders': ['subnautica2'], 'programs': [{'name': 'subnautica2-win64-shipping.exe'}]},
    'rdr1-steam': {'steamAppIDs': [2668510], 'steamFolders': ['red dead redemption'], 'programs': [{'name': 'playrdr.exe', 'steam': True}]},
    'resident-evil-requiem': {'steamAppIDs': [3764200], 'steamFolders': ['resident evil requiem biohazard requiem'], 'programs': [{'name': 're9.exe'}]},
    'resident-evil-requiem-demo': {'steamAppIDs': [4459100], 'steamFolders': ['resident evil requiem biohazard requiem - demo'], 'programs': [{'name': 're9demo.exe'}]},
    'resident-evil-6': {'steamAppIDs': [221040], 'steamFolders': ['resident evil 6'], 'programs': [{'name': 'bh6.exe'}]},   # v2 (round 624, 93WQEN): any copy
    'resident-evil-revelations-2': {'steamAppIDs': [287290], 'steamFolders': ['resident evil revelations 2'], 'programs': [{'name': 'rerev2.exe'}]},   # v2 (round 624): any copy
    'bioshock-infinite-epic': {'programs': [{'name': 'shippingpc-xgame.exe', 'beside': 'EOSSDK-Win32-Shipping.dll'}]},
    'danganronpa-trigger-happy-havoc': {'steamAppIDs': [413410], 'steamFolders': ['danganronpa trigger happy havoc'], 'programs': [{'name': 'dr1_us.exe'}]},
    'life-is-strange-remastered': {'steamAppIDs': [1265920], 'steamFolders': ['lis - remastered'], 'programs': [{'name': 'lis-win64-shipping.exe'}]},
    'life-is-strange-2': {'steamAppIDs': [532210], 'steamFolders': ['life is strange 2'], 'programs': [{'name': 'lis2-win64-shipping.exe'}]},
    'project-zomboid': {'steamAppIDs': [108600], 'steamFolders': ['projectzomboid'], 'programs': [{'name': 'projectzomboid64.exe'}]},
    'spiderheck': {'steamAppIDs': [1329500], 'steamFolders': ['spiderheck'], 'programs': [{'name': 'spiderheckapp.exe'}]},
    'rounds': {'steamAppIDs': [1557740], 'steamFolders': ['rounds'], 'programs': [{'name': 'rounds.exe'}]},
    'plateup': {'steamAppIDs': [1599600], 'steamFolders': ['plateup'], 'programs': [{'name': 'plateup.exe'}]},
    'final-fantasy-tactics-ivalice-chronicles': {'steamAppIDs': [1004640], 'steamFolders': ['final fantasy tactics - the ivalice chronicles'], 'programs': [{'name': 'fft_enhanced.exe'}]},
    'age-of-empires-ii-hd': {'steamAppIDs': [221380], 'steamFolders': ['age2hd']},
    'fallout-new-vegas': {'steamAppIDs': [22380], 'steamFolders': ['fallout new vegas'], 'programs': [{'name': 'falloutnv.exe', 'steam': True}, {'name': 'falloutnvlauncher.exe', 'steam': True}]},
    'digimon-story-cyber-sleuth': {'steamAppIDs': [1042550], 'steamFolders': ['digimon story cyber sleuth complete edition'], 'programs': [{'name': 'digimon story cs.exe'}]},
    'final-fantasy-xv-demo': {'steamAppIDs': [671210], 'steamFolders': ['final fantasy xv playable demo'], 'programs': [{'name': 'ffxv_s.exe'}]},
    'borderlands-3': {'steamAppIDs': [397540], 'steamFolders': ['borderlands 3'], 'programs': [{'name': 'borderlands3.exe'}]},
    'zenless-zone-zero': {'steamAppIDs': [4162040], 'steamFolders': ['zenless zone zero'], 'programs': [{'name': 'hyp.exe', 'steam': True}]},
    'jetboard-joust': {'steamAppIDs': [1181600], 'steamFolders': ['jetboardjoust'], 'programs': [{'name': 'jetboardjoust.exe'}]},
    'sword-and-fairy-3': {'programs': [{'name': 'pal3.exe'}]},
    'dead-as-disco': {'steamAppIDs': [3404260], 'programs': [{'name': 'pagoda.exe'}]},
    'tung': {'steamFolders': ['tung'], 'programs': [{'name': 'tung.exe'}]},
    'darksiders-ii-deathinitive': {'steamAppIDs': [388410], 'steamFolders': ['darksiders ii deathinitive edition'], 'programs': [{'name': 'darksiders2.exe'}]},
    'nfs-most-wanted': {'programs': [{'name': 'speed.exe'}]},
    'nfs-underground-2': {'programs': [{'name': 'speed2.exe'}]},
    'sekiro-shadows-die-twice': {'steamAppIDs': [814380], 'steamFolders': ['sekiro'], 'programs': [{'name': 'sekiro.exe'}]},
    'mudrunner': {'steamAppIDs': [675010], 'steamFolders': ['mudrunner'], 'programs': [{'name': 'mudrunner.exe'}]},
    'indivisible': {'steamAppIDs': [421170], 'steamFolders': ['indivisible'], 'programs': [{'name': 'indivisible.exe'}]},
    'terraria': {'steamAppIDs': [105600], 'steamFolders': ['terraria'], 'programs': [{'name': 'terraria.exe'}]},
    'risk-of-rain-2': {'steamAppIDs': [632360], 'steamFolders': ['risk of rain 2'], 'programs': [{'name': 'risk of rain 2.exe'}]},
    'jackal': {'steamAppIDs': [3124230], 'steamFolders': ['jackal'], 'programs': [{'name': 'jackal.exe'}]},
    'stardew-valley': {'steamAppIDs': [413150], 'steamFolders': ['stardew valley'], 'programs': [{'name': 'stardew valley.exe'}]},
    'counter-strike-source': {'steamAppIDs': [240], 'steamFolders': ['counter-strike source'], 'programs': [{'name': 'cstrike_win64.exe'}]},
    'chuchel': {'steamFolders': ['chuchel'], 'programs': [{'name': 'chuchel.exe'}]},
    'botanicula': {'steamFolders': ['botanicula'], 'programs': [{'name': 'botanicula.exe'}]},
    'fallout-4': {'steamAppIDs': [377160], 'steamFolders': ['fallout 4'], 'programs': [{'name': 'fallout4launcher.exe', 'steam': True}, {'name': 'fallout4.exe', 'steam': True}]},
    'skyrim-special-edition': {'steamAppIDs': [489830], 'steamFolders': ['skyrim special edition'], 'programs': [{'name': 'skyrimselauncher.exe', 'steam': True}, {'name': 'skyrimse.exe', 'steam': True}]},
    'lego-batman-the-videogame': {'steamAppIDs': [21000], 'steamFolders': ['lego batman'], 'programs': [{'name': 'legobatman.exe'}]},
    'silent-hunter-3': {'steamAppIDs': [15210], 'steamFolders': ['silent hunter 3'], 'programs': [{'name': 'sh3.exe', 'steam': True}]},
    'just-cause-3': {'steamAppIDs': [225540], 'steamFolders': ['just cause 3'], 'programs': [{'name': 'justcause3.exe'}]},
    'glyphica-typing-survival': {'steamAppIDs': [2400160], 'steamFolders': ['glyphica'], 'programs': [{'name': 'neosphere.exe', 'beside': 'ChakraCore.dll'}]},   # build 600 (ajan38/tur600): ChakraCore's fail-fast
    # Round 602 (ajan41/tur602): the four Direct3D 8 games of the logs, env.MADEIRA_D3D8 = d3d9 from build 602 (tests/host/check-d3d8-to-d3d9.py).
    'grand-theft-auto-iii': {'steamAppIDs': [12100], 'steamFolders': ['grand theft auto 3'], 'programs': [{'name': 'gta3.exe'}]},
    'postal-2': {'steamAppIDs': [223470], 'steamFolders': ['postal2complete'], 'programs': [{'name': 'postal2.exe'}]},
    'hotline-miami': {'steamAppIDs': [219150], 'steamFolders': ['hotline_miami'], 'programs': [{'name': 'hotlinemiami_original.exe'}]},
    'max-payne-2': {'steamAppIDs': [12150], 'steamFolders': ['max payne 2 the fall of max payne'], 'programs': [{'name': 'maxpayne2.exe'}]},
    # Round 602 (ajan41/tur602): three 64-bit Direct3D 9 games whose own program asks Wine's d3d9 for a device (env.MADEIRA_D3D9_X64 = dxmt from build 602).
    'pico-park': {'steamAppIDs': [1509960], 'steamFolders': ['pico_park_online'], 'programs': [{'name': 'pico_park.exe'}]},
    'dont-starve-together': {'steamAppIDs': [322330], 'steamFolders': ["don't starve together"], 'programs': [{'name': 'dontstarve_steam_x64.exe'}]},
    'a-hat-in-time': {'steamAppIDs': [253230], 'steamFolders': ['hatintime'], 'programs': [{'name': 'hatintimegame.exe'}]},
    'the-adventures-of-elliot': {'steamAppIDs': [3483510], 'steamFolders': ['the adventures of elliot the millennium tales'], 'programs': [{'name': 'elliot-win64-shipping.exe'}]},   # build 602 (ajan45, upstream port): a 473 MiB fixed-base program
    # Round 620 (2026-10-28): the round's logs and the testers' GitHub reports (#18, #19, #25).
    'forza-horizon-4': {'steamAppIDs': [1293830], 'steamFolders': ['forzahorizon4'], 'programs': [{'name': 'forzahorizon4.exe'}]},
    'tiny-tinas-wonderlands': {'steamAppIDs': [1286680], 'steamFolders': ["tiny tina's wonderlands"], 'programs': [{'name': 'wonderlands.exe'}]},
    'far-cry-3': {'steamAppIDs': [220240], 'steamFolders': ['far cry 3'], 'programs': [{'name': 'fc3updatersteam.exe', 'steam': True}]},
    'barotrauma': {'steamAppIDs': [602960], 'steamFolders': ['barotrauma'], 'programs': [{'name': 'barotrauma.exe'}]},
    'slay-the-spire-2': {'steamAppIDs': [2868840], 'steamFolders': ['slay the spire 2'], 'programs': [{'name': 'slaythespire2.exe'}]},
    'resident-evil-3': {'steamAppIDs': [952060], 'programs': [{'name': 're3.exe', 'beside': 're_chunk_000.pak'}]},
    'marvel-cosmic-invasion': {'steamAppIDs': [2753970], 'steamFolders': ['marvel cosmic invasion'], 'programs': [{'name': 'game.exe', 'beside': 'ParisEngine.dll'}]},
    'vampire-crawlers': {'steamAppIDs': [3265700, 4329470], 'steamFolders': ['vampire crawlers'], 'programs': [{'name': 'vampire crawlers.exe'}]},   # build 666 (#25)
    'fumes': {'steamAppIDs': [1920430, 2255190], 'steamFolders': ['fumes'], 'programs': [{'name': 'fumes.exe'}]},   # build 666 (#25)
    'haste': {'steamAppIDs': [1796470], 'steamFolders': ['haste'], 'programs': [{'name': 'haste.exe'}]},
    'big-walk': {'steamAppIDs': [1478500], 'steamFolders': ['big walk'], 'programs': [{'name': 'big walk.exe'}]},
    'ball-x-pit': {'steamAppIDs': [2062430]},
    'just-volleyball-demo': {'steamAppIDs': [5401090], 'steamFolders': ['just volleyball demo'], 'programs': [{'name': 'volleyballdemo.exe'}]},
    'farming-simulator-22-epic': {'programs': [{'name': 'farmingsimulator2022.exe', 'steam': False}]},
    'max-payne-3': {'steamAppIDs': [204100], 'steamFolders': ['max payne 3'], 'programs': [{'name': 'playmaxpayne3.exe', 'steam': True}, {'name': 'maxpayne3.exe', 'steam': True}]},   # round 620: the Rockstar Launcher's lines (FXY57T, YXFHTE)
    'f1-2020': {'steamAppIDs': [1080110], 'steamFolders': ['f1 2020'], 'programs': [{'name': 'f1_2020_dx12.exe'}]},   # round 620: d3d11-src.dll (4W6WMV, G1WB9T)
    'need-for-speed-the-run': {'programs': [{'name': 'need for speed the run.exe'}]},   # round 620 (Discord): EA only, matched by its program
    'bloons-td-6': {'steamAppIDs': [960090], 'steamFolders': ['bloonstd6'], 'programs': [{'name': 'bloonstd6.exe'}]},
    # round 624 (the ten analysis reports of tur624)
    'control': {'steamAppIDs': [870780], 'steamFolders': ['control'], 'programs': [{'name': 'control.exe', 'beside': 'Control_DX11.exe'}, {'name': 'control_dx11.exe'}, {'name': 'control_dx12.exe'}]},
    'no-more-room-in-hell': {'steamAppIDs': [224260], 'steamFolders': ['nmrih'], 'programs': [{'name': 'nmrih.exe'}, {'name': 'nmrih_win64.exe'}]},
    'red-faction': {'steamAppIDs': [20530], 'steamFolders': ['red faction'], 'programs': [{'name': 'redfaction.exe'}]},
    'from-the-darkness': {'programs': [{'name': 'from the darkness.exe'}]},
    'metal-gear-solid-4-master-collection': {'steamAppIDs': [2492670], 'steamFolders': ['metal gear solid 4']},
    'mycopunk': {'steamAppIDs': [3247750], 'steamFolders': ['mycopunk'], 'programs': [{'name': 'mycopunk.exe'}]},
    'arctic-awakening': {'programs': [{'name': 'arctic awakening.exe'}]},
    'supermarket-together': {'steamAppIDs': [2709570], 'steamFolders': ['supermarket together'], 'programs': [{'name': 'supermarket together.exe'}]},
    'robocop-rogue-city': {'steamAppIDs': [1681430], 'steamFolders': ['robocop rogue city'], 'programs': [{'name': 'robocop-win64-shipping.exe'}, {'name': 'robocop.exe'}]},
    'blasphemous': {'steamAppIDs': [774361], 'steamFolders': ['blasphemous'], 'programs': [{'name': 'blasphemous.exe'}]},
    'nwjs-game-exe': {'programs': [{'name': 'game.exe', 'beside': 'nw_elf.dll'}, {'name': 'game.exe', 'beside': 'nw.dll'}]},
    'kerbal-space-program': {'steamAppIDs': [220200], 'programs': [{'name': 'ksp_x64.exe'}, {'name': 'ksp.exe'}]},
    'mafia-2': {'steamAppIDs': [50130], 'steamFolders': ['mafia ii'], 'programs': [{'name': 'mafia2.exe'}]},   # v2 round 630 A2 S14 (BKXNYD: the Steam copy)
    'fallout-3': {'steamAppIDs': [22300, 22370], 'steamFolders': ['fallout 3 goty', 'fallout 3'], 'programs': [{'name': 'fallout3.exe'}, {'name': 'falloutlauncher.exe'}, {'name': 'fallout3launcher.exe'}]},
    'overlord-ii': {'programs': [{'name': 'overlord2.exe'}]},
    'rise-of-the-tomb-raider': {'steamAppIDs': [391220], 'steamFolders': ['rise of the tomb raider'], 'programs': [{'name': 'rottr.exe'}]},
    'lucieneslife': {'programs': [{'name': 'lucieneslife.exe'}]},
    'ubisoft-connect': {'programs': [{'name': 'ubisoftconnect.exe'}, {'name': 'upc.exe'}]},
    'unreal-gold': {'steamAppIDs': [13250], 'steamFolders': ['unreal gold'], 'programs': [{'name': 'unreal.exe'}]},
    'repo': {'steamAppIDs': [3241660], 'steamFolders': ['repo'], 'programs': [{'name': 'repo.exe'}]},
    'osu': {'programs': [{'name': 'osu!.exe'}]},
    'outlast': {'steamAppIDs': [238320], 'steamFolders': ['outlast'], 'programs': [{'name': 'outlastlauncher.exe'}, {'name': 'olgame.exe'}, {'name': 'outlast-drmfree.exe'}]},   # v2 round 677 (96QZED)
    'satisfactory': {'steamAppIDs': [526870], 'steamFolders': ['satisfactory'], 'programs': [{'name': 'factorygamesteam.exe'}, {'name': 'factorygameegs.exe'}]},
    'the-witcher-3': {'steamAppIDs': [292030], 'steamFolders': ['the witcher 3', 'the witcher 3 wild hunt'], 'programs': [{'name': 'witcher3.exe'}]},
    'yakuza-6-the-song-of-life': {'steamAppIDs': [1388590], 'steamFolders': ['yakuza 6 - the song of life'], 'programs': [{'name': 'yakuza6.exe'}]},
    'euro-truck-simulator-2': {'steamAppIDs': [227300], 'steamFolders': ['euro truck simulator 2'], 'programs': [{'name': 'eurotrucks2.exe'}]},
    'gal-gun-2': {'steamAppIDs': [851890], 'steamFolders': ['galgun 2'], 'programs': [{'name': 'galgun2.exe'}, {'name': 'galgun2-win64-shipping.exe'}]},
    'hello-neighbor': {'programs': [{'name': 'helloneighbor.exe'}, {'name': 'helloneighbor-win64-shipping.exe'}]},
    # round 624 (agent A S7, V0FQAS): any copy of the game (no store limit), FEX's bigger alias table
    'borderlands-goty-enhanced': {'steamAppIDs': [729040], 'steamFolders': ['borderlandsgotyenhanced'], 'programs': [{'name': 'borderlandsgoty.exe'}]},
    'dead-space-2023': {'steamAppIDs': [1693980], 'steamFolders': ['dead space (2023)']},   # no program: the 2008 game's is Dead Space.exe too
    'schedule-i': {'steamAppIDs': [3164500], 'steamFolders': ['schedule i'], 'programs': [{'name': 'schedule i.exe'}]},
    'dokimon-quest': {'steamAppIDs': [2019300]},   # no log names its folder or program yet
    'sonic-adventure-dx': {'steamAppIDs': [71250], 'programs': [{'name': 'sonic.exe'}]},
    'requiem-avenging-angel': {'steamAppIDs': [493310], 'programs': [{'name': '3dfx.exe'}]},
    'friends-vs-friends': {'steamAppIDs': [1785150], 'steamFolders': ['friends vs friends'], 'programs': [{'name': 'friends vs friends.exe'}]},
    'fallout-4-other': {'programs': [{'name': 'fallout4launcher.exe', 'steam': False}, {'name': 'fallout4.exe', 'steam': False}]},
    'skyrim-special-edition-other': {'programs': [{'name': 'skyrimselauncher.exe', 'steam': False}, {'name': 'skyrimse.exe', 'steam': False}]},
    'wrc-9': {'steamAppIDs': [1267540], 'steamFolders': ['wrc 9 fia world rally championship'], 'programs': [{'name': 'wrc9.exe'}]},
    'doki-doki-literature-club': {'steamAppIDs': [698780], 'steamFolders': ['doki doki literature club'], 'programs': [{'name': 'ddlc.exe'}]},
    'outlast-2': {'programs': [{'name': 'outlast2.exe'}]},   # round 625 (owner's item 10, agent D2 S12)
    'batman-arkham-knight': {'steamAppIDs': [208650], 'steamFolders': ['batman arkham knight'], 'programs': [{'name': 'batmanak.exe'}]},   # item 12
    'dead-rising': {'steamAppIDs': [427190], 'steamFolders': ['dead rising'], 'programs': [{'name': 'deadrising.exe'}]},   # item 13
    'reanimal': {'programs': [{'name': 'reanimal.exe'}]},   # item 14
    'pragmata': {'steamAppIDs': [3357650], 'steamFolders': ['pragmata'], 'programs': [{'name': 'pragmata.exe'}]},   # agent L4 S3-a (NGEDJT)
    'what-lies-in-the-multiverse': {'programs': [{'name': 'what lies in the multiverse.exe'}]},   # the owner's item 26 (T3CXNQ, a GOG copy)
    'muv-luv-photonflowers': {'steamAppIDs': [889700], 'steamFolders': ['muv-luv photonflowers'], 'programs': [{'name': 'muv-luv_pf.exe'}]},   # item 26 (4FD24J)
    'nioh-2': {'steamAppIDs': [1325200], 'steamFolders': ['nioh2'], 'programs': [{'name': 'nioh2.exe'}]},   # round 626 T S1 (JTAJK9)
    'ghpc': {'programs': [{'name': 'ghpc.exe'}]},   # round 626 T S6 (52C1E3)
    'murder-miners': {'steamAppIDs': [274900], 'steamFolders': ['murderminers'], 'programs': [{'name': 'murder miners.exe'}]},   # round 626 T S8 (5F4YWN)
    'crosscode': {'steamFolders': ['crosscode'], 'programs': [{'name': 'crosscode.exe', 'beside': 'nw.dll'}]},   # round 626 U1 S3 (DBS8WF)
    'dead-island-definitive': {'steamAppIDs': [383150, 383180], 'steamFolders': ['dide', 'dirde'], 'programs': [{'name': 'deadislandgame.exe', 'beside': 'engine_x64_rwdi.dll'}, {'name': 'deadislandriptidegame.exe', 'beside': 'engine_x64_rwdi.dll'}]},   # round 626 G1 S14
    'football-manager-27': {'steamAppIDs': [4530370], 'steamFolders': ['football manager 27'], 'programs': [{'name': 'fm.exe', 'steam': True}]},   # round 626 P S3 (ANXA7R)
    'dead-or-alive-6': {'programs': [{'name': 'doa6.exe'}, {'name': 'doa6lr.exe'}]},   # round 630 G1 S8 (KEG3T2)
    'fifa-22': {'steamAppIDs': [1506830]},   # round 630 G1 S14 (RD2XDZ)
    'darksiders-warmastered-edition': {'steamAppIDs': [462780], 'steamFolders': ['darksiders warmastered edition'], 'programs': [{'name': 'darksiders1.exe'}]},   # round 630 G1 S9 (01XE9K)
    'grandchase': {'steamAppIDs': [985810], 'steamFolders': ['grandchase'], 'programs': [{'name': 'grandchase.exe'}]},   # round 630 G2 S7 (QB5XMM)
    'rotfront': {'steamAppIDs': [4502770], 'programs': [{'name': 'rotfront-win64-shipping.exe'}]},   # round 630 G2 S20 (FFJ9EQ)
    'bioshock': {'steamAppIDs': [7670], 'programs': [{'name': 'bioshock.exe'}]},   # round 630 O1 S11 (57C6EQ)
    'aliens-colonial-marines': {'programs': [{'name': 'acm.exe'}]},   # round 630 O1 S5 (PTF674)
    'hitman-blood-money': {'steamAppIDs': [6860], 'steamFolders': ['hitman blood money'], 'programs': [{'name': 'hitmanbloodmoney.exe'}]},   # round 630 O1 S19 (ZVQSNK)
    'hitman-contracts': {'steamAppIDs': [247430], 'steamFolders': ['hitman contracts'], 'programs': [{'name': 'hitmancontracts.exe'}]},   # round 630 O2 S1 (8JPXPD)
    'guacamelee-gold': {'steamAppIDs': [214770], 'steamFolders': ['guacamelee'], 'programs': [{'name': 'guac.exe'}]},   # round 630 O2 S1 (KKBJNY)
    'nfs-porsche-unleashed': {'programs': [{'name': 'porsche.exe'}]},   # round 630 O2 S8 (6QXWP8)
    'resident-evil-5': {'steamAppIDs': [21690], 'steamFolders': ['resident evil 5'], 'programs': [{'name': 're5dx9.exe'}]},   # round 630 O2 S9 (63ZC32)
    'stalker-xray-engine': {'steamAppIDs': [4500, 20510, 41700], 'steamFolders': ['stalker clear sky'], 'programs': [{'name': 'xrengine.exe'}]},   # round 630 O2 S10 (B2ZXF4)
    'tales-of-zestiria': {'steamAppIDs': [351970], 'steamFolders': ['tales of zestiria'], 'programs': [{'name': 'tales of zestiria.exe'}]},   # round 630 O2 S11 (TS51A7)
    'the-witcher-enhanced-edition': {'steamAppIDs': [20900], 'steamFolders': ['the witcher enhanced edition'], 'programs': [{'name': 'witcher.exe'}]},   # round 630 O3 S6 (STQXBJ)
    'cult-of-the-lamb': {'steamAppIDs': [1313140], 'steamFolders': ['cult of the lamb'], 'programs': [{'name': 'cult of the lamb.exe'}]},   # round 630 U S7 (4DR32H)
    'baldurs-gate-3': {'steamAppIDs': [1086940], 'steamFolders': ['baldurs gate 3'], 'programs': [{'name': 'larilauncher.exe'}, {'name': 'bg3.exe'}, {'name': 'bg3_dx11.exe'}]},   # round 630 T1 S9 (YZ6WCQ)
    'vampire-bloodlines': {'programs': [{'name': 'vampire.exe', 'beside': 'launcher.dll'}]},   # round 630 O3 S10
    'goldsrc-hl-exe': {'programs': [{'name': 'hl.exe', 'beside': 'sw.dll'}]},   # round 630 O3 S14
    'arcade-paradise': {'programs': [{'name': 'arcadeparadise.exe'}]},   # round 630 U S4
    'toem': {'programs': [{'name': 'toem.exe'}]},   # round 630 U S4
    'bendy-and-the-ink-machine': {'steamAppIDs': [622650], 'programs': [{'name': 'bendy and the ink machine.exe'}]},   # round 630 U S5
    'shroom-and-gloom': {'programs': [{'name': 'shroom and gloom.exe'}]},   # round 630 U S12
    'peak': {'steamFolders': ['peak'], 'programs': [{'name': 'peak.exe', 'beside': 'UnityPlayer.dll'}]},   # round 630 T1 S31 (Q335M7)
    'tekken-7': {'steamAppIDs': [389730], 'steamFolders': ['tekken 7'], 'programs': [{'name': 'tekken 7.exe'}, {'name': 'tekkengame-win64-shipping.exe'}]},   # round 630 G3 S4 (37CPHE)
    'call-of-duty-modern-warfare-2-2009': {'steamAppIDs': [10180], 'programs': [{'name': 'iw4sp.exe'}]},   # round 626 G1 S9
    'cyberpunk-2077': {'steamAppIDs': [1091500], 'steamFolders': ['cyberpunk 2077'], 'programs': [{'name': 'cyberpunk2077.exe'}]},   # round 626 G1 S11
    'deadlock': {'steamAppIDs': [1422450], 'steamFolders': ['deadlock'], 'programs': [{'name': 'deadlock.exe', 'beside': 'engine2.dll'}]},   # round 626 G1 S15
    'power-drill-massacre': {'programs': [{'name': 'power drill massacre.exe'}]},   # round 626 P S9 (641PEM)
    'hellblade-senuas-sacrifice': {'programs': [{'name': 'hellbladegame-win64-shipping.exe'}]},   # round 626 P S6 (7Q84EK)
    'valheim': {'steamAppIDs': [892970], 'steamFolders': ['valheim'], 'programs': [{'name': 'valheim.exe'}]},   # round 626 U2 S2 (FWK09J)
    'overcooked-2': {'steamAppIDs': [728880], 'steamFolders': ['overcooked! 2'], 'programs': [{'name': 'overcooked2.exe'}]},   # round 626 U2 S3 (FFTMY3)
    'oxygen-not-included': {'steamAppIDs': [457140], 'steamFolders': ['oxygennotincluded'], 'programs': [{'name': 'oxygennotincluded.exe'}]},   # round 626 U2 S1 (6AYV8K)
    'caravan-sandwitch': {'steamAppIDs': [1582650], 'steamFolders': ['caravansandwitch'],
                          'programs': [{'name': 'caravansandwitch-win64-shipping.exe'}, {'name': 'caravansandwitch.exe'}]},   # round 626 U1 S2 (17CHXD)
    'dragon-age-origins': {'steamAppIDs': [47810], 'steamFolders': ['dragon age ultimate edition'], 'programs': [{'name': 'daorigins.exe'}]},   # round 626 A2 S9 (2YQ7DJ)
    'reskate': {'programs': [{'name': 'reskateios.exe'}]},   # round 626 T S9 (0DYVWN)
    'haak': {'programs': [{'name': 'haak.exe', 'beside': 'UnityPlayer.dll'}]},   # round 626 U1 S9 (9QPJ2J)
    'bioshock-remastered-epic': {'programs': [{'name': 'bioshockhd.exe', 'beside': 'EOSSDK-Win32-Shipping.dll'}]},   # round 626 G1 S6 (VV1JGH)
    'hollow-knight-silksong': {'steamAppIDs': [1030300], 'steamFolders': ['hollow knight silksong'], 'programs': [{'name': 'hollow knight silksong.exe'}]},   # round 626 V (DF0537)
    'hollow-knight': {'steamAppIDs': [367520], 'steamFolders': ['hollow knight'], 'programs': [{'name': 'hollow_knight.exe'}]},   # round 626 V (H3SBFV)
    'burnout-paradise': {'steamAppIDs': [24740], 'programs': [{'name': 'burnoutparadise.exe'}]},   # round 626 G1 S7 (7MSNGW; any copy)
    'poppy-playtime': {'steamAppIDs': [1721470], 'steamFolders': ['poppy playtime'], 'programs': [{'name': 'playtimelauncher.exe'}, {'name': 'playtimelauncher-win64-shipping.exe'}]},   # round 626 A2 S7 (6DS3FK)
    'dark-souls-ptde': {'steamAppIDs': [211420], 'steamFolders': ['dark souls prepare to die edition']},   # round 626 A1 S7 (DMWDNW)
    'saints-row-the-third': {'steamAppIDs': [55230], 'steamFolders': ['saints row the third']},   # round 626 A1 S7 (T3P8HK)
    'sleeping-dogs-definitive-edition': {'steamAppIDs': [307690], 'steamFolders': ['sleepingdogsdefinitiveedition']},   # round 626 A1 S7 (SXH6T6)
    'call-of-duty-black-ops': {'steamAppIDs': [42700], 'steamFolders': ['call of duty black ops']},   # round 626 A1 S7 (QJYC1M)
    'the-wolf-among-us-remastered': {'steamAppIDs': [3884860], 'steamFolders': ['the wolf among us remastered'],
                                     'programs': [{'name': 'thewolfamongusremastered.exe'}]},   # round 630 T2 S14 (T42FW2)
    'sable': {'programs': [{'name': 'sable.exe'}]},   # round 630 T2 S14 (TGE3CV)
    'the-darkside-detective-2': {'programs': [{'name': 'thedarksidedetective2.exe'}]},   # round 630 T2 S10 (CKCAAD)
    'payday-2': {'steamAppIDs': [218620], 'steamFolders': ['payday 2'], 'programs': [{'name': 'payday2.exe'}]},   # round 630 G2 S6 (5GYAQA)
    'halo-the-master-chief-collection': {'steamAppIDs': [976730], 'steamFolders': ['halo the master chief collection'],
                                         'programs': [{'name': 'mcc-win64-shipping.exe'}]},   # round 630 Discord (1NT0Q7)
    'football-manager-26': {'steamAppIDs': [3551340], 'steamFolders': ['football manager 26']},   # round 630 Discord (KT8N4X)
    # build 632 (OpenGL, gl-backend): the games whose archive logs end at the GL-absent stub; the app ids and names are the logs'
    'the-binding-of-isaac-rebirth': {'steamAppIDs': [250900], 'steamFolders': ['the binding of isaac rebirth'], 'programs': [{'name': 'isaac-ng.exe'}]},
    'mewgenics': {'steamAppIDs': [686060], 'steamFolders': ['mewgenics'], 'programs': [{'name': 'mewgenics.exe'}]},
    'doom-3-bfg-edition': {'steamAppIDs': [208200], 'steamFolders': ['doom 3 bfg edition'], 'programs': [{'name': 'doom3bfg.exe'}]},
    'darkest-dungeon': {'steamAppIDs': [262060], 'steamFolders': ['darkestdungeon'], 'programs': [{'name': 'darkest.exe'}]},
    'battle-brothers': {'steamAppIDs': [365360], 'steamFolders': ['battle brothers'], 'programs': [{'name': 'battlebrothers.exe'}]},
    'balatro': {'steamAppIDs': [2379780], 'steamFolders': ['balatro'], 'programs': [{'name': 'balatro.exe'}]},
    'borderlands-2': {'steamAppIDs': [49520], 'steamFolders': ['borderlands 2'], 'programs': [{'name': 'borderlands2.exe'}]},   # round 632 (D1.8)
    'the-escapists-2': {'steamAppIDs': [641990], 'steamFolders': ['the escapists 2'], 'programs': [{'name': 'theescapists2.exe'}]},   # round 632 (D1.9)
    'dark-souls-remastered': {'steamAppIDs': [570940], 'steamFolders': ['dark souls remastered'],
                              'programs': [{'name': 'darksoulsremastered.exe'}]},   # round 632 (D1.5; ZK8VQ0, YV18JB, WHVV4H, ZJC49F, 940J20)
    'the-last-of-us-part-1': {'steamAppIDs': [1888930], 'steamFolders': ['the last of us part i'],
                              'programs': [{'name': 'tlou-i.exe'}, {'name': 'tlou-i-l.exe'},
                                           {'name': 'launcher.exe', 'beside': 'tlou-i.exe'}]},   # round 634 (24TC8Y, W5M7YN, S0M36P, 8GRXB9, the four of 633)
    'slime-rancher-2': {'steamAppIDs': [1657630], 'steamFolders': ['slime rancher 2'], 'programs': [{'name': 'slimerancher2.exe'}]},
    'far-cry-4': {'steamAppIDs': [298110], 'steamFolders': ['far cry 4'], 'programs': [{'name': 'farcry4.exe', 'steam': True}]},   # build 652
    'trackmania': {'steamAppIDs': [2225070], 'steamFolders': ['trackmania'], 'programs': [{'name': 'trackmania.exe', 'steam': True}]},   # build 666
}
# Round 632 (the Steam CEG fix of build 632, upstream Madeira #519 and the recipes that ride on it; agent ajan68). Every new line is for build 632 on or an
# older key that is already allowed; the three new rules start with build 632, so no older build gets them (they keep the standard rule).
_rules632 = {r['id']: r for r in recs['rules']}
_bo1 = _rules632['call-of-duty-black-ops']
assert _bo1['version'] == 2 and _bo1['switches'] == {'resolution': '1280x720'} and _bo1['config'][-1] == {'line': 'gpu-card = nvidia-7900gs', 'minBuild': 632} \
    and _bo1['config'][:-1] == ["# BCD's recommended settings for Call of Duty: Black Ops.",
                                "# Reset to Recommended, at the bottom of the game's settings, brings them back.", 'env.MADEIRA_EC_HOOK_TRACE = 0',
                                {'line': 'env.MADEIRA_DOCK_INSTALL_SKIP = directx', 'minBuild': 626}], _bo1
for _id in ('borderlands-2', 'the-escapists-2', 'dark-souls-remastered'):
    assert _rules632[_id]['version'] == 1 and _rules632[_id]['minBuild'] == 632 and 'switches' not in _rules632[_id], _id
assert presets['borderlands-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0'], presets['borderlands-2']
assert presets['dark-souls-remastered']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'env.MADEIRA_PAD_EARLY_SLOT = 1'] \
    and presets['dark-souls-remastered']['line_builds'][3:] == [(576, 1000000000), (630, 1000000000)], presets['dark-souls-remastered']
# Round 634 (The Last of Us Part I): the AVX switch the game needs to get as far as its own stop, and the two keyed diagnostics of build 634 (log only /
# an experiment, ios_big_hint.h); the rule starts with build 634, so no older build gets the keys it does not read.
_tlou = _rules632['the-last-of-us-part-1']
# v2 (build 635, the owner's build-634 logs): the experiment's mode 2 from build 635 (the game's area base moved); build 634 keeps mode 1.
# v3 (build 639, the owner's build-638 logs): the NVIDIA switch (the game refuses another vendor) and d3d12-device9 = 1 from build 639
# (the game asks its 12_0 device for ID3D12Device9 and refuses every level without it).
# v4 (build 640, the owner's build-639 logs): env.MADEIRA_NVAPI_DEVICE_ID = 2544 from build 640 (NVAPI's PCI device id as DXGI's).
# v5 (build 641, the owner's build-640 log): env.MADEIRA_DIALOG_CODE_DUMP = 1 from build 641 (log only: the code that showed the box).
# v6 (build 641, the exe read on 2026-11-07): d3d12-binding-tier = 3 and d3d12-typed-uav-load = 1 from build 641 (the game requires both).
# v7 (build 643, the owner's build-642 logs): d3d12-pipeline-library = 1 from build 643 (SHADER_CACHE then reports LIBRARY).
# v8 (build 643, the owner's build-643 logs of 12:13 and 12:17): d3d12-pso-cached-blob = 1 and heap-backing = 0 (both proven by hand).
# v9 (build 645): a note only (build 644 ended the game at its start; 645 fixes that).
# v10 (build 646, the owner's build-645 logs of 18:09): dxil-target-latest = 1 and pso-placeholder = 1 (a pixel shader the converter refused, code 7).
# v11 (build 646, the owner's build-645 log of 18:21: pso-placeholder by hand, main menu, picture wrong): msc-unbounded-retry = 1 from
#     build 646 (two compute shaders refused with code 4 on table ranges "t1-unbounded" / "t10-unbounded").
# v12 (build 646, the owner's build-645 log of 18:37: the game started loading the world and asked for slot 32 of its 32 GB, "[big-hint] r644
#     OUT OF ROOM"): env.MADEIRA_BIG_HINT_EXACT = 3 from build 646; mode 2 ends with build 645.
# v13 (build 646, the owner's start of 19:59 with 256 MB slots: slot 128 was the end): mode 3 is 64 MB slots from build 646 (code), and the
#     owner's own lines of that start from build 646: swap-mb = 8192, swap-mode = 2, swap-min-mb = 1, mempool-mb = 4096, vram-mb = 2304.
# v14 (build 647, the owner's build-646 start of 2026-11-09 07:29: a GPU hang, then MeshRayCaster's result guards read 0xfefefefe):
#     encoder-labels = 1 and dxil-dump of the ray-casting and transparency-resolve compute shaders from build 647 (log only).
# v15 (the owner's build-647 start of 11:25: the hang is CS_ComputeVolProbeBufferWriteCache; the ray shaders came): dxil-dump names the
#     volumetric probe shaders instead (log only).
# v16 (build 648, the owner's starts of 13:15 and 13:39: the probe shaders' k-d tree walk never ends): dxil-loop-guard caps the loops
#     of CS_ComputeVolProbeBufferWriteCache and CS_ComputeVolProbeBuffer (two hashes each) from build 648.
# v17 (build 649, the owner's starts of 19:51 to 20:10 on 648: the hang gone, the ray-cast guards still wrong): the dxil-dump line ends with
#     build 648; trace-buffer-size, trace-dispatch and trace-dispatch-cb-offset from build 649 (log only).
# v18 (build 651, the owner's build-650 start of 2026-11-10 08:11: the ray-cast assertion gone, the first level loading, then "threadHandle != 0":
#     no 8 MB gap for a thread stack while the unclaimed 8 GB cage holdback held half of Wine's band): env.MADEIRA_CAGE_RELEASE = 1 from build 650;
#     trace-buffer-size ends with build 650; dxil-dump of the exposure shaders from build 650 (the menu's room far too bright; log only).
# v19 (build 651, the owner's build-650 start of 09:05 with the line by hand: the host's allocator ran dry three seconds after the
#     hand-over): env.MADEIRA_CAGE_RELEASE = 1 for build 650 only, = 2 (no holdback at all) from build 651; the ray-cast traces and the
#     exposure dxil-dump end with build 650; trace-dispatch of CS_ExposureControl and CS_DoHistogramMerge (every 301st, 24 in all)
#     from build 651 (log only: their GPU-only exposure state before they run).
# v20 (build 652, the owner's build-651 start of 10:42: Ellie in the first scene, faces black, walls missing, killed at 8187 MB):
#     heap-backing = 0 ends with build 651, heap-backing = 2 (buffer and render-target/depth heaps backed) from build 652; the exposure
#     traces end with build 651 (the menu's exposure is the game's own fixed EV).
# v21 (build 656, the owner's build-655 start of 2026-11-11 21:58: no deferred light, fixed in the code: typed buffer UAV clears):
#     view-census = 1 for build 656 only (log only: the typed buffer views without a Metal texture-buffer format, R32G32B32).
# v22 (the owner's six build-656 starts of 2026-11-12: the picture right; the warm start killed at 8144 MB with 104,502 Metal shader
#     libraries, 2.8 GB, kept for ~126,500 pipelines): pso-lazy-libs = 1 and quiet-log = 1 from build 656; encoder-labels and the two
#     code dumps end with build 656; ind-probe = 0 from build 657.
# v23 (the owner's build-656 start of 2026-11-12 19:48 with pso-lazy-libs and quiet-log: no kill, peak 5746 MB; 11-16 fps in play):
#     typed-view-unlocked = 1 from build 657 (25,000 to 100,000 typed buffer views a second, 0.9-1.7 s of waiting on the view lock
#     per second). The swap lines stay (the file holds the game's own 5156 MB arena and its 992 MB upload buffer).
#     env.MADEIRA_LOCK_ORPHAN = stamped from build 656 (the reaper released the layer's private-data lock while its owner lived).
# v24 (the owner, 2026-11-14: "şu listeyi TLOU1 için sabitle"): from build 658 the list is exactly the owner's tested lines in his
#     order (Lossless Scaling frame generation worked); env.MADEIRA_SWAP_HEAT = 1 from build 659 (its app allows the env name);
#     every older line ends with build 657, so builds 634-657 keep v23's lines.
assert _tlou['version'] == 25 and _tlou['minBuild'] == 634 and _tlou['switches'] == {'avx': True, 'nvidia': True, 'fpsMode': 3}, _tlou
def _tlou_at(build):
    return [l if isinstance(l, str) else l['line'] for l in _tlou['config']
            if isinstance(l, str) or l.get('minBuild', 0) <= build <= l.get('maxBuild', 10**9)]
_tlou_owner = ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_JUMBO_CODE_DUMP = 1', 'env.MADEIRA_BIG_HINT_EXACT = 3', 'd3d12-device9 = 1',
               'env.MADEIRA_SWAP_HEAT = 1', 'replay-split = 1', 'env.MADEIRA_NVAPI_DEVICE_ID = 2544', 'env.MADEIRA_DIALOG_CODE_DUMP = 1',
               'd3d12-binding-tier = 3', 'd3d12-typed-uav-load = 1', 'd3d12-pipeline-library = 1', 'd3d12-pso-cached-blob = 1',
               'heap-backing = 2', 'dxil-target-latest = 1', 'pso-placeholder = 1', 'msc-unbounded-retry = 1', 'swap-mb = 2048', 'swap-mode = 2',
               'swap-min-mb = 1', 'mempool-mb = 4096', 'vram-mb = 2304', 'pso-lazy-libs = 1', 'quiet-log = 1', 'encoder-labels = 1',
               'dxil-loop-guard = 0ce675ed7672ae5c,f29c8ad0554fb5d1,04433266053a3aea,fab3cc183c227c6c', 'env.MADEIRA_CAGE_RELEASE = 2',
               'view-census = 1', 'lossless-scaling = 1']
assert _tlou_at(659)[2:] == _tlou_owner + ['low-graphics-tip = 1'], _tlou_at(659)
assert _tlou_at(658)[2:] == [l for l in _tlou_owner if l != 'env.MADEIRA_SWAP_HEAT = 1'] + ['low-graphics-tip = 1'], _tlou_at(658)
assert _tlou_at(657)[2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_BIG_HINT_EXACT = 3', 'd3d12-device9 = 1', 'env.MADEIRA_NVAPI_DEVICE_ID = 2544',
                             'd3d12-binding-tier = 3', 'd3d12-typed-uav-load = 1', 'd3d12-pipeline-library = 1', 'd3d12-pso-cached-blob = 1',
                             'heap-backing = 2', 'dxil-target-latest = 1', 'pso-placeholder = 1', 'msc-unbounded-retry = 1', 'swap-mb = 8192',
                             'swap-mode = 2', 'swap-min-mb = 1', 'mempool-mb = 4096', 'vram-mb = 2304',
                             'dxil-loop-guard = 0ce675ed7672ae5c,f29c8ad0554fb5d1,04433266053a3aea,fab3cc183c227c6c', 'env.MADEIRA_CAGE_RELEASE = 2',
                             'pso-lazy-libs = 1', 'quiet-log = 1', 'ind-probe = 0', 'typed-view-unlocked = 1', 'env.MADEIRA_LOCK_ORPHAN = stamped',
                             'low-graphics-tip = 1'], _tlou_at(657)
# Slime Rancher 2 (2026-11-08, a tester's "Failed to load il2cpp" fixed with a wintypes.dll copy): Megabonk's two Unity IL2CPP lines.
assert presets['slime-rancher-2']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_WINTYPES = 1', 'env.MADEIRA_WGI_HOST_PADS = 1'] \
    and presets['slime-rancher-2']['version'] == 1 and presets['slime-rancher-2']['line_builds'][3:] == [(575, 1000000000), (0, 1000000000)], \
    presets['slime-rancher-2']
# Build 652 (Ubisoft Connect's games): Far Cry 4 starts with build 652, whose switches it needs (the DxDiag provider, the OpenGL extension list,
# the hook zone, the code-buffer policy, the three Ubisoft Connect lines, the Xbox 360 controller identity and the plain audio beat), so no older build gets the rule; Ubisoft Connect v2 re-checks its
# infinite waits on an address from build 635.
_fc4 = _rules632['far-cry-4']
assert _fc4['version'] == 1 and _fc4['minBuild'] == 652 and 'switches' not in _fc4, _fc4
assert presets['far-cry-4']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X64_IMAGE_NOCOPY = 1', 'pool-split = 1', 'pool-split-retry = 1',
                                             'env.MADEIRA_D3D9_X64 = dxmt', 'env.MADEIRA_OPTIN_DLLS = dxdiagn,ddraw', 'env.MADEIRA_GL_EMPTY_EXTENSIONS = 1',
                                             'env.MADEIRA_X64_HOOK_ZONE = 1', 'env.MADEIRA_POOL_CODE_FOREGROUND = 1', 'env.MADEIRA_SLEEP_KERNEL_APC = 1',
                                             'env.MADEIRA_WOA_RECHECK = 1', 'env.MADEIRA_KILL_REAP = 1', 'env.MADEIRA_SELF_WRITE = 1',
                                             'env.MADEIRA_FEX_SPLIT_LOCK = 1', 'env.MADEIRA_PAD_MODE = xbox360',
                                             'env.MADEIRA_AUDIO_LEAD_MS = 0'] \
    and presets['far-cry-4']['line_builds'][2:] == [(0, 1000000000)] * 5 + [(652, 1000000000)] * 11, presets['far-cry-4']
_uc = _rules632['ubisoft-connect']
assert _uc['version'] == 2 and presets['ubisoft-connect']['lines'][2:] == ['env.MADEIRA_EC_HOOK_TRACE = 0', 'env.MADEIRA_X86_FAULT_DUMP = 1',
                                                                           'env.MADEIRA_WOA_RECHECK = 1', 'env.MADEIRA_SELF_WRITE = 1',
                                                                           'env.MADEIRA_FEX_SPLIT_LOCK = 1'] \
    and presets['ubisoft-connect']['line_builds'][3:] == [(598, 1000000000)] + [(652, 1000000000)] * 3, presets['ubisoft-connect']
assert 'MADEIRA_CONTROLS_XBOX_DEFAULT' not in json.dumps(recs) and 'IMAGE_LOW_ALIAS' not in json.dumps(recs), 'names the list policy does not know yet'
for ident, p in presets.items():
    assert p['match'] == MATCH.get(ident), (ident, p['match'])
assert presets['standard']['match'] is None and list(MATCH) == list(presets)[:-1]
# The Swift that applies a match (GameRecommendationList.match, GameRecommendations.swift).
match = block(lists_src, '    func match(windowsPath: String, steamAppID: Int?, fileExists: (String) -> Bool,\n'
                         '               programsIn: ((String) -> [String])? = nil) -> GameRecommendation? {\n        let path',
              '\n    }\n')
assert 'guard last.hasSuffix(".exe") else {' in match and 'let installFolder = last == steamFolder ? steamFolder : nil' in match
assert 'if let steamAppID, match.steamAppIDs.contains(steamAppID) { return true }' in match
assert 'if let installFolder, match.steamFolders.contains(installFolder) { return true }' in match
assert 'let inSteam = steamAppID != nil || steamFolder != nil' in match
assert 'for program in match.programs where program.name == last {' in match
assert 'if let steam = program.steam, steam != inSteam { continue }' in match
assert 'if let beside = program.beside, !fileExists(folder + "\\\\" + beside) { continue }' in match
assert 'if let notBeside = program.notBeside, fileExists(folder + "\\\\" + notBeside) { continue }' in match
assert match.index('if let rec = rules.first(where: { rule in') < match.index('for rule in rules {'), 'Steam folders before programs'
# Round 668 N110 (owner 2026-11-17): the programs-only rules on a library Steam start (the Swift checks in main below).
assert 'guard steamAppID != nil || installFolder != nil, let programsIn else { return nil }' in match
assert 'guard let match = rule.match, match.steamAppIDs.isEmpty, match.steamFolders.isEmpty else { continue }' in match
assert 'for program in match.programs where program.steam != false {' in match

# Where the app applies them.
save = block(library, '    func save(_ entry: LibraryEntry) {', '\n    }\n')
assert save.index('let isNew = !next.contains { $0.id == entry.id || (entry.steamAppID != nil && $0.steamAppID == entry.steamAppID) }') \
    < save.index('GameRecommendations.prepare(&entry, new: isNew)') < save.index('persist(next)')
init = block(library, '    private init() {', '\n    }\n')
assert init.index('resetPhoneResolution()') < init.index('applyRecommendations()')
apply_all = block(library, '    private func applyRecommendations() {', '\n    }\n')
assert 'guard !readOnly' in apply_all and 'GameRecommendations.prepare(&next[i])' in apply_all and 'persist(next)' in apply_all
# Wave 3 (2026-10-19): the classic Game details page (its first sight, Reset to Recommended and Remove), the classic
# library's Add by hand and the earlier home screen's launch and settings sheet are deleted. First sight is decided where
# the engine decides it (LibraryModel.save, the start-up pass and ContentView.launchLibraryEntry, checked here), and BCD's
# game page shows the list and offers Reset to Recommended through the same calls.
assert 'struct LibraryDetail' not in library and 'GameSettingsSheet' not in library + content
bcd_page = (app / 'BCDGamePageLive.swift').read_text()
assert 'change(game) { entry in _ = GameRecommendations.reset(&entry) }' in bcd_page
assert 'if let rec = GameRecommendations.recommendation(for: entry) {' in bcd_page
launch = block(content, '    private func launchLibraryEntry(_ entry: LibraryEntry) {', '\n    }\n')
prepare = 'if GameRecommendations.prepare(&entry, new: isNew) { library.save(entry) }'
assert launch.index(prepare) < launch.index('startLibraryEntry(entry)')
assert launch.index(prepare) < launch.index('profile: entry')
start_library = block(content, '    private func startLibraryEntry(_ entry: LibraryEntry) {', '\n    }\n')
assert 'BCDLaunch.applyLibrary(entry, sessionLog: false)' in start_library
start_dock = block(content, '    private func startDock(', '\n    }\n')
assert 'BCDLaunch.applyLibrary(profile, sessionLog: false)' in start_dock
for name in ('GameRecommendations.swift', 'GameRecommendationsApply.swift'):
    assert project.count(f'/* {name} in Sources */') == 2, name   # PBXBuildFile and the Sources phase
    assert project.count(f'/* {name} */') == 3, name              # fileRef, PBXFileReference and the group
# The rules: first sight only for a game with nothing of its own; switches only on first sight or a reset.
due = block(apply_src, '    private static func due(', '\n    }\n')
assert due.index('guard mark != "", let rec = recommendation(') < due.index('let text = GameProfile(windowsPath: windowsPath).text')
assert 'guard mark != stamp(rec), mark.hasSuffix("#" + fileHash(text)) else { return nil }' in due
assert '!(text + (ownLines ?? "")).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty' in due and 'setMark("", windowsPath)' in due
# The standard list for every game but the Desktop, and later a game's own list over it as on first sight.
fallback = block(apply_src, '    static func recommendation(windowsPath: String, steamAppID: Int?) -> GameRecommendation? {', '\n    }\n')
assert 'if let rec = match(windowsPath: windowsPath, steamAppID: steamAppID, fileExists: driveFileExists,\n                           programsIn: drivePrograms) { return rec }' in fallback
assert 'return parts.count > 1 ? standard : nil' in fallback
assert 'let fromStandard = mark.hasPrefix(standardID + "#") && rec.id != standardID' in due
assert 'static let standardID = "standard"' in lists_src
assert 'entry.desktop == true ? nil : recommendation(windowsPath: entry.windowsPath, steamAppID: entry.steamAppID)' in apply_src
put = block(apply_src, '    private static func put(', '\n    }\n')
assert 'guard file.text == rec.fileText' in put and 'if kind != .updated {' in put
assert 'LibraryPrefs.setSafeSync(!on, for: windowsPath)' in put and 'LibraryPrefs.setScreen(size, for: windowsPath)' in put
home_lines = block(apply_src, '    private static func libraryLines(for windowsPath: String) -> String {', '\n    }\n')
assert 'if entry.steamAppID != nil, key.hasPrefix(path + "\\\\")' in home_lines and 'GameProfile(windowsPath: entry.windowsPath).text' in home_lines
assert 'takeEntryFields(rec, &entry)\n            LibraryModel.shared.save(entry)' in apply_src
print('PASS: first sight in the library (start-up, save, start); BCD\'s game page resets to the recommended list')

# The Swift fixture: the real files with small stand-ins for the app types they use.
stable_hash = block(files, '    static func stableHash(_ s: String) -> UInt64 {', '\n    }\n')
profile_text = block(profiles, '    var text: String {', '\n    }\n')
profile_parse = block(profiles, '    static func parse(_ text: String) -> [String: String] {', '\n    }\n')
stubs = r'''import Foundation

enum CoverStore {
''' + stable_hash + r'''}

enum DisplayMode: String { case fit, fill, stretch, aspect }

enum ResolutionChoices { static var screen720Value: String? { "1568x720" } }   // a 19.5:9 iPhone

final class LibraryModel {
    static let shared = LibraryModel()
    var entries: [LibraryEntry] = []
    func save(_ entry: LibraryEntry) {
        if let i = entries.firstIndex(where: { $0.windowsPath == entry.windowsPath }) { entries[i] = entry } else { entries.append(entry) }
    }
    static var drive: URL { URL(fileURLWithPath: ProcessInfo.processInfo.environment["MADEIRA_TEST_DRIVE"]!, isDirectory: true) }
}

final class LogStore {
    static let shared = LogStore()
    enum Level { case info, error }
    var lines: [String] = []
    func log(_ message: String, level: Level = .info) { lines.append(message) }
}

struct ConfigOption {
    enum Kind { case bool, int, text, choice }
    let key: String
    let category: String
    init(key: String, title: String, kind: Kind, defaultValue: String, category: String, note: String,
         choices: [(String, String)], sources: [String]) {
        self.key = key
        self.category = category
    }
}

enum ConfigCatalog {}

struct LibraryEntry {
    var title: String
    var windowsPath: String
    var steamAppID: Int? = nil
    var desktop: Bool? = nil
    var config: String? = nil
    var resolution = "1408x648"
    var display: String? = nil
    var fpsMode = 1
    var fastSync: Bool? = nil
    var semaphoreFastPath: Bool? = nil
}

final class PrefStore {
    static let shared = PrefStore()
    var flags: [String: Bool] = [:]
    var screens: [String: String] = [:]
}

enum LibraryPrefs {
    static let screenSizes = ["", "1280x720", "fill", "fill-mfx15", "1600x900", "1920x1080"]
    static func avx(_ path: String) -> Bool { PrefStore.shared.flags["avx|" + path] ?? false }
    static func setAVX(_ on: Bool, for path: String) { PrefStore.shared.flags["avx|" + path] = on ? true : nil }
    static func nvidia(_ path: String) -> Bool { PrefStore.shared.flags["nvidia|" + path] ?? false }
    static func setNvidia(_ on: Bool, for path: String) { PrefStore.shared.flags["nvidia|" + path] = on ? true : nil }
    static func wineVCRT(_ path: String) -> Bool { PrefStore.shared.flags["vcrt|" + path] ?? false }
    static func setWineVCRT(_ on: Bool, for path: String) { PrefStore.shared.flags["vcrt|" + path] = on ? true : nil }
    static func safeSync(_ path: String) -> Bool { PrefStore.shared.flags["safe|" + path] ?? false }
    static func setSafeSync(_ on: Bool, for path: String) { PrefStore.shared.flags["safe|" + path] = on ? true : nil }
    static func screen(_ path: String) -> String { PrefStore.shared.screens[path] ?? "" }
    static func setScreen(_ size: String, for path: String) { PrefStore.shared.screens[path] = size.isEmpty ? nil : size }
}

struct GameProfile {
    let windowsPath: String
    var url: URL? {
        URL(fileURLWithPath: ProcessInfo.processInfo.environment["MADEIRA_TEST_CONFIGS"]!, isDirectory: true)
            .appendingPathComponent(String(format: "%016llx.cfg", CoverStore.stableHash(windowsPath.lowercased())))
    }
''' + profile_text + profile_parse + '}\n'

main = r'''import Foundation

func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { print("FAILED (main.swift line \(line)): \(what)"); exit(1) }
}

let R = GameRecommendations.self
let steam = #"C:\Program Files (x86)\Steam\steamapps\common"#

// The lists: the repository's recommended/recommendations.json, the app's bundle resource, read as
// the app reads it (RecommendationsStore.initialList); no download is kept here.
RecommendationsStore.builtInURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["BCD_TEST_RECOMMENDATIONS"]!)
RecommendationsStore.directory = URL(fileURLWithPath: ProcessInfo.processInfo.environment["BCD_TEST_RECS_DIR"]!, isDirectory: true)
RecommendationsStore.build = 602
check(R.active.origin == .builtIn && R.all.count == @RULE_COUNT@ && R.standard?.id == "standard", "the built-in list")
let turingAt726 = RecommendationsStore.builtInFile()?.list(build: 726, origin: .builtIn)
let turingAt725 = RecommendationsStore.builtInFile()?.list(build: 725, origin: .builtIn)
let turingInstall = steam + #"\Turing Complete"#
check(turingAt726?.match(windowsPath: turingInstall, steamAppID: 1444480, fileExists: { _ in true })?.id == "turing-complete"
      && turingAt725?.match(windowsPath: turingInstall, steamAppID: 1444480, fileExists: { _ in true }) == nil
      && turingAt726?.match(windowsPath: "Turing Complete.exe", steamAppID: nil, fileExists: { _ in true }) == nil,
      "Turing Complete's executable page recheck is scoped to its Steam entry on the first build that ships it")
// Upstream port 2026-10-25 (build 602): The Adventures of Elliot's rule and lines are for this build and later; an older build reads the list without the rule.
check(RecommendationsStore.builtInFile()?.list(build: 601, origin: .builtIn).rules.contains { $0.recommendation.id == "the-adventures-of-elliot" } == false
      && RecommendationsStore.builtInFile()?.list(build: 602, origin: .builtIn).rules.contains { $0.recommendation.id == "the-adventures-of-elliot" } == true
      && RecommendationsStore.builtInFile()?.list(build: 601, origin: .builtIn).rules.count == @RULE_COUNT@ - 1,
      "the Elliot rule is dropped by build 601 and kept from 602")
// Night round 2026-11-11 (T1, "[build] v0.1.634 (634.4)"): a re-signed copy's CFBundleVersion "634.4" reads as build 634, not "unknown".
check(RecommendationsStore.buildNumber("634") == 634 && RecommendationsStore.buildNumber("634.4") == 634
      && RecommendationsStore.buildNumber("x") == nil && RecommendationsStore.buildNumber("") == nil,
      "CFBundleVersion 634 and 634.4 are build 634; text is no build")

extension GameRecommendations {
    static func rule(_ id: String) -> GameRecommendation { all.first { $0.id == id }! }
    static var rdr2Steam: GameRecommendation { rule("rdr2-steam") }
    static var gta5EnhancedSteam: GameRecommendation { rule("gta5e-steam") }
    static var gta5EnhancedOther: GameRecommendation { rule("gta5e-other") }
    static var gta5LegacySteam: GameRecommendation { rule("gta5l-steam") }
    static var gta5LegacyOther: GameRecommendation { rule("gta5l-other") }
    static var ghostOfTsushima: GameRecommendation { rule("ghost-of-tsushima") }
    static var godOfWar: GameRecommendation { rule("god-of-war") }
}

func id(_ path: String, _ app: Int? = nil, files: [String] = []) -> String {
    let have = Set(files.map { $0.lowercased() })
    return R.match(windowsPath: path, steamAppID: app, fileExists: { have.contains($0.lowercased()) })?.id ?? "none"
}

// How a game is recognised.
let rdr2 = steam + #"\Red Dead Redemption 2"#
check(id(rdr2, 1174180) == "rdr2-steam", "RDR2 by its App ID")
check(id(rdr2) == "rdr2-steam", "RDR2 by its Steam folder")
check(id("D:\\SteamLibrary\\steamapps\\common\\Red Dead Redemption 2\\") == "rdr2-steam", "another Steam library, trailing backslash")
check(id(#"C:\Games\Red Dead Redemption 2\RDR2.exe"#) == "rdr2-other" && id(#"C:\Games\Red Dead Redemption 2\PlayRDR2.exe"#) == "rdr2-other"
      && id(#"C:\Games\Red Dead Redemption 2\RDR2Launcher.exe"#) == "rdr2-other",
      "RDR2 outside Steam: the other copy's list")
check(id(rdr2 + #"\RDR2.exe"#) == "rdr2-steam" && id(rdr2 + #"\PlayRDR2.exe"#) == "rdr2-steam", "RDR2's programs inside Steam")
check(id(rdr2 + #"\Redistributables\vc_redist.x64.exe"#) == "none", "a redistributable in a game's Steam folder")
check(id(rdr2 + #"\start.bat"#) == "none" && id(steam + #"\Grand Theft Auto V Enhanced\launch.cmd"#) == "none",
      "a batch file inside a Steam game's folder")
let gta = steam + #"\Grand Theft Auto V Enhanced"#
check(id(gta, 3240220) == "gta5e-steam", "GTA V Enhanced by its App ID")
check(id(gta) == "gta5e-steam", "GTA V Enhanced by its Steam folder")
check(id(gta + #"\PlayGTAV.exe"#, files: [gta + #"\GTA5_Enhanced.exe"#]) == "gta5e-steam", "PlayGTAV.exe inside Steam is the Steam copy")
let renamed = steam + #"\GTAV Enhanced Copy"#
check(id(renamed + #"\PlayGTAV.exe"#, files: [renamed + #"\GTA5_Enhanced.exe"#]) == "gta5e-steam", "in any Steam library folder")
check(id(gta + #"\_CommonRedist\vc_redist.x64.exe"#, files: [gta + #"\GTA5_Enhanced.exe"#]) == "none", "not its redistributables")
let other = #"C:\Games\GTA V Enhanced"#
check(id(other + #"\PlayGTAV.exe"#, files: [other + #"\GTA5_Enhanced.exe"#]) == "gta5e-other", "PlayGTAV.exe elsewhere")
check(id(other + #"\GTA5_Enhanced.exe"#, files: [other + #"\GTA5_Enhanced.exe"#]) == "gta5e-other", "GTA5_Enhanced.exe elsewhere")
check(id(#"C:\GAMES\gta v enhanced\PLAYGTAV.EXE"#, files: [other + #"\gta5_enhanced.exe"#]) == "gta5e-other", "names in any case")
check(id("C:/Games/GTA V Enhanced/PlayGTAV.exe", files: [other + #"\GTA5_Enhanced.exe"#]) == "gta5e-other", "forward slashes")
check(id(#"C:\Games\GTA V\PlayGTAV.exe"#, files: [#"C:\Games\GTA V\GTA5.exe"#]) == "gta5l-other", "the legacy edition outside Steam: its own list")
check(id(#"C:\Program Files\Epic Games\GTAV\PlayGTAV.exe"#, files: [#"C:\Program Files\Epic Games\GTAV\GTA5.exe"#]) == "gta5l-other",
      "the Epic copy's PlayGTAV.exe")
check(id(#"C:\Games\GTA V\GTA5.exe"#) == "gta5l-other", "GTA5.exe outside Steam: the legacy list")
check(id(#"C:\Games\GTA V\PlayGTAV.exe"#) == "none", "PlayGTAV.exe outside Steam with neither game program beside it")
let legacy = steam + #"\Grand Theft Auto V"#
check(id(legacy, 271590) == "gta5l-steam", "GTA V Legacy by its App ID")
check(id(legacy) == "gta5l-steam", "GTA V Legacy by its Steam folder")
check(id(legacy + #"\PlayGTAV.exe"#, files: [legacy + #"\GTA5.exe"#]) == "gta5l-steam", "Legacy's PlayGTAV.exe inside Steam")
check(id(legacy + #"\GTA5.exe"#) == "gta5l-steam", "Legacy's GTA5.exe inside Steam")
check(id(legacy + #"\PlayGTAV.exe"#) == "none", "PlayGTAV.exe inside Steam with neither game program beside it")
check(id(gta + #"\PlayGTAV.exe"#, files: [gta + #"\GTA5_Enhanced.exe"#, gta + #"\GTA5.exe"#]) == "gta5e-steam",
      "GTA5_Enhanced.exe beside PlayGTAV.exe stays Enhanced, even with a GTA5.exe there")
check(id(legacy + #"\_CommonRedist\vc_redist.x64.exe"#, 271590) == "none", "not Legacy's redistributables")
// Round 668 N110 (owner 2026-11-17): a rule that names only programs (no App ID, no Steam folder) reaches a library Steam
// start by one of its programs in the install folder; its Steam flag and beside files count; App IDs and folders come first.
func idIn(_ folder: String, _ app: Int?, programs: [String], files: [String] = []) -> String {
    let have = Set(files.map { $0.lowercased() })
    return R.match(windowsPath: folder, steamAppID: app, fileExists: { have.contains($0.lowercased()) },
                   programsIn: { $0.lowercased() == folder.lowercased() ? programs : [] })?.id ?? "none"
}
let outlast = steam + #"\Outlast 2"#
check(idIn(outlast, 414700, programs: [outlast + #"\Binaries\Win64\Outlast2.exe"#]) == "outlast-2"
      && idIn(outlast, nil, programs: [outlast + #"\OUTLAST2.EXE"#]) == "outlast-2",
      "N110: a programs-only rule by its program in the Steam folder (by App ID, or by the folder under steamapps\\common)")
check(id(outlast, 414700) == "none" && idIn(outlast, 414700, programs: []) == "none",
      "N110: without the folder's programs (no scan, or none found) nothing, as before")
check(idIn(#"C:\Games\Outlast 2"#, nil, programs: [#"C:\Games\Outlast 2\Outlast2.exe"#]) == "none",
      "N110: a folder that is not a Steam start is not scanned")
let fo4 = steam + #"\Fallout 4 Copy"#
check(idIn(fo4, 999_999, programs: [fo4 + #"\Fallout4.exe"#]) == "none",
      "N110: a program marked as the non-Steam copy's (fallout-4-other) is not taken for a Steam start")
let nwjs = steam + #"\Some NW Game"#
check(idIn(nwjs, 999_998, programs: [nwjs + #"\Game.exe"#], files: [nwjs + #"\nw.dll"#]) == "nwjs-game-exe"
      && idIn(nwjs, 999_998, programs: [nwjs + #"\Game.exe"#]) == "none",
      "N110: a program's beside file counts in the program's own folder")
check(idIn(steam + #"\Other"#, 1, programs: [steam + #"\Other\enshrouded.exe"#]) == "none",
      "N110: a rule with App IDs or Steam folders is not reached by its program in another game's folder")
check(idIn(rdr2, 1_174_180, programs: [outlast + #"\Outlast2.exe"#]) == "rdr2-steam",
      "N110: an App ID match comes before the programs")
do {   // N110: drivePrograms reads the install folder in drive_c (four levels, not data or redistributable folders)
    let folder = #"C:\Steam\steamapps\common\Outlast 2"#
    let base = LibraryModel.drive.appendingPathComponent("Steam/steamapps/common/Outlast 2", isDirectory: true)
    for rel in ["Binaries/Win64/Outlast2.exe", "OutlastLauncher.exe", "_CommonRedist/vcredist/vc_redist.x64.exe",
                "Outlast2_Data/Plugins/helper.exe", "A/B/C/three.exe", "A/B/C/D/deep.exe", "readme.txt"] {
        let url = base.appendingPathComponent(rel)
        try! FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: url.path, contents: Data())
    }
    let found = Set(GameRecommendations.drivePrograms(folder).map { $0.lowercased() })
    let want = Set([folder + #"\Binaries\Win64\Outlast2.exe"#, folder + #"\OutlastLauncher.exe"#, folder + #"\A\B\C\three.exe"#].map { $0.lowercased() })
    check(found == want, "N110: drivePrograms finds the programs four levels deep and skips data and redistributable folders: \(found)")
    check(GameRecommendations.drivePrograms(folder + #"\"#).count == 3, "N110: a trailing backslash names the same folder")
    check(GameRecommendations.recommendation(windowsPath: folder, steamAppID: 414_700)?.id == "outlast-2",
          "N110: a library start of the Steam copy gets the programs-only rule")
    check(GameRecommendations.drivePrograms(#"C:\Steam\steamapps\common\Missing"#).isEmpty
          && GameRecommendations.drivePrograms(#"D:\Games\Outlast 2"#).isEmpty, "N110: a missing folder, or one off C:, gives nothing")
}
// The device's RAM: GTA V Legacy's 3 GB RAM swap only under 12 GB; every other list the same everywhere.
R.deviceRAMBytes = 11_695 << 20
let onTwelve = R.all.map { $0.fileText }
check(!R.gta5LegacySteam.fileText.contains("swap-mb") && !R.gta5LegacySteam.fileText.contains("vram-mb"),
      "a 12 GB phone: no RAM swap in GTA V Legacy's list")
R.deviceRAMBytes = 16 << 30
check(R.all.map { $0.fileText } == onTwelve, "a 16 GB iPad: the same lists as a 12 GB phone")
R.deviceRAMBytes = 7_500 << 20
// v6 (round 631): of the round's lines after tbs, the harness's build (602) gets only the TLS line (minBuild 580)
check(R.gta5LegacySteam.fileText.hasSuffix("env.MADEIRA_METAL_HUD_MAIN = 1\nenv.MADEIRA_OPTIN_DLLS = tbs\nenv.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1\nswap-mb = 3072\n"),
      "an 8 GB phone: the 3 GB RAM swap after GTA V Legacy's list (v5: + the launcher's tbs, round 630; v6: round 631)")
check(R.gta5LegacyOther.fileText.hasSuffix("env.MADEIRA_STEAM_IDENTITY = none\nenv.BCD_EPIC_HOST_START = 1\nenv.MADEIRA_OPTIN_DLLS = tbs\nenv.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1\nswap-mb = 3072\n"),
      "an 8 GB phone: the same 3 GB RAM swap after the non-Steam Legacy list (v3: + the Epic host start, v4: + the launcher's tbs, round 630; v5: round 631)")
// round 624: Euro Truck Simulator 2 gets the BC texture clamp on a device under 10 GB (its smallRAMConfig)
check(R.all.first { $0.id == "euro-truck-simulator-2" }?.fileText.hasSuffix("dxmt = d3d11.mipClampBC=1\n") == true,
      "an 8 GB phone: the BC texture clamp after Euro Truck Simulator 2's list")
// round 625 (agent L4 S2-a): METAL GEAR SOLID 4 the same clamp (its smallRAMConfig); Outlast 2's line is for build 625 on, not this build 602
check(R.all.first { $0.id == "metal-gear-solid-4-master-collection" }?.fileText.hasSuffix("env.MADEIRA_X64_IMAGE_NOCOPY = 1\ndxmt = d3d11.mipClampBC=1\n") == true,
      "an 8 GB phone: the BC texture clamp after METAL GEAR SOLID 4's list")
// round 626 (agent T S6): GHPC's swap tier on a small device
check(R.all.first { $0.id == "ghpc" }?.fileText.hasSuffix("env.MADEIRA_EC_HOOK_TRACE = 0\nswap-mb = 3072\nswap-mode = 2\nswap-min-mb = 1\n") == true,   // build 602: no tip line yet
      "an 8 GB phone: GHPC's swap tier after its list")
// round 626 (agent P S7): GTA V Enhanced's broad swap tier on a small device, after its list (the later swap-mb wins)
check(R.gta5EnhancedSteam.fileText.hasSuffix("env.MADEIRA_METAL_HUD_MAIN = 1\nenv.MADEIRA_OPTIN_DLLS = tbs\nenv.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1\nswap-mb = 8192\nswap-mode = 2\n")
      && R.gta5EnhancedSteam.fileText.contains("swap-mb = 3072\n"), "an 8 GB phone: GTA V Enhanced's broad swap tier after its Steam list")
check(R.gta5EnhancedOther.fileText.hasSuffix("env.MADEIRA_METAL_HUD_MAIN = 1\nenv.BCD_EPIC_HOST_START = 1\nenv.MADEIRA_OPTIN_DLLS = tbs\nenv.MADEIRA_TLS_CLEAR_OWN_PROCESS = 1\nswap-mb = 8192\nswap-mode = 2\n"),
      "an 8 GB phone: the same after the non-Steam Enhanced list (v6: + the Epic host start, v7: + the launcher's tbs, round 630)")
check(zip(R.all, onTwelve).allSatisfy { $0.0.id == "gta5l-steam" || $0.0.id == "gta5l-other" || $0.0.id == "euro-truck-simulator-2"
                                        || $0.0.id == "gta5e-steam" || $0.0.id == "gta5e-other"
                                        || $0.0.id == "metal-gear-solid-4-master-collection" || $0.0.id == "ghpc"
                                        || $0.0.id == "kingdom-come-deliverance"   // round 714 (agent M1 S12): the 8 GB swap tier, lines from build 600
                                        || $0.0.id == "kingdom-come-deliverance-epic" || $0.0.id == "sleeping-dogs-definitive-edition"   // round 1006: smallRAMConfig lines from build 600
                                        || $0.0.fileText == $0.1 },
      "every other list is the same on an 8 GB phone")
R.deviceRAMBytes = 11_695 << 20
check(id(other + #"\PlayGTAV.exe"#) == "none", "PlayGTAV.exe without GTA5_Enhanced.exe beside it")
check(id(#"C:\GhostOfTsushima\GhostOfTsushima.exe"#) == "ghost-of-tsushima", "GoT by its program")
check(id(#"E:\Some Other Folder\ghostoftsushima.EXE"#) == "ghost-of-tsushima", "GoT anywhere, in any case")
check(id(steam + #"\Ghost of Tsushima DIRECTOR'S CUT"#, 2215430) == "ghost-of-tsushima", "GoT from Steam")
check(id(steam + #"\Ghost of Tsushima DIRECTOR'S CUT"#) == "ghost-of-tsushima", "GoT by its Steam folder")
check(id(steam + #"\GodOfWar"#) == "god-of-war" && id("D:\\SteamLibrary\\steamapps\\common\\God of War") == "god-of-war",
      "GoW by its Steam folder")
check(id(steam + #"\Horizon Zero Dawn"#) == "horizon-zero-dawn", "Horizon Zero Dawn by its Steam folder")
check(id(steam + #"\Horizon Zero Dawn Remastered"#, 2561580) != "horizon-zero-dawn", "the remaster is not the original: the original's lines never reach it")
check(id(steam + #"\Ghost"#, 1, files: [steam + #"\Ghost\GhostOfTsushima.exe"#]) == "none", "a library Steam game is its App ID or folder name")
check(id(#"C:\God of War\GoW.exe"#) == "god-of-war", "GoW by its program")
check(id(steam + #"\God of War"#, 1593500) == "god-of-war", "GoW from Steam")
check(id(#"C:\Games\God of War Ragnarok\GoWR.exe"#) == "none", "Ragnarok is another game")
check(id(#"C:\Horizon - Zero Down CE\HorizonZeroDawn.exe"#) == "horizon-zero-dawn", "Horizon Zero Dawn by its program (GOG)")
check(id(steam + #"\Horizon Zero Dawn\HorizonZeroDawn.exe"#) == "horizon-zero-dawn", "its program inside Steam")
check(id(steam + #"\Horizon Zero Dawn"#, 1151640) == "horizon-zero-dawn", "Horizon Zero Dawn from Steam")
check(id(#"C:\Games\Horizon Zero Dawn Remastered\HorizonZeroDawnRemastered.exe"#) == "none", "the remaster is another game")
let hfw = steam + #"\Horizon Forbidden West Complete Edition"#
check(id(hfw, 2420110) == "horizon-forbidden-west", "Horizon Forbidden West by its App ID")
check(id(hfw) == "horizon-forbidden-west", "Horizon Forbidden West by its Steam folder")
check(id(hfw + #"\HorizonForbiddenWest.exe"#) == "horizon-forbidden-west", "its program inside Steam")
check(id(#"D:\Games\HFW\horizonforbiddenwest.EXE"#) == "horizon-forbidden-west", "its program anywhere, in any case")
check(id(hfw + #"\crs-handler.exe"#) == "none", "not its crash reporter")
let crysis = steam + #"\Crysis Remastered"#
check(id(crysis, 1715130) == "crysis-remastered", "Crysis Remastered by its App ID")
check(id(crysis) == "crysis-remastered", "Crysis Remastered by its Steam folder")
check(id(crysis + #"\Bin64\CrysisRemastered.exe"#) == "crysis-remastered", "its program inside Steam")
check(id(#"C:\Games\Crysis\Bin64\Crysis.exe"#) == "none", "the original Crysis is another game")
let crysis2 = steam + #"\Crysis 2 Remastered"#, crysis3 = steam + #"\Crysis 3 Remastered"#
check(id(crysis2, 2096600) == "crysis-2-remastered" && id(crysis3, 2096610) == "crysis-3-remastered", "Crysis 2 and 3 Remastered by their App IDs")
check(id(crysis2) == "crysis-2-remastered" && id(crysis3) == "crysis-3-remastered", "by their Steam folders")
check(id(crysis2 + #"\Bin64\Crysis2Remastered.exe"#) == "crysis-2-remastered"
      && id(crysis3 + #"\Bin64\Crysis3Remastered.exe"#) == "crysis-3-remastered", "their programs inside Steam")
check(id(#"C:\Games\Crysis 2\Bin32\Crysis2.exe"#) == "none", "the original Crysis 2 is another game")
let rca = steam + #"\Ratchet & Clank - Rift Apart"#
check(id(rca, 1895880) == "ratchet-clank-rift-apart", "Rift Apart by its App ID")
check(id(rca) == "ratchet-clank-rift-apart", "Rift Apart by its Steam folder")
check(id(rca + #"\RiftApart.exe"#) == "ratchet-clank-rift-apart", "its program inside Steam")
check(id(#"D:\Games\RC\RIFTAPART.exe"#) == "ratchet-clank-rift-apart", "its program anywhere, in any case")
let msfs = steam + #"\MSFS2024"#
check(id(msfs, 2537590) == "msfs-2024", "MSFS 2024 by its App ID")
check(id(msfs) == "msfs-2024", "MSFS 2024 by its Steam folder")
check(id(msfs + #"\FlightSimulator2024.exe"#) == "msfs-2024", "its program inside Steam")
check(id(#"C:\Games\MSFS2024\FlightSimulator.exe"#) == "none", "Flight Simulator 2020's program is another game")
let milesm = steam + #"\Marvel's Spider-Man Miles Morales"#
check(id(milesm, 1817190) == "marvels-spider-man-miles-morales", "Miles Morales by its App ID")
check(id(milesm) == "marvels-spider-man-miles-morales", "Miles Morales by its Steam folder")
check(id(milesm + #"\MilesMorales.exe"#) == "marvels-spider-man-miles-morales", "its program inside Steam")
check(id(steam + #"\Marvel's Spider-Man Remastered"#, 1817070) == "marvels-spider-man-remastered", "Spider-Man Remastered has its own list (build 580), not Miles Morales'")
// Build 580's lists (tur580): each by App ID, by Steam folder and by its program inside Steam; the same program outside Steam is nobody's
// (no copy gets a list), and the original of a remaster keeps its own.
let list580: [(String, Int, String, String?)] = [
    ("BlazblueEntropyEffect", 2273430, "blazblue-entropy-effect", "BlazblueEntropyEffect.exe"),
    ("DARK SOULS III", 374320, "dark-souls-iii", #"Game\DarkSoulsIII.exe"#),
    ("Raidou TMOTSA", 2288350, "raidou-remastered", "Raidou TMOTSA.exe"),
    ("Yakuza Like a Dragon", 1235140, "yakuza-like-a-dragon", #"runtime\media\YakuzaLikeADragon.exe"#),
    ("Batman Arkham City GOTY", 200260, "batman-arkham-city-goty", #"Binaries\Win32\BatmanAC.exe"#),
    ("MGS_PW", 2492660, "metal-gear-solid-peace-walker", nil),
    ("LMSR", 2545360, "lonely-mountains-snow-riders", "LMSR_Windows64_Steam.exe"),
    ("Trails in the Sky 1st Chapter", 3375780, "trails-in-the-sky-1st-chapter", "sora_1st.exe"),
    ("Subnautica2", 1962700, "subnautica-2", #"Subnautica2\Binaries\Win64\Subnautica2-Win64-Shipping.exe"#),
    ("Red Dead Redemption", 2668510, "rdr1-steam", "PlayRDR.exe"),
]
for (folder, app, rule, exe) in list580 {
    check(id(steam + "\\" + folder, app) == rule, "\(rule) by its App ID")
    check(id(steam + "\\" + folder) == rule, "\(rule) by its Steam folder")
    if let exe {
        check(id(steam + "\\" + folder + "\\" + exe) == rule, "\(rule): its program inside Steam")
        // Round 623: Trails in the Sky's v2 also matches a program-folder start (M5G99X); every other list stays Steam-only.
        // Round 624 (owner: where a copy came from does not matter): Dark Souls III and the two Resident Evil lists too.
        // Round 624 (D2 S5): every list of this batch whose lines say nothing about Steam; the Dock-key and twin lists (rdr1-steam ...) stay Steam-only.
        let outside = ["trails-in-the-sky-1st-chapter", "dark-souls-iii", "resident-evil-6", "resident-evil-revelations-2", "blazblue-entropy-effect",
                       "raidou-remastered", "yakuza-like-a-dragon", "batman-arkham-city-goty", "lonely-mountains-snow-riders", "subnautica-2",
                       "resident-evil-requiem", "resident-evil-requiem-demo"].contains(rule) ? rule : "none"
        check(id(#"D:\Games\Copy\"# + (exe.split(separator: "\\").last.map(String.init) ?? exe)) == outside, "\(rule): the same program outside Steam gets \(outside == "none" ? "no list" : "its list")")
    }
}
// Arkham City v2 (2026-10-23, Send Log TPKM8C): its launcher started from the library takes the game's list when BatmanAC.exe is beside it;
// Arkham Asylum's BmLauncher.exe (no BatmanAC.exe beside it) does not.
let acBin = steam + #"\Batman Arkham City GOTY\Binaries\Win32"#
check(id(acBin + #"\BmLauncher.exe"#, files: [acBin + #"\BatmanAC.exe"#]) == "batman-arkham-city-goty", "Arkham City's BmLauncher.exe beside BatmanAC.exe")
check(id(steam + #"\Batman Arkham Asylum GOTY\Binaries\BmLauncher.exe"#) != "batman-arkham-city-goty", "Arkham Asylum's BmLauncher.exe is not Arkham City")
check(id(#"D:\Games\Copy\BmLauncher.exe"#, files: [#"D:\Games\Copy\BatmanAC.exe"#]) == "batman-arkham-city-goty",
      "round 624: the launcher outside Steam takes the game's list too when BatmanAC.exe is beside it")
check(id(#"D:\Games\Copy\BmLauncher.exe"#) == "none", "the launcher anywhere without BatmanAC.exe beside it gets no list")
// Build 591's lists (tur591): the same recognition, for the games that fail today.
let list591: [(String, Int, String, String?)] = [
    ("RESIDENT EVIL requiem BIOHAZARD requiem", 3764200, "resident-evil-requiem", "re9.exe"),
    ("LIS - Remastered", 1265920, "life-is-strange-remastered", #"LIS\Binaries\Win64\LiS-Win64-Shipping.exe"#),
    ("Life is Strange 2", 532210, "life-is-strange-2", #"LIS2\Binaries\Win64\LIS2-Win64-Shipping.exe"#),
    ("ProjectZomboid", 108600, "project-zomboid", "ProjectZomboid64.exe"),
    ("SpiderHeck", 1329500, "spiderheck", "SpiderHeckApp.exe"),
    ("ROUNDS", 1557740, "rounds", "ROUNDS.exe"),
    ("PlateUp", 1599600, "plateup", #"PlateUp\PlateUp.exe"#),
    ("FINAL FANTASY TACTICS - The Ivalice Chronicles", 1004640, "final-fantasy-tactics-ivalice-chronicles", "FFT_enhanced.exe"),
    ("Age2HD", 221380, "age-of-empires-ii-hd", nil),
    ("Fallout New Vegas", 22380, "fallout-new-vegas", "FalloutNVLauncher.exe"),
    ("Digimon Story Cyber Sleuth Complete Edition", 1042550, "digimon-story-cyber-sleuth", #"app_digister\Digimon Story CS.exe"#),
    ("FINAL FANTASY XV PLAYABLE DEMO", 671210, "final-fantasy-xv-demo", "ffxv_s.exe"),
    ("Borderlands 3", 397540, "borderlands-3", #"OakGame\Binaries\Win64\Borderlands3.exe"#),
    ("Zenless Zone Zero", 4162040, "zenless-zone-zero", "HYP.exe"),
    ("JetboardJoust", 1181600, "jetboard-joust", "JetboardJoust.exe"),
]
// 2026-10-23: Darksiders II Deathinitive Edition (64-bit Direct3D 9), build 595.
let list595: [(String, Int, String, String?)] = [
    ("Darksiders II Deathinitive Edition", 388410, "darksiders-ii-deathinitive", "Darksiders2.exe"),
]
for (folder, app, rule, exe) in list595 {
    check(id(steam + "\\" + folder, app) == rule, "\(rule) by its App ID")
    check(id(steam + "\\" + folder) == rule, "\(rule) by its Steam folder")
    if let exe {
        check(id(steam + "\\" + folder + "\\" + exe) == rule, "\(rule): its program inside Steam")
        check(id(#"D:\Games\Copy\"# + exe) == rule, "\(rule): its program's name matches wherever it is installed")
    }
}
// 2026-10-24: Sekiro (code page 932), MudRunner and Indivisible (64-bit Direct3D 9), build 598; and (ajan22) Risk of Rain 2, Stardew Valley and Counter-Strike: Source (by App ID, Steam folder and program name, inside Steam or not).
let list598: [(String, Int, String, String?)] = [
    ("Sekiro", 814380, "sekiro-shadows-die-twice", "sekiro.exe"),
    ("MudRunner", 675010, "mudrunner", "MudRunner.exe"),
    ("Indivisible", 421170, "indivisible", "Indivisible.exe"),
    ("Terraria", 105600, "terraria", "Terraria.exe"),
    ("Risk of Rain 2", 632360, "risk-of-rain-2", "Risk of Rain 2.exe"),
    ("Stardew Valley", 413150, "stardew-valley", "Stardew Valley.exe"),
    ("Counter-Strike Source", 240, "counter-strike-source", "cstrike_win64.exe"),
    ("Lego Batman", 21000, "lego-batman-the-videogame", "LEGOBatman.exe"),
    ("Silent Hunter 3", 15210, "silent-hunter-3", nil),
    ("Just Cause 3", 225540, "just-cause-3", "JustCause3.exe"),
]
for (folder, app, rule, exe) in list598 {
    check(id(steam + "\\" + folder, app) == rule, "\(rule) by its App ID")
    check(id(steam + "\\" + folder) == rule, "\(rule) by its Steam folder")
    if let exe {
        check(id(steam + "\\" + folder + "\\" + exe) == rule, "\(rule): its program inside Steam")
        check(id(#"D:\Games\Copy\"# + exe) == rule, "\(rule): its program's name matches wherever it is installed")
    }
}
// Upstream port 2026-10-25 (ajan45, build 602): The Adventures of Elliot, by its App ID, its Steam folder and its shipping program's name wherever it is installed. The
// launcher stub Elliot.exe is a generic name and takes nothing.
let elliotFolder = "The Adventures of Elliot The Millennium Tales"
check(id(steam + "\\" + elliotFolder, 3483510) == "the-adventures-of-elliot", "the-adventures-of-elliot by its App ID")
check(id(steam + "\\" + elliotFolder) == "the-adventures-of-elliot", "the-adventures-of-elliot by its Steam folder")
check(id(steam + "\\" + elliotFolder + #"\Elliot\Binaries\Win64\Elliot-Win64-Shipping.exe"#) == "the-adventures-of-elliot", "the-adventures-of-elliot: its program inside Steam")
check(id(#"D:\Games\Copy\Elliot-Win64-Shipping.exe"#) == "the-adventures-of-elliot", "the-adventures-of-elliot: its program's name matches wherever it is installed")
check(id(#"D:\Games\Copy\Elliot.exe"#) == "none" && id(steam + #"\The Adventures of Elliot Soundtrack"#, 3483511) == "none",
      "the launcher stub Elliot.exe and a neighbouring App ID take nothing")
check(id(steam + #"\Silent Hunter 3\sh3.exe"#) == "silent-hunter-3", "silent-hunter-3: its program inside Steam")
// 2026-10-24 (ajan26): Silent Hill 3 is also sh3.exe; Silent Hunter 3's list takes the program inside a Steam library only. LEGO Batman 2 is another game.
check(id(#"D:\Games\Silent Hill 3\sh3.exe"#) == "none" && id(steam + #"\Lego Batman 2"#, 213330) == "none" && id(#"D:\Games\Copy\LEGOBatman2.exe"#) == "none"
      && id(steam + #"\Just Cause 2"#, 8190) == "none", "Silent Hill 3 outside Steam, LEGO Batman 2 and Just Cause 2 do not take these lists")
check(id(steam + #"\Risk of Rain"#, 248820) == "none" && id(steam + #"\Stardew Valley Expanded"#) == "none", "the first Risk of Rain and a mod folder do not take these lists")
check(id(steam + #"\Counter-Strike Global Offensive"#, 730) != "counter-strike-source" && id(steam + #"\Half-Life 2"#, 220) == "half-life-2", "Counter-Strike 2 and Half-Life 2 do not take Counter-Strike: Source's list (Half-Life 2 has its own row, round 707)")
check(id(steam + #"\Spintires"#, 263280) == "none" && id(steam + #"\Indivisible Soundtrack"#, 1094140) == "none"
      && id(steam + #"\tModLoader"#, 1281930) == "none" && id(steam + #"\Terraria Dedicated Server"#) == "none",
      "Spintires, Indivisible's soundtrack, tModLoader and the Terraria server folder do not take MudRunner's, Indivisible's or Terraria's list")
check(id(steam + #"\Darksiders Warmastered Edition"#, 462780) == "darksiders-warmastered-edition" && id(steam + #"\Darksiders Genesis"#, 710920) == "none",
      "the other Darksiders games do not take Darksiders II's list (their Direct3D is another story); Warmastered has its own (round 630, G1 S9)")
// 2026-10-24: Need for Speed Most Wanted (speed.exe) and Underground 2 (SPEED2.EXE), build 598's report of a 32-bit program's crash. Non-Steam
// programs: recognised by the program's name, wherever it is installed and in any case; nothing else takes them.
for (program, rule) in [("speed.exe", "nfs-most-wanted"), ("Speed.exe", "nfs-most-wanted"), ("SPEED2.EXE", "nfs-underground-2")] {
    check(id(#"C:\games\Need for Speed Most Wanted\"# + program) == rule, "\(rule): \(program) wherever it is installed")
    check(id(#"D:\Copy\"# + program) == rule, "\(rule): \(program) on another drive")
}
check(id(#"C:\games\NFS\speed3.exe"#) == "none" && id(#"C:\games\NFS\nfsc.exe"#) == "none" && id(#"C:\games\NFS\speedrunner.exe"#) == "none",
      "other programs with a similar name take neither Need for Speed list")
// 2026-10-24 (ajan22): Chuchel and Botanicula (32-bit Adobe AIR programs): by their program's name wherever they are installed, and by their Steam folder.
for (folder, program, rule) in [("Chuchel", "Chuchel.exe", "chuchel"), ("Chuchel", "chuchel.exe", "chuchel"), ("Botanicula", "Botanicula.exe", "botanicula")] {
    check(id(#"C:\Program Files\Epic Games\X\"# + program) == rule, "\(rule): \(program) wherever it is installed")
    check(id(steam + "\\" + folder + "\\" + program) == rule, "\(rule): \(program) inside Steam")
}
check(id(steam + #"\Chuchel"#) == "chuchel" && id(steam + #"\Botanicula"#) == "botanicula", "the Steam folders take their lists")
check(id(#"C:\games\chuchel2.exe"#) == "none" && id(#"C:\games\botanicula_demo.exe"#) == "none", "other programs with a similar name take neither list")
for (folder, app, rule, exe) in list591 {
    check(id(steam + "\\" + folder, app) == rule, "\(rule) by its App ID")
    check(id(steam + "\\" + folder) == rule, "\(rule) by its Steam folder")
    if let exe {
        check(id(steam + "\\" + folder + "\\" + exe) == rule, "\(rule): its program inside Steam")
        // round 624 (owner: where a copy came from does not matter): these lists take their program wherever it is installed
        let anyCopy: Set<String> = ["dark-souls-iii", "resident-evil-6", "resident-evil-revelations-2",
            // round 624: the program matches without a Steam condition (nothing in their lines is about Steam)
            "blazblue-entropy-effect", "raidou-remastered", "yakuza-like-a-dragon", "subnautica-2", "resident-evil-requiem", "resident-evil-requiem-demo",
            "life-is-strange-remastered", "life-is-strange-2", "project-zomboid", "spiderheck", "rounds", "plateup", "final-fantasy-tactics-ivalice-chronicles",
            "digimon-story-cyber-sleuth", "final-fantasy-xv-demo", "borderlands-3", "jetboard-joust", "jackal", "f1-2020",
            "lonely-mountains-snow-riders", "batman-arkham-city-goty"]
        check(id(#"D:\Games\Copy\"# + (exe.split(separator: "\\").last.map(String.init) ?? exe)) == (anyCopy.contains(rule) ? rule : "none"),
              anyCopy.contains(rule) ? "\(rule): the same program outside Steam gets the list too (round 624)" : "\(rule): the same program outside Steam gets no list")
    }
}
// 2026-10-23 (owner): the Spider-Man games by their program's name, wherever they are installed, and by Steam's App ID and folder.
check(id(steam + #"\Marvel's Spider-Man Remastered"#, 1817070) == "marvels-spider-man-remastered" && id(steam + #"\Marvel's Spider-Man Remastered"#) == "marvels-spider-man-remastered"
      && id(steam + #"\Marvel's Spider-Man Remastered\Spider-Man.exe"#) == "marvels-spider-man-remastered" && id(#"D:\Games\SMR\Spider-Man.exe"#) == "marvels-spider-man-remastered",
      "Spider-Man Remastered by its App ID, its folder and its program's name, inside Steam or not")
check(id(steam + #"\Marvel's Spider-Man 2"#, 2651280) == "marvels-spider-man-2" && id(steam + #"\Marvel's Spider-Man 2"#) == "marvels-spider-man-2"
      && id(steam + #"\Marvel's Spider-Man 2\Spider-Man2.exe"#) == "marvels-spider-man-2" && id(#"D:\Games\SM2\Spider-Man2.exe"#) == "marvels-spider-man-2",
      "Spider-Man 2 by its App ID, its folder and its program's name, inside Steam or not")
check(id(steam + #"\Age2HD\Launcher.exe"#) == "none", "Launcher.exe is too generic a name: the Age of Empires II HD rule has no program")
check(id(#"C:\Sword and Fairy 3\PAL3.exe"#) == "sword-and-fairy-3" && id(#"D:\Games\PAL3\PAL3.exe"#) == "sword-and-fairy-3", "Sword and Fairy 3 by its program's name, wherever it is (no App ID: a local game)")
// Round 624 (agent A, seven logs): Fallout 3 has its own list now (New Vegas's lines); New Vegas's list still is not Fallout 3's.
check(id(steam + #"\Fallout 3 goty"#) == "fallout-3" && id(steam + #"\Fallout 3 goty"#, 22370) == "fallout-3" && id(#"D:\Games\Fallout 3\Fallout3.exe"#) == "fallout-3"
      && id(steam + #"\Fallout New Vegas"#, 22380) == "fallout-new-vegas", "Fallout 3 by its App ID, folder and program; Fallout: New Vegas' list is not Fallout 3's")
// 2026-10-24 (ajan28): Fallout 4 has its own list, from Steam's copy only (App ID, folder, the launcher and the game); a copy outside Steam keeps the standard list.
check(id(steam + #"\Fallout 4"#, 377160) == "fallout-4" && id(steam + #"\Fallout 4"#) == "fallout-4" && id(steam + #"\Fallout 4\Fallout4Launcher.exe"#) == "fallout-4"
      && id(steam + #"\Fallout 4\Fallout4.exe"#) == "fallout-4" && id(steam + #"\Fallout New Vegas"#, 22380) != "fallout-4",
      "Fallout 4 by its App ID, its folder and its two programs inside Steam; New Vegas is not Fallout 4")
check(id(#"C:\Fallout 4\Fallout4.exe"#) == "fallout-4-other" && id(#"D:\Games\Fallout 4\Fallout4Launcher.exe"#) == "fallout-4-other",
      "a Fallout 4 copy outside Steam gets its own list: the voice line, not the launcher swap (its launcher is how a player enables mods there)")
check(id(#"D:\Games\Skyrim\SkyrimSE.exe"#) == "skyrim-special-edition-other" && id(#"D:\Games\Skyrim\SkyrimSELauncher.exe"#) == "skyrim-special-edition-other"
      && id(steam + #"\Skyrim Special Edition\SkyrimSE.exe"#) == "skyrim-special-edition", "Skyrim SE: the Steam copy its list, another copy the voice line alone")
check(id(steam + #"\Red Dead Redemption 2"#, 1174180) == "rdr2-steam" && id(steam + #"\Red Dead Redemption 2"#) == "rdr2-steam", "RDR1's list does not take RDR2's folder or App ID")
check(id(steam + #"\MGS_PW\launcher\launcher.exe"#) == "none", "a program called launcher.exe inside Steam is nobody's (the rule has no program name)")
let gta4s = steam + #"\Grand Theft Auto IV"#
check(id(gta4s, 12210) == "gta4-steam", "GTA IV: The Complete Edition by its App ID")
check(id(gta4s) == "gta4-steam", "GTA IV: The Complete Edition by its Steam folder")
check(id(gta4s + #"\GTAIV\PlayGTAIV.exe"#) == "gta4-steam" && id(gta4s + #"\GTAIV\GTAIV.exe"#) == "gta4-steam", "its programs inside Steam")
check(id(#"C:\Grand Theft Auto IV\GTAIV.exe"#) == "none" && id(#"C:\Games\GTAIV\PlayGTAIV.exe"#) == "none",
      "GTA IV outside a Steam library (the owner's local entry) is not matched: it needs no Launcher")
let gtasa = steam + #"\GTA San Andreas - The Definitive Edition"#
check(id(gtasa, 1547000) == "gtasa-de-steam" && id(gtasa) == "gtasa-de-steam", "GTA San Andreas DE by its App ID and its Steam folder")
check(id(gtasa + #"\PlayGTASanAndreas.exe"#) == "gtasa-de-steam" && id(#"C:\Games\SA\PlayGTASanAndreas.exe"#) == "none",
      "its program inside Steam only")
let unrailed2 = steam + #"\Unrailed! 2 Back on Track"#
check(id(unrailed2, 2211170) == "unrailed-2-back-on-track" && id(unrailed2) == "unrailed-2-back-on-track", "Unrailed! 2 by its App ID and its Steam folder")
check(id(unrailed2 + #"\data_UnrailedGodot_windows_x86_64\Bootstrap.exe"#) == "none" && id(#"C:\Games\Foo\Bootstrap.exe"#) == "none",
      "Bootstrap.exe is too generic a name to be matched on its own")
let re2 = steam + #"\RESIDENT EVIL 2  BIOHAZARD RE2"#
check(id(re2, 883710) == "resident-evil-2" && id(re2) == "resident-evil-2", "Resident Evil 2 by its App ID and its Steam folder (two spaces in the folder's name)")
check(id(re2 + #"\re2.exe"#) == "resident-evil-2" && id(#"C:\Games\RE2\re2.exe"#) == "resident-evil-2", "its program, wherever it is")
let re7 = steam + #"\RESIDENT EVIL 7 biohazard"#
check(id(re7, 418370) == "resident-evil-7" && id(re7) == "resident-evil-7" && id(re7 + #"\re7.exe"#) == "resident-evil-7", "Resident Evil 7 by its App ID, its Steam folder and its program")
let exp33 = steam + #"\Expedition 33"#
check(id(exp33, 1903340) == "clair-obscur-expedition-33", "Clair Obscur: Expedition 33 by its App ID")
check(id(exp33) == "clair-obscur-expedition-33", "Clair Obscur: Expedition 33 by its Steam folder")
check(id(exp33 + #"\Expedition33_Steam.exe"#) == "clair-obscur-expedition-33"
      && id(exp33 + #"\Sandfall\Binaries\Win64\SandFall-Win64-Shipping.exe"#) == "clair-obscur-expedition-33", "its programs inside Steam")
check(id(#"C:\Games\Foo\foo.exe"#) == "none" && id(steam + #"\Portal 2"#, 620) == "none", "other games")
check(id("") == "none" && id("C:\\") == "none", "no path")
print("PASS: Steam games by App ID or steamapps\\common folder, GTA V Enhanced and RDR2 inside and outside Steam, GoT, GoW, Horizon Zero Dawn, Horizon Forbidden West, Rift Apart, Crysis Remastered and MSFS 2024 by their programs, others none")

// The lists themselves.
check(Set(R.all.map(\.id)).count == R.all.count, "ids are unique")
for rec in R.all {
    check(rec.fileText.hasSuffix("\n") && !rec.fileText.hasSuffix("\n\n"), "\(rec.id): one trailing newline")
    check(GameProfile.parse(rec.config).count == rec.config.split(separator: "\n").count - 2, "\(rec.id): every line but the comments parses")
}
check(R.gta5EnhancedSteam.switchSummary == "AVX off, NVIDIA on, Wine's C++ runtime off, fast semaphore waits on, FPS limit 30",
      R.gta5EnhancedSteam.switchSummary)
check(R.gta5EnhancedSteam.summary(home: true) == "AVX off, NVIDIA on, Wine's C++ runtime off", R.gta5EnhancedSteam.summary(home: true))
check(R.note(R.ghostOfTsushima, home: true).contains("1280x720") && !R.note(R.ghostOfTsushima, home: true).contains("semaphore"),
      R.note(R.ghostOfTsushima, home: true))
check(R.note(R.rdr2Steam).contains("@RDR2_CONFIG_LINES@ config lines") && R.note(R.rdr2Steam).contains("this screen's shape at 720 lines") && R.note(nil).contains("no recommended setup"), R.note(R.rdr2Steam))
// Every other game: the standard list; a path that names nothing: none.
check(R.recommendation(windowsPath: #"C:\Games\Foo\foo.exe"#, steamAppID: nil)?.id == "standard"
      && R.recommendation(windowsPath: steam + #"\Portal 2"#, steamAppID: 620)?.id == "standard", "every other game: the standard list")
check(R.recommendation(windowsPath: "", steamAppID: nil) == nil && R.recommendation(windowsPath: "C:\\", steamAppID: nil) == nil,
      "a path that names nothing has none")
check(R.note(R.standard).contains("standard settings: 1 config line.") && R.note(R.standard, home: true) == R.note(R.standard)
      && R.question(R.standard).contains("standard settings"), R.note(R.standard))

// First sight, the player's changes, newer lists and Reset to Recommended.
let key = "madeira.recommended.applied"
UserDefaults.standard.removeObject(forKey: key)
func mark(_ path: String) -> String? { (UserDefaults.standard.dictionary(forKey: key) as? [String: String])?[path.lowercased()] }
func file(_ path: String) -> String { GameProfile(windowsPath: path).text }

var red = LibraryEntry(title: "Red Dead Redemption 2", windowsPath: rdr2, steamAppID: 1174180)
red.display = "fill"
LibraryPrefs.setNvidia(true, for: rdr2)
check(R.prepare(&red), "first sight takes the entry's fields")
check(file(rdr2) == R.rdr2Steam.fileText, "first sight writes the list")
check(red.fastSync == true && red.semaphoreFastPath == false && red.display == nil && red.fpsMode == 3, "first sight's entry fields (30 FPS, build 622)")
check(red.resolution == "1568x720", "this screen's shape at 720 lines")
check(!LibraryPrefs.avx(rdr2) && !LibraryPrefs.nvidia(rdr2) && !LibraryPrefs.wineVCRT(rdr2), "first sight's switches")
check(mark(rdr2)?.hasPrefix("rdr2-steam#\(R.rdr2Steam.version)#") == true, "what was written is recorded")
check(!R.prepare(&red) && file(rdr2) == R.rdr2Steam.fileText, "once")
GameProfile(windowsPath: rdr2).text = R.rdr2Steam.fileText + "fence-chain = 1\n"
check(!R.prepare(&red) && file(rdr2).hasSuffix("fence-chain = 1\n"), "a changed config is the player's")
GameProfile(windowsPath: rdr2).text = ""
check(!R.prepare(&red) && file(rdr2).isEmpty, "an emptied config stays empty")
red.fpsMode = 2
LibraryPrefs.setNvidia(true, for: rdr2)
check(R.reset(&red)?.id == "rdr2-steam" && file(rdr2) == R.rdr2Steam.fileText, "Reset writes the list again")
check(!LibraryPrefs.nvidia(rdr2) && red.fpsMode == 3, "Reset writes the list's switches (its 30 FPS too)")
// A list Madeira wrote that nobody changed follows a newer version: the config file only.
let older = "# an older list\nvram-mb = 2048\n"
GameProfile(windowsPath: rdr2).text = older
var marks = (UserDefaults.standard.dictionary(forKey: key) as? [String: String]) ?? [:]
marks[rdr2.lowercased()] = "rdr2-steam#0#" + String(CoverStore.stableHash(older), radix: 16)
UserDefaults.standard.set(marks, forKey: key)
LibraryPrefs.setAVX(true, for: rdr2)
check(!R.prepare(&red) && file(rdr2) == R.rdr2Steam.fileText, "an untouched older list is updated")
check(LibraryPrefs.avx(rdr2) && !R.prepare(&red), "an update leaves the switches, once")
print("PASS: first sight writes the list and its switches once; changed or emptied configs stay; Reset writes it again; untouched lists follow newer versions")

var gtaEntry = LibraryEntry(title: "GTA V Enhanced", windowsPath: gta, steamAppID: 3240220)
GameProfile(windowsPath: gta).text = "vram-mb = 4096\n"
check(!R.prepare(&gtaEntry) && file(gta) == "vram-mb = 4096\n" && mark(gta) == "" && gtaEntry.fpsMode == 1, "a config of its own stays")
GameProfile(windowsPath: gta).text = ""
check(!R.prepare(&gtaEntry) && file(gta).isEmpty, "and is not filled in later")
check(R.reset(&gtaEntry)?.id == "gta5e-steam" && file(gta) == R.gta5EnhancedSteam.fileText, "GTA V Enhanced Reset")
check(gtaEntry.fpsMode == 3 && gtaEntry.semaphoreFastPath == true && LibraryPrefs.nvidia(gta) && !LibraryPrefs.avx(gta), "its switches")
let gowExe = #"C:\Games\God of War\GoW.exe"#
var gow = LibraryEntry(title: "God of War", windowsPath: gowExe)
gow.config = "dxmt = d3d11.mipClampBC=1"
check(!R.prepare(&gow) && file(gowExe).isEmpty && mark(gowExe) == "", "lines in upstream's config field are the game's own")
check(R.reset(&gow)?.id == "god-of-war" && gow.resolution == "1920x1080" && gow.config == nil, "God of War Reset")
check(LibraryPrefs.screen(gowExe) == "1920x1080" && !LibraryPrefs.safeSync(gowExe), "the home screen's forms of the switches too")
var desk = LibraryEntry(title: "Desktop", windowsPath: #"C:\windows\system32\explorer.exe"#)
desk.desktop = true
check(!R.prepare(&desk) && R.recommendation(for: desk) == nil, "the Desktop has none")
let fooExe = #"C:\Games\Foo\foo.exe"#
var foo = LibraryEntry(title: "Foo", windowsPath: fooExe)
GameProfile(windowsPath: fooExe).text = "fence-chain = 6\n"
check(!R.prepare(&foo) && file(fooExe) == "fence-chain = 6\n" && mark(fooExe) == "", "a game without a list keeps a config of its own")
check(R.reset(&foo)?.id == "standard" && file(fooExe) == R.standard!.fileText, "its Reset writes the standard list")
let barExe = #"C:\Games\Bar\bar.exe"#
var bar = LibraryEntry(title: "Bar", windowsPath: barExe)
check(R.prepare(&bar) && file(barExe) == R.standard!.fileText && bar.resolution == "1408x648" && bar.fpsMode == 1
      && !LibraryPrefs.avx(barExe) && mark(barExe)?.hasPrefix("standard#1#") == true,
      "first sight of a game without a list: the standard list, no switches")
// An untouched standard list gives way to the game's own list later, as on first sight: switches too.
let laterExe = #"C:\Later\GoW.exe"#
GameProfile(windowsPath: laterExe).text = R.standard!.fileText
marks = (UserDefaults.standard.dictionary(forKey: key) as? [String: String]) ?? [:]
marks[laterExe.lowercased()] = "standard#1#" + String(CoverStore.stableHash(R.standard!.fileText), radix: 16)
UserDefaults.standard.set(marks, forKey: key)
var later = LibraryEntry(title: "God of War", windowsPath: laterExe)
check(R.prepare(&later) && file(laterExe) == R.godOfWar.fileText && later.resolution == "1920x1080"
      && LibraryPrefs.screen(laterExe) == "1920x1080", "an untouched standard list gives way to the game's list, switches too")
print("PASS: own configs (the file or upstream's field) stay until Reset; Reset writes every switch of the list; no list of its own: the standard list")

// The madeira-bcd home screen: keyed by the program, its own forms of the switches, drive_c looked up.
let drive = URL(fileURLWithPath: ProcessInfo.processInfo.environment["MADEIRA_TEST_DRIVE"]!, isDirectory: true)
let folder = drive.appendingPathComponent("Games/GTA V Enhanced", isDirectory: true)
try! FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
check(FileManager.default.createFile(atPath: folder.appendingPathComponent("gta5_enhanced.EXE").path, contents: Data()), "fixture")
let play = #"C:\Games\GTA V Enhanced\PlayGTAV.exe"#
check(R.recommendation(windowsPath: play, steamAppID: nil)?.id == "gta5e-other", "drive_c is looked up in any case")
check(R.recommendation(windowsPath: #"C:\Games\GTA V\PlayGTAV.exe"#, steamAppID: nil)?.id == "standard", "a missing game file: the standard list")
R.prepare(windowsPath: play, title: "GTA V Enhanced")
check(file(play) == R.gta5EnhancedOther.fileText && LibraryPrefs.nvidia(play) && !LibraryPrefs.safeSync(play)
      && LibraryPrefs.screen(play) == "1280x720", "the home screen's first sight")
LibraryPrefs.setScreen("", for: play)
check(R.reset(windowsPath: play, title: "GTA V Enhanced")?.id == "gta5e-other" && LibraryPrefs.screen(play) == "1280x720", "the home screen's Reset")
var playEntry = LibraryEntry(title: "GTA V Enhanced", windowsPath: play)
check(!R.prepare(&playEntry), "the library's entry for the same program sees it was written")
check(R.prepare(&playEntry, new: true) && playEntry.resolution == "1280x720" && playEntry.fastSync == true,
      "an entry new to the library takes the fields of a list written before")
var page = LibraryEntry(title: "Red Dead Redemption 2", windowsPath: rdr2, steamAppID: 1174180)
page.display = "fill"
check(R.prepare(&page, new: true) && page.display == nil && page.fastSync == true && file(rdr2) == R.rdr2Steam.fileText,
      "a Steam game's first page made before the library stored its entry")
let gotSteam = steam + #"\Ghost of Tsushima DIRECTOR'S CUT"#
let olderGoT = "# an older list\nswap-mb = 2048\n"
GameProfile(windowsPath: gotSteam).text = olderGoT
marks = (UserDefaults.standard.dictionary(forKey: key) as? [String: String]) ?? [:]
marks[gotSteam.lowercased()] = "ghost-of-tsushima#0#" + String(CoverStore.stableHash(olderGoT), radix: 16)
UserDefaults.standard.set(marks, forKey: key)
var gotEntry = LibraryEntry(title: "Ghost of Tsushima", windowsPath: gotSteam, steamAppID: 2215430)
check(R.prepare(&gotEntry, new: true) && file(gotSteam) == R.ghostOfTsushima.fileText && gotEntry.resolution == "1280x720",
      "a new entry whose untouched older list is updated takes the list's fields too")
let ownExe = #"C:\Games\Ghost Own\GhostOfTsushima.exe"#
GameProfile(windowsPath: ownExe).text = "dxil-tess = 1\n"
var own = LibraryEntry(title: "Ghost of Tsushima", windowsPath: ownExe)
check(!R.prepare(&own, new: true) && mark(ownExe) == "" && own.resolution == "1408x648" && !LibraryPrefs.avx(ownExe),
      "a config of its own stays its own for a new entry too")
let got = #"C:\GoT\GhostOfTsushima.exe"#
R.prepare(windowsPath: got, title: "Ghost of Tsushima")
check(LibraryPrefs.avx(got) && LibraryPrefs.nvidia(got) && LibraryPrefs.screen(got) == "1280x720", "GoT on the home screen")
// Lines in the library entry's upstream config field for the same program are the game's own.
let otherGoW = #"C:\Other\GoW.exe"#
LibraryModel.shared.entries = [LibraryEntry(title: "God of War", windowsPath: otherGoW, config: "dxmt = d3d11.mipClampBC=1")]
R.prepare(windowsPath: otherGoW, title: "God of War")
check(file(otherGoW).isEmpty && mark(otherGoW) == "" && LibraryPrefs.screen(otherGoW).isEmpty, "the library's own lines count on the home screen")
let lib2 = #"D:\Library2\steamapps\common\Red Dead Redemption 2"#
GameProfile(windowsPath: lib2).text = "vram-mb = 2304\n"
LibraryModel.shared.entries = [LibraryEntry(title: "Red Dead Redemption 2", windowsPath: lib2, steamAppID: 1174180)]
R.prepare(windowsPath: lib2 + #"\RDR2.exe"#, title: "Red Dead Redemption 2")
check(file(lib2 + #"\RDR2.exe"#).isEmpty && mark(lib2 + #"\RDR2.exe"#) == "",
      "the library Steam game's own config counts for its program on the home screen")
let gowHome = #"C:\Home\GoW.exe"#
LibraryModel.shared.entries = [LibraryEntry(title: "God of War", windowsPath: gowHome, config: "dxmt = d3d11.mipClampBC=1")]
check(R.reset(windowsPath: gowHome, title: "God of War")?.id == "god-of-war" && file(gowHome) == R.godOfWar.fileText
      && LibraryModel.shared.entries[0].resolution == "1920x1080" && LibraryModel.shared.entries[0].config == nil,
      "a home screen Reset reaches the library entry for the same program")
check(LogStore.shared.lines.contains { $0.hasPrefix("[recommended] Red Dead Redemption 2: rdr2-steam v\(R.rdr2Steam.version) written (first sight)") }, "log line")
UserDefaults.standard.removeObject(forKey: key)
print("PASS: the home screen shares the files and records; Safe thread sync and Screen size take the list's values")

// A newer list, as a download brings it (GameRecommendationsSource.swift puts it in use): the same rules
// apply. An untouched config follows it at its next prepare (the file only), a config the player changed
// is never written, a game seen for the first time and Reset to Recommended take it whole.
LibraryModel.shared.entries = []
let libA = #"E:\Lib1\steamapps\common\Red Dead Redemption 2"#, libB = #"E:\Lib2\steamapps\common\Red Dead Redemption 2"#
var untouched = LibraryEntry(title: "Red Dead Redemption 2", windowsPath: libA, steamAppID: 1174180)
var changed = LibraryEntry(title: "Red Dead Redemption 2", windowsPath: libB, steamAppID: 1174180)
check(R.prepare(&untouched) && R.prepare(&changed) && file(libA) == R.rdr2Steam.fileText && file(libB) == R.rdr2Steam.fileText,
      "first sight with the built-in list")
GameProfile(windowsPath: libB).text = R.rdr2Steam.fileText + "fence-chain = 1\n"
let builtInRDR2 = R.rdr2Steam
var newer = try! RecommendationsFile.parse(try! Data(contentsOf: RecommendationsStore.builtInURL!))
let at = newer.rules.firstIndex { $0.id == "rdr2-steam" }!
newer.version += 1
newer.rules[at].version += 1
newer.rules[at].config.append(RecommendationLine(text: "env.MADEIRA_DEVICE_STATS_EXTRA = 1"))
newer.rules[at].config.append(RecommendationLine(text: "env.MADEIRA_LATER_BUILD = 1", minBuild: 604))
newer.rules[at].switches.avx = true
R.install(newer.list(build: RecommendationsStore.build, origin: .downloaded))
check(R.rdr2Steam.version == builtInRDR2.version + 1 && R.rdr2Steam.fileText == builtInRDR2.fileText + "env.MADEIRA_DEVICE_STATS_EXTRA = 1\n",
      "the newer list in use, without the line for a later build")
LibraryPrefs.setAVX(false, for: libA)
check(!R.prepare(&untouched) && file(libA) == R.rdr2Steam.fileText && !LibraryPrefs.avx(libA),
      "an untouched config follows the newer list, its switches stay")
check(file(libB).hasSuffix("fence-chain = 1\n") && !file(libB).contains("EXTRA") && !R.prepare(&changed) && !file(libB).contains("EXTRA"),
      "a config the player changed is never written")
check(R.reset(&changed)?.version == builtInRDR2.version + 1 && file(libB) == R.rdr2Steam.fileText && LibraryPrefs.avx(libB),
      "Reset to Recommended writes the newer list and its switches")
let libC = #"E:\Lib3\steamapps\common\Red Dead Redemption 2"#
var fresh = LibraryEntry(title: "Red Dead Redemption 2", windowsPath: libC, steamAppID: 1174180)
check(R.prepare(&fresh) && file(libC) == R.rdr2Steam.fileText && LibraryPrefs.avx(libC), "a game seen for the first time takes it whole")
check(LogStore.shared.lines.contains("[recommended] Red Dead Redemption 2: rdr2-steam v\(builtInRDR2.version + 1) written (updated)"),
      "the update's log line")
check(R.followsList(windowsPath: libA) == true && R.followsList(windowsPath: libC) == true, "untouched games follow their list")
GameProfile(windowsPath: libA).text = R.rdr2Steam.fileText + "fence-chain = 1\n"
let ownLib = #"E:\Own\steamapps\common\Red Dead Redemption 2"#
GameProfile(windowsPath: ownLib).text = "vram-mb = 2304\n"
var ownEntry = LibraryEntry(title: "Red Dead Redemption 2", windowsPath: ownLib, steamAppID: 1174180)
check(!R.prepare(&ownEntry) && mark(ownLib) == "", "a config of its own is kept")
check(R.followsList(windowsPath: libA) == false && R.followsList(windowsPath: #"E:\Never\Seen.exe"#) == nil
      && R.followsList(windowsPath: ownLib) == false, "a changed config or one of its own does not; a game never seen: nil")
R.reload()
check(R.active.origin == .builtIn && R.rdr2Steam == builtInRDR2, "the next start reads the built-in list again (nothing was kept)")
UserDefaults.standard.removeObject(forKey: key)
print("PASS: a newer list reaches untouched configs (file only), never a changed one; first sight and Reset take it whole")
'''

# Round 2026-10-24 (ajan20, build 598): three lists from the logs of 2026-10-23/24, each new line carrying minBuild 598.
#  - Resident Evil Requiem Demo (Steam 4459100) and the full game: d3d12-pso-cached-blob = 1 (ID3D12PipelineState::GetCachedBlob answers a blob; the demo
#    ended right after it, tests/host/check-d3d12-pso-cached-blob.py); the demo also keeps auto-tune's NOCOPY line, like the full game.
#  - Resident Evil 6 (Steam 221040) and Revelations 2 (Steam 287290): env.MADEIRA_D3D9 = emulated, the standard frontend, over a global "Native
#    ARM64" choice, which makes both call address 0 a few seconds after the first frame (rule d3d9-native-null-call).
_d3d12blob = {'line': 'd3d12-pso-cached-blob = 1', 'minBuild': 598}
assert _d3d12blob in _cfg('resident-evil-requiem') and _d3d12blob in _cfg('resident-evil-requiem-demo')
assert presets['resident-evil-requiem-demo']['lines'][2:] == [_std, _nocopy, 'd3d12-pso-cached-blob = 1', 'env.MADEIRA_GUEST_LOG = all',   # v3: round 630 G2 S15
                                                         'env.MADEIRA_GUEST_LOG_LIMIT = 1500', 'env.MADEIRA_FILE_TRACE = 1',
                                                         'env.MADEIRA_FILE_TRACE_LIMIT = 30000'] and presets['resident-evil-requiem-demo']['version'] == 3 \
    and presets['resident-evil-requiem-demo']['switches'] == '', presets['resident-evil-requiem-demo']
assert {'line': _nocopy, 'minBuild': 576} in _cfg('resident-evil-requiem-demo')
assert sorted(r['id'] for r in recs['rules'] if 'd3d12-pso-cached-blob' in json.dumps(r['config'])) == ['resident-evil-requiem', 'resident-evil-requiem-demo',
                                                                                                 'the-last-of-us-part-1'], \
    'only the two Resident Evil Requiem lists and The Last of Us Part I (v8, build 643: proven by hand) carry the cached-blob line'
_d3d9emu = {'line': 'env.MADEIRA_D3D9 = emulated', 'minBuild': 598}
for _id in ('resident-evil-6', 'resident-evil-revelations-2'):
    # v2 (round 624, agent D2: 93WQEN, a copy from outside Steam at 60 FPS): the same lines, the program match without the Steam condition.
    assert presets[_id]['lines'][2:] == [_std, 'env.MADEIRA_D3D9 = emulated'] and presets[_id]['version'] == 2 and presets[_id]['switches'] == '', presets[_id]
    assert _d3d9emu in _cfg(_id), _id
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_D3D9 =' in json.dumps(r['config'])) == ['resident-evil-6', 'resident-evil-revelations-2'], \
    'only the two Resident Evil lists set the Direct3D 9 frontend'
assert '"MADEIRA_D3D9"' in (app / 'GameRecommendationsList.swift').read_text() and 'guard value == "emulated"' in (app / 'GameRecommendationsList.swift').read_text()

#  - Fallout: New Vegas (Steam 22380): the registry line from build 591 (the launcher passes since 591/592) plus a diagnostic from build 598: 4 logs on 4 devices
#    (builds 592) end 25-62 s into the game with a write through a NULL object in FalloutNV.exe+0x757AA9 on the loading thread; the last 64 Direct3D 9 calls
#    with their results (MADEIRA_D3D9_LAST, build 597) name the call that failed. Not a fix; only this list carries it besides Darksiders II.
#    v3 (build 623): the older NVIDIA card (GeForce 7900 GS on nv4_disp.dll, d3d9.customDriver), upstream Madeira's cure for the same crash address.
#    v4 (round 626, agent A1 S7): the one-time DirectX setup is marked provided from build 626 (it fails at the first start).
assert presets['fallout-new-vegas']['lines'][2:] == [_std, 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1', 'env.MADEIRA_D3D9_LAST = 1', 'gpu-card = nvidia-7900gs',
                                                     'env.MADEIRA_DOCK_INSTALL_SKIP = directx'] \
    and presets['fallout-new-vegas']['version'] == 4 and presets['fallout-new-vegas']['switches'] == '', presets['fallout-new-vegas']
assert {'line': 'gpu-card = nvidia-7900gs', 'minBuild': 623} in _cfg('fallout-new-vegas')
# Round 624 (agent A, seven logs): Fallout 3, the same Gamebryo render path, carries New Vegas's card too.
# Round 632 (D1.7): Call of Duty: Black Ops, whose render path comes from the adapter's name and driver file too, carries it from build 632.
assert sorted(r['id'] for r in recs['rules'] if 'nvidia-7900gs' in json.dumps(r['config'])) == ['call-of-duty-black-ops', 'fallout-3', 'fallout-new-vegas'], 'only New Vegas, Fallout 3 and Black Ops carry the older NVIDIA card'
assert {'line': 'env.MADEIRA_DOCK_SCRIPT_REGISTRY = 1', 'minBuild': 591} in _cfg('fallout-new-vegas')
assert {'line': 'env.MADEIRA_D3D9_LAST = 1', 'minBuild': 598} in _cfg('fallout-new-vegas')
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_D3D9_LAST' in json.dumps(r['config'])) == ['darksiders-ii-deathinitive', 'fallout-3', 'fallout-new-vegas', 'goldsrc-hl-exe']

#  - BioShock Infinite: Complete Edition from the Epic Games Store (program ShippingPC-XGame.exe with EOSSDK-Win32-Shipping.dll beside it; the Steam copy has
#    no such file): eight logs of one tester end 1.5-3 s after the start with ExitProcess(1) and no reason. Four diagnostic lines from build 598 (the game's own
#    text logs mirrored whole, the files it opens) name the reason in the next log. Not a fix; only this list carries MADEIRA_GUEST_LOG.
assert presets['bioshock-infinite-epic']['lines'][2:] == [_std, 'env.BCD_EPIC_HOST_START = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 1500',
                                                          'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 30000'] \
    and presets['bioshock-infinite-epic']['version'] == 1 and presets['bioshock-infinite-epic']['switches'] == '', presets['bioshock-infinite-epic']
for _l in ('env.BCD_EPIC_HOST_START = 1', 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 1500', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 30000'):
    assert {'line': _l, 'minBuild': 598} in _cfg('bioshock-infinite-epic'), _l
assert sorted(r['id'] for r in recs['rules'] if 'BCD_EPIC_HOST_START' in json.dumps(r['config'])) == ['bioshock-infinite-epic', 'bioshock-remastered-epic', 'farming-simulator-22-epic', 'gta5e-other', 'gta5l-other', 'rdr2-other'], \
    'only the BioShock Infinite, BioShock Remastered (round 626, VV1JGH), Farming Simulator 22 (Epic) and GTA V and RDR2 outside Steam (round 630 agent R S11; round 631 agent R3 S6) lists hold the host start (FS22: round 620, 5C4SAB)'
# Round 626 (agent G1 S6): BioShock Remastered from Epic is a 32-bit game under the 64-bit BCD Host: the shared GDI table from the first start;
# lists may set MADEIRA_GDI_SHARED_SECTION from build 626 only (0 or 1).
assert {'line': 'env.MADEIRA_GDI_SHARED_SECTION = 1', 'minBuild': 626} in _cfg('bioshock-remastered-epic')
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_GDI_SHARED_SECTION' in json.dumps(r['config'])) == ['bioshock-remastered-epic']
assert '"MADEIRA_GDI_SHARED_SECTION",   // read since build 580; lists from 626' in (app / 'GameRecommendationsList.swift').read_text() \
    and 'MADEIRA_GDI_SHARED_SECTION is 0 or 1' in (app / 'GameRecommendationsList.swift').read_text()
# Round 626 (agent V; Silksong DF0537, Hollow Knight H3SBFV, Power Drill Massacre 641PEM): the Unity cutscene lines, all from build 626
# (MADEIRA_WG_VPROC and the msvproc opt-in are 626's); only these three lists name the converter.
for _id in ('hollow-knight-silksong', 'hollow-knight'):
    for _l in ('env.MADEIRA_WG_64BIT = 1', 'env.MADEIRA_OPTIN_DLLS = msvproc', 'env.MADEIRA_WG_VPROC = 1'):
        assert {'line': _l, 'minBuild': 626} in _cfg(_id), (_id, _l)
assert {'line': 'env.MADEIRA_WG_VPROC = 1', 'minBuild': 626} in _cfg('power-drill-massacre')
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_WG_VPROC' in json.dumps(r['config'])) == ['cult-of-the-lamb', 'hollow-knight', 'hollow-knight-silksong', 'power-drill-massacre']   # Cult of the Lamb: round 668 (K1 S1)
assert '"MADEIRA_WG_VPROC",   // build 626' in (app / 'GameRecommendationsList.swift').read_text() and '$0 == "msvproc"' in (app / 'GameRecommendationsList.swift').read_text()
# Round 624: the diagnostic lists of Blasphemous, the NW.js games and osu! mirror the game's own log too (each to name its stop).
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_GUEST_LOG' in json.dumps(r['config'])) == ['aliens-colonial-marines', 'arcade-paradise', 'bioshock-infinite-epic', 'blasphemous', 'call-of-duty-modern-warfare-2-2009', 'caravan-sandwitch', 'crosscode', 'danganronpa-trigger-happy-havoc', 'darksiders-warmastered-edition', 'dead-island-definitive', 'doki-doki-literature-club', 'friends-vs-friends', 'goldsrc-hl-exe', 'gta4-steam', 'haak', 'nwjs-game-exe', 'osu', 'project-zomboid', 'resident-evil-requiem-demo', 'rotfront', 'stalker-xray-engine', 'toem', 'vampire-bloodlines'], \
    'only the BioShock Infinite (Epic), Danganronpa, (round 624) Blasphemous, NW.js, osu!, Friends vs Friends, (round 626) GTA IV, Caravan SandWitch and HAAK and (round 630) Project Zomboid, MW2, Darksiders WE, the RE Requiem demo, Rotfront, Aliens: Colonial Marines, S.T.A.L.K.E.R., Vampire: Bloodlines, Half-Life engine, Arcade Paradise and TOEM lists mirror the whole log'
assert sorted(r['id'] for r in recs['rules'] if 'MADEIRA_FILE_TRACE =' in json.dumps(r['config'])) == ['aliens-colonial-marines', 'bendy-and-the-ink-machine', 'bioshock', 'bioshock-infinite-epic', 'blasphemous', 'call-of-duty-modern-warfare-2-2009', 'caravan-sandwitch', 'danganronpa-trigger-happy-havoc', 'darksiders-ii-deathinitive', 'darksiders-warmastered-edition', 'doki-doki-literature-club', 'haak', 'hitman-blood-money', 'nfs-most-wanted', 'nfs-underground-2', 'overlord-ii', 'resident-evil-requiem-demo', 'terraria']   # + round 624's diagnostic lists; round 626: Caravan SandWitch, HAAK; round 630: MW2, Darksiders WE, RE Requiem demo
assert '"MADEIRA_GUEST_LOG"' in (app / 'GameRecommendationsList.swift').read_text() and 'guard value == "all"' in (app / 'GameRecommendationsList.swift').read_text()

#  - Danganronpa: Trigger Happy Havoc (DR1_us.exe): two logs end 1 s after the start, the program having asked for a window of 16711308 x 16711308 pixels, Direct3D 9
#    taking 32767 x 32767 for its back buffer and Metal refusing it. Four diagnostic lines from build 598 (the game's own text logs mirrored whole, the files it opens)
#    name what it reads. Not a fix.
assert presets['danganronpa-trigger-happy-havoc']['lines'][2:] == [_std, 'env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800',
                                                                   'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 30000'] \
    and presets['danganronpa-trigger-happy-havoc']['version'] == 1 and presets['danganronpa-trigger-happy-havoc']['switches'] == '', presets['danganronpa-trigger-happy-havoc']
for _l in ('env.MADEIRA_GUEST_LOG = all', 'env.MADEIRA_GUEST_LOG_LIMIT = 800', 'env.MADEIRA_FILE_TRACE = 1', 'env.MADEIRA_FILE_TRACE_LIMIT = 30000'):
    assert {'line': _l, 'minBuild': 598} in _cfg('danganronpa-trigger-happy-havoc'), _l

with tempfile.TemporaryDirectory(prefix='madeira-recommended-') as directory:
    temporary = Path(directory)
    compiler = shutil.which('swiftc')
    if compiler:
        (temporary / 'Stubs.swift').write_text(stubs)
        # the RDR2 list's config lines (its two comment lines are not config)
        rdr2_config_lines = sum(1 for line in presets['rdr2-steam']['lines']
                                if line.strip() and not line.strip().startswith('#'))
        rdr2_config_lines += sum(1 for _l, _b in R631['rdr2-steam'] if _b <= 602)   # round 631's lines the harness's build 602 gets
        (temporary / 'main.swift').write_text(main.replace('@RDR2_CONFIG_LINES@', str(rdr2_config_lines))
                                              .replace('@RULE_COUNT@', str(sum(1 for r in recs['rules'] if r.get('minBuild', 0) <= 602) + len(NIGHT_NEW) + len(NEW668) + len(NEW669) + len(NEW677) + len(NEW707) + len(NEW1002) + len(NEW1006) + 1)))   # + 1: nunholy (round 677 G3 S1), taken out above with the MIP_CLAMP_AUTO = 2 rows   # the rules build 602 knows (round 632: three rules start with build 632; round 668: the new rows pinned above, which have no row minBuild)
        (temporary / 'drive').mkdir()
        (temporary / 'configs').mkdir()
        (temporary / 'recs').mkdir()
        binary = temporary / 'recommended'
        subprocess.run([compiler] + [str(app / name) for name in ('GameRecommendations.swift', 'GameRecommendationsList.swift',
                                                                  'GameRecommendationsSource.swift', 'GameRecommendationsApply.swift',
                                                                  'ConfigCatalog.generated.swift')]
                       + [str(temporary / 'Stubs.swift'), str(temporary / 'main.swift'), '-o', str(binary)], check=True)
        env = dict(os.environ, MADEIRA_TEST_DRIVE=str(temporary / 'drive'), MADEIRA_TEST_CONFIGS=str(temporary / 'configs'),
                   BCD_TEST_RECOMMENDATIONS=str(recs_path), BCD_TEST_RECS_DIR=str(temporary / 'recs'))
        subprocess.run([str(binary)], check=True, env=env)
    elif args.require_swift:
        raise SystemExit('Swift compiler required for the recommended-settings fixture')
    else:
        print('SKIP: Swift compiler unavailable locally; macOS CI must run this check with --require-swift')
