package com.example.locationmocker.domain.track

import com.example.locationmocker.domain.model.PlaybackMode
import com.example.locationmocker.domain.model.RoutePoint
import com.example.locationmocker.domain.model.RouteSample
import com.example.locationmocker.domain.route.RouteMath
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.sin
import kotlin.math.tan
import kotlin.math.tanh
import kotlin.random.Random

class NaturalRunCursor(
    route: List<RoutePoint>,
    private val mode: PlaybackMode,
    private val baseSpeedKmh: Float = 8.5f,
    private val updateIntervalMs: Long = 1_000L,
    private val random: Random = Random(System.currentTimeMillis()),
) {
    private val points = closeRoute(route)
    private val cumulativeMeters = buildCumulativeMeters(points)
    private val totalMeters = cumulativeMeters.lastOrNull() ?: 0.0
    private var traveledMeters = 0.0
    private var direction = 1
    private var completed = false
    private var lastLap = -1
    private var lapSpeedOffsetKmh = 0.0
    private var lapPhase = 0.0

    // 横向机动模型，三层叠加：
    // 1) 段道次：每圈随机切 6-10 段，每段强制落在内侧或外侧，保证真的跑到内外道；
    // 2) 细节噪声：分形噪声，给段内加不规则摆动，不让轨迹贴着一条道走直线；
    // 3) 机动脉冲：随机位置的高斯突起，制造突然横移。
    private var lapNoiseSeed = 0.0
    private var laneHoldCenters = DoubleArray(0)
    private var laneHoldValues = DoubleArray(0)
    // 圈起点（距离 0）的横向偏移。第一段同样按斜穿插值，圈首不再是一条恒定的直线。
    private var lapStartOffset = 0.0
    private var nextLapStartOffset: Double? = null
    private var maneuverCenters = DoubleArray(0)
    private var maneuverAmplitudes = DoubleArray(0)
    private var maneuverWidths = DoubleArray(0)

    // 配速事件：随机时段的加速或减速，避免速度曲线呈固定正弦而被摸出规律
    private var paceDeltaKmh = 0.0
    private var paceEventEndMeters = 0.0
    @Volatile
    private var currentBaseSpeedKmh = baseSpeedKmh.coerceIn(TRACK_MIN_SPEED_KMH, TRACK_MAX_SPEED_KMH)
    private var smoothedSpeedMetersPerSecond = currentBaseSpeedKmh / 3.6

    fun updateBaseSpeedKmh(speedKmh: Float) {
        currentBaseSpeedKmh = speedKmh.coerceIn(TRACK_MIN_SPEED_KMH, TRACK_MAX_SPEED_KMH)
    }

    fun next(): RouteSample? {
        if (points.size < 2 || totalMeters <= 0.0 || completed) return null

        val lap = floor(traveledMeters / totalMeters).toInt()
        if (lap != lastLap) {
            lastLap = lap
            lapSpeedOffsetKmh = random.nextDouble(-0.8, 0.8)
            lapPhase = random.nextDouble(0.0, 2.0 * PI)
            pickLapLane()
        }

        val currentDistance = normalizeDistance(traveledMeters)
        val progress = currentDistance / totalMeters
        val basePoint = interpolateAt(currentDistance)
        val nextDistance = normalizeDistance(currentDistance + direction * 2.0)
        val nextBasePoint = interpolateAt(nextDistance)
        val driftedPoint = applySmoothDrift(basePoint, nextBasePoint, progress)
        val lookAheadDistance = normalizeDistance(nextDistance + direction * 2.0)
        val nextProgress = lookAheadDistance / totalMeters
        val nextDriftedPoint = applySmoothDrift(nextBasePoint, interpolateAt(lookAheadDistance), nextProgress)
        val speed = smoothedSpeedMetersPerSecond(progress)
        val bearing = RouteMath.bearingDegrees(driftedPoint, nextDriftedPoint)

        advance(speed)
        return RouteSample(driftedPoint, speed, bearing)
    }

    private fun advance(speedMetersPerSecond: Float) {
        val stepMeters = speedMetersPerSecond * (updateIntervalMs / 1_000f)
        when (mode) {
            PlaybackMode.Once -> {
                traveledMeters += stepMeters
                if (traveledMeters >= totalMeters) completed = true
            }

            PlaybackMode.Loop -> {
                traveledMeters += stepMeters
            }

            PlaybackMode.PingPong -> {
                traveledMeters += stepMeters * direction
                when {
                    traveledMeters >= totalMeters -> {
                        traveledMeters = totalMeters
                        direction = -1
                    }

                    traveledMeters <= 0.0 -> {
                        traveledMeters = 0.0
                        direction = 1
                    }
                }
            }
        }
    }

    private fun smoothedSpeedMetersPerSecond(progress: Double): Float {
        val wave = sin(progress * 2.0 * PI * 2.3 + lapPhase) * 0.45 +
            sin(progress * 2.0 * PI * 5.7 + lapPhase * 0.7) * 0.22 +
            sin(progress * 2.0 * PI * 11.0 + lapPhase * 0.35) * 0.10
        refreshPaceEvent()
        val speedKmh = (currentBaseSpeedKmh + lapSpeedOffsetKmh + paceDeltaKmh + wave)
            .coerceIn(TRACK_MIN_SPEED_KMH.toDouble(), TRACK_MAX_SPEED_KMH.toDouble())
        val target = speedKmh / 3.6
        val alpha = (updateIntervalMs / 1_500.0).coerceIn(0.08, 0.28)
        smoothedSpeedMetersPerSecond += (target - smoothedSpeedMetersPerSecond) * alpha
        return smoothedSpeedMetersPerSecond.toFloat()
    }

    /** 随机触发一段加速或减速，持续 40-120 米，模拟真人中途变速。 */
    private fun refreshPaceEvent() {
        if (traveledMeters < paceEventEndMeters) return
        paceDeltaKmh = 0.0
        if (random.nextFloat() < 0.006f) {
            paceDeltaKmh = random.nextDouble(-1.2, 1.4)
            paceEventEndMeters = traveledMeters + random.nextDouble(40.0, 120.0)
        }
    }

    private fun applySmoothDrift(point: RoutePoint, nextPoint: RoutePoint, progress: Double): RoutePoint {
        val projection = TrackRoutePlanner.LocalProjection(point)
        val next = projection.project(nextPoint)
        val length = kotlin.math.sqrt(next.x * next.x + next.y * next.y).takeIf { it > 0.01 } ?: 1.0
        val normalX = -next.y / length
        val normalY = next.x / length
        // 当前道次位置 + 轻微足底摆动，整体限制在跑道宽度内
        val wobble = 0.22 * sin(progress * 2.0 * PI * 9.0 + lapPhase) +
            0.12 * sin(progress * 2.0 * PI * 17.0 + lapPhase * 0.6)
        val drift = (laneOffsetMeters(progress) + wobble).coerceIn(-4.2, 4.2)
        return projection.unproject(
            TrackRoutePlanner.ProjectedPoint(
                x = normalX * drift * direction,
                y = normalY * drift * direction,
            ),
        )
    }

    /**
     * 每圈重新抽一组折返段，按 30-45 度的斜穿角度生成。
     * 角度决定纵向间距：横向走满 8 米（内道到外道）时，纵向只走 8-14 米，
     * 因此一圈会有 30-50 次折返，轨迹呈密集锯齿——斜穿角度越陡，
     * 在任一条道上的停留时间越短，与直线跑真人的重合窗口也越小。
     * 每段的横向幅度（到对面的 75%-100%）与角度都独立随机，避免出现固定节奏。
     */
    /**
     * 每圈重新抽样。
     * 段道次：每段都是「一次完整的横移」，按 20-40 度斜穿计算纵向长度
     * （横向走 1.8-3.2 米，纵向只走 3-9 米），段与段首尾相接，中途不停留。
     * 这样整条轨迹持续在内外道之间折返，不会出现沿跑道跑直线的段。
     */
    private fun pickLapLane() {
        lapNoiseSeed = random.nextDouble(0.0, 1000.0)

        val pairs = ArrayList<Pair<Double, Double>>(MAX_ZIG_SEGMENTS)
        var covered = 0.0
        // 圈首沿用上一圈末的横向位置（接圈不跳），首圈则随机起在一个偏移上
        val startOffset = nextLapStartOffset
            ?: random.nextDouble(-LANE_START_LIMIT_METERS, LANE_START_LIMIT_METERS)
        lapStartOffset = startOffset
        var current = startOffset
        var targetSide = if (current >= 0.0) -1.0 else 1.0
        // 角度成簇：每簇 3-7 段共用相近角度，簇间在「陡」和「缓」之间交替。
        // 陡折纵向短、折得密；缓折纵向长、折得疏，于是整圈呈现疏密相间的节奏。
        var angleBaseDegrees = random.nextDouble(MIN_ZIG_ANGLE_DEGREES, MAX_ZIG_ANGLE_DEGREES)
        var segmentsLeftInCluster = 3 + random.nextInt(5)
        while (covered < totalMeters - 0.5 && pairs.size < MAX_ZIG_SEGMENTS) {
            if (segmentsLeftInCluster <= 0) {
                angleBaseDegrees = if (angleBaseDegrees >= 30.0) {
                    random.nextDouble(MIN_ZIG_ANGLE_DEGREES, MAX_ZIG_ANGLE_DEGREES - 13.0)
                } else {
                    random.nextDouble(MAX_ZIG_ANGLE_DEGREES - 7.0, MAX_ZIG_ANGLE_DEGREES)
                }
                segmentsLeftInCluster = 3 + random.nextInt(5)
            }
            val angleDegrees = if (pairs.isEmpty()) {
                // 第一段强制走较陡的角度，避免开局恰好抽到最缓的折而显得像直线
                random.nextDouble(FIRST_SEGMENT_MIN_ANGLE_DEGREES, MAX_ZIG_ANGLE_DEGREES)
            } else {
                (angleBaseDegrees + random.nextDouble(-2.5, 2.5))
                    .coerceIn(MIN_ZIG_ANGLE_DEGREES, MAX_ZIG_ANGLE_DEGREES)
            }
            val angle = Math.toRadians(angleDegrees)
            // 每次都朝另一侧横穿，目标幅度在 2.4-3.2 米之间，既跨过中线又不贴死边界
            val magnitude = random.nextDouble(2.4, 3.2)
            val target = targetSide * magnitude
            val lateral = kotlin.math.abs(target - current)
            if (lateral < 1.0) {
                targetSide = -targetSide
                continue
            }
            val longitudinal = (lateral / tan(angle)).coerceAtLeast(0.5)
            covered = (covered + longitudinal).coerceAtMost(totalMeters)
            pairs.add(covered to target)
            current = target
            targetSide = -targetSide
            segmentsLeftInCluster--
        }
        // 段数用尽后仍在圈内（长距离自定义跑道）：末段继续斜穿插到圈末，
        // 不给尾部留一条贴着某条道跑直线的尾巴。横向幅度按剩余距离反推，避免瞬移。
        val tailRemaining = totalMeters - covered
        if (pairs.isNotEmpty() && tailRemaining > 0.5) {
            val maxLateral = tailRemaining * tan(Math.toRadians(MAX_ZIG_ANGLE_DEGREES))
            val tailTarget = (-pairs.last().second).coerceIn(-maxLateral, maxLateral)
            pairs.add(totalMeters to tailTarget.coerceIn(-LANE_HALF_WIDTH_METERS, LANE_HALF_WIDTH_METERS))
        }
        laneHoldCenters = pairs.map { it.first }.toDoubleArray()
        laneHoldValues = pairs.map { it.second }.toDoubleArray()
        nextLapStartOffset = laneHoldValues.lastOrNull()

        val maneuverCount = 2 + random.nextInt(3)
        maneuverCenters = DoubleArray(maneuverCount) { random.nextDouble(0.0, totalMeters) }
        maneuverAmplitudes = DoubleArray(maneuverCount) { random.nextDouble(-1.0, 1.0) }
        maneuverWidths = DoubleArray(maneuverCount) { random.nextDouble(9.0, 18.0) }
    }

    /**
     * 按圈内进度返回横向偏移，三层叠加后裁到跑道宽度内：
     * 段道次决定这一程贴内还是贴外，细节噪声打散直线感，机动脉冲制造突然横移。
     */
    private fun laneOffsetMeters(progress: Double): Double {
        val lapDistance = progress.coerceIn(0.0, 1.0) * totalMeters
        val hold = laneHoldTarget(lapDistance)
        val detail = fractalNoise(lapDistance / DETAIL_WAVELENGTH_METERS + lapNoiseSeed) *
            DETAIL_AMPLITUDE_METERS
        var maneuver = 0.0
        for (i in maneuverCenters.indices) {
            val delta = lapDistance - maneuverCenters[i]
            val sigma = maneuverWidths[i]
            maneuver += maneuverAmplitudes[i] * exp(-(delta * delta) / (2.0 * sigma * sigma))
        }
        val combined = hold + detail + maneuver * MANEUVER_AMPLITUDE_METERS
        return softLimit(combined, LANE_HALF_WIDTH_METERS)
    }

    /** 返回当前道次目标值。整段都在过渡，没有停留，因此不会出现沿跑道的直线段。 */
    private fun laneHoldTarget(distance: Double): Double {
        if (laneHoldCenters.isEmpty()) return lapStartOffset
        // 第一段从圈首横向位置斜穿到第一个目标，圈首不再是「固定偏移 + 一段直线」
        val firstCenter = laneHoldCenters[0]
        if (distance <= firstCenter) {
            if (firstCenter <= 1e-6) return laneHoldValues[0]
            val local = (distance / firstCenter).coerceIn(0.0, 1.0)
            return lapStartOffset + (laneHoldValues[0] - lapStartOffset) * smoothStep(local)
        }
        var index = 0
        while (index < laneHoldCenters.size - 1 && distance > laneHoldCenters[index]) {
            index++
        }
        val current = laneHoldValues[index]
        val previous = laneHoldValues[index - 1]
        val segmentStart = laneHoldCenters[index - 1]
        val segmentEnd = laneHoldCenters[index]
        val span = segmentEnd - segmentStart
        if (span <= 1e-6) return current
        val local = ((distance - segmentStart) / span).coerceIn(0.0, 1.0)
        return previous + (current - previous) * smoothStep(local)
    }

    /** 三个倍频叠加的 1D 分形噪声，输出约 -1..1，连续且无周期。 */
    private fun fractalNoise(x: Double): Double {
        var value = 0.0
        var amplitude = 1.0
        var frequency = 1.0
        var norm = 0.0
        repeat(3) { octave ->
            value += valueNoise(x * frequency + octave * 37.1) * amplitude
            norm += amplitude
            amplitude *= 0.55
            frequency *= 2.3
        }
        return if (norm > 0.0) value / norm else 0.0
    }

    private fun valueNoise(x: Double): Double {
        val cell = floor(x).toInt()
        val fraction = x - cell
        val smooth = fraction * fraction * (3.0 - 2.0 * fraction)
        val start = hashUnit(cell)
        val end = hashUnit(cell + 1)
        return start + (end - start) * smooth
    }

    /** 整数哈希映射到 -1..1，作为噪声的格点取值。 */
    private fun hashUnit(n: Int): Double {
        var h = n * 374761393 + 668265263
        h = (h xor (h shr 13)) * 1274126177
        h = h xor (h shr 16)
        return (h and 0x7fffffff).toDouble() / INT_MAX_VALUE * 2.0 - 1.0
    }

    /** 平滑插值：两端导数为 0，横移不会在段边界出现折角。 */
    private fun smoothStep(t: Double): Double = t * t * (3.0 - 2.0 * t)

    /**
     * 软限幅：幅度在 75% 以内原样保留，超出部分用 tanh 平滑逼近上限，
     * 避免硬裁剪把横向偏移削成一段恒定值（贴着道边跑直线）。
     */
    private fun softLimit(value: Double, limit: Double): Double {
        val knee = limit * SOFT_LIMIT_KNEE_RATIO
        val magnitude = kotlin.math.abs(value)
        if (magnitude <= knee) return value
        val over = (magnitude - knee) / (limit - knee)
        val softened = knee + (limit - knee) * tanh(over)
        return if (value < 0.0) -softened else softened
    }

    private fun interpolateAt(distanceMeters: Double): RoutePoint {
        val distance = distanceMeters.coerceIn(0.0, totalMeters)
        val segmentIndex = cumulativeMeters
            .indexOfLast { it <= distance }
            .coerceIn(0, cumulativeMeters.lastIndex - 1)
        val startDistance = cumulativeMeters[segmentIndex]
        val endDistance = cumulativeMeters[segmentIndex + 1]
        val fraction = if (endDistance == startDistance) {
            0.0
        } else {
            (distance - startDistance) / (endDistance - startDistance)
        }
        return RouteMath.interpolate(points[segmentIndex], points[segmentIndex + 1], fraction)
    }

    private fun normalizeDistance(distanceMeters: Double): Double {
        if (mode == PlaybackMode.PingPong) return distanceMeters.coerceIn(0.0, totalMeters)
        val remainder = distanceMeters % totalMeters
        return if (remainder < 0.0) remainder + totalMeters else remainder
    }

    private fun closeRoute(route: List<RoutePoint>): List<RoutePoint> {
        if (route.size < 2) return route
        return if (RouteMath.distanceMeters(route.first(), route.last()) <= 0.5) {
            route
        } else {
            route + route.first()
        }
    }

    private fun buildCumulativeMeters(points: List<RoutePoint>): List<Double> {
        if (points.isEmpty()) return emptyList()
        val result = mutableListOf(0.0)
        points.zipWithNext().forEach { (a, b) ->
            result += result.last() + RouteMath.distanceMeters(a, b)
        }
        return result
    }

    private companion object {
        /** 横向半幅宽度（米）。标准 400 米跑道 8 条道约 9.8 米宽，取 4 米可覆盖内外道而不越出跑道。 */
        const val LANE_HALF_WIDTH_METERS = 4.0

        /** 圈首横向偏移的抽样范围（米）：落在段目标幅度之内，第一段仍是一次正常的斜穿。 */
        const val LANE_START_LIMIT_METERS = 3.2

        /** 折返斜穿角度的上下限（度）。 */
        const val MIN_ZIG_ANGLE_DEGREES = 13.0
        const val MAX_ZIG_ANGLE_DEGREES = 40.0

        /** 第一段的最小角度：保证开局就有明显横移，不会先走一段看不出折的直线。 */
        const val FIRST_SEGMENT_MIN_ANGLE_DEGREES = 24.0

        /** 软限幅开始压缩的比例：上限的 75% 以内保持线性。 */
        const val SOFT_LIMIT_KNEE_RATIO = 0.75

        /** 细节噪声的空间波长（米）与幅度（米）：让段内不是直线。 */
        const val DETAIL_WAVELENGTH_METERS = 32.0
        const val DETAIL_AMPLITUDE_METERS = 0.85

        /** 机动脉冲的幅度（米）。 */
        const val MANEUVER_AMPLITUDE_METERS = 1.6

        /** 一圈内折返段数上限，防止极端角度下生成过多段。 */
        const val MAX_ZIG_SEGMENTS = 160

        const val INT_MAX_VALUE = 2147483647.0
    }
}
