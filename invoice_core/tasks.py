from collections.abc import Callable
from dataclasses import dataclass

from .errors import CoreError


@dataclass(frozen=True)
class TaskProgress:
    stage: str
    current: int
    total: int


@dataclass
class TaskContext:
    on_progress: Callable[[TaskProgress], None] | None = None
    cancelled: Callable[[], bool] | None = None

    def checkpoint(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise CoreError("CANCELLED", "Task cancelled")

    def report(self, stage: str, current: int, total: int) -> None:
        self.checkpoint()
        if self.on_progress is not None:
            self.on_progress(TaskProgress(stage=stage, current=current, total=total))

    __call__ = report
