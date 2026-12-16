from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from pathlib import Path


def make_cache_key(
    *,
    provider: str,
    model: str,
    source_lang: str,
    target_lang: str,
    style: str,
    source_text: str,
) -> str:
    payload = f"{provider}\0{model}\0{source_lang}\0{target_lang}\0{style}\0{source_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class TranslationCache:

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    style TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            self._conn.commit()

    def get_many(self, keys: list[str]) -> dict[str, str]:
        if not keys:
            return {}
        found: dict[str, str] = {}
        with self._lock:
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = self._conn.execute(
                    f"SELECT cache_key, translated_text FROM translations WHERE cache_key IN ({placeholders})",
                    chunk,
                ).fetchall()
                for k, v in rows:
                    found[k] = v
        return found

    def put_many(
        self,
        entries: list[tuple[str, str, str, str, str, str, str, str]],
    ) -> None:
        if not entries:
            return
        now = int(time.time())
        rows = [(*item, now) for item in entries]
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO translations
                (cache_key, provider, model, source_lang, target_lang, style, source_text, translated_text, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            self._conn.commit()

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM translations").fetchone()
            return int(row[0]) if row else 0

    def clear(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM translations")
            self._conn.commit()
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()
