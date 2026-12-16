/* SPDX-License-Identifier: GPL-3.0-only
 * BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
 *
 * Host harness of tests/host/check-h264-aac-mft.py: the production winegstreamer unix side with stub backends. */
#include "winegstreamer_unixlib_ios.c"

const struct mav_video_backend mav_apple_video_backend;
const struct mav_audio_backend mav_apple_audio_backend;

static int failures;
#define CHECK(c, ...) do { if (!(c)) { printf( "FAIL " ); printf( __VA_ARGS__ ); printf( "\n" ); failures++; } \
                           else { printf( "ok   " ); printf( __VA_ARGS__ ); printf( "\n" ); } } while (0)

/***********************************************************************
 *           a stub VideoToolbox: every access unit is one NV12 picture of stub_w x stub_h
 */
struct stub_pic { UINT32 w, h; BYTE *y, *uv; };
static UINT32 stub_w = 64, stub_h = 48;
static int stub_opens, stub_closes, stub_flushes, stub_live, stub_decodes, stub_refuse;
static BYTE stub_avcc[256], stub_au[256];
static size_t stub_avcc_size, stub_au_size;

static int stub_supports( int codec ) { return codec == MAV_BACKEND_H264; }

static void *stub_open( int codec, const uint8_t *e, uint32_t n, uint32_t w, uint32_t h, char *why, size_t why_size )
{
    stub_opens++;
    stub_avcc_size = n < sizeof(stub_avcc) ? n : sizeof(stub_avcc);
    memcpy( stub_avcc, e, stub_avcc_size );
    if (stub_refuse || codec != MAV_BACKEND_H264 || !n || e[0] != 1)
    {
        snprintf( why, why_size, "stub refusal" );
        return NULL;
    }
    return calloc( 1, 16 );
}

static int stub_decode( void *dec, const uint8_t *d, uint32_t n, int64_t pts, int64_t dur, int key, mav_vframe_emit emit, void *ctx )
{
    struct stub_pic *p = calloc( 1, sizeof(*p) );
    UINT32 i;

    stub_decodes++;
    stub_au_size = n < sizeof(stub_au) ? n : sizeof(stub_au);
    memcpy( stub_au, d, stub_au_size );
    p->w = stub_w;
    p->h = stub_h;
    p->y = malloc( stub_w * stub_h );
    p->uv = malloc( stub_w * stub_h / 2 );
    for (i = 0; i < stub_w * stub_h; i++) p->y[i] = (BYTE)(i % stub_w < stub_w / 2 ? 200 : 30);
    for (i = 0; i < stub_w * stub_h / 2; i += 2) { p->uv[i] = 90; p->uv[i + 1] = 240; }
    stub_live++;
    emit( ctx, p, pts, dur );
    return 0;
}

static int stub_map( void *f, struct mav_vplanes *pl )
{
    struct stub_pic *p = f;
    pl->y = p->y; pl->uv = p->uv; pl->y_stride = p->w; pl->uv_stride = p->w;
    pl->width = p->w; pl->height = p->h; pl->full_range = 0;
    return 0;
}

static void stub_unmap( void *f ) { (void)f; }
static void stub_release( void *f ) { struct stub_pic *p = f; free( p->y ); free( p->uv ); free( p ); stub_live--; }
static void stub_flush( void *dec ) { (void)dec; stub_flushes++; }
static void stub_close( void *dec ) { stub_closes++; free( dec ); }

static const struct mav_video_backend stub_vt =
{
    "stubvt", stub_supports, stub_open, stub_decode, stub_map, stub_unmap, stub_release, stub_flush, stub_close,
};

/***********************************************************************
 *           a stub AudioToolbox: the first packet is held back, then 1024 frames of (0.5, -0.25) per packet
 */
static int astub_opens, astub_packets;
static BYTE astub_asc[16];
static uint32_t astub_asc_size;

static int astub_supports( int codec ) { return codec == MAV_BACKEND_AAC; }

static void *astub_open( int codec, const uint8_t *e, uint32_t n, uint32_t *rate, uint32_t *ch, char *why, size_t ws )
{
    static const unsigned rates[13] = { 96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350 };
    unsigned idx;

    astub_opens++;
    astub_packets = 0;
    astub_asc_size = n < sizeof(astub_asc) ? n : sizeof(astub_asc);
    memcpy( astub_asc, e, astub_asc_size );
    if (n < 2) { snprintf( why, ws, "short config" ); return NULL; }
    idx = ((e[0] & 7) << 1) | (e[1] >> 7);
    *rate = idx < 13 ? rates[idx] : 0;
    *ch = (e[1] >> 3) & 15;
    return calloc( 1, 16 );
}

static int astub_decode( void *dec, const uint8_t *p, uint32_t n, float *out, uint32_t max )
{
    uint32_t f;
    (void)dec; (void)p; (void)n;
    if (++astub_packets == 1) return 0;
    for (f = 0; f < 1024 && f < max; f++) { out[2 * f] = 0.5f; out[2 * f + 1] = -0.25f; }
    return 1024;
}

static void astub_flush( void *dec ) { (void)dec; }
static void astub_close( void *dec ) { free( dec ); }

static const struct mav_audio_backend stub_at =
{
    "stubat", astub_supports, astub_open, astub_decode, astub_flush, astub_close,
};

/***********************************************************************
 *           the entries
 */
static GUID st( UINT32 d1 ) { GUID g = {0, 0, 0x0010, {0x80, 0x00, 0x00, 0xaa, 0x00, 0x38, 0x9b, 0x71}}; g.Data1 = d1; return g; }
#define FCC( a, b, c, d ) ((UINT32)(a) | ((UINT32)(b) << 8) | ((UINT32)(c) << 16) | ((UINT32)(d) << 24))

static NTSTATUS vcreate( UINT32 out, int ow, int oh, const BYTE *codec_data, UINT32 cd_size, BOOL change, wg_transform_t *t )
{
    struct wg_transform_create_params p;
    MFVIDEOFORMAT *in = calloc( 1, sizeof(MFVIDEOFORMAT) + cd_size ), *o = calloc( 1, sizeof(MFVIDEOFORMAT) );
    NTSTATUS s;

    in->dwSize = sizeof(MFVIDEOFORMAT) + cd_size; in->guidFormat = st( FCC('H','2','6','4') );
    in->videoInfo.FramesPerSecond.Numerator = 30; in->videoInfo.FramesPerSecond.Denominator = 1;
    if (cd_size) memcpy( in + 1, codec_data, cd_size );
    o->dwSize = sizeof(MFVIDEOFORMAT); o->guidFormat = st( out ); o->videoInfo.dwWidth = ow; o->videoInfo.dwHeight = oh;
    memset( &p, 0, sizeof(p) );
    p.input_type.major = madeira_MFMediaType_Video; p.input_type.u.video = in; p.input_type.format_size = in->dwSize;
    p.output_type.major = madeira_MFMediaType_Video; p.output_type.u.video = o; p.output_type.format_size = sizeof(*o);
    p.attrs.allow_format_change = change; p.attrs.preserve_timestamps = TRUE; p.attrs.output_plane_align = 15;
    s = wma_transform_create( &p );
    *t = p.transform;
    free( in ); free( o );
    return s;
}

static NTSTATUS set_video_out( wg_transform_t t, UINT32 out, int w, int h )
{
    struct wg_transform_set_output_type_params p;
    MFVIDEOFORMAT o;
    memset( &o, 0, sizeof(o) ); memset( &p, 0, sizeof(p) );
    o.dwSize = sizeof(o); o.guidFormat = st( out ); o.videoInfo.dwWidth = w; o.videoInfo.dwHeight = h;
    p.transform = t; p.media_type.major = madeira_MFMediaType_Video; p.media_type.u.video = &o; p.media_type.format_size = sizeof(o);
    return wma_transform_set_output_type( &p );
}

static NTSTATUS get_out( wg_transform_t t, BYTE *buf, UINT32 size, UINT32 *got )
{
    struct wg_transform_get_output_type_params p;
    NTSTATUS s;
    memset( &p, 0, sizeof(p) ); p.transform = t;
    if ((s = wma_transform_get_output_type( &p )) != STATUS_BUFFER_TOO_SMALL) return s;
    if (p.media_type.format_size > size) return STATUS_BUFFER_OVERFLOW;
    p.media_type.u.format = buf;
    s = wma_transform_get_output_type( &p );
    *got = p.media_type.format_size;
    return s;
}

static HRESULT push( wg_transform_t t, const BYTE *d, UINT32 n, INT64 pts, UINT32 flags )
{
    struct wg_sample s; struct wg_transform_push_data_params p;
    memset( &s, 0, sizeof(s) ); memset( &p, 0, sizeof(p) );
    s.data = (UINT_PTR)d; s.size = n; s.max_size = n; s.pts = pts; s.duration = 333333;
    s.flags = WG_SAMPLE_FLAG_HAS_PTS | WG_SAMPLE_FLAG_HAS_DURATION | flags;
    p.transform = t; p.sample = &s;
    wma_transform_push_data( &p );
    return p.result;
}

static HRESULT readp( wg_transform_t t, BYTE *d, UINT32 max, struct wg_sample *s )
{
    struct wg_transform_read_data_params p;
    memset( s, 0, sizeof(*s) ); memset( &p, 0, sizeof(p) );
    s->data = (UINT_PTR)d; s->max_size = max;
    p.transform = t; p.sample = s;
    wma_transform_read_data( &p );
    return p.result;
}

static UINT32 accepts( wg_transform_t t )
{
    struct wg_transform_get_status_params p;
    memset( &p, 0, sizeof(p) ); p.transform = t;
    wma_transform_get_status( &p );
    return p.accepts_input;
}

static void test_h264( void )
{
    enum { W = 64, H = 48 };
    static const BYTE sps[] = { 0x67, 0x4d, 0x40, 0x1f, 0xaa, 0xbb };
    static const BYTE pps[] = { 0x68, 0xce, 0x3c, 0x80 };
    static const BYTE annexb[] = { 0, 0, 0, 1, 0x09, 0xf0,                         /* AUD: dropped */
                                   0, 0, 0, 1, 0x67, 0x4d, 0x40, 0x1f, 0xaa, 0xbb,   /* SPS */
                                   0, 0, 1, 0x68, 0xce, 0x3c, 0x80,                  /* PPS, 3-byte start code */
                                   0, 0, 0, 1, 0x65, 0x88, 0x84, 0x00, 0x11 };       /* IDR slice */
    static const BYTE slice_only[] = { 0, 0, 0, 1, 0x41, 0x9a, 0x02 };
    static const BYTE prefixed[] = { 0, 0, 0, 3, 0x41, 0x9a, 0x03 };
    static const BYTE garbage[] = { 0x12, 0x34, 0x56, 0x78, 0x9a };
    static const BYTE want_avcc[] = { 1, 0x4d, 0x40, 0x1f, 0xff, 0xe1, 0, 6, 0x67, 0x4d, 0x40, 0x1f, 0xaa, 0xbb,
                                      1, 0, 4, 0x68, 0xce, 0x3c, 0x80 };
    static const BYTE want_au[] = { 0, 0, 0, 5, 0x65, 0x88, 0x84, 0x00, 0x11 };
    static BYTE out[W * H * 4];
    BYTE type[256];
    MFVIDEOFORMAT *f = (MFVIDEOFORMAT *)type;
    struct wg_sample s;
    wg_transform_t t = 0;
    UINT32 got = 0;
    NTSTATUS st_;
    int x, good;

    h264_host_video_backend = NULL;
    st_ = vcreate( FCC('I','4','2','0'), 1920, 1080, NULL, 0, TRUE, &t );
    CHECK( st_ == STATUS_NOT_SUPPORTED && !t, "no backend: the create is refused" );
    {
        /* another host test's placeholder (check-wmv-asf.py on macOS defines an empty mav_apple_video_backend) */
        static const struct mav_video_backend empty;
        h264_host_video_backend = &empty;
        st_ = vcreate( FCC('I','4','2','0'), 1920, 1080, NULL, 0, TRUE, &t );
        CHECK( st_ == STATUS_NOT_SUPPORTED && !t, "a backend without functions: refused, nothing called" );
    }
    h264_host_video_backend = &stub_vt;

    st_ = vcreate( FCC('I','4','2','0'), 1920, 1080, NULL, 0, TRUE, &t );
    CHECK( st_ == STATUS_SUCCESS && h264_is_handle( t ), "the support check's create (no codec data, I420 1920x1080) succeeds" );
    wma_transform_destroy( &t );
    CHECK( !stub_opens, "... and opens no decoder" );

    st_ = vcreate( FCC('N','V','1','2'), 1920, 1080, NULL, 0, TRUE, &t );
    CHECK( st_ == STATUS_SUCCESS, "H.264 -> NV12 1920x1080 is created" );
    CHECK( push( t, slice_only, sizeof(slice_only), 0, 0 ) == S_OK && !stub_opens && !stub_decodes,
           "a slice before SPS and PPS is dropped, nothing opened" );
    CHECK( push( t, garbage, sizeof(garbage), 0, 0 ) == S_OK && !stub_decodes, "a sample that is neither Annex B nor length-prefixed is dropped" );
    CHECK( readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "nothing to read yet" );
    CHECK( push( t, annexb, sizeof(annexb), 1000, WG_SAMPLE_FLAG_SYNC_POINT ) == S_OK && stub_opens == 1 && stub_decodes == 1,
           "SPS + PPS + IDR: the decoder opens and decodes once" );
    CHECK( stub_avcc_size == sizeof(want_avcc) && !memcmp( stub_avcc, want_avcc, sizeof(want_avcc) ),
           "the backend's avcC holds the stream's SPS and PPS (%zu bytes)", stub_avcc_size );
    CHECK( stub_au_size == sizeof(want_au) && !memcmp( stub_au, want_au, sizeof(want_au) ),
           "the access unit is the slice alone, 4-byte length-prefixed (%zu bytes)", stub_au_size );
    CHECK( !accepts( t ), "get_status says no while a picture can leave" );
    CHECK( push( t, slice_only, sizeof(slice_only), 2000, 0 ) == MF_E_NOTACCEPTING, "a push while a picture waits is MF_E_NOTACCEPTING" );
    CHECK( readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_STREAM_CHANGE && !s.size,
           "the first 64x48 picture for a 1920x1080 type is MF_E_TRANSFORM_STREAM_CHANGE" );
    st_ = get_out( t, type, sizeof(type), &got );
    CHECK( st_ == STATUS_SUCCESS && got == sizeof(MFVIDEOFORMAT) && f->dwSize == sizeof(MFVIDEOFORMAT)
           && f->videoInfo.dwWidth == W && f->videoInfo.dwHeight == H && f->guidFormat.Data1 == FCC('N','V','1','2'),
           "get_output_type: NV12 64x48 (%ux%u, %u bytes)", (unsigned)f->videoInfo.dwWidth, (unsigned)f->videoInfo.dwHeight, (unsigned)got );
    CHECK( f->videoInfo.MinimumDisplayAperture.Area.cx == W && f->videoInfo.MinimumDisplayAperture.Area.cy == H
           && f->videoInfo.FramesPerSecond.Numerator == 30, "... with the picture's aperture and the input's frame rate" );
    CHECK( set_video_out( t, FCC('N','V','1','2'), W, H ) == STATUS_SUCCESS, "set_output_type NV12 64x48" );
    CHECK( readp( t, out, 100, &s ) == MF_E_BUFFERTOOSMALL && s.size == W * H * 3 / 2, "a buffer too small keeps the picture" );
    memset( out, 0xee, sizeof(out) );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.size == W * H * 3 / 2, "the picture is read (%u bytes)", (unsigned)s.size );
    good = out[0] == 200 && out[W - 1] == 30 && out[W * H] == 90 && out[W * H + 1] == 240 && out[W * H * 3 / 2 - 1] == 240;
    CHECK( good, "NV12 is the decoded picture (Y %u %u, UV %u %u)", out[0], out[W - 1], out[W * H], out[W * H + 1] );
    CHECK( s.pts == 1000 && s.duration == 333333 && (s.flags & WG_SAMPLE_FLAG_HAS_PTS) && (s.flags & WG_SAMPLE_FLAG_SYNC_POINT)
           && (s.flags & WG_SAMPLE_FLAG_PRESERVE_TIMESTAMPS), "its time and duration are the sample's, kept" );
    CHECK( accepts( t ) && readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "then it wants input again" );

    CHECK( push( t, prefixed, sizeof(prefixed), 2000, 0 ) == S_OK && stub_decodes == 2, "a length-prefixed slice is decoded too" );
    CHECK( set_video_out( t, FCC('I','4','2','0'), W, H ) == STATUS_SUCCESS, "set_output_type I420" );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.size == W * H * 3 / 2 && out[0] == 200 && out[W * H] == 90
           && out[W * H + W * H / 4] == 240 && s.pts == 2000, "I420: the chroma split into U and V planes" );
    {
        /* a length-prefixed slice of 300 bytes starts 00 00 01 2c, like a 3-byte start code */
        static BYTE big[4 + 300];
        memset( big, 0, sizeof(big) );
        big[2] = 0x01; big[3] = 0x2c; big[4] = 0x41; memset( big + 5, 0x5a, 299 );
        CHECK( push( t, big, sizeof(big), 2000, 0 ) == S_OK && stub_decodes == 3 && stub_au[0] == 0 && stub_au[1] == 0
               && stub_au[2] == 1 && stub_au[3] == 0x2c && stub_au[4] == 0x41 && stub_au[5] == 0x5a,
               "a 300-byte length-prefixed slice (00 00 01 2c ...) is taken as one NAL unit, not as Annex B" );
        CHECK( readp( t, out, sizeof(out), &s ) == S_OK, "and its picture is read" );
    }

    /* order: 3000 then 2500 (a B frame after its reference): the late one is dropped, one picture is held back from then on */
    push( t, slice_only, sizeof(slice_only), 3000, 0 );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.pts == 3000, "3000 leaves at once (nothing reorders yet)" );
    CHECK( push( t, slice_only, sizeof(slice_only), 2500, 0 ) == S_OK && readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT,
           "2500 after 3000 is dropped" );
    push( t, slice_only, sizeof(slice_only), 4000, 0 );
    CHECK( readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "then one picture is held back" );
    push( t, slice_only, sizeof(slice_only), 3500, 0 );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.pts == 3500, "and they leave by time: 3500 first" );
    CHECK( readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "4000 stays held" );
    wma_transform_drain( &t );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.pts == 4000, "a drain lets it out" );
    CHECK( readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "then the drain is over" );
    push( t, slice_only, sizeof(slice_only), 5000, 0 );
    push( t, slice_only, sizeof(slice_only), 6000, 0 );
    wma_transform_flush( &t );
    CHECK( stub_flushes == 1 && stub_live == 0 && readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT,
           "a flush releases what is held and flushes the decoder" );
    push( t, slice_only, sizeof(slice_only), 7000, 0 );
    push( t, slice_only, sizeof(slice_only), 8000, 0 );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && (s.flags & WG_SAMPLE_FLAG_DISCONTINUITY), "the first picture after a flush is a discontinuity" );
    CHECK( stub_live == 1, "one picture still held" );
    wma_transform_destroy( &t );
    CHECK( stub_live == 0 && stub_closes == 1, "destroy releases every picture and closes the decoder" );

    /* codec data in the type (an avcC), and a changed SPS opens the decoder again */
    st_ = vcreate( FCC('N','V','1','2'), W, H, want_avcc, sizeof(want_avcc), TRUE, &t );
    CHECK( st_ == STATUS_SUCCESS && push( t, prefixed, sizeof(prefixed), 0, 0 ) == S_OK && stub_opens == 2,
           "an avcC in the type's user data opens the decoder at the first slice" );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.size == W * H * 3 / 2, "a type of the picture's size: no stream change" );
    {
        static const BYTE sps2[] = { 0, 0, 0, 1, 0x67, 0x64, 0x00, 0x2a, 0xcc, 0, 0, 0, 1, 0x65, 0x88, 0x80 };
        push( t, sps2, sizeof(sps2), 100, 0 );
        CHECK( stub_opens == 3 && stub_closes == 2 && stub_avcc[1] == 0x64 && stub_avcc[3] == 0x2a, "a new SPS opens the decoder again (High 4.2)" );
        readp( t, out, sizeof(out), &s );
    }
    wma_transform_destroy( &t );
    st_ = vcreate( FCC('N','V','1','2'), 0, 0, NULL, 0, FALSE, &t );
    CHECK( st_ == STATUS_NOT_SUPPORTED && !t, "no size and no format change allowed: refused" );
    stub_refuse = 1;
    st_ = vcreate( FCC('N','V','1','2'), W, H, NULL, 0, TRUE, &t );
    CHECK( push( t, annexb, sizeof(annexb), 0, 0 ) == S_OK && readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT,
           "a backend that refuses the stream: slices are dropped, nothing comes out" );
    wma_transform_destroy( &t );
    stub_refuse = 0;
    x = stub_live;
    CHECK( !x, "no picture leaked" );
}

static NTSTATUS acreate( UINT16 tag, UINT32 rate, UINT32 ch, const BYTE *user, UINT32 user_size, UINT16 out_tag, UINT16 out_bits,
                         wg_transform_t *t )
{
    struct wg_transform_create_params p;
    WAVEFORMATEX *in = calloc( 1, sizeof(WAVEFORMATEX) + user_size ), out;
    NTSTATUS s;

    in->wFormatTag = tag; in->nChannels = ch; in->nSamplesPerSec = rate; in->cbSize = user_size;
    if (user_size) memcpy( in + 1, user, user_size );
    memset( &out, 0, sizeof(out) );
    out.wFormatTag = out_tag; out.nChannels = 2; out.nSamplesPerSec = 48000; out.wBitsPerSample = out_bits;
    out.nBlockAlign = 2 * out_bits / 8; out.nAvgBytesPerSec = 48000 * out.nBlockAlign;
    memset( &p, 0, sizeof(p) );
    p.input_type.major = madeira_MFMediaType_Audio; p.input_type.u.audio = in; p.input_type.format_size = sizeof(WAVEFORMATEX) + user_size;
    p.output_type.major = madeira_MFMediaType_Audio; p.output_type.u.audio = &out; p.output_type.format_size = sizeof(out);
    s = wma_transform_create( &p );
    *t = p.transform;
    free( in );
    return s;
}

static void test_aac( void )
{
    static const BYTE asc[] = { 0x11, 0x90 };   /* AAC-LC, 48 kHz, stereo */
    static const BYTE heaac0[12] = { 0 };       /* payload type 0, no config */
    static const BYTE heaac3[12] = { 3 };
    static const BYTE heaac_adts[12] = { 1 };
    static const BYTE au[] = { 0x21, 0x10, 0x05 };
    static const BYTE adts[] = { 0xff, 0xf1, 0x4c, 0x80, 0x01, 0x7f, 0xfc, 0x21, 0x10, 0x05, 0x00 };
    static BYTE out[16384];
    struct wg_sample s;
    wg_transform_t t = 0;
    float f0, f1;
    INT16 i0, i1;
    NTSTATUS st_;

    {
        static const struct mav_audio_backend empty;
        aac_host_audio_backend = &empty;
        st_ = acreate( MADEIRA_WAVE_FORMAT_RAW_AAC1, 48000, 2, asc, sizeof(asc), WAVE_FORMAT_IEEE_FLOAT, 32, &t );
        CHECK( st_ == STATUS_NOT_SUPPORTED && !t, "an AAC backend without functions: refused, nothing called" );
    }
    aac_host_audio_backend = &stub_at;
    st_ = acreate( MADEIRA_WAVE_FORMAT_MPEG_HEAAC, 0, 0, heaac0, sizeof(heaac0), WAVE_FORMAT_IEEE_FLOAT, 32, &t );
    CHECK( st_ == STATUS_SUCCESS && aac_is_handle( t ), "the support check's HE-AAC payload 0 without a config is created" );
    wma_transform_destroy( &t );
    CHECK( !astub_opens, "... and opens no decoder" );
    st_ = acreate( MADEIRA_WAVE_FORMAT_MPEG_HEAAC, 48000, 2, heaac3, sizeof(heaac3), WAVE_FORMAT_IEEE_FLOAT, 32, &t );
    CHECK( st_ == STATUS_NOT_SUPPORTED && !t, "HE-AAC payload type 3 (LOAS) is refused" );

    st_ = acreate( MADEIRA_WAVE_FORMAT_RAW_AAC1, 48000, 2, asc, sizeof(asc), WAVE_FORMAT_IEEE_FLOAT, 32, &t );
    CHECK( st_ == STATUS_SUCCESS && aac_is_handle( t ), "RAW_AAC1 48 kHz stereo -> float32 is created" );
    CHECK( push( t, au, sizeof(au), 0, 0 ) == S_OK && astub_opens == 1 && astub_asc_size == 2 && astub_asc[0] == 0x11 && astub_asc[1] == 0x90,
           "the first packet opens the decoder with the type's config" );
    CHECK( readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "the decoder held the first packet back: nothing yet" );
    CHECK( push( t, au, sizeof(au), 213333, 0 ) == S_OK && !accepts( t ), "the second packet gives a block" );
    CHECK( push( t, au, sizeof(au), 426666, 0 ) == MF_E_NOTACCEPTING, "a push while the block waits is MF_E_NOTACCEPTING" );
    CHECK( readp( t, out, 512 * 8 + 3, &s ) == S_OK && s.size == 512 * 8 && (s.flags & WG_SAMPLE_FLAG_INCOMPLETE)
           && s.pts == 0 && s.duration == 106666, "a short buffer reads whole frames, the block's time is the first packet's (%lld)",
           (long long)s.pts );
    memcpy( &f0, out, 4 ); memcpy( &f1, out + 4, 4 );
    CHECK( f0 == 0.5f && f1 == -0.25f, "float32 samples as decoded (%g %g)", f0, f1 );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.size == 512 * 8 && !(s.flags & WG_SAMPLE_FLAG_INCOMPLETE) && s.pts == 106666,
           "the rest follows on in time (%lld)", (long long)s.pts );
    CHECK( accepts( t ) && push( t, au, sizeof(au), 426666, 0 ) == S_OK, "then it takes input again" );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.pts == 213333, "the next block has the next packet's time (%lld)", (long long)s.pts );
    wma_transform_flush( &t );
    CHECK( accepts( t ) && readp( t, out, sizeof(out), &s ) == MF_E_TRANSFORM_NEED_MORE_INPUT, "a flush empties it" );
    wma_transform_destroy( &t );

    st_ = acreate( MADEIRA_WAVE_FORMAT_RAW_AAC1, 48000, 2, NULL, 0, WAVE_FORMAT_PCM, 16, &t );
    CHECK( st_ == STATUS_SUCCESS, "RAW_AAC1 without a config -> s16 is created" );
    push( t, au, sizeof(au), 0, 0 );
    CHECK( astub_opens == 2 && astub_asc_size == 2 && astub_asc[0] == 0x11 && astub_asc[1] == 0x90, "its config is made from 48 kHz stereo" );
    push( t, au, sizeof(au), 213333, 0 );
    CHECK( readp( t, out, sizeof(out), &s ) == S_OK && s.size == 1024 * 4, "16-bit: 1024 frames, %u bytes", (unsigned)s.size );
    memcpy( &i0, out, 2 ); memcpy( &i1, out + 2, 2 );
    CHECK( i0 == 16384 && i1 == -8192, "16-bit samples (%d %d)", i0, i1 );
    wma_transform_destroy( &t );

    st_ = acreate( MADEIRA_WAVE_FORMAT_MPEG_HEAAC, 48000, 2, heaac_adts, sizeof(heaac_adts), WAVE_FORMAT_IEEE_FLOAT, 32, &t );
    CHECK( st_ == STATUS_SUCCESS && push( t, adts, sizeof(adts), 0, 0 ) == S_OK && astub_opens == 3
           && astub_asc[0] == 0x11 && astub_asc[1] == 0x90, "ADTS: the config comes from the first header (%02x %02x)", astub_asc[0], astub_asc[1] );
    wma_transform_destroy( &t );
}

int main( void )
{
    test_h264();
    test_aac();
    return failures ? 1 : 0;
}
