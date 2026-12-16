"""Measure package sizes without counting an install ZIP as installed program data."""
import argparse
from collections import Counter, defaultdict
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat
import zipfile


class FileStandardInfo(ctypes.Structure):
    _fields_ = [("allocated", ctypes.c_longlong), ("end", ctypes.c_longlong),
                ("links", ctypes.c_uint), ("delete_pending", ctypes.c_byte), ("directory", ctypes.c_byte)]


def allocation(path, info):
    if os.name != "nt":
        return info.st_blocks * 512
    import msvcrt
    result = FileStandardInfo()
    with path.open("rb") as stream:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        status = ctypes.windll.kernel32.GetFileInformationByHandleEx(handle, 1, ctypes.byref(result), ctypes.sizeof(result))
    if not status:
        raise OSError("Could not measure Windows allocation for a package file")
    return result.allocated


def category(name):
    path = name.split("/")
    if path[0] == "InvoicePlatformSpike-win32-x64":
        path = path[1:]
    if "resources" in path and "platform_backend" in path:
        index = path.index("platform_backend")
        if len(path) > index + 2 and path[index + 1] == "_internal":
            return "backend/" + path[index + 2]
        return "backend"
    if "cpu-models" in path or "models" in path:
        return "models"
    if "offline-gpu" in path:
        return "offline-source"
    if "runtimes" in path:
        return "runtime/" + path[min(path.index("runtimes") + 1, len(path) - 1)]
    if "locales" in path:
        return "electron/locales"
    if "tmp" in path:
        return "temporary"
    return path[0] if len(path) > 1 else "electron/root"


def duplicates(entries, opener):
    by_size = defaultdict(list)
    for entry in entries:
        if entry["bytes"]:
            by_size[entry["bytes"]].append(entry["path"])
    same = []
    for length, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash = defaultdict(list)
        for relative in paths:
            with opener(relative) as stream:
                by_hash[hashlib.file_digest(stream, "sha256").hexdigest()].append(relative)
        same.extend({"bytes_each": length, "sha256": digest, "paths": members}
                    for digest, members in by_hash.items() if len(members) > 1)
    return sorted(same, key=lambda item: -item["bytes_each"] * (len(item["paths"]) - 1))


def summarize(entries, physical, repeated):
    modules = defaultdict(Counter)
    for row in entries:
        modules[category(row["path"])].update({k: v for k, v in row.items() if k != "path"})
    return {"file_count": len(entries), "bytes": sum(item["bytes"] for item in entries),
            **physical, "top_20": sorted(entries, key=lambda row: -row.get("compressed", row["bytes"]))[:20],
            "modules": {k: dict(v) for k, v in sorted(modules.items())}, "duplicates": repeated}


def inspect_trees(roots, check_duplicates=True):
    rows, identities = [], set()
    payload, used = 0, 0
    def paths():
        for root in roots:
            for file in sorted(root.rglob("*")):
                info = file.lstat()
                if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or file.is_symlink():
                    continue
                if stat.S_ISREG(info.st_mode):
                    yield root, file, info
    files = {}
    for root, file, info in paths():
        name = file.relative_to(root).as_posix()
        if len(roots) > 1:
            name = root.name + "/" + name
        if name in files:
            raise ValueError("Use roots with distinct names for a combined installation")
        files[name] = file
        identity = (info.st_dev, info.st_ino) if info.st_ino else file.resolve()
        new_file = identity not in identities
        allocated = allocation(file, info) if new_file else 0
        identities.add(identity)
        payload += info.st_size if new_file else 0
        used += allocated
        rows.append({"path": name, "bytes": info.st_size, "allocated_deduplicated": allocated})
    repeat = duplicates(rows, lambda name: files[name].open("rb")) if check_duplicates else []
    return summarize(rows, {"deduplicated_bytes": payload, "allocated_bytes": used, "file_id_count": len(identities)}, repeat)


def inspect_zip(file, check_duplicates=True):
    with zipfile.ZipFile(file) as archive:
        rows = [{"path": item.filename, "bytes": item.file_size, "compressed": item.compress_size}
                for item in archive.infolist() if not item.is_dir()]
        physical = {"archive_bytes": file.stat().st_size, "allocated_bytes": allocation(file, file.stat())}
        return summarize(rows, physical, duplicates(rows, archive.open) if check_duplicates else [])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", action="append", nargs="+", metavar=("LABEL", "ROOT"), default=[])
    parser.add_argument("--zip", action="append", nargs=2, metavar=("LABEL", "FILE"), default=[])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--require-smaller", action="append", default=[], metavar="LABEL:FIELD")
    parser.add_argument("--no-duplicates", action="store_true")
    args = parser.parse_args()
    if any(len(tree) < 2 for tree in args.tree):
        parser.error("--tree needs a label and at least one existing root")
    report = {}
    for label, *folders in args.tree:
        report[label] = inspect_trees([Path(folder).resolve(strict=True) for folder in folders], not args.no_duplicates)
    for label, file in args.zip:
        report[label] = inspect_zip(Path(file), not args.no_duplicates)
    if args.compare:
        before = json.loads(args.compare.read_text(encoding="utf-8"))["measurements"]
        delta = {label: {key: number - before[label][key] for key, number in record.items()
                         if isinstance(number, int) and key in before[label]}
                 for label, record in report.items() if label in before}
    else:
        delta = {}
    args.output.write_text(json.dumps({"measurements": report, "delta": delta}, indent=2), encoding="utf-8")
    for key in args.require_smaller:
        label, metric = key.split(":", 1)
        if delta[label][metric] >= 0:
            raise SystemExit(f"No measured decrease: {key}")


if __name__ == "__main__":
    main()
