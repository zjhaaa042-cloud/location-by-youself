"""Tkinter 桌面端：设备列表 + 步骤进度 + 实时日志。

所有耗时操作都在后台线程里跑，界面只负责显示；跨线程通信一律走队列，
避免 Tk 在子线程里被调用导致卡死或崩溃。
"""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .adb import Adb
from .build import Builder
from .deployer import DeployOptions, Deployment, verify_devices
from .env import Toolchain, discover, parse_app_meta, run_doctor
from .shell import Runner, human_seconds

APP_TITLE = "LocationMocker · Windows → Android 部署控制台"
FONT = ("Microsoft YaHei UI", 10)
FONT_TITLE = ("Microsoft YaHei UI", 16, "bold")
FONT_SMALL = ("Microsoft YaHei UI", 9)

STATUS_TAGS = {
    "ok": ("ok", "成功"),
    "warn": ("warn", "注意"),
    "failed": ("failed", "失败"),
    "skipped": ("skipped", "跳过"),
    "running": ("running", "进行中"),
    "pending": ("pending", "等待"),
}


class DeployApp:
    def __init__(self, root: tk.Tk, project_root: Path | None = None) -> None:
        self.root = root
        _apply_tk_scaling(root)
        self.project_root = project_root or Path(__file__).resolve().parents[2]
        self.runner = Runner()
        self.toolchain: Toolchain = discover(self.project_root)
        self.app_meta = parse_app_meta(self.project_root)
        self.events: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self.worker: threading.Thread | None = None
        self.deployment: Deployment | None = None
        self.device_rows: dict[str, dict] = {}
        self.step_rows: dict[str, str] = {}
        self.report_dir = self.project_root / "deploy" / "reports"
        self.log_path = self.project_root / "deploy" / "logs" / "gui.log"

        self._build_styles()
        self._build_layout()
        self._update_env_summary()
        self.root.after(100, self._drain_events)
        self.root.after(300, lambda: self.refresh_devices(silent=True))

    # ------------------------------------------------------------------ 界面
    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Title.TLabel", font=FONT_TITLE)
        style.configure("Sub.TLabel", font=FONT_SMALL, foreground="#555555")
        style.configure("Treeview", font=FONT, rowheight=26)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Action.TButton", font=FONT)

    def _build_layout(self) -> None:
        self.root.title(APP_TITLE)
        self._fit_window()
        self.root.minsize(980, 640)
        self.root.option_add("*Font", FONT)

        container = ttk.Frame(self.root, padding=14)
        container.pack(fill="both", expand=True)

        header = ttk.Frame(container)
        header.pack(fill="x")
        ttk.Label(header, text="Windows → Android 部署", style="Title.TLabel").pack(side="left")

        subtitle = (
            f"目标应用：{self.app_meta.application_id} · v{self.app_meta.version_name}"
            f"（{self.app_meta.version_code}）· minSdk {self.app_meta.min_sdk}"
        )
        ttk.Label(container, text=subtitle, style="Sub.TLabel").pack(fill="x", pady=(2, 2))
        self.env_label = ttk.Label(container, text="", style="Sub.TLabel")
        self.env_label.pack(fill="x", pady=(0, 10))

        # 先占住底部，窗口再小也不会把按钮和状态栏挤没
        self.status_var = tk.StringVar(value="就绪")
        status = ttk.Frame(container)
        status.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(status, textvariable=self.status_var, style="Sub.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(status, mode="indeterminate", length=220)

        self._build_action_bar(container)

        body = ttk.PanedWindow(container, orient="horizontal")
        body.pack(fill="both", expand=True)

        body.add(self._build_device_panel(body), weight=0)
        body.add(self._build_work_panel(body), weight=1)

    def _fit_window(self) -> None:
        """把窗口放在屏幕可见范围内，避免小屏/125% 缩放下按钮被挤出屏幕。"""
        try:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
        except tk.TclError:
            screen_w, screen_h = 1280, 800
        width = max(1000, min(1300, screen_w - 160))
        height = max(660, min(860, screen_h - 120))
        left = max(16, (screen_w - width) // 2)
        top = max(16, (screen_h - height) // 4)
        self.root.geometry(f"{width}x{height}+{left}+{top}")

    def _build_device_panel(self, parent) -> ttk.Frame:
        frame = ttk.Frame(parent, padding=(0, 0, 12, 0), width=300)
        frame.pack_propagate(False)
        ttk.Label(frame, text="设备", font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")

        columns = ("model", "serial", "android", "state")
        self.device_tree = ttk.Treeview(frame, columns=columns, show="headings", height=10,
                                        selectmode="extended")
        headings = (("model", "型号", 92), ("serial", "序列号", 102),
                    ("android", "系统", 48), ("state", "状态", 48))
        for key, title, width in headings:
            self.device_tree.heading(key, text=title)
            self.device_tree.column(key, width=width, minwidth=40, anchor="w", stretch=key == "model")
        self.device_tree.pack(fill="both", expand=True, pady=(6, 8))
        self.device_tree.bind("<Double-1>", lambda _event: self.deploy_selected())

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="刷新设备", command=self.refresh_devices).pack(side="left")
        ttk.Button(buttons, text="无线连接", command=self.connect_wireless).pack(side="left", padx=6)

        second = ttk.Frame(frame)
        second.pack(fill="x", pady=(6, 0))
        ttk.Button(second, text="配对调试", command=self.pair_wireless).pack(side="left")
        ttk.Button(second, text="卸载应用", command=self.uninstall_selected).pack(side="left", padx=6)

        ttk.Label(
            frame,
            text="提示：双击设备可直接部署到该设备。",
            style="Sub.TLabel",
            wraplength=230,
            justify="left",
        ).pack(anchor="w", pady=(10, 0))
        return frame

    def _build_work_panel(self, parent) -> ttk.Frame:
        frame = ttk.Frame(parent)

        steps_box = ttk.LabelFrame(frame, text="部署步骤", padding=8)
        steps_box.pack(fill="both", expand=False)

        columns = ("step", "device", "status", "seconds", "message")
        self.step_tree = ttk.Treeview(steps_box, columns=columns, show="headings", height=9)
        for key, title, width in (("step", "步骤", 170), ("device", "设备", 130),
                                  ("status", "状态", 70), ("seconds", "耗时", 70),
                                  ("message", "说明", 420)):
            self.step_tree.heading(key, text=title)
            self.step_tree.column(key, width=width, anchor="w", stretch=key == "message")
        self.step_tree.pack(fill="both", expand=True)
        for status, (tag, _label) in STATUS_TAGS.items():
            color = {"ok": "#0f7b3f", "warn": "#9a6400", "failed": "#b3261e",
                     "skipped": "#777777", "running": "#0b57d0", "pending": "#444444"}[status]
            self.step_tree.tag_configure(tag, foreground=color)

        log_box = ttk.LabelFrame(frame, text="运行日志", padding=8)
        log_box.pack(fill="both", expand=True, pady=(10, 0))
        log_frame = ttk.Frame(log_box)
        log_frame.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(log_frame)
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(log_frame, wrap="word", height=14, state="disabled",
                                font=("Consolas", 9), yscrollcommand=scroll.set,
                                background="#fbfbfd", relief="flat")
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.log_text.yview)
        self.log_text.tag_configure("info", foreground="#333333")
        self.log_text.tag_configure("cmd", foreground="#0b57d0")
        self.log_text.tag_configure("ok", foreground="#0f7b3f")
        self.log_text.tag_configure("warn", foreground="#9a6400")
        self.log_text.tag_configure("error", foreground="#b3261e")
        self.log_text.tag_configure("dim", foreground="#777777")
        return frame

    def _build_action_bar(self, parent) -> None:
        bar = ttk.Frame(parent)
        bar.pack(side="bottom", fill="x", pady=(10, 0))

        self.buttons: list[ttk.Button] = []
        specs = [
            ("环境体检", self.run_doctor_task),
            ("构建 APK", self.build_only),
            ("一键部署", self.deploy_selected),
            ("仅验证", self.verify_selected),
            ("停止", self.stop_task),
            ("打开报告目录", self.open_reports),
            ("保存日志", self.save_log),
        ]
        for text, command in specs:
            button = ttk.Button(bar, text=text, command=command, style="Action.TButton")
            button.pack(side="left", padx=(0, 8))
            self.buttons.append(button)
        self.buttons[4].state(["disabled"])
        ttk.Button(bar, text="清空日志", command=self.clear_log).pack(side="right")

    # ------------------------------------------------------------------ 事件循环
    def _drain_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                payload = event[1] if len(event) > 1 else None
                if kind == "log":
                    tag = event[2] if len(event) > 2 else "info"
                    self.append_log(str(payload), tag)
                elif kind == "step":
                    self._apply_step(payload)  # type: ignore[arg-type]
                elif kind == "devices":
                    self._apply_devices(payload or [])  # type: ignore[arg-type]
                elif kind == "doctor":
                    self._apply_doctor(payload)
                elif kind == "done":
                    self._on_task_done(payload)
                elif kind == "error":
                    self.append_log(f"✗ {payload}", "error")
                    self.status_var.set("出现异常，详见日志")
                    self._set_busy(False)
        except queue.Empty:
            pass
        self.root.after(100, self._drain_events)

    def append_log(self, message: str, tag: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _set_busy(self, busy: bool, title: str = "") -> None:
        for index, button in enumerate(self.buttons):
            if index == 4:
                button.state(["!disabled"] if busy else ["disabled"])
            else:
                button.state(["disabled"] if busy else ["!disabled"])
        if busy:
            self.progress.pack(side="right")
            self.progress.start(12)
            self.status_var.set(title or "执行中…")
        else:
            self.progress.stop()
            self.progress.pack_forget()
            self.status_var.set("就绪")

    # ------------------------------------------------------------------ 任务框架
    def _start_task(self, title: str, target, *args) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("请稍候", "当前任务还没结束，可以先点「停止」。")
            return
        self._set_busy(True, title)
        self.append_log(f"▶ {title}", "cmd")

        def wrapper() -> None:
            try:
                target(*args)
            except Exception as exc:  # 兜底：任何异常都不让窗口静默卡死
                self.events.put(("error", f"{type(exc).__name__}: {exc}"))
            finally:
                self.events.put(("done", None))

        self.worker = threading.Thread(target=wrapper, daemon=True)
        self.worker.start()

    def _on_task_done(self, _payload) -> None:
        self._set_busy(False)
        self.deployment = None

    # ------------------------------------------------------------------ 设备
    def refresh_devices(self, silent: bool = False) -> None:
        def task() -> None:
            adb = self._adb()
            if adb is None:
                self.events.put(("log", "未找到 adb，请先执行「环境体检」查看原因。"))
                self.events.put(("devices", []))
                return
            adb.start_server()
            devices = adb.devices()
            rows = []
            for device in devices:
                info = adb.info(device.serial) if device.ready else None
                rows.append({
                    "serial": device.serial,
                    "model": device.model or device.serial,
                    "android": info.android_release if info else "",
                    "sdk": info.sdk if info else 0,
                    "state": "在线" if device.ready else device.state,
                    "ready": device.ready,
                })
            self.events.put(("devices", rows))

        if silent:
            threading.Thread(target=task, daemon=True).start()
        else:
            self._start_task("刷新设备", task)

    def _apply_devices(self, rows: list[dict]) -> None:
        for item in self.device_tree.get_children():
            self.device_tree.delete(item)
        self.device_rows = {}
        for row in rows:
            item = self.device_tree.insert(
                "", "end",
                values=(row["model"], row["serial"], row["android"], row["state"]),
            )
            self.device_rows[item] = row
        ready = [row for row in rows if row["ready"]]
        self.append_log(f"设备列表已更新：{len(ready)} 台在线", "ok" if ready else "warn")
        if not ready:
            self.append_log("未检测到设备：USB 连接后需在手机上点「允许 USB 调试」。", "warn")
        self._update_env_summary()

    def selected_serials(self) -> list[str]:
        items = self.device_tree.selection()
        if not items:
            return []
        return [self.device_rows[item]["serial"] for item in items if item in self.device_rows]

    def connect_wireless(self) -> None:
        address = simpledialog.askstring(
            "无线调试",
            "输入手机的 IP:端口（例如 192.168.1.23:5555）\n"
            "手机需开启开发者选项 → 无线调试，并与电脑处于同一 Wi-Fi。",
            parent=self.root,
        )
        if not address:
            return

        def task() -> None:
            adb = self._adb()
            if adb is None:
                self.events.put(("log", "未找到 adb。"))
                return
            outcome = adb.connect(address.strip())
            self.events.put(("log", outcome.message))
            if outcome.hint:
                self.events.put(("log", outcome.hint))
            self.events.put(("devices", []))
            self.refresh_devices(silent=True)

        self._start_task("连接无线设备", task)

    def pair_wireless(self) -> None:
        """Android 11+ 无线调试需要先配对；配对端口与连接端口不是同一个。"""
        address = simpledialog.askstring(
            "无线调试配对",
            "手机「使用配对码配对设备」弹窗里的 IP:端口（注意不是首页那个端口）",
            parent=self.root,
        )
        if not address:
            return
        code = simpledialog.askstring("无线调试配对", "手机显示的 6 位配对码", parent=self.root)
        if not code:
            return

        def task() -> None:
            adb = self._adb()
            if adb is None:
                self.events.put(("log", "未找到 adb。", "error"))
                return
            outcome = adb.pair(address.strip(), code.strip())
            self.events.put(("log", outcome.message, "ok" if outcome.ok else "error"))
            if outcome.hint:
                self.events.put(("log", outcome.hint, "dim"))
            if outcome.ok:
                self.events.put(("log", "配对完成：请点「无线连接」，填无线调试首页显示的 IP:端口。", "info"))

        self._start_task("配对无线调试", task)

    def uninstall_selected(self) -> None:
        serials = self.selected_serials()
        if not serials:
            messagebox.showinfo("未选择设备", "请先在左侧选择一台设备。")
            return
        if not messagebox.askyesno("确认卸载", f"从 {len(serials)} 台设备卸载 {self.app_meta.application_id}？"):
            return

        def task() -> None:
            adb = self._adb()
            if adb is None:
                return
            for serial in serials:
                outcome = adb.uninstall(serial, self.app_meta.application_id)
                self.events.put(("log", f"{serial}: {outcome.message}"))

        self._start_task("卸载应用", task)

    # ------------------------------------------------------------------ 体检
    def run_doctor_task(self) -> None:
        def task() -> None:
            report = run_doctor(self.toolchain, self.runner, self.app_meta)
            self.events.put(("doctor", report))
            for check in report.checks:
                self.events.put(("log", f"{check.symbol} {check.title}：{check.detail}",
                                 "ok" if check.status == "ok" else ("error" if check.status == "fail" else "warn")))
                if check.hint and check.status != "ok":
                    self.events.put(("log", f"    ↳ {check.hint}", "dim"))
            self.events.put(("log", report.summary(), "ok" if report.ok else "error"))

        self._start_task("环境体检", task)

    def _apply_doctor(self, report) -> None:
        self._update_env_summary(report=report)
        window = tk.Toplevel(self.root)
        window.title("环境体检")
        window.geometry("820x520")
        frame = ttk.Frame(window, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text=f"结论：{'环境就绪' if report.ok else '存在必须修复的问题'}（{report.summary()}）",
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        tree = ttk.Treeview(frame, columns=("title", "status", "detail", "hint"),
                            show="headings", height=14)
        for key, title, width in (("title", "检查项", 130), ("status", "状态", 60),
                                  ("detail", "结果", 260), ("hint", "建议", 330)):
            tree.heading(key, text=title)
            tree.column(key, width=width, anchor="w", stretch=key in ("detail", "hint"))
        for check in report.checks:
            tag = {"ok": "ok", "warn": "warn", "fail": "failed"}.get(check.status, "pending")
            tree.insert("", "end", values=(check.title, check.symbol, check.detail, check.hint), tags=(tag,))
        for tag, color in (("ok", "#0f7b3f"), ("warn", "#9a6400"), ("failed", "#b3261e")):
            tree.tag_configure(tag, foreground=color)
        tree.pack(fill="both", expand=True)
        ttk.Button(frame, text="关闭", command=window.destroy).pack(anchor="e", pady=(10, 0))

    def _update_env_summary(self, report=None) -> None:
        tc = self.toolchain
        parts = []
        if report is not None:
            parts.append(f"JDK {report.java_version or '?'}")
        elif tc.java_home:
            parts.append(f"JDK {tc.java_home.name}")
        parts.append(f"SDK {tc.sdk_root.name if tc.sdk_root else '未找到'}")
        parts.append("adb 就绪" if tc.adb else "adb 缺失")
        parts.append(f"设备 {len([r for r in self.device_rows.values() if r.get('ready')])}")
        self.env_label.configure(text=" · ".join(parts))

    # ------------------------------------------------------------------ 部署
    def build_only(self) -> None:
        def task() -> None:
            builder = Builder(
                self.toolchain,
                self.runner,
                on_line=lambda line: self.events.put(("log", line, "dim")),
            )
            result = builder.build(variant="debug")
            if result.ok and result.apk:
                self.events.put(("log", f"构建成功：{result.apk.summary()}", "ok"))
                self.events.put(("log", f"SHA-256：{result.apk.sha256}", "dim"))
            else:
                self.events.put(("log", result.summary(), "error"))
                for hint in result.hints:
                    self.events.put(("log", f"↳ {hint}", "warn"))
            if result.log_path:
                self.events.put(("log", f"构建日志：{result.log_path}", "dim"))

        self._start_task("构建 APK", task)

    def deploy_selected(self) -> None:
        serials = self.selected_serials()
        if not serials and self.device_rows:
            ready = [row["serial"] for row in self.device_rows.values() if row.get("ready")]
            if len(ready) == 1:
                serials = ready
            elif ready and not messagebox.askyesno(
                "部署到全部设备", f"未选择设备，是否部署到全部 {len(ready)} 台在线设备？"
            ):
                return

        self._clear_steps()
        options = DeployOptions(build=True, device_serials=serials, report_dir=self.report_dir)
        deployment = Deployment(
            self.toolchain,
            options,
            runner=self.runner,
            on_step=self._queue_step,
            on_log=lambda line: self.events.put(("log", line, "dim")),
        )
        self.deployment = deployment

        def task() -> None:
            result = deployment.run()
            if result.ok:
                self.events.put(("log", f"部署完成：{result.summary()}", "ok"))
            else:
                self.events.put(("log", f"部署失败：{result.summary()}", "error"))
            if result.markdown_report:
                self.events.put(("log", f"报告：{result.markdown_report}", "info"))

        self._start_task("一键部署", task)

    def verify_selected(self) -> None:
        serials = self.selected_serials()
        self._clear_steps()

        def task() -> None:
            results = verify_devices(self.toolchain, self.runner, serials or None)
            for result in results:
                self._queue_step(result)

        self._start_task("部署后验证", task)

    def stop_task(self) -> None:
        if self.deployment is not None:
            self.deployment.stop()
        self.append_log("已请求停止：当前步骤结束后不再继续。", "warn")

    # ------------------------------------------------------------------ 步骤表
    def _clear_steps(self) -> None:
        for item in self.step_tree.get_children():
            self.step_tree.delete(item)
        self.step_rows = {}

    def _queue_step(self, step) -> None:
        self.events.put(("step", {
            "id": step.step_id,
            "title": step.title,
            "device": step.device,
            "status": step.status,
            "seconds": step.seconds,
            "message": step.message,
            "hints": list(step.hints or []),
        }))

    def _apply_step(self, step: dict) -> None:
        key = f"{step['id']}::{step['device']}"
        tag, label = STATUS_TAGS.get(step["status"], ("pending", "?"))
        values = (
            step["title"],
            step["device"] or "-",
            label,
            human_seconds(step["seconds"]) if step["status"] not in ("running", "pending") else "",
            step["message"],
        )
        if key in self.step_rows:
            self.step_tree.item(self.step_rows[key], values=values, tags=(tag,))
        else:
            self.step_rows[key] = self.step_tree.insert("", "end", values=values, tags=(tag,))
        if step["status"] in ("ok", "warn", "failed"):
            prefix = {"ok": "✓", "warn": "!", "failed": "✗"}[step["status"]]
            if step["device"]:
                self.append_log(f"{prefix} [{step['device']}] {step['title']}：{step['message']}",
                                "ok" if step["status"] == "ok" else ("error" if step["status"] == "failed" else "warn"))
            else:
                self.append_log(f"{prefix} {step['title']}：{step['message']}",
                                "ok" if step["status"] == "ok" else ("error" if step["status"] == "failed" else "warn"))
            for hint in step.get("hints") or []:
                self.append_log(f"    ↳ {hint}", "dim")

    # ------------------------------------------------------------------ 杂项
    def _adb(self) -> Adb | None:
        if self.toolchain.adb is None:
            return None
        return Adb(self.toolchain.adb, self.runner, self.toolchain.adb_env())

    def open_reports(self) -> None:
        self.report_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.report_dir))  # type: ignore[attr-defined]

    def save_log(self) -> None:
        target = filedialog.asksaveasfilename(
            title="保存日志", defaultextension=".log",
            initialfile=f"deploy-{datetime.now():%Y%m%d-%H%M%S}.log",
        )
        if not target:
            return
        Path(target).write_text(self.log_text.get("1.0", "end"), encoding="utf-8")
        self.append_log(f"日志已保存到 {target}", "ok")


def _enable_dpi_awareness() -> None:
    """让 Tk 直接用物理像素，否则 125% 缩放下窗口会被系统放大、超出屏幕。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _apply_tk_scaling(root: tk.Tk) -> None:
    """按实际 DPI 调整 Tk 的磅值换算，避免字体相对窗口过小。"""
    try:
        dpi = root.winfo_fpixels("1i")
        if dpi > 0:
            root.tk.call("tk", "scaling", dpi / 72.0)
    except tk.TclError:
        pass


def main(project_root: Path | None = None) -> int:
    _enable_dpi_awareness()
    root = tk.Tk()
    DeployApp(root, project_root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
