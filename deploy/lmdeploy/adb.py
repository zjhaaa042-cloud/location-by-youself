"""adb 封装。

只做部署需要的事：列设备、读型号/系统版本、装包、授权、把本应用设成
模拟位置应用、拉起、看是否活着、抓崩溃日志、截图。
所有解析都在这里完成，上层只拿到结构化的结果。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .shell import CommandResult, Runner

#: 安装失败原因 → 给人看的处理建议
INSTALL_HINTS: dict[str, str] = {
    "INSTALL_FAILED_UPDATE_INCOMPATIBLE": "设备上已装同包名但签名不同的版本，先卸载旧版再装（卸载后重试）。",
    "INSTALL_FAILED_VERSION_DOWNGRADE": "设备上的版本更高，先卸载，或改用更高 versionCode 的包。",
    "INSTALL_FAILED_OLDER_SDK": "设备系统版本低于 APK 的 minSdk，换一台 Android 8.0+ 的设备。",
    "INSTALL_FAILED_INSUFFICIENT_STORAGE": "手机存储空间不足，清理后重试。",
    "INSTALL_FAILED_USER_RESTRICTED": "MIUI/部分国产系统限制 USB 安装：开发者选项里打开「USB 安装」，并关闭「MIUI 优化」后重试。",
    "INSTALL_FAILED_TEST_ONLY": "APK 标记为 testOnly，重试时已自动加 -t；若仍失败，用 assembleDebug 重新打包。",
    "INSTALL_PARSE_FAILED_NO_CERTIFICATES": "APK 未签名或签名损坏，重新构建。",
    "INSTALL_FAILED_INVALID_APK": "APK 结构损坏，重新构建。",
    "INSTALL_FAILED_ABORTED": "手机上取消了安装，确认后重试。",
    "INSTALL_FAILED_DEPRECATED_SDK_VERSION": "目标 SDK 已不被设备接受。",
    "INSTALL_FAILED_NO_MATCHING_ABIS": "APK 中缺少该机 CPU 架构的原生库。",
}

DEVICE_STATE_HINTS = {
    "unauthorized": "手机上还没点「允许 USB 调试」，解锁屏幕后重新插拔数据线并在弹窗里点允许。",
    "offline": "设备离线，拔插数据线或执行 adb reconnect offline 后重试。",
    "no permissions": "Windows 驱动或权限问题，尝试重新安装厂商 USB 驱动。",
    "connecting": "正在连接，稍等几秒后刷新。",
}


@dataclass(slots=True)
class Device:
    serial: str
    state: str
    model: str = ""
    product: str = ""
    transport: str = ""

    @property
    def ready(self) -> bool:
        return self.state == "device"

    @property
    def label(self) -> str:
        return f"{self.model or self.serial}（{self.serial}）"


@dataclass(slots=True)
class DeviceInfo:
    serial: str
    model: str = ""
    brand: str = ""
    android_release: str = ""
    sdk: int = 0
    abi: str = ""

    @property
    def pretty(self) -> str:
        return f"{self.model} · Android {self.android_release} (API {self.sdk}) · {self.abi}"


@dataclass(slots=True)
class StepOutcome:
    """adb 层的结果：成功与否 + 一句话说明 + 原始输出片段。"""

    ok: bool
    message: str
    detail: str = ""
    hint: str = ""

    def __bool__(self) -> bool:  # 便于 if outcome: 的写法
        return self.ok


class Adb:
    """对 adb 命令的薄封装；serial 为空时表示"当前唯一设备"。"""

    def __init__(self, exe: Path, runner: Runner | None = None, env: dict[str, str] | None = None) -> None:
        self.exe = Path(exe)
        self.runner = runner or Runner()
        self.env = env or {}

    # ------------------------------------------------------------------ 基础
    def _argv(self, *args: str, serial: str | None = None) -> list[str]:
        argv: list[str] = []
        if self.exe.suffix.lower() in (".bat", ".cmd"):
            argv.extend(["cmd", "/c", str(self.exe)])
        else:
            argv.append(str(self.exe))
        if serial:
            argv.extend(["-s", serial])
        argv.extend(args)
        return argv

    def run(self, *args: str, serial: str | None = None, timeout: float = 60.0) -> CommandResult:
        return self.runner.run(self._argv(*args, serial=serial), timeout=timeout, env=self.env)

    def shell(self, *args: str, serial: str | None = None, timeout: float = 60.0) -> CommandResult:
        return self.run("shell", *args, serial=serial, timeout=timeout)

    def version(self) -> str:
        result = self.run("version", timeout=20)
        return result.lines()[0] if result.lines() else ""

    # ------------------------------------------------------------------ 设备
    def devices(self) -> list[Device]:
        result = self.run("devices", "-l", timeout=30)
        return parse_devices(result.stdout)

    def start_server(self) -> CommandResult:
        return self.run("start-server", timeout=30)

    def connect(self, address: str) -> StepOutcome:
        result = self.run("connect", address, timeout=30)
        text = result.stdout.strip()
        if "connected to" in text:
            return StepOutcome(True, f"已连接 {address}", text)
        return StepOutcome(False, text or "adb connect 失败", text,
                           "确认手机与电脑在同一 Wi-Fi，且已打开「无线调试」，端口正确。")

    def disconnect(self, address: str = "") -> CommandResult:
        return self.run("disconnect", address, timeout=20) if address else self.run("disconnect", timeout=20)

    def pair(self, address: str, code: str) -> StepOutcome:
        """Android 11+ 无线调试：先用手机上的 6 位配对码配对，再 connect。"""
        result = self.run("pair", address, code, timeout=90)
        text = (result.output or "").strip()
        if "Successfully paired" in text:
            return StepOutcome(True, f"配对成功：{address}", text)
        if not result.ok or "failed" in text.lower():
            return StepOutcome(
                False, text.splitlines()[-1] if text else "配对失败", text,
                "确认手机「使用配对码配对设备」显示的 IP:端口 和 6 位码无误，且电脑与手机在同一网络。",
            )
        return StepOutcome(True, text, text)

    def info(self, serial: str) -> DeviceInfo:
        props = (
            "ro.product.model", "ro.product.brand", "ro.build.version.release",
            "ro.build.version.sdk", "ro.product.cpu.abi",
        )
        result = self.shell(*(f"getprop {prop};" for prop in props), serial=serial, timeout=30)
        values = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
        info = DeviceInfo(serial=serial)
        if len(values) >= 1:
            info.model = values[0]
        if len(values) >= 2:
            info.brand = values[1]
        if len(values) >= 3:
            info.android_release = values[2]
        if len(values) >= 4:
            info.sdk = _to_int(values[3])
        if len(values) >= 5:
            info.abi = values[4]
        return info

    # ------------------------------------------------------------------ 安装
    def is_installed(self, serial: str, package: str) -> bool:
        result = self.shell("pm", "path", package, serial=serial, timeout=30)
        return "package:" in (result.stdout or "")

    def installed_version_code(self, serial: str, package: str) -> int | None:
        result = self.shell("dumpsys", "package", package, serial=serial, timeout=30)
        match = re.search(r"versionCode=(\d+)", result.stdout or "")
        return int(match.group(1)) if match else None

    def uninstall(self, serial: str, package: str) -> StepOutcome:
        result = self.run("uninstall", package, serial=serial, timeout=120)
        text = result.output
        if result.ok and "Success" in text:
            return StepOutcome(True, "已卸载", text)
        if "not installed" in text.lower() or "Unknown package" in text:
            return StepOutcome(True, "设备上原本没有安装", text)
        return StepOutcome(False, "卸载失败", text, _hint_for_text(text))

    def install(self, serial: str, apk: Path, *, downgrade: bool = False, timeout: float = 300.0) -> StepOutcome:
        args = ["install", "-r", "-t", "-g"]
        if downgrade:
            args.append("-d")
        args.append(str(apk))
        result = self.run(*args, serial=serial, timeout=timeout)
        # 老版本 adb 不认 -g：去掉后重试一次
        if not result.ok and "unknown option" in result.output.lower():
            fallback = [item for item in args if item != "-g"]
            result = self.run(*fallback, serial=serial, timeout=timeout)
        text = result.output
        if result.timed_out:
            return StepOutcome(False, "安装超时", text, self._install_timeout_hint(serial))
        if result.ok and "Success" in text:
            return StepOutcome(True, "安装成功", text)
        reason = _failure_reason(text)
        return StepOutcome(False, f"安装失败：{reason or '未知原因'}", text, _hint_for_text(text))

    def _install_timeout_hint(self, serial: str) -> str:
        """安装卡住最常见的两个原因：手机弹了确认框没人点，或者屏幕锁了。"""
        foreground = self.foreground_activity(serial)
        locked = self.is_locked(serial)
        if "packageinstaller" in foreground.lower() or locked:
            return (
                "手机上停在「安装确认」界面（或屏幕已锁），adb 会一直等下去。"
                "请解锁手机、保持亮屏，看到提示后点「继续安装」再重试。"
            )
        return "网络 ADB 或 USB 传输过慢；换数据线/接口后重试。"

    def foreground_activity(self, serial: str) -> str:
        result = self.shell("dumpsys", "activity", "activities", serial=serial, timeout=30)
        for line in (result.stdout or "").splitlines():
            if "topResumedActivity" in line or "mResumedActivity" in line:
                match = re.search(r"u\d+\s+([\w.]+/[\w.$]+)", line)
                if match:
                    return match.group(1)
        return ""

    def is_locked(self, serial: str) -> bool:
        result = self.shell("dumpsys", "window", serial=serial, timeout=30)
        text = result.stdout or ""
        return "isKeyguardShowing=true" in text or "mDreamingLockscreen=true" in text

    # ------------------------------------------------------------------ 权限
    def grant(self, serial: str, package: str, permission: str) -> StepOutcome:
        result = self.shell("pm", "grant", package, permission, serial=serial, timeout=30)
        text = result.output
        if result.ok and not text.strip():
            return StepOutcome(True, "已授权", "")
        if "not a changeable permission type" in text or "SecurityException" in text:
            return StepOutcome(True, "非运行时权限，跳过", text)
        if "Unknown permission" in text:
            return StepOutcome(True, "该设备无此权限，跳过", text)
        if "already granted" in text.lower():
            return StepOutcome(True, "已授权", text)
        return StepOutcome(False, f"授权失败：{permission}", text, "可在系统设置里手动授予定位与通知权限。")

    def set_mock_app(self, serial: str, package: str) -> StepOutcome:
        """把本应用设为「选择模拟位置信息应用」。

        优先用 appops（Android 6+ 通用），失败再退回旧版 secure 设置。
        """
        set_result = self.shell("appops", "set", package, "android:mock_location", "allow",
                                serial=serial, timeout=30)
        verify = self.shell("appops", "get", package, "android:mock_location", serial=serial, timeout=30)
        state = _appops_state(verify.stdout)
        if state == "allow":
            return StepOutcome(True, "已设为模拟位置应用", verify.stdout.strip())
        if state in ("deny", "default"):
            return StepOutcome(
                False, f"模拟位置仍为 {state}", verify.stdout.strip(),
                "在开发者选项 →「选择模拟位置信息应用」里手动选择本应用；部分系统会忽略 appops 设置。",
            )
        legacy = self.shell("settings", "put", "secure", "mock_location", "1", serial=serial, timeout=30)
        if legacy.ok:
            return StepOutcome(True, "已通过旧接口启用模拟位置", legacy.output)
        return StepOutcome(
            False, "无法自动设置模拟位置应用", set_result.output,
            "请手动操作：设置 → 系统 → 开发者选项 → 选择模拟位置信息应用 → 定位模拟器。",
        )

    # ------------------------------------------------------------------ 启动与验证
    def launch(self, serial: str, component: str) -> StepOutcome:
        result = self.shell("am", "start", "-W", "-n", component, serial=serial, timeout=60)
        text = result.output
        if "Status: ok" in text or "Activity not started" in text or "Warning: Activity" in text:
            return StepOutcome(True, "应用已启动", _first_lines(text, 3))
        error = _first_lines(text, 2)
        return StepOutcome(False, f"启动失败：{error}", text, "确认应用已安装且组件名正确。")

    def pid_of(self, serial: str, package: str) -> str:
        result = self.shell("pidof", package, serial=serial, timeout=20)
        text = (result.stdout or "").strip()
        if result.ok and text:
            return text.split()[0]
        ps = self.shell("ps", "-A", serial=serial, timeout=30)
        for line in (ps.stdout or "").splitlines():
            if package in line:
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return parts[1]
        return ""

    def has_foreground_service(self, serial: str, package: str) -> bool:
        result = self.shell("dumpsys", "activity", "services", package, serial=serial, timeout=40)
        return "MockLocationService" in (result.stdout or "")

    def crash_tail(self, serial: str, package: str, lines: int = 300) -> str:
        """返回最近的崩溃栈（若有），用于部署后自检。"""
        result = self.shell("logcat", "-d", "-t", str(lines), serial=serial, timeout=60)
        text = result.stdout or ""
        if "FATAL EXCEPTION" not in text:
            return ""
        block: list[str] = []
        capture = False
        for line in text.splitlines():
            if "FATAL EXCEPTION" in line:
                capture = True
            if capture:
                block.append(line)
            if capture and len(block) >= 25:
                break
        joined = "\n".join(block)
        return joined if package in joined or "FATAL EXCEPTION" in joined else ""

    def clear_logcat(self, serial: str) -> None:
        self.shell("logcat", "-c", serial=serial, timeout=30)

    def screenshot(self, serial: str, destination: Path) -> StepOutcome:
        """用 exec-out 直接拿 PNG，避免 exec-in/换行被 CRLF 破坏。"""
        destination.parent.mkdir(parents=True, exist_ok=True)
        data = self.runner.run_bytes(
            self._argv("exec-out", "screencap", "-p", serial=serial), timeout=60, env=self.env
        )
        if not data:
            return StepOutcome(False, "截图失败", "", "部分设备限制 screencap，可忽略此项。")
        destination.write_bytes(data)
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            destination.unlink(missing_ok=True)
            return StepOutcome(False, "截图数据不是 PNG", data[:16].hex(), "忽略即可，不影响部署结论。")
        return StepOutcome(True, f"截图已保存 {destination.name}")


def parse_devices(stdout: str) -> list[Device]:
    """解析 ``adb devices -l``。"""
    devices: list[Device] = []
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        attributes: dict[str, str] = {}
        for item in parts[2:]:
            if ":" in item:
                key, _, value = item.partition(":")
                attributes[key] = value
        devices.append(
            Device(
                serial=serial,
                state=state,
                model=attributes.get("model", "").replace("_", " "),
                product=attributes.get("product", ""),
                transport=attributes.get("transport_id", ""),
            )
        )
    return devices


def _failure_reason(text: str) -> str:
    match = re.search(r"Failure \[([A-Z_]+)\]", text)
    return match.group(1) if match else ""


def _hint_for_text(text: str) -> str:
    reason = _failure_reason(text)
    if reason in INSTALL_HINTS:
        return INSTALL_HINTS[reason]
    for key, hint in INSTALL_HINTS.items():
        if key in text:
            return hint
    for state, hint in DEVICE_STATE_HINTS.items():
        if state in text.lower():
            return hint
    return ""


def _appops_state(text: str) -> str:
    """从 ``appops get`` 输出里取状态。

    不同 ROM 的输出格式不一样，真机实测至少两种：
        android:mock_location: allow   （AOSP 风格）
        MOCK_LOCATION: allow           （iQOO Z5 / Android 13 实测）
    两种都要认，否则会把"已经设好"误判成"没生效"。
    """
    for line in (text or "").splitlines():
        match = re.search(r"(?:android:)?mock_location:\s*(\w+)", line, re.IGNORECASE)
        if match:
            return match.group(1).lower()
        if "mock_location" in line and "No operations" in line:
            return "unknown"
    return "unknown"


def _first_lines(text: str, count: int) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return " / ".join(lines[:count])


def _to_int(value: str) -> int:
    try:
        return int(value.strip())
    except (TypeError, ValueError):
        return 0
