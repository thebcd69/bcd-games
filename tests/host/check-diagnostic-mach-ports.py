#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exercise the diagnostic snapshots with Mach send-right reference counts."""
import platform
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
sig = (root / "build/ntdll-unix/signal_arm64_ios.c").read_text()
server = (root / "build/ntdll-unix/server_ios.c").read_text()


def cut(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


snapshots = cut(sig, "#define IOS_PROF_BUCKETS", "void ios_dump_all_thread_stacks(void)\n{")
dump = sig[sig.index("void ios_dump_all_thread_stacks(void)\n{"):]
assert (snapshots + dump).count("thread_t self = pthread_mach_thread_np( pthread_self() );") == 3
assert "mach_port_deallocate(mach_task_self(), self);" not in dump
assert snapshots.count("if (th[i] == self) goto next_thread;") == 2
assert "if (mach_port_mod_refs( mach_task_self(), tl[k], MACH_PORT_RIGHT_SEND, 1 ) == KERN_SUCCESS)" in server
replace = cut(server, "                            if (best != MACH_PORT_NULL) {", "                            vm_deallocate(mach_task_self(), (vm_address_t)tlist,")
assert "prof_held != best" not in replace
retain = cut(server, "                if (mach_port_mod_refs( mach_task_self(), tl[k], MACH_PORT_RIGHT_SEND", "\n            }\n            thread_resume( tl[k] );")

if platform.system() != "Darwin" or platform.machine() != "arm64":
    print("PASS: diagnostic port ownership source checks. Real Mach counts require Apple Silicon.")
    raise SystemExit

# Actual task_threads and actual reference counts. Force the error exits before
# reading another thread's registers, then exercise repeated selections of self.
src = r"""
#include <assert.h>
#include <dlfcn.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
static atomic_int stop;
static void *worker(void *ignored) { while (!atomic_load(&stop)) usleep(1000); return NULL; }
static int fail;
static kern_return_t sample_threads(task_t task, thread_act_array_t *array, mach_msg_type_number_t *count) {
    return fail ? KERN_FAILURE : task_threads(task, array, count);
}
#define task_threads sample_threads
#define thread_get_state(...) KERN_FAILURE
#define ios_guest_modmap_build(...) ((void)0)
#define ios_guest_module_for(...) NULL
#define ios_wait_api_name(...) "probe"
uint64_t ios_native_rip_from_hostpc(uint64_t a, uint64_t b, const char **p) {return 0;}
#define usleep(...) ((void)0)
""" + snapshots + cut(dump, "void ios_dump_all_thread_stacks", '    fprintf(stderr, "[thread-stacks]') + r"""
    assert(0 && "expected enumeration failure");
}
static mach_port_urefs_t refs(mach_port_t p) {
    mach_port_urefs_t value;
    assert(mach_port_get_refs(mach_task_self(), p, MACH_PORT_RIGHT_SEND, &value) == KERN_SUCCESS);
    return value;
}
int main(void) {
    pthread_t thread;
    assert(!pthread_create(&thread, NULL, worker, NULL));
    mach_port_t self = pthread_mach_thread_np(pthread_self()), other = pthread_mach_thread_np(thread);
    unsigned before = refs(self), other_before = refs(other);
    for (fail = 0; fail < 2; fail++) {
        ios_cpu_profile("rights", 800);
        ios_wait_chain_snapshot("rights");
        if (fail) ios_dump_all_thread_stacks();
        assert(refs(self) == before && refs(other) == other_before);
    }
    mach_port_t prof_held = MACH_PORT_NULL, prof_thread = MACH_PORT_NULL;
    int best_cpu = 1, prof_cpu = 0;
    for (int i = 0; i < 100; i++) {
        mach_port_t best = i < 50 ? self : other;
        assert(mach_port_mod_refs(mach_task_self(), best, MACH_PORT_RIGHT_SEND, 1) == KERN_SUCCESS);
""" + replace + r"""
        assert(prof_thread == best && prof_cpu == best_cpu);
        assert(refs(self) == before + (best == self));
        assert(refs(other) == other_before + (best == other));
    }
    mach_port_deallocate(mach_task_self(), prof_held);
    assert(refs(self) == before && refs(other) == other_before);
    /* Force a failed retain before a real successful Mach retain. */
#define mach_port_mod_refs(task, name, kind, n) ((name) ? mach_port_mod_refs(task, name, kind, n) : KERN_FAILURE)
    thread_t tl[2] = {MACH_PORT_NULL, self}, tg[1] = {0};
    unsigned k, ntg = 0, rp_teb = 0, teb_k = 42, tg_teb[1] = {0};
    for (k = 0; k < 2; k++) {
""" + retain + r"""
        assert(ntg == k && rp_teb == k * teb_k);
    }
    assert(tg[0] == self && tg_teb[0] == teb_k && refs(self) == before + 1);
    mach_port_deallocate(mach_task_self(), tg[0]);
    assert(refs(self) == before);
    atomic_store(&stop, 1);
    assert(!pthread_join(thread, NULL));
}
"""
with tempfile.TemporaryDirectory() as tmp:
    test = Path(tmp) / "test"
    subprocess.run(["cc", "-std=gnu11", "-O1", "-x", "c", "-", "-o", test], input=src, text=True, check=True)
    subprocess.run([test], check=True)
print("PASS: diagnostic Mach rights balance for skips, failures and repeated selections")
