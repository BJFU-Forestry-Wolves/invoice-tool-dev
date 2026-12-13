"""Executable examples for the proposed protocol. No live library or bridge required."""
import json
import re
from pathlib import Path

from standalone.models import Document
from studio.reader import FORM_FIELDS


def test_proposed_bridge_examples():
    spec = (Path(__file__).resolve().parents[1] / "docs/PIAOJIAN_BRIDGE_V1.md").read_text("utf-8")
    examples = re.findall(r'^\x60{3}json\n(.*?)\n\x60{3}', spec, re.M | re.S)
    request, progress, result = map(json.loads, examples[0].splitlines())
    for message in (progress, result):
        assert all(message[k] == request[k] for k in ("v", "task_id", "seq"))
    assert result["result"]["items"][0]["id"] == request["payload"]["ids"][0]
    assert json.loads(examples[1])["code"] == "CONFLICT"

    sample = json.loads(examples[2])
    assert re.fullmatch("[0-9a-f]{64}", sample["digest"])
    mapping = dict(number="invoice_number", date="invoice_date", amount="invoice_amount",
                   paid_date="payment_time", paid="paid_amount", purpose="purpose")
    assert set(mapping) <= set(FORM_FIELDS)
    detected = {mapping[k]: v for k, v in sample["fields"].items() if k not in sample["edits"]}
    manual = {mapping[k]: None if v == "" else v for k, v in sample["edits"].items()}
    doc = Document(sample["document_id"], sample["digest"], [], "invoice", detected, manual)
    doc.detected.update({mapping[k]: v for k, v in sample["rescan"].items()})
    assert doc.values == sample["expected"]
    assert doc.values["paid_amount"] is None
    assert "order_time" not in doc.values
