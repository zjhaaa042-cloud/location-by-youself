package com.example.locationmocker.presentation.ui.components

import com.example.locationmocker.domain.track.TRACK_MIN_SPEED_KMH
import com.example.locationmocker.domain.track.TRACK_MAX_SPEED_KMH
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Place
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.DirectionsRun
import androidx.compose.material.icons.filled.Timeline
import androidx.compose.material.icons.filled.HealthAndSafety
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import com.example.locationmocker.domain.model.SimulationState
import com.example.locationmocker.presentation.TrackUiState
import com.example.locationmocker.presentation.EditMode
import com.example.locationmocker.presentation.MainUiState
import com.example.locationmocker.presentation.ui.theme.AppElevation
import com.example.locationmocker.presentation.ui.theme.AppIconSize
import com.example.locationmocker.presentation.ui.theme.AppSpacing
import com.example.locationmocker.presentation.ui.theme.appColors

@Composable
fun SimulationControlPanel(
    state: MainUiState,
    wasStopped: Boolean,
    onPlay: () -> Unit,
    onPause: () -> Unit,
    onResume: () -> Unit,
    onStop: () -> Unit,
    onOpenSettings: () -> Unit,
    onModeChanged: (EditMode) -> Unit,
    onSpeedChanged: (Float) -> Unit,
    onOpenCustomTrack: () -> Unit,
    onFavoriteTrack: (() -> Unit)?,
    onOpenSaved: () -> Unit,
    onOpenAppSettings: () -> Unit,
    onExportGpx: () -> Unit,
    onDiagnostics: () -> Unit,
    onUndo: () -> Unit,
    onClear: () -> Unit,
    compact: Boolean,
    modifier: Modifier = Modifier,
) {
    val presentation = state.simulationPresentation(wasStopped)
    val active = state.simulationState == SimulationState.Running ||
        state.simulationState == SimulationState.Paused
    val displayPoint = state.currentPoint ?: state.selectedPoint ?: state.devicePoint

    Card(
        modifier = modifier.semantics { stateDescription = presentation.badgeText },
        shape = RoundedCornerShape(24.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.97f),
            contentColor = MaterialTheme.colorScheme.onSurface,
        ),
        elevation = CardDefaults.cardElevation(defaultElevation = AppElevation.floating),
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(AppSpacing.md)) {
            Column(modifier = Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(AppSpacing.sm),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        if (!compact || state.simulationState is SimulationState.Error) {
                            Spacer(Modifier.height(AppSpacing.xs))
                            Text(
                                text = presentation.message,
                                style = MaterialTheme.typography.bodyMedium,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                    IconButton(onClick = onOpenSettings, modifier = Modifier.size(AppSpacing.touch)) {
                        Icon(Icons.Default.Tune, contentDescription = "打开模拟参数")
                    }
                }

                if (!compact && displayPoint != null) {
                    Spacer(Modifier.height(AppSpacing.sm))
                    Text(
                        text = when {
                            state.currentPoint != null -> "当前模拟坐标"
                            state.selectedPoint != null -> "已选坐标"
                            else -> "设备坐标"
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        text = displayPoint.formatCoordinate(),
                        style = MaterialTheme.typography.titleSmall.copy(fontFamily = FontFamily.Monospace),
                        fontWeight = FontWeight.SemiBold,
                    )
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    SimulationTile("路线模拟", Icons.Default.Timeline, MaterialTheme.colorScheme.primary,
                        Modifier.weight(1f), selected = state.editMode == EditMode.Route,
                        enabled = !active, onClick = { onModeChanged(EditMode.Route) })
                    SimulationTile("固定点", Icons.Default.Place, MaterialTheme.appColors.warning,
                        Modifier.weight(1f), selected = state.editMode == EditMode.Fixed,
                        enabled = !active, onClick = { onModeChanged(EditMode.Fixed) })
                    SimulationTile("跑道", Icons.Default.DirectionsRun, MaterialTheme.appColors.success,
                        Modifier.weight(1f), selected = state.editMode == EditMode.Track,
                        enabled = !active, onClick = { onModeChanged(EditMode.Track) })
                    if (active) {
                        val paused = state.simulationState == SimulationState.Paused
                        SimulationTile(if (paused) "继续" else "暂停",
                            if (paused) Icons.Default.PlayArrow else Icons.Default.Pause,
                            MaterialTheme.appColors.warning, Modifier.weight(1f),
                            onClick = if (paused) onResume else onPause)
                        SimulationTile("停止", Icons.Default.Stop, MaterialTheme.colorScheme.error,
                            Modifier.weight(1f), onClick = onStop)
                    }
                }
                if (state.editMode == EditMode.Track) {
                    Row {
                        if (!active) TextButton(onClick = onOpenCustomTrack) { Text("自定义跑道") }
                        if (onFavoriteTrack != null) {
                            TextButton(onClick = onFavoriteTrack) { Text("收藏此路线") }
                        }
                    }
                    val speed = state.speedKmh.coerceIn(TRACK_MIN_SPEED_KMH, TRACK_MAX_SPEED_KMH)
                    val paceSeconds = (3600f / speed).roundToInt()
                    Text(
                        "速度 %.1f km/h · 配速 %d:%02d /km".format(speed, paceSeconds / 60, paceSeconds % 60),
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Slider(
                        value = speed,
                        onValueChange = onSpeedChanged,
                        valueRange = TRACK_MIN_SPEED_KMH..TRACK_MAX_SPEED_KMH,
                        steps = 39,
                    )
                }

                if (!active) {
                    Spacer(Modifier.height(AppSpacing.xs))
                    Button(
                        onClick = onPlay,
                        enabled = state.editMode != EditMode.Track ||
                            (state.trackState is TrackUiState.Detected && state.points.size > 1),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Icon(Icons.Default.PlayArrow, contentDescription = null, modifier = Modifier.size(AppIconSize.compact))
                        Spacer(Modifier.width(AppSpacing.xs))
                        Text(if (state.editMode == EditMode.Track) "开始跑步" else "开始模拟")
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceEvenly,
                ) {
                    MapToolbarAction(Icons.Default.Settings, "设置", onOpenAppSettings)
                    MapToolbarAction(Icons.Default.Bookmark, "收藏", onOpenSaved)
                    MapToolbarAction(Icons.AutoMirrored.Filled.Undo, "撤销", onUndo, !active && state.points.isNotEmpty())
                    MapToolbarAction(Icons.Default.Delete, "清空", onClear, !active && state.points.isNotEmpty())
                    MapToolbarAction(Icons.Default.Share, "GPX", onExportGpx, state.points.isNotEmpty())
                    MapToolbarAction(Icons.Default.HealthAndSafety, "诊断", onDiagnostics)
                }
            }
        }
    }
}

@Composable
fun MapPlaybackBadge(state: MainUiState, wasStopped: Boolean) {
    val status = state.simulationPresentation(wasStopped)
    StatusBadge(text = status.badgeText, tone = status.tone)
}

@Composable
private fun SimulationTile(
    label: String,
    icon: ImageVector,
    tint: Color,
    modifier: Modifier,
    selected: Boolean = false,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.heightIn(min = 50.dp),
        shape = RoundedCornerShape(12.dp),
        color = tint.copy(alpha = if (selected) 0.24f else 0.12f),
        contentColor = tint.copy(alpha = if (!enabled && !selected) 0.55f else 1f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 3.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(20.dp))
            Text(label, style = MaterialTheme.typography.labelSmall, maxLines = 1)
        }
    }
}

@Composable
private fun MapToolbarAction(
    icon: ImageVector,
    label: String,
    onClick: () -> Unit,
    enabled: Boolean = true,
) {
    IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(44.dp)) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(18.dp))
            Text(label, style = MaterialTheme.typography.labelSmall, maxLines = 1)
        }
    }
}

private data class SimulationPresentation(
    val badgeText: String,
    val tone: MessageTone,
    val message: String,
)

private fun MainUiState.simulationPresentation(wasStopped: Boolean): SimulationPresentation = when (val value = simulationState) {
    SimulationState.Idle -> SimulationPresentation(
        badgeText = "未启动",
        tone = MessageTone.Neutral,
        message = if (editMode == EditMode.Track) "点击地图上的操场附近位置" else "搜索坐标或点击地图选择位置",
    )
    SimulationState.Ready -> SimulationPresentation(
        badgeText = if (wasStopped) "已停止" else "等待启动",
        tone = MessageTone.Info,
        message = if (wasStopped) {
            "模拟已停止，已选坐标仍然保留"
        } else {
            when (editMode) {
                EditMode.Fixed -> "位置已选择，可以开始模拟"
                EditMode.Route -> "已选择 ${points.size} 个路线点"
                EditMode.Track -> trackState.displayText()
            }
        },
    )
    SimulationState.Running -> SimulationPresentation(
        badgeText = "运行中",
        tone = MessageTone.Success,
        message = if (editMode == EditMode.Track) "正在输出自然跑步轨迹" else "正在持续输出模拟位置",
    )
    SimulationState.Paused -> SimulationPresentation(
        badgeText = "已暂停",
        tone = MessageTone.Warning,
        message = "当前位置已保留，可以继续或停止模拟",
    )
    is SimulationState.Error -> SimulationPresentation(
        badgeText = if (value.message.contains("定位")) "定位失败" else "无法启动",
        tone = MessageTone.Error,
        message = value.message,
    )
}
