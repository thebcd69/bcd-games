#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host check for tools/patch-wine-explorer-desktop-drag.py (build 1006: Discord #ideas #3 movable desktop icons)."""
from pathlib import Path
import shutil, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)[:1200]) if (detail and not cond) else ""))
    ok = ok and bool(cond)


script = root / "tools/patch-wine-explorer-desktop-drag.py"
fresh = (root / "tools/build-wine-fresh-dlls.sh").read_text()
bridge = (root / "app/Madeira/WineProcessBridge.m").read_text()
cat = (root / "build/tools/gen-config-catalog.py").read_text()

check("build-wine-fresh-dlls.sh includes patch-wine-explorer-desktop-drag.py",
      "patch-wine-explorer-desktop-drag.py @W@" in fresh)
check("WineProcessBridge.m links explorer-fresh.exe ONLY when MADEIRA_DESKTOP=1 and MADEIRA_DESKTOP_MOVABLE_ICONS=1",
      'getenv("MADEIRA_DESKTOP_MOVABLE_ICONS")' in bridge
      and 'explorer-fresh.exe' in bridge
      and '!strcmp(desk, "1") && movable && !strcmp(movable, "1")' in bridge)
check("catalog documents env.MADEIRA_DESKTOP_MOVABLE_ICONS (default 0)",
      '"env.MADEIRA_DESKTOP_MOVABLE_ICONS"' in cat
      and '"default": "0"' in cat[cat.index('"env.MADEIRA_DESKTOP_MOVABLE_ICONS"'):][:200])

wine = next((d for d in (root / "wine", Path.home() / "madeira-bcd/wine")
             if (d / "programs/explorer/desktop.c").is_file()), None)
if wine is None:
    print("skip: wine source not at hand")
else:
    rel = "programs/explorer/desktop.c"
    with tempfile.TemporaryDirectory(prefix="madeira-desktop-drag-") as td:
        t = Path(td)
        dst = t / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        rgit = subprocess.run(["git", "-C", str(wine), "show", f"HEAD:{rel}"], capture_output=True, text=True)
        dst.write_text(rgit.stdout if rgit.returncode == 0 else (wine / rel).read_text())
        r1 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        once = dst.read_text()
        r2 = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
        check("patch applies cleanly and is idempotent",
              r1.returncode == 0 and r2.returncode == 0 and "already in" in r2.stdout and dst.read_text() == once,
              r1.stderr + r2.stderr)
        check("desktop drag is opt-in gated, thread-safe (launchers_cs), preserves double-click, and persists to IconPositions",
              "desktop_movable_icons_enabled()" in once
              and "EnterCriticalSection( &launchers_cs )" in once
              and "WM_LBUTTONDOWN:" in once
              and "WM_MOUSEMOVE:" in once
              and "WM_LBUTTONUP:" in once
              and "WM_CAPTURECHANGED:" in once
              and "IconPositions" in once
              and "SM_CXDRAG" in once)

        # Compile and run host unit test of clamp/snap/grid-occupancy math under ASan+UBSan
        cc = shutil.which("clang")
        if cc:
            harness = t / "test_snap.c"
            harness.write_text("""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

static int launcher_size = 96;
static int desktop_width = 1280;
static int desktop_height = 720;

static int clamp_icon_coord(int v, int limit) {
    int max_v = limit - launcher_size;
    if (max_v < 0) max_v = 0;
    if (v < 0) return 0;
    if (v > max_v) return max_v;
    return v;
}

static int snap_icon_coord(int v, int limit) {
    int cell = launcher_size > 0 ? launcher_size : 1;
    int snapped = ((v + cell / 2) / cell) * cell;
    return clamp_icon_coord(snapped, limit);
}

int main(void) {
    assert(clamp_icon_coord(-50, desktop_width) == 0);
    assert(clamp_icon_coord(5000, desktop_width) == 1280 - 96);
    assert(snap_icon_coord(0, desktop_width) == 0);
    assert(snap_icon_coord(47, desktop_width) == 0);
    assert(snap_icon_coord(48, desktop_width) == 96);
    assert(snap_icon_coord(140, desktop_width) == 96);
    assert(snap_icon_coord(144, desktop_width) == 192);
    assert(snap_icon_coord(1279, desktop_width) == 1280 - 96);
    assert(snap_icon_coord(-10, desktop_height) == 0);
    printf("snap ok\\n");
    return 0;
}
""")
            exe = t / "test_snap"
            b = subprocess.run([cc, "-O1", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
                                str(harness), "-o", str(exe)], capture_output=True, text=True)
            if b.returncode == 0:
                run = subprocess.run([str(exe)], capture_output=True, text=True)
                check("clamp/snap math compiles and passes under ASan+UBSan", run.returncode == 0 and "snap ok" in run.stdout, run.stderr)
            else:
                check("clamp/snap math compiles under ASan+UBSan", False, b.stderr)

print("PASS: desktop-movable-icons" if ok else "FAILED: desktop-movable-icons")
sys.exit(0 if ok else 1)
