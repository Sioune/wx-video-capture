import Foundation
import CoreGraphics
import AppKit

// Lists only on-screen, ordinary windows owned by the Mac WeChat app.
// Used by 视频号取片器 so that a capture records the chosen window, not the desktop.
let targetBundle = "com.tencent.xinWeChat"
let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
let infos = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] ?? []
var rows: [[String: Any]] = []

for info in infos {
    guard let pid = info[kCGWindowOwnerPID as String] as? Int32,
          let app = NSRunningApplication(processIdentifier: pid),
          app.bundleIdentifier == targetBundle else { continue }
    let layer = info[kCGWindowLayer as String] as? Int ?? 0
    if layer != 0 { continue }
    let number = info[kCGWindowNumber as String] as? Int ?? 0
    let alpha = info[kCGWindowAlpha as String] as? Double ?? 1.0
    let bounds = info[kCGWindowBounds as String] as? [String: Any] ?? [:]
    let width = bounds["Width"] as? Double ?? 0
    let height = bounds["Height"] as? Double ?? 0
    let x = bounds["X"] as? Double ?? 0
    let y = bounds["Y"] as? Double ?? 0
    if number <= 0 || width < 160 || height < 120 || alpha <= 0.01 { continue }
    let title = info[kCGWindowName as String] as? String ?? ""
    rows.append([
        "id": number,
        "title": title,
        "width": width,
        "height": height,
        "x": x,
        "y": y,
        "area": width * height,
        "pid": Int(pid)
    ])
}

rows.sort { ($0["area"] as? Double ?? 0) > ($1["area"] as? Double ?? 0) }
let data = try JSONSerialization.data(withJSONObject: rows, options: [])
if let text = String(data: data, encoding: .utf8) {
    print(text)
} else {
    fputs("failed to encode window list\n", stderr)
    exit(1)
}
