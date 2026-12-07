package com.example.locationmocker.presentation

import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import com.example.locationmocker.data.FavoriteTrack
import com.example.locationmocker.domain.model.RoutePoint
import com.example.locationmocker.domain.model.SimulationState
import com.example.locationmocker.domain.track.CustomTrack
import com.example.locationmocker.domain.track.TrackRoutePlanner
import java.io.IOException
import com.example.locationmocker.domain.route.createRouteGpx
import com.example.locationmocker.domain.track.TrackOrientation
import com.example.locationmocker.presentation.ui.components.AppBottomNavigation
import com.example.locationmocker.presentation.ui.components.AppDestination
import com.example.locationmocker.presentation.ui.components.CustomTrackDialog
import com.example.locationmocker.presentation.ui.components.LocationDiagnostics
import com.example.locationmocker.presentation.ui.components.SimulationSettingsSheet
import com.example.locationmocker.presentation.ui.screens.MapHomeOverlay
import com.example.locationmocker.presentation.ui.screens.SavedScreen
import com.example.locationmocker.presentation.ui.screens.SearchScreen
import com.example.locationmocker.presentation.ui.screens.SettingsScreen
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun MainScreen(
    viewModel: MainViewModel,
    onRequestPermissions: () -> Unit,
) {
    val uiState by viewModel.uiState.collectAsState()
    var destinationName by rememberSaveable { mutableStateOf(AppDestination.Map.name) }
    val destination = AppDestination.valueOf(destinationName)
    var satelliteMap by rememberSaveable { mutableStateOf(false) }
    var customTrackEditorOpen by rememberSaveable { mutableStateOf(false) }
    var diagnosticsOpen by rememberSaveable { mutableStateOf(false) }
    val darkMap = isSystemInDarkTheme()
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var exportPoints by remember { mutableStateOf(emptyList<RoutePoint>()) }
    val exportGpx = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/gpx+xml")) { uri ->
        val points = exportPoints
        exportPoints = emptyList()
        if (uri != null && points.isNotEmpty()) {
            scope.launch {
                val success = withContext(Dispatchers.IO) {
                    runCatching {
                        val stream = requireNotNull(context.contentResolver.openOutputStream(uri))
                        stream.bufferedWriter(Charsets.UTF_8).use { it.write(createRouteGpx(points)) }
                    }.isSuccess
                }
                snackbar.showSnackbar(if (success) "GPX 已保存" else "GPX 保存失败")
            }
        }
    }
    var controlsExpanded by rememberSaveable { mutableStateOf(false) }
    var mapLoaded by rememberSaveable { mutableStateOf(false) }
    var mapLoadSlow by rememberSaveable { mutableStateOf(false) }
    var wasStopped by rememberSaveable { mutableStateOf(false) }
    var locateDeviceRequestId by rememberSaveable { mutableIntStateOf(0) }
    var trackDetectionRequestId by rememberSaveable { mutableIntStateOf(0) }
    var trackDetectionTarget by remember { mutableStateOf<RoutePoint?>(null) }
    var mapCenter by remember { mutableStateOf<RoutePoint?>(null) }
    var trackFocus by remember { mutableStateOf<Pair<Int, RoutePoint>?>(null) }
    var draft by remember { mutableStateOf<FavoriteTrack?>(null) }
    val favoriteTracks by viewModel.favoriteTracks.collectAsState(emptyList())
    val planner = remember { TrackRoutePlanner() }
    val draftPoints = remember(draft) {
        draft?.let { planner.buildCustomRoute(it.center, it.settings) }
    }
    val active = uiState.simulationState == SimulationState.Running ||
        uiState.simulationState == SimulationState.Paused
    val confirmedTrack = (uiState.trackState as? TrackUiState.Detected)?.let { detected ->
        uiState.customTrack?.takeIf { uiState.editMode == EditMode.Track && uiState.points.size > 1 }
            ?.let { FavoriteTrack(detected.center, it) }
    }

    fun focusTrack(center: RoutePoint) {
        trackFocus = Pair((trackFocus?.first ?: 0) + 1, center)
    }

    fun startTrackDraft() {
        val center = mapCenter ?: uiState.devicePoint
        if (center == null || center.lat !in -89.0..89.0) {
            scope.launch { snackbar.showSnackbar("请等待地图加载后再试") }
            return
        }
        val angle = if (uiState.trackOrientation == TrackOrientation.Vertical) 90.0 else 0.0
        draft = FavoriteTrack(center, CustomTrack(400.0, angle, false))
        focusTrack(center)
    }

    fun navigateTo(next: AppDestination) {
        destinationName = next.name
    }

    fun selectCoordinate(point: RoutePoint) {
        wasStopped = false
        viewModel.onMapTapped(point.lat, point.lon)
        navigateTo(AppDestination.Map)
    }

    LaunchedEffect(mapLoaded) {
        mapLoadSlow = false
        if (!mapLoaded) {
            delay(12_000)
            if (!mapLoaded) mapLoadSlow = true
        }
    }

    BackHandler(enabled = draft != null || controlsExpanded || destination != AppDestination.Map) {
        when {
            draft != null -> draft = null
            controlsExpanded -> controlsExpanded = false
            destination != AppDestination.Map -> navigateTo(AppDestination.Map)
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        Scaffold(
            modifier = Modifier.fillMaxSize(),
            containerColor = androidx.compose.ui.graphics.Color.Transparent,
            snackbarHost = { SnackbarHost(snackbar) },
            bottomBar = {
                if (destination == AppDestination.Saved || destination == AppDestination.Settings) {
                    AppBottomNavigation(current = destination, onSelect = ::navigateTo)
                }
            },
        ) { innerPadding ->
            AmapView(
                points = draftPoints ?: uiState.points,
                satelliteMap = satelliteMap,
                darkMap = darkMap,
                devicePoint = uiState.devicePoint,
                currentPoint = uiState.currentPoint,
                traveledPoints = if (draft == null) uiState.traveledPoints else emptyList(),
                routeMode = draft != null || uiState.editMode != EditMode.Fixed,
                showPointMarkers = draft == null && uiState.editMode != EditMode.Track,
                enableTrackSegmentation = draft == null && confirmedTrack == null && uiState.editMode == EditMode.Track,
                locateDeviceRequestId = locateDeviceRequestId,
                trackDetectionRequestId = trackDetectionRequestId,
                trackDetectionTarget = trackDetectionTarget,
                trackFocus = trackFocus,
                keepTrackFraming = uiState.editMode == EditMode.Track,
                draftTrackCenter = draft?.center,
                onDragTrack = { center ->
                    if (center.lat in -89.0..89.0) draft = draft?.copy(center = center)
                },
                onCameraTarget = { mapCenter = it },
                onMapLoaded = { mapLoaded = true },
                onDeviceLocationChanged = viewModel::onDeviceLocationChanged,
                onMapTapped = { lat, lon, segmentedTrack ->
                    val preview = draft
                    if (preview != null) {
                        if (lat in -89.0..89.0) draft = preview.copy(center = RoutePoint(lat, lon))
                    } else if (confirmedTrack == null) {
                        wasStopped = false
                        viewModel.onMapTapped(lat, lon, segmentedTrack)
                    }
                },
                onTrackDetectionRequested = viewModel::detectTrackWithSegment,
                modifier = Modifier.fillMaxSize(),
            )

            when (destination) {
                AppDestination.Map -> MapHomeOverlay(
                    state = uiState,
                    mapLoaded = mapLoaded,
                    mapLoadSlow = mapLoadSlow,
                    wasStopped = wasStopped,
                    contentPadding = innerPadding,
                    onSearch = {
                        draft = null
                        navigateTo(AppDestination.Search)
                    },
                    satelliteMap = satelliteMap,
                    onToggleMapType = { satelliteMap = !satelliteMap },
                    onModeChanged = { mode ->
                        if (mode == EditMode.Track) startTrackDraft() else viewModel.setEditMode(mode)
                    },
                    editingTrack = draft != null,
                    onNudgeTrack = { east, north ->
                        draft?.let { preview ->
                            val next = TrackRoutePlanner.LocalProjection(preview.center)
                                .unproject(TrackRoutePlanner.ProjectedPoint(east, north))
                            if (next.lat in -89.0..89.0) {
                                val longitude = (next.lon + 540.0) % 360.0 - 180.0
                                draft = preview.copy(center = next.copy(lon = longitude))
                            }
                        }
                    },
                    onCancelTrack = { draft = null },
                    onConfirmTrack = {
                        draft?.let { viewModel.saveCustomTrack(it.center, it.settings) }
                        draft = null
                        wasStopped = false
                    },
                    onFavoriteTrack = confirmedTrack?.let { track ->
                        {
                            scope.launch {
                                try {
                                    viewModel.saveFavoriteTrack(track)
                                    snackbar.showSnackbar("已收藏此路线")
                                } catch (_: IOException) {
                                    snackbar.showSnackbar("收藏保存失败，请重试")
                                }
                            }
                            Unit
                        }
                    },
                    onSpeedChanged = viewModel::setSpeed,
                    onOpenCustomTrack = { customTrackEditorOpen = true },
                    onOpenSaved = { navigateTo(AppDestination.Saved) },
                    onOpenAppSettings = { navigateTo(AppDestination.Settings) },
                    onExportGpx = {
                        exportPoints = uiState.points.toList()
                        exportGpx.launch("LocationMocker.gpx")
                    },
                    onDiagnostics = {
                        viewModel.refreshReadiness()
                        diagnosticsOpen = true
                    },
                    onUndo = viewModel::undoLastPoint,
                    onClear = viewModel::clearPoints,
                    onLocateDevice = { locateDeviceRequestId += 1 },
                    onRequestPermissions = onRequestPermissions,
                    onOpenLocationSettings = viewModel::openLocationSettings,
                    onOpenDeveloperOptions = viewModel::openDeveloperOptions,
                    onPlay = {
                        wasStopped = false
                        viewModel.play()
                    },
                    onPause = viewModel::pause,
                    onResume = {
                        wasStopped = false
                        viewModel.resume()
                    },
                    onStop = {
                        viewModel.stop()
                        wasStopped = true
                    },
                    onOpenSettings = { controlsExpanded = true },
                )

                AppDestination.Saved -> SavedScreen(
                    points = uiState.points,
                    favoriteTracks = favoriteTracks,
                    canOpenTrack = !active,
                    onOpenTrack = { track ->
                        viewModel.saveCustomTrack(track.center, track.settings)
                        focusTrack(track.center)
                        wasStopped = false
                        navigateTo(AppDestination.Map)
                    },
                    onOpenMap = { navigateTo(AppDestination.Map) },
                    onSelectCoordinate = ::selectCoordinate,
                    modifier = Modifier.fillMaxSize().padding(bottom = innerPadding.calculateBottomPadding()),
                )

                AppDestination.Settings -> SettingsScreen(
                    state = uiState,
                    onEditModeChanged = viewModel::setEditMode,
                    onSpeedChanged = viewModel::setSpeed,
                    onPlaybackModeChanged = viewModel::setPlaybackMode,
                    onTrackOrientationChanged = viewModel::setTrackOrientation,
                    onRequestPermissions = onRequestPermissions,
                    onOpenLocationSettings = viewModel::openLocationSettings,
                    onOpenDeveloperOptions = viewModel::openDeveloperOptions,
                    onRefreshReadiness = viewModel::refreshReadiness,
                    modifier = Modifier.fillMaxSize().padding(bottom = innerPadding.calculateBottomPadding()),
                )

                AppDestination.Search -> SearchScreen(
                    points = uiState.points,
                    onCoordinateSelected = ::selectCoordinate,
                    onBack = { navigateTo(AppDestination.Map) },
                    onOpenMap = { navigateTo(AppDestination.Map) },
                    modifier = Modifier.fillMaxSize(),
                )
            }
        }

        if (diagnosticsOpen) {
            val issues = uiState.readiness.missingItems()
            AlertDialog(
                onDismissRequest = { diagnosticsOpen = false },
                title = { Text("定位诊断") },
                text = {
                    LocationDiagnostics(
                        mapLoaded = mapLoaded,
                        missingPermissions = issues,
                    )
                },
                confirmButton = { TextButton(onClick = { diagnosticsOpen = false }) { Text("关闭") } },
            )
        }

        if (customTrackEditorOpen) {
            CustomTrackDialog(
                current = uiState.customTrack,
                center = uiState.trackDetectionTarget() ?: uiState.devicePoint,
                initialRotation = if (uiState.trackOrientation == TrackOrientation.Vertical) 90.0 else 0.0,
                onDismiss = { customTrackEditorOpen = false },
                onApply = { center, track ->
                    viewModel.saveCustomTrack(center, track)
                    wasStopped = false
                    customTrackEditorOpen = false
                },
            )
        }

        if (controlsExpanded) {
            SimulationSettingsSheet(
                state = uiState,
                onDismiss = { controlsExpanded = false },
                onEditModeChanged = viewModel::setEditMode,
                onSpeedChanged = viewModel::setSpeed,
                onPlaybackModeChanged = viewModel::setPlaybackMode,
                onTrackOrientationChanged = viewModel::setTrackOrientation,
                onDetectTrack = {
                    val target = uiState.trackDetectionTarget()
                    if (target == null) {
                        viewModel.detectTrackNearSelected()
                    } else {
                        trackDetectionTarget = target
                        trackDetectionRequestId += 1
                    }
                },
                onUndo = viewModel::undoLastPoint,
                onClear = viewModel::clearPoints,
            )
        }
    }
}
