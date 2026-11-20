"""Run golden tests and write results to <catalog>.ops.golden_test_results.

Exit code is non-zero when any test fails, so the job (and CI) goes red before a
wrong definition reaches users.
"""

import argparse
import os
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import yaml
from pyspark.sql import SparkSession

def script_dir(files_root: str | None, sub: str) -> Path:
    """Folder of this script. A Databricks spark_python_task has no __file__, so the
    job passes --files ${workspace.file_path}; __file__ / argv[0] are local fallbacks."""
    if files_root:
        return Path(files_root) / "src" / sub
    try:
        return Path(os.path.dirname(os.path.abspath(__file__)))  # noqa: F821
    except NameError:
        return Path(os.path.dirname(os.path.abspath(sys.argv[0])))



def scalar(spark: SparkSession, sql: str):
    row = spark.sql(sql).first()
    return None if row is None else row["value"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--files", default=None, help="Bundle files root (${workspace.file_path}).")
    args = parser.parse_args()
    HERE = script_dir(args.files, "tests")
    spark = SparkSession.builder.getOrCreate()
    run_id = str(uuid.uuid4())
    started = datetime.now(timezone.utc)

    results = []
    for f in sorted((HERE / "golden").glob("*.yaml")):
        for t in yaml.safe_load(f.read_text())["tests"]:
            sub = lambda s: s.replace("${catalog}", f"`{args.catalog}`")
            error, metric, reference = None, None, None
            try:
                metric = scalar(spark, sub(t["metric_sql"]))
                reference = scalar(spark, sub(t["reference_sql"]))
                tol = Decimal(str(t.get("tolerance", 0)))
                ok = metric is not None and reference is not None and abs(
                    Decimal(str(metric)) - Decimal(str(reference))
                ) <= tol
                if ok and "expected" in t:
                    ok = abs(Decimal(str(metric)) - Decimal(str(t["expected"]))) <= tol
            except Exception as e:  # noqa: BLE001 - report every failure, don't stop
                ok, error = False, str(e)[:2000]
            results.append(
                {
                    "run_id": run_id,
                    "run_at": started.isoformat(),
                    "test_id": t["id"],
                    "suite": f.stem,
                    "question_nb": t.get("question_nb"),
                    "metric_value": None if metric is None else str(metric),
                    "reference_value": None if reference is None else str(reference),
                    "expected_value": None if "expected" not in t else str(t["expected"]),
                    "passed": bool(ok),
                    "error": error,
                }
            )
            print(("PASS " if ok else "FAIL ") + t["id"] + (f"  {error}" if error else ""))

    # Explicit schema: Spark cannot infer a type for a column that is None in every
    # row (e.g. error when all tests pass), which fails with CANNOT_DETERMINE_TYPE.
    schema = (
        "run_id STRING, run_at STRING, test_id STRING, suite STRING, question_nb STRING, "
        "metric_value STRING, reference_value STRING, expected_value STRING, "
        "passed BOOLEAN, error STRING"
    )
    spark.createDataFrame(results, schema=schema).write.mode("append").option("mergeSchema", "true").saveAsTable(
        f"`{args.catalog}`.ops.golden_test_results"
    )
    failed = [r["test_id"] for r in results if not r["passed"]]
    print(f"{len(results) - len(failed)}/{len(results)} passed")
    if failed:
        raise SystemExit(f"Golden tests failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
