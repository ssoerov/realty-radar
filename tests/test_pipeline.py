from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import List, Optional, Sequence
from unittest.mock import patch

from realty_radar.models import (
    RankingConfig,
    SearchFilters,
    SearchProfile,
    SourceBatch,
)
from realty_radar.notifiers.base import Notifier
from realty_radar.pipeline import Pipeline
from realty_radar.sources.base import ListingSource
from realty_radar.storage import Storage
from tests.helpers import make_listing


class StaticSource(ListingSource):
    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        return SourceBatch(listings=(make_listing(),))


class SequenceSource(ListingSource):
    def __init__(self, source_id: str, batches: Sequence[Sequence[object]]):
        super().__init__(source_id)
        self.batches = list(batches)
        self.calls = 0

    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        index = min(self.calls, len(self.batches) - 1)
        self.calls += 1
        return SourceBatch(
            listings=tuple(self.batches[index]),
            cursor=str(self.calls),
        )


class FailingSource(ListingSource):
    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        raise OSError("source unavailable")


class FakeGeocoding:
    def __init__(self, failure: bool = False):
        self.failure = failure

    def enrich(self, listing):
        if self.failure:
            raise RuntimeError("geocoder unavailable")
        from dataclasses import replace

        return replace(listing, transit_minutes=6, latitude=55.7, longitude=37.5)

    def enrich_cached(self, listing):
        return None


class CapturingNotifier(Notifier):
    def __init__(self, outcomes: Optional[Sequence[object]] = None) -> None:
        self.calls = []
        self.outcomes: List[object] = list(outcomes or [])

    def send_digest(self, profile: SearchProfile, listings: Sequence[object]) -> bool:
        self.calls.append((profile, listings))
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return bool(outcome)
        return True


class PipelineTests(unittest.TestCase):
    def test_notifies_new_listing_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            profile = SearchProfile(
                id="p1",
                name="Profile",
                filters=SearchFilters.from_mapping(
                    {
                        "cities": ["Москва"],
                        "price_max": 25_000_000,
                        "rooms": [2],
                        "area_min": 50,
                    }
                ),
                ranking=RankingConfig.from_mapping({}),
            )
            pipeline = Pipeline(
                storage=storage,
                sources=[StaticSource("test")],
                profiles=[profile],
                notifier=notifier,
            )
            first = pipeline.run_once()
            second = pipeline.run_once()
            storage.close()

        self.assertEqual(1, first.notified)
        self.assertEqual(0, second.notified)
        self.assertEqual(1, len(notifier.calls))

    def test_failed_notification_is_retried_on_unchanged_feed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier([False, True])
            pipeline = Pipeline(
                storage,
                [StaticSource("test")],
                [self._profile()],
                notifier,
            )
            with self.assertLogs("realty_radar.pipeline", level="ERROR"):
                failed = pipeline.run_once()
            failed_run = storage.latest_run()
            retried = pipeline.run_once()
            storage.close()
        self.assertEqual(0, failed.notified)
        self.assertEqual(1, retried.notified)
        self.assertEqual(2, len(notifier.calls))
        self.assertIsNotNone(failed_run)
        assert failed_run is not None
        self.assertEqual("degraded", failed_run.status)
        self.assertEqual(1, failed.notification_errors)

    def test_notifier_exception_is_retried(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier([RuntimeError("boom"), True])
            pipeline = Pipeline(
                storage,
                [StaticSource("test")],
                [self._profile()],
                notifier,
            )
            with self.assertLogs("realty_radar.pipeline", level="ERROR"):
                first = pipeline.run_once()
            second = pipeline.run_once()
            storage.close()
        self.assertEqual(0, first.notified)
        self.assertEqual(1, second.notified)

    def test_incomplete_listing_is_sent_after_becoming_eligible(self) -> None:
        source = SequenceSource(
            "test",
            [
                [make_listing(area=None)],
                [make_listing(area=60)],
            ],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            pipeline = Pipeline(storage, [source], [self._profile()], notifier)
            first = pipeline.run_once()
            second = pipeline.run_once()
            storage.close()
        self.assertEqual(0, first.notified)
        self.assertEqual(1, second.notified)
        self.assertEqual(60, notifier.calls[0][1][0].listing.area)

    def test_failed_price_drop_is_retried_with_old_price(self) -> None:
        source = SequenceSource(
            "test",
            [
                [make_listing(price=21_900_000)],
                [make_listing(price=20_900_000)],
                [make_listing(price=20_900_000)],
            ],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier([True, False, True])
            pipeline = Pipeline(storage, [source], [self._profile()], notifier)
            pipeline.run_once()
            with self.assertLogs("realty_radar.pipeline", level="ERROR"):
                failed = pipeline.run_once()
            retried = pipeline.run_once()
            storage.close()
        self.assertEqual(0, failed.notified)
        self.assertEqual(1, retried.notified)
        delivered = notifier.calls[-1][1][0]
        self.assertEqual("price_drop", delivered.event_kind)
        self.assertEqual(21_900_000, delivered.old_price)

    def test_source_failure_does_not_block_other_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            pipeline = Pipeline(
                storage,
                [FailingSource("bad"), StaticSource("test")],
                [self._profile()],
                CapturingNotifier(),
            )
            with self.assertLogs("realty_radar.pipeline", level="ERROR"):
                stats = pipeline.run_once()
            failed_cursor = storage.get_cursor("bad")
            latest = storage.latest_run()
            storage.close()
        self.assertEqual(1, stats.source_errors)
        self.assertEqual(1, stats.notified)
        self.assertIsNone(failed_cursor)
        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual("degraded", latest.status)

    def test_unexpected_cycle_failure_is_recorded_and_reraised(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            pipeline = Pipeline(
                storage,
                [StaticSource("test")],
                [self._profile()],
                CapturingNotifier(),
            )
            with (
                patch.object(
                    storage, "pending_events", side_effect=RuntimeError("broken outbox")
                ),
                self.assertRaisesRegex(RuntimeError, "broken outbox"),
            ):
                pipeline.run_once()
            latest = storage.latest_run()
            storage.close()
        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual("failed", latest.status)
        self.assertIn("RuntimeError", latest.error)

    def test_profiles_receive_independent_notifications(self) -> None:
        first_profile = self._profile()
        second_profile = SearchProfile(
            id="p2",
            name="Second",
            filters=first_profile.filters,
            ranking=first_profile.ranking,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            pipeline = Pipeline(
                storage,
                [StaticSource("test")],
                [first_profile, second_profile],
                notifier,
            )
            stats = pipeline.run_once()
            storage.close()
        self.assertEqual(2, stats.notified)
        self.assertEqual({"p1", "p2"}, {call[0].id for call in notifier.calls})

    def test_cheaper_duplicate_on_another_source_is_alerted(self) -> None:
        original = SequenceSource(
            "one",
            [
                [make_listing(source="one")],
                [make_listing(source="one")],
            ],
        )
        cheaper = SequenceSource(
            "two",
            [
                [],
                [
                    make_listing(
                        source="two",
                        external_id="B",
                        url="https://two/B",
                        price=20_000_000,
                    )
                ],
            ],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            pipeline = Pipeline(
                storage, [original, cheaper], [self._profile()], notifier
            )
            pipeline.run_once()
            second = pipeline.run_once()
            storage.close()
        self.assertEqual(1, second.better_offers)
        self.assertEqual(1, second.notified)
        self.assertEqual("better_offer", notifier.calls[-1][1][0].event_kind)

    def test_digest_limit_drains_backlog_without_duplicates(self) -> None:
        listings = [
            make_listing(
                external_id=str(index),
                address="Улица Тестовая, {}".format(index),
                price=20_000_000 + index,
            )
            for index in range(3)
        ]
        source = SequenceSource("test", [listings])
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            pipeline = Pipeline(
                storage,
                [source],
                [self._profile()],
                notifier,
                digest_limit=2,
            )
            first = pipeline.run_once()
            second = pipeline.run_once()
            third = pipeline.run_once()
            storage.close()
        self.assertEqual(2, first.notified)
        self.assertEqual(1, second.notified)
        self.assertEqual(0, third.notified)

    def test_multiple_price_drops_are_coalesced_to_latest(self) -> None:
        source = SequenceSource(
            "test",
            [
                [make_listing(price=22_000_000)],
                [
                    make_listing(price=21_000_000),
                    make_listing(price=20_000_000),
                ],
                [make_listing(price=20_000_000)],
            ],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            pipeline = Pipeline(storage, [source], [self._profile()], notifier)
            pipeline.run_once()
            second = pipeline.run_once()
            third = pipeline.run_once()
            storage.close()
        self.assertEqual(1, second.notified)
        self.assertEqual(20_000_000, notifier.calls[-1][1][0].listing.price)
        self.assertEqual(0, third.notified)

    def test_sync_geocoding_enriches_before_filtering(self) -> None:
        listing = make_listing(transit_minutes=None, latitude=None, longitude=None)
        source = SequenceSource("test", [[listing]])
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            pipeline = Pipeline(
                storage,
                [source],
                [self._profile()],
                notifier,
                geocoding=FakeGeocoding(),
            )
            stats = pipeline.run_once()
            storage.close()
        self.assertEqual(1, stats.notified)
        self.assertEqual(6, notifier.calls[0][1][0].listing.transit_minutes)

    def test_async_geocoding_is_deduplicated_in_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            pipeline = Pipeline(
                storage,
                [StaticSource("test")],
                [self._profile()],
                CapturingNotifier(),
                geocoding=FakeGeocoding(),
                async_geocoding=True,
            )
            first = pipeline.run_once()
            second = pipeline.run_once()
            metrics = storage.operational_metrics(["p1"])
            storage.close()
        self.assertEqual(1, first.jobs_enqueued)
        self.assertEqual(0, second.jobs_enqueued)
        self.assertEqual(1, metrics["queued_jobs"])

    def test_geocoding_failure_degrades_but_does_not_drop_listing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            pipeline = Pipeline(
                storage,
                [StaticSource("test")],
                [self._profile()],
                CapturingNotifier(),
                geocoding=FakeGeocoding(failure=True),
            )
            with self.assertLogs("realty_radar.pipeline", level="ERROR"):
                stats = pipeline.run_once()
            latest = storage.latest_run()
            storage.close()
        self.assertEqual(1, stats.enrichment_errors)
        self.assertEqual(1, stats.notified)
        assert latest is not None
        self.assertEqual("degraded", latest.status)

    def _profile(self) -> SearchProfile:
        return SearchProfile(
            id="p1",
            name="Profile",
            filters=SearchFilters.from_mapping(
                {
                    "cities": ["Москва"],
                    "price_max": 25_000_000,
                    "rooms": [2],
                    "area_min": 50,
                }
            ),
            ranking=RankingConfig.from_mapping({}),
        )


if __name__ == "__main__":
    unittest.main()
