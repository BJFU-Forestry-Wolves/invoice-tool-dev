"""Explicit cache cleanup; never touches models, reports or review workspaces."""
from pathlib import Path
import sqlite3

from task_progress import emit_progress


CACHE_TABLES = ("ocr_results", "ocr_jobs", "ocr_runtime_results", "extraction_results",
                "payment_extraction_results", "standalone_extractions", "item_region_ocr", "files")


def clear_ocr_caches(paths, progress_callback=None):
    paths = list(dict.fromkeys(Path(path).resolve() for path in paths))
    result = dict(files=0, records=0, databases=0)
    emit_progress("cache_clear", 0, len(paths), callback=progress_callback)
    existing = [path for path in paths if path.is_file()]
    if not existing:
        emit_progress("cache_clear", len(paths), len(paths), callback=progress_callback)
        return result
    # Attach all selected databases before starting: a locked database or an
    # SQL error must roll back the entire cleanup, including earlier tables.
    connection = sqlite3.connect(existing[0].as_uri() + "?mode=rw", uri=True, timeout=1)
    try:
        for index, path in enumerate(existing[1:], 1):
            connection.execute(f"ATTACH DATABASE ? AS cache{index}", (path.as_uri() + "?mode=rw",))
        connection.execute("BEGIN IMMEDIATE")
        hashes = set()
        for index, path in enumerate(existing):
            schema = "main" if index == 0 else f"cache{index}"
            tables = {row[0] for row in connection.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'")}
            for table in CACHE_TABLES:
                if table not in tables:
                    continue
                columns = {row[1] for row in connection.execute(f'PRAGMA {schema}.table_info("{table}")')}
                if "file_hash" in columns:
                    hashes.update(row[0] for row in connection.execute(f'SELECT DISTINCT file_hash FROM {schema}."{table}"'))
                result["records"] += connection.execute(f'SELECT COUNT(*) FROM {schema}."{table}"').fetchone()[0]
                connection.execute(f'DELETE FROM {schema}."{table}"')
            result["databases"] += 1
            emit_progress("cache_clear", index + 1, len(existing), str(path), callback=progress_callback)
        connection.commit()
        result["files"] = len(hashes)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return result
