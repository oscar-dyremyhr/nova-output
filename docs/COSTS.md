# Costs and cost controls

All cost settings are in `config.yaml`. The defaults are the **sandbox profile**: small,
auto-stopping, alerts on. Detailed price research for the sandbox is in the project
file `ai-reporting/nova-azure-sandbox-costs.md`.

## What costs money

| Item | Sandbox behaviour | Main setting |
|---|---|---|
| Serverless SQL warehouse (DBUs) | Runs only while answering; stops after 5 idle minutes | `warehouse.size`, `warehouse.auto_stop_mins` |
| Serverless jobs (DBUs) | Nightly, a few minutes; paused in `dev` target | bundle schedule, `make park` |
| `nova-ingest` (dlt, optional) | Serverless job + the SQL warehouse while loading; a few minutes a night for small sources, more for big full reloads (use incremental). Every extra schedule is its own job: hourly on working days is ~220 short runs a month | `clients/<client>/ingestion.yaml` (`load`, `schedules`, `schedule:`) |
| Databricks classic clusters | None by default; the compute policy limits any you create | `databricks_cost.*` |
| Storage (ADLS) | Small; LRS | `storage.replication`, `storage.access_tier` |
| Log Analytics | Small; capped at 1 GB/day, 30 days retention | `log_analytics.*`, `databricks_workspace.diagnostic_log_categories` |
| Container Apps (gateway) | Scales to zero | `gateway.min_replicas` |
| Container registry | Basic tier, fixed monthly fee | `gateway.registry_sku` |
| Key Vault, identities, Entra objects | Near zero | — |
| NAT gateway in the Databricks managed RG | Avoided in sbx (`no_public_ip: false`) **(verify it is created when true)** | `databricks_workspace.no_public_ip` |
| Genie One | Free until 31 Jan 2027; queries still use the warehouse | — |

Rough sandbox total: a few hundred to about a thousand NOK per month while actively
testing, near the fixed fees (registry, storage) when idle. **(estimate; check the Azure
pricing calculator and the sandbox cost doc)**

## Cost controls (`cost.enabled: true`)

| Control | Where | What it does |
|---|---|---|
| Resource group budget | Azure | Emails at `cost.actual_thresholds` % (default 50/80/100) and when the forecast passes `cost.forecast_threshold` % |
| Subscription budget | Azure | Same, for the whole subscription (includes the Databricks managed RG) |
| Cost anomaly alert | Azure | Daily email when spend jumps unexpectedly |
| Action group | Azure | One email list, reused by the alerts |
| Databricks budget | Databricks account | Email when this workspace passes `databricks_cost.budget_usd` (USD list price) |
| Compute policy | Databricks | Max workers, max DBU/hour, forced auto-termination, spot with fallback, Nova tag |
| Warehouse auto-stop + statement timeout | Databricks | Stops idle compute; kills runaway queries |
| Log Analytics daily cap | Azure | Stops ingestion for the day at the cap |

Budgets **alert**; they don't stop spending. The hard limits are the small sizes,
auto-stop, auto-termination and the compute policy. `make budget` applies the alerts
before anything else, so they exist before the first cost.

DBU charges reach Azure billing with up to ~24 h delay.

## Ask → Automate (add-on)

Refresh jobs run in the client's workspace on serverless or the single-node automate
policy, tagged `nova_automate=true`. Guardrails: `automate.budget_usd` (Databricks budget on
that tag), `max_schedules_per_user`, `max_objects_per_user`, `job_timeout_seconds`, one
concurrent run per object. A weekly refresh of a small view costs cents per run.
**(estimate)**

## Profiles

Change these lines in `config.yaml` to move from sandbox to production:

| Setting | Sandbox (default) | Production |
|---|---|---|
| `client.environment` | `sbx` | `prd` |
| `databricks_workspace.sku` | `premium` (or `trial` for 14 days) | `premium` |
| `storage.replication` | `LRS` | `ZRS` or `GZRS` |
| `key_vault.purge_protection` | `false` | `true` |
| `log_analytics.retention_days` / `daily_quota_gb` | `30` / `1` | `90+` / `-1` |
| `application_insights.retention_days` | `30` | `90` |
| `databricks_workspace.diagnostic_log_categories` | `[accounts, unityCatalog]` | add `databrickssql`, `jobs`, `clusters` |
| `warehouse.auto_stop_mins` | `5` | `10`-`20` |
| `warehouse.max_clusters` | `1` | `2`+ for many users |
| `gateway.min_replicas` | `0` | `1` (no cold start) |
| `cost.*` | low amounts | the client's real budget |

## Pausing and tearing down

- `make park CLIENT=…`: removes the gateway and pauses job schedules. Data and setup stay.
- `make destroy CLIENT=… STACK=30-gateway`, then `20-databricks`, then `10-azure`: removes everything except the state resource group. With `key_vault.purge_protection: false` the vault is purged, so the name can be reused.
