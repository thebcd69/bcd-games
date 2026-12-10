#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host check for tools/patch-dxmt-airconv-unhandled-op.py (build 1006: DMC5 00T7G1 opcode 202 FTOD)."""
from pathlib import Path
import shutil, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)[:1200]) if (detail and not cond) else ""))
    ok = ok and bool(cond)


script = root / "tools/patch-dxmt-airconv-unhandled-op.py"
wf = (root / ".github/workflows/build-ipa.yml").read_text()
check("CI checks and applies patch-dxmt-airconv-unhandled-op.py",
      "python3 tests/host/check-dxmt-airconv-unhandled-op.py" in wf
      and "python3 tools/patch-dxmt-airconv-unhandled-op.py" in wf)

dxmt = next((d for d in (root / "dxmt/src", Path.home() / "madeira-bcd/dxmt/src") if (d / "airconv/dxbc_instructions.cpp").is_file()), None)
if dxmt is None:
    print("skip: dxmt/src/airconv not at hand")
else:
    rels = (
        "airconv/dxbc_converter.hpp",
        "airconv/dxbc_instructions.cpp",
        "airconv/dxbc_converter_cfg.cpp",
        "airconv/dxbc_converter.cpp",
    )
    with tempfile.TemporaryDirectory(prefix="madeira-airconv-op-") as td:
        t = Path(td)
        for rel in rels:
            dst = t / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(dxmt / rel, dst)
        r1 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        snaps = {rel: (t / rel).read_text() for rel in rels}
        r2 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        check("patch applies cleanly and is idempotent across all 4 airconv files",
              r1.returncode == 0 and r2.returncode == 0
              and all((t / rel).read_text() == snaps[rel] for rel in rels)
              and r2.stdout.count("already patched") == 4,
              r1.stdout + r1.stderr + r2.stdout + r2.stderr)
        check("assert(0 && \"unhandled dxbc instruction\") removed and error returned via SM50Initialize",
              'assert(0 && "unhandled dxbc instruction")' not in snaps["airconv/dxbc_instructions.cpp"]
              and "shader_info.madeira_unsupported_opcode" in snaps["airconv/dxbc_instructions.cpp"]
              and "return InstNop{};" in snaps["airconv/dxbc_instructions.cpp"]
              and "if (shader_info.madeira_unsupported_opcode)" in snaps["airconv/dxbc_converter_cfg.cpp"]
              and "if (shader_info->madeira_unsupported_opcode)" in snaps["airconv/dxbc_converter.cpp"])

print("PASS: dxmt-airconv-unhandled-op" if ok else "FAILED: dxmt-airconv-unhandled-op")
sys.exit(0 if ok else 1)
