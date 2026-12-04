// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Copyright 2026 creeper4004
// Modified by BCD on 2026-12-03 for the reversible interface and its color profile.

import SwiftUI
import UniformTypeIdentifiers

struct BCDAppearanceSettings: View {
    private let themes = BCDThemeStore.shared
    @EnvironmentObject private var model: BCDSettingsModel
    @EnvironmentObject private var focus: BCDFocus
    private enum PickerTarget: String, Identifiable {
        case main = "Main color", rail = "Bar color"
        var id: Self { self }
    }
    @State private var picker: PickerTarget?
    @State private var editingWithPad = false
    private static let colorFocus = "settings.color-editor"
    @State private var naming = false
    @State private var profileName = ""
    @State private var importing = false
    @State private var exporting = false
    @State private var document: BCDThemeDocument?
    @State private var errorMessage: String?

    private var mainColor: Binding<Color> {
        Binding(get: { (BCDThemeRGB(hex: themes.displayed.seed ?? "") ?? themes.displayed.rgb("accent")).color },
                set: { themes.setMainColor($0) })
    }

    private var barColor: Binding<Color> {
        Binding(get: { themes.railColor.color }, set: { color in
            if let rgb = BCDThemeRGB(color) { BCDInterfaceDesign.shared.setRail(rgb, dark: themes.isDark) }
        })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup {
                BCDSettingsValueRow(id: id("design"), title: "Interface design",
                                    choices: [.init(value: "edition", label: "Arcade"), .init(value: "classic", label: "Classic (727)")],
                                    value: BCDInterfaceDesign.isEdition ? "edition" : "classic",
                                    set: { BCDInterfaceDesign.shared.edition = $0 == "edition" })
                if BCDInterfaceDesign.isEdition {
                    BCDSettingsValueRow(id: id("colorScheme"), title: "Color scheme",
                                        choices: [.init(value: "light", label: "Light"), .init(value: "dark", label: "Dark")],
                                        value: BCDEdition.colorScheme == .dark ? "dark" : "light",
                                        set: { themes.setArcadeDark($0 == "dark") })
                    BCDSettingsValueRow(id: id("library-layout"), title: "Library view",
                                        choices: [.init(value: "list", label: "List"), .init(value: "gallery", label: "Gallery")],
                                        value: BCDInterfaceDesign.shared.libraryLayout.rawValue) {
                        if let layout = BCDInterfaceDesign.LibraryLayout(rawValue: $0) { BCDInterfaceDesign.shared.libraryLayout = layout }
                    }
                }
            }
            if BCDInterfaceDesign.isEdition { navigationSettings }
            BCDSettingsGroup(title: "Color profile", footer: "Colors change immediately throughout BCD and are remembered on this device.") {
                BCDSettingsValueRow(id: id("profile"), title: "Profile",
                                    choices: themes.displayedProfiles.map { BCDSettingsChoice(value: $0.id, label: $0.name) },
                                    value: themes.displayed.id, set: { themes.select($0) })
                preview.padding(14)
            }
            BCDSettingsGroup(title: "Make it yours", footer: "Pick a main color to create a matching palette. BCD adjusts the surfaces and action colors to keep text readable. Save a copy to keep several color sets.") {
                Button { picker = .main } label: {
                    BCDSettingsRowLabel(title: "Main color", note: nil) {
                        HStack(spacing: 8) {
                            Text(themes.displayed.seed ?? themes.displayed.colors["accent"] ?? "")
                                .font(BCDStyle.label(14)).foregroundStyle(BCDStyle.textSoft)
                            Circle().fill(mainColor.wrappedValue).frame(width: 25, height: 25)
                                .overlay(Circle().strokeBorder(BCDStyle.textSoft.opacity(0.5), lineWidth: 1))
                        }
                    }
                }
                .buttonStyle(.plain)
                .bcdSettingsControl(id("color")) { openColorWithPad(.main) }
                BCDSettingsActionRow(id: id("save"), title: "Save as a new profile", symbol: "plus.circle") {
                    profileName = themes.displayed.id == "custom" ? "My colors" : themes.displayed.name + " copy"
                    naming = true
                }
            }
            BCDSettingsGroup(title: "Your profiles", footer: "Import or share a BCD color profile using Files.") {
                BCDSettingsActionRow(id: id("import"), title: "Import a profile", symbol: "square.and.arrow.down") { importing = true }
                BCDSettingsActionRow(id: id("export"), title: "Export this profile", symbol: "square.and.arrow.up") {
                    do { document = try BCDThemeDocument(profile: themes.displayed); exporting = true }
                    catch { errorMessage = error.localizedDescription }
                }
                if themes.displayed.id == themes.current.id && themes.canDelete {
                    BCDSettingsActionRow(id: id("delete"), title: "Delete this profile", symbol: "trash", destructive: true) {
                        model.ask(BCDSettingsConfirm(title: "Delete \(themes.current.name)?", message: "BCD Violet will be selected. Your other profiles will stay available.",
                                                    choices: [.init(title: "Delete profile", destructive: true, run: { themes.deleteCurrent() })]))
                    }
                }
                BCDSettingsActionRow(id: id("reset"), title: "Use BCD Violet", symbol: "arrow.counterclockwise") { themes.select("bcd-violet") }
            }
            if let error = themes.storageError { BCDSettingsNotice(text: error) }
        }
        .sheet(item: $picker, onDismiss: { model.cover(nil); editingWithPad = false }) { target in
            Group {
                if editingWithPad {
                    controllerColorEditor(target)
                } else {
                    VStack(alignment: .leading, spacing: 20) {
                        HStack {
                            Text(target.rawValue).font(BCDStyle.heading(22))
                            Spacer()
                            Button("Done") { picker = nil }.font(BCDStyle.label(16))
                        }
                        ColorPicker("Choose a color", selection: target == .main ? mainColor : barColor, supportsOpacity: false)
                        if target == .main { preview } else { barPreview }
                    }
                }
            }
            .padding(24).foregroundStyle(BCDStyle.text).tint(BCDStyle.lavender)
            .coordinateSpace(name: BCDFocus.space)
            .presentationDetents(editingWithPad ? [.large] : [.medium]).presentationDragIndicator(.visible)
            .presentationBackground(BCDStyle.surface).preferredColorScheme(BCDEdition.colorScheme)
        }
        .onChange(of: picker) { _, target in
            if target != nil {
                model.cover({ picker = nil }, layer: BCDInterfaceDesign.isEdition ? Self.colorFocus + "." : nil)
                if editingWithPad { focus.focused = Self.colorFocus + ".red" }
            }
        }
        .onChange(of: focus.controllerActive) { _, active in
            if active && picker != nil && BCDInterfaceDesign.isEdition && !editingWithPad {
                editingWithPad = true
                focus.focused = Self.colorFocus + ".red"
            }
        }
        .alert("Save color profile", isPresented: $naming) {
            TextField("Profile name", text: $profileName)
            Button("Save") { do { try themes.saveAs(profileName) } catch { errorMessage = error.localizedDescription } }
                .disabled(profileName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || profileName.count > 60)
            Button("Cancel", role: .cancel) {}
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            do { try themes.importProfile(result.get()) } catch { errorMessage = error.localizedDescription }
        }
        .fileExporter(isPresented: $exporting, document: document, contentType: .json, defaultFilename: "BCD-" + themes.displayed.id) { result in
            if case .failure(let error) = result { errorMessage = error.localizedDescription }
        }
        .alert("Color profile", isPresented: Binding(get: { errorMessage != nil }, set: { if !$0 { errorMessage = nil } })) {
            Button("OK") { errorMessage = nil }
        } message: { Text(errorMessage ?? "") }
    }

    private func id(_ name: String) -> String { BCDSettingsID.control(.appearance, name) }

    private func openColorWithPad(_ target: PickerTarget) {
        editingWithPad = BCDInterfaceDesign.isEdition
        picker = target
    }

    private func controllerColorEditor(_ target: PickerTarget) -> some View {
        let color = target == .main ? mainColor : barColor
        return ScrollViewReader { reader in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Text(target.rawValue).font(BCDStyle.heading(22))
                    HStack {
                        Circle().fill(color.wrappedValue).frame(width: 28, height: 28)
                            .overlay(Circle().strokeBorder(BCDStyle.textSoft))
                        Text(BCDThemeRGB(color.wrappedValue)?.hex ?? "").monospacedDigit()
                    }
                    Text("Use up and down to choose a channel, and left and right to adjust it. Press B to finish.")
                        .font(BCDStyle.body(14))
                    colorChannel("Red", \.red, color)
                    colorChannel("Green", \.green, color)
                    colorChannel("Blue", \.blue, color)
                    if target == .rail && themes.railOverride != nil {
                        let restore = {
                            BCDInterfaceDesign.shared.setRail(nil, dark: themes.isDark)
                            focus.focused = Self.colorFocus + ".red"
                        }
                        colorEditorButton("Use default bar color", id: "default", action: restore)
                    }
                    colorEditorButton("Done", id: "done") { picker = nil }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .onChange(of: focus.focused) { _, id in
                if let id, id.hasPrefix(Self.colorFocus + ".") { reader.scrollTo(id) }
            }
        }
    }

    private func colorEditorButton(_ title: String, id: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
        }
        .bcdFocusable(Self.colorFocus + "." + id, action: action)
        .id(Self.colorFocus + "." + id)
    }

    private func colorChannel(_ title: String, _ component: WritableKeyPath<BCDThemeRGB, Double>,
                              _ color: Binding<Color>) -> some View {
        let byte = Binding<Double>(get: {
            ((BCDThemeRGB(color.wrappedValue)?[keyPath: component] ?? 0) * 255).rounded()
        }, set: { next in
            guard var rgb = BCDThemeRGB(color.wrappedValue) else { return }
            rgb[keyPath: component] = min(255, max(0, next.rounded())) / 255
            color.wrappedValue = rgb.color
        })
        return VStack(alignment: .leading) {
            HStack { Text(title); Spacer(); Text(String(Int(byte.wrappedValue))).monospacedDigit() }
            Slider(value: byte, in: 0...255, step: 1) { Text(title) }
        }
        .bcdTouchStepper(Self.colorFocus, title.lowercased(), value: byte.wrappedValue) { delta in
            byte.wrappedValue += Double(delta)
        }
    }

    private var navigationSettings: some View {
        let design = BCDInterfaceDesign.shared
        let systemBar = BCDDuoFeatures.active && design.railPosition == .system
        let positions: [BCDSettingsChoice] = [
            .init(value: "right", label: "Right"), .init(value: "left", label: "Left"),
            .init(value: "top", label: "Top"), .init(value: "bottom", label: "Bottom")
        ] + (BCDDuoFeatures.active ? [.init(value: "system", label: "System")] : [])
        let value = design.railPosition == .system && !systemBar ? "right" : design.railPosition.rawValue
        return BCDSettingsGroup(title: "Navigation bar", footer: systemBar
                                ? "iPhone Duo places its system tabs for each display."
                                : "Light and Dark each remember their own bar color.") {
            BCDSettingsValueRow(id: id("bar-position"), title: "Position", choices: positions, value: value) {
                if let position = BCDInterfaceDesign.RailPosition(rawValue: $0) { design.railPosition = position }
            }
            if !systemBar {
                Button { picker = .rail } label: {
                    BCDSettingsRowLabel(title: "Bar color", note: themes.isDark ? "Dark" : "Light") {
                        HStack(spacing: 8) {
                            Text(themes.railOverride?.hex ?? "Default").font(BCDStyle.label(14))
                            Circle().fill(themes.railColor.color).frame(width: 25, height: 25)
                                .overlay(Circle().strokeBorder(BCDStyle.textSoft.opacity(0.5), lineWidth: 1))
                        }
                    }
                }
                .buttonStyle(.plain)
                .bcdSettingsControl(id("bar-color"), token: themes.railColor.hex,
                                    reset: themes.railOverride == nil ? nil : { design.setRail(nil, dark: themes.isDark) }) { openColorWithPad(.rail) }
            }
        }
    }

    private var barPreview: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 20) {
                Image(systemName: "house.fill")
                Image(systemName: "square.grid.2x2.fill")
                Image(systemName: "arrow.down.circle.fill")
                Image(systemName: "gearshape.fill")
                Spacer()
                Text(themes.railColor.hex).font(.body.monospacedDigit())
            }
            .foregroundStyle(BCDEdition.onRail).padding(4)
            .background {
                if let backing = themes.railIconBacking { RoundedRectangle(cornerRadius: 7).fill(backing.color) }
            }
            .padding(12)
            .bcdArcadeGlass(in: RoundedRectangle(cornerRadius: 12), tint: BCDEdition.rail, interactive: false) {
                RoundedRectangle(cornerRadius: 12).fill(BCDEdition.rail)
            }
            Button("Use default bar color") { BCDInterfaceDesign.shared.setRail(nil, dark: themes.isDark) }
                .disabled(themes.railOverride == nil)
        }
    }

    private var preview: some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack(spacing: 10) {
                Image(systemName: "paintpalette.fill").foregroundStyle(BCDStyle.lavender)
                Text(themes.displayed.name).font(BCDStyle.heading(18))
                Spacer(minLength: 0)
                HStack(spacing: 5) {
                    ForEach(["accent", "accentSecondary", "accentSoft"], id: \.self) { role in
                        Circle().fill(themes.color(role)).frame(width: 14, height: 14)
                    }
                }.accessibilityHidden(true)
            }
            Text("Your library, your colors.").font(BCDStyle.body(14)).foregroundStyle(BCDStyle.textSoft)
            HStack(spacing: 12) {
                Label("Play", systemImage: "play.fill").font(BCDStyle.label(15))
                    .foregroundStyle(BCDStyle.onAccent).padding(.horizontal, 22).padding(.vertical, 10)
                    .background(BCDStyle.glow, in: Capsule())
                Label("Ready", systemImage: "checkmark.circle.fill").font(BCDStyle.label(14)).foregroundStyle(BCDStyle.mint)
            }
        }
        .padding(18).frame(maxWidth: .infinity, alignment: .leading)
        .background(BCDStyle.backdrop, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(BCDStyle.stroke, lineWidth: 1))
        .accessibilityElement(children: .combine)
    }
}

struct BCDThemeDocument: FileDocument {
    static var readableContentTypes: [UTType] { [.json] }
    var data: Data
    init(profile: BCDThemeProfile) throws { data = try profile.encoded() }
    init(configuration: ReadConfiguration) throws {
        let contents = configuration.file.regularFileContents ?? Data()
        data = try BCDThemeProfile.decode(contents).encoded()
    }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper { FileWrapper(regularFileWithContents: data) }
}
