"""子进程调用的统一封装。

Windows 上最容易出问题的三件事是：编码、超时、以及 stderr 被当成异常。
这个模块把它们一次性处理掉：命令统一用 list 传参（不经过 shell，避免中文
路径被截断），输出按 UTF-8 解码（失败则替换），超时由看门狗线程强杀进程，
并且支持逐行回调，供 GUI 实时显示日志。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

LineSink = Callable[[str], None]


def decode_bytes(raw: bytes | str | None) -> str:
    """把子进程输出解码成文本；Windows 上 adb/gradle 混用编码时也不崩。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


@dataclass(slots=True)
class CommandResult:
    """一次命令执行的结果。"""

    argv: Sequence[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    seconds: float = 0.0
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def output(self) -> str:
        out = (self.stdout or "").strip()
        err = (self.stderr or "").strip()
        if out and err:
            return out + "\n" + err
        return out or err

    def lines(self) -> list[str]:
        return [line for line in self.output.splitlines() if line.strip()]

    def tail(self, count: int = 30) -> str:
        items = self.output.splitlines()
        return "\n".join(items[-count:])

    def brief(self) -> str:
        """失败时用来拼错误提示的一行摘要。"""
        text = self.output.strip()
        if not text:
            return f"退出码 {self.returncode}，无输出"
        first = text.splitlines()[0]
        return first if len(first) <= 200 else first[:200] + "…"


class Runner:
    """命令执行器；所有外部程序调用都走这里，便于测试时替换。"""

    def __init__(self, base_env: Mapping[str, str] | None = None) -> None:
        self.base_env = dict(base_env if base_env is not None else os.environ)

    def env_for(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        env = dict(self.base_env)
        for key, value in (extra or {}).items():
            if value is None:
                env.pop(key, None)
            else:
                env[str(key)] = str(value)
        return env

    def run(
        self,
        argv: Sequence[str | Path],
        *,
        timeout: float = 120.0,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        on_line: LineSink | None = None,
        stdin_text: str | None = None,
    ) -> CommandResult:
        """执行命令并返回结果；超时不会抛异常，而是标记 ``timed_out``。"""
        cmd = [str(item) for item in argv]
        started = time.monotonic()
        merged_env = self.env_for(env)
        workdir = str(cwd) if cwd else None

        if on_line is None:
            try:
                completed = subprocess.run(
                    cmd,
                    cwd=workdir,
                    env=merged_env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=timeout,
                    creationflags=CREATE_NO_WINDOW,
                )
            except FileNotFoundError as exc:
                return CommandResult(cmd, 127, "", f"找不到可执行文件：{exc}", time.monotonic() - started)
            except OSError as exc:
                return CommandResult(cmd, 126, "", f"无法执行：{exc}", time.monotonic() - started)
            except subprocess.TimeoutExpired as exc:
                return CommandResult(
                    cmd,
                    124,
                    decode_bytes(exc.stdout),
                    decode_bytes(exc.stderr),
                    time.monotonic() - started,
                    timed_out=True,
                )
            return CommandResult(
                cmd,
                completed.returncode,
                decode_bytes(completed.stdout),
                decode_bytes(completed.stderr),
                time.monotonic() - started,
            )

        return self._run_streaming(cmd, timeout, workdir, merged_env, on_line, stdin_text, started)

    def run_bytes(
        self,
        argv: Sequence[str | Path],
        *,
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> bytes:
        """执行命令并返回原始字节（截图这类二进制输出用）。"""
        cmd = [str(item) for item in argv]
        try:
            completed = subprocess.run(
                cmd,
                env=self.env_for(env),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            return b""
        return completed.stdout or b""

    # ------------------------------------------------------------------ 内部
    def _run_streaming(
        self,
        cmd: list[str],
        timeout: float,
        workdir: str | None,
        env: Mapping[str, str],
        on_line: LineSink,
        stdin_text: str | None,
        started: float,
    ) -> CommandResult:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=workdir,
                env=dict(env),
                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        except FileNotFoundError as exc:
            return CommandResult(cmd, 127, "", f"找不到可执行文件：{exc}", time.monotonic() - started)
        except OSError as exc:
            return CommandResult(cmd, 126, "", f"无法执行：{exc}", time.monotonic() - started)

        state = {"timed_out": False}

        def watchdog() -> None:
            if proc.poll() is not None:
                return
            state["timed_out"] = True
            try:
                proc.kill()
            except OSError:
                pass

        timer = threading.Timer(max(1.0, timeout), watchdog)
        timer.daemon = True
        timer.start()

        chunks: list[str] = []
        try:
            if stdin_text is not None and proc.stdin is not None:
                try:
                    proc.stdin.write(stdin_text.encode("utf-8"))
                    proc.stdin.close()
                except OSError:
                    pass
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, b""):
                text = decode_bytes(raw)
                chunks.append(text)
                for line in text.rstrip("\r\n").splitlines() or [""]:
                    on_line(line)
            code = proc.wait()
        finally:
            timer.cancel()
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except OSError:
                pass

        return CommandResult(
            cmd,
            124 if state["timed_out"] else code,
            "".join(chunks),
            "",
            time.monotonic() - started,
            timed_out=state["timed_out"],
        )


def which(name: str, extra_dirs: Sequence[str | Path] = ()) -> Path | None:
    """在 PATH 与额外目录里查找可执行文件。"""
    for directory in extra_dirs:
        base = Path(directory)
        for suffix in (".exe", ".bat", ".cmd", ""):
            candidate = base / f"{name}{suffix}"
            if candidate.is_file():
                return candidate
    found = shutil.which(name)
    return Path(found) if found else None


def human_seconds(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} 分 {rest} 秒"
