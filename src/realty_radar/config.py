from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Sequence

from realty_radar.models import (
    RankingConfig,
    SearchFilters,
    SearchProfile,
)

try:
    import tomllib  # type: ignore
except ImportError:  # pragma: no cover - exercised on Python 3.9/3.10
    tomllib = None  # type: ignore


@dataclass(frozen=True)
class AppSettings:
    database_path: Path
    poll_interval_seconds: int = 300
    log_level: str = "INFO"
    digest_limit: int = 10


@dataclass(frozen=True)
class TelegramSettings:
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    disable_notification: bool = True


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
    profiles: Sequence[SearchProfile]
    sources: Sequence[SourceSettings]
    base_dir: Path


def load_config(path_value: str) -> Config:
    path = Path(path_value).expanduser().resolve()
    with path.open("rb") as config_file:
        if tomllib is not None:
            raw = tomllib.load(config_file)
        else:
            from realty_radar import toml_loader

            raw = toml_loader.loads(config_file.read().decode("utf-8"))
    expanded = _expand_env(raw)
    base_dir = path.parent

    app_raw = dict(expanded.get("app") or {})
    database_path = Path(str(app_raw.get("database_path", "data/realty-radar.db")))
    if not database_path.is_absolute():
        database_path = (base_dir / database_path).resolve()
    app = AppSettings(
        database_path=database_path,
        poll_interval_seconds=max(10, int(app_raw.get("poll_interval_seconds", 300))),
        log_level=str(app_raw.get("log_level", "INFO")).upper(),
        digest_limit=max(1, min(50, int(app_raw.get("digest_limit", 10)))),
    )

    telegram_raw = dict(expanded.get("telegram") or {})
    telegram = TelegramSettings(
        enabled=bool(telegram_raw.get("enabled", False)),
        bot_token=str(telegram_raw.get("bot_token") or ""),
        chat_id=str(telegram_raw.get("chat_id") or ""),
        disable_notification=bool(
            telegram_raw.get("disable_notification", True)
        ),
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
        profiles=tuple(profiles),
        sources=tuple(sources),
        base_dir=base_dir,
    )
    validate_config(config)
    return config


def validate_config(config: Config) -> None:
    errors = []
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
    if config.telegram.enabled:
        if not config.telegram.bot_token:
            errors.append("telegram.bot_token is required when Telegram is enabled")
        if not config.telegram.chat_id:
            errors.append("telegram.chat_id is required when Telegram is enabled")
    if errors:
        raise ValueError("Invalid config: " + "; ".join(errors))


_ENV_PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda match: os.getenv(match.group(1), ""), value)
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    return value

