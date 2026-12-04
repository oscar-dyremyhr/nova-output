"""Landing zone -> bronze, for tables with `landing: adls` in ingestion.yaml.

dlt has already written the batch as Parquet files to the landing zone
(<landing>/<schema>/<table>/<load_id>.<file_id>.parquet). The files stay there as a
backup of every load. This module loads the files it has not seen before into the
bronze table and applies the table's real write disposition:

    replace  the newest batch becomes the table
    merge    newest row per primary key wins (by batch, then load time), upsert
    append   every new row is added

Two implementations with the same behaviour:
- Databricks: Auto Loader (cloudFiles, trigger availableNow) with a checkpoint next to
  the files, so each file is loaded exactly once.
- DuckDB (the local demo and CI): a small stand-in that remembers the files it loaded.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _bq(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


# ── DuckDB stand-in ────────────────────────────────────────────────────────────


def autoload_duckdb(
    db_file: str,
    landing_root: str,
    schema: str,
    table: str,
    disposition: str,
    primary_key: list[str],
    batch_col: str,
    loaded_col: str,
    landing_file_col: str | None,
    batch_id: str = "",
    evolve: bool = True,
) -> int:
    import duckdb

    src = Path(landing_root) / schema / table
    state_file = Path(landing_root) / "_autoload" / f"{schema}.{table}.json"
    seen = set(json.loads(state_file.read_text())) if state_file.exists() else set()
    new = sorted(str(p) for p in src.rglob("*.parquet") if str(p) not in seen)
    if not new:
        return 0

    files = "[" + ", ".join("'" + f.replace("'", "''") + "'" for f in new) + "]"
    if landing_file_col:
        sel = f"SELECT * EXCLUDE (filename), filename AS {_q(landing_file_col)} FROM read_parquet({files}, union_by_name = true, filename = true)"
    else:
        sel = f"SELECT * FROM read_parquet({files}, union_by_name = true)"
    target = f"{_q(schema)}.{_q(table)}"

    con = duckdb.connect(db_file)
    try:
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {_q(schema)}")
        con.execute(f"CREATE OR REPLACE TEMP VIEW _new AS {sel}")
        if disposition == "replace":
            con.execute(f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM _new WHERE {_q(batch_col)} = (SELECT max({_q(batch_col)}) FROM _new)")
            n = con.execute(f"SELECT count(*) FROM {target}").fetchone()[0]
        else:
            con.execute(f"CREATE TABLE IF NOT EXISTS {target} AS SELECT * FROM _new LIMIT 0")
            have = {r[0] for r in con.execute(f"DESCRIBE {target}").fetchall()}
            for name, typ, *_ in con.execute("DESCRIBE _new").fetchall():
                if name not in have:  # schema evolution: new source column
                    con.execute(f"ALTER TABLE {target} ADD COLUMN {_q(name)} {typ}")
            rows = "_new"
            if disposition == "merge" and primary_key:
                keys = ", ".join(_q(k) for k in primary_key)
                con.execute(
                    f"CREATE OR REPLACE TEMP VIEW _latest AS SELECT * FROM _new "
                    f"QUALIFY row_number() OVER (PARTITION BY {keys} ORDER BY {_q(batch_col)} DESC, {_q(loaded_col)} DESC) = 1"
                )
                con.execute(f"DELETE FROM {target} WHERE ({keys}) IN (SELECT {keys} FROM _latest)")
                rows = "_latest"
            n = con.execute(f"SELECT count(*) FROM {rows}").fetchone()[0]
            con.execute(f"INSERT INTO {target} BY NAME SELECT * FROM {rows}")
    finally:
        con.close()

    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(sorted(seen | set(new))))
    return int(n)


# ── Databricks: Auto Loader ────────────────────────────────────────────────────


def autoload_databricks(
    catalog: str,
    landing_root: str,
    schema: str,
    table: str,
    disposition: str,
    primary_key: list[str],
    batch_col: str,
    loaded_col: str,
    landing_file_col: str | None,
    batch_id: str = "",
    evolve: bool = True,
    comment: str = "",
    tags: dict[str, str] | None = None,
) -> int:
    """Auto Loader from the landing volume into <catalog>.<schema>.<table>. Returns rows written.

    (verify) on serverless: cloudFiles with trigger(availableNow=True), _metadata.file_path,
    foreachBatch + Delta MERGE, checkpoints on a Unity Catalog volume.
    """
    from pyspark.sql import SparkSession, Window
    from pyspark.sql import functions as F

    spark = SparkSession.builder.getOrCreate()
    # New source columns: per write (mergeSchema / WITH SCHEMA EVOLUTION). Serverless does not
    # allow the session-wide spark.databricks.delta.schema.autoMerge.enabled.
    src = f"{landing_root}/{schema}/{table}"
    checkpoint = f"{landing_root}/_checkpoints/{schema}/{table}"
    target = f"{_bq(catalog)}.{_bq(schema)}.{_bq(table)}"

    def exists() -> bool:
        return spark.catalog.tableExists(f"{catalog}.{schema}.{table}")

    def batch(df: Any, _epoch: int) -> None:
        if df.isEmpty():
            return
        if disposition == "replace":
            newest = df.agg(F.max(batch_col)).first()[0]
            out = df.filter(F.col(batch_col) == newest)
            # mergeSchema, not overwriteSchema: the table (its comments, keys, NOT NULLs) stays;
            # new source columns are added, columns gone from the source stay (null).
            out.write.mode("overwrite").option("mergeSchema", "true").saveAsTable(target)
        elif disposition == "merge" and primary_key and exists():
            w = Window.partitionBy(*primary_key).orderBy(F.col(batch_col).desc(), F.col(loaded_col).desc())
            out = df.withColumn("__rn", F.row_number().over(w)).filter("__rn = 1").drop("__rn")
            on = " AND ".join(f"t.{_bq(k)} = s.{_bq(k)}" for k in primary_key)
            view = f"_nova_landing_{schema}_{table}"
            out.createOrReplaceTempView(view)
            out.sparkSession.sql(  # (verify) MERGE WITH SCHEMA EVOLUTION on serverless
                f"MERGE WITH SCHEMA EVOLUTION INTO {target} t USING {_bq(view)} s ON {on} "
                "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
            )
        else:
            out = df
            out.write.mode("append").option("mergeSchema", "true").saveAsTable(target)

    def run_stream() -> None:
        stream = (
            spark.readStream.format("cloudFiles")
            .option("cloudFiles.format", "parquet")
            .option("cloudFiles.schemaLocation", f"{checkpoint}/schema")
            .option("cloudFiles.schemaEvolutionMode", "addNewColumns")
            .load(src)
        )
        if landing_file_col:
            stream = stream.withColumn(landing_file_col, F.col("_metadata.file_path"))
        q = stream.writeStream.foreachBatch(batch).option("checkpointLocation", checkpoint).trigger(availableNow=True).start()
        q.awaitTermination()

    try:
        run_stream()
    except Exception as e:  # noqa: BLE001
        # addNewColumns stops the stream once when a new column appears, after recording it. Run again.
        if "UNKNOWN_FIELD" not in str(e) and "UnknownFieldException" not in str(e):
            raise
        run_stream()

    rows = 0
    if exists() and evolve:
        # Safe type changes (int -> bigint, float -> double, wider decimals) widen the column
        # instead of failing the write. (verify) Delta type widening on serverless.
        spark.sql(f"ALTER TABLE {target} SET TBLPROPERTIES ('delta.enableTypeWidening' = 'true')")
    if exists():
        # foreachBatch runs in its own process on serverless (Spark Connect), so count in the
        # table: rows this run wrote carry its batch id (replace keeps only that batch).
        if batch_id:
            rows = spark.sql(f"SELECT count(*) FROM {target} WHERE {_bq(batch_col)} = '{batch_id}'").first()[0]
        if comment:
            spark.sql(f"COMMENT ON TABLE {target} IS '{comment.replace(chr(39), chr(39) * 2)}'")
        if tags:
            pairs = ", ".join(f"'{k}' = '{v}'" for k, v in tags.items())
            spark.sql(f"ALTER TABLE {target} SET TAGS ({pairs})")
    return int(rows)
