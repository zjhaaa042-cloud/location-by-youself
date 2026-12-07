"""测试公用工具：可编排的假 Runner。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from lmdeploy.shell import CommandResult, Runner

TESTS_DIR = Path(__file__).resolve().parent
DEPLOY_DIR = TESTS_DIR.parent
PROJECT_DIR = DEPLOY_DIR.parent
FAKE_ADB = TESTS_DIR / "fake_adb.cmd"


class RecordingRunner(Runner):
    """真实执行命令，但记录每次调用，便于断言 adb 收到了什么参数。"""

    def __init__(self, base_env=None) -> None:
        super().__init__(base_env)
        self.calls: list[list[str]] = []

    def run(self, argv, **kwargs):
        self.calls.append([str(item) for item in argv])
        return super().run(argv, **kwargs)

    def run_bytes(self, argv, **kwargs):
        self.calls.append([str(item) for item in argv])
        return super().run_bytes(argv, **kwargs)


class StubRunner:
    """按参数匹配返回预置结果，并记录所有调用。"""

    def __init__(self, handler=None) -> None:
        self.calls: list[list[str]] = []
        self.handler = handler or (lambda argv: CommandResult(argv, 0, "", ""))

    def run(self, argv, *, timeout=120.0, cwd=None, env=None, on_line=None, stdin_text=None):
        cmd = [str(item) for item in argv]
        self.calls.append(cmd)
        result = self.handler(cmd)
        if on_line and result.output:
            for line in result.output.splitlines():
                on_line(line)
        return result

    def run_bytes(self, argv, *, timeout=60.0, env=None):
        self.calls.append([str(item) for item in argv])
        return b""

    def find(self, needle: str) -> list[str] | None:
        for call in reversed(self.calls):
            if needle in " ".join(call):
                return call
        return None


def write_fake_state(path: Path, **overrides) -> Path:
    state = {
        "devices": [{"serial": "FAKE123456789", "state": "device", "model": "Pixel_7"}],
        "installed": False,
        "fail_install": "",
        "mock_state": "allow",
        "crash": "",
        "pid": "12345",
        "sdk": 34,
        "release": "14",
        "abi": "arm64-v8a",
        "version_code": 1,
    }
    state.update(overrides)
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return path


def run_module(module_args: list[str], *, env_extra: dict | None = None, cwd: Path | None = None):
    """在子进程里跑 ``python -m lmdeploy ...``，贴近真实使用方式。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(DEPLOY_DIR)
    env.setdefault("LM_TOOL_ROOTS", str(PROJECT_DIR))
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "lmdeploy", *module_args],
        cwd=str(cwd or DEPLOY_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
