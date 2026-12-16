"""Compare frozen CPU engines on one machine in alternating, uncached calls."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import time

import psutil


def command(arguments, timeout=30):
    try:
        run = subprocess.run(arguments, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return run.stdout.strip() if run.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def machine():
    return {"power": command(["powercfg", "/getactivescheme"]),
            "gpu": command(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used,memory.free,utilization.gpu",
                            "--format=csv,noheader"]),
            "logical_cpus": os.cpu_count(), "cpu_percent": psutil.cpu_percent(interval=.25),
            "available_memory_bytes": psutil.virtual_memory().available}


def measure(root, models=None):
    resources = root / "resources"
    backend = resources / "platform_backend"
    args = [str(backend / "platform_backend.exe"), "gpu-helper", "benchmark",
            str(models or resources / "cpu-models"), str(backend / "_internal/models/manifest.json")]
    started = time.perf_counter()
    result = command(args, 300)
    elapsed = time.perf_counter() - started
    for line in reversed(result.splitlines()):
        if line.startswith("{"):
            value = json.loads(line)
            if value.get("self_test") == "passed":
                return {**value, "processWallSeconds": elapsed}
    raise RuntimeError("No completed frozen CPU benchmark")


def medians(samples):
    result = {}
    for name, items in samples.items():
        rates = [sum(case["pages"] for case in item["times"]) / item["seconds"] for item in items]
        rates = statistics.median(rates)
        # Multipage call latency is amortized per page. No per-page timings are fabricated.
        per_page = sorted(case["seconds"] / case["pages"] for item in items for case in item["times"])
        single = [case["seconds"] for item in items for case in item["times"] if case["pages"] == 1]
        result[name] = {"p50_single_page": statistics.median(single),
                        "p95_single_page": statistics.quantiles(single, n=20, method="inclusive")[-1],
                        "cold": statistics.median(item["cold"] for item in items),
                        "first": statistics.median(item["first"] for item in items),
                        "hot": statistics.median(item["seconds"] for item in items),
                        "p50_amortized": statistics.median(per_page),
                        "p95_amortized": statistics.quantiles(per_page, n=20, method="inclusive")[-1],
                        "pagesPerSecond": rates,
                        "wall": statistics.median(item["processWallSeconds"] for item in items),
                        "peakMemoryBytes": max(item["peakMemory"] for item in items)}
    return result


def run(baseline, candidate, output, pairs, shared_models=None):
    roots = {"baseline": baseline.resolve(strict=True), "candidate": candidate.resolve(strict=True)}
    record = {"measurement": "frozen CPU helper, four synthetic formats, eight files and ten pages per process",
              "machine": machine(), "baseline": [], "candidate": [], "pairs": [],
              "common_model_source": shared_models is not None}
    minimum = max(3, pairs)
    maximum = max(7, minimum)
    target = minimum
    for index in range(maximum):
        order = ["baseline", "candidate"] if index % 2 == 0 else ["candidate", "baseline"]
        pair = {"order": order, "machine_before": machine()}
        for name in order:
            result = measure(roots[name], shared_models)
            record[name].append(result)
            pair[name] = {metric: result[metric] for metric in ["cold", "first", "seconds", "processWallSeconds"]}
            print(index + 1, name, pair[name], flush=True)
        pair["machine_after"] = machine()
        record["pairs"].append(pair)
        summary = medians({name: record[name] for name in roots})
        record["summary"] = summary
        record["candidateDeltaPercent"] = {k: 100 * (summary["candidate"][k] / v - 1) for k, v in summary["baseline"].items()}
        record["outputDigestsEqual"] = all(item["outputs"] == record["baseline"][0]["outputs"]
                                          for name in roots for item in record[name])
        output.write_text(json.dumps(record, indent=2, ensure_ascii=True), encoding="utf-8")
        if not record["outputDigestsEqual"]:
            raise RuntimeError("Output digests changed")
        if index + 1 == minimum and any(summary["candidate"][key] > summary["baseline"][key]
                                       for key in ("cold", "first", "hot", "p50_amortized", "p95_amortized",
                                                   "p50_single_page", "p95_single_page", "wall")):
            target = maximum
        if index + 1 >= target:
            break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--shared-models", type=Path)
    args = parser.parse_args()
    models = args.shared_models.resolve(strict=True) if args.shared_models else None
    run(args.baseline, args.candidate, args.output, args.pairs, models)
