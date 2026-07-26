from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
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

    def test_profile_feedback_and_model_round_trip(self) -> None:
        root = Path(__file__).resolve().parents[1]
        from realty_radar.config import load_config

        configured = load_config(str(root / "config.example.toml")).profiles
        override = replace(configured[0], name="Из web-панели")
        self.storage.save_profile(override)
        effective = self.storage.effective_profiles(configured)
        self.assertEqual("Из web-панели", effective[0].name)

        entity = self.storage.save_listing(make_listing()).entity_id
        self.storage.record_feedback(override.id, entity, "like")
        self.storage.record_feedback(override.id, entity, "dislike")
        feedback = self.storage.feedback_records(override.id)
        self.assertEqual(1, len(feedback))
        self.assertEqual("dislike", feedback[0].action)
        recent = self.storage.recent_listings(override.id)
        self.assertEqual("dislike", recent[0].feedback_action)

        self.storage.save_ranking_model(override.id, 7, {"price": 1.5})
        model = self.storage.get_ranking_model(override.id)
        self.assertIsNotNone(model)
        assert model is not None
        self.assertEqual(7, model.sample_count)
        self.storage.delete_profile_override(override.id)
        self.assertEqual(
            configured[0].name, self.storage.effective_profiles(configured)[0].name
        )

    def test_feedback_rejects_unknown_values(self) -> None:
        entity = self.storage.save_listing(make_listing()).entity_id
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.storage.record_feedback("p", entity, "maybe")
        with self.assertRaisesRegex(ValueError, "Unknown entity"):
            self.storage.record_feedback("p", 999999, "like")

    def test_queue_claim_complete_dedupe_and_retry(self) -> None:
        first = self.storage.enqueue_job(
            "test",
            {"value": 1},
            dedupe_key="same",
        )
        duplicate = self.storage.enqueue_job(
            "test",
            {"value": 2},
            dedupe_key="same",
        )
        self.assertIsNotNone(first)
        self.assertIsNone(duplicate)
        job = self.storage.claim_job("worker", lease_seconds=10)
        self.assertIsNotNone(job)
        assert job is not None
        self.assertEqual(1, job.attempts)
        with self.assertRaisesRegex(ValueError, "not owned"):
            self.storage.complete_job(job.id, "other")
        self.storage.complete_job(job.id, "worker")
        self.assertIsNone(self.storage.claim_job("worker"))
        repeated = self.storage.enqueue_job(
            "test",
            {"value": 3},
            dedupe_key="same",
        )
        self.assertIsNotNone(repeated)
        repeated_job = self.storage.claim_job("worker")
        assert repeated_job is not None
        self.storage.complete_job(repeated_job.id, "worker")

        retry_id = self.storage.enqueue_job("retry", {})
        self.assertIsNotNone(retry_id)
        retry = self.storage.claim_job("worker")
        assert retry is not None
        self.storage.fail_job(retry.id, "worker", "temporary", max_attempts=2)
        self.assertIsNone(self.storage.claim_job("worker"))

    def test_queue_reclaims_expired_lease(self) -> None:
        available = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        job_id = self.storage.enqueue_job("expired", {}, available_at=available)
        self.assertIsNotNone(job_id)
        claimed = self.storage.claim_job("old", lease_seconds=1)
        assert claimed is not None
        expired = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat()
        self.storage.connection.execute(
            "UPDATE jobs SET lease_until = ? WHERE id = ?",
            (expired, claimed.id),
        )
        self.storage.connection.commit()
        reclaimed = self.storage.claim_job("new")
        self.assertIsNotNone(reclaimed)
        assert reclaimed is not None
        self.assertEqual(claimed.id, reclaimed.id)


if __name__ == "__main__":
    unittest.main()
