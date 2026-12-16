#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Identify whether an unreadable local Metal buffer is missing or has no CPU mapping."""

from pathlib import Path
import sys


PATH = Path("dxmt/src/winemetal/unix/winemetal_unix.c")
ALLOC = """  params->ret = (obj_handle_t)buffer;
  info->gpu_address = [buffer gpuAddress];"""
ALLOC_LOG = """#if TARGET_OS_IOS
  if (!buffer && info->length) {
    static _Atomic unsigned reports;
    if (atomic_fetch_add_explicit(&reports, 1, memory_order_relaxed) < 8)
      fprintf(stderr, "[wmt-buffer] local allocation failed length=%llu options=0x%llx placed=%d\\n",
              (unsigned long long)info->length, (unsigned long long)info->options, suppliedMemory);
  }
#endif
"""
BEGIN = """  struct WMTBufferInfo *info = params->info.ptr;
  id<MTLBuffer> buffer;
  if (info->memory.ptr) {"""
BEGIN_LOG = """  struct WMTBufferInfo *info = params->info.ptr;
#if TARGET_OS_IOS
  const int suppliedMemory = info->memory.ptr != NULL;
#endif
  id<MTLBuffer> buffer;
  if (info->memory.ptr) {"""
COPY = "  memcpy((void *)((char *)[(id<MTLBuffer>)params->buffer contents] + params->offset), params->data.ptr, params->length);"
COPY_LOG = """  id<MTLBuffer> local = (id<MTLBuffer>)params->buffer;
  char *contents = [local contents];
#if TARGET_OS_IOS
  if (!contents && params->length) {
    static _Atomic unsigned reports;
    if (atomic_fetch_add_explicit(&reports, 1, memory_order_relaxed) < 8)
      fprintf(stderr, "[wmt-buffer] local update unavailable buffer=%s storage=%lu capacity=%llu offset=%llu length=%llu\\n",
              local ? "no-CPU-mapping" : "missing", (unsigned long)[local storageMode], (unsigned long long)[local length],
              (unsigned long long)params->offset, (unsigned long long)params->length);
  }
#endif
  memcpy(contents + params->offset, params->data.ptr, params->length);"""


def patch(source):
    allocation = source.count(ALLOC_LOG)
    update = source.count(COPY_LOG)
    if allocation == update == 1 and source.count(BEGIN_LOG) == 1:
        return source
    if allocation or update or any(source.count(anchor) != 1 for anchor in (BEGIN, ALLOC, COPY)):
        raise ValueError("local Metal buffer diagnostics could not match the DXMT source")
    return source.replace(BEGIN, BEGIN_LOG).replace(ALLOC, ALLOC_LOG + ALLOC).replace(COPY, COPY_LOG)


def main():
    try:
        source = PATH.read_text()
        result = patch(source)
        if result != source:
            PATH.write_text(result)
    except (OSError, ValueError) as exc:
        sys.exit(f"{Path(__file__).name}: {exc}")
    print("WineMetal buffer diagnostics " + ("applied" if result != source else "already applied"))


if __name__ == "__main__":
    main()
