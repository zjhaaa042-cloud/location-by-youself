import SwiftUI

struct ControlPanelView: View {
    @EnvironmentObject var viewModel: MainViewModel

    @State private var showSettings = false
    @State private var showSaved = false
    @State private var showDiagnostic = false

    var body: some View {
        VStack(spacing: 12) {
            if viewModel.isInjectionConnecting || viewModel.isClearingLocation {
                HStack(spacing: 8) {
                    ProgressView()
                    Text(connectionStatus)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            // Main action buttons
            mainActions
                .disabled(viewModel.isInjectionConnecting || viewModel.isClearingLocation)

            if viewModel.showsSpeedControl {
                SimulationSpeedSlider(
                    title: viewModel.isHoldingDiagnosticLocation ? "路线预设速度" : "速度",
                    profile: viewModel.speedControlProfile,
                    speedKmh: Binding(get: { viewModel.effectiveSpeedKmh }, set: viewModel.updateSpeed)
                )
                    .disabled(viewModel.isInjectionConnecting || viewModel.isClearingLocation)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }

            // Bottom toolbar
            bottomToolbar
        }
        .padding(16)
        .background(.ultraThinMaterial)
        .clipShape(RoundedRectangle(cornerRadius: 20))
        .animation(.easeInOut(duration: 0.3), value: viewModel.simulationState)
        .sheet(isPresented: $showSettings) {
            SettingsView()
        }
        .sheet(isPresented: $showSaved) {
            SavedRoutesView()
        }
        .sheet(isPresented: $showDiagnostic) {
            DiagnosticView(manager: viewModel.injectionManager)
        }
        .onAppear {
            // 无接触真机验证：devicectl launch 带 -autoDiagnostic 时自动打开诊断
            let args = ProcessInfo.processInfo.arguments
            #if DEBUG
            if args.contains("-verifyIndependentInjection") {
                showDiagnostic = true
            }
            #endif
            if args.contains("-autoDiagnostic") || args.contains("-verifyLocation")
                || ProcessInfo.processInfo.environment["AUTO_DIAGNOSTIC"] == "1" {
                showDiagnostic = true
            }
        }
    }

    private var connectionStatus: String {
        if viewModel.isClearingLocation { return "正在确认真实位置…" }
        if viewModel.injectionManager.phase == .startingTunnel,
           viewModel.injectionManager.loopbackMode == .directLoopback {
            return "正在连接 LocalDevVPN…"
        }
        return "正在启动位置模拟…"
    }

    @ViewBuilder
    private var mainActions: some View {
        HStack(spacing: 12) {
            // Start route
            actionButton(
                title: "路线模拟",
                icon: "point.topleft.down.to.point.bottomright.curvepath.fill",
                color: .blue
            ) {
                viewModel.startRouteSimulation()
            }
            .disabled(viewModel.markers.count < 2 || viewModel.simulationControlsLocked)

            // Start fixed point
            actionButton(
                title: "固定点",
                icon: "mappin.circle.fill",
                color: .orange
            ) {
                viewModel.startFixedSimulation()
            }
            .disabled(viewModel.markers.isEmpty || viewModel.simulationControlsLocked)

            // Track running: manual aiming (primary) or POI-assisted detection
            Menu {
                Button {
                    viewModel.beginTrackAiming()
                } label: {
                    Label("对准地图中心生成跑道", systemImage: "plus.viewfinder")
                }
                Button {
                    viewModel.detectNearbyTrack()
                } label: {
                    Label("自动搜索附近操场跑道", systemImage: "location.magnifyingglass")
                }
            } label: {
                VStack(spacing: 4) {
                    Image(systemName: "figure.run.circle.fill")
                        .font(.title3)
                    Text("跑道")
                        .font(.system(size: 10))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 10)
                .background(Color.green.opacity(0.12))
                .foregroundColor(.green)
                .clipShape(RoundedRectangle(cornerRadius: 12))
            }
            .disabled(viewModel.simulationControlsLocked)

            // Pause / Resume
            if viewModel.simulationState == .running {
                actionButton(title: "暂停", icon: "pause.circle.fill", color: .orange) {
                    viewModel.pauseSimulation()
                }
            } else if viewModel.simulationState == .paused {
                actionButton(title: "继续", icon: "play.circle.fill", color: .green) {
                    viewModel.resumeSimulation()
                }
            }

            // Stop
            if viewModel.showsSimulationControls {
                actionButton(title: "停止", icon: "stop.circle.fill", color: .red) {
                    viewModel.stopSimulation()
                }
            }
        }
    }

    private var bottomToolbar: some View {
        HStack(spacing: 24) {
            toolbarButton(icon: "gearshape.fill", label: "设置") {
                showSettings = true
            }
            toolbarButton(icon: "folder.fill", label: "保存") {
                showSaved = true
            }
            .disabled(viewModel.simulationControlsLocked)
            toolbarButton(icon: "arrow.uturn.backward", label: "撤销") {
                viewModel.undoLastMarker()
            }
            .disabled(viewModel.markers.isEmpty)
            toolbarButton(icon: "trash.fill", label: "清空") {
                viewModel.clearMarkers()
            }
            .disabled(viewModel.markers.isEmpty)
            toolbarButton(icon: "square.and.arrow.up.fill", label: "GPX") {
                viewModel.exportGPX()
            }
            toolbarButton(icon: "stethoscope", label: "诊断") {
                showDiagnostic = true
            }
            .disabled(viewModel.simulationControlsLocked || viewModel.simulationState == .running
                      || viewModel.simulationState == .paused)
        }
    }

    private func actionButton(
        title: String,
        icon: String,
        color: Color,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            VStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.title3)
                Text(title)
                    .font(.system(size: 10))
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 10)
            .background(color.opacity(0.12))
            .foregroundColor(color)
            .clipShape(RoundedRectangle(cornerRadius: 12))
        }
    }

    private func toolbarButton(
        icon: String,
        label: String,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            VStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.system(size: 16))
                Text(label)
                    .font(.system(size: 10))
            }
        }
        .foregroundColor(.secondary)
    }
}

/// 诊断后的预设、播放中调速和跑道微调使用同一组单位与范围。
struct SimulationSpeedSlider: View {
    let title: String
    let profile: RouteProfile
    @Binding var speedKmh: Float

    var body: some View {
        HStack(spacing: 8) {
            Text(title)
                .font(.caption)
            Slider(value: $speedKmh, in: profile.speedRangeKmh, step: 0.1) {
                Text(title)
            }
            .labelsHidden()
            .tint(.blue)
            Text(String(format: "%.1f km/h", speedKmh))
                .font(.caption2)
                .monospacedDigit()
        }
        .foregroundStyle(.secondary)
    }
}
