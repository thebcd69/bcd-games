// Portions copyright 2026 Paulo Eduardo Correa (pauloec): the native iPhone Duo interface (Liquid Glass, system tabs, controller navigation, Windows desktop on Home), from thebcd69/bcd-games pull request #43; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// WineServerBridge.h - Run Wine's wineserver as a thread on iOS
#pragma once

#ifdef __cplusplus
extern "C" {
#endif

// Start the wineserver on a background thread.
// prefix_path: absolute path to the Wine prefix directory (e.g. app's Documents/wine)
// Returns 0 on success, -1 on failure.
int wineserver_start(const char *prefix_path);

// Check if wineserver is running
int wineserver_is_running(void);
// madeira-bcd (round 624): the message of the fatal error that ended the server thread ("" when none did).
const char *wineserver_fatal_message(void);
/* 1 once the server has finished starting up (registry loaded), just before
 * its main loop: the point from which Wine may start. */
int wineserver_is_ready(void);

// Confirmed desktop Quit: request guest termination on the server thread.
// Stops Windows only; call wineserver_stop off the main queue to await completion.
int wineserver_request_desktop_shutdown(void);

// Stop the wineserver (signals the thread to exit)
void wineserver_stop(void);

// iOS socketpair bypass: inject a pre-connected client fd into the wineserver.
// Called from the app bridge after socketpair() — the wineserver event loop
// picks this up and calls create_process/create_thread on it.
void wineserver_inject_client_fd(int fd);

// Suppress os_log output from wineserver (file logging continues).
// Prevents os_log buffer contention from blocking the main thread.
extern volatile int ws_log_quiet;
static inline void bcd_wine_set_ws_log_quiet(int value) { ws_log_quiet = value; }

#ifdef __cplusplus
}
#endif
