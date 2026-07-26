from __future__ import annotations

import logging
from typing import Callable, Optional, Sequence

from realty_radar.geocoding import GeocodingService
from realty_radar.models import Listing, SearchProfile
from realty_radar.personalization import PersonalizedRanker
from realty_radar.storage import Job, Storage

LOGGER = logging.getLogger(__name__)


class JobWorker:
    def __init__(
        self,
        storage: Storage,
        worker_id: str,
        profiles_provider: Callable[[], Sequence[SearchProfile]],
        geocoding: Optional[GeocodingService] = None,
        personalized_ranker: Optional[PersonalizedRanker] = None,
        lease_seconds: int = 60,
        max_attempts: int = 5,
    ):
        self.storage = storage
        self.worker_id = worker_id
        self.profiles_provider = profiles_provider
        self.geocoding = geocoding
        self.personalized_ranker = personalized_ranker
        self.lease_seconds = lease_seconds
        self.max_attempts = max_attempts

    def process_once(self) -> bool:
        job = self.storage.claim_job(self.worker_id, self.lease_seconds)
        if job is None:
            return False
        try:
            self._process(job)
        except Exception as exc:
            self.storage.fail_job(
                job.id,
                self.worker_id,
                "{}: {}".format(type(exc).__name__, exc),
                self.max_attempts,
            )
            LOGGER.exception("Job %s (%s) failed", job.id, job.kind)
            return True
        self.storage.complete_job(job.id, self.worker_id)
        return True

    def _process(self, job: Job) -> None:
        if job.kind == "geocode_listing":
            if self.geocoding is None:
                raise RuntimeError("Geocoding is not configured")
            raw = str(job.payload.get("listing_json") or "")
            if not raw:
                raise ValueError("geocode_listing job has no listing_json")
            self.storage.save_listing(self.geocoding.enrich(Listing.from_json(raw)))
            return
        if job.kind == "train_reranker":
            if self.personalized_ranker is None:
                raise RuntimeError("Personalization is not configured")
            profile_id = str(job.payload.get("profile_id") or "")
            profile = next(
                (
                    candidate
                    for candidate in self.profiles_provider()
                    if candidate.id == profile_id
                ),
                None,
            )
            if profile is None:
                raise ValueError("Unknown profile '{}'".format(profile_id))
            self.personalized_ranker.train(profile)
            return
        raise ValueError("Unsupported job kind '{}'".format(job.kind))
