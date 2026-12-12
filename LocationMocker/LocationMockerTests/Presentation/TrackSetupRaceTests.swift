import XCTest
import UIKit
@testable import LocationMocker

final class TrackSetupRaceTests: XCTestCase {
    @MainActor
    func testReplacementRouteAdvancesWhileDraggingWithoutPublishingIdle() throws {
        let engine = SimulationEngine()
        defer { engine.stop() }
        let first = RoutePoint(lat: 39.92, lon: 116.42)
        engine.startFixed(point: first)
        var states: [SimulationState] = []
        let observation = engine.$state.sink { states.append($0) }
        defer { observation.cancel() }
        engine.startRoute(config: SimulationConfig(points: [first, RoutePoint(lat: 39.93, lon: 116.42)],
                                                   speedKmh: 36, mode: .once, updateIntervalMs: 100))

        // 手指持续拖动时，主循环处在 tracking 模式。
        let deadline = Date().addingTimeInterval(2)
        while (engine.currentPoint == nil || engine.currentPoint == first), Date() < deadline {
            RunLoop.main.run(mode: .tracking, before: deadline)
        }
        XCTAssertTrue(try XCTUnwrap(engine.progress).isRoute)
        XCTAssertNotEqual(engine.currentPoint, first)
        XCTAssertFalse(states.contains(.idle))
    }

    @MainActor
    func testCancelledConnectionAwaitsCleanupAndDoesNotStartPlayback() async throws {
        var current = true
        var events: [String] = []
        try await MainViewModel.completeStart(isCurrent: { current }, start: {
            events.append("connect")
            current = false
        }, clear: {
            await Task.yield()
            events.append("clear")
        }, onReady: {
            events.append("play")
        })
        XCTAssertEqual(events, ["connect", "clear"])

        try await MainViewModel.completeStart(isCurrent: { false }, start: {
            XCTFail("Cancelled before the handshake")
        }, clear: { XCTFail("Nothing was injected") }, onReady: { XCTFail("Cancelled") })
    }

    @MainActor
    func testPendingSearchCannotReplaceNewTrackSelectionOrEdits() async throws {
        var searchResponse: ((TrackDetectionResult) -> Void)?
        var analysisResponses: [(TrackShapeEstimate?) -> Void] = []
        let model = MainViewModel(findTracks: { _, completion in
            searchResponse = completion
        }, analyzeTrack: { _, _, completion in
            analysisResponses.append(completion)
        })
        let candidate = TrackCandidate(name: "B", center: RoutePoint(lat: 30.2, lon: 120.1))
        let scored = ScoredTrackCandidate(candidate: candidate, score: 100)
        model.detectNearbyTrack()
        model.selectTrackCandidate(scored)
        try XCTUnwrap(searchResponse)(.notFound(reason: "stale"))
        await withCheckedContinuation { continuation in
            DispatchQueue.main.async { continuation.resume() }
        }
        XCTAssertNil(model.alertMessage)
        XCTAssertTrue(model.isAnalyzingTrackShape)
        model.setTrackPerimeter(300)
        model.setTrackStartOffset(35)
        let manualPreview = model.trackPreview
        let estimate = TrackShapeEstimate(rotationDegrees: 35, perimeterMeters: 400,
                                          centerOffsetEastMeters: 35, centerOffsetNorthMeters: 30,
                                          maskPixelCount: 100)
        try XCTUnwrap(analysisResponses.first)(estimate)
        XCTAssertEqual(model.trackPerimeterMeters, 300)
        XCTAssertEqual(model.trackStartOffsetMeters, 35)
        XCTAssertEqual(model.trackPreview, manualPreview)
        XCTAssertFalse(model.isAnalyzingTrackShape)
    }

    @MainActor
    func testLateSnapshotDoesNotCompleteNextAimingSession() throws {
        var callbacks: [(TrackShapeEstimate?) -> Void] = []
        let model = MainViewModel(analyzeTrack: { _, _, completion in callbacks.append(completion) })
        model.beginTrackAiming()
        model.generateTrackAtMapCenter()
        model.cancelTrackSetup()
        model.beginTrackAiming()
        model.generateTrackAtMapCenter()
        XCTAssertEqual(callbacks.count, 2)
        try XCTUnwrap(callbacks.first)(nil)
        XCTAssertTrue(model.isAnalyzingTrackShape)
        XCTAssertEqual(model.trackSetupMode, .aiming)
        try XCTUnwrap(callbacks.last)(nil)
        XCTAssertFalse(model.isAnalyzingTrackShape)
        XCTAssertEqual(model.trackSetupMode, .adjusting)
    }
}
