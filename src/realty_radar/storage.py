from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence

from realty_radar.database import DatabaseConnection
from realty_radar.models import (
    Listing,
    SearchProfile,
)
from realty_radar.profiles import profile_from_json, profile_to_json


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


@dataclass(frozen=True)
class FeedbackRecord:
    profile_id: str
    entity_id: int
    action: str
    listing: Listing
    updated_at: str


@dataclass(frozen=True)
class RankingModelRecord:
    profile_id: str
    sample_count: int
    weights: Mapping[str, float]
    updated_at: str


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    payload: Mapping[str, Any]
    attempts: int


@dataclass(frozen=True)
class DashboardListing:
    entity_id: int
    listing: Listing
    feedback_action: str
    updated_at: str


class Storage:
    def __init__(
        self,
        path: Optional[Path] = None,
        database_url: str = "",
    ):
        self.connection = DatabaseConnection(path, database_url)
        self._initialize()

    def _initialize(self) -> None:
        if self.connection.dialect == "sqlite":
            prefix = """
            PRAGMA journal_mode = WAL;
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS entities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
            """
            entity_id = "INTEGER"
            auto_id = "INTEGER PRIMARY KEY AUTOINCREMENT"
        else:
            prefix = """
            CREATE TABLE IF NOT EXISTS entities (
                id BIGSERIAL PRIMARY KEY,
            """
            entity_id = "BIGINT"
            auto_id = "BIGSERIAL PRIMARY KEY"
        self.connection.executescript(
            prefix
            + """
                fingerprint TEXT NOT NULL UNIQUE,
                representative_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS offers (
                id {auto_id},
                entity_id {entity_id} NOT NULL REFERENCES entities(id),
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
                entity_id {entity_id} NOT NULL REFERENCES entities(id),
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
                entity_id {entity_id} NOT NULL REFERENCES entities(id),
                sent_at TEXT NOT NULL,
                PRIMARY KEY(event_key, profile_id)
            );

            CREATE TABLE IF NOT EXISTS run_history (
                id {auto_id},
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                status TEXT NOT NULL,
                stats_json TEXT NOT NULL,
                error TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_run_history_finished
                ON run_history(finished_at DESC);

            CREATE TABLE IF NOT EXISTS geocode_cache (
                address_key TEXT PRIMARY KEY,
                result_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS profile_overrides (
                profile_id TEXT PRIMARY KEY,
                profile_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS feedback (
                profile_id TEXT NOT NULL,
                entity_id {entity_id} NOT NULL REFERENCES entities(id),
                action TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(profile_id, entity_id)
            );

            CREATE INDEX IF NOT EXISTS idx_feedback_profile
                ON feedback(profile_id, updated_at DESC);

            CREATE TABLE IF NOT EXISTS ranking_models (
                profile_id TEXT PRIMARY KEY,
                sample_count INTEGER NOT NULL,
                weights_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id {auto_id},
                kind TEXT NOT NULL,
                dedupe_key TEXT,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                available_at TEXT NOT NULL,
                lease_until TEXT,
                worker_id TEXT,
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_available
                ON jobs(status, available_at, id);

            CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_active_dedupe
                ON jobs(kind, dedupe_key)
                WHERE dedupe_key IS NOT NULL
                  AND status IN ('queued', 'leased');
            """.format(auto_id=auto_id, entity_id=entity_id)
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
                    RETURNING id
                    """,
                    (listing.fingerprint(), listing.to_json(), now, now),
                )
                inserted = cursor.fetchone()
                if inserted is None:
                    raise RuntimeError("Database did not return an entity id")
                entity_id = int(inserted["id"])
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
                INSERT INTO events(
                    event_key, entity_id, event_kind, source, external_id,
                    listing_json, old_price, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_key) DO NOTHING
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
                INSERT INTO notifications(
                    event_key, profile_id, entity_id, sent_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(event_key, profile_id) DO NOTHING
                """,
                (event_key, profile_id, entity_id, _now_text()),
            )

    def mark_entity_events_notified(self, profile_id: str, entity_id: int) -> None:
        now = _now_text()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO notifications(
                    event_key, profile_id, entity_id, sent_at
                )
                SELECT event_key, ?, entity_id, ?
                FROM events
                WHERE entity_id = ?
                ON CONFLICT(event_key, profile_id) DO NOTHING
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
            UNION ALL
            SELECT 'feedback', COUNT(*) FROM feedback
            UNION ALL
            SELECT 'queued_jobs', COUNT(*) FROM jobs WHERE status = 'queued'
            UNION ALL
            SELECT 'leased_jobs', COUNT(*) FROM jobs WHERE status = 'leased'
            UNION ALL
            SELECT 'failed_jobs', COUNT(*) FROM jobs WHERE status = 'failed'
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

    def get_geocode_cache(self, address_key: str) -> Optional[Mapping[str, Any]]:
        row = self.connection.execute(
            "SELECT result_json FROM geocode_cache WHERE address_key = ?",
            (address_key,),
        ).fetchone()
        if row is None:
            return None
        value = json.loads(str(row["result_json"]))
        return value if isinstance(value, dict) else None

    def set_geocode_cache(self, address_key: str, result: Mapping[str, Any]) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO geocode_cache(address_key, result_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(address_key) DO UPDATE SET
                    result_json = excluded.result_json,
                    updated_at = excluded.updated_at
                """,
                (
                    address_key,
                    json.dumps(dict(result), ensure_ascii=False, sort_keys=True),
                    _now_text(),
                ),
            )

    def save_profile(self, profile: SearchProfile) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO profile_overrides(profile_id, profile_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (profile.id, profile_to_json(profile), _now_text()),
            )

    def delete_profile_override(self, profile_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM profile_overrides WHERE profile_id = ?",
                (profile_id,),
            )

    def effective_profiles(
        self, configured: Sequence[SearchProfile]
    ) -> Sequence[SearchProfile]:
        rows = self.connection.execute(
            "SELECT profile_json FROM profile_overrides ORDER BY profile_id"
        ).fetchall()
        overrides = {
            profile.id: profile
            for profile in (profile_from_json(str(row["profile_json"])) for row in rows)
        }
        result = []
        configured_ids = set()
        for profile in configured:
            configured_ids.add(profile.id)
            result.append(overrides.get(profile.id, profile))
        result.extend(
            profile
            for profile_id, profile in overrides.items()
            if profile_id not in configured_ids
        )
        return tuple(result)

    def record_feedback(
        self,
        profile_id: str,
        entity_id: int,
        action: str,
    ) -> None:
        if action not in ("like", "dislike", "hide", "seen"):
            raise ValueError("Unsupported feedback action '{}'".format(action))
        entity = self.connection.execute(
            "SELECT 1 FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        if entity is None:
            raise ValueError("Unknown entity {}".format(entity_id))
        now = _now_text()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO feedback(
                    profile_id, entity_id, action, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, entity_id) DO UPDATE SET
                    action = excluded.action,
                    updated_at = excluded.updated_at
                """,
                (profile_id, entity_id, action, now, now),
            )

    def feedback_records(self, profile_id: str) -> Sequence[FeedbackRecord]:
        rows = self.connection.execute(
            """
            SELECT
                f.profile_id,
                f.entity_id,
                f.action,
                f.updated_at,
                e.representative_json
            FROM feedback f
            JOIN entities e ON e.id = f.entity_id
            WHERE f.profile_id = ?
            ORDER BY f.updated_at ASC
            """,
            (profile_id,),
        ).fetchall()
        return tuple(
            FeedbackRecord(
                profile_id=str(row["profile_id"]),
                entity_id=int(row["entity_id"]),
                action=str(row["action"]),
                listing=Listing.from_json(str(row["representative_json"])),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        )

    def recent_listings(
        self,
        profile_id: str,
        limit: int = 50,
    ) -> Sequence[DashboardListing]:
        rows = self.connection.execute(
            """
            SELECT
                e.id,
                e.representative_json,
                e.updated_at,
                COALESCE(f.action, '') AS feedback_action
            FROM entities e
            LEFT JOIN feedback f
                ON f.entity_id = e.id AND f.profile_id = ?
            ORDER BY e.updated_at DESC
            LIMIT ?
            """,
            (profile_id, max(1, min(200, limit))),
        ).fetchall()
        return tuple(
            DashboardListing(
                entity_id=int(row["id"]),
                listing=Listing.from_json(str(row["representative_json"])),
                feedback_action=str(row["feedback_action"]),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        )

    def save_ranking_model(
        self,
        profile_id: str,
        sample_count: int,
        weights: Mapping[str, float],
    ) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO ranking_models(
                    profile_id, sample_count, weights_json, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    sample_count = excluded.sample_count,
                    weights_json = excluded.weights_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile_id,
                    sample_count,
                    json.dumps(dict(weights), sort_keys=True),
                    _now_text(),
                ),
            )

    def get_ranking_model(self, profile_id: str) -> Optional[RankingModelRecord]:
        row = self.connection.execute(
            """
            SELECT profile_id, sample_count, weights_json, updated_at
            FROM ranking_models
            WHERE profile_id = ?
            """,
            (profile_id,),
        ).fetchone()
        if row is None:
            return None
        raw_weights = json.loads(str(row["weights_json"]))
        return RankingModelRecord(
            profile_id=str(row["profile_id"]),
            sample_count=int(row["sample_count"]),
            weights={
                str(key): float(value)
                for key, value in (
                    raw_weights.items() if isinstance(raw_weights, dict) else ()
                )
            },
            updated_at=str(row["updated_at"]),
        )

    def enqueue_job(
        self,
        kind: str,
        payload: Mapping[str, Any],
        available_at: Optional[str] = None,
        dedupe_key: str = "",
    ) -> Optional[int]:
        now = _now_text()
        cursor = self.connection.execute(
            """
            INSERT INTO jobs(
                kind, dedupe_key, payload_json, status, attempts, available_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'queued', 0, ?, ?, ?)
            ON CONFLICT DO NOTHING
            RETURNING id
            """,
            (
                kind,
                dedupe_key or None,
                json.dumps(dict(payload), ensure_ascii=False, sort_keys=True),
                available_at or now,
                now,
                now,
            ),
        )
        row = cursor.fetchone()
        self.connection.commit()
        if row is None:
            return None
        return int(row["id"])

    def claim_job(
        self,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> Optional[Job]:
        now = _now_text()
        lease_until = (
            datetime.now(timezone.utc) + timedelta(seconds=max(1, lease_seconds))
        ).isoformat()
        with self.connection:
            self.connection.execute(
                """
                UPDATE jobs
                SET status = 'queued', worker_id = NULL, lease_until = NULL,
                    updated_at = ?
                WHERE status = 'leased' AND lease_until <= ?
                """,
                (now, now),
            )
            if self.connection.dialect == "postgresql":
                row = self.connection.execute(
                    """
                    SELECT id, kind, payload_json, attempts
                    FROM jobs
                    WHERE status = 'queued' AND available_at <= ?
                    ORDER BY available_at ASC, id ASC
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                    """,
                    (now,),
                ).fetchone()
            else:
                row = self.connection.execute(
                    """
                    SELECT id, kind, payload_json, attempts
                    FROM jobs
                    WHERE status = 'queued' AND available_at <= ?
                    ORDER BY available_at ASC, id ASC
                    LIMIT 1
                    """,
                    (now,),
                ).fetchone()
            if row is None:
                return None
            updated = self.connection.execute(
                """
                UPDATE jobs
                SET status = 'leased', attempts = attempts + 1,
                    worker_id = ?, lease_until = ?, updated_at = ?
                WHERE id = ? AND status = 'queued'
                """,
                (worker_id, lease_until, now, row["id"]),
            )
            if updated.rowcount != 1:
                return None
            payload = json.loads(str(row["payload_json"]))
            return Job(
                id=int(row["id"]),
                kind=str(row["kind"]),
                payload=payload if isinstance(payload, dict) else {},
                attempts=int(row["attempts"]) + 1,
            )

    def complete_job(self, job_id: int, worker_id: str) -> None:
        with self.connection:
            updated = self.connection.execute(
                """
                UPDATE jobs
                SET status = 'completed', lease_until = NULL, updated_at = ?
                WHERE id = ? AND status = 'leased' AND worker_id = ?
                """,
                (_now_text(), job_id, worker_id),
            )
            if updated.rowcount != 1:
                raise ValueError("Job lease is not owned by '{}'".format(worker_id))

    def fail_job(
        self,
        job_id: int,
        worker_id: str,
        error: str,
        max_attempts: int = 5,
    ) -> None:
        row = self.connection.execute(
            "SELECT attempts FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Unknown job {}".format(job_id))
        attempts = int(row["attempts"])
        terminal = attempts >= max(1, max_attempts)
        delay = min(3600, 2 ** min(attempts, 10))
        available_at = (
            datetime.now(timezone.utc) + timedelta(seconds=delay)
        ).isoformat()
        with self.connection:
            updated = self.connection.execute(
                """
                UPDATE jobs
                SET status = ?, available_at = ?, lease_until = NULL,
                    worker_id = NULL, error = ?, updated_at = ?
                WHERE id = ? AND status = 'leased' AND worker_id = ?
                """,
                (
                    "failed" if terminal else "queued",
                    available_at,
                    error[:2000],
                    _now_text(),
                    job_id,
                    worker_id,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Job lease is not owned by '{}'".format(worker_id))

    def quick_check(self) -> str:
        if self.connection.dialect == "postgresql":
            row = self.connection.execute("SELECT 1 AS result").fetchone()
            return "ok" if row and int(row["result"]) == 1 else "no result"
        row = self.connection.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row is not None else "no result"

    def close(self) -> None:
        self.connection.close()


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()
