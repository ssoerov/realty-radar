from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from realty_radar.models import Listing


def make_listing(**overrides: Any) -> Listing:
    values = {
        "source": "test",
        "external_id": "1",
        "url": "https://example.test/1",
        "title": "2-комнатная квартира",
        "description": "Один собственник",
        "city": "Москва",
        "district": "Раменки",
        "address": "Мичуринский проспект, 21",
        "price": 21_900_000,
        "rooms": 2,
        "area": 58.4,
        "floor": 8,
        "floors_total": 17,
        "year_built": 2012,
        "transit_minutes": 8,
        "published_at": datetime(2026, 7, 26, 5, 30, tzinfo=timezone.utc),
    }
    values.update(overrides)
    return Listing(**values)

