// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import SwiftUI
import Charts

struct BCDDocumentedResultText: View {
    var body: some View {
        let runs = Text("Runs").foregroundColor(BCDStyle.mint)
        Text("\(runs) · README reports")
    }
}

extension View {
    func bcdCompatibility(_ game: Binding<BCDGame?>) -> some View {
        modifier(BCDCompatibilityPresenter(game: game))
    }
}

private struct BCDCompatibilityPresenter: ViewModifier {
    @EnvironmentObject private var focus: BCDFocus
    @Binding var game: BCDGame?

    func body(content: Content) -> some View {
        content.fullScreenCover(item: $game, onDismiss: BCDPresentation.didClose) { selected in
            BCDCompatibilityView(game: selected, close: { game = nil })
                .environmentObject(focus)
        }
    }
}

struct BCDCompatibilityView: View {
    let game: BCDGame
    let close: () -> Void
    @EnvironmentObject private var focus: BCDFocus
    @ObservedObject var results = BCDCompatibilityStore.shared
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @State private var notice: String?
    @State private var pending: BCDCompatibilityReport?
    @State private var includeMeasurement = false
    @State private var sameModelOnly = false
    @State private var showTimeline = false

    static let layer = "compatibility."
    private static let askLayer = "compatibility.ask."
    private var layout: BCDLayout { BCDLayout.of(horizontal: horizontal, vertical: vertical) }
    private var context: BCDCompatibilityContext { BCDCompatibilityStore.context }
    private var sample: BCDLocalMeasurement? { results.measurement(game) }

    var body: some View {
        ZStack {
            VStack(spacing: 0) {
                header
                ScrollViewReader { reader in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 20) {
                            if game.state.isInstalled && !game.isWindowsDesktop {
                                reportSection
                                if results.services.canMeasure(game) || sample != nil { measurementSection }
                            }
                            communitySection
                            if let notice { Text(notice).font(.callout).fixedSize(horizontal: false, vertical: true) }
                        }
                        .frame(maxWidth: 720, alignment: .leading)
                        .padding(layout.gutter)
                        .frame(maxWidth: .infinity)
                    }
                    .onChange(of: focus.focused) { _, id in
                        guard let id, id.hasPrefix(Self.layer), !id.hasPrefix(Self.askLayer) else { return }
                        withAnimation(.easeOut(duration: 0.18)) { reader.scrollTo(id, anchor: .center) }
                    }
                }
            }
            if let report = pending {
                BCDGameQuestionView(question: BCDGameQuestion(title: "Send this compatibility report?",
                    message: message(report), confirm: "Send report", destructive: false, defaultCancel: true),
                    prefix: Self.askLayer) { answer($0, report: report) }
            }
        }
        .bcdEdgeBack(when: { true }, perform: back)
        .background { BCDBackdrop() }
        .coordinateSpace(name: BCDFocus.space)
        .environment(\.bcdLayout, layout)
        .foregroundStyle(BCDStyle.text)
        .preferredColorScheme(BCDEdition.colorScheme)
        .onAppear {
            results.loadCatalogIfNeeded()
            Task { await results.refreshCatalogIfStale() }
            focus.openLayer(Self.layer)
            focus.focused = "compatibility.back"
            installButtons()
        }
        .onDisappear { focus.closeLayer(Self.layer) }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Button(action: back) {
                Image(systemName: "chevron.left").font(.headline).frame(width: 44, height: 44)
            }
            .buttonStyle(.plain)
            .bcdFocusable("compatibility.back", cornerRadius: 16, action: back)
            .accessibilityLabel("Back")
            VStack(alignment: .leading, spacing: 3) {
                Text("Compatibility").font(BCDStyle.heading(25)).accessibilityAddTraits(.isHeader)
                Text(game.title).font(.subheadline).foregroundStyle(BCDStyle.textSoft)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, layout.gutter)
        .padding(.vertical, 4)
        .background(BCDStyle.ground)
        .overlay(alignment: .bottom) { Rectangle().fill(BCDStyle.stroke).frame(height: 1) }
    }

    private var reportSection: some View {
        section("Your test") {
            if let report = results.localReport(game) {
                Label(report.verdict.title, systemImage: report.verdict.symbol).font(.headline)
                details(report.context, date: report.date)
                if let code = report.receipt {
                    Text("Sent for review · \(code)").font(.callout).foregroundStyle(BCDStyle.textSoft)
                }
                if let report = results.submission(game) {
                    action("Review and send report", id: "send", symbol: "paperplane",
                           enabled: results.services.submit != nil && !results.sending.contains(game.id)) {
                        pending = report
                        focus.openLayer(Self.askLayer)
                        focus.focused = Self.askLayer + "no"
                        installButtons()
                    }
                }
            } else {
                Text("Choose the result after trying this game on this device.")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
            }
            if let sample, sample.context == context {
                action(includeMeasurement ? "Include FPS summary · On" : "Include FPS summary · Off", id: "attach",
                       symbol: includeMeasurement ? "checkmark.square" : "square") {
                    includeMeasurement.toggle()
                }
            }
            ForEach(BCDCompatibilityVerdict.allCases) { verdict in
                action("Save: " + verdict.title, id: verdict.rawValue, symbol: verdict.symbol,
                       enabled: !results.sending.contains(game.id)) {
                    do {
                        try results.save(verdict, game: game, includeMeasurement: includeMeasurement)
                        notice = "Result saved on this device."
                    } catch { notice = error.localizedDescription }
                }
            }
        }
    }

    private var measurementSection: some View {
        section("FPS measurement") {
            if let sample {
                details(sample.context, date: sample.date)
                metrics(sample.timing)
                if let points = sample.points, points.count > 1 {
                    action(showTimeline ? "Hide FPS over time" : "Show FPS over time", id: "timeline",
                           symbol: "chart.xyaxis.line") { showTimeline.toggle() }
                    if showTimeline { timeline(points) }
                }
            }
            if results.capture?.gameID == game.id {
                Text("Armed for the next session of this game. Start sampling from the in-game menu when you reach gameplay.")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft).fixedSize(horizontal: false, vertical: true)
                action("Cancel measurement", id: "cancel-measurement", symbol: "xmark") { results.cancel(game) }
            } else {
                Text("Measure guest frame submissions during play. Start, pause or finish sampling in the in-game menu. Gaps of two seconds or more are excluded.")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft).fixedSize(horizontal: false, vertical: true)
                if results.services.canMeasure(game) {
                    ForEach([2, 4], id: \.self) { hours in
                        action("Arm \(hours) hours of sampling", id: "arm.\(hours)", symbol: "gauge.with.dots.needle.33percent",
                               enabled: results.capture == nil) {
                            if !results.arm(game, duration: hours * 3600) { notice = "The game isn’t ready to measure yet." }
                        }
                    }
                }
            }
        }
    }

    private var communitySection: some View {
        let rows = results.communityReports(game)
        let displayed = sameModelOnly ? rows.filter { $0.context.model == context.model } : rows
        return section("Community tests") {
            action(results.refreshing ? "Checking…" : "Refresh community list", id: "refresh", symbol: "arrow.clockwise",
                   enabled: !results.refreshing && results.services.refresh != nil) {
                Task { do { try await results.refreshCatalog(); notice = nil } catch { notice = error.localizedDescription } }
            }
            if let documented = results.documentedGame(game) {
                VStack(alignment: .leading, spacing: 5) {
                    Label {
                        BCDDocumentedResultText()
                    } icon: {
                        Image(systemName: "checkmark.circle").foregroundStyle(BCDStyle.mint)
                    }
                    .font(.headline)
                    if let note = documented.note {
                        Text(note).font(.callout).foregroundStyle(BCDStyle.textSoft)
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityElement(children: .combine)
            }
            if rows.isEmpty {
                Text("No reviewed device tests for this game yet.").font(.callout).foregroundStyle(BCDStyle.textSoft)
            } else {
                action(sameModelOnly ? "Show every device" : "Show my device model", id: "model-filter",
                       symbol: "line.3.horizontal.decrease.circle") { sameModelOnly.toggle() }
                if displayed.isEmpty {
                    Text("There are no reviewed results for your model.").font(.callout).foregroundStyle(BCDStyle.textSoft)
                }
                ForEach(displayed) { row in
                    VStack(alignment: .leading, spacing: 7) {
                        Label(row.verdict.title, systemImage: row.verdict.symbol).font(.headline)
                        details(row.context)
                        if let timing = row.timing { metrics(timing) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 7)
                    .accessibilityElement(children: .combine)
                }
                Text("Results depend on each test’s device, software and settings.").font(.footnote).foregroundStyle(BCDStyle.textSoft)
            }
        }
    }

    private func section<Body: View>(_ title: String, @ViewBuilder body: () -> Body) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(BCDStyle.heading(20)).accessibilityAddTraits(.isHeader)
            body()
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(BCDStyle.surfaceRaised, in: RoundedRectangle(cornerRadius: 16))
    }

    private func action(_ title: String, id: String, symbol: String, enabled: Bool = true,
                        run: @escaping () -> Void) -> some View {
        let id = Self.layer + id
        return Button(action: run) {
            Label(title, systemImage: symbol)
                .font(BCDStyle.label(15))
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .padding(.horizontal, 10)
                .background(BCDStyle.surface, in: RoundedRectangle(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .bcdFocusable(id, enabled: enabled, cornerRadius: 10, action: run)
        .accessibilityIdentifier(id)
        .id(id)
    }

    private func details(_ context: BCDCompatibilityContext, date: Date? = nil) -> some View {
        let day = date.map { " · " + BCDFormat.shortDate($0) } ?? ""
        return Text("\(context.deviceName) · iOS \(context.ios) · BCD \(context.build)\(day)")
            .font(.footnote).foregroundStyle(BCDStyle.textSoft).fixedSize(horizontal: false, vertical: true)
    }

    private func metrics(_ timing: BCDCompatibilityTiming) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            LabeledContent("Average FPS", value: fps(timing.averageFPS))
            LabeledContent("1% low FPS", value: fps(timing.low1FPS))
            LabeledContent("1% high FPS", value: fps(timing.high1FPS))
            let minutes = timing.measuredSeconds / 60
            Text((minutes == 0 ? "\(timing.measuredSeconds) sec" : "\(minutes) min")
                + " sampled · " + (timing.partial ? "Partial" : "Complete") + " · Guest frames")
                .foregroundStyle(BCDStyle.textSoft)
            if let resolution = timing.requestedResolution {
                Text("Requested resolution: " + resolution).foregroundStyle(BCDStyle.textSoft)
            }
            if timing.lost > 0 { Text("Some frame events were lost.").foregroundStyle(BCDStyle.amber) }
        }
        .font(.callout)
    }

    private func fps(_ value: Double?) -> String { value.map { String(format: "%.1f", $0) } ?? "—" }

    private func timeline(_ points: [BCDPerformancePoint]) -> some View {
        Chart {
            ForEach(Array(points.enumerated()), id: \.offset) { _, point in
                if let fps = point.averageFPS {
                    LineMark(x: .value("Sampled minutes", point.sampledSeconds / 60), y: .value("FPS", fps))
                        .foregroundStyle(by: .value("Measure", "Average"))
                }
                if let low = point.low1FPS {
                    LineMark(x: .value("Sampled minutes", point.sampledSeconds / 60), y: .value("FPS", low))
                        .foregroundStyle(by: .value("Measure", "1% low"))
                }
                if let high = point.high1FPS {
                    LineMark(x: .value("Sampled minutes", point.sampledSeconds / 60), y: .value("FPS", high))
                        .foregroundStyle(by: .value("Measure", "1% high"))
                }
            }
        }
        .chartXAxisLabel("Sampled minutes")
        .frame(height: 180)
        .accessibilityLabel("Guest FPS over the measured minutes")
    }

    private func message(_ report: BCDCompatibilityReport) -> String {
        var text = "\(game.title) · \(report.verdict.title)\n\(report.context.model) · iOS \(report.context.ios) · BCD \(report.context.build)"
        if let timing = report.timing {
            text += "\nFPS: \(fps(timing.averageFPS)) average, \(fps(timing.low1FPS)) 1% low, \(fps(timing.high1FPS)) 1% high · \(timing.measuredSeconds) seconds."
        }
        return text + "\n\nThe product ID, device model, software versions and selected result go to BCD Feedback for review."
    }

    private func installButtons() {
        focus.setHandlers([(BCDHint(button: .b, title: pending == nil ? "Back" : "Cancel"), back),
                           (BCDHint(button: .a, title: "Select"), {})])
    }

    private func answer(_ yes: Bool, report: BCDCompatibilityReport) {
        pending = nil
        focus.closeLayer(Self.askLayer)
        installButtons()
        guard yes else { return }
        results.send(game, approvedID: report.id) { result in
            switch result {
            case .success(let code): notice = "Sent for review · \(code)"
            case .failure(let error): notice = error.localizedDescription
            }
        }
    }

    private func back() {
        if let pending { answer(false, report: pending) }
        else { close() }
    }
}
