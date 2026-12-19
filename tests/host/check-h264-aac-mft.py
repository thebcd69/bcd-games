#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""BCD's H.264 and AAC decoder transforms (build/ntdll-unix/winegstreamer_h264_ios.c) for Windows' decoder MFTs
(msmpeg2vdec, msauddecmft; PUKEY GODDESS SHOT TRICK's Electra movies, 2026-12-10).

Compiles the production winegstreamer_unixlib_ios.c under ASan/UBSan against Wine's generated headers and the host FFmpeg of
check-wmv-asf.py, with stub VideoToolbox / AudioToolbox backends of wg_parser_backend_ios.h's shape, and drives the unix entries:
  H.264: the support check's create; Annex B parameter sets become the backend's avcC; slices (not SPS/PPS/AUD) become one
  4-byte length-prefixed access unit; a slice before SPS/PPS and a sample that is neither Annex B nor length-prefixed are dropped;
  the first picture of another size than the output type is MF_E_TRANSFORM_STREAM_CHANGE, get_output_type then has its size and
  apertures, and after set_output_type the picture is read (NV12 copy, I420 split); back-pressure, buffer too small, time stamps,
  a late picture (dropped, one more held back), drain, flush and destroy release every picture.
  AAC: RAW_AAC1 with its config; a decoder that holds the first packet back still gives each block the right time; float32 and
  16-bit output; a short buffer reads the block in parts; HE-AAC payload 0 without a config (the support check) is created; ADTS
  makes its config from the first header; a payload type that is not raw or ADTS is refused.
  And the wiring of the 64-bit entries (source checks).
SKIP when no configured Wine tree or host FFmpeg is found (set MADEIRA_WINE_SRC / MADEIRA_WINE_BUILD as for check-wmv-asf.py).
"""
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
ok = True


def check(what, cond):
    global ok
    print(("ok   " if cond else "FAIL ") + what)
    ok = ok and bool(cond)


ntdll_unix = root / "build/ntdll-unix"
lib_c = (ntdll_unix / "winegstreamer_unixlib_ios.c").read_text()
h_c = (ntdll_unix / "winegstreamer_h264_ios.c").read_text()
check("the H.264/AAC file is included once, after the converter and before the entries",
      lib_c.count('#include "winegstreamer_h264_ios.c"') == 1
      and lib_c.index('#include "winegstreamer_vproc_ios.c"') < lib_c.index('#include "winegstreamer_h264_ios.c"')
      < lib_c.index("static NTSTATUS wma_transform_create( void *args )"))
check("the 64-bit create asks h264_wanted() and aac_wanted() before the WMV and WMA transforms",
      lib_c.index("if (h264_wanted( params )) return h264_transform_create( params );")
      < lib_c.index("if (aac_wanted( params )) return aac_transform_create( params );")
      < lib_c.index("return wmv_transform_create( params );"))
wow64_fn = lib_c[lib_c.index("static NTSTATUS wow64_wma_transform_create("):]
wow64_fn = wow64_fn[:wow64_fn.index("\n}\n")]
check("the wow64 create does not reach them (32-bit callers are as before)",
      "vproc_wanted( &params )" in wow64_fn and "h264_wanted" not in wow64_fn and "aac_wanted" not in wow64_fn)
for name in ("destroy", "get_output_type", "set_output_type", "push_data", "read_data", "get_status", "drain", "flush"):
    check("the shared %s entry tells an H.264 and an AAC handle apart" % name,
          ("h264_%s(" % name) in lib_c and ("aac_%s(" % name) in lib_c)
check("pictures are handed back by the backend's emit with no lock taken there",
      "static void h264_emit(" in h_c and "pthread_mutex_lock" not in h_c[h_c.index("static void h264_emit("):h_c.index("/* The output type as set")])
check("the backends are the platform's on iOS", "return &mav_apple_video_backend;" in h_c and "return &mav_apple_audio_backend;" in h_c
      and "#if defined(__APPLE__) && !defined(MADEIRA_WG_HOST_BACKENDS)" in h_c)
check("a backend without functions (another host test's placeholder, check-wmv-asf.py on macOS) counts as none",
      h_c.count("!backend || !backend->supports || !backend->supports(") == 2)

wine = Path(os.environ.get("MADEIRA_WINE_SRC") or (root / "wine"))
wine_build = Path(os.environ.get("MADEIRA_WINE_BUILD") or (wine / "build-macos"))
if not (wine_build / "include/config.h").exists():
    print("SKIP the harness: %s is missing (point MADEIRA_WINE_BUILD / MADEIRA_WINE_SRC at a configured Wine tree)"
          % (wine_build / "include/config.h"))
    print("PASS: H.264/AAC transforms (source checks)" if ok else "FAILED: H.264/AAC transforms")
    sys.exit(0 if ok else 1)

# The host FFmpeg of check-wmv-asf.py (same flags, same cache key).
FLAGS = [
    "--disable-everything", "--disable-autodetect", "--disable-gpl", "--disable-nonfree", "--disable-version3",
    "--enable-decoder=wmav1,wmav2,wmapro,wmalossless,xma1,xma2",
    "--enable-decoder=mp1,mp2,mp3", "--enable-decoder=pcm_u8,pcm_s16le,pcm_s24le,pcm_s32le,pcm_f32le,pcm_f64le",
    "--enable-decoder=wmv1,wmv2,wmv3,vc1",
    "--enable-demuxer=mp3,wav,mov,asf", "--enable-parser=mpegaudio",
    "--enable-encoder=wmv1,wmv2,wmav2", "--enable-muxer=asf",
    "--disable-programs", "--disable-doc", "--disable-network", "--disable-avdevice", "--disable-swscale",
    "--disable-avfilter", "--disable-postproc", "--enable-avformat", "--enable-avcodec", "--enable-swresample",
    "--disable-asm", "--disable-shared", "--enable-static", "--enable-pic", "--disable-debug",
]
prefix = os.environ.get("MADEIRA_HOST_FFMPEG") or str(
    Path.home() / ".cache/madeira-host-ffmpeg" / ("7.1.5-" + hashlib.sha256(" ".join(FLAGS).encode()).hexdigest()[:12]))
if not (Path(prefix) / "lib/libavcodec.a").exists():
    print("SKIP the harness: no host FFmpeg at %s (run tests/host/check-wmv-asf.py once, it builds it)" % prefix)
    print("PASS: H.264/AAC transforms (source checks)" if ok else "FAILED: H.264/AAC transforms")
    sys.exit(0 if ok else 1)
inc, lib = Path(prefix) / "include", Path(prefix) / "lib"
libs = [str(lib / "libavformat.a"), str(lib / "libavcodec.a"), str(lib / "libswresample.a"), str(lib / "libavutil.a"), "-lm", "-lpthread"]

HARNESS = (Path(__file__).resolve().parent / "check-h264-aac-mft.c").read_text()

with tempfile.TemporaryDirectory() as tmp:
    h = Path(tmp) / "h264_aac_host.c"
    h.write_text(HARNESS)
    exe = Path(tmp) / "h264_aac_host"
    cmd = [os.environ.get("CC", "cc"), "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
           "-fno-strict-aliasing", "-Wall", "-Wno-int-conversion", "-Wno-implicit-function-declaration", "-Wno-unused-function",
           "-Wno-unused-variable", "-Wno-unused-but-set-variable", "-Wno-pointer-sign", "-Wno-format", "-Wno-missing-braces",
           "-include", str(wine_build / "include/config.h"), "-I" + str(ntdll_unix), "-I" + str(wine / "dlls/winegstreamer"),
           "-I" + str(wine_build / "include"), "-I" + str(wine / "include"), "-I" + str(inc),
           "-D__WINESRC__", "-D_NTSYSTEM_", "-D_ACRTIMP=", "-DWINBASEAPI=", "-DWINE_UNIX_LIB", "-DMADEIRA_WG_HOST_BACKENDS",
           str(h), "-o", str(exe)] + libs
    r = subprocess.run(cmd, capture_output=True, text=True)
    check("the harness compiles with the production file", r.returncode == 0)
    warn = [l for l in r.stderr.splitlines() if "winegstreamer_h264_ios.c" in l and "warning" in l]
    check("no compiler warning in winegstreamer_h264_ios.c", not warn)
    for l in warn[:20]:
        print("   " + l)
    if r.returncode:
        print(r.stderr[-6000:])
    else:
        # LeakSanitizer is Linux's: macOS's ASan runtime refuses detect_leaks=1 and runs nothing
        leaks = sys.platform.startswith("linux")
        env = dict(os.environ, ASAN_OPTIONS="detect_leaks=%d:symbolize=0" % leaks)
        r1 = subprocess.run([str(exe)], env=env, capture_output=True, text=True)
        sys.stdout.write(r1.stdout)
        check("the harness's cases pass (ASan/UBSan clean%s)" % (", no leak" if leaks else ""), r1.returncode == 0)
        logs = [l for l in r1.stderr.splitlines() if l.startswith("[h264]") or l.startswith("[aac]")]
        for needle in ("[h264] created", "[h264] decoder opened on stubvt: profile 77, level 31",
                       "[h264] the stream's pictures are 64x48, the output type 1920x1080: stream change",
                       "[h264] first picture: 64x48", "[h264] stats", "[aac] decoder opened on stubat: 48000Hz 2ch",
                       "[aac] refused: HE-AAC payload type 3"):
            check("the log says '%s'" % needle, any(needle in l for l in logs))
        if r1.returncode:
            print("\n".join(r1.stderr.splitlines()[-40:]))

wf = (root / ".github/workflows/build-ipa.yml").read_text()
check("CI runs this check", "python3 tests/host/check-h264-aac-mft.py" in wf)
print("PASS: H.264/AAC transforms" if ok else "FAILED: H.264/AAC transforms")
sys.exit(0 if ok else 1)
