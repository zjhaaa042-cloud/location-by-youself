import Foundation

/// 跑道收藏库：持久化到 Documents/saved_tracks.json。
/// 文件本身是可读 JSON，可直接从“文件”App 导出分享。
final class SavedTracksRepository: ObservableObject {
    @Published private(set) var tracks: [SavedTrack] = []

    private let fileURL: URL
    private let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.outputFormatting = [.prettyPrinted, .sortedKeys]
        return e
    }()
    private let decoder = JSONDecoder()

    init(directory: URL? = nil) {
        let dir = directory ?? FileManager.default.urls(
            for: .documentDirectory, in: .userDomainMask
        ).first!
        fileURL = dir.appendingPathComponent("saved_tracks.json")
        load()
    }

    func availableName(basedOn name: String) -> String {
        let names = Set(tracks.map(\.name))
        var candidate = name
        var number = 2
        while names.contains(candidate) {
            candidate = "\(name) \(number)"
            number += 1
        }
        return candidate
    }

    @discardableResult
    func add(_ track: SavedTrack) -> Bool {
        var updated = tracks
        if let index = updated.firstIndex(where: { $0.id == track.id }) {
            var edited = track
            edited.createdAt = updated[index].createdAt
            updated[index] = edited
        } else {
            updated.append(track)
        }
        return persist(updated)
    }

    func delete(atOffsets offsets: IndexSet) {
        var updated = tracks
        updated.remove(atOffsets: offsets)
        persist(updated)
    }

    @discardableResult
    private func persist(_ updated: [SavedTrack]) -> Bool {
        do {
            let data = try encoder.encode(updated)
            try data.write(to: fileURL, options: .atomic)
            tracks = updated
            return true
        } catch {
            return false
        }
    }

    private func load() {
        guard let data = try? Data(contentsOf: fileURL),
              let saved = try? decoder.decode([SavedTrack].self, from: data)
        else { return }
        tracks = saved
    }
}
