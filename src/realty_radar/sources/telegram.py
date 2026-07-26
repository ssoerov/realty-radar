from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence

from realty_radar.models import Listing, SourceBatch
from realty_radar.sources.base import ListingSource
from realty_radar.sources.http import post_form_json, read_local_bytes
from realty_radar.sources.text_parser import ParserOverrides, parse_listing_text


class TelegramExportSource(ListingSource):
    def __init__(
        self,
        source_id: str,
        path: str,
        channel: str = "",
        chat_name: str = "",
        default_city: str = "",
        parser_patterns: Optional[Mapping[str, str]] = None,
        parser_multipliers: Optional[Mapping[str, float]] = None,
    ):
        super().__init__(source_id)
        self.path = path
        self.channel = channel.lstrip("@")
        self.chat_name = chat_name
        self.default_city = default_city
        self.parser_overrides = ParserOverrides(parser_patterns, parser_multipliers)

    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        payload = json.loads(read_local_bytes(self.path).decode("utf-8"))
        messages = _extract_export_messages(payload, self.chat_name)
        after = int(cursor) if cursor else -1
        listings = []
        highest = after
        for message in messages:
            message_id = int(message.get("id") or 0)
            highest = max(highest, message_id)
            if message_id <= after or message.get("type") != "message":
                continue
            text = _flatten_export_text(message.get("text"))
            if not text.strip():
                continue
            url = (
                "https://t.me/{}/{}".format(self.channel, message_id)
                if self.channel
                else ""
            )
            parsed = parse_listing_text(
                text=text,
                external_id=str(message_id),
                source_url=url,
                default_city=self.default_city,
                published_at=message.get("date_unixtime") or message.get("date"),
                parser_overrides=self.parser_overrides,
            )
            listings.append(
                Listing.from_mapping(
                    parsed, source=self.source_id, default_city=self.default_city
                )
            )
        next_cursor = str(highest) if highest >= 0 else cursor
        return SourceBatch(listings=tuple(listings), cursor=next_cursor)


class TelegramBotUpdatesSource(ListingSource):
    def __init__(
        self,
        source_id: str,
        bot_token: str,
        channels: Sequence[str],
        default_city: str = "",
        parser_patterns: Optional[Mapping[str, str]] = None,
        parser_multipliers: Optional[Mapping[str, float]] = None,
    ):
        super().__init__(source_id)
        if not bot_token:
            raise ValueError("Telegram source bot token is empty")
        self.bot_token = bot_token
        self.channels = {str(item).casefold().lstrip("@") for item in channels}
        self.default_city = default_city
        self.parser_overrides = ParserOverrides(parser_patterns, parser_multipliers)

    def fetch(self, cursor: Optional[str] = None) -> SourceBatch:
        params: Dict[str, Any] = {
            "timeout": 0,
            "allowed_updates": json.dumps(["channel_post"]),
        }
        if cursor is not None:
            params["offset"] = int(cursor) + 1
        try:
            payload = post_form_json(
                "https://api.telegram.org/bot{}/getUpdates".format(self.bot_token),
                params,
            )
        except Exception:
            raise RuntimeError("Telegram source request failed") from None
        if not payload.get("ok"):
            raise RuntimeError("Telegram Bot API returned ok=false")
        listings = []
        highest = int(cursor) if cursor else -1
        for update in payload.get("result") or []:
            update_id = int(update.get("update_id") or 0)
            highest = max(highest, update_id)
            post = update.get("channel_post") or {}
            chat = post.get("chat") or {}
            username = str(chat.get("username") or "").casefold()
            chat_id = str(chat.get("id") or "")
            if (
                self.channels
                and username not in self.channels
                and chat_id not in self.channels
            ):
                continue
            text = str(post.get("text") or post.get("caption") or "")
            if not text.strip():
                continue
            message_id = int(post.get("message_id") or 0)
            url = "https://t.me/{}/{}".format(username, message_id) if username else ""
            parsed = parse_listing_text(
                text=text,
                external_id="{}:{}".format(chat_id, message_id),
                source_url=url,
                default_city=self.default_city,
                published_at=post.get("date"),
                parser_overrides=self.parser_overrides,
            )
            listings.append(
                Listing.from_mapping(
                    parsed, source=self.source_id, default_city=self.default_city
                )
            )
        next_cursor = str(highest) if highest >= 0 else cursor
        return SourceBatch(listings=tuple(listings), cursor=next_cursor)


def _extract_export_messages(
    payload: Any, chat_name: str = ""
) -> List[Mapping[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("messages"), list):
        return payload["messages"]
    chats = (
        payload.get("chats", {}).get("list", []) if isinstance(payload, dict) else []
    )
    valid_chats = [chat for chat in chats if isinstance(chat, dict)]
    if chat_name:
        valid_chats = [
            chat
            for chat in valid_chats
            if str(chat.get("name") or "").casefold() == chat_name.casefold()
        ]
        if not valid_chats:
            raise ValueError(
                "Telegram export does not contain chat '{}'".format(chat_name)
            )
    elif len(valid_chats) > 1:
        raise ValueError(
            "Full Telegram export contains multiple chats; set source.chat_name"
        )
    if not valid_chats:
        return []
    return list(valid_chats[0].get("messages") or [])


def _flatten_export_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
        return "".join(parts)
    return ""
