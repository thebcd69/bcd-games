// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
#pragma once

#import <Foundation/Foundation.h>
#include <errno.h>
#include <sys/stat.h>
#include <unistd.h>

// Modified by BCD 2026-12-17. The data-only OLE Automation type library is
// needed by 64-bit IDispatch even without a cached Gecko installer. Unlike
// the pre-existing builtins it may already be supplied by the user. Refresh
// only our own old link and let symlink fail if anything else is there.
static inline BOOL bcd_stdole64_link(NSFileManager *fm, NSString *src, NSString *dst)
{
    struct stat st;
    if (lstat(src.fileSystemRepresentation, &st) || !S_ISREG(st.st_mode)) return NO;
    if (!lstat(dst.fileSystemRepresentation, &st)) {
        if (!S_ISLNK(st.st_mode)) return NO;
        NSString *old = [fm destinationOfSymbolicLinkAtPath:dst error:nil];
        if ([old isEqualToString:src]) return YES;
        if ((![old hasSuffix:@".app/aarch64-windows/stdole2.tlb"] &&
             ![old hasSuffix:@".app/Wine12/aarch64-windows/stdole2.tlb"]) ||
            unlink(dst.fileSystemRepresentation)) return NO;
    } else if (errno != ENOENT) return NO;
    return symlink(src.fileSystemRepresentation, dst.fileSystemRepresentation) == 0;
}

// BCDGeckoFiles exports the cache only after both downloads are complete.
// Wine's applet checks the package hash again. Never start setup on launch.
static BOOL bcd_gecko64_available(NSString *windows, const char *cache)
{
    struct stat st;
    NSString *existing = [windows stringByAppendingPathComponent:@"system32/gecko/2.47.4/wine_gecko/xul.dll"];
    if (!lstat(existing.fileSystemRepresentation, &st) && S_ISREG(st.st_mode) && st.st_size > 0) return YES;
    if (!cache || !*cache) return NO;
    NSString *dir = [NSString stringWithUTF8String:cache];
    if (![dir hasSuffix:@"/WineGecko/cache"]) return NO;
    NSString *msi = [dir stringByAppendingPathComponent:@"wine/wine-gecko-2.47.4-x86_64.msi"];
    return !lstat(msi.fileSystemRepresentation, &st) && S_ISREG(st.st_mode) && st.st_size == 53898752;
}

// Called before the guest starts. Leave system32/mshtml.dll (native ARM64)
// in place. The x64 loader retries sysx64 on an architecture mismatch. COM
// locates the data-only type library directly by its system32 path.
static BOOL bcd_gecko64_link(NSFileManager *fm, NSString *windows, NSString *bundle, BOOL enable)
{
    NSString *root = [bundle stringByAppendingPathComponent:@"gecko-x64"];
    NSArray<NSString *> *names = @[@"sysx64/bcd-gecko", @"system32/mshtml.tlb",
                                   @"sysx64/mshtml.tlb", @"sysx64/mshtml.dll"];
    NSArray<NSString *> *sources = @[root, [root stringByAppendingPathComponent:@"mshtml.tlb"],
                                      [root stringByAppendingPathComponent:@"mshtml.tlb"],
                                      [root stringByAppendingPathComponent:@"mshtml.dll"]];
    struct stat st;
    for (NSString *dir in @[windows, [windows stringByAppendingPathComponent:@"system32"],
                            [windows stringByAppendingPathComponent:@"sysx64"]]) {
        if (lstat(dir.fileSystemRepresentation, &st) || !S_ISDIR(st.st_mode)) return NO;
    }
    if (enable) {
        for (NSString *file in @[@"control.exe", @"appwiz.cpl", @"msi.dll", @"mspatcha.dll", @"odbccp32.dll",
                                 @"rstrtmgr.dll", @"sxs.dll", @"mshtml.dll", @"mshtml.tlb"]) {
            NSString *src = [root stringByAppendingPathComponent:file];
            if (lstat(src.fileSystemRepresentation, &st) || !S_ISREG(st.st_mode)) enable = NO;
        }
    }

    // On an app update the previous bundle UUID may be gone. Only undo our
    // own links, including dangling ones. Never remove a file or directory.
    for (NSUInteger i = 0; i < names.count; ++i) {
        NSString *dest = [windows stringByAppendingPathComponent:names[i]];
        if (lstat(dest.fileSystemRepresentation, &st)) {
            if (errno != ENOENT) enable = NO;
            continue;
        }
        NSString *previous = S_ISLNK(st.st_mode) ? [fm destinationOfSymbolicLinkAtPath:dest error:nil] : nil;
        NSString *suffix = @".app/gecko-x64";
        NSString *legacySuffix = @".app/Wine12/gecko-x64";
        if (i) {
            suffix = [suffix stringByAppendingPathComponent:sources[i].lastPathComponent];
            legacySuffix = [legacySuffix stringByAppendingPathComponent:sources[i].lastPathComponent];
        }
        if ((![previous hasSuffix:suffix] && ![previous hasSuffix:legacySuffix]) ||
            unlink(dest.fileSystemRepresentation)) enable = NO;
    }
    if (!enable) return NO;

    // Link the actual COM server last. A failed link leaves no partly
    // configured HTML provider. symlink() never replaces an existing path.
    for (NSUInteger i = 0; i < names.count; ++i) {
        NSString *dest = [windows stringByAppendingPathComponent:names[i]];
        if (symlink(sources[i].fileSystemRepresentation, dest.fileSystemRepresentation)) {
            for (NSUInteger j = 0; j < i; ++j) {
                NSString *made = [windows stringByAppendingPathComponent:names[j]];
                if ([[fm destinationOfSymbolicLinkAtPath:made error:nil] isEqualToString:sources[j]])
                    unlink(made.fileSystemRepresentation);
            }
            return NO;
        }
    }
    return YES;
}
