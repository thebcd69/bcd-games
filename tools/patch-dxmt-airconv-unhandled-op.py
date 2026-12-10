#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""DXMT airconv: return a clean parse error on unhandled DXBC opcodes instead of assert(0) SIGABRT (build 1006).

Devil May Cry 5 (00T7G1) encounters DXBC opcode 202 (D3D11_SB_OPCODE_FTOD, float-to-double),
which hits `default: assert(0 && "unhandled dxbc instruction")` in dxbc_instructions.cpp and
kills the entire process with SIGABRT. DXMT's d3d11_pipeline_cache.cpp already handles a non-zero
return from SM50Initialize() cleanly by logging the error and returning E_FAIL from Create*Shader.

Keyless, zero-regression: only touches the `default:` path that previously aborted the process.
Idempotent; fails by name when an anchor moved. Run from the repository root (or pass DXMT_SRC dir).
"""
import pathlib
import sys

ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("dxmt/src")
MARKER = "madeira-bcd: airconv-unhandled-op"

HPP_REL = "airconv/dxbc_converter.hpp"
INS_REL = "airconv/dxbc_instructions.cpp"
CFG_REL = "airconv/dxbc_converter_cfg.cpp"
CVT_REL = "airconv/dxbc_converter.cpp"

HPP_OLD = "  uint32_t pull_mode_reg_mask = 0;\n};\n"
HPP_NEW = (
    "  uint32_t pull_mode_reg_mask = 0;\n"
    "  uint32_t madeira_unsupported_opcode = 0; /* " + MARKER + " */\n"
    "};\n"
)

INS_OLD = """  default: {
    llvm::outs() << "unhandled dxbc instruction " << Inst.OpCode() << "\\n";
    assert(0 && "unhandled dxbc instruction");
  }
"""
INS_NEW = """  default: {
    /* """ + MARKER + """ (DMC5 00T7G1 opcode 202 FTOD): propagate error cleanly instead of SIGABRT. */
    fprintf(stderr, "[airconv] """ + MARKER + """ unhandled dxbc instruction %u\\n", (unsigned)Inst.OpCode());
    shader_info.madeira_unsupported_opcode = (uint32_t)Inst.OpCode();
    return InstNop{};
  }
"""

CFG_OLD = """    default:
      bb_current->instructions.push_back(readInstruction(Inst, shader_info, phase));
      break;
"""
CFG_NEW = """    default:
      bb_current->instructions.push_back(readInstruction(Inst, shader_info, phase));
      if (shader_info.madeira_unsupported_opcode) /* """ + MARKER + """ */
        return {};
      break;
"""

CVT_OLD = """  sm50_shader->bbs = read_control_flow(CodeParser, sm50_shader, inputParser, outputParser);
"""
CVT_NEW = """  sm50_shader->bbs = read_control_flow(CodeParser, sm50_shader, inputParser, outputParser);
  if (shader_info->madeira_unsupported_opcode) { /* """ + MARKER + """ */
    errorOut << "unhandled dxbc instruction " << shader_info->madeira_unsupported_opcode << "\\0";
    delete sm50_shader;
    if (ppError)
      *ppError = (sm50_error_t)errorObj;
    else
      delete errorObj;
    return 1;
  }
"""


def patch_one(rel, old, new, need_cstdio=False):
    path = ROOT / rel
    if not path.exists():
        sys.exit(f"patch-dxmt-airconv-unhandled-op: {path} not found")
    s = path.read_text()
    if MARKER in s:
        if new not in s:
            sys.exit(f"patch-dxmt-airconv-unhandled-op: partial patch in {rel}")
        print(f"{rel}: already patched")
        return
    if s.count(old) != 1:
        sys.exit(f"patch-dxmt-airconv-unhandled-op: anchor not found once in {rel} (DXMT changed)")
    s = s.replace(old, new, 1)
    if need_cstdio and "#include <cstdio>" not in s:
        first = s.index("#include")
        s = s[:first] + "#include <cstdio>\n" + s[first:]
    path.write_text(s)
    print(f"{rel}: patched")


def main():
    patch_one(HPP_REL, HPP_OLD, HPP_NEW)
    patch_one(INS_REL, INS_OLD, INS_NEW, need_cstdio=True)
    patch_one(CFG_REL, CFG_OLD, CFG_NEW)
    patch_one(CVT_REL, CVT_OLD, CVT_NEW)


if __name__ == "__main__":
    main()
