#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""FEX ARM64EC: emit #memmove$exit_thunk so #memmove cannot jump to ImageBase+0 ("MZ") (Issue #112).

Disassembly of libarm64ecfex.dll (xtajit64.dll) in BCD 0.1.1009 showed that out
of every ARM64EC import stub in the module, #memmove alone was linked with a
NULL exit thunk (relocated to ImageBase + 0x0, the PE "MZ" header):

  00000001801fbd08 <#memmove>:
    adrp x16, __imp_memmove ; ldr x16, [x16, #0x2f8] ; br x16
    adrp x11, __imp_aux_memmove ; ldr x11, [x11, #0x2f8]
    adrp x10, 0x180000000       ; <-- ImageBase + 0x0 ("MZ")!
    add  x10, x10, #0x0
    b    __icall_helper_arm64ec

Why: Clang lowers C++ std::char_traits / fmt memmove calls through @llvm.memmove
without generating a #memmove$exit_thunk alias to $iexit_thunk$cdecl$i8$i8i8i8,
whereas memcpy and memset had explicit non-intrinsic references. In Football
Manager 27 (thebcd69/bcd-games#112, bookun97), LogMan::Msg::MFmtImpl called
#memmove (lr=libarm64ecfex+0x11d398) and took the call-checker fallback straight
into libarm64ecfex.dll+0x0, faulting on 0x785a4d ("MZx\\0") while holding fexlock.

Anchoring explicit no_builtin("memmove", "memcpy", "memset") calls in
FEX/Source/Windows/ARM64EC/Module.cpp makes Clang emit #memmove$exit_thunk (and
keeps #memcpy$exit_thunk / #memset$exit_thunk) as standard aliases to
$iexit_thunk$cdecl$i8$i8i8i8 with zero runtime cost.

Applied by tools/build-xtajit64.sh to every pin (Module.cpp is restored after
the build); idempotent, all-or-nothing, fails by name when an anchor moves.
Usage: patch-fex-ios-memmove-exit-thunk.py FEX-ROOT
"""
from pathlib import Path
import sys

MARKER = "memmove-exit-thunk-v1 madeira-bcd"

ANCHOR = "void ProcessTerm(HANDLE Handle, BOOL After, NTSTATUS Status)"
SNIPPET = (
    "#if defined(ARCHITECTURE_arm64ec) && defined(__clang__)\n"
    "// " + MARKER + " (thebcd69/bcd-games#112): Clang lowers C++ memmove calls via\n"
    "// @llvm.memmove without emitting #memmove$exit_thunk, causing lld-link to patch\n"
    "// x10 = ImageBase+0 (\"MZ\") in #memmove's ARM64EC import stub. Explicit\n"
    "// no_builtin calls force Clang to emit the standard $iexit_thunk$cdecl$i8$i8i8i8\n"
    "// aliases for memmove, memcpy, and memset with zero runtime overhead.\n"
    "__attribute__((used, noinline, no_builtin(\"memmove\", \"memcpy\", \"memset\")))\n"
    "static void IosAnchorBuiltinExitThunks(void* Dst, const void* Src, int Val, size_t Count) {\n"
    "  (void)memmove(Dst, Src, Count);\n"
    "  (void)memcpy(Dst, Src, Count);\n"
    "  (void)memset(Dst, Val, Count);\n"
    "}\n"
    "#endif\n\n"
)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.strip().splitlines()[-1])
    path = Path(sys.argv[1]) / "Source/Windows/ARM64EC/Module.cpp"
    src = path.read_text()
    if MARKER in src:
        print("ARM64EC/Module.cpp: #memmove$exit_thunk anchor is already in; nothing to do")
        return
    if src.count(ANCHOR) != 1:
        sys.exit("patch-fex-ios-memmove-exit-thunk: ProcessTerm anchor not found once (FEX changed)")
    out = src.replace(ANCHOR, SNIPPET + ANCHOR, 1)
    path.write_text(out)
    print("ARM64EC/Module.cpp: anchored #memmove$exit_thunk (plus memcpy/memset) for ARM64EC")


if __name__ == "__main__":
    main()
