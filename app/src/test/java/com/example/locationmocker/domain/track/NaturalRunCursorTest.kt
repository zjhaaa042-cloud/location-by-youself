package com.example.locationmocker.domain.track

import com.example.locationmocker.domain.model.PlaybackMode
import com.example.locationmocker.domain.model.RoutePoint
import com.example.locationmocker.domain.route.RouteMath
import kotlin.math.sqrt
import kotlin.random.Random
import org.junit.Assert.assertTrue
import org.junit.Test

class NaturalRunCursorTest {
    @Test
    fun loop_returnsToStartAndContinuesAcrossTwoLaps() {
        val route = TrackRoutePlanner().buildCustomRoute(
            RoutePoint(31.2304, 121.4737),
            CustomTrack(400.0, 90.0, clockwise = false),
        )
        val cursor = NaturalRunCursor(route, PlaybackMode.Loop, baseSpeedKmh = 12f, updateIntervalMs = 250L, random = Random(7))
        var traveledMeters = 0.0
        var nextCheckpoint = 200.0

        repeat(1_060) {
            val sample = requireNotNull(cursor.next())
            if (traveledMeters >= nextCheckpoint && nextCheckpoint <= 800.0) {
                val distanceFromStart = RouteMath.distanceMeters(route.first(), sample.point)
                if (nextCheckpoint % 400.0 == 0.0) {
                    assertTrue(distanceFromStart < 6.0)
                } else {
                    assertTrue(distanceFromStart > 70.0)
                }
                nextCheckpoint += 200.0
            }
            traveledMeters += sample.speedMetersPerSecond * 0.25
        }
        assertTrue(traveledMeters > 800.0)
        assertTrue(nextCheckpoint > 800.0)
    }

    @Test
    fun next_keepsSpeedInNaturalRunningRange() {
        val route = TrackRoutePlanner().buildCounterClockwiseRoute(RoutePoint(31.2304, 121.4737))
        val cursor = NaturalRunCursor(route, PlaybackMode.Loop, baseSpeedKmh = 8.5f, random = Random(7))

        repeat(120) {
            val sample = requireNotNull(cursor.next())
            val speedKmh = sample.speedMetersPerSecond * 3.6f
            assertTrue(speedKmh in 7.999f..12.001f)
        }
    }

    @Test
    fun unusualSpeedInputsStayWithinTrackSpeedRange() {
        val route = TrackRoutePlanner().buildCounterClockwiseRoute(RoutePoint(31.2304, 121.4737))
        val cursor = NaturalRunCursor(route, PlaybackMode.Loop, baseSpeedKmh = 2f, random = Random(20))
        val upperBound = TRACK_MAX_SPEED_KMH + 0.001f
        repeat(30) {
            assertTrue(requireNotNull(cursor.next()).speedMetersPerSecond * 3.6f in 7.999f..upperBound)
        }
        cursor.updateBaseSpeedKmh(20f)
        repeat(30) {
            assertTrue(requireNotNull(cursor.next()).speedMetersPerSecond * 3.6f in 7.999f..upperBound)
        }
    }

    /** 回归：圈首不能是一段贴着某条道跑的直线，第一段必须也在斜穿。 */
    @Test
    fun lapStart_keepsCrossingInsteadOfRunningStraight() {
        val route = TrackRoutePlanner().buildCounterClockwiseRoute(RoutePoint(31.2304, 121.4737))
        val cursor = NaturalRunCursor(
            route,
            PlaybackMode.Loop,
            baseSpeedKmh = 10f,
            updateIntervalMs = 100L,
            random = Random(20261130),
        )
        val projection = TrackRoutePlanner.LocalProjection(route.first())
        val offsets = (0 until 30).map {
            val sample = requireNotNull(cursor.next())
            val p = projection.project(sample.point)
            route.minOf { point ->
                val q = projection.project(point)
                val dx = q.x - p.x
                val dy = q.y - p.y
                dx * dx + dy * dy
            }.let { sqrt(it) }
        }
        println("lapStart offsets=" + offsets.joinToString { "%.2f".format(it) })
        val firstThreeMeters = offsets.take(11)
        val earlySpan = firstThreeMeters.max() - firstThreeMeters.min()
        val lapStartSpan = offsets.max() - offsets.min()
        println("lapStart earlySpan=%.2f lapStartSpan=%.2f".format(earlySpan, lapStartSpan))
        assertTrue("圈首 3 米横向跨度仅 %.2f 米，仍是直线".format(earlySpan), earlySpan > 0.4)
        assertTrue("圈首 8 米横向跨度仅 %.2f 米".format(lapStartSpan), lapStartSpan > 1.2)
    }

    @Test
    fun next_appliesSmallTrackDrift() {
        val route = TrackRoutePlanner().buildCounterClockwiseRoute(RoutePoint(31.2304, 121.4737))
        val cursor = NaturalRunCursor(route, PlaybackMode.Loop, baseSpeedKmh = 8.5f, random = Random(11))

        val projection = TrackRoutePlanner.LocalProjection(route.first())
        val driftDistances = (0 until 60).map {
            val sample = requireNotNull(cursor.next())
            val nearestRoutePoint = route.minBy { point ->
                val projected = projection.project(point)
                val sampleProjected = projection.project(sample.point)
                val dx = projected.x - sampleProjected.x
                val dy = projected.y - sampleProjected.y
                dx * dx + dy * dy
            }
            RouteMath.distanceMeters(nearestRoutePoint, sample.point)
        }

        assertTrue(driftDistances.max() <= 4.0)
        assertTrue(driftDistances.any { it >= 0.5 })
    }
}
