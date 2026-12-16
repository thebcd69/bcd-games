#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host checks for Issue #112 (Football Manager 27) FEX ARM64EC fixes:
  1. tools/patch-fex-ios-flush-selfshared.py (re-entrant CodeInvalidationMutex self-deadlock)
  2. tools/patch-fex-ios-memmove-exit-thunk.py (#memmove missing $exit_thunk -> ImageBase+0)
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

R = Path(__file__).resolve().parents[2]
FEX_CANDIDATES = [
    Path(os.environ["MADEIRA_FEX_SRC"]) if os.environ.get("MADEIRA_FEX_SRC") else None,
    R / "FEX",
    Path.home() / "madeira-bcd/FEX",
]
FEX_SRC = next((p for p in FEX_CANDIDATES if p and (p / "Source/Windows/ARM64EC/Module.cpp").is_file()), None)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"FAIL: {' '.join(map(str, cmd))}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r.stdout


def main():
    build_sh = (R / "tools/build-xtajit64.sh").read_text()
    for name in ("patch-fex-ios-flush-selfshared.py", "patch-fex-ios-memmove-exit-thunk.py"):
        assert name in build_sh, f"{name} not wired in tools/build-xtajit64.sh"
        assert (R / "tools" / name).is_file(), f"missing tools/{name}"

    wf = (R / ".github/workflows/build-ipa.yml").read_text()
    assert "tests/host/check-fex-fm27-fixes.py" in wf, "check-fex-fm27-fixes.py not in build-ipa.yml"

    if FEX_SRC is None:
        print("PASS (wiring only; FEX submodule not checked out here)")
        return

    with tempfile.TemporaryDirectory() as td:
        fex_copy = Path(td) / "FEX"
        mod_rel = Path("Source/Windows/ARM64EC/Module.cpp")
        (fex_copy / mod_rel.parent).mkdir(parents=True)
        shutil.copy2(FEX_SRC / mod_rel, fex_copy / mod_rel)

        # Apply the preceding Module.cpp overlays that touch the same hooks to prove order independence
        run([sys.executable, str(R / "tools/patch-fex-ios-notify-nocpuarea.py"), str(fex_copy)])
        run([sys.executable, str(R / "tools/patch-fex-ios-process-term.py"), str(fex_copy)])

        # Apply our two Issue #112 overlays + verify idempotency
        for script in ("patch-fex-ios-flush-selfshared.py", "patch-fex-ios-memmove-exit-thunk.py"):
            out1 = run([sys.executable, str(R / "tools" / script), str(fex_copy)])
            snap = (fex_copy / mod_rel).read_text()
            out2 = run([sys.executable, str(R / "tools" / script), str(fex_copy)])
            assert (fex_copy / mod_rel).read_text() == snap, f"{script} is not idempotent"
            assert "already in" in out2, f"{script} did not report idempotent skip: {out2}"

        patched = (fex_copy / mod_rel).read_text()
        assert patched.count("if (IosFlushSelfHoldsCodeLock())") == 3, (
            "expected IosFlushSelfHoldsCodeLock guard in all 3 flush/dirty hooks"
        )
        assert "0x16f0" in patched and "0x16f8" in patched and "0x16d0" in patched
        assert 'no_builtin("memmove", "memcpy", "memset")' in patched

        # If arm64ec llvm-mingw is available locally, compile the snippet and prove #memmove$exit_thunk exists
        mingw_candidates = [
            R / "toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin",
            Path.home() / "madeira-bcd/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin",
        ]
        mingw = next((m for m in mingw_candidates if (m / "arm64ec-w64-mingw32-clang++").is_file()), None)
        if mingw is not None:
            test_cpp = Path(td) / "anchor_test.cpp"
            test_obj = Path(td) / "anchor_test.obj"
            test_cpp.write_text(
                "#include <cstddef>\n"
                "#include <cstring>\n"
                "#define ARCHITECTURE_arm64ec 1\n"
                "#if defined(ARCHITECTURE_arm64ec) && defined(__clang__)"
                + patched.split("#if defined(ARCHITECTURE_arm64ec) && defined(__clang__)", 1)[1].split("#endif", 1)[0]
                + "#endif\n"
            )
            run([str(mingw / "arm64ec-w64-mingw32-clang++"), "-c", "-O2", str(test_cpp), "-o", str(test_obj)])
            syms = run([str(mingw / "llvm-nm"), str(test_obj)])
            for sym in ("#memmove$exit_thunk", "#memcpy$exit_thunk", "#memset$exit_thunk", "$iexit_thunk$cdecl$i8$i8i8i8"):
                assert sym in syms, f"missing compiled ARM64EC symbol {sym} in:\n{syms}"
            print("PASS: compiled ARM64EC object emits #memmove$exit_thunk -> $iexit_thunk$cdecl$i8$i8i8i8")

    print("PASS: check-fex-fm27-fixes (flush self-shared guard + #memmove$exit_thunk anchor)")


if __name__ == "__main__":
    main()
