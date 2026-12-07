"""环境发现与体检。

Windows 上装 Android 工具链的方式五花八门：Android Studio 自带 JBR、
scoop/choco 装的 JDK、绿色版 SDK 解压到 D 盘……这里做的是"按优先级找，
并说清楚每个位置是从哪来的"，找不到就给出可执行的修复提示。
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

from .shell import CommandResult, Runner, which

MIN_JDK = 17
DEFAULT_TOOL_ROOTS = ("D:/AndroidDev", "D:/Android", "C:/AndroidDev")


# --------------------------------------------------------------------------- 应用信息
@dataclass(slots=True)
class AppMeta:
    """从 gradle 脚本与清单里读出来的应用元信息（不依赖 Android Studio）。"""

    application_id: str = "com.example.locationmocker"
    min_sdk: int = 26
    target_sdk: int = 36
    compile_sdk: int = 36
    version_code: int = 1
    version_name: str = "1.0.0"
    main_activity: str = ".MainActivity"

    @property
    def launch_component(self) -> str:
        activity = self.main_activity
        if activity.startswith("."):
            return f"{self.application_id}/{activity}"
        return f"{self.application_id}/{activity}"


def parse_app_meta(project_root: Path) -> AppMeta:
    meta = AppMeta()
    gradle_file = project_root / "app" / "build.gradle"
    if not gradle_file.is_file():
        gradle_file = project_root / "app" / "build.gradle.kts"
    text = _read_text(gradle_file)
    if text:
        meta.application_id = _grab(text, r"applicationId\s*=?\s*['\"]([\w.]+)") or meta.application_id
        meta.min_sdk = _grab_int(text, r"minSdk\w*\s*=?\s*(\d+)") or meta.min_sdk
        meta.target_sdk = _grab_int(text, r"targetSdk\w*\s*=?\s*(\d+)") or meta.target_sdk
        meta.compile_sdk = _grab_int(text, r"compileSdk\w*\s*=?\s*(\d+)") or meta.compile_sdk
        meta.version_code = _grab_int(text, r"versionCode\s*=?\s*(\d+)") or meta.version_code
        meta.version_name = _grab(text, r"versionName\s*=?\s*['\"]([^'\"]+)") or meta.version_name

    manifest = project_root / "app" / "src" / "main" / "AndroidManifest.xml"
    manifest_text = _read_text(manifest)
    if manifest_text:
        match = re.search(
            r"<activity[^>]*android:name=\"(\.[\w.]+)\"[^>]*>(?:(?!</activity>).)*?LAUNCHER",
            manifest_text,
            re.S,
        )
        if match:
            meta.main_activity = match.group(1)
    return meta


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _grab(text: str, pattern: str) -> str | None:
    match = re.search(pattern, text)
    return match.group(1) if match else None


def _grab_int(text: str, pattern: str) -> int | None:
    value = _grab(text, pattern)
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- 工具链
@dataclass(slots=True)
class Toolchain:
    """一次部署所需的全部外部工具位置。"""

    project_root: Path
    java_home: Path | None = None
    java_exe: Path | None = None
    sdk_root: Path | None = None
    adb: Path | None = None
    build_tools: Path | None = None
    aapt2: Path | None = None
    gradlew: Path | None = None
    gradle_user_home: Path | None = None
    provenance: dict[str, str] = field(default_factory=dict)

    # -- 供子进程使用的环境变量 ---------------------------------------------
    def build_env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        path_parts: list[str] = []
        if self.java_home:
            env["JAVA_HOME"] = str(self.java_home)
            path_parts.append(str(self.java_home / "bin"))
        if self.sdk_root:
            env["ANDROID_HOME"] = str(self.sdk_root)
            env["ANDROID_SDK_ROOT"] = str(self.sdk_root)
            path_parts.append(str(self.sdk_root / "platform-tools"))
        if self.gradle_user_home:
            env["GRADLE_USER_HOME"] = str(self.gradle_user_home)
        if path_parts:
            env["PATH"] = os.pathsep.join(path_parts + [os.environ.get("PATH", "")])
        return env

    def adb_env(self) -> dict[str, str]:
        return self.build_env()


def discover(
    project_root: Path,
    *,
    overrides: Mapping[str, str | Path | None] | None = None,
    env: Mapping[str, str] | None = None,
) -> Toolchain:
    """按"显式参数 > 环境变量 > 项目配置 > 常见安装目录 > PATH"的顺序定位工具。"""
    env = dict(env if env is not None else os.environ)
    overrides = dict(overrides or {})
    chain = Toolchain(project_root=Path(project_root))
    local_props = _read_local_properties(chain.project_root)

    # ---- JDK
    java_home = _first_dir(
        [
            (overrides.get("java_home"), "命令行参数 --java-home"),
            (env.get("JAVA_HOME"), "环境变量 JAVA_HOME"),
        ]
        + [(path, f"扫描目录 {path.parent}") for path in _jdk_candidates(env)]
        + [(_jbr_path(), "Android Studio 自带 JBR")]
    )
    if java_home is None:
        java_on_path = which("java")
        if java_on_path:
            java_home = java_on_path.parent.parent
            chain.provenance["java"] = "PATH 中的 java"
    if java_home is not None:
        chain.java_home = java_home
        chain.java_exe = _first_file(
            [java_home / "bin" / "java.exe", java_home / "bin" / "java"]
        )
        chain.provenance.setdefault("java", "已定位")

    # ---- Android SDK
    sdk, sdk_source = _first_dir_with_source(
        [
            (overrides.get("sdk_root"), "命令行参数 --sdk-root"),
            (env.get("ANDROID_HOME"), "环境变量 ANDROID_HOME"),
            (env.get("ANDROID_SDK_ROOT"), "环境变量 ANDROID_SDK_ROOT"),
            (local_props.get("sdk.dir"), "local.properties 的 sdk.dir"),
        ]
        + [(path, f"扫描目录 {path}") for path in _sdk_candidates(env)]
    )
    if sdk is not None:
        chain.sdk_root = sdk
        chain.provenance["sdk"] = sdk_source
        chain.adb = _first_file([sdk / "platform-tools" / "adb.exe", sdk / "platform-tools" / "adb"])
        chain.build_tools = _latest_version_dir(sdk / "build-tools")
        if chain.build_tools:
            chain.aapt2 = _first_file([chain.build_tools / "aapt2.exe", chain.build_tools / "aapt2"])
    if chain.adb is None:
        adb_on_path = which("adb")
        if adb_on_path:
            chain.adb = adb_on_path
            chain.provenance["adb"] = "PATH 中的 adb"
    # 显式指定 / 环境变量覆盖（便于测试与便携版 adb）
    adb_override = overrides.get("adb") or env.get("LM_ADB")
    if adb_override:
        candidate = Path(str(adb_override))
        if candidate.is_file():
            chain.adb = candidate
            chain.provenance["adb"] = "显式指定"

    # ---- Gradle wrapper
    wrapper = project_root / ("gradlew.bat" if os.name == "nt" else "gradlew")
    if wrapper.is_file():
        chain.gradlew = wrapper
        chain.provenance["gradle"] = "项目自带 gradle wrapper"

    # ---- Gradle 缓存
    cache = overrides.get("gradle_user_home") or env.get("GRADLE_USER_HOME")
    if cache:
        chain.gradle_user_home = Path(cache)
    else:
        tool_cache = Path(_tool_root(env)) / "gradle-cache"
        if tool_cache.is_dir():
            chain.gradle_user_home = tool_cache
            chain.provenance["gradle_home"] = f"扫描目录 {tool_cache}"
    return chain


def _jdk_candidates(env: Mapping[str, str]) -> list[Path]:
    found: list[Path] = []
    for root in _tool_roots(env):
        jdk_dir = root / "jdk"
        if not jdk_dir.is_dir():
            continue
        for child in sorted(jdk_dir.iterdir(), reverse=True):
            if (child / "bin" / "java.exe").is_file() or (child / "bin" / "java").is_file():
                found.append(child)
    found.extend(_scan_program_jdks())
    return found


def _scan_program_jdks() -> list[Path]:
    found: list[Path] = []
    for base in (Path("C:/Program Files/Java"), Path("C:/Program Files/Eclipse Adoptium")):
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir(), reverse=True):
            if (child / "bin" / "java.exe").is_file():
                found.append(child)
    return found


def _sdk_candidates(env: Mapping[str, str]) -> list[Path]:
    found = [root / "sdk" for root in _tool_roots(env)]
    local_appdata = env.get("LOCALAPPDATA")
    if local_appdata:
        found.append(Path(local_appdata) / "Android" / "Sdk")
    found.append(Path("C:/Android/Sdk"))
    return found


def _tool_roots(env: Mapping[str, str]) -> list[Path]:
    raw = env.get("LM_TOOL_ROOTS", "")
    roots = [Path(item) for item in raw.split(os.pathsep) if item.strip()]
    if not roots:
        roots = [Path(item) for item in DEFAULT_TOOL_ROOTS]
    for key in ("ANDROID_DEV_HOME", "ANDROID_HOME"):
        value = env.get(key)
        if value and key == "ANDROID_DEV_HOME":
            roots.insert(0, Path(value))
    return roots


def _tool_root(env: Mapping[str, str]) -> Path:
    roots = _tool_roots(env)
    return roots[0] if roots else Path("D:/AndroidDev")


def _jbr_path() -> Path | None:
    for candidate in (
        Path("C:/Program Files/Android/Android Studio/jbr"),
        Path("C:/Program Files/Android/Android Studio1/jbr"),
    ):
        if (candidate / "bin" / "java.exe").is_file():
            return candidate
    return None


def _read_local_properties(project_root: Path) -> dict[str, str]:
    path = project_root / "local.properties"
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in _read_text(path).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def local_amap_key(project_root: Path) -> str:
    return _read_local_properties(project_root).get("AMAP_API_KEY", "")


def _first_dir(candidates: Sequence[tuple[object, str]]) -> Path | None:
    path, _ = _first_dir_with_source(candidates)
    return path


def _first_dir_with_source(candidates: Sequence[tuple[object, str]]) -> tuple[Path | None, str]:
    for value, source in candidates:
        if not value:
            continue
        path = Path(str(value).replace("\\", "/"))
        if path.is_dir():
            return path, source
    return None, "未找到"


def _first_file(candidates: Sequence[Path]) -> Path | None:
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _latest_version_dir(base: Path) -> Path | None:
    if not base.is_dir():
        return None
    best: tuple[tuple[int, ...], Path] | None = None
    for child in base.iterdir():
        if not child.is_dir():
            continue
        parts = re.findall(r"\d+", child.name)
        if not parts:
            continue
        key = tuple(int(part) for part in parts)
        if best is None or key > best[0]:
            best = (key, child)
    return best[1] if best else None


# --------------------------------------------------------------------------- 体检
@dataclass(slots=True)
class Check:
    """单个体检项。status 取 ok / warn / fail。"""

    check_id: str
    title: str
    status: str
    detail: str
    hint: str = ""

    @property
    def symbol(self) -> str:
        return {"ok": "✓", "warn": "!", "fail": "✗"}.get(self.status, "?")


@dataclass(slots=True)
class DoctorReport:
    toolchain: Toolchain
    app_meta: AppMeta
    checks: list[Check]
    java_version: str = ""
    adb_version: str = ""
    devices: list[str] = field(default_factory=list)

    @property
    def failures(self) -> list[Check]:
        return [check for check in self.checks if check.status == "fail"]

    @property
    def warnings(self) -> list[Check]:
        return [check for check in self.checks if check.status == "warn"]

    @property
    def ok(self) -> bool:
        return not self.failures

    def summary(self) -> str:
        return (
            f"{sum(1 for c in self.checks if c.status == 'ok')} 项通过，"
            f"{len(self.warnings)} 项警告，{len(self.failures)} 项失败"
        )


def run_doctor(toolchain: Toolchain, runner: Runner, app_meta: AppMeta | None = None) -> DoctorReport:
    meta = app_meta or parse_app_meta(toolchain.project_root)
    checks: list[Check] = []
    project = toolchain.project_root

    # 1. 项目结构
    missing = [
        name
        for name, path in (
            ("settings.gradle", project / "settings.gradle"),
            ("app/build.gradle", project / "app" / "build.gradle"),
            ("gradlew", toolchain.gradlew),
        )
        if path is None or not Path(path).is_file()
    ]
    checks.append(
        Check(
            "project",
            "项目结构",
            "fail" if missing else "ok",
            "缺少 " + "、".join(missing) if missing else f"已识别 {project}",
            "请确认在 LocationMocker 仓库根目录运行，或用 --project 指定路径。" if missing else "",
        )
    )

    # 2. JDK
    java_version = ""
    if toolchain.java_exe is None:
        checks.append(
            Check("java", "JDK 17+", "fail", "未找到 java",
                  "安装 JDK 17（Temurin 即可），或设置 JAVA_HOME，或加 --java-home。")
        )
    else:
        result = runner.run([toolchain.java_exe, "-version"], timeout=30)
        java_version = _parse_java_version(result.output)
        major = _major_version(java_version)
        if major is None:
            checks.append(Check("java", "JDK 17+", "warn", f"无法解析版本：{result.brief()}",
                                "确认 java -version 能正常运行。"))
        elif major < MIN_JDK:
            checks.append(Check("java", "JDK 17+", "fail", f"当前 JDK {java_version}，需要 {MIN_JDK}+",
                                "AGP 9 要求 JDK 17，请升级并设置 JAVA_HOME。"))
        else:
            checks.append(Check("java", "JDK 17+", "ok", f"JDK {java_version}（{toolchain.java_home}）"))

    # 3. Android SDK 与平台
    platform_dir = toolchain.sdk_root / f"platforms/android-{meta.compile_sdk}" if toolchain.sdk_root else None
    if toolchain.sdk_root is None:
        checks.append(
            Check("sdk", "Android SDK", "fail", "未找到 SDK 目录",
                  "安装 Android SDK，或设置 ANDROID_HOME，或写 local.properties 的 sdk.dir。")
        )
    elif platform_dir is None or not platform_dir.is_dir():
        checks.append(
            Check("sdk", "Android SDK", "fail",
                  f"SDK 中缺少 platforms/android-{meta.compile_sdk}",
                  f"在 SDK Manager 里安装 Android {meta.compile_sdk} (API {meta.compile_sdk}) 平台。")
        )
    else:
        checks.append(
            Check("sdk", "Android SDK", "ok",
                  f"{toolchain.sdk_root}（source: {toolchain.provenance.get('sdk', '未知')}）")
        )

    # 4. build-tools（用于读 APK 信息，缺失不影响构建）
    if toolchain.build_tools is None:
        checks.append(Check("build-tools", "build-tools", "warn", "未找到 build-tools",
                            "安装任意版本的 build-tools；缺失只会让 APK 元信息显示为空。"))
    else:
        checks.append(Check("build-tools", "build-tools", "ok", toolchain.build_tools.name))

    # 5. adb
    adb_version = ""
    if toolchain.adb is None:
        checks.append(Check("adb", "adb", "fail", "未找到 adb",
                            "安装 platform-tools（SDK 内自带），或把 platform-tools 加入 PATH。"))
    else:
        result = runner.run([toolchain.adb, "version"], timeout=30)
        adb_version = result.lines()[0] if result.lines() else ""
        checks.append(
            Check("adb", "adb", "ok" if result.ok else "warn",
                  adb_version or result.brief(),
                  "" if result.ok else "adb version 执行失败，请尝试替换 platform-tools。")
        )
        # 顺带启动 server 并列出设备
        devices_result = runner.run([toolchain.adb, "devices"], timeout=30)
        attached = _count_devices(devices_result.stdout)
        checks.append(
            Check("device", "已连接设备", "ok" if attached else "warn",
                  f"{attached} 台设备在线" if attached else "未检测到设备",
                  "用 USB 连接手机并在手机上允许 USB 调试。" if not attached else "")
        )

    # 6. gradle 缓存（决定首次构建是否要联网）
    wrapper_props = project / "gradle" / "wrapper" / "gradle-wrapper.properties"
    distribution = _parse_wrapper_distribution(wrapper_props)
    dists = toolchain.gradle_user_home / "wrapper" / "dists" if toolchain.gradle_user_home else None
    cached = bool(dists and dists.is_dir() and any(dists.iterdir()))
    checks.append(
        Check(
            "gradle-dist",
            "Gradle 发行版",
            "ok" if cached else "warn",
            f"{distribution or '未知版本'}，已缓存" if cached else
            f"{distribution or '未知版本'}，未缓存（首次构建需联网下载）",
            "" if cached else "断网环境下请提前跑一次构建，或配置 GRADLE_USER_HOME 指向已有缓存。",
        )
    )

    # 7. local.properties 的 sdk.dir 是否与实际 SDK 一致
    props = _read_local_properties(project)
    declared = props.get("sdk.dir")
    if declared and toolchain.sdk_root:
        declared_path = Path(declared.replace("\\", "/"))
        same = declared_path.resolve() == toolchain.sdk_root.resolve() if declared_path.exists() else False
        checks.append(
            Check("local-props", "local.properties", "ok" if same else "warn",
                  f"sdk.dir = {declared}" + ("" if same else f"，实际使用 {toolchain.sdk_root}"),
                  "" if same else "两者不一致时以 ANDROID_HOME / --sdk-root 为准，建议改成同一路径。")
        )

    # 8. 高德 Key
    key = local_amap_key(project)
    checks.append(
        Check("amap-key", "高德地图 Key", "ok" if key else "warn",
              "已配置" if key else "AMAP_API_KEY 为空",
              "" if key else "地图与地点搜索将不可用；不影响构建、安装和定位注入。")
    )

    # 9. 非 ASCII 路径（中文目录）
    ascii_path = str(project).isascii()
    checks.append(
        Check(
            "path",
            "项目路径",
            "ok" if ascii_path else "warn",
            str(project),
            "" if ascii_path else "路径含中文，构建时会自动追加 -Pandroid.overridePathCheck=true（已内置）。",
        )
    )

    # 10. 磁盘空间
    free_gb = _free_space_gb(project)
    checks.append(
        Check("disk", "磁盘空间", "ok" if free_gb >= 3 else "warn",
              f"{free_gb:.1f} GB 可用",
              "" if free_gb >= 3 else "构建与安装至少需要 3 GB 可用空间。")
    )

    return DoctorReport(toolchain, meta, checks, java_version, adb_version)


def _parse_java_version(output: str) -> str:
    match = re.search(r'version "([^"]+)"', output) or re.search(r"(\d+\.\d+\.\d+[+\w.]*)", output)
    return match.group(1) if match else ""


def _major_version(version: str) -> int | None:
    match = re.match(r"(\d+)", version)
    if not match:
        return None
    major = int(match.group(1))
    return 1 if major == 1 else major


def _count_devices(devices_output: str) -> int:
    count = 0
    for line in (devices_output or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            count += 1
    return count


def _parse_wrapper_distribution(props: Path) -> str:
    for line in _read_text(props).splitlines():
        if line.startswith("distributionUrl"):
            _, _, value = line.partition("=")
            name = value.strip().rsplit("/", 1)[-1]
            return name.replace(".zip", "")
    return ""


def _free_space_gb(path: Path) -> float:
    try:
        usage = shutil.disk_usage(str(path))
    except OSError:
        return 0.0
    return usage.free / (1024 ** 3)


def format_doctor(report: DoctorReport) -> str:
    """把体检结果排成等宽文本，CLI 与日志里都能直接看。"""
    lines = [f"项目：{report.toolchain.project_root}", f"应用：{report.app_meta.application_id} "
             f"v{report.app_meta.version_name}({report.app_meta.version_code}) "
             f"minSdk {report.app_meta.min_sdk} / targetSdk {report.app_meta.target_sdk}", ""]
    for check in report.checks:
        lines.append(f"  {check.symbol} {_pad(check.title, 14)} {check.detail}")
        if check.hint and check.status != "ok":
            lines.append(f"      ↳ {check.hint}")
    lines.append("")
    lines.append(f"结论：{'环境就绪' if report.ok else '环境不完整，请先修复 ✗ 项'}（{report.summary()}）")
    return "\n".join(lines)


def _pad(text: str, width: int) -> str:
    """按东亚字符宽度补空格，让中文标题也对齐。"""
    import unicodedata

    current = sum(2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in text)
    return text + " " * max(1, width - current)
