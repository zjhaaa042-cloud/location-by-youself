package com.example.locationmocker.presentation.ui.components

import android.annotation.SuppressLint
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Looper
import android.os.SystemClock
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.example.locationmocker.presentation.ui.theme.AppSpacing
import java.util.Locale
import kotlinx.coroutines.delay

private val diagnosticProviders = listOf(
    LocationManager.GPS_PROVIDER to "GPS",
    LocationManager.NETWORK_PROVIDER to "网络",
    "fused" to "系统融合",
)
private const val STALE_SAMPLE_MS = 5_000L
private const val MATCH_WINDOW_MS = 100L

@SuppressLint("MissingPermission")
@Composable
fun LocationDiagnostics(mapLoaded: Boolean, missingPermissions: List<String>) {
    val context = LocalContext.current
    val manager = remember(context) { context.getSystemService(LocationManager::class.java) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val samples = remember { mutableStateMapOf<String, Location>() }
    val errors = remember { mutableStateMapOf<String, String>() }
    var nowNanos by remember { mutableLongStateOf(SystemClock.elapsedRealtimeNanos()) }

    DisposableEffect(manager, lifecycle) {
        val listeners = mutableListOf<LocationListener>()
        fun unsubscribe() {
            listeners.forEach(manager::removeUpdates)
            listeners.clear()
        }
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> {
                    samples.clear()
                    errors.clear()
                    diagnosticProviders.forEach { (provider, _) ->
                        val listener = object : LocationListener {
                            override fun onLocationChanged(location: Location) {
                                samples[provider] = location
                                nowNanos = SystemClock.elapsedRealtimeNanos()
                            }

                            override fun onProviderEnabled(provider: String) {
                                errors.remove(provider)
                            }

                            override fun onProviderDisabled(provider: String) {
                                errors[provider] = "系统来源已停用"
                                samples.remove(provider)
                            }
                        }
                        try {
                            // Use live callbacks so a cached fix cannot look like a new update.
                            manager.requestLocationUpdates(provider, 0L, 0f, listener, Looper.getMainLooper())
                            listeners += listener
                        } catch (_: SecurityException) {
                            errors[provider] = "权限不足"
                        } catch (_: IllegalArgumentException) {
                            errors[provider] = "系统来源不可用"
                        }
                    }
                }
                Lifecycle.Event.ON_STOP -> unsubscribe()
                else -> Unit
            }
        }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            unsubscribe()
        }
    }
    LaunchedEffect(Unit) {
        while (true) {
            delay(500)
            nowNanos = SystemClock.elapsedRealtimeNanos()
        }
    }

    val fixes = diagnosticProviders.mapNotNull { (provider, _) -> samples[provider] }
    Column(
        modifier = Modifier.verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(AppSpacing.sm),
    ) {
        Text(if (mapLoaded) "地图已加载" else "等待地图加载")
        if (missingPermissions.isNotEmpty()) Text("待设置：" + missingPermissions.joinToString("、"))

        diagnosticProviders.forEach { (provider, label) ->
            val fix = samples[provider]
            Column {
                Text(label, style = MaterialTheme.typography.titleSmall)
                Text(
                    errors[provider] ?: if (fix == null) {
                        "等待实时样本"
                    } else {
                        val age = fix.ageMillis(nowNanos)
                        val kind = if (fix.isMockSample()) "模拟位置" else "无模拟标记"
                        val coordinates = String.format(Locale.ROOT, "%.6f, %.6f", fix.latitude, fix.longitude)
                        val ageLabel = if (age > STALE_SAMPLE_MS) "已停止更新" else "最近更新"
                        "$kind · $ageLabel " + String.format(Locale.ROOT, "%.1f 秒前", age / 1_000.0) +
                            "\n" + coordinates
                    },
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        Text(
            compareFixes(fixes, nowNanos),
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

private fun compareFixes(fixes: List<Location>, nowNanos: Long): String {
    if (fixes.size != diagnosticProviders.size || fixes.any { it.ageMillis(nowNanos) > STALE_SAMPLE_MS }) {
        return "等待三路新样本后对照"
    }
    if (fixes.any { !it.isMockSample() }) return "三路均收到位置，其中有样本无模拟标记"
    val earliest = fixes.minOf { it.elapsedRealtimeNanos }
    val latest = fixes.maxOf { it.elapsedRealtimeNanos }
    if (latest - earliest > MATCH_WINDOW_MS * 1_000_000L) return "三路正在更新，等待同一时间段的样本"

    val maxDistance = fixes.indices.maxOf { index ->
        fixes.drop(index).maxOf { other -> fixes[index].distanceTo(other) }
    }
    return String.format(Locale.ROOT, "三路模拟样本最大间距 %.2f 米", maxDistance)
}

private fun Location.ageMillis(nowNanos: Long): Long =
    ((nowNanos - elapsedRealtimeNanos) / 1_000_000L).coerceAtLeast(0L)

@Suppress("DEPRECATION")
private fun Location.isMockSample(): Boolean =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) isMock else isFromMockProvider
