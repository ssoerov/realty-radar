from __future__ import annotations

import re
from typing import Any, Dict

URL_RE = re.compile(r"https?://[^\s<>()]+")


def parse_listing_text(
    text: str,
    external_id: str,
    source_url: str = "",
    default_city: str = "",
    published_at: Any = None,
) -> Dict[str, Any]:
    clean = text.strip()
    lines = [line.strip(" \t•—-") for line in clean.splitlines() if line.strip()]
    url_match = URL_RE.search(clean)
    price = _parse_price(clean)
    rooms = _parse_rooms(clean)
    area = _match_float(r"(\d{1,3}(?:[.,]\d+)?)\s*(?:м²|м2|кв\.?\s*м)", clean)
    floor_match = re.search(
        r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})\s*(?:эт|этаж)", clean, re.I
    )
    if floor_match is None:
        floor_match = re.search(
            r"(?:этаж)\s*[:\-]?\s*(\d{1,2})\s*(?:из|/)\s*(\d{1,2})",
            clean,
            re.I,
        )
    transit = _match_int(r"(\d{1,2})\s*мин(?:ут[аы]?)?.{0,25}(?:метро|м\.)", clean)
    if transit is None:
        transit = _match_int(r"(?:метро|м\.).{0,25}?(\d{1,2})\s*мин(?:ут[аы]?)?", clean)
    year = _match_int(r"(?:год|построен\w*)\s*[:\-]?\s*((?:19|20)\d{2})", clean)

    return {
        "external_id": external_id,
        "url": source_url or (url_match.group(0).rstrip(".,") if url_match else ""),
        "title": lines[0][:180] if lines else "Объявление из Telegram",
        "description": clean,
        "deal_type": _parse_deal_type(clean),
        "property_type": _parse_property_type(clean),
        "city": _line_value(lines, ("город", "г.")) or default_city,
        "district": _line_value(lines, ("район",)),
        "address": _line_value(lines, ("адрес",)),
        "price": price,
        "currency": "RUB",
        "rooms": rooms,
        "area": area,
        "floor": int(floor_match.group(1)) if floor_match else None,
        "floors_total": int(floor_match.group(2)) if floor_match else None,
        "year_built": year,
        "transit_minutes": transit,
        "seller_type": _parse_seller(clean),
        "published_at": published_at,
    }


def _parse_price(text: str) -> int:
    millions = re.search(
        r"(?<!\d)(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:млн|миллион\w*)", text, re.I
    )
    if millions:
        return round(float(millions.group(1).replace(",", ".")) * 1_000_000)
    rubles = re.search(
        r"(?<!\d)(\d[\d .\u00a0]{4,})\s*(?:₽|р\.|руб(?:\.|лей|ля)?)",
        text,
        re.I,
    )
    if rubles:
        return int(re.sub(r"\D", "", rubles.group(1)))
    return 0


def _parse_rooms(text: str) -> Any:
    if re.search(r"\bстуди[яиюе]\b", text, re.I):
        return 0
    match = re.search(
        r"(?<!\d)([1-9])\s*(?:-|–|—|\s)?(?:комн|ккв|к\.?\s*кв|к(?=\s*кварт))",
        text,
        re.I,
    )
    if match:
        return int(match.group(1))
    euro = re.search(r"\bевро\s*[-–—]?\s*([1-9])\b", text, re.I)
    return int(euro.group(1)) if euro else None


def _parse_property_type(text: str) -> str:
    if re.search(r"\b(?:дом|коттедж)\b", text, re.I):
        return "house"
    if re.search(r"\bтаунхаус\b", text, re.I):
        return "townhouse"
    if re.search(r"\bкомната\b", text, re.I):
        return "room"
    return "flat"


def _parse_deal_type(text: str) -> str:
    if re.search(r"\b(?:аренд|сдам|сдается|сдаётся|снять)\w*\b", text, re.I):
        return "rent"
    return "purchase"


def _parse_seller(text: str) -> str:
    if re.search(r"\b(?:собственник|без посредник|без комиссии)\b", text, re.I):
        return "owner"
    if re.search(r"\b(?:застройщик|девелопер)\b", text, re.I):
        return "developer"
    if re.search(r"\b(?:агент|риелтор|комиссия)\b", text, re.I):
        return "agent"
    return "unknown"


def _line_value(lines: Any, prefixes: Any) -> str:
    for line in lines:
        candidate = re.sub(r"^[^0-9A-Za-zА-Яа-яЁё]+", "", line)
        lowered = candidate.casefold()
        for prefix in prefixes:
            normalized = prefix.casefold()
            if lowered.startswith(normalized):
                return candidate[len(prefix) :].lstrip(" :—-")
    return ""


def _match_float(pattern: str, text: str) -> Any:
    match = re.search(pattern, text, re.I)
    return float(match.group(1).replace(",", ".")) if match else None


def _match_int(pattern: str, text: str) -> Any:
    match = re.search(pattern, text, re.I | re.S)
    return int(match.group(1)) if match else None
