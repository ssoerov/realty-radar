from __future__ import annotations

import unittest
from datetime import datetime, timezone

from realty_radar.models import Listing, parse_datetime
from tests.helpers import make_listing


class ModelTests(unittest.TestCase):
    def test_datetime_accepts_iso_z_epoch_and_naive(self) -> None:
        self.assertEqual(
            datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
            parse_datetime("2026-01-02T03:04:05Z"),
        )
        self.assertEqual(
            datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc),
            parse_datetime("1700000000"),
        )
        self.assertIsNotNone(parse_datetime("2026-01-02T03:04:05").tzinfo)

    def test_invalid_datetime_falls_back_without_crashing(self) -> None:
        before = datetime.now(timezone.utc)
        parsed = parse_datetime("not-a-date")
        after = datetime.now(timezone.utc)
        self.assertLessEqual(before, parsed)
        self.assertLessEqual(parsed, after)

    def test_malformed_optional_fields_are_tolerated(self) -> None:
        listing = Listing.from_mapping(
            {
                "title": "Неполное объявление",
                "price": "по запросу",
                "area": "unknown",
                "floor": float("nan"),
                "photos": "not-an-array",
                "attributes": "not-an-object",
            },
            source="broken-feed",
        )
        self.assertEqual(0, listing.price)
        self.assertIsNone(listing.area)
        self.assertIsNone(listing.floor)
        self.assertEqual((), listing.photos)
        self.assertEqual({}, listing.attributes)

    def test_unknown_source_enums_fall_back_safely(self) -> None:
        listing = Listing.from_mapping(
            {
                "title": "Неизвестные справочники",
                "property_type": "spaceship",
                "seller_type": "robot",
                "deal_type": "exchange",
            },
            source="feed",
        )
        self.assertEqual("flat", listing.property_type.value)
        self.assertEqual("unknown", listing.seller_type.value)
        self.assertEqual("unknown", listing.deal_type.value)

    def test_json_round_trip_preserves_domain_values(self) -> None:
        original = make_listing()
        restored = Listing.from_json(original.to_json())
        self.assertEqual(original, restored)

    def test_address_format_variants_deduplicate(self) -> None:
        plain = make_listing(address="Мичуринский проспект, 21")
        marked = make_listing(
            source="other",
            external_id="2",
            address="Мичуринский проспект, д. 21",
        )
        self.assertEqual(plain.fingerprint(), marked.fingerprint())

    def test_addressless_items_are_source_scoped(self) -> None:
        first = make_listing(address="", source="one", external_id="x")
        second = make_listing(address="", source="two", external_id="x")
        self.assertNotEqual(first.fingerprint(), second.fingerprint())

    def test_coordinates_enable_cross_source_deduplication(self) -> None:
        first = make_listing(
            address="",
            source="one",
            external_id="x",
            latitude=55.123456,
            longitude=37.123456,
        )
        second = make_listing(
            address="",
            source="two",
            external_id="y",
            latitude=55.123459,
            longitude=37.123459,
        )
        self.assertEqual(first.fingerprint(), second.fingerprint())


if __name__ == "__main__":
    unittest.main()
