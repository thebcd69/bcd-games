#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Build a signed compatibility list from explicitly selected private Feedback files.

Each report is a Feedback JSON envelope (text field) or a compatibility message.
--previous carries the reports and documented games from an existing signed list.
--documented-games replaces the public README entries with the supplied JSON array.
Output goes to a new directory for the normal release workflow.
"""

import argparse
import importlib.util
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 512 * 1024
MARKER = "[compatibility-v1]\n"
VALIDATOR = """
import Foundation
@main struct CanonicalCompatibility {
    static func main() throws {
        let catalog = try BCDCompatibilityCatalog.parse(FileHandle.standardInput.readDataToEndOfFile())
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        FileHandle.standardOutput.write(try encoder.encode(catalog))
    }
}
"""


def bounded(path, limit):
    if path.stat().st_size > limit:
        raise ValueError(f"Input exceeds {limit} bytes: {path.name}")
    return path.read_bytes()


def selected_report(path):
    text = bounded(path, 24 * 1024).decode()
    envelope = None
    if not text.startswith(MARKER):
        envelope = json.loads(text)
        text = envelope["text"]
    if not text.startswith(MARKER) or len(text.encode()) > 4000:
        raise ValueError(f"Input is not a compatibility report: {path.name}")
    report = json.loads(text[len(MARKER):])
    if envelope is not None and envelope.get("model") != report["context"]["model"]:
        raise ValueError(f"Report model differs from the Feedback header: {path.name}")
    return report


def canonical_catalog(value):
    with tempfile.TemporaryDirectory(prefix="bcd-compatibility-") as folder:
        folder = Path(folder)
        script = folder / "Validate.swift"
        script.write_text(VALIDATOR)
        exe = folder / "validate"
        subprocess.run(["xcrun", "swiftc", "-O", ROOT / "app/Madeira/BCDCompatibilityCore.swift",
                        script, "-o", exe], check=True)
        result = subprocess.run([exe], input=json.dumps(value, allow_nan=False).encode(),
                                capture_output=True, check=False)
        if result.returncode:
            raise ValueError("The reviewed list failed BCD's own format check.")
        return result.stdout + b"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New directory for compatibility.json and its signature")
    parser.add_argument("--previous", type=Path, help="Carry forward an already signed compatibility.json")
    parser.add_argument("--documented-games", type=Path, help="JSON array of reviewed public README entries")
    parser.add_argument("report", type=Path, nargs="*")
    args = parser.parse_args()

    spec = importlib.util.spec_from_file_location("bcd_sign", ROOT / "tools/publish-recommendations.py")
    signing = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(signing)
    trusted = signing.app_public_key()
    previous = []
    documented = None
    if args.previous:
        data = bounded(args.previous, MAX_BYTES)
        sig = signing.signature_from_file(bounded(args.previous.with_suffix(".json.sig"), 256))
        if not sig or not signing.verify(trusted, data, sig):
            parser.error("The previous list's signature is invalid.")
        prior = json.loads(data)
        if prior["revision"] >= args.revision:
            parser.error("Use a revision newer than the previous list.")
        previous = prior["reports"]
        documented = prior.get("documentedGames")
    try:
        if args.documented_games:
            documented = json.loads(bounded(args.documented_games, MAX_BYTES))
            if not isinstance(documented, list):
                raise ValueError("The documented games file must contain a JSON array.")
        selected = [selected_report(path) for path in args.report]
        by_id = {report["id"]: report for report in previous}
        for report in selected:
            if report["id"] in by_id and report != by_id[report["id"]]:
                raise ValueError("Two different reports have the same ID.")
            by_id[report["id"]] = report
        catalog = {"schema": "bcd.compatibility.v1", "revision": args.revision, "reports": list(by_id.values())}
        if documented is not None:
            catalog["documentedGames"] = documented
        data = canonical_catalog(catalog)
    except (KeyError, TypeError, ValueError) as error:
        parser.error(str(error))

    seed = signing.load_key(signing.KEY)
    if signing.public_key(seed) != trusted:
        parser.error("The key is not the one trusted by the app.")
    signature = signing.sign(seed, data)
    assert signing.verify(trusted, data, signature)
    args.out.mkdir(parents=True, mode=0o700)
    (args.out / "compatibility.json").write_bytes(data)
    (args.out / "compatibility.json.sig").write_bytes(signing.signature_file(signature))
    print(f"Prepared signed compatibility revision {args.revision} with {len(by_id)} reports.")


if __name__ == "__main__":
    main()
