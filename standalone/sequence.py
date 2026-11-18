"""One stable sequence for reports and copied attachments."""
from dataclasses import dataclass

from .review import conflict_ids, group_summary, invoice_duplicates


@dataclass(frozen=True)
class SequenceEntry:
    sequence: str
    item_id: str
    file_ids: list[str]
    inclusion: str


def sequence_entries(workspace):
    conflicts = conflict_ids(workspace)
    eligible = {d.file_id for d in workspace.documents if d.active and d.reviewed and not d.excluded
                and d.effective_kind in ("order", "invoice") and d.file_id not in conflicts}
    units, occupied = [], set()
    # Invalid/stale groups cannot quietly fall back to standalone confirmation.
    reserved = {fid for g in workspace.groups for fid in g.file_ids
                if g.confirmed or not any("用户已解除关联" in warning for warning in g.warnings)}
    for group in workspace.groups:
        if group.confirmed and group_summary(workspace, group)["confirmed"]:
            units.append((group.group_id, list(group.file_ids), "自动确定关联" if group.confirmation_method == "automatic" else "已确认业务组"))
            occupied.update(group.file_ids)
            eligible.update(group.file_ids)
    duplicate_skip = set()
    for docs in invoice_duplicates(workspace).values():
        valid = sorted((d for d in docs if d.file_id in eligible), key=lambda d: (d.file_id not in occupied, d.file_id))
        duplicate_skip.update(d.file_id for d in valid[1:])
    for document in workspace.documents:
        fid = document.file_id
        if fid in eligible and fid not in occupied and fid not in reserved and fid not in duplicate_skip:
            units.append((fid, [fid], "已单独确认附件"))
    def key(unit):
        times = [workspace.document(fid).values.get("transaction_reference_time", workspace.document(fid).values.get("payment_time"))
                 for fid in unit[1] if workspace.document(fid).effective_kind == "order"]
        times = [t for t in times if t]
        return not bool(times), min(times) if times else "", unit[0]
    result = []
    width = max(4, len(str(len(units))))
    for index, (item_id, ids, inclusion) in enumerate(sorted(units, key=key), 1):
        ids = [fid for fid in ids if fid not in duplicate_skip]
        if ids:
            result.append(SequenceEntry(str(len(result)+1).zfill(width), item_id, sorted(ids), inclusion))
    return result
