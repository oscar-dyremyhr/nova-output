"""What `make scaffold` knows about bronze, read from the platform where bronze lives.

Every fact comes from something the framework already writes, so it works the same on
every platform:

    tables      <catalog>.ops.ingest_runs         the bronze tables nova-ingest has loaded, with load + mock flag
    columns     <catalog>.information_schema      names, types and comments as they are in bronze now
                (DuckDB: duckdb_columns())        (after renames, dlt naming and schema evolution)
    keys        <catalog>.ops.ingest_constraints  primary and foreign keys from the source catalog or ingestion.yaml,
                                                  the latest run per table (informational in Unity Catalog)
    cursor      clients/<client>/ingestion.yaml   the incremental cursor column, renamed like bronze

Reading only: nothing in bronze or ops changes. On Databricks it reads through the
client's SQL warehouse with your own login (az login / databricks auth), like the
ingestion dashboard. (verify) databricks-sql-connector with databricks-sdk auth.
"""

from __future__ import annotations

import fnmatch
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

INGEST_DIR = Path(__file__).resolve().parent.parent / "ingest" / "dlt"
sys.path.insert(0, str(INGEST_DIR))

from ingest_config import IngestionConfig  # noqa: E402

PLATFORMS = ("databricks", "duckdb", "snowflake", "fabric")
_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


@dataclass
class Column:
    name: str
    data_type: str
    comment: str = ""


@dataclass
class ForeignKey:
    columns: list[str]
    ref_schema: str
    ref_table: str
    ref_columns: list[str]
    name: str = ""


@dataclass
class BronzeTable:
    schema: str
    name: str
    comment: str = ""
    columns: list[Column] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    load: str = ""  # full | incremental | append (from ops.ingest_runs)
    cursor: str = ""  # bronze name of the incremental cursor, if known
    source: str = ""
    is_mock: bool = False

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "BronzeTable":
        d = dict(d)
        d["columns"] = [Column(**c) for c in d.get("columns", [])]
        d["foreign_keys"] = [ForeignKey(**f) for f in d.get("foreign_keys", [])]
        return BronzeTable(**d)


def _ident(x: str, what: str) -> str:
    if not _IDENT.match(x or ""):
        raise ValueError(f"{what} must be letters, digits and _ (got {x!r})")
    return x


class Reader:
    """Read-only SQL where bronze lives."""

    def __init__(self, platform: str, catalog: str = "", duckdb_file: str = "", host: str = "", warehouse_id: str = "") -> None:
        if platform not in PLATFORMS:
            raise ValueError(f"platform: {' | '.join(PLATFORMS)}")
        if platform in ("snowflake", "fabric"):
            raise SystemExit(f"make scaffold on platform.type={platform} is planned, not built yet (docs/SILVER.md).")
        self.platform = platform
        self.catalog = catalog
        self.duckdb_file = duckdb_file
        self.host = host
        self.warehouse_id = warehouse_id
        if platform == "databricks":
            _ident(catalog, "--catalog")

    def info(self) -> str:
        return "information_schema" if self.platform == "duckdb" else f"`{self.catalog}`.information_schema"

    def table(self, schema: str, table: str) -> str:
        if self.platform == "duckdb":
            return f'"{schema}"."{table}"'
        return f"`{self.catalog}`.`{schema}`.`{table}`"

    def query(self, sql: str) -> list[tuple]:
        if self.platform == "duckdb":
            import duckdb

            with duckdb.connect(str(Path(self.duckdb_file).resolve()), read_only=True) as con:
                return con.execute(sql).fetchall()
        from databricks import sql as dbsql  # your own login through databricks-sdk (verify)
        from databricks.sdk.core import Config

        cfg = Config(host=self.host)
        with dbsql.connect(
            server_hostname=cfg.host.replace("https://", "").rstrip("/"),
            http_path=f"/sql/1.0/warehouses/{self.warehouse_id}",
            credentials_provider=lambda: cfg.authenticate,
        ) as con, con.cursor() as cur:
            cur.execute(sql)
            return [tuple(r) for r in cur.fetchall()]

    # The three catalog queries, per platform.
    def columns_sql(self, schemas: list[str]) -> str:
        names = ", ".join(f"'{_ident(s, 'schema')}'" for s in schemas)
        if self.platform == "duckdb":
            return (f"SELECT schema_name, table_name, column_name, data_type, coalesce(comment, ''), column_index "
                    f"FROM duckdb_columns() WHERE schema_name IN ({names}) ORDER BY 1, 2, 6")
        return (f"SELECT table_schema, table_name, column_name, full_data_type, coalesce(comment, ''), ordinal_position "
                f"FROM {self.info()}.columns WHERE table_schema IN ({names}) ORDER BY 1, 2, 6")

    def tables_sql(self, schemas: list[str]) -> str:
        names = ", ".join(f"'{_ident(s, 'schema')}'" for s in schemas)
        if self.platform == "duckdb":
            return f"SELECT schema_name, table_name, coalesce(comment, '') FROM duckdb_tables() WHERE schema_name IN ({names})"
        return f"SELECT table_schema, table_name, coalesce(comment, '') FROM {self.info()}.tables WHERE table_schema IN ({names})"


def _split(target: str) -> tuple[str, str]:
    parts = target.split(".")
    return parts[-2], parts[-1]


def _snake(name: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name)
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower()


def _cursor_for(cfg: IngestionConfig | None, source: str, source_object: str, table: str, columns: list[Column]) -> str:
    """The bronze name of the table's incremental cursor, from ingestion.yaml (patterns included)."""
    if cfg is None:
        return ""
    src_table = source_object.split(".")[-1]
    for t in cfg.tables:
        if t.source != source or not t.cursor:
            continue
        hit = t.target_table == table or t.name == table
        if not hit and t.source_table:
            hit = t.source_table.lower() == src_table.lower() or (t.is_pattern and fnmatch.fnmatchcase(src_table.lower(), t.source_table.lower()))
        if not hit:
            continue
        wanted = t.rename.get(t.cursor, t.cursor)
        have = {c.name for c in columns}
        for cand in (wanted, wanted.lower(), _snake(wanted)):
            if cand in have:
                return cand
    return ""


def read_bronze(reader: Reader, cfg: IngestionConfig | None, ops_schema: str = "ops") -> list[BronzeTable]:
    """Every bronze table nova-ingest has loaded at least once and that is still there."""
    ops = _ident(ops_schema, "--ops-schema")
    runs = reader.query(
        f"SELECT target, source, source_object, load, is_mock, CAST(_dlt_load_id AS DOUBLE) FROM {reader.table(ops, 'ingest_runs')} "
        f"WHERE status = 'loaded' AND mode <> 'discover'"
    )
    latest: dict[tuple[str, str], tuple] = {}
    for target, source, obj, load, is_mock, load_id in runs:
        key = _split(target)
        if key not in latest or load_id > latest[key][-1]:
            latest[key] = (source, obj or "", load or "", bool(is_mock), load_id)
    if not latest:
        return []

    schemas = sorted({s for s, _ in latest})
    cols: dict[tuple[str, str], list[Column]] = {}
    for schema, table, name, dtype, comment, _ in reader.query(reader.columns_sql(schemas)):
        cols.setdefault((schema, table), []).append(Column(name, str(dtype), comment or ""))
    comments = {(s, t): c or "" for s, t, c in reader.query(reader.tables_sql(schemas))}

    # Keys: the rows of the latest run that logged keys for each table.
    keys: dict[tuple[str, str], list[tuple]] = {}
    try:
        rows = reader.query(
            f"SELECT target, kind, columns, ref_schema, ref_table, ref_columns, status, name, CAST(_dlt_load_id AS DOUBLE) "
            f"FROM {reader.table(ops, 'ingest_constraints')}"
        )
    except Exception:  # noqa: BLE001 - no keys logged yet (older runner, or constraints off everywhere)
        rows = []
    newest: dict[tuple[str, str], float] = {}
    for r in rows:
        key = _split(r[0])
        newest[key] = max(newest.get(key, 0.0), r[-1])
    for r in rows:
        key = _split(r[0])
        if r[-1] == newest[key] and r[6] != "skipped":
            keys.setdefault(key, []).append(r)

    out: list[BronzeTable] = []
    for (schema, table), (source, obj, load, is_mock, _) in sorted(latest.items()):
        if (schema, table) not in cols:
            continue  # loaded once, since dropped
        t = BronzeTable(schema=schema, name=table, comment=comments.get((schema, table), ""), columns=cols[(schema, table)],
                        load=load, source=source, is_mock=is_mock or table.startswith("mock_"))
        have = {c.name for c in t.columns}
        for _, kind, kcols, rschema, rtable, rcols, _status, name, _ in keys.get((schema, table), []):
            kc = [c.strip() for c in (kcols or "").split(",") if c.strip()]
            if not kc or not set(kc) <= have:
                continue
            if kind == "PRIMARY KEY":
                t.primary_key = kc
            elif kind == "FOREIGN KEY" and rtable:
                t.foreign_keys.append(ForeignKey(kc, rschema or schema, rtable, [c.strip() for c in (rcols or "").split(",") if c.strip()], name or ""))
        t.foreign_keys.sort(key=lambda f: f.columns)
        t.cursor = _cursor_for(cfg, source, obj, table, t.columns)
        out.append(t)
    return out
