# Onboarding runbook: from an empty tenant to answers in Claude

Written for Oscar playing the client, but the same steps apply to a real client
(who does what is marked **Client** or **Nova**). Plan half a day for steps 1-9.
Items marked **(verify)** are not yet confirmed on a real deploy; note what you
find and update this file.

```
 1 tenant + subscription ─▶ 2 tools ─▶ 3 config.yaml ─▶ 4 preview ─▶ 5 bootstrap ─▶ 6 budget
 ─▶ 7 stack 10 (Azure + Entra) ─▶ 8 activate Databricks account ─▶ 9 stack 20 (Databricks)
 ─▶ 10 bundle (data + metric views) ─▶ 11 Genie space ─▶ 12 connect Claude ─▶ 13 test
 ─▶ optional: 14 ChatGPT · 15 gateway + Copilot/Teams · 16 CI
```

**Shortcut once you know the steps:** `make up CLIENT=frontstage` runs steps 7, 9, 10 and 11
in order and stops at the first failure. See [Run several steps in one command](#run-several-steps-in-one-command).
Or do steps 3 to 11 from a local app with a form, a PR and a live log: `make onboard` ([ONBOARD_APP.md](ONBOARD_APP.md)).

---

## 1. Create the tenant and subscription — Client

Fastest path for a sandbox:

1. Open https://azure.microsoft.com/free or https://azure.microsoft.com/pricing/purchase-options/pay-as-you-go and sign up with an email address you don't already use for Azure. This creates a **new Entra tenant** (`<something>.onmicrosoft.com`) with you as **Global Administrator**, and a **subscription** in it.
2. Prefer **Pay-As-You-Go**. A free trial works for a first look but has a spending cap and low quotas; upgrade it before real use.
3. Note the **Tenant ID** (Entra admin center > Overview) and **Subscription ID** (Azure portal > Subscriptions).
4. Optional: create two or three test users in Entra (Users > New user), e.g. `cfo@…`, `butikksjef@…`, to test row access.

Already have a tenant? Use it; you need the roles in [CLIENT_PREREQUISITES.md](CLIENT_PREREQUISITES.md#2-people-and-roles).

## 2. Install tools — Nova (on the machine that runs the deploy)

Install guide for macOS, Windows and Linux: [TOOLS.md](TOOLS.md). On a Mac, short version
(Homebrew installed first, see TOOLS.md):

```bash
brew install azure-cli jq git
brew tap hashicorp/tap && brew install hashicorp/tap/terraform   # terraform left Homebrew core (licence change)
brew tap databricks/tap && brew install databricks/tap/databricks
python3 -m pip install --user databricks-sdk pyyaml   # for the Genie space script
git clone git@github.com:oscar-dyremyhr/nova-platform.git && cd nova-platform
make doctor                                           # checks every tool and its version
```

## 3. Fill in the client config — Nova, with the client's answers

```bash
cp -r clients/_template clients/frontstage    # already done for Frontstage
$EDITOR clients/frontstage/config.yaml
```

Fill in every `<placeholder>`: tenant id, subscription id, emails, your own user in
`entra.group_members.admins` and `.users`. Leave `databricks.account_id` for step 8.

A member can be a sign-in name in the tenant (`cfo@acme.no`), the email of a guest or of
the personal account that created the tenant (`you@gmail.com`; Entra stores that user as
`you_gmail.com#EXT#@<tenant>.onmicrosoft.com` and Terraform looks it up that way; you can also write that UPN directly, in quotes because of the `#`), or an
object id. Your own object id: `az ad signed-in-user show --query id -o tsv`.

Commit your filled-in `config.yaml` (it holds ids and emails, no secrets). Then later
updates arrive with `git pull --no-rebase` as a normal merge, instead of clashing with
uncommitted edits.
Choose `naming.template: en` or `nb` ([NAMING.md](NAMING.md)). Every other line has a
sensible sandbox default and lists its allowed options.

## 4. Preview names and check the config — Nova (no cloud access)

```bash
make preview CLIENT=frontstage
```

Shows every resource and group name and a summary of key settings. Any invalid value
or name that breaks an Azure rule stops here with a clear message. Change the config
until you like what you see.

## 5. Bootstrap — Nova, signed in as the client's Owner/Global Admin

```bash
az login --tenant <tenant-id>
make bootstrap CLIENT=frontstage
```

This registers the Azure resource providers, creates the Terraform state resource group
and storage account in the client's subscription, and writes `clients/frontstage/backend.hcl`
and `state.tfvars.json`. Commit those two files (they hold names, not secrets).

## 6. Cost alerts first — Nova

```bash
make budget CLIENT=frontstage
```

Creates only the resource group, the email action group, the budgets and the anomaly
alert. Check your inbox for the Azure Monitor "added to action group" email.

On a brand-new or Free Trial subscription this step can fail with `401 Unauthorized`
on the budget. See [Troubleshooting](#troubleshooting).

## 7. Stack 10: Azure resources and Entra ID — Nova

```bash
make apply CLIENT=frontstage STACK=10-azure
```

Review the plan, then confirm. Takes 5-10 minutes. Creates the Databricks workspace,
data lake, Key Vault, monitoring, Entra groups, the gateway API and Copilot app
registrations, and grants admin consent. Full list: [WHAT_GETS_DEPLOYED.md](WHAT_GETS_DEPLOYED.md).

If admin consent fails (runner is not Global Admin), set `entra.grant_admin_consent: false`,
apply again, and click **Grant admin consent** on both apps in Entra > App registrations > API permissions.

## 8. Activate the Databricks account — Client (Global Admin)

1. Open the workspace once: `make output CLIENT=frontstage STACK=10-azure` shows `databricks_workspace_url`. Sign in. This makes you workspace admin.
2. Go to https://accounts.azuredatabricks.net and sign in with the same Global Admin account. The first Global Admin to sign in becomes **account admin**.
3. Copy the **Account ID** (user menu, top right) into `databricks.account_id` in `config.yaml`.
4. In the account console, check:
   - **Catalog**: a metastore exists for your region and your workspace is assigned to it (automatic for new accounts) **(verify)**.
   - **Settings > User provisioning**: automatic identity management is on, so Entra groups resolve their members **(verify name of setting)**.
   - If stack 20 later fails with a privilege error on the storage credential or catalog, set the metastore admin to the admins group (Catalog > metastore > Configuration > Metastore admin) **(verify)**.

## 9. Stack 20: Databricks — Nova (account admin + workspace admin)

```bash
make apply CLIENT=frontstage STACK=20-databricks
```

Creates account groups linked to the Entra groups, service principals for the gateway
and CI (no secrets), the Claude OAuth app, Unity Catalog storage credential, external
locations, the client catalog with `bronze`/`silver`/`gold`/`semantic`/`ops`, grants,
the serverless SQL warehouse, the Genie One MCP grant, the compute policy and the
Databricks budget.

Outputs you will need: `workspace_url`, `catalog_name`, `warehouse_id`,
`mcp_oauth_client_ids.claude`, `genie_one_mcp_url`.

## 10. Data, metric views and tests — Nova

```bash
make bundle-deploy CLIENT=frontstage     # TARGET=dev by default (schedules paused)
make bundle-run    CLIENT=frontstage     # ingest -> silver/gold -> metric views -> golden tests
```

The example loads Norges Bank exchange rates, builds `gold.fx_daily`, deploys the
metric view `semantic.valutakurs` and runs its golden tests (results in
`ops.golden_test_results`). For a real client, this is where the ERP pack, their
metric views and their golden questions go (see `bundle/src/`).

For production schedules: `make bundle-deploy CLIENT=… TARGET=prod`.

## 11. Genie space — Nova

```bash
make genie-space CLIENT=frontstage
```

Creates or updates the Genie space from `bundle/genie/space.yaml` and gives the users
group access. **(verify)** the Genie management API shape; if the script fails, create
the space by hand: Databricks > Genie > New, pick the warehouse, add
`<catalog>.semantic.valutakurs`, paste the instructions and sample questions from
`space.yaml`, then Share > the users group > Can run.

Open it and ask "Hva var snittkursen for euro i 2024?" to check it works before
connecting an assistant.

## 12. Connect Claude (Path A: Genie One MCP) — Client (each user, or an org owner)

0. Once per workspace: open the workspace, user menu (top right) > **Previews**, and switch on **Managed MCP servers** (Public Preview). Without it the MCP URL answers "Databricks managed MCP servers are not enabled" and Claude shows "Authorization … failed". **(verify the preview's exact name)**
1. Claude > **Settings > Connectors > Add custom connector**. Name it, e.g. `Nova <client>`.
2. URL: the Genie space's MCP server, `https://<workspace>/api/2.0/mcp/genie/<space-id>`. `make genie-space` prints it as "MCP URL" **(verify: first tested on Oscar's sandbox 2026-11-18)**. The `genie_one_mcp_url` output points at `system.ai.genie_one_mcp`, which did not exist on a new workspace; don't use it for now.
3. Advanced settings > OAuth Client ID: the `claude` value of `terraform -chdir=infra/stacks/20-databricks output -json mcp_oauth_client_ids` (no secret; public client).
4. Add, Connect, sign in with your Entra account, Allow.
5. New chat, switch the connector on in the tools menu, ask "Hva var snittkursen for euro i 2024?". Same number as in the Genie space = pass.

If Databricks Genie is listed in Claude's connector directory for your plan, you can use
that instead **(verify)**.

## 13. Test — Nova + Client

| Test | Pass when |
|---|---|
| Same question in Claude, in the Genie space, and as SQL (`SELECT MEASURE(snittkurs) …`) | Same number |
| Ask in Norwegian, Swedish and English | Same metric, same answer |
| Ask for something with no metric ("kundetilfredshet") | Says it has no such metric |
| A user not in the users group | Cannot connect or gets no access |
| Persona row filters (once a table has one) | Store manager sees only their rows, including in totals |
| Budget email | Arrived when thresholds were crossed (lower the budget temporarily to test) |

The full test plan is in the Nova sandbox doc (project files: `ai-reporting/nova-how-it-works-sandbox.md`, section 7).

---

## Optional steps

### 14. ChatGPT (Path A) — Client

- **Business/Enterprise:** an admin adds the Databricks Genie plugin from the template and publishes it. If it needs its own OAuth app, add a `chatgpt` entry under `oauth.clients` in `config.yaml` with ChatGPT's redirect URL and apply stack 20 again. **(verify the redirect URL)**
- **Plus/Pro:** Settings > Apps & Connectors > Advanced > Developer Mode, then add the MCP URL.

### 15. Nova gateway + Copilot Studio / Teams (Path B) — Nova + Client

1. `make apply CLIENT=frontstage STACK=30-gateway`. Until the Nova gateway image exists, a placeholder container answers on the `gateway_url` output, so DNS, TLS and identity can be tested.
2. When the gateway image exists: push it to the `acr_login_server` output, set `gateway.image` and `gateway.port` in `config.yaml`, apply 30 again.
3. Copilot Studio (https://copilotstudio.microsoft.com, same tenant): create an agent > Tools > Add tool > **Model Context Protocol** > server URL `<gateway_url>/mcp` > authentication **OAuth 2.0 (manual)** **(verify labels)**:
   - Client ID: `copilot_client_id` output of stack 10.
   - Client secret: Key Vault secret `copilot-client-secret` (`az keyvault secret show --vault-name <kv> -n copilot-client-secret --query value -o tsv`).
   - Authorization URL: `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/authorize`
   - Token URL: `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token`
   - Scope: `gateway_api_scope` output of stack 10, plus `offline_access`.
4. Copilot Studio shows a **redirect URL**. Put it in `entra.copilot_client.redirect_uris` and apply stack 10 again.
5. Publish the agent to **Teams and Microsoft 365** (Channels > Teams). A Teams admin may need to approve it in the Teams admin center.

### 16. CI/CD with GitHub Actions — Nova

Plan on pull requests, dev -> tst -> prd on merge with an approval before prd, a nightly drift
check, one OIDC identity per environment and no stored secrets. Setup and permissions:
[CICD.md](CICD.md). Several environments for one client: [ENVIRONMENTS.md](ENVIRONMENTS.md).

---

### 17. Ask → Automate add-on — Nova

Set `automate.enabled: true`, apply stacks 10 and 20, then
`make bundle-deploy` and `make automate-setup`. Details and safeguards: [AUTOMATE.md](AUTOMATE.md).

---

### 18. Load the client's own tables with dlt — Nova + Client

1. Nova and the client fill in `clients/<client>/ingestion.yaml` (template in `clients/_template/`); `make ingest-check CLIENT=<client>`.
2. Set `ingestion.enabled: true`, apply stacks 10 and 20 (secret scope).
3. Client: add each `*_secret` named in the file to the Key Vault (`az keyvault secret set …`). Nova never sees the values.
4. `make bundle-deploy`, `make ingest-discover` (pick cursors from the report), `make ingest-run`.
5. Pick `landing` per source (`direct`, or `adls` to keep Parquet backups in the client's storage account) and the `metadata:` columns, set `e2e.only`, and from then on `make ingest-e2e` (or `make up`) loads and checks bronze in one go.

Sources behind a firewall or on-premises need network access first (docs/INGESTION.md, Networking). Details: [INGESTION.md](INGESTION.md).

6. Silver: once bronze has data, `make scaffold CLIENT=<client>` drafts a dbt project in `clients/<client>/transforms/` (current rows per key, key and orphan tests, history where `history: true` in `nova_scaffold.yml`). Review it with the client, change what the business needs, commit it, then `make bundle-deploy` and `make silver` (or `make up`). Draft again after source changes: edited files are kept. Details: [SILVER.md](SILVER.md).

---

### 19. Hand the client their own repo — Nova

```bash
make handover CLIENT=frontstage            # OUT=<folder> to choose where; default ../frontstage-platform
```

Builds a fresh git repo (one commit, no remote) with only this client's config, the
stacks and modules, the bundle, scripts and client-facing docs, plus a `HANDOVER.md`
(what is where, first `make plan` should show no changes, how to remove Nova's access).
Other clients, the template and Nova's internal status notes are left out. Terraform
state already sits in the client's subscription, so nothing moves in the cloud.

The handover carries the client's branding, not Nova's: `handover.product_name` in the
client's `config.yaml` names the platform in the README, AGENTS.md and HANDOVER.md (empty =
"<client> data platform"), and `handover.prepared_by` names who hands it over (empty = left
out). With environments (`clients/<client>/env/`), HANDOVER.md lists each one, its state
storage account or the `make bootstrap ENV=<env>` still to run, and `make plan … ENV=<env>`
per environment. Code-level names such as the `NOVA_CLIENT` CI variable and `NOVA_SECRET_*`
environment variables stay as they are, because the workflows and loaders read them. The
client adds their own remote and pushes. If they deploy with GitHub Actions, set
`entra.github_deploy.repository` to their repo and apply stacks 10 and 20.

---

## Run several steps in one command

`make up` chains the deploy steps and stops at the first one that fails. Each step is the
same make target as above, so the single commands still work as before.

| Step name | Same as | Runbook step |
|---|---|---|
| `10` | `make apply STACK=10-azure` | 7 |
| `20` | `make apply STACK=20-databricks` | 9 |
| `bundle` | `make bundle-deploy` | 10 |
| `run` | `make bundle-run` | 10 |
| `ingest` | `make ingest-e2e` (skipped without `ingestion.yaml`) | 18 |
| `silver` | `make silver` (the client's dbt project; skipped without `clients/<client>/transforms`) | 18 |
| `genie` | `make genie-space` | 11 |
| `automate` | `make automate-setup` (only with `automate.enabled`) | 17 |
| `30` | `make apply STACK=30-gateway` (Path B) | 15 |

```bash
make up CLIENT=frontstage                         # 10 → 20 → bundle → run → ingest → silver → genie (the default, STEPS=10-genie)
make up CLIENT=frontstage STEPS=all               # every step, including automate and 30
make up CLIENT=frontstage STEPS=10,20             # just the two stacks
make up CLIENT=frontstage STEPS=bundle-genie      # a range: bundle, run, ingest, silver, genie
make up CLIENT=frontstage PLAN=1                  # plan the stacks only; nothing changes, other steps skipped
make up CLIENT=frontstage YES=1                   # apply each stack plan without asking
```

- Steps always run in the order of the table, whatever order you type them. Separate them
  with commas or spaces (`STEPS="20 bundle run"`); `a-b` is every step from `a` to `b`.
- For each stack it shows the plan and asks `Apply this plan to …? [y/N]`. Anything but `y`
  stops the run. Without a terminal (CI, a pipe) it stops instead of applying, unless `YES=1`.
- When a step fails it prints what is done and the command that picks up where it stopped,
  for example `make up CLIENT=frontstage STEPS=run,ingest,silver,genie`.
- **First deploy:** step 8 (activate the Databricks account, copy the account id into
  `config.yaml`) is done by hand between 10 and 20. Run `make up CLIENT=… STEPS=10`, do step 8,
  then `make up CLIENT=… STEPS=20-genie`. Later runs can go straight through.
- `PLAN=1` can only plan 20 once 10 is applied (20 reads 10's outputs), and 30 once 20 is.
- `make budget` (step 6) is not in the chain: stack 10 creates the same budgets. Run it on its
  own first if you want the cost alerts before anything else is created.

---

## Day 2

| Task | How |
|---|---|
| Add a person | Add them to the Entra group (portal, or `entra.group_members` + apply 10). No Databricks change needed. |
| Add a persona | Add it under `entra.personas`, apply 10 then 20, add its row-filter rule in the bundle. |
| Add or change a role group (engineers, analysts, scientists …) | Edit `entra.personas.<key>` (`name`, `description`, `schemas: { <schema>: [privileges] }`), apply 10 (group) then 20 (grants). |
| Change a metric | Edit `bundle/src/semantic/metric_views/*.yaml`, run `nova_semantic_deploy`; golden tests must pass. |
| Pause a sandbox | `make park CLIENT=…` (removes the gateway, pauses schedules; the warehouse already auto-stops). |
| Tear down | `make destroy` for 30, then 20, then 10. The state resource group stays; delete it last in the portal. |
| Rotate the Copilot secret | Automatic every `entra.copilot_client.secret_rotation_months` on the next apply of 10; paste the new value into Copilot Studio. |

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `make preview` says every `client.*` / `azure.*` field is required, or reports a line and column | `config.yaml` is not valid YAML (tab characters, a missing space after `:`, unquoted `<placeholder>`) | Fix the line Terraform names. Use spaces, not tabs, and quote values that contain `:` or `#`. |
| `User with UPN "…" was not found` (`data.azuread_user.members`) | The member is not in the tenant under that name. A personal account (gmail, outlook) that created the tenant is stored as `you_gmail.com#EXT#@<tenant>.onmicrosoft.com` | `git pull` (members are now matched by email too). Still failing: use the object id instead, `az ad signed-in-user show --query id -o tsv`, or check the exact UPN with `az ad signed-in-user show --query userPrincipalName -o tsv`. |
| `"name" must be between 3 and 63 characters: "uc"` (`azurerm_storage_data_lake_gen2_filesystem`) | Old default container name `uc` was too short for ADLS | `git pull`, then in your `config.yaml` set `storage.containers: [landing, catalog]` and `storage.managed_storage_container: catalog`. `make preview` now checks container names. |
| `make apply STACK=20-databricks`: `AADSTS70011 … scope 2ff814a6-…/.default … does not exist`, `azure_tenant_id=common` | The Databricks account provider asked Entra for a token in tenant `common`, which fails for personal and guest accounts | `git pull` (the providers now use `azure.tenant_id`), `az login --tenant <tenant-id>` and apply again. On an old checkout: `export ARM_TENANT_ID=<tenant-id>` first. |
| `does not have CREATE EXTERNAL LOCATION on Credential` (stack 20) | You are in the admins group in Entra, but Databricks did not see it yet; the credential is owned by that group | `git pull` (stack 20 now adds you to the admins group in Databricks, `databricks.add_deployer_to_admins`) and apply again. Still failing: account console > Catalog > your metastore > Configuration > Metastore admin, set it to yourself, then apply again. |
| `Routine or Model 'system.ai.genie_one_mcp' does not exist` (stack 20) | That object is not on new workspaces | Set `genie_one_mcp.enabled: false` in **your** `config.yaml` (the default is now false, but a copied config keeps its own value) and apply again. |
| `Provider produced inconsistent result after apply` on `databricks_system_schema.this["access"]` / `["lakeflow"]` | Those system schemas are already on in new workspaces | `git pull` (they are no longer switched on by default, `automate.audit.enable_system_schemas: []`) and apply again. If the plan wants to **destroy** a `databricks_system_schema`, answer no and tell Nova. |
| `does not have MANAGE on Schema 'system.lakeflow'` / `'system.access'` (stack 20) | Granting on system schemas needs a metastore admin | Account console > Catalog > your metastore > Configuration > Metastore admin: set it to yourself (or the admins group), then apply again. Or set `automate.audit.system_tables: false` (the default for new clients). |
| `make genie-space`: `Table '…semantic.valutakurs' does not exist` | The bundle has not run yet, so there is no data or metric view | Run step 10 first: `make bundle-deploy`, then `make bundle-run` (starts serverless compute; costs a little). The script now checks this first. |
| Claude: "Authorization with <connector> failed" | Managed MCP servers preview is off in the workspace, or the OAuth app lacks the `genie` scope | Workspace > user menu > Previews > turn on Managed MCP servers. `git pull`, then `make apply STACK=20-databricks` (adds `genie` to `oauth.clients.claude.scopes`). Remove and re-add the connector in Claude. |
| `brew install terraform`: "No available formula" | Terraform left Homebrew core after its licence change | `brew tap hashicorp/tap && brew install hashicorp/tap/terraform` |
| `make budget`: `checking for presence of existing Scoped Budget … 401 Unauthorized` on `azurerm_consumption_budget_subscription` | Cost Management is not ready for the subscription yet. Common on brand-new subscriptions and Free Trial offers **(verify which offers support budgets)** | 1. Upgrade the subscription to **Pay-As-You-Go** (Subscriptions > your subscription > Upgrade). 2. Open **Cost Management** for the subscription once in the portal. 3. `az login --tenant <tenant-id>` again and retry. 4. Still failing: wait a few hours (can take up to 48h). To carry on now, set `cost.subscription_budget: 0` in `config.yaml` so only the resource group budget is created, and set it back later. |
