"""Public review operations for workspace and portable records."""
from dataclasses import replace

from standalone import review as _workspace
from standalone.review import (
    confirm_all_documents, create_group, document_issues,
    edit_document, group_summary, invalidate_groups, invoice_duplicates,
    reject_suggestion, relocate_source, set_excluded,
    suggestions, unlink_groups, validate_edits, verify_sources,
)
from .contracts import InvoiceRecord, ReviewPatch
from .errors import CoreError


def save_workspace(workspace, *args, **kwargs):
    # Resolve the active persistence implementation at call time.
    return _workspace.save_workspace(workspace, *args, **kwargs)


def confirm_documents(workspace, file_ids, *, full_source_check=True):
    return _workspace.confirm_documents(workspace, file_ids, full_source_check=full_source_check)


def apply_patch(record: InvoiceRecord, patch: ReviewPatch) -> InvoiceRecord:
    from .extraction import validate
    if patch.expected_revision != record.revision:
        raise CoreError("CONFLICT", "Stale review")
    if not isinstance(patch.changes, dict) or any(
        key not in record.fields or not isinstance(value, str)
        for key, value in patch.changes.items()
    ):
        raise CoreError("INVALID", "Invalid field or value")
    normalized = validate(patch.changes)
    fields = dict(record.fields)
    for key in patch.changes:
        fields[key] = replace(fields[key], override=normalized[key])
    return replace(record, fields=fields, revision=record.revision + 1)
