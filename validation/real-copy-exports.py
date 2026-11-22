"""Local-only legacy/new report, sequence and attachment comparison.

Uses the private copies made by real-copy-parity.py. Business values and workbook
snapshots never leave the OS temporary directory; only aggregate results are
written to the ignored validation-local directory.
"""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile


def worker(code,root):
    sys.path.insert(0,code)
    # Make newly generated group identifiers reproducible across the two runs;
    # otherwise UUIDs can change tie-breaking and audit cells without a rule change.
    import uuid,random
    rng=random.Random(20261119)
    uuid.uuid4=lambda:uuid.UUID(int=rng.getrandbits(128),version=4)
    from standalone.models import Workspace
    from standalone.review import confirm_all_documents
    from standalone.auto_link import auto_link
    from standalone.business_export import supplement_invoice_types
    from standalone.exporter import build_plan,execute_plan
    from openpyxl import load_workbook
    from urllib.parse import unquote
    root=Path(root)
    workspace=Workspace.from_payload(json.loads(next((root/'output').glob('*.json')).read_text(encoding='utf-8')))
    export_root=root.parent/'exports'/root.name
    workspace.output_root=str(export_root)
    confirm_all_documents(workspace);auto_link(workspace);supplement_invoice_types(workspace)
    plan=build_plan(workspace,unmatched_folder='未关联附件')
    report,outcomes=execute_plan(workspace,plan,simple=True,detailed=True)
    directory=report.parent
    def normalize(value,base=None):
        if not isinstance(value,str):return value.isoformat() if hasattr(value,'isoformat') else value
        text=unquote(value).replace('\\','/')
        if base is not None:
            if text.startswith('file:///'):text=text[8:]
            elif not Path(text).is_absolute():text=str((base/text).resolve()).replace('\\','/')
        return text.replace(str(directory).replace('\\','/'),'<BATCH>').replace(str(export_root).replace('\\','/'),'<OUTPUT>').replace(str(root/'input').replace('\\','/'),'<INPUT>').replace(Path(plan.batch_dir).name,'<BATCH>')
    tables={}
    for filename in directory.rglob('*.xlsx'):
        book=load_workbook(filename,data_only=False)
        tables[filename.relative_to(directory).as_posix()]={sheet.title:[
            [cell.coordinate,normalize(cell.value),normalize(cell.hyperlink.target,filename.parent) if cell.hyperlink and cell.hyperlink.target else None]
            for row in sheet for cell in row if cell.value is not None] for sheet in book}
    attachments={p.relative_to(directory).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*')
                 if p.is_file() and p.suffix.lower() in ('.pdf','.png','.jpg','.jpeg','.bmp','.tif','.tiff')}
    result={'schema':3,'tables':tables,'attachments':attachments,'sequence':[[op.sequence,op.file_id,op.inclusion,op.destination] for op in plan.operations],
            'copyFailures':sum(o.get('status')=='COPY_FAILED' for o in outcomes)}
    (root/'export-comparison.json').write_text(json.dumps(result,ensure_ascii=False,default=str),encoding='utf-8')


def main():
    checkout=Path(__file__).resolve().parents[1]
    candidates=sorted(Path(tempfile.gettempdir()).glob('invoice-private-parity-*'),key=lambda p:p.stat().st_mtime)
    base=candidates[-1]
    for name,code in (('legacy',checkout.parent/'invoice-tool-dev'),('electron',checkout)):
        root=base/name
        if not (root/'comparison.json').is_file():
            print('Private OCR/business comparison not complete; retry after it finishes.');raise SystemExit(2)
        existing=root/'export-comparison.json'
        if existing.exists() and json.loads(existing.read_text(encoding='utf-8')).get('schema')==3:continue
        with (root/'export-worker.log').open('wb') as log:
            subprocess.run([sys.executable,'-B',__file__,'--worker',str(code),str(root)],cwd=code,
                           env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1','LOCALAPPDATA':str(root/'settings')},stdout=log,stderr=log,check=True)
    a=json.loads((base/'legacy/export-comparison.json').read_text(encoding='utf-8'))
    b=json.loads((base/'electron/export-comparison.json').read_text(encoding='utf-8'))
    result={'reportContentsMatch':a['tables']==b['tables'],'attachmentListsAndHashesMatch':a['attachments']==b['attachments'],
            'sequenceAndInclusionMatch':a['sequence']==b['sequence'],'reportCount':len(a['tables']),'attachmentCount':len(a['attachments']),
            'copyFailures':a['copyFailures']+b['copyFailures']}
    result['passed']=all(result[key] for key in ('reportContentsMatch','attachmentListsAndHashesMatch','sequenceAndInclusionMatch')) and result['copyFailures']==0
    (checkout/'validation-local/real-copy-exports.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result));raise SystemExit(0 if result['passed'] else 1)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--worker':worker(*sys.argv[2:])
    else:main()
