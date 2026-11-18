from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import uuid
from pathlib import Path


RESOURCES = Path(__file__).parent / "resources"


def custom_dictionary_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "InvoiceAttachmentTool" / "dictionaries" / "custom.json"


def key(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def validate_dictionary(value: dict) -> dict:
    if not isinstance(value, dict) or value.get("schema_version") != 1 or not isinstance(value.get("version"), str):
        raise ValueError("词典须包含 schema_version=1 和文本 version")
    aliases = {}
    if not isinstance(value.get("entries", []), list) or not isinstance(value.get("corrections", []), list):
        raise ValueError("词条和纠错映射须为列表")
    for entry in value.get("entries", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("standard"), str) or not entry["standard"].strip():
            raise ValueError("词条必须包含非空标准名称")
        if not isinstance(entry.get("aliases", []), list) or not all(isinstance(s, str) and s.strip() for s in entry.get("aliases", [])):
            raise ValueError("别名须为非空文本列表")
        for alias in [entry["standard"], *entry.get("aliases", [])]:
            prior = aliases.setdefault(key(alias), entry["standard"])
            if prior != entry["standard"]:
                raise ValueError(f"词典别名指向冲突：{alias}")
    corrections = {}
    for correction in value.get("corrections", []):
        if not isinstance(correction, dict) or not all(isinstance(correction.get(k), str) and correction[k].strip() for k in ("wrong", "right")):
            raise ValueError("纠错映射必须包含非空 wrong/right")
        if not isinstance(correction.get("requires_evidence", True), bool):
            raise ValueError("requires_evidence 须为布尔值")
        if key(correction["wrong"]) in aliases and key(correction["wrong"]) != key(correction["right"]):
            raise ValueError("不能将已知合法词条自动认定为错字")
        prior = corrections.setdefault(key(correction["wrong"]), correction["right"])
        if prior != correction["right"]:
            raise ValueError("纠错映射冲突")
    excluded = value.get("excluded", {})
    if not isinstance(excluded, dict) or any(not isinstance(v, list) or not all(isinstance(s, str) and s for s in v) for v in excluded.values()):
        raise ValueError("排除规则须为文本列表")
    return value


def load_dictionary() -> dict:
    builtin = json.loads((RESOURCES / "item_dictionary.json").read_text(encoding="utf-8"))
    path = custom_dictionary_path()
    if not path.is_file():
        return validate_dictionary(builtin)
    custom = validate_dictionary(json.loads(path.read_text(encoding="utf-8")))
    combined = {**builtin, "version": builtin["version"] + "+" + custom["version"],
                "entries": builtin["entries"] + custom.get("entries", []),
                "corrections": builtin["corrections"] + custom.get("corrections", []),
                "excluded": {area: list(dict.fromkeys(builtin["excluded"].get(area, []) + custom.get("excluded", {}).get(area, [])))
                             for area in set(builtin["excluded"]) | set(custom.get("excluded", {}))}}
    return validate_dictionary(combined)


def resource_fingerprint() -> str:
    data = {"dictionary": load_dictionary(), "time_rules": json.loads((RESOURCES / "time_rules.json").read_text(encoding="utf-8"))}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def import_dictionary(path: Path) -> str:
    custom = validate_dictionary(json.loads(path.read_text(encoding="utf-8-sig")))
    # Check conflicts against the built-in vocabulary before replacing user settings.
    builtin = json.loads((RESOURCES / "item_dictionary.json").read_text(encoding="utf-8"))
    validate_dictionary({**custom, "entries": builtin["entries"] + custom.get("entries", []),
                         "corrections": builtin["corrections"] + custom.get("corrections", [])})
    target = custom_dictionary_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(uuid.uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)
    return resource_fingerprint()


def export_dictionary(path: Path) -> None:
    path.write_text(json.dumps(load_dictionary(), ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_item(text: str, independent_text: str = "", dictionary: dict | None = None) -> tuple[str, list[str], list[str]]:
    dictionary = dictionary or load_dictionary()
    value = unicodedata.normalize("NFKC", text).strip()
    value = re.sub(r"^\*[^*]+\*\s*", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    evidence, suggestions = [], []
    for correction in dictionary.get("corrections", []):
        wrong, right = correction["wrong"], correction["right"]
        if wrong not in value:
            continue
        protected = bool(re.search(r"[A-Za-z0-9]", wrong + right))
        supported = right in independent_text
        if supported or (not protected and not correction.get("requires_evidence", True)):
            value = value.replace(wrong, right)
            evidence.append(f"词典纠错：{wrong} → {right}" + ("（独立来源支持）" if supported else ""))
        else:
            suggestions.append(f"疑似错字：{wrong} → {right}，尚无独立证据")
    for entry in dictionary.get("entries", []):
        if entry.get("category") != "品牌":
            for alias in entry.get("aliases", []):
                if alias in value and alias != entry["standard"] and not re.search(r"\d", alias + entry["standard"]):
                    value = value.replace(alias, entry["standard"])
                    evidence.append(f"规范别名：{alias} → {entry['standard']}")
        if any(key(alias) in key(value) for alias in [entry["standard"], *entry.get("aliases", [])]):
            evidence.append("词典类别：" + str(entry.get("category", "")) + "／" + entry["standard"])
        if entry.get("category") == "型号":
            standard = entry["standard"]
            for match in re.finditer(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9-]*\d[A-Za-z0-9-]*", value):
                token = match[0]
                comparable = lambda s: s.upper().translate(str.maketrans({"0":"O", "1":"I"}))
                if token.upper() != standard.upper() and comparable(token) == comparable(standard):
                    if standard in independent_text:
                        value = value.replace(token, standard)
                        evidence.append(f"型号纠错：{token} → {standard}（独立来源支持）")
                    else:
                        suggestions.append(f"型号疑点：{token} / {standard}，保留原文等待独立证据")
    # Dictionary categories aid validation; they never replace a full name or invent a model.
    return value, list(dict.fromkeys(evidence)), suggestions
