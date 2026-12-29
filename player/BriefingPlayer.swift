// Small floating player for a markets briefing, with subtitles.
//
// Usage: BriefingPlayer [path/to/briefing_<date>.mp3]
// With no argument it loads the newest briefing in the project's audio folder.
// Built and launched by mb/player.py.

import AVFoundation
import AppKit
import SwiftUI

struct Cue: Decodable {
    let start: Double
    let end: Double
    let text: String
}

struct SourceSummary: Decodable {
    struct Item: Decodable {
        let text: String
        let title: String
        let url: URL
    }

    let source: String
    let items: [Item]
}

struct BriefingFile: Decodable {
    let cues: [Cue]
    let summary: [SourceSummary]?   // missing from older briefings
}

/// The line shown before playback. It changes daily, alternating between a themed
/// greeting and one assembled from the word lists. Edit the lists freely: {name},
/// {date} and {part} (morning, afternoon or evening) are filled in.
enum Greeting {
    static let themed = [
        "Ahoy, {name}! The date's {date}. Yo-ho-ho, let's go! 🦜",
        "Salutations, {name}. Today's date is {date}. Let's begin. 🪶",
        "Carpe diem, {name}. The diem is {date}. Let's seize it. 🌻",
        "Eureka, {name}! It's {date}. Into the bath of knowledge! 🛁",
        "Greetings, {name}, fellow primate. It's {date}. Let's evolve. 🐒",
        "Elementary, {name}: it's {date}. The game is afoot! 🔍",
        "Newton's news, {name}: it's {date}. Let's see what fell. 🍎",
        "Hark, {name}! 'Tis {date}. The markets beckon. 📜",
        "Bonjour, {name}. It's {date}. Allons-y! 🥐",
        "I think, therefore it's {date}. Shall we reason on, {name}? 🤔",
        "Observe, {name}: it's {date}. Let's collapse the wave function. ⚛️",
        "To brief or not to brief, {name}? It's {date}. To brief! 💀",
        "Houston to {name}: it's {date}. We are go for launch. 🚀",
        "Salve, {name}. It's {date}. Veni, vidi, audivi. 🏛️",
        "Dear {name}, it is {date}. Curiouser and curiouser! 🐇",
        "The board is set, {name}. It's {date}. Your move. 👑",
        "En garde, {name}! It's {date}. Let's parry some headlines. 🤺",
        "Socrates knew nothing, {name}. It's {date}. Let's know more. 🦉",
        "Ciao, {name}. It's {date}. Espresso, then andiamo! ☕️",
        "Well met, {name}. It's {date}. Adventure awaits! 🗺️",
        "The invisible hand waves, {name}. It's {date}. Shall we? 👋",
        "Live long and prosper, {name}. It's {date}. Engage! 🖖",
    ]

    // The list lengths share no common factor, so combinations take years to repeat.
    static let adjectives = [
        "Splendid", "Magnificent", "Luminous", "Effervescent", "Auspicious", "Resplendent",
        "Felicitous", "Serendipitous", "Stupendous", "Halcyon", "Erudite", "Marvelous",
        "Scintillating",
    ]
    static let dates = [
        "Today is {date}.", "It's {date}.", "The date is {date}.",
        "The calendar insists it's {date}.", "By most accounts, it's {date}.",
    ]
    static let closings = [
        "Shall we begin?", "Onward!", "Let us be enlightened.", "Knowledge awaits.",
        "To the headlines!", "Let's begin.", "Minds at the ready.", "Your brief awaits.",
        "Let the pondering commence.", "Curiosity, engage!", "Shall we?",
    ]
    static let emoji = [
        "morning": ["☕️", "🌅", "🌻", "🍎", "🥐", "🌷", "🍳"],
        "afternoon": ["🍵", "🌻", "🍎", "☀️", "🌷", "🍋", "🫖"],
        "evening": ["🌙", "✨", "🍵", "🔭", "🌌", "🦉", "🕯️"],
    ]

    static func text(name: String, at now: Date) -> String {
        let calendar = Calendar(identifier: .gregorian)
        let hour = calendar.component(.hour, from: now)
        let part = hour < 12 ? "morning" : hour < 18 ? "afternoon" : "evening"
        let day = calendar.ordinality(of: .day, in: .era, for: now) ?? 0
        let turn = day / 2

        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "EEEE, MMMM\u{00A0}d"  // keeps "December 28" on one line

        func pick(_ list: [String]) -> String { list[turn % list.count] }
        let template = day % 2 == 0
            ? pick(themed)
            : "\(pick(adjectives)) {part}, {name}. \(pick(dates)) \(pick(closings)) \(pick(emoji[part]!))"
        return template
            .replacingOccurrences(of: "{part}", with: part)
            .replacingOccurrences(of: "{date}", with: formatter.string(from: now))
            .replacingOccurrences(of: "{name}", with: name)
    }
}

final class PlayerModel: NSObject, ObservableObject, AVAudioPlayerDelegate {
    static let speeds: [Float] = [1, 1.25, 1.5, 2]

    @Published private(set) var time: Double = 0
    @Published private(set) var isPlaying = false
    @Published private(set) var speed: Float = 1
    @Published var showsSummary = false {
        didSet { onPageChange?() }
    }
    var onPageChange: (() -> Void)?
    @Published private var greeting: String?   // shown until playback starts

    let title: String
    let duration: Double
    let cues: [Cue]
    let summary: [SourceSummary]
    private let audio: AVAudioPlayer
    private var timer: Timer?

    init(file: URL) throws {
        // Loaded into memory, so cleanup can delete the file while it is open.
        audio = try AVAudioPlayer(data: Data(contentsOf: file))
        audio.enableRate = true
        audio.prepareToPlay()
        duration = audio.duration
        title = Self.title(for: file)
        let details = file.deletingPathExtension().appendingPathExtension("json")
        let briefing = try? JSONDecoder().decode(BriefingFile.self, from: Data(contentsOf: details))
        cues = briefing?.cues ?? []
        summary = briefing?.summary ?? []
        let name = NSFullUserName().split(separator: " ").first.map(String.init) ?? "friend"
        greeting = Greeting.text(name: name, at: Date())
        super.init()
        audio.delegate = self
    }

    static func title(for file: URL) -> String {
        let parser = DateFormatter()
        parser.locale = Locale(identifier: "en_US_POSIX")
        parser.dateFormat = "'briefing_'yyyy-MM-dd"
        guard let date = parser.date(from: file.deletingPathExtension().lastPathComponent) else {
            return "Markets briefing"
        }
        parser.dateFormat = "EEE, MMM d"
        return "Markets briefing · " + parser.string(from: date)
    }

    var subtitle: String {
        if let greeting { return greeting }
        if cues.isEmpty { return "Subtitles aren't available for this briefing." }
        return (cues.last { $0.start <= time } ?? cues[0]).text
    }

    func toggle() {
        greeting = nil
        if isPlaying {
            audio.pause()
            stopTimer()
        } else {
            audio.rate = speed
            guard audio.play() else { return }
            isPlaying = true
            let timer = Timer(timeInterval: 0.1, repeats: true) { [weak self] _ in
                guard let self else { return }
                self.time = self.audio.currentTime
            }
            RunLoop.main.add(timer, forMode: .common)
            self.timer = timer
        }
    }

    func seek(to target: Double) {
        greeting = nil
        // Stop just short of the end: seeking to the very end restarts the audio.
        let clamped = min(max(target, 0), max(duration - 0.1, 0))
        audio.currentTime = clamped
        time = clamped
    }

    func skip(_ seconds: Double) {
        seek(to: time + seconds)
    }

    func setSpeed(_ newSpeed: Float) {
        speed = newSpeed
        audio.rate = newSpeed
    }

    func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        stopTimer()
        time = 0
    }

    private func stopTimer() {
        timer?.invalidate()
        timer = nil
        isPlaying = false
    }
}

/// Bullet points grouped by source, each linking to its article.
struct SummaryView: View {
    let summary: [SourceSummary]

    var body: some View {
        if summary.isEmpty {
            Text("There's no summary for this briefing.")
                .font(.system(size: 13)).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(summary, id: \.source) { group in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(group.source).font(.system(size: 13, weight: .semibold))
                                .accessibilityAddTraits(.isHeader)
                            ForEach(group.items, id: \.url) { item in
                                HStack(alignment: .firstTextBaseline, spacing: 6) {
                                    Text("•").foregroundStyle(.secondary)
                                    Text(Self.bullet(item)).help(item.title)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                .font(.system(size: 12.5))
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.trailing, 10)
            }
        }
    }

    static func bullet(_ item: SourceSummary.Item) -> AttributedString {
        var link = AttributedString("Read\u{00A0}article")
        link.link = item.url
        return AttributedString(item.text + " ") + link
    }
}

struct PlayerView: View {
    static let height: CGFloat = 166

    @ObservedObject var model: PlayerModel
    let close: () -> Void

    var body: some View {
        VStack(spacing: 10) {
            HStack {
                Text(model.title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
                Spacer()
                Button { model.showsSummary.toggle() } label: {
                    Text(model.showsSummary ? "Back" : "Summary")
                        .font(.system(size: 12, weight: .medium))
                        .padding(.horizontal, 8).frame(height: 22)
                        .background(.primary.opacity(0.08), in: Capsule())
                        .contentShape(Capsule())
                }
                .help(model.showsSummary ? "Back to the player" : "Show the summary and article links")
                Button(action: close) {
                    Image(systemName: "xmark").font(.system(size: 11, weight: .semibold))
                        .frame(width: 22, height: 22).contentShape(Rectangle())
                }
                .foregroundStyle(.secondary).help("Close").accessibilityLabel("Close")
            }

            if model.showsSummary {
                SummaryView(summary: model.summary)
            } else {
                playback
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 12)
        .frame(width: 380, height: model.showsSummary ? Self.height * 2 : Self.height)
        .background(Color(nsColor: .windowBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.primary.opacity(0.12)))
    }

    private var playback: some View {
        VStack(spacing: 10) {
            Text(model.subtitle)
                .font(.custom("Times New Roman", size: 18))
                .multilineTextAlignment(.center)
                .lineLimit(2).minimumScaleFactor(0.8)
                .frame(maxWidth: .infinity).frame(height: 44)

            HStack(spacing: 8) {
                clock(model.time)
                Slider(
                    value: Binding(get: { model.time }, set: { model.seek(to: $0) }),
                    in: 0...max(model.duration, 0.1)
                )
                .controlSize(.mini).accessibilityLabel("Position")
                clock(model.duration)
            }

            ZStack {
                HStack(spacing: 26) {
                    control("gobackward.15", size: 19, label: "Back 15 seconds") { model.skip(-15) }
                    control(model.isPlaying ? "pause.fill" : "play.fill", size: 25,
                            label: model.isPlaying ? "Pause" : "Play") { model.toggle() }
                    control("goforward.15", size: 19, label: "Forward 15 seconds") { model.skip(15) }
                }
                HStack {
                    Spacer()
                    Menu {
                        Picker("Playback speed", selection: Binding(
                            get: { model.speed }, set: { model.setSpeed($0) })
                        ) {
                            ForEach(PlayerModel.speeds, id: \.self) { speed in
                                Text("\(speed.formatted())×").tag(speed)
                            }
                        }
                        .pickerStyle(.inline).labelsHidden()
                    } label: {
                        HStack(spacing: 3) {
                            Text("\(model.speed.formatted())×")
                                .font(.system(size: 12, weight: .semibold)).monospacedDigit()
                            Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                        }
                        .frame(height: 24).contentShape(Rectangle())
                    }
                    .menuStyle(.button).menuIndicator(.hidden).fixedSize()
                    .foregroundStyle(.secondary).help("Playback speed")
                    .accessibilityLabel("Playback speed")
                }
            }
        }
    }

    private func clock(_ seconds: Double) -> some View {
        Text(String(format: "%d:%02d", Int(seconds) / 60, Int(seconds) % 60))
            .font(.system(size: 11)).monospacedDigit().foregroundStyle(.secondary)
    }

    private func control(
        _ symbol: String, size: CGFloat, label: String, action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: size))
                .frame(width: 36, height: 34).contentShape(Rectangle())
        }
        .help(label).accessibilityLabel(label)
    }
}

/// Borderless windows refuse keyboard input unless told otherwise.
final class PlayerPanel: NSPanel {
    override var canBecomeKey: Bool { true }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var panel: PlayerPanel?
    private var shiftedDown: CGFloat = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        closeOtherPlayers()
        guard let file = Self.fileToPlay() else { return fail("There are no saved briefings yet.") }
        do {
            show(try PlayerModel(file: file))
        } catch {
            fail("\(file.lastPathComponent) could not be opened.")
        }
    }

    static func fileToPlay() -> URL? {
        if CommandLine.arguments.count > 1 {
            return URL(fileURLWithPath: CommandLine.arguments[1])
        }
        // <project>/build/Briefing Player.app -> <project>/audio
        let audio = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("audio")
        let files = (try? FileManager.default.contentsOfDirectory(
            at: audio, includingPropertiesForKeys: nil)) ?? []
        return files
            .filter {
                $0.lastPathComponent.range(
                    of: #"^briefing_\d{4}-\d{2}-\d{2}\.mp3$"#, options: .regularExpression) != nil
            }
            .max { $0.lastPathComponent < $1.lastPathComponent }
    }

    /// A new briefing replaces a pop-up left open from an earlier one.
    private func closeOtherPlayers() {
        guard let id = Bundle.main.bundleIdentifier else { return }
        for app in NSRunningApplication.runningApplications(withBundleIdentifier: id)
        where app != NSRunningApplication.current {
            app.terminate()
        }
    }

    private func show(_ model: PlayerModel) {
        let panel = PlayerPanel(
            contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered, defer: false)
        let view = NSHostingView(rootView: PlayerView(model: model) { NSApp.terminate(nil) })
        view.sizingOptions = []   // the window's size is set here, not by the view
        panel.contentView = view
        panel.setContentSize(NSSize(width: 380, height: PlayerView.height))
        panel.title = model.title
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = true
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        if let area = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame {
            panel.setFrameOrigin(NSPoint(
                x: area.maxX - panel.frame.width - 16, y: area.minY + 16))
        }

        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            guard event.modifierFlags.intersection([.command, .control, .option]).isEmpty else {
                return event
            }
            switch event.keyCode {
            case 49: model.toggle()       // space
            case 123: model.skip(-15)     // left arrow
            case 124: model.skip(15)      // right arrow
            case 53: NSApp.terminate(nil) // esc
            default: return event
            }
            return nil
        }
        model.onPageChange = { [weak self, unowned model] in
            self?.resize(tall: model.showsSummary)
        }
        panel.orderFrontRegardless()      // visible without taking focus
        self.panel = panel
    }

    /// The summary page is twice as tall. The window grows upwards, or is moved
    /// down when there isn't room above, and returns to its place afterwards.
    private func resize(tall: Bool) {
        guard let panel else { return }
        var frame = panel.frame
        frame.size.height = PlayerView.height * (tall ? 2 : 1)
        if tall {
            let top = (panel.screen ?? NSScreen.main)?.visibleFrame.maxY ?? frame.maxY
            shiftedDown = max(frame.maxY - top, 0)
            frame.origin.y -= shiftedDown
        } else {
            frame.origin.y += shiftedDown
        }
        panel.setFrame(frame, display: true)
        panel.invalidateShadow()
    }

    private func fail(_ message: String) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = "Briefing Player"
        alert.informativeText = message
        alert.runModal()
        NSApp.terminate(nil)
    }
}

// MARK: - Launch

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
