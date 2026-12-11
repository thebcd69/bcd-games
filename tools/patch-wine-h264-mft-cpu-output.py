#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""winegstreamer's H.264 decoder MFT (msmpeg2vdec.dll's CLSID_MSH264DecoderMFT) writes its pictures to memory, and hands the
H.264 sequence header to the unix side.

PUKEY GODDESS SHOT TRICK (Unreal Engine 5.8, 2026-12-10) plays its movies through Unreal's Electra player, which decodes H.264 with
Windows' decoder MFT. BCD's unix side now decodes H.264 on VideoToolbox (build/ntdll-unix/winegstreamer_h264_ios.c); two things in
Wine's PE side stand between it and the game:

  - video_decoder.c's decoders say MF_SA_D3D11_AWARE = TRUE, so a D3D11 caller hands the H.264 decoder its DXGI device manager
    (MFT_MESSAGE_SET_D3D_MANAGER) and the decoder's sample allocator then makes DXGI_FORMAT_NV12 textures for its output. DXMT has
    no NV12 texture (dxmt_format.cpp answers E_FAIL for it), so every ProcessOutput would fail. The patch makes the H.264 decoder
    say FALSE to MF_SA_D3D11_AWARE and MF_SA_D3D_AWARE, as a software decoder does, and answer E_NOTIMPL to
    MFT_MESSAGE_SET_D3D_MANAGER with a manager when it says FALSE (only this decoder does): the caller keeps system memory samples.
  - main.c passes MF_MT_MPEG_SEQUENCE_HEADER to the unix side for MPEG-1/2 only. For H.264 the patch appends it as the
    MFVIDEOFORMAT's user data when the type has no MF_MT_USER_DATA of its own, so a caller that gives the parameter sets only in
    the type (and not in band) can be decoded.

Nothing else changes. Before this, BCD's unix side refused every H.264 transform, so h264_decoder_create failed its support check
and no game could create this decoder: no working session depends on the old attributes. The 64-bit winegstreamer.dll is built by
tools/build-wine-extra-dlls.sh, which applies this around that build and restores the tree afterwards.

Wine's dlls/winegstreamer is LGPL 2.1 or later; the patched files carry a "Modified by BCD" notice, and this script is the source of
the change.

Usage:
  patch-wine-h264-mft-cpu-output.py WINE_SRC        patch the tree (idempotent)
  patch-wine-h264-mft-cpu-output.py --check WINE_SRC exit 0 when the tree is patched
  patch-wine-h264-mft-cpu-output.py --verify DLL    check a built winegstreamer.dll: ARM64EC/AMD64 PE, carries the marker
"""
import os
import struct
import sys

MARKER = "h264-mft-cpu-output-v1 madeira-bcd"
NOTICE = '''/*
 * Modified by BCD, 2026-12-10 (tools/patch-wine-h264-mft-cpu-output.py): %s
 * Everything else in this file is as Wine's; this file stays under the license above.
 */

'''

VIDEO_DECODER = ("dlls/winegstreamer/video_decoder.c", '#include "gst_private.h"\n',
                 "the H.264 decoder MFT is not Direct3D aware (DXMT has no NV12 texture).", (
    ('''    if (FAILED(hr = IMFAttributes_SetUINT32(decoder->attributes, &CODECAPI_AVDecVideoAcceleration_H264, TRUE)))
    {
        IMFTransform_Release(&decoder->IMFTransform_iface);
        return hr;
    }
''', '''    if (FAILED(hr = IMFAttributes_SetUINT32(decoder->attributes, &CODECAPI_AVDecVideoAcceleration_H264, TRUE)))
    {
        IMFTransform_Release(&decoder->IMFTransform_iface);
        return hr;
    }
    /* madeira-bcd: pictures go to memory. A Direct3D manager would make the sample allocator create DXGI_FORMAT_NV12
     * textures, which DXMT does not have, and every ProcessOutput would fail. */
    if (FAILED(hr = IMFAttributes_SetUINT32(decoder->attributes, &MF_SA_D3D11_AWARE, FALSE))
            || FAILED(hr = IMFAttributes_SetUINT32(decoder->attributes, &MF_SA_D3D_AWARE, FALSE)))
    {
        IMFTransform_Release(&decoder->IMFTransform_iface);
        return hr;
    }
'''),
    ('''    case MFT_MESSAGE_SET_D3D_MANAGER:
        if (FAILED(hr = IMFVideoSampleAllocatorEx_SetDirectXManager(decoder->allocator, (IUnknown *)param)))
''', '''    case MFT_MESSAGE_SET_D3D_MANAGER:
    {
        UINT32 aware = TRUE;
        /* madeira-bcd: a decoder that says it is not Direct3D aware (the H.264 one, see h264_decoder_create) keeps
         * system memory samples, as Windows' software decoders answer */
        if (param && SUCCEEDED(IMFAttributes_GetUINT32(decoder->attributes, &MF_SA_D3D11_AWARE, &aware)) && !aware)
        {
            ERR("[h264-mft] madeira-bcd: a Direct3D manager was offered; the decoder writes to memory (E_NOTIMPL)\\n");
            return E_NOTIMPL;
        }
    }
        if (FAILED(hr = IMFVideoSampleAllocatorEx_SetDirectXManager(decoder->allocator, (IUnknown *)param)))
'''),
))

MAIN = ("dlls/winegstreamer/main.c", '#include "ntstatus.h"\n#include "initguid.h"\n',
        "H.264's MF_MT_MPEG_SEQUENCE_HEADER reaches the unix side as user data.", (
    ('''static HRESULT video_format_from_media_type(IMFMediaType *media_type, MFVIDEOFORMAT **format, UINT32 *format_size)
{
''', '''static const char madeira_h264_mft_marker[] __attribute__((used)) = "''' + MARKER + '''";

/* madeira-bcd: H.264's parameter sets, when the type gives them as MF_MT_MPEG_SEQUENCE_HEADER and has no user data of
 * its own, follow the MFVIDEOFORMAT as its user data: the unix side has no other way to them. */
static void madeira_h264_sequence_header(IMFMediaType *media_type, MFVIDEOFORMAT **format, UINT32 *format_size)
{
    MFVIDEOFORMAT *grown;
    UINT32 len = 0;

    if ((*format)->dwSize != sizeof(MFVIDEOFORMAT) || *format_size != sizeof(MFVIDEOFORMAT))
        return;
    if (FAILED(IMFMediaType_GetBlobSize(media_type, &MF_MT_MPEG_SEQUENCE_HEADER, &len)) || !len)
        return;
    if (!(grown = CoTaskMemAlloc(sizeof(MFVIDEOFORMAT) + len)))
        return;
    *grown = **format;
    if (FAILED(IMFMediaType_GetBlob(media_type, &MF_MT_MPEG_SEQUENCE_HEADER, (BYTE *)(grown + 1), len, NULL)))
    {
        CoTaskMemFree(grown);
        return;
    }
    grown->dwSize = sizeof(MFVIDEOFORMAT) + len;
    CoTaskMemFree(*format);
    *format = grown;
    *format_size = grown->dwSize;
}

static HRESULT video_format_from_media_type(IMFMediaType *media_type, MFVIDEOFORMAT **format, UINT32 *format_size)
{
'''),
    ('''            CoTaskMemFree(*format);
            *format = &mpeg->hdr;
            *format_size = mpeg_size;
        }
    }

    return hr;
}
''', '''            CoTaskMemFree(*format);
            *format = &mpeg->hdr;
            *format_size = mpeg_size;
        }
    }
    else if (IsEqualGUID(&subtype, &MFVideoFormat_H264) || IsEqualGUID(&subtype, &MFVideoFormat_H264_ES))
        madeira_h264_sequence_header(media_type, format, format_size);

    return hr;
}
'''),
))


def patch_file(wine, spec, check_only):
    rel, notice_anchor, what, edits = spec
    path = os.path.join(wine, rel)
    if not os.path.isfile(path):
        sys.exit("patch-wine-h264-mft-cpu-output: no " + path)
    text = open(path, newline="").read()
    crlf = "\r\n" in text
    if crlf:
        text = text.replace("\r\n", "\n")
    if "madeira-bcd" in text and "patch-wine-h264-mft-cpu-output.py" in text:
        return "already patched"
    if check_only:
        sys.exit("patch-wine-h264-mft-cpu-output: %s is not patched" % rel)
    if text.count(notice_anchor) != 1:
        sys.exit("patch-wine-h264-mft-cpu-output: notice anchor found %d times in %s" % (text.count(notice_anchor), rel))
    for old, new in edits:
        if text.count(old) != 1:
            sys.exit("patch-wine-h264-mft-cpu-output: anchor found %d times in %s:\n%s" % (text.count(old), rel, old[:400]))
        text = text.replace(old, new)
    text = text.replace(notice_anchor, (NOTICE % what) + notice_anchor, 1)
    if crlf:
        text = text.replace("\n", "\r\n")
    open(path, "w", newline="").write(text)
    return "patched (%d edits)" % len(edits)


def verify(path):
    d = open(path, "rb").read()
    if d[:2] != b"MZ":
        sys.exit("verify: %s is not a PE image" % path)
    pe = struct.unpack_from("<I", d, 0x3c)[0]
    machine = struct.unpack_from("<H", d, pe + 4)[0]
    bad = []
    if MARKER.encode() not in d:
        bad.append("no '%s' string: not built from the patched tree" % MARKER)
    if b"[h264-mft] madeira-bcd" not in d:
        bad.append("no Direct3D manager refusal in it")
    if machine not in (0xaa64, 0x8664):
        bad.append("machine %#x is neither ARM64 nor AMD64 (ARM64EC images carry 0x8664 or 0xaa64)" % machine)
    if bad:
        sys.exit("verify %s:\n  %s" % (path, "\n  ".join(bad)))
    print("verify %s: H.264 MFT patch present" % path)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--verify":
        verify(sys.argv[2])
    elif len(sys.argv) in (2, 3) and (len(sys.argv) == 2 or sys.argv[1] == "--check"):
        wine = sys.argv[-1]
        check_only = len(sys.argv) == 3
        for spec in (VIDEO_DECODER, MAIN):
            print("%s: %s" % (spec[0], patch_file(wine, spec, check_only)))
    else:
        sys.exit(__doc__)
