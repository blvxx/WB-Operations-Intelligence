# WB Operations Intelligence

[English version](README.md)

[![CI](https://github.com/blvxx/WB-Operations-Intelligence/actions/workflows/ci.yml/badge.svg)](https://github.com/blvxx/WB-Operations-Intelligence/actions/workflows/ci.yml) [![Лицензия: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE) · [Участие в разработке](CONTRIBUTING.md) · [Безопасность](SECURITY.md)

**Локальная система операционной аналитики маркетплейса — MVP.**

WB Operations Intelligence принимает нормализованные выгрузки заказов, продаж, возвратов, снимков остатков и складских движений. На их основе рассчитывает показатели, оценивает риск нехватки товара и выполняет проверяемую сверку остатков.

> **Текущий статус: запускаемый локальный MVP / синтетическое демо + импорт CSV + read-only выгрузки Wildberries API.** Реальные страницы API можно получать вручную с токеном, заданным только в локальном окружении; автоматической синхронизации в SQLite пока нет. Все демонстрационные записи синтетические и не являются данными продавца.

## Архитектура

![Поток данных WB Operations Intelligence](docs/operations-pipeline.svg)

Подробности: [архитектура](docs/ARCHITECTURE.md) · [контракт данных](docs/DATA_CONTRACT.md) · [ограничения и план развития](docs/ROADMAP.md).

## Что уже работает

- Воспроизводимый набор данных за 30 дней: 10 SKU и 3 склада.
- Импорт CSV с проверкой схемы и транзакционной заменой предыдущего набора.
- SQLite и метаданные происхождения данных.
- KPI продаж: оборот, возвраты, нетто-продажи, проданные и возвращённые единицы, статусы заказов.
- Сигналы риска остатков на основе продаж за последние 14 дней.
- Сверка остатков: начальный остаток + поступления + возвраты + перемещения на склад − продажи − перемещения со склада − списания = ожидаемый конечный остаток.
- Статус **«невозможно проверить»**, если полнота движений не подтверждена или отсутствуют два снимка остатков.
- Дашборд Streamlit и read-only API на FastAPI.
- Read-only клиент Wildberries API для выгрузки страниц заказов, продаж/возвратов и текущих остатков; токен хранится только в локальном окружении.
- Docker Compose, pytest и GitHub Actions CI.

В демонстрационных данных специально заложено одно контролируемое расхождение, чтобы показать работу сверки.

## Быстрый запуск

Нужен Python 3.11 или новее.

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
wbops demo
streamlit run app.py
```

Открой http://localhost:8501.

Для запуска API в отдельном терминале:

```bash
uvicorn wbops.api:app --reload
```

Документация API: http://127.0.0.1:8000/docs

## Импорт собственного CSV-набора

Готовый пример находится в [examples/sample_csv](examples/sample_csv).

```bash
wbops ingest --directory examples/sample_csv
wbops status
wbops reconcile
wbops risks
```

Папка импорта должна содержать пять UTF-8 CSV-файлов:

| Файл | Обязательные поля |
|---|---|
| `products.csv` | `sku,name,category` |
| `sales.csv` | `record_id,occurred_at,sku,warehouse,operation,quantity,amount` |
| `orders.csv` | `order_id,created_at,sku,warehouse,quantity,unit_price,status` |
| `stock_snapshots.csv` | `sku,warehouse,snapshot_date,on_hand` |
| `inventory_movements.csv` | `movement_id,occurred_at,sku,warehouse,movement_type,quantity` |

Дополнительные поля остатков: `reserved`, `in_way_to_client`, `in_way_from_client`. Даты — ISO-8601, дата снимка — YYYY-MM-DD. Допустимые операции и типы движений описаны в [контракте данных](docs/DATA_CONTRACT.md).

### Безопасность сверки

Рядом с CSV-файлами размести `manifest.json`:

```json
{
  "source_kind": "csv",
  "source_label": "Выгрузка продавца · декабрь",
  "inventory_movements_complete": false
}
```

Устанавливай `inventory_movements_complete: true` только если выгрузка охватывает все изменения остатков за период: поступления, продажи, возвраты, перемещения и списания. Без этого подтверждения система не будет выдавать предположительные расхождения за доказанные. Одних снимков остатков и продаж недостаточно.

Импорт транзакционный: ошибочный файл отклоняется до замены уже загруженного набора.

## Запуск через Docker Compose

```bash
docker compose up --build
docker compose run --rm api wbops demo
```

- Дашборд: http://localhost:8501
- API: http://localhost:8000/docs
- База SQLite: `./data/wbops.db`

## Официальный адаптер Wildberries API (только чтение)

Добавлен первый read-only адаптер. Он читает `WB_API_TOKEN` из локального окружения и получает одну страницу заказов, продаж/возвратов, текущих остатков на складах WB или на складах продавца. Исходные ответы можно вывести в консоль или сохранить локально в JSON.

См. [инструкцию по WB API, категориям токенов, лимитам и ограничениям данных](docs/WILDBERRIES_API.md). Адаптер пока **не загружает** ответы API в SQLite. Главные отчёты статистики являются предварительными операционными данными и не подходят для финальной сверки выплат. Для физической сверки остатков по-прежнему нужны полные складские движения.

## API

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/health` | Проверка сервиса |
| GET | `/api/v1/summary` | Сводные KPI |
| GET | `/api/v1/sales/daily` | Нетто-продажи по дням |
| GET | `/api/v1/stock-risks` | Сигналы риска остатков |
| GET | `/api/v1/reconciliation` | Сверка остатков |

## Что пока не реализовано

- Нормализация и автоматическая загрузка полученных страниц WB API в SQLite; сейчас адаптер только выгружает исходные JSON-страницы.
- Автоматическая синхронизация по расписанию и контроль полноты истории.
- Комиссии, логистика, хранение, штрафы и сверка выплат.
- Полноценная модель резервов и доступности по правилам кабинета.
- Автоматический прогноз закупок.

Все эти функции будут добавляться отдельно. Расчёты ядра должны работать и без токена Wildberries.

## Проверки

```bash
pip install -e ".[dev]"
ruff check src tests app.py
pytest
```

## Следующий этап

Следующий этап — слой нормализации и staging для исходных страниц WB: сохранение source ID, периода отчёта, семантики складов, идемпотентный импорт и видимый статус полноты синхронизации. Затем — расписание обновлений и отдельно финансовые отчёты реализации с правильной категорией токена.

**Артём Калинин** · [GitHub](https://github.com/blvxx)
