from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from os import environ
from pathlib import Path
from unittest.mock import patch

from realty_radar.config import (
    GeocodingSettings,
    PersonalizationSettings,
    QueueSettings,
    SourceSettings,
    TelegramSettings,
    WebSettings,
    load_config,
    validate_config,
)


class ConfigTests(unittest.TestCase):
    def test_example_config_loads(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = load_config(str(root / "config.example.toml"))

        self.assertEqual("moscow-family", config.profiles[0].id)
        self.assertEqual(25_000_000, config.profiles[0].filters.price_max)
        self.assertEqual("json_feed", config.sources[0].kind)
        self.assertTrue(config.app.database_path.is_absolute())

    def test_environment_expansion_and_relative_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "feed.json").write_text("[]", encoding="utf-8")
            (root / "config.toml").write_text(
                """
                [app]
                database_path = "state.db"

                [telegram]
                enabled = false

                [[profiles]]
                id = "p"
                name = "P"
                [profiles.filters]
                price_max = 10000000
                [profiles.ranking]
                price = 1

                [[sources]]
                id = "s"
                kind = "json_feed"
                path = "feed.json"
                headers = { Authorization = "Bearer ${RADAR_TEST_TOKEN}" }
                """,
                encoding="utf-8",
            )
            with patch.dict(environ, {"RADAR_TEST_TOKEN": "test-value"}, clear=False):
                config = load_config(str(root / "config.toml"))
        self.assertEqual(
            "Bearer test-value", config.sources[0].options["headers"]["Authorization"]
        )
        self.assertTrue(str(config.sources[0].options["path"]).endswith("feed.json"))

    def test_rejects_no_profiles_and_duplicate_ids(self) -> None:
        config = self._example()
        with self.assertRaisesRegex(ValueError, "enabled profile"):
            validate_config(replace(config, profiles=()))
        with self.assertRaisesRegex(ValueError, "profile ids"):
            validate_config(
                replace(config, profiles=(config.profiles[0], config.profiles[0]))
            )

    def test_rejects_invalid_ranges(self) -> None:
        config = self._example()
        filters = replace(
            config.profiles[0].filters,
            price_min=30_000_000,
            price_max=20_000_000,
        )
        profile = replace(config.profiles[0], filters=filters)
        with self.assertRaisesRegex(ValueError, "price_min exceeds"):
            validate_config(replace(config, profiles=(profile,)))

    def test_rejects_unsupported_or_insecure_source(self) -> None:
        config = self._example()
        with self.assertRaisesRegex(ValueError, "unsupported kind"):
            validate_config(
                replace(
                    config,
                    sources=(SourceSettings(id="x", kind="browser_scraper"),),
                )
            )
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            validate_config(
                replace(
                    config,
                    sources=(
                        SourceSettings(
                            id="x",
                            kind="json_feed",
                            options={"url": "http://example.com/feed.json"},
                        ),
                    ),
                )
            )

    def test_rejects_enabled_telegram_without_credentials(self) -> None:
        config = self._example()
        with self.assertRaisesRegex(ValueError, "bot_token"):
            validate_config(
                replace(
                    config,
                    telegram=TelegramSettings(enabled=True),
                )
            )

    def test_validates_telegram_parser_templates(self) -> None:
        config = self._example()
        path = str(config.sources[0].options["path"])
        invalid_options = [
            {
                "path": path,
                "parser_patterns": {"unknown": r"(.+)"},
            },
            {
                "path": path,
                "parser_patterns": {"price": r"no capture group"},
            },
            {
                "path": path,
                "parser_patterns": {"price": r"("},
            },
            {
                "path": path,
                "parser_patterns": {"price": "x" * 501},
            },
            {
                "path": path,
                "parser_patterns": {"price": 123},
            },
            {
                "path": path,
                "parser_patterns": [],
            },
            {
                "path": path,
                "parser_multipliers": {"price": 0},
            },
            {
                "path": path,
                "parser_multipliers": {"title": 2},
            },
            {
                "path": path,
                "parser_multipliers": {"price": 1_000_000},
            },
            {
                "path": path,
                "parser_multipliers": [],
            },
        ]
        for options in invalid_options:
            source = SourceSettings(
                id="custom",
                kind="telegram_export",
                options=options,
            )
            with self.subTest(options=options), self.assertRaises(ValueError):
                validate_config(replace(config, sources=(source,)))

    def test_rejects_invalid_health_window(self) -> None:
        config = self._example()
        with self.assertRaisesRegex(ValueError, "health_max_age_seconds"):
            validate_config(
                replace(
                    config,
                    app=replace(config.app, health_max_age_seconds=0),
                )
            )

    def test_rejects_invalid_operational_service_settings(self) -> None:
        config = self._example()
        cases = (
            replace(
                config,
                app=replace(config.app, database_url="mysql://localhost/db"),
            ),
            replace(
                config,
                geocoding=GeocodingSettings(enabled=True),
            ),
            replace(
                config,
                geocoding=GeocodingSettings(walking_speed_kmh=0),
            ),
            replace(
                config,
                web=WebSettings(host="0.0.0.0", admin_token="short"),
            ),
            replace(
                config,
                web=WebSettings(port=70000),
            ),
            replace(
                config,
                personalization=PersonalizationSettings(min_samples=1),
            ),
            replace(
                config,
                personalization=PersonalizationSettings(max_blend=2),
            ),
            replace(
                config,
                queue=QueueSettings(lease_seconds=0),
            ),
        )
        for invalid in cases:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_config(invalid)

    def test_rejects_config_corner_cases(self) -> None:
        config = self._example()
        profile = config.profiles[0]
        source = config.sources[0]
        future_year = 9999
        cases = {
            "no sources": replace(config, sources=()),
            "duplicate sources": replace(config, sources=(source, source)),
            "blank profile id": replace(config, profiles=(replace(profile, id=""),)),
            "blank source id": replace(config, sources=(replace(source, id=""),)),
            "negative room": replace(
                config,
                profiles=(
                    replace(
                        profile,
                        filters=replace(profile.filters, rooms=(-1,)),
                    ),
                ),
            ),
            "negative transit": replace(
                config,
                profiles=(
                    replace(
                        profile,
                        filters=replace(profile.filters, max_transit_minutes=-1),
                    ),
                ),
            ),
            "implausible years": replace(
                config,
                profiles=(
                    replace(
                        profile,
                        filters=replace(
                            profile.filters,
                            year_min=1600,
                            year_max=future_year,
                        ),
                    ),
                ),
            ),
            "negative weight": replace(
                config,
                profiles=(
                    replace(
                        profile,
                        ranking=replace(
                            profile.ranking,
                            weights={"price": -1},
                        ),
                    ),
                ),
            ),
            "invalid targets": replace(
                config,
                profiles=(
                    replace(
                        profile,
                        ranking=replace(
                            profile.ranking,
                            target_price=0,
                            target_area=0,
                            target_price_per_sqm=0,
                            freshness_half_life_hours=0,
                        ),
                    ),
                ),
            ),
            "missing local feed": replace(
                config,
                sources=(
                    SourceSettings(
                        id="missing",
                        kind="json_feed",
                        options={"path": "/definitely/missing/feed.json"},
                    ),
                ),
            ),
            "bad headers": replace(
                config,
                sources=(
                    SourceSettings(
                        id="headers",
                        kind="json_feed",
                        options={
                            "url": "https://example.test/feed",
                            "headers": ["not", "a", "table"],
                        },
                    ),
                ),
            ),
            "missing export": replace(
                config,
                sources=(
                    SourceSettings(
                        id="export",
                        kind="telegram_export",
                        options={"path": "/definitely/missing/result.json"},
                    ),
                ),
            ),
            "bad live source": replace(
                config,
                sources=(
                    SourceSettings(
                        id="live",
                        kind="telegram_bot_updates",
                        options={"bot_token": "", "channels": []},
                    ),
                ),
            ),
            "missing chat id": replace(
                config,
                telegram=TelegramSettings(
                    enabled=True,
                    bot_token="token",
                    chat_id="",
                ),
            ),
        }
        for name, invalid in cases.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_config(invalid)

    def _example(self):
        root = Path(__file__).resolve().parents[1]
        return load_config(str(root / "config.example.toml"))


if __name__ == "__main__":
    unittest.main()
