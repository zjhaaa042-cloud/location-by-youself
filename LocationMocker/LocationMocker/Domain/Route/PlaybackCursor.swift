import Foundation

final class PlaybackCursor {
    private let samples: [RouteSample]
    private let mode: PlaybackMode
    private var position = 0.0
    private var direction = 1.0
    private var started = false

    init(samples: [RouteSample], mode: PlaybackMode) {
        self.samples = samples
        self.mode = mode
    }

    /// rate 是每次更新跨过的预采样间隔数。保留小数进度，减速时仍连续移动。
    func next(atRate rate: Double = 1) -> RouteSample? {
        guard let last = samples.indices.last, rate.isFinite, rate > 0 else { return nil }
        if started {
            switch mode {
            case .once:
                guard position < Double(last) else { return nil }
                position = min(position + rate, Double(last))
            case .loop:
                position = position == Double(last) ? 0 : min(position + rate, Double(last))
            case .pingPong:
                if position == Double(last) { direction = -1 }
                if position == 0 { direction = 1 }
                position = min(max(position + direction * rate, 0), Double(last))
            }
        }
        started = true
        let index = Int(position)
        let sample = samples[index]
        guard position > Double(index) else { return sample }
        let point = RouteMath.interpolate(sample.point, samples[index + 1].point,
                                          fraction: position - Double(index))
        return RouteSample(point: point, speedMetersPerSecond: sample.speedMetersPerSecond,
                           bearingDegrees: sample.bearingDegrees)
    }

    func reset() {
        position = 0
        direction = 1
        started = false
    }
}
