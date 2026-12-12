import UIKit
import Combine
import Darwin

/// LocalDevVPN 安装检测与跳转。
///
/// 免费 Personal Team 无法签名 Network Extension，系统注入依赖 LocalDevVPN
/// 提供回环隧道。LocalDevVPN 注册了 `localdevvpn://` URL Scheme，
/// 可用 `canOpenURL` 判断是否已安装（需在 Info.plist 声明
/// `LSApplicationQueriesSchemes`）。
@MainActor
enum LocalDevVPNGuide {
    private static let appScheme = URL(string: "localdevvpn://")!
    static let appStoreURL = URL(string: "https://apps.apple.com/us/app/localdevvpn/id6755608044")!

    static var isInstalled: Bool {
        UIApplication.shared.canOpenURL(appScheme)
    }

    /// 仅在用户发起的启动操作中调用。回跳只将 App 带回前台，播放仍要等设备确认起点。
    static func ensureConnected(to peer: String, isCurrent: () -> Bool,
                                onOpening: () -> Void) async throws {
        let source = tunnelSource(to: peer)
        // LocalDevVPN 和 StosVPN 使用过这两个默认本地地址。兼容用户已有的其他回环配置。
        if source == inet_addr("10.7.0.0") || source == inet_addr("10.7.1.1") { return }
        guard isInstalled else {
            if source != nil { return }
            throw ConnectionError.notInstalled
        }
        guard let scheme = Bundle.main.bundleIdentifier else { throw ConnectionError.cannotOpen }
        var link = URLComponents()
        link.scheme = "localdevvpn"
        link.host = "enable"
        link.queryItems = [URLQueryItem(name: "scheme", value: scheme)]
        guard let url = link.url else { throw ConnectionError.cannotOpen }
        guard isCurrent() else { throw CancellationError() }

        var returnedToForeground = false
        let subscription = NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)
            .sink { _ in returnedToForeground = true }
        defer { subscription.cancel() }
        onOpening()
        guard await UIApplication.shared.open(url) else { throw ConnectionError.cannotOpen }

        let deadline = ContinuousClock.now + .seconds(60)
        while ContinuousClock.now < deadline {
            guard isCurrent() else { throw CancellationError() }
            if returnedToForeground, UIApplication.shared.applicationState == .active,
               tunnelSource(to: peer) != nil { return }
            try await Task.sleep(for: .milliseconds(250))
        }
        throw ConnectionError.timedOut
    }

    enum ConnectionError: LocalizedError, CustomStringConvertible {
        case notInstalled, cannotOpen, timedOut

        var errorDescription: String? { description }

        var description: String {
            switch self {
            case .notInstalled: return "这台设备需要先安装 LocalDevVPN，才能自动连接回环。"
            case .cannotOpen: return "无法打开 LocalDevVPN，请确认它能正常启动后重试。"
            case .timedOut: return "等待 LocalDevVPN 回环连接超时。请确认已允许 VPN 配置，再点一次开始。"
            }
        }
    }

    /// 查询发往本机开发服务的路由。UDP connect 只选择本地地址，不发送数据包。
    private static func tunnelSource(to peer: String) -> in_addr_t? {
        let fd = socket(AF_INET, SOCK_DGRAM, 0)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        var remote = sockaddr_in()
        remote.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        remote.sin_family = sa_family_t(AF_INET)
        remote.sin_port = UInt16(49152).bigEndian
        guard inet_pton(AF_INET, peer, &remote.sin_addr) == 1 else { return nil }
        let connected = withUnsafePointer(to: &remote) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard connected == 0 else { return nil }
        var local = sockaddr_in()
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let result = withUnsafeMutablePointer(to: &local) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &size) }
        }
        guard result == 0 else { return nil }
        var interfaces: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&interfaces) == 0, let first = interfaces else { return nil }
        defer { freeifaddrs(first) }
        for entry in sequence(first: first, next: { $0.pointee.ifa_next }) {
            let item = entry.pointee
            guard item.ifa_flags & UInt32(IFF_POINTOPOINT) != 0,
                  item.ifa_flags & UInt32(IFF_UP) != 0,
                  let address = item.ifa_addr, address.pointee.sa_family == AF_INET else { continue }
            let ip = UnsafeRawPointer(address).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            if ip == local.sin_addr.s_addr { return ip }
        }
        return nil
    }

    static func openAppStore() {
        UIApplication.shared.open(appStoreURL)
    }
}
