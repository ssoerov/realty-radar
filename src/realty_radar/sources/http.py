from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any, Dict, Mapping


DEFAULT_USER_AGENT = "RealtyRadar/0.1 (+compliance-first feed client)"


def read_bytes(url: str, headers: Mapping[str, str], timeout: int = 20) -> bytes:
    _validate_remote_url(url)
    request_headers: Dict[str, str] = {"User-Agent": DEFAULT_USER_AGENT}
    request_headers.update({str(key): str(value) for key, value in headers.items()})
    request = urllib.request.Request(url, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def post_form_json(
    url: str,
    data: Mapping[str, Any],
    timeout: int = 20,
) -> Mapping[str, Any]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": DEFAULT_USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _validate_remote_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
        return
    raise ValueError("Remote feeds must use HTTPS")
