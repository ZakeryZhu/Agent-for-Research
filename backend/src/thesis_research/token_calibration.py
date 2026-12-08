"""Reuse validated input estimates within a profile, without sharing task budgets.

Only numeric calibration is shared, keyed by TokenEstimator's provider, endpoint,
model and tokenizer identity. No conversation content or credentials are stored.
"""

import json
from typing import Any


class TokenCalibrations:
    def __init__(self, store):
        self.store = store
        with store.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS model_token_calibrations (
                identity TEXT PRIMARY KEY, calibration_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    @staticmethod
    def _parse(value):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}

    def _get(self, conn, estimator):
        row = conn.execute(
            "SELECT calibration_json FROM model_token_calibrations WHERE identity=?",
            (estimator.identity,),
        ).fetchone()
        value = self._parse(row[0]) if row else None
        return value if estimator.accepts(value) else None

    @staticmethod
    def _put(conn, value):
        conn.execute(
            """INSERT INTO model_token_calibrations(identity,calibration_json) VALUES(?,?)
            ON CONFLICT(identity) DO UPDATE SET calibration_json=excluded.calibration_json,
            updated_at=CURRENT_TIMESTAMP""",
            (value["identity"], json.dumps(value)),
        )

    def load(self, estimator) -> dict[str, Any] | None:
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            saved = self._get(conn, estimator)
            if saved is not None:
                return saved
            # Migrate already-observed estimates on first use of this identity.
            # Scan numeric task states only, never recall or rewrite chat history.
            candidates = []
            for row in conn.execute("SELECT state_json FROM task_safety"):
                value = self._parse(row[0]).get("token_estimator")
                if estimator.accepts(value):
                    candidates.append(value)
            if not candidates:
                return None
            saved = estimator.diagnostics | {
                "factor": max(value["factor"] for value in candidates),
                "observations": sum(value["observations"] for value in candidates),
            }
            self._put(conn, saved)
            return saved

    def observe(self, estimator):
        """Called once per validated main/final/compaction API response."""
        if not estimator.accepts(estimator.diagnostics):
            return
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            saved = self._get(conn, estimator)
            value = estimator.diagnostics | {
                "factor": max(estimator.factor, saved["factor"])
                if saved
                else estimator.factor,
                "observations": saved["observations"] + 1 if saved else 1,
            }
            # A concurrent task with an older/lower factor must not undo a known
            # correction. This also keeps the existing 15% estimation margin.
            self._put(conn, value)
        estimator.restore(value)
