from __future__ import annotations

import unittest
from unittest.mock import patch

from realty_radar.models import (
    RankedListing,
    RankingConfig,
    ScoreBreakdown,
    SearchFilters,
    SearchProfile,
)
from realty_radar.notifiers.telegram import (
    TelegramNotifier,
    _chunk_messages,
    render_digest,
)
from tests.helpers import make_listing


def profile() -> SearchProfile:
    return SearchProfile(
        id="p",
        name="Покупка <Москва>",
        filters=SearchFilters(),
        ranking=RankingConfig.from_mapping({}),
    )


def ranked(**overrides: object) -> RankedListing:
    listing = make_listing(**overrides)
    return RankedListing(
        entity_id=1,
        listing=listing,
        score=ScoreBreakdown(
            total=88.5,
            components={"price": 90},
            explanation=("цена < рынка",),
        ),
    )


class NotifierTests(unittest.TestCase):
    def test_html_is_escaped_and_unsafe_url_is_dropped(self) -> None:
        result = render_digest(
            profile(),
            [
                ranked(
                    title="<script>alert(1)</script>",
                    district="Раменки & рядом",
                    url="javascript:alert(1)",
                )
            ],
        )
        self.assertIn("&lt;script&gt;", result)
        self.assertIn("&amp;", result)
        self.assertNotIn("<script>", result)
        self.assertNotIn("href=", result)

    def test_price_drop_shows_old_price(self) -> None:
        item = ranked(price=20_000_000)
        item = RankedListing(
            entity_id=item.entity_id,
            listing=item.listing,
            score=item.score,
            event_kind="price_drop",
            old_price=21_000_000,
        )
        result = render_digest(profile(), [item])
        self.assertIn("📉", result)
        self.assertIn("было 21 000 000 ₽", result)

    def test_long_digest_is_split_below_telegram_limit(self) -> None:
        items = [
            ranked(
                external_id=str(index),
                title="Очень длинный заголовок " + ("x" * 500),
                address="Адрес " + ("я" * 600),
            )
            for index in range(30)
        ]
        chunks = _chunk_messages(profile(), items)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 3900 for chunk in chunks))

    @patch("realty_radar.notifiers.telegram.post_form_json")
    def test_telegram_transport_success_and_failure(self, request) -> None:
        request.return_value = {"ok": True}
        notifier = TelegramNotifier("token", "chat")
        self.assertTrue(notifier.send_digest(profile(), [ranked()]))
        request.side_effect = OSError("network down")
        self.assertFalse(notifier.send_digest(profile(), [ranked()]))


if __name__ == "__main__":
    unittest.main()
