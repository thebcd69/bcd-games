#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host check for tools/patch-wine-vkd3d-sm1-texld.py (build 1006: Clear Sky 11PC6B ps_1_1 E7002)."""
from pathlib import Path
import shutil, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)[:1200]) if (detail and not cond) else ""))
    ok = ok and bool(cond)


script = root / "tools/patch-wine-vkd3d-sm1-texld.py"
wf = (root / ".github/workflows/build-ipa.yml").read_text()
fresh = (root / "tools/build-wine-fresh-dlls.sh").read_text()

check("CI checks and applies patch-wine-vkd3d-sm1-texld.py after hlsl-fail-dump",
      "python3 tests/host/check-vkd3d-sm1-texld.py" in wf
      and "python3 tools/patch-wine-vkd3d-sm1-texld.py wine" in wf
      and wf.index("patch-wine-vkd3d-hlsl-fail-dump.py wine") < wf.index("patch-wine-vkd3d-sm1-texld.py wine"))
check("build-wine-fresh-dlls.sh includes patch-wine-vkd3d-sm1-texld.py",
      "patch-wine-vkd3d-sm1-texld.py @W@" in fresh)

wine = next((d for d in (root / "wine", Path.home() / "madeira-bcd/wine")
             if (d / "libs/vkd3d/libs/vkd3d-utils/vkd3d_utils_main.c").is_file()), None)
if wine is None:
    print("skip: wine source not at hand")
else:
    rel = "libs/vkd3d/libs/vkd3d-utils/vkd3d_utils_main.c"
    with tempfile.TemporaryDirectory(prefix="madeira-vkd3d-sm1-") as td:
        t = Path(td)
        dst = t / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Read pristine HEAD if submodule already patched
        rgit = subprocess.run(["git", "-C", str(wine), "show", f"HEAD:{rel}"], capture_output=True, text=True)
        dst.write_text(rgit.stdout if rgit.returncode == 0 else (wine / rel).read_text())
        # Apply hlsl-fail-dump first, then sm1-texld (same order as CI & fresh)
        r0 = subprocess.run([sys.executable, str(root / "tools/patch-wine-vkd3d-hlsl-fail-dump.py"), str(t)], capture_output=True, text=True)
        r1 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        once = dst.read_text()
        r2 = subprocess.run([sys.executable, str(root / "tools/patch-wine-vkd3d-hlsl-fail-dump.py"), str(t)], capture_output=True, text=True)
        r3 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        check("applies after hlsl-fail-dump and both scripts stay idempotent on second pass",
              r0.returncode == 0 and r1.returncode == 0 and r2.returncode == 0 and r3.returncode == 0
              and "already in" in r2.stdout and "already in" in r3.stdout and dst.read_text() == once,
              r0.stderr + r1.stderr + r2.stderr + r3.stderr)
        check("retries the known SM1 texld failures as ps_2_0 and preserves failure otherwise",
              'hlsl_info->profile = "ps_2_0";' in once
              and 'profile[5] < \'1\' || profile[5] > \'4\'' in once
              and 'E7008: Invalid source parameter count 2 for instruction' in once
              and 'profile[5] == \'4\' ? "E7008" : "E7002"' in once
              and 'strstr(*messages, "\\"texld\\"")' in once
              and once.index("madeira_hlsl_fail_dump(&compile_info") < once.index("madeira_hlsl_sm1_texld_fallback(&compile_info"))

print("PASS: vkd3d-sm1-texld" if ok else "FAILED: vkd3d-sm1-texld")
sys.exit(0 if ok else 1)
