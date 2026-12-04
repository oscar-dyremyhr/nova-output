"""Where bronze lives: one class per data platform, picked by platform.type in config.yaml.

The runner (run.py) is the same for every platform. It asks the target for:
  - the dlt destination for a direct load,
  - how to load the landing zone (Parquet in the client's storage account) into bronze,
  - how to read bronze back for the e2e check,
  - platform hints (table comment, tags).

    databricks  implemented: dlt databricks destination, Auto Loader from the landing volume
    duckdb      local stand-in for the demo and CI (no cloud)
    snowflake   planned: dlt snowflake destination, COPY INTO from an external stage (verify)
    fabric      planned: dlt to OneLake / a Lakehouse (verify)

Adding a platform = one class here plus its entry in TARGETS. Nothing else in the
runner or in ingestion.yaml changes. The landing zone is always the client's own
storage account (dlt's filesystem destination), whatever the platform.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import dlt


def _lit(text: str) -> str:
    """Spark SQL string literal (backslash escapes too)."""
    return "'" + str(text).replace("\\", "\\\\").replace("'", "''") + "'"


class Target:
    name = ""
    implemented = True
    progress: str | None = None

    def __init__(self, catalog: str = "", warehouse_id: str = "", duckdb_file: str = "") -> None:
        self.catalog = catalog
        self.warehouse_id = warehouse_id
        self.duckdb_file = duckdb_file

    def check(self) -> str:
        """'' when the target has what it needs, else what is missing."""
        return "" if self.implemented else f"ingestion to platform.type={self.name} is planned, not built yet (docs/INGESTION.md)"

    def destination(self, catalog: str):
        raise NotImplementedError

    def landing_destination(self, landing_root: str):
        # Parquet files under <landing>/<schema>/<table>/, kept as the backup of every batch.
        return dlt.destinations.filesystem(bucket_url=landing_root, layout="{table_name}/{load_id}.{file_id}.{ext}")

    def default_landing_root(self) -> str:
        raise ValueError("--landing-path is required for landing: adls (Terraform output ingest_landing_path)")

    def load_landing(self, catalog: str, comment: str, tags: dict[str, str], **kw: Any) -> int:
        raise NotImplementedError

    def adapt(self, res: Any, comment: str, tags: dict[str, str]) -> None:
        """Platform hints for a direct load (comment, tags). Default: none."""

    def query(self, sql: str) -> list[tuple]:
        raise NotImplementedError

    def apply_comments(self, catalog: str, schema: str, table: str, table_comment: str, columns: dict[str, str]) -> str:
        """Table and column comments on bronze. Returns '' or what went wrong. Default: nothing."""
        return ""

    def apply_constraints(self, constraints: list) -> None:
        """Informational PK/FK constraints (constraints.Constraint), primary keys first.
        Sets each one's status and note. Default: only recorded in ops.ingest_constraints."""
        for c in constraints:
            if c.status == "planned":
                c.status, c.note = "recorded", f"{self.name}: constraints are only logged"

    def columns_sql(self, catalog: str, schema: str, table: str) -> str:
        return f"SELECT column_name FROM information_schema.columns WHERE table_schema = '{schema}' AND table_name = '{table}'"

    def full_name(self, catalog: str, schema: str, table: str) -> str:
        return f'"{schema}"."{table}"'


class DuckDBTarget(Target):
    name = "duckdb"
    # DuckDB can't add constraints to an existing table: they are only logged (base class).

    def _db(self) -> str:
        return str(Path(self.duckdb_file).resolve())

    def destination(self, catalog: str):
        return dlt.destinations.duckdb(credentials=self._db())

    def default_landing_root(self) -> str:
        return str(Path(self._db()).parent / "landing")

    def load_landing(self, catalog: str, comment: str, tags: dict[str, str], **kw: Any) -> int:
        from autoload import autoload_duckdb

        return autoload_duckdb(db_file=self._db(), **kw)

    def query(self, sql: str) -> list[tuple]:
        import duckdb

        with duckdb.connect(self._db(), read_only=True) as con:
            return con.execute(sql).fetchall()

    def apply_comments(self, catalog: str, schema: str, table: str, table_comment: str, columns: dict[str, str]) -> str:
        import duckdb

        def lit(x: str) -> str:  # DuckDB strings have no backslash escapes
            return "'" + x.replace("'", "''") + "'"

        with duckdb.connect(self._db()) as con:
            have = {r[0] for r in con.execute(self.columns_sql(catalog, schema, table)).fetchall()}
            if table_comment:
                con.execute(f'COMMENT ON TABLE "{schema}"."{table}" IS {lit(table_comment)}')
            for col, text in columns.items():
                if col in have:  # excluded or not-yet-seen columns have nothing to comment
                    con.execute(f'COMMENT ON COLUMN "{schema}"."{table}"."{col}" IS {lit(text)}')
        return ""


class DatabricksTarget(Target):
    name = "databricks"
    progress = "log"

    def check(self) -> str:
        return "" if self.catalog else "--catalog is required for platform databricks"

    def destination(self, catalog: str):
        # Inside a Databricks job dlt takes the host and a token from the job's own identity
        # (databricks-sdk default auth). (verify) on serverless jobs.
        creds: dict[str, Any] = {"catalog": catalog}
        if self.warehouse_id:
            creds["http_path"] = f"/sql/1.0/warehouses/{self.warehouse_id}"
        return dlt.destinations.databricks(credentials=creds)

    def load_landing(self, catalog: str, comment: str, tags: dict[str, str], **kw: Any) -> int:
        from autoload import autoload_databricks

        return autoload_databricks(catalog=catalog, comment=comment, tags=tags, **kw)

    def adapt(self, res: Any, comment: str, tags: dict[str, str]) -> None:
        if not (comment or tags):
            return
        from dlt.destinations.adapters import databricks_adapter

        databricks_adapter(res, table_comment=comment or None, table_tags=[{k: v} for k, v in tags.items()] or None)  # (verify) tags on UC

    # SQL on the platform: Spark inside a Databricks job; the SQL warehouse from anywhere else
    # (the local runner, make ingest-local), signed in with databricks-sdk default auth
    # (DATABRICKS_HOST + az login on a laptop).
    _conn = None

    def _sql(self, sql: str) -> list[tuple]:
        if os.environ.get("DATABRICKS_RUNTIME_VERSION"):
            from pyspark.sql import SparkSession

            return [tuple(r) for r in SparkSession.builder.getOrCreate().sql(sql).collect()]
        if not self.warehouse_id:
            raise ValueError("--warehouse-id is required outside Databricks (the SQL warehouse runs the SQL)")
        if self._conn is None:
            from urllib.parse import urlparse

            from databricks import sql as dbsql
            from databricks.sdk.core import Config

            cfg = Config()
            self._conn = dbsql.connect(server_hostname=urlparse(cfg.host).hostname, http_path=f"/sql/1.0/warehouses/{self.warehouse_id}",
                                       credentials_provider=lambda: cfg.authenticate)
        with self._conn.cursor() as cur:
            cur.execute(sql)
            return [tuple(r) for r in cur.fetchall()] if cur.description else []

    def _table_exists(self, catalog: str, schema: str, table: str) -> bool:
        return bool(self._sql(f"SELECT 1 FROM `{catalog}`.information_schema.tables WHERE table_schema = '{schema}' AND table_name = '{table}'"))

    def query(self, sql: str) -> list[tuple]:
        return self._sql(sql)

    def apply_comments(self, catalog: str, schema: str, table: str, table_comment: str, columns: dict[str, str]) -> str:
        full = f"`{catalog}`.`{schema}`.`{table}`"
        problems = []
        try:
            if table_comment:
                self._sql(f"COMMENT ON TABLE {full} IS {_lit(table_comment)}")
            have = {r[0] for r in self._sql(self.columns_sql(catalog, schema, table))}
            for col, text in columns.items():
                if col not in have:  # excluded or not-yet-seen columns have nothing to comment
                    continue
                self._sql(f"ALTER TABLE {full} ALTER COLUMN `{col}` COMMENT {_lit(text)}")
        except Exception as e:  # noqa: BLE001
            problems.append(str(e).strip().splitlines()[0][:300])
        return "; ".join(problems)

    def apply_constraints(self, constraints: list) -> None:
        """Unity Catalog informational constraints (not enforced). Existing names are left as
        they are, so a run with ONLY= never drops keys other tables point at. (verify) on serverless."""
        existing: dict[tuple[str, str, str], set[str]] = {}

        def have(c) -> set[str]:
            key = (c.catalog, c.schema, c.table)
            if key not in existing:
                rows = self._sql(
                    f"SELECT constraint_name FROM `{c.catalog}`.information_schema.table_constraints "
                    f"WHERE table_schema = '{c.schema}' AND table_name = '{c.table}'"
                )
                existing[key] = {r[0].lower() for r in rows}
            return existing[key]

        for c in sorted(constraints, key=lambda c: c.kind != "PRIMARY KEY"):
            if c.status != "planned":
                continue
            full = f"`{c.catalog}`.`{c.schema}`.`{c.table}`"
            cols = ", ".join(f"`{x}`" for x in c.columns)
            try:
                if c.name.lower() in have(c):
                    c.status = "exists"
                    continue
                if c.kind == "PRIMARY KEY":
                    for x in c.columns:  # a primary key needs NOT NULL columns
                        self._sql(f"ALTER TABLE {full} ALTER COLUMN `{x}` SET NOT NULL")
                    self._sql(f"ALTER TABLE {full} ADD CONSTRAINT `{c.name}` PRIMARY KEY ({cols})")
                else:
                    ref = f"`{c.catalog}`.`{c.ref_schema}`.`{c.ref_table}`"
                    if not self._table_exists(c.catalog, c.ref_schema, c.ref_table):
                        c.status, c.note = "skipped", f"{c.ref_schema}.{c.ref_table} is not in bronze yet"
                        continue
                    refcols = ", ".join(f"`{x}`" for x in c.ref_columns)
                    self._sql(f"ALTER TABLE {full} ADD CONSTRAINT `{c.name}` FOREIGN KEY ({cols}) REFERENCES {ref} ({refcols})")
                c.status = "applied"
                have(c).add(c.name.lower())
            except Exception as e:  # noqa: BLE001
                c.status, c.note = "failed", str(e).strip().splitlines()[0][:500]

    def columns_sql(self, catalog: str, schema: str, table: str) -> str:
        return f"SELECT column_name FROM `{catalog}`.information_schema.columns WHERE table_schema = '{schema}' AND table_name = '{table}'"

    def full_name(self, catalog: str, schema: str, table: str) -> str:
        return f"`{catalog}`.`{schema}`.`{table}`"


class SnowflakeTarget(Target):
    """Planned. Direct: dlt.destinations.snowflake. Landing: the same Parquet files, read
    through an external stage on the client's storage account with COPY INTO (verify)."""

    name = "snowflake"
    implemented = False


class FabricTarget(Target):
    """Planned. Direct: dlt to a Fabric warehouse or OneLake (verify which dlt supports).
    Landing: the same Parquet files, shortcut into the Lakehouse (verify)."""

    name = "fabric"
    implemented = False


TARGETS: dict[str, type[Target]] = {t.name: t for t in (DatabricksTarget, DuckDBTarget, SnowflakeTarget, FabricTarget)}
