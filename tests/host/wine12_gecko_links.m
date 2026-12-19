// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Run against synthetic prefixes or a prepared private test prefix, never a user's installation.
#import "BCDWine12Gecko.h"
#include <stdio.h>

int main(int argc, const char *argv[])
{
    @autoreleasepool {
        if (argc != 5) return 2;
        NSString *windows = [NSString stringWithUTF8String:argv[1]];
        NSString *bundle = [NSString stringWithUTF8String:argv[2]];
        BOOL ready = bcd_gecko64_available(windows, argv[3]);
        BOOL linked = bcd_gecko64_link(NSFileManager.defaultManager, windows, bundle, ready);
        printf("[gecko64] ready=%d linked=%d\n", (int)ready, (int)linked);
        return ((int)ready * 2 + linked) == atoi(argv[4]) ? 0 : 1;
    }
}
