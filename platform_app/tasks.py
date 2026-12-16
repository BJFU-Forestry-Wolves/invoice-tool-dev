"""Serial, persistent jobs; CPU/legacy domain work never runs on the API loop."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
import zipfile

from sqlalchemy import select, insert, update
from .config import Settings, isolate_runtime
from .store import ACTIVE_JOB_STATES, Store, jobs, users, workspaces, Conflict
from .storage import Storage

OPERATIONS = {"scan", "confirm", "confirm_all", "edit", "group", "unlink", "exclude", "reject",
              "associate", "reassociate", "region", "settings", "plan", "execute_plan", "report", "detail_report", "organize", "clear_cache", "models", "csv", "accept_names", "metadata", "relocate"}


def enqueue(store, owner, workspace_id, revision, operation, args, key):
    record, _ = reserve_task(store, owner, workspace_id, revision, operation, args, key)
    return record


def reserve_task(store, owner, workspace_id, revision, operation, args, key, *, running=False):
    if operation not in OPERATIONS or not key or len(key) > 80:
        raise ValueError("Invalid task")
    with store.transaction() as c:
        # Serialize quota checks per account (and all writes on SQLite).
        c.execute(select(users.c.id).where(users.c.id == owner).with_for_update()).first()
        workspace = store.workspace(c, workspace_id, owner)
        prior = c.execute(select(jobs).where(jobs.c.owner == owner, jobs.c.request_key == key)).mappings().first()
        if prior:
            if prior["workspace"] != workspace_id or prior["operation"] != operation or prior["args"] != args:
                raise Conflict("Idempotency key already used for another request")
            return dict(prior), None
        store.writable(workspace, revision)
        active = c.execute(select(jobs.c.id).where(jobs.c.owner == owner, jobs.c.status.in_(ACTIVE_JOB_STATES))).all()
        if len(active) >= 2:
            raise Conflict("At most two unfinished tasks per user")
        identity = uuid.uuid4().hex
        record = dict(id=identity, owner=owner, workspace=workspace_id, operation=operation, args=args,
                      status="running" if running else "queued", progress={}, result=None, error=None, created=time.time(), request_key=key, finished=None)
        c.execute(insert(jobs).values(**record))
        c.execute(update(workspaces).where(workspaces.c.id == workspace_id).values(busy=identity))
        store.record(c, owner, "job_running" if running else "job_queued", identity)
        return record, workspace if running else None


def confirm_review(store, settings, owner, workspace_id, file_id, revision, key, full_source_check):
    from standalone.models import Workspace
    from standalone.review import confirm_documents, save_workspace

    args = {"file_ids": [file_id], "full_source_check": full_source_check}
    record, row = reserve_task(store, owner, workspace_id, revision, "confirm", args, key, running=True)
    if row is None:
        return record
    job_id = record["id"]
    try:
        workspace = Workspace.from_payload(row["payload"])
        if not any(document.file_id == file_id for document in workspace.documents):
            raise ValueError("Document not found")
        confirm_documents(workspace, [file_id], full_source_check=full_source_check)
        workspace.revision = max(revision + 1, workspace.revision)
        save_workspace(workspace)
        store.finish(job_id, "completed", payload=workspace.payload(), result={"revision": workspace.revision})
    except Exception as error:
        from .errors import diagnostic
        try:
            failure = diagnostic(error, settings)
        except OSError:
            failure = {"code": "TASK_FAILED", "message": "无法保存核验，请检查工作区的存储空间和写入权限。"}
        store.finish(job_id, "failed", error=json.dumps(failure, ensure_ascii=False))
    return store.task(job_id, owner)


GPU_WAIT_SECONDS = 30 * 60


def wait_for_gpu(store, job_id, fault):
    """Suspend in the task worker after it has released the failed GPU child."""
    from order_date.ocr_runtime import GPUCancelled
    from .errors import gpu_pause_reason

    expires_at = time.time() + GPU_WAIT_SECONDS
    if not store.pause_gpu(job_id, json.dumps(gpu_pause_reason(fault), ensure_ascii=False), expires_at):
        raise GPUCancelled("TASK_CANCELLED")
    deadline = time.monotonic() + GPU_WAIT_SECONDS
    while True:
        status = store.task(job_id)["status"]
        if status == "running":
            return
        if status != "paused":
            raise GPUCancelled("TASK_CANCELLED")
        if time.monotonic() >= deadline:
            raise GPUCancelled("GPU_WAIT_EXPIRED")
        time.sleep(.3)


def execute(job_id):
    from .runtime_tasks import execute_runtime
    if execute_runtime(job_id):return
    settings = Settings.environment()
    isolate_runtime(settings)
    store, storage = Store(settings.database), Storage(settings.root)
    with store.transaction() as c:
        job = c.execute(select(jobs).where(jobs.c.id == job_id).with_for_update()).mappings().first()
        if not job or job["status"] != "queued":
            return
        job = dict(job)
        row = store.workspace(c, job["workspace"], job["owner"])
        c.execute(update(jobs).where(jobs.c.id == job_id).values(status="running"))
    # Dictionary changes are isolated per owner, including OCR resource fingerprints.
    os.environ["LOCALAPPDATA"] = str(settings.root/"users"/job["owner"])
    from .worker_progress import WorkerProgress
    progress = WorkerProgress(store, job_id)
    from order_date.ocr_runtime import GPUCancelled, device_context
    try:
        from standalone.models import Workspace
        from standalone.review import save_workspace
        from task_progress import TaskProgress, progress_context
        workspace = Workspace.from_payload(row["payload"])
        reporter = TaskProgress(progress, job["operation"], ("scan", "verify", "model_init", "ocr", "rules", "associate", "plan", "copy", "excel", "save"))
        device = "cpu" if settings.mode == "server" else job["args"].get("device", "auto")
        retry_gpu = (lambda fault: wait_for_gpu(store, job_id, fault)) if device == "gpu:0" else None
        with progress, progress_context(reporter), device_context(device, retry_gpu):
            result, workspace = run_operation(job, workspace, settings, storage)
            # Persist exactly the same revision in the JSON and platform database.
            workspace.revision=max(row['revision']+1,workspace.revision)
            if '_plan' in result:
                from standalone.exporter import workspace_token
                plan=result.pop('_plan');plan['workspace_token']=workspace_token(workspace)
                (storage.directory(job['workspace'])/'staging'/(job_id+'.plan.json')).write_text(json.dumps(plan,ensure_ascii=False),encoding='utf-8')
                result['revision']=workspace.revision
            save_workspace(workspace)
        reporter.finish()
        store.finish(job_id, "completed", payload=workspace.payload(), result=result)
    except GPUCancelled as error:
        message = ("等待独显恢复已超时，任务已取消。" if str(error) == "GPU_WAIT_EXPIRED" else "已取消识别任务。")
        store.finish(job_id, "cancelled", error=json.dumps({"code": str(error), "message": message}, ensure_ascii=False))
    except (Exception,SystemExit) as error:
        # Error classes are sufficient for diagnostics here; don't publish paths/raw OCR.
        from .errors import diagnostic
        store.finish(job_id, "failed", error=json.dumps(diagnostic(error,settings),ensure_ascii=False))
    finally:
        store.engine.dispose()


def apply_business_metadata(workspace,metadata):
    from standalone.business_export import business_rows
    valid={row['item_id'] for row in business_rows(workspace)}
    if not isinstance(metadata,dict) or set(metadata)-valid:raise ValueError('Invalid business metadata')
    for key,values in metadata.items():
        if not isinstance(values,dict) or set(values)-{'uploader','purpose'} or any(not isinstance(v,str) or len(v)>500 for v in values.values()):raise ValueError('Invalid business metadata')
        workspace.business_metadata.setdefault(key,{}).update(values)


def run_operation(job, workspace, settings, storage):
    from standalone import review
    from standalone.auto_link import auto_link, reassociate_all
    from standalone.workflow import run_standalone, StandaloneOptions, reclassify
    from standalone.exporter import build_plan, execute_plan, export_reports
    from standalone.business_export import validate_settings, supplement_invoice_types, export_business_report
    operation, args = job["operation"], job["args"]
    ids = args.get("file_ids", [])
    result = {}
    if operation == "scan":
        from order_date.model_manager import inspect_models
        from order_date.ocr_engine import OCRModelError
        if not inspect_models(settings.model_source).ready:raise OCRModelError('Models not ready')
        review.save_workspace(workspace)
        workspace = run_standalone(StandaloneOptions(Path(workspace.input_root), Path(workspace.output_root), Path(workspace.cache_path),
                                   settings.model_source, min(4, os.cpu_count() or 1), bool(args.get("force")), True,
                                   workspace.association_settings.get("mode", "amount-date")))
    elif operation == "edit":
        file_id = ids[0]
        changes = dict(args.get("changes", {}))
        if changes.get("kind", workspace.document(file_id).effective_kind) != workspace.document(file_id).effective_kind:
            reclassify(workspace, file_id, changes.pop("kind"))
        if changes:
            review.edit_document(workspace, file_id, changes)
    elif operation == "confirm": review.confirm_documents(workspace, ids)
    elif operation == "accept_names":
        for fid in ids:
            names=workspace.document(fid).detected.get("normalized_items",[])
            if not names:raise ValueError("Missing normalized names")
            review.edit_document(workspace,fid,{"normalized_items":list(names)})
    elif operation == "metadata":
        values=args.get("values",{})
        if set(values)-{"uploader","purpose"} or any(not isinstance(v,str) or len(v)>500 for v in values.values()):raise ValueError("Invalid business metadata")
        for fid in ids:
            workspace.document(fid)
            workspace.business_metadata.setdefault(fid,{}).update(values)
    elif operation == "relocate":
        # Reuse only an uploaded, hash-matched copy; never accept a server path.
        from .storage import safe_name
        path=(Path(workspace.input_root)/str(safe_name(args.get("relative_path","")))).resolve()
        if not path.is_relative_to(Path(workspace.input_root).resolve()):raise ValueError("Invalid original")
        review.relocate_source(workspace,ids[0],path)
    elif operation == "confirm_all": result = review.confirm_all_documents(workspace)
    elif operation == "group": result = asdict(review.create_group(workspace, ids))
    elif operation == "unlink": review.unlink_groups(workspace, ids)
    elif operation == "exclude": review.set_excluded(workspace, ids, bool(args.get("excluded", True)))
    elif operation == "reject": review.reject_suggestion(workspace, ids[0], ids[1])
    elif operation == "associate": result = {"created": len(auto_link(workspace))}
    elif operation == "reassociate":
        summary = reassociate_all(workspace)
        result = {"created": len(summary["created"])}
    elif operation == "region":
        from standalone.region_ocr import recheck_item_region
        recheck_item_region(workspace, ids[0])
        auto_link(workspace)
    elif operation == "settings":
        workspace.export_settings = validate_settings(args.get("export", workspace.export_settings))
        mode = args.get("association_mode", workspace.association_settings.get("mode", "amount-date"))
        if mode not in ("amount-date", "strict"): raise ValueError("Invalid association mode")
        workspace.association_settings["mode"] = mode
        if "date_rules" in args:
            from payment_info.reference import apply_policy, policy
            rules = policy(args["date_rules"])
            previous = policy(workspace.association_settings.get("date_rules"))
            workspace.association_settings["date_rules"] = rules
            if any(rules[k] != previous[k] for k in ("enabled", "purchase", "creation", "completion")):
                affected = set()
                for document in workspace.documents:
                    if not document.active or document.effective_kind != "order":
                        continue
                    before = document.signature
                    apply_policy(document, rules)
                    if before != document.signature:
                        document.reviewed = False
                        affected.add(document.file_id)
                if affected:
                    review.invalidate_groups(workspace, affected, "报销参考日期改变，请重新确认")
        apply_business_metadata(workspace,args.get('metadata',{}))
    elif operation == "clear_cache":
        from order_date.cache_cleanup import clear_ocr_caches
        clear_ocr_caches([Path(workspace.cache_path)])
    elif operation == "models":
        from order_date.model_manager import download_and_install
        download_and_install(source=args.get('source','auto'),models_dir=settings.model_target)
    elif operation == "plan":
        plan = build_plan(workspace)
        result = {'_plan':asdict(plan),'plan_id':job['id'],"operations": [{"file_id": op.file_id, "destination": op.destination, "sequence": op.sequence,'inclusion':op.inclusion,'sources':[Path(p).name for p in op.source_paths]} for op in plan.operations]}
    elif operation in ("report", "detail_report", "organize", "execute_plan"):
        destination = storage.directory(job["workspace"])/"downloads"/(job["id"]+".zip")
        if operation in ('organize','execute_plan'):
            if operation=='organize':
                auto_link(workspace)
                supplement_invoice_types(workspace)
                plan = build_plan(workspace, unmatched_folder="未关联附件")
                report,outcomes=execute_plan(workspace,plan,simple=True,detailed=validate_settings(workspace.export_settings)['detailed'])
            else:
                identity=args.get('plan_id','')
                if len(identity)!=32 or any(ch not in '0123456789abcdef' for ch in identity):raise ValueError('Invalid plan')
                from standalone.exporter import OrganizePlan,CopyOperation
                from standalone.sequence import SequenceEntry
                data=json.loads((storage.directory(job['workspace'])/'staging'/(identity+'.plan.json')).read_text(encoding='utf-8'))
                data['operations']=[CopyOperation(**op) for op in data['operations']]
                data['sequence']=[SequenceEntry(**entry) for entry in data['sequence']]
                plan=OrganizePlan(**data)
                report,outcomes=execute_plan(workspace,plan)
            directory = report.parent
            result["copy_failures"] = sum(item.get("status") == "COPY_FAILED" for item in outcomes)
        elif operation=='detail_report':
            directory=Path(workspace.output_root)/('detailed-'+job['id'])
            report=export_reports(workspace,directory)
        else:
            supplement_invoice_types(workspace)
            report = export_business_report(workspace)
            directory = report.parent
            if validate_settings(workspace.export_settings)["detailed"]:
                export_reports(workspace, directory)
        (directory/"复核工作区.json").write_text(json.dumps(storage.portable(job["workspace"],workspace.payload()),ensure_ascii=False,indent=2),encoding="utf-8")
        with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in directory.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    archive.write(path, path.relative_to(directory).as_posix())
        result["download"] = job["id"]+".zip"
        if settings.mode=='desktop':result.update(desktop_directory=str(directory),desktop_report=str(report))
    elif operation == "csv":
        # The original CSV workflow remains authoritative; uploaded files are copied inputs.
        import rename_invoices_orders as processor
        from order_date.workflow import WorkflowOptions, run_order_date_workflow
        from payment_info.workflow import WorkflowOptions as PaymentOptions, run_payment_workflow
        root = Path(workspace.input_root)
        if not any((args.get('organize',True),args.get('order_date'),args.get('payment_info'))):raise ValueError('请至少选择一个处理任务')
        csv_name = args.get("csv_name", "")
        from .storage import safe_name
        csv_path = (root/str(safe_name(csv_name))).resolve()
        if not csv_path.is_relative_to(root.resolve()) or csv_path.suffix.lower() != ".csv": raise ValueError("Invalid CSV")
        output = Path(workspace.output_root)/job["id"]
        output.mkdir()
        arguments = ["--csv", str(csv_path), "--attach-root", str(root), "--output-dir", str(output),
                     "--name-template", args.get("name_template", processor.DEFAULT_NAME_TEMPLATE)]
        if args.get("dry_run", True): arguments.append("--dry-run")
        if args.get("organize", True):
            from contextlib import redirect_stdout
            from io import StringIO
            log=StringIO()
            with redirect_stdout(log):processor.main(arguments)
            if args.get("dry_run",True):
                preview=log.getvalue().replace(str(output),"output").replace(str(root),"input")
                (output/"preview.txt").write_text(preview,encoding="utf-8")
        if args.get("order_date"):
            run_order_date_workflow(WorkflowOptions(csv_path, root, output, Path(workspace.cache_path), settings.model_source,
                                                    force_reprocess=bool(args.get("force")) or not bool(args.get('only_changed',True))))
        if args.get("payment_info"):
            run_payment_workflow(PaymentOptions(csv_path, root, output, Path(workspace.cache_path), settings.model_source,
                                                force_reprocess=bool(args.get("force")) or not bool(args.get('only_changed',True))))
        destination = storage.directory(job["workspace"])/"downloads"/(job["id"]+".zip")
        with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in output.rglob("*"):
                if path.is_file() and not path.is_symlink(): archive.write(path, path.relative_to(output).as_posix())
        result = {"download": job["id"]+".zip", "dry_run": bool(args.get("dry_run", True))}
        if settings.mode=='desktop':
            reports=sorted(output.rglob('*.xlsx'))
            primary=reports[0] if reports else output/'summary.csv' if (output/'summary.csv').is_file() else output/'preview.txt'
            if primary.is_file():result.update(desktop_directory=str(output),desktop_report=str(primary))
    return result, workspace


class Dispatcher:
    """One dispatcher instance per deployment. DB status is the durable queue/outbox."""
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.stop = threading.Event()
        self.process = None
        self.thread = None

    def start(self):
        # Only desktop owns local process lifecycle. RQ owns server interruption recovery.
        if self.settings.mode == "desktop":
            for status in ACTIVE_JOB_STATES[1:]:
                for identity in self.store.pending(status):
                    self.store.finish(identity, "interrupted", error="Desktop backend restarted")
        self.thread = threading.Thread(target=self.run, name="platform-dispatch", daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.wait(.3):
            try:
                queued = self.store.pending('queued')
                if self.settings.mode == "server":
                    from redis import Redis
                    from rq import Queue
                    connection = Redis.from_url(self.settings.redis)
                    queue = Queue("invoice", connection=connection)
                    for identity in queued:
                        existing=queue.fetch_job(identity)
                        if existing is None:
                            queue.enqueue("platform_app.tasks.execute", identity, job_id=identity, job_timeout=7200, result_ttl=-1)
                        elif str(existing.get_status()).split('.')[-1].lower() in ("failed","stopped","canceled"):
                            self.store.finish(identity,"interrupted",error="Queue execution interrupted")
                    running=self.store.pending('running')
                    for identity in running:
                        existing=queue.fetch_job(identity)
                        if existing is None or str(existing.get_status()).split('.')[-1].lower() in ("failed","stopped","canceled"):
                            self.store.finish(identity,"interrupted",error="Worker execution interrupted")
                elif queued:
                    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                               INVOICE_DISPATCHER_PID=str(os.getpid()))
                    command=([sys.executable,"execute",queued[0]] if getattr(sys,"frozen",False) else
                             [sys.executable,"-m","platform_app.cli","execute",queued[0]])
                    self.process = subprocess.Popen(command,
                        cwd=Path(__file__).resolve().parents[1], env=env, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    while self.process.poll() is None and not self.stop.wait(.1): pass
                    if self.process.poll() is None:
                        self.process.terminate()
                        self.process.wait(timeout=10)
                    record = self.store.task(queued[0])
                    status = record['status']
                    if status in ACTIVE_JOB_STATES:
                        from .errors import process_diagnostic
                        error = process_diagnostic(self.settings, self.process.returncode, record.get('progress', {}), self.stop.is_set())
                        self.store.finish(queued[0], "interrupted", error=json.dumps(error, ensure_ascii=False))
                    self.process = None
            except Exception:
                # Redis outage leaves durable queued records for retry; never loses work.
                self.stop.wait(2)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=15)
