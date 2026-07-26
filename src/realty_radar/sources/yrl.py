from __future__ import annotations

# ElementTree is safe here because input is size-bounded and declarations
# are rejected before parsing.
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Mapping, Optional

from realty_radar.models import Listing, SourceBatch
from realty_radar.sources.base import ListingSource
from realty_radar.sources.http import read_bytes, read_local_bytes


class YrlFeedSource(ListingSource):
    """Read an authorized Yandex Realty Language partner feed."""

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
                "YRL source '{}' requires exactly one of path or url".format(source_id)
            )

    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        raw = (
            read_local_bytes(self.path)
            if self.path
            else read_bytes(self.url, self.headers)
        )
        upper = raw.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise ValueError("YRL feed must not contain DTD or entity declarations")
        root = ET.fromstring(raw)  # nosec B314
        listings = []
        for offer in (item for item in root.iter() if _local_name(item.tag) == "offer"):
            mapped = _map_offer(offer, self.default_city)
            listings.append(
                Listing.from_mapping(
                    mapped,
                    source=self.source_id,
                    default_city=self.default_city,
                )
            )
        return SourceBatch(listings=tuple(listings))


def _map_offer(offer: ET.Element, default_city: str) -> Mapping[str, Any]:
    rooms = _text(offer, "rooms")
    address = _text(offer, "address")
    city = _text(offer, "locality-name") or default_city
    category = _text(offer, "category").casefold()
    property_type = {
        "квартира": "flat",
        "flat": "flat",
        "комната": "room",
        "room": "room",
        "дом": "house",
        "house": "house",
        "таунхаус": "townhouse",
        "townhouse": "townhouse",
        "участок": "land",
        "land": "land",
    }.get(category, "flat")
    seller_category = _text(offer, "category", parent="sales-agent").casefold()
    seller_type = {
        "агентство": "agent",
        "agency": "agent",
        "застройщик": "developer",
        "developer": "developer",
    }.get(seller_category, "unknown")
    deal_value = _text(offer, "type").casefold()
    deal_type = "rent" if deal_value in ("аренда", "rent") else "purchase"
    transit = _text(offer, "time-on-foot", parent="metro")
    price = _text(offer, "value", parent="price")
    currency = _text(offer, "currency", parent="price").upper()
    title_parts = [
        "{}-комн.".format(rooms) if rooms else "",
        {
            "flat": "квартира",
            "room": "комната",
            "house": "дом",
            "townhouse": "таунхаус",
            "land": "участок",
        }[property_type],
        address,
    ]
    return {
        "external_id": offer.attrib.get("internal-id") or _text(offer, "url"),
        "url": _text(offer, "url"),
        "title": " ".join(part for part in title_parts if part),
        "description": _text(offer, "description"),
        "deal_type": deal_type,
        "property_type": property_type,
        "city": city,
        "district": _text(offer, "sub-locality-name") or _text(offer, "district"),
        "address": address,
        "latitude": _text(offer, "latitude"),
        "longitude": _text(offer, "longitude"),
        "price": price,
        "currency": "RUB" if currency in ("RUR", "RUB", "") else currency,
        "rooms": rooms,
        "area": _text(offer, "value", parent="area"),
        "living_area": _text(offer, "value", parent="living-space"),
        "kitchen_area": _text(offer, "value", parent="kitchen-space"),
        "floor": _text(offer, "floor"),
        "floors_total": _text(offer, "floors-total"),
        "year_built": _text(offer, "built-year") or _text(offer, "building-year"),
        "transit_minutes": transit,
        "seller_type": seller_type,
        "published_at": _text(offer, "creation-date"),
        "photos": [
            str(item.text).strip()
            for item in offer.iter()
            if _local_name(item.tag) == "image" and item.text
        ],
        "attributes": {
            "metro_name": _text(offer, "name", parent="metro"),
            "source_format": "yrl",
        },
    }


def _text(element: ET.Element, tag: str, parent: str = "") -> str:
    scope = element
    if parent:
        found_parent = next(
            (child for child in element.iter() if _local_name(child.tag) == parent),
            None,
        )
        if found_parent is None:
            return ""
        scope = found_parent
    child = next(
        (item for item in scope.iter() if _local_name(item.tag) == tag),
        None,
    )
    return "" if child is None or child.text is None else child.text.strip()


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
