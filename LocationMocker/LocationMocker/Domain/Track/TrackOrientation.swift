import Foundation

enum TrackOrientation: String, Codable, CaseIterable {
    case vertical = "Vertical"
    case horizontal = "Horizontal"

    var rotationDegrees: Double { self == .vertical ? 90 : 0 }
}
