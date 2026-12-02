package com.example.locationmocker.domain.route

import com.example.locationmocker.domain.geo.CoordinateTransform
import com.example.locationmocker.domain.model.RoutePoint

fun createRouteGpx(points: List<RoutePoint>): String = buildString {
    appendLine("""<?xml version="1.0" encoding="UTF-8"?>""")
    appendLine("""<gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1" creator="LocationMocker">""")
    if (points.size == 1) {
        val point = CoordinateTransform.gcj02ToWgs84(points.single())
        appendLine("""  <wpt lat="${point.lat}" lon="${point.lon}" />""")
    } else {
        appendLine("  <trk><name>LocationMocker</name><trkseg>")
        for (source in points) {
            val point = CoordinateTransform.gcj02ToWgs84(source)
            appendLine("""    <trkpt lat="${point.lat}" lon="${point.lon}" />""")
        }
        appendLine("  </trkseg></trk>")
    }
    appendLine("</gpx>")
}
