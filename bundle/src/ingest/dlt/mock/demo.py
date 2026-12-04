"""Mocked end-to-end run of the metadata-driven ingestion, on a laptop or in CI.

1. Seed a mock ERP (SQLite) and start a mock of the public Enhetsregisteret API.
2. `run.py --mode discover`: read columns + keys from the system catalog.
   Every source here is `mock: true`: tables start with mock_ and carry is_mock = true.
   The mock API speaks Norwegian field names, like the real one; `rename` lands English columns.
3. `run.py --mode load` into DuckDB (stands in for Unity Catalog).
4. Add 25 orders, change one, register 30 companies; load again: only the new and
   changed rows come through (incremental), order 1 is updated in place (merge).
5. Schema change in the source (mock ERP version 2: customer.segment, product.supplier,
   sales_order.discount). Bronze evolves: the new columns arrive in customer and
   sales_order. product has on_schema_change: freeze, so its load stops instead.
   Primary and foreign keys and table/column comments come from the source catalog.
6. `run.py --mode e2e`: load the e2e tables again and check every bronze table has
   rows and all metadata columns (_loaded_at, _batch_id, _source_system, ...).
6b. (the e2e run also checks the keys were applied or recorded)
7. Check the results and fail loudly if anything is off (CI uses this as the test).

Run it twice to see both landing options from ingestion.yaml:
    make ingest-demo                    # landing: direct (dlt -> bronze)
    make ingest-demo LANDING=adls       # dlt -> Parquet landing zone -> Auto Loader stand-in -> bronze
"""

import argparse

import shutil
import subprocess
import sys
from pathlib import Path

import duckdb
import yaml

HERE = Path(__file__).resolve().parent
RUN = HERE.parent / "run.py"
WORK = HERE / ".demo"

sys.path.insert(0, str(HERE))
import mock_brreg_api  # noqa: E402
import seed_mock_erp  # noqa: E402


CONFIG = WORK / "ingestion.yaml"  # the demo config with the chosen landing option


def write_config(landing: str) -> None:
    cfg = yaml.safe_load((HERE / "ingestion.yaml").read_text())
    cfg["defaults"]["landing"] = landing
    cfg["sources"]["mock_erp"]["path"] = str(WORK / "mock_erp.sqlite")
    CONFIG.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))


def run(mode: str, expect_fail: bool = False) -> None:
    cmd = [sys.executable, str(RUN), "--tables-file", str(CONFIG), "--mode", mode,
           "--platform", "duckdb", "--duckdb-file", str(WORK / "lake.duckdb"),
           "--pipelines-dir", str(WORK / "pipelines"), "--catalog", "nova_demo"]
    print(f"\n$ run.py --mode {mode} (platform: duckdb)", flush=True)
    rc = subprocess.run(cmd).returncode
    if (rc != 0) != expect_fail:
        sys.exit(f"run.py --mode {mode} exited {rc}, expected {'failure' if expect_fail else 'success'}")


def q(sql: str):
    with duckdb.connect(str(WORK / "lake.duckdb"), read_only=True) as con:
        return con.execute(sql).fetchall()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--landing", choices=["direct", "adls"], default="direct")
    landing = ap.parse_args().landing
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir()
    write_config(landing)
    print(f"Demo with landing: {landing}")
    seed_mock_erp.seed(str(WORK / "mock_erp.sqlite"))
    server = mock_brreg_api.serve(8765)
    try:
        run("discover")
        run("load")
        first = {t: q(f"select count(*) from bronze.{t}")[0][0] for t in ("mock_erp_customer", "mock_erp_product", "mock_erp_sales_order", "mock_brreg_companies")}
        print("\nAfter first load:", first)

        seed_mock_erp.add_orders(str(WORK / "mock_erp.sqlite"), 25)
        mock_brreg_api.add_enheter(30)
        run("load")
        second = {t: q(f"select count(*) from bronze.{t}")[0][0] for t in first}
        print("\nAfter second load:", second)

        status = q("select status from bronze.mock_erp_sales_order where order_id = 1")[0][0]
        cols = {r[0] for r in q("select column_name from information_schema.columns where table_schema='bronze' and table_name='mock_erp_sales_order'")}
        types = dict(q("select column_name, data_type from information_schema.columns where table_schema='bronze' and table_name='mock_erp_sales_order'"))
        runs = q("select status, count(*) from ops.ingest_runs group by 1 order by 1")

        # End to end: the e2e tables load again and every bronze table is checked.
        run("e2e")

        # Schema evolution: version 2 of the ERP adds a column to three tables.
        seed_mock_erp.upgrade(str(WORK / "mock_erp.sqlite"))
        print("\nSource schema changed (version 2). customer and sales_order evolve; product is frozen.")
        run("load", expect_fail=True)
        drift = q("select error from ops.ingest_runs where status = 'failed' and target like '%mock_erp_product'")
        evolved = {
            t: {r[0] for r in q(f"select column_name from information_schema.columns where table_schema='bronze' and table_name='{t}'")}
            for t in ("mock_erp_customer", "mock_erp_sales_order", "mock_erp_product")
        }
        discounted = q("select count(*) from bronze.mock_erp_sales_order where discount = 10")[0][0]
        print(f"after version 2: customer.segment={'segment' in evolved['mock_erp_customer']}, sales_order.discount={'discount' in evolved['mock_erp_sales_order']} ({discounted} rows with 10%), product.supplier={'supplier' in evolved['mock_erp_product']}")

        # Keys and comments from the source catalog (+ ingestion.yaml).
        keys = {(r[0], r[1]): r[2] for r in q("select name, coalesce(ref_table, ''), status from ops.ingest_constraints")}
        table_comment = q("select comment from duckdb_tables() where schema_name='bronze' and table_name='mock_erp_customer'")[0][0] or ""
        col_comments = dict(q("select column_name, comment from duckdb_columns() where schema_name='bronze' and table_name='mock_erp_sales_order'"))
        print(f"keys: {sorted(keys)}")
        print(f"mock_erp_customer comment: {table_comment}")
        print(f"sales_order column comments: amount={col_comments.get('amount')!r}, discount={col_comments.get('discount')!r}, _batch_id={col_comments.get('_batch_id')!r}")
        contract = q("select count(distinct column_name) from ops.ingest_columns where source_table = 'sales_order'")[0][0]
        print(f"order 1 status: {status}; ops.ingest_runs: {runs}; columns in ops.ingest_columns for sales_order: {contract}")
        print(f"bronze.mock_erp_sales_order types: amount={types.get('amount')}, changed_at={types.get('changed_at')}")

        # Mock labelling and English columns.
        mock_tables = [r[0] for r in q("select distinct table_name from information_schema.tables where table_schema = 'bronze' and table_name not like '_dlt%'")]
        not_flagged = [t for t in mock_tables if q(f"select count(*) from bronze.{t} where _is_mock is not true")[0][0]]
        metadata = {"_loaded_at", "_batch_id", "_source_system", "_source_object", "_is_mock"} | ({"_landing_file"} if landing == "adls" else set())
        no_meta = {t: sorted(metadata - {r[0] for r in q(f"select column_name from information_schema.columns where table_schema = 'bronze' and table_name = '{t}'")}) for t in mock_tables}
        no_meta = {t: m for t, m in no_meta.items() if m}
        brreg_cols = {r[0] for r in q("select column_name from information_schema.columns where table_schema = 'bronze' and table_name = 'mock_brreg_companies'")} - {"_dlt_load_id", "_dlt_id"} - metadata
        english = {"org_number", "name", "org_form_code", "org_form", "registered_on", "vat_registered", "industry_code", "industry", "employees", "postal_code", "municipality_number", "municipality", "country", "bankrupt", "under_liquidation"}
        print(f"bronze tables: {sorted(mock_tables)}; company columns: {sorted(brreg_cols)}")

        sample = q("select _batch_id, _source_system, _source_object, _loaded_at from bronze.mock_erp_customer limit 1")
        print(f"metadata sample (mock_erp_customer): {sample}")

        problems = []
        if no_meta:
            problems.append(f"metadata columns missing: {no_meta}")
        if not all(t.startswith("mock_") for t in mock_tables) or not_flagged:
            problems.append(f"mock tables not labelled: {mock_tables}, rows without _is_mock in {not_flagged}")
        if brreg_cols != english:
            problems.append(f"company columns not the English set: {sorted(brreg_cols ^ english)}")
        if first != {"mock_erp_customer": 50, "mock_erp_product": 20, "mock_erp_sales_order": 500, "mock_brreg_companies": 240}:
            problems.append(f"first load counts {first}")
        if second["mock_erp_sales_order"] != 525 or second["mock_brreg_companies"] != 270:
            problems.append(f"incremental counts {second}")
        if status != "credited":
            problems.append("order 1 was not merged")
        if "internal_note" in cols:
            problems.append("excluded column landed")
        if not str(types.get("amount", "")).upper().startswith("DECIMAL"):
            problems.append(f"amount type {types.get('amount')} (expected DECIMAL from the catalog)")
        if any(s == "failed" for s, _ in runs):
            problems.append("a run failed")
        if not drift or "frozen" not in drift[0][0]:
            problems.append(f"the frozen table did not stop: {drift}")
        if "segment" not in evolved["mock_erp_customer"] or "discount" not in evolved["mock_erp_sales_order"] or "supplier" in evolved["mock_erp_product"]:
            problems.append(f"schema evolution: {evolved}")
        if discounted == 0:
            problems.append("no discount values arrived after the schema change")
        want_keys = {("pk_mock_erp_customer", ""), ("pk_mock_erp_product", ""), ("pk_mock_erp_sales_order", ""),
                     ("fk_mock_erp_sales_order_customer_id", "mock_erp_customer"), ("fk_mock_erp_sales_order_product_id", "mock_erp_product"),
                     ("pk_mock_brreg_companies", "")}
        if not want_keys <= set(keys):
            problems.append(f"keys missing: {sorted(want_keys - set(keys))}")
        if not table_comment.startswith("MOCK DATA") or "Customers of the mock retail chain" not in table_comment:
            problems.append(f"table comment: {table_comment!r}")
        if col_comments.get("amount") != "Order value, NOK excluding VAT." or "version 2" not in (col_comments.get("discount") or "") or not col_comments.get("_batch_id"):
            problems.append(f"column comments: {col_comments}")
        if problems:
            print("\nDEMO FAILED:\n  - " + "\n  - ".join(problems))
            sys.exit(1)
        print(f"\nDemo OK. Explore it: duckdb {WORK / 'lake.duckdb'}  (schemas bronze, ops)")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
