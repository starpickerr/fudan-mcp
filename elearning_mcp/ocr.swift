import Foundation
import Vision
import ImageIO

do {
    let url = URL(fileURLWithPath: CommandLine.arguments[1])
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateThumbnailAtIndex(src, 0, [
              kCGImageSourceCreateThumbnailFromImageAlways: true,
              kCGImageSourceCreateThumbnailWithTransform: true,
              kCGImageSourceThumbnailMaxPixelSize: 4096
          ] as CFDictionary) else { exit(2) }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    for result in request.results ?? [] {
        if let line = result.topCandidates(1).first { print(line.string) }
    }
} catch { exit(1) }
