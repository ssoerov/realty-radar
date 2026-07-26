from __future__ import annotations

import email.utils

# ElementTree is safe here because input is size-bounded and declarations
# are rejected before parsing.
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Optional

from realty_radar.models import Listing, SourceBatch
from realty_radar.sources.base import ListingSource
from realty_radar.sources.http import read_bytes, read_local_bytes
from realty_radar.sources.text_parser import parse_listing_text


class RssSource(ListingSource):
    def __init__(
        self,
        source_id: str,
        path: str = "",
        url: str = "",
        default_city: str = "",
    ):
        super().__init__(source_id)
        self.path = path
        self.url = url
        self.default_city = default_city
        if bool(path) == bool(url):
            raise ValueError(
                "RSS source '{}' requires exactly one of path or url".format(source_id)
            )

    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        raw = read_local_bytes(self.path) if self.path else read_bytes(self.url, {})
        upper = raw.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise ValueError("RSS feed must not contain DTD or entity declarations")
        root = ET.fromstring(raw)  # nosec B314
        listings = []
        for item in root.findall(".//item"):
            title = _text(item, "title")
            description = _text(item, "description")
            link = _text(item, "link")
            guid = _text(item, "guid") or link or title
            date_value = _text(item, "pubDate")
            published_at: Any = None
            if date_value:
                try:
                    published_at = email.utils.parsedate_to_datetime(date_value)
                except (TypeError, ValueError):
                    published_at = date_value
            parsed = parse_listing_text(
                "\n".join(part for part in (title, description) if part),
                external_id=guid,
                source_url=link,
                default_city=self.default_city,
                published_at=published_at,
            )
            listings.append(
                Listing.from_mapping(
                    parsed, source=self.source_id, default_city=self.default_city
                )
            )
        return SourceBatch(listings=tuple(listings))


def _text(element: ET.Element, tag: str) -> str:
    child = element.find(tag)
    return "" if child is None or child.text is None else child.text.strip()
