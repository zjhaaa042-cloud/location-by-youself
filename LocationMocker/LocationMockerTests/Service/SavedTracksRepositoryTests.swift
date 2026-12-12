import XCTest
@testable import LocationMocker

/// 跑道收藏库（SavedTracksRepository）持久化行为校验
final class SavedTracksRepositoryTests: XCTestCase {

    private var tempDir: URL!

    override func setUpWithError() throws {
        tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("SavedTracksRepositoryTests-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: tempDir)
    }

    private func makeTrack(name: String = "测试操场") -> SavedTrack {
        SavedTrack(
            name: name,
            center: RoutePoint(lat: 39.9042, lon: 116.4074),
            perimeterMeters: 400,
            rotationDegrees: 15.5,
            startOffsetMeters: 120,
            clockwise: false
        )
    }

    /// 写入后重新建库能完整读回（字段级往返一致）
    func testAddAndPersist_roundTrip() {
        let repo = SavedTracksRepository(directory: tempDir)
        let track = makeTrack()
        repo.add(track)

        let reloaded = SavedTracksRepository(directory: tempDir)
        XCTAssertEqual(reloaded.tracks.count, 1)
        let loaded = reloaded.tracks[0]
        XCTAssertEqual(loaded.id, track.id)
        XCTAssertEqual(loaded.name, track.name)
        XCTAssertEqual(loaded.center, track.center)
        XCTAssertEqual(loaded.perimeterMeters, track.perimeterMeters)
        XCTAssertEqual(loaded.rotationDegrees, track.rotationDegrees)
        XCTAssertEqual(loaded.startOffsetMeters, track.startOffsetMeters)
        XCTAssertEqual(loaded.clockwise, track.clockwise)
        XCTAssertEqual(loaded.createdAt.timeIntervalSinceReferenceDate,
                       track.createdAt.timeIntervalSinceReferenceDate, accuracy: 0.001)
    }

    func testEditReplacesSameIDAndPreservesCreationTime() {
        let repo = SavedTracksRepository(directory: tempDir)
        let original = makeTrack()
        repo.add(original)
        var newer = original
        newer.createdAt = .distantFuture
        newer.name = "新名称"
        newer.perimeterMeters = 200
        newer.rotationDegrees = 90
        repo.add(newer)

        XCTAssertEqual(repo.tracks.count, 1)
        XCTAssertEqual(repo.tracks[0].perimeterMeters, 200)
        XCTAssertEqual(repo.tracks[0].rotationDegrees, 90)
        XCTAssertEqual(repo.tracks[0].createdAt, original.createdAt)
        XCTAssertEqual(repo.tracks[0].name, newer.name)
    }

    func testSeparateTracksWithSameNameSurviveReloadAndExportSeparately() {
        let repo = SavedTracksRepository(directory: tempDir)
        let first = makeTrack(name: "操场 A/B")
        var second = makeTrack(name: first.name)
        second.center = RoutePoint(lat: 30, lon: 120)
        repo.add(first)
        repo.add(second)
        let reloaded = SavedTracksRepository(directory: tempDir)
        XCTAssertEqual(reloaded.tracks.map(\.id), [first.id, second.id])
        XCTAssertNotEqual(first.exportFileName, second.exportFileName)
        XCTAssertFalse(first.exportFileName.contains("/"))
        XCTAssertEqual(first.exportFileName, reloaded.tracks[0].exportFileName)
    }

    func testDefaultTrackNameSkipsExistingNames() {
        let repo = SavedTracksRepository(directory: tempDir)
        let base = "自定义跑道"
        XCTAssertEqual(repo.availableName(basedOn: base), base)
        repo.add(makeTrack(name: base))
        repo.add(makeTrack(name: "\(base) 2"))
        XCTAssertEqual(repo.availableName(basedOn: base), "\(base) 3")
    }

    func testPreviouslySavedTrackCanBeEditedWithoutDuplicatingIt() throws {
        let old = #"[{"id":"1862A788-D3C9-482D-82A7-C68D17D324F9","name":"自定义跑道","center":{"lat":30,"lon":120},"perimeterMeters":400,"rotationDegrees":0,"startOffsetMeters":0,"clockwise":true,"createdAt":123}]"#
        try Data(old.utf8).write(to: tempDir.appendingPathComponent("saved_tracks.json"))
        let repo = SavedTracksRepository(directory: tempDir)
        var edited = try XCTUnwrap(repo.tracks.first)
        edited.rotationDegrees = 90
        XCTAssertTrue(repo.add(edited))
        XCTAssertEqual(SavedTracksRepository(directory: tempDir).tracks, [edited])
    }

    /// 不同名跑道各自保留
    func testAdd_differentNamesAppends() {
        let repo = SavedTracksRepository(directory: tempDir)
        repo.add(makeTrack(name: "操场 A"))
        repo.add(makeTrack(name: "操场 B"))
        XCTAssertEqual(repo.tracks.map(\.name), ["操场 A", "操场 B"])
    }

    /// 删除后同样落盘
    func testDelete_persists() {
        let repo = SavedTracksRepository(directory: tempDir)
        repo.add(makeTrack(name: "操场 A"))
        repo.add(makeTrack(name: "操场 B"))
        repo.delete(atOffsets: IndexSet(integer: 0))

        XCTAssertEqual(repo.tracks.map(\.name), ["操场 B"])
        let reloaded = SavedTracksRepository(directory: tempDir)
        XCTAssertEqual(reloaded.tracks.map(\.name), ["操场 B"])
    }

    /// 存档文件损坏时回退为空库而不是崩溃
    func testLoad_corruptedFileFallsBackToEmpty() throws {
        try "not json".write(to: tempDir.appendingPathComponent("saved_tracks.json"),
                             atomically: true, encoding: .utf8)
        let repo = SavedTracksRepository(directory: tempDir)
        XCTAssertTrue(repo.tracks.isEmpty)
    }
}

final class RouteSettingsPersistenceTests: XCTestCase {
    @MainActor
    func testSpeedBoundsAgreeBetweenSavedSettingsRouteAndTrack() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set(Data(#"{"speedKmh":0}"#.utf8), forKey: "saved_settings")
        let model = MainViewModel(settingsRepo: SettingsRepository(defaults: defaults))
        XCTAssertEqual(model.effectiveSpeedKmh, 5)
        model.updateSpeed(30)
        XCTAssertEqual(model.effectiveSpeedKmh, 30)
        model.updateSpeed(.nan)
        XCTAssertEqual(model.speedKmh, 30)
        model.updateSpeed(200)
        XCTAssertEqual(model.effectiveSpeedKmh, 120)
        model.updateSpeed(0)
        XCTAssertEqual(model.effectiveSpeedKmh, 5)

        model.routeProfile = .trackRunning
        XCTAssertEqual(model.effectiveSpeedKmh, 6)
        model.updateSpeed(30)
        XCTAssertEqual(model.effectiveSpeedKmh, 12)
        model.saveSettings()
        XCTAssertEqual(SettingsRepository(defaults: defaults).settings.speedKmh, 12)
        let config = SimulationConfig(points: [], speedKmh: 30, mode: .once, routeProfile: .trackRunning)
        XCTAssertEqual(config.speedKmh, 12)
    }

    @MainActor
    func testRouteEditsPersistWithoutReopeningSettings() throws {
        let suite = "RouteSettingsTests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let first = RoutePoint(lat: 30, lon: 120)
        let second = RoutePoint(lat: 31, lon: 121)
        let viewModel = MainViewModel(settingsRepo: SettingsRepository(defaults: defaults))
        viewModel.routeProfile = .trackRunning
        viewModel.saveSettings()
        viewModel.markers = [first, second]
        viewModel.markers.removeFirst()
        let restored = MainViewModel(settingsRepo: SettingsRepository(defaults: defaults))
        XCTAssertEqual(restored.markers, [second])
        XCTAssertEqual(restored.routePolyline, [second])
        XCTAssertEqual(restored.routeProfile, .trackRunning)
        restored.clearMarkers()
        XCTAssertTrue(SettingsRepository(defaults: defaults).settings.points.isEmpty)
    }

    func testMissingRouteProfileKeepsOldPoints() throws {
        let json = #"{"points":[{"lat":30,"lon":120}],"playbackMode":"PingPong"}"#
        let decoded = try JSONDecoder().decode(SavedSettings.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.routeProfile, .manual)
        XCTAssertEqual(decoded.playbackMode, .pingPong)
        XCTAssertEqual(decoded.points, [RoutePoint(lat: 30, lon: 120)])
    }
}
