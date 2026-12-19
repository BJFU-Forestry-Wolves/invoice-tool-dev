from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import secrets

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import select, update

from platform_app.api import create_app
from platform_app.config import Settings
from platform_app.store import Store, workspaces, jobs, Conflict
from platform_app.tasks import enqueue, execute, Dispatcher
from standalone.models import Document, Workspace
from order_date.hashing import sha256_path


@pytest.fixture
def platform(tmp_path, monkeypatch):
    root=tmp_path/'runtime'
    settings=Settings(root,f"sqlite:///{tmp_path/'platform.sqlite3'}",token=secrets.token_hex(32))
    monkeypatch.setenv('INVOICE_DATA_ROOT',str(root))
    monkeypatch.setenv('INVOICE_DATABASE_URL',settings.database)
    monkeypatch.setenv('INVOICE_MODE','desktop')
    monkeypatch.setenv('INVOICE_DESKTOP_TOKEN',settings.token)
    monkeypatch.setenv('LOCALAPPDATA',str(root/'settings'))
    monkeypatch.setenv('INVOICE_MODELS_DIR',str(root/'models'))
    app=create_app(settings,dispatch=False)
    with TestClient(app,headers={'Authorization':'Bearer '+settings.token}) as client:
        yield client,app.state.store,settings


def create(client):
    response=client.post('/api/v1/workspaces',json={'name':'Synthetic acceptance'})
    assert response.status_code==201,response.text
    return response.json()['id']


def image_bytes():
    output=BytesIO();Image.new('RGB',(100,200),'white').save(output,format='PNG');return output.getvalue()


def import_document(client,store,settings,wid):
    assert client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'0'},files=[('files',('synthetic.png',image_bytes(),'image/png'))]).status_code==200
    path=settings.root/'workspaces'/wid/'input/synthetic.png'
    with store.transaction() as c:
        row=store.workspace(c,wid,'desktop')
        workspace=Workspace.from_payload(row['payload'])
        document=Document('F-test',sha256_path(path),[str(path)],'invoice',detected={'invoice_amount':'20.00','invoice_date':'2026-11-18','items':['Synthetic']})
        workspace.documents.append(document)
        c.execute(update(workspaces).where(workspaces.c.id==wid).values(payload=workspace.payload()))
    return document


def task(client,wid,revision,operation,args=None,key='request-1'):
    return client.post(f'/api/v1/workspaces/{wid}/tasks',json={'revision':revision,'operation':operation,'args':args or {},'request_key':key})


def test_auth_origin_and_runtime_isolation(platform,tmp_path):
    client,store,settings=platform
    assert client.get('/api/v1/workspaces',headers={'Authorization':'bad'}).status_code==401
    assert client.post('/api/v1/workspaces',json={},headers={'Origin':'https://untrusted.invalid'}).status_code==403
    wid=create(client)
    # Desktop deliberately exposes its independent input directory; server responses do not.
    assert client.get(f'/api/v1/workspaces/{wid}').json()['input_root'].startswith(str(settings.root))
    assert settings.root.is_dir()


@pytest.mark.parametrize('name',['../escape.png','/escape.png','sub/../../escape.png','sub/./escape.png'])
def test_upload_path_traversal(platform,name):
    client,_,_=platform;wid=create(client)
    response=client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'0'},files=[('files',(name,image_bytes(),'image/png'))])
    assert response.status_code==400,response.text


def test_storage_rejects_windows_absolute_paths():
    from platform_app.storage import safe_name
    with pytest.raises(ValueError):safe_name('C:\\escape.png')


def test_source_download_and_local_relocation_preserve_original(platform,tmp_path):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    endpoint=f'/api/v1/workspaces/{wid}/documents/{document.file_id}'
    assert client.get(endpoint+'/original').content==image_bytes()
    path=client.get(endpoint+'/desktop-path').json()['path']
    source=tmp_path/'replacement.png';source.write_bytes(image_bytes())
    response=client.post(endpoint+'/local-relocate',json={'revision':1,'path':str(source)})
    assert response.status_code==200,response.text
    assert source.read_bytes()==image_bytes()
    assert client.get(endpoint+'/original').content==image_bytes()
    original=Path(path)
    assert original.read_bytes()==image_bytes()


def test_vlm_page_uses_same_revision_and_same_page_order_evidence(platform):
    from base64 import b64decode
    from order_date.models import OCRPage
    from standalone.extractor import classify_and_extract
    from test_payment_info import block, source

    client, store, settings = platform
    wid = create(client)
    document = import_document(client, store, settings, wid)
    page = OCRPage(0, tuple(block(line, y=index * 50, width=320) for index, line in enumerate((
        "订单号：12345678", "实付款：99", "付款时间：2026-10-01 12:56",
        "订单号：87654321", "实付款：88", "下单时间：2026-10-01 12:34",
    ))), page_size=(500, 600), coordinate_space="ocr_top_left", rotation=0)
    extracted = classify_and_extract(source(), (page,), "order")
    with store.transaction() as connection:
        row = store.workspace(connection, wid, "desktop")
        workspace = Workspace.from_payload(row["payload"])
        item = workspace.documents[0]
        item.kind = extracted["kind"]
        item.detected = extracted["detected"]
        item.page_types = {"1": "order"}
        connection.execute(update(workspaces).where(workspaces.c.id == wid).values(payload=workspace.payload()))

    endpoint = f"/api/v1/workspaces/{wid}/documents/{document.file_id}/desktop-vlm-page"
    response = client.get(endpoint, params={"revision": 1, "page": 0})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {"image", "groups"}
    with Image.open(BytesIO(b64decode(payload["image"]))) as image:
        assert image.size == (100, 200) and image.format == "JPEG"
    groups = {row["number"][0]["value"]: row for row in payload["groups"]}
    assert [amount["value"] for amount in groups["12345678"]["amount"]] == ["99.00"]
    assert [amount["value"] for amount in groups["87654321"]["amount"]] == ["88.00"]
    assert groups["12345678"]["payment"][0]["value"] == "2026-10-01T12:56"
    assert groups["87654321"]["purchase"][0]["value"] == "2026-10-01T12:34"
    assert not groups["12345678"]["purchase"] and not groups["87654321"]["payment"]
    assert client.get(endpoint, params={"revision": 0, "page": 0}).status_code == 409
    assert client.get(endpoint, params={"revision": 1, "page": 0, "check": True}).status_code == 204
    assert client.get(endpoint, params={"revision": 1, "page": 0}, headers={"Authorization": "bad"}).status_code == 401


def test_business_metadata_and_dictionary_are_persisted(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    response=task(client,wid,1,'metadata',{'file_ids':[document.file_id],'values':{'purpose':'Synthetic office','uploader':'DEMO'}},key='metadata')
    execute(response.json()['id'])
    assert client.get(f'/api/v1/workspaces/{wid}/documents/{document.file_id}').json()['business_metadata']['purpose']=='Synthetic office'
    dictionary={'schema_version':1,'version':'synthetic-1','entries':[],'corrections':[]}
    assert client.post('/api/v1/dictionary',json=dictionary).status_code==200
    assert client.get('/api/v1/dictionary').json()['version']=='synthetic-1'


def test_one_desktop_dispatcher_per_data_root(platform):
    from filelock import Timeout
    _,_,settings=platform
    with TestClient(create_app(settings,dispatch=True)):
        with pytest.raises(Timeout):
            with TestClient(create_app(settings,dispatch=True)):pass


def test_upload_limits_duplicates_and_revision(platform):
    client,store,settings=platform;wid=create(client)
    files=[('files',('sample.png',image_bytes(),'image/png'))]
    assert client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'0'},files=files).status_code==200
    assert client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'0'},files=files).status_code==409
    assert client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'1'},files=files).status_code==409
    assert client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'1'},files=[('files',('bad.png',b'not an image','image/png'))]).status_code==400
    app=create_app(replace(settings,file_limit=10),dispatch=False)
    with TestClient(app,headers={'Authorization':'Bearer '+settings.token}) as limited:
        assert limited.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'1'},files=[('files',('big.png',image_bytes(),'image/png'))]).status_code==413


@pytest.mark.parametrize("action", ["retry", "cancel", "expire"])
def test_forced_gpu_worker_pause_control(platform, monkeypatch, action):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time

    from order_date import ocr_runtime
    from platform_app import tasks

    client, store, _ = platform
    wid = create(client)
    ready = Event()

    class Worker:
        info = {"name": "RTX test"}
        def __init__(self, *_):
            if not ready.is_set():
                raise ocr_runtime.GPUFault("private test path", code="GPU_MISSING")
        def predict(self, path):
            return ()
        def close(self): pass

    def operation(job, workspace, *_):
        ocr_runtime.build_runtime(Path("."), Path("."), 1).predict(Path("synthetic.pdf"))
        return {}, workspace

    monkeypatch.setattr(ocr_runtime, "GPUWorker", Worker)
    monkeypatch.setattr(tasks, "run_operation", operation)
    monkeypatch.setattr(tasks, "GPU_WAIT_SECONDS", 1.5 if action == "expire" else 5)
    jid = task(client, wid, 0, "scan", {"device": "gpu:0", "force": True}).json()["id"]
    endpoint = f"/api/v1/tasks/{jid}"
    with ThreadPoolExecutor(max_workers=1) as worker:
        running = worker.submit(execute, jid)
        deadline = time.monotonic() + 5
        while (paused := store.task(jid))["status"] != "paused" and time.monotonic() < deadline:
            time.sleep(.025)
        assert paused["status"] == "paused"
        assert client.get(endpoint).json()["error"]["code"] == "GPU_MISSING"
        assert "private test path" not in client.get(endpoint).text
        assert client.get(f"/api/v1/workspaces/{wid}").json()["busy"] == jid
        assert task(client, wid, 0, "scan", key="other").status_code == 409
        dictionary = {"schema_version": 1, "version": "test-paused", "entries": [], "corrections": []}
        assert client.post("/api/v1/dictionary", json=dictionary).status_code == 409
        assert client.post(endpoint + "/gpu/retry", headers={"Authorization": "bad"}).status_code == 401
        if action != "expire":
            if action == "retry":
                ready.set()
            response = client.post(endpoint + "/gpu/" + action)
            assert response.status_code == 200, response.text
            assert response.json()["status"] == ("running" if action == "retry" else "cancelling")
        running.result(timeout=5)
    result = client.get(endpoint).json()
    if action == "retry":
        assert result["status"] == "completed"
        assert result["error"] is None
    else:
        assert result["status"] == "cancelled"
        assert result["error"]["code"] == ("TASK_CANCELLED" if action == "cancel" else "GPU_WAIT_EXPIRED")
    assert client.get(f"/api/v1/workspaces/{wid}").json()["busy"] is None
    assert client.post(endpoint + "/gpu/retry").status_code == 409


def test_persistent_tasks_idempotency_conflicts_and_domain_edit(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    response=task(client,wid,1,'edit',{'file_ids':[document.file_id],'changes':{'invoice_amount':'35.00'}})
    assert response.status_code==202,response.text
    jid=response.json()['id']
    assert task(client,wid,1,'edit',{'file_ids':[document.file_id],'changes':{'invoice_amount':'35.00'}}).json()['id']==jid
    assert task(client,wid,1,'confirm',key='other').status_code==409
    execute(jid)
    assert client.get(f'/api/v1/tasks/{jid}').json()['status']=='completed'
    assert client.get(f'/api/v1/workspaces/{wid}/documents/{document.file_id}').json()['values']['invoice_amount']=='35.00'
    assert task(client,wid,1,'plan',key='stale').status_code==409
    assert client.get(f'/api/v1/tasks/{jid}/events').text.count('event: progress')==1
    assert client.get(f'/api/v1/workspaces/{wid}/documents/{document.file_id}/preview').headers['content-type']=='image/png'


def test_legacy_import_is_copy_and_relocates_by_hash(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    payload=client.get(f'/api/v1/workspaces/{wid}/export-workspace').json()
    original=json.dumps(payload,sort_keys=True)
    payload['input_root']='Z:/old-machine';payload['output_root']='Z:/old-output';payload['cache_path']='Z:/old.sqlite3'
    payload['documents'][0]['paths']=['Z:/old-machine/synthetic.png']
    copied=json.dumps(payload,sort_keys=True)
    assert client.post(f'/api/v1/workspaces/{wid}/import-legacy',json={'revision':1,'payload':payload}).status_code==200
    assert json.dumps(payload,sort_keys=True)==copied
    assert client.get(f'/api/v1/workspaces/{wid}/documents/{document.file_id}/preview').status_code==200


def test_quota_and_interrupted_job_recovery(platform):
    client,store,settings=platform
    ids=[create(client) for _ in range(3)]
    first=task(client,ids[0],0,'plan',key='first').json()['id']
    assert task(client,ids[1],0,'plan',key='second').status_code==202
    assert task(client,ids[2],0,'plan',key='third').status_code==409
    with store.transaction() as c:c.execute(update(jobs).where(jobs.c.id==first).values(status='running'))
    dispatcher=Dispatcher(settings,store)
    dispatcher.stop.set();dispatcher.start();dispatcher.close()
    assert client.get(f'/api/v1/tasks/{first}').json()['status']=='interrupted'
    assert client.get(f'/api/v1/workspaces/{ids[0]}').json()['busy'] is None


def test_accounts_sessions_csrf_and_cross_owner_access(platform):
    client,store,settings=platform
    first=store.account('alice','synthetic-test-passphrase')
    second=store.account('bob','different-test-passphrase')
    server=replace(settings,mode='server',origin='https://testserver')
    app=create_app(server,dispatch=False)
    with TestClient(app,base_url='https://testserver') as alice,TestClient(app,base_url='https://testserver') as bob:
        assert alice.post('/api/v1/auth/login',json={'username':'alice','password':'wrong'}).status_code==401
        login=alice.post('/api/v1/auth/login',json={'username':'alice','password':'synthetic-test-passphrase'})
        assert login.status_code==200
        assert 'Secure' in login.headers['set-cookie'] and 'HttpOnly' in login.headers['set-cookie']
        csrf=login.json()['csrf'];alice.headers['X-CSRF-Token']=csrf
        wid=create(alice)
        bob.post('/api/v1/auth/login',json={'username':'bob','password':'different-test-passphrase'})
        assert bob.get(f'/api/v1/workspaces/{wid}').status_code==404
        assert bob.get(f'/api/v1/workspaces/{wid}/export-workspace').status_code==404
        assert bob.post('/api/v1/workspaces',json={}).status_code==403
        assert bob.post(f'/api/v1/workspaces/{wid}/local-import',json={'revision':0,'path':'C:/'}).status_code==403
        assert alice.post('/api/v1/auth/logout').status_code==200
        assert alice.get('/api/v1/workspaces').status_code==401


def test_report_export_matches_domain_and_uses_portable_workspace(platform):
    import zipfile
    from openpyxl import load_workbook
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    response=task(client,wid,1,'confirm',{'file_ids':[document.file_id]},key='confirm')
    execute(response.json()['id'])
    revision=client.get(f'/api/v1/workspaces/{wid}').json()['revision']
    configured=task(client,wid,revision,'settings',{'export':{'columns':['发票价税合计','用途（必填）']}},key='configure')
    execute(configured.json()['id'])
    revision=client.get(f'/api/v1/workspaces/{wid}').json()['revision']
    response=task(client,wid,revision,'report',key='export')
    execute(response.json()['id'])
    job=client.get('/api/v1/tasks/'+response.json()['id']).json()
    assert job['status']=='completed',job
    response=client.get(f"/api/v1/workspaces/{wid}/downloads/{job['result']['download']}")
    assert response.status_code==200
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        spreadsheets=[name for name in archive.namelist() if name.endswith('.xlsx')]
        assert spreadsheets
        workbook=load_workbook(BytesIO(archive.read(spreadsheets[0])))
        assert any(cell.value==20 for row in workbook.active for cell in row)
        portable=json.loads(archive.read('复核工作区.json'))
        assert portable['input_root']=='input'
    assert client.get(f'/api/v1/workspaces/{wid}/documents/unknown').status_code==404


@pytest.mark.parametrize('dry_run',[True,False])
def test_csv_adapter_uses_copied_attachments_and_native_workflow(platform,dry_run):
    import zipfile
    client,store,settings=platform;wid=create(client)
    csv='编号,上传人,用途（必填）,税后金额,发票,订单截图\nBX123,DEMO,办公,20.00,invoice.png,order.png\n'.encode('utf-8-sig')
    files=[('files',('table.csv',csv,'text/csv')),('files',('发票/BX123.png',image_bytes(),'image/png')),
           ('files',('订单截图/BX123.png',image_bytes(),'image/png'))]
    response=client.post(f'/api/v1/workspaces/{wid}/files',data={'revision':'0'},files=files)
    assert response.status_code==200,response.text
    original=(settings.root/'workspaces'/wid/'input/发票/BX123.png').read_bytes()
    response=task(client,wid,1,'csv',{'csv_name':'table.csv','dry_run':dry_run},key='csv')
    execute(response.json()['id'])
    result=client.get('/api/v1/tasks/'+response.json()['id']).json()
    assert result['status']=='completed',result
    archive=client.get(f"/api/v1/workspaces/{wid}/downloads/{result['result']['download']}")
    with zipfile.ZipFile(BytesIO(archive.content)) as zipped:
        assert any(name.endswith('preview.txt' if dry_run else 'summary.csv') for name in zipped.namelist())
    assert (settings.root/'workspaces'/wid/'input/发票/BX123.png').read_bytes()==original


@pytest.mark.parametrize("full_check", [False, True])
def test_single_review_hash_scope_and_retry(platform, monkeypatch, full_check):
    from standalone import review

    client, store, settings = platform
    wid = create(client)
    document = import_document(client, store, settings, wid)
    other_path = Path(document.paths[0]).with_name("other-synthetic.png")
    other_path.write_bytes(b"synthetic source")
    with store.transaction() as connection:
        row = store.workspace(connection, wid, "desktop")
        workspace = Workspace.from_payload(row["payload"])
        workspace.documents.append(Document("F-other", sha256_path(other_path), [str(other_path)], "invoice"))
        connection.execute(update(workspaces).where(workspaces.c.id == wid).values(payload=workspace.payload()))
    other_path.write_bytes(b"modified source")
    reads = []
    original_hash = review.sha256_path

    def logged_hash(path):
        reads.append(path)
        return original_hash(path)

    monkeypatch.setattr(review, "sha256_path", logged_hash)
    endpoint = f"/api/v1/workspaces/{wid}/documents"
    body = {"revision": 1, "request_key": "review-scope", "full_source_check": full_check}
    response = client.post(endpoint + "/F-test/confirm-review", json=body)
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["status"] == "completed"
    assert job["result"]["revision"] > 1
    assert Path(document.paths[0]) in reads
    assert (other_path in reads) == full_check
    assert client.get(endpoint + "/F-test").json()["reviewed"]
    other = next(item for item in client.get(endpoint).json()["items"] if item["id"] == "F-other")
    assert other["active"] == (not full_check)
    reads.clear()
    assert client.post(endpoint + "/F-test/confirm-review", json=body).json()["id"] == job["id"]
    assert not reads
    assert client.post(endpoint + "/F-test/confirm-review", json={**body, "request_key": "stale"}).status_code == 409
    assert client.post(endpoint + "/F-test/confirm-review", json={**body, "full_source_check": not full_check}).status_code == 409


@pytest.mark.parametrize("full_check", [False, True])
@pytest.mark.parametrize("failure", ["missing", "conflicting", "save"])
def test_single_review_failures_release_workspace(platform, monkeypatch, full_check, failure):
    from standalone import review

    client, store, settings = platform
    wid = create(client)
    document = import_document(client, store, settings, wid)
    if failure == "missing":
        Path(document.paths[0]).unlink()
    if failure == "save":
        def fail_save(workspace):
            raise PermissionError("Synthetic write failure")
        monkeypatch.setattr(review, "save_workspace", fail_save)
    if failure == "conflicting":
        with store.transaction() as connection:
            row = store.workspace(connection, wid, "desktop")
            workspace = Workspace.from_payload(row["payload"])
            workspace.documents[0].detected["invoice_number"] = "SYN-SAME"
            workspace.documents.append(Document("F-other", document.file_hash, document.paths, "invoice",
                                                detected={"invoice_number": "SYN-SAME", "invoice_amount": "99.00"}))
            connection.execute(update(workspaces).where(workspaces.c.id == wid).values(payload=workspace.payload()))
    endpoint = f"/api/v1/workspaces/{wid}/documents/F-test"
    body = {"revision": 1, "full_source_check": full_check, "request_key": "review-failure"}
    result = client.post(endpoint + "/confirm-review", json=body).json()
    assert result["status"] == "failed"
    detail = client.get(endpoint).json()
    assert detail["busy"] is None
    assert not detail["reviewed"]
    assert detail["revision"] == 1


def test_single_review_working_task_and_preference(platform):
    client, store, settings = platform
    preference = "/api/v1/preferences/review"
    assert client.get(preference).json() == {"full_source_check": False}
    assert client.put(preference, json={"full_source_check": True}).status_code == 200
    assert client.put(preference, json={"full_source_check": "false"}).status_code == 422
    assert client.put("/api/v1/preferences", json={"device": "cpu"}).status_code == 200
    assert client.get(preference).json() == {"full_source_check": True}
    wid = create(client)
    import_document(client, store, settings, wid)
    assert task(client, wid, 1, "confirm", {"file_ids": ["F-test"]}, key="existing").status_code == 202
    response = client.post(f"/api/v1/workspaces/{wid}/documents/F-test/confirm-review",
                           json={"revision": 1, "full_source_check": False, "request_key": "busy"})
    assert response.status_code == 409


def test_single_review_concurrent_retry_reuses_running_job(platform, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from standalone import review

    client, store, settings = platform
    wid = create(client)
    import_document(client, store, settings, wid)
    endpoint = f"/api/v1/workspaces/{wid}/documents/F-test/confirm-review"
    body = {"revision": 1, "full_source_check": False, "request_key": "concurrent"}
    original = review.confirm_documents
    started, resume = Event(), Event()

    def pause(*args, **kwargs):
        started.set()
        assert resume.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(review, "confirm_documents", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.post, endpoint, json=body)
        try:
            assert started.wait(5)
            retry = client.post(endpoint, json=body).json()
            assert retry["status"] == "running"
            assert client.post(endpoint, json={**body, "request_key": "different"}).status_code == 409
        finally:
            resume.set()
        result = first.result(timeout=5).json()
    assert result["status"] == "completed"
    assert result["id"] == retry["id"]
    assert result["result"]["revision"] == 2


def test_server_models_does_not_import_desktop_gpu_runtime(platform, monkeypatch):
    import builtins

    _, store, settings = platform
    store.account('synthetic-web-models', 'synthetic-models-passphrase')
    app = create_app(replace(settings, mode='server', origin='https://testserver'), dispatch=False)
    with TestClient(app, base_url='https://testserver') as client:
        login = client.post('/api/v1/auth/login', json={
            'username': 'synthetic-web-models', 'password': 'synthetic-models-passphrase',
        })
        assert login.status_code == 200
        original_import = builtins.__import__

        def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == 'order_date.ocr_runtime' and 'gpu_available' in (fromlist or ()):
                raise AssertionError('Web model status imported desktop-only GPU detection')
            return original_import(name, globals, locals, fromlist, level)

        monkeypatch.setattr(builtins, '__import__', guarded_import)
        response = client.get('/api/v1/models')
        assert response.status_code == 200
        body = response.json()
        assert all(device['id'] != 'gpu:0' or not device['available'] for device in body['devices'])
        assert 'directory' not in body


def test_core_capabilities_and_legacy_task_replay(platform):
    client, _, _ = platform
    endpoint = "/api/v1/capabilities"
    assert client.get(endpoint, headers={"Authorization": "Bearer bad"}).status_code == 401
    caps = client.get(endpoint).json()
    assert caps["version"] == 1 and caps["tasks"]["recognition.run"] == "scan"
    url = f"/api/v1/workspaces/{create(client)}/tasks"
    body = dict(revision=0, operation="recognition.run", request_key="portable-scan")
    new = client.post(url, json=body)
    assert new.status_code == 202
    legacy = client.post(url, json=dict(body, operation="scan"))
    assert legacy.json()["id"] == new.json()["id"]
