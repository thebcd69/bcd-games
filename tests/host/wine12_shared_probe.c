// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Local guest test only. The controller creates a new throwaway library and
// denies writes everywhere else. Never link this program into an app.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <string.h>

static int read_byte(const char *path)
{
    HANDLE h = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return -1;
    DWORD n = 0;
    unsigned char ch;
    BOOL ok = ReadFile(h, &ch, 1, &n, NULL);
    CloseHandle(h);
    return ok && n == 1 ? ch : -2;
}

static int replace_byte(const char *path, char next)
{
    char tmp[MAX_PATH];
    if (snprintf(tmp, sizeof(tmp), "%s.bcdtmp", path) >= (int)sizeof(tmp)) return 0;
    HANDLE h = CreateFileA(tmp, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    DWORD n = 0;
    BOOL ok = WriteFile(h, &next, 1, &n, NULL) && n == 1 && FlushFileBuffers(h);
    CloseHandle(h);
    return ok && MoveFileExA(tmp, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
}

int main(void)
{
    static const char *paths[] = {
        "C:\\users\\mobile\\Documents\\My Games\\Fixture\\slot.sav",
        "C:\\users\\mobile\\Saved Games\\Fixture\\slot.sav",
        "C:\\users\\mobile\\AppData\\Roaming\\Fixture\\slot.sav",
        "C:\\users\\mobile\\AppData\\LocalLow\\Fixture\\slot.sav",
        "C:\\users\\mobile\\AppData\\Local\\Fixture\\video.ini",
        "C:\\users\\mobile\\Saved Games\\Redirected\\slot.sav",
        "C:\\ProgramData\\Fixture\\slots.sav",
        "C:\\Games\\Shared Fixture\\local.ini",
        "C:\\Program Files (x86)\\Steam\\steamapps\\common\\Shared Fixture\\slot.sav",
        "C:\\Program Files (x86)\\Steam\\userdata\\3\\4242\\remote\\steam.sav",
        "C:\\External\\TestDrive\\Fixture\\slot.sav"
    };
    int turn = read_byte("C:\\Games\\Shared Fixture\\turn.txt");
    if (turn < '1' || turn > '4') return 10;
    for (unsigned i = 0; i < sizeof(paths) / sizeof(paths[0]); i++) {
        if (read_byte(paths[i]) != turn - 1) return 20 + i;
        if (!replace_byte(paths[i], (char)turn)) return 40 + i;
        if (read_byte(paths[i]) != turn) return 60 + i;
    }
    if (read_byte("C:\\Program Files (x86)\\Steam\\steamapps\\appmanifest_4242.acf") != 'M') return 81;
    if (read_byte("C:\\Program Files (x86)\\Steam\\steamapps\\workshop\\content\\4242\\1\\item") != 'W') return 82;
    if (read_byte("C:\\Program Files (x86)\\Steam\\userdata\\4\\4242\\remote\\steam.sav") != 'Z') return 83;
    if (read_byte("C:\\windows\\engine.txt") != (((turn - '0') % 2) ? 'A' : 'B')) return 84;
    if (!replace_byte("C:\\Games\\Shared Fixture\\done.txt", (char)turn)) return 85;
    return 0;
}
