from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

from realty_radar.cli import _build_pipeline, main
from realty_radar.config import TelegramSettings, load_config
from realty_radar.notifiers.telegram import TelegramNotifier
from realty_radar.storage import Storage


class CliTests(unittest.TestCase):
    def test_validate_config_command(self) -> None:
        root = Path(__file__).resolve().parents[1]
        output = io.StringIO()
        with redirect_stdout(output):
            main(["validate-config", "--config", str(root / "config.example.toml")])
        self.assertIn("Configuration is valid", output.getvalue())

    def test_invalid_config_exits_with_user_friendly_error(self) -> None:
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as raised:
            main(["validate-config", "--config", "/missing/config.toml"])
        self.assertEqual(2, raised.exception.code)
        self.assertIn("Configuration error", error.getvalue())

    def test_installed_user_flow_runs_once_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data").mkdir()
            (root / "data" / "feed.json").write_text(
                json.dumps(
                    [
                        {
                            "id": "1",
                            "title": "2-комнатная квартира",
                            "city": "Москва",
                            "price": 20_000_000,
                            "rooms": 2,
                            "area": 60,
                            "year_built": 2015,
                            "transit_minutes": 10,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            (root / "config.toml").write_text(
                """
                [app]
                database_path = "data/state.db"
                [telegram]
                enabled = false
                [[profiles]]
                id = "p"
                name = "Test"
                [profiles.filters]
                cities = ["Москва"]
                price_max = 25000000
                rooms = [2]
                area_min = 50
                [profiles.ranking]
                price = 1
                [[sources]]
                id = "feed"
                kind = "json_feed"
                path = "data/feed.json"
                """,
                encoding="utf-8",
            )
            output = io.StringIO()
            with (
                redirect_stdout(output),
                self.assertLogs("realty_radar.cli", level="INFO"),
            ):
                main(["run", "--config", str(root / "config.toml"), "--once"])
                main(["run", "--config", str(root / "config.toml"), "--once"])
        self.assertEqual(1, output.getvalue().count("Новых подходящих вариантов"))

    def test_build_pipeline_selects_telegram_notifier(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = load_config(str(root / "config.example.toml"))
        config = replace(
            config,
            telegram=TelegramSettings(
                enabled=True,
                bot_token="token",
                chat_id="chat",
            ),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            pipeline = _build_pipeline(config, storage)
            storage.close()
        self.assertIsInstance(pipeline.notifier, TelegramNotifier)


if __name__ == "__main__":
    unittest.main()
