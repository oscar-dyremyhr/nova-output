"""Metadata-driven ingestion with dlt (dlthub "data load tool").

Reads the client's ingestion.yaml, looks up each SQL table's columns and primary
key in the source's own system catalog, and loads every table to bronze on the
client's data platform with dlt (--platform = platform.type in config.yaml; see
targets.py: databricks now, snowflake and fabric planned, duckdb for local runs). REST API sources (public or the client's own) go through dlt's
declarative rest_api source (SaaS presets such as HubSpot and Salesforce are YAML files in
presets/), and folders of files (a Unity Catalog volume, SFTP, Azure storage, SharePoint)
through file_sources.py. Runs as the `nova-ingest` Databricks jobs in the
client's workspace (serverless, billed to the client) and, for the mocked demo,
on a laptop against DuckDB (`make ingest-demo`).

    python run.py --tables-file ingestion.yaml --catalog nova_oscar_sbx \
        --warehouse-id <id> --secret-scope <scope> --landing-path /Volumes/<catalog>/ops/landing \
        [--mode load|discover|e2e] [--only 'erp_*'] [--schedule nightly]

Everything about how a table loads comes from ingestion.yaml; nothing here is
specific to a client or a source:
- landing: direct  dlt loads bronze on the platform directly (Databricks: SQL warehouse)
  landing: adls    dlt writes Parquet to the client's storage account first (the
                   landing container, kept as a backup), then the platform loads bronze
                   from there (Databricks: Auto Loader, autoload.py)
- metadata: { prefix, case, columns }  audit columns added to every table
  (_loaded_at, _batch_id, _source_system, _source_object, _is_mock, _landing_file)
- mode e2e: load the tables in `e2e.only` (default: everything), then check every
  bronze table has rows and its metadata columns; fails the job if not.
- --schedule <name>: only the tables on that schedule (ingestion.yaml `schedules`); each
  schedule is its own Databricks job (schedule_jobs.py), so frequent tables don't wait
  for the nightly ones.

Secrets: every *_secret key in the YAML names a secret in the client's Key Vault,
read through the Key Vault-backed Databricks secret scope. Locally (no scope) they
come from environment variables NOVA_SECRET_<NAME> (dashes -> underscores, upper case).

What lands where (per table): <catalog>.<target schema>.<target table>, plus dlt's
own bookkeeping tables (_dlt_loads, _dlt_pipeline_state, _dlt_version) in that schema.
Every run also appends to <catalog>.ops.ingest_runs (one row per table: rows, status,
error) and <catalog>.ops.ingest_columns (the discovered column contract).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import traceback
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any



def _code_dir() -> Path:
    """Folder of this script, for the sibling modules. A Databricks spark_python_task has
    no __file__, so the job passes --files ${workspace.file_path}; __file__ / argv[0] are
    local fallbacks (same as deploy_semantic.py)."""
    if "--files" in sys.argv[:-1] and sys.argv[sys.argv.index("--files") + 1]:
        return Path(sys.argv[sys.argv.index("--files") + 1]) / "src" / "ingest" / "dlt"
    try:
        return Path(os.path.abspath(__file__)).parent  # noqa: F821
    except NameError:
        return Path(os.path.abspath(sys.argv[0])).parent


HERE = _code_dir()
sys.path.insert(0, str(HERE))
# No anonymous usage telemetry from the client's environment to dltHub.
os.environ.setdefault("RUNTIME__DLTHUB_TELEMETRY", "false")

import dlt  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.engine import URL, Engine  # noqa: E402

from catalog_discovery import (  # noqa: E402
    Column,
    column_hints,
    cursor_candidates,
    discover_columns,
    discover_comments,
    discover_foreign_keys,
    dlt_type,
    list_tables,
)
import constraints as keys  # noqa: E402
from targets import TARGETS, Target  # noqa: E402
from file_sources import make_lister, read_rows  # noqa: E402
from ingest_config import ConfigError, IngestionConfig, Source, Table, default_name, load_config  # noqa: E402

DRIVERS = {
    "postgres": "postgresql+psycopg2",
    "mssql": "mssql+pymssql",
    "mysql": "mysql+pymysql",
    "oracle": "oracle+oracledb",
}


# ── Secrets ────────────────────────────────────────────────────────────────────


class Secrets:
    """Key Vault-backed secret scope in Databricks; environment variables locally."""

    def __init__(self, scope: str | None):
        self.scope = scope or None
        self._dbutils = None

    def get(self, name: str) -> str:
        env = "NOVA_SECRET_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper()
        if not self.scope:
            if env not in os.environ:
                raise KeyError(f"secret '{name}': no secret scope given and {env} is not set")
            return os.environ[env]
        if self._dbutils is None:
            from databricks.sdk.runtime import dbutils  # available in Databricks jobs (verify on serverless)

            self._dbutils = dbutils
        return self._dbutils.secrets.get(scope=self.scope, key=name)


# ── Sources ────────────────────────────────────────────────────────────────────


def sql_engine(src: Source, secrets: Secrets, base_dir: Path) -> Engine:
    s = src.settings
    if s.get("url_secret"):
        return create_engine(secrets.get(s["url_secret"]))
    if src.dialect in ("sqlite", "duckdb"):  # file databases
        if s.get("path"):
            path = Path(s["path"])
            path = path if path.is_absolute() else (base_dir / path).resolve()
        else:  # seeded mock database, generated fresh for this run (works on serverless too)
            path = Path(tempfile.mkdtemp(prefix="nova_mock_")) / f"{s['seed']}.{src.dialect}"
        if s.get("seed") and not path.exists():
            import importlib

            sys.path.insert(0, str(HERE / "mock"))
            path.parent.mkdir(parents=True, exist_ok=True)
            importlib.import_module(f"seed_{s['seed']}").seed(str(path), **(s.get("seed_options") or {}))  # mock/seed_<name>.py
        if src.dialect == "sqlite":
            return create_engine(f"sqlite:///{path}")
        if str(path).startswith(("/Volumes/", "/dbfs/")):
            # A file in a Unity Catalog volume: read a local copy, so DuckDB's file locks and
            # random reads don't go through the volume's FUSE mount. (verify) on serverless.
            import shutil

            local = Path(tempfile.mkdtemp(prefix="nova_duckdb_")) / path.name
            shutil.copyfile(path, local)
            path = local
        # duckdb-engine is DuckDB's SQLAlchemy dialect; read_only so a run never changes the source.
        return create_engine(f"duckdb:///{path}", connect_args={"read_only": True})
    user = s.get("username") or secrets.get(s["username_secret"])
    password = secrets.get(s["password_secret"])
    query = {str(k): str(v) for k, v in (s.get("options") or {}).items()}
    if src.dialect == "oracle":
        query.setdefault("service_name", s["database"])
        url = URL.create(DRIVERS["oracle"], user, password, s["host"], s.get("port"), query=query)
    else:
        url = URL.create(DRIVERS[src.dialect], user, password, s["host"], s.get("port"), s["database"], query=query)
    return create_engine(url, pool_pre_ping=True)


def rest_client(src: Source, secrets: Secrets) -> dict[str, Any]:
    s = src.settings
    client: dict[str, Any] = {"base_url": s["base_url"]}
    if s.get("headers"):
        client["headers"] = dict(s["headers"])
    auth = s.get("auth")
    if auth:
        if auth["type"] == "bearer":
            client["auth"] = {"type": "bearer", "token": secrets.get(auth["token_secret"])}
        elif auth["type"] == "api_key":
            client["auth"] = {
                "type": "api_key",
                "name": auth.get("name", "X-API-Key"),
                "location": auth.get("location", "header"),
                "api_key": secrets.get(auth["key_secret"]),
            }
        elif auth["type"] == "http_basic":
            client["auth"] = {
                "type": "http_basic",
                "username": auth["username"],
                "password": secrets.get(auth["password_secret"]),
            }
        elif auth["type"] == "oauth2_client_credentials":
            client["auth"] = {
                "type": "oauth2_client_credentials",
                "access_token_url": auth["access_token_url"],
                "client_id": auth.get("client_id") or secrets.get(auth["client_id_secret"]),
                "client_secret": secrets.get(auth["client_secret_secret"]),
                "access_token_request_data": dict(auth.get("token_request") or {}),
            }
    return client


def _cursor_converter(fmt: str | None):
    """How the last cursor value goes back to the API (endpoint incremental `convert`)."""
    if not fmt:
        return None

    def as_dt(v: Any) -> datetime:
        if isinstance(v, datetime):
            d = v
        else:
            text = str(v).replace("Z", "+00:00")
            if len(text) > 5 and text[-5] in "+-" and text[-3] != ":":  # +0000 -> +00:00 (Salesforce)
                text = text[:-2] + ":" + text[-2:]
            d = datetime.fromisoformat(text)
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)

    return {
        "iso_z": lambda v: as_dt(v).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": lambda v: as_dt(v).strftime("%Y-%m-%d"),
        "unix_seconds": lambda v: int(as_dt(v).timestamp()),
        "unix_millis": lambda v: int(as_dt(v).timestamp() * 1000),
    }[fmt]


# ── Planning: expand patterns, discover columns, decide how to load ────────────


def _snake(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()


def expand(cfg: IngestionConfig, tables: list[Table], engines: dict[str, Engine]) -> list[Table]:
    """Replace table patterns ("rnc_*") with one entry per matching table in the system catalog."""
    out: list[Table] = []
    for t in tables:
        if not t.is_pattern:
            out.append(t)
            continue
        src = cfg.sources[t.source]
        names = list_tables(engines[t.source], src.dialect, t.source_schema, t.source_table)
        if not names:
            print(f"! {t.source}.{t.source_schema}.{t.source_table}: pattern matched no tables")
        for n in names:
            name = default_name(t.source, n, src.mock)
            out.append(Table(**{**t.__dict__, "source_table": n, "name": name, "target_table": name}))
    return out


def plan_sql_table(t: Table, src: Source, engine: Engine) -> tuple[list[Column], list[str]]:
    """Discover columns + key, check the YAML against them. Returns (columns, warnings)."""
    cols = discover_columns(engine, src.dialect, t.source_schema, t.source_table)
    names = {c.name.lower(): c.name for c in cols}
    problems, warnings = [], []

    def real(name: str) -> str | None:
        return names.get(name.lower())

    for label, wanted in (("columns.include", t.include_columns or []), ("columns.exclude", t.exclude_columns)):
        missing = [c for c in wanted if not real(c)]
        if missing:
            problems.append(f"{label}: {', '.join(missing)} not in the table")
    if t.include_columns:
        keep = {real(c) for c in t.include_columns}
        cols = [c for c in cols if c.name in keep]
    if t.exclude_columns:
        drop = {real(c) for c in t.exclude_columns}
        cols = [c for c in cols if c.name not in drop]

    missing = [c for c in t.rename if not real(c)]
    if missing:
        problems.append(f"columns.rename: {', '.join(missing)} not in the table")
    t.rename = {real(k) or k: v for k, v in t.rename.items()}

    if t.cursor:
        if not real(t.cursor):
            hint = cursor_candidates(cols)
            problems.append(f"cursor '{t.cursor}' not in the table" + (f" (candidates: {', '.join(hint)})" if hint else ""))
        else:
            t.cursor = real(t.cursor)
            if dlt_type(next(c for c in cols if c.name == t.cursor))["data_type"] not in ("timestamp", "date", "bigint", "decimal"):
                warnings.append(f"cursor '{t.cursor}' is not a timestamp/date/number; make sure it only grows")

    if t.primary_key is None:
        t.primary_key = [c.name for c in cols if c.is_pk]
        if t.load == "incremental" and not t.primary_key:
            warnings.append("no primary key in the system catalog: incremental rows are appended, not merged")
    else:
        missing = [k for k in t.primary_key if not real(k)]
        if missing:
            problems.append(f"primary_key: {', '.join(missing)} not in the table")
        t.primary_key = [real(k) or k for k in t.primary_key]

    if problems:
        raise ValueError("; ".join(problems))
    return cols, warnings


def schema_contract(t: Table) -> dict[str, str] | None:
    # freeze: a new or changed column in the source stops this table's load (job fails, email goes out).
    return {"columns": "freeze", "data_type": "freeze"} if t.on_schema_change == "freeze" else None


_MISSING = object()


def _get_path(row: dict[str, Any], path: str) -> Any:
    v: Any = row
    for part in path.split("."):
        if not isinstance(v, dict) or part not in v:
            return _MISSING
        v = v[part]
    return v


def renamed(t: Table, name: str) -> str:
    return t.rename.get(name, name)


@dataclass
class RunContext:
    cfg: IngestionConfig
    run_id: str
    loaded_at: datetime
    target: Any = None  # targets.Target

    def meta(self, t: Table) -> dict[str, tuple[str, Any, str]]:
        """Metadata columns for one table: key -> (column name, value, dlt type). landing_file is set later."""
        wanted = list(self.cfg.metadata["columns"])
        if t.is_mock and "is_mock" not in wanted:
            wanted.append("is_mock")  # mock rows are always marked
        values = {
            "loaded_at": (self.loaded_at, "timestamp"),
            "batch_id": (self.run_id, "text"),
            "source_system": (t.source, "text"),
            "source_object": (t.source_object, "text"),
            "is_mock": (t.is_mock, "bool"),
        }
        return {k: (self.cfg.meta_name(k), *values[k]) for k in wanted if k in values}

    def col(self, key: str) -> str:
        return self.cfg.meta_name(key)

    def source_file_col(self, t: Table) -> str | None:
        """_source_file on file tables, when metadata.columns asks for it."""
        return self.col("source_file") if t.files and "source_file" in self.cfg.metadata["columns"] else None


def row_mapper(t: Table, ctx: RunContext):
    """Rename (REST: also lift nested fields, keep/drop fields) and add the metadata columns."""
    top = {k: v for k, v in t.rename.items() if "." not in k}
    lifted = {k: v for k, v in t.rename.items() if "." in k}
    # REST and files: include lists the top-level fields to keep besides the renamed ones; include: [] keeps only renamed.
    # (SQL tables pick their columns in the query instead.)
    not_sql = t.endpoint is not None or bool(t.files)
    include = set(t.include_columns) if t.include_columns is not None and not_sql else None
    exclude = set(t.exclude_columns) if not_sql else set()
    meta = {name: value for name, value, _ in ctx.meta(t).values()}
    keep = {c for c in (ctx.source_file_col(t),) if c}  # set per file by the reader

    def fn(row: dict[str, Any]) -> dict[str, Any]:
        for nested in t.flatten:  # e.g. HubSpot `properties`: its fields become columns
            inner = row.pop(nested, None)
            if isinstance(inner, dict):
                row = {**{k: v for k, v in inner.items() if k not in row}, **row}
        out: dict[str, Any] = {k: row[k] for k in keep if k in row}
        for k, v in row.items():
            if k in top:
                out[top[k]] = v
            elif k in keep:
                continue
            elif (include is None or k in include) and k not in exclude:
                out[k] = v
        for path, dst in lifted.items():
            v = _get_path(row, path)
            if v is not _MISSING:
                out[dst] = v
        out.update(meta)
        return out

    return fn


def finish_resource(res, t: Table, src: Source, ctx: RunContext):
    """Mapping, metadata columns, and Unity Catalog comment + tags on the target table."""
    res.add_map(row_mapper(t, ctx))
    if src.type != "sql":
        # sql_table only takes hints for reflected source columns (it warns and drops the rest);
        # there the row mapper alone adds the metadata columns, with inferred types.
        res.apply_hints(
            columns={name: {"name": name, "data_type": typ, "nullable": False} for name, _, typ in ctx.meta(t).values()}
        )
    if t.landing == "adls":
        # The landing zone keeps every batch; autoload.py applies the real disposition in bronze.
        res.apply_hints(write_disposition="append")
    else:
        # Landing tables get comment and tags when the platform loads them into bronze.
        ctx.target.adapt(res, src.description, src.tags)
    return res


# Dialects whose SQLAlchemy driver can't reflect a table (duckdb-engine runs Postgres catalog
# queries DuckDB doesn't have). dlt gets the table built from our own catalog lookup instead.
NO_SA_REFLECTION = ("duckdb",)


def prebuilt_metadata(t: Table, cols: list[Column]):
    """A SQLAlchemy MetaData holding the source table, built from the discovered columns, so dlt
    skips reflection (sql_table looks the table up in `metadata` first)."""
    import sqlalchemy as sa

    def sa_type(c: Column):
        h = dlt_type(c)
        return {
            "bigint": sa.BigInteger(), "double": sa.Float(), "bool": sa.Boolean(), "timestamp": sa.DateTime(),
            "date": sa.Date(), "time": sa.Time(), "binary": sa.LargeBinary(), "json": sa.JSON(),
            "decimal": sa.Numeric(h.get("precision"), h.get("scale")),
        }.get(h["data_type"], sa.Text())

    md = sa.MetaData(schema=t.source_schema)
    sa.Table(t.source_table, md, *(sa.Column(c.name, sa_type(c), primary_key=c.is_pk, nullable=c.nullable) for c in cols))
    return md


def sql_resource(t: Table, engine: Engine, cols: list[Column], src: Source, ctx: RunContext):
    from dlt.sources.sql_database import sql_table

    incremental = None
    if t.load in ("incremental", "append") and t.cursor:
        # dlt runs the incremental step after our renames, so its dedup key uses the target names.
        # (The cursor itself can't be renamed on SQL tables: the WHERE clause uses it.)
        incremental = dlt.sources.incremental(
            t.cursor, initial_value=t.initial_value, primary_key=tuple(renamed(t, k) for k in t.primary_key or ())
        )
    disposition = "replace" if t.load == "full" else ("merge" if t.primary_key else "append")
    res = sql_table(
        credentials=engine,
        schema=t.source_schema,
        table=t.source_table,
        metadata=prebuilt_metadata(t, cols) if src.dialect in NO_SA_REFLECTION else None,
        incremental=incremental,
        reflection_level="minimal",  # names only; the types come from our system catalog lookup below
        included_columns=[c.name for c in cols],
        write_disposition=disposition,
    ).with_name(t.name)
    hints = {renamed(t, k): {**h, "name": renamed(t, k)} for k, h in column_hints(cols).items()}
    res.apply_hints(
        table_name=t.target_table,
        columns=hints,
        primary_key=[renamed(t, k) for k in t.primary_key] or None,
        schema_contract=schema_contract(t),
    )
    return finish_resource(res, t, src, ctx), disposition


def rest_resources(src: Source, tables: list[Table], secrets: Secrets, ctx: RunContext):
    from dlt.sources.rest_api import rest_api_source

    resources, dispositions = [], {}
    for t in tables:
        endpoint = dict(t.endpoint)
        if t.load == "incremental":
            inc: dict[str, Any] = {
                "cursor_path": renamed(t, t.cursor),  # incremental runs after renames
                "initial_value": t.initial_value,
            }
            if t.cursor_param:
                inc["start_param"] = t.cursor_param
            # else the endpoint uses {incremental.start_value} itself (e.g. Salesforce SOQL WHERE)
            if _cursor_converter(t.cursor_format):
                inc["convert"] = _cursor_converter(t.cursor_format)
            endpoint["incremental"] = inc
        disposition = "replace" if t.load == "full" else ("merge" if t.primary_key else "append")
        dispositions[t.name] = disposition
        r: dict[str, Any] = {
            "name": t.name,
            "table_name": t.target_table,
            "endpoint": endpoint,
            "write_disposition": disposition,
        }
        if t.primary_key:
            r["primary_key"] = [renamed(t, k) for k in t.primary_key]
        if schema_contract(t):
            r["schema_contract"] = schema_contract(t)
        resources.append(r)
    source = rest_api_source(
        {"client": rest_client(src, secrets), "resources": resources},
        name=src.name,
        max_table_nesting=src.settings.get("max_table_nesting", 1),
    )
    by_name = {t.name: t for t in tables}
    for name, res in source.resources.items():
        finish_resource(res, by_name[name], src, ctx)
    return source, dispositions


def file_resource(t: Table, src: Source, lister: Any, ctx: RunContext):
    """Rows from every matching file. full: all files each run (replace). incremental / append:
    each new or changed file once (merge on primary_key, else append); the runner keeps
    {file path: modified time} in dlt's resource state, stored in the destination."""
    disposition = "replace" if t.load == "full" else ("merge" if t.primary_key else "append")
    file_col = ctx.source_file_col(t)

    def rows():
        state = dlt.current.resource_state().setdefault("files", {})
        files = lister.list(t.files)
        if not files:
            print(f"! {t.name}: no files match {t.files}")
        for ref in files:
            stamp = ref.modified.isoformat()
            if t.load != "full" and state.get(ref.path) == stamp:
                continue
            batch = list(read_rows(t.format, ref.fetch(), t.read))
            if file_col:
                for r in batch:
                    r[file_col] = ref.path
            if batch:
                yield batch
            if t.load != "full":
                state[ref.path] = stamp

    res = dlt.resource(rows, name=t.name, write_disposition=disposition)()
    res.apply_hints(
        table_name=t.target_table,
        primary_key=[renamed(t, k) for k in t.primary_key or []] or None,
        schema_contract=schema_contract(t),
    )
    if file_col:
        res.apply_hints(columns={file_col: {"name": file_col, "data_type": "text", "nullable": True}})
    return finish_resource(res, t, src, ctx), disposition


# ── Destination ────────────────────────────────────────────────────────────────


def landing_root(args: argparse.Namespace, target: Target) -> str:
    return args.landing_path or target.default_landing_root()


def destination(args: argparse.Namespace, target: Target, catalog: str, landing: str = "direct"):
    if landing == "adls":
        # Parquet in the client's storage account (on Databricks: /Volumes/<catalog>/ops/landing). (verify FUSE writes on serverless)
        return target.landing_destination(landing_root(args, target))
    return target.destination(catalog)


# ── Landing -> bronze, and the e2e check ───────────────────────────────────────


def autoload(args, target: Target, catalog: str, t: Table, table_id: str, disposition: str, pk: list[str], ctx: RunContext, src: Source) -> int:
    meta = ctx.cfg.metadata["columns"]
    return target.load_landing(
        catalog,
        src.description,
        src.tags,
        landing_root=landing_root(args, target),
        schema=t.target_schema,
        table=table_id,
        disposition=disposition,
        primary_key=pk,
        batch_col=ctx.col("batch_id"),
        loaded_col=ctx.col("loaded_at"),
        batch_id=ctx.run_id,
        evolve=t.on_schema_change == "evolve",
        landing_file_col=ctx.col("landing_file") if "landing_file" in meta else None,
    )


def verify(target: Target, catalog: str, t: Table, table_id: str, ctx: RunContext) -> str:
    """'' when the bronze table has rows and all metadata columns, else what is wrong."""
    full = target.full_name(catalog, t.target_schema, table_id)
    try:
        cols = {r[0].lower() for r in target.query(target.columns_sql(catalog, t.target_schema, table_id))}
        rows = target.query(f"SELECT count(*) FROM {full}")[0][0]
    except Exception as e:  # noqa: BLE001
        return f"could not read {full}: {e}"
    want = [name for name, _, _ in ctx.meta(t).values()] + [c for c in (ctx.source_file_col(t),) if c]
    if t.landing == "adls" and "landing_file" in ctx.cfg.metadata["columns"]:
        want.append(ctx.col("landing_file"))
    missing = [c for c in want if c.lower() not in cols]
    if missing:
        return f"metadata columns missing: {', '.join(missing)}"
    if not rows:
        return "no rows"
    return ""


# ── Comments on bronze (from the source catalog, ingestion.yaml and our metadata) ──

META_COMMENTS = {
    "loaded_at": "When nova-ingest loaded this row (UTC).",
    "batch_id": "The nova-ingest run that loaded this row (ops.ingest_runs.run_id).",
    "source_system": "The source in ingestion.yaml this row came from.",
    "source_object": "Source table (schema.table) or REST endpoint.",
    "is_mock": "True for generated mock data. Never real.",
    "landing_file": "Parquet file in the landing zone this row was loaded from.",
    "source_file": "Source file this row was read from (file sources), relative to the source folder.",
}


def bronze_comments(t: Table, src: Source, ctx: RunContext, naming: Any, remarks: tuple[str, dict[str, str]]) -> tuple[str, dict[str, str]]:
    """Table comment and {bronze column: comment}. ingestion.yaml wins over the source catalog;
    mock sources keep their MOCK DATA marker first (it is in src.description)."""
    table_remark, col_remarks = remarks if t.comments else ("", {})
    table_comment = " | ".join(x for x in (src.description, t.description or table_remark) if x)
    merged = dict(col_remarks)
    lower = {k.lower(): k for k in merged}
    for col, text in t.column_comments.items():
        merged[lower.get(col.lower(), col)] = text
    cols = {naming.normalize_identifier(renamed(t, c)): text for c, text in merged.items() if text}
    for key, text in META_COMMENTS.items():
        if key in ctx.cfg.metadata["columns"] or (key == "is_mock" and t.is_mock):
            if key == "source_file" and not t.files:
                continue
            if key != "landing_file" or t.landing == "adls":
                cols[ctx.col(key)] = text
    return table_comment, cols


# ── Ops tables (fixed types, so empty columns still exist) ─────────────────────

OPS_RUNS_COLUMNS = {
    "rows": {"data_type": "bigint", "nullable": True},
    "schedule": {"data_type": "text", "nullable": True},
    "error": {"data_type": "text", "nullable": True},
}
OPS_CONSTRAINTS_COLUMNS = {
    "ref_schema": {"data_type": "text", "nullable": True},
    "ref_table": {"data_type": "text", "nullable": True},
    "ref_columns": {"data_type": "text", "nullable": True},
    "note": {"data_type": "text", "nullable": True},
}
OPS_COLUMNS_COLUMNS = {
    "comment": {"data_type": "text", "nullable": True},
    "source_schema": {"data_type": "text", "nullable": True},
    "precision": {"data_type": "bigint", "nullable": True},
    "scale": {"data_type": "bigint", "nullable": True},
    "length": {"data_type": "bigint", "nullable": True},
}


# ── Main ───────────────────────────────────────────────────────────────────────


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tables-file", required=True, help="ingestion.yaml")
    p.add_argument("--catalog", default="", help="Unity Catalog catalog (default for every table)")
    p.add_argument("--warehouse-id", default="", help="SQL warehouse dlt loads through")
    p.add_argument("--secret-scope", default="", help="Key Vault-backed secret scope; empty = env vars")
    p.add_argument("--mode", choices=["load", "discover", "e2e"], default="load")
    p.add_argument("--landing-path", default="", help="landing zone root (Terraform output ingest_landing_path)")
    p.add_argument("--only", default="", help="comma-separated globs on table name, source or source.table (e2e: default e2e.only)")
    p.add_argument("--schedule", default="", help="only tables on this schedule (ingestion.yaml schedules); empty = every table")
    p.add_argument("--runner", choices=["databricks", "local"], default="databricks",
                   help="only sources with this runs_on: databricks = the nova-ingest jobs, local = make ingest-local")
    p.add_argument("--ops-schema", default="ops")
    p.add_argument("--files", default="", help="bundle files root (${workspace.file_path}); serverless has no __file__")
    p.add_argument(
        "--platform", "--destination", dest="platform", choices=sorted(TARGETS), default="databricks",
        help="where bronze lives: platform.type from config.yaml (duckdb = local demo)",
    )
    p.add_argument("--duckdb-file", default="nova_ingest.duckdb")
    p.add_argument("--pipelines-dir", default="", help="dlt working dir (default: dlt's own)")
    args = p.parse_args()

    if not Path(args.tables_file).exists():
        print(f"No {args.tables_file}: nothing to ingest (ingestion is off for this client).")
        return 0
    try:
        cfg = load_config(args.tables_file)
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 1
    target = TARGETS[args.platform](catalog=args.catalog, warehouse_id=args.warehouse_id, duckdb_file=args.duckdb_file)
    problem = target.check()
    if problem:
        print(problem, file=sys.stderr)
        return 1

    if cfg.metadata["case"] == "camel":
        # Keep names as given (camelCase metadata, source names unchanged) instead of dlt's snake_case.
        os.environ.setdefault("SCHEMA__NAMING", "sql_cs_v1")  # (verify) on Databricks, which ignores case
    run_id = uuid.uuid4().hex[:12]
    ctx = RunContext(cfg=cfg, run_id=run_id, loaded_at=datetime.now(timezone.utc), target=target)
    secrets = Secrets(args.secret_scope)
    base_dir = Path(args.tables_file).resolve().parent
    only = args.only or (cfg.e2e_only if args.mode == "e2e" else "")
    selected = cfg.select(only, args.schedule or None, args.runner)
    on = f" on schedule {args.schedule}" if args.schedule else ""
    print(f"nova-ingest {args.mode} run {run_id}: {len(selected)} table entries{on} from {args.tables_file}")

    engines = {
        name: sql_engine(src, secrets, base_dir)
        for name, src in cfg.sources.items()
        if src.type == "sql" and any(t.source == name for t in selected)
    }
    listers: dict[str, Any] = {}

    def lister(name: str):
        if name not in listers:
            listers[name] = make_lister(cfg.sources[name], secrets.get, base_dir, HERE)
            if listers[name].note:
                print(f"! {name}: {listers[name].note}")
        return listers[name]

    run_rows: list[dict[str, Any]] = []
    column_rows: list[dict[str, Any]] = []
    constraint_rows: list[dict[str, Any]] = []
    started = now()

    def record(t: Table, status: str, rows: int | None = None, disposition: str = "", error: str = "") -> None:
        run_rows.append(
            {
                "run_id": run_id,
                "mode": args.mode,
                "source": t.source,
                "source_object": t.source_object,
                "schedule": t.schedule,
                "target": ".".join(x for x in (t.target_catalog or args.catalog, t.target_schema, t.target_table) if x),
                "load": t.load,
                "landing": t.landing,
                "is_mock": t.is_mock,
                "write_disposition": disposition,
                "rows": rows,
                "status": status,
                "error": error[:4000],
                "started_at": started,
                "finished_at": now(),
            }
        )

    # 1. Plan: expand patterns and read the system catalog for every SQL table.
    try:
        tables = expand(cfg, selected, engines)
    except Exception as e:  # noqa: BLE001
        print(f"! could not list tables in the source: {e}", file=sys.stderr)
        return 1
    planned: list[tuple[Table, list[Column] | None]] = []
    remarks: dict[str, tuple[str, dict[str, str]]] = {}  # table name -> (table comment, column comments)
    catalog_fks: dict[str, list] = {}  # table name -> foreign keys from the catalog
    for t in tables:
        src = cfg.sources[t.source]
        if src.type != "sql":
            planned.append((t, None))
            continue
        try:
            cols, warnings = plan_sql_table(t, src, engines[t.source])
        except Exception as e:  # noqa: BLE001
            print(f"✗ {t.source}.{t.source_schema}.{t.source_table}: {e}")
            record(t, "failed", error=str(e))
            continue
        try:
            remarks[t.name] = discover_comments(engines[t.source], src.dialect, t.source_schema, t.source_table)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"no comments from the catalog: {e}")
        if t.constraints and t.foreign_keys is None:
            try:
                catalog_fks[t.name] = discover_foreign_keys(engines[t.source], src.dialect, t.source_schema, t.source_table)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"no foreign keys from the catalog: {e}")
        for w in warnings:
            print(f"! {t.name}: {w}")
        planned.append((t, cols))
        col_remarks = remarks.get(t.name, ("", {}))[1]
        for c in cols:
            column_rows.append(
                {
                    "run_id": run_id,
                    "source": t.source,
                    "source_schema": t.source_schema,
                    "source_table": t.source_table,
                    "target": ".".join(x for x in (t.target_catalog or args.catalog, t.target_schema, t.target_table) if x),
                    "column_name": c.name,
                    "ordinal": c.ordinal,
                    "source_type": c.source_type,
                    "precision": c.precision,
                    "scale": c.scale,
                    "length": c.length,
                    "nullable": c.nullable,
                    "is_primary_key": c.is_pk,
                    "target_column": renamed(t, c.name),
                    "is_mock": t.is_mock,
                    "dlt_type": dlt_type(c)["data_type"],
                    "comment": t.column_comments.get(c.name) or col_remarks.get(c.name),
                    "discovered_at": started,
                }
            )

    if args.mode == "discover":
        for t, cols in planned:
            if cols is None and t.files:
                try:
                    files = lister(t.source).list(t.files)
                    print(f"\n{t.source} {t.files} -> {t.target_schema}.{t.target_table}{'  [MOCK]' if t.is_mock else ''}: {len(files)} files")
                    for f in files[:10]:
                        print(f"    {f.path}  {f.modified:%Y-%m-%d %H:%M}  {f.size or '?'} bytes")
                    if files:
                        first = next(iter(read_rows(t.format, files[0].fetch(), t.read)), {})
                        print(f"  columns in {files[0].path}: {', '.join(first) or '(empty file)'}")
                    record(t, "discovered")
                except Exception as e:  # noqa: BLE001
                    print(f"✗ {t.name}: {e}")
                    record(t, "failed", error=str(e))
                continue
            if cols is None:
                print(f"\n{t.source} {t.endpoint['path']}: REST API, columns are inferred from the JSON on load.")
                record(t, "discovered")
                continue
            print(f"\n{t.source}.{t.source_schema}.{t.source_table} -> {t.target_schema}.{t.target_table}{'  [MOCK]' if t.is_mock else ''}")
            print(f"  primary key: {', '.join(t.primary_key) if t.primary_key else '(none)'}")
            if remarks.get(t.name, ("", {}))[0]:
                print(f"  comment: {remarks[t.name][0]}")
            for fk in catalog_fks.get(t.name, []):
                print(f"  foreign key: ({', '.join(fk.columns)}) -> {fk.ref_table} ({', '.join(fk.ref_columns) or 'its primary key'})")
            cands = cursor_candidates(cols)
            print(f"  cursor candidates: {', '.join(cands) if cands else '(none found)'}")
            for c in cols:
                ty = c.source_type + (f"({c.precision},{c.scale})" if c.precision is not None and c.scale else "")
                print(f"    {c.ordinal:>3} {c.name:<32} {ty:<24} -> {dlt_type(c)['data_type']:<9} {'null' if c.nullable else 'not null'}{'  PK' if c.is_pk else ''}{'  -> ' + renamed(t, c.name) if renamed(t, c.name) != c.name else ''}")
            record(t, "discovered")
    else:
        # 2. Load: one dlt pipeline per target table, so one broken table (schema drift,
        #    lost access) never stops the others, and each keeps its own incremental state.
        loaded: list[tuple[Table, str, str]] = []
        namings: dict[str, Any] = {}
        for t, cols in planned:
            src = cfg.sources[t.source]
            catalog = t.target_catalog or args.catalog
            pipeline = dlt.pipeline(
                pipeline_name=_snake(f"nova_{catalog}_{t.target_schema}_{t.target_table}" + ("_landing" if t.landing == "adls" else "")),
                destination=destination(args, target, catalog, t.landing),
                dataset_name=t.target_schema,
                pipelines_dir=args.pipelines_dir or None,
                progress=target.progress,
            )
            disposition = ""
            try:
                fmt = {"loader_file_format": "parquet"} if t.landing == "adls" else {}
                if src.type == "sql":
                    res, disposition = sql_resource(t, engines[t.source], cols, src, ctx)
                    pipeline.run(res, **fmt)
                elif src.is_files:
                    res, disposition = file_resource(t, src, lister(t.source), ctx)
                    pipeline.run(res, **fmt)
                else:
                    source, dispositions = rest_resources(src, [t], secrets, ctx)
                    disposition = dispositions[t.name]
                    pipeline.run(source, **fmt)
                counts = pipeline.last_trace.last_normalize_info.row_counts if pipeline.last_trace else {}
                table_id = pipeline.default_schema.naming.normalize_table_identifier(t.target_table)
                n = counts.get(table_id, 0)
                fqn = ".".join(x for x in (catalog, t.target_schema, table_id) if x)
                if t.landing == "adls":
                    pk = [pipeline.default_schema.naming.normalize_identifier(renamed(t, k)) for k in t.primary_key or []]
                    landed = n
                    n = autoload(args, target, catalog, t, table_id, disposition, pk, ctx, src)
                    print(f"✓ {t.name}: {landed} rows landed in {landing_root(args, target)}/{t.target_schema}/{table_id}, {n} loaded -> {fqn} ({disposition}, loaded from landing)")
                else:
                    print(f"✓ {t.name}: {n} rows -> {fqn} ({disposition})")
                record(t, "loaded", rows=n, disposition=disposition)
                loaded.append((t, catalog, table_id))
                namings[t.name] = pipeline.default_schema.naming
                tc, cc = bronze_comments(t, src, ctx, namings[t.name], remarks.get(t.name, ("", {})))
                note = target.apply_comments(catalog, t.target_schema, table_id, tc, cc)
                if note:
                    print(f"! {t.name}: comments: {note}")
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                reason = str(e.__cause__ or e).strip().splitlines()[-1]
                print(f"✗ {t.name}: {reason}")
                record(t, "failed", disposition=disposition, error=str(e))

        # 3. Informational primary and foreign keys on the tables loaded now (constraints.py).
        ref_pk = {t.name: t.primary_key or [] for t, _ in planned}
        planned_keys = [
            c
            for t, catalog, table_id in loaded
            for c in keys.plan(cfg, t, catalog, table_id, namings[t.name], catalog_fks.get(t.name, []), ref_pk)
        ]
        if planned_keys:
            try:
                target.apply_constraints(planned_keys)
            except Exception as e:  # noqa: BLE001
                for c in planned_keys:
                    if c.status == "planned":
                        c.status, c.note = "failed", str(e).strip().splitlines()[0][:500]
            for c in planned_keys:
                ref = f" -> {c.ref_table} ({', '.join(c.ref_columns)})" if c.kind == "FOREIGN KEY" else ""
                mark = "✗" if c.status == "failed" else ("!" if c.status == "skipped" else "✓")
                print(f"{mark} {c.kind.lower()} {c.table} ({', '.join(c.columns)}){ref}: {c.status}{' (' + c.note + ')' if c.note else ''}")
            constraint_rows.extend(c.row(run_id) for c in planned_keys)

        # 4. E2E: every loaded table must have rows and every metadata column.
        if args.mode == "e2e":
            for t, catalog, table_id in loaded:
                problem = verify(target, catalog, t, table_id, ctx)
                if problem:
                    print(f"✗ e2e {t.name}: {problem}")
                    record(t, "failed", error=f"e2e check: {problem}")
                else:
                    print(f"✓ e2e {t.name}: rows and metadata columns present")
            bad = [c for c in planned_keys if c.status == "failed"]
            if bad:
                run_rows.append({"run_id": run_id, "mode": "e2e", "status": "failed", "error": "constraints failed: " + ", ".join(c.name for c in bad)})
            if not loaded:
                print("✗ e2e: no table was loaded (check e2e.only in ingestion.yaml)")
                run_rows.append({"run_id": run_id, "mode": "e2e", "status": "failed", "error": "no tables loaded"})

    # 5. Bookkeeping in <catalog>.ops: what ran, the column contract found, and the keys.
    try:
        ops = dlt.pipeline(
            # One ops pipeline per schedule: the schedule jobs may run at the same time.
            pipeline_name=_snake(f"nova_ingest_ops_{args.catalog or 'local'}" + (f"_{args.schedule}" if args.schedule else "")),
            destination=destination(args, target, args.catalog),
            dataset_name=args.ops_schema,
            pipelines_dir=args.pipelines_dir or None,
        )
        data = [dlt.resource(run_rows, name="ingest_runs", write_disposition="append", columns=OPS_RUNS_COLUMNS)]
        if column_rows:
            data.append(
                dlt.resource(column_rows, name="ingest_columns", write_disposition="append", columns=OPS_COLUMNS_COLUMNS)
            )
        if constraint_rows:
            data.append(
                dlt.resource(constraint_rows, name="ingest_constraints", write_disposition="append", columns=OPS_CONSTRAINTS_COLUMNS)
            )
        ops.run(data)
    except Exception as e:  # noqa: BLE001
        print(f"! could not write the ops log: {e}", file=sys.stderr)

    failed = [r for r in run_rows if r["status"] == "failed"]
    print(f"\nDone: {len(run_rows) - len(failed)} ok, {len(failed)} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    # Serverless runs this in a kernel that marks the task failed on any SystemExit, even 0.
    # So exit only on failure (non-zero fails the job, which is what we want).
    rc = main()
    if rc:
        sys.exit(rc)
