from __future__ import annotations

from typing import List, Sequence

from realty_radar.models import DealType, FilterDecision, Listing, SearchFilters


def apply_filters(listing: Listing, filters: SearchFilters) -> FilterDecision:
    reasons: List[str] = []

    if listing.deal_type != DealType.PURCHASE:
        reasons.append("deal_type")
    if listing.currency != "RUB":
        reasons.append("unsupported_currency")
    if listing.price <= 0:
        reasons.append("missing_price")
    if filters.cities and not _contains_ci(filters.cities, listing.city):
        reasons.append("city")
    if filters.districts and not _contains_ci(filters.districts, listing.district):
        reasons.append("district")
    if filters.excluded_districts and _contains_ci(
        filters.excluded_districts, listing.district
    ):
        reasons.append("excluded_district")
    if filters.property_types and listing.property_type not in filters.property_types:
        reasons.append("property_type")
    if filters.price_min is not None and listing.price < filters.price_min:
        reasons.append("price_min")
    if filters.price_max is not None and listing.price > filters.price_max:
        reasons.append("price_max")
    if filters.rooms and listing.rooms not in filters.rooms:
        reasons.append("rooms")
    if filters.area_min is not None and (
        listing.area is None or listing.area < filters.area_min
    ):
        reasons.append("area_min")
    if filters.area_max is not None and (
        listing.area is None or listing.area > filters.area_max
    ):
        reasons.append("area_max")
    if filters.year_min is not None and (
        listing.year_built is None or listing.year_built < filters.year_min
    ):
        reasons.append("year_min")
    if filters.year_max is not None and (
        listing.year_built is None or listing.year_built > filters.year_max
    ):
        reasons.append("year_max")
    if filters.max_transit_minutes is not None and (
        listing.transit_minutes is None
        or listing.transit_minutes > filters.max_transit_minutes
    ):
        reasons.append("transit")
    if filters.exclude_first_floor and listing.floor == 1:
        reasons.append("first_floor")
    if (
        filters.exclude_last_floor
        and listing.floor is not None
        and listing.floors_total is not None
        and listing.floor == listing.floors_total
    ):
        reasons.append("last_floor")
    if filters.seller_types and listing.seller_type not in filters.seller_types:
        reasons.append("seller_type")

    text = listing.searchable_text
    if filters.required_keywords and not all(
        keyword in text for keyword in filters.required_keywords
    ):
        reasons.append("required_keywords")
    if filters.excluded_keywords and any(
        keyword in text for keyword in filters.excluded_keywords
    ):
        reasons.append("excluded_keywords")

    return FilterDecision(accepted=not reasons, reasons=tuple(reasons))


def _contains_ci(values: Sequence[object], actual: str) -> bool:
    normalized = actual.casefold().strip()
    return any(str(item).casefold().strip() == normalized for item in values)
