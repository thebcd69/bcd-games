/* GPL-3.0-or-later WITH the Madeira Converter Exception, version 1. */
/* Copyright 2026 Connor Gow and 125hz. This file was taken from https://github.com/willfaust/Madeira (pull request #462)
 * under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md. */
// WiniosGL.m — the EAGL half of the winios OpenGL driver.
//
// build/win32u-unix/opengl_ios.c implements WGL for win32u on top of Apple's
// OpenGL ES. It calls into this file for the parts that need Objective-C:
//
//   madeira_gl_context_*   EAGLContext lifetime and make-current.
//   madeira_gl_present     put a GL framebuffer on screen.
//
// Presenting: EAGL has no window surface here, so the app renders into an FBO
// (see opengl_ios.c). On swap that FBO is blitted into one of three
// IOSurface-backed GL textures, and the same IOSurface, wrapped as a Metal
// texture, is drawn onto the window's CAMetalLayer -- the layer DXMT uses
// (madeira_display_layer_for_hwnd). The GL blit is completed with glFinish
// before Metal samples the surface: GL and Metal share no fence here, and a
// torn or stale frame is worse than the wait. The ring of three lets GL write
// the next frame while Metal may still be reading an earlier one.
//
// Everything runs on the thread that owns the GL context (Wine's render
// thread); nothing here touches UIKit.

#define GLES_SILENCE_DEPRECATION 1
// The macro above does not reach the OpenGLES module headers; EAGL is
// deprecated but it is the only OpenGL iOS has.
#pragma clang diagnostic ignored "-Wdeprecated-declarations"

#import <Foundation/Foundation.h>
#import <IOSurface/IOSurfaceRef.h>
#import <Metal/Metal.h>
#import <OpenGLES/EAGL.h>
#import <OpenGLES/EAGLIOSurface.h>
#import <OpenGLES/ES3/gl.h>
#import <OpenGLES/ES3/glext.h>
#import <QuartzCore/CAMetalLayer.h>

#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>

#include "../IOSDisplayShim.h"

#define GL_RING 3

// stderr is what the app's log view captures (see Winios.m).
#define GLLOG(fmt, ...) do { fprintf(stderr, "[winios-gl] " fmt "\n", ##__VA_ARGS__); fflush(stderr); } while (0)

// ---- background gate -----------------------------------------------------
//
// iOS refuses GPU work from an app that is not active: MoltenVK loses the
// VkDevice ("Insufficient Permission (to submit GPU work from background)")
// and the GL context never draws again; EAGL kills the app outright. The app
// keeps running in the background (its audio session), so the game keeps
// rendering. Each present waits here while the app is inactive; it starts
// waiting at WillResignActive, a little before the GPU is actually denied.
// Notifications are observed without touching UIKit state.

static pthread_mutex_t gl_gate_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t gl_gate_cond = PTHREAD_COND_INITIALIZER;
static BOOL gl_gate_inactive;

static void gl_gate_set(BOOL inactive) {
    pthread_mutex_lock(&gl_gate_lock);
    gl_gate_inactive = inactive;
    pthread_cond_broadcast(&gl_gate_cond);
    pthread_mutex_unlock(&gl_gate_lock);
}

static void gl_gate_init(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSNotificationCenter *nc = [NSNotificationCenter defaultCenter];
        [nc addObserverForName:@"UIApplicationWillResignActiveNotification" object:nil queue:nil
                    usingBlock:^(NSNotification *n) { gl_gate_set(YES); }];
        [nc addObserverForName:@"UIApplicationDidBecomeActiveNotification" object:nil queue:nil
                    usingBlock:^(NSNotification *n) { gl_gate_set(NO); }];
    });
}

void madeira_gl_wait_active(void) {
    gl_gate_init();
    pthread_mutex_lock(&gl_gate_lock);
    if (gl_gate_inactive) {
        GLLOG("app inactive: holding GL presents until it is active again");
        while (gl_gate_inactive) pthread_cond_wait(&gl_gate_cond, &gl_gate_lock);
        GLLOG("app active: GL presents resumed");
    }
    pthread_mutex_unlock(&gl_gate_lock);
}

// ---- contexts ------------------------------------------------------------

void *madeira_gl_context_create(void *share, int *major) {
    @autoreleasepool {
        EAGLContext *s = (__bridge EAGLContext *)share;
        EAGLSharegroup *group = s ? s.sharegroup : nil;
        EAGLContext *c = nil;

        // A shared context has to use the same API as the one it shares with.
        if (!s || s.API == kEAGLRenderingAPIOpenGLES3)
            c = [[EAGLContext alloc] initWithAPI:kEAGLRenderingAPIOpenGLES3 sharegroup:group];
        if (!c && (!s || s.API == kEAGLRenderingAPIOpenGLES2))
            c = [[EAGLContext alloc] initWithAPI:kEAGLRenderingAPIOpenGLES2 sharegroup:group];
        if (!c) return NULL;

        c.multiThreaded = NO;
        *major = c.API == kEAGLRenderingAPIOpenGLES3 ? 3 : 2;
        return (void *)CFBridgingRetain(c);
    }
}

void madeira_gl_context_release(void *context) {
    @autoreleasepool {
        EAGLContext *c = (__bridge EAGLContext *)context;
        if (!c) return;
        if ([EAGLContext currentContext] == c) [EAGLContext setCurrentContext:nil];
        CFBridgingRelease(context);
    }
}

int madeira_gl_make_current(void *context) {
    @autoreleasepool {
        return [EAGLContext setCurrentContext:(__bridge EAGLContext *)context] ? 1 : 0;
    }
}

// ---- presenter -----------------------------------------------------------

static NSString *const kPresentShader =
    @"#include <metal_stdlib>\n"
     "using namespace metal;\n"
     "struct V { float4 pos [[position]]; float2 uv; };\n"
     "vertex V vs(uint id [[vertex_id]]) {\n"
     "    float2 p = float2((id << 1) & 2, id & 2);\n"   // one triangle covering the target
     "    V o;\n"
     "    o.pos = float4(p * 2.0 - 1.0, 0.0, 1.0);\n"
     // GL writes the bottom row first, so texture row 0 belongs at the bottom:
     // uv.y = 0 at NDC y = -1 is exactly the GL-to-screen flip.
     "    o.uv = p;\n"
     "    return o;\n"
     "}\n"
     "fragment float4 fs(V in [[stage_in]], texture2d<float> t [[texture(0)]],\n"
     "                   sampler s [[sampler(0)]]) {\n"
     "    return float4(t.sample(s, in.uv).rgb, 1.0);\n"
     "}\n";

typedef struct {
    IOSurfaceRef surface;
    GLuint tex, fbo;
    id<MTLTexture> mtl_tex;
    id<MTLCommandBuffer> last;   // last Metal work that read this slot
    BOOL locked;                 // Zink target: CPU-locked for OSMesa to write
} GLSlot;

@interface MadeiraGLPresenter : NSObject {
@public
    EAGLContext *gl_ctx;         // context the slot textures/FBOs were made in
    CAMetalLayer *layer;         // looked up once: desktop mode resolves it on the main thread
    GLSlot slots[GL_RING];
    int width, height, next;
    id<MTLDevice> device;
    id<MTLCommandQueue> queue;
    id<MTLRenderPipelineState> pipeline;
    MTLPixelFormat pipeline_format;
    id<MTLSamplerState> sampler;
    unsigned long frames;
}
@end

@implementation MadeiraGLPresenter
@end

static void slots_release(MadeiraGLPresenter *p, BOOL delete_gl) {
    for (int i = 0; i < GL_RING; i++) {
        GLSlot *s = &p->slots[i];
        if (s->last) [s->last waitUntilCompleted];
        if (s->locked) IOSurfaceUnlock(s->surface, 0, NULL);
        s->locked = NO;
        if (delete_gl) {
            if (s->fbo) glDeleteFramebuffers(1, &s->fbo);
            if (s->tex) glDeleteTextures(1, &s->tex);
        }
        if (s->surface) CFRelease(s->surface);
        s->surface = NULL;
        s->tex = s->fbo = 0;
        s->mtl_tex = nil;
        s->last = nil;
    }
    p->width = p->height = 0;
}

static BOOL slots_create(MadeiraGLPresenter *p, EAGLContext *ctx, int w, int h) {
    MTLTextureDescriptor *desc =
        [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                           width:w height:h mipmapped:NO];
    desc.usage = MTLTextureUsageShaderRead;
    GLint prev_tex = 0, prev_draw = 0;

    glGetIntegerv(GL_TEXTURE_BINDING_2D, &prev_tex);
    glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &prev_draw);

    for (int i = 0; i < GL_RING; i++) {
        GLSlot *s = &p->slots[i];
        NSDictionary *props = @{
            (id)kIOSurfaceWidth: @(w),
            (id)kIOSurfaceHeight: @(h),
            (id)kIOSurfaceBytesPerElement: @4,
            (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA'),
        };
        if (!(s->surface = IOSurfaceCreate((__bridge CFDictionaryRef)props))) {
            GLLOG("IOSurfaceCreate %dx%d failed", w, h);
            goto fail;
        }
        glGenTextures(1, &s->tex);
        glBindTexture(GL_TEXTURE_2D, s->tex);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
        if (![ctx texImageIOSurface:s->surface target:GL_TEXTURE_2D internalFormat:GL_RGBA
                              width:w height:h format:GL_BGRA_EXT type:GL_UNSIGNED_BYTE plane:0]) {
            GLLOG("texImageIOSurface %dx%d failed", w, h);
            goto fail;
        }
        glGenFramebuffers(1, &s->fbo);
        glBindFramebuffer(GL_DRAW_FRAMEBUFFER, s->fbo);
        glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, s->tex, 0);
        GLenum status = glCheckFramebufferStatus(GL_DRAW_FRAMEBUFFER);
        if (status != GL_FRAMEBUFFER_COMPLETE) {
            GLLOG("IOSurface framebuffer incomplete %#x", status);
            goto fail;
        }
        if (!(s->mtl_tex = [p->device newTextureWithDescriptor:desc iosurface:s->surface plane:0])) {
            GLLOG("Metal texture for IOSurface %dx%d failed", w, h);
            goto fail;
        }
    }
    glBindTexture(GL_TEXTURE_2D, prev_tex);
    glBindFramebuffer(GL_DRAW_FRAMEBUFFER, prev_draw);
    p->gl_ctx = ctx;
    p->width = w;
    p->height = h;
    p->next = 0;
    return YES;

fail:
    glBindTexture(GL_TEXTURE_2D, prev_tex);
    glBindFramebuffer(GL_DRAW_FRAMEBUFFER, prev_draw);
    slots_release(p, YES);
    return NO;
}

static BOOL pipeline_ensure(MadeiraGLPresenter *p, MTLPixelFormat format) {
    if (p->pipeline && p->pipeline_format == format) return YES;

    NSError *err = nil;
    id<MTLLibrary> lib = [p->device newLibraryWithSource:kPresentShader options:nil error:&err];
    if (!lib) {
        GLLOG("present shader failed to compile: %s", err.description.UTF8String);
        return NO;
    }
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
    pd.vertexFunction = [lib newFunctionWithName:@"vs"];
    pd.fragmentFunction = [lib newFunctionWithName:@"fs"];
    pd.colorAttachments[0].pixelFormat = format;
    if (!(p->pipeline = [p->device newRenderPipelineStateWithDescriptor:pd error:&err])) {
        GLLOG("present pipeline failed: %s", err.description.UTF8String);
        return NO;
    }
    p->pipeline_format = format;

    if (!p->sampler) {
        MTLSamplerDescriptor *sd = [MTLSamplerDescriptor new];
        sd.minFilter = MTLSamplerMinMagFilterLinear;
        sd.magFilter = MTLSamplerMinMagFilterLinear;
        sd.sAddressMode = MTLSamplerAddressModeClampToEdge;
        sd.tAddressMode = MTLSamplerAddressModeClampToEdge;
        p->sampler = [p->device newSamplerStateWithDescriptor:sd];
    }
    return YES;
}

// Frames put on screen by GL, both backends. DXMT counts its own presents (winemetal's madeira_get_present_count);
// madeira-bcd: tools/patch-winemetal-gl-present.py makes that getter add this count, so BCD's HUD, the launch checks that wait for a
// first frame and the engine's census see a GL game's frames as they see a Direct3D game's. Each GL present also stamps the
// frame-time ring (BCDFrameRing.c) like a DXMT present, which is where the in-game Pause waits (BCDPauseGate).
static _Atomic uint64_t gl_present_count;
extern void bcd_frame_ring_push(void);

// madeira-bcd (Windows Vulkan): a Vulkan game's presents count like a GL game's, through the same getter, so the HUD, the launch checks that
// wait for a first frame (Library.swift, the Dock's starting screen) and the session summary see them. build/win32u-unix/vulkan_surface_ios.c
// calls this after each vkQueuePresentKHR, from client_surface_present(), which holds win32u's surfaces_lock: COUNT ONLY, nothing that can wait.
// No frame-ring push here: bcd_frame_ring_push() ends in the Pause gate (BCDPauseGate), which would block that lock; the HUD's frame-time graph
// and the in-game Pause therefore do not cover Vulkan games yet (docs/VULKAN.md).
static _Atomic uint64_t vulkan_present_count;
void madeira_vulkan_present_note(void) {
    atomic_fetch_add_explicit(&vulkan_present_count, 1, memory_order_relaxed);
}

uint64_t madeira_gl_present_count(void) {
    return atomic_load_explicit(&gl_present_count, memory_order_relaxed) +
           atomic_load_explicit(&vulkan_present_count, memory_order_relaxed);
}

// The presenter behind *state, created on first use for hwnd's layer.
static MadeiraGLPresenter *presenter_get(void **state, void *hwnd) {
    MadeiraGLPresenter *p = (__bridge MadeiraGLPresenter *)*state;
    if (!p) {
        CAMetalLayer *layer = madeira_display_layer_for_hwnd(hwnd);
        if (!layer) return nil;
        p = [MadeiraGLPresenter new];
        p->layer = layer;
        p->device = layer.device ?: MTLCreateSystemDefaultDevice();
        p->queue = [p->device newCommandQueue];
        p->queue.label = @"winios-gl present";
        *state = (void *)CFBridgingRetain(p);
        GLLOG("presenter for hwnd %p on layer %p", hwnd, (__bridge void *)layer);
    }
    if (!p->layer.device) p->layer.device = p->device;
    return p;
}

// The FPS limit's frame time for a GL present: 1 = 60, 3 = 30, 4 = 40 FPS (the same
// modes DXMT's present honours); 0 (display maximum) and 2 (uncapped) present at once.
// MADEIRA_GL_FPS_CAP=0 presents every GL frame at once, as before.
extern int madeira_get_vsync_locked(void);
static double gl_cap_frame_time(void) {
    static int enabled = -1;
    if (enabled < 0) { const char *e = getenv("MADEIRA_GL_FPS_CAP"); enabled = !(e && e[0] == '0'); }   // 0: OpenGL games ignore the session's FPS limit, as before
    if (!enabled) return 0;
    switch (madeira_get_vsync_locked()) {
    case 1: return 1.0 / 60.0;
    case 3: return 1.0 / 30.0;
    case 4: return 1.0 / 40.0;
    default: return 0;
    }
}

// madeira-bcd (night round 2026-11-11, T3 S11; Akka Arrh 8BBTB3 and Soldier of Fortune JHANDP, the first Zink device logs): the players say "No visuals" and
// "texture / graphical problems" and the log cannot tell a black picture from a wrongly drawn one. At the 120th presented frame of each presenter one
// probe line says how much of the slot's IOSurface is not black and its mean colour, from a grid of at most 64x64 samples. Plain C so the host check can run
// it: `base` is the BGRA surface, `stride` its bytes per row. Returns the sample count (0: nothing to look at).
static int madeira_gl_probe_pixels(const uint8_t *base, size_t stride, int width, int height,
                                   int *nonblack_pct, int *mean_r, int *mean_g, int *mean_b, int *varied) {
    *nonblack_pct = *mean_r = *mean_g = *mean_b = *varied = 0;
    if (!base || width <= 0 || height <= 0 || stride < (size_t)width * 4) return 0;
    int step_x = width > 64 ? width / 64 : 1, step_y = height > 64 ? height / 64 : 1;
    long samples = 0, nonblack = 0, sum_r = 0, sum_g = 0, sum_b = 0;
    int first_b = -1, first_g = -1, first_r = -1;
    for (int y = 0; y < height; y += step_y) {
        const uint8_t *row = base + (size_t)y * stride;
        for (int x = 0; x < width; x += step_x) {
            int b = row[x * 4], g = row[x * 4 + 1], r = row[x * 4 + 2];
            samples++;
            sum_r += r; sum_g += g; sum_b += b;
            if (r > 8 || g > 8 || b > 8) nonblack++;
            if (first_b < 0) { first_b = b; first_g = g; first_r = r; }
            else if (abs(r - first_r) > 8 || abs(g - first_g) > 8 || abs(b - first_b) > 8) *varied = 1;
        }
    }
    *nonblack_pct = (int)(nonblack * 100 / samples);
    *mean_r = (int)(sum_r / samples); *mean_g = (int)(sum_g / samples); *mean_b = (int)(sum_b / samples);
    return (int)samples;
}

// The probe of slot `s` (just presented, its content final: GL finished the blit, OSMesa copied the frame), read-only; once per presenter.
static void gl_probe_slot(MadeiraGLPresenter *p, GLSlot *s, void *hwnd) {
    if (!s->surface || s->locked) return;
    int nonblack, r, g, b, varied;
    if (IOSurfaceLock(s->surface, kIOSurfaceLockReadOnly, NULL) != 0) return;   // 0 = kIOReturnSuccess
    int samples = madeira_gl_probe_pixels((const uint8_t *)IOSurfaceGetBaseAddress(s->surface), IOSurfaceGetBytesPerRow(s->surface),
                                          p->width, p->height, &nonblack, &r, &g, &b, &varied);
    IOSurfaceUnlock(s->surface, kIOSurfaceLockReadOnly, NULL);
    GLLOG("hwnd %p: probe at frame %lu (%dx%d, %d samples): non-black %d%%, mean rgb %d,%d,%d, %s", hwnd, p->frames, p->width, p->height,
          samples, nonblack, r, g, b, varied ? "varied" : "flat");
}

// Draw slot `s` (its IOSurface, rows bottom-up) onto the presenter's layer.
static BOOL present_slot(MadeiraGLPresenter *p, GLSlot *s, void *hwnd) {
    CAMetalLayer *layer = p->layer;
    CGSize want = CGSizeMake(p->width, p->height);
    if (!CGSizeEqualToSize(layer.drawableSize, want)) layer.drawableSize = want;
    if (!pipeline_ensure(p, layer.pixelFormat)) return NO;
    id<CAMetalDrawable> drawable = [layer nextDrawable];
    if (!drawable) return NO;

    id<MTLCommandBuffer> cb = [p->queue commandBuffer];
    extern int bcd_postfx_is_active(void);
    extern int bcd_postfx_encode(void *cb_ptr, void *src_ptr, void *dst_ptr, int flip_y);
    if (!(bcd_postfx_is_active() && bcd_postfx_encode((__bridge void *)cb, (__bridge void *)s->mtl_tex, (__bridge void *)drawable.texture, 1))) {
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.colorAttachments[0].texture = drawable.texture;
        rp.colorAttachments[0].loadAction = MTLLoadActionDontCare;
        rp.colorAttachments[0].storeAction = MTLStoreActionStore;

        id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rp];
        [enc setRenderPipelineState:p->pipeline];
        [enc setFragmentTexture:s->mtl_tex atIndex:0];
        [enc setFragmentSamplerState:p->sampler atIndex:0];
        [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [enc endEncoding];
    }
    // The session's FPS limit (madeira_set_vsync_locked, DXMT's vsync mode), applied
    // the way DXMT applies it: the drawable is held for the frame time, and the
    // layer's drawable pool then holds the game to the cap.
    double minimum = gl_cap_frame_time();
    if (minimum > 0) [cb presentDrawable:drawable afterMinimumDuration:minimum];
    else [cb presentDrawable:drawable];
    [cb commit];
    s->last = cb;
    atomic_fetch_add_explicit(&gl_present_count, 1, memory_order_relaxed);
    bcd_frame_ring_push();

    if (++p->frames == 1 || p->frames % 600 == 0)
        GLLOG("hwnd %p: %lu frames presented (%dx%d)", hwnd, p->frames, p->width, p->height);
    if (p->frames == 120) gl_probe_slot(p, s, hwnd);   // madeira-bcd: T3 S11, once
    return YES;
}

// Copy framebuffer `fbo` (width x height, colour attachment 0) of the current
// GL context to hwnd's layer. `*state` is the drawable's presenter, created on
// first use. Returns 1 when a frame was presented.
int madeira_gl_present(void **state, void *hwnd, unsigned int fbo, int width, int height) {
    @autoreleasepool {
        EAGLContext *ctx = [EAGLContext currentContext];
        if (!ctx || width <= 0 || height <= 0) return 0;
        MadeiraGLPresenter *p = presenter_get(state, hwnd);
        if (!p) return 0;

        if (p->gl_ctx != ctx || p->width != width || p->height != height) {
            // GL names belong to the context that made them; if the context
            // changed, the old ones are unreachable from here.
            slots_release(p, p->gl_ctx == ctx);
            if (!slots_create(p, ctx, width, height)) return 0;
            GLLOG("presenting %dx%d from context %p", width, height, (__bridge void *)ctx);
        }

        GLSlot *s = &p->slots[p->next];
        p->next = (p->next + 1) % GL_RING;
        if (s->last) [s->last waitUntilCompleted];   // Metal may still be reading this one

        // GL: copy the app's framebuffer into the slot's IOSurface.
        GLint prev_read = 0, prev_draw = 0;
        GLboolean scissor = glIsEnabled(GL_SCISSOR_TEST);
        glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &prev_read);
        glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &prev_draw);
        if (scissor) glDisable(GL_SCISSOR_TEST);   // the only fragment op that clips a blit
        glBindFramebuffer(GL_READ_FRAMEBUFFER, fbo);
        GLint read_buffer = GL_COLOR_ATTACHMENT0;
        glGetIntegerv(GL_READ_BUFFER, &read_buffer);   // FBO state the app may have changed
        if (read_buffer != GL_COLOR_ATTACHMENT0) glReadBuffer(GL_COLOR_ATTACHMENT0);
        glBindFramebuffer(GL_DRAW_FRAMEBUFFER, s->fbo);
        glBlitFramebuffer(0, 0, width, height, 0, 0, width, height, GL_COLOR_BUFFER_BIT, GL_NEAREST);
        if (read_buffer != GL_COLOR_ATTACHMENT0) glReadBuffer(read_buffer);
        glBindFramebuffer(GL_READ_FRAMEBUFFER, prev_read);
        glBindFramebuffer(GL_DRAW_FRAMEBUFFER, prev_draw);
        if (scissor) glEnable(GL_SCISSOR_TEST);
        glFinish();

        // Metal: draw the IOSurface onto the layer.
        return present_slot(p, s, hwnd) ? 1 : 0;
    }
}

void madeira_gl_present_release(void *state) {
    @autoreleasepool {
        MadeiraGLPresenter *p = (MadeiraGLPresenter *)CFBridgingRelease(state);
        // Only delete GL names if their context is the current one.
        slots_release(p, p->gl_ctx && [EAGLContext currentContext] == p->gl_ctx);
    }
}

// ---- Zink render target (desktop OpenGL through OSMesa) ------------------
//
// OSMesa renders into its own GPU texture and, on glFlush/glFinish, copies the
// frame into a caller-supplied buffer (bottom row first, which is what the
// present shader expects). That buffer is the base address of one of the
// presenter's three IOSurfaces, so the frame lands directly in memory Metal can
// draw. The slot OSMesa writes to stays CPU-locked; presenting unlocks it,
// hands it to Metal and locks the next one. Used by the "zink" backend of
// build/win32u-unix/opengl_ios.c.

static BOOL zink_slots_create(MadeiraGLPresenter *p, int w, int h) {
    MTLTextureDescriptor *desc =
        [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                           width:w height:h mipmapped:NO];
    desc.usage = MTLTextureUsageShaderRead;
    for (int i = 0; i < GL_RING; i++) {
        GLSlot *s = &p->slots[i];
        NSDictionary *props = @{
            (id)kIOSurfaceWidth: @(w),
            (id)kIOSurfaceHeight: @(h),
            (id)kIOSurfaceBytesPerElement: @4,
            (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA'),
        };
        if (!(s->surface = IOSurfaceCreate((__bridge CFDictionaryRef)props)) ||
            !(s->mtl_tex = [p->device newTextureWithDescriptor:desc iosurface:s->surface plane:0])) {
            GLLOG("zink target: IOSurface %dx%d failed", w, h);
            slots_release(p, NO);
            return NO;
        }
    }
    p->gl_ctx = nil;
    p->width = w;
    p->height = h;
    p->next = 0;
    return YES;
}

static void *zink_slot_lock(GLSlot *s, int *row_pixels) {
    if (s->last) [s->last waitUntilCompleted];   // Metal may still be reading it
    if (!s->locked) {
        IOSurfaceLock(s->surface, 0, NULL);
        s->locked = YES;
    }
    *row_pixels = (int)(IOSurfaceGetBytesPerRow(s->surface) / 4);
    return IOSurfaceGetBaseAddress(s->surface);
}

// Buffer for OSMesa to render hwnd's width x height frame into, (re)creating
// the ring when the size changes. Returns the base address; *row_pixels is the
// row pitch in pixels (OSMESA_ROW_LENGTH).
void *madeira_zink_target_bind(void **state, void *hwnd, int width, int height, int *row_pixels) {
    @autoreleasepool {
        if (width <= 0 || height <= 0) return NULL;
        MadeiraGLPresenter *p = presenter_get(state, hwnd);
        if (!p) return NULL;
        if (p->width != width || p->height != height || !p->slots[0].surface) {
            slots_release(p, NO);
            if (!zink_slots_create(p, width, height)) return NULL;
            GLLOG("zink target %dx%d for hwnd %p", width, height, hwnd);
        }
        return zink_slot_lock(&p->slots[p->next], row_pixels);
    }
}

// Present the frame OSMesa just copied into the current slot (the caller has
// run glFinish) and return the next slot's buffer to render into.
void *madeira_zink_target_present(void **state, void *hwnd, int *row_pixels) {
    @autoreleasepool {
        MadeiraGLPresenter *p = (__bridge MadeiraGLPresenter *)*state;
        if (!p || !p->slots[0].surface) return NULL;
        GLSlot *s = &p->slots[p->next];
        if (s->locked) {
            IOSurfaceUnlock(s->surface, 0, NULL);
            s->locked = NO;
        }
        present_slot(p, s, hwnd);
        p->next = (p->next + 1) % GL_RING;
        return zink_slot_lock(&p->slots[p->next], row_pixels);
    }
}

void madeira_zink_target_release(void *state) {
    @autoreleasepool {
        MadeiraGLPresenter *p = (MadeiraGLPresenter *)CFBridgingRelease(state);
        slots_release(p, NO);
    }
}
