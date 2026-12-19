#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Post-build check for Apple Silicon. Set FEX_SRC to the matching checkout
with build-ios headers. Call the app's ELF handler using the actual FEX ABI.
This is a macOS host check. It does not run an iOS guest.
"""
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FEX = Path(os.environ.get("FEX_SRC", ROOT / "FEX")).resolve(strict=True)
BRIDGE = (ROOT / "app/Madeira/FEXBridge.mm").read_text()
FRAME_ABI = "#define FEX_BCD_NATIVE_ABI 2612" in (FEX / "FEXCore/include/FEXCore/HLE/SyscallHandler.h").read_text()
INCLUDES = (
    "build-ios/FEXCore/Source", "FEXCore/Source", "Source", "build-ios/Source", "build-ios/generated",
    "FEXCore/Source/IncludePrivate", "FEXCore/include", "build-ios/include", "External/fmt/include",
    "External/xxhash", "FEXHeaderUtils", "CodeEmitter", "External/cephes/include",
    "External/SoftFloat-3e/include", "External/SoftFloat-3e/include/SoftFloat-3e", "External/unordered_dense/include",
)

source = r"""
#include <FEXCore/Config/Config.h>
#include <FEXCore/Core/Context.h>
#include <FEXCore/Core/CoreState.h>
#include <FEXCore/Core/HostFeatures.h>
#include <FEXCore/Core/SignalDelegator.h>
#include <FEXCore/Debug/InternalThreadState.h>
#include <FEXCore/HLE/SyscallHandler.h>
#include <FEXCore/Utils/Allocator.h>
#include <FEXCore/Utils/AllocatorHooks.h>
#include <FEXCore/Utils/LogManager.h>
#include <sys/mman.h>
#include <array>
#include <atomic>
#include <cassert>
#include <csetjmp>
#include <cstdio>
#include <cstring>
#ifdef FEX_BCD_NATIVE_ABI
#include <FEXHeaderUtils/Syscalls.h>
#include <FEXCore/Utils/FileUtils.h>
#include <filesystem>
#include <fstream>
#include <set>
#endif
#include "hello_x86.h"
static void __attribute__((format(printf, 1, 2))) fex_log(const char*, ...) {}

// Exercise the actual embedded image, including cleanup when the stack
// allocation fails. Do not execute guest code on the build Mac.
static int fail_at, calls, live;
static void* count_map(void* dest, size_t length, int prot, int flags, int fd, off_t offset) {
    if (++calls == fail_at) return MAP_FAILED;
    auto* ptr = ::mmap(dest, length, prot, flags, fd, offset);
    assert(ptr != MAP_FAILED);
    ++live;
    return ptr;
}
static int count_unmap(void* ptr, size_t length) {
    assert(live > 0);
    --live;
    int status = ::munmap(ptr, length);
    assert(status == 0);
    return status;
}
#define mmap count_map
#define munmap count_unmap
static std::atomic<bool> running;
static int loadImage(int fail) {
    calls = 0;
    fail_at = fail;
    running = true;
""" + BRIDGE[BRIDGE.index("    struct Elf64_Ehdr {"):BRIDGE.index("    // Create a thread for execution")] + r"""
    assert((stack_addr & 15) == 0 && live == 2);
    for (unsigned i = 0; i < 5; ++i) assert(sp[i] == 0);
    bool entryMatches = false;
    for (int i = 0; i < ehdr->e_phnum; ++i) {
        const auto& seg = segments[i];
        if (seg.p_type != PT_LOAD || !seg.p_filesz) continue;
        auto *dest = reinterpret_cast<const void*>(seg.p_vaddr + load_bias);
        assert(std::memcmp(dest, elf_data + seg.p_offset, seg.p_filesz) == 0);
        auto delta = ehdr->e_entry - seg.p_vaddr;
        if ((seg.p_flags & 1) && delta < seg.p_filesz)
            entryMatches = firstByte == elf_data[seg.p_offset + delta];
    }
    assert(entryMatches);
    ::munmap(stack_mem, GUEST_STACK_SIZE);
    ::munmap(elf_base, total_map_size);
    return 0;
}
#undef mmap
#undef munmap
static void checkImage() {
    assert(loadImage(1) == -1 && !running && calls == 1 && !live);
    assert(loadImage(2) == -1 && !running && calls == 2 && !live);
    --hello_x86_elf_len;
    assert(loadImage(0) == -1 && !running && !calls && !live);
    ++hello_x86_elf_len;
    assert(loadImage(0) == 0 && calls == 2 && !live);
}

""" + BRIDGE[BRIDGE.index("static jmp_buf g_exit_jmp;"):BRIDGE.index("// Minimal SignalDelegator")] + r"""
static iOSSyscallHandler handler;
static FEXCore::Core::CpuStateFrame frame {};

static uint64_t invoke(uint64_t num, uint64_t arg1 = 0, uint64_t arg2 = 0, uint64_t arg3 = 0) {
    using namespace FEXCore::X86State;
    frame.State.rip = 0x1234;
#ifdef FEX_BCD_NATIVE_ABI
    auto& regs = frame.State.gregs;
    regs[REG_RAX] = num;
    regs[REG_RDI] = arg1;
    regs[REG_RSI] = arg2;
    regs[REG_RDX] = arg3;
    handler.HandleSyscall(&frame);
    assert(frame.State.rip == 0x1236);
    assert(regs[REG_RDI] == arg1 && regs[REG_RSI] == arg2 && regs[REG_RDX] == arg3);
    return regs[REG_RAX];
#else
    FEXCore::HLE::SyscallArguments args {{num, arg1, arg2, arg3}};
    auto result = handler.HandleSyscall(&frame, &args);
    assert(frame.State.rip == 0x1234);
    return result;
#endif
}

#ifdef FEX_BCD_NATIVE_ABI
static void checkDarwin(const char* directory) {
    std::array<unsigned char, 16> buf {};
    buf.fill(0xac);
    assert(FHU::Syscalls::getrandom(buf.data() + 1, 8, 0) == 8);
    assert(buf[0] == 0xac && buf[9] == 0xac);
    assert(FHU::Syscalls::getrandom(nullptr, 0, 0) == 0);
    assert(FHU::Syscalls::getrandom(buf.data(), 8, 1) == -1 && errno == EINVAL);

    namespace fs = std::filesystem;
    const fs::path base(directory);
    assert(fs::create_directory(base));
    const auto folder = base / "test";
    fs::create_directories(folder / "nested" / "sub");
    fs::create_directories(base / "sentinel");
    std::ofstream(base / "sentinel" / "keep") << "unchanged";
    std::ofstream(folder / "f") << "test";
    std::ofstream(folder / "nested" / "sub" / "hello") << "x";
    fs::create_directory_symlink(base / "sentinel", folder / "link");
    fs::create_symlink(base / "nowhere", folder / "broken");
    fs::create_directory_symlink(folder, base / "alias");
    static std::set<std::string> entries;
    FEXCore::FileUtils::WalkDirectory(folder.string(), [](std::string_view name, bool dir, const void* data) {
        assert(data == &entries);
        entries.insert(std::string(name) + (dir ? "/" : ""));
    }, &entries);
    assert((entries == std::set<std::string>{"f", "nested/", "link", "broken"}));
    auto remove = [](const fs::path& path) {
        return FEXCore::FileUtils::RecursiveRemoveDirectory(fextl::string(path.c_str()));
    };
    assert(!remove(base / "alias") && fs::exists(folder / "f"));
    assert(!remove(folder / "f") && fs::exists(folder / "f"));
    for (int i = 0; i < 480; ++i) std::ofstream(folder / std::to_string(i)) << i;
    assert(remove(folder) && !fs::exists(folder) && remove(folder));
    assert(fs::file_size(base / "sentinel" / "keep") == 9);
}
#endif

int main(int argc, char** argv) {
    assert(argc == 2);
    checkImage();
    assert(invoke(1, 1, (uintptr_t)"ok", 2) == 2);
    assert(invoke(1, 2, (uintptr_t)"ok", 2) == 2);
    assert(invoke(1, 3, (uintptr_t)"ok", 2) == uint64_t(-1));
    assert(invoke(98765) == uint64_t(-38));
    g_exit_jmp_set = true;
    if (setjmp(g_exit_jmp) == 0) { invoke(60, 34); assert(false); }
    assert(g_exit_code == 34);
    if (setjmp(g_exit_jmp) == 0) { invoke(231, 0); assert(false); }
    assert(g_exit_code == 0 && handler.syscall_count.load() == 6);
    g_exit_jmp_set = false;

""" + BRIDGE[BRIDGE.index("    FEXCore::HostFeatures Features{};"):BRIDGE.index('    fex_log("Creating FEXCore context..."')] + r"""
#ifdef FEX_BCD_NATIVE_ABI
    assert(Features.DCacheSize() == 64 && Features.ProcessFeatures.Is64BitMode);
    assert(Features.ProcessFeatures.HostType == FEXCore::HostFeatures::HostTypeEnum::Linux);
    assert(!Features.SupportsAVX() && !Features.SupportsSVE128() && !Features.SupportsSVE256());
    checkDarwin(argv[1]);
#else
    assert(Features.DCacheLineSize == 64 && Features.ICacheLineSize == 64);
    assert(!Features.SupportsAVX && !Features.SupportsSVE128 && !Features.SupportsSVE256);
#endif
}
"""

if not (FEX / "build-ios/include/FEXCore/Config/ConfigValues.inl").is_file():
    raise SystemExit("Build the matching native FEX libraries first.")
utils = FEX / "FEXCore/Source/Utils"
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    cpp, exe = folder / "bridge.cpp", folder / "bridge"
    cpp.write_text(source)
    files = [cpp, utils / "AllocatorHooks.cpp", utils / "Allocator.cpp",
             utils / "LogManager.cpp", utils / "ForcedAssert.cpp"]
    if FRAME_ABI:
        files.append(utils / "FileUtils.cpp")
    subprocess.run(["xcrun", "--sdk", "macosx", "clang++", "-std=gnu++20", "-DARCHITECTURE_arm64=1",
                    "-DFMT_HEADER_ONLY=1", "-O1", "-Werror=format", "-iquote", str(ROOT / "app/Madeira"), "-Wl,-dead_strip", "-fsanitize=address,undefined",
                    "-fno-sanitize-recover=all", *["-I" + str(FEX / d) for d in INCLUDES],
                    "-o", exe, *files], check=True)
    subprocess.run([exe, folder / "sandbox"], env=dict(os.environ, ASAN_OPTIONS="symbolize=0"), check=True)
print("PASS native FEX ELF bridge", "frame ABI and Darwin utilities" if FRAME_ABI else "argument ABI")
