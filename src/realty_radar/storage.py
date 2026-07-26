from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from realty_radar.models import Listing


@dataclass(frozen=True)
class SaveResult:
    entity_id: int
    event_kind: str
    old_price: Optional[int] = None

    @property
    def is_alert_candidate(self) -> bool:
        return self.event_kind in ("new", "price_drop")


class Storage:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(path))
        self.connection.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            PRAGMA journal_mode = WAL;
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS entities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fingerprint TEXT NOT NULL UNIQUE,
                representative_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_id INTEGER NOT NULL REFERENCES entities(id),
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                url TEXT NOT NULL,
                price INTEGER NOT NULL,
                listing_json TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                UNIQUE(source, external_id)
            );

            CREATE INDEX IF NOT EXISTS idx_offers_entity ON offers(entity_id);
            CREATE INDEX IF NOT EXISTS idx_offers_last_seen ON offers(last_seen);

            CREATE TABLE IF NOT EXISTS source_state (
                source TEXT PRIMARY KEY,
                cursor TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                event_key TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                entity_id INTEGER NOT NULL REFERENCES entities(id),
                sent_at TEXT NOT NULL,
                PRIMARY KEY(event_key, profile_id)
            );
            """
        )
        self.connection.commit()

    def save_listing(self, listing: Listing) -> SaveResult:
        now = _now_text()
        with self.connection:
            offer = self.connection.execute(
                """
                SELECT id, entity_id, price
                FROM offers
                WHERE source = ? AND external_id = ?
                """,
                (listing.source, listing.external_id),
            ).fetchone()
            if offer:
                old_price = int(offer["price"])
                event_kind = "unchanged"
                if listing.price > 0 and old_price > 0 and listing.price < old_price:
                    event_kind = "price_drop"
                elif listing.price != old_price:
                    event_kind = "updated"
                self.connection.execute(
                    """
                    UPDATE offers
                    SET url = ?, price = ?, listing_json = ?, last_seen = ?
                    WHERE id = ?
                    """,
                    (
                        listing.url,
                        listing.price,
                        listing.to_json(),
                        now,
                        offer["id"],
                    ),
                )
                self._refresh_representative(int(offer["entity_id"]), now)
                return SaveResult(
                    entity_id=int(offer["entity_id"]),
                    event_kind=event_kind,
                    old_price=old_price,
                )

            entity = self.connection.execute(
                "SELECT id FROM entities WHERE fingerprint = ?",
                (listing.fingerprint(),),
            ).fetchone()
            if entity:
                entity_id = int(entity["id"])
                event_kind = "duplicate"
            else:
                cursor = self.connection.execute(
                    """
                    INSERT INTO entities(
                        fingerprint, representative_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (listing.fingerprint(), listing.to_json(), now, now),
                )
                entity_id = int(cursor.lastrowid)
                event_kind = "new"

            self.connection.execute(
                """
                INSERT INTO offers(
                    entity_id, source, external_id, url, price, listing_json,
                    first_seen, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    listing.source,
                    listing.external_id,
                    listing.url,
                    listing.price,
                    listing.to_json(),
                    now,
                    now,
                ),
            )
            self._refresh_representative(entity_id, now)
            return SaveResult(entity_id=entity_id, event_kind=event_kind)

    def _refresh_representative(self, entity_id: int, now: str) -> None:
        representative = self.connection.execute(
            """
            SELECT listing_json
            FROM offers
            WHERE entity_id = ?
            ORDER BY
                CASE WHEN price > 0 THEN 0 ELSE 1 END,
                price ASC,
                last_seen DESC
            LIMIT 1
            """,
            (entity_id,),
        ).fetchone()
        if representative:
            self.connection.execute(
                """
                UPDATE entities
                SET representative_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (representative["listing_json"], now, entity_id),
            )

    def get_cursor(self, source: str) -> Optional[str]:
        row = self.connection.execute(
            "SELECT cursor FROM source_state WHERE source = ?", (source,)
        ).fetchone()
        return None if row is None else row["cursor"]

    def set_cursor(self, source: str, cursor: Optional[str]) -> None:
        if cursor is None:
            return
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO source_state(source, cursor, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    cursor = excluded.cursor,
                    updated_at = excluded.updated_at
                """,
                (source, cursor, _now_text()),
            )

    def notification_exists(self, event_key: str, profile_id: str) -> bool:
        row = self.connection.execute(
            """
            SELECT 1 FROM notifications
            WHERE event_key = ? AND profile_id = ?
            """,
            (event_key, profile_id),
        ).fetchone()
        return row is not None

    def mark_notified(
        self, event_key: str, profile_id: str, entity_id: int
    ) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT OR IGNORE INTO notifications(
                    event_key, profile_id, entity_id, sent_at
                ) VALUES (?, ?, ?, ?)
                """,
                (event_key, profile_id, entity_id, _now_text()),
            )

    def close(self) -> None:
        self.connection.close()


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()

