# Архитектура

## Принципы

1. **Compliance first.** Адаптер получает данные только по согласованному
   техническому каналу. Ядро не знает о CAPTCHA, прокси и браузерной маскировке.
2. **Единый контракт.** Все источники возвращают `SourceBatch`, содержащий
   канонические `Listing` и опциональный cursor.
3. **Сначала правила, затем ML.** Ценовой потолок или запрещённый тип объекта не
   должны компенсироваться высоким score.
4. **Объяснимость.** Каждая карточка показывает итоговый score и лучшие
   компоненты.
5. **At-least-once ingestion, effectively-once notification.** Повторный feed
   безопасен: offer обновляется по `(source, external_id)`, а уведомление
   защищено уникальным `event_key`.

## Один цикл

```text
Source.fetch(cursor)
  │
  ├─ ошибка -> лог + следующий source; cursor не меняется
  │
  └─ SourceBatch
       │
       ├─ Storage.save_listing
       │    ├─ новый fingerprint -> entity + event:new
       │    ├─ новый alias того же fingerprint -> event:duplicate
       │    ├─ меньшая цена существующего offer -> event:price_drop
       │    └─ повтор -> event:unchanged
       │
       ├─ durable event -> SQLite outbox
       │
       ├─ pending events по profile
       │    ├─ coalesce по entity
       │    ├─ apply_filters(profile)
       │    └─ rank_listing(profile)
       │
       ├─ сортировка и digest_limit
       ├─ Notifier.send_digest
       ├─ успешная доставка -> acknowledge events по entity
       └─ run_history: success / degraded / failed
```

Cursor сохраняется только после успешной обработки всего batch. События
сохраняются в SQLite до отправки. Ошибка уведомителя не помечает их
доставленными, поэтому следующий запуск повторяет попытку даже при неизменном
feed. Несколько накопившихся обновлений одного объекта схлопываются в самое
актуальное; после доставки все предшествующие события объекта подтверждаются.

## Данные

SQLite содержит:

- `entities` — физический объект и conservative fingerprint;
- `offers` — объявления/алиасы конкретных источников;
- `source_state` — cursor каждого адаптера;
- `events` — durable outbox новых объектов, обновлений и снижения цены;
- `notifications` — доставленные события по профилям;
- `run_history` — время, статус, счётчики и ошибка каждого цикла.

Представителем entity выбирается активный offer с минимальной ненулевой ценой.
Цена не входит в fingerprint, поэтому её изменение не создаёт новый объект.
Команды `status` и `healthcheck` читают эти данные без сетевых запросов.

## Масштабирование

До нескольких десятков тысяч объявлений SQLite и один процесс достаточны.
Следующий production-tier:

- PostgreSQL вместо SQLite;
- отдельные workers по source;
- очередь ingestion events;
- transactional outbox для Telegram;
- distributed rate limiter по источнику;
- object storage для raw payload при необходимости аудита.

Интерфейсы `ListingSource` и `Notifier` позволяют сделать этот переход без
изменения фильтров и ranking.
