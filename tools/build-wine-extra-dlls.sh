#!/bin/bash
# Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Build Wine PE DLLs that upstream's arm64ec-windows set does not ship but
# games import (and, since ml2106, xinput1_1-1_4 with host rumble; see below): older VC++ runtimes (Crysis's Bin64\Crysis64.exe needs
# msvcr80), D3DX9/10/11, d3d10, avifil32, XAudio2, dinput, RichEdit (the
# Rockstar Games SDK / Launcher installers load Msftedit.dll and gdiplus.dll), srvcli (forwarders to
# netapi32: Microsoft Flight Simulator 2024's program imports it). Configured the way
# upstream's build/wine-pe/build-ntdll.sh configures wine/build-arm64ec;
# stripped and padded by 64 KB past SizeOfImage like the shipped builtins.
# Also ucrtbase-x64math.dll, an opt-in variant of ucrtbase (see UCX below), and
# kernelbase-fibertrace.dll, an opt-in diagnostic kernelbase (see FBT below), and
# wer-optin.dll, Wine's own wer.dll for the one game that imports it (see WER below), and
# wintypes-optin.dll, Wine's own wintypes.dll for the games that import it (see WTY below), and
# setupapi-optin.dll, the shipped setupapi.dll with a lock round its device node table (see SDL below).
# Also (2026-10-22, Resident Evil 2) winedmo.dll, the demuxer DLL nothing shipped imports, and the opt-in
# mfasfsrcsnk-optin.dll, wmvdecod-optin.dll and wmadmod-optin.dll: Wine's ASF byte stream handler (built with
# tools/patch-wine-mfasfsrcsnk-winedmo.py) and the WMV and WMA decoder MFTs behind it (see OPTIN_WANT below).
# A DLL upstream already ships is never replaced. Run from the repository
# root; needs llvm-mingw on PATH (or MINGW) and the native wine tools.
#   usage: build-wine-extra-dlls.sh [native tools dir]
set -u
R="$(pwd)"
MINGW="${MINGW:-$R/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin}"
export PATH="$MINGW:$PATH"
TOOLS="${1:-}"
B="${WINE_EC_BUILD:-$R/wine/build-arm64ec}"
SHIP="${SHIP_DIR:-$R/app/Madeira/arm64ec-windows}"
# Modified by BCD 2026-12-16. Respect the local build job limit when supplied.
JOBS="${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || nproc)}"

WANT="msvcr70 msvcr71 msvcr80 msvcr90 msvcr100 msvcr110 msvcrt20 msvcrt40 msvcirt
      msvcp60 msvcp70 msvcp71 msvcp80 msvcp90 msvcp100 msvcp110 msvcp120
      vcomp vcomp90 vcomp100 vcomp110 vcomp120 vcomp140
      d3d10 d3d10_1 avifil32 msvfw32 dinput
      wbemprox wbemdisp wmiutils
      riched20 riched32 msftedit gdiplus mlang usp10 cabinet sspicli msxml3 msxml6
      msasn1 wldp hnetcfg msctf xmllite netprofm d2d1 wmvcore winegstreamer srvcli winedmo
      xaudio2_0 xaudio2_1 xaudio2_2 xaudio2_3 xaudio2_4 xaudio2_5 xaudio2_6 xaudio2_7 xaudio2_8 xaudio2_9
      x3daudio1_0 x3daudio1_1 x3daudio1_2 x3daudio1_3 x3daudio1_4 x3daudio1_5 x3daudio1_6 x3daudio1_7
      xapofx1_1 xapofx1_2 xapofx1_3 xapofx1_4 xapofx1_5
      d3dcompiler_33 d3dcompiler_34 d3dcompiler_35 d3dcompiler_36 d3dcompiler_37 d3dcompiler_38
      d3dcompiler_39 d3dcompiler_40 d3dcompiler_41 d3dcompiler_42 d3dcompiler_46
      d3dx10_33 d3dx10_34 d3dx10_35 d3dx10_36 d3dx10_37 d3dx10_38 d3dx10_39 d3dx10_40 d3dx10_41 d3dx10_42 d3dx10_43
      d3dx11_42 d3dx11_43"
for n in $(seq 24 42); do WANT="$WANT d3dx9_$n"; done

# Round 2026-11-15 (K6W): a name already in the folder is never rebuilt, and a persistent tree (the owner's build clone) keeps what an earlier run built: its extras
# were built on 2026-10-13 and miss every later patch script and Wine commit (the local xaudio2_7.dll has no MADEIRA_XAUDIO2_CALLBACK_ORDER, the 32-bit one has);
# a fresh checkout builds them again every time. MADEIRA_EXTRAS_REBUILD=1 (default 0: nothing changes) rebuilds the extras an earlier run built when the Wine pin,
# a tools/patch-wine-*.py script or this script changed since: the stamp is written at the end of such a run, next to the build tree. Tracked files are never rebuilt.
extras_stamp() { { git -C "$R/wine" rev-parse HEAD 2>/dev/null; cat "$R"/tools/patch-wine-*.py "$R/tools/build-wine-extra-dlls.sh"; } | shasum -a 256 | cut -d' ' -f1; }
EXTRAS_STAMP_FILE="$B.extras-stamp"
STALE_EXTRAS=0
if [ "${MADEIRA_EXTRAS_REBUILD:-0}" = 1 ] && [ "$(cat "$EXTRAS_STAMP_FILE" 2>/dev/null)" != "$(extras_stamp)" ]; then STALE_EXTRAS=1; fi
tracked_name() { git -C "$R" ls-files "app/Madeira/arm64ec-windows" 2>/dev/null | tr 'A-Z' 'a-z' | grep -qx "app/madeira/arm64ec-windows/$1.dll"; }
shipped() { ls "$SHIP" | tr 'A-Z' 'a-z' | grep -qx "$1.dll" && { [ "$STALE_EXTRAS" = 0 ] || tracked_name "$1"; }; }
targets=""; todo=""
for d in $WANT; do
    [ -d "$R/wine/dlls/$d" ] || continue
    shipped "$d" && continue
    targets="$targets dlls/$d/arm64ec-windows/$d.dll"; todo="$todo $d"
done
# ml2106: the one exception to "never replaces a shipped DLL". xinput1_1-1_4
# (one source, dlls/xinput1_3/main.c) are rebuilt with
# tools/patch-wine-xinput-vibration.py, so XInputSetState reaches the host pad
# (docs/dualsense-output.md), and replace upstream's copies -- which were built
# from this same submodule without the patch. xinput9_1_0 forwards to
# xinput1_4 at run time. A failed build keeps the shipped copies (no rumble,
# nothing else changes). MADEIRA_XINPUT_RUMBLE_BUILD=0 skips it.
XI=""
if [ "${MADEIRA_XINPUT_RUMBLE_BUILD:-1}" != 0 ]; then
    for d in xinput1_1 xinput1_2 xinput1_3 xinput1_4; do
        [ -d "$R/wine/dlls/$d" ] || continue
        targets="$targets dlls/$d/arm64ec-windows/$d.dll"; XI="$XI $d"
    done
fi
# madeira-bcd: the second exception. windows.gaming.input is rebuilt with
# tools/patch-wine-wgi-host-pads.py, so a game reading only
# Windows.Gaming.Input.Gamepad sees the XInput pads (opt-in at run time:
# MADEIRA_WGI_HOST_PADS=1; without it the DLL behaves as the shipped one). A
# failed build keeps the shipped copy. MADEIRA_WGI_HOST_PADS_BUILD=0 skips it.
WGI=""
if [ "${MADEIRA_WGI_HOST_PADS_BUILD:-1}" != 0 ] && [ -d "$R/wine/dlls/windows.gaming.input" ]; then
    targets="$targets dlls/windows.gaming.input/arm64ec-windows/windows.gaming.input.dll"; WGI=windows.gaming.input
fi
# madeira-bcd: not an exception, a new file. ucrtbase-x64math.dll is Wine's
# ucrtbase built with tools/patch-wine-ucrtbase-x64-math.py (floor and sqrt as
# x64 code for x64 callers) and ships NEXT TO the shipped ucrtbase.dll, which
# stays; only a game with env.MADEIRA_UCRT_X64_MATH = 1 runs it. Built in a make
# of its own after the patches above are undone (see below).
# MADEIRA_UCRT_X64_MATH_BUILD=0 skips it.
UCX=""
if [ "${MADEIRA_UCRT_X64_MATH_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/ucrtbase/Makefile.in" ]; then
    UCX=ucrtbase
fi
# madeira-bcd: not an exception either, a new file. ntdll-sync.dll is Wine's ntdll
# built with tools/patch-wine-ntdll-sync.py (cheaper SRW locks: a release wakes
# only a waiter the lock word records, no shared ring; x64 bodies for the SRW
# and critical-section exports) and ships NEXT TO the shipped ntdll.dll, which stays. The unix loader
# maps it unless env.MADEIRA_NTDLL_SYNC = 0. It is built only when this tree,
# unpatched, first rebuilds the shipped ntdll.dll byte for byte apart from its
# time stamps (__FILE__ paths mapped to the ../ upstream's build/wine-pe/
# build-ntdll.sh tree has). MADEIRA_NTDLL_SYNC_BUILD=0 skips it.
NTS=""
if [ "${MADEIRA_NTDLL_SYNC_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/ntdll/sync.c" ] && [ -f "$SHIP/ntdll.dll" ]; then
    NTS=ntdll
fi
# madeira-bcd, from thebcd69/bcd-games#4 and thebcd69/bcd-wine#1 by mckenna654 (modified 2026-10-24): another new file.
# ntdll-xsec.dll is Wine's ntdll built with tools/patch-wine-ntdll-xsec.py (the emulator is told about the executable views of
# non-image sections, and two code-probe recoveries) and ships NEXT TO the shipped ntdll.dll, which stays. The unix loader maps it only
# with env.MADEIRA_NTDLL_XSEC = 1 (Diablo II: Resurrected's list). Built only when this tree, unpatched, first rebuilds the shipped
# ntdll.dll byte for byte apart from its time stamps (the same proof as for ntdll-sync.dll). MADEIRA_NTDLL_XSEC_BUILD=0 skips it.
XSE=""
if [ "${MADEIRA_NTDLL_XSEC_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/ntdll/signal_arm64ec.c" ] && [ -f "$SHIP/ntdll.dll" ]; then
    XSE=ntdll
fi
# madeira-bcd: a new file too, a diagnostic. kernelbase-fibertrace.dll is Wine's
# kernelbase built with tools/patch-wine-kernelbase-fibertrace.py (the fiber calls,
# parked fibers and overlapped reads logged as [fiber-trace] lines) and ships NEXT
# TO the shipped kernelbase.dll, which stays; only a game with
# env.MADEIRA_FIBER_TRACE = 1 runs it. Stripped like build/wine-pe/build-modules.sh
# strips the shipped one (--strip-debug). MADEIRA_FIBER_TRACE_BUILD=0 skips it.
FBT=""
if [ "${MADEIRA_FIBER_TRACE_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/kernelbase/thread.c" ] && [ -f "$SHIP/kernelbase.dll" ]; then
    FBT=kernelbase
fi
# madeira-bcd (round 624, agent E2 S3): kernelbase-optin.dll is Wine's kernelbase built from this tree as it is pinned (no script
# patches it), so the mirror's own changes to it run: dlls/kernelbase/process.c answers GetProcessMitigationPolicy with an empty
# structure under env.MADEIRA_ZERO_MITIGATION_POLICY = 1 (Glyphica: Typing Survival's ChakraCore fails fast without it). The shipped
# kernelbase.dll is a prebuilt file this script never replaces and that has none of the mirror's changes (its strings hold no
# "MADEIRA_"; Glyphica failed the same way with the key set: 7611AG, build 600; J9JDBG, build 623). The variant ships NEXT TO it and
# only a game whose file lists kernelbase in env.MADEIRA_OPTIN_DLLS runs it (WineProcessBridge.m's opt-in loop links it as
# kernelbase.dll for that session; the next session's farm relink restores the shipped one). MADEIRA_ZMP_BUILD=0 skips it.
ZMP=""
if [ "${MADEIRA_ZMP_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/kernelbase/process.c" ] && [ -f "$SHIP/kernelbase.dll" ]; then
    ZMP=kernelbase
fi
# madeira-bcd (OpenGL, gl-backend = zink or gles): opengl32-optin.dll is Wine's opengl32 built from this tree as it is pinned. The Wine fork builds
# opengl32 with the default image base for everything but x86 (dlls/opengl32/Makefile.in; the shipped arm64ec-windows/opengl32.dll is based at
# 0x7a800000, an emulated sub-floor window where its thunks lose the TEB). Only a game whose gl-backend key is on runs it: WineProcessBridge.m
# adds opengl32 to MADEIRA_OPTIN_DLLS and links it as opengl32.dll for that session; every other game keeps the shipped file byte for byte. Built
# only from a tree that has the fork's change (unix_private.h's ios_wow_host_ptr) and no uncommitted opengl32 edit; verified by
# tools/verify-opengl32-optin.py before it ships. MADEIRA_OPENGL32_BUILD=0 skips it.
OGL=""
if [ "${MADEIRA_OPENGL32_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/opengl32/unix_wgl.c" ] && [ -f "$SHIP/opengl32.dll" ]; then
    OGL=opengl32
fi
# madeira-bcd: a new file too. wer-optin.dll is Wine's own, unpatched wer.dll (Hello Neighbor's
# UE4 executable imports it and exited at once with 0xc0000135, a tester's log, build 573). It is
# NOT shipped as wer.dll: Wine's wer.dll has 68 unimplemented exports, so a program that loads
# wer.dll optionally today could be aborted by one of them. Only a game with env.MADEIRA_WER = 1
# gets it, linked as wer.dll for that session (app/Madeira/WineProcessBridge.m; auto-tune sets the
# line itself after a "Library wer.dll ... not found" failure). MADEIRA_WER_BUILD=0 skips it.
WER=""
if [ "${MADEIRA_WER_BUILD:-1}" != 0 ] && [ -d "$R/wine/dlls/wer" ] && ! shipped wer; then
    targets="$targets dlls/wer/arm64ec-windows/wer.dll"; WER=wer
fi
# madeira-bcd: wintypes-optin.dll, the same way. Unity IL2CPP games' GameAssembly.dll imports
# api-ms-win-core-winrt-robuffer-l1-1-0.dll, which Wine's apiset maps to wintypes.dll; the 64-bit
# set ships none, so Megabonk, No, I'm not a Human and Over the Hill ended at once with c0000135
# (testers' logs J7VAJV, TZB1JX, HXQQN1, build 574). Not shipped as wintypes.dll: Chromium (Steam's
# web helper) loads wintypes.dll optionally today and works without it. Only a game with
# env.MADEIRA_WINTYPES = 1 gets it, linked as wintypes.dll for that session. MADEIRA_WTY_BUILD=0 skips it.
WTY=""
if [ "${MADEIRA_WTY_BUILD:-1}" != 0 ] && [ -d "$R/wine/dlls/wintypes" ] && ! shipped wintypes; then
    targets="$targets dlls/wintypes/arm64ec-windows/wintypes.dll"; WTY=wintypes
fi
# madeira-bcd: more DLLs a game's program imports that the set lacks, each shipped as <name>-optin.dll
# and linked as <name>.dll only for a game whose file lists it in env.MADEIRA_OPTIN_DLLS (comma or
# semicolon separated; app/Madeira/WineProcessBridge.m), so no program that loads one optionally today
# sees a change. dxva2: Fort Solis and DRAGON BALL Sparking! ZERO import it and ended at once with
# c0000135 (testers' logs 94MSWJ, NZ3ANE, H6XVPV, build 574); evr: Spider-Man: Miles Morales'
# crs-video.exe (PD7S1E); xpsprint: Animal Well (NWHG8J, build 565); sfc, sfc_os and tbs: Diablo II: Resurrected's
# D2R_loader.dll imports sfc.dll and tbs.dll and ended with c0000135 (bcd-games issue #3, build 573; sfc.dll forwards
# to sfc_os.dll); twinapi.appcore: Senua's Saga: Hellblade II's XCurl.dll and Microsoft.Xbox.Services.GDK.C.Thunks.dll
# import api-ms-win-core-psm-appnotify-l1-1-0.dll, which Wine's apiset maps to twinapi.appcore.dll, and the program ended
# with c0000135 (tester's log XJ7Z6Y, build 576; Wine's DLL has RegisterAppStateChangeNotification and its three
# neighbours, each a stub that returns ERROR_CALL_NOT_IMPLEMENTED); mfasfsrcsnk, wmvdecod and wmadmod: Resident Evil 2
# plays WMV cutscenes through a Media Foundation source reader and ended at its first one (c0000135 for
# C:\windows\system32\mfasfsrcsnk.dll, CLSID {41457294-644c-4298-a28a-bd69f2c0cf3b}, tester's log re2-ipadm4-579, build
# 579): mfasfsrcsnk is Wine's ASF byte stream handler (built with tools/patch-wine-mfasfsrcsnk-winedmo.py, which makes it
# use the FFmpeg demuxer in winedmo.dll, built above as a plain DLL because nothing shipped imports it), wmvdecod the WMV
# decoder MFT and wmadmod the WMA decoder MFT the reader finds in the registry; both decoders run on BCD's winegstreamer
# unix side, which a 64-bit game gets with env.MADEIRA_WG_64BIT = 1 (build/ntdll-unix/winegstreamer_wmv_ios.c).
# The ByteStreamHandlers entries for .wmv and .asf and the CLSIDs are already in the prefix template. MADEIRA_OPTIN_BUILD=0 skips them.
# oledlg, fwpuclnt and sensapi (2026-10-23, testers' logs of build 580): Digimon Story Cyber Sleuth's exe imports oledlg.dll
# (PGET5A), FINAL FANTASY XV's ffxv_s.exe imports fwpuclnt.dll (DM9SAF), Borderlands 3's Vivox SDK (vivoxsdk.dll) imports
# SensApi.dll (VFM84T); each ended at once with c0000135 (Borderlands 3 with UE4's delay-load exception). The 32-bit set has
# all three; the 64-bit one had none. oledlg imports ole32, comdlg32, user32 and advapi32, all shipped; fwpuclnt and sensapi
# import nothing beyond the kernel. A program that loads one of them optionally today keeps running without it, hence opt-in.
# ddraw (2026-10-23, the owner's Dying Light log 17:27:59, build 593): its renderer rd3d11_x64_rwdi.dll imports DDRAW.dll, which the
# 64-bit set lacks; the game said "Cannot load 'rd3d11_x64_rwdi.dll'" and "FATAL ERROR Cannot initialize renderer". Wine's ddraw imports
# wined3d, user32, gdi32 and advapi32, all shipped.
# msi, mspatcha, odbccp32, sxs and rstrtmgr (2026-10-23, the owner's EA app install on build 594, log 19:20:11): the MSI package
# installed, then its StartServices action started EABackgroundService.exe, a 64-bit service that imports msi.dll and
# RstrtMgr.dll; the 64-bit set has neither, the loader stopped with c0000135, services.exe answered 1053 and the MSI rolled back
# (1627, "INST-14-1627"). msi.dll in turn imports mspatcha, odbccp32 and sxs, the three others the 64-bit set lacks; all
# their own imports ship. Only the EA app's launcher entry names them.
# gamingtcui (2026-10-28, round 620, Forza Horizon 4, testers' logs YFK3A6/TNE8NW/5TZDYZ/SJT15P, build 614): ForzaHorizon4.exe
# imports api-ms-win-gaming-tcui-l1-1-0.dll, which Wine's API set schema maps to gamingtcui.dll; only the 32-bit set has it, so
# the 64-bit loader ended with c0000135 ("[dll-missing] #1 L"gamingtcui.dll""). Wine's gamingtcui imports nothing beyond the kernel.
# qwave (2026-10-28, round 623, Bloons TD 6, tester's log 4EJFKD, build 622): the Unity game's Plugins\x86_64\discord_partner_sdk.dll (the
# Discord Social SDK) imports qwave.dll, Windows' quality-of-service API; the 64-bit set lacks it, the plugin cannot load, and the IL2CPP
# game ends with "UnhandledExceptionHandler caught: Unable to load DLL 'discord_partner_sdk'" 16 s into the start. A Mono Unity game
# (Mycopunk, BP35FG/NEQQN0) logs the same import failure and goes on, so it is opt-in. Wine's qwave imports nothing beyond the kernel.
# msvproc (2026-10-31, round 626, agent V; Unity cutscenes: Silksong DF0537, Hollow Knight H3SBFV): the source reader creates Wine's Video
# Processor MFT (CLSID_VideoProcessorMFT, registered in the prefix as C:\windows\system32\msvproc.dll) to turn the media source's NV12
# into the RGB picture Unity asks for; only the 32-bit set has msvproc.dll. With env.MADEIRA_WG_VPROC = 1 BCD's winegstreamer does the
# conversion (winegstreamer_vproc_ios.c). Its imports (combase, mfplat, uuid libraries) all ship.
# xinputuap (2026-11-03, round 630, agent G1 S8; Dead or Alive 6 / Last Round 4TK0QP, KEG3T2, build 626): the program imports
# XInputUap.dll, Windows 10's XInput for modern apps; only the 32-bit set has it (c0000135). Wine's xinputuap is built from
# xinput1_3's main.c (PARENTSRC), patched for the host pad before this make like the xinput DLLs; its imports (hid, setupapi,
# advapi32, user32, win32u) all ship.
# httpapi (2026-11-03, round 630, agent G2 S7; GrandChase QB5XMM, build 626): the game's cpprest_2_10.dll imports HTTPAPI.dll, which
# only the 32-bit set has (c0000135 at the loader). Wine's httpapi imports only advapi32, which ships.
# dxdiagn (Far Cry 4): the prefix registers CLSID_DxDiagProvider at system32\dxdiagn.dll, but only the 32-bit set has the DLL, so
# CoCreateInstance failed in a 64-bit program; Ubisoft's systemdetection64.dll logged "Can't get the IDxDiagProvider (CoCreateInstance
# failed)" and the game read a null result. Wine's dxdiagn imports ddraw (opt-in, above), d3d9, dsound, version, ole32, oleaut32,
# user32 and advapi32: a game lists both, "dxdiagn,ddraw". Many programs ask for the provider and go on without it, hence opt-in.
# Built with tools/patch-wine-dxdiagn-directshow.py (below): without devenum.dll, Initialize failed on the DirectShow section.
# Round 2026-11-11 (build 652), seven more libraries a 64-bit program imports that only the 32-bit set has, each the c0000135 loader failure of
# a tester's log, each opt-in because a program that loads one optionally today keeps running without it:
# msvcp_win (agent G3 S5; DRAGON BALL FighterZ EWFEK0, build 634): GameChat2.dll (the Xbox Game Chat library) imports msvcp_win.dll. Wine's is
# a module of forwards to msvcp140.dll (shipped) and stubs; it imports nothing.
# bluetoothapis (agent G3 S6; Dolphin 5ZT354, build 634): bthprops.cpl, which the program imports, imports bluetoothapis.dll. Its imports
# (setupapi, cfgmgr32, user32) all ship. Wiimote pairing is not expected to work; the program only has to start.
# gameinput (agent G1 S5; Assassin's Creed Black Flag Resynced FM9B31 and K5GZ6Q, build 634): ACBlackFlag.exe imports GameInput.dll. Wine's
# is a stub (GameInputCreate answers E_NOTIMPL) that imports nothing beyond the kernel.
# ntdsapi (agent G5 S6; Ghost of Tsushima Director's Cut TYJFHF, QZGY97, YFVZPF, build 634): Sony's PsPcSdk.dll imports NTDSAPI.dll (and
# tbs.dll, above). Wine's ntdsapi imports only user32, which ships.
# mfplay (agent T2 S-MF1; Grind Survivors F1AMJS, Satisfactory, Bloodstained, build 630): Unreal's WmfMedia plugin logs "Failed to load mfplay.dll"
# and the media player cannot start. Wine's mfplay imports mfplat, mf, ole32 and user32, which ship.
# avicap32 (agent G4 S15; Football Manager 2020 8HC016, build 630): fm.exe (the Unity player) imports AVICAP32.dll (webcam capture). Wine's
# imports only user32; its one unix call (capGetDriverDescriptionW) meets BCD's null-handle path, answers STATUS_NOT_IMPLEMENTED once and the
# function returns FALSE: no capture devices, which is what a phone has to say.
# coremessaging (agent G7 S6; Momo Game ER8RD6, build 630): Momo Game.exe imports CoreMessaging.dll (Windows 10's messaging and dispatcher-queue
# library). Wine's imports only combase, which ships; CreateDispatcherQueueController is real, the CoreUI functions are stubs.
# mscms (round 668, agent G1, merge N007; Brawlhalla 8C0WRA build 665, H91CMC build 626): the Adobe AIR captive runtime's Adobe AIR.dll imports
# msi.dll (opt-in since build 630) and mscms.dll (Windows' colour management), which the 64-bit set did not ship (c0000135, AIR's box, exit 4).
# Wine's mscms imports lcms2 (the arm64ec configure has LCMS2_PE_LIBS), shlwapi and advapi32, which ship.
# Pentiment (87WNBT, build 724) requires the ARM64EC SAPI class factory at the registered Speech/Common path.
# Resident Evil 4 (CDFP3H / GEK9FY / 317YBV, build 1000): RoGetActivationFactory(Windows.Gaming.UI.GameBar) needs windows.gaming.ui.gamebar.dll.
# msmpeg2vdec and msauddecmft (2026-12-10, PUKEY GODDESS SHOT TRICK, Unreal Engine 5.8): Unreal's Electra player decodes its movies with
# Windows' decoder MFTs, found with MFTEnumEx: CLSID_MSH264DecoderMFT (registered in the prefix as C:\windows\system32\msmpeg2vdec.dll)
# and CLSID_MSAACDecMFT (msauddecmft.dll). Only the 32-bit set had them ("[dll-missing] L"msmpeg2vdec.dll" status=c0000135"), and every
# movie stayed black. Both forward to winegstreamer.dll (h264_decoder_create, aac_decoder_create), whose transforms run on BCD's unix
# side with env.MADEIRA_WG_64BIT = 1 (build/ntdll-unix/winegstreamer_h264_ios.c: VideoToolbox and AudioToolbox). msmpeg2vdec is built
# from wmvdecod's video_decoder.c (PARENTSRC); their imports (combase, mfplat, uuid libraries) all ship.
OPTIN_WANT="dxva2 evr xpsprint sfc sfc_os tbs twinapi.appcore mfasfsrcsnk wmvdecod wmadmod oledlg fwpuclnt sensapi ddraw msi mspatcha odbccp32 sxs rstrtmgr glu32 tdh gamingtcui qwave msvproc xinputuap httpapi dxdiagn msvcp_win bluetoothapis gameinput ntdsapi mfplay avicap32 coremessaging mscms sapi windows.gaming.ui.gamebar msmpeg2vdec msauddecmft"
OPT=""
MSI_WORKER="programs/msiexec/arm64ec-windows/msiexec.exe"
BUILD_MSI_WORKER=0
if [ "${MADEIRA_OPTIN_BUILD:-1}" != 0 ]; then
    for d in $OPTIN_WANT; do
        [ -d "$R/wine/dlls/$d" ] || continue
        shipped "$d" && continue
        targets="$targets dlls/$d/arm64ec-windows/$d.dll"; OPT="$OPT $d"
    done
    if [ ! -f "$SHIP/msiexec-dual.exe" ] || [ "$STALE_EXTRAS" = 1 ]; then
        targets="$targets $MSI_WORKER"
        BUILD_MSI_WORKER=1
    fi
fi
# madeira-bcd: setupapi-optin.dll, a patched copy of a DLL that IS shipped, so it cannot use the OPT list
# above (which skips shipped names). Wine's setupapi has no lock round its device node table and
# publishes the table's size before the table: Dying Light's libpad.dll and the game's main thread listed
# devices at the same moment and one read a NULL table (setupapi.dll+0x132bc, log 1c807435, build 576).
# tools/patch-wine-setupapi-devinst-lock.py adds the lock; the result ships NEXT TO the shipped
# setupapi.dll, which stays byte for byte, and only a game with env.MADEIRA_OPTIN_DLLS = setupapi runs it
# (app/Madeira/WineProcessBridge.m links it as setupapi.dll for that session; the next session's farm
# relink restores the shipped one). Built in a make of its own after the patches above are undone (see
# below). MADEIRA_SETUPAPI_BUILD=0 skips it.
SDL=""
if [ "${MADEIRA_SETUPAPI_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/setupapi/devinst.c" ] && [ -f "$SHIP/setupapi.dll" ]; then
    SDL=setupapi
fi
# The ARM64EC device-notification guard is selected by MADEIRA_OPTIN_DLLS=sechost.
# Keep the existing ARM64EC and native ARM64 DLLs in the normal farms.
SECHOST=""
if [ -f "$R/wine/dlls/sechost/service.c" ] && [ -f "$SHIP/sechost.dll" ]; then
    SECHOST="dlls/sechost/arm64ec-windows/sechost.dll"
fi
# madeira-bcd (round 624, agent E2 S2b): dcomp-optin.dll, a patched copy of a DLL that IS shipped (the shipped dcomp.dll is Wine's
# stub: every DCompositionCreateDevice answers E_NOTIMPL). tools/patch-wine-dcomp-null.py gives DCompositionCreateDevice a device
# whose target and visual accept every call and draw nothing: Slay the Spire 2's Godot 4.5 hands its swap chain (served on the
# game's window by dxgi-src.dll under env.MADEIRA_DXGI_COMPOSITION = 1) to a composition target and stops when that fails. Only
# a game with env.MADEIRA_OPTIN_DLLS = dcomp gets it (WineProcessBridge.m's opt-in loop). MADEIRA_DCOMP_BUILD=0 skips it.
DCO=""
if [ "${MADEIRA_DCOMP_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/dcomp/device.c" ] && [ -f "$SHIP/dcomp.dll" ]; then
    DCO=dcomp
fi
# madeira-bcd (round 2026-11-11, agent G7 S1): combase-optin.dll, a patched copy of a DLL that IS shipped. tools/patch-wine-combase-implicit-mta.py
# makes a thread that never started COM use a process MTA that is created on first need: Unreal Engine 5's FAsyncLoadingThread creates the audio
# device enumerator on such a thread, got CO_E_NOTINITIALIZED where no thread of the process had made an MTA, did not check it and called through
# NULL (Meccha Chameleon F4WD9B, Hubert 2CGJ07). The result ships NEXT TO the shipped combase.dll, which stays byte for byte; only a game with
# env.MADEIRA_OPTIN_DLLS = combase runs it (WineProcessBridge.m's opt-in loop links it as combase.dll for that session). MADEIRA_COMBASE_BUILD=0 skips it.
CMB=""
if [ "${MADEIRA_COMBASE_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/combase/apartment.c" ] && [ -f "$SHIP/combase.dll" ]; then
    CMB=combase
fi
# madeira-bcd (build 663): kernel32-usd.dll, the tree's kernel32 with tools/patch-wine-kernel32-usd-direct.py: its GetTickCount and
# GetTickCount64 read KUSER_SHARED_DATA where it really is, instead of at 0x7ffe0000 (below iOS's 4 GB floor every such read was a Mach
# exception that the sub-floor service answered from the real page: RDR2 about 20,000 a second). Only from a kernel32 the pin left as it
# is (the shipped kernel32.dll reproduces from the pin but for import hints); checked by tools/verify-kernel32-usd.py (the shipped file's
# exports, the two functions no longer load 0x7ffe0000) before it ships NEXT TO the shipped kernel32.dll, which stays byte for byte.
# app/Madeira/WineProcessBridge.m links it as kernel32.dll unless env.MADEIRA_USD_DIRECT = 0. MADEIRA_KERNEL32_USD_BUILD=0 skips it.
KUD=""
if [ "${MADEIRA_KERNEL32_USD_BUILD:-1}" != 0 ] && [ -f "$R/wine/dlls/kernel32/sync.c" ] && [ -f "$SHIP/kernel32.dll" ]; then
    KUD=kernel32
fi
# madeira-bcd (round 668, agent G3 S1, merge N006; Quantum Break B4TREC, EC9Y8N, FVJKYE, PA5TPA, build 665): cmd.exe for ARM64EC sessions. The
# bundle shipped cmd.exe only as a native aarch64 program; in an ARM64EC session (an x64 game) the farm's cross-link pass linked that one into
# system32, the child had no CPU area, its first call into the plain ARM64 image went through FEX's ExitToX64 with x17 = NULL
# (xtajit64.dll+0x11c0e8), a redelivery storm followed and BCD ended the child: Quantum Break's launcher runs "cmd.exe /c <file>.bat" and
# quits. An ARM64EC cmd.exe in arm64ec-windows is what an ARM64EC session's main pass links instead (the cross-link pass skips a name that
# resolves); an aarch64-core session (a .bat library entry: WineProcessBridge.m madeira_target_is_cmd; every 32-bit game) keeps the aarch64
# one. Wine's arm64ec configure builds programs/cmd (programs/start is disabled there). Its imports (advapi32, kernel32, kernelbase, ntdll,
# shell32, ucrtbase, user32) all ship. Stripped and padded like the extra DLLs and checked to be a 0x8664 (ARM64EC) image before it ships;
# a failed build leaves today's behaviour. A new file next to the frozen set, which stays byte for byte. MADEIRA_EC_CMD_BUILD=0 skips it.
ECC=""
if [ "${MADEIRA_EC_CMD_BUILD:-1}" != 0 ] && [ -f "$R/wine/programs/cmd/wcmdmain.c" ] && [ ! -e "$SHIP/cmd.exe" ]; then
    targets="$targets programs/cmd/arm64ec-windows/cmd.exe"; ECC=cmd
fi
[ -n "$todo$OGL$XI$WGI$SECHOST$UCX$NTS$XSE$FBT$ZMP$WER$WTY$OPT$SDL$DCO$CMB$KUD$ECC" ] || { echo "nothing to build"; exit 0; }

# The cached tree may have disabled winegstreamer because macOS has no
# GStreamer headers. Only its real PE frontend is needed here; the iOS unix
# backend already lives in libntdll_unix.a. Reconfigure that older cache too.
if [ ! -f "$B/Makefile" ] ||
   ! grep -q '^dlls/winegstreamer/arm64ec-windows/winegstreamer.dll:' "$B/Makefile"; then
    mkdir -p "$B"
    ( cd "$B" && "$R/wine/configure" --enable-archs=arm64ec --enable-winegstreamer --without-x --disable-tests \
          --without-freetype --without-gnutls ${TOOLS:+--with-wine-tools="$TOOLS"} ) > "$B.cfg.log" 2>&1 \
        || { tail -20 "$B.cfg.log"; echo "::error::wine arm64ec configure failed"; exit 1; }
fi
# widl looks for imported typelibs (stdole2.tlb) under aarch64-windows, its
# arch dir for ARM64EC, but an arm64ec-only tree builds them under
# arm64ec-windows; without this riched20, hnetcfg and wbemdisp fail with
# "cannot find stdole2.tlb".
mkdir -p "$B/dlls/stdole2.tlb" && ln -sfn arm64ec-windows "$B/dlls/stdole2.tlb/aarch64-windows"
# msvcr*: mirror the data exports into the PE mapping (see the script).
python3 "$R/tools/patch-wine-msvcrt-datasync.py" "$R/wine/dlls/msvcrt/main.c"
# d2d1: DC render targets without IDXGISurface1 (DXMT), see the script.
case " $todo " in *" d2d1 "*) python3 "$R/tools/patch-wine-d2d1-dc-readback.py" "$R/wine/dlls/d2d1/dc_render_target.c" ;; esac
xi_patched=0
if [ -n "$XI" ]; then
    python3 "$R/tools/patch-wine-xinput-vibration.py" "$R/wine/dlls/xinput1_3/main.c" && xi_patched=1
    # Old objects from an unpatched build must not satisfy make.
    for d in $XI; do rm -f "$B/dlls/$d/arm64ec-windows/$d.dll" "$B/dlls/$d"/arm64ec-windows/*.o; done
fi
wgi_patched=0
if [ -n "$WGI" ]; then
    python3 "$R/tools/patch-wine-wgi-host-pads.py" "$R/wine/dlls/windows.gaming.input" && wgi_patched=1
    rm -f "$B/dlls/windows.gaming.input/arm64ec-windows/windows.gaming.input.dll" \
          "$B/dlls/windows.gaming.input"/arm64ec-windows/*.o
fi
# Delay imports become plain imports. lld's ARM64EC delay-load stub is x64 code
# inside .text (`lea rax, __imp_aux_X; jmp __tailMerge`), and the pool copy
# Madeira runs ARM64EC code from relocates the delay IAT to the stub's POOL
# address, so the first call executes x64 code outside the emulator's
# executable ranges: NoExec, then an unhandled c0000005 (Rockstar Games
# Launcher in d2d1's DWriteCreateFactory stub, 2026-10-03 19:42 log). Only
# when every delayed DLL ships or is built here; otherwise the module is left
# as it is.
undelayed=""
for d in $todo $OPT; do
    mk="$R/wine/dlls/$d/Makefile.in"
    delayed="$(sed -n 's/^DELAYIMPORTS[[:space:]]*=[[:space:]]*//p' "$mk")"
    [ -n "$delayed" ] && grep -q "^IMPORTS" "$mk" || continue
    ok=1
    for i in $delayed; do
        shipped "$i" || case " $todo $OPT " in *" $i "*) ;; *) ok=0 ;; esac
    done
    [ "$ok" = 1 ] || continue
    sed -i.bak -e '/^DELAYIMPORTS[[:space:]]*=/d' -e "s/^\(IMPORTS[[:space:]]*=.*\)\$/\1 $delayed/" "$mk" && rm -f "$mk.bak"
    rm -f "$B/dlls/$d/arm64ec-windows/$d.dll"
    undelayed="$undelayed $d"
done
# winegstreamer.dll (2026-12-10): its H.264 decoder MFT writes to memory and never asks for Direct3D textures (DXMT has no NV12),
# and H.264's MF_MT_MPEG_SEQUENCE_HEADER reaches the unix side (tools/patch-wine-h264-mft-cpu-output.py). A patch that does not
# apply leaves the DLL as before: its H.264 decoder then fails at the first picture of a Direct3D 11 caller.
H264P=""
case " $todo " in *" winegstreamer "*) H264P=winegstreamer ;; esac
if [ -n "$H264P" ]; then
    if python3 "$R/tools/patch-wine-h264-mft-cpu-output.py" "$R/wine"; then
        rm -f "$B/dlls/winegstreamer/arm64ec-windows/winegstreamer.dll" "$B"/dlls/winegstreamer/arm64ec-windows/*.o
    else
        echo "::warning::winegstreamer H.264 MFT patch did not apply; its H.264 decoder asks a Direct3D caller for NV12 textures"
        H264P=""
    fi
fi
# mfasfsrcsnk-optin.dll: Wine's ASF byte stream handler, patched to use winedmo (see the script). A patch that does not
# apply drops the DLL (an unpatched one would hand the game to the generic handler, which cannot read ASF here).
MFA=""
case " $OPT " in *" mfasfsrcsnk "*) MFA=mfasfsrcsnk ;; esac
if [ -n "$MFA" ]; then
    if python3 "$R/tools/patch-wine-mfasfsrcsnk-winedmo.py" "$R/wine"; then
        rm -f "$B/dlls/mfasfsrcsnk/arm64ec-windows/mfasfsrcsnk.dll" "$B"/dlls/mfasfsrcsnk/arm64ec-windows/*.o
    else
        echo "::warning::mfasfsrcsnk winedmo patch did not apply; mfasfsrcsnk-optin.dll not shipped"
        targets="${targets/ dlls\/mfasfsrcsnk\/arm64ec-windows\/mfasfsrcsnk.dll/}"
        OPT="${OPT/ mfasfsrcsnk/}"
        MFA=""
    fi
fi
# dxdiagn-optin.dll: Wine's DxDiag provider, patched so a missing DirectShow device enumerator (devenum.dll) leaves that section
# empty instead of failing IDxDiagProvider::Initialize (see the script). A patch that does not apply drops the DLL (an unpatched
# one fails Initialize here, which a program treats as no provider).
DXD=""
case " $OPT " in *" dxdiagn "*) DXD=dxdiagn ;; esac
if [ -n "$DXD" ]; then
    if python3 "$R/tools/patch-wine-dxdiagn-directshow.py" "$R/wine"; then
        rm -f "$B/dlls/dxdiagn/arm64ec-windows/dxdiagn.dll" "$B"/dlls/dxdiagn/arm64ec-windows/*.o
    else
        echo "::warning::dxdiagn DirectShow patch did not apply; dxdiagn-optin.dll not shipped"
        targets="${targets/ dlls\/dxdiagn\/arm64ec-windows\/dxdiagn.dll/}"
        OPT="${OPT/ dxdiagn/}"
        DXD=""
    fi
fi
[ -n "$targets" ] && make -C "$B" -k -j"$JOBS" $targets > "$B.build.log" 2>&1
if [ "$BUILD_MSI_WORKER" = 1 ]; then
    # Keep the ARM64EC program under a distinct name so the normal farm does
    # not replace the existing i386 msiexec links on ordinary sessions.
    if [ -f "$B/$MSI_WORKER" ] &&
       "$MINGW/llvm-readobj" --file-headers "$B/$MSI_WORKER" | grep -q 'IMAGE_FILE_MACHINE_ARM64EC' &&
       python3 "$R/tools/wine-fresh-pe.py" finish "$B/$MSI_WORKER" "$SHIP/msiexec-dual.exe.tmp" "$MINGW/llvm-strip" &&
       mv "$SHIP/msiexec-dual.exe.tmp" "$SHIP/msiexec-dual.exe"; then
        echo "::notice::native ARM64EC msiexec-dual.exe built from the Wine pin"
    else
        echo "::warning::no new ARM64EC msiexec-dual.exe built"
    fi
fi
git -C "$R/wine" checkout -- dlls/msvcrt/main.c dlls/xinput1_3/main.c dlls/d2d1/dc_render_target.c \
    dlls/windows.gaming.input/provider.c dlls/windows.gaming.input/main.c
for d in $undelayed; do git -C "$R/wine" checkout -- "dlls/$d/Makefile.in"; done
[ -n "$MFA" ] && git -C "$R/wine" checkout -- dlls/mfsrcsnk/media_source.c
[ -n "$H264P" ] && git -C "$R/wine" checkout -- dlls/winegstreamer/video_decoder.c dlls/winegstreamer/main.c
[ -n "$DXD" ] && git -C "$R/wine" checkout -- dlls/dxdiagn/provider.c
[ -n "$undelayed" ] && echo "::notice::delay imports linked as plain imports:$undelayed"
# madeira-bcd: ucrtbase-x64math.dll (see UCX above), from the restored tree:
# msvcrt/main.c no longer carries the data-sync patch, so the DLL differs from a
# plain ucrtbase build only by dlls/ucrtbase/x64math.c. Its delay imports stay,
# as in the shipped ucrtbase.dll. The four exports are checked to be x64 bodies
# before anything ships; the tree is restored afterwards.
if [ -n "$UCX" ]; then
    uc="$B/dlls/ucrtbase/arm64ec-windows/ucrtbase.dll"
    if python3 "$R/tools/patch-wine-ucrtbase-x64-math.py" "$R/wine"; then
        rm -f "$uc" "$B/dlls/ucrtbase/arm64ec-windows/x64math.o"
        make -C "$B" -j"$JOBS" dlls/ucrtbase/arm64ec-windows/ucrtbase.dll > "$B.ucrt.log" 2>&1
        if [ -f "$uc" ] && python3 "$R/tools/patch-wine-ucrtbase-x64-math.py" --verify "$uc"; then
            cp "$uc" "$SHIP/ucrtbase-x64math.dll.tmp"
            "$MINGW/llvm-strip" "$SHIP/ucrtbase-x64math.dll.tmp"
            python3 - "$SHIP/ucrtbase-x64math.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
            mv "$SHIP/ucrtbase-x64math.dll.tmp" "$SHIP/ucrtbase-x64math.dll"
            echo "::notice::ucrtbase-x64math.dll (floor and sqrt as x64 code; env.MADEIRA_UCRT_X64_MATH = 1): built next to the shipped ucrtbase.dll"
        else
            echo "::warning::ucrtbase-x64math.dll did not build or failed its check; not shipped"
            grep -m 10 "error" "$B.ucrt.log"
        fi
        rm -f "$uc"
    else
        echo "::warning::ucrtbase x64-math patch did not apply; ucrtbase-x64math.dll not shipped"
    fi
    git -C "$R/wine" checkout -- dlls/ucrtbase/Makefile.in
    rm -f "$R/wine/dlls/ucrtbase/x64math.c"
fi
# madeira-bcd: kernelbase-fibertrace.dll (see FBT above), from the restored tree.
# Verified to carry the trace and the shipped kernelbase.dll's exports before it
# ships; the tree and the patched objects are restored afterwards
# (wine/build-arm64ec is cached).
if [ -n "$FBT" ]; then
    kb="$B/dlls/kernelbase/arm64ec-windows/kernelbase.dll"
    kbsrc="dlls/kernelbase/kernelbase.h dlls/kernelbase/thread.c dlls/kernelbase/debug.c dlls/kernelbase/file.c dlls/kernelbase/sync.c"
    if python3 "$R/tools/patch-wine-kernelbase-fibertrace.py" "$R/wine"; then
        rm -f "$kb" "$B"/dlls/kernelbase/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" dlls/kernelbase/arm64ec-windows/kernelbase.dll > "$B.kernelbase.log" 2>&1
        if [ -f "$kb" ] && cp "$kb" "$SHIP/kernelbase-fibertrace.dll.tmp" &&
           "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$SHIP/kernelbase-fibertrace.dll.tmp" &&
           python3 "$R/tools/patch-wine-kernelbase-fibertrace.py" --verify "$SHIP/kernelbase-fibertrace.dll.tmp" "$SHIP/kernelbase.dll"; then
            mv "$SHIP/kernelbase-fibertrace.dll.tmp" "$SHIP/kernelbase-fibertrace.dll"
            echo "::notice::kernelbase-fibertrace.dll (fiber calls logged as [fiber-trace]; env.MADEIRA_FIBER_TRACE = 1): built next to the shipped kernelbase.dll"
        else
            rm -f "$SHIP/kernelbase-fibertrace.dll.tmp"
            echo "::warning::kernelbase-fibertrace.dll did not build or failed its check; not shipped (env.MADEIRA_FIBER_TRACE = 1 does nothing)"
            grep -m 10 "error" "$B.kernelbase.log"
        fi
    else
        echo "::warning::kernelbase fiber-trace patch did not apply; kernelbase-fibertrace.dll not shipped"
    fi
    # shellcheck disable=SC2086 # the list is five fixed paths
    git -C "$R/wine" checkout -- $kbsrc
    rm -f "$kb" "$B"/dlls/kernelbase/arm64ec-windows/*.o
fi
# madeira-bcd: kernelbase-optin.dll (see ZMP above), from the restored tree (the fiber-trace block above put its five files back).
# Only from a kernelbase the pin left as it is; verified to carry the switch's UTF-16 name and the shipped kernelbase.dll's exports
# before it ships (tools/verify-kernelbase-optin.py). Its objects are removed afterwards like the fiber-trace block's.
if [ -n "$ZMP" ]; then
    kb="$B/dlls/kernelbase/arm64ec-windows/kernelbase.dll"
    ZMPDIAG=0
    ZMPOVL=0
    if git -C "$R/wine" diff --quiet -- dlls/kernelbase; then
        # madeira-bcd (night round 2026-11-11, G5 S7; Glyphica 8YHNJ0): GetProcessMitigationPolicy says what it did and the opt-in kernelbase exports
        # SetProcessValidCallTargets (tools/patch-wine-zero-mitigation-diag.py); the two files are put back below. A patch that does not apply
        # builds the kernelbase as before.
        python3 "$R/tools/patch-wine-zero-mitigation-diag.py" "$R/wine" && ZMPDIAG=1 \
            || echo "::warning::kernelbase zero-mitigation diagnostic patch did not apply; kernelbase-optin.dll is built without it"
        # madeira-bcd (build 666, pull request #55 by bogsen): the nonblocking overlapped poll (env.MADEIRA_OVERLAPPED_SYSTEM_APC = 1, default
        # off) for 64-bit programs, only in this opt-in kernelbase; dlls/kernelbase/file.c is put back below. The script leaves the already
        # patched unix sync.c as it is.
        python3 "$R/tools/patch-wine-overlapped-system-apc.py" "$R/wine" && ZMPOVL=1 \
            || echo "::warning::overlapped poll patch did not apply; kernelbase-optin.dll is built without it"
        rm -f "$kb" "$B"/dlls/kernelbase/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" dlls/kernelbase/arm64ec-windows/kernelbase.dll > "$B.kernelbase-optin.log" 2>&1
        if [ -f "$kb" ] && cp "$kb" "$SHIP/kernelbase-optin.dll.tmp" &&
           "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$SHIP/kernelbase-optin.dll.tmp" &&
           python3 "$R/tools/verify-kernelbase-optin.py" "$SHIP/kernelbase-optin.dll.tmp" "$SHIP/kernelbase.dll"; then
            mv "$SHIP/kernelbase-optin.dll.tmp" "$SHIP/kernelbase-optin.dll"
            echo "::notice::kernelbase-optin.dll (the tree's kernelbase; env.MADEIRA_OPTIN_DLLS = kernelbase): built next to the shipped kernelbase.dll"
            if [ "$ZMPOVL" = 1 ] && ! python3 -c 'import sys; sys.exit("MADEIRA_OVERLAPPED_SYSTEM_APC".encode("utf-16-le") not in open(sys.argv[1], "rb").read())' "$SHIP/kernelbase-optin.dll"; then
                echo "::warning::kernelbase-optin.dll was built with the overlapped poll patch but does not carry its switch's name"
            fi
        else
            rm -f "$SHIP/kernelbase-optin.dll.tmp"
            echo "::warning::kernelbase-optin.dll did not build or failed its check; not shipped (env.MADEIRA_OPTIN_DLLS = kernelbase does nothing)"
            grep -m 10 "error" "$B.kernelbase-optin.log"
        fi
    else
        echo "::warning::wine/dlls/kernelbase differs from the pin; kernelbase-optin.dll not built"
    fi
    if [ "$ZMPDIAG" = 1 ]; then git -C "$R/wine" checkout -- dlls/kernelbase/process.c dlls/kernelbase/kernelbase.spec; fi
    if [ "$ZMPOVL" = 1 ]; then git -C "$R/wine" checkout -- dlls/kernelbase/file.c; fi
    rm -f "$kb" "$B"/dlls/kernelbase/arm64ec-windows/*.o
fi
# madeira-bcd (build 663): kernel32-usd.dll (see KUD above), from a kernel32 the pin left as it is; sync.c is put back afterwards.
if [ -n "$KUD" ]; then
    k32="$B/dlls/kernel32/arm64ec-windows/kernel32.dll"
    if git -C "$R/wine" diff --quiet -- dlls/kernel32; then
        if python3 "$R/tools/patch-wine-kernel32-usd-direct.py" "$R/wine/dlls/kernel32/sync.c"; then
            rm -f "$k32" "$B"/dlls/kernel32/arm64ec-windows/*.o
            make -C "$B" -j"$JOBS" dlls/kernel32/arm64ec-windows/kernel32.dll > "$B.kernel32-usd.log" 2>&1
            if [ -f "$k32" ] && cp "$k32" "$SHIP/kernel32-usd.dll.tmp" &&
               "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$SHIP/kernel32-usd.dll.tmp" &&
               python3 "$R/tools/verify-kernel32-usd.py" "$SHIP/kernel32-usd.dll.tmp" "$SHIP/kernel32.dll"; then
                mv "$SHIP/kernel32-usd.dll.tmp" "$SHIP/kernel32-usd.dll"
                echo "::notice::kernel32-usd.dll (GetTickCount without a fault per call; env.MADEIRA_USD_DIRECT = 0 keeps the shipped one): built next to the shipped kernel32.dll"
            else
                rm -f "$SHIP/kernel32-usd.dll.tmp"
                echo "::warning::kernel32-usd.dll did not build or failed its check; not shipped (every session runs the shipped kernel32.dll)"
                grep -m 10 "error" "$B.kernel32-usd.log"
            fi
        else
            echo "::warning::the kernel32 usd-direct patch did not apply; kernel32-usd.dll not built"
        fi
        git -C "$R/wine" checkout -- dlls/kernel32/sync.c
    else
        echo "::warning::wine/dlls/kernel32 differs from the pin; kernel32-usd.dll not built"
    fi
    rm -f "$k32" "$B"/dlls/kernel32/arm64ec-windows/*.o
fi
# madeira-bcd (OpenGL): opengl32-optin.dll (see OGL above), from the restored tree. Only from an opengl32 the pin left as it is and that has the
# fork's change; stripped like the kernelbase variant and padded to at least SizeOfImage + 0x10000 like the other extra DLLs; verified (the
# shipped DLL's machine and exports, not based at 0x7a800000) before it ships. Its delay import of glu32 stays, as in the shipped file. The
# objects are removed afterwards (wine/build-arm64ec is cached).
if [ -n "$OGL" ]; then
    og="$B/dlls/opengl32/arm64ec-windows/opengl32.dll"
    og_tmp="$SHIP/opengl32-optin.dll.tmp"
    if git -C "$R/wine" diff --quiet -- dlls/opengl32 && grep -q "ios_wow_host_ptr" "$R/wine/dlls/opengl32/unix_private.h"; then
        rm -f "$og" "$B"/dlls/opengl32/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" dlls/opengl32/arm64ec-windows/opengl32.dll > "$B.opengl32.log" 2>&1
        if [ -f "$og" ] && cp "$og" "$og_tmp" && "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$og_tmp"; then
            python3 - "$og_tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
            if python3 "$R/tools/verify-opengl32-optin.py" "$og_tmp" "$SHIP/opengl32.dll"; then
                mv "$og_tmp" "$SHIP/opengl32-optin.dll"
                echo "::notice::opengl32-optin.dll (the tree's opengl32 with the default image base; linked as opengl32.dll only for a game whose gl-backend key is on): built next to the shipped opengl32.dll"
            else
                rm -f "$og_tmp"
                echo "::warning::opengl32-optin.dll failed its check; not shipped (gl-backend = zink or gles then cannot work for a 64-bit game)"
            fi
        else
            rm -f "$og_tmp"
            echo "::warning::opengl32-optin.dll did not build; gl-backend = zink or gles cannot work for a 64-bit game"
            grep -m 10 "error" "$B.opengl32.log"
        fi
    else
        echo "::warning::wine/dlls/opengl32 differs from the pin or lacks the fork's winios change; opengl32-optin.dll not built"
    fi
    rm -f "$og" "$B"/dlls/opengl32/arm64ec-windows/*.o
fi
# madeira-bcd: setupapi-optin.dll (see SDL above), from the restored tree. Stripped the way
# build/wine-pe/build-modules.sh strips the shipped one (--strip-debug), padded to at least SizeOfImage
# + 0x10000 like the other extra DLLs, and verified (the lock's marker, the shipped setupapi.dll's
# exports) before it ships. Its delay imports stay, as in the shipped setupapi.dll. The tree and the
# patched objects are restored afterwards (wine/build-arm64ec is cached).
if [ -n "$SDL" ]; then
    sa="$B/dlls/setupapi/arm64ec-windows/setupapi.dll"
    sdl_tmp="$SHIP/setupapi-optin.dll.tmp"
    if python3 "$R/tools/patch-wine-setupapi-devinst-lock.py" "$R/wine"; then
        rm -f "$sa" "$B"/dlls/setupapi/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" dlls/setupapi/arm64ec-windows/setupapi.dll > "$B.setupapi.log" 2>&1
        if [ -f "$sa" ] && cp "$sa" "$sdl_tmp" && "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$sdl_tmp"; then
            python3 - "$sdl_tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
            if python3 "$R/tools/patch-wine-setupapi-devinst-lock.py" --verify "$sdl_tmp" "$SHIP/setupapi.dll"; then
                mv "$sdl_tmp" "$SHIP/setupapi-optin.dll"
                echo "::notice::setupapi-optin.dll (the shipped setupapi.dll with a lock round the device node table; linked as setupapi.dll only for a game with setupapi in env.MADEIRA_OPTIN_DLLS): built next to the shipped setupapi.dll"
            else
                rm -f "$sdl_tmp"
                echo "::warning::setupapi-optin.dll failed its check; not shipped (env.MADEIRA_OPTIN_DLLS = setupapi does nothing)"
            fi
        else
            rm -f "$sdl_tmp"
            echo "::warning::setupapi-optin.dll did not build; env.MADEIRA_OPTIN_DLLS = setupapi does nothing"
            grep -m 10 "error" "$B.setupapi.log"
        fi
    else
        echo "::warning::setupapi devinst-lock patch did not apply; setupapi-optin.dll not shipped"
    fi
    git -C "$R/wine" checkout -- dlls/setupapi/devinst.c
    rm -f "$sa" "$B"/dlls/setupapi/arm64ec-windows/*.o
fi
if [ -n "$SECHOST" ]; then
    (
        source="$R/wine/dlls/sechost/service.c"
        object="$B/${SECHOST%/*}/service.o"
        binary="$B/$SECHOST"
        variant="$SHIP/sechost-optin.dll.tmp"
        backup="$(mktemp)" || exit 1
        cp -p "$source" "$backup" || exit 1
        trap 'cp -p "$backup" "$source"; rm -f "$backup" "$object" "$binary" "$variant"' EXIT
        python3 "$R/tools/patch-wine-sechost-notify.py" "$R/wine" &&
        rm -f "$object" "$binary" &&
        make -C "$B" -j"$JOBS" "$SECHOST" >"$B.sechost.log" 2>&1 &&
        python3 "$R/tools/wine-fresh-pe.py" finish "$binary" "$variant" "$MINGW/llvm-strip" --keep-symbols &&
        LC_ALL=C grep -aqF '[sechost-notify] notification handle is outside the live list' "$variant" &&
        "$MINGW/llvm-readobj" --file-headers "$variant" | grep -q 'IMAGE_FILE_MACHINE_ARM64EC' &&
        diff -q <("$MINGW/llvm-readobj" --coff-exports "$SHIP/sechost.dll" | sed -n -E '/^[[:space:]]+(Ordinal|Name):/p') \
                <("$MINGW/llvm-readobj" --coff-exports "$variant" | sed -n -E '/^[[:space:]]+(Ordinal|Name):/p') &&
        mv "$variant" "$SHIP/sechost-optin.dll" &&
        echo "::notice::ARM64EC sechost-optin.dll includes the device-notification guard"
    ) || echo "::warning::sechost-optin.dll did not build or did not match sechost.dll exports"
fi
# madeira-bcd: dcomp-optin.dll (see DCO above), from the restored tree. The patched device.c includes dcomp.h, which widl makes from
# include/dcomp.idl (and its two imports) in a make of its own first: the object's dependencies were computed from the stub, so a
# parallel make would not wait for them. Stripped and padded like setupapi-optin.dll, verified (the null compositor's marker, the
# shipped dcomp.dll's exports) before it ships; the tree and the objects are restored afterwards.
if [ -n "$DCO" ]; then
    dc="$B/dlls/dcomp/arm64ec-windows/dcomp.dll"
    dc_tmp="$SHIP/dcomp-optin.dll.tmp"
    if python3 "$R/tools/patch-wine-dcomp-null.py" "$R/wine"; then
        rm -f "$dc" "$B"/dlls/dcomp/arm64ec-windows/*.o
        make -C "$B" include/dcomp.h include/dcompanimation.h include/dcomptypes.h > "$B.dcomp.log" 2>&1
        make -C "$B" -j"$JOBS" dlls/dcomp/arm64ec-windows/dcomp.dll >> "$B.dcomp.log" 2>&1
        if [ -f "$dc" ] && cp "$dc" "$dc_tmp" && "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$dc_tmp"; then
            python3 - "$dc_tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
            if python3 "$R/tools/patch-wine-dcomp-null.py" --verify "$dc_tmp" "$SHIP/dcomp.dll"; then
                mv "$dc_tmp" "$SHIP/dcomp-optin.dll"
                echo "::notice::dcomp-optin.dll (a DirectComposition device that draws nothing; linked as dcomp.dll only for a game with dcomp in env.MADEIRA_OPTIN_DLLS): built next to the shipped dcomp.dll"
            else
                rm -f "$dc_tmp"
                echo "::warning::dcomp-optin.dll failed its check; not shipped (env.MADEIRA_OPTIN_DLLS = dcomp does nothing)"
            fi
        else
            rm -f "$dc_tmp"
            echo "::warning::dcomp-optin.dll did not build; env.MADEIRA_OPTIN_DLLS = dcomp does nothing"
            grep -m 10 "error" "$B.dcomp.log"
        fi
    else
        echo "::warning::the dcomp null-compositor patch did not apply; dcomp-optin.dll not shipped"
    fi
    git -C "$R/wine" checkout -- dlls/dcomp/device.c
    rm -f "$dc" "$B"/dlls/dcomp/arm64ec-windows/*.o
fi
# madeira-bcd: combase-optin.dll (see CMB above), from the restored tree. Stripped and padded like setupapi-optin.dll, verified (the implicit
# MTA's marker, the shipped combase.dll's machine and exports) before it ships. The tree and the patched objects are restored afterwards
# (wine/build-arm64ec is cached).
if [ -n "$CMB" ]; then
    cb="$B/dlls/combase/arm64ec-windows/combase.dll"
    cb_tmp="$SHIP/combase-optin.dll.tmp"
    if python3 "$R/tools/patch-wine-combase-implicit-mta.py" "$R/wine"; then
        rm -f "$cb" "$B"/dlls/combase/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" dlls/combase/arm64ec-windows/combase.dll > "$B.combase.log" 2>&1
        if [ -f "$cb" ] && cp "$cb" "$cb_tmp" && "$MINGW/arm64ec-w64-mingw32-strip" --strip-debug "$cb_tmp"; then
            python3 - "$cb_tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
            if python3 "$R/tools/patch-wine-combase-implicit-mta.py" --verify "$cb_tmp" "$SHIP/combase.dll"; then
                mv "$cb_tmp" "$SHIP/combase-optin.dll"
                echo "::notice::combase-optin.dll (the shipped combase.dll with an implicit MTA for a thread that never started COM; linked as combase.dll only for a game with combase in env.MADEIRA_OPTIN_DLLS): built next to the shipped combase.dll"
            else
                rm -f "$cb_tmp"
                echo "::warning::combase-optin.dll failed its check; not shipped (env.MADEIRA_OPTIN_DLLS = combase does nothing)"
            fi
        else
            rm -f "$cb_tmp"
            echo "::warning::combase-optin.dll did not build; env.MADEIRA_OPTIN_DLLS = combase does nothing"
            grep -m 10 "error" "$B.combase.log"
        fi
    else
        echo "::warning::the combase implicit-MTA patch did not apply; combase-optin.dll not shipped"
    fi
    git -C "$R/wine" checkout -- dlls/combase/apartment.c
    rm -f "$cb" "$B"/dlls/combase/arm64ec-windows/*.o
fi
# madeira-bcd: ntdll-sync.dll (see NTS above), from the restored tree. First the
# unpatched ntdll.dll, which must equal the shipped one apart from its time
# stamps; then the patched one, verified before it ships. The tree and the
# ntdll objects are restored afterwards (wine/build-arm64ec is cached).
if [ -n "$NTS" ]; then
    nt="$B/dlls/ntdll/arm64ec-windows/ntdll.dll"
    ntflags="-g -O2"
    ntsrc="$(sed -n 's/^srcdir = //p' "$B/Makefile")"
    case "$ntsrc" in /*) ntflags="$ntflags -ffile-prefix-map=$ntsrc=.. -fno-file-reproducible" ;; esac
    ntdll_make() {
        rm -f "$nt" "$B"/dlls/ntdll/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" arm64ec_CFLAGS="$ntflags" x86_64_CFLAGS="$ntflags" \
            dlls/ntdll/arm64ec-windows/ntdll.dll >> "$B.ntdll.log" 2>&1 && [ -f "$nt" ]
    }
    # stripped and padded to SizeOfImage + 0x50000, as build/wine-pe/build-ntdll.sh does
    ntdll_ship() {
        cp "$nt" "$1" && "$MINGW/arm64ec-w64-mingw32-strip" "$1" && python3 - "$1" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x50000
if len(d) > target:
    raise SystemExit("ntdll is larger than SizeOfImage + 0x50000")
open(p, 'ab').write(b'\0' * (target - len(d)))
PY
    }
    : > "$B.ntdll.log"
    if ntdll_make && ntdll_ship "$B/ntdll-stock.dll" &&
       python3 "$R/tools/patch-wine-ntdll-sync.py" --same-as "$B/ntdll-stock.dll" "$SHIP/ntdll.dll"; then
        if python3 "$R/tools/patch-wine-ntdll-sync.py" "$R/wine" && ntdll_make &&
           ntdll_ship "$SHIP/ntdll-sync.dll.tmp" &&
           python3 "$R/tools/patch-wine-ntdll-sync.py" --verify "$SHIP/ntdll-sync.dll.tmp" "$SHIP/ntdll.dll"; then
            mv "$SHIP/ntdll-sync.dll.tmp" "$SHIP/ntdll-sync.dll"
            echo "::notice::ntdll-sync.dll (cheaper SRW locks and critical sections; opt-in, mapped only with env.MADEIRA_NTDLL_SYNC = 1 or native): built next to the shipped ntdll.dll"
        else
            rm -f "$SHIP/ntdll-sync.dll.tmp"
            echo "::warning::ntdll-sync.dll did not build or failed its check; not shipped (games map the shipped ntdll.dll)"
            grep -m 10 "error" "$B.ntdll.log"
        fi
    else
        echo "::warning::this tree does not rebuild the shipped ntdll.dll apart from time stamps; ntdll-sync.dll not shipped"
        grep -m 10 "error" "$B.ntdll.log"
    fi
    git -C "$R/wine" checkout -- dlls/ntdll/sync.c dlls/ntdll/ntdll.spec dlls/ntdll/Makefile.in
    rm -f "$R/wine/dlls/ntdll/sync_x64.c" "$nt" "$B"/dlls/ntdll/arm64ec-windows/*.o "$B/ntdll-stock.dll"
fi
# madeira-bcd, from thebcd69/bcd-games#4 and thebcd69/bcd-wine#1 by mckenna654 (modified 2026-10-24): ntdll-xsec.dll (see XSE above),
# from the restored tree, the same way as ntdll-sync.dll: first the unpatched ntdll.dll, which must equal the shipped one apart from its
# time stamps (the check is patch-wine-ntdll-sync.py's --same-as); then the patched one, verified before it ships (marker, log strings,
# the stock export set, room for the RtlPcToFileHeader trampoline). The tree and the ntdll objects are restored afterwards
# (wine/build-arm64ec is cached). A failure ships nothing: env.MADEIRA_NTDLL_XSEC = 1 then maps the shipped ntdll.dll.
if [ -n "$XSE" ]; then
    xnt="$B/dlls/ntdll/arm64ec-windows/ntdll.dll"
    xflags="-g -O2"
    xsrc="$(sed -n 's/^srcdir = //p' "$B/Makefile")"
    case "$xsrc" in /*) xflags="$xflags -ffile-prefix-map=$xsrc=.. -fno-file-reproducible" ;; esac
    xse_make() {
        rm -f "$xnt" "$B"/dlls/ntdll/arm64ec-windows/*.o
        make -C "$B" -j"$JOBS" arm64ec_CFLAGS="$xflags" x86_64_CFLAGS="$xflags" \
            dlls/ntdll/arm64ec-windows/ntdll.dll >> "$B.ntdll-xsec.log" 2>&1 && [ -f "$xnt" ]
    }
    # stripped and padded to SizeOfImage + 0x50000, as build/wine-pe/build-ntdll.sh does
    xse_ship() {
        cp "$xnt" "$1" && "$MINGW/arm64ec-w64-mingw32-strip" "$1" && python3 - "$1" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x50000
if len(d) > target:
    raise SystemExit("ntdll is larger than SizeOfImage + 0x50000")
open(p, 'ab').write(b'\0' * (target - len(d)))
PY
    }
    : > "$B.ntdll-xsec.log"
    if xse_make && xse_ship "$B/ntdll-xsec-stock.dll" &&
       python3 "$R/tools/patch-wine-ntdll-sync.py" --same-as "$B/ntdll-xsec-stock.dll" "$SHIP/ntdll.dll"; then
        if python3 "$R/tools/patch-wine-ntdll-xsec.py" "$R/wine" && xse_make &&
           xse_ship "$SHIP/ntdll-xsec.dll.tmp" &&
           python3 "$R/tools/patch-wine-ntdll-xsec.py" --verify "$SHIP/ntdll-xsec.dll.tmp" "$SHIP/ntdll.dll"; then
            mv "$SHIP/ntdll-xsec.dll.tmp" "$SHIP/ntdll-xsec.dll"
            echo "::notice::ntdll-xsec.dll (executable views of non-image sections told to the emulator, two code-probe recoveries; opt-in, mapped only with env.MADEIRA_NTDLL_XSEC = 1): built next to the shipped ntdll.dll"
        else
            rm -f "$SHIP/ntdll-xsec.dll.tmp"
            echo "::warning::ntdll-xsec.dll did not build or failed its check; not shipped (env.MADEIRA_NTDLL_XSEC = 1 maps the shipped ntdll.dll)"
            grep -m 10 "error" "$B.ntdll-xsec.log"
        fi
    else
        echo "::warning::this tree does not rebuild the shipped ntdll.dll apart from time stamps; ntdll-xsec.dll not shipped"
        grep -m 10 "error" "$B.ntdll-xsec.log"
    fi
    git -C "$R/wine" checkout -- dlls/ntdll/signal_arm64ec.c
    rm -f "$xnt" "$B"/dlls/ntdll/arm64ec-windows/*.o "$B/ntdll-xsec-stock.dll"
fi
xi_built=0; xi_failed=""
if [ "$xi_patched" = 1 ]; then
    for d in $XI; do
        f="$B/dlls/$d/arm64ec-windows/$d.dll"
        if [ ! -f "$f" ]; then xi_failed="$xi_failed $d"; continue; fi
        cp "$f" "$SHIP/$d.dll.tmp"
        "$MINGW/llvm-strip" "$SHIP/$d.dll.tmp"
        python3 - "$SHIP/$d.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
        mv "$SHIP/$d.dll.tmp" "$SHIP/$d.dll"
        xi_built=$((xi_built + 1))
    done
    echo "::notice::xinput with host rumble (ml2106): replaced $xi_built shipped DLLs${xi_failed:+ (failed, shipped copy kept:$xi_failed)}"
elif [ -n "$XI" ]; then
    echo "::warning::xinput rumble patch did not apply; shipped xinput DLLs kept"
fi
if [ "$wgi_patched" = 1 ]; then
    f="$B/dlls/windows.gaming.input/arm64ec-windows/windows.gaming.input.dll"
    if [ -f "$f" ]; then
        cp "$f" "$SHIP/windows.gaming.input.dll.tmp"
        "$MINGW/llvm-strip" "$SHIP/windows.gaming.input.dll.tmp"
        python3 - "$SHIP/windows.gaming.input.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
        mv "$SHIP/windows.gaming.input.dll.tmp" "$SHIP/windows.gaming.input.dll"
        echo "::notice::windows.gaming.input with XInput pads as gamepads (MADEIRA_WGI_HOST_PADS=1): replaced the shipped DLL"
    else
        echo "::warning::windows.gaming.input with XInput pads did not build; shipped DLL kept"
    fi
elif [ -n "$WGI" ]; then
    echo "::warning::windows.gaming.input host-pad patch did not apply; shipped DLL kept"
fi
built=0; failed=""
for d in $todo; do
    f="$B/dlls/$d/arm64ec-windows/$d.dll"
    if [ ! -f "$f" ]; then failed="$failed $d"; continue; fi
    cp "$f" "$SHIP/$d.dll.tmp"
    "$MINGW/llvm-strip" "$SHIP/$d.dll.tmp"
    python3 - "$SHIP/$d.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
    mv "$SHIP/$d.dll.tmp" "$SHIP/$d.dll"
    built=$((built + 1))
done
if [ -n "$WER" ]; then
    f="$B/dlls/wer/arm64ec-windows/wer.dll"
    if [ -f "$f" ]; then
        cp "$f" "$SHIP/wer-optin.dll.tmp"
        "$MINGW/llvm-strip" "$SHIP/wer-optin.dll.tmp"
        python3 - "$SHIP/wer-optin.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
        mv "$SHIP/wer-optin.dll.tmp" "$SHIP/wer-optin.dll"
        echo "::notice::wer-optin.dll (Wine's wer.dll, linked as wer.dll only with env.MADEIRA_WER = 1): built; no wer.dll is shipped"
    else
        echo "::warning::wer-optin.dll did not build; env.MADEIRA_WER = 1 does nothing"
    fi
fi
if [ -n "$WTY" ]; then
    f="$B/dlls/wintypes/arm64ec-windows/wintypes.dll"
    if [ -f "$f" ]; then
        cp "$f" "$SHIP/wintypes-optin.dll.tmp"
        "$MINGW/llvm-strip" "$SHIP/wintypes-optin.dll.tmp"
        python3 - "$SHIP/wintypes-optin.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
        mv "$SHIP/wintypes-optin.dll.tmp" "$SHIP/wintypes-optin.dll"
        echo "::notice::wintypes-optin.dll (Wine's wintypes.dll, linked as wintypes.dll only with env.MADEIRA_WINTYPES = 1): built; no wintypes.dll is shipped"
    else
        echo "::warning::wintypes-optin.dll did not build; env.MADEIRA_WINTYPES = 1 does nothing"
    fi
fi
if [ -n "$MFA" ]; then
    f="$B/dlls/mfasfsrcsnk/arm64ec-windows/mfasfsrcsnk.dll"
    if [ -f "$f" ] && ! python3 "$R/tools/patch-wine-mfasfsrcsnk-winedmo.py" --verify "$f"; then
        echo "::warning::mfasfsrcsnk.dll failed its check (no winedmo patch); not shipped"
        rm -f "$f"
    fi
fi
if [ -n "$DXD" ]; then
    f="$B/dlls/dxdiagn/arm64ec-windows/dxdiagn.dll"
    if [ -f "$f" ] && ! python3 "$R/tools/patch-wine-dxdiagn-directshow.py" --verify "$f"; then
        echo "::warning::dxdiagn.dll failed its check (no DirectShow patch); not shipped"
        rm -f "$f"
    fi
fi
for d in $OPT; do
    f="$B/dlls/$d/arm64ec-windows/$d.dll"
    if [ -f "$f" ]; then
        cp "$f" "$SHIP/$d-optin.dll.tmp"
        "$MINGW/llvm-strip" "$SHIP/$d-optin.dll.tmp"
        python3 - "$SHIP/$d-optin.dll.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
        mv "$SHIP/$d-optin.dll.tmp" "$SHIP/$d-optin.dll"
        echo "::notice::$d-optin.dll (Wine's $d.dll, linked as $d.dll only for a game with $d in env.MADEIRA_OPTIN_DLLS): built"
    else
        echo "::warning::$d-optin.dll did not build; env.MADEIRA_OPTIN_DLLS = $d does nothing"
    fi
done
if [ -n "$ECC" ]; then
    f="$B/programs/cmd/arm64ec-windows/cmd.exe"
    if [ -f "$f" ]; then
        cp "$f" "$SHIP/cmd.exe.tmp"
        "$MINGW/llvm-strip" "$SHIP/cmd.exe.tmp"
        if python3 - "$SHIP/cmd.exe.tmp" <<'PY'
import struct, sys
p = sys.argv[1]; d = open(p, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
if d[pe:pe + 4] != b'PE\0\0' or struct.unpack_from('<H', d, pe + 4)[0] != 0x8664:
    sys.exit(1)
target = struct.unpack_from('<I', d, pe + 24 + 56)[0] + 0x10000
if len(d) < target:
    open(p, 'ab').write(b'\0' * (target - len(d)))
PY
        then
            mv "$SHIP/cmd.exe.tmp" "$SHIP/cmd.exe"
            echo "::notice::cmd.exe for ARM64EC sessions (Wine's programs/cmd built for arm64ec): built"
        else
            rm -f "$SHIP/cmd.exe.tmp"
            echo "::warning::cmd.exe for ARM64EC sessions is not a 0x8664 image; not shipped (ARM64EC sessions keep the aarch64 cmd.exe)"
        fi
    else
        echo "::warning::cmd.exe for ARM64EC sessions did not build; ARM64EC sessions keep the aarch64 cmd.exe"
    fi
fi
echo "::notice::built $built extra Wine DLLs for arm64ec${failed:+ (failed:$failed)}$([ "$STALE_EXTRAS" = 1 ] && echo " (extras of an earlier run rebuilt: MADEIRA_EXTRAS_REBUILD=1)")"
[ -n "$failed" ] && grep -m 10 "error" "$B.build.log"
[ "${MADEIRA_EXTRAS_REBUILD:-0}" = 1 ] && [ -z "$failed" ] && extras_stamp > "$EXTRAS_STAMP_FILE"
exit 0
