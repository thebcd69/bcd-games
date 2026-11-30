#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Every DLL a game list or an auto-tune rule names in env.MADEIRA_OPTIN_DLLS ships as <name>-optin.dll (round 624, agent E2 S3).

tools/build-wine-extra-dlls.sh builds the opt-in DLLs in a CI step that may fail without failing the build (continue-on-error);
a DLL that did not build leaves a list line that does nothing on the phone, which only the next log would show (the bridge then
logs "MADEIRA_OPTIN_DLLS lists <name>, which this build does not ship"). Glyphica's kernelbase-optin.dll (build 624) is the newest.

  check-optin-dlls-shipped.py DIR [RECOMMENDATIONS.json] [AUTOTUNE_RULES.py]
      DIR: the arm64ec-windows folder the IPA packs. Exit 1 naming each missing file and who wants it.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINE = re.compile(r'env\.MADEIRA_OPTIN_DLLS\s*=\s*(.+)$')
# OpenGL: a game whose gl-backend key is on runs the opt-in opengl32.dll (WineProcessBridge.m adds opengl32 to the opt-in list for it), so a list
# line or a rule line `gl-backend = zink` or `= gles` wants opengl32-optin.dll too.
GL_LINE = re.compile(r'gl-backend\s*=\s*(zink|gles)\s*$', re.I)
# Round 630 (agent G2 S18): a name the app provides as a link to a DLL BCD already ships, not as <name>-optin.dll
# (WineProcessBridge.m: a game that lists dbgcore gets dbgcore.dll -> arm64ec-windows/dbghelp.dll). For these the shipped
# target is what must be in DIR.
LINKED = {'dbgcore': 'dbghelp.dll', 'msiexec-dual': 'msiexec-dual.exe'}
# M1-S10 (build 708): icuin.dll, which BCD builds, imports icuuc.dll (Qt6Core.dll imports both, and Windows' own pair is the same); a list or rule that names
# icuin without icuuc still needs both files in DIR, whether or not the app also links icuuc for it (WineProcessBridge.m: icuin brings icuuc, as evr brings dxva2).
IMPLIES = {'icuin': ('icuuc',)}


def wanted(recs_path, rules_path):
    names = {}

    def add(line, who):
        if GL_LINE.match(line.strip()):
            names.setdefault('opengl32', set()).add(who)
        if line.strip() == 'env.MADEIRA_MSIEXEC_DUAL_ARCH = 1':
            for n in ('msiexec-dual', 'msi', 'mspatcha', 'odbccp32', 'sxs', 'rstrtmgr'):
                names.setdefault(n, set()).add(who)
        m = LINE.match(line.strip())
        if m:
            for n in re.split(r'[,; ]+', m.group(1).strip().lower()):
                if n.endswith('.dll'):
                    n = n[:-4]
                if n:
                    names.setdefault(n, set()).add(who)
                    for implied in IMPLIES.get(n, ()):
                        names.setdefault(implied, set()).add(who + ' (%s imports %s.dll)' % (n, implied))

    recs = json.loads(Path(recs_path).read_text())
    for r in recs['rules']:
        for c in (r.get('config') or []) + (r.get('smallRAMConfig') or []):
            add(c['line'] if isinstance(c, dict) else c, 'list ' + r['id'])
    spec = importlib.util.spec_from_file_location('autotune_rules', rules_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for r in mod.RULES:
        for line in r.get('lines', []):
            add(line, 'auto-tune rule ' + r['id'])
    return names


def shipped_as(name):
    """The file in DIR that provides an opt-in name: <name>-optin.dll, or the shipped DLL the app links it to."""
    return LINKED.get(name, name + '-optin.dll')


def missing(folder, names):
    have = {p.name.lower() for p in Path(folder).iterdir()} if Path(folder).is_dir() else set()
    return {n: who for n, who in names.items() if shipped_as(n).lower() not in have}


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    recs = sys.argv[2] if len(sys.argv) > 2 else ROOT / 'recommended/recommendations.json'
    rules = sys.argv[3] if len(sys.argv) > 3 else ROOT / 'build/tools/autotune_rules.py'
    names = wanted(recs, rules)
    gone = missing(sys.argv[1], names)
    for n, who in sorted(gone.items()):
        print('::error::%s is not in %s, but %s name %s in env.MADEIRA_OPTIN_DLLS (or, for opengl32, in gl-backend)' % (shipped_as(n), sys.argv[1], ', '.join(sorted(who)), n))
    if gone:
        sys.exit(1)
    print('opt-in DLLs: all %d named by the lists and auto-tune rules ship (%s)' % (len(names), ', '.join(sorted(names))))
