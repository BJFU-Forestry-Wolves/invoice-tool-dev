"""Read-only spot check of a local review workspace; never writes business data."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from standalone.review import document_issues, load_workspace
from standalone.source_preview import SourceReference, SourceRenderer, anchors, project_box
from order_date.hashing import sha256_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args()
    workspace = load_workspace(args.workspace, verify=False)
    renderer = SourceRenderer()
    selected = [d for d in workspace.documents if d.values.get("transaction_time_type") == "purchase"]
    selected += [d for d in workspace.documents if d.values.get("item_verification", {}).get("status") == "SOURCE_CONFLICT"][:4]
    selected += [d for d in workspace.documents if d.effective_kind == "order" and d.values.get("transaction_time_type") == "payment"][:2]
    results = dict(checked=0, purchase=0, pdf=0, reliable_region=0, whole_page_fallback=0, failed=0)
    for document in selected:
        try:
            path = next(p for p in document.paths if Path(p).is_file() and sha256_path(Path(p)) == document.file_hash)
            point = anchors(document, document_issues(workspace, document))[0]
            image, _ = renderer.render(SourceReference(document.file_id, document.file_hash, path), point.page_index)
            reliable = project_box(point, image.width, image.height) is not None
            results["checked"] += 1
            results["purchase"] += document.values.get("transaction_time_type") == "purchase"
            results["pdf"] += Path(path).suffix.lower() == ".pdf"
            results["reliable_region" if reliable else "whole_page_fallback"] += 1
        except Exception as error:
            results["failed"] += 1
            print(document.file_id[:16], type(error).__name__)
    print(results)
    return bool(results["failed"])


if __name__ == "__main__":
    raise SystemExit(main())
