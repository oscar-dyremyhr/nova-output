"""Look up tables, columns and primary keys in the source database's own system catalog.

Nobody types column lists by hand: every database already describes itself
(information_schema, sys.tables + sys.columns, ALL_TAB_COLUMNS, pragma_table_info).
This module asks it, per dialect, and turns the answer into:

- the column list with source type, nullability, precision/scale and position,
- the primary key (used for merge loads and dedup),
- the foreign keys (informational constraints in bronze, see constraints.py),
- dlt column hints (data_type, precision, scale, nullable) so Unity Catalog gets
  the right types instead of types guessed from the first rows,
- cursor candidates for incremental loads (`make ingest-discover` prints them).

SQL is plain text per dialect so it is easy to read and review. All queries are
read-only and bound with parameters. (verify) each dialect's query against a real
server of that kind before a client relies on it; postgres, sqlite and duckdb are tested.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine


@dataclass
class Column:
    name: str
    source_type: str
    nullable: bool
    ordinal: int
    is_pk: bool = False
    precision: int | None = None
    scale: int | None = None
    length: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── Column queries: name, type, nullable (1/0), precision, scale, length, ordinal, is_pk (1/0) ──

_COLUMNS: dict[str, str] = {
    # information_schema is ANSI; key_column_usage gives the primary key.
    "postgres": """
        SELECT c.column_name, c.data_type,
               CASE WHEN c.is_nullable = 'YES' THEN 1 ELSE 0 END,
               c.numeric_precision, c.numeric_scale, c.character_maximum_length,
               c.ordinal_position,
               CASE WHEN k.column_name IS NULL THEN 0 ELSE 1 END
        FROM information_schema.columns c
        LEFT JOIN (
            SELECT kcu.table_schema, kcu.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON kcu.constraint_name = tc.constraint_name
             AND kcu.table_schema = tc.table_schema
             AND kcu.table_name = tc.table_name
            WHERE tc.constraint_type = 'PRIMARY KEY'
        ) k ON k.table_schema = c.table_schema AND k.table_name = c.table_name AND k.column_name = c.column_name
        WHERE c.table_schema = :schema AND c.table_name = :table
        ORDER BY c.ordinal_position
    """,
    "mysql": """
        SELECT column_name, data_type,
               CASE WHEN is_nullable = 'YES' THEN 1 ELSE 0 END,
               numeric_precision, numeric_scale, character_maximum_length,
               ordinal_position,
               CASE WHEN column_key = 'PRI' THEN 1 ELSE 0 END
        FROM information_schema.columns
        WHERE table_schema = :schema AND table_name = :table
        ORDER BY ordinal_position
    """,
    # SQL Server: sys.objects (tables U and views V) + sys.columns + sys.types; PK from sys.indexes.
    "mssql": """
        SELECT c.name, t.name,
               CASE WHEN c.is_nullable = 1 THEN 1 ELSE 0 END,
               c.precision, c.scale, c.max_length,
               c.column_id,
               CASE WHEN ic.column_id IS NULL THEN 0 ELSE 1 END
        FROM sys.objects o
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        JOIN sys.columns c ON c.object_id = o.object_id
        JOIN sys.types t ON t.user_type_id = c.user_type_id
        LEFT JOIN sys.indexes i ON i.object_id = o.object_id AND i.is_primary_key = 1
        LEFT JOIN sys.index_columns ic
          ON ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.column_id = c.column_id
        WHERE o.type IN ('U', 'V') AND s.name = :schema AND o.name = :table
        ORDER BY c.column_id
    """,
    # Oracle: ALL_TAB_COLUMNS for the owner; PK from ALL_CONSTRAINTS type 'P'. Names are usually UPPER case.
    "oracle": """
        SELECT c.column_name, c.data_type,
               CASE WHEN c.nullable = 'Y' THEN 1 ELSE 0 END,
               c.data_precision, c.data_scale, c.char_length,
               c.column_id,
               CASE WHEN pk.column_name IS NULL THEN 0 ELSE 1 END
        FROM all_tab_columns c
        LEFT JOIN (
            SELECT cc.owner, cc.table_name, cc.column_name
            FROM all_constraints k
            JOIN all_cons_columns cc ON cc.owner = k.owner AND cc.constraint_name = k.constraint_name
            WHERE k.constraint_type = 'P'
        ) pk ON pk.owner = c.owner AND pk.table_name = c.table_name AND pk.column_name = c.column_name
        WHERE c.owner = :schema AND c.table_name = :table
        ORDER BY c.column_id
    """,
    # SQLite (local mock): pragma_table_info is the system catalog. pk > 0 = part of the key.
    "sqlite": """
        SELECT name, type, CASE WHEN "notnull" = 1 THEN 0 ELSE 1 END,
               NULL, NULL, NULL, cid + 1, CASE WHEN pk > 0 THEN 1 ELSE 0 END
        FROM pragma_table_info(:table)
        ORDER BY cid
    """,
    # DuckDB: duckdb_columns() + duckdb_constraints() (the PK's column names are a list).
    "duckdb": """
        SELECT c.column_name, c.data_type,
               CASE WHEN c.is_nullable THEN 1 ELSE 0 END,
               c.numeric_precision, c.numeric_scale, c.character_maximum_length,
               c.column_index,
               CASE WHEN EXISTS (
                   SELECT 1 FROM duckdb_constraints() k
                   WHERE k.constraint_type = 'PRIMARY KEY' AND k.database_name = c.database_name
                     AND k.schema_name = c.schema_name AND k.table_name = c.table_name
                     AND list_contains(k.constraint_column_names, c.column_name)
               ) THEN 1 ELSE 0 END
        FROM duckdb_columns() c
        WHERE c.database_name = current_database() AND c.schema_name = :schema AND c.table_name = :table
        ORDER BY c.column_index
    """,
}

@dataclass
class ForeignKey:
    name: str
    columns: list[str]
    ref_schema: str | None
    ref_table: str
    ref_columns: list[str]  # empty = the referenced table's primary key (SQLite allows that)


# ── Foreign keys: constraint name, column, referenced schema, table, column, position ──

_FOREIGN_KEYS: dict[str, str] = {
    "postgres": """
        SELECT kcu.constraint_name, kcu.column_name, rk.table_schema, rk.table_name, rk.column_name, kcu.ordinal_position
        FROM information_schema.referential_constraints rc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_schema = rc.constraint_schema AND kcu.constraint_name = rc.constraint_name
        JOIN information_schema.key_column_usage rk
          ON rk.constraint_schema = rc.unique_constraint_schema AND rk.constraint_name = rc.unique_constraint_name
         AND rk.ordinal_position = kcu.position_in_unique_constraint
        WHERE kcu.table_schema = :schema AND kcu.table_name = :table
        ORDER BY 1, 6
    """,
    "mysql": """
        SELECT constraint_name, column_name, referenced_table_schema, referenced_table_name, referenced_column_name, ordinal_position
        FROM information_schema.key_column_usage
        WHERE table_schema = :schema AND table_name = :table AND referenced_table_name IS NOT NULL
        ORDER BY 1, 6
    """,
    "mssql": """
        SELECT fk.name, pc.name, rs.name, rt.name, rc.name, fkc.constraint_column_id
        FROM sys.foreign_keys fk
        JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
        JOIN sys.objects o ON o.object_id = fk.parent_object_id
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        JOIN sys.columns pc ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
        JOIN sys.objects rt ON rt.object_id = fkc.referenced_object_id
        JOIN sys.schemas rs ON rs.schema_id = rt.schema_id
        JOIN sys.columns rc ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id
        WHERE s.name = :schema AND o.name = :table
        ORDER BY 1, 6
    """,
    "oracle": """
        SELECT c.constraint_name, cc.column_name, r.owner, r.table_name, rc.column_name, cc.position
        FROM all_constraints c
        JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name
        JOIN all_constraints r ON r.owner = c.r_owner AND r.constraint_name = c.r_constraint_name
        JOIN all_cons_columns rc ON rc.owner = r.owner AND rc.constraint_name = r.constraint_name AND rc.position = cc.position
        WHERE c.constraint_type = 'R' AND c.owner = :schema AND c.table_name = :table
        ORDER BY 1, 6
    """,
    # SQLite: pragma_foreign_key_list; "to" is NULL when the reference is the parent's primary key.
    "sqlite": """
        SELECT 'fk_' || id, "from", NULL, "table", "to", seq + 1
        FROM pragma_foreign_key_list(:table)
        ORDER BY id, seq
    """,
    # DuckDB: one row per FK in duckdb_constraints(); the lists unnest side by side. References
    # stay in the same schema, so the referenced schema is left NULL (= the table's own).
    "duckdb": """
        SELECT constraint_name, unnest(constraint_column_names), NULL, referenced_table,
               unnest(referenced_column_names), unnest(generate_series(1, len(constraint_column_names)))
        FROM duckdb_constraints()
        WHERE constraint_type = 'FOREIGN KEY' AND database_name = current_database()
          AND schema_name = :schema AND table_name = :table
        ORDER BY 1, 6
    """,
}


# ── Comments (remarks) on the table and its columns: column name (NULL = the table), text ──

_COMMENTS: dict[str, str] = {
    "postgres": """
        SELECT NULL, obj_description(c.oid, 'pg_class')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relname = :table
        UNION ALL
        SELECT a.attname, col_description(c.oid, a.attnum)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE n.nspname = :schema AND c.relname = :table
    """,
    "mysql": """
        SELECT NULL, table_comment FROM information_schema.tables WHERE table_schema = :schema AND table_name = :table
        UNION ALL
        SELECT column_name, column_comment FROM information_schema.columns WHERE table_schema = :schema AND table_name = :table
    """,
    # SQL Server: the MS_Description extended property (minor_id 0 = the table itself).
    "mssql": """
        SELECT c.name, CAST(ep.value AS nvarchar(4000))
        FROM sys.extended_properties ep
        JOIN sys.objects o ON o.object_id = ep.major_id
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        LEFT JOIN sys.columns c ON c.object_id = ep.major_id AND c.column_id = ep.minor_id AND ep.minor_id > 0
        WHERE ep.class = 1 AND ep.name = 'MS_Description' AND s.name = :schema AND o.name = :table
    """,
    "oracle": """
        SELECT NULL, comments FROM all_tab_comments WHERE owner = :schema AND table_name = :table
        UNION ALL
        SELECT column_name, comments FROM all_col_comments WHERE owner = :schema AND table_name = :table
    """,
    # SQLite has no COMMENT; its catalog keeps the CREATE statement, so `-- text` comments in it count.
    "sqlite": "SELECT sql FROM sqlite_master WHERE name = :table",
    # DuckDB: COMMENT ON TABLE / COLUMN, kept in duckdb_tables() / duckdb_views() / duckdb_columns().
    "duckdb": """
        SELECT NULL, comment FROM duckdb_tables()
        WHERE database_name = current_database() AND schema_name = :schema AND table_name = :table
        UNION ALL
        SELECT NULL, comment FROM duckdb_views()
        WHERE database_name = current_database() AND schema_name = :schema AND view_name = :table
        UNION ALL
        SELECT column_name, comment FROM duckdb_columns()
        WHERE database_name = current_database() AND schema_name = :schema AND table_name = :table
    """,
}


def discover_comments(engine: Engine, dialect: str, schema: str | None, table: str) -> tuple[str, dict[str, str]]:
    """(table comment, {column: comment}) from the system catalog; empty when there are none."""
    with engine.connect() as conn:
        rows = conn.execute(text(_COMMENTS[dialect]), {"schema": schema, "table": table}).fetchall()
    if dialect == "sqlite":
        return _sqlite_comments(rows[0][0] if rows else "")
    table_comment, cols = "", {}
    for col, comment in rows:
        comment = (comment or "").strip()
        if not comment:
            continue
        if col is None:
            table_comment = comment
        else:
            cols[col] = comment
    return table_comment, cols


def _sqlite_comments(sql: str) -> tuple[str, dict[str, str]]:
    """`CREATE TABLE t ( -- table text` and `col TYPE, -- column text`."""
    table_comment, cols = "", {}
    for line in (sql or "").splitlines():
        code, sep, comment = line.partition("--")
        comment = comment.strip()
        if not sep or not comment:
            continue
        code = code.strip()
        if code.upper().startswith("CREATE TABLE") or code == "(" or code.endswith("("):
            table_comment = comment
        elif code:
            cols[code.split()[0].strip('"`[]')] = comment
    return table_comment, cols


def discover_foreign_keys(engine: Engine, dialect: str, schema: str | None, table: str) -> list[ForeignKey]:
    """Foreign keys of one table from the system catalog (empty if none). (verify) per dialect."""
    with engine.connect() as conn:
        rows = conn.execute(text(_FOREIGN_KEYS[dialect]), {"schema": schema, "table": table}).fetchall()
    out: dict[str, ForeignKey] = {}
    for name, col, ref_schema, ref_table, ref_col, _pos in rows:
        fk = out.setdefault(name, ForeignKey(name=name, columns=[], ref_schema=ref_schema, ref_table=ref_table, ref_columns=[]))
        fk.columns.append(col)
        if ref_col is not None:
            fk.ref_columns.append(ref_col)
    return list(out.values())


# ── Table listing (for patterns such as table: "rnc_*") ──

_TABLES: dict[str, str] = {
    "postgres": "SELECT table_name FROM information_schema.tables WHERE table_schema = :schema AND table_name LIKE :like ORDER BY 1",
    "mysql": "SELECT table_name FROM information_schema.tables WHERE table_schema = :schema AND table_name LIKE :like ORDER BY 1",
    "mssql": """
        SELECT o.name FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
        WHERE o.type IN ('U', 'V') AND s.name = :schema AND o.name LIKE :like ORDER BY 1
    """,
    "oracle": """
        SELECT table_name FROM all_tables WHERE owner = :schema AND table_name LIKE :like
        UNION SELECT view_name FROM all_views WHERE owner = :schema AND view_name LIKE :like
        ORDER BY 1
    """,
    "sqlite": "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' AND name LIKE :like ORDER BY 1",
    "duckdb": """
        SELECT table_name FROM duckdb_tables()
        WHERE database_name = current_database() AND schema_name = :schema AND table_name LIKE :like
        UNION
        SELECT view_name FROM duckdb_views()
        WHERE database_name = current_database() AND schema_name = :schema AND view_name LIKE :like AND NOT internal
        ORDER BY 1
    """,
}


def glob_to_like(pattern: str) -> str:
    """Glob to SQL LIKE: * -> %, ? -> _ (results are filtered with the exact glob afterwards)."""
    return pattern.replace("*", "%").replace("?", "_")


def list_tables(engine: Engine, dialect: str, schema: str | None, pattern: str) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(text(_TABLES[dialect]), {"schema": schema, "like": glob_to_like(pattern)}).fetchall()
    # LIKE treats _ as a wildcard; filter again with the exact glob.
    return [r[0] for r in rows if fnmatch.fnmatchcase(r[0].lower(), pattern.lower())]


def discover_columns(engine: Engine, dialect: str, schema: str | None, table: str) -> list[Column]:
    """Columns of one table from the system catalog. Raises if the table is not found."""
    with engine.connect() as conn:
        rows = conn.execute(text(_COLUMNS[dialect]), {"schema": schema, "table": table}).fetchall()
    if not rows:
        where = f"{schema}.{table}" if schema else table
        hint = " (Oracle names are usually UPPER case)" if dialect == "oracle" else ""
        raise LookupError(f"{where} not found in the {dialect} system catalog, or the login can't see it{hint}.")
    out = []
    for r in rows:
        base, precision, scale = _split_type(str(r[1]))
        out.append(
            Column(
                name=r[0],
                source_type=base,
                nullable=bool(r[2]),
                precision=_int(r[3]) if r[3] is not None else precision,
                scale=_int(r[4]) if r[4] is not None else scale,
                length=_int(r[5]),
                ordinal=int(r[6]),
                is_pk=bool(r[7]),
            )
        )
    return out


def _split_type(raw: str) -> tuple[str, int | None, int | None]:
    """'NUMERIC(14, 2)' -> ('numeric', 14, 2). SQLite and some views put precision in the type name."""
    m = re.match(r"^\s*([^(]+?)\s*\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)\s*(.*)$", raw)
    if not m:
        return raw.strip().lower(), None, None
    base = (m.group(1) + (" " + m.group(4) if m.group(4) else "")).strip().lower()
    return base, int(m.group(2)), _int(m.group(3))


def _int(v: Any) -> int | None:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


# ── Source type -> dlt data type ───────────────────────────────────────────────
# dlt types: text, bigint, double, decimal, bool, timestamp, date, time, binary, json.
# Unknown types fall back to text (safe in bronze; silver casts).

_TYPE_RULES: list[tuple[str, str]] = [
    (r"^(tinyint|smallint|mediumint|int|integer|bigint|int2|int4|int8|serial|bigserial|smallserial)\b", "bigint"),
    (r"^(bit|bool|boolean)$", "bool"),
    (r"^(decimal|numeric|number|money|smallmoney)\b", "decimal"),
    (r"^(real|float|float4|float8|double|double precision|binary_float|binary_double)\b", "double"),
    (r"^(timestamp|datetime|datetime2|smalldatetime|datetimeoffset|timestamp with time zone|timestamp without time zone|timestamptz)\b", "timestamp"),
    (r"^date$", "date"),
    (r"^(time|time without time zone|time with time zone)\b", "time"),
    (r"^(binary|varbinary|blob|bytea|image|raw|long raw|longblob|mediumblob)\b", "binary"),
    (r"^(json|jsonb)$", "json"),
]


def dlt_type(col: Column) -> dict[str, Any]:
    st = col.source_type
    # SQL Server 'bit' is boolean; mysql tinyint(1) is commonly boolean but we keep bigint.
    for pattern, dtype in _TYPE_RULES:
        if re.match(pattern, st):
            if dtype == "decimal":
                # Oracle NUMBER without precision is an arbitrary number: keep as double.
                if col.precision is None:
                    return {"data_type": "double"}
                if col.scale in (0, None) and col.precision <= 18 and st == "number":
                    return {"data_type": "bigint"}
                return {"data_type": "decimal", "precision": min(col.precision, 38), "scale": col.scale or 0}
            return {"data_type": dtype}
    return {"data_type": "text"}


def column_hints(columns: list[Column]) -> dict[str, dict[str, Any]]:
    """dlt `columns=` hints keyed by source column name."""
    return {
        c.name: {"name": c.name, "nullable": c.nullable, **dlt_type(c), **({"primary_key": True} if c.is_pk else {})}
        for c in columns
    }


_CURSOR_NAMES = re.compile(
    r"(updated|modified|changed|last_?update|timestamp|endret|oppdatert|sist_?endret|rowversion|created|opprettet|id$)",
    re.I,
)


def cursor_candidates(columns: list[Column]) -> list[str]:
    """Columns that look like they only grow: timestamps/dates/integers with telling names."""
    out = []
    for c in columns:
        t = dlt_type(c)["data_type"]
        if t in ("timestamp", "date", "bigint") and _CURSOR_NAMES.search(c.name) and not c.nullable:
            out.append(c.name)
        elif t in ("timestamp",) and _CURSOR_NAMES.search(c.name):
            out.append(c.name)
    return out
