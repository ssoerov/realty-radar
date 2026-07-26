from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from realty_radar.models import SourceBatch


class ListingSource(ABC):
    def __init__(self, source_id: str):
        self.source_id = source_id

    @abstractmethod
    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        raise NotImplementedError

