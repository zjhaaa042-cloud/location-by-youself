package com.example.locationmocker.presentation.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.example.locationmocker.domain.model.RoutePoint
import com.example.locationmocker.domain.track.CustomTrack

@Composable
fun CustomTrackDialog(
    current: CustomTrack?,
    center: RoutePoint?,
    initialRotation: Double,
    onDismiss: () -> Unit,
    onApply: (RoutePoint, CustomTrack) -> Unit,
) {
    var latitude by rememberSaveable { mutableStateOf(center?.lat?.toString().orEmpty()) }
    var longitude by rememberSaveable { mutableStateOf(center?.lon?.toString().orEmpty()) }
    var perimeter by rememberSaveable { mutableStateOf((current?.perimeterMeters ?: 400.0).toString()) }
    var rotation by rememberSaveable { mutableStateOf((current?.rotationDegrees ?: initialRotation).toString()) }
    var clockwise by rememberSaveable { mutableStateOf(current?.clockwise ?: false) }

    val lat = latitude.trim().toDoubleOrNull()
    val lon = longitude.trim().toDoubleOrNull()
    val length = perimeter.trim().toDoubleOrNull()
    val angle = rotation.trim().toDoubleOrNull()
    val chosenCenter = if (lat != null && lon != null && lat in -89.0..89.0 && lon in -180.0..180.0) {
        RoutePoint(lat, lon)
    } else null
    val track = if (length != null && angle != null) CustomTrack(length, angle, clockwise).takeIf { it.valid } else null

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("自定义跑道") },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                TrackNumberField(latitude, { latitude = it }, "中心纬度", signed = true)
                TrackNumberField(longitude, { longitude = it }, "中心经度", signed = true)
                TrackNumberField(perimeter, { perimeter = it }, "每圈长度（100–2000 米）")
                TrackNumberField(rotation, { rotation = it }, "旋转角度（0–360°，0° 为横向）")
                FilterChip(
                    selected = clockwise,
                    onClick = { clockwise = !clockwise },
                    label = { Text(if (clockwise) "方向：顺时针" else "方向：逆时针") },
                )
            }
        },
        confirmButton = {
            TextButton(
                enabled = chosenCenter != null && track != null,
                onClick = { if (chosenCenter != null && track != null) onApply(chosenCenter, track) },
            ) { Text("生成跑道") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } },
    )
}

@Composable
private fun TrackNumberField(value: String, onChange: (String) -> Unit, label: String, signed: Boolean = false) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(label) },
        modifier = Modifier.fillMaxWidth(),
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = if (signed) KeyboardType.Text else KeyboardType.Decimal),
    )
}
