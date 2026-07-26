from __future__ import annotations

import unittest

from realty_radar.filters import apply_filters
from realty_radar.models import DealType, SearchFilters
from tests.helpers import make_listing


class FilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.filters = SearchFilters.from_mapping(
            {
                "cities": ["Москва"],
                "price_max": 25_000_000,
                "rooms": [2, 3],
                "area_min": 50,
                "year_min": 2000,
                "max_transit_minutes": 20,
                "exclude_first_floor": True,
                "excluded_keywords": ["доля", "апартаменты"],
            }
        )

    def test_accepts_matching_listing(self) -> None:
        decision = apply_filters(make_listing(), self.filters)
        self.assertTrue(decision.accepted)
        self.assertEqual((), decision.reasons)

    def test_returns_all_rejection_reasons(self) -> None:
        listing = make_listing(
            price=30_000_000,
            area=40,
            floor=1,
            description="Продается доля",
        )
        decision = apply_filters(listing, self.filters)
        self.assertFalse(decision.accepted)
        self.assertEqual(
            {"price_max", "area_min", "first_floor", "excluded_keywords"},
            set(decision.reasons),
        )

    def test_rejects_rent_even_when_other_fields_match(self) -> None:
        decision = apply_filters(
            make_listing(deal_type=DealType.RENT),
            self.filters,
        )
        self.assertFalse(decision.accepted)
        self.assertIn("deal_type", decision.reasons)


if __name__ == "__main__":
    unittest.main()
