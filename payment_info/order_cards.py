"""Read unlabelled order cards using price/quantity lanes, never filenames."""
from __future__ import annotations

import re
from statistics import median

CARD_RULE_VERSION = "order-cards-1"
PRICE = re.compile(r"^[¥￥]\s*\d[\d,，]*(?:[.．]\d{1,2})?$")
QUANTITY = re.compile(r"^[xX×]\s*(\d+)$")
ACTION = re.compile(r"^(?:加入购物车|申请售后|再次购买|再买一单|查看物流|追加评价|申请开票|删除订单|打印)$")
NOISE = re.compile(r"^(?:退货宝|极速退款|(?:7|七|15|十五)天(?:无理由|价保)|大促价保|支持开票|采购无忧|订单服务|包含.*服务|查看交易快照|包裹\d|展开全部商品|收起.*信息)")
SPEC = re.compile(r"^(?:规格|型号|颜色|尺寸|选项|分类)[:：]|[;；±]|^\d.*(?:Ω|只|件|米|cm|mm|路|孔|V|P|%)", re.I)


def extract_order_cards(pages):
    from .extractor import bounds, compact
    rows, issues = [], []
    for page in pages:
        blocks = list(page.blocks)
        if not blocks:
            continue
        box = [bounds(b) for b in blocks]
        texts = [compact(b.normalized_text) for b in blocks]
        heights = [r[3] - r[1] for r in box if r[3] > r[1]]
        h = max(1, median(heights))
        snapshots = [i for i, text in enumerate(texts) if re.fullmatch(r"查看交易快照[>›》]?", text)]
        packages = [i for i, text in enumerate(texts) if re.match(r"包裹\d", text)]
        if not snapshots and not packages:
            continue
        prices = [i for i, text in enumerate(texts) if PRICE.fullmatch(text) and
                  (not snapshots or any(box[s][1] < box[i][1] and abs(box[s][2] - box[i][2]) <= h * 4 for s in snapshots))]
        quantities = [i for i, text in enumerate(texts) if QUANTITY.fullmatch(text)]
        actions = [i for i, text in enumerate(texts) if ACTION.fullmatch(text)]
        seeds, claimed = [], set()
        for qi in sorted(quantities, key=lambda i: box[i][1]):
            q = box[qi]
            nearby = [i for i in prices if i not in claimed and 0 <= q[1] - box[i][1] <= h * 6
                      and abs(box[i][2] - q[2]) <= h * 2]
            if nearby:
                nearby.sort(key=lambda i: box[i][1])
                # Adjacent current/original prices belong to one card.
                latest = nearby[-1]
                nearby = [i for i in nearby if box[latest][1] - box[i][1] <= h * 2.5]
                claimed.update(nearby)
                seeds.append((min(nearby, key=lambda i: box[i][1]), qi, nearby))
            else:
                issues.append("商品卡片价格或数量归属不明确")
        # Preserve an otherwise clear card with a missing quantity as a review candidate.
        for pi in sorted((i for i in prices if i not in claimed), key=lambda i: box[i][1]):
            if any(box[s][1] < box[pi][1] and box[s][0] < box[pi][0] for s in snapshots) and any(
                    box[a][1] > box[pi][1] and box[a][1] - box[pi][1] < h * 9 and box[a][0] < box[pi][0] for a in actions):
                if seeds and any(abs(box[s[0]][1] - box[pi][1]) < h * 2.5 and abs(box[s[0]][2] - box[pi][2]) < h * 2 for s in seeds):
                    continue
                seeds.append((pi, None, [pi]))
        seeds.sort(key=lambda s: (box[s[0]][1], box[s[0]][0]))
        for si, (pi, qi, price_ids) in enumerate(seeds):
            p = box[pi]
            starts = [s for s in snapshots if box[s][1] < p[1] and box[s][0] < p[0]]
            anchor = max(starts, key=lambda i: box[i][1]) if starts else None
            if anchor is None:
                starts = [s for s in packages if box[s][1] < p[1] and box[s][0] < p[0]]
                anchor = max(starts, key=lambda i: box[i][1]) if starts else None
            if anchor is None:
                continue
            merchants = [i for i in range(len(blocks)) if i != anchor and box[i][2] < box[anchor][0]
                         and abs(box[i][1] - box[anchor][1]) <= h and not ACTION.fullmatch(texts[i])]
            left = min((box[i][0] for i in merchants), default=box[anchor][0])
            if not merchants and snapshots:
                left = min((box[s][0] for s in packages if box[s][1] < p[1]), default=0)
            # Full-size title begins to the right of the thumbnail lane.
            left += h * 3
            next_top = min((box[s[0]][1] for s in seeds[si + 1:] if abs(box[s[0]][2] - p[2]) < h * 3), default=float("inf"))
            end_actions = [a for a in actions if p[1] + h < box[a][1] < next_top and left - h <= box[a][0] < p[0]]
            bottom = min((box[a][1] for a in end_actions), default=next_top)
            if bottom == float("inf"):
                bottom = max(r[3] for r in box) + h
            pool = [i for i in range(len(blocks)) if left <= box[i][0] < p[0] - h
                    and box[i][2] <= p[0] + h and max(box[anchor][3], p[1] - h) <= box[i][1] < bottom
                    and not NOISE.search(texts[i]) and not ACTION.fullmatch(texts[i])
                    and not PRICE.fullmatch(texts[i]) and not QUANTITY.fullmatch(texts[i])
                    and re.search(r"[A-Za-z\u4e00-\u9fff]", texts[i])]
            pool.sort(key=lambda i: (box[i][1], box[i][0]))
            titles = [i for i in pool if abs((box[i][1] + box[i][3] - p[1] - p[3]) / 2) <= h * 1.3]
            warnings = []
            if not titles:
                issues.append("商品卡片存在价格或数量，但未提取到商品名称")
                continue
            # Thumbnail artwork can contain text on the title's baseline.
            # The main description lane is anchored by its broad text block.
            main = max(titles, key=lambda i: box[i][2] - box[i][0])
            first = min((i for i in titles if abs(box[i][0] - box[main][0]) <= h * 1.5), key=lambda i: (box[i][1], box[i][0]))
            title_ids, spec_ids = [first], []
            for i in pool:
                if i == first or box[i][1] < box[first][1]:
                    continue
                prev = box[title_ids[-1]]
                if abs(box[i][0] - box[first][0]) > h * 2:
                    if box[i][0] > box[first][0]:
                        warnings.append("商品卡片归属不明确")
                    continue
                first_height = box[first][3] - box[first][1]
                spec_font = abs((box[i][3] - box[i][1]) - first_height) > max(1, first_height * .15)
                spec_gap = box[i][1] - prev[3] > first_height * .5 and len(texts[i]) < min(40, len(texts[first]) * .7)
                if not spec_ids and not SPEC.search(blocks[i].normalized_text) and not spec_font and not spec_gap and box[i][1] - prev[3] <= h * .9:
                    title_ids.append(i)
                else:
                    spec_ids.append(i)
            if qi is None:
                warnings.append("商品卡片数量缺失，需核对归属")
            if not end_actions and si == len(seeds) - 1:
                warnings.append("商品标题疑似截断，卡片缺少结束标记")
            text = " ".join(blocks[i].normalized_text.strip() for i in title_ids)
            if any(re.search(r"(?:…|\.{2,})\s*$", blocks[i].normalized_text) for i in title_ids):
                warnings.append("商品标题疑似截断")
            all_ids = title_ids + spec_ids
            for pos, i in enumerate(all_ids):
                for j in all_ids[pos + 1:]:
                    overlap = max(0, min(box[i][2], box[j][2]) - max(box[i][0], box[j][0])) * max(0, min(box[i][3], box[j][3]) - max(box[i][1], box[j][1]))
                    area = min((box[i][2] - box[i][0]) * (box[i][3] - box[i][1]), (box[j][2] - box[j][0]) * (box[j][3] - box[j][1]))
                    if area > 0 and overlap / area > .4:
                        warnings.append("商品卡片归属不明确，文字区域重叠")
            def union(ids):
                return [min(box[i][0] for i in ids), min(box[i][1] for i in ids),
                        max(box[i][2] for i in ids), max(box[i][3] for i in ids)]
            rows.append(dict(text=text, title_original=text,
                spec=" ".join(blocks[i].normalized_text.strip() for i in spec_ids) or None,
                spec_original=" ".join(blocks[i].normalized_text.strip() for i in spec_ids),
                quantity=QUANTITY.fullmatch(texts[qi])[1] if qi is not None else None,
                card_id=f"P{page.page_index + 1}-C{si + 1}", extraction_method="order_card", card_rule_version=CARD_RULE_VERSION,
                page_index=page.page_index, bbox=union(title_ids), spec_bbox=union(spec_ids) if spec_ids else None,
                card_bbox=union(all_ids + price_ids + ([qi] if qi is not None else [])),
                page_size=page.page_size, coordinate_space=page.coordinate_space, rotation=page.rotation,
                row_type="product", source="ocr", confidence=min(blocks[i].confidence for i in all_ids + price_ids + ([qi] if qi is not None else [])),
                extraction_warnings=list(dict.fromkeys(warnings)),
                source_fragments=[dict(id=f"P{page.page_index + 1}-B{i}", text=blocks[i].normalized_text,
                    bbox=list(box[i]), role="title" if i in title_ids else "spec" if i in spec_ids else "quantity" if i == qi else "price")
                    for i in all_ids + price_ids + ([qi] if qi is not None else [])]))
    from collections import Counter
    owners = Counter((row["page_index"], fragment["id"]) for row in rows for fragment in row["source_fragments"])
    for row in rows:
        if any(owners[row["page_index"], fragment["id"]] > 1 for fragment in row["source_fragments"]):
            row["extraction_warnings"].append("商品卡片归属不明确，同一文字块属于多张卡片")
    return rows, list(dict.fromkeys(issues))
