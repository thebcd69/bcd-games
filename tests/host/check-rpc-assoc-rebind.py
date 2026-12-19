#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host check for tools/patch-wine-rpc-assoc-rebind.py (build 1006: Mafia II CEG BQZ7HY/CMAKBY/WENFE9)."""
from pathlib import Path
import subprocess, sys, tempfile

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)[:1200]) if (detail and not cond) else ""))
    ok = ok and bool(cond)


script = root / "tools/patch-wine-rpc-assoc-rebind.py"
wf = (root / ".github/workflows/build-ipa.yml").read_text()
fresh = (root / "tools/build-wine-fresh-dlls.sh").read_text()

wine_probe = next((d for d in (root / "wine", Path.home() / "madeira-bcd/wine")
                   if (d / "dlls/rpcrt4/rpc_assoc.c").is_file()), None)
baked_rpc = bool(wine_probe and "madeira-bcd: rpc-assoc-rebind" in (wine_probe / "dlls/rpcrt4/rpc_assoc.c").read_text())
check("CI checks patch-wine-rpc-assoc-rebind.py (baked in Wine 12 or applied in CI)",
      "python3 tests/host/check-rpc-assoc-rebind.py" in wf
      and (baked_rpc or "python3 tools/patch-wine-rpc-assoc-rebind.py wine" in wf))
check("build-wine-fresh-dlls.sh includes patch-wine-rpc-assoc-rebind.py",
      "patch-wine-rpc-assoc-rebind.py @W@" in fresh)

wine = next((d for d in (root / "wine", Path.home() / "madeira-bcd/wine")
             if (d / "dlls/rpcrt4/rpc_assoc.c").is_file()), None)
if wine is None:
    print("skip: wine source not at hand")
else:
    rel = "dlls/rpcrt4/rpc_assoc.c"
    with tempfile.TemporaryDirectory(prefix="madeira-rpc-rebind-") as td:
        t = Path(td)
        dst = t / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        rgit = subprocess.run(["git", "-C", str(wine), "show", f"HEAD:{rel}"], capture_output=True, text=True)
        dst.write_text(rgit.stdout if rgit.returncode == 0 else (wine / rel).read_text())
        r1 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        once = dst.read_text()
        r2 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        check("applies cleanly and is idempotent",
              r1.returncode == 0 and r2.returncode == 0 and "already in" in r2.stdout and dst.read_text() == once,
              r1.stderr + r2.stderr)
        check("clears stale assoc_group_id on RPC_S_CALL_FAILED_DNE and only sets NewConnection->assoc after bind succeeds",
              "status == RPC_S_CALL_FAILED_DNE && assoc->assoc_group_id != 0" in once
              and "assoc->assoc_group_id = 0;" in once
              and once.index("NewConnection->assoc = assoc;") < once.index("InterlockedIncrement(&assoc->connection_cnt);")
              and once.index("RpcAssoc_BindConnection(assoc, NewConnection") < once.index("NewConnection->assoc = assoc;"))

print("PASS: rpc-assoc-rebind" if ok else "FAILED: rpc-assoc-rebind")
sys.exit(0 if ok else 1)
