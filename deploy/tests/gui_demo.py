"""GUI 手工演练脚本（不是单元测试）：用假 adb 走一遍"一键部署"，验证界面接线。

用法（PowerShell）：
    $env:LM_ADB = "D:\\...\\deploy\\tests\\fake_adb.cmd"
    $env:FAKE_ADB_STATE = "D:\\...\\deploy\\logs\\demo-state.json"
    python gui_demo.py

脚本会自动点一次「一键部署」，10 秒后截图并退出，用于人工检查界面状态。
"""
from __future__ import annotations

import json
import os
import sys
import tkinter as tk
from pathlib import Path

from lmdeploy.gui import DeployApp


def main() -> int:
    root = tk.Tk()
    app = DeployApp(root)
    app.report_dir = Path(__file__).resolve().parents[1] / "logs" / "demo-reports"
    root.after(2000, app.deploy_selected)
    root.after(30000, root.destroy)
    root.mainloop()
    return 0


if __name__ == "__main__":
    os.environ.setdefault("FAKE_ADB_STATE", str(Path(__file__).resolve().parents[1] / "logs" / "demo-state.json"))
    state = Path(os.environ["FAKE_ADB_STATE"])
    if not state.is_file():
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({
            "devices": [{"serial": "FAKE123456789", "state": "device", "model": "Pixel_7"}],
            "installed": False,
        }), encoding="utf-8")
    sys.exit(main())
