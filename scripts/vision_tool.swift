// vision_tool.swift — macOS Vision OCR / 前景抠图
// 编译: swiftc -O vision_tool.swift -o vision_tool
// 用法:
//   ./vision_tool ocr <img>            输出纯文本
//   ./vision_tool ocrbox <img>         输出带坐标的 JSON
//   ./vision_tool cutout <img> <out.png>  前景抠图（透明背景 PNG）
import Foundation
import Vision
import CoreImage
import AppKit

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: vision_tool <ocr|ocrbox|cutout> <image> [out.png]\n".data(using: .utf8)!)
    exit(2)
}
let cmd = args[1]
let inPath = args[2]

func loadImage(_ p: String) -> CGImage? {
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: p)),
          let src = CGImageSourceCreateWithData(data as CFData, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
    return img
}

func runOCR(_ img: CGImage, withBoxes: Bool) {
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = false
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    do { try handler.perform([req]) } catch {
        FileHandle.standardError.write("ocr failed: \(error)\n".data(using: .utf8)!)
        exit(1)
    }
    guard let obs = req.results else { return }
    if withBoxes {
        var out: [[String: Any]] = []
        for o in obs {
            guard let c = o.topCandidates(1).first else { continue }
            let bb = o.boundingBox
            out.append([
                "text": c.string,
                "confidence": c.confidence,
                "x": bb.origin.x, "y": bb.origin.y,
                "w": bb.size.width, "h": bb.size.height,
            ])
        }
        if let d = try? JSONSerialization.data(withJSONObject: out, options: [.prettyPrinted]) {
            FileHandle.standardOutput.write(d)
            FileHandle.standardOutput.write("\n".data(using: .utf8)!)
        }
    } else {
        for o in obs {
            if let c = o.topCandidates(1).first { print(c.string) }
        }
    }
}

func runCutout(_ img: CGImage, outPath: String) {
    let req = VNGenerateForegroundInstanceMaskRequest()
    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    do { try handler.perform([req]) } catch {
        FileHandle.standardError.write("cutout failed: \(error)\n".data(using: .utf8)!)
        exit(1)
    }
    guard let result = req.results?.first else {
        FileHandle.standardError.write("no foreground found\n".data(using: .utf8)!)
        exit(1)
    }
    let maskPB: CVPixelBuffer
    do {
        maskPB = try result.generateScaledMaskForImage(forInstances: result.allInstances, from: handler)
    } catch {
        FileHandle.standardError.write("mask failed: \(error)\n".data(using: .utf8)!)
        exit(1)
    }
    let ci = CIImage(cgImage: img)
    let maskCI = CIImage(cvPixelBuffer: maskPB)
    let filter = CIFilter(name: "CIBlendWithMask")!
    filter.setValue(ci, forKey: kCIInputImageKey)
    filter.setValue(CIImage.empty(), forKey: kCIInputBackgroundImageKey)
    filter.setValue(maskCI, forKey: kCIInputMaskImageKey)
    guard let output = filter.outputImage else {
        FileHandle.standardError.write("blend failed\n".data(using: .utf8)!)
        exit(1)
    }
    let ctx = CIContext()
    guard let cgOut = ctx.createCGImage(output, from: ci.extent) else {
        FileHandle.standardError.write("render failed\n".data(using: .utf8)!)
        exit(1)
    }
    let rep = NSBitmapImageRep(cgImage: cgOut)
    guard let png = rep.representation(using: .png, properties: [:]) else {
        FileHandle.standardError.write("encode failed\n".data(using: .utf8)!)
        exit(1)
    }
    try? png.write(to: URL(fileURLWithPath: outPath))
    print(outPath)
}

guard let img = loadImage(inPath) else {
    FileHandle.standardError.write("cannot load image: \(inPath)\n".data(using: .utf8)!)
    exit(2)
}
switch cmd {
case "ocr": runOCR(img, withBoxes: false)
case "ocrbox": runOCR(img, withBoxes: true)
case "cutout":
    guard args.count >= 4 else { exit(2) }
    runCutout(img, outPath: args[3])
default:
    exit(2)
}
