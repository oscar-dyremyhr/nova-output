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

## Databricks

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

## Data sources

- [ ] Norges Bank SDMX CSV URL, separator and column names; licence/attribution text.

## Known gaps

- Bundle row-filter example builds group names as `<catalog with - for _>-admins`; with the `nb` template the role is `administratorer`. Pass the real group names to the bundle before using row filters with `nb`.
- `.terraform.lock.hcl` files are not committed yet (created on first `terraform init` on the Mac; commit them then).
- azurerm is pinned to 4.x; 5.x exists. Upgrade after the first successful deploy.
