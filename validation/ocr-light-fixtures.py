"""Generate local synthetic cases and ground truth before either EXE runs."""
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import zipfile

from PIL import Image, ImageDraw, ImageFont


def create(root, acceptance=False):
    root.mkdir(parents=True, exist_ok=False)
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    font_path = next(fonts / name for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc") if (fonts / name).exists())
    invoice = ["电子发票（合成）", "发票号码 12020801234567890123", "开票日期 2026年12月16日", "办公用品  合计金额 123.45"]
    accepted_invoice = ['电子发票（普通发票）（合成）', '发票号码 12020801234567890123', '开票日期 2026年12月16日', '办公用品', '价税合计（小写） 123.45'] if acceptance else invoice
    order = ["合成订单详情", "订单编号 21020809876543210123", "下单时间 2026-12-15 10:08", "实付款 178.69"]
    pay = ["支付凭证（合成）", "交易单号 31020809876543210689", "支付时间 2026-12-16 08:10", "支付金额 189.68"]
    mixed = ["多笔订单（合成）", "订单编号 41020809876543210689", "实付款 18.89", "订单编号 51020809876543210689", "实付款 81.98"]
    def image(lines, size=55, bg="white", ink="#181818", mode="RGB"):
        font = ImageFont.truetype(str(font_path), size)
        sheet = Image.new(mode, (1320, 620), bg)
        draw = ImageDraw.Draw(sheet)
        for index, line in enumerate(lines):
            draw.text((45, 36 + (size + 28) * index), line, font=font, fill=ink)
        return sheet
    pdf_pages = [image(invoice), image(order), image(pay)]
    tall = Image.new("RGB", (1320, 620 * 4), "white")
    for index, lines in enumerate([invoice, order, pay, mixed]):
        tall.paste(image(lines), (0, index * 620))
    cases = [
        ("01-发票.png", image(accepted_invoice), ["12020801234567890123", "123.45", "2026年12月16日"]),
        ("02-order.jpg", image(order), ["21020809876543210123", "178.69", "2026-12-1510:08"]),
        ("03-pay.jpeg", image(pay), ["31020809876543210689", "189.68", "2026-12-1608:10"]),
        ("04-long.bmp", tall, ["12020801234567890123", "21020809876543210123", "189.68"]),
        ("05-rotation.png", image(order).rotate(90, expand=True), ["21020809876543210123", "178.69"]),
        ("06-small.png", image(mixed, size=25), ["41020809876543210689", "51020809876543210689", "81.98"]),
        ("07-low.png", image(pay, bg="#eeeeee", ink="#acacac"), ["31020809876543210689", "189.68"]),
        ("08-transparent.png", image(invoice, bg=(255, 255, 255, 0), ink=(15, 15, 15, 255), mode="RGBA"), ["12020801234567890123", "123.45"]),
        ("09-multiple.png", image(mixed), ["41020809876543210689", "51020809876543210689", "18.89", "81.98"]),
    ]
    expected = {}
    for name, sheet, tokens in cases:
        sheet.save(root / name)
        expected[name] = {"tokens": tokens, "pages": 1}
    name = "10-multi-page.pdf"
    pdf_pages[0].save(root / name, save_all=True, append_images=pdf_pages[1:], resolution=125,
                      creationDate=time.gmtime(1577836800), modDate=time.gmtime(1577836800))
    expected[name] = {"tokens": ["12020801234567890123", "21020809876543210123", "31020809876543210689"], "pages": 3}
    for name, truth in expected.items():
        truth["sha256"] = hashlib.sha256((root / name).read_bytes()).hexdigest()
    print(json.dumps(expected, ensure_ascii=True))


def read_pages(cache):
    with sqlite3.connect(cache.as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("""
            SELECT j.file_hash,j.status,j.error_code,p.page_index,p.ocr_payload_json
            FROM ocr_jobs j LEFT JOIN ocr_results p
              ON p.file_hash=j.file_hash AND p.engine_fingerprint=j.engine_fingerprint
            LEFT JOIN ocr_runtime_results r ON r.file_hash=j.file_hash
            WHERE r.artifact_fingerprint=j.engine_fingerprint OR r.artifact_fingerprint IS NULL
            ORDER BY j.file_hash,p.page_index
        """).fetchall()
    grouped = {}
    for file_hash, status, code, index, page in rows:
        row = grouped.setdefault(file_hash, {"status": status, "error": code, "pages": []})
        if index is not None:
            row["pages"].append(json.loads(page))
    print(json.dumps(grouped, ensure_ascii=True))


def exported_cells(filename):
    from openpyxl import load_workbook
    files = {}
    with zipfile.ZipFile(filename) as archive:
        for name in archive.namelist():
            if name.endswith(".xlsx"):
                book = load_workbook(BytesIO(archive.read(name)), data_only=True, read_only=True)
                files[name.split("/")[-1]] = {sheet.title: list(sheet.values) for sheet in book}
                book.close()
    if not files:
        raise ValueError("No Excel report in results")
    print(json.dumps(files, ensure_ascii=True, default=str))


if __name__ == "__main__":
    mode, filename = sys.argv[1:]
    if mode == "create":
        create(Path(filename))
    elif mode == "acceptance":
        create(Path(filename), acceptance=True)
    elif mode == "cache":
        read_pages(Path(filename))
    elif mode == "export":
        exported_cells(Path(filename))
    else:
        raise SystemExit("Expected create, acceptance, cache or export")
