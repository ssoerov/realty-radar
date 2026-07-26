from __future__ import annotations

import html
import json
from typing import List, Sequence
from urllib.parse import urlparse

from realty_radar.models import RankedListing, SearchProfile
from realty_radar.notifiers.base import Notifier
from realty_radar.sources.http import post_form_json


class ConsoleNotifier(Notifier):
    def send_digest(
        self, profile: SearchProfile, listings: Sequence[RankedListing]
    ) -> bool:
        print(render_digest(profile, listings, html_mode=False))
        return True


class TelegramNotifier(Notifier):
    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        disable_notification: bool = True,
    ):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.disable_notification = disable_notification

    def send_digest(
        self, profile: SearchProfile, listings: Sequence[RankedListing]
    ) -> bool:
        messages = _chunk_messages(profile, listings)
        endpoint = "https://api.telegram.org/bot{}/sendMessage".format(self.bot_token)
        for message in messages:
            try:
                response = post_form_json(
                    endpoint,
                    {
                        "chat_id": self.chat_id,
                        "text": message,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": json.dumps(True),
                        "disable_notification": json.dumps(self.disable_notification),
                    },
                )
            except Exception:
                return False
            if not response.get("ok"):
                return False
        return True


def render_digest(
    profile: SearchProfile,
    listings: Sequence[RankedListing],
    html_mode: bool = True,
) -> str:
    escape = html.escape if html_mode else str
    lines = [
        "🏠 <b>{}</b>".format(escape(profile.name))
        if html_mode
        else "🏠 {}".format(profile.name),
        "Новых подходящих вариантов: {}".format(len(listings)),
        "",
    ]
    for index, ranked in enumerate(listings, start=1):
        listing = ranked.listing
        price = "{:,} ₽".format(listing.price).replace(",", " ")
        area = " · {} м²".format(_format_area(listing.area)) if listing.area else ""
        rooms = (
            " · студия"
            if listing.rooms == 0
            else " · {} комн.".format(listing.rooms)
            if listing.rooms is not None
            else ""
        )
        floor = (
            " · {}/{} эт.".format(listing.floor, listing.floors_total)
            if listing.floor is not None and listing.floors_total is not None
            else ""
        )
        event = "📉 " if ranked.event_kind in ("price_drop", "better_offer") else ""
        title = escape(_truncate(listing.title, 180))
        safe_url = _safe_url(listing.url)
        if html_mode and safe_url:
            title = '<a href="{}">{}</a>'.format(
                html.escape(safe_url, quote=True), title
            )
        elif safe_url:
            title = "{} ({})".format(title, safe_url)
        old_price = ""
        if ranked.old_price and ranked.old_price > listing.price:
            old_price = " · было {}".format(
                "{:,} ₽".format(ranked.old_price).replace(",", " ")
            )
        location = _truncate(
            ", ".join(
                part
                for part in (
                    listing.city,
                    listing.district,
                    listing.address,
                )
                if part
            )
            or "локация не указана",
            300,
        )
        lines.extend(
            [
                "{}. {}{} — <b>{:.1f}/100</b>".format(
                    index, event, title, ranked.score.total
                )
                if html_mode
                else "{}. {}{} — {:.1f}/100".format(
                    index, event, title, ranked.score.total
                ),
                "{}{}{}{}{}".format(price, old_price, rooms, area, floor),
                "📍 {}".format(escape(location)),
                "Почему: {}".format(
                    escape(_truncate("; ".join(ranked.score.explanation), 300))
                ),
                "",
            ]
        )
    return "\n".join(lines).strip()


def _chunk_messages(
    profile: SearchProfile, listings: Sequence[RankedListing]
) -> Sequence[str]:
    chunks: List[str] = []
    current: List[RankedListing] = []
    for listing in listings:
        candidate = current + [listing]
        rendered = render_digest(profile, candidate, html_mode=True)
        if len(rendered) > 3900 and current:
            chunks.append(render_digest(profile, current, html_mode=True))
            current = [listing]
        else:
            current = candidate
    if current:
        chunks.append(render_digest(profile, current, html_mode=True))
    return tuple(chunks)


def _format_area(value: float) -> str:
    return ("{:.1f}".format(value)).rstrip("0").rstrip(".")


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _safe_url(value: str) -> str:
    if not value or len(value) > 1000:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return value
