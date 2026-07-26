from __future__ import annotations

import unittest
from datetime import datetime, timezone

from realty_radar.models import RankingConfig, SearchFilters
from realty_radar.ranking import rank_listing
from tests.helpers import make_listing


class RankingTests(unittest.TestCase):
    def test_preferred_fresh_listing_scores_higher(self) -> None:
        config = RankingConfig.from_mapping(
            {
                "price": 0.3,
                "area": 0.1,
                "location": 0.25,
                "transit": 0.15,
                "freshness": 0.1,
                "price_per_sqm": 0.1,
                "preferred_districts": ["Раменки", "Хамовники"],
                "target_price": 22_000_000,
                "target_area": 60,
                "target_price_per_sqm": 400_000,
            }
        )
        filters = SearchFilters.from_mapping(
            {"price_max": 25_000_000, "max_transit_minutes": 20}
        )
        now = datetime(2026, 7, 26, 6, 0, tzinfo=timezone.utc)
        strong = rank_listing(make_listing(), config, filters, now=now)
        weak = rank_listing(
            make_listing(
                district="Другой",
                price=24_900_000,
                transit_minutes=20,
                published_at=datetime(2026, 7, 22, tzinfo=timezone.utc),
            ),
            config,
            filters,
            now=now,
        )
        self.assertGreater(strong.total, weak.total)
        self.assertGreaterEqual(strong.total, 70)
        self.assertIn("location", strong.components)


if __name__ == "__main__":
    unittest.main()

