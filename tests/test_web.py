from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
import urllib.parse
from dataclasses import replace
from pathlib import Path

from realty_radar.config import load_config
from realty_radar.profiles import profile_to_mapping
from realty_radar.storage import Storage
from realty_radar.web import WebApplication
from tests.helpers import make_listing


class WebTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(__file__).resolve().parents[1]
        self.config = load_config(str(root / "config.example.toml"))
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp_dir.name) / "state.db")
        self.entity_id = self.storage.save_listing(
            make_listing(title="<script>alert(1)</script>")
        ).entity_id
        self.app = WebApplication(self.config, self.storage)
        self.server = self.app.make_server("127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.storage.close()
        self.temp_dir.cleanup()

    def test_dashboard_feedback_status_and_security_headers(self) -> None:
        status, headers, body = self._request("GET", "/")
        self.assertEqual(200, status)
        self.assertEqual("DENY", headers["X-Frame-Options"])
        self.assertIn("Покупка без информационного шума", body)
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertIn("&lt;script&gt;", body)

        profile_id = self.config.profiles[0].id
        form = urllib.parse.urlencode(
            {
                "csrf": self.app.csrf_token,
                "profile_id": profile_id,
                "entity_id": self.entity_id,
                "action": "like",
            }
        )
        status, _, _ = self._request(
            "POST",
            "/feedback",
            form,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "http://{}:{}".format(self.host, self.port),
            },
        )
        self.assertEqual(303, status)
        self.assertEqual("like", self.storage.feedback_records(profile_id)[0].action)
        self.assertEqual(
            1, self.storage.operational_metrics([profile_id])["queued_jobs"]
        )

        status, _, payload = self._request("GET", "/api/status")
        self.assertEqual(200, status)
        self.assertEqual("sqlite", json.loads(payload)["database"])

    def test_profile_editor_persists_valid_override(self) -> None:
        profile = self.config.profiles[0]
        mapped = profile_to_mapping(profile)
        form = urllib.parse.urlencode(
            {
                "csrf": self.app.csrf_token,
                "id": profile.id,
                "name": "Профиль из web",
                "enabled": "1",
                "filters_json": json.dumps(mapped["filters"], ensure_ascii=False),
                "ranking_json": json.dumps(mapped["ranking"], ensure_ascii=False),
            }
        )
        status, _, _ = self._request(
            "POST",
            "/profiles/{}".format(urllib.parse.quote(profile.id)),
            form,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "http://{}:{}".format(self.host, self.port),
            },
        )
        self.assertEqual(303, status)
        effective = self.storage.effective_profiles(self.config.profiles)
        self.assertEqual("Профиль из web", effective[0].name)

        status, _, body = self._request(
            "POST",
            "/profiles",
            form,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "http://{}:{}".format(self.host, self.port),
            },
        )
        self.assertEqual(400, status)
        self.assertIn("уже существует", body)

    def test_rejects_bad_csrf_and_requires_bearer_token(self) -> None:
        form = urllib.parse.urlencode(
            {
                "csrf": "wrong",
                "profile_id": self.config.profiles[0].id,
                "entity_id": self.entity_id,
                "action": "like",
            }
        )
        status, _, body = self._request(
            "POST",
            "/feedback",
            form,
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(400, status)
        self.assertIn("CSRF", body)

        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()
        self.config = replace(
            self.config,
            web=replace(self.config.web, admin_token="a" * 24),
        )
        self.app = WebApplication(self.config, self.storage)
        self.server = self.app.make_server("127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address
        status, _, _ = self._request("GET", "/")
        self.assertEqual(401, status)
        status, _, _ = self._request(
            "GET",
            "/",
            headers={"Authorization": "Bearer {}".format("a" * 24)},
        )
        self.assertEqual(200, status)

    def _request(
        self,
        method: str,
        path: str,
        body: str = "",
        headers=None,
    ):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        result = response.status, dict(response.getheaders()), raw
        connection.close()
        return result


if __name__ == "__main__":
    unittest.main()
