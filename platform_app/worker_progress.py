"""Bounded, ticket-free worker liveness during long native OCR calls."""
import re
import threading
import time
from sqlalchemy import update
from .store import jobs


class WorkerProgress:
    def __init__(self, store, job_id, interval=2):
        self.store, self.job_id, self.interval = store, job_id, interval
        self.started = self.stage_started = time.monotonic()
        self.snapshot = {}
        self.file_counts = {}
        self.page_count, self.page_seconds = 0, 0.0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, name="ocr-heartbeat", daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __call__(self, event):
        with self.lock:
            if event.get('stage') != self.snapshot.get('stage'):
                self.stage_started = time.monotonic()
            allowed = {k: event[k] for k in ('stage', 'current', 'total', 'overall', 'elapsed', 'indeterminate') if k in event}
            if event.get('stage') == 'ocr' and event.get('total'):
                self.file_counts.update(files_done=event.get('current', 0), files_total=event['total'])
            for key in ('cache_hits', 'new_ocr', 'ocr_failures'):
                if key in event:
                    self.file_counts[key] = event[key]
            allowed.update(self.file_counts)
            seconds = event.get('page_seconds')
            if isinstance(seconds, (int,float)) and 0 < seconds < 3600:
                self.page_seconds += seconds
                self.page_count += 1
            if self.page_count:
                allowed['avg_page_seconds'] = self.page_seconds / self.page_count
            if event.get('stage') == 'ocr_fallback' or self.snapshot.get('gpu_fallback'):
                allowed['gpu_fallback'] = True
            if event.get('stage') == 'ocr_retry' and event.get('batch') in (1, 2):
                allowed['gpu_batch'] = event['batch']
            elif 'gpu_batch' in self.snapshot:
                allowed['gpu_batch'] = self.snapshot['gpu_batch']
            if event.get('gpu_code') in ('GPU_PROCESS','GPU_MISSING','GPU_MEMORY','GPU_SELFTEST'):
                allowed['gpu_code'] = event['gpu_code']
            elif 'gpu_code' in self.snapshot:
                allowed['gpu_code'] = self.snapshot['gpu_code']
            if event.get('requested_device') in ('auto','cpu','gpu:0'):
                allowed['requested_device'] = event['requested_device']
            elif 'requested_device' in self.snapshot:
                allowed['requested_device'] = self.snapshot['requested_device']
            # Never persist arbitrary filenames, OCR text, or exception messages.
            device = event.get('actual_device')
            if event.get('device_id') == 'gpu:0':
                allowed['actual_device'] = 'gpu:0'
                if isinstance(device, str) and re.fullmatch(r'(?:NVIDIA|AMD|Intel|Radeon)[A-Za-z0-9 .()+/-]{1,80}', device):
                    allowed['gpu_name'] = device
            elif device in ('CPU', 'cpu', 'gpu:0'):
                allowed['actual_device'] = device
            elif 'actual_device' in self.snapshot:
                for key in ('actual_device', 'gpu_name'):
                    if key in self.snapshot:
                        allowed[key] = self.snapshot[key]
            self.snapshot = allowed
            self._write()

    def _write(self):
        if not self.snapshot:
            return
        data = dict(self.snapshot, elapsed=time.monotonic()-self.started,
                    stage_elapsed=time.monotonic()-self.stage_started, heartbeat_at=time.time())
        with self.store.transaction() as connection:
            connection.execute(update(jobs).where(jobs.c.id == self.job_id, jobs.c.status == 'running').values(progress=data))

    def _heartbeat(self):
        while not self.stop.wait(self.interval):
            try:
                with self.lock:
                    self._write()
            except Exception:
                # A transient database failure must not abort native inference.
                continue

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
