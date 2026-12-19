"""Run the cross-platform smoke scenarios in the existing pytest suite."""
from pathlib import Path
import runpy


SCENARIOS = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "validation" / "portable-smoke.py")
)


def test_portable_engine_capabilities_without_desktop(tmp_path):
    SCENARIOS["check_capabilities"](tmp_path)


def test_portable_review_and_excel_report(tmp_path):
    SCENARIOS["check_review_and_report"](tmp_path)


def test_portable_task_retries_and_conflicts(tmp_path):
    SCENARIOS["check_retries"](tmp_path)


def test_portable_run_failure_leaves_no_output(tmp_path):
    SCENARIOS["check_failure_is_atomic"](tmp_path)
