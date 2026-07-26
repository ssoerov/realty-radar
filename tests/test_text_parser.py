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


if __name__ == "__main__":
    unittest.main()

