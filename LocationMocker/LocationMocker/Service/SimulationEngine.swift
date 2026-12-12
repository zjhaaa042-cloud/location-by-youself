import Foundation
import Combine
import CoreLocation

@MainActor
final class SimulationEngine: ObservableObject {
    @Published var state: SimulationState = .idle
    @Published var progress: SimulationProgress?

    private var config: SimulationConfig?
    private var manualSpeedKmh: Float = 5
    private var manualCursor: PlaybackCursor?
    private var naturalCursor: NaturalRunCursor?
    private var timer: Timer?

    /// 后台保活（后台定位 + 静音音频）：模拟运行期间防止进程被系统挂起
    private let keepAlive = BackgroundKeepAlive()

    var currentPoint: RoutePoint? { progress?.point }
    var isNaturalRun: Bool { naturalCursor != nil }
    var activeRouteProfile: RouteProfile? { config?.routeProfile }

    /// 后台保活是否激活（供 UI 显示保活状态指示）
    var isKeepAliveActive: Bool { keepAlive.isActive }

    func startFixed(point: RoutePoint) {
        resetPlayback()
        startTimer(every: 1) { engine in
            engine.progress = SimulationProgress(point: point, speedMetersPerSecond: 0,
                                                 bearingDegrees: 0, isRoute: false)
        }
    }

    func startRoute(config: SimulationConfig) {
        resetPlayback()
        self.config = config

        if config.routeProfile == .trackRunning {
            naturalCursor = NaturalRunCursor(
                route: config.points,
                mode: config.mode,
                baseSpeedKmh: config.speedKmh,
                updateIntervalMs: config.updateIntervalMs
            )
        } else {
            let samples = RoutePlanner().buildSamples(config: config)
            manualCursor = PlaybackCursor(samples: samples, mode: config.mode)
            manualSpeedKmh = config.speedKmh
        }

        startTimer(every: Double(config.updateIntervalMs) / 1000) { $0.tick() }
    }

    private func startTimer(every interval: TimeInterval, update: @escaping @MainActor (SimulationEngine) -> Void) {
        let timer = Timer(timeInterval: interval, repeats: true) { [weak self] firingTimer in
            MainActor.assumeIsolated {
                guard let self, firingTimer === self.timer, self.state == .running else { return }
                update(self)
            }
        }
        self.timer = timer
        keepAlive.start()
        state = .running
        RunLoop.main.add(timer, forMode: .common)
    }

    func pause() {
        state = .paused
    }

    func resume() {
        state = .running
    }

    func updateSpeed(_ speedKmh: Float) {
        guard speedKmh.isFinite, speedKmh > 0 else { return }
        manualSpeedKmh = speedKmh
        naturalCursor?.updateBaseSpeedKmh(speedKmh)
    }

    func stop() {
        resetPlayback()
        keepAlive.stop()
        state = .idle
    }

    // 切换路线时只替换游标和定时器。idle 表示模拟确实结束，会触发系统定位恢复。
    private func resetPlayback() {
        timer?.invalidate()
        timer = nil
        manualCursor = nil
        naturalCursor = nil
        config = nil
        progress = nil
    }

    private func tick() {
        let sample: RouteSample?
        if let manualCursor, let config {
            let interval = Double(config.updateIntervalMs) / 1000
            let sampleSpacing = max(1, Double(RouteMath.speedKmhToMetersPerSecond(config.speedKmh)) * interval)
            let speed = RouteMath.speedKmhToMetersPerSecond(manualSpeedKmh)
            sample = manualCursor.next(atRate: Double(speed) * interval / sampleSpacing)
        } else {
            sample = naturalCursor?.next()
        }
        guard let sample else {
            stop()
            return
        }
        progress = SimulationProgress(
            point: sample.point,
            speedMetersPerSecond: manualCursor == nil ? sample.speedMetersPerSecond : RouteMath.speedKmhToMetersPerSecond(manualSpeedKmh),
            bearingDegrees: sample.bearingDegrees,
            isRoute: true
        )
    }
}
