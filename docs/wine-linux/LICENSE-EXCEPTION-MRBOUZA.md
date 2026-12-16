# Additional permission for MrBouza (GNU GPL version 3, section 7)

Granted on 13 December 2026 by **Twenty** (GitHub `User-8753102` and `Twentyrru`), the copyright holder of the
"Twenty Material" defined below.

This repository stays under the GNU General Public License, version 3 (see `COPYING`), with the Madeira Converter
Exception where `LICENSE-EXCEPTION.md` applies. This file adds one permission, for one person, on the code that
Twenty owns. It removes nothing from anyone and changes nothing for anyone else.

## 1. Twenty Material

"Twenty Material" is every copyrightable part of this repository whose copyright is held by Twenty: the code,
scripts, build recipes, tests and documentation that Twenty wrote or had written for them (including with AI
assistance), in any version of this repository, and in particular:

- the Wine Linux layer of Madeira: `app/Madeira/ObeliskLinux.swift`, `ObeliskLinuxDisplay.swift`,
  `LinuxRuntimeInstaller.swift`, `LinuxSwap.swift`, `LinuxLaunchProgress.swift`, `SessionInput.swift`,
  `ObeliskLinuxMetrics.h`, and the lines Twenty added to other Madeira files to connect it;
- `integration/ObeliskCore/`, `tools/obelisk/`, `runtime/`, `obelisk/` (the iOS engine glue in `obelisk/ios/`,
  `obelisk/obelisk-ios/`, `obelisk/tools/`), and the new lines that Twenty wrote inside the patches in
  `obelisk/patches/`;
- Twenty's other contributions to this repository (touch controls, game menu, overlay, release tooling).

It includes those parts only to the extent that their copyright is held by Twenty. It never includes code or text
of anyone else, even inside a file that also holds Twenty Material, even where Twenty changed it, and even where a
patch of Twenty's carries it: in particular Madeira (Will Faust and its contributors, camhoc), Wine, FEX-Emu,
DXMT, Zagrios's voile-lkd, Neptune, Voile and the Zagrios forks of FEX and DXMT, Debian packages, libepoxy, Apple's
libraries, and MrBouza's own contributions.

## 2. The permission

Twenty grants **MrBouza** (GitHub https://github.com/MrBouza) a worldwide, royalty-free, non-exclusive and
irrevocable permission to use, copy, modify, merge, publish, distribute and sublicense the Twenty Material, in
source or binary form, under terms of MrBouza's choice instead of, or in addition to, GPL-3.0, including in BCD
(https://github.com/thebcd69/bcd-games) under its own terms (GPL-3.0-only with the additional terms of its
`LICENSE-BCD.md`), and including in combination with Apple's Metal Shader Converter and Apple's system frameworks.

One condition applies, so that what was published as free software stays free software: any work that MrBouza
distributes and that contains Twenty Material must be available as source code under a free software licence
(one listed by the Free Software Foundation or approved by the Open Source Initiative).

A credit such as "Wine Linux layer by Twenty (Obelisk)" is welcome but not required.

## 3. What this permission cannot do

- It covers only the Twenty Material. Every other part of this repository, and of the binaries built from it, stays
  under its own licence and its own author's terms. In particular, `ObeliskCore.framework` contains Zagrios's
  voile-lkd and Neptune (GPL-3.0) and FEX (MIT); `DXMTNative.framework` contains DXMT (MIT). Whoever conveys those
  binaries must follow those licences, including GPL-3.0's corresponding-source rules, whatever terms apply to
  the Twenty Material inside them.
- It is given to MrBouza only. Anyone else keeps the rights the GPL gives them, and those who receive Twenty Material
  from MrBouza receive it under the terms MrBouza chooses within section 2.
- This is a licensing statement by the copyright holder, not legal advice.
