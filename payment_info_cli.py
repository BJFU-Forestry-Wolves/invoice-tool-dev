from __future__ import annotations

import argparse
from pathlib import Path

from order_date_cli import configure_console_encoding, default_models_dir
from payment_info.workflow import WorkflowOptions, run_payment_workflow


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="从订单截图识别支付时间，从发票识别价税合计及商品/服务名称")
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--attach-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--models-dir", type=Path, default=default_models_dir())
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--device", choices=["auto", "gpu:0", "cpu"], default="auto")
    parser.add_argument("--force-reprocess", action="store_true")
    return parser.parse_args(argv)


def _run_main(argv: list[str] | None = None) -> int:
    configure_console_encoding()
    args = parse_args(argv)
    result = run_payment_workflow(WorkflowOptions(args.csv, args.attach_root, args.output_dir,
                                                 args.cache, args.models_dir, max(1, args.cpu_threads), args.force_reprocess),
                                  lambda event: print(f"[{event['stage']}] {event['current']}/{event['total']} {event['current_file']}"))
    print(f"Excel报告：{result.report_path}\nJSON结果：{result.result_json_path}")
    print(f"附件 {result.total_files}，报销编号自动确认 {result.accepted}，待复核 {result.review}，OCR失败 {result.failed}")
    return 1 if result.failed else 0


def main(argv=None):
    from order_date.ocr_runtime import cli_device_context
    with cli_device_context(parse_args(argv).device):
        return _run_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
