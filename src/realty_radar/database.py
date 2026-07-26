from __future__ import annotations

import importlib
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence


class DatabaseConnection:
    """Small DB-API compatibility layer for SQLite and PostgreSQL."""

    def __init__(
        self,
        sqlite_path: Optional[Path] = None,
        database_url: str = "",
    ):
        self.dialect = "postgresql" if database_url else "sqlite"
        self._transaction: Any = None
        if database_url:
            if not database_url.startswith(("postgresql://", "postgres://")):
                raise ValueError("database_url must use postgresql://")
            try:
                psycopg = importlib.import_module("psycopg")
                rows = importlib.import_module("psycopg.rows")
            except ImportError:
                raise RuntimeError(
                    "PostgreSQL requires the 'postgres' project extra"
                ) from None
            try:
                self.raw = psycopg.connect(database_url, row_factory=rows.dict_row)
                self.raw.autocommit = True
            except Exception as exc:
                raise RuntimeError(
                    "PostgreSQL connection failed ({})".format(type(exc).__name__)
                ) from None
        else:
            if sqlite_path is None:
                raise ValueError("sqlite_path is required when database_url is empty")
            sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            self.raw = sqlite3.connect(str(sqlite_path), check_same_thread=False)
            self.raw.row_factory = sqlite3.Row

    def execute(self, query: str, params: Sequence[Any] = ()) -> Any:
        statement = query.replace("?", "%s") if self.dialect == "postgresql" else query
        return self.raw.execute(statement, params)

    def executemany(self, query: str, params: Iterable[Sequence[Any]]) -> Any:
        statement = query.replace("?", "%s") if self.dialect == "postgresql" else query
        return self.raw.executemany(statement, params)

    def executescript(self, script: str) -> None:
        if self.dialect == "sqlite":
            self.raw.executescript(script)
            return
        for statement in script.split(";"):
            if statement.strip():
                self.raw.execute(statement)

    def commit(self) -> None:
        if self.dialect == "sqlite":
            self.raw.commit()

    def close(self) -> None:
        self.raw.close()

    def __enter__(self) -> "DatabaseConnection":
        if self.dialect == "postgresql":
            self._transaction = self.raw.transaction()
            self._transaction.__enter__()
        else:
            self.raw.__enter__()
        return self

    def __exit__(self, *args: Any) -> Any:
        if self.dialect == "postgresql":
            return self._transaction.__exit__(*args)
        return self.raw.__exit__(*args)
