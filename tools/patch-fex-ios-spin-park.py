#!/usr/bin/env python3
"""Move a game's endless spin threads to background priority (opt-in).

Persona 5 Royal's protection layer starts two threads at P5R.exe+0x6a3f0e0.
Each one sets a flag to 1 and then runs `pause; jmp` back to the pause for as
long as the game runs: a loop with no exit condition, which keeps one core
busy per thread. A PC has cores to spare; an iPhone has two performance cores,
and these two threads compete with the game's main and render threads for
them. In a 158 s session both ran at 399/400 duty while the main thread was the
bottleneck (GPU ~30 % busy at 33-40 FPS).

With MADEIRA_FEX_PARK_RIP=<hex>[,<hex>...] (up to 8 guest addresses), a thread
whose first block is at one of the addresses (its own lookup cache misses, so
CompileBlock runs on that thread) puts ITSELF in the Darwin background state:
setpriority(PRIO_DARWIN_THREAD, 0, PRIO_DARWIN_BG). It keeps running exactly
the same code, only at the lowest priority on the efficiency cores. Nothing the
game can observe changes. Unset: nothing changes and no syscall is made.

Raw BSD syscall (FEX is a Windows DLL with no libSystem import); x18, Wine's
TEB register on Darwin, is saved and restored around it. A failure is logged
and ignored.

Apply to the temporary ARM64EC build copy (tools/build-xtajit64.sh); the pinned
submodule is never updated. Refuses if an anchor is missing.
"""
from pathlib import Path
import sys

MARKER = "madeira-bcd: spin-park v1"
CORE = "FEXCore/Source/Interface/Core/Core.cpp"

FUNC_ANCHOR = "uintptr_t ContextImpl::CompileBlock(FEXCore::Core::CpuStateFrame* Frame, uint64_t GuestRIP, uint64_t MaxInst) {\n"
HELPER = """// """ + MARKER + """ (tools/patch-fex-ios-spin-park.py): MADEIRA_FEX_PARK_RIP.
#ifdef FEX_IOS_HOST
namespace {
struct SpinParkList {
  uint64_t Rip[8];
  int N;
};
const SpinParkList& SpinParkAddresses() {
  static const SpinParkList List = [] {
    SpinParkList L {};
    const char* Env = getenv("MADEIRA_FEX_PARK_RIP");
    while (Env && *Env && L.N < 8) {
      char* End = nullptr;
      const uint64_t V = strtoull(Env, &End, 16);
      if (End == Env) {
        break;
      }
      if (V) {
        L.Rip[L.N++] = V;
      }
      if (*End != ',' && *End != ';') {
        break;
      }
      Env = End + 1;
    }
    if (L.N) {
      LogMan::Msg::EFmt("[spin-park] madeira-bcd MADEIRA_FEX_PARK_RIP: {} address(es); threads starting there run in the background "
                        "state",
                        L.N);
    }
    return L;
  }();
  return List;
}
void SpinParkSelf(uint64_t GuestRIP) {
  register uint64_t X0 asm("x0") = 3;      // PRIO_DARWIN_THREAD
  register uint64_t X1 asm("x1") = 0;      // this thread
  register uint64_t X2 asm("x2") = 0x1000; // PRIO_DARWIN_BG
  register uint64_t X16 asm("x16") = 96;   // SYS_setpriority
  uint64_t Failed;
  asm volatile("mov x9, x18\\n"
               "svc #0x80\\n"
               "cset %[F], cs\\n"
               "mov x18, x9\\n"
               : "+r"(X0), "+r"(X1), "+r"(X2), "+r"(X16), [F] "=r"(Failed)
               :
               : "x9", "x17", "memory", "cc");
  LogMan::Msg::EFmt("[spin-park] thread starting at {:#x}: background state {}", GuestRIP,
                    Failed ? fextl::fmt::format("REFUSED (errno {})", X0) : fextl::string("on"));
}
} // namespace
#endif

"""

ENTRY_ANCHOR = """  auto Thread = Frame->Thread;
  FEXCORE_PROFILE_SCOPED("CompileBlock");
"""
ENTRY_NEW = ENTRY_ANCHOR + """#ifdef FEX_IOS_HOST
  // """ + MARKER + """: a thread's first block is compiled (or found) on that thread, through its own lookup cache.
  if (const auto& Park = SpinParkAddresses(); Park.N) {
    for (int i = 0; i < Park.N; ++i) {
      if (Park.Rip[i] == GuestRIP) {
        SpinParkSelf(GuestRIP);
        break;
      }
    }
  }
#endif
"""


def replace_once(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit(f"patch-fex-ios-spin-park: anchor '{what}' found {n} times (expected 1); not applied")
    return text.replace(old, new)


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: patch-fex-ios-spin-park.py <FEX tree>")
    path = Path(sys.argv[1]) / CORE
    text = path.read_text()
    if MARKER in text:
        print("FEX: spin-park already applied")
        return
    text = replace_once(text, FUNC_ANCHOR, HELPER + FUNC_ANCHOR, "CompileBlock definition")
    text = replace_once(text, ENTRY_ANCHOR, ENTRY_NEW, "CompileBlock entry")
    path.write_text(text)
    print("FEX: spin threads to the background state (MADEIRA_FEX_PARK_RIP)")


if __name__ == "__main__":
    main()
