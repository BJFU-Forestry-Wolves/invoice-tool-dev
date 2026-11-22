import json
from pathlib import Path
from types import SimpleNamespace
from sqlalchemy import select,update
import pytest
from test_platform_api import platform,create,import_document,task
from platform_app.store import runtime_jobs,workspaces
from platform_app.tasks import execute,Dispatcher


def test_models_install_without_workspace_progress_and_revalidation(platform,monkeypatch):
    client,store,settings=platform
    from order_date import model_manager
    installed=[]
    def install(**kwargs):
        assert kwargs['source']=='github'
        assert kwargs['models_dir']==settings.root/'models'
        kwargs['progress']({'stage':'model_download','current':123,'total':456,'source':'GitHub'})
        installed.append(True)
        return SimpleNamespace(ready=True)
    monkeypatch.setattr(model_manager,'download_and_install',install)
    response=client.post('/api/v1/models/install',json={'source':'github','request_key':'global-model-test'})
    assert response.status_code==202;record=response.json();assert record['workspace'] is None
    assert client.get('/api/v1/workspaces').json()==[]
    assert client.post('/api/v1/models/install',json={'source':'github','request_key':'global-model-test'}).json()['id']==record['id']
    assert client.post('/api/v1/models/install',json={'source':'auto','request_key':'second'}).status_code==409
    assert client.get('/api/v1/models').json()['task']['id']==record['id']
    execute(record['id']);execute(record['id'])
    assert installed==[True]
    result=client.get('/api/v1/tasks/'+record['id']).json()
    assert result['status']=='completed';assert result['progress']['source']=='GitHub'
    assert result['progress']['current']==123
    assert 'completed' in client.get('/api/v1/tasks/'+record['id']+'/events').text


def test_model_failure_actionable_and_preserves_existing_files(platform,monkeypatch):
    client,store,settings=platform
    from order_date import model_manager
    preserved=settings.root/'models/previous.txt';preserved.write_text('original')
    def fail(**kwargs):raise model_manager.ModelDownloadError('secret path and download URL')
    monkeypatch.setattr(model_manager,'download_and_install',fail)
    record=client.post('/api/v1/models/install',json={'request_key':'fail'}).json();execute(record['id'])
    result=client.get('/api/v1/tasks/'+record['id']).json()
    assert result['error']['code']=='MODEL_DOWNLOAD_FAILED'
    assert result['error']['diagnostic_id']
    assert 'secret' not in json.dumps(result)
    assert preserved.read_text()=='original'
    assert list((settings.root/'logs').glob('diagnostic-*.json'))
    assert client.post('/api/v1/models/install',json={'request_key':'retry'}).status_code==202


def test_missing_models_preflight_and_domain_errors(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    record=task(client,wid,1,'scan').json();execute(record['id'])
    assert client.get('/api/v1/tasks/'+record['id']).json()['error']['code']=='MODELS_NOT_READY'
    record=task(client,wid,1,'edit',{'file_ids':[document.file_id],'changes':{'invoice_amount':'not-an-amount'}},key='invalid').json();execute(record['id'])
    error=client.get('/api/v1/tasks/'+record['id']).json()['error']
    assert error['code']=='VALIDATION_FAILED';assert '金额' in error['message']
    assert 'not-an-amount' not in json.dumps(error)
    assert client.get(f'/api/v1/workspaces/{wid}').json()['revision']==1


def test_type_change_from_legacy_without_cache_explains_rescan(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    record=task(client,wid,1,'edit',{'file_ids':[document.file_id],'changes':{'kind':'order'}},key='reclassify').json();execute(record['id'])
    error=client.get('/api/v1/tasks/'+record['id']).json()['error']
    assert '重新扫描' in error['message']


def test_desktop_export_only_creates_new_batch(platform,tmp_path):
    import zipfile
    client,store,settings=platform;wid=create(client)
    name='a'*32+'.zip';archive=settings.root/'workspaces'/wid/'downloads'/name
    with zipfile.ZipFile(archive,'w') as bundle:bundle.writestr('summary.txt','synthetic')
    target=tmp_path/'chosen';target.mkdir();original=target/'original.txt';original.write_text('preserve')
    endpoint=f'/api/v1/workspaces/{wid}/desktop-export'
    a=client.post(endpoint,json={'name':name,'path':str(target)}).json()['path']
    b=client.post(endpoint,json={'name':name,'path':str(target)}).json()['path']
    assert a!=b;assert original.read_text()=='preserve';assert (Path(a)/'summary.txt').read_text()=='synthetic'
    with zipfile.ZipFile(archive,'w') as bundle:bundle.writestr('../escape.txt','bad')
    assert client.post(endpoint,json={'name':name,'path':str(target)}).status_code==400
    assert not (tmp_path/'escape.txt').exists()


def test_desktop_output_controls_actual_plan_directory_and_preserves_files(platform,tmp_path):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    chosen=tmp_path/'chosen-output';chosen.mkdir();marker=chosen/'original.txt';marker.write_text('preserve')
    response=client.post(f'/api/v1/workspaces/{wid}/desktop-output',json={'revision':1,'path':str(chosen)})
    assert response.status_code==200,response.text
    target=Path(response.json()['path']);assert target.parent==chosen
    from standalone.models import Workspace
    with store.engine.connect() as c:
        row=store.workspace(c,wid,'desktop');saved=Workspace.from_payload(row['payload'])
    assert saved.output_root==str(target);assert saved.revision==2
    json_path=next(target.glob('*.json'));assert json.loads(json_path.read_text(encoding='utf-8'))['revision']==2
    planned=task(client,wid,2,'plan',key='selected-output-plan').json();execute(planned['id'])
    finished=client.get('/api/v1/tasks/'+planned['id']).json();assert finished['status']=='completed'
    plan=json.loads((settings.root/'workspaces'/wid/'staging'/(planned['id']+'.plan.json')).read_text(encoding='utf-8'))
    assert Path(plan['batch_dir']).parent==target
    assert marker.read_text()=='preserve'
    assert client.post(f'/api/v1/workspaces/{wid}/desktop-output',json={'revision':1,'path':str(chosen)}).status_code==409


def test_runtime_interruption_and_upgrade_backup(platform):
    client,store,settings=platform
    record=client.post('/api/v1/models/install',json={'request_key':'interrupted'}).json()
    with store.transaction() as c:c.execute(update(runtime_jobs).where(runtime_jobs.c.id==record['id']).values(status='running'))
    dispatcher=Dispatcher(settings,store);dispatcher.start();dispatcher.close()
    assert client.get('/api/v1/tasks/'+record['id']).json()['status']=='interrupted'
    assert client.get('/api/v1/models').json()['task']['status']=='interrupted'
    # Simulate a pre-migration platform DB, preserving all workspace metadata.
    wid=create(client)
    runtime_jobs.drop(store.engine);store.initialize()
    database=Path(store.engine.url.database)
    assert database.with_name(database.name+'.before-runtime-jobs.bak').is_file()
    assert client.get(f'/api/v1/workspaces/{wid}').status_code==200


def test_preferences_and_full_workspace_problem_navigation(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    prefs={'tab':'csv','device':'cpu','workspace':wid,'output_path':str(settings.root/'exports'),'csv_template':'{编号}'}
    assert client.put('/api/v1/preferences',json=prefs).status_code==200
    assert client.get('/api/v1/preferences').json()==prefs
    assert client.put('/api/v1/preferences',json={'unknown':'bad'}).status_code==400
    assert client.get(f'/api/v1/workspaces/{wid}/next-problem').json()['id']==document.file_id
    assert client.get(f'/api/v1/workspaces/{wid}/documents/{document.file_id}').json()['kind']=='invoice'
    assert client.get('/api/v1/options').json()['template_fields']


def test_server_runtime_jobs_are_admin_only_and_owner_scoped(platform):
    from dataclasses import replace
    from fastapi.testclient import TestClient
    from platform_app.api import create_app
    client,store,settings=platform
    store.account('runtime-admin','synthetic-admin-passphrase',role='admin')
    store.account('runtime-user','synthetic-user-passphrase')
    app=create_app(replace(settings,mode='server',origin='https://testserver'),dispatch=False)
    with TestClient(app,base_url='https://testserver') as admin,TestClient(app,base_url='https://testserver') as user:
        for session,name,passphrase in ((admin,'runtime-admin','synthetic-admin-passphrase'),(user,'runtime-user','synthetic-user-passphrase')):
            login=session.post('/api/v1/auth/login',json={'username':name,'password':passphrase}).json()
            session.headers['X-CSRF-Token']=login['csrf']
        record=admin.post('/api/v1/models/install',json={'request_key':'admin-only'}).json()
        assert user.post('/api/v1/models/install',json={'request_key':'denied'}).status_code==403
        assert user.get('/api/v1/tasks/'+record['id']).status_code==404
        assert user.get('/api/v1/tasks/'+record['id']+'/events').status_code==404
        assert 'directory' not in user.get('/api/v1/models').json()
        assert user.get('/api/v1/models').json()['task'] is None
        assert user.put('/api/v1/preferences',json={'output_path':'/tmp/disallowed'}).status_code==400


def test_report_preview_is_draft_and_metadata_saves_atomically(platform):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    record=task(client,wid,1,'confirm',{'file_ids':[document.file_id]},key='confirm-preview').json();execute(record['id'])
    before=client.get(f'/api/v1/workspaces/{wid}/export-workspace').json()
    body={'revision':2,'export':{'columns':['上传人','用途（必填）','发票价税合计']}}
    preview=client.post(f'/api/v1/workspaces/{wid}/report-preview',json=body)
    assert preview.status_code==200;item=preview.json()['rows'][0]['item_id']
    metadata={item:{'uploader':'Synthetic uploader','purpose':'Synthetic batch purpose'}}
    preview=client.post(f'/api/v1/workspaces/{wid}/report-preview',json={**body,'metadata':metadata})
    assert preview.json()['rows'][0]['values']['用途（必填）']=='Synthetic batch purpose'
    assert client.get(f'/api/v1/workspaces/{wid}/export-workspace').json()==before
    assert client.post(f'/api/v1/workspaces/{wid}/report-preview',json={**body,'revision':1}).status_code==409
    record=task(client,wid,2,'settings',{'export':body['export'],'metadata':metadata},key='save-preview').json();execute(record['id'])
    saved=client.get(f'/api/v1/workspaces/{wid}/export-workspace').json()
    assert saved['business_metadata'][item]==metadata[item]
    assert saved['export_settings']['columns']==body['export']['columns']


def test_filters_search_fields_duplicates_and_verification(platform):
    from standalone.models import Workspace,Document
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    with store.transaction() as c:
        row=store.workspace(c,wid,'desktop');workspace=Workspace.from_payload(row['payload'])
        workspace.documents[0].detected['invoice_number']='Synthetic-duplicate'
        workspace.documents.append(Document('second',document.file_hash,document.paths,'invoice',detected={'invoice_number':'Synthetic-duplicate'},warnings=['Synthetic issue']))
        c.execute(update(workspaces).where(workspaces.c.id==wid).values(payload=workspace.payload()))
    endpoint=f'/api/v1/workspaces/{wid}/documents'
    assert client.get(endpoint,params={'query':'Synthetic-duplicate'}).json()['total']==2
    assert client.get(endpoint,params={'state':'duplicate'}).json()['total']==2
    assert client.get(endpoint,params={'state':'abnormal'}).json()['total']>=1
    assert client.get(f'/api/v1/workspaces/{wid}/next-problem',params={'query':'no-match'}).json()['id'] is None


@pytest.mark.parametrize('stale',[False,True])
def test_preview_plan_executes_exact_snapshot_and_rejects_stale(platform,stale):
    client,store,settings=platform;wid=create(client);document=import_document(client,store,settings,wid)
    planned=task(client,wid,1,'plan',key='preview').json();execute(planned['id'])
    plan=client.get('/api/v1/tasks/'+planned['id']).json()
    assert plan['status']=='completed',plan
    assert plan['result']['operations']
    assert '_plan' not in plan['result']
    assert all(not Path(op['destination']).is_absolute() for op in plan['result']['operations'])
    current=client.get(f'/api/v1/workspaces/{wid}').json()['revision']
    assert plan['result']['revision']==current
    if stale:
        edited=task(client,wid,current,'edit',{'file_ids':[document.file_id],'changes':{'items':['Changed']}},key='change-after-plan').json();execute(edited['id'])
        current=client.get(f'/api/v1/workspaces/{wid}').json()['revision']
    organized=task(client,wid,current,'execute_plan',{'plan_id':plan['result']['plan_id']},key='execute-preview').json();execute(organized['id'])
    result=client.get('/api/v1/tasks/'+organized['id']).json()
    if stale:
        assert result['status']=='failed';assert '重新生成整理预览' in result['error']['message']
    else:
        assert result['status']=='completed',result
        assert client.get(f"/api/v1/workspaces/{wid}/downloads/{result['result']['download']}").status_code==200
