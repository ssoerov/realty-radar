from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from realty_radar.geocoding import DadataGeocoder, GeocodingService
from realty_radar.storage import Storage
from tests.helpers import make_listing


class GeocodingTests(unittest.TestCase):
    @patch("realty_radar.geocoding.post_json")
    def test_dadata_enriches_coordinates_metro_and_uses_cache(self, request) -> None:
        request.return_value = [
            {
                "result": "г Москва, Мичуринский пр-кт, д 21",
                "city_district": "Раменки",
                "geo_lat": "55.702",
                "geo_lon": "37.506",
                "qc_geo": 0,
                "metro": [
                    {"name": "Раменки", "line": "Солнцевская", "distance": 0.8},
                    {
                        "name": "Мичуринский проспект",
                        "line": "Солнцевская",
                        "distance": 1.1,
                    },
                ],
            }
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            service = GeocodingService(
                storage,
                DadataGeocoder("api", "secret"),
                walking_speed_kmh=4.8,
            )
            listing = make_listing(
                latitude=None,
                longitude=None,
                transit_minutes=None,
                district="",
            )
            first = service.enrich(listing)
            second = service.enrich(listing)
            cached = service.enrich_cached(listing)
            storage.close()
        self.assertEqual(55.702, first.latitude)
        self.assertEqual(37.506, first.longitude)
        self.assertEqual("Раменки", first.district)
        self.assertEqual(10, first.transit_minutes)
        self.assertEqual("Раменки", first.attributes["nearest_metro"])
        self.assertEqual(0.8, second.attributes["metro_distance_km"])
        self.assertIsNotNone(cached)
        request.assert_called_once()

    @patch("realty_radar.geocoding.post_json")
    def test_invalid_or_missing_coordinates_do_not_modify_listing(
        self, request
    ) -> None:
        request.return_value = [{"geo_lat": "nan", "geo_lon": "200"}]
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            service = GeocodingService(storage, DadataGeocoder("api", "secret"))
            original = make_listing(latitude=None, longitude=None)
            result = service.enrich(original)
            no_address = service.enrich(make_listing(address=""))
            storage.close()
        self.assertEqual(original, result)
        self.assertEqual("", no_address.address)
        request.assert_called_once()

    @patch("realty_radar.geocoding.post_json")
    def test_malformed_quality_and_cache_miss_are_safe(self, request) -> None:
        request.return_value = [
            {
                "geo_lat": 55.7,
                "geo_lon": 37.5,
                "qc_geo": "not-an-integer",
                "metro": [{"distance": "unknown"}],
            }
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            storage = Storage(Path(temp_dir) / "state.db")
            service = GeocodingService(storage, DadataGeocoder("api", "secret"))
            listing = make_listing(latitude=None, longitude=None)
            self.assertIsNone(service.enrich_cached(listing))
            result = service.enrich(listing)
            storage.connection.execute(
                "UPDATE geocode_cache SET result_json = ?",
                ("{broken",),
            )
            storage.connection.commit()
            recovered = service.enrich(listing)
            storage.close()
        self.assertEqual(0, result.attributes["geocode_quality"])
        self.assertIsNone(result.attributes["metro_distance_km"])
        self.assertEqual(55.7, recovered.latitude)
        self.assertEqual(2, request.call_count)


if __name__ == "__main__":
    unittest.main()
