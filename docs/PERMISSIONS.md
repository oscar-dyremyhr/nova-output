# Permissions

Two questions: what does the **person running the deploy** need, and what does
**each identity Nova creates** get. Principle: least privilege, no stored secrets
where Azure offers an identity instead.

## Who runs what

| Step | Command | Azure | Entra | Databricks |
|---|---|---|---|---|
| Preview | `make preview` | none | none | none |
| Bootstrap | `make bootstrap` | Owner on subscription (registers providers, creates state RG, assigns itself Storage Blob Data Owner) | read own user | — |
| Budget | `make budget` | Contributor + Cost Management Contributor on subscription (Owner covers it) | — | — |
| Stack 10 | `make apply STACK=10-azure` | Owner on subscription (creates role assignments) | Global Administrator, or: Application Administrator + Groups Administrator + Cloud Application Administrator (for admin consent) | — |
| Stack 20 | `make apply STACK=20-databricks` | Reader + Storage Blob Data Contributor on the state account | — | Account admin + workspace admin (+ metastore admin or CREATE CATALOG / CREATE STORAGE CREDENTIAL / CREATE EXTERNAL LOCATION on the metastore **(verify)**) |
| Stack 30 | `make apply STACK=30-gateway` | Contributor + User Access Administrator on the Nova RG (AcrPull assignment) | — | — |
| Bundle | `make bundle-deploy` | — | — | Workspace admin, or ALL PRIVILEGES on the catalog + job create |
| CI bundle deploy | GitHub Actions | Contributor on the Nova RG (OIDC app) | — | Deploy SP is workspace admin |

After onboarding, the person who ran it can drop to Contributor on the Nova RG and
lose Entra admin roles. Stack 10 changes (groups, apps) then need an Entra admin again.

## Identities Nova creates

| Identity | Kind | Gets | Doesn't get |
|---|---|---|---|
| **Access connector** | System-assigned managed identity | Blob + Queue Data Contributor on the lake, EventGrid EventSubscription Contributor on the RG | Anything outside the lake |
| **Gateway** | User-assigned managed identity, also a Databricks SP | AcrPull, Key Vault Secrets User; in Databricks: USER on workspace, SQL access, CAN_USE warehouse, USE CATALOG + USE SCHEMA/SELECT/EXECUTE on `semantic` | bronze/silver/gold, cluster create, admin |
| **GitHub deploy** (one per environment) | Entra app with OIDC federation through the GitHub environments `<code>-<env>` / `-plan` (no secret), also a Databricks SP | Contributor on the Nova RG; state Reader; workspace ADMIN; ALL PRIVILEGES on the catalog | Subscription-wide rights, Entra rights, unless `entra.github_deploy.infra_apply: true` ([CICD.md](CICD.md)) |
| **Copilot connector** | Entra app with a client secret (in Key Vault) | Delegated `Metrics.Read` on the gateway API, Graph `User.Read`/`openid`/`offline_access` | Application permissions; it acts only as the signed-in user |
| **Gateway API** | Entra app (resource) | Nothing; it *exposes* `Metrics.Read` | — |
| **Claude OAuth app** | Databricks OAuth app connection, public client | Lets a user grant Claude a token *as themselves* (scopes `all-apis`, `offline_access` **(verify narrower scope)**) | Anything the user can't do |

## People

| Group | Databricks | Data |
|---|---|---|
| admins | Workspace ADMIN; owner of catalog, credential, locations, schemas | Everything |
| users | Workspace USER; CAN_USE warehouse; EXECUTE on Genie One MCP; CAN_RUN Genie space | `semantic` only, through row filters |
| personas | Same as users | `semantic` only; row filters use the persona group to decide rows |
| role groups (personas with `schemas:`, e.g. engineers, analysts, scientists) | Same as users, plus exactly the privileges listed under `entra.personas.<key>.schemas` on bronze/silver/gold/ops (template: engineers read/write bronze, silver, gold; analysts read gold; scientists read silver + gold) | anything not listed; ALL PRIVILEGES and MANAGE are refused by the config check; never ownership |

Membership is managed in **Entra**. Databricks reads it from there (automatic identity
management **(verify)**), so adding someone to `nova-<code>-<env>-users` in Entra is all
it takes to give them access.

## Ask → Automate (when enabled)

| Who | Automate catalog | Source schemas (`gold`, `semantic`) |
|---|---|---|
| `automate.allowed_groups` | USE CATALOG (+ CREATE SCHEMA for personal schemas); in team schemas USE SCHEMA, SELECT, CREATE TABLE, CREATE MATERIALIZED VIEW, MODIFY, REFRESH; in `_nova` SELECT, MODIFY | USE SCHEMA, SELECT. **Never MODIFY.** |
| `automate.reader_groups` | USE CATALOG; USE SCHEMA, SELECT in team schemas | unchanged |
| Gateway SP | USE CATALOG, SELECT in team schemas, bookkeeping in `_nova`; with `run_as: service_principal` also the writer grants | SELECT on `semantic` (+ sources if `run_as: service_principal`) |
| Admins, deploy SP | ALL PRIVILEGES | unchanged |

With `run_as: user` the gateway acts with the user's own Databricks permissions through
Entra on-behalf-of; the gateway API app holds delegated `user_impersonation` on Azure
Databricks (admin-consented) and authenticates with its managed identity, no secret.

## Notes

- `databricks_grants` is **authoritative**: running Terraform removes grants someone made by hand on the same object. Grant to groups in config, not to people in the UI.
- Terraform state contains the Copilot client secret. The state account allows Entra auth only and is in the client's subscription; restrict who has Blob Data roles on it.
- Row filters and column masks prevent *materialized* metric views on the same tables. Keep those views unmaterialized.
