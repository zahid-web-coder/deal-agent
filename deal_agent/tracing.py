"""Every model call and tool call is one row, so any run can be replayed step by step and costs can be added up."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .state import RunState

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, started REAL, updated REAL, source TEXT, request TEXT, status TEXT, stop_reason TEXT,
    steps INTEGER, tool_calls INTEGER, active_s REAL, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL,
    cost_known INTEGER, state TEXT);
CREATE TABLE IF NOT EXISTS spans (
    id INTEGER PRIMARY KEY, run_id TEXT, step INTEGER, kind TEXT, name TEXT, started REAL, ms REAL, outcome TEXT,
    tokens_in INTEGER, tokens_out INTEGER, tokens_cached INTEGER, cost_usd REAL, input TEXT, output TEXT, retries TEXT);
CREATE INDEX IF NOT EXISTS spans_by_run ON spans (run_id, id);
CREATE INDEX IF NOT EXISTS runs_by_time ON runs (started, source, cost_usd);
"""


@dataclass
class Span:
    outcome: str = "ok"
    output: object = None
    name: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float | None = None
    not_counted_s: float = 0.0
    retries: list[str] | None = None


class TraceStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            if "retries" not in {row["name"] for row in self._db.execute("PRAGMA table_info(spans)")}:
                self._db.execute("ALTER TABLE spans ADD COLUMN retries TEXT")  # files made before retries were recorded

    def query(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, args)]

    def _write(self, sql: str, args: tuple) -> None:
        with self._lock, self._db:
            self._db.execute(sql, args)

    def save(self, state: RunState, source: str = "app") -> None:
        now = time.time()
        self._write(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET "
            "updated=excluded.updated, status=excluded.status, stop_reason=excluded.stop_reason, steps=excluded.steps, "
            "tool_calls=excluded.tool_calls, active_s=excluded.active_s, tokens_in=excluded.tokens_in, "
            "tokens_out=excluded.tokens_out, cost_usd=excluded.cost_usd, cost_known=excluded.cost_known, "
            "state=excluded.state",
            (state.run_id, now, now, source, state.request, state.status, state.stop_reason, state.step,
             state.tool_calls, state.active_s, state.tokens_in, state.tokens_out, state.cost_usd, state.cost_known,
             json.dumps(state.as_dict())))

    def spent_since(self, when: float) -> float:
        return self.query("SELECT coalesce(sum(cost_usd), 0) AS spent FROM runs WHERE started >= ? AND source = 'app'",
                          (when,))[0]["spent"]

    def delete_older_than(self, days: float) -> None:
        """Traces hold what people typed, so they are not kept forever."""
        before = time.time() - days * 86400
        self._write("DELETE FROM spans WHERE run_id IN (SELECT run_id FROM runs WHERE updated < ?)", (before,))
        self._write("DELETE FROM runs WHERE updated < ?", (before,))

    def load(self, run_id: str) -> RunState | None:
        rows = self.query("SELECT state FROM runs WHERE run_id = ?", (run_id,))
        return RunState.from_dict(json.loads(rows[0]["state"])) if rows else None

    @contextmanager
    def span(self, run_id: str, step: int, kind: str, name: str, given: object = None):
        """Records the call even when it raises, because failed calls are the ones worth reading later."""
        span, started = Span(name=name), time.time()
        clock = time.perf_counter()
        try:
            yield span
        except BaseException as error:
            span.outcome, span.output = "error", f"{type(error).__name__}: {error}"
            raise
        finally:
            self._write(
                "INSERT INTO spans (run_id, step, kind, name, started, ms, outcome, tokens_in, tokens_out, "
                "tokens_cached, cost_usd, input, output, retries) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, step, kind, span.name, started + span.not_counted_s,
                 (time.perf_counter() - clock - span.not_counted_s) * 1000, span.outcome,
                 span.tokens_in, span.tokens_out, span.tokens_cached, span.cost_usd, _text(given), _text(span.output),
                 json.dumps(span.retries) if span.retries else None))


def _text(value: object) -> str | None:
    return value if value is None or isinstance(value, str) else json.dumps(value, default=str)
