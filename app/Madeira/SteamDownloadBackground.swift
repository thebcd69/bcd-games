// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 125hz
// Madeira Converter Exception: see LICENSE-EXCEPTION.md
// Portions copyright 2026 ft7t8drgwf-wq: code taken from https://github.com/willfaust/Madeira (pull request #498)
// under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Modified by BCD (thebcd69), 2026-12-03: queue handoff, progress replay and signing diagnostics.

import UIKit
import BackgroundTasks
import UserNotifications

// Steam downloads keep going when Madeira leaves the foreground
// (docs/STEAM_LIBRARY.md, "Downloads in the background").
//
// iOS 26 and later: a BGContinuedProcessingTask, submitted when a download
// starts, lets Madeira keep running in the background for the whole queue; iOS
// shows its own progress UI for it (title, game, percentage, a cancel control),
// fed from the downloader's byte counts. Its identifier is
// "<bundle id>.download.queue", permitted by the `$(PRODUCT_BUNDLE_IDENTIFIER).download.*`
// entry of BGTaskSchedulerPermittedIdentifiers in Info.plist.
//
// Earlier iOS, or when iOS refuses the request (for example a re-signed bundle
// whose identifier no longer matches the permitted one): the download keeps
// going while BCD keeps itself running (BackgroundRun.swift, bcd.cfg
// background-download minutes; madeira-bcd: 0 = off, the default), else for the
// usual short background grace period; then it pauses cleanly (every finished
// chunk is journaled) and continues when Madeira is active again. A local
// notification says so, and reports a download that finished or failed while
// Madeira was in the background; the permission is asked for when the first
// download starts.
//
// `env.MADEIRA_BACKGROUND_DOWNLOADS = 0`: no continued-processing task (the
// grace period and the clean pause remain). `env.MADEIRA_DOWNLOAD_NOTIFICATIONS
// = 0`: no notifications and no permission request.
// Log tag: [bg-download] (counts and states only).
@MainActor final class SteamDownloadBackground {
    static let shared = SteamDownloadBackground()
    /// On iOS 26 and later, Steam downloads continue in the background as a continued-processing task that iOS shows with its progress. 0: only the short grace period, then a clean pause until Madeira is active again.
    static var continuedEnabled: Bool { SteamSignIn.flag("MADEIRA_BACKGROUND_DOWNLOADS", default: true) }
    /// Local notifications when a Steam download finishes, fails or pauses while Madeira is in the background (permission asked at the first download). 0: none, and no permission request.
    static var notificationsEnabled: Bool { SteamSignIn.flag("MADEIRA_DOWNLOAD_NOTIFICATIONS", default: true) }

    private weak var library: SteamOwnedLibrary?
    private var graceTask: BackgroundRun.Token?   // BackgroundRun.swift
    private var continued: AnyObject?            // BGContinuedProcessingTask (iOS 26+)
    private var continuedPending = false
    private var registered: String?
    private var observing = false
    private var askedNotifications = false
    private var logged = 0
    private var currentName = ""
    private var latestProgress: SteamDownloadProgress?

    private func log(_ line: String) {
        guard logged < 48 else { return }
        logged += 1
        SteamLog.event("[bg-download] " + line)
    }

    private var isBackground: Bool { UIApplication.shared.applicationState != .active }

    /// iOS requires the installed bundle to own both the declaration and the submitted task.
    private var taskIdentifier: String? {
        guard let bundleID = Bundle.main.bundleIdentifier else { return nil }
        let permitted = Bundle.main.object(forInfoDictionaryKey: "BGTaskSchedulerPermittedIdentifiers") as? [String] ?? []
        let identifier = bundleID + ".download.queue"
        guard permitted.contains(bundleID + ".download.*") || permitted.contains(identifier) else {
            log("continued-processing unavailable reason=bundle-task-mismatch")
            return nil
        }
        return identifier
    }

    /// Called once, when the library model starts.
    func attach(_ library: SteamOwnedLibrary) {
        self.library = library
        guard !observing else { return }
        observing = true
        NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.beginGrace() }
        }
        NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.endGrace()
                self?.library?.resumeAfterBackground()
                self?.library?.reconcileSession()
            }
        }
    }

    /// A download became active (always a user action or its queue).
    func downloadStarted(appID: Int, name: String) {
        currentName = name
        latestProgress = nil
        requestNotificationPermission()
        if #available(iOS 26.0, *), Self.continuedEnabled { submitContinued() }
        if #available(iOS 26.0, *), let task = continued as? BGContinuedProcessingTask {
            task.updateTitle("Downloading \(name)", subtitle: "From Steam, in BCD")
            task.progress.completedUnitCount = 0
            task.progress.totalUnitCount = 1
        }
        if isBackground { beginGrace() }
    }

    func progress(_ progress: SteamDownloadProgress) {
        latestProgress = progress
        if #available(iOS 26.0, *), let task = continued as? BGContinuedProcessingTask {
            let total = Int64(clamping: max(progress.totalBytes, 1))
            if task.progress.totalUnitCount != total { task.progress.totalUnitCount = total }
            task.progress.completedUnitCount = Int64(clamping: min(progress.doneBytes, progress.totalBytes))
        }
    }

    enum Outcome { case completed, failed(String), paused }

    /// One download ended. `queueEmpty`: nothing else is waiting.
    func downloadEnded(appID: Int, name: String, outcome: Outcome, queueEmpty: Bool) {
        if isBackground {
            switch outcome {
            case .completed: notify("\(name) is ready", body: "Finished downloading from Steam. Open BCD to play.")
            case .failed(let reason): notify("Couldn't download \(name)", body: reason)
            case .paused: break
            }
        }
        guard queueEmpty else { return }
        finishContinued(success: { if case .completed = outcome { return true }; return false }())
        endGrace()
    }

    // MARK: iOS 26 continued processing

    @available(iOS 26.0, *)
    private func submitContinued() {
        guard continued == nil, !continuedPending, let identifier = taskIdentifier else { return }
        if registered != identifier {
            let ok = BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: .main) { [weak self] task in
                guard let task = task as? BGContinuedProcessingTask else { task.setTaskCompleted(success: false); return }
                MainActor.assumeIsolated { self?.attach(task) }
            }
            guard ok else { log("register refused id-suffix=queue"); return }
            registered = identifier
        }
        let request = BGContinuedProcessingTaskRequest(identifier: identifier, title: "Downloading \(currentName)",
                                                       subtitle: "From Steam, in BCD")
        request.strategy = .queue
        do {
            try BGTaskScheduler.shared.submit(request)
            continuedPending = true
            log("continued-processing submitted")
        } catch {
            log("continued-processing refused code=\((error as NSError).code)")
        }
    }

    @available(iOS 26.0, *)
    private func attach(_ task: BGContinuedProcessingTask) {
        guard continuedPending, continued == nil else {
            task.setTaskCompleted(success: false)
            return
        }
        continuedPending = false
        guard library?.hasActiveDownload == true else {
            task.setTaskCompleted(success: false)
            return
        }
        continued = task
        endGrace()
        task.updateTitle("Downloading \(currentName)", subtitle: "From Steam, in BCD")
        task.progress.totalUnitCount = 1
        if let latestProgress { progress(latestProgress) }
        task.expirationHandler = { [weak self, weak task] in
            DispatchQueue.main.async {
                guard let self, let task, self.continued === task else { return }
                self.log("continued-processing expired; pausing downloads")
                self.library?.pauseForBackground()
                self.notify("Steam download paused", body: "Open BCD again to resume it.")
                self.finishContinued(success: false)
            }
        }
        log("continued-processing running")
    }

    private func finishContinued(success: Bool) {
        if #available(iOS 26.0, *), continuedPending, let registered {
            BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: registered)
        }
        continuedPending = false
        latestProgress = nil
        if #available(iOS 26.0, *), let task = continued as? BGContinuedProcessingTask {
            task.expirationHandler = nil
            task.setTaskCompleted(success: success)
            log("continued-processing completed success=\(success ? 1 : 0)")
        }
        continued = nil
    }

    // MARK: Short grace period (all iOS versions)

    private func beginGrace() {
        guard graceTask == nil, continued == nil, library?.hasActiveDownload == true else { return }
        graceTask = BackgroundRun.shared.beginTask("Steam download") { [weak self] in
            MainActor.assumeIsolated {
                guard let self else { return }
                // Continued processing keeps the app running; only pause without it.
                if self.continued == nil {
                    self.log("background time over; pausing downloads")
                    self.finishContinued(success: false)
                    self.library?.pauseForBackground()
                    self.notify("Steam download paused", body: "Open BCD again to resume it.")
                }
                self.endGrace()
            }
        }
        log("background grace begun continued=\(continued == nil ? 0 : 1)")
    }

    private func endGrace() {
        guard let task = graceTask else { return }
        graceTask = nil
        BackgroundRun.shared.endTask(task)
    }

    // MARK: Notifications

    private func requestNotificationPermission() {
        guard !askedNotifications, Self.notificationsEnabled else { return }
        askedNotifications = true
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { granted, _ in
            DispatchQueue.main.async { SteamDownloadBackground.shared.log("notifications granted=\(granted ? 1 : 0)") }
        }
    }

    private func notify(_ title: String, body: String) {
        guard Self.notificationsEnabled else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "madeira.download.\(UUID().uuidString)",
                                                                     content: content, trigger: nil))
    }
}
