"""Generate private synthetic screenshots and frozen OCR fixtures on Windows."""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from evaluate_orders import OCRCache, SourceFile, classify_and_extract, external, sha256_path
from order_date.models import OCRPage, OCRTextBlock


def build(root):
    root.mkdir(parents=True, exist_ok=False)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 25)
    ws = dict(documents=[], fingerprint="synthetic", cache_path=str(root/"ocr.sqlite"))
    labels = []
    with OCRCache(Path(ws["cache_path"])) as cache:
        for i in range(10):
            path = root/f"{i}.png"
            image = Image.new("RGB", (620, 580), "white")
            draw = ImageDraw.Draw(image)
            blocks, rows = [], []
            for j in range(2 if i in (5, 9) else 1):
                number = str(1234567800 + i*10+j)
                amount = str(89+i+j)+".00"
                purchase = f"2026-10-12 10:2{j}"
                payment = f"2026-10-12 11:3{j}"
                lines = ["订单编号："+number, "下单时间："+purchase, "付款时间："+payment,
                         "商品合计：￥145.00", "实付款：￥"+amount]
                if i in (1, 6):
                    lines[-1] = "实付总额：￥"+amount
                if i in (3, 8):
                    lines[-1] = "退款：￥15.00"
                    amount = None
                for n, text in enumerate(lines):
                    y = 20+j*280+n*48
                    draw.text((20, y), text, fill="black", font=font)
                    x = 20+int(draw.textlength(text, font=font))
                    blocks.append(OCRTextBlock(text, text, .71 if i in (2, 7) and n == 4 else .99,
                                               ((20,y),(x,y),(x,y+32),(20,y+32)), 0))
                rows.append(dict(number=number, purchase=purchase, payment=payment, amount=amount,
                                 page=0, bbox=[0,j*280,620,j*280+270],
                                 category="normal" if i in (0,4) else "hard"))
            image.save(path)
            h = sha256_path(path)
            labels.extend(dict(row, hash=h) for row in rows)
            source = SourceFile("", path, path.name, h, ".png", path.stat().st_size, 0)
            pages = (OCRPage(0, tuple(blocks), page_size=image.size, coordinate_space="ocr_top_left", rotation=0),)
            cache.store_success(source, "synthetic", pages)
            ws["documents"].append(dict(file_hash=h, active=True, excluded=False, paths=[str(path)],
                                        **classify_and_extract(source, pages)))
    for name, obj in (("workspace", ws), ("labels", labels)):
        (root/(name+".json")).write_text(json.dumps(obj, indent=2), "utf8")


if __name__ == "__main__":
    build(external(sys.argv[1]))
