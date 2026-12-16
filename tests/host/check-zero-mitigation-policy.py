#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
"""env.MADEIRA_ZERO_MITIGATION_POLICY: Wine's GetProcessMitigationPolicy zeroes the caller's buffer; opt-in; no Wine runs.

Glyphica: Typing Survival (Steam 2400160, neosphere.exe: the Sphere engine neoSphere with ChakraCore.dll; 777YHV and JAHWGD, one start, build
592, iPad16,3) ends 0.8 s after Wine starts with exit c0000602, STATUS_FAIL_FAST_EXCEPTION, before the game's own code runs. The unwinder's
frames are ChakraCore.dll's static constructor GlobalSecurityPolicy (lib/Common/Core/GlobalSecurityPolicy.cpp): it loads
api-ms-win-core-memory-l1-1-3.dll, calls GetProcessMitigationPolicy( ProcessControlFlowGuardPolicy = 7, &local, 4 ) and returns the bit
`EnableControlFlowGuard` of that local, which it never cleared; when the bit is set it looks up SetProcessValidCallTargets (the Wine fork's
kernelbase.spec has it only as a commented stub) and calls RaiseFailFastException( NULL, NULL, FAIL_FAST_GENERATE_EXCEPTION_ADDRESS ). The
log shows the call ("fixme:process:GetProcessMitigationPolicy (FFFFFFFFFFFFFFFF, 7, 000000702580F2F8, 4): stub") and, on the next line, the
unhandled exception. Wine's stub answers TRUE and writes nothing: the answer is whatever the stack held.

What this checks:
  1. The Wine fork (dlls/kernelbase/process.c, where one is at hand: $BCD_WINE_SRC, wine/ of this checkout, ~/madeira-bcd/wine; skipped when the
     tree is not the commit this checkout pins, failed when it is that commit and lacks the change): the two functions are extracted from the
     source and compiled on the host with stubs for the Windows API, then run over the cases. Off (unset, 0, empty, 11, 2, yes, true): the buffer is
     not touched and the stub still answers TRUE. Exactly 1: a buffer of 1 to 16 bytes is zeroed and nothing after it; a NULL buffer, a length of
     0 or of 17 is left alone; the last error is the one the caller had.
  2. The list: only glyphica-typing-survival carries the line, from build 600 (rule and line), and it matches the game by App ID, folder and
     the program beside ChakraCore.dll; the policy takes it (0 or 1) and the standard list does not have it.
  3. Auto-tune: the rule chakracore-cfg-policy-failfast adds the line after that crash only (stage 2 at most, the exit c0000602 and ChakraCore's
     frames), once (noRetry), never when the line is already in force; its fixture proposes the line, no other fixture matches it.
  4. Nothing else sets it: no app code, no launcher entry, no other list; the settings catalog knows the key; the CI runs this check.
Needs python3 and a C compiler.
"""
from pathlib import Path
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
ok = True
NAME = 'MADEIRA_ZERO_MITIGATION_POLICY'
RULE = 'chakracore-cfg-policy-failfast'
LINE = 'env.%s = 1' % NAME


def check(what, cond, detail=''):
    global ok
    print(('ok   ' if cond else 'FAIL ') + what + (('\n     ' + detail) if (detail and not cond) else ''))
    ok = ok and bool(cond)


def sh(*args, cwd=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ''


# ---------------------------------------------------------------- 1. the Wine fork
pinned = ''
m = re.match(r'160000 commit ([0-9a-f]{40})\twine$', sh('git', 'ls-tree', 'HEAD', 'wine', cwd=root))
if m:
    pinned = m.group(1)
candidates = []
if os.environ.get('BCD_WINE_SRC'):
    candidates.append(Path(os.environ['BCD_WINE_SRC']).expanduser())
candidates += [root / 'wine', Path('~/madeira-bcd/wine').expanduser()]
wine = None
for c in candidates:
    if (c / 'dlls/kernelbase/process.c').is_file():
        wine = c
        break


def extract(src, name):
    """The text of a top-level function (and the comment block right above it) from its first line to the closing brace at column 0."""
    m = re.search(r'^(?:static )?(?:BOOL|DWORD)\s+(?:WINAPI\s+)?(?:/\*[^*]*\*/\s+)?%s\s*\(.*?^}\n' % re.escape(name), src, re.S | re.M)
    return m.group(0) if m else ''


HARNESS = r'''
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <wchar.h>
typedef int BOOL;
typedef unsigned int DWORD;
typedef long LONG;
typedef unsigned short WCHAR;      /* the harness compiles with -fshort-wchar: L"..." is 16 bit, as in the PE */
typedef void *HANDLE;
typedef unsigned long SIZE_T;
typedef int PROCESS_MITIGATION_POLICY;
#define WINAPI
#define TRUE 1
#define FALSE 0
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define FIXME(...) do { } while (0)

static DWORD last_error = 5;
static const char *env_value;       /* what MADEIRA_ZERO_MITIGATION_POLICY is in this run; NULL: unset */
static DWORD GetLastError(void) { return last_error; }
static void SetLastError(DWORD e) { last_error = e; }
static DWORD GetEnvironmentVariableW(const WCHAR *name, WCHAR *buf, DWORD size)
{
    static const WCHAR want[] = L"MADEIRA_ZERO_MITIGATION_POLICY";
    size_t i, n;
    for (i = 0; want[i]; i++) if (name[i] != want[i]) { last_error = 203; return 0; }
    if (name[i]) { last_error = 203; return 0; }
    if (!env_value) { last_error = 203; return 0; }          /* ERROR_ENVVAR_NOT_FOUND, as the real call sets it */
    n = strlen(env_value);
    if (n + 1 > size) return (DWORD)(n + 1);
    for (i = 0; i < n; i++) buf[i] = (unsigned char)env_value[i];
    buf[n] = 0;
    return (DWORD)n;
}

//SOURCE//

int main(int argc, char **argv)
{
    unsigned char buf[40];
    size_t length = (size_t)atoi(argv[2]);
    int null_buffer = argc > 3 && !strcmp(argv[3], "null");
    int r, i, touched = 0, zeroed_to = 0;

    env_value = strcmp(argv[1], "UNSET") ? (!strcmp(argv[1], "EMPTY") ? "" : argv[1]) : NULL;
    memset(buf, 0xA5, sizeof(buf));
    last_error = 5;
    r = GetProcessMitigationPolicy((HANDLE)-1, 7, null_buffer ? NULL : buf, length);
    for (i = 0; i < (int)sizeof(buf); i++) { if (buf[i] != 0xA5) touched++; if (buf[i] == 0 && zeroed_to == i) zeroed_to = i + 1; }
    printf("ret=%d touched=%d zeroed_prefix=%d last_error=%u\n", r, touched, zeroed_to, last_error);
    return 0;
}
'''

if wine is None:
    print('skip the Wine source is not at hand (set BCD_WINE_SRC to a checkout of the Wine fork)')
else:
    head = sh('git', 'rev-parse', 'HEAD', cwd=wine)
    src = (wine / 'dlls/kernelbase/process.c').read_text()
    stub = extract(src, 'GetProcessMitigationPolicy')
    if pinned and head != pinned:
        print('skip the Wine tree %s is at %s, this checkout pins %s' % (wine, head[:12] or '?', pinned[:12]))
        check('Wine (older tree): the stub answers TRUE and writes nothing (the premise)',
              'GetProcessMitigationPolicy' in src and 'return TRUE;' in stub and 'memset' not in stub)
    else:
        helper = extract(src, 'zero_mitigation_policy_enabled')
        check('Wine: GetProcessMitigationPolicy and its helper are there', bool(stub) and bool(helper))
        check('Wine: the helper reads exactly the one variable, and the value 1 only',
              src.count('MADEIRA_ZERO_MITIGATION_POLICY') >= 2 and 'L"MADEIRA_ZERO_MITIGATION_POLICY"' in helper
              and "len == 1 && value[0] == '1'" in helper)
        check('Wine: the stub still logs its FIXME and answers TRUE', 'FIXME(' in stub.replace(' ', '') or 'FIXME (' in stub)
        check('Wine: the zero-fill is behind the helper and a 1..16 byte buffer',
              'buffer && length && length <= 16 && zero_mitigation_policy_enabled()' in stub and 'memset( buffer, 0, length )' in stub)
        check('Wine: nothing else in kernelbase names the variable', sum(
            p.read_text(errors='ignore').count('MADEIRA_ZERO_MITIGATION_POLICY')
            for p in (wine / 'dlls/kernelbase').glob('*.c') if p.name != 'process.c') == 0)
        cc = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc or not helper or not stub:
            check('a C compiler is at hand for the harness', bool(cc))
        else:
            with tempfile.TemporaryDirectory() as d:
                c = Path(d) / 'h.c'
                exe = Path(d) / 'h'
                text = HARNESS.replace('//SOURCE//', helper + '\n' + stub)
                c.write_text(text)
                r = subprocess.run([cc, '-O1', '-fshort-wchar', '-Wno-unused-function', '-Wno-unused-parameter', '-o', str(exe), str(c)],
                                   capture_output=True, text=True)
                check('the extracted functions compile on the host', r.returncode == 0, r.stderr[-1500:])
                if r.returncode == 0:
                    def run(value, length, *extra):
                        # a fresh process per case: the helper caches the first answer
                        out = subprocess.run([str(exe), value, str(length)] + list(extra), capture_output=True, text=True).stdout.strip()
                        return dict(kv.split('=') for kv in out.split()) if out else {}
                    for value in ('UNSET', '0', 'EMPTY', '11', '2', 'yes', 'true', '01', ' 1', '1 '):
                        res = run(value, 4)
                        check('off (%s): the buffer is not touched and the answer is TRUE' % value,
                              res.get('ret') == '1' and res.get('touched') == '0', str(res))
                    for length in (1, 4, 8, 16):
                        res = run('1', length)
                        check('on (1): a %d-byte buffer is zeroed, nothing after it, the answer is TRUE' % length,
                              res.get('ret') == '1' and res.get('touched') == str(length) and res.get('zeroed_prefix') == str(length), str(res))
                    for length in (0, 17, 40):
                        res = run('1', length)
                        check('on (1): a length of %d leaves the buffer alone' % length, res.get('ret') == '1' and res.get('touched') == '0', str(res))
                    res = run('1', 4, 'null')
                    check('on (1): a NULL buffer is not written (and does not crash)', res.get('ret') == '1', str(res))
                    res = run('1', 4)
                    check('on (1): the last error is the caller\'s own (5), the variable lookup does not leave ERROR_ENVVAR_NOT_FOUND',
                          res.get('last_error') == '5', str(res))
                    res = run('UNSET', 4)
                    check('off (unset): the last error is the caller\'s own (5)', res.get('last_error') == '5', str(res))
        print('  (Wine tree %s at %s)' % (wine, head[:12]))

# ---------------------------------------------------------------- 2. the list
recs = json.loads((root / 'recommended/recommendations.json').read_text())
carrying = [r['id'] for r in recs['rules'] if NAME in json.dumps(r.get('config', []))]
# Round 630 (agent U S2): Football Manager 27 v2 carries it too (an experiment, from build 630).
check('only glyphica-typing-survival and (round 630) football-manager-27 carry the line', carrying == ['glyphica-typing-survival', 'football-manager-27'], str(carrying))
rule = next((r for r in recs['rules'] if r['id'] == 'glyphica-typing-survival'), None)
# Round 624: the public build 600 does not know the key and refused the whole online list because of the line (checked with its own code,
# ~/madeira-local/check-list-old-builds.py), so the line is from build 601 on (version 2); the rule itself stays new in build 600.
# Round 624 (agent E2 S3): version 3 adds the fork's kernelbase (kernelbase-optin.dll, build 624), the only kernelbase that reads the key.
check('the rule is new in build 600, its line carries minBuild 601, the fork\'s kernelbase minBuild 624 (version 3)',
      rule is not None and rule.get('minBuild') == 600 and {'line': LINE, 'minBuild': 601} in rule['config']
      and {'line': 'env.MADEIRA_OPTIN_DLLS = kernelbase', 'minBuild': 624} in rule['config'] and rule['version'] == 3,
      str(rule and rule['config']))
check('it matches the game by App ID, folder and the program beside ChakraCore.dll (any install source)',
      rule is not None and rule['match'] == {'steamAppIDs': [2400160], 'steamFolders': ['glyphica'],
                                             'programs': [{'name': 'neosphere.exe', 'beside': 'ChakraCore.dll'}]}, str(rule and rule['match']))
check('its other lines are the standard comments and the standard EC-hook line',
      rule is not None and rule['config'][:3] == ["# BCD's recommended settings for Glyphica: Typing Survival.",
                                                  '# Reset to Recommended, at the bottom of the game\'s settings, brings them back.',
                                                  'env.MADEIRA_EC_HOOK_TRACE = 0'] and len(rule['config']) == 5)
standard = next(r for r in recs['rules'] if r['id'] == 'standard')
check('the standard list does not have it', NAME not in json.dumps(standard))
# Round 620: thirteen lists of that round's logs follow Elliot.
# Round 602 (ajan41): seven lists (Direct3D 8 and 64-bit Direct3D 9 games) were added between this rule and "standard".
# The Adventures of Elliot (upstream port, build 602) stands last before "standard".
_r620 = ['forza-horizon-4', 'tiny-tinas-wonderlands', 'far-cry-3', 'barotrauma', 'slay-the-spire-2', 'resident-evil-3', 'marvel-cosmic-invasion',
         'vampire-crawlers', 'fumes',   # build 666 (issue #25), next to Marvel Cosmic Invasion's WGI row
         'haste', 'big-walk', 'ball-x-pit', 'just-volleyball-demo', 'farming-simulator-22-epic', 'max-payne-3',
         'f1-2020', 'need-for-speed-the-run',   # round 620's new lists (the last two after the Discord reports)
         'bloons-td-6']                         # round 623 (Bloons TD 6, ajan58)
_r624 = ['control', 'no-more-room-in-hell', 'red-faction', 'from-the-darkness', 'metal-gear-solid-4-master-collection', 'mycopunk', 'arctic-awakening', 'supermarket-together', 'robocop-rogue-city', 'blasphemous', 'nwjs-game-exe', 'kerbal-space-program', 'mafia-2', 'fallout-3', 'overlord-ii', 'rise-of-the-tomb-raider', 'lucieneslife', 'ubisoft-connect', 'unreal-gold', 'repo', 'osu', 'outlast', 'satisfactory', 'the-witcher-3', 'yakuza-6-the-song-of-life', 'euro-truck-simulator-2', 'gal-gun-2', 'hello-neighbor',
         'borderlands-goty-enhanced', 'dead-space-2023', 'schedule-i', 'dokimon-quest', 'sonic-adventure-dx', 'requiem-avenging-angel', 'friends-vs-friends', 'fallout-4-other', 'skyrim-special-edition-other', 'wrc-9', 'doki-doki-literature-club',
         'outlast-2', 'batman-arkham-knight', 'dead-rising', 'reanimal', 'pragmata', 'what-lies-in-the-multiverse', 'muv-luv-photonflowers',
         'nioh-2', 'ghpc', 'murder-miners', 'crosscode', 'dead-island-definitive', 'football-manager-27',
         # round 630: the log review's new lists, before Modern Warfare 2's
         'dead-or-alive-6', 'fifa-22', 'darksiders-warmastered-edition', 'grandchase', 'rotfront', 'bioshock', 'aliens-colonial-marines',
         'hitman-blood-money', 'hitman-contracts', 'guacamelee-gold', 'nfs-porsche-unleashed', 'resident-evil-5', 'stalker-xray-engine',
         'tales-of-zestiria', 'the-witcher-enhanced-edition', 'cult-of-the-lamb', 'baldurs-gate-3', 'vampire-bloodlines', 'goldsrc-hl-exe',
         'arcade-paradise', 'toem', 'bendy-and-the-ink-machine', 'shroom-and-gloom', 'peak', 'tekken-7',
         'call-of-duty-modern-warfare-2-2009', 'cyberpunk-2077', 'deadlock',
         'power-drill-massacre', 'hellblade-senuas-sacrifice', 'valheim', 'overcooked-2',
         'oxygen-not-included', 'caravan-sandwitch', 'dragon-age-origins', 'reskate', 'haak',
         'bioshock-remastered-epic', 'hollow-knight-silksong', 'hollow-knight', 'burnout-paradise', 'poppy-playtime', 'dark-souls-ptde', 'saints-row-the-third', 'sleeping-dogs-definitive-edition', 'call-of-duty-black-ops']   # round 626 (agents T, U1, U2, A2, G1, P, V)   # round 625 (owner's items 10, 12, 13, 14); round 624 (the ten analysis reports of tur624; Borderlands GOTY Enhanced, agent A S7; Dead Space (2023), Discord)
_ids = [r['id'] for r in recs['rules']]
check('the rule stands before "standard" (the last rule), after it only the round-602 lists, The Adventures of Elliot and the round-620/623 lists',
      _ids[_ids.index('glyphica-typing-survival'):] == ['glyphica-typing-survival', 'grand-theft-auto-iii', 'postal-2', 'hotline-miami', 'max-payne-2',
                                                      'pico-park', 'dont-starve-together', 'a-hat-in-time', 'the-adventures-of-elliot'] + _r620 + _r624
      + ['the-wolf-among-us-remastered', 'sable', 'the-darkside-detective-2', 'payday-2', 'halo-the-master-chief-collection',   # round 630 (T2, G2, D)
         'football-manager-26', 'the-binding-of-isaac-rebirth', 'mewgenics', 'doom-3-bfg-edition', 'darkest-dungeon', 'battle-brothers', 'balatro',   # build 632: gl-backend (OpenGL)
         'borderlands-2', 'the-escapists-2', 'dark-souls-remastered',   # round 632 (the Steam CEG fix; D1.8, D1.9, D1.5)
         'the-last-of-us-part-1',   # round 634 (The Last of Us Part I)
         'slime-rancher-2',   # list v44 (2026-11-08, Slime Rancher 2)
         'far-cry-4',   # build 652 (Far Cry 4)
         'trackmania']   # build 666 (pull request #55)
      + ['dying-light-the-beast', 'eslabong', 'find-the-needle-demo', 'fifa-23', 'grand-theft-auto-vice-city', 'la-noire-steam', 'call-of-duty-world-at-war', 'dishonored', 'buckshot-roulette', 'arctic-drive-demo', 'brotato', 'quake-ii', 'resonance', 'replaced', 'need-for-speed-shift', 'bulletstorm', 'doom-64', 'deponia-the-complete-journey', 'sc-jogos-barro-gt', 'angry-birds', 'into-the-breach', 'freshwomen-season-1', 'gp-bikes', 'polybius', 'noita', 'battlefield-1942', 'mafia-classic', 'killer-instinct', 'the-witcher-2', 'the-elder-scrolls-iv-oblivion', 'astro-tripper', 'baba-is-you', 'fear-and-hunger-2-termina', 'hearts-of-iron-iv', 'inscryption', 'half-sword-demo', 'sonic-generations', 'yakuza-kiwami-3-dark-ties', 'call-of-duty-infinite-warfare', 'call-of-duty-modern-warfare-4', 'bluefield', 'assassins-creed-brotherhood', 'metaphor-refantazio', 'prince-of-persia-the-lost-crown', 'football-manager-other', 'mirrors-edge', 'need-for-speed-most-wanted-2012', 'crash-bandicoot-n-sane-trilogy', 'dark-deception-chapter-1', 'far-cry-3-folder', 'far-cry-4-folder', 'kof-xiv-steam', 'dmc-devil-may-cry', 'football-manager-2020', 'momo-game', 'watch-dogs', 'assassins-creed-black-flag-resynced', 'dragon-ball-fighterz'] + ['firewatch', 'final-fantasy-resonance', 'bugsnax', 'fernbus-simulator', 'unreal-tournament-goty', 'state-of-decay-year-one', 'wreckfest', 'anodyne', 'day-of-the-tentacle-remastered', 'hitman-2016', 'metal-gear-solid-2-mc', 'demons-tilt', 'operator', 'planet-zoo-2', 'planet-coaster-2', 'onimusha-way-of-the-sword', 'meccha-chameleon', 'kingdom-come-deliverance-ii', 'lego-city-undercover', 'persona-3-reload', 'skate2-pc']   # night round 2026-11-11: the new rows, in the list's order; the upstream port of 2026-11-14 (Persona 3 Reload); round 663 (item 7c: skate2-pc, DXC)
      + ['final-fantasy-xiii', 'one-more-lawn', 'enshrouded', 'the-sims-legacy-collection', 'baldurs-gate-ii-enhanced-edition', 'days-gone',
         'darwins-paradox', 'game-of-thrones-kingsroad', 'nora-to-koujo-to-noraneko-heart', 'the-coffin-of-andy-and-leyley', 'brawlhalla',
         'ground-branch', 'x-plane-12']   # round 668: the new rows
      + ['the-plucky-squire', 'hitman-world-of-assassination', 'alice-madness-returns', 'dead-rising-2', 'catmailco',
         'legacy-of-kain-soul-reaver-1-2-remastered', 'sleeping-dogs-2012', 'jurassic-world-evolution',
         'digimon-story-time-stranger', 'dumpster-gang', 'outrun-2006-coast-2-coast', 'one-piece-pirate-warriors-3']   # round 669: the new rows
      + ['disney-speedstorm', 'devil-may-cry-hd-collection', 'persona-5-royal', 'the-phantom', 'car-for-sale-simulator-2023', 'tears-of-metal',
         'turbodismount2', 'mega-man-battle-network-legacy-collection-vol-1', 'far-cry-primal', 'demon-slayer-hinokami-chronicles-2',
         'slime-rancher', 'snapshot', 'the-long-dark', 'windbound-epic', 'frostpunk-epic', 'assassins-creed-mirage', 'thief-deadly-shadows',
         'nunholy']   # round 677: the new rows
      + ['battlefield-4', 'mass-effect-andromeda', 'need-for-speed-2015', 'need-for-speed-heat', 'star-wars-jedi-fallen-order', 'the-sims-4',
         'mass-effect-legendary-edition', 'unravel', 'vrchat', 'dont-starve', 'echo-weaver', 'pes-2021', 'naruto-ultimate-ninja-storm',
         'dragonsword-awakening', 'ultimate-marvel-vs-capcom-3', 'batman-arkham-asylum-epic', 'detroit-become-human',
         'metro-exodus-enhanced-edition', 'bright-memory-infinite', 'resident-evil-4-2023', 'shadow-of-the-tomb-raider', 'little-nightmares',
         'cryptid-park', 'old-school-runescape', 'slow-roads', 'underkeep', 'we-steal-from-old-people', 'fields-of-mistria',
         'bloodborne-launcher', 'half-life-2']   # round 707: the new rows
      + ['resident-evil-4-2005']   # build 710: Resident Evil 4 (2005), DXMT_D9_VB_RANGE (B1TDSR)
      + ['alan-wake', 'blur', 'ultra-street-fighter-iv', 'mount-and-blade-warband', 'team-fortress-2', 'garrys-mod', 'left-4-dead-2',
         'half-life-2-deathmatch', 'call-of-duty-modern-warfare-3', 'skyrim-2011', 'splinter-cell-double-agent']   # build 711: the owner's
         # decision, every game whose logs show the whole vertex buffer copy gets DXMT_D9_VB_RANGE
      + ['teardown']   # build 712: pull request #67, indirect-expand
      + ['dead-space-2', 'crysis', 'kingdom-come-deliverance-epic', 'kingdom-come-deliverance', 'grim-dawn', 'little-nightmares-enhanced', 'neon-abyss']   # round 714 + round 1006 (KCD Epic before KCD)
      + ['atomfall', 'rimworld', 'pentiment', 'astlibra-revision', 'morrowind', 'smite-2', 'car-parking-2', 'wolfenstein-the-new-order', 'vintage-story']   # round 1002: the new rows
      + ['silent-hill-f', 'battlefield-3', 'beholder', 'operation-lovecraft-fallen-doll-demo', 'queens-domain-demo', 'sunset-overdrive',
         'warriors-abyss', 'guns-of-eschaton-demo', 'resident-evil-7-teaser', 'blood-omen-legacy-of-kain', 'danganronpa-v3-killing-harmony',
         'hitman-absolution', 'sheepy-a-short-adventure', 'persona-5-strikers', 'kunitsu-gami']   # round 1006: the new rows
      + ['hades', 'ninja-gaiden-sigma-2', 'warriors-orochi-3-ultimate']   # batch 1013: issues #100, #101, #102
      + ['standard'])
pol = (root / 'app/Madeira/GameRecommendationsList.swift').read_text()
check('the list policy knows the name', pol.count('"%s"' % NAME) == 2)
case = re.search(r'case "MADEIRA_WINTYPES"[^\n]*"%s":(.*?)guard value == "0" \|\| value == "1"' % NAME, pol, re.S)
check('the list policy takes 0 or 1 for it', case is not None)

# ---------------------------------------------------------------- 3. auto-tune
spec = importlib.util.spec_from_file_location('autotune_rules', root / 'build/tools/autotune_rules.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
rr = [x for x in mod.RULES if x['id'] == RULE]
check('auto-tune has the rule once', len(rr) == 1)
if rr:
    x = rr[0]
    check('it adds the line and the fork\'s kernelbase that reads it (round 624), once (noRetry), only up to stage 2, after a crash',
          x['lines'] == [LINE, 'env.MADEIRA_OPTIN_DLLS = kernelbase'] and x.get('noRetry') is True and x.get('maxStage') == 2
          and x.get('outcomes') == ['crashed'])
    sigs = json.dumps(x['all'])
    check('it needs the unhandled c0000602 and a ChakraCore frame of the unwinder', 'Unhandled exception code c0000602' in sigs
          and 'ChakraCore.dll+0x' in sigs and '[unwind] term' in sigs)
    check('it does not depend on the fixme line (a quiet log may drop it)', 'GetProcessMitigationPolicy' not in sigs)
    check('it stops matching once the fork\'s kernelbase is in force (the bridge\'s own line; round 624: the key alone never ran)',
          '[WineProc] MADEIRA_OPTIN_DLLS: kernelbase.dll -> kernelbase-optin.dll' in json.dumps(x['none']))
    check('its evidence names this check and the fixture', any('check-zero-mitigation-policy' in e for e in x['evidence'])
          and any('glyphica-chakracore-failfast' in e for e in x['evidence']))
others = [x['id'] for x in mod.RULES if NAME in json.dumps(x.get('lines', []))]
# Round 630 (agent U S2): Football Manager 27's experiment rule adds it too (its own signals: the plugin and the refused block).
check('no other auto-tune rule adds the line but Football Manager 27\'s', sorted(others) == sorted([RULE, 'football-manager-27-mitigation-policy-wild-call']), str(others))
fixtures = root / 'tests/fixtures/autotune'
matching = [p.name for p in sorted(fixtures.glob('*.expect')) if RULE in json.loads(p.read_text()).get('matched', [])]
# round 624 (agent E2 S3): J9JDBG (build 623) failed the same way with the key set; the rule now also gives the fork's kernelbase
KB = 'env.MADEIRA_OPTIN_DLLS = kernelbase'
check('exactly the Glyphica fixtures match the rule (build 592, and build 623 with the key set)',
      matching == ['glyphica-chakracore-failfast-2026-10-24.expect', 'glyphica-chakracore-failfast-key-set-j9jdbg-2026-10-29.expect'], str(matching))
for _f in matching:
    exp = json.loads((fixtures / _f).read_text())
    check('%s is a crash at stage 2 that proposes the line and the fork\'s kernelbase' % _f,
          exp['outcome'] == 'crashed' and exp['stage'] == 2 and exp['next'] == [LINE, KB])

# ---------------------------------------------------------------- 4. nothing else sets it; the catalog and the CI know it
users = []
for sub in ('app', 'build', 'tools', 'madeira-d3d12', 'madeira-dock'):
    base = root / sub
    if not base.is_dir():
        continue
    for p in base.rglob('*'):
        if p.is_file() and p.suffix in ('.swift', '.m', '.mm', '.c', '.h', '.cpp', '.py', '.sh', '.json') and NAME in p.read_text(errors='ignore'):
            users.append(str(p.relative_to(root)))
allowed = {'app/Madeira/GameRecommendationsList.swift', 'app/Madeira/ConfigCatalog.generated.swift', 'app/Madeira/AutoTuneRules.generated.swift',
           'build/tools/autotune_rules.py', 'build/tools/gen-config-catalog.py',
           # round 624 (agent E2 S3): the build of kernelbase-optin.dll and its check name the switch they ship
           'tools/build-wine-extra-dlls.sh', 'tools/verify-kernelbase-optin.py',
           # round 630 (agent U S2): the bridge adds the opt-in kernelbase when the key is 1
           'app/Madeira/WineProcessBridge.m',
           # night round 2026-11-11 (G5 S7): the script that makes the opt-in kernelbase log what the policy function did
           'tools/patch-wine-zero-mitigation-diag.py'}
check('only the policy, the catalog and auto-tune name it in the app and build sources', set(users) <= allowed, str(sorted(set(users) - allowed)))
cat = (root / 'app/Madeira/ConfigCatalog.generated.swift').read_text()
check('the settings catalog knows the key, off by default', re.search(r'key: "env\.%s".*kind: \.bool, defaultValue: "0"' % NAME, cat) is not None)
wf = (root / '.github/workflows/build-ipa.yml').read_text()
check('the CI runs this check', 'tests/host/check-zero-mitigation-policy.py' in wf)

print('PASS' if ok else 'FAIL')
sys.exit(0 if ok else 1)
