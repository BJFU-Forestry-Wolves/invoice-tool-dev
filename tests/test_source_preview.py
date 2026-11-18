from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image
from openpyxl import load_workbook

from order_date.cache_db import _page_from_json, _page_to_json
from order_date.hashing import sha256_path
from order_date.models import OCRPage
from standalone.models import Document, Workspace
from standalone.source_preview import ProblemAnchor, SourceReference, SourceRenderer, SourceChangedError, anchors, project_box
from standalone.review import create_group, load_workspace, relocate_source, save_workspace, verify_sources
from standalone.exporter import export_reports
from test_standalone import doc


def make_pdf(path, rotations=(0,), content=None):
    """Tiny deterministic PDF with a colored region and a real text layer."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for rotation in rotations:
        page_id = len(objects) + 1
        kids.append(f"{page_id} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Rotate {rotation} /Resources << /Font << /F1 3 0 R >> >> /Contents {page_id+1} 0 R >>".encode())
        stream = content if content is not None else b"1 0 0 rg 20 240 40 40 re f 0 0 0 rg BT /F1 14 Tf 20 200 Td (TEST) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    data = b"%PDF-1.4\n"
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    data += f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    path.write_bytes(data)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_pdf_rotation_highlight_matches_actual_raster(tmp_path, rotation):
    path = tmp_path / "旋转票据.pdf"
    make_pdf(path, (rotation, 0))
    reference = SourceReference("F-test", sha256_path(path), str(path))
    renderer = SourceRenderer()
    image, count = renderer.render(reference, 0, 300)
    assert count == 2
    anchor = ProblemAnchor("items", "red", 0, (20, 20, 60, 60), "pdf_top_left", (200, 300), rotation)
    box = project_box(anchor, image.width, image.height)
    x, y = int((box[0]+box[2])/2), int((box[1]+box[3])/2)
    assert image.getpixel((x, y)) == (255, 0, 0)
    # Native PDF text coordinates use the same known unrotated page frame.
    from payment_info.pdf_text import read_pdf_text
    page = read_pdf_text(path)[0]
    assert page.rotation == rotation and page.page_size == (200, 300)
    block = next(b for b in page.blocks if "TEST" in b.text)
    x1, y1 = block.polygon[0]
    x2, y2 = block.polygon[2]
    box = project_box(replace(anchor, bbox=(x1, y1, x2, y2)), image.width, image.height)
    pixels = image.crop(tuple(round(v) for v in box))
    assert min(pixels.convert("L").getdata()) < 100


def test_legacy_and_untrusted_frames_never_highlight():
    anchor = ProblemAnchor("items", "legacy", bbox=(10, 10, 20, 20))
    assert project_box(anchor, 200, 300) is None
    assert project_box(replace(anchor, page_size=(200, 300), coordinate_space="pdf_top_left"), 200, 300) is None
    assert project_box(replace(anchor, page_size=(200, 300), coordinate_space="display_top_left", rotation=0), 400, 300) is None
    page = OCRPage(0, (), (200, 300), "ocr_top_left", 90)
    assert _page_from_json(_page_to_json(page)) == page
    assert _page_from_json('{"page_index":0,"blocks":[]}').page_size is None


def test_image_cache_bounded_and_validates_even_on_hit(tmp_path):
    renderer = SourceRenderer(capacity_bytes=40000)
    paths = [tmp_path / f"图片{i}.png" for i in range(2)]
    for i, path in enumerate(paths):
        Image.new("RGB", (100, 100), (i, 0, 0)).save(path)
        renderer.render(SourceReference(str(i), sha256_path(path), str(path)), edge=100)
    assert len(renderer.cache) == 1 and renderer.bytes == 30000
    ref = SourceReference("1", sha256_path(paths[1]), str(paths[1]))
    paths[1].write_bytes(b"changed")
    with pytest.raises(SourceChangedError):
        renderer.render(ref, edge=100)
    with pytest.raises(FileNotFoundError):
        renderer.render(SourceReference("missing", "hash", str(tmp_path / "missing")))
    with pytest.raises(Exception):
        renderer.render(SourceReference("bad", sha256_path(paths[1]), str(paths[1])))


def test_problem_priority_and_source_frames():
    d = Document("F", "hash", [], detected={"item_rows": [dict(text="A", normalized_name="B", page_index=2,
        bbox=[10, 20, 30, 40], coordinate_space="pdf_top_left", page_size=[200, 300], rotation=90,
        verification_status="SOURCE_CONFLICT", comparisons=[dict(source="ocr", text="C", page_index=2)])]})
    points = anchors(d, ["缺少付款时间"])
    assert points[0].page_index == 2 and points[0].priority == 0
    assert points[0].original == "A" and points[0].other == "ocr：C"
    assert points[-1].field == ""


def test_same_item_sources_are_grouped_and_different_specs_stay_separate():
    rows = [dict(text="电阻", normalized_name="电阻 10K", spec="10K", source="pdf_text", page_index=0,
        verification_status="SOURCE_CONFLICT", verification_warnings=["型号不一致"],
        verification_evidence=["PDF文本层优先"], comparisons=[dict(source="ocr", text="电阻 20K", page_index=0)]),
        dict(text="电阻", normalized_name="电阻 30K", spec="30K", source="pdf_text", page_index=1,
        verification_status="SUSPICIOUS", comparisons=[dict(source="ocr", text="电阻 30K", page_index=1)]),
        dict(text="电容", normalized_name="电容", source="pdf_text", page_index=1,
             verification_status="MULTI_SOURCE_CONSISTENT")]
    document = Document("F", "hash", [], detected={"item_rows": rows})
    points = anchors(document, ["商品名称核验：来源冲突"])
    assert len(points) == 2
    assert all(point.field == "items" for point in points)
    assert [source["source"] for source in points[0].sources] == ["pdf_text", "ocr"]
    assert points[0].basis == ("型号不一致", "PDF文本层优先")
    assert points[0].normalized != points[1].normalized
    assert not any(point.message.startswith("来源对照") for point in points)


def test_field_conflict_is_one_item_with_both_values_and_manual_value():
    document = Document("F", "hash", [], detected={"invoice_amount": "100.00",
        "field_comparisons": {"invoice_amount": {"pdf_text": ["100.00"], "ocr": ["108.00"]}}},
        overrides={"invoice_amount": "99.00"})
    points = anchors(document)
    assert len(points) == 1 and points[0].field == "invoice_amount"
    assert points[0].original == "99.00"
    assert [source["text"] for source in points[0].sources] == ["100.00", "108.00"]


def test_missing_source_relocation_preserves_same_content_confirmation(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    ws = Workspace(str(root), str(tmp_path / "output"), "cache")
    order = doc(ws, "order.png", "order")
    invoice = doc(ws, "invoice.pdf", "invoice")
    group = create_group(ws, [order.file_id, invoice.file_id])
    old_path = Path(order.paths[0])
    relocated = tmp_path / "新位置 & #原件.png"
    old_path.rename(relocated)
    saved = save_workspace(ws)
    loaded = load_workspace(saved)
    assert not loaded.document(order.file_id).active
    assert relocate_source(loaded, order.file_id, relocated)
    recovered = loaded.document(order.file_id)
    assert recovered.reviewed and loaded.groups[0].confirmed
    assert recovered.signature == group.signatures[order.file_id]
    assert not verify_sources(loaded)
    assert load_workspace(save_workspace(loaded)).groups[0].confirmed
    other = tmp_path / "different.png"
    other.write_bytes(b"different")
    assert not relocate_source(loaded, order.file_id, other)
    assert not recovered.reviewed and not loaded.groups[0].confirmed
    assert recovered.paths[0] == str(relocated)


def test_report_links_unicode_and_multiple_sources(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    ws = Workspace(str(root), str(tmp_path / "output"), "cache")
    document = doc(ws, "票据 # & 空格.pdf", "invoice")
    duplicate = root / "副本.pdf"
    duplicate.write_bytes(Path(document.paths[0]).read_bytes())
    document.paths.append(str(duplicate))
    report = export_reports(ws)
    book = load_workbook(report)
    index = book["原件索引"]
    assert index.max_row == 3
    assert index["E2"].hyperlink.target == Path(document.paths[0]).as_uri()
    detail = book["发票明细"]
    link = detail.cell(2, detail.max_column).hyperlink
    assert link.location == "'原件索引'!A2" and link.target is None


def test_excel_noncharacter_is_visible_and_json_keeps_original(tmp_path):
    import json
    root = tmp_path / "input"
    root.mkdir()
    ws = Workspace(str(root), str(tmp_path / "output"), "cache")
    document = doc(ws, "invoice.pdf", "invoice", normalized_items=["DEMO-X123\ufffe"])
    report = export_reports(ws)
    book = load_workbook(report)
    assert book["识别总览"]["L2"].value == "DEMO-X123[U+FFFE]"
    payload = json.loads((report.parent / "识别结果.json").read_text(encoding="utf-8"))
    assert payload["workspace"]["documents"][0]["detected"]["normalized_items"] == ["DEMO-X123\ufffe"]
    assert document.values["normalized_items"] == ["DEMO-X123\ufffe"]
