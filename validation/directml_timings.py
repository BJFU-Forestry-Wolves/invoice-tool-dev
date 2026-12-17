"""Summarize paired, uncached OCR timing runs."""
import argparse
import json
from pathlib import Path
from statistics import median, quantiles


def metrics(record):
    files = list(record["files"].values())
    warm = record["warm"]
    if not warm:
        raise ValueError("Each run needs warmed measurements")
    singles = [entry["seconds"] for run in warm for entry in run if entry["pages"] == 1]
    return {"startup_to_first": record["cold_seconds"] + files[0]["seconds"],
            "cold": record["cold_seconds"], "first": files[0]["seconds"],
            "first_pass": sum(entry["seconds"] for entry in files),
            "warm": median(sum(entry["seconds"] for entry in run) for run in warm),
            "single_p50": median(singles) if singles else None,
            "single_p95": quantiles(singles, n=20, method="inclusive")[-1] if len(singles) > 1 else None}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", nargs="+", required=True, type=Path)
    cli.add_argument("--candidate", nargs="+", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    if len(args.baseline) != len(args.candidate):
        cli.error("Supply the same number of paired run files")
    rows = []
    for a, b in zip(args.baseline, args.candidate, strict=True):
        left, right = (json.loads(file.read_text(encoding="utf-8")) for file in (a, b))
        order = list(left["files"])
        if not order or len(left["warm"]) != len(right["warm"]):
            cli.error("Expected non-empty cases and equal warm repetition counts")
        for record in (left, right):
            for batch in record["warm"]:
                if [item["file"] for item in batch] != order or any(
                    item["pages"] != len(record["files"][item["file"]]["pages"]) for item in batch
                ):
                    cli.error("Warm case order or page counts differ from the first pass")
        if order != list(right["files"]):
            cli.error("Every pair must contain the same cases in the same order")
        rows.append({"baseline": metrics(left), "candidate": metrics(right)})
    result = {"pairs": rows, "medians": {}}
    for key in rows[0]["baseline"]:
        if any(row[role][key] is None for row in rows for role in ("baseline", "candidate")):
            result["medians"][key] = None
            continue
        a, b = (median(row[role][key] for row in rows) for role in ("baseline", "candidate"))
        result["medians"][key] = {"baseline_seconds": a, "candidate_seconds": b,
                                 "delta_percent": (b / a - 1) * 100,
                                 "candidate_slower_pairs": sum(row["candidate"][key] > row["baseline"][key] for row in rows)}
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["medians"]))


if __name__ == "__main__":
    main()
