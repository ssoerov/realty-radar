"""A deliberately small TOML reader for Realty Radar's example config.

Python 3.11+ uses tomllib. This fallback keeps Python 3.9/3.10 installations
dependency-free and supports the subset used by config.example.toml:
tables, arrays of tables, strings, numbers, booleans, arrays and inline tables.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple


def loads(raw: str) -> Dict[str, Any]:
    root: Dict[str, Any] = {}
    current: Dict[str, Any] = root
    for line_number, original in enumerate(raw.splitlines(), start=1):
        line = _strip_comment(original).strip()
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            path = _split_path(line[2:-2].strip())
            current = _append_table(root, path)
            continue
        if line.startswith("[") and line.endswith("]"):
            path = _split_path(line[1:-1].strip())
            current = _get_table(root, path)
            continue
        if "=" not in line:
            raise ValueError("Invalid TOML on line {}".format(line_number))
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError("Missing key on line {}".format(line_number))
        current[key] = _parse_value(value.strip())
    return root


def _strip_comment(line: str) -> str:
    quote = ""
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if char in ("'", '"'):
            if not quote:
                quote = char
            elif quote == char:
                quote = ""
            continue
        if char == "#" and not quote:
            return line[:index]
    return line


def _split_path(value: str) -> List[str]:
    return [part.strip().strip("\"'") for part in value.split(".")]


def _get_table(root: Dict[str, Any], path: List[str]) -> Dict[str, Any]:
    current: Dict[str, Any] = root
    for part in path:
        existing = current.get(part)
        if isinstance(existing, list):
            if not existing:
                existing.append({})
            current = existing[-1]
        elif isinstance(existing, dict):
            current = existing
        elif existing is None:
            child: Dict[str, Any] = {}
            current[part] = child
            current = child
        else:
            raise ValueError("TOML path conflicts at '{}'".format(part))
    return current


def _append_table(root: Dict[str, Any], path: List[str]) -> Dict[str, Any]:
    if not path:
        raise ValueError("Empty array table")
    parent = _get_table(root, path[:-1])
    key = path[-1]
    existing = parent.setdefault(key, [])
    if not isinstance(existing, list):
        raise ValueError("TOML array table conflicts at '{}'".format(key))
    item: Dict[str, Any] = {}
    existing.append(item)
    return item


def _parse_value(value: str) -> Any:
    value = value.strip()
    if not value:
        raise ValueError("Empty TOML value")
    if value.startswith('"') and value.endswith('"'):
        return json.loads(value)
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1]
    if value == "true":
        return True
    if value == "false":
        return False
    if value.startswith("[") and value.endswith("]"):
        return [_parse_value(item) for item in _split_top_level(value[1:-1]) if item]
    if value.startswith("{") and value.endswith("}"):
        result: Dict[str, Any] = {}
        for item in _split_top_level(value[1:-1]):
            key, parsed = item.split("=", 1)
            result[key.strip().strip("\"'")] = _parse_value(parsed)
        return result
    numeric = value.replace("_", "")
    if re.fullmatch(r"[+-]?\d+", numeric):
        return int(numeric)
    if re.fullmatch(r"[+-]?(\d+\.\d*|\d*\.\d+)([eE][+-]?\d+)?", numeric):
        return float(numeric)
    raise ValueError("Unsupported TOML value: {}".format(value))


def _split_top_level(value: str) -> List[str]:
    items: List[str] = []
    start = 0
    depth = 0
    quote = ""
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if char in ("'", '"'):
            if not quote:
                quote = char
            elif quote == char:
                quote = ""
            continue
        if quote:
            continue
        if char in "[{(":
            depth += 1
        elif char in "]})":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(value[start:index].strip())
            start = index + 1
    tail = value[start:].strip()
    if tail:
        items.append(tail)
    return items

