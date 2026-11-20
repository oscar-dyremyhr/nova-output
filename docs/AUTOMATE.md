# Ask → Automate (optional add-on)

Nova's default is read-only: the assistant asks, the platform answers. **Ask → Automate**
lets a permitted user turn an answer into something that lasts:

> "Save this as a view and refresh it every Monday."
> "Keep a weekly snapshot of margin per store for the board pack."
> "Make this a proper pipeline." (opens a pull request for an engineer to review)

It is off by default, billed as an add-on, and switched on per client in `config.yaml`
(`automate.enabled`). It needs `platform.type: databricks` and the Nova gateway
(Path B). Path A (Genie One MCP) stays read-only.

## The safeguard: a separate catalog

```
 nova_<client>_<env>                      nova_<client>_<env>_workspace   (automate catalog)
 ├─ bronze / silver   no access           ├─ shared, <team>     saved views + snapshots
 ├─ gold      ──SELECT only──┐            ├─ usr_<name>         personal, created on first use
 └─ semantic  ──SELECT only──┼──────────▶ └─ _nova              objects · actions (audit) · test_results
                             │  MCP actions read here, write only there
```

| Rule | How it is enforced |
|---|---|
| MCP actions write **only** to the automate catalog | Writers get CREATE/MODIFY grants in that catalog and nowhere else (Unity Catalog, Terraform-managed, authoritative) |
| Gold and semantic stay the source of truth | Writers get `USE SCHEMA, SELECT` on `automate.source_schemas`, never MODIFY |
| Writes run **as the signed-in user** | `automate.run_as: user`: the gateway swaps the user's Entra token for a Databricks token (on-behalf-of), so Unity Catalog checks *their* grants. `service_principal` exists for clients who prefer one controlled identity. |
| Only some people can write | `automate.allowed_groups` (default: admins). Everyone else keeps read-only tools. |
| Anything beyond a view needs a "yes" | `automate.confirm_actions`: the gateway asks the user to confirm in the chat and logs the answer |
| Nothing unchecked is published | Every object is built into a staging table, tested, and only then published. A failed test keeps the previous version and alerts (`automate.tests.fail_closed`, cannot be turned off) |
| Costs stay bounded | Single-node cluster policy for automate jobs, tagged `nova_automate=true`; a separate Databricks budget; per-user limits on schedules and objects |
| Everything is traceable | `_nova.actions` (who, which tool, confirmed, outcome) + Unity Catalog audit and job history in system tables |

## Tools the gateway adds

| Tool | Does | Confirmation | Output |
|---|---|---|---|
| `save_as_view` | `CREATE VIEW` in the user's personal or a team schema from the query behind the last answer | No (default) | View + row in `_nova.objects` |
| `save_as_table` | Snapshot (`CREATE TABLE AS SELECT`) | Yes | Table |
| `schedule_refresh` | Creates a Databricks job from `bundle/src/automate/job_template.json` that runs the refresh runner on a schedule (default weekly, Monday 06:00 Oslo); runs as the user | Yes | Job, tagged and limited by the automate policy |
| `create_pipeline` | Generates a bundle/Lakeflow pipeline from the object and opens a **pull request** in `automate.pipeline_repository` for an engineer to review. Nothing runs until it is merged and deployed. | Yes | PR link |
| `list_my_objects`, `delete_object` | Housekeeping | Delete: yes | — |

The gateway itself lives in a separate repo (not built yet). This repo deploys what it
needs: the catalog, grants, identity, policy, budget, tables, runner and job template.

## Tests on every object (fail closed)

`bundle/src/automate/refresh.py` runs before the first publish and on every refresh:

| Test | Passes when | Setting |
|---|---|---|
| Guard | Target is in the automate catalog (not `_nova`); SQL is one read-only `SELECT`/`WITH`; it reads only `source_schemas` | `automate.source_schemas` |
| Rows | At least `min_rows` rows | `automate.tests.min_rows` |
| Nulls | Each key column is null in at most `max_null_fraction` of rows | `automate.tests.max_null_fraction` |
| Freshness | Every source table was updated within `freshness_hours` | `automate.tests.freshness_hours` |
| **Reconciliation** | A total from the new object matches the same total from the gold **metric view** within `reconcile_tolerance`. Every object must have one; without it, the object is not published. | `automate.tests.reconcile_tolerance` |

Results go to `_nova.test_results`. On failure the job fails, so the owner and
`client.alert_emails` get an email (Teams if `automate.notify: teams`).

Example reconciliation the gateway stores with an object (it generates it from the metric
the question used):

```json
{
  "metric_sql": "SELECT MEASURE(snittkurs) FROM nova_oscar_sbx.semantic.valutakurs WHERE valuta='EUR' AND aar=2025",
  "object_sql": "SELECT AVG(nok_per_unit) FROM {object} WHERE currency='EUR' AND year(rate_date)=2025",
  "tolerance": 0.0001
}
```

## Lifecycle of one object

```
 user asks ─▶ answer ─▶ "save it and refresh weekly" ─▶ gateway checks: user in allowed_groups?
   ─▶ asks to confirm (schedule_refresh) ─▶ writes _nova.objects (status pending_tests) + _nova.actions
   ─▶ runs refresh.py once ─▶ tests pass? ─ yes ─▶ publish, status active, create weekly job
                                          └ no ──▶ nothing published, status failed, user told why
   every Monday: refresh.py ─▶ stage ─▶ test ─▶ publish or keep last good version + alert
```

## What Terraform creates (stack 20, module `databricks-automate`)

- Catalog `nova_<client>_<env>_workspace` (name from naming; managed storage `<catalog container>/automate`).
- Schemas from `automate.team_schemas` and `_nova`.
- Grants: admins and deploy SP all privileges; writers `USE CATALOG` (+ `CREATE SCHEMA` if personal schemas) and `USE SCHEMA, SELECT, CREATE TABLE, CREATE MATERIALIZED VIEW, MODIFY, REFRESH` in team schemas; readers `SELECT`; gateway SP bookkeeping in `_nova`; writers `SELECT` on source schemas.
- Cluster policy `policy-…-automate` (single node, 10 min auto-termination, tags).
- Databricks budget `budget-…-automate` filtered on `nova_automate=true` **(verify tag filter)**.
- Admins can read `system.access` and `system.lakeflow` (`automate.audit.system_tables`, off by default; needs a metastore admin to apply). The schemas were already on in a new workspace (2026-11-18); list them in `automate.audit.enable_system_schemas` only if yours are off.

And in stack 10 (when `run_as: user`): the gateway API app gets delegated
`user_impersonation` on Azure Databricks with admin consent, and trusts the gateway's
managed identity as a federated credential, so on-behalf-of needs no secret **(verify)**.

## Turning it on

1. `config.yaml`: `automate.enabled: true`, pick `allowed_groups`, check `tests` and `budget_usd`.
2. `make apply STACK=10-azure` (OBO permissions), then `STACK=20-databricks` (catalog, grants, policy, budget).
3. `make bundle-deploy` then `make automate-setup` (creates `_nova` tables).
4. Deploy the gateway with automate tools enabled (`gateway.environment.NOVA_AUTOMATE=true` once the gateway supports it).

## Pricing note

Sold as an add-on per client: setup (one day) plus a monthly fee, and the client pays
their own Databricks usage for the refresh jobs, capped by `automate.budget_usd` alerts and
the per-user limits.
