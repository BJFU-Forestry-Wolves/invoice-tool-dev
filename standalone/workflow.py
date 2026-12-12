from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

from order_date.cache_db import OCRCache
from order_date.file_grouper import SUPPORTED_EXTENSIONS
from order_date.hashing import sha256_path
from order_date.model_manager import default_models_dir
from order_date.models import SourceFile
from order_date.pipeline import build_engine, fingerprint_without_loading_engine, process_sources
from order_date.workflow import MODEL_MANIFEST, _outside_repository
from payment_info.models import RULE_VERSION
from payment_info.item_dictionary import resource_fingerprint
from payment_info.pdf_layout import LAYOUT_VERSION
from payment_info.order_cards import CARD_RULE_VERSION

from .extractor import classify_and_extract
from payment_info.reference import apply_policy
from .models import CLASSIFICATION_VERSION, EXTRACTION_VERSION, MATCH_VERSION, Document, KINDS, Workspace
from .review import invalidate_groups, load_workspace, save_workspace, verify_sources


def versions() -> dict:
    return dict(classification=CLASSIFICATION_VERSION, extraction=EXTRACTION_VERSION,
                payment=RULE_VERSION, matching=MATCH_VERSION, resources=resource_fingerprint(), pdf_layout=LAYOUT_VERSION,
                order_cards=CARD_RULE_VERSION)


@dataclass(frozen=True)
class StandaloneOptions:
    input_dir: Path
    output_dir: Path | None = None
    cache_path: Path | None = None
    models_dir: Path | None = None
    cpu_threads: int = max(1, min(4, os.cpu_count() or 1))
    force_reprocess: bool = False
    auto_associate: bool = True
    association_mode: str | None = None


def validate_roots(input_dir: Path, output_dir: Path | None) -> tuple[Path, Path]:
    root = input_dir.resolve()
    if not root.is_dir():
        raise ValueError("请选择存在的输入目录")
    output = _outside_repository(output_dir or root.with_name(root.name + "_识别整理结果"), "输出目录")
    if output == root or output.is_relative_to(root):
        raise ValueError("输出目录不能位于输入目录内，请选择其他目录")
    return root, output


def scan_documents(root: Path,progress_callback=None) -> tuple[list[SourceFile], dict[str, list[str]], list[dict]]:
    from task_progress import emit_progress
    emit_progress("scan",0,0,"正在枚举输入目录",callback=progress_callback)
    sources, paths, issues = {}, {}, []
    files=[p for p in sorted(root.rglob("*"),key=lambda p:str(p).casefold()) if p.is_file()]
    for index,path in enumerate(files,1):
        emit_progress("scan",index-1,len(files),path,callback=progress_callback)
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            issues.append(dict(source_file=str(path), code="UNSUPPORTED_EXTENSION", message="不支持的文件格式，已跳过"))
            continue
        try:
            if not path.resolve().is_relative_to(root):
                raise ValueError("链接指向输入目录之外，已跳过")
            file_hash = sha256_path(path)
            stat = path.stat()
            # This adapter has no reimbursement identity; standalone documents use only content IDs.
            sources.setdefault(file_hash, SourceFile("", path, path.relative_to(root).as_posix(), file_hash,
                                                    path.suffix.lower(), stat.st_size, stat.st_mtime_ns))
            paths.setdefault(file_hash, []).append(str(path))
        except (OSError, ValueError) as error:
            issues.append(dict(source_file=str(path), code="SCAN_FAILED", message=str(error)))
    emit_progress("scan",len(files),len(files),callback=progress_callback)
    return list(sources.values()), paths, issues


def _extraction(cache: OCRCache, source: SourceFile, pages, fingerprint: str, forced_kind=None, force=False) -> dict:
    version = json.dumps(versions(), sort_keys=True)
    connection = cache.connection
    with connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS standalone_extractions (
            file_hash TEXT, fingerprint TEXT, versions TEXT, forced_kind TEXT, payload TEXT,
            PRIMARY KEY(file_hash, fingerprint, versions, forced_kind))""")
    key = (source.file_hash, fingerprint, version, forced_kind or "")
    row = None if force else connection.execute("SELECT payload FROM standalone_extractions WHERE file_hash=? AND fingerprint=? AND versions=? AND forced_kind=?", key).fetchone()
    if row:
        return json.loads(row[0])
    payload = classify_and_extract(source, pages, forced_kind)
    with connection:
        connection.execute("INSERT OR REPLACE INTO standalone_extractions VALUES (?, ?, ?, ?, ?)",
                           (*key, json.dumps(payload, ensure_ascii=False)))
    return payload


def run_standalone(options: StandaloneOptions, progress_callback=None) -> Workspace:
    root, output = validate_roots(options.input_dir, options.output_dir)
    workspace_path = output / "复核工作区.json"
    prior = load_workspace(workspace_path) if workspace_path.is_file() else None
    if prior and Path(prior.input_root).resolve() != root:
        raise ValueError("输出目录已保存其他输入目录的复核工作区，请另选输出目录")
    sources, paths, issues = scan_documents(root,progress_callback=progress_callback)
    cache_path = _outside_repository(options.cache_path or (Path(prior.cache_path) if prior else output / ".order_date_cache.sqlite3"), "缓存文件")
    fingerprint = fingerprint_without_loading_engine(MODEL_MANIFEST)
    workspace = Workspace(str(root), str(output), str(cache_path), fingerprint=fingerprint,
                          versions=versions(), scan_issues=issues)
    old = {d.file_id: d for d in prior.documents} if prior else {}

    def emit(stage, current=0, total=0, current_file=""):
        from task_progress import emit_progress
        emit_progress(stage,current,total,current_file,callback=progress_callback)

    emit("scan", len(sources), len(sources))
    with OCRCache(cache_path) as cache:
        needs_engine = any(options.force_reprocess or cache.get(s.file_hash, fingerprint) is None for s in sources)
        engine = build_engine(options.models_dir or default_models_dir(), MODEL_MANIFEST, max(1, options.cpu_threads)) if needs_engine else None
        processing = process_sources(tuple(sources), cache, fingerprint, engine, force=options.force_reprocess,
                                     on_progress=lambda i, n, r: emit("ocr", i, n, r.source.relative_path))
        for index, result in enumerate(processing, 1):
            source = result.source
            file_id = "F-" + source.file_hash
            previous = old.get(file_id)
            if result.status == "OCR_FAILED" or result.cached_status == "OCR_FAILED":
                payload = dict(warnings=["OCR失败：" + (result.error_message or "未知错误")], field_status={"ocr": "OCR_FAILED"})
                from payment_info.pdf_text import read_pdf_text
                if any(page.blocks for page in read_pdf_text(source.path)):
                    payload = classify_and_extract(source, (), previous.overrides.get("kind") if previous else None)
                    payload["warnings"].append("OCR辅助核验失败，保留PDF文本层提取结果，请核对原件")
                    payload["field_status"]["ocr"] = "OCR_FAILED"
            else:
                payload = _extraction(cache, source, result.pages, cache.artifact_fingerprint(source.file_hash, fingerprint),
                                      previous.overrides.get("kind") if previous else None, options.force_reprocess)
            document = Document(file_id, source.file_hash, paths[source.file_hash], **payload)
            apply_policy(document, prior.association_settings.get("date_rules") if prior else None)
            document.ocr_runtime = dict(result.runtime or {}, comparison=result.ocr_comparison or (result.runtime or {}).get("comparison", {}))
            if previous:
                document.overrides = previous.overrides.copy()
                document.excluded = previous.excluded
                document.history = list(previous.history)
                if previous.detected != document.detected:
                    document.history.append(dict(kind=previous.kind, detected=previous.detected, overrides=previous.overrides,
                                                 evidence=previous.evidence, field_status=previous.field_status, warnings=previous.warnings))
                # Evidence metadata can change during extraction upgrades without changing the business values.
                def business_values(doc):
                    ignored = {"order_regions", "order_paid_candidates", "time_candidates", "time_ambiguous",
                               "time_source_label", "time_match_method", "reference_selection_reason",
                               "purchase_time", "creation_time"}
                    return json.dumps({k: v for k, v in doc.values.items() if k not in ignored},
                                      sort_keys=True, ensure_ascii=False)
                unchanged = (previous.active and previous.file_hash == document.file_hash and
                             previous.effective_kind == document.effective_kind and
                             business_values(previous) == business_values(document))
                document.reviewed = previous.reviewed and unchanged
                if unchanged and previous.signature != document.signature:
                    for group in prior.groups:
                        if group.confirmed and group.signatures.get(file_id) == previous.signature:
                            group.signatures[file_id] = document.signature
            comparison = document.ocr_runtime.get("comparison", {})
            if comparison.get("text_changed") or comparison.get("coordinates_changed"):
                document.warnings.append("CPU/GPU 或前后 OCR 文本、坐标存在差异，请对照原件；原始结果保留在缓存")
                document.field_status["ocr_comparison"] = "NEEDS_REVIEW"
                if not result.cache_hit:
                    document.reviewed = False
            workspace.documents.append(document)
            emit("rules", index, len(processing), source.relative_path)
    if prior:
        workspace.export_settings = dict(prior.export_settings)
        workspace.business_metadata = dict(prior.business_metadata)
        workspace.supplemental_fields = dict(prior.supplemental_fields)
        workspace.association_history = list(prior.association_history)
        workspace.association_settings = dict(prior.association_settings)
        workspace.association_diagnostics = dict(prior.association_diagnostics)
        current_ids = {d.file_id for d in workspace.documents}
        for previous in prior.documents:
            if previous.file_id not in current_ids:
                previous.active = False
                previous.reviewed = False
                workspace.documents.append(previous)
        workspace.groups, workspace.rejected = prior.groups, prior.rejected
        workspace.revision = prior.revision + 1
        stable_auto = {fid for g in workspace.groups if g.confirmed and g.confirmation_method == "automatic"
                       for fid in g.file_ids if workspace.document(fid).active and
                       g.signatures.get(fid) == workspace.document(fid).signature}
        changed = {d.file_id for d in workspace.documents if not d.active or not d.reviewed and d.file_id not in stable_auto}
        # Field rule upgrades re-extract from OCR. Only changed effective values
        # invalidate review; unrelated invoices and manually protected values survive.
        rule_changes = {key for key in set(prior.versions) | set(workspace.versions)
                        if prior.versions.get(key) != workspace.versions.get(key)}
        card_upgrade = rule_changes <= {"payment", "order_cards"} and prior.versions.get("payment") in ("payment-2.3.0", "payment-2.3.1", "payment-2.4.0")
        if rule_changes and not card_upgrade:
            changed = {d.file_id for d in workspace.documents}
            for document in workspace.documents:
                document.reviewed = False
        invalidate_groups(workspace, changed, "来源或识别规则变化，需重新确认")
    from .auto_link import association_mode
    workspace.association_settings["mode"] = association_mode(workspace, options.association_mode)
    if options.auto_associate:
        from .auto_link import auto_link
        auto_link(workspace, progress_callback=progress_callback)
    save_workspace(workspace)
    return workspace


def reclassify(workspace: Workspace, file_id: str, kind: str) -> None:
    if kind not in KINDS:
        raise ValueError("未知文档类型")
    verify_sources(workspace)
    document = workspace.document(file_id)
    if not document.active:
        raise ValueError("来源已变化，请重新扫描")
    with OCRCache(Path(workspace.cache_path)) as cache:
        cached = cache.get(document.file_hash, workspace.fingerprint)
        if cached is None or not cached.pages:
            raise ValueError("缺少可复用的OCR，请重新扫描识别")
        path = Path(document.paths[0])
        stat = path.stat()
        source = SourceFile("", path, path.name, document.file_hash, path.suffix.lower(), stat.st_size, stat.st_mtime_ns)
        payload = _extraction(cache, source, cached.pages, cache.artifact_fingerprint(document.file_hash, workspace.fingerprint), kind)
    document.history.append(dict(kind=document.kind, detected=document.detected, overrides=document.overrides,
                                 evidence=document.evidence, field_status=document.field_status, warnings=document.warnings))
    document.kind = payload["kind"]
    document.detected, document.field_status = payload["detected"], payload["field_status"]
    document.evidence, document.warnings, document.page_types = payload["evidence"], payload["warnings"], payload["page_types"]
    apply_policy(document, workspace.association_settings.get("date_rules"))
    document.overrides = {"kind": kind}
    document.reviewed = False
    invalidate_groups(workspace, {file_id}, "文档类型变化，需重新确认")
    workspace.rejected = [pair for pair in workspace.rejected if file_id not in pair]
    workspace.revision += 1
