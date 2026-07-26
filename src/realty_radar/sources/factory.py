from __future__ import annotations

from realty_radar.config import SourceSettings
from realty_radar.sources.base import ListingSource
from realty_radar.sources.json_feed import JsonFeedSource
from realty_radar.sources.rss import RssSource
from realty_radar.sources.telegram import (
    TelegramBotUpdatesSource,
    TelegramExportSource,
)
from realty_radar.sources.yrl import YrlFeedSource


def build_source(settings: SourceSettings) -> ListingSource:
    options = dict(settings.options)
    if settings.kind == "json_feed":
        return JsonFeedSource(settings.id, **options)
    if settings.kind == "rss":
        return RssSource(settings.id, **options)
    if settings.kind == "yrl_feed":
        return YrlFeedSource(settings.id, **options)
    if settings.kind == "telegram_export":
        return TelegramExportSource(settings.id, **options)
    if settings.kind == "telegram_bot_updates":
        return TelegramBotUpdatesSource(settings.id, **options)
    raise ValueError(
        "Unsupported source kind '{}' for '{}'".format(settings.kind, settings.id)
    )
