# Каноническая схема объявления

Все денежные значения передаются целым числом в минимальной единице валюты.
MVP принимает в подборку только `RUB`.

| Поле | Тип | Обязательное | Назначение |
|---|---:|:---:|---|
| `external_id` | string | да* | ID в источнике; при отсутствии вычисляется |
| `url` | string | желательно | ссылка на исходную карточку |
| `title` | string | да | короткий заголовок |
| `description` | string | нет | полный текст |
| `deal_type` | enum | да | `purchase`; `rent` распознаётся и отбрасывается MVP |
| `property_type` | enum | да | `flat`, `new_build_flat`, `room`, `house`, `townhouse`, `land` |
| `city` | string | да | город |
| `district` | string | нет | район |
| `address` | string | желательно | нормализуемый адрес |
| `latitude`, `longitude` | number | нет | WGS84 |
| `price` | integer | да | полная цена |
| `currency` | string | да | сейчас `RUB` |
| `rooms` | integer | нет | `0` для студии |
| `area` | number | нет | общая площадь, м² |
| `living_area` | number | нет | жилая площадь, м² |
| `kitchen_area` | number | нет | кухня, м² |
| `floor` | integer | нет | этаж |
| `floors_total` | integer | нет | этажей в доме |
| `year_built` | integer | нет | год постройки |
| `transit_minutes` | integer | нет | минуты до выбранного транспорта |
| `seller_type` | enum | нет | `owner`, `agent`, `developer`, `unknown` |
| `published_at` | ISO 8601 / epoch | желательно | время публикации |
| `photos` | string[] | нет | публичные URL фотографий |
| `attributes` | object | нет | source/enrichment-поля: ближайшее метро, качество геокода и прочее |

`external_id` должен быть стабильным между запусками. Если source его не
передал, сервис строит fallback hash, но явный ID надёжнее для price-drop
detection.

## Нормализация адаптера

Каждый source adapter обязан:

- привести цену к полной сумме, а площадь — к м²;
- сохранить исходный URL и стабильный ID;
- передать timezone в `published_at` или использовать UTC;
- не угадывать отсутствующие значения, кроме явно настроенного
  `default_city`;
- хранить нестандартные поля в `attributes`;
- не загружать и не переопубликовывать чужие фотографии.

После разрешённого геокодирования сервис может дополнить пустые
`latitude`/`longitude`, `district` и `transit_minutes`, а в `attributes`
сохранить `geocode_provider`, `geocode_quality`, `standardized_address`,
`nearest_metro`, `metro_line` и `metro_distance_km`. Значения, уже переданные
источником, имеют приоритет.
