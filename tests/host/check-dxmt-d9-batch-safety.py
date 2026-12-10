#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host check for tools/patch-dxmt-d9-batch-safety.py (build 1006: Grim Dawn WBK361 + Witcher 2)."""
from pathlib import Path
import shutil, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)[:1200]) if (detail and not cond) else ""))
    ok = ok and bool(cond)


script = root / "tools/patch-dxmt-d9-batch-safety.py"
wf = (root / ".github/workflows/build-ipa.yml").read_text()
cat = (root / "build/tools/gen-config-catalog.py").read_text()
pol = (root / "app/Madeira/GameRecommendationsList.swift").read_text()

check("CI checks and applies patch-dxmt-d9-batch-safety.py",
      "python3 tests/host/check-dxmt-d9-batch-safety.py" in wf
      and "python3 tools/patch-dxmt-d9-batch-safety.py" in wf)
check("catalog documents env.MADEIRA_D3D9_FORCE_MT (default 0)",
      '"env.MADEIRA_D3D9_FORCE_MT"' in cat and '"default": "0"' in cat[cat.index('"env.MADEIRA_D3D9_FORCE_MT"'):][:160])
check("list policy accepts MADEIRA_D3D9_FORCE_MT = 0 or 1",
      '"MADEIRA_D3D9_FORCE_MT"' in pol and 'case "MADEIRA_D3D9_FORCE_MT":' in pol)

dxmt = next((d for d in (root / "dxmt/src", Path.home() / "madeira-bcd/dxmt/src") if (d / "d3d9/d3d9_device.cpp").is_file()), None)
if dxmt is None:
    print("skip: dxmt/src not at hand")
else:
    with tempfile.TemporaryDirectory(prefix="madeira-d9-batch-") as td:
        t = Path(td)
        for rel in ("d3d9/d3d9_device.cpp", "d3d9/unix/d3d9_native_glue.cpp"):
            src_f = dxmt / rel
            if not src_f.is_file():
                continue
            dst_f = t / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src_f, dst_f)
        r1 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        once_dev = (t / "d3d9/d3d9_device.cpp").read_text()
        once_glue = (t / "d3d9/unix/d3d9_native_glue.cpp").read_text()
        r2 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        check("patch applies cleanly and is idempotent",
              r1.returncode == 0 and r2.returncode == 0
              and "already patched" in r2.stdout
              and (t / "d3d9/d3d9_device.cpp").read_text() == once_dev
              and (t / "d3d9/unix/d3d9_native_glue.cpp").read_text() == once_glue,
              r1.stdout + r1.stderr + r2.stdout + r2.stderr)
        check("device guards pod_snapshot + SetRef/Draw/Blit bounds + opt-in MADEIRA_D3D9_FORCE_MT",
              "!bd.pod_snapshot" in once_dev
              and "ref.index >= ref_ops.size()" in once_dev
              and "ref.index >= draws.size()" in once_dev
              and "ref.index >= blits.size()" in once_dev
              and 'env::getEnvVar("MADEIRA_D3D9_FORCE_MT") == "1"' in once_dev)
        check("native glue respects opt-in MADEIRA_D3D9_FORCE_MT in CreateDevice and CreateDeviceEx",
              once_glue.count("d3d9_native_force_mt()") == 2
              and 'std::getenv("MADEIRA_D3D9_FORCE_MT")' in once_glue)

print("PASS: dxmt-d9-batch-safety" if ok else "FAILED: dxmt-d9-batch-safety")
sys.exit(0 if ok else 1)
