from __future__ import annotations

import unittest
from pathlib import Path

from realty_radar.config import load_config


class ConfigTests(unittest.TestCase):
    def test_example_config_loads(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = load_config(str(root / "config.example.toml"))

        self.assertEqual("moscow-family", config.profiles[0].id)
        self.assertEqual(25_000_000, config.profiles[0].filters.price_max)
        self.assertEqual("json_feed", config.sources[0].kind)
        self.assertTrue(config.app.database_path.is_absolute())


if __name__ == "__main__":
    unittest.main()

