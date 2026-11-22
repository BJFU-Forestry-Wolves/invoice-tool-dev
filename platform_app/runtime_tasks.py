"""Durable model installation, independent of business workspaces."""
import time
import uuid
from sqlalchemy import select,insert,update
from .store import Store,runtime_jobs,users,Conflict
from .config import Settings,isolate_runtime
from .errors import diagnostic


def enqueue_models(store,owner,source,key):
    if source not in ('auto','github','mirror'):raise ValueError('Invalid model source')
    with store.transaction() as c:
        # Shared models: serialize installers across every account.
        c.execute(select(users.c.id).order_by(users.c.id).with_for_update()).all()
        prior=c.execute(select(runtime_jobs).where(runtime_jobs.c.owner==owner,runtime_jobs.c.request_key==key)).mappings().first()
        if prior:
            if prior['args']!={'source':source}:raise Conflict('Idempotency key already used')
            return {"workspace":None,**dict(prior)}
        if c.execute(select(runtime_jobs.c.id).where(runtime_jobs.c.status.in_(['queued','running']))).first():
            raise Conflict('模型安装正在进行，请等待完成')
        record=dict(id=uuid.uuid4().hex,owner=owner,operation='models',args={'source':source},status='queued',
                    progress={},result=None,error=None,created=time.time(),request_key=key,finished=None)
        c.execute(insert(runtime_jobs).values(**record))
    return {"workspace":None,**record}


def execute_runtime(identity):
    settings=Settings.environment();isolate_runtime(settings);store=Store(settings.database)
    with store.transaction() as c:
        row=c.execute(select(runtime_jobs).where(runtime_jobs.c.id==identity).with_for_update()).mappings().first()
        if row is None:store.engine.dispose();return False
        if row['status']!='queued':return True
        row=dict(row)
        c.execute(update(runtime_jobs).where(runtime_jobs.c.id==identity).values(status='running'))
    try:
        from filelock import FileLock
        from order_date.model_manager import download_and_install
        def progress(event):
            allowed={k:event[k] for k in ('stage','source','current','total','overall','elapsed','indeterminate') if k in event}
            with store.transaction() as c:c.execute(update(runtime_jobs).where(runtime_jobs.c.id==identity).values(progress=allowed))
        with FileLock(settings.root/'.models-install.lock',timeout=0):
            status=download_and_install(source=row['args']['source'],models_dir=settings.root/'models',progress=progress)
            if not status.ready:raise ValueError('Model verification failed')
        store.finish(identity,'completed',result={'ready':True})
    except (Exception,SystemExit) as error:store.finish(identity,'failed',error=diagnostic(error,settings))
    finally:store.engine.dispose()
    return True
