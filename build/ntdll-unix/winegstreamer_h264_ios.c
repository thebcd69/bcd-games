/*
 * BCD (madeira-bcd): the H.264 and AAC decoder transforms of winegstreamer's unix side, on VideoToolbox and AudioToolbox.
 *
 * SPDX-License-Identifier: LGPL-2.1-or-later
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 *
 * #included by winegstreamer_unixlib_ios.c after winegstreamer_vproc_ios.c, whose WMV helpers it uses (wmv_video_format,
 * wmv_fmt_from_guid, wmv_layout_for, wmv_convert, wmv_min_pitch) and before the unix call entries.
 *
 * WHY (2026-12-10, PUKEY GODDESS SHOT TRICK, Unreal Engine 5.8): the game plays every cutscene, its intro and its menu art as
 * MP4 movies (H.264 Main/High at up to 2560x1440, AAC-LC stereo 48 kHz) through Unreal's Electra player, which decodes with
 * Windows' own decoder MFTs: MFTEnumEx(MFT_CATEGORY_VIDEO_DECODER, H264) finds CLSID_MSH264DecoderMFT (registered in the
 * prefix as msmpeg2vdec.dll) and the audio decoder finds CLSID_MSAACDecMFT (msauddecmft.dll). The 64-bit set shipped neither
 * DLL ("[dll-missing] L"msmpeg2vdec.dll" status=c0000135" in the device log) and this unix side refused every H.264 and AAC
 * wg_transform, so every movie stayed black. Both DLLs forward to winegstreamer.dll (h264_decoder_create, aac_decoder_create),
 * whose wg_transform lands here: env.MADEIRA_OPTIN_DLLS = msmpeg2vdec,msauddecmft (tools/build-wine-extra-dlls.sh builds them
 * as -optin DLLs) with env.MADEIRA_WG_64BIT = 1, which WineProcessBridge.m sets for a list that names either of them.
 *
 * REACH: the 64-bit table only (wma_transform_create). A 32-bit caller's create is as before. Without the opt-in DLLs nothing a
 * game does today reaches this code: no other shipped DLL creates winegstreamer's H.264 or AAC decoder.
 *
 * H.264: the MFT's input is an Annex B byte stream (start codes), as for Windows' decoder; a length-prefixed (avcC style)
 * stream is accepted too. The parameter sets come in band, or as the input type's MF_MT_USER_DATA (avcC or Annex B): winegstreamer
 * passes no MF_MT_MPEG_SEQUENCE_HEADER for H.264, which tools/patch-wine-h264-mft-cpu-output.py makes it hand over as user data.
 * Decoding is VideoToolbox's, through the backend of wg_parser_apple_ios.c (wg_parser_backend_ios.h), opened at the first SPS and
 * PPS and opened again when they change. Pictures come back in decode order and leave in time stamp order; a picture whose time is
 * before one already handed out cannot be shown, so it is dropped and one more picture is held back from then on (none for a stream
 * without B frames, which is every movie of this game but one).
 * Output: NV12 (the copy), I420/IYUV, YV12, YUY2 (and the other formats wmv_convert writes). The output type's frame size is the
 * picture's: the first picture of another size than the type answers MF_E_TRANSFORM_STREAM_CHANGE (the attrs' allow_format_change,
 * which winegstreamer's H.264 decoder sets), get_output_type then has the picture's size and the caller sets it, as with Windows'
 * decoder. A picture of another size than a type set later is cropped, or padded with black.
 *
 * AAC: WAVE_FORMAT_RAW_AAC1 (the AudioSpecificConfig is the user data; Electra's "RAW AAC"), WAVE_FORMAT_MPEG_HEAAC with payload
 * type 0 (raw) or 1 (ADTS) and WAVE_FORMAT_MPEG_ADTS_AAC. Without a config one is made from the rate and channels (AAC-LC), or from
 * the first ADTS header. Decoded by AudioToolbox to float; written as float32 or 16-bit PCM. Each decoded block takes the time of
 * the oldest packet whose output has not come out yet (AudioToolbox may hold the first packet back).
 *
 * Log lines: "[h264] ..." and "[aac] ...", capped.
 */

#define MADEIRA_H264_MAGIC 0x48323634  /* 'H264' */
#define MADEIRA_AAC_MAGIC  0x41414344  /* 'AACD' */
#define H264_MAX_LOGS 120
#define H264_MAX_HELD 16
#define H264_MAX_REORDER 4
#define H264_MAX_PPS 8
#define H264_MAX_PARAM 1024            /* bytes kept of one SPS or PPS */
#define AAC_MAX_PTS 32
#define AAC_MAX_CHANNELS 8

#define MADEIRA_WAVE_FORMAT_RAW_AAC1     0x00ff
#define MADEIRA_WAVE_FORMAT_MPEG_ADTS_AAC 0x1600
#define MADEIRA_WAVE_FORMAT_MPEG_HEAAC   0x1610

/* The backends: the platform's on iOS, the host test's under MADEIRA_WG_HOST_BACKENDS (tests/host/check-h264-aac-mft.py, which
 * also runs on macOS) and elsewhere. A backend without functions (another host test's placeholder) counts as none. */
#if defined(__APPLE__) && !defined(MADEIRA_WG_HOST_BACKENDS)
static const struct mav_video_backend *h264_video_backend( void ) { return &mav_apple_video_backend; }
static const struct mav_audio_backend *aac_audio_backend( void ) { return &mav_apple_audio_backend; }
#else
static const struct mav_video_backend *h264_host_video_backend;
static const struct mav_audio_backend *aac_host_audio_backend;
static const struct mav_video_backend *h264_video_backend( void ) { return h264_host_video_backend; }
static const struct mav_audio_backend *aac_audio_backend( void ) { return aac_host_audio_backend; }
#endif

static unsigned int h264_log_count;

static void h264_log( const char *tag, const char *fmt, ... ) __attribute__((format(printf, 2, 3)));
static void h264_log( const char *tag, const char *fmt, ... )
{
    char buf[640];
    va_list args;
    unsigned int n;
    int len;

    n = __atomic_add_fetch( &h264_log_count, 1, __ATOMIC_RELAXED );
    if (n > H264_MAX_LOGS)
    {
        if (n == H264_MAX_LOGS + 1) dprintf( 2, "[%s] further lines suppressed\n", tag );
        return;
    }
    va_start( args, fmt );
    len = vsnprintf( buf, sizeof(buf), fmt, args );
    va_end( args );
    if (len <= 0) return;
    dprintf( 2, "[%s] %s%s", tag, buf, buf[strlen(buf) - 1] == '\n' ? "" : "\n" );
}

/***********************************************************************
 *           H.264 bitstream helpers (no Wine or Apple type: the host test calls them directly)
 */

/* The RBSP of a NAL unit after its header byte, emulation prevention bytes (00 00 03) removed; at most out_size bytes. */
static size_t h264_rbsp( const BYTE *nal, size_t size, BYTE *out, size_t out_size )
{
    size_t i, n = 0;
    int zeros = 0;

    for (i = 1; i < size && n < out_size; i++)
    {
        if (zeros >= 2 && nal[i] == 3)
        {
            zeros = 0;
            continue;
        }
        zeros = nal[i] ? 0 : zeros + 1;
        out[n++] = nal[i];
    }
    return n;
}

/* One Exp-Golomb ue(v) at *bit; FALSE past the end. */
static BOOL h264_ue( const BYTE *b, size_t size, size_t *bit, UINT32 *value )
{
    unsigned int zeros = 0, i;
    UINT32 v = 0;

    for (;;)
    {
        if (*bit >= size * 8) return FALSE;
        if ((b[*bit >> 3] >> (7 - (*bit & 7))) & 1) break;
        if (++zeros > 31) return FALSE;
        (*bit)++;
    }
    (*bit)++;
    for (i = 0; i < zeros; i++)
    {
        if (*bit >= size * 8) return FALSE;
        v = (v << 1) | ((b[*bit >> 3] >> (7 - (*bit & 7))) & 1);
        (*bit)++;
    }
    *value = (zeros ? (1u << zeros) - 1 : 0) + v;
    return TRUE;
}

/* Where the next Annex B start code (00 00 01) at or after `from` begins, `size` if none. */
static size_t h264_find_start( const BYTE *p, size_t size, size_t from )
{
    size_t i;

    for (i = from; i + 3 <= size; i++)
        if (!p[i] && !p[i + 1] && p[i + 2] == 1) return i;
    return size;
}

static BOOL h264_is_annexb( const BYTE *p, size_t size )
{
    return (size >= 3 && !p[0] && !p[1] && p[2] == 1) || (size >= 4 && !p[0] && !p[1] && !p[2] && p[3] == 1);
}

/* Whether the buffer is exactly a chain of `len`-byte big-endian lengths and NAL units, each with a valid header
 * (forbidden_zero_bit clear, a type other than 0). */
static BOOL h264_is_length_prefixed( const BYTE *p, size_t size, unsigned int len )
{
    size_t pos = 0;

    if (len < 1 || len > 4 || !size) return FALSE;
    while (pos < size)
    {
        size_t n = 0;
        unsigned int i;
        if (size - pos < len) return FALSE;
        for (i = 0; i < len; i++) n = (n << 8) | p[pos + i];
        pos += len;
        if (!n || n > size - pos) return FALSE;
        if ((p[pos] & 0x80) || !(p[pos] & 0x1f)) return FALSE;
        pos += n;
    }
    return pos == size;
}

typedef void (*h264_nal_fn)( void *ctx, const BYTE *nal, size_t size );

/* Calls `fn` for each NAL unit of `p`: length-prefixed by `len` bytes (4 when `len` is 0) when it is exactly a clean chain of
 * them, else Annex B when it starts with a start code. The chain is tried first: a length-prefixed sample whose first NAL unit is
 * 256 to 511 bytes long starts 00 00 01, like a start code, while an Annex B sample almost never forms an exact chain of valid
 * NAL headers. Returns the number of NAL units, or -1 for a buffer that is neither. Trailing zero bytes of a NAL unit (a 4-byte
 * start code's first byte, cabac_zero_words) are not part of it. */
static int h264_for_each_nal( const BYTE *p, size_t size, unsigned int len, h264_nal_fn fn, void *ctx )
{
    int count = 0;

    if (!len) len = 4;
    if (!h264_is_length_prefixed( p, size, len ) && h264_is_annexb( p, size ))
    {
        size_t start = h264_find_start( p, size, 0 );
        while (start < size)
        {
            size_t begin = start + 3, end = h264_find_start( p, size, begin ), stop = end;
            while (stop > begin && !p[stop - 1]) stop--;
            if (stop > begin)
            {
                fn( ctx, p + begin, stop - begin );
                count++;
            }
            start = end;
        }
        return count;
    }
    if (!h264_is_length_prefixed( p, size, len )) return -1;
    while (size)
    {
        size_t n = 0;
        unsigned int i;
        for (i = 0; i < len; i++) n = (n << 8) | p[i];
        p += len;
        size -= len;
        fn( ctx, p, n );
        count++;
        p += n;
        size -= n;
    }
    return count;
}

/***********************************************************************
 *           the H.264 transform
 */
struct h264_held
{
    void *pic;                  /* the backend's picture */
    INT64 pts, duration;        /* INT64_MIN: unknown */
};

struct h264_transform
{
    UINT32 magic;               /* first member, as the other transforms': the entries tell them apart */
    pthread_mutex_t lock;

    const struct mav_video_backend *backend;
    void *dec;                  /* opened at the first SPS and PPS */
    BOOL dec_failed;            /* the backend refused these parameter sets: wait for others */
    BOOL params_changed;        /* an SPS or PPS changed since the decoder was opened */
    BYTE sps[H264_MAX_PARAM];
    UINT32 sps_size;
    BYTE pps[H264_MAX_PPS][H264_MAX_PARAM];
    UINT32 pps_size[H264_MAX_PPS];
    unsigned int in_nal_len;    /* from an avcC in the user data; 0: 4 */

    BYTE *au;                   /* one access unit for the backend, 4-byte length-prefixed */
    size_t au_cap, au_len;
    BOOL au_vcl;                /* it holds a slice */

    struct h264_held held[H264_MAX_HELD];   /* decoded, by time stamp */
    unsigned int held_n;
    unsigned int reorder;       /* pictures held back so they leave in time stamp order */
    INT64 last_out_pts;
    BOOL have_last_out;

    UINT32 in_width, in_height, fps_n, fps_d;
    BOOL preserve_timestamps, allow_format_change;

    MFVIDEOFORMAT out_format;   /* what get_output_type answers */
    enum wmv_fmt out_fmt;
    UINT32 out_width, out_height;
    BOOL out_flip;

    BYTE *scratch;              /* NV12's chroma split into U and V for wmv_convert */
    size_t scratch_cap;
    BOOL draining, discontinuity, first_logged;

    UINT64 pushed, pushed_bytes, aus, pictures, no_params, no_room, late;
    UINT32 decode_errors, map_errors, param_errors;
    double decode_ms, decode_ms_max, convert_ms, convert_ms_max;
};

static struct h264_transform *h264_get( wg_transform_t handle )
{
    struct h264_transform *t = (struct h264_transform *)(UINT_PTR)handle;
    return t && t->magic == MADEIRA_H264_MAGIC ? t : NULL;
}

static BOOL h264_is_handle( wg_transform_t handle )
{
    return h264_get( handle ) != NULL;
}

static BOOL h264_guid( const GUID *g )
{
    static const GUID h264_es = {0x3f40f4f0, 0x5622, 0x4ff8, {0xb6, 0xd8, 0xa1, 0x7a, 0x58, 0x4b, 0xee, 0x5e}};

    if (IsEqualGUID( g, &h264_es )) return TRUE;
    if (!wmv_guid_is_mf( g )) return FALSE;
    switch (g->Data1)
    {
    case WMV_FOURCC( 'H', '2', '6', '4' ):
    case WMV_FOURCC( 'h', '2', '6', '4' ):
    case WMV_FOURCC( 'A', 'V', 'C', '1' ):
    case WMV_FOURCC( 'a', 'v', 'c', '1' ):
        return TRUE;
    }
    return FALSE;
}

static BOOL h264_wanted( const struct wg_transform_create_params *params )
{
    const MFVIDEOFORMAT *in = wmv_video_format( &params->input_type );
    return in && h264_guid( &in->guidFormat );
}

static BOOL h264_ready( const struct h264_transform *t )
{
    return t->held_n > t->reorder || (t->draining && t->held_n);
}

static void h264_release_held( struct h264_transform *t )
{
    unsigned int i;

    for (i = 0; i < t->held_n; i++) t->backend->release( t->held[i].pic );
    t->held_n = 0;
}

/* An SPS or PPS, from the stream or from the type's user data. */
static void h264_take_param( struct h264_transform *t, const BYTE *nal, size_t size )
{
    int type = nal[0] & 0x1f;

    if (size < 2 || size > H264_MAX_PARAM)
    {
        if (t->param_errors++ < 4)
            h264_log( "h264", "%s of %zu bytes ignored (transform %p)", type == 7 ? "SPS" : "PPS", size, t );
        return;
    }
    if (type == 7)
    {
        if (size < 4) return;
        if (size != t->sps_size || memcmp( t->sps, nal, size ))
        {
            memcpy( t->sps, nal, size );
            t->sps_size = size;
            t->params_changed = TRUE;
        }
    }
    else
    {
        BYTE rbsp[16];
        size_t bit = 0, n = h264_rbsp( nal, size, rbsp, sizeof(rbsp) );
        UINT32 id;

        if (!h264_ue( rbsp, n, &bit, &id ) || id >= H264_MAX_PPS)
        {
            if (t->param_errors++ < 4) h264_log( "h264", "PPS with an id this decoder does not keep ignored (transform %p)", t );
            return;
        }
        if (size != t->pps_size[id] || memcmp( t->pps[id], nal, size ))
        {
            memcpy( t->pps[id], nal, size );
            t->pps_size[id] = size;
            t->params_changed = TRUE;
        }
    }
}

/* A NAL unit of a pushed sample: parameter sets are kept, slices and SEI go into the access unit, the rest is dropped. */
static void h264_nal( void *ctx, const BYTE *nal, size_t size )
{
    struct h264_transform *t = ctx;
    int type = nal[0] & 0x1f;

    if (type == 7 || type == 8)
    {
        h264_take_param( t, nal, size );
        return;
    }
    if (!(type >= 1 && type <= 6)) return;   /* AUD, end of sequence/stream, filler and the rest */
    if (!buffer_reserve( &t->au, &t->au_cap, t->au_len + 4 + size )) return;
    t->au[t->au_len] = (BYTE)(size >> 24);
    t->au[t->au_len + 1] = (BYTE)(size >> 16);
    t->au[t->au_len + 2] = (BYTE)(size >> 8);
    t->au[t->au_len + 3] = (BYTE)size;
    memcpy( t->au + t->au_len + 4, nal, size );
    t->au_len += 4 + size;
    if (type != 6) t->au_vcl = TRUE;
}

static void h264_codec_param( void *ctx, const BYTE *nal, size_t size )
{
    int type = nal[0] & 0x1f;
    if (type == 7 || type == 8) h264_take_param( ctx, nal, size );
}

/* The type's user data: an avcC (first byte 1) or Annex B parameter sets. */
static void h264_take_codec_data( struct h264_transform *t, const BYTE *data, size_t size )
{
    if (size >= 7 && data[0] == 1)
    {
        size_t pos = 6, i, n;
        unsigned int count = data[5] & 0x1f, group;

        t->in_nal_len = (data[4] & 3) + 1;
        for (group = 0; group < 2; group++)
        {
            if (group)
            {
                if (pos >= size) break;
                count = data[pos++];
            }
            for (i = 0; i < count; i++)
            {
                if (pos + 2 > size) return;
                n = (data[pos] << 8) | data[pos + 1];
                pos += 2;
                if (!n || n > size - pos) return;
                h264_take_param( t, data + pos, n );
                pos += n;
            }
        }
        return;
    }
    if (h264_for_each_nal( data, size, 4, h264_codec_param, t ) < 0)
        h264_log( "h264", "the type's %zu bytes of codec data are neither avcC nor Annex B; ignored (transform %p)", size, t );
}

/* An avcC of the kept parameter sets (the backend's open wants one); 0 while an SPS or every PPS is missing. */
static size_t h264_build_avcc( const struct h264_transform *t, BYTE *out, size_t cap )
{
    unsigned int i, npps = 0;
    size_t n;

    if (t->sps_size < 4) return 0;
    for (i = 0; i < H264_MAX_PPS; i++) if (t->pps_size[i]) npps++;
    if (!npps) return 0;
    if (cap < 8 + t->sps_size + 1 + npps * (2 + H264_MAX_PARAM)) return 0;
    out[0] = 1;
    out[1] = t->sps[1];         /* profile_idc */
    out[2] = t->sps[2];         /* constraint flags */
    out[3] = t->sps[3];         /* level_idc */
    out[4] = 0xff;              /* 4-byte lengths */
    out[5] = 0xe1;              /* one SPS */
    out[6] = (BYTE)(t->sps_size >> 8);
    out[7] = (BYTE)t->sps_size;
    memcpy( out + 8, t->sps, t->sps_size );
    n = 8 + t->sps_size;
    out[n++] = (BYTE)npps;
    for (i = 0; i < H264_MAX_PPS; i++)
    {
        if (!t->pps_size[i]) continue;
        out[n++] = (BYTE)(t->pps_size[i] >> 8);
        out[n++] = (BYTE)t->pps_size[i];
        memcpy( out + n, t->pps[i], t->pps_size[i] );
        n += t->pps_size[i];
    }
    return n;
}

static BOOL h264_open( struct h264_transform *t )
{
    size_t cap = 8 + H264_MAX_PARAM + 1 + H264_MAX_PPS * (2 + H264_MAX_PARAM), n;
    char why[256] = "";
    BYTE *avcc;

    if (t->dec && !t->params_changed) return TRUE;
    if (!t->dec && t->dec_failed && !t->params_changed) return FALSE;
    if (!(avcc = malloc( cap ))) return FALSE;
    if (!(n = h264_build_avcc( t, avcc, cap )))
    {
        free( avcc );
        return FALSE;
    }
    if (t->dec)
    {
        h264_log( "h264", "parameter sets changed: the decoder is opened again (transform %p)", t );
        t->backend->close( t->dec );
        t->dec = NULL;
    }
    t->params_changed = FALSE;
    t->dec = t->backend->open( MAV_BACKEND_H264, avcc, (uint32_t)n, t->in_width, t->in_height, why, sizeof(why) );
    free( avcc );
    if (!t->dec)
    {
        t->dec_failed = TRUE;
        h264_log( "h264", "%s refused the stream (profile %u, level %u): %s (transform %p)", t->backend->name,
                  t->sps[1], t->sps[3], why, t );
        return FALSE;
    }
    t->dec_failed = FALSE;
    h264_log( "h264", "decoder opened on %s: profile %u, level %u, SPS %u bytes (transform %p)", t->backend->name,
              t->sps[1], t->sps[3], (unsigned)t->sps_size, t );
    return TRUE;
}

static BOOL h264_before( INT64 a, INT64 b )
{
    return a != INT64_MIN && (b == INT64_MIN || a < b);
}

/* The backend's picture, in decode order, while push waits in decode (no lock taken here: push holds it). */
static void h264_emit( void *ctx, void *pic, int64_t pts, int64_t duration )
{
    struct h264_transform *t = ctx;
    unsigned int i;

    if (pts != INT64_MIN && t->have_last_out && pts < t->last_out_pts)
    {
        /* Before a picture already handed out: it cannot be shown. The stream reorders, so hold one more back. */
        if (t->reorder < H264_MAX_REORDER) t->reorder++;
        if (t->late++ < 4)
            h264_log( "h264", "a picture at %lld came after %lld: dropped, %u held back from now on (transform %p)",
                      (long long)pts, (long long)t->last_out_pts, t->reorder, t );
        t->backend->release( pic );
        return;
    }
    if (t->held_n == H264_MAX_HELD)
    {
        t->backend->release( pic );
        if (t->late++ < 4) h264_log( "h264", "no room for a decoded picture: dropped (transform %p)", t );
        return;
    }
    for (i = t->held_n; i > 0 && h264_before( (INT64)pts, t->held[i - 1].pts ); i--) t->held[i] = t->held[i - 1];
    t->held[i].pic = pic;
    t->held[i].pts = pts;
    t->held[i].duration = duration;
    t->held_n++;
}

/* The output type as set, kept at sizeof(MFVIDEOFORMAT) (no user data: get_output_type hands it back as it is). */
static BOOL h264_set_output( struct h264_transform *t, const struct wg_media_type *type )
{
    const MFVIDEOFORMAT *format = wmv_video_format( type );
    enum wmv_fmt fmt;
    UINT32 w, h;

    if (!format || !(fmt = wmv_fmt_from_guid( &format->guidFormat ))) return FALSE;
    w = format->videoInfo.dwWidth ? format->videoInfo.dwWidth : t->in_width;
    h = format->videoInfo.dwHeight ? format->videoInfo.dwHeight : t->in_height;
    if (w > WMV_MAX_DIMENSION || h > WMV_MAX_DIMENSION) return FALSE;
    if ((!w || !h) && !t->allow_format_change) return FALSE;
    memcpy( &t->out_format, format, sizeof(t->out_format) );
    t->out_format.dwSize = sizeof(t->out_format);
    t->out_format.videoInfo.dwWidth = w;
    t->out_format.videoInfo.dwHeight = h;
    if (!t->out_format.videoInfo.FramesPerSecond.Numerator && t->fps_n && t->fps_d)
    {
        t->out_format.videoInfo.FramesPerSecond.Numerator = t->fps_n;
        t->out_format.videoInfo.FramesPerSecond.Denominator = t->fps_d;
    }
    t->out_fmt = fmt;
    t->out_width = w;
    t->out_height = h;
    t->out_flip = !!(format->videoInfo.VideoFlags & MFVideoFlag_BottomUpLinearRep);
    return TRUE;
}

/* The first picture of another size: the output type takes the picture's size (and its apertures). */
static void h264_stream_size( struct h264_transform *t, UINT32 w, UINT32 h )
{
    MFVideoArea area;

    memset( &area, 0, sizeof(area) );
    area.Area.cx = w;
    area.Area.cy = h;
    t->out_format.videoInfo.dwWidth = w;
    t->out_format.videoInfo.dwHeight = h;
    t->out_format.videoInfo.GeometricAperture = area;
    t->out_format.videoInfo.MinimumDisplayAperture = area;
    t->out_format.videoInfo.PanScanAperture = area;
    t->out_width = w;
    t->out_height = h;
}

static void h264_free( struct h264_transform *t )
{
    if (t->backend) h264_release_held( t );
    if (t->dec) t->backend->close( t->dec );
    free( t->au );
    free( t->scratch );
    pthread_mutex_destroy( &t->lock );
    t->magic = 0;
    free( t );
}

static NTSTATUS h264_transform_create( struct wg_transform_create_params *params )
{
    const MFVIDEOFORMAT *in = wmv_video_format( &params->input_type );
    const MFVIDEOFORMAT *out = wmv_video_format( &params->output_type );
    const struct mav_video_backend *backend = h264_video_backend();
    struct h264_transform *t;

    params->transform = 0;
    if (!in || !out || !h264_guid( &in->guidFormat )) return STATUS_NOT_SUPPORTED;
    if (!wmv_fmt_from_guid( &out->guidFormat ))
    {
        h264_log( "h264", "refused: output format %08x-... is not one this decoder writes", (unsigned)out->guidFormat.Data1 );
        return STATUS_NOT_SUPPORTED;
    }
    if (!backend || !backend->supports || !backend->supports( MAV_BACKEND_H264 ))
    {
        h264_log( "h264", "refused: no H.264 decoder backend in this build" );
        return STATUS_NOT_SUPPORTED;
    }
    if (!(t = calloc( 1, sizeof(*t) ))) return STATUS_NO_MEMORY;
    pthread_mutex_init( &t->lock, NULL );
    t->magic = MADEIRA_H264_MAGIC;
    t->backend = backend;
    t->in_width = in->videoInfo.dwWidth;
    t->in_height = in->videoInfo.dwHeight;
    t->fps_n = in->videoInfo.FramesPerSecond.Numerator;
    t->fps_d = in->videoInfo.FramesPerSecond.Denominator;
    t->preserve_timestamps = params->attrs.preserve_timestamps;
    t->allow_format_change = params->attrs.allow_format_change;
    if (!h264_set_output( t, &params->output_type ))
    {
        h264_log( "h264", "refused: output type %s %ux%u", wmv_fmt_name( wmv_fmt_from_guid( &out->guidFormat ) ),
                  (unsigned)out->videoInfo.dwWidth, (unsigned)out->videoInfo.dwHeight );
        h264_free( t );
        return STATUS_NOT_SUPPORTED;
    }
    if (in->dwSize > sizeof(*in)) h264_take_codec_data( t, (const BYTE *)in + sizeof(*in), in->dwSize - sizeof(*in) );

    h264_log( "h264", "created %ux%u fps=%u/%u codec data=%u bytes -> %s %ux%u%s%s (transform %p)", (unsigned)t->in_width,
              (unsigned)t->in_height, (unsigned)t->fps_n, (unsigned)t->fps_d,
              (unsigned)(in->dwSize > sizeof(*in) ? in->dwSize - sizeof(*in) : 0), wmv_fmt_name( t->out_fmt ),
              (unsigned)t->out_width, (unsigned)t->out_height, t->out_flip ? " bottom-up" : "",
              t->allow_format_change ? ", size from the stream" : "", t );
    params->transform = (wg_transform_t)(UINT_PTR)t;
    return STATUS_SUCCESS;
}

static NTSTATUS h264_destroy( wg_transform_t handle )
{
    struct h264_transform *t = h264_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    if (t->pushed || t->pictures)
        h264_log( "h264", "stats (transform %p): pushed=%llu (%llu bytes) access units=%llu pictures=%llu without SPS/PPS=%llu "
                  "no_room=%llu late=%llu decode_errors=%u map_errors=%u reorder=%u decode avg=%.2f max=%.2f ms, "
                  "convert avg=%.2f max=%.2f ms", t, (unsigned long long)t->pushed, (unsigned long long)t->pushed_bytes,
                  (unsigned long long)t->aus, (unsigned long long)t->pictures, (unsigned long long)t->no_params,
                  (unsigned long long)t->no_room, (unsigned long long)t->late, t->decode_errors, t->map_errors, t->reorder,
                  t->aus ? t->decode_ms / t->aus : 0.0, t->decode_ms_max,
                  t->pictures ? t->convert_ms / t->pictures : 0.0, t->convert_ms_max );
    pthread_mutex_unlock( &t->lock );
    h264_free( t );
    return STATUS_SUCCESS;
}

static NTSTATUS h264_push_data( wg_transform_t handle, struct wg_sample *sample, const void *data, HRESULT *result )
{
    struct h264_transform *t = h264_get( handle );
    INT64 pts, duration;
    double t0;
    int ret, nals;

    if (!t || !sample) return STATUS_INVALID_HANDLE;
    if (sample->size && !data) return STATUS_INVALID_PARAMETER;

    pthread_mutex_lock( &t->lock );
    if (!sample->size)
    {
        pthread_mutex_unlock( &t->lock );
        *result = S_OK;
        return STATUS_SUCCESS;
    }
    if (h264_ready( t ))
    {
        /* a picture can leave: the caller reads it and pushes again */
        t->no_room++;
        pthread_mutex_unlock( &t->lock );
        *result = MF_E_NOTACCEPTING;
        return STATUS_SUCCESS;
    }
    if (t->draining)
    {
        /* new input after a drain starts a new stream */
        t->draining = FALSE;
        t->have_last_out = FALSE;
    }
    if (sample->flags & WG_SAMPLE_FLAG_DISCONTINUITY) t->discontinuity = TRUE;
    t->pushed++;
    t->pushed_bytes += sample->size;

    t->au_len = 0;
    t->au_vcl = FALSE;
    nals = h264_for_each_nal( data, sample->size, t->in_nal_len, h264_nal, t );
    if (nals < 0)
    {
        if (t->decode_errors++ < 4)
            h264_log( "h264", "a %u-byte sample is neither Annex B nor length-prefixed: dropped (transform %p)",
                      (unsigned)sample->size, t );
        pthread_mutex_unlock( &t->lock );
        *result = S_OK;
        return STATUS_SUCCESS;
    }
    if (!t->au_vcl)
    {
        /* parameter sets (or SEI) alone: kept for the next slice */
        pthread_mutex_unlock( &t->lock );
        *result = S_OK;
        return STATUS_SUCCESS;
    }
    if (!h264_open( t ))
    {
        if (t->no_params++ < 4)
            h264_log( "h264", "a slice before the decoder could open (%s): dropped (transform %p)",
                      t->dec_failed ? "the backend refused the parameter sets" : "no SPS and PPS yet", t );
        pthread_mutex_unlock( &t->lock );
        *result = S_OK;
        return STATUS_SUCCESS;
    }

    pts = (sample->flags & WG_SAMPLE_FLAG_HAS_PTS) ? sample->pts : INT64_MIN;
    duration = (sample->flags & WG_SAMPLE_FLAG_HAS_DURATION) ? (INT64)sample->duration : INT64_MIN;
    t0 = wmv_now_ms();
    ret = t->backend->decode( t->dec, t->au, (uint32_t)t->au_len, pts, duration,
                              !!(sample->flags & WG_SAMPLE_FLAG_SYNC_POINT), h264_emit, t );
    t0 = wmv_now_ms() - t0;
    t->aus++;
    t->decode_ms += t0;
    if (t0 > t->decode_ms_max) t->decode_ms_max = t0;
    if (ret < 0 && t->decode_errors++ < 8)
        h264_log( "h264", "%s failed on a %zu-byte access unit (%d), pts %lld: the stream goes on (transform %p)",
                  t->backend->name, t->au_len, ret, (long long)pts, t );
    if (t->aus == 1)
        h264_log( "h264", "first access unit: %u bytes, pts %lld, key %d (transform %p)", (unsigned)sample->size,
                  (long long)pts, !!(sample->flags & WG_SAMPLE_FLAG_SYNC_POINT), t );
    pthread_mutex_unlock( &t->lock );
    *result = S_OK;
    return STATUS_SUCCESS;
}

/* Writes a decoded NV12 picture as the output type: NV12 row by row, the rest through wmv_convert. A picture of another size
 * than the type is cropped, or padded with black. */
static BOOL h264_convert( struct h264_transform *t, const struct mav_vplanes *pl, BYTE *dst, const struct wmv_layout *l )
{
    UINT32 w = t->out_width, h = t->out_height, cw2 = (pl->width + 1) / 2, ch2 = (pl->height + 1) / 2, x, y;
    struct wmv_picture pic;
    BYTE *u, *v;

    if (t->out_fmt == WMV_FMT_NV12 && !t->out_flip)
    {
        UINT32 cw = pl->width < w ? pl->width : w, ch = pl->height < h ? pl->height : h;
        if (cw < w || ch < h)
        {
            memset( dst, 16, l->offset[1] );
            memset( dst + l->offset[1], 128, l->size - l->offset[1] );
        }
        for (y = 0; y < ch; y++) memcpy( dst + (size_t)y * l->stride[0], pl->y + (size_t)y * pl->y_stride, cw );
        for (y = 0; y < (ch + 1) / 2; y++)
            memcpy( dst + l->offset[1] + (size_t)y * l->stride[1], pl->uv + (size_t)y * pl->uv_stride, (cw + 1) & ~1u );
        return TRUE;
    }

    if (!buffer_reserve( &t->scratch, &t->scratch_cap, (size_t)cw2 * ch2 * 2 )) return FALSE;
    u = t->scratch;
    v = t->scratch + (size_t)cw2 * ch2;
    for (y = 0; y < ch2; y++)
    {
        const BYTE *row = pl->uv + (size_t)y * pl->uv_stride;
        for (x = 0; x < cw2; x++)
        {
            u[(size_t)y * cw2 + x] = row[2 * x];
            v[(size_t)y * cw2 + x] = row[2 * x + 1];
        }
    }
    memset( &pic, 0, sizeof(pic) );
    pic.p[0] = pl->y;
    pic.p[1] = u;
    pic.p[2] = v;
    pic.stride[0] = pl->y_stride;
    pic.stride[1] = pic.stride[2] = cw2;
    pic.width = pl->width;
    pic.height = pl->height;
    pic.full_range = pl->full_range;
    pic.bt709 = pl->height >= 720;
    wmv_convert( &pic, dst, t->out_fmt, l, w, h, t->out_flip );
    return TRUE;
}

static void h264_drop_first( struct h264_transform *t )
{
    t->backend->release( t->held[0].pic );
    memmove( t->held, t->held + 1, (t->held_n - 1) * sizeof(t->held[0]) );
    t->held_n--;
}

static NTSTATUS h264_read_data( wg_transform_t handle, struct wg_sample *sample, void *data, HRESULT *result )
{
    struct h264_transform *t = h264_get( handle );
    struct mav_vplanes planes;
    struct wmv_layout layout;
    struct h264_held *held;
    UINT32 pitch = 0;
    double t0;

    if (!t || !sample) return STATUS_INVALID_HANDLE;
    if (sample->max_size && !data) return STATUS_INVALID_PARAMETER;

    pthread_mutex_lock( &t->lock );
    sample->size = 0;
    for (;;)
    {
        if (!h264_ready( t ))
        {
            pthread_mutex_unlock( &t->lock );
            *result = MF_E_TRANSFORM_NEED_MORE_INPUT;
            return STATUS_SUCCESS;
        }
        memset( &planes, 0, sizeof(planes) );
        if (!t->backend->map( t->held[0].pic, &planes ))
        {
            if (planes.width && planes.height) break;
            t->backend->unmap( t->held[0].pic );
        }
        if (t->map_errors++ < 4) h264_log( "h264", "a decoded picture could not be read: dropped (transform %p)", t );
        h264_drop_first( t );
    }
    held = &t->held[0];

    if (t->allow_format_change && (planes.width != t->out_width || planes.height != t->out_height))
    {
        t->backend->unmap( held->pic );
        h264_log( "h264", "the stream's pictures are %ux%u, the output type %ux%u: stream change (transform %p)",
                  (unsigned)planes.width, (unsigned)planes.height, (unsigned)t->out_width, (unsigned)t->out_height, t );
        h264_stream_size( t, planes.width, planes.height );
        pthread_mutex_unlock( &t->lock );
        *result = MF_E_TRANSFORM_STREAM_CHANGE;
        return STATUS_SUCCESS;
    }

    if (sample->stride && sample->stride >= wmv_min_pitch( t->out_fmt, t->out_width )) pitch = sample->stride;
    wmv_layout_for( t->out_fmt, t->out_width, t->out_height, pitch, &layout );
    if (sample->max_size < layout.size)
    {
        /* keep the picture: the caller comes back with a larger buffer */
        t->backend->unmap( held->pic );
        sample->size = layout.size;
        pthread_mutex_unlock( &t->lock );
        h264_log( "h264", "output buffer too small: %u bytes for %zu (%s %ux%u, pitch %u)", (unsigned)sample->max_size,
                  layout.size, wmv_fmt_name( t->out_fmt ), (unsigned)t->out_width, (unsigned)t->out_height, (unsigned)pitch );
        *result = MF_E_BUFFERTOOSMALL;
        return STATUS_SUCCESS;
    }

    if (!t->first_logged)
    {
        t->first_logged = TRUE;
        h264_log( "h264", "first picture: %ux%u %s range, pts %lld -> %s %ux%u (transform %p)", (unsigned)planes.width,
                  (unsigned)planes.height, planes.full_range ? "full" : "video", (long long)held->pts,
                  wmv_fmt_name( t->out_fmt ), (unsigned)t->out_width, (unsigned)t->out_height, t );
    }
    t0 = wmv_now_ms();
    if (!h264_convert( t, &planes, data, &layout ))
    {
        t->backend->unmap( held->pic );
        pthread_mutex_unlock( &t->lock );
        return STATUS_NO_MEMORY;
    }
    t0 = wmv_now_ms() - t0;
    t->convert_ms += t0;
    if (t0 > t->convert_ms_max) t->convert_ms_max = t0;
    t->backend->unmap( held->pic );

    sample->size = layout.size;
    sample->flags &= ~(WG_SAMPLE_FLAG_INCOMPLETE | WG_SAMPLE_FLAG_HAS_PTS | WG_SAMPLE_FLAG_HAS_DURATION |
                       WG_SAMPLE_FLAG_DISCONTINUITY | WG_SAMPLE_FLAG_PRESERVE_TIMESTAMPS);
    /* a decoded picture stands on its own */
    sample->flags |= WG_SAMPLE_FLAG_SYNC_POINT;
    if (held->pts != INT64_MIN)
    {
        sample->flags |= WG_SAMPLE_FLAG_HAS_PTS;
        sample->pts = held->pts;
        t->last_out_pts = held->pts;
        t->have_last_out = TRUE;
    }
    if (held->duration != INT64_MIN && held->duration > 0)
    {
        sample->flags |= WG_SAMPLE_FLAG_HAS_DURATION;
        sample->duration = held->duration;
    }
    else if (t->fps_n && t->fps_d)
    {
        sample->flags |= WG_SAMPLE_FLAG_HAS_DURATION;
        sample->duration = (UINT64)10000000 * t->fps_d / t->fps_n;
    }
    /* a picture without a time is timed by the PE side (video_decoder.c counts on from the first sample's time) */
    if (t->preserve_timestamps && held->pts != INT64_MIN) sample->flags |= WG_SAMPLE_FLAG_PRESERVE_TIMESTAMPS;
    if (t->discontinuity)
    {
        sample->flags |= WG_SAMPLE_FLAG_DISCONTINUITY;
        t->discontinuity = FALSE;
    }
    t->pictures++;
    h264_drop_first( t );
    pthread_mutex_unlock( &t->lock );
    *result = S_OK;
    return STATUS_SUCCESS;
}

static NTSTATUS h264_get_output_type( wg_transform_t handle, struct wg_media_type *type )
{
    struct h264_transform *t = h264_get( handle );
    UINT32 size = sizeof(MFVIDEOFORMAT);

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    type->major = madeira_MFMediaType_Video;
    /* two-phase, as main.c's wg_transform_get_output_type() expects */
    if (!type->u.format || type->format_size < size)
    {
        type->format_size = size;
        pthread_mutex_unlock( &t->lock );
        return STATUS_BUFFER_TOO_SMALL;
    }
    memcpy( type->u.format, &t->out_format, size );
    type->format_size = size;
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}

static NTSTATUS h264_set_output_type( wg_transform_t handle, const struct wg_media_type *type )
{
    struct h264_transform *t = h264_get( handle );
    BOOL ok;

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    /* pictures already decoded stay: they are written in the new format when read */
    ok = h264_set_output( t, type );
    if (ok)
        h264_log( "h264", "output type set to %s %ux%u%s (transform %p)", wmv_fmt_name( t->out_fmt ), (unsigned)t->out_width,
                  (unsigned)t->out_height, t->out_flip ? " bottom-up" : "", t );
    pthread_mutex_unlock( &t->lock );
    return ok ? STATUS_SUCCESS : STATUS_NOT_SUPPORTED;
}

static NTSTATUS h264_get_status( wg_transform_t handle, UINT32 *accepts_input )
{
    struct h264_transform *t = h264_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    *accepts_input = !h264_ready( t );
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}

/* Drain: every picture still held leaves on the following reads (decoding is synchronous: the backend holds none). */
static NTSTATUS h264_drain( wg_transform_t handle )
{
    struct h264_transform *t = h264_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    t->draining = TRUE;
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}

static NTSTATUS h264_flush( wg_transform_t handle )
{
    struct h264_transform *t = h264_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    h264_release_held( t );
    if (t->dec) t->backend->flush( t->dec );
    t->draining = FALSE;
    t->have_last_out = FALSE;
    t->discontinuity = TRUE;
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}

/***********************************************************************
 *           the AAC transform
 */
struct aac_transform
{
    UINT32 magic;               /* first member, as the other transforms' */
    pthread_mutex_t lock;

    const struct mav_audio_backend *backend;
    void *dec;                  /* opened at the first packet */
    BOOL dec_failed;
    BYTE asc[64];               /* AudioSpecificConfig */
    UINT32 asc_size;
    BOOL adts;                  /* packets carry ADTS headers */
    UINT32 in_tag, in_rate, in_channels;
    UINT32 dec_rate, dec_channels;

    BOOL out_float;
    UINT32 out_rate, out_channels, out_frame_size;
    BYTE *out_format;           /* the WAVEFORMATEX as set, handed back by get_output_type */
    UINT32 out_format_size;

    float *fbuf;                /* one decode's output: MAV_AUDIO_BACKEND_MAX_FRAMES frames of dec_channels */
    BYTE *pcm;                  /* converted, waiting to be read */
    size_t pcm_len, pcm_pos, pcm_cap;
    INT64 pts_fifo[AAC_MAX_PTS];   /* times of the packets whose output has not come out */
    unsigned int pts_n;
    INT64 out_pts;
    BOOL have_out_pts, discontinuity;

    UINT64 packets, frames, no_room;
    UINT32 errors, mismatch_logged;
};

static struct aac_transform *aac_get( wg_transform_t handle )
{
    struct aac_transform *t = (struct aac_transform *)(UINT_PTR)handle;
    return t && t->magic == MADEIRA_AAC_MAGIC ? t : NULL;
}

static BOOL aac_is_handle( wg_transform_t handle )
{
    return aac_get( handle ) != NULL;
}

static BOOL aac_tag( UINT tag )
{
    return tag == MADEIRA_WAVE_FORMAT_RAW_AAC1 || tag == MADEIRA_WAVE_FORMAT_MPEG_HEAAC || tag == MADEIRA_WAVE_FORMAT_MPEG_ADTS_AAC;
}

static BOOL aac_wanted( const struct wg_transform_create_params *params )
{
    const WAVEFORMATEX *in = audio_format( &params->input_type );
    return in && aac_tag( format_tag( in, params->input_type.format_size ) );
}

static const unsigned int aac_rates[13] = { 96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350 };

/* An AAC-LC AudioSpecificConfig for a rate and channel count; 0 when the rate has no index. */
static UINT32 aac_make_asc( UINT32 object, UINT32 rate, UINT32 channels, BYTE *asc )
{
    unsigned int i;

    for (i = 0; i < 13; i++) if (aac_rates[i] == rate) break;
    if (i == 13 || !channels || channels > 7 || !object || object > 31) return 0;
    asc[0] = (BYTE)((object << 3) | (i >> 1));
    asc[1] = (BYTE)(((i & 1) << 7) | (channels << 3));
    return 2;
}

/* The length of the ADTS header at p (7 or 9 bytes) and of its frame; FALSE if p is not one. */
static BOOL aac_adts_header( const BYTE *p, size_t size, size_t *header, size_t *frame )
{
    if (size < 7 || p[0] != 0xff || (p[1] & 0xf6) != 0xf0) return FALSE;
    *header = (p[1] & 1) ? 7 : 9;
    *frame = ((size_t)(p[3] & 3) << 11) | ((size_t)p[4] << 3) | (p[5] >> 5);
    return *frame > *header && *frame <= size;
}

static void aac_free( struct aac_transform *t )
{
    if (t->dec) t->backend->close( t->dec );
    free( t->fbuf );
    free( t->pcm );
    free( t->out_format );
    pthread_mutex_destroy( &t->lock );
    t->magic = 0;
    free( t );
}

static BOOL aac_set_output( struct aac_transform *t, const struct wg_media_type *type )
{
    const WAVEFORMATEX *out = audio_format( type );
    UINT tag;
    BYTE *copy;

    if (!out) return FALSE;
    tag = format_tag( out, type->format_size );
    if (!((tag == WAVE_FORMAT_IEEE_FLOAT && out->wBitsPerSample == 32) || (tag == WAVE_FORMAT_PCM && out->wBitsPerSample == 16)))
        return FALSE;
    if (!out->nChannels || out->nChannels > AAC_MAX_CHANNELS || !out->nSamplesPerSec) return FALSE;
    if (!(copy = malloc( type->format_size ))) return FALSE;
    memcpy( copy, out, type->format_size );
    free( t->out_format );
    t->out_format = copy;
    t->out_format_size = type->format_size;
    t->out_float = tag == WAVE_FORMAT_IEEE_FLOAT;
    t->out_rate = out->nSamplesPerSec;
    t->out_channels = out->nChannels;
    t->out_frame_size = out->nChannels * (out->wBitsPerSample / 8);
    return TRUE;
}

static NTSTATUS aac_transform_create( struct wg_transform_create_params *params )
{
    const WAVEFORMATEX *in = audio_format( &params->input_type );
    const struct mav_audio_backend *backend = aac_audio_backend();
    const BYTE *user = NULL;
    struct aac_transform *t;
    UINT32 user_size = 0, header;
    UINT tag;

    params->transform = 0;
    if (!in) return STATUS_NOT_SUPPORTED;
    tag = format_tag( in, params->input_type.format_size );
    if (!aac_tag( tag )) return STATUS_NOT_SUPPORTED;
    if (!backend || !backend->supports || !backend->supports( MAV_BACKEND_AAC ))
    {
        h264_log( "aac", "refused: no AAC decoder backend in this build" );
        return STATUS_NOT_SUPPORTED;
    }
    if (!(t = calloc( 1, sizeof(*t) ))) return STATUS_NO_MEMORY;
    pthread_mutex_init( &t->lock, NULL );
    t->magic = MADEIRA_AAC_MAGIC;
    t->backend = backend;
    t->in_tag = tag;
    t->in_rate = in->nSamplesPerSec;
    t->in_channels = in->nChannels;
    if (!aac_set_output( t, &params->output_type ))
    {
        h264_log( "aac", "refused: the output type is not float32 or 16-bit PCM" );
        aac_free( t );
        return STATUS_NOT_SUPPORTED;
    }

    /* the user data: after the WAVEFORMATEX, or after the WAVEFORMATEXTENSIBLE */
    header = in->wFormatTag == WAVE_FORMAT_EXTENSIBLE ? sizeof(WAVEFORMATEXTENSIBLE) : sizeof(WAVEFORMATEX);
    if (params->input_type.format_size > header)
    {
        user = (const BYTE *)in + header;
        user_size = params->input_type.format_size - header;
        if (in->cbSize + sizeof(WAVEFORMATEX) < header + user_size)
            user_size = in->cbSize + sizeof(WAVEFORMATEX) > header ? in->cbSize + sizeof(WAVEFORMATEX) - header : 0;
    }
    if (tag == MADEIRA_WAVE_FORMAT_MPEG_HEAAC)
    {
        /* HEAACWAVEINFO's tail: wPayloadType, wAudioProfileLevelIndication, wStructType, wReserved1, dwReserved2 */
        UINT payload = user_size >= 2 ? user[0] | (user[1] << 8) : 0;
        if (payload == 1) t->adts = TRUE;
        else if (payload != 0)
        {
            h264_log( "aac", "refused: HE-AAC payload type %u (only raw and ADTS)", payload );
            aac_free( t );
            return STATUS_NOT_SUPPORTED;
        }
        if (user_size >= 12) { user += 12; user_size -= 12; }
        else user_size = 0;
    }
    else if (tag == MADEIRA_WAVE_FORMAT_MPEG_ADTS_AAC) t->adts = TRUE;
    if (user_size && !t->adts && user_size <= sizeof(t->asc))
    {
        memcpy( t->asc, user, user_size );
        t->asc_size = user_size;
    }
    if (!t->asc_size && !t->adts) t->asc_size = aac_make_asc( 2, t->in_rate, t->in_channels, t->asc );

    h264_log( "aac", "created tag %#x%s %uHz %uch config %u bytes -> %s %uHz %uch (transform %p)", tag, t->adts ? " (ADTS)" : "",
              (unsigned)t->in_rate, (unsigned)t->in_channels, (unsigned)t->asc_size, t->out_float ? "float32" : "s16",
              (unsigned)t->out_rate, (unsigned)t->out_channels, t );
    params->transform = (wg_transform_t)(UINT_PTR)t;
    return STATUS_SUCCESS;
}

static BOOL aac_open( struct aac_transform *t )
{
    UINT32 rate = t->in_rate, channels = t->in_channels;
    char why[256] = "";

    if (t->dec) return TRUE;
    if (t->dec_failed || !t->asc_size) return FALSE;
    if (!(t->dec = t->backend->open( MAV_BACKEND_AAC, t->asc, t->asc_size, &rate, &channels, why, sizeof(why) )))
    {
        t->dec_failed = TRUE;
        h264_log( "aac", "%s refused the config (%02x %02x, %u bytes): %s (transform %p)", t->backend->name, t->asc[0],
                  t->asc_size > 1 ? t->asc[1] : 0, (unsigned)t->asc_size, why, t );
        return FALSE;
    }
    if (!channels || channels > AAC_MAX_CHANNELS ||
        !(t->fbuf = malloc( (size_t)MAV_AUDIO_BACKEND_MAX_FRAMES * channels * sizeof(float) )))
    {
        t->backend->close( t->dec );
        t->dec = NULL;
        t->dec_failed = TRUE;
        return FALSE;
    }
    t->dec_rate = rate;
    t->dec_channels = channels;
    h264_log( "aac", "decoder opened on %s: %uHz %uch%s (transform %p)", t->backend->name, (unsigned)rate, (unsigned)channels,
              rate != t->out_rate ? " -- NOT the output type's rate: it plays at the wrong speed" : "", t );
    return TRUE;
}

/* One raw access unit: decoded and appended to pcm in the output format. */
static NTSTATUS aac_decode_unit( struct aac_transform *t, const BYTE *p, size_t size )
{
    UINT32 c, src;
    size_t bytes;
    BYTE *o;
    int n, f;

    if (!aac_open( t ))
    {
        if (t->errors++ < 4) h264_log( "aac", "a packet before the decoder could open: dropped (transform %p)", t );
        return STATUS_SUCCESS;
    }
    n = t->backend->decode( t->dec, p, (uint32_t)size, t->fbuf, MAV_AUDIO_BACKEND_MAX_FRAMES );
    if (n < 0)
    {
        if (t->errors++ < 8) h264_log( "aac", "%s failed on a %zu-byte packet (%d): skipped (transform %p)", t->backend->name, size, n, t );
        return STATUS_SUCCESS;
    }
    t->packets++;
    if (!n) return STATUS_SUCCESS;
    if (t->dec_channels != t->out_channels && !t->mismatch_logged++)
        h264_log( "aac", "%uch decoded for a %uch output type: channels mapped in order (transform %p)",
                  (unsigned)t->dec_channels, (unsigned)t->out_channels, t );

    if (!t->pcm_len && t->pts_n)
    {
        /* a block of output starts: it takes the time of the oldest pushed sample still waiting for its output (the
         * decoder may answer a packet one packet late); the rest of the block follows on from it */
        t->out_pts = t->pts_fifo[0];
        t->have_out_pts = TRUE;
        memmove( t->pts_fifo, t->pts_fifo + 1, (t->pts_n - 1) * sizeof(t->pts_fifo[0]) );
        t->pts_n--;
    }
    bytes = (size_t)n * t->out_frame_size;
    if (!buffer_reserve( &t->pcm, &t->pcm_cap, t->pcm_len + bytes )) return STATUS_NO_MEMORY;
    o = t->pcm + t->pcm_len;
    for (f = 0; f < n; f++)
    {
        const float *in = t->fbuf + (size_t)f * t->dec_channels;
        for (c = 0; c < t->out_channels; c++)
        {
            float s;
            src = t->dec_channels == 1 ? 0 : c;
            s = src < t->dec_channels ? in[src] : 0.0f;
            if (t->out_float)
            {
                memcpy( o, &s, 4 );
                o += 4;
            }
            else
            {
                int v = (int)lrintf( s * 32767.0f );
                INT16 v16 = (INT16)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
                memcpy( o, &v16, 2 );
                o += 2;
            }
        }
    }
    t->pcm_len += bytes;
    t->frames += n;
    return STATUS_SUCCESS;
}

static NTSTATUS aac_destroy( wg_transform_t handle )
{
    struct aac_transform *t = aac_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    if (t->packets)
        h264_log( "aac", "stats (transform %p): packets=%llu frames=%llu no_room=%llu errors=%u", t,
                  (unsigned long long)t->packets, (unsigned long long)t->frames, (unsigned long long)t->no_room, t->errors );
    pthread_mutex_unlock( &t->lock );
    aac_free( t );
    return STATUS_SUCCESS;
}

static NTSTATUS aac_push_data( wg_transform_t handle, struct wg_sample *sample, const void *data, HRESULT *result )
{
    struct aac_transform *t = aac_get( handle );
    const BYTE *p = data;
    size_t size;
    NTSTATUS status = STATUS_SUCCESS;

    if (!t || !sample) return STATUS_INVALID_HANDLE;
    if (sample->size && !data) return STATUS_INVALID_PARAMETER;

    pthread_mutex_lock( &t->lock );
    if (t->pcm_len > t->pcm_pos)
    {
        /* MFT back-pressure: the decoded block is read first */
        t->no_room++;
        pthread_mutex_unlock( &t->lock );
        *result = MF_E_NOTACCEPTING;
        return STATUS_SUCCESS;
    }
    t->pcm_len = t->pcm_pos = 0;
    if (sample->flags & WG_SAMPLE_FLAG_DISCONTINUITY) t->discontinuity = TRUE;
    if (sample->size && (sample->flags & WG_SAMPLE_FLAG_HAS_PTS))
    {
        if (t->pts_n == AAC_MAX_PTS)
        {
            memmove( t->pts_fifo, t->pts_fifo + 1, (AAC_MAX_PTS - 1) * sizeof(t->pts_fifo[0]) );
            t->pts_n--;
        }
        t->pts_fifo[t->pts_n++] = sample->pts;
    }

    size = sample->size;
    if (t->adts)
    {
        size_t header, frame;
        while (size && !status)
        {
            if (!aac_adts_header( p, size, &header, &frame ))
            {
                if (t->errors++ < 4) h264_log( "aac", "%zu bytes without an ADTS header: dropped (transform %p)", size, t );
                break;
            }
            if (!t->asc_size)
            {
                /* the first header gives the config: object type, rate index, channel configuration */
                UINT32 object = ((p[2] >> 6) & 3) + 1, index = (p[2] >> 2) & 0xf, channels = ((p[2] & 1) << 2) | (p[3] >> 6);
                if (index < 13) t->asc_size = aac_make_asc( object, aac_rates[index], channels, t->asc );
            }
            status = aac_decode_unit( t, p + header, frame - header );
            p += frame;
            size -= frame;
        }
    }
    else if (size)
        status = aac_decode_unit( t, p, size );
    pthread_mutex_unlock( &t->lock );
    *result = status ? E_FAIL : S_OK;
    return status;
}

static NTSTATUS aac_read_data( wg_transform_t handle, struct wg_sample *sample, void *data, HRESULT *result )
{
    struct aac_transform *t = aac_get( handle );
    size_t avail, copy, frames;

    if (!t || !sample) return STATUS_INVALID_HANDLE;
    if (sample->max_size && !data) return STATUS_INVALID_PARAMETER;

    pthread_mutex_lock( &t->lock );
    avail = t->pcm_len - t->pcm_pos;
    copy = avail < sample->max_size ? avail : sample->max_size;
    copy -= copy % t->out_frame_size;   /* never a partial frame */
    if (!copy)
    {
        sample->size = 0;
        pthread_mutex_unlock( &t->lock );
        *result = MF_E_TRANSFORM_NEED_MORE_INPUT;
        return STATUS_SUCCESS;
    }
    memcpy( data, t->pcm + t->pcm_pos, copy );
    sample->size = copy;
    frames = copy / t->out_frame_size;
    sample->flags &= ~(WG_SAMPLE_FLAG_INCOMPLETE | WG_SAMPLE_FLAG_HAS_PTS | WG_SAMPLE_FLAG_HAS_DURATION |
                       WG_SAMPLE_FLAG_DISCONTINUITY | WG_SAMPLE_FLAG_PRESERVE_TIMESTAMPS);
    sample->flags |= WG_SAMPLE_FLAG_SYNC_POINT | WG_SAMPLE_FLAG_HAS_DURATION;
    sample->duration = (UINT64)frames * 10000000 / t->out_rate;
    if (t->have_out_pts)
    {
        sample->flags |= WG_SAMPLE_FLAG_HAS_PTS;
        sample->pts = t->out_pts;
        t->out_pts += (INT64)sample->duration;
    }
    if (t->discontinuity)
    {
        sample->flags |= WG_SAMPLE_FLAG_DISCONTINUITY;
        t->discontinuity = FALSE;
    }
    t->pcm_pos += copy;
    if (t->pcm_pos < t->pcm_len) sample->flags |= WG_SAMPLE_FLAG_INCOMPLETE;
    else t->pcm_len = t->pcm_pos = 0;
    pthread_mutex_unlock( &t->lock );
    *result = S_OK;
    return STATUS_SUCCESS;
}

static NTSTATUS aac_get_output_type( wg_transform_t handle, struct wg_media_type *type )
{
    struct aac_transform *t = aac_get( handle );
    UINT32 size;

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    size = t->out_format_size;
    type->major = madeira_MFMediaType_Audio;
    if (!type->u.format || type->format_size < size)
    {
        type->format_size = size;
        pthread_mutex_unlock( &t->lock );
        return STATUS_BUFFER_TOO_SMALL;
    }
    memcpy( type->u.format, t->out_format, size );
    type->format_size = size;
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}

static NTSTATUS aac_set_output_type( wg_transform_t handle, const struct wg_media_type *type )
{
    struct aac_transform *t = aac_get( handle );
    BOOL ok;

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    ok = aac_set_output( t, type );
    if (ok)
    {
        /* what is waiting is in the old format */
        t->pcm_len = t->pcm_pos = 0;
        h264_log( "aac", "output type set to %s %uHz %uch (transform %p)", t->out_float ? "float32" : "s16",
                  (unsigned)t->out_rate, (unsigned)t->out_channels, t );
    }
    pthread_mutex_unlock( &t->lock );
    return ok ? STATUS_SUCCESS : STATUS_NOT_SUPPORTED;
}

static NTSTATUS aac_get_status( wg_transform_t handle, UINT32 *accepts_input )
{
    struct aac_transform *t = aac_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    *accepts_input = t->pcm_len == t->pcm_pos;
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}

/* Drain: what is decoded is read as usual; a packet the decoder still holds back is lost (21 ms at the end of a stream). */
static NTSTATUS aac_drain( wg_transform_t handle )
{
    return aac_get( handle ) ? STATUS_SUCCESS : STATUS_INVALID_HANDLE;
}

static NTSTATUS aac_flush( wg_transform_t handle )
{
    struct aac_transform *t = aac_get( handle );

    if (!t) return STATUS_INVALID_HANDLE;
    pthread_mutex_lock( &t->lock );
    if (t->dec) t->backend->flush( t->dec );
    t->pcm_len = t->pcm_pos = 0;
    t->pts_n = 0;
    t->have_out_pts = FALSE;
    t->discontinuity = TRUE;
    pthread_mutex_unlock( &t->lock );
    return STATUS_SUCCESS;
}
