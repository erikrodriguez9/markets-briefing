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

struct CueFile: Decodable {
    let cues: [Cue]
}

final class PlayerModel: NSObject, ObservableObject, AVAudioPlayerDelegate {
    static let speeds: [Float] = [1, 1.25, 1.5, 2]

    @Published private(set) var time: Double = 0
    @Published private(set) var isPlaying = false
    @Published private(set) var speed: Float = 1

    let title: String
    let duration: Double
    let cues: [Cue]
    private let audio: AVAudioPlayer
    private var timer: Timer?

    init(file: URL) throws {
        // Loaded into memory, so cleanup can delete the file while it is open.
        audio = try AVAudioPlayer(data: Data(contentsOf: file))
        audio.enableRate = true
        audio.prepareToPlay()
        duration = audio.duration
        title = Self.title(for: file)
        let captions = file.deletingPathExtension().appendingPathExtension("json")
        cues = (try? JSONDecoder().decode(CueFile.self, from: Data(contentsOf: captions)))?.cues ?? []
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
        if cues.isEmpty { return "Subtitles aren't available for this briefing." }
        return (cues.last { $0.start <= time } ?? cues[0]).text
    }

    func toggle() {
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
        // Stop just short of the end: seeking to the very end restarts the audio.
        let clamped = min(max(target, 0), max(duration - 0.1, 0))
        audio.currentTime = clamped
        time = clamped
    }

    func skip(_ seconds: Double) {
        seek(to: time + seconds)
    }

    func nextSpeed() {
        let index = Self.speeds.firstIndex(of: speed) ?? 0
        speed = Self.speeds[(index + 1) % Self.speeds.count]
        audio.rate = speed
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

struct PlayerView: View {
    @ObservedObject var model: PlayerModel
    let close: () -> Void

    var body: some View {
        VStack(spacing: 10) {
            HStack {
                Text(model.title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark").font(.system(size: 11, weight: .semibold))
                        .frame(width: 22, height: 22).contentShape(Rectangle())
                }
                .foregroundStyle(.secondary).help("Close").accessibilityLabel("Close")
            }

            Text(model.subtitle)
                .font(.system(size: 16, weight: .medium))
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
                    Button(action: model.nextSpeed) {
                        Text("\(model.speed.formatted())×")
                            .font(.system(size: 12, weight: .semibold)).monospacedDigit()
                            .frame(width: 42, height: 24).contentShape(Rectangle())
                    }
                    .foregroundStyle(.secondary).help("Playback speed")
                    .accessibilityLabel("Playback speed")
                }
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 12)
        .frame(width: 380)
        .background(Color(nsColor: .windowBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.primary.opacity(0.12)))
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
        panel.contentView = view
        panel.setContentSize(view.fittingSize)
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
        panel.orderFrontRegardless()      // visible without taking focus
        self.panel = panel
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
