"""Deterministic synthetic marketplace dataset for demos and tests."""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Any

from wbops.ingest import load_dataset

END_DATE = date(2026, 12, 17)
WAREHOUSES = ("Коледино", "Казань", "Электросталь")
PRODUCTS = tuple(
    {
        "sku": f"WB-{1001 + index}",
        "name": name,
        "category": category,
        "price": price,
    }
    for index, (name, category, price) in enumerate(
        (
            ("Кофемолка Compact", "Техника", 2490),
            ("Термокружка Steel", "Дом", 1290),
            ("Лампа настольная", "Дом", 1890),
            ("Рюкзак City", "Аксессуары", 3290),
            ("Наушники Air", "Электроника", 4590),
            ("Органайзер Desk", "Дом", 890),
            ("Фитнес-резинка", "Спорт", 590),
            ("Бутылка Sport", "Спорт", 990),
            ("Мышь Wireless", "Электроника", 1790),
            ("Плед Soft", "Дом", 2190),
        )
    )
)


def build_demo_dataset() -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    rng = random.Random(20261217)
    start_date = END_DATE - timedelta(days=29)
    data: dict[str, list[dict[str, Any]]] = {
        "products": [
            {"sku": product["sku"], "name": product["name"], "category": product["category"]}
            for product in PRODUCTS
        ],
        "sales": [],
        "orders": [],
        "stock_snapshots": [],
        "inventory_movements": [],
    }
    balances: dict[tuple[str, str], int] = {}
    for product in PRODUCTS:
        for warehouse in WAREHOUSES:
            key = (product["sku"], warehouse)
            opening = rng.randint(75, 145)
            balances[key] = opening
            data["stock_snapshots"].append(
                {
                    "sku": key[0],
                    "warehouse": key[1],
                    "snapshot_date": start_date.isoformat(),
                    "on_hand": opening,
                    "reserved": rng.randint(0, 3),
                    "in_way_to_client": 0,
                    "in_way_from_client": 0,
                }
            )

    movement_index = 0
    sale_index = 0
    order_index = 0
    for day_number in range(1, 30):
        current = start_date + timedelta(days=day_number)
        for product in PRODUCTS:
            for warehouse in WAREHOUSES:
                key = (product["sku"], warehouse)
                if day_number % 7 == 0:
                    receipt_qty = rng.randint(8, 24)
                    balances[key] += receipt_qty
                    movement_index += 1
                    data["inventory_movements"].append(
                        {
                            "movement_id": f"MOV-{movement_index:05d}",
                            "occurred_at": f"{current.isoformat()}T08:00:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "movement_type": "receipt",
                            "quantity": receipt_qty,
                        }
                    )

                sold = rng.randint(0, 4)
                if sold:
                    amount = sold * float(product["price"])
                    sale_index += 1
                    sale_id = f"SALE-{sale_index:05d}"
                    data["sales"].append(
                        {
                            "record_id": sale_id,
                            "occurred_at": f"{current.isoformat()}T12:00:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "operation": "sale",
                            "quantity": sold,
                            "amount": amount,
                        }
                    )
                    balances[key] -= sold
                    movement_index += 1
                    data["inventory_movements"].append(
                        {
                            "movement_id": f"MOV-{movement_index:05d}",
                            "occurred_at": f"{current.isoformat()}T12:01:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "movement_type": "sale",
                            "quantity": sold,
                        }
                    )
                    order_index += 1
                    data["orders"].append(
                        {
                            "order_id": f"ORDER-{order_index:05d}",
                            "created_at": f"{current.isoformat()}T10:00:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "quantity": sold,
                            "unit_price": product["price"],
                            "status": "delivered",
                        }
                    )

                if rng.random() < 0.055:
                    returned = 1
                    sale_index += 1
                    data["sales"].append(
                        {
                            "record_id": f"RETURN-{sale_index:05d}",
                            "occurred_at": f"{current.isoformat()}T15:00:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "operation": "return",
                            "quantity": returned,
                            "amount": float(product["price"]),
                        }
                    )
                    balances[key] += returned
                    movement_index += 1
                    data["inventory_movements"].append(
                        {
                            "movement_id": f"MOV-{movement_index:05d}",
                            "occurred_at": f"{current.isoformat()}T15:01:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "movement_type": "return",
                            "quantity": returned,
                        }
                    )

                if rng.random() < 0.025 and balances[key] > 0:
                    written_off = 1
                    balances[key] -= written_off
                    movement_index += 1
                    data["inventory_movements"].append(
                        {
                            "movement_id": f"MOV-{movement_index:05d}",
                            "occurred_at": f"{current.isoformat()}T18:00:00",
                            "sku": key[0],
                            "warehouse": key[1],
                            "movement_type": "writeoff",
                            "quantity": written_off,
                        }
                    )

    for product in PRODUCTS:
        for warehouse in WAREHOUSES:
            key = (product["sku"], warehouse)
            actual = balances[key]
            if key == ("WB-1003", "Казань"):
                actual = max(actual - 8, 0)
            data["stock_snapshots"].append(
                {
                    "sku": key[0],
                    "warehouse": key[1],
                    "snapshot_date": END_DATE.isoformat(),
                    "on_hand": actual,
                    "reserved": rng.randint(0, 4),
                    "in_way_to_client": rng.randint(0, 2),
                    "in_way_from_client": rng.randint(0, 3),
                }
            )

    for index in range(1, 13):
        product = PRODUCTS[index % len(PRODUCTS)]
        day = start_date + timedelta(days=29)
        order_index += 1
        data["orders"].append(
            {
                "order_id": f"ORDER-{order_index:05d}",
                "created_at": f"{day.isoformat()}T16:{index:02d}:00",
                "sku": product["sku"],
                "warehouse": WAREHOUSES[index % len(WAREHOUSES)],
                "quantity": 1,
                "unit_price": product["price"],
                "status": "processing" if index % 3 else "cancelled",
            }
        )

    manifest = {
        "source_kind": "synthetic_demo",
        "source_label": "Synthetic marketplace operations dataset · 30 days",
        "inventory_movements_complete": True,
    }
    return data, manifest


def load_demo(db_path: str | None = None) -> dict[str, Any]:
    data, manifest = build_demo_dataset()
    return load_dataset(data, manifest, db_path)
