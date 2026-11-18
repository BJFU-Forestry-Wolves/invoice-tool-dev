"""Thread-local progress channel shared by CLI callbacks and GUI workers."""
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4
from functools import wraps

_reporter = ContextVar("task_reporter", default=None)

LABELS = {"scan":"扫描文件", "verify":"校验原件", "model_init":"初始化OCR模型", "ocr":"缓存/OCR识别",
          "rules":"提取字段", "associate":"自动确定关联", "supplement":"补充发票字段", "plan":"生成整理计划",
          "copy":"复制附件", "excel":"生成报表", "save":"保存进度", "model_download":"下载模型", "model_done":"安装模型"}


LABELS["cache_clear"] = "清除 OCR 缓存"
LABELS["confirm_all"] = "批量确认识别结果"
LABELS.update(ocr_page="OCR 页面识别", ocr_file="OCR 文件完成", ocr_device="识别设备",
              ocr_retry="显存不足，减小批量重试", ocr_fallback="独显不可用，改用 CPU")


class TaskProgress:
    def __init__(self, callback, name="处理任务", stages=("verify","associate","supplement","plan","copy","excel","save")):
        self.callback, self.name, self.stages = callback, name, tuple(stages)
        self.task_id = uuid4().hex
        self.started = monotonic()
        self.percent = 0.0
        self.last_emit = 0.0
        self.last_stage = None
        self.completed_stages = set()

    def event(self, payload, deliver=True):
        data = dict(payload)
        stage = data.get("stage", "")
        current, total = data.get("current",0) or 0, data.get("total",0) or 0
        if total and stage in self.stages:
            portion = min(1, max(0, current/total))
            index=self.stages.index(stage)
            # Workflows save checkpoints mid-task. They are real stages, but
            # cannot make the final progress reach 100 before copy/report work.
            final_save = stage!="save" or all(s in self.completed_stages for s in self.stages[:index])
            if final_save:
                self.percent = max(self.percent, min(99.9,(index+portion)/max(1,len(self.stages))*100))
            if portion==1:
                self.completed_stages.add(stage)
        now = monotonic()
        important = any(key in data for key in ("cache_hits", "new_ocr", "actual_device", "fallback_reason",
                                                "page", "inference_seconds", "initialization_seconds"))
        if deliver and not important and stage == self.last_stage and total and 0 < current < total and now-self.last_emit < .08:
            return
        self.last_emit, self.last_stage = now, stage
        data.update(task_id=self.task_id, task_name=self.name, overall=self.percent,
                    elapsed=now-self.started, indeterminate=not bool(total))
        if deliver:
            self.callback(data)
        return data

    def finish(self, failed=False):
        self.callback(dict(task_id=self.task_id,task_name=self.name,stage="failed" if failed else "complete",
                           overall=self.percent if failed else 100, elapsed=monotonic()-self.started,
                           current=0,total=0,finished=True,failed=failed,indeterminate=False))


@contextmanager
def progress_context(reporter):
    token = _reporter.set(reporter)
    try:
        yield
    finally:
        _reporter.reset(token)


def emit_progress(stage, current=0, total=0, current_file="", callback=None, **extra):
    data = dict(stage=stage,current=current,total=total,current_file=str(current_file),**extra)
    reporter = _reporter.get()
    if reporter:
        reporter.event(data)
    elif callback:
        callback(data)


def gui_task_context(function):
    @wraps(function)
    def run(self,*args,**kwargs):
        from order_date.ocr_runtime import device_context
        reporter=getattr(self,"active_progress",None)
        if reporter:
            with progress_context(reporter), device_context(getattr(self, "task_device", "auto")):
                return function(self,*args,**kwargs)
        return function(self,*args,**kwargs)
    return run
