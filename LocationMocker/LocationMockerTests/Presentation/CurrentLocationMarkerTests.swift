import XCTest
import Combine
import MapKit
import SwiftUI
@testable import LocationMocker

final class CurrentLocationMarkerTests: XCTestCase {
    /// 真机开始前关闭 LocalDevVPN，由路线启动入口唤起并返回本 App。
    @MainActor
    func testStartRouteAutomaticallyConnectsLocalDevVPNOnDevice() async throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["VERIFY_VPN_AUTOSTART"] == "1",
                          "使用 TEST_RUNNER_VERIFY_VPN_AUTOSTART=1 启用回环自动连接真机测试")
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let settings = SettingsRepository(defaults: defaults)
        let start = RoutePoint(lat: 39.92, lon: 116.42)
        settings.savePoints([start, RoutePoint(lat: 39.93, lon: 116.42)])
        settings.saveSpeed(7.2)
        let model = MainViewModel(settingsRepo: settings)
        let manager = model.injectionManager
        addTeardownBlock {
            await model.engine.stop()
            await manager.clearInjectedLocationAndWait()
        }

        try await waitForCondition { UIApplication.shared.applicationState == .active }
        var leftApp = false
        var returnedToApp = false
        let notifications = NotificationCenter.default
        let background = notifications.publisher(for: UIApplication.didEnterBackgroundNotification)
            .sink { _ in leftApp = true }
        let foreground = notifications.publisher(for: UIApplication.didBecomeActiveNotification)
            .sink { _ in
                if leftApp { returnedToApp = true }
            }
        defer {
            background.cancel()
            foreground.cancel()
        }

        model.startRouteSimulation()
        try await waitForCondition(timeout: .seconds(75)) {
            if case .failed = manager.phase { return true }
            return returnedToApp && UIApplication.shared.applicationState == .active
                && model.simulationState == .running && model.engine.progress != nil
        }
        if case .failed(let reason) = manager.phase {
            return XCTFail("自动连接后启动路线失败，原因是\(reason)")
        }
        XCTAssertTrue(returnedToApp, "启动路线后应从 LocalDevVPN 自动切回")
        XCTAssertTrue(model.isRemoteInjectionActive)
        XCTAssertEqual(model.simulationState, .running)
        let progress = try XCTUnwrap(model.engine.progress)
        XCTAssertEqual(progress.speedMetersPerSecond, 2, accuracy: 0.01)
        XCTAssertLessThan(RouteMath.distanceMeters(progress.point, start), 40)
        let systemPoint = try await readSystemPoint(near: progress.point)
        XCTAssertLessThan(RouteMath.distanceMeters(systemPoint, progress.point), 40)

        model.stopSimulation()
        try await waitForCondition(timeout: .seconds(35)) { !model.isClearingLocation }
        XCTAssertEqual(manager.phase, .idle)
        XCTAssertFalse(model.isRemoteInjectionActive)
        XCTAssertNotNil(model.currentLocation)
    }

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
        var phases: [RemoteInjectionManager.Phase] = []
        let observation = manager.$phase.sink { phases.append($0) }
        defer { observation.cancel() }
        func confirmedLocations() -> Int {
            phases.filter { phase in
                if case .succeeded = phase { return true }
                return false
            }.count
        }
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

        let routeStart = RoutePoint(lat: 39.92, lon: 116.42)
        model.markers = [routeStart, RoutePoint(lat: 39.93, lon: 116.42)]
        model.updateSpeed(7.2)
        model.startRouteSimulation()
        try await waitForCondition {
            confirmedLocations() == 2 && model.engine.progress != nil
        }
        XCTAssertEqual(model.simulationState, .running)
        XCTAssertTrue(model.isRemoteInjectionActive)
        XCTAssertFalse(model.isHoldingDiagnosticLocation)
        XCTAssertEqual(try XCTUnwrap(model.engine.progress).speedMetersPerSecond, 2, accuracy: 0.01)
        XCTAssertLessThan(RouteMath.distanceMeters(try XCTUnwrap(model.currentLocation), routeStart), 30)
        model.updateSpeed(10.8)
        try await waitForCondition { (model.engine.progress?.speedMetersPerSecond ?? 0) > 2.9 }
        XCTAssertEqual(try XCTUnwrap(model.engine.progress).speedMetersPerSecond, 3, accuracy: 0.01)

        let beforeAiming = try XCTUnwrap(model.engine.currentPoint)
        model.beginTrackAiming()
        XCTAssertEqual(model.trackSetupMode, .aiming)
        model.cancelTrackSetup()
        XCTAssertEqual(model.trackSetupMode, .off)
        XCTAssertEqual(model.simulationState, .running)
        try await waitForCondition {
            guard let point = model.engine.currentPoint else { return false }
            return RouteMath.distanceMeters(beforeAiming, point) > 2
        }

        let track = SavedTrack(name: "测试跑道", center: RoutePoint(lat: 39.91, lon: 116.41),
                               perimeterMeters: 400, rotationDegrees: 15, startOffsetMeters: 45, clockwise: true)
        model.loadSavedTrack(track)
        XCTAssertEqual(model.trackSetupMode, .adjusting)
        XCTAssertFalse(model.simulationControlsLocked)
        let trackStart = try XCTUnwrap(model.trackStartPoint)
        XCTAssertEqual(model.speedKmh, 10.8)
        model.confirmTrackAndStart(presetSpeedKmh: 6)
        try await waitForCondition {
            confirmedLocations() == 3 && model.engine.isNaturalRun && model.engine.progress != nil
        }
        XCTAssertEqual(model.trackSetupMode, .off)
        XCTAssertEqual(model.simulationState, .running)
        let slow = try XCTUnwrap(model.engine.progress)
        XCTAssertLessThan(slow.speedMetersPerSecond, 2)
        XCTAssertLessThan(RouteMath.distanceMeters(slow.point, trackStart), 30)
        let slowFix = try await readSystemPoint(near: slow.point)

        model.updateSpeed(12)
        try await waitForCondition {
            guard let progress = model.engine.progress else { return false }
            return progress.speedMetersPerSecond > 2.9 && RouteMath.distanceMeters(slowFix, progress.point) > 12
        }
        let fast = try XCTUnwrap(model.engine.progress)
        let fastFix = try await readSystemPoint(near: fast.point)
        XCTAssertGreaterThan(RouteMath.distanceMeters(slowFix, fastFix), 6)

        model.pauseSimulation()
        XCTAssertEqual(model.simulationState, .paused)
        XCTAssertFalse(model.simulationControlsLocked)
        model.startRouteSimulation()
        try await waitForCondition {
            confirmedLocations() == 4 && !model.engine.isNaturalRun && model.engine.progress != nil
        }
        XCTAssertEqual(model.simulationState, .running)
        XCTAssertLessThan(RouteMath.distanceMeters(try XCTUnwrap(model.engine.currentPoint), routeStart), 40)
        XCTAssertEqual(try XCTUnwrap(model.engine.progress).speedMetersPerSecond, 12 / 3.6, accuracy: 0.01)
        XCTAssertEqual(phases.filter { $0 == .handshaking }.count, 1)
        XCTAssertFalse(phases.contains(.clearing))

        model.stopSimulation()
        try await waitForCondition(timeout: .seconds(35)) { !model.isClearingLocation }
        XCTAssertEqual(manager.phase, .idle)
        XCTAssertEqual(phases.filter { $0 == .clearing }.count, 1)
        XCTAssertFalse(model.isRemoteInjectionActive)
        XCTAssertFalse(model.showsSimulationControls)
        XCTAssertNotNil(model.currentLocation)
    }

    @MainActor
    func testDiagnosticCanStartGeneratedTrackDirectlyOnDevice() async throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["VERIFY_DIAGNOSTIC_HANDOFF"] == "1",
                          "需要显式启用真机注入测试")
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let model = MainViewModel(settingsRepo: SettingsRepository(defaults: defaults),
                                  analyzeTrack: { _, _, completion in completion(nil) })
        let manager = model.injectionManager
        addTeardownBlock {
            await model.engine.stop()
            await manager.clearInjectedLocationAndWait()
        }
        manager.startDiagnostic()
        try await waitForCondition { model.isHoldingDiagnosticLocation }
        model.moveCamera(to: CLLocationCoordinate2D(latitude: 39.91, longitude: 116.43))
        model.beginTrackAiming()
        model.generateTrackAtMapCenter()
        XCTAssertEqual(model.trackSetupMode, .adjusting)
        let start = try XCTUnwrap(model.trackStartPoint)
        model.confirmTrackAndStart(presetSpeedKmh: 9)
        try await waitForCondition {
            if case .succeeded = manager.phase { return model.engine.isNaturalRun && model.engine.progress != nil }
            return false
        }
        XCTAssertEqual(model.effectiveSpeedKmh, 9)
        let fix = try await readSystemPoint(near: start)
        XCTAssertLessThan(RouteMath.distanceMeters(fix, start), 40)
        model.stopSimulation()
        try await waitForCondition(timeout: .seconds(35)) { !model.isClearingLocation }
        XCTAssertEqual(manager.phase, .idle)
    }

    @MainActor
    private func readSystemPoint(near mapPoint: RoutePoint) async throws -> RoutePoint {
        let expected = CoordinateTransform.gcj02ToWgs84(mapPoint)
        let verifier = LocationVerifier()
        let coordinate: CLLocationCoordinate2D? = await withCheckedContinuation { continuation in
            verifier.verify(expectedLatitude: expected.lat, expectedLongitude: expected.lon, minimumTimestamp: Date()) {
                coordinate, _ in continuation.resume(returning: coordinate)
            }
        }
        withExtendedLifetime(verifier) {}
        let fix = try XCTUnwrap(coordinate, "未读回本轮模拟位置")
        return CoordinateTransform.wgs84ToGcj02(RoutePoint(lat: fix.latitude, lon: fix.longitude))
    }

    @MainActor
    private func waitForCondition(timeout: Duration = .seconds(20),
                                  file: StaticString = #filePath, line: UInt = #line,
                                  _ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + timeout
        while !condition(), ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(100))
        }
        guard condition() else {
            throw NSError(domain: "DeviceHandoffTest", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "等待真机状态超时（\(file):\(line)）"])
        }
    }

    @MainActor
    func testCancellingTrackSelectionPreservesRunningAndPausedPlayback() {
        let model = MainViewModel()
        let track = SavedTrack(name: "测试", center: RoutePoint(lat: 39.91, lon: 116.41),
                               perimeterMeters: 400, rotationDegrees: 0, startOffsetMeters: 0, clockwise: true)
        let progress = SimulationProgress(point: RoutePoint(lat: 39.92, lon: 116.42),
                                          speedMetersPerSecond: 2, bearingDegrees: 0, isRoute: true)
        for state in [SimulationState.running, .paused] {
            model.engine.state = state
            model.engine.progress = progress
            model.beginTrackAiming()
            model.cancelTrackSetup()
            XCTAssertEqual(model.simulationState, state)
            model.loadSavedTrack(track)
            model.cancelTrackSetup()
            XCTAssertEqual(model.simulationState, state)
            XCTAssertEqual(model.engine.progress, progress)
            XCTAssertFalse(model.simulationControlsLocked)
        }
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
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let model = MainViewModel(settingsRepo: SettingsRepository(defaults: defaults))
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
