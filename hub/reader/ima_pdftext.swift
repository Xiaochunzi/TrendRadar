import Foundation
import PDFKit
let args = CommandLine.arguments
guard args.count == 3, let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else { exit(2) }
var pages: [String] = []
for i in 0..<doc.pageCount {
    pages.append("\n[PDF页序 \(i+1)]\n" + (doc.page(at: i)?.string ?? "[本页无文字层]"))
}
do { try pages.joined(separator: "\n").write(toFile: args[2], atomically: true, encoding: .utf8) }
catch { exit(3) }
