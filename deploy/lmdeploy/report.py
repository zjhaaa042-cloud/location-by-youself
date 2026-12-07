"""部署报告：一份给人看的 Markdown，一份给机器读的 JSON。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .steps import StepResult


@dataclass(slots=True)
class DeploymentReport:
    started: datetime
    finished: datetime
    toolchain: Any
    app_meta: Any
    doctor: Any = None
    build: Any = None
    apk: Any = None
    steps: list[StepResult] = field(default_factory=list)
    devices: list[Any] = field(default_factory=list)
    device_infos: dict = field(default_factory=dict)
    screenshots: dict = field(default_factory=dict)
    options: Any = None

    # ------------------------------------------------------------------ 结论
    @property
    def ok(self) -> bool:
        return bool(self.steps) and all(step.status in ("ok", "warn") for step in self.steps)

    @property
    def failed(self) -> list[StepResult]:
        return [step for step in self.steps if step.status == "failed"]

    @property
    def warnings(self) -> list[StepResult]:
        return [step for step in self.steps if step.status == "warn"]

    @property
    def seconds(self) -> float:
        return (self.finished - self.started).total_seconds()

    def headline(self) -> str:
        if self.ok:
            return f"部署成功（{len(self.devices)} 台设备，{self.seconds:.0f} 秒）"
        if self.failed:
            return f"部署失败：{self.failed[0].title}"
        return "部署未完成"


def write_report(report: DeploymentReport, report_dir: Path | None) -> tuple[Path, Path]:
    base = Path(report_dir) if report_dir else Path(report.toolchain.project_root) / "deploy" / "reports"
    base.mkdir(parents=True, exist_ok=True)
    stamp = report.started.strftime("%Y%m%d-%H%M%S")
    json_path = base / f"deploy-{stamp}.json"
    md_path = base / f"deploy-{stamp}.md"

    json_path.write_text(json.dumps(_to_dict(report), ensure_ascii=False, indent=2), encoding="utf-8")
    # Markdown 带 BOM：Windows 记事本 / PowerShell 5.1 默认按 ANSI 读，带 BOM 才不会乱码
    md_path.write_text(render_markdown(report), encoding="utf-8-sig")

    # 顺手维护 latest，早上验收直接打开这两个文件
    (base / "latest.json").write_bytes(json_path.read_bytes())
    (base / "latest.md").write_bytes(md_path.read_bytes())
    return json_path, md_path


def render_markdown(report: DeploymentReport) -> str:
    lines: list[str] = []
    lines.append(f"# 部署报告 · {report.started:%Y-%m-%d %H:%M:%S}")
    lines.append("")
    lines.append(f"**结论：{report.headline()}**")
    lines.append("")
    lines.append(f"- 开始：{report.started:%Y-%m-%d %H:%M:%S}")
    lines.append(f"- 结束：{report.finished:%Y-%m-%d %H:%M:%S}（用时 {report.seconds:.0f} 秒）")
    if report.doctor is not None:
        lines.append(f"- 环境：{report.doctor.summary()}")
    lines.append("")

    # 环境
    tc = report.toolchain
    lines.append("## 环境")
    lines.append("")
    lines.append("| 项目 | 值 |")
    lines.append("|---|---|")
    lines.append(f"| 项目根目录 | `{tc.project_root}` |")
    lines.append(f"| JDK | `{tc.java_home or '未找到'}` |")
    lines.append(f"| Android SDK | `{tc.sdk_root or '未找到'}` |")
    lines.append(f"| adb | `{tc.adb or '未找到'}` |")
    lines.append(f"| build-tools | `{tc.build_tools or '未找到'}` |")
    lines.append(f"| Gradle 缓存 | `{tc.gradle_user_home or '默认 ~/.gradle'}` |")
    lines.append("")

    # 产物
    if report.apk is not None:
        apk = report.apk
        lines.append("## 安装包")
        lines.append("")
        lines.append("| 字段 | 值 |")
        lines.append("|---|---|")
        lines.append(f"| 文件 | `{apk.path}` |")
        lines.append(f"| 大小 | {apk.size_mb:.1f} MB |")
        lines.append(f"| 包名 | `{apk.package or report.app_meta.application_id}` |")
        lines.append(f"| 版本 | {apk.version_name or '-'}（code {apk.version_code or '-'}） |")
        lines.append(f"| minSdk / targetSdk | {apk.min_sdk or '-'} / {apk.target_sdk or '-'} |")
        lines.append(f"| SHA-256 | `{apk.sha256}` |")
        lines.append("")

    # 设备
    if report.devices:
        lines.append("## 设备")
        lines.append("")
        lines.append("| 序列号 | 型号 | 系统 | API | 架构 | 结果 |")
        lines.append("|---|---|---|---|---|---|")
        for device in report.devices:
            info = report.device_infos.get(device.serial)
            outcome = "查看步骤明细" if report.failed else "成功"
            if report.failed:
                failed_devices = {step.device for step in report.failed if step.device}
                outcome = "失败" if (device.model or device.serial) in failed_devices else "成功"
            lines.append(
                f"| `{device.serial}` | {device.model or '-'} | "
                f"{info.android_release if info else '-'} | {info.sdk if info else '-'} | "
                f"{info.abi if info else '-'} | {outcome} |"
            )
        lines.append("")

    # 步骤
    lines.append("## 步骤明细")
    lines.append("")
    lines.append("| 步骤 | 设备 | 状态 | 耗时 | 说明 |")
    lines.append("|---|---|---|---|---|")
    for step in report.steps:
        mark = {"ok": "✅", "warn": "⚠️", "failed": "❌", "skipped": "⏭️"}.get(step.status, step.status)
        message = (step.message or "").replace("|", "\\|")
        lines.append(f"| {step.title} | {step.device or '-'} | {mark} | {step.seconds:.1f}s | {message} |")
    lines.append("")

    # 建议
    hints: list[str] = []
    for step in report.steps:
        hints.extend(step.hints or [])
    if hints:
        lines.append("## 建议与修复")
        lines.append("")
        for hint in _dedupe(hints):
            lines.append(f"- {hint}")
        lines.append("")

    # 复现
    lines.append("## 复现命令")
    lines.append("")
    lines.append("```powershell")
    lines.append("cd deploy")
    lines.append(".\\deploy.cmd doctor")
    lines.append(".\\deploy.cmd deploy")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def _to_dict(report: DeploymentReport) -> dict:
    tc = report.toolchain

    def rel(path: Any) -> str:
        return str(path) if path else ""

    data = {
        "schema": "lmdeploy/report/v1",
        "conclusion": "success" if report.ok else "failed",
        "headline": report.headline(),
        "started": report.started.isoformat(timespec="seconds"),
        "finished": report.finished.isoformat(timespec="seconds"),
        "duration_seconds": round(report.seconds, 1),
        "environment": {
            "project_root": str(tc.project_root),
            "java_home": rel(tc.java_home),
            "sdk_root": rel(tc.sdk_root),
            "adb": rel(tc.adb),
            "build_tools": rel(tc.build_tools),
            "gradle_user_home": rel(tc.gradle_user_home),
        },
        "app": {
            "application_id": report.app_meta.application_id,
            "version_name": report.app_meta.version_name,
            "version_code": report.app_meta.version_code,
            "min_sdk": report.app_meta.min_sdk,
            "target_sdk": report.app_meta.target_sdk,
            "main_activity": report.app_meta.main_activity,
        },
        "apk": _apk_dict(report.apk),
        "devices": [_device_dict(device, report.device_infos.get(device.serial)) for device in report.devices],
        "steps": [
            {
                "id": step.step_id,
                "title": step.title,
                "device": step.device,
                "status": step.status,
                "message": step.message,
                "seconds": round(step.seconds, 2),
                "hints": step.hints,
                "data": _json_safe(step.data),
            }
            for step in report.steps
        ],
        "screenshots": {serial: str(path) for serial, path in report.screenshots.items()},
        "doctor": {
            "ok": report.doctor.ok if report.doctor else None,
            "checks": [
                {"id": c.check_id, "title": c.title, "status": c.status, "detail": c.detail, "hint": c.hint}
                for c in (report.doctor.checks if report.doctor else [])
            ],
        },
    }
    return data


def _apk_dict(apk: Any) -> dict | None:
    if apk is None:
        return None
    return {
        "path": str(apk.path),
        "size_bytes": apk.size_bytes,
        "sha256": apk.sha256,
        "package": apk.package,
        "version_code": apk.version_code,
        "version_name": apk.version_name,
        "min_sdk": apk.min_sdk,
        "target_sdk": apk.target_sdk,
    }


def _device_dict(device: Any, info: Any) -> dict:
    return {
        "serial": device.serial,
        "model": device.model,
        "state": device.state,
        "android": info.android_release if info else "",
        "sdk": info.sdk if info else 0,
        "abi": info.abi if info else "",
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def step_asdict(step: StepResult) -> dict:
    return asdict(step)
