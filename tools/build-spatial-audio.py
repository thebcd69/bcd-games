#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Build only a sibling mmdevapi-spatial.dll in a configured iOS Wine PE tree.

Use Wine's own compile and link rules with temporary sources and outputs. Never edit
the normal source, object files or shipped mmdevapi.dll. The C additions below are
also licensed under LGPL-2.1-or-later, as are Wine's original sources.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MACHINES = {"arm64ec": "ARM64EC", "aarch64": "ARM64", "i386": "I386"}
VARIANT = "mmdevapi-spatial.dll"
STAMP = "/* Modified by BCD on 2026-12-16 for iOS spatial stream lifetime. LGPL-2.1-or-later. */\n"


def once(src, old, new):
    if src.count(old) != 1:
        raise ValueError(f"mmdevapi source or recipe changed at {old[:70]!r}")
    return src.replace(old, new)


def spatial_source(src):
    src = STAMP + src
    src = once(src, "    LONG ref;\n    CRITICAL_SECTION lock;", """    LONG ref;
    LONG storage_refs; /* One owner until teardown returns, plus one per object. */
    BOOL invalidated; /* Protected by lock, as are objects and update_frames. */
    CRITICAL_SECTION lock;""")
    src = once(src, "        obj->update_frames = ~0;", """        obj->storage_refs = 1;
        obj->update_frames = ~0;""")
    start = "static ULONG WINAPI SAO_Release(ISpatialAudioObject *iface)"
    src = once(src, start, """static void spatial_storage_release(SpatialAudioStreamImpl *stream)
{
    if (!InterlockedDecrement(&stream->storage_refs))
    {
        DeleteCriticalSection(&stream->lock);
        free(stream);
    }
}

""" + start)
    src = once(src, "        ISpatialAudioObjectRenderStream_Release(&This->sa_stream->ISpatialAudioObjectRenderStream_iface);",
               "        spatial_storage_release(This->sa_stream);")
    src = once(src, "    if(This->sa_stream->update_frames == ~0){", """    if (This->sa_stream->invalidated)
    {
        static LONG reported;
        LeaveCriticalSection(&This->sa_stream->lock);
        if (buffer) *buffer = NULL;
        if (bytes) *bytes = 0;
        if (!InterlockedExchange(&reported, 1))
            MESSAGE("[bcd-spatial] late GetBuffer invalidated\\n");
        return SPTLAUDCLNT_E_RESOURCES_INVALIDATED;
    }

    if(This->sa_stream->update_frames == ~0){""")
    src = once(src, """        IAudioClient_Stop(This->client);
        if(This->update_frames != ~0 && This->update_frames > 0)
            IAudioRenderClient_ReleaseBuffer(This->render, This->update_frames, 0);""", """        static LONG reports;
        UINT32 frames;
        BOOL retained;

        /* Serialize with GetBuffer. The owner reference keeps the lock alive
         * if a notification callback releases an object during teardown. */
        EnterCriticalSection(&This->lock);
        This->invalidated = TRUE;
        frames = This->update_frames;
        This->update_frames = ~0u;
        retained = !list_empty(&This->objects);
        LeaveCriticalSection(&This->lock);

        /* Never join the timer or invoke external COM code under this lock. */
        IAudioClient_Stop(This->client);
        if (frames && frames != ~0u)
            IAudioRenderClient_ReleaseBuffer(This->render, frames, 0);""")
    src = once(src, """        DeleteCriticalSection(&This->lock);
        ISpatialAudioClient_Release(&This->sa_client->ISpatialAudioClient_iface);
        free(This);""", """        ISpatialAudioClient_Release(&This->sa_client->ISpatialAudioClient_iface);
        if (InterlockedIncrement(&reports) <= 16)
            MESSAGE("[bcd-spatial] client released retained=%d pending=%u\\n",
                    retained, frames == ~0u ? 0 : frames);
        spatial_storage_release(This);""")
    src = once(src, """    LIST_FOR_EACH_ENTRY(obj, &This->objects, SpatialAudioObjectImpl, entry){
        if(obj->static_idx == AudioObjectType_to_index(type))
            return SPTLAUDCLNT_E_OBJECT_ALREADY_ACTIVE;
    }

    obj = calloc(1, sizeof(*obj));""", """    /* Duplicate check and insertion must be atomic with respect to both
     * another activation and a last release removing the list entry. */
    EnterCriticalSection(&This->lock);
    if (This->invalidated)
    {
        LeaveCriticalSection(&This->lock);
        return SPTLAUDCLNT_E_RESOURCES_INVALIDATED;
    }
    LIST_FOR_EACH_ENTRY(obj, &This->objects, SpatialAudioObjectImpl, entry){
        if(obj->static_idx == AudioObjectType_to_index(type))
        {
            LeaveCriticalSection(&This->lock);
            return SPTLAUDCLNT_E_OBJECT_ALREADY_ACTIVE;
        }
    }

    obj = calloc(1, sizeof(*obj));
    if (!obj)
    {
        LeaveCriticalSection(&This->lock);
        return E_OUTOFMEMORY;
    }""")
    src = once(src, """    SAORS_AddRef(&This->ISpatialAudioObjectRenderStream_iface);

    obj->buf = calloc(This->period_frames, This->sa_client->object_fmtex.Format.nBlockAlign);

    EnterCriticalSection(&This->lock);""", """    obj->buf = calloc(This->period_frames, This->sa_client->object_fmtex.Format.nBlockAlign);
    if (!obj->buf && This->period_frames)
    {
        LeaveCriticalSection(&This->lock);
        free(obj);
        return E_OUTOFMEMORY;
    }
    InterlockedIncrement(&This->storage_refs);""")
    return src


def private_sources(sources, arch):
    spatial = spatial_source((sources / "spatialaudio.c").read_text())
    main = STAMP + (sources / "main.c").read_text()
    ident = hashlib.sha256((main + spatial + (sources / "client.c").read_text()).encode()).hexdigest()[:16]
    marker = f"mmdevapi-spatial/v1/{arch}/{ident}"
    anchor = "HRESULT WINAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, LPVOID *ppv)\n{\n    unsigned int i = 0;"
    main = once(main, anchor, anchor + f"""
    static LONG reported;
    if (!InterlockedExchange(&reported, 1))
        MESSAGE("[bcd-spatial] loaded {marker} pid=%lx\\n", GetCurrentProcessId());""")
    return {"main": main, "spatialaudio": spatial}, marker


def signature(path, tool):
    output = subprocess.check_output([tool, "--file-headers", "--coff-exports", path], text=True)
    machine = re.search(r"Machine:\s+IMAGE_FILE_MACHINE_(\w+)", output)
    exports = re.findall(r"Ordinal: (\d+)\s+Name:[ \t]*([^\n]*)\s+RVA: (0x[0-9a-fA-F]+)", output)
    if not machine or not any(n == "DllGetClassObject" and int(rva, 16) for _, n, rva in exports):
        raise ValueError(f"invalid mmdevapi PE or exports in {path}")
    return machine[1], [(o, n, bool(int(rva, 16))) for o, n, rva in exports]


def prepared_tree(build, arch, temp):
    """Extract only MMDevAPI recipes. All tools run in an isolated build directory."""
    src = build.parent
    work = temp / "build"
    folder = f"dlls/mmdevapi/{arch}-windows"
    target = f"{folder}/mmdevapi.dll"
    (work / folder).mkdir(parents=True)
    (temp / "include").symlink_to(src / "include")
    (temp / "dlls").symlink_to(src / "dlls")
    (work / "include").symlink_to(build / "include")
    if (build / "tools").exists():
        (work / "tools").symlink_to(build / "tools")

    rules = (build / "Makefile").read_text().replace("\\\n", " ")
    lines = [line for line in rules.splitlines()
             if line.startswith((arch + "_CC = ", arch + "_CFLAGS = ", arch + "_LDFLAGS = "))]
    if len(lines) != 3:
        raise ValueError(f"expected configured {arch} compiler and flags")

    def add(name, dependencies=""):
        command = recipe(rules, name)
        lines.append(f"{name}: {dependencies}\n\t{command}")
        return command

    # A minimal aarch64 cache lacks the audio IDL headers and the winmm import
    # library. Generate these with this architecture's tools, outside its cache.
    headers = sorted({word for line in rules.splitlines() if line.startswith(folder + "/")
                      for word in line.split() if re.fullmatch(r"include/[A-Za-z0-9_]+\.h", word)
                      and not (build / word).is_file()})
    if headers:
        (work / "private").mkdir()
        for header in headers:
            lines.append(f"private/{Path(header).name}:\n\t{recipe(rules, header)}")
    dependencies = []
    link = recipe(rules, target)
    for name in link.split():
        if name.startswith(folder + "/") and name.endswith((".o", ".res")):
            command = recipe(rules, name)
            if headers:
                command = command.replace("-Iinclude ", "-Iprivate -Iinclude ")
            needs = " ".join("private/" + Path(h).name for h in headers)
            lines.append(f"{name}: {needs}\n\t{command}")
            dependencies.append(name)
        elif name.startswith(("dlls/", "libs/")) and name.endswith(".a"):
            private = work / name
            private.parent.mkdir(parents=True, exist_ok=True)
            if (build / name).is_file():
                private.symlink_to(build / name)
            elif name == f"dlls/winmm/{arch}-windows/libwinmm.a":
                add(name)
                dependencies.append(name)
            else:
                raise FileNotFoundError(build / name)
    add(target, " ".join(dependencies))
    (work / "Makefile").write_text("\n".join(lines) + "\n")
    return work


def recipe(rules, name):
    row = re.search("^" + re.escape(name) + r":[^\n]*\n\t([^\n]+)$", rules, re.M)
    if not row or row[1].count("$@") != 1:
        raise ValueError(f"missing Wine rule for {name}")
    return row[1]


def build_variant(build, arch, ship, mingw):
    build, ship = build.resolve(), ship.resolve()
    sources = build.parent / "dlls/mmdevapi"
    units, marker = private_sources(sources, arch)
    folder = f"dlls/mmdevapi/{arch}-windows"
    target = f"{folder}/mmdevapi.dll"
    stock = ship / "mmdevapi.dll"
    stock_bytes = stock.read_bytes()
    env = dict(os.environ, PATH=str(mingw) + os.pathsep + os.environ["PATH"])

    # In particular aarch64 mmdevapi may not be part of the normal fresh set.
    subprocess.run(["make", "-C", build, "-j4", target], check=True, env=env)
    rules = (build / "Makefile").read_text().replace("\\\n", " ")

    # Isolate every modified file, even when make or the linker fails.
    with tempfile.TemporaryDirectory(prefix="bcd-spatial-") as tmp:
        out = Path(tmp).resolve()
        if re.search(r"[^A-Za-z0-9_./-]", str(out)):
            raise ValueError("the PE build needs a make-safe TMPDIR")
        link = recipe(rules, target)
        extra = ""
        objects = []
        for unit, content in units.items():
            source = out / f"{unit}.c"
            source.write_text(content)
            obj = f"{folder}/{unit}.o"
            private = out / f"{unit}.o"
            objects.append(str(private))
            compile_rule = once(recipe(rules, obj), f"../dlls/mmdevapi/{unit}.c", str(source))
            link = once(link, obj, str(private))
            extra += f"{private}:\n\t{compile_rule}\n"
        dll = out / "mmdevapi.dll"
        extra += f"{dll}: {' '.join(objects)}\n\t{link}\n"
        subprocess.run(["make", "-C", build, "-o", "Makefile", "-f", "Makefile", "-f", "-", dll],
                       text=True, input=extra, env=env, check=True)
        result = out / VARIANT
        if arch == "i386":
            subprocess.run([mingw / "llvm-strip", "--strip-debug", "-o", result, dll], check=True)
        else:
            subprocess.run([sys.executable, ROOT / "tools/wine-fresh-pe.py", "finish", dll, result,
                            mingw / "llvm-strip", "--keep-symbols"], check=True)
        machine, exports = signature(result, mingw / "llvm-readobj")
        data = result.read_bytes()
        if (machine != MACHINES[arch] or (machine, exports) != signature(stock, mingw / "llvm-readobj")
                or marker.encode() not in data or b"[bcd-spatial] client released" not in data
                or b"mmdevapi-spatial/v1/" in stock_bytes or stock.read_bytes() != stock_bytes):
            raise ValueError(f"{arch} MMDevAPI architecture, exports, markers or stock file changed")
        # A failed invocation cannot silently select a stale variant. CI stops on any failure.
        with tempfile.NamedTemporaryFile(dir=ship, delete=False) as temp:
            temp.write(data)
        Path(temp.name).replace(ship / VARIANT)
        print(f"{marker} sha256={hashlib.sha256(data).hexdigest()}")


def verify_ipa(ipa, app):
    with zipfile.ZipFile(ipa) as archive:
        for arch in MACHINES:
            for name in ("mmdevapi.dll", VARIANT):
                rel = f"{arch}-windows/{name}"
                entries = [n for n in archive.namelist() if re.fullmatch(r"Payload/[^/]+\.app/" + re.escape(rel), n)]
                if len(entries) != 1:
                    raise ValueError(f"expected one IPA resource at {rel}")
                data = archive.read(entries[0])
                marker = f"mmdevapi-spatial/v1/{arch}/".encode()
                if (data != (app / rel).read_bytes() or not data
                        or (name == VARIANT) != (marker in data)):
                    raise ValueError(f"IPA mismatch for {rel}")
                print(f"{rel} sha256={hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=tuple(MACHINES))
    parser.add_argument("--build", type=Path)
    parser.add_argument("--ship", type=Path)
    parser.add_argument("--prepared", action="store_true",
                        help="use a configured Wine cache as read-only input and build all MMDevAPI objects privately")
    parser.add_argument("--ipa", type=Path)
    parser.add_argument("--app", type=Path, default=ROOT / "app/Madeira")
    args = parser.parse_args()
    if args.ipa:
        verify_ipa(args.ipa, args.app)
    elif args.arch and args.build and args.ship:
        tc = Path(os.getenv("MINGW", ROOT / "toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin"))
        if args.prepared:
            with tempfile.TemporaryDirectory(prefix="bcd-mmdevapi-") as tmp:
                build = prepared_tree(args.build.resolve(), args.arch, Path(tmp).resolve())
                build_variant(build, args.arch, args.ship, tc.resolve())
        else:
            build_variant(args.build, args.arch, args.ship, tc.resolve())
    else:
        parser.error("supply --arch, --build and --ship, or --ipa")
