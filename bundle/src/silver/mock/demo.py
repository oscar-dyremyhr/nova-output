"""Mocked end-to-end run of `make scaffold` + the silver layer, on a laptop or in CI.

Builds on the ingestion demo (bundle/src/ingest/dlt/mock/demo.py): its DuckDB file
stands in for Unity Catalog, with the mock ERP and the mock Enhetsregisteret in bronze.

1. Run the ingestion demo (skip with --reuse when it already ran), copy its lake.
2. `scaffold.py`: draft a dbt project from bronze (columns, comments, keys, cursor).
3. `dbt build` on DuckDB: current rows per key, key + orphan tests, all pass.
4. The client takes over: turns on history for customers (nova_scaffold.yml) and edits
   the customer model. Bronze changes: product gets a new column (supplier).
5. `scaffold.py` again: the edited files are kept (new draft in .nova/proposed/), the
   untouched product model is refreshed with supplier, the history snapshot is new.
6. Data changes in bronze: a customer is renamed (history gets a second version), an
   older duplicate of order 1 lands (silver keeps the newest), an order points at a
   customer that does not exist (the orphan test warns, the build still passes).
7. A customer with no key (null) lands: the primary key test fails the build (fail closed).
8. Check the results and fail loudly if anything is off (CI uses this as the test).

    make scaffold-demo          # needs requirements-local.txt here and in ../ingest/dlt
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
SILVER = HERE.parent
INGEST_DEMO = SILVER.parent / "ingest" / "dlt" / "mock"
WORK = HERE / ".demo"
LAKE = WORK / "lake.duckdb"
OUT = WORK / "client" / "transforms"


def sh(cmd: list[str], expect_fail: bool = False, **kw) -> None:
    print(f"\n$ {' '.join(str(c) for c in cmd)}", flush=True)
    rc = subprocess.run(cmd, **kw).returncode
    if (rc != 0) != expect_fail:
        sys.exit(f"exited {rc}, expected {'failure' if expect_fail else 'success'}")


def scaffold(*extra: str) -> None:
    sh([sys.executable, str(SILVER / "scaffold.py"), "--out", str(OUT), "--tables-file", str(INGEST_DEMO / ".demo" / "ingestion.yaml"),
        "--platform", "duckdb", "--duckdb-file", str(LAKE), *extra])


def dbt(*args: str, expect_fail: bool = False) -> None:
    exe = shutil.which("dbt") or str(Path(sys.executable).parent / "dbt")
    env = {**os.environ, "NOVA_DUCKDB_FILE": str(LAKE), "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    sh([exe, *args, "--project-dir", str(OUT), "--profiles-dir", str(OUT / "profiles"), "--target", "duckdb"], expect_fail=expect_fail, env=env)


def results() -> dict[str, str]:
    data = json.loads((OUT / "target" / "run_results.json").read_text())
    return {r["unique_id"].split(".")[-2] if r["unique_id"].startswith("test.") else r["unique_id"].split(".")[-1]: r["status"] for r in data["results"]}


def sql(statement: str, read_only: bool = False):
    with duckdb.connect(str(LAKE), read_only=read_only) as con:
        return con.execute(statement).fetchall()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--reuse", action="store_true", help="use the ingestion demo's lake as it is (don't run it again)")
    a = p.parse_args()

    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    if not a.reuse or not (INGEST_DEMO / ".demo" / "lake.duckdb").exists():
        sh([sys.executable, str(INGEST_DEMO / "demo.py"), "--landing", "direct"])
    shutil.copy(INGEST_DEMO / ".demo" / "lake.duckdb", LAKE)
    problems: list[str] = []

    # 2-3. First draft, first build.
    scaffold()
    dbt("build")
    first = results()
    bad = {k: v for k, v in first.items() if v not in ("success", "pass")}
    if bad:
        problems.append(f"first build not clean: {bad}")
    n_bronze = sql("select count(distinct order_id) from bronze.mock_erp_sales_order", True)[0][0]
    n_silver = sql("select count(*) from silver.mock_erp_sales_order", True)[0][0]
    if n_bronze != n_silver:
        problems.append(f"silver orders {n_silver} != distinct bronze orders {n_bronze}")

    # 4. The client takes over; bronze grows a column.
    opts = OUT / "nova_scaffold.yml"
    opts.write_text(opts.read_text().replace("tables: {}", "tables:\n  mock_erp_customer: { history: true }", 1))
    model = OUT / "models" / "silver" / "mock_erp_customer.sql"
    model.write_text(model.read_text().replace("    city,\n", "    city,\n    upper(city) as city_upper,  -- added by the client\n", 1))
    if "city_upper" not in model.read_text():
        problems.append("could not edit the customer model (did the draft change?)")
    sql("alter table bronze.mock_erp_product add column supplier varchar")
    sql("update bronze.mock_erp_product set supplier = 'Nordic Supply AS'")

    # 5. Draft again: edits kept, the rest refreshed.
    scaffold()
    lock = json.loads((OUT / ".nova" / "scaffold.lock.json").read_text())["files"]
    if "city_upper" not in model.read_text():
        problems.append("scaffold overwrote the client's edit")
    if not (OUT / ".nova" / "proposed" / "models" / "silver" / "mock_erp_customer.sql").exists():
        problems.append("no proposal written next to the edited model")
    if "supplier" not in (OUT / "models" / "silver" / "mock_erp_product.sql").read_text():
        problems.append("the untouched product model did not get the new column")
    if not (OUT / "snapshots" / "mock_erp_customer_history.yml").exists() or "snapshots/mock_erp_customer_history.yml" not in lock:
        problems.append("history snapshot for customers was not drafted")
    dbt("build")

    # Deleted stays deleted.
    (OUT / "models" / "silver" / "mock_brreg_companies.yml").unlink()
    scaffold()
    if (OUT / "models" / "silver" / "mock_brreg_companies.yml").exists():
        problems.append("a file the client deleted came back")

    # 6. Data changes in bronze.
    sql("update bronze.mock_erp_customer set name = name || ' (renamed)', _loaded_at = now() where customer_id = 1")
    sql("""insert into bronze.mock_erp_sales_order by name
           select * replace (changed_at - interval 30 day as changed_at, _loaded_at - interval 1 day as _loaded_at, 'stale-copy' as status)
           from bronze.mock_erp_sales_order where order_id = 1""")
    sql("""insert into bronze.mock_erp_sales_order by name
           select * replace (999999 as order_id, 999999 as customer_id) from bronze.mock_erp_sales_order where order_id = 2""")
    dbt("build")
    third = results()
    versions = sql("select count(*), count(*) filter (where dbt_valid_to is null) from silver.mock_erp_customer_history where customer_id = 1", True)[0]
    order1 = sql("select count(*), max(status) from silver.mock_erp_sales_order where order_id = 1", True)[0]
    city_upper = sql("select count(*) from silver.mock_erp_customer where city_upper = upper(city)", True)[0][0]
    fk_test = next((k for k in third if k.startswith("relationships_mock_erp_sales_order_customer_id")), "")
    if versions != (2, 1):
        problems.append(f"history for customer 1: {versions} (want 2 versions, 1 open)")
    if order1[0] != 1 or order1[1] == "stale-copy":
        problems.append(f"order 1 in silver: {order1} (want one row, the newest)")
    if not city_upper:
        problems.append("the client's column is not in silver")
    if third.get(fk_test) != "warn":
        problems.append(f"orphan order not caught as a warning: {fk_test} = {third.get(fk_test)}")

    # 7. A key that is null: fail closed.
    sql("insert into bronze.mock_erp_customer by name select * replace (null as customer_id) from bronze.mock_erp_customer where customer_id = 2")
    dbt("build", expect_fail=True)
    fourth = results()
    nn = next((k for k in fourth if k.startswith("not_null_mock_erp_customer_customer_id")), "")
    if fourth.get(nn) != "fail":
        problems.append(f"null customer key not caught: {nn} = {fourth.get(nn)}")

    print("\nfirst build:", ", ".join(f"{k}={v}" for k, v in sorted(first.items())))
    print(f"history for customer 1: {versions[0]} versions, {versions[1]} open; order 1 in silver: {order1}; orphan test: {third.get(fk_test)}; null key: {fourth.get(nn)}")
    if problems:
        print("\nDEMO FAILED:\n  - " + "\n  - ".join(problems))
        sys.exit(1)
    print(f"\nDemo OK. The drafted project: {OUT}\nExplore silver: duckdb {LAKE}  (schemas bronze, silver)")


if __name__ == "__main__":
    main()
