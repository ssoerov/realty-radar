from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence

from realty_radar.models import Listing


@dataclass(frozen=True)
class SaveResult:
    entity_id: int
    event_kind: str
    old_price: Optional[int] = None

    @property
    def is_alert_candidate(self) -> bool:
        return self.event_kind in ("new", "price_drop", "better_offer")


@dataclass(frozen=True)
class PendingEvent:
    event_key: str
    entity_id: int
    event_kind: str
    listing: Listing
    old_price: Optional[int]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class RunRecord:
    id: int
    started_at: str
    finished_at: str
    status: str
    stats: Mapping[str, Any]
    error: str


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

            CREATE TABLE IF NOT EXISTS events (
                event_key TEXT PRIMARY KEY,
                entity_id INTEGER NOT NULL REFERENCES entities(id),
                event_kind TEXT NOT NULL,
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                listing_json TEXT NOT NULL,
                old_price INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_events_entity ON events(entity_id);

            CREATE TABLE IF NOT EXISTS notifications (
                event_key TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                entity_id INTEGER NOT NULL REFERENCES entities(id),
                sent_at TEXT NOT NULL,
                PRIMARY KEY(event_key, profile_id)
            );

            CREATE TABLE IF NOT EXISTS run_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                status TEXT NOT NULL,
                stats_json TEXT NOT NULL,
                error TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_run_history_finished
                ON run_history(finished_at DESC);
            """
        )
        self.connection.commit()

    def save_listing(self, listing: Listing) -> SaveResult:
        now = _now_text()
        with self.connection:
            offer = self.connection.execute(
                """
                SELECT id, entity_id, price, listing_json
                FROM offers
                WHERE source = ? AND external_id = ?
                """,
                (listing.source, listing.external_id),
            ).fetchone()
            if offer:
                existing_price = int(offer["price"])
                event_kind = "unchanged"
                if (
                    listing.price > 0
                    and existing_price > 0
                    and listing.price < existing_price
                ):
                    event_kind = "price_drop"
                elif listing.price != existing_price or (
                    Listing.from_json(str(offer["listing_json"])).content_signature()
                    != listing.content_signature()
                ):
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
                result = SaveResult(
                    entity_id=int(offer["entity_id"]),
                    event_kind=event_kind,
                    old_price=existing_price,
                )
                self._record_event(result, listing, now)
                return result

            entity = self.connection.execute(
                "SELECT id FROM entities WHERE fingerprint = ?",
                (listing.fingerprint(),),
            ).fetchone()
            if entity:
                entity_id = int(entity["id"])
                previous_best = self.connection.execute(
                    """
                    SELECT MIN(price) AS price
                    FROM offers
                    WHERE entity_id = ? AND price > 0
                    """,
                    (entity_id,),
                ).fetchone()
                previous_price: Optional[int] = (
                    int(previous_best["price"])
                    if previous_best and previous_best["price"] is not None
                    else None
                )
                if (
                    listing.price > 0
                    and previous_price is not None
                    and listing.price < previous_price
                ):
                    event_kind = "better_offer"
                else:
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
                if cursor.lastrowid is None:
                    raise RuntimeError("SQLite did not return an entity id")
                entity_id = int(cursor.lastrowid)
                event_kind = "new"
                previous_price = None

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
            result = SaveResult(
                entity_id=entity_id,
                event_kind=event_kind,
                old_price=previous_price,
            )
            self._record_event(result, listing, now)
            return result

    def _record_event(self, result: SaveResult, listing: Listing, now: str) -> None:
        if result.event_kind == "unchanged":
            return
        if result.event_kind in ("price_drop", "better_offer"):
            event_key = "{}:{}:{}:{}".format(
                result.event_kind,
                listing.source,
                listing.external_id,
                listing.price,
            )
            self.connection.execute(
                """
                INSERT OR IGNORE INTO events(
                    event_key, entity_id, event_kind, source, external_id,
                    listing_json, old_price, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_key,
                    result.entity_id,
                    result.event_kind,
                    listing.source,
                    listing.external_id,
                    listing.to_json(),
                    result.old_price,
                    now,
                    now,
                ),
            )
            return

        event_key = "entity:{}".format(result.entity_id)
        self.connection.execute(
            """
            INSERT INTO events(
                event_key, entity_id, event_kind, source, external_id,
                listing_json, old_price, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_key) DO UPDATE SET
                event_kind = excluded.event_kind,
                source = excluded.source,
                external_id = excluded.external_id,
                listing_json = excluded.listing_json,
                old_price = excluded.old_price,
                updated_at = excluded.updated_at
            """,
            (
                event_key,
                result.entity_id,
                result.event_kind,
                listing.source,
                listing.external_id,
                listing.to_json(),
                result.old_price,
                now,
                now,
            ),
        )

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

    def entity_was_notified(self, entity_id: int, profile_id: str) -> bool:
        row = self.connection.execute(
            """
            SELECT 1 FROM notifications
            WHERE entity_id = ? AND profile_id = ?
            LIMIT 1
            """,
            (entity_id, profile_id),
        ).fetchone()
        return row is not None

    def pending_events(self, profile_id: str) -> Sequence[PendingEvent]:
        rows = self.connection.execute(
            """
            SELECT
                e.event_key,
                e.entity_id,
                e.event_kind,
                e.listing_json,
                e.old_price,
                e.created_at,
                e.updated_at
            FROM events e
            LEFT JOIN notifications n
                ON n.event_key = e.event_key AND n.profile_id = ?
            WHERE n.event_key IS NULL
            ORDER BY e.updated_at ASC
            """,
            (profile_id,),
        ).fetchall()
        return tuple(
            PendingEvent(
                event_key=str(row["event_key"]),
                entity_id=int(row["entity_id"]),
                event_kind=str(row["event_kind"]),
                listing=Listing.from_json(str(row["listing_json"])),
                old_price=(
                    int(row["old_price"]) if row["old_price"] is not None else None
                ),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        )

    def mark_notified(self, event_key: str, profile_id: str, entity_id: int) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT OR IGNORE INTO notifications(
                    event_key, profile_id, entity_id, sent_at
                ) VALUES (?, ?, ?, ?)
                """,
                (event_key, profile_id, entity_id, _now_text()),
            )

    def mark_entity_events_notified(self, profile_id: str, entity_id: int) -> None:
        now = _now_text()
        with self.connection:
            self.connection.execute(
                """
                INSERT OR IGNORE INTO notifications(
                    event_key, profile_id, entity_id, sent_at
                )
                SELECT event_key, ?, entity_id, ?
                FROM events
                WHERE entity_id = ?
                """,
                (profile_id, now, entity_id),
            )

    def record_run(
        self,
        started_at: str,
        finished_at: str,
        status: str,
        stats: Mapping[str, Any],
        error: str = "",
    ) -> None:
        if status not in ("success", "degraded", "failed"):
            raise ValueError("Unsupported run status '{}'".format(status))
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO run_history(
                    started_at, finished_at, status, stats_json, error
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    finished_at,
                    status,
                    json.dumps(dict(stats), ensure_ascii=False, sort_keys=True),
                    error[:2000],
                ),
            )

    def latest_run(self) -> Optional[RunRecord]:
        row = self.connection.execute(
            """
            SELECT id, started_at, finished_at, status, stats_json, error
            FROM run_history
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return None
        stats = json.loads(str(row["stats_json"]))
        return RunRecord(
            id=int(row["id"]),
            started_at=str(row["started_at"]),
            finished_at=str(row["finished_at"]),
            status=str(row["status"]),
            stats=stats if isinstance(stats, dict) else {},
            error=str(row["error"]),
        )

    def operational_metrics(self, profile_ids: Sequence[str]) -> Dict[str, int]:
        rows = self.connection.execute(
            """
            SELECT 'entities' AS name, COUNT(*) AS count FROM entities
            UNION ALL
            SELECT 'offers', COUNT(*) FROM offers
            UNION ALL
            SELECT 'events', COUNT(*) FROM events
            UNION ALL
            SELECT 'notifications', COUNT(*) FROM notifications
            UNION ALL
            SELECT 'run_history', COUNT(*) FROM run_history
            """
        ).fetchall()
        metrics = {str(row["name"]): int(row["count"]) for row in rows}
        cursor_row = self.connection.execute(
            "SELECT COUNT(*) AS count FROM source_state"
        ).fetchone()
        metrics["source_cursors"] = int(cursor_row["count"])
        metrics["pending_notifications"] = sum(
            self._pending_event_count(profile_id) for profile_id in profile_ids
        )
        return metrics

    def _pending_event_count(self, profile_id: str) -> int:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS count
            FROM events e
            LEFT JOIN notifications n
                ON n.event_key = e.event_key AND n.profile_id = ?
            WHERE n.event_key IS NULL
            """,
            (profile_id,),
        ).fetchone()
        return int(row["count"])

    def quick_check(self) -> str:
        row = self.connection.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row is not None else "no result"

    def close(self) -> None:
        self.connection.close()


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()
