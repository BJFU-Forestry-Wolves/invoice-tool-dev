"""Offline backup/restore. Stop API and worker first; never overwrite a data root."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile

from sqlalchemy import inspect,select,update
from .config import Settings
from .storage import Storage
from .store import Store,workspaces,jobs


def pg_environment(store):
    url=store.engine.url
    return dict(os.environ,PGHOST=url.host or "localhost",PGPORT=str(url.port or 5432),PGDATABASE=url.database or "invoice",
                PGUSER=url.username or "invoice",PGPASSWORD=url.password or "")


def backup(settings,destination):
    destination=destination.resolve()
    if destination.exists() or destination.is_relative_to(settings.root):raise ValueError("Backup must be new and outside the data root")
    store=Store(settings.database)
    if store.pending('queued') or store.pending('running'):raise ValueError('Drain all tasks before backup')
    with store.engine.connect() as c:
        if c.execute(select(jobs.c.id).where(jobs.c.status.in_(["queued","running"]))).first():raise ValueError("Drain all tasks before backup")
    with tempfile.TemporaryDirectory(prefix="invoice-backup-") as temporary:
        temporary=Path(temporary)
        if store.engine.dialect.name=="sqlite":
            with closing(sqlite3.connect(store.engine.url.database)) as source,closing(sqlite3.connect(temporary/"metadata.sqlite3")) as target:source.backup(target)
            database="metadata.sqlite3"
        else:
            database="metadata.dump"
            subprocess.run(["pg_dump","--format=custom","--file",str(temporary/database)],env=pg_environment(store),check=True)
        destination.parent.mkdir(parents=True,exist_ok=True)
        try:
            with tarfile.open(destination,"x:gz") as archive:
                archive.add(temporary/database,arcname=database)
                manifest=temporary/"manifest.json";manifest.write_text(json.dumps({"version":1,"database":store.engine.dialect.name}),encoding="utf-8")
                archive.add(manifest,arcname="manifest.json")
                db_path=Path(store.engine.url.database).resolve() if store.engine.dialect.name=="sqlite" else None
                for path in settings.root.rglob("*"):
                    if path.is_symlink():raise ValueError("Symlinks are not supported in backups")
                    if not path.is_file() or "tmp" in path.relative_to(settings.root).parts:continue
                    if db_path and (path.resolve()==db_path or str(path).startswith(str(db_path)+"-")):continue
                    archive.add(path,arcname="runtime/"+path.relative_to(settings.root).as_posix(),recursive=False)
        except BaseException:
            destination.unlink(missing_ok=True);raise
    store.engine.dispose()


def restore(settings,source):
    if settings.root.exists() and any(settings.root.iterdir()):raise ValueError("Restore requires an empty new data root")
    settings.root.mkdir(parents=True,exist_ok=True)
    store=Store(settings.database)
    if inspect(store.engine).get_table_names():raise ValueError("Restore requires an empty database")
    with tempfile.TemporaryDirectory(prefix="invoice-restore-") as temporary:
        temporary=Path(temporary)
        with tarfile.open(source,"r:gz") as archive:
            for item in archive.getmembers():
                path=PurePosixPath(item.name)
                if not item.isfile() or path.is_absolute() or ".." in path.parts or ":" in item.name or "\\" in item.name:
                    raise ValueError("Unsafe backup member")
                if path.parts[0] not in ("runtime","metadata.sqlite3","metadata.dump","manifest.json"):raise ValueError("Unknown backup member")
            archive.extractall(temporary,filter="data")
        manifest=json.loads((temporary/"manifest.json").read_text())
        if manifest!={"version":1,"database":store.engine.dialect.name}:raise ValueError("Backup database type differs")
        settings.root.mkdir(parents=True,exist_ok=True)
        if (temporary/"runtime").exists():shutil.copytree(temporary/"runtime",settings.root,dirs_exist_ok=True)
        if store.engine.dialect.name=="sqlite":
            store.engine.dispose();shutil.copy2(temporary/"metadata.sqlite3",store.engine.url.database)
        else:
            subprocess.run(["pg_restore","--exit-on-error","--no-owner","--dbname",store.engine.url.database,str(temporary/"metadata.dump")],
                           env=pg_environment(store),check=True)
    storage=Storage(settings.root)
    with store.transaction() as c:
        for row in c.execute(select(workspaces)).mappings().all():
            workspace=storage.import_legacy(row["id"],row["payload"])
            c.execute(update(workspaces).where(workspaces.c.id==row["id"]).values(payload=workspace.payload()))
    store.engine.dispose()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=["backup","restore"]);parser.add_argument("archive",type=Path)
    parser.add_argument("--offline-confirm",action="store_true",required=True)
    args=parser.parse_args()
    settings=Settings.environment()
    (backup if args.operation=="backup" else restore)(settings,args.archive)
    print("Offline operation complete")


if __name__=="__main__":main()
