// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

#import "BCDPostFXEngine.h"

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <QuartzCore/CAMetalLayer.h>
#import <objc/runtime.h>
#include <dlfcn.h>
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    float sharpen;
    float vibrance;
    float contrast;
    float brightness;
    float gamma;
    float vignette;
    float bloom;
    float crt;
    float lutStrength;
    float fxaa;
    float flipY;
    float hasLUT;
    float lutSize;
    float invW;
    float invH;
    float dstW;
    float dstH;
    float domainMinR;
    float domainMinG;
    float domainMinB;
    float domainInvR;
    float domainInvG;
    float domainInvB;
} BCDPostFXUniforms;

static pthread_mutex_t g_postfx_mu = PTHREAD_MUTEX_INITIALIZER;
static _Atomic int g_postfx_active = 0;
static _Atomic uint64_t g_lut_gen = 1;

static BCDPostFXParams g_params;
static uint8_t *g_lut_rgba = NULL;
static int g_lut_size = 0;
static float g_lut_dmin[3] = {0.0f, 0.0f, 0.0f};
static float g_lut_dmax[3] = {1.0f, 1.0f, 1.0f};

static id<MTLDevice> g_dev = nil;
static id<MTLLibrary> g_lib = nil;
static int g_compile_dead = 0;
static id<MTLRenderPipelineState> g_pso[4];
static MTLPixelFormat g_pso_fmt[4];
static int g_pso_next = 0;
static id<MTLTexture> g_lut_tex = nil;
static id<MTLTexture> g_dummy_lut = nil;
static uint64_t g_uploaded_lut_gen = 0;

static NSString *const kBCDPostFXShader = @
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"\n"
"struct BCDPFXUniforms {\n"
"    float sharpen;\n"
"    float vibrance;\n"
"    float contrast;\n"
"    float brightness;\n"
"    float gamma;\n"
"    float vignette;\n"
"    float bloom;\n"
"    float crt;\n"
"    float lutStrength;\n"
"    float fxaa;\n"
"    float flipY;\n"
"    float hasLUT;\n"
"    float lutSize;\n"
"    float invW;\n"
"    float invH;\n"
"    float dstW;\n"
"    float dstH;\n"
"    float domainMinR;\n"
"    float domainMinG;\n"
"    float domainMinB;\n"
"    float domainInvR;\n"
"    float domainInvG;\n"
"    float domainInvB;\n"
"};\n"
"\n"
"struct BCDPFXOut {\n"
"    float4 pos [[position]];\n"
"    float2 uv;\n"
"};\n"
"\n"
"vertex BCDPFXOut bcd_postfx_vs(uint vid [[vertex_id]],\n"
"                               constant BCDPFXUniforms &u [[buffer(0)]]) {\n"
"    BCDPFXOut o;\n"
"    float2 p = float2((vid << 1) & 2, vid & 2);\n"
"    if (u.flipY > 0.5) {\n"
"        o.pos = float4(p * 2.0 - 1.0, 0.0, 1.0);\n"
"    } else {\n"
"        o.pos = float4(p * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);\n"
"    }\n"
"    o.uv = p;\n"
"    return o;\n"
"}\n"
"\n"
"static float pfx_luma(float3 c) {\n"
"    return dot(c, float3(0.299, 0.587, 0.114));\n"
"}\n"
"\n"
"fragment float4 bcd_postfx_fs(BCDPFXOut in [[stage_in]],\n"
"                              texture2d<float> src [[texture(0)]],\n"
"                              texture3d<float> lut [[texture(1)]],\n"
"                              constant BCDPFXUniforms &u [[buffer(0)]]) {\n"
"    constexpr sampler s(coord::normalized, filter::linear, address::clamp_to_edge);\n"
"    float2 uv = in.uv;\n"
"\n"
"    if (u.crt > 0.001) {\n"
"        float2 c = uv * 2.0 - 1.0;\n"
"        float k = u.crt * 0.08;\n"
"        c *= 1.0 + k * float2(c.y * c.y, c.x * c.x);\n"
"        uv = c * 0.5 + 0.5;\n"
"        if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {\n"
"            return float4(0.0, 0.0, 0.0, 1.0);\n"
"        }\n"
"    }\n"
"\n"
"    float2 dx = float2(u.invW, 0.0);\n"
"    float2 dy = float2(0.0, u.invH);\n"
"    float4 center = src.sample(s, uv);\n"
"    float3 rgb = center.rgb;\n"
"\n"
"    if (u.fxaa > 0.5) {\n"
"        float3 nw = src.sample(s, uv - dx - dy).rgb;\n"
"        float3 ne = src.sample(s, uv + dx - dy).rgb;\n"
"        float3 sw = src.sample(s, uv - dx + dy).rgb;\n"
"        float3 se = src.sample(s, uv + dx + dy).rgb;\n"
"        float lNW = pfx_luma(nw), lNE = pfx_luma(ne), lSW = pfx_luma(sw), lSE = pfx_luma(se);\n"
"        float lM = pfx_luma(rgb);\n"
"        float lMin = min(lM, min(min(lNW, lNE), min(lSW, lSE)));\n"
"        float lMax = max(lM, max(max(lNW, lNE), max(lSW, lSE)));\n"
"        float2 dir = float2(-((lNW + lNE) - (lSW + lSE)), (lNW + lSW) - (lNE + lSE));\n"
"        float dirReduce = max((lNW + lNE + lSW + lSE) * 0.03125, 1.0 / 128.0);\n"
"        float rcpMin = 1.0 / (min(abs(dir.x), abs(dir.y)) + dirReduce);\n"
"        dir = clamp(dir * rcpMin, float2(-4.0), float2(4.0)) * float2(u.invW, u.invH);\n"
"        float3 a = 0.5 * (src.sample(s, uv + dir * (1.0 / 3.0 - 0.5)).rgb + src.sample(s, uv + dir * (2.0 / 3.0 - 0.5)).rgb);\n"
"        float3 b = a * 0.5 + 0.25 * (src.sample(s, uv + dir * -0.5).rgb + src.sample(s, uv + dir * 0.5).rgb);\n"
"        float lB = pfx_luma(b);\n"
"        rgb = (lB < lMin || lB > lMax) ? a : b;\n"
"    }\n"
"\n"
"    if (u.sharpen > 0.001) {\n"
"        float3 n = src.sample(s, uv - dy).rgb;\n"
"        float3 w = src.sample(s, uv - dx).rgb;\n"
"        float3 e = src.sample(s, uv + dx).rgb;\n"
"        float3 s0 = src.sample(s, uv + dy).rgb;\n"
"        float3 mn = min(min(min(n, s0), min(w, e)), rgb);\n"
"        float3 mx = max(max(max(n, s0), max(w, e)), rgb);\n"
"        float3 amp = clamp(min(mn, 2.0 - mx) / max(mx, 1e-4), 0.0, 1.0);\n"
"        float3 wgt = -amp * (0.125 * u.sharpen);\n"
"        rgb = clamp((rgb + (n + s0 + w + e) * wgt) / max(1.0 + 4.0 * wgt, 1e-4), 0.0, 1.0);\n"
"    }\n"
"\n"
"    if (u.bloom > 0.001) {\n"
"        float2 o1 = float2(u.invW, u.invH) * 2.5;\n"
"        float2 o2 = float2(u.invW, u.invH) * 5.0;\n"
"        float3 glow = float3(0.0);\n"
"        float3 s1 = src.sample(s, uv + float2( o1.x,  o1.y)).rgb;\n"
"        float3 s2 = src.sample(s, uv + float2(-o1.x,  o1.y)).rgb;\n"
"        float3 s3 = src.sample(s, uv + float2( o1.x, -o1.y)).rgb;\n"
"        float3 s4 = src.sample(s, uv + float2(-o1.x, -o1.y)).rgb;\n"
"        float3 s5 = src.sample(s, uv + float2( o2.x,  0.0)).rgb;\n"
"        float3 s6 = src.sample(s, uv + float2(-o2.x,  0.0)).rgb;\n"
"        float3 s7 = src.sample(s, uv + float2( 0.0,   o2.y)).rgb;\n"
"        float3 s8 = src.sample(s, uv + float2( 0.0,  -o2.y)).rgb;\n"
"        glow += max(s1 - 0.62, 0.0) + max(s2 - 0.62, 0.0) + max(s3 - 0.62, 0.0) + max(s4 - 0.62, 0.0);\n"
"        glow += max(s5 - 0.62, 0.0) + max(s6 - 0.62, 0.0) + max(s7 - 0.62, 0.0) + max(s8 - 0.62, 0.0);\n"
"        rgb = clamp(rgb + glow * (u.bloom * 0.11), 0.0, 1.0);\n"
"    }\n"
"\n"
"    if (abs(u.brightness) > 0.001 || abs(u.contrast) > 0.001) {\n"
"        rgb = clamp((rgb + u.brightness - 0.5) * (1.0 + u.contrast) + 0.5, 0.0, 1.0);\n"
"    }\n"
"    if (abs(u.gamma - 1.0) > 0.001) {\n"
"        rgb = pow(max(rgb, float3(0.0001)), float3(1.0 / max(u.gamma, 0.25)));\n"
"    }\n"
"    if (abs(u.vibrance) > 0.001) {\n"
"        float l = pfx_luma(rgb);\n"
"        float mx = max(rgb.r, max(rgb.g, rgb.b));\n"
"        float mn = min(rgb.r, min(rgb.g, rgb.b));\n"
"        float sat = mx - mn;\n"
"        float amt = u.vibrance >= 0.0 ? u.vibrance * (1.0 - sat) : u.vibrance;\n"
"        rgb = clamp(mix(float3(l), rgb, clamp(1.0 + amt, 0.0, 2.5)), 0.0, 1.0);\n"
"    }\n"
"\n"
"    if (u.hasLUT > 0.5 && u.lutStrength > 0.001) {\n"
"        float3 domMin = float3(u.domainMinR, u.domainMinG, u.domainMinB);\n"
"        float3 domInv = float3(u.domainInvR, u.domainInvG, u.domainInvB);\n"
"        float3 normC = clamp((rgb - domMin) * domInv, 0.0, 1.0);\n"
"        float3 coord = (0.5 + normC * (u.lutSize - 1.0)) / u.lutSize;\n"
"        float3 graded = lut.sample(s, coord).rgb;\n"
"        rgb = clamp(mix(rgb, graded, u.lutStrength), 0.0, 1.0);\n"
"    }\n"
"\n"
"    if (u.crt > 0.001) {\n"
"        float scan = 0.5 + 0.5 * sin(uv.y * u.dstH * 3.14159265);\n"
"        float scanDark = 1.0 - u.crt * 0.32 * (1.0 - scan);\n"
"        float triad = fmod(floor(in.pos.x), 3.0);\n"
"        float3 mask = mix(float3(1.0), float3(triad == 0.0 ? 1.12 : 0.90,\n"
"                                             triad == 1.0 ? 1.12 : 0.90,\n"
"                                             triad == 2.0 ? 1.12 : 0.90), u.crt * 0.65);\n"
"        rgb = clamp(rgb * scanDark * mask, 0.0, 1.0);\n"
"    }\n"
"\n"
"    if (u.vignette > 0.001) {\n"
"        float dist = length(in.uv - 0.5) * 1.41421356;\n"
"        float vig = 1.0 - u.vignette * 0.70 * smoothstep(0.42, 1.02, dist);\n"
"        rgb *= max(vig, 0.0);\n"
"    }\n"
"\n"
"    return float4(rgb, center.a);\n"
"}\n";

static float clampf_range(float v, float lo, float hi) {
    if (isnan(v) || isinf(v)) return lo;
    return v < lo ? lo : (v > hi ? hi : v);
}

static void postfx_recompute_active_locked(void) {
    int on = g_params.enabled
        && (g_params.sharpen > 0.001f
            || fabsf(g_params.vibrance) > 0.001f
            || fabsf(g_params.contrast) > 0.001f
            || fabsf(g_params.brightness) > 0.001f
            || fabsf(g_params.gamma - 1.0f) > 0.001f
            || g_params.vignette > 0.001f
            || g_params.bloom > 0.001f
            || g_params.crt > 0.001f
            || g_params.fxaa != 0
            || (g_lut_size >= 2 && g_lut_rgba != NULL && g_params.lut_strength > 0.001f));
    atomic_store_explicit(&g_postfx_active, on ? 1 : 0, memory_order_release);
}

void bcd_postfx_set_params(const BCDPostFXParams *params) {
    pthread_mutex_lock(&g_postfx_mu);
    if (!params) {
        memset(&g_params, 0, sizeof g_params);
        g_params.gamma = 1.0f;
    } else {
        g_params.enabled = params->enabled ? 1 : 0;
        g_params.sharpen = clampf_range(params->sharpen, 0.0f, 1.0f);
        g_params.vibrance = clampf_range(params->vibrance, -1.0f, 1.0f);
        g_params.contrast = clampf_range(params->contrast, -0.5f, 0.5f);
        g_params.brightness = clampf_range(params->brightness, -0.5f, 0.5f);
        g_params.gamma = clampf_range(params->gamma > 0.0f ? params->gamma : 1.0f, 0.5f, 2.5f);
        g_params.vignette = clampf_range(params->vignette, 0.0f, 1.0f);
        g_params.bloom = clampf_range(params->bloom, 0.0f, 1.0f);
        g_params.crt = clampf_range(params->crt, 0.0f, 1.0f);
        g_params.fxaa = params->fxaa ? 1 : 0;
        g_params.lut_strength = clampf_range(params->lut_strength, 0.0f, 1.0f);
    }
    postfx_recompute_active_locked();
    pthread_mutex_unlock(&g_postfx_mu);
}

void bcd_postfx_set_lut(int size, const uint8_t *rgba,
                        float dmin_r, float dmin_g, float dmin_b,
                        float dmax_r, float dmax_g, float dmax_b) {
    pthread_mutex_lock(&g_postfx_mu);
    free(g_lut_rgba);
    g_lut_rgba = NULL;
    g_lut_size = 0;
    if (size >= 2 && size <= 65 && rgba != NULL) {
        size_t bytes = (size_t)size * (size_t)size * (size_t)size * 4u;
        uint8_t *copy = (uint8_t *)malloc(bytes);
        if (copy) {
            memcpy(copy, rgba, bytes);
            g_lut_rgba = copy;
            g_lut_size = size;
            g_lut_dmin[0] = dmin_r; g_lut_dmin[1] = dmin_g; g_lut_dmin[2] = dmin_b;
            g_lut_dmax[0] = dmax_r > dmin_r ? dmax_r : dmin_r + 1.0f;
            g_lut_dmax[1] = dmax_g > dmin_g ? dmax_g : dmin_g + 1.0f;
            g_lut_dmax[2] = dmax_b > dmin_b ? dmax_b : dmin_b + 1.0f;
        }
    }
    atomic_fetch_add_explicit(&g_lut_gen, 1, memory_order_acq_rel);
    postfx_recompute_active_locked();
    pthread_mutex_unlock(&g_postfx_mu);
}

void bcd_postfx_reset(void) {
    pthread_mutex_lock(&g_postfx_mu);
    memset(&g_params, 0, sizeof g_params);
    g_params.gamma = 1.0f;
    free(g_lut_rgba);
    g_lut_rgba = NULL;
    g_lut_size = 0;
    atomic_fetch_add_explicit(&g_lut_gen, 1, memory_order_acq_rel);
    atomic_store_explicit(&g_postfx_active, 0, memory_order_release);
    pthread_mutex_unlock(&g_postfx_mu);
}

__attribute__((used, visibility("default")))
int bcd_postfx_is_active(void) {
    return atomic_load_explicit(&g_postfx_active, memory_order_acquire);
}

static id<MTLRenderPipelineState> postfx_pipeline_locked(id<MTLDevice> dev, MTLPixelFormat fmt) {
    if (!dev || fmt == MTLPixelFormatInvalid) return nil;
    if (g_dev != dev) {
        for (int i = 0; i < 4; i++) {
            g_pso[i] = nil;
            g_pso_fmt[i] = MTLPixelFormatInvalid;
        }
        g_lib = nil;
        g_lut_tex = nil;
        g_dummy_lut = nil;
        g_uploaded_lut_gen = 0;
        g_compile_dead = 0;
        g_dev = dev;
    }
    for (int i = 0; i < 4; i++) {
        if (g_pso[i] && g_pso_fmt[i] == fmt) return g_pso[i];
    }
    if (g_compile_dead) return nil;
    NSError *err = nil;
    if (!g_lib) {
        g_lib = [dev newLibraryWithSource:kBCDPostFXShader options:nil error:&err];
        if (!g_lib) {
            fprintf(stderr, "[postfx] metal library compile failed: %s\n", err ? err.localizedDescription.UTF8String : "?");
            g_compile_dead = 1;
            return nil;
        }
    }
    id<MTLFunction> vs = [g_lib newFunctionWithName:@"bcd_postfx_vs"];
    id<MTLFunction> fs = [g_lib newFunctionWithName:@"bcd_postfx_fs"];
    MTLRenderPipelineDescriptor *desc = [[MTLRenderPipelineDescriptor alloc] init];
    desc.vertexFunction = vs;
    desc.fragmentFunction = fs;
    desc.colorAttachments[0].pixelFormat = fmt;
    id<MTLRenderPipelineState> pso = [dev newRenderPipelineStateWithDescriptor:desc error:&err];
    if (!pso) {
        fprintf(stderr, "[postfx] render pipeline failed for format %lu: %s\n",
                (unsigned long)fmt, err ? err.localizedDescription.UTF8String : "?");
        return nil;
    }
    int slot = g_pso_next++ & 3;
    g_pso[slot] = pso;
    g_pso_fmt[slot] = fmt;
    return pso;
}

static id<MTLTexture> postfx_lut_texture_locked(id<MTLDevice> dev) {
    if (!g_dummy_lut) {
        MTLTextureDescriptor *dd = [[MTLTextureDescriptor alloc] init];
        dd.textureType = MTLTextureType3D;
        dd.pixelFormat = MTLPixelFormatRGBA8Unorm;
        dd.width = 1; dd.height = 1; dd.depth = 1;
        dd.usage = MTLTextureUsageShaderRead;
        dd.storageMode = MTLStorageModeShared;
        g_dummy_lut = [dev newTextureWithDescriptor:dd];
        if (g_dummy_lut) {
            const uint8_t white[4] = {255, 255, 255, 255};
            [g_dummy_lut replaceRegion:MTLRegionMake3D(0, 0, 0, 1, 1, 1)
                           mipmapLevel:0 slice:0 withBytes:white bytesPerRow:4 bytesPerImage:4];
        }
    }
    uint64_t gen = atomic_load_explicit(&g_lut_gen, memory_order_acquire);
    if (g_uploaded_lut_gen != gen) {
        g_lut_tex = nil;
        if (g_lut_size >= 2 && g_lut_rgba) {
            NSUInteger sz = (NSUInteger)g_lut_size;
            MTLTextureDescriptor *td = [[MTLTextureDescriptor alloc] init];
            td.textureType = MTLTextureType3D;
            td.pixelFormat = MTLPixelFormatRGBA8Unorm;
            td.width = sz; td.height = sz; td.depth = sz;
            td.usage = MTLTextureUsageShaderRead;
            td.storageMode = MTLStorageModeShared;
            g_lut_tex = [dev newTextureWithDescriptor:td];
            if (g_lut_tex) {
                [g_lut_tex replaceRegion:MTLRegionMake3D(0, 0, 0, sz, sz, sz)
                             mipmapLevel:0
                                   slice:0
                               withBytes:g_lut_rgba
                             bytesPerRow:sz * 4u
                           bytesPerImage:sz * sz * 4u];
            }
        }
        g_uploaded_lut_gen = gen;
    }
    return g_lut_tex ? g_lut_tex : g_dummy_lut;
}

__attribute__((used, visibility("default")))
int bcd_postfx_encode(void *cb_ptr, void *src_ptr, void *dst_ptr, int flip_y) {
    if (!bcd_postfx_is_active()) return 0;
    if (!cb_ptr || !src_ptr || !dst_ptr || src_ptr == dst_ptr) return 0;
    id<MTLCommandBuffer> cb = (__bridge id<MTLCommandBuffer>)cb_ptr;
    id<MTLTexture> src = (__bridge id<MTLTexture>)src_ptr;
    id<MTLTexture> dst = (__bridge id<MTLTexture>)dst_ptr;
    if (!src.width || !src.height || !dst.width || !dst.height) return 0;
    if ((src.usage & MTLTextureUsageShaderRead) == 0 || (dst.usage & MTLTextureUsageRenderTarget) == 0) return 0;

    pthread_mutex_lock(&g_postfx_mu);
    if (!atomic_load_explicit(&g_postfx_active, memory_order_relaxed)) {
        pthread_mutex_unlock(&g_postfx_mu);
        return 0;
    }
    id<MTLRenderPipelineState> pso = postfx_pipeline_locked(dst.device, dst.pixelFormat);
    id<MTLTexture> lutTex = postfx_lut_texture_locked(dst.device);
    if (!pso || !lutTex) {
        pthread_mutex_unlock(&g_postfx_mu);
        return 0;
    }
    BCDPostFXUniforms u;
    memset(&u, 0, sizeof u);
    u.sharpen = g_params.sharpen;
    u.vibrance = g_params.vibrance;
    u.contrast = g_params.contrast;
    u.brightness = g_params.brightness;
    u.gamma = g_params.gamma > 0.0f ? g_params.gamma : 1.0f;
    u.vignette = g_params.vignette;
    u.bloom = g_params.bloom;
    u.crt = g_params.crt;
    u.lutStrength = g_params.lut_strength;
    u.fxaa = g_params.fxaa ? 1.0f : 0.0f;
    u.flipY = flip_y ? 1.0f : 0.0f;
    u.hasLUT = (g_lut_tex != nil && g_lut_size >= 2) ? 1.0f : 0.0f;
    u.lutSize = g_lut_size >= 2 ? (float)g_lut_size : 2.0f;
    u.invW = 1.0f / (float)src.width;
    u.invH = 1.0f / (float)src.height;
    u.dstW = (float)dst.width;
    u.dstH = (float)dst.height;
    u.domainMinR = g_lut_dmin[0];
    u.domainMinG = g_lut_dmin[1];
    u.domainMinB = g_lut_dmin[2];
    u.domainInvR = 1.0f / fmaxf(1e-5f, g_lut_dmax[0] - g_lut_dmin[0]);
    u.domainInvG = 1.0f / fmaxf(1e-5f, g_lut_dmax[1] - g_lut_dmin[1]);
    u.domainInvB = 1.0f / fmaxf(1e-5f, g_lut_dmax[2] - g_lut_dmin[2]);
    pthread_mutex_unlock(&g_postfx_mu);

    @autoreleasepool {
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.colorAttachments[0].texture = dst;
        rp.colorAttachments[0].loadAction = MTLLoadActionDontCare;
        rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rp];
        if (!enc) return 0;
        [enc setRenderPipelineState:pso];
        [enc setVertexBytes:&u length:sizeof(u) atIndex:0];
        [enc setFragmentBytes:&u length:sizeof(u) atIndex:0];
        [enc setFragmentTexture:src atIndex:0];
        [enc setFragmentTexture:lutTex atIndex:1];
        [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [enc endEncoding];
    }
    return 1;
}

// ---- Opt-in MoltenVK / MoltenVK-patched stand-in drawable proxy (inert unless vulkan = moltenvk* + Post-FX armed) ----

@interface BCDPostFXVKRing : NSObject {
@public
    void *_layer_key;
    NSUInteger _w;
    NSUInteger _h;
    MTLPixelFormat _fmt;
    id<MTLTexture> _tex[3];
    _Atomic int _in_use[3];
    pthread_mutex_t _mu;
    pthread_cond_t _cv;
}
@end

@implementation BCDPostFXVKRing
- (instancetype)init {
    if ((self = [super init])) {
        pthread_mutex_init(&_mu, NULL);
        pthread_cond_init(&_cv, NULL);
    }
    return self;
}
- (void)dealloc {
    pthread_cond_destroy(&_cv);
    pthread_mutex_destroy(&_mu);
}
@end

static void bcd_vk_slot_free(BCDPostFXVKRing *ring, int slot) {
    if (!ring || slot < 0 || slot >= 3) return;
    pthread_mutex_lock(&ring->_mu);
    atomic_store_explicit(&ring->_in_use[slot], 0, memory_order_release);
    pthread_cond_broadcast(&ring->_cv);
    pthread_mutex_unlock(&ring->_mu);
}

static pthread_mutex_t g_vk_mu = PTHREAD_MUTEX_INITIALIZER;
static _Atomic int g_vk_proxy_armed = 0;

static void *g_vk_layers[16];
static int g_vk_layer_refs[16];

#ifndef BCD_POSTFX_TEST_ALLOW_ANY_CALLER
static struct {
    void *ret;
    int is_mvk;
} g_mvk_ret_cache[16];
static int g_mvk_ret_next = 0;
#endif

static BCDPostFXVKRing *g_vk_ring = nil;
static id<MTLDevice> g_vk_fallback_dev = nil;
static id<MTLCommandQueue> g_vk_fallback_q = nil;

static IMP g_orig_nextDrawable = NULL;

#define PFX_SCHED_SLOTS 4
static Class g_sched_class[PFX_SCHED_SLOTS];
static IMP g_sched_orig[PFX_SCHED_SLOTS];
static int g_sched_count = 0;
static _Thread_local __unsafe_unretained id<MTLCommandBuffer> g_tls_scheduled_cb = nil;

static dispatch_queue_t bcd_vk_present_queue(void) {
    static dispatch_queue_t q;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        q = dispatch_queue_create("bcd.postfx.vk-present",
                                  dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INTERACTIVE, 0));
    });
    return q;
}

static int bcd_vk_layer_is_registered(void *layer) {
    if (!layer) return 0;
    int found = 0;
    pthread_mutex_lock(&g_vk_mu);
    for (int i = 0; i < 16; i++) {
        if (g_vk_layers[i] == layer && g_vk_layer_refs[i] > 0) {
            found = 1;
            break;
        }
    }
    pthread_mutex_unlock(&g_vk_mu);
    return found;
}

void bcd_postfx_register_vulkan_layer(void *layer) {
    if (!layer) return;
    pthread_mutex_lock(&g_vk_mu);
    int free_slot = -1;
    for (int i = 0; i < 16; i++) {
        if (g_vk_layers[i] == layer) {
            g_vk_layer_refs[i]++;
            pthread_mutex_unlock(&g_vk_mu);
            return;
        }
        if (free_slot < 0 && g_vk_layer_refs[i] == 0) free_slot = i;
    }
    if (free_slot >= 0) {
        g_vk_layers[free_slot] = layer;
        g_vk_layer_refs[free_slot] = 1;
    }
    pthread_mutex_unlock(&g_vk_mu);
}

void bcd_postfx_unregister_vulkan_layer(void *layer) {
    if (!layer) return;
    pthread_mutex_lock(&g_vk_mu);
    for (int i = 0; i < 16; i++) {
        if (g_vk_layers[i] == layer) {
            if (g_vk_layer_refs[i] > 0) g_vk_layer_refs[i]--;
            if (g_vk_layer_refs[i] == 0) {
                g_vk_layers[i] = NULL;
                if (g_vk_ring && g_vk_ring->_layer_key == layer) g_vk_ring = nil;
            }
            break;
        }
    }
    pthread_mutex_unlock(&g_vk_mu);
}

static int bcd_vk_caller_is_moltenvk(void *ret) {
#ifdef BCD_POSTFX_TEST_ALLOW_ANY_CALLER
    (void)ret;
    return 1;
#else
    if (!ret) return 0;
    pthread_mutex_lock(&g_vk_mu);
    for (int i = 0; i < 16; i++) {
        if (g_mvk_ret_cache[i].ret == ret) {
            int hit = g_mvk_ret_cache[i].is_mvk;
            pthread_mutex_unlock(&g_vk_mu);
            return hit;
        }
    }
    pthread_mutex_unlock(&g_vk_mu);

    Dl_info info;
    int is_mvk = 0;
    if (dladdr(ret, &info) && info.dli_fname) {
        if (strstr(info.dli_fname, "libMoltenVK") != NULL) is_mvk = 1;
    }

    pthread_mutex_lock(&g_vk_mu);
    int slot = g_mvk_ret_next++ & 15;
    g_mvk_ret_cache[slot].ret = ret;
    g_mvk_ret_cache[slot].is_mvk = is_mvk;
    pthread_mutex_unlock(&g_vk_mu);
    return is_mvk;
#endif
}

static id<MTLCommandQueue> bcd_vk_fallback_queue(id<MTLDevice> dev) {
    if (!dev) return nil;
    pthread_mutex_lock(&g_vk_mu);
    if (g_vk_fallback_dev != dev) {
        g_vk_fallback_dev = dev;
        g_vk_fallback_q = [dev newCommandQueue];
        if (g_vk_fallback_q) g_vk_fallback_q.label = @"bcd.postfx.vk-fallback";
    }
    id<MTLCommandQueue> q = g_vk_fallback_q;
    pthread_mutex_unlock(&g_vk_mu);
    return q;
}

@interface BCDPostFXDrawableProxy : NSObject <CAMetalDrawable> {
@public
    BCDPostFXVKRing *_ring;
    int _slot;
    id<MTLTexture> _texture;
    CAMetalLayer *_layer;
    NSMutableArray<MTLDrawablePresentedHandler> *_handlers;
    CFTimeInterval _presentedTime;
    NSUInteger _drawableID;
    _Atomic int _presented;
}
@end

static void bcd_vk_proxy_present(BCDPostFXDrawableProxy *self, int mode, CFTimeInterval value) {
    int expect = 0;
    if (!atomic_compare_exchange_strong_explicit(&self->_presented, &expect, 1,
                                                 memory_order_acq_rel, memory_order_acquire)) {
        return;
    }
    BCDPostFXVKRing *ring = self->_ring;
    int slot = self->_slot;
    id<MTLTexture> standInTex = self->_texture;
    CAMetalLayer *layer = self->_layer;
    id<MTLCommandQueue> q = g_tls_scheduled_cb ? g_tls_scheduled_cb.commandQueue : nil;
    if (!q && layer.device) q = bcd_vk_fallback_queue(layer.device);
    NSArray<MTLDrawablePresentedHandler> *handlers = nil;
    @synchronized(self) {
        if (self->_handlers.count) handlers = [self->_handlers copy];
    }

    if (!layer || !standInTex || !q || !g_orig_nextDrawable) {
        bcd_vk_slot_free(ring, slot);
        return;
    }

    dispatch_async(bcd_vk_present_queue(), ^{
        @autoreleasepool {
            id<CAMetalDrawable> realD = ((id<CAMetalDrawable> (*)(id, SEL))g_orig_nextDrawable)(layer, @selector(nextDrawable));
            if (!realD) {
                bcd_vk_slot_free(ring, slot);
                return;
            }
            id<MTLCommandBuffer> cb = [q commandBuffer];
            if (!cb) {
                bcd_vk_slot_free(ring, slot);
                return;
            }
            if (!bcd_postfx_encode((__bridge void *)cb, (__bridge void *)standInTex, (__bridge void *)realD.texture, 0)) {
                id<MTLTexture> dst = realD.texture;
                NSUInteger cw = standInTex.width < dst.width ? standInTex.width : dst.width;
                NSUInteger ch = standInTex.height < dst.height ? standInTex.height : dst.height;
                if (cw > 0 && ch > 0) {
                    id<MTLBlitCommandEncoder> blit = [cb blitCommandEncoder];
                    [blit copyFromTexture:standInTex
                              sourceSlice:0
                              sourceLevel:0
                             sourceOrigin:MTLOriginMake(0, 0, 0)
                               sourceSize:MTLSizeMake(cw, ch, 1)
                                toTexture:dst
                         destinationSlice:0
                         destinationLevel:0
                        destinationOrigin:MTLOriginMake(0, 0, 0)];
                    [blit endEncoding];
                }
            }
            for (MTLDrawablePresentedHandler h in handlers) {
                [realD addPresentedHandler:h];
            }
            if (mode == 1) {
                [cb presentDrawable:realD atTime:value];
            } else if (mode == 2) {
                [cb presentDrawable:realD afterMinimumDuration:value];
            } else {
                [cb presentDrawable:realD];
            }
            [cb addCompletedHandler:^(id<MTLCommandBuffer> done) {
                (void)done;
                bcd_vk_slot_free(ring, slot);
            }];
            [cb commit];
        }
    });
}

@implementation BCDPostFXDrawableProxy
- (id<MTLTexture>)texture { return _texture; }
- (CAMetalLayer *)layer { return _layer; }
- (CFTimeInterval)presentedTime { return _presentedTime; }
- (NSUInteger)drawableID { return _drawableID; }

- (void)addPresentedHandler:(MTLDrawablePresentedHandler)block {
    if (!block) return;
    @synchronized(self) {
        if (!_handlers) _handlers = [[NSMutableArray alloc] init];
        [_handlers addObject:[block copy]];
    }
}

- (void)present {
    bcd_vk_proxy_present(self, 0, 0.0);
}

- (void)presentAtTime:(CFTimeInterval)presentationTime {
    bcd_vk_proxy_present(self, 1, presentationTime);
}

- (void)presentAfterMinimumDuration:(CFTimeInterval)duration {
    bcd_vk_proxy_present(self, 2, duration);
}

- (void)dealloc {
    if (atomic_load_explicit(&_presented, memory_order_acquire) == 0) {
        bcd_vk_slot_free(_ring, _slot);
    }
}
@end

static BCDPostFXVKRing *bcd_vk_ring_for_layer(CAMetalLayer *layer, NSUInteger w, NSUInteger h, MTLPixelFormat fmt) {
    id<MTLDevice> dev = layer.device;
    if (!dev || w == 0 || h == 0 || fmt == MTLPixelFormatInvalid) return nil;
    void *key = (__bridge void *)layer;
    pthread_mutex_lock(&g_vk_mu);
    BCDPostFXVKRing *r = g_vk_ring;
    if (r && r->_layer_key == key && r->_w == w && r->_h == h && r->_fmt == fmt) {
        pthread_mutex_unlock(&g_vk_mu);
        return r;
    }
    BCDPostFXVKRing *made = [[BCDPostFXVKRing alloc] init];
    made->_layer_key = key;
    made->_w = w;
    made->_h = h;
    made->_fmt = fmt;
    int ok = 1;
    for (int i = 0; i < 3; i++) {
        MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:w height:h mipmapped:NO];
        d.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite | MTLTextureUsagePixelFormatView;
        d.storageMode = MTLStorageModePrivate;
        made->_tex[i] = [dev newTextureWithDescriptor:d];
        if (!made->_tex[i]) { ok = 0; break; }
    }
    if (!ok) {
        pthread_mutex_unlock(&g_vk_mu);
        return nil;
    }
    g_vk_ring = made;
    pthread_mutex_unlock(&g_vk_mu);
    return made;
}

static id<CAMetalDrawable> pfx_nextDrawable(CAMetalLayer *self, SEL _cmd) {
    id<CAMetalDrawable> (*orig)(id, SEL) = (id<CAMetalDrawable> (*)(id, SEL))g_orig_nextDrawable;
    if (!atomic_load_explicit(&g_vk_proxy_armed, memory_order_acquire) || !bcd_postfx_is_active()) {
        return orig ? orig(self, _cmd) : nil;
    }
    if (!bcd_vk_layer_is_registered((__bridge void *)self)
        || !bcd_vk_caller_is_moltenvk(__builtin_return_address(0))) {
        return orig ? orig(self, _cmd) : nil;
    }
    id<MTLDevice> dev = self.device;
    MTLPixelFormat fmt = self.pixelFormat;
    CGSize sz = self.drawableSize;
    NSUInteger w = sz.width > 0 ? (NSUInteger)sz.width : 0;
    NSUInteger h = sz.height > 0 ? (NSUInteger)sz.height : 0;
    if (!dev || fmt == MTLPixelFormatInvalid || w < 64 || h < 64) {
        return orig ? orig(self, _cmd) : nil;
    }
    BCDPostFXVKRing *ring = bcd_vk_ring_for_layer(self, w, h, fmt);
    if (!ring) return orig ? orig(self, _cmd) : nil;

    int slot = -1;
    struct timespec until;
    clock_gettime(CLOCK_REALTIME, &until);
    until.tv_sec += 1;
    pthread_mutex_lock(&ring->_mu);
    for (;;) {
        for (int i = 0; i < 3; i++) {
            int expect = 0;
            if (atomic_compare_exchange_strong_explicit(&ring->_in_use[i], &expect, 1,
                                                        memory_order_acq_rel, memory_order_acquire)) {
                slot = i;
                break;
            }
        }
        if (slot >= 0 || pthread_cond_timedwait(&ring->_cv, &ring->_mu, &until) == ETIMEDOUT) break;
    }
    pthread_mutex_unlock(&ring->_mu);
    if (slot < 0) return nil;

    static _Atomic NSUInteger g_proxy_id = 1;
    BCDPostFXDrawableProxy *proxy = [[BCDPostFXDrawableProxy alloc] init];
    proxy->_ring = ring;
    proxy->_slot = slot;
    proxy->_texture = ring->_tex[slot];
    proxy->_layer = self;
    proxy->_drawableID = atomic_fetch_add_explicit(&g_proxy_id, 1, memory_order_relaxed);
    return proxy;
}

static void pfx_addScheduledHandler(id self, SEL _cmd, MTLCommandBufferHandler block) {
    IMP orig = NULL;
    int count = __atomic_load_n(&g_sched_count, __ATOMIC_ACQUIRE);
    for (Class c = object_getClass(self); c && !orig; c = class_getSuperclass(c)) {
        for (int i = 0; i < count; i++) {
            if (g_sched_class[i] == c) { orig = g_sched_orig[i]; break; }
        }
    }
    if (!orig) return;
    if (!atomic_load_explicit(&g_vk_proxy_armed, memory_order_acquire) || !block) {
        ((void (*)(id, SEL, MTLCommandBufferHandler))orig)(self, _cmd, block);
        return;
    }
    MTLCommandBufferHandler inner = [block copy];
    MTLCommandBufferHandler wrapped = ^(id<MTLCommandBuffer> mcb) {
        id<MTLCommandBuffer> prev = g_tls_scheduled_cb;
        g_tls_scheduled_cb = mcb;
        inner(mcb);
        g_tls_scheduled_cb = prev;
    };
    ((void (*)(id, SEL, MTLCommandBufferHandler))orig)(self, _cmd, wrapped);
}

static void pfx_wrap_sched_class(Class cls) {
    if (!cls || g_sched_count >= PFX_SCHED_SLOTS) return;
    for (int i = 0; i < g_sched_count; i++) {
        if (g_sched_class[i] == cls) return;
    }
    Method m = class_getInstanceMethod(cls, @selector(addScheduledHandler:));
    if (!m) return;
    IMP orig = method_getImplementation(m);
    if (orig == (IMP)pfx_addScheduledHandler) return;
    g_sched_class[g_sched_count] = cls;
    g_sched_orig[g_sched_count] = orig;
    __atomic_store_n(&g_sched_count, g_sched_count + 1, __ATOMIC_RELEASE);
    if (!class_addMethod(cls, @selector(addScheduledHandler:), (IMP)pfx_addScheduledHandler, method_getTypeEncoding(m))) {
        method_setImplementation(m, (IMP)pfx_addScheduledHandler);
    }
}

static void bcd_postfx_vulkan_install_once(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        @autoreleasepool {
            Method m = class_getInstanceMethod([CAMetalLayer class], @selector(nextDrawable));
            if (m) {
                IMP orig = method_getImplementation(m);
                if (orig != (IMP)pfx_nextDrawable) {
                    g_orig_nextDrawable = orig;
                    method_setImplementation(m, (IMP)pfx_nextDrawable);
                }
            }
            id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
            id<MTLCommandQueue> q = [dev newCommandQueue];
            if (q) {
                pfx_wrap_sched_class(object_getClass([q commandBuffer]));
                pfx_wrap_sched_class(object_getClass([q commandBufferWithUnretainedReferences]));
                MTLCommandBufferDescriptor *d = [MTLCommandBufferDescriptor new];
                d.errorOptions = MTLCommandBufferErrorOptionEncoderExecutionStatus;
                pfx_wrap_sched_class(object_getClass([q commandBufferWithDescriptor:d]));
            }
        }
    });
}

void bcd_postfx_vulkan_arm(int arm) {
    if (arm) {
        bcd_postfx_vulkan_install_once();
        atomic_store_explicit(&g_vk_proxy_armed, 1, memory_order_release);
    } else {
        atomic_store_explicit(&g_vk_proxy_armed, 0, memory_order_release);
        pthread_mutex_lock(&g_vk_mu);
        g_vk_ring = nil;
        pthread_mutex_unlock(&g_vk_mu);
    }
}
