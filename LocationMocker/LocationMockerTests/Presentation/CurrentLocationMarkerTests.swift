import XCTest
import MapKit
import SwiftUI
@testable import LocationMocker

final class CurrentLocationMarkerTests: XCTestCase {
    /// 仅在已配对、开启回环 VPN 的真机上显式运行。测试会临时改变系统位置。
    @MainActor
    func testDiagnosticDismissalAndRouteHandoffOnDevice() async throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["VERIFY_DIAGNOSTIC_HANDOFF"] == "1",
                          "使用 TEST_RUNNER_VERIFY_DIAGNOSTIC_HANDOFF=1 启用真机注入测试")
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let model = MainViewModel(settingsRepo: SettingsRepository(defaults: defaults))
        let manager = model.injectionManager
        addTeardownBlock {
            await model.engine.stop()
            await manager.clearInjectedLocationAndWait()
        }
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        let panel = UIHostingController(rootView: ControlPanelView().environmentObject(model))
        window.rootViewController = panel
        window.isHidden = false
        defer { window.isHidden = true }
        let diagnostic = UIHostingController(rootView: DiagnosticView(manager: manager))
        panel.present(diagnostic, animated: false)
        manager.startDiagnostic()
        try await waitForCondition { model.isHoldingDiagnosticLocation }
        diagnostic.dismiss(animated: false)
        try await waitForCondition {
            if case .succeeded = manager.phase { return diagnostic.presentingViewController == nil }
            return false
        }
        XCTAssertTrue(model.isHoldingDiagnosticLocation)
        XCTAssertTrue(model.showsSimulationControls)
        XCTAssertFalse(model.simulationControlsLocked)
        XCTAssertNotNil(model.currentLocation)

        model.markers = [RoutePoint(lat: 39.92, lon: 116.42), RoutePoint(lat: 39.93, lon: 116.42)]
        model.updateSpeed(7.2)
        model.startRouteSimulation()
        try await waitForCondition {
            if case .succeeded = manager.phase { return model.engine.progress != nil }
            return false
        }
        XCTAssertEqual(model.simulationState, .running)
        XCTAssertTrue(model.isRemoteInjectionActive)
        XCTAssertFalse(model.isHoldingDiagnosticLocation)
        XCTAssertEqual(try XCTUnwrap(model.engine.progress).speedMetersPerSecond, 2, accuracy: 0.01)
        model.updateSpeed(10.8)
        try await waitForCondition { (model.engine.progress?.speedMetersPerSecond ?? 0) > 2.9 }
        XCTAssertEqual(try XCTUnwrap(model.engine.progress).speedMetersPerSecond, 3, accuracy: 0.01)

        model.stopSimulation()
        try await waitForCondition { !model.isClearingLocation }
        XCTAssertEqual(manager.phase, .idle)
        XCTAssertFalse(model.isRemoteInjectionActive)
        XCTAssertFalse(model.showsSimulationControls)
        XCTAssertNotNil(model.currentLocation)
    }

    @MainActor
    private func waitForCondition(file: StaticString = #filePath, line: UInt = #line,
                                  _ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(20)
        while !condition(), ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(100))
        }
        XCTAssertTrue(condition(), "等待真机状态超时", file: file, line: line)
    }

    @MainActor
    func testStoppingSimulationRemovesLastSimulatedLocation() async {
        let model = MainViewModel()
        let point = RoutePoint(lat: 48.8566, lon: 2.3522)
        model.engine.state = .running
        model.engine.progress = SimulationProgress(point: point, speedMetersPerSecond: 0,
                                                   bearingDegrees: 0, isRoute: false)
        await drainMainQueue()
        XCTAssertEqual(model.currentLocation, point)

        model.engine.stop()
        await drainMainQueue()
        XCTAssertNil(model.currentLocation)
    }

    @MainActor
    func testRestoredLocationSurvivesEngineStopAndMovesRenderedMap() async throws {
        let model = MainViewModel()
        model.engine.state = .paused
        let previous = RoutePoint(lat: 48.8566, lon: 2.3522)
        model.engine.progress = SimulationProgress(point: previous, speedMetersPerSecond: 0,
                                                  bearingDegrees: 0, isRoute: false)
        model.moveCamera(to: CLLocationCoordinate2D(latitude: previous.lat, longitude: previous.lon))
        await drainMainQueue()

        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        let host = UIHostingController(rootView: MapView().environmentObject(model))
        window.rootViewController = host
        window.isHidden = false
        defer { window.isHidden = true }
        host.view.layoutIfNeeded()

        let fix = CLLocationCoordinate2D(latitude: 30.27, longitude: 120.15)
        let expected = CoordinateTransform.wgs84ToGcj02(RoutePoint(lat: fix.latitude, lon: fix.longitude))
        model.injectionManager.onLocationRestored?(.success(fix))
        model.engine.stop()
        await drainMainQueue()
        model.clearMarkers()
        XCTAssertEqual(model.currentLocation, expected)

        // 同时检查 MapKit 实际呈现的中心与标记，而不仅检查 viewModel 的跳转请求。
        let destination = CLLocation(latitude: expected.lat, longitude: expected.lon)
        func nearDestination(_ coordinate: CLLocationCoordinate2D) -> Bool {
            CLLocation(latitude: coordinate.latitude, longitude: coordinate.longitude)
                .distance(from: destination) < 15
        }
        for _ in 0..<50 {
            if let map = findMap(in: host.view), nearDestination(map.centerCoordinate),
               map.annotations.contains(where: { nearDestination($0.coordinate) }) { return }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        XCTFail("清除后，地图中心和当前位置标记应同时到达系统回读的位置")
    }

    @MainActor
    func testPlaybackCannotResumeOrStopAgainWhileRestoring() async {
        let model = MainViewModel()
        model.engine.state = .running
        await drainMainQueue()
        model.injectionManager.onInjectionInterrupted?()
        XCTAssertTrue(model.isClearingLocation)
        XCTAssertTrue(model.simulationControlsLocked)
        XCTAssertEqual(model.engine.state, .paused)
        model.resumeSimulation()
        model.stopSimulation()
        XCTAssertEqual(model.engine.state, .paused)
        model.injectionManager.onLocationRestored?(.success(.init(latitude: 48, longitude: 2)))
        await drainMainQueue()
        XCTAssertEqual(model.engine.state, .idle)
        XCTAssertFalse(model.simulationControlsLocked)
        XCTAssertEqual(model.currentLocation, RoutePoint(lat: 48, lon: 2))
    }

    @MainActor
    func testRecoveryWhileEditingFavoriteKeepsTrackInView() async {
        let model = MainViewModel()
        let center = RoutePoint(lat: 48.84, lon: 2.35)
        let track = SavedTrack(name: "Test", center: center, perimeterMeters: 400,
                               rotationDegrees: 0, startOffsetMeters: 0, clockwise: true)
        model.engine.state = .running
        await drainMainQueue()
        model.loadSavedTrack(track)
        model.injectionManager.onLocationRestored?(.success(.init(latitude: 51, longitude: 0)))
        await drainMainQueue()
        XCTAssertEqual(model.currentLocation, RoutePoint(lat: 51, lon: 0))
        XCTAssertEqual(model.mapRegion.center.latitude, center.lat, accuracy: 0.00001)
        XCTAssertEqual(model.mapRegion.center.longitude, center.lon, accuracy: 0.00001)
        XCTAssertEqual(model.trackSetupMode, .adjusting)
    }

    @MainActor
    private func findMap(in view: UIView) -> MKMapView? {
        if let map = view as? MKMapView { return map }
        for child in view.subviews {
            if let map = findMap(in: child) { return map }
        }
        return nil
    }

    // The engine publishes to the view model on DispatchQueue.main.
    private func drainMainQueue() async {
        await withCheckedContinuation { continuation in
            DispatchQueue.main.async { continuation.resume() }
        }
    }
}
