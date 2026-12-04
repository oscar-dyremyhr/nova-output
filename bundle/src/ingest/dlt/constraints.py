"""Informational primary and foreign keys on bronze tables.

Bronze keeps what the source says about its keys, so analysts, BI tools and the Genie
space see how tables join. In Unity Catalog these constraints are informational: they
document the model and help the optimizer, but are NOT enforced (duplicates and
orphans can still land in bronze; silver checks them).

Where they come from, per table in ingestion.yaml:
- primary key: the source's system catalog (or `primary_key:` in the YAML)
- foreign keys: the source's system catalog (sys.foreign_keys, information_schema
  referential_constraints, ALL_CONSTRAINTS type R, pragma_foreign_key_list), or
  `foreign_keys:` in the YAML (needed for REST sources; `[]` turns them off)
- `constraints: false` (table or defaults) turns both off.

A foreign key is only added when the table it points at is also loaded by the same
ingestion.yaml; otherwise it is logged as skipped. Names on both sides go through the
same renames and dlt naming as the columns, so they match bronze.
"""

from __future__ import annotations

import fnmatch
from dataclasses import asdict, dataclass, field
from typing import Any

from catalog_discovery import ForeignKey
from ingest_config import IngestionConfig, Table, default_name


@dataclass
class Constraint:
    catalog: str
    schema: str
    table: str
    name: str
    kind: str  # PRIMARY KEY | FOREIGN KEY
    columns: list[str]
    ref_schema: str = ""
    ref_table: str = ""
    ref_columns: list[str] = field(default_factory=list)
    origin: str = "catalog"  # catalog | ingestion.yaml
    status: str = "planned"  # planned | applied | exists | recorded | skipped | failed
    note: str = ""

    def row(self, run_id: str) -> dict[str, Any]:
        d = asdict(self)
        d["columns"] = ", ".join(self.columns)
        d["ref_columns"] = ", ".join(self.ref_columns)
        d["target"] = f"{self.catalog}.{self.schema}.{self.table}".lstrip(".")
        d["run_id"] = run_id
        return d


def _renamed(t: Table, col: str) -> str:
    return t.rename.get(col, col)


def find_table(cfg: IngestionConfig, source: str, schema: str | None, table: str) -> Table | None:
    """The table entry in ingestion.yaml that loads <source>.<schema>.<table>, if any (patterns included)."""
    for t in cfg.tables:
        if t.source != source or not t.source_table:
            continue
        if schema and t.source_schema and t.source_schema.lower() != schema.lower():
            continue
        if t.source_table.lower() == table.lower():
            return t
        if t.is_pattern and fnmatch.fnmatchcase(table.lower(), t.source_table.lower()):
            name = default_name(t.source, table, cfg.sources[t.source].mock)
            return Table(**{**t.__dict__, "source_table": table, "name": name, "target_table": name})
    return None


def find_target(cfg: IngestionConfig, target: str) -> Table | None:
    return next((t for t in cfg.tables if t.target_table == target or t.name == target), None)


def plan(
    cfg: IngestionConfig,
    t: Table,
    catalog: str,
    table_id: str,
    naming: Any,
    catalog_fks: list[ForeignKey],
    ref_pk: dict[str, list[str]],
) -> list[Constraint]:
    """Constraints for one loaded table. `naming` is the dlt naming of its pipeline;
    `ref_pk` maps a referenced table's name to its source primary key (from this run)."""
    if not t.constraints:
        return []
    norm = naming.normalize_identifier
    out: list[Constraint] = []
    if t.primary_key:
        out.append(Constraint(catalog, t.target_schema, table_id, f"pk_{table_id}"[:255], "PRIMARY KEY",
                              [norm(_renamed(t, k)) for k in t.primary_key], origin="catalog" if t.source_table else "ingestion.yaml"))

    wanted: list[tuple[list[str], Table | None, list[str], str, str]] = []  # cols, ref table, ref cols, origin, label
    if t.foreign_keys is not None:
        for fk in t.foreign_keys:
            ref = fk["references"]
            rt = find_target(cfg, ref["target"]) if ref.get("target") else find_table(cfg, t.source, ref.get("schema", t.source_schema), ref["table"])
            wanted.append((fk["columns"], rt, ref.get("columns") or [], "ingestion.yaml", ref.get("target") or ref.get("table")))
    else:
        for fk in catalog_fks:
            rt = find_table(cfg, t.source, fk.ref_schema or t.source_schema, fk.ref_table)
            wanted.append((fk.columns, rt, fk.ref_columns, "catalog", f"{fk.ref_schema + '.' if fk.ref_schema else ''}{fk.ref_table}"))

    for cols, rt, ref_cols, origin, label in wanted:
        tcols = [norm(_renamed(t, c)) for c in cols]
        name = f"fk_{table_id}_{'_'.join(tcols)}"[:255]
        if rt is None:
            out.append(Constraint(catalog, t.target_schema, table_id, name, "FOREIGN KEY", tcols, ref_table=label, origin=origin,
                                  status="skipped", note=f"{label} is not loaded by ingestion.yaml"))
            continue
        ref_cols = ref_cols or (rt.primary_key or ref_pk.get(rt.name) or [])
        if not ref_cols:
            out.append(Constraint(catalog, t.target_schema, table_id, name, "FOREIGN KEY", tcols, ref_table=rt.target_table, origin=origin,
                                  status="skipped", note=f"no primary key known for {rt.target_table}"))
            continue
        out.append(Constraint(
            catalog, t.target_schema, table_id, name, "FOREIGN KEY", tcols,
            ref_schema=rt.target_schema, ref_table=norm(rt.target_table), ref_columns=[norm(_renamed(rt, c)) for c in ref_cols], origin=origin,
        ))
    return out
