import XCTest
@testable import LocationMocker

final class CoordinateTransformTests: XCTestCase {

    func testWgs84ToGcj02_outsideChina_unchanged() {
        let point = RoutePoint(lat: 48.8566, lon: 2.3522) // Paris
        let result = CoordinateTransform.wgs84ToGcj02(point)
        XCTAssertEqual(result.lat, point.lat, accuracy: 0.0001)
        XCTAssertEqual(result.lon, point.lon, accuracy: 0.0001)
    }

    func testWgs84ToGcj02_insideChina_offset() {
        let point = RoutePoint(lat: 39.9042, lon: 116.4074) // Beijing
        let result = CoordinateTransform.wgs84ToGcj02(point)
        // GCJ-02 should be offset from WGS-84
        XCTAssertNotEqual(result.lat, point.lat, accuracy: 0.00001,
                          "Inside China, coordinates should be offset")
        XCTAssertNotEqual(result.lon, point.lon, accuracy: 0.00001,
                          "Inside China, coordinates should be offset")
    }

    func testRegionalBoundaryInBothDirections() {
        let unchanged = [
            RoutePoint(lat: 37.5665, lon: 126.9780), // Seoul
            RoutePoint(lat: 21.0285, lon: 105.8542), // Hanoi
            RoutePoint(lat: 22.3193, lon: 114.1694), // Hong Kong
            RoutePoint(lat: 22.1987, lon: 113.5439), // Macao
            RoutePoint(lat: 25.0330, lon: 121.5654)  // Taipei
        ]
        for point in unchanged {
            XCTAssertEqual(CoordinateTransform.wgs84ToGcj02(point), point)
            XCTAssertEqual(CoordinateTransform.gcj02ToWgs84(point), point)
        }
        for point in [RoutePoint(lat: 20.0440, lon: 110.1990), // Hainan
                      RoutePoint(lat: 22.5431, lon: 114.0579)] { // Shenzhen
            let converted = CoordinateTransform.wgs84ToGcj02(point)
            XCTAssertGreaterThan(RouteMath.distanceMeters(converted, point), 100)
            XCTAssertLessThan(RouteMath.distanceMeters(CoordinateTransform.gcj02ToWgs84(converted), point), 1)
        }
    }

    func testExportUsesSameSystemCoordinatesAsSimulation() {
        let mapPoint = RoutePoint(lat: 30.3222365, lon: 120.1578628, altitude: 30)
        let systemPoint = CoordinateTransform.gcj02ToWgs84(mapPoint)
        let attributes = "lat=\"\(systemPoint.lat)\" lon=\"\(systemPoint.lon)\""
        let track = GPXExporter.generateGPX(name: "测试", points: [mapPoint], includeTimestamps: false)
        let waypoint = GPXExporter.generateWaypointGPX(name: "测试", point: mapPoint)
        XCTAssertTrue(track.contains("<trkpt \(attributes)>"))
        XCTAssertTrue(waypoint.contains("<wpt \(attributes)>"))
        XCTAssertTrue(waypoint.contains("<ele>30.0</ele>"))
    }

    func testGcj02ToWgs84_roundtrip() {
        let original = RoutePoint(lat: 39.9042, lon: 116.4074)
        let gcj = CoordinateTransform.wgs84ToGcj02(original)
        let back = CoordinateTransform.gcj02ToWgs84(gcj)
        XCTAssertEqual(back.lat, original.lat, accuracy: 0.0001)
        XCTAssertEqual(back.lon, original.lon, accuracy: 0.0001)
    }

    /// 真机回归：MapKit 点选坐标不能原样送给 DTX，否则中国境内会偏移数百米。
    func testHangzhouMapKitPoint_convertsToWgs84ForInjection() {
        let mapPoint = RoutePoint(lat: 30.32223649950284, lon: 120.15786275757463)
        let systemPoint = CoordinateTransform.gcj02ToWgs84(mapPoint)
        let offset = RouteMath.distanceMeters(mapPoint, systemPoint)
        XCTAssertGreaterThan(offset, 100)
        XCTAssertLessThan(offset, 1_000)

        let displayedAgain = CoordinateTransform.wgs84ToGcj02(systemPoint)
        XCTAssertEqual(displayedAgain.lat, mapPoint.lat, accuracy: 0.000001)
        XCTAssertEqual(displayedAgain.lon, mapPoint.lon, accuracy: 0.000001)
    }
}
