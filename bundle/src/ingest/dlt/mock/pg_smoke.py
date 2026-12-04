"""Smoke test against a real Postgres: system catalog discovery, table patterns,
composite primary keys, decimal/json types, incremental merge. Used by CI with a
throwaway postgres service; run it locally against any empty database you own.

    NOVA_SECRET_PG_PASSWORD=... python pg_smoke.py --host 127.0.0.1 --port 5432 --user postgres --database postgres
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb
from sqlalchemy import create_engine, text

RUN = Path(__file__).resolve().parent.parent / "run.py"

SETUP = """
DROP SCHEMA IF EXISTS nova_smoke CASCADE;
CREATE SCHEMA nova_smoke;
CREATE TABLE nova_smoke.customer (customer_id int PRIMARY KEY, name text NOT NULL, credit_limit numeric(12,2), created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE nova_smoke.order_line (order_id int, line_no smallint, customer_id int REFERENCES nova_smoke.customer (customer_id), amount numeric(14,2) NOT NULL, updated_at timestamp NOT NULL, payload jsonb, PRIMARY KEY (order_id, line_no));
COMMENT ON TABLE nova_smoke.customer IS 'Customers from the smoke test';
COMMENT ON COLUMN nova_smoke.order_line.amount IS 'Line amount in NOK';
INSERT INTO nova_smoke.customer SELECT g, 'Cust ' || g, g * 100.5, now() FROM generate_series(1, 20) g;
INSERT INTO nova_smoke.order_line SELECT g / 3 + 1, g % 3, g % 20 + 1, g * 9.99, timestamp '2026-01-01' + g * interval '1 hour', '{"a": 1}' FROM generate_series(0, 59) g;
"""


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5432)
    p.add_argument("--user", default="postgres")
    p.add_argument("--database", default="postgres")
    a = p.parse_args()

    import os

    pw = os.environ["NOVA_SECRET_PG_PASSWORD"]
    engine = create_engine(f"postgresql+psycopg2://{a.user}:{pw}@{a.host}:{a.port}/{a.database}")
    with engine.begin() as con:
        for stmt in SETUP.split(";\n"):
            if stmt.strip():
                con.execute(text(stmt))

    work = Path(tempfile.mkdtemp(prefix="nova_pg_"))
    cfg = work / "ingestion.yaml"
    cfg.write_text(
        f"""version: 1
sources:
  pg: {{ type: sql, dialect: postgres, host: "{a.host}", port: {a.port}, database: {a.database}, username: {a.user}, password_secret: pg-password, default_schema: nova_smoke }}
tables:
  - {{ source: pg, table: "cust*", load: full }}
  - {{ source: pg, table: order_line, load: incremental, cursor: UPDATED_AT }}
"""
    )

    def run(mode: str) -> None:
        subprocess.run([sys.executable, str(RUN), "--tables-file", str(cfg), "--mode", mode, "--platform", "duckdb",
                        "--duckdb-file", str(work / "lake.duckdb"), "--pipelines-dir", str(work / "p")], check=True)

    run("discover")
    run("load")
    with engine.begin() as con:
        con.execute(text("INSERT INTO nova_smoke.order_line VALUES (99, 1, 3, 5.00, timestamp '2027-01-01', null)"))
        con.execute(text("UPDATE nova_smoke.order_line SET amount = 1.23, updated_at = timestamp '2027-01-02' WHERE order_id = 1 AND line_no = 0"))
    run("load")

    db = duckdb.connect(str(work / "lake.duckdb"), read_only=True)
    n = db.execute("select count(*) from bronze.pg_order_line").fetchone()[0]
    amount = db.execute("select amount from bronze.pg_order_line where order_id = 1 and line_no = 0").fetchone()[0]
    types = dict(db.execute("select column_name, data_type from information_schema.columns where table_schema = 'bronze' and table_name = 'pg_order_line'").fetchall())
    customers = db.execute("select count(*) from bronze.pg_customer").fetchone()[0]
    keys = sorted(r[0] for r in db.execute("select name from ops.ingest_constraints where status = 'recorded'").fetchall())
    ref = db.execute("select distinct ref_table from ops.ingest_constraints where kind = 'FOREIGN KEY'").fetchall()
    tcomment = db.execute("select comment from duckdb_tables() where schema_name = 'bronze' and table_name = 'pg_customer'").fetchone()[0]
    ccomment = db.execute("select comment from duckdb_columns() where schema_name = 'bronze' and table_name = 'pg_order_line' and column_name = 'amount'").fetchone()[0]
    print(f"order_line rows {n}, merged amount {amount}, customers {customers}, types {types}")
    print(f"keys {keys}, fk -> {ref}, comments {tcomment!r} / {ccomment!r}")
    assert {"pk_pg_customer", "pk_pg_order_line", "fk_pg_order_line_customer_id"} <= set(keys), keys
    assert ref == [("pg_customer",)], ref
    assert tcomment == "Customers from the smoke test" and ccomment == "Line amount in NOK", (tcomment, ccomment)
    assert n == 61, n
    assert float(amount) == 1.23, amount
    assert customers == 20, customers
    assert types["amount"] == "DECIMAL(14,2)" and types["payload"] == "JSON", types
    print("Postgres smoke test OK")


if __name__ == "__main__":
    main()
