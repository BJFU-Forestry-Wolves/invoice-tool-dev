"""Compare legacy and migrated OCR rules on private, independent local copies.

Never prints ticket content or writes source workspaces. Private intermediate
results stay under the OS temporary directory, outside the checkout.
"""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import hashlib


def hashes(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and not p.is_symlink()}


def worker(code,root):
    sys.path.insert(0,code)
    from standalone.models import Workspace
    from standalone.review import save_workspace
    from standalone.workflow import run_standalone,StandaloneOptions
    from order_date.ocr_runtime import device_context
    root=Path(root)
    # Compare business extraction on identical OCR evidence, using an independent
    # consistent cache copy. Fresh OCR/model bootstrap is tested separately by
    # electron-first-launch.mjs through the actual UI, without model injection.
    baseline_cache=root.parent/'legacy/cache.sqlite3'
    if root.name=='electron' and baseline_cache.is_file():
        from contextlib import closing
        with closing(sqlite3.connect(baseline_cache.as_uri()+'?mode=ro',uri=True)) as source,closing(sqlite3.connect(root/'cache.sqlite3')) as target:source.backup(target)
        # Recompute extraction/business rules; do not compare cached fields to themselves.
        with closing(sqlite3.connect(root/'cache.sqlite3')) as target:
            for table in ('extraction_results','standalone_extractions'):
                if target.execute("select 1 from sqlite_master where name=?",(table,)).fetchone():target.execute('delete from '+table)
            target.commit()
        (root/'cache-mode.json').write_text(json.dumps({'independentOcrCacheCopy':True,'recomputedExtractionRules':True}),encoding='utf-8')
    workspace=Workspace.from_payload(json.loads((root/'import.json').read_text(encoding='utf-8')))
    save_workspace(workspace)
    with device_context('cpu'):
        workspace=run_standalone(StandaloneOptions(root/'input',root/'output',root/'cache.sqlite3',root/'models',auto_associate=False))
    summary={d.file_hash:{'kind':d.effective_kind,'values':d.values,'overrides':d.overrides,'reviewed':d.reviewed,
                          'excluded':d.excluded,'active':d.active} for d in workspace.documents}
    (root/'comparison.json').write_text(json.dumps(summary,ensure_ascii=False,default=str),encoding='utf-8')


def main():
    checkout=Path(__file__).resolve().parents[1]
    legacy=checkout.parent/'invoice-tool-dev'
    source=Path(os.environ['APPDATA'])/'InvoicePlatformSpike/runtime'
    with sqlite3.connect((source/'platform.sqlite3').as_uri()+'?mode=ro',uri=True) as c:
        row=c.execute("select w.payload from platform_jobs j join platform_workspaces w on w.id=j.workspace where j.status='failed' and j.operation='edit' order by j.created desc limit 1").fetchone()
    if not row:raise RuntimeError('No failed-edit workspace available for private parity validation')
    payload=json.loads(row[0]);input_root=Path(payload['input_root']);before=hashes(input_root)
    if not before:raise RuntimeError('No local sample copies')
    first=json.loads((checkout/'validation-local/first-launch.json').read_text(encoding='utf-8'))
    models=Path(first['root'])/'models'
    base=Path(tempfile.mkdtemp(prefix='invoice-private-parity-'))
    for name,code in (('legacy',legacy),('electron',checkout)):
        root=base/name;root.mkdir();shutil.copytree(input_root,root/'input');shutil.copytree(models,root/'models')
        copied=json.loads(json.dumps(payload));copied.update(input_root=str(root/'input'),output_root=str(root/'output'),cache_path=str(root/'cache.sqlite3'))
        for doc in copied['documents']:
            doc['paths']=[str(root/'input'/Path(p).relative_to(input_root)) for p in doc['paths'] if Path(p).is_relative_to(input_root)]
            doc['relocated_paths']=[]
        (root/'import.json').write_text(json.dumps(copied,ensure_ascii=False),encoding='utf-8')
        env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1','LOCALAPPDATA':str(root/'settings'),'INVOICE_MODELS_DIR':str(root/'models')}
        with (root/'worker.log').open('wb') as log:
            subprocess.run([sys.executable,'-B',__file__,'--worker',str(code),str(root)],cwd=code,env=env,stdout=log,stderr=log,check=True)
    a=json.loads((base/'legacy/comparison.json').read_text(encoding='utf-8'));b=json.loads((base/'electron/comparison.json').read_text(encoding='utf-8'))
    differences=sum(a.get(key)!=b.get(key) for key in set(a)|set(b))
    unchanged=hashes(input_root)==before
    result={'documents':len(a),'matchingDocuments':len(a)-differences,'differingDocuments':differences,'sourceFiles':len(before),'sourceHashesUnchanged':unchanged,'passed':a==b and unchanged,'independentOcrCacheCopy':(base/'electron/cache-mode.json').is_file(),'privateArtifacts':str(base)}
    (checkout/'validation-local/real-copy-parity.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='privateArtifacts'}))
    if not result['passed']:raise SystemExit(1)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--worker':worker(*sys.argv[2:])
    else:main()
