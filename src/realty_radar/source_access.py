from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class SourceAccess:
    id: str
    service: str
    status: str
    supported_channel: str
    next_action: str
    official_url: str
    ingestion_kind: str

    def to_mapping(self) -> Mapping[str, Any]:
        return asdict(self)


SOURCE_ACCESS_REGISTRY: Sequence[SourceAccess] = (
    SourceAccess(
        id="telegram",
        service="Telegram",
        status="ready",
        supported_channel="Bot API channel_post или экспорт владельца",
        next_action="Добавить source-бота в выбранные каналы и собрать fixtures",
        official_url="https://core.telegram.org/bots/api#update",
        ingestion_kind="telegram_bot_updates / telegram_export",
    ),
    SourceAccess(
        id="cian",
        service="ЦИАН",
        status="requires_contract",
        supported_channel="API-ключ для согласованных методов аккаунта/CRM",
        next_action="Написать import@cian.ru: тема ACCESS KEY, название агентства и требуемые методы",
        official_url="https://public-api.cian.ru/docs/latest",
        ingestion_kind="canonical gateway после подтверждения scope",
    ),
    SourceAccess(
        id="avito",
        service="Авито",
        status="requires_contract",
        supported_channel="API для бизнеса и разрешённая автозагрузка",
        next_action="Запросить доступ в кабинете разработчика и подтвердить право читать подборку",
        official_url="https://developers.avito.ru/",
        ingestion_kind="canonical gateway после подтверждения scope",
    ),
    SourceAccess(
        id="domclick",
        service="Домклик",
        status="requires_contract",
        supported_channel="Домклик PRO / партнёрский XML-фид",
        next_action="Запросить у менеджера Домклик PRO выдачу или обратный feed для покупательского сценария",
        official_url="https://pro.domclick.ru/",
        ingestion_kind="yrl_feed или canonical gateway",
    ),
    SourceAccess(
        id="yandex_realty",
        service="Яндекс Недвижимость",
        status="outbound_feed_only",
        supported_channel="YRL XML для собственного инвентаря",
        next_action="Получить разрешённую ссылку YRL; публичным API поиска этот фид не является",
        official_url="https://yandex.ru/support/realty/ru/feed/",
        ingestion_kind="yrl_feed",
    ),
)


def source_access_payload() -> Sequence[Mapping[str, Any]]:
    return tuple(item.to_mapping() for item in SOURCE_ACCESS_REGISTRY)
