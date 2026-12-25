import Foundation
import Vision
import ImageIO

let args = CommandLine.arguments
if args.count < 2 { fputs("usage: ocr image [lang...]\n", stderr); exit(2) }
let url = URL(fileURLWithPath: args[1]) as CFURL
guard let source = CGImageSourceCreateWithURL(url, nil), let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    fputs("cannot read image\n", stderr); exit(3)
}
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.usesLanguageCorrection = false
// Only need digits and mm:ss for the playback countdown. Limiting the language
// pack makes each periodic read notably cheaper on a long recording.
req.recognitionLanguages = ["en-US"]
if args.count > 2 { req.recognitionLanguages = Array(args.dropFirst(2)) }
let handler = VNImageRequestHandler(cgImage: image, options: [:])
do { try handler.perform([req]) } catch { fputs("ocr error: \(error)\n", stderr); exit(4) }
for result in req.results ?? [] {
    if let candidate = result.topCandidates(1).first {
        let b = result.boundingBox
        print(String(format: "%.3f\t%.3f\t%.3f\t%.3f\t%@", b.minX, b.minY, b.width, b.height, candidate.string))
    }
}
