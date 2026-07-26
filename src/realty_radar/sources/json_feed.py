from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from realty_radar.models import Listing, SourceBatch
from realty_radar.sources.base import ListingSource
from realty_radar.sources.http import read_bytes, read_local_bytes


class JsonFeedSource(ListingSource):
    def __init__(
        self,
        source_id: str,
        path: str = "",
        url: str = "",
        headers: Optional[Mapping[str, str]] = None,
        default_city: str = "",
    ):
        super().__init__(source_id)
        self.path = path
        self.url = url
        self.headers = headers or {}
        self.default_city = default_city
        if bool(path) == bool(url):
            raise ValueError(
                "JSON source '{}' requires exactly one of path or url".format(source_id)
            )

    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        if self.path:
            raw = read_local_bytes(self.path)
        else:
            raw = read_bytes(self.url, self.headers)
        payload = json.loads(raw.decode("utf-8"))
        if isinstance(payload, dict):
            if "listings" not in payload:
                raise ValueError("JSON feed object must contain 'listings'")
            items = payload["listings"]
        else:
            items = payload
        if not isinstance(items, list):
            raise ValueError("JSON feed listings must be an array")
        listings = [
            Listing.from_mapping(
                _require_mapping(item),
                source=self.source_id,
                default_city=self.default_city,
            )
            for item in items
        ]
        next_cursor = None
        if isinstance(payload, dict) and payload.get("cursor") is not None:
            next_cursor = str(payload["cursor"])
        return SourceBatch(listings=tuple(listings), cursor=next_cursor)


def _require_mapping(item: Any) -> Mapping[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("Every JSON feed listing must be an object")
    return item
