from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from realty_radar.config import SourceSettings
from realty_radar.sources.factory import build_source
from realty_radar.sources.http import MAX_RESPONSE_BYTES, read_local_bytes
from realty_radar.sources.json_feed import JsonFeedSource
from realty_radar.sources.rss import RssSource
from realty_radar.sources.telegram import (
    TelegramBotUpdatesSource,
    TelegramExportSource,
)
from realty_radar.sources.yrl import YrlFeedSource


class SourceTests(unittest.TestCase):
    def test_json_feed_supports_cursor_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "feed.json"
            path.write_text(
                json.dumps(
                    {
                        "cursor": 42,
                        "listings": [
                            {
                                "id": "x",
                                "title": "Квартира",
                                "price": 10_000_000,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            batch = JsonFeedSource("json", path=str(path)).fetch()
        self.assertEqual("42", batch.cursor)
        self.assertEqual("x", batch.listings[0].external_id)

    def test_json_feed_rejects_ambiguous_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "feed.json"
            path.write_text('{"items": []}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "listings"):
                JsonFeedSource("json", path=str(path)).fetch()

    def test_rss_feed_is_normalized(self) -> None:
        raw = """<?xml version="1.0"?>
        <rss><channel><item>
          <guid>rss-1</guid>
          <title>2-комн квартира</title>
          <link>https://example.test/rss-1</link>
          <description>Цена 12.5 млн ₽, площадь 55 м², собственник</description>
          <pubDate>Sun, 26 Jul 2026 08:00:00 +0300</pubDate>
        </item></channel></rss>"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "feed.xml"
            path.write_text(raw, encoding="utf-8")
            listing = (
                RssSource("rss", path=str(path), default_city="Москва")
                .fetch()
                .listings[0]
            )
        self.assertEqual(12_500_000, listing.price)
        self.assertEqual(55.0, listing.area)
        self.assertEqual("owner", listing.seller_type.value)

    def test_rss_rejects_dtd_and_entity_declarations(self) -> None:
        raw = """<?xml version="1.0"?>
        <!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
        <rss><channel><item><title>&xxe;</title></item></channel></rss>"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "unsafe.xml"
            path.write_text(raw, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "DTD"):
                RssSource("rss", path=str(path)).fetch()

    def test_yrl_partner_feed_is_normalized(self) -> None:
        raw = """<?xml version="1.0" encoding="UTF-8"?>
        <realty-feed xmlns="http://webmaster.yandex.ru/schemas/feed/realty/2010-06">
          <offer internal-id="Y-42">
            <type>продажа</type><category>квартира</category>
            <url>https://partner.example/Y-42</url>
            <creation-date>2026-07-26T08:00:00+03:00</creation-date>
            <location><locality-name>Москва</locality-name>
              <sub-locality-name>Раменки</sub-locality-name>
              <address>Мичуринский проспект, 21</address>
              <latitude>55.7</latitude><longitude>37.5</longitude>
              <metro><name>Раменки</name><time-on-foot>8</time-on-foot></metro>
            </location>
            <price><value>21900000</value><currency>RUR</currency></price>
            <rooms>2</rooms><area><value>58.4</value><unit>кв. м</unit></area>
            <floor>8</floor><floors-total>17</floors-total><built-year>2012</built-year>
            <sales-agent><category>агентство</category></sales-agent>
          </offer>
        </realty-feed>"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "feed.xml"
            path.write_text(raw, encoding="utf-8")
            listing = YrlFeedSource("yrl", path=str(path)).fetch().listings[0]
        self.assertEqual("Y-42", listing.external_id)
        self.assertEqual(21_900_000, listing.price)
        self.assertEqual(58.4, listing.area)
        self.assertEqual(8, listing.transit_minutes)
        self.assertEqual("Раменки", listing.attributes["metro_name"])
        self.assertEqual("agent", listing.seller_type.value)

    def test_yrl_rejects_entity_declarations(self) -> None:
        raw = """<!DOCTYPE x [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
        <realty-feed><offer internal-id="1">&xxe;</offer></realty-feed>"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "unsafe.xml"
            path.write_text(raw, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "DTD"):
                YrlFeedSource("yrl", path=str(path)).fetch()

    def test_telegram_export_cursor_avoids_history_replay(self) -> None:
        payload = {
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2026-07-26T08:00:00Z",
                    "text": "1-комн 10 млн ₽",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2026-07-26T09:00:00Z",
                    "text": ["2-комн ", {"type": "bold", "text": "15 млн ₽"}],
                },
            ]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "result.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            source = TelegramExportSource(
                "tg", str(path), channel="@flats", default_city="Москва"
            )
            batch = source.fetch(cursor="1")
        self.assertEqual(1, len(batch.listings))
        self.assertEqual("2", batch.listings[0].external_id)
        self.assertEqual("2", batch.cursor)
        self.assertEqual("https://t.me/flats/2", batch.listings[0].url)

    def test_full_telegram_export_requires_chat_selection(self) -> None:
        payload = {
            "chats": {
                "list": [
                    {"name": "One", "messages": []},
                    {"name": "Two", "messages": []},
                ]
            }
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "result.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "multiple chats"):
                TelegramExportSource("tg", str(path)).fetch()
            batch = TelegramExportSource("tg", str(path), chat_name="Two").fetch()
        self.assertEqual((), batch.listings)

    def test_telegram_parser_templates_are_isolated_per_source(self) -> None:
        payload = {
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "text": "Прайс A: 20\nПрайс B: 22",
                }
            ]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "result.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            source_a = TelegramExportSource(
                "a",
                str(path),
                parser_patterns={"price": r"Прайс A:\s*(\d+)"},
                parser_multipliers={"price": 1_000_000},
            )
            source_b = TelegramExportSource(
                "b",
                str(path),
                parser_patterns={"price": r"Прайс B:\s*(\d+)"},
                parser_multipliers={"price": 1_000_000},
            )
            price_a = source_a.fetch().listings[0].price
            price_b = source_b.fetch().listings[0].price
        self.assertEqual(20_000_000, price_a)
        self.assertEqual(22_000_000, price_b)

    @patch("realty_radar.sources.telegram.post_form_json")
    def test_telegram_bot_filters_channels_and_advances_cursor(self, request) -> None:
        request.return_value = {
            "ok": True,
            "result": [
                {
                    "update_id": 7,
                    "channel_post": {
                        "message_id": 3,
                        "date": 1700000000,
                        "chat": {"id": -1001, "username": "allowed"},
                        "text": "2-комн, 20 млн ₽, 60 м²",
                    },
                },
                {
                    "update_id": 8,
                    "channel_post": {
                        "message_id": 4,
                        "date": 1700000001,
                        "chat": {"id": -1002, "username": "blocked"},
                        "text": "2-комн, 19 млн ₽, 60 м²",
                    },
                },
            ],
        }
        batch = TelegramBotUpdatesSource(
            "live", "secret", ["@allowed"], default_city="Москва"
        ).fetch(cursor="5")
        self.assertEqual(1, len(batch.listings))
        self.assertEqual("8", batch.cursor)
        self.assertEqual("-1001:3", batch.listings[0].external_id)
        self.assertEqual(6, request.call_args.args[1]["offset"])

    def test_factory_rejects_unknown_source_kind(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            build_source(SourceSettings(id="x", kind="unknown"))

    def test_factory_builds_every_supported_source_kind(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "feed.json").write_text("[]", encoding="utf-8")
            (root / "feed.xml").write_text("<rss><channel/></rss>", encoding="utf-8")
            (root / "feed-yrl.xml").write_text("<realty-feed/>", encoding="utf-8")
            (root / "result.json").write_text('{"messages": []}', encoding="utf-8")
            sources = [
                SourceSettings(
                    id="json",
                    kind="json_feed",
                    options={"path": str(root / "feed.json")},
                ),
                SourceSettings(
                    id="rss",
                    kind="rss",
                    options={"path": str(root / "feed.xml")},
                ),
                SourceSettings(
                    id="yrl",
                    kind="yrl_feed",
                    options={"path": str(root / "feed-yrl.xml")},
                ),
                SourceSettings(
                    id="export",
                    kind="telegram_export",
                    options={"path": str(root / "result.json")},
                ),
                SourceSettings(
                    id="live",
                    kind="telegram_bot_updates",
                    options={"bot_token": "token", "channels": ["@channel"]},
                ),
            ]
            built = [build_source(source) for source in sources]
        self.assertEqual(5, len(built))

    def test_local_feed_size_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "large.json"
            with path.open("wb") as output:
                output.seek(MAX_RESPONSE_BYTES)
                output.write(b"x")
            with self.assertRaisesRegex(ValueError, "10 MiB"):
                read_local_bytes(str(path))


if __name__ == "__main__":
    unittest.main()
