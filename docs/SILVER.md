# Silver layer: drafted from bronze, then the client's

Bronze is a faithful copy of the sources (docs/INGESTION.md). Silver is where it becomes
trustworthy: one row per key, keys that are checked, history where it matters. Nova
**drafts** silver from what bronze already knows about itself; from then on it is the
client's code to change. Gold, metric views and the Genie space are written for each
client and are not drafted.

```text
bronze tables + ops.ingest_runs / ops.ingest_constraints     (written by nova-ingest)
        │  make scaffold CLIENT=<client>      reads only, on your machine, your own login
        ▼
clients/<client>/transforms/               a dbt project, committed with the client's folder
  models/silver/<table>.sql                current rows: one per primary key, the newest version
  models/silver/<table>.yml                descriptions + tests (key unique + not null, no orphan foreign keys)
  snapshots/<table>_history.yml            SCD2 history, where history: true
  nova_scaffold.yml                        how scaffold drafts (the client's settings)
        │  make bundle-deploy ships it; make silver (a make up step) runs it
        ▼
nova-silver job: dbt build                 models → tests → snapshots, in order; 04:15 Oslo
<catalog>.silver.<table>                   + <table>_history
```

## Why dbt (and not Lakeflow Declarative Pipelines)

Both would work on Databricks. dbt wins here because:

- **Every platform.** `platform.type` can be Snowflake or Fabric later. dbt runs on all of
  them with the same models; Lakeflow pipelines only run on Databricks.
- **Testable without a cloud.** With `dbt-duckdb` the drafted project runs on a laptop and in
  CI over the mocked ingestion demo, the same way the bronze side is tested.
- **The checks we need are built in.** Uniqueness, not-null and orphan checks (`relationships`)
  are standard dbt tests, and cross-table orphan checks are awkward as Lakeflow expectations.
  SCD2 history is a dbt snapshot.
- **The client can own it.** dbt is the most common transform tool; a client's own team or the
  next consultant knows it, and it moves with `make handover`.

What we give up: Lakeflow's streaming tables and `AUTO CDC` would be cheaper for very large,
append-heavy tables. A client who needs that can add a Lakeflow pipeline next to the dbt
project; nothing in the scaffold stops it.

## Draft it

```bash
pip install -r bundle/src/silver/requirements-local.txt     # dbt-core, dbt-duckdb, databricks-sql-connector
make scaffold CLIENT=<client>                 # draft or refresh clients/<client>/transforms
make scaffold CLIENT=<client> DRY=1           # show what would change, write nothing
make scaffold CLIENT=<client> ONLY='erp_*'    # some bronze tables only (globs)
make scaffold CLIENT=<client> RESET='models/silver/erp_customer.*'   # draft these files afresh
```

It needs bronze to exist (`make ingest-run` or `make up STEPS=ingest` first). It reads,
through the client's SQL warehouse with your own login:

| What | From |
|---|---|
| Which tables | `ops.ingest_runs` (every table nova-ingest has loaded), with load type and mock flag |
| Columns, types, comments | `information_schema.columns` / `.tables`, so after renames and schema evolution |
| Primary and foreign keys | `ops.ingest_constraints`, the latest run per table (`skipped` keys are left out) |
| Cursor | the table's `cursor:` in `ingestion.yaml`, renamed like bronze |
| Audit columns | `metadata:` in `ingestion.yaml` (`_loaded_at`, `_batch_id`, …) |

It writes nothing to the platform. What it read is kept in `.nova/bronze_metadata.json`.

## What it drafts, per table

**Current rows** (`models/silver/<table>.sql`). One row per primary key: the newest version,
ordered by the cursor (when the table has one), then `_loaded_at`, then `_batch_id`. All
bronze columns except `drop_columns` (default: dlt's `_dlt_*`, `_landing_file`,
`_rescued_data`); the audit columns stay, so every silver row says when and how it arrived.
A table with no known key is copied as it is, with a note: add `primary_key:` in
ingestion.yaml (REST sources, views) and draft again. Mock tables keep their `mock_` name,
their `_is_mock` column, the "MOCK DATA" description and a `nova_data=mock` tag.

**Tests and descriptions** (`models/silver/<table>.yml`). Descriptions come from the bronze
comments (so from the source system), and become Unity Catalog comments (`persist_docs`).

| Test | From | Default severity |
|---|---|---|
| key `unique` + `not_null` (`nova_unique_key` for keys with several columns) | primary key | `error`: the job fails |
| `relationships` (`nova_foreign_key` for several columns): no orphan rows | foreign keys | `warn`: logged, job goes on |

Orphans warn by default because real ERPs have them (a deleted customer with old orders);
change it to `error` per client once the data is clean.

**History** (`snapshots/<table>_history.yml`, only with `history: true`). A dbt snapshot of
the silver table: one row per version with `dbt_valid_from` / `dbt_valid_to` (null for the
current one). Strategy `timestamp` on the cursor when it is a date or timestamp, else `check`
on the business columns (not the audit columns, which change every load). Full loads replace
bronze, so a row that disappears was deleted at the source: `hard_deletes: invalidate` closes
it. Incremental loads never see deletes, so their last version stays open.

## The settings file: `nova_scaffold.yml`

Written once on the first run, then the client's.

```yaml
version: 1
schema: silver              # where silver goes
materialized: table         # table | view
history: false              # SCD2 for every table with a key
tests:
  primary_key: error        # error | warn | off
  foreign_keys: warn        # error | warn | off
include: ["*"]              # bronze tables to draft (globs)
exclude: []
drop_columns: ["_dlt_*", "_landing_file", "_rescued_data"]
tables:
  erp_customer: { history: true }
  erp_audit_log: { skip: true }
  erp_big_table: { materialized: view }
```

## Draft again without losing edits

The drafted files are the client's to change. `make scaffold` can run again at any time
(new tables, new columns after a source change) and never overwrites someone's work:

| The file … | On the next `make scaffold` |
|---|---|
| is new | written |
| is exactly what scaffold wrote last time | refreshed with the new draft (for example a new bronze column) |
| was changed by someone | **kept as it is**; the new draft goes to `.nova/proposed/<same path>` to compare |
| was deleted by someone | stays deleted |
| matches a `RESET=` glob | drafted afresh, edits or not |

`.nova/scaffold.lock.json` remembers a fingerprint (SHA-256) of every file scaffold wrote;
that is how it tells "untouched" from "changed". The run prints what happened per file, new
bronze columns per table, and models whose bronze table is gone (left in place).
`.nova/proposed/` is git-ignored.

## Run it

- `make bundle-deploy` copies `clients/<client>/transforms/` into the bundle (without
  `target/`, `.nova/`, `profiles/`), or an empty project when the client has none.
- `make silver CLIENT=<client>` runs the `nova-silver` job now. It is also the `silver` step
  of `make up` (after `ingest`, before `genie`), skipped when the client has no project.
- The job is a Databricks `dbt_task` on serverless: `dbt build` runs models, tests and
  snapshots in dependency order. A failing `error` test stops what depends on it (a snapshot
  is not taken from a table that failed its key test) and fails the job, which emails
  `client.alert_emails`. dbt builds a model before testing it, so a failing table is already
  in silver; gold should be built only after a green run.
- Databricks writes the dbt profile for the task (warehouse, catalog, `silver.schema`). The
  queries run on the client's SQL warehouse (auto-stop), billed to the client.
- Schedule 04:15 Oslo, after `nova-ingest` (03:30); paused in `dev`, on in `prod`.

Locally against the client's warehouse:

```bash
cd clients/<client>/transforms
export DATABRICKS_HOST=https://adb-… NOVA_WAREHOUSE_ID=… NOVA_CATALOG=…
dbt build --profiles-dir profiles
```

## Try it: the mocked demo (no cloud)

```bash
pip install -r bundle/src/ingest/dlt/requirements-local.txt -r bundle/src/silver/requirements-local.txt
make scaffold-demo
```

It runs the ingestion demo (mock ERP + mock Enhetsregisteret into DuckDB), drafts the dbt
project, runs `dbt build` on DuckDB, then plays the client: turns on history for customers
and edits the customer model, while bronze gets a new product column. A second draft keeps
the edit (with a proposal next to it) and refreshes the product model. Then it changes data:
a renamed customer (history gets a second version), an older duplicate of an order (silver
keeps the newest), an order for a customer that does not exist (the orphan test warns), and
a customer with no key (the key test fails the build). CI runs it on every push.

## Oscar's sandbox

`clients/oscar-sbx/transforms/` is drafted for the mock ERP (`include: ["mock_erp_*"]`, history
on customers and products). It was drafted from the same mock ERP run locally (its
`.nova/bronze_metadata.json`), not yet from the sandbox. Run `make scaffold CLIENT=oscar-sbx`
after the next `make up`: files nobody has changed are refreshed from the real bronze.

## Not drafted

Gold tables, metric views, row filters and the Genie space depend on how each client runs its
business, so they are written per client (bundle/src/semantic/). The scaffold is a starting
point for silver only.
