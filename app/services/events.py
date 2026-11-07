"""Histórico de eventos (início, pausa, fim, queda de conexão...) em SQLite."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path


class EventLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts REAL NOT NULL,"
            " kind TEXT NOT NULL,"
            " data TEXT NOT NULL DEFAULT '{}')"
        )
        self._db.commit()

    def add(self, kind: str, **data) -> dict:
        ts = time.time()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO events (ts, kind, data) VALUES (?, ?, ?)",
                (ts, kind, json.dumps(data, ensure_ascii=False)),
            )
            self._db.commit()
            # mantém só os 2000 mais recentes
            self._db.execute("DELETE FROM events WHERE id <= ?", (cur.lastrowid - 2000,))
            self._db.commit()
        return {"id": cur.lastrowid, "ts": ts, "kind": kind, "data": data}

    def recent(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, ts, kind, data FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"id": r[0], "ts": r[1], "kind": r[2], "data": json.loads(r[3])} for r in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()
