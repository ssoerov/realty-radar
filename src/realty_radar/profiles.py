from __future__ import annotations

import json
from typing import Any, Mapping

from realty_radar.models import RankingConfig, SearchFilters, SearchProfile


def profile_to_mapping(profile: SearchProfile) -> Mapping[str, Any]:
    filters = {
        key: [item.value if hasattr(item, "value") else item for item in value]
        if isinstance(value, (list, tuple))
        else value
        for key, value in vars(profile.filters).items()
    }
    ranking: dict[str, Any] = dict(profile.ranking.weights)
    ranking.update(
        {
            "preferred_districts": list(profile.ranking.preferred_districts),
            "target_price": profile.ranking.target_price,
            "target_area": profile.ranking.target_area,
            "target_price_per_sqm": profile.ranking.target_price_per_sqm,
            "freshness_half_life_hours": profile.ranking.freshness_half_life_hours,
        }
    )
    return {
        "id": profile.id,
        "name": profile.name,
        "enabled": profile.enabled,
        "filters": filters,
        "ranking": ranking,
    }


def profile_from_mapping(value: Mapping[str, Any]) -> SearchProfile:
    return SearchProfile(
        id=str(value["id"]),
        name=str(value.get("name") or value["id"]),
        enabled=bool(value.get("enabled", True)),
        filters=SearchFilters.from_mapping(value.get("filters") or {}),
        ranking=RankingConfig.from_mapping(value.get("ranking") or {}),
    )


def profile_to_json(profile: SearchProfile) -> str:
    return json.dumps(
        profile_to_mapping(profile),
        ensure_ascii=False,
        sort_keys=True,
    )


def profile_from_json(raw: str) -> SearchProfile:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Stored profile must be an object")
    return profile_from_mapping(value)
