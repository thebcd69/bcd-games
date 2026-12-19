# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
cmake_minimum_required(VERSION 3.20)
project(BCDShaderRoundtrip LANGUAGES C CXX OBJCXX)
find_package(LLVM 15 REQUIRED CONFIG NO_DEFAULT_PATH)

get_filename_component(ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
get_filename_component(OUT "${PACK_OBJECT}" DIRECTORY)
set(R "${ROOT}/madeira-d3d12")
set(DXMT "${ROOT}/dxmt")
set(AIR "${DXMT}/src/airconv")

# The shared service also references Direct3D shader model 5. Link the real
# parser and compiler alongside the DXIL rewriter, even for a DXIL-only test.
add_executable(ir_roundtrip "${PACK_OBJECT}"
    "${R}/tests/native/ir_roundtrip.mm" "${R}/src/unix/madeira_ir_unix.mm"
    "${R}/src/unix/madeira_sm5_ia.cpp" "${R}/src/unix/madeira_ags.cpp"
    "${DXMT}/libs/DXBCParser/BlobContainer.cpp"
    "${DXMT}/libs/DXBCParser/DXBCUtils.cpp"
    "${DXMT}/libs/DXBCParser/ShaderBinary.cpp")
foreach(file IN ITEMS airconv_context air_type air_signature air_operations
        dxbc_converter dxbc_converter_gs dxbc_converter_ts dxbc_converter_basicblock
        dxbc_converter_cfg dxbc_instructions dxbc_signature metallib_writer
        nt/air_builder nt/dxbc_converter_base transforms/lower_16bit_texread)
    target_sources(ir_roundtrip PRIVATE "${AIR}/${file}.cpp")
    set_source_files_properties("${AIR}/${file}.cpp" PROPERTIES COMPILE_OPTIONS -fno-exceptions)
endforeach()
set_target_properties(ir_roundtrip PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${OUT}"
    CXX_STANDARD 20 OBJCXX_STANDARD 20 CXX_STANDARD_REQUIRED ON OBJCXX_STANDARD_REQUIRED ON)
target_include_directories(ir_roundtrip PRIVATE "${R}/src" "${R}/tests/windows"
    "${MSC_INCLUDE}" "${AIR}" "${OUT}")
target_include_directories(ir_roundtrip SYSTEM PRIVATE ${LLVM_INCLUDE_DIRS}
    "${DXMT}/libs" "${DXMT}/include" "${DXMT}/include/native/directx" "${DXMT}/include/native/windows")
target_compile_options(ir_roundtrip PRIVATE -O1 -fno-rtti "$<$<COMPILE_LANGUAGE:OBJCXX>:-fobjc-arc>")
target_compile_definitions(ir_roundtrip PRIVATE MADEIRA_IR_HOST_TEST)
# LLVM 15 exports LLVMBitWriter as a transitive dependency of LLVMPasses.
target_link_libraries(ir_roundtrip PRIVATE LLVMPasses "-framework Foundation")
