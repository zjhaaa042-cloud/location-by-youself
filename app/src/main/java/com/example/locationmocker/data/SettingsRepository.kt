package com.example.locationmocker.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.floatPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.example.locationmocker.domain.model.PlaybackMode
import com.example.locationmocker.domain.model.RoutePoint
import com.example.locationmocker.domain.track.CustomTrack
import com.example.locationmocker.domain.track.TrackOrientation
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.distinctUntilChanged

private val Context.dataStore by preferencesDataStore(name = "simulation_settings")

data class SavedSettings(
    val speedKmh: Float = 5f,
    val playbackMode: PlaybackMode = PlaybackMode.Once,
    val points: List<RoutePoint> = emptyList(),
    val trackName: String = "",
    val trackCenter: RoutePoint? = null,
    val naturalRunEnabled: Boolean = true,
    val trackOrientation: TrackOrientation = TrackOrientation.Vertical,
    val customTrack: CustomTrack? = null,
)

data class FavoriteTrack(val center: RoutePoint, val settings: CustomTrack)

class SettingsRepository(private val context: Context) {
    private val speedKey = floatPreferencesKey("speed_kmh")
    private val playbackModeKey = stringPreferencesKey("playback_mode")
    private val routePointsKey = stringPreferencesKey("route_points")
    private val trackNameKey = stringPreferencesKey("track_name")
    private val trackCenterKey = stringPreferencesKey("track_center")
    private val naturalRunEnabledKey = booleanPreferencesKey("natural_run_enabled")
    private val customTrackKey = stringPreferencesKey("custom_track")
    private val trackOrientationKey = stringPreferencesKey("track_orientation")

    private val favoriteTracksKey = stringPreferencesKey("favorite_tracks")

    val favoriteTracks: Flow<List<FavoriteTrack>> = context.dataStore.data
        .map { decodeFavoriteTracks(it[favoriteTracksKey].orEmpty()) }
        .distinctUntilChanged()

    suspend fun saveFavoriteTrack(track: FavoriteTrack) {
        context.dataStore.edit { preferences ->
            val tracks = decodeFavoriteTracks(preferences[favoriteTracksKey].orEmpty())
            if (track !in tracks) {
                preferences[favoriteTracksKey] = (tracks + track).joinToString("\n") {
                    encodePoints(listOf(it.center)) + "|" + encodeCustomTrack(it.settings)
                }
            }
        }
    }

    private fun decodeFavoriteTracks(raw: String): List<FavoriteTrack> = raw.lineSequence().mapNotNull { line ->
        val parts = line.split('|', limit = 2)
        val center = decodePoints(parts[0]).singleOrNull()
            ?.takeIf { it.lat in -89.0..89.0 && it.lon in -180.0..180.0 }
        val settings = parts.getOrNull(1)?.let(::decodeCustomTrack)
        if (center != null && settings != null) FavoriteTrack(center, settings) else null
    }.toList()

    private fun encodeCustomTrack(track: CustomTrack): String =
        listOf(track.perimeterMeters, track.rotationDegrees, track.clockwise).joinToString(",")

    private fun decodeCustomTrack(raw: String): CustomTrack? {
        val values = raw.split(',')
        val perimeter = values.getOrNull(0)?.toDoubleOrNull() ?: return null
        val rotation = values.getOrNull(1)?.toDoubleOrNull() ?: return null
        val clockwise = values.getOrNull(2)?.toBooleanStrictOrNull() ?: return null
        return CustomTrack(perimeter, rotation, clockwise).takeIf { it.valid }
    }

    val settings: Flow<SavedSettings> = context.dataStore.data.map { preferences ->
        SavedSettings(
            speedKmh = preferences[speedKey]?.coerceIn(5f, 120f) ?: 5f,
            playbackMode = preferences[playbackModeKey]?.let { raw ->
                PlaybackMode.entries.firstOrNull { it.name == raw }
            } ?: PlaybackMode.Once,
            points = preferences[routePointsKey]?.let(::decodePoints).orEmpty(),
            trackName = preferences[trackNameKey].orEmpty(),
            trackCenter = preferences[trackCenterKey]?.let(::decodePoints)?.firstOrNull(),
            naturalRunEnabled = preferences[naturalRunEnabledKey] ?: true,
            customTrack = preferences[customTrackKey]?.let(::decodeCustomTrack),
            trackOrientation = preferences[trackOrientationKey]?.let { raw ->
                TrackOrientation.entries.firstOrNull { it.name == raw }
            } ?: TrackOrientation.Vertical,
        )
    }.distinctUntilChanged()

    suspend fun saveSpeed(speedKmh: Float) {
        context.dataStore.edit { it[speedKey] = speedKmh.coerceIn(5f, 120f) }
    }

    suspend fun savePlaybackMode(mode: PlaybackMode) {
        context.dataStore.edit { it[playbackModeKey] = mode.name }
    }

    suspend fun savePoints(points: List<RoutePoint>) {
        context.dataStore.edit {
            it[routePointsKey] = encodePoints(points)
            it.remove(customTrackKey)
        }
    }

    suspend fun saveCustomTrack(center: RoutePoint, settings: CustomTrack, route: List<RoutePoint>, speedKmh: Float) {
        context.dataStore.edit {
            it[routePointsKey] = encodePoints(route)
            it[trackNameKey] = "自定义跑道"
            it[trackCenterKey] = encodePoints(listOf(center))
            it[customTrackKey] = encodeCustomTrack(settings)
            it[playbackModeKey] = PlaybackMode.Loop.name
            it[speedKey] = speedKmh
        }
    }

    suspend fun saveTrack(name: String, center: RoutePoint, naturalRunEnabled: Boolean = true) {
        context.dataStore.edit {
            it.remove(customTrackKey)
            it[trackNameKey] = name
            it[trackCenterKey] = encodePoints(listOf(center))
            it[naturalRunEnabledKey] = naturalRunEnabled
        }
    }

    suspend fun saveTrackOrientation(orientation: TrackOrientation) {
        context.dataStore.edit { it[trackOrientationKey] = orientation.name }
    }

    private fun encodePoints(points: List<RoutePoint>): String = points.joinToString(";") { point ->
        listOfNotNull(
            point.lat.toString(),
            point.lon.toString(),
            point.altitude?.toString(),
        ).joinToString(",")
    }

    private fun decodePoints(raw: String): List<RoutePoint> {
        if (raw.isBlank()) return emptyList()
        return raw.split(";").mapNotNull { encoded ->
            val parts = encoded.split(",")
            val lat = parts.getOrNull(0)?.toDoubleOrNull()
            val lon = parts.getOrNull(1)?.toDoubleOrNull()
            if (lat == null || lon == null) {
                null
            } else {
                RoutePoint(lat = lat, lon = lon, altitude = parts.getOrNull(2)?.toDoubleOrNull())
            }
        }
    }
}
