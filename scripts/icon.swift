// Draws the Sprint app's icon and packs app/Sprint.icns (the one install.sh puts in the app; the
// repo keeps the result, so a user's Mac needs no compiler). Run it after changing the drawing:
//
//   swift scripts/icon.swift app/Sprint.icns
//
// Cubiii, amber, leaning into a dash with speed lines, on the Cubi app icon's dark tile. Each size
// is drawn at its own pixel size (no downscaling), with CoreGraphics only: nothing is shown and no
// app is started. Sizes stop at 256 px (128 pt @2x, the Dock's largest), which keeps the zip small;
// Finder scales up from that past 128 pt. On the same macOS version the same drawing gives the same
// bytes (checked on 26.6), so a run there reproduces the repo's file.
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

struct RGB {
    var r, g, b: CGFloat
    init(_ hex: UInt32) { self.init(CGFloat((hex >> 16) & 0xFF) / 255, CGFloat((hex >> 8) & 0xFF) / 255, CGFloat(hex & 0xFF) / 255) }
    init(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) { self.r = r; self.g = g; self.b = b }
    func mix(_ o: RGB, _ t: CGFloat) -> RGB { RGB(r + (o.r - r) * t, g + (o.g - g) * t, b + (o.b - b) * t) }
    func cg(_ a: CGFloat = 1) -> CGColor { CGColor(srgbRed: r, green: g, blue: b, alpha: a) }
}

let white = RGB(1, 1, 1), black = RGB(0, 0, 0)
let ink = RGB(0.08, 0.09, 0.14)
let amber = RGB(0xF5A524)
let space = CGColorSpace(name: CGColorSpace.sRGB)!

func roundedRect(_ r: CGRect, _ radius: CGFloat) -> CGPath {
    CGPath(roundedRect: r, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

func fillVertical(_ c: CGContext, _ path: CGPath, _ colors: [RGB], _ r: CGRect) {
    c.saveGState()
    c.addPath(path)
    c.clip()
    let g = CGGradient(colorsSpace: space, colors: colors.map { $0.cg() } as CFArray, locations: nil)!
    c.drawLinearGradient(g, start: CGPoint(x: r.midX, y: r.minY), end: CGPoint(x: r.midX, y: r.maxY), options: [])
    c.restoreGState()
}

func fill(_ c: CGContext, _ path: CGPath, _ color: CGColor) {
    c.addPath(path)
    c.setFillColor(color)
    c.fillPath()
}

/// The icon on a 1024-unit canvas, top-left origin.
func draw(_ c: CGContext) {
    let tile = CGRect(x: 41, y: 41, width: 942, height: 942)
    fillVertical(c, roundedRect(tile, 1024 * 0.22 - 41), [RGB(0.13, 0.14, 0.19), RGB(0.05, 0.05, 0.08)], tile)

    for (y, x, length) in [(400.0, 150.0, 190.0), (520.0, 110.0, 250.0), (640.0, 170.0, 170.0)] {
        fill(c, roundedRect(CGRect(x: x, y: y - 22, width: length, height: 44), 22), white.cg(0.85))
    }

    // Cubiii as Cubi draws it: body gradient, inner rim, highlight, pill eyes looking ahead.
    let body = CGRect(x: 360, y: 290, width: 500, height: 500)
    let w = body.width, h = body.height
    c.saveGState()
    c.translateBy(x: body.midX, y: body.midY)
    c.rotate(by: 0.16)
    c.translateBy(x: -body.midX, y: -body.midY)
    let outline = roundedRect(body, w * 0.28)
    fillVertical(c, outline, [amber.mix(white, 0.18), amber, amber.mix(black, 0.12)], body)
    c.saveGState()
    c.addPath(outline)
    c.clip()
    c.addPath(outline)
    c.setStrokeColor(black.cg(0.18))
    c.setLineWidth(w * 0.12)
    c.strokePath()
    fill(c, roundedRect(CGRect(x: body.minX + w * 0.12, y: body.minY + h * 0.08, width: w * 0.28, height: h * 0.12), h * 0.06), white.cg(0.28))
    c.restoreGState()
    let eyeW = w * 0.16, eyeH = h * 0.22, eyeY = body.midY - h * 0.045
    for x in [body.midX - w * 0.14, body.midX + w * 0.26] {
        fill(c, roundedRect(CGRect(x: x - eyeW / 2, y: eyeY - eyeH / 2, width: eyeW, height: eyeH), eyeW / 2), ink.cg())
    }
    c.restoreGState()
}

func writePNG(pixels: Int, to url: URL) throws {
    guard let c = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8, bytesPerRow: 0, space: space,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { throw Failure("沒辦法建 \(pixels) px 的畫布") }
    let scale = CGFloat(pixels) / 1024
    c.translateBy(x: 0, y: CGFloat(pixels))
    c.scaleBy(x: scale, y: -scale)
    draw(c)
    guard let image = c.makeImage(),
          let out = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) else { throw Failure("沒辦法寫 \(url.path)") }
    CGImageDestinationAddImage(out, image, nil)
    guard CGImageDestinationFinalize(out) else { throw Failure("沒辦法寫 \(url.path)") }
}

struct Failure: Error, CustomStringConvertible {
    let description: String
    init(_ d: String) { description = d }
}

func main() throws {
    guard CommandLine.arguments.count == 2 else { throw Failure("用法：swift scripts/icon.swift <輸出的 .icns>") }
    let icns = URL(fileURLWithPath: CommandLine.arguments[1])
    let work = FileManager.default.temporaryDirectory.appendingPathComponent("sprint-icon-\(UUID().uuidString)")
    let set = work.appendingPathComponent("Sprint.iconset")
    try FileManager.default.createDirectory(at: set, withIntermediateDirectories: true)
    for points in [16, 32, 128] {
        try writePNG(pixels: points, to: set.appendingPathComponent("icon_\(points)x\(points).png"))
        try writePNG(pixels: points * 2, to: set.appendingPathComponent("icon_\(points)x\(points)@2x.png"))
    }
    let iconutil = Process()
    iconutil.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
    iconutil.arguments = ["-c", "icns", set.path, "-o", icns.path]
    try iconutil.run()
    iconutil.waitUntilExit()
    guard iconutil.terminationStatus == 0 else { throw Failure("iconutil 失敗（\(iconutil.terminationStatus)），畫好的圖留在 \(set.path)") }
    try FileManager.default.removeItem(at: work)
    print("寫好 \(icns.path)")
}

do {
    try main()
} catch {
    FileHandle.standardError.write(Data("\(error)\n".utf8))
    exit(1)
}
