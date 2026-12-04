"""Create a small mocked ERP database (SQLite) for the ingestion demo.

Three tables shaped like a retail ERP: customer, product and sales_order (with
changed_at = last changed, the incremental cursor). Deterministic data, no
network. `--add-orders N` appends N new orders and changes one old one, to show
what the next incremental run picks up.

The CREATE statements carry `-- comments` (SQLite's way to describe tables and
columns); nova-ingest copies them to bronze as table and column comments.

version 2 (`seed_options: {version: 2}` in ingestion.yaml, or `upgrade(path)`) is
the same ERP after a schema change: customer.segment, product.supplier and
sales_order.discount are new columns. Bronze picks them up (schema evolution) unless
the table has on_schema_change: freeze.
"""

import argparse
import random
import sqlite3
from datetime import datetime, timedelta

BASE = datetime(2026, 1, 1, 8, 0, 0)


def seed(path: str, version: int = 1) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        DROP TABLE IF EXISTS sales_order; DROP TABLE IF EXISTS customer; DROP TABLE IF EXISTS product;
        CREATE TABLE customer ( -- Customers of the mock retail chain, one row per customer account.
            customer_id INTEGER PRIMARY KEY, -- Customer number in the ERP.
            name TEXT NOT NULL, -- Registered company name.
            org_number TEXT, -- Norwegian organisation number (fake).
            city TEXT, -- City of the delivery address.
            created_on DATE NOT NULL -- Date the customer account was opened.
        );
        CREATE TABLE product ( -- Product catalogue.
            product_id INTEGER PRIMARY KEY, -- Product number (SKU).
            name TEXT NOT NULL,
            category TEXT, -- Product group used in reporting.
            list_price NUMERIC(12, 2) NOT NULL, -- Price before discounts, NOK excluding VAT.
            active BOOLEAN NOT NULL -- False when the product is no longer sold.
        );
        CREATE TABLE sales_order ( -- Order lines, one row per order (one product each).
            order_id INTEGER PRIMARY KEY, -- Order number.
            customer_id INTEGER NOT NULL REFERENCES customer(customer_id), -- The ordering customer.
            product_id INTEGER NOT NULL REFERENCES product(product_id), -- The product ordered.
            quantity INTEGER NOT NULL,
            amount NUMERIC(14, 2) NOT NULL, -- Order value, NOK excluding VAT.
            status TEXT NOT NULL, -- new, delivered, invoiced or credited.
            order_date DATE NOT NULL,
            changed_at TIMESTAMP NOT NULL, -- Last change; the incremental cursor.
            internal_note TEXT -- Free text for staff; not loaded to bronze.
        );
        """
    )
    rnd = random.Random(42)
    cities = ["Oslo", "Bergen", "Trondheim", "Stavanger", "Tromsø", "Kristiansand"]
    con.executemany(
        "INSERT INTO customer VALUES (?, ?, ?, ?, ?)",
        [
            (i, f"Mock Customer {i} Ltd", f"9{rnd.randint(10_000_000, 99_999_999)}", rnd.choice(cities), (BASE - timedelta(days=400 - i)).date().isoformat())
            for i in range(1, 51)
        ],
    )
    categories = ["Coffee", "Bakery", "Dairy", "Fruit", "Drinks"]
    con.executemany(
        "INSERT INTO product VALUES (?, ?, ?, ?, ?)",
        [(i, f"Product {i}", categories[i % 5], round(rnd.uniform(15, 400), 2), i % 7 != 0) for i in range(1, 21)],
    )
    con.executemany("INSERT INTO sales_order VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [order(i, rnd) for i in range(1, 501)])
    con.commit()
    con.close()
    print(f"Seeded {path}: 50 customer, 20 product, 500 sales_order")
    if int(version) >= 2:
        upgrade(path)


def upgrade(path: str) -> None:
    """Version 2 of the ERP: three new columns (schema evolution in bronze)."""
    con = sqlite3.connect(path)
    con.executescript(
        """
        ALTER TABLE customer ADD COLUMN segment TEXT; -- Retail or Wholesale (new in version 2).
        ALTER TABLE product ADD COLUMN supplier TEXT; -- Main supplier (new in version 2).
        ALTER TABLE sales_order ADD COLUMN discount NUMERIC(5, 2); -- Discount in percent (new in version 2).
        UPDATE customer SET segment = CASE WHEN customer_id % 4 = 0 THEN 'Wholesale' ELSE 'Retail' END;
        UPDATE product SET supplier = 'Mock Supplier ' || (product_id % 3 + 1);
        -- Every fifth order gets a 10 % discount and a new changed_at, so the next
        -- incremental run picks those rows up with the new column.
        UPDATE sales_order SET discount = 10,
                               changed_at = datetime((SELECT max(changed_at) FROM sales_order), '+1 minute')
        WHERE order_id % 5 = 0;
        """
    )
    con.commit()
    con.close()
    print(f"Upgraded {path} to version 2: customer.segment, product.supplier, sales_order.discount")


def order(i: int, rnd: random.Random, at: datetime | None = None) -> tuple:
    ts = at or BASE + timedelta(hours=i * 3)
    qty = rnd.randint(1, 12)
    return (i, rnd.randint(1, 50), rnd.randint(1, 20), qty, round(qty * rnd.uniform(15, 400), 2),
            rnd.choice(["new", "delivered", "invoiced"]), ts.date().isoformat(), ts.isoformat(sep=" "), None)


def add_orders(path: str, n: int) -> None:
    con = sqlite3.connect(path)
    rnd = random.Random(n)
    last_id, last_ts = con.execute("SELECT max(order_id), max(changed_at) FROM sales_order").fetchone()
    ts = datetime.fromisoformat(last_ts)
    rows = [order(last_id + k, rnd, ts + timedelta(minutes=10 * k)) for k in range(1, n + 1)]
    n_cols = len(con.execute("SELECT * FROM sales_order LIMIT 0").description)
    rows = [r + (None,) * (n_cols - len(r)) for r in rows]
    con.executemany(f"INSERT INTO sales_order VALUES ({', '.join('?' * n_cols)})", rows)
    # An old order changes status: the merge on order_id updates it in place.
    con.execute("UPDATE sales_order SET status = 'credited', changed_at = ? WHERE order_id = 1", ((ts + timedelta(minutes=10 * n + 5)).isoformat(sep=" "),))
    con.commit()
    con.close()
    print(f"Added {n} orders and changed order 1 in {path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("path")
    p.add_argument("--add-orders", type=int, default=0)
    a = p.parse_args()
    add_orders(a.path, a.add_orders) if a.add_orders else seed(a.path)
