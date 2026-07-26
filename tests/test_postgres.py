from __future__ import annotations

import os
import unittest

from realty_radar.storage import Storage
from tests.helpers import make_listing


@unittest.skipUnless(
    os.getenv("REALTY_RADAR_TEST_POSTGRES"), "PostgreSQL not configured"
)
class PostgresIntegrationTests(unittest.TestCase):
    def test_storage_feedback_and_queue_contract(self) -> None:
        storage = Storage(database_url=os.environ["REALTY_RADAR_TEST_POSTGRES"])
        listing = make_listing(
            source="postgres-ci",
            external_id="postgres-1",
            address="Postgres test, 1",
        )
        result = storage.save_listing(listing)
        storage.record_feedback("postgres-profile", result.entity_id, "like")
        job_id = storage.enqueue_job(
            "postgres-job",
            {"entity_id": result.entity_id},
            dedupe_key="postgres-ci",
        )
        self.assertIsNotNone(job_id)
        job = storage.claim_job("postgres-worker")
        self.assertIsNotNone(job)
        assert job is not None
        storage.complete_job(job.id, "postgres-worker")
        self.assertEqual("ok", storage.quick_check())
        self.assertEqual(
            "like",
            storage.feedback_records("postgres-profile")[0].action,
        )
        storage.close()


if __name__ == "__main__":
    unittest.main()
