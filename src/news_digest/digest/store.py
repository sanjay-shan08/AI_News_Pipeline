"""SQLite and filesystem persistence for generated digest editions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from news_digest.digest.builder import dumps_edition_json
from news_digest.schemas import Edition

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS editions (
    edition_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    stats_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    markdown_text TEXT NOT NULL
);
"""


class EditionStore:
    """Persists draft editions in SQLite and exports edition.md / edition.json files."""

    def __init__(self, db_path: str | Path = "data/editions.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(_CREATE_TABLE_SQL)
            conn.commit()

    def save(self, edition: Edition) -> None:
        """Insert or replace an Edition in SQLite."""
        payload_json = dumps_edition_json(edition)
        stats_json = edition.run_stats.model_dump_json()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO editions (
                    edition_id, created_at, status, stats_json, payload_json, markdown_text
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    edition.edition_id,
                    edition.generated_at.isoformat(),
                    edition.status,
                    stats_json,
                    payload_json,
                    edition.markdown_text,
                ),
            )
            conn.commit()

    def get_latest(self) -> Edition | None:
        """Fetch the most recently created Edition, or None if the store is empty."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT payload_json
                FROM editions
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        return Edition.model_validate_json(row[0])

    def export_files(
        self,
        edition: Edition,
        output_dir: str | Path = "output",
    ) -> tuple[Path, Path]:
        """Write edition.md and edition.json to output_dir and return both Paths."""
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)

        md_path = target / "edition.md"
        json_path = target / "edition.json"
        md_path.write_text(edition.markdown_text, encoding="utf-8")
        json_path.write_text(dumps_edition_json(edition), encoding="utf-8")
        return md_path, json_path
