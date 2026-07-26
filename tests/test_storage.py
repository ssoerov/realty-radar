from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from realty_radar.storage import Storage
from tests.helpers import make_listing


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp_dir.name) / "test.db")

    def tearDown(self) -> None:
        self.storage.close()
        self.temp_dir.cleanup()

    def test_deduplicates_across_sources_and_detects_price_drop(self) -> None:
        first = self.storage.save_listing(make_listing())
        duplicate = self.storage.save_listing(
            make_listing(source="other", external_id="ABC", url="https://other/ABC")
        )
        price_drop = self.storage.save_listing(make_listing(price=20_900_000))

        self.assertEqual("new", first.event_kind)
        self.assertEqual("duplicate", duplicate.event_kind)
        self.assertEqual(first.entity_id, duplicate.entity_id)
        self.assertEqual("price_drop", price_drop.event_kind)
        self.assertEqual(21_900_000, price_drop.old_price)


if __name__ == "__main__":
    unittest.main()

