#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Do not encode ordinary Direct3D 11 draws whose graphics pipeline failed."""

from pathlib import Path

HEADER = Path("dxmt/src/dxmt/dxmt_context.hpp")
SOURCE = Path("dxmt/src/d3d11/d3d11_context_impl.cpp")
DRAWS = (
    "Draw", "DrawIndexed", "DrawInstanced", "DrawIndexedInstanced",
    "DrawIndexedInstancedIndirect", "DrawInstancedIndirect",
)

FIELD_ANCHOR = "  uint32_t tess_threads_per_patch;\n"
FIELD = "  bool ordinary_pso_failed = false;\n"

PIPELINE_ANCHOR = """    device->CreateGraphicsPipeline(&pipelineDesc, &pipeline);
    EmitST([pso = std::move(pipeline)](ArgumentEncodingContext& enc) {
      MTL_COMPILED_GRAPHICS_PIPELINE GraphicsPipeline{};
      pso->GetPipeline(&GraphicsPipeline); // may block
      if (!GraphicsPipeline.PipelineState)
        return;
"""
PIPELINE = PIPELINE_ANCHOR.replace(
    "      if (!GraphicsPipeline.PipelineState)\n        return;\n",
    """      // This runs in encoding order, including on deferred command lists.
      enc.ordinary_pso_failed = !GraphicsPipeline.PipelineState;
      if (enc.ordinary_pso_failed) {
        static std::atomic<uint32_t> failed_pipelines{0};
        uint32_t count = failed_pipelines.fetch_add(1, std::memory_order_relaxed) + 1;
        if (count == 1 || (count & 0x3ff) == 0)
          ERR("[graphics-pso-skip] ordinary draws skipped: pipeline creation failed (#", count, ")");
        return;
      }
""",
)


def replace_one(source, anchor, replacement, name):
    if source.count(anchor) != 1:
        raise ValueError(f"{name}: expected one source anchor")
    return source.replace(anchor, replacement, 1)


def guard_draw(source, name):
    start = source.index(f"\n  {name}(")
    end = source.index("\n  }\n", start)
    body = source[start:end]
    # For indexed calls the two platform-specific lambda signatures converge
    # at #endif. Indirect draws access their argument buffer before visibility.
    if name.endswith("Indirect"):
        anchor = "        auto [buffer, buffer_offset] = enc.access<true>(ArgBuffer,"
        indent = "        "
    else:
        anchor = "      enc.bumpVisibilityResultOffset();"
        indent = "      "
    guard = f"{indent}if (enc.ordinary_pso_failed)\n{indent}  return;\n"
    body = replace_one(body, anchor, guard + anchor, name)
    return source[:start] + body + source[end:]


def main():
    header, source = HEADER.read_text(), SOURCE.read_text()
    has_field = FIELD in header
    has_pipeline = PIPELINE in source
    guard_count = source.count("if (enc.ordinary_pso_failed)")
    if has_field and has_pipeline and guard_count == len(DRAWS) + 1:
        print("DXMT ordinary graphics pipeline failure guard already applied")
        return 0
    if has_field or has_pipeline or guard_count:
        print("::error::DXMT ordinary graphics pipeline failure guard is only partially applied")
        return 1
    try:
        header = replace_one(header, FIELD_ANCHOR, FIELD_ANCHOR + FIELD, str(HEADER))
        source = replace_one(source, PIPELINE_ANCHOR, PIPELINE, "ordinary graphics pipeline")
        for name in DRAWS:
            source = guard_draw(source, name)
    except ValueError as error:
        print(f"::error::DXMT ordinary graphics pipeline failure guard: {error}")
        return 1
    HEADER.write_text(header)
    SOURCE.write_text(source)
    print("DXMT ordinary graphics pipeline failure guard applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
