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
       ├─ GeocodingService
       │    ├─ cache hit -> coordinates + nearest metro
       │    └─ async miss -> durable geocode_listing job
       │
       ├─ Storage.save_listing
       │    ├─ новый fingerprint -> entity + event:new
       │    ├─ новый alias того же fingerprint -> event:duplicate
       │    ├─ меньшая цена существующего offer -> event:price_drop
       │    └─ повтор -> event:unchanged
       │
       ├─ durable event -> database outbox
       │
       ├─ pending events по profile
       │    ├─ coalesce по entity
       │    ├─ apply_filters(profile)
       │    ├─ rank_listing(profile)
       │    └─ PersonalizedRanker (только зрелая модель)
       │
       ├─ сортировка и digest_limit
       ├─ Notifier.send_digest / web dashboard
       ├─ успешная доставка -> acknowledge events по entity
       └─ run_history: success / degraded / failed
```

Cursor сохраняется только после успешной обработки всего batch. События
сохраняются в базе до отправки. Ошибка уведомителя не помечает их
доставленными, поэтому следующий запуск повторяет попытку даже при неизменном
feed. Несколько накопившихся обновлений одного объекта схлопываются в самое
актуальное; после доставки все предшествующие события объекта подтверждаются.

## Данные и обратная связь

SQLite или PostgreSQL содержат:

- `entities` — физический объект и conservative fingerprint;
- `offers` — объявления/алиасы конкретных источников;
- `source_state` — cursor каждого адаптера;
- `events` — durable outbox новых объектов, обновлений и снижения цены;
- `notifications` — доставленные события по профилям;
- `run_history` — время, статус, счётчики и ошибка каждого цикла.
- `geocode_cache` — адресный ключ и нормализованный ответ провайдера;
- `profile_overrides` — профили, отредактированные через web;
- `feedback` — последняя явная реакция пользователя на entity в профиле;
- `ranking_models` — веса, число примеров и время обучения;
- `jobs` — фоновые задачи, lease, retry/backoff и terminal failure.

Представителем entity выбирается активный offer с минимальной ненулевой ценой.
Цена не входит в fingerprint, поэтому её изменение не создаёт новый объект.
Команды `status` и `healthcheck` читают эти данные без сетевых запросов.

Reranker обучается на компонентах базового score. `like` — положительный класс,
`dislike` и `hide` — отрицательный, `seen` не обучает модель. До минимального
числа примеров и двух классов используется только ручной ranking. После cold
start персональный score смешивается с базовым постепенно и не может превысить
`max_blend`.

## Web и фоновые задачи

Web-панель не меняет TOML: она хранит overrides в общей базе, поэтому pipeline
читает актуальные профили на каждом цикле. POST-формы ограничены по размеру,
защищены CSRF/Origin-проверкой, HTML экранируется, небезопасные внешние URL не
становятся ссылками. Loopback разрешён без токена; внешний bind требует bearer
token и предполагает TLS reverse proxy.

Queue реализует at-least-once processing. Задача сначала получает lease;
успешный worker завершает её, ошибка возвращает в очередь с exponential
backoff, просроченный lease может забрать другой worker. Активный `dedupe_key`
защищает от параллельных дубликатов, но после завершения новую задачу с тем же
ключом можно поставить снова. В PostgreSQL consumer использует
`FOR UPDATE SKIP LOCKED`.

## Масштабирование

До нескольких десятков тысяч объявлений SQLite и один процесс достаточны.
Текущий следующий tier уже поддерживает PostgreSQL и несколько workers. Дальше:

- отдельные workers по source;
- transactional outbox для Telegram;
- distributed rate limiter по источнику;
- object storage для raw payload при необходимости аудита.

Интерфейсы `ListingSource` и `Notifier` позволяют сделать этот переход без
изменения фильтров и ranking.
