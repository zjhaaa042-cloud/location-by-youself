"""Gradle 构建封装：跑 assembleXxx、找 APK、读元信息、失败时给出可执行建议。"""
from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .env import Toolchain
from .shell import LineSink, Runner, human_seconds

#: 构建报错特征 → 处理建议
BUILD_HINTS: list[tuple[str, str]] = [
    ("Your project path contains non-ASCII",
     "项目路径含中文导致 AGP 拒绝构建；工具会自动重试并加 -Pandroid.overridePathCheck=true，"
     "若仍失败请把仓库放到纯英文路径。"),
    ("SDK location not found",
     "没有找到 Android SDK：设置 ANDROID_HOME，或写 local.properties 的 sdk.dir。"),
    ("Unsupported class file major version",
     "Gradle 用的 JDK 版本过高/过低，请把 JAVA_HOME 指到 JDK 17。"),
    ("Android Gradle plugin requires Java 17",
     "AGP 9 需要 JDK 17，请在 环境体检 里确认 JAVA_HOME。"),
    ("Could not resolve",
     "依赖下载失败：检查网络/代理，或让 GRADLE_USER_HOME 指向已有缓存目录。"),
    ("Could not GET",
     "依赖下载失败：检查网络与代理设置。"),
    ("No space left on device",
     "磁盘空间不足，清理后重试。"),
    ("Execution failed for task ':app:compileDebugKotlin'",
     "Kotlin 编译错误，先看日志里第一条 error: 所在文件与行号。"),
    ("Execution failed for task ':app:processDebugResources'",
     "资源编译失败，检查 res/ 下的 XML 与中文路径。"),
    ("Installation did not succeed",
     "安装阶段失败，通常是设备端限制，见 部署 步骤的提示。"),
]

DEFAULT_TIMEOUT = 2700.0


@dataclass(slots=True)
class ApkInfo:
    path: Path
    size_bytes: int = 0
    sha256: str = ""
    package: str = ""
    version_code: int = 0
    version_name: str = ""
    min_sdk: int = 0
    target_sdk: int = 0
    launchable_activity: str = ""

    @property
    def size_mb(self) -> float:
        return self.size_bytes / (1024 ** 2)

    def summary(self) -> str:
        version = f"v{self.version_name}({self.version_code})" if self.version_name else "版本未知"
        return f"{self.path.name} · {version} · {self.size_mb:.1f} MB"


@dataclass(slots=True)
class BuildResult:
    ok: bool
    variant: str
    seconds: float = 0.0
    returncode: int = 0
    log_path: Path | None = None
    apk: ApkInfo | None = None
    hints: list[str] = field(default_factory=list)
    tail: str = ""

    def summary(self) -> str:
        if self.ok and self.apk:
            return f"构建成功（{human_seconds(self.seconds)}）· {self.apk.summary()}"
        if self.ok:
            return f"构建成功（{human_seconds(self.seconds)}），但未找到 APK"
        return f"构建失败（{human_seconds(self.seconds)}）"


class Builder:
    """调用项目自带的 gradlew，产物落在 app/build/outputs/apk/<variant>/。"""

    def __init__(
        self,
        toolchain: Toolchain,
        runner: Runner | None = None,
        log_dir: Path | None = None,
        on_line: LineSink | None = None,
    ) -> None:
        self.toolchain = toolchain
        self.runner = runner or Runner()
        self.log_dir = Path(log_dir) if log_dir else toolchain.project_root / "deploy" / "logs"
        self.on_line = on_line

    # ------------------------------------------------------------------ 路径
    def outputs_dir(self, variant: str) -> Path:
        return self.toolchain.project_root / "app" / "build" / "outputs" / "apk" / variant

    def find_apk(self, variant: str) -> Path | None:
        directory = self.outputs_dir(variant)
        if not directory.is_dir():
            return None
        candidates = sorted(
            (path for path in directory.glob("*.apk") if path.is_file()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            return None
        preferred = directory / f"app-{variant}.apk"
        return preferred if preferred.is_file() else candidates[0]

    # ------------------------------------------------------------------ 构建
    def build(
        self,
        variant: str = "debug",
        *,
        extra_args: list[str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        clean: bool = False,
    ) -> BuildResult:
        if self.toolchain.gradlew is None:
            return BuildResult(False, variant, hints=["找不到 gradlew，请确认项目根目录正确。"])

        started = time.monotonic()
        task = f":app:assemble{variant[:1].upper()}{variant[1:]}"
        argv = [str(self.toolchain.gradlew), task, "--console=plain", "--stacktrace"]
        if clean:
            argv.insert(1, ":app:clean")
        if _needs_path_override(self.toolchain.project_root):
            argv.append("-Pandroid.overridePathCheck=true")
        argv.extend(extra_args or [])

        log_path = self._open_log(f"build-{variant}")
        sink = _Tee(log_path, self.on_line)
        env = self.toolchain.build_env()
        try:
            result = self.runner.run(
                argv,
                timeout=timeout,
                cwd=self.toolchain.project_root,
                env=env,
                on_line=sink,
            )

            # 中文路径：AGP 在配置阶段直接失败，自动补参数再试一次
            hints = _diagnose(result.output)
            if not result.ok and "non-ASCII" in result.output and "-Pandroid.overridePathCheck=true" not in argv:
                retry_argv = [*argv, "-Pandroid.overridePathCheck=true"]
                sink("[deploy] 检测到中文路径，追加 android.overridePathCheck 后重试…")
                result = self.runner.run(
                    retry_argv, timeout=timeout, cwd=self.toolchain.project_root, env=env, on_line=sink
                )
                hints = _diagnose(result.output)
            sink(f"[deploy] 退出码 {result.returncode}，耗时 {human_seconds(time.monotonic() - started)}")
        finally:
            sink.close()

        build_result = BuildResult(
            ok=result.ok,
            variant=variant,
            seconds=time.monotonic() - started,
            returncode=result.returncode,
            log_path=log_path,
            hints=hints,
            tail=result.tail(25),
        )
        if result.ok:
            apk = self.find_apk(variant)
            if apk is None:
                build_result.hints.append("构建成功但找不到 APK，请检查 outputs 目录是否被清理。")
            else:
                build_result.apk = inspect_apk(apk, self.toolchain)
        return build_result

    # ------------------------------------------------------------------ 日志
    def _open_log(self, prefix: str) -> Path:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return self.log_dir / f"{prefix}-{stamp}.log"


class _Tee:
    """可关闭的日志分流器：文件一行、界面一行。"""

    def __init__(self, path: Path, sink: LineSink | None) -> None:
        self.path = path
        self.sink = sink
        self._handle = path.open("w", encoding="utf-8", errors="replace")
        self._write(f"# {datetime.now().isoformat(timespec='seconds')} → {path.name}")

    def _write(self, line: str) -> None:
        self._handle.write(line + "\n")
        self._handle.flush()
        if self.sink:
            try:
                self.sink(line)
            except Exception:  # GUI 回调异常不能中断构建
                pass

    def __call__(self, line: str) -> None:
        self._write(line)

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            pass


def _needs_path_override(project_root: Path) -> bool:
    try:
        return not str(project_root.resolve()).isascii()
    except OSError:
        return False


def _diagnose(output: str) -> list[str]:
    hints: list[str] = []
    for pattern, hint in BUILD_HINTS:
        if pattern in output and hint not in hints:
            hints.append(hint)
    # 附带第一条编译错误的位置
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("e: ") or stripped.startswith("error:"):
            hints.append(stripped[:300])
            break
    return hints


def inspect_apk(apk: Path, toolchain: Toolchain) -> ApkInfo:
    """读取 APK 的包名/版本/大小/SHA256；有 aapt2 时补全 badging 信息。"""
    info = ApkInfo(path=apk, size_bytes=apk.stat().st_size)
    info.sha256 = _sha256(apk)
    aapt2 = toolchain.aapt2
    if aapt2 is not None:
        result = Runner().run([aapt2, "dump", "badging", str(apk)], timeout=90)
        text = result.stdout or ""
        info.package = _grab(text, r"package: name='([^']+)'") or ""
        info.version_code = _to_int(_grab(text, r"versionCode='(\d+)'")) or 0
        info.version_name = _grab(text, r"versionName='([^']+)'") or ""
        info.min_sdk = _to_int(_grab(text, r"minSdkVersion:'(\d+)'") or _grab(text, r"sdkVersion:'(\d+)'")) or 0
        info.target_sdk = _to_int(_grab(text, r"targetSdkVersion:'(\d+)'")) or 0
        info.launchable_activity = _grab(text, r"launchable-activity: name='([^']+)'") or ""
    return info


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _grab(text: str, pattern: str) -> str | None:
    match = re.search(pattern, text)
    return match.group(1) if match else None


def _to_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None
