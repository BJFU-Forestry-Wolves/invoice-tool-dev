"""Local-only CLI. Never starts an HTTP listener."""
import argparse
from contextlib import redirect_stdout
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from invoice_core.contracts import API_VERSION
from invoice_core.devices import capabilities, create_engine
from invoice_core.errors import CoreError
from invoice_core.tasks import TaskContext


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="cmd", required=True)
    info = commands.add_parser("capabilities")
    run = commands.add_parser("run")
    for cmd in (info, run):
        cmd.add_argument("--models", type=Path)
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--engine", default="rapid")
    run.add_argument("--device", default="auto")
    run.add_argument("--edits", type=Path)
    run.add_argument("--task-id")
    run.add_argument("--force-ocr", action="store_true")
    args = parser.parse_args()
    if args.cmd == "capabilities":
        print(json.dumps({"version": API_VERSION, "engines": [asdict(c) for c in capabilities(args.models)]}))
        return
    from invoice_core.batch import run_batch
    if args.task_id is not None and not 1 <= len(args.task_id) <= 128:
        raise CoreError("INVALID", "Expected a 1–128 character task id")
    with TemporaryDirectory() as temp, redirect_stdout(sys.stderr):
        os.environ["INVOICE_DATA_ROOT"] = temp
        if args.models:
            os.environ["INVOICE_MODELS_DIR"] = str(args.models.resolve())
        engine = create_engine(args.engine, args.models, args.device)
        try:
            edits = json.loads(args.edits.read_text("utf-8-sig")) if args.edits else {}
            result = run_batch(args.input, args.output, engine, TaskContext(), edits=edits,
                               task_id=args.task_id, force_ocr=args.force_ocr)
        finally:
            engine.close()
    print(json.dumps({"items": len(result["items"]), "task_id": args.task_id}))


if __name__ == "__main__":
    try:
        main()
    except CoreError as exc:
        print(json.dumps(exc.as_dict()), file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print(json.dumps({"code": "CANCELLED", "error": "Interrupted"}), file=sys.stderr)
        sys.exit(130)
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        print(json.dumps({"code": "INVALID", "error": str(exc)}), file=sys.stderr)
        sys.exit(2)
    except Exception:
        print(json.dumps({"code": "INTERNAL", "error": "Processing failed"}), file=sys.stderr)
        sys.exit(1)
