from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from realty_radar.models import (
    RankingConfig,
    SearchFilters,
    SearchProfile,
)
from realty_radar.parser_rules import (
    MAX_PARSER_PATTERN_LENGTH,
    PARSER_FIELDS,
    PARSER_FLOAT_FIELDS,
    PARSER_INTEGER_FIELDS,
)

try:
    import tomllib as _tomllib  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - exercised on Python 3.9/3.10
    _tomllib = None


@dataclass(frozen=True)
class AppSettings:
    database_path: Path
    database_url: str = ""
    poll_interval_seconds: int = 300
    log_level: str = "INFO"
    digest_limit: int = 10
    health_max_age_seconds: int = 900


@dataclass(frozen=True)
class TelegramSettings:
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    disable_notification: bool = True


@dataclass(frozen=True)
class GeocodingSettings:
    enabled: bool = False
    provider: str = "dadata"
    api_key: str = ""
    secret_key: str = ""
    async_mode: bool = False
    walking_speed_kmh: float = 4.8


@dataclass(frozen=True)
class WebSettings:
    host: str = "127.0.0.1"
    port: int = 8080
    admin_token: str = ""


@dataclass(frozen=True)
class PersonalizationSettings:
    enabled: bool = True
    min_samples: int = 6
    max_blend: float = 0.35
    learning_rate: float = 0.15
    epochs: int = 200


@dataclass(frozen=True)
class QueueSettings:
    poll_interval_seconds: float = 2.0
    lease_seconds: int = 60
    max_attempts: int = 5


@dataclass(frozen=True)
class SourceSettings:
    id: str
    kind: str
    enabled: bool = True
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    app: AppSettings
    telegram: TelegramSettings
    geocoding: GeocodingSettings
    web: WebSettings
    personalization: PersonalizationSettings
    queue: QueueSettings
    profiles: Sequence[SearchProfile]
    sources: Sequence[SourceSettings]
    base_dir: Path


def load_config(path_value: str) -> Config:
    path = Path(path_value).expanduser().resolve()
    with path.open("rb") as config_file:
        if _tomllib is not None:
            raw = _tomllib.load(config_file)
        else:
            from realty_radar import toml_loader

            raw = toml_loader.loads(config_file.read().decode("utf-8"))
    expanded = _expand_env(raw)
    base_dir = path.parent

    app_raw = dict(expanded.get("app") or {})
    database_path = Path(str(app_raw.get("database_path", "data/realty-radar.db")))
    if not database_path.is_absolute():
        database_path = (base_dir / database_path).resolve()
    poll_interval_seconds = max(10, int(app_raw.get("poll_interval_seconds", 300)))
    app = AppSettings(
        database_path=database_path,
        database_url=str(app_raw.get("database_url") or ""),
        poll_interval_seconds=poll_interval_seconds,
        log_level=str(app_raw.get("log_level", "INFO")).upper(),
        digest_limit=max(1, min(50, int(app_raw.get("digest_limit", 10)))),
        health_max_age_seconds=int(
            app_raw.get(
                "health_max_age_seconds",
                max(60, poll_interval_seconds * 3),
            )
        ),
    )

    telegram_raw = dict(expanded.get("telegram") or {})
    telegram = TelegramSettings(
        enabled=bool(telegram_raw.get("enabled", False)),
        bot_token=str(telegram_raw.get("bot_token") or ""),
        chat_id=str(telegram_raw.get("chat_id") or ""),
        disable_notification=bool(telegram_raw.get("disable_notification", True)),
    )

    geocoding_raw = dict(expanded.get("geocoding") or {})
    geocoding = GeocodingSettings(
        enabled=bool(geocoding_raw.get("enabled", False)),
        provider=str(geocoding_raw.get("provider") or "dadata").lower(),
        api_key=str(geocoding_raw.get("api_key") or ""),
        secret_key=str(geocoding_raw.get("secret_key") or ""),
        async_mode=bool(geocoding_raw.get("async_mode", False)),
        walking_speed_kmh=float(geocoding_raw.get("walking_speed_kmh", 4.8)),
    )

    web_raw = dict(expanded.get("web") or {})
    web = WebSettings(
        host=str(web_raw.get("host") or "127.0.0.1"),
        port=int(web_raw.get("port", 8080)),
        admin_token=str(web_raw.get("admin_token") or ""),
    )

    personalization_raw = dict(expanded.get("personalization") or {})
    personalization = PersonalizationSettings(
        enabled=bool(personalization_raw.get("enabled", True)),
        min_samples=int(personalization_raw.get("min_samples", 6)),
        max_blend=float(personalization_raw.get("max_blend", 0.35)),
        learning_rate=float(personalization_raw.get("learning_rate", 0.15)),
        epochs=int(personalization_raw.get("epochs", 200)),
    )

    queue_raw = dict(expanded.get("queue") or {})
    queue = QueueSettings(
        poll_interval_seconds=float(queue_raw.get("poll_interval_seconds", 2.0)),
        lease_seconds=int(queue_raw.get("lease_seconds", 60)),
        max_attempts=int(queue_raw.get("max_attempts", 5)),
    )

    profiles = []
    for item in expanded.get("profiles", []):
        profile = dict(item)
        profiles.append(
            SearchProfile(
                id=str(profile["id"]),
                name=str(profile.get("name") or profile["id"]),
                enabled=bool(profile.get("enabled", True)),
                filters=SearchFilters.from_mapping(profile.get("filters") or {}),
                ranking=RankingConfig.from_mapping(profile.get("ranking") or {}),
            )
        )

    sources = []
    for item in expanded.get("sources", []):
        source = dict(item)
        source_id = str(source.pop("id"))
        kind = str(source.pop("kind"))
        enabled = bool(source.pop("enabled", True))
        for path_key in ("path",):
            if path_key in source:
                candidate = Path(str(source[path_key]))
                if not candidate.is_absolute():
                    source[path_key] = str((base_dir / candidate).resolve())
        sources.append(
            SourceSettings(
                id=source_id,
                kind=kind,
                enabled=enabled,
                options=source,
            )
        )

    config = Config(
        app=app,
        telegram=telegram,
        geocoding=geocoding,
        web=web,
        personalization=personalization,
        queue=queue,
        profiles=tuple(profiles),
        sources=tuple(sources),
        base_dir=base_dir,
    )
    validate_config(config)
    return config


def validate_config(config: Config) -> None:
    errors = []
    if config.app.health_max_age_seconds <= 0:
        errors.append("app.health_max_age_seconds must be positive")
    if config.app.database_url and not config.app.database_url.startswith(
        ("postgresql://", "postgres://")
    ):
        errors.append("app.database_url must use postgresql://")
    if config.geocoding.provider != "dadata":
        errors.append("geocoding.provider must be 'dadata'")
    if config.geocoding.enabled and (
        not config.geocoding.api_key or not config.geocoding.secret_key
    ):
        errors.append(
            "geocoding.api_key and geocoding.secret_key are required when enabled"
        )
    if (
        not math.isfinite(config.geocoding.walking_speed_kmh)
        or config.geocoding.walking_speed_kmh <= 0
    ):
        errors.append("geocoding.walking_speed_kmh must be finite and positive")
    if not 1 <= config.web.port <= 65535:
        errors.append("web.port must be between 1 and 65535")
    if (
        config.web.host not in ("127.0.0.1", "localhost", "::1")
        and len(config.web.admin_token) < 16
    ):
        errors.append(
            "web.admin_token must contain at least 16 characters for non-loopback host"
        )
    if config.personalization.min_samples < 2:
        errors.append("personalization.min_samples must be at least 2")
    if not 0 <= config.personalization.max_blend <= 1:
        errors.append("personalization.max_blend must be between 0 and 1")
    if (
        not math.isfinite(config.personalization.learning_rate)
        or config.personalization.learning_rate <= 0
    ):
        errors.append("personalization.learning_rate must be finite and positive")
    if config.personalization.epochs < 1:
        errors.append("personalization.epochs must be positive")
    if (
        config.queue.poll_interval_seconds <= 0
        or config.queue.lease_seconds <= 0
        or config.queue.max_attempts <= 0
    ):
        errors.append("queue intervals, lease and max_attempts must be positive")
    enabled_profiles = [profile for profile in config.profiles if profile.enabled]
    enabled_sources = [source for source in config.sources if source.enabled]
    if not enabled_profiles:
        errors.append("at least one enabled profile is required")
    if not enabled_sources:
        errors.append("at least one enabled source is required")
    if len({profile.id for profile in config.profiles}) != len(config.profiles):
        errors.append("profile ids must be unique")
    if len({source.id for source in config.sources}) != len(config.sources):
        errors.append("source ids must be unique")
    for profile in config.profiles:
        prefix = "profile '{}'".format(profile.id or "<empty>")
        if not profile.id.strip():
            errors.append("profile id must not be empty")
        filters = profile.filters
        _validate_range(errors, prefix, "price", filters.price_min, filters.price_max)
        _validate_range(errors, prefix, "area", filters.area_min, filters.area_max)
        _validate_range(errors, prefix, "year", filters.year_min, filters.year_max)
        if any(room < 0 for room in filters.rooms):
            errors.append("{} rooms must be non-negative".format(prefix))
        if filters.max_transit_minutes is not None and filters.max_transit_minutes < 0:
            errors.append("{} max_transit_minutes must be non-negative".format(prefix))
        if filters.year_min is not None and filters.year_min < 1700:
            errors.append("{} year_min is implausible".format(prefix))
        if (
            filters.year_max is not None
            and filters.year_max > datetime.now(timezone.utc).year + 10
        ):
            errors.append("{} year_max is implausible".format(prefix))
        for name, weight in profile.ranking.weights.items():
            if not math.isfinite(weight) or weight < 0:
                errors.append(
                    "{} ranking weight '{}' must be finite and non-negative".format(
                        prefix, name
                    )
                )
        for name, value in (
            ("target_price", profile.ranking.target_price),
            ("target_area", profile.ranking.target_area),
            ("target_price_per_sqm", profile.ranking.target_price_per_sqm),
        ):
            if value is not None and value <= 0:
                errors.append("{} {} must be positive".format(prefix, name))
        if profile.ranking.freshness_half_life_hours <= 0:
            errors.append(
                "{} freshness_half_life_hours must be positive".format(prefix)
            )

    allowed_kinds = {
        "json_feed",
        "rss",
        "yrl_feed",
        "telegram_export",
        "telegram_bot_updates",
    }
    for source in config.sources:
        prefix = "source '{}'".format(source.id or "<empty>")
        if not source.id.strip():
            errors.append("source id must not be empty")
        if source.kind not in allowed_kinds:
            errors.append("{} has unsupported kind '{}'".format(prefix, source.kind))
            continue
        options = source.options
        if source.kind in ("json_feed", "rss", "yrl_feed"):
            path = str(options.get("path") or "")
            url = str(options.get("url") or "")
            if bool(path) == bool(url):
                errors.append("{} requires exactly one of path or url".format(prefix))
            if path and not Path(path).is_file():
                errors.append("{} path does not exist: {}".format(prefix, path))
            if url and not _is_safe_feed_url(url):
                errors.append("{} remote URL must use HTTPS".format(prefix))
            headers = options.get("headers", {})
            if headers is not None and not isinstance(headers, dict):
                errors.append("{} headers must be an inline table".format(prefix))
        elif source.kind == "telegram_export":
            path = str(options.get("path") or "")
            if not path or not Path(path).is_file():
                errors.append("{} export path must exist".format(prefix))
        elif source.kind == "telegram_bot_updates":
            if not str(options.get("bot_token") or ""):
                errors.append("{} bot_token is required".format(prefix))
            channels = options.get("channels")
            if not isinstance(channels, list) or not channels:
                errors.append("{} channels must be a non-empty array".format(prefix))
        if source.kind in ("telegram_export", "telegram_bot_updates"):
            _validate_parser_options(errors, prefix, options)
    if config.telegram.enabled:
        if not config.telegram.bot_token:
            errors.append("telegram.bot_token is required when Telegram is enabled")
        if not config.telegram.chat_id:
            errors.append("telegram.chat_id is required when Telegram is enabled")
    if errors:
        raise ValueError("Invalid config: " + "; ".join(errors))


def _validate_range(
    errors: list,
    prefix: str,
    name: str,
    minimum: Any,
    maximum: Any,
) -> None:
    if minimum is not None and minimum < 0:
        errors.append("{} {}_min must be non-negative".format(prefix, name))
    if maximum is not None and maximum < 0:
        errors.append("{} {}_max must be non-negative".format(prefix, name))
    if minimum is not None and maximum is not None and minimum > maximum:
        errors.append("{} {}_min exceeds {}_max".format(prefix, name, name))


def _is_safe_feed_url(value: str) -> bool:
    parsed = urlparse(value)
    if parsed.scheme == "https":
        return bool(parsed.netloc)
    return parsed.scheme == "http" and parsed.hostname in (
        "localhost",
        "127.0.0.1",
        "::1",
    )


def _validate_parser_options(
    errors: list,
    prefix: str,
    options: Mapping[str, Any],
) -> None:
    patterns = options.get("parser_patterns", {})
    multipliers = options.get("parser_multipliers", {})
    if not isinstance(patterns, dict):
        errors.append("{} parser_patterns must be an inline table".format(prefix))
        patterns = {}
    if not isinstance(multipliers, dict):
        errors.append("{} parser_multipliers must be an inline table".format(prefix))
        multipliers = {}
    for parser_field, pattern_value in patterns.items():
        if not isinstance(pattern_value, str):
            errors.append(
                "{} parser pattern '{}' must be a string".format(prefix, parser_field)
            )
            continue
        pattern = str(pattern_value)
        if parser_field not in PARSER_FIELDS:
            errors.append(
                "{} parser field '{}' is unsupported".format(prefix, parser_field)
            )
            continue
        if len(pattern) > MAX_PARSER_PATTERN_LENGTH:
            errors.append(
                "{} parser pattern '{}' exceeds {} characters".format(
                    prefix, parser_field, MAX_PARSER_PATTERN_LENGTH
                )
            )
            continue
        try:
            compiled = re.compile(pattern, re.IGNORECASE | re.MULTILINE)
        except re.error as exc:
            errors.append(
                "{} parser pattern '{}' is invalid: {}".format(
                    prefix, parser_field, exc
                )
            )
            continue
        if compiled.groups < 1:
            errors.append(
                "{} parser pattern '{}' must contain a capture group".format(
                    prefix, parser_field
                )
            )
    numeric_fields = PARSER_INTEGER_FIELDS | PARSER_FLOAT_FIELDS
    for parser_field, value in multipliers.items():
        if parser_field not in numeric_fields:
            errors.append(
                "{} parser multiplier field '{}' is unsupported".format(
                    prefix, parser_field
                )
            )
            continue
        if parser_field not in patterns:
            errors.append(
                "{} parser multiplier '{}' requires a matching parser pattern".format(
                    prefix, parser_field
                )
            )
        try:
            multiplier = float(value)
        except (TypeError, ValueError):
            multiplier = math.nan
        if not math.isfinite(multiplier) or multiplier <= 0:
            errors.append(
                "{} parser multiplier '{}' must be finite and positive".format(
                    prefix, parser_field
                )
            )


_ENV_PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda match: os.getenv(match.group(1), ""), value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    return value
