#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Audit local Wine 12 PE dependencies without loading or executing them.

Pass an app/Madeira directory or individual *-windows directories. Check
static imports, ordinals, export forwarders, delay imports and v6 API sets
within each architecture. --root NAME can be repeated to trace a specific
launch. Missing static DLLs can prevent loading. An absent export can
produce a Wine stub that fails on first call. Delay imports are advisory.
"""
import argparse
from collections import Counter, defaultdict, deque
import json
import mmap
from pathlib import Path
import struct
import sys


MACHINES = {"arm64ec-windows": {0x8664, 0xa641, 0xa64e},
            "aarch64-windows": {0xaa64}, "i386-windows": {0x14c}}
SUFFIXES = ".dll .exe .drv .sys .ocx .cpl .ax .acm .tlb .com".split()
BASE = ("ntdll.dll", "kernel32.dll", "kernelbase.dll")


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def module(name):
    name = name.rstrip(" ").lower()
    return name if "." in name else name + ".dll"


class ApiSet:
    """Wine get_apiset_entry matches the hashed prefix before the last dash."""

    def __init__(self, blob):
        version, size, _, count, table, hashes, factor = struct.unpack_from("<7I", blob)
        require(version == 6 and 28 <= size <= len(blob), "invalid API set header")
        require(table + 24 * count <= size and hashes + 8 * count <= size, "truncated API set tables")
        self.entries = {}

        def wide(offset, length):
            require(length % 2 == 0 and offset + length <= size, "invalid API set string")
            return blob[offset:offset + length].decode("utf-16le").lower()

        previous = -1
        for i in range(count):
            hashed, index = struct.unpack_from("<2I", blob, hashes + 8 * i)
            require(previous < hashed and index < count, "invalid API set hash index")
            previous = hashed
            _, off, length, prefix, values, n = struct.unpack_from("<6I", blob, table + 24 * index)
            require(0 < prefix <= length and prefix % 2 == 0 and values + 20 * n <= size, "invalid API set entry")
            key = wide(off, length)[:prefix // 2]
            h = 0
            for char in key:
                h = (h * factor + ord(char)) & 0xffffffff
            require(h == hashed and key not in self.entries, "API set hash mismatch for " + key)
            targets = {}
            for j in range(n):
                _, alias, alen, target, tlen = struct.unpack_from("<5I", blob, values + 20 * j)
                host = wide(alias, alen) if j else ""
                targets[host] = wide(target, tlen) if target and tlen else None
            self.entries[key] = targets

    def lookup(self, name, host):
        if not name.startswith(("api-", "ext-")):
            return name
        prefix = name.partition(".")[0].rpartition("-")[0]
        if prefix not in self.entries:
            return name  # Wine also tries a literal contract DLL in this case.
        targets = self.entries[prefix]
        return targets.get(host, targets.get(""))


class PE:
    """Keep only symbol tables and dependency lists after closing each mapping."""

    def __init__(self, path):
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            self.raw = raw
            require(raw[:2] == b"MZ", "missing MZ")
            pe = self.unpack("I", 0x3c)[0]
            require(raw[pe:pe + 4] == b"PE\0\0", "missing PE")
            self.machine, count, opt_size = self.unpack("HH12xH", pe + 4)
            opt = pe + 24
            magic = self.unpack("H", opt)[0]
            require(magic in (0x10b, 0x20b), "unsupported PE type")
            self.width = 8 if magic == 0x20b else 4
            self.base = self.unpack("Q", opt + 24)[0] if self.width == 8 else self.unpack("I", opt + 28)[0]
            self.size, self.headers = self.unpack("II", opt + 56)
            first = 112 if self.width == 8 else 96
            require(opt_size >= first and opt + opt_size + 40 * count <= self.headers <= len(raw), "invalid PE headers")
            n = self.unpack("I", opt + first - 4)[0]
            require(first + 8 * n <= opt_size, "invalid directory count")
            self.dirs = [self.unpack("II", opt + first + 8 * i) for i in range(n)]
            self.sections = []
            self.executable = False
            self.api = None
            for i in range(count):
                name, vsize, start, length, offset = self.unpack("8s4I", opt + opt_size + i * 40)
                require(offset + length <= len(raw) and start + vsize <= self.size, "section outside image")
                self.sections.append((start, length, offset))
                self.executable |= bool(vsize and self.unpack("I", opt + opt_size + i * 40 + 36)[0] & 0x20000000)
                if name.rstrip(b"\0") == b".apiset" and path.name.lower() == "apisetschema.dll":
                    self.api = ApiSet(raw[offset:offset + length])
            self.arch = self.profile()
            self.exports = self.read_exports()
            self.imports = list(self.descriptors(False)) + list(self.descriptors(True))
            del self.raw

    def unpack(self, fmt, offset):
        return struct.unpack_from("<" + fmt, self.raw, offset)

    def span(self, rva, size):
        require(0 < rva and rva + size <= self.size, "RVA outside image: %#x" % rva)
        if rva + size <= self.headers:
            return rva, self.headers
        for start, length, offset in self.sections:
            if start <= rva and rva + size <= start + length:
                return offset + rva - start, offset + length
        raise ValueError("unbacked RVA %#x+%#x" % (rva, size))

    def string(self, rva):
        offset, end = self.span(rva, 1)
        stop = self.raw.find(b"\0", offset, end)
        require(stop >= 0, "unterminated PE string")
        return self.raw[offset:stop].decode("ascii")

    def directory(self, index):
        return self.dirs[index] if index < len(self.dirs) else (0, 0)

    def profile(self):
        """Report the machine, validated code types and explicit ARM64X evidence.

        The x64 machine also denotes linked ARM64EC PEs. An x64 thunk
        interval in a CodeMap is common and does not prove ARM64X. Only
        the ARM64X machine or its dynamic relocation symbol is conclusive.
        """
        machine = {0x14c: "i386", 0x8664: "x64", 0xaa64: "ARM64",
                   0xa641: "ARM64EC", 0xa64e: "ARM64X"}.get(self.machine, "unknown")
        profile = {"machine": hex(self.machine), "kind": machine, "executable": self.executable}
        if self.width == 4:
            return profile
        rva, size = self.directory(10)
        if not rva or size < 4:
            return profile
        cfg = self.span(rva, size)[0]
        size = min(size, self.unpack("I", cfg)[0])
        if size >= 0xc8 and self.arm64x_relocations(cfg, size):
            profile["kind"] = "ARM64X"
            profile["arm64x_relocations"] = True
        if size < 0xd0:
            return profile
        pointer = self.unpack("Q", cfg + 0xc8)[0]
        if not pointer:
            return profile
        version, table, count = self.unpack("III", self.span(pointer - self.base, 12)[0])
        require(version in (1, 2), "unsupported CHPE version %d" % version)
        profile["chpe_version"] = version
        if not count:
            if profile["kind"] != "ARM64X":
                profile["kind"] = "CHPE-empty"
            return profile
        pos = self.span(table, 8 * count)[0]
        types = Counter()
        end = 0
        for i in range(count):
            tagged, length = self.unpack("II", pos + i * 8)
            start, kind = tagged & ~3, tagged & 3
            require(kind != 3 and start >= end and length and start + length <= self.size, "invalid CHPE range")
            types[("ARM64", "ARM64EC", "x64")[kind]] += length
            end = start + length
        profile["code_map_bytes"] = dict(types)
        if profile["kind"] != "ARM64X":
            profile["kind"] = "+".join(k for k in ("ARM64", "ARM64EC", "x64") if k in types)
        return profile

    def arm64x_relocations(self, cfg, size):
        # DynamicValueRelocTable may be a VA or a section-relative offset.
        pointer = self.unpack("Q", cfg + 0xc0)[0]
        rva = pointer - self.base if pointer else 0
        if size >= 0xe6:
            delta, section = self.unpack("IH", cfg + 0xe0)
            if section:
                require(section <= len(self.sections), "invalid dynamic relocation section")
                start, raw_size, _ = self.sections[section - 1]
                require(delta < raw_size, "dynamic relocation offset outside section")
                rva = start + delta
        if not rva:
            return False
        version, total = self.unpack("II", self.span(rva, 8)[0])
        pos = self.span(rva, 8 + total)[0] + 8
        end = pos + total
        while pos < end:
            if version == 1:
                require(pos + 12 <= end, "truncated dynamic relocation")
                symbol, data = self.unpack("QI", pos)
                header = 12
            elif version == 2:
                require(pos + 24 <= end, "truncated v2 dynamic relocation")
                header, data, symbol = self.unpack("IIQ", pos)
                require(header >= 24, "invalid v2 dynamic relocation header")
            else:
                raise ValueError("unsupported dynamic relocation version")
            require(pos + header + data <= end, "dynamic relocation outside table")
            if symbol == 6 and data:
                return True
            pos += header + data
        return False

    def read_exports(self):
        rva, size = self.directory(0)
        exports = {}
        if not rva:
            return exports
        require(40 <= size <= self.size - rva, "invalid export directory")
        off = self.span(rva, 40)[0]
        base, count, named, functions, names, ordinals = self.unpack("6I", off + 16)
        funcs = self.span(functions, 4 * count)[0] if count else 0
        for index in range(count):
            target = self.unpack("I", funcs + 4 * index)[0]
            if not target:
                continue  # ordinal hole
            require(target < self.size, "export outside image")
            exports[base + index] = self.string(target) if rva <= target < rva + size else None
        if named:
            name_pos = self.span(names, 4 * named)[0]
            ord_pos = self.span(ordinals, 2 * named)[0]
            for i in range(named):
                index = self.unpack("H", ord_pos + 2 * i)[0]
                require(index < count, "invalid export ordinal")
                name = self.string(self.unpack("I", name_pos + 4 * i)[0])
                if base + index in exports:
                    exports[name] = exports[base + index]
        return exports

    def descriptors(self, delayed):
        rva, size = self.directory(13 if delayed else 1)
        if not rva:
            return
        step = 32 if delayed else 20
        require(step <= size <= self.size - rva, "invalid import directory")
        for i in range(size // step):
            off = self.span(rva + i * step, step)[0]
            row = self.unpack("8I" if delayed else "5I", off)
            if not any(row):
                return
            flags, name, _, iat, table = row[:5] if delayed else (1, row[3], 0, row[4], row[0])
            delta = 0 if flags & 1 else self.base
            dll = module(self.string(name - delta))
            table = (table or iat) - delta
            pos, limit = self.span(table, self.width)
            symbols = []
            flag = 1 << (8 * self.width - 1)
            while True:
                require(pos + self.width <= limit, "unterminated thunk list")
                value = self.unpack("Q" if self.width == 8 else "I", pos)[0]
                if not value:
                    break
                symbols.append(value & 0xffff if value & flag else self.string(value - delta + 2))
                pos += self.width
            if symbols:
                yield delayed, dll, symbols
        raise ValueError("unterminated import directory")


def ref(dll, symbol):
    return "%s!%s" % (dll, "#" + str(symbol) if isinstance(symbol, int) else symbol)


# BCD 2026-12-16. An alias is valid only on its actual loading route.
# Keep all default consumers and every other architecture strict. These
# edges are installed as a unit in WineProcessBridge before a launch.
OPTIONAL = {
    "msiexec-dual.exe": ("msi.dll",),
    "msi-optin.dll": ("mspatcha.dll", "odbccp32.dll", "sxs.dll", "rstrtmgr.dll"),
    "amstream-optin.dll": ("ddraw.dll",),
    "dxdiagn-optin.dll": ("ddraw.dll",),
    "icuin-optin.dll": ("icuuc.dll",),
    "sfc-optin.dll": ("sfc_os.dll",),
}


def inspect(folder, roots=BASE, all_forwarders=False):
    modules = {}
    errors = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.suffix.lower() not in SUFFIXES:
            continue
        name = path.name.lower()
        try:
            require(name not in modules, "case-insensitive filename collision")
            pe = PE(path)
            hybrid = pe.arch["kind"] == "ARM64X" and folder.name in ("aarch64-windows", "arm64ec-windows")
            require(hybrid or pe.machine in MACHINES[folder.name], "unexpected machine %#x" % pe.machine)
            modules[name] = pe
        except (OSError, ValueError, struct.error) as exc:
            errors.append("%s: %s" % (name, exc))
    schema = modules.get("apisetschema.dll")
    api = schema.api if schema else None
    if not api:
        errors.append("missing apisetschema.dll or .apiset section")
    missing_roots = sorted({module(r) for r in roots} - modules.keys())
    errors.extend("missing launch root " + name for name in missing_roots)
    counts = Counter()
    graph = defaultdict(set)
    problems = []

    def lookup(dll, source, count=True):
        target = api.lookup(dll, source) if api else dll
        if count and target != dll:
            counts["api_bindings"] += 1
        if (folder.name == "arm64ec-windows" and target not in modules
                and target in OPTIONAL.get(source, ())):
            alt = target[:-4] + "-optin.dll"
            if alt in modules:
                if count:
                    counts["route_bindings"] += 1
                return alt
        return target

    def resolve(source, dll, symbol, kind):
        chain = []
        seen = set()
        while True:
            target = lookup(dll, source)
            chain.append(ref(dll, symbol))
            if target and target != dll:
                chain.append(ref(target, symbol))
            if not target:
                return "empty API set", chain
            if (target, symbol) in seen:
                return "forwarder cycle", chain
            if target not in modules:
                return "missing forwarded DLL" if seen else "missing DLL", chain
            if kind == "static":
                graph[source].add(target)
            exports = modules[target].exports
            if symbol not in exports:
                return "missing export", chain
            forward = exports[symbol]
            if forward is None:
                return None
            if len(seen) >= 32:
                return "forwarder depth", chain
            seen.add((target, symbol))
            counts["forwarder_hops"] += 1
            name, sep, symbol = forward.rpartition(".")
            if not sep or not name or not symbol or (symbol.startswith("#") and not symbol[1:].isdigit()):
                return "invalid forwarder", chain + [forward]
            dll = module(name)
            if symbol.startswith("#"):
                symbol = int(symbol[1:])

    def issue(source, kind, problem, chain):
        problems.append({"importer": source, "kind": kind, "problem": problem, "chain": chain})

    for source, pe in modules.items():
        for delayed, dll, symbols in pe.imports:
            kind = "delay" if delayed else "static"
            counts[kind + "_dlls"] += 1
            counts[kind + "_symbols"] += len(symbols)
            target = lookup(dll, source, count=False)
            if target not in modules:
                chain = [dll] + ([target] if target and dll != target else [])
                issue(source, kind, "empty API set" if not target else "missing DLL", chain)
                continue
            for symbol in symbols:
                result = resolve(source, dll, symbol, kind)
                if result:
                    issue(source, kind, *result)
        if all_forwarders:
            for ordinal, forward in pe.exports.items():
                if isinstance(ordinal, int) and forward:
                    counts["forwarded_exports"] += 1
                    result = resolve(source, source, ordinal, "export")
                    if result:
                        issue(source, "export", *result)

    queue = deque(module(root) for root in roots)
    loaded = set()
    while queue:
        name = queue.popleft()
        if name in modules and name not in loaded:
            loaded.add(name)
            queue.extend(sorted(graph[name]))
    for p in problems:
        p["startup"] = p["kind"] == "static" and p["importer"] in loaded
    profiles = {name: pe.arch for name, pe in modules.items()}
    formats = Counter(p["kind"] if p["executable"] else "no-code" for p in profiles.values())
    return {"architecture": folder.name, "modules": len(modules), "api_sets": len(api.entries) if api else 0,
            "formats": dict(formats), "images": profiles,
            "counts": dict(counts), "startup_closure": sorted(loaded), "errors": errors, "issues": problems}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+")
    parser.add_argument("--root", action="append", help="replace default ntdll, kernel32 and kernelbase roots")
    parser.add_argument("--all-forwarders", action="store_true", help="also report unused forwarded exports")
    parser.add_argument("--strict", action="store_true", help="fail on delay and unused forwarder issues too")
    parser.add_argument("--summary", action="store_true", help="show architecture mix and issue counts")
    parser.add_argument("--json", action="store_true", help="include each file's machine, code types and issue chains")
    args = parser.parse_args(argv)
    reports = []
    for folder in args.directories:
        paths = [folder] if folder.name in MACHINES else [folder / name for name in MACHINES]
        for path in paths:
            if not path.is_dir():
                parser.error("missing PE directory " + str(path))
            reports.append(inspect(path, args.root or BASE, args.all_forwarders))
    failed = False
    for item in reports:
        issues = item["issues"]
        failed |= bool(item["errors"]) or any(args.strict or p["kind"] == "static" for p in issues)
        if args.json:
            continue
        counts = item["counts"]
        print("%s: %d PEs, %d API sets, %d static symbols, %d delayed, %d forwarder hops, %d launch modules" %
              (item["architecture"], item["modules"], item["api_sets"], counts.get("static_symbols", 0),
               counts.get("delay_symbols", 0), counts.get("forwarder_hops", 0), len(item["startup_closure"])))
        if args.summary:
            print("  code profiles: " + ", ".join("%s=%d" % pair for pair in sorted(item["formats"].items())))
            print("  ARM64X evidence: %d" % item["formats"].get("ARM64X", 0))
            print("  core: " + ", ".join(name + "=" + item["images"][name]["kind"]
                                        for name in BASE if name in item["images"]))
            print("  errors=%d, static=%d, startup=%d, delay=%d, forwarded exports=%d" %
                  (len(item["errors"]), sum(p["kind"] == "static" for p in issues),
                   sum(p["startup"] for p in issues), sum(p["kind"] == "delay" for p in issues),
                   sum(p["kind"] == "export" for p in issues)))
            continue
        for error in item["errors"]:
            print("  ERROR", error)
        for p in issues:
            print("  %s%s %s: %s -> %s" % (p["kind"], " (startup)" if p["startup"] else "",
                                             p["problem"], p["importer"], " -> ".join(p["chain"])))
    if args.json:
        print(json.dumps(reports, indent=2, sort_keys=True))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
