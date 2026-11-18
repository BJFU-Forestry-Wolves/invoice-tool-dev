from pathlib import Path

import pytest

from task_progress import TaskProgress,emit_progress,progress_context
from standalone.auto_link import auto_link
from standalone.exporter import build_plan,execute_plan
from standalone.business_export import validate_settings
from standalone.review import confirm_documents,create_group,save_workspace,load_workspace
from test_standalone import doc,ws


@pytest.mark.parametrize("kind",["separate","mixed"])
@pytest.mark.parametrize("dates",["none","month","day"])
def test_six_layouts_use_same_business_date_and_all_copies(ws,kind,dates):
    order=doc(ws,"order.png","order",payment_time="2026-08-16T12:00:00")
    invoice=doc(ws,"invoice.pdf","invoice",invoice_date="2026-09-02")
    pending=doc(ws,"pending.png","order",payment_time="2026-07-03")
    create_group(ws,[order.file_id,invoice.file_id])
    duplicate=Path(ws.input_root)/"same.png"
    duplicate.write_bytes(Path(order.paths[0]).read_bytes())
    order.paths.append(str(duplicate))
    ws.export_settings={"type_layout":kind,"date_layout":dates}
    plan=build_plan(ws)
    mapping={op.file_id:Path(op.destination) for op in plan.operations}
    assert len(plan.operations)==3
    assert plan.layout==ws.export_settings
    assert mapping[order.file_id].parent.parts[0]==("订单截图" if kind=="separate" else "附件")
    assert mapping[invoice.file_id].parent.parts[0]==("发票" if kind=="separate" else "附件")
    if dates=="none":
        assert all(len(p.parent.parts)==1 for p in mapping.values())
    else:
        expected="2026-08" if dates=="month" else "2026-08-16"
        assert mapping[order.file_id].parent.name==mapping[invoice.file_id].parent.name==expected
        assert mapping[pending.file_id].parent.name==("2026-07" if dates=="month" else "2026-07-03")
    report,outcomes=execute_plan(ws,plan,simple=True,detailed=False)
    assert all(o["status"]=="COPIED" for o in outcomes)
    assert all((Path(plan.batch_dir)/op.destination).is_file() for op in plan.operations)
    assert (report.parent/"复核工作区.json").is_file()


def test_multi_order_minimum_date_missing_date_and_independent_invoice(ws):
    early=doc(ws,"early.png","order",payment_time="2026-07-01")
    late=doc(ws,"late.png","order",payment_time="2026-08-02")
    invoice=doc(ws,"invoice.pdf","invoice",invoice_date="2026-09-03")
    independent=doc(ws,"independent.pdf","invoice",invoice_date="2026-10-04",invoice_number="22222222")
    create_group(ws,[late.file_id,invoice.file_id,early.file_id])
    ws.export_settings={"date_layout":"day","type_layout":"mixed"}
    plan=build_plan(ws)
    paths={op.file_id:Path(op.destination).parent.name for op in plan.operations}
    assert {paths[d.file_id] for d in (early,late,invoice)}=={"2026-07-01"}
    assert paths[independent.file_id]=="2026-10-04"
    early.detected["payment_time"]=None
    late.detected["payment_time"]=None
    # Reconfirm the association after changing the matching basis.
    ws.groups.clear()
    create_group(ws,[early.file_id,late.file_id,invoice.file_id])
    paths={op.file_id:Path(op.destination).parent.name for op in build_plan(ws).operations}
    assert paths[invoice.file_id]=="日期未知"


def test_layout_changes_invalidate_preview_and_restore_settings(ws):
    doc(ws,"order.png","order")
    plan=build_plan(ws)
    ws.export_settings={"type_layout":"mixed","date_layout":"none"}
    with pytest.raises(ValueError): execute_plan(ws,plan)
    restored=load_workspace(save_workspace(ws))
    assert restored.export_settings==ws.export_settings
    assert validate_settings({})["date_layout"]=="month"
    with pytest.raises(ValueError): validate_settings({"date_layout":"year"})


def test_progress_unknown_stages_checkpoints_monotonic_and_failure():
    events=[]
    task=TaskProgress(events.append,"一键导出",("verify","associate","copy","excel","save"))
    with progress_context(task):
        emit_progress("verify",1,1)
        emit_progress("associate",1,1)
        emit_progress("save",1,1)
        emit_progress("model_init",0,0)
        emit_progress("copy",1,2)
        emit_progress("copy",2,2)
        emit_progress("excel",1,1)
    assert all(e["overall"]<100 for e in events)
    assert events[2]["overall"]==events[1]["overall"]
    assert events[3]["indeterminate"]
    assert [e["overall"] for e in events]==sorted(e["overall"] for e in events)
    task.finish()
    assert events[-1]["overall"]==100 and events[-1]["finished"]
    failure=[]
    task=TaskProgress(failure.append,stages=("copy",))
    task.event({"stage":"copy","current":1,"total":2})
    task.finish(failed=True)
    assert failure[-1]["overall"]==50 and failure[-1]["stage"]=="failed"


def test_auto_link_reports_verification_and_each_order(ws):
    doc(ws,"order.png","order")
    doc(ws,"invoice.pdf","invoice")
    events=[]
    auto_link(ws,progress_callback=events.append)
    assert {e["stage"] for e in events}=={"verify","associate"}
    assert any(e.get("current_file") for e in events)
    assert events[-1]["current"]==events[-1]["total"]==1
