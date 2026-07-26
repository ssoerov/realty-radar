from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from realty_radar.models import RankedListing, SearchProfile


class Notifier(ABC):
    @abstractmethod
    def send_digest(
        self, profile: SearchProfile, listings: Sequence[RankedListing]
    ) -> bool:
        raise NotImplementedError

