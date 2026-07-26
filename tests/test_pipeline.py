from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Optional, Sequence

from realty_radar.models import (
    RankingConfig,
    SearchFilters,
    SearchProfile,
    SourceBatch,
)
from realty_radar.notifiers.base import Notifier
from realty_radar.pipeline import Pipeline
from realty_radar.sources.base import ListingSource
from realty_radar.storage import Storage
from tests.helpers import make_listing


class StaticSource(ListingSource):
    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        return SourceBatch(listings=(make_listing(),))


class CapturingNotifier(Notifier):
    def __init__(self) -> None:
        self.calls = []

    def send_digest(self, profile: SearchProfile, listings: Sequence[object]) -> bool:
        self.calls.append((profile, listings))
        return True


class PipelineTests(unittest.TestCase):
    def test_notifies_new_listing_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "test.db")
            notifier = CapturingNotifier()
            profile = SearchProfile(
                id="p1",
                name="Profile",
                filters=SearchFilters.from_mapping(
                    {
                        "cities": ["Москва"],
                        "price_max": 25_000_000,
                        "rooms": [2],
                        "area_min": 50,
                    }
                ),
                ranking=RankingConfig.from_mapping({}),
            )
            pipeline = Pipeline(
                storage=storage,
                sources=[StaticSource("test")],
                profiles=[profile],
                notifier=notifier,
            )
            first = pipeline.run_once()
            second = pipeline.run_once()
            storage.close()

        self.assertEqual(1, first.notified)
        self.assertEqual(0, second.notified)
        self.assertEqual(1, len(notifier.calls))


if __name__ == "__main__":
    unittest.main()

