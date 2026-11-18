from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from order_date.cache_db import OCRCache
from order_date.model_manager import default_models_dir
from order_date.pipeline import build_engine, fingerprint_without_loading_engine
from order_date.workflow import MODEL_MANIFEST
from payment_info.item_rows import extract_item_rows
from payment_info.pdf_text import read_pdf_text

from .review import invalidate_groups, verify_sources


def recheck_item_region(workspace, file_id: str) -> dict:
    """Retry only an identified product region; never count another OCR pass as independent evidence."""
    verify_sources(workspace)
    document = workspace.document(file_id)
    if not document.active:
        raise ValueError("来源已变化，请重新扫描")
    path = Path(document.paths[0])
    rows = document.detected.get("item_rows", [])
    pdf = path.suffix.lower() == ".pdf"
    if pdf:
        rows, _ = extract_item_rows(read_pdf_text(path))
    if not rows:
        raise ValueError("缺少可定位的商品区域，请先核对文档类型或人工修正")
    page_index = min(row["page_index"] for row in rows)
    selected = [row for row in rows if row["page_index"] == page_index]
    top = max(0, min(row["bbox"][1] for row in selected) - 12)
    bottom = max(row["bbox"][3] for row in selected) + 12
    fingerprint = fingerprint_without_loading_engine(MODEL_MANIFEST)
    region = [0, top, None, bottom]
    cache_key = hashlib.sha256(json.dumps(["item-roi-1", document.file_hash, fingerprint, page_index, region]).encode()).hexdigest()
    with OCRCache(Path(workspace.cache_path)) as cache:
        with cache.connection:
            cache.connection.execute("CREATE TABLE IF NOT EXISTS item_region_ocr (cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        cached = cache.connection.execute("SELECT payload FROM item_region_ocr WHERE cache_key=?", (cache_key,)).fetchone()
        if cached:
            result = json.loads(cached[0])
        else:
            from PIL import Image
            if pdf:
                import pypdfium2 as pdfium
                with pdfium.PdfDocument(path) as source:
                    page = source[page_index]
                    bitmap = page.render(scale=2)
                    image = bitmap.to_pil().copy()
                    bitmap.close()
                    page.close()
                top, bottom = top * 2, bottom * 2
            else:
                with Image.open(path) as source:
                    image = source.convert("RGB")
            crop = image.crop((0, int(top), image.width, min(image.height, int(bottom))))
            if crop.height <= 0:
                raise ValueError("商品区域无效")
            engine = build_engine(default_models_dir(), MODEL_MANIFEST, max(1, min(4, os.cpu_count() or 1)))
            with tempfile.TemporaryDirectory(prefix="invoice-item-roi-") as temporary:
                target = Path(temporary) / "product-region.png"
                crop.save(target)
                pages = engine.predict(target)
            result = dict(page_index=page_index, region=region, source="ocr_region_retry", engine_fingerprint=fingerprint,
                          runtime=getattr(engine, "runtime_info", {}),
                          text="\n".join(block.normalized_text for page in pages for block in page.blocks),
                          evidence="同一OCR模型对商品区域重识别，不算独立来源；多页文件本次核对首个商品页")
            with cache.connection:
                cache.connection.execute("INSERT INTO item_region_ocr VALUES (?, ?)", (cache_key, json.dumps(result, ensure_ascii=False)))
    checks = document.detected.setdefault("regional_ocr_checks", [])
    if result not in checks:
        checks.append(result)
        document.reviewed = False
        invalidate_groups(workspace, {file_id}, "新增局部OCR证据，请重新核对")
        workspace.revision += 1
    return result
