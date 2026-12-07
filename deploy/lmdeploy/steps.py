"""步骤模型：把部署拆成可观测、可中断、可复盘的步骤序列。"""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from typing import Callable, Sequence

StepStatus = str  # ok / warn / failed / skipped

STATUS_TEXT = {
    "ok": "成功",
    "warn": "注意",
    "failed": "失败",
    "skipped": "跳过",
    "running": "进行中",
    "pending": "等待",
}


@dataclass(slots=True)
class StepResult:
    step_id: str
    title: str
    status: StepStatus = "ok"
    message: str = ""
    seconds: float = 0.0
    hints: list[str] = field(default_factory=list)
    device: str = ""
    data: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "warn")

    @property
    def symbol(self) -> str:
        return {"ok": "✓", "warn": "!", "failed": "✗", "skipped": "–", "running": "…"}.get(self.status, "?")


@dataclass(slots=True)
class Step:
    """一个部署步骤。``fn`` 返回 StepResult；抛异常会被记成 failed。"""

    step_id: str
    title: str
    fn: Callable[[], StepResult]
    device: str = ""
    critical: bool = True


class Pipeline:
    """顺序执行步骤；关键步骤失败后其余步骤标记为跳过。"""

    def __init__(
        self,
        on_step: Callable[[StepResult], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self.on_step = on_step
        self.on_log = on_log
        self.stopped = False

    def log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)

    def emit(self, result: StepResult) -> None:
        if self.on_step:
            self.on_step(result)

    def stop(self) -> None:
        self.stopped = True

    def run(self, steps: Sequence[Step]) -> list[StepResult]:
        results: list[StepResult] = []
        halted = False
        for step in steps:
            if halted or self.stopped:
                skipped = StepResult(
                    step.step_id,
                    step.title,
                    "skipped",
                    "前序步骤失败或被中止，未执行",
                    device=step.device,
                )
                results.append(skipped)
                self.emit(skipped)
                continue

            running = StepResult(step.step_id, step.title, "running", device=step.device)
            self.emit(running)
            self.log(f"→ {step.title}")
            started = time.monotonic()
            try:
                result = step.fn()
            except Exception as exc:  # 任何未预期异常都转成步骤失败，界面不崩
                detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
                result = StepResult(step.step_id, step.title, "failed", detail, hints=[self._traceback_tail()])
            result.seconds = time.monotonic() - started
            if not result.device:
                result.device = step.device
            results.append(result)
            self.emit(result)
            if result.status == "failed" and step.critical:
                halted = True
        return results

    @staticmethod
    def _traceback_tail() -> str:
        text = traceback.format_exc(limit=4).strip()
        lines = [line for line in text.splitlines() if line.strip()]
        return lines[-1][:300] if lines else ""
