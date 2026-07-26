from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, Optional, Sequence


class PropertyType(str, Enum):
    FLAT = "flat"
    NEW_BUILD_FLAT = "new_build_flat"
    ROOM = "room"
    HOUSE = "house"
    TOWNHOUSE = "townhouse"
    LAND = "land"


class DealType(str, Enum):
    PURCHASE = "purchase"
    RENT = "rent"
    UNKNOWN = "unknown"


class SellerType(str, Enum):
    OWNER = "owner"
    AGENT = "agent"
    DEVELOPER = "developer"
    UNKNOWN = "unknown"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_datetime(value: Any) -> datetime:
    try:
        if isinstance(value, datetime):
            result = value
        elif isinstance(value, (int, float)):
            result = datetime.fromtimestamp(value, tz=timezone.utc)
        elif isinstance(value, str) and value.strip():
            normalized = value.strip()
            if normalized.isdigit():
                result = datetime.fromtimestamp(int(normalized), tz=timezone.utc)
            else:
                result = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        else:
            result = utc_now()
    except (OverflowError, TypeError, ValueError):
        result = utc_now()
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
        return int(numeric) if math.isfinite(numeric) else None
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
        return numeric if math.isfinite(numeric) else None
    except (TypeError, ValueError):
        return None


def _price(value: Any) -> int:
    parsed = _optional_int(value)
    return max(0, parsed or 0)


def _sequence(value: Any) -> Sequence[Any]:
    return value if isinstance(value, (list, tuple)) else ()


@dataclass(frozen=True)
class Listing:
    source: str
    external_id: str
    url: str
    title: str
    description: str = ""
    deal_type: DealType = DealType.PURCHASE
    property_type: PropertyType = PropertyType.FLAT
    city: str = ""
    district: str = ""
    address: str = ""
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    price: int = 0
    currency: str = "RUB"
    rooms: Optional[int] = None
    area: Optional[float] = None
    living_area: Optional[float] = None
    kitchen_area: Optional[float] = None
    floor: Optional[int] = None
    floors_total: Optional[int] = None
    year_built: Optional[int] = None
    transit_minutes: Optional[int] = None
    seller_type: SellerType = SellerType.UNKNOWN
    published_at: datetime = field(default_factory=utc_now)
    discovered_at: datetime = field(default_factory=utc_now)
    photos: Sequence[str] = field(default_factory=tuple)
    attributes: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        source: str,
        default_city: str = "",
    ) -> "Listing":
        url = str(data.get("url") or "").strip()
        external_id = str(data.get("external_id") or data.get("id") or "").strip()
        if not external_id:
            stable = url or json.dumps(dict(data), sort_keys=True, ensure_ascii=False)
            external_id = hashlib.sha256(stable.encode("utf-8")).hexdigest()[:24]

        property_value = str(data.get("property_type") or "flat").lower()
        deal_value = str(data.get("deal_type") or "purchase").lower()
        seller_value = str(data.get("seller_type") or "unknown").lower()
        try:
            property_type = PropertyType(property_value)
        except ValueError:
            property_type = PropertyType.FLAT
        deal_aliases = {
            "sale": DealType.PURCHASE,
            "sell": DealType.PURCHASE,
            "продажа": DealType.PURCHASE,
            "purchase": DealType.PURCHASE,
            "rent": DealType.RENT,
            "аренда": DealType.RENT,
        }
        deal_type = deal_aliases.get(deal_value, DealType.UNKNOWN)
        try:
            seller_type = SellerType(seller_value)
        except ValueError:
            seller_type = SellerType.UNKNOWN

        return cls(
            source=source,
            external_id=external_id,
            url=url,
            title=str(data.get("title") or "Объявление без заголовка").strip(),
            description=str(data.get("description") or "").strip(),
            deal_type=deal_type,
            property_type=property_type,
            city=str(data.get("city") or default_city).strip(),
            district=str(data.get("district") or "").strip(),
            address=str(data.get("address") or "").strip(),
            latitude=_optional_float(data.get("latitude")),
            longitude=_optional_float(data.get("longitude")),
            price=_price(data.get("price")),
            currency=str(data.get("currency") or "RUB").upper(),
            rooms=_optional_int(data.get("rooms")),
            area=_optional_float(data.get("area")),
            living_area=_optional_float(data.get("living_area")),
            kitchen_area=_optional_float(data.get("kitchen_area")),
            floor=_optional_int(data.get("floor")),
            floors_total=_optional_int(data.get("floors_total")),
            year_built=_optional_int(data.get("year_built")),
            transit_minutes=_optional_int(data.get("transit_minutes")),
            seller_type=seller_type,
            published_at=parse_datetime(data.get("published_at")),
            discovered_at=parse_datetime(data.get("discovered_at")),
            photos=tuple(str(item) for item in _sequence(data.get("photos"))),
            attributes=(
                dict(data.get("attributes") or {})
                if isinstance(data.get("attributes") or {}, dict)
                else {}
            ),
        )

    @classmethod
    def from_json(cls, raw: str) -> "Listing":
        data = json.loads(raw)
        data["published_at"] = parse_datetime(data["published_at"])
        data["discovered_at"] = parse_datetime(data["discovered_at"])
        data["deal_type"] = DealType(data.get("deal_type", "purchase"))
        data["property_type"] = PropertyType(data["property_type"])
        data["seller_type"] = SellerType(data["seller_type"])
        data["photos"] = tuple(data.get("photos") or [])
        return cls(**data)

    def to_json(self) -> str:
        data = asdict(self)
        data["deal_type"] = self.deal_type.value
        data["property_type"] = self.property_type.value
        data["seller_type"] = self.seller_type.value
        data["published_at"] = self.published_at.isoformat()
        data["discovered_at"] = self.discovered_at.isoformat()
        return json.dumps(data, ensure_ascii=False, sort_keys=True)

    def content_signature(self) -> str:
        data = json.loads(self.to_json())
        data.pop("discovered_at", None)
        canonical = json.dumps(data, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def price_per_sqm(self) -> Optional[int]:
        if not self.area or self.area <= 0 or self.price <= 0:
            return None
        return round(self.price / self.area)

    @property
    def searchable_text(self) -> str:
        return " ".join(
            [self.title, self.description, self.city, self.district, self.address]
        ).lower()

    def fingerprint(self) -> str:
        """Return a conservative cross-source duplicate key.

        Address-less listings are intentionally scoped to a source. This reduces
        false merges at the cost of occasionally showing a duplicate.
        """
        city = _normalize_text(self.city)
        address = _normalize_address(self.address)
        district = _normalize_text(self.district)
        area = "" if self.area is None else str(round(self.area))
        rooms = "" if self.rooms is None else str(self.rooms)
        floor = "" if self.floor is None else str(self.floor)
        if address:
            raw = "|".join([city, address, rooms, area, floor])
        elif self.latitude is not None and self.longitude is not None:
            raw = "|".join(
                [
                    city,
                    f"{self.latitude:.4f}",
                    f"{self.longitude:.4f}",
                    rooms,
                    area,
                    floor,
                ]
            )
        else:
            raw = "|".join(
                [self.source, self.external_id, city, district, rooms, area, floor]
            )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize_text(value: str) -> str:
    lowered = value.lower().replace("ё", "е")
    return re.sub(r"[^a-zа-я0-9]+", "", lowered)


def _normalize_address(value: str) -> str:
    normalized = value.lower().replace("ё", "е")
    normalized = re.sub(r"\b(?:дом|д)\.?\s*(?=\d)", "", normalized)
    normalized = re.sub(r"\b(?:корпус|корп)\.?\s*(?=\d)", "к", normalized)
    normalized = re.sub(r"\b(?:строение|стр)\.?\s*(?=\d)", "с", normalized)
    return re.sub(r"[^a-zа-я0-9]+", "", normalized)


@dataclass(frozen=True)
class FilterDecision:
    accepted: bool
    reasons: Sequence[str] = field(default_factory=tuple)


@dataclass(frozen=True)
class ScoreBreakdown:
    total: float
    components: Mapping[str, float]
    explanation: Sequence[str]


@dataclass(frozen=True)
class RankedListing:
    entity_id: int
    listing: Listing
    score: ScoreBreakdown
    event_kind: str = "new"
    old_price: Optional[int] = None


@dataclass(frozen=True)
class SearchFilters:
    cities: Sequence[str] = field(default_factory=tuple)
    districts: Sequence[str] = field(default_factory=tuple)
    excluded_districts: Sequence[str] = field(default_factory=tuple)
    property_types: Sequence[PropertyType] = (PropertyType.FLAT,)
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    rooms: Sequence[int] = field(default_factory=tuple)
    area_min: Optional[float] = None
    area_max: Optional[float] = None
    year_min: Optional[int] = None
    year_max: Optional[int] = None
    max_transit_minutes: Optional[int] = None
    exclude_first_floor: bool = False
    exclude_last_floor: bool = False
    seller_types: Sequence[SellerType] = field(default_factory=tuple)
    required_keywords: Sequence[str] = field(default_factory=tuple)
    excluded_keywords: Sequence[str] = field(default_factory=tuple)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "SearchFilters":
        return cls(
            cities=tuple(str(x) for x in data.get("cities", [])),
            districts=tuple(str(x) for x in data.get("districts", [])),
            excluded_districts=tuple(
                str(x) for x in data.get("excluded_districts", [])
            ),
            property_types=tuple(
                PropertyType(str(x)) for x in data.get("property_types", ["flat"])
            ),
            price_min=_optional_int(data.get("price_min")),
            price_max=_optional_int(data.get("price_max")),
            rooms=tuple(int(x) for x in data.get("rooms", [])),
            area_min=_optional_float(data.get("area_min")),
            area_max=_optional_float(data.get("area_max")),
            year_min=_optional_int(data.get("year_min")),
            year_max=_optional_int(data.get("year_max")),
            max_transit_minutes=_optional_int(data.get("max_transit_minutes")),
            exclude_first_floor=bool(data.get("exclude_first_floor", False)),
            exclude_last_floor=bool(data.get("exclude_last_floor", False)),
            seller_types=tuple(
                SellerType(str(x)) for x in data.get("seller_types", [])
            ),
            required_keywords=tuple(
                str(x).lower() for x in data.get("required_keywords", [])
            ),
            excluded_keywords=tuple(
                str(x).lower() for x in data.get("excluded_keywords", [])
            ),
        )


@dataclass(frozen=True)
class RankingConfig:
    weights: Mapping[str, float]
    preferred_districts: Sequence[str] = field(default_factory=tuple)
    target_price: Optional[int] = None
    target_area: Optional[float] = None
    target_price_per_sqm: Optional[int] = None
    freshness_half_life_hours: float = 24.0

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "RankingConfig":
        weight_names = (
            "price",
            "area",
            "location",
            "transit",
            "freshness",
            "price_per_sqm",
        )
        weights = {name: float(data.get(name, 0.0)) for name in weight_names}
        if sum(weights.values()) <= 0:
            weights = {
                "price": 0.3,
                "area": 0.15,
                "location": 0.2,
                "transit": 0.15,
                "freshness": 0.1,
                "price_per_sqm": 0.1,
            }
        return cls(
            weights=weights,
            preferred_districts=tuple(
                str(x) for x in data.get("preferred_districts", [])
            ),
            target_price=_optional_int(data.get("target_price")),
            target_area=_optional_float(data.get("target_area")),
            target_price_per_sqm=_optional_int(data.get("target_price_per_sqm")),
            freshness_half_life_hours=float(
                data.get("freshness_half_life_hours", 24.0)
            ),
        )


@dataclass(frozen=True)
class SearchProfile:
    id: str
    name: str
    filters: SearchFilters
    ranking: RankingConfig
    enabled: bool = True


@dataclass(frozen=True)
class SourceBatch:
    listings: Sequence[Listing]
    cursor: Optional[str] = None
