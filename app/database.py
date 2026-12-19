"""DB-API adapter with SQLite for local development and optional PostgreSQL."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Connection:
    def __init__(self, raw, postgres: bool):
        self.raw = raw
        self.postgres = postgres

    def execute(self, sql, params=()):
        # All SQL templates in this project use '?' only for placeholders.
        return self.raw.execute(sql.replace("?", "%s") if self.postgres else sql, params)


class Database:
    def __init__(self, path: str | Path | None = None):
        self.url = str(path) if path is not None else os.getenv("HELPDESK_DATABASE_URL", "")
        self.postgres = self.url.startswith(("postgresql://", "postgres://"))
        self.path = None if self.postgres else Path(
            self.url or os.environ.get("HELPDESK_DB_PATH", str(Path(__file__).resolve().parent.parent / "helpdesk.db"))
        )

    @contextmanager
    def connection(self):
        if self.postgres:
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError as exc:
                raise RuntimeError("Install requirements-postgres.txt to use PostgreSQL") from exc
            raw = psycopg.connect(self.url, row_factory=dict_row)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            raw = sqlite3.connect(self.path, timeout=10)
            raw.row_factory = sqlite3.Row
            raw.execute("PRAGMA foreign_keys = ON")
        try:
            with raw:
                yield Connection(raw, self.postgres)
        finally:
            raw.close()

    def initialize(self):
        from app.migrations import migrate
        with self.connection() as connection:
            migrate(connection)
