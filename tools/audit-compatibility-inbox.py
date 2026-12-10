#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Audit pending private Feedback compatibility reports and verify the signed catalog.

Modes:
  tools/audit-compatibility-inbox.py
      Scans ~/madeira-local/intake/feedback (or --feedback-dir) against
      recommended/compatibility.json, filters out already-published IDs,
      header/model mismatches, and exact duplicate submissions for the same
      (product, verdict, build, model, ios, timing), then prints the reviewed
      candidate list and the exact prepare-compatibility.py invocation.
  tools/audit-compatibility-inbox.py --verify-only
      CI / pre-release gate (touches only the repository): verifies the Ed25519
      signature on recommended/compatibility.json against the app's compiled-in
      public key, validates the JSON with BCD's own Swift parser, and confirms
      app/Madeira.xcodeproj/project.pbxproj bundles both files as resources.
"""

import argparse
import importlib.util
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "recommended" / "compatibility.json"
SIG = ROOT / "recommended" / "compatibility.json.sig"
PBX = ROOT / "app" / "Madeira.xcodeproj" / "project.pbxproj"
RECS = ROOT / "recommended" / "recommendations.json"
DEFAULT_FEEDBACK = Path.home() / "madeira-local" / "intake" / "feedback"
MARKER = "[compatibility-v1]\n"
MAX_BYTES = 512 * 1024

VALIDATOR = """
import Foundation
@main struct VerifyCompatibility {
    static func main() throws {
        let data = FileHandle.standardInput.readDataToEndOfFile()
        let catalog = try BCDCompatibilityCatalog.parse(data)
        print("ok swift parse revision=\\(catalog.revision) reports=\\(catalog.reports.count) documented=\\(catalog.documentedGames?.count ?? 0)")
    }
}
"""


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def report_signature(rep):
    return (
        rep["product"]["store"],
        rep["product"]["product"],
        rep["verdict"],
        rep["context"]["build"],
        rep["context"]["model"],
        rep["context"]["ios"],
        json.dumps(rep.get("timing"), sort_keys=True),
    )


def verify_repo_catalog():
    if not CATALOG.is_file() or not SIG.is_file():
        raise SystemExit("FAIL: recommended/compatibility.json or .sig is missing")
    data = CATALOG.read_bytes()
    if len(data) > MAX_BYTES:
        raise SystemExit(f"FAIL: compatibility.json exceeds {MAX_BYTES} bytes ({len(data)})")
    signing = load_module("bcd_sign", ROOT / "tools" / "publish-recommendations.py")
    trusted = signing.app_public_key()
    sig = signing.signature_from_file(SIG.read_bytes())
    if not sig or not signing.verify(trusted, data, sig):
        raise SystemExit("FAIL: recommended/compatibility.json.sig does not match BCD's app public key")
    print("ok Ed25519 signature verified against app public key")

    pbx_text = PBX.read_text(encoding="utf-8")
    for name in ("compatibility.json", "compatibility.json.sig"):
        if f"/* {name} in Resources */" not in pbx_text or f"path = ../recommended/{name};" not in pbx_text:
            raise SystemExit(f"FAIL: {name} is not bundled in app/Madeira.xcodeproj/project.pbxproj Resources")
    print("ok compatibility.json and compatibility.json.sig are bundled in project.pbxproj Resources")

    with tempfile.TemporaryDirectory(prefix="bcd-compat-verify-") as td:
        td = Path(td)
        src = td / "Verify.swift"
        src.write_text(VALIDATOR, encoding="utf-8")
        exe = td / "verify"
        subprocess.run(
            ["xcrun", "swiftc", "-O", ROOT / "app/Madeira/BCDCompatibilityCore.swift", src, "-o", exe],
            check=True,
        )
        res = subprocess.run([exe], input=data, capture_output=True)
        if res.returncode != 0:
            raise SystemExit(f"FAIL: BCDCompatibilityCatalog.parse rejected compatibility.json:\n{res.stderr.decode(errors='replace')}")
        print(res.stdout.decode(errors="replace").strip())


def load_titles():
    steam, epic, gog = {}, {}, {}
    if not RECS.is_file():
        return steam, epic, gog
    rec = json.loads(RECS.read_text(encoding="utf-8"))
    for rule in rec.get("rules", []):
        m = rule.get("match", {})
        title = rule.get("title", "")
        for sid in m.get("steamAppIDs", []):
            steam[str(sid)] = title
        for eid in m.get("epicItems", []) + m.get("epicAppNames", []) + m.get("epicCatalogItemIDs", []):
            epic[str(eid)] = title
        for gid in m.get("gogProductIDs", []):
            gog[str(gid)] = title
    return steam, epic, gog


def audit_inbox(feedback_dir, emit_paths=False):
    cur = json.loads(CATALOG.read_text(encoding="utf-8"))
    seen_ids = {r["id"] for r in cur.get("reports", [])}
    seen_sigs = {report_signature(r) for r in cur.get("reports", [])}
    steam, epic, gog = load_titles()

    accepted = []
    skipped = []
    if not feedback_dir.is_dir():
        raise SystemExit(f"Feedback directory not found: {feedback_dir}")

    # Deterministic chronological order (day dir, received timestamp, filename)
    candidates = []
    for path in sorted(feedback_dir.rglob("*.json")):
        try:
            raw = path.read_bytes()
            if len(raw) > 24 * 1024:
                continue
            txt = raw.decode("utf-8", errors="strict")
        except Exception:
            continue
        if "[compatibility-v1]" not in txt:
            continue
        try:
            env = json.loads(txt)
            body = env.get("text", "")
            if not body.startswith(MARKER) or len(body.encode("utf-8")) > 4000:
                skipped.append(("invalid-marker", path, None))
                continue
            rep = json.loads(body[len(MARKER):])
            candidates.append((env.get("received", ""), path, env, rep))
        except Exception as exc:
            skipped.append((f"parse-error:{exc}", path, None))

    candidates.sort(key=lambda item: (item[0], str(item[1])))
    for received, path, env, rep in candidates:
        rid = rep.get("id")
        if env.get("model") != rep.get("context", {}).get("model"):
            skipped.append(("header-model-mismatch", path, rep))
            continue
        if not rep.get("context", {}).get("model", "").startswith(("iPhone", "iPad")):
            skipped.append(("non-physical-device", path, rep))
            continue
        if rid in seen_ids:
            skipped.append(("already-published", path, rep))
            continue
        sig = report_signature(rep)
        if sig in seen_sigs:
            skipped.append(("duplicate-submission", path, rep))
            continue
        seen_ids.add(rid)
        seen_sigs.add(sig)
        accepted.append((received, path, rep))

    if emit_paths:
        for _, path, _ in accepted:
            print(str(path))
        return

    print(f"Current catalog: revision {cur['revision']} ({len(cur.get('reports', []))} reports, {len(cur.get('documentedGames', []))} documentedGames)")
    print(f"Pending new unique valid reports in {feedback_dir}: {len(accepted)} (skipped: {len(skipped)})")
    for idx, (received, path, rep) in enumerate(accepted, 1):
        prod = rep["product"]
        store, pid = prod["store"], prod["product"]
        title = steam.get(pid) if store == "steam" else (epic.get(pid) if store == "epic" else gog.get(pid))
        ctx = rep["context"]
        timing = rep.get("timing")
        fps = f"FPS={timing['averageFPS']:.1f}" if timing else "-"
        print(f"  {idx:2d}. {path.parent.name}/{path.name:11s} {store}.{pid:34s} | {(title or '?')[:30]:30s} | {rep['verdict']:6s} | b{ctx['build']} {ctx['model']:10s} iOS{ctx['ios']:6s} | {fps}")
    if skipped:
        print("Skipped:")
        for reason, path, _ in skipped:
            print(f"  - {reason}: {path.parent.name}/{path.name}")
    if accepted:
        next_rev = cur["revision"] + 1
        cmd = [
            "python3", "tools/prepare-compatibility.py",
            "--revision", str(next_rev),
            "--previous", "recommended/compatibility.json",
            "--out", f"/tmp/bcd-compat-rev{next_rev}",
            *[str(p) for _, p, _ in accepted],
        ]
        print("\nPrepare command:")
        print("  " + " ".join(shlex.quote(c) for c in cmd))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Verify signed repo catalog and Xcode bundling only")
    parser.add_argument("--feedback-dir", type=Path, default=DEFAULT_FEEDBACK)
    parser.add_argument("--emit-paths", action="store_true", help="Print only accepted feedback JSON paths, one per line")
    args = parser.parse_args()
    if args.verify_only:
        verify_repo_catalog()
    else:
        audit_inbox(args.feedback_dir, emit_paths=args.emit_paths)


if __name__ == "__main__":
    main()
