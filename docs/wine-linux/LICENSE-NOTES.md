# Licence notes

Not legal advice: a map of who owns what in this kit.

| Part | Author / owner | Licence |
|---|---|---|
| Wine Linux Swift files, `integration/ObeliskCore`, `tools/obelisk`, `runtime/`, iOS engine glue in `obelisk/ios` and `obelisk/obelisk-ios`, the new lines of our patches | Twenty (with AI assistance) | GPL-3.0 (glue files: `GPL-3.0-only`); plus the additional permission for MrBouza, see below |
| voile-lkd (LKD, fexdarwin, wsd/input), Neptune, Voile runtime | Zagrios | GPL-3.0 |
| FEX (Zagrios's fork of FEX-Emu) | FEX-Emu authors, Zagrios | MIT |
| DXMT (Zagrios's fork) | DXMT authors, Zagrios | MIT (check its tree: its documentation names more than one licence) |
| Madeira code that our patches touch (context lines, files we modified) | Will Faust and contributors, camhoc | GPL-3.0-or-later with the Madeira Converter Exception |
| Wine, Debian packages in the guest files | their authors | LGPL-2.1-or-later / their own licences |
| `stage-guest.py` symlink change | MrBouza | GPL-3.0 (madeira-linux PR #1) |

**Additional permission for MrBouza.** Twenty grants MrBouza an extra permission on the code Twenty owns (the
"Twenty Material"): use it under the terms MrBouza chooses, including BCD's GPL-3.0-only with `LICENSE-BCD.md` and
the Metal Shader Converter combination, as long as the result stays free software. The text is
`LICENSE-EXCEPTION-MRBOUZA.md` at the root of https://github.com/User-8753102/madeira-linux (the copy in this kit is
the same text). It cannot cover anyone else's code: Zagrios's GPL-3.0 parts inside `ObeliskCore.framework` stay
GPL-3.0, so whoever ships that framework must also offer its corresponding source (this kit and the upstream
commits in `DEPENDENCIES.md` are that source).
