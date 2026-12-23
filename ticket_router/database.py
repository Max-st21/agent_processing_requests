import csv
import logging
import sqlite3
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path

from langsmith import traceable

from .models import COEFFICIENTS, DEPARTMENTS, PriceInfo, Ticket

logger = logging.getLogger(__name__)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog (
    product_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price (
    product_id INTEGER NOT NULL REFERENCES catalog(product_id),
    version INTEGER NOT NULL,
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    base_kopecks INTEGER NOT NULL CHECK (base_kopecks >= 0),
    unit TEXT NOT NULL,
    PRIMARY KEY (product_id, version, starts_on)
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES catalog(product_id),
    urgency TEXT NOT NULL CHECK (urgency IN ('low', 'normal', 'urgent')),
    address TEXT NOT NULL,
    description TEXT NOT NULL,
    department TEXT NOT NULL,
    status TEXT NOT NULL,
    deadline TEXT NOT NULL,
    base_kopecks INTEGER NOT NULL,
    coefficient_percent INTEGER NOT NULL,
    total_kopecks INTEGER NOT NULL,
    price_unit TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def to_kopecks(value: str) -> int:
    amount = Decimal(value) * 100
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("В прайсе ожидается неотрицательная цена с точностью до копейки")
    return int(amount)


class TicketStore:
    def __init__(self, path: Path, data_dir: Path = DATA_DIR):
        self.path = path
        self.data_dir = data_dir

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        catalog = read_csv(self.data_dir / "catalog.csv")
        prices = read_csv(self.data_dir / "price.csv")
        if not catalog or not prices:
            raise ValueError("Каталог и прайс должны содержать хотя бы одну позицию")

        catalog_rows = [
            (int(row["product_id"]), row["название"], row["описание"], row["категория"])
            for row in catalog
        ]
        product_ids = {row[0] for row in catalog_rows}
        if len(product_ids) != len(catalog_rows) or any(
            row[3] not in DEPARTMENTS for row in catalog_rows
        ):
            raise ValueError("В каталоге есть повторяющиеся ID или неизвестные категории")
        if {int(row["product_id"]) for row in prices} != product_ids:
            raise ValueError("Наборы ID в каталоге и прайсе должны совпадать")
        if any(row["profile_id"] != "1" for row in catalog + prices):
            raise ValueError("Учебный импорт поддерживает профиль каталога 1")
        if any(row["валюта"] != "RUB" for row in prices):
            raise ValueError("Учебный прайс поддерживает только RUB")
        try:
            price_rows = [
                (
                    int(row["product_id"]), int(row["price_version"]),
                    row["дата_начала"], row["дата_окончания"],
                    to_kopecks(row["цена"]), row["единица_измерения"],
                )
                for row in prices
            ]
        except InvalidOperation as exc:
            raise ValueError("В прайсе есть некорректная цена") from exc

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection:
            connection.executescript(SCHEMA)
            with connection:
                connection.executemany(
                    """
                    INSERT INTO catalog VALUES (?, ?, ?, ?)
                    ON CONFLICT (product_id) DO UPDATE SET
                        title = excluded.title,
                        description = excluded.description,
                        category = excluded.category
                    """,
                    catalog_rows,
                )
                connection.execute("DELETE FROM price")
                connection.executemany("INSERT INTO price VALUES (?, ?, ?, ?, ?, ?)", price_rows)

    def catalog(self) -> dict[int, tuple[str, str]]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """
                SELECT product_id, title, category FROM catalog
                WHERE EXISTS (SELECT 1 FROM price WHERE price.product_id = catalog.product_id)
                ORDER BY product_id
                """
            )
            return {product_id: (title, category) for product_id, title, category in rows}

    @traceable(name="lookup_price", run_type="tool")
    def lookup_price(self, work_type: int, urgency: str) -> PriceInfo:
        logger.info("tool=lookup_price")
        with closing(self.connect()) as connection:
            row = connection.execute(
                """
                SELECT base_kopecks, unit FROM price
                WHERE product_id = ?
                ORDER BY version DESC, starts_on DESC LIMIT 1
                """,
                (work_type,),
            ).fetchone()
        if row is None:
            raise ValueError(f"Нет цены для позиции {work_type}")
        return {
            "base_kopecks": row[0],
            "coefficient_percent": COEFFICIENTS[urgency],
            "unit": row[1],
        }

    @traceable(name="save_ticket", run_type="tool")
    def save_ticket(self, ticket: Ticket) -> int:
        logger.info("tool=save_ticket")
        price = ticket["price"]
        with closing(self.connect()) as connection, connection:
            cursor = connection.execute(
                """
                INSERT INTO tickets (
                    product_id, urgency, address, description, department, status,
                    deadline, base_kopecks, coefficient_percent, total_kopecks, price_unit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket["work_type"], ticket["urgency"], ticket["address"],
                    ticket["description"], ticket["department"], ticket["status"],
                    ticket["deadline"], price["base_kopecks"], COEFFICIENTS[ticket["urgency"]],
                    price["total_kopecks"], price["unit"],
                ),
            )
            assert cursor.lastrowid is not None
            return cursor.lastrowid
