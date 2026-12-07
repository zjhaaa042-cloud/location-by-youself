"""批处理启动器：内容必须是纯 ASCII。

cmd.exe 按 OEM 代码页逐行解析 .cmd，文件里出现 UTF-8 中文会把整行解析成
错误命令（实测 `echo [错误] ...` 会变成 `'错误]' 不是内部或外部命令`），
所以中文提示一律放 Python 里打印，批处理只留英文。
"""
from __future__ import annotations

import unittest

from .support import DEPLOY_DIR, PROJECT_DIR


def batch_files() -> list:
    files = sorted(DEPLOY_DIR.glob("*.cmd"))
    files += sorted(DEPLOY_DIR.glob("tests/*.cmd"))
    root_launcher = PROJECT_DIR / "一键部署.cmd"
    if root_launcher.is_file():
        files.append(root_launcher)
    return files


class BatchLauncherTest(unittest.TestCase):
    def test_launchers_exist(self):
        names = {path.name for path in batch_files()}
        for expected in ("gui.cmd", "deploy.cmd", "run-tests.cmd", "一键部署.cmd"):
            self.assertIn(expected, names)

    def test_launchers_are_ascii_only(self):
        for path in batch_files():
            data = path.read_bytes()
            bad = [(index, byte) for index, byte in enumerate(data) if byte > 127]
            self.assertFalse(
                bad,
                f"{path.name} 含非 ASCII 字节（位置 {bad[:3]}）：cmd.exe 用 OEM 代码页解析会报错，"
                "请把中文提示移到 Python 里。",
            )

    def test_gui_launcher_sets_pythonpath(self):
        text = (DEPLOY_DIR / "gui.cmd").read_text(encoding="ascii")
        self.assertIn("lmdeploy.gui", text)
        self.assertIn("PYTHONPATH", text)


if __name__ == "__main__":
    unittest.main()
