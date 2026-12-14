# Wine Linux in BCD

Wine Linux is a second engine for BCD: Obelisk's Linux engine (LKD, FEX and Linux Wine), ported to iOS for Madeira
by Twenty (GitHub User-8753102 / Twentyrru), with voile-lkd, Neptune and the Voile runtime by Zagrios. It runs Epic
games whose Easy Anti-Cheat supports Linux (Rocket League first), unmodified: the anti-cheat and the game's Windows
DLLs are never patched.

- `LICENSE-EXCEPTION-MRBOUZA.md`: Twenty's additional permission (GPL-3.0 section 7, 13 Dec 2026) for the Wine
  Linux layer's code Twenty holds, including its use in BCD under BCD's terms and with Apple's Metal Shader Converter.
- `LICENSE-NOTES.md`: who owns what in that layer, and what each licence asks (from Twenty's porting kit).
- `third-party/obelisk-engine/`: the prebuilt ObeliskCore and DXMTNative frameworks and their sources.

Credits: Wine Linux layer by Twenty (Obelisk); voile-lkd, Neptune, Voile, and the FEX and DXMT forks by Zagrios;
Madeira by Will Faust and contributors; FEX-Emu, Wine, DXMT and Debian by their authors. Ported to BCD by MrBouza,
with help from Claude.
