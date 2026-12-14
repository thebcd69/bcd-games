// SPDX-License-Identifier: GPL-3.0-or-later
// Madeira Converter Exception: see LICENSE-EXCEPTION.md
// Portions derived from emrah1818/Madeira (commits 571b7740 and 1e1cac5c),
// modified by BCD on 2026-12-14 with loopback-only enforcement, dead-thread
// cleanup, and stale-session fast re-handshake.
//
// Built-in WireGuard loopback responder for Built-in StikJIT without LocalDevVPN.
//
// The official App Store WireGuard app configured with a loopback profile
// (BCD-Loopback.conf / SideStore.conf) routes 10.7.0.1/32 into a WireGuard
// tunnel whose peer endpoint is 127.0.0.1:51820. WireGuard cannot reflect
// packets back to the device by itself, so this module acts as that local UDP
// peer strictly on loopback while BCD (or MadeiraJITHelper) runs.
//
// Each decrypted IPv4 packet arriving through the tunnel has its source and
// destination IPv4 addresses swapped (bytes 12..16 <-> 16..20, which preserves
// IPv4 and TCP/UDP checksums because one's-complement addition is commutative)
// and is encapsulated straight back to the WireGuard app on 127.0.0.1, allowing
// connections to 10.7.0.1:62078 to reach this device's own lockdownd.
//
// The static X25519 keys match the standard published Loopback / SideStore.conf
// profile:
//   peer private -> public `kHDoekeYhBvfW9a9UQ+UCmpbG423eejTjcjW+DT+JF0=`
//   client public `ow01dGyrgRSrjln9bGb6fx0FwY5XKSVMTaoKQ2GDSkM=`
// Traffic is restricted strictly to loopback (127.0.0.1) and never leaves the
// device.

use std::ffi::CStr;
use std::net::{SocketAddr, SocketAddrV4, UdpSocket};
use std::os::raw::{c_char, c_int};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use base64::Engine;
use base64::engine::general_purpose::STANDARD;
use boringtun::noise::{Tunn, TunnResult};
use boringtun::x25519::{PublicKey, StaticSecret};

const PEER_PRIVATE: &str = "UI+sCDEketXDq6vOAidLe0mYiHogMh1TA2zg3CqlxEA=";
const CLIENT_PUBLIC: &str = "ow01dGyrgRSrjln9bGb6fx0FwY5XKSVMTaoKQ2GDSkM=";
const STALE_HANDSHAKE_COOLDOWN: Duration = Duration::from_secs(2);

struct Running {
    stop: Arc<AtomicBool>,
    /// Cleared when the thread exits on its own (e.g., socket invalidated in background).
    alive: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

static RUNNING: Mutex<Option<Running>> = Mutex::new(None);

/// The WireGuard app's last loopback socket, handed off to MadeiraJITHelper so
/// the helper can immediately initiate a handshake without waiting 15 s.
static LAST_PEER: Mutex<Option<SocketAddr>> = Mutex::new(None);

fn key32(text: &str) -> Option<[u8; 32]> {
    let bytes = STANDARD.decode(text).ok()?;
    <[u8; 32]>::try_from(bytes.as_slice()).ok()
}

fn send(socket: &UdpSocket, bytes: &[u8], to: SocketAddr) {
    if !to.ip().is_loopback() {
        return;
    }
    if let Err(e) = socket.send_to(bytes, to) {
        eprintln!("[jit-wg] send failed: {e}");
    }
}

fn serve(
    socket: UdpSocket,
    stop: Arc<AtomicBool>,
    alive: Arc<AtomicBool>,
    mut tunnel: Tunn,
    initiate: Option<SocketAddr>,
) {
    let mut failures = 0u32;
    let mut inbound = [0u8; 2048];
    let mut plain = [0u8; 2176];
    let mut outbound = [0u8; 2176];
    let mut packets: u64 = 0;
    let mut peer: Option<SocketAddr> = initiate;
    let mut last_rehandshake: Option<Instant> = None;

    // On handoff from the main app to MadeiraJITHelper, initiate a fresh Noise
    // handshake right away so the WireGuard app does not wait up to 15 s for its
    // dead-peer timer to expire.
    if let Some(to) = initiate {
        if to.ip().is_loopback() {
            if let TunnResult::WriteToNetwork(b) = tunnel.format_handshake_initiation(&mut outbound, true) {
                send(&socket, b, to);
                last_rehandshake = Some(Instant::now());
                eprintln!("[jit-wg] handshake sent to {to}");
            }
        }
    }

    while !stop.load(Ordering::Relaxed) {
        let (size, from) = match socket.recv_from(&mut inbound) {
            Ok(got) => got,
            Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {
                if let (Some(to), TunnResult::WriteToNetwork(b)) = (peer, tunnel.update_timers(&mut outbound)) {
                    send(&socket, b, to);
                }
                continue;
            }
            Err(e) => {
                failures += 1;
                eprintln!("[jit-wg] receive failed: {e}");
                if failures >= 20 {
                    break;
                }
                std::thread::sleep(Duration::from_millis(50));
                continue;
            }
        };
        failures = 0;
        if !from.ip().is_loopback() {
            continue;
        }
        if peer != Some(from) {
            *LAST_PEER.lock().unwrap_or_else(|e| e.into_inner()) = Some(from);
        }
        peer = Some(from);

        match tunnel.decapsulate(Some(from.ip()), &inbound[..size], &mut plain) {
            TunnResult::WriteToNetwork(b) => {
                send(&socket, b, from);
                loop {
                    match tunnel.decapsulate(Some(from.ip()), &[], &mut plain) {
                        TunnResult::WriteToNetwork(b) => send(&socket, b, from),
                        _ => break,
                    }
                }
            }
            TunnResult::WriteToTunnelV4(packet, _) => {
                if packet.len() >= 20 {
                    for i in 0..4 {
                        packet.swap(12 + i, 16 + i);
                    }
                    if let TunnResult::WriteToNetwork(b) = tunnel.encapsulate(packet, &mut outbound) {
                        send(&socket, b, from);
                    }
                    packets += 1;
                    if packets == 1 {
                        eprintln!("[jit-wg] first packet reflected for {from}");
                    }
                }
            }
            TunnResult::WriteToTunnelV6(..) => {}
            TunnResult::Done => {}
            TunnResult::Err(e) => {
                eprintln!("[jit-wg] decapsulate: {e:?}");
                // If the WireGuard app is still sending transport data (type 4) on a
                // stale session from an earlier app or helper run, initiate a fresh
                // handshake immediately instead of waiting for WireGuard's 15 s timeout.
                let is_transport = size >= 4 && inbound[0] == 4;
                let cooled_down = last_rehandshake.is_none_or(|t| t.elapsed() >= STALE_HANDSHAKE_COOLDOWN);
                if is_transport && cooled_down {
                    if let TunnResult::WriteToNetwork(b) = tunnel.format_handshake_initiation(&mut outbound, true) {
                        send(&socket, b, from);
                        last_rehandshake = Some(Instant::now());
                        eprintln!("[jit-wg] stale session detected; handshake sent to {from}");
                    }
                }
            }
        }
    }
    alive.store(false, Ordering::Relaxed);
    eprintln!("[jit-wg] stopped after {packets} packets");
}

/// Starts the loopback peer on `bind` ("127.0.0.1:51820").
/// Returns 0 when running (or already running and alive), -1 for invalid or
/// non-loopback address, -2 for bad key, -3 when the port is already bound by
/// another process, -4 when the responder thread could not spawn.
///
/// # Safety
/// `bind` must be a valid NUL-terminated UTF-8 string (or NULL, returning -1).
#[unsafe(no_mangle)]
pub unsafe extern "C" fn madeira_wg_loopback_start(bind: *const c_char) -> c_int {
    unsafe { start(bind, None) }
}

/// As `madeira_wg_loopback_start`, and immediately sends a WireGuard handshake
/// initiation to `peer` ("127.0.0.1:port" from `madeira_wg_loopback_peer`);
/// NULL, empty, or non-loopback `peer` starts passively without initiating.
///
/// # Safety
/// `bind` and `peer` must be NULL or valid NUL-terminated UTF-8 strings.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn madeira_wg_loopback_start_to(bind: *const c_char, peer: *const c_char) -> c_int {
    let initiate = if peer.is_null() {
        None
    } else {
        (unsafe { CStr::from_ptr(peer) })
            .to_str()
            .ok()
            .and_then(|t| t.parse::<SocketAddr>().ok())
            .filter(|a| a.ip().is_loopback())
    };
    unsafe { start(bind, initiate) }
}

/// Writes the WireGuard app's last seen loopback socket ("127.0.0.1:port",
/// NUL-terminated) into `buf`. Returns its byte length (excluding NUL), or -1
/// when none has been seen or `buf` is NULL / too small.
///
/// # Safety
/// `buf` must be writable for at least `len` bytes, or NULL.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn madeira_wg_loopback_peer(buf: *mut c_char, len: usize) -> c_int {
    let Some(peer) = *LAST_PEER.lock().unwrap_or_else(|e| e.into_inner()) else {
        return -1;
    };
    let text = peer.to_string();
    if buf.is_null() || text.len() + 1 > len {
        return -1;
    }
    unsafe {
        std::ptr::copy_nonoverlapping(text.as_ptr(), buf as *mut u8, text.len());
        *buf.add(text.len()) = 0;
    }
    text.len() as c_int
}

unsafe fn start(bind: *const c_char, initiate: Option<SocketAddr>) -> c_int {
    let mut running = RUNNING.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(existing) = running.as_ref() {
        if existing.alive.load(Ordering::Relaxed) {
            return 0;
        }
        if let Some(mut dead) = running.take() {
            dead.stop.store(true, Ordering::Relaxed);
            if let Some(t) = dead.thread.take() {
                let _ = t.join();
            }
        }
    }
    if bind.is_null() {
        return -1;
    }
    let Ok(text) = (unsafe { CStr::from_ptr(bind) }).to_str() else {
        return -1;
    };
    let Ok(addr) = text.parse::<SocketAddrV4>() else {
        return -1;
    };
    if !addr.ip().is_loopback() {
        return -1;
    }
    let (Some(private), Some(client)) = (key32(PEER_PRIVATE), key32(CLIENT_PUBLIC)) else {
        return -2;
    };
    let socket = match UdpSocket::bind(addr) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("[jit-wg] bind {addr} failed: {e}");
            return -3;
        }
    };
    let _ = socket.set_read_timeout(Some(Duration::from_millis(100)));
    let tunnel = Tunn::new(StaticSecret::from(private), PublicKey::from(client), None, None, 0, None);
    let stop = Arc::new(AtomicBool::new(false));
    let flag = stop.clone();
    let alive = Arc::new(AtomicBool::new(true));
    let alive_flag = alive.clone();
    let thread = match std::thread::Builder::new()
        .name("madeira-wg-loopback".into())
        .spawn(move || serve(socket, flag, alive_flag, tunnel, initiate))
    {
        Ok(t) => t,
        Err(_) => return -4,
    };
    eprintln!("[jit-wg] answering the WireGuard Loopback profile on {addr}");
    *running = Some(Running {
        stop,
        alive,
        thread: Some(thread),
    });
    0
}

/// Stops the loopback peer synchronously and releases its UDP socket; returns
/// 0 if it was running, -1 if it was not.
#[unsafe(no_mangle)]
pub extern "C" fn madeira_wg_loopback_stop() -> c_int {
    let taken = RUNNING.lock().unwrap_or_else(|e| e.into_inner()).take();
    *LAST_PEER.lock().unwrap_or_else(|e| e.into_inner()) = None;
    match taken {
        Some(mut r) => {
            r.stop.store(true, Ordering::Relaxed);
            if let Some(t) = r.thread.take() {
                let _ = t.join();
            }
            0
        }
        None => -1,
    }
}

/// 1 while the loopback peer runs and its socket is alive; 0 otherwise.
#[unsafe(no_mangle)]
pub extern "C" fn madeira_wg_loopback_running() -> c_int {
    RUNNING
        .lock()
        .map(|r| r.as_ref().is_some_and(|r| r.alive.load(Ordering::Relaxed)) as c_int)
        .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ffi::CString;
    use std::sync::Mutex as StdMutex;

    // Global RUNNING/LAST_PEER state is shared across tests in this crate.
    static TEST_LOCK: StdMutex<()> = StdMutex::new(());

    fn free_udp_port() -> u16 {
        UdpSocket::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
    }

    fn make_client() -> Tunn {
        let client_private = key32("AIIeeUDvk3NeAFJ9BWCQvPJize/9WZibMnGJ/0rt5k4=").unwrap();
        let peer_public = key32("kHDoekeYhBvfW9a9UQ+UCmpbG423eejTjcjW+DT+JF0=").unwrap();
        Tunn::new(StaticSecret::from(client_private), PublicKey::from(peer_public), None, None, 1, None)
    }

    fn sample_ipv4_syn() -> Vec<u8> {
        let mut ip = vec![0u8; 40];
        ip[0] = 0x45;
        ip[3] = 40;
        ip[8] = 64;
        ip[9] = 6;
        ip[12..16].copy_from_slice(&[10, 7, 0, 10]);
        ip[16..20].copy_from_slice(&[10, 7, 0, 1]);
        ip[22..24].copy_from_slice(&62078u16.to_be_bytes());
        ip
    }

    fn drive_until_reflected(client: &mut Tunn, sock: &UdpSocket, ip: &[u8]) -> Option<Vec<u8>> {
        let mut out = [0u8; 2176];
        let mut inb = [0u8; 2176];
        let mut got = [0u8; 2048];
        if let TunnResult::WriteToNetwork(b) = client.encapsulate(ip, &mut out) {
            sock.send(b).unwrap();
        }
        for _ in 0..12 {
            let n = match sock.recv(&mut got) {
                Ok(n) => n,
                Err(_) => break,
            };
            match client.decapsulate(None, &got[..n], &mut inb) {
                TunnResult::WriteToNetwork(b) => {
                    sock.send(b).unwrap();
                    loop {
                        match client.decapsulate(None, &[], &mut inb) {
                            TunnResult::WriteToNetwork(b) => {
                                sock.send(b).unwrap();
                            }
                            _ => break,
                        }
                    }
                }
                TunnResult::WriteToTunnelV4(p, _) => return Some(p.to_vec()),
                _ => {}
            }
        }
        None
    }

    #[test]
    fn rejects_non_loopback_and_reports_busy_port() {
        let _guard = TEST_LOCK.lock().unwrap();
        madeira_wg_loopback_stop();

        let bad = CString::new("0.0.0.0:51820").unwrap();
        assert_eq!(unsafe { madeira_wg_loopback_start(bad.as_ptr()) }, -1);
        let lan = CString::new("192.168.1.5:51820").unwrap();
        assert_eq!(unsafe { madeira_wg_loopback_start(lan.as_ptr()) }, -1);
        assert_eq!(unsafe { madeira_wg_loopback_start(std::ptr::null()) }, -1);
        assert_eq!(madeira_wg_loopback_running(), 0);

        // Busy port returns -3 cleanly.
        let holder = UdpSocket::bind("127.0.0.1:0").unwrap();
        let busy_bind = CString::new(holder.local_addr().unwrap().to_string()).unwrap();
        assert_eq!(unsafe { madeira_wg_loopback_start(busy_bind.as_ptr()) }, -3);
        assert_eq!(madeira_wg_loopback_running(), 0);
        drop(holder);
    }

    #[test]
    fn reflects_packet_hands_off_and_recovers_stale_session() {
        let _guard = TEST_LOCK.lock().unwrap();
        madeira_wg_loopback_stop();

        let port = free_udp_port();
        let bind_str = format!("127.0.0.1:{port}");
        let bind = CString::new(bind_str.clone()).unwrap();
        assert_eq!(unsafe { madeira_wg_loopback_start(bind.as_ptr()) }, 0);
        assert_eq!(madeira_wg_loopback_running(), 1);

        let mut client = make_client();
        let sock = UdpSocket::bind("127.0.0.1:0").unwrap();
        sock.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
        sock.connect(&bind_str).unwrap();
        let ip = sample_ipv4_syn();

        let p = drive_until_reflected(&mut client, &sock, &ip).expect("initial packet reflected");
        assert_eq!(&p[12..16], &[10, 7, 0, 1]);
        assert_eq!(&p[16..20], &[10, 7, 0, 10]);

        // Handoff to a new responder (as main app -> MadeiraJITHelper): initiates handshake directly.
        let mut name = [0 as c_char; 64];
        let n = unsafe { madeira_wg_loopback_peer(name.as_mut_ptr(), name.len()) };
        assert!(n > 0);
        let seen = unsafe { CStr::from_ptr(name.as_ptr()) }.to_str().unwrap().to_string();
        assert_eq!(seen, sock.local_addr().unwrap().to_string());

        assert_eq!(madeira_wg_loopback_stop(), 0);
        assert_eq!(madeira_wg_loopback_running(), 0);

        let peer_name = CString::new(seen).unwrap();
        assert_eq!(unsafe { madeira_wg_loopback_start_to(bind.as_ptr(), peer_name.as_ptr()) }, 0);

        let mut inb = [0u8; 2176];
        let mut got = [0u8; 2048];
        let n = sock.recv(&mut got).expect("handshake from handed-off responder");
        match client.decapsulate(None, &got[..n], &mut inb) {
            TunnResult::WriteToNetwork(b) => {
                sock.send(b).unwrap();
            }
            other => panic!("unexpected {:?}", std::mem::discriminant(&other)),
        }
        loop {
            match client.decapsulate(None, &[], &mut inb) {
                TunnResult::WriteToNetwork(b) => {
                    sock.send(b).unwrap();
                }
                _ => break,
            }
        }
        let n = sock.recv(&mut got).expect("keepalive confirming handed-off session");
        let _ = client.decapsulate(None, &got[..n], &mut inb);

        let p = drive_until_reflected(&mut client, &sock, &ip).expect("packet reflected after handoff");
        assert_eq!(&p[12..16], &[10, 7, 0, 1]);
        assert_eq!(&p[16..20], &[10, 7, 0, 10]);

        // Stale-session recovery without peer hint (e.g., app restarted while WireGuard kept old keys):
        // client encrypts on the old session -> new passive responder sees invalid transport packet
        // and immediately sends a handshake initiation back to the client!
        assert_eq!(madeira_wg_loopback_stop(), 0);
        assert_eq!(unsafe { madeira_wg_loopback_start(bind.as_ptr()) }, 0);

        let mut out = [0u8; 2176];
        if let TunnResult::WriteToNetwork(b) = client.encapsulate(&ip, &mut out) {
            sock.send(b).unwrap();
        }
        let n = sock.recv(&mut got).expect("responder initiated fresh handshake on stale transport packet");
        match client.decapsulate(None, &got[..n], &mut inb) {
            TunnResult::WriteToNetwork(b) => {
                sock.send(b).unwrap();
            }
            other => panic!("unexpected stale-recovery response {:?}", std::mem::discriminant(&other)),
        }
        loop {
            match client.decapsulate(None, &[], &mut inb) {
                TunnResult::WriteToNetwork(b) => {
                    sock.send(b).unwrap();
                }
                _ => break,
            }
        }
        let n = sock.recv(&mut got).expect("keepalive after stale-session recovery");
        let _ = client.decapsulate(None, &got[..n], &mut inb);

        let p = drive_until_reflected(&mut client, &sock, &ip).expect("packet reflected after stale-session recovery");
        assert_eq!(&p[12..16], &[10, 7, 0, 1]);
        assert_eq!(&p[16..20], &[10, 7, 0, 10]);

        assert_eq!(madeira_wg_loopback_stop(), 0);
    }
}
