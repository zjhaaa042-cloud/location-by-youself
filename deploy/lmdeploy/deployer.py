"""部署编排：环境体检 → 构建 → 选设备 → 安装 → 授权 → 模拟位置 → 启动 → 验证 → 报告。"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .adb import Adb, Device, DeviceInfo, StepOutcome
from .build import ApkInfo, Builder, BuildResult, inspect_apk
from .env import AppMeta, DoctorReport, Toolchain, parse_app_meta, run_doctor
from .report import DeploymentReport, write_report
from .shell import Runner
from .steps import Pipeline, Step, StepResult

#: 需要授予的运行时权限（不存在的会自动跳过）
RUNTIME_PERMISSIONS = [
    ("android.permission.ACCESS_FINE_LOCATION", "精确定位"),
    ("android.permission.ACCESS_COARSE_LOCATION", "粗略定位"),
    ("android.permission.POST_NOTIFICATIONS", "通知（Android 13+）"),
]


@dataclass(slots=True)
class DeployOptions:
    apk: Path | None = None
    build: bool = True
    variant: str = "debug"
    launch: bool = True
    verify: bool = True
    screenshot: bool = True
    uninstall_first: bool = False
    auto_uninstall_on_mismatch: bool = True
    device_serials: list[str] = field(default_factory=list)
    build_timeout: float = 2700.0
    install_timeout: float = 300.0
    reinstall: bool = False
    report_dir: Path | None = None
    log_dir: Path | None = None


@dataclass(slots=True)
class DeploymentResult:
    ok: bool
    steps: list[StepResult]
    started: datetime
    finished: datetime
    doctor: DoctorReport | None = None
    build: BuildResult | None = None
    apk: ApkInfo | None = None
    devices: list[Device] = field(default_factory=list)
    device_infos: dict[str, DeviceInfo] = field(default_factory=dict)
    json_report: Path | None = None
    markdown_report: Path | None = None
    screenshots: dict[str, Path] = field(default_factory=dict)

    @property
    def seconds(self) -> float:
        return (self.finished - self.started).total_seconds()

    @property
    def failed_steps(self) -> list[StepResult]:
        return [step for step in self.steps if step.status == "failed"]

    def summary(self) -> str:
        if self.ok:
            return f"部署成功 · {len(self.devices)} 台设备 · 用时 {self.seconds:.0f} 秒"
        first = self.failed_steps[0] if self.failed_steps else None
        if first:
            return f"部署失败：{first.title} —— {first.message}"
        return "部署未完成"


class Deployment:
    """一次完整的部署会话；线程安全地通过回调把进度推给 GUI。"""

    def __init__(
        self,
        toolchain: Toolchain,
        options: DeployOptions | None = None,
        *,
        runner: Runner | None = None,
        on_step=None,
        on_log=None,
    ) -> None:
        self.toolchain = toolchain
        self.options = options or DeployOptions()
        self.runner = runner or Runner()
        self.pipeline = Pipeline(on_step=on_step, on_log=on_log)
        self.app_meta: AppMeta = parse_app_meta(toolchain.project_root)
        self.adb: Adb | None = None
        self.doctor: DoctorReport | None = None
        self.build_result: BuildResult | None = None
        self.apk: ApkInfo | None = None
        self.devices: list[Device] = []
        self.device_infos: dict[str, DeviceInfo] = {}
        self.screenshots: dict[str, Path] = {}
        self.steps: list[StepResult] = []
        self.started = datetime.now()

    # ------------------------------------------------------------------ 入口
    def run(self) -> DeploymentResult:
        self.started = datetime.now()
        if self.toolchain.adb is not None:
            self.adb = Adb(self.toolchain.adb, self.runner, self.toolchain.adb_env())

        base = [
            Step("preflight", "环境体检", self._step_preflight),
            Step("build", "构建 / 定位 APK", self._step_apk),
            Step("devices", "选择设备", self._step_devices),
        ]
        self.steps.extend(self.pipeline.run(base))

        if self._all_ok(base):
            for device in self.devices:
                label = f"{device.model or device.serial}"
                device_steps = [
                    Step("info", f"检查 {label}", lambda d=device: self._step_device_info(d), device=label),
                    Step("install", f"安装到 {label}", lambda d=device: self._step_install(d), device=label),
                    Step("permissions", f"授予权限 {label}", lambda d=device: self._step_permissions(d), device=label),
                    Step("mock", f"设置模拟位置 {label}", lambda d=device: self._step_mock(d), device=label),
                ]
                if self.options.launch:
                    device_steps.append(Step("launch", f"启动 {label}", lambda d=device: self._step_launch(d), device=label))
                if self.options.verify:
                    device_steps.append(
                        Step("verify", f"部署后验证 {label}", lambda d=device: self._step_verify(d), device=label)
                    )
                self.steps.extend(self.pipeline.run(device_steps))
                if not self._all_ok(device_steps):
                    break  # 单台设备失败不再继续折腾其他设备，先修问题

        self.steps.extend(self.pipeline.run([Step("report", "生成部署报告", self._step_report, critical=False)]))
        return self._finish()

    def stop(self) -> None:
        self.pipeline.stop()

    # ------------------------------------------------------------------ 基础步骤
    def _step_preflight(self) -> StepResult:
        if self.adb is not None:
            self.adb.start_server()
        self.doctor = run_doctor(self.toolchain, self.runner, self.app_meta)
        failures = self.doctor.failures
        hints = [f"{check.title}：{check.hint}" for check in failures + self.doctor.warnings if check.hint]
        if failures:
            return StepResult("preflight", "环境体检", "failed", "；".join(c.detail for c in failures), hints=hints)
        warnings = [c.title for c in self.doctor.warnings]
        message = self.doctor.summary() if warnings else "环境就绪"
        return StepResult("preflight", "环境体检", "warn" if warnings else "ok", message, hints=hints)

    def _step_apk(self) -> StepResult:
        options = self.options
        if options.apk is not None:
            apk_path = Path(options.apk)
            if not apk_path.is_file():
                return StepResult("build", "构建 / 定位 APK", "failed", f"指定的 APK 不存在：{apk_path}")
            self.apk = inspect_apk(apk_path, self.toolchain)
            return StepResult("build", "构建 / 定位 APK", "ok", f"使用指定 APK：{self.apk.summary()}")

        if options.build:
            # 构建日志写文件即可；界面日志保持"一步一行"，避免被 gradle 输出刷屏
            builder = Builder(
                self.toolchain,
                self.runner,
                log_dir=options.log_dir or (self.toolchain.project_root / "deploy" / "logs"),
            )
            self.build_result = builder.build(variant=options.variant, timeout=options.build_timeout)
            self.apk = self.build_result.apk
            if not self.build_result.ok:
                return StepResult(
                    "build", "构建 / 定位 APK", "failed", self.build_result.summary(),
                    hints=self.build_result.hints, data={"log": str(self.build_result.log_path or "")},
                )
            if self.apk is None:
                return StepResult("build", "构建 / 定位 APK", "failed", "构建成功但没有找到 APK 文件")
            return StepResult("build", "构建 / 定位 APK", "ok", self.build_result.summary(),
                              data={"sha256": self.apk.sha256, "log": str(self.build_result.log_path or "")})

        # --skip-build：直接复用上一次的产物
        builder = Builder(self.toolchain, self.runner)
        apk_path = builder.find_apk(options.variant)
        if apk_path is None:
            return StepResult("build", "构建 / 定位 APK", "failed",
                              "未找到已构建的 APK，且本次要求跳过构建",
                              hints=["先执行一次「构建 APK」，或去掉 --skip-build。"])
        self.apk = inspect_apk(apk_path, self.toolchain)
        return StepResult("build", "构建 / 定位 APK", "ok", f"复用已有产物：{self.apk.summary()}")

    def _step_devices(self) -> StepResult:
        assert self.adb is not None
        found = self.adb.devices()
        wanted = [serial for serial in self.options.device_serials if serial]
        if wanted:
            by_serial = {device.serial: device for device in found}
            missing = [serial for serial in wanted if serial not in by_serial]
            if missing:
                return StepResult("devices", "选择设备", "failed",
                                  f"指定设备不在线：{', '.join(missing)}",
                                  hints=["重新插拔数据线，或在 GUI 里点「刷新设备」；无线调试需先 adb connect。"])
            self.devices = [by_serial[serial] for serial in wanted]
        else:
            self.devices = [device for device in found if device.ready]

        if not self.devices:
            offline = [device for device in found if not device.ready]
            if offline:
                detail = "；".join(f"{device.serial}（{device.state}）" for device in offline)
                from .adb import DEVICE_STATE_HINTS

                hints = [DEVICE_STATE_HINTS.get(device.state, "") for device in offline]
                return StepResult("devices", "选择设备", "failed", f"设备不可用：{detail}",
                                  hints=[hint for hint in hints if hint])
            return StepResult("devices", "选择设备", "failed", "没有检测到已连接的 Android 设备",
                              hints=["USB 连接手机 → 开启开发者选项与 USB 调试 → 手机上点「允许」。",
                                     "无线调试：手机与电脑同一 Wi-Fi，在 GUI 里填 IP:端口 后点「无线连接」。"])
        names = "、".join(device.label for device in self.devices)
        return StepResult("devices", "选择设备", "ok", f"共 {len(self.devices)} 台：{names}")

    # ------------------------------------------------------------------ 设备步骤
    def _step_device_info(self, device: Device) -> StepResult:
        info = self._require_adb().info(device.serial)
        self.device_infos[device.serial] = info
        problems: list[str] = []
        if info.sdk and info.sdk < self.app_meta.min_sdk:
            problems.append(f"系统 API {info.sdk} 低于应用要求的 {self.app_meta.min_sdk}")
        if info.abi and not any(abi in info.abi for abi in ("arm64", "armeabi")):
            problems.append(f"CPU 架构 {info.abi} 不在 APK 支持范围内（arm64-v8a / armeabi-v7a）")
        if problems:
            return StepResult("info", "设备检查", "failed", "；".join(problems),
                              hints=["换一台 Android 8.0 及以上的真机。"])
        return StepResult("info", "设备检查", "ok", info.pretty)

    def _step_install(self, device: Device) -> StepResult:
        adb = self._require_adb()
        apk = self.apk
        if apk is None:
            return StepResult("install", "安装", "failed", "没有可安装的 APK")
        serial = device.serial
        package = self.app_meta.application_id

        # 设备上已经是这个构建就别再装一次：国产 ROM 会弹「安装确认」，
        # 屏幕一锁 adb 就挂到超时（真机踩过）。
        if self._already_installed(device, adb, apk):
            return StepResult(
                "install", "安装", "ok",
                "设备上已是同一构建，跳过安装（要强制重装加 --reinstall）",
                data={"skipped": True, "sha256": apk.sha256},
            )

        if self.options.uninstall_first:
            outcome = adb.uninstall(serial, package)
            self.pipeline.log(f"  卸载旧版本：{outcome.message}")

        outcome = adb.install(serial, apk.path, timeout=self.options.install_timeout)
        if not outcome.ok and self.options.auto_uninstall_on_mismatch and "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in outcome.detail:
            self.pipeline.log("  检测到签名不一致，自动卸载旧版本后重试安装…")
            adb.uninstall(serial, package)
            outcome = adb.install(serial, apk.path, timeout=self.options.install_timeout)

        if not outcome.ok:
            return StepResult("install", "安装", "failed", outcome.message,
                              hints=[outcome.hint] if outcome.hint else [], data={"raw": outcome.detail[-800:]})

        self._remember_install(serial, apk)
        installed_version = adb.installed_version_code(serial, package)
        note = f"安装成功（版本 {installed_version}）" if installed_version else "安装成功"
        return StepResult("install", "安装", "ok", note, data={"version_code": installed_version})

    # ------------------------------------------------------------------ 安装状态
    def _install_state_path(self) -> Path:
        base = self.options.log_dir or (self.toolchain.project_root / "deploy" / "logs")
        return Path(base) / "install-state.json"

    def _read_install_state(self) -> dict:
        try:
            return json.loads(self._install_state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _remember_install(self, serial: str, apk: ApkInfo) -> None:
        state = self._read_install_state()
        state[serial] = {
            "sha256": apk.sha256,
            "version_code": apk.version_code,
            "apk": str(apk.path),
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            path = self._install_state_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _already_installed(self, device: Device, adb: Adb, apk: ApkInfo) -> bool:
        if self.options.reinstall or self.options.uninstall_first:
            return False
        record = self._read_install_state().get(device.serial) or {}
        if record.get("sha256") != apk.sha256:
            return False
        return adb.is_installed(device.serial, self.app_meta.application_id)

    def _step_permissions(self, device: Device) -> StepResult:
        adb = self._require_adb()
        serial = device.serial
        package = self.app_meta.application_id
        info = self.device_infos.get(serial)
        sdk = info.sdk if info else 0
        granted: list[str] = []
        failed: list[str] = []
        for permission, label in RUNTIME_PERMISSIONS:
            if permission.endswith("POST_NOTIFICATIONS") and sdk and sdk < 33:
                continue
            outcome = adb.grant(serial, package, permission)
            (granted if outcome.ok else failed).append(label)
        if failed:
            return StepResult("permissions", "授予权限", "warn",
                              f"已授权 {len(granted)} 项，{len(failed)} 项需手动处理：{'、'.join(failed)}",
                              hints=["在应用首次打开时手动允许弹窗即可。"])
        return StepResult("permissions", "授予权限", "ok", f"已授权：{'、'.join(granted) or '无需授权'}")

    def _step_mock(self, device: Device) -> StepResult:
        adb = self._require_adb()
        outcome = adb.set_mock_app(device.serial, self.app_meta.application_id)
        if outcome.ok:
            return StepResult("mock", "模拟位置应用", "ok", outcome.message)
        return StepResult("mock", "模拟位置应用", "warn", outcome.message,
                          hints=[outcome.hint] if outcome.hint else [], data={"raw": outcome.detail})

    def _step_launch(self, device: Device) -> StepResult:
        adb = self._require_adb()
        adb.clear_logcat(device.serial)
        outcome = adb.launch(device.serial, self.app_meta.launch_component)
        if not outcome.ok:
            return StepResult("launch", "启动应用", "failed", outcome.message,
                              hints=[outcome.hint] if outcome.hint else [])
        time.sleep(2.0)
        return StepResult("launch", "启动应用", "ok", outcome.message)

    def _step_verify(self, device: Device) -> StepResult:
        adb = self._require_adb()
        serial = device.serial
        package = self.app_meta.application_id
        pid = adb.pid_of(serial, package)
        crash = adb.crash_tail(serial, package)
        shot_path: Path | None = None
        if self.options.screenshot:
            report_dir = self.options.report_dir or (self.toolchain.project_root / "deploy" / "reports")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shot_path = report_dir / "screenshots" / f"{serial}-{stamp}.png"
            outcome = adb.screenshot(serial, shot_path)
            if outcome.ok:
                self.screenshots[serial] = shot_path
            else:
                self.pipeline.log(f"  截图未成功：{outcome.message}")

        if not pid:
            return StepResult("verify", "部署后验证", "failed", "应用进程未在运行（可能启动即崩溃）",
                              hints=["重新点一次「启动应用」；若仍崩溃，把日志目录里的 logcat 提供给开发者。"],
                              data={"crash": crash[-1500:]})
        if crash:
            return StepResult("verify", "部署后验证", "failed", "应用进程在，但检测到崩溃日志",
                              hints=["查看报告的 crash 字段定位问题。"], data={"crash": crash[-1500:]})
        extra = "，已截图" if shot_path else ""
        return StepResult("verify", "部署后验证", "ok", f"进程 {pid} 运行中{extra}")

    # ------------------------------------------------------------------ 收尾
    def _step_report(self) -> StepResult:
        report_component = DeploymentReport(
            started=self.started,
            finished=datetime.now(),
            toolchain=self.toolchain,
            app_meta=self.app_meta,
            doctor=self.doctor,
            build=self.build_result,
            apk=self.apk,
            steps=self.steps,
            devices=self.devices,
            device_infos=self.device_infos,
            screenshots=self.screenshots,
            options=self.options,
        )
        json_path, md_path = write_report(report_component, self.options.report_dir)
        self.report_paths = (json_path, md_path)
        return StepResult("report", "生成部署报告", "ok", f"报告已写入 {md_path.parent}",
                          data={"json": str(json_path), "markdown": str(md_path)})

    def _finish(self) -> DeploymentResult:
        ok = all(step.status in ("ok", "warn") for step in self.steps) and bool(self.steps)
        json_path, md_path = getattr(self, "report_paths", (None, None))
        return DeploymentResult(
            ok=ok,
            steps=self.steps,
            started=self.started,
            finished=datetime.now(),
            doctor=self.doctor,
            build=self.build_result,
            apk=self.apk,
            devices=self.devices,
            device_infos=self.device_infos,
            json_report=json_path,
            markdown_report=md_path,
            screenshots=self.screenshots,
        )

    # ------------------------------------------------------------------ 工具
    def _require_adb(self) -> Adb:
        if self.adb is None:
            raise RuntimeError("adb 不可用，请先修复环境体检中的 adb 项")
        return self.adb

    def _all_ok(self, steps: list[Step]) -> bool:
        ids = {step.step_id for step in steps}
        relevant = [result for result in self.steps if result.step_id in ids]
        return not any(result.status == "failed" for result in relevant)


def verify_devices(
    toolchain: Toolchain,
    runner: Runner,
    serials: list[str] | None = None,
    *,
    screenshot: bool = True,
    report_dir: Path | None = None,
) -> list[StepResult]:
    """只做部署后检查：进程是否活着、有没有崩溃日志、顺手截个图。"""
    if toolchain.adb is None:
        return [StepResult("verify", "部署后验证", "failed", "未找到 adb")]
    adb = Adb(toolchain.adb, runner, toolchain.adb_env())
    meta = parse_app_meta(toolchain.project_root)
    adb.start_server()
    devices = adb.devices()
    if serials:
        by_serial = {device.serial: device for device in devices}
        targets = [by_serial[serial] for serial in serials if serial in by_serial]
    else:
        targets = [device for device in devices if device.ready]

    if not targets:
        return [StepResult("verify", "部署后验证", "failed", "没有检测到设备",
                           hints=["USB 连接手机并允许 USB 调试后重试。"])]

    results: list[StepResult] = []
    for device in targets:
        info = adb.info(device.serial)
        label = f"{device.model or device.serial}"
        pid = adb.pid_of(device.serial, meta.application_id)
        crash = adb.crash_tail(device.serial, meta.application_id)
        shot_note = ""
        if screenshot:
            directory = Path(report_dir) if report_dir else (
                toolchain.project_root / "deploy" / "reports" / "screenshots"
            )
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            outcome = adb.screenshot(device.serial, directory / f"{device.serial}-{stamp}.png")
            shot_note = "，已截图" if outcome.ok else ""
        if not pid:
            results.append(StepResult("verify", f"验证 {label}", "failed",
                                      "应用进程未运行（可能被系统清理或启动即崩溃）",
                                      hints=["重新打开一次应用；若仍崩溃，查看 logcat。"],
                                      device=label, data={"crash": crash[-1200:]}))
        elif crash:
            results.append(StepResult("verify", f"验证 {label}", "failed", "检测到崩溃日志",
                                      device=label, data={"crash": crash[-1200:]}))
        else:
            results.append(StepResult("verify", f"验证 {label}", "ok",
                                      f"{info.pretty} · 进程 {pid}{shot_note}", device=label))
    return results
