#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check the signed catalog, real Swift matching, application and reset for both builds."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile

from prepare import ROOT, require

APP = ROOT / 'app/Madeira'
SOURCES = ('GameRecommendations', 'GameRecommendationsList', 'GameRecommendationsSource',
           'GameRecommendationsApply')


def catalog_source():
    # Keep every production initializer unchanged, just split the Swift
    # inference problem into blocks so a host check can run on a busy Mac.
    data = (APP / 'ConfigCatalog.generated.swift').read_text()
    header, items = data.split('static let generated: [ConfigOption] = [\n')
    lines = items.split('    ]\n}', 1)[0].splitlines(keepends=True)
    require(len(lines) == data.count('        ConfigOption(') and len(lines) > 0 and
            all(line.startswith('        ConfigOption(') for line in lines), 'Review config table')
    grouped = [''.join(lines[n:n + 32]) for n in range(0, len(lines), 32)]
    return (header + 'static let generated: [ConfigOption] = {\nvar records = [ConfigOption]()\n'
            + ''.join('records.append(contentsOf: [\n' + part + '])\n' for part in grouped)
            + 'return records\n}()\n}\n')


def fixture():
    # Use the standard host test's in-memory Library/Prefs and file system
    # fixture. Stable hashing, file writes and parsing come from the app.
    source = (ROOT / 'tests/host/check-game-recommendations.py').read_text()
    profiles = (APP / 'GameProfiles.swift').read_text()
    env = dict(files=(APP / 'GameFiles.swift').read_text(), profiles=profiles)
    exec(source[source.index('def block('):source.index('\n\n# The lists,')], env)
    exec(source[source.index('stable_hash = block('):source.index("main = r'''import Foundation")], env)
    url = env['block'](profiles, '    var url: URL? {', '\n    }\n')
    require('GameProfile.directory?.appendingPathComponent' in url, 'Review the shared config root')
    stubs = env['stubs']
    old = env['block'](stubs, '    var url: URL? {', '\n    }\n')
    return stubs.replace(old, '''    static var directory: URL? {
        URL(fileURLWithPath: ProcessInfo.processInfo.environment["MADEIRA_TEST_CONFIGS"]!, isDirectory: true)
    }
''' + url)


SWIFT = r'''import Foundation
// One memory-backed defaults domain per process. CFPreferences on
// macOS may otherwise reuse the first simulated device's install marks.
final class UserDefaults {
    static let standard = UserDefaults()
    var storage = [String:Any]()
    func set(_ value: Any?, forKey key: String) { storage[key] = value }
    func dictionary(forKey key: String) -> [String:Any]? { storage[key] as? [String:Any] }
    func stringArray(forKey key: String) -> [String]? { storage[key] as? [String] }
    func double(forKey key: String) -> Double { storage[key] as? Double ?? 0 }
}

typealias R = GameRecommendations
typealias Store = RecommendationsStore
let input = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let list = input.appendingPathComponent("recommendations.json")
let work = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let build = Int(CommandLine.arguments[3])!
R.deviceRAMBytes = UInt64(CommandLine.arguments[4])! << 30
Store.build = build
Store.builtInURL = list
Store.directory = work.appendingPathComponent("recs", isDirectory: true)
let raw = try Data(contentsOf: list)
let sig = try Data(contentsOf: list.appendingPathExtension("sig"))
let signature = RecommendationsSignature.signature(fromFile: sig)!
let document = try Store.check(json: raw, signature: signature)
let shipped = Store.builtInFile()!.list(build: build, origin: .builtIn)
let verified = document.list(build: build, origin: .builtIn)
func expect(_ ok: Bool, _ why: String) {
    if !ok { FileHandle.standardError.write(Data(("Failed: " + why + "\n").utf8)); exit(1) }
}
R.install(shipped)
let paths = try JSONSerialization.jsonObject(with: Data(contentsOf: work.appendingPathComponent("cases.json"))) as! [[String:Any]]
var seen = Set<String>()
var errors = [String]()
var results = [[String:Any]]()
for row in paths {
    let id = row["id"] as! String, path = row["path"] as! String
    var entry = LibraryEntry(title: id, windowsPath: path, steamAppID: row["app"] as? Int)
    guard let rec = R.recommendation(for: entry), rec.id == id else {
        let actual = R.recommendation(for: entry)?.id ?? "-"
        errors.append("\(id) matched \(actual) at \(path)")
        continue
    }
    if !seen.insert(id).inserted { continue }
    let profile = GameProfile(windowsPath: path)
    let original = rec.fileText
    let ok = R.prepare(&entry, new: true)
    expect(ok && profile.text == original && R.followsList(windowsPath: path) == true, "prepare \(id)")
    let fields: (LibraryEntry) -> [String] = { x in
        [String(LibraryPrefs.avx(path)), String(LibraryPrefs.nvidia(path)), String(LibraryPrefs.wineVCRT(path)),
         String(describing: x.fastSync), String(describing: x.semaphoreFastPath), String(x.fpsMode), x.resolution, x.display ?? ""]
    }
    let before = fields(entry)
    let expected = [String(rec.avx ?? false), String(rec.nvidia ?? false), String(rec.wineVCRT ?? false),
                    String(describing: rec.fastSync), String(describing: rec.semaphoreFastPath),
                    String(rec.fpsMode ?? 1), rec.resolution == GameRecommendation.screen720 ? "1568x720" : (rec.resolution ?? "1408x648"),
                    rec.display == "fit" ? "" : (rec.display ?? "")]
    expect(before == expected, "\(id) switches \(before) expected \(expected)")
    R.install(verified)
    expect(R.recommendation(for: entry)?.fileText == original && !R.prepare(&entry), "re-read \(id)")
    let own = original + "# hand-edited\nvram-mb = 4096\n"
    profile.text = own
    entry.config = "pool-low = 1"
    R.install(shipped)
    expect(!R.prepare(&entry) && profile.text == own && R.followsList(windowsPath: path) == false, "keep changes \(id)")
    expect(R.reset(&entry)?.id == id && profile.text == original && entry.config == nil && fields(entry) == before,
           "reset \(id)")
    results.append(["id":id, "cfg":profile.text, "map":GameProfile.parse(profile.text), "fields":before,
                    "file":profile.url!.lastPathComponent, "version":rec.version])
}
let missing = Set(document.rules.filter{$0.applies(build:build)}.map(\.id)).subtracting(seen)
if !errors.isEmpty { for err in errors.prefix(20) { print("Route: " + err) } }
expect(missing.isEmpty, "missing " + missing.sorted().joined(separator: ","))
expect(errors.isEmpty, "unmatched \(errors.count) of \(paths.count)")
let data = try JSONSerialization.data(withJSONObject: results, options:[.sortedKeys])
try data.write(to: work.appendingPathComponent("reports.json"), options:.atomic)
print("PASS \(seen.count) recommendation rules, \(paths.count) path matches, \(R.deviceRAMBytes >> 30) GB, signed policy, custom edits, resets")
'''


def cases(rules, drive):
    paths = []
    steam = r'C:\Games\Steam\steamapps\common'
    for i, rule in enumerate(rules):
        def add(path, **values):
            paths.append(dict(id=rule['id'], path=path, **values))
        match = rule.get('match')
        if not match:
            require(rule['id'] == 'standard', 'Unexpected default')
            add(r'C:\Games\case\unknown-bcd-app.exe')
            continue
        for app in match.get('steamAppIDs', []):
            add(steam + '\\BCD-' + str(app), app=app)
        for folder in match.get('steamFolders', []):
            add(steam + '\\' + folder)
        for j, program in enumerate(match.get('programs', [])):
            name = f'BCD-case-{i}-{j}'
            for store in ([program['steam']] if 'steam' in program else [False, True]):
                parent = (steam if store else r'C:\Local') + '\\' + name
                if 'beside' in program:
                    other = program['beside']
                    require('/' not in other and '\\' not in other and other not in ('', '.', '..'), 'Bad test file')
                    file = drive.joinpath(*parent.split('\\')[1:], other)
                    require(drive in file.resolve().parents, 'Check drive')
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.touch()
                # A bare Game.exe or fm.exe without an AppID/known folder
                # cannot distinguish identical selectors. Keep first-match
                # priority and check the specific rule's real Steam routes too.
                candidates = [r['id'] for r in rules if any(
                    p['name'].lower() == program['name'].lower() and p.get('steam', store) == store and
                    ('beside' not in p or p['beside'].lower() == program.get('beside', '').lower()) and
                    ('notBeside' not in p or p['notBeside'].lower() != program.get('beside', '').lower())
                    for p in r.get('match', {}).get('programs', []))]
                require(rule['id'] in candidates, 'Invalid matcher ' + rule['id'])
                paths.append(dict(id=candidates[0], path=parent + '\\' + program['name'], candidates=candidates))
    return paths


def environment_contract(folder, reports):
    """Check the actual two configuration passes against all active keys."""
    data = (APP / 'WineProcessBridge.m').read_text()
    start = data.index('static int madeira_env_is_locked(')
    stop = data.index('static int madeira_cfg_off_word(', start)
    source = data[start:stop]
    require(data.count('madeira_env_is_locked(k.UTF8String)') == 2, 'Review environment processing order')
    env = {m.group(1) for report in reports for m in
           re.finditer(r'(?m)^\s*env\.([a-zA-Z0-9_]+)\s*=', report['cfg'])}
    catalog = set(re.findall(r'ConfigOption\(key: "env\.([^"]+)"', catalog_source()))
    require(env and catalog, 'Missing configuration coverage')
    managed = {'DXMT_IOS_CACHE_DIR', 'MADEIRA_ARGS', 'MADEIRA_CFG_GAME', 'MADEIRA_DOCK_SESSION',
               'MADEIRA_DOCS_DIR', 'MADEIRA_ENV_LOCKED', 'MADEIRA_EXE', 'MADEIRA_STEAM_DESKTOP_SESSION',
               'MADEIRA_SWAP_FILE'}
    arch = {'MADEIRA_WIN64_FRESH', 'MADEIRA_USE_ARM64EC'}
    names = sorted(catalog | env)
    require(not (managed & env), 'Recommendation unexpectedly sets an internal key')
    fixture = folder / 'locks.c'
    program = folder / 'locks'
    fixture.write_text('''#include <string.h>
#include <stdlib.h>
#include <stdio.h>
#define BCD_DUAL_WINE 1
static int mode;
static int bcd_wine_is_experimental(void) { return mode != 0; }
static int bcd_wine_is_lab(void) { return mode == 2; }
''' + source + '''
int main(int argc, char **argv)
{
    unsetenv("MADEIRA_ENV_LOCKED");
    for (mode = 0; mode <= 2; ++mode)
        for (int i = 1; i < argc; ++i)
        {
            int locked = madeira_env_is_locked(argv[i]);
            if (!!locked != !!bcd_wine_manages_environment(argv[i])) return 1;
            if (locked) printf("%d %s\\n", mode, argv[i]);
        }
    return 0;
}
''')
    subprocess.run(['xcrun', 'clang', '-Werror', fixture, '-o', program], check=True)
    actual = set(subprocess.check_output([program, *names], text=True).splitlines())
    expected = {f'1 {k}' for k in managed} | {f'2 {k}' for k in managed | arch}
    require(actual == expected, 'Check applicability of environment controls: ' + str(actual ^ expected))
    print(f'PASS {len(env)} recommended environment keys, {len(catalog)} catalog keys, '
          f'{len(managed)} managed values and {len(arch)} lab-only locks')


def run(build, root, out):
    doc = json.loads((root / 'recommendations.json').read_text())
    rules = [r for r in doc['rules'] if r.get('minBuild', 0) <= build]
    with tempfile.TemporaryDirectory(prefix='bcd-rc2-rules-') as folder:
        base = Path(folder).resolve()
        (base / 'Stubs.swift').write_text(fixture() + '\n' + catalog_source())
        (base / 'main.swift').write_text(SWIFT)
        results = {}
        for mode, flags in [('stock', []), ('dual', ['-D', 'BCD_DUAL_WINE'])]:
            program = base / ('RecCheck-' + base.name + '-' + mode)
            subprocess.run(['xcrun', 'swiftc', '-j1', '-disable-batch-mode', *flags,
                            *[APP / (s + '.swift') for s in SOURCES],
                            base / 'Stubs.swift', base / 'main.swift', '-o', program], check=True)
            for ram in (8, 12):
                target = base / f'{mode}-{ram}'
                for name in ('recs', 'drive', 'prefs', 'configs'):
                    (target / name).mkdir(parents=True)
                rows = cases(rules, target / 'drive')
                (target / 'cases.json').write_text(json.dumps(rows))
                if out:
                    out.mkdir(exist_ok=True, parents=True)
                    (out / 'cases.json').write_text(json.dumps(rows, indent=2))
                env = dict(os.environ, MADEIRA_TEST_DRIVE=str(target / 'drive'), MADEIRA_TEST_CONFIGS=str(target / 'configs'),
                           CFFIXED_USER_HOME=str(target / 'prefs'), HOME=str(target / 'prefs'))
                subprocess.run([program, root, target, str(build), str(ram)], check=True, env=env)
                raw = (target / 'reports.json').read_bytes()
                results[mode, ram] = raw
                if out:
                    (out / (target.name + '.json')).write_bytes(raw)
                print(mode, ram, hashlib.sha256(raw).hexdigest()[:16],
                      'shared selectors:', sum(len(r.get('candidates', [])) > 1 for r in rows))
        for ram in (8, 12):
            require(results['stock', ram] == results['dual', ram], 'Runtime-specific recommendation change')
        small, normal = [json.loads(results['dual', ram]) for ram in (8, 12)]
        require(len(small) == len(normal) == len(rules), 'Not every profile was exercised')
        changed = {s['id'] for s, n in zip(small, normal) if s['cfg'] != n['cfg']}
        expected = {r['id'] for r in rules if any(isinstance(line, str) or
                    line.get('minBuild', 0) <= build <= line.get('maxBuild', build) for line in r.get('smallRAMConfig', []))}
        require(changed == expected, 'RAM-specific rule set differs')
        environment_contract(base, small + normal)
        print('PASS identical recommendation output and filenames. Low-memory changes:', len(changed))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=int, required=True)
    parser.add_argument('--catalog', type=Path, default=ROOT / 'recommended')
    parser.add_argument('--out', type=Path)
    options = parser.parse_args()
    run(options.build, options.catalog.resolve(), options.out)
