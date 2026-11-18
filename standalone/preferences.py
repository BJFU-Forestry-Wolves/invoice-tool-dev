from __future__ import annotations

import json
import os
import uuid
from pathlib import Path


def preferences_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "InvoiceAttachmentTool" / "gui_settings.json"


def read_preferences() -> dict:
    try:
        payload = json.loads(preferences_path().read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def write_preferences(payload: dict) -> None:
    path = preferences_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
