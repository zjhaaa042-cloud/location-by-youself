"""命令行入口：python -m lmdeploy <doctor|build|devices|deploy|verify|uninstall>。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .adb import Adb
from .build import Builder
from .deployer import DeployOptions, Deployment, verify_devices
from .env import Toolchain, discover, format_doctor, parse_app_meta, run_doctor
from .shell import Runner, human_seconds


def _default_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _setup_console() -> None:
    """控制台中文与符号的处理。

    批处理启动器会先 ``chcp 65001``；这里若发现仍是 GBK 控制台，就只放宽
    errors（避免 ✓/↳ 之类字符抛 UnicodeEncodeError），中文照常按 GBK 输出。
    """
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "")
    for stream in (sys.stdout, sys.stderr):
        try:
            if encoding in ("utf8", "utf8mb4", ""):
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lmdeploy",
        description="Windows → Android 一键部署工具（构建 APK / 安装 / 授权 / 模拟位置 / 验证）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python -m lmdeploy doctor            检查 JDK / SDK / adb / 设备\n"
            "  python -m lmdeploy deploy            一键构建并部署到全部在线设备\n"
            "  python -m lmdeploy deploy --skip-build --device R58M12345AB\n"
            "  python -m lmdeploy deploy --apk D:/app-debug.apk --json\n"
        ),
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", type=Path, default=None, help="项目根目录（默认自动推断）")
    common.add_argument("--java-home", default=None, help="JDK 目录（默认读 JAVA_HOME 或自动扫描）")
    common.add_argument("--sdk-root", default=None, help="Android SDK 目录")
    common.add_argument("--adb", default=None, help="adb 可执行文件路径（默认自动查找）")
    common.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    common.add_argument("-v", "--verbose", action="store_true", help="显示完整命令输出")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", parents=[common], help="环境体检")

    build_cmd = sub.add_parser("build", parents=[common], help="只构建 APK")
    build_cmd.add_argument("--variant", default="debug", choices=["debug", "release"])
    build_cmd.add_argument("--clean", action="store_true", help="先执行 :app:clean")
    build_cmd.add_argument("--timeout", type=float, default=2700.0)

    sub.add_parser("devices", parents=[common], help="列出设备")

    connect = sub.add_parser("connect", parents=[common], help="连接无线调试设备，如 192.168.1.5:5555")
    connect.add_argument("address")
    connect.add_argument("--disconnect", action="store_true")

    pair = sub.add_parser("pair", parents=[common], help="无线调试配对（Android 11+，先用手机上的配对码）")
    pair.add_argument("address", help="手机「使用配对码配对设备」里显示的 IP:端口")
    pair.add_argument("code", help="6 位配对码")

    deploy = sub.add_parser("deploy", parents=[common], help="一键部署")
    deploy.add_argument("--apk", type=Path, default=None, help="直接使用已有 APK，跳过构建")
    deploy.add_argument("--skip-build", action="store_true", help="复用上次构建产物")
    deploy.add_argument("--variant", default="debug", choices=["debug", "release"])
    deploy.add_argument("--device", action="append", default=[], metavar="SERIAL", help="指定设备（可重复）")
    deploy.add_argument("--all", action="store_true", help="部署到全部在线设备（默认行为）")
    deploy.add_argument("--no-launch", action="store_true", help="部署后不自动打开应用")
    deploy.add_argument("--no-verify", action="store_true", help="跳过部署后验证")
    deploy.add_argument("--uninstall-first", action="store_true", help="先卸载旧版本再安装")
    deploy.add_argument("--report-dir", type=Path, default=None)
    deploy.add_argument("--timeout", type=float, default=2700.0, help="构建超时（秒）")
    deploy.add_argument("--reinstall", action="store_true", help="即使设备上已是同一构建也强制重装")

    uninstall = sub.add_parser("uninstall", parents=[common], help="从设备卸载应用")
    uninstall.add_argument("--device", action="append", default=[], metavar="SERIAL")

    verify = sub.add_parser("verify", parents=[common], help="只做部署后验证（进程/崩溃/截图）")
    verify.add_argument("--device", action="append", default=[], metavar="SERIAL")

    return parser


def make_toolchain(args: argparse.Namespace) -> Toolchain:
    project = Path(args.project) if args.project else _default_project_root()
    return discover(
        project,
        overrides={"java_home": args.java_home, "sdk_root": args.sdk_root, "adb": args.adb},
    )


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = build_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if not raw_args:
        parser.print_help()
        return 0
    args = parser.parse_args(raw_args)
    toolchain = make_toolchain(args)
    runner = Runner()

    if args.command == "doctor":
        return _cmd_doctor(toolchain, runner, args)
    if args.command == "build":
        return _cmd_build(toolchain, runner, args)
    if args.command == "devices":
        return _cmd_devices(toolchain, runner, args)
    if args.command == "connect":
        return _cmd_connect(toolchain, runner, args)
    if args.command == "pair":
        return _cmd_pair(toolchain, runner, args)
    if args.command == "deploy":
        return _cmd_deploy(toolchain, runner, args)
    if args.command == "uninstall":
        return _cmd_uninstall(toolchain, runner, args)
    if args.command == "verify":
        return _cmd_verify(toolchain, runner, args)
    raise SystemExit(f"未知命令：{args.command}")


# --------------------------------------------------------------------------- 子命令
def _cmd_doctor(toolchain: Toolchain, runner: Runner, args) -> int:
    meta = parse_app_meta(toolchain.project_root)
    report = run_doctor(toolchain, runner, meta)
    if args.json:
        payload = {
            "ok": report.ok,
            "summary": report.summary(),
            "app": {"application_id": meta.application_id, "version_name": meta.version_name,
                    "version_code": meta.version_code, "min_sdk": meta.min_sdk, "target_sdk": meta.target_sdk},
            "checks": [
                {"id": c.check_id, "title": c.title, "status": c.status, "detail": c.detail, "hint": c.hint}
                for c in report.checks
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_doctor(report))
    return 0 if report.ok else 1


def _cmd_build(toolchain: Toolchain, runner: Runner, args) -> int:
    builder = Builder(toolchain, runner, on_line=None if args.json else _printer(args.verbose))
    result = builder.build(variant=args.variant, clean=args.clean, timeout=args.timeout)
    if args.json:
        print(json.dumps({
            "ok": result.ok,
            "seconds": round(result.seconds, 1),
            "apk": str(result.apk.path) if result.apk else None,
            "size_bytes": result.apk.size_bytes if result.apk else 0,
            "sha256": result.apk.sha256 if result.apk else "",
            "log": str(result.log_path) if result.log_path else "",
            "hints": result.hints,
        }, ensure_ascii=False, indent=2))
    else:
        print(result.summary())
        if result.apk:
            print(f"  包名：{result.apk.package or '-'}   版本：{result.apk.version_name or '-'}"
                  f"（{result.apk.version_code or '-'}）")
            print(f"  SHA-256：{result.apk.sha256}")
        for hint in result.hints:
            print(f"  ↳ {hint}")
        if result.log_path:
            print(f"  日志：{result.log_path}")
    return 0 if result.ok else 1


def _cmd_devices(toolchain: Toolchain, runner: Runner, args) -> int:
    if toolchain.adb is None:
        print("未找到 adb，请先运行 doctor 查看环境问题。")
        return 1
    adb = Adb(toolchain.adb, runner, toolchain.adb_env())
    adb.start_server()
    devices = adb.devices()
    if args.json:
        payload = []
        for device in devices:
            info = adb.info(device.serial) if device.ready else None
            payload.append({
                "serial": device.serial, "state": device.state, "model": device.model,
                "android": info.android_release if info else "", "sdk": info.sdk if info else 0,
                "abi": info.abi if info else "",
            })
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if not devices:
        print("没有检测到设备。")
        print("  1) USB：手机开启开发者选项 + USB 调试，插线后手机上点「允许」。")
        print("  2) 无线：手机与电脑同一 Wi-Fi，打开「无线调试」，执行 deploy.cmd connect IP:端口。")
        return 1
    print(f"共 {len(devices)} 台设备：")
    for device in devices:
        if device.ready:
            info = adb.info(device.serial)
            print(f"  ✓ {device.serial}  {info.pretty}")
        else:
            print(f"  ! {device.serial}  状态：{device.state}")
    return 0


def _cmd_connect(toolchain: Toolchain, runner: Runner, args) -> int:
    if toolchain.adb is None:
        print("未找到 adb。")
        return 1
    adb = Adb(toolchain.adb, runner, toolchain.adb_env())
    if args.disconnect:
        adb.disconnect(args.address)
        print(f"已断开 {args.address}")
        return 0
    outcome = adb.connect(args.address)
    print(outcome.message)
    if not outcome.ok and outcome.hint:
        print(f"  ↳ {outcome.hint}")
    return 0 if outcome.ok else 1


def _cmd_pair(toolchain: Toolchain, runner: Runner, args) -> int:
    if toolchain.adb is None:
        print("未找到 adb。")
        return 1
    adb = Adb(toolchain.adb, runner, toolchain.adb_env())
    outcome = adb.pair(args.address, args.code)
    print(outcome.message)
    if not outcome.ok and outcome.hint:
        print(f"  ↳ {outcome.hint}")
    return 0 if outcome.ok else 1


def _cmd_deploy(toolchain: Toolchain, runner: Runner, args) -> int:
    options = DeployOptions(
        apk=args.apk,
        build=not args.skip_build and args.apk is None,
        variant=args.variant,
        launch=not args.no_launch,
        verify=not args.no_verify,
        uninstall_first=args.uninstall_first,
        reinstall=args.reinstall,
        device_serials=list(args.device),
        build_timeout=args.timeout,
        report_dir=args.report_dir,
    )

    def on_step(step) -> None:
        if step.status == "running":
            return
        symbol = {"ok": "✓", "warn": "!", "failed": "✗", "skipped": "–"}.get(step.status, "?")
        device = f"[{step.device}] " if step.device else ""
        print(f"  {symbol} {device}{step.title}  ({human_seconds(step.seconds)})  {step.message}")
        for hint in step.hints or []:
            print(f"      ↳ {hint}")

    def on_log(line: str) -> None:
        if args.verbose:
            print(f"    {line}")

    quiet = bool(args.json)
    if not quiet:
        print(f"项目：{toolchain.project_root}")
    deployment = Deployment(
        toolchain,
        options,
        runner=runner,
        on_step=None if quiet else on_step,
        on_log=None if quiet else on_log,
    )
    result = deployment.run()

    if not quiet:
        print("")
    if args.json:
        print(json.dumps({
            "ok": result.ok,
            "summary": result.summary(),
            "seconds": round(result.seconds, 1),
            "apk": str(result.apk.path) if result.apk else None,
            "sha256": result.apk.sha256 if result.apk else "",
            "devices": [device.serial for device in result.devices],
            "steps": [
                {"id": s.step_id, "title": s.title, "device": s.device, "status": s.status,
                 "message": s.message, "seconds": round(s.seconds, 2)}
                for s in result.steps
            ],
            "report": str(result.markdown_report or ""),
        }, ensure_ascii=False, indent=2))
    else:
        print(result.summary())
        if result.markdown_report:
            print(f"报告：{result.markdown_report}")
        if result.screenshots:
            for serial, path in result.screenshots.items():
                print(f"截图：{serial} → {path}")
    return 0 if result.ok else 1


def _cmd_uninstall(toolchain: Toolchain, runner: Runner, args) -> int:
    if toolchain.adb is None:
        print("未找到 adb。")
        return 1
    adb = Adb(toolchain.adb, runner, toolchain.adb_env())
    meta = parse_app_meta(toolchain.project_root)
    serials = list(args.device) or [device.serial for device in adb.devices() if device.ready]
    if not serials:
        print("没有检测到设备。")
        return 1
    failed = 0
    for serial in serials:
        outcome = adb.uninstall(serial, meta.application_id)
        print(f"  {'✓' if outcome.ok else '✗'} {serial}: {outcome.message}")
        failed += 0 if outcome.ok else 1
    return 0 if failed == 0 else 1


def _cmd_verify(toolchain: Toolchain, runner: Runner, args) -> int:
    results = verify_devices(toolchain, runner, list(args.device) or None)
    failed = 0
    for result in results:
        symbol = "✓" if result.ok else "✗"
        print(f"  {symbol} {result.device or '设备'}：{result.message}")
        for hint in result.hints:
            print(f"     ↳ {hint}")
        failed += 0 if result.ok else 1
    return 0 if failed == 0 else 1


def _printer(verbose: bool):
    if verbose:
        return lambda line: print(f"    {line}")
    return None


if __name__ == "__main__":
    sys.exit(main())
