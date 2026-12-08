#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Expose api-ms-win-core-memory-l1-1-7 (VirtualAlloc2 / MapViewOfFile3) through apisetschema and ntdll.

Usage: patch-wine-apiset-memory-1-1-7.py WINE-ROOT   (idempotent; refuses moved anchors)
"""
from pathlib import Path
import sys

SPEC_REL = "dlls/apisetschema/apisetschema.spec"
SPEC_OLD = "apiset api-ms-win-core-memory-l1-1-4 = kernelbase.dll"
SPEC_NEW = "apiset api-ms-win-core-memory-l1-1-7 = kernelbase.dll"

LOADER_REL = "dlls/ntdll/loader.c"
HELPER_MARKER = "/* madeira-bcd (OpenSmash, memory-l1-1-7): match equal or older API-set revision */"
HELPER_HEAD = "NTSTATUS WINAPI ApiSetQueryApiSetPresenceEx( const UNICODE_STRING *name, BOOLEAN *in_schema, BOOLEAN *present )\n"
HELPER_DEF = HELPER_MARKER + """
static BOOL apiset_name_matches( const WCHAR *schema, ULONG schema_bytes,
                                 const WCHAR *req, ULONG req_len )
{
    ULONG schema_len = schema_bytes / sizeof(WCHAR);
    ULONG schema_dash, req_dash, i;
    ULONG schema_rev = 0, req_rev = 0;

    if (schema_len == req_len && !wcsnicmp( schema, req, req_len )) return TRUE;
    schema_dash = schema_len;
    while (schema_dash > 0 && schema[schema_dash - 1] != '-') schema_dash--;
    req_dash = req_len;
    while (req_dash > 0 && req[req_dash - 1] != '-') req_dash--;
    if (!schema_dash || schema_dash != req_dash) return FALSE;
    if (schema_dash == schema_len || req_dash == req_len) return FALSE;
    if (wcsnicmp( schema, req, schema_dash )) return FALSE;
    for (i = schema_dash; i < schema_len; i++)
    {
        if (schema[i] < '0' || schema[i] > '9') return FALSE;
        schema_rev = schema_rev * 10 + (schema[i] - '0');
    }
    for (i = req_dash; i < req_len; i++)
    {
        if (req[i] < '0' || req[i] > '9') return FALSE;
        req_rev = req_rev * 10 + (req[i] - '0');
    }
    return req_rev <= schema_rev;
}

"""
CMP_OLD = """    /* the name must match exactly */
    *in_schema = (entry->NameLength == name->Length &&
                  !wcsnicmp( (WCHAR *)((char *)map + entry->NameOffset), name->Buffer, len ));"""
CMP_NEW = """    *in_schema = apiset_name_matches( (WCHAR *)((char *)map + entry->NameOffset), entry->NameLength,
                                      name->Buffer, len );"""


def patch_spec(src):
    if SPEC_NEW in src and SPEC_OLD not in src:
        return src
    if src.count(SPEC_OLD) != 1 or SPEC_NEW in src:
        raise ValueError("expected one api-ms-win-core-memory-l1-1-4 line in apisetschema.spec")
    return src.replace(SPEC_OLD, SPEC_NEW, 1)


def patch_loader(src):
    if HELPER_MARKER in src:
        if src.count(HELPER_DEF + HELPER_HEAD) != 1 or src.count(CMP_NEW) != 1:
            raise ValueError("partial or changed apiset presence patch in ntdll/loader.c")
        return src
    if src.count(HELPER_HEAD) != 1:
        raise ValueError("ApiSetQueryApiSetPresenceEx signature not found once in ntdll/loader.c")
    if src.count(CMP_OLD) != 1:
        raise ValueError("exact-match check not found once in ApiSetQueryApiSetPresenceEx")
    if src.index(CMP_OLD) < src.index(HELPER_HEAD):
        raise ValueError("exact-match check precedes ApiSetQueryApiSetPresenceEx")
    return src.replace(HELPER_HEAD, HELPER_DEF + HELPER_HEAD, 1).replace(CMP_OLD, CMP_NEW, 1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: patch-wine-apiset-memory-1-1-7.py WINE-ROOT")
    wine = Path(sys.argv[1])
    spec_path = wine / SPEC_REL
    loader_path = wine / LOADER_REL
    try:
        spec_orig = spec_path.read_text()
        spec_next = patch_spec(spec_orig)
        loader_orig = loader_path.read_text()
        loader_next = patch_loader(loader_orig)
    except (OSError, ValueError) as error:
        sys.exit(f"patch-wine-apiset-memory-1-1-7: {error}")
    changed = False
    if spec_next != spec_orig:
        spec_path.write_text(spec_next)
        changed = True
    if loader_next != loader_orig:
        loader_path.write_text(loader_next)
        changed = True
    print("patch-wine-apiset-memory-1-1-7:", "patched" if changed else "already in")
