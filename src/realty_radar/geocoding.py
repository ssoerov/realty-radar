from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional

from realty_radar.models import Listing
from realty_radar.sources.http import post_json
from realty_radar.storage import Storage

DADATA_GEOCODE_URL = "https://cleaner.dadata.ru/api/v1/clean/address"


@dataclass(frozen=True)
class GeoResult:
    latitude: float
    longitude: float
    quality: int
    standardized_address: str = ""
    district: str = ""
    metro_name: str = ""
    metro_line: str = ""
    metro_distance_km: Optional[float] = None

    def to_mapping(self) -> Mapping[str, Any]:
        return {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "quality": self.quality,
            "standardized_address": self.standardized_address,
            "district": self.district,
            "metro_name": self.metro_name,
            "metro_line": self.metro_line,
            "metro_distance_km": self.metro_distance_km,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "GeoResult":
        return cls(
            latitude=float(value["latitude"]),
            longitude=float(value["longitude"]),
            quality=int(value.get("quality", 5)),
            standardized_address=str(value.get("standardized_address") or ""),
            district=str(value.get("district") or ""),
            metro_name=str(value.get("metro_name") or ""),
            metro_line=str(value.get("metro_line") or ""),
            metro_distance_km=(
                float(value["metro_distance_km"])
                if value.get("metro_distance_km") is not None
                else None
            ),
        )


class DadataGeocoder:
    def __init__(self, api_key: str, secret_key: str):
        if not api_key or not secret_key:
            raise ValueError("DaData API and secret keys are required")
        self.api_key = api_key
        self.secret_key = secret_key

    def geocode(self, address: str) -> Optional[GeoResult]:
        payload = post_json(
            DADATA_GEOCODE_URL,
            [address],
            {
                "Authorization": "Token {}".format(self.api_key),
                "X-Secret": self.secret_key,
            },
        )
        if not isinstance(payload, list) or not payload:
            return None
        item = payload[0]
        if not isinstance(item, dict):
            return None
        latitude = _finite_coordinate(item.get("geo_lat"), -90, 90)
        longitude = _finite_coordinate(item.get("geo_lon"), -180, 180)
        if latitude is None or longitude is None:
            return None
        metro_items = item.get("metro")
        metro = (
            min(
                (value for value in metro_items if isinstance(value, dict)),
                key=lambda value: _safe_distance(value.get("distance")),
                default={},
            )
            if isinstance(metro_items, list)
            else {}
        )
        distance = _safe_distance(metro.get("distance"))
        return GeoResult(
            latitude=latitude,
            longitude=longitude,
            quality=_safe_integer(item.get("qc_geo")),
            standardized_address=str(item.get("result") or ""),
            district=str(item.get("city_district") or ""),
            metro_name=str(metro.get("name") or ""),
            metro_line=str(metro.get("line") or ""),
            metro_distance_km=distance if math.isfinite(distance) else None,
        )


class GeocodingService:
    def __init__(
        self,
        storage: Storage,
        provider: DadataGeocoder,
        walking_speed_kmh: float = 4.8,
    ):
        self.storage = storage
        self.provider = provider
        self.walking_speed_kmh = walking_speed_kmh

    def enrich(self, listing: Listing) -> Listing:
        if not listing.address:
            return listing
        query = ", ".join(part for part in (listing.city, listing.address) if part)
        key = _address_key(query)
        result = self._cached_result(key)
        from_cache = result is not None
        if result is None:
            result = self.provider.geocode(query)
        if result is None:
            return listing
        if not from_cache:
            self.storage.set_geocode_cache(key, result.to_mapping())
        return self._apply(listing, result)

    def enrich_cached(self, listing: Listing) -> Optional[Listing]:
        if not listing.address:
            return listing
        query = ", ".join(part for part in (listing.city, listing.address) if part)
        result = self._cached_result(_address_key(query))
        if result is None:
            return None
        return self._apply(listing, result)

    def _cached_result(self, key: str) -> Optional[GeoResult]:
        try:
            cached = self.storage.get_geocode_cache(key)
            return GeoResult.from_mapping(cached) if cached is not None else None
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None

    def _apply(self, listing: Listing, result: GeoResult) -> Listing:
        attributes = dict(listing.attributes)
        attributes.update(
            {
                "geocode_provider": "dadata",
                "geocode_quality": result.quality,
                "standardized_address": result.standardized_address,
                "nearest_metro": result.metro_name,
                "metro_line": result.metro_line,
                "metro_distance_km": result.metro_distance_km,
            }
        )
        transit = listing.transit_minutes
        if transit is None and result.metro_distance_km is not None:
            transit = max(
                1,
                round(result.metro_distance_km / self.walking_speed_kmh * 60),
            )
        return replace(
            listing,
            latitude=listing.latitude
            if listing.latitude is not None
            else result.latitude,
            longitude=(
                listing.longitude if listing.longitude is not None else result.longitude
            ),
            district=listing.district or result.district,
            transit_minutes=transit,
            attributes=attributes,
        )


def _address_key(value: str) -> str:
    normalized = re.sub(r"\s+", " ", value.casefold().replace("ё", "е")).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _finite_coordinate(value: Any, minimum: float, maximum: float) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and minimum <= number <= maximum else None


def _safe_distance(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return math.inf
    return number if math.isfinite(number) and number >= 0 else math.inf


def _safe_integer(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
