# TicketRouter

TicketRouter принимает текстовые заявки компьютерного сервиса, выбирает отдел, рассчитывает стоимость по CSV-прайсу и регистрирует принятые заявки в SQLite. Интерфейс проекта — командная строка.

## Инструкция по запуску

### 1. Заполните `.env`

Скопируйте пример настроек в корне проекта и укажите ключи.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

| Переменная | Назначение |
| --- | --- |
| `DEEPSEEK_API_KEY` | ключ DeepSeek, без него CLI не стартует |
| `DEEPSEEK_MODEL` | модель, по умолчанию `deepseek-flash` |
| `DEEPSEEK_API_BASE` | адрес API, по умолчанию `https://api.deepseek.com/v1` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | ключи проекта Langfuse |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` или `https://us.cloud.langfuse.com` |
| `LANGFUSE_TRACING_ENABLED` | `true` — отправлять трассы, `false` — работать без них |
| `TICKET_DB` | путь к файлу SQLite, по умолчанию `var/tickets.sqlite3` |

Модель вызывается в режиме `json_object`: DeepSeek не принимает `json_schema`, поэтому запрос уходит с `response_format={"type": "json_object"}`, а инструкция со схемой дописывается в системный промпт.

### 2. Соберите образ и проверьте CLI

Запустите Docker Desktop и выполните команды из корня проекта в PowerShell.

```powershell
docker compose build ticket-router
docker compose run --rm ticket-router --help
```

### 3. Прогоните диалог из двух шагов

Первый вызов создаёт черновик, второй дополняет его и регистрирует заявку. Оба шага идут с одним `--session`.

```powershell
$session = [guid]::NewGuid().ToString()
docker compose run --rm ticket-router --session $session --new 'Срочно нужно настроить Wi-Fi-роутер'
$LASTEXITCODE   # 2
docker compose run --rm ticket-router --session $session 'Адрес: Москва, ул. Лесная, д. 7'
$LASTEXITCODE   # 0
```

Первый вызов печатает `Для регистрации заявки нужны уточнения.` с пунктом `• укажите адрес обслуживания` и завершается кодом `2`. Второй печатает номер заявки, `Отдел: Сетевой отдел`, `Стоимость за единицу тарифа (услуга): 1200,00 ₽` и `Срок: 24 часа`, код `0`.

Флаг `--new` начинает заявку с чистого черновика, без него `--session` продолжает сохранённый диалог. Текст можно передать через stdin: `'Адрес: Москва, ул. Лесная, д. 7' | docker compose run --rm -T ticket-router --session demo`. Том Compose хранит `var/tickets.sqlite3`, поэтому номера заявок растут между запусками; путь к базе меняется через `TICKET_DB` или `--db`. Код возврата `0` — заявка принята, `2` — нужны уточнения или неверные аргументы, `1` — ошибка обработки.

Контейнер запускает CLI для одной команды. Текст заявки передаётся в него как есть, поэтому следите за кодировкой: если запускать команды из `.ps1`-файла, сохраните его в UTF-8 с BOM (Windows PowerShell 5.1 читает файлы без BOM как cp1251 и передаёт испорченный текст, который потом виден в трассах Langfuse). При вводе команд в консоли или через stdin проблем нет.

### 4. Посмотрите трассы в Langfuse

Откройте проект в Langfuse (`https://us.cloud.langfuse.com` или `https://cloud.langfuse.com`) → **Tracing** → трасса `TicketRouter` с `session_id`, равным значению `--session`. Внутри корневой спан `agent`, спаны четырёх инструментов и поколения модели. Если трассы не нужны, поставьте `LANGFUSE_TRACING_ENABLED=false`: приложение работает так же, спаны не отправляются.

### 5. Запуск без Docker

Нужны Python 3.11 или новее, Poetry 2.x и тот же `.env`.

```bash
poetry install
poetry run ticket-router --session demo --new 'Срочно нужно настроить Wi-Fi-роутер'
poetry run ticket-router --session demo 'Адрес: Москва, ул. Лесная, д. 7'
```

### Как выглядит успешный прогон

| Шаг | Журнал в stderr | Ответ в stdout | Код |
| --- | --- | --- | --- |
| 1 | `tracing=langfuse enabled` → `tool=extract_request draft=False` → `node=validate route=reject errors=1` | `Для регистрации заявки нужны уточнения.` / `• укажите адрес обслуживания` | `2` |
| 2 | `tool=extract_request draft=True` → `node=validate route=classify errors=0` → `tool=lookup_price` → `tool=save_ticket` → `node=persist ticket_id=2 status=accepted` → `tool=render_response` | `Заявка принята.` / `Номер заявки: #2` / `Отдел: Сетевой отдел` / `Стоимость за единицу тарифа (услуга): 1200,00 ₽` / `Срок: 24 часа` | `0` |

В Langfuse при этом появляются две трассы: первая с одним поколением модели, вторая — с корневым спаном `agent` и вложенными спанами `chain`, `generation`, `tool`.

## Тест пайплайна

После сборки образа запустите автоматический тест с подставными ответами DeepSeek. Ключ API для него не нужен.

```powershell
$testsPath = (Resolve-Path tests).Path
docker compose run --rm -T --volume "${testsPath}:/tmp/tests:ro" --entrypoint /app/.venv/bin/python ticket-router -m unittest discover -s /tmp/tests -v
```

Ожидаемый результат — `OK`. Тест проверяет запрос адреса, восстановление черновика, запись заявки в SQLite и создание спанов Langfuse SDK. Пример вывода есть в [trace-demo.txt](trace-demo.txt).

Для локального прогона после `poetry install` используйте `poetry run python -m unittest discover -s tests -v`.

Проверка на реальной модели описана в разделе [«Инструкция по запуску»](#инструкция-по-запуску).

## Граф и инструменты

```mermaid
flowchart TD
    START --> parse["parse · extract_request"]
    parse --> validate
    validate -->|нужны уточнения| reject --> END
    validate -->|данные полны| classify
    classify --> calculate["calculate · lookup_price"]
    calculate --> persist["persist · save_ticket"]
    persist --> respond["respond · render_response"]
    respond --> END
```

- `extract_request` использует `with_structured_output` в режиме `json_mode` и схему Pydantic для извлечения ID позиции каталога, срочности, адреса и описания. DeepSeek не принимает `json_schema`, поэтому запрос уходит с `response_format={"type": "json_object"}`, а инструкция с примером JSON добавляется в системный промпт. При уточнении граф объединяет извлечённые значения с черновиком.
- `lookup_price` получает базовую цену из SQLite и возвращает коэффициент из словаря по срочности. Python рассчитывает сумму в копейках.
- `save_ticket` вставляет заявку со статусом `accepted` и снимком расчёта. SQLite присваивает ID.
- `render_response` выбирает с помощью LLM вводную фразу. ID, отдел, цена и срок подставляются из графа по шаблону. При ошибке генерации вступления используется стандартная фраза.

Ветку выбирает проверка полей в Python. Неполная или неподдерживаемая заявка получает список уточнений и остаётся черновиком в памяти своего диалога. В обычном успешном проходе модель вызывается дважды, на ветке уточнения — один раз.

## Память диалога

LangGraph сохраняет состояние в том же файле SQLite, что и заявки. `SqliteSaver` хранит контрольные точки по `thread_id`, который задаётся через `--session` (по умолчанию `default`). При следующем запуске с тем же ID граф восстанавливает черновик, заполняет отсутствующие поля и заменяет уточнённые. После регистрации заявки или при запуске с `--new` обработка начинается с чистого черновика. Разные ID позволяют вести независимые диалоги.

## Прайс-лист и сроки

`data/catalog.csv` и `data/price.csv` импортируются в таблицы `catalog` и `price` по `product_id`. Категории позиций связываются с отделами через словарь Python. Учебный расчёт использует последнюю версию импортированного прайса как фиксированный снимок. Даты сохраняются как метаданные, поэтому пример воспроизводится в любой день. Одна заявка оценивает одну позицию за одну единицу тарифа, указанную в CSV, например за выезд или погонный метр.

| Срочность | Коэффициент | Срок |
| --- | ---: | --- |
| `low` | 1,00 | 5 рабочих дней |
| `normal` | 1,20 | 2 рабочих дня |
| `urgent` | 1,50 | 24 часа |

## Журнал и Langfuse

В stderr выводятся имя вызванного инструмента, ветка проверки и ID записанной заявки. Чтобы отправлять трассы в Langfuse, задайте `LANGFUSE_TRACING_ENABLED=true`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` и `LANGFUSE_BASE_URL` (для Langfuse Cloud: `https://cloud.langfuse.com` или `https://us.cloud.langfuse.com`) в `.env`, затем повторите обе команды из примера. На каждый запуск в Langfuse появится трасса `TicketRouter`: корневой спан типа `agent`, вложенные спаны четырёх инструментов и поколения модели (`generation`). Идентификатор из `--session` сохраняется в трассе как `session_id`, поэтому шаги одного диалога собираются вместе. Без ключей или при `LANGFUSE_TRACING_ENABLED=false` приложение работает как обычно и спаны не отправляет. Для трассировки примера используйте вымышленные заявки.
