#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Replay the Wine 12 ASF callbacks with a short-reading IMFByteStream."""
from pathlib import Path
import subprocess
import sys
import tempfile

PREAMBLE = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t BYTE;
typedef uint64_t UINT64;
typedef int64_t INT64;
typedef uint32_t UINT32, ULONG;
typedef int32_t INT32;
#define AVSEEK_SIZE 0x10000
#define AVSEEK_FORCE 0x20000
#define AVERROR_EOF -99
#define AVERROR(n) (-(n))
#define min(a,b) ((a) < (b) ? (a) : (b))
#define DMO_LOG_CAPPED(...) ((void)0)
#define C_ASSERT(expr) _Static_assert((expr), #expr)
struct dispatch_callback_params { UINT64 callback; };
"""

STUB = r"""
static BYTE data[8209];
static struct stream_context *stream;
static size_t cursor, reads, seeks, chunk, fault;
static uint8_t response[16];
static UINT64 guest;

static int KeUserDispatchCallback(struct dispatch_callback_params *args, size_t bytes, void **out, ULONG *len)
{
    /* A WoW64 callback result need only be 4-byte aligned. */
    *out = response + 4;
    if (args->callback == 1) {
        struct seek_callback_params *s = (void *)args;
        assert(bytes == sizeof(*s) && s->context == guest);
        assert(s->offset >= 0 && (UINT64)s->offset <= sizeof(data));
        ++seeks;
        assert(seeks < 20000);
        UINT64 pos = s->offset;
        if (fault == 4) return 1;
        if (fault == 5) pos = stream->length + 1;
        if (fault == 6) { *out = NULL; *len = sizeof(pos); return 0; }
        if (fault == 7) pos = 0;
        cursor = pos;
        memcpy(*out, &pos, sizeof(pos));
        *len = sizeof(pos);
    } else {
        struct read_callback_params *r = (void *)args;
        assert(args->callback == 2 && bytes == sizeof(*r) && r->context == guest);
        assert(r->size > 0 && (UINT32)r->size <= stream->capacity && cursor <= sizeof(data));
        ++reads;
        if (fault == 1) return 1;
        ULONG n = min((size_t)r->size, sizeof(data) - cursor);
        if (chunk) n = min(n, chunk);
        memcpy(stream->buffer, data + cursor, n);
        cursor += n;
        if (fault == 2) n = stream->capacity + 1;
        if (fault == 3) n = 0;
        memcpy(*out, &n, sizeof(n));
        *len = sizeof(n);
    }
    return 0;
}
"""

BODY = r"""
static struct bcd_dmo_stream io;
static void reset(size_t part)
{
    cursor = reads = seeks = fault = 0;
    chunk = part;
    memset(&io, 0, sizeof(io));
    io.context = stream;
    io.guest = guest;
    io.callbacks.seek_callback = 1;
    io.callbacks.read_callback = 2;
    stream->length = sizeof(data);
    stream->position = stream->size = 0;
    stream->capacity = 128;
}

static void check(size_t pos, size_t n)
{
    BYTE expected[512];
    assert(n <= sizeof(expected) && pos <= sizeof(data));
    size_t remain = min(n, sizeof(data) - pos);
    int got = unix_read_callback(&io, expected, (int)n);
    if (got != (remain ? (int)remain : AVERROR_EOF)) {
        fprintf(stderr, "ASF stream pos=%zu chunk=%zu read=%d expected=%zu\n",pos,chunk,got,remain);
        exit(2);
    }
    assert(!memcmp(expected, data + pos, remain));
    assert(stream->position == pos + remain);
}

int main(void)
{
    stream = calloc(1, sizeof(*stream) + 128);
    assert(stream);
    for (size_t i=0; i<sizeof(data); ++i) data[i]=(BYTE)(i*53u ^ (i>>5));
    for (int arch=0; arch<2; ++arch) {
        guest = arch ? 0x7fff1234abcduLL : 0x40102030;
        for (unsigned part=0; part<4; ++part) {
            reset((int[]){0,29,127,1}[part]);
            assert(unix_seek_callback(&io, 0, AVSEEK_SIZE) == (int64_t)sizeof(data));
            for (size_t i=0; i<sizeof(data); i+=401) check(i,401);
            check(sizeof(data),1);
            if (!chunk) assert(reads == (sizeof(data)+127)/128 && !seeks);
            for (size_t i=0; i<1024; ++i) {
                size_t pos = (i * 937u) % sizeof(data);
                assert(unix_seek_callback(&io, (int64_t)pos, SEEK_SET|AVSEEK_FORCE) == (int64_t)pos);
                check(pos, i%321+1);
            }
            assert(unix_seek_callback(&io,-19,SEEK_END) == (int64_t)sizeof(data)-19);
            check(sizeof(data)-19,10);
            assert(unix_seek_callback(&io,-8,SEEK_CUR) == (int64_t)sizeof(data)-17);
            check(sizeof(data)-17,91);
            assert(unix_seek_callback(&io,1,SEEK_END)==(int64_t)sizeof(data));
        }
        reset(0);
        check(0,14);
        assert(!unix_seek_callback(&io,0,SEEK_SET));
        check(0,44);
        assert(reads==1 && !seeks);
        assert(unix_seek_callback(&io,-100,SEEK_CUR)<0);
        assert(unix_seek_callback(&io,INT64_MAX,SEEK_CUR)<0);
        assert(unix_seek_callback(&io,1,7)<0);
        stream->length=UINT64_MAX;
        assert(unix_seek_callback(&io,0,AVSEEK_SIZE)<0);
        assert(unix_seek_callback(&io,0,SEEK_END)<0);
        check(44,88);
        BYTE buf[8];
        for (size_t i=1; i<=3; ++i) {
            reset(0);
            fault=i;
            assert(unix_read_callback(&io,buf,sizeof(buf))<0);
        }
        for (size_t i=4; i<=7; ++i) {
            reset(0);
            fault=i;
            assert(unix_seek_callback(&io,523,SEEK_SET)<0);
        }
    }
    free(stream);
    puts("PASS Wine 12 ASF native/WoW64 streams, 8192 seeks, partial reads, EOF, failed callbacks and read-ahead");
    return 0;
}
"""


def between(source, start, end):
    a = source.index(start)
    return source[a:source.index(end, a)]


def main():
    source = Path(sys.argv[1]).read_text()
    definitions = Path(sys.argv[2]).read_text()
    code = PREAMBLE + between(definitions, "struct process_attach_params\n{", "enum sample_flag")
    code += between(source, "struct bcd_dmo_stream\n{", "static struct process_attach_params bcd_dmo_callbacks")
    code += STUB + between(source, "static int64_t unix_seek_callback(", "/*********") + BODY
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "stream"
        subprocess.run(["xcrun", "clang", "-std=c11", "-O2", "-Wall", "-Werror",
                        "-fsanitize=undefined,address", "-fno-sanitize-recover=all", "-x", "c",
                        "-", "-o", out], input=code, text=True, check=True)
        subprocess.run([out], check=True, timeout=30)


if __name__ == "__main__":
    main()
