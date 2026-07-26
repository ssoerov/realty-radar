from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Optional

from realty_radar.models import Listing, RankingConfig, ScoreBreakdown, SearchFilters


def rank_listing(
    listing: Listing,
    config: RankingConfig,
    filters: SearchFilters,
    now: Optional[datetime] = None,
) -> ScoreBreakdown:
    now = now or datetime.now(timezone.utc)
    components: Dict[str, float] = {
        "price": _price_score(listing, config, filters),
        "area": _area_score(listing, config, filters),
        "location": _location_score(listing, config),
        "transit": _transit_score(listing, filters),
        "freshness": _freshness_score(listing, config, now),
        "price_per_sqm": _price_per_sqm_score(listing, config),
    }
    total_weight = sum(max(0.0, value) for value in config.weights.values())
    weighted = 0.0
    if total_weight > 0:
        weighted = (
            sum(
                components.get(name, 0.0) * max(0.0, weight)
                for name, weight in config.weights.items()
            )
            / total_weight
        )
    total = round(_clamp(weighted) * 100, 1)
    explanation = _explain(listing, components)
    return ScoreBreakdown(
        total=total,
        components={key: round(value * 100, 1) for key, value in components.items()},
        explanation=tuple(explanation),
    )


def _price_score(
    listing: Listing, config: RankingConfig, filters: SearchFilters
) -> float:
    target = config.target_price or filters.price_max
    if not target or listing.price <= 0:
        return 0.5
    if listing.price <= target:
        lower = filters.price_min or target * 0.5
        span = max(1.0, target - lower)
        return _clamp(0.75 + 0.25 * (target - listing.price) / span)
    ceiling = filters.price_max or target * 1.25
    return _clamp(1.0 - (listing.price - target) / max(1.0, ceiling - target))


def _area_score(
    listing: Listing, config: RankingConfig, filters: SearchFilters
) -> float:
    if listing.area is None:
        return 0.0
    target = config.target_area or filters.area_min
    if not target:
        return 0.7
    if listing.area >= target:
        return _clamp(0.85 + min(listing.area - target, target) / target * 0.15)
    return _clamp(listing.area / target)


def _location_score(listing: Listing, config: RankingConfig) -> float:
    if not config.preferred_districts:
        return 0.7 if listing.district else 0.4
    normalized = listing.district.casefold().strip()
    for index, district in enumerate(config.preferred_districts):
        if district.casefold().strip() == normalized:
            count = max(1, len(config.preferred_districts))
            return _clamp(1.0 - (index / count) * 0.35)
    return 0.45


def _transit_score(listing: Listing, filters: SearchFilters) -> float:
    if listing.transit_minutes is None:
        return 0.25
    limit = filters.max_transit_minutes or 30
    return _clamp(1.0 - max(0, listing.transit_minutes - 5) / max(1, limit))


def _freshness_score(listing: Listing, config: RankingConfig, now: datetime) -> float:
    age_hours = max(0.0, (now - listing.published_at).total_seconds() / 3600)
    half_life = max(1.0, config.freshness_half_life_hours)
    return math.pow(0.5, age_hours / half_life)


def _price_per_sqm_score(listing: Listing, config: RankingConfig) -> float:
    actual = listing.price_per_sqm
    target = config.target_price_per_sqm
    if actual is None or not target:
        return 0.5
    if actual <= target:
        return _clamp(0.8 + (target - actual) / target * 0.2)
    return _clamp(1.0 - (actual - target) / target)


def _explain(listing: Listing, components: Dict[str, float]) -> List[str]:
    labels = {
        "price": "цена",
        "area": "площадь",
        "location": "район",
        "transit": "транспорт",
        "freshness": "свежесть",
        "price_per_sqm": "цена за м²",
    }
    strongest = sorted(components.items(), key=lambda pair: pair[1], reverse=True)[:2]
    explanation = [
        "{}: {:.0f}/100".format(labels[name], value * 100) for name, value in strongest
    ]
    if listing.price_per_sqm:
        explanation.append("{:,} ₽/м²".format(listing.price_per_sqm).replace(",", " "))
    return explanation


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
