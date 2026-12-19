#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check the actual i386 PE layouts used by the Wine 12 ASF and WMV adapters."""
import argparse
from pathlib import Path
import struct
import subprocess

# Each value is (size, nested member offsets). Check both SDKs. The corresponding
# iOS assertions are compiled as part of the Unix library, not against PE types.
LAYOUTS = {
    "winedmo": {
        "process_attach_params": (16, {"read_callback": 8}),
        "stream_context": (32, {"capacity": 24, "size": 28, "buffer": 32}),
        "seek_callback_params": (24, {"context": 8, "offset": 16}),
        "read_callback_params": (24, {"context": 8, "size": 16}),
        "media_type": (32, {"format_size": 16, "format": 24}),
        "sample": (48, {"dts": 8, "pts": 16, "duration": 24, "size": 32, "data": 40}),
        "demuxer_create_params": (288, {"url": 0, "context": 4, "demuxer": 8,
                                      "mime_type": 16, "stream_count": 272, "duration": 280}),
        "demuxer_destroy_params": (16, {"context": 8}),
        "demuxer_read_params": (64, {"stream": 8, "sample": 16}),
        "demuxer_seek_params": (16, {"timestamp": 8}),
        "demuxer_stream_type_params": (48, {"stream": 8, "media_type": 16}),
        "demuxer_stream_lang_params": (48, {"buffer": 12}),
        "demuxer_stream_name_params": (272, {"buffer": 12}),
    },
    "winegstreamer": {
        "wg_media_type": (24, {"format_size": 16, "u": 20}),
        "wg_sample": (48, {"flags": 20, "max_size": 24, "size": 28, "stride": 32, "data": 40}),
        "wg_transform_create_params": (80, {"input_type": 8, "output_type": 32, "attrs": 56}),
        "wg_transform_push_data_params": (16, {"sample": 8, "result": 12}),
        "wg_transform_read_data_params": (16, {"sample": 8, "result": 12}),
        "wg_transform_get_output_type_params": (32, {"media_type": 8}),
        "wg_transform_set_output_type_params": (32, {"media_type": 8}),
    },
}
SLOTS = {
    "winedmo": (0, "process_attach demuxer_check demuxer_create demuxer_destroy demuxer_read "
                  "demuxer_seek demuxer_stream_lang demuxer_stream_name demuxer_stream_type"),
    "winegstreamer": (20, "wg_transform_create wg_transform_destroy wg_transform_get_output_type "
                          "wg_transform_set_output_type wg_transform_push_data wg_transform_read_data "
                          "wg_transform_get_status wg_transform_drain wg_transform_flush wg_transform_notify_qos"),
}


def check_abi(build, name):
    code = ['#include <stdarg.h>', '#include <stddef.h>', '#include "unixlib.h"', 'C_ASSERT(sizeof(void *) == 4);']
    for tag, (size, offsets) in LAYOUTS[name].items():
        code.append(f"C_ASSERT(sizeof(struct {tag}) == {size});")
        for field, offset in offsets.items():
            code.append(f"C_ASSERT(offsetof(struct {tag}, {field}) == {offset});")
    start, names = SLOTS[name]
    for slot, func in enumerate(names.split(), start=start):
        code.append(f"C_ASSERT(unix_{func} == {slot});")
    subprocess.run(["i686-w64-mingw32-gcc", "--no-default-config", "-target", "i686-windows",
                    "-D_UCRT", "-D__WINESRC__", "-D__WINE_PE_BUILD", "-I" + str(Path("../dlls") / name),
                    "-Iinclude", "-I../include", "-I../include/msvcrt", "-fsyntax-only", "-x", "c", "-"],
                   cwd=build, input="\n".join(code) + "\n", text=True, check=True)
    return len(code) - 3


def check_asf(dll):
    data = dll.read_bytes()
    if not data.startswith(b"MZ") or len(data) < 64:
        raise SystemExit("Invalid i386 ASF image")
    offset, = struct.unpack_from("<I", data, 60)
    if (data[offset:offset + 6] != b"PE\0\0\x4c\x01" or
            data[offset + 24:offset + 26] != b"\x0b\x01" or
            b"mfasfsrcsnk-winedmo-v1 madeira-bcd" not in data or
            b"winedmo.dll\0" not in data.lower()):
        raise SystemExit("Expected the BCD i386 ASF source with winedmo")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="Wine build-i386 directory")
    parser.add_argument("--dll", type=Path, help="Check the finished i386 ASF DLL too")
    args = parser.parse_args()
    count = sum(check_abi(args.build, name) for name in LAYOUTS)
    if args.dll:
        check_asf(args.dll)
    print(f"wine12: {count} i386 media layout and entry-point checks passed")


if __name__ == "__main__":
    main()
