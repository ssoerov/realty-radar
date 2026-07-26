from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from realty_radar.models import RankingConfig, SearchFilters, SearchProfile
from realty_radar.personalization import PersonalizedRanker
from realty_radar.storage import Storage
from realty_radar.worker import JobWorker
from tests.helpers import make_listing


class FakeGeocoding:
    def enrich(self, listing):
        return replace(listing, latitude=55.7, longitude=37.5, transit_minutes=7)


class WorkerTests(unittest.TestCase):
    def test_processes_geocoding_job(self) -> None:
        listing = make_listing(latitude=None, longitude=None, transit_minutes=None)
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            storage.enqueue_job(
                "geocode_listing",
                {"listing_json": listing.to_json()},
            )
            worker = JobWorker(
                storage,
                "worker",
                profiles_provider=lambda: (),
                geocoding=FakeGeocoding(),
            )
            self.assertTrue(worker.process_once())
            stored = storage.recent_listings("p")[0].listing
            self.assertEqual(55.7, stored.latitude)
            self.assertEqual(7, stored.transit_minutes)
            self.assertFalse(worker.process_once())
            storage.close()

    def test_trains_reranker_job_and_retries_unknown_kind(self) -> None:
        profile = SearchProfile(
            id="p",
            name="P",
            filters=SearchFilters.from_mapping({}),
            ranking=RankingConfig.from_mapping({}),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            for index in range(4):
                result = storage.save_listing(
                    make_listing(
                        external_id=str(index),
                        address="Очередь, {}".format(index),
                        price=18_000_000 + index * 2_000_000,
                    )
                )
                storage.record_feedback(
                    "p", result.entity_id, "like" if index < 2 else "dislike"
                )
            storage.enqueue_job("train_reranker", {"profile_id": "p"})
            ranker = PersonalizedRanker(storage, min_samples=4)
            worker = JobWorker(
                storage,
                "worker",
                profiles_provider=lambda: (profile,),
                personalized_ranker=ranker,
            )
            self.assertTrue(worker.process_once())
            self.assertIsNotNone(storage.get_ranking_model("p"))

            storage.enqueue_job("unknown", {})
            with self.assertLogs("realty_radar.worker", level="ERROR"):
                self.assertTrue(worker.process_once())
            metrics = storage.operational_metrics(["p"])
            self.assertEqual(1, metrics["queued_jobs"])
            storage.close()


if __name__ == "__main__":
    unittest.main()
