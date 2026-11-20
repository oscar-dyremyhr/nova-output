# What gets deployed

Every resource Nova creates in a client's tenant, which stack creates it, and which
`config.yaml` section controls it. Names follow the client's naming template; the
examples use the English template for client `oscar`, environment `sbx`
(`make preview` prints the real names for any client).

## Bootstrap (`bootstrap/bootstrap.sh`, Azure CLI)

| What | Example name | Config | Notes |
|---|---|---|---|
| Resource providers registered | Microsoft.Databricks, .Storage, .KeyVault, .App, .ContainerRegistry, .OperationalInsights, .Insights, .ManagedIdentity, .EventGrid, .Consumption, .CostManagement | — | One-time per subscription |
| Resource group for Terraform state | `rg-nova-oscar-sbx-tfstate` | `state.resource_group_name` | Outside Terraform, so `destroy` never deletes state |
| Storage account + container `tfstate` | `sttfoscarsbx<random>` | `state.*` | Entra auth only (shared keys off), versioning + soft delete |
| Role: Storage Blob Data Owner on it | for the person running bootstrap | — | So Terraform can read/write state with Entra auth |

## Stack 10-azure (azurerm + azuread)

### Azure

| Resource | Example name | Config section | Purpose |
|---|---|---|---|
| Resource group | `rg-nova-oscar-sbx` | naming | Everything Nova, one place |
| Log Analytics workspace | `log-nova-oscar-sbx` | `log_analytics` | Workspace audit logs, gateway logs. Daily cap in sbx. |
| Application Insights | `appi-nova-oscar-sbx` | `application_insights` | Gateway telemetry and audit lines |
| Key Vault (RBAC) | `kv-oscar-sbx-<rand>` | `key_vault` | Copilot client secret, later ERP API keys |
| Role: Key Vault Secrets Officer | for the deployer | — | Lets Terraform write the secret |
| ADLS Gen2 storage account | `stnovaoscarsbx<rand>` | `storage` | Raw files (`landing`) and Unity Catalog managed tables (`catalog`) |
| Filesystems | `landing`, `catalog` | `storage.containers` | |
| Databricks Access Connector (managed identity) | `dbac-nova-oscar-sbx` | — | Unity Catalog reaches storage without keys |
| Roles for the connector | Storage Blob Data Contributor, Storage Queue Data Contributor (on the lake), EventGrid EventSubscription Contributor (on the RG) | — | Read/write + file events **(verify file events still need the last two)** |
| Azure Databricks workspace | `dbw-nova-oscar-sbx` | `databricks_workspace` | Premium (or trial). Public endpoints in sbx. |
| Databricks managed resource group | `rg-nova-oscar-sbx-managed` | naming | Created and owned by Azure Databricks (classic compute, managed storage) |
| Diagnostic setting on the workspace | `to-log-analytics` | `databricks_workspace.diagnostic_*` | Selected log categories only |
| User-assigned managed identity | `id-nova-oscar-sbx-gateway` | `gateway_identity.enabled` | The gateway's identity in Azure and Databricks |
| Role: Key Vault Secrets User | for the gateway identity | — | Read secrets at runtime |
| Role: Contributor on the Nova RG | for the GitHub deploy app | `entra.github_deploy.repository` | Only if CI is enabled |
| Key Vault secret `copilot-client-secret` | | `entra.copilot_client` | Value of the Copilot client secret |

### Cost controls (optional, `cost.enabled`)

| Resource | Example name | Purpose |
|---|---|---|
| Action group (email) | `ag-nova-oscar-sbx-cost` | Who gets cost emails |
| Budget on the Nova resource group | `budget-nova-oscar-sbx` | Emails at 50/80/100 % actual + 100 % forecast |
| Budget on the subscription | `budget-nova-oscar-sbx-subscription` | Catches the Databricks managed RG and anything else (`cost.subscription_budget`, 0 = off) |
| Cost anomaly alert | `anomaly-nova-oscar-sbx` | Daily email when spend jumps (`cost.anomaly_alert`) |

### Entra ID

| Object | Example name | Config | Purpose |
|---|---|---|---|
| Security group: admins | `nova-oscar-sbx-admins` | naming roles | Workspace admins, catalog owners |
| Security group: users | `nova-oscar-sbx-users` | naming roles | May ask Nova questions |
| Security group per persona | `nova-oscar-sbx-cfo` | `entra.personas` | Row filters use these |
| Group memberships | | `entra.group_members` | Initial members only; manage later in Entra |
| App registration + service principal: gateway API | `app-nova-oscar-sbx-gateway` | `entra.gateway_api` | OAuth resource for Path B. Exposes scope `Metrics.Read`, puts group ids in tokens, only the users group may get a token. |
| App registration + SP: Copilot connector | `app-nova-oscar-sbx-copilot` | `entra.copilot_client` | Copilot Studio signs users in with it. Secret rotates every 6 months. |
| Admin consent | Copilot app → gateway API (`Metrics.Read`), → Graph (`User.Read`, `openid`, `offline_access`) | `entra.grant_admin_consent` | So users are not prompted one by one |
| App registration + SP: GitHub deploy | `app-nova-oscar-sbx-deploy` | `entra.github_deploy` | OIDC federated credentials for main branch, PRs and the client's GitHub environment. No secret. |

## Stack 20-databricks (databricks provider: account + workspace)

### Databricks account (accounts.azuredatabricks.net)

| Object | Example name | Config | Purpose |
|---|---|---|---|
| Account groups linked to the Entra groups (external id) | same as Entra | — | Membership resolved from Entra **(verify with automatic identity management)** |
| Runner in admins group | whoever runs stack 20 (you or the CI service principal) | `databricks.add_deployer_to_admins` | Unity Catalog objects are owned by the admins group; Entra membership did not reach Databricks in time on the first deploy |
| Workspace assignment | admins → ADMIN, others → USER | `databricks.workspace_admin_groups` | |
| Service principal: gateway | `sp-nova-oscar-sbx-gateway` | `gateway_identity.enabled` | = the gateway's managed identity. No Databricks secret. |
| Service principal: deploy | `sp-nova-oscar-sbx-deploy` | `entra.github_deploy.repository` | = the GitHub OIDC app. Workspace admin. |
| OAuth app connection (public client, PKCE) | `oauth-nova-oscar-sbx-claude` | `oauth.clients` | Claude custom connector for Genie One MCP. Add `chatgpt` when needed. |
| Databricks budget alert (optional) | `budget-nova-oscar-sbx` | `databricks_cost.budget_usd` | USD list price, this workspace |

### Workspace and Unity Catalog

| Object | Example name | Config | Purpose |
|---|---|---|---|
| Storage credential | `sc-nova-oscar-sbx-lake` | — | Uses the access connector |
| External locations | `el-nova-oscar-sbx-landing`, `el-nova-oscar-sbx-catalog` | `storage.containers` | |
| Catalog | `nova_oscar_sbx` | `unity_catalog` | Managed storage in the `catalog` container |
| Schemas | `bronze`, `silver`, `gold`, `semantic`, `ops` | `unity_catalog.schemas` | Only `semantic` is readable by consumers |
| Grants | admins + deploy SP: ALL PRIVILEGES on catalog, credential, locations. Users, personas, gateway SP: USE CATALOG + `USE SCHEMA, SELECT, EXECUTE` on `semantic` | `unity_catalog.reader_privileges` | Authoritative: replaces hand-made grants |
| Serverless SQL warehouse | `wh-nova-oscar-sbx` | `warehouse` | 2X-Small, auto-stop 5 min in sbx |
| Warehouse permissions | admins CAN_MANAGE, users/personas/SPs CAN_USE | — | |
| SQL entitlements for the SPs | Databricks SQL access + workspace access | — | |
| SQL statement timeout (workspace-wide) | 300 s | `warehouse.statement_timeout_seconds` | **(verify)** |
| Genie One MCP grant (off by default) | EXECUTE on `system.ai.genie_one_mcp` for users + personas | `genie_one_mcp.enabled` | Path A. The object did not exist on a new workspace (2026-11-18) **(verify whether a grant is needed)** |
| Compute policy (optional) | `policy-nova-oscar-sbx-small` | `databricks_cost` | Max workers, forced auto-termination, tags |

## Databricks Asset Bundle (`bundle/`, `make bundle-deploy`)

| Object | Purpose |
|---|---|
| Job `nova-nightly` | 04:00 Oslo: ingest Norges Bank FX → `bronze`, build `silver`/`gold`, deploy metric views, run golden tests. Paused in `dev`. |
| Job `nova-semantic-deploy` | On demand / CI: deploy metric views + row filters, run golden tests |
| Tables | `bronze.norges_bank_fx_raw`, `silver.fx_rates`, `gold.fx_daily`, `ops.golden_test_results` |
| Metric view | `semantic.valutakurs` (nb/sv/en synonyms) |
| Row-filter functions | From `bundle/src/semantic/row_filters/*.sql` (example kept disabled) |
| Genie space (script) | "Nova: tall og nøkkeltall", users group CAN_RUN **(verify API)** |

## Ask → Automate add-on (optional, `automate.enabled`)

Details and safeguards: [AUTOMATE.md](AUTOMATE.md).

| Object | Stack | Example name | Purpose |
|---|---|---|---|
| Catalog for everything MCP actions create | 20 | `nova_oscar_sbx_workspace` | Separate from the source-of-truth catalog |
| Schemas `shared` (+ `automate.team_schemas`), `_nova` | 20 | | Saved objects; bookkeeping |
| Grants | 20 | | Writers create/modify only here; SELECT-only on `gold`, `semantic` |
| Cluster policy | 20 | `policy-nova-oscar-sbx-automate` | Single node, auto-terminate, `nova_automate=true` tag |
| Databricks budget | 20 | `budget-nova-oscar-sbx-automate` | Alert on automate job spend |
| System schemas `access`, `lakeflow` | 20 | | Audit and job history **(verify)** |
| Gateway API: delegated `user_impersonation` on Azure Databricks + admin consent + managed-identity federated credential | 10 | | Writes run as the signed-in user |
| Job `nova-automate-setup`, tables `_nova.objects`, `_nova.actions`, `_nova.test_results` | bundle | | Bookkeeping and audit |
| Refresh runner `src/automate/refresh.py` + job template | bundle | | Build → test → publish, fail closed |

## Stack 30-gateway (optional, Path B)

| Resource | Example name | Config | Purpose |
|---|---|---|---|
| Container registry | `crnovaoscarsbx<rand>` | `gateway.registry_sku` | Gateway images. Admin user off. |
| Role: AcrPull | for the gateway identity | — | Pull without passwords |
| Container Apps environment | `cae-nova-oscar-sbx` | — | Logs to Log Analytics |
| Container app | `ca-nova-oscar-sbx-gateway` | `gateway` | HTTPS ingress, scale to zero, placeholder image until the gateway exists |

Environment variables passed to the gateway (its contract): `NOVA_MODE`, `NOVA_CLIENT`,
`DATABRICKS_HOST`, `DATABRICKS_WAREHOUSE_ID`, `DATABRICKS_CATALOG`, `DATABRICKS_SCHEMA`,
`DATABRICKS_AUTH=azure-managed-identity`, `ENTRA_TENANT_ID`, `ENTRA_AUDIENCE`,
`ENTRA_SCOPE`, `KEY_VAULT_NAME`, `NOVA_GROUP_MAP` (Entra group id → group key),
`AZURE_CLIENT_ID`, `APPLICATIONINSIGHTS_CONNECTION_STRING`, plus `gateway.environment`.

## Not deployed (manual or later)

| What | Why / where |
|---|---|
| The tenant, subscription, users | Client ([CLIENT_PREREQUISITES.md](CLIENT_PREREQUISITES.md)) |
| Databricks account activation, metastore checks | Runbook step 8 |
| Claude / ChatGPT connectors, Copilot Studio agent, Teams publishing | Runbook steps 12, 14, 15 (client's SaaS admin consoles) |
| Nova gateway application | Separate repo, not built yet |

## Production hardening (not in the scaffold yet)

- VNet-injected workspace with private link (front-end and back-end), secure cluster connectivity.
- Private endpoints for storage, Key Vault and the registry; `public_network_access: false`.
- `storage.replication: ZRS` or `GZRS`, `key_vault.purge_protection: true`, longer log retention.
- Gateway behind Front Door/WAF or with IP restrictions, `gateway.min_replicas: 1`.
- Separate deploy identity per environment; remove Owner/Global Admin from the person who onboarded.
- Unity Catalog system tables + alerts for cost and audit.
