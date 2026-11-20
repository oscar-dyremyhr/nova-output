# Other data platforms: Fabric and Snowflake

Nova's promise ("the AI answers from defined numbers, with the user's own access")
doesn't depend on Databricks. The kit is built so the **data platform is one swappable
layer**. Today only Databricks is implemented; Fabric and Snowflake are designed here
and stubbed, so adding them is filling in one stack, not a rewrite.

The client picks the platform in `config.yaml`:

```yaml
platform:
  type: databricks   # databricks (implemented) | fabric (planned) | snowflake (planned)
```

## What stays the same, whatever the platform

| Layer | Where | Notes |
|---|---|---|
| One `config.yaml` per client, defaults, validation | `config/`, `infra/modules/config` | Platform sections (`databricks`, `fabric`, `snowflake`) sit side by side; only the chosen one is used |
| Naming templates (en, nb) and name checks | `infra/modules/naming` | Add keys for the new platform's objects |
| Bootstrap and Terraform state | `bootstrap/` | Unchanged |
| Stack 10: resource group, Key Vault, monitoring, ADLS landing zone, cost controls | `infra/stacks/10-azure` | The Databricks workspace and access connector are skipped unless `platform.type = databricks` |
| Entra groups (admins, users, personas), gateway API + Copilot apps, GitHub OIDC | stack 10 | Every platform signs users in with Entra, so personas carry over |
| Nova gateway (Path B) on Container Apps | `infra/stacks/30-gateway` | Same infrastructure; the gateway uses a different query adapter per platform |
| Golden questions, persona tests, runbook shape, cost profile | `bundle/src/tests/golden`, docs | The questions and expected numbers are platform-neutral |

## What gets swapped

| Concern | Databricks (now) | Microsoft Fabric (planned) | Snowflake (planned) |
|---|---|---|---|
| Stack | `20-databricks` | `20-fabric` | `20-snowflake` |
| Terraform provider | `databricks/databricks` | `microsoft/fabric` + `azurerm_fabric_capacity` | `snowflakedb/snowflake` |
| Compute | Serverless SQL warehouse, auto-stop | Fabric capacity (F SKU), paused when idle | Virtual warehouse, auto-suspend |
| Storage / tables | Unity Catalog catalog on ADLS | Lakehouse / Warehouse in OneLake | Database + schemas (Snowflake storage), ADLS landing via storage integration |
| **Semantic layer** | Unity Catalog **metric views** (YAML) | Power BI **semantic model** (TMDL in Git) | **Semantic views** (`CREATE SEMANTIC VIEW`) **(verify GA features)** |
| Row access | UC row filters on Entra groups | Semantic model **RLS roles** mapped to Entra groups | **Row access policies** on roles mapped from Entra groups |
| Identity sync | Account groups linked to Entra (automatic identity management) | Native Entra (Fabric *is* Entra) | Entra SSO (SAML) + SCIM provisioning, or External OAuth **(verify)** |
| Path A (native AI) | Genie One MCP | Fabric **data agent** / Copilot in Power BI; Fabric/Power BI MCP server **(verify availability)** | **Cortex Analyst**; Snowflake-managed MCP server **(verify availability)** |
| Gateway adapter (Path B) | SQL Statement API, `MEASURE()` on metric views, managed identity as Databricks SP | Power BI `executeQueries` (DAX) or XMLA, managed identity as Fabric service principal **(verify tenant setting)** | SQL API on semantic views, key-pair or External OAuth |
| Data jobs | Databricks Asset Bundle (`bundle/`) | Fabric Git integration: notebooks, pipelines, semantic models **(verify Terraform coverage of item definitions)** | dbt or Snowflake tasks; `schemachange` for DDL |
| Cost controls on the platform | Compute policy, Databricks budget | Capacity pause schedule, capacity metrics alerts | **Resource monitor** (credit quota that suspends) |
| Admin the client must provide | Databricks account admin | **Fabric administrator** (tenant settings can't be set by Terraform **(verify)**) | Snowflake **ACCOUNTADMIN** (or SECURITYADMIN + SYSADMIN) |

## The contract a platform stack must meet

Anything after stack 20 (the gateway, the bundle/jobs, the docs) relies only on these
outputs, so a new platform plugs in by producing them:

| Output | Databricks value | Fabric | Snowflake |
|---|---|---|---|
| `platform` | `databricks` | `fabric` | `snowflake` |
| `query_endpoint` | workspace URL + `warehouse_id` | workspace id + semantic model id | account URL + warehouse name |
| `semantic_container` | `<catalog>.semantic` | workspace / semantic model | `<database>.SEMANTIC` |
| `group_names` | group key → Databricks group | group key → Entra group (same) | group key → Snowflake role |
| `gateway_principal` | gateway managed identity as SP | gateway managed identity as Fabric SP | Snowflake service user for the gateway |
| `native_mcp_url` | Genie One MCP URL | Fabric/Power BI MCP URL (if available) | Snowflake MCP URL (if available) |

Stack 30 maps these to the gateway's environment (`NOVA_PLATFORM`, `NOVA_QUERY_ENDPOINT`, …)
when a second platform is implemented; today it reads the Databricks names directly.

## How to add a platform (checklist)

1. `config/defaults.yaml`: fill in the platform's section (settings with `options:` comments) and add checks in `infra/modules/config/main.tf`.
2. `infra/modules/naming`: add name specs and rules for the platform's objects (capacity, workspace, database, warehouse …).
3. `infra/stacks/20-<platform>/`: providers, modules, outputs from the contract above. Read stack 10's state like `20-databricks` does.
4. Stack 10: skip anything Databricks-specific (already done) and add anything Azure-side the platform needs (e.g. `azurerm_fabric_capacity`, or a private endpoint to Snowflake).
5. Semantic layer as code: one file per metric with synonyms in nb/sv/da/en, mirroring `bundle/src/semantic/metric_views/`.
6. Golden tests: same questions, platform-specific query.
7. Gateway: add the query adapter in the gateway repo; map the contract outputs in stack 30.
8. Docs: a section per platform in ONBOARDING, CLIENT_PREREQUISITES, WHAT_GETS_DEPLOYED, PERMISSIONS, COSTS.

## Mixed estates

A client with Databricks *and* Fabric (common: Databricks for engineering, Power BI for
reporting) keeps `platform.type: databricks` and uses Databricks metric views as the one
definition; Power BI reads them (DirectQuery with `MEASURE()`, or "publish as semantic
model" when it leaves preview **(verify)**). The Nova gateway can also front several
platforms at once; that is a gateway feature, not a second stack 20.

## Recommendation

Build Snowflake second if sales show demand: its semantic views and row access policies
map almost one-to-one onto metric views and row filters. Fabric is a bigger shift (the
semantic layer is a Power BI model, and key tenant settings are manual), so do it when a
Microsoft-only client is in the pipeline.
