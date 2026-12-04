# Unverified assumptions

Everything here is marked **(verify)** in code or docs. It was written from
documentation and memory, not confirmed on a real deploy. Check each on the first
onboarding (Oscar's sandbox), note the result, and remove the mark.

CI already confirms that every stack passes `terraform validate` with the real
azurerm, azuread and databricks providers, and that the config/naming checks accept
the fixtures and reject bad input. That proves syntax and schema, not behaviour.

## Azure / Entra

- [ ] New Azure Databricks workspaces attach to the region's Unity Catalog metastore automatically.
- [ ] `no_public_ip: true` without VNet injection creates a NAT gateway in the managed RG (cost).
- [ ] `databricks_workspace.sku: trial` exists in azurerm and can switch to `premium` in place.
- [ ] Access connector still needs Storage Queue Data Contributor + EventGrid EventSubscription Contributor for file events.
- [ ] azurerm still needs storage shared keys for some calls (`storage.shared_access_key_enabled`).
- [ ] Container Apps environment name limit (60) in the naming rules.
- [ ] Copilot Studio MCP tool: OAuth 2.0 manual settings, labels and redirect URL format.
- [ ] Subscription budgets on brand-new and Free Trial subscriptions: seen `401 Unauthorized` on the first `make budget` (Oscar, 2026-11-18). Confirm whether Pay-As-You-Go upgrade, waiting, or both fix it.
- [ ] Entra members given as a personal/guest email are found by their `#EXT#` UPN (`<email with _>#EXT#@<initial domain>`), and `azuread_user` looks up `#EXT#` UPNs correctly.
- [ ] Microsoft 365 / Copilot Studio trials available for a new Norwegian tenant.
- [ ] Claude plan rules for custom connectors.

## CI/CD (docs/CICD.md)

- [ ] `infra.yml` / `_env.yml` end to end on a real repo: OIDC through the GitHub environments `<code>-<env>` and `-plan`, plan artifact applied in the approved job, bundle deploy with `azure/login` + azure-cli auth.
- [ ] Storage Blob Data Reader on the state resource group is enough for `terraform output` with Entra auth (bundle-only pipeline).
- [ ] `infra_apply: true`: the Graph app roles (Group.ReadWrite.All, Application.ReadWrite.OwnedBy, User.ReadBasic.All) cover stack 10, Role Based Access Control Administrator covers its role assignments, and `databricks_service_principal_role` `account_admin` lets the SP apply stack 20.
- [ ] `databricks/setup-cli@v0.230.0` is a current enough CLI for the bundle.

## Databricks

- [ ] Role-group schema grants (`entra.personas.<key>.schemas`): REFRESH, CREATE VOLUME, READ VOLUME and WRITE VOLUME are accepted at schema level by `databricks_grants` on the first frontstage apply.
- [ ] Automatic identity management is on by default; Terraform-created account groups with `external_id` resolve members from Entra.
- [ ] Workspace admins on an auto-provisioned metastore can create storage credentials, external locations and catalogs (or the admins group must be made metastore admin).
- [ ] Managed MCP servers is a workspace Public Preview that must be switched on (it was off on a new workspace 2026-11-18); can Terraform enable it?
- [ ] Claude connects to the Genie space MCP URL `/api/2.0/mcp/genie/<space-id>` with the Databricks OAuth app (runbook step 12).
- [ ] Genie One MCP: `system.ai.genie_one_mcp` did not exist on a new workspace (2026-11-18), so the grant is off by default. Confirm whether any grant is needed, and the URL `/ai-gateway/mcp-services/system.ai.genie_one_mcp?o=<id>`.
- [ ] Entra group membership reaching Databricks account groups (automatic identity management): on the first deploy the runner was not effectively in the admins group (CREATE EXTERNAL LOCATION denied). `databricks.add_deployer_to_admins` works around it; confirm workspace user id = account user id.
- [ ] Minimum OAuth scopes for Genie One MCP (`all-apis`, `offline_access` used now).
- [ ] ChatGPT Genie plugin redirect URL.
- [ ] `databricks_sql_global_config` `STATEMENT_TIMEOUT` applies to serverless warehouses.
- [ ] `databricks_budget` resource schema on the pinned provider version.
- [ ] Serverless warehouse minimum `auto_stop_mins`.
- [ ] Genie management API (`/api/2.0/genie/spaces`, `serialized_space` shape, permissions path `genie`).
- [ ] Metric view YAML v1.1 fields `display_name`, `synonyms`, `comment`; `MEASURE()` works on `MAX_BY`.
- [ ] Serverless job environment `client: "3"`.
- [ ] Node types in `databricks_cost.node_types` exist in the chosen region.

## Ask → Automate

- [ ] Managed identity as a federated credential on an app registration (issuer `https://login.microsoftonline.com/<tenant>/v2.0`, subject = MI object id) works for on-behalf-of to Azure Databricks.
- [ ] Azure Databricks accepts OBO tokens (`2ff814a6-…/user_impersonation`) for SQL and Jobs APIs.
- [ ] Jobs can `run_as` a user on serverless and keep custom tags for budget filtering.
- [ ] `databricks_budget` filter on tags. `access` and `lakeflow` system schemas were on by default in a new workspace (2026-11-18); confirm this holds for all new workspaces.
- [ ] Privilege names `CREATE MATERIALIZED VIEW` and `REFRESH` on schemas.
- [ ] `DESCRIBE DETAIL` on metric views / views (freshness test falls back to "skipped").
- [ ] `spark.sql(..., args=...)` named parameters on serverless.

## Ingestion (dlt)

- [x] Creating a Key Vault-backed secret scope from Terraform works with `az login` as a person (it fails for service principals), and Key Vault Secrets User for the AzureDatabricks app is enough on an RBAC vault. Confirmed 2026-11-20 on oscar-sbx.
- [ ] `dbutils` from `databricks.sdk.runtime` reads the scope in a serverless `spark_python_task`.
- [ ] dlt's Databricks destination picks up the job's own identity (databricks-sdk default auth) on serverless, loads through the warehouse `http_path`, and creates its staging volume in the target schema (needs CREATE VOLUME there; the admins group owns the schemas).
- [x] Sibling modules (`catalog_discovery.py`, `ingest_config.py`) import next to `run.py` on serverless, and `${workspace.file_path}` files (the copied `ingestion.yaml`) are readable as files. Confirmed 2026-11-20 on oscar-sbx. Needs `--files ${workspace.file_path}`: serverless runs the file without `__file__`.
- [x] `sync.include` uploads the git-ignored `src/ingest/dlt/tables/ingestion.yaml`. Confirmed 2026-11-20 on oscar-sbx.
- [x] `databricks bundle run … --params mode=discover,only=` passes job parameters (and an empty `only`). Confirmed with `mode=e2e,only=` on oscar-sbx, 2026-11-20.
- [ ] Serverless egress reaches `data.brreg.no:443` and `hh-pgsql-public.ebi.ac.uk:5432` with no egress rules.
- [ ] Catalog queries for SQL Server, MySQL and Oracle against real servers (Postgres and SQLite are tested in CI).
- [ ] `pymssql` and `oracledb` (thin) install and connect on serverless environment 3.
- [ ] Enhetsregisteret: `fraRegistreringsdatoEnhetsregisteret`, `kommunenummer`, page limits (size × page ≤ 10 000), NLOD licence text.
- [ ] Table comments and tags from `databricks_adapter` (`nova_data=mock|public`) land on Unity Catalog tables.
- [x] The seeded mock ERP (`seed: mock_erp`, SQLite in a temp folder) works on serverless. Confirmed 2026-11-20 on oscar-sbx.
- [ ] Enhetsregisteret field names in the `rename` list (`hjemmeside`, `forretningsadresse.poststed`, …) match the live API.
- [ ] RNAcentral public Postgres: table names `rnacen.rnc_database`, `rnacen.rnc_release`, cursor `id`.
- [x] Landing: the external volume `ops.landing` over `abfss://landing@…/dlt` is created by stack 20 (needs the storage credential/external location from the Unity Catalog module to cover the landing container). Confirmed 2026-11-20 on oscar-sbx.
- [x] Landing: dlt's filesystem destination writes Parquet to `/Volumes/<catalog>/ops/landing` from a serverless `spark_python_task` (FUSE writes). Confirmed 2026-11-20 on oscar-sbx.
- [x] Landing: Auto Loader on serverless (`availableNow`, schema location + checkpoint on the volume, `_metadata.file_path`, `foreachBatch` overwrite for `replace`). Confirmed 2026-11-20 on oscar-sbx. The row count must be read from the table: `foreachBatch` runs in its own process, so a closure counter stays 0.
- [ ] Landing: `merge` and `append` dispositions through Auto Loader on serverless, and the one retry after `addNewColumns` (oscar-sbx only exercised `replace`).
- [ ] Landing: `MERGE WITH SCHEMA EVOLUTION` from a temp view inside `foreachBatch` on serverless (the session-wide `spark.databricks.delta.schema.autoMerge.enabled` is refused there; seen 2026-11-20 on oscar-sbx).
- [ ] The Databricks runtime's own `dlt` module (Lakeflow Declarative Pipelines) logs "Unexpected internal error when monkey patching dlt module" at startup next to dltHub's `dlt`; the run went on (oscar-sbx, 2026-11-20). Watch for real clashes.
- [x] Unity Catalog: `ALTER COLUMN … SET NOT NULL`, `ADD CONSTRAINT … PRIMARY KEY` and `FOREIGN KEY … REFERENCES` from the job identity on bronze tables, and `information_schema.table_constraints` lists them. Confirmed 2026-11-20 on oscar-sbx.
- [x] Unity Catalog: `COMMENT ON TABLE` and `ALTER TABLE … ALTER COLUMN … COMMENT` from the job identity. Confirmed 2026-11-20 on oscar-sbx.
- [x] Auto Loader `replace` with `mode("overwrite")` + `mergeSchema` keeps the table's constraints and comments, and adds new columns. Confirmed 2026-11-20 on oscar-sbx.
- [x] Auto Loader's one retry after `addNewColumns`: oscar-sbx version 2 added three columns, confirmed 2026-11-20.
- [ ] `delta.enableTypeWidening` on serverless actually widens a column in place (the property is set without error; no type change tested yet).
- [ ] Foreign key and comment queries for SQL Server (`sys.foreign_keys`, `MS_Description`), MySQL and Oracle against real servers (Postgres and SQLite are tested in CI).
- [ ] Serverless marks a `spark_python_task` failed on `SystemExit(0)`; run.py now exits only on failure (seen 2026-11-20).
- [ ] Landing: `COMMENT ON TABLE` and `ALTER TABLE … SET TAGS` from the job identity on tables Auto Loader created.
- [ ] Metadata columns: `case: camel` (`SCHEMA__NAMING=sql_cs_v1`) on Databricks, which treats column names case-insensitively.
- [x] `make ingest-dashboard`: `databricks-sql-connector` with `credentials_provider=lambda: Config(host).authenticate` works with a person's `az login` on macOS, and reading `information_schema.columns` through the warehouse. Confirmed 2026-11-20 on oscar-sbx.
- [x] `make ingest-e2e` / the `ingest` step of `make up` on oscar-sbx: the three mock ERP tables arrive in bronze with every metadata column. Confirmed 2026-11-20 on oscar-sbx.

### More source types and schedules (tested against local mocks only)

- [ ] Bundle: `databricks bundle validate` / deploy with the generated `resources/nova_ingest_schedules.job.yml` (one job per schedule, copied from `nova_ingest.job.yml`); Quartz expressions from `every` / `at` / `days` (e.g. `0 0 * ? * MON-FRI`) are accepted.
- [ ] Two scheduled jobs running at the same time: separate ops pipelines (`nova_ingest_ops_<catalog>_<schedule>`) appending to `ops.ingest_runs` without conflicts, including the first run that creates the table.
- [ ] Serverless environment: `dlt[...,az,sftp]` and `openpyxl` install; pandas is there already.
- [ ] `seed: mock_shop` on serverless (temp folder, openpyxl) for oscar-sbx; `mock_shop_*` tables pass `make ingest-e2e`.
- [ ] Filesystem over a Unity Catalog volume path (`/Volumes/...`) from serverless, reading with fsspec's local file system (FUSE reads), and modification times from it.
- [ ] SFTP from serverless to a real server: egress, password and key login, `host_key` check, modification times.
- [ ] `az://` with a SAS token / account key / service principal through adlfs; DefaultAzureCredential when none is given.
- [ ] SharePoint: an Entra app with `Sites.Selected` granted read on one site (the grant steps), the site lookup `/sites/<host>:/sites/<path>`, the library match on name or URL (`Shared Documents` vs `Documents`), `@odata.nextLink` paging and `@microsoft.graph.downloadUrl`.
- [ ] HubSpot preset against a real portal: `properties` as a comma list, cursor paging on `paging.next.after`, private app scopes.
- [ ] Salesforce preset against a real org: client credentials token from `<instance>/services/oauth2/token`, the SOQL datetime from `cursor_format: iso_z`, `nextRecordsUrl` paging relative to the instance, API version 62.0.
- [ ] dlt's `oauth2_client_credentials` auth refreshes the token on long loads (Salesforce sends no `expires_in`; dlt then assumes one hour).
- [x] DuckDB sources on serverless: `duckdb` + `duckdb-engine` install in the job environment, the job reads a `.duckdb` file from a Unity Catalog volume (copied to local disk first), and the file written by DuckDB 1.5.6 reads there. Confirmed 2026-11-20 on oscar-sbx (mock_hr, 6 tables, 6 PKs + 8 FKs applied).
- [x] Local runner (`make ingest-local`, `runs_on: local`): dlt's Databricks destination and the SQL warehouse with az login from a Mac. Confirmed 2026-11-20 on oscar-sbx (local Postgres, mock_hr_pg).
- [ ] Local runner with a service principal on a client's VM inside their network.

## Silver (dbt)

- [ ] `dbt_task` on serverless with an environment that installs `dbt-databricks` (`bundle/resources/nova_silver.job.yml`), `source: WORKSPACE` with `project_directory` under `${workspace.file_path}`, and `sync.include` uploading the git-ignored `src/silver/transforms/**`.
- [ ] The generated dbt profile uses the project's `profile: nova` name, the task's `warehouse_id`, `catalog` and `schema`, and the job identity.
- [ ] `dbt build` on an empty project (no models) ends green on Databricks (it does on DuckDB).
- [ ] dbt-databricks: `persist_docs` writes table and column comments, `databricks_tags` sets `nova_data=mock` on silver tables, YAML snapshots with `hard_deletes: invalidate`.
- [ ] `make scaffold` on Databricks: `information_schema.columns.full_data_type` and `.comment`, `ops.ingest_constraints` / `ops.ingest_runs` through `databricks-sql-connector` with a person's login (same path as the dashboard).
- [ ] Bronze tables loaded through landing + Auto Loader carry the same column set the draft expects (the oscar-sbx draft was made from the local mock run).
- [ ] dbt profile `auth_type: oauth` for local runs from a Mac (`profiles/profiles.yml`).
- [ ] The generated SQL on Snowflake and Fabric when those platforms come (`row_number()` in a CTE is portable; Fabric T-SQL not tried).

## Onboarding app (`make onboard`)

- [ ] Runs on Oscar's Mac with the ingestion venv (`make onboard PYTHON=~/.venvs/nova-ingest/bin/python`).
- [ ] A real PR: branch push over SSH and the prefilled link (no gh there), or gh / GITHUB_TOKEN.
- [ ] Deploy mode against a real tenant: `bootstrap` (az login opens the browser), `budget` with `yes` piped in, `make up STEPS=<step> YES=1` per step.
- [ ] Stop kills terraform cleanly (process group SIGTERM) and leaves no state lock.

## Data sources

- [ ] Norges Bank SDMX CSV URL, separator and column names; licence/attribution text.

## Known gaps

- Bundle row-filter example builds group names as `<catalog with - for _>-admins`; with the `nb` template the role is `administratorer`. Pass the real group names to the bundle before using row filters with `nb`.
- `.terraform.lock.hcl` files are not committed yet (created on first `terraform init` on the Mac; commit them then).
- azurerm is pinned to 4.x; 5.x exists. Upgrade after the first successful deploy.
