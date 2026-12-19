#!/usr/bin/env python3
# Copyright 2026 alantangok. This file was taken from https://github.com/willfaust/Madeira (commits abca30a, 9806664, 91e1e57 and facd2cc)
# under GPL-3.0-or-later and modified for BCD in October 2026. See THIRD-PARTY-NOTICES.md.
"""Compile the production paste planner, bounded queue and Unicode driver on a host."""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
app = root / 'app/Madeira'
hardware = (app / 'HardwareInput.swift').read_text()
pure = hardware.split('// MARK: - Pure input mapping', 1)[1].split('// MARK: - Device glue', 1)[0]
swift = r'''
func strokes(_ text: String) -> [PasteStroke] {
    var paste = PasteText(text), result: [PasteStroke] = []
    while let next = paste.next { result.append(next); paste.advance() }
    return result
}
let text = strokes("aA0!_+\\\"\r\n中文😀e\u{301}\r\t\0\u{8}\u{1b}\u{7f}")
assert(text.map(\.scalar) == [97,65,48,33,95,43,92,34,10,0x4e2d,0x6587,0x1f600,101,0x301,10,9])
assert(text.prefix(9).map(\.vk) == [0x41,0x41,0x30,0x31,0xbd,0xbb,0xdc,0xde,0x0d])
assert(text.prefix(8).map(\.shift) == [false,true,false,true,true,true,false,true])
assert(text[9].vk == 0 && text[10].vk == 0 && text[11].vk == 0 && text[13].vk == 0)
assert(PasteText.key(for: "ß") == nil)
assert(strokes("").isEmpty && strokes("\0\u{8}\u{1b}").isEmpty)
assert(strokes(String(repeating: "中A!", count: 10000)).count == 30000)
var requests = PasteQueue()
requests.append("Ab"); requests.advance()
requests.append("中"); requests.append(""); requests.append("Cd")
var repeated: [UInt32] = []
while let stroke = requests.next { repeated.append(stroke.scalar); requests.advance() }
assert(repeated == [98, 0x4e2d, 67, 100]) // rapid taps retain complete requests, in order
requests.append("stale"); requests.cancel(); requests.append("Z")
assert(requests.next?.scalar == 90); requests.advance(); assert(requests.next == nil)
assert(PasteText.interval(milliseconds: nil) == 0.01)
assert(PasteText.interval(milliseconds: "5") == 0.005)
assert(PasteText.interval(milliseconds: "10") == 0.01)
assert(PasteText.interval(milliseconds: "0") == 0.005)
assert(PasteText.interval(milliseconds: "500") == 0.1)
assert(PasteText.interval(milliseconds: "nan") == 0.01)
assert(PasteText.interval(milliseconds: "invalid") == 0.01)
for cmd: Int32 in [0x5b, 0x5c] {
    assert(PasteText.isCommandV(0x56, held: [cmd,0x56]))
    assert(!PasteText.isCommandV(0x56, held: [cmd,0x56,0xa0])) // Cmd-Shift-V stays a guest chord
}
assert(!PasteText.isCommandV(0x56, held: [0xa2,0x56])) // Ctrl-V remains Windows paste
assert(!PasteText.isCommandV(0x56, held: [0x56]))
assert(!PasteText.isCommandV(0x41, held: [0x5b,0x41]))
var held = FocusGate<Int32>()
for key: Int32 in [0x5b,0x56] { held.press(key, focused: true) }
for key in held.physical { held.block(key) }
assert(held.wanted(focused: true).isEmpty)
held.release(0x56); held.release(0x5b)
held.press(0x41, focused: true)
assert(held.wanted(focused: true) == [0x41])
print("PASS: paste text, ASCII symbols/case, CRLF, Chinese, combining marks, emoji, long text, chord and held keys")
'''
bridge = (app / 'Winios/Winios.m').read_text()
queue = bridge[bridge.index('#define WINIOS_RING_SIZE'):bridge.index('static void winios_game_cursor_touch(int x, int y);')]
driver = (root / 'build/win32u-unix/driver_ios.c').read_text()
text_driver = driver[driver.index('static void winios_text_key('):driver.index('/* [winios-tree]')]
drain_input = bridge[bridge.index('static BOOL winios_drain_input(void) {'):bridge.index('BOOL winios_pProcessEvents(DWORD mask) {')]
c = r'''
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stddef.h>
#define INPUT_KEYBOARD 1
#define KEYEVENTF_KEYUP 0x0002
#define MOUSEEVENTF_ABSOLUTE 0x8000   /* build 646: winios_q_push_ev maps absolute mouse events ([ptr-map]) */
#define KEYEVENTF_UNICODE 4
#define VK_SHIFT 0x10
#define VK_CAPITAL 0x14
#define MAPVK_VK_TO_VSC_EX 4
typedef struct { unsigned short wVk, wScan; unsigned int dwFlags, time; unsigned long dwExtraInfo; } KEYBDINPUT;
typedef struct { unsigned int type; KEYBDINPUT ki; } INPUT;
typedef int BOOL;
#define TRUE 1
#define FALSE 0
static _Atomic unsigned long test_ns;
static double CACurrentMediaTime(void) { return atomic_load(&test_ns) / 1000000000.0; }
static INPUT sent[8192];
static int n, caps;
static int NtUserGetKeyState(int vk) { return caps; }
static int NtUserGetKeyboardLayout(int unused) { return 0; }
static unsigned int NtUserMapVirtualKeyEx(int vk, int mode, int layout) { return vk + 1; }
static void ios_foreground_if_none(const char *reason) {}
static int send_hardware_message(void *window, int flags, const INPUT *input, int unused) {
    assert(n < 8192); sent[n++] = *input; return 0;
}
static int server_send_hardware_message(void *window, int flags, const INPUT *input, int unused) {
    return send_hardware_message(window, flags, input, unused);
}
'''+text_driver+queue+r'''
static void winios_drv_post_key(unsigned short vk, unsigned int flags) { winios_text_key(vk, flags); }
static void winios_drv_post_mouse(int x, int y, unsigned int flags, unsigned int data, void *hwnd) {}
'''+drain_input+r'''
static void drain(void) {
    while (g_input_q.tail != g_input_q.head) {
        atomic_fetch_add(&test_ns, 10000000);
        winios_drain_input();
    }
}
static void expect_unit(int at, unsigned int unit) {
    assert(sent[at].ki.wVk == 0 && sent[at].ki.wScan == unit && sent[at].ki.dwFlags == 4);
    assert(sent[at+1].ki.wVk == 0 && sent[at+1].ki.wScan == unit && sent[at+1].ki.dwFlags == 6);
}
static void *consumer(void *unused) {
    for (int i = 0; i < 10000; i++) {
        atomic_fetch_add(&test_ns, 1000000);
        winios_drain_input();
    }
    return NULL;
}
int main(void) {
    assert(winios_try_post_text(0x4e2d, 0, 0, 10)); drain();
    assert(n == 2); expect_unit(0, 0x4e2d);
    n = 0; assert(winios_try_post_text(0x1f600, 0, 0, 10)); drain();
    assert(n == 4); expect_unit(0, 0xd83d); expect_unit(2, 0xde00);
    n = 0; winios_drv_post_text(0xd800, 0, 0); winios_drv_post_text(0x110000, 0, 0); assert(!n);
    assert(winios_try_post_text('A', 'A', 1, 10)); drain();
    assert(n == 4 && sent[0].ki.wVk == VK_SHIFT && sent[0].ki.dwFlags == 0);
    assert(sent[1].ki.wVk == 'A' && sent[1].ki.wScan == 'A'+1 && sent[1].ki.dwFlags == 0);
    assert(sent[2].ki.dwFlags == 2 && sent[3].ki.wVk == VK_SHIFT && sent[3].ki.dwFlags == 2);
    caps = 1; n = 0; winios_drv_post_text('A', 'A', 1); assert(n == 2);
    n = 0; winios_drv_post_text('a', 'A', 0); assert(n == 4); caps = 0;
    n = 0; assert(winios_try_post_text('a', 'A', 0, 10)); winios_cancel_text(); drain(); assert(n == 0);
    for (int i = 0; i < WINIOS_RING_SIZE - 16; i++) assert(winios_try_post_text('a', 'A', 0, 10));
    unsigned int before = g_input_q.head;
    assert(!winios_try_post_text('b', 'B', 0, 10) && g_input_q.head == before);
    winios_q_push_ev(WINIOS_EV_KEY, 0x5b, 0, KEYEVENTF_KEYUP, 0);
    assert(g_input_q.head != before); // queue pressure never steals the reserved release slots
    winios_cancel_text(); drain(); assert(n == 1 && sent[0].ki.wVk == 0x5b && sent[0].ki.dwFlags == 2);
    n = 0;
    assert(winios_try_post_text('b', 'B', 0, 10)); drain(); assert(n == 2 && sent[0].ki.wVk == 'B');
    // Pacing is checked at the consumer as well as the UI producer: a stalled
    // Wine pump must not flush queued letters into the game in one burst.
    for (int interval = 5; interval <= 10; interval += 5) {
        winios_cancel_text(); n = 0;
        assert(winios_try_post_text(0x4e2d, 0, 0, interval));
        assert(winios_try_post_text(0x6587, 0, 0, interval));
        winios_drain_input(); assert(n == 2);
        atomic_fetch_add(&test_ns, (interval - 1) * 1000000);
        winios_drain_input(); assert(n == 2);
        atomic_fetch_add(&test_ns, 1100000);
        winios_drain_input(); assert(n == 4);
    }
    // Concurrent/reentrant event pumps cannot reorder clipboard characters.
    winios_cancel_text(); n = 0;
    for (int i = 0; i < 200; i++) assert(winios_try_post_text(0x400 + i, 0, 0, 5));
    pthread_mutex_lock(&g_input_drain_lock);
    assert(!winios_drain_input() && !n); // returns immediately instead of blocking
    pthread_mutex_unlock(&g_input_drain_lock);
    pthread_t a, b;
    pthread_create(&a, NULL, consumer, NULL); pthread_create(&b, NULL, consumer, NULL);
    pthread_join(a, NULL); pthread_join(b, NULL);
    assert(n == 400);
    for (int i = 0; i < 200; i++) expect_unit(i * 2, 0x400 + i);
    puts("PASS: bounded retry, cancellation, Unicode, ASCII/Caps Lock, actual 5/10ms pacing and concurrent FIFO delivery");
}
'''
with tempfile.TemporaryDirectory(prefix='madeira-paste-') as temp:
    temp = Path(temp)
    (temp / 'main.swift').write_text('import Foundation\n'+pure+swift)
    subprocess.run([os.environ.get('SWIFTC', 'swiftc'), str(temp/'main.swift'), '-o', str(temp/'swift-test')], check=True)
    subprocess.run([str(temp/'swift-test')], check=True)
    (temp/'test.c').write_text(c)
    # build 646: the queue's mouse events pass the pointer map (winios_ptr_map.h, beside Winios.m)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-pthread', '-I', str(root / 'app/Madeira/Winios'), str(temp/'test.c'), '-o', str(temp/'c-test')],
                   check=True)
    subprocess.run([str(temp/'c-test')], check=True)

# Modified by BCD (2026-10-25): what BCD changed in the port. The key bar's Paste button is always there; Command-V is opt-in
# (env.MADEIRA_PASTE_SHORTCUT = 1); everything else in the input paths is as it was.
assert 'if (winios_drain_text(&e) && e.data == atomic_load(&g_text_generation))' in bridge
assert 'if pressed, !isCommand { cancelPaste() }' in hardware
assert 'deferredCommands.removeAll(); cancelPaste() }' in hardware
assert '!(fr is LibraryKeyInput)' in hardware
assert 'guard canPaste, let text = UIPasteboard.general.string' in hardware
library = (app/'Library.swift').read_text()
session = (app/'BCDSession.swift').read_text()
live = (app/'BCDSessionLive.swift').read_text()
content = (app/'ContentView.swift').read_text()
assert '.init(id: "paste", title: "Paste"),\n        .init(id: "esc", title: "Esc")' in session
assert 'if key.id == "paste" { HardwareInput.shared.pasteClipboard(); return }' in live
assert 'HardwareInput.shared.cancelPaste()' in library.split('static func hide() {', 1)[1]
for source in [library, content]:
    handler = source.split('override func paste(_ sender: Any?) {', 1)[1].split('}', 1)[0]
    assert 'HardwareInput.shared.pasteClipboard()' in handler and 'handlesTyping' not in handler
    assert 'command.wantsPriorityOverSystemBehavior = true' in source
    # off by default: no key command, no paste action
    assert 'guard HardwareInput.pasteShortcut else { return super.keyCommands }' in source
    assert 'HardwareInput.pasteShortcut && HardwareInput.shared.canPaste && UIPasteboard.general.hasStrings' in source
assert 'static var pasteShortcut: Bool { getenv("MADEIRA_PASTE_SHORTCUT").map { String(cString: $0) == "1" } ?? false }' in hardware
assert 'if Self.pasteShortcut, pressed, keyboardFocused, isCommand, keys.physical.isSubset(of: [0x5B, 0x5C]) {' in hardware
assert 'if Self.pasteShortcut, pressed, keyboardFocused, PasteText.isCommandV(vk, held: keys.physical) {' in hardware
# the software keyboard's own mapping and the hardware focus rules are untouched
assert 'if ch.isLetter, let up = ch.uppercased().first?.asciiValue' in content and 'PasteText.key(for: ch)' not in content
assert 'if LibraryModel.shared.enabled && LibraryModel.shared.menu { return false }' not in hardware
assert 'return fr !== MetalBackedView.keyboardTarget && fr is UIKeyInput' in hardware
assert 'if HardwareInput.shared.handlesTyping { return }' not in library.split('final class LibraryKeyInput:', 1)[1].split('/// A desktop session', 1)[0]
# the drain: pasted text only is taken one consumer at a time and paced; every other event takes the old path
assert 'if (e.type == WINIOS_EV_TEXT) {' in bridge and 'if (pthread_mutex_trylock(&g_input_drain_lock)) {' in bridge
assert bridge.index('if (e.type == WINIOS_EV_KEY)\n            winios_drv_post_key') > bridge.index('continue;   /* the clipboard')
# no list and no auto-tune rule turns the shortcut on
assert 'MADEIRA_PASTE_SHORTCUT' not in (root/'recommended/recommendations.json').read_text() + (root/'build/tools/autotune_rules.py').read_text()
print('PASS: BCD wiring: the key bar button, the shortcut off by default, focus rules and the software keyboard untouched, text drained apart from other input')
