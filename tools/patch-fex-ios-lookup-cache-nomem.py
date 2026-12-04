#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Make ARM64EC thread startup report a failed lookup-cache allocation."""

from pathlib import Path
import sys

MARKER = "BCD lookup-cache allocation guard"
LOOKUP = "FEXCore/Source/Interface/Core/LookupCache.cpp"
CORE = "FEXCore/Source/Interface/Core/Core.cpp"
EDITS = {
    LOOKUP: [
        ('    LOGMAN_THROW_A_FMT(AllocationBase != -1ULL, "Failed to allocate L1-only LookupCache");',
         '#ifndef FEX_IOS_HOST\n'
         '    LOGMAN_THROW_A_FMT(AllocationBase != -1ULL, "Failed to allocate L1-only LookupCache");\n'
         '#endif'),
        ('    LOGMAN_THROW_A_FMT(AllocationBase != -1ULL, "Failed to allocate PagePointer");',
         '#ifndef FEX_IOS_HOST\n'
         '    LOGMAN_THROW_A_FMT(AllocationBase != -1ULL, "Failed to allocate PagePointer");\n'
         '#endif'),
        ('  // Disable THP on whatever we actually mapped.',
         '#ifdef FEX_IOS_HOST\n'
         '  // ' + MARKER + ': VirtualAlloc can return NULL when the arena is full.\n'
         '  if (!AllocationBase || AllocationBase == static_cast<uintptr_t>(-1)) {\n'
         '    LogMan::Msg::EFmt("[TI-IC] lookup cache unavailable ({} bytes), refusing thread startup", AllocationSize);\n'
         '    AllocationBase = 0;\n'
         '    L1Pointer = 0;\n'
         '    return;\n'
         '  }\n'
         '#endif\n\n'
         '  // Disable THP on whatever we actually mapped.'),
        ('LookupCache::~LookupCache() {\n',
         'LookupCache::~LookupCache() {\n'
         '#ifdef FEX_IOS_HOST\n'
         '  if (!AllocationBase) {\n'
         '    return;\n'
         '  }\n'
         '#endif\n'),
    ],
    CORE: [
        ('  Thread->LookupCache = fextl::make_unique<FEXCore::LookupCache>(this);\n',
         '  Thread->LookupCache = fextl::make_unique<FEXCore::LookupCache>(this);\n'
         '#ifdef FEX_IOS_HOST\n'
         '  if (!Thread->LookupCache->GetL1Pointer()) { // ' + MARKER + '\n'
         '    return;\n'
         '  }\n'
         '#endif\n'),
        ('  InitializeCompiler(Thread);\n',
         '  InitializeCompiler(Thread);\n'
         '#ifdef FEX_IOS_HOST\n'
         '  if (!Thread->LookupCache->GetL1Pointer()) {\n'
         '    delete Thread;\n'
         '    return nullptr; // the ARM64EC caller unwinds with STATUS_NO_MEMORY\n'
         '  }\n'
         '#endif\n'),
    ],
}


def patch(root):
    changes = {}
    for file, edits in EDITS.items():
        path = root / file
        source = path.read_text()
        if MARKER in source:
            if not all(new in source for _, new in edits):
                raise ValueError(f"incomplete lookup-cache guard in {file}")
            continue
        for old, new in edits:
            if source.count(old) != 1:
                raise ValueError(f"lookup-cache guard anchor changed in {file}: {old.strip()}")
            source = source.replace(old, new, 1)
        changes[path] = source
    for path, source in changes.items():
        path.write_text(source)
    return bool(changes)


if __name__ == "__main__":
    try:
        changed = patch(Path(sys.argv[1]))
    except (OSError, ValueError, IndexError) as error:
        sys.exit(f"patch-fex-ios-lookup-cache-nomem: {error}")
    print("FEX ARM64EC lookup-cache allocation guard " + ("added" if changed else "already applied"))
