# Architecture

## In one picture

```
 Client's Entra tenant ─────────────────────────────────────────────────────────────────────
  groups: admins, users, personas         apps: gateway API, Copilot connector, GitHub deploy

 Client's Azure subscription ───────────────────────────────────────────────────────────────
  rg-…-tfstate      Terraform state (bootstrap)
  rg-…              Key Vault · Log Analytics · App Insights · budgets/alerts
                    ADLS Gen2 (landing, catalog) ◀── access connector (managed identity)
                    Azure Databricks workspace (Premium) ──┐
                    [30] Container Apps: Nova gateway ─────┤ managed identity = Databricks SP
  rg-…-managed      owned by Azure Databricks              │
                                                           ▼
 Databricks account + workspace ───────────────────────────────────────────────────────────
  Unity Catalog: catalog nova_<client>_<env>
     bronze → silver → gold → semantic (metric views + row filters) ; ops (test results)
  Serverless SQL warehouse          Genie space          Genie One MCP (system.ai)
  account groups = Entra groups     OAuth app for Claude/ChatGPT

 Assistants ───────────────────────────────────────────────────────────────────────────────
  Claude / ChatGPT ──Path A──▶ Genie One MCP (user signs in to Databricks)
  Claude / ChatGPT / Copilot Studio → Teams ──Path B──▶ Nova gateway (Entra sign-in)
```

## Three stacks, one config

| Stack | Provider(s) | Runs as | Reads |
|---|---|---|---|
| `00-preview` | none (random) | anyone, no cloud | `config.yaml` |
| `10-azure` | azurerm, azuread | subscription Owner + Entra admin | `config.yaml` |
| `20-databricks` | databricks (account + workspace) | Databricks account + workspace admin | `config.yaml`, state of 10 |
| `30-gateway` | azurerm | Contributor on the Nova RG | `config.yaml`, state of 10 and 20 |

Why split: the Databricks provider needs the workspace URL and account to exist before it
can be configured, and the people with Entra rights are often not the people with
Databricks account rights. Each stack can be applied, re-applied and destroyed on its own.

Names are resolved once, in stack 10 (including the random suffix), and passed to 20 and
30 through its state. Settings are read from `config.yaml` by every stack through the
`config` module, so a change to e.g. `warehouse.size` only needs stack 20.

## Modules

| Module | Used by | Does |
|---|---|---|
| `config` | all | Loads `config/defaults.yaml` + naming template + `clients/<c>/config.yaml`; validates every enumerated setting |
| `naming` | 00, 10 | Builds and validates every name |
| `azure-foundation` | 10 | RG, Log Analytics, App Insights, Key Vault |
| `azure-cost-control` | 10 | Action group, budgets, anomaly alert |
| `azure-datalake` | 10 | ADLS Gen2, filesystems, access connector + roles |
| `azure-databricks` | 10 | Workspace, diagnostics |
| `entra-identity` | 10 | Groups, members, app registrations, consent, OIDC |
| `databricks-account` | 20 | Account groups, SPs, workspace assignment, OAuth apps |
| `databricks-unity-catalog` | 20 | Credential, external locations, catalog, schemas, grants |
| `databricks-workspace-config` | 20 | SQL warehouse, permissions, entitlements, timeout, Genie One MCP grant |
| `databricks-cost-control` | 20 | Compute policy, Databricks budget |
| `azure-gateway` | 30 | Registry, Container Apps environment + app |

## Terraform vs. bundle

Terraform owns things that are infrastructure and access: workspace, storage, catalog,
schemas, grants, warehouse, identities. The Databricks Asset Bundle owns things that
change with the data work: jobs, transforms, metric views, row filters, golden tests,
and the dlt ingestion job that loads the tables listed in `clients/<client>/ingestion.yaml`
(docs/INGESTION.md; Terraform only creates its secret scope).
The Genie space is created by a script (`scripts/genie_space.py`) until there is a
Terraform resource or bundle support **(verify)**.

## Identity without secrets

- Unity Catalog → storage: access connector managed identity.
- Gateway → Databricks, Key Vault, registry: user-assigned managed identity registered as a Databricks service principal.
- CI → Azure and Databricks: GitHub OIDC federated credential.
- Users → Databricks (Path A): their own Entra login via the Databricks OAuth app.
- Users → gateway (Path B): Entra tokens for the gateway API; group ids in the token map to row access.

The only secret is the Copilot Studio client secret (Copilot Studio's OAuth needs one);
it lives in Key Vault and rotates on a schedule.

## Request flow (Path A)

1. Claude calls the Genie One MCP endpoint with the user's Databricks OAuth token.
2. Genie maps the question to a metric view measure via its synonyms and writes `SELECT … MEASURE(…)`.
3. The serverless warehouse runs it as the user; Unity Catalog applies row filters.
4. The numbers come from the metric view definition, never from the model.
