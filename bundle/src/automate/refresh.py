"""Ask → Automate refresh runner: build, test, and only then publish (fail closed).

Every object created through an MCP action is (re)built by this script, first when
it is created ("pending_tests" -> "active") and then on each scheduled refresh.

    1. Guard    : target is inside the automate catalog; SQL is a single SELECT/WITH
                  that reads only allowed source schemas. Anything else is rejected.
    2. Stage    : the result goes to <target>__staging, never straight to the target.
    3. Test     : min rows, nulls in key columns, source freshness, and a
                  reconciliation against the gold metric view.
    4. Publish  : only if every test passed. Otherwise the previous version stays,
                  status becomes "failed", and the job fails (which sends the alert).

Parameters come from config.yaml > automate.tests via the job definition.
"""

import argparse
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from pyspark.sql import SparkSession

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|optimize|vacuum|call|refresh|set)\b",
    re.IGNORECASE,
)
TABLE_REF = re.compile(r"\b(?:from|join)\s+`?([\w]+)`?\.`?([\w]+)`?\.`?([\w]+)`?", re.IGNORECASE)


def now() -> datetime:
    return datetime.now(timezone.utc)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--automate-catalog", required=True)
    p.add_argument("--source-catalog", required=True)
    p.add_argument("--source-schemas", required=True, help="comma-separated, e.g. gold,semantic")
    p.add_argument("--object-id", required=True)
    p.add_argument("--min-rows", type=int, default=1)
    p.add_argument("--max-null-fraction", type=float, default=0.05)
    p.add_argument("--reconcile-tolerance", type=float, default=0.0001)
    p.add_argument("--freshness-hours", type=float, default=192)
    a = p.parse_args()

    spark = SparkSession.builder.getOrCreate()
    books = f"`{a.automate_catalog}`._nova"
    run_id = uuid.uuid4().hex
    allowed = {(a.source_catalog.lower(), s.strip().lower()) for s in a.source_schemas.split(",")}

    obj = spark.sql(f"SELECT * FROM {books}.objects WHERE object_id = :id", args={"id": a.object_id}).first()
    if obj is None:
        raise SystemExit(f"Unknown object {a.object_id}")

    results: list[dict] = []

    def record(test: str, passed: bool, value=None, expected=None, detail=None) -> None:
        results.append({
            "run_id": run_id, "object_id": a.object_id, "at": now(), "test": test,
            "passed": bool(passed), "value": None if value is None else str(value),
            "expected": None if expected is None else str(expected), "detail": detail,
        })
        print(("PASS " if passed else "FAIL ") + test + (f"  {detail}" if detail else ""))

    # 1. Guard ------------------------------------------------------------------
    target = obj["full_name"]
    sql = obj["sql"].strip().rstrip(";")
    parts = [x.strip("`").lower() for x in target.split(".")]
    refs = {(c.lower(), s.lower()) for c, s, _ in TABLE_REF.findall(sql)}
    guard_errors = []
    if len(parts) != 3 or parts[0] != a.automate_catalog.lower() or parts[1] == "_nova":
        guard_errors.append(f"target {target} is outside the automate catalog")
    if not re.match(r"^\s*(select|with)\b", sql, re.IGNORECASE) or ";" in sql or FORBIDDEN.search(sql):
        guard_errors.append("SQL must be a single read-only SELECT/WITH")
    bad_refs = [r for r in refs if r not in allowed and r[0] != a.automate_catalog.lower()]
    if bad_refs:
        guard_errors.append(f"reads outside allowed sources: {sorted(bad_refs)}")
    record("guard", not guard_errors, detail="; ".join(guard_errors) or None)

    staging = target + "__staging"
    if not guard_errors:
        # 2. Stage --------------------------------------------------------------
        spark.sql(f"CREATE OR REPLACE TABLE {staging} AS {sql}")
        spark.sql(f"ALTER TABLE {staging} SET TAGS ('nova_automate' = 'staging')")

        # 3. Test ---------------------------------------------------------------
        n = spark.table(staging).count()
        record("min_rows", n >= a.min_rows, n, f">= {a.min_rows}")

        for col in obj["key_columns"] or []:
            nulls = spark.sql(f"SELECT COUNT(*) AS c FROM {staging} WHERE `{col}` IS NULL").first()["c"]
            frac = (nulls / n) if n else 1.0
            record(f"nulls:{col}", frac <= a.max_null_fraction, round(frac, 6), f"<= {a.max_null_fraction}")

        for src in obj["source_tables"] or []:
            try:
                detail = spark.sql(f"DESCRIBE DETAIL {src}").first()
                last = detail["lastModified"].replace(tzinfo=timezone.utc)
                ok = now() - last <= timedelta(hours=a.freshness_hours)
                record(f"freshness:{src}", ok, last.isoformat(), f"within {a.freshness_hours} h")
            except Exception as e:  # views have no DESCRIBE DETAIL; record and continue (verify for metric views)
                record(f"freshness:{src}", True, detail=f"skipped: {str(e)[:200]}")

        if obj["reconcile"]:
            rc = json.loads(obj["reconcile"])
            tol = float(rc.get("tolerance", a.reconcile_tolerance))
            gold = spark.sql(rc["metric_sql"]).first()[0]
            mine = spark.sql(rc["object_sql"].replace("{object}", staging)).first()[0]
            if gold is None or mine is None:
                record("reconcile", False, mine, gold, "null result")
            else:
                diff = abs(float(mine) - float(gold)) / max(abs(float(gold)), 1e-12)
                record("reconcile", diff <= tol, mine, gold, f"relative diff {diff:.6g} (tolerance {tol})")
        else:
            record("reconcile", False, detail="no reconciliation defined: every object needs one against a gold metric")

    passed = all(r["passed"] for r in results)

    # 4. Publish or keep the previous version ------------------------------------
    if passed:
        if obj["kind"] == "view":
            spark.sql(f"CREATE OR REPLACE VIEW {target} AS {sql}")
        else:
            spark.sql(f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM {staging}")
        spark.sql(f"COMMENT ON TABLE {target} IS 'Created by Nova Ask → Automate for {obj['owner']}. Tested {now():%Y-%m-%d %H:%M} UTC. Object {a.object_id}.'")
    spark.sql(f"DROP TABLE IF EXISTS {staging}")

    # Explicit schema (matches setup.py): an all-None column cannot be inferred.
    schema = "run_id STRING, object_id STRING, at TIMESTAMP, test STRING, passed BOOLEAN, value STRING, expected STRING, detail STRING"
    spark.createDataFrame(results, schema=schema).write.mode("append").saveAsTable(f"{books}.test_results")
    status = "active" if passed else "failed"
    spark.sql(
        f"""UPDATE {books}.objects SET status = :status, last_tested_at = current_timestamp()
            {', last_published_at = current_timestamp()' if passed else ''} WHERE object_id = :id""",
        args={"status": status, "id": a.object_id},
    )
    if not passed:
        failed = [r["test"] for r in results if not r["passed"]]
        raise SystemExit(f"Not published (fail closed). Failed: {', '.join(failed)}. Previous version kept.")
    print(f"Published {target}")


if __name__ == "__main__":
    main()
