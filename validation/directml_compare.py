"""Compare local synthetic OCR, geometry, confidence and production field extraction."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from order_date.cache_db import _page_from_json
from order_date.models import SourceFile
from standalone.extractor import classify_and_extract

FIELDS = ("invoice_number", "invoice_amount", "invoice_date", "order_numbers", "order_paid_amount",
          "creation_time", "purchase_time", "payment_time", "transaction_reference_time",
          "transaction_time_type", "time_ambiguous")


def summary(result):
    times = [file["seconds"] for file in result["files"].values()]
    warm = [[file["seconds"] for file in run] for run in result["warm"]]
    return {"cold_seconds": result["cold_seconds"], "first_seconds": times[0],
            "first_pass_seconds": sum(times), "warm_totals_seconds": [sum(run) for run in warm],
            "warm_median_seconds": median(map(sum, warm)) if warm else None,
            "warm_file_p95_seconds": [sorted(run)[math.ceil(0.95 * len(run)) - 1] for run in warm]}


def fields(path, digest, serialized):
    stat = path.stat()
    source = SourceFile("synthetic", path, path.name, digest, path.suffix, stat.st_size, stat.st_mtime_ns)
    pages = tuple(_page_from_json(json.dumps(page)) for page in serialized)
    extracted = classify_and_extract(source, pages, native_pages=())
    values = extracted["detected"]
    summary = {key: values.get(key) for key in FIELDS}
    summary["kind"] = extracted["kind"]
    summary["statuses"] = {key: value for key, value in extracted["field_status"].items() if key in FIELDS}
    return summary


def geometry_details(left, right):
    """Keep coordinate diagnostics independent of the recognized text."""
    frame = ("page_index", "page_size", "coordinate_space", "rotation")
    changed = [key for key in frame if left.get(key) != right.get(key)]
    a, b = left["blocks"], right["blocks"]
    deltas = []
    for index, (x, y) in enumerate(zip(a, b)):
        if x["polygon"] != y["polygon"]:
            deltas.append({"block": index, "before": x["polygon"], "after": y["polygon"]})
    return {"frame_changes": changed, "block_counts": [len(a), len(b)], "polygon_changes": deltas}


def compare(baseline, candidate, truth, root):
    if set(baseline["files"]) != set(candidate["files"]) or set(truth) != set(baseline["files"]):
        raise ValueError("The runs and fixture specification must match")
    results = {}
    for name, record in truth.items():
        path = root / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != record["sha256"]:
            raise ValueError(f"Changed fixture: {name}")
        before, after = (run["files"][name]["pages"] for run in (baseline, candidate))
        before_fields, after_fields = (fields(path, digest, pages) for pages in (before, after))
        token_texts = ["".join(block["normalized_text"] for page in pages for block in page["blocks"])
                       for pages in (before, after)]
        missing = [[token for token in record["tokens"] if token not in "".join(words.split())]
                   for words in token_texts]
        pages = []
        for left, right in zip(before, after):
            a, b = left["blocks"], right["blocks"]
            same_order = [block["text"] for block in a] == [block["text"] for block in b]
            geometry = geometry_details(left, right)
            scores = [abs(x["confidence"] - y["confidence"]) for x, y in zip(a, b)] if same_order else []
            pages.append({"page": left["page_index"], "same_ordered_text": same_order,
                          "geometry": geometry,
                          "same_geometry": len(a) == len(b) and not geometry["frame_changes"]
                          and not geometry["polygon_changes"], "exact_page": left == right,
                          "max_confidence_delta": max(scores) if scores else None})
        results[name] = {"expected_page_count": record["pages"], "page_counts": [len(before), len(after)],
                         "pages": pages, "baseline_missing_truth": missing[0], "candidate_missing_truth": missing[1],
                         "critical_field_changes": {key: [before_fields[key], after_fields[key]] for key in before_fields
                                                    if before_fields[key] != after_fields[key]}}
    return {"baseline": summary(baseline), "candidate": summary(candidate),
            "runtime": candidate["runtime"], "files": results,
            "same_text_geometry_fields_and_truth": all(
                file["page_counts"] == [file["expected_page_count"]] * 2
                and all(page["same_ordered_text"] and page["same_geometry"] for page in file["pages"])
                and not file["critical_field_changes"] and not file["candidate_missing_truth"]
                for file in results.values())}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for field in ("baseline", "candidate", "truth", "cases", "output"):
        args.add_argument(field, type=Path)
    options = args.parse_args()
    inputs = [json.loads(file.read_text(encoding="utf-8-sig"))
              for file in (options.baseline, options.candidate, options.truth)]
    result = compare(*inputs, options.cases)
    options.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": result["same_text_geometry_fields_and_truth"],
                      "candidate": result["candidate"]}))


if __name__ == "__main__":
    main()
