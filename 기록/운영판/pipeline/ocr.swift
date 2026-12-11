// 사람별 가슴 영역을 Apple Vision으로 읽는다. 입력: JSONL(사진 1장당 1줄), 출력: JSONL(얼굴 1개당 1줄)
import Foundation
import Vision
import ImageIO
import CoreGraphics

struct Roi: Codable { let key: String; let x, y, w, h: Double }
struct Job: Codable { let photo_id: String; let path: String; let rois: [Roi] }
struct Line: Codable { let text: String; let conf: Double; let alts: [String]; let x, y, w, h: Double; let rot: Int }
struct Out: Codable { let key: String; let lines: [Line] }

func load(_ path: String) -> CGImage? {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let src = CGImageSourceCreateWithURL(url, nil),
          let p = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
          let w = p[kCGImagePropertyPixelWidth] as? Int, let h = p[kCGImagePropertyPixelHeight] as? Int else { return nil }
    let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                 kCGImageSourceCreateThumbnailWithTransform: true,
                                 kCGImageSourceThumbnailMaxPixelSize: max(w, h)]
    return CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary)
}

func upscaled(_ im: CGImage) -> CGImage {
    let target = 1100.0
    let s = min(3.0, target / Double(max(im.width, im.height)))
    if s <= 1.05 { return im }
    let w = Int(Double(im.width) * s), h = Int(Double(im.height) * s)
    guard let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return im }
    c.interpolationQuality = .high
    c.draw(im, in: CGRect(x: 0, y: 0, width: w, height: h))
    return c.makeImage() ?? im
}

func read(_ im: CGImage, rot: Int = 0) -> [Line] {
    var target = im
    let w = Double(im.width), h = Double(im.height)
    let t = Double(rot) * .pi / 180
    var cw = w, ch = h
    if rot != 0 {
        cw = (abs(cos(t)) * w + abs(sin(t)) * h).rounded()
        ch = (abs(sin(t)) * w + abs(cos(t)) * h).rounded()
        guard let c = CGContext(data: nil, width: Int(cw), height: Int(ch), bitsPerComponent: 8, bytesPerRow: 0,
                                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return [] }
        c.interpolationQuality = .high
        c.translateBy(x: cw / 2, y: ch / 2)
        c.rotate(by: t)
        c.translateBy(x: -w / 2, y: -h / 2)
        c.draw(im, in: CGRect(x: 0, y: 0, width: w, height: h))
        guard let made = c.makeImage() else { return [] }
        target = made
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["ko-KR", "en-US"]
    req.usesLanguageCorrection = false   // 이름은 사전 단어가 아니므로 교정을 끈다
    try? VNImageRequestHandler(cgImage: target, options: [:]).perform([req])
    return (req.results ?? []).compactMap { o in
        let c = o.topCandidates(3)
        guard let top = c.first else { return nil }
        let b = o.boundingBox
        // 돌린 이미지의 글자 위치를 원래 좌표로 되돌린다
        let px = (b.midX * cw - cw / 2), py = (b.midY * ch - ch / 2)
        let ox = cos(t) * px + sin(t) * py + w / 2, oy = -sin(t) * px + cos(t) * py + h / 2
        let bw = b.width * cw / w, bh = b.height * ch / h
        return Line(text: top.string, conf: Double(top.confidence), alts: c.dropFirst().map { $0.string },
                    x: ox / w - bw / 2, y: 1 - oy / h - bh / 2, w: bw, h: bh, rot: rot)
    }
}

func hasHangul(_ lines: [Line]) -> Bool {
    lines.contains { $0.text.unicodeScalars.contains { $0.value >= 0xAC00 && $0.value <= 0xD7A3 } }
}

let args = CommandLine.arguments
guard args.count == 3, let data = FileManager.default.contents(atPath: args[1]), let text = String(data: data, encoding: .utf8) else {
    FileHandle.standardError.write("usage: ocr jobs.jsonl out.jsonl\n".data(using: .utf8)!); exit(2)
}
let jobs = text.split(separator: "\n").compactMap { try? JSONDecoder().decode(Job.self, from: Data($0.utf8)) }
FileManager.default.createFile(atPath: args[2], contents: nil)
let out = FileHandle(forWritingAtPath: args[2])!
let lock = NSLock()
let enc = JSONEncoder()
var finished = 0
DispatchQueue.concurrentPerform(iterations: jobs.count) { i in
    autoreleasepool {
        let job = jobs[i]
        guard let im = load(job.path) else { return }
        let W = Double(im.width), H = Double(im.height)
        for r in job.rois {
            let rect = CGRect(x: r.x * W, y: r.y * H, width: r.w * W, height: r.h * H).integral
            guard let crop = im.cropping(to: rect) else { continue }
            let big = upscaled(crop)
            var lines = read(big)
            if !hasHangul(lines) {   // 글자를 못 읽었으면 명찰이 기울었을 수 있어 돌려서 다시 읽는다
                for angle in [-20, 20] {
                    let more = read(big, rot: angle)
                    if hasHangul(more) { lines += more; break }
                }
            }
            if let d = try? enc.encode(Out(key: r.key, lines: lines)) {
                lock.lock(); out.write(d); out.write("\n".data(using: .utf8)!); lock.unlock()
            }
        }
        lock.lock(); finished += 1
        if finished % 50 == 0 { print("  OCR \(finished)/\(jobs.count)"); fflush(stdout) }
        lock.unlock()
    }
}
out.closeFile()
