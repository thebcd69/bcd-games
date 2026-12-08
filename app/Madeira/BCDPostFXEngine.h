// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

#ifndef BCD_POSTFX_ENGINE_H
#define BCD_POSTFX_ENGINE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct BCDPostFXParams {
    int enabled;
    float sharpen;
    float vibrance;
    float contrast;
    float brightness;
    float gamma;
    float vignette;
    float bloom;
    float crt;
    int fxaa;
    float lut_strength;
} BCDPostFXParams;

void bcd_postfx_set_params(const BCDPostFXParams *params);
void bcd_postfx_set_lut(int size, const uint8_t *rgba,
                        float dmin_r, float dmin_g, float dmin_b,
                        float dmax_r, float dmax_g, float dmax_b);
void bcd_postfx_reset(void);
int bcd_postfx_is_active(void);
int bcd_postfx_encode(void *cb_ptr, void *src_ptr, void *dst_ptr, int flip_y);
void bcd_postfx_vulkan_arm(int arm);
void bcd_postfx_register_vulkan_layer(void *layer);
void bcd_postfx_unregister_vulkan_layer(void *layer);

#ifdef __cplusplus
}
#endif

#endif
