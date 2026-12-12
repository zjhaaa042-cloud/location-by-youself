import Foundation
import Network
import NetworkExtension
import CoreLocation

/// Milestone 1「纯手机端独立注入」编排器：
/// 安装/启动 NE 回环隧道 → 经隧道连接本机 remotepairingd（10.7.0.1:49152）→
/// 完成 RPPairing 握手与 pair-verify / SRP 配对。
@MainActor
final class RemoteInjectionManager: ObservableObject {

    enum Phase: Equatable {
        case idle
        case installingTunnel
        case startingTunnel
        case handshaking
        case clearing
        case accepted(String)
        case succeeded(String)
        case failed(String)

        var isRunning: Bool {
            switch self {
            case .installingTunnel, .startingTunnel, .handshaking, .clearing: return true
            default: return false
            }
        }
    }

    enum RestoreError: LocalizedError {
        case stopFailed(String)
        case unconfirmed(String)

        var errorDescription: String? {
            switch self {
            case .stopFailed(let reason): return "停止命令发送失败，系统可能仍在使用模拟位置：\(reason)"
            case .unconfirmed(let reason): return "停止命令已发送，尚未确认恢复实际位置：\(reason)"
            }
        }
    }

    struct Clearance {
        let sendError: String?
        let location: Result<CLLocationCoordinate2D, RestoreError>

        init(sendError: String?, coordinate: CLLocationCoordinate2D?, reason: String) {
            self.sendError = sendError
            if let coordinate {
                location = .success(coordinate)
            } else if let sendError {
                location = .failure(.stopFailed("\(sendError)。恢复验证：\(reason)"))
            } else {
                location = .failure(.unconfirmed(reason))
            }
        }

        func finalPhase(interruption: String?) -> Phase {
            var messages = [interruption].compactMap { $0 }
            switch location {
            case .success:
                if let sendError { messages.append("停止命令未确认送达：\(sendError)") }
                if messages.isEmpty { return .idle }
                messages.append("已确认系统恢复实际位置")
            case .failure(let error):
                messages.append(error.localizedDescription)
            }
            return .failed(messages.joined(separator: "。"))
        }
    }

    var onInjectionInterrupted: (@MainActor () -> Void)?
    var onLocationRestored: (@MainActor (Result<CLLocationCoordinate2D, RestoreError>) -> Void)?

    struct LogLine: Identifiable {
        let id = UUID()
        let time: String
        let text: String
    }

    /// 回环来源模式。
    enum LoopbackMode: String, CaseIterable {
        /// 经第三方回环 VPN（LocalDevVPN/StosVPN）直连 10.7.0.1，免费签名可用。
        case directLoopback = "直连回环（LocalDevVPN）"
        /// 自建 NE 隧道扩展（需付费开发者账号的 Network Extensions 签名）。
        case selfTunnel = "自建隧道（需付费账号）"
    }

    @Published var loopbackMode: LoopbackMode = .directLoopback
    @Published private(set) var phase: Phase = .idle
    @Published private(set) var logs: [LogLine] = []

    /// 持有中的握手客户端（保持 RPPairing 控制连接，防止设备销毁 listener）。
    private var activeClient: RPPairingClient?
    /// M2：持有隧道与 DTX 连接（定位注入期间保持存活）。
    private var activeTunnel: PSKTunnelClient?
    /// 连续坐标写入泵：串行发送、只保留最新坐标，避免 250ms 跑道 tick 堵塞 UI
    /// 或在链路抖动时堆积过期坐标。
    private var locationUpdatePump: DTXLocationUpdatePump?
    /// M2：定位注入是否成功（驱动"清除模拟定位"按钮）。
    @Published private(set) var m2LocationInjected = false
    /// 诊断成功后保留测试点，直到用户启动模拟或清除定位。
    @Published private(set) var diagnosticLocation: CLLocationCoordinate2D?
    /// M2 终验：经 CoreLocation 读回系统级坐标的一次性验证器。
    private let locationVerifier = LocationVerifier()
    private var clearingTask: Task<Clearance, Never>?
    private var unconfirmedStopTime: Date?
    private var isStartingInjection = false
    private var sessionID: UUID?
    private var injectionIssuedAt: Date?

    private let tunnelBundleID = "com.zhangjiahui.locationmocker.tunnel"
    private let rppHost = "10.7.0.1"
    private let rppPort: UInt16 = 49152
    private let rsdProbePort: UInt16 = 58783

    // MARK: - 入口

    func startDiagnostic() {
        guard !phase.isRunning, !m2LocationInjected else { return }
        Task {
            do {
                try await startInjection(latitude: 39.9042, longitude: 116.4074,
                                         isDiagnostic: true)
            } catch {
                // startInjection 已记录并发布失败状态。
            }
        }
    }

    /// 首次建立通道，之后可在同一通道切换模拟。等设备确认新起点后再发送路线坐标。
    @discardableResult
    func startInjection(latitude: Double, longitude: Double,
                        isDiagnostic: Bool = false,
                        shouldApplyLocation: @escaping @MainActor () -> Bool = { true }) async throws -> Task<Bool, Never> {
        guard shouldApplyLocation() else { throw CancellationError() }
        guard !isStartingInjection, clearingTask == nil, !phase.isRunning,
              !(isDiagnostic && m2LocationInjected) else {
            throw NSError(domain: "RemoteInjection", code: 20,
                          userInfo: [NSLocalizedDescriptionKey: "注入链路正在使用中"])
        }

        isStartingInjection = true
        defer { isStartingInjection = false }
        // 同一通道切换起点也需要新的验证标识。
        let newSession = UUID()
        sessionID = newSession
        injectionIssuedAt = nil
        do {
            if let pump = locationUpdatePump {
                diagnosticLocation = nil
                log("复用现有注入连接，切换到模拟起点")
                injectionIssuedAt = try await pump.setStartLocation(latitude: latitude, longitude: longitude)
            } else {
                try await connectAndInject(latitude: latitude, longitude: longitude,
                                           verboseProtocol: isDiagnostic, shouldApplyLocation: shouldApplyLocation)
            }
            guard sessionID == newSession, let issuedAt = injectionIssuedAt else { throw CancellationError() }
            unconfirmedStopTime = nil
            if isDiagnostic {
                diagnosticLocation = CLLocationCoordinate2D(latitude: latitude, longitude: longitude)
            }
            phase = .accepted("设备已接受注入命令，等待系统定位回读")
            return Task { @MainActor in
                guard self.sessionID == newSession else { return false }
                let (matched, detail) = await withCheckedContinuation { continuation in
                    self.locationVerifier.verify(expectedLatitude: latitude, expectedLongitude: longitude,
                                                 minimumTimestamp: issuedAt) { coordinate, detail in
                        continuation.resume(returning: (coordinate != nil, detail))
                    }
                }
                guard self.sessionID == newSession else { return false }
                if matched {
                    self.log("系统读回了本轮模拟定位")
                    self.phase = .succeeded("系统已读回本轮目标位置")
                } else {
                    let status = "设备已接受注入命令，系统回读未确认。\(detail)"
                    self.log(status)
                    self.phase = .accepted(status)
                }
                return matched
            }
        } catch {
            guard sessionID == newSession else { throw error }
            if m2LocationInjected {
                _ = await clearSession(interruptedBy: "启动模拟定位失败：\(error.localizedDescription)")
                throw error
            }
            sessionID = nil
            locationUpdatePump = nil
            m2LocationInjected = false
            activeTunnel?.close()
            activeTunnel = nil
            activeClient = nil
            if error is CancellationError || !shouldApplyLocation() {
                log("注入启动已取消")
                phase = .idle
                throw CancellationError()
            }
            log("失败：\(String(describing: error))")
            phase = .failed(String(describing: error))
            throw error
        }
    }

    #if DEBUG
    /// 独立签名版的真机冒烟测试。定位坐标只在本机比较，始终尝试发送停止命令。
    func verifyIndependentInjection() async {
        guard !phase.isRunning, !m2LocationInjected else { return }
        let latitude = 39.9042, longitude = 116.4074
        do {
            let verification = try await startInjection(latitude: latitude, longitude: longitude)
            let matched = await verification.value
            log(matched ? "验收：系统读回匹配" : "验收：系统读回失败")
        } catch {
            log("验收：注入启动失败")
            return
        }
        guard let clearance = await clearInjectedLocationAndWait() else {
            log("验收：停止命令失败")
            return
        }
        log(clearance.sendError == nil ? "验收：停止命令已发送" : "验收：停止命令失败")
        switch clearance.location {
        case .success: log("验收：已读回非模拟定位")
        case .failure: log("验收：停止后未能确认非模拟定位")
        }
    }
    #endif

    /// 路线/跑道游标推送。写入在专用串行队列执行，调用方不会被 DTX 回复等待阻塞。
    func updateLocation(latitude: Double, longitude: Double) {
        guard !isStartingInjection else { return }
        locationUpdatePump?.submit(latitude: latitude, longitude: longitude)
    }

    func stop() {
        Task {
            let managers = try? await NETunnelProviderManager.loadAllFromPreferences()
            managers?.first {
                ($0.protocolConfiguration as? NETunnelProviderProtocol)?.providerBundleIdentifier == tunnelBundleID
            }?.connection.stopVPNTunnel()
            log("已请求停止隧道")
        }
    }

    // MARK: - 隧道

    private func connectAndInject(latitude: Double, longitude: Double, verboseProtocol: Bool,
                                  shouldApplyLocation: @escaping @MainActor () -> Bool) async throws {
        signal(SIGPIPE, SIG_IGN)
        logs = []
        resetLogFile()
        log("开始 M2 独立注入（模式：\(loopbackMode.rawValue)）")
        log(PairingIdentity.inspectBundledLockdownRecord())

        if loopbackMode == .selfTunnel {
            #if targetEnvironment(simulator)
            log("模拟器不支持 NetworkExtension 回环隧道")
            throw NSError(domain: "RemoteInjection", code: 21,
                          userInfo: [NSLocalizedDescriptionKey: "模拟器环境不支持"])
            #else
            phase = .installingTunnel
            log("提示：自建隧道需要 Network Extensions 签名（付费开发者账号）")
            try await ensureTunnelRunning()
            #endif
        } else {
            phase = .startingTunnel
            try await LocalDevVPNGuide.ensureConnected(to: rppHost, isCurrent: shouldApplyLocation) {
                log("请求 LocalDevVPN 连接并返回本 App")
            }
            log("本机开发服务的回环路由已就绪")
        }
        guard shouldApplyLocation() else { throw CancellationError() }
        try await runHandshake(targetLat: latitude, targetLon: longitude,
                               verboseProtocol: verboseProtocol, shouldApplyLocation: shouldApplyLocation)
    }

    private func ensureTunnelRunning() async throws {
        log("查找/创建隧道配置（\(tunnelBundleID)）")
        let managers = try await NETunnelProviderManager.loadAllFromPreferences()
        let manager = managers.first {
            ($0.protocolConfiguration as? NETunnelProviderProtocol)?.providerBundleIdentifier == tunnelBundleID
        } ?? NETunnelProviderManager()

        let proto = NETunnelProviderProtocol()
        proto.providerBundleIdentifier = tunnelBundleID
        proto.serverAddress = "127.0.0.1"  // 占位，回环隧道不连外网
        manager.protocolConfiguration = proto
        manager.localizedDescription = "LocationMocker 回环隧道"
        manager.isEnabled = true
        try await manager.saveToPreferences()
        // 保存后重新加载，避免使用过期对象
        try await manager.loadFromPreferences()
        log("隧道配置已保存并启用")

        if manager.connection.status == .connected {
            log("隧道已在运行")
        } else {
            phase = .startingTunnel
            log("启动隧道扩展…")
            do {
                try manager.connection.startVPNTunnel()
            } catch {
                throw NSError(domain: "RemoteInjection", code: 1,
                              userInfo: [NSLocalizedDescriptionKey: "启动隧道失败：\(error.localizedDescription)"])
            }
            // 等待 connected（最长 10 秒）
            let deadline = Date().addingTimeInterval(10)
            while manager.connection.status != .connected {
                if Date() > deadline {
                    throw NSError(domain: "RemoteInjection", code: 2,
                                  userInfo: [NSLocalizedDescriptionKey: "等待隧道连接超时（状态 \(manager.connection.status.rawValue)）"])
                }
                try await Task.sleep(nanoseconds: 200_000_000)
            }
            log("隧道已连接")
        }
    }

    // MARK: - 握手

    private func runHandshake(targetLat: Double, targetLon: Double, verboseProtocol: Bool,
                              shouldApplyLocation: @escaping @MainActor () -> Bool) async throws {
        phase = .handshaking
        let client = RPPairingClient()
        activeClient = client  // 保持控制连接，listener 才不会被设备销毁
        client.onProgress = { [weak self] step, message in
            Task { @MainActor in
                self?.log("[\(step.rawValue)] \(message)")
            }
        }

        // 后台线程跑客户端，避免阻塞 MainActor
        let (host, port) = (rppHost, rppPort)
        let summary = try await Task.detached {
            try await client.run(host: host, port: port)
        }.value
        log(summary)

        // M2 第一步：createTcpListener（设备开 TLS-PSK 端口）
        let listenerPort = try await Task.detached {
            try await client.createTcpListener()
        }.value

        // M2 第二步：TLS1.2-PSK 连接 + CDTunnel 握手
        guard let psk = await client.encryptionKey else {
            throw NSError(domain: "M2", code: 9,
                          userInfo: [NSLocalizedDescriptionKey: "配对成功但未生成 TLS-PSK 密钥"])
        }
        let tunnel = PSKTunnelClient()
        do {
            let params = try await Task.detached {
                try tunnel.connect(host: "10.7.0.1", port: listenerPort, psk: psk)
            }.value
            log("M2 隧道握手成功：server=\(params.serverAddress):\(params.serverRSDPort)，client=\(params.clientAddress)，mtu=\(params.mtu)")

            // M2 第三~五步：userspace TCP → RSD/RemoteXPC → DTX LocationSimulation
            try await runM2Injection(tunnel: tunnel, params: params,
                                     targetLat: targetLat, targetLon: targetLon,
                                     verboseProtocol: verboseProtocol, shouldApplyLocation: shouldApplyLocation)
        } catch {
            log("M2 失败：\(String(describing: error))")
            tunnel.close()
            throw error
        }

        // 附带实验：探测 RSD 直连端口（M2 线索，纯信息记录）
        if verboseProtocol { await probeRSDPort() }


    }

    // MARK: - M2 注入链（userspace TCP → RSD/RemoteXPC → DTX LocationSimulation）

    /// 防猝死的直写日志（不经过 MainActor 跳转，进程被杀也能落盘到最后位置）。
    private static let rawLogLock = NSLock()
    nonisolated private func rawLog(_ text: String) {
        Self.rawLogLock.lock()
        defer { Self.rawLogLock.unlock() }
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss.SSS"
        let stamped = "\(formatter.string(from: Date()))  [raw] \(text)\n"
        guard let data = stamped.data(using: .utf8) else { return }
        if let handle = try? FileHandle(forWritingTo: Self.logFileURL) {
            handle.seekToEndOfFile()
            try? handle.write(contentsOf: data)
            try? handle.close()
        } else {
            try? stamped.write(to: Self.logFileURL, atomically: false, encoding: .utf8)
        }
    }

    /// 在 CDTunnel 之上完成：TCP#1 → RSD 取 peer_info → TCP#2 → dtservicehub →
    /// DTX 握手 → 开 LocationSimulation 通道 → 注入目标坐标。
    /// 注意：RSD 与 DTX 两条 TCP 分时复用同一隧道（取完 peer_info 即关 RSD 连接）。
    private func runM2Injection(tunnel: PSKTunnelClient,
                                params: PSKTunnelClient.TunnelParameters,
                                targetLat: Double,
                                targetLon: Double,
                                verboseProtocol: Bool,
                                shouldApplyLocation: @escaping @MainActor () -> Bool) async throws {
        // 心跳：证明进程/任务存活，猝死后能看到最后心跳时间
        let heartbeat = Heartbeat { [weak self] in self?.rawLog("…M2 心跳") }
        heartbeat.start()
        do {
            try await Task.detached { [weak self] in
                let raw: (String) -> Void = { msg in self?.rawLog(msg) }
                let log: (String) -> Void = { msg in
                    self?.rawLog(msg)
                    Task { @MainActor in self?.log(msg) }
                }
                raw("detached 任务已进入")
                tunnel.enterTunnelMode()
                raw("enterTunnelMode 完成")
                let pipeRead: (Date) throws -> Data? = { deadline in
                    try tunnel.readTunnelPacket(until: deadline)
                }
                let pipeWrite: (Data) throws -> Void = { pkt in
                    try tunnel.writeTunnelPacket(pkt)
                }

                // --- TCP#1：RSD（RemoteXPC） ---
                log("M2-3 userspace TCP → RSD :\(params.serverRSDPort)…")
                let tcpRSD = UserspaceTCP(readPacket: pipeRead, writePacket: pipeWrite,
                                          clientIPv6: params.clientAddress,
                                          serverIPv6: params.serverAddress, log: log)
                raw("UserspaceTCP 实例已建，开始 connect")
                try tcpRSD.connect(port: params.serverRSDPort)
                log("M2-3 TCP#1 已建立，开始 RemoteXPC 握手…")
                let xpc = RemoteXPCClient(tcp: tcpRSD, log: log)
                try xpc.performHandshake()
                raw("HTTP/2 握手完成")
                let peerInfo = try xpc.exchangeDeviceHandshake()
                raw("peer_info 收到，顶层键：\(peerInfo.keys.sorted())")
                if let json = try? JSONSerialization.data(withJSONObject: peerInfo),
                   let text = String(data: json, encoding: .utf8) {
                    raw("peer_info 内容（截断 800）：\(String(text.prefix(800)))")
                }
                guard let services = peerInfo["Services"] as? [String: Any] else {
                    throw NSError(domain: "M2", code: 10,
                                  userInfo: [NSLocalizedDescriptionKey: "peer_info 无 Services 字段"])
                }
                log("M2-3 peer_info 到手：\(services.count) 个服务")
                for name in services.keys.sorted() where name.contains("instruments") {
                    log("  instruments 服务: \(name)")
                }
                tcpRSD.close()

                guard let dt = services["com.apple.instruments.dtservicehub"] as? [String: Any],
                      let portAny = dt["Port"] else {
                    throw NSError(domain: "M2", code: 11,
                                  userInfo: [NSLocalizedDescriptionKey: "peer_info 无 dtservicehub 端口"])
                }
                let dtxPort: UInt16
                switch portAny {
                case let s as String: dtxPort = UInt16(s) ?? 0
                case let n as UInt64: dtxPort = UInt16(n)
                case let n as Int64: dtxPort = UInt16(n)
                case let n as Int: dtxPort = UInt16(n)
                default: dtxPort = 0
                }
                guard dtxPort != 0 else {
                    throw NSError(domain: "M2", code: 12,
                                  userInfo: [NSLocalizedDescriptionKey: "dtservicehub 端口解析失败：\(portAny)"])
                }
                log("M2-4 dtservicehub 端口=\(dtxPort)，建 TCP#2…")

                // --- TCP#2：DTX（LocationSimulation） ---
                let tcpDTX = UserspaceTCP(readPacket: pipeRead, writePacket: pipeWrite,
                                          clientIPv6: params.clientAddress,
                                          serverIPv6: params.serverAddress, log: log)
                try tcpDTX.connect(port: dtxPort)
                log("M2-4 TCP#2 已建立，开始 DTX 握手…")
                // 诊断时完整展示线协议；产品路线运行时关闭逐包日志，避免 4Hz
                // 注入让 UI 日志和磁盘文件无限增长。
                let dtx = DTXClient(tcp: tcpDTX, log: verboseProtocol ? log : { _ in })
                try dtx.handshake()
                raw("DTX 能力握手完成")
                try dtx.openLocationChannel()
                raw("LocationSimulation 通道已开")

                // --- 注入坐标 ---
                guard await shouldApplyLocation() else { throw CancellationError() }
                log("M2-5 注入坐标 \(targetLat), \(targetLon)…")
                let issuedAt = Date()
                try dtx.setLocation(latitude: targetLat, longitude: targetLon)
                dtx.disableLogging()
                log("🎉 M2 定位注入成功：\(targetLat), \(targetLon)")
                await MainActor.run {
                    self?.injectionIssuedAt = issuedAt
                    self?.activeTunnel = tunnel
                    self?.locationUpdatePump = DTXLocationUpdatePump(
                        dtx: dtx,
                        onError: { [weak self] error in
                            Task { @MainActor in
                                guard let self, self.activeTunnel === tunnel, self.m2LocationInjected else { return }
                                _ = await self.clearSession(interruptedBy: "连续定位注入已中断：\(error)")
                            }
                        }
                    )
                    self?.m2LocationInjected = true
                }
            }.value
        } catch {
            rawLog("detached 任务抛错：\(String(describing: error))")
            heartbeat.stop()
            throw error
        }
        heartbeat.stop()
        rawLog("detached 任务正常结束")
    }

    /// 简单心跳器（防猝死取证）。
    private final class Heartbeat: @unchecked Sendable {
        private let tick: () -> Void
        private var stopped = false
        private let lock = NSLock()
        init(tick: @escaping () -> Void) { self.tick = tick }
        func start() {
            Thread.detachNewThread { [weak self] in
                while true {
                    Thread.sleep(forTimeInterval: 2)
                    guard let self = self else { return }
                    self.lock.lock()
                    let s = self.stopped
                    self.lock.unlock()
                    if s { return }
                    self.tick()
                }
            }
        }
        func stop() {
            lock.lock()
            stopped = true
            lock.unlock()
        }
    }

    /// 只读验证模式：不做任何注入，仅经 CoreLocation 读回当前系统坐标。
    func runLocationVerificationOnly() {
        signal(SIGPIPE, SIG_IGN)
        logs = []
        resetLogFile()
        log("只读验证：经 CoreLocation 读取当前系统坐标…")
        locationVerifier.verify { [weak self] _, result in
            Task { @MainActor in self?.log("只读验证结果：\(result)") }
        }
    }

    /// 清除期间复用同一个任务，关闭隧道后等候一条新的非模拟位置。
    @discardableResult
    func clearInjectedLocationAndWait() async -> Clearance? {
        await clearSession(interruptedBy: nil)
    }

    /// 上次清除尚未确认时，「定位」继续核对来源和时间，避免显示缓存的模拟位置。
    func retryUnconfirmedRestoration() -> Bool {
        guard let timestamp = unconfirmedStopTime, !phase.isRunning, !m2LocationInjected else { return false }
        phase = .clearing
        locationVerifier.verify(stopTime: { timestamp }) { [weak self] coordinate, reason in
            guard let self else { return }
            let outcome = Clearance(sendError: nil, coordinate: coordinate, reason: reason)
            if coordinate != nil { self.unconfirmedStopTime = nil }
            self.phase = outcome.finalPhase(interruption: nil)
            self.onLocationRestored?(outcome.location)
        }
        return true
    }

    private func clearSession(interruptedBy interruption: String?) async -> Clearance? {
        if let clearingTask { return await clearingTask.value }
        guard let pump = locationUpdatePump else { return nil }
        sessionID = nil
        phase = .clearing
        diagnosticLocation = nil
        locationUpdatePump = nil
        m2LocationInjected = false
        if let interruption { log(interruption) }
        let task = Task { @MainActor in
            let outcome = await self.stopAndVerifyRestoration(pump: pump)
            self.clearingTask = nil
            let phase = outcome.finalPhase(interruption: interruption)
            if case .failed(let detail) = phase { self.log(detail) }
            switch outcome.location {
            case .success:
                self.unconfirmedStopTime = nil
                self.log("已读回新的非模拟定位")
            case .failure:
                self.unconfirmedStopTime = pump.stopTime
            }
            self.phase = phase
            self.onLocationRestored?(outcome.location)
            return outcome
        }
        clearingTask = task
        if interruption != nil { onInjectionInterrupted?() }
        return await task.value
    }

    private func stopAndVerifyRestoration(pump: DTXLocationUpdatePump) async -> Clearance {
        // 在发出停止请求时就监听，避免错过保留隧道的三秒内送达的第一条真实定位。
        async let sendError = stopAndClose(pump: pump)
        let (coordinate, reason) = await withCheckedContinuation { continuation in
            locationVerifier.verify(stopTime: { pump.stopTime }) { coordinate, reason in
                continuation.resume(returning: (coordinate, reason))
            }
        }
        return await Clearance(sendError: sendError, coordinate: coordinate, reason: reason)
    }

    private func stopAndClose(pump: DTXLocationUpdatePump) async -> String? {
        let sendError: String?
        do {
            try await pump.stop()
            sendError = nil
        } catch {
            sendError = String(describing: error)
        }
        if sendError == nil {
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            log("停止命令已发送")
        }
        closeInjectionSession()
        log("M2 隧道已关闭")
        return sendError
    }

    private func closeInjectionSession() {
        activeTunnel?.close()
        activeTunnel = nil
        activeClient = nil
    }

    /// 探测 10.7.0.1:58783（remotepairingd 的 RSD 直连端口，M2 候选路径）。
    private func probeRSDPort() async {
        log("探测 RSD 直连端口 \(rppHost):\(rsdProbePort)…")
        let host = rppHost
        let port = rsdProbePort
        let reachable = await Task.detached { () -> Bool in
            let conn = NWConnection(host: NWEndpoint.Host(host),
                                    port: NWEndpoint.Port(rawValue: port)!,
                                    using: .tcp)
            defer { conn.cancel() }
            return await withCheckedContinuation { cont in
                final class Box { var resumed = false; let lock = NSLock() }
                let box = Box()
                conn.stateUpdateHandler = { state in
                    let hit: Bool?
                    switch state {
                    case .ready: hit = true
                    case .failed, .waiting, .cancelled: hit = false
                    default: hit = nil
                    }
                    if let hit = hit {
                        box.lock.lock()
                        if !box.resumed {
                            box.resumed = true
                            box.lock.unlock()
                            cont.resume(returning: hit)
                        } else {
                            box.lock.unlock()
                        }
                    }
                }
                conn.start(queue: .global())
            }
        }.value
        log(reachable ? "RSD 端口可达（M2 或可无 TLS-PSK）" : "RSD 端口不可达，M2 需走 pair-verify 后的 TCP 隧道")
    }

    // MARK: - 日志

    /// 沙盒日志文件（供 devicectl copy 拉回做无接触验证）。
    nonisolated private static var logFileURL: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first!
            .appendingPathComponent("diag-m1.log")
    }

    private func resetLogFile() {
        try? "".write(to: Self.logFileURL, atomically: true, encoding: .utf8)
    }

    private func log(_ text: String) {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss.SSS"
        let stamped = "\(formatter.string(from: Date()))  \(text)"
        logs.append(LogLine(time: formatter.string(from: Date()), text: text))
        if logs.count > 500 { logs.removeFirst(logs.count - 500) }
        NSLog("[LocationMocker][M1] %@", text)  // 供统一日志抓取
        if let handle = try? FileHandle(forWritingTo: Self.logFileURL) {
            handle.seekToEndOfFile()
            try? handle.write(contentsOf: Data((stamped + "\n").utf8))
            try? handle.close()
        } else {
            try? (stamped + "\n").write(to: Self.logFileURL, atomically: false, encoding: .utf8)
        }
    }
}

/// DTX 连续坐标发送器。
///
/// DTXClient/UserspaceTCP 都是有状态协议对象，不能从多个 Timer tick 并发访问。
/// 此发送器把所有写入放到一条串行队列；链路短暂变慢时覆盖 pending 坐标，
/// 让恢复后发送“当前位置”而不是追赶已经过时的整段轨迹。
private final class DTXLocationUpdatePump: @unchecked Sendable {
    private let dtx: DTXClient
    private let onError: (Error) -> Void
    private let queue = DispatchQueue(label: "com.zhangjiahui.locationmocker.dtx-location")
    private let lock = NSLock()
    private var pending: (latitude: Double, longitude: Double)?
    private var drainScheduled = false
    private var stopping = false
    private var stopIssuedAt: Date?

    var stopTime: Date { lock.withLock { stopIssuedAt ?? .distantFuture } }

    init(dtx: DTXClient, onError: @escaping (Error) -> Void) {
        self.dtx = dtx
        self.onError = onError
    }

    /// 丢弃前一段模拟未发送的坐标，等在途写入结束后再发送新起点。
    func setStartLocation(latitude: Double, longitude: Double) async throws -> Date {
        try await withCheckedThrowingContinuation { continuation in
            lock.withLock { pending = nil }
            queue.async {
                guard self.lock.withLock({ !self.stopping }) else {
                    continuation.resume(throwing: CancellationError())
                    return
                }
                continuation.resume(with: Result {
                    let issuedAt = Date()
                    try self.dtx.setLocation(latitude: latitude, longitude: longitude, timeout: 3)
                    return issuedAt
                })
            }
        }
    }

    func submit(latitude: Double, longitude: Double) {
        lock.lock()
        guard !stopping else {
            lock.unlock()
            return
        }
        pending = (latitude, longitude)
        if drainScheduled {
            lock.unlock()
            return
        }
        drainScheduled = true
        lock.unlock()

        queue.async { [weak self] in self?.drain() }
    }

    private func drain() {
        while true {
            lock.lock()
            guard !stopping, let coordinate = pending else {
                pending = nil
                drainScheduled = false
                lock.unlock()
                return
            }
            pending = nil
            lock.unlock()

            do {
                try dtx.setLocation(latitude: coordinate.latitude,
                                    longitude: coordinate.longitude,
                                    timeout: 3)
            } catch {
                lock.lock()
                stopping = true
                pending = nil
                drainScheduled = false
                lock.unlock()
                onError(error)
                return
            }
        }
    }

    func stop() async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            lock.lock()
            stopping = true
            pending = nil
            lock.unlock()
            queue.async {
                self.lock.withLock { self.stopIssuedAt = Date() }
                continuation.resume(with: Result { try self.dtx.stopLocation() })
            }
        }
    }
}

/// M2 终验：注入完成后经 CLLocationManager 读回系统级坐标。
/// 读回的若是注入坐标，证明 LocationSimulation 对全系统 CoreLocation 生效。
final class LocationVerifier: NSObject, CLLocationManagerDelegate {
    private var manager = CLLocationManager()
    private var completion: ((CLLocationCoordinate2D?, String) -> Void)?
    private var requestID = UUID()
    private var done = true
    private var expectedCoordinate: CLLocationCoordinate2D?
    private var lastObservedLocation: CLLocation?
    private var minimumTimestamp: Date?
    private var stopTime: (() -> Date)?
    private var requireDeviceLocation: Bool { stopTime != nil }
    private var rejected = RejectedLocations()

    /// 只记录数量和时间，不保留被拒绝的位置。
    private struct RejectedLocations {
        var samples = 0
        var invalid = 0
        var simulated = 0
        var unknown = 0
        var stale = 0
        var latestDeviceTimestamp: Date?
        var sawFreshSimulated = false

        mutating func record(_ locations: [CLLocation], cutoff: Date) {
            samples += locations.count
            for sample in locations {
                guard CLLocationCoordinate2DIsValid(sample.coordinate), sample.horizontalAccuracy >= 0 else {
                    invalid += 1
                    continue
                }
                switch sample.sourceInformation?.isSimulatedBySoftware {
                case true:
                    simulated += 1
                    if sample.timestamp >= cutoff { sawFreshSimulated = true }
                case false:
                    stale += 1
                    latestDeviceTimestamp = max(latestDeviceTimestamp ?? sample.timestamp, sample.timestamp)
                case nil: unknown += 1
                }
            }
        }

        var summary: String {
            guard samples > 0 else { return "未收到位置样本回调" }
            var detail = "过期非模拟样本 \(stale) 条，模拟 \(simulated) 条，来源未知 \(unknown) 条，精度或坐标无效 \(invalid) 条"
            if let latestDeviceTimestamp {
                detail += String(format: "，最新过期非模拟样本距今 %.1f 秒", -latestDeviceTimestamp.timeIntervalSinceNow)
            }
            return detail
        }
    }

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyBest
    }

    func verify(expectedLatitude: Double? = nil,
                expectedLongitude: Double? = nil, minimumTimestamp: Date? = nil,
                stopTime: (() -> Date)? = nil,
                completion: @escaping (CLLocationCoordinate2D?, String) -> Void) {
        if !done { finish(nil, "本次回读已被新的定位请求取代") }
        let currentRequest = UUID()
        requestID = currentRequest
        self.minimumTimestamp = minimumTimestamp
        self.stopTime = stopTime
        rejected = RejectedLocations()
        self.completion = completion
        done = false
        lastObservedLocation = nil
        if let expectedLatitude, let expectedLongitude {
            expectedCoordinate = CLLocationCoordinate2D(latitude: expectedLatitude,
                                                        longitude: expectedLongitude)
        } else {
            expectedCoordinate = nil
        }
        let status = manager.authorizationStatus
        switch status {
        case .notDetermined:
            manager.requestWhenInUseAuthorization()
        case .authorizedWhenInUse, .authorizedAlways:
            requestVerificationLocation()
        default:
            finish(nil, "定位验证失败：无定位权限（\(status.rawValue)）")
        }
        // 停止长时间模拟后，设备有时需要重新取得真实位置。
        if requireDeviceLocation {
            DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
                guard let self, !self.done, self.requestID == currentRequest,
                      !self.rejected.sawFreshSimulated else { return }
                self.manager.delegate = nil
                self.manager.stopUpdatingLocation()
                self.manager = CLLocationManager()
                self.manager.desiredAccuracy = kCLLocationAccuracyBest
                self.manager.delegate = self
                self.requestVerificationLocation()
            }
        }
        let timeout = requireDeviceLocation ? 30 : 8
        DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(timeout)) { [weak self] in
            guard let self = self, self.requestID == currentRequest, !self.done else { return }
            if let loc = self.lastObservedLocation, let expected = self.expectedCoordinate {
                let distance = loc.distance(from: CLLocation(latitude: expected.latitude,
                                                             longitude: expected.longitude))
                self.finish(nil, String(format: "定位验证超时：最后读回位置距目标 %.0fm", distance))
            } else {
                self.finish(nil, self.requireDeviceLocation ? "\(timeout) 秒内未收到新的非模拟定位。\(self.rejected.summary)" : "\(timeout) 秒内未收到有效定位")
            }
        }
    }

    private func finish(_ coordinate: CLLocationCoordinate2D?, _ message: String) {
        guard !done else { return }
        done = true
        stopTime = nil
        manager.stopUpdatingLocation()
        let callback = completion
        completion = nil
        callback?(coordinate, message)
    }

    private func requestVerificationLocation() {
        if expectedCoordinate != nil && manager.accuracyAuthorization == .reducedAccuracy {
            finish(nil, "系统仅授权大致位置，无法核对目标坐标")
            return
        }
        if expectedCoordinate == nil && minimumTimestamp == nil && !requireDeviceLocation {
            manager.requestLocation()
        } else {
            // requestLocation 可能只回一条上一轮模拟的缓存坐标；持续监听到本轮目标
            // 真正传播到 locationd，或超时收尾。
            manager.startUpdatingLocation()
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        let status = manager.authorizationStatus
        guard manager === self.manager, !done else { return }
        switch status {
        case .authorizedWhenInUse, .authorizedAlways:
            requestVerificationLocation()
        case .denied, .restricted:
            finish(nil, "定位验证失败：无定位权限")
        default:
            break
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard manager === self.manager, !done else { return }
        let cutoff = stopTime?() ?? minimumTimestamp
        guard let loc = locations.last(where: {
            Self.accepts($0, since: cutoff, requireDeviceLocation: requireDeviceLocation)
        }) else {
            if requireDeviceLocation, let cutoff { rejected.record(locations, cutoff: cutoff) }
            return
        }
        if requireDeviceLocation {
            finish(loc.coordinate, "已读回非模拟定位")
            return
        }
        lastObservedLocation = loc
        if let expected = expectedCoordinate {
            let distance = loc.distance(from: CLLocation(latitude: expected.latitude,
                                                         longitude: expected.longitude))
            // 忽略上一轮缓存定位，直至本轮模拟坐标在 100m 内生效。
            guard distance <= 100 else { return }
        }
        let age = Date().timeIntervalSince(loc.timestamp)
        finish(loc.coordinate, String(format: "✅ 终验：CoreLocation 读回坐标 %.4f, %.4f（精度 %.0fm，时间戳 %.1f 秒前）",
                           loc.coordinate.latitude, loc.coordinate.longitude,
                           loc.horizontalAccuracy, age))
    }

    static func accepts(_ location: CLLocation, since minimumTimestamp: Date?,
                        requireDeviceLocation: Bool) -> Bool {
        guard CLLocationCoordinate2DIsValid(location.coordinate), location.horizontalAccuracy >= 0 else { return false }
        if let minimumTimestamp, location.timestamp < minimumTimestamp { return false }
        return !requireDeviceLocation || location.sourceInformation?.isSimulatedBySoftware == false
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        guard manager === self.manager, !done else { return }
        if let clError = error as? CLError, clError.code == .locationUnknown,
           expectedCoordinate != nil || minimumTimestamp != nil || requireDeviceLocation { return }
        finish(nil, "定位验证失败：\(error.localizedDescription)")
    }
}
