#!/usr/bin/env python3
"""Let FEX's ARM64EC JIT use the Apple-core features the app's probe confirms.

BCD's app probes the device with sysctl and publishes FEX_MADEIRA_HOSTPROBE
(for example "CSSC=1,FRINTTS=1,RPRES=1,..."), but the iOS host-feature list in
Source/Windows/Common/CPUFeatures.cpp never sets three features recent Apple
cores have (all reported on an A19 Pro, iPhone18,2):

  * CSSC    - scalar CNT, CTZ, ABS, SMIN/SMAX/UMIN/UMAX: x86 POPCNT, TZCNT/BSF
              and min/max become single instructions instead of NEON round
              trips or compare-and-select sequences.
  * FRINTTS - FRINT32/64{X,Z}: x86 float-to-integer conversions and rounding
              with x86's out-of-range behaviour in fewer instructions.
  * RPRES   - 12-bit reciprocal (square root) estimates: RCPPS/RSQRTPS/RCPSS
              without a full-precision divide.

Like ml1231's LRCPC2, each is taken only from an explicit "=1" in the probe (a
wrong `true` is SIGILL), and only in the 64-bit module. The check is per
feature, at run time, not per device model: on a core without one the probe
reports "=0" or "?" (or there is no probe at all), the feature stays off and
FEX emits its ordinary instruction sequences, so the same module runs on every
supported iPhone and iPad. ECV and WFXT are left
alone (timer and wait instructions; little to gain, and EL0 access on iOS is
not proved). MADEIRA_FEX_APPLE_FEATURES=0 turns all three off again.

Apply to the temporary ARM64EC build copy (tools/build-xtajit64.sh); the pinned
submodule is never updated. Refuses if the anchor is missing.
"""
from pathlib import Path
import sys

MARKER = "madeira-bcd: apple-features v1"
CPUF = "Source/Windows/Common/CPUFeatures.cpp"

ANCHOR = """    HostFeatures.SupportsAFP = (Override & FEXCore::Config::HostFeatures::ENABLEAFP) && !Has("AFP", '0');
"""
ADDITION = """    // """ + MARKER + """ (tools/patch-fex-ios-apple-features.py): features the probe confirms on this core.
    {
      const char* AppleOpt = getenv("MADEIRA_FEX_APPLE_FEATURES");
      if (!(AppleOpt && AppleOpt[0] == '0' && !AppleOpt[1])) {
        HostFeatures.SupportsCSSC = Has("CSSC", '1');
        HostFeatures.SupportsFRINTTS = Has("FRINTTS", '1');
        HostFeatures.SupportsRPRES = Has("RPRES", '1');
      }
      LogMan::Msg::IFmt("FEX: apple-features-v1 madeira-bcd CSSC={} FRINTTS={} RPRES={} (MADEIRA_FEX_APPLE_FEATURES=0 disables)",
                        HostFeatures.SupportsCSSC, HostFeatures.SupportsFRINTTS, HostFeatures.SupportsRPRES);
    }
"""


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: patch-fex-ios-apple-features.py <FEX tree>")
    path = Path(sys.argv[1]) / CPUF
    text = path.read_text()
    if MARKER in text:
        print("FEX: apple-features already applied")
        return
    n = text.count(ANCHOR)
    if n != 1:
        sys.exit(f"patch-fex-ios-apple-features: anchor found {n} times (expected 1); not applied")
    path.write_text(text.replace(ANCHOR, ANCHOR + ADDITION))
    print("FEX: CSSC, FRINTTS and RPRES from the app's probe (MADEIRA_FEX_APPLE_FEATURES=0 disables)")


if __name__ == "__main__":
    main()
