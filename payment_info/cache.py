from __future__ import annotations

import json

from order_date.cache_db import OCRCache

from .models import PaymentFileResult, file_from_payload, to_payload


class PaymentRuleCache:
    """Additive namespace on the shared OCR database; old extraction tables are untouched."""

    def __init__(self, cache: OCRCache):
        self.connection = cache.connection
        with self.connection:
            self.connection.execute("""CREATE TABLE IF NOT EXISTS payment_extraction_results (
                file_hash TEXT NOT NULL, kind TEXT NOT NULL, engine_fingerprint TEXT NOT NULL,
                rule_version TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(file_hash, kind, engine_fingerprint, rule_version))""")

    def get(self, file_hash: str, kind: str, fingerprint: str, version: str) -> PaymentFileResult | None:
        row = self.connection.execute(
            "SELECT payload FROM payment_extraction_results WHERE file_hash=? AND kind=? AND engine_fingerprint=? AND rule_version=?",
            (file_hash, kind, fingerprint, version),
        ).fetchone()
        return file_from_payload(json.loads(row[0])) if row else None

    def store(self, result: PaymentFileResult, fingerprint: str) -> None:
        with self.connection:
            self.connection.execute("INSERT OR REPLACE INTO payment_extraction_results VALUES (?, ?, ?, ?, ?)",
                                    (result.file_hash, result.kind, fingerprint, result.rule_version,
                                     json.dumps(to_payload(result), ensure_ascii=False)))
