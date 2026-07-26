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

    def test_cheaper_cross_source_duplicate_is_better_offer(self) -> None:
        first = self.storage.save_listing(make_listing())
        better = self.storage.save_listing(
            make_listing(
                source="other",
                external_id="B",
                url="https://other/B",
                price=20_000_000,
            )
        )
        self.assertEqual(first.entity_id, better.entity_id)
        self.assertEqual("better_offer", better.event_kind)
        self.assertEqual(21_900_000, better.old_price)

    def test_addressless_cross_source_items_remain_separate(self) -> None:
        first = self.storage.save_listing(
            make_listing(address="", source="one", external_id="same")
        )
        second = self.storage.save_listing(
            make_listing(address="", source="two", external_id="same")
        )
        self.assertNotEqual(first.entity_id, second.entity_id)

    def test_pending_outbox_is_acknowledged_per_profile(self) -> None:
        result = self.storage.save_listing(make_listing())
        pending_a = self.storage.pending_events("a")
        pending_b = self.storage.pending_events("b")
        self.assertEqual(1, len(pending_a))
        self.assertEqual(1, len(pending_b))
        self.storage.mark_entity_events_notified("a", result.entity_id)
        self.assertEqual(0, len(self.storage.pending_events("a")))
        self.assertEqual(1, len(self.storage.pending_events("b")))

    def test_source_cursor_round_trip(self) -> None:
        self.assertIsNone(self.storage.get_cursor("source"))
        self.storage.set_cursor("source", "42")
        self.assertEqual("42", self.storage.get_cursor("source"))
        self.storage.set_cursor("source", None)
        self.assertEqual("42", self.storage.get_cursor("source"))

    def test_run_history_and_operational_metrics(self) -> None:
        self.storage.save_listing(make_listing())
        self.storage.record_run(
            started_at="2026-07-26T09:00:00+00:00",
            finished_at="2026-07-26T09:00:01+00:00",
            status="success",
            stats={"fetched": 1},
        )
        latest = self.storage.latest_run()
        metrics = self.storage.operational_metrics(["profile"])
        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual("success", latest.status)
        self.assertEqual(1, latest.stats["fetched"])
        self.assertEqual(1, metrics["entities"])
        self.assertEqual(1, metrics["run_history"])
        self.assertEqual(1, metrics["pending_notifications"])
        self.assertEqual("ok", self.storage.quick_check())

    def test_rejects_unknown_run_status(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.storage.record_run("start", "finish", "unknown", {})


if __name__ == "__main__":
    unittest.main()
