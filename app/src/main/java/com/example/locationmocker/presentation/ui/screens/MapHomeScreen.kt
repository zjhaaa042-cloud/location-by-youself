package com.example.locationmocker.presentation.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material3.Card
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Layers
import androidx.compose.material.icons.filled.MyLocation
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.locationmocker.presentation.EditMode
import com.example.locationmocker.presentation.MainUiState
import com.example.locationmocker.presentation.ui.components.LocationSearchBar
import com.example.locationmocker.presentation.ui.components.MapPlaybackBadge
import com.example.locationmocker.presentation.ui.components.MessageTone
import com.example.locationmocker.presentation.ui.components.PermissionBanner
import com.example.locationmocker.presentation.ui.components.SimulationControlPanel
import com.example.locationmocker.presentation.ui.components.StateMessage
import com.example.locationmocker.presentation.ui.components.StatusBadge
import com.example.locationmocker.presentation.ui.theme.AppSpacing
import com.example.locationmocker.presentation.ui.theme.AppLayout

@Composable
fun MapHomeOverlay(
    state: MainUiState,
    mapLoaded: Boolean,
    mapLoadSlow: Boolean,
    wasStopped: Boolean,
    contentPadding: PaddingValues,
    onSearch: () -> Unit,
    satelliteMap: Boolean,
    onToggleMapType: () -> Unit,
    onModeChanged: (EditMode) -> Unit,
    editingTrack: Boolean,
    onNudgeTrack: (east: Double, north: Double) -> Unit,
    onCancelTrack: () -> Unit,
    onConfirmTrack: () -> Unit,
    onFavoriteTrack: (() -> Unit)?,
    onSpeedChanged: (Float) -> Unit,
    onOpenCustomTrack: () -> Unit,
    onOpenSaved: () -> Unit,
    onOpenAppSettings: () -> Unit,
    onExportGpx: () -> Unit,
    onDiagnostics: () -> Unit,
    onUndo: () -> Unit,
    onClear: () -> Unit,
    onLocateDevice: () -> Unit,
    onRequestPermissions: () -> Unit,
    onOpenLocationSettings: () -> Unit,
    onOpenDeveloperOptions: () -> Unit,
    onPlay: () -> Unit,
    onPause: () -> Unit,
    onResume: () -> Unit,
    onStop: () -> Unit,
    onOpenSettings: () -> Unit,
    modifier: Modifier = Modifier,
) {
    BoxWithConstraints(modifier = modifier.fillMaxSize()) {
        val compactHeight = maxHeight < AppLayout.compactLandscapeHeight
        val landscape = maxWidth > maxHeight
        val topAlignment = if (compactHeight && landscape) Alignment.TopStart else Alignment.TopCenter
        val bottomAlignment = if (compactHeight && landscape) Alignment.BottomEnd else Alignment.BottomCenter
        val topMaxWidth = if (compactHeight && landscape) {
            AppLayout.compactSearchWidth
        } else {
            AppLayout.maxMapOverlayWidth
        }
        val controlMaxWidth = if (compactHeight && landscape) {
            AppLayout.compactControlWidth
        } else {
            AppLayout.maxMapOverlayWidth
        }

        Column(
            modifier = Modifier
                .align(topAlignment)
                .statusBarsPadding()
                .padding(horizontal = AppSpacing.sm, vertical = AppSpacing.xs)
                .widthIn(max = topMaxWidth)
                .fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(AppSpacing.xs),
        ) {
            if (mapLoadSlow && !mapLoaded) {
                StateMessage(
                    title = "地图加载异常",
                    message = "请检查网络连接和高德地图服务配置；网络恢复后页面会继续等待加载。",
                    tone = MessageTone.Offline,
                )
            } else {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(AppSpacing.xs),
                ) {
                    MapPlaybackBadge(state, wasStopped)
                    if (!compactHeight) {
                        val count = if (state.editMode == EditMode.Track) 0 else state.points.size
                        StatusBadge(text = "标记点：$count", tone = MessageTone.Neutral)
                    }
                }
            }
            LocationSearchBar(onClick = onSearch, modifier = Modifier.fillMaxWidth())
            if (compactHeight) {
                if (!state.readiness.ready) {
                    StatusBadge(text = "权限未就绪，请前往设置", tone = MessageTone.Warning)
                }
            } else {
                PermissionBanner(
                    readiness = state.readiness,
                    onRequestPermissions = onRequestPermissions,
                    onOpenLocationSettings = onOpenLocationSettings,
                    onOpenDeveloperOptions = onOpenDeveloperOptions,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            val mapTools: @Composable () -> Unit = {
                val toolColors = IconButtonDefaults.filledIconButtonColors(
                    containerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.92f),
                    contentColor = MaterialTheme.colorScheme.primary,
                    disabledContainerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.80f),
                    disabledContentColor = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                FilledIconButton(onClick = onToggleMapType, colors = toolColors, modifier = Modifier.size(44.dp)) {
                    Icon(Icons.Default.Layers, contentDescription = if (satelliteMap) "切换标准地图" else "切换卫星地图")
                }
                FilledIconButton(
                    onClick = onLocateDevice,
                    enabled = state.devicePoint != null,
                    colors = toolColors,
                    modifier = Modifier.size(44.dp),
                ) {
                    Icon(Icons.Default.MyLocation, contentDescription = "定位到当前位置")
                }
            }
            if (landscape) {
                Row(Modifier.align(Alignment.End), horizontalArrangement = Arrangement.spacedBy(6.dp)) { mapTools() }
            } else {
                Column(Modifier.align(Alignment.End), verticalArrangement = Arrangement.spacedBy(6.dp)) { mapTools() }
            }
        }

        val panelModifier = Modifier
            .align(bottomAlignment)
            .navigationBarsPadding()
            .padding(
                start = AppSpacing.sm,
                end = AppSpacing.sm,
                bottom = contentPadding.calculateBottomPadding() + AppSpacing.sm,
            )
            .widthIn(max = controlMaxWidth)
            .fillMaxWidth()

        if (editingTrack) {
            TrackAdjustmentPanel(onNudgeTrack, onCancelTrack, onConfirmTrack, panelModifier)
        } else SimulationControlPanel(
            state = state,
            wasStopped = wasStopped,
            onPlay = onPlay,
            onPause = onPause,
            onResume = onResume,
            onStop = onStop,
            onOpenSettings = onOpenSettings,
            onModeChanged = onModeChanged,
            onSpeedChanged = onSpeedChanged,
            onOpenCustomTrack = onOpenCustomTrack,
            onFavoriteTrack = onFavoriteTrack,
            onOpenSaved = onOpenSaved,
            onOpenAppSettings = onOpenAppSettings,
            onExportGpx = onExportGpx,
            onDiagnostics = onDiagnostics,
            onUndo = onUndo,
            onClear = onClear,
            compact = compactHeight,
            modifier = panelModifier,
        )
    }
}

@Composable
private fun TrackAdjustmentPanel(
    onNudge: (Double, Double) -> Unit,
    onCancel: () -> Unit,
    onConfirm: () -> Unit,
    modifier: Modifier,
) {
    Card(modifier = modifier) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(AppSpacing.sm),
            verticalArrangement = Arrangement.spacedBy(AppSpacing.xs),
        ) {
            Text("400 米跑道预览", style = MaterialTheme.typography.titleMedium)
            Text("拖动跑道，或用方向键每次微调 2 米", style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                OutlinedButton(onClick = { onNudge(-2.0, 0.0) }) { Text("左") }
                OutlinedButton(onClick = { onNudge(0.0, 2.0) }) { Text("上") }
                OutlinedButton(onClick = { onNudge(0.0, -2.0) }) { Text("下") }
                OutlinedButton(onClick = { onNudge(2.0, 0.0) }) { Text("右") }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onCancel) { Text("取消") }
                Button(onClick = onConfirm) { Text("确认跑道") }
            }
        }
    }
}
