#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Compare the actual Wine registry writers. No games or live prefixes."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PORT = ROOT / "build/wine12"
FILE = Path("server/registry.c")


def function(text, name):
    start = re.search(r"^(?:static )?(?:int|unsigned int|void) " + name + r"\(", text, re.M).start()
    return text[start:text.index("\n}", start) + 2] + "\n"


def generate(old, new):
    # Exercise the same escaping and size accounting as BCD's wineserver.
    unicode = (ROOT / "build/wineserver/unicode_ios.c").read_text()
    # dump_strW indexes a fixed array of 32 escapes. It is not a C string.
    source = """#pragma clang diagnostic push
#if __has_warning("-Wunterminated-string-initialization")
#pragma clang diagnostic ignored "-Wunterminated-string-initialization"
#endif
"""
    source += function(unicode, "dump_strW")
    source += "#pragma clang diagnostic pop\n" + function(old, "dump_path")
    for name in ("dump_value", "save_subkeys", "save_all_subkeys", "save_branch"):
        code = function(old, name)
        source += re.sub(r"\b(dump_value|save_subkeys|save_all_subkeys|save_branch)\b",
                         r"old_\1", code)
    source += re.search(r"^#define BCD_REG_PATH .+\n", new, re.M)[0]
    for name in ("dump_value", "append_key_name", "dump_key_time", "save_subkeys",
                 "save_all_subkeys", "close_registry_file", "save_branch"):
        source += function(new, name)
    assert "if (!close_registry_file( f )) file_set_error();" in function(new, "save_registry")
    assert function(new, "periodic_save") == function(old, "periodic_save")
    return source


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT / "wine",
                        help="Clean Wine source with the same registry code as 12.0-rc2")
    parser.add_argument("--prepared", type=Path, help="Also verify a prepared RC2 tree")
    parser.add_argument("--sanitize", action="store_true")
    parser.add_argument("--before", action="store_true", help="Probe the original error path only")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bcd-registry-") as scratch:
        folder = Path(scratch)
        (folder / FILE.parent).mkdir()
        shutil.copyfile(args.source / FILE, folder / FILE)
        cur = (folder / FILE).read_text()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = str(folder.parent)
        if subprocess.run(["git", "apply", "--check", "-R", PORT / "registry-output.patch"],
                          cwd=folder, env=env, capture_output=True).returncode == 0:
            new = cur
            subprocess.run(["git", "apply", "-R", PORT / "registry-output.patch"],
                           cwd=folder, env=env, check=True)
            old = (folder / FILE).read_text()
        else:
            old = cur
            subprocess.run(["git", "apply", "--whitespace=error", PORT / "registry-output.patch"],
                           cwd=folder, env=env, check=True)
            new = (folder / FILE).read_text()
        writers = generate(old, new)
        if args.prepared:
            # The surrounding server code differs between releases. Compare the
            # functions we actually test and compile the prepared versions.
            candidate = generate(old, (args.prepared / FILE).read_text())
            assert candidate == writers, "unexpected changes to the prepared registry writer"
            writers = candidate
        (folder / "writers.inc").write_text(writers)
        test = Path(__file__).with_name("wine12-registry.c").resolve()
        flags = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"] if args.sanitize else []
        subprocess.run(["clang", "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        *flags, "-I", folder, test, "-o", "registry"], cwd=folder, check=True)
        subprocess.run(["./registry"] + (["--before"] if args.before else []), cwd=folder, check=True)


if __name__ == "__main__":
    main()
