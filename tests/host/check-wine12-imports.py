#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Synthetic mapped tables in file layout. No PE is run or shipped."""
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile

TOOL = Path(__file__).resolve().parents[2] / "tools/audit-wine12-imports.py"
audit = runpy.run_path(str(TOOL))
CONTRACT = "api-ms-win-sample-l1-2-0"
ARCHES = {"i386-windows": 0x14c, "arm64ec-windows": 0x8664, "aarch64-windows": 0xaa64}


def schema():
    b = bytearray(0x300)
    pack = lambda off, *items: struct.pack_into("<%dI" % len(items), b, off, *items)
    cursor = 0x100

    def text(s):
        nonlocal cursor
        off = cursor
        blob = s.encode("utf-16le")
        cursor += len(blob)
        b[off:cursor] = blob
        return off, len(blob)

    prefix = CONTRACT.rpartition("-")[0]
    h = 0
    for c in prefix:
        h = (h * 31 + ord(c)) & 0xffffffff
    pack(0, 6, len(b), 0, 1, 28, 52, 31)
    pack(28, 0, *text(CONTRACT), 2 * len(prefix), 60, 2)
    pack(52, h, 0)
    pack(60, 0, 0, 0, *text("default.dll"))
    pack(80, 0, *text("start.exe"), *text("bridge.dll"))
    return b


def image(machine, *, exports=(), imports=(), delayed=(), apiset=None, old_delay=False):
    """Exports start at ordinal 5. A None item is a hole, None target is direct."""
    b = bytearray(0x2200)
    put = lambda off, fmt, *v: struct.pack_into("<" + fmt, b, off, *v)
    wide = machine != 0x14c
    size = 0xf0 if wide else 0xe0
    base = 0x180000000 if wide else 0x400000
    put(0, "2s", b"MZ")
    put(60, "I", 0x80)
    put(0x80, "IHH12xH", 0x4550, machine, 1, size)
    put(0x98, "H", 0x20b if wide else 0x10b)
    put(0x98 + (24 if wide else 28), "Q" if wide else "I", base)
    put(0x98 + 56, "II", 0x3000, 0x200)
    first = 0x98 + (112 if wide else 96)
    put(first - 4, "I", 16)
    put(0x98 + size, "8s4I", b".apiset" if apiset else b".rdata", 0x2000, 0x1000, 0x2000, 0x200)
    if apiset:
        b[0x200:0x200+len(apiset)] = apiset
        return b
    cursor = 0x300

    def cstring(s, hint=False):
        nonlocal cursor
        off = cursor
        data = (b"\0\0" if hint else b"") + s.encode("ascii") + b"\0"
        cursor += len(data)
        b[off:cursor] = data
        return off + 0xe00

    if exports:
        put(first, "II", 0x1000, 0x400)
        named = sorted((item[0], i) for i, item in enumerate(exports) if item and item[0])
        put(0x210, "6I", 5, len(exports), len(named), 0x1040, 0x1080, 0x10c0)
        for i, item in enumerate(exports):
            if item:
                put(0x240 + 4*i, "I", cstring(item[1]) if item[1] else 0x2000 + 4*i)
        for i, (name, idx) in enumerate(named):
            put(0x280 + 4*i, "I", cstring(name))
            put(0x2c0 + 2*i, "H", idx)
        assert cursor < 0x600
    cursor = 0xa00
    for delay, rows in ((False, imports), (True, delayed)):
        if not rows:
            continue
        delta = base if delay and old_delay else 0
        pos, step, idx = (0x800, 32, 13) if delay else (0x700, 20, 1)
        put(first + 8*idx, "II", pos + 0xe00, step * (len(rows) + 1))
        for i, (dll, symbols) in enumerate(rows):
            name = cstring(dll) + delta
            width = 8 if wide else 4
            cursor = (cursor + 7) & ~7
            thunk = cursor
            cursor += width * (len(symbols) + 1)
            for j, sym in enumerate(symbols):
                word = (1 << (8*width - 1)) | sym if isinstance(sym, int) else cstring(sym, True) + delta
                put(thunk + j*width, "Q" if wide else "I", word)
            address = thunk + 0xe00 + delta
            if delay:
                put(pos + step*i, "8I", int(not old_delay), name, 0, address, address, 0, 0, 0)
            else:
                put(pos + step*i, "5I", address if i else 0, 0, 0, name, address)
    return b


def verify(root, arch, machine):
    folder = root / arch
    folder.mkdir()

    def save(name, **kw):
        (folder / name).write_bytes(image(machine, **kw))

    def report(all_forwarders=False):
        return audit["inspect"](folder, ["start.exe"], all_forwarders)

    save("apisetschema.dll", apiset=schema())
    # BCD 2026-12-16. Both links must be selected together and resolve
    # by symbol. An unrelated process must not see the hidden library.
    for facade, target in [("icuin", "icuuc"), ("sfc", "sfc_os")]:
        source = facade + "-optin.dll"
        hidden = target + "-optin.dll"
        save(source, imports=[(target + ".dll", ["Ready"])])
        save(hidden, exports=[("Ready", None)])
        save("plain.exe", imports=[(target + ".dll", ["Ready"])])
        found = audit["inspect"](folder, [source])
        missing = {i["importer"] for i in found["issues"]}
        assert missing == ({"plain.exe"} if arch == "arm64ec-windows" else {source, "plain.exe"})
        save(hidden, exports=[("Different", None)])
        bad = audit["inspect"](folder, [source])
        assert any(i["importer"] == source for i in bad["issues"])
        for f in (source, hidden, "plain.exe"):
            (folder / f).unlink()
    save("msiexec-dual.exe", imports=[("msi.dll", ["Open"])])
    save("msi-optin.dll", exports=[("Open", None)], imports=[("sxs.dll", ["Entry"])])
    save("sxs-optin.dll", exports=[("Entry", None)])
    check = audit["inspect"](folder, ["msiexec-dual.exe"])
    if arch == "arm64ec-windows":
        assert not check["issues"] and check["counts"]["route_bindings"] == 2
        assert "sxs-optin.dll" in check["startup_closure"]
        save("sxs-optin.dll", exports=[("Different", None)])
        assert report()["issues"][0]["problem"] == "missing export"
    else:
        assert len(check["issues"]) == 2
    save("other.exe", imports=[("msi.dll", ["Open"])])
    assert any(i["importer"] == "other.exe" and i["problem"] == "missing DLL" for i in report()["issues"])
    for name in ("msiexec-dual.exe", "msi-optin.dll", "sxs-optin.dll", "other.exe"):
        (folder / name).unlink()
    save("START.EXE", imports=[("API-MS-WIN-SAMPLE-L1-2-9.dll", ["Hook", 7]),
                              ("proxy", ["Relay"]), ("missing-but-unused.dll", [])],
         delayed=[("base", ["ExactCase"])], old_delay=machine == 0x14c)
    save("proxy.dll", exports=[("Relay", CONTRACT + ".Hook")])
    save("bridge.dll", exports=[("Hook", "BASE.#5"), None, (None, "base.dll.ExactCase")])
    save("Base.dll", exports=[("ExactCase", None)])
    ok = report()
    assert not ok["errors"] and not ok["issues"], ok
    assert ok["startup_closure"] == ["base.dll", "bridge.dll", "proxy.dll", "start.exe"]
    assert ok["counts"]["static_symbols"] == 3 and ok["counts"]["delay_symbols"] == 1
    assert ok["counts"]["forwarder_hops"] == 4
    # The import path uses START.EXE's host-specific target. Requesting a
    # scan of every forwarded export uses the forwarding module as host.
    full = report(True)
    assert any(p["kind"] == "export" and p["chain"][-1] == "default.dll!Hook" for p in full["issues"])
    save("Base.dll", exports=[("exactcase", None)])
    issues = report()["issues"]
    assert any(p["kind"] == "delay" and not p["startup"] for p in issues)
    assert any(p["startup"] and p["problem"] == "missing export" for p in issues)
    save("Base.dll", exports=[("ExactCase", "bridge.Hook")])
    assert any(p["problem"] == "forwarder cycle" for p in report()["issues"])
    save("Base.dll", exports=[("ExactCase", None)])
    save("START.EXE", imports=[("bridge", [6]), ("missing", ["Lost"])])
    issues = report()["issues"]
    assert [p["problem"] for p in issues] == ["missing export", "missing DLL"]
    assert issues[0]["chain"] == ["bridge.dll!#6"] and all(p["startup"] for p in issues)
    save("START.EXE", delayed=[("missing", ["Lost"])])
    cmd = [sys.executable, str(TOOL), str(folder), "--root", "start.exe", "--json"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert not result.returncode and json.loads(result.stdout)[0]["issues"][0]["kind"] == "delay"
    assert subprocess.run(cmd + ["--strict"], capture_output=True).returncode == 1
    bad = schema()
    bad[52] ^= 1
    save("apisetschema.dll", apiset=bad)
    assert any("hash mismatch" in e for e in report()["errors"])
    save("apisetschema.dll", apiset=schema())
    truncated = image(machine, imports=[("base", ["ExactCase"])])
    struct.pack_into("<I", truncated, 0x700 + 16, 0xfffffffe)
    (folder / "START.EXE").write_bytes(truncated)
    assert any("outside image" in e for e in report()["errors"])
    (folder / "START.EXE").write_bytes(b"MZ")
    assert report()["errors"] and subprocess.run(cmd, capture_output=True).returncode == 1
    print("PASS", arch, "PE names, ordinals, forwarders, API sets, launch closure, delay and errors")


def profile_cases(root):
    path = root / "probe.dll"

    def profile(data):
        path.write_bytes(data)
        return audit["PE"](path).arch

    for machine, kind in ((0x8664, "x64"), (0xaa64, "ARM64"), (0xa641, "ARM64EC"), (0xa64e, "ARM64X")):
        b = image(machine)
        assert not profile(b)["executable"]
        struct.pack_into("<I", b, 0x188 + 36, 0x60000020)
        assert profile(b)["kind"] == kind and profile(b)["executable"]
    b = image(0x8664)
    struct.pack_into("<I", b, 0x188 + 36, 0x60000020)
    struct.pack_into("<II", b, 0x158, 0x1600, 0x100)
    struct.pack_into("<I", b, 0x800, 0x100)
    struct.pack_into("<Q", b, 0x8c8, 0x180001700)
    struct.pack_into("<III", b, 0x900, 2, 0x1721, 0)
    struct.pack_into("<IIII", b, 0x921, 0x2001, 0x100, 0x2302, 0x80)
    assert profile(b)["kind"] == "CHPE-empty"
    struct.pack_into("<I", b, 0x908, 1)
    assert profile(b)["kind"] == "ARM64EC"
    struct.pack_into("<I", b, 0x908, 2)
    result = profile(b)
    assert result["kind"] == "ARM64EC+x64" and result["code_map_bytes"] == {"ARM64EC": 256, "x64": 128}
    # Dynamic relocation symbol 6 is explicit ARM64X evidence. A mixed
    # EC/x64 CodeMap alone is not.
    struct.pack_into("<IH", b, 0x8e0, 0x800, 1)
    struct.pack_into("<IIQI", b, 0xa00, 1, 20, 6, 8)
    assert profile(b)["kind"] == "ARM64X"
    struct.pack_into("<IIIIQII", b, 0xa00, 2, 32, 24, 8, 6, 0, 0)
    assert profile(b)["arm64x_relocations"]
    struct.pack_into("<Q", b, 0xa10, 5)
    assert profile(b)["kind"] == "ARM64EC+x64"
    struct.pack_into("<I", b, 0x92d, 0xffffffff)
    try:
        profile(b)
    except ValueError as exc:
        assert "invalid CHPE range" in str(exc)
    else:
        raise AssertionError("unbounded CHPE range accepted")
    print("PASS ARM64, ARM64EC, mixed EC/x64, explicit ARM64X, x64 and invalid metadata")


def strip_cases():
    checker = runpy.run_path(str(TOOL.parents[1] / "build/wine12/strip_check.py"))
    names = checker["modules"]()
    assert {"i386-windows/wined3d.dll", "vulkan/i386-windows/vulkan-1.dll",
            "vulkan/i386-windows/winevulkan.dll"} <= names
    assert "i386-windows/ddraw.dll" not in names and "i386-windows/winegstreamer.dll" not in names
    test = checker["problem"]
    name = "i386-windows/wined3d.dll"
    data = image(0x14c)
    data.extend(bytes(0x13000 - len(data)))
    assert test(name, data) is None and test(name, data[:-1]) == "missing padding"
    assert test("i386-windows/ntdll.dll", data) == "missing padding"
    assert test("i386-windows/ntdll.dll", data + bytes(0x40000)) is None
    assert test(name, image(0x8664)) == "wrong architecture"
    struct.pack_into("<II", data, 0x80 + 12, 0x2200, 1)
    assert test(name, data) == "COFF symbols"
    struct.pack_into("<I", data, 0x80 + 16, 0)
    for section in (b".debug", b".zdebug", b"/4"):
        struct.pack_into("<8s", data, 0x98 + 0xe0, section)
        struct.pack_into("<I12s", data, 0x2200, 16, b".debug_info")
        assert test(name, data) == "DWARF"
    struct.pack_into("<I", data, 0x2200, 0xffffffff)
    assert test(name, data) == "invalid COFF string table"
    print("PASS Wine 12 i386 strip scope, symbols, DWARF, architecture and padding")


strip_cases()
with tempfile.TemporaryDirectory() as td:
    profile_cases(Path(td))
    for arch, machine in ARCHES.items():
        verify(Path(td), arch, machine)
