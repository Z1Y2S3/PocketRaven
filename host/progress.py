"""Local, short-lived turn metadata. Never part of the synced message or model context."""

import threading
import time
from dataclasses import dataclass, field

from .voice import blocked


@dataclass
class _Turn:
    start: float
    stage: str = "正在排队"
    summary: str = ""
    end: float | None = None
    changed: float | None = None
    steps: list = field(default_factory=list)

    def transition(self, stage, now):
        if stage == self.stage:
            return
        duration = int((now - (self.changed or self.start)) * 1000)
        # Omit imperceptible setup phases, but always show retrieval or web use.
        if duration >= 100 or self.stage in ("正在检索本机资料", "正在联网搜索", "正在连接 Codex"):
            self.steps.append({"label": self.stage.removeprefix("正在"), "ms": duration})
            self.steps = self.steps[-12:]
        self.stage, self.changed = stage, now


class Progress:
    def __init__(self):
        self.turns = {}
        self.lock = threading.Lock()

    def start(self, id):
        with self.lock:
            # One FIFO worker and at most eight outstanding turns.
            if len(self.turns) >= 32:
                del self.turns[next(iter(self.turns))]
            self.turns[id] = _Turn(time.monotonic())

    def update(self, id, stage, summary=None):
        with self.lock:
            turn = self.turns.get(id)
            if turn and turn.end is None:
                turn.transition(stage, time.monotonic())
                if summary is not None:
                    turn.summary = "" if blocked(summary) else summary.strip()

    def finish(self, id, success):
        with self.lock:
            if turn := self.turns.get(id):
                turn.end = time.monotonic()
                turn.transition("已回答" if success else "回答失败", turn.end)
                if not success:
                    turn.summary = ""

    def discard(self, id):
        with self.lock:
            self.turns.pop(id, None)

    def read(self, id):
        with self.lock:
            turn = self.turns.get(id)
            if not turn:
                return None
            now = time.monotonic()
            if turn.end is not None and now - turn.end > 600:
                del self.turns[id]
                return None
            return {
                "stage": turn.stage,
                "elapsed_ms": int(((turn.end or now) - turn.start) * 1000),
                "summary": turn.summary,
                "steps": turn.steps.copy(),
            }
