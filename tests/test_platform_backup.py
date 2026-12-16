from dataclasses import replace
from io import BytesIO
import time
import sqlite3
import tarfile

from sqlalchemy import select
import pytest

from platform_app.backup import backup,restore
from platform_app.store import Store,workspaces
from platform_app.tasks import reserve_task
from test_platform_api import platform,create,import_document


def test_offline_backup_restore_and_refuse_overwrite(platform,tmp_path):
    client,store,settings=platform
    wid=create(client);document=import_document(client,store,settings,wid)
    archive=tmp_path/'backup.tar.gz'
    backup(settings,archive)
    target=tmp_path/'restored'
    restored=replace(settings,root=target,database=f"sqlite:///{target/'platform.sqlite3'}")
    restore(restored,archive)
    connection=Store(restored.database)
    with connection.engine.connect() as c:
        record=c.execute(select(workspaces).where(workspaces.c.id==wid)).mappings().one()
        assert record['payload']['documents'][0]['overrides']==document.overrides
        assert record['payload']['input_root']==str(target/'workspaces'/wid/'input')
        assert (target/'workspaces'/wid/'input/synthetic.png').is_file()
    connection.engine.dispose()
    with pytest.raises(ValueError):restore(restored,archive)
    with pytest.raises(ValueError):backup(settings,archive)


def test_backup_requires_paused_gpu_tasks_to_be_resolved(platform, tmp_path):
    client, store, settings = platform
    wid = create(client)
    job, _ = reserve_task(store, "desktop", wid, 0, "scan", {"device": "gpu:0"}, "paused", running=True)
    assert store.pause_gpu(job["id"], "synthetic GPU fault", time.time() + 30)
    archive = tmp_path / "paused-backup.tar.gz"
    with pytest.raises(ValueError, match="Drain all tasks"):
        backup(settings, archive)
    assert not archive.exists()
    store.finish(job["id"], "cancelled")
    backup(settings, archive)
    assert archive.is_file()


def test_restore_rejects_archive_path_traversal(platform,tmp_path):
    _,_,settings=platform
    source=tmp_path/'bad.tar.gz'
    with tarfile.open(source,'w:gz') as archive:
        entry=tarfile.TarInfo('../escaped.txt');entry.size=3
        archive.addfile(entry,BytesIO(b'bad'))
    target=tmp_path/'safe'
    restored=replace(settings,root=target,database=f"sqlite:///{target/'platform.sqlite3'}")
    with pytest.raises(ValueError):restore(restored,source)
    assert not (tmp_path/'escaped.txt').exists()
