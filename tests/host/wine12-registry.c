/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright 2026 thebcd69 (BCD)
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 * Fixtures for check-wine12-registry.py. All file operations run in its scratch directory.
 */
#define _GNU_SOURCE
#define _DARWIN_C_SOURCE
#include <assert.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef uint16_t WCHAR;
typedef unsigned int data_size_t;
enum { REG_SZ = 1, REG_EXPAND_SZ, REG_BINARY, REG_DWORD, REG_MULTI_SZ = 7 };
enum { KEY_VOLATILE = 1, KEY_DIRTY = 4, KEY_SYMLINK = 8 };
enum { PREFIX_32BIT = 1, PREFIX_64BIT };
#define TICKS_PER_SEC 10000000
static const int64_t ticks_1601_to_1970 = INT64_C(116444736000000000);
static int prefix_type, debug_level;
struct name { WCHAR *name; unsigned len; };
struct key_value { WCHAR *name; unsigned short namelen; unsigned type, len; void *data; };
struct key {
    struct { struct name *name; } obj;
    unsigned flags;
    int last_subkey, last_value;
    struct key *parent, **subkeys;
    struct key_value *values;
    int64_t modif;
    WCHAR *class;
    unsigned classlen;
};
static struct key *get_parent(const struct key *key) { return key->parent; }
static void make_clean(struct key *key) { key->flags &= ~KEY_DIRTY; }
#define dump_operation(key, value, op) ((void)0)

/* A disk error on an intermediate flush, followed by a successful close.
 * Separately test a final close error and an ordinary successful fdopen. */
static int fail_write, fail_close, injected_fd, error_count;
#ifdef __APPLE__
static int inject_write(void *cookie, const char *data, int bytes)
#else
static ssize_t inject_write(void *cookie, const char *data, size_t bytes)
#endif
{
    (void)cookie;
    if (fail_write) {
        fail_write = 0;
        ++error_count;
        errno = ENOSPC;
        return -1;
    }
    return write(injected_fd, data, bytes);
}

static int inject_close(void *cookie)
{
    (void)cookie;
    assert(!close(injected_fd));
    if (!fail_close) return 0;
    ++error_count;
    errno = EIO;
    return -1;
}

static FILE *wrap_file(int fd, const char *mode)
{
    if (!fail_write && !fail_close) return fdopen(fd, mode);
    injected_fd = fd;
#ifdef __APPLE__
    return funopen(NULL, NULL, inject_write, NULL, inject_close);
#else
    cookie_io_functions_t ops = { .write = inject_write, .close = inject_close };
    return fopencookie(NULL, mode, ops);
#endif
}

#define fdopen wrap_file
#include "writers.inc"
#undef fdopen

static unsigned seed = 42;
static unsigned next_number(void)
{
    seed = 1664525u * seed + 1013904223u;
    return seed;
}

static void equal(FILE *a, FILE *b)
{
    unsigned char buf[4096], other[sizeof(buf)];
    size_t n;
    assert(!fflush(a) && !fflush(b));
    assert(ftell(a) > 0 && ftell(a) == ftell(b));
    rewind(a);
    rewind(b);
    do {
        n = fread(buf, 1, sizeof(buf), a);
        assert(n == fread(other, 1, sizeof(other), b));
        assert(!memcmp(buf, other, n));
    } while (n);
    assert(feof(a) && feof(b));
    assert(!fclose(a) && !fclose(b));
}

static void values(FILE *a, FILE *b)
{
    static WCHAR storage[524288];
    unsigned char *large = (unsigned char *)storage;
    WCHAR name[512];
    static const unsigned types[] = { REG_BINARY, REG_SZ, REG_MULTI_SZ, REG_EXPAND_SZ,
                                      REG_DWORD, 0, 0xff, 0xabcdef01, UINT32_MAX };
    struct key_value v = { .name = name, .data = large };
    for (unsigned i = 0; i < sizeof(storage); ++i) large[i] = next_number() >> 24;
    for (unsigned i = 0; i < 512; ++i) name[i] = i < 120 ? 'A' : next_number() >> 16;

    for (unsigned j = 0; j < sizeof(types)/sizeof(*types); ++j) {
        v.type = types[j];
        for (unsigned i = 0; i < 1024; ++i) {
            v.len = i;
            v.namelen = i % 3 == 0 ? 0 : (next_number() % 512) * sizeof(WCHAR);
            if (i >= 2 && (i & 2)) large[i - 1] = large[i - 2] = 0;
            old_dump_value(&v, a);
            dump_value(&v, b);
        }
    }
    v.type = REG_BINARY;
    v.len = sizeof(storage);
    old_dump_value(&v, a);
    dump_value(&v, b);
}

static void paths(FILE *a, FILE *b)
{
    WCHAR ascii[540], special[] = { '[', ']', '\\', '5', '\t', '\n', 0, 7, '3',
                                   31, 127, 128, 0x130, 'c', 0xd800, 0xdc00 };
    struct name root = { special, sizeof(special) }, title = { ascii, 0 };
    struct key base = { .obj.name = &root, .last_subkey = 2, .last_value = -1 };
    struct key child = { .obj.name = &title, .parent = &base, .last_subkey = 0,
                         .last_value = -1, .flags = KEY_SYMLINK };
    struct key leaf = { .obj.name = &title, .parent = &child, .last_subkey = -1,
                        .last_value = -1, .class = special, .classlen = sizeof(special) };
    struct key empty = { .flags = KEY_VOLATILE }, sibling = leaf;
    struct key *kids[] = { &child, &empty, &sibling }, *sub[] = { &leaf };
    sibling.parent = &base;
    sibling.obj.name = &root;
    base.subkeys = kids;
    child.subkeys = sub;
    for (unsigned i = 0; i < 540; ++i) ascii[i] = i < 3 ? special[i] : 'x';
    /* Include exact capacity and wrap boundaries, missing parents, implicit
     * key paths, sibling reuse, and a root with no relative path. */
    for (unsigned i = 0; i < 4096; ++i) {
        prefix_type = i % 3;
        title.len = (i % 541) * sizeof(WCHAR);
        child.modif = i < 2 ? i : (int64_t)(next_number() & INT32_MAX) << 32;
        leaf.modif = child.modif | next_number();
        sibling.modif = ticks_1601_to_1970 + (int64_t)i * TICKS_PER_SEC;
        child.parent = i % 7 ? &base : NULL;
        child.flags = i & KEY_SYMLINK;
        leaf.obj.name = i % 4 ? &title : &root;
        base.flags = i % 2 ? KEY_SYMLINK : 0;
        old_save_all_subkeys(&base, a);
        save_all_subkeys(&base, b);
    }
}

static void commit(int probe)
{
    const char *path = "sample.reg";
    static unsigned char data[32768];
    WCHAR id = 'A';
    struct name root = { &id, sizeof(id) };
    struct key_value v = { .type = REG_BINARY, .data = data, .len = sizeof(data) };
    struct key key = { .obj.name = &root, .last_subkey = -1, .last_value = 0,
                       .values = &v, .flags = KEY_DIRTY };
    if (probe) {
        /* Run only on the requested source. Some libcs also fail the close. */
        FILE *file = fopen(path, "w");
        assert(file && fputs("previous", file) >= 0 && !fclose(file));
        fail_write = 1;
        int ok = old_save_branch(&key, path);
        char buf[9] = {0};
        file = fopen(path, "r");
        assert(file && error_count == 1);
        int preserved = fread(buf, 1, sizeof(buf), file) == 8 && !strcmp(buf, "previous");
        assert(!fclose(file));
        printf("[registry-io] injected=ENOSPC save=%d dirty=%d preserved=%d\n",
               ok, !!(key.flags & KEY_DIRTY), preserved);
        return;
    }
    assert(old_save_branch(&key, "expected.reg"));
    key.flags = KEY_DIRTY;
    for (int i = 0; i < 2; ++i) {
        char buf[32] = {0};
        FILE *f = fopen(path, "w");
        assert(f && fputs("previous", f) >= 0 && !fclose(f));
        fail_write = !i;
        fail_close = i;
        assert(!save_branch(&key, path));
        assert(error_count == i + 1 && (key.flags & KEY_DIRTY));
        f = fopen(path, "r");
        assert(f && fread(buf, 1, sizeof(buf), f) == 8 && !strcmp(buf, "previous"));
        assert(!fclose(f));
        if (!i) puts("[registry-io] injected=ENOSPC save=0 dirty=1 preserved=1");
    }
    fail_close = 0;
    assert(save_branch(&key, path) && !(key.flags & KEY_DIRTY));
    assert(save_branch(&key, path));
    FILE *a = fopen(path, "r"), *b = fopen("expected.reg", "r");
    assert(a && b);
    assert(!fseek(a, 0, SEEK_END) && !fseek(b, 0, SEEK_END));
    equal(a, b);
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "--before")) {
        commit(1);
        return 0;
    }
    FILE *a = tmpfile(), *b = tmpfile();
    assert(a && b);
    values(a, b);
    paths(a, b);
    equal(a, b);
    commit(0);
    puts("PASS Wine registry: 9217 values, 4096 trees, write/close errors and retry");
    return 0;
}
