# Ingestion with dlt (metadata-driven)

Load the client's own databases, APIs, SaaS apps (HubSpot, Salesforce), file drops
(SFTP, a storage account, SharePoint) into `bronze` without writing a pipeline per
table. The client lists **what** to load in one YAML file. Nova works out **how**:
columns, types and primary keys come from each source database's own system catalog,
and [dlt](https://dlthub.com/docs) (dltHub's open-source "data load tool", Python)
does the loading, incremental state and schema evolution.

Everything runs in the client's own workspace as `nova-ingest` Databricks jobs, one per
schedule (serverless, billed to the client), and lands on the client's own platform
(`platform.type`). Passwords and API keys stay in the client's Key
Vault. Nothing is hosted by Nova.

```text
clients/<client>/ingestion.yaml          (what to load; no secrets)
        │  make bundle-deploy copies it into the bundle and renders one job per schedule
        ▼
nova-ingest-<schedule> jobs (serverless, client's workspace; nightly = 03:30 Oslo by default)
  1. read the YAML, check it, keep the tables on this job's schedule
  2. for each SQL table: ask the source's system catalog for columns, types, primary key
     (REST: the endpoint or preset; files: list the folder, read new or changed files)
  3. dlt extracts (incremental on a cursor or per file, or full), adds the metadata columns, and
     landing: direct  loads through the SQL warehouse
     landing: adls    writes Parquet to the client's storage account, then Auto Loader
        │                                   secrets: Key Vault-backed secret scope
        ▼
<catalog>.bronze.<source>_<table>        + _loaded_at, _batch_id, … and dlt's _dlt_* tables
<catalog>.ops.ingest_runs                one row per table per run: rows, status, error
<catalog>.ops.ingest_columns             the column contract found in the catalog, per run
<catalog>.ops.ingest_constraints         primary/foreign keys per run and whether they were applied
```

Silver is drafted from this bronze metadata by `make scaffold` (a dbt project the client then owns, docs/SILVER.md); gold and metric views are written per client.

## Try it first: the mocked demo (no cloud)

```bash
pip install -r bundle/src/ingest/dlt/requirements-local.txt
make ingest-demo                 # direct load
make ingest-demo LANDING=adls    # via the landing zone (Parquet files, then the Auto Loader stand-in)
```

It seeds a small mocked ERP (SQLite: `customer`, `product`, `sales_order`), starts a local mock
of the public Enhetsregisteret API, then runs the real runner against DuckDB (which
stands in for Unity Catalog): discover, load, add rows, load again (only new and
changed rows arrive, order 1 is updated in place), then switches the ERP to version 2
(three new columns): two tables evolve, and the frozen product table stops. It also
checks keys and comments from the source catalog. Everything it loads is marked as mock
(`bronze.mock_*`, `_is_mock = true`), every table has the metadata columns, and the
API's Norwegian fields land as English columns. Last it runs `--mode e2e`.
Config: `bundle/src/ingest/dlt/mock/ingestion.yaml`.

The other source types and schedules have their own mocked demo:

```bash
make ingest-demo-sources                 # files, SFTP, SharePoint, HubSpot, Salesforce, schedules
make ingest-demo-sources LANDING=adls
```

It writes a folder of mock web shop exports (`seed_mock_shop.py`: one orders CSV per
day, a returns JSONL file, a budget workbook) and serves it as a plain folder, over a
local SFTP server (`mock_sftp.py`) and as a SharePoint library behind a mock Microsoft
Graph. The same mock server (`mock_saas_api.py`) plays HubSpot and Salesforce, so the
presets run unchanged. It loads everything, then lets two days pass: the `hourly`
schedule loads only the SFTP files and Salesforce (two new files, five new and three
changed accounts), and the `nightly` one picks up the folder. Last it renders the
scheduled jobs. Config: `bundle/src/ingest/dlt/mock/ingestion_sources.yaml`.

CI runs both demos in both landing modes plus a real Postgres test on every push.

## The YAML file

`clients/<client>/ingestion.yaml` (name set by `ingestion.tables_file`). Commented
template: `clients/_template/ingestion.yaml`. Real example with two public sources:
`docs/examples/ingestion-sources.yaml`.

```yaml
version: 1
defaults:
  target_schema: bronze
  load: full
sources:
  erp:
    type: sql
    dialect: mssql                # postgres | mssql | mysql | oracle | sqlite
    host: erp-sql.example.no
    port: 1433
    database: ERP
    username: nova_reader
    password_secret: erp-sql-password   # NAME of a Key Vault secret, never the value
    default_schema: dbo
tables:
  - { source: erp, table: Customer, load: full }
  - source: erp
    table: SalesOrderLine
    load: incremental
    cursor: ModifiedDate
    on_schema_change: freeze
  - { source: erp, table: "Ref*", load: full }   # every table matching, from the catalog
```

| Key | Where | Meaning |
|---|---|---|
| `type` | source | `sql`, `rest_api`, `filesystem` or `sharepoint` (see [Source types](#source-types-files-sharepoint-and-saas-presets)) |
| `dialect` | sql source | `postgres`, `mssql` (SQL Server, Azure SQL), `mysql`, `oracle`, `sqlite`, `duckdb` (file databases, see below) |
| `host`, `port`, `database` | sql source | Connection. For Oracle `database` is the service name. |
| `username` / `username_secret` | sql source | Plain user name, or the name of a secret holding it |
| `password_secret` | sql source | Key Vault secret name with the password |
| `url_secret` | sql source | Instead of the above: the whole SQLAlchemy URL in one secret |
| `options` | sql source | Extra driver options, added to the connection URL |
| `default_schema` | sql source | Used when a table leaves out `schema` (DuckDB: `main` by default) |
| `path` | sqlite / duckdb source | The database file: relative to ingestion.yaml, or a Unity Catalog volume path (`/Volumes/<catalog>/<schema>/<volume>/<file>`) the job can read. DuckDB files are opened read-only; a volume file is copied to local disk first |
| `base_url`, `headers`, `auth` | rest source | `auth.type`: `bearer` (`token_secret`), `api_key` (`name`, `location`, `key_secret`), `http_basic` (`username`, `password_secret`), `oauth2_client_credentials` (`access_token_url`, `client_id` or `client_id_secret`, `client_secret_secret`, optional `token_request`) |
| `preset` | rest source | A SaaS preset from `bundle/src/ingest/dlt/presets/`: `hubspot`, `salesforce`. Tables then name an `object` and its `fields` |
| `max_table_nesting` | rest source | dlt nesting: 0 = nested objects as JSON columns, 1 (default) = one level of child tables |
| `schema`, `table` | sql table | Source schema/owner and table. `table` may be a pattern (`*`, `?`). Oracle names are usually UPPER case. |
| `resource`, `endpoint` | rest table | Table name, and dlt's [rest_api endpoint](https://dlthub.com/docs/dlt-ecosystem/verified-sources/rest_api/basic) (`path`, `params`, `data_selector`, `paginator`) |
| `load` | table | `full` (replace), `incremental` (cursor + merge on the key; append if there is no key), `append` (cursor, no merge) |
| `cursor` | table | Column that only grows (modified time, rowversion, id). Required for incremental. Case-insensitive. |
| `initial_value` | table | First cursor value. REST: required. SQL: default everything. |
| `cursor_param` | rest table | Query parameter the API takes the last cursor value in. Not needed when the endpoint uses `{incremental.start_value}` itself (Salesforce's SOQL `WHERE`) |
| `cursor_format` | rest table | How the last cursor value is sent back: `iso_z` (`2026-11-20T03:30:00Z`), `date`, `unix_seconds`, `unix_millis`. Default: as the API returned it |
| `flatten` | rest table | Nested objects whose fields become columns, e.g. `[properties]` (HubSpot) |
| `files`, `format`, `read` | file table | Glob under the source, the format (`csv`, `jsonl`, `json`, `parquet`, `xlsx`; default from the extension) and reader options (see below) |
| `schedule` | table / source / defaults | Which job loads the table: a name in `schedules`, `nightly` (built in) or `manual` (on demand only). See [Schedules](#schedules) |
| `primary_key` | table | Only when the catalog has none (views, APIs) |
| `columns.include` / `columns.exclude` | table | Keep or drop columns, by source name (SQL: checked against the catalog). REST: `include: []` keeps only the renamed fields. |
| `columns.rename` | table | `source_name: target_name`, e.g. `navn: name`. REST: dotted paths lift nested fields (`forretningsadresse.kommune: municipality`). `cursor`, `primary_key` and `cursor_param` keep the source names. A SQL table's cursor can't be renamed. |
| `mock` | source | `true` = fake data: tables must start with `mock_` (the default name gets it), every row gets `is_mock = true`, and Unity Catalog gets tag `nova_data=mock` and a "MOCK DATA" table comment |
| `seed` | sqlite / duckdb / filesystem source | `mock_erp` (sqlite): generate the fake ERP database in the job itself. `mock_hr` (duckdb): a fake HR system. `mock_shop` (filesystem): generate a folder of fake web shop files. Needs `mock: true`; no file to ship |
| `runs_on` | source | `databricks` (default): the nova-ingest jobs read it. `local`: only `make ingest-local` reads it, on a machine that can reach the source (see [Local runner](#local-runner-runs_on-local)) |
| `description`, `tags` | source | Table comment and Unity Catalog tags on every table from the source, e.g. `tags: { nova_data: public }` |
| `on_schema_change` | table | `evolve` (default: bronze follows the source, see below) or `freeze` (a new or changed column stops that table, the job fails and emails) |
| `constraints` | table / defaults | `true` (default): informational primary and foreign keys on bronze, from the catalog |
| `foreign_keys` | table | Override the catalog: `[{columns: [..], references: {table: <source table> \| target: <bronze table>, columns: [..]}}]`; `[]` = none |
| `comments`, `description`, `columns.comments` | table / defaults | Copy table/column comments from the catalog (default `true`); `description` and `columns.comments` override them |
| `seed_options` | source | Passed to a mock seed, e.g. `{ version: 2 }` |
| `target.schema`, `target.table`, `target.catalog` | table | Default: `<client catalog>.bronze.<source>_<table>` |

`make ingest-check CLIENT=<client>` checks the file without any cloud access: every
error at once, including a password written in the file by mistake.

## Source types: files, SharePoint and SaaS presets

Every source is a few lines of YAML. None needs code per client.

### Files: `type: filesystem`

```yaml
sources:
  exports:   { type: filesystem, bucket_url: /Volumes/<catalog>/<schema>/<volume>/exports }
  partner:
    type: filesystem
    bucket_url: sftp://sftp.partner.no/outgoing
    sftp: { username: nova, password_secret: partner-sftp-password, host_key: "ssh-ed25519 AAAA..." }
  other:
    type: filesystem
    bucket_url: az://<container>/<folder>
    azure: { account_name: <storage account>, sas_token_secret: other-sas }
tables:
  - { source: partner, resource: orders, files: "orders_*.csv", read: { delimiter: ";" }, load: incremental }
```

| `bucket_url` | Where | Login |
|---|---|---|
| a plain path, `/Volumes/<catalog>/<schema>/<volume>/<folder>` | A Unity Catalog volume. **Use this for the client's own storage**: an external volume over the container, governed by Unity Catalog, no keys. Relative paths are relative to ingestion.yaml (the mock) | the job's own identity |
| `sftp://host[:port]/folder` | A partner's or ERP's SFTP server | `sftp.username` + `password_secret` or `key_secret` (the private key text, in Key Vault). `host_key` pins the server; without it the run prints the key it saw and warns |
| `az://container/folder` (also `abfss://`) | Another storage account | `azure.account_name` + one of `sas_token_secret`, `account_key_secret` or `tenant_id` + `client_id` + `client_secret_secret` |

Each table is a glob (`files`), a `format` and reader options in `read`:

| `read` key | Formats | Meaning |
|---|---|---|
| `delimiter`, `encoding`, `header`, `skip_rows` | csv (header, skip_rows also xlsx) | `;` for Nordic Excel exports; `header: false` for files without one |
| `sheet` | xlsx | Sheet name or number (default the first) |
| `records` | json | Dotted path to the list of records in the document, e.g. `data.items` |
| `types` | csv, xlsx | `infer` (default: numbers and dates as such) or `text` (every value as text; silver casts) |

`load: full` reads every matching file each run (replace). `load: incremental` (or
`append`) reads each new or changed file once: the run keeps `{file path: modified
time}` in dlt's state, in the destination. Rows are appended, or merged on
`primary_key` when you give one (a day's file sent again with corrections). Add
`source_file` to `metadata.columns` to get `_source_file` on every row.

### SharePoint: `type: sharepoint`

```yaml
sources:
  finance:
    type: sharepoint
    site: https://<tenant>.sharepoint.com/sites/Finance
    tenant_id: <tenant id>
    client_id: <app registration id>
    client_secret_secret: sharepoint-client-secret
tables:
  - { source: finance, resource: budget, files: "Shared Documents/Budget/*.xlsx", read: { sheet: Budget } }
```

Reads a document library through Microsoft Graph with the client's own Entra app
registration (client credentials). Give the app the `Sites.Selected` application
permission and grant it read on this one site only, so it can't see the rest of the
tenant **(verify the grant steps)**. `files` is `<library>/<folder>/<glob>`; the glob
matches file names in that folder (not subfolders). Same formats, `read` options and
incremental behaviour as files.

### SaaS presets: `preset: hubspot | salesforce`

A preset is a YAML file in `bundle/src/ingest/dlt/presets/` that fills in a `rest_api`
source: base URL, auth, paging, the endpoint per object and the key. The client gives
only what is theirs:

```yaml
sources:
  crm: { type: rest_api, preset: hubspot, auth: { type: bearer, token_secret: hubspot-token } }
  sf:
    type: rest_api
    preset: salesforce
    instance_url: https://<my-domain>.my.salesforce.com
    auth: { client_id: <consumer key>, client_secret_secret: salesforce-client-secret }
tables:
  - { source: crm, object: contacts, fields: [email, firstname, lastname, lastmodifieddate] }
  - { source: sf, object: Account, fields: [Id, Name, Industry, SystemModstamp], load: incremental }
```

| Preset | Auth | Loads | Notes |
|---|---|---|---|
| `hubspot` | Private app token (`bearer`) | `crm/v3/objects/<object>`, cursor paging, key `id`, `properties` lifted to columns | Full loads only (the list API has no "changed since" filter) |
| `salesforce` | OAuth client credentials (External Client App, read-only integration user) | SOQL `SELECT <fields> FROM <object>`, `nextRecordsUrl` paging, key `Id`, `attributes` dropped | `load: incremental` adds `WHERE SystemModstamp > <last run>` and merges on `Id` |

Both are tested against local mocks only **(verify against a real portal / org)**.
Anything a preset sets can be overridden on the source or table (for example
`base_url`, `columns`, `endpoint.params`). A new SaaS app is a new YAML file in
`presets/` with `settings` (source keys, `null` = required), `source`, `table_keys`,
`table` and optionally `table_incremental`; `${name}` is filled from the source and
table, and dlt's own `{incremental.start_value}` is left for dlt.

Other systems with a REST API (Tripletex, Visma, Fiken, PowerOffice, Shopify …) work
as a plain `rest_api` source today, or as a new preset once one client needs it.

## Schedules

Each table runs in one schedule. Everything is in the built-in `nightly` schedule (03:30
Europe/Oslo, before `nova-nightly` at 04:00) unless you say otherwise, on the table, the
source or in `defaults`:

```yaml
defaults:
  schedule: nightly
schedules:
  hourly:  { every: 1h, days: MON-FRI }           # every: 15m 20m 30m 1h 2h 3h 4h 6h 8h 12h
  morning: { at: "06:15", timezone: Europe/Oslo }  # daily; days: optional
  monthly: { cron: "0 0 5 1 * ?" }                 # Quartz, as Databricks takes it
sources:
  sf: { ..., schedule: hourly }                    # every table from this source
tables:
  - { source: erp, table: Budget, schedule: monthly }
  - { source: erp, table: Scratch, schedule: manual }  # only on demand
```

`make bundle-deploy` (through `make ingest-sync`) renders one Databricks job per
schedule that has tables, `nova-ingest-<name>`, into
`bundle/resources/nova_ingest_schedules.job.yml` (git-ignored; it belongs to the
client's ingestion.yaml). Each is a copy of the on-demand `nova-ingest` job with its own
cron and `schedule` parameter, so it loads only its tables. Schedules are paused in
`dev` and on in `prod`, like every job. Separate jobs can run at the same time; a table
is only ever in one, so they never share state. `make ingest-check` lists the schedules
and the table count for each.

The on-demand `nova-ingest` job has no schedule: `make ingest-run`, `ingest-e2e` and
`ingest-discover` use it, with `ONLY=` and `SCHEDULE=` to pick tables.

Every run starts serverless compute in the client's workspace, billed to the client. An
hourly schedule on working days is about 220 short runs a month; keep frequent schedules
for the few tables that need them. Below every 15 minutes is refused.

## Landing: direct, or via the storage account first

Every table picks how it reaches bronze with `landing` (in `defaults`, on a source, or
on a table):

| `landing` | What happens |
|---|---|
| `direct` (default) | dlt loads bronze on the platform directly (Databricks: through the SQL warehouse). |
| `adls` | dlt writes the batch as Parquet files to the client's own storage account first (the `landing` container, `<landing>/<schema>/<table>/<load_id>.*.parquet`). The files stay as a backup of every load. Then the platform loads bronze from them: on Databricks, Auto Loader (`cloudFiles`, `availableNow`) with a checkpoint next to the files, so each file loads once, and the table's real `load` (full / incremental merge / append) is applied there. |

On Databricks the landing container is a Unity Catalog external volume,
`/Volumes/<catalog>/ops/landing` (stack 20; names in `ingestion.landing_*` in
config.yaml). Replaying a day is re-reading its files. The storage account costs the
client a few kroner a month for small sources.

## Where bronze lives: the client's platform

dlt loads to the platform in `platform.type` (config.yaml), never a fixed one. The
runner asks `bundle/src/ingest/dlt/targets.py` for the destination, how to load the
landing files and how to read bronze back:

| `platform.type` | Direct | Via landing | State |
|---|---|---|---|
| `databricks` | dlt `databricks` destination | Auto Loader from the landing volume | built |
| `snowflake` | dlt `snowflake` destination | `COPY INTO` from an external stage on the same storage account **(verify)** | planned |
| `fabric` | dlt to OneLake / a warehouse **(verify)** | shortcut over the landing files **(verify)** | planned |
| `duckdb` | local DuckDB file | a small stand-in for Auto Loader (`autoload.py`) | the demo and CI |

The landing zone is always the client's own storage account, whatever the platform.
A planned platform stops with a clear message instead of loading somewhere else.
Adding one is one class in `targets.py`; ingestion.yaml does not change.

## Metadata columns on every table

Whatever the source or landing, every table gets audit columns, set once in
ingestion.yaml:

```yaml
metadata:
  prefix: "_"        # "" for none
  case: snake        # snake: _loaded_at   camel: _loadedAt
  columns: [loaded_at, batch_id, source_system, source_object, is_mock, landing_file]
```

| Key | Value |
|---|---|
| `loaded_at` | when the run loaded the row (UTC timestamp) |
| `batch_id` | one id per run, the same on every table it loads (also `ops.ingest_runs.run_id`) |
| `source_system` | the source key, e.g. `erp` |
| `source_object` | `schema.table` in the source, or the REST endpoint |
| `is_mock` | `true` for `mock: true` sources (always added for those) |
| `landing_file` | the Parquet file the row came from (`landing: adls` only) |
| `source_file` | the source file the row came from, relative to the source folder (file and SharePoint tables only) |

`adls` tables need `batch_id` and `loaded_at` (the merge picks the newest row by
them). The checker refuses unknown keys.

## End to end, no hands

```yaml
e2e:
  only: "mock_*"     # globs on table name, source or source.table; default: everything
```

`make ingest-e2e CLIENT=<client>` loads those tables (`nova-ingest` with `mode=e2e`),
then checks every one in bronze: it has rows and every metadata column. Any miss fails
the job. It is also the `ingest` step of `make up` (after `run`, before `genie`), and is
skipped when the client has no ingestion.yaml. A client whose sources the
Databricks job can reach goes from nothing to checked bronze tables with one `make up`.
(Frontstage's Postgres runs on a Mac, so it uses `make ingest-local ... MODE=e2e` instead.)

## Dashboard (local, optional)

A small Streamlit app (`bundle/src/ingest/dlt/dashboard.py`) shows what nova-ingest
did. It has three tabs:

- **Latest status:** the latest status per table, with rows, load, landing, mock flag and error.
- **Run history:** past runs, with rows loaded per run.
- **Table:** one table at a time, showing its columns (metadata columns ticked), its
  rows per `_batch_id` and a 100-row sample. Mock tables carry a "MOCK DATA" banner.

```bash
pip install -r bundle/src/ingest/dlt/requirements-dashboard.txt
make ingest-dashboard-demo                 # over the mocked demo (after make ingest-demo), no cloud
make ingest-dashboard CLIENT=<client>      # over the client's Databricks, with your own login
```

`make ingest-dashboard` only runs when `ingestion.dashboard: true` is set in the client's
config.yaml (default `false`; `frontstage` has it on). The dashboard:

- runs on your machine (localhost) and is hosted nowhere;
- only reads `ops.ingest_runs` and the bronze tables, through the client's SQL warehouse, which auto-stops and is billed to the client;
- does not use dltHub's hosted dashboards (`dlthub serve`/`deploy`, which need a dltHub workspace).

The Databricks connection uses `databricks-sql-connector` with your `az login`
through databricks-sdk **(verify)**. CI renders it headless over the demo data
(`mock/dashboard_smoke.py`).

## Keys, comments and schema changes

Bronze carries what the source system already knows about itself, read from its
own system catalog on every run.

**Primary and foreign keys (`constraints: true`, the default).** The primary key comes
from the catalog, as before. Foreign keys come from it too:

| Source | Where the keys are read |
|---|---|
| SQL Server | `sys.foreign_keys` |
| Postgres / MySQL | `information_schema` |
| Oracle | `ALL_CONSTRAINTS` type R |
| SQLite | `pragma_foreign_key_list` |
| DuckDB | `duckdb_constraints()` type FOREIGN KEY |

They become Unity Catalog constraints on the bronze table:
`PRIMARY KEY` (its columns are set `NOT NULL`) and `FOREIGN KEY … REFERENCES`.

- **Informational, not enforced.** Unity Catalog constraints don't stop duplicates or
  orphan rows. Bronze stays a faithful copy, and silver checks uniqueness and orphans.
  The keys document the model for people, BI tools and Genie, and help the optimizer.
- **Both ends must be in this file.** A foreign key is added only when the table it
  points at is also loaded by the same ingestion.yaml. Otherwise it is logged as
  `skipped`.
- **Overrides.** `primary_key:` and `foreign_keys:` in the YAML override the catalog.
  You need them for REST sources. `foreign_keys: []` turns foreign keys off for a table,
  and `constraints: false` turns all keys off.
- **Existing constraints are left alone.** A run with `ONLY=` never drops a key that
  another table points at.
- **The log.** Every key goes to `ops.ingest_constraints` with its status:
  - `applied`: added in this run;
  - `exists`: already on the table;
  - `skipped`: the referenced table isn't loaded by this file;
  - `failed`: the statement errored (for example, `NOT NULL` on a column that has nulls);
  - `recorded`: logged only, as on DuckDB in the demo.

  `make ingest-e2e` fails on a key that failed.

**Comments (`comments: true`, the default).** Table and column remarks become comments
on the bronze table and its columns, so the data is easier to find and understand:

| Source | Where the remarks are read |
|---|---|
| SQL Server | `MS_Description` extended properties |
| Postgres | `obj_description` / `col_description` |
| Oracle | `ALL_TAB_COMMENTS` / `ALL_COL_COMMENTS` |
| MySQL | `TABLE_COMMENT` / `COLUMN_COMMENT` |
| SQLite | `-- comments` in the CREATE statement |
| DuckDB | `COMMENT ON TABLE / COLUMN` (`duckdb_tables()`, `duckdb_columns()`) |

- **Overrides.** `description:` on a table and `columns.comments: {column: text}` in the
  YAML win over the source's own remarks.
- **Table comment.** It starts with the source's `description`, so mock tables still
  begin with "MOCK DATA".
- **Metadata columns.** These get a fixed comment saying what they are, for example
  `_batch_id`: "The nova-ingest run that loaded this row".
- **The log.** The column comments are also logged in `ops.ingest_columns.comment`.

**Schema changes (`on_schema_change`, default `evolve`).** Source schemas change. With
`evolve`, bronze follows:

| Change in the source | What bronze does |
|---|---|
| New column | Added to bronze. Older rows hold null. |
| Column removed | Stays in bronze; new rows hold null. Nothing is dropped. |
| Type change | Direct loads: dlt keeps the old column and puts values that no longer fit in a new variant column (for example `amount__v_text`), so nothing is lost. Via landing: Auto Loader adds new columns (`addNewColumns`). Every write uses `mergeSchema` / `MERGE WITH SCHEMA EVOLUTION`, and safe widening (int to bigint, wider decimals) changes the column in place (`delta.enableTypeWidening`) **(verify)**. Values Auto Loader can't read land in `_rescued_data`. |
| Comment or key changed | Picked up on the next run. Existing constraints are kept as they are. |

With `freeze`, any new or changed column stops that table's load, so the job fails and
emails. Use it for a table where a silent change would break silver. Every run appends
the column contract to `ops.ingest_columns`, so you can see when and how a source
changed.

The mock ERP has a version 2 (`seed_options: { version: 2 }`) that adds `customer.segment`,
`product.supplier` and `sales_order.discount`. The demo upgrades to it between loads:
customer and sales_order evolve, and product, which is frozen, stops. `docs/examples/ingestion-sources.yaml`
uses version 2.

## English columns, and mock vs real data

Bronze columns should be English even when the source is not. A Norwegian API like
Enhetsregisteret is loaded with `columns.rename` (`navn` → `name`,
`organisasjonsnummer` → `org_number`, nested `forretningsadresse.kommune` →
`municipality`) and `include: []`, so no Norwegian field names reach bronze. The values
stay as the source has them.

Fake data must never be mistaken for real data. A source with `mock: true` gets three
marks: its tables start with `mock_`, every row has `_is_mock = true`, and the Unity
Catalog table carries the tag `nova_data=mock` and a comment starting "MOCK DATA". The
checker refuses a mock table without the prefix. Real public sources are tagged
`nova_data=public` in `docs/examples/ingestion-sources.yaml`, so a query on
`system.information_schema.table_tags` tells them apart.

## Columns from the system catalog

Each dialect has one plain SQL query in `bundle/src/ingest/dlt/catalog_discovery.py`:

| Dialect | Columns | Primary key |
|---|---|---|
| SQL Server / Azure SQL | `sys.objects` (tables + views), `sys.columns`, `sys.types` | `sys.indexes` (`is_primary_key`) + `sys.index_columns` |
| Postgres | `information_schema.columns` | `information_schema.table_constraints` + `key_column_usage` |
| MySQL / MariaDB | `information_schema.columns` | `column_key = 'PRI'` |
| Oracle | `ALL_TAB_COLUMNS` | `ALL_CONSTRAINTS` (type `P`) + `ALL_CONS_COLUMNS` |
| SQLite (mock) | `pragma_table_info` | `pk` |
| DuckDB | `duckdb_columns()` | `duckdb_constraints()` type PRIMARY KEY |

What it is used for:

- **Types in Unity Catalog** come from the source (`numeric(14,2)` lands as `DECIMAL(14,2)`, not a guessed double). Unknown types land as text; silver casts.
- **Primary keys** decide merge vs append, so an incremental load updates rows in place.
- **Checks before loading:** the cursor, key and include/exclude columns must exist.
- **Discovery report:** `make ingest-discover CLIENT=<client>` prints every column, the key and cursor candidates (names such as `modified`, `updated`, `endret`, `oppdatert`), and loads nothing. Use it to fill in `cursor`.
- **Audit:** every run appends the contract to `ops.ingest_columns`, so you can see when a source changed.

The source login only needs read access to the tables it loads: the catalog views
then show them (SQL Server: `SELECT`, e.g. `db_datareader`; Oracle: the tables must be
visible in `ALL_*`). Give it no write rights.

REST and file sources have no catalog: dlt infers columns from the JSON or the file
(CSV and Excel through pandas; `read.types: text` keeps everything as text).

## Secrets

1. `ingestion.enabled: true` in `config.yaml`, then `make apply STACK=10-azure` and
   `make apply STACK=20-databricks`. Stack 10 lets Azure Databricks read the Key Vault
   and lets the admins group write secrets; stack 20 creates the Key Vault-backed secret
   scope (`scope-nova-<client>-<env>-ingest`).
2. The client adds each secret named in the YAML, in the portal (Key Vault > Secrets >
   Generate/Import) or:

   ```bash
   az keyvault secret set --vault-name <key vault> --name erp-sql-password --value '<password>'
   ```

3. The job reads them with `dbutils.secrets.get(<scope>, <name>)`. Values never appear
   in git, in the bundle or in job logs (Databricks redacts them).

Locally (demo, tests) secrets come from environment variables: `erp-sql-password`
becomes `NOVA_SECRET_ERP_SQL_PASSWORD`.

## Run it

```bash
make ingest-check    CLIENT=<client>              # file OK? (no cloud)
make bundle-deploy   CLIENT=<client>              # uploads ingestion.yaml with the job
make ingest-discover CLIENT=<client>              # what the source catalogs say
make ingest-run      CLIENT=<client>              # load now
make ingest-run      CLIENT=<client> ONLY='erp_*' # some tables (globs on name, source or source.table)
make ingest-run      CLIENT=<client> SCHEDULE=hourly  # the tables of one schedule
make ingest-e2e      CLIENT=<client>              # load the e2e tables, then check bronze
```

The scheduled jobs (`nova-ingest-nightly` at 03:30 Oslo by default, plus one per extra
schedule) are paused in `dev` and on in `prod`, like the other jobs. Failures email
`client.alert_emails`.

## How it fails

- One dlt pipeline per target table: a broken table never stops the others; the job
  still ends as failed so someone is told.
- dlt keeps each table's incremental position in the destination (`_dlt_pipeline_state`),
  so serverless runs with no local disk still continue where they stopped.
- `max_concurrent_runs: 1` per job, and each table is in one schedule only: two loads
  never race on the same state. Each schedule has its own ops log pipeline.
- `on_schema_change: freeze` for tables where a silent change would break silver.

## Networking

Serverless compute reaches public endpoints over the internet by default **(verify
egress settings on the client's account)**. Databases on-premises or in a private VNet
need one of: a serverless network connectivity configuration with private endpoints,
or a classic job cluster in a VNet-injected workspace. Neither is in the scaffold yet
(see STATUS.md, production hardening). Allow the workspace's egress IPs in the source
firewall when it is internet-facing. The same goes for SFTP servers. SharePoint
(Microsoft Graph), HubSpot and Salesforce are public endpoints.

## Costs

Serverless job compute for the run, plus the SQL warehouse while dlt loads (auto-stop
applies). `landing: adls` adds the Parquet files in the client's storage account
(cents per GB a month) and skips the warehouse for those tables. Small sources take a few minutes a night.
Each extra schedule adds its own runs (see [Schedules](#schedules)). Everything is billed to the
client's own subscription and shows up under the Databricks budget.

## How it reaches client outputs

This repo is the generator. `make handover CLIENT=<client>` copies the runner
(`bundle/src/ingest/dlt/`), the job, the Terraform for the secret scope and the
client's own `ingestion.yaml` into the client's repo; from then on the client edits
their `ingestion.yaml` there and runs `make bundle-deploy`. The client handover copy
already made for a client does not change by itself: run `make handover` again (to a
new folder) or copy these files across.

## DuckDB files

A DuckDB database file is a source like any other database: `type: sql`, `dialect: duckdb`
and a `path`. Tables, columns, types, primary keys, foreign keys and `COMMENT ON` remarks
come from DuckDB's own catalog (`duckdb_tables()`, `duckdb_columns()`,
`duckdb_constraints()`), so nothing is typed by hand. The SQLAlchemy driver is
`duckdb-engine`; its table reflection doesn't work against DuckDB's catalog, so nova-ingest
hands dlt the table built from its own catalog lookup instead.

The job runs on serverless, so the file must be somewhere the job can read: a Unity
Catalog volume. Copy it there with the Databricks CLI, for example into the landing volume:

```bash
databricks fs cp ~/nova-data/mock_hr.duckdb dbfs:/Volumes/<catalog>/ops/landing/sources/mock_hr.duckdb --overwrite
```

```yaml
sources:
  mock_hr:
    type: sql
    dialect: duckdb
    path: /Volumes/<catalog>/ops/landing/sources/mock_hr.duckdb
    mock: true
tables:
  - { source: mock_hr, table: "*" }     # schema main by default
```

The job copies a volume file to local disk before it opens it (read-only), so DuckDB's
file locks never go through the volume mount (verify on serverless). Keep the data file
out of git (`*.duckdb` is ignored); commit only the YAML. A mock HR database to try it
with: `python bundle/src/ingest/dlt/mock/seed_mock_hr.py ~/nova-data/mock_hr.duckdb`
(or `seed: mock_hr` to generate it in the job).

## Local runner (`runs_on: local`)

The nova-ingest jobs run on serverless in the client's Azure. They can't reach a database
that only exists on a laptop or inside an office network. For those, the same code runs on
a machine that can reach the source and writes bronze directly through the SQL warehouse:

```yaml
sources:
  hr:
    type: sql
    dialect: postgres
    host: 127.0.0.1
    port: 5433
    database: hr
    username: nova
    password_secret: hr-postgres-password   # here: env var NOVA_SECRET_HR_POSTGRES_PASSWORD
    default_schema: hr
    runs_on: local                          # the cloud jobs skip it
```

```bash
make ingest-local CLIENT=<client>                 # every runs_on: local table
make ingest-local CLIENT=<client> MODE=e2e        # load, then check bronze
```

- **What it needs on the machine:** the Python packages in `requirements-local.txt` and
  `dlt[databricks]`, `az login` to the client's tenant, and each secret as an environment
  variable `NOVA_SECRET_<NAME>` (dashes become underscores, upper case). No Key Vault access.
- **What it does:** exactly what the job does (catalog lookup, keys, comments, tags, mock
  marking, run logs in `ops`). SQL that the job runs with Spark goes to the SQL warehouse
  instead (`databricks-sql-connector`, databricks-sdk default auth).
- **Limits:** `landing: direct` only (the landing volume is only reachable from the job),
  and nothing schedules it: run it by hand or from the machine's own scheduler.
- **Production:** a client's on-premises database would get the same runner on a small VM
  or container inside their network, with a service principal instead of `az login`.
  (verify) before a client relies on it.
