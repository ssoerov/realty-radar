from __future__ import annotations

import unittest

from realty_radar.sources.text_parser import parse_listing_text


class TextParserTests(unittest.TestCase):
    def test_parses_common_russian_telegram_post(self) -> None:
        parsed = parse_listing_text(
            """
            2-комн квартира в Раменках
            Цена: 21,9 млн ₽
            Площадь: 58,4 м²
            Этаж: 8/17 этаж
            Адрес: Мичуринский проспект, 21
            Район: Раменки
            8 минут до метро
            Продает собственник
            """,
            external_id="42",
            default_city="Москва",
        )
        self.assertEqual(21_900_000, parsed["price"])
        self.assertEqual(2, parsed["rooms"])
        self.assertEqual(58.4, parsed["area"])
        self.assertEqual(8, parsed["floor"])
        self.assertEqual(17, parsed["floors_total"])
        self.assertEqual("Раменки", parsed["district"])
        self.assertEqual("owner", parsed["seller_type"])

    def test_parses_dotted_price_emoji_prefix_and_floor_words(self) -> None:
        parsed = parse_listing_text(
            """
            3к квартира
            Цена 24.500.000 р.
            Площадь 71 кв.м
            Этаж 9 из 20
            📍 Адрес: Береговой проезд, 3
            🚇 Метро Фили — 12 минут
            """,
            external_id="43",
            default_city="Москва",
        )
        self.assertEqual(24_500_000, parsed["price"])
        self.assertEqual(3, parsed["rooms"])
        self.assertEqual(71.0, parsed["area"])
        self.assertEqual(9, parsed["floor"])
        self.assertEqual(20, parsed["floors_total"])
        self.assertEqual("Береговой проезд, 3", parsed["address"])
        self.assertEqual(12, parsed["transit_minutes"])

    def test_detects_rent_and_studio(self) -> None:
        parsed = parse_listing_text(
            "Сдаётся студия, 45 000 ₽ в месяц, 25 м²",
            external_id="rent",
            default_city="Москва",
        )
        self.assertEqual("rent", parsed["deal_type"])
        self.assertEqual(0, parsed["rooms"])

    def test_channel_specific_patterns_override_detected_fields(self) -> None:
        parsed = parse_listing_text(
            """
            Лот дня
            Бюджет >> 21 900 тыс
            Формат R2
            Метраж=58,4
            Локация=Мичуринский проспект, 21
            """,
            external_id="custom",
            default_city="Москва",
            parser_patterns={
                "price": r"Бюджет\s*>>\s*(?P<value>[\d ]+)",
                "rooms": r"Формат\s+R(?P<value>\d+)",
                "area": r"Метраж=(?P<value>\d+(?:,\d+)?)",
                "address": r"^\s*Локация=(?P<value>.+)$",
            },
            parser_multipliers={"price": 1000},
        )
        self.assertEqual(21_900_000, parsed["price"])
        self.assertEqual(2, parsed["rooms"])
        self.assertEqual(58.4, parsed["area"])
        self.assertEqual("Мичуринский проспект, 21", parsed["address"])

    def test_missing_or_non_numeric_override_preserves_base_parser(self) -> None:
        parsed = parse_listing_text(
            "2-комн квартира, 20 млн ₽, 60 м²",
            external_id="fallback",
            parser_patterns={
                "price": r"Спеццена:\s*(\w+)",
                "rooms": r"2-комн\s+(квартира)",
            },
        )
        self.assertEqual(20_000_000, parsed["price"])
        self.assertEqual(2, parsed["rooms"])

    def test_override_accepts_grouped_thousands(self) -> None:
        parsed = parse_listing_text(
            "Цена канала: 21.900.000",
            external_id="grouped",
            parser_patterns={"price": r"Цена канала:\s*([\d.]+)"},
        )
        self.assertEqual(21_900_000, parsed["price"])


if __name__ == "__main__":
    unittest.main()
