#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""DXMT Direct3D 9: keyless draw-batch bounds/null guards + opt-in MADEIRA_D3D9_FORCE_MT (build 1006).

Grim Dawn (WBK361) and The Witcher 2 (8 logs on d3d9=native) crash inside DXMT's D3D9 draw-batch
encoder (FlushDrawBatch / ResolveBatchedDrawForChunk) when a second thread mutates m_pendingDraws
while D3DCREATE_MULTITHREADED was stripped by d3d9_native_glue.cpp:
  1. Keyless crash guards (d3d9_device.cpp): guard null pod_snapshot in ResolveBatchedDrawForChunk
     and OOB ref.index against ref_ops.size() / draws.size() / blits.size() in FlushDrawBatch.
     Never triggers on a valid batch; prevents immediate NULL/OOB dereference on a racing batch.
  2. Opt-in env.MADEIRA_D3D9_FORCE_MT=1 (default OFF): forces m_multithread=true in MTLD3D9Device
     and stops d3d9_native_glue.cpp from stripping D3DCREATE_MULTITHREADED in CreateDevice /
     CreateDeviceEx. Off by default so working D3D9 native games keep their exact behavior.

Idempotent; fails by name when an anchor moved. Run from the repository root (or pass DXMT_SRC dir).
"""
import pathlib
import sys

ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("dxmt/src")
MARKER = "madeira-bcd: d9-batch-safety"

DEV_REL = "d3d9/d3d9_device.cpp"
GLUE_REL = "d3d9/unix/d3d9_native_glue.cpp"

DEV_CTOR_OLD = "    m_multithread(behaviorFlags & D3DCREATE_MULTITHREADED),\n"
DEV_CTOR_NEW = (
    "    m_multithread((behaviorFlags & D3DCREATE_MULTITHREADED) || env::getEnvVar(\"MADEIRA_D3D9_FORCE_MT\") == \"1\"),"
    " /* " + MARKER + " */\n"
)

DEV_POD_OLD = """  if (!decl || !rt0)
    return false;
"""
DEV_POD_NEW = """  if (!decl || !rt0)
    return false;
  /* """ + MARKER + """ (Grim Dawn WBK361): guard against a null/incomplete pod_snapshot from a racing caller. */
  if (!bd.pod_snapshot || !bd.pod_snapshot->render_states || !bd.pod_snapshot->sampler_states) {
    static std::atomic<uint32_t> null_pod{0};
    if (null_pod.fetch_add(1, std::memory_order_relaxed) < 8)
      Logger::warn("[d9-batch] """ + MARKER + """ null pod_snapshot in ResolveBatchedDrawForChunk");
    return false;
  }
"""

DEV_REF_OLD = """      if (ref.kind == PendingOpRef::SetRef) {
        // Apply the ref-state mutation onto the persistent encode-side
        // mirror BEFORE any subsequent Draw reads it. The walker is the
        // sole writer of m_encodeSideRefs; mutating mid-encoder is safe
        // because a SetRef carries no GPU work (no encoder access).
        this->ApplyRefOp_d9(ref_ops[ref.index]);
"""
DEV_REF_NEW = """      if (ref.kind == PendingOpRef::SetRef) {
        if (ref.index >= ref_ops.size()) {
          static std::atomic<uint32_t> oob_ref{0};
          if (oob_ref.fetch_add(1, std::memory_order_relaxed) < 8)
            Logger::warn(str::format("[d9-batch] """ + MARKER + """ OOB SetRef idx=", ref.index, " size=", ref_ops.size()));
          continue;
        }
        // Apply the ref-state mutation onto the persistent encode-side
        // mirror BEFORE any subsequent Draw reads it. The walker is the
        // sole writer of m_encodeSideRefs; mutating mid-encoder is safe
        // because a SetRef carries no GPU work (no encoder access).
        this->ApplyRefOp_d9(ref_ops[ref.index]);
"""

DEV_DRAW_OLD = """      if (ref.kind == PendingOpRef::Draw) {
        auto &bd = draws[ref.index];
"""
DEV_DRAW_NEW = """      if (ref.kind == PendingOpRef::Draw) {
        if (ref.index >= draws.size()) {
          static std::atomic<uint32_t> oob_draw{0};
          if (oob_draw.fetch_add(1, std::memory_order_relaxed) < 8)
            Logger::warn(str::format("[d9-batch] """ + MARKER + """ OOB Draw idx=", ref.index, " size=", draws.size()));
          continue;
        }
        auto &bd = draws[ref.index];
"""

DEV_BLIT_OLD = """      } else { // Blit
        auto &op = blits[ref.index];
"""
DEV_BLIT_NEW = """      } else { // Blit
        if (ref.index >= blits.size()) {
          static std::atomic<uint32_t> oob_blit{0};
          if (oob_blit.fetch_add(1, std::memory_order_relaxed) < 8)
            Logger::warn(str::format("[d9-batch] """ + MARKER + """ OOB Blit idx=", ref.index, " size=", blits.size()));
          continue;
        }
        auto &op = blits[ref.index];
"""

GLUE_ANCHOR = "/* IDirect3D9Ex::CreateDevice -- slot 16, sync */\n"
GLUE_HELPER = (
    "/* " + MARKER + " (build 1006, Grim Dawn WBK361): opt-in env.MADEIRA_D3D9_FORCE_MT=1 keeps\n"
    " * D3DCREATE_MULTITHREADED enabled when creating the native D3D9 device (default off). */\n"
    "static bool d3d9_native_force_mt(void) {\n"
    "  static const bool enabled = [] {\n"
    "    const char *v = std::getenv(\"MADEIRA_D3D9_FORCE_MT\");\n"
    "    return v && v[0] == '1' && v[1] == '\\0';\n"
    "  }();\n"
    "  return enabled;\n"
    "}\n\n"
)

GLUE_CD_OLD = """    HRESULT hr = _self->CreateDevice(adapter_idx, device_type, focus_window,
                                     flags & ~(DWORD)D3DCREATE_MULTITHREADED,
                                     parameters, &created);
"""
GLUE_CD_NEW = """    HRESULT hr = _self->CreateDevice(adapter_idx, device_type, focus_window,
                                     d3d9_native_force_mt() ? (flags | (DWORD)D3DCREATE_MULTITHREADED)
                                                            : (flags & ~(DWORD)D3DCREATE_MULTITHREADED),
                                     parameters, &created);
"""

GLUE_CDEX_OLD = """    HRESULT hr = _self->CreateDeviceEx(adapter_idx, device_type, focus_window,
                                       flags & ~(DWORD)D3DCREATE_MULTITHREADED, parameters,
                                       const_cast<D3DDISPLAYMODEEX *>(mode), &created);
"""
GLUE_CDEX_NEW = """    HRESULT hr = _self->CreateDeviceEx(adapter_idx, device_type, focus_window,
                                       d3d9_native_force_mt() ? (flags | (DWORD)D3DCREATE_MULTITHREADED)
                                                              : (flags & ~(DWORD)D3DCREATE_MULTITHREADED), parameters,
                                       const_cast<D3DDISPLAYMODEEX *>(mode), &created);
"""


def patch_file(path, replacements, label):
    if not path.exists():
        sys.exit(f"patch-dxmt-d9-batch-safety: {path} not found")
    s = path.read_text()
    if MARKER in s:
        for _, new, name in replacements:
            if new not in s:
                sys.exit(f"patch-dxmt-d9-batch-safety: partial patch in {label} (missing {name})")
        print(f"{label}: already patched")
        return
    for old, _, name in replacements:
        if s.count(old) != 1:
            sys.exit(f"patch-dxmt-d9-batch-safety: anchor {name} not found once in {label} (DXMT changed)")
    for old, new, _ in replacements:
        s = s.replace(old, new, 1)
    path.write_text(s)
    print(f"{label}: patched")


def main():
    patch_file(
        ROOT / DEV_REL,
        [
            (DEV_CTOR_OLD, DEV_CTOR_NEW, "MTLD3D9Device m_multithread ctor"),
            (DEV_POD_OLD, DEV_POD_NEW, "ResolveBatchedDrawForChunk pod_snapshot guard"),
            (DEV_REF_OLD, DEV_REF_NEW, "FlushDrawBatch SetRef bounds guard"),
            (DEV_DRAW_OLD, DEV_DRAW_NEW, "FlushDrawBatch Draw bounds guard"),
            (DEV_BLIT_OLD, DEV_BLIT_NEW, "FlushDrawBatch Blit bounds guard"),
        ],
        DEV_REL,
    )
    glue = ROOT / GLUE_REL
    if glue.exists():
        patch_file(
            glue,
            [
                (GLUE_ANCHOR, GLUE_HELPER + GLUE_ANCHOR, "CreateDevice helper anchor"),
                (GLUE_CD_OLD, GLUE_CD_NEW, "CreateDevice flags"),
                (GLUE_CDEX_OLD, GLUE_CDEX_NEW, "CreateDeviceEx flags"),
            ],
            GLUE_REL,
        )


if __name__ == "__main__":
    main()
