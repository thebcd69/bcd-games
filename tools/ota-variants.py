#!/usr/bin/env python3
"""Package BCD and render its private OTA publication."""
import argparse
from datetime import datetime, timedelta
from email.message import EmailMessage
import html
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import smtplib
import ssl
import subprocess
from urllib.parse import quote


IPA_PREFIX = "BCD"
APP_NAME = "Madeira"
BUNDLE_ID = "com.thebcd69.bcd"


def set_signing_id(plist_path, identifier):
    """Keep the private signed app and the tasks it registers in the same namespace."""
    path = Path(plist_path)
    data = path.read_bytes()
    info = plistlib.loads(data)
    previous = info["CFBundleIdentifier"]
    if previous == identifier:
        return
    key = "BGTaskSchedulerPermittedIdentifiers"
    if key in info:
        tasks = info[key]
        if not isinstance(tasks, list) or any(
            not isinstance(task, str) or not task.startswith(previous + ".") for task in tasks
        ):
            raise ValueError("Unexpected background task identifier in the unsigned bundle")
        info[key] = [identifier + task[len(previous):] for task in tasks]
    info["CFBundleIdentifier"] = identifier
    fmt = plistlib.FMT_BINARY if data.startswith(b"bplist") else plistlib.FMT_XML
    path.write_bytes(plistlib.dumps(info, fmt=fmt, sort_keys=False))


def stage_app(source, output):
    source, output = Path(source), Path(output)
    with (source / "Info.plist").open("rb") as f:
        original = plistlib.load(f)
    if original["CFBundleIdentifier"] != BUNDLE_ID:
        raise ValueError("The archived app must carry the primary bundle identifier")
    root = output / "ipa-variants" / IPA_PREFIX
    if root.exists():
        shutil.rmtree(root)
    app = root / "Payload" / f"{APP_NAME}.app"
    shutil.copytree(source, app, symlinks=True)
    return app


# Sideloaders sign with the provisioning profile's entitlements FILTERED BY THE APP'S
# OWN (SideStore/AltStore's AltSign: "Original app does not have this entitlement, so
# don't give it to resigned app"). An IPA without a signature carries no entitlements,
# so the Increased Memory Limit and Extended Virtual Addressing that GetMoreRam enables
# on the App ID were dropped for testers (owner, 2026-10-18), while upstream's 0.1.3,
# signed in Xcode, carried them. An ad-hoc signature (no certificate, no team) carries
# them and names no one. The owner's OTA signing re-signs everything with the profile.
APP = Path(__file__).resolve().parents[1] / "app"
SIDELOAD_ENTITLEMENTS = APP / "Madeira" / "Sideload.entitlements"
EXTENSION_ENTITLEMENTS = {"MadeiraMemoryHost.appex": APP / "MadeiraMemoryHost" / "MemoryHost.entitlements",
                          "MadeiraJITHelper.appex": APP / "MadeiraJITHelper" / "JITHelper.entitlements"}


def fakesign(app, entitlements=SIDELOAD_ENTITLEMENTS):
    app = Path(app)

    def sign(path, ents=None):
        command = ["codesign", "--force", "--sign", "-", "--timestamp=none"]
        if ents:
            command += ["--generate-entitlement-der", "--entitlements", str(ents)]
        subprocess.run(command + [str(path)], check=True, capture_output=True)

    # Inside out: a bundle's seal covers its nested code, so that is signed first.
    nested = [p for folder in ("Frameworks", "PlugIns", "Extensions") if (app / folder).is_dir()
              for p in (app / folder).iterdir() if p.suffix in (".framework", ".appex", ".dylib")]
    for path in sorted(nested, key=lambda p: len(p.parts), reverse=True):
        sign(path, EXTENSION_ENTITLEMENTS.get(path.name))
    sign(app, entitlements)


def package(source, output, build):
    output = Path(output).resolve()
    app = stage_app(source, output)
    fakesign(app)
    target = output / f"{IPA_PREFIX}-0.1.{build}-unsigned.ipa"
    # Exclude ._ AppleDouble files for macOS extended attributes from the signed bundle.
    subprocess.run(["ditto", "-c", "-k", "--norsrc", "--noextattr", "--noqtn", "--noacl",
                    "--keepParent", "Payload", str(target)], cwd=app.parent.parent, check=True)
    print(f"Packaged {IPA_PREFIX} 0.1.{build}")


def build_version(key):
    # Current BCD objects plus legacy Madeira/Madeira2 objects all age out with the rest of their build.
    patterns = (r"ota/(?:BCD|Madeira2?)-([0-9]+(?:\.[0-9]+)+)\.ipa",
                r"ota/manifest(?:-Madeira2)?-([0-9]+(?:\.[0-9]+)+)\.plist",
                r"kurulum(?:-(?:BCD|Madeira2?))?-([0-9]+(?:\.[0-9]+)+)\.html")
    for pattern in patterns:
        match = re.fullmatch(pattern, key)
        if match:
            return match[1]
    return None


def prune_plan(listing, reserve, budget, keep, current):
    objects = {}
    for line in listing.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[2].isdigit():
            objects[parts[3]] = int(parts[2])
    groups = {}
    for key in objects:
        version = build_version(key)
        if version:
            groups.setdefault(version, []).append(key)
    total, builds = sum(objects.values()), len(groups)
    if reserve:
        # Reserve the new BCD IPA and metadata, accounting for a retry of the same build.
        total -= objects.get(f"ota/{IPA_PREFIX}-{current}.ipa", 0)
        total += reserve
        if current not in groups:
            builds += 1
    delete = []
    for version in sorted(groups, key=lambda v: tuple(map(int, v.split(".")))):
        if version == current:
            continue
        if builds <= keep and total <= budget:
            break
        delete.extend(groups[version])
        total -= sum(objects[key] for key in groups[version])
        builds -= 1
    return dict(delete=delete, used=total, limit=budget, builds=builds)


def publication(version, build):
    now = datetime.now().astimezone()   # the Mac's own time zone
    return dict(version=version, build=str(build), created=now.strftime("%Y-%m-%d %H:%M %Z"),
                until=(now + timedelta(days=7)).strftime("%Y-%m-%d %H:%M %Z"),
                bundle_id=BUNDLE_ID)


def install_page(data):
    version, build = html.escape(data["version"]), html.escape(data["build"])
    install = "itms-services://?action=download-manifest&url=" + quote(data["manifest_url"], safe="")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>BCD {version}</title><style>'
            'body{font-family:-apple-system,system-ui,sans-serif;background:#111;color:#eee;'
            'display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0;padding:16px}'
            '.c{text-align:center;max-width:420px}section{margin:24px 0}'
            'a.b{display:inline-block;padding:14px 28px;border-radius:12px;background:#0a84ff;'
            'color:#fff;text-decoration:none;font-size:18px;font-weight:600}p{color:#aaa;font-size:14px}'
            f'</style></head><body><div class="c"><h1>BCD {version}</h1>'
            f'<p>Build {build} &middot; {html.escape(data["created"])}</p>'
            f'<section><a class="b" href="{html.escape(install)}">Install BCD</a></section>'
            f'<p>Tap it, then confirm "Install". This link works until {html.escape(data["until"])}.</p>'
            '</div></body></html>')


def render(data, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    version = data["version"]
    item = dict(assets=[dict(kind="software-package", url=data["ipa_url"])],
                metadata={"bundle-identifier": data["bundle_id"], "bundle-version": version,
                          "kind": "software", "title": f"BCD {version}"})
    with (directory / f"manifest-{version}.plist").open("wb") as f:
        plistlib.dump(dict(items=[item]), f)
    page = install_page(data)
    (directory / f"kurulum-{IPA_PREFIX}-{version}.html").write_text(page)
    (directory / f"kurulum-{version}.html").write_text(page)


# The signed .ipa links under the install buttons (owner, 2026-10-17, for testers who re-sign).
# Off since the same day (owner: leave these parts out of the mail for now, maybe later).
MAIL_IPA_LINKS = False


def email_message(data, sender, recipient):
    message = EmailMessage()
    message["Subject"] = f'BCD {data["version"]} is ready to install'
    message["From"], message["To"] = sender, recipient
    message.set_content(f'BCD {data["version"]} (build {data["build"]}) is signed.\n\n'
                        f'BCD install page:\n{data["page_url"]}\n\n'
                        f'Open it on the iPhone and tap Install. This link works until {data["until"]}.\n'
                        + (f'\nBCD .ipa (direct download):\n{data["ipa_url"]}\n' if MAIL_IPA_LINKS else ''))
    button = (f'<p><a href="{html.escape(data["page_url"])}" style="display:inline-block;'
              'padding:12px 24px;border-radius:10px;background:#0a84ff;color:#fff;'
              'text-decoration:none;font-weight:600">Install BCD</a></p>')
    download = f'<p><a href="{html.escape(data["ipa_url"])}">Download the BCD .ipa</a></p>'
    message.add_alternative(f'<p>BCD <b>{html.escape(data["version"])}</b> '
                            f'(build {html.escape(data["build"])}) is signed.</p>{button}'
                            '<p style="color:#888">On the page that opens, tap Install. '
                            f'This link works until {html.escape(data["until"])}.</p>'
                            + ('<p style="color:#888">The signed .ipa itself (direct download):</p>'
                               f'{download}' if MAIL_IPA_LINKS else ''), subtype="html")
    return message


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("package")
    p.add_argument("source"); p.add_argument("output"); p.add_argument("build", type=int)
    p = commands.add_parser("set-signing-id")
    p.add_argument("plist"); p.add_argument("identifier")
    p = commands.add_parser("prune")
    p.add_argument("reserve", type=int); p.add_argument("budget", type=float)
    p.add_argument("keep", type=int); p.add_argument("current"); p.add_argument("listing")
    p = commands.add_parser("init")
    p.add_argument("path"); p.add_argument("version"); p.add_argument("build")
    p = commands.add_parser("links")
    p.add_argument("path")
    p = commands.add_parser("render")
    p.add_argument("path"); p.add_argument("directory")
    p = commands.add_parser("mail"); p.add_argument("path")
    args = parser.parse_args()
    if args.command == "package":
        package(args.source, args.output, args.build)
    elif args.command == "set-signing-id":
        set_signing_id(args.plist, args.identifier)
    elif args.command == "prune":
        print(json.dumps(prune_plan(Path(args.listing).read_text(), args.reserve,
                                    int(args.budget * 1e9), args.keep, args.current)))
    elif args.command == "init":
        Path(args.path).write_text(json.dumps(publication(args.version, args.build)))
    else:
        data = json.loads(Path(args.path).read_text())
        if args.command == "links":
            data["bundle_id"] = os.environ["OTA_BUNDLE_ID"]
            for field in ("ipa_url", "manifest_url", "page_url"):
                data[field] = os.environ["OTA_" + field.upper()]
            Path(args.path).write_text(json.dumps(data))
        elif args.command == "render":
            render(data, args.directory)
        elif args.command == "mail":
            message = email_message(data, os.environ["OTA_MAIL_USER"], os.environ["OTA_MAIL_TO"])
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=60) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(os.environ["OTA_MAIL_USER"], os.environ["OTA_MAIL_APP_PASSWORD"])
                smtp.send_message(message)


if __name__ == "__main__":
    main()
