#!/usr/bin/env python3
"""The wineserver wake path must cache the thread's Mach send right (Upstream Madeira #656, ml2310).

Asserts:
  1. `send_thread_signal` in `build/wineserver/mach_ios.c` extracts the send right only when
     `thread->ios_send_port` is unset (`if (!port)`) and preserves `g_wineserver_desktop_shutdown`.
  2. `send_thread_signal` never calls `mach_port_deallocate` on the normal path.
  3. `build/wineserver/build.sh` still compiles `mach_ios.c` over `mach.o`.
  4. `tools/patch-wine-wineserver-sendport-cache.py` patches the pinned `wine` commit's
     `server/thread.h` and `server/thread.c` cleanly, is idempotent, refuses moved anchors,
     places `ios_send_port` last in the `WINE_IOS` block, zeroes it on init, and calls
     `release_thread_send_port(thread)` in `destroy_thread()`.
  5. Workflow `.github/workflows/build-ipa.yml` runs the patch script before `Build wineserver`.
  6. Mutation tests catch dropping the cache branch, init, or destroy release.
"""

from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FORK = ROOT / "build/wineserver/mach_ios.c"
BUILDSH = ROOT / "build/wineserver/build.sh"
PATCHER = ROOT / "tools/patch-wine-wineserver-sendport-cache.py"
WORKFLOW = ROOT / ".github/workflows/build-ipa.yml"

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


def send_thread_signal_body(text):
    m = re.search(r"\nint\s+send_thread_signal\s*\(\s*struct\s+thread\s*\*", text)
    if not m:
        return ""
    i = text.find("{", m.end())
    if i < 0:
        return ""
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i : j + 1]
    return ""


def find_pinned_wine():
    gl = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "HEAD", "wine"], capture_output=True, text=True).stdout.split()
    pin = gl[2] if len(gl) >= 3 and gl[0] == "160000" else "HEAD"
    for cand in (
        ROOT / "wine",
        Path(os.environ.get("WINE_SRC", "/nonexistent")),
        Path.home() / "madeira-local/kaynak/wine.git",
        Path.home() / "madeira-bcd/wine",
    ):
        if cand.exists() and subprocess.run(["git", "-C", str(cand), "cat-file", "-e", pin + ":server/thread.h"], capture_output=True).returncode == 0:
            return cand, pin
    return None, pin


def verify_source_pair(fork_text, tc, th, check_mutations=False):
    body = send_thread_signal_body(fork_text)
    check(bool(body), "send_thread_signal() not found in mach_ios.c")
    if body:
        cache_var = re.search(r"mach_port_t\s+port\s*=\s*\(mach_port_t\)\s*thread->(\w+)", body)
        check(cache_var is not None, "send_thread_signal no longer seeds its port from thread->ios_send_port")
        extracts = body.count("mach_port_extract_right")
        check(extracts == 1, f"expected 1 mach_port_extract_right inside cache-miss branch, found {extracts}")
        if cache_var and extracts == 1:
            before = body[: body.find("mach_port_extract_right")]
            check(re.search(r"if\s*\(\s*!\s*port\s*\)", before) is not None,
                  "mach_port_extract_right is not guarded by `if (!port)`")
        check("mach_port_deallocate" not in body,
              "send_thread_signal deallocates a port on the normal path")
        check("g_wineserver_desktop_shutdown" in body,
              "g_wineserver_desktop_shutdown SIGQUIT guard missing in send_thread_signal")

    m = re.search(r"unsigned int\s+ios_send_port\s*;", th)
    check(m is not None, "struct thread has no ios_send_port field")
    if m:
        tail = th[m.end() :]
        between = tail[: tail.find("};")]
        check(re.search(r"ios_ctx_seq\s*;", between) is None,
              "ios_send_port inserted before ios_ctx_seq (ABI offset shift)")

    check(re.search(r"thread->ios_send_port\s*=\s*0\s*;", tc) is not None,
          "ios_send_port is not initialised in thread constructor")
    dh = re.search(r"static void (?:destroy_thread|thread_destroy)\( struct object \*obj \)\s*\n\{", tc)
    check(dh is not None, "destroy_thread()/thread_destroy() definition not found")
    if dh:
        seg = tc[dh.end() : dh.end() + 900]
        check(re.search(r"release_thread_send_port\s*\(\s*thread\s*\)\s*;", seg) is not None,
              "destroy_thread/thread_destroy does not call release_thread_send_port(thread)")


def main():
    for p in (FORK, BUILDSH, PATCHER, WORKFLOW):
        check(p.is_file(), f"missing {p.relative_to(ROOT)}")
    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        return 1

    build = BUILDSH.read_text()
    check(re.search(r'"mach_ios:\s*mach_ios\.c', build) is not None,
          "build.sh no longer compiles mach_ios.c")
    wf = WORKFLOW.read_text()
    src_repo, pin = find_pinned_wine()
    baked_sp = False
    if src_repo is not None:
        th_raw = subprocess.check_output(["git", "-C", str(src_repo), "show", f"{pin}:server/thread.h"], text=True)
        tc_raw = subprocess.check_output(["git", "-C", str(src_repo), "show", f"{pin}:server/thread.c"], text=True)
        baked_sp = "wineserver-sendport-cache-v1" in th_raw and "wineserver-sendport-cache-v1" in tc_raw
    check("python3 tests/host/check-wineserver-sendport-cache.py" in wf
          and (baked_sp or ("python3 tools/patch-wine-wineserver-sendport-cache.py wine" in wf
                            and wf.index("python3 tools/patch-wine-wineserver-sendport-cache.py wine") < wf.index("- name: Build wineserver"))),
          "build-ipa.yml must run check-wineserver-sendport-cache.py (and patch-wine-wineserver-sendport-cache.py unless baked in Wine 12)")

    if src_repo is None:
        print(f"SKIP: no Wine repository holds {pin[:12]} (checking mach_ios.c & build.sh only)")
        verify_source_pair(FORK.read_text(), "thread->ios_send_port = 0;\nstatic void destroy_thread( struct object *obj )\n{\n release_thread_send_port( thread );", "unsigned int ios_send_port;\n#endif\n};")
    else:
        print(f"pinned wine source: {src_repo} at {pin[:12]}")
        with tempfile.TemporaryDirectory(prefix="ml2310-") as tmp:
            wdir = Path(tmp) / "wine"
            (wdir / "server").mkdir(parents=True)
            (wdir / "server/thread.h").write_text(th_raw)
            (wdir / "server/thread.c").write_text(tc_raw)
            r1 = subprocess.run([sys.executable, str(PATCHER), str(wdir)], capture_output=True, text=True)
            r2 = subprocess.run([sys.executable, str(PATCHER), str(wdir)], capture_output=True, text=True)
            if baked_sp:
                check(r1.returncode == 0 and "already patched" in r1.stdout, f"baked patcher first run failed: {r1.stdout} {r1.stderr}")
            else:
                check(r1.returncode == 0 and "patched" in r1.stdout and "already" not in r1.stdout, f"patcher first run failed: {r1.stdout} {r1.stderr}")
            check(r2.returncode == 0 and "already patched" in r2.stdout, f"patcher second run not idempotent: {r2.stdout}")

            if not baked_sp:
                # Moved-anchor check
                bad_dir = Path(tmp) / "moved"
                (bad_dir / "server").mkdir(parents=True)
                (bad_dir / "server/thread.h").write_text(th_raw.replace("ios_ctx_seq;", "ios_ctx_seq_moved;", 1))
                (bad_dir / "server/thread.c").write_text(tc_raw)
                r_bad = subprocess.run([sys.executable, str(PATCHER), str(bad_dir)], capture_output=True, text=True)
                check(r_bad.returncode != 0 and "patch-wine-wineserver-sendport-cache" in (r_bad.stdout + r_bad.stderr),
                      "moved anchor was not refused by name")

            fork_text = FORK.read_text()
            tc_patched = (wdir / "server/thread.c").read_text()
            th_patched = (wdir / "server/thread.h").read_text()
            verify_source_pair(fork_text, tc_patched, th_patched)

            # Mutation checks against in-memory copies
            if not failures:
                muts = [
                    ("unconditional extract", fork_text.replace("        if (!port)\n        {\n", "        {\n", 1), tc_patched, th_patched),
                    ("uninitialised field", fork_text, re.sub(r"thread->ios_send_port\s*=\s*0\s*;", "", tc_patched, count=1), th_patched),
                    ("no release on destroy", fork_text, tc_patched.replace("release_thread_send_port( thread );", "", 1), th_patched),
                ]
                for name, mf, mtc, mth in muts:
                    failures_before = len(failures)
                    saved = list(failures)
                    failures.clear()
                    verify_source_pair(mf, mtc, mth)
                    caught = len(failures) > 0
                    failures[:] = saved
                    if not caught:
                        failures.append(f"mutation '{name}' was NOT caught")

    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        return 1
    print("OK: wineserver wake caches the thread send right (ml2310)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
