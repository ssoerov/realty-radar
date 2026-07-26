from __future__ import annotations

import unittest
from unittest.mock import patch

from realty_radar.sources.http import (
    MAX_RESPONSE_BYTES,
    post_form_json,
    post_json,
    read_bytes,
)


class FakeResponse:
    def __init__(
        self,
        body: bytes,
        url: str = "https://example.test/feed",
        content_length: str = "",
    ):
        self.body = body
        self.url = url
        self.headers = {}
        if content_length:
            self.headers["Content-Length"] = content_length

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def geturl(self) -> str:
        return self.url

    def read(self, limit: int = -1) -> bytes:
        return self.body if limit < 0 else self.body[:limit]


class HttpTests(unittest.TestCase):
    @patch("realty_radar.sources.http.urllib.request.urlopen")
    def test_read_bytes_validates_redirect_and_size(self, open_url) -> None:
        open_url.return_value = FakeResponse(b"ok")
        self.assertEqual(b"ok", read_bytes("https://example.test/feed", {}))

        open_url.return_value = FakeResponse(b"ok", url="http://example.test/feed")
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            read_bytes("https://example.test/feed", {})

        open_url.return_value = FakeResponse(
            b"",
            content_length=str(MAX_RESPONSE_BYTES + 1),
        )
        with self.assertRaisesRegex(ValueError, "10 MiB"):
            read_bytes("https://example.test/feed", {})

        open_url.return_value = FakeResponse(b"x" * (MAX_RESPONSE_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "10 MiB"):
            read_bytes("https://example.test/feed", {})

    def test_read_bytes_rejects_non_http_schemes_before_request(self) -> None:
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            read_bytes("file:///etc/passwd", {})

    @patch("realty_radar.sources.http.urllib.request.urlopen")
    def test_post_form_json_parses_response_and_checks_redirect(self, open_url) -> None:
        open_url.return_value = FakeResponse(b'{"ok": true}')
        result = post_form_json("https://example.test/api", {"a": "b"})
        self.assertTrue(result["ok"])

        open_url.return_value = FakeResponse(b"{}", url="file:///tmp/result")
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            post_form_json("https://example.test/api", {})

    @patch("realty_radar.sources.http.urllib.request.urlopen")
    def test_post_json_validates_redirect_and_size(self, open_url) -> None:
        open_url.return_value = FakeResponse(b'{"ok": true}')
        self.assertTrue(
            post_json(
                "https://example.test/api",
                {"address": "Москва"},
                {"Authorization": "Token test"},
            )["ok"]
        )

        open_url.return_value = FakeResponse(b"{}", url="http://example.test/result")
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            post_json("https://example.test/api", {}, {})

        open_url.return_value = FakeResponse(b"x" * (MAX_RESPONSE_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "10 MiB"):
            post_json("https://example.test/api", {}, {})


if __name__ == "__main__":
    unittest.main()
