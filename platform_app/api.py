from contextlib import asynccontextmanager
from dataclasses import asdict
from io import BytesIO
import asyncio
import os
import json
import secrets
import shutil
import time
import uuid
import warnings
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request, Response, Depends, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, insert, update, delete

from .config import Settings, isolate_runtime
from .store import ACTIVE_JOB_STATES, Store, users, sessions, workspaces, jobs, Conflict, RateLimited, passwords
from .storage import Storage, safe_name, SUPPORTED_EXTENSIONS
from .tasks import Dispatcher, confirm_review, enqueue


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1024)


class WorkspaceInput(BaseModel):
    name: str = Field(default="新工作区", min_length=1, max_length=120)


class TaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    operation: str
    args: dict = Field(default_factory=dict)
    request_key: str = Field(min_length=1, max_length=80)


class ReviewPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_source_check: bool = Field(strict=True)


class ReviewConfirmInput(ReviewPreference):
    revision: int = Field(ge=0)
    request_key: str = Field(min_length=1, max_length=80)


class LegacyInput(BaseModel):
    revision: int
    payload: dict


class LocalInput(BaseModel):
    revision: int
    path: str

class ModelInstallInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    source: str='auto'
    request_key: str=Field(min_length=1,max_length=80)


def create_app(settings=None, dispatch=True):
    settings = settings or Settings.environment()
    settings.initialize()
    isolate_runtime(settings)
    store, storage = Store(settings.database), Storage(settings.root)
    dispatcher = Dispatcher(settings, store)

    @asynccontextmanager
    async def lifespan(app):
        from filelock import FileLock
        lock=FileLock(settings.root/".desktop.lock")
        if settings.mode=="desktop" and dispatch:lock.acquire(timeout=0)
        try:
            # Production schema is managed by Alembic, never by API startup.
            if settings.mode == "desktop":
                store.initialize()
                with store.transaction() as c:
                    if not c.execute(select(users.c.id).where(users.c.id == "desktop")).first():
                        c.execute(insert(users).values(id="desktop", username="desktop", password="disabled", role="admin"))
            if dispatch: dispatcher.start()
            yield
        finally:
            if dispatch: dispatcher.close()
            store.engine.dispose()
            lock.release()

    app = FastAPI(title="Invoice Platform", version="1", lifespan=lifespan,
                  docs_url="/api/docs" if settings.mode == "desktop" else None, redoc_url=None,max_body_size=1024**2)
    app.state.store, app.state.settings = store, settings
    app.state.closing = False

    @app.exception_handler(Conflict)
    async def conflict_handler(request, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(LookupError)
    async def missing_handler(request, error):
        return JSONResponse({"detail": "Resource not found"}, status_code=404)

    @app.exception_handler(RateLimited)
    async def rate_handler(request,error):
        return JSONResponse({"detail":str(error)},status_code=429,headers={"Retry-After":"60"})

    @app.exception_handler(ValueError)
    async def value_handler(request, error):
        from .errors import diagnostic
        return JSONResponse({"detail":diagnostic(error,settings)}, status_code=400)

    @app.middleware("http")
    async def request_boundary(request, call_next):
        if request.url.path.startswith("/api/v1/") and request.url.path not in ("/api/v1/health","/api/v1/auth/login"):
            try:identity(request)
            except HTTPException as error:return JSONResponse({"detail":error.detail},status_code=error.status_code)
        if request.method in ("POST", "PATCH", "DELETE", "PUT"):
            origin = request.headers.get("origin")
            allowed = {settings.origin}
            if settings.mode == "desktop": allowed.add("null")
            if origin and origin not in allowed:
                return JSONResponse({"detail": "Origin rejected"}, status_code=403)
        length = request.headers.get("content-length", "0")
        if length.isdigit() and int(length) > settings.batch_limit+1024*1024:
            return JSONResponse({"detail": "Request too large"}, status_code=413)
        # Never enable credentialed cross-origin access to the local backend.
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        if request.url.path.startswith("/api/"): response.headers["Cache-Control"] = "no-store"
        return response

    def identity(request: Request):
        if settings.mode == "desktop":
            if not secrets.compare_digest(request.headers.get("authorization", ""), "Bearer "+settings.token):
                raise HTTPException(401, "Local session required")
            return {"owner": "desktop", "username": "desktop", "role": "admin", "csrf": ""}
        user = store.session(request.cookies.get("invoice_session", ""))
        if not user: raise HTTPException(401, "请登录")
        if request.method not in ("GET", "HEAD") and not secrets.compare_digest(user["csrf"], request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, "CSRF check failed")
        return user

    def owned(identity, user):
        with store.engine.connect() as c:
            return store.workspace(c, identity, user["owner"])

    def public_job(job):
        value={k:job.get(k) for k in ("id", "workspace", "operation", "status", "progress", "result", "error", "created")}
        if isinstance(value['error'],str):
            try:value['error']=json.loads(value['error'])
            except (ValueError,TypeError):value['error']={'code':'TASK_FAILED','message':value['error'],'diagnostic_id':None}
        return value

    def find_document(workspace, fid):
        try:return workspace.document(fid)
        except StopIteration:raise LookupError("Document not found")

    # Canonical task names are aliases, subject to the same ownership and device checks.
    task_methods = {"recognition.run": "scan", "review.save": "edit",
                    "export.plan": "plan", "export.execute": "execute_plan"}

    @app.get("/api/v1/capabilities")
    def capabilities(user=Depends(identity)):
        from invoice_core.contracts import API_VERSION
        return {"version": API_VERSION, "transport": "http", "tasks": task_methods,
                "methods": ["system.capabilities", "document.import", "review.detail",
                            "matching.suggest", "preview.render", "task.status", *task_methods],
                "local_paths": settings.mode == "desktop"}

    @app.get("/api/v1/health")
    def health():
        return {"status": "ready", "mode": settings.mode}

    @app.post("/api/v1/desktop/shutdown")
    def shutdown(user=Depends(identity)):
        if settings.mode!="desktop":raise HTTPException(404)
        # Close streams and the task worker before Uvicorn waits for open SSE
        # requests. Otherwise desktop shutdown can time out and orphan a worker.
        app.state.closing = True
        dispatcher.close()
        callback=getattr(app.state,"shutdown",None)
        if callback:callback()
        return {"ok":True}

    @app.post("/api/v1/auth/login")
    def login(body: Login, request: Request, response: Response):
        if settings.mode != "server": raise HTTPException(404)
        result = store.login(body.username, body.password, request.client.host if request.client else "unknown")
        if result is None: raise HTTPException(401, "账号或密码不正确")
        response.set_cookie("invoice_session", result.pop("token"), httponly=True, secure=True, samesite="strict", max_age=8*3600, path="/")
        return result

    @app.get("/api/v1/auth/me")
    def me(user=Depends(identity)):
        return {k:user[k] for k in ("username", "role", "csrf")}

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, response: Response, user=Depends(identity)):
        with store.transaction() as c:
            c.execute(delete(sessions).where(sessions.c.hash == store.digest(request.cookies.get("invoice_session", ""))))
        response.delete_cookie("invoice_session", secure=settings.mode == "server", httponly=True, samesite="strict")
        return {"ok": True}

    @app.post("/api/v1/auth/password")
    def password(body: Login, user=Depends(identity)):
        if body.username != user["username"] or user["owner"] == "desktop": raise HTTPException(400)
        store.account(user["username"], body.password, reset=True)
        return {"ok": True, "login_required": True}

    @app.get("/api/v1/workspaces")
    def list_workspaces(user=Depends(identity)):
        with store.engine.connect() as c:
            rows = c.execute(select(workspaces).where(workspaces.c.owner == user["owner"]).order_by(workspaces.c.created.desc())).mappings().all()
        return [{"id":r["id"], "name":r["name"], "revision":r["revision"], "busy":r["busy"], "count":len(r["payload"]["documents"])} for r in rows]

    @app.post("/api/v1/workspaces", status_code=201)
    def create_workspace(body: WorkspaceInput, user=Depends(identity)):
        identity = uuid.uuid4().hex
        workspace = storage.create(identity)
        with store.transaction() as c:
            c.execute(insert(workspaces).values(id=identity, owner=user["owner"], name=body.name, revision=0, payload=workspace.payload(), busy=None, created=time.time()))
            store.record(c, user["owner"], "workspace_create", identity)
        return {"id":identity, "revision":0, "name":body.name}

    @app.get("/api/v1/workspaces/{wid}")
    def details(wid: str, user=Depends(identity)):
        row = owned(wid, user)
        from invoice_core.models import Workspace
        from invoice_core.matching import suggestions, group_summary
        workspace = Workspace.from_payload(row["payload"])
        def name(fid):
            document=find_document(workspace,fid)
            return Path(document.paths[0]).name if document.paths else fid
        from invoice_core.reports import validate_settings,business_rows
        return {"id":wid, "name":row["name"], "revision":row["revision"], "busy":row["busy"], "count":len(workspace.documents),
                "groups":[dict(summary,valid=summary["confirmed"],files=[{"id":fid,"name":name(fid)} for fid in g.file_ids]) for g in workspace.groups for summary in [group_summary(workspace,g)]],
                "suggestions":[dict(asdict(s),order_name=name(s.order_id),invoice_name=name(s.invoice_id)) for s in suggestions(workspace)],
                "export_settings":validate_settings(workspace.export_settings), "association_settings":workspace.association_settings,
                "business_preview":[entry['values'] for entry in business_rows(workspace)][:100],
                **({'input_root':workspace.input_root,'output_root':workspace.output_root} if settings.mode=='desktop' else {}),
                "input_files":[p.relative_to(storage.directory(wid)/"input").as_posix() for p in (storage.directory(wid)/"input").rglob("*") if p.is_file()]}

    @app.get("/api/v1/workspaces/{wid}/documents")
    def documents(wid: str, offset: int=Query(0,ge=0), limit: int=Query(100,ge=1,le=1000), query: str="", kind: str="all", state: str="all", user=Depends(identity)):
        from invoice_core.review import document_issues,invoice_duplicates
        row = owned(wid, user)
        from invoice_core.models import Workspace
        workspace = Workspace.from_payload(row["payload"])
        duplicate_ids={d.file_id for values in invoice_duplicates(workspace).values() for d in values if len(values)>1}
        items = []
        for document in workspace.documents:
            if kind!="all" and document.effective_kind!=kind:continue
            if state=="reviewed" and not document.reviewed:continue
            if state=="unreviewed" and document.reviewed:continue
            if state=="excluded" and not document.excluded:continue
            if state=="inactive" and document.active:continue
            if state=='abnormal' and not document_issues(workspace,document):continue
            if state=='duplicate' and len(document.paths)<2 and document.file_id not in duplicate_ids:continue
            name = Path(document.paths[0]).name if document.paths else document.file_id
            if query.casefold() not in (name+' '+json.dumps(document.values,ensure_ascii=False)).casefold(): continue
            items.append({"id":document.file_id, "name":name, "kind":document.effective_kind,
                          "values":document.values, "issues":document_issues(workspace,document), "reviewed":document.reviewed, "excluded":document.excluded, "active":document.active})
        visible=items[offset:offset+limit]
        pending=[item for item in visible if not item['reviewed'] and not item['excluded']]
        from invoice_core.preview import anchors
        preferred=min(pending or visible,key=lambda item:min(a.priority for a in anchors(find_document(workspace,item['id']),item['issues'])))['id'] if visible else None
        return {"total":len(items), "items":visible,"preferred":preferred, "revision":row["revision"]}

    @app.post('/api/v1/workspaces/{wid}/desktop-output')
    def desktop_output(wid:str,body:LocalInput,user=Depends(identity)):
        if settings.mode!='desktop':raise HTTPException(404)
        from invoice_core.models import Workspace
        from standalone.workflow import validate_roots
        from invoice_core.review import save_workspace
        selected=Path(body.path).resolve()
        if not selected.is_dir():raise ValueError('Invalid output directory')
        target=selected/('invoice-work-'+uuid.uuid4().hex[:8])
        with store.transaction() as c:
            row=store.workspace(c,wid,user['owner']);store.writable(row,body.revision)
            workspace=Workspace.from_payload(row['payload'])
            validate_roots(Path(workspace.input_root),target)
            target.mkdir(exist_ok=False)
            workspace.output_root=str(target);workspace.revision=row['revision']+1
            save_workspace(workspace)
            c.execute(update(workspaces).where(workspaces.c.id==wid).values(payload=workspace.payload(),revision=workspace.revision))
        return {'path':str(target),'revision':workspace.revision}

    @app.get("/api/v1/workspaces/{wid}/documents/{fid}")
    def document(wid: str, fid: str, user=Depends(identity)):
        from invoice_core.models import Workspace
        from invoice_core.review import document_issues
        from invoice_core.preview import anchors
        row = owned(wid, user)
        workspace = Workspace.from_payload(row["payload"])
        item = find_document(workspace,fid)
        return {"id":fid, "kind":item.effective_kind, "revision":row["revision"], "busy":row["busy"],
                "reviewed":item.reviewed, "name":Path(item.paths[0]).name if item.paths else fid, "values":item.values, "completion_enabled":workspace.association_settings.get("date_rules",{}).get("completion",True), "detected":item.detected, "overrides":item.overrides,
                "business_metadata":workspace.business_metadata.get(fid,{}),
                "issues":document_issues(workspace,item), "anchors":[asdict(a) for a in anchors(item,document_issues(workspace,item))]}

    @app.get("/api/v1/workspaces/{wid}/documents/{fid}/original")
    def original(wid: str,fid: str,user=Depends(identity)):
        from invoice_core.models import Workspace
        document=find_document(Workspace.from_payload(owned(wid,user)["payload"]),fid)
        target=storage.original(wid,document)
        return FileResponse(target,filename=target.name,media_type="application/octet-stream")

    @app.get("/api/v1/workspaces/{wid}/documents/{fid}/desktop-path")
    def desktop_path(wid: str,fid: str,user=Depends(identity)):
        if settings.mode!="desktop":raise HTTPException(404)
        from invoice_core.models import Workspace
        document=find_document(Workspace.from_payload(owned(wid,user)["payload"]),fid)
        return {"path":str(storage.original(wid,document))}

    @app.get("/api/v1/options")
    def options(user=Depends(identity)):
        import rename_invoices_orders as processor
        from invoice_core.reports import ALL_COLUMNS
        return {"name_template":processor.DEFAULT_NAME_TEMPLATE,"template_fields":sorted(processor.ALLOWED_TEMPLATE_FIELDS),"columns":ALL_COLUMNS}

    @app.get('/api/v1/preferences')
    def preferences(user=Depends(identity)):
        path=settings.root/'users'/user['owner']/'preferences.json'
        if not path.is_file():return {}
        value=json.loads(path.read_text(encoding='utf-8'))
        if settings.mode!='desktop':value.pop('output_path',None)
        return value

    @app.put('/api/v1/preferences')
    def save_preferences(body:dict,user=Depends(identity)):
        allowed={'device','force','only_changed','dry_run','tab','workspace','csv','csv_template','model_source','split','preview_visible','csv_tasks'}
        if settings.mode=='desktop':allowed.add('output_path')
        if set(body)-allowed or len(json.dumps(body))>8192:raise ValueError('Invalid preferences')
        from order_date.onnx_runtime import valid_device
        if not valid_device(body.get('device','auto')) or body.get('tab','standalone') not in ('csv','standalone'):raise ValueError('Invalid preferences')
        if body.get('workspace'):owned(body['workspace'],user)
        path=settings.root/'users'/user['owner']/'preferences.json';path.parent.mkdir(parents=True,exist_ok=True)
        temporary=path.with_name(uuid.uuid4().hex+'.tmp');temporary.write_text(json.dumps(body,ensure_ascii=False),encoding='utf-8');temporary.replace(path)
        return {'ok':True}

    @app.get('/api/v1/preferences/review')
    def review_preferences(user=Depends(identity)):
        if settings.mode != "desktop":
            raise HTTPException(404)
        path = settings.root / "users" / user["owner"] / "review-preferences.json"
        try:
            return ReviewPreference.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return ReviewPreference(full_source_check=False)

    @app.put('/api/v1/preferences/review')
    def save_review_preferences(body: ReviewPreference, user=Depends(identity)):
        if settings.mode != "desktop":
            raise HTTPException(404)
        path = settings.root / "users" / user["owner"] / "review-preferences.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(uuid.uuid4().hex + ".tmp")
        try:
            temporary.write_text(body.model_dump_json(), encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return body

    @app.post('/api/v1/workspaces/{wid}/documents/{fid}/confirm-review')
    def confirm_review_document(wid: str, fid: str, body: ReviewConfirmInput, user=Depends(identity)):
        if settings.mode != "desktop":
            raise HTTPException(404)
        return public_job(confirm_review(store, settings, user["owner"], wid, fid,
                                         body.revision, body.request_key, body.full_source_check))

    @app.get('/api/v1/workspaces/{wid}/next-problem')
    def next_problem(wid:str,after:str='',query:str='',kind:str='all',state:str='all',user=Depends(identity)):
        items=documents(wid,0,1000,query,kind,state,user)['items']
        total=documents(wid,0,1,query,kind,state,user)['total']
        for offset in range(1000,total,1000):items.extend(documents(wid,offset,1000,query,kind,state,user)['items'])
        start=next((i+1 for i,d in enumerate(items) if d['id']==after),0)
        for document in items[start:]+items[:start]:
            if not document['excluded'] and not document['reviewed']:
                return {'id':document['id']}
        return {'id':None}

    @app.post('/api/v1/workspaces/{wid}/report-preview')
    def report_preview(wid:str,body:dict,user=Depends(identity)):
        from invoice_core.models import Workspace
        from invoice_core.reports import validate_settings,business_rows,supplement_invoice_types
        from .tasks import apply_business_metadata
        row=owned(wid,user);store.writable(row,body.get('revision'))
        workspace=Workspace.from_payload(row['payload'])
        workspace.export_settings=validate_settings(body.get('export',workspace.export_settings))
        apply_business_metadata(workspace,body.get('metadata',{}))
        supplement_invoice_types(workspace)
        return {'rows':business_rows(workspace),'settings':workspace.export_settings}

    def render_document_page(wid, item, page, edge):
        from invoice_core.preview import SourceRenderer, SourceReference
        path = storage.original(wid, item)
        return SourceRenderer(capacity_bytes=0).render(SourceReference(item.file_id, item.file_hash, str(path)), page, edge=edge)

    @app.get("/api/v1/workspaces/{wid}/documents/{fid}/desktop-vlm-page")
    def desktop_vlm_page(wid: str, fid: str, revision: int=Query(ge=0), page: int=Query(ge=0,le=199),
                         check: bool=False, user=Depends(identity)):
        if settings.mode != "desktop":
            raise HTTPException(404)
        from base64 import b64encode
        from invoice_core.models import Workspace
        from platform_app.vlm import order_evidence
        row = owned(wid, user)
        if row["revision"] != revision or row["busy"]:
            raise HTTPException(409, "Workspace changed")
        if check:
            return Response(status_code=204)
        item = find_document(Workspace.from_payload(row["payload"]), fid)
        if item.effective_kind not in ("order", "mixed"):
            raise HTTPException(422, "Order page required")
        try:
            image, _ = render_document_page(wid, item, page, 1600)
            groups = order_evidence(item, page, image.size)
        except (OSError, ValueError, TypeError, IndexError, KeyError):
            raise HTTPException(422, "Order page unavailable") from None
        if not groups:
            return {"image": None, "groups": []}
        output = BytesIO()
        image.save(output, format="JPEG", quality=85)
        if output.tell() > 2 * 1024 * 1024:
            raise HTTPException(422, "Page image exceeds size limit")
        if owned(wid, user)["revision"] != revision:
            raise HTTPException(409, "Workspace changed")
        return {"image": b64encode(output.getvalue()).decode("ascii"), "groups": groups}

    @app.get("/api/v1/workspaces/{wid}/documents/{fid}/preview")
    def preview(wid: str, fid: str, page: int=Query(0,ge=0,le=199), anchor: int=Query(0,ge=0), region: bool=False, user=Depends(identity)):
        from invoice_core.models import Workspace
        from invoice_core.preview import anchors, project_box
        from invoice_core.review import document_issues
        from PIL import ImageDraw
        workspace=Workspace.from_payload(owned(wid,user)["payload"])
        item = find_document(workspace,fid)
        image, count = render_document_page(wid, item, page, 1600)
        points=anchors(item,document_issues(workspace,item))
        point=points[min(anchor,len(points)-1)] if points else None
        box=project_box(point,image.width,image.height) if point and point.page_index==page else None
        if box:
            if region:
                x,y,right,bottom=box
                crop=(max(0,int(x-25)),max(0,int(y-25)),min(image.width,int(right+25)),min(image.height,int(bottom+25)))
                image=image.crop(crop);box=(x-crop[0],y-crop[1],right-crop[0],bottom-crop[1])
            else:image=image.copy()
            ImageDraw.Draw(image).rectangle(box,outline="#2563eb" if point.source_name=="pdf_text" else "#b45309",width=3)
        output=BytesIO();image.save(output,format="PNG")
        return Response(output.getvalue(),media_type="image/png",headers={"X-Page-Count":str(count)})

    def parse_upload(path, name):
        suffix = Path(name).suffix.lower()
        if suffix == ".csv": return
        if suffix not in SUPPORTED_EXTENSIONS: raise ValueError("Unsupported format")
        if suffix == ".pdf":
            import pypdfium2 as pdfium
            from order_date.pdf_lock import PDF_LOCK
            with PDF_LOCK, pdfium.PdfDocument(path) as pdf:
                if not 1 <= len(pdf) <= 200: raise ValueError("PDF page limit exceeded")
        else:
            from PIL import Image
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as image:
                    if image.width*image.height > 25_000_000: raise ValueError("Image pixel limit exceeded")
                    image.verify()

    def validate_upload(path,name):
        try:parse_upload(path,name)
        except Exception as error:
            raise ValueError("Unreadable or unsupported input file") from error

    @app.post("/api/v1/workspaces/{wid}/files",max_body_size=settings.batch_limit+1024*1024)
    async def upload(wid: str, revision: int=Form(...), files: list[UploadFile]=File(...), user=Depends(identity)):
        stage=storage.directory(wid)/"staging"/uuid.uuid4().hex
        # Ownership and revision are checked before touching workspace data.
        with store.transaction() as c:
            row=store.workspace(c,wid,user["owner"]);store.writable(row,revision)
        stage.mkdir()
        total=0
        try:
            for index,file in enumerate(files):
                name=str(safe_name(file.filename or ""))
                target=stage/name
                if target.exists(): raise ValueError("Duplicate upload name")
                target.parent.mkdir(parents=True,exist_ok=True)
                size=0
                with target.open("xb") as output:
                    while chunk:=await file.read(1024*1024):
                        size+=len(chunk);total+=len(chunk)
                        if size>settings.file_limit or total>settings.batch_limit: raise HTTPException(413,"Upload size limit exceeded")
                        output.write(chunk)
                validate_upload(target,name)
            with store.transaction() as c:
                row=store.workspace(c,wid,user["owner"]);store.writable(row,revision)
                incoming=[p for p in stage.rglob("*") if p.is_file()]
                for path in incoming:
                    destination=storage.directory(wid)/"input"/path.relative_to(stage)
                    if destination.exists(): raise Conflict("File already exists; uploads never overwrite originals")
                moved=[]
                try:
                    for path in incoming:
                        destination=storage.directory(wid)/"input"/path.relative_to(stage)
                        destination.parent.mkdir(parents=True,exist_ok=True);path.replace(destination);moved.append(destination)
                    payload=dict(row["payload"],revision=revision+1)
                    c.execute(update(workspaces).where(workspaces.c.id==wid).values(revision=revision+1,payload=payload))
                    store.record(c,user["owner"],"files_import",wid)
                except BaseException:
                    for path in moved:path.unlink(missing_ok=True)
                    raise
            return {"count":len(files),"revision":revision+1}
        finally:
            shutil.rmtree(stage,ignore_errors=True)
            for file in files:await file.close()

    @app.post("/api/v1/workspaces/{wid}/local-import")
    def local_import(wid: str, body: LocalInput, user=Depends(identity)):
        if settings.mode!="desktop":raise HTTPException(404)
        source=Path(body.path).resolve()
        if not source.is_dir():raise ValueError("Directory missing")
        with store.transaction() as c:
            row=store.workspace(c,wid,user["owner"]);store.writable(row,body.revision)
            candidates=[p for p in source.rglob("*") if p.is_file() and p.suffix.lower() in {*SUPPORTED_EXTENSIONS,".csv"}]
            total=0
            for path in candidates:
                if path.is_symlink() or not path.resolve().is_relative_to(source):raise ValueError("External links are not allowed")
                size=path.stat().st_size;total+=size
                if size>settings.file_limit or total>settings.batch_limit:raise HTTPException(413)
                validate_upload(path,path.name)
                target=storage.directory(wid)/"input"/path.relative_to(source)
                if target.exists():raise Conflict("File already exists")
            copied=[]
            try:
                for path in candidates:
                    target=storage.directory(wid)/"input"/path.relative_to(source)
                    target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target);copied.append(target)
                payload=dict(row["payload"],revision=body.revision+1)
                c.execute(update(workspaces).where(workspaces.c.id==wid).values(payload=payload,revision=body.revision+1))
            except BaseException:
                for path in copied:path.unlink(missing_ok=True)
                raise
        return {"count":len(candidates),"revision":body.revision+1}

    @app.post("/api/v1/workspaces/{wid}/documents/{fid}/local-relocate")
    def local_relocate(wid: str,fid: str,body: LocalInput,user=Depends(identity)):
        if settings.mode!="desktop":raise HTTPException(404)
        from invoice_core.models import Workspace
        from invoice_core.review import relocate_source
        from invoice_core.files import sha256_path
        source=Path(body.path).resolve()
        if not source.is_file() or source.stat().st_size>settings.file_limit:raise ValueError("Invalid source")
        validate_upload(source,source.name)
        with store.transaction() as c:
            row=store.workspace(c,wid,user["owner"]);store.writable(row,body.revision)
            workspace=Workspace.from_payload(row["payload"])
            document=find_document(workspace,fid)
            if sha256_path(source)!=document.file_hash:raise ValueError("Original content differs")
            target=storage.directory(wid)/"input"/(uuid.uuid4().hex+source.suffix.lower())
            shutil.copy2(source,target)
            try:
                relocate_source(workspace,fid,target)
                workspace.revision=max(body.revision+1,workspace.revision)
                c.execute(update(workspaces).where(workspaces.c.id==wid).values(payload=workspace.payload(),revision=workspace.revision))
            except BaseException:target.unlink(missing_ok=True);raise
        return {"revision":workspace.revision}

    @app.post("/api/v1/workspaces/{wid}/import-legacy")
    def import_legacy(wid: str, body: LegacyInput, user=Depends(identity)):
        with store.transaction() as c:
            row=store.workspace(c,wid,user["owner"]);store.writable(row,body.revision)
            workspace=storage.import_legacy(wid,body.payload)
            workspace.revision=body.revision+1
            c.execute(update(workspaces).where(workspaces.c.id==wid).values(payload=workspace.payload(),revision=workspace.revision))
        return {"revision":workspace.revision}

    @app.get("/api/v1/workspaces/{wid}/export-workspace")
    def export_workspace(wid: str,user=Depends(identity)):
        row=owned(wid,user)
        return Response(json.dumps(storage.portable(wid,row["payload"]),ensure_ascii=False),media_type="application/json",headers={"Content-Disposition":'attachment; filename="workspace.json"'})

    @app.post("/api/v1/workspaces/{wid}/tasks",status_code=202)
    def submit(wid: str,body: TaskInput,user=Depends(identity)):
        body.operation = task_methods.get(body.operation, body.operation)
        if settings.mode == "desktop" and os.environ.get("INVOICE_OCR_BACKEND") == "onnx":
            from order_date.onnx_runtime import valid_device
            if not valid_device(body.args.get("device", "auto")):
                raise ValueError("Invalid OCR device")
        if body.operation=="models" and user["role"]!="admin":raise HTTPException(403)
        if settings.mode=="server":
            if body.args.get('device','cpu') not in ('cpu','auto'):raise ValueError('CPU deployment only')
            body.args['device']='cpu'
        return public_job(enqueue(store,user["owner"],wid,body.revision,body.operation,body.args,body.request_key))

    @app.get("/api/v1/tasks/{jid}")
    def task(jid: str,user=Depends(identity)):
        return public_job(store.task(jid,user['owner']))

    @app.post("/api/v1/tasks/{jid}/gpu/{action}")
    def control_gpu_task(jid: str, action: Literal["retry", "cancel"], user=Depends(identity)):
        if settings.mode != "desktop":
            raise HTTPException(404)
        return public_job(store.control_gpu_task(jid, user["owner"], action))

    @app.get("/api/v1/tasks/{jid}/events")
    def events(jid: str,request: Request,user=Depends(identity)):
        task(jid,user)
        request_cookie=request.cookies.get("invoice_session","")
        async def stream():
            previous=None
            while not app.state.closing:
                if settings.mode=="server" and store.session(request_cookie) is None:break
                # Recheck ownership/session through the polling endpoint on reconnect.
                data=task(jid,user)
                serialized=json.dumps(data,ensure_ascii=False)
                if serialized!=previous:
                    yield f"event: progress\ndata: {serialized}\n\n";previous=serialized
                else:yield ": keepalive\n\n"
                if data["status"] not in ACTIVE_JOB_STATES:break
                await asyncio.sleep(.5)
        return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})

    @app.get("/api/v1/workspaces/{wid}/downloads/{name}")
    def download(wid: str,name: str,user=Depends(identity)):
        owned(wid,user)
        if len(name)!=36 or not name.endswith(".zip") or any(ch not in "0123456789abcdef" for ch in name[:-4]):raise LookupError()
        target=storage.directory(wid)/"downloads"/name
        if not target.is_file():raise LookupError()
        return FileResponse(target,filename="invoice-results.zip",media_type="application/zip")

    @app.post('/api/v1/workspaces/{wid}/desktop-export')
    def desktop_export(wid:str,body:dict,user=Depends(identity)):
        if settings.mode!='desktop':raise HTTPException(404)
        owned(wid,user)
        name=body.get('name','')
        if len(name)!=36 or not name.endswith('.zip') or any(ch not in '0123456789abcdef' for ch in name[:-4]):raise LookupError()
        archive=storage.directory(wid)/'downloads'/name
        if not archive.is_file():raise LookupError()
        destination=Path(body.get('path','')).resolve()
        if not destination.is_dir():raise ValueError('Invalid output directory')
        # An explicitly selected desktop output is already complete; do not copy it again.
        with store.engine.connect() as c:
            job=c.execute(select(jobs).where(jobs.c.id==name[:-4],jobs.c.workspace==wid,jobs.c.owner==user['owner'])).mappings().first()
        if job and job['result'] and job['result'].get('desktop_directory'):
            actual=Path(job['result']['desktop_directory']).resolve()
            report=Path(job['result']['desktop_report']).resolve()
            root=Path(owned(wid,user)['payload']['output_root']).resolve()
            if actual.is_relative_to(root) and actual.is_relative_to(destination) and actual.is_dir() and report.is_relative_to(actual) and report.is_file():
                return {'path':str(actual),'report_path':str(report)}
        # Always create a fresh batch: never overwrite user-selected directory contents.
        destination=destination/('invoice-results-'+uuid.uuid4().hex[:12])
        import zipfile,stat
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                relative=safe_name(member.filename.rstrip('/'))
                if stat.S_ISLNK(member.external_attr>>16):raise ValueError('Invalid archive')
            destination.mkdir()
            bundle.extractall(destination)
        reports=sorted(destination.rglob('*.xlsx'),key=lambda p:('详细' in p.name,len(p.parts),p.name))
        return {'path':str(destination),'report_path':str(reports[0]) if reports else None}

    def desktop_ocr():
        if settings.mode != 'desktop' or os.environ.get("INVOICE_OCR_BACKEND") != "onnx":
            raise HTTPException(404)
        from order_date.onnx_runtime import device_report
        return device_report

    @app.get("/api/v1/ocr/devices")
    def ocr_devices(user=Depends(identity)):
        return desktop_ocr()(settings.model_source)

    @app.post("/api/v1/ocr/benchmark")
    def benchmark_ocr(user=Depends(identity)):
        return desktop_ocr()(settings.model_source, refresh=True)

    @app.get("/api/v1/models")
    def models(user=Depends(identity)):
        from order_date.model_manager import inspect_models,DEFAULT_MANIFEST
        from .store import runtime_jobs
        status=inspect_models(models_dir=settings.model_source)
        with store.engine.connect() as c:
            active=c.execute(select(runtime_jobs).where(runtime_jobs.c.status.in_(['queued','running'])).order_by(runtime_jobs.c.created)).mappings().first()
            latest=c.execute(select(runtime_jobs).where(runtime_jobs.c.owner==user['owner']).order_by(runtime_jobs.c.created.desc())).mappings().first()
        config=json.loads(DEFAULT_MANIFEST.read_text(encoding='utf-8'))
        onnx_desktop = settings.mode == "desktop" and os.environ.get("INVOICE_OCR_BACKEND") == "onnx"
        gpu_ready = False
        if settings.mode == "desktop" and not onnx_desktop:
            from order_date.ocr_runtime import gpu_available
            gpu_ready = gpu_available()
        value={'ready':status.ready,'state':'ready' if status.ready else 'missing',
               'message':'模型已就绪（校验通过）' if status.ready else '模型未安装或校验失败，请获取模型',
               'version':config.get('bundle',{}).get('version'), 'sources':['auto','github','mirror'],
               'can_install':user['role']=='admin',
               'devices':[{'id':'auto','label':'自动','available':True},{'id':'cpu','label':'CPU','available':True},
                          {'id':'gpu:0','label':'独显','available':gpu_ready}],
               'task':public_job(active) if active and active['owner']==user['owner'] else public_job(latest) if latest else None,
               'installing':active is not None}
        if onnx_desktop:
            from order_date.onnx_runtime import devices
            value.update(can_install=False, embedded=True, devices=[
                {"id":"auto","label":"自动选择最佳设备","available":True},
                *({"id":d.id,"label":d.name,"available":True} for d in devices())])
        if settings.mode=='desktop':value.update(directory=str(settings.model_source),validation_message=status.message)
        return value

    @app.post('/api/v1/models/install',status_code=202)
    def install_models(body:ModelInstallInput,user=Depends(identity)):
        if os.environ.get("INVOICE_OCR_BACKEND") == "onnx":
            raise HTTPException(409, "请重新安装内置模型")
        if user['role']!='admin':raise HTTPException(403)
        from .runtime_tasks import enqueue_models
        return public_job(enqueue_models(store,user['owner'],body.source,body.request_key))

    @app.get("/api/v1/dictionary")
    def dictionary(user=Depends(identity)):
        path=settings.root/"users"/user["owner"]/"InvoiceAttachmentTool/dictionaries/custom.json"
        if not path.exists():return {"schema_version":1,"version":"custom-1","entries":[],"corrections":[]}
        return json.loads(path.read_text(encoding="utf-8"))

    @app.post("/api/v1/dictionary")
    def update_dictionary(body: dict,user=Depends(identity)):
        from payment_info.item_dictionary import validate_dictionary
        value=validate_dictionary(body)
        with store.transaction() as c:
            c.execute(select(users.c.id).where(users.c.id==user["owner"]).with_for_update()).first()
            if c.execute(select(jobs.c.id).where(jobs.c.owner==user["owner"],jobs.c.status.in_(ACTIVE_JOB_STATES))).first():
                raise Conflict("Wait for active tasks before changing dictionary")
            target=settings.root/"users"/user["owner"]/"InvoiceAttachmentTool/dictionaries/custom.json"
            target.parent.mkdir(parents=True,exist_ok=True)
            temporary=target.with_suffix("."+uuid.uuid4().hex+".tmp")
            temporary.write_text(json.dumps(value,ensure_ascii=False),encoding="utf-8");temporary.replace(target)
            store.record(c,user["owner"],"dictionary_update",user["owner"])
        return {"ok":True}

    @app.delete("/api/v1/workspaces/{wid}")
    def remove(wid: str,revision: int,user=Depends(identity)):
        with store.transaction() as c:
            row=store.workspace(c,wid,user["owner"]);store.writable(row,revision)
            c.execute(delete(jobs).where(jobs.c.workspace==wid))
            c.execute(delete(workspaces).where(workspaces.c.id==wid))
            store.record(c,user["owner"],"workspace_delete",wid)
        shutil.rmtree(storage.directory(wid))
        return {"ok":True}

    assets=Path(__file__).resolve().parents[1]/"dist"/"web"
    if assets.is_dir():app.mount("/",StaticFiles(directory=assets,html=True),name="web")
    return app
