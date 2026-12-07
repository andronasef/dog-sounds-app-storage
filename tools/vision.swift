// Apple Vision checker. Usage: vision <image>...   (prints one JSON object per image)
// Compile on demand into a temp dir: swiftc -O vision.swift -o "$TMP/vision"
import Foundation
import Vision
import ImageIO

func analyze(_ path: String) -> [String: Any] {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return ["path": path, "error": "unreadable"] }
    let cls = VNClassifyImageRequest()
    let ani = VNRecognizeAnimalsRequest()
    let face = VNDetectFaceRectanglesRequest()
    let txt = VNRecognizeTextRequest()
    txt.recognitionLevel = .fast
    let h = VNImageRequestHandler(cgImage: img, options: [:])
    try? h.perform([cls, ani, face, txt])
    let labels = (cls.results ?? []).sorted { $0.confidence > $1.confidence }.prefix(15)
        .map { ["id": $0.identifier, "conf": Double($0.confidence)] as [String: Any] }
    let animals = (ani.results ?? []).map { o -> [String: Any] in
        let b = o.boundingBox
        return ["label": o.labels.first?.identifier ?? "", "conf": Double(o.labels.first?.confidence ?? 0),
                "box": [Double(b.origin.x), Double(b.origin.y), Double(b.width), Double(b.height)]]
    }
    let texts = (txt.results ?? []).compactMap { $0.topCandidates(1).first }
        .filter { $0.confidence >= 0.5 }.map { $0.string }
    return ["path": path, "width": img.width, "height": img.height, "labels": labels, "animals": animals,
            "faces": face.results?.count ?? 0, "text": texts]
}

for p in CommandLine.arguments.dropFirst() {
    let d = try! JSONSerialization.data(withJSONObject: analyze(p), options: [.sortedKeys])
    print(String(data: d, encoding: .utf8)!)
}
