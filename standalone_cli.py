from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from order_date_cli import configure_console_encoding
from standalone.exporter import build_plan, execute_plan, export_reports
from standalone.review import load_workspace, save_workspace
from standalone.workflow import StandaloneOptions, run_standalone, validate_roots


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="无需CSV的本地识别整理；扫描后自动关联明确且唯一的匹配，保留人工处理")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input-dir", type=Path)
    source.add_argument("--workspace", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--models-dir", type=Path)
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--device", choices=["auto", "gpu:0", "cpu"], default="auto")
    parser.add_argument("--force-reprocess", action="store_true")
    parser.add_argument("--association-mode", choices=["amount-date", "strict"], help="关联模式：金额＋日期／严格匹配；缺省使用工作区设置")
    association = parser.add_mutually_exclusive_group()
    association.add_argument("--auto-associate", action="store_true", help="对已有工作区显式执行保守自动关联，不确认OCR字段")
    association.add_argument("--no-auto-associate", action="store_true", help="关闭扫描结束后的自动关联")
    association.add_argument("--reassociate-all", action="store_true", help="先备份再重建全部关联，忽略原分组和拒绝匹配，保留人工字段及排除项")
    parser.add_argument("--simple-report", action="store_true", help="输出简洁报销表")
    parser.add_argument("--columns", help="简洁报销表列名，以英文逗号分隔并按此顺序输出")
    parser.add_argument("--uploader", help="简洁报销表默认上传人")
    parser.add_argument("--include-detailed", action="store_true", help="另存详细识别报告")
    parser.add_argument("--type-layout",choices=["separate","mixed"],help="订单发票分开或混合")
    parser.add_argument("--date-layout",choices=["none","month","day"],help="附件目录不分日期、按年月或按日")
    parser.add_argument("--organize", action="store_true", help="根据工作区复制附件；全部附件遵循所选类型和日期布局")
    return parser.parse_args(argv)


def _run_main(argv=None):
    configure_console_encoding()
    args = parse_args(argv)
    if args.organize and not args.workspace:
        raise ValueError("整理复制须通过 --workspace 读取已复核工作区")
    if args.workspace:
        workspace = load_workspace(args.workspace)
        if args.output_dir:
            _, output = validate_roots(Path(workspace.input_root), args.output_dir)
            workspace.output_root = str(output)
            workspace.revision += 1
    else:
        workspace = run_standalone(StandaloneOptions(args.input_dir, args.output_dir, args.cache, args.models_dir,
                                                     max(1, args.cpu_threads), args.force_reprocess,
                                                     not args.no_auto_associate and not args.reassociate_all, args.association_mode),
                                    lambda e: print(f"[{e['stage']}] {e['current']}/{e['total']} {e['current_file']}"))
        if not args.no_auto_associate and not args.reassociate_all:
            print(f"扫描后新增自动关联：{workspace.association_summary.get('created', 0)} 项；人工处理已保留")
    if args.association_mode:
        workspace.association_settings["mode"] = args.association_mode
        workspace.revision += 1
    if args.type_layout or args.date_layout:
        from standalone.business_export import validate_settings
        settings=dict(workspace.export_settings)
        if args.type_layout: settings["type_layout"]=args.type_layout
        if args.date_layout: settings["date_layout"]=args.date_layout
        workspace.export_settings=validate_settings(settings)
    if args.reassociate_all:
        from standalone.auto_link import reassociate_all
        result = reassociate_all(workspace)
        print(f"已重新关联 {len(result['created'])} 项；未关联：{result['unmatched']}；备份：{result['backup']}")
    elif args.auto_associate and args.workspace:
        from standalone.auto_link import auto_link
        print(f"自动确定关联：{len(auto_link(workspace))} 项")
    if args.simple_report:
        from standalone.business_export import supplement_invoice_types, validate_settings
        settings = dict(workspace.export_settings)
        if args.columns is not None:
            settings["columns"] = [c.strip() for c in args.columns.split(",")]
        if args.uploader is not None:
            settings["uploader"] = args.uploader
        settings["detailed"] = args.include_detailed
        workspace.export_settings = validate_settings(settings)
        supplement_invoice_types(workspace)
    save_workspace(workspace)
    if args.organize:
        plan = build_plan(workspace, unmatched_folder="未关联附件" if args.simple_report else None)
        print(json.dumps(asdict(plan), ensure_ascii=False, indent=2))
        report, outcomes = execute_plan(workspace, plan, simple=args.simple_report,
                                        detailed=not args.simple_report or args.include_detailed)
        failed = any(o["status"] == "COPY_FAILED" for o in outcomes)
    else:
        if args.simple_report:
            from standalone.business_export import export_business_report
            report = export_business_report(workspace)
            if args.include_detailed:
                export_reports(workspace, report.parent)
        else:
            report = export_reports(workspace)
        failed = any(d.field_status.get("ocr") == "OCR_FAILED" for d in workspace.documents)
    print(f"识别报告：{report}\n复核工作区：{Path(workspace.output_root) / '复核工作区.json'}")
    return int(failed)


def main(argv=None):
    from task_progress import TaskProgress,progress_context,LABELS
    configure_console_encoding()
    def display(event):
        stage=event.get("stage","")
        label="已完成" if stage=="complete" else "失败" if stage=="failed" else LABELS.get(stage,stage)
        counts=f"{event.get('current',0)}/{event['total']} " if event.get("total") else ""
        print(f"[{label}] {counts}{event.get('current_file','')} 已用 {int(event.get('elapsed',0))} 秒")
    reporter=TaskProgress(display,"独立识别整理",("scan","verify","model_init","ocr","rules","associate","supplement","plan","copy","excel","save"))
    try:
        from order_date.ocr_runtime import device_context
        with progress_context(reporter), device_context(parse_args(argv).device):
            result=_run_main(argv)
        reporter.finish()
        return result
    except Exception:
        reporter.finish(failed=True)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
