from __future__ import annotations

import random
import unittest

from realty_radar.filters import apply_filters
from realty_radar.models import Listing, RankingConfig, SearchFilters
from realty_radar.ranking import rank_listing


class CornerCaseTests(unittest.TestCase):
    def test_randomized_malformed_input_never_breaks_core(self) -> None:
        randomizer = random.Random(42)
        odd_values = [
            None,
            "",
            "unknown",
            -1,
            0,
            1,
            10**15,
            float("nan"),
            float("inf"),
        ]
        filters = SearchFilters.from_mapping({"price_max": 30_000_000})
        ranking = RankingConfig.from_mapping({})
        for index in range(500):
            listing = Listing.from_mapping(
                {
                    "id": index,
                    "title": "Объект {}".format(index),
                    "price": randomizer.choice(odd_values),
                    "area": randomizer.choice(odd_values),
                    "rooms": randomizer.choice(odd_values),
                    "floor": randomizer.choice(odd_values),
                    "published_at": randomizer.choice(
                        [None, "bad", "2026-07-26T00:00:00Z", 0]
                    ),
                    "photos": randomizer.choice([None, "x", [], ["https://x"]]),
                },
                source="fuzz",
                default_city="Москва",
            )
            apply_filters(listing, filters)
            score = rank_listing(listing, ranking, filters)
            self.assertGreaterEqual(score.total, 0)
            self.assertLessEqual(score.total, 100)
            self.assertTrue(
                all(0 <= component <= 100 for component in score.components.values())
            )


if __name__ == "__main__":
    unittest.main()
