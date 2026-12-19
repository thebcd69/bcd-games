#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""env.MADEIRA_OPTIN_DLLS: more of Wine's DLLs, each for the games that list it; no Wine runs.

Fort Solis and DRAGON BALL Sparking! ZERO import dxva2.dll, Animal Well XPSPRINT.DLL, Spider-Man: Miles
Morales' crs-video.exe EVR.dll; the 64-bit set ships none, and the programs ended at once with c0000135
(testers' logs, builds 565-574). Shipping them for every game could change a program that loads one
optionally today (Chromium loads dxva2 for video), so each is opt-in, as wer-optin.dll:

  - tools/build-wine-extra-dlls.sh builds OPTIN_WANT and ships each as <name>-optin.dll, never as
    <name>.dll, and not at all where <name>.dll already ships;
  - app/Madeira/WineProcessBridge.m links each *-optin.dll the game lists as <name>.dll (sysx64, and
    system32 in an ARM64EC session), removes only a link of ours for every one it does not list, leaves
    wer and wintypes to their own switches, says what it did, and the switch ends with the session;
  - the catalog documents the switch (empty by default); auto-tune adds dxva2 / xpsprint after the
    import failure (fixtures fort-solis-*, animal-well-*).
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond):
    global ok
    print(('ok   ' if cond else 'FAIL ') + what)
    ok = ok and bool(cond)


build = (root / 'tools/build-wine-extra-dlls.sh').read_text()
want = build[build.index('WANT="'):]
want = want[:want.index('"\n', 6)]
optin = re.search(r'OPTIN_WANT="([^"]*)"', build)
names = optin.group(1).split() if optin else []
check('OPTIN_WANT lists dxva2, evr, xpsprint, sfc, sfc_os and tbs (Diablo II: Resurrected), twinapi.appcore (Hellblade II) (%s)' % names,
      {'dxva2', 'evr', 'xpsprint', 'sfc', 'sfc_os', 'tbs', 'twinapi.appcore'} <= set(names))
check('none of them is in the list shipped under its own name', not any(re.search(r'\b%s\b' % n, want) for n in names))
opt = build[build.index('OPT=""'):]
opt = opt[:opt.index('\nfi\n') + 4]
check('each is built only where no <name>.dll ships, and MADEIRA_OPTIN_BUILD=0 skips them',
      '"${MADEIRA_OPTIN_BUILD:-1}" != 0' in opt and 'shipped "$d" && continue' in opt and
      'targets="$targets dlls/$d/arm64ec-windows/$d.dll"; OPT="$OPT $d"' in opt)
check('the guard "nothing to build" counts them (and setupapi-optin.dll, SDL; dcomp-optin.dll, DCO, round 624; combase-optin.dll, CMB, round 2026-11-11; '
      'kernel32-usd.dll, KUD, build 663; the ARM64EC cmd.exe, ECC, round 668)',
      '$WER$WTY$OPT$SDL$DCO$CMB$KUD$ECC" ]' in build)
ship = build[build.index('for d in $OPT; do'):]
ship = ship[:ship.index('\ndone\n') + 6]
check('each ships as <name>-optin.dll, stripped and padded, never as <name>.dll',
      'cp "$f" "$SHIP/$d-optin.dll.tmp"' in ship and 'llvm-strip" "$SHIP/$d-optin.dll.tmp"' in ship and
      '+ 0x10000' in ship and 'mv "$SHIP/$d-optin.dll.tmp" "$SHIP/$d-optin.dll"' in ship and '$SHIP/$d.dll' not in ship)

bridge = (root / 'app/Madeira/WineProcessBridge.m').read_text()
blk = bridge[bridge.index('const char *optList = getenv("MADEIRA_OPTIN_DLLS");'):]
blk = blk[:blk.index('\n            }\n')]
check('the list is split on commas, semicolons and spaces, lowercased, ".dll" optional',
      'characterSetWithCharactersInString:@",; "' in blk and 'lowercaseString' in blk and 'hasSuffix:@".dll"' in blk)
check('only shipped *-optin.dll files are considered; wer and wintypes keep their own switches',
      'contentsOfDirectoryAtPath:ecDir' in blk and 'hasSuffix:@"-optin.dll"' in blk and
      '[name isEqualToString:@"wer"] || [name isEqualToString:@"wintypes"]' in blk)
check('a listed one is linked as <name>.dll in sysx64, and system32 too in an ARM64EC session',
      'use_arm64ec\n                    ? @[ [prefix stringByAppendingPathComponent:@"drive_c/windows/sysx64"], sys32Dir ]' in blk
      and 'createSymbolicLinkAtPath:dst withDestinationPath:src' in blk)
check('one not listed loses only a link of ours', '[to.lastPathComponent isEqualToString:file]' in blk and
      blk.count('removeItemAtPath:dst') == 4)   # two for the *-optin.dll links, two for dbgcore's (round 630)
# Round 626 (Slay the Spire 2 through BCD Dock, 1FJAWW): in an ARM64 (explorer.exe) session system32 holds the ARM64 set plus the
# ARM64EC files it lacks (the cross-link pass), and an x64 program loads system32's dcomp.dll before it ever looks in sysx64 (the
# loader's mixed-arch fallback runs only on a wrong-architecture or missing file): the game ran Wine's dcomp.dll, not dcomp-optin.dll.
check('round 626: in an ARM64 session a listed name that an ARM64EC <name>.dll ships for and the ARM64 set does not is linked in '
      'system32 too, and the line says so',
      'BOOL shadowed = !use_arm64ec\n                            && [fm fileExistsAtPath:[ecDir stringByAppendingPathComponent:dll]]\n'
      '                            && ![fm fileExistsAtPath:[[bundlePath stringByAppendingPathComponent:@"aarch64-windows"] stringByAppendingPathComponent:dll]];' in blk
      and '(shadowed ? [optDirs arrayByAddingObject:sys32Dir] : optDirs)' in blk
      and 'shadowed ? "; also in system32, where Wine\'s own file would come first" : ""' in blk)
loader = Path(os.environ.get('WINE_SRC') or (root / 'wine')) / 'dlls/ntdll/loader.c'
if loader.exists():
    lt = loader.read_text(errors='replace')
    fb = lt[lt.index('iOS-Madeira mixed-arch pseudo-processes'):]
    fb = fb[:fb.index('#endif')]
    check('the loader looks in sysx64 only when system32 has the wrong architecture or nothing (why the system32 link is needed)',
          'if (status == STATUS_INVALID_IMAGE_FORMAT || status == STATUS_DLL_NOT_FOUND)' in fb and 'sysx64' in fb)
else:
    print('skip the loader check (no Wine tree here; WINE_SRC names one)')
ec_set = root / 'app/Madeira/arm64ec-windows'
aa_set = root / 'app/Madeira/aarch64-windows'
if any(ec_set.glob('*-optin.dll')) and any(aa_set.glob('*.dll')):
    shadowed = sorted(f.name[:-10] for f in ec_set.glob('*-optin.dll')
                      if (ec_set / (f.name[:-10] + '.dll')).exists() and not (aa_set / (f.name[:-10] + '.dll')).exists())
    expected_shadowed = [] if (aa_set / 'dcomp.dll').exists() else ['dcomp']
    check('of the shipped opt-in DLLs only dcomp is shadowed that way (%s)' % shadowed, shadowed == expected_shadowed)
else:
    print('skip the shipped-set check (no built DLL sets in this tree)')
check('it says what it linked, and what it could not', 'MADEIRA_OPTIN_DLLS: %s -> %s' in blk and
      'which this build does not ship as %s-optin.dll' in blk)
check('the switch ends with the session', 'unsetenv("MADEIRA_OPTIN_DLLS");' in bridge)

gen = (root / 'build/tools/gen-config-catalog.py').read_text()
swift = (root / 'app/Madeira/ConfigCatalog.generated.swift').read_text()
check('the catalog documents env.MADEIRA_OPTIN_DLLS (empty by default)',
      '"env.MADEIRA_OPTIN_DLLS": {' in gen and re.search(r'key: "env.MADEIRA_OPTIN_DLLS".*defaultValue: ""', swift))
rules = (root / 'build/tools/autotune_rules.py').read_text()
for name, log in (('dxva2', 'dxva2.dll'), ('xpsprint', 'XPSPRINT.DLL')):
    rule = rules[rules.index('"id": "%s-dll-optin"' % name):]
    rule = rule[:rule.index('\n    },')]
    check('auto-tune adds %s after "Library %s ... not found", not again once linked' % (name, log),
          '"lines": ["env.MADEIRA_OPTIN_DLLS = %s"]' % name in rule and 'Library %s' % log in rule and
          'MADEIRA_OPTIN_DLLS: %s.dll -> %s-optin.dll' % (name, name) in rule)
# Senua's Saga: Hellblade II (tester's log XJ7Z6Y, build 576): XCurl.dll and Microsoft.Xbox.Services.GDK.C.Thunks.dll import
# api-ms-win-core-psm-appnotify-l1-1-0.dll; Wine's apisetschema.spec maps it to twinapi.appcore.dll ("[dll-missing] #1
# twinapi.appcore.dll c0000135"), whose directory holds RegisterAppStateChangeNotification (a stub returning
# ERROR_CALL_NOT_IMPLEMENTED) and the Psm* stubs. A dotted name: the bridge keeps it whole (only ",; " split the list, and a
# trailing ".dll" is cut off), and the shipped file is twinapi.appcore-optin.dll.
rule = rules[rules.index('"id": "twinapi-appcore-dll-optin"'):]
rule = rule[:rule.index('\n    },')]
check('auto-tune adds twinapi.appcore after "Library api-ms-win-core-psm-appnotify-l1-1-0.dll ... not found", not again once linked',
      '"lines": ["env.MADEIRA_OPTIN_DLLS = twinapi.appcore"]' in rule and 'err:module:import_dll Library api-ms-win-core-psm-appnotify' in rule and
      'MADEIRA_OPTIN_DLLS: twinapi.appcore.dll -> twinapi.appcore-optin.dll' in rule and '"noRetry": True' in rule)
check('the bridge\'s link name for it is the one the rule\'s "none" signal reads: "<name>.dll -> <file>"',
      'dll.UTF8String, file.UTF8String' in blk and 'stringByAppendingString:@".dll"' in blk and 'substringToIndex:file.length - 10' in bridge)
fx = root / 'tests/fixtures/autotune'
check('fixtures prove the rules', any(fx.glob('fort-solis-*.expect')) and any(fx.glob('animal-well-*.expect')) and
      any(fx.glob('hellblade-2-*.expect')))
import json
recs = json.loads((root / 'recommended/recommendations.json').read_text())
# Senua's Saga: Hellblade II has no list: its only log (XJ7Z6Y) was a copy outside Steam (the lead, round 579); the
# twinapi.appcore DLL and the auto-tune rule are engine-level and stay. No list may name twinapi.appcore before build 579.
named = [r['id'] for r in recs['rules'] if 'twinapi.appcore' in json.dumps(r)]
# 2026-10-24: the recipe of thebcd69/bcd-games#16 by le0-VV (Minecraft Dungeons II) names it; no other list does.
check("only Minecraft Dungeons II's list and (night round 2026-11-11) DRAGON BALL FighterZ's name twinapi.appcore (Hellblade II's only log was a copy; the DLL and the rule stay engine-level)",
      named == ['minecraft-dungeons-2', 'dragon-ball-fighterz'])   # night round 2026-11-11 (agent G3 S5): DRAGON BALL FighterZ's GameChat2 needs it before msvcp_win

# oledlg, fwpuclnt and sensapi (2026-10-23, testers' logs of build 580): Digimon Story Cyber Sleuth's exe imports oledlg.dll (PGET5A),
# FINAL FANTASY XV's ffxv_s.exe fwpuclnt.dll (DM9SAF, CDC7AK), Borderlands 3's vivoxsdk.dll SensApi.dll (VFM84T); each ended with
# c0000135. The 32-bit set has all three; the 64-bit one had none. Same mechanism as the DLLs above, one rule each.
NEW3 = {'oledlg': ('oledlg.dll', 'digimon-story-cyber-sleuth-2026-10-22'), 'fwpuclnt': ('fwpuclnt.dll', 'ffxv-demo-2026-10-22'),
        'sensapi': ('SensApi.dll', 'borderlands-3-2026-10-22'), 'glu32': ('GLU32.dll', 'amnesia-rebirth-2026-10-24'),
        'tdh': ('tdh.dll', 'aniimo-2026-10-25'),
        # gamingtcui (round 620): Forza Horizon 4's exe imports it under its API set name (YFK3A6, c0000135 at once).
        'gamingtcui': ('api-ms-win-gaming-tcui-l1-1-0.dll', 'forza-horizon-4-2026-10-27'),
        # xinputuap (round 630, agent G1 S8): Dead or Alive 6 / Last Round imports XINPUTUAP.dll (KEG3T2, c0000135 at once).
        'xinputuap': ('XINPUTUAP.dll', 'dead-or-alive-6-xinputuap-2026-11-03'),
        # httpapi (round 630, agent G2 S7): GrandChase's cpprest_2_10.dll imports HTTPAPI.dll (QB5XMM, c0000135 at the loader).
        'httpapi': ('HTTPAPI.dll', 'grandchase-httpapi-2026-11-02')}
check('OPTIN_WANT also lists oledlg, fwpuclnt, sensapi, glu32, tdh, gamingtcui, xinputuap and httpapi', set(NEW3) <= set(names))
# round 630 (agent G2 S18): dbgcore has no -optin.dll; the bridge links dbgcore.dll to the shipped dbghelp.dll for a game that lists it,
# and takes a link of ours away in a session that does not.
bridge = (root / 'app/Madeira/WineProcessBridge.m').read_text()
check('dbgcore: linked to the shipped dbghelp.dll only when listed, removed otherwise, said in the log',
      'NSString *dbghelp = [ecDir stringByAppendingPathComponent:@"dbghelp.dll"];' in bridge
      and 'BOOL wantDbgcore = [wanted containsObject:@"dbgcore"];' in bridge
      and '[fm createSymbolicLinkAtPath:dst withDestinationPath:dbghelp error:nil];' in bridge
      and 'else if (to && [to isEqualToString:dbghelp]) [fm removeItemAtPath:dst error:nil];' in bridge
      and 'MADEIRA_OPTIN_DLLS: dbgcore.dll -> dbghelp.dll' in bridge
      and bridge.index('BOOL wantDbgcore') < bridge.index('which this build does not ship as %s-optin.dll'))
check('none of the three is in the list shipped under its own name', not any(re.search(r'\b%s\b' % n, want) for n in NEW3))
wine = Path(os.environ.get('WINE_SRC') or (root / 'wine'))
shipdir = root / 'app/Madeira/arm64ec-windows'
# Wine 12 ships glu32.dll and bluetoothapis.dll in arm64ec-windows alongside their -optin.dll aliases (build/wine12/profiles.py OPTIN).
WINE12_SHIPPED_OPTIN = {'bluetoothapis', 'dxva2', 'evr', 'glu32'}
check('no oledlg.dll, fwpuclnt.dll or sensapi.dll ships in the 64-bit set (the script skips a DLL that ships)',
      not any((shipdir / (n + '.dll')).exists() or (shipdir / (n.upper() + '.dll')).exists()
              for n in NEW3 if n not in WINE12_SHIPPED_OPTIN))
if (wine / 'dlls/oledlg/Makefile.in').exists():
    for n in NEW3:
        mk = (wine / 'dlls' / n / 'Makefile.in').read_text()
        imports = re.search(r'^IMPORTS\s*=\s*(.*)$', mk, re.M)
        imports = imports.group(1).split() if imports else []
        check('Wine builds %s.dll from dlls/%s; its imports %s all ship in the 64-bit set (or are import-only libraries)' % (n, n, imports),
              re.search(r'^MODULE\s*=\s*%s\.dll$' % n, mk, re.M) and
              all((shipdir / (i + '.dll')).exists() or i in ('uuid', 'dxguid', 'strmiids') for i in imports))
else:
    print('note SKIPPED: no Wine sources here (set WINE_SRC); the three DLLs\' Makefile.in files are not read')
# msi, mspatcha, odbccp32, sxs and rstrtmgr (2026-10-23, the owner's EA app install on build 594, log 19:20:11): the 64-bit
# EABackgroundService.exe imports msi.dll and RstrtMgr.dll, msi.dll imports mspatcha, odbccp32 and sxs; none was in the 64-bit
# set, the service never started (1053) and the MSI rolled back (1627). Only the EA app's launcher entry names them.
EA5 = ['msi', 'mspatcha', 'odbccp32', 'sxs', 'rstrtmgr']
check('OPTIN_WANT also lists msi, mspatcha, odbccp32, sxs and rstrtmgr', set(EA5) <= set(names))
check('none of the five is in the list shipped under its own name', not any(re.search(r'\b%s\b' % n, want) for n in EA5))
check('no msi.dll, mspatcha.dll, odbccp32.dll, sxs.dll or rstrtmgr.dll ships in the 64-bit set',
      not any((shipdir / (n + '.dll')).exists() for n in EA5))
if (wine / 'dlls/msi/Makefile.in').exists():
    for n in EA5:
        mk = (wine / 'dlls' / n / 'Makefile.in').read_text()
        imports = re.search(r'^IMPORTS\s*=\s*(.*)$', mk, re.M)
        imports = imports.group(1).split() if imports else []
        check('Wine builds %s.dll; its imports %s ship in the 64-bit set or are among the five' % (n, imports),
              re.search(r'^MODULE\s*=\s*%s\.dll$' % n, mk, re.M) and
              all((shipdir / (i + '.dll')).exists() or re.search(r'\b%s\b' % i, want) or i in EA5 or i in ('uuid', 'dxguid', 'strmiids')
                  for i in imports))   # want: the DLLs this script builds and ships under their own name (cabinet)
# Round 707 (agents A1 S2, S1 S8, G2 S19): the EA games started through Steam (EASteamLauncher.exe -> the EA app) carry the EA app's own set.
EA707 = ('battlefield-4', 'mass-effect-andromeda', 'need-for-speed-2015', 'need-for-speed-heat', 'star-wars-jedi-fallen-order', 'the-sims-4',
         'mass-effect-legendary-edition', 'unravel', 'fifa-22')
launchers = (root / 'app/Madeira/BCDLaunchers.swift').read_text()
check('only the EA app\'s launcher entry names them',
      launchers.count('"env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,dxva2"') == 1 and
      not any('mspatcha' in json.dumps(r) for r in recs['rules'] if r['id'] not in ('hearts-of-iron-iv', 'brawlhalla', 'need-for-speed-most-wanted-2012')
              + EA707))   # round 677 (A1 S2): NFS 2012's EA background service runs with the EA app's set   # night round 2026-11-11 (G5 S11): the Paradox launcher's installer needs the same set; round 668 (N007): Brawlhalla's Adobe AIR.dll imports msi.dll
policy = (root / 'app/Madeira/GameRecommendationsList.swift').read_text()
check('RecommendationsPolicy lets a downloaded list name oledlg, fwpuclnt and sensapi',
      '["oledlg", "fwpuclnt", "sensapi", "ddraw"].contains($0)' in policy and 'wmadmod, or oledlg, fwpuclnt, sensapi' in policy)
check('the catalog note names the three DLLs', 'oledlg, fwpuclnt and sensapi are three small system DLLs' in gen)
import importlib.util
spec = importlib.util.spec_from_file_location('autotune_rules', root / 'build/tools/autotune_rules.py')
atr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(atr)
by_id = {r['id']: r for r in atr.RULES}
for n, (spelled, fixture) in NEW3.items():
    r = by_id.get('%s-dll-optin' % n)
    check('auto-tune has %s-dll-optin: one line, no retry of the unchanged start, not again once linked' % n,
          r and r['lines'] == ['env.MADEIRA_OPTIN_DLLS = %s' % n] and r.get('noRetry') is True and r['priority'] == 10 and
          r['none'] == [{'has': ['MADEIRA_OPTIN_DLLS: %s.dll -> %s-optin.dll' % (n, n)]}])
    sigs = r['any'] if r else []
    check('its signal matches the name as the tester\'s log spelled it (%s) and the usual upper-case spellings' % spelled,
          any(sg['has'][0] == 'err:module:import_dll Library ' + spelled for sg in sigs) and
          any(sg['has'][0] == 'err:module:import_dll Library %s.DLL' % n.upper() for sg in sigs))
    fx = (root / 'tests/fixtures/autotune' / (fixture + '.log')).read_text(errors='replace').split('\n')
    check('fixture %s has the import failure line the rule reads' % fixture,
          any('err:module:import_dll Library ' + spelled in l and 'not found' in l for l in fx))
    check('its fixture proves the rule', '"%s-dll-optin"' % n in (root / 'tests/fixtures/autotune' / (fixture + '.expect')).read_text())
# qwave (round 623): Bloons TD 6 (Epic copy, 4EJFKD, build 622) loads Plugins\x86_64\discord_partner_sdk.dll (the Discord Social SDK), which
# imports qwave.dll (Windows' quality-of-service API); the 64-bit set lacks it, and Unity IL2CPP ends the process with "Unable to load DLL
# 'discord_partner_sdk'". Mycopunk (Unity Mono; BP35FG, NEQQN0) has the same import failure but only logs the exception, so the DLL is
# opt-in and the auto-tune rule needs Unity's fatal text as well as the import line.
check('OPTIN_WANT also lists qwave', 'qwave' in names)
check('qwave is not in the list shipped under its own name and no qwave.dll ships in the 64-bit set',
      not re.search(r'\bqwave\b', want) and not (shipdir / 'qwave.dll').exists() and not (shipdir / 'QWAVE.dll').exists())
if (wine / 'dlls/qwave/Makefile.in').exists():
    mk = (wine / 'dlls/qwave/Makefile.in').read_text()
    check('Wine builds qwave.dll from dlls/qwave and it imports nothing beyond the kernel (no IMPORTS line)',
          re.search(r'^MODULE\s*=\s*qwave\.dll$', mk, re.M) and not re.search(r'^IMPORTS\s*=', mk, re.M))
rq = by_id.get('qwave-dll-optin')
check('auto-tune has qwave-dll-optin: one line, no retry of the unchanged start, not again once linked',
      rq and rq['lines'] == ['env.MADEIRA_OPTIN_DLLS = qwave'] and rq.get('noRetry') is True and rq['priority'] == 10 and
      rq['none'] == [{'has': ['MADEIRA_OPTIN_DLLS: qwave.dll -> qwave-optin.dll']}])
check('qwave-dll-optin needs Unity\'s fatal text and the import failure, as the tester\'s log spelled it (qwave.dll) and in capitals',
      rq and rq['all'] == [{'has': ['UnhandledExceptionHandler caught: Unable to load DLL']}] and
      any(sg['has'][0] == 'err:module:import_dll Library qwave.dll' for sg in rq['any']) and
      any(sg['has'][0] == 'err:module:import_dll Library QWAVE.DLL' for sg in rq['any']))
fxq = (root / 'tests/fixtures/autotune/bloons-td-6-qwave-2026-10-28.log').read_text(errors='replace').split('\n')
check('the Bloons TD 6 fixture has the import failure and Unity\'s fatal text',
      any('err:module:import_dll Library qwave.dll' in l and 'not found' in l for l in fxq) and
      any('UnhandledExceptionHandler caught: Unable to load DLL' in l for l in fxq))
check('its fixture proves the rule', '"qwave-dll-optin"' in (root / 'tests/fixtures/autotune/bloons-td-6-qwave-2026-10-28.expect').read_text())
check('RecommendationsPolicy lets a downloaded list name qwave', '"gamingtcui", "qwave"].contains($0)' in policy and 'tdh, gamingtcui, qwave' in policy)
# Round 2026-11-11 (build 652): six more libraries a 64-bit program imports that only the 32-bit set had (c0000135 at the loader, or at a
# delay load), each its own rule and the log that showed it. The line is the first column; the signal is how the tester's log spelled the name.
NEW6 = {
    # name: (auto-tune rule, line the rule adds, the import line as the log spells it, fixture)
    'msvcp_win': ('msvcp-win-dll-optin', 'env.MADEIRA_OPTIN_DLLS = msvcp_win', 'err:module:import_dll Library msvcp_win.dll',
                  'dragon-ball-fighterz-msvcp-win-2026-11-10'),
    'bluetoothapis': ('bluetoothapis-dll-optin', 'env.MADEIRA_OPTIN_DLLS = bluetoothapis', 'err:module:import_dll Library bluetoothapis.dll (which is needed by',
                      'dolphin-bluetoothapis-2026-11-08'),
    'gameinput': ('gameinput-dll-optin', 'env.MADEIRA_OPTIN_DLLS = gameinput', 'err:module:import_dll Library GameInput.dll',
                  'assassins-creed-black-flag-resynced-gameinput-2026-11-09'),
    'ntdsapi': ('pspcsdk-imports-ntdsapi-tbs', 'env.MADEIRA_OPTIN_DLLS = tbs,ntdsapi,evr', 'err:module:import_dll Library NTDSAPI.dll (which is needed by',
                'ghost-of-tsushima-pspcsdk-imports-2026-11-09'),
    'avicap32': ('avicap32-dll-optin', 'env.MADEIRA_OPTIN_DLLS = avicap32', 'err:module:import_dll Library avicap32.dll',
                 'football-manager-2020-avicap32-2026-11-05'),
    # coremessaging (agent G7 S6): Momo Game's program (ER8RD6, c0000135 at the loader)
    'coremessaging': ('coremessaging-dll-optin-main-import', 'env.MADEIRA_OPTIN_DLLS = coremessaging', 'err:module:import_dll Library CoreMessaging.dll',
                      'momo-game-coremessaging-2026-11-05'),
}
check('OPTIN_WANT also lists msvcp_win, bluetoothapis, gameinput, ntdsapi, mfplay, avicap32 and coremessaging (round 2026-11-11)',
      {'msvcp_win', 'bluetoothapis', 'gameinput', 'ntdsapi', 'mfplay', 'avicap32', 'coremessaging'} <= set(names))
check('none of them is in the list shipped under its own name, and none ships in the 64-bit set (the script skips one that ships)',
      not any(re.search(r'\b%s\b' % n, want) for n in list(NEW6) + ['mfplay'])
      and not any((shipdir / (n + '.dll')).exists() or (shipdir / (n.upper() + '.dll')).exists()
                  for n in list(NEW6) + ['mfplay'] if n not in WINE12_SHIPPED_OPTIN))
if (wine / 'dlls/msvcp_win/Makefile.in').exists():
    for n in list(NEW6) + ['mfplay']:
        mk = (wine / 'dlls' / n / 'Makefile.in').read_text()
        imports = re.search(r'^IMPORTS\s*=\s*(.*)$', mk, re.M)
        imports = imports.group(1).split() if imports else []
        check('Wine builds %s.dll from dlls/%s; its imports %s all ship in the 64-bit set (or are import-only libraries)' % (n, n, imports),
              re.search(r'^MODULE\s*=\s*%s\.dll$' % n, mk, re.M) and
              all((shipdir / (i + '.dll')).exists() or i in ('uuid', 'dxguid', 'strmiids', 'mfuuid') for i in imports))
    spec = (wine / 'dlls/msvcp_win/msvcp_win.spec').read_text()
    fwd = set(re.findall(r'-arch=win64 [^\n]*? (msvcp\d+[a-z_0-9]*)\.', spec))
    check('msvcp_win forwards its win64 exports to msvcp140 only, which ships (%s)' % sorted(fwd), fwd == {'msvcp140'} and (shipdir / 'msvcp140.dll').exists())
else:
    print('note SKIPPED: no Wine sources here (set WINE_SRC); the new DLLs\' Makefile.in files are not read')
rules_by_id = {r['id']: r for r in atr.RULES}
for n, (rid, line, spelled, fixture) in NEW6.items():
    r = rules_by_id.get(rid)
    check('auto-tune has %s for %s: the line %s, no retry of the unchanged start, not again once linked' % (rid, n, line),
          r and r['lines'] == [line] and r.get('noRetry') is True and r['priority'] == 10
          and any('MADEIRA_OPTIN_DLLS: %s.dll -> %s-optin.dll' % (n, n) in json.dumps(x) for x in r['none']))
    sigs = json.dumps(r.get('all', []) + r.get('any', [])) if r else ''
    check('its signals carry the import line as the log spelled it (%s)' % spelled, spelled in sigs)
    fxp = root / 'tests/fixtures/autotune' / (fixture + '.log')
    check('fixture %s has that line and its .expect names the rule' % fixture,
          fxp.exists() and any(spelled in l for l in fxp.read_text(errors='replace').split('\n'))
          and ('"%s"' % rid) in (root / 'tests/fixtures/autotune' / (fixture + '.expect')).read_text())
# Round 668 (G1, merge N007): mscms, which Adobe AIR.dll imports with msi.dll (Brawlhalla 8C0WRA, H91CMC); built from dlls/mscms, whose
# imports are lcms2 (the arm64ec configure's LCMS2_PE_LIBS, linked in), shlwapi and advapi32.
check('OPTIN_WANT also lists mscms (round 668), and no mscms.dll ships in the 64-bit set',
      'mscms' in names and not re.search(r'\bmscms\b', want) and not (shipdir / 'mscms.dll').exists())
if (wine / 'dlls/mscms/Makefile.in').exists():
    mk = (wine / 'dlls/mscms/Makefile.in').read_text()
    imports = re.search(r'^IMPORTS\s*=\s*(.*)$', mk, re.M).group(1).split()
    check('Wine builds mscms.dll from dlls/mscms; its imports %s are lcms2 (linked in) and DLLs that ship' % imports,
          re.search(r'^MODULE\s*=\s*mscms\.dll$', mk, re.M) and
          all(i == '$(LCMS2_PE_LIBS)' or (shipdir / (i + '.dll')).exists() for i in imports))
ra = rules_by_id.get('air-runtime-msi-mscms')
check('auto-tune has air-runtime-msi-mscms: the five msi DLLs and mscms, no retry, only for Adobe AIR.dll\'s mscms import, not again once linked',
      ra and ra['lines'] == ['env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr,mscms'] and ra.get('noRetry') is True and ra['priority'] == 10
      and ra['all'] == [{'has': ['err:module:import_dll Library mscms.dll (which is needed by', 'Adobe AIR.dll']}]
      and ra['none'] == [{'has': ['MADEIRA_OPTIN_DLLS: mscms.dll -> mscms-optin.dll']}])
check('its fixture proves it', '"air-runtime-msi-mscms"' in (root / 'tests/fixtures/autotune/brawlhalla-air-msi-mscms-2026-11-16.expect').read_text())
# mfplay: Unreal's media player; the game plays, so only a fixedIn rule (ranOnly) can speak for the session (a line rule needs a failed one)
rm = rules_by_id.get('unreal-wmfmedia-no-mfplay')
check('auto-tune has unreal-wmfmedia-no-mfplay: fixedIn 652, no lines, for a session that played only, quiet once mfplay is linked',
      rm and rm['lines'] == [] and rm.get('fixedIn') == 652 and rm.get('evaluateWhenRan') is True and rm.get('ranOnly') is True
      and rm['all'] == [{'has': ['[guest-log]', 'LogWmfMedia: Failed to load mfplay.dll']}]
      and rm['none'] == [{'has': ['MADEIRA_OPTIN_DLLS: mfplay.dll -> mfplay-optin.dll']}])
check('its fixture proves it', '"unreal-wmfmedia-no-mfplay"' in (root / 'tests/fixtures/autotune/grind-survivors-wmfmedia-no-mfplay-2026-11-05.expect').read_text())
# the Paradox launcher's installer (G5 S11, D S2): the five-DLL line the EA app's service already gets, for a build before the Dock does it
rp = rules_by_id.get('paradox-launcher-installer-msi')
check('auto-tune has paradox-launcher-installer-msi: the five msi DLLs, only for Msi.dll\'s c0000135 with Wiutil\'s error, not again once linked',
      rp and rp['lines'] == ['env.MADEIRA_OPTIN_DLLS = msi,mspatcha,odbccp32,sxs,rstrtmgr'] and rp.get('noRetry') is True
      and rp['all'] == [{'has': ['[dll-missing]', 'Msi.dll', 'status=c0000135']}, {'has': ['[guest-log]', 'Failed to initialize Wiutil']}]
      and rp['none'] == [{'has': ['MADEIRA_OPTIN_DLLS: msi.dll -> msi-optin.dll']}])
check('its fixture proves it', '"paradox-launcher-installer-msi"' in (root / 'tests/fixtures/autotune/paradox-launcher-wiutil-qzb4qb-2026-11-08.expect').read_text())
check('RecommendationsPolicy lets a downloaded list name the new libraries and combase',
      '["msvcp_win", "bluetoothapis", "gameinput", "ntdsapi", "mfplay", "avicap32", "coremessaging", "combase"].contains($0)' in policy
      and 'or msvcp_win, bluetoothapis, gameinput, ntdsapi, mfplay, avicap32, coremessaging, combase, or dxcompiler, mscms, or sapi, or windows.gaming.ui.gamebar")' in policy)
check('SAPI builds as an optional 64-bit DLL and may be named by a recommendation',
      'sapi' in names and '$0 == "sapi"' in policy)
check('SAPI links in the registered Speech/Common path and skips the flat farm',
      'madeira_link_sapi_optin(fm, sys32Dir, sapiSource, wantSAPI)' in blk
      and 'if ([name isEqualToString:@"sapi"]) continue;' in blk)
sapi = rules_by_id.get('pentiment-speech-sapi-optin')
check('Pentiment has a scoped SAPI rule with a matching real log',
      sapi and sapi['lines'] == ['env.MADEIRA_OPTIN_DLLS = sapi']
      and 'pentiment-speech-sapi-optin' in (root / 'tests/fixtures/autotune/pentiment-speech-missing-sapi-2026-12-02.expect').read_text())

if sys.platform == 'darwin' and shutil.which('clang'):
    function = re.search(r'static BOOL madeira_link_sapi_optin\(.*?\n\}', bridge, re.S)
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'sapi-path'
        harness = '#import <Foundation/Foundation.h>\n' + function.group() + r'''
int main(int argc, char **argv)
{
    @autoreleasepool {
        NSFileManager *fm = NSFileManager.defaultManager;
        NSString *root = [NSString stringWithUTF8String:argv[1]];
        NSString *sys = [root stringByAppendingPathComponent:@"system32"];
        NSString *src = [root stringByAppendingPathComponent:@"New.app/arm64ec-windows/sapi-optin.dll"];
        NSString *old = [root stringByAppendingPathComponent:@"Old.app/arm64ec-windows/sapi-optin.dll"];
        NSString *dst = [sys stringByAppendingPathComponent:@"Speech/Common/sapi.dll"];
        NSData *file = [@"payload" dataUsingEncoding:NSUTF8StringEncoding];
        [fm createDirectoryAtPath:src.stringByDeletingLastPathComponent withIntermediateDirectories:YES attributes:nil error:nil];
        if (![file writeToFile:src atomically:YES]) return 1;
        if (madeira_link_sapi_optin(fm, sys, src, NO) || [fm fileExistsAtPath:sys]) return 2;
        if (!madeira_link_sapi_optin(fm, sys, src, YES) ||
            ![[fm destinationOfSymbolicLinkAtPath:dst error:nil] isEqualToString:src]) return 3;
        if (madeira_link_sapi_optin(fm, sys, src, NO) || [fm destinationOfSymbolicLinkAtPath:dst error:nil]) return 4;
        if (![file writeToFile:dst atomically:YES]) return 5;
        if (madeira_link_sapi_optin(fm, sys, src, YES) || madeira_link_sapi_optin(fm, sys, src, NO) ||
            [fm destinationOfSymbolicLinkAtPath:dst error:nil] ||
            ![[NSData dataWithContentsOfFile:dst] isEqualToData:file]) return 6;
        if (![fm removeItemAtPath:dst error:nil] ||
            ![fm createSymbolicLinkAtPath:dst withDestinationPath:@"user-library.dll" error:nil]) return 7;
        if (madeira_link_sapi_optin(fm, sys, src, YES) || madeira_link_sapi_optin(fm, sys, src, NO) ||
            ![[fm destinationOfSymbolicLinkAtPath:dst error:nil] isEqualToString:@"user-library.dll"]) return 8;
        if (![fm removeItemAtPath:dst error:nil] ||
            ![fm createSymbolicLinkAtPath:dst withDestinationPath:old error:nil]) return 9;
        if (!madeira_link_sapi_optin(fm, sys, src, YES) ||
            ![[fm destinationOfSymbolicLinkAtPath:dst error:nil] isEqualToString:src]) return 10;
    }
    return 0;
}
'''
        b = subprocess.run(['clang', '-fobjc-arc', '-x', 'objective-c', '-', '-framework', 'Foundation', '-o', str(exe)],
                           input=harness, capture_output=True, text=True)
        check('the production SAPI link helper compiles on macOS', b.returncode == 0)
        if b.returncode:
            print(b.stderr[-1800:])
        else:
            result = subprocess.run([str(exe), tmp], capture_output=True, text=True)
            check('SAPI opt-in installs and removes its own link but preserves user files and links', result.returncode == 0)
            if result.returncode:
                print('     link harness exit status', result.returncode)
# the catalog note names them
check('the catalog note names the libraries and combase', 'msvcp_win (DRAGON BALL FighterZ' in gen and 'combase is the second name BCD ships for every game' in gen)
wf = (root / '.github/workflows/build-ipa.yml').read_text()
check('CI runs this check', 'python3 tests/host/check-optin-dlls.py' in wf)
print('PASS: opt-in DLLs' if ok else 'FAILED: opt-in DLLs')
sys.exit(0 if ok else 1)
