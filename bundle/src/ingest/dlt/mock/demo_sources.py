"""Mocked end-to-end run of every non-SQL source type and of schedules, on a laptop or in CI.

1. Seed a folder of MOCK web shop exports (seed_mock_shop.py: daily order CSVs, a returns
   JSONL file, a budget workbook) and serve it three ways: as a plain folder, over a local
   SFTP server (mock_sftp.py) and as a SharePoint library behind a mock Microsoft Graph
   (mock_saas_api.py), which also mocks HubSpot and Salesforce.
2. `run.py --mode discover`, then `--mode load` for every table, into DuckDB.
3. Two days pass: two new order files, five new Salesforce accounts and three changed ones.
   `--schedule hourly` loads only the hourly tables (the SFTP orders and Salesforce): only
   the new files and the changed accounts come through. Then `--schedule nightly` picks up
   the new files in the folder too.
4. `--mode e2e`, and schedule_jobs.py renders one Databricks job per schedule.
5. Check everything and fail loudly if anything is off (CI uses this as the test).

    make ingest-demo-sources                  # landing: direct
    make ingest-demo-sources LANDING=adls     # via the landing zone (Parquet, then the Auto Loader stand-in)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml

HERE = Path(__file__).resolve().parent
RUN = HERE.parent / "run.py"
WORK = HERE / ".demo_sources"
CONFIG = WORK / "ingestion.yaml"
SFTP_PORT, API_PORT = 2222, 8766

sys.path.insert(0, str(HERE))
import mock_saas_api  # noqa: E402
import mock_sftp  # noqa: E402
import seed_mock_shop  # noqa: E402

os.environ.update(
    NOVA_SECRET_MOCK_SFTP_PASSWORD="mock-only",
    NOVA_SECRET_MOCK_SHAREPOINT_SECRET="mock-client-secret",
    NOVA_SECRET_MOCK_HUBSPOT_TOKEN=mock_saas_api.TOKEN,
    NOVA_SECRET_MOCK_SALESFORCE_SECRET="mock-client-secret",
)


def run(*extra: str, expect_fail: bool = False) -> None:
    cmd = [sys.executable, str(RUN), "--tables-file", str(CONFIG), "--platform", "duckdb",
           "--duckdb-file", str(WORK / "lake.duckdb"), "--pipelines-dir", str(WORK / "pipelines"), "--catalog", "nova_demo", *extra]
    print(f"\n$ run.py {' '.join(extra)} (platform: duckdb)", flush=True)
    rc = subprocess.run(cmd).returncode
    if (rc != 0) != expect_fail:
        sys.exit(f"run.py {' '.join(extra)} exited {rc}, expected {'failure' if expect_fail else 'success'}")


def q(sql: str):
    with duckdb.connect(str(WORK / "lake.duckdb"), read_only=True) as con:
        return con.execute(sql).fetchall()


def count(table: str) -> int:
    return q(f"select count(*) from bronze.{table}")[0][0]


def columns(table: str) -> set[str]:
    return {r[0] for r in q(f"select column_name from information_schema.columns where table_schema='bronze' and table_name='{table}'")}


TABLES = ["mock_shop_orders", "mock_shop_returns", "mock_shop_budget", "mock_partner_orders",
          "mock_sharepoint_budget", "mock_hubspot_contacts", "mock_salesforce_account"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--landing", choices=["direct", "adls"], default="direct")
    landing = ap.parse_args().landing
    print(f"Sources demo with landing: {landing}")
    shutil.rmtree(WORK, ignore_errors=True)
    (WORK / "files").mkdir(parents=True)
    files = WORK / "files"
    first_files = seed_mock_shop.seed(str(files), days=7, today="2026-11-01")
    sock, host_key = mock_sftp.serve(SFTP_PORT, str(files), "mock-only")
    api = mock_saas_api.serve(API_PORT, str(files))

    cfg = yaml.safe_load((HERE / "ingestion_sources.yaml").read_text())
    cfg["sources"]["mock_shop"]["bucket_url"] = str(files)
    cfg["defaults"]["landing"] = landing
    cfg["sources"]["mock_partner"]["sftp"]["host_key"] = f"{host_key.get_name()} {host_key.get_base64()}"
    CONFIG.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))
    try:
        run("--mode", "discover")
        run("--mode", "load")
        first = {t: count(t) for t in TABLES}
        print("\nAfter the first load:", first)
        orders_1 = sum(v for k, v in first_files.items() if k.startswith("orders/"))

        # Two days later: two new order files; Salesforce gets 5 new accounts and 3 edits.
        later = seed_mock_shop.seed(str(files), days=9, today="2026-11-03")
        new_orders = sum(v for k, v in later.items() if k.startswith("orders/")) - orders_1
        when = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
        mock_saas_api.touch_accounts([0, 1, 2], when)
        mock_saas_api.add_accounts(5, when)

        run("--mode", "load", "--schedule", "hourly")
        hourly = {t: count(t) for t in TABLES}
        print("\nAfter the hourly run:", hourly)
        run_tables = q("select distinct target from ops.ingest_runs where schedule = 'hourly'")
        changed = q("select count(*) from bronze.mock_salesforce_account where industry = 'Changed industry'")[0][0]

        run("--mode", "load", "--schedule", "nightly")
        nightly = {t: count(t) for t in TABLES}
        print("\nAfter the nightly run:", nightly)

        run("--mode", "e2e")

        jobs_file = WORK / "nova_ingest_schedules.job.yml"
        subprocess.run([sys.executable, str(HERE.parent / "schedule_jobs.py"), str(CONFIG), str(HERE.parents[3] / "resources" / "nova_ingest.job.yml"), str(jobs_file)], check=True)
        jobs = yaml.safe_load(jobs_file.read_text())["resources"]["jobs"]
        print(f"\nScheduled jobs: { {k: v['schedule']['quartz_cron_expression'] for k, v in jobs.items()} }")

        problems = []
        want_first = {"mock_shop_orders": orders_1, "mock_shop_returns": first_files["returns/returns.jsonl"], "mock_shop_budget": 36,
                      "mock_partner_orders": orders_1, "mock_sharepoint_budget": 36, "mock_hubspot_contacts": 230, "mock_salesforce_account": 120}
        if first != want_first:
            problems.append(f"first load {first}, expected {want_first}")
        if hourly["mock_partner_orders"] != orders_1 + new_orders or hourly["mock_salesforce_account"] != 125:
            problems.append(f"hourly run: partner orders {hourly['mock_partner_orders']} (want {orders_1 + new_orders}), accounts {hourly['mock_salesforce_account']} (want 125)")
        if hourly["mock_shop_orders"] != orders_1:
            problems.append("a nightly table loaded in the hourly run")
        if {r[0].rsplit('.', 1)[-1] for r in run_tables} != {"mock_partner_orders", "mock_salesforce_account"}:
            problems.append(f"hourly run loaded {run_tables}")
        if changed != 3:
            problems.append(f"changed Salesforce accounts merged: {changed} (want 3)")
        if nightly["mock_shop_orders"] != orders_1 + new_orders or nightly["mock_sharepoint_budget"] != 36:
            problems.append(f"nightly run: shop orders {nightly['mock_shop_orders']}, sharepoint budget {nightly['mock_sharepoint_budget']}")
        meta = {"_loaded_at", "_batch_id", "_source_system", "_source_object", "_is_mock"}
        for t in TABLES:
            cols = columns(t)
            need = meta | ({"_source_file"} if not t.startswith(("mock_hubspot", "mock_salesforce")) else set())
            if not need <= cols:
                problems.append(f"{t}: missing {sorted(need - cols)}")
            if q(f"select count(*) from bronze.{t} where _is_mock is not true")[0][0]:
                problems.append(f"{t}: rows without _is_mock")
        hub = columns("mock_hubspot_contacts")
        if not {"email", "firstname", "lifecycle_stage", "last_modified"} <= hub or "properties" in hub:
            problems.append(f"HubSpot properties not lifted to columns: {sorted(hub)}")
        if "attributes" in columns("mock_salesforce_account"):
            problems.append("Salesforce attributes column landed")
        types = dict(q("select column_name, data_type from information_schema.columns where table_schema='bronze' and table_name='mock_shop_orders'"))
        if types.get("quantity") not in ("BIGINT", "INTEGER") or types.get("unit_price_nok") != "DOUBLE":
            problems.append(f"CSV types not inferred: {types}")
        ptypes = dict(q("select column_name, data_type from information_schema.columns where table_schema='bronze' and table_name='mock_partner_orders'"))
        if ptypes.get("quantity") != "VARCHAR":
            problems.append(f"read.types: text not applied: {ptypes}")
        files_seen = q("select count(distinct _source_file) from bronze.mock_shop_orders")[0][0]
        if files_seen != 9:
            problems.append(f"_source_file: {files_seen} distinct files (want 9)")
        if set(jobs) != {"nova_ingest_nightly", "nova_ingest_hourly", "nova_ingest_morning"} or jobs["nova_ingest_hourly"]["schedule"]["quartz_cron_expression"] != "0 0 * ? * MON-FRI":
            problems.append(f"scheduled jobs: {sorted(jobs)}")
        if problems:
            print("\nDEMO FAILED:\n  - " + "\n  - ".join(problems))
            sys.exit(1)
        print(f"\nSources demo OK. Explore it: duckdb {WORK / 'lake.duckdb'}  (schemas bronze, ops)")
    finally:
        api.shutdown()
        sock.close()


if __name__ == "__main__":
    main()
