from __future__ import annotations

import unittest

from realty_radar.filters import apply_filters
from realty_radar.models import DealType, PropertyType, SearchFilters, SellerType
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

    def test_case_insensitive_location_and_keywords(self) -> None:
        filters = SearchFilters.from_mapping(
            {
                "cities": ["МОСКВА"],
                "districts": ["РАМЕНКИ"],
                "required_keywords": ["собственник", "квартира"],
            }
        )
        decision = apply_filters(make_listing(), filters)
        self.assertTrue(decision.accepted)

    def test_unknown_transit_is_rejected_when_limit_is_required(self) -> None:
        decision = apply_filters(
            make_listing(transit_minutes=None),
            self.filters,
        )
        self.assertFalse(decision.accepted)
        self.assertIn("transit", decision.reasons)

    def test_last_floor_rule_requires_known_total(self) -> None:
        filters = SearchFilters.from_mapping({"exclude_last_floor": True})
        self.assertFalse(
            apply_filters(make_listing(floor=17, floors_total=17), filters).accepted
        )
        self.assertTrue(
            apply_filters(make_listing(floor=17, floors_total=None), filters).accepted
        )

    def test_remaining_filter_dimensions_report_reasons(self) -> None:
        filters = SearchFilters.from_mapping(
            {
                "cities": ["Казань"],
                "districts": ["Центр"],
                "excluded_districts": ["Раменки"],
                "property_types": ["house"],
                "price_min": 22_000_000,
                "area_max": 55,
                "year_max": 2010,
                "exclude_last_floor": True,
                "seller_types": ["developer"],
                "required_keywords": ["новостройка"],
            }
        )
        listing = make_listing(
            floor=17,
            floors_total=17,
            property_type=PropertyType.FLAT,
            seller_type=SellerType.OWNER,
        )
        reasons = set(apply_filters(listing, filters).reasons)
        self.assertTrue(
            {
                "city",
                "district",
                "excluded_district",
                "property_type",
                "price_min",
                "area_max",
                "year_max",
                "last_floor",
                "seller_type",
                "required_keywords",
            }.issubset(reasons)
        )


if __name__ == "__main__":
    unittest.main()
