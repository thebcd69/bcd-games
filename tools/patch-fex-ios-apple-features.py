#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Portions copyright 2026 Ascension1634 (thebcd69/bcd-games pull request #95);
# modified by BCD (thebcd69), 2026-12-14: opt-in default off (MADEIRA_FEX_APPLE_FEATURES=1)
# to preserve existing device classes unless explicitly opted in.
"""Let FEX's ARM64EC JIT use Apple-core features confirmed by the app's sysctl probe (opt-in).

BCD's app probes the device with sysctl and publishes FEX_MADEIRA_HOSTPROBE
(for example "CSSC=1,FRINTTS=1,RPRES=1,..."). When MADEIRA_FEX_APPLE_FEATURES=1
is set for a game, FEX enables any of these three features that the probe
explicitly reports as "=1" on the running core:

  * CSSC    - scalar CNT, CTZ, ABS, SMIN/SMAX/UMIN/UMAX
  * FRINTTS - FRINT32/64{X,Z} float-to-integer rounding
  * RPRES   - 12-bit reciprocal / reciprocal-sqrt estimates

Off by default (unset or any value other than "1"): all three stay off and
FEX emits its existing instruction sequences on every device.

Apply to the temporary ARM64EC build copy (tools/build-xtajit64.sh); the pinned
submodule is never updated. Refuses if the anchor is missing.
"""
from pathlib import Path
import sys

MARKER = "madeira-bcd: apple-features v1"
CPUF = "Source/Windows/Common/CPUFeatures.cpp"

ANCHOR = """    HostFeatures.SupportsAFP = (Override & FEXCore::Config::HostFeatures::ENABLEAFP) && !Has("AFP", '0');
"""
ADDITION = """    // """ + MARKER + """ (tools/patch-fex-ios-apple-features.py): opt-in Apple-core features confirmed by sysctl probe.
    {
      const char* AppleOpt = getenv("MADEIRA_FEX_APPLE_FEATURES");
      if (AppleOpt && AppleOpt[0] == '1' && !AppleOpt[1]) {
        HostFeatures.SupportsCSSC = Has("CSSC", '1');
        HostFeatures.SupportsFRINTTS = Has("FRINTTS", '1');
        HostFeatures.SupportsRPRES = Has("RPRES", '1');
        LogMan::Msg::IFmt("FEX: apple-features-v1 madeira-bcd CSSC={} FRINTTS={} RPRES={} (MADEIRA_FEX_APPLE_FEATURES=1)",
                          HostFeatures.SupportsCSSC, HostFeatures.SupportsFRINTTS, HostFeatures.SupportsRPRES);
      }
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
    print("FEX: opt-in CSSC, FRINTTS and RPRES from the app's probe (MADEIRA_FEX_APPLE_FEATURES=1)")


if __name__ == "__main__":
    main()
