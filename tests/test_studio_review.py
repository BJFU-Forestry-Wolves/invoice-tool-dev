"""Synthetic-only upgrade, provenance, draft and concurrency regression."""
import json
import sqlite3

import pytest
from PIL import Image

from studio import review
from studio.library import Library
from studio.reader import field_evidence, validate
from studio.worker import dispatch
from order_date.models import OCRPage, OCRTextBlock


def api(lib, op, **args):
    return dispatch(lib, op, args, lambda *_: None)


def fake_invoice():
    return validate(dict(number="00001234", seller="虚构单位", amount="100", date="2026-01-01", purpose="纸张"))


def test_confirmation_and_drafts(tmp_path, monkeypatch):
    original = tmp_path / "样例.png"
    Image.new("RGB", (200, 100), "white").save(original)
    root = tmp_path / "库"
    lib = Library(root)
    i = lib.add(original)["id"]
    values = fake_invoice()

    def scan(*a, **kw):
        return dict(fields=values.copy(), issues=[], raw="", method="test", pages=1)
    monkeypatch.setattr("studio.library.read_invoice", scan)
    assert api(lib, "recognition.run", id=i)["state"] == "ready"
    patch = {"purpose": {"op": "set", "value": "人工用途"}, "paid": {"op": "clear"}}
    api(lib, "review.draft.save", id=i, revision=1, patch=patch)
    lib.close()
    lib = Library(root)
    assert api(lib, "review.detail", id=i)["draft"] == patch
    with pytest.raises(ValueError, match="草稿"):
        lib.export([i], tmp_path / "export")
    with pytest.raises(ValueError, match="CONFLICT"):
        api(lib, "review.save", id=i, revision=1, patch=patch, confirm=True)
    api(lib, "review.save", id=i, revision=2, patch=patch, confirm=True)
    values.update(purpose="第二次识别", paid="90.00")
    api(lib, "recognition.run", id=i, force=True)
    r = api(lib, "review.detail", id=i)
    assert r["previous"]["purpose"] == "纸张"
    assert r["automatic"]["paid"] == "90.00"
    assert r["fields"]["paid"] == "" and r["sources"]["paid"] == "cleared"
    assert r["fields"]["purpose"] == "人工用途"
    assert not r["reviewed"] and not r["draft"]
    p = {"purpose": {"op": "reset"}}
    api(lib, "review.save", id=i, revision=r["revision"], patch=p, confirm=True)
    assert api(lib, "review.detail", id=i)["fields"]["purpose"] == "第二次识别"
    assert api(lib, "review.history", id=i)[0]["action"] == "confirm"
    assert api(lib, "review.queue", ids=[i,i,1000]) == [i]
    lib.path(lib.row(i)).write_bytes(b"changed")
    with pytest.raises(ValueError):
        api(lib, "recognition.run", id=i, force=True)
    assert api(lib, "review.detail", id=i)["reviewed"]
    lib.close()


@pytest.mark.parametrize("broken", [False, True])
def test_old_metadata_and_rollback(tmp_path, broken):
    db = sqlite3.connect(tmp_path / "library.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY,edits TEXT,fields TEXT)")
    db.execute("INSERT INTO records VALUES(7,?,?)",
               ("bad" if broken else '{"paid":"","purpose":"手填"}', '{"amount":"12.00"}'))
    db.commit()
    if broken:
        with pytest.raises(json.JSONDecodeError):
            review.upgrade(db, tmp_path)
        assert len(db.execute("PRAGMA table_info(records)").fetchall()) == 3
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
    else:
        review.upgrade(db, tmp_path)
        review.upgrade(db, tmp_path)
        assert json.loads(db.execute("SELECT fields FROM field_overrides WHERE id=7").fetchone()[0]) == {
            "paid": "", "purpose": "手填"}
        assert not db.execute("SELECT * FROM recognition_results").fetchall()
    backup, = tmp_path.glob("library-before-*.sqlite3")
    old = sqlite3.connect(backup)
    assert old.execute("SELECT id FROM records").fetchone()[0] == 7
    assert len(old.execute("PRAGMA table_info(records)").fetchall()) == 3
    old.close()
    db.close()


def test_candidate_pages_and_coordinates():
    pages = []
    for i in range(2):
        value = "发票号码:0000123" + str(i)
        block = OCRTextBlock(value, value, 0.98, ((10, 20), (50, 20), (50, 40), (10, 40)), i)
        pages.append(OCRPage(i, (block,), (100, 80), "image_top_left"))
    items = field_evidence(pages, fake_invoice())["number"]
    assert [c["page"] for c in items] == [0, 1]
    assert items[1]["bbox"] == (10, 20, 50, 40)
    assert items[1]["source"] == "ocr"
