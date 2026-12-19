#!/usr/bin/env python3
# Portions copyright 2026 Paulo Eduardo Correa: code taken from https://github.com/thebcd69/bcd-games (pull request #51 by pauloec)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Portions copyright 2026 Bogdan Seniuc: code taken from https://github.com/thebcd69/bcd-games (pull request #55 by bogsen)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Portions copyright 2026 ft7t8drgwf-wq and alantangok: code taken from https://github.com/willfaust/Madeira (pull request #498; commit 9806664)
# under GPL-3.0-or-later and modified for BCD in October and November 2026. See THIRD-PARTY-NOTICES.md.
# Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
"""Generate app/Madeira/ConfigCatalog.generated.swift: every option Madeira reads.

Two kinds of option live in Documents/bcd.cfg:
  - plain keys ("vram-mb = 4352"), read through build/madeira_cfg.h
    (madeira_cfg_get/int/bool), the D3D12 runtime (mad_cfg_int_pe/str_pe) or
    the app (MadeiraConfig.get/bool/flag);
  - environment switches ("env.NAME = value"), which the app exports before
    Wine starts; any MADEIRA_*/DXMT_*/MYTHIC_* name the code reads with getenv,
    GetEnvironmentVariable, env::getEnvVar, madeiraSwitch, ios_srv_switch or a flag helper.

The scan covers the tracked sources of this repository and of the wine, DXMT
and FEX submodules. Each option gets its type and default from the reading
call, a subsystem from the file it is read in, and the comment next to the
first read. OVERLAY adds titles and fixed choices for the options that have a
dedicated place in Settings.

    build/tools/gen-config-catalog.py           rewrite the Swift catalog
    build/tools/gen-config-catalog.py --check   exit 1 if it is out of date
"""
import collections, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bcd_brand import display  # the app's name in the notes people read is BCD

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OUT = os.path.join(ROOT, "app", "Madeira", "ConfigCatalog.generated.swift")
REPOS = {
    ".": ["build", "app", "madeira-d3d12/src", "madeira-dock/src"],
    "dxmt": ["src"],
    "wine": ["dlls", "server"],
    "FEX": ["Source", "FEXCore/Source"],
}
EXT = (".c", ".h", ".m", ".mm", ".cpp", ".hpp", ".cc", ".swift")
SKIP = ("/host-tests/", "/ffmpeg/", "ConfigCatalog.generated.swift")

CFG = re.compile(r'\b(madeira_cfg_(?:get|int|bool)|mad_cfg_(?:int|str)_pe|'
                 r'MadeiraConfig\.(?:get|bool|flag))\(\s*"([A-Za-z0-9._-]+)"\s*(?:,\s*([^,)]+))?')
ENV = re.compile(r'\b(getenv|GetEnvironmentVariable[AW]?|env::getEnvVar|madeiraSwitch|'
                 r'madeira_switch_for_caller|mad_env_is_zero|flag|envFlag|ios_srv_switch|sessionValue)\(\s*L?"((?:MADEIRA|DXMT|MYTHIC)_[A-Z0-9_]+)"'
                 r'\s*(?:,\s*(?:fallback:|default:)?\s*([^,)]+))?')
BOOL_READERS = {"madeira_cfg_bool", "MadeiraConfig.bool", "MadeiraConfig.flag", "flag", "envFlag",
                "madeiraSwitch", "madeira_switch_for_caller", "mad_env_is_zero"}
INT_READERS = {"madeira_cfg_int", "mad_cfg_int_pe"}

# Titles, kinds and fixed choices for options with a dedicated Settings row.
# "choices" are (value, label); the empty value means "remove the key".
OVERLAY = {
    # BCD in the background (Madeira #498; app/Madeira/BackgroundRun.swift, build/ntdll-unix/audio_null_ios.c). Off until
    # the player turns it on: Settings > Memory & performance > In the background writes background-run and background-download.
    "background-run": {"category": "App & front end", "title": "Keep a game running in the background (minutes)",
                "kind": "int", "default": "0", "sources": ["app/Madeira/BackgroundRun.swift"],
                "note": "Minutes a running game keeps going after you switch apps or lock the screen, so a long load "
                        "finishes while you are away. Loading and other CPU work go on; drawing waits until BCD is "
                        "back. The game's sound is muted meanwhile (background-sound). 0: iOS pauses the game within "
                        "seconds, as before. A game's own config can set it. [bg-run] lines in the log."},
    "background-gpu-gate": {"category": "App & front end", "title": "Hold GPU work in the background",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/BackgroundRun.swift"],
                "note": "On by default, and used only when a game is kept running in the background. While BCD is not "
                        "the active app, any thread other than the app's main thread that commits a Metal command "
                        "buffer waits until BCD is back, so a game that keeps loading in the background (Zink OpenGL, "
                        "Direct3D, Vulkan) never sends GPU work iOS refuses and never loses its device. [metal-bg] "
                        "lines in the log. 0: not installed, and the game is kept running without it."},
    "background-cpu": {"category": "App & front end", "title": "CPU cap in the background (% of one core)",
                "kind": "int", "default": "50", "sources": ["app/Madeira/BackgroundRun.swift"],
                "note": "While BCD keeps a game or a download running in the background, its CPU use is held under "
                        "this percent of one core on average (threads are paused for 100 ms at a time when it is over), "
                        "because iOS ends a background app that averages more than about 80% for a minute. Higher loads "
                        "faster but risks that. 0: no cap. A game's own config can set it. [bg-cpu] lines in the log."},
    "background-download": {"category": "App & front end", "title": "Keep downloads running in the background (minutes)",
                "kind": "int", "default": "0", "sources": ["app/Madeira/BackgroundRun.swift"],
                "note": "Minutes a Steam, Epic, GOG, EA or itch.io download keeps going after you switch apps or lock "
                        "the screen, when iOS would otherwise stop it (before iOS 26, or when iOS refuses the system "
                        "download task). Then it pauses cleanly and continues when BCD is active again. 0: only iOS's "
                        "short grace period, as before."},
    "background-sound": {"category": "App & front end", "title": "Game sound in the background",
                "kind": "bool", "default": "0", "sources": ["app/Madeira/BackgroundRun.swift"],
                "note": "Off by default: while a game keeps running in the background its sound is muted, and other "
                        "apps' audio plays normally. 1: you keep hearing the game. A game's own config can set it."},
    "env.MADEIRA_PASTE_INTERVAL_MS": {"category": "Windows, display & input", "title": "Clipboard typing interval (ms)",
                "kind": "int", "default": "10",
                "note": "Default 10 ms between pasted characters. Range 5-100 ms; use a longer interval for games "
                        "that miss fast text input. Enforced at delivery as well as queueing. Restart the session after changing it."},
    "env.MADEIRA_PIN_GRAPHICS_DLLS": {"category": "Memory & JIT pool", "title": "Keep graphics DLLs loaded",
                "kind": "bool", "default": "0",
                "note": "Default off. On a D3D12 device/probe call, pins already loaded D3D12, DXGI and Wine Metal "
                        "DLLs until normal process shutdown, preventing repeated unload/reload copies. Keeps DLL "
                        "data live; does not recycle executable ranges or change GPU capabilities. Restart the "
                        "session after changing it.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # round 626 (agent H S2; Hollow Knight: Silksong DF0537)
    "env.MADEIRA_REPORT_HZ": {"category": "Windows, display & input", "title": "Tell Windows programs the real refresh rate",
                "kind": "bool", "default": "0",
                "note": "Default off: Windows programs are told a 60 Hz monitor, whatever the frame limit. 1: the monitor reports the "
                        "rate the session holds the display at (120 Hz on a ProMotion device with the limit on MAX, Unlimited or 40 "
                        "FPS; 60 with the 60 and 30 FPS limits), and the mode list offers every size at 60 Hz and at that rate. For "
                        "games that pace themselves by the monitor's rate (Unity games read it). Fixed when the game starts; a "
                        "\"[vmode] MADEIRA_REPORT_HZ=1\" line says it is on. Not tried on a device yet.",
                "sources": ["build/win32u-unix/sysparams_ios.c", "app/Madeira/ProMotionIntent.swift"]},
    "env.MADEIRA_GDI_SHARED_SECTION": {"category": "Windows, display & input",
                "title": "GDI table 32-bit programs can reach", "kind": "text", "default": "",
                "note": "Empty: the GDI handle table is a section every 32-bit program can map in its own memory "
                        "window when the session is armed for 32-bit code as it starts (a 32-bit game), and always "
                        "in BCD Dock and in the library's Desktop (build 580). 1 forces it: for a 64-bit launcher "
                        "or a game started in a Wine desktop that later starts a 32-bit program, whose gdi32 "
                        "otherwise faults on its first GDI handle (logged as [gdi-shared] 32-bit program in a "
                        "session whose GDI table is private). 0 keeps the private table, in the Dock and the "
                        "Desktop too. Read once, when the session's first program starts.",
                "sources": ["wine/dlls/win32u/gdiobj.c", "app/Madeira/ContentView.swift",
                            "build/ntdll-unix/virtual_ios.c"]},
    "env.LC_ALL": {"category": "Wine core (ntdll)", "title": "Wine's locale for this game",
                "kind": "text", "default": "",
                "note": "Empty: Wine takes the user locale from the phone's language, with that language's code pages. "
                        "en_US.UTF-8 gives the game an English system and user locale. Ratchet & Clank: Rift Apart "
                        "threw an unhandled C++ exception right after loading a non-English OEM code page "
                        "(builds 550 and 553, R6025) and runs with it. Read at session start (init_locale).",
                "sources": ["build/ntdll-unix/env_ios.c"]},
    "env.MADEIRA_NLS_EXTRA": {"category": "Wine core (ntdll)", "title": "Extra code page tables",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a code page table BCD does not load for every game (Wine's own: 932 Japanese, 936 Simplified "
                        "Chinese, 949 Korean, 950 Traditional Chinese, 874 Thai, 1250, 1251 and 1253 to 1258) is read from the app's "
                        "nls/extra folder when this game asks for it; without the line such a request fails, as it always did (GetCPInfo "
                        "and MultiByteToWideChar return an error for that code page). For a game that converts text in one of those "
                        "pages: Sword and Fairy 3 asked for 936, read the missing table and ended 0.8 s after the start (build 580). "
                        "Programs that ask for these pages and run without them (Steam's own client asks for 932 in every session of "
                        "BCD Dock) are not changed unless the game's file has the line. "
                        "Read at every request, so it ends with the session. Logged as [nls-extra]; [nls-missing] names a code "
                        "page whose table was not found. Auto-tune adds it after a crash in a game that asked for 932, 936, 949, 950 or 874.",
                "sources": ["build/ntdll-unix/env_ios.c"]},
    # Upstream Madeira #567 (nekodesusan-prog, 025c0ca2), BCD's form (app/Madeira/BCDJapanese.c): build 660.
    "env.MADEIRA_JAPANESE": {"category": "Wine core (ntdll)", "title": "Japanese locale",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: this game runs with a Japanese system and user locale (LC_ALL = ja_JP.UTF-8 unless the game's "
                        "file sets a Japanese LC_ALL itself, so the ANSI and OEM code page is 932, Shift-JIS) and the extra code page "
                        "tables (env.MADEIRA_NLS_EXTRA), and BCD's Japanese font (Noto Sans JP, SIL OFL 1.1, fetched by the build) is "
                        "linked into C:\\windows\\Fonts with MS Gothic, MS PGothic, MS UI Gothic, MS Mincho, MS PMincho, Meiryo, Meiryo UI, "
                        "Yu Gothic, Yu Gothic UI, Yu Mincho and their Japanese names mapped onto it (a real font of such a name wins). "
                        "For Japanese games and visual novels whose text comes out as boxes or garbled characters, or that do not start. "
                        "The next session without the line takes the font and the names back, so other games keep the prefix as it "
                        "was. For this game's session the Japanese LC_ALL replaces one its own file or its list row sets (a few rows set "
                        "env.LC_ALL = en_US.UTF-8 for a game that does not start otherwise). A build without the font (its fetch "
                        "failed) has no Japanese locale: the switch is hidden and the line changes nothing. The game page's "
                        "Compatibility switch writes the line. Logged as [japanese]. Read at session start.",
                "sources": ["app/Madeira/BCDJapanese.c", "app/Madeira/WineProcessBridge.m"]},
    "env.MADEIRA_APP_DLL_SHADOW": {"category": "Wine core (ntdll)", "title": "Ignore these DLLs in the game's folder",
                "kind": "text", "default": "",
                "note": "Default empty. DLL names separated by ';' (e.g. vcruntime140.dll): a plain x64 copy of one of "
                        "them outside C:\\windows (the game's own folder) is reported as not loadable, so the loader "
                        "binds the system's, as it already does for ucrtbase.dll. For a game that ships Microsoft's "
                        "x64 vcruntime140.dll but not msvcp140.dll: Wine's msvcp140 cannot call that x64 copy "
                        "(Crysis 3 Remastered: \"MSVCP140.dll failed to initialize\", c000001d). Logged as "
                        "[app-dll-shadow]. Read at every DLL load.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    # round 714 (agent A1 S10; feedback 9YXC9N: "the cursor appears in the menus with Trackpad but not with Mouse-look")
    "env.MADEIRA_RELATIVE_CURSOR": {"category": "Windows, display & input", "title": "Mouse-look: show the game's cursor in its menus",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: with Mouse-look as the finger mode, in a game started directly (not a Windows "
                        "desktop or Dock session), the game's own cursor is drawn where Windows has it while the game "
                        "shows it (its menus) and hidden while the game hides it (play). Dragging moves it as Mouse-look "
                        "moves the camera; a tap still does not click, so use the on-screen buttons or switch to Trackpad "
                        "to press a menu item. Restart BCD after changing it.",
                "sources": ["app/Madeira/HardwareInput.swift"]},
    # round 714 (agent D1 S1; Isaac and Don't Starve on Discord: "no cloud saves")
    "env.MADEIRA_STEAM_CLOUD_REMOTECACHE": {"category": "Steam & Dock", "title": "Steam Cloud: Valve's client's file list",
                "kind": "choice", "default": "",
                "choices": [("", "When a save is missing from it (default)"), ("1", "After every comparison"), ("0", "Never")],
                "note": "In a Dock session a game that keeps its saves through Steam Cloud (Isaac, Don't Starve, Slay "
                        "the Spire 2) sees only the files Valve's client lists in remotecache.vdf. Unset (from build "
                        "718; before it this was 0): after a comparison, while no game runs, BCD rewrites that list "
                        "from the device only when a save that is the same on the device and in the cloud is missing "
                        "from it, which is when the game would start a new profile. 1: after every comparison. 0: the "
                        "list stays as Valve's client wrote it. Logged as [steam-cloud] ... remotecache.",
                "sources": ["app/Madeira/SteamOwnedLibrary.swift"]},
    "env.MADEIRA_ALIAS_RELEASE": {"category": "Memory & JIT pool", "title": "Drop a released arena's code copies",
                "kind": "choice", "default": "",
                "choices": [("", "Released views (default)"), ("1", "Released views and decommits"), ("0", "Off")],
                "note": "Anonymous memory the game made executable (copied into the JIT pool) follows the game's "
                        "MEM_RELEASE and MEM_DECOMMIT. Unset (from build 669; before it this was 0): a released view "
                        "drops its copies' records, so a new allocation at the same address no longer has its stores "
                        "routed to the old copy. 1: also a decommit zeroes each copy in its own pool slot and maps "
                        "fresh pages over the rest. For a game that releases a memory arena and reserves it again at "
                        "the same base (Ratchet & Clank: Rift Apart froze loading a save on build 553: [alias-tomb] "
                        "then [store-noalias]). 0: neither (the behaviour before build 669). Logged as [alias-mode] "
                        "once and [alias-release] per dropped copy. Read once per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_JUMBO_HALF": {"category": "Memory & JIT pool", "title": "Give a too-large probe reservation half its size",
                "kind": "int", "default": "0", "choices": [("", "Off"), ("1", "Half its size"), ("2", "Half, then half again (down to 4 GB)")],
                "note": "1: a reserve-only request of 4 GB or more (a power of two) that finds no hole gets half its size at "
                        "a half-aligned free slot below the emulator's arena. For games that find each aligned arena with "
                        "a double-size probe and keep only half (Ratchet & Clank: Rift Apart's 8 GB probes for 4 GB "
                        "arenas). 2 (build 652): the same, and when even the half finds no slot a request of 16 GB or more "
                        "keeps halving, down to 4 GB, until one does (The Witcher 3's DirectX 12 build reserves 16, 64 and "
                        "32 GB; with oversize-reserve = 1 serving the 64 GB one, the 32 GB one then gets 8 GB); a 64 GB "
                        "request that oversize-reserve serves is left to it. A game that really uses the whole reservation "
                        "would fault, so set it per game. Logged as [jumbo-half]. Read at every such request.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_FEX_BAND_KEEP_MB": {"category": "Memory & JIT pool", "title": "Keep the lowest MB of the emulator's address range for the emulator",
                "kind": "int", "default": "0",
                "note": "Default 0 (off). N MB: reservations of 32 MB to 1 GB that BCD places above the game's own range "
                        "because that range is tight may not take the lowest N MB of the emulator's 16 GB range, so "
                        "the emulator keeps room for its own memory; what no longer fits goes to the range below it, "
                        "as every such reservation already does once the 16 GB are full. For a game that reserves "
                        "many 511 MB ranges and ends with \"FEXAlloc could not allocate\" (No Rest for the Wicked "
                        "reserved 12 GB of it in 24 steps; the emulator held 4 GB). 6144 gives the emulator "
                        "6 GB. Only applies when the emulator's range is the 16 GB one at 0x7c00000000. Logged as "
                        "[fex-keep]. Read once per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_PRELOAD_DLLS": {"category": "Memory & JIT pool", "title": "Load these DLLs with the D3D12 device",
                "kind": "text", "default": "",
                "note": "Default empty. DLL names separated by ';' (e.g. xinput1_4.dll): each program loads and pins "
                        "them at its first D3D12 device or probe call, while the JIT pool still has room for their "
                        "copies. RDR2 loads xinput1_4.dll only at its first controller read, and on build 476 the "
                        "pool was full by then: no controller and no on-screen controls. Restart the session after "
                        "changing it.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    "env.MADEIRA_POOL_RECYCLE_IMAGES": {"category": "Memory & JIT pool", "title": "Images in retired code-buffer space",
                "kind": "bool", "default": "0",
                "note": "Default off. If other image allocations fail, retired region-C code buffers up to 64 MB "
                        "may enter the image freelist after a 3-second grace, executable-page and thread-PC checks. "
                        "Requires pool-low; 64-bit processes only. Live buffers and the pool-low-margin stay unchanged."},
    "env.MADEIRA_POOL_CODE_EXIT_RECLAIM": {"category": "Memory & JIT pool", "title": "Return an exited program's code buffers",
                "kind": "bool", "default": "1",
                "note": "On by default. When a program of the session exits (a launcher restarting itself, "
                        "RockstarService.exe, a setup step), the emulator's code buffers it held go back to the JIT "
                        "pool: reusable 3 seconds later, once no thread runs in them. Before, they stayed in use "
                        "until Madeira closed, and a game started after many such exits got 16 MB code buffers and "
                        "ran slowly. 0 keeps them in use, as before."},
    # madeira-bcd (round 624, Steam 113): two Dock experiments (tools/patch-dock-steam-readback.py; the Dock host reads them).
    "env.MADEIRA_DOCK_PUMP_MS": {"category": "Steam & Dock", "title": "Dock: a shorter wait loop while the game starts",
                "kind": "text", "default": "", "sources": ["tools/patch-dock-steam-readback.py"],
                "note": "Empty (default): the Dock's loop that serves Valve's client sleeps 50 ms per turn, as always. 1 to 50: it sleeps "
                        "that many milliseconds per turn for the first 20 s after it asked Valve's client to start the game. An "
                        "experiment for the Rockstar Launcher's \"Steam failed to initialize\" (error 113), which comes mostly on "
                        "phones with fewer cores; the log's launch-loop-gap-ms shows how long the loop really waited. Set it in the "
                        "game's own file; read when the Dock starts the game."},
    "env.MADEIRA_DOCK_REASSERT": {"category": "Steam & Dock", "title": "Dock: write the published Steam values again",
                "kind": "bool", "default": "0", "sources": ["tools/patch-dock-steam-readback.py"],
                "note": "Default off. 1: while the game starts, the Dock reads back the three values it published for the game to "
                        "find Valve's client (the client's process id, the account and the SteamPID) and writes any value it finds "
                        "changed again; launch-discovery-reasserted counts the writes. An experiment for the Rockstar Launcher's "
                        "error 113. Set it in the game's own file; read when the Dock starts the game."},
    "env.MADEIRA_DOCK_GAME_SCM": {"category": "Steam & Dock", "title": "Wine's service manager in a Steam game's session",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the Dock starts Wine's service manager (services.exe) in the game's session before "
                        "Steam launches the game, and leaves it running until the session ends. For a game whose launcher "
                        "drives a Windows service of its own: Rockstar's Launcher runs RockstarService.exe, which without "
                        "a manager logs \"Unable to open SC manager! (1722)\" and exits 1 (GTA San Andreas - The "
                        "Definitive Edition, Grand Theft Auto IV: The Complete Edition; the GTA V and Red Dead "
                        "Redemption 2 lists carry the line). The Dock report says game-scm=2 (started), 1 (already "
                        "there), 0 (off) or -1 (failed), or game-scm-timeout=1. Set it in the game's own file; read when "
                        "the session starts.",
                "sources": ["tools/patch-dock-game-scm.py"]},
    "env.MADEIRA_X64_IMAGE_NOCOPY": {"category": "Memory & JIT pool", "title": "Pure-x64 images without a JIT-pool copy",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: an x64-only image (not ARM64EC hybrid, not a Wine builtin) in a 64-bit "
                        "process is not copied into the JIT pool; the emulator runs its code from the loaded "
                        "image, as 32-bit programs already do, and its executable protections are applied without "
                        "EXEC. Frees the pool for hybrid DLL copies and code buffers. Hybrid images keep their "
                        "copy. Set it in the game's own file; restart the session after changing it."},
    "env.MADEIRA_X64_IMAGE_NOCOPY_AUTO": {"category": "Memory & JIT pool", "title": "Run a program larger than the JIT pool from its file",
                "kind": "bool", "default": "1",
                "note": "On (default, build 625): a pure-x64 image larger than the whole JIT pool, whose copy could never fit "
                        "(Metal Gear Solid 4's 578 MB program against a 560 MB pool; Slay the Spire 2's 853 MB), runs from the "
                        "loaded image as env.MADEIRA_X64_IMAGE_NOCOPY = 1 would run it, instead of failing to start. Every image "
                        "an empty pool could hold keeps its copy. 0: such a program fails to start, as before.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_WOW_CPU_POOL_ONLY": {"category": "Memory & JIT pool", "title": "32-bit emulator module runs from its JIT-pool copy only",
                "kind": "bool", "default": "1",
                "note": "On by default. Where the kernel lets BCD make an image executable in place (iOS 18; iOS 26 "
                        "without TXM), the 32-bit emulator module (xtajit.dll) kept an executable PE view next to its "
                        "JIT-pool copy: its start-up code and C++ constructors ran in the view while the emulator "
                        "was called in the copy, whose globals were still zero (every 32-bit program stopped before "
                        "its first instruction, builds 573 and 574). 1: EXEC is taken back from that view when its "
                        "pool copy exists, so both use the copy, as on iOS 27. 0 restores the previous behaviour. "
                        "Logged as [wow-cpu-pool] and [exec-split]. Read once per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_FIXED_BASE_GUARD": {"category": "Memory & JIT pool", "title": "Keep 0x140000000 for a fixed-base game",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a resource-only image view (a version or resource query, e.g. the Rockstar "
                        "Games Launcher reading Social-Club-Setup.exe) never takes the reserved executable window at "
                        "0x140000000; it is mapped elsewhere. The window then stays free for a game exe without "
                        "relocations that can only run there (Red Dead Redemption 2). It moves other programs' "
                        "images (licensed GTA V Enhanced), so set it only in such a game's own file; read at "
                        "session start."},
    "env.MADEIRA_RDR2_VA_HOLD": {"category": "Memory & JIT pool", "title": "Keep 8960 MB free for Red Dead Redemption 2",
                "kind": "bool", "default": "0",
                "note": "Default off; only with env.MADEIRA_SC_PA_POOLS = 2. 1: Social Club's layout 2 keeps libcef.dll's "
                        "PartitionAlloc pools at 256 MB and its metadata at 1 GB, chrome_elf.dll's metadata at 6.25 GB, "
                        "gives the rest of the app's 4 GB hold to Wine's furniture (3.75 GB more room for threads and "
                        "allocations), keeps Oilpan's cage at 1 GB so the FEX arena grows to 15 GB, and holds "
                        "[0x75d0000000, 0x7800000000) from boot for one 8960 MB reserve, the one "
                        "Red Dead Redemption 2 makes as it starts. Set it only in that game's own file; GTA V keeps "
                        "layout 2 as it is. Read at session start."},
    "env.MADEIRA_SC_ALIGN1G": {"category": "Memory & JIT pool", "title": "Social Club: a 1 GB slot on a 4 GB boundary",
                "kind": "bool", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off; only with env.MADEIRA_SC_PA_POOLS = 2 (not with env.MADEIRA_RDR2_VA_HOLD or the EA app). Rockstar's "
                        "Social Club browser asks for 1 GB on a 4 GB boundary; when no aligned stretch is free it asks for 5 GB "
                        "instead and dies if none is (helper memory's regions or GTA IV's 32-bit window took the room: the Launcher "
                        "says its CEF browser crashed). 1: libcef.dll's metadata keeps 4 GB of its 8 GB and the other 4 GB are held, "
                        "the first of them for that 1 GB, given only when the usual search found no aligned stretch. Read at session start.",
                },
    "env.MADEIRA_SC_REAP_DEAD": {"category": "Memory & JIT pool", "title": "Social Club: free a crashed browser's memory",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "On unless set to 0 (build 631). Rockstar's Social Club browser reserves about 1.5 GB of address space for every "
                        "page worker; when it runs out and closes (Chromium's out-of-memory exit), those reservations used to stay taken "
                        "and every restart of the browser failed (the Launcher says its CEF browser crashed and could not restart). "
                        "1: the closed browser's own reservations are given back before the next one starts (3 s after the crash). "
                        "A browser that closes normally is left as before. 0: keep them, as before build 631. Read at session start.",
                },
    "env.MADEIRA_LC_HELPER_MEMORY": {"category": "Memory & JIT pool", "title": "Helper memory inside LiveContainer",
                "kind": "bool", "default": "0",
                "note": "Off unless set (build 654). Inside LiveContainer 3.8.13 or newer, with its Helper Process Support on for BCD, "
                        "BCD's helper extension can give games memory there too (Helper memory, mempool-mb). 1: use it inside "
                        "LiveContainer. Off: helper memory is skipped there, as every LiveContainer install had it before. Outside "
                        "LiveContainer this does nothing. Read from bcd.cfg or the game's settings when the session starts.",
                },
    "env.MADEIRA_POOL_LAZY_WINDOWS": {"category": "Memory & JIT pool", "title": "Helper memory: do not keep its regions mapped",
                "kind": "bool", "default": "0",
                "note": "Off unless set (build 630). Helper memory maps every region of its pool into BCD's address space for the whole "
                        "session (6 GB at 6144 MB), used or not; a game that needs the room (the Rockstar launcher's Social Club) can run "
                        "out of it. 1: a region is mapped only while part of it is being zeroed, at most 64 MB at a time. Taking and "
                        "giving back memory work as before. Read from bcd.cfg or the game's settings when the session starts.",
                "sources": ["build/ntdll-unix/virtual_ios.c", "app/Madeira/WineProcessBridge.m"]},
    "env.MADEIRA_POOL_MORE": {"category": "Memory & JIT pool", "title": "Helper memory: take more (Persona 3 Reload's changes)",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c", "app/Madeira/WineProcessBridge.m", "app/Madeira/MemoryPool.m"],
                "note": "On unless set (from build 630; the key came in build 625, off by default, from rtmtree's Persona 3 Reload fork). "
                        "With helper memory (mempool-mb) on: its guard "
                        "counts the file cache iOS can drop as available and stops only at the system's critical memory pressure "
                        "(BCD's own limit warning no longer closes it), a range may span its 512 MB regions, it is asked before the "
                        "swap file's disk cap, a decommit inside it is zeroed in place, freed ranges merge, mempool-mb works without "
                        "swap-mb (a 64 MB swap file is armed), and MADEIRA_POOL_MARGIN_MB from bcd.cfg is read. 0: helper memory "
                        "as in build 624. Read at session start."},
    "env.MADEIRA_POOL_MARGIN_MB": {"category": "Memory & JIT pool", "title": "Helper memory: keep this much free (MB)",
                "kind": "int", "default": "1024", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Helper memory (mempool-mb) takes no more of the device's RAM once less than this is available. "
                        "With env.MADEIRA_POOL_MORE on (the default from build 630): free pages plus file cache iOS can drop, what "
                        "iOS itself counts before closing apps, and this line is read at session start from bcd.cfg or the game's "
                        "config. With env.MADEIRA_POOL_MORE = 0: free "
                        "pages only, and the line is read when the app starts helper memory, before bcd.cfg's lines are exported, "
                        "so only a value already in BCD's environment counts. 0 turns the margin off."},
    "env.MADEIRA_POOL_MIN_KB": {"category": "Memory & JIT pool", "title": "Helper memory: smallest reservation (KB)",
                "kind": "int", "default": "", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Off unless set (0 is off too). With Whole reservations coverage, a reservation under the swap "
                        "file's floor (4 MB) but at least this size is taken whole from helper memory, never from the file; "
                        "when helper memory cannot take it, it stays in BCD's own memory. 64 KB to 4 GB. Not yet tested on a "
                        "device. Read at session start."},
    "env.MADEIRA_POOL_FEX": {"category": "Memory & JIT pool", "title": "Helper memory: FEX's own heap",
                "kind": "int", "default": "", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Off unless set. With helper memory (mempool-mb) and Whole reservations coverage, the reservations of "
                        "FEX's own heap (its arena from 0x7c00000000) come from helper memory: 1 only from there (the heap "
                        "is hot: what helper memory cannot take stays in BCD's own memory), 2 the swap file takes what "
                        "helper memory cannot once it is full. Read at session start."},
    "env.MADEIRA_SWAP_RESERVE_MAX_MB": {"category": "Memory & JIT pool", "title": "Swap tier: largest reservation backed (MB)",
                "kind": "int", "default": "", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "The largest new reservation the swap tier backs whole: 256 MB in wide (at most 4 GB), 8 GB in "
                        "broad (at most 16 GB). 9216 with broad coverage (swap-mode = 2) also backs Red Dead "
                        "Redemption 2's 8960 MB heap with the file. Read at session start."},
    "env.MADEIRA_THREAD_STACK_SPILL": {"category": "Memory & JIT pool", "title": "New threads may use the kernel's pick when memory space is full",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a new thread's 1 MB kernel stack (and its emulator stack) is looked for from "
                        "the start of Wine's furniture band instead of from 4 GB (each new thread no longer tries "
                        "about 300 refused addresses first), and when that band is full the kernel places it "
                        "anywhere still free instead of the thread failing. Red Dead Redemption 2 froze four minutes "
                        "into the story because every new thread failed this way while 1.8 GB was free elsewhere. "
                        "Read at session start."},
    "env.MADEIRA_SMALL_STACK_EXES": {"category": "Memory & JIT pool", "title": "Programs whose threads keep a 2 MB stack",
                "kind": "text", "default": "",
                "note": "Empty by default: every thread stack is at least 8 MB (Chromium needs that). Exe names, "
                        "separated by commas (e.g. RDR2.exe): threads of these programs get the stack they ask for, "
                        "at least 2 MB, so their stacks take less of the shared memory space. Never list Chromium "
                        "programs (SocialClubHelper.exe, Launcher.exe, steamwebhelper.exe). Read when a thread starts."},
    "quiet-log": {"category": "Direct3D 12", "title": "Cheaper Direct3D 12 logging (no census frames)",
                "kind": "bool", "default": "0",
                "note": "1: the Direct3D 12 runtime's log lines skip OutputDebugString (an exception and a server "
                        "request each, ~0.5 ms a line on the device) and reach the log through Wine's own debug "
                        "output and stderr only; the census frames between presents 1500 and 3000 and the list "
                        "12000-12400 draw dumps are off (each froze the game for 1-2 s); the per-shader "
                        "\"converted at runtime\" line is kept for the first 64 shaders and then every 1000th. "
                        "A manual frame capture still works. Default off: the logging as before."},
    "replay-split": {"category": "Direct3D 12", "title": "Log where Direct3D 12 submission time goes",
                "kind": "bool", "default": "0",
                "note": "Default off, logging only. 1: every 5 seconds a [perf] replay split line divides the time "
                        "ExecuteCommandLists takes per frame into waiting for the queue, preparation, opening a "
                        "command buffer, each kind of command (draws, dispatches, copies, clears, barriers, render "
                        "targets, queries, state) and the end of each list. For finding why a game's frame is slow "
                        "when the GPU is not busy."},
    "env.MADEIRA_MFC": {"category": "Wine libraries", "title": "Microsoft MFC (mfc140.dll, mfc140u.dll)",
                "kind": "bool", "default": "1",
                "note": "On by default. MFC comes from the same Microsoft VC++ package as the C++ runtime and is "
                        "linked into the game's system32; games that import it (Horizon Zero Dawn) stop at once "
                        "without it. Wine has no MFC of its own. 0 leaves it out. Read at session start."},
    "env.MADEIRA_MFC_DOCK": {"category": "Wine libraries", "title": "Microsoft MFC in a BCD Dock game",
                "kind": "bool", "default": "0",
                "note": "Default off. A game BCD Dock starts (an x64 program in an aarch64 session) looks for MFC in "
                        "C:\\windows\\sysx64, where none is: Horizon Zero Dawn and Age of Empires II HD stop at once with "
                        "c0000135 (\"import_dll Library mfc140.dll ... not found\"). 1: mfc140.dll and mfc140u.dll "
                        "from the downloaded VC++ runtime are linked there, and nothing else of it. Does nothing in a "
                        "direct start (ARM64EC), which has MFC already; MADEIRA_MFC=0 keeps it out here too. Logged "
                        "as MADEIRA_MFC_DOCK. Read at session start, from the game's own lines."},
    "env.MADEIRA_DOCK_SCRIPT_REGISTRY": {"category": "Steam & Dock", "title": "Apply the install script's registry values",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: before a BCD Dock start, the \"Registry\" values of the game's Steam install "
                        "script (installscript.vdf; the install folder above all, %INSTALLDIR% filled in) are written "
                        "into BCD's Windows registry where the key or value is missing, as Steam on Windows does. "
                        "Fallout: New Vegas' launcher says \"does not appear to be installed\" without its \"Installed "
                        "Path\". Values already there are never changed; logged as [dock-script-registry], one line "
                        "each. Read at a Dock start, from the game's own lines."},
    # madeira-bcd (build 646, The Last of Us Part I): the converter's target (madeira_d3d12.c mad_resolve_target).
    "dxil-gs-object-library": {"category": "Direct3D 12", "title": "Link DXIL geometry through its object library", "kind": "bool", "default": "0",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"],
                "note": "Default off. Passes the geometry pipeline vertex library and stage-in to the mesh pipeline for object-function linking. Set it in the game file."},
    "dxil-target-latest": {"category": "Direct3D 12", "title": "Convert shaders for this device's newest GPU family and iOS 26",
                "kind": "bool", "default": "0", "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"],
                "note": "Default off: Direct3D 12 shaders are converted for the Apple9 family and iOS 18, as always. 1: for Apple10 when the "
                        "device has it (A19 and later) and iOS 26. Apple's converter refuses some operations only because of the "
                        "target (\"unsupported instruction\", code 7 in the log); a game that stops on such a shader may convert it "
                        "with this. An experiment: every shader of the game is converted again for the new target. Set it in the "
                        "game's own file; from the next start."},
    "fullscreen-window": {"category": "Direct3D 12", "title": "Full screen moves the game's window over the whole screen",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: when a Direct3D 12 game switches to full screen, its window is moved to the "
                        "screen's top-left corner and over the whole screen first, as Windows does; the game then "
                        "sizes it to the chosen mode. Without it a game that only resizes its window (Red Dead "
                        "Redemption 2) keeps it where it was, beside the Wine desktop. Read once per session."},
    "t2t-reinterp": {"category": "Direct3D 12", "title": "Copies between plain and block-compressed textures",
                "kind": "bool", "default": "1",
                "note": "Default on (build 666). A copy from an uncompressed texture into a block-compressed one (or back) whose texel is "
                        "the size of one block, as Direct3D 12 allows (R32G32B32A32_UINT with BC2/3/5/6H/7, R32G32_UINT with BC1/4), goes "
                        "through a staging buffer, one texel per block: a game that compresses textures on the GPU (skate.) drew them "
                        "black. Only on a GPU that samples BC. 0: the plain blit, as before. Read once per game start."},
    "tex-defer": {"category": "Direct3D 12", "title": "A released texture waits for the GPU",
                "kind": "bool", "default": "1",
                "note": "Default on (build 666). A texture the game releases, with its views, is kept until two more Metal command buffers "
                        "have completed, as a released heap already was: Metal's own clean-up of a finished command buffer still touches "
                        "it (skate., Mina the Hollower and Ghost of Tsushima ended with \"FREED by our NSObject_release\"). 0: released at "
                        "once, as before. Read once per game start."},
    "encode-batch": {"category": "Direct3D 12", "title": "One Metal call per encoder, not per draw",
                "kind": "bool", "default": "1",
                "note": "Default on. The commands a replay hands to one Metal encoder (every draw's state and draw, the "
                        "encoder's fence wait and update) are queued and handed over in one call when the encoder ends, "
                        "instead of one call into the Metal bridge per draw: the same commands in the same order, with "
                        "~1,500 fewer crossings a frame in Horizon Zero Dawn. 0: one call per draw, as before (for "
                        "telling a regression apart on the device). Read once per game start."},
    "draw-dedup": {"category": "Direct3D 12", "title": "Leave out render state the encoder already has",
                "kind": "bool", "default": "1",
                "note": "Default on. A draw no longer sends Metal the pipeline, viewport, scissor, depth-stencil state, "
                        "blend colour, rasterizer state or buffer bindings the render encoder already holds from the "
                        "draw before it; a buffer bound again with only a new offset is sent as an offset. Every draw "
                        "still runs with exactly the state it set (about half of a Horizon Zero Dawn draw's Metal "
                        "calls were such repeats). 0: every draw sends all of it, as before. Read once per game start."},
    "sm5-flat-views": {"category": "Direct3D 12", "title": "2D texture views for older Direct3D 12 shaders",
                "kind": "int", "default": "2",
                "choices": [("", "Automatic: on for GPUs older than Apple10"), ("1", "On"), ("0", "Off")],
                "note": "Direct3D 12 games only. A game shader written for Shader Model 5 (DXBC) that reads a texture as a plain 2D "
                        "texture is given a 2D view of it, not the array view every texture gets for the newer shaders. On GPUs "
                        "older than Apple10 (A17 Pro, A18, M3, M4 and older) sampling through the array view read one corner of the "
                        "texture, so the picture came out as one colour (Spider-Man Remastered, Miles Morales). Default 2: on only for "
                        "those GPUs; Apple10 GPUs keep today's views. 1: on everywhere. 0: off. Read once per game start."},
    "addr-scan": {"category": "Direct3D 12", "title": "Quicker GPU-address lookups",
                "kind": "bool", "default": "1",
                "note": "Default on. Finding the buffer behind a GPU address (every vertex buffer, index buffer and root "
                        "descriptor a game records) walks back only over entries that can still reach the address, "
                        "instead of over every buffer within the largest buffer's size of it (124 MB in Horizon Zero "
                        "Dawn). The same buffer is found. 0: the old walk. Read once per game start."},
    # madeira-bcd: tools/patch-winemetal-rp-lean.py (winemetal reads it).
    "rp-lean": {"category": "Direct3D 12", "title": "Render passes fill only the targets they use",
                "kind": "bool", "default": "1", "sources": ["tools/patch-winemetal-rp-lean.py"],
                "note": "Default on. A Metal render pass is described with only the colour targets it uses; the bridge "
                        "filled all eight slots for every pass (~240 Objective-C calls and 8 allocations a pass, a few "
                        "hundred passes a frame). Metal ignores a slot without a texture, so the pass is the same. "
                        "Also used by Direct3D 9/10/11 games through DXMT. 0: all eight slots, as before. Read once "
                        "per game start."},
    "indirect-fast": {"category": "Direct3D 12", "title": "Encode ExecuteIndirect records without per-record setup",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: after the first record of an ExecuteIndirect, the other records (which share "
                        "all state but their offset) are encoded 64 at a time with only their offset and the "
                        "indirect draw or dispatch, instead of the whole per-draw setup each. For games that issue "
                        "thousands of indirect records a frame (Red Dead Redemption 2), where that setup costs more "
                        "CPU time than the GPU spends. DXIL and DXBC pipelines (DXBC from build 470); pipelines "
                        "with tessellation or geometry stages, diagnostics and captures keep the per-record path. "
                        "Read once per session."},
    "dxbc-register-spaces": {"category": "Direct3D 12", "title": "Shader model 5.1 resources in register spaces other than 0",
                "kind": "bool", "default": "0",
                "note": "Default off: a DXBC shader (shader model 5.1) that declares a resource in a register space "
                        "other than 0 is refused, and its pipeline is not created. 1: such shaders are converted, and "
                        "each resource is bound from the root-signature entry with the same space and register. "
                        "Horizon Zero Dawn needs it (its constant buffers sit in spaces 6 and 8). Shaders converted "
                        "with it on are cached apart from the others. Read once per session.",
                "sources": ["madeira-d3d12/src/unix/madeira_ir_unix.mm", "madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # round 707 (G1 S23): the size/move loop's reader (winios_input_wake_enter) comes first in driver_ios.c now, with code, not the
    # comment, next to its getenv: the note is written here so the scan's nearest line never stands in for it.
    "env.MADEIRA_GAME_INPUT_WAKE": {"category": "Windows, display & input", "title": "Taps and keys for a launcher or message box over a game",
                "kind": "bool", "default": "1",
                "note": "Default on. A thread that shows a launcher or message box smaller than the screen over a game, and a game "
                        "window's size/move loop (a click on its frame, round 707), wake their message waits every 16 ms to take "
                        "taps and keys; without it the box took no tap or key and the frame click froze the game. 0 = off. "
                        "Logs [game-input] once per thread (8 at most)."},
    "env.MADEIRA_GAME_DIALOG_CURSOR": {"category": "Windows, display & input", "title": "Cursor over a game's launcher or message box",
                "kind": "bool", "default": "1",
                "note": "Default on. A game session draws no cursor: the finger is the pointer. While the game shows a "
                        "launcher or message box, the arrow is drawn where the finger last touched (where the click "
                        "lands) and goes away with the box. Tap the button itself to press it. 0: no cursor, as "
                        "before. Desktop (Dock) sessions keep their own cursor."},
    # madeira-bcd: Horizon Zero Dawn on build 471 got no input at all.
    "env.MADEIRA_INPUT_FOREGROUND": {"category": "Windows, display & input",
                "title": "Bring the game to the front when no window is",
                "kind": "bool", "default": "0",
                "note": "Default off. iOS has no window manager: a game that shows its window without activating "
                        "it and reads no XInput stays in the background, and Windows sends raw keyboard and mouse "
                        "input only to the program in front (Horizon Zero Dawn ignored every key and tap). 1: while "
                        "no window at all is in front, the game's main window is brought to the front when it polls "
                        "its messages or a key or tap arrives. Never while another window is in front."},
    "env.MADEIRA_GAMEINPUT_XINPUT": {"category": "Controllers", "title": "GameInput v0 gamepads",
                "kind": "bool", "default": "",
                "note": "Add gameinput to env.MADEIRA_OPTIN_DLLS to use XInput gamepads. "
                        "Set this to 0 to turn the bridge off for this game."},
    "env.MADEIRA_WGI_HOST_PADS": {"category": "Controllers", "title": "Controllers in Windows.Gaming.Input",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: each connected XInput controller (a paired pad or the touch controller) "
                        "is also a Windows.Gaming.Input gamepad, an Xbox pad to the game, with rumble. For games "
                        "that read their controller only that way (Horizon Zero Dawn); a game that also reads "
                        "XInput could list it twice. Read when the game first asks for a gamepad.",
                "sources": ["tools/patch-wine-wgi-host-pads.py"]},
    # madeira-bcd: Red Dead Redemption 2 on build 470, 1.5 GB of argument-ring chunks.
    "ind-probe": {"category": "Direct3D 12", "title": "ExecuteIndirect probe (diagnostic)",
                "kind": "bool", "default": "1",
                "note": "Default on. Every 3 s per pipeline, the first argument record of an ExecuteIndirect is read "
                        "back by a small compute pass and logged as a [probe] line, 1500 lines at most. Each probe "
                        "ends the open render pass. 0: no probes (Red Dead Redemption 2's list, build 476)."},
    # madeira-bcd: Horizon Zero Dawn's refused shaders (build 475, 2026-10-09 16:20).
    "msc-unbounded-retry": {"category": "Direct3D 12", "title": "Retry refused shaders with sized unbounded ranges",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a DXIL shader the converter refuses with code 4 (a resource not in the root "
                        "signature) is converted once more with the root signature's unbounded descriptor ranges "
                        "given a size (2048 samplers, 1000000 others). Horizon Zero Dawn's ranges start at register 4 "
                        "and ~4,900 of its shaders were refused. Once that works for a root signature, its later "
                        "shaders take the sized ranges first."},
    "pso-placeholder": {"category": "Direct3D 12", "title": "Placeholder for pipelines whose shaders did not convert",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a graphics pipeline whose vertex or pixel shader did not convert is returned "
                        "to the game as a placeholder whose draws are skipped, instead of a failure. Horizon Zero "
                        "Dawn stopped with an \"Error\" box when its settings menu got such a failure."},
    # madeira-bcd: Horizon Zero Dawn's 23,045 libraries (build 480, 2026-10-09 20:28).
    "pso-lazy-libs": {"category": "Direct3D 12", "title": "Shader libraries only for pipelines in use",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a pipeline built at its first draw (or dispatch) lets its converted Metal "
                        "libraries go once the game has created it, and reads them back from the shader cache at "
                        "that first draw. Horizon Zero Dawn creates ~52,000 pipelines in its menu and draws a few "
                        "thousand; their libraries held hundreds of MB until iOS closed the game. Needs the shader "
                        "cache (on by default); with pso-warm, a library stays until its warm-up compile is done."},
    # madeira-bcd: Horizon Zero Dawn's corrupted first gameplay frames (build 480, 2026-10-09 20:37).
    "clear-rects": {"category": "Direct3D 12", "title": "Clear only the rectangles a game asks for",
                "kind": "bool", "default": "0",
                "note": "Default off: a render-target or depth-stencil clear with rectangles clears the whole view, as "
                        "before. 1: only the rectangles are cleared, in a small pass of their own (as DXMT's D3D11 "
                        "ClearView does); a rectangle that covers the view still clears it the fast way. Horizon Zero "
                        "Dawn passes rectangles from its first gameplay frames."},
    # madeira-bcd: render-pass memory traffic (Horizon Zero Dawn ~1.9 GB a frame through attachments, build 493).
    "clear-defer": {"category": "Direct3D 12", "title": "Clears wait for the pass that draws to their target",
                "kind": "bool", "default": "1",
                "note": "On by default. A whole render-target or depth-stencil clear becomes the clear the next "
                        "render pass that draws to that target starts with: a clear no longer ends the pass in "
                        "progress unless it is one of that pass's own targets, and needs no pass of its own (which "
                        "wrote the whole target to memory and read it back later). A barrier or copy that names the "
                        "cleared texture, or a pass or clear that uses it through another view, applies the clear "
                        "first, so nothing sees it uncleared. 0: every clear ends "
                        "the open pass and goes before the next pass on its own, as before. Read once per game start."},
    # build 632 (upstream Madeira ml1300, 56260b9, ajan66): madeira_d3d12.c mad_list8_on
    "d3d12-list8": {"category": "Direct3D 12", "title": "Experiment: answer ID3D12GraphicsCommandList8",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the Direct3D 12 command lists answer ID3D12GraphicsCommandList8 (List7 plus OMSetFrontAndBackStencilRef; "
                        "that method is allowed only with OPTIONS14, which BCD reports off, and uses the front reference). Final Fantasy Tactics - "
                        "The Ivalice Chronicles creates its lists as List8 and shows a \"Success.\" box when it is refused. Off, it is refused "
                        "as before, so games that ask for it and play on are not told anything new. Read once per game start. Not tried on a device yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # build 632 (upstream Madeira ml1302, b1386ac, ajan66): madeira_d3d12.c mad_hold_view_lists_on
    "d3d12-hold-view-lists": {"category": "Direct3D 12", "title": "Experiment: hold the view lists' lock until each draw is encoded",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: while a game has 256 views or fewer (loading screens, or no residency set), every draw and dispatch "
                        "keeps the lock on the device's view lists until it has been encoded, so a loader thread that frees a texture "
                        "in between can no longer leave the GPU driver with a dead object (Final Fantasy Tactics - The Ivalice "
                        "Chronicles crashed in the driver behind its loading screen). Costs a Metal call per draw instead of one per "
                        "batch while a view-list draw is in flight, and a thread that creates or frees a view waits for it. Opt-in: "
                        "it changes locking on the draw path. Read once per game start. Not tried on a device in BCD yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # build 632 (upstream Madeira ml1310, 50cc1c3, ajan66): madeira_d3d12.c mad_bc_decode_on, madeira-d3d12/src/pe/mad_bcn.cpp
    "d3d12-bc-decode": {"category": "Direct3D 12", "title": "Experiment: decode BC textures on the CPU on GPUs without BC sampling",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: on a GPU that cannot sample BC textures (the A15 and A16 chips; BCD stores every BC texture uncompressed "
                        "there), a Direct3D 12 upload into a BC1/2/3/4/5/7 texture is decoded on the CPU with DXMT's block decoders and copied as "
                        "texels, where the raw blocks used to be read as texels (noisy, repeated art: Final Fantasy Tactics - The Ivalice "
                        "Chronicles' enhanced mode). BC6H is still copied raw. Costs CPU time on the thread that submits the work while a game streams "
                        "textures. A GPU that samples BC is never touched, whatever this says. Read once per game start; a \"ml1310\" line says "
                        "whether it is on. Not tried on a device in BCD yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c", "madeira-d3d12/src/pe/mad_bcn.cpp"]},
    # build 632 (upstream Madeira ml1311, 85d475f, ajan66): madeira_d3d12.c exec_draw
    "attachless-split": {"category": "Direct3D 12", "title": "Experiment: one encoder per draw in a pass without render targets",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: every draw of a render pass that has no colour target and no depth target gets its own Metal encoder "
                        "(the encoder fence chain orders the next one after it). On Apple GPUs the fragment work of consecutive draws in one pass "
                        "overlaps unless the shader uses raster order groups, so draws that read back and rewrite one UAV with no barrier "
                        "(Final Fantasy Tactics - The Ivalice Chronicles' enhanced-mode UI layers) lose blocks. Opt-in: passes with many UAV-atomic "
                        "draws that need no order would be serialised. Not tried together with rp-carry. Read once per game start; the "
                        "summary line counts the splits. Not tried on a device in BCD yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # madeira-bcd indirect-expand (2026-11-21, Teardown): madeira_d3d12.c mad_indirect_expand
    "indirect-expand": {"category": "Direct3D 12", "title": "ExecuteIndirect with several arguments per record: draw from the CPU's records",
                "kind": "bool", "default": "0",
                "note": "Default off; turn it on for one game (Teardown). A game that issues indirect draws whose records also change a "
                        "root view, a constant, a vertex buffer or an index buffer loses every one of those draws: BCD's Direct3D 12 runtime "
                        "replays only single-argument signatures. 1: when the records are in an upload heap, BCD reads them as the call is "
                        "recorded and issues each record as the plain calls the game would have made, with its draw. The records are a "
                        "snapshot taken then: a game that changes them after recording (a list reused every frame) draws stale or missing "
                        "geometry, which is why it is off by default. At most 8192 records a call. [madeira-d3d12] ExecuteIndirect lines in the log.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # build 632 (upstream Madeira #516, ajan66): madeira_d3d12.c mad_pso_async_on
    "pso-async": {"category": "Direct3D 12", "title": "Experiment: build new pipelines on background threads",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a render pipeline the game has just created is compiled by Metal on two background threads "
                        "instead of the thread that submits the frame, and its draws are skipped until it is ready: an object or an "
                        "effect can show up a few frames late, but the frame no longer waits 35-50 ms per new pipeline (a new district "
                        "or a cutscene brings in dozens at once). Needs pso-lazy (on by default); compute and tessellation pipelines "
                        "and a full queue (2048) are still built where they are used. Opt-in: a draw that is skipped while its "
                        "pipeline is built can leave a frame without that object. Read once per game start; "
                        "\"[madeira-d3d12] pso-async:\" lines count the builds and the skipped draws. Not tried on a device yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # build 632 (upstream Madeira #516 with dxmt d8894f4, a828d75, 19ea691; ajan66): madeira_d3d12.c mad_pso_archive_init, winemetal_unix.c
    "pso-archive": {"category": "Direct3D 12", "title": "Experiment: keep compiled pipelines in archives of BCD's own",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the pipelines a Direct3D 12 game compiles are also kept in Metal binary archives in the game's "
                        "own folder (LOCALAPPDATA\\BCD\\PipelineArchive), and every pipeline is looked up there first, so a second start, "
                        "or the first one after an update or after iOS emptied Metal's own cache, does not compile them again "
                        "(minutes of 400-550 ms compiles on a game with thousands of pipelines). A pipeline is found only when the "
                        "shader converter wrote the same shader. Up to 1 GB of disk per game (env.MADEIRA_PSO_ARCHIVE_MB, in MB; the oldest "
                        "chunks go first); env.MADEIRA_PSO_ARCHIVE_PER_BUILD = 1 puts the folder in the build's shader cache instead and "
                        "env.MADEIRA_PSO_ARCHIVE_INLINE = 0 adds new pipelines on a queue after creating them instead of compiling "
                        "them once through the archive. Opt-in: Metal's own cache already persists on many devices. Read once per game "
                        "start; \"[pso-archive]\" lines count what was found and saved. Not tried on a device yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c", "dxmt/src/winemetal/unix/winemetal_unix.c"]},
    "env.MADEIRA_PSO_ARCHIVE_MB": {"category": "Direct3D 12", "title": "Pipeline archive: size cap per game (MB)", "kind": "int", "default": "1024",
                "note": "Default 1024. With pso-archive = 1: the most disk one game's pipeline archive may use. At the next start the oldest chunks are deleted "
                        "down to three quarters of it, and a session adds no more chunks once it is reached. Set it in the game's own file; read at session start.",
                "sources": ["dxmt/src/winemetal/unix/winemetal_unix.c"]},
    "env.MADEIRA_PSO_ARCHIVE_INLINE": {"category": "Direct3D 12", "title": "Pipeline archive: compile a new pipeline once, through the archive", "kind": "bool", "default": "1",
                "note": "Default on. With pso-archive = 1: a pipeline that is not in the archive yet is compiled once by adding it to one of four open archives and "
                        "created from there. 0 creates it as before and adds it afterwards on a queue, which compiles it a second time. Read at session start.",
                "sources": ["dxmt/src/winemetal/unix/winemetal_unix.c"]},
    "env.MADEIRA_PSO_ARCHIVE_PER_BUILD": {"category": "Direct3D 12", "title": "Pipeline archive: keep it inside the build's shader cache", "kind": "bool", "default": "0",
                "note": "Default off. With pso-archive = 1: 1 puts the archive folder inside the build's shader cache, which a new build empties, instead of next "
                        "to it (LOCALAPPDATA\\BCD\\PipelineArchive), so every build starts with an empty archive. Read at session start.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    "rp-carry": {"category": "Direct3D 12", "title": "Experiment: render passes go on into the next command list",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: when a command list ends inside a render pass and the next list of the same "
                        "submission draws to the same targets first, with only state between the two draws, the pass "
                        "stays open: its targets are not written to memory and read back. Horizon Zero Dawn records "
                        "its depth and G-buffer passes in ~20 lists (0.3-0.6 GB a frame of such writes and reads), "
                        "GTA V Enhanced its G-buffer in ~12. Opt-in: the second list's draws no longer wait for the "
                        "whole first pass, an ordering Direct3D 12 does not promise but a game might rely on. Read "
                        "once per game start; [perf] gpu-traffic lines show what it saves."},
    "rp-discard": {"category": "Direct3D 12", "title": "Experiment: no load after, no store before DiscardResource",
                "kind": "bool", "default": "0", "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c", "tools/patch-winemetal-rp-store.py"],
                "note": "Default off. 1: after a game discards a whole render target or depth buffer "
                        "(DiscardResource), the next render pass that draws to it does not read its old contents "
                        "from memory, and a pass whose target is discarded (or cleared whole) next, before any other "
                        "use in the same submission, does not write it back -- as tile-based GPUs do on Windows. "
                        "Opt-in: a game that still reads what it discarded (desktop GPUs ignore discards) would show "
                        "garbage there. Read once per game start; [perf] gpu-traffic lines show the bytes."},
    "f6-rar": {"category": "Direct3D 12", "title": "Experiment: fence-chain 6 ignores read-to-read barriers",
                "kind": "bool", "default": "0",
                "note": "Default off; only with fence-chain = 6. 1: a ResourceBarrier whose every transition goes "
                        "from read states to read states (or is the first half of a split barrier) no longer makes "
                        "the next GPU pass wait for all earlier ones, and no longer ends an overlapping render pass "
                        "(which writes its targets to memory and reads them back). Direct3D 12 orders nothing at "
                        "such a barrier; a game that relied on it anyway would show flicker. Read once per game "
                        "start; [perf] f6-rar lines count them."},
    "skin-check": {"category": "Direct3D 12", "title": "Diagnostic: check meshes skinned on the GPU",
                "kind": "int", "default": "0",
                "note": "Default 0 (off). N: windows of N frames (1 = 8) log every draw that reads a vertex buffer a "
                        "compute shader wrote, the dispatches that wrote it with every binding, a summary of up to "
                        "32 KB of each such stream copied just before the draw, and the shaders' bytecode. For "
                        "characters drawn with missing faces or spikes (Horizon Zero Dawn); costs time in those frames."},
    "skin-check-every": {"category": "Direct3D 12", "title": "Diagnostic: presents between skin-check windows",
                "kind": "int", "default": "300",
                "note": "With skin-check on: a window starts this many presents after the previous one began "
                        "(at least 30); the first starts 60 presents after the first such draw."},
    "skin-check-capture": {"category": "Direct3D 12", "title": "Diagnostic: skin-check copies the streams",
                "kind": "bool", "default": "1",
                "note": "On by default with skin-check. 0: log only, with no GPU copies, which add a copy between "
                        "the skinning dispatches and the draw (to compare what the frames look like)."},
    "view-census": {"category": "Direct3D 12", "title": "Diagnostic: report buffer views that fall back",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: typed buffer views that cannot become a Metal texture buffer (the shader then "
                        "sees no data), views cut short at the end of their resource, and views or constant buffer "
                        "views past their resource are counted and named in the log, with Metal's minimum alignment "
                        "for each pixel format typed views use. Changes nothing else."},
    "skin-check-trace": {"category": "Direct3D 12", "title": "Diagnostic: skin-check traces whole frames",
                "kind": "bool", "default": "0",
                "note": "Default off. 1, with skin-check on: the first frame of the first two windows logs every draw "
                        "in one line (shaders, counts, streams, input layout); a pipeline with integer vertex inputs "
                        "(a mesh skinned in its vertex shader) also gets its vertex-stage bindings, copies of its "
                        "CPU-written inputs and first vertices, and its vertex shader's bytecode (32 such draws)."},
    "skin-dump": {"category": "Direct3D 12", "title": "Diagnostic: skin-check dumps the skinning data",
                "kind": "bool", "default": "0",
                "note": "Default off. 1, with skin-check on: in the first window's first two frames the compute "
                        "shaders that skin a mesh have their inputs and the stream they wrote copied whole (up to 256 KB "
                        "each) and logged as base64 (4 MB at most), so the skinning can be recomputed on a PC. Uses a "
                        "24 MB capture buffer."},
    "typed-view-align": {"category": "Direct3D 12", "title": "Typed buffer view alignment",
                "kind": "int", "default": "0",
                "note": "Default 0 (64 bytes, as before). 16 or 256: a typed buffer view's texture starts at that "
                        "boundary, never below Metal's minimum for its format (logged once per format); 16 is what "
                        "Apple's converter documents, so a float4 view has no padding elements. 4: every view's texture "
                        "starts exactly at its first element, for the element sizes a GPU probe at the first view shows "
                        "read right (logged); the others start at 16. A view Metal refuses there is made at 16, then 64. "
                        "Read once per game start."},
    "typed-view-shadow": {"category": "Direct3D 12", "title": "Aligned copies of offset typed views",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a typed shader-resource view of UPLOAD memory whose first element is not on a "
                        "16-byte boundary reads a 16-byte-aligned copy of its bytes, made when the view is made and "
                        "refreshed at every ExecuteCommandLists (the GPU rounds a texture buffer's start down to 16 bytes "
                        "and the shader converter ignores the element offset). view-census counts them. Read once per "
                        "game start."},
    # Build 657 (The Last of Us Part I, the owner's log of 2026-11-12 19:48): 20,000 to 58,000 typed views a second from six job
    # threads, 0.9-1.3 s of waiting on the device's view lock per second. tests/host/check-d3d12-typed-view-unlocked.py.
    "typed-view-unlocked": {"category": "Direct3D 12", "title": "Experiment: make typed buffer views outside the view lock",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the Metal texture of a typed buffer view is made while the device's view lock is "
                        "released (the view is looked up again afterwards, and a view another thread made meanwhile is "
                        "kept), so threads that create views no longer wait for each other. For a game that makes tens "
                        "of thousands of typed views a second from several threads. Views that need a copy of the data, "
                        "another alignment or atomic access are made under the lock as before. Read once per game start."},
    # Upstream Madeira #664 (125hz): exact starts where GPU probe passes regardless of typed-view-align; opt-in (default 0) in BCD so typed-view-unlocked remains active for working games.
    "typed-view-exact": {"category": "Direct3D 12", "title": "Experiment: exact typed buffer view starts via GPU probe",
                "kind": "bool", "default": "0",
                "note": "Default off in BCD to preserve typed-view-unlocked for working games. 1: run the GPU texture-buffer "
                        "offset probe and start typed-buffer views exactly at their first element for element sizes that "
                        "pass, regardless of typed-view-align. Read once per game start."},
    # build 660 (upstream Madeira's codex/d3d12-consolidation, 5a3db65f + 3557bae9, Shitiz Garg and intraducine; always on there, on by
    # default here with 0 as the way back): madeira_d3d12.c device_CreateSampler. tests/host/check-d3d12-sampler-cache.py.
    "sampler-cache": {"category": "Direct3D 12", "title": "Identical samplers share one Metal sampler",
                "kind": "bool", "default": "1",
                "note": "On by default. A Direct3D 12 CreateSampler call whose description this device has seen before gets the "
                        "first sampler made for it, where every call used to make a new Metal sampler that was kept until the game "
                        "ended: fewer calls into the system and no growth for a game that creates samplers every frame from a "
                        "handful of descriptions (Path of Exile 2: about 16 a frame). Per device, 512 descriptions; beyond that "
                        "every call makes its own again. 0: every call makes its own sampler, as before build 660. Read once per "
                        "game start; a \"sampler-cache\" line says which.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    # build 660 (upstream Madeira's codex/d3d12-consolidation, 984ed082 + 826a9678, Shitiz Garg and intraducine; opt-in there too):
    # madeira_d3d12.c exec_dispatch. tests/host/check-d3d12-cs-concurrent.py.
    "cs-concurrent": {"category": "Direct3D 12", "title": "Experiment: compute work between barriers runs concurrently",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the compute encoder a Direct3D 12 dispatch opens is concurrent, so the dispatches a game "
                        "issues between two resource barriers no longer wait for each other on the GPU (Direct3D 12 orders them "
                        "only at a barrier, and a barrier ends the encoder). For a game with thousands of small dispatches a "
                        "frame (Path of Exile 2 fights: 52.6 to 45.2 ms of GPU time a frame upstream). Not with fence-chain = 6. "
                        "Opt-in: a game that relies on the order of two dispatches with no barrier between them would render "
                        "wrongly. Read once per game start; a \"cs-concurrent\" line says it is on. Not tried on a device in BCD yet.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    "present-lum": {"category": "Direct3D 12", "title": "Diagnostic: brightness of presented frames",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: at presents 2, 30, 120, 600 and 1800 of each swapchain a log line (\"[present-lum]\") says how bright the frame the game "
                        "presented was (16 sample points: largest and average colour, how many are not black). It tells a black picture from a dark scene or "
                        "a screen that waits for a button. Reads the picture after the game drew it and changes nothing. Read once per game start.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    "vis-trace": {"category": "Direct3D 12", "title": "Diagnostic: per-frame draws and culling readback",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: one log line per present (the HUD's frame number): draws, depth-only and "
                        "3+-target draws, indices, dispatches, depth-pyramid readback copies, new offset typed views, and "
                        "Queue::Wait calls (how many passed before the awaited batch was committed); and every value of the "
                        "22x10, 11x5 and 5x2 mips of the pyramid a game culls with, as the GPU wrote them. The GPU also "
                        "copies each of those mips into Madeira's own memory, and a mip whose readback memory holds "
                        "something else is flagged (an earlier frame's values: STALE). Read once per game start."},
    "readback-far": {"category": "Direct3D 12", "title": "Experiment: empty culling readback",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a readback of a depth pyramid (an R32_FLOAT mip of 1 or more of a texture with 4+ "
                        "mips, up to 64x64) is not copied; the CPU fills it with 4096, so a game that culls on the CPU "
                        "against it culls nothing (everything is drawn: slower). A test, not a fix. Read once per game "
                        "start."},
    "static-cbv": {"category": "Direct3D 12", "title": "Constant buffers as the draw was recorded",
                "kind": "int", "default": "0",
                "note": "Default off: the GPU reads every descriptor of a table when it runs. 1: a descriptor table's "
                        "single constant-buffer ranges are read when each draw or dispatch is recorded, as NVIDIA's "
                        "driver and vkd3d-proton do; a game that rewrites one after recording the draw no longer makes "
                        "that draw use another object's constants. Ranges marked VOLATILE stay as before. 2: VOLATILE "
                        "ones too (vkd3d-proton's force_static_cbv). 3: only count the rewrites ([static-cbv] lines). "
                        "Read once per game start."},
    "readback-swap": {"category": "Direct3D 12", "title": "D3D12 readback buffers on file-backed memory",
                "kind": "bool", "default": "1",
                "note": "Default on: like upload buffers (upload-swap), READBACK buffers of 8 MB or more live on "
                        "file-backed storage, off the memory footprint. 0: READBACK buffers get Metal's own memory "
                        "(Horizon Zero Dawn: two 32 MB buffers), so what the GPU writes into them reaches the CPU "
                        "without the file tier between; upload buffers stay where upload-swap puts them. Read once per "
                        "game start."},
    # madeira-bcd: A/B switches for the Sony ports' corrupted meshes (Horizon Zero Dawn, Ghost of Tsushima).
    "d3d12-heap-va-align": {"category": "Direct3D 12", "title": "Heaps start on a 64 KB GPU address",
                "kind": "int", "default": "0", "choices": [("", "Off"), ("1", "64 KB"), ("2", "The heap's own alignment (at most 4 MB)")],
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"],
                "note": "Default off. 1: a DEFAULT heap the game made with a placement alignment of 64 KB or more starts on a 64 KB "
                        "boundary of the GPU address space, as Direct3D 12 promises (Metal places about every other heap 32 KB off; "
                        "Unreal Engine 5's transient allocator then cannot fit a 128 MB buffer in a 128 MB heap and the game stops: "
                        "Clair Obscur: Expedition 33). The Metal heap is 64 KB larger. 2: the heap's own alignment, at most 4 MB. "
                        "Read once a session; ml2201 lines name the start and the padding."},
    "d3d12-wave-ops": {"category": "Direct3D 12", "title": "Report wave operations",
                "kind": "bool", "default": "1",
                "note": "On by default. 0: OPTIONS1 reports WaveOps FALSE, so a game with a fallback picks shaders "
                        "without wave intrinsics (an A/B for the shader converter's wave code; Horizon Zero Dawn reads "
                        "it). Read once per game start."},
    "d3d12-binding-tier": {"category": "Direct3D 12", "title": "Reported resource binding tier",
                "kind": "int", "default": "2",
                "note": "Default 2. 3: OPTIONS reports resource binding tier 3, as Apple's D3DMetal and vkd3d-proton do; "
                        "a game can take another binding path for it. Anything else keeps tier 2. Read once per game "
                        "start."},
    # round 707 (M3 S10; Metro Exodus Enhanced Edition): a list row uses it, so it gets a title and a note.
    "d3d12-raytracing-tier": {"category": "Direct3D 12", "title": "Report ray tracing (experiment)",
                "kind": "choice", "default": "0", "choices": [("0", "Off (as a GPU without ray tracing)"), ("10", "DXR 1.0"), ("11", "DXR 1.1")],
                "note": "Default 0: Direct3D 12 says the GPU has no ray tracing, which is true. 10 or 11: an EXPERIMENT that reports DXR 1.0 or "
                        "1.1 with nothing behind it; creating ray tracing state, acceleration structures and DispatchRays still fail, each "
                        "logged once. Only to learn whether a game that refuses to start without ray tracing has a path without it. Read once "
                        "per game start.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    "d3d12-make-resident": {"category": "Direct3D 12", "title": "MakeResident for backed resources",
                "kind": "bool", "default": "0",
                "note": "Allows MakeResident to succeed for resources BCD already backed. Useful when F1 2020 DX12 repeats the call before drawing a frame. Read once per game start."},
    "d3d12-pipeline-library": {"category": "Direct3D 12", "title": "Pipeline library for the game",
                "kind": "bool", "default": "0",
                "note": "Default off: CreatePipelineLibrary fails (E_NOTIMPL), as before. 1: it makes a library that "
                        "keeps no pipeline (loads answer \"not in the library\", stores are accepted and forgotten, "
                        "the saved form is 16 bytes). For an Unreal title that ends in a fatal error when the call "
                        "fails (Returnal); GTA V and Red Dead Redemption 2 call it and carry on without. Read once "
                        "per game start."},
    "d3d12-pso-cached-blob": {"category": "Direct3D 12", "title": "Cached blob of a pipeline",
                "kind": "bool", "default": "0",
                "note": "Default off: ID3D12PipelineState::GetCachedBlob fails (E_NOTIMPL), as before. 1: it answers a "
                        "16-byte blob, which the runtime already promises when it reports the single-pipeline shader "
                        "cache. For an engine that treats the failure as fatal (Resident Evil Requiem's demo); GTA V, "
                        "Red Dead Redemption 2 and the other Direct3D 12 games in the logs never call it. Creating a "
                        "pipeline never reads a blob handed back. Read once per game start."},
    "d3d12-raw-typed-views": {"category": "Direct3D 12", "title": "Raw buffer views readable as typed",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: raw and structured buffer views also carry a texture-buffer view (R32, or "
                        "RG32/RGBA32 for a structured SRV whose stride allows it), as native drivers and vkd3d-proton "
                        "do, so a shader that reads one as Buffer<T> gets the data instead of zeros (vertices at the "
                        "origin). Costs one Metal texture object per such view."},
    "ignore-volatile-metadata": {"category": "Memory & JIT pool", "title": "FEX: x86 ordering for the whole game",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: an x64 image's PE volatile metadata (MSVC /volatileMetadata) is cleared when "
                        "it is mapped, so FEX orders every instruction of it by its TSO settings instead of only the "
                        "ones the metadata lists (Ghost of Tsushima's exe carries it; Horizon Zero Dawn's concrt140.dll "
                        "too). Slower; for testing memory-ordering bugs. Each cleared image is logged as [fex-vmeta]. "
                        "Read at session start."},
    "msc-fail-memo": {"category": "Direct3D 12", "title": "Remember refused shaders for the session",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a shader the converter refused is not converted again for the next pipeline "
                        "that uses it (same bytecode, root signature and options) until the game exits. Horizon Zero "
                        "Dawn converted each refused shader ~6 times, ~30,000 conversions in its first minutes."},
    "ring-share": {"category": "Direct3D 12", "title": "Share argument buffers between command lists",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a command list gives the argument-buffer chunks its replay wrote back as "
                        "soon as the GPU is done with them, instead of keeping them until it is recorded again; "
                        "all lists then share one pool. Red Dead Redemption 2 kept 1.5 GB of them (half of its "
                        "Metal memory) with the switch off."},
    # madeira-bcd: tools/patch-winemetal-heap-untracked.py (winemetal reads it).
    "heap-untracked": {"category": "Direct3D 12", "title": "Placement heaps without Metal hazard tracking",
                "kind": "bool", "default": "0", "sources": ["tools/patch-winemetal-heap-untracked.py"],
                "note": "Default off. 1: the Metal placement heaps madeira-d3d12 makes for a game's DEFAULT heaps and "
                        "for its own texture heaps are created untracked. A tracked heap makes later work on every "
                        "resource in it wait for a write to any one of them, and every encoder pays the driver's "
                        "bookkeeping; with fence-chain 1 (the default) the runtime's own encoder fences already "
                        "order everything. With a looser fence-chain mode the game's own barriers are then all that "
                        "orders heap resources: try it with fence-chain 1 first. Read once per game start."},
    # madeira-bcd: tools/patch-winemetal-null-fragment.py (winemetal reads it).
    "gs-null-fragment": {"category": "Direct3D 12", "title": "Empty fragment function for pipelines without a pixel shader",
                "kind": "bool", "default": "1", "sources": ["tools/patch-winemetal-null-fragment.py"],
                "note": "Default on. Metal aborts on a mesh pipeline (geometry shader or tessellation emulation) "
                        "with rasterization on and no fragment function, while D3D allows a pipeline with no pixel "
                        "shader. On: such a pipeline gets an empty fragment function and writes no render target, "
                        "as in D3D; depth and stencil work as before. Horizon Zero Dawn's pipeline thread died "
                        "without it and the game stopped after its first frame. 0: such a pipeline is refused "
                        "instead (the geometry shader is dropped). Pipelines with a pixel shader are not touched. "
                        "Read once per session."},
    "env.MADEIRA_BAND_CENSUS": {"category": "Debugging / logs", "title": "Log the 64 GB address band by piece",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: about once a minute and when a large reserve fails, [band] lines say what "
                        "each piece of [0x7000000000, 0x8000000000) uses (Social Club's pools and metadata, the "
                        "furniture, the V8 and Oilpan cages, the FEX arena), the largest free gap, and whether Red "
                        "Dead Redemption 2's 8960 MB reserve fits; 64 censuses at most. Logging only, changes no "
                        "placement; read at session start."},
    "env.MADEIRA_EC_HOOK_TRACE": {"category": "Debugging / logs", "title": "Log code patches the emulated copy misses",
                "kind": "bool", "default": "1",
                "note": "Default on, logging only. Compare executable PE sections and their pool copies before "
                        "sync, including x64 entry thunks. Separate budgets preserve later graphics-jump records "
                        "after native startup rewrites. A difference alone does not prove an inline hook. 0 disables it."},
    "env.MADEIRA_X64_GRAPHICS_ENTRY": {"category": "Direct3D 12 (Madeira)", "title": "Patchable x64 graphics method entries",
                "kind": "bool", "default": "0",
                "note": "Default off. 1 exposes typed x64 ARM64EC entries for swapchain Present/Present1, "
                        "ResizeBuffers/ResizeBuffers1 and queue ExecuteCommandLists/GetTimestampFrequency/GetClockCalibration/GetDesc/Signal/Wait. "
                        "With MADEIRA_D3D11_SRC=1, the same switch selects DXMT's patchable D3D11 swapchain entries. "
                        "With MADEIRA_DXGI_SRC=1, "
                        "also selects the factory's patchable MakeWindowAssociation and swapchain-creation entries. "
                        "The x64 entries use the loader's PE addresses so code patches and nearby allocations agree. "
                        "Existing native implementations remain behind the entries. Restart the game session."},
    "env.MADEIRA_POOL_LOW_IMAGES": {"category": "Memory & JIT pool", "title": "Small images in spare code-buffer space",
                "kind": "bool", "default": "0",
                "note": "Default off. If the normal JIT image allocation fails, copies up to 16 MB may use "
                        "unallocated region C, preserving 4 MB for code buffers. Requires pool-low; 64-bit "
                        "processes only. Does not shrink live buffers or the pool-low-margin."},
    "env.MADEIRA_IMAGE_PATCH_TRACE": {"category": "Debugging / logs", "title": "DLL code patch trace", "kind": "bool", "default": "0",
                "note": "1 logs up to 64 successful 1–16 byte executable-image protection requests and their PE/pool bytes. Read-only, owner-aware diagnostics; does not alter hooks or code."},
    "env.MADEIRA_DLL_LOCAL": {"category": "Wine core (ntdll)", "title": "App-local DLL reads", "kind": "text", "default": "",
                "note": "Optional semicolon-separated DLL filenames, including .dll. A source.dll=proxy.dll entry "
                        "redirects requests outside the executable's directory to that local proxy, preserving initial "
                        "loads from the executable's own directory. Bare filenames prefer the same local DLL. "
                        "Only read-only opens and attribute queries are redirected. Missing local files, "
                        "writes, create/delete operations, relative paths and non-file devices keep the normal path. "
                        "Off by default; set only in the game's own file."},
    "swap-mb": { "note": "Moves game data to a file on this device's storage when memory runs short, up to this size on the disk: once the file holds this much, new reservations stay out of it. In broad mode (swap-mode = 2) what a game commits into reservations already in the file stays in the file (build 634; builds 622-633 kept it in memory, which stopped Red Dead Redemption 2 where it enters the world), so the file can grow past the size. Off by default; read at launch.", "category": "Memory & JIT pool","title": "Swap tier size", "kind": "choice",
                "choices": [("", "Off"), ("1024", "1 GB"), ("2048", "2 GB"), ("3072", "3 GB"), ("4096", "4 GB")]},
    "env.MADEIRA_SWAP_COVERAGE": {"category": "Memory & JIT pool", "note": "Which allocations the swap tier backs with its file (only when the tier is on). Large allocations (classic, the default): single 8 MB+ commits in the guest band. All allocations of 1 MB+ (blocks). 1 MB+ and overflow (wide): blocks plus allocations outside the band and fresh reservations. Whole reservations 4 MB+ (broad, ml1257): every new reservation of at least swap-min-mb (4 MB) below FEX's band backed whole when made, holes punched on decommit, swap-mb caps the disk the file occupies for new reservations (builds 622-633 also kept each later commit into a reservation already in the file in memory; from build 634 it stays in the file, as before build 622). Unset: broad if swap-mode = 2, else classic.", "title": "Swap tier coverage", "kind": "choice",
                "choices": [("", "Large allocations (8 MB+)"), ("blocks", "All allocations of 1 MB+"), ("wide", "1 MB+ and overflow"), ("broad", "Whole reservations 4 MB+ (broad)")]},
    "swap-mode": {"category": "Memory & JIT pool", "title": "Swap tier mode (2 = broad)",
                "note": "2 selects broad swap coverage (ml1257) when env.MADEIRA_SWAP_COVERAGE is unset; any other value, classic. The coverage key wins when set."},
    "swap-min-mb": {"category": "Memory & JIT pool", "title": "Swap tier floor (MB)",
                "note": "The smallest allocation the swap tier backs (ml1257): 8 MB in classic, 1 MB in blocks and wide, 4 MB in broad unless set. MADEIRA_SWAP_MIN_KB overrides it for blocks, wide and broad."},
    "env.MADEIRA_SWAP_FILE": {"category": "Memory & JIT pool", "title": "Swap tier backing file (internal path)", "kind": "text", "default": "",
                "note": "Internal absolute path set automatically by BCD when swap-mb >= 64 (not a 0/1 switch — use swap-mb to turn swap on). Non-path values or config overrides when swap-mb is armed are ignored."},
    "inproc-sync": { "category": "Synchronisation","title": "Madsync (in-process sync)", "default": "0",
                "note": "1 selects madsync (Settings › Memory & performance › Thread sync › Madsync). Unset: fastsync, the default engine; 0 without env.MADEIRA_FASTSYNC: Wine standard sync."},
    # Memory and process switches ported from Madeira (2026-10-25): every one is off unless set; the notes say what it does for a person.
    "env.MADEIRA_ENV_LOCKED": {"category": "App & front end", "kind": "text", "default": "",
                "note": "A comma-separated list of environment names that bcd.cfg's and a game's env.* lines may not replace (names the host set on purpose, e.g. MADEIRA_EXE). "
                        "Each skipped line is logged. Nothing is locked unless a host sets this."},
    "env.MADEIRA_IMAGE_LOW_ALIAS": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Low name for a narrowed image address",
                "note": "Default off. 1: a 64-bit image whose preferred address is below 4 GB (mapped higher here) also answers at the low 32 bits of its address, for a program that "
                        "narrows its module handle to 32 bits; the table of low names holds 48 entries instead of 16. Set it in the game's own file; read at session start."},
    "env.MADEIRA_QUERY_CLIP": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "VirtualQuery calls only allocatable memory free",
                "note": "Default off. 1: VirtualQuery reports memory no allocation can land in (below the map floor, mappings of iOS itself, the JIT pool) as reserved, not free, "
                        "for a program that looks for a free block near its exe. It asks the kernel about the host's mappings for it. Set it in the game's own file; read at session start."},
    # madeira-bcd x64-hook-zone (build 652; Far Cry 4)
    "env.MADEIRA_X64_HOOK_ZONE": {"category": "Memory & JIT pool", "kind": "bool", "default": "0",
                "title": "Free room above a 64-bit program's ntdll for hook code",
                "note": "Default off (build 652). 1: each 64-bit program's ntdll gets 16 MB of free address space directly above it, which "
                        "only a request for a fixed address uses, and the program's other DLLs go below it: a hook that needs its jump "
                        "target within 2 GB of the function finds room there, as on Windows (Far Cry 4's FC64.dll searches upward from "
                        "ntdll and otherwise quits with 'Error at hooking'). Set it in the game's own file; read when each 64-bit "
                        "program starts. Logged as [hook-zone].",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    # madeira-bcd self-write (build 652; Ubisoft Connect, Far Cry 4)
    "env.MADEIRA_SELF_WRITE": {"category": "Memory & JIT pool", "kind": "bool", "default": "0",
                "title": "A program writes its own memory",
                "note": "Default off (build 652). 1: a program's WriteProcessMemory into itself (the hooks Ubisoft Connect and Far Cry 4's "
                        "FC64.dll install) is done by BCD, page by page as on Windows: a 32-bit program inside its own window, a 64-bit "
                        "program inside its DLLs and EXE or its hook zone (env.MADEIRA_X64_HOOK_ZONE). Otherwise every such write is "
                        "refused, and those programs end with 0xdeadc0de. Set by the Dock for a game that runs Ubisoft Connect and by the "
                        "recommended lists of Ubisoft Connect, Far Cry 3 and Far Cry 4. Read at each such write; "
                        "a process's first one is logged as [self-write].",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_SELF_WRITE_PRIVATE": {"category": "Memory & JIT pool", "kind": "bool", "default": "0",
                "title": "A program writes its own allocated memory",
                "note": "Default off (build 666). With env.MADEIRA_SELF_WRITE = 1, 1 also lets a 64-bit program's write into one of its "
                        "own private allocations (VirtualAlloc) be done by BCD, the owner checked again before each page (Trackmania's "
                        "Ubisoft overlay). Off, such a write goes to Wine's server as before. Read at each such write.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    # madeira-bcd pool-merge (build 652; Ubisoft Connect with Far Cry 3 and Far Cry 4)
    # madeira-bcd pool-fg (build 652; Ubisoft Connect with Far Cry 3 and Far Cry 4)
    "env.MADEIRA_POOL_CODE_FOREGROUND": {"category": "Memory & JIT pool", "kind": "bool", "default": "0",
                "title": "Code buffers for the program you launched",
                "note": "Default off (build 652). 1: the session's programs other than the one you launched (a launcher, its helpers, "
                        "Steam's client) get FEX code buffers of at most 16 MB, also from free ones, and a buffer the launched program "
                        "freed or left behind when it exited is kept for it for 120 s; free buffers also merge and are cut to the size "
                        "asked (env.MADEIRA_POOL_CARVE_MERGE). For a game behind a launcher whose helpers would otherwise take the pool "
                        "first (Far Cry 3 and Far Cry 4 behind Ubisoft Connect). The launched program is the one whose folder the app "
                        "names for the session (a Steam game's install folder, else the library entry's program's). Set it in the game's "
                        "own file; read at each new buffer; [pool-fg] names each program's class.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_FEX_ZERO_FILE": {"category": "Memory & JIT pool", "title": "Share fresh zero-backed translator allocations",
                "kind": "bool", "default": "0",
                "note": "Exactly 1 uses immutable private zero-file backing for eligible fresh, non-executable native translator allocations. Writes remain private; page protections and allocation metadata stay unchanged. Read at startup; restart BCD after changing it. Off by default.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_POOL_CARVE_MERGE": {"category": "Memory & JIT pool", "kind": "bool", "default": "0",
                "title": "Free code buffers merge and are cut to the size asked",
                "note": "Default off (build 652). 1: a code buffer FEX releases merges with the free buffers next to it, and a free buffer "
                        "1 MB or more larger than a request is cut to the size asked: a pool whose free buffers add up to hundreds of MB "
                        "no longer refuses one large buffer, and a 16 KB request no longer takes a whole free 16-32 MB buffer. "
                        "env.MADEIRA_POOL_CODE_FOREGROUND = 1 turns it on too. Set it in the game's own file; read at each request.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_THIN_RESERVE": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Thin 1-2 GB reservations",
                "note": "Default off. 1: after the first 8 GB of read-write reservations of 1 to 2 GB (no address given), each new one gets a real 63 MB head and the program is told it got "
                        "the full size; a commit that grows past the head fails and is logged ([thin] OVERFLOW). For a game that reserves dozens of 1 GB blocks and commits little of "
                        "each. Set it in the game's own file; read at session start."},
    "env.MADEIRA_THIN_RESERVE_MB": {"category": "Memory & JIT pool", "kind": "int", "default": "64", "title": "Thin reservation: slot size (MB)",
                "note": "With MADEIRA_THIN_RESERVE = 1: the stride of the thin heads, 16 to 512 MB; the real head is 1 MB less. 64 by default."},
    "env.MADEIRA_THIN_RESERVE_AFTER_GB": {"category": "Memory & JIT pool", "kind": "int", "default": "8", "title": "Thin reservation: GB reserved normally first",
                "note": "With MADEIRA_THIN_RESERVE = 1: how many GB of 1-2 GB read-write reservations are made normally before the thin ones start. 8 by default."},
    # round 2026-11-17 (K2, N112): Unity's 511 MB pieces on installs with 4-5 GB of free address space; ios_unity_va.h has the evidence and the limits.
    "env.MADEIRA_UNITY_SMALL_VA": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Unity's address-space pieces as windows in the emulator's address space",
                "sources": ["build/ntdll-unix/virtual_ios.c", "build/ntdll-unix/ios_unity_va.h"],
                "note": "Default off (build 669), an experiment. A Unity game reserves 12 to 34 pieces of 511 MB of address space (it uses one 256 MB-aligned block of each, a few MB at first) and "
                        "stops when the second one finds no room; on an install whose task map leaves BCD only 4 to 5 GB (17 GB maps, 454 GB maps with the GPU carve-out) the emulator's 4 GB arena "
                        "takes most of it. 1: when that 4 GB arena is made, a small real head (env.MADEIRA_UNITY_SMALL_VA_HEAD_MB) is held at every 256 MB-aligned address in it, and each piece "
                        "is answered with one of them, highest first; a commit past the head gets a new view at that address when the address space is free and STATUS_NO_MEMORY when it is "
                        "not ([unity-va] lines). At most 15 or 16 pieces fit, so a game that wants more still stops; a 2 GB arena (3.7 GB free) and arenas of 8 GB or more are left alone. "
                        "Auto-tune sets it after that failure, with env.MADEIRA_FEX_CALLRET_RESERVE_KB = 64. Set it in the game's own file; read when the session starts."},
    "env.MADEIRA_UNITY_SMALL_VA_HEAD_MB": {"category": "Memory & JIT pool", "kind": "int", "default": "64", "title": "Unity windows: size of each head (MB)",
                "sources": ["build/ntdll-unix/virtual_ios.c", "build/ntdll-unix/ios_unity_va.h"],
                "note": "With MADEIRA_UNITY_SMALL_VA = 1: how much of each 256 MB window is held from the start, 16 to 128, rounded down to a multiple of 16; 64 by default. A larger head "
                        "leaves the emulator less of its arena (it needs about 2.6 GB of 4 GB), a smaller one makes the game's commits past it need free address space at that moment."},
    "env.MADEIRA_EXE_WINDOW_HANDOFF": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Hand the fixed address to a relaunched copy",
                "note": "Default off. 1: a program with stripped relocations that starts a copy of itself and exits (a launcher relaunching itself) hands its fixed address to the copy "
                        "(the copy waits for the exit, up to MADEIRA_EXE_WINDOW_WAIT_MS), and the window's claim is matched with the image size rounded to memory pages. Set it in the game's own file."},
    "env.MADEIRA_EXE_WINDOW_SMALL_MAIN": {"category": "Memory & JIT pool", "kind": "text", "default": "", "title": "Allow one small executable to keep its preferred base",
                "note": "Default off. Enter the lowercase executable name, such as titanfall2.exe. Only the named x64 main executable below 64 MB may take the preferred "
                        "window, and only if the window's existing ownership checks permit it. Set in the game's own file."},
    "env.MADEIRA_ARENA_GUARD": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Keep fixed reservations out of the emulator's arena",
                "note": "Default off. 1: a reservation that names its own address (or a hint) and overlaps the emulator's arena is refused with STATUS_CONFLICTING_ADDRESSES, so the "
                        "program places it elsewhere, and the steering valve skips its top slot while the arena lies in it (Red Dead Redemption 2: the emulator ran out of room when Social Club's "
                        "browser took part of its arena). Set it in the game's own file; read at session start."},
    # ajan65 (upstream port 2026-11-05, SC1a): upstream Madeira v0.2.0, #516 (ml2020), BCD's form (the furniture band only).
    "env.MADEIRA_JUMBO_ALIGNED": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Browser helpers: try 4 GB-aligned addresses for a 1-4 GB reservation",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 632). A Chromium process (Rockstar's Social Club browser, Valve's web helper) asks for 1 GB and up at "
                        "an address on a 4 GB boundary; when that exact address is taken and every other attempt failed, it gets an "
                        "address that is not aligned, frees it, asks for 5 GB and closes when no 5 GB hole is left (the Rockstar launcher's "
                        "\"CEF browser crashed\"). 1: the free 4 GB-aligned addresses of the main address band are tried first, top down, "
                        "never one that a 32-bit program's window, the emulator's arena or a held slot occupies. Auto-tune adds it after a "
                        "Social Club browser closed this way. Read once, when the session starts."},
    # ajan65 (upstream port 2026-11-05, SC1b): upstream Madeira v0.2.0, #516 (ml2020); BCD: off by default (upstream: on).
    "env.MADEIRA_WOW_GUARD_INSIDE": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "32-bit window: keep its guard page inside it",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 632). A 32-bit program runs in a 4 GB address window, and one more page above it is kept as a guard; that "
                        "page makes the 4 GB gap above the window one page short, so a 4 GB-aligned gigabyte there is never free. The Rockstar "
                        "launcher's browser needs exactly such a gigabyte (GTA V through BCD Dock, where Valve's 32-bit service holds the window; "
                        "GTA IV with env.MADEIRA_WOW_PLACEHOLDER_SLOTS), asks for 5 GB when it finds none and closes. 1: the window reserves "
                        "exactly 4 GB and its own top page is the guard, so the 32-bit program sees one page (16 KB) less address space "
                        "at the top, and the first aligned gigabyte above the windows is left for the browser (together with "
                        "env.MADEIRA_JUMBO_ALIGNED = 1, which places it there). Set it in the game's own file; read when the session starts."},
    # ajan65 (upstream port 2026-11-05, SC2a): upstream Madeira v0.2.0, #517 (ml2030); BCD: off unless set (upstream: 256).
    "env.MADEIRA_WOW_PRESSURE_RELEASE_MB": {"category": "Memory & JIT pool", "kind": "int", "default": "0", "title": "Hand idle 32-bit windows back when address space runs low (MB)",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default 0 = never (build 632). A 32-bit program runs in a 4 GB address window that stays reserved after the program exits, "
                        "until the next 32-bit program starts, and a game that holds one for a 32-bit helper keeps it idle too. When a Chromium process "
                        "(the Rockstar launcher's Social Club browser) then runs short of address space it closes. A number such as 256: when the main "
                        "address band has less than that many MB free, windows of exited programs and idle held windows are given back (checked every "
                        "10 s). The cost: a 32-bit program that starts later and finds no free 4 GB slot fails to start, where it would have taken the "
                        "idle one. Set it in the game's own file; read when the session starts."},
    # ajan65 (upstream port 2026-11-05, SC2b + X7): upstream Madeira v0.2.0, #549, BCD's form.
    "env.MADEIRA_WOW_HOLD_FOR": {"category": "Memory & JIT pool", "kind": "text", "default": "", "title": "Held 32-bit window: the Windows folder it is held for",
                "sources": ["build/ntdll-unix/virtual_ios.c", "build/ntdll-unix/process_ios.c"],
                "note": "Empty by default (build 632). With env.MADEIRA_WOW_PLACEHOLDER_SLOTS the 32-bit window is reserved when the session starts, "
                        "and the first 32-bit program takes it. In a BCD Dock session that is often Valve's 32-bit SteamService.exe, and the game's "
                        "own 32-bit program, a minute later, finds no window left (the Rockstar launcher's error 137, \"guest-window-reserve\"). "
                        "A Windows folder here, for example C:\\Program Files (x86)\\Steam\\steamapps\\common\\Grand Theft Auto IV: only a "
                        "32-bit program from that folder may take the held window; any other gets a different free one. Read when the session starts."},
    "env.MADEIRA_WOW_HOLD_FOR_GAME": {"category": "Memory & JIT pool", "kind": "bool", "default": "0", "title": "Held 32-bit window: for the Dock game's own folder",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 632). 1, together with env.MADEIRA_WOW_PLACEHOLDER_SLOTS in a BCD Dock session: the held 32-bit window is "
                        "for the programs in the game's own folder (the folder BCD Dock starts the game from), see env.MADEIRA_WOW_HOLD_FOR. "
                        "Valve's service and other 32-bit programs from elsewhere take another window. Read when the session starts."},
    # ajan65 (upstream port 2026-11-05, SC3b): upstream Madeira v0.2.0, #516 (log 99). Polarity as upstream's: 1 = browsers take helper memory.
    "env.MADEIRA_DONOR_BROWSERS": {"category": "Memory & JIT pool", "kind": "bool", "default": "1", "title": "Helper memory: Chromium browsers take it too",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "On unless set to 0 (build 632). Helper memory (the donated RAM pool) is given out to every program by the size of its "
                        "reservations. A Chromium browser (Rockstar's Social Club browser, Valve's web helper) reserves several GB it hardly "
                        "touches and can take the pool before the game does. 0: the browser's ranges go to the swap file (empty until written) and "
                        "never use helper memory; they then count against the swap file's size. Set it in the game's own file; read when "
                        "the session starts."},
    # ajan65 (upstream port 2026-11-05, item 04): upstream Madeira v0.2.0 ml1298 / ml1299 (62e47df, 74e05ae); plain bcd.cfg keys, off.
    "oversize-reserve": {"category": "Memory & JIT pool", "title": "Large memory reservations: serve a 64 GB+ reserve in part", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 632). A game that reserves 64 GB or more of address space in one piece, which this device's address map "
                        "(63 GB, or a 32 GB hole in a 512 GB map) cannot hold, quits at start when the reservation fails (FINAL FANTASY TACTICS - The "
                        "Ivalice Chronicles reserves 256 GB and stops with exit code 0). 1: such a reservation (unhinted, reserve only) gets a real "
                        "64 MB-aligned range of oversize-reserve-mb at its start, and the game is told it got everything; nothing is mapped past the "
                        "real part, so a commit there fails. Only for a game that stops on such a reservation: a program that falls back to a smaller "
                        "one when a huge one fails is better off without it. Set it in the game's own file; read when the session starts."},
    "oversize-reserve-mb": {"category": "Memory & JIT pool", "title": "Large memory reservations: the real part (MB)", "kind": "int", "default": "16384",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default 16384 (16 GB). With oversize-reserve = 1: how much of a 64 GB+ reservation is real memory range. It is halved, down to "
                        "1 GB, while the address map has no hole that large. Read when the session starts."},
    # madeira-bcd (night round 2026-11-11, R1 S1; GTA IV R5A0JP / KCY3C5): the emulator's arena memory of a process that ended (virtual_ios.c, ios_fexreap_q).
    "env.MADEIRA_FEX_ARENA_REAP": {"category": "Memory & JIT pool", "title": "Give a closed program's emulator memory back", "kind": "int", "default": "0",
                "choices": [("", "Off"), ("1", "Give it back"), ("2", "Count it only (log)")],
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 652). Every program of a session that ends is looked at 3 s later, and one line says how many views of the emulator's "
                        "address area it left behind ([fex-arena] r652; the count is made in every session, nothing is changed). 1: the views that program made "
                        "there are released, as the emulator's own free would, so the area stays free for the restarts of a helper that dies and is started "
                        "again (Rockstar Launcher's Social Club browser: GTA IV filled the 12 GB area in four restarts and then the launcher itself could not "
                        "start threads). 2: only says what would be released. Read when the session starts."},
    # madeira-bcd (night round 2026-11-11, reports G6 S1 / G10 S11): anonymous RWX memory of a 64-bit program (virtual_ios.c, ios_guest_anon_rwx_is_host_data).
    "env.MADEIRA_X64_RWX_PLAIN": {"category": "Memory & JIT pool", "title": "A 64-bit program's code memory is plain (.NET games)", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 652). Unset: a 64-bit program's anonymous executable memory (a .NET runtime's code heaps) is mapped through BCD's code "
                        "pool and every store into it is a fault. 1: it is plain read/write, as MADEIRA_WOW_RWX_PLAIN does for 32-bit programs: the processor "
                        "never runs those bytes, the emulator decodes them and arms the page itself. For .NET games that spend their first minute in the store "
                        "fault handler (Jetboard Joust: 5.6 million emulated stores in 50 s). Only memory the program allocated itself; the emulator's own code "
                        "buffers, images and ARM64EC code stay as they are. Set it in the game's own file; read when the session starts."},
    "env.MADEIRA_GUEST_RWX_DATA": {"category": "Memory & JIT pool", "title": "A program's anonymous RWX data heap is plain memory", "kind": "int", "default": "1",
                "choices": [("", "Automatic (on)"), ("0", "Off"), ("2", "On, and 4 MB+ views of a 64-bit program")],
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on: a program's anonymous read/write/execute view of 64 KB or more whose size is not a multiple of 64 KB (Mono's collector heap) is plain "
                        "read/write memory, not a store-trapped copy in the code pool. 0: off. 2 (build 652): also a 64-bit program's view of 4 MB or more whose "
                        "size is a multiple of 64 KB (an older Unity's own mono.dll: Wolfpack stored 12.5 million times into such a heap). Logged as [rwx-view] "
                        "(the first 24 views of a run). Read once per session."},
    # round 707 (agent G2 S15; The Binding of Isaac: Repentance 12PA5Y): round 669's S2(a), built.
    "env.MADEIRA_WOW_ALLOC_INSIDE": {"category": "Memory & JIT pool", "title": "A 32-bit program's memory must lie in its window", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 708). A 32-bit program lives in a 4 GB window of BCD's address map; a placement outside it is cut to its low 32 bits "
                        "for the program and cannot work (The Binding of Isaac: Repentance wrote through such a 4 MB block and crashed). 1: a request of "
                        "the program's own, of any size and with no address of its own, that was placed outside the window is asked again inside; if the "
                        "window has no room it is refused (out of memory), which a program with a fallback answers by asking for less. Both VirtualAlloc "
                        "and VirtualAlloc2; never the emulator's own requests. Logged as [wow-inside]."},
    "env.MADEIRA_WOW_JUMBO_INSIDE": {"category": "Memory & JIT pool", "title": "A 32-bit program's huge reservation must fit its window", "kind": "choice", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "choices": [("0", "Off"), ("1", "Refuse one placed outside"), ("2", "Place it again inside")],
                "note": "Default off (build 652). For an unhinted reservation of 1 GB or more by a 32-bit program that BCD placed outside the program's 4 GB "
                        "window (an address the program cannot use): 1 refuses it (STATUS_NO_MEMORY), so a program that has a fallback asks for less; 2 (build "
                        "666) asks for it again inside the window and gives the program that place, or, when the window has no room, keeps the old answer. "
                        "The Binding of Isaac: Repentance reserves 1 GB for Lua and then crashes; auto-tune tries 2 after that. Only the program's own "
                        "VirtualAlloc and VirtualAlloc2 (build 708: before it the key never acted for a 32-bit program, whose requests always carry its "
                        "own limit), never the emulator's. Logged as [jumbo-wow]. Set it in the game's own file; read at every such request."},
    # madeira-bcd (night round 2026-11-11, reports G9 S1 / G5 S9): anonymous RWX blocks across a pool seam (Slay the Spire 2), a stale guard bit under a commit (Half-Life 2).
    "env.MADEIRA_SEAM_TRACE": {"category": "Memory & JIT pool", "title": "Diagnostic: log pool seams between guest-adjacent code blocks", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 652). 1: one [seam] line (200 at most) for every anonymous executable block that starts where another one ends, naming both guest blocks, "
                        "both slots of BCD's code pool and whether the two slots are next to each other (adjacent=0|1). For .NET games whose runtime stops on a code stub that straddles "
                        "two such blocks (Slay the Spire 2). Log only. Read once per session."},
    "env.MADEIRA_ANON_POOL_ADJACENT": {"category": "Memory & JIT pool", "title": "Guest-adjacent code blocks get adjacent pool slots (.NET games)", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 652). 1: an anonymous executable block of 64 KB or less starts a run of up to eight times its size in BCD's code pool (256 KB at most) and the "
                        "blocks that follow it in the game's memory take the next bytes of it, so two blocks that are next to each other in the game are next to each other in the "
                        "pool however many other blocks were made between them. A run that is not used up leaves its rest unused (a few MB per run). An experiment for .NET games "
                        "that stop on a code stub across such a block boundary (Slay the Spire 2). Read once per session."},
    "env.MADEIRA_COMMIT_GUARD_CLEAR": {"category": "Memory & JIT pool", "title": "Clear a leftover guard bit next to a new commit", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 652). 1: before a commit without PAGE_GUARD, a guard bit on a page of the same 16 KB host page that is outside the commit and not committed is cleared "
                        "(PAGE_GUARD means nothing for an uncommitted page; a leftover one turned the whole host page unreadable: Half-Life 2 with its browser died 9 s after the start). "
                        "An experiment; a committed page's guard bit is never touched. Logged as [commit-guard]. Read once per session."},
    # section-view-grow (willfaust/Madeira #632 by Dragooon; Path of Exile 2's LMDB caches, build 625 log KQBXZH).
    "env.MADEIRA_SECTION_VIEW_GROW": {"category": "Memory & JIT pool", "title": "Map a reserve view that is larger than its file", "kind": "bool", "default": "1",
                "sources": ["build/ntdll-unix/virtual_ios.c", "build/wineserver/mapping_ios.c"],
                "note": "On by default. A MEM_RESERVE view of a file section that is longer than the file (LMDB maps its whole map size over a two-page data file: Path of Exile 2's "
                        "Shaders and Pipelines caches failed to open with status c000001f / ERROR_ACCESS_DENIED) is mapped: the file is extended, sparse, to the end of the view and the "
                        "section follows its size. Only a call that used to fail runs this code. 0: Wine's plain refusal. Logged as [section-grow]. Read once per process."},
    "env.MADEIRA_SECTION_VIEW_CAP_GB": {"category": "Memory & JIT pool", "title": "Largest reserve view over a file (GB)", "kind": "int", "default": "16",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "1-48, default 16 (anything else is 16). A reserve view over a file is mapped only up to this size and the program is told the "
                        "smaller size (Path of Exile 2 asks LMDB for 100 GB; the phone has about 58 GB of address space). A database larger than the cap is read past its view: the log warns "
                        "at three quarters. Needs env.MADEIRA_SECTION_VIEW_GROW on. Read once per process."},
    # round 707 (agent M4 S5; S.T.A.L.K.E.R.: Call of Pripyat 13CYSY): read by the patched vkd3d-shader (tools/patch-wine-vkd3d-loop-fallback.py).
    "env.MADEIRA_HLSL_LOOP_FALLBACK": {"category": "Wine libraries", "title": "Write loops of old Direct3D 9 shaders as repeated steps", "kind": "int",
                "default": "0", "sources": ["tools/patch-wine-vkd3d-loop-fallback.py"],
                "note": "Default off (build 708). Wine's shader compiler cannot write a loop whose count it does not know for Shader Model 1 to 3 "
                        "(E5017 ... HLSL_IR_LOOP), and the game stops at that shader. N (8 to 256; 1 means 64): such a loop is written as N guarded "
                        "copies of its body, so up to N passes run and a count above N is cut there. S.T.A.L.K.E.R.'s sun shafts need 40. Shader "
                        "Model 4 and every shader that compiled before are unchanged; more copies cost compile time (256 is very slow). Read once."},
    # round 707 (agent M3 S18; METAL GEAR SOLID V E4QKPA): read by the rebuilt wintrust (tools/patch-wine-wintrust-root-pin.py).
    "env.MADEIRA_CODESIGN_ROOTS": {"category": "Wine libraries", "title": "Trust Windows' code-signing root for this game's signatures", "kind": "bool",
                "default": "0", "sources": ["tools/patch-wine-wintrust-root-pin.py"],
                "note": "Default off (build 708). BCD's root certificates are the web's list, which lacks a root Windows trusts for code signing: "
                        "VeriSign Class 3 Public Primary Certification Authority - G5. 1: a signature check (WinVerifyTrust) whose chain ends in that "
                        "root, pinned by its SHA-256, and whose only fault is the untrusted root, passes; nothing is added to the root store, so "
                        "secure connections never use it. METAL GEAR SOLID V checks its steam_api64.dll this way. Needs the rebuilt 64-bit Wine set "
                        "(env.MADEIRA_WIN64_FRESH = 1) for a 64-bit game. Logged as [wintrust]."},
    # round 707 (agent M4 S7; Half-Life 2 J17QEB, JSJ8EP): round 660's M074, built.
    "env.MADEIRA_GUARD_NEIGHBOUR_PASS": {"category": "Memory & JIT pool", "title": "Let a write beside a guard page through", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 708). A 16 KB host page holds four 4 KB Windows pages, and a guard bit on one of them makes the whole host page "
                        "unreadable. 1: a fault on a committed page with no guard bit of its own, in such a host page, is let through (the guard is the "
                        "neighbour's, which loses its one-time notice) instead of a guard-page violation: Half-Life 2 died 7-9 s after the start, every time. "
                        "A thread stack's guard is not touched. Logged as [guard-neighbour]. Read once per session."},
    "oversize-reserve-min-mb": {"category": "Memory & JIT pool", "title": "Large memory reservations: the smallest one served in part (MB)", "kind": "int", "default": "65536",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default 65536 (64 GB; at least 1024). With oversize-reserve = 1: an unhinted reserve-only request of at least this size is served in "
                        "part. Lower it only for a game whose own reservations of 16 or 32 GB cannot all be placed (Cyberpunk 2077 reserves 16, 64 and "
                        "32 GB; Chromium's 16 and 32 GB pools must stay out, which is why the default is 64 GB). Build 652; read when the session starts."},
    "oversize-reserve-eager": {"category": "Memory & JIT pool", "title": "Large memory reservations: serve them before the map is asked", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 652). With oversize-reserve = 1: a request of at least oversize-reserve-min-mb is served in part first, "
                        "instead of after the map failed to give its full size. For a game whose first big reservations would otherwise take their full "
                        "size from the map and leave the later ones nothing (Cyberpunk 2077: 16 GB placed, 64 GB refused, 32 GB half). A commit past the "
                        "real part fails and is logged ([oversize]). Read when the session starts."},
    "fft-arena-patch": {"category": "Memory & JIT pool", "title": "FINAL FANTASY TACTICS: size the game's memory pool to the real part", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 632). Only for FFT_classic.exe and FFT_enhanced.exe, and only with oversize-reserve = 1 and an oversize-reserve-mb of "
                        "1024 or more. The game's own allocator manages a 64 GB arena and places each thread's 1 GB heap at its top, which no address "
                        "map on this device can hold next to the arena's bottom; 1 sets that one size in the game's memory (the file on disk is not "
                        "changed) to the real part, so the whole arena is real memory. It is applied only when the allocator's start-up code matches "
                        "byte for byte exactly once and the 256 GB reservation does not fit the map; each case is logged as [fft-arena]. Set it in "
                        "the game's own file; read when the game's program is loaded."},
    # madeira-bcd (round 660 M023 W3ALLOC, agent K7R, build 663): a virtual reservation for a 64 GB+ reserve, and the scan for a later arena patch.
    "oversize-reserve-spread": {"category": "Memory & JIT pool", "title": "Large memory reservations: move the 32 GiB reservation",
                "kind": "bool", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "With a live 64 GiB virtual anchor, try to move the real part of a 32 GiB reservation past its earlier overlapping 16 GiB reservation. Keeps the original placement if a replacement cannot be reserved. Intended for a specific Cyberpunk 2077 startup failure."},
    "oversize-reserve-virtual": {"category": "Memory & JIT pool", "title": "Large memory reservations: keep everything else out of the rest", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 663). With oversize-reserve = 1: a reservation of 64 GB or more that the map cannot hold gets its real part at the "
                        "top of the band, ending where the emulator's own memory area begins, so the part the game is told it owns but is not mapped lies in "
                        "that area and above the end of the address map, where nothing of the game can be placed. Without it the real part goes wherever "
                        "it fits and the game's later reservations can land inside the rest (The Witcher 3's DirectX 12 build then handed a block of one "
                        "pool to another pool's allocator and crashed). Needs the 512 GB address map of iOS 27; elsewhere, or when that slot is taken, "
                        "the reservation is served as without this key and the log says why ([oversize] vres). Set it in the game's own file; read when "
                        "the session starts."},
    "oversize-scan": {"category": "Memory & JIT pool", "title": "Diagnostic: find where a game loads the size of its huge reservation", "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 663). Log only. 1: when the game's main program is loaded, every instruction that loads the size in "
                        "oversize-scan-mb as a 64-bit constant is logged with the bytes around it ([oversize-scan]), and every copy of that size in "
                        "the program's data. The input for a later fix that sizes the game's own memory pool to what BCD can give (as fft-arena-patch "
                        "does for FINAL FANTASY TACTICS). Nothing is changed. Read when the program is loaded."},
    "oversize-scan-mb": {"category": "Memory & JIT pool", "title": "Diagnostic: the reservation size oversize-scan looks for (MB)", "kind": "int", "default": "65536",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default 65536 (64 GB, The Witcher 3's arena). With oversize-scan = 1: the size, in MB, whose 64-bit constant is looked for. "
                        "Read when the program is loaded."},
    # ajan65 (upstream port 2026-11-05, item 10): kill switches for two behaviours BCD took without one (upstream Madeira v0.2.0, #516).
    "env.MADEIRA_CREATE_VIEW_REFUSE": {"category": "Memory & JIT pool", "kind": "bool", "default": "1", "title": "Refuse a new memory view that overlaps a live one",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "On unless set to 0 (build 591). When a program asks for memory that overlaps a view Wine still holds (not one of its own "
                        "system views), the request is refused with STATUS_CONFLICTING_ADDRESSES and a \"[create-view]\" line names both views, "
                        "which every caller handles. 0: Wine's own assertion again, which ends the whole process (Fallout 4 died that way before "
                        "build 591); only to prove or rule out this change on a device. Read once, when the session starts."},
    "env.MADEIRA_ILONLY_WOW64": {"category": "Wine core (ntdll)", "kind": "bool", "default": "1", "title": "Run AnyCPU .NET programs as 32-bit (WoW64)",
                "sources": ["build/wineserver/mapping_ios.c"],
                "note": "On unless set to 0 (build 579). A .NET program built for \"Any CPU\" that has a 32-bit header is run as a 32-bit program "
                        "with Wine Mono, because the 64-bit Windows set has no .NET host and the program stopped with c000007b "
                        "(The Dishwasher: Vampire Smile). 0: such a program is run as a native 64-bit one as before build 579; only to prove "
                        "or rule out this change for a .NET game. Read from bcd.cfg when the session's server starts."},
    "env.MADEIRA_KUSER_KEEP_REGS": {"category": "Wine core (ntdll)", "kind": "bool", "default": "0", "title": "Leave registers that only look like KUSER pointers alone",
                "note": "Default off. 1: after BCD emulated a program's read of KUSER_SHARED_DATA (0x7ffe0000), it no longer rewrites the other registers that hold a value in that range to the "
                        "real address. Off, it does, which makes the next read through those registers direct; on, a program that keeps a constant like 0x7ffe0283 in a register gets it back as it was "
                        "(The Adventures of Elliot). Set it in the game's own file; read at session start."},
    "env.MADEIRA_AUDIO_IO_MS": {"category": "Windows, display & input", "kind": "int", "default": "0", "title": "Audio: IO buffer the app asks iOS for (ms)",
                "note": "Default 0: the system's slice (about 21 ms), and from build 652 an automatic request: when a stream's queue stays shorter than one render pass for 20 s (the game keeps "
                        "two 10 ms periods queued, iOS takes 21 ms at a time: the sound runs slow with a gap in every pass; [ios_audio] ml2300 in the log), BCD asks the audio session for a 5 ms IO "
                        "buffer once. N (1 to 100, 5 is the usual): the app asks the audio session for an N ms IO buffer at the start, and the audio driver then reports an engine "
                        "period of at least two slices. For a game that keeps only one 10 ms period queued (a Godot 4 game): with the default its audio is choppy and slow. Costs more render "
                        "callbacks. Any value of this key in the game's own file, 0 included, switches the automatic request off for that game. Set it in the game's own file; read at session start."},
    "env.MADEIRA_AUDIO_PERIOD_MS": {"category": "Windows, display & input", "kind": "int", "default": "0", "title": "Audio: engine period the driver reports (ms)",
                "note": "Default 0: 10 ms, or twice the slice env.MADEIRA_AUDIO_IO_MS was granted when that is set. 1 to 200 sets the shared-mode engine period outright; 10 is the old value. "
                        "Set it in the game's own file; read at session start."},
    "env.MADEIRA_THREAD_QOS": {"category": "Exceptions & threads", "kind": "text", "default": "", "title": "QoS class per guest thread, by its name",
                "note": "Default off. pattern=class;pattern=class: a thread whose name (SetThreadDescription) matches a pattern runs at that QoS class. First match wins; * and ? are wildcards; classes: "
                        "user-interactive, user-initiated, default, utility, background. Unnamed and unmatched threads stay user-interactive, and eco still overrides everything. For a game whose worker "
                        "pools take the performance cores from its main thread (Dark Souls III: GXWorker*=user-initiated;FD4JobWorker*=utility). From build 663 a pattern "
                        "exe:<program> names a Windows program instead (its file name, letter case aside): every thread of it runs at that class unless a "
                        "thread-name rule matches the thread, e.g. exe:Launcher.exe=utility;exe:SocialClubHelper.exe=utility keeps Rockstar's launcher and its "
                        "Social Club helper off the performance cores beside RDR2 or GTA V. Set it in the game's own file; read at session start."},
    "env.DXMT_CENSUS_THROTTLE": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "1", "title": "Throttle DXMT's memory census",
                "note": "On for every session (BCD sets it): DXMT's memory census writes one [mem-census] report every 10 s instead of four to nine a second in a 64-bit game; a memory warning and the "
                        "first report of the process are always written. 0 restores the old cadence."},
    # build 632 (upstream dxmt 1f617cd = willfaust/dxmt#54; ajan66): read by libwinemetal (dxmt/src/winemetal/unix/winemetal_unix.c)
    "env.MADEIRA_FRAMEGEN_ONE_LAYER": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "1",
                "title": "Frame generation follows only the game's window",
                "note": "On (build 632 and later) whenever Frame generation is on: it follows the largest window that is presenting, and the "
                        "frames of any other window (the Rockstar launcher's, a browser helper's) are shown as they are and no longer rebuild "
                        "the frame interpolator on every frame. A window that has not presented for 2 seconds gives the binding up. 0 follows "
                        "every window again (the old behaviour, which stopped GTA V and Red Dead Redemption 2 with a graphics-driver error "
                        "within a minute). Only read when env.MADEIRA_FRAMEGEN is on.",
                "sources": ["dxmt/src/winemetal/unix/winemetal_unix.c"]},
    # Porthole port, item 11: the end-of-session [benchmark] line (app/Madeira/BCDPerfTraceCore.swift, BCDPerfTraceLive.swift).
    "benchmark-line": {"category": "Debugging", "kind": "bool", "default": "0",
                       "title": "A [benchmark] line at the end of each session",
                       "sources": ["app/Madeira/BCDPerfTraceLive.swift"],
                       "note": "Default off; bcd.cfg or a game's own line. 1: BCD reads the frame rate, the memory, the swap, the JIT pool and the "
                               "heat once a second while the game runs (without the performance trace's file) and writes one line when the "
                               "session ends: the build, the average and the slowest 1 % and 5 % of the seconds with frames, the slowest "
                               "second, the worst frame, the most memory used and the least left, the swap and JIT peaks, the heat and the "
                               "graphics switches in force (present-fx, frame generation, Lossless Scaling, Apple frame interpolation, "
                               "upscaling, the Direct3D 11 source build, the FEX call return experiment). For comparing builds and switches."},
    # Porthole port, item 8: a game that never asks for a controller (app/Madeira/BCDPadAuto.swift, BCDPadAutoLive.swift,
    # Winios/WiniosGamepad.c).
    "pad-auto": {"category": "Controllers", "kind": "bool", "default": "0",
                "title": "Controller as keys when the game has no controller support (experimental)",
                "sources": ["app/Madeira/BCDPadAutoLive.swift"],
                "note": "Default off; a game's own line. 1: the engine counts how often the game asks for a controller (XInput). When it "
                        "has not asked 25 seconds after its start and a controller is connected, the controller works as keyboard and "
                        "mouse (the keyboard-and-mouse mode with its bindings), and is a controller again the moment the game asks; a "
                        "game whose last run never asked starts that way. It stands down when a Controller mode or another Controller "
                        "API than XInput is chosen for the game, and never changes those settings. With the on-screen Xbox layout "
                        "showing and no controller connected, a line over the game suggests the keyboard layout once per game after "
                        "20 seconds. [pad-auto] lines in the log."},
    # Porthole port, item 6: a slow external drive is written with fewer writers (app/Madeira/BCDDriveSpeed.swift,
    # SwiftSteam/Content/DepotDownloader.swift).
    "drive-gentle-writes": {"category": "App & front end", "kind": "bool", "default": "0",
                "title": "Write downloads to a slow drive gently",
                "sources": ["app/Madeira/MadeiraApp.swift"],
                "note": "Default off. 1: before a Steam download to a folder that is not on the device's own storage, 8 MB are "
                        "written to that drive once (per drive and app run); when that comes in under 40 MB/s, a thumb drive, the "
                        "download keeps 4 chunks in flight instead of 8 (or 16 from a PC on the network), in order, so the drive "
                        "is not made to jump between many files. A [drive] line in the log says what was measured. Faster drives "
                        "and the device itself are written as before."},
    # TV mode (2026-11-26, a player's request): app/Madeira/BCDTVOutput.swift and BCDTVOutputLive.swift.
    "tv-output": {"category": "App & front end", "kind": "choice", "default": "",
                "title": "External display or TV (AirPlay or cable)",
                "sources": ["app/Madeira/BCDTVOutputLive.swift"],
                "choices": [("", "The game alone on the TV"), ("mirror", "Mirror the device")],
                "note": "Default: while a game is shown, an external display (AirPlay to a TV, or a cable) shows the game alone, "
                        "filling it in the game's own shape with the Aspect & scaling choice, and the touch controls, the HUD and "
                        "BCD's menus stay on the device; touches on the device move the pointer like a trackpad. Between games "
                        "iOS mirrors the device. mirror: iOS mirrors the device all the time, as before. Read when the display "
                        "connects. [tv] lines in the log."},
    # X-Plane 12 at its lowest graphics settings (2026-11-22, build 701): app/Madeira/XPlaneGraphics.swift, read in
    # ContentView.launchLibraryEntry from the game's own settings.
    "xplane-graphics": {"category": "Graphics", "kind": "choice", "default": "",
                "title": "X-Plane 12 graphics defaults",
                "sources": ["app/Madeira/XPlaneGraphics.swift", "app/Madeira/ContentView.swift"],
                "choices": [("", "X-Plane's own"), ("lowest", "Lowest")],
                "note": "For X-Plane 12 only. lowest: before the game starts BCD sets the default of every graphics setting in "
                        "X-Plane's Resources/settings.txt to its lowest value (3-d detail, trees, drawing range, clouds, shadows, "
                        "textures, anti-aliasing, FSR, SSAO, parked aircraft, boats, anisotropic filtering), for every config but "
                        "X-Plane's safe mode; nothing else in the file changes. X-Plane keeps what the player saves in X-Plane.prf, "
                        "which it reads over these defaults, so a choice made in X-Plane still wins. The file as X-Plane shipped it "
                        "is kept as settings.txt.bcd-original and is put back when the line is taken out. For a device whose memory "
                        "or address space runs out at X-Plane's defaults (\"X-Plane is totally out of memory\", \"Failed to allocate "
                        "a GPU buffer\"). Logged as [xplane-graphics]. Read when the game starts."},
    # Porthole port, item 5: scheduler hints for a running game and the watch on the fast cores' clock, an experiment
    # (app/Madeira/BCDSchedHints.swift, BCDSchedHintsLive.swift, BCDSchedHints.m).
    "sched-hints": {"category": "App & front end", "kind": "choice", "default": "",
                "title": "Tell iOS a game is running (experimental)",
                "sources": ["app/Madeira/BCDSchedHintsLive.swift"],
                "choices": [("", "Off"), ("watch", "Log only"), ("1", "On")],
                "note": "Default off. 1: while a game runs BCD asks iOS to treat it as the person's foreground work: an activity of the "
                        "user-initiated, latency-critical kind, and the kernel's first latency and throughput tiers for the process "
                        "(put back when the game ends). A request only: iOS may ignore it. With 1 or watch the fast cores' clock is "
                        "watched once a second: [clamp] lines say when they run at 1.3 GHz or below under load for three seconds (iOS "
                        "is holding them back) and when they run free again; watch gives no hint, for comparing. [sched] lines say "
                        "what the kernel answered. A game's own line comes first. Read when the game starts."},
    # Porthole port, item 3: Apple's VideoToolbox frame interpolation as a frame generator, an experiment (app/Madeira/BCDVTInterp.swift,
    # BCDVTInterpLive.swift; tools/patch-winemetal-vt-interp.py).
    "vt-interpolation": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "choice", "default": "",
                "title": "Apple frame interpolation (experimental)",
                "sources": ["app/Madeira/BCDVTInterpLive.swift"],
                "choices": [("", "Off"), ("1", "One frame between two"), ("3", "Up to three")],
                "note": "Default off. An experiment, iOS 26 and later, Direct3D 9 to 12: 1 or 3 makes iOS's own video frame interpolation "
                        "(VideoToolbox) add that many pictures between every two frames the game draws, from the two pictures alone. "
                        "Only a game's own line counts, and the game also needs env.MADEIRA_PRESENT_FX = 1 (the game's page sets both); "
                        "with Lossless Scaling frame generation in the session it stays off. The session then runs with "
                        "MADEIRA_VT_INTERP, MetalFX frame generation is off, and a frame-rate limit holds the game's own frames with "
                        "the extra ones on top. Whether a device takes the game's resolution and how long a pair takes is what the "
                        "test in Settings (Graphics, Experimental) reports; [vt-interp] lines in the log. The in-game menu (Display) "
                        "switches it off and on while the game runs. From build 703 a Vulkan game on KosmicKrisp (vulkan = kosmickrisp) "
                        "gets the pictures from the driver's own present instead (BCD's playport patch 0036), without "
                        "env.MADEIRA_PRESENT_FX; there too it stays off while Lossless Scaling frame generation is on (from build "
                        "706 Lossless Scaling reaches a Vulkan game on KosmicKrisp); [vt-interp] "
                        "kosmickrisp lines in the log. Read when the game starts."},
    "env.MADEIRA_VK_FPS_CAP": {"category": "Graphics", "kind": "bool", "default": "1",
                "title": "The frame-rate limit holds Vulkan presents",
                "sources": ["build/win32u-unix/vulkan_ios.c", "tools/patch-wine-vulkan-fps-cap.py"],
                "note": "On by default (build 703). The app's frame-rate limit (60, 40 or 30 FPS) holds a Windows Vulkan game's presents "
                        "(MoltenVK and KosmicKrisp) in Wine's win32u, right before the host's present, as winemetal holds a DirectX "
                        "game's: the presenting thread waits for the limit's next deadline; a game slower than the limit never waits. "
                        "Before build 703 a Vulkan game ran at the screen's own rate whatever the limit said (X-Plane 12's menu at 120 "
                        "with the limit at 60). 0 turns it off. Logged once as [winios-vk] the frame-rate limit holds Vulkan presents. "
                        "Read once per session."},
    "env.MADEIRA_VT_INTERP": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "text", "default": "",
                "title": "", "sources": ["tools/patch-winemetal-vt-interp.py"],
                "note": "Set by the app for a session of a game with vt-interpolation (1 or 3): winemetal hands the frames of one "
                        "layer to a worker thread that lets VideoToolbox make the pictures between them. Without it, or without "
                        "MADEIRA_PRESENT_FX = 1, nothing of that code runs. Not for typing."},
    # Porthole port, item 1: Lossless Scaling frame generation (app/Madeira/BCDLossless.swift, BCDLosslessLive.swift; tools/patch-dxmt-lsfg.py).
    "lossless-scaling": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "choice", "default": "",
                "title": "Lossless Scaling frame generation (experimental)",
                "sources": ["app/Madeira/BCDLosslessLive.swift"],
                "choices": [("", "Off"), ("1", "2x (one frame added)"), ("2", "3x (two added)"), ("3", "4x (three added)")],
                "note": "Default off. 1 to 3: the person's own copy of Lossless Scaling (Steam app 993090) makes that many pictures "
                        "between every two frames the game draws: in DXMT's Direct3D 11 swap chain, for a Vulkan game on KosmicKrisp (vulkan = kosmickrisp, build 706: its shaders are translated to Metal on the device when the game starts, and the Vulkan frame-rate limit holds the game's own frames) in the driver's present, and for a Direct3D 12 game through a bridge in d3d11-src.dll (madeira_d3d12.dll copies each picture over and presents the generated ones); for a Vulkan game with vulkan = kosmickrisp in KosmicKrisp's own present (build 706: the shaders are translated to Metal on this device when the game starts; Apple frame interpolation then stays off for it). It has to be set up first in Settings "
                        "(Graphics, Lossless Scaling): BCD checks the purchase with Steam, downloads the program with the person's "
                        "account and keeps its Lossless.dll sealed on the device; nothing of it is in BCD. While a game with this line "
                        "runs, the frame generation's compiled shaders are in the prefix (C:\\ProgramData\\BCD\\lsfg.bin) and are "
                        "removed when the session ends; the game runs with env.MADEIRA_D3D11_SRC = 1, MetalFX frame generation is off "
                        "and the frame-rate limit counts every frame shown. The in-game menu (Display) switches it while the game "
                        "runs. Usually set per game in Game details > Display; read when the game starts."},
    "lossless-flow": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "text", "default": "",
                "title": "Lossless Scaling: motion search divisor", "sources": ["app/Madeira/BCDLosslessLive.swift"],
                "note": "Default 1. 1 to 4: the motion search of Lossless Scaling's frame generation works on the picture's size "
                        "divided by this (2 = half the size: cheaper, a little less exact). The in-game menu writes it (Motion search "
                        "detail). Only read with lossless-scaling."},
    "lossless-quality": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Lossless Scaling: quality passes", "sources": ["app/Madeira/BCDLosslessLive.swift"],
                "note": "Default off: the lighter (performance) pass layout, with fewer and smaller intermediate pictures. 1: the "
                        "quality layout, which costs clearly more GPU time. The in-game menu writes it (Lighter passes). Only read "
                        "with lossless-scaling."},
    "env.MADEIRA_LSFG_CTL": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "text", "default": "",
                "title": "", "sources": ["tools/patch-dxmt-lsfg.py"],
                "note": "Set by the app for a session of a game with lossless-scaling: the control file of Lossless Scaling's frame "
                        "generation inside the prefix (C:\\ProgramData\\BCD\\lsfg.ctl), which the in-game menu rewrites and DXMT "
                        "reads twice a second. Without it the frame generation code does nothing. Not for typing."},
    "env.MADEIRA_LSFG_SHADERS": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "text", "default": "",
                "title": "", "sources": ["tools/patch-dxmt-lsfg.py"],
                "note": "Set by the app with env.MADEIRA_LSFG_CTL: the file the frame generation's compiled shaders are in for the "
                        "length of the session (C:\\ProgramData\\BCD\\lsfg.bin). Not for typing."},
    "env.MADEIRA_LSFG_ANY_PROCESS": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Lossless Scaling: frame generation for launchers and helpers too", "sources": ["tools/patch-dxmt-lsfg.py"],
                "note": "Default off: a program whose name marks it as a launcher, a helper, a service or an installer (Rockstar's "
                        "launcher, Steam, browser helpers) gets no generated frames, and neither does a window under 640x360. 1 lifts "
                        "the name test. Only read with lossless-scaling."},
    # Porthole port, item 2 (tools/patch-winemetal-framegen-live.py): read by libwinemetal once per session.
    "env.MADEIRA_PRESENT_FX": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Live upscaling and frame generation (experimental)",
                "sources": ["tools/patch-winemetal-framegen-live.py", "tools/patch-winemetal-present-fx.py"],
                "note": "Default off. 1: the presenter itself enlarges the picture (metalfx-upscale: a factor, or fit for the screen's "
                        "size) from a picture of the game's size, for Direct3D 9 to 12 alike, so MetalFX upscaling can be switched from "
                        "the in-game menu while the game runs, and frame generation works on the picture before it is enlarged. Frame "
                        "generation (env.MADEIRA_FRAMEGEN) is switched on and off from the in-game menu too, "
                        "and it gets three defaults of its own: it never waits for its extra screen buffer "
                        "(env.MADEIRA_FRAMEGEN_GATE), it pauses while the GPU is full (env.MADEIRA_FRAMEGEN_GPU_GUARD = 95) and a frame "
                        "counts as a stall only above 160 ms (env.MADEIRA_FRAMEGEN_STALL_MS), so games at 10 to 15 FPS are served. "
                        "The screen is held at its top rate while frames are generated. Off: frame generation is as before and is "
                        "read when the game starts. A game's own page has the switch (Display); Settings has it for every game. "
                        "Needs iOS 26; read at session start."},
    "env.MADEIRA_PFX_UPSCALE": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "text", "default": "",
                "title": "", "sources": ["tools/patch-winemetal-present-fx.py"],
                "note": "Set by the app when a session with env.MADEIRA_PRESENT_FX = 1 starts: the game's metalfx-upscale choice for the "
                        "presenter (off, fit, or a factor from 1.1 to 2). Not for typing: choose MetalFX upscaling on the game's page."},
    "env.MADEIRA_FRAMEGEN_GATE": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Frame generation never waits for a screen buffer",
                "sources": ["tools/patch-winemetal-framegen-live.py"],
                "note": "Default off, on with env.MADEIRA_PRESENT_FX = 1. 1: frames presented and not yet on the screen are counted, "
                        "and a frame whose extra screen buffer is not free goes out as it is instead of waiting for one (the wait held "
                        "slow games at 20 FPS); a game the screen cannot show twice per frame (frame time under 1.9 screen refreshes) "
                        "gets no extra frames. 0 with env.MADEIRA_PRESENT_FX keeps the old wait. Only read when frame generation is "
                        "on; read at session start."},
    "env.MADEIRA_FRAMEGEN_GPU_GUARD": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "int", "default": "0",
                "title": "Frame generation pauses when the GPU is this busy (%)",
                "sources": ["tools/patch-winemetal-framegen-live.py"],
                "note": "Default 0 (off), 95 with env.MADEIRA_PRESENT_FX = 1. 50 to 100 (1 means 95): while the GPU is busy that share of "
                        "the time for three seconds with frames being generated, generation pauses for at least 10 seconds and the "
                        "game's own frames are shown as they are; it comes back when the GPU has room for what the generated frames "
                        "took, and a pause that follows a resume within 30 seconds lasts twice as long (up to 5 minutes). 0 turns it "
                        "off; the in-game menu has the switch (Display, Pause when the GPU is full). Only read when frame generation "
                        "is on."},
    "env.MADEIRA_FRAMEGEN_STALL_MS": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "int", "default": "0",
                "title": "Frame generation: a frame longer than this is a stall (ms)",
                "sources": ["tools/patch-winemetal-framegen-live.py"],
                "note": "Default 0: 66 ms, or 160 ms with env.MADEIRA_PRESENT_FX = 1. A game frame longer than this drops frame "
                        "generation's history, so nothing is generated across it. 66 ms shut out every game below 15 FPS. 34 to 500. "
                        "Only read when frame generation is on; read at session start."},
    # build 632 (dxmt 880241a + 4842a04 by Ixion, ajan66): read by DXMT's Direct3D 9 frontend (dxmt/src/d3d9/d3d9_buffer.cpp)
    "env.MADEIRA_D3D9_DIRECT_MAP": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 9, 64-bit games: lock dynamic buffers in place",
                "note": "Default off. 1: a 64-bit Direct3D 9 game (the d3d9-dxmt.dll route, env.MADEIRA_D3D9_X64 = dxmt) that locks a "
                        "dynamic vertex or index buffer gets the memory the GPU reads instead of a copy, so the per-draw copy of the whole "
                        "buffer goes away (Team Fortress 2's timedemo ran 42.8 and 83.7 fps without and with it on an iPhone 15 Pro Max). "
                        "Opt-in: a game that writes outside what it locked, or after Unlock, reaches the draw as on Windows. 32-bit "
                        "games keep the copy whatever this says. Set it in the game's own file; read at session start. "
                        "Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/d3d9/d3d9_buffer.cpp"]},
    # upstream merge 2026-11-14 (dxmt fork commits of willfaust/dxmt ios-port and codex/dxmt-consolidation): every one off by default
    "env.DXMT_CMDLIST_KEEP_BLOCK": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 11: a recycled command list keeps its first block",
                "note": "Default off. 1: a deferred context's command list keeps its first 2 MB block, emptied, when it is recycled, "
                        "instead of freeing every block and allocating one again for the next recording (Dark Souls III records on "
                        "its worker threads and does that about 960 times a second; on a 64-bit game each free also makes FEX "
                        "invalidate the range on every thread). The 32-bit d3d11.dll, and a 64-bit game with env.MADEIRA_D3D11_SRC = 1. "
                        "Set it in the game's own file; read once. Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/d3d11/d3d11_context_impl.cpp"]},
    "env.DXMT_DYN_KEEP": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "int", "default": "0",
                "title": "Direct3D 9/10/11: retired names kept per dynamic buffer",
                "note": "Default 0 (off: at most 64 retired names per dynamic buffer, as before). N (65 to 65536): a dynamic buffer keeps "
                        "up to max(64, min(N, DXMT_DYN_KEEP_KB * 1024 / its size)) retired Metal buffers for reuse, so a game that renames a "
                        "constant buffer on every draw stops creating and releasing thousands of them a frame (Dark Souls III: "
                        "15-30 thousand a second). More memory is held per buffer. It is in DXMT's core, so it acts in the 32-bit DLLs "
                        "(Direct3D 9, 10 and 11), in the 64-bit Direct3D 9 route (d3d9-dxmt.dll) and in a 64-bit Direct3D 11 game with "
                        "env.MADEIRA_D3D11_SRC = 1; never in upstream's own 64-bit d3d11.dll. Set it in the game's own file; read once. "
                        "Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/dxmt/dxmt_dynamic.cpp"]},
    "env.DXMT_DYN_KEEP_KB": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "int", "default": "4096",
                "title": "Direct3D 9/10/11: memory bound of the kept retired names (KB per buffer)",
                "note": "Default 4096 (64 to 65536). Only with env.DXMT_DYN_KEEP: a dynamic buffer keeps retired names only up to this "
                        "many kilobytes in total, so large buffers still keep 64. The same binaries as env.DXMT_DYN_KEEP.",
                "sources": ["dxmt/src/dxmt/dxmt_dynamic.cpp"]},
    "env.DXMT_D9_LATE_READBACK": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 9: tiny render-target readbacks one frame late",
                "note": "Default off. 1: GetRenderTargetData on a render target of at most 64 pixels (4096 bytes), such as a 1x1 "
                        "exposure sample a game reads back every frame, stops waiting for the GPU after three calls: the copy is "
                        "posted and the previous finished result is returned. The value the game reads is one frame old. "
                        "At most 8 destination surfaces of a process get this, and a surface that was destroyed keeps its place (after "
                        "8, later surfaces are read back the slow way); an entry left by an earlier device starts again. "
                        "Set it in the game's own file; read once. Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/d3d9/d3d9_device.cpp"]},
    "env.MADEIRA_DXGI_VK_SWAPCHAIN": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "1",
                "title": "DXGI swap chains for a Direct3D 12 device that presents through Vulkan",
                "note": "Default on. A Direct3D 12 command queue that is not DXMT's and offers vkd3d-proton's swap chain factory gets "
                        "its swap chain through that factory (windowed only). Before, CreateSwapChain failed for such a device with "
                        "\"Unsupported device type\", and 0 restores that. BCD's own Direct3D 12 never takes this path. The 32-bit "
                        "dxgi.dll, and a 64-bit game with env.MADEIRA_DXGI_SRC = 1.",
                "sources": ["dxmt/src/dxgi/dxgi_swapchain_vk.cpp"]},
    "env.MADEIRA_D3D11_LOCAL_SHARE": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 11: shared texture handles inside the process",
                "note": "Default off. 1: a texture made without a shared flag answers GetSharedHandle with a handle that "
                        "OpenSharedResource resolves inside the process (on another device: a second texture over the same Metal "
                        "texture), where Windows answers NULL. Unity's video output opens its render textures on the video device "
                        "that way (upstream: Hollow Knight's cinematics stayed black without it). The 32-bit d3d11.dll, and a 64-bit "
                        "game with env.MADEIRA_D3D11_SRC = 1. Set it in the game's own file; read once. Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/d3d11/d3d11_texture_device.cpp"]},
    "env.DXMT_TYPELESS_COMPRESSION": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 11: lossless compression kept on colour typeless textures",
                "note": "Default off. 1: a colour TYPELESS texture (Unity makes its render textures that way) is created without "
                        "Metal's pixelFormatView usage, which turns Apple's lossless framebuffer compression off; depth, stencil and "
                        "block-compressed formats keep the usage. A view that changes such a texture's component layout is reported "
                        "([pfv-view], the first 32). env.DXMT_TYPELESS_PFV = 1 puts the usage back on every typeless format. The 32-bit "
                        "d3d11.dll, and a 64-bit game with env.MADEIRA_D3D11_SRC = 1. Set it in the game's own file; read once. "
                        "Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/d3d11/d3d11_resource_helper.cpp", "dxmt/src/dxmt/dxmt_texture.cpp"]},
    "env.DXMT_TYPELESS_PFV": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 11: pixelFormatView on every typeless texture",
                "note": "Default off. Only with env.DXMT_TYPELESS_COMPRESSION = 1: 1 puts Metal's pixelFormatView usage back on "
                        "every typeless format (the behaviour without either key).",
                "sources": ["dxmt/src/d3d11/d3d11_resource_helper.cpp"]},
    "env.MADEIRA_D3D9_FORCE_MT": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 9: keep multithreaded device locking",
                "note": "Default off (build 1006, Grim Dawn WBK361). 1: keeps D3DCREATE_MULTITHREADED enabled when creating "
                        "the DXMT Direct3D 9 device (both d3d9_device.cpp and d3d9_native_glue.cpp) so a multithreaded game "
                        "cannot race m_pendingDraws. Off: stock native-bridge behavior.",
                "sources": ["tools/patch-dxmt-d9-batch-safety.py"]},
    # Upstream Madeira #575 (125hz; dxmt e82c8646 + 3d62913b), opt-in in BCD (dxmt fork 121e8552): build 660.
    "env.MADEIRA_D3D9_LUMINANCE_RT": {"category": "Direct3D 9/10/11 (DXMT)", "kind": "bool", "default": "0",
                "title": "Direct3D 9: luminance render targets",
                "note": "Default off. 1: DXMT's Direct3D 9 lets a game render into D3DFMT_L8, A8L8 and L16 textures and surfaces "
                        "(stored as R8Unorm, RG8Unorm and R16Unorm; a pixel shader's red, or red and green for A8L8, is what lands in "
                        "them), and CheckDeviceFormat says so. A program or a mod that builds one-channel targets (an anti-aliasing mod "
                        "loaded into a 32-bit game, build 634) asked for L8 targets, the log said \"CreateTexture: format 50 not "
                        "render-target-capable\" and the game stopped there; auto-tune names this line when the log says it. Off, such a "
                        "request is refused as before, so a game that probes L8 and takes its fallback is not changed. StretchRect "
                        "conversions never include the three formats. 32-bit games and the 64-bit d3d9-dxmt.dll route; read once per "
                        "session. No list row sets it. Not tried on a device in BCD yet.",
                "sources": ["dxmt/src/d3d9/d3d9_format.cpp", "dxmt/src/d3d9/d3d9_interface.cpp"]},
    "env.MADEIRA_RESTORE_BORN_MINIMIZED_LATE": {"category": "Windows, display & input", "kind": "bool", "default": "0", "title": "Restore a window shown minimized after the starting screen",
                "note": "Default off. 1: after a BCD Dock start's starting screen has found the game's window, a window the game shows minimized for the first time is still restored (once), "
                        "until the session ends; a game whose main window comes up minimized behind its splash screen then no longer sits there. Off, the restore ends with the starting screen. "
                        "Set it in the game's own file; read at session start."},
    "env.MADEIRA_PASTE_SHORTCUT": {"category": "Windows, display & input", "kind": "bool", "default": "0", "title": "Command-V pastes the clipboard as typed text",
                "note": "Default off. 1: Command-V on a hardware keyboard types the iPad's clipboard text into the program (the keyboard bar's Paste button works without it). It makes the Command key "
                        "wait for its partner key before the program sees it, so a Command tap or another Command chord reaches Windows a moment later. Set it in the game's own file; read at session start."},
    "env.MADEIRA_FORCE_CONSOLE": {"category": "Wine core (ntdll)", "kind": "bool", "default": "0", "title": "Build a console for a program with pipes on its standard handles",
                "note": "Default off. 1: a program whose standard input and output are pipes (env.MADEIRA_STDIN_PIPE, env.MADEIRA_STDOUT_PIPE) gets Wine's console host anyway, as it would on a "
                        "terminal. Documents/bcd-console.txt sets it. Unproven in a 64-bit session."},
    # Read by SteamLanguage (SwiftSteam/Library/SteamAppInfo.swift), which no call pattern below finds; the choices are
    # SteamLanguage.all (tests/host/check-steam-language.py compares the two lists).
    "env.MADEIRA_STEAM_LANGUAGE": {"category": "Steam & Dock", "title": "Steam game language", "kind": "choice", "default": "",
                "note": "The language BCD downloads Steam games in, and the one it tells the game to start in. Unset: English, as BCD always did. "
                        "Device language follows this device's language. A game without the chosen language gets English. A game's page can pick "
                        "its own (Options, Steam). It applies to downloads, updates and repairs made from now on; an installed game keeps its language.",
                "sources": ["app/Madeira/SwiftSteam/Library/SteamAppInfo.swift"],
                "choices": [("", "English (default)"), ("device", "Device language"), ("arabic", "العربية"), ("bulgarian", "Български"),
                            ("schinese", "简体中文"), ("tchinese", "繁體中文"), ("czech", "Čeština"), ("danish", "Dansk"),
                            ("dutch", "Nederlands"), ("finnish", "Suomi"), ("french", "Français"), ("german", "Deutsch"),
                            ("greek", "Ελληνικά"), ("hungarian", "Magyar"), ("indonesian", "Bahasa Indonesia"), ("italian", "Italiano"),
                            ("japanese", "日本語"), ("koreana", "한국어"), ("norwegian", "Norsk"), ("polish", "Polski"),
                            ("portuguese", "Português"), ("brazilian", "Português (Brasil)"), ("romanian", "Română"),
                            ("russian", "Русский"), ("spanish", "Español (España)"), ("latam", "Español (Latinoamérica)"),
                            ("swedish", "Svenska"), ("thai", "ไทย"), ("turkish", "Türkçe"), ("ukrainian", "Українська"),
                            ("vietnamese", "Tiếng Việt")]},
    "env.MADEIRA_FASTSYNC": {"category": "Synchronisation", "title": "Fastsync (in-process sync, default)", "kind": "choice",
                "note": "Fastsync is the default engine: with neither this nor inproc-sync set, the app exports auto. Settings › Memory & performance › Thread sync › Fastsync (standard) removes both keys. Never runs while madsync is on. auto arms the fast wake path on heavy event traffic, 1 from the start, cells only answers polls, 0 is off.",
                "choices": [("", "Default (auto)"), ("auto", "Auto"), ("1", "On"), ("cells", "Poll answers only"), ("0", "Off")]},
    # Read by winemetal (the DXGI budget) and, for the opt-in D3DKMT adapter, by
    # build/win32u-unix/d3dkmt_ios.c; keep the DXMT category and note.
    "vram-mb": {"title": "Video memory budget (MB)", "category": "Direct3D 9/10/11 (DXMT)",
                "note": "ml1095: bcd.cfg vram-mb = N. The video memory the game is told about; on a phone with 4 GB leave it at its default."},
    "pool": { "category": "Memory & JIT pool","title": "JIT pool size (MB)",
                "note": "The JIT pool size in MB (256 to 1152) for every launch; wins over the size the launch would pick. With pool-above-window = 1 a pool line in the game's own file counts too and wins. "
                        "On a phone with 4 GB (a memory limit of about 2.3 GB) keep it at 640 or less: the JIT pool counts against the memory limit."},
    "pool-above-window": {"category": "Memory & JIT pool", "title": "Pool above a widened executable window", "kind": "bool", "default": "0",
                "note": "Default off. 1, in the game's own file: (a) a pool line in the game's file sets its pool size, to fit a free run above its executable window; "
                        "(b) with pool-split, the pool takes two runs above the window when together they are larger than the single run it would get, also when that run lies above the window "
                        "in the higher of two (The Adventures of Elliot: 240 + 288 MB instead of 288 MB), and a run of 128 MB or more can be the first. Meant for a game with a large "
                        "fixed-address program (exe-window-mb). Read at launch."},
    "exe-window-auto": {"category": "Memory & JIT pool", "title": "Measure the executable window from the game's folder", "kind": "bool", "default": "1",
                "note": "On by default (build 680). Every launch (BCD Dock and library) reads the headers of the programs in the game's folder, and the largest "
                        "fixed-address one (relocations stripped, based at 0x140000000) sets the executable window, in 16 MB steps, as exe-window-mb would. An exe-window-mb "
                        "of the game's own wins. 0, in the game's own file or bcd.cfg: the window is 128 MB or what exe-window-mb says. Read at launch."},
    "totalphys": { "category": "Memory & JIT pool","title": "Reported physical memory (MB)"},
    "totalphys-cap": {"category": "Memory & JIT pool", "kind": "int", "title": "Reported physical memory: upper limit (MB)",
                "note": "Unset: Windows programs are told the memory BCD may use (the jetsam limit). N: a larger report is cut to N MB, "
                        "a smaller one stays. Red Dead Redemption 2 reserves 7/8 of what it is told in one block: on a 16 GB iPad "
                        "(15,389 MB) that is 28 GB of address space no map here can place, at 8191 MB it is the 8960 MB its list keeps "
                        "free. Unlike totalphys it never raises the report. Read when a program first asks (build 631)."},
    "eco": { "note": 'Runs guest threads at a lower iOS QoS class so the system favours efficiency and saves power; can cost speed. Class chosen by eco-qos.',"title": "Eco scheduling"},
    "eco-qos": {"title": "Eco QoS class", "kind": "choice", "note": "The QoS class guest threads run at while eco is on.",
                "choices": [("", "Utility (default)"), ("background", "Background"), ("initiated", "User initiated")]},
    "env.MADEIRA_WG_VIDEO": {"title": "Media: MP4 video (32-bit programs)",
                "note": "0 limits the media parser to MP3/WAV; by default MP4 with H.264/HEVC video decodes through VideoToolbox."},
    "env.MADEIRA_WOW_RWX_PLAIN": {"category": "Memory & JIT pool", "note": "Unset: a 32-bit window's anonymous RWX memory is plain read/write to the host once Wine Mono's libmono-2.0-x86.dll is mapped there (ml1279/ml1282). 1: in every 32-bit window. 0: never (stores go through the JIT pool's alias, and FEX's Mono bridge stays off)."},
    "env.MADEIRA_DOCK_SESSION": {"category": "App & front end", "title": "Set by BCD: this is a BCD Dock session",
                "note": "Set by BCD itself for a BCD Dock session (Valve's client runs inside the host process); not a setting to change by hand. "
                        "A few log lines and the Steam start checks are only made in such a session.",
                "sources": ["app/Madeira/ContentView.swift", "app/Madeira/WineProcessBridge.m", "build/ntdll-unix/thread_ios.c"]},
    # Branch steam-client (2026-11-21, milestone M1): Steam for Windows (app/Madeira/SteamDesktop.swift, docs/STEAM_DESKTOP.md).
    "env.MADEIRA_STEAM_DESKTOP_SESSION": {"category": "App & front end", "title": "Set by BCD: this is a Steam for Windows session",
                "note": "Set by BCD itself for a Steam for Windows session (Valve's own Steam client in the Wine desktop; experimental, "
                        "Settings > BCD Dock > Steam for Windows); not a setting to change by hand. Such a session publishes no fixed Steam "
                        "game identity: Valve's client gives each game it starts that game's own.",
                "sources": ["app/Madeira/ContentView.swift", "app/Madeira/WineProcessBridge.m", "app/Madeira/SteamDesktop.swift"]},
    "env.MADEIRA_WIN_TEXT": {"category": "Windows, display & input", "title": "Diagnostic: log an error box's details pane",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: when a read-only multi-line text box becomes visible (the details pane of an error box: a .NET launcher's "
                        "exception and stack, an MFC or crash-reporter box), its text is written to the log once (\"[win-text]\", 12 boxes and 600 "
                        "characters at most). It asks the box for its text, a call into the program's own window code, hence off by default.",
                "sources": ["build/win32u-unix/driver_ios.c"]},
    # round 624 (agent E2 S2b): read by dxgi-src.dll only in the build (tools/patch-dxgi-composition.py), not in a scanned source
    "env.MADEIRA_DXGI_COMPOSITION": {"category": "Graphics", "title": "Composition swap chains on the game's window", "kind": "bool",
                "default": "0",
                "note": "Default off. 1 (with env.MADEIRA_DXGI_SRC = 1, the source-built dxgi.dll): a swap chain a game creates for "
                        "DirectComposition (CreateSwapChainForComposition) is served as a swap chain of the calling thread's largest visible "
                        "window, and the game shows its picture there; pair it with env.MADEIRA_OPTIN_DLLS = dcomp, a DirectComposition device "
                        "that accepts the game's composition calls. Godot 4 games on Direct3D 12 (Slay the Spire 2) need it. Off: such a swap "
                        "chain is refused, as before.",
                "sources": ["tools/patch-dxgi-composition.py"]},
    # round 624 (agent D2 S11): read by DXMT's Direct3D 11 only in the build (tools/patch-dxmt-d11-query-stuck.py), not in a scanned source
    "env.DXMT_QUERY_TS_WATCHDOG": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 11: answer a stuck timestamp query", "kind": "bool",
                "default": "0",
                "note": "Default off. 1: a Direct3D 11 TIMESTAMP or TIMESTAMP_DISJOINT query still pending after 2 s of polling is answered as "
                        "complete (\"[query-watchdog]\"); BCD makes up those two queries' data anyway (0, and 1 GHz not disjoint). In the "
                        "32-bit d3d11.dll and, for a 64-bit game, with env.MADEIRA_D3D11_SRC = 1 (the source-built d3d11-src.dll). WRC 9.",
                "sources": ["tools/patch-dxmt-d11-query-stuck.py"]},
    # 2026-11-25 (owner's decision; willfaust/dxmt pull request #58 by Dragooon): read by DXMT's Direct3D 11 only in the build
    # (tools/patch-dxmt-d11-query-park.py), not in a scanned source
    "env.MADEIRA_D3D11_QUERY_PARK": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 11: park a game's event-query polling", "kind": "bool",
                "default": "0",
                "note": "Default off. 1: a game that waits for the GPU with `while (GetData(event) == S_FALSE) {}` stops spinning. Once the polls of one "
                        "event, timestamp or timestamp-disjoint query come in a burst (a third pending poll under 250 microseconds after the one "
                        "before), the call waits for the GPU's signal, at most 1 ms, and then answers; a one-off poll never waits, and nothing waits "
                        "before the work that holds the signal has been submitted. Without it such a game keeps one performance core busy, which "
                        "on a phone is heat that slows the threads doing real work (BCD's logs: Schedule I, NSUNS1, Shroom and Gloom, Lonely "
                        "Mountains, GalGun 2, Palworld, Rocket League and others poll 100,000 to 15 million times a second). The \"[gpu-perf]\" "
                        "line then says how many polls parked and for how long a frame, and \"[query-park]\" says once that the switch is on. "
                        "Only the exact value 1 turns it on. In the 32-bit d3d11.dll and, for a 64-bit game, with env.MADEIRA_D3D11_SRC = 1 "
                        "(the source-built d3d11-src.dll). Not tried on a device yet.",
                "sources": ["tools/patch-dxmt-d11-query-park.py"]},
    # round 624 (agent D2 S18): read by DXMT's Direct3D 9 only in the build (tools/patch-dxmt-d9-query-stuck.py), not in a scanned source
    "env.DXMT_D9_QUERY_LOST_MS": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 9: answer a lost occlusion query (ms)", "kind": "int",
                "default": "",
                "note": "Default off. A number of milliseconds (100-60000): a Direct3D 9 occlusion query still pending that long after the game "
                        "ended it, while the GPU work it was issued behind has finished, is answered as visible, so a culling loop draws instead "
                        "of waiting for ever (\"[d3d9-query-lost]\" says so). Counter-Strike: Source's endless query poll. The always-on "
                        "\"[d3d9-query-stuck]\" line says whether a stuck query is of this kind.",
                "sources": ["tools/patch-dxmt-d9-query-stuck.py"]},
    # read by libwinemetal only in the build (tools/patch-winemetal-gpu-trace.py, round 624 slow= tools/patch-winemetal-gpu-stall.py),
    # not in a scanned source; in the list since build 598
    "env.MADEIRA_GPU_TRACE": {"category": "Graphics", "title": "Diagnostic: trace whole GPU frames", "kind": "text",
                "default": "",
                "note": "Default off. T[,S[,N]]: T seconds after the first presented frame, one whole frame is written to the log encoder by "
                        "encoder (\"[gpu-trace]\": render passes, compute dispatches, blits), N frames in all (default 3) 60 s apart, and "
                        "every S seconds (default 2) the values of the small float textures (\"[gpu-val]\"). slow=<ms>[,S[,N]] (from build "
                        "624): the trace starts after 3 presents in a row more than <ms> apart instead. Log only; costs speed while it runs.",
                "sources": ["tools/patch-winemetal-gpu-trace.py", "tools/patch-winemetal-gpu-stall.py"]},
    # round 624 (agent D2 S15): read by libwinemetal only in the build (tools/patch-winemetal-gpu-stall.py), not in a scanned source
    "env.MADEIRA_GPU_STALL_MS": {"category": "Graphics", "title": "Diagnostic: name a GPU command buffer that stalls (ms)", "kind": "int",
                "default": "",
                "note": "Default off. A number of milliseconds (100-60000): a command buffer still unfinished that long after its commit is "
                        "named once in the log (\"[gpu-stall]\": whether it was ever scheduled, how many are in flight), and when it "
                        "completes, how long it waited and how long the GPU ran it. Just Cause 3's world stall (1500 in its file). Log only; "
                        "a watch thread wakes every 500 ms while it is set.",
                "sources": ["tools/patch-winemetal-gpu-stall.py"]},
    # round 624 (agent A S7): read by FEX's ProcessInit only in the build (tools/patch-fex-ios-alias-capacity.py), not in a scanned source
    # round 626 (agent A1 S7): read by DockInstallers.swift from the game's own file (DockInstallScripts.installSkipNames)
    "env.MADEIRA_DOCK_INSTALL_SKIP": {"category": "Steam & Dock", "title": "One-time installs BCD provides (names)",
                "kind": "text", "default": "",
                "note": "Empty by default. Names of a Steam game's one-time install programs, as the log's [dock-installers] "
                        "lines print them (program=directx), separated by commas: BCD records them as done instead of running them. "
                        "For DirectX's runtime setup, which fails at the first start of some games while BCD ships what it "
                        "installs (Dark Souls: Prepare to Die Edition, Batman: Arkham City GOTY, Saints Row: The Third, Sleeping "
                        "Dogs: Definitive Edition, Call of Duty: Black Ops, Fallout: New Vegas), and for Batman's AMD Dual-Core "
                        "Optimizer (amd), which never closes. Set in the game's own settings only.",
                "sources": ["app/Madeira/DockInstallers.swift"]},
    # round 630 (agent A2 S14): read by DockInstallers.swift (SteamSignIn.flag, default off)
    "env.MADEIRA_DOCK_DIRECTX_FIRST": {"category": "Steam & Dock", "title": "Skip DirectX's setup at the first start",
                "kind": "bool", "default": "0",
                "note": "Off by default. 1: a Steam game's DirectX runtime setup (DXSETUP.exe) is recorded as done at the first start "
                        "instead of after it has failed once, whatever the game's install entry is called. BCD ships what it installs "
                        "(D3DX9/10/11, D3DCompiler, XAudio2, X3DAudio, XAPOFX, XInput); the setup failed at the first start in 36 of 41 "
                        "logged runs, and such a start runs only the one-time installs.",
                "sources": ["app/Madeira/DockInstallers.swift"]},
    # round 626 (agent R S1; the Rockstar launcher M443E0, PN6QF2)
    "env.MADEIRA_SRV_POLLOUT_GUARD": {"category": "Steam & Dock", "title": "No connect completion without a peer",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: BCD's Windows server never reports a TCP connection as connected while the socket has no "
                        "peer. A new socket on the slot of a closed pipe was told at once that its connection was ready; the "
                        "program sent, the system answered \"not connected\", and Rockstar's launcher said its update service was "
                        "unavailable. Since build 632 the server always forgets what kind of file a reused slot held, which cures "
                        "that case for every game; this key keeps holding back a connection report for a socket that has no peer "
                        "yet. Read when the server starts; \"[srv-pollout-guard]\" lines say when it held an event back.",
                "sources": ["build/wineserver/fd_ios.c"]},
    # round 626 (agent U2 S5; Spelunky 2 ZR4NTC, 9BHTK8)
    "env.MADEIRA_HINT_STORM_N": {"category": "Memory & JIT pool", "title": "Serve impossible hinted reservations elsewhere (after N)",
                "kind": "int", "default": "0",
                "note": "Default 0 (off). 256 to 65536: after that many refusals in a row, on one thread, of reservations of the same "
                        "size that a program asks for at an address beyond the end of BCD's address map (a request that can never "
                        "succeed here), BCD gives the next one a block elsewhere. Spelunky 2's audio library asked for 32 MB blocks "
                        "at such addresses millions of times and the game never drew. 4096 for Spelunky 2. Read once when the game's "
                        "process starts; \"[hint-storm]\" lines say what was served.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    # round 626 (agent A2 S7; Poppy Playtime 6DS3FK)
    "env.MADEIRA_X64_NOCOPY_DATAIMP": {"category": "Memory & JIT pool", "title": "Data imports of programs run without a copy",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: a 64-bit program that runs without a copy in the JIT pool (env.MADEIRA_X64_IMAGE_NOCOPY or the "
                        "automatic fallback) reads the data a Windows library exports (such as std::cout) from the copy the library "
                        "really writes, as a program with a copy already does. Poppy Playtime's launcher read std::cout's empty "
                        "copy and stopped. Read once when the game's process starts; \"[x64-data-imp] ml1245 importer ... (nocopy)\" "
                        "lines say what was bound.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_FEX_ALIAS_MAX": {"category": "Memory & JIT pool", "title": "Emulator's table of image copies (entries)", "kind": "int",
                "default": "256",
                "note": "Default 256. The emulator keeps one entry for each library copy in the JIT pool and refuses copies past this many; a "
                        "jump into a refused copy cannot be translated (Borderlands: Game of the Year Enhanced loaded 304 and stopped at "
                        "cryptnet.dll). 1024: room for 1024 (the most). Read when the game's process starts; the \"[iOS-xquery] MISS\" line says "
                        "how full the table is.",
                "sources": ["tools/patch-fex-ios-alias-capacity.py"]},
    # round 624 (agent R S24): read by BCDEpicStart.swift through BCDEpic.flag (its per-game reader), which the patterns above do not see
    "env.BCD_EPIC_SERVICES": {"category": "App & front end", "title": "Epic: start Windows services first", "kind": "choice",
                "choices": [("", "Default (on for GTA V)"), ("1", "On"), ("0", "Off")],
                "note": "An Epic game started through BCD Host: On starts Windows' service manager (services.exe) before the game, Off never. "
                        "Unset: on for Epic's GTA V (Rockstar's launcher installs and starts a Windows service) and for a game whose page has "
                        "Start Windows services first, off otherwise.",
                "sources": ["app/Madeira/BCDEpic/BCDEpicStart.swift"]},
    # round 668 (R1 S2, merge N040): read by BCDEpicStart through BCDEpicStart.flag (the game's own lines, then bcd.cfg), which the patterns above do not see
    "env.BCD_EPIC_SERVICES_DESKTOP": {"category": "App & front end", "title": "Epic: Rockstar games start in the Wine desktop", "kind": "choice",
                "choices": [("", "Default (on)"), ("1", "On"), ("0", "Off")],
                "note": "An Epic game that starts Rockstar's launcher (GTA V and Red Dead Redemption 2) starts the host in the Wine desktop, because Windows' service manager "
                        "cannot run natively inside the game's ARM64EC session and Rockstar's launcher needs its service. 0: the direct start, as "
                        "before build 668. Log line: [epic-launch] Rockstar's launcher needs Windows services.",
                "sources": ["app/Madeira/BCDEpic/BCDEpicStart.swift"]},
    # build 632 (GOG parts): read by BCDGOG.scriptSwitch(for:) through a variable key and the game's own lines, which the patterns above do not see
    "env.BCD_GOG_SCRIPT": {"category": "App & front end", "title": "GOG: write the install script's registry values", "kind": "choice",
                "choices": [("", "Default (on for games BCD installed from build 632)"), ("1", "On"), ("0", "Off")],
                "note": "A GOG game's install script (goggame-<id>.script) names registry values its launcher reads to find the game (The Witcher: "
                        "Enhanced Edition's launcher quits at once without InstallFolder). Unset: BCD writes them into the prefix before each start of "
                        "a game it installed or repaired from build 632 on, and a game installed before starts exactly as it always did. 1: the same "
                        "for this game whenever it was installed (it needs the script file in the game's folder, which only a game installed from build 632 on has; Repair brings it to an older one). "
                        "0: never. A value the prefix already has is kept, except one made from the game's folder, which follows the folder. "
                        "Log line: [gog-script].",
                "sources": ["app/Madeira/BCDGOG/BCDGOG.swift", "app/Madeira/BCDGOG/BCDGOGRegistry.swift"]},
    # build 632 (Epic cloud saves): read by BCDEpicCloud through BCDEpic.flag (the game's own lines, then bcd.cfg), which the patterns above do not see
    # madeira-bcd (GOG Galaxy features; Playport's Galaxy service as Madeira's branch playport/gog carries it; app/Madeira/BCDGOG/Galaxy/BCDGOGGalaxy.swift).
    "env.BCD_GOG_GALAXY": {"category": "App & front end", "title": "GOG: achievements, statistics and leaderboards (GOG Galaxy features)", "kind": "choice",
                "choices": [("", "Default (off)"), ("1", "On"), ("0", "Off")],
                "note": "Default off. 1 (the game's page: GOG Galaxy > Achievements and leaderboards; or bcd.cfg for every GOG game BCD installed): while "
                        "the game runs, BCD listens where a game's Galaxy SDK looks for GOG's own client (127.0.0.1, port 9977) and serves its requests "
                        "from GOG's servers: sign-in of the game as the GOG account BCD is signed in to, achievements, statistics, leaderboards and play "
                        "time. The first start of an installed build reads the game's Galaxy client from GOG's build manifest (at most 12 s). Nothing is "
                        "served that GOG's client keeps to itself: no overlay, friends, multiplayer or cloud saves. Off: no port is opened and the game "
                        "finds no GOG Galaxy, as before. Experimental. Log tag: [gog-galaxy] (request names and status codes only).",
                "sources": ["app/Madeira/BCDGOG/Galaxy/BCDGOGGalaxy.swift", "app/Madeira/BCDGOG/Galaxy/GalaxyService.swift"]},
    "env.BCD_EPIC_CLOUD": {"category": "App & front end", "title": "Epic: sync this game's saves with Epic Cloud", "kind": "choice",
                "choices": [("", "Default (off)"), ("1", "On"), ("0", "Off")],
                "note": "Default off, because a sync writes to your Epic account. 1 (the game's page: Cloud saves > Turn on, which asks first; or bcd.cfg for "
                        "every Epic game): when BCD starts and when the game's page opens, never during play, BCD compares the game's saves (the folder "
                        "its Epic catalog entry names) with Epic Cloud's newest snapshot, brings a newer cloud save here (the files it replaces are copied to "
                        "Files > BCD > Epic Cloud Backups first) and sends this device's newer saves when you choose Sync now. If both sides changed, BCD "
                        "asks which copy to keep and changes neither before you answer. An upload is a new snapshot: Epic keeps the older ones. "
                        "Log tag: [epic-cloud].",
                "sources": ["app/Madeira/BCDEpic/BCDEpicCloud.swift"]},
    "env.BCD_EPIC_CLOUD_AUTO_UPLOAD": {"category": "App & front end", "title": "Epic: send newer saves to Epic Cloud without asking", "kind": "choice",
                "choices": [("", "Default (off)"), ("1", "On"), ("0", "Off")],
                "note": "Default off. With env.BCD_EPIC_CLOUD on for the game, 1 also sends this device's newer saves to Epic Cloud as a new snapshot when "
                        "BCD compares them (when BCD starts and when the game's page opens); off, they go up on the page's Sync now.",
                "sources": ["app/Madeira/BCDEpic/BCDEpicCloud.swift"]},
    # build 708 (round 707, A1-S13; Dark Souls Remastered CR9EAN): the physical memory a game is told, which a list row may now set.
    "env.MADEIRA_TOTAL_PHYS_MB": {"category": "Memory & JIT pool", "title": "Physical memory the game is told (MB)",
                "kind": "int", "default": "0",
                "note": "Default 0: a game is told the memory this app may use before iOS ends it (measured at the start, "
                        "about 6 GB on many phones), not the device's RAM, so that games which size their pools from it stay inside "
                        "it. N: the game is told N MB instead; the report is only ever lowered, so a device with less RAM than N keeps "
                        "its own (ml992 in the log). For a game whose start-up check refuses the measured figure (Dark Souls "
                        "Remastered's minimum-memory box: 8192). Changes what the game is told, not what it may use.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_WOW_MIN_FREE_GB": {"category": "Memory & JIT pool", "title": "Address space a 32-bit window must leave free (GB)",
                "kind": "int", "default": "8",
                "note": "Default 8. A 32-bit program's 4 GB window is refused when taking it would leave less than this many GB of the "
                        "address map free for the 64-bit side of the session ([wow-window] refused: map too small). 2: a window is taken "
                        "with 2 GB left (the EA app's session does this; GTA IV's launcher chain on a 63 GB map needed it). Read at "
                        "every window.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    # round 707 (agent G1 S8): list rows have set it since build 624; an auto-tune rule adds Wine's wgl warnings with it.
    "env.WINEDEBUG": {"category": "Wine libraries", "title": "Wine's debug channels (WINEDEBUG)", "kind": "text", "default": "",
                "sources": ["wine/dlls/ntdll/unix/debug.c"],
                "note": "Default empty: BCD's own channel set. A Wine debug-channel list, e.g. err+all,err-virtual,fixme-d3dcompiler,warn+wgl: "
                        "the last item also prints why wglGetProcAddress refused a name (Day of the Tentacle Remastered). Log only; more channels "
                        "make the log longer. Read when the game starts."},
    "env.WINE_D3D_CONFIG": {"category": "Wine libraries", "title": "Wine's Direct3D settings (wined3d)", "kind": "text",
                "default": "",
                "note": "Wine's own WINE_D3D_CONFIG for its wined3d layer (DirectDraw and the Direct3D Wine draws itself), e.g. renderer=no3d: "
                        "an adapter without 3D, for a game that only asks DirectDraw what the display can do (Red Dead Redemption 2's rows, "
                        "Modern Warfare 2 (2009)). Unset: Wine's default, which needs OpenGL."},
    "env.MADEIRA_DOCK_EA_MSISERVICE": {"category": "Steam & Dock", "title": "EA app installer: Windows Installer service", "kind": "bool",
                "default": "1",
                "note": "Default on (build 626). A BCD Dock start whose one-time installs run the EA app's installer links msiexec.exe into "
                        "system32 for that session, so the installer's Windows Installer service can start. 0: it is left out (the installer "
                        "then stops at its service check with error 1923)."},
    "env.MADEIRA_DOTNET_FUSION": {"category": "Steam & Dock", "title": "One-time installs: Wine's fusion.dll for managed setups", "kind": "bool",
                "default": "1",
                "note": "Default on. An installer with a managed step (DirectX's setup has one) loads fusion.dll from the .NET 2.0 folder, "
                        "which Wine normally gets from its Mono package. Before a BCD Dock start that runs one-time installs, Wine's own "
                        "32-bit fusion.dll is placed there when it is missing. 0: it is not placed.",
                "sources": ["app/Madeira/DockInstallers.swift"]},
    "env.MADEIRA_APP_UCRT": {"category": "Wine libraries", "title": "A program's own C runtime copy may load (64-bit)", "kind": "bool",
                "default": "0",
                "note": "Default off. A 64-bit program that ships its own copy of Microsoft's Universal C Runtime gets Wine's instead, "
                        "as Windows 10 and later do: the program's copy ran its x64 start-up code before the loader was ready (c000001d, "
                        "the Rockstar Games Launcher's service). 1: the program's own copy loads, as before.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_DOCK_LICENCE_WAIT": {"category": "Steam & Dock", "title": "Licence check: more time after a late sign-in", "kind": "bool",
                "default": "1",
                "note": "Default on (build 630). BCD Dock waits 90 s from the start of the sign-in for Steam to sign in and list the game's "
                        "licence. On: when the sign-in itself came late, the licence list still gets 45 s after it (never past 180 s in all); "
                        "a start that signs in within 45 s waits exactly as before. 0: 90 s in all, as before.",
                "sources": ["tools/patch-dock-licence-wait.py"]},
    # round 632 (madeira-dock cf11b7c; 1,939 BCD Dock sessions asked for ownership after a fixed 5.0 s)
    "env.MADEIRA_DOCK_LICENCE_WAIT_MS": {"category": "Steam & Dock", "title": "Licence check: first question after sign-in (ms)", "kind": "int",
                "default": "500",
                "note": "Default 500 (build 632). BCD Dock asks Steam's client whether the account owns the game this many milliseconds "
                        "after the sign-in (it used to wait a fixed 5000). Before the old 5 seconds are over only a clear yes is "
                        "acted on, so nothing fails earlier than it did; from 5 seconds on the check is what it was. Range 0-30000; "
                        "5000 gives the old timing.",
                "sources": ["tools/patch-dock-licence-ask.py"]},
    # round 632 (upstream Madeira #519; BCD logs: 24 sessions of 12 Steam games ended ceg-result=55)
    "env.MADEIRA_DOCK_CEG_SERVICE_START": {"category": "Steam & Dock", "title": "Prepared executables: start Steam's service first",
                "kind": "bool", "default": "1",
                "note": "Default on (build 632). For a game whose files Steam prepares for each account before it starts (custom "
                        "executables), BCD Dock starts Steam's own Windows service through the service manager and waits until it runs "
                        "(at most 30 s) before it asks Steam to prepare the files; a request that still fails with code 55 is asked "
                        "again, up to 3 times. Games without custom executables are not touched. 0: Steam starts its service itself "
                        "when it needs it, as before (the retry stays).",
                "sources": ["tools/patch-dock-ceg-service-start.py"]},
    "env.MADEIRA_DOCK_REGISTRY_RETRY": {"category": "Steam & Dock", "title": "Steam client entries: try a failed open again",
                "kind": "bool", "default": "1",
                "note": "Default on (build 630). Before it asks Steam to start the game, BCD Dock opens two keys of BCD's Windows registry "
                        "for the Steam client's entries; when one cannot be opened, the start ended with code 42. On: a key that could "
                        "not be opened is tried once more after a second (opening changes nothing). 0: no second try.",
                "sources": ["tools/patch-dock-registry-events.py"]},
    "env.MADEIRA_DOCK_STEAM_VIEWS": {"category": "Steam & Dock", "title": "Steam client entries: also fill the 32-bit registry view",
                "kind": "bool", "default": "1",
                "note": "Default on (build 652). BCD Dock tells a game where the Steam client is by writing entries in BCD's Windows registry; a 32-bit game, "
                        "and a game that asks for the 32-bit view, reads a second copy of them when the registry has one (HKCU Software\\Wow6432Node) and "
                        "found none (Hitman: Blood Money, Bulletstorm, Medal of Honor: Airborne). On: the same entries are written there too and put back "
                        "when the session ends; the log shows launch-view-mirror and launch-steamapi-probe. 0: only the usual place.",
                "sources": ["tools/patch-dock-steam-views.py"]},
    "env.MADEIRA_DOCK_KEEP_ALIVE": {"category": "Steam & Dock", "title": "BCD Dock: hold the session while these programs run", "kind": "text", "default": "",
                "note": "Empty by default. Programs, as Windows names them and separated by semicolons (Launcher.exe;GTA5_Enhanced.exe), that keep a BCD Dock session "
                        "going while any of them runs: Valve's client stops reporting a game that only starts another program (a launcher that restarts itself, "
                        "Control's starter), and BCD Dock ended the session 3 seconds later and took the Steam entries away. A single * (build 652) holds the "
                        "session while any program of the game's own install folder runs (not a service, crash reporter, anti-cheat, uninstaller or setup).",
                "sources": ["tools/patch-dock-keep-alive.py", "tools/patch-dock-keep-alive-tree.py"]},
    "env.MADEIRA_ROCKSTAR_LOCAL_SERVICES": {"category": "Steam & Dock", "title": "Rockstar game added by hand: start Windows services first", "kind": "bool",
                "default": "0",
                "note": "Off by default (build 652). A Rockstar game added to the library by hand (GTA V, Red Dead Redemption 2, GTA IV: PlayGTAV.exe, RDR2.exe ...) starts no "
                        "Windows services, and Rockstar's launcher stops with Unable to open SC manager (1722). On: its Play starts the services first, as the game page's "
                        "Start Windows services first switch does. Auto-tune offers it after that failure.",
                "sources": ["app/Madeira/Library.swift"]},
    "env.MADEIRA_PARADOX_LAUNCHER_MSI": {"category": "Steam & Dock", "title": "Paradox launcher: msiexec and the msi DLLs", "kind": "bool", "default": "1",
                "note": "Default on (build 652). A Steam game from Paradox (Prison Architect, Hearts of Iron IV ...) starts a launcher stub (Launcher\\\\dowser.exe) that "
                        "installs the Paradox Launcher by running msiexec and a bundle that loads msi.dll, and only the 32-bit ones are bundled, so the start stopped "
                        "there. On: such a BCD Dock start puts msiexec in the 64-bit system32 and gives the session the msi DLLs of env.MADEIRA_OPTIN_DLLS "
                        "(a MADEIRA_OPTIN_DLLS line of the game's own wins). 0: the start as before.",
                "sources": ["app/Madeira/ContentView.swift"]},
    "env.MADEIRA_DOCK_CEG_SERVICE_RESTART": {"category": "Steam & Dock", "title": "Steam client service: start it again when it died", "kind": "bool", "default": "1",
                "note": "Default on (build 652). BCD Dock starts Valve's client service before the request for a game's per-account program (copy protection), "
                        "waits until it runs and two seconds more. On: the service is looked at once more after that, and a service that has died is started "
                        "again (three rounds at most); the log shows ceg-service-alive-after-settle and ceg-service-restarts. 0: no second look.",
                "sources": ["tools/patch-dock-ceg-service-restart.py"]},
    "env.MADEIRA_DOCK_CEG_SCM_RESTART": {"category": "Steam & Dock", "title": "Steam client service: a fresh service manager when it cannot run",
                "kind": "bool", "default": "1",
                "note": "Default on (build 718). When Valve's client service still cannot be kept running after its restarts (ceg-service-start=-1, "
                        "the copy-protection step then fails with 55 and the start ends in 49), and BCD Dock started the Windows service manager "
                        "itself, that services.exe is ended, a fresh one is started and the service is started once more in it (about 25 s, only on "
                        "a start that fails today). The log shows ceg-scm-restarted and ceg-service-start-after-restart. 0: no second manager.",
                "sources": ["tools/patch-dock-ceg-scm-restart.py"]},
    "env.MADEIRA_DOCK_REGISTRY_CREATE": {"category": "Steam & Dock", "title": "Steam client entries: create a missing key",
                "kind": "bool", "default": "1",
                "note": "Default on (build 652). Before it asks Steam to start the game, BCD Dock opens two keys of BCD's Windows registry "
                        "for the Steam client's entries; when a key does not exist (a prefix that lost it), the start ended with code 42 for every game. "
                        "On: after the second try the missing key is created and the start goes on; a start that still fails says which keys the host "
                        "could see. 0: the failure as before.",
                "sources": ["tools/patch-dock-registry-create.py"]},
    "env.MADEIRA_DOCK_REGISTRY_REPAIR": {"category": "Steam & Dock", "title": "Steam client entries: put the sections back",
                "kind": "bool", "default": "1",
                "note": "Default on (build 652). Before each BCD Dock start the app checks BCD's Windows registry for the Steam client's entries "
                        "(HKLM Software\\Valve\\Steam and HKCU Software\\Valve\\Steam, set once when the client components were downloaded) and puts "
                        "back a section or value that is missing; a value that differs is left alone, and nothing is written when all is there. "
                        "The log line is [dock-registry]. 0: the registry is not touched.",
                "sources": ["app/Madeira/ContentView.swift"]},
    "env.MADEIRA_DOCK_EA_GECKO": {"category": "Steam & Dock", "title": "EA app installer: wait for Wine Gecko", "kind": "bool",
                "default": "1",
                "note": "Default on (build 630). The EA app's installer, which a Steam game from EA runs as a one-time install, shows a "
                        "web page; without Wine's HTML engine Wine opened its own download prompt, which sat in front of the installer for "
                        "the rest of the session. On: while Settings › HTML engine for installers has not downloaded it, the installer is "
                        "held back (the note says so) and the other installs run. 0: it runs as before.",
                "sources": ["app/Madeira/DockInstallers.swift"]},
    "env.MADEIRA_DOCK_EA_SESSION": {"category": "Steam & Dock", "title": "EA app installer: the EA app entry's lines", "kind": "bool",
                "default": "1",
                "note": "Default on (build 630). A BCD Dock session of one-time installs that runs the EA app's installer gets the lines "
                        "that installer runs with in BCD's own EA app entry (the custom-action wait queue, the opt-in Windows Installer "
                        "libraries, an English locale ...), each only when the game's own file has no line with that key; such sessions "
                        "ended with error 1603 without them. 0: none.",
                "sources": ["app/Madeira/DockInstallers.swift", "app/Madeira/ContentView.swift"]},
    "env.MADEIRA_WOW_UNITY_PLAIN": {"category": "Memory & JIT pool", "title": "A Unity game's own Mono counts as Mono (32-bit)", "kind": "bool",
                "default": "0",
                "note": "Default off. 1: a 32-bit Unity game's own Mono runtime (mono-2.0-bdwgc.dll, or mono.dll in older Unity) makes its "
                        "window's RWX memory plain read/write, as Wine Mono's runtime does when env.MADEIRA_WOW_RWX_PLAIN is unset; the "
                        "emulated stores of Mono's code patcher stop (From the Darkness ran at 2 FPS with 92,000 of them a second). "
                        "env.MADEIRA_WOW_RWX_PLAIN = 0 still keeps every window pool-aliased. Read once per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_WINEMONO_BRIDGE": {"note": "FEX's Mono backpatcher bridge (ml712). On by itself for Wine Mono, 32- and 64-bit (ml1282/ml1286); for the 32-bit runtime in a guest window it also turns SMC detection off once the backpatcher is found (ml1280). 0 keeps it off."},
    "env.MADEIRA_MONO_DEFAULTS": {"category": "Wine libraries", "note": "Wine Mono, 32- and 64-bit: mscoree sets MONO_THREADS_SUSPEND=coop and adds keep-delegates to MONO_DEBUG before Mono loads, and puts the previous values back once Mono has read them (ml1282); values already set win. 0 sets nothing."},
    "cpu-count": {"title": "Reported CPU count (0 = device)"},
    "desktop-size": {"title": "Virtual desktop size (WxH)",
                     "note": "The developer interface's Wine desktop size (ml1127); its Resolution menu writes it (ml1157). Madeira Dock sessions without a game's Resolution use it too. Unset: this screen's shape at 1280x720's pixel count (ml1172: 1408x648 on a 19.5:9 iPhone, 1152x800 on an 11-inch iPad). Applies at the next app start."},
    "d3d9": {"title": "Direct3D 9 frontend (32-bit)", "kind": "choice",
             "choices": [("", "Default (emulated)"), ("native", "Native ARM64 frontend")]},
    "orientation-lock": {"category": "Windows, display & input", "title": "Screen orientation during a game", "kind": "choice",
             "note": "Unset: the screen follows the way the device is held, as always. landscape keeps it in landscape however the "
                     "device is held (lying down, say) while a game runs; landscape-camera-left and landscape-camera-right pick the "
                     "side the front camera is on. It goes back to following the device when the game ends. A game's own page "
                     "(Controls and screen) can choose for that game, and its choice comes first. Settings > Graphics has the row.",
             "choices": [("", "Follow the device"), ("landscape", "Landscape, either side"),
                         ("landscape-camera-left", "Landscape, camera on the left"),
                         ("landscape-camera-right", "Landscape, camera on the right")]},
    # madeira-bcd (OpenGL, build 632; docs/OPENGL.md): the game's choice, read by WineProcessBridge.m (bcd_gl_session_setup). Category Graphics, not the
    # app-level one, so a recommended list or auto-tune may set it (RecommendationsPolicy: zink or gles only).
    "env.MESA_GL_VERSION_OVERRIDE": {"category": "Graphics", "title": "OpenGL version zink advertises", "kind": "text", "default": "",
                "sources": ["build/win32u-unix/opengl_ios.c"],
                "note": "Round 2026-11-11 (THE KING OF FIGHTERS XIV, which needs OpenGL 4.3): with gl-backend = zink BCD advertises 4.1 unless this says more "
                        "(opengl_ios.c sets 4.1 only when the variable is unset). A recommended list may set 4.2 to 4.6 for a game that asks for it; read once, "
                        "at the game's first OpenGL context. Whether Zink on MoltenVK runs what a 4.3 core renderer uses is not known."},
    "env.MESA_GLSL_VERSION_OVERRIDE": {"category": "Graphics", "title": "GLSL version zink advertises", "kind": "text", "default": "",
                "sources": ["build/win32u-unix/opengl_ios.c"],
                "note": "The GLSL version that goes with env.MESA_GL_VERSION_OVERRIDE: 420, 430, 440, 450 or 460 in a recommended list (430 for OpenGL 4.3)."},
    "gl-backend": {"category": "Graphics", "title": "OpenGL for this game", "kind": "choice", "default": "",
                "choices": [("", "Off (no OpenGL, as always)"), ("zink", "Desktop OpenGL (Mesa Zink on MoltenVK, Metal)"),
                            ("gles", "OpenGL ES (Apple's, through EAGL)")],
                "sources": ["app/Madeira/WineProcessBridge.m", "build/win32u-unix/opengl_ios.c"],
                "note": "Off (default): a game gets no OpenGL, as always: it cannot make an OpenGL window and stops if it needs one. zink: desktop "
                        "OpenGL through Mesa's OSMesa and Zink on MoltenVK, from the app's gl folder; a game that asks for OpenGL 3.x or 4.x gets a "
                        "context (3.1 is what Metal allows, advertised as 4.1); if Zink cannot start the driver falls back to gles and the log says "
                        "so. gles: Apple's OpenGL ES 3.0, for a game that can run on it. The word goes into the game's own file (Game details > "
                        "Direct3D > OpenGL), where a recommended list or auto-tune may also put it; in bcd.cfg it applies to every game that "
                        "starts, which is not what you want for a Direct3D game. A 32-bit game gets the same driver. From the next start; "
                        "the log says \"gl-backend=...: OpenGL is on for this session\" and the [winios-gl] lines follow."},
    # madeira-bcd (Windows Vulkan, docs/BUILDING.md 6c): the game's choice, read by WineProcessBridge.m (bcd_vulkan_session_setup). Category Graphics, not
    # the app-level one, so a recommended list or auto-tune may set it (RecommendationsPolicy: moltenvk only).
    "vulkan": {"category": "Graphics", "title": "Vulkan for this game", "kind": "choice", "default": "",
               "choices": [("", "Off (no Vulkan driver, as always)"), ("moltenvk", "Vulkan on Metal (MoltenVK)"),
                           ("moltenvk-patched", "Vulkan on Metal (patched MoltenVK; build 669)"),
                           ("kosmickrisp", "Vulkan on Metal 4 (Mesa KosmicKrisp; iOS 26)")],
               "sources": ["app/Madeira/WineProcessBridge.m", "build/win32u-unix/vulkan_ios.c", "tools/patch-wine-vulkan-wow64.py"],
               "note": "Off (default): a game that asks for Vulkan finds no driver, as always. moltenvk: the game's programs get Vulkan through "
                       "Wine's winevulkan on MoltenVK (the gl folder's libMoltenVK.dylib), drawn into the game's window. Experimental. The word "
                       "goes into the game's own file (Game details > This game's config), where a recommended list or auto-tune may also put "
                       "it. 64-bit and, from build 660, 32-bit programs: for a 32-bit program the memory it maps is placed inside its own "
                       "address space, so a game that maps a lot of graphics memory has less room left. From the next start; the log says "
                       "\"vulkan=moltenvk: Vulkan is on for this session\" (and \"Vulkan for 32-bit programs is on\") and the [winios-vk], "
                       "[vk-surface] and [vk-layer] lines follow. kosmickrisp: the same on Mesa's KosmicKrisp (the gl folder's "
                       "libvulkan_kosmickrisp.dylib), which has geometry shaders and transform feedback and is less tried; it needs iOS 26 "
                       "and a GPU of the Metal 4 family, and a build that bundles it. Where it cannot run, Vulkan stays off and the log "
                       "says why (MoltenVK is not taken instead). A recommended list may choose moltenvk, or kosmickrisp for a game MoltenVK cannot run (Enshrouded, build 668). "
                       "moltenvk-patched (from build 669): the same on a second, patched MoltenVK (the gl folder's libMoltenVK_patched.dylib: v1.4.2 plus later "
                       "MoltenVK fixes and the tessellation, barrier and indirect-draw changes made for Enshrouded; less tried than moltenvk). Nothing else loads it; "
                       "a game with gl-backend = zink gets it under Zink too, so that one MoltenVK runs in the process. A build that did not make it keeps Vulkan "
                       "off and the log says so (the other MoltenVK is not taken instead); the log says \"vulkan=moltenvk-patched: Vulkan is on for this "
                       "session\" otherwise. A recommended list may choose it from build 669."},
    # madeira-bcd (Windows Vulkan): set by the app from the game's vulkan line; and the present-result switch of Madeira's Wine commit df1c5ea5
    # (tools/patch-wine-vulkan-suboptimal.py writes it into wine/dlls/win32u/vulkan.c at build time).
    "env.MADEIRA_VULKAN_LIBRARY": {"category": "Graphics", "title": "Vulkan library of this session (set by vulkan)", "kind": "text", "default": "",
                "sources": ["app/Madeira/WineProcessBridge.m", "build/win32u-unix/vulkan_ios.c"],
                "note": "Set by the app from the game's vulkan line (moltenvk: the gl folder's libMoltenVK.dylib; moltenvk-patched: its "
                        "libMoltenVK_patched.dylib; kosmickrisp: its libvulkan_kosmickrisp.dylib); win32u's Vulkan layer loads "
                        "it. Unset: no Vulkan, as always. Do not set it by hand: vulkan is the setting (it also links the Vulkan DLLs)."},
    "env.MADEIRA_VK_HOST_SUBOPTIMAL": {"category": "Graphics", "title": "Vulkan: pass MoltenVK's suboptimal presents through", "kind": "bool",
                "default": "0", "sources": ["tools/patch-wine-vulkan-suboptimal.py"],
                "note": "Default off. An iOS layer measures its size in points, so MoltenVK calls every present suboptimal although the "
                        "swapchain has the window's size; a game that rebuilds its swapchain on that would do so every frame. Off: such a "
                        "result is success when the swapchain matches the window, and a real resize is still reported. 1: MoltenVK's "
                        "result as it is. Only for a game with vulkan = moltenvk."},
    "env.MADEIRA_D3DX9_EFFECT_COMPILER": {"category": "Wine libraries", "title": "Compile Direct3D 9 effects through ID3DXEffectCompiler",
                "kind": "bool", "default": "0", "sources": ["tools/patch-wine-d3dx9-effect-compiler.py"],
                "note": "Default off. Compiles effects for 32-bit games through Wine's fx_2_0 compiler. The initial target is the Mini Ninjas effect compiler failure."},
    # madeira-bcd (night round 2026-11-11, S.T.A.L.K.E.R. G11 S3): read by vkd3d-utils only in the build (tools/patch-wine-vkd3d-hlsl-fail-dump.py).
    "env.MADEIRA_HLSL_FAIL_DUMP": {"category": "Wine libraries", "title": "Write the source of a shader the HLSL compiler refused into the log",
                "kind": "bool", "default": "0", "sources": ["tools/patch-wine-vkd3d-hlsl-fail-dump.py"],
                "note": "Default off. 1: when Wine's HLSL compiler (vkd3d; 32-bit games that compile their shaders while they run, such as "
                        "S.T.A.L.K.E.R.) refuses a shader, the log gets the compiler's text and the shader's source as the compiler reads it, "
                        "with its line numbers ([hlsl-fail] lines; 3 shaders a run, 800 lines each), so the next unsupported construct can be "
                        "named in one run. Set it in the game's own file; read when a shader fails."},
    # Upstream Madeira #575 (125hz; Wine fork 8be7412f882 + ddf92babc5b) with BCD's compile-state reset: build 660. Read by vkd3d-shader in the
    # Wine fork (libs/vkd3d/libs/vkd3d-shader/fx.c, fx_writer_enabled), which the scan above does not cover.
    "env.MADEIRA_FX_WRITER": {"category": "Wine libraries", "title": "Effects built from text: the effect compiler of build 660",
                "kind": "bool", "default": "1", "sources": ["wine/libs/vkd3d/libs/vkd3d-shader/fx.c"],
                "note": "Default on (build 660). Wine's HLSL compiler (vkd3d), for 32-bit games that build their effects from .fx text while "
                        "they run: a Direct3D 9 effect (D3DXCreateEffect) gets its sampler settings, pass settings and pass shaders "
                        "written, and every shader of an effect, Direct3D 9, 10 or 11, is compiled as it would be on its own (before, a "
                        "later shader could carry an earlier one's constants, and a Direct3D 10/11 effect's shaders read their constants "
                        "at the wrong place). 0: the compiler of the builds before 660, byte for byte: it refused such a Direct3D 9 effect "
                        "(E5017 \"Writing fx_2_0 sampler objects initializers is not implemented\", \"Write pass assignments\"), so the "
                        "game runs without it as before; for a game that played better that way. 64-bit games keep the older compiler "
                        "whatever this says. Set it in the game's own file; read once per game process."},
    # madeira-bcd (night round 2026-11-11, Horizon Zero Dawn A1 S4): read by the wineserver only in the build (tools/patch-wineserver-object-open-trace.py).
    "env.MADEIRA_OBJ_TRACE": {"category": "Wine core (ntdll)", "title": "Log every failed open of a named object",
                "kind": "bool", "default": "0", "sources": ["tools/patch-wineserver-object-open-trace.py"],
                "note": "Default off. 1: the wineserver logs each open of a named object (event, mutex, section, ...) that failed: who asked, the type, "
                        "the directory, the name and the status ([obj-open-fail], 200 lines a session). For a program that cannot reach another "
                        "program's shared objects (Horizon Zero Dawn: SteamAPI_Init fails with 'create pipe failed'). Log only; nothing else changes. "
                        "Set it in the game's own file; read at every failed open."},
    # madeira-bcd (night round 2026-11-11, A2 S4): read by ntdll's unix side only in the build (tools/patch-wine-dir-storm.py).
    "env.MADEIRA_DIR_STORM": {"category": "Wine core (ntdll)", "title": "Log directory listings that take long",
                "kind": "bool", "default": "1", "sources": ["tools/patch-wine-dir-storm.py"],
                "note": "On by default, log only. A [dir-slow] line for one directory listing of 500 ms or more and a [dir-storm] line for a ten-second "
                        "window in which listings took 2 s or more (the calls, the time, the slowest listing, the size and the path of the directory), "
                        "in any Windows program including services (Valve's CEG service in a Dock start). 0: no lines and no timing. Read once."},
    # madeira-bcd (night round 2026-11-11, T2 S-GM1): read by ws2_32's unix side only in the build (tools/patch-wine-dns-refuse-crash.py).
    "env.MADEIRA_DNS_REFUSE_CRASH": {"category": "Wine libraries", "title": "Do not contact Valve's crash-report server",
                "kind": "bool", "default": "1", "sources": ["tools/patch-wine-dns-refuse-crash.py"],
                "note": "On by default (build 674; builds 652-673 need the line). A lookup of crash.steampowered.com (where Steam's client uploads "
                        "crash dumps while it starts) fails at once instead of waiting about 75 s, twice, when that host does not answer (Garry's "
                        "Mod and Red Dead Redemption 2 took 2.5-4 minutes to begin; in November 2026 one of its two addresses stopped answering and "
                        "Dock starts stayed on 'connecting'). BCD refuses the dump anyway. Every other name is looked up as always. 0: look it up "
                        "as before. Read at the first lookup."},
    "env.MADEIRA_LUAJIT_C_COMMENTS": {"category": "Wine libraries", "title": "C-style Lua comments", "kind": "bool", "default": "0",
                "note": "1 selects BCD's GC64 LuaJIT with C-style comments for compatible x64 DLLs that need memory below 2 GB.",
                "sources": ["build/wineserver/luajit_compat.c"]},
    "env.MADEIRA_GL_BACKEND": {"category": "Graphics", "title": "OpenGL backend of this session (set by gl-backend)", "kind": "text", "default": "",
                "note": "Set by the app from the game's gl-backend line (zink or gles); every OpenGL path of the engine waits for it. Do not set it "
                        "by hand: an env line works the same as gl-backend, but gl-backend is the setting.",
                "sources": ["app/Madeira/WineProcessBridge.m", "build/win32u-unix/opengl_ios.c"]},
    "env.MADEIRA_GL_DIR": {"category": "Graphics", "title": "Folder of the OpenGL libraries (set by the app)", "kind": "text", "default": "",
                "note": "Set by the app to the bundle's gl folder (libOSMesa.dylib, libMoltenVK.dylib) for a session with gl-backend on.",
                "sources": ["build/win32u-unix/opengl_ios.c"]},
    "env.MADEIRA_GL_PERF": {"category": "Graphics", "title": "OpenGL: perf and stall lines", "kind": "bool", "default": "1",
                "note": "On (default) for a session with gl-backend = zink: the log gets \"[winios-gl] perf\" (once a second for the first two minutes, then one line in 30; presents a second, "
                        "WGL calls, the time in glFinish and in the hand-over to Metal) and, when no frame is presented for 5 s, \"[winios-gl] ml1341\" "
                        "stall lines. 0: no counters and no lines.",
                "sources": ["build/win32u-unix/opengl_ios.c"]},
    "env.MADEIRA_GL_FPS_CAP": {"category": "Graphics", "title": "OpenGL: follow the game's frame-rate limit", "kind": "bool", "default": "1",
                "note": "On (default): an OpenGL game's frames follow the session's frame-rate limit (30, 40 or 60 FPS; the screen's maximum and No "
                        "limit present at once), as a Direct3D game's do. 0: OpenGL frames are presented as fast as the game draws them.",
                "sources": ["app/Madeira/Winios/WiniosGL.m"]},
    "env.MADEIRA_GL_COMPILE_TIMEOUT": {"category": "Graphics", "title": "OpenGL: longest Metal shader compile (seconds)", "kind": "int", "default": "20",
                "note": "Zink on MoltenVK compiles each new pipeline in Metal at once, and a compile the Metal compiler never finishes would freeze "
                        "the game for good. After this many seconds (default 20) the shader fails (MoltenVK logs \"Timeout after ...\") and the draws "
                        "that need it are skipped. 0: MoltenVK's own default, no limit. An explicit env.MVK_CONFIG_METAL_COMPILE_TIMEOUT (ns) wins.",
                "sources": ["build/win32u-unix/opengl_ios.c"]},
    "env.MADEIRA_GL_SHADER_CACHE": {"category": "Graphics", "title": "OpenGL: shader cache on disk", "kind": "bool", "default": "1",
                "note": "On (default) for gl-backend = zink: Mesa keeps its converted shaders and Zink's pipeline data in the app's Caches folder, one "
                        "folder per libOSMesa build (the folders of older builds are removed), up to 256 MB, so a second start converts far less. "
                        "0: no cache; every start converts and compiles all shaders again.",
                "sources": ["build/win32u-unix/opengl_ios.c"]},
    "env.MADEIRA_GL_EMPTY_EXTENSIONS": {"category": "Graphics", "title": "OpenGL extension list: empty instead of none (64-bit, no OpenGL)",
                "kind": "bool", "default": "0",
                "note": "Default off (build 652). 1: in a session without gl-backend, a 64-bit program that asks OpenGL for its extension list "
                        "(glGetString(GL_EXTENSIONS)) gets an empty list instead of nothing; there is still no OpenGL, and every other OpenGL "
                        "call fails as before. Far Cry 4's hardware detection searched that list without checking it and ended the game right "
                        "after \"DetectionOpenGlWindow\" (exit code 0x80000003). With gl-backend the real OpenGL answers and this does nothing. "
                        "Set it in the game's own file; read at each call; a \"[gl-empty-ext]\" line says it answered.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_GL_EXTENSIONS_MAX": {"category": "Graphics", "title": "OpenGL: longest GL_EXTENSIONS text for a 32-bit game (bytes)", "kind": "int",
                "default": "3072",
                "note": "id Tech 2 and 3 era games (Jedi Academy, Quake III) copy GL_EXTENSIONS into a fixed stack buffer, and Zink's list is about "
                        "9 KB, which overwrote the return address. A 32-bit game gets the string cut at the last whole extension that fits in this "
                        "many bytes (default 3072); glGetStringi is not affected. 0: no limit.",
                "sources": ["wine/dlls/opengl32/unix_wgl.c"]},
    "env.MADEIRA_GL_QUERY_BUFFER_OFFSETS": {"category": "Graphics", "title": "OpenGL: 32-bit query results as buffer offsets", "kind": "bool", "default": "1",
                "note": "On (default): a 32-bit program's glGetQueryObject*v result pointer is an offset into the bound GL_QUERY_BUFFER (wined3d reads "
                        "occlusion results that way; converting it as a pointer left a game spinning at 1 FPS). 0: the old pointer conversion.",
                "sources": ["wine/dlls/opengl32/unix_wgl.c"]},
    "fence-chain": {"title": "D3D12 fence chain mode"},
    "async-submit": {"title": "D3D12 asynchronous submission"},
    # Upstream Madeira #659 (TimmyTurner51): detached command-list snapshots and off-worker Present GPU wait; opt-in (default 0).
    "async-snap": {"category": "Direct3D 12", "title": "Experiment: detached command-list snapshots and off-worker Present wait",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: ExecuteCommandLists detaches a snapshot of recorded arrays for async replay so "
                        "Reset can reuse lists without waiting on mad_sub_worker, and moves the frame-latency GPU wait "
                        "off mad_sub_worker onto Present. Read once per game start."},
    "upload-swap": {"title": "D3D12 upload buffers on file-backed memory"},
    "d3d12-typed-uav-load": {"title": "D3D12 typed UAV loads (report support)"},
    # madeira-bcd: the packed shader cache (madeira-d3d12/src/unix/madeira_sc_pack.c).
    "d3d12-shader-pack": {"category": "Direct3D 12", "title": "D3D12 shader cache in two pack files",
                "kind": "bool", "default": "0",
                "note": "Off by default: one file per converted shader in Documents/shadercache, as before. 1: the "
                        "converter keeps its DXBC and DXIL cache entries in two append-only files "
                        "(shadercache/pack/dxbc.mdpk, dxil.mdpk); loose entries of earlier runs move in as games use "
                        "them. Off again, the packs are not read: what moved into them converts again. Bounds: DXIL as "
                        "env.MADEIRA_D3D12_DXIL_CACHE_MB (512 MB), DXBC 2 GB; a full pack starts over. Read once per "
                        "app start; the game's own file wins."},
    # madeira-bcd: madeira-d3d12's shader cache without Wine's file API (tools/patch-winemetal-sc-native.py).
    "shader-cache-native": {"category": "Direct3D 12", "title": "D3D12 shader cache files read natively",
                "kind": "bool", "default": "1",
                "note": "On by default. The Direct3D 12 runtime's shader cache (AppData\\Local\\BCD\\ShaderCache) "
                        "is read and written by Madeira itself instead of through Wine's file calls, which asked "
                        "Wine's server three times per entry (~3.5 ms each in Horizon Zero Dawn's menu, ~1,000 "
                        "entries a second, with the server on a performance core). The same files either way. "
                        "0: Wine's file calls, as before. Read when the game creates its first pipeline.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c", "tools/patch-winemetal-sc-native.py"]},
    # Read by DXMT's DXGI and by win32u's display adapter (sysparams_ios.c); a
    # library entry's "Report an NVIDIA GPU" sets it.
    "env.DXMT_ENABLE_NVEXT": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Report an NVIDIA GPU (all games)",
                "note": "1: DXGI names NVIDIA as the vendor, DXMT's NVAPI answers and win32u registers the display "
                        "adapter as a GeForce RTX 3060 (driver 581.57). Per game: Game details > Report an NVIDIA GPU, "
                        "which also sets the matching DXGI device id."},
    "ags-rewrite": {"title": "D3D12 AMD AGS 64-bit atomics rewrite"},
    "env.MADEIRA_EXE": {"title": "Program to start at launch (Windows path or name)"},
    "env.MADEIRA_ONBOARDING": {"title": "First-run Steam setup"},
    "env.MADEIRA_XINPUT": {"title": "Physical controllers (XInput)"},
    "env.MADEIRA_TOUCH_XINPUT": {"title": "Touch controller as XInput player 1"},
    # 578: app/Madeira/TouchControlPresets.swift (ControlPresetsModel.applyGameDefault).
    "env.MADEIRA_TOUCH_GAME_DEFAULT": {"category": "Controllers", "title": "Built-in touch layout for a game with none",
                "kind": "bool", "default": "1",
                "note": "On by default. A library game whose touch controls are on with nothing on screen (no controls and "
                        "no layout, at its start or when you turn them on in its menu) gets a built-in layout for its kind: "
                        "the controller layout for a Steam game, the PC keyboard layout for any other. Controls or a "
                        "layout you have are never replaced. 0: the overlay stays empty until you pick a layout.",
                "sources": ["app/Madeira/TouchControlPresets.swift"]},
    "env.MADEIRA_DINPUT_PAD": {"title": "DirectInput joystick from the host gamepad"},
    # ml2100: the HID controller (build/wineserver/hidpad_ios.c, docs/CONTROLLERS.md).
    "env.MADEIRA_PAD_EARLY_SLOT": {"category": "Controllers", "title": "Player 1 connected from the start", "kind": "bool",
                "default": "0",
                "note": "Default off: player 1 shows up when a controller source appears (the touch controller mappings, or a paired "
                        "controller). 1: when the session will have one, player 1 is connected at rest from the start, for games that look "
                        "for controllers only once when they start; it then shows as connected for the whole session. Read from the game's "
                        "own file, bcd.cfg or the environment when the session starts.",
                "sources": ["app/Madeira/GamepadInput.swift"]},
    "env.MADEIRA_PAD_MODE": {"category": "Controllers", "title": "Controller API (player 1)", "kind": "choice",
                "note": "XInput (default): every controller is an Xbox pad. hid: player 1 becomes a HID game controller, "
                        "a DualSense (054C:0CE6) when it is a PlayStation pad, else a generic HID gamepad, and leaves "
                        "XInput. dualsense/generic force the identity. xbox360: player 1 stays on XInput and is also the "
                        "HID device Windows lists beside a wired Xbox 360 controller (045E:028E, IG_00), for games that "
                        "look for one among the devices before they read XInput (Far Cry 4). Read at session start; the "
                        "game's own file wins.",
                "choices": [("", "XInput (default)"), ("xbox360", "XInput + Xbox 360 device"), ("hid", "DirectInput / HID"),
                            ("dualsense", "HID, always a DualSense"), ("generic", "HID, always a generic gamepad")],
                "sources": ["app/Madeira/GamepadInput.swift"]},
    # madeira-bcd (2026-10-18): hardware mouse and keyboard (app/Madeira/HardwareInput.swift,
    # docs/KEYBOARD_MOUSE.md); read through HardwareInput.sessionValue, so a game's own lines set them.
    "env.MADEIRA_POINTER_FOLLOW": {"category": "Windows, display & input", "kind": "choice",
                "title": "Mouse: a game's own cursor follows the iPad pointer",
                "note": "iPad with a mouse or trackpad, for a game that hides the Windows cursor and draws its own "
                        "where it is (Warcraft II, most strategy and adventure games; BCD tells it from mouse-look, "
                        "which recentres, confines or reads raw motion). Automatic (default): its cursor follows the "
                        "pointer's position while iPadOS does not lock the pointer (BCD not full screen, or a mouse "
                        "that reaches it through UIKit), where relative moves drifted away from the pointer; with the "
                        "lock, relative moves as before. Always (a game's own line): its hidden cursor always follows "
                        "the pointer, without the classification and instead of the automatic lock. Never: relative, "
                        "as before. The game's own file wins.",
                "choices": [("", "Automatic (default)"), ("1", "Always"), ("0", "Never")],
                "sources": ["app/Madeira/HardwareInput.swift"]},
    # Upstream Madeira #625 (alantangok): opt-in relative mouse-look and auto pointer lock from launch.
    "env.MADEIRA_POINTER_LOCK_ON_START": {"category": "Windows, display & input", "kind": "bool", "default": "0",
                "title": "Mouse: lock pointer in relative mode from launch",
                "note": "Off by default. 1 (a game's own config): the game starts in relative mouse-look with automatic "
                        "pointer lock, as with the Relative toggle, without waiting for a hidden-cursor report. For "
                        "first-person games whose camera must turn past the screen edges. The game's own file wins.",
                "sources": ["app/Madeira/HardwareInput.swift"]},
    "env.MADEIRA_KEY_REPEAT": {"category": "Windows, display & input", "kind": "bool", "default": "0",
                "title": "Keyboard: repeat a held key",
                "note": "Off (default): a held key of a hardware keyboard goes down once (GameController never "
                        "repeats). 1: as on Windows, the key pressed last repeats after 0.5 s, 30 times a second, "
                        "until it is released (a held Backspace in a game's chat). The game's own file wins.",
                "sources": ["app/Madeira/HardwareInput.swift"]},
    "env.MADEIRA_HIDPAD": {"category": "Controllers",
                "note": "Set by the app at session start from env.MADEIRA_PAD_MODE (dualsense, generic or xbox360) for the "
                        "wineserver and ntdll; not meant to be set by hand."},
    "env.MADEIRA_HIDPAD_NAME": {"category": "Controllers",
                "note": "Set by the app: the product string a generic HID gamepad reports (the physical pad's name)."},
    "env.MADEIRA_HIDPAD_XINPUT": {"category": "Controllers", "title": "HID mode: keep player 1 on XInput too", "kind": "bool",
                "default": "0",
                "note": "1: with the HID controller on, player 1 also stays an XInput pad. Off by default, so a game "
                        "that reads both APIs does not see the same pad twice. Read from the game's own file, bcd.cfg "
                        "or the environment when the session starts.",
                "sources": ["app/Madeira/GamepadInput.swift"]},
    # ml2106: game output to the physical pad (app/Madeira/PadOutput.m).
    "env.MADEIRA_PAD_OUTPUT": {"category": "Controllers", "title": "Rumble, adaptive triggers and lightbar to the pad",
                "kind": "choice",
                "note": "On (default): XInput rumble plays on the controller (CoreHaptics), and in DualSense HID mode the "
                        "game's output reports drive rumble, adaptive triggers (closest GameController mode), lightbar "
                        "and player LEDs. hid: only the DualSense's; xinput: only XInput rumble; 0: none. Read at "
                        "session start; the game's own file wins.",
                "choices": [("", "On (default)"), ("hid", "DualSense output only"), ("xinput", "XInput rumble only"),
                            ("0", "Off")],
                "sources": ["app/Madeira/GamepadInput.swift", "app/Madeira/PadOutput.m"]},
    # madeira-bcd (2026-10-18): the iOS 18 gameplay audit's fixes
    # (docs/research/ios18-2026-10-18/gameplay.md). The switches are off by default.
    # BCD 2026-12-16. Separate experimental MMDevAPI library.
    "env.MADEIRA_AUDIO_SPATIAL_LIFETIME": {"category": "Audio", "title": "Release spatial audio clients with their stream",
                "kind": "bool", "default": "0",
                "note": "Experimental builds only. Enable to test the separate MMDevAPI library. Closing the stream stops its audio client even if a game still holds objects. Keep the full rebuilt Wine set off. Look for [bcd-spatial] loaded in the log."},
    "env.MADEIRA_AUDIO_TIMER_TRACE": {"category": "Audio", "title": "Log audio timer activity",
                "kind": "bool", "default": "0",
                "note": "Show active audio timers, 10 ms waits and signals in the session log. Use the same setting with the stock and experimental MMDevAPI libraries to compare them. This does not select a library."},
    "env.MADEIRA_AUDIO_RESUME": {"category": "Audio", "title": "Bring game audio back after an interruption",
                "kind": "bool", "default": "0",
                "note": "1: after a phone call, Siri, an alarm, another app's sound or the app being suspended, BCD "
                        "activates the audio session again and restarts the output; while iOS holds the output "
                        "stopped, the game's audio clock keeps running, so a game timed by its audio does not stall. "
                        "Off (default): the sound stays off until the game is restarted, as before. Logged as "
                        "[audio] interruption began / ended, resumed=1. Read when the session starts.",
                "sources": ["build/ntdll-unix/audio_null_ios.c", "app/Madeira/WineProcessBridge.m"]},
    # madeira-bcd (night round 2026-11-11, G2 S2): an experiment for BioShock's "no audio after the intro" (build/ntdll-unix/audio_null_ios.c).
    "env.MADEIRA_AUDIO_CAPTURE": {"category": "Audio", "title": "Offer one silent recording device",
                "kind": "bool", "default": "0",
                "note": "Off by default. 1: Windows games see one recording device, \"iOS Null Input\" (like an enabled Stereo Mix), instead of none. It carries no sound and "
                        "never uses the microphone (no permission prompt). For a game that stays without sound on a PC that has a sound output but no recording device (BioShock's "
                        "\"no audio after the intro\"); try it in that game's own file. [ios_audio] ml2302 in the log tells what the game was offered. Set it in the game's own file; "
                        "read at session start.",
                "sources": ["build/ntdll-unix/audio_null_ios.c"]},
    # BCD (round 603): MIDI music (build/ntdll-unix/bcd_midi_ios.c, bcd_midi_synth_ios.m).
    "env.MADEIRA_MIDI": {"category": "Audio", "title": "MIDI music",
                "kind": "bool", "default": "1",
                "note": "On (default): a game's MIDI music plays. Windows programs see one MIDI output device, \"BCD GM "
                        "Synthesizer\", played by Apple's synthesizer with a General MIDI SoundFont (TimGM6mb, 5.7 MB, "
                        "carried in the app; a bank of your own in Files > BCD > SoundFonts is used instead). The "
                        "synthesizer is built when a game opens the device and gone when the game closes it: about 17 to "
                        "30 MB of memory while a game plays MIDI, nothing otherwise. 0: no MIDI device, as in every build "
                        "before this one, so a game that plays its music as MIDI is silent. Read when the game starts; "
                        "logged as [midi].",
                "sources": ["build/ntdll-unix/bcd_midi_ios.c", "build/ntdll-unix/bcd_midi_synth_ios.m"]},
    "env.MADEIRA_MIDI_SOUNDFONT": {"category": "Audio", "title": "MIDI sound bank",
                "kind": "text", "default": "",
                "note": "Empty: the first .sf2 or .dls in Files > BCD > SoundFonts, else the General MIDI bank the app "
                        "carries. A file name inside that folder, or a full path, picks another bank. A bank over 64 MB "
                        "is refused: the synthesizer unpacks the whole bank in memory (a 32 MB bank takes about 190 MB). "
                        "Read when a game opens the MIDI device.",
                "sources": ["build/ntdll-unix/bcd_midi_synth_ios.m"]},
    "env.MADEIRA_LUM_PROBE": {"category": "Direct3D 9/10/11 (DXMT)",
                "title": "Log GPU readback values", "kind": "bool", "default": "1",
                "note": "1 (default): the log names what the game reads back from the GPU ([rb-tex], [rb-buf], "
                        "[lum-readback]) with the values of small readbacks. 0: none of these lines. Builds before 575 "
                        "read a freed readback buffer there and ended the game (Batman: Arkham Asylum, Brutal Legend, "
                        "Dishonored); 0 avoids that on them. Read once per session.",
                "sources": ["tools/patch-winemetal-lum-probe.py", "tools/patch-winemetal-readback-census.py",
                            "tools/patch-winemetal-probe-safe-read.py"]},
    "env.MADEIRA_PAUSE_IN_BACKGROUND": {"category": "Direct3D 9/10/11 (DXMT)",
                "title": "Pause GPU work while BCD is not active", "kind": "bool", "default": "0",
                "note": "1: Metal command buffers and presents wait from the moment BCD stops being active until it is "
                        "active again, so iOS never refuses the game's GPU work from the background (\"Device error\", "
                        "\"refused while the app was in the background\") and textures streamed meanwhile are not lost. "
                        "The game halts at its next frame and goes on when BCD comes back. Direct3D 9/10/11 and 12 "
                        "alike. Off (default): as before. Logged as [gpu-pause].",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/patch-winemetal-pause-inactive.py"]},
    "env.MADEIRA_D3D12_CAPS_BY_FAMILY": {"category": "Direct3D 12",
                "title": "Report 64-bit atomics and wave operations by GPU", "kind": "bool", "default": "0",
                "note": "1: D3D12's answers follow the GPU: 64-bit atomics (OPTIONS9, OPTIONS11) only on Apple9 GPUs "
                        "(A17 Pro, A18, M3 and later), wave operations (OPTIONS1) only from Apple7 (A14, M1). For an "
                        "engine that picks shader paths the GPU cannot run (64-bit atomics on A14-A16 and M1/M2). Off "
                        "(default): both claimed on every GPU, as before; on Apple9 and later the answers are the same "
                        "either way.",
                "sources": ["madeira-d3d12/src/pe/madeira_d3d12.c"]},
    "env.MADEIRA_DEVICE_GATE": {"category": "App & front end", "title": "Refuse games this device cannot run",
                "kind": "bool", "default": "1",
                "note": "On (default): on a GPU with Tier 1 argument buffers (A12 and older: iPhone XS, XS Max, XR, "
                        "the A12 iPads, iPad 7th generation) a game is refused with a message, and so is a 64-bit "
                        "program on a CPU without LSE atomics or LDAPR (A10); the Desktop still starts. A13 and later "
                        "pass, A13 with a one-time notice (no geometry shaders or tessellation). 0: start them "
                        "anyway; Direct3D then crashes or draws garbage on such a GPU.",
                "sources": ["app/Madeira/DeviceCapability.swift"]},
    # Build 663: the 64-bit kernel32's tick count without a fault per call (tools/patch-wine-kernel32-usd-direct.py).
    "env.MADEIRA_AUX_IAT_HEAL": {"category": "Wine core (ntdll)", "title": "Direct calls between 64-bit Windows libraries",
                "kind": "bool", "default": "1",
                "note": "On (default): a 64-bit Windows library's call into another one (kernel32's timeGetTime into ntdll's performance "
                        "counter) that took an exception on every call is pointed at its target once, at its first exception: the same code "
                        "runs, without the exception. 0 leaves every such call on the exception path. Set it in the game's own file or in "
                        "bcd.cfg; read at session start."},
    "env.MADEIRA_AUX_IAT_HEAL_CHILD": {"category": "Wine core (ntdll)", "title": "Direct library calls in programs started by another one",
                "kind": "bool", "default": "1",
                "note": "On (default, build 665): the direct calls of env.MADEIRA_AUX_IAT_HEAL also in a program that another program "
                        "started (RDR2 and GTA V Enhanced from Rockstar's launcher, Social Club's helper, a game started from Steam), which "
                        "has its own copy of ntdll. Before build 665 only the first program got them: in RDR2 about 18,000 exceptions a "
                        "second stayed, each costing the exception thread time on a performance core. 0 restores the old rule. Set it in "
                        "the game's own file or in bcd.cfg; read at session start."},
    "env.MADEIRA_USD_DIRECT": {"category": "Wine libraries", "title": "Tick count without a fault per call (64-bit)",
                "kind": "bool", "default": "1",
                "note": "On (default, build 663): every 64-bit program runs kernel32-usd.dll as its kernel32.dll, the same DLL rebuilt "
                        "from BCD's Wine source with one change: GetTickCount and GetTickCount64 read the system's shared data page "
                        "where BCD really keeps it. Before, each call read it at 0x7ffe0000, where iOS maps nothing, and took an "
                        "exception that BCD answered from the same page: RDR2 asks about 20,000 times a second, which cost a large "
                        "part of a performance core and made iOS throttle the CPU sooner. The values are the same. 0: the shipped "
                        "kernel32.dll, as before build 663. Set it in the game's own file or in bcd.cfg; read at session start.",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/build-wine-extra-dlls.sh", "tools/patch-wine-kernel32-usd-direct.py"]},
    # Round 660 (M138, owner 2026-11-15): Automatic JIT prefers BCD's own helper over an installed StikDebug once the device is paired with BCD.
    "env.MADEIRA_JIT_AUTO_BUILTIN": {"category": "App & front end", "title": "Automatic JIT prefers the built-in helper",
                "kind": "bool", "default": "1",
                "note": "On (default, build 663): with the JIT method on Automatic and StikDebug installed, BCD still enables JIT with "
                        "its own helper once this device is paired with BCD (paired here or a pairing file imported) and the helper "
                        "runs here (iOS 26 or later). If the device refuses that pairing, the same attempt goes on with StikDebug. "
                        "0: StikDebug whenever it is installed, as before build 663. A method chosen by hand is never changed.",
                "sources": ["app/Madeira/JITSetup.swift"]},
    # 2026-12-14 (build 1011): opt-in WireGuard loopback responder for Built-in StikJIT after LocalDevVPN left the App Store.
    "env.MADEIRA_WG_LOOPBACK": {"category": "App & front end", "title": "WireGuard loopback responder (Experimental)",
                "kind": "bool", "default": "0",
                "note": "Off (default): existing LocalDevVPN and StikDebug setups are untouched. 1: BCD runs a local loopback-only "
                        "WireGuard peer on 127.0.0.1:51820 (build/rppairing-ios/src/loopback.rs, boringtun) for the official App Store "
                        "WireGuard app's Loopback profile (AllowedIPs = 10.7.0.1/32) and hands it off to MadeiraJITHelper while the "
                        "debugger attaches. Toggle in Settings › JIT › Local connection.",
                "sources": ["app/Madeira/JITNetwork.swift", "app/Madeira/JITSetup.swift", "app/MadeiraJITHelper/MadeiraJITHelper.swift"]},
    # madeira-bcd (2026-10-28): the in-place External SSD folder picker fix (ExternalGamesPicker.swift).
    "external-picker-fix": {"category": "App & front end", "title": "In-place fix for the External SSD folder picker",
                "kind": "choice", "default": "auto",
                "note": "Default auto. When BCD is signed so that its bundle id differs from the certificate's App ID "
                        "(some single-App-ID profiles and paid-certificate signers), the iOS folder picker's "
                        "Open button does nothing: the system keys the folder's access on BCD's bundle id and refuses "
                        "it. auto substitutes the real App ID for the picker only (never the whole app, so JIT and the "
                        "memory host are untouched) while the External SSD picker is open, reading in place with no "
                        "copy. Installs that already work (SideStore, AltStore, Feather) are not changed. "
                        "ignore-entitlement additionally sets the picker's ignore-application-entitlement flag, a "
                        "fallback to try if auto is not enough. off keeps the old behaviour. Read when the picker opens.",
                "choices": [("auto", "On (fix the picker's identity)"),
                            ("ignore-entitlement", "On, plus ignore-entitlement fallback"),
                            ("off", "Off (no fix)")],
                "sources": ["app/Madeira/ExternalGamesPicker.swift"]},
    # madeira-bcd (owner, 2026-10-28, build 622): app/Madeira/GameRecommendationsApply.swift (BCDGraphicsTip), shown by
    # BCDLiveStore.begin; the heavy games' recommended lists set it (minBuild 622).
    "low-graphics-tip": {"category": "Windows, display & input", "title": "Graphics tip before the first start",
                "kind": "bool", "default": "0",
                "note": "1: before this game's first start BCD says once to set the game's own graphics to the lowest "
                        "preset (Very Low, or Low) and AMD FSR, where the game has it, to Performance; OK "
                        "starts the game, and the tip is not shown for it again. The recommended settings of the heavy "
                        "games set it (RDR2, GTA V, Ghost of Tsushima, God of War, the Horizons, the Spider-Man games, "
                        "Rift Apart, the Crysis remasters). 0 or unset: no tip.",
                "sources": ["app/Madeira/GameRecommendationsApply.swift", "app/Madeira/BCDLiveStore.swift"]},
    # Madeira #517 (58c8990 "ml2190"; app/Madeira/GamepadInput.swift)
    "env.MADEIRA_XINPUT_PROFILE_CHECK": {"category": "Controllers", "title": "Read a controller through its new input profile",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/GamepadInput.swift"],
                "note": "On by default: every 2 seconds, a controller whose input profile object iOS replaced is read "
                        "through the new one. The old object can keep reporting buttons with its sticks stuck at rest. "
                        "Nothing changes for a controller whose profile is the same. 0: a controller keeps the profile it "
                        "had when it joined. [xinput] lines in the log."},
    "env.MADEIRA_UPDATE_CHECK": {"category": "App & front end", "title": "Say when a newer BCD is out",
                "kind": "bool", "default": "1",
                "note": "On (default): at most once a day, a few seconds after the library first appears, BCD reads its "
                        "AltStore/SideStore source (thebcd69.github.io/bcd-games/source.json, about 7 KB) and, when the "
                        "newest release is a later build than this one, shows a small alert with OK over the library. "
                        "Nothing is blocked, downloaded or installed, and no game session is interrupted. 0: never ask.",
                "sources": ["app/Madeira/BCDUpdateCheck.swift", "app/Madeira/BCDUpdateNotice.swift"]},
    "env.MADEIRA_DESKTOP_CLOSE": {"category": "App & front end", "title": "Close and Shut Down end the Windows desktop session",
                "kind": "bool", "default": "1",
                "note": "On (default, build 652): in the Windows desktop session, the in-game menu's Close row and Start > Shut Down "
                        "end the session and return to the library. BCD asks the desktop's programs to close (Alt+F4), then stops "
                        "the session with exit code 0 and no error box when no program of yours runs 1.5 s after Close (2 s after "
                        "Shut Down); a second Close ends it although a program still runs, and so does Shut Down after 8 s. Only the "
                        "Windows desktop is touched: a library game or a BCD Dock session behaves as before. 0: Close and Shut Down "
                        "end nothing, as before (the desktop stays until BCD is swiped away in the app switcher).",
                "sources": ["app/Madeira/Library.swift", "app/Madeira/WineProcessBridge.m"]},
    "env.MADEIRA_DESKTOP_MOVABLE_ICONS": {"category": "App & front end", "title": "Movable Windows desktop icons",
                "kind": "bool", "default": "0",
                "note": "Default off (build 1006, Discord #ideas #3). 1: in the Windows desktop session, links the patched "
                        "explorer-fresh.exe so desktop shortcut icons can be dragged across the desktop, snapped to the icon "
                        "grid, and persisted across sessions under HKCU\\Software\\Wine\\Explorer\\Desktops\\Default\\IconPositions. "
                        "0: stock Wine desktop icon layout.",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/patch-wine-explorer-desktop-drag.py"]},
    "env.MADEIRA_DOCK_GAME_END": {"category": "Steam & Dock", "title": "End a Dock session when the game crashed",
                "kind": "bool", "default": "1",
                "note": "On (default): a BCD Dock session whose game's last program ended with a Windows error (an "
                        "access violation, a stack overrun, an illegal instruction, a missing DLL, a breakpoint exit "
                        "or a negative exit code) ends: when Valve's client has counted the game over, the Dock host "
                        "has finished, nothing of the game runs and the grace time passed, BCD returns to the library "
                        "and says which Windows error the game closed with. It acts only after the game is already "
                        "dead; a game that quit with exit code 0 keeps the session as before (but see "
                        "env.MADEIRA_DOCK_SHORT_EXIT_END). 0: the session stays open on the dead desktop, as before.",
                "sources": ["app/Madeira/Library.swift", "app/Madeira/DockGameEnd.swift"]},
    "env.MADEIRA_DOCK_SHORT_EXIT_END": {"category": "Steam & Dock", "title": "End a Dock session when the game closed by itself before its first picture",
                "kind": "bool", "default": "1",
                "note": "On (default, build 625): a BCD Dock game whose last program closed by itself with exit code 0 within "
                        "30 s of its start, before any frame reached the screen (it usually showed its own error box first), "
                        "ends the session like a crashed one (env.MADEIRA_DOCK_GAME_END: Valve's client counted the game over, "
                        "the Dock host finished, nothing of the game runs, the grace time passed), and BCD says it closed by "
                        "itself before it showed a picture. A game that drew frames, lived longer, or that a launcher starts "
                        "again is not touched. 0: such a session stays open on the empty desktop, as before.",
                "sources": ["app/Madeira/Library.swift", "app/Madeira/DockGameEnd.swift"]},
    "env.MADEIRA_DOCK_END_AFTER_CLEAN_EXIT": {"category": "Steam & Dock", "title": "Return to the library after a confirmed clean Dock exit",
                "kind": "bool", "default": "0",
                "note": "Experimental. Requires game frames, a clean game and Dock host exit, and no remaining game process after the grace period.",
                "sources": ["app/Madeira/Library.swift", "app/Madeira/DockGameEnd.swift"]},
    "env.MADEIRA_DOCK_GAME_END_GRACE": {"category": "Steam & Dock", "title": "Seconds to wait before ending a Dock session after the game crashed",
                "kind": "int", "default": "10",
                "note": "Default 10 (3 to 300). How long the game's last program must have been gone, with nothing "
                        "of the game running, before a crashed game ends its BCD Dock session (env.MADEIRA_DOCK_GAME_END). "
                        "A launcher that starts the game again comes back within a second in the logs; a longer wait "
                        "only helps one that takes its time.",
                "sources": ["app/Madeira/Library.swift", "app/Madeira/DockGameEnd.swift"]},
    "env.MADEIRA_MFC32": {"category": "Wine libraries", "title": "Microsoft MFC for a 32-bit game",
                "kind": "bool", "default": "0", "sources": ["app/Madeira/WineProcessBridge.m", "app/Madeira/VCRuntimeDownload.swift"],
                "note": "Default off (build 625). 1: a 32-bit game gets Microsoft's 32-bit MFC (mfc140.dll, mfc140u.dll, mfcm140.dll, "
                        "mfcm140u.dll) in its syswow64, from the copy downloaded in Settings › Visual C++ runtime › 32-bit MFC (Microsoft's "
                        "vc_redist.x86.exe; nothing else of it is used). For a game or plug-in that stops for want of mfc140u.dll "
                        "(What Lies in the Multiverse's Razer Chroma plug-in, Muv-Luv photonflowers); auto-tune adds it after such a "
                        "start. Without the download nothing is linked. MADEIRA_MFC=0 keeps it out too. Read at session start, from the "
                        "game's own lines."},
    "env.MADEIRA_OPEN_URL": {"category": "App & front end", "title": "Let Windows programs ask to open a web page",
                "kind": "bool", "default": "1",
                "note": "On (default, build 625): when a game or launcher opens a web page (a sign-in, a store or help link, a crash "
                        "report page), BCD's winebrowser.exe hands the address to BCD and BCD asks first: Open (inside BCD, the game "
                        "keeps running), Open in Safari, Copy link or Not now. Only http and https pages; nothing opens without a tap; "
                        "at most three questions a minute. 0: the program's request fails as it did before (no question).",
                "sources": ["app/Madeira/Library.swift", "bcd-openurl/openurl.c"]},
    "env.MADEIRA_WINDOWED_HINT": {"category": "Windows, display & input", "title": "Say so on screen when the game's window is larger than the screen",
                "kind": "bool", "default": "1",
                "note": "On (default, build 625): in a Windows desktop session (a Dock start), when the game's window has a title bar "
                        "and is larger than BCD's screen for 5 s after the game has drawn, the session line says for 8 s: \"The "
                        "window is larger than the screen. In the game's display settings choose Fullscreen or Borderless, WxH.\" "
                        "(the screen's size). Once per start; the log line comes either way. 0: the log line only.",
                "sources": ["app/Madeira/Library.swift", "app/Madeira/Winios/Winios.m"]},
    "env.MADEIRA_NO_INPUT_HINT": {"category": "Controllers", "title": "Say so on screen when nothing can control the game",
                "kind": "bool", "default": "1",
                "note": "On (default, build 625): when a game has drawn for 45 s with no controller, keyboard or mouse connected, "
                        "no touch control on and no finger yet on the game, the session line says for 6 s: \"No controller or "
                        "touch controls are on. Open the menu and turn on Touch controls.\" Once per start; the log line comes "
                        "either way. 0: the log line only.",
                "sources": ["app/Madeira/Library.swift"]},
    "env.MADEIRA_PAD_SYSTEM_GESTURES": {"category": "Controllers", "title": "Home and Create buttons straight to the game",
                "kind": "bool", "default": "0",
                "note": "1: for the session, a controller's Home button and its Create/Share (Options) button go to "
                        "the game at once; iOS otherwise binds them to its own gestures (the Games overlay, "
                        "screenshots, recordings) and passes them on late. iOS gets them back when the session ends. "
                        "Off (default): as before. The game's own file wins.",
                "sources": ["app/Madeira/SystemGestures.swift"]},
    "env.MADEIRA_DEFER_EDGES": {"category": "Controllers", "title": "Edge swipes reach the game first",
                "kind": "bool", "default": "0",
                "note": "1: while the on-screen controls are shown, a swipe from a screen edge goes to the game first, "
                        "and only a second swipe opens Notification Center or Control Center or goes Home, so a "
                        "thumb on a corner button stays in the game. Off (default): as before. Read once per app run.",
                "sources": ["app/Madeira/SystemGestures.swift"]},
    "env.MADEIRA_PROMOTE": {"title": "Hold the display at its maximum rate"},
    # madeira-bcd: GTA V Enhanced's Social Club (StikJITHelper.swift, process_ios.c, virtual_ios.c).
    "pool-split": {"category": "Memory & JIT pool", "title": "Split JIT pool around the main thread's stack",
                "kind": "bool", "default": "0",
                "note": "1: when the pool would shrink below its size (pool, 896 MB by default) because the main "
                        "thread's stack splits the only executable band, the free run above the stack becomes a "
                        "second debugger region and both form one pool (about 880 MB instead of 560-630 MB). Costs "
                        "the second region's size in memory. Off by default; read at launch, the game's own file "
                        "wins."},
    # ajan27 (log round 2026-10-24, thebcd69/bcd-games#16 by le0-VV): read in StikJITHelper.takeSecondRegion; Minecraft Dungeons II's list sets it.
    "pool-split-retry": {"category": "Memory & JIT pool", "title": "Split JIT pool: ask again when the second region misses",
                "kind": "bool", "default": "0",
                "note": "With pool-split on: when the second debugger region lands outside the safe range (the debugger "
                        "allocates first-fit and the free runs can change while it does), release it and ask again, up to"
                        " three attempts, plugging the lower free runs afresh each time. Without the line there is one "
                        "attempt and the pool stays one region after a miss. Costs one debugger round trip (about half a "
                        "second) per extra attempt, and the second region's memory when it is placed. Off by default; "
                        "read at launch, the game's own file wins. Restart BCD and enable JIT again after changing it."},
    "pool-page-fit": {"category": "Memory & JIT pool", "title": "Fit split pool regions to memory pages",
                "kind": "bool", "default": "0",
                "note": "With pool-split on: fit regions A/B to 16 KB pages instead of 16 MB steps, retaining small "
                        "remainders in free runs without increasing the requested pool budget. With pool-low on, "
                        "also fit region C to pages while preserving pool-low-margin. Costs the additional pages in memory. Off by default; read at "
                        "launch, the game's own file wins. Restart Madeira and enable JIT again after changing it."},
    "pool-tagged": {"category": "Memory & JIT pool", "title": "Experimental normally charged tagged JIT backing",
                "kind": "bool", "default": "0",
                "note": "Experimental: exactly 1 prepares normally charged tagged memory with an attached debugger. "
                        "Keeps pool sizes and placement unchanged and does not request a memory-accounting exemption. "
                        "Only the final accepted mappings are prepared. Preparation or cleanup failure blocks further pool attempts until BCD restarts. Requires enabling JIT again; "
                        "the game file wins. Off by default; executable compatibility and memory savings require device testing.",
                "sources": ["app/Madeira/StikJITHelper.swift", "app/Madeira/JITAllocator.c"]},
    "pool-window-cut": {"category": "Memory & JIT pool", "title": "JIT pool: keep clear of an executable window that was not held",
                "kind": "bool", "default": "0",
                "note": "Off by default (build 624). 1: when the app could not hold the 0x140000000 executable window at launch, the "
                        "free-memory census no longer offers the hole that contains it and the pool goes to the next hole, instead of "
                        "covering the window (\"BAD POOL placement ... swallows the 0x140000000 executable window\", after which the "
                        "app ended without a word: GTA V Legacy). Nothing changes when the window was held. Read at launch, the game's "
                        "own file wins; auto-tune adds it after that message."},
    "pool-pair": {"category": "Memory & JIT pool", "title": "Split JIT pool: prefer two runs above the window",
                "kind": "bool", "default": "1",
                "note": "With pool-split on: when the largest free run lies below the 0x140000000 executable window "
                        "(where the pool cannot split), the pool takes two runs above the window instead if together "
                        "they are larger (GTA V: 368 + 320 MB instead of 464 MB). Falls back to the single run if the "
                        "placement misses. On by default; 0 turns it off. Read at launch, the game's own file wins."},
    "pool-mid": {"category": "Memory & JIT pool", "title": "Split JIT pool: use the free run between the regions",
                "kind": "bool", "default": "0",
                "note": "With pool-split on: when another mapping sits between the pool's two regions and leaves a "
                        "free run of 64 MB or more there, that run becomes a third debugger region in the same pool "
                        "(RDR2 build 470: 604 MB pool, a 71 MB mapping and 213 MB free between the regions; the "
                        "DLL copies ran out and the game failed with ERR_GFX_INIT). Only from what the two regions "
                        "left of the pool size; costs that region's size in memory. Off by default (RDR2's list turns "
                        "it on); read at launch, the game's own file wins.",
                "sources": ["app/Madeira/StikJITHelper.swift", "build/ntdll-unix/virtual_ios.c"]},
    "pool-low": {"category": "Memory & JIT pool", "title": "JIT code buffers below the executable window",
                "kind": "bool", "default": "0",
                "note": "1: a free run below the 0x140000000 executable window (less pool-low-margin) "
                        "becomes a third debugger region for the emulator's code buffers, so the whole JIT pool is "
                        "left to DLL copies (GTA V: about 300 MB more). Needs the pool above the window; costs the "
                        "region's size in memory. Off by default; read at launch, the game's own file wins."},
    "env.MADEIRA_TAIL_CARVE_EXEC_CHECK": {"category": "Memory & JIT pool",
                "title": "Refuse a code buffer that cannot execute", "kind": "bool", "default": "1",
                "note": "1 (default): a new emulator code buffer whose first 16 MB hold a JIT-pool page that lost "
                        "execute permission for good is refused, and the emulator asks for half the size elsewhere "
                        "(Dead Space, Star Wars: The Force Unleashed ended there). A buffer that can execute is "
                        "granted as before. 0: every buffer is granted, as in build 575 and earlier. Read once per "
                        "session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_POOL_CLAMP_SECTIONS": {"category": "Memory & JIT pool",
                "title": "Keep a writable section inside its DLL copy", "kind": "bool", "default": "0",
                "note": "Default off. 1: the mprotect that makes a copied program's writable section (.data) "
                        "writable stops at the end of the copy. A 32-bit program whose section table claims 256 MB "
                        "(GTA Vice City's) otherwise made every JIT-pool page after the copy lose execute permission "
                        "for good, and the next DLL copy placed there could not run. Does nothing for a normal "
                        "image. Off by default because LEGO Batman 2 runs with the dead run in place. Read once "
                        "per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "exe-window-mb": {"category": "Memory & JIT pool", "title": "Room for a fixed-address program (MB)",
                "kind": "int", "default": "128",
                "note": "A program whose relocations are stripped runs only at 0x140000000; BCD keeps 128 MB there. "
                        "A larger one (Hogwarts Legacy 445 MB, Star Wars Galactic Racer 480 MB) ran into the JIT pool "
                        "and failed to start (\"failed to create main module ... c0000018\"). Up to 1024: the room "
                        "grows to this size before the pool is placed, so the pool may be smaller. 128 (default): as "
                        "before. Read when the JIT pool is made (the first game after BCD starts). Auto-tune adds 512 "
                        "after that failure.",
                "sources": ["app/Madeira/StikJITHelper.swift"]},
    "pool-low-margin": {"category": "Memory & JIT pool", "title": "Code-buffer region: MB left free below the window",
                "kind": "int", "default": "128",
                "note": "With pool-low on: how much of the free run below the executable window stays free for "
                        "programs that load there (child processes' main executables). A run with a free run at "
                        "least this large below it keeps none. 128 by default."},
    # madeira-bcd ubi-cef (build 652): Ubisoft Connect's Chromium (CEF 135, 32-bit): process-count switches for upc.exe, and the libcef.dll edit that lets them work
    # night round 2026-11-11 (the lead, on pull request #46's part 1): read through build/ntdll-unix/virtual_ios.c ios_tls_index_sync.
    "env.MADEIRA_TLS_INDEX_SYNC": {"category": "Wine core (ntdll)", "title": "Give modules their own thread-local slot",
                "kind": "bool", "default": "1",
                "note": "Default on. A Windows module with thread-local data gets its slot number from the loader; the copy of the "
                        "module that runs used to keep the file's 0, so its thread-local data shared slot 0 with the main program "
                        "(Steam's client crashed that way with the 64-bit Direct3D 9 of DXMT). 0 keeps the file's number, as up to "
                        "build 651: only to rule this change out if a game that worked before stops working. Read once per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_UBI_CEF": {"category": "Wine core (ntdll)", "title": "Ubisoft Connect's Chromium: fewer processes",
                "kind": "bool", "default": "1",
                "note": "Default on (build 652): Ubisoft Connect's browser (upc.exe) runs with --in-process-gpu "
                        "--disable-site-isolation-trials --renderer-process-limit=1 --disable-component-update and V8 "
                        "--jitless (MADEIRA_JITLESS = 0 keeps V8's JIT), each only if its command line lacks it, as BCD does "
                        "for Steam's and Social Club's browsers, and its libcef.dll is changed in memory (two bytes, only for "
                        "a build BCD has checked; any other build is left alone and the log says so) so it keeps them: "
                        "Ubisoft's CEF otherwise drops the browser's whole command line and the launcher needs more 32-bit "
                        "windows than the session has. Its helper processes are not refused. 0 turns both off. Logged as [ubi-cef].",
                "sources": ["build/ntdll-unix/process_ios.c", "build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_SC_CEF": {"category": "Wine core (ntdll)", "title": "Social Club's Chromium in one process",
                "kind": "bool", "default": "1",
                "note": "On by default; 0 turns it off. SocialClubHelper.exe runs --single-process with "
                        "PartitionAllocBackupRefPtr disabled and V8 --jitless (MADEIRA_JITLESS = 0 keeps V8's JIT), its "
                        "--type= children are refused, and a process with socialclub.dll mapped that is not the "
                        "helper (the game) gets no JIT-pool copy of libcef.dll: its load fails, as it did when the "
                        "pool was full. No effect on programs without Social Club."},
    "env.MADEIRA_SC_CEF_FLAGS": {"category": "Wine core (ntdll)", "title": "Extra SocialClubHelper.exe switches",
                "note": "Appended verbatim to SocialClubHelper.exe's command line while env.MADEIRA_SC_CEF is on, "
                        "e.g. --disable-gpu or --enable-logging=file --v=1. A --js-flags= in it gets --jitless as its "
                        "first flag (Chromium keeps only the last --js-flags=), unless MADEIRA_JITLESS = 0."},
    # ajan32/ea-cef (2026-10-24): the EA app's Chromium.
    "env.MADEIRA_EA_CEF": {"category": "Memory & JIT pool", "title": "The EA app's Chromium in one process",
                "kind": "bool", "default": "0",
                "note": "Off by default; the EA app's launcher entry sets it with env.MADEIRA_SC_PA_POOLS = 2. EADesktop.exe "
                        "runs --single-process with PartitionAllocBackupRefPtr disabled and V8 --jitless (MADEIRA_JITLESS = 0 "
                        "keeps V8's JIT), its --type= children (and EACefSubProcess.exe's) are refused, and its four 16 GB "
                        "PartitionAlloc pools get the four 16 GB slots of the address band (layout 2's holds, 4 GB really "
                        "reserved for three of them) instead of overlapping each other. No effect on any other program."},
    "env.MADEIRA_EA_CEF_FLAGS": {"category": "Memory & JIT pool", "title": "Extra EADesktop.exe switches",
                "kind": "text", "default": "",
                "note": "Appended verbatim to EADesktop.exe's command line while env.MADEIRA_EA_CEF is on, e.g. --disable-gpu "
                        "or --enable-logging=file --v=1. A --js-flags= in it gets --jitless as its first flag, unless "
                        "MADEIRA_JITLESS = 0."},
    "env.MADEIRA_EA_CEF_CMDLINE": {"category": "Memory & JIT pool", "title": "Leave EADesktop.exe's command line alone",
                "kind": "bool", "default": "1",
                "note": "0: while env.MADEIRA_EA_CEF is on, EADesktop.exe's command line is not rewritten (no --single-process "
                        "and the other switches); its --type= children are still refused. For a test of whether the EA app "
                        "takes a switch it does not know."},
    # X-Plane 12's Chromium (send log MX3R0X, build 670): the EA app's one-process Chromium for the program a game's own file names.
    "env.MADEIRA_CEF_POOL_IMAGES": {"category": "Memory & JIT pool", "title": "A program's Chromium in one process",
                "kind": "text", "default": "",
                "note": "Off unless set; needs env.MADEIRA_SC_PA_POOLS = 2. One to four program file names separated by commas, .exe at the "
                        "end: the first hosts Chromium (x-plane.exe), the others are its Chromium helpers (cefclient.exe). The host runs "
                        "--single-process with PartitionAllocBackupRefPtr disabled and V8 --jitless (MADEIRA_JITLESS = 0 keeps V8's JIT), "
                        "a --type= start of a listed program is refused, and its four 16 GB PartitionAlloc pools get the four 16 GB slots "
                        "of the address band (layout 2's holds, 4 GB really reserved for three of them) instead of overlapping each other. "
                        "No effect on any other program, and none on the EA app, which has env.MADEIRA_EA_CEF."},
    "env.MADEIRA_CEF_FLAGS": {"category": "Memory & JIT pool", "title": "Extra switches for a listed Chromium host",
                "kind": "text", "default": "",
                "note": "Appended verbatim to the command line of the program named first in env.MADEIRA_CEF_POOL_IMAGES, e.g. --disable-gpu "
                        "or --enable-logging=file --v=1. A --js-flags= in it gets --jitless as its first flag, unless MADEIRA_JITLESS = 0."},
    "env.MADEIRA_SC_PA_POOLS": {"category": "Memory & JIT pool", "title": "Room for Social Club's PartitionAlloc pools",
                "kind": "choice", "default": "",
                "choices": [("", "Off"), ("1", "Layout 1 (chrome_elf.dll only)"), ("2", "Layout 2 (chrome_elf, libcef, Oilpan)")],
                "note": "1: Wine boots with the emulator's arena at 0x7d00000000 (12 GB instead of 16 GB) and keeps "
                        "0x7c00000000 +4 GB free, so SocialClubHelper.exe's 32 GB PartitionAlloc reservation, which "
                        "must start on a 32 GB boundary, gets 0x7800000000 (20 GB of it really reserved). 2: also "
                        "libcef.dll's (0x7000000000) and Oilpan's; the JIT pool's RW alias moves to 0x7900000000. "
                        "Off by default; set it in the game's own file; read at session start."},
    # madeira-bcd: the opt-in source build of DXMT's 64-bit dxgi.dll (tools/build-dxgi-dll.sh).
    "env.MADEIRA_DXGI_SRC": {"category": "Direct3D 9/10/11 (DXMT)", "title": "DXGI built from DXMT source (IDXGIFactory7)",
                "kind": "bool", "default": "0",
                "note": "1: the game runs the 64-bit dxgi.dll the CI builds from the dxmt submodule (dxgi-src.dll): "
                        "upstream's DXMT dxgi plus IDXGIFactory7 and EnumAdapterByLuid (GTA V Enhanced stops with "
                        "ERR_GFX_D3D_NOD3D12 without Factory7). Off (default): upstream's committed dxgi.dll. Set it in "
                        "the game's own file, not for every game; read at session start."},
    "avail-phys": {"category": "Memory & JIT pool", "title": "Report the memory left before the app's limit as available",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: Windows programs' available physical memory (GlobalMemoryStatusEx) is what "
                        "remains before Madeira's memory limit instead of the phone's free memory, so Chromium "
                        "(Social Club, Steam) frees caches below 1000 MB and 400 MB left, and a game can see memory "
                        "running out. Set it in the game's own file; read at session start."},
    # madeira-bcd: the memory before the game (2026-10-09, virtual_ios.c ios_avail_phys / ios_swap_image_flush).
    "avail-phys-cef-mb": {"category": "Memory & JIT pool", "title": "Available memory Chromium sees (MB)",
                "kind": "int", "default": "0",
                "note": "0 (default): off. N: Social Club's SocialClubHelper.exe and Steam's steamwebhelper.exe see at "
                        "most N MB of available physical memory, nobody else (the game and the launcher keep the real "
                        "figure). Below 400 (e.g. 300) Chromium reports critical memory pressure every 5 s and purges "
                        "caches and garbage; 400-999 (e.g. 900), moderate every 10 s. Independent of avail-phys. Set it "
                        "in the game's own file; read at session start."},
    "swap-images": {"category": "Memory & JIT pool", "title": "Swap tier: pure-x64 DLLs and programs in the file",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the sections of pure-x64 images (with env.MADEIRA_X64_IMAGE_NOCOPY = 1: "
                        "libcef.dll, steamclient64.dll, launchers, the game exe) move to the swap tier's file once they "
                        "are read, so they stop counting against the memory limit (iOS writes them back and may drop "
                        "them). Needs swap-mb. Page edges shared with a neighbouring section stay in memory. Set it in "
                        "the game's own file; read at session start."},
    # madeira-bcd: budget-change events in dxgi-src.dll (tools/patch-dxgi-budget-events.py).
    "env.MADEIRA_DXGI_BUDGET_EVENTS": {"category": "Direct3D 9/10/11 (DXMT)",
                "title": "Tell the game when its video memory budget changes",
                "kind": "bool", "default": "0", "sources": ["tools/patch-dxgi-budget-events.py"],
                "note": "Needs env.MADEIRA_DXGI_SRC = 1. The video memory budget DXGI reports shrinks as Madeira "
                        "nears its memory limit (vram-trim-mb below it). 1: a game's budget-change event is "
                        "registered for real, signalled at once and again whenever the budget moves by 32 MB, so a "
                        "game that waits for it (Red Dead Redemption 2) reads the smaller budget and frees textures. "
                        "Off (default): the registration is refused, as before. Set it in the game's own file; read "
                        "at session start."},
    # madeira-bcd: the opt-in source build of DXMT's 64-bit d3d11.dll (tools/build-d3d11-dll.sh).
    "env.MADEIRA_D3D11_SRC": {"category": "Direct3D 9/10/11 (DXMT)", "title": "D3D11 built from DXMT source (BCD's Direct3D 11 fixes)",
                "kind": "bool", "default": "0",
                "note": "1: a 64-bit game runs the d3d11.dll the CI builds from the dxmt submodule (d3d11-src.dll) instead of "
                        "upstream's committed one: the same DXMT code plus BCD's Direct3D 11 fixes, which otherwise reach only "
                        "32-bit games (the CI compiles only the 32-bit d3d11.dll). Since build 620: CopyStructureCount without a "
                        "buffer is skipped instead of crashing the renderer (F1 2020), and render target views on a buffer are "
                        "logged and, with env.MADEIRA_BUFFER_RTV_EMPTY = 1, answered without a view (Frostbite 2 games). "
                        "Since build 652: UpdateSubresource on a staging buffer is dropped (FIFA 23), IDXGISwapChain1::SetRotation "
                        "answers the identity rotation (SDL2's Direct3D 11 renderer: The Battle for Wesnoth), a texture over "
                        "Direct3D 11's size limits gets E_INVALIDARG (The Witness) and env.MADEIRA_VIEW_PRIVATE_REF is available. "
                        "Off (default): upstream's committed d3d11.dll. A 32-bit game is not affected. Set it in the game's own "
                        "file, not for every game; read at session start. (Builds 543-619 built no d3d11-src.dll and the "
                        "switch changed nothing.) Since build 663: a constant buffer bound shorter than the shader declares reads "
                        "0 past its end and 16-bit index ranges at 2 mod 4 are realigned (env.MADEIRA_IDX_REALIGN = 0 turns that "
                        "off), as in every 32-bit game; a fullscreen swapchain's window under 160x120 gets the monitor's size; "
                        "env.MADEIRA_DXMT_FAULT_INFO works for the game."},
    # madeira-bcd (2026-11-15, owner's decision): the 64-bit DXMT set built from BCD's pin (WineProcessBridge.m; tools/build-d3d11-dll.sh,
    # build-dxgi-dll.sh, build-dxmt-src-dlls.sh; the DLLs read it in tools/patch-d3d11-src-metallib.py).
    "env.MADEIRA_DXMT_FRESH": {"category": "Direct3D 9/10/11 (DXMT)", "title": "64-bit DXMT built from BCD's source (all four DLLs)",
                "kind": "bool", "default": "0",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/patch-d3d11-src-metallib.py"],
                "note": "1: a 64-bit game runs DXMT's d3d11.dll, dxgi.dll, d3d10core.dll and winemetal.dll as BCD builds them from "
                        "its DXMT source (d3d11-src.dll, dxgi-src.dll, d3d10core-src.dll, winemetal-src.dll), and DXMT's own "
                        "shaders compiled from that source, instead of the four files upstream committed in September and "
                        "October 2026. It brings every BCD Direct3D 10/11 fix to the game (the ones env.MADEIRA_D3D11_SRC = 1 "
                        "has) and the geometry/tessellation draw fix of the internal shaders (a batch of two or more such "
                        "draws hung the GPU: Dark Souls III); in build 663 d3d10core and winemetal are the same code as the "
                        "committed ones. "
                        "Direct3D 12 games use the new dxgi.dll and winemetal.dll too. Off (default): the committed set, as "
                        "before. Set it in bcd.cfg to try it on every game, or in one game's file; read at session start. "
                        "With it, env.MADEIRA_D3D11_SRC and env.MADEIRA_DXGI_SRC change nothing. Not tried on a device yet."},
    # madeira-bcd (round 620): render target views on a buffer (tools/patch-dxmt-buffer-rtv.py; DXMT reads it).
    "env.MADEIRA_BUFFER_RTV_EMPTY": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Render target views on a buffer: no view instead of an error",
                "kind": "bool", "default": "0", "sources": ["tools/patch-dxmt-buffer-rtv.py"],
                "note": "1: when a game asks for a render target view on a buffer, which DXMT does not have, it gets S_OK and no "
                        "view instead of E_INVALIDARG, as DXVK did for Battlefield 3 and 4 until 2026-08; the game then draws "
                        "without that target. Frostbite 2 games ask for one while loading and stop with \"DirectX error ... "
                        "CreateRenderTargetView ... failed with E_INVALIDARG\" otherwise (Need for Speed: The Run). Off (default): "
                        "the error, as before; every failed view is logged as [rtv-fail]. A 64-bit game needs "
                        "env.MADEIRA_D3D11_SRC = 1 as well. Set it in the game's own file; read once per game start."},
    # madeira-bcd (round 624): the SHA extension hidden from one game (WineProcessBridge.m madeira_publish_host_probe; FEX reads the probe).
    # round 626 (agent G1 S7): read by FEX through tools/patch-fex-ios-cpuid-classic.py (a build-time patch the scan does not see)
    # build 660 (upstream merge 2026-11-14): value 2 = FEX-Emu 9365e6240 (Ryan Houdek; Madeira's fork e0f03c4e1) in full; the three bits are
    # on for every program there, opt-in here (an EA licence is bound to a hash that reads CPUID leaf 1 EDX: BCDEAMachine.swift).
    "env.MADEIRA_FEX_CPUID_CLASSIC": {"category": "x86 emulation (FEX)", "title": "Report the classic processor bits (DE, PSE)",
                "kind": "int", "default": "0",
                "choices": [("", "Off"), ("1", "DE and PSE"), ("2", "DE, PSE and 1 GB pages")],
                "note": "Default off. 1: CPUID leaf 1 reports debugging extensions (DE) and page size extension (PSE) in EDX, "
                        "as every real x86 processor since the Pentium does; the emulator reports both as missing. Burnout "
                        "Paradise's CPU check tests DE and stops with its own \"CPU Error\" box without it. 2: the same, and leaf "
                        "0x80000001 also reports 1 GB pages (from build 660). Programs cannot use "
                        "the features behind the bits, so only a program that tests them sees a difference; an EA game's licence "
                        "is asked for again when the value changes. Read once when "
                        "the game's process starts; a \"[fex-cpuid]\" line says it is on.",
                "sources": ["tools/patch-fex-ios-cpuid-classic.py"]},
    "env.MADEIRA_THREAD_FAULT_ISOLATE": {"category": "Exceptions & threads", "title": "A DLL's dying thread ends only itself",
                "kind": "text", "default": "",
                "note": "Empty: an unhandled exception in any thread ends the program, as on Windows. DLL file names, comma separated (up to "
                        "four): a thread that one of these DLLs started and that dies with an unhandled exception ends only itself, and the "
                        "program goes on (NVIDIA's GfeSDK.dll in TEKKEN 7: the SDK failed to start, and its leftover thread then used "
                        "freed memory). A \"[thread-isolate]\" line says when it acted. Read when the program starts.",
                "sources": ["build/ntdll-unix/thread_ios.c", "build/ntdll-unix/process_ios.c"]},
    "env.MADEIRA_USD_OSVERSION": {"category": "Wine core (ntdll)", "title": "Windows version in the shared data page",
                "kind": "bool", "default": "0",
                "note": "Default off: the Windows version fields of the page every Windows program can read without a call "
                        "(KUSER_SHARED_DATA: build number, product type, major and minor version, suite mask, system root) are "
                        "empty, because BCD does not run Wine's wineboot, which fills them. 1: they hold what wineboot writes for "
                        "the Windows 10 that BCD reports elsewhere (10.0.19045, a workstation). An experiment for games that read "
                        "the version there before they stop; a \"[usd-ver]\" line says it is on. Read when the session starts.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_FEX_MOFFS_RIP": {"category": "x86 emulation (FEX)", "title": "Place MOV moffs stores exactly (32-bit)",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: in 32-bit programs, the emulator records the position of each MOV moffs instruction "
                        "(a load or store with a fixed address, opcodes A0-A3) as it does for every other memory instruction. "
                        "When such a store changes code on the page that is running, the emulator then resumes at the store "
                        "itself instead of in front of it, where it ran the instructions in between a second time (Unreal "
                        "Gold's fire textures). No host instruction is added. Read once when the game's process starts; a "
                        "\"[fex-moffs]\" line says it is on.",
                "sources": ["tools/patch-fex-ios-moffs-rip.py"]},
    "env.MADEIRA_FEX_SHA": {"category": "x86 emulation (FEX)", "title": "Report a processor without the SHA extension",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/WineProcessBridge.m"],
                "note": "Default on: the program is told what the device has (the SHA extension, which every supported iPhone and iPad "
                        "has). 0: the program is told the processor has no SHA extension (CPUID leaf 7, EBX bit 29), so it runs its other "
                        "SHA-1 and SHA-256 code. For programs that carry an OpenSSL 1.0.2 whose SHA-extension routine returns with a wrong "
                        "stack pointer: Gal*Gun 2 and Hello Neighbor stopped with a jump to a garbage address right after loading "
                        "NETAPI32.DLL. Read when a program starts."},
    # madeira-bcd (round 624): DXMT's Direct3D 9 index-buffer range refresh (tools/patch-dxmt-d9-ib-range.py; DXMT reads it).
    "env.DXMT_D9_IB_RANGE": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 9: copy only the index bytes a draw reads",
                "kind": "bool", "default": "1", "sources": ["tools/patch-dxmt-d9-ib-range.py"],
                "note": "Default on (build 624): an indexed draw copies only the index bytes it reads to the GPU (it renames the buffer "
                        "first when an earlier draw read those bytes), and draws that do not read the bound index buffer skip the copy. "
                        "Before, every draw after a lock of a dynamic index buffer copied the whole buffer: Call of Duty: World at War "
                        "locked its ~1 MB index buffer about 920 times a frame, ~0.9 GB of copying a frame at 32 FPS. 0: the whole "
                        "buffer again, for a game that draws wrong with the new way. The census line \"buffer refresh per frame\" "
                        "shows the copy volume either way. Set it in the game's own file; read once per game start."},
    # madeira-bcd (Resident Evil 4, B1TDSR): DXMT's Direct3D 9 vertex-buffer range refresh (tools/patch-dxmt-d9-vb-range.py; DXMT reads it).
    "env.DXMT_D9_VB_RANGE": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 9: copy only the vertex bytes a draw reads",
                "kind": "bool", "default": "0", "sources": ["tools/patch-dxmt-d9-vb-range.py"],
                "note": "Default off. 1: a draw that is not indexed (DrawPrimitive) copies only the vertex bytes it reads to the GPU (it "
                        "renames the buffer first when an earlier draw read those bytes); indexed draws, instanced draws, draws from the "
                        "game's own memory and every stream whose stride or layout is doubtful keep the whole-buffer copy. Before, every "
                        "draw after a lock of a dynamic vertex buffer copied the whole buffer: Resident Evil 4 (2005) locked its ~3.8 MB "
                        "buffer 210 times a frame with 1 to 256 bytes each and copied 788 MB a frame, at 4 FPS. The census line \"buffer "
                        "refresh per frame\" and the log line \"[vb-range]\" show whether it acts. Set it in the game's own file; read "
                        "once per game start."},
    # madeira-bcd (round 624): an SRV's GetDesc reports the real mip count (tools/patch-dxmt-srv-getdesc-mips.py; DXMT reads it).
    "env.MADEIRA_SRV_GETDESC_RESOLVE": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Shader resource views: report the real mip count",
                "kind": "bool", "default": "0", "sources": ["tools/patch-dxmt-srv-getdesc-mips.py"],
                "note": "1: a shader resource view the game made with MipLevels = -1 (\"all mips\") reports the real count from "
                        "GetDesc, as Windows does, instead of 4,294,967,295; the Metal view is the same either way. Dark Souls III "
                        "sizes an array with that number and wrote through an empty pointer 26 s in (10 logs). Off (default): as "
                        "before; the first resolutions are logged as [srv-getdesc]. A 64-bit game needs env.MADEIRA_D3D11_SRC = 1 "
                        "as well. Set it in the game's own file; read once per game start."},
    # madeira-bcd (night round 2026-11-11, Hatred; tools/patch-dxmt-view-private-ref.py): DXMT reads it.
    "env.MADEIRA_VIEW_PRIVATE_REF": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Views hold their resource privately (reference counts as on Windows)",
                "kind": "bool", "default": "0", "sources": ["tools/patch-dxmt-view-private-ref.py"],
                "note": "1: a render target, shader resource, unordered access or depth stencil view no longer counts in the reference "
                        "count a game reads from its texture or buffer (Windows' views and DXVK's hold their resource internally), so a "
                        "game that checks that its back buffer has exactly one reference before a resize finds one. Hatred (Unreal "
                        "Engine 4.10) stops with \"BackBuffer->GetResource() has 3 refs, expected 1\" otherwise. The resource still "
                        "lives as long as one of its views. Off (default): as before. The first views are logged as [view-ref] with "
                        "the counts before and after. A 64-bit game needs env.MADEIRA_D3D11_SRC = 1 as well. Set it in the game's own "
                        "file; read once per game start."},
    # madeira-bcd (2026-10-24): no Steam game identity for one game's session (WineProcessBridge.m).
    "env.MADEIRA_STEAM_IDENTITY": {"category": "Steam & Dock", "title": "No Steam game identity for this game",
                "kind": "choice", "default": "",
                "choices": [("", "As before (Dock: none; a direct Steam start: the game's own; else a fixed one)"), ("none", "None")],
                "sources": ["app/Madeira/WineProcessBridge.m"],
                "note": "none: the session publishes no SteamAppId, SteamGameId or SteamAppPath. Outside a Dock session BCD otherwise "
                        "publishes one fixed Steam identity to every program, which made Rockstar's launcher of the Epic GTA V and RDR2 "
                        "believe it was the Steam version and stop with \"Steam failed to initialize\" (LAUNCHER_ERR_STEAM_FAILED, 113). "
                        "Unset (default): exactly as before. Set it in the game's own file; auto-tune adds it after that error in an "
                        "Epic session."},
    # madeira-bcd: DXMT's Direct3D 9 frontend for 64-bit programs (tools/build-d3d9-x64-dll.sh, WineProcessBridge.m).
    # Round 602: the default is DXMT for a game whose folder shows a 64-bit Direct3D 9 program and no Direct3D 11, DXGI or Direct3D 12
    # (BCDGraphicsDefaults.swift); this key is the game's own word, which always wins.
    "env.MADEIRA_D3D9_X64": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 9 for 64-bit games",
                "kind": "choice", "default": "",
                "choices": [("", "Automatic (DXMT when the game's folder shows a 64-bit Direct3D 9 program and no Direct3D 11, DXGI or 12)"),
                            ("dxmt", "DXMT's Direct3D 9 (Metal)"), ("wined3d", "Wine's (needs OpenGL, which BCD lacks)")],
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/build-d3d9-x64-dll.sh", "app/Madeira/BCDGraphicsDefaults.swift"],
                "note": "dxmt: a 64-bit game's d3d9.dll is d3d9-dxmt.dll, DXMT's Direct3D 9 frontend compiled for ARM64EC (the frontend the "
                        "32-bit games already use) instead of Wine's, which draws through wined3d's OpenGL backend: BCD has no "
                        "OpenGL, so Direct3DCreate9 fails (\"wined3d_adapter_gl_init Failed to get a GL context\", \"d3d9_init FAILED\") "
                        "and the game blames its resolution (Darksiders II Deathinitive Edition, PICO PARK). Unset (default, build 602): "
                        "BCD looks at the game's folder and uses DXMT's only when a 64-bit program there shows Direct3D 9 and nothing in "
                        "the folder shows Direct3D 11, DXGI or Direct3D 12 (Cult of the Lamb, Graveyard Keeper, Moonlighter, Counter-Strike 2 "
                        "and the other games that go on to Direct3D 11 keep Wine's); the log says \"[d3d9-x64] default=dxmt because ...\" "
                        "or \"default unchanged\". wined3d: Wine's d3d9.dll whatever the folder shows. Read at session start. A 32-bit "
                        "game is not affected. On success the log shows the [WineProc] link line and DXMT's [d3d9-modes] lines; auto-tune adds "
                        "the line after the OpenGL failure."},
    # madeira-bcd (round 602): crosire's d3d8to9 as a 32-bit game's d3d8.dll (tools/build-d3d8to9-dll.sh, BCDGraphicsRoutes.c).
    "env.MADEIRA_D3D8": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Direct3D 8 for 32-bit games",
                "kind": "choice", "default": "",
                "choices": [("", "Wine's (default; needs OpenGL, which BCD lacks)"), ("d3d9", "d3d8to9: Direct3D 8 on Direct3D 9 (DXMT, Metal)")],
                "sources": ["app/Madeira/BCDGraphicsRoutes.c", "tools/build-d3d8to9-dll.sh"],
                "note": "d3d9: a 32-bit game's d3d8.dll is d3d8to9.dll (crosire's d3d8to9, BSD-2-Clause), which implements Direct3D 8 on "
                        "Direct3D 9; in a 32-bit session Direct3D 9 is DXMT's, so the game draws through Metal. Wine's d3d8.dll draws "
                        "through wined3d's OpenGL backend: BCD has no OpenGL, so Direct3DCreate8 returns nothing (\"wined3d_adapter_gl_init "
                        "Failed to get a GL context\") and the game stops (GTA III, POSTAL 2, Hotline Miami, Max Payne 2). Unset (default): "
                        "Wine's d3d8.dll, as before. Set it in the game's own file, not for every game; read at session start. A 64-bit "
                        "game is not affected. The log shows the [WineProc] link line; auto-tune adds the line after the OpenGL failure of "
                        "a Direct3D 8 game it knows."},
    # madeira-bcd (round 602): FunkyFr3sh's cnc-ddraw as a 32-bit game's ddraw.dll (tools/build-cnc-ddraw-dll.sh, BCDGraphicsRoutes.c).
    "env.MADEIRA_DDRAW": {"category": "Direct3D 9/10/11 (DXMT)", "title": "DirectDraw for 32-bit games",
                "kind": "choice", "default": "",
                "choices": [("", "Wine's (default; 2D only, no scaling)"), ("cnc", "cnc-ddraw: DirectDraw 2D drawn through Direct3D 9 (DXMT, Metal) or GDI")],
                "sources": ["app/Madeira/BCDGraphicsRoutes.c", "tools/build-cnc-ddraw-dll.sh"],
                "note": "cnc: a 32-bit game's ddraw.dll is cnc-ddraw.dll (FunkyFr3sh's cnc-ddraw, MIT), a DirectDraw replacement for old 2D "
                        "games that draws their surfaces through Direct3D 9 (DXMT in a 32-bit session) or GDI, with scaling, a window or a "
                        "borderless full screen. Wine's ddraw.dll falls back to wined3d's no-3D adapter by itself when OpenGL is missing "
                        "(2D works, unscaled). Direct3D 7 (3D DirectDraw) is not covered by either. Unset (default): Wine's ddraw.dll, as "
                        "before. cnc-ddraw keeps its settings in ddraw.ini next to its DLL (C:\\windows\\syswow64\\ddraw.ini, created at "
                        "the first start); env.CNC_DDRAW_CONFIG_FILE = <path> names another. Set it in the game's own file, not for "
                        "every game; read at session start."},
    # madeira-bcd (round 602): the master switch of the default above.
    "env.BCD_D3D9_X64_AUTO": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Choose the 64-bit Direct3D 9 from the game's folder",
                "kind": "bool", "default": "1",
                "sources": ["app/Madeira/BCDGraphicsDefaults.swift"],
                "note": "0: BCD never picks DXMT's Direct3D 9 for a 64-bit game by itself; only a game's own env.MADEIRA_D3D9_X64 = dxmt line does "
                        "(the behaviour of builds 595 to 601). 1 (default): the default described at env.MADEIRA_D3D9_X64. Set it in bcd.cfg, "
                        "not for one game."},
    # madeira-bcd: the wineserver names an opened file with F_GETPATH (build/wineserver/fd_ios.c).
    "env.MADEIRA_SRV_FGETPATH": {"category": "Wine core (ntdll)", "title": "Name opened files with one call (server)",
                "kind": "bool", "default": "0",
                "sources": ["app/Madeira/WineProcessBridge.m", "build/wineserver/fd_ios.c"],
                "note": "1: the Wine server takes the path of a file it has just opened from its descriptor "
                        "(fcntl F_GETPATH) instead of realpath, which checks the path one folder at a time "
                        "(~0.5 ms a file on the device). Same resolved path; realpath stays the fallback. For "
                        "games that open many files a second (Horizon Zero Dawn's shader cache in its menu). "
                        "Off (default): realpath as before. Read at each launch; a later game of the same app run does not "
                        "inherit it."},
    "env.MADEIRA_SRV_DIRECT": {"category": "Wine server", "title": "Run simple server requests on the calling thread",
                "kind": "text", "default": "0",
                "choices": [("", "Off (default)"), ("1", "Files, handles, registry, events, semaphores"),
                            ("2", "Also waits, timers and the cursor")],
                "sources": ["build/wineserver/request_ios.c", "build/wineserver/fd_ios.c", "build/ntdll-unix/server_ios.c"],
                "note": "Default off. 1: the Wine server's simplest requests (opening files and their descriptors, "
                        "closing handles, mappings looked up, registry keys and values, events, semaphores, mutexes, "
                        "completion ports) run on the thread that asks, under the server's lock, instead of a round "
                        "trip through a pipe to the server thread: no thread switches, and the work runs on the asking "
                        "thread's core. 2: waits (select), timers and set_cursor too. Every other request goes through "
                        "the pipe as before. Horizon Zero Dawn's menu sends ~7000 requests a second. Read at each launch."},
    "env.MADEIRA_SRV_ECO_FOLLOW": {"category": "Wine server", "title": "Server thread follows ECO",
                "kind": "bool", "default": "0",
                "sources": ["build/wineserver/fd_ios.c", "app/Madeira/WineProcessBridge.m"],
                "note": "Default off. 1: while ECO is on, the Wine server thread runs at utility QoS (ECO's default "
                        "class) instead of user-interactive, so it moves to the efficiency cores with the game's "
                        "threads, and back when ECO goes off. In Horizon Zero Dawn's menu with "
                        "eco = 1 the server was the only thread left on a performance core (0.54 cores at ~3.9 GHz). "
                        "Server requests may take longer. Read at each launch."},
    "env.MADEIRA_SRV_IDLE_US": {"category": "Wine server", "title": "Server loop's longest sleep (us)",
                "kind": "int", "default": "1000",
                "sources": ["build/wineserver/fd_ios.c", "app/Madeira/WineProcessBridge.m"],
                "note": "Default 1000 (1 ms, as before); 100 to 50000. Requests and timers wake the Wine server at "
                        "once; only its socket polls and fd scans wait for this tick, so a longer one means fewer "
                        "server wake-ups while idle (1000 a second at the default) and slower readiness of network "
                        "sockets and pipes. Mostly useful with env.MADEIRA_SRV_DIRECT. Read at each launch."},
    "env.MADEIRA_SRV_FD_SOCKET": {"category": "Wine server", "title": "File descriptors through the process socket",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/server_ios.c", "build/wineserver/fd_ios.c"],
                "note": "Kill switch, default 0: a file's descriptor comes back in the server's get_handle_fd reply "
                        "(a copy the server makes; it shares this process's descriptor table), the same descriptor "
                        "without a sendmsg, a recvmsg, an fcntl and two server log lines per file. 1: through the "
                        "process socket, as before. Read once per app run."},
    "env.MADEIRA_FILE_INFO_FULL": {"category": "Wine core (ntdll)", "title": "File size queries read attributes too",
                "kind": "bool", "default": "0", "sources": ["tools/patch-wine-file-info-fstat.py"],
                "note": "Kill switch, default 0: a file's size, index or end-of-file query (GetFileSizeEx and the "
                        "like) is answered from one fstat; the two extended-attribute reads that came after it fed "
                        "only file attributes, which these queries do not return. 1: as before. Read once per app run."},
    # madeira-bcd (engine review 2026-11-18): one list of a file's extended attributes for the two names its attributes need
    # (tools/patch-wine-file-xattr-one-list.py).
    "env.MADEIRA_XATTR_ONE_LIST": {"category": "Wine core (ntdll)", "title": "List a file's extended attributes once",
                "kind": "bool", "default": "1", "sources": ["tools/patch-wine-file-xattr-one-list.py"],
                "note": "Default on. A file's Windows attributes come from two extended attributes (the reparse tag and the DOS "
                        "attributes), and each was read after its own list of the file's attribute names: two lists for every "
                        "entry of a directory listing and every attribute query. On: one list answers both names; the values, "
                        "the results and the error codes are the same. Half of a listing was the second list (Valve's CEG job "
                        "of a Dock start lists c:\\windows\\system32 about 14 times a second). 0: one list per name, as before. "
                        "Read once per app run."},
    "env.MADEIRA_DIR_BY_PATH": {"category": "Wine core (ntdll)", "title": "List directories by their full path",
                "kind": "bool", "default": "1", "sources": ["wine/dlls/ntdll/unix/file.c"],
                "note": "Kill switch, default 1: a directory is listed by its own full path and its entries are looked at by full path, so "
                        "another program of the session that moves the shared working folder cannot make a listing read the wrong directory "
                        "(Terraria stopped at \"Failed to load asset\" because of that). 0: the directory is listed through the shared working "
                        "folder, as before build 632. Read once per app run."},
    "env.MADEIRA_HEAP_EXEC_FLUSH": {"category": "Wine core (ntdll)", "title": "Flush code the program writes into an executable heap",
                "kind": "bool", "default": "1", "sources": ["tools/patch-wine-heap-exec-flush.py"],
                "note": "Kill switch, default 1 (32-bit programs): a block that an executable heap (HeapCreate with the execute flag) hands out is "
                        "flushed from the emulator's translation cache, because the program writes new code into freed bytes without telling "
                        "anyone (Wine Mono's dynamic methods; Terraria crashed after making a character). 0: no flush, as before build 632. "
                        "Read once per process."},
    "env.MADEIRA_FONT_KEYS_REPAIR": {"category": "Windows, display & input", "title": "Repair the Fonts registry values of Windows' own fonts",
                "kind": "bool", "default": "0", "sources": ["wine/dlls/win32u/font.c"],
                "note": "Default off. 1: an External Fonts entry that names a font of C:\\windows\\Fonts is dropped from that list only, and every "
                        "font of that folder that has no Fonts value gets one (DirectWrite and Direct2D read the list of Fonts values). BCD seeds "
                        "the folder with Arial, Verdana, Georgia, Courier New, Times New Roman, Trebuchet and two Japanese fonts that no value "
                        "names, so turning it on adds them to what DirectWrite offers. A session that found no fonts always leaves the Fonts "
                        "values alone. Read once per app run."},
    "env.MADEIRA_DIRCACHE": {"category": "Wine core (ntdll)", "title": "Remember directory listings for file lookups",
                "kind": "bool", "default": "0", "sources": ["wine/dlls/ntdll/unix/file.c"],
                "note": "Default off. 1: a file name that does not match in its exact case is looked up in an in-memory copy of its directory "
                        "instead of a volume query and a directory read each time (twice when the name is absent). Games that probe thousands of "
                        "absent paths while loading (Source-engine games, many others: BCD's file lookup census shows up to 95 % of a ten-second "
                        "window in lookups) get through them faster. A listing is trusted for 1 s (MADEIRA_DIRCACHE_TTL_MS) while nothing was "
                        "created, renamed, linked or deleted through Wine; after that one check of the directory decides. Read once per app run."},
    "env.MADEIRA_DIRCACHE_TTL_MS": {"category": "Wine core (ntdll)", "title": "Directory listing trust window (ms)",
                "kind": "int", "default": "1000", "sources": ["wine/dlls/ntdll/unix/file.c"],
                "note": "With MADEIRA_DIRCACHE = 1: how long a remembered listing is used without checking the directory, while no file was "
                        "created, renamed, linked or deleted through Wine. After that one stat of the directory decides whether it is read "
                        "again. 0 checks it on every lookup. Read once per app run."},
    "env.MADEIRA_SRV_LOG_ALL": {"category": "Wine server", "title": "Every per-descriptor server log line",
                "kind": "bool", "default": "0",
                "sources": ["build/wineserver/fd_ios.c", "build/wineserver/request_ios.c"],
                "note": "Kill switch, default 0: the Wine server's add_poll_user and send_client_fd log lines (one per "
                        "opened file or descriptor sent, each a formatted write to the log file on the server thread) "
                        "are written for their first 64 and then every 1000th; a failed send is always written. 1: "
                        "every line, as before. Read at each launch."},
    # madeira-bcd: WM_TIMER not starved by WM_PAINT (build/wineserver/queue_ios.c).
    "env.MADEIRA_TIMER_FAIRNESS": {"category": "Wine server", "title": "Timers run while a window keeps repainting",
                "kind": "bool", "default": "1", "sources": ["build/wineserver/queue_ios.c"],
                "note": "Default on. A thread gets its paint messages before its timers, so a window that "
                        "invalidates itself while it paints starved every timer of that thread for good: the "
                        "Rockstar Games Launcher installer, whose status text and finish page run on a timer, "
                        "stayed at \"Preparing to Install...\" after its work was done. A timer that has waited "
                        "100 ms now goes before such a paint. 0: the strict order, as before. Read once per app run."},
    # madeira-bcd sleep-kernel-apc (build 652; Far Cry 3)
    "env.MADEIRA_SLEEP_KERNEL_APC": {"category": "Synchronisation", "title": "Non-alertable sleeps run I/O completions",
                "kind": "bool", "default": "0",
                "note": "Default off (build 652). 1: a non-alertable Sleep waits in BCD's Windows server, so an I/O completion queued "
                        "for the sleeping thread (an overlapped pipe or socket read) runs during the sleep, as on Windows; otherwise it "
                        "waits until the thread next enters the server, which a thread that only sleeps never does (Far Cry 3 behind "
                        "Ubisoft Connect exited after 15 s). Sleep(0) is unchanged; each other non-alertable sleep costs one server "
                        "round trip. Set it in the game's own file; read at each sleep.",
                "sources": ["tools/patch-wine-sleep-kernel-apc.py"]},
    # madeira-bcd overlapped-system-apc (build 666; pull request #55 by bogsen, Trackmania)
    "env.MADEIRA_OVERLAPPED_SYSTEM_APC": {"category": "Synchronisation", "title": "Nonblocking I/O polls run I/O completions",
                "kind": "bool", "default": "0",
                "note": "Default off (build 666). 1: a GetOverlappedResult(Ex) poll that does not wait and finds the I/O still pending "
                        "yields once, and the yield delivers the thread's queued system I/O completions (never a user APC), so a program "
                        "that only polls sees its reads finish (UplayService under Trackmania looped otherwise). 32-bit programs and the "
                        "64-bit unix side have it built in; a 64-bit program needs env.MADEIRA_OPTIN_DLLS = kernelbase too. Read once per "
                        "process.",
                "sources": ["tools/patch-wine-overlapped-system-apc.py"]},
    # madeira-bcd woa-recheck (build 652; Ubisoft Connect)
    "env.MADEIRA_WOA_RECHECK": {"category": "Synchronisation", "title": "A 32-bit wait on an address re-checks every second",
                "kind": "bool", "default": "0",
                "note": "Default off (build 652). 1: an infinite wait on an address in a 32-bit program (SRW locks, condition variables, "
                        "WaitOnAddress) waits in one-second slices and returns when a waker already removed it but its wake-up never "
                        "arrived, a spurious wake-up its caller handles; logged as [woa-rescue]. Ubisoft Connect's browser otherwise "
                        "sometimes stopped for good on a free lock. Set it in the game's own file; read at each slice.",
                "sources": ["tools/patch-wine-woa-recheck.py"]},
    # madeira-bcd: the yield primitive (tools/patch-wine-yield-mode.py, wine/dlls/ntdll/unix/sync.c).
    "yield-mode": {"category": "Synchronisation", "title": "Yield primitive (SwitchToThread, Sleep(0))",
                "kind": "choice", "default": "", "sources": ["tools/patch-wine-yield-mode.py"],
                "choices": [("", "sched_yield (default)"), ("switch", "Switch, no priority drop"),
                            ("depress", "Bounded priority drop")],
                "note": "What a game thread's yield does. Default: sched_yield, which on iOS drops the thread to the "
                        "lowest priority until it runs again or 10 ms pass. switch hands the core to another "
                        "runnable thread and keeps the yielder's priority; depress keeps the drop but ends it after "
                        "yield-depress-ms. An experiment for games whose threads wait in yield loops (Horizon Zero "
                        "Dawn: 1-2.6 thousand yields a second, 14-18 % of runnable-thread samples in the yield "
                        "trap under the power clamp). The adaptive sleep (yield-streak, yield-sleep-us) still "
                        "comes first. Read once per app run."},
    "yield-depress-ms": {"category": "Synchronisation", "title": "Yield priority drop (ms)",
                "kind": "int", "default": "1", "sources": ["tools/patch-wine-yield-mode.py"],
                "note": "yield-mode = depress only: how long a yielding thread stays at the lowest priority at "
                        "most, 1-10 ms (default 1; sched_yield's drop lasts up to 10 ms)."},
    # madeira-bcd: ntdll-sync.dll (tools/patch-wine-ntdll-sync.py), mapped by build/ntdll-unix/loader_ios.c.
    "env.MADEIRA_NTDLL_SYNC": {"category": "Wine core (ntdll)", "title": "Cheaper locks (ntdll-sync.dll)",
                "kind": "choice", "default": "",
                "sources": ["build/ntdll-unix/loader_ios.c", "app/Madeira/WineProcessBridge.m",
                            "tools/patch-wine-ntdll-sync.py"],
                "choices": [("", "Off (default)"), ("1", "On"), ("native", "On, native lock code only")],
                "note": "Off by default since build 499: on build 498, where it was on, every 64-bit game died at "
                        "start (ARM64EC code reached the x64 lock bodies through kernel32's forwarders, and their "
                        "exit thunk had no dispatcher yet). Kept for that fix; do not turn it on for a game yet. "
                        "\"native\" dies at start the same way (RDR2, reported 2026-11-15: ucrtbase's _lock reaches "
                        "RtlEnterCriticalSection through check_icall while its bit in the EC code map is 0, and the exit "
                        "thunk jumps to address 0 before the emulator is up). "
                        "1: 64-bit sessions run ntdll-sync.dll, Wine's ntdll from the same source as the shipped "
                        "ntdll.dll (the build checks that it rebuilds it byte for byte) with cheaper SRW locks and "
                        "critical sections: same lock word and rules, but a release wakes only a waiter the word "
                        "records, no shared bookkeeping on every lock call, and a 64-bit game's uncontended lock "
                        "calls stay in the emulator (Horizon Zero Dawn: about a million SRW and 0.13 million "
                        "critical-section calls a second). native keeps the 64-bit callers on the native lock code "
                        "(one switch out of the emulator per call, as before). Unset or 0: the shipped ntdll.dll. "
                        "Read at session start; a later game of the same app run does not inherit it."},
    # madeira-bcd, from thebcd69/bcd-games#4 and thebcd69/bcd-wine#1 by mckenna654 (modified 2026-10-24): Diablo II: Resurrected's five
    # executable-section switches (build 598). All off unless the game's own file sets them.
    "env.MADEIRA_NTDLL_XSEC": {"category": "Wine core (ntdll)", "title": "Executable section views for the emulator (ntdll-xsec.dll)",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/loader_ios.c", "app/Madeira/WineProcessBridge.m", "tools/patch-wine-ntdll-xsec.py"],
                "note": "Default off. 1: a 64-bit game runs ntdll-xsec.dll instead of ntdll.dll: Wine's ntdll from the same source (the build "
                        "checks that it rebuilds the shipped ntdll.dll byte for byte) that tells the emulator about the executable views of "
                        "memory-only sections, so it runs code a program wrote through another view of the same section (use it with "
                        "env.MADEIRA_SHARED_SECTION_EXEC = 1), and that lets the emulator's check of a call target recover when the target "
                        "page cannot be read, so the program gets the fault at its own address and not at BCD's. Without ntdll-xsec.dll in "
                        "the build the shipped ntdll.dll is mapped. Wins over env.MADEIRA_NTDLL_SYNC. Logged as [ntdll-xsec], "
                        "[section-notify] and [ec-probe-fallback]. Set it in the game's own file; read at session start."},
    # madeira-bcd (round 2026-11-15, owner's decision on the frozen 64-bit DLLs): the rebuilt 64-bit Wine set (tools/build-wine-fresh-dlls.sh).
    "env.MADEIRA_WIN64_FRESH": {"category": "Wine core (ntdll)", "title": "Rebuilt 64-bit Wine libraries (experimental)",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/loader_ios.c", "app/Madeira/WineProcessBridge.m", "tools/build-wine-fresh-dlls.sh"],
                "note": "Default off. 1: the 64-bit Wine libraries of the game's session (the ARM64EC set that runs 64-bit games and the ARM64 set "
                        "of its helper programs: ntdll, kernelbase, msvcrt, user32, and the rest of the committed files) come from a rebuild of "
                        "the pinned Wine source plus BCD's patches, where the build ships one that differs from the committed file. The committed "
                        "libraries are prebuilt files no step rebuilds, so a fix in Wine's source (or one of BCD's patches: a message box "
                        "timeout, the exception dispatcher of a helper process, the vectored handler list, import and delay-load diagnostics) "
                        "reached only the 32-bit set. With the key on, each rebuilt file is used in place of the committed one of its name and "
                        "the session's ntdll is ntdll-fresh.dll (with env.MADEIRA_NTDLL_XSEC or MADEIRA_NTDLL_SYNC, the same variant built on "
                        "the rebuilt source); a library a game lists in env.MADEIRA_OPTIN_DLLS keeps its opt-in file. The rebuilt kernel32 reads the "
                        "tick count where BCD keeps it, as kernel32-usd.dll does (env.MADEIRA_USD_DIRECT = 0 keeps the committed kernel32 even "
                        "with this key on). Without the files in the "
                        "build the committed set runs and one line says so. Logged as [win64-fresh] and [WineProc] MADEIRA_WIN64_FRESH. "
                        "Read at session start; a later game of the same app run does not inherit it."},
    "env.MADEIRA_SHARED_SECTION_EXEC": {"category": "Memory & JIT pool", "title": "Executable section views keep their shared memory",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off. 1: in a 64-bit game, a view of a memory-only section (a file mapping without a file) that the game makes "
                        "executable stays the shared memory it is instead of being copied into the JIT pool, which cut it off from the other "
                        "views of the section. A game that maps one section twice, writes its code through one view and runs the other "
                        "(Diablo II: Resurrected's loader) then runs what it wrote. Execute permission stays in Wine's tables; the emulator "
                        "is told about the view by ntdll-xsec.dll (env.MADEIRA_NTDLL_XSEC = 1). Images, file-backed sections, native "
                        "ARM64EC allocations and 32-bit programs keep the pool path. Logged as [guest-section]. Set it in the game's own "
                        "file; read once per session."},
    "env.MADEIRA_NTDLL_DATA_SYNC_RANGE": {"category": "Memory & JIT pool", "title": "ntdll data patches copy only the bytes asked for",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off. 1: when a 64-bit game changes the protection of a few bytes of ntdll's own writable data "
                        "(Diablo II: Resurrected does so for one pointer slot), only those bytes are copied from the loaded image to the copy "
                        "ntdll runs from. Before, the whole page was copied, which also wrote zeros over live callbacks stored next to the "
                        "slot in the running copy. Everything outside ntdll's .data is synced as before. Logged as [ntdll-data-sync]. "
                        "Set it in the game's own file; read once per session."},
    "env.MADEIRA_FAULT_LOOP_GUEST_PROGRESS": {"category": "Exceptions & threads", "title": "A run of breakpoints at different addresses is not a stuck thread",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"],
                "note": "Default off. 1: the loop breaker (50 faults at one place with no progress end the thread: \"[fault-stuck] BREAKING "
                        "LOOP\") no longer counts breakpoint traps (int3) of a game that run at different addresses of its own code as one "
                        "stuck fault, because the emulator raises all of them from the same host instruction. A trap at the same game "
                        "address again, a fault outside the emulator's frame and every memory fault count as before. Logged as "
                        "[fault-progress]. Set it in the game's own file; read once per session."},
    "env.MADEIRA_D2R_PROBE_RECOVERY": {"category": "Wine core (ntdll)", "title": "Emulator call-target check recovers from an unreadable page (experimental)",
                "kind": "bool", "default": "0",
                "sources": ["tools/patch-wine-ntdll-xsec.py"],
                "note": "Default off; used with env.MADEIRA_NTDLL_XSEC = 1. 1: when the emulator's own check of a call target (it reads the "
                        "first bytes of the target to recognise a jump sequence) cannot read the target page, the call continues at the "
                        "emulator's ordinary entry with the page left protected, so the game gets the fault at its own address. Only for the "
                        "emulator build whose first instructions are exactly the ones this was written for. Experimental: it does not "
                        "establish that any game runs. Logged as [ec-emulator-probe-fallback]. Set it in the game's own file; "
                        "read at session start."},
    # madeira-bcd: ucrtbase-x64math.dll (tools/patch-wine-ucrtbase-x64-math.py, linked by WineProcessBridge.m).
    "env.MADEIRA_UCRT_X64_MATH": {"category": "Wine core (ntdll)", "title": "floor and sqrt as x64 code (ucrtbase)",
                "kind": "bool", "default": "0",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/patch-wine-ucrtbase-x64-math.py"],
                "note": "1: the game runs ucrtbase-x64math.dll as ucrtbase.dll, Wine's ucrtbase whose floor and sqrt "
                        "exports are x64 code, so a 64-bit game's calls to them stay in the emulator instead of "
                        "crossing to the native code and back (Horizon Zero Dawn: 2-4 million such calls a second). "
                        "Same results; a negative or NaN sqrt still goes to Wine's native sqrt. Off (default): the "
                        "shipped ucrtbase.dll. Set it in the game's own file; read at session start."},
    # madeira-bcd: ios_vcrt_arm64_key_publish (build/ntdll-unix/server_ios.c).
    "env.MADEIRA_VCRT_ARM64_KEY": {"category": "Wine core (ntdll)", "title": "ARM64 Visual C++ runtime marker (Unreal bootstrap)",
                "kind": "text", "default": "",
                "sources": ["build/ntdll-unix/server_ios.c"],
                "note": "1: the session has the ARM64 Visual C++ 2015-2022 redistributable's \"Installed\" marker, "
                        "HKLM\\SOFTWARE\\Microsoft\\VisualStudio\\14.0\\VC\\Runtimes\\arm64 (also under Wow6432Node), "
                        "with version 14.44.35211.0, or the VC++ runtime's own version when that is newer; a version such as "
                        "14.50.35717 writes that one. The keys are "
                        "volatile (not saved with the prefix) and a key the prefix already has is left alone. For Unreal "
                        "Engine's bootstrap program (Denshattack_Proto.exe, FFRS.exe), an x64 program that sees an ARM64 "
                        "machine and stops with \"Microsoft Visual C++ 2015-2022 Redistributable (arm64)\" (exit "
                        "0x2329). Off (default): nothing written. Set it in the game's own file; read at session start. "
                        "Not tried on a device yet."},
    # madeira-bcd: kernelbase-fibertrace.dll (tools/patch-wine-kernelbase-fibertrace.py, linked by WineProcessBridge.m).
    "env.MADEIRA_DXMT_FAULT_INFO": {"category": "Debugging / logs", "title": "Name the DXMT encoder of a GPU fault or hang",
                "kind": "bool", "default": "0",
                "sources": ["tools/patch-dxmt-d3d11-fault-info.py"],
                "note": "1: DXMT's command buffers are created with encoder execution status and every render, compute "
                        "and blit encoder gets a label (rp#<seq> <w>x<h> cmds=<n> gs=<0|1> ts=<0|1> ...); after "
                        "\"Device error at frame N\" a [fault-enc] line names the faulted, affected and unknown encoders. "
                        "For D3D9/10/11 games that hang or fault the GPU (GTA V Legacy at Story Mode, build 546). A "
                        "diagnostic with some GPU cost; off (default): unchanged. Set it in the game's own file. A 64-bit "
                        "Direct3D 10/11 game needs env.MADEIRA_D3D11_SRC = 1 or env.MADEIRA_DXMT_FRESH = 1 (build 663; before "
                        "that only 64-bit Direct3D 9 had it); a 32-bit game gets the labels, not the [fault-enc] line."},
    "env.MADEIRA_WG_VPROC": {"category": "Media", "title": "BCD's video converter (Unity cutscenes)",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/winegstreamer_vproc_ios.c", "build/ntdll-unix/winegstreamer_unixlib_ios.c"],
                "note": "Default off. 1: Wine's Video Processor (msvproc) converts a decoded video picture (NV12, YV12, I420) "
                        "into the format the game asks for (RGB32, ARGB32, ABGR32, YUV) on BCD's unix side. Unity's video player needs it: "
                        "without it every cutscene stays black (WindowsVideoMedia error 0xc00d5212; Power Drill Massacre, Silksong). "
                        "A 64-bit game also needs env.MADEIRA_WG_64BIT = 1 and env.MADEIRA_OPTIN_DLLS = msvproc. No scaling: a size change "
                        "is refused. Read once a session. Logged as [vproc] lines."},
    "env.MADEIRA_WG_64BIT": {"category": "Media", "title": "BCD's media decoders for a 64-bit game",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/virtual_ios.c", "build/ntdll-unix/winegstreamer_unixlib_ios.c",
                            "build/ntdll-unix/winegstreamer_wmv_ios.c", "build/ntdll-unix/winedmo_unixlib_ios.c"],
                "note": "Default off. 1: winegstreamer.dll in this (64-bit) game runs on BCD's own unix side, which "
                        "decodes WMA and, with the DLLs of env.MADEIRA_OPTIN_DLLS = mfasfsrcsnk,wmvdecod,wmadmod, "
                        "Windows Media Video (wmv1, wmv2, wmv3, VC-1) from an ASF file: Resident Evil 2's cutscenes, "
                        "which ended the game at its first one (build 579). 32-bit games have it already; without "
                        "the line a 64-bit game keeps the stub table (every media call answers STATUS_NOT_SUPPORTED). "
                        "Set it in the game's own file; read at session start. Logged as [wmv] and [winedmo] lines."},
    "env.MADEIRA_MSIEXEC_DUAL_ARCH": {"category": "App & front end", "title": "Use separate 32-bit and 64-bit MSI workers",
                "kind": "bool", "default": "0", "sources": ["app/Madeira/WineProcessBridge.m"],
                "note": "Opt-in. Use an ARM64EC MSI worker for 64-bit installer actions and keep the i386 worker for 32-bit actions. Enable for the affected installer session. The log reports the selection as [msiexec-dual]."},
    "env.MADEIRA_SHELL32_NAVPANE": {"category": "Wine libraries", "title": "Guard Explorer's folder-window close",
                "kind": "bool", "default": "0", "sources": ["app/Madeira/WineProcessBridge.m"],
                "note": "Opt-in. Use the native ARM64 shell32 build with a guard for closing an Explorer folder window after its navigation pane failed to open. Read at session start. The log shows [shell32-navpane] when the guard is linked."},
    "env.MADEIRA_OPTIN_DLLS": {"category": "Wine libraries", "title": "Give the game more of Wine's DLLs",
                "kind": "text", "default": "",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/build-wine-extra-dlls.sh",
                            "tools/patch-wine-setupapi-devinst-lock.py", "tools/patch-wine-mfasfsrcsnk-winedmo.py",
                            "tools/patch-wine-dxdiagn-directshow.py", "tools/patch-wine-combase-implicit-mta.py", "tools/build-dxcompiler.sh", "tools/build-icu-optin.sh"],
                "note": "A comma-separated list (dxva2, evr, xpsprint, sfc, sfc_os, tbs, twinapi.appcore, setupapi): each named DLL, which BCD ships as "
                        "<name>-optin.dll and never for every game, runs as <name>.dll for this game. For a program that "
                        "imports one and exits at once with c0000135 (\"Library dxva2.dll ... not found\"; Fort Solis, "
                        "DRAGON BALL Sparking! ZERO; sfc,sfc_os,tbs for Diablo II: Resurrected, sfc.dll forwards to sfc_os.dll; twinapi.appcore for Senua's Saga: Hellblade II, whose XCurl.dll imports api-ms-win-core-psm-appnotify-l1-1-0.dll, which Wine maps to it). Programs that load these DLLs optionally keep running without them. "
                        "setupapi is the one name BCD already ships for every game: setupapi-optin.dll is the same DLL "
                        "with a lock round its list of device nodes, for a game whose controller library and main thread "
                        "list devices at the same moment (Dying Light crashed in setupapi.dll on build 576); without the "
                        "line the shipped setupapi.dll runs. mfasfsrcsnk, wmvdecod and wmadmod are Wine's ASF byte stream handler "
                        "and the WMV and WMA decoders behind it, for a program that plays Windows Media Video through "
                        "Media Foundation (Resident Evil 2's cutscenes: c0000135 for mfasfsrcsnk.dll); they need "
                        "env.MADEIRA_WG_64BIT = 1 as well, which gives a 64-bit game BCD's decoders. "
                        "oledlg, fwpuclnt and sensapi are three small system DLLs the 64-bit set lacked (the 32-bit set has them): a program "
                        "that imports oledlg.dll (Digimon Story Cyber Sleuth), fwpuclnt.dll (FINAL FANTASY XV) or SensApi.dll (Borderlands 3's voice "
                        "library, whose missing import raised UE4's delay-load exception) ended at once with c0000135. ddraw is Wine's DirectDraw for a 64-bit "
                        "program that imports it (Dying Light's renderer, rd3d11_x64_rwdi.dll: \"Cannot initialize renderer\"). msi, mspatcha, odbccp32, sxs and "
                        "rstrtmgr are what the EA app's 64-bit background service imports (msi.dll and RstrtMgr.dll, msi.dll the other three); "
                        "without them the service never starts and the MSI rolls back with 1627. gamingtcui is what Forza Horizon 4's program imports as "
                        "api-ms-win-gaming-tcui-l1-1-0.dll (c0000135 at once; build 620). qwave is Windows' quality-of-service library, which the Discord Social SDK "
                        "plugin of a Unity game imports (Bloons TD 6: the game ended with \"Unable to load DLL 'discord_partner_sdk'\", build 623). "
                        "xinputuap is Windows 10's XInput for modern apps (Dead or Alive 6, build 630) and httpapi Windows' HTTP server API, which "
                        "cpprest imports (GrandChase, build 630). dbgcore is no file of its own: an Unreal game's bundled dbghelp.dll forwards its "
                        "minidump function to dbgcore.dll, and the line links that name to BCD's dbghelp.dll (build 630). "
                        "dxdiagn is Wine's DxDiag provider, which the prefix registers at system32\\dxdiagn.dll; a 64-bit program that asks for it "
                        "got none (Far Cry 4's hardware detection, which then read a null result; build 652). List it with ddraw, which it imports. "
                        "msvcp_win (DRAGON BALL FighterZ's GameChat2.dll), bluetoothapis (Dolphin's bthprops.cpl), gameinput (Assassin's Creed Black Flag "
                        "Resynced), ntdsapi (Sony's PsPcSdk.dll in Ghost of Tsushima Director's Cut, listed with tbs), mfplay (Unreal's media player: "
                        "\"Failed to load mfplay.dll\"), avicap32 (Football Manager 2020's fm.exe) and coremessaging (Momo Game's program) are libraries a 64-bit program imports that only the "
                        "32-bit set had (build 652). combase is the second name BCD ships for every game: combase-optin.dll is the same DLL, and a thread "
                        "that never started COM, where no thread of the process made a shared (multithreaded) apartment, uses one that is created for it "
                        "instead of failing with CO_E_NOTINITIALIZED (Unreal Engine 5's loading thread asks for the audio device that way and calls through the "
                        "empty answer: Meccha Chameleon, Hubert; build 652). "
                        "dxcompiler is not one of Wine's: dxcompiler-optin.dll is Microsoft's open-source DirectX Shader Compiler (DXC 1.9), which BCD "
                        "builds for 64-bit (x86-64) programs. A program that compiles Direct3D 12 shaders at run time and looks for dxcompiler.dll uses "
                        "it instead of the old FXC compiler: wgpu games (skate. 2 PC port) do, and Wine's FXC cannot compile the Shader Model 5.1 "
                        "sampler array every wgpu shader with a texture declares (\"E5017: ... Shader model 5.1+ resource array\"; build 663). "
                        "mscms is Windows' colour management, which the Adobe AIR runtime's Adobe AIR.dll imports with msi.dll (Brawlhalla; build 668). "
                        "icuuc and icuin are ICU (the International Components for Unicode: collation, text encodings, time zones, break iterators), which BCD "
                        "builds for 64-bit programs, as Windows 10 and newer have it in System32: a Qt 6 program's Qt6Core.dll imports both and without them "
                        "ended at once with c0000135 (\"Library icuuc.dll ... not found\"; Bloodborne's PySide6 launcher, Anki, the Albion launcher; build 708). "
                        "List both (icuin alone brings icuuc along). "
                        "An earlier session's links are removed when a name is gone. "
                        "Set it in the game's own file; read at session start. Auto-tune adds dxva2, xpsprint, oledlg, fwpuclnt, sensapi, gamingtcui, qwave, "
                        "xinputuap, httpapi, dbgcore, setupapi, dxdiagn, msvcp_win, bluetoothapis, gameinput, ntdsapi, mfplay, avicap32, coremessaging, combase, dxcompiler, mscms and (with "
                        "env.MADEIRA_WG_64BIT = 1) mfasfsrcsnk,wmvdecod,wmadmod after their failures. For a Qt 6 program that stops on icuuc.dll it adds icuuc,icuin (build 708)."},
    # round 669 (agent B S7; Doki Doki Literature Club N8E7GN): tools/patch-wine-loader-import-appdir.py
    "env.MADEIRA_IMPORT_APPDIR": {"category": "Wine libraries", "title": "Look for a missing library in the program's own folder",
                "kind": "bool", "default": "0",
                "sources": ["tools/patch-wine-loader-import-appdir.py"],
                "note": "Default off (build 669). 1: when a module the program loads (a Python .pyd, a plug-in in a subfolder) imports a "
                        "library the loader does not find, it looks once more with the program's own folder first. Doki Doki Literature "
                        "Club's font and image modules import SDL2_ttf.dll and SDL2_image.dll, which sit next to its program, and the "
                        "loader looked only in the module's folder, the current folder and Windows' folders. Every such miss is "
                        "named in the log as [import-miss] with or without the key. Read once per process."},
    # Round 677 (agent G3 S1; the owner's decision of 2026-11-19): value 2, read by tools/patch-dxmt-bc-half.py's code in d3d11-src.dll.
    "env.MADEIRA_MIP_CLAMP_AUTO": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Shrink textures near the memory limit",
                "note": "Unset: on in 32-bit games, off in 64-bit ones. 1: while the game is within 1.5 GB of its memory limit "
                        "(d3d11.mipClampAutoMB), block-compressed textures with a side of 1,024 px or more are created without their "
                        "largest level. 2 (from build 681 on a GPU that cannot sample BC textures, A13-A16 iPhones, where a 64-bit game "
                        "runs d3d11-src.dll for it; any other device keeps the committed d3d11.dll, which reads 2 as 1): the same from "
                        "256 px, and a single-level BC1, BC2, BC3 or BC7 texture created with its data is kept at half its width and "
                        "height ([bc-half] in the log; such a texture looks blurrier). 0: off. Read once per process."},
    "env.MADEIRA_WINTYPES": {"category": "Wine libraries", "title": "Give the game Wine's wintypes.dll",
                "kind": "bool", "default": "0",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/build-wine-extra-dlls.sh"],
                "note": "1: the game runs wintypes-optin.dll as wintypes.dll, Wine's own Windows Runtime types "
                        "library, for a program that imports it (or api-ms-win-core-winrt-robuffer-l1-1-0.dll, which "
                        "maps to it) and exits at once with c0000135: Unity IL2CPP games such as Megabonk. BCD ships "
                        "no 64-bit wintypes.dll for every game: Steam's web helper loads it optionally and works "
                        "without it. An earlier session's link is removed when the line is gone. Set it in the "
                        "game's own file; read at session start. Auto-tune adds it after that failure."},
    "env.MADEIRA_X64_MACHINE": {"category": "Wine core (ntdll)", "title": "Tell 32-bit programs the machine is x64",
                "kind": "bool", "default": "0", "sources": ["tools/patch-wine-x64-machine.py"],
                "note": "1: a 32-bit program that asks which machine is native (IsWow64Process2, the PROCESSOR_ARCHITEW6432 "
                        "variable) hears AMD64 instead of ARM64. For BeamNG.drive's launcher, which on an ARM64 answer starts "
                        "its native ARM64 build (BinArm64) and ends with c0000135 (D3DCOMPILER_47.dll, which BCD's native "
                        "ARM64 set does not have); on an AMD64 answer it starts the x64 build. Programs that never ask see "
                        "no change, and what WoW64 itself reads is unchanged. Set it in the game's own file; read at "
                        "session start. Auto-tune adds it after that failure. [x64-machine] in the log names each "
                        "answer given."},
    "env.MADEIRA_TINY_WINDOW_FIX": {"category": "Windows, display & input", "title": "Size a tiny game window to the screen",
                "kind": "bool", "default": "0", "sources": ["build/win32u-unix/driver_ios.c"],
                "note": "1: a window a Direct3D swapchain presents into, whose client area stays under 160x120 for 3 seconds while "
                        "the swapchain draws 320x200 or more into it, is sized to the virtual screen (at most twice per window). "
                        "American Truck Simulator opens as a 132x38 window that way (its picture is 1024x768) and nothing ever "
                        "sizes it; on Windows a fullscreen swapchain does, and so does DXMT's fullscreen path (a client area "
                        "under 160x120, no switch) in a 64-bit game on d3d11-src.dll (env.MADEIRA_D3D11_SRC = 1 or "
                        "env.MADEIRA_DXMT_FRESH = 1) from build 663 (builds 578-662 compiled it into no DLL that called it); "
                        "this line covers a swapchain that never asks for fullscreen. Needs a desktop (Dock) session. Without it the log says [tiny-win] once and nothing "
                        "changes. [win-create] in the log shows what size each program asked its window for. Set it in the "
                        "game's own file; read at session start."},
    "env.MADEIRA_WER": {"category": "Wine libraries", "title": "Give the game Wine's wer.dll",
                "kind": "bool", "default": "0",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/build-wine-extra-dlls.sh"],
                "note": "1: the game runs wer-optin.dll as wer.dll, Wine's own Windows Error Reporting library, for "
                        "a program that imports it and exits at once with c0000135 (\"Library wer.dll ... not found\"; "
                        "Hello Neighbor, an Unreal Engine 4 game). BCD ships no wer.dll for every game: Wine's has "
                        "68 unimplemented exports, so only a game with this line gets it, and an earlier session's "
                        "link is removed when the line is gone. Set it in the game's own file; read at session start. "
                        "Auto-tune adds it after that failure."},
    "env.DOTNET_EnableWriteXorExecute": {"category": "Memory & JIT pool", "title": "Write-xor-execute memory for .NET 7+ games",
                "kind": "bool", "default": "1",
                "sources": ["build/tools/autotune_rules.py"],
                "note": "Read by the game's own .NET runtime (self-contained .NET 7 and later: hostfxr.dll, coreclr.dll), "
                        "not by BCD. On (the runtime's default): the runtime keeps its code in two views of one memory "
                        "section, one it writes and one it runs. BCD gives the executable view a separate copy, so the "
                        "two differ and the runtime stops with \"CLR: Assert failure ... m_pRegionToGenTableImmediate\" "
                        "(exit c0000602; Quaver). 0: the runtime uses plain executable memory, which BCD serves as it "
                        "serves Wine Mono's JIT. Set it in the game's own file; read when the game starts. Auto-tune "
                        "adds it after that failure."},
    "env.DOTNET_GCRegionRange": {"category": "Memory & JIT pool", "title": "Address range of a .NET game's garbage collector heap",
                "kind": "text", "default": "",
                "sources": ["build/tools/autotune_rules.py"],
                "note": "Read by the game's own .NET runtime (.NET 7 and later, 64-bit), not by BCD. The size, in bytes and "
                        "in hexadecimal, of the virtual address range its garbage collector reserves up front for the heap "
                        "(reserve only, nothing is committed); empty: the runtime's default of 256 GB. No 256 GB range fits "
                        "BCD's address map, whose largest free gap is 32 GB, so the runtime stops at start with \"GC heap "
                        "initialization failed with error 0x8007000E\" (Unrailed! 2: Back on Track). 400000000 is 16 GB: "
                        "Microsoft's documented advice for this failure is two to five times the heap's committed size, or "
                        "two times the physical memory the process has when that is unknown (BCD reports 8 GB at most), "
                        "and the range fits the 32 GB gap. A range too small ends in an out-of-memory error once the heap "
                        "outgrows it. Set it in the game's own file; read when the game starts. Auto-tune adds it after "
                        "that failure."},
    # round 707 (agent G2 S6; Project Zomboid): auto-tune's next experiment for a Java runtime that dies after its first G1 collection.
    "env.JAVA_TOOL_OPTIONS": {"category": "Memory & JIT pool", "title": "Java runtime options read first (JAVA_TOOL_OPTIONS)", "kind": "text",
                "default": "",
                "note": "Default empty. Read by the game's own Java runtime before its command line and before env._JAVA_OPTIONS, so a game's own "
                        "options (Project Zomboid's -XX:-UseZGC) stay as they are. Auto-tune adds -XX:+UseSerialGC -Xmn1g -Xms1536m after a "
                        "Java fatal error that came right after the first G1 collection (jvm-fatal-error-after-first-gc): the simple collector "
                        "with a large young generation puts the first collection minutes away. Read when the game starts.",
                "sources": ["build/tools/autotune_rules.py"]},
    "env._JAVA_OPTIONS": {"category": "Memory & JIT pool", "title": "Options of a Java game's runtime (JVM)",
                "kind": "text", "default": "",
                "sources": ["build/tools/autotune_rules.py"],
                "note": "Read by the game's own Java runtime, not by BCD (after the command line, so it wins). -XX:-UseZGC turns "
                        "ZGC off: that collector reserves its heap at a fixed base of 4 TiB and up, which BCD's 512 GB address "
                        "map does not have, so Project Zomboid's JVM exits at start after 12,230 refused reservations; the "
                        "default collector reserves its heap low. Set it in the game's own file; read when the game starts. "
                        "Auto-tune adds it after that failure."},
    "env.MADEIRA_FIBER_TRACE": {"category": "Debugging / logs", "title": "Log the fiber calls (kernelbase)",
                "kind": "bool", "default": "0",
                "sources": ["app/Madeira/WineProcessBridge.m", "tools/patch-wine-kernelbase-fibertrace.py"],
                "note": "1: the game runs kernelbase-fibertrace.dll as kernelbase.dll, Wine's kernelbase that logs "
                        "[fiber-trace] lines: each fiber created, converted or deleted, a summary every 2 s (fibers "
                        "running, parked, never run; switches; overlapped reads and completion-port entries), each "
                        "fiber parked for 3 s or more with the x64 calls on its stack, wrong switches, and every "
                        "fiber at an unhandled exception. For games that stop with a fiber error (Microsoft Flight "
                        "Simulator 2024: \"FiberError\"). Also, fibers or not, an unhandled C++ exception's thrown "
                        "types, what() for a std::exception, the object's vftable and the x64 calls that threw it "
                        "(a game whose own crash handler says \"Unknown exception\"). A diagnostic; off (default): the shipped kernelbase.dll. "
                        "Set it in the game's own file; read at session start."},
    # madeira-bcd: lean periodic diagnostics (build/ntdll-unix/server_ios.c, virtual_ios.c).
    "env.MADEIRA_LEAN_DIAG": {"category": "Debugging / logs", "title": "Lean diagnostics (no thread-suspending samplers)",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/server_ios.c", "build/ntdll-unix/virtual_ios.c"],
                "note": "1: the samplers that suspend threads stop ([thread-sample] bursts every 20 s, the guest RIP "
                        "profile behind [rip-profile] and [cpu-split], [wprof]); the warmer's address-space walks "
                        "([phys-map], slot and window inventory) run every ~10 min instead of every minute, its zone "
                        "check and allocation probe every minute instead of every 2 s; mprotect_exec's per-call ERR "
                        "line is kept for the first 200 calls, then every 1000th. [xp], [xp-t], [xp-api] and "
                        "[sync-census] keep their rates. Off (default): every diagnostic as before. Read at session start."},
    # madeira-bcd: the runtime's native helper threads at utility QoS (build/ntdll-unix/thread_ios.c).
    "env.MADEIRA_ECO_NATIVE": {"category": "Wine core (ntdll)", "title": "Runtime helper threads on efficiency cores",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/thread_ios.c", "build/ntdll-unix/virtual_ios.c",
                            "build/ntdll-unix/signal_arm64_ios.c"],
                "note": "1: the JIT-pool warmer (page warming and the periodic memory walks) and the stale-pointer "
                        "healer run at utility QoS, on the efficiency cores, ECO on or off; neither does work a frame "
                        "waits for. The wineserver thread, the exception thread, audio and the interface keep their "
                        "QoS. Off (default): they keep the QoS they were created with. Read at session start."},
    # madeira-bcd: the power probe (build/ntdll-unix/server_ios.c ios_power_probe_tick).
    "env.MADEIRA_POWER_PROBE": {"category": "Debugging / logs", "title": "Log GPU and device power every 5 s",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/server_ios.c"],
                "note": "1: every 5 s a [power] line next to [xp]'s CPU energy: the GPU energy and time the driver "
                        "charged to the app's coalition, the SoC's Energy Model counters (IOReport) and the battery's "
                        "voltage and current (the whole device while unplugged), each source named unavailable once "
                        "when the system gives nothing; and [power-t], the threads that used the most energy. Off "
                        "(default): nothing is read. Needs the [xp] sampler. Read at session start."},
    # ajan27 (log round 2026-10-24, thebcd69/bcd-games#16 by le0-VV): the sampler is ios_recovery_log_admit (loader_ios.c), the ILL one ios_ill_diag_admit.
    "env.MADEIRA_RECOVERY_LOG_SAMPLE": {"category": "Debugging / logs", "title": "Sample routine instruction recovery logs",
                "kind": "bool", "default": "0",
                "sources": ["build/ntdll-unix/loader_ios.c", "build/ntdll-unix/signal_arm64_ios.c"],
                "note": "Default off: recovery diagnostics are unchanged. 1 keeps the first 16 and every 1024th of FEX's "
                        "five debug records about each recovered invalid instruction (exception C000001D, \"Reconstructing"
                        " context\", \"pc:\", \"Rethrowing onto guest stack\", \"Passing through exception\"), and the first 8 "
                        "and every 1024th ILL report at its shared trap. Other exceptions, access violations and unknown "
                        "records stay. Only log output changes, nothing is delivered differently; for a game that "
                        "recovers thousands of them a second (Minecraft Dungeons II). Read before guest threads start. "
                        "Restart BCD after changing it."},
    # madeira-bcd: the frame-cap power governor (build/ntdll-unix/server_ios.c ios_fps_gov_step,
    # madeira-d3d12 Present, tools/patch-winemetal-fps-cap.py).
    "env.MADEIRA_FPS_CAP": {"category": "Windows, display & input", "title": "Fixed frame cap (fps)",
                "kind": "int", "default": "",
                "sources": ["build/ntdll-unix/server_ios.c", "madeira-d3d12/src/pe/madeira_d3d12.c",
                            "tools/patch-winemetal-fps-cap.py"],
                "note": "Unset (default): no cap beyond the FPS limit. 10-120: frames start at most N times a second for "
                        "the whole session: a Direct3D 12 game's thread waits after each Present, a DXMT game's encode "
                        "thread before each present (a timed kernel wait, not a spin). Any value, e.g. 20 or 24, unlike "
                        "the FPS limit's 30/40/60; the lower of the two applies. While it is set, env.MADEIRA_FPS_GOV_MW "
                        "is ignored. Needs the [xp] sampler (MADEIRA_PROBES not 0). Read at session start."},
    "env.MADEIRA_FPS_GOV_MW": {"category": "Windows, display & input", "title": "Hold CPU power with a frame cap (mW)",
                "kind": "int", "default": "",
                "sources": ["build/ntdll-unix/server_ios.c", "madeira-d3d12/src/pe/madeira_d3d12.c",
                            "tools/patch-winemetal-fps-cap.py"],
                "note": "Unset (default): off. N: while the game presents, the process's CPU power ([xp]'s energy) is "
                        "held at N mW on average by moving a frame cap between 60, 40, 30, 24 and 20 fps (at most one "
                        "step per 3 s; held while nothing presents). Unlike env.MADEIRA_POWER_GOV_MW it moves no thread "
                        "to the efficiency cores. Menus and loading at 3-4 W fill the budget after which iOS clamps the "
                        "CPU; e.g. 1500 keeps a 60 fps menu near 30-40 fps. [fps-gov] lines every 10 s. "
                        "env.MADEIRA_FPS_GOV_MIN / _MAX (20 / 60) bound the cap, _BAND_MJ (1500) is the energy the "
                        "average may drift before it moves. Needs the [xp] sampler. Read at session start."},
    "env.MADEIRA_FPS_GOV_MAX": {"category": "Windows, display & input", "title": "Frame-cap governor: highest cap (fps)",
                "kind": "int", "default": "60", "sources": ["build/ntdll-unix/server_ios.c"],
                "note": "Only with env.MADEIRA_FPS_GOV_MW set: the highest frame cap the governor uses, the largest of "
                        "60, 40, 30, 24 and 20 at or below this value (20 when lower). Unset: 60. Read at session start."},
    "env.MADEIRA_FPS_GOV_MIN": {"category": "Windows, display & input", "title": "Frame-cap governor: lowest cap (fps)",
                "kind": "int", "default": "20", "sources": ["build/ntdll-unix/server_ios.c"],
                "note": "Only with env.MADEIRA_FPS_GOV_MW set: the lowest frame cap the governor goes down to, the "
                        "smallest of 60, 40, 30, 24 and 20 at or above this value, never above the highest cap. "
                        "Unset: 20. Read at session start."},
    "env.MADEIRA_FPS_GOV_BAND_MJ": {"category": "Windows, display & input", "title": "Frame-cap governor: energy band (mJ)",
                "kind": "int", "default": "1500", "sources": ["build/ntdll-unix/server_ios.c"],
                "note": "Only with env.MADEIRA_FPS_GOV_MW set: how much energy the running balance may drift above or "
                        "below the target before the cap moves one step (100-100000; unset or out of range: 1500). "
                        "Smaller moves the cap sooner and more often. Read at session start."},
    # madeira-bcd: small staging rings in d3d11-src.dll (tools/patch-d3d11-src-small-rings.py).
    "env.MADEIRA_LOCK_ORPHAN": {"category": "Wine core (ntdll)", "title": "Orphan-lock reaper mode",
                "kind": "choice", "default": "", "sources": ["tools/patch-wine-lock-orphan.py", "tools/patch-wine-lock-orphan-default.py"],
                "choices": [("", "Default (only stamped locks)"), ("legacy", "As before build 663"), ("stamped", "Only stamped locks"), ("0", "Off")],
                "note": "The monitor releases an SRW lock it believes a dead thread left held. Unset (default from build 663) or stamped: "
                        "one strike per monitor cycle, three in a row, and only locks a live thread has stamped (FEX's code-buffer "
                        "locks) can be released. legacy: the reaper as before build 663, which counts one strike per parked waiter, "
                        "so a busy lock with 3 waiters is released at once even while its owner lives (Horizon Zero Dawn stopped with "
                        "\"Error\" right after such a release, build 479). 0: no releases. The dead-thread reaper is unchanged. "
                        "Restart the session after changing it."},
    "env.DXMT_SMALL_RINGS": {"category": "Direct3D 9/10/11 (DXMT)", "title": "Small DXMT staging rings for these programs",
                "kind": "text", "default": "", "sources": ["tools/patch-d3d11-src-small-rings.py"],
                "note": "Needs env.MADEIRA_D3D11_SRC = 1 before build 543; since then upstream's d3d11.dll has it. Program file names separated by ';' (e.g. "
                        "Launcher.exe;SocialClubHelper.exe), or 1 for every program: in those programs DXMT's staging "
                        "ring, copy-temp ring and upload heap use 4 MB Metal blocks instead of 32 MB. A ring keeps its "
                        "blocks until 300 later submissions and an idle program keeps them for good (Rockstar Games "
                        "Launcher 132 MB, Social Club 68 MB through a whole RDR2 session). Larger uploads still get a "
                        "block of their own; each named program logs one [small-rings] line. Unset or 0 (default): "
                        "32 MB as upstream. Set it in the game's own file; read when the program starts."},
    # madeira-bcd: the D3D12/DXGI GPU as a D3DKMT adapter (build/win32u-unix/d3dkmt_ios.c).
    "env.MADEIRA_KMT_ADAPTER": {"category": "Windows, display & input", "title": "D3DKMT adapter for the GPU (WDDM 3.1)",
                "kind": "bool", "default": "0",
                "note": "1: D3DKMTEnumAdapters2 lists the GPU DXGI and D3D12 report (same LUID) and "
                        "D3DKMTQueryAdapterInfo answers like a WDDM 3.1 driver (driver version, caps, device ids, "
                        "memory, performance data); with env.MADEIRA_DXGI_SRC = 1 DXGI's CheckInterfaceSupport gives "
                        "the same driver version. Off (default): no adapter is listed, as before. Set it in the game's "
                        "own file; read at session start."},
    # madeira-bcd (build 669, X-Plane 12): Vulkan/OpenGL sharing on KosmicKrisp (build/mesa-ios/playport-patches/0032).
    "env.MADEIRA_KK_OPAQUE_FD": {"category": "Graphics", "title": "KosmicKrisp: share images and semaphores (opaque fds)",
                "kind": "bool", "default": "0",
                "sources": ["build/win32u-unix/vulkan_surface_ios.c", "build/mesa-ios/playport-patches/0032-kk-in-process-opaque-fd-memory-and-semaphores.patch"],
                "note": "Only with vulkan = kosmickrisp. 1: KosmicKrisp offers VK_KHR_external_memory_fd and opaque fd semaphores whose "
                        "handles stay inside the app, and Wine builds VK_KHR_external_memory_win32 and VK_KHR_external_semaphore_win32 on "
                        "them, so a game can share its Vulkan images and semaphores with OpenGL (X-Plane 12's Vulkan profile and its "
                        "plugins' OpenGL bridge need them; with env.MADEIRA_ZINK_VULKAN = kosmickrisp the OpenGL side imports them). "
                        "Off (default): the driver and Wine offer what they did. Logged as [kk-ofd]. Read at session start."},
    # madeira-bcd (build 673, X-Plane 12): blending on SNORM color formats (build/mesa-ios/playport-patches/0033).
    "env.MADEIRA_KK_SNORM_BLEND": {"category": "Graphics", "title": "KosmicKrisp: blending on SNORM color formats",
                "kind": "bool", "default": "0",
                "sources": ["build/mesa-ios/playport-patches/0033-kk-snorm-color-attachments-report-blending.patch"],
                "note": "Only with vulkan = kosmickrisp. 1: KosmicKrisp reports that SNORM color formats (R16_SNORM and the like) can be "
                        "blended; it blends them in the shader as it does every format. X-Plane 12's Vulkan renderer needs it (\"Format "
                        "r16s used as a blended color attachment but doesn't support blending capability\"). Off (default): SNORM formats "
                        "are reported as not blendable, as the driver ships. Logged as [kk-snorm-blend]. Read at session start."},
    # madeira-bcd (build 675, X-Plane 12): stores to multisampled storage images (build/mesa-ios/playport-patches/0035).
    "env.MADEIRA_KK_MS_STORE_DROP": {"category": "Graphics", "title": "KosmicKrisp: leave out stores to multisampled storage images",
                "kind": "bool", "default": "0",
                "sources": ["build/mesa-ios/playport-patches/0035-kk-drop-stores-to-multisampled-storage-images.patch"],
                "note": "Only with vulkan = kosmickrisp. Metal cannot write a multisampled texture, so a shader that stores to a "
                        "multisampled storage image is refused and its pipeline fails (VK_ERROR_INVALID_SHADER_NV). 1: such images are "
                        "bound read-only and the stores to them are left out, so the shader compiles and its reads work; what it "
                        "would have written is not written. X-Plane 12's Vulkan renderer needs it (a pass that clamps infinite HDR "
                        "samples). Off (default): the shader is compiled as written. Logged as [kk-ms-store-drop]. Read when a "
                        "shader is compiled."},
    "env.MADEIRA_ZINK_VULKAN": {"category": "Graphics", "title": "OpenGL (Zink) on KosmicKrisp",
                "kind": "choice", "default": "",
                "choices": [("", "MoltenVK (default)"), ("kosmickrisp", "KosmicKrisp, the session's Vulkan")],
                "sources": ["build/win32u-unix/opengl_ios.c"],
                "note": "Only with gl-backend = zink and vulkan = kosmickrisp. kosmickrisp: Zink, BCD's desktop OpenGL, runs on the "
                        "session's KosmicKrisp instead of MoltenVK, so a game's OpenGL and Vulkan use one driver and can share images "
                        "(X-Plane 12, with env.MADEIRA_KK_OPAQUE_FD = 1). Without vulkan = kosmickrisp in the session Zink stays on "
                        "MoltenVK and the log says so ([winios-gl] zink Vulkan library). Read when OpenGL starts."},
    # build 669 (upstream Madeira pull request #620, NevesHenry): content servers leave the chunk rotation only after repeated failures.
    "env.MADEIRA_STEAM_CDN_ROTATE": {"category": "Steam & Dock", "title": "Steam downloads: keep content servers in rotation",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/SteamOwnedLibrary.swift"],
                "note": "On by default (build 669). A Steam content server goes behind the others only after 3 failures; before, one failure sent "
                        "it behind every server with none, so every first attempt went to the same server for the rest of the install. 0: the old "
                        "order. Read when the downloader is made."},
    # build 669 (upstream Madeira pull request #622, Vugar): the free-area scan starts at the address map's floor (virtual_ios.c ios_va_map_floor).
    "env.MADEIRA_VA_SCAN_FLOOR": {"category": "Memory & JIT pool", "title": "Address scan starts at the address map's floor",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on (build 669). iOS refuses every mapping below the app's image, but Mach reports that range as free, so the "
                        "free-area scan tried it one 64 KB step at a time: tens of thousands of refused mappings to place one small view, under "
                        "the lock every other thread needs (BCD Dock's once-a-second process snapshot made games stall). On: the scan starts at "
                        "the lowest address the kernel maps for the app (TASK_VM_INFO) and counts what it skipped as below-floor= in the "
                        "[va-scan] line; the placements are the same. 0: every step is tried again, as before. Read once per session."},
    # madeira-bcd (engine review 2026-11-17): the free-area scan tries nothing at or above the address map's ceiling (virtual_ios.c
    # ios_va_map_ceiling), the mirror image of the floor above.
    "env.MADEIRA_VA_SCAN_CEILING": {"category": "Memory & JIT pool", "title": "Address scan stops at the address map's ceiling",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on. On a device whose address map does not end on a power of two (454 GB or 17 GB: installs without the "
                        "increased memory limit and some small devices with it), the scan windows reach above the map. iOS refuses "
                        "every mapping there, but Mach reports the range as free, so a top-down placement tried it one 64 KB step at a "
                        "time: 163,839 or 239,616 refused mappings to place one thread stack, about half a second each, under the lock "
                        "every other thread needs; a refused reservation cost as much before it failed. On: the scan asks the kernel "
                        "for the map's last address "
                        "(TASK_VM_INFO), skips what lies wholly above it when Mach has no region there and counts it as above-ceiling= "
                        "in the [va-scan] line; the placements, the counts and the refusals are the same. 0: every step is tried again, "
                        "as before. Read once per session."},
    # Modified by BCD on 2026-12-16.
    "env.MADEIRA_VA_SCAN_INTERIOR": {"category": "Memory & JIT pool", "title": "Address scan across occupied regions (experimental)",
                "kind": "choice", "default": "", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "choices": [("", "Off"), ("1", "Measure only"), ("2", "Skip confirmed conflicts")],
                "note": "Applies to automatic private reservations. Measure only records possible jumps in [va-interior] without changing "
                        "placement. Skip confirmed conflicts checks the mapping again before skipping failed attempts. Off by default."},
    # madeira-bcd (engine review 2026-11-18): the image sync of NtProtectVirtualMemory looks up only the words that lie inside the span
    # of the mapped images (virtual_ios.c ios_jit_pe_span).
    "env.MADEIRA_IAT_SYNC_SPAN": {"category": "Memory & JIT pool", "title": "Image sync skips words outside every mapped image",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on. When a program changes the protection of a part of a Windows image, BCD copies that part into the "
                        "image's copy in the JIT pool and looks every 8-byte word of it up in the table of mapped images, because a "
                        "pointer into an image must point into its copy. The lookup walked the whole table for every word: a game image "
                        "that the loader relocates (each section made writable and restored) took one to ten seconds of its start this "
                        "way. On: a word below the lowest mapped image or above the highest one is in no image and is not looked up; "
                        "the same words are rewritten and counted. The span is read again for every 4 KB of the part. 0: every word is "
                        "looked up again, as before. Read once per session."},
    # madeira-bcd (round 579): a last resort for a guest-window placement the system refused on every candidate (virtual_ios.c).
    "env.MADEIRA_RESERVED_REMAP": {"category": "Memory & JIT pool", "title": "Last resort for a refused window placement",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on, and only on the path that already fails: a 32-bit program on a device with a smaller address "
                        "map asked for memory inside its 4 GB window, the system refused the placement on every candidate "
                        "(ENOMEM; Shade: Wrath of Angels, 8 MB for its Direct3D 9 buffer, iPhone13,4 iOS 18.6.2) and the request "
                        "would end in STATUS_NO_MEMORY. BCD then unmaps the first refused range, which Wine's own tables call "
                        "free, and maps it again without overwriting; if that fails the reservation is put back and the request "
                        "fails as before. 0: no last resort. Read when a program starts."},
    # madeira-bcd (round 623): the placement goes on past the kernel's fixed regions (virtual_ios.c ios_reserved_skip).
    "env.MADEIRA_APP_TEXT_DLADDR": {"category": "Memory & JIT pool", "title": "Find the app's own code by its image",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/signal_arm64_ios.c"],
                "note": "Default on (build 624): the app's own code range, which decides whether an unaligned atomic access of the app "
                        "itself is emulated, comes from the image that holds that code. In LiveContainer dyld's first image is "
                        "LiveContainer, so the app's own access went to the emulator and ended the game (GTA V). On a plain install "
                        "both lookups give the same image. 0: the old lookup (dyld's first image)."},
    # Modified by BCD on 2026-12-16.
    "env.MADEIRA_CHPE_CODEMAP": {"category": "Memory & JIT pool", "title": "ARM64EC code map (experimental)",
                "kind": "bool", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Use the ARM64EC code map for hybrid programs even when the linker merged the usual sections. "
                        "Requires one continuous ARM64EC code range. Off by default. Restart the session after changing this."},
    "env.MADEIRA_MZ_VIEW_CHECK": {"category": "Memory & JIT pool", "title": "Code memory behind a mapped .NET assembly",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on (from build 652). Executable memory that starts right behind a plain file mapping of a .NET "
                        "assembly (a Mono code chunk) is not taken for the end of that file as a program image; it gets the same memory "
                        "slot and write alias as every other code chunk. Unity games built on Mono froze at the start without it "
                        "([store-noalias] and [fexlock] STUCK lines: Hollow Knight, ULTRAKILL, R.E.P.O. ...). 0: the old handling. "
                        "The log line [mz-view] r624 shows the case either way. Restart the game after changing it."},
    # round 634 (The Last of Us Part I): two keys, both default off (virtual_ios.c, ios_big_hint.h).
    "env.MADEIRA_DIALOG_CODE_DUMP": {"category": "Memory & JIT pool", "title": "Print the code that showed a message box",
                "kind": "bool", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c", "build/win32u-unix/driver_ios.c"],
                "note": "Default off, log only. 1: when a message box's text is first shown (at most twice in a start), the log gets the "
                        "registers the emulator saved at the program's call into user32, 64 words of its stack, every return address on the "
                        "first 64 KB of the stack that points into the program right after a call, and the program's code before the first "
                        "eight of them (768 bytes before, 64 after each), as hex ([dlg-code] lines; tools/jumbo-code-disasm.py turns them "
                        "into assembly). For a game that refuses the device with a box and no other trace (The Last of Us Part I's "
                        "feature-level box), so the next log shows what the program checked. Nothing changes for the game. Set it in the "
                        "game's own file; restart the game after changing it."},
    "env.MADEIRA_JUMBO_CODE_DUMP": {"category": "Memory & JIT pool", "title": "Print the code around a huge reservation",
                "kind": "bool", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off, log only. 1: at the first two reservations of 64 GB or more in a start the log gets the registers the "
                        "emulator saved, 32 words of the program's stack and the program's code around two places, the one that asked and "
                        "its return address (640 bytes before, 384 after each), as hex ([jumbo-code] lines; tools/jumbo-code-disasm.py "
                        "turns them into assembly). For a game that asks for a block of address space this device cannot give and stops "
                        "itself when it has none (The Last of Us Part I), so the next log shows what the program compares. Nothing "
                        "changes for the game. Set it in the game's own file; restart the game after changing it."},
    "env.MADEIRA_BIG_HINT_EXACT": {"category": "Memory & JIT pool", "title": "Answer a reservation this device cannot hold with its own address",
                "kind": "choice", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c", "build/ntdll-unix/ios_big_hint.h"],
                "choices": [("0", "Off"), ("1", "The exact address"), ("2", "The exact address; The Last of Us Part I's base moved"),
                            ("3", "Base moved; 64 MB slots")],
                "note": "Default off, an experiment. 1: a program's reservation of 256 GB or more at an address it names, whose range ends "
                        "above this device's address space, is answered with that address and nothing behind it; a commit inside it is "
                        "refused, a query reports reserved memory and a release forgets it ([big-hint] lines, at most 64). For a game "
                        "that asks for such a block sixteen times and stops itself when it gets another address (The Last of Us Part I): "
                        "the log shows whether it accepts the exact answer and what it asks for next. 2 (build 635): that game took the "
                        "exact answer and then needed real memory at the address, which this device cannot map; its own loop is recognised "
                        "and its base moved into BCD's part of the address space, where a real block of up to 32 GB is reserved for it "
                        "([big-hint] r635 and r644 lines). 3 (build 646): mode 2, and that game's address slots made 64 MB instead of 1 GB "
                        "(its 512 slots are then exactly the 32 GB block) by patching its six slot-size instructions (only in the exe they were read from; [big-hint] r646 lines). Set it in "
                        "the game's own file; restart the game after changing it."},
    "env.MADEIRA_RESERVED_SKIP": {"category": "Memory & JIT pool", "title": "Go on past the system's fixed regions in a window placement",
                "kind": "bool", "default": "1", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default on, and only on the path that already fails: a 32-bit program on a device with a smaller address "
                        "map (iOS 18 without the extended address space) asked for memory inside its 4 GB window and the system "
                        "refused the placement on all 33 candidates, which lie within 2 MB of each other (ENOMEM; Hotline Miami 2 "
                        "after its 13th load of d3dcompiler_43.dll, Metro: Last Light's 369 MB reservation). The refusals all have the "
                        "same cause: a region of the window the system keeps and no placement replaces (protection and maximum "
                        "protection none, what an image the program mapped and dropped leaves behind). When every other way to "
                        "place the request has failed, BCD asks the system where that region ends and tries again beyond it, up "
                        "to 64 times; a request that is placed today is placed as before. 0: no further attempts. Read when a "
                        "program starts."},
    # madeira-bcd (round 579): QueryDisplayConfig lists the virtual monitor's path (build/win32u-unix/sysparams_ios.c).
    "env.MADEIRA_VDCFG_PATH": {"category": "Windows, display & input", "title": "QueryDisplayConfig lists the monitor's path",
                "kind": "bool", "default": "0", "sources": ["build/win32u-unix/sysparams_ios.c"],
                "note": "1: QueryDisplayConfig returns the one path of BCD's virtual monitor (its source and target mode, "
                        "the current desktop size) as GetDisplayConfigBufferSizes already says it has, and "
                        "DisplayConfigGetDeviceInfo names its source (\\\\.\\DISPLAY1), target and adapter. Off (default): "
                        "success with no path, as before. For a game that builds its fullscreen window from the paths "
                        "(Trails in the Sky 1st Chapter: a one-pixel window at 32767, then a NULL swapchain). Set it in "
                        "the game's own file; read when the program asks for the display configuration."},
    # madeira-bcd: the ARM64EC JIT's boundary with native code (tools/patch-fex-ios-*.py, all on by default).
    # round 632 (agent ajan64; Ixion's FEX 2934fa452): the FEX pass that removes dead code keeps an x86 load whose value nothing reads.
    "env.MADEIRA_FEX_KEEP_DEAD_LOADS": {"category": "x86 emulation (FEX)", "title": "Keep x86 loads whose value is unused",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the emulator keeps a load whose value nothing reads, as an x86 processor runs it, because "
                        "such a load can fault and a program may depend on that. Java's HotSpot stops a compiled loop at a safepoint "
                        "with test eax,[polling_page], whose only result is flags, then makes the page unreadable; without the load the "
                        "loop never stops and the collector waits for it. It changes the code of every program (each dead load stays), "
                        "so it is for a game that needs it. Read once, at the first unused load the emulator meets; a \"[fex-keep-loads]\" "
                        "line says it is on.",
                "sources": ["FEX/FEXCore/Source/Interface/IR/Passes/RedundantFlagCalculationElimination.cpp"]},
    # build 660 (Madeira's FEX fork, branch codex/fex-runtime-consolidation: 16 commits by intraducine, the first a port of the Playport
    # authors' work; opt-in in BCD's fork): FEXCore::FPState::X87ExactInt64. tests/host/check-fex-x87-exact.py.
    "env.MADEIRA_FEX_X87_EXACT_INT64": {"category": "x86 emulation (FEX)", "title": "Experiment: exact 64-bit integers through the fast x87 mode",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: with the fast 64-bit x87 math (the default for 32-bit games), a 64-bit integer a program loads "
                        "with FILD and stores again with FISTP comes back bit for bit, where the fast mode rounds it to 53 bits. "
                        "32-bit programs built with Visual C++ read 64-bit values atomically that way; Batman: Arkham City and "
                        "Injustice read a list head so and crash on the rounded pointer (the log's \"[x87-int64] ... verdict: LOST\"), "
                        "and need Fast 64-bit x87 math off today. With it, saved x87 state (FXSAVE, FNSAVE, thread contexts) is "
                        "also written in the processor's 80-bit format. It changes the code of every x87 instruction of the "
                        "session's 32-bit programs, so it is set per game. Read when each program starts; a \"[fex-x87-exact]\" "
                        "line says it is on. Not tried on a device in BCD yet.",
                "sources": ["FEX/FEXCore/Source/Utils/FPState.cpp"]},
    "env.MADEIRA_FEX_SPLIT_LOCK": {"category": "x86 emulation (FEX)", "title": "Atomics across a 16-byte boundary done inline",
                "kind": "bool", "default": "0",
                "note": "Default off (build 652). 1: an x86 atomic (xchg with memory, lock xadd/add/sub/and/or/xor) whose operand crosses a "
                        "16-byte boundary faults on Apple's processors, and BCD's exception thread did each one, 25-30 microseconds apiece "
                        "(Far Cry 4 does about 450,000 at each of its three starts, Ubisoft Connect about 200,000). With this the emulator "
                        "tests the operand first and does such an operation inline under a lock, with the same result; every other "
                        "atomic runs as before. Without it the trap stays. Set by the Dock for a game that runs Ubisoft Connect and by the "
                        "recommended lists of Ubisoft Connect, Far Cry 3 and Far Cry 4. Read when each program starts.",
                "sources": ["tools/patch-fex-ios-split-lock.py"]},
    "env.MADEIRA_FEX_EXEC_RECHECK": {"category": "x86 emulation (FEX)", "title": "Recheck missing executable section pages (64-bit)",
                "kind": "bool", "default": "0",
                "note": "Default off. Turing Complete uses this to recheck a missing 4 KiB guest page against Wine's current executable section mapping. Only set in that game's profile.",
                "sources": ["tools/patch-fex-ios-exec-recheck.py"]},
    # 2026-11-25 (owner's decision; willfaust/FEX pull request #40 by Dragooon): read by the emulator only in the build (tools/patch-fex-ios-section-skip.py)
    "env.MADEIRA_FEX_SECTION_SKIP": {"category": "x86 emulation (FEX)", "title": "No code invalidation for an unmapped section that was never code",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: when a game unmaps a section view that was never executable (an asset streamed through a file view), the "
                        "emulator no longer takes its exclusive code-invalidation lock and walks every thread's cache for it, and says \"[iOS-xrem] "
                        "via=section-data\" for the first 8 and then every 1024th instead of one line each. BCD's logs hold 1.85 million such lines "
                        "(Red Dead Redemption 2, GTA V and IV, Call of Duty: World at War, Far Cry 3, Fallout 4). A section that was executable, or "
                        "whose range touches a sub-floor image's window (either of its two addresses), is invalidated as before. Only the exact "
                        "value 1 turns it on. 64-bit and 32-bit games. Set it in the game's own file; read when each program starts. Not tried on a "
                        "device yet.",
                "sources": ["tools/patch-fex-ios-section-skip.py"]},
    # Porthole port, item 14 (tools/patch-fex-ios-callret-lean.py): an A/B experiment, off by default.
    "env.MADEIRA_FEX_CALLRET_LEAN": {"category": "x86 emulation (FEX)", "title": "64-bit JIT: no suspend check after a call returns (experiment)",
                "kind": "bool", "default": "0", "sources": ["tools/patch-fex-ios-callret-lean.py"],
                "note": "Default off; for comparing; Red Dead Redemption 2's recommended settings turn it on from build 665 (a player's tested RDR2 settings). 1: in the 64-bit (ARM64EC) JIT the point a guest CALL returns to no longer tests "
                        "the thread's suspend doorbell (the callee's own entry point, or the exit into ARM64EC code, tested it on "
                        "the way): two instructions fewer on every return from a call, and twelve bytes less code per call site. "
                        "Every other entry point and every backward jump keeps its test. It changes the code of every 64-bit "
                        "program of the session, so it is set per game, and no downloaded list can set it. The log says \"FEX: "
                        "callret-lean-v1 madeira-bcd enabled=1\" when it is on. Read when each program starts."},
    "env.MADEIRA_FEX_CALLRET_ELIDE": {"category": "x86 emulation (FEX)", "title": "64-bit JIT without the call-return shadow stack",
                "kind": "bool", "default": "1", "sources": ["tools/patch-fex-ios-callret-elide.py"],
                "note": "Default on. The 64-bit (ARM64EC) JIT no longer keeps FEX's call-return shadow stack, which "
                        "nothing reads on iOS: 9 instructions less per guest CALL and per RET, and linked calls become "
                        "`bl`, so the CPU's return predictor follows guest calls. 0: the stack as before. Read when a "
                        "program starts."},
    "env.MADEIRA_FEX_CALLRET_RESERVE_KB": {"category": "x86 emulation (FEX)", "title": "64-bit JIT: address space per thread for the call-return stack (KB)",
                "kind": "int", "default": "0", "sources": ["tools/patch-fex-ios-callret-small.py"],
                "note": "Default 0: 8 MB and 8 KB of the emulator's 12 GB address band for every 64-bit thread. Since the JIT no longer keeps "
                        "the call-return stack (env.MADEIRA_FEX_CALLRET_ELIDE), nothing touches that region, and a Rockstar Launcher chain "
                        "(Launcher, Social Club's browser, the Steam client and the game, 200+ threads) fills the band with it until the game's "
                        "new threads cannot start (GTA V Legacy: \"ThreadInit: call-ret stack unavailable\"). N (64 to 8191, rounded up to 64): "
                        "each region takes N KB instead; 64 is the tested value. No effect with env.MADEIRA_FEX_CALLRET_ELIDE = 0. The log "
                        "says \"callret-small-v1 madeira-bcd reserve=...\" and \"[callret-geom] ... size=...\". Read when a program starts."},
    # round 632 (agent ajan64; 125hz's FEX 68bb21cf4 and e6055c96e, with BCD's gate and WOW64 completion): hot self-modifying-code pages.
    "env.MADEIRA_SMC_HOT_PAGE": {"category": "x86 emulation (FEX)", "title": "Hot self-modifying-code pages (faults per second)",
                "kind": "int", "default": "0",
                "note": "Default 0 (off). N: a page of a program's code that takes N write faults within a second stops being "
                        "write-protected (it is invalidated one last time), and every block compiled from it checks its own code "
                        "before each instruction, in the 64-bit and the 32-bit emulator. For a program that keeps a counter or a "
                        "random-number state in the same page as the code that updates it (some copy protections): each store "
                        "otherwise faults, throws away the page's translations and rebuilds them, thousands of times a second. 64 is "
                        "the value upstream uses. Read once when the program starts; an \"[smc-hot] ... on\" line says it is on, and "
                        "the \"Handled inline self-modifying code\" log lines are then sampled (the first 16, then 1 in 4096).",
                "sources": ["FEX/Source/Windows/ARM64EC/Module.cpp", "FEX/Source/Windows/WOW64/Module.cpp",
                            "FEX/Source/Windows/Common/InvalidationTracker.cpp"]},
    "env.MADEIRA_CALLRET_RESET_RATE": {"category": "x86 emulation (FEX)", "title": "Call-return stack reset limit after a code change (ms)",
                "kind": "int", "default": "0",
                "note": "Default 0 (off). N: after a thread's code was invalidated the emulator resets that thread's call-return "
                        "stack (and gives its pages back) at most once every N milliseconds; 0 resets after every invalidation. "
                        "Meant for programs that rewrite their code thousands of times a second, together with "
                        "env.MADEIRA_SMC_HOT_PAGE. Read once when the program starts.",
                "sources": ["FEX/FEXCore/Source/Interface/Core/Core.cpp"]},
    "env.MADEIRA_FEX_EC_RET_DIRECT": {"category": "x86 emulation (FEX)", "title": "Returns from native code straight into the JIT",
                "kind": "bool", "default": "1", "sources": ["tools/patch-fex-ios-ec-ret-direct.py"],
                "note": "Default on. When a native (ARM64EC) function returns to the game's x64 code, the return enters "
                        "the 64-bit JIT at once instead of testing the native-code bitmap first; the JIT's dispatcher "
                        "already tests every address it has no translation for. 11 instructions less per return from a "
                        "system DLL. 0: the test as before. Read when a program starts."},
    "env.MADEIRA_WINE12_AVX_STATE": {"category": "x86 emulation (FEX)", "title": "Preserve AVX on exceptions",
                "kind": "bool", "default": "0", "sources": ["tools/patch-fex-ios-avx-high.py", "build/wine12/context-ec.patch"],
                "note": "For a 64-bit game that loses AVX data when it handles an exception. Requires AVX already enabled. Keeps the upper half of the registers available to the game. This can slow down AVX-heavy code. Leave off unless needed."},
    "env.MADEIRA_FEX_EC_RET": {"category": "x86 emulation (FEX)", "title": "Returns from native code through the return predictor",
                "kind": "bool", "default": "1", "sources": ["tools/patch-fex-ios-ec-ret.py"],
                "note": "Default on. A guest call into native (ARM64EC) code leaves the JIT with BLR and its return "
                        "comes back with RET after an L1 lookup (10 instructions instead of 22), so the CPU's "
                        "return-address predictor stays in step with the guest's calls. 0: BR and the dispatcher loop "
                        "as before. Read when a program starts."},
    "env.MADEIRA_FEX_EC_BITMAP_CACHE": {"category": "x86 emulation (FEX)", "title": "Native-code check with the thread's bitmap pointer",
                "kind": "bool", "default": "1", "sources": ["tools/patch-fex-ios-ec-bitmap-cache.py"],
                "note": "Default on. The 64-bit JIT's dispatcher tests the native-code bitmap through a pointer kept in "
                        "the thread's state instead of walking TPIDRRO_EL0, the TEB and the PEB: 4 instructions less on "
                        "every call into a system DLL through its import table. 0: the walk as before. Read when a "
                        "program starts."},
    "env.MADEIRA_FEX_EC_EXIT_LEAN": {"category": "x86 emulation (FEX)", "title": "Lean exit from the JIT into native code",
                "kind": "bool", "default": "1", "sources": ["tools/patch-fex-ios-ec-exit-lean.py"],
                "note": "Default on while AFP is off (the default). Calls from the 64-bit JIT into native (ARM64EC) code "
                        "use a shorter stub: no FPCR read, the CPU area and suspend doorbell from the thread's state, the "
                        "call counted per thread instead of with an atomic, and the alias lookup starting at the thread's "
                        "own last hit; 31 instructions instead of 44. [xp-api] x64->EC rates lag by under 64 calls per "
                        "thread. 0: ExitFunctionEC as before. Read when a program starts."},
    # Round 670 (the owner's yes of 2026-11-18 to the engine review's I10): read by the ARM64EC emulator's ProcessInit
    # (tools/patch-fex-ios-ec-exit-pool.py). An experiment for the owner's device: Days Gone or a Unity game, key off and on.
    "env.MADEIRA_FEX_EC_EXIT_POOL": {"category": "x86 emulation (FEX)", "title": "Exit to native code: skip the table walk for pool addresses",
                "kind": "bool", "default": "0", "sources": ["tools/patch-fex-ios-ec-exit-pool.py"],
                "note": "Default off (build 670). 1: the lean exit from the 64-bit JIT into native (ARM64EC) code keeps a second "
                        "per-thread hint for call targets that already are addresses of an image's copy in the JIT pool (the method "
                        "tables of Direct3D 11, DXGI, XAudio2 and every COM object hold such addresses): without it every such call "
                        "walks the whole alias table and finds nothing, up to half of a Direct3D 11 render thread's time. The result "
                        "of every call is the same. Only with the lean exit on. Read when a program starts."},
    # PR #95 (Ascension1634, build 1013): Persona 5 Royal FEX overlays (opt-in, default off).
    "env.MADEIRA_FEX_APPLE_FEATURES": {"category": "x86 emulation (FEX)", "title": "64-bit JIT: Apple core features (CSSC, FRINTTS, RPRES)",
                "kind": "bool", "default": "0", "sources": ["tools/patch-fex-ios-apple-features.py"],
                "note": "Default off (build 1013). 1: lets FEX's ARM64EC JIT use CSSC, FRINTTS and RPRES when confirmed by the app's "
                        "sysctl probe (FEX_MADEIRA_HOSTPROBE). Off leaves all three disabled as before. Read when a program starts."},
    "env.MADEIRA_FEX_SMC_HOST_GRANULE": {"category": "x86 emulation (FEX)", "title": "Self-modifying code trap per 16 KB host page (64-bit)",
                "kind": "bool", "default": "0", "sources": ["tools/patch-fex-ios-smc-host-granule.py"],
                "note": "Default off (build 1013). 1: arms, lifts and invalidates FEX's SMC write trap per 16 KB iOS host page so a "
                        "writable 4 KB neighbour does not leave the trap off (fixes Persona 5 Royal protector c000001d). Read when a program starts."},
    "env.MADEIRA_FEX_PARK_RIP": {"category": "x86 emulation (FEX)", "title": "Park endless spin-loop threads in background (64-bit)",
                "kind": "text", "default": "", "sources": ["tools/patch-fex-ios-spin-park.py"],
                "note": "Default empty (build 1013). Comma-separated hex guest addresses (up to 8): threads starting at a listed "
                        "address move themselves to Darwin PRIO_DARWIN_BG so protector busy-wait loops stay on efficiency cores."},
    # ajan61 (round 623): read by the ARM64EC emulator (FEXCore Core.cpp, tools/patch-fex-ios-mono-bp-unlocked-miss.py); auto-tune's rule
    # mono-backpatch-lock-leak adds it after a session whose thread waited for a lock it owned.
    "env.MADEIRA_MONO_BP_UNLOCKED_MISS": {"category": "x86 emulation (FEX)", "title": "Mono write helper: store an alias miss without the lock",
                "kind": "bool", "default": "0", "sources": ["tools/patch-fex-ios-mono-bp-unlocked-miss.py"],
                "note": "Off by default. A program whose Mono runtime patches its own code (Unity games) can fault inside BCD's write helper "
                        "for Mono; the helper holds the emulator's code-invalidation lock for that store, and the fault leaves the lock held, "
                        "so the thread later waits for itself and the game freezes (Kindergarten, Mycopunk, Skate Story: '[fexlock] STUCK "
                        "write-wait' where the waiting thread is the lock's owner). 1: when the helper finds no writable alias for the address "
                        "it lets go of the lock before the store, so the fault no longer leaves anything behind. A write through an alias is "
                        "unchanged. Read when the first such write runs. Auto-tune tries it after that freeze."},
    # ajan6-arkham (2026-10-21): FEX's own switch, read by the emulator (FEX WOW64 Module.cpp, ml950), not by BCD's code, so the overlay
    # carries the whole entry. Auto-tune's rule x87-int64-roundtrip adds "0"; WineProcessBridge.m already treats the name as a
    # per-launch key (a game's own line wins over bcd.cfg's).
    # round 630 (agent O2 S9; Resident Evil 5's self-decrypting stub): FEX reads it at start-up; the game's Setup page sets it too
    "env.FEX_TSOENABLED": {"category": "x86 emulation (FEX)", "title": "x86 memory order (FEX_TSOENABLED)",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/BCDGameSetupTables.swift"],
                "note": "On by default: loads and stores keep the order an Intel processor gives them, which multi-threaded games need. "
                        "0 drops it: faster, and a game whose threads share data may fail. The game's setup page writes it with the "
                        "presets. Read when a program starts."},
    "env.FEX_VECTORTSOENABLED": {"category": "x86 emulation (FEX)", "title": "Ordered vector accesses (FEX_VECTORTSOENABLED)",
                "kind": "bool", "default": "0", "sources": ["app/Madeira/BCDGameSetupTables.swift"],
                "note": "Off by default: vector (SSE/AVX) loads and stores are not ordered against other threads. 1 orders them as an "
                        "Intel processor does: slower, for a game that fails only on some runs. The Stability and Compatibility "
                        "presets write it. Read when a program starts."},
    "env.FEX_MEMCPYSETTSOENABLED": {"category": "x86 emulation (FEX)", "title": "Ordered block copies (FEX_MEMCPYSETTSOENABLED)",
                "kind": "bool", "default": "0", "sources": ["app/Madeira/BCDGameSetupTables.swift"],
                "note": "Off by default: block copies and fills (rep movs, rep stos) are not ordered against other threads. 1 orders "
                        "them: every 16 bytes then costs a memory barrier, so a game that copies a lot gets much slower. The Stability "
                        "and Compatibility presets write it. Read when a program starts."},
    "env.FEX_HALFBARRIERTSOENABLED": {"category": "x86 emulation (FEX)", "title": "Half barriers for unaligned accesses (FEX_HALFBARRIERTSOENABLED)",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/BCDGameSetupTables.swift"],
                "note": "On by default: an unaligned atomic access gets a half barrier, which is faster. 0 gives it the full order "
                        "(the Stability preset). Read when a program starts."},
    "env.FEX_MULTIBLOCK": {"category": "x86 emulation (FEX)", "title": "Translate several blocks at once (FEX_MULTIBLOCK)",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/BCDGameSetupTables.swift"],
                "note": "On by default: the emulator translates a run of guest code blocks together, which is faster. 0 translates each "
                        "block when it is reached: slower, but code a program decrypts or patches in place just before it runs is "
                        "translated as it is then (Resident Evil 5's start-up stub). Read when a program starts."},
    # Night round 2026-11-11 (auto-tune rule smc-in-block-protection-fault, WRC 7 D9DFP1): FEX reads FEX_SMCCHECKS itself; BCD only passes the line on.
    "env.FEX_SMCCHECKS": {"category": "x86 emulation (FEX)", "title": "Self-modifying code checks (FEX_SMCCHECKS)", "kind": "choice", "default": "",
                "sources": ["app/Madeira/BCDGameSetupTables.swift"],
                "choices": [("", "Default (the emulator tracks pages it translated)"), ("full", "Full (also check the running block)"), ("none", "Off")],
                "note": "Default: the emulator write-protects the pages it translated code from and notices a store into them. Full also checks "
                        "stores into the block that is running, which a program that rewrites the bytes just ahead of itself needs: slower. "
                        "Auto-tune adds full when a game stopped inside such code (WRC 7). Read when a program starts."},
    "env.FEX_X87REDUCEDPRECISION": {"category": "x86 emulation (FEX)", "title": "Fast 64-bit x87 math (FEX_X87REDUCEDPRECISION)",
                "kind": "bool", "default": "1", "sources": ["app/Madeira/WineProcessBridge.m"],
                "note": "FEX's reduced-precision x87 does floating point in 64 bits instead of x87's 80, which is faster. A 32-bit "
                        "game runs with it ON unless this line says 0 (BCD's default for 32-bit games, set when the 32-bit emulator "
                        "starts); a 64-bit game runs with it OFF unless it says 1 (the game's own \"Faster x87 math\" switch sets it). "
                        "0 turns exact x87 on: slower, but an 8-byte integer read through FILD/FISTP (how MSVC reads an __int64 "
                        "atomically; Unreal Engine 3's lock-free lists) is no longer rounded to 53 bits. Auto-tune adds 0 when a "
                        "game's last fault follows that conversion. Read when a program starts."},
    # ajan7-arkham (2026-10-21): read by virtual_clear_tls_index through build/ntdll-unix/ios_tls_clear.h. An ATTEMPT (not proven) for
    # Batman: Arkham City GOTY's launcher (a .NET program run by Wine Mono, started by BatmanAC.exe), whose Mono thread info slot read
    # NULL while the parent was tearing down; auto-tune's rule mono-child-tls-null adds it.
    "env.MADEIRA_WOW_PLACEHOLDER_SLOTS": {"category": "Memory & JIT pool", "title": "Reserve 32-bit program windows when the session starts",
                "kind": "int", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c"],
                "note": "Default off (build 630). A 32-bit program started by a 64-bit one (a launcher that starts the game) needs a 4 GB "
                        "address window; a minute into the session the address map can be too full to find one and the program does not "
                        "start (GTA IV through BCD Dock: its window was refused, the launcher's error 137). 1 or 2: that many windows are "
                        "reserved when the session starts, before the launcher and its helpers take the space. Read once per session."},
    # Branch steam-client (2026-11-21, build 693): Steam for Windows' session sets it with its held window (app/Madeira/SteamDesktop.swift).
    "env.MADEIRA_WOW_HIGH_SIDE_CAP": {"category": "Memory & JIT pool", "title": "Held 32-bit window: keep 64-bit memory below the furniture ceiling",
                "kind": "bool", "default": "0", "sources": ["build/ntdll-unix/virtual_ios.c", "app/Madeira/SteamDesktop.swift"],
                "note": "Default off (build 693). With a window held from the session start (env.MADEIRA_WOW_PLACEHOLDER_SLOTS) and Social "
                        "Club's layout 2 (env.MADEIRA_SC_PA_POOLS = 2), the held slot is the 64-bit programs' floor, so their memory went "
                        "above it, up to Chromium's pools: Steam for Windows' web helper then could not reserve its pools and Steam never "
                        "opened (build 691). 1: 64-bit memory above the held window stops at the furniture ceiling, and goes there first "
                        "when there is no room below. Steam for Windows' session sets it. Read once per session."},
    "env.MADEIRA_TLS_CLEAR_OWN_PROCESS": {"category": "Wine core (ntdll)", "title": "TlsFree only touches the calling program's threads",
                "kind": "bool", "default": "1",
                "note": "Default on from build 652 (builds 579 to 651: off). TlsFree frees a thread-local slot in the threads of the calling program only, as on "
                        "Windows. Every program of a session (the Steam client, the Dock's Valve host, the game, a launcher the game starts) lives in one address "
                        "space and the list holds all their threads; clearing the slot in all of them took a slot the game was using when another program of the "
                        "session exited (Assassin's Creed: the game's profiler read NULL after the Valve host's DLL detach; the Rockstar launcher and Batman: Arkham "
                        "City died the same way). 0: the old behaviour, the slot is cleared in every thread of the session. Every slot of another program that "
                        "held a value is logged as [tls-cross-clear] (SPARED or CLEARED). Read once per session.",
                "sources": ["build/ntdll-unix/ios_tls_clear.h", "build/ntdll-unix/virtual_ios.c"]},
    # thebcd69/bcd-games#33 by Taala2: read through build/ntdll-unix/ios_tls_diag_util.h (ios_tls_diag_enabled); log lines only.
    "env.MADEIRA_TLS_DIAG": {"category": "Wine core (ntdll)", "title": "Log the cross-process thread-slot diagnostics",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: the [tls-cross-clear] line gets a sequence number, a monotonic time and the allocation bit of the "
                        "index in both programs, a [TLS_CLEAR_DONE] line reads the slot back after it was cleared, and a program with one "
                        "NW.js build (nw.dll of 0x89B7000 bytes, Internship [demo]) that reads a NULL object in one function of it gets an "
                        "[nw-tls] report with the thread-slot state at that moment. Log lines only: nothing is written to any thread, "
                        "program or module, but the extra reads add a little time to TlsFree. Read once per session.",
                "sources": ["build/ntdll-unix/ios_tls_diag_util.h", "build/ntdll-unix/ios_tls_clear.h", "build/ntdll-unix/signal_arm64_ios.c"]},
    # ajan11-wow64stack (2026-10-23): read through build/ntdll-unix/ios_wow_stack_free.h by virtual_free_teb; auto-tune's rule
    # wow-stack-freed-by-other-process says the crash it prevents is fixed in 593.
    "env.MADEIRA_WOW_STACK_FREE_OWN_WINDOW": {"category": "Windows, display & input", "title": "32-bit stacks of dead threads go back to their own program",
                "kind": "text", "default": "",
                "note": "Empty (default): when a thread of one 32-bit program exits, the stack of the previous exiting thread (which may belong to "
                        "another 32-bit program) is released in ITS program's memory window if releasing it where the old code aimed would "
                        "delete a live memory block of the other program (Battle.net's helpers: this ended the app); every other release "
                        "is aimed as before. 1: every dead thread's stack is released in its own program's window, which also gives "
                        "back the address space the default leaves to the window's end. 0: exactly the old behaviour. One capped "
                        "[wow-stack-free] line says what was decided. Read when a thread's data is freed.",
                "sources": ["build/ntdll-unix/ios_wow_stack_free.h", "build/ntdll-unix/virtual_ios.c"]},
    # ajan11-wow64stack (2026-10-23): read through build/ntdll-unix/ios_storm_end.h by the redelivery guard in signal_arm64_ios.c.
    "env.MADEIRA_REDELIV_CHILD_ONLY": {"category": "Exceptions & threads", "title": "A fault storm in a helper program ends only that program",
                "kind": "bool", "default": "1",
                "note": "Default on. When the fault-storm guard gives up on a thread of a program the session started (a launcher's helper, "
                        "a child process), it ends that program and that thread and the app keeps running; the first program of the "
                        "session keeps the old ending (the whole app). 0: the whole app ends for every storm, as before build 593. One "
                        "line names the program that was ended. Read when a storm is given up on.",
                "sources": ["build/ntdll-unix/ios_storm_end.h", "build/ntdll-unix/signal_arm64_ios.c"]},
    # ajan14/ea-mono (2026-10-23): read in the Windows server's thread.c (ios_apc_busy_queue_enabled); the EA app's launcher entry sets it and
    # auto-tune's rule eaapp-installer-msi-pipe-answer-lost adds it.
    "env.MADEIRA_APC_BUSY_QUEUE": {"category": "Exceptions & threads", "title": "An answer waiting for a busy thread is kept",
                "kind": "bool", "default": "0",
                "note": "Default off. BCD cannot interrupt a thread that is running, so when an overlapped read or write finishes for a thread that "
                        "is not waiting, the finished request is handed to another thread of the program that is waiting; if there is none it "
                        "is dropped and the read ends with no data (log: [apc-requeue] ... dropped, no waiting thread). 1: it stays with its "
                        "thread, which takes it at its next wait (within about 2 ms); not done in a session that uses the in-process sync engine "
                        "(madsync). Off (or anything but 1) changes nothing. The EA app's installer needs it: its MSI package runs its custom "
                        "actions in a helper that asks Windows Installer for everything over a pipe, and the first answer was dropped "
                        "(JunoInitializeSession returned 1603, build 593). Read at the first handover of a session.",
                "sources": ["wine/server/thread.c"]},
    # Build 660 (upstream Madeira's Wine fork, commit 243c626d56f by intraducine, taken behind a switch): read in the Windows server's thread.c
    # (ios_apc_defer_issuer_enabled). Madeira does this in every session; here the "dropped" path is in half of all logs, so it is off.
    "env.MADEIRA_APC_DEFER_ISSUER": {"category": "Exceptions & threads", "title": "An answer to a waiting request stays with its thread",
                "kind": "bool", "default": "0",
                "note": "Default off. BCD cannot interrupt a thread that is running, so when a read or write finishes for a thread that is not "
                        "waiting, the finished request is handed to another thread of the program that is waiting; if there is none it is "
                        "dropped (log: [apc-requeue] ... dropped, no waiting thread). 1: when the request is a synchronous one (the thread "
                        "that started it is about to wait for it), it stays with that thread, which takes it at that wait (log: ... -> "
                        "issuing thread). Unlike MADEIRA_APC_BUSY_QUEUE it also works in a session that uses the in-process sync engine, "
                        "and only for synchronous requests. Off (or anything but exactly 1) changes nothing. Read for each session.",
                "sources": ["wine/server/thread.c"]},
    # Build 660 (upstream Madeira's ml1310, Wine fork a46ac90cd8a, narrowed by BCD in 23e42159f72): read in setupapi's queue.c
    # (madeira_media_fix_applies). The scanner cut upstream's comment before it said what the values do.
    "env.MADEIRA_SETUPAPI_MEDIA_FIX": {"category": "Wine libraries", "title": "Setup asks for the same disc only once",
                "kind": "choice", "default": "",
                "choices": [("", "Automatic: only for Windows' default answer"), ("1", "For every installer"), ("0", "Off: ask again for ever")],
                "note": "An installer that copies files with Windows' setup functions asks for the source disc when a file is missing. "
                        "With Windows' own default answer (\"same place\") that question came again for ever and the install never "
                        "ended. Unset: for that default answer the missing file becomes a copy error, which the default answer skips, "
                        "and a program's own answer is asked again as on Windows. 1: every program's answer is treated that way "
                        "(a missing file after \"same place\" is a copy error). 0: ask again for ever, as before build 660. "
                        "32-bit programs, and a 64-bit game that has setupapi in env.MADEIRA_OPTIN_DLLS.",
                "sources": ["wine/dlls/setupapi/queue.c"]},
    # ajan16/bnet-apc (build 596): read through build/ntdll-unix/ios_iosb_dead.h by server_ios.c (invoke_system_apc); auto-tune's rule
    # wow64-native-iosb-completion-store says the crash it prevents is fixed in 596.
    "env.MADEIRA_IOSB_DEAD_TARGET": {"category": "Exceptions & threads", "title": "A finished read or write never stores into memory that is not there",
                "kind": "bool", "default": "1",
                "note": "Default on. When an overlapped read or write finishes in a 32-bit program, BCD stores the result into the program's "
                        "status block; if the pointer to it is not memory at all (a console program's start-up writes from native code "
                        "inside the 32-bit program carry a status block of the wrong kind: Battle.net's Agent and AgentHelper, cmd.exe "
                        "of Portal, Batman: Arkham Asylum and LEGO Batman 2) that store is skipped instead of faulting 5 to 10 times. "
                        "0: it is stored as before build 596. A skipped store is logged as [iosb-dead]. Read once per session.",
                "sources": ["build/ntdll-unix/ios_iosb_dead.h", "build/ntdll-unix/server_ios.c"]},
    # ajan19 (log round 2026-10-24): read through build/ntdll-unix/ios_keyed_event.h by loader_ios.c (wine_ios_child_main, ios_keyed_event) and
    # the Wine fork's dlls/ntdll/unix/sync.c (a NULL handle in NtWaitForKeyedEvent / NtReleaseKeyedEvent); auto-tune's rule
    # runonce-stale-waiter-keyed-event adds it and Control's list sets it.
    "env.MADEIRA_MESSAGE_CLASS": {"category": "Windows, display & input", "title": "Every program gets the Message window class",
                "kind": "bool", "default": "0", "sources": ["build/win32u-unix/class_ios.c"],
                "note": "Default off (build 630). Windows registers the built-in \"Message\" window class in every program; BCD registered it "
                        "only in the session's first program, so in a program started later (by BCD Dock, the Wine desktop, a .bat file or "
                        "another program) a message-only window of that class cannot be created. winmm's sound-device thread needs one: "
                        "it ends at once and waveOutOpen reports no device (FINAL FANTASY VII's launcher: \"NoDriver calling waveOutOpen\"); "
                        "a program that keeps asking starts hundreds of threads. 1 registers the class in every program. Off by default "
                        "because some games that ask once run today without winmm's devices (Fallout: New Vegas, Portal 2). Read at session start."},
    "env.MADEIRA_KEYED_EVENT_PER_PROCESS": {"category": "Exceptions & threads", "title": "Every program gets its own keyed event",
                "kind": "bool", "default": "0",
                "note": "Default off. Windows keeps one keyed event per program for the waits of an InitOnce (the second thread to ask for a "
                        "one-time initialisation sleeps on it until the first has finished). BCD runs every program of a session inside one "
                        "process and gave a program started by another one the first program's handle, which is no keyed event there: the "
                        "sleeping thread never slept, and the thread that finished the initialisation woke nobody and then read the memory "
                        "the other thread's stack frame had held (Control, Slay the Spire 2: a crash in RtlRunOnceComplete, ntdll.dll+0x68008). "
                        "1: each program started by another one makes its own keyed event when it boots (log: [keyed-event]). Off (or anything "
                        "but 1) changes nothing. Read once per session.",
                "sources": ["build/ntdll-unix/ios_keyed_event.h", "build/ntdll-unix/loader_ios.c"]},
    # ajan38 (round tur600, build 600): read by the Wine fork's dlls/kernelbase/process.c (GetProcessMitigationPolicy); auto-tune's rule
    # chakracore-cfg-policy-failfast adds it and Glyphica: Typing Survival's list sets it.
    "env.MADEIRA_XAUDIO2_CALLBACK_ORDER": {"category": "Wine libraries", "title": "XAudio2: callbacks ready before they are counted (32-bit)",
                "kind": "bool", "default": "0",
                "note": "Default off. 1: in 32-bit programs, XAudio2 (the sound engine) adds a game's engine callback to its list before "
                        "it raises the list's count, and the sound thread reads the count before the list. In the other order the sound "
                        "thread could read the new count while the list was still missing, and the game ended at the start (Skyrim, "
                        "once in about 3,000 logs; a second start usually works). Off (or anything but 1) changes nothing. Read once per "
                        "program; an \"[xaudio2-cb]\" line says it is on.",
                "sources": ["tools/patch-wine-xaudio2-callbacks.py"]},
    "env.MADEIRA_INPUT_DESKTOP_STEAL": {"category": "Wine server", "title": "Every new desktop window takes the touch input", "kind": "bool",
                "default": "0",
                "note": "Default off (build 630). A desktop window made later no longer takes the touch input from the desktop that has it: "
                        "a service's own desktop took it from the Windows desktop's, and every tap was lost. 1: every desktop window takes "
                        "the input, as before.",
                "sources": ["build/wineserver/window_ios.c"]},
    "env.MADEIRA_ZERO_MITIGATION_POLICY": {"category": "Wine libraries", "title": "Windows' security-feature answers start empty",
                "kind": "bool", "default": "0",
                "note": "Default off. A program can ask Windows which security features (Control Flow Guard, dynamic-code limits ...) are on "
                        "for it. BCD's Wine answers yes without filling in the answer, so the program reads whatever its memory held; ChakraCore, "
                        "the script engine of the Sphere engine games (Glyphica: Typing Survival), read a Control Flow Guard bit that was set "
                        "by chance, asked for a function Wine does not have and stopped the game with exit c0000602 within a second. 1: the "
                        "answer is filled with zeros (no feature is on). Off (or anything but 1) changes nothing. Read once per program.",
                "sources": ["wine/dlls/kernelbase/process.c"]},
    # ajan18/bnet-cef (build 597): read through build/ntdll-unix/ios_wc_old_prot.h by NtProtectVirtualMemory (virtual_ios.c); auto-tune's rule
    # chromium-v8-flags-freeze-writecopy adds it. Only Battle.net's launcher entry (app/Madeira/BCDLaunchers.swift) sets it.
    "env.MADEIRA_PROTECT_WRITECOPY_AS_RW": {"category": "Memory & JIT pool", "title": "A written data page reports PAGE_READWRITE when write-protected",
                "kind": "bool", "default": "0",
                "note": "Default off. When a 32-bit program makes a page of a DLL's writable data read-only with VirtualProtect, the old "
                        "protection it is told is PAGE_READWRITE instead of PAGE_WRITECOPY, as on Windows for a page the program has written "
                        "(BCD records PAGE_WRITECOPY for such a page for ever, whether or not it was written). Chromium's JavaScript engine "
                        "freezes its flags this way at start-up and ends the process, with an int3, unless it is told PAGE_READWRITE: "
                        "Battle.net's browser renderers (libcef.dll 108). Only the reported value changes; the protection and every other "
                        "call stay as they are, and a 64-bit program is not affected. Read once per session; the log shows [wc-old].",
                "sources": ["build/ntdll-unix/ios_wc_old_prot.h", "build/ntdll-unix/virtual_ios.c"]},
    # ajan18/bnet-cef (build 597): a diagnostic, read through build/ntdll-unix/ios_int3_x86_diag.h by signal_arm64_ios.c's [int3-guest]
    # block. Only Battle.net's launcher entry (app/Madeira/BCDLaunchers.swift) sets it; nothing reads it for a 64-bit process.
    "env.MADEIRA_INT3_X86_DUMP": {"category": "Exceptions & threads", "title": "Report a 32-bit program's int3 in full",
                "kind": "bool", "default": "0",
                "note": "Default off. When a 32-bit program executes an int3 (Chromium's way of ending a process whose internal check failed, "
                        "such as Battle.net's browser renderers), BCD prints up to three [int3-x86] reports: the registers, the program's "
                        "modules, the PE identity of the module with the int3 (libcef.dll's CodeView record names its exact symbol file), 96 "
                        "words of stack, the chain of return addresses and the code around the int3 and before each return address. Log "
                        "only: it reads the program's memory and writes nothing. Battle.net's launcher entry turns it on. Read once per session.",
                "sources": ["build/ntdll-unix/ios_int3_x86_diag.h", "build/ntdll-unix/signal_arm64_ios.c"]},
    # round 624 (agent E1 S9): read in build/wineserver/request_ios.c; Far Cry 3's list turns it on.
    "env.MADEIRA_REG_TRACE": {"category": "Exceptions & threads", "title": "Log failed registry requests",
                "kind": "bool", "default": "0",
                "note": "Default off. With 1, every registry request that fails (opening or creating a key, reading or enumerating a value, "
                        "enumerating a key) is logged with Wine's own request and reply trace as [reg-miss] lines, 400 requests a session at most: "
                        "a program that says it cannot find something in the registry then names the key it looked for. Log only; the answer "
                        "the program gets is the same. Far Cry 3's list turns it on. Read once per session.",
                "sources": ["build/wineserver/request_ios.c"]},
    # ajan21/loglar (build 598): Need for Speed Most Wanted (speed.exe) and Underground 2 (SPEED2.EXE) lists; nothing else sets it.
    "env.MADEIRA_X86_FAULT_DUMP": {"category": "Exceptions & threads", "title": "Report a 32-bit program's crash in full",
                "kind": "bool", "default": "0",
                "note": "Default off. When a 32-bit program ends on an access violation (a read or write through a bad pointer) or an int3, "
                        "BCD prints up to three [x86-fault] reports: the faulting address and the block it is in, the registers and the fault "
                        "address minus each of them, the program's modules and its PE identity (build stamp and checksum), 96 words of stack, "
                        "the chain of return addresses, the code around the block (256 bytes before and 160 after) and before each return "
                        "address, and 96 bytes at every register that points into the stack or the heap. Log only: it reads the program's memory "
                        "and writes nothing. The lists of Need for Speed: Most Wanted and Underground 2 turn it on. Read once per session.",
                "sources": ["build/ntdll-unix/ios_x86_fault_diag.h", "build/ntdll-unix/signal_arm64_ios.c"]},
    # ajan27 (log round 2026-10-24, thebcd69/bcd-games#16 by le0-VV): read in build/ntdll-unix/signal_arm64_ios.c; set by Minecraft Dungeons II's list.
    "env.MADEIRA_FAULT_GUARD_GUEST_RIP": {"category": "Exceptions & threads", "title": "Fault guards tell FEX's invalid instructions apart",
                "kind": "bool", "default": "0",
                "note": "Default off. BCD's fault-storm guards end a game that takes the same fault 2000 times in a row "
                        "(the whole app, or a child program) and divert a thread that takes 50 faults at one page and "
                        "instruction. FEX raises every invalid x86 instruction through one shared host instruction, so a "
                        "program that steps over a long run of them in its own handler (Minecraft Dungeons II) looked like "
                        "one stationary fault and was ended while it advanced. 1: such a delivery is also told apart by the"
                        " guest instruction FEX saved (the same guest instruction 2000 times still ends it; any other fault"
                        " keeps its old key), and the 50-fault page breaker counts memory faults only, not instruction "
                        "traps. Logged as [redeliv] guest_rip. Off: the guards as before. Read once per session.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    # ajan28/ozellik (build 598): Fallout 4's list (Steam 377160) and auto-tune's rule fallout-4-launcher-swap; nothing else sets it.
    "env.MADEIRA_SPAWN_SWAP": {"category": "Wine core (ntdll)", "title": "Start another program of the folder in place of one",
                "kind": "text", "default": "",
                "note": "Empty by default. <from.exe>=<to.exe>, several separated by ';': when a program named <from.exe> is about to start, "
                        "the program <to.exe> of the same folder starts instead, if it is there (Fallout 4's Steam entry is its launcher alone, "
                        "which cannot run here; Fallout4Launcher.exe=Fallout4.exe starts the game). Its image name and the first word of its "
                        "command line change; nothing on disk does, and the program has its own name, as on Windows. A program that is not "
                        "listed, or a folder without <to.exe>, starts as asked. Logged as [spawn-swap]. Set it in the game's own file; "
                        "Fallout 4's list does.",
                "sources": ["build/ntdll-unix/ios_spawn_swap.h", "build/ntdll-unix/process_ios.c"]},
    # ajan10/motor (build 591): read in build/ntdll-unix (signal_arm64_ios.c, virtual_ios.c); auto-tune's rules fault-guard-rate-redeliv,
    # fault-guard-rate-segv, user-va-cap-reserve-256gb and anon-cas-flush add them.
    "env.MADEIRA_FAULT_GUARD_RATE": {"category": "Exceptions & threads", "title": "Fault-storm guards end only a real storm",
                "kind": "bool", "default": "0",
                "note": "Default off. BCD ends a game that faults at one instruction 2000 times in a row (and skips an instruction that "
                        "faults 5 times in a row, handing the game a made-up value). A game that throws managed exceptions through "
                        "null-check traps (Unity Mono: SpiderHeck, ROUNDS, PlateUp!) reaches that count slowly while it keeps drawing "
                        "frames and was ended alive. 1: a run of 2000 counts only when it is dense (inside half a second) or the "
                        "presenter makes no progress, and the 5-repeat guard counts per thread and only when the repeats lie within "
                        "5 ms; a fast, real storm ends exactly as before. Logged as [redeliv] MADEIRA_FAULT_GUARD_RATE and "
                        "[segv-loop]. Read once per session.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "env.MADEIRA_USER_VA_GB": {"category": "Memory & JIT pool", "title": "Address space the game is told it has (GiB)",
                "kind": "int", "default": "0",
                "note": "Default 0 (off): a 64-bit game is told its user address space is the 512 GB this device maps "
                        "(GlobalMemoryStatusEx ullTotalVirtual 524,287 MB). N: it is told N GiB (4 to 4096; never more than the real "
                        "figure). Only the figure the game reads changes, not where memory is placed. For a game that sizes one "
                        "reservation from it and quits when it cannot get it (FINAL FANTASY TACTICS asks for 256 GiB + 64 MiB: 32 "
                        "is the line to try). Not for the Steam client, browser engines or 32-bit programs. Logged as [user-va]. "
                        "Read once per session.",
                "sources": ["build/ntdll-unix/virtual_ios.c"]},
    "env.MADEIRA_ANON_LDADDAL32": {"category": "Exceptions & threads", "title": "Runtime code-write workaround",
                "kind": "bool", "default": "0",
                "note": "Default off. Enables the validated atomic write workaround after the matching Slay the Spire 2 or Quaver "
                        "startup failure. Auto-tune offers it only for that game's recorded failure; other games keep their existing path.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "env.MADEIRA_ANON_CAS_FLUSH": {"category": "Exceptions & threads", "title": "Atomic code patches go through the emulator",
                "kind": "bool", "default": "0",
                "note": "Default off: a compare-and-swap the game does on its own executable memory (a .NET runtime patching a stub it "
                        "has already run) is completed by BCD itself. 1: it is handed to the emulator instead, which discards its "
                        "translation of that page and does the compare-and-swap, as before build 580. For Jetboard Joust (MonoGame on "
                        "CoreCLR): one such CAS, then the main thread calls one routine 11 million times a second and never presents. "
                        "Slower (two exceptions per CAS). Logged as [anon-cas] build591. Read once per session.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "env.MADEIRA_ANON_STORE_FLUSH": {"category": "Exceptions & threads", "title": "Self-modifying stores on anonymous code pages go through the emulator",
                "kind": "bool", "default": "0",
                "note": "Default off: a store written into an anonymous executable alias is emulated directly without invalidating FEX's "
                        "translation of the page. 1: guest write faults in anonymous RWX aliases go to FEX first before retrying and "
                        "emulating, so self-decrypting stubs (Atomfall) re-translate cleanly. Logged as [anon-store]. Read once per session.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    # Build 632 (agent ajan62, the upstream v0.2.0 port): engine keys. Three are off by default (a lever for a game that fails today), two are
    # diagnostics that stay on and can be turned off.
    "env.MADEIRA_SWP_LSE2": {"category": "Exceptions & threads", "title": "Complete a misaligned atomic swap in executable memory",
                "kind": "bool", "default": "0",
                "note": "Default off: when a game swaps a value atomically in its own executable memory at an address that is not "
                        "naturally aligned, BCD refuses the write and the game's own error handler recovers (Cuphead, Blasphemous, "
                        "Keep Talking and Nobody Explodes do, and play well). 1: on an iPhone or iPad with the LSE2 feature BCD does "
                        "the swap itself when it stays inside one 16-byte block (a swap that crosses it is still refused). For a "
                        "Unity game that dies of that refusal (The Escapists 2 in upstream's logs). Logged as [swp-emul] ml626 ... "
                        "LSE2 SWPAL. Read at each refused swap.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "env.MADEIRA_ALIAS_HONOR_PROT": {"category": "Exceptions & threads", "title": "Keep executable memory read-only for the emulator",
                "kind": "bool", "default": "0",
                "note": "Default off: when a write to a game's executable memory (an alias that is read-only on purpose) fails, BCD "
                        "makes the page writable again and lets the game go on. 1: BCD leaves such a page alone, so the emulator sees "
                        "the write and throws away its translation of that page first. For a .NET game that patches code it has "
                        "already run and then keeps running the old code (Stardew Valley: the window never opens). Logged as "
                        "[wr-strip] ... (intentional alias protection). Read when the fault happens.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "env.MADEIRA_THREAD_REAP_CHECKED": {"category": "Exceptions & threads", "title": "Check the finished thread before freeing its memory",
                "kind": "bool", "default": "0",
                "note": "Default off. When a thread ends, BCD frees the memory of the thread that ended before it; it never frees the "
                        "ending thread's own memory (an installer that ran several programs in a row hung on that). 1: the memory is "
                        "freed only after a check that the earlier thread is really gone and the same one (the way the EA app already "
                        "works), which takes the memory lock twice at every thread end. Read when a thread ends.",
                "sources": ["build/ntdll-unix/thread_ios.c"]},
    # madeira-bcd kill-reap (build 652; Ubisoft Connect's game starter)
    "env.MADEIRA_KILL_REAP": {"category": "Wine core (ntdll)", "title": "A killed program's resources are released as an exit's",
                "kind": "bool", "default": "0",
                "note": "Default off (build 652). 1: when one program ends another with TerminateProcess (Ubisoft Connect's game starter "
                        "ends the suspended copy of the game it could not inject into this way), the ended program's FEX code buffers, "
                        "window and handles are released as its exit would release them; otherwise they stay allocated until the "
                        "session ends and count against every later program. Set it in the game's own file; read at each such call; "
                        "[kill-reap] lines say when it ran.",
                "sources": ["build/ntdll-unix/process_ios.c"]},
    "env.MADEIRA_FIRST_PROC_OWN_EXIT_FLAG": {"category": "Exceptions & threads", "title": "A launcher that exits first does not unlock memory",
                "kind": "bool", "default": "0",
                "note": "Default off. After the first program of a session (a launcher or a batch file that started the game) has "
                        "ended, BCD stops taking its memory and file-descriptor locks for the rest of the app run. 1: the first "
                        "program gets its own 'exiting' flag like every other one and the locks stay. For launcher-started games "
                        "(GTA V, Red Dead Redemption 2, Skyrim Special Edition); untested as a default. Read when a program ends.",
                "sources": ["build/ntdll-unix/server_ios.c"]},
    "env.MADEIRA_GUEST_CTX": {"category": "Exceptions & threads", "title": "Log the code around a fatal game fault",
                "kind": "bool", "default": "1",
                "note": "Default on. When the game dies of a fault, the log gets the program file and offset of the faulting code, "
                        "its bytes and the callers found on the stack (the first four faults only). 0 turns it off. Logged as "
                        "[guest-ctx]. Read at the first fault.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "env.MADEIRA_SRW_HANG_DIAG_S": {"category": "Exceptions & threads", "title": "Log a 32-bit lock wait that does not end (seconds)",
                "kind": "int", "default": "30",
                "note": "Default 30. When a 32-bit program's thread has waited this many seconds on a lock that other threads hold, the log "
                        "names every thread of that program once (where each one is, its callers and the files they are in). 0 turns it "
                        "off. Reading only: nothing is ever stopped. Logged as [srw-hang]. Read when the program starts.",
                "sources": ["build/ntdll-unix/signal_arm64_ios.c"]},
    "dxmt": {"title": "DXMT options (a=b;c=d)",
             "note": "Exported as DXMT_CONFIG with the options joined by ';', a library game's own dxmt options after these: "
                     "e.g. d3d11.mipClampBC=1;d3d11.preferredMaxFrameRate=30. DXMT reads at most 259 characters of it, "
                     "and nothing at all from a longer value (ml1255)."},
    "metalfx-upscale": {"title": "MetalFX upscaling factor", "kind": "choice",
             "note": "Scales the presented picture with Apple's MetalFX spatial scaler (Direct3D 11 and 12). Usually set per game in Game details > Display. "
                     "fit (To the screen): the factor that brings the game's picture to this screen, at most 2, and none when the picture is already within a "
                     "tenth of the screen's size; without env.MADEIRA_PRESENT_FX a Direct3D 11 game gets it from the size of its desktop, a Direct3D 12 game "
                     "for each swap chain.",
             "choices": [("", "Off"), ("fit", "To the screen"), ("1.5", "1.5x"), ("2", "2x")]},
    # Round 603: "Look like this GPU" (app/Madeira/BCDGPUCards.swift, BCDGPUCardsLive.swift). tests/host/check-gpu-cards.py keeps the choices equal to the app's table.
    "env.MADEIRA_GPU_VENDOR": {"note": "Set by the app for a game's gpu-card choice (four hex digits of the PCI vendor id); win32u names that adapter in the registry, EnumDisplayDevices and D3DKMT. Not for typing: choose a card with gpu-card."},
    "env.MADEIRA_GPU_DEVICE": {"note": "Set by the app for a game's gpu-card choice (four hex digits of the PCI device id). Not for typing: choose a card with gpu-card."},
    "env.MADEIRA_GPU_NAME": {"note": "Set by the app for a game's gpu-card choice: the adapter name Windows reports. Not for typing: choose a card with gpu-card."},
    "gpu-card": {"title": "Look like this GPU", "kind": "choice", "category": "Direct3D 9/10/11 (DXMT)",
             "note": "The graphics card the game is told it has: name, maker and model, the same in Direct3D 9, 10, 11 and 12 (DXGI) and in Windows (EnumDisplayDevices, the registry, D3DKMT). Usually set per game in Game details > Direct3D. Empty: BCD's own Apple GPU, or the GeForce RTX 3060 of \"Show the game an NVIDIA card\". A card here wins over that switch. Nothing runs faster. Video memory is vram-mb.",
             "choices": [("", "As BCD does by default"), ("nvidia", "NVIDIA GeForce RTX 3060"), ("nvidia-gtx1060", "NVIDIA GeForce GTX 1060 6GB"),
                         ("amd", "AMD Radeon RX 6700 XT"),
                         ("amd-rx580", "AMD Radeon RX 580"), ("intel", "Intel UHD Graphics 630"), ("intel-arc", "Intel Arc A770"),
                         ("nvidia-7900gs", "NVIDIA GeForce 7900 GS (older Direct3D 9 games)"),
                         ("apple", "Apple GPU (this phone's own)")]},
    "env.MADEIRA_POSTFX": {"title": "Native Metal Post-FX (allow live tuning)", "kind": "bool", "default": "0", "category": "Graphics",
             "note": "Off by default (0): zero GPU cost. 1 arms the single-pass Metal post-processing presenter at session start across D3D9/10/11/12, OpenGL (Zink/GLES), and Vulkan (MoltenVK, MoltenVK-patched, KosmicKrisp) even when preset is Off, allowing live tuning from the in-game menu.",
             "sources": ["app/Madeira/BCDPostFXLive.swift", "app/Madeira/BCDPostFXEngine.m", "app/Madeira/IOSDisplayShim.m", "tools/patch-winemetal-postfx.py", "app/Madeira/Winios/WiniosGL.m"]},
    "postfx-preset": {"title": "Post-FX preset", "kind": "choice", "category": "Graphics",
             "note": "Native single-pass Metal visual effects preset (FXAA, CAS sharpen, vibrance, bloom, CRT, vignette).",
             "choices": [("", "Off"), ("crisp", "Crisp"), ("vivid", "Vivid"), ("cinema", "Cinema"), ("crt", "CRT Retro"), ("noir", "Noir"), ("custom", "Custom")],
             "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-lut": {"title": "Post-FX 3D LUT (.cube)", "kind": "text", "category": "Graphics",
             "note": "Filename of an imported Adobe .cube 3D LUT under Application Support/BCD/LUTs.",
             "sources": ["app/Madeira/BCDPostFX.swift", "app/Madeira/BCDPostFXLive.swift"]},
    "postfx-sharpen": {"title": "Post-FX sharpness (CAS, 0..100)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "Contrast Adaptive Sharpening strength (0 to 100).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-vibrance": {"title": "Post-FX vibrance (-100..100)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "Perceptual color saturation (-100 monochrome to +100 vivid).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-contrast": {"title": "Post-FX contrast (-50..50)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "Contrast adjustment (-50 to +50).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-brightness": {"title": "Post-FX brightness (-50..50)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "Brightness offset (-50 to +50).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-gamma": {"title": "Post-FX gamma (50..250)", "kind": "int", "default": "100", "category": "Graphics",
             "note": "Gamma curve scaled by 100 (100 = 1.0 neutral).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-vignette": {"title": "Post-FX vignette (0..100)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "Smooth radial edge darkening (0 to 100).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-bloom": {"title": "Post-FX bloom (0..100)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "Highlight glow strength (0 to 100).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-crt": {"title": "Post-FX CRT scanlines (0..100)", "kind": "int", "default": "0", "category": "Graphics",
             "note": "CRT scanlines, subpixel mask, and subtle curvature (0 to 100).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-fxaa": {"title": "Post-FX FXAA anti-aliasing", "kind": "bool", "default": "0", "category": "Graphics",
             "note": "Lightweight post-process FXAA edge smoothing (0 or 1).", "sources": ["app/Madeira/BCDPostFX.swift"]},
    "postfx-lut-strength": {"title": "Post-FX LUT strength (0..100)", "kind": "int", "default": "100", "category": "Graphics",
             "note": "Blend factor for the selected .cube 3D LUT (0 to 100).", "sources": ["app/Madeira/BCDPostFX.swift"]},
}


def category(path):
    p = path.replace("\\", "/")
    rules = [
        ("madeira-d3d12", "Direct3D 12"), ("dxmt", "Direct3D 9/10/11 (DXMT)"),
        ("madeira-dock", "Steam & Dock"), ("FEX/", "x86 emulation (FEX)"),
        ("winegstreamer", "Media"), ("audio", "Audio"), ("madsync", "Synchronisation"),
        ("/sync", "Synchronisation"), ("virtual_ios", "Memory & JIT pool"), ("JITAllocator", "Memory & JIT pool"),
        ("StikJIT", "Memory & JIT pool"), ("signal_", "Exceptions & threads"), ("thread", "Exceptions & threads"),
        ("wine/server", "Wine server"), ("wineserver", "Wine server"), ("win32u", "Windows, display & input"),
        ("Winios", "Windows, display & input"), ("Input", "Windows, display & input"), ("Gamepad", "Controllers"),
        ("Touch", "Controllers"), ("dinput", "Controllers"), ("xinput", "Controllers"),
        ("Steam", "Steam & Dock"), ("Dock", "Steam & Dock"), ("Onboarding", "Steam & Dock"),
        ("Library", "App & front end"), ("FPSOverlay", "App & front end"), ("app/Madeira", "App & front end"),
        ("ntdll", "Wine core (ntdll)"), ("wine/dlls", "Wine libraries"), ("build/", "Wine core (ntdll)"),
    ]
    for needle, name in rules:
        if needle in p:
            return name
    return "Other"


def comment_near(lines, i):
    """The comment on line i, else the nearest comment block within 8 lines above."""
    def trailing(line):
        for m in re.finditer(r'//+|/\*+', line):
            if line[:m.start()].count('"') % 2 == 0:   # not inside a string literal
                return line[m.end():]
        return None
    parts = []
    t = trailing(lines[i])
    if t and t.strip(" */"):
        parts.append(t)
    else:
        j = i - 1
        while j >= 0 and j >= i - 8 and not lines[j].strip().startswith(("//", "/*", "*")) \
                and not lines[j].rstrip().endswith("*/"):
            j -= 1
        block = []
        while j >= 0 and j >= i - 14:
            t = lines[j].strip()
            if t.startswith(("//", "/*", "*")) or t.endswith("*/"):
                if not t.startswith(("//", "/*", "*")):
                    t = trailing(t) or t
                block.insert(0, t)
                j -= 1
            else:
                break
        parts += block
    text = " ".join(parts)
    text = re.sub(r'/\*+|\*+/|//+', ' ', text)
    text = re.sub(r'(^|\s)\*(\s|$)', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip(" *-")
    return (text[:237] + "...") if len(text) > 240 else text


def scan():
    opts = {}
    for repo, dirs in REPOS.items():
        base = os.path.join(ROOT, repo)
        if not os.path.isdir(base):
            continue
        out = subprocess.run(["git", "-C", base, "ls-files", "--"] + dirs,
                             capture_output=True, text=True).stdout.split()
        for rel in out:
            path = os.path.normpath(os.path.join(repo, rel))
            if not path.endswith(EXT) or any(s in path for s in SKIP):
                continue
            try:
                txt = open(os.path.join(ROOT, path), errors="ignore").read()
            except OSError:
                continue
            lines = txt.split("\n")
            for pat, is_env in ((CFG, False), (ENV, True)):
                for m in pat.finditer(txt):
                    reader, name, arg = m.group(1), m.group(2), (m.group(3) or "").strip()
                    if name.endswith("."):   # madeira-bcd: a name built at run time ("env." + name) is no option of its own
                        continue
                    if is_env or reader == "MadeiraConfig.flag":
                        key = "env." + name
                    else:
                        key = name
                    ln = txt.count("\n", 0, m.start())
                    kind = "bool" if reader in BOOL_READERS else "int" if reader in INT_READERS else "text"
                    dflt = ""
                    if reader in ("madeira_cfg_int", "madeira_cfg_bool", "mad_cfg_int_pe"):
                        dflt = arg if re.fullmatch(r'-?\d+|0x[0-9a-fA-F]+', arg or "") else ""
                    elif reader in ("MadeiraConfig.flag", "flag", "envFlag"):
                        dflt = "0" if arg.endswith("false") else "1" if (not arg or arg.endswith("true")) else ""
                    elif reader in ("madeiraSwitch", "madeira_switch_for_caller"):
                        dflt = "32-bit only"
                    elif reader == "MadeiraConfig.bool":
                        dflt = "1" if arg.endswith("true") else "0"
                    o = opts.setdefault(key, {"key": key, "kind": kind, "default": dflt, "sites": []})
                    if o["kind"] == "text" and kind != "text":
                        o["kind"] = kind
                    if not o["default"] and dflt:
                        o["default"] = dflt
                    o["sites"].append((path, ln + 1, comment_near(lines, ln)))
    # The engine code that acts on an option describes it better than the
    # Settings UI that merely reads it back: prefer sites outside app/.
    for o in opts.values():
        sites = sorted(o.pop("sites"), key=lambda s: (s[0].startswith("app/"), s[0], s[1]))
        o["category"] = category(sites[0][0])
        o["note"] = next((n for _, _, n in sites if n), "")
        files = []
        for p, _, _ in sites:                 # file names only: line numbers would make
            if p not in files:                # the catalog stale on every unrelated edit
                files.append(p)
        o["sources"] = files[:3]
    for key, extra in OVERLAY.items():
        o = opts.setdefault(key, {"key": key, "kind": "text", "default": "", "category": "App & front end",
                                  "note": "", "sources": []})
        o.update({k: v for k, v in extra.items()})
    return [opts[k] for k in sorted(opts, key=lambda k: (opts[k]["category"], k.lower()))]


def swift_str(s):
    return json.dumps(s, ensure_ascii=False)


def render(opts):
    out = ["// Generated by build/tools/gen-config-catalog.py from the sources that read each option.",
           "// Do not edit by hand: run the script (tests/host/check-config-catalog.py fails when stale).",
           "", "extension ConfigCatalog {", "    static let generated: [ConfigOption] = ["]
    for o in opts:
        choices = ", ".join(f"({swift_str(v)}, {swift_str(l)})" for v, l in o.get("choices", []))
        sources = ", ".join(swift_str(s) for s in o["sources"])
        out.append(f'        ConfigOption(key: {swift_str(o["key"])}, title: {swift_str(display(o.get("title", "")).replace("iOS-Madeira", "BCD on iOS"))}, '
                   f'kind: .{o["kind"]}, defaultValue: {swift_str(o["default"])}, '
                   f'category: {swift_str(display(o["category"]))}, note: {swift_str(display(o["note"].replace("iOS-Madeira", "BCD on iOS")))}, '
                   f'choices: [{choices}], sources: [{sources}]),')
    out += ["    ]", "}", ""]
    return "\n".join(out)


def main():
    text = render(scan())
    if "--check" in sys.argv:
        cur = open(OUT).read() if os.path.exists(OUT) else ""
        if cur != text:
            print("ConfigCatalog.generated.swift is out of date: run build/tools/gen-config-catalog.py")
            return 1
        print("ConfigCatalog.generated.swift is current")
        return 0
    open(OUT, "w").write(text)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
