"""make scaffold: draft a client's silver layer (a dbt project) from what is in bronze.

    python scaffold.py --out clients/<client>/transforms --tables-file clients/<client>/ingestion.yaml \
        --platform databricks --host https://adb-... --warehouse-id <id> --catalog <catalog> [--only 'mock_*'] [--dry-run]
    python scaffold.py --out <dir> --platform duckdb --duckdb-file lake.duckdb      # the demo

It reads the bronze tables nova-ingest loaded (bronze_metadata.py: columns, types,
comments, primary and foreign keys, the cursor) and writes, per table:

    models/silver/<table>.sql        one row per primary key: the newest version (cursor, then _loaded_at, _batch_id)
    models/silver/<table>.yml        descriptions from bronze comments; tests: key unique + not null, no orphan foreign keys
    snapshots/<table>_history.yml    only with history: true: SCD2 history (dbt snapshot) of the silver table

plus the project around them (dbt_project.yml, profiles, macros, README) once.

The generated files belong to the client. Regenerating never overwrites a file the
client changed: .nova/scaffold.lock.json remembers what scaffold wrote, a file that
still matches is refreshed (new bronze columns arrive), an edited one is kept and the
new draft goes to .nova/proposed/<same path> to compare by hand. A file the client
deleted stays deleted. --reset <glob> drafts matching files afresh.

Settings: <out>/nova_scaffold.yml (written on the first run, then the client's).
Nothing is written to bronze or the platform. docs/SILVER.md
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bronze_metadata import BronzeTable, Reader, read_bronze  # noqa: E402
from ingest_config import IngestionConfig, load_config  # noqa: E402

GENERATOR = "nova scaffold v1"
SEVERITIES = ("error", "warn", "off")
MATERIALIZED = ("table", "view")
LOCK = ".nova/scaffold.lock.json"
METADATA = ".nova/bronze_metadata.json"
PROPOSED = ".nova/proposed"
OPTIONS = "nova_scaffold.yml"
# Words that need quoting as column names on at least one platform. dlt keeps them as they are.
RESERVED = {"all", "and", "as", "between", "by", "case", "cast", "check", "column", "constraint", "create", "cross", "current_date",
            "current_time", "current_timestamp", "current_user", "default", "distinct", "else", "end", "except", "false", "fetch", "for",
            "foreign", "from", "full", "grant", "group", "having", "in", "inner", "intersect", "interval", "into", "is", "join", "lateral",
            "left", "like", "limit", "natural", "not", "null", "of", "offset", "on", "or", "order", "outer", "primary", "references",
            "right", "select", "table", "then", "to", "true", "union", "unique", "user", "using", "when", "where", "window", "with"}


# ── Settings (nova_scaffold.yml) ──────────────────────────────────────────────

def default_options(cfg: IngestionConfig | None) -> str:
    meta = cfg.meta_name if cfg else (lambda k: f"_{k}")
    drop = ["_dlt_*", meta("landing_file"), "_rescued_data"]
    return f"""# How `make scaffold` drafts this client's silver layer (docs/SILVER.md).
# Yours to change. scaffold reads it on every run and never overwrites it once you edit it.
version: 1
schema: silver              # where the silver tables go (must exist; stack 20 creates it)
materialized: table         # table | view   (view: nothing stored, always current, slower on big tables)
history: false              # true = SCD2 history for every table with a key: snapshots/<table>_history.yml
tests:
  primary_key: error        # error | warn | off   the key is unique and never null in silver
  foreign_keys: warn        # error | warn | off   no orphan rows (a key that points at a missing row)
include: ["*"]              # bronze tables to draft (globs on the table name)
exclude: []
drop_columns: {json.dumps(drop)}   # bronze columns left out of silver (globs)
tables: {{}}                  # per table, e.g. mock_erp_customer: {{ history: true }}  or  some_table: {{ skip: true, materialized: view }}
"""


@dataclass
class Options:
    schema: str = "silver"
    materialized: str = "table"
    history: bool = False
    pk_severity: str = "error"
    fk_severity: str = "warn"
    include: list[str] = field(default_factory=lambda: ["*"])
    exclude: list[str] = field(default_factory=list)
    drop_columns: list[str] = field(default_factory=list)
    tables: dict[str, dict[str, Any]] = field(default_factory=dict)

    def for_table(self, name: str) -> dict[str, Any]:
        t = self.tables.get(name) or {}
        return {"history": t.get("history", self.history), "materialized": t.get("materialized", self.materialized), "skip": t.get("skip", False)}

    def wants(self, name: str) -> bool:
        return (any(fnmatch.fnmatchcase(name, g) for g in self.include)
                and not any(fnmatch.fnmatchcase(name, g) for g in self.exclude)
                and not self.for_table(name)["skip"])


def parse_options(text: str, where: str) -> Options:
    raw = yaml.safe_load(text) or {}
    errors: list[str] = []
    if raw.get("version", 1) != 1:
        errors.append("version: only 1 is supported")
    known = {"version", "schema", "materialized", "history", "tests", "include", "exclude", "drop_columns", "tables"}
    errors += [f"{k}: unknown key ({', '.join(sorted(known))})" for k in raw if k not in known]
    tests = raw.get("tests") or {}
    o = Options(
        schema=str(raw.get("schema", "silver")),
        materialized=str(raw.get("materialized", "table")),
        history=raw.get("history", False),
        pk_severity=str(tests.get("primary_key", "error")),
        fk_severity=str(tests.get("foreign_keys", "warn")),
        include=list(raw.get("include") or ["*"]),
        exclude=list(raw.get("exclude") or []),
        drop_columns=list(raw.get("drop_columns") or []),
        tables=dict(raw.get("tables") or {}),
    )
    if not re.match(r"^[a-z_][a-z0-9_]*$", o.schema):
        errors.append("schema: lowercase letters, digits and _")
    if o.materialized not in MATERIALIZED:
        errors.append(f"materialized: {' | '.join(MATERIALIZED)}")
    if not isinstance(o.history, bool):
        errors.append("history: true | false")
    for k, v in (("tests.primary_key", o.pk_severity), ("tests.foreign_keys", o.fk_severity)):
        if v not in SEVERITIES:
            errors.append(f"{k}: {' | '.join(SEVERITIES)}")
    for name, t in o.tables.items():
        if not isinstance(t, dict):
            errors.append(f"tables.{name}: a mapping like {{ history: true }}")
            continue
        for k, v in t.items():
            if k not in ("history", "skip", "materialized"):
                errors.append(f"tables.{name}.{k}: unknown (history | skip | materialized)")
            elif k == "materialized" and v not in MATERIALIZED:
                errors.append(f"tables.{name}.materialized: {' | '.join(MATERIALIZED)}")
            elif k != "materialized" and not isinstance(v, bool):
                errors.append(f"tables.{name}.{k}: true | false")
    if errors:
        raise SystemExit(f"{where}:\n  - " + "\n  - ".join(errors))
    return o


# ── Drafting one table ───────────────────────────────────────────────────────

def q(col: str) -> str:
    """A column name as it goes into SQL: plain when safe, else quoted by the adapter."""
    if re.match(r"^[a-z_][a-z0-9_]*$", col) and col not in RESERVED:
        return col
    return "{{ adapter.quote(" + json.dumps(col) + ") }}"


class _NoAliases(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True


def _yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=_NoAliases, sort_keys=False, allow_unicode=True, width=120)


def _header(kind: str, t: BronzeTable) -> str:
    return (f"{kind} Drafted by `make scaffold` ({GENERATOR}) from bronze.{t.name}. This file is yours: once you change it,\n"
            f"{kind} scaffold leaves it alone and puts new drafts in .nova/proposed/ (docs/SILVER.md).\n")


@dataclass
class Draft:
    sql: str
    yml: str
    snapshot: str | None
    notes: list[str]


def draft_table(t: BronzeTable, opts: Options, meta: dict[str, str], scaffolded: set[str]) -> Draft:
    per = opts.for_table(t.name)
    notes: list[str] = []
    dropped = [c.name for c in t.columns if any(fnmatch.fnmatchcase(c.name, g) for g in opts.drop_columns)]
    keep = [c for c in t.columns if c.name not in dropped]
    audit = {v for v in meta.values()}
    have = {c.name for c in t.columns}
    pk = t.primary_key

    # Newest version first: the cursor (when the source has one), then when and in which run it landed.
    order = list(dict.fromkeys(c for c in (t.cursor, meta["loaded_at"], meta["batch_id"]) if c and c in have))
    if order == [t.cursor] or not order:  # no audit columns configured: dlt's own load id still orders the runs
        order += ["_dlt_load_id"] if "_dlt_load_id" in have else []
    select = ",\n".join(f"    {q(c.name)}" for c in keep)
    mat = per["materialized"]
    config = f"{{{{ config(materialized={json.dumps(mat)}, schema={json.dumps(opts.schema)}" + (", tags=['mock']" if t.is_mock else "") + ") }}"
    src = f"{{{{ source('bronze', {json.dumps(t.name)}) }}}}"
    if pk and order:
        sql = f"""{_header('--', t)}--
-- Current rows: one per {', '.join(pk)}, the newest version ({', '.join(order)} descending).
{config}

with ranked as (
    select
        *,
        row_number() over (
            partition by {', '.join(q(c) for c in pk)}
            order by {', '.join(f'{q(c)} desc' for c in order)}
        ) as _nova_row
    from {src}
)

select
{select}
from ranked
where _nova_row = 1
"""
    else:
        why = "no primary key is known" if not pk else "there is no column to order versions by"
        notes.append(f"{t.name}: not deduplicated, {why} (set primary_key: in ingestion.yaml)")
        sql = f"""{_header('--', t)}--
-- Not deduplicated: {why}. Add `primary_key:` for this table in ingestion.yaml and run make scaffold again.
{config}

select
{select}
from {src}
"""

    # Tests and descriptions.
    model: dict[str, Any] = {"name": t.name, "description": t.comment or f"Silver copy of bronze.{t.name}."}
    model["config"] = {"tags": ["nova_scaffold"] + (["mock"] if t.is_mock else []),
                       "meta": {"bronze": f"{t.schema}.{t.name}", "load": t.load or "unknown", "primary_key": pk,
                                **({"nova_data": "mock"} if t.is_mock else {})}}
    if t.is_mock:
        model["config"]["databricks_tags"] = {"nova_data": "mock"}  # Unity Catalog tag, like bronze (verify)
    model_tests: list[Any] = []
    col_tests: dict[str, list[Any]] = {}
    if pk and opts.pk_severity != "off":
        sev = {"config": {"severity": opts.pk_severity}}
        if len(pk) == 1:
            col_tests.setdefault(pk[0], []).extend([{"unique": sev}, {"not_null": sev}])
        else:
            model_tests.append({"nova_unique_key": {"arguments": {"columns": pk}, **sev}})
            for c in pk:
                col_tests.setdefault(c, []).append({"not_null": sev})
    if opts.fk_severity != "off":
        for fk in t.foreign_keys:
            if not set(fk.columns) <= {c.name for c in keep}:
                continue
            to = f"ref('{fk.ref_table}')" if fk.ref_table in scaffolded else f"source('bronze', '{fk.ref_table}')"
            sev = {"config": {"severity": opts.fk_severity}}
            if len(fk.columns) == 1 and len(fk.ref_columns) == 1:
                col_tests.setdefault(fk.columns[0], []).append({"relationships": {"arguments": {"to": to, "field": fk.ref_columns[0]}, **sev}})
            elif len(fk.columns) == len(fk.ref_columns):
                model_tests.append({"nova_foreign_key": {"arguments": {"columns": fk.columns, "to": to, "to_columns": fk.ref_columns}, **sev}})
    if model_tests:
        model["data_tests"] = model_tests
    columns = []
    for c in keep:
        entry: dict[str, Any] = {"name": c.name}
        if c.comment:
            entry["description"] = c.comment
        if c.name in col_tests:
            entry["data_tests"] = col_tests[c.name]
        columns.append(entry)
    model["columns"] = columns
    yml = _header("#", t) + _yaml({"version": 2, "models": [model]})

    snapshot = None
    if per["history"]:
        if not pk:
            notes.append(f"{t.name}: history skipped, no primary key")
        else:
            business = [c.name for c in keep if c.name not in audit and c.name not in pk]
            cursor = t.column(t.cursor) if t.cursor else None
            if cursor and re.search(r"timestamp|date", cursor.data_type, re.I) and cursor.name in {c.name for c in keep}:
                strategy: dict[str, Any] = {"strategy": "timestamp", "updated_at": t.cursor}
            else:
                strategy = {"strategy": "check", "check_cols": business or "all"}
            snap_cfg = {
                "schema": opts.schema,
                "unique_key": pk[0] if len(pk) == 1 else pk,
                **strategy,
                # Full loads replace bronze, so a row that is gone was deleted in the source. Incremental loads never
                # see deletes, so history keeps the last version open.
                "hard_deletes": "invalidate" if t.load == "full" else "ignore",
                "tags": ["nova_scaffold"] + (["mock"] if t.is_mock else []),
            }
            snapshot = _header("#", t)
            snapshot += "# SCD2 history of the silver table: dbt_valid_from / dbt_valid_to per version; the open version has dbt_valid_to null.\n"
            snapshot += _yaml({"snapshots": [{
                "name": f"{t.name}_history",
                "relation": f"ref('{t.name}')",
                "description": f"History (SCD2) of silver.{t.name}: one row per version.",
                "config": snap_cfg,
            }]})
    return Draft(sql, yml, snapshot, notes)


def sources_yml(tables: list[BronzeTable]) -> str:
    by_schema: dict[str, list[BronzeTable]] = {}
    for t in tables:
        by_schema.setdefault(t.schema, []).append(t)
    srcs = []
    for schema, ts in sorted(by_schema.items()):
        srcs.append({
            "name": "bronze" if schema == "bronze" else schema,
            "schema": schema,
            "database": "{{ target.database }}",
            "description": "Loaded by nova-ingest (ingestion.yaml). Read only.",
            "tables": [{"name": t.name, "description": t.comment} if t.comment else {"name": t.name} for t in sorted(ts, key=lambda t: t.name)],
        })
    return ("# Drafted by `make scaffold`: the bronze tables silver reads. Refreshed while you leave it unchanged.\n"
            + _yaml({"version": 2, "sources": srcs}))


# ── The project around the models (written once) ─────────────────────────────

def project_files(project: str, opts: Options) -> dict[str, str]:
    return {
        "dbt_project.yml": f"""# dbt project for this client's silver layer. Drafted once by `make scaffold`; yours from then on.
# Runs as the nova-silver job (dbt build) in the client's workspace, or locally (README.md).
name: {project}
version: "1.0.0"
config-version: 2
profile: nova
model-paths: [models]
snapshot-paths: [snapshots]
macro-paths: [macros]
test-paths: [tests]
target-path: target
clean-targets: [target, logs]

models:
  {project}:
    +persist_docs: {{ relation: true, columns: true }}   # descriptions become table and column comments
""",
        "profiles/profiles.yml": """# Local runs only (the nova-silver job brings its own profile). dbt --profiles-dir profiles ...
nova:
  target: databricks
  outputs:
    databricks:                       # the client's SQL warehouse, with your own login (verify auth_type)
      type: databricks
      host: "{{ env_var('DATABRICKS_HOST', '') }}"
      http_path: "/sql/1.0/warehouses/{{ env_var('NOVA_WAREHOUSE_ID', '') }}"
      catalog: "{{ env_var('NOVA_CATALOG', '') }}"
      schema: silver
      auth_type: oauth
    duckdb:                           # the mocked demo (make scaffold-demo)
      type: duckdb
      path: "{{ env_var('NOVA_DUCKDB_FILE', 'lake.duckdb') }}"
      schema: silver
""",
        "macros/generate_schema_name.sql": """-- Use the schema a model names (silver) as it is, not <target schema>_silver.
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ (custom_schema_name or target.schema) | trim }}
{%- endmacro %}
""",
        "macros/nova_tests.sql": """-- Tests for keys with more than one column (single columns use dbt's unique, not_null, relationships).

-- No two rows share the key.
{% test nova_unique_key(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}

-- Every row's foreign key exists in the table it points at (rows with a null in the key are skipped).
{% test nova_foreign_key(model, columns, to, to_columns) %}
select {% for c in columns %}child.{{ c }}{% if not loop.last %}, {% endif %}{% endfor %}
from {{ model }} as child
left join {{ to }} as parent
  on {% for i in range(columns | length) %}child.{{ columns[i] }} = parent.{{ to_columns[i] }}{% if not loop.last %} and {% endif %}{% endfor %}
where {% for c in columns %}child.{{ c }} is not null and {% endfor %}parent.{{ to_columns[0] }} is null
{% endtest %}
""",
        ".gitignore": "target/\nlogs/\ndbt_packages/\n.nova/proposed/\n.user.yml\n",
        "README.md": f"""# Silver layer ({project})

This is your dbt project. `make scaffold` drafted it from bronze; from now on it is yours
to change. Silver is where bronze becomes trustworthy: one row per key, checked keys,
history where you want it. Gold, metric views and Genie build on top and are written for
you, not drafted.

| Path | What |
|---|---|
| `models/silver/<table>.sql` | current rows: one per primary key, the newest version |
| `models/silver/<table>.yml` | descriptions (from bronze comments) and tests: key unique + not null, no orphan foreign keys |
| `snapshots/<table>_history.yml` | SCD2 history, for tables with `history: true` in `{OPTIONS}` |
| `{OPTIONS}` | how scaffold drafts (schema, history, test severity, tables to skip) |
| `.nova/` | scaffold's bookkeeping: what it wrote (`scaffold.lock.json`), what bronze looked like (`bronze_metadata.json`) |

**Change anything.** When you edit a drafted file, `make scaffold` never overwrites it again.
It writes its new draft to `.nova/proposed/<same path>` instead, so you can compare. Files
you did not touch are refreshed (for example when bronze gets a new column). Delete a
file and it stays deleted. `make scaffold RESET='models/silver/x.*'` drafts those afresh.

**Run it.** `make bundle-deploy` ships this folder with the bundle; `make silver` (also the
`silver` step of `make up`) runs `dbt build` as the `nova-silver` job in your workspace:
models, snapshots and tests in order, failing on an `error` test. Locally:

```bash
export DATABRICKS_HOST=... NOVA_WAREHOUSE_ID=... NOVA_CATALOG=...
dbt build --project-dir . --profiles-dir profiles
```
""",
    }


# ── Writing without clobbering ───────────────────────────────────────────────

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Writer:
    """Writes drafts under `root`, never over a file the client changed (see module doc)."""

    def __init__(self, root: Path, dry_run: bool, reset: list[str]) -> None:
        self.root = root
        self.dry = dry_run
        self.reset = reset
        lock = root / LOCK
        self.lock: dict[str, Any] = json.loads(lock.read_text()) if lock.exists() else {"generator": GENERATOR, "files": {}}
        self.report: dict[str, list[str]] = {k: [] for k in ("new", "updated", "unchanged", "kept", "deleted")}

    def put(self, rel: str, content: str, propose: bool = True) -> str:
        path = self.root / rel
        new = _sha(content)
        files: dict[str, str] = self.lock["files"]
        old = files.get(rel)
        if any(fnmatch.fnmatchcase(rel, g) for g in self.reset):  # --reset: draft afresh, whatever is there
            self._write(path, content)
            files[rel] = new
            self.report["updated"].append(rel)
            return "updated"
        if not path.exists():
            if old is not None:
                self.report["deleted"].append(rel)  # the client removed it: leave it removed
                return "deleted"
            self._write(path, content)
            files[rel] = new
            self.report["new"].append(rel)
            return "new"
        cur = _sha(path.read_text(encoding="utf-8"))
        if cur == new:
            files[rel] = new
            self.report["unchanged"].append(rel)
            return "unchanged"
        if old is not None and cur == old:
            self._write(path, content)
            files[rel] = new
            self.report["updated"].append(rel)
            return "updated"
        if propose:  # edited by the client (or not ours): keep it, show the new draft next to it
            self._write(self.root / PROPOSED / rel, content)
            self.report["kept"].append(rel)
        else:
            self.report["unchanged"].append(rel)
        return "kept"

    def _write(self, path: Path, content: str) -> None:
        if self.dry:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def save(self, metadata: dict[str, Any]) -> None:
        if self.dry:
            return
        self.lock["generator"] = GENERATOR
        self.lock["files"] = dict(sorted(self.lock["files"].items()))
        self._write(self.root / LOCK, json.dumps(self.lock, indent=2) + "\n")
        self._write(self.root / METADATA, json.dumps(metadata, indent=2, default=str, ensure_ascii=False) + "\n")


# ── Main ─────────────────────────────────────────────────────────────────────

def scaffold(out: Path, tables: list[BronzeTable], cfg: IngestionConfig | None, project: str,
             only: str = "", dry_run: bool = False, reset: list[str] | None = None) -> dict[str, Any]:
    if not dry_run:
        out.mkdir(parents=True, exist_ok=True)
    w = Writer(out, dry_run, reset or [])
    if not dry_run:
        shutil.rmtree(out / PROPOSED, ignore_errors=True)  # proposals are from this run only

    w.put(OPTIONS, default_options(cfg), propose=False)  # the client's settings: never a proposal
    opts_path = out / OPTIONS
    opts = parse_options(opts_path.read_text(encoding="utf-8") if opts_path.exists() else default_options(cfg), str(opts_path))
    for rel, content in project_files(project, opts).items():
        w.put(rel, content)

    globs = [g.strip() for g in only.split(",") if g.strip()]
    chosen = [t for t in tables if opts.wants(t.name) and (not globs or any(fnmatch.fnmatchcase(t.name, g) for g in globs))]
    names = {t.name for t in chosen}
    meta = {k: (cfg.meta_name(k) if cfg else f"_{k}") for k in ("loaded_at", "batch_id", "source_system", "source_object", "is_mock", "landing_file", "source_file")}

    previous: dict[str, Any] = {}
    if (out / METADATA).exists():
        previous = {t["name"]: t for t in json.loads((out / METADATA).read_text()).get("tables", [])}
    notes: list[str] = []
    for t in chosen:
        d = draft_table(t, opts, meta, names)
        notes += d.notes
        if t.name in previous:
            before = {c["name"] for c in previous[t.name].get("columns", [])}
            added = [c.name for c in t.columns if c.name not in before]
            if added:
                notes.append(f"{t.name}: new in bronze since the last scaffold: {', '.join(added)}")
        w.put(f"models/silver/{t.name}.sql", d.sql)
        w.put(f"models/silver/{t.name}.yml", d.yml)
        if d.snapshot:
            w.put(f"snapshots/{t.name}_history.yml", d.snapshot)
    # Sources list every bronze table scaffold knows (also ones left out, so foreign keys can point at them).
    w.put("models/silver/_sources.yml", sources_yml(tables))

    all_now = {t.name for t in tables}
    stale = sorted(rel for rel in w.lock["files"] if rel.startswith("models/silver/") and Path(rel).stem not in all_now | {"_sources"})
    if globs:  # a partial run keeps what it did not look at
        previous.update({t.name: t.to_dict() for t in tables})
        tables_out = list(previous.values())
    else:
        tables_out = [t.to_dict() for t in tables]
    w.save({"generator": GENERATOR, "tables": sorted(tables_out, key=lambda t: t["name"])})
    return {"report": w.report, "notes": notes, "stale": stale, "tables": sorted(names)}


def print_report(res: dict[str, Any], out: Path, dry_run: bool) -> None:
    r = res["report"]
    print(f"{'Would draft' if dry_run else 'Drafted'} silver for {len(res['tables'])} tables in {out}: {', '.join(res['tables']) or '-'}")
    labels = {"new": "new", "updated": "refreshed (you had not changed them)", "kept": "KEPT, you changed them; new draft in .nova/proposed/",
              "deleted": "left out, you deleted them", "unchanged": "unchanged"}
    for k in ("new", "updated", "kept", "deleted"):
        for rel in r[k]:
            print(f"  {k:<9} {rel}" + (f"   ({labels[k]})" if k in ("kept", "deleted") else ""))
    print(f"  {len(r['unchanged'])} files unchanged.")
    for n in res["notes"]:
        print(f"  note: {n}")
    for s in res["stale"]:
        print(f"  note: {s} reads a table that is no longer in bronze (left in place)")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", required=True, help="the client's transforms folder, e.g. clients/<client>/transforms")
    p.add_argument("--tables-file", default="", help="clients/<client>/ingestion.yaml (for the cursor and metadata column names)")
    p.add_argument("--platform", default="duckdb")
    p.add_argument("--duckdb-file", default="")
    p.add_argument("--host", default="")
    p.add_argument("--warehouse-id", default="")
    p.add_argument("--catalog", default="")
    p.add_argument("--ops-schema", default="ops")
    p.add_argument("--project", default="", help="dbt project name (default: <client folder>_transforms)")
    p.add_argument("--only", default="", help="comma-separated globs on bronze table names")
    p.add_argument("--reset", default="", help="comma-separated globs on file paths to draft afresh, e.g. 'models/silver/x.*'")
    p.add_argument("--from-metadata", default="", help="read bronze from a bronze_metadata.json instead of the platform")
    p.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    a = p.parse_args(argv)

    out = Path(a.out)
    cfg = load_config(a.tables_file) if a.tables_file and Path(a.tables_file).exists() else None
    if a.from_metadata:
        tables = [BronzeTable.from_dict(t) for t in json.loads(Path(a.from_metadata).read_text())["tables"]]
    else:
        tables = read_bronze(Reader(a.platform, a.catalog, a.duckdb_file, a.host, a.warehouse_id), cfg, a.ops_schema)
    if not tables:
        print("No bronze tables found in ops.ingest_runs: run nova-ingest first (make ingest-run / make up STEPS=ingest).", file=sys.stderr)
        return 1
    project = a.project or re.sub(r"[^a-z0-9_]+", "_", f"{out.resolve().parent.name}_transforms".lower())
    res = scaffold(out, tables, cfg, project, a.only, a.dry_run, [g.strip() for g in a.reset.split(",") if g.strip()])
    print_report(res, out, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
