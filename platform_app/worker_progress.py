"""Bounded, ticket-free worker liveness during long native OCR calls."""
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
                self.file_counts = {'files_done': event.get('current', 0), 'files_total': event['total']}
            allowed.update(self.file_counts)
            # Never persist arbitrary filenames, OCR text, or exception messages.
            device = event.get('actual_device')
            if device in ('CPU', 'cpu', 'gpu:0'):
                allowed['actual_device'] = device
            elif 'actual_device' in self.snapshot:
                allowed['actual_device'] = self.snapshot['actual_device']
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
