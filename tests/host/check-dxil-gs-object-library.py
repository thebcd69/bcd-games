#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply. See LICENSE-BCD.md.
"""Exercise the DXIL geometry setup and failure cleanup in the PE renderer."""

import os
from pathlib import Path
import subprocess
import tempfile

repo = Path(__file__).resolve().parents[2]
source = (repo / 'madeira-d3d12/src/pe/madeira_d3d12.c').read_text()
a = source.index('if (desc->GS.pShaderBytecode && !mad_bc_is_dxbc(')
b = source.index('\n        if (!p->gs_emu) {', a)
block = source[a:b]
assert 'if ((!p->vs_fn && !gs_object_library)' in source
assert 'if (!p->gs_emu && !p->has_tess && !gs_object_library)' in source
assert 'ge.stagein_library = p->si_lib; ge.vertex_library = p->vs_lib;' in source
assert source.count('if (p->vs_lib) NSObject_release(p->vs_lib);') >= 1

code = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned UINT;
typedef unsigned obj_handle_t;
typedef int ID3D12PipelineState;
enum { E_OUTOFMEMORY = -1 };
struct shader { const void *pShaderBytecode; int BytecodeLength; };
struct desc_t { struct shader GS, VS; int PrimitiveTopologyType; };
struct madeira_ir_input_layout { UINT n; };
struct mad_convert_opts {
    int gs_emulation, lib_only;
    UINT topology;
    struct madeira_ir_input_layout *layout;
    obj_handle_t *lib2_out;
    UINT *vs_output_size, *gs_max_prims;
    char *name_out;
    size_t name_cap;
};
struct pso_t { obj_handle_t vs_fn, vs_lib, si_lib, gs_lib; UINT gs_vertex_size, gs_max_prims, gs_emu; char vs_name[64], gs_name[64]; };
static int enabled, attributes, stagein_fails, geometry_fails;
static unsigned released[32];
static int mad_cfg_int_pe(const char *key, int default_value) { assert(!strcmp(key,"dxil-gs-object-library") && default_value==0); return enabled; }
static int mad_bc_is_dxbc(const void *p, int n) { return 0; }
static void pso_Release(ID3D12PipelineState *p) { assert(0); }
static void mad_build_input_layout(const struct desc_t *d, struct pso_t *p, struct madeira_ir_input_layout *L) { L->n = attributes; }
static void d3d12_log(const char *fmt, ...) {}
static void NSObject_release(obj_handle_t h) { assert(h && h < 32); ++released[h]; }
static void mad_apply_reflected_layout(struct pso_t *p, void *rs, void *locs, unsigned nl, const char *tag) {}
static obj_handle_t mad_convert_stage_opts(void *d, void *rs, const void *bc, int size, void *ignored,
                                           obj_handle_t *lib, const char *tag, void *in, int nicap, unsigned *ni,
                                           void *unused, void *locs, unsigned *nl, struct mad_convert_opts *o) {
    assert(o->gs_emulation);
    if (!strcmp(tag,"VS(gs)")) {
        assert(o->lib_only == enabled && !!o->layout == (enabled || attributes));
        if (!stagein_fails && o->layout) *o->lib2_out = 3;
        *o->vs_output_size = 48;
        snprintf(o->name_out, o->name_cap, "VoxelizeVS");
        *lib = 2;
        return o->lib_only ? 2 : 1;
    }
    *lib = 4;
    if (geometry_fails) return 0;
    snprintf(o->name_out, o->name_cap, "VoxelizeGS");
    *o->gs_max_prims = 7;
    return 5;
}
static int make(struct pso_t *p) {
    const struct desc_t desc_m = {{"shader",1},{"shader",1},3}, *desc = &desc_m;
    void *d = 0, *rs = 0, *vsin = 0, *locs = 0;
    unsigned nvsin = 0, nl = 0;
    int gs_object_library = 0;
@BLOCK@
    return gs_object_library;
}
int main(void) {
    struct pso_t p = {0};
    attributes = 1;
    assert(!make(&p) && p.gs_emu==1 && p.vs_fn==1 && p.vs_lib==2 && p.si_lib==3);
    for (int inputs = 0; inputs <= 1; ++inputs) {
        enabled=1; attributes=inputs; p=(struct pso_t){0};
        assert(make(&p) && p.gs_emu==1 && !p.vs_fn && p.vs_lib==2 && p.si_lib==3 && p.gs_lib==4);
    }
    p=(struct pso_t){0}; stagein_fails=1;
    memset(released,0,sizeof released);
    assert(!make(&p) && !p.gs_emu && !p.vs_fn && !p.vs_lib && !p.si_lib && !p.gs_lib);
    assert(!released[1] && released[2]==1 && !released[3] && released[4]==1 && released[5]==1);
    p=(struct pso_t){0}; stagein_fails=0; geometry_fails=1;
    memset(released,0,sizeof released);
    assert(!make(&p) && !p.gs_emu && !p.vs_fn && !p.vs_lib && !p.si_lib && !p.gs_lib);
    assert(!released[1] && released[2]==1 && released[3]==1 && released[4]==1 && !released[5]);
}
'''.replace('@BLOCK@', block)
with tempfile.TemporaryDirectory(prefix='dxil-gs-') as directory:
    c = Path(directory) / 'gs.c'
    exe = c.with_suffix('')
    c.write_text(code)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', str(c), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
print('PASS: DXIL geometry keeps the object library separate and releases incomplete pipelines')
