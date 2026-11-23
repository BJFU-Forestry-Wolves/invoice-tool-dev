import json
import threading
import time
from sqlalchemy import update
from test_platform_api import platform, create, task
from platform_app.store import jobs
from platform_app.worker_progress import WorkerProgress


def test_native_inference_announced_before_lazy_work(tmp_path):
    from order_date.ocr_engine import PaddleOCREngine
    from task_progress import TaskProgress, progress_context
    events=[]
    class Pipeline:
        def predict_iter(self, path):
            assert events[-1]['stage']=='ocr_inference'
            assert events[-1]['actual_device']=='cpu'
            return iter(())
    manifest=tmp_path/'manifest.json';manifest.write_text('{"models":[]}')
    engine=PaddleOCREngine(tmp_path,manifest,1,pipeline_factory=Pipeline)
    with progress_context(TaskProgress(events.append)):
        assert engine.predict(tmp_path/'private-name.png')==()


def test_worker_heartbeat_advances_without_progress_and_stops(platform):
    # Earlier Tk tests can leave cyclic Variables awaiting collection. Collect
    # these on the main thread before starting a background database heartbeat.
    import gc
    gc.collect()
    client,store,settings=platform;wid=create(client)
    record=task(client,wid,0,'scan').json();identity=record['id']
    with store.transaction() as c:c.execute(update(jobs).where(jobs.c.id==identity).values(status='running'))
    with WorkerProgress(store,identity,interval=.02) as progress:
        progress({'stage':'ocr','current':2,'total':49})
        progress({'stage':'ocr_inference','actual_device':'cpu','current_file':'private-name','raw_ocr':'private-text'})
        first=store.task(identity)['progress']
        deadline=time.monotonic()+2
        while store.task(identity)['progress']['heartbeat_at']==first['heartbeat_at'] and time.monotonic()<deadline:
            threading.Event().wait(.01)
        latest=store.task(identity)['progress']
        assert latest['elapsed']>first['elapsed']
        assert latest['stage']=='ocr_inference' and latest['actual_device']=='cpu'
        assert latest['files_done']==2 and latest['files_total']==49
        assert 'private' not in json.dumps(latest)
    assert not progress.thread.is_alive()
    stopped=store.task(identity)['progress']
    threading.Event().wait(.05)
    assert store.task(identity)['progress']==stopped


def test_gpu_progress_keeps_counts_and_drops_private_failure_details():
    progress = WorkerProgress(None, "job")
    progress._write = lambda: None
    progress({'stage': 'ocr_device', 'device_id': 'gpu:0', 'actual_device': 'NVIDIA RTX 4060'})
    progress({'stage': 'ocr', 'current': 1, 'total': 2, 'cache_hits': 1, 'new_ocr': 0})
    assert progress.snapshot['gpu_name'] == 'NVIDIA RTX 4060'
    progress({'stage': 'ocr_retry', 'batch': 2, 'fallback_reason': 'private failure'})
    progress({'stage': 'ocr_fallback', 'actual_device': 'CPU'})
    progress({'stage': 'complete'})
    assert progress.snapshot == {
        'stage': 'complete', 'actual_device': 'CPU', 'gpu_fallback': True, 'gpu_batch': 2,
        'files_done': 1, 'files_total': 2, 'cache_hits': 1, 'new_ocr': 0,
    }


def test_native_exit_and_window_close_are_distinct_redacted_diagnostics(platform):
    from platform_app.errors import process_diagnostic
    client,store,settings=platform
    error=process_diagnostic(settings, -1073741819, {'stage':'ocr_inference','elapsed':12,'raw_ocr':'private'})
    assert error['code']=='WORKER_EXITED' and '0xC0000005' in error['message']
    saved=json.loads((settings.root/'logs'/('diagnostic-'+error['diagnostic_id']+'.json')).read_text())
    assert saved['exit_code']=='0xC0000005' and saved['stage']=='ocr_inference'
    assert 'private' not in json.dumps(saved)
    closed=process_diagnostic(settings,1,{},closing=True)
    assert closed['code']=='TASK_CLOSED' and closed['diagnostic_id']!=error['diagnostic_id']


def test_desktop_shutdown_closes_progress_stream_before_server_waits(platform,monkeypatch):
    from platform_app.tasks import Dispatcher
    client,store,settings=platform;wid=create(client)
    record=task(client,wid,0,'scan').json()
    closed=[]
    monkeypatch.setattr(Dispatcher,'close',lambda self:closed.append(True))
    assert client.post('/api/v1/desktop/shutdown').status_code==200
    assert closed==[True]
    assert client.get('/api/v1/tasks/'+record['id']+'/events').text==''
