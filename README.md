# Realty Radar

Сервис собирает новые объявления о **покупке** недвижимости из разрешённых
источников, приводит их к единой схеме, отфильтровывает неподходящие варианты,
устраняет дубли, рассчитывает объяснимый рейтинг и присылает подборку в Telegram.

> Статус: pilot-ready MVP 0.3. В проекте намеренно нет обхода CAPTCHA, ротации
> прокси, подмены browser fingerprint и других способов обхода антибот-защиты.

## Что уже работает

- единая модель для квартир, комнат, домов, таунхаусов и участков;
- источники: canonical JSON, RSS, партнёрский YRL XML, Telegram Desktop JSON
  export и live `channel_post` через Telegram Bot API;
- независимые профили поиска с разными фильтрами и весами;
- фильтры по цене, комнатам, площади, городу, району, году дома, этажу,
  времени до транспорта, типу продавца и ключевым словам;
- консервативная дедупликация одного объекта между разными площадками;
- отдельное событие при снижении цены и более дешёвом дубле с другой площадки;
- durable outbox: неуспешная Telegram-доставка повторяется в следующем цикле;
- конфигурируемые regex-шаблоны для форматов конкретных Telegram-каналов;
- DaData-геокодирование с кэшем, ближайшим метро, расстоянием и оценкой пешего
  времени;
- web-панель для профилей и feedback `нравится / не подходит / скрыть / видел`;
- детерминированный персональный reranker с безопасным cold start;
- SQLite для одного процесса или PostgreSQL и durable job queue с
  `FOR UPDATE SKIP LOCKED` для нескольких workers;
- история запусков и команды диагностики `doctor`, `status`, `healthcheck`;
- рейтинг 0–100 с объяснением сильных сторон;
- Telegram HTML digest, Docker и GitHub Actions;
- для SQLite-режима нет обязательных runtime-зависимостей вне стандартной
  библиотеки Python.

```text
официальный API / YRL ──┐
RSS / canonical JSON ───┼─> адаптеры ─> Listing ─> геокодирование
Telegram export/live ───┘                         │
                                                  ├─> SQLite / PostgreSQL
                                                  ├─> фильтры + reranker
                                                  └─> Telegram + web feedback
```

## Быстрый старт

Нужен Python 3.9+.

```bash
cp config.example.toml config.toml
make test
make demo
```

`make demo` читает три тестовых объявления, оставляет два подходящих и печатает
ранжированную подборку. Для постоянного запуска:

```bash
make run
```

Или через Docker:

```bash
cp config.example.toml config.toml
cp .env.example .env
docker compose up --build -d
```

SQLite хранится в Docker volume. Интервал опроса задаётся в
`app.poll_interval_seconds`; минимальное значение — 10 секунд.

Проверить конфигурацию, адаптеры и базу без сетевых запросов:

```bash
realty-radar doctor --config config.toml
realty-radar status --config config.toml
realty-radar status --config config.toml --json
realty-radar healthcheck --config config.toml
```

`healthcheck` возвращает ненулевой exit code, если база недоступна, завершённых
циклов ещё не было, последний цикл завершился ошибкой или устарел относительно
`app.health_max_age_seconds`. Состояние `degraded` сохраняется при ошибке
отдельного source или доставки, но считается живым: остальные источники
продолжают работать.

## Telegram-доставка

1. Создайте бота у `@BotFather`.
2. Добавьте бота в чат, куда будут приходить подборки.
3. Скопируйте `.env.example` в `.env` и задайте `TELEGRAM_BOT_TOKEN` и
   `TELEGRAM_CHAT_ID`.
4. В `config.toml` установите `telegram.enabled = true`.

Для live-чтения постов Telegram используется отдельный source
`telegram_bot_updates`. Bot API присылает `channel_post` только для каналов,
доступных боту; он не является API чтения произвольной истории публичных
каналов. Формат update описан в
[официальной документации Telegram](https://core.telegram.org/bots/api#update).
Для начальной загрузки истории предусмотрен импорт JSON, экспортированного из
Telegram Desktop.

Для стабильного, но нестандартного формата канала задайте на source
`parser_patterns` и при необходимости `parser_multipliers`. Шаблоны работают
поверх общего эвристического parser: поле меняется только при успешном
совпадении и преобразовании. Поддерживаемые поля и пример конфигурации описаны
в [docs/sources.md](docs/sources.md).

## Подключение площадок

Сервис не привязан к HTML конкретного сайта. Для Циан, Авито, Домклик,
Яндекс Недвижимости и других площадок рекомендуемый порядок такой:

1. официальный API или партнёрский доступ;
2. согласованный XML/JSON/RSS-фид;
3. уведомления самой площадки, преобразованные вашим интеграционным слоем в
   canonical JSON;
4. HTML-адаптер — только если правила и `robots.txt` источника это разрешают.

Так платформа остаётся устойчивой к изменениям верстки и не превращается в
гонку с антиботом. Текущая матрица интеграций и правила добавления источника
описаны в [docs/sources.md](docs/sources.md).
Приоритет пилота, точные заявки и незакрытые внешние approvals находятся в
[docs/source-access.md](docs/source-access.md).

Точный статус каналов доступа и действие владельца аккаунта выводятся командой:

```bash
realty-radar source-access
realty-radar source-access --json
```

В реестре ЦИАН, Авито и Домклик помечены как требующие договора или
подтверждённого scope; YRL Яндекс Недвижимости — как фид публикации собственного
инвентаря, а не публичный API покупательского поиска. Нельзя считать доступ
полученным, пока площадка не выдала credentials и письменные условия.

### Canonical JSON

Минимальный feed:

```json
[
  {
    "external_id": "offer-42",
    "url": "https://partner.example/offers/42",
    "title": "2-комнатная квартира",
    "deal_type": "purchase",
    "property_type": "flat",
    "city": "Москва",
    "district": "Раменки",
    "address": "Мичуринский проспект, 21",
    "price": 21900000,
    "currency": "RUB",
    "rooms": 2,
    "area": 58.4,
    "floor": 8,
    "floors_total": 17,
    "published_at": "2026-07-26T08:30:00+03:00"
  }
]
```

Feed также может быть объектом `{"listings": [...], "cursor": "..."}`. Полная
схема — в [docs/canonical-schema.md](docs/canonical-schema.md).

## Профили и ранжирование

Жёсткие фильтры выполняются первыми. Не прошедшее хотя бы один фильтр объявление
не попадает в рейтинг. Затем шесть компонентов оцениваются от 0 до 100:

- цена;
- площадь;
- приоритет района;
- время до транспорта;
- свежесть;
- цена за квадратный метр.

Веса задаются отдельно для каждого профиля. Итог нормализуется, поэтому веса не
обязаны суммироваться ровно в 1. Один и тот же объект с одинаковым адресом,
комнатностью, округлённой площадью и этажом объединяется между источниками.
Если адреса и координат нет, дедупликация намеренно остаётся внутри источника,
чтобы не склеить разные квартиры.

### Геокодирование и метро

DaData подключается через переменные `DADATA_API_KEY` и `DADATA_SECRET_KEY`.
Ответ кэшируется по нормализованному адресу. Координаты, район, ближайшее метро,
линия и расстояние сохраняются в `attributes`; если источник не дал
`transit_minutes`, они оцениваются по `walking_speed_kmh`.

```toml
[geocoding]
enabled = true
provider = "dadata"
api_key = "${DADATA_API_KEY}"
secret_key = "${DADATA_SECRET_KEY}"
async_mode = true
walking_speed_kmh = 4.8
```

В `async_mode` pipeline ставит незнакомые адреса в durable queue. Запустите
`realty-radar worker --config config.toml`; закэшированные адреса затем
обогащаются без повторного API-вызова.

### Web feedback и персонализация

```bash
realty-radar web --config config.toml
# открыть http://127.0.0.1:8080
```

Панель показывает только объекты, прошедшие фильтры выбранного профиля, и
сортирует их тем же объяснимым ranking. Feedback ставит задачу переобучения в
очередь. Модель начинает влиять на score только после `min_samples` и наличия
как положительных, так и отрицательных примеров; влияние плавно ограничено
`max_blend`. Принудительное обучение: `realty-radar train --config config.toml`.

По умолчанию web слушает только loopback. Для внешнего host конфигурация требует
admin token длиной не менее 16 символов; публичную экспозицию следует делать
через HTTPS reverse proxy с передачей `Authorization: Bearer …`.

## PostgreSQL и workers

SQLite остаётся простым вариантом для пилота. Для роста установите extra и
задайте DSN:

```bash
python -m pip install ".[postgres]"
export DATABASE_URL="postgresql://realty_radar:strong-password@db/realty_radar"
realty-radar run --config config.toml
realty-radar worker --config config.toml
```

Все процессы должны использовать один `DATABASE_URL`. Queue выдаёт lease
транзакционно; PostgreSQL workers используют `FOR UPDATE SKIP LOCKED`,
просроченные lease возвращаются в очередь, ошибки получают exponential backoff,
а после `max_attempts` задача переходит в `failed`.

Compose-пилот с PostgreSQL, web и worker:

```bash
# Сначала задайте REALTY_RADAR_ADMIN_TOKEN (не короче 16 символов) в .env.
DATABASE_URL=postgresql://realty_radar:realty_radar@postgres:5432/realty_radar \
  docker compose --profile postgres --profile web --profile worker up --build -d
```

## Структура

```text
src/realty_radar/
├── config.py       # TOML + переменные окружения
├── database.py     # совместимость SQLite/PostgreSQL
├── filters.py      # обязательные условия
├── geocoding.py    # DaData, метро и кэш
├── models.py       # каноническая доменная модель
├── personalization.py # feedback reranker
├── pipeline.py     # один цикл обработки
├── ranking.py      # объяснимый score
├── storage.py      # БД, дубли, feedback, queue
├── web.py          # profile/feedback dashboard
├── worker.py       # durable background jobs
├── notifiers/      # Telegram и console
└── sources/        # JSON, RSS, YRL, Telegram
```

Подробная схема потоков и границы модулей — в
[docs/architecture.md](docs/architecture.md).
Матрица проверенных сценариев и известные границы MVP — в
[docs/validation.md](docs/validation.md).

## Безопасность и эксплуатация

- секреты передаются через окружение и не коммитятся;
- удалённые feeds должны использовать HTTPS;
- токен source-бота лучше отделять от delivery-бота;
- перед подключением площадки зафиксируйте основание доступа и rate limit;
- входные данные считаются недоверенными, Telegram-сообщения экранируются перед
  отправкой в HTML;
- резервируйте SQLite-файл либо PostgreSQL volume и проверяйте восстановление;
- web на внешнем интерфейсе требует HTTPS reverse proxy и сильный bearer token.

## Следующие этапы

Приоритеты и критерии готовности зафиксированы в [ROADMAP.md](ROADMAP.md).
Ближайший продуктовый шаг теперь не разработка инфраструктуры, а production
pilot: получить credentials у одного поставщика, подключить 1–2 разрешённых
Telegram-канала и семь дней измерять precision@10, задержку и ошибки.
