#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the ordinary graphics pipeline guard against the pinned source."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
NAME = "patch-dxmt-d11-graphics-pso-failed.py"
SOURCE = Path("src/d3d11/d3d11_context_impl.cpp")
HEADER = Path("src/dxmt/dxmt_context.hpp")
MARKER = "[graphics-pso-skip] "
DRAWS = (
    "Draw", "DrawIndexed", "DrawInstanced", "DrawIndexedInstanced",
    "DrawIndexedInstancedIndirect", "DrawInstancedIndirect",
)


def function(source, name):
    start = source.index(f"\n  {name}(")
    return source[start:source.index("\n  }\n", start)]


def run_patch(directory):
    return subprocess.run(
        [sys.executable, ROOT / "tools" / NAME], cwd=directory,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )


def main():
    workflow = (ROOT / ".github/workflows/build-ipa.yml").read_text()
    builder = (ROOT / "tools/build-d3d11-dll.sh").read_text()
    assert workflow.index(NAME) < workflow.index("key=i386-farm-")
    assert f'"{NAME}" "{MARKER}"' in builder
    assert any(MARKER in line for line in workflow.splitlines()
               if 'for m in "[copy-structure-count]' in line)

    pinned = Path(os.environ.get("DXMT_SRC_DIR", ROOT / "dxmt"))
    if not (pinned / SOURCE).is_file():
        print(f"SKIP source checks: no DXMT source at {pinned}")
        return
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        files = {}
        originals = {}
        for path in (HEADER, SOURCE):
            # The workflow can already have edited its checkout. Test the pin.
            originals[path] = subprocess.check_output(
                ["git", "-C", pinned, "show", f"HEAD:{path}"], text=True,
            )
            files[path] = directory / "dxmt" / path
            files[path].parent.mkdir(parents=True, exist_ok=True)
            files[path].write_text(originals[path])
        first = run_patch(directory)
        assert first.returncode == 0, first.stdout
        source = files[SOURCE].read_text()
        header = files[HEADER].read_text()
        again = run_patch(directory)
        assert again.returncode == 0 and "already applied" in again.stdout, again.stdout
        assert source == files[SOURCE].read_text() and header == files[HEADER].read_text()
        assert "bool ordinary_pso_failed = false;" in header
        for name in DRAWS:
            draw = function(source, name)
            guard = draw.index("if (enc.ordinary_pso_failed)")
            assert guard < draw.index("enc.bumpVisibilityResultOffset()"), name
            assert guard < draw.index("enc.encodeRenderCommand"), name
            if name.endswith("Indirect"):
                assert guard < draw.index("enc.access<true>"), name
        selected = function(source, "FinalizeCurrentRenderPipeline")
        assert selected.index("GetPipeline(&GraphicsPipeline)") < selected.index(
            "enc.ordinary_pso_failed = !GraphicsPipeline.PipelineState;"
        ) < selected.index("if (enc.ordinary_pso_failed)") < selected.index("WMTRenderCommandSetPSO")
        assert MARKER in selected and "(count & 0x3ff) == 0" in selected
        for name in ("Dispatch", "DispatchIndirect", "DrawAuto", "FinalizeGeometryRenderPipeline",
                     "FinalizeTessellationRenderPipeline"):
            assert function(source, name) == function(originals[SOURCE], name), name
        files[SOURCE].write_text(originals[SOURCE])
        partial = run_patch(directory)
        assert partial.returncode != 0 and "partially applied" in partial.stdout, partial.stdout
        assert files[SOURCE].read_text() == originals[SOURCE] and files[HEADER].read_text() == header
    print("PASS: six DXMT ordinary draws, bind order, unrelated paths, repeat application and partial-state rejection")


if __name__ == "__main__":
    main()
