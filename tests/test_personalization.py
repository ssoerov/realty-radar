from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from realty_radar.models import RankingConfig, SearchFilters, SearchProfile
from realty_radar.personalization import PersonalizedRanker
from realty_radar.ranking import rank_listing
from realty_radar.storage import Storage
from tests.helpers import make_listing


class PersonalizationTests(unittest.TestCase):
    def test_trains_and_blends_feedback_model(self) -> None:
        profile = SearchProfile(
            id="p",
            name="Personal",
            filters=SearchFilters.from_mapping({}),
            ranking=RankingConfig.from_mapping({}),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            for index in range(6):
                listing = make_listing(
                    external_id=str(index),
                    address="Тестовая, {}".format(index),
                    price=16_000_000 + index * 2_000_000,
                    area=80 - index * 5,
                    transit_minutes=5 + index * 4,
                )
                result = storage.save_listing(listing)
                storage.record_feedback(
                    "p",
                    result.entity_id,
                    "like" if index < 3 else "dislike",
                )
            ranker = PersonalizedRanker(
                storage,
                min_samples=4,
                max_blend=0.5,
                epochs=300,
            )
            model = ranker.train(profile)
            candidate = make_listing(price=17_000_000, area=78, transit_minutes=6)
            base = rank_listing(candidate, profile.ranking, profile.filters)
            personalized = ranker.rerank("p", base)
            storage.close()
        self.assertIsNotNone(model)
        assert model is not None
        self.assertEqual(6, model.sample_count)
        self.assertIn("personalization", personalized.components)
        self.assertNotEqual(base.total, personalized.total)
        self.assertIn("персонализация", personalized.explanation[-1])

    def test_cold_start_requires_both_labels_and_minimum_samples(self) -> None:
        profile = SearchProfile(
            id="p",
            name="Cold",
            filters=SearchFilters.from_mapping({}),
            ranking=RankingConfig.from_mapping({}),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            result = storage.save_listing(make_listing())
            storage.record_feedback("p", result.entity_id, "like")
            ranker = PersonalizedRanker(storage, min_samples=2)
            self.assertIsNone(ranker.train(profile))
            base = rank_listing(make_listing(), profile.ranking, profile.filters)
            self.assertEqual(base, ranker.rerank("p", base))
            storage.close()


if __name__ == "__main__":
    unittest.main()
