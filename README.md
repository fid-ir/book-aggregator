# Book Aggregator — интеграционная база данных книжных магазинов

Курсовой проект по дисциплине «Базы данных»: сбор, обработка и интеграция
данных из трёх публичных книжных магазинов, проектирование реляционной БД
и веб-приложение для поиска и сравнения цен.

## Что делает

1. Парсит каталоги **Читай-город**, **Лабиринт**, **Book24** (по 1000+ позиций с каждого).
2. Загружает данные в PostgreSQL.
3. Дедуплицирует записи по ISBN (точное совпадение) + fuzzy match
   по названию/автору (fallback для записей без ISBN).
4. Показывает единый каталог с поиском и сравнением цен по всем магазинам.

## Стек

| Слой | Технология |
|---|---|
| Парсинг | Python 3, requests, BeautifulSoup, lxml |
| Дедупликация | rapidfuzz (token_set_ratio) |
| БД | PostgreSQL 16 |
| Backend | FastAPI, psycopg3, Jinja2 |
| Frontend | Bootstrap 5 (CDN), серверный рендеринг |
| Контейнеризация | Docker, Docker Compose |

## Структура проекта

```
book-aggregator/
├── app/
│   ├── main.py              # FastAPI-приложение
│   ├── db.py                # пул соединений psycopg
│   ├── templates/           # Jinja2-шаблоны
│   └── static/              # CSS
├── db/
│   ├── schema.sql           # DDL: products, offers, authors, ...
│   ├── load_raw.py          # загрузка JSONL в staging
│   ├── dedup.py             # ETL: staging → нормализованная схема
│   └── migrations/
├── parse_listing.py         # сбор ссылок на карточки
├── parse_cards.py           # сбор карточек (ISBN, цена, ...)
├── data/raw/                # сырые JSONL (в .gitignore)
├── Dockerfile
├── docker-compose.yml
└── README.md
```

## Быстрый старт

Требования: Docker, Docker Compose, Python 3.10+.

```bash
# 1. Поднять БД и приложение
docker compose up -d --build

# 2. Создать venv и поставить зависимости (для скриптов парсинга)
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Собрать данные (если data/raw пуст)
python parse_listing.py all
python parse_cards.py chitai_gorod --limit 1500
python parse_cards.py labirint --limit 1500
python parse_cards.py book24 --limit 1500

# 4. Загрузить в БД и дедуплицировать
python db/load_raw.py
python db/dedup.py

# 5. Открыть
# http://localhost:8000/
```

## Схема БД

```
products ─┬─< offers          (1:N)   предложения с сайтов
          ├─< attributes      (1:N)   характеристики
          └─< book_authors >── authors  (M:N)
```

Основные таблицы:

- **products** — уникальные книги после дедупликации, `isbn13 UNIQUE`
- **offers** — предложения (source, url, price, ...), `UNIQUE(source, source_id)`
- **authors** / **book_authors** — авторы и M:N-связь с позицией
- **attributes** — доп. характеристики (`Серия`, `Переводчик`, `Вес`, ...)
- **raw_offers** — staging, 1:1 с JSONL, для отладки и перезапуска ETL

## Дедупликация

**Критерии:**

1. **Точное совпадение по ISBN-13** (нормализация: ISBN-10 → ISBN-13,
   проверка контрольной цифры, извлечение первого валидного ISBN из
   склеенных строк — на учебных пособиях сайты иногда отдают их
   списком).
2. **Fuzzy match** для записей без ISBN: `rapidfuzz.token_set_ratio`
   по нормализованным `(title, authors)`, порог **90**, взвешенная
   оценка `0.75 * title_score + 0.25 * author_score`.

**Результат:**

| Метрика | Значение |
|---|---|
| Записей в staging | 4020 |
| Уникальных ISBN | 3533 |
| Записей без валидного ISBN | 86 |
| **Уникальных products** | **3604** |
| Товаров с 2+ предложениями | ~400 |
| Fuzzy-совпадений | 15 |
| Fuzzy-новых (без ISBN, уникальные) | 71 |

## API

| Endpoint                               | Описание                           |
| -------------------------------------- | ---------------------------------- |
| `GET /`                                | главная с популярными книгами      |
| `GET /search?q=...`                    | HTML-поиск (по названию + авторам) |
| `GET /product/{id}`                    | HTML-карточка с офферами           |
| `GET /api/search?q=...&limit=&offset=` | JSON-поиск                         |
| `GET /api/product/{id}`                | JSON-карточка                      |
| `GET /health`                          | healthcheck                        |

Поиск работает по FTS (русский словарь) + ILIKE, ранжирование —
по `ts_rank + similarity`.

## Скриншоты

### Главная страница
![Главная](docs/screenshot-home.png)

### Поиск «фромм»
![Поиск](docs/screenshot-search.png)

### Карточка товара с двумя предложениями
![Карточка](docs/screenshot-product.png)

### API
![API](docs/screenshot-api.png)

- Главная страница
- Поиск «фромм» → «Искусство любить»
- Карточка товара с двумя офферами (Book24 + Читай-город, 1149 ₽)
- `/api/search?q=фромм` JSON-ответ

## Ограничения

- Парсинг без JS (сайты отдают SSR — Selenium не нужен).
- Rate-limit: задержка 1 сек между запросами.
- Fuzzy-дедупликация только для записей без ISBN; для ISBN — точное совпадение.
- На разных сайтах одно и то же произведение может иметь **разные ISBN**
  (разные издания/переплёты) — такие записи не склеиваются, что
  осознанно: цель — не потерять легитимные различия.

## Восстановление из дампа

Если не хочется парсить заново:

```bash
docker compose up -d db
cat db/dump.sql | docker compose exec -T db psql -U book -d book_aggregator
docker compose up -d app

## Лицензия

Учебный проект. Данные принадлежат соответствующим магазинам.
