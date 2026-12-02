package com.example.locationmocker.service

import com.example.locationmocker.domain.track.TRACK_MIN_SPEED_KMH
import com.example.locationmocker.domain.track.TRACK_MAX_SPEED_KMH
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import com.example.locationmocker.MainActivity
import com.example.locationmocker.R
import com.example.locationmocker.domain.model.PlaybackMode
import com.example.locationmocker.domain.model.RoutePoint
import com.example.locationmocker.domain.model.RouteProfile
import com.example.locationmocker.domain.model.SimulationConfig
import com.example.locationmocker.domain.route.PlaybackCursor
import com.example.locationmocker.domain.route.RoutePlanner
import com.example.locationmocker.domain.route.StationaryFixCursor
import com.example.locationmocker.domain.track.NaturalRunCursor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class MockLocationService : Service() {
    private val serviceJob = SupervisorJob()
    private val scope = CoroutineScope(serviceJob + Dispatchers.Default)
    private lateinit var mockController: MockLocationController
    private var runnerJob: Job? = null
    private var activeNaturalCursor: NaturalRunCursor? = null
    private var paused = false
    private var wakeLock: PowerManager.WakeLock? = null

    override fun onCreate() {
        super.onCreate()
        mockController = MockLocationController(this)
        ensureNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // 系统重启服务、或任务被移除后拉活时 intent 为空/为 RESTORE：
        // 优先恢复跑道模拟（持久化了完整配置），其次恢复固定点。
        if (intent == null || intent.action == ACTION_RESTORE) {
            val routeConfig = readPersistedRouteConfig()
            if (routeConfig != null) {
                startRoute(routeConfig)
                return START_STICKY
            }
            val restoredPoint = readPersistedFixedPoint()
            if (restoredPoint == null) {
                stopSelf(startId)
                return START_NOT_STICKY
            }
            startFixed(restoredPoint)
            return START_STICKY
        }
        when (intent.action) {
            ACTION_START_FIXED -> startFixed(intent)
            ACTION_START_ROUTE -> startRoute(intent)
            ACTION_PAUSE -> {
                paused = true
                SimulationProgressBus.setPaused(true)
                updateNotification()
            }
            ACTION_RESUME -> {
                paused = false
                SimulationProgressBus.setPaused(false)
                updateNotification()
            }
            ACTION_UPDATE_SPEED -> updateSpeed(intent)
            ACTION_STOP -> stopSimulation(clearProgress = true)
        }
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        // 从最近任务划掉时，主动把前台服务重新拉起，避免定位中断
        try {
            val restore = Intent(applicationContext, MockLocationService::class.java)
                .setAction(ACTION_RESTORE)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                applicationContext.startForegroundService(restore)
            } else {
                applicationContext.startService(restore)
            }
        } catch (_: Exception) {
            // 后台启动受限时忽略，系统仍会按 START_STICKY 尝试重启
        }
        super.onTaskRemoved(rootIntent)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        runnerJob?.cancel()
        serviceJob.cancel()
        releaseWakeLock()
        mockController.stop()
        super.onDestroy()
    }

    /**
     * 持有 PARTIAL_WAKE_LOCK：后台 CPU 休眠时协程 delay 会被一并冻住，
     * 位置推送随之停摆；持锁可保证后台持续按间隔推送。
     */
    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        val powerManager = getSystemService(PowerManager::class.java) ?: return
        wakeLock = powerManager.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "LocationMocker::MockLocation",
        ).apply {
            setReferenceCounted(false)
            acquire()
        }
    }

    private fun releaseWakeLock() {
        wakeLock?.let { lock ->
            if (lock.isHeld) lock.release()
        }
        wakeLock = null
    }

    private fun startFixed(intent: Intent) {
        val point = intent.readPoints().firstOrNull() ?: return
        persistFixedPoint(point)
        startFixed(point)
    }

    private fun startFixed(point: RoutePoint) {
        activeNaturalCursor = null
        acquireWakeLock()
        val stationaryCursor = StationaryFixCursor(point)
        paused = false
        SimulationProgressBus.update(
            SimulationProgress(
                point = point,
                speedMetersPerSecond = 0f,
                bearingDegrees = 0f,
                isRoute = false,
            ),
        )
        startForeground(NOTIFICATION_ID, buildNotification(paused = false))
        runnerJob?.cancel()
        runnerJob = scope.launch {
            while (isActive) {
                if (!paused) {
                    try {
                        val sample = stationaryCursor.next()
                        mockController.pushLocation(
                            point = sample.point,
                            speedMetersPerSecond = sample.speedMetersPerSecond,
                            bearingDegrees = sample.bearingDegrees,
                        )
                        SimulationProgressBus.update(
                            SimulationProgress(
                                point = point,
                                speedMetersPerSecond = 0f,
                                bearingDegrees = 0f,
                                isRoute = false,
                            ),
                        )
                    } catch (error: RuntimeException) {
                        reportMockWriteFailure(error)
                        return@launch
                    }
                }
                delay(FIXED_INTERVAL_MS)
            }
        }
    }

    private fun startRoute(intent: Intent) {
        val points = intent.readPoints()
        if (points.isEmpty()) return
        val speedKmh = intent.getFloatExtra(EXTRA_SPEED_KMH, 5f).coerceIn(5f, 120f)
        val mode = intent.getStringExtra(EXTRA_PLAYBACK_MODE)?.let { raw ->
            PlaybackMode.entries.firstOrNull { it.name == raw }
        } ?: PlaybackMode.Once
        val intervalMs = intent.getLongExtra(EXTRA_UPDATE_INTERVAL_MS, DEFAULT_INTERVAL_MS)
        val routeProfile = intent.getStringExtra(EXTRA_ROUTE_PROFILE)?.let { raw ->
            RouteProfile.entries.firstOrNull { it.name == raw }
        } ?: RouteProfile.Manual
        startRoute(SimulationConfig(points, speedKmh, mode, intervalMs, routeProfile))
    }

    private fun startRoute(config: SimulationConfig) {
        if (config.points.isEmpty()) return
        clearPersistedFixedPoint()
        persistRouteConfig(config)
        acquireWakeLock()
        val points = config.points
        val mode = config.mode
        val routeProfile = config.routeProfile
        val effectiveIntervalMs = if (routeProfile == RouteProfile.TrackRunning) {
            TRACK_RUNNING_INTERVAL_MS
        } else {
            config.updateIntervalMs
        }
        val effectiveConfig = SimulationConfig(
            points,
            config.speedKmh,
            mode,
            effectiveIntervalMs,
            routeProfile,
        )
        val manualCursor = if (routeProfile == RouteProfile.Manual) {
            PlaybackCursor(RoutePlanner().buildSamples(effectiveConfig), mode)
        } else {
            null
        }
        val naturalCursor = if (routeProfile == RouteProfile.TrackRunning) {
            NaturalRunCursor(
                points,
                mode,
                config.speedKmh.coerceIn(TRACK_MIN_SPEED_KMH, TRACK_MAX_SPEED_KMH),
                effectiveIntervalMs,
            )
        } else {
            null
        }
        activeNaturalCursor = naturalCursor

        paused = false
        startForeground(NOTIFICATION_ID, buildNotification(paused = false))
        runnerJob?.cancel()
        runnerJob = scope.launch {
            while (isActive) {
                if (!paused) {
                    val sample = naturalCursor?.next() ?: manualCursor?.next()
                    if (sample == null) {
                        stopSimulation(clearProgress = true)
                        return@launch
                    }
                    try {
                        mockController.pushLocation(
                            point = sample.point,
                            speedMetersPerSecond = sample.speedMetersPerSecond,
                            bearingDegrees = sample.bearingDegrees,
                        )
                        SimulationProgressBus.update(
                            SimulationProgress(
                                point = sample.point,
                                speedMetersPerSecond = sample.speedMetersPerSecond,
                                bearingDegrees = sample.bearingDegrees,
                                isRoute = true,
                            ),
                        )
                    } catch (error: RuntimeException) {
                        reportMockWriteFailure(error)
                        return@launch
                    }
                }
                delay(effectiveIntervalMs)
            }
        }
    }

    private fun reportMockWriteFailure(error: RuntimeException) {
        SimulationProgressBus.fail(
            "\u6a21\u62df\u5b9a\u4f4d\u5199\u5165\u5931\u8d25\uff1a${
                error.message ?: "\u8bf7\u786e\u8ba4\u5df2\u9009\u62e9\u6a21\u62df\u4f4d\u7f6e\u5e94\u7528"
            }",
        )
        stopSimulation(clearProgress = false)
    }

    private fun updateSpeed(intent: Intent) {
        val speedKmh = intent.getFloatExtra(EXTRA_SPEED_KMH, 8.5f).coerceIn(TRACK_MIN_SPEED_KMH, TRACK_MAX_SPEED_KMH)
        activeNaturalCursor?.updateBaseSpeedKmh(speedKmh)
    }

    private fun stopSimulation(clearProgress: Boolean) {
        runnerJob?.cancel()
        runnerJob = null
        activeNaturalCursor = null
        clearPersistedFixedPoint()
        // 用户主动停止时清掉持久化配置，避免服务重启后又自动开跑
        clearPersistedRoute()
        releaseWakeLock()
        mockController.stop()
        if (clearProgress) {
            SimulationProgressBus.clear()
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun updateNotification() {
        getSystemService(NotificationManager::class.java)
            .notify(NOTIFICATION_ID, buildNotification(paused = paused))
    }

    private fun buildNotification(paused: Boolean): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val pauseAction = if (paused) ACTION_RESUME else ACTION_PAUSE
        val pauseTitle = if (paused) "\u7ee7\u7eed" else "\u6682\u505c"
        val pauseIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, MockLocationService::class.java).setAction(pauseAction),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val stopIntent = PendingIntent.getService(
            this,
            2,
            Intent(this, MockLocationService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setContentTitle("\u5b9a\u4f4d\u6a21\u62df\u8fd0\u884c\u4e2d")
            .setContentText("\u901a\u8fc7\u7cfb\u7edf\u6a21\u62df\u5b9a\u4f4d\u63a5\u53e3\u8f93\u51fa\u4f4d\u7f6e")
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .addAction(android.R.drawable.ic_media_pause, pauseTitle, pauseIntent)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "\u505c\u6b62", stopIntent)
            .build()
    }

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.mock_service_channel),
            NotificationManager.IMPORTANCE_LOW,
        )
        manager.createNotificationChannel(channel)
    }

    private fun Intent.readPoints(): List<RoutePoint> {
        val lats = getDoubleArrayExtra(EXTRA_LATS) ?: DoubleArray(0)
        val lons = getDoubleArrayExtra(EXTRA_LONS) ?: DoubleArray(0)
        val pointCount = minOf(lats.size, lons.size)
        return List(pointCount) { index ->
            RoutePoint(lat = lats[index], lon = lons[index])
        }
    }

    private fun persistFixedPoint(point: RoutePoint) {
        getSharedPreferences(SESSION_PREFERENCES, MODE_PRIVATE)
            .edit()
            .putLong(KEY_FIXED_LATITUDE, point.lat.toBits())
            .putLong(KEY_FIXED_LONGITUDE, point.lon.toBits())
            .apply()
    }

    private fun readPersistedFixedPoint(): RoutePoint? {
        val preferences = getSharedPreferences(SESSION_PREFERENCES, MODE_PRIVATE)
        if (
            !preferences.contains(KEY_FIXED_LATITUDE) ||
            !preferences.contains(KEY_FIXED_LONGITUDE)
        ) {
            return null
        }
        return RoutePoint(
            lat = Double.fromBits(preferences.getLong(KEY_FIXED_LATITUDE, 0L)),
            lon = Double.fromBits(preferences.getLong(KEY_FIXED_LONGITUDE, 0L)),
        )
    }

    private fun clearPersistedFixedPoint() {
        getSharedPreferences(SESSION_PREFERENCES, MODE_PRIVATE)
            .edit()
            .remove(KEY_FIXED_LATITUDE)
            .remove(KEY_FIXED_LONGITUDE)
            .apply()
    }

    /** 持久化整条跑道配置，供服务被系统重启或任务移除后恢复。 */
    private fun persistRouteConfig(config: SimulationConfig) {
        val lats = config.points.joinToString(",") { it.lat.toString() }
        val lons = config.points.joinToString(",") { it.lon.toString() }
        getSharedPreferences(SESSION_PREFERENCES, MODE_PRIVATE)
            .edit()
            .putString(KEY_ROUTE_LATS, lats)
            .putString(KEY_ROUTE_LONS, lons)
            .putFloat(KEY_ROUTE_SPEED_KMH, config.speedKmh)
            .putString(KEY_ROUTE_MODE, config.mode.name)
            .putLong(KEY_ROUTE_INTERVAL_MS, config.updateIntervalMs)
            .putString(KEY_ROUTE_PROFILE, config.routeProfile.name)
            .apply()
    }

    private fun readPersistedRouteConfig(): SimulationConfig? {
        val preferences = getSharedPreferences(SESSION_PREFERENCES, MODE_PRIVATE)
        val rawLats = preferences.getString(KEY_ROUTE_LATS, null) ?: return null
        val rawLons = preferences.getString(KEY_ROUTE_LONS, null) ?: return null
        val latValues = rawLats.split(",").mapNotNull { it.toDoubleOrNull() }
        val lonValues = rawLons.split(",").mapNotNull { it.toDoubleOrNull() }
        if (latValues.isEmpty() || latValues.size != lonValues.size) return null
        val points = latValues.indices.map { RoutePoint(latValues[it], lonValues[it]) }
        val mode = PlaybackMode.entries.firstOrNull {
            it.name == preferences.getString(KEY_ROUTE_MODE, null)
        } ?: PlaybackMode.Once
        val profile = RouteProfile.entries.firstOrNull {
            it.name == preferences.getString(KEY_ROUTE_PROFILE, null)
        } ?: RouteProfile.Manual
        return SimulationConfig(
            points = points,
            speedKmh = preferences.getFloat(KEY_ROUTE_SPEED_KMH, 8.5f),
            mode = mode,
            updateIntervalMs = preferences.getLong(KEY_ROUTE_INTERVAL_MS, DEFAULT_INTERVAL_MS),
            routeProfile = profile,
        )
    }

    private fun clearPersistedRoute() {
        getSharedPreferences(SESSION_PREFERENCES, MODE_PRIVATE)
            .edit()
            .remove(KEY_ROUTE_LATS)
            .remove(KEY_ROUTE_LONS)
            .remove(KEY_ROUTE_SPEED_KMH)
            .remove(KEY_ROUTE_MODE)
            .remove(KEY_ROUTE_INTERVAL_MS)
            .remove(KEY_ROUTE_PROFILE)
            .apply()
    }

    companion object {
        private const val CHANNEL_ID = "mock_location"
        private const val NOTIFICATION_ID = 31
        private const val SESSION_PREFERENCES = "mock_location_session"
        private const val KEY_FIXED_LATITUDE = "fixed_latitude"
        private const val KEY_FIXED_LONGITUDE = "fixed_longitude"
        private const val KEY_ROUTE_LATS = "route_lats"
        private const val KEY_ROUTE_LONS = "route_lons"
        private const val KEY_ROUTE_SPEED_KMH = "route_speed_kmh"
        private const val KEY_ROUTE_MODE = "route_mode"
        private const val KEY_ROUTE_INTERVAL_MS = "route_interval_ms"
        private const val KEY_ROUTE_PROFILE = "route_profile"
        private const val DEFAULT_INTERVAL_MS = 1_000L
        private const val FIXED_INTERVAL_MS = 250L
        private const val TRACK_RUNNING_INTERVAL_MS = 120L

        const val ACTION_START_FIXED = "com.example.locationmocker.START_FIXED"
        const val ACTION_START_ROUTE = "com.example.locationmocker.START_ROUTE"
        const val ACTION_PAUSE = "com.example.locationmocker.PAUSE"
        const val ACTION_RESUME = "com.example.locationmocker.RESUME"
        const val ACTION_UPDATE_SPEED = "com.example.locationmocker.UPDATE_SPEED"
        const val ACTION_STOP = "com.example.locationmocker.STOP"
        const val ACTION_RESTORE = "com.example.locationmocker.RESTORE"

        private const val EXTRA_LATS = "lats"
        private const val EXTRA_LONS = "lons"
        private const val EXTRA_SPEED_KMH = "speed_kmh"
        private const val EXTRA_PLAYBACK_MODE = "playback_mode"
        private const val EXTRA_UPDATE_INTERVAL_MS = "update_interval_ms"
        private const val EXTRA_ROUTE_PROFILE = "route_profile"

        fun startFixedIntent(context: Context, point: RoutePoint): Intent =
            Intent(context, MockLocationService::class.java)
                .setAction(ACTION_START_FIXED)
                .putExtra(EXTRA_LATS, doubleArrayOf(point.lat))
                .putExtra(EXTRA_LONS, doubleArrayOf(point.lon))

        fun startRouteIntent(context: Context, config: SimulationConfig): Intent =
            Intent(context, MockLocationService::class.java)
                .setAction(ACTION_START_ROUTE)
                .putExtra(EXTRA_LATS, config.points.map { it.lat }.toDoubleArray())
                .putExtra(EXTRA_LONS, config.points.map { it.lon }.toDoubleArray())
                .putExtra(EXTRA_SPEED_KMH, config.speedKmh)
                .putExtra(EXTRA_PLAYBACK_MODE, config.mode.name)
                .putExtra(EXTRA_UPDATE_INTERVAL_MS, config.updateIntervalMs)
                .putExtra(EXTRA_ROUTE_PROFILE, config.routeProfile.name)

        fun stopIntent(context: Context): Intent =
            Intent(context, MockLocationService::class.java).setAction(ACTION_STOP)

        fun updateSpeedIntent(context: Context, speedKmh: Float): Intent =
            Intent(context, MockLocationService::class.java)
                .setAction(ACTION_UPDATE_SPEED)
                .putExtra(EXTRA_SPEED_KMH, speedKmh)
    }
}
