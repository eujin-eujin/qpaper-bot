// Tiny PDF helper built on macOS PDFKit (no installs).
// Build:  swiftc -O downloader/pdftool.swift -o downloader/bin/pdftool
// Usage:  pdftool pages <pdf>                       -> page count
//         pdftool text <pdf> [maxPages]             -> JSON list of page texts
//         pdftool extract <pdf> <out.pdf> <from> <to>   (1-based, inclusive)
import Foundation
import PDFKit
import AppKit

func fail(_ m: String) -> Never {
    FileHandle.standardError.write((m + "\n").data(using: .utf8)!)
    exit(1)
}

let a = CommandLine.arguments
guard a.count >= 3 else { fail("usage: pdftool pages|text|extract <pdf> ...") }
guard let doc = PDFDocument(url: URL(fileURLWithPath: a[2])) else { fail("cannot open \(a[2])") }
if doc.isLocked && !doc.unlock(withPassword: "") { fail("locked pdf") }

switch a[1] {
case "pages":
    print(doc.pageCount)
case "text":
    let n = a.count > 3 ? min(Int(a[3]) ?? doc.pageCount, doc.pageCount) : doc.pageCount
    var pages: [String] = []
    for i in 0..<n { pages.append(doc.page(at: i)?.string ?? "") }
    let data = try! JSONSerialization.data(withJSONObject: pages)
    FileHandle.standardOutput.write(data)
case "extract":
    guard a.count >= 6, let from = Int(a[4]), let to = Int(a[5]), from >= 1, to >= from else { fail("extract <pdf> <out> <from> <to>") }
    let out = PDFDocument()
    for i in (from - 1)..<min(to, doc.pageCount) {
        if let p = doc.page(at: i)?.copy() as? PDFPage { out.insert(p, at: out.pageCount) }
    }
    if !out.write(to: URL(fileURLWithPath: a[3])) { fail("write failed") }
case "render":
    // pdftool render <pdf> <outdir> [maxSide=1568] [first] [last]  -> outdir/p001.jpg ...
    guard a.count >= 4 else { fail("render <pdf> <outdir> [maxSide] [first] [last]") }
    let outDir = URL(fileURLWithPath: a[3])
    try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
    let side = a.count > 4 ? CGFloat(Double(a[4]) ?? 1568) : 1568
    let first = a.count > 5 ? max(Int(a[5]) ?? 1, 1) : 1
    let last = a.count > 6 ? min(Int(a[6]) ?? doc.pageCount, doc.pageCount) : doc.pageCount
    if first > last { break }
    for i in first...last {
        guard let page = doc.page(at: i - 1) else { continue }
        let box = page.bounds(for: .mediaBox)
        let rot = page.rotation % 180 != 0
        let w = rot ? box.height : box.width, h = rot ? box.width : box.height
        let scale = side / max(w, h)
        let img = page.thumbnail(of: CGSize(width: w * scale, height: h * scale), for: .mediaBox)
        guard let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
              let jpg = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.8]) else { continue }
        try? jpg.write(to: outDir.appendingPathComponent(String(format: "p%03d.jpg", i)))
    }
default:
    fail("unknown command \(a[1])")
}
