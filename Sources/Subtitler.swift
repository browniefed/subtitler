import AppKit
import SwiftUI

struct Movie: Decodable, Identifiable {
  var id: String { path }
  let path, reason: String
  var status: String
  let index, total: Int
  var title: String { (path as NSString).lastPathComponent }
}

private let home = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
  "Library/Application Support/Subtitler")
private let tools = home.appendingPathComponent("runtime/opt")
private let brew = "/opt/homebrew"
private let command = "brew install python@3.12 ffmpeg whisper.cpp"

@MainActor final class Library: ObservableObject {
  @Published var rows: [Movie] = []
  @Published var folder: URL?
  @Published var message = "Choose a folder to begin"
  @Published var detail = ""
  @Published var busy = false
  @Published var progress: Double?
  @Published var filter = "All"
  @Published var selected = Set<String>()
  @Published var search = ""
  @Published var track = 0
  @Published var language = "auto"
  @Published var showSetup = false
  @Published var issues = [String]()
  private var task: Process?
  private var activity: NSObjectProtocol?
  let filters = ["All", "Candidates", "Review", "English", "Covered", "Unchecked"]
  var visible: [Movie] {
    rows.filter {
      (filter == "All" || $0.status == filter)
        && (search.isEmpty || $0.path.localizedCaseInsensitiveContains(search)
          || $0.reason.localizedCaseInsensitiveContains(search))
    }
  }
  var chosen: [Movie] { visible.filter { selected.contains($0.id) } }
  var audio: String { track == 0 ? "Only single-track videos" : "Audio track \(track)" }
  var python: URL {
    let local = tools.appendingPathComponent("python@3.12/bin/python3.12")
    if FileManager.default.isExecutableFile(atPath: local.path) { return local }
    return URL(fileURLWithPath: brew + "/opt/python@3.12/bin/python3.12")
  }
  var toolsOK: Bool {
    let fm = FileManager.default
    return fm.isExecutableFile(atPath: python.path)
      && ["ffmpeg", "ffprobe", "whisper-cli"].allSatisfy { name in
        fm.isExecutableFile(atPath: brew + "/bin/" + name)
          || fm.isExecutableFile(
            atPath: tools.appendingPathComponent("whisper.cpp/bin/" + name).path)
      }
  }
  var weightsOK: Bool {
    ["ggml-large-v3-q5_0.bin", "ggml-base.bin", "ggml-silero-v6.2.0.bin"].allSatisfy {
      FileManager.default.fileExists(atPath: home.appendingPathComponent("models/" + $0).path)
    }
  }
  func pick() {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    if panel.runModal() == .OK, let url = panel.url {
      folder = url
      rows = []
      selected = []
      search = ""
      filter = "All"
      message = "Ready to scan"
      detail = ""
      issues = []
    }
  }
  func stop() { if let p = task, p.isRunning { p.terminate() } }
  func run(_ mode: String) {
    guard !busy, folder != nil || mode == "models" else { return }
    guard toolsOK && (mode == "models" || mode == "tags" || weightsOK) else {
      showSetup = true
      return
    }
    let scanning = mode == "tags" || mode == "detect"
    let targets = chosen.map(\.path)
    if scanning {
      rows = []
      selected = []
      search = ""
      filter = "All"
    }
    busy = true
    progress = nil
    issues = []
    detail = ""
    message = scanning ? "Reading folders…" : "Starting…"
    let proc = Process()
    let pipe = Pipe()
    let input = Pipe()
    proc.executableURL = python
    var env = ProcessInfo.processInfo.environment
    env["PATH"] =
      tools.appendingPathComponent("whisper.cpp/bin").path + ":" + brew
      + "/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    env["PYTHONNOUSERSITE"] = "1"
    env.removeValue(forKey: "PYTHONPATH")
    env.removeValue(forKey: "PYTHONHOME")
    if python.path.hasPrefix(tools.path) {
      env["PYTHONHOME"] =
        tools.appendingPathComponent("python@3.12/Frameworks/Python.framework/Versions/3.12").path
    }
    proc.environment = env
    proc.arguments = [
      "-Bu", Bundle.main.resourceURL!.appendingPathComponent("engine/worker.py").path, mode,
      folder?.path ?? "",
    ]
    proc.standardOutput = pipe
    proc.standardError = pipe
    let sendsInput = mode == "generate" || mode == "audit"
    if sendsInput { proc.standardInput = input }
    do { try proc.run() } catch {
      message = error.localizedDescription
      busy = false
      return
    }
    if sendsInput {
      let payload = try! JSONSerialization.data(withJSONObject: [
        "paths": targets, "language": language, "track": track,
      ])
      DispatchQueue.global().async {
        try? input.fileHandleForWriting.write(contentsOf: payload)
        try? input.fileHandleForWriting.close()
      }
    }
    task = proc
    activity = ProcessInfo.processInfo.beginActivity(
      options: [.userInitiated, .idleSystemSleepDisabled], reason: "Subtitler is processing media")
    Task {
      var pending = [Movie]()
      var last = Date()
      var problem: String?
      var done: String?
      var report: String?
      do {
        for try await line in pipe.fileHandleForReading.bytes.lines {
          let data = Data(line.utf8)
          if let row = try? JSONDecoder().decode(Movie.self, from: data) {
            pending.append(row)
            if Date().timeIntervalSince(last) > 0.6 || row.index == row.total {
              rows += pending
              pending = []
              last = Date()
              progress = Double(row.index) / Double(row.total)
              message = "\(row.index) of \(row.total) videos"
              detail = mode == "detect" ? "Checking speech" : "Reading tracks"
            }
          } else if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let text = obj["progress"] as? String { message = text }
            if let text = obj["error"] as? String { problem = text }
            if let text = obj["report"] as? String { report = text }
            if let text = obj["done"] as? String { done = text }
            if let text = obj["result"] as? String, let path = obj["path"] as? String {
              detail = text
              if text.hasPrefix("Saved "), let i = rows.firstIndex(where: { $0.path == path }) {
                let old = rows[i]
                rows[i] = Movie(
                  path: path, reason: "English subtitles saved", status: "Covered",
                  index: old.index, total: old.total)
              } else {
                issues.append((path as NSString).lastPathComponent + " · " + text)
              }
            }
          } else {
            problem = line
          }
        }
      } catch { problem = error.localizedDescription }
      proc.waitUntilExit()
      if let activity { ProcessInfo.processInfo.endActivity(activity) }
      activity = nil
      task = nil
      busy = false
      progress = nil
      rows += pending
      detail = ""
      if proc.terminationStatus == 130 || proc.terminationReason == .uncaughtSignal {
        message = "Stopped · Completed results are kept"
      } else if proc.terminationStatus != 0 || problem != nil {
        message = problem ?? "Operation failed. Check Setup and folder access."
      } else if let report {
        message = "Comparison complete · Review the local report"
        NSWorkspace.shared.open(URL(fileURLWithPath: report))
      } else {
        message = done ?? "Checked \(rows.count) videos"
        if mode == "generate" { selected = [] }
      }
    }
  }
}

struct ContentView: View {
  @StateObject private var model = Library()
  @State private var action = ""
  @State private var confirm = false
  @State private var errors = false
  private var compare: Bool {
    !model.chosen.isEmpty && model.chosen.allSatisfy { $0.status == "Covered" }
  }
  private var canWrite: Bool {
    !model.chosen.isEmpty && model.chosen.allSatisfy { $0.status != "Covered" }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      HStack(spacing: 12) {
        Image(systemName: "captions.bubble.fill").font(.largeTitle).foregroundStyle(.teal)
        VStack(alignment: .leading) {
          Text(model.folder?.lastPathComponent ?? "Subtitler").font(.title2.bold()).lineLimit(1)
          Text(model.folder?.path ?? "Local English subtitles").font(.callout).foregroundStyle(
            .secondary
          ).truncationMode(.middle).lineLimit(1)
        }
        Spacer()
        Button("Folder…", systemImage: "folder") { model.pick() }.disabled(model.busy)
        Button("Scan tracks") { model.run("tags") }.disabled(model.folder == nil || model.busy)
        Button("Detect languages") { model.run("detect") }.buttonStyle(.borderedProminent).disabled(
          model.folder == nil || model.busy)
        Button("Setup", systemImage: "gearshape") { model.showSetup = true }.disabled(model.busy)
      }
      HStack {
        if model.busy {
          if let value = model.progress {
            ProgressView(value: value).frame(width: 100)
          } else {
            ProgressView().controlSize(.small)
          }
        }
        Text(model.message).lineLimit(2).textSelection(.enabled)
        Text(model.detail).foregroundStyle(.secondary).lineLimit(1)
        Spacer()
        if !model.issues.isEmpty { Button("Details") { errors = true } }
        if model.busy { Button("Stop") { model.stop() } }
      }.frame(minHeight: 26)
      Picker("Show", selection: $model.filter) {
        ForEach(model.filters, id: \.self) { key in
          Text("\(key)  \(key=="All" ? model.rows.count : model.rows.filter{$0.status==key}.count)")
            .tag(key)
        }
      }.pickerStyle(.segmented).labelsHidden().onChange(of: model.filter) { model.selected = [] }
      TextField("Search by filename, folder or language code", text: $model.search).textFieldStyle(
        .roundedBorder
      ).onChange(of: model.search) { model.selected = [] }
      if model.rows.isEmpty {
        ContentUnavailableView(
          model.busy ? "Working locally" : "Find videos that need subtitles",
          systemImage: "film.stack",
          description: Text(
            "Choose a folder, then detect languages. Scans leave your videos untouched."))
      } else {
        Table(model.visible, selection: $model.selected) {
          TableColumn("Video") { item in Text(item.title).help(item.path) }
          TableColumn("Status", value: \.status).width(100)
          TableColumn("Finding", value: \.reason).width(min: 215, ideal: 240)
          TableColumn("Folder") { item in
            Text((item.path as NSString).deletingLastPathComponent).truncationMode(.head).help(
              item.path)
          }
        }
      }
      HStack {
        Picker("Audio", selection: $model.track) {
          Text("Single only").tag(0)
          ForEach(1...8, id: \.self) { i in Text("Track \(i)").tag(i) }
        }.frame(width: 150)
        if !compare {
          Picker("Speech", selection: $model.language) {
            Text("Auto").tag("auto")
            ForEach(["en", "es", "fr", "de", "it", "ja", "pt", "zh", "ko", "ru"], id: \.self) {
              code in Text(Locale.current.localizedString(forLanguageCode: code) ?? code).tag(code)
            }
          }.frame(width: 160)
        }
        Spacer()
        Button("Reports") {
          let folder = home.appendingPathComponent("Comparisons")
          if FileManager.default.fileExists(atPath: folder.path) {
            NSWorkspace.shared.open(folder)
          } else {
            model.message = "Select videos in Covered and compare them first"
          }
        }
        Button("Reveal") {
          NSWorkspace.shared.activateFileViewerSelecting(
            model.chosen.map { URL(fileURLWithPath: $0.path) })
        }.disabled(model.chosen.count != 1)
        Button(
          compare ? "Compare (\(model.chosen.count))…" : "Create subtitles (\(model.chosen.count))…"
        ) {
          action = compare ? "audit" : "generate"
          confirm = true
        }.buttonStyle(.borderedProminent).disabled(!compare && !canWrite)
      }.disabled(model.busy)
    }.padding(20).frame(minWidth: 890, minHeight: 540)
      .onDisappear { model.stop() }
      .onAppear { if !model.toolsOK || !model.weightsOK { model.showSetup = true } }
      .alert(
        action == "audit" ? "Compare selected subtitles?" : "Create English subtitles?",
        isPresented: $confirm
      ) {
        Button("Cancel", role: .cancel) {}
        Button("Continue") { model.run(action) }
      } message: {
        Text(
          model.audio + " · "
            + (action == "audit"
              ? "A full audio pass creates a local report and reference subtitles. Original files stay untouched."
              : "Save a new .en.srt beside each selected video. Existing files are skipped."))
      }
      .sheet(isPresented: $model.showSetup) {
        VStack(alignment: .leading, spacing: 16) {
          Text("Local setup").font(.title.bold())
          Text(
            model.toolsOK
              ? "Python, FFmpeg and whisper.cpp are available."
              : "Install Homebrew, then run this command in Terminal and reopen the app.")
          Text(command).font(.body.monospaced()).textSelection(.enabled)
          Divider()
          Text(model.weightsOK ? "Model files found" : "Download the speech models").font(.headline)
          Text(
            "Downloads about 1.23 GB from Hugging Face on first setup. Model checks verify SHA-256 hashes. Video and audio stay on this Mac."
          )
          HStack {
            Button("Close") { model.showSetup = false }
            Spacer()
            Button(model.weightsOK ? "Verify models" : "Download models") {
              model.showSetup = false
              model.run("models")
            }.disabled(!model.toolsOK).buttonStyle(.borderedProminent)
          }
        }.padding(24).frame(width: 490)
      }.sheet(isPresented: $errors) {
        VStack {
          ScrollView { Text(model.issues.joined(separator: "\n")).textSelection(.enabled) }
          Button("Close") { errors = false }
        }.padding().frame(width: 550, height: 350)
      }
  }
}

@main struct Subtitler: App {
  var body: some Scene {
    Window("Subtitler", id: "main") { ContentView() }.defaultSize(width: 1060, height: 660)
  }
}
