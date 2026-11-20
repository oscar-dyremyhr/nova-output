"""Ask → Automate: create the bookkeeping tables in <automate catalog>._nova.

Idempotent. Run once after `make bundle-deploy` when automate.enabled is true
(job nova-automate-setup). No-op when --automate-catalog is empty.
"""

import argparse

from pyspark.sql import SparkSession

DDL = {
    # One row per object an MCP action created. The gateway inserts; the refresh runner updates status.
    "objects": """
        object_id        STRING  NOT NULL COMMENT 'Stable id, e.g. obj_7f3a…',
        full_name        STRING  NOT NULL COMMENT 'catalog.schema.name inside the automate catalog',
        kind             STRING  NOT NULL COMMENT 'view | table',
        sql              STRING  NOT NULL COMMENT 'The SELECT that defines it. Reads source schemas only.',
        source_tables    ARRAY<STRING>    COMMENT 'Fully qualified sources, checked for freshness',
        key_columns      ARRAY<STRING>    COMMENT 'Columns that must not be null',
        reconcile        STRING           COMMENT 'JSON: {metric_sql, object_sql, tolerance}: check against the gold metric view',
        question         STRING           COMMENT 'The question that led to it (as typed by the user)',
        owner            STRING  NOT NULL COMMENT 'User principal name of the creator',
        schedule_cron    STRING           COMMENT 'Quartz cron if scheduled, else null',
        job_id           BIGINT           COMMENT 'Databricks job id of the refresh, if scheduled',
        status           STRING  NOT NULL COMMENT 'pending_tests | active | failed | paused | retired',
        last_tested_at   TIMESTAMP,
        last_published_at TIMESTAMP,
        created_at       TIMESTAMP NOT NULL
    """,
    # Append-only audit of every write tool call (who, what, confirmed?, outcome). No prompt text beyond `question`.
    "actions": """
        action_id    STRING    NOT NULL,
        at           TIMESTAMP NOT NULL,
        user         STRING    NOT NULL,
        client       STRING             COMMENT 'claude | chatgpt | copilot | other',
        tool         STRING    NOT NULL COMMENT 'save_as_view | save_as_table | schedule_refresh | create_pipeline | delete_object',
        object_id    STRING,
        confirmed    BOOLEAN            COMMENT 'User confirmed in the chat (required for confirm_actions)',
        outcome      STRING    NOT NULL COMMENT 'ok | rejected | failed',
        detail       STRING
    """,
    "test_results": """
        run_id       STRING    NOT NULL,
        object_id    STRING    NOT NULL,
        at           TIMESTAMP NOT NULL,
        test         STRING    NOT NULL COMMENT 'guard | min_rows | nulls:<col> | freshness:<table> | reconcile',
        passed       BOOLEAN   NOT NULL,
        value        STRING,
        expected     STRING,
        detail       STRING
    """,
}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--automate-catalog", default="")
    args = p.parse_args()
    if not args.automate_catalog:
        print("automate catalog not set: nothing to do")
        return
    spark = SparkSession.builder.getOrCreate()
    for name, cols in DDL.items():
        table = f"`{args.automate_catalog}`._nova.{name}"
        spark.sql(f"CREATE TABLE IF NOT EXISTS {table} ({cols})")
        print(f"ok {table}")


if __name__ == "__main__":
    main()
