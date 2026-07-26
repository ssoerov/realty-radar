from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import DefaultDict, Dict, List, Sequence, Tuple

from realty_radar.filters import apply_filters
from realty_radar.models import RankedListing, SearchProfile
from realty_radar.notifiers.base import Notifier
from realty_radar.ranking import rank_listing
from realty_radar.sources.base import ListingSource
from realty_radar.storage import Storage


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PipelineStats:
    fetched: int
    stored: int
    new_entities: int
    duplicates: int
    price_drops: int
    matched: int
    notified: int
    source_errors: int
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
        counters: Counter = Counter()
        filtered: Counter = Counter()
        candidates: DefaultDict[
            str, List[Tuple[str, RankedListing]]
        ] = defaultdict(list)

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
                if not result.is_alert_candidate:
                    continue

                event_key = _event_key(
                    result.event_kind,
                    result.entity_id,
                    listing.source,
                    listing.external_id,
                    listing.price,
                )
                for profile in self.profiles:
                    decision = apply_filters(listing, profile.filters)
                    if not decision.accepted:
                        filtered.update(decision.reasons)
                        continue
                    if self.storage.notification_exists(event_key, profile.id):
                        continue
                    score = rank_listing(listing, profile.ranking, profile.filters)
                    candidates[profile.id].append(
                        (
                            event_key,
                            RankedListing(
                                entity_id=result.entity_id,
                                listing=listing,
                                score=score,
                                event_kind=result.event_kind,
                                old_price=result.old_price,
                            ),
                        )
                    )
                    counters["matched"] += 1
            self.storage.set_cursor(source.source_id, batch.cursor)

        for profile in self.profiles:
            ranked = sorted(
                candidates.get(profile.id, []),
                key=lambda pair: pair[1].score.total,
                reverse=True,
            )[: self.digest_limit]
            if not ranked:
                continue
            delivered = self.notifier.send_digest(
                profile, [item for _, item in ranked]
            )
            if not delivered:
                LOGGER.error("Notifier failed for profile '%s'", profile.id)
                continue
            for event_key, item in ranked:
                self.storage.mark_notified(event_key, profile.id, item.entity_id)
                counters["notified"] += 1

        return PipelineStats(
            fetched=counters["fetched"],
            stored=counters["stored"],
            new_entities=counters["new"],
            duplicates=counters["duplicate"],
            price_drops=counters["price_drop"],
            matched=counters["matched"],
            notified=counters["notified"],
            source_errors=counters["source_errors"],
            filtered_reasons=dict(filtered),
        )


def _event_key(
    event_kind: str,
    entity_id: int,
    source: str,
    external_id: str,
    price: int,
) -> str:
    if event_kind == "new":
        return "new:{}".format(entity_id)
    return "price_drop:{}:{}:{}".format(source, external_id, price)

