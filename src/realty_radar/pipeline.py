from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Dict, Sequence, Tuple

from realty_radar.filters import apply_filters
from realty_radar.models import RankedListing, SearchProfile
from realty_radar.notifiers.base import Notifier
from realty_radar.ranking import rank_listing
from realty_radar.sources.base import ListingSource
from realty_radar.storage import PendingEvent, Storage

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PipelineStats:
    fetched: int
    stored: int
    new_entities: int
    duplicates: int
    price_drops: int
    better_offers: int
    matched: int
    notified: int
    source_errors: int
    notification_errors: int
    filtered_reasons: Dict[str, int]


class Pipeline:
    def __init__(
        self,
        storage: Storage,
        sources: Sequence[ListingSource],
        profiles: Sequence[SearchProfile],
        notifier: Notifier,
        digest_limit: int = 10,
    ):
        self.storage = storage
        self.sources = sources
        self.profiles = [profile for profile in profiles if profile.enabled]
        self.notifier = notifier
        self.digest_limit = digest_limit

    def run_once(self) -> PipelineStats:
        started_at = datetime.now(timezone.utc).isoformat()
        try:
            stats = self._run_once_impl()
        except Exception as exc:
            self.storage.record_run(
                started_at=started_at,
                finished_at=datetime.now(timezone.utc).isoformat(),
                status="failed",
                stats={},
                error="{}: {}".format(type(exc).__name__, exc),
            )
            raise
        self.storage.record_run(
            started_at=started_at,
            finished_at=datetime.now(timezone.utc).isoformat(),
            status=(
                "degraded"
                if stats.source_errors or stats.notification_errors
                else "success"
            ),
            stats=asdict(stats),
        )
        return stats

    def _run_once_impl(self) -> PipelineStats:
        counters: Counter = Counter()
        filtered: Counter = Counter()

        for source in self.sources:
            try:
                cursor = self.storage.get_cursor(source.source_id)
                batch = source.fetch(cursor)
            except Exception:
                counters["source_errors"] += 1
                LOGGER.exception("Source '%s' failed", source.source_id)
                continue

            counters["fetched"] += len(batch.listings)
            for listing in batch.listings:
                result = self.storage.save_listing(listing)
                counters["stored"] += 1
                counters[result.event_kind] += 1
            self.storage.set_cursor(source.source_id, batch.cursor)

        for profile in self.profiles:
            selected: Dict[int, Tuple[PendingEvent, RankedListing]] = {}
            for event in self.storage.pending_events(profile.id):
                is_price_event = event.event_kind in (
                    "price_drop",
                    "better_offer",
                )
                if not is_price_event and self.storage.entity_was_notified(
                    event.entity_id, profile.id
                ):
                    continue
                decision = apply_filters(event.listing, profile.filters)
                if not decision.accepted:
                    filtered.update(decision.reasons)
                    continue
                ranked_event = RankedListing(
                    entity_id=event.entity_id,
                    listing=event.listing,
                    score=rank_listing(event.listing, profile.ranking, profile.filters),
                    event_kind=event.event_kind,
                    old_price=event.old_price,
                )
                existing = selected.get(event.entity_id)
                if existing is None or _prefer_event(event, existing[0]):
                    selected[event.entity_id] = (event, ranked_event)

            counters["matched"] += len(selected)
            ranked = sorted(
                selected.values(),
                key=lambda pair: pair[1].score.total,
                reverse=True,
            )[: self.digest_limit]
            if not ranked:
                continue
            try:
                delivered = self.notifier.send_digest(
                    profile, [item for _, item in ranked]
                )
            except Exception:
                delivered = False
                LOGGER.exception("Notifier raised for profile '%s'", profile.id)
            if not delivered:
                counters["notification_errors"] += 1
                LOGGER.error("Notifier failed for profile '%s'", profile.id)
                continue
            for _, item in ranked:
                self.storage.mark_entity_events_notified(profile.id, item.entity_id)
                counters["notified"] += 1

        return PipelineStats(
            fetched=counters["fetched"],
            stored=counters["stored"],
            new_entities=counters["new"],
            duplicates=counters["duplicate"],
            price_drops=counters["price_drop"],
            better_offers=counters["better_offer"],
            matched=counters["matched"],
            notified=counters["notified"],
            source_errors=counters["source_errors"],
            notification_errors=counters["notification_errors"],
            filtered_reasons=dict(filtered),
        )


def _prefer_event(candidate: PendingEvent, existing: PendingEvent) -> bool:
    candidate_is_price = candidate.event_kind in ("price_drop", "better_offer")
    existing_is_price = existing.event_kind in ("price_drop", "better_offer")
    if candidate_is_price != existing_is_price:
        return candidate_is_price
    return candidate.updated_at >= existing.updated_at
