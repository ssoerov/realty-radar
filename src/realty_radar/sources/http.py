from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Mapping

DEFAULT_USER_AGENT = "RealtyRadar/0.3 (+compliance-first feed client)"
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


def read_local_bytes(path: str) -> bytes:
    file_path = Path(path)
    if file_path.stat().st_size > MAX_RESPONSE_BYTES:
        raise ValueError("Local feed exceeds 10 MiB limit")
    return file_path.read_bytes()


def read_bytes(url: str, headers: Mapping[str, str], timeout: int = 20) -> bytes:
    _validate_remote_url(url)
    request_headers: Dict[str, str] = {"User-Agent": DEFAULT_USER_AGENT}
    request_headers.update({str(key): str(value) for key, value in headers.items()})
    request = urllib.request.Request(url, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        _validate_remote_url(response.geturl())
        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) > MAX_RESPONSE_BYTES:
            raise ValueError("Remote feed exceeds 10 MiB limit")
        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError("Remote feed exceeds 10 MiB limit")
        return body


def post_form_json(
    url: str,
    data: Mapping[str, Any],
    timeout: int = 20,
) -> Mapping[str, Any]:
    _validate_remote_url(url)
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
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        _validate_remote_url(response.geturl())
        return json.loads(response.read().decode("utf-8"))


def post_json(
    url: str,
    data: Any,
    headers: Mapping[str, str],
    timeout: int = 20,
) -> Any:
    _validate_remote_url(url)
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    request_headers: Dict[str, str] = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": DEFAULT_USER_AGENT,
    }
    request_headers.update({str(key): str(value) for key, value in headers.items()})
    request = urllib.request.Request(
        url,
        data=body,
        headers=request_headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        _validate_remote_url(response.geturl())
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Remote response exceeds 10 MiB limit")
        return json.loads(raw.decode("utf-8"))


def _validate_remote_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
        return
    raise ValueError("Remote feeds must use HTTPS")
