"""Real Linux database/queue integration, opt in via isolated service URLs."""
import os
import secrets
import uuid

from fastapi.testclient import TestClient
import pytest


@pytest.mark.skipif(not os.environ.get('INVOICE_INTEGRATION_DATABASE_URL'),reason='PostgreSQL/Redis integration services not configured')
def test_postgres_and_redis_job_roundtrip(tmp_path,monkeypatch):
    from redis import Redis
    from rq import Queue,SimpleWorker
    from platform_app.config import Settings
    from platform_app.store import Store
    from platform_app.api import create_app
    database=os.environ['INVOICE_INTEGRATION_DATABASE_URL']
    redis_url=os.environ.get('INVOICE_INTEGRATION_REDIS_URL','redis://127.0.0.1:6379/15')
    root=tmp_path/'runtime'
    for key,value in {'INVOICE_MODE':'server','INVOICE_DATABASE_URL':database,'INVOICE_REDIS_URL':redis_url,
                      'INVOICE_ORIGIN':'https://testserver','INVOICE_DATA_ROOT':str(root)}.items():monkeypatch.setenv(key,value)
    settings=Settings.environment();settings.initialize()
    from alembic.config import Config
    from alembic import command
    command.upgrade(Config('alembic.ini'),'head')
    store=Store(database)
    username='integration-'+uuid.uuid4().hex
    password=secrets.token_urlsafe(24);store.account(username,password)
    with TestClient(create_app(settings,dispatch=False),base_url='https://testserver') as client:
        login=client.post('/api/v1/auth/login',json={'username':username,'password':password})
        assert login.status_code==200
        client.headers['X-CSRF-Token']=login.json()['csrf']
        workspace=client.post('/api/v1/workspaces',json={'name':'Postgres synthetic'}).json()
        response=client.post(f"/api/v1/workspaces/{workspace['id']}/tasks",json={
            'revision':0,'operation':'settings','args':{'association_mode':'strict'},'request_key':uuid.uuid4().hex})
        assert response.status_code==202,response.text
        job=response.json()['id']
        connection=Redis.from_url(redis_url)
        queue=Queue('invoice-integration-'+uuid.uuid4().hex,connection=connection)
        queue.enqueue('platform_app.tasks.execute',job,job_id=job)
        SimpleWorker([queue],connection=connection).work(burst=True,with_scheduler=False)
        result=client.get('/api/v1/tasks/'+job).json()
        assert result['status']=='completed',result
        assert client.get(f"/api/v1/workspaces/{workspace['id']}").json()['association_settings']['mode']=='strict'
        client.delete(f"/api/v1/workspaces/{workspace['id']}",params={'revision':1})
        queue.delete(delete_jobs=True)


@pytest.mark.skipif(not os.environ.get('INVOICE_INTEGRATION_DATABASE_URL'),reason='PostgreSQL integration service not configured')
def test_postgres_offline_backup_restore(tmp_path,monkeypatch):
    """Exercise real pg_dump/pg_restore; SQLite cannot detect client/server mismatch."""
    from dataclasses import replace
    import shutil
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import make_url
    from sqlalchemy import select
    from platform_app.config import Settings
    from platform_app.store import Store,workspaces
    from platform_app.backup import backup,restore
    from platform_app.api import create_app
    if not shutil.which('pg_dump'):pytest.skip('PostgreSQL client tools not installed')
    url=make_url(os.environ['INVOICE_INTEGRATION_DATABASE_URL'])
    admin=psycopg.connect(host=url.host,port=url.port or 5432,user=url.username,password=url.password,dbname=url.database,autocommit=True)
    names=['backup_'+uuid.uuid4().hex,'restore_'+uuid.uuid4().hex]
    try:
        for name in names:admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        source=Settings(root=tmp_path/'source',database=url.set(database=names[0]).render_as_string(hide_password=False),mode='server',origin='https://testserver')
        source.initialize()
        monkeypatch.setenv('INVOICE_DATABASE_URL',source.database)
        from alembic.config import Config
        from alembic import command
        command.upgrade(Config('alembic.ini'),'head')
        store=Store(source.database)
        password=secrets.token_urlsafe(24);store.account('backup-user',password)
        with TestClient(create_app(source,dispatch=False),base_url=source.origin) as client:
            login=client.post('/api/v1/auth/login',json={'username':'backup-user','password':password})
            assert login.status_code==200
            client.headers['X-CSRF-Token']=login.json()['csrf']
            workspace=client.post('/api/v1/workspaces',json={'name':'Synthetic backup'}).json()
        (source.root/'settings'/'synthetic.txt').write_text('synthetic backup payload',encoding='utf-8')
        archive=tmp_path/'backup.tar.gz';backup(source,archive)
        target=replace(source,root=tmp_path/'restored',database=url.set(database=names[1]).render_as_string(hide_password=False))
        restore(target,archive)
        restored=Store(target.database)
        with restored.engine.connect() as connection:
            row=connection.execute(select(workspaces).where(workspaces.c.id==workspace['id'])).mappings().one()
            assert row['name']=='Synthetic backup'
        assert (target.root/'settings'/'synthetic.txt').read_text(encoding='utf-8')=='synthetic backup payload'
        restored.engine.dispose();store.engine.dispose()
        with pytest.raises(ValueError):restore(target,archive)
    finally:
        for name in names:admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
        admin.close()
