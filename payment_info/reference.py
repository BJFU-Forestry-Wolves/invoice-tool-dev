"""One reference-date policy for extraction, workspace settings and review."""

TYPES = ("payment", "purchase", "creation", "completion")
DEFAULTS = dict(enabled=True, purchase=True, creation=True, completion=True, show_source=True)
FIELDS = ("transaction_reference_time", "transaction_time_type", "transaction_time_precision",
          "time_source_label", "time_match_method", "reference_selection_reason")


def policy(options=None):
    options = {} if options is None else options
    if not isinstance(options, dict) or options.keys() - DEFAULTS.keys() or any(type(v) is not bool for v in options.values()):
        raise ValueError("报销日期设置无效")
    return {**DEFAULTS, **options}


def reliable(c):
    return c["confidence"] >= .85 and not c.get("corrected") and c.get("match_method") == "exact"


def rank(c):
    return reliable(c), c["confidence"], len(c["value"])


def select(candidates, options=None, ambiguous=False, multiple=False):
    settings = policy(options)
    data = dict.fromkeys(FIELDS)
    def result(reason, chosen=None, ok=False):
        if chosen:
            data.update(transaction_reference_time=chosen["value"], transaction_time_type=chosen["time_type"],
                        transaction_time_precision=chosen["precision"], time_source_label=chosen.get("label"),
                        time_match_method=chosen["match_method"])
        data["reference_selection_reason"] = reason
        return data, "AUTO_ACCEPTED" if ok else "NEEDS_REVIEW"
    if multiple:
        return result("多个订单号，需逐单核对金额和时间")
    if not settings["enabled"]:
        return result("自动填写已关闭")
    if ambiguous:
        return result("交易时间标签归属不明确")
    by_type = {k: [c for c in candidates if c["time_type"] == k] for k in TYPES}
    weak = None
    for kind in TYPES:
        group = by_type[kind]
        if not group or not settings.get(kind, True):
            continue
        if kind == "completion":
            return result("仅有成交时间候选，请确认")
        if len({c["value"][:10] for c in group}) > 1:
            return result("存在多个同类型交易时间候选，日期冲突")
        best = max(group, key=rank)
        if not reliable(best):
            weak = weak or best
            continue
        if kind == "payment":
            if any(reliable(c) and c["value"][:10] > best["value"][:10] for c in by_type["purchase"]):
                return result("付款日期早于下单日期，请复核")
            return result("优先采用付款日期", best, True)
        if kind == "purchase":
            if weak:
                return result("疑似付款时间不可靠，已采用下单日期，请复核", best)
            return result("未找到付款时间，已采用下单日期", best, True)
        return result("采用订单创建日期，请复核", best)
    if weak:
        reason = "时间标签为模糊匹配，需复核" if weak["match_method"] == "fuzzy" else "交易时间OCR置信度不足或包含校正，需复核"
        return result(reason, weak if weak["time_type"] != "creation" and not weak.get("corrected") else None)
    return result("未识别到明确支付/付款时间或订购时间")


def apply_policy(document, options):
    d = document.detected
    if document.kind != "order" or "time_candidates" not in d:
        return
    data, status = select(d["time_candidates"], options, d.get("time_ambiguous", False), len(d.get("order_numbers", [])) > 1)
    old = d.get("reference_selection_reason")
    document.warnings = [w for w in document.warnings if w != old]
    d.update(data)
    document.field_status["transaction_reference_time"] = status
    if status != "AUTO_ACCEPTED":
        document.warnings.append(data["reference_selection_reason"])
