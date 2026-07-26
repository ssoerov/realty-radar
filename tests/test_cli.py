from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from realty_radar.cli import _build_pipeline, _run_healthcheck, _run_web, main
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

    def test_source_access_registry_has_machine_readable_official_channels(
        self,
    ) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            main(["source-access", "--json"])
        payload = json.loads(output.getvalue())
        self.assertEqual(
            {"telegram", "cian", "avito", "domclick", "yandex_realty"},
            {item["id"] for item in payload},
        )
        self.assertTrue(
            all(item["official_url"].startswith("https://") for item in payload)
        )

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
            health_error = io.StringIO()
            with (
                redirect_stderr(health_error),
                self.assertRaises(SystemExit) as raised,
            ):
                main(["healthcheck", "--config", str(root / "config.toml")])
            self.assertEqual(1, raised.exception.code)
            self.assertIn("no completed polling cycle", health_error.getvalue())
            with (
                redirect_stdout(output),
                self.assertLogs("realty_radar.cli", level="INFO"),
            ):
                main(["run", "--config", str(root / "config.toml"), "--once"])
                main(["run", "--config", str(root / "config.toml"), "--once"])
            status_output = io.StringIO()
            with redirect_stdout(status_output):
                main(
                    [
                        "status",
                        "--config",
                        str(root / "config.toml"),
                        "--json",
                    ]
                )
            status = json.loads(status_output.getvalue())
            health_output = io.StringIO()
            with redirect_stdout(health_output):
                main(["healthcheck", "--config", str(root / "config.toml")])
            doctor_output = io.StringIO()
            with redirect_stdout(doctor_output):
                main(["doctor", "--config", str(root / "config.toml")])
            status_human = io.StringIO()
            with redirect_stdout(status_human):
                main(["status", "--config", str(root / "config.toml")])
            worker_output = io.StringIO()
            with redirect_stdout(worker_output):
                main(
                    [
                        "worker",
                        "--config",
                        str(root / "config.toml"),
                        "--once",
                    ]
                )
        self.assertEqual(1, output.getvalue().count("Новых подходящих вариантов"))
        self.assertEqual("success", status["latest_run"]["status"])
        self.assertEqual(2, status["metrics"]["run_history"])
        self.assertIn("healthy", health_output.getvalue())
        self.assertIn("Doctor OK", doctor_output.getvalue())
        self.assertIn("Latest run: success", status_human.getvalue())
        self.assertIn("queue empty", worker_output.getvalue())

    def test_healthcheck_rejects_failed_stale_and_invalid_runs(self) -> None:
        root = Path(__file__).resolve().parents[1]
        base_config = load_config(str(root / "config.example.toml"))
        now = datetime.now(timezone.utc)
        cases = (
            ("failed", now, "failed", "latest polling cycle failed"),
            ("stale", now - timedelta(minutes=10), "success", "stale"),
            ("future", now + timedelta(minutes=10), "success", "future"),
            ("naive", now.replace(tzinfo=None), "success", "no timezone"),
        )
        for name, finished_at, status, message in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp_dir:
                storage = Storage(Path(temp_dir) / "state.db")
                storage.record_run(
                    started_at=finished_at.isoformat(),
                    finished_at=finished_at.isoformat(),
                    status=status,
                    stats={},
                    error="boom" if status == "failed" else "",
                )
                config = replace(
                    base_config,
                    app=replace(
                        base_config.app,
                        database_path=Path(temp_dir) / "state.db",
                        health_max_age_seconds=60,
                    ),
                )
                error = io.StringIO()
                with (
                    redirect_stderr(error),
                    self.assertRaises(SystemExit) as raised,
                ):
                    _run_healthcheck(config, storage)
                storage.close()
            self.assertEqual(1, raised.exception.code)
            self.assertIn(message, error.getvalue())

    def test_healthcheck_accepts_fresh_degraded_run(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = load_config(str(root / "config.example.toml"))
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            now = datetime.now(timezone.utc).isoformat()
            storage.record_run(now, now, "degraded", {"source_errors": 1})
            output = io.StringIO()
            with redirect_stdout(output):
                _run_healthcheck(config, storage)
            storage.close()
        self.assertIn("latest run degraded", output.getvalue())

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

    def test_web_external_override_requires_token(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = load_config(str(root / "config.example.toml"))
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            with self.assertRaisesRegex(SystemExit, "admin token"):
                _run_web(config, storage, host="0.0.0.0")
            storage.close()


if __name__ == "__main__":
    unittest.main()
